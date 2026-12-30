# AWS Batch for an existing queue

Last updated: 2026-12-26

This opt-in Python adapter takes a preconfigured Boto3-compatible client.
It creates no infrastructure and imports no SDK. Operators must first select
and authorize the account, queue, execution role, image, inputs, retention,
cost reservation and spending controls. Use the same region as the queue,
bounded client connect/read timeouts and a client configured with
`retries={"total_max_attempts": 1}`. Never include secrets in commands.

```python
from compute_runners import aws_batch

request = {
    "schema": "compute-runners.aws-batch/v1",
    "name": job_name, "command": argv, "queue": queue_arn,
    "definition": revisioned_definition_arn, "timeout_seconds": 600,
    "access_sha256": access_record_pin, "retention_sha256": retention_record_pin,
    "reserved_microusd": reserved, "budget_microusd": approved_limit,
}
review_pin = aws_batch.request_digest(request)
```

Deriving the digest is offline. Retain the approved digest independently.
Only after approval, call
`aws_batch.submit(client, request, new_directory, expected_request_sha256=approved_pin)`.
The adapter accepts standard AWS partition ARNs with matching region and
account, a numbered definition revision, a 60–86,400 second execution
timeout and one attempt. The caller supplies an existing single-container
job definition compatible with command overrides. Both money fields must be
positive integers in millionths of a dollar. The reservation must fit the
per-request allowance. The caller owns aggregate reservations, actual charges
and provider-side enforcement. Hashes identify the access and retention
records without assessing their contents.

## Observe or recover

Save the returned handle's `job_id`. Use `status()`, `wait(timeout_seconds=30)`
and `cancel()`. The polling timeout is checked between requests. A missing job
observation stays unknown. The adapter verifies the job, queue and definition
before requesting termination. A termination acknowledgement is intermediate.
Check the subsequent terminal state. Observations include the available log
stream name, exit code and timestamps. Billing stays unknown.

For a new process, call `aws_batch.reconnect(client, directory,
expected_request_sha256=approved_pin, expected_job_id=job_id)`. The request
and dispatch marker precede the submission call. Reusing the directory fails.
If submission is uncertain and no matching acknowledgement exists, reconcile
with the provider before any further action. A different directory or another
host cannot prevent duplicates. Retain the original directory.

Offline tests cover request binding, interruption, cancellation and readback.
Real permissions, scheduling, billing, outputs and retention remain unverified.
See the provider's [submission](https://docs.aws.amazon.com/batch/latest/APIReference/API_SubmitJob.html),
[job description](https://docs.aws.amazon.com/batch/latest/APIReference/API_DescribeJobs.html)
and [termination](https://docs.aws.amazon.com/batch/latest/APIReference/API_TerminateJob.html) contracts.
