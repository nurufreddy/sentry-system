"""Own one local streaming simulation and persist its engine events incrementally."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid


CSV_FIELDS = ["timestamp_ms", "sensor_id", "event", "distance_m", "validity", "health",
              "zone", "alert_active", "near_duration_ms", "message"]
CSV_HEADER = ",".join(CSV_FIELDS) + "\n"
CONFIG_FIELDS = {"min_distance_m", "max_distance_m", "zone_m", "required_duration_ms",
                 "max_sample_gap_ms", "missing_after_ms"}
EVENT_TYPES = {"CHECKING", "ALERT_STARTED", "INSIDE", "OUTSIDE", "ALERT_CLEARED",
               "SENSOR_ERROR", "SENSOR_MISSING", "SENSOR_RECOVERED", "INPUT_REJECTED"}
MAX_FILE_BYTES = 1024 * 1024
MAX_DESCRIPTOR_BYTES = 65536
MAX_RUNTIME_SECONDS = 15
POLL_SECONDS = 0.05
PROFILES = {
    "two-sensor": {
        "title": "Two-sensor stream",
        "description": "Nearby detection, startup silence, and recovery with north and south.",
        "file": None,
    },
    "fault-recovery": {
        "title": "Fault and recovery",
        "description": "An invalid east reading interrupts detection before recovery and a later alert.",
        "file": "data/stream_profiles/fault_recovery.conf",
    },
}


class StreamBusy(RuntimeError):
    """Another operation or server owns this monitoring session."""


class StreamNotFound(LookupError):
    """The requested ID is not a stored streaming session."""


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**63 - 1


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _config(config):
    if not isinstance(config, dict) or set(config) != CONFIG_FIELDS:
        raise ValueError("Invalid stream configuration descriptor")
    for key, value in config.items():
        valid = _integer(value, 1) if key.endswith("_ms") else _number(value)
        if not valid:
            raise ValueError("Invalid stream configuration value: " + key)
    if not (0 <= config["min_distance_m"] < config["zone_m"] <= config["max_distance_m"]
            and config["missing_after_ms"] > config["max_sample_gap_ms"]):
        raise ValueError("Invalid stream configuration bounds")


def _descriptor(data, expected_profile="two-sensor"):
    def invalid_constant(value):
        raise ValueError("Non-finite JSON value: " + value)

    value = json.loads(data, parse_constant=invalid_constant)
    if not isinstance(value, dict) or value.get("profile") != expected_profile or value.get("timestamp_unit") != "ms":
        raise ValueError("Unsupported streaming engine descriptor")
    _config(value.get("config"))
    sensors, sources = value.get("sensors"), value.get("sources")
    if (not isinstance(sensors, list) or not isinstance(sources, list)
            or not 1 <= len(sensors) <= 8 or len(sources) != len(sensors)):
        raise ValueError("Expected one to eight registered streaming sources")
    sensor_ids = set()
    for sensor in sensors:
        if not isinstance(sensor, dict):
            raise ValueError("Invalid stream sensor descriptor")
        sensor_id = sensor.get("sensor_id")
        if not isinstance(sensor_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sensor_id):
            raise ValueError("Invalid stream sensor ID")
        if sensor_id in sensor_ids or type(sensor.get("registered_at_ms")) is not int or sensor["registered_at_ms"] != 0:
            raise ValueError("Invalid stream sensor registration")
        sensor_ids.add(sensor_id)
        _config(sensor.get("config"))
    source_ids = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Invalid stream source descriptor")
        source_id = source.get("sensor_id")
        if not isinstance(source_id, str) or source_id not in sensor_ids or source_id in source_ids:
            raise ValueError("Invalid stream source ID")
        source_ids.add(source_id)
        if (not _integer(source.get("first_reading_ms")) or source["first_reading_ms"] > 10000
                or not _integer(source.get("sample_interval_ms"), 50) or source["sample_interval_ms"] > 2000):
            raise ValueError("Invalid stream source timing")
        distances = source.get("distances_m")
        if (not isinstance(distances, list) or len(distances) > 32
                or not all(_number(distance) for distance in distances)):
            raise ValueError("Invalid stream source distances")
        final_due = source["first_reading_ms"] + max(0, len(distances) - 1) * source["sample_interval_ms"]
        if value["config"]["missing_after_ms"] > 4000 or final_due + value["config"]["missing_after_ms"] > 12000:
            raise ValueError("Streaming profile exceeds its finite time bound")
    return value


class _EventReader:
    """Accept complete CSV lines only; preserve each validated prefix in the store."""

    def __init__(self, path, store, run_id, parse_events, sensor_ids):
        self.path = path
        self.store = store
        self.run_id = run_id
        self.parse_events = parse_events
        self.sensor_ids = sensor_ids
        self.offset = 0
        self.pending = b""
        self.header_seen = False
        self.invalid = False
        self.sequence = 0
        self.last_timestamp = 0

    def read(self):
        if self.invalid:
            return
        try:
            try:
                source = self.path.open("rb")
            except FileNotFoundError:
                if self.offset:
                    raise RuntimeError("Streaming event file disappeared")
                return
            with source:
                size = os.fstat(source.fileno()).st_size
                if size > MAX_FILE_BYTES:
                    raise RuntimeError("Streaming event file exceeded its size limit")
                if size < self.offset:
                    raise RuntimeError("Streaming event file was truncated")
                source.seek(self.offset)
                data = source.read(MAX_FILE_BYTES - self.offset + 1)
            if self.offset + len(data) > MAX_FILE_BYTES:
                raise RuntimeError("Streaming event file exceeded its size limit")
            self.offset += len(data)
            self.pending += data
            while b"\n" in self.pending:
                line, self.pending = self.pending.split(b"\n", 1)
                text = line.decode("utf-8") + "\n"
                rows = list(csv.reader(io.StringIO(text), strict=True))
                if len(rows) != 1:
                    raise ValueError("Invalid streaming CSV row")
                row = rows[0]
                if not self.header_seen:
                    if row != CSV_FIELDS:
                        raise ValueError("Unexpected event schema from streaming engine")
                    self.header_seen = True
                    continue
                if len(row) != len(CSV_FIELDS):
                    raise ValueError("Incomplete or oversized streaming CSV row")
                values = dict(zip(CSV_FIELDS, row))
                for key in ("timestamp_ms", "near_duration_ms"):
                    if not re.fullmatch(r"[0-9]+", values[key]) or not _integer(int(values[key])):
                        raise ValueError("Invalid streaming event timestamp or duration")
                timestamp = int(values["timestamp_ms"])
                if timestamp < self.last_timestamp:
                    raise ValueError("Streaming event timestamps moved backward")
                if (values["sensor_id"] not in self.sensor_ids or values["event"] not in EVENT_TYPES
                        or values["validity"] not in {"UNKNOWN", "VALID", "OUT_OF_RANGE", "NON_FINITE"}
                        or values["health"] not in {"UNKNOWN", "HEALTHY", "INVALID", "MISSING"}
                        or values["zone"] not in {"UNKNOWN", "INSIDE", "OUTSIDE"}
                        or values["alert_active"] not in {"true", "false"}):
                    raise ValueError("Invalid streaming event field")
                if values["distance_m"]:
                    float(values["distance_m"])
                events = self.parse_events(CSV_HEADER + text)
                if len(events) != 1:
                    raise ValueError("Expected one streaming event")
                event = events[0]
                event["seq"] = self.sequence
                self.store.append_stream(self.run_id, [event])
                self.sequence += 1
                self.last_timestamp = timestamp
        except Exception:
            self.invalid = True
            raise

    def finish(self, stopped):
        if not stopped and (not self.header_seen or self.pending):
            raise RuntimeError("Streaming event file ended before a complete CSV record")


class StreamManager:
    def __init__(self, store, run_lock, engine, root, parse_events):
        self.store = store
        self.run_lock = run_lock
        self.engine = Path(engine)
        self.root = Path(root)
        self.parse_events = parse_events
        self._mutex = threading.RLock()
        self._owner = None
        self._closed = False
        self._active_id = None
        self._thread = None
        self._process = None
        self._stop = threading.Event()

    def activate(self):
        """Acquire server-lifetime ownership before recovering interrupted sessions."""
        with self._mutex:
            if self._closed:
                raise RuntimeError("Streaming manager is closed")
            if self._owner is not None:
                return
            path = Path(str(Path(self.store.path).resolve()) + ".stream.lock")
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise StreamBusy("Another server owns this session database") from error
                self.store.recover_streams()
            except Exception:
                os.close(descriptor)
                raise
            self._owner = descriptor

    def start(self, profile_id="two-sensor"):
        with self._mutex:
            if profile_id not in PROFILES:
                raise ValueError("Unknown streaming profile")
            if self._closed or self._owner is None:
                raise RuntimeError("Streaming manager has no active server ownership")
            if not self.run_lock.acquire(blocking=False):
                raise StreamBusy("Another replay or stream is running")
            directory = None
            run_id = None
            try:
                if not self.engine.is_file():
                    raise RuntimeError("Streaming engine is missing. Run make dashboard first.")
                engine_bytes = self.engine.read_bytes()
                directory = tempfile.TemporaryDirectory(prefix="sentry-stream-")
                location = Path(directory.name)
                executable = location / "stream_demo"
                executable.write_bytes(engine_bytes)
                executable.chmod(0o700)
                arguments = []
                profile_file = PROFILES[profile_id]["file"]
                if profile_file:
                    profile_bytes = (self.root / profile_file).read_bytes()
                    if len(profile_bytes) > 65536:
                        raise ValueError("Streaming profile is too large")
                    (location / "profile.conf").write_bytes(profile_bytes)
                    arguments = ["--profile", str(location / "profile.conf")]
                descriptor_path, diagnostic_path = location / "descriptor.json", location / "descriptor.stderr"
                with descriptor_path.open("wb") as output, diagnostic_path.open("wb") as diagnostic:
                    result = subprocess.run([str(executable), "--describe", *arguments], cwd=self.root,
                                            stdout=output, stderr=diagnostic, timeout=2)
                if result.returncode:
                    raise RuntimeError("Streaming engine descriptor failed: " + self._diagnostic(diagnostic_path))
                with descriptor_path.open("rb") as output:
                    descriptor_bytes = output.read(MAX_DESCRIPTOR_BYTES + 1)
                if len(descriptor_bytes) > MAX_DESCRIPTOR_BYTES:
                    raise ValueError("Streaming engine descriptor is too large")
                descriptor = _descriptor(descriptor_bytes, profile_id)
                run_id = uuid.uuid4().hex
                metadata = {
                    "id": run_id, "scenario_id": "stream-" + profile_id, "title": PROFILES[profile_id]["title"],
                    "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "duration_ms": 0, "event_count": 0, "alert_count": 0,
                    "config": descriptor["config"], "sensors": descriptor["sensors"],
                    "registry_hash": None,
                    "source_hash": hashlib.sha256(descriptor_bytes).hexdigest(),
                    "engine_hash": hashlib.sha256(engine_bytes).hexdigest(),
                    "kind": "stream", "status": "running", "error": None, "ended_at": None,
                    "sources": descriptor["sources"], "profile": descriptor["profile"],
                }
                self.store.save(metadata, [])
                snapshot = self.store.get(run_id)
                self._stop = threading.Event()
                self._active_id = run_id
                self._thread = threading.Thread(target=self._worker,
                                                args=(run_id, directory, descriptor, arguments),
                                                name="sentry-stream-" + run_id, daemon=True)
                self._thread.start()
                return snapshot
            except Exception as error:
                if run_id is not None:
                    try:
                        self.store.finish_stream(run_id, "failed", str(error)[:1000])
                    except Exception:
                        logging.exception("Could not record streaming startup failure")
                self._active_id = None
                self._thread = None
                if directory is not None:
                    directory.cleanup()
                self.run_lock.release()
                raise

    def active(self):
        with self._mutex:
            return self.store.get(self._active_id) if self._active_id is not None else None

    def stop(self, run_id):
        with self._mutex:
            run = self.store.get(run_id)
            if run is None:
                raise StreamNotFound("Streaming session not found")
            if run.get("kind") != "stream":
                raise StreamBusy("A recorded replay cannot be stopped")
            if run.get("status") == "running":
                if self._active_id != run_id:
                    raise StreamBusy("This server does not own the running stream")
                self._stop.set()
            return run

    def close(self):
        with self._mutex:
            self._closed = True
            self._stop.set()
            thread = self._thread
        if thread is not None:
            thread.join()
        with self._mutex:
            if self._owner is not None:
                os.close(self._owner)
                self._owner = None

    @staticmethod
    def _diagnostic(path):
        try:
            with path.open("rb") as diagnostic:
                return diagnostic.read(1000).decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    @staticmethod
    def _signal(process, signum):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signum)
            except ProcessLookupError:
                pass

    @classmethod
    def _reap(cls, process):
        if process is None:
            return
        if process.poll() is None:
            cls._signal(process, signal.SIGTERM)
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                cls._signal(process, signal.SIGKILL)
        process.wait()

    def _worker(self, run_id, directory, descriptor, profile_arguments):
        location = Path(directory.name)
        diagnostic_path = location / "stream.stderr"
        reader = _EventReader(location / "events.csv", self.store, run_id, self.parse_events,
                              {sensor["sensor_id"] for sensor in descriptor["sensors"]})
        process = None
        status, error = "failed", None
        try:
            with diagnostic_path.open("wb") as diagnostic:
                with self._mutex:
                    if self._stop.is_set():
                        status = "stopped"
                    else:
                        process = subprocess.Popen(
                            [str(location / "stream_demo"), "--events", str(reader.path), *profile_arguments],
                            cwd=self.root, stdout=subprocess.DEVNULL, stderr=diagnostic,
                            start_new_session=True)
                        self._process = process
                if process is not None:
                    started = time.monotonic()
                    termination_sent = None
                    while True:
                        reader.read()
                        code = process.poll()
                        if code is not None:
                            break
                        now = time.monotonic()
                        if now - started > MAX_RUNTIME_SECONDS:
                            raise RuntimeError("Streaming engine exceeded its 15 second time limit")
                        if diagnostic_path.stat().st_size > MAX_FILE_BYTES:
                            raise RuntimeError("Streaming diagnostic output exceeded its size limit")
                        if self._stop.is_set() and termination_sent is None and (reader.header_seen or now - started >= 0.5):
                            self._signal(process, signal.SIGTERM)
                            termination_sent = now
                        if termination_sent is not None and now - termination_sent > 2:
                            raise RuntimeError("Streaming engine did not stop after the stop request")
                        time.sleep(POLL_SECONDS)
                    reader.read()
                    if code == 0:
                        status = "completed"
                    elif code == 143 and self._stop.is_set():
                        status = "stopped"
                    else:
                        detail = self._diagnostic(diagnostic_path)
                        raise RuntimeError(f"Streaming engine exited with status {code}" + (": " + detail if detail else ""))
                    reader.finish(stopped=status == "stopped")
        except Exception as failure:
            status, error = "failed", str(failure)[:1000]
        finally:
            try:
                self._reap(process)
                # An engine may flush a final complete event while terminating.
                if not reader.invalid:
                    try:
                        reader.read()
                    except Exception as failure:
                        status, error = "failed", str(failure)[:1000]
                self.store.finish_stream(run_id, status, error)
            except Exception:
                logging.exception("Could not finalize streaming session %s", run_id)
            finally:
                try:
                    directory.cleanup()
                finally:
                    with self._mutex:
                        self._process = None
                        self._active_id = None
                        self._thread = None
                        self.run_lock.release()
