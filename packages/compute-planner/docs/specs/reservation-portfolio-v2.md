# Reservation portfolio with a job-count limit

Use `compute-planner.reservation-problem/v2` when selecting jobs consumes
both a metered reservation and a bounded number of slots. The problem has
the fields from [v1](reservation-portfolio-v1.md) plus one required field,
`max_selected_jobs`, an integer from 0 through 24. A zero limit permits
only the empty selection. Zero-reservation jobs still use a slot.

When the budget less observed use and outstanding holds equals zero,
a zero-reservation job can fit. A negative balance yields an empty
selection. Observed use and outstanding holds can each exceed the
per-job integer bound because they are aggregate fields.
Worked handoff from cumulative usage (local Lab record `experiments/reservation_portfolio/README.md`)

`select_portfolio` maximizes value over subsets that satisfy both budgets.
The tie order stays lower reservation, fewer jobs, then lexical order of
the sorted job IDs. The result uses
`compute-planner.reservation-selection/v2` and echoes `max_selected_jobs`.
The pinned Python reader and CLI accept the same raw JSON and SHA-256
arguments as v1. If the search keeps more than 4,096 frontier states
across job counts after removing dominated states for a candidate, it
raises a bounded-search error. A state can be removed when another state
has at least as much value and uses no more reservation or slots, with
at least one strict improvement.
[Worked recurrence and dominance example](../references/theory.md#discard-dominated-states-across-job-counts)

When all positive-value candidates fit both the reservation balance and
the job-count limit, the selector takes them directly. Zero-value
candidates are left out even if they reserve zero units.
[Proof and example](../references/theory.md#when-every-valuable-job-fits)

The caller derives the job-count limit from its own verified state. In
Lab's settlement journal, each new admission needs one batch record and
one eventual closure record for each job it selects.
Journal planning and commit (local Lab record `docs/references/local-reservation-journal.md`)
