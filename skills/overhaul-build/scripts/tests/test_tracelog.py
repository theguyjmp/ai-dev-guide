"""tracelog.py, the one trace owner (RELEASE-harness-next section 3, T1): the typed event and its refusals, the one
writer (concurrent writers included), the one reader over today's drive and fleet-train records, and drive's readers
(verdict, watchdog, dash's source) reading what the writer writes as they read the old lines.

  py -3 tests/test_tracelog.py
"""
from __future__ import annotations

import dataclasses, gzip, json, sys, tempfile, threading
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import tracelog as tl  # noqa: E402
import verdict  # noqa: E402
import watchdog  # noqa: E402
from testcheck import check, done  # noqa: E402

K = tl.Kind
TMP = Path(tempfile.mkdtemp(prefix="test-tracelog-"))
# Lines in today's shapes, as main's writers wrote them before T1 (drive, land, verdict; fleet-train harness.event).
DRIVE_OLD = [
    {"t": "2026-12-17T10:00:00-06:00", "fn": "A1", "event": "build_start", "detail": "slot 1", "seconds": 0.0,
     "tokens": None},
    {"t": "2026-12-17T10:20:00-06:00", "fn": "A1", "event": "land_ok", "detail": "landed", "seconds": 61.2,
     "tokens": None},
    {"t": "2026-12-17T10:30:00-06:00", "fn": "-", "event": "verdict", "detail": "GOOD", "seconds": 3.0, "tokens": 0},
    {"t": "2026-12-17T10:31:00-06:00", "fn": None, "event": "watchdog", "detail": "starved", "seconds": 0.0,
     "tokens": None},
]
EVENTS_OLD = [
    {"t": "2026-12-17T16:00:00Z", "ts": 1797523200.0, "event": "claim", "row": "B2", "sha": "abc123"},
    {"t": "2026-12-17T16:05:00Z", "ts": 1797523500.0, "event": "land", "rows": ["B2", "B3"], "sha": "def456"},
    {"t": "2026-12-17T16:06:00Z", "ts": 1797523560.0, "event": "reject", "row": "B4", "kind": "refuse",
     "reason": "an old line that names no rule"},
]


def write_lines(path: Path, recs: list, tail: str = "") -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in recs) + tail, encoding="utf-8")
    return path


def refused(make) -> str:
    try:
        make()
    except tl.TraceRefused as e:
        return str(e)
    return ""


# ---- the typed event ----
check("Kind is the plan's kinds, defect included", [k.value for k in K] == [
    "claim", "build", "check", "verdict", "land", "verified", "revert", "refuse", "held", "defer", "overrule", "note",
    "defect", "search", "tag", "vocab_gap"], list(K))
check("TraceEvent has the plan's twelve fields first, in order",
      [f.name for f in dataclasses.fields(tl.TraceEvent)][:12] == ["kind", "row", "sha", "host", "step", "start", "end",
                                                                   "outcome", "rule", "inputs", "run", "lane"])
ev = tl.TraceEvent(K.LAND, row="A1", sha="abc", start=1.0)
try:
    ev.row = "A2"  # type: ignore[misc]
    frozen = False
except dataclasses.FrozenInstanceError:
    frozen = True
check("a TraceEvent is frozen", frozen)
check("a typed event's name is its kind", ev.name == "land" and ev.record()["event"] == "land", ev.record())
for kind in (K.REFUSE, K.HELD):
    for label, kw in (("no rule", {"inputs": ("FUNCTIONS.md",)}), ("no inputs", {"rule": "RULES.md 62"}),
                      ("neither", {})):
        check(f"a {kind} event with {label} is refused at construction",
              "names its rule and the inputs" in refused(lambda: tl.TraceEvent(kind, row="A1", **kw)))
    ok = tl.TraceEvent(kind, row="A1", rule="HeldWhy.DEP", inputs=["spec/FUNCTIONS.md:A0"])
    check(f"a {kind} event with its rule and inputs is built, inputs a tuple", ok.inputs == ("spec/FUNCTIONS.md:A0",))
check("an empty input is refused", "non-empty strings" in refused(
    lambda: tl.TraceEvent(K.REFUSE, rule="R", inputs=("",))))
