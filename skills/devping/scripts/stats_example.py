"""Reference devping stats adapter: prints devping.py's card JSON for a repo planned in markdown tables.

Reads only git at the `--main` ref (what landed, not a working tree). The inputs and counting rules are in the skill's
SKILL.md, section "Stats adapter (--stats-cmd)".
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # skills' shared code
import fntable  # noqa: E402  overhaul-build's one FUNCTIONS reader and table-row splitter

RATE_H = 3
PACE_DAYS = 3
PACE_MIN = 20              # fewer pushes in the window give no finish date
BAR = 7                    # blocks: a row stays within a phone's width
STALE_VERIFIED_S = 2 * 3600
MOVING_S = 30 * 60
ONCE_MIN = 10 ** 7
TAG_RE = r"\[([A-Za-z][\w.-]*\d[\w.-]*)\]"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class ReadError(Exception):
    """A source the card cannot be right without is unreadable.

    tags: error, exception, read, unreadable, source, stats, card, failure, class, refuse, report, project
    """


# ---------------------------------------------------------------- counting (pure)
def clean_id(cell: str) -> str:
    """tags: clean, id, strip, markdown, cell, normalize, backticks, brackets, text, table, identifier"""
    return cell.strip().strip("`*[] ")


def table_rows(text: str) -> list[dict[str, str]]:
    """Every row of every markdown table, as {lower-case header: cell}.

    tags: markdown, table, rows, parse, header, cells, dict, read, lower case, extract, text, records
    """
    rows, head = [], None
    for line in text.lstrip(fntable.BOM).splitlines():
        if not line.strip().startswith("|"):
            head = None
            continue
        cells = fntable.cells(line)
        if head is None:
            head = [c.lower() for c in cells]
        elif not fntable.is_separator(cells):
            rows.append(dict(zip(head, cells)))
    return rows


def plan_index(text: str) -> dict[str, dict[str, str]]:
    """{id: {column: cell}} of the FUNCTIONS rows through overhaul-build's one reader. A table problem (a repeated id
    included) is a ReadError: the card is never counted from a table it cannot read.

    tags: plan, index, functions, rows, id, table, read, by id, error, reader, columns, lookup
    """
    try:
        rows = fntable.read(text).by_id()
    except fntable.FnTableError as e:
        raise ReadError(str(e)) from e
    return {rid: {k: c.text for k, c in r.cells.items()} for rid, r in rows.items()}


@dataclass(frozen=True)
class Total:
    """tags: total, count, platform, planned, roadmap, track, rows, data model, dataclass, progress, sum, whole"""
    planned: int
    roadmap_open: int
    track: int

    @property
    def whole(self) -> int:
        """tags: total, whole, sum, planned, roadmap, track, rows, count, property, platform, progress, add"""
        return self.planned + self.roadmap_open + self.track


def moved_marker(plan_file: str) -> re.Pattern:
    """A roadmap cell saying its row moved into the plan: "moved to FUNCTIONS" for spec/FUNCTIONS.md.

    tags: roadmap, moved, marker, regex, compile, plan file, cell, row, stem, match, pattern, functions
    """
    stem = plan_file.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return re.compile(r"\bmoved to %s\b" % re.escape(stem), re.I)


LETTERED = re.compile(r"([A-Z]+\d+)[a-z]+")  # a plan row planned from a roadmap row: R10a, R10zb of R10


def lettered_parents(plan: dict) -> set:
    """Roadmap ids the plan holds lettered parts of (R10 for R10a, R10zb): planned under other ids.

    tags: roadmap, ids, lettered, parents, plan, parts, set, split, regex, match, id suffix, group
    """
    return {m.group(1) for m in map(LETTERED.fullmatch, plan) if m}


def platform_total(plan: dict, roadmap_rows: list[dict[str, str]], moved: re.Pattern) -> Total:
    """The whole platform, each row once: the plan, the roadmap rows still open, and the separate track.

    tags: platform, total, count, plan, roadmap, open, track, rows, ids, dedupe, whole, progress, moved
    """
    open_ids, track_ids, parents = set(), set(), lettered_parents(plan)
    for r in roadmap_rows:
        rid = clean_id(r.get("id", ""))
        if not rid or rid in plan or rid in parents:
            continue
        if "track" in r:
            track_ids.add(rid)
        elif not any(moved.search(c) for c in r.values()):
            open_ids.add(rid)
    return Total(len(plan), len(open_ids - track_ids), len(track_ids))


def split_ids(cell: str) -> list[str]:
    """tags: split, ids, cell, comma, semicolon, whitespace, parse, clean, none, list, text, tokens"""
    return [i for i in (clean_id(x) for x in re.split(r"[,;\s]+", cell or "")) if i and i not in ("-", "none")]


def work_units(plan: dict) -> dict[str, frozenset[str]]:
    """{unit: the ids whose landing closes it}: each plan row closes itself; an older id a row absorbs (its
    `replaces` cell) is closed by its own landing or by any row absorbing it, so a re-plan keeps landed work.

    tags: work units, plan, ids, replaces, closers, landing, absorb, re-plan, map, close, rows, progress
    """
    units = {rid: {rid} for rid in plan}
    for rid, row in plan.items():
        for old in split_ids(row.get("replaces", "")):
            units.setdefault(old, {old}).add(rid)
    return {u: frozenset(c) for u, c in units.items()}


def units_done(units: dict[str, frozenset[str]], done: set[str]) -> int:
    """tags: units, done, count, work units, closers, landed, ids, set, intersect, progress, sum, complete"""
    return sum(1 for closers in units.values() if closers & done)


def landings(log: str, tag_re: str = TAG_RE) -> tuple[set[str], tuple[float, ...]]:
    """(ids tagged on main, time of every tagged push, any plan) from `git log --format='%ct %s'` lines.

    tags: landings, git log, parse, tagged, ids, push, times, regex, subject, main, commits, timestamps
    """
    ids, times = set(), []
    for line in log.splitlines():
        ts, _, subject = line.partition(" ")
        tags = re.findall(tag_re, subject)
        if tags and ts.isdigit():
            ids.update(tags)
            times.append(float(ts))
    return ids, tuple(sorted(times))


def gate_count(text: str) -> int:
    """Problems in a shrink-only gate list: the sum of its `path count` lines.

    tags: gate, count, problems, shrink only, list, sum, path count, lines, parse, baseline, total, text
    """
    n = 0
    for line in text.splitlines():
        s = line.strip()
        count = s.rpartition(" ")[2]
        if s and not s.startswith("#") and count.isdigit():
            n += int(count)
    return n


# ---------------------------------------------------------------- snapshot
@dataclass(frozen=True)
class Snapshot:
    """tags: snapshot, state, data model, dataclass, progress, units, proven, pushes, verified, main, stats, project"""
    now: float
    total: Total
    proven: int
    units_total: int
    units_done: int
    pushes: tuple[float, ...]
    main_ts: float | None                 # None: the probe failed (unknown)
    verified_ref: str = ""                # "": the project has no verified ref
    verified_ts: float | None = None
    unverified: int | None = None         # commits on main past verified
    oldest_unverified_ts: float | None = None
    problems_base: int | None = None      # the plan's day-one count
    problems_left: int | None = None      # None: the gate list is not on main yet (not measured)

    def since(self, hours: float) -> int:
        """tags: pushes, since, count, hours, window, recent, times, throughput, rate, snapshot, filter, activity"""
        return sum(1 for t in self.pushes if t >= self.now - hours * 3600)


def git(repo: str, *args: str) -> str | None:
    """stdout, or None when git fails: a failed probe is unknown, never empty.

    tags: git, run, command, subprocess, stdout, probe, unknown, timeout, repo, none on failure, wrapper, no window
    """
    try:
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def last_move(repo: str, ref: str) -> float | None:
    """tags: git, log, commit, time, timestamp, ref, last, newest, move, probe, epoch, branch"""
    out = git(repo, "log", "-1", "--format=%ct", ref)
    return float(out) if out and out.strip().isdigit() else None


def read(a: argparse.Namespace, now: float | None = None) -> Snapshot:
    """tags: read, snapshot, git, show, plan, functions, roadmap, landings, main, verified, gates, stats, collect, state"""
    def show(path: str) -> str | None:
        return git(a.repo, "show", "%s:%s" % (a.main, path))

    text = show(a.functions)
    if text is None:
        raise ReadError("cannot read %s on %s" % (a.functions, a.main))
    roadmap = show(a.roadmap) if a.roadmap else ""
    if roadmap is None:
        raise ReadError("cannot read %s on %s" % (a.roadmap, a.main))
    log = git(a.repo, "log", "--first-parent", "--format=%ct %s", a.main)
    if log is None:
        raise ReadError("cannot read the history of %s" % a.main)
    plan = plan_index(text)
    done_status = {x.strip().lower() for x in a.done_status.split(",")}
    proven = {rid for rid, r in plan.items() if clean_id(r.get("status", "")).lower() in done_status}
    tagged, pushes = landings(log, a.tag_re)
    units = work_units(plan)
    pending = git(a.repo, "log", "--first-parent", "--format=%ct", "%s..%s" % (a.verified, a.main)) \
        if a.verified else None
    pending_ts = [float(x) for x in pending.split()] if pending is not None else None
    gate = show(a.problems) if a.problems else None
    return Snapshot(
        now=now or time.time(), total=platform_total(plan, table_rows(roadmap), moved_marker(a.functions)), proven=len(proven),
        units_total=len(units), units_done=units_done(units, tagged | proven), pushes=pushes,
        main_ts=last_move(a.repo, a.main), verified_ref=a.verified,
        verified_ts=last_move(a.repo, a.verified) if a.verified else None,
        unverified=len(pending_ts) if pending_ts is not None else None,
        oldest_unverified_ts=min(pending_ts) if pending_ts else None,
        problems_base=a.problems_baseline, problems_left=gate_count(gate) if gate is not None else None)


# ---------------------------------------------------------------- verdicts and card
def health(s: Snapshot) -> str:
    """Amber when a probe is unknown or verified has trailed main too long; red only when reading fails.

    tags: health, status, amber, green, red, verified, main, stale, probe, unknown, trailing, check, card
    """
    if s.main_ts is None or (s.verified_ref and (s.verified_ts is None or s.unverified is None)):
        return "amber"
    if s.unverified and s.oldest_unverified_ts and s.now - s.oldest_unverified_ts > STALE_VERIFIED_S:
        return "amber"
    return "green"


def quiet_ok(s: Snapshot) -> bool:
    """The chat may sit quiet only while main measurably moves, never on red or on an unknown probe.

    tags: quiet, ok, health, green, main, moving, chat, predicate, recent, unknown probe, silence, activity
    """
    return health(s) == "green" and s.main_ts is not None and s.now - s.main_ts < MOVING_S


def headline(s: Snapshot) -> str:
    """Facts only: a relative time here would edit the card every tick.

    tags: headline, summary, card, text, facts, work units, main, verified, format, status, relative time, title
    """
    if s.main_ts is None:
        return "main unknown: git probe failed"
    if not s.verified_ref:
        return "%d of %d work units done" % (s.units_done, s.units_total)
    if s.verified_ts is None or s.unverified is None:
        return "verified unknown: git probe failed"
    return "verified is level with main" if not s.unverified else "%d commits on main wait for verified" % s.unverified


def problems_text(s: Snapshot) -> str:
    """tags: problems, text, format, baseline, left, count, card, thousands, display, gate, remaining, message"""
    if s.problems_left is None:
        return "%s (day-one baseline, not measured yet)" % format(s.problems_base, ",")
    if s.problems_base is None:
        return "%s left" % format(s.problems_left, ",")
    return "%s left of %s" % (format(s.problems_left, ","), format(s.problems_base, ","))


def share(done: int, total: int) -> str:
    """A bar, the percent and the count; never full, never 100, before all is done.

    tags: share, bar, progress bar, percent, done of total, row value, phone width, card, render
    """
    pct = 100 * done // total if total else 0
    full = BAR if total and done >= total else min(round(pct * BAR / 100), BAR - 1)
    return "%s %d%% %s/%s" % ("■" * full + "□" * (BAR - full), pct, format(done, ","), format(total, ","))


def finish(s: Snapshot) -> str | None:
    """The date at the measured pace; None (not measured yet) under PACE_MIN pushes in the window.

    tags: finish, date, forecast, measured rate, window, not measured, pushes, work units left, card
    """
    n = s.since(PACE_DAYS * 24)
    if n < PACE_MIN:
        return None
    end = s.now + (s.units_total - s.units_done) * PACE_DAYS * 86400 / n
    return "%s, at this pace" % time.strftime("%b %d", time.localtime(end))


@dataclass(frozen=True)
class Row:
    """source: reads the row's value from the snapshot; None: no value yet, the row is only named in the last line.

    tags: row, card row, name, source function, registry, block, value, data model, dataclass
    """
    name: str
    source: Callable[[Snapshot], str | None]
    has: Callable[[Snapshot], bool] = lambda s: True  # False: this project has no such row


# every row of the card and where its number comes from: a new number is one more Row, never a typed line
BLOCKS = (
    ("DONE", (Row("Tested", lambda s: share(s.proven, s.total.whole)),
              Row("Plan", lambda s: share(s.units_done, s.units_total)),
              Row("24 hours", lambda s: "%d pushes" % s.since(24)))),
    ("NOW", (Row("Rate", lambda s: "%.1f an hour, last %d h" % (s.since(RATE_H) / RATE_H, RATE_H)),
             Row("To verify", lambda s: None if s.unverified is None or s.verified_ts is None else
                 "%d commits" % s.unverified, lambda s: bool(s.verified_ref)))),
    ("LEFT", (Row("To test", lambda s: "%d rows" % (s.total.whole - s.proven)),
              Row("To plan", lambda s: "%d roadmap rows" % s.total.roadmap_open),
              Row("Problems", problems_text, lambda s: s.problems_base is not None or s.problems_left is not None),
              Row("Done by", finish))),
)


def blocks(s: Snapshot) -> tuple[list[dict], list[str]]:
    """The blocks as devping sections, and the names of the rows that have no value yet.

    tags: blocks, done, now, left, rows, each from its source, sections, not measured, card, render
    """
    out, missing = [], []
    for title, rows in BLOCKS:
        got = [(r.name, r.source(s)) for r in rows if r.has(s)]
        missing += [name for name, value in got if value is None]
        out.append({"title": title, "rows": [[name, value] for name, value in got if value is not None]})
    return out, missing


def card(s: Snapshot) -> dict:
    """tags: card, dashboard, build, blocks, tiles, sections, snapshot, health, headline, alerts, render, devping, status"""
    t = s.total
    (done, *rest), missing = blocks(s)
    moved = "main moved %s" % ("<t:%d:R>" % s.main_ts if s.main_ts is not None else "unknown")
    alerts = []
    if s.units_total and s.units_done >= s.units_total:
        alerts.append({"key": "plan-done", "text": "every work unit of the plan is done (%d)." % s.units_total,
                       "cooldown_min": ONCE_MIN})
    return {"health": health(s), "headline": headline(s),
            "progress": [s.proven, t.whole] if t.whole else None,
            "tiles": done["rows"], "sections": [b for b in rest if b["rows"]],
            "lines": ["-# " + moved] + ["-# not measured yet: " + ", ".join(missing)] * bool(missing),
            "links": [], "alerts": alerts, "quiet_ok": quiet_ok(s)}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """tags: cli, parse, arguments, argparse, repo, main, verified, functions, options, flags, command line, stats"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--main", default="main")
    ap.add_argument("--verified", default="", help="the verified ref, when the project has one")
    ap.add_argument("--functions", default="spec/FUNCTIONS.md")
    ap.add_argument("--roadmap", default="", help="e.g. spec/ROADMAP.md")
    ap.add_argument("--done-status", default="proven", help="comma-separated statuses that count as proven")
    ap.add_argument("--tag-re", default=TAG_RE, help="regex with one group: the id a commit subject tags")
    ap.add_argument("--problems", default="", help="a gate list of `path count` lines, path in the repo")
    ap.add_argument("--problems-baseline", type=int, default=None, help="the plan's day-one problem count")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> dict:
    """tags: main, entry point, stats, card, read, red, error, project, cli, health, report, dashboard"""
    try:
        return card(read(parse_args(argv)))
    except ReadError as e:
        return {"health": "red", "headline": "stats reader failed: %s" % e, "alerts": []}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(main(), ensure_ascii=False))
