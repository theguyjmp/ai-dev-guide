"""fleet-train's landing steps write the one trace (release plan section 3, T3): every trunk.py push outcome, hold,
revert, unhold and verifier round is a typed tracelog event (a refusal, hold or deferral names its rule and the inputs
it read; a push carries its patch-id, so a refusal joins a later land of the same change), trunk-events.jsonl is
retired, beat_alarms.scaling reads the trace, gate_sha's gate is one check event, harness.event refuses a typed
refusal without its why.

Usage: py -3 tests/test_trace_emits.py"""
from __future__ import annotations

import os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
os.environ["HARNESS_HOME"] = tempfile.mkdtemp()  # harness (gate_sha's) writes its trace here, never the kit's state
import trunk as tk  # noqa: E402
import beat_alarms  # noqa: E402

sys.path.append(str(HERE.parents[1] / "overhaul-build" / "scripts"))
import tracelog  # noqa: E402
from tracelog import Kind  # noqa: E402
from testcheck import check, done  # noqa: E402


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(d, name: str, text: str, base: str) -> str:
    git(d, "checkout", "-q", "--detach", base)
    Path(d, name).write_text(text, encoding="utf-8")
    git(d, "add", "-A")
    git(d, "commit", "-qm", name)
    return git(d, "rev-parse", "HEAD")


def ok_log(t: tk.Trunk, base: str, sha: str) -> str:
    return f"CHECKED {sha} {t.patch_id(base, sha)}\nGATES OK\n"


with tempfile.TemporaryDirectory() as d:
    repo, st = Path(d) / "repo", Path(d) / "state" / "trunk"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    Path(repo, "README").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    root = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "integ")
    git(repo, "branch", "verified")
    t = tk.Trunk(repo, st)
    trace = Path(d) / "state" / "events.jsonl"
    check("the trace is the project's events.jsonl beside the trunk state folder", t.trace == trace, t.trace)

    def last() -> tracelog.TraceEvent:
        return tracelog.read(trace).events[-1]

    a = commit(repo, "a.txt", "a\n", root)
    pid_a = t.patch_id(root, a)
    t.push(a, root, f"CHECKED {a} x\n")
    e = last()
    check("a refused push is a refuse event naming its rule and the input it read",
          e.kind is Kind.REFUSE and e.rule == tk.Rule.CHECK_LOG and e.inputs == ("check log",) and e.sha == a, e)
    check("the refusal carries the change's patch-id (the join to a later land)", e.patch_id == pid_a, e)
    code, rid = t.push(a, root, ok_log(t, root, a), rows=("R1", "R2"))
    e = last()
    check("a landed push is a land event: sha, patch-id, timed, no copy of the receipt",
          code == tk.PUSHED and e.kind is Kind.LAND and e.name == "push" and e.sha == a and e.patch_id == pid_a
          and e.end is not None and e.end >= e.start and "id" not in e.extra and "rows" not in e.extra, e)
    b = commit(repo, "b.txt", "b\n", root)
    t.push(b, root, ok_log(t, root, b))
    e = last()
    check("a stale base (RACE) is a deferral naming the trunk it read",
          e.kind is Kind.DEFER and e.rule == tk.Rule.TRUNK_MOVED and f"integ@{a}" in e.inputs and e.outcome == "RACE", e)
    c2 = commit(repo, "a.txt", "changed\n", a)
    t.push(c2, a, ok_log(t, root, b))
    e = last()
    check("a changed patch (RECHECK) is a deferral", e.kind is Kind.DEFER and e.rule == tk.Rule.PATCH_CHANGED, e)
    (st / "hold.txt").write_text("held by hand\n", encoding="utf-8")
    t.push(c2, a, ok_log(t, a, c2))
    e = last()
    check("a held push is a held event: the hold rule, hold.txt read",
          e.kind is Kind.HELD and e.rule == tk.Rule.HOLD and e.inputs == ("hold.txt",), e)
    r = t.verify(lambda sha: True)
    check("a held round is a held event", r.held and last().kind is Kind.HELD and last().name == "verify", last())
    t.unhold("cleared in the test")
    e = last()
    check("unhold is an overrule naming why", e.kind is Kind.OVERRULE and e.rule == tk.Rule.UNHOLD
          and "why: cleared in the test" in e.inputs and e.outcome == "held by hand", e)

    n = len(tracelog.read(trace).events)
    t.verify(lambda sha: True)
    moved = tracelog.read(trace).events[n:]
    check("a round that moves `verified` writes one verified event per row of each push it verified, keyed by the "
          "push's sha and patch-id (T5 counts a land at its verification), and no verdict beside them",
          [(e.kind, e.name, e.row, e.sha, e.patch_id) for e in moved]
          == [(Kind.VERIFIED, "verified", r, a, pid_a) for r in ("R1", "R2")], moved)
    check("... the push `verified` moved to carries the round's time once (T5's verifier round), with its pushes",
          [(e.row, e.extra.get("pushes")) for e in moved if e.end is not None] == [("R1", 1)]
          and moved[0].end >= moved[0].start, moved)
    n = len(tracelog.read(trace).events)
    t.verify(lambda sha: 1 / 0)
    check("a round with nothing to gate writes nothing (the round median counts only rounds that gated)",
          len(tracelog.read(trace).events) == n)
    bad = commit(repo, "bad.txt", "bad\n", a)
    t.push(bad, a, ok_log(t, a, bad))
    t.verify(lambda sha: False)
    evs = tracelog.read(trace).events
    rev = [x for x in evs if x.kind is Kind.REVERT]
    check("the verifier's revert of a red push is a revert event: the revert's sha and patch-id, the range undone",
          len(rev) == 1 and rev[0].sha == t.rev("integ") and rev[0].patch_id and rev[0].inputs == (f"{a}..{bad}",),
          rev)
    check("the red round is a timed verdict event, red", evs[-1].kind is Kind.VERDICT and evs[-1].outcome == "red"
          and evs[-1].sha == bad and evs[-1].end is not None, evs[-1])
    check("trunk-events.jsonl is retired: nothing writes it",
          not list(Path(d).rglob("trunk-events.jsonl")) and "trunk-events" not in Path(tk.__file__).read_text("utf-8"))

    marks = beat_alarms.trunk_marks(tracelog.read(trace).events)
    check("the scaling alarm reads the trace: the two landed pushes and the `verified` move with its pushes; refused, "
          "held and deferred pushes are not counted",
          sorted(m["event"] for m in marks) == ["push", "push", "verified"]
          and [m["pushes"] for m in marks if m["event"] == "verified"] == [1], marks)
    got = beat_alarms.scaling(marks, 39, tracelog.read(trace).events[-1].start + 5 * 3600)
    check("scaling still fires over the trace's marks", len(got) == 1 and got[0].startswith("SCALING 1 of 2"), got)

