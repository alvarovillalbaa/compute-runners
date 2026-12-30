"""T1 exact accounting under explicit measurement, scope and evidence identities."""

from copy import deepcopy
import unittest

from compute_economics.reconciliation import PLAN_SCHEMA, reconcile_usage


MEASURE = {"unit": "ns", "boundary": "local-attempt/v1"}


def attempt(name, pin, estimate, reservation):
    return {"attempt_id": name, "request_sha256": pin * 64, "estimate": estimate, "reservation": reservation}


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"schema": PLAN_SCHEMA, "budget": 100, "measurement": MEASURE.copy(),
                     "attempts": [attempt("done", "a", 20, 30), attempt("timeout", "b", 25, 30),
                                  attempt("pending", "c", 40, 40)]}

    def observation(self, index, status, usage, **overrides):
        row = self.plan["attempts"][index]
        return {"attempt_id": row["attempt_id"], "request_sha256": row["request_sha256"], "measurement": MEASURE.copy(),
                "outcome": status, "usage": usage, "evidence_sha256": "d" * 64, **overrides}

    def test_worked_budget_keeps_timeout_usage_and_pending_reservation(self):
        passed, timed_out = self.observation(0, "completed", 45), self.observation(1, "timed_out", 35)
        report = reconcile_usage(self.plan, [timed_out, passed])
        self.assertEqual(report["estimated_usage"], 85)
        self.assertEqual(report["observed_usage_floor"], 80)
        self.assertEqual(report["outstanding_reservations"], 40)
        self.assertEqual(report["accounted_usage"], 120)
        self.assertEqual(report["remaining_after_reservations"], -20)
        self.assertEqual(report["unmeasured_attempts"], 1)
        self.assertEqual(report["completion_residual_samples"], 1)
        self.assertEqual([row["completion_residual"] for row in report["attempts"]], [25, None, None])
        self.assertEqual(report, reconcile_usage(self.plan, [passed, timed_out]))

    def test_explicit_zero_releases_reservation_while_missing_meter_holds_it(self):
        absent = self.observation(1, "failed", None)
        zero = self.observation(0, "completed", 0)
        report = reconcile_usage(self.plan, [absent, zero])
        a, b, c = report["attempts"]
        self.assertEqual((a["observed_usage"], a["outstanding_reservation"], a["completion_residual"]), (0, 0, -20))
        self.assertEqual((b["outcome"], b["observed_usage"], b["outstanding_reservation"]), ("failed", None, 30))
        self.assertEqual((c["outcome"], c["evidence_sha256"]), ("unobserved", None))
        self.assertEqual(report["remaining_after_reservations"], 30)

    def test_estimates_and_reservations_do_not_truncate_large_integer_aggregates(self):
        maximum = 2**63 - 1
        for row in self.plan["attempts"]:
            row["reservation"] = row["estimate"] = maximum
        output = reconcile_usage(self.plan, [])
        self.assertEqual(output["estimated_usage"], 3 * maximum)
        self.assertEqual(output["accounted_usage"], 3 * maximum)

    def test_all_bindings_are_required_before_accounting(self):
        mismatches = (
            ({"attempt_id": "other"}, "does not match"),
            ({"request_sha256": "b" * 64}, "does not match"),
            ({"evidence_sha256": "x" * 64}, "evidence digest"),
            ({"measurement": {**MEASURE, "unit": "gpu-hours"}}, "unit or boundary"),
            ({"measurement": {**MEASURE, "boundary": "cpu-time/v1"}}, "unit or boundary"),
            ({"outcome": "running"}, "outcome"),
        )
        for changes, message in mismatches:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                reconcile_usage(self.plan, [self.observation(0, "completed", 1, **changes)])

    def test_duplicate_plans_and_observations_cannot_count_usage_twice(self):
        row = self.observation(0, "completed", 12)
        with self.assertRaisesRegex(ValueError, "unique per attempt"):
            reconcile_usage(self.plan, [row, row])
        self.plan["attempts"].append(self.plan["attempts"][0])
        with self.assertRaisesRegex(ValueError, "IDs must be unique"):
            reconcile_usage(self.plan, [])

    def test_invalid_measurement_arithmetic_domains(self):
        for value in (True, -1, 1.0, float("inf"), "0", 2**63):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "observed usage"):
                    reconcile_usage(self.plan, [self.observation(0, "completed", value)])
                with self.assertRaisesRegex(ValueError, "budget"):
                    reconcile_usage({**self.plan, "budget": value}, [])
        self.assertEqual(reconcile_usage({**self.plan, "attempts": []}, [])["accounted_usage"], 0)

    def test_call_does_not_mutate_inputs_or_return_them_by_reference(self):
        observations = [self.observation(0, "cancelled", 2)]
        before = deepcopy((self.plan, observations))
        output = reconcile_usage(self.plan, observations)
        output["attempts"][0]["estimate"] = 999
        output["measurement"]["unit"] = "seconds"
        self.assertEqual((self.plan, observations), before)
        self.assertIsNone(output["attempts"][0]["completion_residual"])
