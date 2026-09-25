"""End-to-end checks using only the Python standard library."""
import csv
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BINARY = Path(sys.argv.pop(1)).resolve()
ROOT = Path(__file__).resolve().parents[1]


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args, input_text=None):
        return subprocess.run([str(BINARY), *map(str, args)], input=input_text,
                              text=True, capture_output=True, cwd=ROOT)

    def test_legacy_replay(self):
        result = self.run_cli(input_text=(ROOT / "data/proximity_test.txt").read_text())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("ALERT STARTED"), 1)
        self.assertEqual(result.stdout.count("ALERT CLEARED"), 1)
        self.assertIn("SENSOR ERROR: Zone status unknown", result.stdout)

    def test_multisensor_history_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "events.csv"
            result = self.run_cli("--replay", "data/timestamped_replay.txt", "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            original = log.read_text()
            rows = list(csv.DictReader(io.StringIO(original)))
            self.assertTrue(rows)
            self.assertTrue(all(None not in row for row in rows))
            front = [row for row in rows if row["sensor_id"] == "front"]
            starts = [row for row in front if row["event"] == "ALERT_STARTED"]
            self.assertEqual([row["timestamp_ms"] for row in starts], ["200", "2200"])
            missing = [row for row in front if row["event"] == "SENSOR_MISSING"]
            self.assertEqual(missing[0]["alert_active"], "true")
            self.assertEqual(missing[0]["zone"], "UNKNOWN")
            self.assertTrue(any(row["event"] == "SENSOR_RECOVERED" for row in front))
            self.assertTrue(any(row["sensor_id"] == "rear" for row in rows))
            again = self.run_cli("--replay", "data/timestamped_replay.txt", "--events", log)
            self.assertEqual(again.returncode, 1)
            self.assertEqual(log.read_text(), original)

    def test_bad_records_reported_and_later_rows_processed(self):
        with tempfile.TemporaryDirectory() as directory:
            replay = Path(directory) / "bad.txt"
            replay.write_text("0 front 0.8\n100 front 0.7\n200 front 0.6\n"
                              "200 front 2\nnot a row\nTICK 1\n300 front nan\n400 front 2\n")
            log = Path(directory) / "bad.csv"
            result = self.run_cli("--replay", replay, "--events", log)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Replay line 4", result.stderr)
            self.assertIn("Replay line 5", result.stderr)
            self.assertIn("Replay line 6", result.stderr)
            rows = list(csv.DictReader(io.StringIO(log.read_text())))
            rejected = next(row for row in rows if row["event"] == "INPUT_REJECTED")
            self.assertEqual(rejected["alert_active"], "true")
            invalid = next(row for row in rows if row["event"] == "SENSOR_ERROR")
            self.assertEqual(invalid["validity"], "NON_FINITE")
            self.assertEqual(invalid["alert_active"], "true")
            self.assertEqual(rows[-1]["event"], "ALERT_CLEARED")
            self.assertEqual(rows[-1]["alert_active"], "false")

    def test_long_range_profile(self):
        result = self.run_cli("--config", "data/long_range_sim.conf", "--replay", "data/long_range_replay.txt")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[1200 ms] north ALERT_STARTED", result.stdout)
        self.assertIn("[2600 ms] north SENSOR_MISSING", result.stdout)
        self.assertIn("[2700 ms] north ALERT_CLEARED", result.stdout)
        self.assertIn("Simulation settings do not establish hardware range", result.stdout)

    def test_lw20_ascii_mock_exercises_raw_input_faults_and_monitor_events(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "lw20-events.csv"
            result = self.run_cli("--lw20-frames", "data/lw20_mock_frames.txt", "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("rejected or incomplete replies: 2", result.stdout)
            rows = list(csv.DictReader(io.StringIO(log.read_text())))
            self.assertEqual([(int(row["timestamp_ms"]), row["event"]) for row in rows], [
                (0, "OUTSIDE"), (1000, "SENSOR_MISSING"),
                (1200, "SENSOR_RECOVERED"), (1200, "CHECKING"),
                (1400, "ALERT_STARTED"), (1550, "INSIDE"),
                (1700, "ALERT_CLEARED"), (1900, "SENSOR_ERROR"),
                (2000, "SENSOR_RECOVERED"), (2000, "OUTSIDE"),
                (3000, "SENSOR_MISSING"),
            ])
            self.assertEqual(rows[7]["distance_m"], "-1")
            self.assertEqual(rows[7]["validity"], "OUT_OF_RANGE")
            self.assertEqual(rows[-1]["health"], "MISSING")
            self.assertEqual(sum(row["event"] == "ALERT_STARTED" for row in rows), 1)
            again = self.run_cli("--lw20-frames", "data/lw20_mock_frames.txt", "--events", log)
            self.assertEqual(again.returncode, 1)
            self.assertEqual(list(csv.DictReader(io.StringIO(log.read_text()))), rows)

    def test_lw20_mock_rejects_bad_schedule_before_log_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "bad-frames.txt"
            log = Path(directory) / "never-created.csv"
            for contents in ("0 6c\n-1 00\n", "0 0\n", "TICK 1 extra\n",
                             "10 00\n9 00\n", "DISCONNECT -1\n"):
                with self.subTest(contents=contents):
                    fixture.write_text(contents)
                    result = self.run_cli("--lw20-frames", fixture, "--events", log)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("LW20 mock line", result.stderr)
                    self.assertFalse(log.exists())
            self.assertEqual(self.run_cli("--lw20-frames", fixture,
                                          "--sensors", "data/registered_sensors.conf").returncode, 1)

    def test_bad_cli_and_config(self):
        for args in [("--unknown",), ("--replay",), ("--replay", "missing.file"),
                     ("--config", "data/long_range_sim.conf"),
                     ("--replay", "--events", "some.csv")]:
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 1)
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "bad.conf"
            config.write_text("zone_m=nan\n")
            log = Path(directory) / "never-created.csv"
            result = self.run_cli("--replay", "data/timestamped_replay.txt", "--config", config, "--events", log)
            self.assertEqual(result.returncode, 1)
            self.assertFalse(log.exists())

    def test_registered_sensors_can_go_missing_without_any_readings(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "sensors.conf"
            registry.write_text("# Expected sensors at session time zero\n"
                                "[north]\n\n[south] # Faster timeout\n"
                                "missing_after_ms=600\n")
            replay = Path(directory) / "silent.txt"
            replay.write_text("TICK 599\nTICK 600\nTICK 999\nTICK 1000\nTICK 1500\n")
            log = Path(directory) / "events.csv"
            result = self.run_cli("--replay", replay, "--sensors", registry, "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = list(csv.DictReader(io.StringIO(log.read_text())))
            self.assertEqual([(row["sensor_id"], row["timestamp_ms"], row["event"])
                              for row in rows],
                             [("south", "600", "SENSOR_MISSING"),
                              ("north", "1000", "SENSOR_MISSING")])
            for row in rows:
                self.assertEqual(row["distance_m"], "")
                self.assertEqual(row["validity"], "UNKNOWN")
                self.assertEqual(row["health"], "MISSING")
                self.assertEqual(row["zone"], "UNKNOWN")
                self.assertEqual(row["alert_active"], "false")

    def test_registered_first_reading_recovers_and_unlisted_sensors_use_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "sensors.conf"
            registry.write_text("[north]\nmax_distance_m=100\nzone_m=10\n")
            replay = Path(directory) / "recovery.txt"
            replay.write_text("TICK 1000\n1100 north 20\n1100 visitor 20\n1200 visitor 2\n")
            log = Path(directory) / "events.csv"
            result = self.run_cli("--sensors", registry, "--replay", replay, "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = list(csv.DictReader(io.StringIO(log.read_text())))
            self.assertEqual([(row["sensor_id"], row["timestamp_ms"], row["event"])
                              for row in rows],
                             [("north", "1000", "SENSOR_MISSING"),
                              ("north", "1100", "SENSOR_RECOVERED"),
                              ("north", "1100", "OUTSIDE"),
                              ("visitor", "1100", "SENSOR_ERROR"),
                              ("visitor", "1200", "SENSOR_RECOVERED"),
                              ("visitor", "1200", "OUTSIDE")])
            self.assertEqual(rows[1]["distance_m"], "20")
            self.assertEqual(rows[1]["health"], "HEALTHY")
            self.assertEqual(rows[3]["validity"], "OUT_OF_RANGE")

    def test_registry_inherits_run_config_independently_of_option_and_section_order(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "defaults.conf"
            config.write_text("min_distance_m=1\nmax_distance_m=100\nzone_m=10\n"
                              "required_duration_ms=300\nmax_sample_gap_ms=400\n"
                              "missing_after_ms=900\n")
            replay = Path(directory) / "profiles.txt"
            replay.write_text("0 north 120\n0 south 120\n100 north 0.5\n100 south 20\n"
                              "200 north 120\n200 south 5\n400 north 120\n400 south 5\n"
                              "500 north 120\n500 south 5\nTICK 1399\nTICK 1400\n")
            # Validate the finished profile: this zone exceeds the inherited maximum
            # until the following key supplies the matching larger distance range.
            north = "[north]\nzone_m=150\nmax_distance_m=200\n"
            south = "[south]\n"
            histories = []
            for section_order, contents in enumerate((north + south, south + north)):
                registry = Path(directory) / f"sensors-{section_order}.conf"
                registry.write_text(contents)
                for option_order in range(2):
                    args = (("--sensors", registry, "--config", config) if option_order == 0
                            else ("--config", config, "--sensors", registry))
                    log = Path(directory) / f"events-{section_order}-{option_order}.csv"
                    result = self.run_cli(*args, "--replay", replay, "--events", log)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    histories.append(list(csv.DictReader(io.StringIO(log.read_text()))))
            self.assertTrue(all(rows == histories[0] for rows in histories))
            rows = histories[0]
            self.assertEqual([(row["sensor_id"], row["event"]) for row in rows[:4]],
                             [("north", "CHECKING"), ("south", "SENSOR_ERROR"),
                              ("north", "SENSOR_ERROR"), ("south", "SENSOR_RECOVERED")])
            self.assertEqual(rows[4]["event"], "OUTSIDE")
            starts = [row for row in rows if row["event"] == "ALERT_STARTED"]
            self.assertEqual([(row["sensor_id"], row["timestamp_ms"], row["near_duration_ms"])
                              for row in starts], [("north", "500", "300"), ("south", "500", "300")])
            missing = [row for row in rows if row["event"] == "SENSOR_MISSING"]
            self.assertEqual([(row["sensor_id"], row["timestamp_ms"]) for row in missing],
                             [("north", "1400"), ("south", "1400")])
            self.assertTrue(all(row["alert_active"] == "true" for row in missing))

    def test_invalid_registry_is_rejected_before_event_file_creation(self):
        # A valid earlier section must not cause a partial run when a later one fails.
        cases = ["[north]\n[north]\n", "[north]\nzone_m=2\nzone_m=3\n",
                 "[north]\nunknown_key=1\n", "[north\n", "[north] trailing\n",
                 "[bad id]\n", "[]\n", "zone_m=2\n",
                 "[north]\nzone_m=nan\n", "[north]\nzone_m=1oops\n",
                 "[north]\nrequired_duration_ms=1.5\n",
                 "[north]\nrequired_duration_ms=-1\n",
                 "[north]\nrequired_duration_ms=999999999999999999999999\n",
                 "[north]\nmissing_after_ms=500\n",
                 "[north]\nmax_distance_m=0.5\n",
                 "[valid]\n[north]\nzone_m=nan\n"]
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "bad.conf"
            replay = Path(directory) / "silent.txt"
            replay.write_text("TICK 2000\n")
            for index, contents in enumerate(cases):
                with self.subTest(contents=contents):
                    registry.write_text(contents)
                    log = Path(directory) / f"never-created-{index}.csv"
                    result = self.run_cli("--replay", replay, "--sensors", registry, "--events", log)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertRegex(result.stderr, r"Sensor registry line [1-9][0-9]*:")
                    self.assertFalse(log.exists())

    def test_sensors_option_validation_and_empty_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / "empty.conf"
            registry.write_text("# No expected sensors\n\n")
            replay = Path(directory) / "silent.txt"
            replay.write_text("TICK 1000\n")
            invalid_args = [("--sensors",), ("--sensors", registry),
                            ("--sensors", "--replay", replay),
                            ("--replay", replay, "--sensors", registry, "--sensors", registry),
                            ("--replay", replay, "--sensors", Path(directory) / "missing.conf")]
            for args in invalid_args:
                with self.subTest(args=args):
                    self.assertEqual(self.run_cli(*args).returncode, 1)
            log = Path(directory) / "events.csv"
            result = self.run_cli("--replay", replay, "--sensors", registry, "--events", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(csv.DictReader(io.StringIO(log.read_text()))), [])


if __name__ == "__main__":
    unittest.main()
