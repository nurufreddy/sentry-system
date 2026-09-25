"""Streaming integration checks: C++ process -> SQLite -> local HTTP API."""
import hashlib
from contextlib import closing
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
STREAM_ENGINE = ROOT / "build/stream_demo"
sys.path.insert(0, str(ROOT / "python"))
from sentry_server import Application, CSV_FIELDS, DEFAULT_CONFIG, Store, create_server, parse_events


class StreamStoreTests(unittest.TestCase):
    def test_appends_are_atomic_ordered_and_terminal_history_is_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "history.sqlite3")
            run_id = "1" * 32
            metadata = {
                "id": run_id, "scenario_id": "stream-two-sensor", "title": "Two-sensor stream",
                "created_at": "2026-09-22T00:00:00+00:00", "duration_ms": 0,
                "event_count": 0, "alert_count": 0, "config": DEFAULT_CONFIG,
                "sensors": [], "registry_hash": None, "source_hash": "a" * 64,
                "engine_hash": "b" * 64, "kind": "stream", "status": "running",
                "error": None, "ended_at": None, "sources": [], "profile": "two-sensor",
            }
            store.save(metadata, [])
            event = parse_events(
                ",".join(CSV_FIELDS) + "\n"
                "100,south,OUTSIDE,2.5,VALID,HEALTHY,OUTSIDE,false,0,Object outside monitoring zone\n"
            )[0]
            store.append_stream(run_id, [event])
            before = store.get(run_id)
            self.assertEqual(before["event_count"], 1)
            self.assertEqual(before["duration_ms"], 100)
            next_event = {**event, "seq": 1, "timestamp_ms": 200,
                          "event": "ALERT_STARTED", "alert_active": True}
            for invalid in ({**event, "seq": 3, "timestamp_ms": 300},
                            {**event, "seq": 2, "timestamp_ms": 199},
                            {**event, "seq": 2, "timestamp_ms": 300, "distance_m": float("nan")}):
                with self.subTest(invalid=invalid):
                    with self.assertRaises(ValueError):
                        store.append_stream(run_id, [next_event, invalid])
                    self.assertEqual(store.get(run_id), before)
            store.append_stream(run_id, [next_event])
            after = store.get(run_id)
            self.assertEqual(after["event_count"], 2)
            self.assertEqual(after["alert_count"], 1)
            self.assertEqual(after["duration_ms"], 200)
            store.finish_stream(run_id, "stopped")
            stopped = store.get(run_id)
            with self.assertRaises(ValueError):
                store.append_stream(run_id, [{**event, "seq": 2, "timestamp_ms": 300}])
            store.finish_stream(run_id, "failed", "Late failure must not replace the terminal state")
            store.recover_streams()
            self.assertEqual(store.get(run_id), stopped)


class StreamServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run([str(STREAM_ENGINE), "--describe"], capture_output=True,
                                check=True, timeout=5)
        cls.descriptor_bytes = result.stdout
        cls.descriptor = json.loads(result.stdout)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = Path(self.temporary.name) / "history.sqlite3"
        self.server = None
        self.start_server()
        self.addCleanup(self.close_server)

    def start_server(self, stream_engine=None, app=None):
        self.app = app or Application(self.database, stream_engine=stream_engine)
        self.server = create_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def close_server(self):
        if self.server is not None:
            server, self.server = self.server, None
            server.shutdown()
            try:
                server.server_close()
            finally:
                self.thread.join(timeout=5)
            self.assertFalse(self.thread.is_alive(), "HTTP server did not stop")

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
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

    def start_stream(self):
        status, run, _ = self.request("POST", "/api/streams", {})
        self.assertEqual(status, 202, run)
        self.assertEqual(run["kind"], "stream")
        return run

    def wait_run(self, run_id, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.app.store.get(run_id)
            if run is not None and predicate(run):
                return run
            time.sleep(0.02)
        self.fail(f"Stream did not reach the expected state: {self.app.store.get(run_id)}")

    def wait_terminal(self, run_id):
        return self.wait_run(run_id, lambda run: run["status"] != "running"
                             and self.app.streams.active() is None)

    def stop_stream(self, run_id):
        status, run, _ = self.request("POST", f"/api/streams/{run_id}/stop", {})
        self.assertEqual(status, 202, run)
        return self.wait_terminal(run_id)

    def assert_consistent(self, run):
        events = run["events"]
        self.assertEqual(run["event_count"], len(events))
        self.assertEqual([event["seq"] for event in events], list(range(len(events))))
        timestamps = [event["timestamp_ms"] for event in events]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertGreaterEqual(run["duration_ms"], max(timestamps, default=0))
        self.assertEqual(run["alert_count"], sum(event["event"] == "ALERT_STARTED" for event in events))

    def test_selected_profile_is_snapshotted_and_saved(self):
        status, catalog, _ = self.request("GET", "/api/stream-profiles")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in catalog["profiles"]], ["two-sensor", "fault-recovery"])
        status, run, _ = self.request("POST", "/api/streams", {"profile_id": "fault-recovery"})
        self.assertEqual(status, 202, run)
        self.assertEqual(run["profile"], "fault-recovery")
        self.assertEqual(run["scenario_id"], "stream-fault-recovery")
        self.assertEqual([item["sensor_id"] for item in run["sensors"]], ["east", "west"])
        final = self.wait_terminal(run["id"])
        self.assertEqual(final["status"], "completed", final)
        self.assert_consistent(final)
        east = [event["event"] for event in final["events"] if event["sensor_id"] == "east"]
        self.assertEqual(east, ["SENSOR_MISSING", "SENSOR_RECOVERED", "CHECKING", "SENSOR_ERROR",
                                "SENSOR_RECOVERED", "CHECKING", "ALERT_STARTED", "ALERT_CLEARED",
                                "SENSOR_MISSING"])
        described = subprocess.run([str(STREAM_ENGINE), "--describe", "--profile",
                                    str(ROOT / "data/stream_profiles/fault_recovery.conf")],
                                   capture_output=True, check=True, timeout=5).stdout
        self.assertEqual(final["source_hash"], hashlib.sha256(described).hexdigest())
        self.assertEqual(final["sources"], json.loads(described)["sources"])
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], final)

    def test_incremental_events_complete_and_survive_reopen_and_export(self):
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
        run = self.start_stream()
        self.wait_run(run["id"], lambda current: current["event_count"] > 0)
        status, partial, _ = self.request("GET", "/api/runs/" + run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(partial["status"], "running")
        self.assertIsNone(partial["ended_at"])
        self.assertIsNone(partial["error"])
        self.assert_consistent(partial)
        self.assertEqual(self.request("GET", "/api/streams/active")[1]["run"]["id"], run["id"])
        with closing(sqlite3.connect(self.database)) as connection, connection:
            count = connection.execute("SELECT COUNT(*) FROM events WHERE run_id=?", (run["id"],)).fetchone()[0]
        self.assertGreaterEqual(count, partial["event_count"])
        # Opening history for inspection must not recover or stop the current worker.
        reader = Application(self.database)
        self.assertEqual(reader.store.get(run["id"])["status"], "running")

        completed = self.wait_terminal(run["id"])
        self.assertEqual(completed["status"], "completed", completed)
        self.assertIsNone(completed["error"])
        self.assertTrue(completed["ended_at"])
        self.assert_consistent(completed)
        self.assertEqual(completed["events"][:len(partial["events"])], partial["events"])
        self.assertEqual(completed["config"], self.descriptor["config"])
        self.assertEqual(completed["sensors"], self.descriptor["sensors"])
        self.assertEqual(completed["sources"], self.descriptor["sources"])
        self.assertEqual(completed["profile"], self.descriptor["profile"])
        self.assertEqual(completed["source_hash"], hashlib.sha256(self.descriptor_bytes).hexdigest())
        self.assertEqual(completed["engine_hash"], hashlib.sha256(STREAM_ENGINE.read_bytes()).hexdigest())
        for sensor_id in ("north", "south"):
            events = [event for event in completed["events"] if event["sensor_id"] == sensor_id]
            self.assertEqual(events[-1]["event"], "SENSOR_MISSING")
            self.assertIsNone(events[-1]["distance_m"])
            last_reading = max(event["timestamp_ms"] for event in events if event["distance_m"] is not None)
            self.assertGreaterEqual(events[-1]["timestamp_ms"] - last_reading, 1000)

        status, content, headers = self.request("GET", f"/api/runs/{run['id']}/events.csv")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(parse_events(content.decode()), completed["events"])
        self.assertEqual(reader.store.get(run["id"]), completed)
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], completed)
        listed = self.request("GET", "/api/runs")[1]["runs"]
        self.assertEqual(listed, [{key: value for key, value in completed.items() if key != "events"}])
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})

    def test_stop_keeps_prefix_and_releases_shared_run_lock(self):
        self.app.run_lock.acquire()
        try:
            self.assertEqual(self.request("POST", "/api/streams", {})[0], 409)
        finally:
            self.app.run_lock.release()
        run = self.start_stream()
        partial = self.wait_run(run["id"], lambda current: current["event_count"] > 0)
        self.assertEqual(self.request("POST", "/api/streams", {})[0], 409)
        self.assertEqual(self.request("POST", "/api/runs", {"scenario_id": "proximity"})[0], 409)
        stopped = self.stop_stream(run["id"])
        self.assertEqual(stopped["status"], "stopped", stopped)
        self.assertTrue(stopped["ended_at"])
        self.assertIsNone(stopped["error"])
        self.assert_consistent(stopped)
        self.assertEqual(stopped["events"][:len(partial["events"])], partial["events"])
        # Stopping a session must not invent sensor loss. Genuine timeouts are still
        # possible if the test process is descheduled for more than a second.
        last_readings = {"north": 0, "south": 0}
        for event in stopped["events"]:
            if event["event"] == "SENSOR_MISSING":
                self.assertGreaterEqual(event["timestamp_ms"] - last_readings[event["sensor_id"]], 1000)
            if event["distance_m"] is not None:
                last_readings[event["sensor_id"]] = event["timestamp_ms"]
        status, again, _ = self.request("POST", f"/api/streams/{run['id']}/stop", {})
        self.assertEqual(status, 202)
        self.assertEqual(again, stopped)
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
        status, replay, _ = self.request("POST", "/api/runs", {"scenario_id": "proximity"})
        self.assertEqual(status, 201, replay)
        for key in ("kind", "status", "error", "ended_at", "sources", "profile"):
            self.assertNotIn(key, replay)
        self.assertEqual(self.request("POST", f"/api/streams/{replay['id']}/stop", {})[0], 409)

    def test_validation_and_origin_fail_without_creating_history(self):
        missing_stop = "/api/streams/" + "0" * 32 + "/stop"
        for path in ("/api/streams", missing_stop):
            for body in ({"command": "anything"}, {"scenario_id": "proximity"}, "[]",
                         "not json", "x" * 5000, None):
                with self.subTest(path=path, body=body):
                    self.assertEqual(self.request("POST", path, body)[0], 400)
            self.assertEqual(self.request("POST", path, "{}", {"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(self.request("POST", path, {}, {"Origin": "https://untrusted.example"})[0], 403)
        self.assertEqual(self.request("GET", "/api/streams/active", headers={"Host": "untrusted.example"})[0], 403)
        self.assertEqual(self.request("POST", missing_stop, {})[0], 404)
        for profile_id in ("missing", "../../outside", 5):
            self.assertEqual(self.request("POST", "/api/streams", {"profile_id": profile_id})[0], 400)
        self.assertEqual(self.request("GET", "/api/runs")[1], {"runs": []})

    def engine_fixture(self, name, suffix, exit_code):
        path = Path(self.temporary.name) / name
        contents = ",".join(CSV_FIELDS) + "\n0,south,OUTSIDE,2.5,VALID,HEALTHY,OUTSIDE,false,0,Object outside monitoring zone\n" + suffix
        path.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "if sys.argv[1:] == ['--describe']:\n"
            f"    sys.stdout.write({self.descriptor_bytes.decode()!r})\n"
            "    sys.exit(0)\n"
            "path = sys.argv[sys.argv.index('--events') + 1]\n"
            "with open(path, 'x') as output:\n"
            f"    output.write({contents!r})\n"
            "sys.stderr.write('injected fixture failure\\n')\n"
            f"sys.exit({exit_code})\n"
        )
        path.chmod(0o700)
        return path

    def test_engine_failure_and_malformed_output_preserve_valid_prefix(self):
        for name, suffix, exit_code in (("engine-failure", "", 1), ("bad-output", "broken\n", 0)):
            with self.subTest(name=name):
                self.close_server()
                self.start_server(stream_engine=self.engine_fixture(name, suffix, exit_code))
                run = self.start_stream()
                failed = self.wait_terminal(run["id"])
                self.assertEqual(failed["status"], "failed", failed)
                self.assertTrue(failed["error"])
                self.assertTrue(failed["ended_at"])
                self.assert_consistent(failed)
                self.assertEqual(len(failed["events"]), 1)
                self.assertEqual(failed["events"][0]["event"], "OUTSIDE")
                self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
                self.assertEqual(self.request("POST", "/api/runs", {"scenario_id": "registered"})[0], 201)

    def test_missing_engine_fails_before_creating_history(self):
        self.close_server()
        self.start_server(stream_engine=Path(self.temporary.name) / "missing-engine")
        self.assertEqual(self.request("POST", "/api/streams", {})[0], 500)
        self.assertEqual(self.request("GET", "/api/runs")[1], {"runs": []})
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
        self.assertEqual(self.request("POST", "/api/runs", {"scenario_id": "registered"})[0], 201)

    def test_restart_recovers_running_history_only_when_server_activates(self):
        run = self.start_stream()
        self.wait_run(run["id"], lambda current: current["event_count"] > 0)
        stopped = self.stop_stream(run["id"])
        self.close_server()
        # Model a crashed service's retained row without leaking an actual process.
        with closing(sqlite3.connect(self.database)) as connection, connection:
            details = json.loads(connection.execute("SELECT stream_json FROM runs WHERE id=?", (run["id"],)).fetchone()[0])
            details.update(status="running", error=None, ended_at=None)
            connection.execute("UPDATE runs SET stream_json=? WHERE id=?", (json.dumps(details), run["id"]))
        reader = Application(self.database)
        self.assertEqual(reader.store.get(run["id"])["status"], "running")
        self.start_server(app=reader)
        recovered = self.request("GET", "/api/runs/" + run["id"])[1]
        self.assertEqual(recovered["status"], "failed")
        self.assertTrue(recovered["error"])
        self.assertTrue(recovered["ended_at"])
        self.assertEqual(recovered["events"], stopped["events"])
        self.assert_consistent(recovered)
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
        self.assertEqual(self.request("POST", "/api/runs", {"scenario_id": "registered"})[0], 201)

    def test_second_server_cannot_own_database_or_recover_active_worker(self):
        run = self.start_stream()
        self.wait_run(run["id"], lambda current: current["event_count"] > 0)
        second = Application(self.database)
        try:
            with self.assertRaises(RuntimeError):
                extra = create_server(second, 0)
                extra.server_close()
        finally:
            second.close()
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1]["status"], "running")
        self.assertEqual(self.request("GET", "/api/streams/active")[1]["run"]["id"], run["id"])
        self.assertEqual(self.stop_stream(run["id"])["status"], "stopped")

    def test_server_close_stops_worker_and_releases_database(self):
        run = self.start_stream()
        partial = self.wait_run(run["id"], lambda current: current["event_count"] > 0)
        self.close_server()
        restored = Application(self.database)
        stopped = restored.store.get(run["id"])
        self.assertEqual(stopped["status"], "stopped")
        self.assertIsNone(stopped["error"])
        self.assert_consistent(stopped)
        self.assertEqual(stopped["events"][:len(partial["events"])], partial["events"])
        self.start_server(app=restored)
        self.assertEqual(self.request("GET", "/api/streams/active")[1], {"run": None})
        self.assertEqual(self.request("GET", "/api/runs/" + run["id"])[1], stopped)


if __name__ == "__main__":
    unittest.main()
