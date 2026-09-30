"""Strict trial validation against actual C++ event output and hostile input."""
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sentry_trial import CSV_FIELDS, MAX_CSV_BYTES, MAX_EVENTS, validate_trial

CONFIG = ("min_distance_m=0.02\nmax_distance_m=4\nzone_m=1\n"
          "required_duration_ms=200\nmax_sample_gap_ms=500\nmissing_after_ms=1000\n")


def csv_text(rows, newline="\n"):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator=newline)
    writer.writerow(CSV_FIELDS)
    writer.writerows(rows)
    return output.getvalue()


def outside(timestamp=0):
    return [str(timestamp), "lw20", "OUTSIDE", "2", "VALID", "HEALTHY", "OUTSIDE",
            "false", "0", "Object outside monitoring zone"]


class TrialImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            events = Path(directory) / "events.csv"
            result = subprocess.run(
                [str(ROOT / "build/sentry"), "--lw20-frames", "data/lw20_mock_frames.txt",
                 "--events", str(events)], cwd=ROOT, text=True, capture_output=True, timeout=10)
            if result.returncode:
                raise RuntimeError(result.stderr)
            cls.engine_csv = events.read_text()

    def body(self, **overrides):
        result = {"title": " LW20 import ", "source_type": "simulation", "notes": "Bench notes\nNo hardware.",
                  "config_text": CONFIG, "events_csv": self.engine_csv}
        result.update(overrides)
        return result

    def test_real_cpp_mock_and_exact_provenance(self):
        body = self.body()
        trial = validate_trial(body)
        self.assertEqual(trial["title"], "LW20 import")
        self.assertEqual(len(trial["events"]), 11)
        self.assertEqual([event["seq"] for event in trial["events"]], list(range(11)))
        self.assertEqual(sum(event["event"] == "ALERT_STARTED" for event in trial["events"]), 1)
        self.assertEqual(trial["source_hash"], hashlib.sha256(self.engine_csv.encode()).hexdigest())
        self.assertEqual(trial["trial"], {"source_type": "simulation", "notes": body["notes"],
                                          "config_text": CONFIG,
                                          "config_hash": hashlib.sha256(CONFIG.encode()).hexdigest()})
        self.assertEqual(trial["events"][7]["distance_raw"], "-1")
        self.assertEqual(trial["events"][7]["distance_m"], -1)
        self.assertNotIn("engine_hash", trial)
        self.assertNotIn("hardware_verified", trial["trial"])
        physical = validate_trial(self.body(source_type="physical_trial"))
        self.assertEqual(physical["trial"]["source_type"], "physical_trial")
        self.assertEqual(physical["events"], trial["events"])

    def test_crlf_quoted_messages_and_paired_timestamps(self):
        text = self.engine_csv.replace("\n", "\r\n")
        events = validate_trial(self.body(events_csv=text))["events"]
        self.assertEqual(events[2]["timestamp_ms"], events[3]["timestamp_ms"])
        row = outside()
        row[-1] = 'Target outside, operator wrote "confirmed"'
        event = validate_trial(self.body(events_csv=csv_text([row], "\r\n")))["events"][0]
        self.assertEqual(event["message"], row[-1])
        self.assertNotEqual(validate_trial(self.body(events_csv=text))["source_hash"],
                            validate_trial(self.body())["source_hash"])

    def test_nonfinite_engine_spellings_remain_json_safe(self):
        for raw in ("nan", "-nan", "inf", "-inf"):
            with self.subTest(raw=raw):
                row = ["500", "lw20", "SENSOR_ERROR", raw, "NON_FINITE", "INVALID", "UNKNOWN",
                       "true", "0", "Invalid distance; zone status unknown"]
                result = validate_trial(self.body(events_csv=csv_text([row])))
                self.assertIsNone(result["events"][0]["distance_m"])
                self.assertEqual(result["events"][0]["distance_raw"], raw)
                json.dumps(result, allow_nan=False)

    def test_retained_alert_during_recovery_and_reset_timer(self):
        rows = [
            ["1100", "lw20", "SENSOR_RECOVERED", "0.8", "VALID", "HEALTHY", "INSIDE", "true", "0", "Recovered"],
            ["1100", "lw20", "INSIDE", "0.8", "VALID", "HEALTHY", "INSIDE", "true", "0", "Inside"],
            ["1300", "lw20", "SENSOR_RECOVERED", "2", "VALID", "HEALTHY", "OUTSIDE", "true", "0", "Recovered"],
            ["1300", "lw20", "ALERT_CLEARED", "2", "VALID", "HEALTHY", "OUTSIDE", "false", "0", "Clear"],
        ]
        self.assertEqual(len(validate_trial(self.body(events_csv=csv_text(rows)))["events"]), 4)

    def test_header_only_preserves_unknown_history(self):
        result = validate_trial(self.body(events_csv=csv_text([])))
        self.assertEqual(result["events"], [])

    def test_metadata_bounds_controls_and_unknown_fields(self):
        invalid = [{}, [], self.body(extra="ignored"), self.body(title=" "), self.body(title="x" * 81),
                   self.body(title="Line\nBreak"), self.body(title="nul\0"), self.body(title=7),
                   self.body(notes="x" * 2001), self.body(notes="escape\x1b"), self.body(notes=None),
                   self.body(notes="\ud800"), self.body(source_type="hardware_verified"),
                   self.body(source_type=[]), self.body(events_csv=7), self.body(config_text=None)]
        for body in invalid:
            with self.subTest(body=repr(body)[:100]):
                with self.assertRaises(ValueError):
                    validate_trial(body)
        self.assertEqual(len(validate_trial(self.body(title="é" * 80, notes="é" * 2000))["trial"]["notes"]), 2000)

    def test_configuration_requires_all_effective_settings(self):
        invalid = [CONFIG.replace("zone_m=1\n", ""), CONFIG + "zone_m=1\n", CONFIG + "other=7\n",
                   CONFIG.replace("zone_m=1", "zone_m=nan"), CONFIG.replace("zone_m=1", "zone_m=5"),
                   CONFIG.replace("zone_m=1", "zone_m=0.02"), CONFIG.replace("min_distance_m=0.02", "min_distance_m=-1"),
                   CONFIG.replace("zone_m=1", "zone_m=1_0"), CONFIG.replace("zone_m=1", "zone_m=1e999"),
                   CONFIG.replace("required_duration_ms=200", "required_duration_ms=0"),
                   CONFIG.replace("required_duration_ms=200", "required_duration_ms=2.0"),
                   CONFIG.replace("required_duration_ms=200", "required_duration_ms=9007199254740992"),
                   CONFIG.replace("missing_after_ms=1000", "missing_after_ms=500"),
                   CONFIG + "#\0", CONFIG + "#" + "é" * 2100]
        for config in invalid:
            with self.subTest(config=config[:100]):
                with self.assertRaises(ValueError):
                    validate_trial(self.body(config_text=config))
        config = "# Trial settings\r\n" + CONFIG.replace("zone_m=1", "zone_m=0x1p0 # One meter")
        self.assertEqual(validate_trial(self.body(config_text=config))["config"]["zone_m"], 1)

    def test_corrupt_schema_partial_records_and_bad_fields(self):
        invalid_text = ["", self.engine_csv.rstrip("\n"), self.engine_csv.replace("timestamp_ms", "time_ms", 1),
                        self.engine_csv + "\n", csv_text([outside()[:-1]]), csv_text([outside() + ["extra"]]),
                        csv_text([]) + '0,"unterminated\n']
        for text in invalid_text:
            with self.subTest(text=text[:70]):
                with self.assertRaises(ValueError):
                    validate_trial(self.body(events_csv=text))
        for index, value in [(0, "-1"), (0, "1.5"), (0, "86400001"), (0, "1e2"), (0, "²"),
                             (1, "other"), (2, "ALARM"), (3, "2m"), (3, "1e999"), (3, "1_0"),
                             (3, "nan"), (4, "UNKNOWN"), (5, "BOGUS"), (6, "BOGUS"), (7, "True"),
                             (8, "1"), (9, "x" * 257), (9, "hidden\0"), (9, "line\nbreak")]:
            row = outside()
            row[index] = value
            with self.subTest(index=index, value=value):
                with self.assertRaises(ValueError):
                    validate_trial(self.body(events_csv=csv_text([row])))
        with self.assertRaisesRegex(ValueError, "backward"):
            validate_trial(self.body(events_csv=csv_text([outside(10), outside(9)])))

    def test_event_state_must_agree_with_configuration(self):
        invalid = [
            ["200", "lw20", "CHECKING", "0.8", "VALID", "HEALTHY", "INSIDE", "false", "200", "Checking"],
            ["200", "lw20", "ALERT_STARTED", "0.8", "VALID", "HEALTHY", "INSIDE", "true", "0", "Alert"],
            ["200", "lw20", "INSIDE", "0.8", "VALID", "HEALTHY", "INSIDE", "false", "0", "Inside"],
            ["200", "lw20", "OUTSIDE", "0.8", "VALID", "HEALTHY", "OUTSIDE", "false", "0", "Outside"],
            ["200", "lw20", "ALERT_CLEARED", "2", "VALID", "HEALTHY", "OUTSIDE", "true", "0", "Clear"],
            ["200", "lw20", "SENSOR_ERROR", "2", "OUT_OF_RANGE", "INVALID", "UNKNOWN", "false", "0", "Fault"],
            ["200", "lw20", "SENSOR_ERROR", "nan", "NON_FINITE", "HEALTHY", "UNKNOWN", "false", "0", "Fault"],
            ["1000", "lw20", "SENSOR_MISSING", "2", "UNKNOWN", "MISSING", "UNKNOWN", "false", "0", "Missing"],
            ["999", "lw20", "SENSOR_MISSING", "", "UNKNOWN", "MISSING", "UNKNOWN", "false", "0", "Missing"],
        ]
        for row in invalid:
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    validate_trial(self.body(events_csv=csv_text([row])))
        # Inclusive acceptance bounds and an exclusive nearby zone threshold.
        rows = [outside()]
        rows[0][3] = "1"
        self.assertEqual(validate_trial(self.body(events_csv=csv_text(rows)))["events"][0]["zone"], "OUTSIDE")

    def test_file_event_and_clock_bounds(self):
        row = outside(86400000)
        self.assertEqual(validate_trial(self.body(events_csv=csv_text([row])))["events"][0]["timestamp_ms"], 86400000)
        text = csv_text([outside()] * MAX_EVENTS)
        self.assertEqual(len(validate_trial(self.body(events_csv=text))["events"]), MAX_EVENTS)
        with self.assertRaisesRegex(ValueError, "40000"):
            validate_trial(self.body(events_csv=text + csv_text([outside()]).split("\n", 1)[1]))
        with self.assertRaisesRegex(ValueError, "size limit"):
            validate_trial(self.body(events_csv="é" * (MAX_CSV_BYTES // 2 + 1)))


if __name__ == "__main__":
    unittest.main()
