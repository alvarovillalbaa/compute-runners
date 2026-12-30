"""T1: finite inputs must not silently produce overflowed or zero work estimates."""
from fractions import Fraction
import math
import unittest

from compute_economics import estimate_from_spec, format_estimate


def spec():
    return {"model": {"parameters": 600_000_000},
            "training": {"tokens_target": 1_000_000},
            "resources": {"gpus": 1, "gpu_tflops": 1,
                          "gpu_hourly_usd": 2, "utilization": 1},
            "budget": {"overhead_multiplier": 1}}


class NumericRangeTests(unittest.TestCase):
    def test_integer_assumptions_stay_exact_until_the_output_is_rounded(self):
        boundary = 2**53
        for section, key, tokens, throughput, rate, overhead, field, exact in (
            ("resources", "gpu_tflops", 1_000_000 * boundary, boundary + 1, 1, 1,
             "aggregate_gpu_hours", Fraction(boundary, boundary + 1)),
            ("resources", "gpu_hourly_usd", 1_000_000, 3, boundary + 1, 1,
             "raw_cost_usd", Fraction(boundary + 1, 3)),
            ("budget", "overhead_multiplier", 1_000_000, 3, 1, boundary + 1,
             "realistic_cost_usd", Fraction(boundary + 1, 3)),
        ):
            with self.subTest(assumption=key):
                request = spec()
                request["training"]["tokens_target"] = tokens
                request["resources"].update(gpu_tflops=throughput, gpu_hourly_usd=rate)
                request["budget"]["overhead_multiplier"] = overhead
                estimate = estimate_from_spec(request)
                output = getattr(estimate, field)
                self.assertIs(type(output), float)
                self.assertEqual(output, float(exact))
                self.assertEqual(getattr(estimate, key), request[section][key])
                self.assertIs(type(getattr(estimate, key)), int)

    def test_float_assumptions_keep_their_binary_value(self):
        request = spec()
        request["resources"].update(gpu_hourly_usd=0.3, utilization=0.1)
        estimate = estimate_from_spec(request)
        self.assertIs(type(estimate.gpu_hourly_usd), float)
        self.assertEqual(estimate.raw_cost_usd, float(Fraction(0.3) / Fraction(0.1)))
        self.assertLess(estimate.raw_cost_usd, 3.0)

    def test_large_throughput_keeps_representable_positive_hours(self):
        request = spec()
        request["resources"]["gpu_tflops"] = 1e308
        estimate = estimate_from_spec(request)
        self.assertGreater(estimate.wall_clock_hours, 0)
        self.assertTrue(math.isfinite(estimate.wall_clock_hours))
        self.assertAlmostEqual(estimate.wall_clock_hours / 1e-308, 1)

    def test_unrepresentable_cost_is_a_validation_error(self):
        request = spec()
        request["resources"].update(gpu_hourly_usd=1e308, utilization=0.1)
        with self.assertRaises(ValueError):
            estimate_from_spec(request)

    def test_huge_integer_rate_is_a_validation_error_without_overflow(self):
        request = spec()
        request["resources"]["gpu_hourly_usd"] = 10 ** 400
        with self.assertRaises(ValueError):
            estimate_from_spec(request)

    def test_positive_cost_must_not_underflow_to_free(self):
        request = spec()
        request["resources"].update(gpu_tflops=1e308, gpu_hourly_usd=1e-100)
        with self.assertRaises(ValueError):
            estimate_from_spec(request)

    def test_representable_ratio_survives_huge_integer_gpu_count(self):
        request = spec()
        request["resources"].update(gpus=10 ** 400, gpu_tflops=1e-100)
        estimate = estimate_from_spec(request)
        self.assertAlmostEqual(estimate.wall_clock_hours / 1e-300, 1)
        self.assertAlmostEqual(estimate.aggregate_gpu_hours / 1e100, 1)

    def test_tiny_utilization_does_not_lose_precision_in_intermediate_divisions(self):
        request = {"model": {"parameters": 1}, "training": {"tokens_target": 1},
                   "resources": {"gpu_tflops": 1e308, "utilization": 1e-308,
                                 "gpu_hourly_usd": 1}}
        estimate = estimate_from_spec(request)
        self.assertAlmostEqual(estimate.wall_clock_hours / (1 / 6e14), 1)

    def test_large_integer_work_formats_when_hours_are_representable(self):
        request = {"model": {"parameters": 10 ** 200},
                   "training": {"tokens_target": 10 ** 200},
                   "resources": {"gpu_tflops": 1e300, "utilization": 1,
                                 "gpu_hourly_usd": 0}}
        estimate = estimate_from_spec(request)
        self.assertEqual(estimate.training_flops, 6 * 10 ** 400)
        self.assertIn("training_flops: 6.000e+400", format_estimate(estimate))

    def test_tiny_positive_estimates_remain_distinct_from_explicit_zero(self):
        request = spec()
        request["resources"]["gpu_tflops"] = 1e308
        output = format_estimate(estimate_from_spec(request))
        self.assertIn("wall_clock_hours: 1.000e-308", output)
        self.assertIn("raw_cost_usd: 2.000e-308", output)
        request["resources"]["gpu_hourly_usd"] = 0
        self.assertIn("raw_cost_usd: 0.00", format_estimate(estimate_from_spec(request)))


if __name__ == "__main__":
    unittest.main()
