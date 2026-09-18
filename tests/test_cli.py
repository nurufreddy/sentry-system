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


if __name__ == "__main__":
    unittest.main()
