# SPDX-License-Identifier: Apache-2.0
"""Native Windows workflows, including non-ASCII paths and redirected I/O."""

import io
import json
import logging
from pathlib import Path
import sys
from unittest.mock import MagicMock

import nbformat
import pytest
from typer.testing import CliRunner

from colab_cli.cli import app
from colab_cli.commands import execution
from colab_cli.commands.run import _build_script_payload
from colab_cli.common import State, setup_logging
from colab_cli.history import HistoryLogger
from colab_cli.repl import ColabREPL
from colab_cli.state import SessionState, Settings, SettingsStore, StateStore


@pytest.fixture
def profile(tmp_path, monkeypatch):
    home = tmp_path / "测试 user"
    home.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(home / "Local"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("COLAB_CLI_HOME", raising=False)
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    old_level = root.level
    yield home
    for handler in root.handlers:
        handler.close()
    root.setLevel(old_level)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows storage layout")
def test_native_storage_and_utf8_logs(profile):
    target = profile / "Local" / "colab-cli"
    state = State()
    assert Path(state.store.path) == target / "sessions.json"
    assert Path(state.settings_store.path) == target / "settings.json"
    assert Path(state.history.log_dir) == target / "history"
    setup_logging(False)
    logging.getLogger("colab_cli").info("中文 🪐")
    assert "中文 🪐" in (target / "colab.log").read_text(encoding="utf-8")


def test_existing_state_and_home_override(profile, monkeypatch):
    old = profile / ".config" / "colab-cli"
    old.mkdir(parents=True)
    (old / "sessions.json").write_text("{}", encoding="utf-8")
    assert Path(StateStore().path) == old / "sessions.json"
    target = profile / "自定义"
    monkeypatch.setenv("COLAB_CLI_HOME", str(target))
    assert Path(StateStore().path) == target / "sessions.json"
    assert Path(HistoryLogger().log_dir) == target / "history"
    SettingsStore().save(Settings(enable_update_check=False))
    assert not json.loads((target / "settings.json").read_bytes())[
        "enable_update_check"
    ]
    assert not (old / "settings.json").exists()


def test_relative_config_filename_and_bom(profile, monkeypatch):
    monkeypatch.chdir(profile)
    path = Path("测试.json")
    entry = SessionState(name="会话", token="t", endpoint="e", url="u")
    path.write_text(json.dumps({"会话": entry.model_dump()}), encoding="utf-8-sig")
    store = StateStore(path.name)
    assert store.get(entry.name) == entry
    store.add(entry.model_copy(update={"name": "second"}))
    assert set(store.list()) == {"会话", "second"}


def test_read_only_directory_does_not_break_version(profile, mocker):
    mocker.patch("colab_cli.common.os.makedirs", side_effect=PermissionError)
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0, result.exception
    assert "Version:" in result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows portable bundle")
def test_portable_home_when_local_app_data_denies_creation(profile, monkeypatch):
    runtime = profile / "portable" / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "colab-portable").touch()
    (profile / "Local").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(runtime / "python.exe"))
    assert Path(StateStore().path) == runtime.parent / "data" / "sessions.json"


def test_portable_update_keeps_the_fork(profile, monkeypatch, mocker):
    from colab_cli import auto_update

    (profile / "colab-portable").touch()
    monkeypatch.setattr(sys, "executable", str(profile / "python.exe"))
    mocker.patch.object(auto_update, "check_for_updates", return_value="2.0")
    install = mocker.patch.object(auto_update, "self_install")
    result = CliRunner().invoke(app, ["update", "--install"])
    assert result.exit_code == 1
    assert "portable" in result.stderr
    install.assert_not_called()


def test_powershell_script(profile):
    script = profile / "示例 文件.py"
    script.write_text("#!python\nprint('中文')\n", encoding="utf-8-sig")
    code = _build_script_payload(str(script), [r"C:\实验 1\a"])
    assert "#!python" not in code
    compile(code, script.name, "exec")


@pytest.mark.parametrize("source", ["script", "notebook", "stdin", "repl"])
def test_powershell_exec(profile, source, mock_common_state, mocker):
    mock_common_state.store.get.return_value = MagicMock()
    mocker.patch("colab_cli.cli.auto_update.run_background_check")
    runtime = execution.ColabRuntime.return_value
    runtime.execute_code.return_value = []
    body = "print('量子 🪐')"
    arguments = ["repl" if source == "repl" else "exec", "-s", "demo"]
    if source == "script":
        script = profile / "实验 脚本.py"
        script.write_text(body, encoding="utf-8-sig")
        arguments.extend(["-f", str(script)])
    elif source == "notebook":
        script = profile / "记录.IPYNB"
        notebook = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell(body)])
        script.write_text(nbformat.writes(notebook), encoding="utf-8-sig")
        arguments.extend(["-f", str(script)])
    result = CliRunner().invoke(app, arguments, input="\ufeff" + body)
    assert result.exit_code == 0, result.exception
    assert runtime.execute_code.call_args.args[0] == body
    if source == "notebook":
        assert (profile / "记录_output.ipynb").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console")
def test_redirected_repl_without_console(monkeypatch):
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stdin", io.StringIO("print(42)\n/quit\n"))
    runtime = MagicMock()
    ColabREPL(runtime).run()
    assert runtime.execute_code.call_args.args[0] == "print(42)"
    runtime.stop.assert_called_once()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows filenames")
def test_history_round_trips_device_names_and_windows_paths(profile):
    logs = HistoryLogger(str(profile / "history"))
    names = {"NUL", "con", "com1", "a:b", "x/y", r"..\outside", "普通"}
    for name in names:
        logs.log_event(name, "execution", {"code": name})
    assert set(logs.list_sessions()) == names
    for name in names:
        assert logs.get_history(name)[0]["code"] == name
    assert not (profile / "outside.jsonl").exists()
