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

"""Lightweight definitions shared by the CLI and its network clients."""

from enum import Enum
from typing import Optional, Union

COLAB_CLIENT_AGENT_HEADER = {
    "key": "X-Colab-Client-Agent",
    "value": "colab-cli",
}


class AuthProvider(str, Enum):
    """Authentication strategy for talking to the Colab backend.

    Values are the lowercase strings accepted by the global ``--auth`` flag.
    """

    OAUTH2 = "oauth2"
    ADC = "adc"


class Accelerator(str, Enum):
    NONE = "NONE"
    G4 = "G4"
    T4 = "T4"
    L4 = "L4"
    A100 = "A100"
    H100 = "H100"
    V5E1 = "V5E1"
    V6E1 = "V6E1"


class Variant(str, Enum):
    DEFAULT = "DEFAULT"
    GPU = "GPU"
    TPU = "TPU"


class Shape(int, Enum):
    STANDARD = 0
    HIGH_RAM = 1


# Accelerators that offer a distinct high-RAM shape (shape=hm) on /tun/m/assign;
# all other accelerators only have a single shape and reject shape=hm with HTTP 400.
HIGH_MEM_MACHINES = frozenset({Accelerator.NONE, Accelerator.T4, Accelerator.A100})


def resolve_assign_shape(
    accelerator: Optional[Accelerator],
    *,
    high_mem: bool = False,
) -> Shape:
    """Map CLI intent to the machine shape for /tun/m/assign.

    Returns ``Shape.HIGH_RAM`` when high memory was requested and the
    accelerator supports a choice; otherwise ``Shape.STANDARD``.
    """
    if high_mem and (accelerator is None or accelerator in HIGH_MEM_MACHINES):
        return Shape.HIGH_RAM
    return Shape.STANDARD


def shape_display_label(shape: Union[Shape, str, int, None]) -> str:
    """Human-friendly label for sessions/status output."""
    if shape in (Shape.HIGH_RAM, "HIGH_RAM", 1):
        return "High-RAM"
    return "Standard"
