"""harness.event is a one-line caller of the engine's trace writer (RELEASE-harness-next section 3, T1): the train's
readers (read_events, so fleet_beat and status) see the records they saw before, the trace reader types them, and the
pick threads writing at once leave every line whole.

  py -3 tests/test_trace_events.py
"""
from __future__ import annotations

import ast, inspect, os, sys, tempfile, textwrap, threading
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-trace-events-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
import tracelog  # noqa: E402
from testcheck import check, done  # noqa: E402

fn = ast.parse(textwrap.dedent(inspect.getsource(h.event))).body[0]
body = fn.body[1:] if ast.get_docstring(fn) else fn.body  # its docstring (the tags line, N84) is no statement
check("harness.event is one statement, a call of tracelog.emit", len(body) == 1 and "tracelog.emit(" in ast.unparse(body[0]),
      [ast.unparse(b) for b in body])

h.ST.mkdir(parents=True, exist_ok=True)
t0 = h.now()
h.event("claim", row="B2", sha="abc123", lane="cloud-1")
h.event("land", rows=["B2", "B3"], sha="def456", secs=12.5)
h.event("desk_job", op="gate", rid=7, secs=None, send_secs=0.4)
ev = h.read_events()
check("read_events sees each record's event and its own keys as harness.event was given them",
      [(e["event"], e.get("row"), e.get("rows"), e.get("op"), e.get("rid")) for e in ev]
      == [("claim", "B2", None, None, None), ("land", None, ["B2", "B3"], None, None),
          ("desk_job", None, None, "gate", 7)], ev)
check("each record keeps ts (epoch seconds, now) and an ISO t", all(t0 - 1 <= e["ts"] <= h.now() + 1
                                                                    and e["t"][:4].isdigit() for e in ev), ev)
typed = tracelog.read(h.ST / "events.jsonl").events
check("the trace reader types them: claim and land kinds, row, sha and lane typed, the rest in extra",
      [e.kind for e in typed] == [tracelog.Kind.CLAIM, tracelog.Kind.LAND, None]
      and (typed[0].row, typed[0].sha, typed[0].lane) == ("B2", "abc123", "cloud-1")
      and typed[1].extra["rows"] == ["B2", "B3"] and typed[2].name == "desk_job", typed)

N_THREADS, N_EACH = 6, 80


def pick(i: int) -> None:
    for j in range(N_EACH):
        h.event("pick_check", row=f"R{i}", n=j, out="y" * 1500)


threads = [threading.Thread(target=pick, args=(i,)) for i in range(N_THREADS)]
for t in threads:
    t.start()
for t in threads:
    t.join()
picks = [e for e in h.read_events() if e["event"] == "pick_check"]
check("pick threads writing at once leave every line whole", len(picks) == N_THREADS * N_EACH, len(picks))
done()
