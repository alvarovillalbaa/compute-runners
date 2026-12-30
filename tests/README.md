# Local execution tests

Last updated: 2026-11-21

Run the T2 suite from the checkout:

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```

The tests launch real authored local commands in task-owned temporary
directories. They cover input and log hashes, output presence, working
directory and executable errors, duplicate submissions, workload deadlines,
observation timeout, cancellation, same-group descendants, lost supervisor
observation and CLI receipt publication.
Pinned submission checks reject a drifted request before input access or
owner launch. A mutable-request test verifies that artifact preflight and
the executed command use the same snapshot.

The detached tests add submitter exit before output, independent CLI
readback and cancellation, competing submissions, prelaunch cancellation,
and request, receipt and log verification. A retained inner receipt with a
missing detached outcome remains unresolved.
Inspection and waiting reject a no-launch outcome when the execution slot
is occupied or a required cancellation marker is missing.

The recovery tests kill the owned execution process while both a workload and
a same-group descendant hold locks. They verify release of both locks and the
absence of a terminal receipt. Separate tests cover concurrent receipt
recovery, wrong pins, corrupt logs, missing claims, and a valid receipt from a
different execution of the same request.

One test changes eleven parts of a real receipt's artifact inventory.
Both normal readback and explicit recovery reject the altered records
after their digests are updated. The genuine receipt retains independent
observed, missing and unavailable output rows. It can be read after the
original artifact files have been removed.
[Recovery and readback theory](../docs/references/theory.md#match-artifact-observations-to-the-request)

The elapsed projection tests read the actual receipt and verify both
byte pins, the terminal status and nonnegative integer nanoseconds.
They also preserve the distinction between a process that exited zero
and an expected output that never appeared.

Lifecycle tests change a successful workload's exit code and separately
exercise malformed flags, PID claims and launch errors. Both detached
inspection and explicit recovery reject the altered receipt. Real
workload failure and executable launch failure retain their measured use.
Lifecycle verification (local Lab record `docs/results/2026/11-21/terminal-receipt-consistency.md`)

The permission controls inject denial at the owner's group-signal
boundary. They check both the deadline and cleanup paths, lease closure
before waiting, bounded observation, and eventual reaping of the same
child. Lab reads the detached outcome and checks that its reservation
stays pending. These controls run without host process-group privileges.
Signal-denial verification (local Lab record `docs/results/2026/11-21/process-group-signal-denial.md`)
