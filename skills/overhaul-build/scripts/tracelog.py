"""tracelog.py: the one trace of a project (release plan section 3; T1 names it tracelog, as the stdlib owns `trace`).

T1 STAND-IN (build-T5-1): only the surface T5's report needs, as T1's brief names it. This commit is dropped when T5
rebases onto T1's branch; T1's TraceEvent, Kind, emit and read replace it unchanged.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Kind(StrEnum):
    CLAIM = "claim"
    BUILD = "build"
    CHECK = "check"
    VERDICT = "verdict"
    LAND = "land"
    REVERT = "revert"
    REFUSE = "refuse"
    HELD = "held"
    DEFER = "defer"
    OVERRULE = "overrule"


@dataclass(frozen=True)
class TraceEvent:
    """T1's shape at its WIP tip: `start` and `end` are epoch seconds; `kind` is None for a legacy name outside the
    ten kinds."""
    kind: Kind | None
    row: str | None = None
    sha: str | None = None
    host: str | None = None
    step: str | None = None
    start: float = 0.0
    end: float | None = None
    outcome: str | None = None
    rule: str | None = None
    inputs: tuple[str, ...] = ()
    run: str | None = None
    lane: str | None = None


def read(path: Path | str, since: float | None = None) -> list[TraceEvent]:
    """Records in T1's on-disk shape (`ts`, `event`, `kind`, then the typed fields), from `since` (epoch) on."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        rec = json.loads(line) if line.strip() else {}
        kind = Kind(rec["kind"]) if rec.get("kind") in Kind.__members__.values() else None
        ev = TraceEvent(kind, *(rec.get(k) for k in ("row", "sha", "host", "step")), float(rec.get("ts") or 0),
                        rec.get("end"), rec.get("outcome"), rec.get("rule"), tuple(rec.get("inputs") or ()),
                        rec.get("run"), rec.get("lane"))
        if rec and (since is None or ev.start >= since):
            out.append(ev)
    return out
