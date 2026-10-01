"""Imported LW20 recordings: real C++ output -> HTTP -> SQLite -> dashboard API."""
from contextlib import closing
import csv
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import pty
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sentry_server import Application, CSV_FIELDS, DEFAULT_CONFIG, create_server, parse_events


class TrialServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Generate the import fixture with the same C++ decoder/Monitor used by
        # the serial runner. These are simulated replies, never physical data.
        cls.config_text = "# Recorded settings, units: meters / milliseconds\r\n" + "".join(
            f"{key} = {value}\r\n" for key, value in DEFAULT_CONFIG.items())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "monitor.conf"
            config.write_bytes(cls.config_text.encode())
            output = root / "events.csv"
            result = subprocess.run([
                str(ROOT / "build/sentry"), "--lw20-frames", str(ROOT / "data/lw20_mock_frames.txt"),
                "--config", str(config), "--events", str(output),
            ], capture_output=True, text=True, timeout=10)
            if result.returncode:
                raise AssertionError(result.stderr or result.stdout)
            cls.events_csv = output.read_bytes().decode()
        cls.events = parse_events(cls.events_csv)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.database = self.root / "history.sqlite3"
        self.app = Application(self.database)
        self.server = create_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temporary.cleanup()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        request_headers = {"Content-Type": "application/json"}
        request_headers.update(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body)
        try:
            connection.request(method, path, body, request_headers)
            response = connection.getresponse()
            content = response.read()
            if "application/json" in response.getheader("Content-Type", ""):
                content = json.loads(content)
            return response.status, content, dict(response.getheaders())
        finally:
            connection.close()

    def payload(self, **overrides):
        return {
            "title": "LW20 bench recording", "source_type": "simulation",
            "notes": "Virtual replies only. Target distance not independently measured.\nReview recovery.",
            "config_text": self.config_text, "events_csv": self.events_csv, **overrides,
        }

    def import_trial(self, payload=None):
        status, run, _ = self.request("POST", "/api/trials", payload or self.payload())
        self.assertEqual(status, 201, run)
        return run

    def assert_empty_history(self):
        self.assertEqual(self.request("GET", "/api/runs")[1], {"runs": []})
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)

    def test_cpp_recording_import_list_reopen_export_and_restart(self):
        # Test both user declarations without representing the fixture as proof
        # that a physical sensor was used or that its range was verified.
        imported = []
        for source_type in ("simulation", "physical_trial"):
            payload = self.payload(source_type=source_type,
                                   notes="Metadata roundtrip – source label is supplied by the operator.\nLine two.")
            run = self.import_trial(payload)
            imported.append(run)
            self.assertEqual(run["kind"], "trial_import")
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["scenario_id"], "trial-import")
            self.assertEqual(run["title"], payload["title"])
            self.assertEqual(run["trial"], {
                "source_type": source_type, "notes": payload["notes"],
                "config_text": self.config_text,
                "config_hash": hashlib.sha256(self.config_text.encode()).hexdigest(),
            })
            self.assertEqual(run["source_hash"], hashlib.sha256(self.events_csv.encode()).hexdigest())
            self.assertEqual(run["engine_hash"], "")
            self.assertIsNone(run["registry_hash"])
            self.assertEqual(run["config"], DEFAULT_CONFIG)
            self.assertEqual(run["sensors"], [
                {"sensor_id": "lw20", "registered_at_ms": 0, "config": DEFAULT_CONFIG}])
            self.assertEqual(run["events"], self.events)
            self.assertEqual(run["duration_ms"], self.events[-1]["timestamp_ms"])
            self.assertEqual(run["event_count"], len(self.events))
            self.assertEqual(run["alert_count"], 1)
            self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)
            status, content, headers = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")
            self.assertEqual(status, 200)
            self.assertIn("attachment", headers["Content-Disposition"])
            self.assertEqual(parse_events(content.decode()), self.events)
        listed = {run["id"]: run for run in self.request("GET", "/api/runs")[1]["runs"]}
        self.assertEqual(listed, {run["id"]: {key: value for key, value in run.items() if key != "events"}
                                  for run in imported})
        # Release the service ownership lock, then reopen the same database.
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app = Application(self.database)
        self.server = create_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        for run in imported:
            self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)

    def test_empty_capture_retains_declared_sensor_and_config(self):
        empty = ",".join(CSV_FIELDS) + "\n"
        run = self.import_trial(self.payload(events_csv=empty))
        self.assertEqual(run["events"], [])
        self.assertEqual(run["event_count"], 0)
        self.assertEqual(run["alert_count"], 0)
        self.assertEqual(run["duration_ms"], 0)
        self.assertEqual(run["sensors"], [
            {"sensor_id": "lw20", "registered_at_ms": 0, "config": DEFAULT_CONFIG}])
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)

    def test_invalid_payloads_and_config_do_not_create_partial_history(self):
        bodies = ["not json", "[]", {}, self.payload(extra="unrecognized"),
                  {key: value for key, value in self.payload().items() if key != "source_type"}]
        bodies += [self.payload(**{key: value}) for key, value in [
            ("title", ""), ("title", []), ("source_type", "hardware_verified"),
            ("source_type", None), ("notes", []), ("events_csv", None),
            ("config_text", "zone_m=1\n"),
            ("config_text", self.config_text + "zone_m=2\n"),
            ("config_text", self.config_text.replace("zone_m = 1.0", "zone_m = nan")),
            ("config_text", self.config_text.replace("missing_after_ms = 1000", "missing_after_ms = 100")),
            ("config_text", self.config_text + "unrecognized=2\n"),
            ("config_text", self.config_text + "#" + "x" * 4096),
        ]]
        for index, body in enumerate(bodies):
            with self.subTest(case=index):
                status, result, _ = self.request("POST", "/api/trials", body)
                self.assertEqual(status, 400, result)
        self.assert_empty_history()
        self.import_trial()  # Rejected imports do not leave the execution lock held.

    def test_invalid_csv_rows_never_save_a_valid_prefix(self):
        rows = list(csv.reader(io.StringIO(self.events_csv)))

        def changed_row(field, value, index=2):
            changed = [row.copy() for row in rows]
            changed[index][CSV_FIELDS.index(field)] = value
            output = io.StringIO(newline="")
            csv.writer(output).writerows(changed)
            return output.getvalue()

        cases = [
            "", self.events_csv.replace("timestamp_ms", "wrong_header", 1),
            self.events_csv + "123,lw20,OUTSIDE\n",
            self.events_csv + "1,lw20,OUTSIDE,2,VALID,HEALTHY,OUTSIDE,false,0,message,extra\n",
            changed_row("timestamp_ms", "-1"),
            changed_row("timestamp_ms", "86400001"),
            changed_row("timestamp_ms", "1.5"),
            changed_row("sensor_id", "unregistered"),
            changed_row("event", "INVENTED_EVENT"),
            changed_row("alert_active", "yes"),
            changed_row("health", "EXCELLENT"),
            changed_row("message", "x" * 257),
            changed_row("timestamp_ms", "0", index=3),
        ]
        for index, events_csv in enumerate(cases):
            with self.subTest(case=index):
                status, result, _ = self.request("POST", "/api/trials", self.payload(events_csv=events_csv))
                self.assertEqual(status, 400, result)
        self.assert_empty_history()

    def test_security_body_bound_and_shared_execution_lock(self):
        for headers, expected in [
            ({"Host": "untrusted.example"}, 403),
            ({"Origin": "https://untrusted.example"}, 403),
            ({"Content-Type": "text/plain"}, 415),
            ({"Content-Length": str(12 * 1024 * 1024 + 1)}, 400),
        ]:
            with self.subTest(headers=headers):
                self.assertEqual(self.request("POST", "/api/trials", "{}", headers)[0], expected)
        self.app.run_lock.acquire()
        try:
            self.assertEqual(self.request("POST", "/api/trials", self.payload())[0], 409)
        finally:
            self.app.run_lock.release()
        self.assert_empty_history()
        status, run, _ = self.request("POST", "/api/trials", self.payload(),
                                      {"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 201, run)

    def test_database_failure_rolls_back_metadata_and_events(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executescript("""
                CREATE TRIGGER fail_trial_insert BEFORE INSERT ON events
                WHEN NEW.seq = 1
                BEGIN SELECT RAISE(ABORT, 'test event write failure'); END;
            """)
        status, _, _ = self.request("POST", "/api/trials", self.payload())
        self.assertEqual(status, 500)
        self.assert_empty_history()
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DROP TRIGGER fail_trial_insert")
        self.import_trial()

    def test_old_database_and_replay_history_keep_their_api_shape(self):
        legacy = self.root / "legacy.sqlite3"
        old_id = "a" * 32
        old_event = {**self.events[0], "sensor_id": "original"}
        old_metadata = {
            "id": old_id, "scenario_id": "original-scenario", "title": "Existing session",
            "created_at": "2026-09-19T10:00:00.000+00:00", "duration_ms": 100,
            "event_count": 1, "alert_count": 0, "config": DEFAULT_CONFIG,
            "source_hash": "b" * 64, "engine_hash": "c" * 64,
        }
        with closing(sqlite3.connect(legacy)) as connection, connection:
            connection.executescript("""
                CREATE TABLE runs (
                    id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, duration_ms INTEGER NOT NULL,
                    event_count INTEGER NOT NULL, alert_count INTEGER NOT NULL,
                    config_json TEXT NOT NULL, source_hash TEXT NOT NULL, engine_hash TEXT NOT NULL
                );
                CREATE TABLE events (
                    run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
                    payload_json TEXT NOT NULL, PRIMARY KEY (run_id, seq)
                );
            """)
            connection.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)", (
                old_id, old_metadata["scenario_id"], old_metadata["title"], old_metadata["created_at"],
                100, 1, 0, json.dumps(DEFAULT_CONFIG), old_metadata["source_hash"], old_metadata["engine_hash"],
            ))
            connection.execute("INSERT INTO events VALUES (?,?,?)", (old_id, 0, json.dumps(old_event)))
        self.app.store = Application(legacy).store
        expected = {**old_metadata, "sensors": [], "registry_hash": None, "events": [old_event]}
        self.assertEqual(self.request("GET", "/api/runs/" + old_id)[1], expected)
        status, replay, _ = self.request("POST", "/api/runs", {"scenario_id": "lw20-mock"})
        self.assertEqual(status, 201, replay)
        self.assertNotIn("trial", replay)
        self.assertNotIn("kind", replay)
        trial = self.import_trial()
        status, _, _ = self.request("POST", "/api/trials", self.payload(events_csv="broken capture"))
        self.assertEqual(status, 400)
        restarted = Application(legacy)
        self.assertEqual(restarted.store.get(old_id), expected)
        self.assertEqual(restarted.store.get(replay["id"]), replay)
        self.assertEqual(restarted.store.get(trial["id"]), trial)
        self.assertEqual(len(restarted.store.list_runs()), 3)

    def test_pseudo_terminal_capture_imports_as_simulation(self):
        config = {**DEFAULT_CONFIG, "max_sample_gap_ms": 200, "missing_after_ms": 400}
        config_text = "".join(f"{key}={value}\n" for key, value in config.items())
        config_path = self.root / "monitor.conf"
        config_path.write_text(config_text)
        log = self.root / "serial-events.csv"
        master, slave = pty.openpty()
        process = subprocess.Popen([
            str(ROOT / "build/lw20_live"), "--port", os.ttyname(slave),
            "--config", str(config_path), "--duration-ms", "60000", "--events", str(log),
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            # Silence and receipt times belong to the C++ monotonic clock. Wait
            # for observed state transitions instead of guessing sleep lengths.
            self.wait_event(process, log, "SENSOR_MISSING")
            os.set_blocking(master, False)
            while True:
                try:
                    if not os.read(master, 4096):
                        break
                except BlockingIOError:
                    break
            deadline = time.monotonic() + 5
            pending = b""
            while b"?LDF\r\n" not in pending and time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                if ready:
                    pending += os.read(master, 4096)
            self.assertIn(b"?LDF\r\n", pending)
            os.write(master, b"ldf,0:2.0\r\n")
            self.wait_event(process, log, "OUTSIDE")
            process.send_signal(signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 128 + signal.SIGTERM, stdout + stderr)
            capture = log.read_bytes().decode()
            events = parse_events(capture)
            self.assertEqual([event["event"] for event in events[:3]],
                             ["SENSOR_MISSING", "SENSOR_RECOVERED", "OUTSIDE"])
            run = self.import_trial(self.payload(
                title="Virtual serial capture", notes="Pseudo-terminal replies; no physical device.",
                config_text=config_text, events_csv=capture,
            ))
            self.assertEqual(run["events"], events)
            self.assertEqual(run["config"], config)
            self.assertEqual(run["trial"]["source_type"], "simulation")
            self.assertEqual(run["duration_ms"], events[-1]["timestamp_ms"])
            exported = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")[1]
            self.assertEqual(parse_events(exported.decode()), events)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
            os.close(master)
            os.close(slave)

    def test_saved_evaluations_keep_labels_results_and_recording_across_restart(self):
        run = self.import_trial()
        path = "/api/trials/" + run["id"] + "/reports"
        self.assertEqual(self.request("GET", path)[1], {"reports": []})
        truth = "start_ms,end_ms\r\n1200,1700\r\n"
        status, first, _ = self.request("POST", path, {"truth_csv": truth})
        self.assertEqual(status, 201, first)
        self.assertEqual(first["truth_csv"], truth)
        self.assertEqual(first["truth_hash"], hashlib.sha256(truth.encode()).hexdigest())
        self.assertEqual(first["run_id"], run["id"])
        self.assertEqual(first["sensor_id"], "lw20")
        self.assertEqual(first["algorithm"], "alert-start-interval-v1")
        self.assertEqual(first["intervals"], [{"start_ms": 1200, "end_ms": 1700}])
        self.assertEqual(first["recording"], {
            "source_type": "simulation", "source_hash": run["source_hash"],
            "config_hash": run["trial"]["config_hash"], "last_event_ms": run["duration_ms"],
        })
        self.assertEqual(first["result"], {
            "sensor_id": "lw20", "truth_intervals": 1, "detected_intervals": 1,
            "missed_intervals": 0, "unmatched_alert_starts": 0, "first_alert_delay_ms": [200],
            "sensor_missing_events": 2, "sensor_error_events": 1, "sensor_recovered_events": 2,
        })
        status, second, _ = self.request("POST", path, {"truth_csv": "start_ms,end_ms\n"})
        self.assertEqual(status, 201, second)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["result"]["unmatched_alert_starts"], 1)
        self.assertEqual(second["result"]["truth_intervals"], 0)
        self.assertEqual(self.request("GET", path)[1], {"reports": [second, first]})
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app = Application(self.database)
        self.server = create_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.assertEqual(self.request("GET", path)[1], {"reports": [second, first]})
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)

    def test_evaluation_rejects_bad_labels_and_preserves_previous_report(self):
        run = self.import_trial()
        path = "/api/trials/" + run["id"] + "/reports"
        body = {"truth_csv": "start_ms,end_ms\n1200,1700\n"}
        status, saved, _ = self.request("POST", path, body)
        self.assertEqual(status, 201, saved)
        for payload in [
            {}, {"truth_csv": None}, {**body, "extra": 1},
            {"truth_csv": "start_ms,end_ms\n1200,86400001\n"},
            {"truth_csv": "start_ms,end_ms\n1200,1700\n1600,1800\n"},
            {"truth_csv": "start_ms,end_ms\n1200,1700"},
            '{"truth_csv":"start_ms,end_ms\\n","truth_csv":"start_ms,end_ms\\n"}',
        ]:
            with self.subTest(payload=payload):
                self.assertEqual(self.request("POST", path, payload)[0], 400)
        self.assertEqual(self.request("GET", path)[1], {"reports": [saved]})
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)

    def test_evaluation_guards_and_session_eligibility(self):
        run = self.import_trial()
        path = "/api/trials/" + run["id"] + "/reports"
        body = {"truth_csv": "start_ms,end_ms\n1200,1700\n"}
        for headers, expected in [
            ({"Host": "untrusted.example"}, 403),
            ({"Origin": "https://untrusted.example"}, 403),
            ({"Content-Type": "text/plain"}, 415),
            ({"Content-Length": str(128 * 1024 + 1)}, 400),
        ]:
            with self.subTest(headers=headers):
                self.assertEqual(self.request("POST", path, "{}", headers)[0], expected)
        self.app.run_lock.acquire()
        try:
            self.assertEqual(self.request("POST", path, body)[0], 409)
        finally:
            self.app.run_lock.release()
        unknown = "/api/trials/" + "0" * 32 + "/reports"
        self.assertEqual(self.request("GET", unknown)[0], 404)
        self.assertEqual(self.request("POST", unknown, body)[0], 404)
        empty = self.import_trial(self.payload(events_csv=",".join(CSV_FIELDS) + "\n"))
        self.assertEqual(self.request("POST", "/api/trials/" + empty["id"] + "/reports", body)[0], 409)
        status, replay, _ = self.request("POST", "/api/runs", {"scenario_id": "lw20-mock"})
        self.assertEqual(status, 201, replay)
        replay_path = "/api/trials/" + replay["id"] + "/reports"
        self.assertEqual(self.request("GET", replay_path)[0], 409)
        self.assertEqual(self.request("POST", replay_path, body)[0], 409)
        self.assertEqual(self.request("GET", path)[1], {"reports": []})

    def test_evaluation_write_failure_and_report_limit_preserve_history(self):
        run = self.import_trial()
        path = "/api/trials/" + run["id"] + "/reports"
        body = {"truth_csv": "start_ms,end_ms\n1200,1700\n"}
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executescript("""
                CREATE TRIGGER fail_trial_report AFTER INSERT ON trial_reports
                BEGIN SELECT RAISE(ABORT, 'test report write failure'); END;
            """)
        self.assertEqual(self.request("POST", path, body)[0], 500)
        self.assertEqual(self.request("GET", path)[1], {"reports": []})
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DROP TRIGGER fail_trial_report")
        saved = []
        for _ in range(20):
            status, report, _ = self.request("POST", path, body)
            self.assertEqual(status, 201, report)
            saved.append(report)
        self.assertEqual(self.request("POST", path, body)[0], 409)
        self.assertEqual(self.request("GET", path)[1], {"reports": list(reversed(saved))})
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)

    def wait_event(self, process, log, event_name):
        deadline = time.monotonic() + 5
        events = []
        while time.monotonic() < deadline:
            if log.exists():
                content = log.read_text()
                complete = content[:content.rfind("\n") + 1]
                if complete:
                    events = parse_events(complete)
                    if any(event["event"] == event_name for event in events):
                        return
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                self.fail(f"Serial runner exited before {event_name}: {stdout}\n{stderr}")
            time.sleep(0.01)
        self.fail(f"Timed out waiting for {event_name}: {events}")


if __name__ == "__main__":
    unittest.main()
