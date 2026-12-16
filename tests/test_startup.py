# SPDX-License-Identifier: Apache-2.0
"""Check imports in fresh interpreters without relying on wall-clock thresholds."""

import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from colab_cli.cli import app


PROBE = """
import sys

def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError(event)

sys.addaudithook(offline)
from colab_cli.cli import main
sys.argv[0] = "colab"
try:
    main()
finally:
    unused = {"google.auth", "google_auth_oauthlib", "jupyter_kernel_client",
              "keyring", "nbformat", "requests", "websocket"}
    if sys.argv[-1:] == ["--help"] or sys.argv[1:] == ["log"]:
        unused.update({"colab_cli.auto_update", "pydantic"})
    assert unused.isdisjoint(sys.modules), sorted(unused.intersection(sys.modules))
"""


@pytest.mark.parametrize(
    ("args", "message", "code"),
    [
        (["version"], "Version:", 0),
        (["--help"], "Commands", 0),
        (["exec", "--help"], "--session", 0),
        (["log"], "No session history", 0),
        (["account", "list"], "* default", 0),
        (["account", "current"], "default", 0),
        (["account", "add", "work"], "Selected account", 0),
        (["account", "switch", "default"], "Selected account", 0),
        (["account", "alias", "default", "home"], "Added alias", 0),
        (["account", "add", "--help"], "Optional local alias", 0),
        (["run", "missing.py"], "missing.py", 2),
    ],
)
def test_local_commands_skip_cloud_dependencies(tmp_path, args, message, code):
    (tmp_path / "settings.json").write_text('{"enable_update_check":false}')
    run = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, *args],
        env={**os.environ, "COLAB_CLI_HOME": str(tmp_path)},
        cwd=tmp_path,
        capture_output=True,
        timeout=30,
    )
    assert run.returncode == code, run.stderr.decode(errors="replace")
    assert message.encode() in run.stdout + run.stderr


@pytest.mark.parametrize(
    "args", [["exec", "--help"], ["--auth", "adc", "sessions", "-h"]]
)
def test_subcommand_help_skips_update_probe(mocker, args):
    check = mocker.patch("colab_cli.auto_update.run_background_check")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.exception
    check.assert_not_called()
