# Training compute, hours, and cost

Last updated: 2026-11-21

## Model and units

The implemented approximation is `F = 6 N T`: parameter count `N` times tokens
processed `T`, with six FLOPs per parameter-token. The factor accounts for
forward/backward work in a simplified dense-model calculation. Kaplan et al.
describe this non-embedding compute approximation in
[Scaling Laws for Neural Language Models, section 3.3](https://arxiv.org/html/2001.08361v1).
Tokens processed can include repeated passes; they need not be unique corpus tokens.

The package applies the approximation to the supplied parameter count; it does
not inspect a model to separate embeddings or attention costs. Treat agreement
with arithmetic as evidence about this model, not hardware calibration.

Let `g` be identical GPU count, `p` be TFLOPs per GPU, `u` be utilization,
`r` be USD per GPU-hour, and `m` be the overhead multiplier. The implementation
in [costing.py](../../src/compute_economics/costing.py) computes:

```text
elapsed hours       = F / (g * p * 10^12 * u * 3600)
aggregate GPU-hours = elapsed hours * g
raw cost in USD     = aggregate GPU-hours * r
adjusted cost       = raw cost * m
```

FLOPs divided by FLOPs/second gives seconds; dividing by 3600 gives hours.
Multiplying elapsed hours by GPU count is essential before applying a per-GPU
rate. The multiplier adjusts cost only; it does not adjust elapsed time.

## Worked example

```python
from compute_economics import estimate_from_spec

estimate = estimate_from_spec({
    "model": {"parameters": 600_000_000},
    "training": {"tokens_target": 1_000_000},
    "resources": {"gpus": 4, "gpu_tflops": 1,
                  "utilization": 1, "gpu_hourly_usd": 2},
    "budget": {"overhead_multiplier": 3},
})
assert estimate.wall_clock_hours == 0.25
assert estimate.aggregate_gpu_hours == 1
assert estimate.raw_cost_usd == 2
assert estimate.realistic_cost_usd == 6
```

Doubling GPUs halves elapsed time while conserving aggregate GPU-hours in this
model. Halving utilization doubles elapsed time and cost. Those are
[tested invariants](../../tests/unit/test_estimate_invariants.py), not measured
scaling results. A missing hourly rate is an error; explicit zero means the
caller supplied a free-rate assumption.

## Limits and next experiment

Communication, memory pressure, sparse activation, context-dependent attention,
teacher generation, storage, and billing minima can invalidate the approximation.
CPU/MPS and serving workloads are unsupported. `CostEstimate` is a direct
container; use `estimate_from_spec` for validation. The factory retains integer
assumptions exactly and uses the exact binary value of each float assumption.
The calculation forms rational expressions from those values and rounds the
derived hours and costs once to floats. The factory rejects
unrepresentable rates, nonpositive/unrepresentable derived hours, and costs
that overflow or underflow from a positive price to zero. Explicit zero price
remains valid. FLOP counts remain exact integers; large counts have a decimal
scientific-format fallback. Tiny positive outputs use scientific notation
instead of rounding to a displayed zero.

### Keep integer precision through the ratio

Binary64 represents every integer up to `2**53`. Above that point the next
representable value is two units away, so converting `2**53 + 1` to a
float rounds it down. Write `N = 2**53`. For work worth `N` hours at one
TFLOP/s, the assumed throughputs `N` and `N + 1` give aggregate GPU-hours
of `1` and `N / (N + 1)`. At one dollar per GPU-hour, the second estimate
rounds to `0.9999999999999999`. Rounding throughput first makes both costs
`1.0`. In Lab's fixture, the faster job fits that lower budget only when
the numerator and denominator retain their supplied precision.
Budget handoff and verification (local Lab record `docs/results/2026/11-21/economics-integer-assumptions.md`)

### Keep zero rates explicit when reading JSON

The smallest positive binary64 value is `2^-1074`, approximately
`4.94e-324`. A positive decimal value below half that amount rounds to
zero. On the worked one-GPU-hour workload, a rate of `2e-324` previously
decoded as zero and produced a free estimate. The reader now checks the
digits before the exponent when float conversion yields zero. The rate
`0e-400` has a zero significand and remains an explicit free assumption.
The rate `3e-324` rounds to the smallest positive float and produces a
displayed cost of `4.941e-324` USD.

The check runs while the raw numeric token is available. A library
caller that passes a Python float of zero has already chosen the
assumption the estimator sees.
Independent and composed CLI verification (local Lab record `docs/results/2026/11-21/spec-json-numeric-underflow.md`)

[Numeric regressions](../../tests/regression/test_numeric_range.py) exercise
large throughput, tiny utilization, huge integer GPU counts/work, cost overflow,
and positive-cost underflow. This finite set does not prove every numeric input
or protect against unbounded integer allocation from hostile workloads.

A useful next study freezes a workload, records measured elapsed time and GPU
count, and compares predicted and observed aggregate GPU-hours. Report residuals
and all utilization/price assumptions separately from any observed invoice.

## Completion error and consumed capacity

An attempt that reaches its runtime limit still consumed capacity. Its
completion time is unavailable, so including the elapsed cutoff in a
completion-residual average would turn an incomplete measurement into a
finished one. Keep the observed usage and the outcome together. A report
of completion errors should show how many attempts contributed and which
outcomes were excluded. Even the mean of valid residuals can be misleading
if only the faster jobs tend to finish.

Pending usage keeps its original reservation until the caller has a usable
measurement. The [100-unit worked example](../specs/attempt-reconciliation-v1.md)
shows a negative remaining amount while one attempt is still unmeasured.

## Partial usage keeps the unused reservation

A live lower bound and a final measure answer different questions. A live
observer might know a job has consumed at least 12 units of a 60-unit
reservation. Accounting records 12 units observed and 48 still reserved.
The committed total stays at 60. If a later lower bound reaches 70, the
accounted total rises to 70 and the unused reservation reaches zero.
The attempt remains unsettled and can still consume more.

For a job cancelled at 25 units after a 12-unit lower bound, the final
reading replaces the cumulative amount of 12. Accounting records 25 units
and releases the remaining 35. Adding 12 and 25 would count the first
12 units twice. The cancellation contributes usage and provides no sample
of completion time. Linking observations keeps both facts available for
replay while the latest cumulative reading controls the balance.
Live cancellation and admission example (local Lab record `docs/results/2026/11-20/live-usage-budget.md`)

Lab checks the streaming capture before handing its partial token count
to the ledger. A timeout after three of five reserved tokens carries a
lower bound of three and keeps two reserved. If the saved timeout ends
before its deadline, reconciliation stops before it receives the count.
Worked timeout boundary (local Lab record `docs/results/2026/11-21/benchmark-timeout-finish.md`)

A setup error can leave a reservation pending without producing a sample.
When the runner has claimed its execution slot and cannot publish the
request, Lab carries the full hold forward until it has a verified outcome.
Worked unresolved reservation (local Lab record `docs/results/2026/11-21/detached-execution-claim-failure.md`)

The attempt boundary determines what the cumulative readings measure.
For a single logical training run that resumes from a checkpoint, the
48 targets in the saved state are included in its final 96. With a
112-target reservation, the checkpoint leaves 64 reserved and the final
reading releases the unused 16. Repeated computation after a restart
belongs to a different meter, such as executed targets or elapsed worker
time across process attempts.
Indexed trainer and ledger example (local Lab record `docs/results/2026/11-20/checkpoint-usage-budget.md`)
