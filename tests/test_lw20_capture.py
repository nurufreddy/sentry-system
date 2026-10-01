import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / "python" / "lw20_capture.py"


class Lw20CaptureTests(unittest.TestCase):
    def make_runner(self, root, exit_code=0):
        runner = root / "runner.py"
        runner.write_text(
            "#!/usr/bin/env python3\n"
            "import pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "events = pathlib.Path(args[args.index('--events') + 1])\n"
            "truth = pathlib.Path(args[args.index('--truth') + 1])\n"
            "events.write_text('timestamp_ms,sensor_id,event,distance_m,validity,health,zone,alert_active,near_duration_ms,message\\n')\n"
            "truth.write_text('start_ms,end_ms\\n')\n"
            f"raise SystemExit({exit_code})\n"
        )
        runner.chmod(runner.stat().st_mode | stat.S_IXUSR)
        return runner

    def run_capture(self, root, runner, *extra):
        config = root / "source.conf"
        config.write_text("zone_m = 5\n")
        return subprocess.run([
            sys.executable, str(CAPTURE), "--port", "/dev/example",
            "--runner", str(runner), "--config", str(config),
            "--output-dir", str(root / "trials"), "--trial-id", "bench-001",
            "--duration-ms", "1234", "--notes", "indoors, measured target", *extra,
        ], capture_output=True, text=True, timeout=5)

    def test_completed_bundle_snapshots_and_hashes_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.run_capture(root, self.make_runner(root))
            self.assertEqual(result.returncode, 0, result.stderr)
            bundle = root / "trials" / "bench-001"
            manifest = json.loads((bundle / "manifest.json").read_text())
            self.assertEqual(manifest["schema"], "sentry-lw20-trial-v1")
            self.assertEqual(manifest["status"], "completed")
            self.assertEqual(manifest["exit_code"], 0)
            self.assertEqual(manifest["duration_ms"], 1234)
            self.assertEqual(manifest["notes"], "indoors, measured target")
            self.assertEqual((bundle / "monitor.conf").read_text(), "zone_m = 5\n")
            for name in ("config", "events", "truth"):
                item = manifest["files"][name]
                contents = (bundle / item["path"]).read_bytes()
                self.assertEqual(item["sha256"], hashlib.sha256(contents).hexdigest())
            self.assertIn("Import ", result.stdout)

    def test_existing_bundle_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "trials" / "bench-001"
            bundle.mkdir(parents=True)
            marker = bundle / "keep.txt"
            marker.write_text("keep")
            result = self.run_capture(root, self.make_runner(root))
            self.assertEqual(result.returncode, 2)
            self.assertEqual(marker.read_text(), "keep")
            self.assertIn("already exists", result.stderr)

    def test_failed_runner_keeps_diagnostic_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.run_capture(root, self.make_runner(root, exit_code=7))
            self.assertEqual(result.returncode, 7)
            manifest = json.loads((root / "trials" / "bench-001" / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["exit_code"], 7)
            self.assertIsNotNone(manifest["files"]["events"]["sha256"])

    def test_invalid_inputs_create_no_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = self.make_runner(root)
            for extra in (("--trial-id", "../escape"), ("--duration-ms", "0")):
                result = self.run_capture(root, runner, *extra)
                self.assertEqual(result.returncode, 2)
            self.assertFalse((root / "trials").exists())


if __name__ == "__main__":
    unittest.main()
