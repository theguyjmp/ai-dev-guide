"""dash.py reads the landing cycle's events (ruling N53): its headline and table come from trunk.py's `verified`
events (pushes moved over) and the builders' `release` events, never the deleted train's land, reject or
train_start events. dash.py runs from a temp home beside a stub `harness.py status`.

  py -3 tests/test_dash.py
"""
from __future__ import annotations

import json, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

lines = lambda es: "".join(json.dumps(e) + "\n" for e in es)


OB = HERE.parents[1] / "overhaul-build" / "scripts"
STUB = """import os, sys
sys.path.append(%r)
import tracelog
def read_events():  # the real harness.read_events: tracelog.read over the train's events.jsonl
    return [e.record() for e in tracelog.read(os.path.join(os.path.dirname(__file__), "state", "events.jsonl")).events]
if __name__ == "__main__":
    print(%s)
"""


def page(status: dict, tev: list, ev: list) -> str:
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        shutil.copy(HERE / "dash.py", home / "dash.py")
        (home / "harness.py").write_text(STUB % (str(OB), json.dumps(json.dumps(status))), encoding="utf-8")
        (home / "state").mkdir()
        (home / "dash").mkdir()
        (home / "state" / "events.jsonl").write_text(lines(tev + ev), encoding="utf-8")  # trunk's events too (T1r)
        r = subprocess.run([sys.executable, str(home / "dash.py")], cwd=home, capture_output=True, text=True, timeout=120)
        check("dash.py runs", r.returncode == 0, r.stderr[-400:])
        return (home / "dash" / "index.html").read_text(encoding="utf-8") if r.returncode == 0 else ""


t = time.time()
st = {"landed_1h": 0, "landed_3h": 0, "proven": 5, "total": 9, "claimed": 1, "queued": 2, "rejects_1h": 1}
dry = page(st, [{"event": "verified", "ts": t - 4 * 3600, "sha": "a" * 40, "pushes": 3, "waiting": 2}],
           [{"event": "release", "ts": t - 60, "row": "R7", "reason": "red at its own test"},
            {"event": "land", "ts": t - 60, "rows": ["R9"]}])
check("nothing verified for 4 h with work queued is the red headline", "Nothing landed in 4 h (2 queued)" in dry,
      dry[:600])
check("the table lists the verified move and the give-back, never a train land", "3 pushes" in dry and "R7" in dry
      and "R9" not in dry)
check("the gate card names the verifier, not the train", "train" not in dry.lower())
fresh = page(dict(st, landed_1h=12, landed_3h=20), [{"event": "verified", "ts": t - 60, "sha": "b" * 40, "pushes": 12}], [])
check("pushes verified at the bar are on pace", "On pace" in fresh and ">12<" in fresh)
done()
