# SPDX-License-Identifier: Apache-2.0
"""Local account names and the profile selected for this CLI process."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from typing import NamedTuple

from colab_cli.paths import config_root


class Profile(NamedTuple):
    name: str
    key: str


class AccountError(ValueError):
    """The user must correct an account selection or the local index."""


DEFAULT = Profile("default", "")
selected: Profile | None = None


def current() -> Profile:
    return selected or DEFAULT


@contextmanager
def bind(profile: Profile):
    """Pin selection for the entire command, including the keyring worker threads."""
    global selected
    previous, selected = selected, profile
    try:
        yield
    finally:
        selected = previous


def _name(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff]{0,47}", value
    ):
        raise AccountError(
            "Use 1 to 48 letters, Chinese characters or digits. "
            "Hyphens and underscores are allowed after the first character."
        )
    return value.lower()


def _index() -> Path:
    return Path(config_root()) / "accounts.json"


def load() -> tuple[str, dict[str, str]]:
    """Never fall back to an unrelated account if the index is damaged."""
    path = _index()
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return DEFAULT.name, {}
    try:
        data = json.loads(raw)
        names = data["profiles"]
        active = data["active"]
        if not isinstance(names, dict) or DEFAULT.name in names:
            raise ValueError
        for name, key in names.items():
            if _name(name) != name or not re.fullmatch("[0-9a-f]{32}", key):
                raise ValueError
        if len(set(names.values())) != len(names):
            raise ValueError
        if active != DEFAULT.name and active not in names:
            raise ValueError
        return active, names
    except (KeyError, ValueError, TypeError) as exc:
        raise AccountError(f"Cannot read the account index at {path}.") from exc


def _lookup(name: str, names: dict[str, str]) -> Profile:
    if name == DEFAULT.name:
        return DEFAULT
    if name not in names:
        raise AccountError(f"Unknown account '{name}'. Run 'colab account list'.")
    return Profile(name, names[name])


def resolve(override: str | None = None) -> Profile:
    active, names = load()
    return _lookup(active if override is None else _name(override), names)


def check_session_file(profile: Profile, config: str) -> None:
    """Protect the index and managed session files from cross-account overrides."""
    root = Path(config_root()).resolve()
    path = Path(config).resolve()
    if path in (root / "accounts.json", root / "accounts.json.lock"):
        raise AccountError("The account index cannot be a session file.")
    if path.is_relative_to(root / "accounts"):
        if profile.key and path.is_relative_to(root / "accounts" / profile.key):
            return
        raise AccountError("This session file belongs to another account.")
    if profile.key and path == root / "sessions.json":
        raise AccountError("This session file belongs to the default account.")


def activate(name: str, *, create: bool = False) -> Profile:
    """Serialize alias changes. Readers see either the old or the new index."""
    import tempfile
    import uuid

    from filelock import FileLock, Timeout

    name = _name(name)
    path = _index()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with FileLock(str(path) + ".lock", timeout=5):
            _, names = load()
            if create:
                if name == DEFAULT.name or name in names:
                    raise AccountError(
                        f"Account '{name}' already exists. Run 'colab account switch {name}'."
                    )
                names[name] = uuid.uuid4().hex
            profile = _lookup(name, names)
            record = {"active": profile.name, "profiles": names}
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False
            ) as temp:
                json.dump(record, temp, ensure_ascii=False, indent=2)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                os.replace(temp.name, path)
            return profile
    except Timeout as exc:
        raise AccountError("The account index is busy. Try again.") from exc
