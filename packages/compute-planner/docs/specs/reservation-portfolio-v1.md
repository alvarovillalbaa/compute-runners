# Exact reservation portfolio v1

`compute_planner.portfolio.select_portfolio(problem)` selects a subset with
maximum total integer value under one explicit reservation meter. It uses
the available capacity after observed usage and outstanding reservations.
The component accepts those quantities and their evidence identity from the
caller. The caller verifies the evidence, publishes reservations and owns
any subsequent launch.

| Problem field | Contract |
| --- | --- |
| `schema` | `compute-planner.reservation-problem/v1` |
| `measurement` | `unit` and versioned `boundary` for all quantities |
| `budget` | `limit`, `observed_usage`, `outstanding_reservations`, `accounted_job_ids`, `usage_sha256` |
| `candidates` | Up to 24 rows with `job_id`, `request_sha256`, `reservation`, and `value` |

The budget limit and each candidate reservation and value are integers
from zero through 2⁶³ − 1. Observed usage and outstanding reservations may
each be larger aggregates below 2¹²⁸. Accounted job IDs are unique, with a
maximum of 512. Candidate IDs and request digests are unique. A candidate ID
already accounted for is rejected. The SHA-256 fields use lowercase hex.

Selection maximizes total value, then prefers less reserved capacity, fewer
jobs, and lexical order of the sorted IDs. The result includes the selected
request digests, the excluded IDs and capacity before and after selection.
On a deficit it selects nothing and retains the signed balance. With exactly
zero available it can still select a positive-value zero-reservation job.

If the sum of reservations for all positive-value candidates fits, the
selector takes those candidates directly. Otherwise it searches for a
feasible subset. If more than 4,096 nondominated states remain after any
candidate during that search, the function raises an error.
[Worked proof and comparison](../references/theory.md#choose-an-exact-subset-under-reservations)

## Pinned input bytes

`read_portfolio_problem(raw, expected_sha256=...)` verifies the exact bytes
under a 256 KiB limit and rejects duplicate JSON keys. The CLI performs
the same calculation and reports the problem digest on stdout. Invalid
input exits 1 with a diagnostic.

```sh
python -m compute_planner.portfolio problem.json --sha256 EXPECTED_PROBLEM_SHA256
```

The result is advisory under the supplied snapshot. Concurrent admission,
reservation persistence, verification of selected request bytes before
launch, and provider limits remain responsibilities of the caller.

When the snapshot comes from a journal, validate the visible record chain
before passing its balances to the selector. A missing commitment can change
which portfolio fits even when the supplied numeric fields are valid.
Journal replay and missing commitments (local Lab record `docs/references/local-reservation-journal.md`)

A valid earlier snapshot can expose extra capacity when a later settlement
recorded an overrun. If a caller has independently retained a later head,
require that head in the journal replay before selecting from its balance.
Check a retained journal head (local Lab record `docs/references/local-reservation-journal.md`)

Use [portfolio v2](reservation-portfolio-v2.md) when feasible subsets must
also fit a job-count limit.

Lab's accounting and planner handoff (local Lab record `docs/results/2026/11-20/reservation-portfolio.md`) · Lab's local reservation journal (local Lab record `docs/references/local-reservation-journal.md`)
