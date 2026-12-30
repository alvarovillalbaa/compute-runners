# Ordering jobs with explicit assumptions

Last updated: 2026-11-21

## Three different decisions

FIFO preserves arrival order. Cheapest-first prioritizes low expected dollar
cost, then higher value, then lexical job identity. Value-first ranks the
following heuristic from [scheduler.py](../../src/compute_planner/scheduler.py):

```text
score = expected_value / (max(expected_cost_usd, 0.01) * max(risk, 0.01))
```

At positive value and equal cost, decreasing a risk penalty above the floor
increases the score. Treat `risk` as a caller-defined penalty. A measured success
probability would need its own mapping to that penalty before comparison.
The floors give a deliberate finite denominator to zero cost and zero risk.
For example, a value of 2 at zero cost and risk 1 gives
`2 / (0.01 * 1) = 200`.

## Worked example

```python
from compute_planner import Job, cheapest_first, value_first

cheap = Job("cheap", "evals", expected_value=1, expected_cost_usd=1, risk=1)
valuable = Job("valuable", "evals", expected_value=6, expected_cost_usd=2, risk=1)
jobs = [valuable, cheap]
assert cheapest_first(jobs) == [cheap, valuable]
assert value_first(jobs) == [valuable, cheap]
assert jobs == [valuable, cheap]
```

Value-first uses lower cost and then lexical job identity to break exact ratio ties.
Deterministic ties keep reports comparable when two decisions otherwise have
equal priority. Each policy returns a new list and preserves duplicates.
[Policy tests](../../tests/unit/test_policy_invariants.py) exercise these rules.

## Numeric limits

A sort key needs ordered values. Order comparisons with `NaN` are false,
so a ranking can change when the same jobs arrive in a different order.
`Job` rejects nonfinite, negative and nonnumeric inputs before any policy runs.

Even finite inputs can produce an intermediate outside the float range.
For a job with value `2**1000`, cost `2**600`, and risk `2**600`, the
denominator is `2**1200` and the score is exactly `2**-200`. The old
float product rounded the denominator to infinity and yielded zero. Compute
the ratio over the supplied numbers as exact fractions, then round the final
score to float. A final score that overflows or rounds from positive to zero
raises a range error. A job with zero value yields a zero score.

```python
from compute_planner import Job, value_per_dollar

wide = Job("wide", "evals", 2.0**1000, 2.0**600, 2.0**600)
assert value_per_dollar(wide) == 2.0**-200
```

The [numeric regressions](../../tests/regression/test_numeric_scores.py)
check malformed values, a representable result with a wide denominator,
and both ends of the score range.

### Compare exact ratios before breaking ties

At `N = 2**53`, adjacent binary64 floats above `N` are two units apart.
With unit risk, a job worth `10N` at a cost of 10 has ratio `N`. A second
job worth `20N + 1` at a cost of 20 has ratio `N + 1/20`. The public float
score is `N` for both. Ordering by the ratios puts the second job first.
Rounding before ordering would invoke the lower-cost tie-breaker and offer
the first job instead. With a budget of 20, that would leave 10, too little
for the higher-ratio job.

For positive denominators, comparing `a/b` to `c/d` is equivalent to comparing
`a × d` to `c × b`. The library keeps each supplied integer or float as an
exact fraction for this comparison. A value that already arrived rounded
retains that supplied precision. Equal fractions still use cost and job ID
to choose a stable order. Value-first is an ordering heuristic. The exact
portfolio selector below optimizes the value of a feasible subset.
Economics-to-planner budget check (local Lab record `docs/results/2026/11-20/exact-value-order.md`)

