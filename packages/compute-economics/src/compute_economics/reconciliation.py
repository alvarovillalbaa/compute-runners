"""Reconcile caller-verified usage and reservations in one declared meter."""

import re


PLAN_SCHEMA = "compute-economics.attempt-budget/v1"
REPORT_SCHEMA = "compute-economics.attempt-reconciliation/v1"
HISTORY_PLAN_SCHEMA = "compute-economics.attempt-budget/v2"
HISTORY_REPORT_SCHEMA = "compute-economics.attempt-reconciliation/v2"
_OUTCOMES = ("completed", "failed", "cancelled", "timed_out", "unknown")
_CLOSED_OUTCOMES = ("completed", "failed", "cancelled", "timed_out")
_MAX_ATTEMPTS = 512


def _fields(record, fields, label):
    if type(record) is not dict or record.keys() != fields:
        raise ValueError(f"invalid {label} fields")


def _identifier(value, label):
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value) is None:
        raise ValueError(f"invalid {label}")


def _sha(value, label):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256")


def _quantity(value, label):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError(f"{label} must be a nonnegative signed 64-bit integer")


def _meter(value):
    _fields(value, {"unit", "boundary"}, "measurement")
    _identifier(value["unit"], "measurement unit")
    _identifier(value["boundary"], "measurement boundary")


def _rows(values, label):
    if type(values) not in (tuple, list) or len(values) > _MAX_ATTEMPTS:
        raise ValueError(f"{label} must be a list or tuple of at most {_MAX_ATTEMPTS} rows")
    return values


def _attempts(plan, schema):
    _fields(plan, {"schema", "measurement", "budget", "attempts"}, "budget plan")
    if plan["schema"] != schema:
        raise ValueError("unsupported attempt budget schema")
    _meter(plan["measurement"])
    _quantity(plan["budget"], "budget")
    attempts = {}
    for row in _rows(plan["attempts"], "planned attempts"):
        _fields(row, {"attempt_id", "request_sha256", "estimate", "reservation"}, "planned attempt")
        key = row["attempt_id"]
        _identifier(key, "attempt ID")
        _sha(row["request_sha256"], "request digest")
        _quantity(row["estimate"], "estimate")
        _quantity(row["reservation"], "reservation")
        if key in attempts:
            raise ValueError("planned attempt IDs must be unique")
        attempts[key] = row
    return attempts


def _binding(row, attempts, measurement):
    key = row["attempt_id"]
    _identifier(key, "observed attempt ID")
    if key not in attempts or row["request_sha256"] != attempts[key]["request_sha256"]:
        raise ValueError("observation does not match the planned attempt and request")
    _meter(row["measurement"])
    if row["measurement"] != measurement:
        raise ValueError("observation measurement unit or boundary differs from the plan")
    _sha(row["evidence_sha256"], "evidence digest")
    return key


def reconcile_usage(plan, observations):
    """Return an exact usage report from immutable estimates and explicit observations.

    Observations are caller assertions tied to separately verified source bytes.
    This calculation does not read receipts, authorize work or charge a budget.
    """
    attempts = _attempts(plan, PLAN_SCHEMA)

    observed = {}
    for row in _rows(observations, "observations"):
        _fields(row, {"attempt_id", "request_sha256", "measurement", "outcome", "usage", "evidence_sha256"},
                "observation")
        key = _binding(row, attempts, plan["measurement"])
        if key in observed:
            raise ValueError("observations must be unique per attempt")
        if row["outcome"] not in _OUTCOMES:
            raise ValueError("invalid observation outcome")
        if row["usage"] is not None:
            _quantity(row["usage"], "observed usage")
        observed[key] = row

    rows = []
    for key, attempt in attempts.items():
        actual = observed.get(key, {})
        usage = actual.get("usage")
        outcome = actual.get("outcome", "unobserved")
        rows.append({**attempt, "outcome": outcome, "observed_usage": usage,
                     "evidence_sha256": actual.get("evidence_sha256"),
                     "outstanding_reservation": attempt["reservation"] if usage is None else 0,
                     "completion_residual": usage - attempt["estimate"]
                     if outcome == "completed" and usage is not None else None})
    observed_usage = sum(row["observed_usage"] for row in rows if row["observed_usage"] is not None)
    outstanding = sum(row["outstanding_reservation"] for row in rows)
    accounted = observed_usage + outstanding
    return {
        "schema": REPORT_SCHEMA, "measurement": dict(plan["measurement"]), "budget": plan["budget"],
        "attempts": rows, "estimated_usage": sum(row["estimate"] for row in rows),
        "observed_usage_floor": observed_usage, "outstanding_reservations": outstanding,
        "accounted_usage": accounted, "remaining_after_reservations": plan["budget"] - accounted,
        "unmeasured_attempts": sum(row["observed_usage"] is None for row in rows),
        "completion_residual_samples": sum(row["completion_residual"] is not None for row in rows),
    }


