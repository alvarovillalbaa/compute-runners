"""Explicit submission to one existing AWS Batch queue and job definition."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic, sleep, time_ns
from uuid import uuid4

_STATES = ("SUBMITTED", "PENDING", "RUNNABLE", "STARTING", "RUNNING", "SUCCEEDED", "FAILED")
_ARN = r"arn:aws:batch:([a-z0-9-]+):([0-9]{12}):"
_NAME = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}"


def _bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def request_digest(request):
    """Pin both the actual invocation and the caller's access and retention decisions."""
    if type(request) is not dict or set(request) != {
            "schema", "name", "queue", "definition", "command", "timeout_seconds",
            "access_sha256", "retention_sha256", "reserved_microusd", "budget_microusd"
    } or request["schema"] != "compute-runners.aws-batch/v1":
        raise ValueError("invalid AWS Batch request")
    for key in ("access_sha256", "retention_sha256", "name", "queue", "definition"):
        if type(request[key]) is not str:
            raise ValueError(f"invalid {key}")
    queue = re.fullmatch(_ARN + "job-queue/" + _NAME, request["queue"])
    definition = re.fullmatch(_ARN + "job-definition/" + _NAME + r":[1-9][0-9]*", request["definition"])
    if not queue or not definition or queue.groups() != definition.groups():
        raise ValueError("pin a queue and revisioned definition in the same region and account")
    if not re.fullmatch(_NAME, request["name"]) or any(
            not re.fullmatch("[a-f0-9]{64}", request[k]) for k in ("access_sha256", "retention_sha256")):
        raise ValueError("invalid job name or missing access and retention evidence")
    if (type(request["command"]) is not list or not request["command"] or
            any(type(arg) is not str or not arg or "\x00" in arg for arg in request["command"])
            or len(_bytes(request)) > 16384):
        raise ValueError("expected a bounded argument list")
    for key in ("timeout_seconds", "reserved_microusd", "budget_microusd"):
        if type(request[key]) is not int or request[key] <= 0:
            raise ValueError(f"expected a positive {key}")
    if not 60 <= request["timeout_seconds"] <= 86400:
        raise ValueError("timeout must be between 60 and 86400 seconds")
    if request["reserved_microusd"] > request["budget_microusd"]:
        raise ValueError("reservation exceeds budget")
    return sha256(_bytes(request)).hexdigest()


def _write(directory, name, value):
    with (directory / name).open("xb") as file:
        file.write(_bytes(value))
        file.flush()
        os.fsync(file.fileno())
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _client(client, request):
    if (client.meta.region_name != request["queue"].split(":")[3]
            or client.meta.config.retries.get("total_max_attempts") != 1):
        raise ValueError("provide a matching region and disable automatic client retries")


def submit(client, request, destination, *, expected_request_sha256):
    """Claim the attempt before the sole SubmitJob call. Never replay a lost response."""
    request = json.loads(_bytes(request))
    digest = request_digest(request)
    if digest != expected_request_sha256:
        raise ValueError("AWS Batch request pin mismatch")
    _client(client, request)
    directory = Path(destination).absolute()
    directory.mkdir(mode=0o700)
    _write(directory, "request.json", request)
    # A missing acknowledgement after this point must be reconciled externally.
    _write(directory, "dispatch.json", {"request_sha256": digest, "at_ns": time_ns(), "state": "unknown"})
    reply = client.submit_job(jobName=request["name"], jobQueue=request["queue"],
                              jobDefinition=request["definition"],
                              containerOverrides={"command": request["command"]},
                              timeout={"attemptDurationSeconds": request["timeout_seconds"]},
                              retryStrategy={"attempts": 1})
    if (reply.get("jobName") != request["name"] or type(reply.get("jobId")) is not str
            or not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", reply["jobId"])):
        raise ValueError("unknown submission outcome")
    _write(directory, "submitted.json", {"request_sha256": digest, "job_id": reply["jobId"]})
    return Attempt(client, directory, request, reply["jobId"])


def reconnect(client, destination, *, expected_request_sha256, expected_job_id):
    """A later process supplies both retained identities. Never submit on readback."""
    directory = Path(destination).absolute()
    request = json.loads((directory / "request.json").read_bytes())
    if request_digest(request) != expected_request_sha256:
        raise ValueError("AWS Batch request pin mismatch")
    _client(client, request)
    receipt = {"request_sha256": expected_request_sha256, "job_id": expected_job_id}
    if _bytes(receipt) != (directory / "submitted.json").read_bytes():
        raise ValueError("submitted job pin mismatch")
    return Attempt(client, directory, request, expected_job_id)


class Attempt:
    def __init__(self, client, directory, request, job_id):
        self._client, self._directory, self._request = client, directory, request
        self.job_id = job_id

    def _record(self, state, **fields):
        record = {"schema": "compute-runners.aws-observation/v1", "at_ns": time_ns(),
                  "job_id": self.job_id, "request_sha256": request_digest(self._request),
                  "state": state, "billed_microusd": None, **fields}
        _write(self._directory, f"event-{record['at_ns']}-{uuid4().hex}.json", record)
        return record

    def status(self):
        jobs = self._client.describe_jobs(jobs=[self.job_id]).get("jobs")
        if not jobs:
            return self._record("unknown")
        job = jobs[0]
        if (len(jobs) != 1 or job.get("jobId") != self.job_id or job.get("jobName") != self._request["name"]
                or job.get("jobQueue") != self._request["queue"]
                or job.get("jobDefinition") != self._request["definition"]
                or job.get("status") not in _STATES):
            raise ValueError("mismatched AWS Batch observation")
        container = job.get("container", {})
        return self._record(job["status"], log_stream=container.get("logStreamName"),
                            exit_code=container.get("exitCode"), started_ms=job.get("startedAt"),
                            stopped_ms=job.get("stoppedAt"))

    def wait(self, *, timeout_seconds, poll_seconds=5):
        if any(type(n) is not int or n < 1 for n in (timeout_seconds, poll_seconds)):
            raise ValueError("use positive integer seconds")
        deadline = monotonic() + timeout_seconds
        while monotonic() < deadline:
            row = self.status()
            if row["state"] in ("SUCCEEDED", "FAILED"):
                return row
            sleep(max(0, min(poll_seconds, deadline - monotonic())))
        raise TimeoutError("observation expired, retain the same AWS Batch job ID")

    def cancel(self):
        current = self.status()
        if current["state"] in ("SUCCEEDED", "FAILED", "unknown"):
            return current
        self._record("termination_requested")
        self._client.terminate_job(jobId=self.job_id, reason="Cancelled by execution owner")
        return self._record("termination_acknowledged")
