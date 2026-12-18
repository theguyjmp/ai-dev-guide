"""verdict.py: the overhaul heartbeat. Pure measurement over files and commands, no agent judgement.

GOOD only when all of these hold:
  1 proven rose since the previous verdict, or every function is proven;
  2 the whole-tree commands in overhaul.toml [commands] (test, lint, dup, cycles, entry_lint) pass on main, run from the
    repo root (pytest exit 5, "no tests collected", is a pass, R-c; --no-checks skips them);
  3 no function has waited in needs-plan for more than 1 cycle;
  4 no log event since the previous verdict shows a builder over its call budget;
  5 once every function is proven and state.json has a polish phase, its checklist run left 0 verified P0 or P1
    NOs, i.e. every blocking checklist item is YES (references/checklist.md);
  5b each phase whose audit ended (state.json phase_polish: the phase polish plus the arch audit) left 0 verified
    P0 or P1 NOs; a phase is not GOOD-complete before that;
  6 when the log has probe_mutation events, each module's latest mutation score is at or above its floor
    (the event's floor, else [limits] mutation_floor, default 0.9);
  7 main is not red for the harness (state.json main_red, set by drive.py when a whole-tree check fails on clean
    main too), no systemic failure was flagged in the last [harness] systemic_window_min (default 30), and the
    disk is not low (state.json disk_low, set when free space stays under [limits] min_free_gb);
  8 the throughput tripwire holds: while builders ran through the last 60 min, the lands in it reach half the
    expected rate and [harness] min_rate_per_hour (0 = off). Expected = min(slots x 60 / build minutes /
    builds per land, 60 / land minutes): slots = max_parallel capped by the ready functions that can run at once
    (one per module, or per disjoint files cell), build and land minutes the medians of recent build_end and
    land_ok events (default 8 and none), builds per land rolling over 3 h (default 1.5). The red names the stage
    that costs most: idle slots, needs-plan, blocked on deps, rework builds per land or the landing queue.
  9 the row count holds: claimable, held, built, proven, deferred and needs-plan rows are the FUNCTIONS ids (read
    through fntable), each once; a row with a status no bucket takes, or one the view lost, is a red.
The wall-clock model T(N) of the build per host count (this host, probed by host_seam.probe, plus [model] cloud
sessions) goes to verdict.json "wall", never the line: its terms come from log.jsonl and FUNCTIONS, and the ones
nothing logs yet from overhaul.toml [model] (g, P, f, p, g_p; m, b_m, a_p default 0; lane_gb); none set, no wall.
Nits (capped at 5) and the open-audit trend (the latest open_audit event: SCORES s1..s7 | ISSUES n) are reported
and never gate.
Otherwise BAD, with at most 5 reds ranked by harm, each naming its automatic action (R in an action is the repo).
Reads spec/FUNCTIONS.md (the committed truth for proven, R-a), .overhaul/state.json and .overhaul/log.jsonl; the
paths follow overhaul.toml [paths]. Writes .overhaul/verdict.json, appends a "verdict" event to .overhaul/log.jsonl
and prints one line:
  VERDICT GOOD|BAD proven N/T rate X/h [issues K nits J] [trend S] [phase N audit: V open, ...] reds: ...
(K is the polish phase's verified blocking NO count and J its nits; S the latest open-audit trend; each shows once
it exists.) The rate is proven per hour over the last 3 h of state.json proven_history.
  py -3 verdict.py --repo R [--no-checks] [--timeout S]     exit 0 GOOD, 1 BAD, 2 no repo
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anchors  # noqa: E402  beside this script: host_os, the one target_os of a platform
import fntable  # noqa: E402  beside this script: the one FUNCTIONS reader
import land  # noqa: E402  beside this script: fill, the one expansion of a command's {scripts}
import host_seam  # noqa: E402  beside this script: probe, the one body of host facts
import router  # noqa: E402  beside this script: failure classes
import stack  # noqa: E402  beside this script: the one dep-state owner (buildable)
import tracelog  # noqa: E402  beside this script: the one trace writer (log.jsonl)

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

UTC = dt.timezone.utc
CHECKS = ("test", "lint", "dup", "cycles", "entry_lint")
STATUSES = ("planned", "building", "review", "landing", "held", "proven", "needs-plan")  # held: landed, not proven
ACTIVE = ("building", "review", "landing")
MAX_REDS = 5
RATE_WINDOW_H = 3.0
MUTATION_FLOOR = 0.9  # probe floor when neither the event nor [limits] mutation_floor names one
BUDGET_RE = re.compile(r"over[ _-]?budget", re.I)
BUILD_MIN_DEFAULT = 8.0
BUILDS_PER_LAND_TARGET = 1.5


PROBE_DETAIL = re.compile(r"^(\S+): score ([\d.]+) floor ([\d.]+)")

def now():
    """Returns the current time as an aware UTC datetime.

    tags: time, now, clock, utc, datetime, current, timestamp, aware, date, helper, verdict
    """
    return dt.datetime.now(UTC)


def iso(t):
    """Formats a datetime as a UTC ISO string ending in Z.

    tags: time, iso, format, utc, timestamp, string, serialize, datetime, convert, seconds, z suffix
    """
    return t.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_t(s):
    """ISO time to an aware datetime; a naive time is read as this machine's local time.

    tags: parse, time, iso, datetime, timezone, aware, naive, local, timestamp, read, convert
    """
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        t = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone(UTC)


def as_int(v, default=0):
    """Converts a value to int, or returns the default when it cannot.

    tags: int, integer, convert, parse, coerce, default, number, safe, cast, fallback
    """
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def short(s, n=80):
    """Collapses whitespace and cuts text to a length with an ellipsis.

    tags: shorten, truncate, text, ellipsis, string, whitespace, collapse, summary, width, display, trim
    """
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def load_json(path, default):
    """Reads a JSON file, or returns the default when it is missing or invalid.

    tags: load, json, read, file, parse, default, fallback, tolerant, io, missing file, config
    """
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def mini_toml(text):
    """Enough TOML for overhaul.toml when tomllib is missing: [section] lines and key = "s" | 's' | int.

    tags: toml, parse, config, fallback, section, key value, tomllib, minimal, string, int, overhaul toml
    """
    data, sec = {}, None
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^\[([\w.-]+)\]", line)
        if m:
            sec = data.setdefault(m.group(1), {})
            continue
        m = re.match(r"""^([\w-]+)\s*=\s*("(?:[^"\\]|\\.)*"|'[^']*'|-?\d+)""", line)
        if m and sec is not None:
            v = m.group(2)
            sec[m.group(1)] = json.loads(v) if v[0] == '"' else v[1:-1] if v[0] == "'" else int(v)
    return data


