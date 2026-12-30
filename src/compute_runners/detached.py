"""Local attempt observation independent of the process that requested execution."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

from .local import (
    _GROUP_SIGNAL_DENIED, _RECEIPT, _GroupSignalDenied, _file_identity, _snapshot_request,
    json_bytes, request_digest, submit,
)
from .measurement import _check_request_evidence, _check_terminal_elapsed

_SUBMISSION = "compute-runners.detached-submission/v1"
_EXECUTION = "compute-runners.detached-execution/v1"
_OUTCOME = "compute-runners.detached-outcome/v1"
_OBSERVATION = "compute-runners.detached-observation/v1"
_IDENTITY = {"dispatch_id", "request_sha256"}
_MAX_RECORD = 2 * 1024 * 1024  # A v1 argv encoded with ASCII JSON escapes can exceed 1 MiB.
_PERIOD = 0.05
_NO_LAUNCH = ("owner_spawn_failed", "execution_rejected", "cancelled_before_execution")
_OUTCOME_FIELDS = _IDENTITY | {"schema", "status", "reason", "receipt_sha256"}


def _sha(raw):
    return sha256(raw).hexdigest()


def _hex(value, digits):
    return type(value) is str and len(value) == digits and re.fullmatch("[0-9a-f]+", value) is not None


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".detached-") as handle:
        handle.write(json_bytes(record))
        handle.flush()
        os.fsync(handle.fileno())
        os.link(handle.name, path)
    _sync_directory(path.parent)


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f"expected a regular record: {path.name}")
        raw = handle.read(_MAX_RECORD + 1)
    if len(raw) > _MAX_RECORD:
        raise ValueError(f"oversized record: {path.name}")
    try:
        value = json.loads(raw)
        if type(value) is not dict or json_bytes(value) != raw:
            raise ValueError("expected canonical JSON object")
    except (ValueError, RecursionError) as error:
        raise ValueError(f"invalid record: {path.name}") from error
    return value


def _submission(root, expected):
    if not _hex(expected, 64):
        raise ValueError("expected_request_sha256 must be a lowercase SHA-256")
    if not root.is_dir():
        raise FileNotFoundError(root)
    record = _read(root / "submission.json")
    if record is not None and (record.keys() != _IDENTITY | {"schema", "request"} or record["schema"] != _SUBMISSION
                               or not _hex(record["dispatch_id"], 32) or record["request_sha256"] != expected
                               or request_digest(record["request"]) != expected):
        raise ValueError("detached submission does not match the expected request")
    return record


def _identity(record):
    return {key: record[key] for key in _IDENTITY}


def _marker(root, name, identity):
    marker = _read(root / name)
    if marker is not None and marker != identity:
        raise ValueError(f"{name} does not match the detached submission")
    return marker is not None


def _execution_id(root, identity):
    record = _read(root / "execution-claim.json")
    if record is None:
        return None
    if (record.keys() != _IDENTITY | {"schema", "attempt_id"} or record["schema"] != _EXECUTION
            or _identity(record) != identity or not _hex(record["attempt_id"], 32)):
        raise ValueError("execution claim does not match the detached submission")
    return record["attempt_id"]


def _outcome(root, identity, status, reason=None, receipt_sha256=None):
    path = root / "outcome.json"
    record = {"schema": _OUTCOME, **identity, "status": status,
              "reason": reason, "receipt_sha256": receipt_sha256}
    try:
        _publish(path, record)
    except FileExistsError:
        if _read(path) != record:
            raise ValueError("detached outcome conflicts with the recorded outcome") from None
        _sync_directory(root)


def submit_detached(request, destination, *, expected_request_sha256=None):
    """Claim one new directory and launch the separate local execution owner."""
    if os.name != "posix":
        raise NotImplementedError("detached local execution requires POSIX")
    request, _, fingerprint = _snapshot_request(request, expected_request_sha256)
    root = Path(destination).absolute()
    root.mkdir(mode=0o700)
    _sync_directory(root.parent)
    submission = {"schema": _SUBMISSION, "dispatch_id": uuid4().hex,
                  "request_sha256": fingerprint, "request": request}
    _publish(root / "submission.json", submission)
    bootstrap = ("import sys; sys.path.insert(0, sys.argv[1]); "
                 "from compute_runners.detached import _own_attempt; _own_attempt(*sys.argv[2:])")
    try:
        owner = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", bootstrap, str(Path(__file__).resolve().parents[1]),
             str(root), submission["request_sha256"], submission["dispatch_id"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={}, start_new_session=True,
        )
    except OSError:
        _outcome(root, _identity(submission), "not_started", "owner_spawn_failed")
        raise
    Thread(target=owner.wait, name="detached-attempt-reaper", daemon=True).start()
    return submission


def _own_attempt(directory, expected, dispatch_id):
    root = Path(directory)
    record = _submission(root, expected)
    if record is None or record["dispatch_id"] != dispatch_id:
        raise ValueError("execution owner lacks the exact detached submission")
    identity = _identity(record)
    _publish(root / "owner.json", identity)
    if _marker(root, "cancel.json", identity):
        _outcome(root, identity, "not_started", "cancelled_before_execution")
        return
    try:
        attempt = submit(record["request"], root / "execution", expected_request_sha256=expected)
    except (OSError, ValueError):
        if _has_execution_slot(root):
            _outcome(root, identity, "unresolved", "execution_receipt_unavailable")
        else:
            _outcome(root, identity, "not_started", "execution_rejected")
        return
    _publish(root / "execution-claim.json", {"schema": _EXECUTION, **identity,
                                           "attempt_id": attempt.status()["attempt_id"]})
    while True:
        if _marker(root, "cancel.json", identity):
            attempt.cancel()
        try:
            receipt = attempt.wait(_PERIOD)
        except TimeoutError:
            continue
        except RuntimeError as error:
            reason = (_GROUP_SIGNAL_DENIED if isinstance(error.__cause__, _GroupSignalDenied)
                      else "execution_receipt_unavailable")
            _outcome(root, identity, "unresolved", reason)
            return
        _outcome(root, identity, "finished", receipt_sha256=_sha(json_bytes(receipt)))
        return


def _verified_receipt(root, request, expected, digest, attempt_id):
    execution = root / "execution"
    accepted = _read(execution / "request.json")
    receipt = _read(execution / "receipt.json")
    if (accepted != request or receipt is None or _sha(json_bytes(receipt)) != digest
            or receipt.get("schema") != _RECEIPT
            or receipt.get("job_id") != request["job_id"] or receipt.get("request_sha256") != expected):
        raise ValueError("retained execution receipt or request differs from the sealed outcome")
    if attempt_id is not None and receipt.get("attempt_id") != attempt_id:
        raise ValueError("retained execution receipt belongs to a different local attempt")
    _check_terminal_elapsed(receipt)
    _check_request_evidence(receipt, request)
    logs = receipt["logs"]
    for name, log in logs.items():
        observed = _file_identity(execution / f"{name}.log")
        if observed != {"sha256": log["sha256"], "bytes": log["bytes_saved"]}:
            raise ValueError(f"retained {name} log differs from the execution receipt")
    return receipt


def inspect_attempt(destination, *, expected_request_sha256, include_request=False):
    """Read the selected attempt and verify the sealed receipt and retained logs."""
    if type(include_request) is not bool:
        raise ValueError("include_request must be a boolean")
    root = Path(destination)
    record = _submission(root, expected_request_sha256)
    identity = _identity(record) if record is not None else {
        "dispatch_id": None, "request_sha256": expected_request_sha256}
    result = {"schema": _OBSERVATION, **identity, "status": "unresolved", "outcome_recorded": False,
              "owner_claimed": False, "cancel_requested": False, "receipt": None, "receipt_sha256": None,
              "reason": "submission_unrecorded" if record is None else "outcome_unrecorded"}
    if include_request:
        result["request"] = None if record is None else record["request"]
    if record is None:
        return result
    # Read the latest slot first. A finish observed here implies earlier slots exist.
    outcome = _read(root / "outcome.json")
    result["owner_claimed"] = _marker(root, "owner.json", identity)
    result["cancel_requested"] = _marker(root, "cancel.json", identity)
    if outcome is None:
        return result
    reasons = {"not_started": _NO_LAUNCH,
               "unresolved": {"execution_receipt_unavailable", _GROUP_SIGNAL_DENIED}}
    if (outcome.keys() != _OUTCOME_FIELDS
            or outcome["schema"] != _OUTCOME or _identity(outcome) != identity):
        raise ValueError("detached outcome does not match the submission")
    status, reason, digest = outcome["status"], outcome["reason"], outcome["receipt_sha256"]
    if status == "finished" and reason is None and _hex(digest, 64) and result["owner_claimed"]:
        receipt = _verified_receipt(root, record["request"], expected_request_sha256, digest,
                                    _execution_id(root, identity))
        result.update(receipt=receipt, receipt_sha256=digest)
    elif (type(status) is not str or type(reason) is not str or reason not in reasons.get(status, ())
          or digest is not None or (status == "unresolved" and not result["owner_claimed"])):
        raise ValueError("invalid detached terminal observation")
    if status == "not_started":
        _check_no_launch_state(root, reason, result["owner_claimed"], result["cancel_requested"])
    elif reason == _GROUP_SIGNAL_DENIED and _execution_id(root, identity) is None:
        raise ValueError("group signal denial requires a retained local execution claim")
    result.update(status=status, reason=reason, outcome_recorded=True)
    return result


def verify_no_launch_outcome(outcome, *, expected_request_sha256, expected_outcome_sha256):
    """Verify a retained no-launch outcome and its independently pinned identity."""
    if not _hex(expected_request_sha256, 64) or not _hex(expected_outcome_sha256, 64):
        raise ValueError("no-launch verification requires lowercase request and outcome SHA-256 pins")
    if (type(outcome) is not dict or outcome.keys() != _OUTCOME_FIELDS or outcome["schema"] != _OUTCOME
            or not _hex(outcome["dispatch_id"], 32) or outcome["request_sha256"] != expected_request_sha256
            or outcome["status"] != "not_started" or outcome["reason"] not in _NO_LAUNCH
            or outcome["receipt_sha256"] is not None or _sha(json_bytes(outcome)) != expected_outcome_sha256):
        raise ValueError("no-launch outcome does not match the pinned request and outcome")


def _has_execution_slot(root):
    for name in ("execution", "execution-claim.json"):
        try:
            (root / name).lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def _check_no_launch_state(root, reason, owner, cancelled):
    if (owner != (reason != "owner_spawn_failed")
            or (reason == "cancelled_before_execution" and not cancelled)
            or _has_execution_slot(root)):
        raise ValueError("no-launch outcome conflicts with the attempt markers or execution slot")


def read_no_launch_outcome(destination, *, expected_request_sha256, expected_outcome_sha256):
    """Read a pinned pre-execution outcome with corroborating markers and an unused execution slot."""
    root = Path(destination)
    submission = _submission(root, expected_request_sha256)
    outcome = _read(root / "outcome.json")
    verify_no_launch_outcome(outcome, expected_request_sha256=expected_request_sha256,
                             expected_outcome_sha256=expected_outcome_sha256)
    identity = _identity(outcome)
    if submission is None or _identity(submission) != identity:
        raise ValueError("no-launch outcome does not match the detached submission")
    owner = _marker(root, "owner.json", identity)
    cancelled = _marker(root, "cancel.json", identity)
    _check_no_launch_state(root, outcome["reason"], owner, cancelled)
    return outcome


def recover_outcome(destination, *, expected_request_sha256, expected_dispatch_id, expected_receipt_sha256):
    """Publish the completion wrapper of an independently pinned local receipt."""
    if not _hex(expected_dispatch_id, 32) or not _hex(expected_receipt_sha256, 64):
        raise ValueError("recovery requires an exact dispatch ID and lowercase receipt SHA-256")
    root = Path(destination)
    submission = _submission(root, expected_request_sha256)
    if submission is None or submission["dispatch_id"] != expected_dispatch_id:
        raise ValueError("detached submission does not match the expected dispatch")
    identity = _identity(submission)
    if not _marker(root, "owner.json", identity):
        raise ValueError("receipt recovery requires the matching execution-owner claim")
    attempt_id = _execution_id(root, identity)
    if attempt_id is None:
        raise ValueError("receipt recovery requires the saved local execution claim")
    _verified_receipt(root, submission["request"], expected_request_sha256, expected_receipt_sha256, attempt_id)
    _outcome(root, identity, "finished", receipt_sha256=expected_receipt_sha256)
    return inspect_attempt(root, expected_request_sha256=expected_request_sha256)


def wait_attempt(destination, *, expected_request_sha256, timeout):
    """Observe a persisted outcome without issuing execution or cancellation."""
    if type(timeout) not in (int, float) or not 0 <= timeout <= 65:
        raise ValueError("detached observation timeout must be between 0 and 65 seconds")
    deadline = monotonic() + timeout
    while True:
        result = inspect_attempt(destination, expected_request_sha256=expected_request_sha256)
        if result["outcome_recorded"]:
            return result
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("detached attempt observation timed out")
        sleep(min(_PERIOD, remaining))


def cancel_attempt(destination, *, expected_request_sha256):
    """Request cancellation via the execution owner; never signal by a saved PID."""
    root = Path(destination)
    record = _submission(root, expected_request_sha256)
    if record is None or _read(root / "outcome.json") is not None:
        return False
    try:
        _publish(root / "cancel.json", _identity(record))
    except FileExistsError:
        return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("submit", "inspect", "wait", "cancel", "recover"):
        command = actions.add_parser(action)
        command.add_argument("directory", type=Path)
        if action == "submit":
            command.add_argument("request", type=Path)
        command.add_argument("--request-sha256", required=action != "submit")
        if action == "wait":
            command.add_argument("--timeout", type=float, required=True)
        if action == "recover":
            command.add_argument("--dispatch-id", required=True)
            command.add_argument("--receipt-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "submit":
            with args.request.open("rb") as handle:
                raw = handle.read(_MAX_RECORD + 1)
            if len(raw) > _MAX_RECORD:
                raise ValueError("request exceeds the bounded JSON record size")
            from .__main__ import _unique
            result = submit_detached(json.loads(raw, object_pairs_hook=_unique), args.directory,
                                     expected_request_sha256=args.request_sha256)
        else:
            kwargs = {"expected_request_sha256": args.request_sha256}
            if args.action == "wait":
                result = wait_attempt(args.directory, timeout=args.timeout, **kwargs)
            elif args.action == "cancel":
                result = {"cancel_requested": cancel_attempt(args.directory, **kwargs)}
            elif args.action == "recover":
                result = recover_outcome(args.directory, expected_dispatch_id=args.dispatch_id,
                                         expected_receipt_sha256=args.receipt_sha256, **kwargs)
            else:
                result = inspect_attempt(args.directory, **kwargs)
    except (OSError, ValueError, NotImplementedError, RecursionError) as error:
        print(f"compute-runners.detached: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json_bytes(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
