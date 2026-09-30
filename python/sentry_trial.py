"""Validate imported LW20 event histories without manufacturing engine provenance.

The supplied configuration and input source are declarations by the importer.
Validation checks the recorded fields and their local consistency; it cannot
prove that measurements came from hardware or that an event history is complete.
All event times are elapsed milliseconds on the recorder's session clock.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import unicodedata


CSV_FIELDS = ["timestamp_ms", "sensor_id", "event", "distance_m", "validity", "health",
              "zone", "alert_active", "near_duration_ms", "message"]
CONFIG_FIELDS = {"min_distance_m", "max_distance_m", "zone_m", "required_duration_ms",
                 "max_sample_gap_ms", "missing_after_ms"}
EVENT_TYPES = {"CHECKING", "ALERT_STARTED", "INSIDE", "OUTSIDE", "ALERT_CLEARED",
               "SENSOR_ERROR", "SENSOR_MISSING", "SENSOR_RECOVERED", "INPUT_REJECTED"}
MAX_CSV_BYTES = 8 * 1024 * 1024
MAX_REQUEST_BYTES = 12 * 1024 * 1024
MAX_EVENTS = 40000
MAX_TIMESTAMP_MS = 24 * 60 * 60 * 1000
MAX_SAFE_INTEGER = 2**53 - 1
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_HEX = re.compile(r"[+-]?0[xX](?:[0-9a-fA-F]+(?:\.[0-9a-fA-F]*)?|\.[0-9a-fA-F]+)(?:[pP][+-]?[0-9]+)?")
_NONFINITE = {"nan", "-nan", "inf", "-inf"}


def _text_bytes(value, name, maximum):
    if not isinstance(value, str):
        raise ValueError(name + " must be text")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(name + " must contain valid UTF-8 text") from error
    if len(encoded) > maximum:
        raise ValueError(name + " exceeds its size limit")
    return encoded


def _plain_text(value, name, allowed=""):
    if any(unicodedata.category(character).startswith("C") and character not in allowed
           for character in value):
        raise ValueError(name + " contains unsupported control characters")


def _integer(value, name, maximum, minimum=0):
    if not re.fullmatch(r"[0-9]+", value) or len(value) > 16:
        raise ValueError(name + " must be an integer in milliseconds")
    result = int(value)
    if not minimum <= result <= maximum:
        raise ValueError(name + " is outside its allowed range")
    return result


def _finite_number(value, name, allow_hex=False):
    try:
        if _DECIMAL.fullmatch(value):
            number = float(value)
        elif allow_hex and _HEX.fullmatch(value):
            number = float.fromhex(value)
        else:
            raise ValueError(name + " must be a finite number")
    except OverflowError as error:
        raise ValueError(name + " is outside its allowed range") from error
    if not math.isfinite(number):
        raise ValueError(name + " must be a finite number")
    return number


def _config(text):
    _plain_text(text, "Configuration", "\t\r\n")
    result = {}
    for line in text.split("\n"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError("Configuration settings must use key=value")
        key, value = (part.strip() for part in line.split("=", 1))
        if key not in CONFIG_FIELDS:
            raise ValueError("Unknown configuration setting: " + key)
        if key in result:
            raise ValueError("Duplicate configuration setting: " + key)
        result[key] = (_integer(value, key, MAX_SAFE_INTEGER, 1) if key.endswith("_ms")
                       else _finite_number(value, key, allow_hex=True))
    if set(result) != CONFIG_FIELDS:
        raise ValueError("Supply all six monitor settings used to record this trial")
    if not (0 <= result["min_distance_m"] < result["zone_m"] <= result["max_distance_m"]
            and result["missing_after_ms"] > result["max_sample_gap_ms"]):
        raise ValueError("Invalid configuration ranges or silence timeout")
    return result


def _consistency(event, config):
    kind = event["event"]
    distance = event["distance_m"]
    raw = event["distance_raw"]
    validity = event["validity"]
    health = event["health"]
    zone = event["zone"]
    near = event["near_duration_ms"]
    alert = event["alert_active"]

    def require(condition):
        if not condition:
            raise ValueError("Event fields do not agree with the supplied configuration or event type")

    if kind == "SENSOR_ERROR":
        require(health == "INVALID" and zone == "UNKNOWN" and near == 0)
        if validity == "NON_FINITE":
            require(raw in _NONFINITE and distance is None)
        else:
            require(validity == "OUT_OF_RANGE" and distance is not None
                    and not config["min_distance_m"] <= distance <= config["max_distance_m"])
        return

    if kind in {"SENSOR_MISSING", "INPUT_REJECTED"}:
        require(not raw and validity == "UNKNOWN" and near == 0)
        if kind == "SENSOR_MISSING":
            require(health == "MISSING" and zone == "UNKNOWN"
                    and event["timestamp_ms"] >= config["missing_after_ms"])
        elif health in {"INVALID", "MISSING", "UNKNOWN"}:
            require(zone == "UNKNOWN")
            if health == "UNKNOWN":
                require(not alert)
        return

    require(validity == "VALID" and health == "HEALTHY" and distance is not None
            and config["min_distance_m"] <= distance <= config["max_distance_m"])
    require(zone == ("INSIDE" if distance < config["zone_m"] else "OUTSIDE"))
    if kind in {"OUTSIDE", "ALERT_CLEARED"}:
        require(zone == "OUTSIDE" and not alert and near == 0)
    elif kind == "CHECKING":
        require(zone == "INSIDE" and not alert and near < config["required_duration_ms"])
    elif kind == "ALERT_STARTED":
        require(zone == "INSIDE" and alert and near >= config["required_duration_ms"])
    elif kind == "INSIDE":
        # An existing alert survives an interruption which resets the nearby timer.
        require(zone == "INSIDE" and alert)
    else:  # SENSOR_RECOVERED precedes the same reading's alert/clearance decision.
        require(near == 0)


def _events(text, config):
    if not text.endswith("\n"):
        raise ValueError("Event CSV must end with a complete newline-terminated record")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    result = []
    last_timestamp = 0
    try:
        if next(reader, None) != CSV_FIELDS:
            raise ValueError("Event CSV columns must match the LW20 event export schema")
        for row in reader:
            if len(result) >= MAX_EVENTS:
                raise ValueError("Event CSV exceeds the 40000 event limit")
            if len(row) != len(CSV_FIELDS):
                raise ValueError("Incomplete or extra event CSV columns")
            event = dict(zip(CSV_FIELDS, row))
            if (event["sensor_id"] != "lw20" or event["event"] not in EVENT_TYPES
                    or event["validity"] not in {"UNKNOWN", "VALID", "OUT_OF_RANGE", "NON_FINITE"}
                    or event["health"] not in {"UNKNOWN", "HEALTHY", "INVALID", "MISSING"}
                    or event["zone"] not in {"UNKNOWN", "INSIDE", "OUTSIDE"}
                    or event["alert_active"] not in {"true", "false"}):
                raise ValueError("Invalid LW20 event identity, type, or state")
            event["timestamp_ms"] = _integer(event["timestamp_ms"], "timestamp_ms", MAX_TIMESTAMP_MS)
            event["near_duration_ms"] = _integer(event["near_duration_ms"], "near_duration_ms",
                                                 event["timestamp_ms"])
            if event["timestamp_ms"] < last_timestamp:
                raise ValueError("Event timestamps must not move backward")
            raw = event["distance_m"]
            event["distance_raw"] = raw
            event["distance_m"] = (None if not raw or raw in _NONFINITE
                                   else _finite_number(raw, "distance_m"))
            event["alert_active"] = event["alert_active"] == "true"
            if len(event["message"]) > 256:
                raise ValueError("Event messages must be at most 256 characters")
            _plain_text(event["message"], "Event message")
            _consistency(event, config)
            event["seq"] = len(result)
            result.append(event)
            last_timestamp = event["timestamp_ms"]
    except csv.Error as error:
        raise ValueError("Malformed event CSV") from error
    return result


def validate_trial(body):
    """Return validated records and importer declarations, or raise ValueError."""
    if not isinstance(body, dict) or set(body) != {"title", "source_type", "notes", "config_text", "events_csv"}:
        raise ValueError("Expected title, source_type, notes, config_text, and events_csv")
    title = body["title"]
    _text_bytes(title, "Title", 320)
    _plain_text(title, "Title")
    title = title.strip()
    if not 1 <= len(title) <= 80:
        raise ValueError("Title must contain 1 to 80 characters")
    source_type = body["source_type"]
    if not isinstance(source_type, str) or source_type not in {"simulation", "physical_trial"}:
        raise ValueError("Choose simulation or physical_trial as the declared input source")
    notes = body["notes"]
    _text_bytes(notes, "Notes", 8000)
    if len(notes) > 2000:
        raise ValueError("Notes must be at most 2000 characters")
    _plain_text(notes, "Notes", "\t\r\n")
    config_bytes = _text_bytes(body["config_text"], "Configuration", 4096)
    event_bytes = _text_bytes(body["events_csv"], "Event CSV", MAX_CSV_BYTES)
    config = _config(body["config_text"])
    events = _events(body["events_csv"], config)
    return {"title": title, "config": config, "events": events,
            "source_hash": hashlib.sha256(event_bytes).hexdigest(),
            "trial": {"source_type": source_type, "notes": notes,
                      "config_text": body["config_text"],
                      "config_hash": hashlib.sha256(config_bytes).hexdigest()}}
