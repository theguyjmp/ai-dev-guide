"""tracereport.py: the run report (RELEASE-harness-next section 3, step T5), the one owner of trace reports: one pure
function, `report`, over tracelog.read's typed events and the FUNCTIONS rows, and one CLI, `tracereport.py report`.
Its own module so tracelog, the writer, imports no scanner module (anchors, fntable) and ships to a host alone (T7).

Every join between events is on patch_id, never row (N65: trunk pushes carry no row); a row is only an output label
and the FUNCTIONS key. Extension seam: a new number is a Report field filled by its own `_<number>` function and named
in `lines`; readers (verdict.py's rate, the harness's throughput and devping card) read Report, never a trace file.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

import anchors  # beside this script: HeldWhy, the one held-reason type (N1a)
import fntable  # beside this script: the one FUNCTIONS reader
from tracelog import Kind, Search, TagCall, TraceEvent, VocabGap, payload, read, untyped  # beside: the one trace reader

MIN_HOURS = 0.25  # a window shorter than this would swing the rate (verdict.py's floor)
SLOWEST = 10
TOP_GAPS = 10  # the vocabulary grows from this list by a reviewed edit (function-tags plan section 7)
CACHE_HOUR_S = 3600  # a tag call with another this close before it reads the whole prefix (plan section 3)


class Outcome(StrEnum):
    """The outcomes the report decides on; a held event's outcome is an anchors.HeldWhy value instead.

    tags: enum, outcomes, pass, admit, report, check result, held, defer, string enum, trace, decision, verdict @@
    """
    PASS = "pass"  # a check that passed; any other check outcome is red
    ADMIT = "admit"  # a `defer admit`: the deferred change is let through


@dataclass(frozen=True)
class StepRed:
    """Red count and run count of one check step.

    tags: dataclass, red share, check step, runs, red count, failure rate, report row, per step, share, trace report
    """
    step: str  # "-" for a check event with no step
    red: int
    runs: int

    @property
    def share(self) -> float:
        """Share of runs of this step that were red.

        tags: share, red rate, ratio, red over runs, failure rate, property, check step, fraction, percentage, statistic @@
        """
        return self.red / self.runs


@dataclass(frozen=True)
class Slow:
    """One slow event with its step, row, run and seconds.

    tags: dataclass, slow step, seconds, duration, row, run, kind, step, slowest, timing, trace event, report
    """
    kind: Kind | None
    step: str | None
    row: str | None
    run: str | None
    seconds: float


@dataclass(frozen=True)
class Held:
    """A change that waits unverified: its row, the row's FUNCTIONS status cell ("" when FUNCTIONS has no such row),
    why (None for a reason HeldWhy does not name: fail closed, shown as unknown) and the rule and inputs of the
    change's last refuse or held event.

    tags: dataclass, held change, waiting, unverified, row status, held reason, refuse event, rule, inputs, report, fail closed, trace @@
    """
    row: str | None
    status: str
    why: anchors.HeldWhy | None
    rule: str | None
    inputs: tuple[str, ...]
    at: float  # epoch seconds


@dataclass(frozen=True)
class FalseRefusal:
    """A refusal whose change (the same patch_id: no code change) later landed after `because`: an OVERRULE, a DEFER
    admit or a CHECK, the refused step passing on the same change.

    tags: dataclass, false refusal, overruled, refused then landed, patch id, rule, step, admit, check passed, report, trace, defect @@
    """
    row: str | None
    step: str | None
    rule: str | None
    patch_id: str
    at: float
    because: Kind


@dataclass(frozen=True)
class Count:
    """How many events share a key: a row ("-" for none), a rule or a word.

    tags: dataclass, count, key, events, tally, rule, row, word, report, group by, frequency
    """
    key: str
    n: int


@dataclass(frozen=True)
class Unreadable:
    """How many read records name `kind` but fail its schema (tracelog.untyped), by why: counted, never no event.

    tags: dataclass, unreadable, untyped, record, kind, why, schema, count, loud, legacy, payload missing, report
    """
    kind: Kind
    why: str
    n: int


@dataclass(frozen=True)
class TagCost:
    """A tag run's calls and TagCall's sums (run "-" for calls with none).

    tags: dataclass, tag run, calls, items, input tokens, output tokens, cost, llm usage, report, per run, totals @@
    """
    run: str
    calls: int
    items: int
    input: int
    output: int
    cache_write: int
    cache_read: int
    ms: int


@dataclass(frozen=True)
class UnderPrefix:
    """A tag call that read less than its prefix while another call ran less than CACHE_HOUR_S before it.

    tags: dataclass, cache, prefix, cache read, under read, tag call, cache hour, prompt caching, report, defect, miss @@
    """
    run: str | None
    at: float
    cache_read: int
    prefix: int


@dataclass(frozen=True)
class Report:
    """The run report: rates, red shares, rounds, slow steps and held changes.

    tags: dataclass, run report, trace, proven rows, red shares, rounds, slowest steps, refusals, held changes, window, hours, metrics, summary @@
    """
    since: float | None  # epoch seconds, as TraceEvent's start and end
    until: float | None
    hours: float | None  # the window, at least MIN_HOURS; None with no events
    proven: tuple[str, ...]  # rows whose change has a land and a verified event, by verification time (N57)
    red: tuple[StepRed, ...]  # per check step, worst share first
    pushes: StepRed  # every checked change (step "*"): red when any of its checks is red
    round_median: float | None  # verifier round seconds, from verified events with an end
    round_p90: float | None
    slowest: tuple[Slow, ...]  # the SLOWEST longest events with an end
    held: tuple[Held, ...]  # by row
    refusals: int
    false_refusals: tuple[FalseRefusal, ...]
    defects: int
    searches: tuple[Count, ...] = ()  # per row, most first
    refusal_rules: tuple[Count, ...] = ()  # refuse events per rule, most first
    gaps: tuple[Count, ...] = ()  # the TOP_GAPS vocab_gap words, most first
    tag_cost: tuple[TagCost, ...] = ()  # per run
    under_prefix: tuple[UnderPrefix, ...] = ()
    unreadable: tuple[Unreadable, ...] = ()  # the window's records their kind's schema refuses, most first

    @property
    def proven_per_h(self) -> float:
        """Rows proven per hour over the report window.

        tags: proven per hour, throughput, rate, rows, window hours, divide, property, speed, metric, productivity @@
        """
        return len(self.proven) / self.hours if self.hours else 0.0

    @property
    def red_share(self) -> float | None:
        """The push red share: red checked changes over all of them; None with no check.

        tags: red share, pushes, checked changes, ratio, failure rate, none if no check, property, metric, quality, statistic @@
        """
        return self.pushes.share if self.pushes.runs else None

    def to_json(self) -> dict:
        """The fields, and the shares and rate derived from them, so no reader derives them again.

        tags: json, serialize, asdict, derived fields, shares, rate, export, dict, report, machine readable, output @@
        """
        out = json.loads(json.dumps(asdict(self)))
        for step, red in zip(out["red"], self.red):
            step["share"] = red.share
        return out | {"proven_per_h": self.proven_per_h, "red_share": self.red_share}

    def lines(self) -> list[str]:
        """Render the run report as printable text lines.

        tags: format, render, text lines, report, proven per hour, red share, verifier round median, human readable, summary, print, output
        """
        def sec(s: float | None) -> str:
            return "-" if s is None else f"{s / 60:.1f}m"
        out = [f"proven/h {self.proven_per_h:.2f} ({len(self.proven)} rows in {self.hours or 0:.2f} h)",
               "red share " + (f"{self.red_share:.0%} of {self.pushes.runs} pushes; " +
                               ", ".join(f"{s.step} {s.red}/{s.runs}" for s in self.red) if self.red else "none"),
               f"verifier round median {sec(self.round_median)} p90 {sec(self.round_p90)}",
               "slowest " + (", ".join(f"{s.kind or '-'}:{s.step} {s.row or '-'} {sec(s.seconds)}"
                                       for s in self.slowest) or "none")]
        out += [f"held {h.row or '-'} [{h.status or 'not in FUNCTIONS'}] {h.why or 'unknown'}: {h.rule} "
                f"({', '.join(h.inputs)})" for h in self.held]
        out.append(f"false refusals {len(self.false_refusals)} of {self.refusals}" +
                   "".join(f"; {f.row or '-'} {f.step} {f.rule} after {f.because}" for f in self.false_refusals))
        out.append(f"defects {self.defects}")

        def counts(cs: tuple[Count, ...]) -> str:
            return ", ".join(f"{c.key} {c.n}" for c in cs) or "none"
        out += [f"searches per row {counts(self.searches)}", f"refusals by rule {counts(self.refusal_rules)}",
                f"top gap words {counts(self.gaps)}",
                "tag cost " + ("; ".join(f"{t.run}: {t.calls} calls, {t.items} items, tokens in {t.input} out "
                                         f"{t.output} cache write {t.cache_write} read {t.cache_read}, "
                                         f"{t.ms / 1000:.1f}s" for t in self.tag_cost) or "none"),
                "reads under the prefix " + (", ".join(f"{u.run or '-'} {u.cache_read}/{u.prefix}"
                                                       for u in self.under_prefix) or "none"),
                f"unreadable records {sum(u.n for u in self.unreadable)}" +
                "".join(f"{';' if i else ':'} {u.kind} {u.n} ({u.why})" for i, u in enumerate(self.unreadable))]
        return out


class _Changes:
    """The events joined on patch_id: the one join of the report (N65). A change's row is the first row any of its
    events names (a trunk push names none; its land or claim does)."""

    def __init__(self, events: list[TraceEvent]) -> None:
        self.of: dict[str, list[TraceEvent]] = {}
        for e in events:
            if e.patch_id:
                self.of.setdefault(e.patch_id, []).append(e)

    def row(self, e: TraceEvent) -> str | None:
        """Row id of an event, taken from a sibling event of the same change if needed.

        tags: row lookup, event, patch id, change, fallback, related events, trace, row id, resolve, find owner row @@
        """
        return e.row or next((o.row for o in self.of.get(e.patch_id or "", ()) if o.row), None)

    def landed(self, patch_id: str) -> bool:
        """Whether a change with this patch id has a land event.

        tags: landed, patch id, land event, predicate, change, trace, any, kind land, check, merged
        """
        return any(o.kind is Kind.LAND for o in self.of.get(patch_id, ()))


def _ended(e: TraceEvent) -> float:
    return e.end or e.start


def _seconds(e: TraceEvent) -> float | None:
    return e.end - e.start if e.end is not None else None


def _proven(win: list[TraceEvent], changes: _Changes) -> tuple[str, ...]:
    """Rows of the changes verified in the window that also landed, in verification order."""
    return tuple(dict.fromkeys(row for e in win if e.kind is Kind.VERIFIED and e.patch_id
                               and changes.landed(e.patch_id) and (row := changes.row(e))))


def _red(win: list[TraceEvent]) -> tuple[StepRed, ...]:
    runs: dict[str, list[bool]] = {}
    for e in win:
        if e.kind is Kind.CHECK:
            runs.setdefault(e.step or "-", []).append(e.outcome != Outcome.PASS)
    return tuple(sorted((StepRed(s, sum(r), len(r)) for s, r in runs.items()), key=lambda s: (-s.share, s.step)))


def _pushes(win: list[TraceEvent]) -> StepRed:
    """The checked changes, joined on patch_id (a check with none is a change of its own), and the red ones."""
    red: dict[object, bool] = {}
    for e in win:
        if e.kind is Kind.CHECK:
            key = e.patch_id or id(e)
            red[key] = red.get(key, False) or e.outcome != Outcome.PASS
    return StepRed("*", sum(red.values()), len(red))


def _rounds(win: list[TraceEvent]) -> tuple[float | None, float | None]:
    secs = sorted(s for e in win if e.kind is Kind.VERIFIED and (s := _seconds(e)) is not None)
    if not secs:
        return None, None
    return statistics.median(secs), secs[math.ceil(0.9 * len(secs)) - 1]  # p90: the nearest rank


def _slowest(win: list[TraceEvent], changes: _Changes) -> tuple[Slow, ...]:
    timed = [Slow(e.kind, e.step, changes.row(e), e.run, s) for e in win if (s := _seconds(e)) is not None]
    return tuple(sorted(timed, key=lambda s: -s.seconds)[:SLOWEST])


def _why(outcome: str | None) -> anchors.HeldWhy | None:
    try:
        return anchors.HeldWhy(outcome)
    except ValueError:
        return None


def _held(evs: list[TraceEvent], changes: _Changes, cells: Mapping[str, fntable.FnRow]) -> tuple[Held, ...]:
    """Each row's last held change that no later verified event of the same change follows, unless FUNCTIONS, the
    committed truth, says the row is proven. A held event with no patch_id never clears from the trace."""
    waiting: dict[object, TraceEvent] = {}
    said: dict[object, TraceEvent] = {}  # the last refuse or held event per change
    for e in evs:
        key = e.patch_id or id(e)
        if e.kind is Kind.HELD:
            waiting[key] = e
        elif e.kind is Kind.VERIFIED:
            waiting.pop(key, None)
        if e.kind in (Kind.HELD, Kind.REFUSE):
            said[key] = e
    by_row: dict[str | None, Held] = {}
    for key, e in sorted(waiting.items(), key=lambda held: held[1].start):  # a row's later hold overwrites
        row = changes.row(e)
        status = cells[row].status if row in cells else ""
        if status != "proven":
            last = said[key]
            by_row[row] = Held(row, status, _why(e.outcome), last.rule, last.inputs, last.start)
    return tuple(by_row[r] for r in sorted(by_row, key=lambda r: (r is None, r or "")))


def _excuse(refused: TraceEvent, between: Iterable[TraceEvent]) -> Kind | None:
    """The first event of the refused change in `between` that lets it through unchanged: a rerun counts only on the
    same tree (the refused sha), so the change passing on another base is no excuse."""
    for e in between:
        if e.kind is Kind.OVERRULE or (e.kind is Kind.DEFER and e.outcome == Outcome.ADMIT) or (
                e.kind is Kind.CHECK and e.step == refused.step and e.outcome == Outcome.PASS
                and refused.sha is not None and e.sha == refused.sha):
            return e.kind
    return None


def _false_refusals(evs: list[TraceEvent], changes: _Changes, since: float | None) -> tuple[FalseRefusal, ...]:
    """The refusals from `since` on whose change later landed after an excuse; what followed each is read from every
    later event of the same patch_id. A refusal with no patch_id has no change to follow: never counted false."""
    out = []
    for r in evs:
        if r.kind is not Kind.REFUSE or not r.patch_id or (since is not None and r.start < since):
            continue
        change = changes.of[r.patch_id]
        later = change[next(i for i, e in enumerate(change) if e is r) + 1:]
        land = next((i for i, e in enumerate(later) if e.kind is Kind.LAND), None)
        because = None if land is None else _excuse(r, later[:land])
        if because is not None:
            out.append(FalseRefusal(changes.row(r), r.step, r.rule, r.patch_id, r.start, because))
    return tuple(out)


def _counts(keys: Iterable[str], top: int | None = None) -> tuple[Count, ...]:
    return tuple(Count(k, n) for k, n in sorted(Counter(keys).items(), key=lambda kn: (-kn[1], kn[0]))[:top])


def _unreadable(win: list[TraceEvent]) -> tuple[Unreadable, ...]:
    bad = Counter(u for e in win if (u := untyped(e)) is not None)
    return tuple(Unreadable(u.kind, u.why, n) for u, n in sorted(bad.items(), key=lambda un: (-un[1], un[0].kind,
                                                                                               un[0].why)))


def _tag_cost(win: list[TraceEvent]) -> tuple[TagCost, ...]:
    runs: dict[str, list[TagCall]] = {}
    for e in win:
        if isinstance(c := payload(e), TagCall):
            runs.setdefault(e.run or "-", []).append(c)
    sums = ("items", "input", "output", "cache_write", "cache_read", "ms")
    return tuple(TagCost(run, len(cs), **{f: sum(getattr(c, f) for c in cs) for f in sums})
                 for run, cs in sorted(runs.items()))


def _under_prefix(evs: list[TraceEvent], since: float | None) -> tuple[UnderPrefix, ...]:
    """The window's tag calls under their prefix that are not the first of their hour (any earlier call counts)."""
    calls = [(e, c) for e in evs if isinstance(c := payload(e), TagCall)]
    return tuple(UnderPrefix(e.run, e.start, c.cache_read, c.prefix) for i, (e, c) in enumerate(calls)
                 if (since is None or e.start >= since) and c.under_prefix
                 and i and e.start - calls[i - 1][0].start < CACHE_HOUR_S)


