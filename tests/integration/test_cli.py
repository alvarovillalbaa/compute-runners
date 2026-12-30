"""T2 the foreground CLI publishes the same bytes as the durable receipt."""

from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from .test_local import request
from compute_runners import request_digest


class CliTests(unittest.TestCase):
    def invoke(self, folder, raw, *flags):
        path = folder / "input.json"
        path.write_bytes(raw)
        source = Path(find_spec("compute_runners").origin).resolve().parents[1]
        return subprocess.run([sys.executable, "-B", "-S", "-m", "compute_runners",
                               str(path), "--attempt-dir", str(folder / "attempt"), *flags],
                              cwd=folder, env={"PYTHONPATH": str(source)},
                              capture_output=True, timeout=10)

    def test_success_and_failed_job_have_receipts_with_distinct_exit_status(self):
        for code, exit_code, state in (("pass", 0, "succeeded"), ("raise SystemExit(9)", 1, "failed")):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                observed = self.invoke(folder, json.dumps(request(folder, code)).encode())
                self.assertEqual(observed.returncode, exit_code, observed.stderr)
                self.assertEqual(observed.stdout, (folder / "attempt/receipt.json").read_bytes())
                self.assertEqual(json.loads(observed.stdout)["status"], state)

    def test_duplicate_json_is_rejected_before_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            observed = self.invoke(folder, b'{"job_id":"x","job_id":"y"}')
            self.assertEqual(observed.returncode, 2)
            self.assertEqual(observed.stdout, b"")
            self.assertIn(b"duplicate request field", observed.stderr)
            self.assertFalse((folder / "attempt").exists())

    def test_pin_applies_to_canonical_request_regardless_of_input_formatting(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            original = request(folder, "print('selected')")
            pin = request_digest(original)
            edited = {**original, "argv": [sys.executable, "-c", "print('changed')"]}
            refused = self.invoke(folder, json.dumps(edited, indent=2).encode(), "--request-sha256", pin)
            self.assertEqual((refused.returncode, refused.stdout), (2, b""))
            self.assertIn(b"differs from the expected request", refused.stderr)
            self.assertFalse((folder / "attempt").exists())
            accepted = self.invoke(folder, json.dumps(original, indent=2).encode() + b"\n", "--request-sha256", pin)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertEqual(json.loads(accepted.stdout)["request_sha256"], pin)
