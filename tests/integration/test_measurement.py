"""T2 read the actual published receipt and validate its elapsed boundary."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compute_runners import submit
from compute_runners.local import json_bytes
from compute_runners.measurement import BOUNDARY, elapsed_observation
from .test_local import request


class ElapsedObservationTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        root = Path(scratch)
        attempt = root / "attempt"
        self.receipt = submit(request(root, "pass", outputs=["absent.txt"]), attempt).wait(5)
        self.raw = (attempt / "receipt.json").read_bytes()
        request_raw = (attempt / "request.json").read_bytes()
        self.request = json.loads(request_raw)
        self.request_pin = sha256(request_raw).hexdigest()

    def project(self, raw, **override):
        pins = {"expected_receipt_sha256": sha256(raw).hexdigest(), "expected_request_sha256": self.request_pin}
        return elapsed_observation(raw, **{**pins, **override})

    def test_project_exact_elapsed_from_an_observed_exit_with_missing_output(self):
        result = self.project(self.raw)
        self.assertEqual(result["measurement"], {"unit": "ns", "boundary": BOUNDARY})
        self.assertEqual(result["elapsed_ns"], self.receipt["elapsed_ns"])
        self.assertEqual(result["runner_status"], "succeeded")
        self.assertEqual(self.receipt["outputs"], [{"path": "absent.txt", "status": "missing"}])
        self.assertEqual(result["attempt_id"], self.receipt["attempt_id"])

    def test_both_byte_pins_and_canonical_wire_are_enforced(self):
        for arguments in ({"expected_receipt_sha256": "0" * 64}, {"expected_request_sha256": "0" * 64}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.project(self.raw, **arguments)
        with self.assertRaisesRegex(ValueError, "canonical"):
            self.project(json.dumps(self.receipt, indent=2).encode())

    def test_explicit_request_checks_deadline_and_artifact_inventory(self):
        self.assertEqual(self.project(self.raw, request=self.request), self.project(self.raw))
        deadline = self.request["timeout_ms"] * 1_000_000
        for elapsed in (deadline - 1, deadline):
            raw = json_bytes({**self.receipt, "status": "timed_out", "elapsed_ns": elapsed})
            if elapsed < deadline:
                with self.assertRaisesRegex(ValueError, "elapsed time precedes the request deadline"):
                    self.project(raw, request=self.request)
            else:
                self.assertEqual(self.project(raw, request=self.request)["elapsed_ns"], deadline)
        with self.assertRaisesRegex(ValueError, "differs from the expected request"):
            self.project(self.raw, request={**self.request, "timeout_ms": self.request["timeout_ms"] + 1})
        forged = {**self.receipt, "outputs": [{"path": "a-different-file.txt", "status": "missing"}]}
        with self.assertRaisesRegex(ValueError, "output observation differs from the requested path"):
            self.project(json_bytes(forged), request=self.request)

    def test_nonterminal_or_malformed_elapsed_remains_unavailable(self):
        for fields in ({"elapsed_ns": -1}, {"elapsed_ns": None}, {"elapsed_ns": True}, {"status": "running"},
                       {"attempt_id": "unknown"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "terminal elapsed"):
                self.project(json_bytes({**self.receipt, **fields}))

    def test_elapsed_rejects_lifecycle_contradictions_even_with_matching_pins(self):
        for fields in (
            {"returncode": 7},
            {"returncode": False},
            {"returncode": None},
            {"execution_observed": False},
            {"execution_observed": 1},
            {"workload_pid": False},
            {"workload_pid": None},
            {"supervisor_returncode": True},
            {"status": "failed"},
            {"status": "cancelled", "cancel_requested": False},
            {"status": "launch_failed"},
            {"launch_error": {"error": "FileNotFoundError", "errno": 2}},
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "receipt lifecycle"):
                self.project(json_bytes({**self.receipt, **fields}))
        missing_pid = {key: value for key, value in self.receipt.items() if key != "workload_pid"}
        with self.assertRaisesRegex(ValueError, "receipt lifecycle"):
            self.project(json_bytes(missing_pid))
        self.assertEqual(self.project(self.raw)["elapsed_ns"], self.receipt["elapsed_ns"])

    def test_observed_failure_and_measured_launch_failure_both_supply_elapsed_usage(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for label, options, status, code in (
                ("exit", {}, "failed", 7),
                ("spawn", {"argv": [str(root / "missing-executable")]}, "launch_failed", None),
            ):
                with self.subTest(label=label):
                    destination = root / label
                    actual = submit(request(root, "raise SystemExit(7)", **options), destination).wait(5)
                    raw = (destination / "receipt.json").read_bytes()
                    pin = sha256((destination / "request.json").read_bytes()).hexdigest()
                    measured = self.project(raw, expected_request_sha256=pin)
                    self.assertEqual((actual["status"], actual["returncode"]), (status, code))
                    self.assertEqual(measured["runner_status"], status)
                    self.assertEqual(measured["elapsed_ns"], actual["elapsed_ns"])

    def test_output_limit_requires_discarded_log_bytes(self):
        with self.assertRaisesRegex(ValueError, "terminal status contradicts the retained log counts"):
            self.project(json_bytes({**self.receipt, "status": "output_limit"}))

        with TemporaryDirectory() as directory:
            root = Path(directory)
            attempt = root / "attempt"
            actual = submit(request(root, 'print("x" * 4096)', max_log_bytes=64), attempt).wait(5)
            pin = sha256((attempt / "request.json").read_bytes()).hexdigest()
            self.assertEqual(actual["status"], "output_limit")
            self.assertEqual(self.project(json_bytes(actual), expected_request_sha256=pin)["runner_status"],
                             "output_limit")
            successful = {**actual, "status": "succeeded", "returncode": 0}
            with self.assertRaisesRegex(ValueError, "terminal status contradicts the retained log counts"):
                self.project(json_bytes(successful), expected_request_sha256=pin)
            earlier_timeout = {**actual, "status": "timed_out"}
            self.assertEqual(self.project(json_bytes(earlier_timeout), expected_request_sha256=pin)["runner_status"],
                             "timed_out")
