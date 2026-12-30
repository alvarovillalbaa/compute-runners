"""T2 detached execution, readback and cancellation across real processes."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from compute_runners.detached import (cancel_attempt, inspect_attempt, read_no_launch_outcome, recover_outcome,
                                     request_digest, submit_detached, verify_no_launch_outcome, wait_attempt)
from compute_runners.local import json_bytes


WORK = """
from pathlib import Path
from time import monotonic, sleep
with Path('invocations').open('a') as file:
    file.write('started\\n')
Path('entered').touch()
deadline = monotonic() + 12
while not Path('release').exists():
    if monotonic() >= deadline:
        raise SystemExit(9)
    sleep(0.01)
Path('output.txt').write_bytes(b'known artifact\\n')
print('known stdout')
"""

LOCKED_WORK = """
from pathlib import Path
from time import monotonic, sleep
import fcntl
import subprocess
import sys

source = '''
from pathlib import Path
from time import sleep
import fcntl
with Path("descendant.lock").open("xb") as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    Path("descendant-ready").touch()
    for _ in range(800):
        if Path("release").exists():
            break
        sleep(0.01)
'''
with Path("worker.lock").open("xb") as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    child = subprocess.Popen([sys.executable, "-I", "-B", "-c", source])
    deadline = monotonic() + 6
    while not Path("descendant-ready").exists():
        if child.poll() is not None or monotonic() >= deadline:
            raise SystemExit(8)
        sleep(0.01)
    Path("entered").touch()
    child.wait(timeout=10)
