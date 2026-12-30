"""T2 real local commands and disposable artifact paths."""

from contextlib import ExitStack
from errno import EPERM
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

from compute_runners import request_digest, submit
from compute_runners.local import Attempt, _file_identity


def request(directory, code, **overrides):
    return {"schema": "compute-runners.local-request/v1", "job_id": "authored",
            "argv": [sys.executable, "-B", "-c", code], "cwd": str(directory),
            "inputs": [], "outputs": [], "timeout_ms": 3000, "grace_ms": 150,
            "max_log_bytes": 2048, **overrides}


class LocalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.attempt = self.root / "attempt"

    def start(self, code, **overrides):
        running = submit(request(self.root, code, **overrides), self.attempt)

        def cleanup():
            if running.status()["status"] in ("starting", "running"):
                running.cancel()
                running.wait(5)

        self.addCleanup(cleanup)
        return running

    def await_marker(self, name):
        marker = self.root / name
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(marker.exists(), name)

    def test_success_binds_exact_inputs_request_logs_and_observed_output(self):
        raw = b"fixture\n"
        (self.root / "input.txt").write_bytes(raw)
        with patch.dict("os.environ", {"LAB_RUNNER_TEST_SENTINEL": "parent-only"}):
            handle = self.start(
                'import os; from pathlib import Path; '
                'Path("out.txt").write_bytes(Path("input.txt").read_bytes().upper()); '
                'print(os.environ.get("LAB_RUNNER_TEST_SENTINEL", "absent"))',
                inputs=[{"path": "input.txt", "sha256": sha256(raw).hexdigest()}],
                outputs=["out.txt"],
            )
        result = handle.wait(5)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["returncode"], 0)
        self.assertTrue(result["execution_observed"])
        self.assertEqual((self.attempt / "stdout.log").read_bytes(), b"absent\n")
        self.assertEqual(result["logs"]["stdout"]["sha256"], sha256(b"absent\n").hexdigest())
        self.assertEqual(result["inputs"][0]["sha256"], sha256(raw).hexdigest())
        self.assertEqual(result["outputs"], [{"path": "out.txt", "status": "observed", "bytes": len(raw),
                                             "sha256": sha256(raw.upper()).hexdigest()}])
        self.assertEqual(result["request_sha256"], sha256((self.attempt / "request.json").read_bytes()).hexdigest())
        self.assertEqual(json.loads((self.attempt / "receipt.json").read_bytes()), result)
        self.assertEqual(handle.status(), result)
        self.assertFalse(handle.cancel())

    def test_exit_failure_and_missing_artifact_are_independent(self):
        result = self.start("raise SystemExit(7)", outputs=["missing.txt"]).wait(5)
        self.assertEqual((result["status"], result["returncode"]), ("failed", 7))
        self.assertEqual(result["outputs"], [{"path": "missing.txt", "status": "missing"}])
        new = self.root / "new-attempt"
        empty = submit(request(self.root, "pass", outputs=["missing.txt"]), new).wait(5)
        self.assertEqual(empty["status"], "succeeded")
        self.assertEqual(empty["outputs"], result["outputs"])
        self.assertNotEqual(empty["attempt_id"], result["attempt_id"])

    def test_pin_is_checked_before_input_access_and_attempt_creation(self):
        original = request(self.root, "pass", inputs=[{"path": "absent", "sha256": "0" * 64}])
        pin = request_digest(original)
        edited = {**original, "timeout_ms": 3010}
        with patch("compute_runners.local._file_identity", side_effect=AssertionError("input accessed")):
            with self.assertRaisesRegex(ValueError, "differs from the expected request"):
                submit(edited, self.attempt, expected_request_sha256=pin)
            for bad in (True, b"a" * 64, "A" * 64, "f" * 63):
                with self.subTest(pin=bad), self.assertRaisesRegex(ValueError, "lowercase SHA-256"):
                    submit(original, self.attempt, expected_request_sha256=bad)
        self.assertFalse(self.attempt.exists())

    def test_input_preflight_and_launch_use_the_same_frozen_request(self):
        raw = b"authored fixture\n"
        (self.root / "input.txt").write_bytes(raw)
        (self.root / "excluded.txt").touch()
        original = request(self.root, "print('admitted')", inputs=[{"path": "input.txt", "sha256": sha256(raw).hexdigest()}],
                           outputs=["missing.txt"])
        pin = request_digest(original)

        def record(path):
            if path.name == "input.txt":
                original["outputs"].append("excluded.txt")
                original["argv"][-1] = "print('changed')"
            return _file_identity(path)

        with patch("compute_runners.local._file_identity", side_effect=record):
            receipt = submit(original, self.attempt, expected_request_sha256=pin).wait(5)
        self.assertEqual(receipt["request_sha256"], pin)
        self.assertEqual(receipt["outputs"], [{"path": "missing.txt", "status": "missing"}])
        self.assertEqual((self.attempt / "stdout.log").read_bytes(), b"admitted\n")
        self.assertNotEqual(request_digest(original), pin)

    def test_launch_failure_has_no_workload_pid_or_exit_code(self):
        for name, overrides in (("missing-program", {"argv": [str(self.root / "missing")]}),
                                ("missing-cwd", {"cwd": str(self.root / "not-there")})):
            with self.subTest(name=name):
                result = submit(request(self.root, "pass", **overrides), self.root / name).wait(5)
                self.assertEqual(result["status"], "launch_failed")
                self.assertFalse(result["execution_observed"])
                self.assertIsNone(result["workload_pid"])
                self.assertIsNone(result["returncode"])
                self.assertEqual(result["launch_error"]["error"], "FileNotFoundError")

    def test_rejected_inputs_and_duplicate_destination_do_not_launch(self):
        (self.root / "input.txt").write_bytes(b"fixture")
        for overrides, message in (
            ({"inputs": [{"path": "input.txt", "sha256": "0" * 64}]}, "input SHA-256"),
            ({"outputs": ["input.txt"]}, "already exists"),
            ({"outputs": ["../outside"]}, "output path"),
            ({"argv": ["python3"]}, "absolute executable"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                submit(request(self.root, 'open("launch-marker","w").close()', **overrides), self.attempt)
            self.assertFalse(self.attempt.exists())
        self.assertFalse((self.root / "launch-marker").exists())
        first = self.start("pass").wait(5)
        with self.assertRaises(FileExistsError):
            submit(request(self.root, 'open("launch-marker","w").close()'), self.attempt)
        self.assertFalse((self.root / "launch-marker").exists())
        self.assertEqual(json.loads((self.attempt / "receipt.json").read_bytes()), first)

    def test_log_cap_records_whole_attempt_outcome_even_after_fast_exit(self):
        receipt = self.start('import sys; sys.stdout.write("x"*4096); sys.stderr.write("y"*4096)',
                             max_log_bytes=64).wait(5)
        self.assertEqual(receipt["status"], "output_limit")
        self.assertGreater(sum(row["bytes_observed"] for row in receipt["logs"].values()), 64)
        self.assertEqual(sum(row["bytes_saved"] for row in receipt["logs"].values()), 64)
        self.assertEqual(sum((self.attempt / f"{label}.log").stat().st_size for label in receipt["logs"]), 64)

    def test_observation_timeout_preserves_attempt_and_cancellation_is_observed(self):
        handle = self.start('from pathlib import Path; import time; Path("ready").touch(); time.sleep(5)')
        self.await_marker("ready")
        before = handle.status()
        with self.assertRaisesRegex(TimeoutError, "observation"):
            handle.wait(0.001)
        self.assertEqual(before["attempt_id"], handle.status()["attempt_id"])
        self.assertEqual(handle.status()["status"], "running")
        self.assertTrue(handle.cancel())
        final = handle.wait(5)
        self.assertEqual(final["status"], "cancelled")
        self.assertEqual(final["returncode"], -signal.SIGTERM)
        self.assertTrue(final["cancel_requested"])

    def test_execution_deadline_is_distinct_from_observation_timeout(self):
        handle = self.start("import time; time.sleep(5)", timeout_ms=350)
        receipt = handle.wait(5)
        self.assertEqual(receipt["status"], "timed_out")
        self.assertFalse(receipt["cancel_requested"])
        self.assertGreaterEqual(receipt["elapsed_ns"], 350_000_000)
        self.assertIn("SIGTERM", [event["signal"] for event in receipt["group_signals"]])

    def test_signal_denied_closes_the_lease_without_another_group_signal(self):
        for failed_signal in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(failed_signal=failed_signal):
                process = Mock(pid=123, returncode=None, stdin=BytesIO(), stdout=BytesIO(), stderr=BytesIO())

                def reap(*, timeout):
                    self.assertEqual(timeout, 1)
                    self.assertTrue(process.stdin.closed)
                    return -signal.SIGKILL

                process.wait.side_effect = reap
                root = self.root / failed_signal.name
                refusal = PermissionError(EPERM, "authored group signal denial")
                with ExitStack() as stack:
                    stack.enter_context(patch("compute_runners.local.subprocess.Popen", return_value=process))
                    killpg = stack.enter_context(patch("compute_runners.local.os.killpg", side_effect=refusal))
                    if failed_signal == signal.SIGTERM:
                        stack.enter_context(patch("compute_runners.local.monotonic_ns", side_effect=(0, 3_000_000_000)))
                        stack.enter_context(patch("compute_runners.local.selectors.DefaultSelector"))
                    else:
                        stack.enter_context(patch.object(Attempt, "_monitor",
                                                         side_effect=ValueError("authored monitor failure")))
                    handle = submit(request(self.root, "pass"), root)
                    with self.assertRaisesRegex(RuntimeError, rf"{failed_signal.name} denied") as failure:
                        handle.wait(5)
                    killpg.assert_called_once_with(process.pid, failed_signal)
                process.wait.assert_called_once_with(timeout=1)
                self.assertIs(failure.exception.__cause__.__cause__, refusal)
                status = handle.status()
                self.assertEqual(status["status"], "unknown")
                self.assertFalse(status["receipt_published"])
                self.assertEqual(status["controller_error"], {"reason": "process_group_signal_denied",
                                                              "signal": failed_signal.name, "errno": EPERM})
                self.assertFalse((root / "receipt.json").exists())
                self.assertTrue(process.stdout.closed and process.stderr.closed)

    def test_signal_denied_finishes_observation_while_the_reaper_still_waits(self):
        process = Mock(pid=123, returncode=None, stdin=BytesIO(), stdout=BytesIO(), stderr=BytesIO())
        background, release, reaped = Event(), Event(), Event()

        def wait(timeout=None):
            if timeout == 1:
                raise subprocess.TimeoutExpired("authored supervisor", timeout)
            background.set()
            release.wait(5)
            reaped.set()
            return -signal.SIGKILL

        process.wait.side_effect = wait
        with patch("compute_runners.local.subprocess.Popen", return_value=process), patch.object(
            Attempt, "_monitor", side_effect=ValueError("authored monitor failure")
        ), patch(
            "compute_runners.local.os.killpg", side_effect=PermissionError(EPERM, "authored refusal")
        ) as killpg:
            try:
                handle = submit(request(self.root, "pass"), self.attempt)
                with self.assertRaisesRegex(RuntimeError, "SIGKILL denied"):
                    handle.wait(5)
                self.assertTrue(background.wait(5))
                self.assertFalse(reaped.is_set())
                self.assertTrue(process.stdin.closed)
                self.assertFalse((self.attempt / "receipt.json").exists())
                killpg.assert_called_once_with(process.pid, signal.SIGKILL)
            finally:
                release.set()
            self.assertTrue(reaped.wait(5))
        self.assertEqual(handle.status()["status"], "unknown")
        self.assertFalse((self.attempt / "receipt.json").exists())

    def test_cancellation_reaches_a_same_group_descendant_and_escalates(self):
        descendant = ('from pathlib import Path\nimport signal, sys, time\n'
                      'def stop(*args):\n Path("child-stopped").touch()\n sys.exit(0)\n'
                      'signal.signal(signal.SIGTERM, stop)\n'
                      'Path("child-ready").touch()\n'
                      'time.sleep(10)\n')
        code = ('import signal, subprocess, sys, time\n'
                'signal.signal(signal.SIGTERM, lambda *_: None)\n'
                f'subprocess.Popen([sys.executable, "-B", "-c", {descendant!r}])\n'
                'time.sleep(10)\n')
        handle = self.start(code, grace_ms=400, timeout_ms=5000)
        self.await_marker("child-ready")
        self.assertTrue(handle.cancel())
        receipt = handle.wait(5)
        self.assertEqual(receipt["status"], "cancelled")
        self.assertEqual(receipt["supervisor_returncode"], -signal.SIGKILL)
        self.assertIsNone(receipt["returncode"])
        self.assertEqual([event["signal"] for event in receipt["group_signals"]], ["SIGTERM", "SIGKILL"])
        self.assertTrue((self.root / "child-stopped").is_file())

    def test_lost_supervisor_preserves_unknown_workload_exit(self):
        code = ('import os, time, signal; time.sleep(0.05); '
                'parent = os.getppid(); assert parent > 1 and parent == os.getpgrp(); '
                'os.kill(parent, signal.SIGKILL); '
                'time.sleep(5); open("late-output","w").close()')
        result = self.start(code, outputs=["late-output"]).wait(5)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["returncode"])
        self.assertEqual(result["supervisor_returncode"], -signal.SIGKILL)
        self.assertEqual(result["outputs"], [{"path": "late-output", "status": "missing"}])
        self.assertEqual(json.loads((self.attempt / "receipt.json").read_bytes()), result)
