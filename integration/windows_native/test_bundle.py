# SPDX-License-Identifier: Apache-2.0
"""Check an extracted bundle with no external Python on PATH or Google account."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.parse


def check_startup(exe: Path, home: Path, env: dict):
    """Verify that Python uses the bundled library bytecode after relocation."""
    python = exe.parent / "runtime/python.exe"
    probe = """
import os, runpy, sys, zipimport
library = os.path.join(os.path.dirname(sys.executable), "Lib") + os.sep
def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise AssertionError(event)
    if event == "compile" and str(args[1]).startswith(library) and str(args[1]).endswith(".py"):
        raise AssertionError("Missing packaged bytecode: " + str(args[1]))
sys.addaudithook(offline)
sys.argv.pop(0)
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    assert "jupyter_kernel_client" not in sys.modules
    if sys.argv[1:] == ["version"]:
        assert "typer" not in sys.modules
    else:
        assert isinstance(sys.modules["typer"].__loader__, zipimport.zipimporter)
        assert "colab_cli.auto_update" not in sys.modules
"""
    for command in ("version", "--help"):
        result = subprocess.run(
            [python, "-I", "-B", "-X", "utf8", "-c", probe, exe, command],
            env=env,
            cwd=home,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    print("OK precompiled startup and version shortcut", flush=True)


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

    check_startup(exe, home, env)
    assert "Commands" in run("--help")
    version = run("version")
    assert version == run("--logtostderr", "version")
    assert (
        version.strip()
        == "Version: "
        + json.loads((exe.parent / "versions.json").read_text(encoding="utf-8"))[
            "dependencies"
        ]["google-colab-cli"]
    )
    run("version", "--invalid-option", expected=2)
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
    assert run("account", "current").strip() == "default"
    run("account", "add", "研究")
    assert "* 研究" in run("account", "list")
    key = json.loads((data / "accounts.json").read_bytes())["profiles"]["研究"]
    second = data / "accounts" / key
    second.mkdir(parents=True, exist_ok=True)
    for folder, endpoint in ((data, "original"), (second, "alternate")):
        (folder / "sessions.json").write_text(
            json.dumps({"测试": {**session, "endpoint": endpoint}}), encoding="utf-8"
        )
    assert "/tun/m/alternate" in run("url", "-s", "测试")
    assert "/tun/m/original" in run("--account", "default", "url", "-s", "测试")
    assert run("--account", "default", "account", "current").strip() == "default"
    assert run("account", "current").strip() == "研究"
    run("account", "switch", "default")
    assert run("account", "current").strip() == "default"
    assert "/tun/m/original" in run("url", "-s", "测试")
    index_path = data / "accounts.json"
    index = json.loads(index_path.read_bytes())
    index["identities"] = {
        "研究": {"email": "alice+lab@example.org", "sub": "test-only-1"}
    }
    index_path.write_text(json.dumps(index), encoding="utf-8")
    run("account", "alias", "alice+lab@example.org", "work")
    assert "alice+lab@example.org (研究, work)" in run("account", "list")
    assert "/tun/m/alternate" in run("--account", "work", "url", "-s", "测试")
    assert run("account", "current").strip() == "default"
    run("account", "switch", "ALICE+LAB@EXAMPLE.ORG")
    assert run("account", "current").strip() == "alice+lab@example.org"
    assert "/tun/m/alternate" in run("url", "-s", "测试")
    run("account", "switch", "default")
    before = index_path.read_bytes()
    prompt = run("account", "add", expected=1)
    url = next(
        word
        for word in prompt.split()
        if word.startswith("https://accounts.google.com/")
    )
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert set(query["prompt"][0].split()) == {"select_account", "consent"}
    assert query["token_usage"] == ["remote"]
    assert "Enter the authorization code" in prompt
    assert index_path.read_bytes() == before
    print("OK email, alias and cancelled sign-in", flush=True)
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
