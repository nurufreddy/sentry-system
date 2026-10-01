"""Bounded target labels and alert-start comparisons on saved LW20 imports."""
from copy import deepcopy
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sentry_evaluation import MAX_INTERVALS, MAX_TIMESTAMP_MS, MAX_TRUTH_BYTES, evaluate_trial
from sentry_trial import validate_trial


HEADER = "start_ms,end_ms\n"


class TrialEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The input history is produced by the actual C++ decoder and Monitor,
        # and passes the same validator as a dashboard import.
        config = ROOT / "data/lw20_mock.conf"
        with tempfile.TemporaryDirectory() as directory:
            events = Path(directory) / "events.csv"
            command = subprocess.run([
                str(ROOT / "build/sentry"), "--lw20-frames", str(ROOT / "data/lw20_mock_frames.txt"),
                "--config", str(config), "--events", str(events),
            ], cwd=ROOT, capture_output=True, text=True, timeout=10)
            if command.returncode:
                raise AssertionError(command.stderr or command.stdout)
            cls.validated = validate_trial({
                "title": "Simulated LW20 protocol fixture", "source_type": "simulation",
                "notes": "Virtual replies, not a physical trial.",
                "config_text": config.read_text(), "events_csv": events.read_text(),
            })

    def run_record(self, **overrides):
        return {
            "kind": "trial_import", "status": "completed",
            "duration_ms": self.validated["events"][-1]["timestamp_ms"],
            "sensors": [{"sensor_id": "lw20", "config": self.validated["config"]}],
            "events": self.validated["events"], **overrides,
        }

    def test_bundled_mock_matches_one_interval_after_200_ms(self):
        truth = (ROOT / "data/lw20_mock_truth.csv").read_text()
        run = self.run_record()
        original = deepcopy(run)
        report = evaluate_trial({"truth_csv": truth}, run)
        self.assertEqual(report, {
            "sensor_id": "lw20", "algorithm": "alert-start-interval-v1",
            "truth_csv": truth, "truth_hash": hashlib.sha256(truth.encode()).hexdigest(),
            "intervals": [{"start_ms": 1200, "end_ms": 1700}],
            "result": {
                "sensor_id": "lw20", "truth_intervals": 1, "detected_intervals": 1,
                "missed_intervals": 0, "unmatched_alert_starts": 0,
                "first_alert_delay_ms": [200], "sensor_missing_events": 2,
                "sensor_error_events": 1, "sensor_recovered_events": 2,
            },
        })
        self.assertEqual(run, original)

    def test_exact_labels_and_hash_preserve_crlf_and_leading_zeros(self):
        truth = "start_ms,end_ms\r\n001200,001700\r\n"
        report = evaluate_trial({"truth_csv": truth}, self.run_record())
        self.assertEqual(report["truth_csv"], truth)
        self.assertEqual(report["truth_hash"], hashlib.sha256(truth.encode()).hexdigest())
        self.assertEqual(report["intervals"], [{"start_ms": 1200, "end_ms": 1700}])
        self.assertEqual(report["result"]["first_alert_delay_ms"], [200])

    def test_header_only_declares_no_target_intervals(self):
        report = evaluate_trial({"truth_csv": HEADER}, self.run_record())
        self.assertEqual(report["intervals"], [])
        self.assertEqual(report["result"]["truth_intervals"], 0)
        self.assertEqual(report["result"]["detected_intervals"], 0)
        self.assertEqual(report["result"]["missed_intervals"], 0)
        self.assertEqual(report["result"]["unmatched_alert_starts"], 1)
        self.assertEqual(report["result"]["first_alert_delay_ms"], [])

    def test_start_inclusive_end_exclusive_and_touching_intervals(self):
        report = evaluate_trial({"truth_csv": HEADER + "1200,1400\n1400,1700\n"}, self.run_record())
        self.assertEqual(report["result"]["detected_intervals"], 1)
        self.assertEqual(report["result"]["missed_intervals"], 1)
        self.assertEqual(report["result"]["first_alert_delay_ms"], [0])
        self.assertEqual(report["result"]["unmatched_alert_starts"], 0)
        end_only = evaluate_trial({"truth_csv": HEADER + "1200,1400\n"}, self.run_record())
        self.assertEqual(end_only["result"]["detected_intervals"], 0)
        self.assertEqual(end_only["result"]["unmatched_alert_starts"], 1)

    def test_retained_alert_through_error_and_silence_is_not_a_new_start(self):
        events = [
            {"timestamp_ms": timestamp, "sensor_id": "lw20", "event": event, "alert_active": True}
            for timestamp, event in [(100, "ALERT_STARTED"), (200, "SENSOR_ERROR"),
                                     (300, "SENSOR_MISSING"), (400, "SENSOR_RECOVERED"),
                                     (400, "INSIDE"), (600, "INSIDE")]
        ]
        report = evaluate_trial({"truth_csv": HEADER + "350,600\n"},
                                self.run_record(events=events, duration_ms=600))["result"]
        self.assertEqual(report["detected_intervals"], 0)
        self.assertEqual(report["missed_intervals"], 1)
        self.assertEqual(report["unmatched_alert_starts"], 1)
        self.assertEqual(report["sensor_error_events"], 1)
        self.assertEqual(report["sensor_missing_events"], 1)
        self.assertEqual(report["sensor_recovered_events"], 1)

    def test_only_first_start_in_interval_is_matched(self):
        events = [{"timestamp_ms": timestamp, "sensor_id": "lw20", "event": "ALERT_STARTED"}
                  for timestamp in (10, 20, 30)]
        report = evaluate_trial({"truth_csv": HEADER + "0,25\n25,40\n"},
                                self.run_record(events=events, duration_ms=40))["result"]
        self.assertEqual(report["detected_intervals"], 2)
        self.assertEqual(report["first_alert_delay_ms"], [10, 5])
        self.assertEqual(report["unmatched_alert_starts"], 1)

    def test_payload_shape_and_text_validation(self):
        for body in (None, [], "", {}, {"truth_csv": HEADER, "extra": True},
                     {"truth_csv": None}, {"truth_csv": 0}, {"truth_csv": []},
                     {"truth_csv": "\ud800"}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                evaluate_trial(body, self.run_record())

    def test_rejects_malformed_headers_rows_numbers_and_line_endings(self):
        invalid = [
            "", "start_ms,end_ms", "start,end\n1,2\n", "end_ms,start_ms\n1,2\n",
            "\ufeff" + HEADER, HEADER + "1,2", HEADER + "1,2\r", "start_ms,end_ms\r1,2\n",
            HEADER + "\n", HEADER + "1\n", HEADER + "1,2,3\n", HEADER + "1,\n",
            HEADER + "-1,2\n", HEADER + "+1,2\n", HEADER + "1.0,2\n", HEADER + "1e0,2\n",
            HEADER + " 1,2\n", HEADER + "1,2 \n", HEADER + "١,2\n", HEADER + "１,2\n",
            HEADER + '"1,2\n', HEADER + '"1"x,2\n', HEADER + '"1\n",2\n',
            HEADER + "0,0\n", HEADER + "2,1\n", HEADER + "10,20\n19,30\n",
            HEADER + "10,20\n0,5\n", HEADER + "1,2\n1,2\n",
        ]
        for truth in invalid:
            with self.subTest(truth=truth), self.assertRaises(ValueError):
                evaluate_trial({"truth_csv": truth}, self.run_record())

    def test_interval_and_session_time_bounds(self):
        report = evaluate_trial({"truth_csv": HEADER + "0,3000\n"}, self.run_record())
        self.assertEqual(report["intervals"], [{"start_ms": 0, "end_ms": 3000}])
        # Event logs end at the last emitted event, not necessarily when the
        # recorder stopped. Same-clock labels can therefore end later.
        later = evaluate_trial({"truth_csv": HEADER + "3000,3001\n"}, self.run_record())
        self.assertEqual(later["intervals"], [{"start_ms": 3000, "end_ms": 3001}])
        for truth in (HEADER + "0,86400001\n", HEADER + "0," + "9" * 5000 + "\n"):
            with self.subTest(truth=truth[:80]), self.assertRaises(ValueError):
                evaluate_trial({"truth_csv": truth}, self.run_record())
        report = evaluate_trial({"truth_csv": HEADER + "86399999,86400000\n"},
                                self.run_record(duration_ms=MAX_TIMESTAMP_MS))
        self.assertEqual(report["intervals"][0]["end_ms"], MAX_TIMESTAMP_MS)

    def test_maximum_interval_count_and_utf8_byte_size(self):
        truth = HEADER + "".join(f"{index},{index + 1}\n" for index in range(MAX_INTERVALS))
        self.assertEqual(len(evaluate_trial({"truth_csv": truth}, self.run_record())["intervals"]),
                         MAX_INTERVALS)
        with self.assertRaises(ValueError):
            evaluate_trial({"truth_csv": truth + "1000,1001\n"}, self.run_record())
        # Long leading zeros remain valid ASCII integers at exactly the byte
        # limit, and cannot trigger Python's integer conversion length limit.
        truth = HEADER + "0" * (MAX_TRUTH_BYTES - len(HEADER) - 3) + ",1\n"
        self.assertEqual(len(truth.encode()), MAX_TRUTH_BYTES)
        self.assertEqual(evaluate_trial({"truth_csv": truth}, self.run_record())["intervals"],
                         [{"start_ms": 0, "end_ms": 1}])
        for oversized in (truth + "\n", "é" * (MAX_TRUTH_BYTES // 2) + "\n"):
            with self.subTest(bytes=len(oversized.encode())), self.assertRaisesRegex(ValueError, "64 KiB"):
                evaluate_trial({"truth_csv": oversized}, self.run_record())

    def test_requires_completed_nonempty_single_lw20_import(self):
        invalid = [None, {}, self.run_record(kind="replay"), self.run_record(kind="stream"),
                   self.run_record(status="running"), self.run_record(status="failed"),
                   self.run_record(status="stopped"), self.run_record(events=[]),
                   self.run_record(events=[{"sensor_id": "other"}]),
                   self.run_record(events=None), self.run_record(sensors=[]),
                   self.run_record(sensors=[{"sensor_id": "other"}]),
                   self.run_record(sensors=[{"sensor_id": "lw20"}, {"sensor_id": "other"}])]
        invalid += [self.run_record(duration_ms=value) for value in
                    (True, -1, 1.5, "3000", MAX_TIMESTAMP_MS + 1)]
        for run in invalid:
            with self.subTest(run=run), self.assertRaises(ValueError):
                evaluate_trial({"truth_csv": HEADER}, run)


if __name__ == "__main__":
    unittest.main()
