# Execution state, identity, and unknown outcomes

Last updated: 2026-11-21

The [local v1 runner](../specs/local-v1.md) records explicit requests
and observed subprocess outcomes. The consumer interprets output meaning.

## A request and an observation answer different questions

A submitted command expresses intended work. An execution identity connects
observations about one attempt: launch, process/backend handle, status, logs,
exit or cancellation, and resulting artifact references. A planner's recommendation
does not authorize submission, and an accepted submission does not prove completion.

For a local process, a nonzero exit code is observed failure of that process;
a zero exit code is observed process success under the chosen command contract.
Neither automatically establishes valid output artifacts or a successful study.
The caller's workload owns output semantics; the runner owns faithful lifecycle
and observation reporting. Python's
[subprocess documentation](https://docs.python.org/3.11/library/subprocess.html)
describes process handles, return codes, waits, and timeout behavior.

## Bind the request before launch

Consider a plan that reserves 500 ms for an attempt and selects a request
with `timeout_ms: 500`. At submission time the same job ID could still
refer to a request edited to use 600 ms. A receipt records the request
that ran. An independently retained request digest acts earlier and
makes launch conditional on the selected bytes. HTTP's `If-Match`
uses a similar precondition for conditional changes. [RFC 9110, §13.1.1](https://www.rfc-editor.org/rfc/rfc9110#section-13.1.1)

Hash the validated request using `request_digest` during preparation.
The runner compares that expected SHA-256 with its canonical snapshot
before checking input files or creating an attempt. It uses the snapshot
for preflight, execution and the receipt. A change to the argument vector,
working directory, bounds or artifact references changes the digest.
JSON formatting alone leaves the canonical request digest the same.

The digest binds the request to the caller's selected plan. Keep it
independently of later receipts and trust its source. The request binds
an executable path and the declared input digests. Execution still
assumes those local paths remain stable after preflight. Use the attempt
or dispatch ID to distinguish explicit runs of the same request.
Lab's separate preparation and replay (local Lab record `docs/results/2026/11-20/planned-dispatch.md`)

## Unknown is an observation limit

Consider an adapter that sends a job, then loses the reply. The job may have
started even though the caller received no identity. Repeating submission can
create duplicate work. Likewise, failing to poll a known handle does not prove
that its job stopped. Reconcile the same attempt through the backend's supported
identity/status mechanism before deciding whether a retry is safe.

The following observations have different meanings at the local boundary:

| Known fact | What remains unknown | Safe interpretation |
| --- | --- | --- |
| Request prepared | Whether any launch happened | No execution claim |
| Backend accepted an identified attempt | Whether it completed | Retain identity and inspect status |
| Status observation timed out | Whether the job is still running | Preserve unknown observation; do not infer termination |
| Exit observed for that attempt | Whether outputs satisfy the workload | Report exit and separately inspect outputs |
| Cancellation requested | Whether the process/backend stopped | Record the request; obtain stop evidence |

### An execution claim can outlive a failed write

The local runner creates `execution/` exclusively before writing the request
inside it. If that write fails with `ENOSPC` and the owner can still publish an
outcome, it records `unresolved`. The directory fences a second submission,
and no elapsed receipt or verified no-launch outcome is available. A digest
mismatch caught during preflight leaves the slot unused and can support a
verified no-launch outcome.
Worked journal example (local Lab record `docs/results/2026/11-21/detached-execution-claim-failure.md`)

## Bounds need a mechanism and a clock

A wall-clock limit compares monotonic elapsed time, `t_now - t_start`, to a
declared allowance. A requested limit is not proof of enforcement: backend
queueing, launch, child processes, output collection, and cleanup need explicit
coverage. Distinguish the job's observed duration from observation delay.

For example, a 500 ms runtime limit can produce a 550 ms attempt
observation after stopping the process and reaping the supervisor. Use
550 ms for an attempt-elapsed budget. Completion time remains unavailable
for a workload that timed out. [Elapsed receipt contract](../specs/local-v1.md#read-the-elapsed-measurement)

Bound output bytes as well as elapsed time. A short command can still produce
unbounded logs, and cancellation of one process handle may not stop descendants.
An adapter should report unsupported capabilities rather than claim stronger
limits or cancellation guarantees than the selected backend provides.

### When the operating system denies a group signal

Suppose a job has a 4 s reservation and its controller reaches the
execution deadline. The operating system can deny the controller's
SIGTERM for the process group. The controller closes its lease and
records the failed signal. The supervisor can observe the lease closing,
and a child wait can observe its eventual exit. The controller still
lacks a terminal receipt for the execution and its teardown.

A detached reader sees an `unresolved` outcome bound to the execution
claim. For a 6 s budget with 250 ms already measured and 4.5 s held
across reservations, available capacity is `6 - 0.25 - 4.5 = 1.25 s`.
The signal denial leaves that calculation in force. Releasing the 4 s
hold would require a verified elapsed receipt or proof that execution
never started. The same execution claim also fences repeat dispatch.
Lab reservation verification (local Lab record `docs/results/2026/11-21/process-group-signal-denial.md`)

## Why a supervisor stays alive

The private supervisor leads a new process group. It starts the workload
and reports its exit over a control pipe. It remains alive until teardown,
so the runner can signal the same group before reaping the supervisor.
The supervisor's exit status records how that lease ended. The workload's
return code comes from its own reported exit. For example, a workload can
return zero while the runner ends the supervisor with SIGKILL.

If the supervisor disappears before reporting a workload exit, the runner
records an unknown workload outcome and signals the reserved group.
Cancellation sends SIGTERM and may escalate to SIGKILL. A same-group
descendant can receive the cancellation. Group membership is the boundary
of the teardown mechanism.

The execution owner also holds a private pipe open while the supervisor
runs. With one writer and no bytes in the pipe, closing the writer makes
the supervisor's read return EOF. The operating system closes the writer
when the owner process dies. The supervisor can then terminate its own
group using its live identity. Any descriptor inherited by another writer
would delay EOF, so the workload receives a separate closed input.
[Pipe semantics](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/pipe.2.html)

## Worked receipt reading

Suppose a process writes `done\n` to its expected output and exits zero.
The receipt carries the observed process success and a five-byte output
digest. Open those verified bytes to establish what the workload produced.
If a different attempt exits zero and creates no result, the same process
status accompanies a `missing` output. An artifact consumer can only
evaluate semantics once it has the output. The
[local example](../../examples/local.py) runs the first case.

## Check lifecycle before charging elapsed use

The workload and the supervisor have separate exit codes. The owner can
observe the workload exit with code zero, then kill the supervisor to
release its process group. That receipt can record workload success and a
negative supervisor exit code at the same time.

Suppose a receipt says the workload succeeded, reports workload code 7,
and gives 80 ms of elapsed time. A digest can identify these exact bytes.
The lifecycle check rejects the contradiction before a consumer can use
the measurement. A genuine workload failure with code 7 can still
settle measured elapsed use. An executable launch failure can also use
elapsed time because the supervisor was started, even though it never
observed a workload PID.

Lab holds capacity while terminal measurement is unavailable. With a
6-second limit, 0.25 seconds observed and 4.5 seconds reserved, the
remaining 1.25 seconds cannot fit a new 3-second reservation. If the
4-second attempt then supplies 0.08 seconds of verified elapsed use, its
hold closes and availability becomes 5.17 seconds. Both a live settlement
and replay of the journal check the same receipt before applying that change.
Lab settlement control (local Lab record `docs/results/2026/11-21/terminal-receipt-consistency.md`)

### Read the evidence for a log cap or deadline

The log cap is shared across both streams. With a 64-byte cap and a
65-byte stdout message, the runner can report 65 bytes observed and
64 saved. Those counts support `output_limit`. A claimed `output_limit`
with 40 observed and 40 saved cannot be explained by the log counts.
If a receipt claims to discard a byte while only 63 bytes were saved
against a 64-byte cap, inspection with the original request also fails.

The drain cutoff flag records that a stream was still open when the
runner stopped reading. Bytes never read cannot contribute to the
observed count. A timeout or cancellation can already be in effect when
extra bytes arrive, so those outcomes can retain evidence of discarded
bytes. For an attempt with a 250 ms deadline, a `timed_out` receipt must
record at least 250,000,000 ns of elapsed time. Receipt-only replay can
check log-count consistency. Detached inspection also has the request
and the retained logs, so it can check the exact deadline and cap.
Local settlement and archive checks (local Lab record `docs/results/2026/11-25/runner-terminal-log-evidence.md`)

### Carry the request into cold replay

A receipt that says `timed_out` at 299,999,999 ns has a well-formed
elapsed count. A request digest identifies the launch that count belongs
to. Retaining the request lets a later reader recover the selected
300 ms deadline, or 300,000,000 ns, and reject the claimed timeout by
one nanosecond. The same request supplies the shared log cap and the
ordered artifact references.

Lab's request-retaining settlement keeps the request and receipt
together. If either check fails, replay cannot apply the settlement.
In a live detached directory, inspection additionally checks the lengths
and digests of the actual saved log files.
Journal walkthrough (local Lab record `docs/results/2026/11-25/request-bound-settlement.md`)

## Local checks

The [tests](../../tests/README.md) exercise the local boundary with
disposable commands.

| Case | Observable proof required |
| --- | --- |
| Success and nonzero exit | Separate attempt identities, exact command/cwd, captured exit and bounded logs |
| Missing executable or invalid cwd | Explicit launch failure; no invented process-completion receipt |
| Cancellation and timeout | Request plus observed termination; declare descendant/cleanup coverage |
| Lost or delayed status | Same attempt remains identifiable; unavailable observations do not trigger a duplicate launch |
| Output limit | Bounded capture and explicit truncation/failure policy |
| Missing or invalid artifact | Execution outcome preserved while output validity remains separate |
| Repeat inspection | Status/log inspection does not launch new work |

## Worked recovery after client loss

Suppose a controller saves a request to square 7 and launches one detached
attempt. The job starts. The controller exits before receiving the result.
At that point, the same attempt's directory may contain a submission and
an owner claim, with no outcome. The right observation is unresolved.
The claim shows that the owner once took responsibility for that directory.

If the execution owner survives, it can later bind the receipt and publish
it. An independent reader can verify an exit code of zero and separately
verify that the output bytes contain 49. Another attempt can exit zero with
the output missing. In both cases the controller's original journal still
shows a missing stage observation. Appending a stage result requires the
controller's own reconciliation policy and authority. [Detached contract](../specs/detached-v1.md)

## Worked recovery after execution-owner loss

Consider two interruption points for that same job. While the worker is
running, an owner crash causes the group lease to end. Release of a
worker-held lock shows the live work stopped. The journal still lacks an
observed exit and must keep the attempt unresolved.

After the inner receipt is published, the missing detached outcome is a
publication gap. A fresh reader with the request, dispatch and independently
observed receipt pins can verify the bytes and publish the missing wrapper.
Two attempts of the same job share the request digest. They each have
their own local attempt ID, which the execution claim binds to the dispatch.
The second attempt's valid receipt fails recovery for the first. After
the wrapper is recovered, the caller can verify the output and separately
reconcile the stage. Lab worked example (local Lab record `experiments/execution_owner_loss/README.md`)

Host restart, remote supervision, and provider billing need their own
observation methods.

## Match artifact observations to the request

The request supplies the expected artifact inventory. A receipt digest pins
the bytes the reader was given, including the producer's recorded inventory.
Matching that digest verifies which receipt the reader saw. The reader can
still find a contradiction by comparing the receipt with the pinned request.

In the square-of-seven fixture the request names `input.json` and its hash.
The worker writes `prepared.json` containing 49. Change only the receipt's
observed input digest and give recovery the altered receipt's actual digest.
The output bytes and retained logs can still verify, and the input claim
still conflicts with the request. Compute Runners rejects the receipt before
publishing a detached outcome. Research Controller stays on hold. Restoring
the genuine receipt lets Research Artifacts verify the output, and the
controller can explicitly continue from verification with one prepare run.

The same comparison checks output completeness and order. An output row
must record observed bytes, absence, or an observation error for each
requested path. For example, `missing` describes an attempted observation
of a named output. An omitted row gives the reader no observation for that
path. Artifact retention and later content verification belong to the caller.
Lab verification (local Lab record `docs/results/2026/11-21/detached-artifact-observations.md`)
