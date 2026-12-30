# Attempt budget reconciliation v1

Last updated: 2026-11-19

`compute_economics.reconciliation.reconcile_usage(plan, observations)`
calculates the difference between a frozen estimate, a reservation and
caller-verified usage. It uses one declared meter for the entire report.

The plan has schema `compute-economics.attempt-budget/v1` and three other
fields.

| Field | Meaning |
| --- | --- |
| `measurement` | Two explicit identifiers, `unit` and versioned `boundary` |
| `budget` | Selected budget in that meter |
| `attempts` | Ordered rows with `attempt_id`, `request_sha256`, `estimate` and `reservation` |

An observation supplies `attempt_id`, `request_sha256`, the same
`measurement`, an `outcome`, `usage`, and `evidence_sha256`. It must
match an attempt and its pinned request exactly. The evidence digest
identifies verified source bytes in the caller's custody. Outcomes are
`completed`, `failed`, `cancelled`, `timed_out` and `unknown`.
`usage: null` means measurement unavailable. An explicit integer zero
means observed zero usage. Each input collection allows up to 512 rows,
with unique attempt IDs and nonnegative signed 64-bit input quantities.
The calculation uses exact integers and preserves plan order.

## Accounting and residuals

- `observed_usage_floor` sums known usage, including observed usage from
  failed or timed-out attempts.
- `outstanding_reservations` sums reservations for attempts whose usage
  is unavailable. This includes a reported outcome with no usable meter.
- `accounted_usage` adds the preceding two totals. Subtract it from the
  budget to get `remaining_after_reservations`, which can be negative.
- A completion residual is `observed usage - estimate` for an attempt
  whose caller-verified outcome is `completed` and whose usage is known.
  Positive values indicate underprediction. Timeout and failed-output
  rows retain their observed usage outside the completion residual sample.

For a budget of 100, reserve 30, 30 and 40 units for three attempts. The
first finishes and uses 45 units against a forecast of 20. The second
times out after consuming 35. The third has no measurement yet. Observed
usage is 80, commitments are 120, and remaining capacity after
reservations is −20. The first attempt supplies the only completion
residual, +25. The 40-unit reservation is a planning value. Actual use
may turn out lower or higher.

The calculation compares supplied observations. Source readers establish
measurement coverage and artifact validity. Admission, execution and any
billed cost remain with their respective owners.
