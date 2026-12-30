# Cumulative attempt reconciliation v2

Last updated: 2026-11-21

`compute_economics.reconciliation.reconcile_usage_history(plan, observations)`
accepts `compute-economics.attempt-budget/v2` with the same plan fields and
explicit integer meter as [v1](attempt-reconciliation-v1.md). Use v2 when
running, interrupted or terminal jobs may have incomplete measurements.

Each observation carries the attempt ID, request digest, measurement unit
and boundary, outcome, usage, and evidence digest. The three additional
fields are `coverage`, `sequence`, and `previous_evidence_sha256`. A sequence
starts at one with a null predecessor. Each next row links to that attempt's
previous evidence digest. Evidence digests are unique within an attempt.
Different attempts can interleave. Supply at most 512 ordered observations
and at most 512 planned attempts.

| Coverage | Meaning | Usage | Outstanding reservation |
| --- | --- | --- | --- |
| `unavailable` | No usable measure yet | `null` | Original reservation |
| `lower_bound` | At least this much cumulative use is verified | Nonnegative integer | `max(0, reservation − usage)` |
| `final` | Verified total for a terminal attempt | Nonnegative integer | Zero |

Allowed outcomes are `running`, `unknown`, `completed`, `failed`,
`cancelled`, and `timed_out`. Final use requires one of the last four
outcomes. A terminal outcome can acquire better measurement coverage.
It cannot change to a different outcome. Known cumulative use cannot
decrease or become unavailable. Final use closes that attempt's history.
Requests, evidence digests, units, and bounds are validated before reporting.

The `compute-economics.attempt-reconciliation/v2` report uses the latest
validated observation for each attempt. `observed_usage_floor` sums those
known amounts. `accounted_usage` adds the outstanding reservations and
`remaining_after_reservations` subtracts this total from the budget. The
remaining amount can be negative. `unmeasured_attempts` counts absent
usage and `unsettled_attempts` counts attempts without final measurements.
Only a completed attempt with final usage contributes a completion residual.
Each input quantity is bounded separately. The report sums commitments
with exact integers and its aggregate fields can exceed that per-input
bound. Interleaved histories and planner readback (local Lab record `experiments/reservation_portfolio/README.md`)

For one reservation of 60 units, a live lower bound of 12 leaves 48
reserved and 60 accounted. A later cancellation with final usage of 25
settles the total at 25 and releases 35 units. Replaying the same history
produces the same report. The historical lower bound remains in the input
history and is accounted once through the final cumulative total.

Releasing a reservation increases metered capacity by the unused amount.
A caller can also impose a separate job-count limit. When either constraint
binds, exact selection needs to account for both. The worked handoff keeps
a ten-job limit across a running snapshot and a final cancellation.
Reservation frontier and accounting example (local Lab record `docs/results/2026/11-20/reservation-frontier-dominance.md`)

This API is a pure calculation. Its caller verifies the evidence and owns
admission and any persistent history. A reservation is a planning amount.
An unsettled job may still consume more than its current reservation or
observed lower bound.

For local elapsed time, Compute Runners checks that the terminal status
agrees with the recorded workload execution and exit before Lab supplies
the final usage. If that check fails, the prior reservation stays held.
[Terminal receipt consistency](../../../../docs/specs/local-v1.md#read-the-elapsed-measurement)

An unavailable measurement in a valid history keeps its reservation.
A missing committed record in a persistent journal breaks the accounting
history. The journal reader must check the record chain before using its
balances for another admission.
Journal completeness example (local Lab record `docs/references/local-reservation-journal.md`)
[Worked theory](../references/theory.md#partial-usage-keeps-the-unused-reservation) ·
Live runner replay (local Lab record `docs/results/2026/11-20/live-usage-budget.md`) ·
Caller-owned journal settlement and readmission (local Lab record `docs/results/2026/11-20/reservation-settlement.md`)

For a token-count meter, a validated terminal can settle a failed request at
its exact emitted count. A transport failure with a retained token prefix
supplies only a lower bound. The source reader establishes which observation
it has before calling reconciliation.
Streamed output example (local Lab record `experiments/stream_output_budget/README.md`)