"""


class DetachedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.attempt = self.root / "attempt"
        self.request = {"schema": "compute-runners.local-request/v1", "job_id": "authored-detached",
                        "cwd": str(self.root), "argv": [sys.executable, "-I", "-B", "-c", WORK],
                        "inputs": [], "outputs": ["output.txt"], "timeout_ms": 12000, "grace_ms": 100,
                        "max_log_bytes": 128}
        self.pin = request_digest(self.request)

    def read(self, timeout=None):
        args = {"expected_request_sha256": self.pin}
        if timeout is not None:
            return wait_attempt(self.attempt, timeout=timeout, **args)
        return inspect_attempt(self.attempt, **args)

    def release(self):
        (self.root / "release").touch()

    def await_worker(self):
        end = monotonic() + 5
        while not (self.root / "entered").exists() and monotonic() < end:
            sleep(0.01)
        self.assertTrue((self.root / "entered").exists())

    def own_cleanup(self):
        self.release()
        self.read(15)

    def verified_no_launch(self, reason):
        payload = (self.attempt / "outcome.json").read_bytes()
        pins = {"expected_request_sha256": self.pin, "expected_outcome_sha256": sha256(payload).hexdigest()}
        outcome = read_no_launch_outcome(self.attempt, **pins)
        self.assertEqual(outcome["reason"], reason)
        self.assertEqual(json_bytes(outcome), payload)
        verify_no_launch_outcome(outcome, **pins)
        return outcome, pins

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "compute_runners.detached", *map(str, args)],
                              capture_output=True, timeout=8, check=True).stdout

    def test_submitter_exits_before_artifact_and_second_process_verifies(self):
        request = self.root / "request.json"
        request.write_bytes(json_bytes(self.request))
        submission = json.loads(self.cli("submit", self.attempt, request, "--request-sha256", self.pin))
        self.addCleanup(self.own_cleanup)
        self.await_worker()
        running = self.read()
        self.assertEqual((running["status"], running["owner_claimed"]), ("unresolved", True))
        self.assertFalse(running["outcome_recorded"])
        self.assertFalse((self.root / "output.txt").exists())
        with self.assertRaises(TimeoutError):
            self.read(0.01)
        self.release()
        seen = json.loads(self.cli("wait", self.attempt, "--request-sha256", self.pin, "--timeout", 5))
        self.assertEqual(seen, self.read())
        self.assertEqual(seen["status"], "finished")
        self.assertEqual(seen["dispatch_id"], submission["dispatch_id"])
        self.assertEqual(seen["receipt"]["status"], "succeeded")
        self.assertEqual(seen["receipt"]["outputs"][0]["sha256"], sha256(b"known artifact\n").hexdigest())
        self.assertEqual((self.root / "invocations").read_text(), "started\n")

    def test_bad_expected_pin_never_creates_the_directory_or_starts_the_owner(self):
        edited = {**self.request, "grace_ms": 101}
        with patch("compute_runners.detached.subprocess.Popen", side_effect=AssertionError("owner started")):
            with self.assertRaisesRegex(ValueError, "differs from the expected request"):
                submit_detached(edited, self.attempt, expected_request_sha256=self.pin)
        self.assertFalse(self.attempt.exists())
        self.assertFalse((self.root / "invocations").exists())

        path = self.root / "drifted.json"
        path.write_bytes(json_bytes(edited))
        rejected = subprocess.run([sys.executable, "-B", "-m", "compute_runners.detached", "submit",
                                   str(self.attempt), str(path), "--request-sha256", self.pin],
                                  capture_output=True, timeout=8)
        self.assertEqual((rejected.returncode, rejected.stdout), (2, b""))
        self.assertIn(b"differs from the expected request", rejected.stderr)
        self.assertFalse(self.attempt.exists())

    def test_concurrent_submission_starts_one_attempt(self):
        def issue():
            try:
                return submit_detached(self.request, self.attempt)
            except FileExistsError:
                return None

        self.release()
        with ThreadPoolExecutor(max_workers=2) as pool:
            submissions = [future.result() for future in (pool.submit(issue), pool.submit(issue))]
        self.addCleanup(self.own_cleanup)
        self.assertEqual(sum(row is not None for row in submissions), 1)
        self.assertEqual(self.read(5)["receipt"]["status"], "succeeded")
        self.assertEqual((self.root / "invocations").read_text(), "started\n")

    def test_second_process_requests_cancel_and_owner_records_the_result(self):
        submit_detached(self.request, self.attempt)
        self.addCleanup(self.own_cleanup)
        self.await_worker()
        response = self.cli("cancel", self.attempt, "--request-sha256", self.pin)
        self.assertEqual(json.loads(response), {"cancel_requested": True})
        result = self.read(8)
        self.assertTrue(result["cancel_requested"])
        self.assertEqual(result["receipt"]["status"], "cancelled")
        self.assertFalse(cancel_attempt(self.attempt, expected_request_sha256=self.pin))
        self.assertFalse((self.root / "output.txt").exists())

    def test_request_receipt_and_log_corruption_are_detected(self):
        real_spawn = subprocess.Popen
        owners = []

        def observed_spawn(*args, **kwargs):
            owner = real_spawn(*args, **kwargs)
            owners.append(owner)
            return owner

        self.release()
        with patch("compute_runners.detached.subprocess.Popen", side_effect=observed_spawn):
            submit_detached(self.request, self.attempt)
        self.read(5)
        owner, = owners
        self.assertEqual(owner.wait(timeout=3), 0)
        with self.assertRaisesRegex(ValueError, "does not match"):
            inspect_attempt(self.attempt, expected_request_sha256="0" * 64)
        receipt = self.attempt / "execution" / "receipt.json"
        original = receipt.read_bytes()
        receipt.write_bytes(json_bytes({**json.loads(original), "returncode": 42}))
        with self.assertRaisesRegex(ValueError, "sealed outcome"):
            self.read()
        receipt.write_bytes(original)
        log = self.attempt / "execution" / "stdout.log"
        log.write_bytes(b"other stdout\n")
        with self.assertRaisesRegex(ValueError, "log differs"):
            self.read()

    def test_detached_inspection_and_recovery_require_consistent_terminal_status(self):
        self.release()
        submission = submit_detached(self.request, self.attempt)
        original = self.read(5)
        receipt = self.attempt / "execution/receipt.json"
        outcome = self.attempt / "outcome.json"
        genuine = receipt.read_bytes()
        original_outcome = outcome.read_bytes()
        altered = json_bytes({**original["receipt"], "returncode": 21})
        pin = sha256(altered).hexdigest()
        receipt.write_bytes(altered)
        outcome.write_bytes(json_bytes({**json.loads(original_outcome), "receipt_sha256": pin}))
        with self.assertRaisesRegex(ValueError, "receipt lifecycle"):
            self.read()

        outcome.unlink()
        recovery_pins = {"expected_request_sha256": self.pin, "expected_dispatch_id": submission["dispatch_id"]}
        with self.assertRaisesRegex(ValueError, "receipt lifecycle"):
            recover_outcome(self.attempt, **recovery_pins, expected_receipt_sha256=pin)
        self.assertFalse(outcome.exists())

        receipt.write_bytes(genuine)
        recovered = recover_outcome(self.attempt, **recovery_pins, expected_receipt_sha256=original["receipt_sha256"])
        self.assertEqual(recovered["receipt"], original["receipt"])
        self.assertEqual(outcome.read_bytes(), original_outcome)

    def test_undispatched_claim_and_confirmed_prelaunch_failure_remain_distinct(self):
        partial = self.root / "interrupted-before-publication"
        partial.mkdir()
        seen = inspect_attempt(partial, expected_request_sha256=self.pin)
        self.assertEqual((seen["status"], seen["reason"]), ("unresolved", "submission_unrecorded"))
        self.assertFalse(seen["outcome_recorded"])
        with patch("compute_runners.detached.subprocess.Popen", side_effect=OSError("authored spawn fault")):
            with self.assertRaises(OSError):
                submit_detached(self.request, self.attempt)
        seen = self.read(0)
        self.assertEqual((seen["status"], seen["reason"]), ("not_started", "owner_spawn_failed"))
        self.assertFalse(seen["owner_claimed"])
        self.assertIsNone(seen["receipt"])
        self.verified_no_launch("owner_spawn_failed")

    def test_input_rejection_in_detached_owner_does_not_run_the_command(self):
        (self.root / "input.txt").write_text("authored")
        self.request["inputs"] = [{"path": "input.txt", "sha256": "0" * 64}]
        self.pin = request_digest(self.request)
        submit_detached(self.request, self.attempt)
        seen = self.read(5)
        self.assertEqual((seen["status"], seen["reason"]), ("not_started", "execution_rejected"))
        self.assertTrue(seen["owner_claimed"])
        self.assertFalse((self.root / "invocations").exists())
        outcome, pins = self.verified_no_launch("execution_rejected")
        with self.assertRaisesRegex(ValueError, "pinned request and outcome"):
            read_no_launch_outcome(self.attempt, **{**pins, "expected_outcome_sha256": "0" * 64})
        with self.assertRaisesRegex(ValueError, "pinned request and outcome"):
            verify_no_launch_outcome(outcome, **{**pins, "expected_request_sha256": "0" * 64})

    def test_cancel_before_owner_launch_records_no_execution(self):
        real_spawn = subprocess.Popen

        def queued_owner(*args, **kwargs):
            self.assertTrue(cancel_attempt(self.attempt, expected_request_sha256=self.pin))
            return real_spawn(*args, **kwargs)

        with patch("compute_runners.detached.subprocess.Popen", side_effect=queued_owner):
            submit_detached(self.request, self.attempt)
        result = self.read(5)
        self.assertEqual((result["status"], result["reason"]), ("not_started", "cancelled_before_execution"))
        self.assertTrue(result["cancel_requested"])
        self.assertFalse((self.attempt / "execution").exists())
        _, pins = self.verified_no_launch("cancelled_before_execution")
        (self.attempt / "cancel.json").unlink()
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers"):
            read_no_launch_outcome(self.attempt, **pins)
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers"):
            self.read()

    def test_no_launch_rejects_partial_and_conflicting_execution_evidence(self):
        with patch("compute_runners.detached.subprocess.Popen", side_effect=OSError("authored spawn fault")):
            with self.assertRaises(OSError):
                submit_detached(self.request, self.attempt)
        outcome, pins = self.verified_no_launch("owner_spawn_failed")
        execution = self.attempt / "execution"
        execution.mkdir()
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers or execution slot"):
            read_no_launch_outcome(self.attempt, **pins)
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers or execution slot"):
            self.read(0)
        refused = subprocess.run([sys.executable, "-B", "-m", "compute_runners.detached", "inspect", self.attempt,
                                  "--request-sha256", self.pin], capture_output=True, timeout=8)
        self.assertEqual((refused.returncode, refused.stdout), (2, b""))
        self.assertIn(b"conflicts with the attempt markers or execution slot", refused.stderr)
        execution.rmdir()
        claim = self.attempt / "execution-claim.json"
        claim.symlink_to(self.attempt / "absent-claim")
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers or execution slot"):
            read_no_launch_outcome(self.attempt, **pins)
        with self.assertRaisesRegex(ValueError, "conflicts with the attempt markers or execution slot"):
            self.read()
        claim.unlink()
        outcome["dispatch_id"] = "0" * 32
        payload = json_bytes(outcome)
        (self.attempt / "outcome.json").write_bytes(payload)
        with self.assertRaisesRegex(ValueError, "does not match the detached submission"):
            read_no_launch_outcome(self.attempt, **{**pins, "expected_outcome_sha256": sha256(payload).hexdigest()})

    def test_unresolved_submissions_lack_no_launch_proof(self):
        self.attempt.mkdir()
        with self.assertRaisesRegex(ValueError, "pinned request and outcome"):
            read_no_launch_outcome(self.attempt, expected_request_sha256=self.pin, expected_outcome_sha256="0" * 64)

    def test_unsealed_receipt_does_not_resolve_an_attempt_or_permit_redispatch(self):
        self.release()
        submit_detached(self.request, self.attempt)
        self.assertEqual(self.read(5)["status"], "finished")
        (self.attempt / "outcome.json").unlink()
        self.assertTrue((self.attempt / "execution" / "receipt.json").exists())
        observation = self.read()
        self.assertEqual((observation["status"], observation["reason"]), ("unresolved", "outcome_unrecorded"))
        self.assertIsNone(observation["receipt"])
        with self.assertRaises(FileExistsError):
            submit_detached(self.request, self.attempt)
        self.assertEqual((self.root / "invocations").read_text(), "started\n")

    def test_recovery_requires_three_exact_pins_and_retained_log_bytes(self):
        self.release()
        submission = submit_detached(self.request, self.attempt)
        finished = self.read(5)
        outcome = self.attempt / "outcome.json"
        sealed = outcome.read_bytes()
        outcome.unlink()
        pins = {"expected_request_sha256": self.pin, "expected_dispatch_id": submission["dispatch_id"],
                "expected_receipt_sha256": finished["receipt_sha256"]}
        for key in pins:
            with self.subTest(key=key), self.assertRaises(ValueError):
                recover_outcome(self.attempt, **{**pins, key: "0" * len(pins[key])})
            self.assertFalse(outcome.exists())

        owner = self.attempt / "owner.json"
        owner_record = owner.read_bytes()
        owner.unlink()
        with self.assertRaisesRegex(ValueError, "matching execution-owner claim"):
            recover_outcome(self.attempt, **pins)
        owner.write_bytes(owner_record)

        claim = self.attempt / "execution-claim.json"
        claim_record = claim.read_bytes()
        claim.unlink()
        with self.assertRaisesRegex(ValueError, "saved local execution claim"):
            recover_outcome(self.attempt, **pins)
        claim.write_bytes(claim_record)

        stdout = self.attempt / "execution/stdout.log"
        before = stdout.read_bytes()
        stdout.write_bytes(b"different output\n")
        with self.assertRaisesRegex(ValueError, "log differs"):
            recover_outcome(self.attempt, **pins)
        self.assertFalse(outcome.exists())
        stdout.write_bytes(before)

        with ThreadPoolExecutor(max_workers=2) as pool:
            observations = list(pool.map(lambda _: recover_outcome(self.attempt, **pins), range(2)))
        self.assertEqual(observations, [finished, finished])
        self.assertEqual(outcome.read_bytes(), sealed)
        self.assertEqual((self.root / "invocations").read_text(), "started\n")

    def test_recovery_rejects_receipt_from_another_attempt_of_same_request(self):
        self.request["argv"][-1] = "print('same workload')"
        self.request["outputs"] = []
        self.pin = request_digest(self.request)
        selected = submit_detached(self.request, self.attempt)
        current = self.read(5)
        alternate = self.root / "alternate-attempt"
        submit_detached(self.request, alternate)
        other = wait_attempt(alternate, expected_request_sha256=self.pin, timeout=5)
        self.assertEqual(current["receipt"]["logs"], other["receipt"]["logs"])
        self.assertNotEqual(current["receipt"]["attempt_id"], other["receipt"]["attempt_id"])
        outcome = self.attempt / "outcome.json"
        outcome.unlink()
        (self.attempt / "execution/receipt.json").write_bytes((alternate / "execution/receipt.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "different local attempt"):
            recover_outcome(self.attempt, expected_request_sha256=self.pin,
                            expected_dispatch_id=selected["dispatch_id"],
                            expected_receipt_sha256=other["receipt_sha256"])
        self.assertFalse(outcome.exists())

    def test_detached_readback_checks_the_requested_artifact_inventory(self):
        inputs = []
        for name in ("second.txt", "first.txt"):
            (self.root / name).write_bytes(name.encode())
            inputs.append({"path": name, "sha256": sha256(name.encode()).hexdigest()})
        self.request["inputs"] = inputs
        self.request["outputs"] = ["output.txt", "unavailable.txt", "missing.txt"]
        self.request["argv"][-1] += "\nPath('unavailable.txt').mkdir()\n"
        self.pin = request_digest(self.request)
        self.release()
        submission = submit_detached(self.request, self.attempt)
        original = self.read(5)
        receipt = original["receipt"]
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual([row["path"] for row in receipt["inputs"]], ["second.txt", "first.txt"])
        self.assertEqual([row["status"] for row in receipt["outputs"]], ["observed", "unavailable", "missing"])
        receipt_path = self.attempt / "execution/receipt.json"
        outcome_path = self.attempt / "outcome.json"
        original_receipt, original_outcome = receipt_path.read_bytes(), outcome_path.read_bytes()
        pins = {"expected_request_sha256": self.pin, "expected_dispatch_id": submission["dispatch_id"]}
        first, second = receipt["inputs"]
        observed, unavailable, missing = receipt["outputs"]
        cases = (
            ("omitted input", "inputs", [first]),
            ("reordered inputs", "inputs", [second, first]),
            ("different input digest", "inputs", [{**first, "sha256": "0" * 64}, second]),
            ("boolean input size", "inputs", [{**first, "bytes": True}, second]),
            ("omitted output", "outputs", [observed, unavailable]),
            ("unexpected output", "outputs", [observed, unavailable, {**missing, "path": "surprise.txt"}]),
            ("reordered outputs", "outputs", [missing, unavailable, observed]),
            ("malformed output digest", "outputs", [{**observed, "sha256": "x" * 64}, unavailable, missing]),
            ("oversized output", "outputs", [{**observed, "bytes": 4 * 1024 * 1024 + 1}, unavailable, missing]),
            ("invalid error name", "outputs", [observed, {**unavailable, "error": ""}, missing]),
            ("missing with a size", "outputs", [observed, unavailable, {**missing, "bytes": 0}]),
        )
        for label, role, rows in cases:
            raw = json_bytes({**receipt, role: rows})
            digest = sha256(raw).hexdigest()
            receipt_path.write_bytes(raw)
            outcome_path.write_bytes(json_bytes({**json.loads(original_outcome), "receipt_sha256": digest}))
            with self.subTest(case=label, operation="inspect"):
                with self.assertRaisesRegex(ValueError, f"retained {role.removesuffix('s')}"):
                    self.read()
            outcome_path.unlink()
            with self.subTest(case=label, operation="recover"):
                with self.assertRaisesRegex(ValueError, f"retained {role.removesuffix('s')}"):
                    recover_outcome(self.attempt, **pins, expected_receipt_sha256=digest)
                self.assertFalse(outcome_path.exists())
            outcome_path.unlink(missing_ok=True)

        for name in ("first.txt", "second.txt", "output.txt"):
            (self.root / name).unlink()
        receipt_path.write_bytes(original_receipt)
        self.assertEqual(recover_outcome(self.attempt, **pins, expected_receipt_sha256=original["receipt_sha256"]),
                         original)
        self.assertEqual(outcome_path.read_bytes(), original_outcome)
        (self.attempt / "execution-claim.json").unlink()
        self.assertEqual(self.read(), original)
        self.assertEqual((self.root / "invocations").read_text(), "started\n")

    def test_recovery_never_replaces_a_recorded_outcome(self):
        self.release()
        submission = submit_detached(self.request, self.attempt)
        finished = self.read(5)
        outcome = self.attempt / "outcome.json"
        unresolved = json_bytes({**json.loads(outcome.read_bytes()), "status": "unresolved",
                                 "reason": "execution_receipt_unavailable", "receipt_sha256": None})
        outcome.write_bytes(unresolved)
        with self.assertRaisesRegex(ValueError, "conflicts with the recorded outcome"):
            recover_outcome(self.attempt, expected_request_sha256=self.pin,
                            expected_dispatch_id=submission["dispatch_id"],
                            expected_receipt_sha256=finished["receipt_sha256"])
        self.assertEqual(outcome.read_bytes(), unresolved)
        self.assertEqual(self.read()["status"], "unresolved")

    def test_finished_receipt_checks_the_pinned_timeout_and_shared_log_cap(self):
        cases = (
            ("timed_out", "import time; time.sleep(5)", "receipt elapsed time precedes the request deadline"),
            ("output_limit", "print('x' * 4096)", "discarded log bytes before reaching the request cap"),
        )
        for status, code, reason in cases:
            with self.subTest(status=status):
                request = {**self.request, "argv": [sys.executable, "-I", "-B", "-c", code], "outputs": [],
                           "timeout_ms": 250 if status == "timed_out" else 12000, "max_log_bytes": 64}
                attempt = self.root / status
                pin = request_digest(request)
                submission = submit_detached(request, attempt)
                finished = wait_attempt(attempt, expected_request_sha256=pin, timeout=5)
                receipt = finished["receipt"]
                self.assertEqual(receipt["status"], status)
                receipt_file = attempt / "execution/receipt.json"
                outcome_file = attempt / "outcome.json"
                outcome = json.loads(outcome_file.read_bytes())
                if status == "timed_out":
                    receipt["elapsed_ns"] = request["timeout_ms"] * 1_000_000 - 1
                else:
                    log_file = attempt / "execution/stdout.log"
                    retained = log_file.read_bytes()
                    self.assertEqual(len(retained), request["max_log_bytes"])
                    shorter = retained[:-1]
                    log_file.write_bytes(shorter)
                    receipt["logs"]["stdout"].update(bytes_saved=len(shorter), sha256=sha256(shorter).hexdigest())
                changed = json_bytes(receipt)
                receipt_pin = sha256(changed).hexdigest()
                receipt_file.write_bytes(changed)
                outcome_file.write_bytes(json_bytes({**outcome, "receipt_sha256": receipt_pin}))
                with self.assertRaisesRegex(ValueError, reason):
                    inspect_attempt(attempt, expected_request_sha256=pin)
                outcome_file.unlink()
                with self.assertRaisesRegex(ValueError, reason):
                    recover_outcome(attempt, expected_request_sha256=pin, expected_dispatch_id=submission["dispatch_id"],
                                    expected_receipt_sha256=receipt_pin)
                self.assertFalse(outcome_file.exists())

    def test_execution_owner_loss_releases_workload_and_descendant_leases(self):
        self.request["argv"][-1] = LOCKED_WORK
        self.pin = request_digest(self.request)
        real_spawn = subprocess.Popen
        owners = []

        def observe_spawn(*args, **kwargs):
            actor = real_spawn(*args, **kwargs)
            owners.append(actor)
            return actor

        def is_free(handle):
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(handle, fcntl.LOCK_UN)
            return True

        self.addCleanup(self.release)
        with patch("compute_runners.detached.subprocess.Popen", side_effect=observe_spawn):
            submission = submit_detached(self.request, self.attempt)
        owner, = owners
        try:
            self.await_worker()
            with (self.root / "worker.lock").open("rb") as worker, (self.root / "descendant.lock").open("rb") as child:
                self.assertFalse(is_free(worker))
                self.assertFalse(is_free(child))
                owner.kill()
                self.assertEqual(owner.wait(timeout=3), -signal.SIGKILL)
                deadline = monotonic() + 4
                while not (is_free(worker) and is_free(child)):
                    if monotonic() >= deadline:
                        self.fail("workload group survived its execution owner")
                    sleep(0.01)
        finally:
            if owner.poll() is None:
                owner.kill()
                owner.wait(timeout=3)
        result = self.read()
        self.assertEqual((result["status"], result["reason"]), ("unresolved", "outcome_unrecorded"))
        self.assertTrue(result["owner_claimed"])
        self.assertFalse((self.attempt / "execution/receipt.json").exists())
        self.assertFalse((self.root / "output.txt").exists())
        with self.assertRaisesRegex(ValueError, "retained execution receipt"):
            recover_outcome(self.attempt, expected_request_sha256=self.pin,
                            expected_dispatch_id=submission["dispatch_id"], expected_receipt_sha256="0" * 64)
