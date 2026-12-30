"""T1 regressions for inputs that made policy scores unordered or inaccurate."""

from itertools import permutations
import math
import sys
import unittest

from compute_planner import Job, cheapest_first, fifo, value_first, value_per_dollar


class JobNumericTests(unittest.TestCase):
    def test_scoring_fields_reject_invalid_numeric_values(self):
        values = (-1, math.nan, math.inf, -math.inf, True, "1", None, 10**400)
        for field in ("expected_value", "expected_cost_usd", "risk"):
            for value in values:
                fields = {"expected_value": 2, "expected_cost_usd": 1, "risk": 1}
                fields[field] = value
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    Job("work", "evals", **fields)

    def test_deadline_accepts_absence_and_zero_but_rejects_invalid_values(self):
        for value in (None, 0, 1.5):
            self.assertEqual(Job("work", "evals", 2, 1, 1, value).deadline_hours, value)
        for value in (-1, math.nan, math.inf, False, "1", 10**400):
            with self.subTest(deadline=value), self.assertRaisesRegex(ValueError, "deadline_hours"):
                Job("work", "evals", 2, 1, 1, value)

    def test_large_finite_denominator_preserves_a_representable_score(self):
        large = Job("large", "evals", 2.0**1000, 2.0**600, 2.0**600)
        small = Job("small", "evals", 2.0**300, 2.0**300, 2.0**300)
        self.assertEqual(value_per_dollar(large), 2.0**-200)
        self.assertEqual(value_per_dollar(small), 2.0**-300)
        self.assertEqual(value_first([small, large]), [large, small])
        self.assertEqual(value_first([large, small]), [large, small])

    def test_score_accepts_the_smallest_positive_float_and_true_zero(self):
        smallest = math.ulp(0.0)
        self.assertEqual(value_per_dollar(Job("work", "evals", smallest, 1, 1)), smallest)
        self.assertEqual(value_per_dollar(Job("none", "evals", 0, 2.0**600, 2.0**600)), 0.0)

    def test_value_first_distinguishes_ratios_that_have_the_same_float_score(self):
        base = 2**53
        lower = Job("a-lower", "evals", base, 1, 1)
        middle = Job("expensive", "evals", 3 * base + 1, 3, 1)
        higher = Job("z-higher", "evals", base + 1, 1, 1)
        expected = [higher, middle, lower]
        self.assertEqual({value_per_dollar(job) for job in expected}, {float(base)})
        # With unit risk, compare value/cost by integer cross multiplication.
        for left, right in zip(expected, expected[1:]):
            self.assertGreater(left.expected_value * right.expected_cost_usd,
                               right.expected_value * left.expected_cost_usd)
        for order in permutations(expected):
            with self.subTest(order=[job.job_id for job in order]):
                self.assertEqual(value_first(list(order)), expected)

    def test_value_first_distinguishes_two_positive_subnormal_ratios(self):
        smallest = math.ulp(0.0)
        lower = Job("a-lower", "evals", smallest, 1, 1)
        higher = Job("z-higher", "evals", smallest, 1, 0.75)
        self.assertEqual(value_per_dollar(lower), smallest)
        self.assertEqual(value_per_dollar(higher), smallest)
        self.assertEqual(value_first([lower, higher]), [higher, lower])

    def test_unrepresentable_scores_fail_without_affecting_other_policies(self):
        cases = [
            Job("overflow", "evals", sys.float_info.max, 0, 0),
            Job("underflow", "evals", math.ulp(0.0), 2, 1),
        ]
        for job in cases:
            with self.subTest(job=job.job_id):
                for policy in (value_per_dollar, lambda entry: value_first([entry])):
                    with self.assertRaisesRegex(ValueError, "score"):
                        policy(job)
                self.assertEqual(cheapest_first([job]), [job])
                self.assertEqual(fifo([job]), [job])