import gate_sha as g  # noqa: E402  after HARNESS_HOME: its harness writes the temp state

g.judge = lambda sha, base: (g.RED, ["tests/a.rs::x"])
g.h.git = lambda *a, **k: type("R", (), {"stdout": "abc"})()
g.main(["abc"])
e = tracelog.read(g.h.ST / "events.jsonl").events[-1]
check("the verifier's gate on one sha is one timed check event: step, sha, outcome",
      e.kind is Kind.CHECK and e.step == "verifier_gate" and e.sha == "abc" and e.outcome == "red"
      and e.end is not None and e.end >= e.start, e)
try:
    g.h.event("silent", kind="refuse", row="R1")
    check("harness.event refuses a typed refusal without its rule and inputs", False)
except tracelog.TraceRefused:
    check("harness.event refuses a typed refusal without its rule and inputs", True)
check("... and writes nothing for it", tracelog.read(g.h.ST / "events.jsonl").events[-1].name != "silent")
g.h.event("claimed", kind="claim", row="R1", started=123.0, end=124.0)
e = tracelog.read(g.h.ST / "events.jsonl").events[-1]
check("harness.event types a kind and takes its start", e.kind is Kind.CLAIM and e.start == 123.0 and e.end == 124.0
      and e.row == "R1", e)
g.h.event("desk_replay", kind="unit", row="R1")
e = tracelog.read(g.h.ST / "events.jsonl").events[-1]
check("a `kind` key that names no trace kind is read as before (untyped, kept)", e.kind is None
      and e.extra.get("kind") == "unit", e)
P1, P2 = "1" * 40, "2" * 40
moved = [tracelog.TraceEvent(Kind.VERIFIED, row="R1", sha="s1", patch_id=P1, start=4000.0),
         tracelog.TraceEvent(Kind.VERIFIED, row="R1", sha="s2", patch_id=P2, start=1000.0, end=4000.0),
         tracelog.TraceEvent(Kind.VERIFIED, row="R2", sha="s2", patch_id=P2, start=4000.0)]
check("the scaling alarm counts each verified push once, at the move (a timed one's end), however many rows it names",
      beat_alarms.trunk_marks(moved) == [{"event": "verified", "ts": 4000.0, "pushes": 1}] * 2,
      beat_alarms.trunk_marks(moved))
with tempfile.TemporaryDirectory() as d:
    repo = Path(d)
    git(repo, "init", "-q", "-b", "main")
    Path(repo, "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    root = git(repo, "rev-parse", "HEAD")
    a = commit(repo, "a.txt", "b\n", root)
    want = tracelog.diff_patch_id(git(repo, "diff", "--binary", root, a) + "\n", cwd=repo)
    t = tk.Trunk(repo, Path(d) / "state")
    check("trunk's patch-id is tracelog.diff_patch_id's (the one owner), 'empty' for no change",
          (t.patch_id(root, a), t.patch_id(a, a)) == (want, "empty"), (t.patch_id(root, a), want))
    out = subprocess.run([sys.executable, str(HERE / "trunk.py"), "--repo", str(repo), "--state", str(Path(d) / "state"),
                          "patch-id", "--base", root, "--sha", a], capture_output=True, text=True)
    check("trunk.py patch-id prints it: push.sh's CHECKED line reads it there", out.stdout.strip() == want, out)
check("push.sh computes no patch-id of its own", "patch-id --stable" not in (HERE / "push.sh").read_text("utf-8"))
done()
