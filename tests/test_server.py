"""Local service integration tests: HTTP -> C++ -> SQLite -> HTTP."""
import csv
import hashlib
import http.client
import io
import json
from pathlib import Path
import sqlite3
import sys
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from sentry_server import Application, SCENARIOS, create_server, parse_events


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary.name) / "history.sqlite3"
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
            data = response.read()
            if "application/json" in response.getheader("Content-Type", ""):
                data = json.loads(data)
            return response.status, data, dict(response.getheaders())
        finally:
            connection.close()

    def run_scenario(self, scenario="long-range"):
        status, run, _ = self.request("POST", "/api/runs", {"scenario_id": scenario})
        self.assertEqual(status, 201, run)
        return run

    def test_full_flow_and_database_persistence(self):
        self.assertEqual(self.request("GET", "/api/runs")[1], {"runs": []})
        run = self.run_scenario()
        self.assertEqual(run["event_count"], 18)
        self.assertEqual(run["alert_count"], 1)
        self.assertEqual(run["config"]["zone_m"], 6000)
        self.assertEqual(run["duration_ms"], 2700)
        missing = next(e for e in run["events"] if e["sensor_id"] == "north" and e["event"] == "SENSOR_MISSING")
        self.assertTrue(missing["alert_active"])
        self.assertEqual(missing["zone"], "UNKNOWN")
        self.assertIsNone(missing["distance_m"])
        restored = Application(self.database).store.get(run["id"])
        self.assertEqual(restored, run)
        status, fetched, _ = self.request("GET", "/api/runs/" + run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(fetched, run)
        listed = self.request("GET", "/api/runs")[1]["runs"]
        self.assertEqual(len(listed), 1)
        self.assertNotIn("events", listed[0])
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 18)
        finally:
            connection.close()

    def test_both_scenarios_are_isolated(self):
        first = self.run_scenario("proximity")
        second = self.run_scenario("long-range")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["alert_count"], 2)
        self.assertEqual({e["sensor_id"] for e in first["events"]}, {"front", "rear"})
        self.assertEqual({e["sensor_id"] for e in second["events"]}, {"north", "south"})
        self.assertEqual(len(self.request("GET", "/api/runs")[1]["runs"]), 2)

    def test_csv_export_matches_engine_values(self):
        run = self.run_scenario()
        status, data, headers = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        rows = list(csv.DictReader(io.StringIO(data.decode())))
        self.assertEqual(len(rows), len(run["events"]))
        self.assertTrue(all(None not in row for row in rows))
        self.assertEqual([int(row["timestamp_ms"]) for row in rows], [e["timestamp_ms"] for e in run["events"]])
        self.assertTrue(any(row["event"] == "ALERT_STARTED" and row["alert_active"] == "true" for row in rows))

    def test_static_and_health(self):
        for path, expected in [("/", b"Monitoring console"), ("/app.js", b"renderChart"), ("/style.css", b"--accent")]:
            status, body, headers = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertIn(expected, body)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.request("GET", "/api/health")[1]["status"], "ready")
        self.assertEqual(self.request("GET", "/api/scenarios")[1]["scenarios"][1]["config"]["zone_m"], 6000)

    def test_bad_requests_do_not_create_history(self):
        for body in [{"scenario_id": "../../etc/passwd"}, {"scenario_id": []}, {},
                     {"scenario_id": "proximity", "command": "anything"}, "not json", "[]"]:
            with self.subTest(body=body):
                self.assertEqual(self.request("POST", "/api/runs", body)[0], 400)
        self.assertEqual(self.request("POST", "/api/runs", "x" * 5000)[0], 400)
        self.assertEqual(self.request("POST", "/api/runs", "{}", {"Content-Type":"text/plain"})[0], 415)
        self.assertEqual(self.request("GET", "/api/runs")[1]["runs"], [])

    def test_host_and_origin_checks(self):
        self.assertEqual(self.request("GET", "/api/runs", headers={"Host":"untrusted.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/runs", {"scenario_id":"proximity"}, {"Origin":"https://untrusted.example"})[0], 403)
        status = self.request("POST", "/api/runs", {"scenario_id":"proximity"}, {"Origin":f"http://127.0.0.1:{self.port}"})[0]
        self.assertEqual(status, 201)

    def test_missing_run_and_static_traversal(self):
        for path in ["/api/runs/" + "0"*32, "/../AGENTS.md", "/%2e%2e/AGENTS.md", "/python/sentry_server.py"]:
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_engine_failure_and_concurrent_run(self):
        self.app.engine = Path(self.temporary.name) / "missing-engine"
        self.assertEqual(self.request("POST", "/api/runs", {"scenario_id":"proximity"})[0], 500)
        self.assertEqual(self.request("GET", "/api/runs")[1]["runs"], [])
        self.app.run_lock.acquire()
        try:
            self.assertEqual(self.request("POST", "/api/runs", {"scenario_id":"proximity"})[0], 409)
        finally:
            self.app.run_lock.release()

    def test_nonfinite_events_are_strict_json(self):
        text = "timestamp_ms,sensor_id,event,distance_m,validity,health,zone,alert_active,near_duration_ms,message\n0,front,SENSOR_ERROR,nan,NON_FINITE,INVALID,UNKNOWN,false,0,Invalid distance\n"
        event = parse_events(text)[0]
        self.assertIsNone(event["distance_m"])
        self.assertEqual(event["distance_raw"], "nan")
        json.dumps(event, allow_nan=False)

    def test_silent_final_tick_is_part_of_duration(self):
        replay = Path(self.temporary.name) / "silence.txt"
        replay.write_text("0 front 2.0\nTICK 1000\nTICK 5000\n")
        fixture = {"id": "silence", "title": "Silence", "replay": str(replay), "config": None}
        with patch.dict(SCENARIOS, {"silence": fixture}):
            run = self.run_scenario("silence")
        self.assertEqual(run["duration_ms"], 5000)
        self.assertEqual(run["events"][-1]["timestamp_ms"], 1000)

    def test_inputs_and_metadata_use_same_snapshot(self):
        replay = Path(self.temporary.name) / "changing.txt"
        config = Path(self.temporary.name) / "changing.conf"
        engine = Path(self.temporary.name) / "sentry"
        original_replay = b"0 front 0.8\n200 front 0.7\n"
        original_engine = self.app.engine.read_bytes()
        replay.write_bytes(original_replay)
        config.write_text("zone_m=1\n")
        engine.write_bytes(original_engine)
        engine.chmod(0o700)
        self.app.engine = engine
        execute = subprocess.run

        def change_originals_then_execute(*args, **kwargs):
            replay.write_text("0 rear 2\n")
            config.write_text("zone_m=2\n")
            engine.write_bytes(b"changed during run")
            return execute(*args, **kwargs)

        fixture = {"id": "snapshot", "title": "Snapshot", "replay": str(replay), "config": str(config)}
        with patch.dict(SCENARIOS, {"snapshot": fixture}), patch("sentry_server.subprocess.run", side_effect=change_originals_then_execute):
            run = self.run_scenario("snapshot")
        self.assertEqual(run["config"]["zone_m"], 1)
        self.assertEqual(run["source_hash"], hashlib.sha256(original_replay).hexdigest())
        self.assertEqual(run["engine_hash"], hashlib.sha256(original_engine).hexdigest())
        self.assertEqual(run["events"][-1]["event"], "ALERT_STARTED")
        self.assertEqual({e["sensor_id"] for e in run["events"]}, {"front"})


if __name__ == "__main__":
    unittest.main()
