# Planner tests

Last updated: 2026-11-20

From this checkout, without installing dependencies:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Requires Python 3.11+. New `unit/` and `regression/` modules use T1 values only:
ordering, ties, empty inputs, duplicates, input isolation, risk direction, score
floors, inactive deadlines, and CLI failure outcomes. The route regression
covers shared-default mutation. Numeric regressions cover invalid constructor
values, a wide-denominator score, and score overflow and underflow. Existing
root modules include T1 pure checks and T2 authored route/example files.

Tier declarations for new modules live in their docstrings. Select a lane with
unittest's `-s`. No database, network, provider, or production data is involved.
The [theory note](../docs/references/theory.md) explains why these are useful
properties and which policy assumptions remain caller responsibilities.

The portfolio suite checks exact selection against exhaustive enumeration
on 100 seeded workloads, stable ties, zero reservation, a committed deficit,
duplicate or already accounted jobs, the frontier limit, and the pinned
JSON CLI. Lab replay (local Lab record `docs/results/2026/11-20/reservation-portfolio.md`)
exercises the installed planner without the economics or runner packages.
The capped search also matches 3,840 exhaustive four-job cases. The
bounded-frontier regressions cover an equal-value tie with fewer jobs
and a 24-candidate problem with repeated states across slot counts.
[Dominance proof and example](../docs/references/theory.md#discard-dominated-states-across-job-counts)
Both schema versions also check a 24-candidate input whose positive-value
jobs exactly fill the available budget. The capped version fits those jobs
in its last slot. A valuable zero-reservation job is included, and both
free and paid zero-value jobs are excluded. Separate cases still reach the
frontier bound under a binding reservation or job-count constraint.
[Direct selection proof](../docs/references/theory.md#when-every-valuable-job-fits)

These commands verify the source checkout. Use independent evidence for
installation, current provider capabilities, budget enforcement and execution.