check("a kind given as a bare string is refused", "not a trace Kind" in refused(lambda: tl.TraceEvent("land")))
check("an event with no kind and no name is refused", "legacy name" in refused(lambda: tl.TraceEvent(None)))
check("extra may not repeat a set typed field", "repeats row" in refused(
    lambda: tl.TraceEvent(K.LAND, row="A1", extra={"row": "A2"})))
check("extra may not carry a stamp key", "repeats t" in refused(lambda: tl.TraceEvent(K.LAND, extra={"t": "x"})))
try:
    ev.extra["x"] = 1  # type: ignore[index]
    sealed = False
except TypeError:
    sealed = True
check("extra is read-only", sealed)

# ---- one writer, one reader ----
log = TMP / "one" / ".overhaul" / "log.jsonl"
typed = tl.TraceEvent(K.REFUSE, row="A3", sha="0123abcd", host=tl.host_id(), step="clippy", start=1797523200.5,
                      end=1797523260.0, outcome="REFUSED", rule="RULES.md 41", inputs=("src/a.rs",), run="r1",
                      lane="l2", extra={"detail": "an unwrap"})
tl.emit(log, typed)
back = tl.read(log).events
check("emit makes the folder and read gives back the equal typed event", back == (typed,), back)
rec = json.loads(log.read_text(encoding="utf-8"))
check("the record writes t, ts and event first, then the set fields by name, then extra",
      list(rec)[:3] == ["t", "ts", "event"] and rec["rule"] == "RULES.md 41" and rec["inputs"] == ["src/a.rs"]
      and rec["detail"] == "an unwrap" and "kind" in rec, rec)
check("a line ends in LF only", not log.read_bytes().count(b"\r"))
sub_ms = tl.TraceEvent(K.NOTE, start=1797523200.0004, name="note")  # a reader's since taken a moment before it
check("ts keeps the start's full precision: a since at the start, taken in the same ms, still reads the event",
      sub_ms.record()["ts"] == sub_ms.start and tl.parse(json.dumps(sub_ms.record())).start == sub_ms.start,
      sub_ms.record())
edge = TMP / "edge" / "events.jsonl"  # an archive's name holds its newest record's time to the microsecond only
newest = tl.TraceEvent(K.NOTE, start=1797523200.0000004, name="archived")
tl.archive_dir(edge).mkdir(parents=True)
(tl.archive_dir(edge) / "events-20261217T160000.000000Z.jsonl.gz").write_bytes(
    gzip.compress((json.dumps(newest.record()) + "\n").encode()))
tl.emit(edge, tl.TraceEvent(K.NOTE, start=1797523300.0, name="live"))
check("a since inside the archive name's microsecond still reads the archive's newest record",
      [e.name for e in tl.read(edge, since=newest.start - 1e-7, archived=True).events] == ["archived", "live"])
check("t is UTC in one format, Z, as the harness's own stamps", rec["t"] == "2026-12-17T16:00:00Z", rec["t"])

drive_old = write_lines(TMP / "old-log.jsonl", DRIVE_OLD, '{"t": "2026-12-17T10:40:00-06:00", "fn": "A2", "ev')
got = tl.read(drive_old).events
check("drive's old lines load as typed legacy events; the half-written last line is skipped", len(got) == 4, got)
check("land_ok and build_start load as land and build; verdict as verdict; watchdog has no kind",
      [e.kind for e in got] == [K.BUILD, K.LAND, K.VERDICT, None], [e.kind for e in got])
check("a drive line's fn fills row ('-' and null are no row) and stays in extra for drive's readers",
      [e.row for e in got] == ["A1", "A1", None, None] and got[0].extra["fn"] == "A1" and got[2].extra["fn"] == "-")
check("a drive line's detail, seconds and tokens stay as they were", got[1].extra["detail"] == "landed"
      and got[1].extra["seconds"] == 61.2 and got[1].extra["tokens"] is None)
check("a drive line's start is its local ISO t", abs(got[0].start - 1797523200.0) < 1, got[0].start)
check("read(since) keeps the events from since on", [e.name for e in tl.read(drive_old, 1797524400.0).events]
      == ["land_ok", "verdict", "watchdog"])

events_old = write_lines(TMP / "events.jsonl", EVENTS_OLD, "\n\nnot json\n[1, 2]\n")
got = tl.read(events_old).events
check("fleet-train's old lines load: blank, non-JSON and non-object lines skipped", len(got) == 3, got)
check("a fleet-train line's ts is its start and its row and sha fill the typed fields",
      got[0].start == 1797523200.0 and got[0].kind == K.CLAIM and (got[0].row, got[0].sha) == ("B2", "abc123"))
