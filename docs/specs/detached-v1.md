# Detached POSIX execution v1

Last updated: 2026-11-21

Use `compute_runners.detached` to submit an ordinary
[local request](local-v1.md) whose client may exit before the result is
written. Choose a new directory on a trusted local POSIX filesystem.
The module requires an on-disk installation or source directory.

```sh
python3 -B -m compute_runners.detached submit NEW_DIRECTORY REQUEST.json --request-sha256 REQUEST_DIGEST
python3 -B -m compute_runners.detached inspect NEW_DIRECTORY --request-sha256 REQUEST_DIGEST
python3 -B -m compute_runners.detached wait NEW_DIRECTORY --request-sha256 REQUEST_DIGEST --timeout 5
python3 -B -m compute_runners.detached cancel NEW_DIRECTORY --request-sha256 REQUEST_DIGEST
```

`request_digest(request)` gives the SHA-256 of the runner's canonical JSON
request, including the final newline. Compute it from the caller's selected
request and keep it independently of the attempt directory. Use
`submit_detached`, `inspect_attempt`, `wait_attempt`, and `cancel_attempt`
for equivalent Python calls. The CLI exits zero after a successful control
operation. Read the returned observation and its nested workload receipt
for the execution outcome. Invalid requests and observation timeouts exit 2.

The optional submit pin also works through
`submit_detached(request, destination, expected_request_sha256=...)`.
A mismatch fails before the submission directory or execution owner is
created. The detached owner carries that request digest into the inner
foreground submit and into later inspection.

## Who publishes what

1. The submitting process exclusively creates the directory and publishes
   `submission.json` with the request, request digest and a unique dispatch ID.
2. The new local execution owner starts in a separate session and exclusively
   publishes `owner.json`. It executes the selected request with the v1
   runner in the `execution/` subdirectory. It publishes an
   `execution-claim.json` that binds the dispatch to the v1 attempt ID.
   The supervisor enforces the v1 timeout, signal, log and observation limits.
3. After v1 publishes its receipt and closes its retained logs, the owner
   publishes `outcome.json` with the SHA-256 of the receipt. A reader checks
   the submission, outcome and nested request bindings, then verifies the
   exact retained receipt and log bytes. The original output file is read and
   interpreted by the artifact consumer.

The submission and outcome records use synced files and exclusive links.
Waiting and inspecting read only this selected attempt. Submitting again
to an existing directory fails, even if the earlier submission was
interrupted. One request can still have multiple explicit attempts in
different directories.

## Interpret a detached observation

| Detached status | Meaning |
| --- | --- |
| `finished` | The bound v1 receipt and retained logs verified. Read the receipt's workload status, exit and output rows. |
| `not_started` | A recorded failure or cancellation before v1 execution, with corroborating markers and an unused execution slot. |
| `unresolved` | The submission or terminal outcome is absent, or the execution slot was claimed without a usable receipt. |

