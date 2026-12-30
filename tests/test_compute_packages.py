"""Offline source checks for the two package roots. No installed-wheel claims."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest


PACKAGES = Path(__file__).resolve().parents[1] / "packages"
ECONOMICS = PACKAGES / "compute-economics"
PLANNER = PACKAGES / "compute-planner"


class ComputePackageTests(unittest.TestCase):
    def isolated(self, roots, code, *args, status=0):
        """Use just the selected source roots plus the standard library."""
        paths = [str(root / "src") for root in roots]
        program = f"import sys\nsys.path[:0] = {paths!r}\n" + textwrap.dedent(code)
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", program, *args],
                # Child CLI checks inherit only the package under test.
                env={**os.environ, "PYTHONPATH": os.pathsep.join(paths), "PYTHONNOUSERSITE": "1"},
                cwd=work, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result

    def test_independent_sources(self):
        for root, other in [(ECONOMICS, PLANNER), (PLANNER, ECONOMICS)]:
            with self.subTest(distribution=root.name):
                project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
                module = root.name.replace("-", "_")
                self.assertEqual(project["name"], root.name)
                self.assertEqual(project["dependencies"], [])
                self.assertEqual(project["scripts"][root.name], f"{module}.cli:main")
                self.isolated([root], """
                    import importlib.util
                    import runpy
                    import unittest
                    from pathlib import Path
                    root = Path(sys.argv[1])
                    for name in (sys.argv[2], "lab"):
                        if importlib.util.find_spec(name) is not None:
                            raise RuntimeError(f"Unexpected package {name}")
                    tests = unittest.defaultTestLoader.discover(str(root / "tests"))
                    if not tests.countTestCases() or not unittest.TextTestRunner().run(tests).wasSuccessful():
                        sys.exit(1)
                    runpy.run_path(str(root / "examples/quickstart.py"), run_name="__main__")
                """, root, other.name.replace("-", "_"))

    def test_estimate_command(self):
        code = "from compute_economics.cli import main; sys.exit(main())"
        result = self.isolated([ECONOMICS], code, "estimate-cost", ECONOMICS / "examples/estimate.json")
        self.assertEqual(result.stdout.splitlines(), [
            "parameters: 124000000", "tokens: 500000000", "training_flops: 3.720e+17",
            "wall_clock_hours: 3.60", "aggregate_gpu_hours: 3.60",
            "raw_cost_usd: 2.48", "realistic_cost_usd: 4.97",
        ])
        bad = self.isolated([ECONOMICS], code, "estimate-cost", "absent.json", status=1)
        self.assertIn("ERROR:", bad.stderr)

    def test_route_command(self):
        code = "from compute_planner.cli import main; sys.exit(main())"
        result = self.isolated([PLANNER], code, "route", "pretrain_smoke")
        self.assertEqual(result.stdout.splitlines(), ["local", "runpod", "lambda_cloud"])
        bad = self.isolated([PLANNER], code, "route", "unknown", status=1)
        self.assertIn("unknown job type", bad.stderr)

    def test_handoff_by_value(self):
        self.isolated([ECONOMICS, PLANNER], """
            from math import isclose
            from compute_economics import estimate_from_spec
            from compute_planner import Job, cheapest_first, fifo, value_first

            estimate = estimate_from_spec({
                "stage": "pretrain",
                "model": {"parameters": 300_459_008},
                "training": {"tokens_target": 134_217_728},
                "resources": {"gpus": 1, "gpu_hourly_usd": 0.69, "gpu_tflops": 82, "utilization": 0.35},
                "budget": {"overhead_multiplier": 2},
            })
            cost = estimate.realistic_cost_usd
            assert isclose(estimate.wall_clock_hours, 2.341866, abs_tol=1e-6)
            assert isclose(cost, 3.231775, abs_tol=1e-6)
            jobs = [
                Job("A", "pretrain_smoke", 4, 4, 1),
                Job("B", "pretrain_smoke", 2, 1, 1),
                Job("C", "pretrain_smoke", 9, cost, 0.5),
            ]
            for policy, expected in [(fifo, "ABC"), (cheapest_first, "BCA"), (value_first, "CBA")]:
                assert "".join(job.job_id for job in policy(jobs)) == expected, policy.__name__
        """)


if __name__ == "__main__":
    unittest.main()