def report(events: Iterable[TraceEvent], cells: Mapping[str, fntable.FnRow], since: float | None = None, *,
           until: float | None = None) -> Report:
    """The run report of `events` (whole traces, as `read` returns them; several files' events may be mixed): the
    rates, red shares, rounds, slowest steps, refusals and defects of the events starting at or after `since` up to
    `until` (default: the last one's end), both epoch seconds; why each held change waits and what followed a refusal
    read every event. `cells`: the FUNCTIONS rows by id (fntable.FnTable.by_id).

    tags: run report, trace events, red share, rounds, slowest steps, refusals, held changes, false refusals, time window, rates, proven per hour, function rows, analysis @@
    """
    evs = sorted(events, key=lambda e: e.start)  # stable: one file's events with one start keep their order
    changes = _Changes(evs)
    win = [e for e in evs if since is None or e.start >= since]  # the rates' window; held and landings read all
    if not win:
        return Report(since, until, None, (), (), StepRed("*", 0, 0), None, None, (), _held(evs, changes, cells), 0,
                      (), 0)
    until = until or max(_ended(e) for e in win)
    hours = max((until - (win[0].start if since is None else since)) / 3600, MIN_HOURS)
    median, p90 = _rounds(win)
    return Report(since, until, hours, _proven(win, changes), _red(win), _pushes(win), median, p90,
                  _slowest(win, changes),
                  _held(evs, changes, cells), sum(e.kind is Kind.REFUSE for e in win),
                  _false_refusals(evs, changes, since), sum(e.kind is Kind.DEFECT for e in win),
                  searches=_counts(e.row or "-" for e in win if isinstance(payload(e), Search)),
                  refusal_rules=_counts(e.rule or "-" for e in win if e.kind is Kind.REFUSE),
                  gaps=_counts((g.word for e in win if isinstance(g := payload(e), VocabGap)), TOP_GAPS),
                  tag_cost=_tag_cost(win), under_prefix=_under_prefix(evs, since), unreadable=_unreadable(win))