check("keys outside the schema (rows) stay in extra", got[1].kind == K.LAND and got[1].extra["rows"] == ["B2", "B3"])
check("an old refuse line without its rule loads, untyped, its kind key kept", got[2].kind is None
      and got[2].extra["kind"] == "refuse" and got[2].extra["reason"].startswith("an old line"), got[2])
check("a missing trace file reads as no events", tl.read(TMP / "none.jsonl").events == ())

# ---- drive's readers read what log_event writes as they read the old line ----
ov = TMP / "proj" / ".overhaul"
new_log = ov / "log.jsonl"
for old in DRIVE_OLD:
    at = verdict.parse_t(old["t"]).timestamp()
    tl.log_event(new_log, old["fn"], old["event"], old["detail"], old["seconds"], old["tokens"], at=at)
seen = verdict.read_log(str(new_log))
keys = ("fn", "event", "detail", "seconds", "tokens")
check("verdict.read_log sees each old line's fn, event, detail, seconds and tokens",
      [{k: e[k] for k in keys} for e in seen] == [{k: o[k] for k in keys} for o in DRIVE_OLD], seen)
check("each new line's t parses to the old line's time", [verdict.parse_t(e["t"]) for e in seen]
      == [verdict.parse_t(o["t"]) for o in DRIVE_OLD])
wd = watchdog.events(ov)
check("watchdog's tail reader gets each line's ts from its t", [round(e["ts"]) for e in wd]
      == [round(verdict.parse_t(o["t"]).timestamp()) for o in DRIVE_OLD], wd)
more = tl.log_event(new_log, "A9", "land_timeout", "slow", 9.04, slowest="cargo test", slowest_s=8.0)
check("log_event keeps a writer's own keys after drive's and returns the event written",
      json.loads(new_log.read_text(encoding="utf-8").splitlines()[-1])["slowest"] == "cargo test"
      and more.extra["seconds"] == 9.0 and more.row == "A9")

# ---- concurrent writers ----
busy = TMP / "busy" / "events.jsonl"
N_THREADS, N_EACH = 8, 60


def writer(i: int) -> None:
    for j in range(N_EACH):
        tl.emit(busy, tl.TraceEvent(K.CHECK, row=f"R{i}", step=f"s{j}", extra={"pad": "x" * 2000}))


threads = [threading.Thread(target=writer, args=(i,)) for i in range(N_THREADS)]
for t in threads:
    t.start()
for t in threads:
    t.join()
lines = busy.read_text(encoding="utf-8").splitlines()
check("concurrent writers of one file leave every line whole", len(lines) == N_THREADS * N_EACH
      and len(tl.read(busy).events) == N_THREADS * N_EACH, len(lines))

# ---- patch_id: the change's stable id, so a refusal and a later land of the same change join (T5) ----
DIFF = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n"
MOVED = DIFF.replace("@@ -1,2 +1,2 @@", "@@ -40,2 +40,2 @@")  # the same change on another base
pid = tl.diff_patch_id(DIFF, cwd=TMP)
check("diff_patch_id gives a 40-hex git patch-id, the same for the same change on another base, None for no diff",
      bool(pid) and tl.PATCH_ID.fullmatch(pid) and tl.diff_patch_id(MOVED, cwd=TMP) == pid
      and tl.diff_patch_id(DIFF.replace("+TWO", "+Two"), cwd=TMP) != pid and tl.diff_patch_id("  \n") is None, pid)
check("patch_id is a typed field after the plan's twelve", [f.name for f in dataclasses.fields(tl.TraceEvent)][12]
      == "patch_id")
refusal = tl.TraceEvent(K.REFUSE, row="A5", patch_id=pid, rule="RULES.md 41", inputs=("src/a.rs",), start=10.0)
landed = tl.TraceEvent(K.LAND, row="A5", patch_id=pid, sha="feed", start=20.0)
pfile = TMP / "pid" / "log.jsonl"
for e in (refusal, landed):
    tl.emit(pfile, e)
back = tl.read(pfile).events
check("a refusal and the later land of the same change read back with the same typed patch_id",
      back == (refusal, landed) and {e.patch_id for e in back} == {pid}
      and json.loads(pfile.read_text(encoding="utf-8").splitlines()[0])["patch_id"] == pid, back)
