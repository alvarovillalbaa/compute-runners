"""Project elapsed time from one explicitly pinned local terminal receipt."""

from hashlib import sha256
import json
import re

from .local import _ARTIFACT_LIMIT, _NS_PER_MS, _RECEIPT, _snapshot_request, json_bytes


BOUNDARY = "compute-runners.local-attempt-elapsed/v1"
_TERMINAL = ("succeeded", "failed", "launch_failed", "cancelled", "timed_out", "output_limit", "unknown")
_LIFECYCLE_FIELDS = {"workload_pid", "execution_observed", "returncode", "supervisor_returncode",
                     "launch_error", "cancel_requested"}
_OUTPUT_FIELDS = {
    "observed": {"path", "status", "bytes", "sha256"},
    "missing": {"path", "status"},
    "unavailable": {"path", "status", "error"},
}


def _hex(value, size):
    return type(value) is str and len(value) == size and re.fullmatch("[0-9a-f]+", value) is not None


def _check_terminal_logs(receipt):
    logs = receipt.get("logs")
    if type(logs) is not dict or logs.keys() != {"stdout", "stderr"}:
        raise ValueError("invalid retained execution log inventory")
    if type(receipt.get("log_read_cutoff")) is not bool:
        raise ValueError("invalid retained execution log cutoff flag")
    dropped = False
    for name, log in logs.items():
        if (type(log) is not dict or log.keys() != {"sha256", "bytes_saved", "bytes_observed"}
                or not _hex(log["sha256"], 64)
                or type(log["bytes_saved"]) is not int or type(log["bytes_observed"]) is not int
                or not 0 <= log["bytes_saved"] <= log["bytes_observed"]):
            raise ValueError(f"invalid retained {name} log metadata")
        dropped |= log["bytes_saved"] < log["bytes_observed"]
    status = receipt["status"]
    if (status == "output_limit" and not dropped) or (status in ("succeeded", "failed", "launch_failed") and dropped):
        raise ValueError("local receipt terminal status contradicts the retained log counts")


def _check_terminal_elapsed(receipt):
    elapsed, status = receipt.get("elapsed_ns"), receipt.get("status")
    job, attempt = receipt.get("job_id"), receipt.get("attempt_id")
    if (type(elapsed) is not int or not 0 <= elapsed < 2**63 or status not in _TERMINAL
            or type(job) is not str or not job.strip() or not _hex(attempt, 32)):
        raise ValueError("local receipt has no valid terminal elapsed observation")
    if not _LIFECYCLE_FIELDS <= receipt.keys():
        raise ValueError("local receipt lifecycle fields are missing")

    pid, observed = receipt["workload_pid"], receipt["execution_observed"]
    code, launch_error = receipt["returncode"], receipt["launch_error"]
    cancel_requested = receipt["cancel_requested"]
    if ((pid is not None and (type(pid) is not int or pid <= 0))
            or type(observed) is not bool or observed != (pid is not None)
            or (code is not None and (type(code) is not int or not observed))
            or type(receipt["supervisor_returncode"]) is not int or type(cancel_requested) is not bool):
        raise ValueError("local receipt lifecycle observation fields disagree")
    if launch_error is not None and (
            observed or type(launch_error) is not dict or launch_error.keys() != {"error", "errno"}
            or type(launch_error["error"]) is not str or not launch_error["error"].strip()
            or (launch_error["errno"] is not None and type(launch_error["errno"]) is not int)):
        raise ValueError("local receipt lifecycle launch error differs from the observed execution")

    if ((status in ("succeeded", "failed") and (code is None or (status == "succeeded") != (code == 0)))
            or (status == "launch_failed" and launch_error is None)
            or (status == "cancelled" and not cancel_requested)):
        raise ValueError("local receipt lifecycle contradicts its terminal status")
    _check_terminal_logs(receipt)


def _valid_artifact_size(size):
    return type(size) is int and 0 <= size <= _ARTIFACT_LIMIT


def _check_artifacts(receipt, request):
    inputs, outputs = receipt.get("inputs"), receipt.get("outputs")
    if type(inputs) is not list or len(inputs) != len(request["inputs"]):
        raise ValueError("retained input inventory differs from the request")
    if type(outputs) is not list or len(outputs) != len(request["outputs"]):
        raise ValueError("retained output inventory differs from the request")
    for row, expected in zip(inputs, request["inputs"], strict=True):
        if (type(row) is not dict or row.keys() != {"path", "sha256", "bytes"}
                or row["path"] != expected["path"] or row["sha256"] != expected["sha256"]
                or not _valid_artifact_size(row["bytes"])):
            raise ValueError("retained input observation has an invalid path, digest or size")
    for row, path in zip(outputs, request["outputs"], strict=True):
        status = row.get("status") if type(row) is dict else None
        if type(status) is not str or row.keys() != _OUTPUT_FIELDS.get(status) or row["path"] != path:
            raise ValueError("retained output observation differs from the requested path or receipt shape")
        if status == "observed" and (not _hex(row["sha256"], 64) or not _valid_artifact_size(row["bytes"])):
            raise ValueError("retained output observation has an invalid digest or size")
        if status == "unavailable" and (type(row["error"]) is not str or not row["error"].isidentifier()):
            raise ValueError("retained output observation has an invalid error name")


def _check_request_evidence(receipt, request):
    if receipt["job_id"] != request["job_id"]:
        raise ValueError("retained receipt job differs from the request")
    if receipt["status"] == "timed_out" and receipt["elapsed_ns"] < request["timeout_ms"] * _NS_PER_MS:
        raise ValueError("retained receipt elapsed time precedes the request deadline")
    _check_artifacts(receipt, request)
    logs = receipt["logs"].values()
    cap = request["max_log_bytes"]
    total = sum(log["bytes_saved"] for log in logs)
    if total > cap:
        raise ValueError("retained logs exceed the request limit")
    if total < cap and any(log["bytes_saved"] < log["bytes_observed"] for log in logs):
        raise ValueError("retained receipt discarded log bytes before reaching the request cap")


def elapsed_observation(receipt_bytes, *, expected_receipt_sha256, expected_request_sha256, request=None):
    """Verify raw bytes and return the request-bound, wall-clock elapsed observation."""
    if (type(receipt_bytes) is not bytes or len(receipt_bytes) > 1024 * 1024
            or not _hex(expected_receipt_sha256, 64)
            or sha256(receipt_bytes).hexdigest() != expected_receipt_sha256):
        raise ValueError("local receipt bytes differ from the expected SHA-256 or size bound")
    if not _hex(expected_request_sha256, 64):
        raise ValueError("expected request identity must be a lowercase SHA-256")
    try:
        receipt = json.loads(receipt_bytes)
        if type(receipt) is not dict or json_bytes(receipt) != receipt_bytes:
            raise ValueError("expected one canonical terminal receipt")
    except (ValueError, RecursionError) as error:
        raise ValueError("expected one canonical terminal receipt") from error
    if receipt.get("schema") != _RECEIPT or receipt.get("request_sha256") != expected_request_sha256:
        raise ValueError("local receipt belongs to a different request")
    _check_terminal_elapsed(receipt)
    if request is not None:
        frozen, _, _ = _snapshot_request(request, expected_request_sha256)
        _check_request_evidence(receipt, frozen)
    return {"attempt_id": receipt["attempt_id"], "job_id": receipt["job_id"], "request_sha256": expected_request_sha256,
            "receipt_sha256": expected_receipt_sha256, "measurement": {"unit": "ns", "boundary": BOUNDARY},
            "elapsed_ns": receipt["elapsed_ns"], "runner_status": receipt["status"]}
