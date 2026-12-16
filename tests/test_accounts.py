# SPDX-License-Identifier: Apache-2.0
"""Account selection must never mix credentials or runtime state."""

import json
from pathlib import Path
import shlex
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from colab_cli import accounts, auth, auto_update, cli, common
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
        if code:
            assert isinstance(result.exception, SystemExit), type(result.exception)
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
    info = mocker.patch("requests.get").return_value
    info.status_code = 200
    info.json.return_value = dict(
        sub="123", email="test@example.org", email_verified=True
    )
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
    assert invoke("account", "current") == "test@example.org"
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
    info.json.assert_called_once()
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
    invoke("account", "add", "work")
    monkeypatch.setattr(ssh.sys, "platform", "linux")
    for name in ("default", "work"):
        with accounts.bind(accounts.resolve(name)):
            cmd = ssh._proxy_command(SimpleNamespace(name="session"), None, "cmd")
        argv = shlex.split(cmd)
        assert argv[argv.index("--account") + 1] == name


@pytest.fixture
def google(mocker, invoke):
    vault = {auth.KEYRING_SERVICE_NAME: "original"}
    mocker.patch.object(
        auth,
        "_get_token_from_keyring",
        side_effect=lambda: vault.get(auth._keyring_service()),
    )
    mocker.patch.object(
        auth,
        "_save_token_to_keyring",
        side_effect=lambda value: vault.update({auth._keyring_service(): value}),
    )
    mocker.patch.object(
        auth,
        "_delete_token_from_keyring",
        side_effect=lambda: bool(vault.pop(auth._keyring_service(), None)),
    )
    creds = mocker.Mock(token="access-for-test", valid=True)
    creds.to_json.return_value = '{"token":"test-only-value"}'
    flow = mocker.patch.object(auth, "_run_remote_flow", return_value=creds)
    info = mocker.patch("requests.get")
    info.return_value.status_code = 200
    claims = dict(sub="subject-1", email="Alice+Lab@Example.org", email_verified=True)
    info.return_value.json.return_value = claims
    return SimpleNamespace(
        vault=vault, creds=creds, flow=flow, info=info, claims=claims
    )


def test_login_without_alias_and_select_offline(invoke, google, tmp_path, monkeypatch):
    email = "alice+lab@example.org"
    assert email in invoke("account", "add")
    google.flow.assert_called_once()
    assert google.flow.call_args.kwargs == {"choose_account": True}
    google.info.assert_called_once_with(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": "Bearer access-for-test"},
        timeout=10,
        allow_redirects=False,
    )
    assert invoke("account", "current") == email
    assert f"* {email}" in invoke("account", "list")
    assert google.vault[auth.KEYRING_SERVICE_NAME] == "original"
    assert len(google.vault) == 2
    assert all("@" not in key for key in google.vault)
    assert "test-only-value" not in (tmp_path / "accounts.json").read_text()
    profile = accounts.resolve()
    assert profile.name not in invoke("account")
    invoke("account", "switch", "default")
    invoke("account", "alias", email.upper(), "Work")
    assert invoke("account", "current") == "default"
    assert invoke("--account", "WORK", "account", "current") == email
    assert invoke("--account", email, "account", "current") == email
    invoke("account", "use", email.upper())
    assert accounts.resolve("work") == accounts.resolve() == profile
    assert f"* {email} (work)" in invoke("account")
    invoke("account", "switch", "work")
    google.info.assert_called_once()
    google.flow.assert_called_once()
    auto_update.run_background_check.assert_not_called()
    monkeypatch.setattr(ssh.sys, "platform", "linux")
    with accounts.bind(accounts.resolve(email)):
        cmd = ssh._proxy_command(SimpleNamespace(name="session"), None, "cmd")
    assert "@" not in cmd and profile.name in shlex.split(cmd)