check("a patch_id that is not a git patch-id is refused at construction", "not a git patch-id" in refused(
    lambda: tl.TraceEvent(K.CHECK, patch_id="abc")))
old_pid = write_lines(TMP / "old-pid.jsonl", [{"t": "2026-12-17T10:00:00-06:00", "fn": "A6", "event": "land_ok",
                                               "patch_id": "not-a-patch-id"}])
got = tl.read(old_pid).events
check("an old line with a malformed patch_id still loads, the value kept in extra", len(got) == 1
      and got[0].patch_id is None and got[0].extra["patch_id"] == "not-a-patch-id", got)

ev = tl.typed("refuse", "integ_refusal", 5.0, rule="stray-rows", inputs=["integ", "tip"], slot="3")
check("typed fills the typed fields from its keys and keeps the rest in extra", ev.kind is K.REFUSE
      and ev.rule == "stray-rows" and ev.inputs == ("integ", "tip") and ev.start == 5.0 and dict(ev.extra) == {"slot": "3"},
      ev)
check("typed refuses a refuse event without its rule, where legacy would keep it untyped",
      "names its rule" in refused(lambda: tl.typed("refuse", "integ_refusal", inputs=["integ"])))
ev = tl.typed("note", "said", 3.0, name="x", at="y")
check("typed takes kind, name and time positionally: data keys name and at stay data",
      ev.name == "said" and ev.start == 3.0 and ev.kind is K.NOTE and dict(ev.extra) == {"name": "x", "at": "y"},
      ev)
check("typed refuses a kind outside Kind", "not a trace Kind" in refused(lambda: tl.typed("released", "x")))
check("a loop's uncaught exception is a typed defect, with its rule and inputs",
      tl.typed(K.DEFECT, "cloud_error", rule="KeyError", inputs=["cloud"], error="boom").kind is K.DEFECT)
check("typed refuses a defect without its why", "names its rule" in refused(lambda: tl.typed(K.DEFECT, "cloud_error")))
PID = "ab" * 20
for kind, kw in (("verified", {"sha": "c0ffee", "patch_id": PID}), ("note", {}),
                 ("defect", {"rule": "KeyError", "inputs": ["drive"]})):
    p = TMP / f"kind-{kind}.jsonl"
    tl.emit(p, tl.typed(kind, f"{kind}_ev", 7.0, row="R1", **kw))
    got = tl.read(p).events
    check(f"{kind} round-trips through emit and read", len(got) == 1 and got[0].kind is K(kind) and got[0].row == "R1"
          and got[0].sha == kw.get("sha") and got[0].patch_id == kw.get("patch_id") and got[0].rule == kw.get("rule"), got)
check("a verified event without its sha or patch_id is refused",
      all("keyed by its sha and patch_id" in refused(lambda kw=kw: tl.typed("verified", "v", **kw))
          for kw in ({}, {"sha": "c0ffee"}, {"patch_id": PID})))
got = tl.read(write_lines(TMP / "old-verified.jsonl", [{"event": "verified", "kind": "verified", "ts": 1.0}])).events
check("an old verified line without its key still loads, untyped", len(got) == 1 and got[0].kind is None
      and got[0].extra["kind"] == "verified", got)

# ---- T1r: the one reader's tail, cursor and archives; rotation; the land event and its backfill ----------------------
rot = TMP / "rot" / "log.jsonl"
for i in range(60):  # 60 records an hour apart, the last at T0
    tl.emit(rot, tl.TraceEvent(K.BUILD, row=f"R{i}", start=1797523200.0 - (59 - i) * 3600))
whole = [e.row for e in tl.read(rot).events]
archive = tl.rotate(rot, max_bytes=100, keep_s=10 * 3600, now=1797523200.0)
check("rotate moves the records older than keep_s to a gzip archive beside the file", archive is not None
      and archive.parent == tl.archive_dir(rot) and len(tl.read(rot).events) == 11, archive)
check("a rotated trace reads whole with archived=True, in order", [e.row for e in tl.read(rot, archived=True).events]
      == whole)
check("archived with since reads back only to since", [e.row for e in tl.read(rot, 1797523200.0 - 20 * 3600,
      archived=True).events] == whole[-21:])
