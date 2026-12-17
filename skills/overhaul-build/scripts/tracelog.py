"""tracelog.py: the one trace of a project (release plan section 3; T1 names it tracelog, as the stdlib owns `trace`).

T1 STAND-IN (build-T5-1): only the surface T5's report needs, as T1's brief names it. This commit is dropped when T5
rebases onto T1's branch; T1's TraceEvent, Kind, emit and read replace it unchanged.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path

# Found beside this module with no sys.path write: a script's own folder is on the path, and an importer reached this
# module through the engine folder (a prepend here would shadow fleet-train's own remote.py and dash.py).
import anchors  # HeldWhy, the one held-reason type (N1a)
import fntable  # the one FUNCTIONS reader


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


# ---- the run report (release plan section 3, T5): one pure function over the typed events, one CLI -------------------
# Extension seam: a new number is a Report field filled by its own `_<number>` function and named in `lines`; readers
# (verdict.py's rate, the harness's throughput and devping card) read Report, never the trace file.
MIN_HOURS = 0.25  # a window shorter than this would swing the rate (verdict.py's floor)
SLOWEST = 10


class Outcome(StrEnum):
    """The outcomes the report decides on; a held event's outcome is an anchors.HeldWhy value instead."""
    PASS = "pass"  # a check that passed; any other check outcome is red
    PROVEN = "proven"  # a land or verdict that proved its row
    ADMIT = "admit"  # a `defer admit`: the deferred patch is let through


@dataclass(frozen=True)
class StepRed:
    step: str  # "-" for a check event with no step
    red: int
    runs: int

    @property
    def share(self) -> float:
        return self.red / self.runs


@dataclass(frozen=True)
class Slow:
    kind: Kind
    step: str | None
    row: str | None
    run: str
    seconds: float


@dataclass(frozen=True)
class Held:
    """A row that waits unproven: its FUNCTIONS status cell ("" when FUNCTIONS has no such row), why (None for a
    reason HeldWhy does not name: fail closed, shown as unknown) and the last refuse or held event's rule and inputs."""
    row: str
    status: str
    why: anchors.HeldWhy | None
    rule: str | None
    inputs: tuple[str, ...]
    at: float  # epoch seconds


@dataclass(frozen=True)
class FalseRefusal:
    """A refusal whose same patch (patch-id) later landed with no code change after `because`: an OVERRULE, a DEFER
    admit or a CHECK, the same step passing on the same tree."""
    row: str
    step: str
    rule: str | None
    sha: str
    at: float
    because: Kind


@dataclass(frozen=True)
class Report:
    since: float | None  # epoch seconds, as TraceEvent's start and end
    until: float | None
    hours: float | None  # the window, at least MIN_HOURS; None with no events
    proven: tuple[str, ...]  # rows that reached `proven` in the window, in order
    red: tuple[StepRed, ...]  # per check step, worst share first
    round_median: float | None  # verifier round seconds, from verdict events with an end
    round_p90: float | None
    slowest: tuple[Slow, ...]  # the SLOWEST longest events with an end
    held: tuple[Held, ...]  # by row id
    refusals: int
    false_refusals: tuple[FalseRefusal, ...] = field(default=())

    @property
    def proven_per_h(self) -> float:
        return len(self.proven) / self.hours if self.hours else 0.0

    def to_json(self) -> dict:
        return json.loads(json.dumps(asdict(self)))

    def lines(self) -> list[str]:
        def sec(s):
            return "-" if s is None else f"{s / 60:.1f}m"
        worst = self.red[0] if self.red else None
        out = [f"proven/h {self.proven_per_h:.2f} ({len(self.proven)} rows in {self.hours or 0:.2f} h)",
               "red share " + (f"{worst.share:.0%} worst {worst.step}; " if worst else "none") +
               ", ".join(f"{s.step} {s.red}/{s.runs}" for s in self.red),
               f"verifier round median {sec(self.round_median)} p90 {sec(self.round_p90)}",
               "slowest " + (", ".join(f"{s.kind}:{s.step} {s.row or '-'} {sec(s.seconds)}" for s in self.slowest)
                             or "none")]
        out += [f"held {h.row} [{h.status or 'not in FUNCTIONS'}] {h.why or 'unknown'}: {h.rule} "
                f"({', '.join(h.inputs)})" for h in self.held]
        out.append(f"false refusals {len(self.false_refusals)} of {self.refusals}" +
                   "".join(f"; {f.row} {f.step} {f.rule} after {f.because}" for f in self.false_refusals))
        return out


def _same(sha: str) -> str:
    return sha


def _ended(e: TraceEvent) -> float:
    return e.end or e.start


def _seconds(e: TraceEvent) -> float | None:
    return e.end - e.start if e.end is not None else None


def _proven(events: list[TraceEvent]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(e.row for e in events if e.row and e.outcome == Outcome.PROVEN
                               and e.kind in (Kind.LAND, Kind.VERDICT)))


def _red(events: list[TraceEvent]) -> tuple[StepRed, ...]:
    runs: dict[str, list[int]] = {}
    for e in events:
        if e.kind is Kind.CHECK:
            runs.setdefault(e.step or "-", []).append(e.outcome != Outcome.PASS)
    return tuple(sorted((StepRed(s, sum(r), len(r)) for s, r in runs.items()), key=lambda s: (-s.share, s.step)))