def test_repeated_login_reuses_identity_and_tracks_email_change(invoke, google):
    invoke("account", "add")
    first = accounts.resolve()
    invoke("account", "alias", first.label, "研究")
    invoke("account", "switch", "default")
    google.claims.update(email="renamed@example.org", email_verified="true")
    invoke("account", "login")
    assert invoke("account", "current") == "renamed@example.org"
    assert accounts.resolve("研究").key == first.key == accounts.resolve().key
    invoke("account", "switch", first.label, code=2)
    assert len(google.vault) == 2
    google.claims.update(sub="subject-2", email="second@example.org")
    invoke("account", "add")
    assert len(google.vault) == 3
    assert accounts.resolve().key != first.key
    invoke("--account", "renamed@example.org", "logout")
    assert len(google.vault) == 2
    assert invoke("account", "current") == "second@example.org"


@pytest.mark.parametrize("target", ["default", "work"])
def test_sync_existing_login_retains_old_paths_and_choice(
    invoke, google, tmp_path, mocker, target
):
    index = tmp_path / "accounts.json"
    index.write_text(json.dumps({"active": "work", "profiles": {"work": "a" * 32}}))
    original = accounts.resolve(target)
    with accounts.bind(original):
        google.vault[auth._keyring_service()] = google.creds.to_json()
    before = google.vault.copy()
    mocker.patch.object(
        auth.Credentials, "from_authorized_user_info", return_value=google.creds
    )
    assert "alice+lab@example.org" in invoke("account", "sync", target)
    assert accounts.resolve().name == "work"
    assert accounts.resolve("alice+lab@example.org").key == original.key
    assert f"alice+lab@example.org ({target})" in invoke("account")
    assert google.vault == before
    google.flow.assert_not_called()
    google.info.assert_called_once()


def test_conflicts_do_not_overwrite_user_selection_or_credentials(
    invoke, google, tmp_path
):
    invoke("account", "add")
    name = accounts.resolve().label
    invoke("account", "alias", name, "work")
    invoke("account", "switch", "default")
    index = tmp_path / "accounts.json"
    before = index.read_bytes(), google.vault.copy()
    invoke("account", "alias", name, "default", code=2)
    invoke("account", "alias", "default", "Work", code=2)
    invoke("account", "add", "work", code=2)
    google.claims.update(sub="other-subject")
    google.creds.to_json.return_value = '{"token":"different"}'
    invoke("account", "add", code=1)
    assert (index.read_bytes(), google.vault) == before
    invoke("--account", "work", "logout")
    google.claims.update(email="another@example.org")
    assert "different" in invoke("account", "sync", "work", code=1).lower()
    assert index.read_bytes() == before[0]
    assert google.vault == {auth.KEYRING_SERVICE_NAME: "original"}


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": ""},
        {"sub": None},
        {"email": "work"},
        {"email": "evil\n@example.org"},
        {"email_verified": False},
        {"email_verified": "false"},
        {"email_verified": 1},
    ],
)
def test_invalid_identity_never_binds(invoke, google, tmp_path, claims):
    google.claims.update(claims)
    invoke("account", "add", code=1)
    assert not (tmp_path / "accounts.json").exists()
    assert google.vault == {auth.KEYRING_SERVICE_NAME: "original"}


def test_failed_login_or_storage_keeps_previous_selection(
    invoke, google, tmp_path, mocker
):
    invoke("account", "add", "old")
    index = tmp_path / "accounts.json"
    before = index.read_bytes(), google.vault.copy()
    google.info.return_value.status_code = 302
    invoke("account", "add", code=1)
    google.info.return_value.status_code = 200
    mocker.patch("os.replace", side_effect=PermissionError("failed write"))
    invoke("account", "add", code=1)
    assert (index.read_bytes(), google.vault) == before
    auth._save_token_to_keyring.side_effect = None
    assert "keyring" in invoke("account", "add", code=1).lower()
    assert (index.read_bytes(), google.vault) == before
    google.flow.side_effect = ValueError("sensitive response")
    assert "sensitive response" not in invoke("account", "add", code=1)
    assert (index.read_bytes(), google.vault) == before