crash = rot.read_bytes()  # a crash between archive and cut: the archive's lines are also still live
tl.rotate(rot, max_bytes=100, keep_s=5 * 3600, now=1797523200.0)
check("a second rotation's archive joins the first; no line is read twice", [e.row for e in tl.read(
    rot, archived=True).events] == whole)
tail = tl.read(rot, tail_bytes=120).events
check("tail_bytes reads only the file's end, its cut first line dropped", 0 < len(tail) < 3 and tail[-1].row == "R59",
      tail)
check("tail_bytes with a cursor or the archives is refused", "tail_bytes" in refused(
    lambda: tl.read(rot, tail_bytes=10, archived=True)))

land_log = TMP / "land" / "log.jsonl"
tl.log_event(land_log, "A1", "build_end")
mark = tl.read(land_log).cursor
tl.log_event(land_log, "A2", "land_ok")
tl.log_event(land_log, "A2", "land_fail")
after = tl.read(land_log, cursor=mark)
check("a cursor read after a land returns only that land's events", [(e.row, e.name) for e in after.events]
      == [("A2", "land_ok"), ("A2", "land_fail")], after)
check("a cursor read with nothing new returns nothing and the same place", tl.read(land_log, cursor=after.cursor)
      .events == () and tl.read(land_log, cursor=after.cursor).cursor == after.cursor)
with land_log.open("ab") as fh:
    fh.write(b'{"event": "half')
check("a half-written last line waits for the next read", tl.read(land_log, cursor=after.cursor).events == ())

moved = TMP / "moved" / "log.jsonl"
for i in range(10):
    tl.emit(moved, tl.TraceEvent(K.BUILD, row=f"M{i}", start=1797523200.0 - (9 - i) * 3600))
at6 = tl.Cursor(*[getattr(tl.read(moved).cursor, f) for f in ("offset", "mark", "mark_len")])
tl.emit(moved, tl.TraceEvent(K.LAND, row="M10", start=1797523200.0 + 1))
before = tl.read(moved, cursor=at6).events
tl.rotate(moved, max_bytes=10, keep_s=1.5 * 3600, now=1797523200.0)
check("after a rotation cuts the file's head, a cursor read returns exactly the later events",
      [e.row for e in tl.read(moved, cursor=at6).events] == [e.row for e in before] == ["M10"])
gone = tl.read(moved, archived=True).events  # M0..M10, M0..M7 now archived
line3 = next(ln for ln in gzip.decompress(next(tl.archive_dir(moved).glob("*.gz")).read_bytes()).splitlines(True)
             if b'"M3"' in ln)
at3 = tl.Cursor(len(line3) + 1, tl._digest(line3), len(line3))  # its offset is stale: the line is no longer live
check("a cursor whose line was rotated out reads the archive after it with archived=True",
      [e.row for e in tl.read(moved, cursor=at3, archived=True).events] == [e.row for e in gone][4:], gone)
check("without the archives that cursor reads the whole live file", [e.row for e in tl.read(moved, cursor=at3).events]
      == [e.row for e in tl.read(moved).events])

ledger = TMP / "perf-debt.jsonl"
write_lines(ledger, [{"t": 100.0, "test": "a", "out": "x" * 50}, {"t": 9000.0, "test": "b", "out": "y"}])
slimmed = tl.slim_if_over(ledger, tl.archive_dir(ledger), 10, 3600, 9000.0, lambda r: r.get("t"),
                          lambda r: {k: v for k, v in r.items() if k != "out"} if "out" in r else None)
rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()]
check("a ledger's rotation slims its old records in place, the full lines archived, no line moved",
      slimmed is not None and rows == [{"t": 100.0, "test": "a"}, {"t": 9000.0, "test": "b", "out": "y"}]
      and b'"out"' in gzip.decompress(slimmed.read_bytes()), rows)

import subprocess as sp  # noqa: E402
repo = TMP / "door"
sp.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
for n in range(3):
    (repo / f"f{n}.txt").write_text(f"{n}\n", encoding="utf-8")
    sp.run(["git", "-C", str(repo), "add", "."], check=True)
    sp.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", f"c{n}"], check=True)
stack = TMP / "stacker" / "events.jsonl"
assert tl.main(["land", "--trace", str(stack), "--repo", str(repo), "--base", "HEAD~1", "--head", "HEAD",
                "--lane", "harness-next", "--row", "wip/build-X-1"]) == 0
