"""Typed seams to unbuilt steps (PB14, N77); each swaps for its step's names."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import stack

    Mode = stack.StackMode | str


class NotBuilt(RuntimeError):
    def __init__(self, step: str, what: str):
        super().__init__(f"{what} needs {step}, not built on this base")
        self.step = step


# SEAM(PB4s): StackMode.STUBS, buildable(stubbed), the stub index.
STUBS = "stubs"


def load_mode(value: object) -> Mode:
    import stack
    return STUBS if value == STUBS else stack.StackMode.load(value)


def buildable(deps: Mapping[str, stack.DepState], mode: Mode, stubbed: Mapping[str, bool]) -> bool:
    if mode == STUBS:
        raise NotBuilt("PB4s", "stubs mode")
    import stack
    return stack.buildable(deps, mode)


def stubbed(row: str, deps: Iterable[str]) -> Mapping[str, bool]:
    raise NotBuilt("PB4s", "the stub index")


# SEAM(PB5): index_api's; no item index here.
@dataclass(frozen=True)
class ForeignItem:
    item: str
    owner: str


def items_overlap(a: str, b: str) -> bool | None:
    return None


def foreign_items(tree: Path, base: str, head: str, row: str) -> list[ForeignItem]:
    return []


# SEAM(PB16): anchors.red_kind: a StubRed's dep, else None.
def stub_red(node: str, log: str, row: str) -> str | None:
    return None


# SEAM(PB18v): own_proof's failed ids; Landing's held set.
def own_fails(sha: str) -> Mapping[str, Sequence[str]]:
    return {}


def land_held(held: Mapping[str, Sequence[str]]) -> None:
    raise NotBuilt("PB18v", "a held landing")
