"""T2: authored files exercise input failures without contacting providers."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from compute_economics.cli import main


class CliContractTests(unittest.TestCase):
    def test_rate_cannot_become_free_when_the_input_literal_underflows(self):
        prefix = ('{"model":{"parameters":600000000},"training":{"tokens_target":1000000},'
                  '"resources":{"gpu_tflops":1,"utilization":1,"gpu_hourly_usd":')
        suffix = '},"budget":{"overhead_multiplier":1}}'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            cases = (("2e-324", None), ("-1E-400", None),
                     ("0e-400", "0.00"), ("-0E+400", "0.00"), ("3e-324", "4.941e-324"))
            for literal, expected_cost in cases:
                with self.subTest(rate=literal):
                    path.write_text(prefix + literal + suffix, encoding="utf-8")
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        code = main(["estimate-cost", str(path)])
                    if expected_cost is None:
                        self.assertEqual((code, stdout.getvalue()), (1, ""))
                        self.assertIn("JSON number underflows to zero", stderr.getvalue())
                    else:
                        self.assertEqual((code, stderr.getvalue()), (0, ""))
                        self.assertIn(f"raw_cost_usd: {expected_cost}", stdout.getvalue().splitlines())

    def test_integer_and_float_rate_literals_keep_their_input_precision(self):
        prefix = ('{"model":{"parameters":600000000},"training":{"tokens_target":1000000},'
                  '"resources":{"gpu_tflops":3,"utilization":1,"gpu_hourly_usd":')
        suffix = '},"budget":{"overhead_multiplier":1}}'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            for literal, formatted in (("9007199254740993", "3002399751580331.00"),
                                       ("9007199254740993.0", "3002399751580330.50")):
                with self.subTest(rate=literal):
                    path.write_text(prefix + literal + suffix, encoding="utf-8")
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        self.assertEqual(main(["estimate-cost", str(path)]), 0)
                    self.assertEqual(stderr.getvalue(), "")
                    self.assertIn(f"raw_cost_usd: {formatted}", stdout.getvalue().splitlines())

    def test_invalid_input_has_error_exit_without_an_estimate(self):
        for content in ("{", "[]", "null", "{}",
                        '{"model":{"parameters":1},"training":{"tokens_target":1},"resources":{}}'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "request.json"
                path.write_text(content, encoding="utf-8")
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assertEqual(main(["estimate-cost", str(path)]), 1)
                self.assertEqual(stdout.getvalue(), "")
                self.assertTrue(stderr.getvalue().startswith("ERROR:"))

    def test_ambiguous_or_nonfinite_extension_values_never_emit_an_estimate(self):
        source = '{"model":{"parameters":1},"training":{"tokens_target":1},"resources":{"gpu_hourly_usd":1}'
        cases = (
            (r',"extension":{"label":1,"\u006cabel":2}', "JSON object keys must be unique"),
            (',"extension":[1e400]', "JSON numbers must be finite"),
            (',"extension":NaN', "JSON numbers must be finite"),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            for extra, reason in cases:
                with self.subTest(extra=extra):
                    path.write_text(source + extra + "}", encoding="utf-8")
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        self.assertEqual(main(["estimate-cost", str(path)]), 1)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertIn(reason, stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