door = tl.read(stack).events
check("the door's land line writes one typed land event: sha, lane, row, repo, the change's patch_id", len(door) == 1
      and door[0].kind is K.LAND and door[0].lane == "harness-next" and door[0].row == "wip/build-X-1"
      and door[0].step == "door" and door[0].extra["repo"] == "door" and tl.PATCH_ID.fullmatch(door[0].patch_id or ""),
      door)
root = sp.run(["git", "-C", str(repo), "rev-list", "--max-parents=0", "HEAD"], capture_output=True, text=True).stdout
filled = tl.backfill_lands(stack, repo, "HEAD", "harness-next", root.strip())  # c1 and c2 landed; c2 by the door
check("the backfill writes the earlier first-parent lands, oldest first, skipping a sha already landed",
      [e.step for e in filled] == ["backfill"] and len(tl.read(stack).events) == 2, filled)
check("a second backfill writes nothing", tl.backfill_lands(stack, repo, "HEAD", "harness-next", "HEAD~2") == [])
EV = TMP / "events" / "log.jsonl"
for name in ("check", "land_ok", "check", "land_fail", "watchdog"):
    tl.log_event(EV, "F1", name)
check("events reads only the named records, in file order (N69)",
      [e.name for e in tl.events(EV, "land_ok", "land_fail")] == ["land_ok", "land_fail"] and tl.events(EV) == []
      and tl.events(TMP / "missing.jsonl", "land_ok") == [], [e.name for e in tl.events(EV, "land_ok", "land_fail")])

import hashlib as _hl
import socket as _sk
check("host_id is the machine hash (sha256 of the lower-cased host name, 16 hex), never the name",
      tl.host_id() == _hl.sha256(_sk.gethostname().strip().lower().encode()).hexdigest()[:16]
      and _sk.gethostname().strip().lower() not in tl.host_id(), tl.host_id())
_search = tl.emit_search(tl.SearchLane(trace=str(TMP / "hosthash"), row="A1", run="r1"), "find", "q", 1)
check("a search event records the machine hash, not the host name", _search.host == tl.host_id()
      and _sk.gethostname().lower() not in str(_search.host), _search.host)
# ---- TG6: the search, tag and vocab_gap kinds, per-process files and a cloud session's ref ----
check("a search, tag or vocab_gap kind names a payload type", {k: c.__name__ for k, c in tl.PAYLOADS.items()} == {
    K.SEARCH: "Search", K.TAG: "TagCall", K.VOCAB_GAP: "VocabGap"}, dict(tl.PAYLOADS))
CALL = tl.TagCall(items=25, model="haiku", input=900, output=400, cache_write=0, cache_read=5000, ms=8000, prefix=5000)
for p in (tl.Search("rotate a body", 3), tl.VocabGap("spin", "spin the body"), CALL):
    ev = tl.payload_event(p, 5.0, row="S1", run="r1")
    back = tl.parse(json.dumps(ev.record()))
    check(f"a {ev.kind} event is built from its payload and read back with it", ev.kind in tl.PAYLOADS
          and back.kind is ev.kind and tl.payload(back) == p and back.row == "S1", ev.record())
for kind, kw, why in ((K.SEARCH, {}, "no query"), (K.SEARCH, {"query": "", "hits": 1}, "an empty query"),
                      (K.SEARCH, {"query": "q"}, "no hit count"), (K.SEARCH, {"query": "q", "hits": -1}, "a negative hit count"),
                      (K.VOCAB_GAP, {"word": "spin"}, "no query"),
                      (K.TAG, {**dataclasses.asdict(CALL), "ms": "8000"}, "a text ms"),
                      (K.TAG, {**dataclasses.asdict(CALL), "cache_read": True}, "a bool count"),
                      (K.TAG, {**dataclasses.asdict(CALL), "items": -1}, "a negative count")):
    check(f"a {kind} event with {why} is refused at construction",
          "payload" in refused(lambda: tl.typed(kind, kind.value, **kw)), kw)
old_search = tl.parse(json.dumps({"t": "2026-12-17T10:00:00Z", "event": "search", "kind": "search"}))
check("an old search line without its query is read untyped, never refused", old_search.kind is None
      and old_search.extra["kind"] == "search" and tl.payload(old_search) is None, old_search)
