"""Execute one explicitly supplied local request and print its terminal receipt."""

import argparse
import json
from pathlib import Path
import sys

from .local import json_bytes, submit


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate request field")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("--attempt-dir", type=Path, required=True)
    parser.add_argument("--request-sha256", help="Independent expected digest of the canonical request")
    args = parser.parse_args(argv)
    try:
        with args.request.open("rb") as handle:
            raw = handle.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("request file exceeds 1 MiB")
        attempt = submit(json.loads(raw.decode(), object_pairs_hook=_unique), args.attempt_dir,
                         expected_request_sha256=args.request_sha256)
        try:
            receipt = attempt.wait()
        except KeyboardInterrupt:
            attempt.cancel()
            receipt = attempt.wait()
    except (OSError, ValueError, RuntimeError, NotImplementedError, RecursionError) as error:
        print(f"compute-runners: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json_bytes(receipt))
    return 0 if receipt["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