The upstream cost calculation also matters. In the integer-throughput
fixture, Compute Economics divides before rounding its output and returns
the float immediately below `1.0`. Both ranking policies put that job
first. A caller with that exact budget can fit the faster job.
[Worked estimator boundary](../../../compute-economics/docs/references/theory.md#keep-integer-precision-through-the-ratio) · Lab verification (local Lab record `docs/results/2026/11-21/economics-integer-assumptions.md`)

## Routing and mutable state

`providers_for` returns an ordered recommendation list. A caller can edit its
copy without changing defaults for another caller. The
[regression test](../../tests/regression/test_route_isolation.py) reproduces the
old shared-list mutation problem. These defaults are historical configuration;
they are not measurements of current availability, price, or provider capability.

## Limits and a fair comparison

These functions return ordered jobs. A caller can use the validated deadline
as metadata alongside that order.

For a comparison, freeze the inputs and apply the same admission rule to every
order. With a $50 budget and jobs priced at $10, $20, and $30 with values
60, 100, and 120, the scores at risk 1 are 6, 5, and 4. Visiting jobs in
score order admits the first two, leaving $20 and reaching value 160.
The $20 and $30 jobs fit together and reach value 220. This is the
0–1 knapsack setting because each job is indivisible. Enumerating feasible
subsets gives a reference optimum for this small example.

## Choose an exact subset under reservations

Suppose a caller starts with 70 units, has already observed 5 units, and
holds 15 more in outstanding reservations. The new portfolio has 50 units
available. With reservations of 10, 20 and 30 units and values 60, 100 and
120, greedy value density takes 10 and 20 for value 160. The best feasible
subset takes 20 and 30 for value 220. Value ranks and hard resource limits
can use different units. The study states both explicitly.

The exact selector starts with the empty subset. For each candidate it
keeps current states and extends them by that candidate when the combined
reservation fits. A state records the sum of its reservations, the total
value, and the selected IDs. A state using more reservation for equal or
lower value can be discarded. Any later job that fits the more expensive
state fits the cheaper state, whose value stays at least as large after
adding that job. Equal reservation and value keep the state with fewer
jobs and then lexically smaller IDs. Induction over candidates preserves
the best achievable final subset.

The number of nondominated states can grow quickly. This implementation
reports exact results within an explicit frontier cap. A separate caller
policy would be required to approximate an instance that exceeds it.
The output is a selection under one pinned snapshot. Persisted reservations
and concurrent admission are separate transactions.
Lab comparison on measured elapsed time (local Lab record `docs/results/2026/11-20/reservation-portfolio.md`)

### When every valuable job fits

The sum of all positive values is an upper bound on the value of any
subset because the inputs are nonnegative. If the jobs contributing to
that sum fit together under the remaining reservation balance and any job
cap, they achieve the bound. Omitting any positive-value job lowers the
total. Adding a zero-value job either reserves more capacity or adds a
job to an equal-cost tie, so the tie rules exclude it in both cases.

Take thirteen jobs with reservations and values of 1, 2, 4, continuing
through 4,096. Their sum is 8,191. Each subset has a distinct cost and
value, so every cheaper subset also has lower value. The resulting
8,192 nondominated states would exceed the search limit. With a balance
of 8,191 and at least thirteen slots, the sum proves that all thirteen
jobs are optimal before any states need to be enumerated. With a balance
of 8,190 or only twelve slots, the sum is still an upper bound, but the
full set is infeasible and the bounded search must consider subsets.
Cancellation and admission example (local Lab record `docs/results/2026/11-25/full-fit-reservation-portfolio.md`)

## Choose under both reservation and job-count limits

Some portfolios consume two resources. Let `B` be the remaining metered
capacity and `K` the available job slots. A subset is feasible when its
reservation sum is at most `B` and it contains at most `K` jobs.

Suppose one unit and one slot remain. Job A reserves zero units for
value 9. Job B reserves one unit for value 100. After processing A,
the zero-cost state with value 9 uses the single slot. The empty state
still has room for B, so it must remain in the search. The best
portfolio contains B and has value 100.

The planner tracks a separate frontier for each number of jobs used.
Within one frontier, a cheaper state with at least as much value can
replace an expensive state because both leave the same number of slots.
Adding one job reads the previous frontier for one fewer job. Updating
from larger counts to smaller counts ensures each job can be added
only once. The final choice compares the best feasible states across
all counts using the same value and tie rules as the uncapped selector.
[Versioned input contract](../specs/reservation-portfolio-v2.md) · Lab journal example (local Lab record `docs/results/2026/11-20/reservation-slot-capacity.md`)

### Discard dominated states across job counts

State A dominates state B if A has at least as much value, uses no more
reservation, uses no more slots, and improves at least one of those
quantities. Both states have seen the same candidates. Any later subset
that fits after B also fits after A. Adding that subset preserves their
order by value, reservation, and slot count. The lexical tie rule applies
only when all three quantities tie.

Consider a two-unit budget with two slots. Jobs A and B each cost one
unit and give three value points. Job C costs two units and gives six
points. `{C}` and `{A, B}` use the same reservation and earn the same
value. `{C}` dominates because it uses one slot. If a zero-reservation
job arrives later, only `{C}` has space for it. The reverse replacement
would lose a feasible portfolio.

The planner scans states in increasing reservation order and then in
increasing job-count order. At each state it checks the best value already
seen using at most that many slots. A previously scanned state with equal
or greater value dominates the current state. The search applies the bound
after this pruning. A large set of genuinely nondominated states can still
exceed the bound.
Accounting handoff and exhaustive checks (local Lab record `docs/results/2026/11-20/reservation-frontier-dominance.md`)
