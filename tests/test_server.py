"""Local service integration tests: HTTP -> C++ -> SQLite -> HTTP."""
import csv
from contextlib import closing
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
from sentry_server import Application, CSV_FIELDS, DEFAULT_CONFIG, SCENARIOS, create_server, parse_events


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
        self.assertEqual(run["sensors"], [])
        self.assertIsNone(run["registry_hash"])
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

    def test_lw20_protocol_mock_is_engine_owned_and_reopens_with_source(self):
        scenarios = {item["id"]: item for item in self.request("GET", "/api/scenarios")[1]["scenarios"]}
        self.assertEqual(scenarios["lw20-mock"]["sensors"], [
            {"sensor_id": "lw20", "registered_at_ms": 0, "config": DEFAULT_CONFIG}])
        run = self.run_scenario("lw20-mock")
        self.assertEqual(run["title"], "LW20/C protocol mock")
        self.assertEqual(run["duration_ms"], 3000)
        self.assertEqual(run["alert_count"], 1)
        self.assertEqual(run["sensors"], scenarios["lw20-mock"]["sensors"])
        self.assertEqual([event["event"] for event in run["events"]], [
            "OUTSIDE", "SENSOR_MISSING", "SENSOR_RECOVERED", "CHECKING",
            "ALERT_STARTED", "INSIDE", "ALERT_CLEARED", "SENSOR_ERROR",
            "SENSOR_RECOVERED", "OUTSIDE", "SENSOR_MISSING"])
        fixture = Path(__file__).resolve().parents[1] / "data/lw20_mock_frames.txt"
        self.assertEqual(run["source_hash"], hashlib.sha256(fixture.read_bytes()).hexdigest())
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)
        csv_body = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")[1]
        self.assertEqual(parse_events(csv_body.decode()), run["events"])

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
        registry = Path(self.temporary.name) / "changing-sensors.conf"
        engine = Path(self.temporary.name) / "sentry"
        original_replay = b"0 front 0.8\n200 front 0.7\n"
        original_registry = b"# Captured registry\r\n[front]\r\nzone_m=0.9\r\nmissing_after_ms=1400\r\n[rear]\r\n"
        original_engine = self.app.engine.read_bytes()
        replay.write_bytes(original_replay)
        config.write_text("zone_m=0.5\nmissing_after_ms=1700\n")
        registry.write_bytes(original_registry)
        engine.write_bytes(original_engine)
        engine.chmod(0o700)
        self.app.engine = engine
        execute = subprocess.run

        def change_originals_then_execute(*args, **kwargs):
            replay.write_text("0 rear 2\n")
            config.write_text("zone_m=2\n")
            registry.write_text("[replacement]\nzone_m=3\n")
            engine.write_bytes(b"changed during run")
            return execute(*args, **kwargs)

        fixture = {"id": "snapshot", "title": "Snapshot", "replay": str(replay),
                   "config": str(config), "sensors": str(registry)}
        with patch.dict(SCENARIOS, {"snapshot": fixture}), patch("sentry_server.subprocess.run", side_effect=change_originals_then_execute):
            run = self.run_scenario("snapshot")
        expected_config = {**DEFAULT_CONFIG, "zone_m": 0.5, "missing_after_ms": 1700}
        self.assertEqual(run["config"], expected_config)
        self.assertEqual(run["sensors"], [
            {"sensor_id": "front", "registered_at_ms": 0,
             "config": {**expected_config, "zone_m": 0.9, "missing_after_ms": 1400}},
            {"sensor_id": "rear", "registered_at_ms": 0, "config": expected_config},
        ])
        self.assertEqual(run["registry_hash"], hashlib.sha256(original_registry).hexdigest())
        self.assertEqual(run["source_hash"], hashlib.sha256(original_replay).hexdigest())
        self.assertEqual(run["engine_hash"], hashlib.sha256(original_engine).hexdigest())
        self.assertEqual(run["events"][-1]["event"], "ALERT_STARTED")
        self.assertEqual({e["sensor_id"] for e in run["events"]}, {"front"})
        self.assertEqual(Application(self.database).store.get(run["id"]), run)

    def test_registered_sensors_survive_history_and_export(self):
        run = self.run_scenario("registered")
        expected_sensors = [
            {"sensor_id": "north", "registered_at_ms": 0, "config": DEFAULT_CONFIG},
            {"sensor_id": "south", "registered_at_ms": 0,
             "config": {**DEFAULT_CONFIG, "zone_m": 2.0, "missing_after_ms": 1500}},
        ]
        self.assertEqual(run["sensors"], expected_sensors)
        registry_path = Path(__file__).resolve().parents[1] / SCENARIOS["registered"]["sensors"]
        self.assertEqual(run["registry_hash"], hashlib.sha256(registry_path.read_bytes()).hexdigest())
        self.assertEqual(run["duration_ms"], 2000)
        self.assertEqual(run["event_count"], 2)
        self.assertEqual(run["alert_count"], 0)
        self.assertEqual([(event["sensor_id"], event["timestamp_ms"], event["event"])
                          for event in run["events"]],
                         [("north", 1000, "SENSOR_MISSING"), ("south", 1500, "SENSOR_MISSING")])
        self.assertTrue(all(event["distance_m"] is None for event in run["events"]))
        self.assertEqual(Application(self.database).store.get(run["id"]), run)
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], run)
        self.assertEqual(self.request("GET", "/api/runs")[1]["runs"],
                         [{key: value for key, value in run.items() if key != "events"}])
        scenarios = {scenario["id"]: scenario for scenario in self.request("GET", "/api/scenarios")[1]["scenarios"]}
        self.assertEqual(scenarios["registered"]["sensors"], expected_sensors)
        self.assertEqual(scenarios["proximity"]["sensors"], [])
        self.assertEqual(scenarios["long-range"]["sensors"], [])
        status, content, _ = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")
        self.assertEqual(status, 200)
        rows = list(csv.DictReader(io.StringIO(content.decode())))
        self.assertEqual([(row["sensor_id"], row["timestamp_ms"]) for row in rows],
                         [("north", "1000"), ("south", "1500")])
        self.assertTrue(all(row["distance_m"] == "" for row in rows))

    def test_registered_sessions_without_events_are_saved(self):
        replay = Path(self.temporary.name) / "waiting.txt"
        fixture = {**SCENARIOS["registered"], "id": "waiting", "replay": str(replay)}
        with patch.dict(SCENARIOS, {"waiting": fixture}):
            for text, duration in [("TICK 999\n", 999), ("# No clock ticks or readings yet.\n", 0)]:
                with self.subTest(duration=duration):
                    replay.write_text(text)
                    run = self.run_scenario("waiting")
                    self.assertEqual(run["events"], [])
                    self.assertEqual(run["event_count"], 0)
                    self.assertEqual(run["alert_count"], 0)
                    self.assertEqual(run["duration_ms"], duration)
                    self.assertEqual([sensor["sensor_id"] for sensor in run["sensors"]], ["north", "south"])
                    self.assertEqual(Application(self.database).store.get(run["id"]), run)
                    status, content, _ = self.request("GET", "/api/runs/" + run["id"] + "/events.csv")
                    self.assertEqual(status, 200)
                    reader = csv.DictReader(io.StringIO(content.decode()))
                    self.assertEqual(reader.fieldnames, CSV_FIELDS)
                    self.assertEqual(list(reader), [])
        self.assertEqual(len(self.request("GET", "/api/runs")[1]["runs"]), 2)

    def test_registered_recovery_requires_new_nearby_readings(self):
        run = self.run_scenario("recovery")
        self.assertEqual(run["duration_ms"], 1900)
        self.assertEqual(run["event_count"], 9)
        self.assertEqual(run["alert_count"], 1)
        self.assertEqual(run["sensors"], [
            {"sensor_id": "north", "registered_at_ms": 0, "config": DEFAULT_CONFIG},
            {"sensor_id": "south", "registered_at_ms": 0,
             "config": {**DEFAULT_CONFIG, "zone_m": 2.0, "missing_after_ms": 1500}},
        ])
        events = run["events"]
        self.assertEqual([(event["sensor_id"], event["timestamp_ms"], event["event"])
                          for event in events], [
            ("north", 1000, "SENSOR_MISSING"),
            ("south", 1500, "SENSOR_MISSING"),
            ("north", 1600, "SENSOR_RECOVERED"),
            ("north", 1600, "CHECKING"),
            ("south", 1600, "SENSOR_RECOVERED"),
            ("south", 1600, "OUTSIDE"),
            ("north", 1700, "CHECKING"),
            ("north", 1800, "ALERT_STARTED"),
            ("north", 1900, "ALERT_CLEARED"),
        ])
        for event in events[:2]:
            self.assertEqual(event["health"], "MISSING")
            self.assertEqual(event["zone"], "UNKNOWN")
            self.assertIsNone(event["distance_m"])
        # Startup silence must not count as evidence of a nearby object.
        nearby = [event for event in events if event["event"] in {"CHECKING", "ALERT_STARTED"}]
        self.assertEqual([event["near_duration_ms"] for event in nearby], [0, 100, 200])
        self.assertTrue(all(not event["alert_active"] for event in events[:7]))
        self.assertTrue(events[7]["alert_active"])
        self.assertTrue(all(event["health"] == "HEALTHY" for event in events[2:]))
        self.assertEqual(events[-1]["zone"], "OUTSIDE")
        self.assertFalse(events[-1]["alert_active"])
        self.assertEqual(Application(self.database).store.get(run["id"]), run)
        status, fetched, _ = self.request("GET", "/api/runs/" + run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(fetched, run)

    def test_bad_registry_does_not_save_partial_session(self):
        registry = Path(self.temporary.name) / "invalid-sensors.conf"
        fixture = {**SCENARIOS["registered"], "id": "bad-registry", "sensors": str(registry)}
        # First case is an absent file; the rest are malformed complete registries.
        with patch.dict(SCENARIOS, {"bad-registry": fixture}):
            for text in [None, "[north]\n[north]\n", "[north]\nzone_m=nan\n",
                         "[north]\nmissing_after_ms=500\n", "zone_m=2\n[north]\n"]:
                with self.subTest(registry=text):
                    if text is not None:
                        registry.write_text(text)
                    self.assertEqual(self.request("POST", "/api/runs", {"scenario_id": "bad-registry"})[0], 500)
                    self.assertEqual(self.request("GET", "/api/runs")[1]["runs"], [])
        with closing(sqlite3.connect(self.database)) as connection, connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)

    def test_registered_overrides_and_discovered_sensors_use_correct_settings(self):
        replay = Path(self.temporary.name) / "mixed.txt"
        config = Path(self.temporary.name) / "mixed.conf"
        registry = Path(self.temporary.name) / "mixed-sensors.conf"
        replay.write_text("0 north 1.8\n0 south 1.8\n0 visitor 1.8\n200 north 1.8\nTICK 1400\n")
        config.write_text("zone_m=1.5\nmissing_after_ms=1400\n")
        registry.write_text("[north]\nzone_m=2\nmissing_after_ms=1200\n[south]\n")
        fixture = {"id": "mixed", "title": "Mixed sensors", "replay": str(replay),
                   "config": str(config), "sensors": str(registry)}
        with patch.dict(SCENARIOS, {"mixed": fixture}):
            run = self.run_scenario("mixed")
        self.assertEqual([(event["sensor_id"], event["event"]) for event in run["events"][:4]],
                         [("north", "CHECKING"), ("south", "OUTSIDE"),
                          ("visitor", "OUTSIDE"), ("north", "ALERT_STARTED")])
        expected_config = {**DEFAULT_CONFIG, "zone_m": 1.5, "missing_after_ms": 1400}
        self.assertEqual(run["config"], expected_config)
        self.assertEqual(run["sensors"], [
            {"sensor_id": "north", "registered_at_ms": 0,
             "config": {**expected_config, "zone_m": 2, "missing_after_ms": 1200}},
            {"sensor_id": "south", "registered_at_ms": 0, "config": expected_config},
        ])
        self.assertEqual({event["sensor_id"] for event in run["events"] if event["event"] == "SENSOR_MISSING"},
                         {"north", "south", "visitor"})

    def test_previous_database_schema_is_migrated_without_losing_history(self):
        legacy_database = Path(self.temporary.name) / "legacy.sqlite3"
        old_id = "a" * 32
        old_config = {**DEFAULT_CONFIG, "zone_m": 2.5}
        old_event = {
            "seq": 0, "timestamp_ms": 50, "sensor_id": "original", "event": "OUTSIDE",
            "distance_m": 3.0, "distance_raw": "3", "validity": "VALID", "health": "HEALTHY",
            "zone": "OUTSIDE", "alert_active": False, "near_duration_ms": 0, "message": "Saved before registration",
        }
        old_metadata = {
            "id": old_id, "scenario_id": "original-scenario", "title": "Existing session",
            "created_at": "2026-09-19T10:00:00.000+00:00", "duration_ms": 100,
            "event_count": 1, "alert_count": 0, "config": old_config,
            "source_hash": "b" * 64, "engine_hash": "c" * 64,
        }
        with closing(sqlite3.connect(legacy_database)) as connection, connection:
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
                100, 1, 0, json.dumps(old_config), old_metadata["source_hash"], old_metadata["engine_hash"],
            ))
            connection.execute("INSERT INTO events VALUES (?,?,?)", (old_id, 0, json.dumps(old_event)))
        migrated = Application(legacy_database)
        expected = {**old_metadata, "sensors": [], "registry_hash": None, "events": [old_event]}
        self.assertEqual(migrated.store.get(old_id), expected)
        self.assertEqual(Application(legacy_database).store.get(old_id), expected)
        self.app.store = migrated.store
        self.assertEqual(self.request("GET", "/api/runs/" + old_id)[1], expected)
        self.assertEqual(self.request("GET", "/api/runs")[1]["runs"],
                         [{key: value for key, value in expected.items() if key != "events"}])
        new_run = self.run_scenario("registered")
        restarted = Application(legacy_database)
        self.assertEqual(restarted.store.get(old_id), expected)
        self.assertEqual(restarted.store.get(new_run["id"]), new_run)
        self.assertEqual(len(restarted.store.list_runs()), 2)


if __name__ == "__main__":
    unittest.main()
