# SPDX-License-Identifier: Apache-2.0
"""Map Google identities and local aliases to isolated CLI profiles."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from typing import NamedTuple

from colab_cli.paths import config_root


class AccountError(ValueError):
    """The user must correct an account selection or the local index."""


class Identity(NamedTuple):
    sub: str
    email: str

    @classmethod
    def parse(cls, sub, email):
        if not (
            isinstance(sub, str)
            and re.fullmatch(r"[!-~]{1,255}", sub)
            and isinstance(email, str)
            and len(email) <= 254
            and re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_{}|~-]+@[a-zA-Z0-9.-]+", email)
        ):
            raise AccountError("Google account ID or email address is invalid.")
        return cls(sub, email.lower())


class Profile(NamedTuple):
    name: str
    key: str
    identity: Identity | None = None

    @property
    def label(self) -> str:
        return self.identity.email if self.identity else self.name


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


class Index:
    """Keep the original active/profile fields readable by earlier clients."""

    def __init__(self):
        self.active = DEFAULT.name
        self.profiles = {DEFAULT.name: DEFAULT}
        self.aliases: dict[str, str] = {}

    def resolve(self, selector: str) -> Profile:
        if "@" in selector:
            for profile in self.profiles.values():
                if profile.identity and profile.identity.email == selector.lower():
                    return profile
        else:
            name = _name(selector)
            if profile := self.profiles.get(self.aliases.get(name, name)):
                return profile
        raise AccountError("Unknown account. Run 'colab account list'.")

    def add(self, name: str | None = None) -> Profile:
        import uuid

        key = uuid.uuid4().hex
        name = _name(name) if name is not None else f"acct-{key}"
        self.check_available(name)
        profile = Profile(name, key)
        self.profiles[name] = profile
        return profile

    def check_available(self, name: str):
        if name in self.profiles or name in self.aliases:
            raise AccountError(
                f"Account '{name}' already exists. Run 'colab account switch {name}'."
            )

    def describe(self, profile: Profile) -> str:
        names = [a for a, owner in self.aliases.items() if owner == profile.name]
        if profile.identity and profile.name != f"acct-{profile.key}":
            names.insert(0, profile.name)
        return f"{profile.label} ({', '.join(names)})" if names else profile.label

    def associate(self, identity: Identity, target: Profile | None) -> Profile:
        """A new login selects by subject. An existing profile cannot change owners."""
        if target is not None:
            saved = self.profiles.get(target.name)
            if saved is None or saved.key != target.key:
                raise AccountError("The selected account changed. Try again.")
            if saved.identity and saved.identity.sub != identity.sub:
                raise AccountError(
                    f"You chose a different Google account. Sign in as {saved.label} "
                    "or run 'colab account add'."
                )
        for other in self.profiles.values():
            if not other.identity:
                continue
            if other.identity.sub == identity.sub:
                if target is not None and target.name != other.name:
                    raise AccountError(
                        f"Already registered. Run 'colab account switch {other.label}'."
                    )
                target = other
            elif other.identity.email == identity.email:
                raise AccountError("This email belongs to a different Google account.")
        profile = (target or self.add())._replace(identity=identity)
        self.profiles[profile.name] = profile
        return profile

    def record(self):
        return {
            "active": self.active,
            "profiles": {p.name: p.key for p in self.profiles.values() if p.key},
            "identities": {
                p.name: p.identity._asdict()
                for p in self.profiles.values()
                if p.identity
            },
            "aliases": self.aliases,
        }


def load() -> Index:
    """Never fall back to an unrelated account if the index is damaged."""
    path = _index()
    index = Index()
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return index
    try:
        data = json.loads(raw)
        names = data["profiles"]
        index.active = data["active"]
        if not isinstance(names, dict) or DEFAULT.name in names:
            raise ValueError
        for name, key in names.items():
            if _name(name) != name or not re.fullmatch("[0-9a-f]{32}", key):
                raise ValueError
            index.profiles[name] = Profile(name, key)
        if len(set(names.values())) != len(names):
            raise ValueError
        if index.active not in index.profiles:
            raise ValueError
        aliases = data.get("aliases", {})
        identities = data.get("identities", {})
        if not isinstance(aliases, dict) or not isinstance(identities, dict):
            raise ValueError
        for alias, name in aliases.items():
            if _name(alias) != alias or name not in index.profiles:
                raise ValueError
            index.check_available(alias)
            index.aliases[alias] = name
        for name, identity in identities.items():
            index.associate(
                Identity.parse(identity["sub"], identity["email"]), index.profiles[name]
            )
        return index
    except (KeyError, ValueError, TypeError) as exc:
        raise AccountError(f"Cannot read the account index at {path}.") from exc


def resolve(override: str | None = None) -> Profile:
    index = load()
    return index.resolve(index.active if override is None else override)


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


@contextmanager
def _edit():
    """Serialize changes. Readers see either the old or the new index."""
    import tempfile

    from filelock import FileLock, Timeout

    path = _index()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with FileLock(str(path) + ".lock", timeout=5):
            index = load()
            yield index
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False
            ) as temp:
                json.dump(index.record(), temp, ensure_ascii=False, indent=2)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                os.replace(temp.name, path)
    except Timeout as exc:
        raise AccountError("The account index is busy. Try again.") from exc


def activate(name: str, *, create: bool = False) -> Profile:
    with _edit() as index:
        profile = index.add(name) if create else index.resolve(name)
        index.active = profile.name
        return profile


def add_alias(selector: str, alias: str) -> Profile:
    alias = _name(alias)
    with _edit() as index:
        profile = index.resolve(selector)
        index.check_available(alias)
        index.aliases[alias] = profile.name
        return profile


@contextmanager
def link(identity: Identity, target: Profile | None):
    """Publish the mapping only after credentials have been stored successfully."""
    with _edit() as index:
        profile = index.associate(identity, target)
        if target is None:
            index.active = profile.name
        yield profile
