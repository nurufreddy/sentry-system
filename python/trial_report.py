"""Compare saved engine alert starts with independently labeled target intervals.

This is a controlled-trial aid, not a sensor-performance claim. Intervals use
session milliseconds and [start_ms, end_ms) boundaries. One alert start can
match at most one interval; an alert already active at interval start is not
counted as a new detection.
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
EVENT_FIELDS = ["timestamp_ms", "sensor_id", "event", "distance_m", "validity",
                "health", "zone", "alert_active", "near_duration_ms", "message"]


def read_events(path):
    with Path(path).open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != EVENT_FIELDS:
            raise ValueError("Unexpected engine event CSV schema")
        events = []
        previous = 0
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Incomplete event row")
            raw = row["timestamp_ms"]
            if not raw.isdecimal():
                raise ValueError("Event timestamp must be nonnegative milliseconds")
            time_ms = int(raw)
            if time_ms < previous:
                raise ValueError("Engine event timestamps moved backward")
            previous = time_ms
            events.append((time_ms, row["sensor_id"], row["event"]))
        return events


def read_truth(path):
    with Path(path).open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["start_ms", "end_ms"]:
            raise ValueError("Truth CSV requires start_ms,end_ms")
        intervals = []
        for row in reader:
            if None in row or any(value is None or not value.isdecimal() for value in row.values()):
                raise ValueError("Truth intervals need nonnegative integer milliseconds")
            start, end = int(row["start_ms"]), int(row["end_ms"])
            if end <= start or (intervals and start < intervals[-1][1]):
                raise ValueError("Truth intervals must be positive, ordered, and nonoverlapping")
            intervals.append((start, end))
        return intervals


def evaluate(events, intervals, sensor_id):
    selected = [(time_ms, event) for time_ms, sensor, event in events if sensor == sensor_id]
    starts = [time_ms for time_ms, event in selected if event == "ALERT_STARTED"]
    used = set()
    delays = []
    for interval_start, interval_end in intervals:
        match = next((index for index, time_ms in enumerate(starts)
                      if index not in used and interval_start <= time_ms < interval_end), None)
        if match is not None:
            used.add(match)
            delays.append(starts[match] - interval_start)
    return {
        "sensor_id": sensor_id,
        "truth_intervals": len(intervals),
        "detected_intervals": len(delays),
        "missed_intervals": len(intervals) - len(delays),
        "unmatched_alert_starts": len(starts) - len(used),
        "first_alert_delay_ms": delays,
        "sensor_missing_events": sum(event == "SENSOR_MISSING" for _, event in selected),
        "sensor_error_events": sum(event == "SENSOR_ERROR" for _, event in selected),
        "sensor_recovered_events": sum(event == "SENSOR_RECOVERED" for _, event in selected),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=Path, help="Saved C++ event CSV")
    parser.add_argument("--mock-lw20", action="store_true",
                        help="Run the bundled virtual LW20 reply fixture first")
    parser.add_argument("--truth", type=Path, required=True,
                        help="Independent start_ms,end_ms target intervals")
    parser.add_argument("--sensor", required=True, help="Sensor ID to evaluate")
    args = parser.parse_args()
    if args.mock_lw20 == bool(args.events):
        parser.error("Choose exactly one of --events or --mock-lw20")
    try:
        intervals = read_truth(args.truth)
        if args.mock_lw20:
            with tempfile.TemporaryDirectory() as directory:
                events_path = Path(directory) / "events.csv"
                result = subprocess.run(
                    [str(ROOT / "build/sentry"), "--lw20-frames",
                     str(ROOT / "data/lw20_mock_frames.txt"), "--events", str(events_path)],
                    capture_output=True, text=True, timeout=10,
                )
                if result.returncode:
                    raise RuntimeError(result.stderr.strip() or "LW20 mock engine failed")
                events = read_events(events_path)
        else:
            events = read_events(args.events)
        print(json.dumps(evaluate(events, intervals, args.sensor), indent=2))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"trial_report: {error}\n")


if __name__ == "__main__":
    main()
