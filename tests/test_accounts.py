# SPDX-License-Identifier: Apache-2.0
"""Account selection must never mix credentials or runtime state."""

import json
from pathlib import Path
import shlex
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from colab_cli import auth, auto_update, cli, common
from colab_cli.commands import ssh, utility


@pytest.fixture
def invoke(tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("COLAB_CLI_HOME", str(tmp_path))
    state = common.State()
    for mod in (cli, common, utility, auto_update):
        monkeypatch.setattr(mod, "state", state)
    mocker.patch.object(auto_update, "run_background_check")
    monkeypatch.setattr(auth, "LEGACY_TOKEN_PATH", str(tmp_path / "token.json"))
    runner = CliRunner()

    def run(*args, code=0):
        result = runner.invoke(cli.app, list(args))
        assert result.exit_code == code, (result.output, result.exception)
        return result.output.strip()

    return run


def test_select_switch_and_override(invoke, tmp_path, mocker):
    mocker.patch.object(auth, "keyring")
    assert invoke("account", "current") == "default"
    assert not (tmp_path / "accounts.json").exists()
    invoke("account", "add", "Work")
    assert invoke("account", "current") == "work"
    assert "* work" in invoke("account", "list")
    assert invoke("--account", "default", "account", "current") == "default"
    assert invoke("account", "current") == "work"
    invoke("account", "add", "研究")
    invoke("account", "switch", "DEFAULT")
    assert "* default" in invoke("account")
    assert "研究" in invoke("account")
    invoke("account", "use", "work")
    assert invoke("account", "current") == "work"
    assert not auth.keyring.mock_calls
    auto_update.run_background_check.assert_not_called()


@pytest.mark.parametrize(
    "name", ["..", "../x", "C:\\temp", "a b", "a/b", "a%p", "x" * 80]
)
def test_invalid_alias_cannot_change_selection(invoke, name):
    invoke("account", "add", name, code=2)
    assert invoke("account", "current") == "default"


def test_unknown_duplicate_and_adc_fail_closed(invoke, tmp_path):
    invoke("account", "add", "work")
    index = tmp_path / "accounts.json"
    original = index.read_bytes()
    invoke("account", "add", "WORK", code=2)
    invoke("account", "add", "default", code=2)
    invoke("account", "switch", "typo", code=2)
    invoke("--account", "typo", "log", code=2)
    invoke("--auth", "adc", "sessions", code=2)
    assert index.read_bytes() == original
    index.write_text('{"active":"bad","profiles":{"bad":"../escape"}}')
    invoke("log", code=2)


def test_state_history_settings_and_logs_are_separate(invoke, tmp_path):
    for alias in ("default", "work"):
        if alias != "default":
            invoke("account", "add", alias)
        invoke("log")
        folder = Path(common.state.history.log_dir).parent
        assert (folder == tmp_path) == (alias == "default")
        data = {
            "same": {
                "name": "same",
                "url": "http://localhost",
                "endpoint": alias,
                "token": "fake",
            }
        }
        (folder / "sessions.json").write_text(json.dumps(data))
        (folder / "settings.json").write_text('{"enable_update_check":false}')
        assert f"/tun/m/{alias}" in invoke("url", "-s", "same")
        common.state.history.log_event(alias, "probe", {})
        assert common.state.history.list_sessions() == [alias]
    assert "/tun/m/default" in invoke("--account", "default", "url", "-s", "same")
    assert "/tun/m/work" in invoke("url", "-s", "same")
    assert Path(common.state.store.path).parent == folder
    assert Path(common.state.settings_store.path).parent == folder
    assert Path(common.state.history.log_dir).parent == folder
    assert (folder / "colab.log").is_file()
    assert (tmp_path / "colab.log").is_file()
    invoke("--config", str(tmp_path / "sessions.json"), "log", code=2)
    invoke(
        "--account", "default", "--config", str(folder / "sessions.json"), "log", code=2
    )
    invoke("--config", str(tmp_path / "accounts.json"), "log", code=2)


def test_keyring_refresh_logout_and_legacy_are_isolated(invoke, mocker, tmp_path):
    vault = mocker.patch.object(auth, "keyring")
    vault.get_keyring.return_value = vault
    default_key = (auth.KEYRING_SERVICE_NAME, auth.KEYRING_USERNAME)
    saved = {default_key: '{"id":"original"}'}
    vault.get_password.side_effect = lambda service, user: saved.get((service, user))
    vault.set_password.side_effect = lambda service, user, value: saved.__setitem__(
        (service, user), value
    )
    vault.delete_password.side_effect = lambda service, user: saved.pop((service, user))
    legacy = tmp_path / "token.json"
    legacy.write_text("untouched")
    creds = mocker.Mock(valid=True)
    creds.to_json.return_value = '{"id":"second"}'
    login = mocker.patch.object(auth, "_run_remote_flow", return_value=creds)
    model = mocker.patch.object(auth, "Credentials")
    model.from_authorized_user_info.return_value = creds
    client = mocker.patch("colab_cli.client.Client")
    client.return_value.list_assignments.return_value = []
    mocker.patch.object(auth.requests, "AuthorizedSession")
    invoke("account", "add", "work")
    invoke("sessions")
    assert len(saved) == 2 and saved[default_key] == '{"id":"original"}'
    (other,) = set(saved) - {default_key}
    assert other[0] != default_key[0]
    creds.valid = False
    creds.expired = True
    creds.refresh_token = "fake"
    creds.to_json.return_value = '{"id":"refreshed"}'
    invoke("account", "switch", "default")
    invoke("log")
    invoke("--account", "work", "sessions")
    model.from_authorized_user_info.assert_called_with({"id": "second"})
    creds.refresh.assert_called_once()
    assert saved[other] == '{"id":"refreshed"}'
    model.from_authorized_user_file.assert_not_called()
    login.assert_called_once()
    invoke("--account", "work", "logout")
    assert saved == {default_key: '{"id":"original"}'}
    assert legacy.read_text() == "untouched"
    assert "second" not in (tmp_path / "accounts.json").read_text()


def test_named_accounts_request_google_account_chooser(invoke, mocker):
    from colab_cli import accounts

    invoke("account", "add", "work")
    flow = mocker.patch.object(auth.InstalledAppFlow, "from_client_config").return_value
    flow.authorization_url.return_value = ("https://example.invalid", "state")
    flow.fetch_token.return_value = {}
    mocker.patch("builtins.input", return_value="test-only")
    with accounts.bind(accounts.resolve()):
        auth._run_remote_flow({})
    flow.authorization_url.assert_called_once_with(
        prompt="select_account consent", token_usage="remote"
    )


def test_failed_switch_keeps_original_index(invoke, mocker, tmp_path):
    invoke("account", "add", "work")
    index = tmp_path / "accounts.json"
    original = index.read_bytes()
    mocker.patch("os.replace", side_effect=PermissionError("simulated write failure"))
    invoke("account", "switch", "default", code=2)
    assert index.read_bytes() == original
    assert invoke("account", "current") == "work"


def test_proxy_pins_account(invoke, monkeypatch):
    from colab_cli import accounts

    invoke("account", "add", "work")
    monkeypatch.setattr(ssh.sys, "platform", "linux")
    for name in ("default", "work"):
        with accounts.bind(accounts.resolve(name)):
            cmd = ssh._proxy_command(SimpleNamespace(name="session"), None, "cmd")
        argv = shlex.split(cmd)
        assert argv[argv.index("--account") + 1] == name
