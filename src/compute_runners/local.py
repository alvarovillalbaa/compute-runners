"""Explicit local runner with bounded logs and owned process-group teardown."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic_ns
from uuid import uuid4

_REQUEST = "compute-runners.local-request/v1"
_RECEIPT = "compute-runners.local-receipt/v1"
_GROUP_SIGNAL_DENIED = "process_group_signal_denied"
_ARTIFACT_LIMIT = 4 * 1024 * 1024
_CHUNK = 4096
_NS_PER_MS = 1_000_000


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def _bounded_text(value, limit):
    return type(value) is str and bool(value) and "\x00" not in value and len(value.encode()) <= limit


def _relative(value):
    if not _bounded_text(value, 256):
        return False
    path = Path(value)
    return not path.is_absolute() and path.as_posix() == value and value != "." and ".." not in path.parts


def _file_identity(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("artifact must be a regular file")
        digest = sha256()
        length = 0
        while chunk := stream.read(min(_CHUNK, _ARTIFACT_LIMIT - length + 1)):
            length += len(chunk)
            if length > _ARTIFACT_LIMIT:
                raise ValueError("artifact exceeds the 4 MiB observation limit")
            digest.update(chunk)
    return {"sha256": digest.hexdigest(), "bytes": length}


def _validate(request):
    fields = {"schema", "job_id", "argv", "cwd", "inputs", "outputs",
              "timeout_ms", "grace_ms", "max_log_bytes"}
    if type(request) is not dict or set(request) != fields or request["schema"] != _REQUEST:
        raise ValueError("expected a local-request/v1 object")
    if not _bounded_text(request["job_id"], 128) or not request["job_id"].strip():
        raise ValueError("job_id must be nonempty and within 128 UTF-8 bytes")
    args = request["argv"]
    if (type(args) is not list or not 1 <= len(args) <= 64 or not all(
            type(arg) is str and "\x00" not in arg and len(arg.encode()) <= 4096 for arg in args)
            or not Path(args[0]).is_absolute()):
        raise ValueError("argv must be an explicit argument vector with an absolute executable")
    if not _bounded_text(request["cwd"], 1024) or not Path(request["cwd"]).is_absolute():
        raise ValueError("cwd must be an absolute path")
    for field, low, high in (("timeout_ms", 10, 60000), ("grace_ms", 0, 1000),
                             ("max_log_bytes", 0, 1024 * 1024)):
        if type(request[field]) is not int or not low <= request[field] <= high:
            raise ValueError(f"{field} must be an integer in [{low}, {high}]")

    inputs, outputs = request["inputs"], request["outputs"]
    if type(inputs) is not list or len(inputs) > 16 or type(outputs) is not list or len(outputs) > 16:
        raise ValueError("inputs and outputs must each contain at most 16 references")
    input_paths = set()
    for entry in inputs:
        if (type(entry) is not dict or set(entry) != {"path", "sha256"} or not _relative(entry["path"])
                or type(entry["sha256"]) is not str or re.fullmatch("[0-9a-f]{64}", entry["sha256"]) is None
                or entry["path"] in input_paths):
            raise ValueError("invalid or duplicate input reference")
        input_paths.add(entry["path"])
    if (not all(_relative(path) for path in outputs) or len(set(outputs)) != len(outputs)
            or input_paths.intersection(outputs)):
        raise ValueError("invalid, duplicate or overlapping output path")


def _snapshot_request(request, expected_request_sha256=None):
    if expected_request_sha256 is not None and (type(expected_request_sha256) is not str
            or re.fullmatch(r"[0-9a-f]{64}", expected_request_sha256) is None):
        raise ValueError("expected_request_sha256 must be a lowercase SHA-256")
    _validate(request)
    raw = json_bytes(request)
    fingerprint = sha256(raw).hexdigest()
    if expected_request_sha256 is not None and fingerprint != expected_request_sha256:
        raise ValueError("local request SHA-256 differs from the expected request")
    frozen = json.loads(raw)
    _validate(frozen)
    return frozen, raw, fingerprint


def request_digest(request):
    """Hash the canonical bytes of a validated local request."""
    return _snapshot_request(request)[2]


class _GroupSignalDenied(PermissionError):
    def __init__(self, value, errno):
        super().__init__(errno, f"{value.name} denied for the owned process group")
        self.signal = value.name


class Attempt:
    """An attempt owned by this Python process. Status and wait never submit work."""

    def __init__(self, request, destination, fingerprint, observed_inputs):
        self._request = request
        self._root = destination
        self._lock = Lock()
        self._done = Event()
        self._cancel = Event()
        self._failure = None
        self._snapshot = {"schema": _RECEIPT, "attempt_id": uuid4().hex, "job_id": request["job_id"],
                          "request_sha256": fingerprint, "status": "starting", "workload_pid": None,
                          "inputs": observed_inputs, "cancel_requested": False}
        Thread(target=self._run, name=f"local-attempt-{self._snapshot['attempt_id']}").start()

    def status(self):
        with self._lock:
            return deepcopy(self._snapshot)

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise TimeoutError("attempt observation timed out")
        if self._failure is not None:
            message = "attempt receipt could not be published"
            if isinstance(self._failure, _GroupSignalDenied):
                message += f": {self._failure.strerror}"
            raise RuntimeError(message) from self._failure
        return self.status()

    def cancel(self):
        with self._lock:
            if self._snapshot["status"] not in ("starting", "running"):
                return False
            self._snapshot["cancel_requested"] = True
            self._cancel.set()
            return True

    def _signals(self, process, sent, value):
        # The supervisor's PID stays reserved until this runner reaps it.
        try:
            os.killpg(process.pid, value)
        except ProcessLookupError:
            sent.append({"signal": value.name, "delivered": False})
        except PermissionError as error:
            raise _GroupSignalDenied(value, error.errno) from error
        else:
            sent.append({"signal": value.name, "delivered": True})

    def _monitor(self, process, control, streams, started):
        reason, observed_exit, launch_error = None, None, None
        signal_events = []
        buffer = bytearray()
        captures = {name: {"saved": 0, "read": 0, "sha256": sha256()} for name in streams}
        deadline = started + self._request["timeout_ms"] * _NS_PER_MS
        grace = self._request["grace_ms"] * _NS_PER_MS
        escalation = forced_at = None
        cap = self._request["max_log_bytes"]
        saved = 0
        cutoff = False
        with selectors.DefaultSelector() as selector:
            for stream, name in ((control, "control"), (process.stdout, "stdout"), (process.stderr, "stderr")):
                selector.register(stream, selectors.EVENT_READ, name)
            while True:
                now = monotonic_ns()
                if observed_exit is not None or launch_error is not None:
                    if forced_at is None:
                        self._signals(process, signal_events, signal.SIGKILL)
                        forced_at = now
                elif reason is None and (self._cancel.is_set() or now >= deadline):
                    reason = "cancelled" if self._cancel.is_set() else "timed_out"
                    self._signals(process, signal_events, signal.SIGTERM)
                    escalation = now + grace
                if escalation is not None and now >= escalation and forced_at is None:
                    self._signals(process, signal_events, signal.SIGKILL)
                    forced_at = now
                if forced_at is not None and (not selector.get_map() or now >= forced_at + 100 * _NS_PER_MS):
                    cutoff = any(key.data in streams for key in selector.get_map().values())
                    break
                for key, _ in selector.select(0.01):
                    data = os.read(key.fd, _CHUNK)
                    if not data:
                        selector.unregister(key.fileobj)
                        if key.data == "control" and observed_exit is None and launch_error is None and reason is None:
                            reason = "unknown"
                            escalation = monotonic_ns()
                        continue
                    if key.data == "control":
                        buffer.extend(data)
                        while b"\n" in buffer:
                            line, _, remaining = buffer.partition(b"\n")
                            buffer = remaining
                            frame = json.loads(line)
                            if frame["event"] == "running":
                                with self._lock:
                                    self._snapshot.update(status="running", workload_pid=frame["pid"])
                            elif frame["event"] == "exited":
                                observed_exit = frame["returncode"]
                            elif frame["event"] == "launch_failed":
                                launch_error = {key: frame[key] for key in ("error", "errno")}
                        continue
                    info = captures[key.data]
                    info["read"] += len(data)
                    prefix = data[:max(0, cap - saved)]
                    streams[key.data].write(prefix)
                    info["sha256"].update(prefix)
                    info["saved"] += len(prefix)
                    saved += len(prefix)
                    if len(prefix) < len(data) and reason is None:
                        reason = "output_limit"
                        if forced_at is None and observed_exit is None and launch_error is None:
                            self._signals(process, signal_events, signal.SIGTERM)
                            escalation = monotonic_ns() + grace
        code = process.wait(timeout=1)
        if reason is None:
            reason = "launch_failed" if launch_error is not None else "succeeded" if observed_exit == 0 else "failed"
        logs = {name: {"bytes_saved": info["saved"], "bytes_observed": info["read"],
                       "sha256": info["sha256"].hexdigest()} for name, info in captures.items()}
        return {"status": reason, "returncode": observed_exit, "supervisor_returncode": code,
                "launch_error": launch_error, "group_signals": signal_events, "logs": logs,
                "log_read_cutoff": cutoff, "execution_observed": self.status()["workload_pid"] is not None}

    def _finish_process(self, process, *, signal_denied):
        try:
            if process.returncode is None and not signal_denied:
                self._signals(process, [], signal.SIGKILL)
                process.wait(timeout=1)
        except _GroupSignalDenied:
            signal_denied = True
            raise
        finally:
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()
            if signal_denied and process.returncode is None:
                # Closing the lease lets the supervisor observe ownership loss.
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    Thread(target=process.wait, name="local-supervisor-reaper", daemon=True).start()

    def _run(self):
        started = monotonic_ns()
        try:
            with (self._root / "stdout.log").open("xb") as stdout, (self._root / "stderr.log").open("xb") as stderr:
                read_fd, write_fd = os.pipe()
                process = None
                signal_denied = False
                try:
                    try:
                        process = subprocess.Popen(
                            [sys.executable, "-I", "-B", str(Path(__file__).with_name("_supervisor.py")),
                             str(write_fd), str(self._root / "request.json")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={}, start_new_session=True, pass_fds=(write_fd,))
                    finally:
                        os.close(write_fd)
                    result = self._monitor(process, read_fd, {"stdout": stdout, "stderr": stderr}, started)
                except _GroupSignalDenied:
                    signal_denied = True
                    raise
                finally:
                    os.close(read_fd)
                    if process is not None:
                        self._finish_process(process, signal_denied=signal_denied)
            result["elapsed_ns"] = monotonic_ns() - started
            with self._lock:
                self._snapshot["status"] = "finalizing"
            result["outputs"] = self._observe_outputs()
            with self._lock:
                final = {**self._snapshot, **result}
                self._snapshot = final
                temporary = self._root / ".receipt.tmp"
                created = False
                try:
                    with temporary.open("xb") as handle:
                        created = True
                        handle.write(json_bytes(final))
                    os.link(temporary, self._root / "receipt.json")
                finally:
                    if created:
                        temporary.unlink()
        except BaseException as error:
            self._failure = error
            with self._lock:
                if self._snapshot["status"] in ("starting", "running", "finalizing"):
                    self._snapshot["status"] = "unknown"
                self._snapshot["receipt_published"] = False
                if isinstance(error, _GroupSignalDenied):
                    self._snapshot["controller_error"] = {"reason": _GROUP_SIGNAL_DENIED,
                                                           "signal": error.signal, "errno": error.errno}
        finally:
            self._done.set()

    def _observe_outputs(self):
        evidence = []
        for path in self._request["outputs"]:
            try:
                result = {"status": "observed", **_file_identity(Path(self._request["cwd"]) / path)}
            except FileNotFoundError:
                result = {"status": "missing"}
            except (OSError, ValueError) as error:
                result = {"status": "unavailable", "error": type(error).__name__}
            evidence.append({"path": path, **result})
        return evidence


def submit(request, destination, *, expected_request_sha256=None):
    """Verify explicit input references and start one new owned local attempt."""
    if os.name != "posix":
        raise NotImplementedError("the local runner requires POSIX")
    request, raw, fingerprint = _snapshot_request(request, expected_request_sha256)
    cwd = Path(request["cwd"])
    inputs = []
    for entry in request["inputs"]:
        identity = _file_identity(cwd / entry["path"])
        if identity["sha256"] != entry["sha256"]:
            raise ValueError(f"input SHA-256 mismatch for {entry['path']}")
        inputs.append({"path": entry["path"], **identity})
    if any(os.path.lexists(cwd / path) for path in request["outputs"]):
        raise ValueError("expected output path already exists")
    root = Path(destination).absolute()
    root.mkdir(mode=0o700)
    with (root / "request.json").open("xb") as handle:
        handle.write(raw)
    return Attempt(request, root, fingerprint, inputs)
