#!/usr/bin/env python3
"""Launch one LW20/C recording and retain its capture provenance."""

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNNER = ROOT / "build" / "lw20_live"
DEFAULT_CONFIG = ROOT / "data" / "lw20_live.conf"
DEFAULT_OUTPUT = ROOT / "build" / "trials"
TRIAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def default_trial_id():
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"lw20-{timestamp}-{uuid.uuid4().hex[:6]}"


def write_manifest(path, manifest):
    temporary = path.with_name(".manifest.json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Create a self-contained LW20/C field-trial capture bundle."
    )
    parser.add_argument("--port", required=True, help="Serial TTY, for example /dev/cu.usbserial-XXXX")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="Complete monitor configuration to snapshot")
    parser.add_argument("--duration-ms", type=int, default=60000,
                        help="Capture duration from 1 to 3600000 ms (default: 60000)")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT,
                        help="Parent directory for trial bundles")
    parser.add_argument("--trial-id", help="Optional unique bundle name")
    parser.add_argument("--notes", default="", help="Short notes retained in the manifest")
    parser.add_argument("--runner", type=Path, default=DEFAULT_RUNNER,
                        help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    trial_id = args.trial_id or default_trial_id()
    if not TRIAL_ID.fullmatch(trial_id):
        print("Trial ID must be 1-64 letters, numbers, dots, underscores, or hyphens.", file=sys.stderr)
        return 2
    if not 1 <= args.duration_ms <= 3_600_000:
        print("Duration must be between 1 and 3600000 milliseconds.", file=sys.stderr)
        return 2
    if len(args.notes) > 2000:
        print("Notes must be at most 2000 characters.", file=sys.stderr)
        return 2

    config = args.config.resolve()
    runner = args.runner.resolve()
    if not config.is_file():
        print(f"Configuration file not found: {config}", file=sys.stderr)
        return 2
    if not runner.is_file() or not runner.stat().st_mode & 0o111:
        print(f"LW20 runner is missing or not executable: {runner}. Run make build/lw20_live first.",
              file=sys.stderr)
        return 2

    parent = args.output_dir.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    bundle = parent / trial_id
    try:
        bundle.mkdir()
    except FileExistsError:
        print(f"Trial bundle already exists: {bundle}", file=sys.stderr)
        return 2

    config_copy = bundle / "monitor.conf"
    events = bundle / "events.csv"
    truth = bundle / "truth.csv"
    manifest_path = bundle / "manifest.json"
    shutil.copyfile(config, config_copy)
    started_at = utc_now()
    manifest = {
        "schema": "sentry-lw20-trial-v1",
        "trial_id": trial_id,
        "status": "recording",
        "started_at": started_at,
        "finished_at": None,
        "port": args.port,
        "duration_ms": args.duration_ms,
        "notes": args.notes,
        "files": {
            "config": {"path": "monitor.conf", "sha256": sha256_file(config_copy)},
            "events": {"path": "events.csv", "sha256": None},
            "truth": {"path": "truth.csv", "sha256": None},
        },
        "runner": {"sha256": sha256_file(runner)},
        "exit_code": None,
    }
    write_manifest(manifest_path, manifest)

    command = [str(runner), "--port", args.port, "--config", str(config_copy),
               "--duration-ms", str(args.duration_ms), "--events", str(events),
               "--truth", str(truth)]
    print(f"Trial bundle: {bundle}")
    print("Controls: s + Enter = target enters, e + Enter = target exits, q + Enter = finish")
    try:
        exit_code = subprocess.call(command)
    except KeyboardInterrupt:
        exit_code = 130

    manifest["status"] = "completed" if exit_code == 0 else "interrupted" if exit_code in (130, 143) else "failed"
    manifest["finished_at"] = utc_now()
    manifest["exit_code"] = exit_code
    for name, path in (("events", events), ("truth", truth)):
        if path.is_file():
            manifest["files"][name]["sha256"] = sha256_file(path)
    write_manifest(manifest_path, manifest)

    print(f"Capture {manifest['status']}; manifest: {manifest_path}")
    if events.exists() and truth.exists():
        print(f"Import {events} with {config_copy}, then evaluate it with {truth}.")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