def load_toml(path):
    """Reads a TOML file into a dict, empty when missing or invalid.

    tags: toml, load, read, config, file, parse, tomllib, fallback, overhaul toml, empty, tolerant
    """
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return {}
    if tomllib:
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            pass
    return mini_toml(text)


def read_log(path):
    """Events from log.jsonl and its archives in file order, as each record's keys (tracelog.read, the one reader).

    tags: log, read, events, jsonl, archive, tracelog, records, trace, history, file order, event log
    """
    return [e.record() for e in tracelog.read(path, archived=True).events]


def read_functions(path):
    """(rows, problems, ids) of FUNCTIONS.md through the one reader: rows in plan order as {column: text} with the
    bare id and status, problems as lines, ids every row's id (problem rows too, for the row count). A row a problem
    names is not counted. (None, [], []) if no file.

    tags: functions, table, read, parse, rows, problems, ids, plan, markdown, status, spec, reader
    """
    try:
        with open(path, encoding="utf-8") as f:
            table = fntable.read(f.read())
    except OSError:
        return None, [], []
    named = {p.line for p in table.problems}
    rows = []
    for r in table.rows:
        if r.id and r.line not in named:
            rows.append({**{k: c.text for k, c in r.cells.items()}, "id": r.id, "status": r.status})
    return rows, [str(p) for p in table.problems], [r.id for r in table.rows if r.id]


def function_view(rows, state):
    """One dict per function in plan order. Only FUNCTIONS.md says a function is proven, held or deferred (R-a, RS1);
    any other is the row's state through stack.row_state (a record value no stage names stays as written, so the
    count names it). With no plan table, state.json is all there is.
    tags: view, functions, rows, status, cell, record, row state, deferred, verdict, dash"""
    sfns = state.get("functions") if isinstance(state.get("functions"), dict) else {}
    if not rows:
        rows = [{"id": k} for k, v in sfns.items() if isinstance(v, dict)]
    view, seen = [], set()
    for r in rows:
        fid = r["id"]
        if fid in seen:
            continue
        seen.add(fid)
        s = sfns.get(fid) if isinstance(sfns.get(fid), dict) else {}
        md = r.get("status") or ""
        status = md if md == "deferred" else stack.row_state(md, s)
        view.append({"id": fid, "module": r.get("module", ""), "phase": r.get("phase", ""), "status": status,
                     "deps": r.get("deps", ""), "files": r.get("files", ""), "blocked_on": s.get("blocked_on"),
                     "attempts": as_int(s.get("attempts")), "last_reason": str(s.get("last_reason") or ""),
                     "updated": s.get("updated"), "cycle": s.get("cycle"), "host": s.get("host")})
    return view


def load_project(repo):
    """Everything the verdict and the dash read, measured once: config, state, the function view and counts.

    tags: project, load, config, state, functions, view, counts, measure, repo, verdict, dashboard, paths
    """
    cfg = load_toml(os.path.join(repo, "overhaul.toml"))
    paths = cfg.get("paths") if isinstance(cfg.get("paths"), dict) else {}
    state_path = os.path.join(repo, paths.get("state") or ".overhaul/state.json")
    odir = os.path.dirname(state_path)
    state = load_json(state_path, {})
    state = state if isinstance(state, dict) else {}
    fpath = paths.get("functions") or "spec/FUNCTIONS.md"
    rows, problems, ids = read_functions(os.path.join(repo, fpath))
    every = function_view(rows, state)
    view = [f for f in every if f["status"] != "deferred"]  # planned later: neither proven nor missing
    return {"repo": repo, "cfg": cfg, "fpath": fpath, "table_problems": problems, "state": state, "view": view,
            "every": every, "count": row_count(ids if rows is not None else [f["id"] for f in every], every),
            "total": len(view),
            "deferred": len(every) - len(view),
            "proven": sum(f["status"] == "proven" for f in view), "odir": odir,
            "log": os.path.join(odir, "log.jsonl"), "verdict": os.path.join(odir, "verdict.json")}


def rate_per_h(history, proven, t_now, window_h=RATE_WINDOW_H):
    """Proven per hour over the last window_h hours of proven_history ([[iso, n], ...]), measured up to now.

    tags: rate, per hour, proven, history, throughput, window, speed, measure, progress, estimate
    """
    if not isinstance(history, list):
        return 0.0
    pts = []
    for item in history:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            t, n = parse_t(item[0]), as_int(item[1], None)
            if t and n is not None:
                pts.append((t, n))
    if not pts:
        return 0.0
    pts.sort(key=lambda pt: pt[0])
    start = t_now - dt.timedelta(hours=window_h)
    before = [pt for pt in pts if pt[0] <= start]
    t0, n0 = (start, before[-1][1]) if before else pts[0]
    return (proven - n0) / max((t_now - t0).total_seconds() / 3600, 0.25)


def _median(xs):
    xs = sorted(xs)
    return (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2) if xs else None


def ready_slots(view, mode, width):
    """How many unproven functions can build at once now: drive's width record (its startable rows) when there is
    one; else the rows not parked whose deps stack.buildable admits in this mode, claims disjoint (the files cell, else
    the whole module, as drive.py locks them; kept while test_wall_model's byte-equal fixture, with no width record,
    pins it).

    tags: ready, slots, parallel, width, buildable, dependencies, claims, files, module, capacity, startable
    """
    if isinstance(width, dict) and "ready" in width:
        return as_int(width.get("ready"))
    status = {f["id"]: f["status"] for f in view}  # a deferred dep is not in the view: planned

    def state_of(d):
        return stack.dep_state(status.get(d), status.get(d) == "landing")
    taken, n = set(), 0
    for f in view:
        if f["status"] not in ("planned", "building", "review") or f.get("blocked_on"):
            continue
        if not stack.buildable(stack.states(stack.parse_deps(f.get("deps"), f["id"]), state_of), mode):
            continue
        files = [x.strip("` ") for x in re.split(r"[,\s]+", f.get("files") or "") if x.strip("` -")]
        claim = set(files) or {"module:" + f.get("module", "")}
        if claim & taken:
            continue
        taken |= claim
        n += 1
    return n


