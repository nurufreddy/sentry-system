"""Compare imported LW20 alert starts with independently supplied intervals.

Labels and events must use the same session origin and integer millisecond
clock. This compares saved events with operator labels; it does not establish
physical sensor accuracy or verify the recording's declared source.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re

from trial_report import evaluate


ALGORITHM = "alert-start-interval-v1"
MAX_TRUTH_BYTES = 64 * 1024
MAX_INTERVALS = 1000
MAX_TIMESTAMP_MS = 24 * 60 * 60 * 1000


def _timestamp(value):
    if re.fullmatch(r"[0-9]+", value) is None:
        raise ValueError("Truth intervals require nonnegative ASCII integer milliseconds")
    # Remove leading zeros before conversion so even a bounded input cannot hit
    # Python's integer-string conversion limit.
    significant = value.lstrip("0") or "0"
    if len(significant) > 8 or int(significant) > MAX_TIMESTAMP_MS:
        raise ValueError("Truth timestamps must be within 24 hours of session start")
    return int(significant)


def _truth(text, duration_ms):
    if not isinstance(text, str):
        raise ValueError("truth_csv must be text")
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("truth_csv must contain valid UTF-8 text") from error
    if len(encoded) > MAX_TRUTH_BYTES:
        raise ValueError("Truth CSV exceeds the 64 KiB limit")
    if not text.endswith("\n") or re.search(r"\r(?!\n)", text):
        raise ValueError("Truth CSV must use complete LF or CRLF newline-terminated records")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    intervals = []
    try:
        if next(reader, None) != ["start_ms", "end_ms"]:
            raise ValueError("Truth CSV requires exactly start_ms,end_ms columns")
        for row in reader:
            if len(intervals) >= MAX_INTERVALS:
                raise ValueError("Truth CSV exceeds the 1000 interval limit")
            if len(row) != 2:
                raise ValueError("Truth CSV requires two values per interval")
            start, end = (_timestamp(value) for value in row)
            if end <= start or (intervals and start < intervals[-1][1]):
                raise ValueError("Truth intervals must be positive, ordered, and nonoverlapping")
            if end > duration_ms:
                raise ValueError("Truth intervals must stay within the saved session duration")
            intervals.append((start, end))
    except csv.Error as error:
        raise ValueError("Malformed truth CSV") from error
    return encoded, intervals


def evaluate_trial(body, run):
    """Validate labels and return a report for a completed, nonempty LW20 import.

    Intervals are [start_ms, end_ms). Only ALERT_STARTED events count, so an
    alert retained through an error or silence does not become a new detection.
    The caller owns persistence; this function does not mutate the saved run.
    """
    if not isinstance(body, dict) or set(body) != {"truth_csv"}:
        raise ValueError("Expected exactly truth_csv")
    if (not isinstance(run, dict) or run.get("kind") != "trial_import"
            or run.get("status") != "completed"):
        raise ValueError("Evaluation requires a completed imported LW20 session")
    events = run.get("events")
    if (not isinstance(events, list) or not events
            or any(not isinstance(event, dict) or event.get("sensor_id") != "lw20"
                   for event in events)):
        raise ValueError("Evaluation requires a nonempty LW20 event history")
    if "sensors" in run:
        sensors = run["sensors"]
        if (not isinstance(sensors, list) or len(sensors) != 1
                or not isinstance(sensors[0], dict) or sensors[0].get("sensor_id") != "lw20"):
            raise ValueError("Evaluation requires a single LW20 sensor")
    duration_ms = run.get("duration_ms")
    if type(duration_ms) is not int or not 0 <= duration_ms <= MAX_TIMESTAMP_MS:
        raise ValueError("Saved session duration must be integer milliseconds within 24 hours")
    encoded, intervals = _truth(body["truth_csv"], duration_ms)
    selected = [(event["timestamp_ms"], event["sensor_id"], event["event"]) for event in events]
    return {
        "sensor_id": "lw20", "algorithm": ALGORITHM,
        "truth_csv": body["truth_csv"], "truth_hash": hashlib.sha256(encoded).hexdigest(),
        "intervals": [{"start_ms": start, "end_ms": end} for start, end in intervals],
        "result": evaluate(selected, intervals, "lw20"),
    }
