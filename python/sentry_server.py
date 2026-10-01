"""Local monitoring console: C++ replay -> SQLite history -> browser API.

Uses only the Python standard library. Run through `make dashboard` so the
C++ engine is rebuilt first. The HTTP service binds to loopback only.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit
import uuid

from sentry_stream import PROFILES, StreamBusy, StreamManager, StreamNotFound
from sentry_trial import MAX_REQUEST_BYTES, validate_trial
from sentry_evaluation import evaluate_trial

MAX_REPORT_REQUEST_BYTES = 128 * 1024
MAX_TRIAL_REPORTS = 20


class TrialReportNotFound(Exception):
    pass


class TrialReportConflict(Exception):
    pass

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = {
    "min_distance_m": 0.02, "max_distance_m": 4.0, "zone_m": 1.0,
    "required_duration_ms": 200, "max_sample_gap_ms": 500, "missing_after_ms": 1000,
}
SCENARIOS = {
    "proximity": {
        "id": "proximity", "title": "Perimeter watch",
        "description": "Two sensors. A nearby detection, invalid reading, silence, and recovery.",
        "replay": "data/timestamped_replay.txt", "config": None,
    },
    "long-range": {
        "id": "long-range", "title": "Long-range simulation",
        "description": "North and south sensors, a 6 km zone, and an interruption during an alert.",
        "replay": "data/long_range_replay.txt", "config": "data/long_range_sim.conf",
    },
    "registered": {
        "id": "registered", "title": "Expected sensors",
        "description": "Two registered sensors send no readings. North becomes missing at 1 s; south at 1.5 s.",
        "replay": "data/silent_sensors_replay.txt", "config": None,
        "sensors": "data/registered_sensors.conf",
    },
    "recovery": {
        "id": "recovery", "title": "Sensor recovery",
        "description": "Two silent sensors recover. Nearby readings start an alert, then an outside reading clears it.",
        "replay": "data/registered_recovery_replay.txt", "config": None,
        "sensors": "data/registered_sensors.conf",
    },
    "lw20-mock": {
        "id": "lw20-mock", "title": "LW20/C protocol mock",
        "description": "Virtual LW20/C reply bytes: corrupt input, disconnect, missing state, recovery, and alert.",
        "replay": "data/lw20_mock_frames.txt", "config": None,
        "mode": "lw20-frames", "sensor_ids": ["lw20"],
    },
}
CSV_FIELDS = ["timestamp_ms", "sensor_id", "event", "distance_m", "validity", "health",
              "zone", "alert_active", "near_duration_ms", "message"]


def config_value(key, value):
    if key not in DEFAULT_CONFIG:
        raise ValueError("Unknown configuration key: " + key)
    if key.endswith("_ms"):
        return int(value)
    # std::stod in the C++ parser also accepts hexadecimal floating-point values.
    value = value.strip()
    try:
        return float.fromhex(value) if value.lstrip("+-").lower().startswith("0x") else float(value)
    except OverflowError as error:
        raise ValueError("Configuration number is out of range") from error


def scenario_config(scenario, config_text=None):
    # Mirror the engine's documented defaults and read overrides from its actual file.
    config = DEFAULT_CONFIG.copy()
    if scenario["config"]:
        if config_text is None:
            config_text = (ROOT / scenario["config"]).read_text()
        for line in config_text.split("\n"):
            line = line.split("#", 1)[0].strip()
            if line:
                key, value = line.split("=", 1)
                key = key.strip()
                config[key] = config_value(key, value)
    return config


def sensor_definitions(registry_text, defaults):
    """Describe registry settings; the C++ engine validates them before a run is saved."""
    definitions = []
    sensor_ids = set()
    seen_keys = set()
    # Match std::getline: other Unicode separators may occur inside comments.
    for line in registry_text.split("\n"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            if not re.fullmatch(r"\[[A-Za-z0-9_-]{1,64}\]", line):
                raise ValueError("Invalid sensor registry section")
            sensor_id = line[1:-1]
            if sensor_id in sensor_ids:
                raise ValueError("Duplicate sensor ID: " + sensor_id)
            sensor_ids.add(sensor_id)
            definitions.append({"sensor_id": sensor_id, "registered_at_ms": 0, "config": defaults.copy()})
            seen_keys = set()
        else:
            if not definitions:
                raise ValueError("Expected [sensor_id] before settings")
            key, value = line.split("=", 1)
            key = key.strip()
            if key in seen_keys:
                raise ValueError("Duplicate configuration key: " + key)
            seen_keys.add(key)
            definitions[-1]["config"][key] = config_value(key, value)
    return definitions


def public_scenarios():
    scenarios = []
    for scenario in SCENARIOS.values():
        config = scenario_config(scenario)
        registry_text = (ROOT / scenario["sensors"]).read_text() if scenario.get("sensors") else ""
        sensors = sensor_definitions(registry_text, config)
        sensors += [{"sensor_id": sensor_id, "registered_at_ms": 0, "config": config.copy()}
                    for sensor_id in scenario.get("sensor_ids", [])]
        scenarios.append({"id": scenario["id"], "title": scenario["title"],
                          "description": scenario["description"], "config": config,
                          "sensors": sensors})
    return scenarios


def parse_events(text):
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != CSV_FIELDS:
        raise RuntimeError("Unexpected event schema from C++ engine")
    events = []
    for seq, row in enumerate(reader):
        raw = row["distance_m"]
        distance = float(raw) if raw else None
        events.append({
            "seq": seq, "timestamp_ms": int(row["timestamp_ms"]), "sensor_id": row["sensor_id"],
            "event": row["event"], "distance_m": distance if distance is None or math.isfinite(distance) else None,
            "distance_raw": raw, "validity": row["validity"], "health": row["health"],
            "zone": row["zone"], "alert_active": row["alert_active"] == "true",
            "near_duration_ms": int(row["near_duration_ms"]), "message": row["message"],
        })
    return events


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self.connect()
        try:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, duration_ms INTEGER NOT NULL,
                    event_count INTEGER NOT NULL, alert_count INTEGER NOT NULL,
                    config_json TEXT NOT NULL, source_hash TEXT NOT NULL,
                    engine_hash TEXT NOT NULL, sensors_json TEXT NOT NULL DEFAULT '[]',
                    registry_hash TEXT, stream_json TEXT, trial_json TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
                    payload_json TEXT NOT NULL, PRIMARY KEY (run_id, seq)
                );
                CREATE TABLE IF NOT EXISTS trial_reports (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS trial_reports_run ON trial_reports(run_id);
            """)
            # Preserve history created before registered sensors were stored.
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(runs)")}
            if "sensors_json" not in columns:
                connection.execute("ALTER TABLE runs ADD COLUMN sensors_json TEXT NOT NULL DEFAULT '[]'")
            if "registry_hash" not in columns:
                connection.execute("ALTER TABLE runs ADD COLUMN registry_hash TEXT")
            if "stream_json" not in columns:
                connection.execute("ALTER TABLE runs ADD COLUMN stream_json TEXT")
            if "trial_json" not in columns:
                connection.execute("ALTER TABLE runs ADD COLUMN trial_json TEXT")
            connection.commit()
        finally:
            connection.close()

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @staticmethod
    def metadata(row):
        result = dict(row)
        result["config"] = json.loads(result.pop("config_json"))
        result["sensors"] = json.loads(result.pop("sensors_json"))
        stream = result.pop("stream_json")
        if stream is not None:
            result.update(json.loads(stream))
        trial = result.pop("trial_json")
        if trial is not None:
            result.update(json.loads(trial))
        return result

    def save(self, metadata, events):
        connection = self.connect()
        try:
            with connection:
                connection.execute("""INSERT INTO runs (
                    id, scenario_id, title, created_at, duration_ms, event_count, alert_count,
                    config_json, source_hash, engine_hash, sensors_json, registry_hash, stream_json, trial_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    metadata["id"], metadata["scenario_id"], metadata["title"], metadata["created_at"],
                    metadata["duration_ms"], len(events), metadata["alert_count"],
                    json.dumps(metadata["config"]), metadata["source_hash"], metadata["engine_hash"],
                    json.dumps(metadata.get("sensors", [])), metadata.get("registry_hash"),
                    json.dumps({key: metadata.get(key) for key in (
                        "kind", "status", "error", "ended_at", "sources", "profile"
                    )}, allow_nan=False) if metadata.get("kind") == "stream" else None,
                    json.dumps({key: metadata[key] for key in ("kind", "status", "trial")},
                               allow_nan=False) if metadata.get("kind") == "trial_import" else None,
                ))
                connection.executemany("INSERT INTO events VALUES (?,?,?)", [
                    (metadata["id"], e["seq"], json.dumps(e, allow_nan=False)) for e in events
                ])
        finally:
            connection.close()

    def list_runs(self):
        connection = self.connect()
        try:
            return [self.metadata(row) for row in connection.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT 100")]
        finally:
            connection.close()

    def get(self, run_id):
        connection = self.connect()
        try:
            # Metadata and event rows must describe the same committed prefix.
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                return None
            result = self.metadata(row)
            result["events"] = [json.loads(event[0]) for event in connection.execute(
                "SELECT payload_json FROM events WHERE run_id=? ORDER BY seq", (run_id,))]
            return result
        finally:
            connection.close()

    def save_trial_report(self, report):
        connection = self.connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                count = connection.execute("SELECT COUNT(*) FROM trial_reports WHERE run_id=?",
                                           (report["run_id"],)).fetchone()[0]
                if count >= MAX_TRIAL_REPORTS:
                    raise TrialReportConflict("This recording already has 20 saved reports")
                connection.execute("INSERT INTO trial_reports VALUES (?,?,?)", (
                    report["id"], report["run_id"], json.dumps(report, allow_nan=False)))
        finally:
            connection.close()

    def trial_reports(self, run_id):
        connection = self.connect()
        try:
            return [json.loads(row[0]) for row in connection.execute(
                "SELECT payload_json FROM trial_reports WHERE run_id=? ORDER BY rowid DESC", (run_id,))]
        finally:
            connection.close()

    def append_stream(self, run_id, events):
        if not events:
            return
        connection = self.connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                if row is None or row["stream_json"] is None:
                    raise ValueError("Streaming session not found")
                if json.loads(row["stream_json"])["status"] != "running":
                    raise ValueError("Streaming session is no longer running")
                timestamp = row["duration_ms"]
                for offset, event in enumerate(events):
                    if type(event["seq"]) is not int or event["seq"] != row["event_count"] + offset:
                        raise ValueError("Streaming events must have contiguous sequence numbers")
                    if type(event["timestamp_ms"]) is not int or event["timestamp_ms"] < timestamp:
                        raise ValueError("Streaming timestamps must be nonnegative and ordered")
                    timestamp = event["timestamp_ms"]
                connection.executemany("INSERT INTO events VALUES (?,?,?)", [
                    (run_id, event["seq"], json.dumps(event, allow_nan=False)) for event in events
                ])
                connection.execute("""UPDATE runs SET event_count=event_count+?,
                    alert_count=alert_count+?, duration_ms=? WHERE id=?""", (
                    len(events), sum(event["event"] == "ALERT_STARTED" for event in events),
                    timestamp, run_id,
                ))
        finally:
            connection.close()

    def finish_stream(self, run_id, status, error=None):
        if status not in {"completed", "stopped", "failed"}:
            raise ValueError("Invalid terminal streaming state")
        connection = self.connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT stream_json FROM runs WHERE id=?", (run_id,)).fetchone()
                if row is None or row["stream_json"] is None:
                    raise ValueError("Streaming session not found")
                metadata = json.loads(row["stream_json"])
                if metadata["status"] != "running":
                    return
                metadata.update(status=status, error=error,
                                ended_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
                connection.execute("UPDATE runs SET stream_json=? WHERE id=?", (json.dumps(metadata), run_id))
        finally:
            connection.close()

    def recover_streams(self):
        # Called only after exclusive ownership of this database is established.
        connection = self.connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                rows = connection.execute("SELECT id, stream_json FROM runs WHERE stream_json IS NOT NULL").fetchall()
                for row in rows:
                    metadata = json.loads(row["stream_json"])
                    if metadata["status"] == "running":
                        metadata.update(status="failed", error="Service interrupted before the stream finished",
                                        ended_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
                        connection.execute("UPDATE runs SET stream_json=? WHERE id=?",
                                           (json.dumps(metadata), row["id"]))
        finally:
            connection.close()


class Application:
    def __init__(self, database, engine=None, stream_engine=None):
        self.store = Store(database)
        self.engine = Path(engine or ROOT / "build/sentry")
        self.run_lock = threading.Lock()
        self.streams = StreamManager(self.store, self.run_lock,
                                     Path(stream_engine or ROOT / "build/stream_demo"), ROOT, parse_events)

    def close(self):
        self.streams.close()

    def import_trial(self, body):
        # Validate the whole upload before opening a write transaction. Source
        # labels and settings describe the supplied file, not verified hardware.
        validated = validate_trial(body)
        events = validated["events"]
        config = validated["config"]
        metadata = {
            "id": uuid.uuid4().hex, "scenario_id": "trial-import", "title": validated["title"],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "kind": "trial_import", "status": "completed", "trial": validated["trial"],
            "duration_ms": events[-1]["timestamp_ms"] if events else 0,
            "event_count": len(events),
            "alert_count": sum(event["event"] == "ALERT_STARTED" for event in events),
            "config": config,
            "sensors": [{"sensor_id": "lw20", "registered_at_ms": 0, "config": config}],
            "registry_hash": None, "source_hash": validated["source_hash"],
            # The installed engine is unrelated to an externally recorded CSV.
            "engine_hash": "",
        }
        self.store.save(metadata, events)
        return {**metadata, "events": events}

    def report_recording(self, run_id):
        run = self.store.get(run_id)
        if run is None:
            raise TrialReportNotFound()
        if run.get("kind") != "trial_import" or run.get("status") != "completed":
            raise TrialReportConflict("Reports currently support imported LW20 recordings")
        return run

    def evaluate_trial(self, run_id, body):
        run = self.report_recording(run_id)
        if not run["events"]:
            raise TrialReportConflict("This recording has no events to evaluate")
        evaluated = evaluate_trial(body, run)
        report = {
            **evaluated, "id": uuid.uuid4().hex, "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "recording": {"source_type": run["trial"]["source_type"],
                          "source_hash": run["source_hash"], "config_hash": run["trial"]["config_hash"],
                          "last_event_ms": run["duration_ms"]},
        }
        self.store.save_trial_report(report)
        return report

    def run(self, scenario_id):
        scenario = SCENARIOS[scenario_id]
        if not self.engine.is_file():
            raise RuntimeError("C++ engine is missing. Run make first.")
        replay_bytes = (ROOT / scenario["replay"]).read_bytes()
        config_text = (ROOT / scenario["config"]).read_text() if scenario["config"] else None
        registry_bytes = (ROOT / scenario["sensors"]).read_bytes() if scenario.get("sensors") else None
        engine_bytes = self.engine.read_bytes()
        with tempfile.TemporaryDirectory(prefix="sentry-run-") as directory:
            run_directory = Path(directory)
            event_path = run_directory / "events.csv"
            replay_path = run_directory / "replay.txt"
            engine_path = run_directory / "sentry"
            replay_path.write_bytes(replay_bytes)
            engine_path.write_bytes(engine_bytes)
            engine_path.chmod(0o700)
            input_option = "--lw20-frames" if scenario.get("mode") == "lw20-frames" else "--replay"
            command = [str(engine_path), input_option, str(replay_path), "--events", str(event_path)]
            if scenario["config"]:
                config_path = run_directory / "monitor.conf"
                config_path.write_text(config_text)
                command += ["--config", str(config_path)]
            if registry_bytes is not None:
                registry_path = run_directory / "sensors.conf"
                registry_path.write_bytes(registry_bytes)
                command += ["--sensors", str(registry_path)]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=10)
            if result.returncode:
                raise RuntimeError("C++ scenario failed: " + (result.stderr.strip() or result.stdout.strip())[:1000])
            events = parse_events(event_path.read_text())
        config = scenario_config(scenario, config_text)
        sensors = sensor_definitions(registry_bytes.decode(), config) if registry_bytes is not None else []
        sensors += [{"sensor_id": sensor_id, "registered_at_ms": 0, "config": config.copy()}
                    for sensor_id in scenario.get("sensor_ids", [])]
        # A final TICK may emit no new events, but still belongs to the session.
        timestamps = []
        for line in replay_bytes.decode().split("\n"):
            fields = line.split("#", 1)[0].split()
            if fields:
                timestamps.append(int(fields[1] if fields[0] in {"TICK", "DISCONNECT"} else fields[0]))
        metadata = {
            "id": uuid.uuid4().hex, "scenario_id": scenario_id, "title": scenario["title"],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "duration_ms": max(timestamps, default=0),
            "event_count": len(events),
            "alert_count": sum(event["event"] == "ALERT_STARTED" for event in events),
            "config": config,
            "sensors": sensors,
            "registry_hash": hashlib.sha256(registry_bytes).hexdigest() if registry_bytes is not None else None,
            "source_hash": hashlib.sha256(replay_bytes).hexdigest(),
            "engine_hash": hashlib.sha256(engine_bytes).hexdigest(),
        }
        self.store.save(metadata, events)
        return {**metadata, "events": events}


def create_server(app, port=8765):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SentryLocal/1.0"

        def send_bytes(self, status, body, content_type, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                             "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            if extra:
                for key, value in extra.items():
                    self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value, allow_nan=False).encode(), "application/json; charset=utf-8")

        def valid_host(self):
            port = self.server.server_address[1]
            return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self):
            if not self.valid_host():
                return self.send_json(403, {"error": "Use the local dashboard address"})
            path = urlsplit(self.path).path
            try:
                if path == "/api/scenarios":
                    return self.send_json(200, {"scenarios": public_scenarios()})
                if path == "/api/stream-profiles":
                    return self.send_json(200, {"profiles": [
                        {"id": key, "title": item["title"], "description": item["description"]}
                        for key, item in PROFILES.items()
                    ]})
                if path == "/api/runs":
                    return self.send_json(200, {"runs": app.store.list_runs()})
                if path == "/api/health":
                    return self.send_json(200, {"status": "ready" if app.engine.is_file() else "engine_missing",
                                                "mode": "simulation", "stream_engine_available": app.streams.engine.is_file()})
                if path == "/api/streams/active":
                    return self.send_json(200, {"run": app.streams.active()})
                reports = re.fullmatch(r"/api/trials/([0-9a-f]{32})/reports", path)
                if reports:
                    try:
                        app.report_recording(reports[1])
                    except TrialReportNotFound:
                        return self.send_json(404, {"error": "Session not found"})
                    except TrialReportConflict as error:
                        return self.send_json(409, {"error": str(error)})
                    return self.send_json(200, {"reports": app.store.trial_reports(reports[1])})
                match = re.fullmatch(r"/api/runs/([0-9a-f]{32})(/events.csv)?", path)
                if match:
                    run = app.store.get(match[1])
                    if run is None:
                        return self.send_json(404, {"error": "Session not found"})
                    if match[2]:
                        output = io.StringIO(newline="")
                        writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
                        writer.writeheader()
                        for event in run["events"]:
                            row = {field: event[field] for field in CSV_FIELDS}
                            row["distance_m"] = event["distance_raw"]
                            row["alert_active"] = str(event["alert_active"]).lower()
                            writer.writerow(row)
                        return self.send_bytes(200, output.getvalue().encode(), "text/csv; charset=utf-8", {
                            "Content-Disposition": f'attachment; filename="sentry-{run["id"]}.csv"'})
                    return self.send_json(200, run)
                static = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                          "/style.css": ("style.css", "text/css"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
                if path in static:
                    name, content_type = static[path]
                    return self.send_bytes(200, (ROOT / "web" / name).read_bytes(), content_type + "; charset=utf-8")
                return self.send_json(404, {"error": "Not found"})
            except (OSError, sqlite3.Error, ValueError) as error:
                self.log_error("Read failed: %s", error)
                return self.send_json(500, {"error": "Could not load local history"})

        def do_POST(self):
            if not self.valid_host():
                return self.send_json(403, {"error": "Use the local dashboard address"})
            origin = self.headers.get("Origin")
            if origin and origin != f'http://{self.headers.get("Host")}':
                return self.send_json(403, {"error": "Cross-origin requests are not allowed"})
            path = urlsplit(self.path).path
            stop = re.fullmatch(r"/api/streams/([0-9a-f]{32})/stop", path)
            reports = re.fullmatch(r"/api/trials/([0-9a-f]{32})/reports", path)
            if path not in {"/api/runs", "/api/streams", "/api/trials"} and not stop and not reports:
                return self.send_json(404, {"error": "Not found"})
            if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                return self.send_json(415, {"error": "Send application/json"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                limit = MAX_REPORT_REQUEST_BYTES if reports else MAX_REQUEST_BYTES if path == "/api/trials" else 4096
                if not 0 < length <= limit:
                    return self.send_json(400, {"error": "Invalid request size"})
                def unique_fields(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("Duplicate JSON field")
                        result[key] = value
                    return result
                body = json.loads(self.rfile.read(length),
                                  object_pairs_hook=unique_fields if path == "/api/trials" or reports else None)
                if reports:
                    if not app.run_lock.acquire(blocking=False):
                        return self.send_json(409, {"error": "Another session is running. Try again shortly."})
                    try:
                        result = app.evaluate_trial(reports[1], body)
                    except TrialReportNotFound:
                        return self.send_json(404, {"error": "Session not found"})
                    except TrialReportConflict as error:
                        return self.send_json(409, {"error": str(error)})
                    except ValueError as error:
                        return self.send_json(400, {"error": str(error)[:1000]})
                    except (RuntimeError, OSError, sqlite3.Error) as error:
                        self.log_error("Trial report failed: %s", error)
                        return self.send_json(500, {"error": "Could not save the report; recording is unchanged"})
                    finally:
                        app.run_lock.release()
                    return self.send_json(201, result)
                if path == "/api/trials":
                    if not app.run_lock.acquire(blocking=False):
                        return self.send_json(409, {"error": "Another session is running. Try again shortly."})
                    try:
                        result = app.import_trial(body)
                    except ValueError as error:
                        return self.send_json(400, {"error": str(error)[:1000]})
                    except (RuntimeError, OSError, sqlite3.Error) as error:
                        self.log_error("Trial import failed: %s", error)
                        return self.send_json(500, {"error": "Could not save the trial; no session was imported"})
                    finally:
                        app.run_lock.release()
                    return self.send_json(201, result)
                if path != "/api/runs":
                    if not isinstance(body, dict):
                        return self.send_json(400, {"error": "Supply a JSON object"})
                    if stop and body:
                        return self.send_json(400, {"error": "Supply an empty JSON object"})
                    if not stop and (set(body) not in (set(), {"profile_id"})
                                     or ("profile_id" in body and (not isinstance(body["profile_id"], str)
                                                                  or body["profile_id"] not in PROFILES))):
                        return self.send_json(400, {"error": "Supply a known profile_id or an empty JSON object"})
                    try:
                        result = app.streams.stop(stop[1]) if stop else app.streams.start(body.get("profile_id", "two-sensor"))
                        return self.send_json(202, result)
                    except StreamNotFound:
                        return self.send_json(404, {"error": "Streaming session not found"})
                    except StreamBusy as error:
                        return self.send_json(409, {"error": str(error)})
                    except (RuntimeError, OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
                        self.log_error("Stream failed: %s", error)
                        return self.send_json(500, {"error": str(error)[:1000]})
                if not isinstance(body, dict) or set(body) != {"scenario_id"}:
                    return self.send_json(400, {"error": "Supply only scenario_id"})
                scenario_id = body["scenario_id"]
                if not isinstance(scenario_id, str) or scenario_id not in SCENARIOS:
                    return self.send_json(400, {"error": "Unknown scenario"})
            except (ValueError, UnicodeDecodeError, RecursionError):
                return self.send_json(400, {"error": "Invalid JSON request"})
            if not app.run_lock.acquire(blocking=False):
                return self.send_json(409, {"error": "Another session is running. Try again shortly."})
            try:
                result = app.run(scenario_id)
                return self.send_json(201, result)
            except (RuntimeError, OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
                self.log_error("Replay failed: %s", error)
                return self.send_json(500, {"error": str(error)[:1000]})
            finally:
                app.run_lock.release()

    class LocalServer(ThreadingHTTPServer):
        def server_close(self):
            try:
                super().server_close()
            finally:
                app.close()

    server = LocalServer(("127.0.0.1", port), Handler)
    try:
        app.streams.activate()
    except BaseException:
        server.server_close()
        raise
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=ROOT / "build/sentry.sqlite3")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    app = Application(args.database)
    if not app.engine.is_file():
        parser.error("C++ engine is missing. Run make dashboard.")
    server = create_server(app, args.port)
    print(f"Sentry console: http://127.0.0.1:{server.server_address[1]}", flush=True)
    print(f"Local session history: {args.database}", flush=True)
    def request_shutdown(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, request_shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
