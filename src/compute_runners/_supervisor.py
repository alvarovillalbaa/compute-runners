"""Private process-group leader that retains its ID until controller teardown."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Thread


def _watch_owner():
    # The runner writes nothing and holds stdin open until it reaps us.
    # EOF also arrives if that runner dies without executing any teardown code.
    try:
        os.read(0, 1)
    finally:
        os.killpg(os.getpid(), signal.SIGKILL)


def main():
    if os.getpgrp() != os.getpid():
        raise RuntimeError("supervisor requires its own process group")
    control = int(sys.argv[1])
    request = json.loads(Path(sys.argv[2]).read_bytes())
    # A caught handler keeps this lease alive. exec resets it in the workload.
    signal.signal(signal.SIGTERM, lambda *_: None)
    Thread(target=_watch_owner, daemon=True, name="runner-lease").start()

    def emit(frame):
        os.write(control, (json.dumps(frame, separators=(",", ":")) + "\n").encode())

    try:
        process = subprocess.Popen(request["argv"], cwd=request["cwd"], env={}, stdin=subprocess.DEVNULL)
    except OSError as error:
        emit({"event": "launch_failed", "error": type(error).__name__, "errno": error.errno})
    else:
        emit({"event": "running", "pid": process.pid})
        emit({"event": "exited", "returncode": process.wait()})
    finally:
        os.close(control)
    # Remain the group leader while the controller drains output and signals
    # residual group members. The controller always reaps this process.
    while True:
        signal.pause()


if __name__ == "__main__":
    main()
