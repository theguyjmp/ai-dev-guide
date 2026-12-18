"""fleet_beat alarms as testable functions; each returns its alarm lines."""
from __future__ import annotations

import json
import sys

import quarantine

REPEAT_WINDOW = 6


def cloud_status(run) -> dict:
    """`cloud.py status` as a dict; {} when it is missing, crashes or prints anything else.

    tags: cloud, status, subprocess, json, parse, last line, fleet, run, fallback, empty, dict, query
    """
    try:
        lines = run([sys.executable, "cloud.py", "status"]).stdout.strip().splitlines()
        cs = json.loads(lines[-1])
    except (IndexError, ValueError, OSError, AttributeError):
        return {}
    return cs if isinstance(cs, dict) else {}


def known_red(h) -> list:
    """tags: known red, alarm, tests, main, skipped, quarantine, fix status, gate, report, red tests, lines, beat"""
    kr = h.known_red()
    if not kr:
        return []
    return [f"KNOWN-RED {len(kr)} proven tests red on main, skipped by the gate: "
            + "; ".join(f"{t.split('::')[-1]}: {quarantine.fix_status(h, t)}" for t in sorted(kr))
            + ". The train releases each once it passes alone on main"]


def open_requests(h, now: float, lane=lambda rel: "") -> list:
    """One alarm per open request no live lane (`lane(rel)` -> its name) works on; the dispatcher also skips live agents.

    tags: requests, open, alarm, lane, no agent, notes, unattended, quarantine, report, beat, stale, lines
    """
    return [f"REQUEST notes/requests/{p.name}: open over 10 min with no agent on it: read it and fix it as it says"
            for p in quarantine.open_requests(h, now) if not lane(f"notes/requests/{p.name}")]


def repeat_test(h, ev: list) -> list:
    """tags: repeat, failing test, gate stages, acceptance, window, flaky, known red, alarm, count, green alone, interaction, history"""
    gates = [e for e in ev if e.get("event") == "gate_stage" and str(e.get("stage", "")).startswith("acceptance")]
    failed = [t for e in gates[-REPEAT_WINDOW:] for t in set(e.get("failed", []))]
    rep = sorted({t for t in failed if failed.count(t) >= 2} - h.known_red_tests())
    if not rep:
        return []
    return [f"REPEAT-TEST {rep[0]} failed {failed.count(rep[0])} of the last {REPEAT_WINDOW} gates but is green alone on "
            f"main (a row interaction, or not yet checked): {quarantine.fix_status(h, rep[0])}"]


def origin_behind(git_out) -> list:
    """The train pushes with check=False, so a failed push is silent.

    tags: origin, behind, git, rev-list, commits, push, failed push, alarm, main, unpushed, detect, count
    """
    out = git_out("rev-list", "--count", "origin/main..main").strip()
    if not out.isdigit() or int(out) == 0:
        return []
    return [f"ORIGIN-BEHIND origin main is {out} commits behind the train's main: `git push origin main` in the repo "
            "and read why the train's push failed"]


SCALE_PER_SESSION = 0.3  # verified pushes per running session-hour
SCALE_STALL_H = 1.0


def trunk_marks(events: list) -> list:
    """scaling's input from the trace (tracelog.read's events): trunk.py's landed pushes and verified pushes as
    {event, ts, pushes}, `ts` when it ended. A verified push is one mark however many rows its verified events name, at
    the move (the timed one's end). A refused, held or deferred push is a `push` event too, of another kind: not
    counted.

    tags: trunk, marks, events, push, verified, landed, timestamps, trace, scaling input, dedupe sha, extract, throughput
    """
    marks, verified = [], set()
    for e in events:
        if (e.name, e.kind) == ("push", "land"):
            marks.append({"event": e.name, "ts": e.end or e.start, **e.extra})
        elif (e.name, e.kind) == ("verified", "verified") and e.sha not in verified:
            verified.add(e.sha)
            marks.append({"event": e.name, "ts": e.end or e.start, "pushes": 1})
    return marks


def scaling(trunk_events: list, sessions: int, now: float, hours: float = 6.0) -> list:
    """SCALING when the line is slower than its agents (CYCLE.md "Measure before claiming speed").

    tags: scaling, throughput, pushes, verified, sessions, rate, stall, window, alarm, bottleneck, session hour, slow line
    """
    t0 = now - hours * 3600
    ev = [e for e in trunk_events if e.get("ts", 0) >= t0]
    verified = [e for e in ev if e.get("event") == "verified"]
    pushed = sum(1 for e in ev if e.get("event") == "push")
    if not pushed:
        return []
    done = sum(e.get("pushes", 0) for e in verified)
    marks = [t0, *sorted(e["ts"] for e in verified), now]
    stall = max(b - a for a, b in zip(marks, marks[1:])) / 3600
    rate = done / hours / max(sessions, 1)
    if rate >= SCALE_PER_SESSION and stall <= SCALE_STALL_H:
        return []
    return [f"SCALING {done} of {pushed} pushes verified in {hours:g} h with {sessions} sessions ({rate:.2f} per "
            f"session-hour), longest stretch without a verified move {stall:.1f} h: find the design cause (one shared "
            "approval line, shared files, waits between systems, plan supply) and fix it or bring it to the owner; "
            "never only the stall in front of you"]


LOST_SHARE = 0.2


def lost_work(ev: list, now: float, hours: float = 6.0) -> list:
    """LOST-WORK when over LOST_SHARE of a lane's sessions ended silent (cloud_<lane state> events in the window).

    tags: lost work, silent sessions, cloud lane, share, window, events, landed, salvaged, alarm, queued, count, threshold
    """
    t0, ends = now - hours * 3600, {}
    for e in ev:
        if e.get("ts", 0) >= t0 and str(e.get("event", "")).startswith("cloud_") and "silent" in e:
            n = ends.setdefault(e["event"][6:], [0, 0, 0])
            for i, k in enumerate(("queued", "salvaged", "silent")):
                n[i] += len(e.get(k) or ())
    lost = {k: n for k, n in ends.items() if n[2] > LOST_SHARE * sum(n)}
    return [f"LOST-WORK {k}: {n[2]} of {sum(n)} sessions in {hours:g} h ended with nothing landed and no reason "
            f"({n[0]} landed, {n[1]} sent back): follow one of those tasks from claim to check to push to landing and "
            "find where its work is lost, before any other bottleneck fix" for k, n in sorted(lost.items())]
