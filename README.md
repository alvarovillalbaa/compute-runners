# compute-runners

Last updated: 2026-12-26

Execute an explicit job on a chosen backend, independently of how it was scheduled.

**Status:** The local runner executes explicit POSIX commands and records
bounded logs, lifecycle and artifact observations. The [AWS Batch adapter](docs/specs/aws-batch-v1.md)
accepts a caller-configured client for an existing queue. Its checks used
offline SDK fixtures. Other cluster adapters remain planned.

## Independent use

Run the authored example on Python 3.11+:

```sh
PYTHONPATH=src python3 -B examples/local.py
```

It creates a fresh attempt, waits for the process, observes the output file
and checks its contents. The [local contract](docs/specs/local-v1.md) shows
the CLI and receipt fields. The [theory note](docs/references/theory.md)
explains observation timeouts and process-group teardown. Use the
[test guide](tests/README.md) to replay the lifecycle checks.
Both submit entry points can require the digest of a previously selected
request before starting a process.
[Request precondition](docs/references/theory.md#bind-the-request-before-launch)

Use the [detached runner](docs/specs/detached-v1.md) when a local client may
exit before the execution owner finishes. A later process can verify the
saved receipt and retained logs by request digest.
If the execution owner stops after writing a receipt, a reader with independent
pins can [publish the missing outcome](docs/specs/detached-v1.md#recover-a-retained-receipt).

## Local wheel

The wheel provides `compute-runners` for foreground execution and
`compute-runners-detached` for detached execution and receipt verification.
Both run on Python 3.11 or later with the standard library.
[Build and verify a local wheel](../lab/docs/references/local-wheel-verification.md)

## Ownership

Local/cluster/provider execution adapters, lifecycle status, cancellation, logs, and execution receipts.

Outside this component: Provider ranking, research priorities, model algorithms, endpoint serving policy, or evaluation engines.

## Compose

Use independently, or register a pinned version in [Lab](https://github.com/alvarovillalbaa/lab). A dependency on Lab is never required. Libraries connect through declared dependencies or explicit artifact/job interfaces.

[Specification and next work](docs/specs/README.md) · [Extraction provenance](docs/sources/lab-provenance.json)

MIT applies to the code and authored documentation in this repository. External datasets, model weights, provider services, and third-party projects retain their own terms.
