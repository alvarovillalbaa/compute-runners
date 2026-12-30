"""Cost and compute estimates for LLM training experiments."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import math
from typing import Any


FLOPS_PER_PARAM_TOKEN = 6


@dataclass(frozen=True)
class CostEstimate:
    parameters: int
    tokens: int
    gpu_count: int
    gpu_tflops: int | float
    gpu_hourly_usd: int | float
    utilization: int | float
    overhead_multiplier: int | float

    @property
    def training_flops(self) -> int:
        return FLOPS_PER_PARAM_TOKEN * self.parameters * self.tokens

    def _aggregate_hours(self) -> Fraction:
        # Exact ratios prevent intermediate overflow/underflow for finite inputs.
        sustained_flops_per_hour = (
            Fraction(self.gpu_tflops) * 1_000_000_000_000 * 3600 * Fraction(self.utilization)
        )
        if sustained_flops_per_hour <= 0:
            raise ValueError("sustained FLOPs per hour must be positive")
        return Fraction(self.training_flops) / sustained_flops_per_hour

    @property
    def wall_clock_hours(self) -> float:
        if self.gpu_count <= 0:
            raise ValueError("GPU count must be positive")
        return float(self._aggregate_hours() / self.gpu_count)

    @property
    def aggregate_gpu_hours(self) -> float:
        return float(self._aggregate_hours())

    @property
    def raw_cost_usd(self) -> float:
        return float(self._aggregate_hours() * Fraction(self.gpu_hourly_usd))

    @property
    def realistic_cost_usd(self) -> float:
        return float(self._aggregate_hours() * Fraction(self.gpu_hourly_usd)
                     * Fraction(self.overhead_multiplier))


def estimate_from_spec(spec: dict[str, Any]) -> CostEstimate:
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    if spec.get("stage") not in (None, "pretrain", "midtrain", "sft", "dpo", "grpo", "distill"):
        raise ValueError("the estimator supports token-based language-model training only")
    if any(not isinstance(spec.get(key, {}), dict) for key in ("model", "resources", "budget", "training")):
        raise ValueError("model, resources, budget, and training must be objects")
    resources = spec.get("resources", {})
    if resources.get("device") in ("cpu", "mps") or resources.get("gpus", 1) == 0:
        raise ValueError("CPU/MPS workloads are unsupported by the GPU training estimator")
    if "gpu_hourly_usd" not in resources:
        raise ValueError("resources.gpu_hourly_usd must be explicitly supplied; use 0 only for an explicit free assumption")
    for key, value in (("parameters", spec.get("model", {}).get("parameters")),
                       ("tokens_target", spec.get("training", {}).get("tokens_target")),
                       ("gpus", resources.get("gpus", 1))):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{key} must be a positive integer")
    numeric = {}
    for key, value, allow_zero in (
        ("gpu_tflops", resources.get("gpu_tflops", 82.0), False),
        ("gpu_hourly_usd", resources["gpu_hourly_usd"], True),
        ("utilization", resources.get("utilization", 0.35), False),
        ("overhead_multiplier", spec.get("budget", {}).get("overhead_multiplier", 2.0), False),
    ):
        if type(value) not in (int, float):
            raise ValueError(f"{key} must be finite and {'non-negative' if allow_zero else 'positive'}")
        try:
            finite = math.isfinite(value)
        except OverflowError as exc:
            raise ValueError(f"{key} must be representable as a finite float") from exc
        if not finite or value < 0 or (not allow_zero and value == 0):
            raise ValueError(f"{key} must be finite and {'non-negative' if allow_zero else 'positive'}")
        # A finite-range check can round an integer. Keep the supplied coefficient for the ratio.
        numeric[key] = value
    if numeric["utilization"] > 1:
        raise ValueError("utilization must not exceed 1")
    model = spec.get("model", {})
    resources = spec.get("resources", {})
    training = spec.get("training", {})

    estimate = CostEstimate(
        parameters=int(model["parameters"]),
        tokens=int(training["tokens_target"]),
        gpu_count=int(resources.get("gpus", 1)),
        gpu_tflops=numeric["gpu_tflops"],
        gpu_hourly_usd=numeric["gpu_hourly_usd"],
        utilization=numeric["utilization"],
        overhead_multiplier=numeric["overhead_multiplier"],
    )
    for field in ("wall_clock_hours", "aggregate_gpu_hours", "raw_cost_usd", "realistic_cost_usd"):
        try:
            value = getattr(estimate, field)
        except OverflowError as exc:
            raise ValueError(f"{field} exceeds the supported floating-point range") from exc
        zero_allowed = field.endswith("cost_usd") and estimate.gpu_hourly_usd == 0
        if not math.isfinite(value) or value < 0 or (value == 0 and not zero_allowed):
            raise ValueError(f"{field} is outside the supported floating-point range")
    return estimate

def format_estimate(estimate: CostEstimate) -> str:
    def display(value: float) -> str:
        rounded = f"{value:.2f}"
        return f"{value:.3e}" if value != 0 and rounded in ("0.00", "-0.00") else rounded

    try:
        flops = f"{estimate.training_flops:.3e}"
    except OverflowError:
        flops = f"{Decimal(estimate.training_flops):.3e}"
    return "\n".join(
        [
            f"parameters: {estimate.parameters}",
            f"tokens: {estimate.tokens}",
            f"training_flops: {flops}",
            f"wall_clock_hours: {display(estimate.wall_clock_hours)}",
            f"aggregate_gpu_hours: {display(estimate.aggregate_gpu_hours)}",
            f"raw_cost_usd: {display(estimate.raw_cost_usd)}",
            f"realistic_cost_usd: {display(estimate.realistic_cost_usd)}",
        ]
    )