for line, kind, why in (({"query": "q"}, K.SEARCH, "a search event's payload Search lacks or mistypes hits"),
                        ({"kind": "held", "rule": "N1a"}, K.HELD, "a held event names its rule and the inputs it read"),
                        ({"kind": "verified", "sha": "abc"}, K.VERIFIED, "a verified event is keyed by its sha and patch_id")):
    ev = tl.parse(json.dumps({"t": "2026-12-17T10:00:00Z", "event": "search", "kind": "search"} | line))
    check(f"untyped names the kind an old line claims and why its schema refuses it ({why})",
          ev.kind is None and tl.untyped(ev) == tl.Untyped(kind, why), (ev, tl.untyped(ev)))
check("a typed event or a name with no kind is no untyped record", tl.untyped(back) is None
      and tl.untyped(tl.parse(json.dumps({"t": "2026-12-17T10:00:00Z", "event": "spin"}))) is None)
check("a call's reads under its prefix are its miss", CALL.under_prefix is False
      and dataclasses.replace(CALL, cache_read=4999).under_prefix is True)

PROC = TMP / "proc"
check("a process's trace file is <session>-<pid>.jsonl in the trace dir",
      tl.process_file(PROC, "1f2e-aa", 42) == PROC / "1f2e-aa-42.jsonl" and tl.process_file(PROC, "s").name
      == f"s-{__import__('os').getpid()}.jsonl")
for bad in ("", "a/b", "a\\b", "..", "a.jsonl\n"):
    check(f"a session {bad!r} is refused as a file name", "session" in refused(lambda: tl.process_file(PROC, bad)))
tl.emit(tl.process_file(PROC, "1f2e-aa", 7), tl.payload_event(tl.Search("a", 1), 10.0))
tl.emit(tl.process_file(PROC, "1f2e-aa", 9), tl.payload_event(tl.Search("b", 1), 11.0))
tl.emit(tl.process_file(PROC, "1f2e-aa", 7), tl.payload_event(tl.Search("c", 1), 12.0))
tl.emit(tl.process_file(PROC, "bb", 3), tl.payload_event(tl.Search("d", 1), 11.5))
write_lines(PROC / "log.jsonl", [{"t": "2026-12-17T10:00:00Z", "event": "claim", "row": "X"}])
folded = tl.read(PROC)
check("read of a trace dir folds every process's file in time order, no other file",
      [tl.payload(e).query for e in folded.events] == ["a", "b", "d", "c"], folded.events)
check("a folded read keeps `since`", [tl.payload(e).query for e in tl.read(PROC, since=11.2).events] == ["d", "c"])
for kw in ({"cursor": tl.Cursor()}, {"tail_bytes": 10}):
    check(f"a folded read refuses {next(iter(kw))}: one cursor is one file's",
          "trace dir" in refused(lambda: tl.read(PROC, **kw)))

cloud = TMP / "cloudrepo"
sp.run(["git", "init", "-q", "-b", "main", str(cloud)], check=True)
(cloud / "trace").mkdir()
write_lines(cloud / "trace" / "c9-1-5.jsonl", [tl.payload_event(tl.Search("x", 2), 20.0, host="runner-17").record()])
write_lines(cloud / "trace" / "c9-1-6.jsonl", [tl.payload_event(tl.VocabGap("spin", "spin it"), 19.0).record()])
write_lines(cloud / "trace" / "other-6.jsonl", [tl.payload_event(tl.Search("not this session", 0), 1.0).record()])
sp.run(["git", "-C", str(cloud), "add", "."], check=True)
sp.run(["git", "-C", str(cloud), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "trace"], check=True)
sp.run(["git", "-C", str(cloud), "update-ref", tl.trace_ref("c9-1"), "HEAD"], check=True)
check("a cloud session's trace ref is refs/trace/<session>", tl.trace_ref("c9-1") == "refs/trace/c9-1")
got = tl.read_ref(cloud, "c9-1")
check("a fetched refs/trace/<session> folds its process files in time order, every event's host cloud",
      [e.kind for e in got] == [K.VOCAB_GAP, K.SEARCH] and {e.host for e in got} == {tl.CLOUD_HOST} == {"cloud"}
      and tl.payload(got[1]) == tl.Search("x", 2), got)
