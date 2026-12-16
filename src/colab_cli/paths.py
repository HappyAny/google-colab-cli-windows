# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Locations and file permissions for the local Colab profile."""

import contextlib
import os
from pathlib import Path
import sys

_OWNER_ONLY_MODE = 0o600


def is_portable() -> bool:
    return (Path(sys.executable).parent / "colab-portable").is_file()


def config_root() -> str:
    """Keep existing profiles in place. New Windows profiles use LocalAppData."""
    if override := os.environ.get("COLAB_CLI_HOME"):
        return os.path.abspath(os.path.expanduser(override))
    legacy = os.path.expanduser("~/.config/colab-cli")
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or os.path.isdir(legacy):
        return legacy
    target = os.path.join(local, "colab-cli") if local else legacy
    if is_portable() and not os.path.isdir(target):
        try:
            os.makedirs(target, mode=0o700, exist_ok=True)
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            return str(Path(sys.executable).parent.parent / "data")
    return target


def config_dir() -> str:
    """The original profile keeps its files in place."""
    from colab_cli.accounts import current

    base = config_root()
    key = current().key
    return os.path.join(base, "accounts", key) if key else base


def private_opener(path: str, flags: int) -> int:
    """Opens `path` for `open(opener=...)` and returns its file descriptor.

    POSIX files use mode 0600. Windows files inherit the directory ACL.
    """
    return os.open(path, flags, _OWNER_ONLY_MODE)


def make_private(path: str) -> None:
    """Tighten POSIX permissions. Windows chmod only toggles read-only mode."""
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        os.chmod(path, _OWNER_ONLY_MODE)
