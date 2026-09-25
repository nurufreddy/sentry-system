"""Streaming CLI and event-file checks using only the Python standard library."""
import csv
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest

try:
    import resource
except ImportError:
    resource = None

BINARY = Path(sys.argv.pop(1)).resolve()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sentry_server import CSV_FIELDS, parse_events


class StreamCommandLineTests(unittest.TestCase):
    def run_cli(self, *args, cwd=ROOT, **kwargs):
        return subprocess.run([str(BINARY), *map(str, args)], text=True,
                              capture_output=True, cwd=cwd, timeout=30, **kwargs)

    def assert_not_started(self, result):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(result.stderr.strip(), "Failures should explain the error")
        self.assertNotIn("starting simulated streams", result.stdout)
        self.assertNotRegex(result.stdout, r"\[\d+ ms\]")

    def test_help_does_not_start_or_create_history(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_cli("--help", cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--events", result.stdout)
            self.assertNotIn("starting simulated streams", result.stdout)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_describe_reports_profile_without_starting_or_creating_history(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_cli("--describe", cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            profile = json.loads(result.stdout)
            self.assertEqual(profile["profile"], "two-sensor")
            self.assertEqual(profile["timestamp_unit"], "ms")
            self.assertEqual([sensor["sensor_id"] for sensor in profile["sensors"]], ["north", "south"])
            self.assertEqual([source["first_reading_ms"] for source in profile["sources"]], [1200, 0])
            self.assertEqual([source["sample_interval_ms"] for source in profile["sources"]], [150, 250])
            self.assertTrue(all(sensor["config"] == profile["config"] and sensor["registered_at_ms"] == 0
                                for sensor in profile["sensors"]))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_file_profile_changes_sources_and_fault_transitions(self):
        profile_path = ROOT / "data/stream_profiles/fault_recovery.conf"
        described = self.run_cli("--describe", "--profile", profile_path)
        self.assertEqual(described.returncode, 0, described.stderr)
        profile = json.loads(described.stdout)
        self.assertEqual(profile["profile"], "fault-recovery")
        self.assertEqual([source["sensor_id"] for source in profile["sources"]], ["east", "west"])
        self.assertEqual(profile["sources"][0]["distances_m"], [0.8, 9, 0.7, 0.6, 2])
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "events.csv"
            result = self.run_cli("--profile", profile_path, "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            events = parse_events(log.read_text())
            east = [event["event"] for event in events if event["sensor_id"] == "east"]
            self.assertEqual(east, ["SENSOR_MISSING", "SENSOR_RECOVERED", "CHECKING", "SENSOR_ERROR",
                                    "SENSOR_RECOVERED", "CHECKING", "ALERT_STARTED", "ALERT_CLEARED",
                                    "SENSOR_MISSING"])
            self.assertEqual(events[-1]["event"], "SENSOR_MISSING")
            self.assertEqual({event["sensor_id"] for event in events}, {"east", "west"})

    def test_custom_monitor_settings_and_silent_sensor_are_effective(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path = root / "custom.conf"
            profile_path.write_text(
                "[profile]\nid=custom\n[monitor]\nmax_distance_m=20\nzone_m=10\n"
                "required_duration_ms=100\nmax_sample_gap_ms=700\nmissing_after_ms=1200\n"
                "[sensor near]\nfirst_reading_ms=0\nsample_interval_ms=150\n"
                "distances_m=5,4,11\n[sensor silent]\nfirst_reading_ms=0\n"
                "sample_interval_ms=100\ndistances_m=\n"
            )
            described = self.run_cli("--profile", profile_path, "--describe")
            self.assertEqual(described.returncode, 0, described.stderr)
            definition = json.loads(described.stdout)
            self.assertEqual(definition["config"]["zone_m"], 10)
            self.assertEqual(definition["config"]["required_duration_ms"], 100)
            self.assertEqual(definition["sources"][1]["distances_m"], [])
            log = root / "events.csv"
            result = self.run_cli("--events", log, "--profile", profile_path)
            self.assertEqual(result.returncode, 0, result.stderr)
            events = parse_events(log.read_text())
            near = [event["event"] for event in events if event["sensor_id"] == "near"]
            self.assertEqual(near, ["CHECKING", "ALERT_STARTED", "ALERT_CLEARED", "SENSOR_MISSING"])
            silent = [event for event in events if event["sensor_id"] == "silent"]
            self.assertEqual([event["event"] for event in silent], ["SENSOR_MISSING"])
            self.assertGreaterEqual(silent[0]["timestamp_ms"], 1200)

    def test_bad_file_profile_fails_before_event_log_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / "profile.conf"
            log = root / "events.csv"
            base = ("[profile]\nid=custom\n[monitor]\nzone_m=1\n"
                    "[sensor east]\nfirst_reading_ms=0\nsample_interval_ms=100\n"
                    "distances_m=0.8,2\n")
            invalid = (base.replace("id=custom", "id=bad,name"),
                       base.replace("sample_interval_ms=100", "sample_interval_ms=0"),
                       base.replace("distances_m=0.8,2", "distances_m=nan"),
                       base.replace("zone_m=1", "zone_m=500"),
                       base.replace("first_reading_ms=0", "first_reading_ms=11900"),
                       base + "[sensor east]\nfirst_reading_ms=0\n",
                       base.replace("distances_m=0.8,2\n", ""))
            for contents in invalid:
                with self.subTest(contents=contents):
                    profile.write_text(contents)
                    self.assert_not_started(self.run_cli("--profile", profile, "--events", log))
                    self.assertFalse(log.exists())
            self.assertEqual(set(root.iterdir()), {profile})

    def test_sigterm_closes_csv_and_reports_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "interrupted.csv"
            process = subprocess.Popen([str(BINARY), "--events", str(log)],
                                       text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if log.exists() and log.read_text().count("\n") >= 2:
                        break
                    if process.poll() is not None:
                        self.fail("Stream ended before its first measurement")
                    time.sleep(0.01)
                else:
                    self.fail("Stream did not produce a first measurement")
                if process.poll() is not None:
                    self.skipTest("Simulation completed before the signal could be sent")
                process.terminate()
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
                self.assertIn("stopped by request", stdout)
                self.assertNotIn("Observation complete", stdout)
                self.assertTrue(log.read_text().endswith("\n"))
                self.assertTrue(parse_events(log.read_text()))
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()

    def test_invalid_arguments_fail_before_creating_history(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "events.csv"
            other = Path(directory) / "other.csv"
            cases = [
                ("--unknown",), ("unexpected",), ("--events",),
                ("--events", ""), ("--events", "--help"),
                ("--events", log, "--events", other),
                ("--events", log, "--unknown"),
                ("--unknown", "--events", log),
                ("--events", log, "unexpected"),
                ("--help", "--events", log),
                ("--events", log, "--help"),
                ("--help", "--help"), ("--help", "unexpected"),
                ("--describe", "--events", log), ("--events", log, "--describe"),
            ]
            for args in cases:
                with self.subTest(args=args):
                    self.assert_not_started(self.run_cli(*args, cwd=directory))
                    self.assertEqual(list(Path(directory).iterdir()), [])

    def test_logged_events_match_terminal_and_service_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "stream events.csv"
            result = self.run_cli("--events", log, cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Observation complete; stream demo stopped.", result.stdout)
            contents = log.read_text()

        reader = csv.DictReader(io.StringIO(contents))
        self.assertEqual(reader.fieldnames, CSV_FIELDS)
        rows = list(reader)
        self.assertTrue(rows)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        events = parse_events(contents)
        self.assertEqual(len(events), len(rows))
        timestamps = [event["timestamp_ms"] for event in events]
        self.assertEqual(timestamps, sorted(timestamps))

        pattern = re.compile(
            r"\[(\d+) ms\] (\S+) (\S+) \| health=(\S+) zone=(\S+) "
            r"alert=(on|off)(?: distance=(\S+) m)? \| (.*)"
        )
        terminal_lines = [line for line in result.stdout.splitlines() if line.startswith("[")]
        self.assertEqual(len(terminal_lines), len(events))
        for line, event in zip(terminal_lines, events):
            match = pattern.fullmatch(line)
            self.assertIsNotNone(match, line)
            timestamp, sensor_id, kind, health, zone, alert, distance, message = match.groups()
            self.assertEqual(int(timestamp), event["timestamp_ms"])
            self.assertEqual(sensor_id, event["sensor_id"])
            self.assertEqual(kind, event["event"])
            self.assertEqual(health, event["health"])
            self.assertEqual(zone, event["zone"])
            self.assertEqual(alert == "on", event["alert_active"])
            self.assertEqual(float(distance) if distance is not None else None, event["distance_m"])
            self.assertEqual(message, event["message"])

        expected_distances = {"north": [0.8, 0.7, 0.6, 2.0],
                              "south": [2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4]}
        self.assertEqual({event["sensor_id"] for event in events}, set(expected_distances))
        for sensor_id, distances in expected_distances.items():
            sensor_events = [event for event in events if event["sensor_id"] == sensor_id]
            # Recovery can accompany a measurement's normal event; count each input once.
            readings = [event for event in sensor_events if event["distance_m"] is not None
                        and event["event"] != "SENSOR_RECOVERED"]
            self.assertEqual([event["distance_m"] for event in readings], distances)
            missing = sensor_events[-1]
            self.assertEqual(missing["event"], "SENSOR_MISSING")
            self.assertGreaterEqual(missing["timestamp_ms"] - readings[-1]["timestamp_ms"], 1000)
            self.assertFalse(missing["alert_active"])

        for event in events:
            if event["event"] == "SENSOR_MISSING":
                self.assertEqual(event["distance_raw"], "")
                self.assertIsNone(event["distance_m"])
                self.assertEqual(event["validity"], "UNKNOWN")
                self.assertEqual(event["health"], "MISSING")
                self.assertEqual(event["zone"], "UNKNOWN")

    def test_no_arguments_preserve_terminal_only_demo(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_cli(cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("north and south registered; starting simulated streams...", result.stdout)
            self.assertIn("Both simulated streams finished; observing silence for 1000 ms...", result.stdout)
            self.assertIn("Observation complete; stream demo stopped.", result.stdout)
            self.assertRegex(result.stdout, r"north SENSOR_MISSING")
            self.assertRegex(result.stdout, r"south SENSOR_MISSING")
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_existing_files_and_directories_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "events.csv"
            original = b"previous session\n\x00preserve all bytes\n"
            log.write_bytes(original)
            self.assert_not_started(self.run_cli("--events", log))
            self.assertEqual(log.read_bytes(), original)
            empty = root / "empty.csv"
            empty.touch()
            self.assert_not_started(self.run_cli("--events", empty))
            self.assertEqual(empty.read_bytes(), b"")
            self.assert_not_started(self.run_cli("--events", root))
            self.assertEqual(log.read_bytes(), original)
            self.assertEqual(set(root.iterdir()), {log, empty})

    @unittest.skipUnless(os.name == "posix", "Symlink protection is checked on POSIX")
    def test_existing_and_dangling_symlinks_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "previous.csv"
            target.write_text("previous session\n")
            absent = root / "absent.csv"
            for index, destination in enumerate((target, absent)):
                with self.subTest(destination=destination):
                    link = root / f"link-{index}.csv"
                    link.symlink_to(destination)
                    self.assert_not_started(self.run_cli("--events", link))
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(link.readlink(), destination)
                    self.assertEqual(target.read_text(), "previous session\n")
                    self.assertFalse(absent.exists())

    def test_invalid_parent_does_not_start_or_create_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent_file = root / "file"
            parent_file.write_text("preserve me")
            for parent in (root / "absent", parent_file):
                with self.subTest(parent=parent):
                    self.assert_not_started(self.run_cli("--events", parent / "events.csv"))
                    self.assertEqual(parent_file.read_text(), "preserve me")
                    self.assertEqual(list(root.iterdir()), [parent_file])

    @unittest.skipUnless(resource is not None and hasattr(resource, "RLIMIT_FSIZE")
                         and hasattr(signal, "SIGXFSZ"), "Requires POSIX file-size limits")
    def test_write_failure_returns_error_and_preserves_partial_history(self):
        def limit_output_file():
            # Applied only in the child: a small real file fails during CSV writes.
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (256, 256))

        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "partial.csv"
            result = self.run_cli("--events", log, preexec_fn=limit_output_file)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertTrue(result.stderr.strip())
            self.assertNotIn("Observation complete; stream demo stopped.", result.stdout)
            self.assertTrue(log.exists(), "Keep the partial history for inspection")
            self.assertGreater(log.stat().st_size, 0)
            self.assertLessEqual(log.stat().st_size, 256)


if __name__ == "__main__":
    unittest.main()
