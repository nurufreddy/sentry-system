"""Exercise the real serial entry point with a pseudo-terminal, not a device."""
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

BINARY = Path(sys.argv.pop(1)).resolve()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sentry_server import parse_events
from sentry_evaluation import evaluate_trial


class LiveSerialTests(unittest.TestCase):
    def config(self, root):
        path = root / "monitor.conf"
        path.write_text("required_duration_ms=80\nmax_sample_gap_ms=250\n"
                        "missing_after_ms=400\n")
        return path

    def start(self, port, config, log, duration=60000, truth=None):
        command = [str(BINARY), "--port", str(port), "--config", str(config),
                   "--duration-ms", str(duration), "--events", str(log)]
        if truth is not None:
            command += ["--truth", str(truth)]
        return subprocess.Popen(command, stdin=subprocess.PIPE if truth is not None else None,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_query(self, master, timeout=3):
        # Discard old requests, then wait for a new one. The first device query
        # can be ignored, as the LW20/C guide describes for UART selection.
        os.set_blocking(master, False)
        while True:
            try:
                if not os.read(master, 4096):
                    break
            except BlockingIOError:
                break
        deadline = time.monotonic() + timeout
        pending = b""
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
            if ready:
                pending += os.read(master, 4096)
                if b"?LDF\r\n" in pending:
                    return
        self.fail("No documented ?LDF query was sent")

    def wait_event(self, process, log, name, count=1, timeout=5):
        """Wait for complete saved rows, allowing the child to be scheduled late."""
        deadline = time.monotonic() + timeout
        events = []
        while time.monotonic() < deadline:
            if log.exists():
                contents = log.read_text()
                # The writer can be between writes; parse only complete rows.
                complete = contents[:contents.rfind("\n") + 1]
                if complete:
                    events = parse_events(complete)
                    if sum(event["event"] == name for event in events) >= count:
                        return events
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                self.fail(f"Serial runner exited before {name}: {stdout}\n{stderr}")
            time.sleep(0.01)
        self.fail(f"Timed out waiting for {name}; saved events: {events}")

    def stop(self, process):
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
        return stdout, stderr

    def test_replies_faults_silence_and_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            master, slave = pty.openpty()
            log = root / "events.csv"
            process = self.start(os.ttyname(slave), self.config(root), log)
            try:
                self.wait_query(master)  # First request receives no reply.
                self.wait_event(process, log, "SENSOR_MISSING")
                for reply in (b"ldf,0:0.8\r\n", b"ldf,0:0.7\r\n",
                              b"not a distance\r\n", b"ldf,0:2.0\r\n",
                              b"ldf,0:230\r\n"):
                    self.wait_query(master)
                    os.write(master, reply)
                self.wait_event(process, log, "SENSOR_MISSING", count=2)
                stdout, stderr = self.stop(process)
                events = parse_events(log.read_text())
                names = [item["event"] for item in events]
                self.assertEqual(names, [
                    "SENSOR_MISSING", "SENSOR_RECOVERED", "CHECKING",
                    "ALERT_STARTED", "ALERT_CLEARED", "SENSOR_ERROR", "SENSOR_MISSING",
                ])
                self.assertEqual(events[-2]["distance_m"], -1)
                self.assertEqual(events[-2]["validity"], "OUT_OF_RANGE")
                self.assertIn("rejected or incomplete replies: 1", stdout)
                self.assertEqual(stderr, "")
                self.assertEqual([event["timestamp_ms"] for event in events],
                                 sorted(event["timestamp_ms"] for event in events))
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                os.close(master)
                os.close(slave)

    def test_disconnect_discards_fragment_and_reopens_same_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            master1, slave1 = pty.openpty()
            master2, slave2 = pty.openpty()
            path = root / "serial"
            path.symlink_to(os.ttyname(slave1))
            log = root / "events.csv"
            process = self.start(path, self.config(root), log)
            try:
                self.wait_query(master1)
                os.write(master1, b"ldf,0:0.")
                os.close(master1)
                master1 = None
                replacement = root / "next-serial"
                replacement.symlink_to(os.ttyname(slave2))
                os.replace(replacement, path)
                self.wait_query(master2)
                os.write(master2, b"8\r\n")  # Cannot complete the old fragment.
                # Do not race reconnection against the 400 ms missing boundary.
                # Deliver the first real reading only after Missing is saved.
                self.wait_event(process, log, "SENSOR_MISSING")
                self.wait_query(master2)
                os.write(master2, b"ldf,0:2.0\r\n")
                self.wait_event(process, log, "SENSOR_MISSING", count=2)
                stdout, stderr = self.stop(process)
                events = parse_events(log.read_text())
                self.assertEqual([event["event"] for event in events],
                                 ["SENSOR_MISSING", "SENSOR_RECOVERED", "OUTSIDE", "SENSOR_MISSING"])
                self.assertNotIn("CHECKING", stdout)
                self.assertIn("Serial connection lost", stderr)
                self.assertIn("Serial port reopened", stderr)
                # On hangup, the OS may discard the old fragment before the
                # decoder sees it. The new tail must always be rejected. C++
                # unit checks cover discardPartial with a consumed fragment.
                self.assertRegex(stdout, r"rejected or incomplete replies: [12]\.")
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                if master1 is not None:
                    os.close(master1)
                os.close(master2)
                os.close(slave1)
                os.close(slave2)

    def test_errors_do_not_replace_a_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.config(root)
            log = root / "events.csv"
            for args in (("--port",), ("--port", "--events"),
                         ("--port", "missing", "--duration-ms", "0"),
                         ("--port", "missing", "--duration-ms", "3600001")):
                result = subprocess.run([str(BINARY), *args, "--events", str(log)],
                                        capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 1, args)
                self.assertFalse(log.exists())
            invalid = subprocess.run([str(BINARY), "--port", str(config), "--events", str(log)],
                                     capture_output=True, text=True, timeout=3)
            self.assertEqual(invalid.returncode, 1)
            self.assertFalse(log.exists())
            master, slave = pty.openpty()
            try:
                log.write_text("preserve me\n")
                result = subprocess.run([str(BINARY), "--port", os.ttyname(slave),
                                         "--events", str(log), "--duration-ms", "1"],
                                        capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(log.read_text(), "preserve me\n")
                log.unlink()
                truth = root / "truth.csv"
                truth.write_text("preserve truth\n")
                result = subprocess.run([
                    str(BINARY), "--port", os.ttyname(slave), "--events", str(log),
                    "--truth", str(truth), "--duration-ms", "1",
                ], capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(log.exists())
                self.assertEqual(truth.read_text(), "preserve truth\n")
                same = root / "same.csv"
                result = subprocess.run([
                    str(BINARY), "--port", os.ttyname(slave), "--events", str(same),
                    "--truth", str(same), "--duration-ms", "1",
                ], capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(same.exists())
            finally:
                os.close(master)
                os.close(slave)

    def test_sigterm_closes_new_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            master, slave = pty.openpty()
            log = root / "events.csv"
            process = self.start(os.ttyname(slave), self.config(root), log, duration=60000)
            try:
                self.wait_query(master)
                os.write(master, b"ldf,0:2.0\r\n")
                self.wait_event(process, log, "OUTSIDE")
                stdout, stderr = self.stop(process)
                self.assertIn("Serial session ended", stdout)
                self.assertEqual([event["event"] for event in parse_events(log.read_text())], ["OUTSIDE"])
                self.assertTrue(log.read_text().endswith("\n"))
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                os.close(master)
                os.close(slave)

    def test_duration_limit_completes_without_replies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            master, slave = pty.openpty()
            log = root / "events.csv"
            process = self.start(os.ttyname(slave), self.config(root), log, duration=450)
            try:
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, stderr)
                events = parse_events(log.read_text())
                self.assertEqual([event["event"] for event in events], ["SENSOR_MISSING"])
                self.assertGreaterEqual(events[0]["timestamp_ms"], 400)
                self.assertIn("Serial session ended", stdout)
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                os.close(master)
                os.close(slave)

    def test_operator_labels_share_session_clock_and_discard_open_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            master, slave = pty.openpty()
            log = root / "events.csv"
            truth = root / "truth.csv"
            process = self.start(os.ttyname(slave), self.config(root), log, truth=truth)
            try:
                process.stdin.write("e\ns\ns\nunknown\n")
                process.stdin.flush()
                self.wait_query(master)
                os.write(master, b"ldf,0:2.0\r\n")
                events = self.wait_event(process, log, "OUTSIDE")
                self.wait_query(master)
                process.stdin.write("e\ns\nq\n")
                process.stdin.flush()
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, stderr)
                rows = truth.read_text().splitlines()
                self.assertEqual(rows[0], "start_ms,end_ms")
                self.assertEqual(len(rows), 2)
                start_ms, end_ms = (int(value) for value in rows[1].split(","))
                outside_ms = next(event["timestamp_ms"] for event in events
                                  if event["event"] == "OUTSIDE")
                self.assertLess(start_ms, end_ms)
                self.assertLessEqual(start_ms, outside_ms)
                self.assertLessEqual(outside_ms, end_ms)
                report = evaluate_trial({"truth_csv": truth.read_text()}, {
                    "kind": "trial_import", "status": "completed",
                    "duration_ms": events[-1]["timestamp_ms"], "events": events,
                })
                self.assertEqual(report["result"]["truth_intervals"], 1)
                self.assertEqual(report["result"]["missed_intervals"], 1)
                self.assertIn("Reference target entered", stdout)
                self.assertIn("interval saved", stdout)
                self.assertIn("Reference end ignored", stderr)
                self.assertIn("already open", stderr)
                self.assertIn("use s, e, q, or h", stderr)
                self.assertIn("Open reference interval discarded", stderr)
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                os.close(master)
                os.close(slave)


if __name__ == "__main__":
    unittest.main()
