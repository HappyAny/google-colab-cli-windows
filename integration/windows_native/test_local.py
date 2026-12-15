# SPDX-License-Identifier: Apache-2.0
"""Run the Windows CLI against a private local Jupyter server and IPython kernel.

Run with a test interpreter that has jupyter-server 2.x and ipykernel 7.x.
The server accepts the Colab query argument for its random temporary token.
The kernel maps /content to a temporary directory. No Google login is necessary.
"""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import nbformat


SERVER_CONFIG = """
from jupyter_server.auth.identity import IdentityProvider
class LocalIdentity(IdentityProvider):
    def get_token(self, handler):
        return super().get_token(handler) or handler.get_argument("colab-runtime-proxy-token", "")
c = get_config()
c.ServerApp.identity_provider_class = LocalIdentity
c.ServerApp.ip = "127.0.0.1"
c.ServerApp.port_retries = 0
c.ServerApp.open_browser = False
c.FileContentsManager.delete_to_trash = False
"""

KERNEL_STARTUP = """
def map_content():
    import os
    original_cd, original_mkdir = os.chdir, os.makedirs
    def redirect(path):
        return os.environ["LOCAL_COLAB_CONTENT"] if path == "/content" else path
    os.chdir = lambda path: original_cd(redirect(path))
    os.makedirs = lambda path, *a, **kw: original_mkdir(redirect(path), *a, **kw)
map_content()
del map_content
"""


@contextmanager
def local_server(work, env):
    root = work / "server"
    content = root / "content"
    content.mkdir(parents=True)
    config = work / "jupyter_server_config.py"
    config.write_text(SERVER_CONFIG, encoding="utf-8")
    profile = work / "ipython" / "profile_default" / "startup"
    profile.mkdir(parents=True)
    (profile / "01-local.py").write_text(KERNEL_STARTUP, encoding="utf-8")
    token = secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, method="GET"):
        req = urllib.request.Request(
            endpoint + path,
            method=method,
            headers={"Authorization": f"token {token}"},
            data=b"" if method == "POST" else None,
        )
        with opener.open(req, timeout=4) as response:
            return response.read()

    server_env = {
        **env,
        "JUPYTER_TOKEN": token,
        "JUPYTER_CONFIG_DIR": str(work / "jupyter"),
        "JUPYTER_DATA_DIR": str(work / "jupyter_data"),
        "JUPYTER_RUNTIME_DIR": str(work / "jupyter_run"),
        "IPYTHONDIR": str(work / "ipython"),
        "LOCAL_COLAB_CONTENT": str(content),
        "PATH": str(Path(sys.executable).parent) + os.pathsep + env["PATH"],
    }
    with (work / "server.log").open("wb") as log:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "jupyter_server",
                f"--config={config}",
                f"--port={port}",
            ],
            cwd=root,
            env=server_env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError(f"Jupyter exited with code {server.returncode}")
                try:
                    request("/api/status")
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("Jupyter did not start")
            yield {
                "name": "测试 1",
                "token": token,
                "url": endpoint,
                "endpoint": "local",
                "token_expires_at": "2099-01-01T00:00:00Z",
            }
        finally:
            if server.poll() is None:
                try:
                    request("/api/shutdown", "POST")
                    server.wait(timeout=20)
                except (OSError, subprocess.TimeoutExpired):
                    server.terminate()
                    server.wait(timeout=10)


def check(exe, work):
    home = work / "测试 profile"
    home.mkdir()
    env = {
        **os.environ,
        "USERPROFILE": str(home),
        "HOME": str(home),
        "LOCALAPPDATA": str(home / "Local"),
        "APPDATA": str(home / "Roaming"),
        "COLAB_CLI_HOME": str(home),
        "NO_PROXY": "127.0.0.1,localhost",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
    }
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONIOENCODING", "VIRTUAL_ENV"):
        env.pop(key, None)
    (home / "settings.json").write_text(
        '{"enable_update_check":false}', encoding="utf-8-sig"
    )
    with local_server(work, env) as session:
        name = session["name"]
        state = home / "sessions.json"
        state.write_text(json.dumps({name: session}), encoding="utf-8-sig")

        def call(command, *args, stdin=b"", expected=0):
            result = subprocess.run(
                [exe, command, "-s", name, *args],
                cwd=work,
                input=stdin,
                env=env,
                capture_output=True,
                timeout=65,
            )
            text = result.stdout.decode("utf-8")
            if result.returncode != expected:
                detail = (
                    text + result.stderr.decode("utf-8", errors="replace")
                ).replace(session["token"], "***")
                raise AssertionError(
                    f"{command} returned {result.returncode}\n{detail[-2600:]}"
                )
            print(f"{command} exit={expected}", flush=True)
            return text

        local = work / "原始 文件.bin"
        remote = "content/实验 数据.bin"
        local.write_bytes(bytes(range(256)) * 23)
        call("upload", local, remote)
        assert "实验 数据.bin" in call("ls", "content")
        target = work / "返回 文件.bin"
        call("download", remote, target)
        assert local.read_bytes() == target.read_bytes()
        call("rm", remote)
        assert "实验 数据.bin" not in call("ls", "content")
        script = work / "计算 π.py"
        script.write_text("n = 6 * 7\nprint('量子', n)", encoding="utf-8-sig")
        assert "量子 42" in call("exec", "-f", script)
        assert "管道 43" in call(
            "exec", stdin="print('管道', n+1)\r\n".encode("utf-8-sig")
        )
        assert "REPL 44" in call("repl", stdin=b"print('REPL', n+2)\r\n")
        notebook = nbformat.v4.new_notebook(
            cells=[
                nbformat.v4.new_code_cell("print('结果', n+3)"),
            ]
        )
        path = work / "实验.IPYNB"
        path.write_text(nbformat.writes(notebook), encoding="utf-8-sig")
        assert "结果 45" in call("exec", "-f", path)
        saved = nbformat.read(work / "实验_output.ipynb", as_version=4)
        assert "结果 45" in saved.cells[0].outputs[0].text
        call("exec", stdin=b"raise SystemExit(7)\n", expected=7)
        call("log", "-o", "历史.ipynb")
        history = nbformat.read(work / "历史.ipynb", as_version=4)
        assert len([c for c in history.cells if c.cell_type == "code"]) >= 5
        assert json.loads(state.read_bytes())[name]["running"] is None
        assert session["token"] not in (home / "colab.log").read_text(encoding="utf-8")
    print("PASS: local Jupyter server and kernel stopped", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="colab check ") as scratch:
        check(options.exe.resolve(strict=True), Path(scratch))