def throughput(p, events, t_now):
    """The expected rate for this fleet now, the lands in the last 60 min, and the stage costing the most.

    tags: throughput, rate, expected, lands, per hour, slots, parallel, stage, cost, fleet, bottleneck, estimate
    """
    cfg = p["cfg"]
    har = cfg.get("harness") if isinstance(cfg.get("harness"), dict) else {}
    lim = cfg.get("limits") if isinstance(cfg.get("limits"), dict) else {}
    view = p["view"]
    max_par = max(1, as_int(har.get("max_parallel") or lim.get("max_parallel"), 6))
    hour, three = t_now - dt.timedelta(hours=1), t_now - dt.timedelta(hours=3)

    def seen(kind, since=None):
        out = []
        for e in events:
            t = parse_t(e.get("t"))
            if e.get("event") == kind and t and (since is None or t >= since):
                out.append((t, e))
        return out
    builds = seen("build_end")
    if not builds and not seen("build_start"):
        return None  # no builder has run: no expectation
    build_min = _median([float(e.get("seconds") or 0) / 60 for _, e in builds[-20:] if e.get("seconds")]) \
        or BUILD_MIN_DEFAULT
    lands = seen("land_ok", three)
    starts3 = len(seen("build_start", three))
    per_land = max(1.0, starts3 / len(lands)) if lands and starts3 else BUILDS_PER_LAND_TARGET
    land_min = _median([float(e.get("seconds") or 0) / 60 for _, e in seen("land_ok")[-20:] if e.get("seconds")])
    mode = stack.StackMode.load(har.get("stacked_starts"))
    slots = min(max_par, ready_slots(view, mode, (p.get("state") or {}).get("width")))
    per_slot = 60 / build_min / per_land
    ceiling = 60 / land_min if land_min else None
    expected = slots * per_slot if ceiling is None else min(slots * per_slot, ceiling)
    landed = len(seen("land_ok", hour))
    first = seen("build_start")
    ran = bool(first) and first[0][0] <= hour and bool(seen("build_start", hour) or seen("build_end", hour))
    counts = {}
    for f in view:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    active = counts.get("building", 0) + counts.get("review", 0)
    parked = counts.get("needs-plan", 0)
    short_slots = max(0, max_par - slots)
    costs = {"idle slots": max(0, slots - active) * per_slot,
             "needs-plan": min(parked, short_slots) * per_slot,
             "blocked on deps": max(0, short_slots - min(parked, short_slots)) * per_slot,
             "rework builds per land": slots * 60 / build_min * max(0.0, 1 / BUILDS_PER_LAND_TARGET - 1 / per_land),
             "landing queue": max(0.0, slots * per_slot - ceiling) if ceiling else 0.0}
    top = max(costs, key=lambda k: costs[k])
    return {"expected": round(expected, 2), "slots": slots, "build_min": round(build_min, 1),
            "builds_per_land": round(per_land, 2), "landed_60m": landed, "builders_ran": ran,
            "top_stage": top, "top_cost": round(costs[top], 2), "costs": {k: round(v, 2) for k, v in costs.items()}}


# ---- row count: every FUNCTIONS id sits in exactly one bucket, every tick --------------------------------------------

class Bucket(StrEnum):
    """Names the status buckets a function row is counted in.

    tags: bucket, enum, status, function, claimable, held, built, proven, deferred, needs plan, category
    """
    CLAIMABLE = "claimable"  # planned: not claimed yet
    HELD = "held"  # landed code waiting on its deps' proof (anchors.HeldWhy names why)
    BUILT = "built"  # claimed through landing: building, review, landing
    PROVEN = "proven"
    DEFERRED = "deferred"
    NEEDS_PLAN = "needs-plan"


BUCKET_OF = {"planned": Bucket.CLAIMABLE, "held": Bucket.HELD, **{s: Bucket.BUILT for s in ACTIVE},
             "proven": Bucket.PROVEN, "deferred": Bucket.DEFERRED,
             "needs-plan": Bucket.NEEDS_PLAN}  # a status missing here buckets nowhere: the count check fails on it


