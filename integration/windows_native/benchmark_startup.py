# SPDX-License-Identifier: Apache-2.0
"""Time two extracted Windows CLIs in fresh processes with empty profiles."""

import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import time


def compare(before: Path, after: Path, home: Path, rounds: int):
    env = {
        **os.environ,
        "COLAB_CLI_HOME": str(home),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
        "COLUMNS": "96",
        "NO_COLOR": "1",
    }
    (home / "settings.json").write_text('{"enable_update_check":false}')
    result = {}
    for args in (["version"], ["--help"], ["exec", "--help"], ["log"]):
        samples = {"before": [], "after": []}
        versions = {}
        reference = None
        for i in range(rounds + 1):
            order = [("before", before), ("after", after)]
            if i % 2:
                order.reverse()
            for label, exe in order:
                start = time.perf_counter()
                p = subprocess.run(
                    [exe, *args],
                    cwd=home,
                    env=env,
                    input=b"",
                    capture_output=True,
                    timeout=30,
                    check=True,
                )
                elapsed = round(1000 * (time.perf_counter() - start), 1)
                if args == ["version"]:
                    assert p.stdout.startswith(b"Version: ") and not p.stderr
                    versions[label] = p.stdout.decode("utf-8").strip()
                elif reference is None:
                    reference = (p.stdout, p.stderr)
                else:
                    assert reference == (p.stdout, p.stderr), args
                if i:
                    samples[label].append(elapsed)
        if versions:
            result["versions"] = versions
        result[" ".join(args)] = {
            "samples_ms": samples,
            "median_ms": {key: median(values) for key, values in samples.items()},
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    options = parser.parse_args()
    if options.rounds < 1:
        parser.error("--rounds must be positive")
    with tempfile.TemporaryDirectory(prefix="colab-bench-") as folder:
        data = compare(
            options.before.resolve(strict=True),
            options.after.resolve(strict=True),
            Path(folder),
            options.rounds,
        )
        print(json.dumps(data, indent=2))
