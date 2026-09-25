"""Ground-truth reporting checks using real C++ mock events."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from trial_report import evaluate, read_truth


class TrialReportTests(unittest.TestCase):
    def test_bundled_lw20_mock_reports_detection_and_health(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "python/trial_report.py"), "--mock-lw20",
             "--truth", str(ROOT / "data/lw20_mock_truth.csv"), "--sensor", "lw20"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "sensor_id": "lw20", "truth_intervals": 1, "detected_intervals": 1,
            "missed_intervals": 0, "unmatched_alert_starts": 0,
            "first_alert_delay_ms": [200], "sensor_missing_events": 2,
            "sensor_error_events": 1, "sensor_recovered_events": 2,
        })

    def test_missed_and_unmatched_starts_are_distinct(self):
        events = [(5, "lw20", "ALERT_STARTED"), (50, "lw20", "ALERT_STARTED"),
                  (60, "other", "ALERT_STARTED"), (70, "lw20", "SENSOR_MISSING")]
        report = evaluate(events, [(40, 80), (100, 120)], "lw20")
        self.assertEqual(report["detected_intervals"], 1)
        self.assertEqual(report["missed_intervals"], 1)
        self.assertEqual(report["unmatched_alert_starts"], 1)
        self.assertEqual(report["first_alert_delay_ms"], [10])
        self.assertEqual(report["sensor_missing_events"], 1)

    def test_truth_requires_ordered_nonoverlapping_intervals(self):
        with tempfile.TemporaryDirectory() as directory:
            truth = Path(directory) / "truth.csv"
            for text in ("start_ms,end_ms\n10,10\n", "start_ms,end_ms\n10,20\n19,30\n",
                         "start_ms,end_ms\n-1,20\n", "start,end\n1,2\n"):
                with self.subTest(text=text):
                    truth.write_text(text)
                    with self.assertRaises(ValueError):
                        read_truth(truth)


if __name__ == "__main__":
    unittest.main()
