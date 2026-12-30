"""T1: ordering decisions over explicit caller values; no provider operations."""
import unittest

from compute_planner import Job, cheapest_first, fifo, value_first, value_per_dollar


class PolicyInvariantTests(unittest.TestCase):
    def test_empty_portfolios_are_valid(self):
        for policy in (fifo, cheapest_first, value_first):
            with self.subTest(policy=policy.__name__):
                self.assertEqual(policy([]), [])

    def test_cheapest_first_ties_use_value_then_identity(self):
        jobs = [Job("z", "evals", 2, 1, 1), Job("b", "evals", 4, 1, 1),
                Job("a", "evals", 4, 1, 1), Job("costly", "evals", 100, 2, 1)]
        self.assertEqual([job.job_id for job in cheapest_first(jobs)], ["a", "b", "z", "costly"])

    def test_value_first_ties_use_cost_then_identity(self):
        jobs = [Job("costly", "evals", 4, 2, 1), Job("b", "evals", 2, 1, 1),
                Job("a", "evals", 2, 1, 1)]
        self.assertEqual([job.job_id for job in value_first(jobs)], ["a", "b", "costly"])

    def test_risk_changes_order_at_fixed_value_and_cost(self):
        risky = Job("risky", "evals", 2, 1, 1)
        safer = Job("safer", "evals", 2, 1, 0.5)
        self.assertEqual(value_first([risky, safer]), [safer, risky])

    def test_zero_cost_and_risk_have_a_finite_floor(self):
        job = Job("free", "evals", 1, 0, 0)
        self.assertAlmostEqual(value_per_dollar(job), 10000)

    def test_all_policies_preserve_input_order_and_duplicates(self):
        a = Job("a", "evals", 1, 2, 1)
        b = Job("b", "evals", 2, 1, 1)
        for policy in (fifo, cheapest_first, value_first):
            with self.subTest(policy=policy.__name__):
                jobs = [a, b, a]
                ordered = policy(jobs)
                self.assertEqual(jobs, [a, b, a])
                self.assertIsNot(ordered, jobs)
                self.assertCountEqual(ordered, jobs)

    def test_deadlines_do_not_implicitly_change_value_order(self):
        urgent = Job("urgent", "evals", 1, 1, 1, deadline_hours=0.1)
        valuable = Job("valuable", "evals", 10, 1, 1, deadline_hours=100)
        self.assertEqual(value_first([urgent, valuable]), [valuable, urgent])


if __name__ == "__main__":
    unittest.main()
