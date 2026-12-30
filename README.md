# compute-runners

<!-- project-family:start -->
> **Project family:** [AI Research Lab](https://github.com/alvarovillalbaa#ai-research-lab) · **Area:** Compute execution
<!-- project-family:end -->

Last updated: 2026-12-30

Execute an explicit job on a chosen backend, independently of how it was scheduled.

**Status:** The local runner executes explicit POSIX commands and records
bounded logs, lifecycle and artifact observations. The [AWS Batch adapter](docs/specs/aws-batch-v1.md)
accepts a caller-configured client for an existing queue. Its checks used
offline SDK fixtures. Other cluster adapters remain planned.

## Compute packages and 2027 delivery

The root runner and the two packages are independent Python distributions. Run each command from this root. Both packages accept local fixtures and require Python 3.11+.

| Path | Responsibility | Offline source check |
| --- | --- | --- |
| [compute-economics](packages/compute-economics/README.md) | Estimate GPU-hours and USD under explicit assumptions | `(cd packages/compute-economics && PYTHONPATH=src python3 -B -m unittest discover -s tests)` |
| [compute-planner](packages/compute-planner/README.md) | Rank jobs or suggest providers from input values | `(cd packages/compute-planner && PYTHONPATH=src python3 -B -m unittest discover -s tests)` |

Run `PYTHONPATH=src python3 -S -B -m unittest discover -s tests -v` here to check each source root separately, then replay an estimate through three scheduling policies. See the [migration checks](docs/roadmap/2027.md#c01-migration-and-acceptance) for the separate installation and cutover steps.

For installation select `./packages/compute-economics` or `./packages/compute-planner` explicitly. Select the root for the local runner. The original source URLs inside imported package metadata identify the previous homes. Use this checkout and the package paths above for changes. Neither package depends on the other or submits jobs.

[2027 implementation plan](docs/roadmap/2027.md) · [Import revisions and original pull requests](docs/roadmap/imports.json)

The import records preserve the main tree and the later documentation review tree. The latter is the proposed package snapshot. Compare its Git tree ID with `git rev-parse HEAD:packages/NAME` at the migration revision. History and old revision links remain in the original repository. Review any later changes there before retiring its write path.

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
Build and verify a local wheel (local Lab record `docs/references/local-wheel-verification.md`)

## Ownership

Local/cluster/provider execution adapters, lifecycle status, cancellation, logs, and execution receipts.

Outside the execution adapter: Provider ranking, research priorities, model algorithms, endpoint serving policy, or evaluation engines.

## Compose

Use independently, or register a pinned version in [Lab](https://github.com/alvarovillalbaa/ai-lab). A dependency on Lab is never required. Libraries connect through declared dependencies or explicit artifact/job interfaces.

[Specification and next work](docs/specs/README.md) · [Extraction provenance](docs/provenance/lab-provenance.json)

MIT applies to the code and authored documentation in this repository. External datasets, model weights, provider services, and third-party projects retain their own terms.

[References](REFERENCES.md) · [Sources](SOURCES.md) · [Evidence limits](GAPS.md)
