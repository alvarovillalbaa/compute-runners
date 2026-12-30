"""Scheduler scoring primitives for cost-aware LLM research portfolios."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction


_SCORE_FLOOR = 0.01


def _require_nonnegative_number(value: float, field: str) -> None:
    message = f"{field} must be a nonnegative int or float in the finite floating-point range"
    if type(value) not in (int, float) or value < 0:
        raise ValueError(message)
    try:
        finite = math.isfinite(value)
    except OverflowError as exc:
        raise ValueError(message) from exc
    if not finite:
        raise ValueError(message)


@dataclass(frozen=True)
class Job:
    job_id: str
    job_type: str
    expected_value: float
    expected_cost_usd: float
    risk: float
    deadline_hours: float | None = None

    def __post_init__(self) -> None:
        _require_nonnegative_number(self.expected_value, "expected_value")
        _require_nonnegative_number(self.expected_cost_usd, "expected_cost_usd")
        _require_nonnegative_number(self.risk, "risk")
        if self.deadline_hours is not None:
            _require_nonnegative_number(self.deadline_hours, "deadline_hours")


def _score_ratio(job: Job) -> Fraction:
    cost = Fraction(max(job.expected_cost_usd, _SCORE_FLOOR))
    risk = Fraction(max(job.risk, _SCORE_FLOOR))
    # The denominator can exceed the float range even when the score fits.
    return Fraction(job.expected_value) / (cost * risk)


def _rounded_score(ratio: Fraction) -> float:
    message = "value-per-dollar score is outside the supported floating-point range"
    try:
        score = float(ratio)
    except OverflowError as exc:
        raise ValueError(message) from exc
    if score == 0 and ratio > 0:
        raise ValueError(message)
    return score


def value_per_dollar(job: Job) -> float:
    """Compute the floored ratio and round it once to a float."""
    return _rounded_score(_score_ratio(job))


def cheapest_first(jobs: list[Job]) -> list[Job]:
    return sorted(jobs, key=lambda job: (job.expected_cost_usd, -job.expected_value, job.job_id))


def value_first(jobs: list[Job]) -> list[Job]:
    def key(job: Job) -> tuple[Fraction, float, str]:
        ratio = _score_ratio(job)
        _rounded_score(ratio)  # Ranking shares the scoring API's supported range.
        return -ratio, job.expected_cost_usd, job.job_id

    return sorted(jobs, key=key)


def fifo(jobs: list[Job]) -> list[Job]:
    return list(jobs)
