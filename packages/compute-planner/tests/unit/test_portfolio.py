"""T1 exact, bounded knapsack selection and T2 standalone pinned JSON readback."""

from copy import deepcopy
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from compute_planner.portfolio import PROBLEM_SCHEMA, read_portfolio_problem, select_portfolio


def capped(value, maximum):
    return {**value, "schema": "compute-planner.reservation-problem/v2", "max_selected_jobs": maximum}


def candidate(name, reserve, value):
    return {"job_id": name, "request_sha256": sha256(name.encode()).hexdigest(),
            "reservation": reserve, "value": value}


def problem(jobs, *, budget=100, observed=0, outstanding=0):
    return {"schema": PROBLEM_SCHEMA, "measurement": {"unit": "ns", "boundary": "elapsed/v1"},
            "budget": {"limit": budget, "observed_usage": observed, "outstanding_reservations": outstanding,
                       "accounted_job_ids": ["in-flight"], "usage_sha256": "1" * 64}, "candidates": jobs}


def selected_ids(result):
    return tuple(row["job_id"] for row in result["selected"])


class PortfolioTests(unittest.TestCase):
    def test_density_greedy_counterexample_with_prior_commitments(self):
        jobs = [candidate("large", 30, 120), candidate("small", 10, 60), candidate("medium", 20, 100)]
        value = problem(jobs, budget=70, observed=5, outstanding=15)
        result = select_portfolio(value)
        self.assertEqual(result["available_before_selection"], 50)
        self.assertEqual(selected_ids(result), ("large", "medium"))
        self.assertEqual((result["selected_reservation"], result["selected_value"], result["remaining_after_selection"]),
                         (50, 220, 0))
        self.assertEqual(result["selected"], [jobs[0], jobs[2]])
        result["selected"][0]["value"] = 0
        result["budget"]["accounted_job_ids"].clear()
        self.assertEqual(jobs[0]["value"], 120)
        self.assertEqual(value["budget"]["accounted_job_ids"], ["in-flight"])

    def test_exhaustive_oracle_including_stable_ties_and_zeroes(self):
        rng = Random(924)
        for _ in range(100):
            jobs = [candidate(chr(97 + i), rng.randrange(20), rng.randrange(25)) for i in range(8)]
            limit = rng.randrange(60)
            out = select_portfolio(problem(jobs, budget=limit))
            expected = []
            for n in range(9):
                for group in combinations(jobs, n):
                    reserve = sum(row["reservation"] for row in group)
                    if reserve <= limit:
                        expected.append((-sum(row["value"] for row in group), reserve, n,
                                         tuple(row["job_id"] for row in group)))
            best = min(expected)
            self.assertEqual((-out["selected_value"], out["selected_reservation"], len(out["selected"]), selected_ids(out)), best)
            self.assertEqual(out, select_portfolio(problem(jobs[::-1], budget=limit)))

    def test_ties_choose_reservation_then_count_then_ids(self):
        jobs = [candidate("c", 4, 5), candidate("d", 5, 5), candidate("b", 7, 10),
                candidate("a", 7, 10), candidate("two", 3, 5)]
        self.assertEqual(selected_ids(select_portfolio(problem(jobs, budget=7))), ("a",))
        jobs.append(candidate("minimum", 6, 10))
        self.assertEqual(selected_ids(select_portfolio(problem(jobs, budget=7))), ("minimum",))

    def test_zero_available_and_deficit_are_distinct(self):
        free = candidate("free", 0, 8)
        self.assertEqual(selected_ids(select_portfolio(problem([free], budget=4, observed=4))), ("free",))
        deficit = select_portfolio(problem([free], budget=4, observed=2**65, outstanding=5))
        self.assertEqual(selected_ids(deficit), ())
        self.assertEqual(deficit["remaining_after_selection"], 4 - 2**65 - 5)

    def test_capped_search_keeps_the_option_to_use_a_slot_on_a_later_job(self):
        jobs = [candidate("early-free", 0, 9), candidate("late", 1, 100)]
        value = problem(jobs, budget=1)
        self.assertEqual(selected_ids(select_portfolio(value)), ("early-free", "late"))
        single = select_portfolio(capped(value, 1))
        self.assertEqual(single["schema"], "compute-planner.reservation-selection/v2")
        self.assertEqual(single["max_selected_jobs"], 1)
        self.assertEqual(selected_ids(single), ("late",))
        self.assertEqual(single["selected_value"], 100)
        self.assertEqual(selected_ids(select_portfolio(capped(value, 0))), ())

    def test_count_constrained_frontier_matches_an_independent_subset_oracle(self):
        rng = Random(1201)
        for _ in range(80):
            jobs = [candidate(chr(97 + i), rng.randrange(8), rng.randrange(12)) for i in range(8)]
            budget, count = rng.randrange(18), rng.randrange(9)
            proposal = capped(problem(jobs, budget=budget), count)
            options = []
            for size in range(count + 1):
                for subset in combinations(jobs, size):
                    reserve = sum(row["reservation"] for row in subset)
                    if reserve <= budget:
                        options.append((-sum(row["value"] for row in subset), reserve, size,
                                        tuple(row["job_id"] for row in subset)))
            result = select_portfolio(proposal)
            ids = selected_ids(result)
            self.assertEqual((-result["selected_value"], result["selected_reservation"], len(ids), ids), min(options))
            self.assertEqual(result, select_portfolio({**proposal, "candidates": jobs[::-1]}))

    def test_capped_search_discards_equivalent_states_that_spend_more_slots(self):
        jobs = [candidate("a", 1, 3), candidate("b", 1, 3), candidate("c", 2, 6), candidate("d", 2, 1)]
        # At cost 2 the two-job subset {a, b} ties {c} on value and loses on count.
        with patch("compute_planner.portfolio.MAX_FRONTIER_STATES", 3):
            result = select_portfolio(capped(problem(jobs, budget=2), 2))
        self.assertEqual((selected_ids(result), result["selected_value"], result["selected_reservation"]),
                         (("c",), 6, 2))

    def test_capped_search_fits_the_default_bound_with_many_dominated_states(self):
        useful = [candidate(f"work-{index:02d}", 1 << index, 1 << index) for index in range(11)]
        padding = [candidate(f"pad-{index:02d}", 0, 0) for index in range(13)]
        result = select_portfolio(capped(problem(padding + useful, budget=2047), 10))
        self.assertEqual(selected_ids(result), tuple(job["job_id"] for job in useful[1:]))
        self.assertEqual((result["selected_value"], result["selected_reservation"], result["remaining_after_selection"]),
                         (2046, 2046, 1))

    def test_capped_search_matches_all_binary_cost_and_value_panels(self):
        choices = tuple(product(range(2), repeat=2))
        for inputs in product(choices, repeat=4):
            jobs = [candidate(name, reserve, value) for name, (reserve, value) in zip("abcd", inputs, strict=True)]
            subsets = [(-sum(job["value"] for job in subset), sum(job["reservation"] for job in subset), size,
                        tuple(job["job_id"] for job in subset))
                       for size in range(4) for subset in combinations(jobs, size)]
            for budget, cap in product(range(5), range(1, 4)):
                result = select_portfolio(capped(problem(jobs, budget=budget), cap))
                expected = min(row for row in subsets if row[1] <= budget and row[2] <= cap)
                self.assertEqual((-result["selected_value"], result["selected_reservation"], len(result["selected"]),
                                  selected_ids(result)), expected, (inputs, budget, cap))

    def test_count_constraint_keeps_validation_and_pinned_readback(self):
        job = candidate("free", 0, 8)
        value = problem([job], budget=4, observed=4)
        for invalid in (-1, 25, True, 1.0):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "max_selected_jobs"):
                select_portfolio(capped(value, invalid))
        with self.assertRaisesRegex(ValueError, "problem fields"):
            select_portfolio({**value, "max_selected_jobs": 1})
        raw = json.dumps(capped(value, 1)).encode()
        selection = read_portfolio_problem(raw, expected_sha256=sha256(raw).hexdigest())
        self.assertEqual(selected_ids(selection), ("free",))
        deficit = select_portfolio(capped(problem([job], budget=4, observed=5), 1))
        self.assertEqual((selected_ids(deficit), deficit["remaining_after_selection"]), ((), -1))

    def test_validation_refuses_duplicate_or_already_accounted_requests_and_values(self):
        good = problem([candidate("one", 4, 5), candidate("two", 3, 6)])
        for changes, message in (
                (("job_id", "in-flight"), "unaccounted"), (("job_id", "one"), "unique"),
                (("request_sha256", good["candidates"][0]["request_sha256"]), "digests must be unique"),
                (("request_sha256", "X" * 64), "request SHA-256"), (("reservation", 1.0), "bounded"),
                (("value", True), "bounded"), (("value", -1), "bounded"), (("value", 2**63), "bounded")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                modified = deepcopy(good)
                modified["candidates"][1][changes[0]] = changes[1]
                select_portfolio(modified)
        for field, value in (("limit", True), ("observed_usage", -1), ("outstanding_reservations", 2**128),
                             ("accounted_job_ids", ["duplicate", "duplicate"]), ("usage_sha256", "broken")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                select_portfolio({**good, "budget": {**good["budget"], field: value}})

    def test_exact_state_bound_fails_instead_of_approximating(self):
        jobs = [candidate(f"j{i:02d}", 2**i, 2**i) for i in range(13)]
        self.assertEqual(select_portfolio(problem(jobs[:-1], budget=4095))["selected_value"], 4095)
        with self.assertRaisesRegex(ValueError, "frontier exceeds"):
            select_portfolio(problem(jobs, budget=8190))
        with self.assertRaisesRegex(ValueError, "frontier exceeds"):
            select_portfolio(capped(problem(jobs, budget=8191), 12))
        with self.assertRaisesRegex(ValueError, "at most 24"):
            select_portfolio(problem(jobs * 2))

    def test_all_positive_value_jobs_fit_without_a_search_frontier(self):
        paid = [candidate(f"j{i:02d}", 1 << i, 1 << i) for i in range(21)]
        expected = paid + [candidate("zero-cost", 0, 3)]
        excluded = [candidate("padding-free", 0, 0), candidate("padding-paid", 9, 0)]
        reservation = (1 << len(paid)) - 1
        available = problem((expected + excluded)[::-1], budget=reservation + 8, observed=3, outstanding=5)
        for proposal in (available, capped(available, len(expected))):
            with self.subTest(schema=proposal["schema"]):
                raw = json.dumps(proposal).encode()
                result = read_portfolio_problem(raw, expected_sha256=sha256(raw).hexdigest())
                self.assertEqual(result["selected"], expected)
                self.assertEqual(result["unselected"], [job["job_id"] for job in excluded])
                self.assertEqual(result["selected_reservation"], reservation)
                self.assertEqual(result["selected_value"], reservation + 3)
                self.assertEqual(result["remaining_after_selection"], 0)

    def test_pinned_cli_and_duplicate_key_rejection(self):
        data = json.dumps(problem([candidate("a", 3, 6)])).encode()
        pin = sha256(data).hexdigest()
        with TemporaryDirectory() as scope:
            path = Path(scope) / "problem.json"
            path.write_bytes(data)
            command = [sys.executable, "-B", "-m", "compute_planner.portfolio", str(path), "--sha256"]
            passed = subprocess.run([*command, pin], capture_output=True, timeout=15)
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertEqual(json.loads(passed.stdout), read_portfolio_problem(data, expected_sha256=pin))
            failed = subprocess.run([*command, "0" * 64], capture_output=True, timeout=15)
            self.assertEqual((failed.returncode, failed.stdout), (1, b""))
            self.assertIn(b"pinned SHA-256", failed.stderr)
        duplicate = data.replace(b'"limit": 100', b'"limit": 99, "limit": 100')
        with self.assertRaisesRegex(ValueError, "JSON keys must be unique"):
            read_portfolio_problem(duplicate, expected_sha256=sha256(duplicate).hexdigest())