@dataclass(frozen=True)
class RowCount:
    """The buckets of one tick against the FUNCTIONS ids. `dropped`: ids in no bucket (an unknown status, a row the
    view lost); `extra`: bucketed ids FUNCTIONS does not have. OK only when both are empty.

    tags: row count, buckets, functions, dropped, extra, check, status, ids, dataclass, tally, verify
    """
    buckets: Mapping[Bucket, tuple[str, ...]]
    dropped: tuple[str, ...]
    extra: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Tells whether no row was dropped and no unknown id was counted.

        tags: row count, ok, check, dropped, extra, valid, empty, consistent, property, verify
        """
        return not self.dropped and not self.extra

    def text(self) -> str:
        """Formats each bucket's size as one summary line.

        tags: row count, text, format, buckets, summary, counts, display, status line, render
        """
        return " ".join(f"{b.value} {len(self.buckets.get(b, ()))}" for b in Bucket)


def row_count(ids, every) -> RowCount:
    """Bucket each function of `every` (function_view, deferred included) by its status; `ids` are the FUNCTIONS ids
    read through fntable, problem rows included, so a row the view drops is named, never silently uncounted.

    tags: row count, bucket, classify, status, functions, ids, dropped, extra, tally, deferred, group
    """
    buckets, placed = {b: [] for b in Bucket}, set()
    for f in every:
        b = BUCKET_OF.get(f["status"])
        if b is not None and f["id"] not in placed:
            buckets[b].append(f["id"])
            placed.add(f["id"])
    want = list(dict.fromkeys(ids))
    return RowCount({b: tuple(v) for b, v in buckets.items()}, tuple(i for i in want if i not in placed),
                    tuple(sorted(placed - set(want))))


# ---- the wall-clock model T(N) of a build, its terms read from the run's own log.jsonl -------------------------------

class Source(StrEnum):
    """Names where a model term came from: measured, inferred or scenario.

    tags: source, enum, measured, inferred, scenario, provenance, term, model, origin, kind
    """
    MEASURED = "m"  # from this run's log.jsonl or FUNCTIONS
    INFERRED = "i"  # derived from measured terms by the stated rule
    SCENARIO = "s"  # nothing emits it yet: overhaul.toml [model] gives it


@dataclass(frozen=True)
class Term:
    """A term's low and high value in minutes, rows or a rate. Values keep 2 decimals: the one rounding rule, so the
    model computes with the numbers it reports.

    tags: term, low, high, minutes, range, rate, rounding, model, dataclass, estimate, bound
    """
    low: float
    high: float
    src: Source

    @staticmethod
    def of(low, high=None, src=Source.MEASURED) -> Term:
        """Builds a Term from a low and optional high value, rounded to 2 decimals.

        tags: term, create, factory, round, low, high, minutes, construct, source, two decimals
        """
        return Term(round(float(low), 2), round(float(low if high is None else high), 2), src)


@dataclass(frozen=True)
class Terms:
    """T(N)'s terms. Build and review minutes (b, r), one batch gate g, one affected-test re-run t, its rate per wave
    r_t, the plan term P and final retest f (serial minutes), plan fixes p with check g_p and agent run a_p, main
    retries m over rerun rows b_m, review and proof-time failure shares q_b and q_p, the slowest row's build reworks
    W_b, builds per row a, proof depth D, rows R and the ready closure K.

    tags: terms, model, wall time, build, review, gate, plan, rework, parameters, estimate, dataclass, T(N)
    """
    b50: Term
    b90: Term
    r50: Term
    r90: Term
    g: Term
    t: Term
    r_t: Term
    P: Term
    f: Term
    p: Term
    g_p: Term
    a_p: Term
    m: Term
    b_m: Term
    q_b: Term
    q_p: Term
    W_b: Term
    a: Term
    D: Term
    R: Term
    K: Term

    def tail(self) -> float:
        """One row's tail: its slowest build, review and the batch gate.

        tags: tail, slowest, build, review, gate, row, latency, wall time, minutes, critical path
        """
        return self.b90.low + self.r90.low + self.g.low


@dataclass(frozen=True)
class Hosts:
    """A host count: L_w Windows lanes (gates, P and f run there), C cloud sessions, desktops for foreground tests.

    tags: hosts, lanes, cloud, desktops, count, capacity, parallel, machines, windows, dataclass, fleet
    """
    name: str
    lanes: int
    cloud: int
    desktops: int

    @property
    def n(self) -> int:
        """Returns the total worker count: lanes plus cloud sessions.

        tags: hosts, count, lanes, cloud, total, parallel, workers, sessions, property
        """
        return self.lanes + self.cloud

    @staticmethod
    def of(name, facts, gate_os, cloud=0) -> Hosts:
        """The probed hosts (host_seam.HostFacts) plus `cloud` sessions. Only hosts of target_os `gate_os` (the one the
        acceptance tests need, anchors.host_os) gate, so only their lanes and desktops count.

        tags: hosts, probe, facts, lanes, cloud, desktops, target os, gate, build, factory, construct
        """
        def os_of(h):
            try:
                return anchors.host_os(h.platform)
            except ValueError:  # a platform no cfg value is known for gates nothing
                return ""
        gate = [h for h in facts if os_of(h) == gate_os]
        return Hosts(name, sum(h.lanes for h in gate), cloud, sum(h.desktops for h in gate))


@dataclass(frozen=True)
class Wall:
    """Minutes for one host count: clean (no rework) low-high, the measured-rate lower bound (with each rework's
    re-gate as its top) and the upper bound, T(N) at the high values.

    tags: wall, time, minutes, clean, lower bound, upper bound, estimate, hosts, dataclass, T(N), range
    """
    hosts: Hosts
    clean: tuple[float, float]
    lower: tuple[float, float]
    upper: float


HIGH, LOW = "high", "low"


def _v(term, at):
    return term.high if at == HIGH else term.low


def serial(terms, hosts, at, term):
    """P or f: sharded over the Windows lanes plus one gate; high, every test foreground, over the desktops.

    tags: serial, plan, final retest, shard, lanes, gate, desktops, foreground, time, minutes, wall time
    """
    low = term.low / max(1, hosts.lanes) + terms.g.low
    return low if at == LOW else max(term.high / max(1, hosts.desktops), low)


def t_k(terms, hosts, k, t):
    """One gate over k ready rows, its set sharded over the Windows lanes: t + (ceil(k / L_w) - 1) x r_t.

    tags: gate, affected tests, shard, lanes, ready rows, ceiling, rate, wall time, batch, minutes
    """
    return t + (math.ceil(k / max(1, hosts.lanes)) - 1) * terms.r_t.low


def pool(terms, hosts, a):
    """Returns minutes of queued build and review waves beyond the first.

    tags: pool, builds, rework, rows, hosts, waves, parallel, ceiling, build, review, minutes
    """
    return (math.ceil(a * terms.R.low / max(1, hosts.n)) - 1) * (terms.b50.low + terms.r50.low)


def odds(q):
    """Converts a failure share to odds, infinite when it is 1 or more.

    tags: odds, ratio, failure share, probability, rework, infinite, math, rate, q over 1-q
    """
    return q / (1 - q) if q < 1 else math.inf


def t_n(terms, hosts, at) -> float:
    """T(N) = P + pool(N) + tail + W_b x tail + t(K) + m x t(b) + D x q_p / (1 - q_p) x (tail + t)
    + p x (a_p + g_p + tail) + f: the proof chain is one closure gate t(K), and each proof-time rework adds a tail and
    a re-gate t, never a gate per level.

    tags: T(N), wall time, formula, plan, pool, tail, gate, rework, proof depth, estimate, minutes, model, final retest
    """
    tail, t = terms.tail(), _v(terms.t, at)
    return (serial(terms, hosts, at, terms.P) + pool(terms, hosts, _v(terms.a, at)) + tail + _v(terms.W_b, at) * tail
            + t_k(terms, hosts, terms.K.low, t) + terms.m.low * t_k(terms, hosts, terms.b_m.low, t)
            + terms.D.low * odds(_v(terms.q_p, at)) * (tail + t)
            + terms.p.low * (terms.a_p.low + terms.g_p.low + tail) + serial(terms, hosts, at, terms.f))


def wall(terms, hosts) -> Wall:
    """Computes clean, lower and upper wall minutes for a host count.

    tags: wall, time, clean, lower, upper, bound, estimate, hosts, rework, critical path, minutes, model
    """
    zero = Term.of(0, src=Source.INFERRED)
    clean = replace(terms, W_b=zero, q_p=zero, a=Term.of(1, src=Source.INFERRED), p=zero, m=zero)
    tail, t, rework = terms.tail(), terms.t.low, terms.D.low * odds(terms.q_p.low)
    ends = serial(terms, hosts, LOW, terms.P) + terms.p.low * terms.g_p.low + serial(terms, hosts, LOW, terms.f)
    chain = tail + t_k(terms, hosts, terms.K.low, t) + rework * tail
    paths = (pool(terms, hosts, terms.a.low) + tail + t, tail + terms.W_b.low * tail)
    return Wall(hosts, (round(t_n(clean, hosts, LOW), 1), round(t_n(clean, hosts, HIGH), 1)),
                (round(ends + max(*paths, chain), 1), round(ends + max(*paths, chain + rework * t), 1)),
                round(t_n(terms, hosts, HIGH), 1))


def _pct(xs, q):
    """The nearest-rank q-quantile of xs; None for none."""
    xs = sorted(xs)
    return xs[max(0, math.ceil(q * len(xs)) - 1)] if xs else None


def proof_depth(rows) -> int:
    """Levels of the longest `deps` chain over every edge (a chain of 11 rows is 11 levels); a cycle counts once.

    tags: proof, depth, deps, chain, levels, dependency, longest path, cycle, rows, graph
    """
    return stack.chain_depth({r["id"]: stack.parse_deps(r.get("deps"), r["id"]) for r in rows})


def measure(events, every, model) -> Terms | None:
    """T(N)'s terms from the run's events, its FUNCTIONS rows (`every`, deferred included) and overhaul.toml [model]
    for the scenario terms nothing emits yet (g, P, f, p, g_p; m, b_m and a_p default 0). None when a needed term
    has no value: no builds, reviews or lands logged, a scenario term missing, or as many own failures as builds.

    tags: measure, terms, events, build, review, land, durations, model, scenario, percentile, rework, estimate, log
    """
    def mins(kinds):
        return [float(e["seconds"]) / 60 for e in events if e.get("event") in kinds and e.get("seconds")]
    builds, reviews, lands = mins(("build_end",)), mins(("review_pass", "review_fail")), mins(("land_ok",))
    sc = {k: model.get(k) for k in ("g", "P", "f", "p", "g_p", "m", "b_m", "a_p")}
    if not builds or not reviews or not lands or any(sc[k] is None for k in ("g", "P", "f", "p", "g_p")):
        return None
    cls = [m.group(1) for e in events if e.get("event") == "routed"
           and (m := re.match(r"class=(\w+)", str(e.get("detail") or "")))]
    starts = {}
    for e in events:
        if e.get("event") == "build_start":
            starts[e.get("fn")] = starts.get(e.get("fn"), 0) + 1
    landed = {e.get("fn") for e in events if e.get("event") == "land_ok"}
    n, rows = len(builds), [f for f in every if f["status"] != "deferred"]
    own = cls.count("review_quality") + cls.count("other")
    if own >= n:  # routed parks and land fails outnumber builds: no share in [0, 1), so no model
        return None
    q_b = Term.of(cls.count("review_quality") / n)
    R = len(rows)
    w_low = math.ceil(math.log(R) / math.log(1 / q_b.low)) if R > 1 and 0 < q_b.low < 1 else 0
    s = lambda k, d=0: Term.of(sc[k] if sc[k] is not None else d, src=Source.SCENARIO)  # noqa: E731
    return Terms(b50=Term.of(_median(builds)), b90=Term.of(_pct(builds, 0.9)), r50=Term.of(_median(reviews)),
                 r90=Term.of(_pct(reviews, 0.9)), g=s("g"), t=Term.of(min(lands), _pct(lands, 0.9)),
                 r_t=Term.of(float(sc["P"]) / max(1, R - len(landed)), src=Source.INFERRED), P=s("P"), f=s("f"),
                 p=s("p"), g_p=s("g_p"), a_p=s("a_p"), m=s("m"), b_m=s("b_m", R), q_b=q_b,
                 q_p=Term.of(cls.count("other") / n, own / n), W_b=Term(w_low, max(starts.values(), default=1) - 1,
                                                                         Source.INFERRED),
                 a=Term.of(1 / (1 - own / n), n / max(1, len(landed))),
                 D=Term.of(proof_depth(rows)), R=Term.of(R), K=Term.of(R, src=Source.INFERRED))


def wall_text(walls) -> str:
    """' wall <hosts> L/C/D clean A-B lower C-D upper E' per host count; '' with none.

    tags: wall, text, format, hosts, clean, lower, upper, summary, render, status line, display
    """
    return "".join(f" wall {w.hosts.name} {w.hosts.lanes}/{w.hosts.cloud}/{w.hosts.desktops} clean "
                   f"{w.clean[0]:g}-{w.clean[1]:g} lower {w.lower[0]:g}-{w.lower[1]:g} upper {w.upper:g}"
                   for w in walls)


def run_checks(repo, commands, timeout):
    """Run each whole-tree command from the repo root; {name: {cmd, exit, ok, seconds, tail}}.

    tags: checks, run, commands, whole tree, subprocess, timeout, exit code, tail, repo root, tests, lint, results
    """
    out = {}
    for name in CHECKS:
        cmd = commands.get(name)
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        cmd = land.fill(cmd)
        t0 = time.monotonic()
        try:
            p = subprocess.run(cmd, shell=True, cwd=repo, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout)
            code, text = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            code, text = "timeout", f"timed out after {timeout} s"
        tail = [ln.strip() for ln in text.splitlines() if ln.strip()][-3:]
        out[name] = {"cmd": cmd, "exit": code, "ok": code == 0 or (code == 5 and "pytest" in cmd),
                     "seconds": round(time.monotonic() - t0, 1), "tail": short(" | ".join(tail), 300)}
    return out


def progress_action(view):
    """Picks the next action text from active and failed rows.

    tags: progress, action, next step, failed, active, in flight, reset, advice, drive, message
    """
    active = [f["id"] for f in view if f["status"] in ACTIVE]
    failed = sorted((f for f in view if f["status"] != "proven" and f["last_reason"]), key=lambda f: -f["attempts"])
    if not active and not failed:
        return "start drive.py --repo R: nothing is in flight"
    if failed:
        f = failed[0]
        return (f"fix the top failure {f['id']} ({short(f['last_reason'], 60)}): plan commit, "
                f"then drive.py --repo R --reset {f['id']}")
    return f"keep drive.py running: {len(active)} in flight ({', '.join(active[:3])})"


def as_fraction(v):
    """A score as a fraction: 0.93, 93 and "93%" are all 0.93; None when it is not a number.

    tags: fraction, percent, score, parse, convert, normalize, float, number, ratio, 93%
    """
    try:
        f = float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return f / 100 if f > 1 else f


def probe_floors(events, limits):
    """[(module, score, floor)] from each module's latest probe_mutation event.

    tags: probe, mutation, floor, score, module, latest, events, threshold, quality, testing, default
    """
    default = as_fraction(limits.get("mutation_floor"))
    latest = {}
    for e in events:
        if e.get("event") != "probe_mutation":
            continue
        m = PROBE_DETAIL.match(str(e.get("detail") or ""))  # drive.py writes "<module>: score S floor F ..."
        score = as_fraction(e.get("score") if e.get("score") is not None else m and m.group(2))
        if score is not None:
            floor = as_fraction(e.get("floor") if e.get("floor") is not None else m and m.group(3))
            latest[str(e.get("module") or (m and m.group(1)) or e.get("fn") or "?")] = (
                score, floor if floor is not None else default if default is not None else MUTATION_FLOOR)
    return [(m, s, f) for m, (s, f) in sorted(latest.items())]


def open_audit_trend(events):
    """The latest open_audit event's detail (SCORES s1..s7 | ISSUES n), or None. A trend, never a gate.

    tags: audit, trend, latest, event, scores, issues, open audit, log, summary, never a gate
    """
    for e in reversed(events):
        if e.get("event") == "open_audit" and str(e.get("detail") or "").strip():
            return short(str(e["detail"]).strip(), 80)
    return None


def phase_audits(state):
    """{phase: {status, open, arch_failed}} from state.json phase_polish; open is the verified P0/P1 count left.

    tags: phase, audit, polish, status, open issues, state, p0, p1, architecture, report, summary
    """
    raw = state.get("phase_polish") if isinstance(state.get("phase_polish"), dict) else {}
    out = {}
    for n in sorted(raw, key=as_int):
        ph = raw[n] if isinstance(raw[n], dict) else {}
        issues = ph.get("issues")
        out[str(n)] = {"status": str(ph.get("status") or "idle"), "open": issues if isinstance(issues, int) else None,
                       "arch_failed": str(ph.get("arch_failed") or "")}
    return out


def judge(p, prev, t_now, checks, events, hosts=()):
    """The verdict document from measurements; checks is None when skipped; hosts the host counts (Hosts) T(N) is
    reported for.

    tags: verdict, judge, measure, checks, reds, harm rank, plan, count, actions, health, heartbeat, document, report
    """
    view, proven, total, state = p["view"], p["proven"], p["total"], p["state"]
    reds = []  # (harm rank, kind, what, action)
    if not total:
        reds.append((0, "plan", f"no functions in {p['fpath']}", "run overhaul-plan: it writes the function table"))
    for problem in p.get("table_problems", ()):
        reds.append((0, "plan", f"{p['fpath']} {problem}", "fix the table: a row a problem names is not counted"))
    count = p.get("count")
    if count is not None and not count.ok:
        reds.append((0, "count", f"row count off: {count.text()}; dropped {' '.join(count.dropped) or '-'}, extra "
                     f"{' '.join(count.extra) or '-'}", "a dropped row has a status no bucket takes or a table "
                     "problem: fix its FUNCTIONS row or state.json entry; an extra row is in state.json only"))
    if checks is not None:
        if not checks:
            reds.append((1, "check", "overhaul.toml has no whole-tree [commands]",
                         "overhaul-plan adds test, lint, dup, cycles and entry_lint to overhaul.toml"))
        for name, r in checks.items():
            if not r["ok"]:
                reds.append((1, "check", f"{name} red on main (exit {r['exit']})",
                             f"hold landing; a fix builder makes `{r['cmd']}` pass on main"))
    prev_proven = prev.get("proven") if isinstance(prev.get("proven"), int) else None
    if total and proven <= (prev_proven or 0) and proven < total:
        since_txt = f"previous verdict {prev_proven}" if prev_proven is not None else "first verdict"
        reds.append((2, "progress", f"proven stuck at {proven} ({since_txt})", progress_action(view)))

    pol = state.get("polish") if isinstance(state.get("polish"), dict) else None
    issues = pol.get("issues") if pol else None
    if pol and total and proven == total and (pol.get("status") != "done" or issues != 0):
        reds.append((2, "polish", f"polish {pol.get('status')}: {'?' if issues is None else issues} issues "
                     f"(verified P0/P1 checklist NOs) after round {pol.get('round')}",
                     "drive.py --repo R runs the polish audit and fix passes; issues left after [limits] "
                     "polish_rounds are in R/.overhaul/polish/: fix them or raise polish_rounds"))

    audits = phase_audits(state)
    for n, ph in audits.items():
        if ph["status"] in ("done", "failed") and (ph["open"] != 0 or ph["arch_failed"]):
            left = "?" if ph["open"] is None else ph["open"]
            reds.append((2, "phase-audit", f"phase {n} audit {ph['status']}: {left} verified P0/P1 open" + (f", arch audit failed: {short(ph['arch_failed'], 60)}"
                                                  if ph["arch_failed"] else ""),
                         f"the findings are in R/.overhaul/polish/phase-{n}/: fix them by hand or raise polish_rounds"))
    audit_text = ", ".join(f"phase {n} audit: {'?' if ph['open'] is None else ph['open']} open"
                           for n, ph in audits.items())

    limits = p["cfg"].get("limits") if isinstance(p["cfg"].get("limits"), dict) else {}
    for mod, score, floor in probe_floors(events, limits):
        if score < floor:
            reds.append((2, "probe", f"mutation score {score:.0%} < floor {floor:.0%} in {mod}",
                         f"the survivors of {mod} go to one fix pass; see probe_mutation in R/.overhaul/log.jsonl"))
    per = state.get("periodic") if isinstance(state.get("periodic"), dict) else {}
    for gate, r in sorted((per.get("red") or {}).items()):  # [gates.periodic]: BAD while a gate is red on main
        r = r if isinstance(r, dict) else {}
        reds.append((1, "periodic", f"periodic gate {gate} red at {str(r.get('sha', '?'))[:12]}: "
                     f"{short(r.get('reason', ''), 60)}" + (f" (culprit {r['culprit']})" if r.get("culprit") else ""),
                     "drive.py bisects it and sends one depfix to the culprit's module; else fix main by hand"))
    for gate, r in sorted((per.get("unavailable") or {}).items()):  # cannot run at all: the owner's, not code
        r = r if isinstance(r, dict) else {}
        reds.append((1, "owner", f"{gate} gate unavailable: {short(r.get('reason', ''), 80)}",
                     "the owner fixes what stops it running (CI billing, runner) or drops it from [gates.periodic]; "
                     "drive.py never bisects it"))
    for gate, r in sorted((per.get("config") or {}).items()):  # the command itself cannot run: the owner's config
        r = r if isinstance(r, dict) else {}
        reds.append((1, "owner", f"gate_config {gate}: {short(r.get('reason', ''), 80)}",
                     "the owner fixes its command in [gates.periodic.commands] (exit 126/127, command not found, "
                     "a Windows path in bash); drive.py never bisects it"))
    mr = state.get("main_red") if isinstance(state.get("main_red"), dict) else None
    if mr:  # drive.py: a whole-tree check fails on clean main too, so every build would fail it
        reds.append((0, "main", f"main red: {mr.get('check', '?')} at {str(mr.get('sha') or '?')[:12]}"
                     + (f" in {', '.join(mr['files'][:3])}" if mr.get("files") else ""),
                     mr.get("action") or "drive.py holds builds and lands and sends one fix for main"))
    dl = state.get("disk_low") if isinstance(state.get("disk_low"), dict) else None
    if dl:  # drive.py: under [limits] min_free_gb after pruning cargo's incremental dirs, so no build starts
        reds.append((0, "disk", f"disk low: {dl.get('free_gb', '?')} GB free < min_free_gb {dl.get('min_gb', '?')}",
                     "drive.py pruned .overhaul/target incremental dirs and starts no build; free space on the drive"))
    har = p["cfg"].get("harness") if isinstance(p["cfg"].get("harness"), dict) else {}
    win = float(har.get("systemic_window_min", 30) or 0)
    for s in state.get("systemic") or []:
        st_t = parse_t(s.get("t")) if isinstance(s, dict) else None
        if st_t and win and t_now - st_t <= dt.timedelta(minutes=win):
            reds.append((1, "systemic", f"systemic: {as_int(s.get('count'))} functions fail the same way: "
                         f"{short(s.get('reason', ''), 90)}",
                         "fix the shared cause in a plan commit (drive.py stops with needs-plan: systemic), "
                         "not each function"))
    tp = throughput(p, events, t_now)
    width = state.get("width") if isinstance(state.get("width"), dict) else None
    if width and width.get("red"):  # drive.py: ready rows under free slots for [harness] width_red_min
        names = ", ".join(f"{u.get('id')} ({as_int(u.get('waiting'))} waiting, {u.get('status')})"
                          for u in width.get("unblock") or [] if isinstance(u, dict)) or "none"
        reds.append((1, "width", f"width red: ready {as_int(width.get('ready'))} < free slots "
                     f"{as_int(width.get('free'))} for {as_int(width.get('short_min'))} min; unblock most: {names}",
                     WIDTH_FIX))
    floor = float(har.get("min_rate_per_hour", 0) or 0)
    if tp and tp["builders_ran"] and total and proven < total:
        under_floor = bool(floor) and tp["landed_60m"] < floor
        if under_floor or (tp["expected"] and tp["landed_60m"] < 0.5 * tp["expected"]):
            bar = f"floor {floor:g}/h" if under_floor else f"half of expected {tp['expected']:.1f}/h"
            reds.append((1, "rate", f"rate red: {tp['landed_60m']}/h < {bar}; top stage {tp['top_stage']} "
                         f"(~{tp['top_cost']:.1f}/h lost)", RATE_FIX[tp["top_stage"]]))
    odir = os.path.dirname(p["log"]) if p.get("log") else ""  # no log path: classify from the reason alone
    fails = router.failures(events, t_now, builder=lambda fid: router.builder_text(Path(odir), fid) if odir else "")
    stacked = stacked_counts(events)  # [harness] stacked_starts: builds on reviewed, unlanded dep branches
    if fails["red"]:  # one cause over 30% of the last hour's failures: the manager's bottleneck, in words
        reds.append((1, "failures", fails["words"], fails["action"]))
    nits = pol.get("nits") if pol else None
    trend = open_audit_trend(events)

    seq = as_int(prev.get("seq")) + 1
    cycle = as_int(state.get("cycle"), seq)
    prev_since = prev.get("needs_plan_since") if isinstance(prev.get("needs_plan_since"), dict) else {}
    prev_t = parse_t(prev.get("t"))
    since = {}
    for f in view:
        if f["status"] != "needs-plan":
            continue
        fid, upd = f["id"], parse_t(f["updated"])
        if as_int(f["cycle"], None) is not None:
            since[fid] = as_int(f["cycle"])
        elif fid in prev_since and not (prev_t and upd and upd > prev_t):
            since[fid] = as_int(prev_since[fid], cycle)
        else:
            since[fid] = cycle
        wait = cycle - since[fid]
        if wait > 1:
            why = f": {short(f['last_reason'], 60)}" if f["last_reason"] else ""
            reds.append((3, "needs-plan", f"{fid} waiting in needs-plan {wait} cycles{why}",
                         f"plan commit for {fid} (spec/, tests/acceptance/, overhaul.toml) once plan_validate.py "
                         f"prints PLAN OK, then drive.py --repo R --reset {fid}"))

    max_calls = as_int(limits.get("builder_max_calls"), None)
    over = {}
    for e in events:
        t = parse_t(e.get("t"))
        if e.get("event") == "verdict" or (prev_t and t and t <= prev_t):
            continue
        calls = as_int(e.get("calls"), None)
        if BUDGET_RE.search(f"{e.get('event', '')} {e.get('detail', '')}") or (
                max_calls and calls is not None and calls > max_calls):
            over.setdefault(str(e.get("fn") or "?"), short(e.get("detail") or e.get("event") or "", 60))
    for fn, det in over.items():
        reds.append((4, "budget", f"builder {fn} over budget ({det})",
                     f"split {fn} or trim its brief in a plan commit, then drive.py --repo R --reset {fn}"))

    reds.sort(key=lambda r: r[0])
    shown = reds[:MAX_REDS]
    verdict = "BAD" if reds else "GOOD"
    rate = rate_per_h(state.get("proven_history"), proven, t_now)
    text = "; ".join(f"{w} -> {a}" for _, _, w, a in shown) or "none"
    if len(reds) > MAX_REDS:
        text += f" (+{len(reds) - MAX_REDS} more)"
    counts = {}
    for f in view:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    return {"t": iso(t_now), "seq": seq, "cycle": cycle, "verdict": verdict, "proven": proven, "total": total,
            "prev_proven": prev_proven, "rate_per_h": round(rate, 2), "counts": counts,
            "reds": [{"kind": k, "what": w, "action": a} for _, k, w, a in shown], "reds_total": len(reds),
            "checks": checks if checks is not None else "skipped", "needs_plan_since": since,
            "polish_issues": issues, "nits": nits, "trend": trend, "phase_audits": audits,
            "deferred": p.get("deferred", 0), "throughput": tp, "width": width, "failures": fails, "stacked": stacked,
            "row_count": count and {"ok": count.ok, **{b.value: len(v) for b, v in count.buckets.items()},
                                    "dropped": list(count.dropped), "extra": list(count.extra)},
            "wall": walls_doc(p, events, hosts),
            "line": f"VERDICT {verdict} proven {proven}/{total}"
                    f"{' deferred ' + str(p['deferred']) if p.get('deferred') else ''} rate {rate:.1f}/h"
                    f"{expected_text(tp, width)}{needs_plan_text(counts, p.get('odir'))}"
                    f"{'' if pol is None else ' issues ' + ('?' if issues is None else str(issues))}"
                    f"{'' if pol is None else ' nits ' + str(as_int(nits))}"
                    f"{'' if trend is None else ' trend ' + trend}"
                    f"{' ' + audit_text if audit_text else ''}"
                    f"{' failures ' + str(fails['total']) + ' top ' + fails['top'] if fails['total'] else ''}"
                    f"{stacked_text(stacked)}"
                    f" reds: {text}"}


WIDTH_FIX = ("the named rows gate the most work: drive.py already starts and lands them first; fix, unpark or split "
             "them, and split wide modules or rows so more are buildable at once")

RATE_FIX = {
    "idle slots": "slots sit idle with ready work: check that drive.py runs and is not holding (main red, a stop)",
    "needs-plan": "plan commits for the needs-plan rows free their slots; then drive.py --repo R --reset <id>",
    "blocked on deps": "too few rows are buildable at once: split rows or modules so more can run in parallel",
    "rework builds per land": "builds per land above 1.5: read the top failure reasons in log.jsonl and fix that "
                              "cause (brief, gate, plan) before adding builders",
    "landing queue": "lands are the ceiling: shorten the land gate or raise [harness] max_lands"}


def walls_doc(p, events, hosts):
    """T(N) per host count as {terms, walls, text}, or None when a term has no value (see measure).

    tags: wall, document, T(N), terms, hosts, measure, estimate, per host count, json, report, text
    """
    model = p["cfg"].get("model") if isinstance(p["cfg"].get("model"), dict) else {}
    terms = measure(events, p.get("every") or p["view"], model) if hosts else None
    if terms is None:
        return None
    walls = [wall(terms, h) for h in hosts]
    return {"terms": {k: [v.low, v.high, v.src.value] for k, v in vars(terms).items()},
            "walls": [{"hosts": vars(w.hosts), "clean": w.clean, "lower": w.lower, "upper": w.upper} for w in walls],
            "text": wall_text(walls).strip()}


def this_host(repo, model):
    """This machine, probed: its lanes and desktops for T(N) (more hosts come with the host seam, PB17a).

    tags: host, probe, this machine, lanes, desktops, cloud, model, facts, capacity, local, resources
    """
    facts = host_seam.probe("this", work=repo, lane_gb=float(model.get("lane_gb") or host_seam.LANE_GB))
    return [Hosts.of("this", [facts], anchors.host_os(), cloud=as_int(model.get("cloud")))]


def stacked_counts(events):
    """{"starts": builds started on an unlanded dep's reviewed branch, "resets": those sent back by stack_reset}.

    tags: stacked, count, starts, resets, events, dependency, branch, tally, log, stack reset
    """
    n = {"starts": 0, "resets": 0}
    for e in events:
        ev = e.get("event")
        if ev == "stacked":
            n["starts"] += 1
        elif ev == "stack_reset":
            n["resets"] += 1
    return n


def stacked_text(stacked):
    """' stacked N (R reset)'; '' when nothing stacked.

    tags: stacked, text, format, starts, resets, summary, status line, render, display
    """
    if not stacked or not (stacked["starts"] or stacked["resets"]):
        return ""
    return f" stacked {stacked['starts']}" + (f" ({stacked['resets']} reset)" if stacked["resets"] else "")


def needs_plan_text(counts, odir):
    """' needs-plan N (round in flight: ids)' from supervise.py's .overhaul/supervise/round.json; '' when N is 0.

    tags: needs plan, text, round, in flight, ids, supervise, summary, status line, format, display
    """
    n = counts.get("needs-plan", 0)
    if not n:
        return ""
    rnd = load_json(os.path.join(odir, "supervise", "round.json"), {}) if odir else {}
    ids = rnd.get("ids") if isinstance(rnd, dict) and isinstance(rnd.get("ids"), list) else []
    return f" needs-plan {n} ({'round in flight: ' + ' '.join(map(str, ids)) if ids else 'no round in flight'})"


def expected_text(tp, width=None):
    """' of expected R/h (slots S, ready N, ...)'; ready N is drive.py's count of rows it could start now.

    tags: expected, rate, text, slots, ready, build minutes, builds per land, summary, status line, format
    """
    ready = f"ready {as_int(width.get('ready'))}" if width else ""
    if not tp:
        return f" ({ready})" if ready else ""
    return (f" of expected {tp['expected']:.1f}/h (slots {tp['slots']}{', ' + ready if ready else ''}, "
            f"build {tp['build_min']:g}m, {tp['builds_per_land']:g} builds/land)")


def write_atomic(path, text):
    """Writes text to a file atomically through a temporary file.

    tags: write, atomic, file, replace, tmp file, utf-8, directory, io, save, safe
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def say(line):
    """Prints a line, falling back to ASCII when the console cannot encode it.

    tags: print, output, console, ascii, unicode, fallback, encode error, line, log, display
    """
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"))


def main(argv=None):
    """Runs the heartbeat verdict command for a repo and returns its exit code.

    tags: main, cli, entry point, argparse, verdict, heartbeat, repo, checks, timeout, command line, run
    """
    ap = argparse.ArgumentParser(description="overhaul v2 heartbeat verdict")
    ap.add_argument("--repo", required=True, help="the project repo (main's checkout)")
    ap.add_argument("--no-checks", action="store_true", help="skip the whole-tree commands")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds allowed per command")
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    if not os.path.isdir(repo):
        print(f"verdict: no repo at {repo}", file=sys.stderr)
        return 2
    t0, t_now = time.monotonic(), now()
    p = load_project(repo)
    prev = load_json(p["verdict"], {})
    prev = prev if isinstance(prev, dict) else {}
    cmds = p["cfg"].get("commands") if isinstance(p["cfg"].get("commands"), dict) else {}
    checks = None if a.no_checks else run_checks(repo, cmds, a.timeout)
    model = p["cfg"].get("model") if isinstance(p["cfg"].get("model"), dict) else {}
    doc = judge(p, prev, t_now, checks, read_log(p["log"]), this_host(repo, model))
    write_atomic(p["verdict"], json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    land.trace(p["log"], tracelog.Kind.VERDICT, "-", "verdict", doc["line"], time.monotonic() - t0, 0,
               parse_t(doc["t"]).timestamp(), step="verdict", outcome=doc["verdict"], end=time.time())
    say(doc["line"])
    return 0 if doc["verdict"] == "GOOD" else 1


if __name__ == "__main__":
    sys.exit(main())
