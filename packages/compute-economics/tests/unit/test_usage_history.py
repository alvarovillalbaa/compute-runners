"""Cumulative meter observations, partial holds, and terminal reconciliation."""

from copy import deepcopy
import unittest

from compute_economics.reconciliation import HISTORY_PLAN_SCHEMA, reconcile_usage_history


class UsageHistoryTests(unittest.TestCase):
    def setUp(self):
        self.measurement = {"unit": "ns", "boundary": "runner/elapsed-v1"}
        self.plan = {"schema": HISTORY_PLAN_SCHEMA, "measurement": self.measurement.copy(), "budget": 100,
                     "attempts": [{"attempt_id": "first", "request_sha256": "a" * 64, "estimate": 20, "reservation": 60},
                                  {"attempt_id": "second", "request_sha256": "b" * 64, "estimate": 10, "reservation": 30}]}

    def event(self, outcome, coverage, usage, prior=None, *, index=0, **override):
        attempt = self.plan["attempts"][index]
        sequence = 1 if prior is None else prior["sequence"] + 1
        return {"attempt_id": attempt["attempt_id"], "request_sha256": attempt["request_sha256"],
                "measurement": self.measurement.copy(), "outcome": outcome, "coverage": coverage, "usage": usage,
                "sequence": sequence, "previous_evidence_sha256": prior["evidence_sha256"] if prior else None,
                "evidence_sha256": f"{sequence:064x}", **override}

    def test_lower_bounds_preserve_commitment_and_final_cancel_releases_remainder(self):
        partial = self.event("running", "lower_bound", 12)
        cancelled = self.event("cancelled", "final", 25, partial)
        start = reconcile_usage_history(self.plan, [])
        during = reconcile_usage_history(self.plan, [partial])
        final = reconcile_usage_history(self.plan, [partial, cancelled])
        self.assertEqual(start["remaining_after_reservations"], 10)
        self.assertEqual((during["observed_usage_floor"], during["outstanding_reservations"], during["accounted_usage"]),
                         (12, 78, 90))
        self.assertEqual((final["observed_usage_floor"], final["outstanding_reservations"], final["accounted_usage"]),
                         (25, 30, 55))
        self.assertEqual((during["unsettled_attempts"], final["unsettled_attempts"]), (2, 1))
        self.assertEqual(final["unmeasured_attempts"], 1)
        self.assertIsNone(final["attempts"][0]["completion_residual"])

    def test_overrun_lower_bound_and_terminal_without_final_meter(self):
        partial = self.event("running", "lower_bound", 71)
        timeout = self.event("timed_out", "lower_bound", 75, partial)
        missing = self.event("completed", "unavailable", None, index=1)
        final = self.event("completed", "final", 0, missing, index=1)
        before = reconcile_usage_history(self.plan, [partial, missing, timeout])
        self.assertEqual((before["observed_usage_floor"], before["outstanding_reservations"]), (75, 30))
        self.assertEqual(before["remaining_after_reservations"], -5)
        report = reconcile_usage_history(self.plan, [missing, partial, final, timeout])
        self.assertEqual(report["remaining_after_reservations"], 25)
        self.assertEqual(report["completion_residual_samples"], 1)
        self.assertEqual(report["attempts"][1]["completion_residual"], -10)

    def test_holds_on_absent_meter_and_counts_only_latest_cumulative_value(self):
        missed = self.event("unknown", "unavailable", None)
        partial = self.event("unknown", "lower_bound", 7, missed)
        completed = self.event("completed", "final", 24, partial)
        history = [missed, partial, completed]
        original = deepcopy((self.plan, history))
        result = reconcile_usage_history(self.plan, history)
        self.assertEqual(result["observed_usage_floor"], 24)
        self.assertEqual(result["attempts"][0]["completion_residual"], 4)
        self.assertEqual(result, reconcile_usage_history(self.plan, history))
        self.assertEqual((self.plan, history), original)

    def test_later_evidence_cannot_rewind_or_discard_usage(self):
        partial = self.event("running", "lower_bound", 12)
        final = self.event("completed", "final", 21, partial)
        for history, error in (
                ([final, partial], "contiguous"), ([partial, partial], "contiguous"),
                ([partial, {**final, "previous_evidence_sha256": "0" * 64}], "linked"),
                ([partial, {**final, "evidence_sha256": partial["evidence_sha256"]}], "distinct"),
                ([partial, {**final, "usage": 11}], "decrease"),
                ([partial, self.event("unknown", "unavailable", None, partial)], "unavailable"),
                ([partial, final, self.event("completed", "final", 22, final)], "closes"),
                ([self.event("unknown", "final", 12)], "requires a terminal"),
                ([self.event("running", "lower_bound", True)], "nonnegative"),
                ([self.event("running", "unavailable", 0)], "coverage"),
                ([{**partial, "sequence": True}], "contiguous")):
            with self.subTest(history=history), self.assertRaisesRegex(ValueError, error):
                reconcile_usage_history(self.plan, history)

    def test_terminal_evidence_cannot_change_outcome_or_meter(self):
        partial = self.event("failed", "lower_bound", 10)
        for changed, message in (
                (self.event("completed", "final", 10, partial), "terminal outcome"),
                (self.event("failed", "final", 12, partial, request_sha256="0" * 64), "planned attempt"),
                (self.event("failed", "final", 12, partial, measurement={**self.measurement, "unit": "seconds"}), "boundary")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                reconcile_usage_history(self.plan, [partial, changed])
