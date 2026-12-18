"""`harness.py status` counts the landing cycle's events (ruling N53): landed is the pushes trunk.py's `verified`
events moved over (in the train's events.jsonl, T1r), rejects the builders' give-backs (`release`); the deleted train's `land` and
`reject` events count nothing. Temp state only.

  py -3 tests/test_status.py
"""
from __future__ import annotations

import contextlib, io, json, os, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    os.environ.update(HARNESS_HOME=str(root / "home"), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(root / "repo"))
    subprocess.run(["git", "init", "-q", "-b", "main", str(root / "repo")], check=True)
    sys.path.insert(0, str(HERE))
    import harness as h  # noqa: E402
    h.ST.mkdir(parents=True, exist_ok=True)
    t = time.time()
    lines = lambda es: "".join(json.dumps(e) + "\n" for e in es)
    (h.ST / "events.jsonl").write_text(lines([{"event": "verified", "ts": t - 60, "pushes": 3},
                                              {"event": "verified", "ts": t - 7200, "pushes": 2},
                                              {"event": "push", "ts": t - 30, "id": "x"},
                                              {"event": "release", "ts": t - 60, "row": "R1"},
                                              {"event": "land", "ts": t - 60, "rows": ["R9"]},
                                              {"event": "reject", "ts": t - 60, "row": "R8"}]), encoding="utf-8")
    h.main_spec = lambda: {}  # status reads main's spec for the proven count; none here
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        h.cmd_status(None)
    st = json.loads(out.getvalue())
    check("landed counts the pushes `verified` moved over, per window", (st["landed_1h"], st["landed_3h"]) == (3, 5), st)
    check("rejects count the builders' give-backs, never a train event", st["rejects_1h"] == 1, st)
    check("no verified event: nothing landed", h.landed_pushes([], 3600, t) == 0)
done()
