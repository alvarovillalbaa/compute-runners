# compute-runners specification

Last updated: 2026-12-26

The [local v1 contract](local-v1.md) covers explicit POSIX execution.
The [detached v1 contract](detached-v1.md) adds a separate execution owner
and receipt readback after client loss. The [AWS Batch contract](aws-batch-v1.md)
covers a caller-selected queue, job definition and budget reservation.

## Responsibility

Local/cluster/provider execution adapters, lifecycle status, cancellation, logs, and execution receipts.

## First next work

- [x] Implement a local command runner with explicit working directory, inputs, outputs, and cancellation.
- [x] Define submit, status, cancel, wait and bounded log observations.
- [x] Keep local execution and receipt publication available after client loss.
- [x] Observe owner loss through a live supervisor pipe and explicitly recover a pinned receipt when publication was interrupted.
- [x] Add an adapter requiring explicit access, budget and retention decisions.
- [ ] Verify a live job only with an authorized account, queue, allowance and retention policy.

## Interfaces and composition

A caller supplies the execution request and a new attempt destination.
The planner can supply an ordered candidate list. The caller selects a
job and supplies its executable, bounds and artifact references before
submission.

[Inherited blueprint](blueprint.md) preserves the relevant original design sections. Provider claims, dates, estimates, and unimplemented features there are historical requirements, not new measurements.

## Acceptance

The first implementation must install/run independently, declare dependencies, include a useful example and focused behavior checks, and record remaining limitations. Do not mark this project implemented solely because the documentation exists.