check("a ref that was not fetched is refused, never an empty fold",
      "no trace ref" in refused(lambda: tl.read_ref(cloud, "gone")))
# ---- the search door's lane (ALL-AT-ONCE `searched`): the env the driver's brief sets, one SEARCH event per search ----
LANE_DIR = TMP / "lanes"
LANE = {"OVERHAUL_TRACE": str(LANE_DIR), "OVERHAUL_ROW": "fix:t::a b", "OVERHAUL_RUN": "r1"}
check("the lane's env names are the skill's one table", dict(tl.SEARCH_ENV) == {
    "trace": "OVERHAUL_TRACE", "row": "OVERHAUL_ROW", "run": "OVERHAUL_RUN"}, dict(tl.SEARCH_ENV))
check("no lane env: no lane, so a search outside a run writes nothing", tl.search_lane({}) is None)
for drop in LANE:
    check(f"a lane env without {drop} is refused, never a search the check cannot see",
          drop in refused(lambda: tl.search_lane({k: v for k, v in LANE.items() if k != drop})))
check("a relative trace dir is refused: the driver reads one absolute dir",
      "absolute" in refused(lambda: tl.search_lane({**LANE, "OVERHAUL_TRACE": "trace"})))
lane = tl.search_lane(LANE)
check("a lane round-trips through its env", lane == tl.SearchLane(str(LANE_DIR), "fix:t::a b", "r1")
      and tl.search_lane(lane.env()) == lane, lane)
ev = tl.emit_search(lane, "find", "parse a length", 4)
got = tl.read(LANE_DIR).events
check("emit_search writes one typed SEARCH event (row the agent's key, run, step, query, hits) to this process's "
      "file in the lane's trace dir, read back by the dir's fold", len(got) == 1 and got[0].kind is K.SEARCH
      and (got[0].row, got[0].run, got[0].step) == ("fix:t::a b", "r1", "find")
      and tl.payload(got[0]) == tl.Search("parse a length", 4) == tl.payload(ev)
      and tl.process_file(LANE_DIR, tl.SEARCH_SESSION).is_file(), got)
# ---- emit_why and emit_defect: the strict emitters of a decision (T2) ----
WHY = TMP / "why" / "log.jsonl"
ev = tl.emit_why(WHY, K.REFUSE, "regression", ("S01: t::a",), "S02", "land_fail", "red", 1.25, step="affected",
                 slowest="t::a", slowest_s=3.0)
rec = json.loads(WHY.read_text(encoding="utf-8").splitlines()[-1])
check("emit_why writes drive's line (fn, event, detail, seconds) with its kind, rule, inputs and typed fields",
      rec["event"] == "land_fail" and rec["fn"] == "S02" and rec["detail"] == "red" and rec["seconds"] == 1.2
      and rec["kind"] == "refuse" and rec["rule"] == "regression" and rec["inputs"] == ["S01: t::a"]
      and rec["row"] == "S02" and rec["step"] == "affected" and rec["slowest"] == "t::a", rec)
back = tl.read(WHY).events[-1]
check("read gives it back typed: a refuse event of its row and step", back.kind is K.REFUSE and back.row == "S02"
      and back.step == "affected" and back.inputs == ("S01: t::a",) and back.name == "land_fail", back)
for args, why in ((dict(kind=K.LAND, rule="r", inputs=("i",)), "a kind that is no decision"),
                  (dict(kind=K.HELD, rule="", inputs=("i",)), "no rule"),
                  (dict(kind=K.DEFER, rule="r", inputs=()), "no inputs")):
    before = WHY.read_text(encoding="utf-8")
    try:
        tl.emit_why(WHY, **args)
        refused = False
    except tl.TraceRefused:
        refused = True
    check(f"emit_why refuses {why} and writes nothing", refused and WHY.read_text(encoding="utf-8") == before, args)
try:
    raise KeyError("boom")
except KeyError as crash:
    d = tl.emit_defect(WHY, crash, "drive")
check("emit_defect names the exception's type as its rule and where it ran and the frame it was raised in",
      d.kind is K.DEFECT and d.rule == "KeyError" and d.inputs[0] == "drive"
      and d.inputs[1].startswith("test_tracelog.py:") and "boom" in d.extra["detail"], d)
check("a defect event read back without its why stays untyped, as an old held line does",
      tl.legacy("defect", {"kind": "defect"}).kind is None)

done()