def _report_cli(a) -> int:
    """`report`: every trace file named (default the project's drive log), read whole with its archives."""
    repo = Path(a.repo)
    traces = [Path(t) for t in a.trace or [repo / ".overhaul" / "log.jsonl"]]
    try:
        missing = [str(t) for t in traces if not t.exists()]  # a file, or a dir of process files
        if missing:  # fail closed: a mistyped path is no empty report
            raise FileNotFoundError(f"no trace file {', '.join(missing)}")
        cells = fntable.read(Path(a.functions or repo / anchors.FUNCTIONS_DEFAULT).read_text(encoding="utf-8")).by_id()
        rep = report([e for t in traces for e in read(t, archived=True).events], cells, a.since)
    except (OSError, fntable.FnTableError) as err:  # fail closed: no report from an unreadable trace or FUNCTIONS
        print(f"tracereport.py report: {err}", file=sys.stderr)
        return 2
    print(json.dumps(rep.to_json(), indent=1) if a.json else "\n".join(rep.lines()))
    return 0


def main(argv: list[str] | None = None) -> int:
    """py -3 tracereport.py report [--trace T]... [--repo R] [--functions F] [--since ISO] [--json]
    Prints the run report (exit 2, no report, on a missing trace or an unreadable FUNCTIONS).

    tags: cli, entry point, trace report, argparse, trace files, repo, functions, since, json, print report, exit code, command line, subcommand
    """
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="the run report over a project's trace files (RELEASE-harness-next "
                                             "section 3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rep = sub.add_parser("report", help="the run report over the project's trace files")
    rep.add_argument("--trace", action="append",
                     help="a trace file or process files' dir, once each (default <repo>/.overhaul/log.jsonl)")
    rep.add_argument("--repo", default=".")
    rep.add_argument("--functions", help=f"FUNCTIONS (default <repo>/{anchors.FUNCTIONS_DEFAULT})")
    rep.add_argument("--since", type=lambda s: datetime.fromisoformat(s).timestamp(), help="ISO time")
    rep.add_argument("--json", action="store_true")
    return _report_cli(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