def reconcile_usage_history(plan, observations):
    """Reconcile monotone cumulative observations with explicit measurement coverage."""
    attempts = _attempts(plan, HISTORY_PLAN_SCHEMA)
    latest, seen = {}, set()
    for row in _rows(observations, "observation history"):
        _fields(row, {"attempt_id", "request_sha256", "measurement", "outcome", "usage", "coverage",
                      "sequence", "previous_evidence_sha256", "evidence_sha256"}, "history observation")
        key = _binding(row, attempts, plan["measurement"])
        prior = latest.get(key, {})
        sequence, evidence = row["sequence"], row["evidence_sha256"]
        if (type(sequence) is not int or sequence != prior.get("sequence", 0) + 1
                or row["previous_evidence_sha256"] != prior.get("evidence_sha256")
                or (key, evidence) in seen):
            raise ValueError("attempt history must be contiguous with distinct linked evidence")
        usage, coverage, outcome = row["usage"], row["coverage"], row["outcome"]
        if (outcome not in (*_OUTCOMES, "running") or coverage not in ("unavailable", "lower_bound", "final")
                or (usage is None) != (coverage == "unavailable")):
            raise ValueError("invalid outcome, coverage or cumulative usage")
        if coverage == "final" and outcome not in _CLOSED_OUTCOMES:
            raise ValueError("final usage requires a terminal outcome")
        if usage is not None:
            _quantity(usage, "cumulative usage")
        if prior.get("coverage") == "final":
            raise ValueError("final usage closes the attempt history")
        previous_usage, previous_outcome = prior.get("usage"), prior.get("outcome")
        if previous_usage is not None and (usage is None or usage < previous_usage):
            raise ValueError("cumulative usage cannot decrease or become unavailable")
        if previous_outcome in _CLOSED_OUTCOMES and outcome != previous_outcome:
            raise ValueError("a terminal outcome cannot change")
        latest[key] = row
        seen.add((key, evidence))

    rows = []
    for key, attempt in attempts.items():
        current = latest.get(key, {})
        usage = current.get("usage")
        coverage = current.get("coverage", "unavailable")
        outcome = current.get("outcome", "unobserved")
        final = coverage == "final"
        rows.append({**attempt, "outcome": outcome, "coverage": coverage, "observed_usage": usage,
                     "evidence_sha256": current.get("evidence_sha256"), "sequence": current.get("sequence", 0),
                     "outstanding_reservation": 0 if final else max(0, attempt["reservation"] - (usage or 0)),
                     "completion_residual": usage - attempt["estimate"] if final and outcome == "completed" else None})
    observed = sum(row["observed_usage"] or 0 for row in rows)
    outstanding = sum(row["outstanding_reservation"] for row in rows)
    accounted = observed + outstanding
    return {"schema": HISTORY_REPORT_SCHEMA, "measurement": dict(plan["measurement"]), "budget": plan["budget"],
            "attempts": rows, "estimated_usage": sum(row["estimate"] for row in rows),
            "observed_usage_floor": observed, "outstanding_reservations": outstanding, "accounted_usage": accounted,
            "remaining_after_reservations": plan["budget"] - accounted,
            "unmeasured_attempts": sum(row["observed_usage"] is None for row in rows),
            "unsettled_attempts": sum(row["coverage"] != "final" for row in rows),
            "completion_residual_samples": sum(row["completion_residual"] is not None for row in rows)}
