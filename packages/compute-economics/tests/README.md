# Economics tests

Last updated: 2026-11-20

From this checkout, without installing dependencies:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Requires Python 3.11+. `unit/` contains T1 pure inputs: dimensional relationships,
parameter/token scaling, utilization, overhead, mutation isolation, and malformed
quantity/rate rejection. `integration/` contains T2 authored temporary JSON files
for CLI error outcomes; it cleans up every directory. Existing root modules cover
price assumptions, GPU-hour conservation, formatting, and native examples. They
remain in their original locations; new suites use the named folders.

`regression/` uses T1 values for overflow/underflow, large integer ratios and FLOP
formatting, and the distinction between a tiny positive estimate and free cost.
The validated factory rejects derived estimates that cannot be represented;
direct `CostEstimate` construction remains unchecked.

No production data, provider calls, database, GPU, or measured price is used.
Root tests include file fixtures (T2) and pure arithmetic (T1). Tier declarations
for new modules live in module docstrings; select a lane with unittest's `-s`.
For the model behind the assertions, read [theory](../docs/references/theory.md).

Passing source tests does not verify wheel contents, independent installation,
every extreme-magnitude combination, real scaling efficiency, invoices, or all CLI
argument-parser branches. Installation acceptance remains a separate check.

The reconciliation suite checks exact sums, measured zero versus unknown
usage, mismatched meters and receipt identities, duplicate attempts, and
timeout usage outside the completion-residual sample. It includes a
worked case with a negative balance and an unmeasured reservation.
The v2 tests cover lower bounds and overruns, late cancellation, monotone
linked observations, incomplete terminal usage, and final zero. Lab exercises
these paths with a live local runner, a real cancellation receipt, and an
independent replay. Lab acceptance (local Lab record `docs/results/2026/11-20/live-usage-budget.md`)
