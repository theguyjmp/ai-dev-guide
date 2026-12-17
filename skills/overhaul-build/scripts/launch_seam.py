"""launch_seam.py: the one place the skill's spawns reach two owners that are not built yet (function-tags.md 8a, 8d).

TG13p owns `worker.Role` and `worker.spawn_env(launch, role)`; TG14s owns `codesearch.Repo` and
`codesearch.mcp_config(repos)`. Until they land, the spawns (fleet-train batch_review and remote.py, supervise's agents,
feasibility's agent) call these stubs, so each one names its launch row and carries a search config today. The stacker
replaces each SEAM block with an import of its owner; no caller changes. Tests fake both through this module.
"""
from __future__ import annotations

from enum import StrEnum
from typing import NamedTuple, Sequence

PRODUCT_REPO = "product"  # the codesearch key of the product tree a spawn searches (fleet-train)


# SEAM(TG13p): replace this block with `from worker import Role, spawn_env`.
class Role(StrEnum):
    """The roles the skill's spawns name; TG13p's worker.Role holds every role."""
    BUILD = "build"
    REVIEW = "review"
    PLAN_FIX = "plan_fix"
    FEASIBILITY = "feasibility"


def spawn_env(launch: str, role: Role) -> dict[str, str]:
    """The variables a `claude` spawn of launch row `launch` carries. Stub: TG13p checks the row and role."""
    return {"OVERHAUL_LAUNCH": launch, "OVERHAUL_ROLE": str(role)}


# SEAM(TG14s): replace this block with `from codesearch import Repo, mcp_config`.
class Repo(NamedTuple):
    """One repo the codesearch server serves (8a): read through `git show <ref>:<path>` of git_dir."""
    key: str
    git_dir: str
    ref: str
    fetch: bool


def mcp_config(repos: Sequence[Repo]) -> dict:
    """The `--mcp-config` object holding the codesearch server for repos. Stub: no server until TG14s."""
    del repos  # the stub serves nothing; TG14s writes one `--repo` per entry
    return {"mcpServers": {}}
