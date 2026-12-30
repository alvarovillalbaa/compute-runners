"""T1: an unknown job type produces a diagnostic and no recommendation."""
from contextlib import redirect_stderr, redirect_stdout
import io
import unittest

from compute_planner.cli import main


class CliErrorTests(unittest.TestCase):
    def test_unknown_job_type_returns_one_without_a_route(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(["route", "unknown-fixture-type"]), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("unknown job type", stderr.getvalue())
        self.assertIn("known job types:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
