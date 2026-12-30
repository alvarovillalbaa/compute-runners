"""Run a tiny authored artifact-producing job in a disposable directory."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from compute_runners import submit


with TemporaryDirectory() as directory:
    root = Path(directory)
    request = {
        "schema": "compute-runners.local-request/v1",
        "job_id": "example",
        "argv": [sys.executable, "-I", "-B", "-c",
                 'from pathlib import Path; Path("result.txt").write_text("done\\n"); print("wrote result")'],
        "cwd": str(root),
        "inputs": [],
        "outputs": ["result.txt"],
        "timeout_ms": 5000,
        "grace_ms": 100,
        "max_log_bytes": 1024,
    }
    attempt = submit(request, root / "attempt")
    receipt = attempt.wait(8)
    assert receipt["returncode"] == 0
    assert receipt["outputs"][0]["status"] == "observed"
    assert (root / "result.txt").read_text() == "done\n"
    print(json.dumps(receipt, sort_keys=True))
