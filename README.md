# compute-runners

<!-- project-family:start -->
> **Project family:** [AI Research Lab](https://github.com/alvarovillalbaa#ai-research-lab) · **Area:** Compute execution
<!-- project-family:end -->

Last updated: 2026-11-10

Execute an explicit job on a chosen backend, independently of how it was scheduled.

**Status: planned.** This repository currently contains specifications and an implementation backlog. It has no executable engine or installable package.

## Independent use

Read [the component specification](docs/specs/README.md) and choose its first bounded implementation task. No runtime dependency or installation is required to use the specification.

## Ownership

Local/cluster/provider execution adapters, lifecycle status, cancellation, logs, and execution receipts.

Outside this component: Provider ranking, research priorities, model algorithms, endpoint serving policy, or evaluation engines.

## Compose

Use independently, or register a pinned version in [Lab](https://github.com/alvarovillalbaa/lab). A dependency on Lab is never required. Libraries connect through declared dependencies or explicit artifact/job interfaces.

[Specification and next work](docs/specs/README.md) · [Extraction provenance](docs/provenance/lab-provenance.json)

MIT applies to the code and authored documentation in this repository. External datasets, model weights, provider services, and third-party projects retain their own terms.

[References](REFERENCES.md) · [Sources](SOURCES.md) · [Evidence limits](GAPS.md)
