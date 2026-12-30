"""Select an exact bounded portfolio under observed and reserved commitments."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


PROBLEM_SCHEMA = "compute-planner.reservation-problem/v1"
RESULT_SCHEMA = "compute-planner.reservation-selection/v1"
CAPPED_PROBLEM_SCHEMA = "compute-planner.reservation-problem/v2"
CAPPED_RESULT_SCHEMA = "compute-planner.reservation-selection/v2"
MAX_CANDIDATES = 24
MAX_FRONTIER_STATES = 4096
MAX_PROBLEM_BYTES = 256 * 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_SHA = re.compile(r"[0-9a-f]{64}")


def _object(value, fields, label):
    if type(value) is not dict or value.keys() != fields:
        raise ValueError(f"invalid {label} fields")


def _identifier(value, label, pattern=_ID):
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError(f"invalid {label}")


def _quantity(value, label, bits=63):
    if type(value) is not int or not 0 <= value < 2**bits:
        raise ValueError(f"{label} must be a bounded nonnegative integer")


def _validate(problem):
    fields = {"schema", "measurement", "budget", "candidates"}
    capped = type(problem) is dict and problem.get("schema") == CAPPED_PROBLEM_SCHEMA
    _object(problem, fields | {"max_selected_jobs"} if capped else fields, "reservation problem")
    if capped:
        cap = problem["max_selected_jobs"]
        if type(cap) is not int or not 0 <= cap <= MAX_CANDIDATES:
            raise ValueError(f"max_selected_jobs must be an integer from 0 through {MAX_CANDIDATES}")
    elif problem["schema"] != PROBLEM_SCHEMA:
        raise ValueError("unexpected reservation problem schema")
    measurement = problem["measurement"]
    _object(measurement, {"unit", "boundary"}, "measurement")
    _identifier(measurement["unit"], "measurement unit")
    _identifier(measurement["boundary"], "measurement boundary")
    budget = problem["budget"]
    _object(budget, {"limit", "observed_usage", "outstanding_reservations", "accounted_job_ids", "usage_sha256"}, "budget")
    _quantity(budget["limit"], "budget limit")
    # Existing accounting can include sums beyond a per-attempt integer limit.
    _quantity(budget["observed_usage"], "observed usage", bits=128)
    _quantity(budget["outstanding_reservations"], "outstanding reservations", bits=128)
    _identifier(budget["usage_sha256"], "usage evidence SHA-256", _SHA)
    active = budget["accounted_job_ids"]
    if type(active) is not list or len(active) > 512:
        raise ValueError("expected at most 512 accounted job IDs")
    for job in active:
        _identifier(job, "accounted job ID")
    if len(set(active)) != len(active):
        raise ValueError("accounted job IDs must be unique")
    candidates = problem["candidates"]
    if type(candidates) is not list or len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"expected a list of at most {MAX_CANDIDATES} candidates")
    ids, pins = set(active), set()
    for job in candidates:
        _object(job, {"job_id", "request_sha256", "reservation", "value"}, "candidate")
        _identifier(job["job_id"], "candidate job ID")
        _identifier(job["request_sha256"], "candidate request SHA-256", _SHA)
        _quantity(job["reservation"], "candidate reservation")
        _quantity(job["value"], "candidate value")
        if job["job_id"] in ids or job["request_sha256"] in pins:
            raise ValueError("candidate IDs and request digests must be unique and job IDs must be unaccounted")
        ids.add(job["job_id"])
        pins.add(job["request_sha256"])


def _extend(current, previous, job, available):
    # A state contains value and ordered IDs at one exact reservation sum.
    expanded = current.copy()
    for used, (value, ids) in previous.items():
        cost = used + job["reservation"]
        if cost > available:
            continue
        proposal = (value + job["value"], (*ids, job["job_id"]))
        incumbent = expanded.get(cost)
        if incumbent is None or (-proposal[0], len(proposal[1]), proposal[1]) < (
                -incumbent[0], len(incumbent[1]), incumbent[1]):
            expanded[cost] = proposal
    frontier, best = {}, -1
    for cost, state in sorted(expanded.items()):
        if state[0] > best:
            frontier[cost] = state
            best = state[0]
    return frontier


def _frontier(candidates, available):
    frontier = {0: (0, ())}
    for job in candidates:
        frontier = _extend(frontier, frontier, job, available)
        if len(frontier) > MAX_FRONTIER_STATES:
            raise ValueError("reservation frontier exceeds its exact search bound")
    return frontier


def _prune_across_counts(by_count):
    states = sorted((cost, count) for count, frontier in enumerate(by_count) for cost in frontier)
    best_at_most = [-1] * len(by_count)
    for cost, count in states:
        value, _ = by_count[count][cost]
        # Earlier states cost less or use fewer slots at this cost.
        if best_at_most[count] >= value:
            del by_count[count][cost]
            continue
        for limit in range(count, len(best_at_most)):
            if best_at_most[limit] >= value:
                break
            best_at_most[limit] = value


def _capped_selection(candidates, available, cap):
    by_count = [{} for _ in range(cap + 1)]
    by_count[0] = {0: (0, ())}
    for seen, job in enumerate(candidates, start=1):
        # Read the previous count before it has incorporated this job.
        for count in range(min(seen, cap), 0, -1):
            by_count[count] = _extend(by_count[count], by_count[count - 1], job, available)
        _prune_across_counts(by_count)
        if sum(len(frontier) for frontier in by_count) > MAX_FRONTIER_STATES:
            raise ValueError("reservation frontier exceeds its exact search bound")
    negative_value, reserved, _, keys = min(
        (-value, cost, count, ids)
        for count, frontier in enumerate(by_count)
        for cost, (value, ids) in frontier.items()
    )
    return -negative_value, keys, reserved


def select_portfolio(problem):
    """Maximize integer value under one meter, without publishing reservations."""
    _validate(problem)
    budget = problem["budget"]
    available = budget["limit"] - budget["observed_usage"] - budget["outstanding_reservations"]
    candidates = sorted(problem["candidates"], key=lambda row: row["job_id"])
    cap = problem.get("max_selected_jobs")
    valuable = [row for row in candidates if row["value"] > 0]
    full_reservation = sum(row["reservation"] for row in valuable)
    if available < 0 or cap == 0:
        value, keys, reserved = 0, (), 0
    elif full_reservation <= available and (cap is None or len(valuable) <= cap):
        # Every positive-value job is needed to reach the sum of all values.
        value = sum(row["value"] for row in valuable)
        keys = tuple(row["job_id"] for row in valuable)
        reserved = full_reservation
    elif cap is not None and cap < len(candidates):
        value, keys, reserved = _capped_selection(candidates, available, cap)
    else:
        frontier = _frontier(candidates, available)
        reserved = max(frontier)
        value, keys = frontier[reserved]
    admitted = set(keys)
    result = {"schema": RESULT_SCHEMA, "measurement": dict(problem["measurement"]),
              "budget": {**budget, "accounted_job_ids": list(budget["accounted_job_ids"])},
              "available_before_selection": available, "selected_value": value, "selected_reservation": reserved,
              "remaining_after_selection": available - reserved,
              "selected": [dict(row) for row in candidates if row["job_id"] in admitted],
              "unselected": [row["job_id"] for row in candidates if row["job_id"] not in admitted]}
    if cap is not None:
        result.update(schema=CAPPED_RESULT_SCHEMA, max_selected_jobs=cap)
    return result


def _unique(pairs):
    items = {}
    for key, value in pairs:
        if key in items:
            raise ValueError("reservation problem JSON keys must be unique")
        items[key] = value
    return items


def read_portfolio_problem(raw, *, expected_sha256):
    """Bind exact input bytes before selecting a portfolio."""
    if (type(raw) is not bytes or len(raw) > MAX_PROBLEM_BYTES or type(expected_sha256) is not str
            or _SHA.fullmatch(expected_sha256) is None or sha256(raw).hexdigest() != expected_sha256):
        raise ValueError("reservation problem differs from the pinned SHA-256 or byte bound")
    try:
        decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError as error:
        raise ValueError("reservation problem JSON is too deeply nested") from error
    return {**select_portfolio(decoded), "problem_sha256": expected_sha256}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problem", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args(argv)
    try:
        with args.problem.open("rb") as handle:
            result = read_portfolio_problem(handle.read(MAX_PROBLEM_BYTES + 1), expected_sha256=args.sha256)
        print(json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False))
    except (OSError, ValueError, RecursionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