def _rounds(events: list[TraceEvent]) -> tuple[float | None, float | None]:
    secs = sorted(s for e in events if e.kind is Kind.VERDICT and (s := _seconds(e)) is not None)
    if not secs:
        return None, None
    return statistics.median(secs), secs[math.ceil(0.9 * len(secs)) - 1]  # p90: the nearest rank


def _slowest(events: list[TraceEvent]) -> tuple[Slow, ...]:
    timed = [Slow(e.kind, e.step, e.row, e.run, s) for e in events if (s := _seconds(e)) is not None]
    return tuple(sorted(timed, key=lambda s: -s.seconds)[:SLOWEST])


def _why(outcome: str) -> anchors.HeldWhy | None:
    try:
        return anchors.HeldWhy(outcome)
    except ValueError:
        return None


def _held(events: list[TraceEvent], cells: Mapping[str, fntable.FnRow]) -> tuple[Held, ...]:
    """A row whose last held event no proven event follows, and whose FUNCTIONS status is not proven."""
    held: dict[str, TraceEvent] = {}
    said: dict[str, TraceEvent] = {}  # the last refuse or held event per row
    for e in events:
        if not e.row:
            continue
        if e.kind is Kind.HELD:
            held[e.row] = e
        elif e.outcome == Outcome.PROVEN and e.kind in (Kind.LAND, Kind.VERDICT):
            held.pop(e.row, None)
        if e.kind in (Kind.HELD, Kind.REFUSE):
            said[e.row] = e
    out = []
    for row in sorted(held):
        status = cells[row].status if row in cells else ""
        if status != "proven":
            last = said[row]
            out.append(Held(row, status, _why(held[row].outcome), last.rule, last.inputs, last.start))
    return tuple(out)


def _excuse(refused: TraceEvent, between: Iterable[TraceEvent]) -> Kind | None:
    """The first event in `between` (same row) that lets the refused patch through unchanged."""
    for e in between:
        if e.kind is Kind.OVERRULE or (e.kind is Kind.DEFER and e.outcome == Outcome.ADMIT) or (
                e.kind is Kind.CHECK and e.step == refused.step and e.sha == refused.sha and e.outcome == Outcome.PASS):
            return e.kind
    return None


def _false_refusals(events: list[TraceEvent], patch_id: Callable[[str], str],
                    since: float | None) -> tuple[FalseRefusal, ...]:
    """The refusals from `since` on that were false; what followed each is read from every later event."""
    out = []
    for i, r in enumerate(events):
        if r.kind is not Kind.REFUSE or not r.row or not r.sha or (since is not None and r.start < since):
            continue  # no sha: no patch to call the same
        later = [e for e in events[i + 1:] if e.row == r.row]
        land = next((j for j, e in enumerate(later) if e.kind is Kind.LAND), None)
        if land is None or not later[land].sha or patch_id(later[land].sha) != patch_id(r.sha):
            continue  # never landed, or landed changed: a true refusal
        because = _excuse(r, later[:land])
        if because is not None:
            out.append(FalseRefusal(r.row, r.step, r.rule, r.sha, r.start, because))
    return tuple(out)


def report(events: Iterable[TraceEvent], cells: Mapping[str, fntable.FnRow], since: float | None = None, *,
           until: float | None = None, patch_id: Callable[[str], str] = _same) -> Report:
    """The run report of `events` (the whole trace): the rates, red shares, rounds, slowest steps and refusals of
    the events starting at or after `since` up to `until` (default: the last one's end), both epoch seconds; why each
    held row waits and what followed a refusal read every event. `cells`: the FUNCTIONS rows by id
    (fntable.FnTable.by_id). `patch_id(sha)`: the patch a commit carries, from its owner (fleet-train trunk's receipts
    know it; the event has no patch field yet); the default, the sha itself, sees a rebased patch as changed, so the
    CLI undercounts false refusals across a rebase."""
    evs = sorted(events, key=lambda e: e.start)
    win = [e for e in evs if since is None or e.start >= since]  # the rates' window; held and landings read all
    if not win:
        return Report(since, until, None, (), (), None, None, (), _held(evs, cells), 0)
    until = until or max(_ended(e) for e in win)
    hours = max((until - (win[0].start if since is None else since)) / 3600, MIN_HOURS)
    median, p90 = _rounds(win)
    return Report(since, until, hours, _proven(win), _red(win), median, p90, _slowest(win), _held(evs, cells),
                  sum(e.kind is Kind.REFUSE for e in win), _false_refusals(evs, patch_id, since))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tracelog.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report", help="the run report over one trace file")
    rp.add_argument("--repo", default=".")
    rp.add_argument("--log", help="the trace file (default <repo>/.overhaul/log.jsonl)")
    rp.add_argument("--functions", help=f"FUNCTIONS (default <repo>/{anchors.FUNCTIONS_DEFAULT})")
    rp.add_argument("--since", type=lambda s: dt.datetime.fromisoformat(s).timestamp(), help="ISO time")
    rp.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    try:
        cells = fntable.read(Path(a.functions or repo / anchors.FUNCTIONS_DEFAULT).read_text(encoding="utf-8")).by_id()
        rep = report(read(Path(a.log or repo / ".overhaul" / "log.jsonl")), cells, a.since)  # the whole trace
    except (OSError, fntable.FnTableError) as err:  # fail closed: no report from an unreadable trace or FUNCTIONS
        print(f"tracelog.py report: {err}", file=sys.stderr)
        return 2
    print(json.dumps(rep.to_json(), indent=1) if a.json else "\n".join(rep.lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
