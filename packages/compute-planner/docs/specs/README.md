# compute-planner specification

Last updated: 2026-11-20

Version 0.2.0 owns ordered provider recommendations, FIFO, cheapest-first, and
risk-adjusted value ordering. It does not require an economics package.

## Public interfaces

- `providers_for(job_type)`: a caller-owned list of ordered historical provider
  recommendations. Mutating it does not change later calls.
- `Job`: caller-supplied identity, type, expected value, expected cost, risk, and optional deadline.
- `fifo`, `cheapest_first`, `value_first`, `value_per_dollar`: pure ordering/scoring helpers.
- `compute-planner route JOB_TYPE`: route recommendations only.
- [Exact reservation portfolio](reservation-portfolio-v1.md): bounded
  integer selection and a pinned JSON CLI for an explicit usage snapshot.
- [Reservation and job-count portfolio](reservation-portfolio-v2.md) adds
  a maximum number of selected jobs to the same pinned interface.

## Scheduling values

The local scheduling candidate validates `expected_value`,
`expected_cost_usd`, `risk`, and a supplied `deadline_hours` at construction.
Each accepts built-in Python integers and floats in the nonnegative finite
float range. A deadline may also be `None`. Invalid numeric fields raise
`ValueError` naming the field. An explicit zero is valid for each field.

The value score floors cost and risk individually at `0.01` and computes an
exact ratio of the supplied numbers. `value_per_dollar` rounds that ratio
once to float for callers. `value_first` orders by the exact ratio. Equal
ratios are ordered by expected cost, then job ID. Both scoring policies
raise `ValueError` when the score overflows the float range or when a
strictly positive score rounds to zero. `cheapest_first` and `fifo` use job
fields directly and can order jobs whose scores fall outside that range.

The [theory note](../references/theory.md) shows the numeric failure mode
and how to compare ordering policies with a separate spending rule.

## Economics handoff

Cost estimates and their template are owned by
[compute-economics](https://github.com/alvarovillalbaa/compute-economics).
The former costing imports and estimate-cost CLI were removed in 0.2.0.
A caller passes expected costs through values; no shared implementation or
runtime dependency is necessary.

## Local execution handoff

The caller carries the selected `Job.job_id` into an explicit runner
request along with its chosen argument vector, working directory and
artifact references. Lab verified this with Compute Runners and
Research Artifacts. The planner still owns ordering.
Local handoff result (local Lab record `docs/results/2026/11-19/local-job-handoff.md`)

The attempt budget study (local Lab record `docs/results/2026/11-19/attempt-budget.md`)
uses hypothetical dollar estimates to rank local jobs. Its separate
admission and reconciliation use integer nanoseconds for a declared
local elapsed-time meter. Neither the rank score nor the dollar amount
measures resource use.

In the planned dispatch study (local Lab record `docs/results/2026/11-20/planned-dispatch.md`),
Lab records the ordered admission and the digest of every exact launch
request before execution. Compute Runners enforces each digest and Lab
reconciles the terminal receipts against that earlier plan.

For a request-retaining journal, Lab also rechecks the original runner
limits when it replays settlement. The verified elapsed time replaces the
reservation in the budget snapshot before the planner considers the next
job. Timeout and follow-up admission (local Lab record `docs/results/2026/11-25/request-bound-settlement.md`)

## Next work

- Compare policies using the same frozen workload and cost assumptions.
- Keep provider capability and current availability explicit rather than inferred from defaults.

[Inherited blueprint](blueprint.md) and [inherited backlog](backlog.md) preserve
the original broader design. Their costing material is historical; current
economics ownership is separate. Existing dated receipts are not rewritten.

Source verification of 0.2.0 is recorded in the economics-extraction receipt.
Earlier 0.1.0 installed-package proof does not establish installation of 0.2.0.