A finished receipt must account for the request's complete ordered input and
output lists. Input paths and digests must match. Output paths and per-status
fields must follow the local receipt contract. Observed lengths are integers
from zero through 4 MiB. A conflict raises `ValueError` on inspection or
recovery, even when the supplied receipt digest matches the saved bytes.
These checks read the receipt metadata. The artifact consumer verifies any
output bytes it later uses.
[Worked receipt check](../references/theory.md#match-artifact-observations-to-the-request)

When a consumer needs to retain the request alongside the receipt, call
`inspect_attempt(..., include_request=True)`. The extra `request` field
contains the snapshot verified against the expected request digest,
or null if a submission has yet to be recorded. On a finished attempt,
inspection checks actual saved log bytes and the same request-dependent
rules used by the offline elapsed reader.
[Offline elapsed validation](local-v1.md#read-the-elapsed-measurement)

Inspection and recovery also compare terminal measurements with the pinned
request. A timed-out attempt must show at least `timeout_ms` of elapsed
time. When either stream discarded observed bytes, the retained stdout
and stderr prefixes must together fill `max_log_bytes`.
[Deadline and log-cap example](../references/theory.md#read-the-evidence-for-a-log-cap-or-deadline)

`owner_claimed` records a historical claim. It is never a liveness check.
`outcome_recorded` distinguishes an absent outcome from a recorded unresolved
result. If only the inner receipt is present, keep the detached attempt
unresolved until its bound outcome is available. A wait times out without
changing either job state or evidence.

A cancellation publishes a request marker for this dispatch. An owner
already running the job passes the request to the live v1 handle. Job
completion can win the race, and the terminal observation establishes
which action took effect. Cancellation never signals a cached process ID.

A process-group permission error after an execution claim records
`unresolved` with reason `process_group_signal_denied`. Inspection
requires the matching saved execution claim. The outcome carries no
elapsed receipt, so it keeps the attempt's reservation pending.
[Worked budget example](../references/theory.md#when-the-operating-system-denies-a-group-signal)

## Verify that execution never started

Inspection and waiting both check the markers and execution slot before
returning `not_started`. If the owner claims `execution/` and then fails
to write the inner request, it records `unresolved` with reason
`execution_receipt_unavailable`. The claimed directory still fences repeat
submissions. A recorded unresolved outcome cannot release a Lab reservation.

Use `read_no_launch_outcome(destination, expected_request_sha256=...,
expected_outcome_sha256=...)` for a caller that needs to distinguish an
unused reservation from an unresolved attempt. Keep the outcome digest
from a trusted observation of the canonical `outcome.json` bytes. The API
checks this digest, binds the outcome to the saved submission and verifies
the corroborating markers. Both `execution/` and `execution-claim.json`
must be absent. A partially created execution directory fails the check,
even with a recorded `execution_rejected` outcome.

| Recorded reason | Corroborating state required |
| --- | --- |
| `owner_spawn_failed` | No execution-owner marker |
| `execution_rejected` | Matching execution-owner marker and unused execution slot |
| `cancelled_before_execution` | Matching execution-owner and cancellation markers and unused execution slot |

An empty attempt directory or a missing outcome can be left by an
interrupted submitter. Retain the unresolved state in that case. The same
exclusive destination still fences repeat submissions. A successful
no-launch read establishes zero use inside the local attempt elapsed meter,
whose timer would start in the inner execution thread. The submitting
client and detached owner can still spend time on setup and validation.

`verify_no_launch_outcome(record, expected_request_sha256=...,
expected_outcome_sha256=...)` rechecks a retained record and its pins without
the original directory. Use the live reader before accepting the record for
persistence. The live check supplies the submission and marker evidence,
and replay verifies the pinned outcome already accepted by the caller.
Lab reservation release and readmission (local Lab record `docs/results/2026/11-20/reservation-no-launch.md`)

## Recover a retained receipt

```sh
python3 -B -m compute_runners.detached recover ATTEMPT_DIRECTORY \
  --request-sha256 REQUEST_DIGEST --dispatch-id DISPATCH_ID \
  --receipt-sha256 RECEIPT_DIGEST
```

The equivalent API is `recover_outcome(destination, expected_request_sha256=...,
expected_dispatch_id=..., expected_receipt_sha256=...)`. Supply the selected
request digest and dispatch ID from submission and the receipt digest from an
independent trusted observation of that execution. The reader verifies the
saved owner claim, execution claim, exact inner request and receipt, and both
retained logs before publishing the missing outcome. It checks the same
artifact rows and terminal lifecycle as normal inspection. The v1 attempt ID in the
execution claim distinguishes executions of the same request. Normal readback
still accepts previously sealed v1 outcomes that predate execution claims.

Recovery exclusively publishes the same outcome the owner would write. An
identical result is idempotent, including when the owner publishes it first.
A conflicting recorded outcome fails. The operation reads existing evidence
and publishes one wrapper. The underlying receipt's workload status and
artifact observations still need to be interpreted by the consumer.

If the owner dies before the inner receipt is written, the private supervisor
pipe closes and the supervisor terminates its own process group. A reader
still has an unresolved attempt. The earlier owner marker establishes a
historical claim only. The acceptance scope uses retained local files and
processes that stay in the supervisor's group. Host restarts and multi-host
execution require separate proof. The filesystem and receipt producer are
trusted. Hashes check byte identity within that contract.
[Terminal measurement consistency](local-v1.md#read-the-elapsed-measurement)
