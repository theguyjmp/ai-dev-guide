"""beat_alarms.scaling: the beat raises SCALING when verified pushes per running session-hour fall below the line's
share, or `verified` stands still over an hour while pushes wait (the project, 12-07: 39 sessions, 2 pushes verified in
6 h; every beat fixed the stall in front of it). trunk.py logs each `verified` move it makes.

Usage: py -3 tests/test_scaling_alarm.py"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import beat_alarms  # noqa: E402

FAILS: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))
    if not ok:
        FAILS.append(name)


now = 100_000.0
pushes = [{"event": "push", "t": now - 1800 * k} for k in range(1, 13)]
steady = pushes + [{"event": "verified", "t": now - 1800 * k, "pushes": 4} for k in range(1, 12)]
check("a line that verifies about a push per session-hour, with no long gap, raises nothing",
      beat_alarms.scaling(steady, 10, now) == [], beat_alarms.scaling(steady, 10, now))
slow = pushes + [{"event": "verified", "t": now - 5 * 3600, "pushes": 2}]
got = beat_alarms.scaling(slow, 39, now)
check("39 sessions and 2 pushes verified in 6 h raise SCALING naming the design cause, not the stall",
      len(got) == 1 and got[0].startswith("SCALING 2 of 12 pushes verified") and "design cause" in got[0]
      and "5.0 h" in got[0], got)
check("no push in the window raises nothing (a quiet project is not slow)",
      beat_alarms.scaling([{"event": "verified", "t": now - 60, "pushes": 1}], 0, now) == [])
src = (Path(beat_alarms.__file__).parent / "trunk.py").read_text(encoding="utf-8")
check("trunk.py logs each verified move it makes", '_event("verified", sha=sha, pushes=size' in src)
print(f"{len(FAILS)} failed" if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
