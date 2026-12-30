# Local execution contract v1

Last updated: 2026-11-21

The standard-library Python 3.11+ API is `submit(request, destination)`.
It uses an on-disk source package on POSIX. The caller supplies a trusted
local workload and an explicitly selected new attempt directory.
The foreground command waits and prints the same terminal JSON as the
saved receipt:

```sh
PYTHONPATH=src python3 -B -m compute_runners REQUEST.json --attempt-dir NEW_DIRECTORY
```

To bind submission to a previously selected request, pass
`--request-sha256 EXPECTED_DIGEST` or call
`submit(request, destination, expected_request_sha256=EXPECTED_DIGEST)`.
`compute_runners.request_digest(request)` derives the digest from the
validated canonical JSON, including its final newline. A mismatching pin
fails before artifact preflight, directory creation or process launch.
The runner uses the same private request snapshot for artifact checks,
execution and its saved request and receipt.

## Request and artifact inputs

The request schema is `compute-runners.local-request/v1` with these fields:

| Field | Meaning |
| --- | --- |
| `job_id` | Caller-supplied job identity |
| `argv` | Explicit argument list with an absolute executable |
| `cwd` | Absolute working directory |
| `inputs` | Up to 16 `{"path": "...", "sha256": "..."}` references |
| `outputs` | Up to 16 expected relative file paths |
| `timeout_ms` | Elapsed execution allowance, 10–60,000 ms |
| `grace_ms` | Interval before forced termination, 0–1,000 ms |
| `max_log_bytes` | Combined stdout/stderr storage limit, 0–1,048,576 bytes |

The subprocess receives the argument vector directly with an empty
environment mapping and closed input. Artifact paths are relative to the
explicit working directory. Each observed file is regular and at most
4 MiB. Input digests are checked before launch. Keep the chosen inputs and
their parent directories stable during execution. Expected output paths
must be absent before submission. The workload owns the contents of files
it produces and runs with the caller's local permissions.

## Observation and control

The destination is exclusive. It contains `request.json`, two bounded
log files and the terminal `receipt.json`. Reusing the destination fails
before another launch. A different destination starts a new attempt with a
new ID, even when the job ID matches.

`status()` returns the current snapshot. `wait(timeout)` waits for
publication and raises `TimeoutError` if that observation times out.
`cancel()` records a cancellation request while the attempt is starting
or running. A completion already observed can win that race. Use
`wait()` to obtain the terminal state.

The receipt records the request digest, workload PID when observed,
workload exit code when observed, elapsed time, log digests and byte counts,
group signals, and output observations. The supervisor's exit code is
separate. It owns the process group until teardown and is reaped by the
runner. Group signals cover workload processes in that group. Descendants
can leave the group, so this mechanism cannot contain jobs that detach.
The receipt flags a timed-out log drain. The [detached entry point](detached-v1.md)
uses a separate process to keep the v1 execution owner available after its
submitting client exits.

The execution owner holds the supervisor's private stdin pipe open until it
reaps the supervisor. The workload receives its own closed input. If the
owner exits first, the supervisor observes end-of-file and terminates its own
live process group. The behavior covers members that stay in the group.

A process-group signal can fail with a permission error. The owner stops
signaling, closes its lease and waits up to one second to reap its child.
If that wait elapses, a background reaper waits for the same child while
the attempt returns its controller error. The status snapshot carries
`controller_error` with reason `process_group_signal_denied`, the signal
name and the OS error number. The snapshot stays `unknown`, with
`receipt_published: false`. `wait()` raises `RuntimeError` with the
denied signal in its diagnostic.
[Worked lifecycle example](../references/theory.md#when-the-operating-system-denies-a-group-signal)

Terminal states include `succeeded`, `failed`, `launch_failed`,
`cancelled`, `timed_out`, `output_limit` and `unknown`. The stored log
prefix respects the shared byte cap. Output rows report `observed` with
digest and length, `missing` or `unavailable`. Process status and output
semantics are independent. The CLI returns zero for `succeeded`, one for
other terminal outcomes and two for request or controller errors.

The receipt records one input observation per requested input, in request
order, with `path`, `sha256` and integer `bytes`. Output rows follow the
requested output order. Each contains `path` and `status`. An observed row
adds `sha256` and integer `bytes`. An unavailable row adds the exception
type in `error`. A missing row has just the path and status.
[Detached receipt checks](detached-v1.md#recover-a-retained-receipt)

See [the execution model](../references/theory.md) for the rationale and
the [known-answer example](../../examples/local.py) for an actual job.

## Read the elapsed measurement

`compute_runners.measurement.elapsed_observation(receipt_bytes, ...)`
uses the expected SHA-256 of both the receipt and request. It verifies
canonical receipt bytes and returns the exact elapsed nanoseconds with
boundary `compute-runners.local-attempt-elapsed/v1`, the runner status
and the job and attempt identifiers.

The receipt must agree with its workload observations. An observed
execution has a positive workload PID. A recorded workload exit code
requires that observation. Success requires code zero and observed
failure requires a nonzero code. A launch failure records an error with
no workload PID or exit code. Cancellation requires the recorded request
to cancel. Timeout, output-limit and unknown outcomes can retain partial
lifecycle observations. The supervisor exit code is recorded separately.
The terminal log counts must cover stdout and stderr. An `output_limit`
receipt requires at least one observed byte omitted from the retained
prefix. Ordinary success, workload failure and launch failure require
all observed bytes to have been saved. Cancellation, timeout and unknown
outcomes may have been decided before the runner discarded later bytes.
[Worked receipt example](../references/theory.md#check-lifecycle-before-charging-elapsed-use)

Pass the exact saved request as `request=...` to verify its digest and
replay request-dependent checks. The timer for a `timed_out` receipt must
reach that request's deadline. The saved log totals must fit the shared
cap, and any recorded discard must have exhausted it. The input and
output inventory must also match the request. This replay uses the log
and artifact observations recorded in the receipt.
[Request and receipt example](../references/theory.md#carry-the-request-into-cold-replay)

The timer starts in the attempt's execution thread before supervisor
launch. It includes setup, program execution, bounded log draining and
the supervisor wait. Input verification precedes this timer. Output
hashing and terminal receipt publication follow it. A timeout may exceed
the configured runtime limit because the measured interval includes
teardown. CPU usage, GPU allocation and invoices use different meters.
