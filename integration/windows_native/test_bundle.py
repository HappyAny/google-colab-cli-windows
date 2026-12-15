# SPDX-License-Identifier: Apache-2.0
"""Check an extracted bundle with no external Python on PATH or Google account."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(exe: Path, base: Path):
    home = base / "中文 用户"
    home.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "Local"),
        "APPDATA": str(home / "Roaming"),
        "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
        "PYTHONPATH": str(home),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
    }
    env.pop("COLAB_CLI_HOME", None)
    env.pop("VIRTUAL_ENV", None)
    (home / "colab_cli.py").write_text("raise RuntimeError('unexpected import')\n")
    data = home / "Local" / "colab-cli"
    data.mkdir(parents=True)
    (data / "settings.json").write_text(
        '{"enable_update_check":false}', encoding="utf-8-sig"
    )

    def run(*args, expected=0):
        response = subprocess.run(
            [exe, *args],
            cwd=home,
            env=env,
            input=b"",
            capture_output=True,
            timeout=30,
        )
        output = response.stdout.decode("utf-8") + response.stderr.decode("utf-8")
        if response.returncode != expected:
            raise AssertionError(f"{args}: {response.returncode}\n{output[-2000:]}")
        print(f"OK {args[0]} ({response.returncode})", flush=True)
        return output

    assert "Commands" in run("--help")
    assert "Version:" in run("version")
    assert "Colab CLI" in run("readme")
    assert "colab-operator" in run("skill")
    assert "No session history" in run("log")
    assert (data / "colab.log").is_file()
    assert "portable" in run("update", "--install", expected=1)
    assert "找不到.py" in run("run", "找不到.py", expected=2)
    session = {
        "name": "测试",
        "token": "offline",
        "url": "http://127.0.0.1",
        "endpoint": "test-only",
    }
    (home / "会话.json").write_text(json.dumps({"测试": session}), encoding="utf-8-sig")
    assert "/tun/m/test-only" in run("--config", "会话.json", "url", "-s", "测试")
    auth = subprocess.run(
        [exe, "sessions"],
        cwd=home,
        env=env,
        input=b"",
        capture_output=True,
        timeout=30,
    )
    assert b"https://accounts.google.com/" in auth.stderr and auth.returncode != 0
    assert b"Enter the authorization code" in auth.stdout
    print("OK OAuth prompt with a null keyring and EOF", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="colab-bundle-") as tmp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(tmp))
