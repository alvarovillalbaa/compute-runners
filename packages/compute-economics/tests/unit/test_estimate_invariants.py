"""T1: dimensional invariants and input rejection for the authored cost model."""
from copy import deepcopy
import unittest

from compute_economics import estimate_from_spec


def spec():
    return {"model": {"parameters": 600_000_000},
            "training": {"tokens_target": 1_000_000},
            "resources": {"gpus": 1, "gpu_tflops": 1,
                          "gpu_hourly_usd": 2, "utilization": 1},
            "budget": {"overhead_multiplier": 1}}


class EstimateInvariantTests(unittest.TestCase):
    def test_doubling_parameters_or_tokens_doubles_work_and_cost(self):
        baseline = estimate_from_spec(spec())
        for section, field in (("model", "parameters"), ("training", "tokens_target")):
            changed = spec()
            changed[section][field] *= 2
            with self.subTest(field=field):
                result = estimate_from_spec(changed)
                self.assertEqual(result.training_flops, 2 * baseline.training_flops)
                self.assertAlmostEqual(result.wall_clock_hours, 2 * baseline.wall_clock_hours)
                self.assertAlmostEqual(result.raw_cost_usd, 2 * baseline.raw_cost_usd)

    def test_halving_utilization_doubles_time_and_cost(self):
        changed = spec()
        changed["resources"]["utilization"] = 0.5
        result = estimate_from_spec(changed)
        self.assertAlmostEqual(result.wall_clock_hours, 2)
        self.assertAlmostEqual(result.raw_cost_usd, 4)

    def test_overhead_changes_only_adjusted_cost(self):
        changed = spec()
        changed["budget"]["overhead_multiplier"] = 3
        result = estimate_from_spec(changed)
        self.assertAlmostEqual(result.wall_clock_hours, 1)
        self.assertAlmostEqual(result.raw_cost_usd, 2)
        self.assertAlmostEqual(result.realistic_cost_usd, 6)

    def test_call_does_not_mutate_assumptions(self):
        assumptions = spec()
        original = deepcopy(assumptions)
        estimate_from_spec(assumptions)
        self.assertEqual(assumptions, original)

    def test_quantities_require_positive_integers_without_coercion(self):
        for section, field in (("model", "parameters"), ("training", "tokens_target"),
                               ("resources", "gpus")):
            for value in (True, False, 0, -1, 1.5, "1", None):
                changed = spec()
                changed[section][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    estimate_from_spec(changed)

    def test_rates_require_finite_values_without_boolean_coercion(self):
        for section, field in (("resources", "gpu_tflops"), ("resources", "gpu_hourly_usd"),
                               ("resources", "utilization"), ("budget", "overhead_multiplier")):
            for value in (True, False, -1, float("nan"), float("inf"), -float("inf"), "1", None):
                changed = spec()
                changed[section][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    estimate_from_spec(changed)

    def test_zero_is_only_valid_for_price(self):
        for section, field in (("resources", "gpu_tflops"), ("resources", "utilization"),
                               ("budget", "overhead_multiplier")):
            changed = spec()
            changed[section][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                estimate_from_spec(changed)

    def test_utilization_cannot_exceed_one(self):
        changed = spec()
        changed["resources"]["utilization"] = 1.01
        with self.assertRaisesRegex(ValueError, "utilization must not exceed 1"):
            estimate_from_spec(changed)

    def test_sections_and_top_level_must_be_objects(self):
        for value in (None, [], 1, "spec"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                estimate_from_spec(value)
        for section in ("model", "training", "resources", "budget"):
            with self.subTest(section=section), self.assertRaises(ValueError):
                estimate_from_spec({**spec(), section: []})


if __name__ == "__main__":
    unittest.main()