def test_adc_never_opens_oauth_chooser(invoke, google):
    invoke("--auth", "adc", "account", "add", code=2)
    invoke("--auth", "adc", "account", "sync", code=2)
    google.flow.assert_not_called()


def test_explicit_sync_refreshes_address_without_prompt_or_switch(
    invoke, google, mocker
):
    invoke("account", "add")
    invoke("account", "alias", "alice+lab@example.org", "school")
    invoke("account", "switch", "default")
    google.claims.update(email="moved@example.org")
    mocker.patch.object(
        auth.Credentials, "from_authorized_user_info", return_value=google.creds
    )
    assert "moved@example.org" in invoke("--account", "school", "account", "sync")
    assert invoke("account", "current") == "default"
    assert invoke("--account", "school", "account", "current") == "moved@example.org"
    invoke("account", "switch", "alice+lab@example.org", code=2)
    google.flow.assert_called_once()


def test_identity_bound_to_default_cannot_select_adc_by_email(invoke, google, mocker):
    google.vault.clear()
    invoke("account", "sync")
    assert invoke("account", "current") == "alice+lab@example.org"
    invoke("--account", "alice+lab@example.org", "--auth", "adc", "log", code=2)
    invoke("--account", "default", "--auth", "adc", "log")
    invoke("account", "add")
    assert accounts.resolve().key == ""
    assert len(google.vault) == 1


def test_failed_relogin_restores_previous_credentials(invoke, google, tmp_path, mocker):
    invoke("account", "login")
    invoke("account", "switch", "default")
    index = tmp_path / "accounts.json"
    before = index.read_bytes(), google.vault.copy()
    google.creds.to_json.return_value = '{"value":"replacement"}'
    mocker.patch("os.replace", side_effect=PermissionError)
    invoke("account", "login", code=1)
    assert (index.read_bytes(), google.vault) == before


def test_wrong_user_during_cloud_login_does_not_reach_colab(invoke, google, mocker):
    invoke("account", "add")
    invoke("logout")
    google.claims.update(sub="other", email="other@example.org")
    client = mocker.patch("colab_cli.client.Client")
    assert "different" in invoke("sessions", code=1)
    assert invoke("account", "current") == "alice+lab@example.org"
    assert google.vault == {auth.KEYRING_SERVICE_NAME: "original"}
    client.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        {"aliases": {"work": "default"}},
        {"aliases": {"school": "unknown"}},
        {"identities": {"missing": {"email": "unknown@example.org", "sub": "x"}}},
        {
            "identities": {
                "work": {"email": "work@example.org", "sub": "x"},
                "default": {"email": "WORK@example.org", "sub": "y"},
            }
        },
        {
            "identities": {
                "work": {"email": "work@example.org", "sub": "x"},
                "default": {"email": "other@example.org", "sub": "x"},
            }
        },
    ],
)
def test_invalid_index_never_selects_another_user(invoke, tmp_path, bad):
    path = tmp_path / "accounts.json"
    path.write_text(
        json.dumps({"active": "work", "profiles": {"work": "a" * 32}, **bad})
    )
    assert "Cannot read" in invoke("account", "current", code=2)


def test_ordinary_login_can_run_without_a_writable_keyring(invoke, google, mocker):
    google.vault.clear()
    auth._save_token_to_keyring.side_effect = OSError("locked")
    client = mocker.patch("colab_cli.client.Client")
    client.return_value.list_assignments.return_value = []
    mocker.patch.object(auth.requests, "AuthorizedSession")
    assert "keyring" in invoke("sessions").lower()
    client.return_value.list_assignments.assert_called_once()
    assert not google.vault


def test_userinfo_timeout_does_not_change_accounts(invoke, google, tmp_path):
    import requests

    google.info.side_effect = requests.Timeout("private content")
    output = invoke("account", "add", code=1)
    assert "private content" not in output
    assert "verify" in output
    assert not (tmp_path / "accounts.json").exists()
    assert google.vault == {auth.KEYRING_SERVICE_NAME: "original"}
