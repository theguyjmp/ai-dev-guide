"""beat_alarms.lost_work and cloud.collect_lane: a lane whose sessions mostly end with nothing landed and no reason
raises LOST-WORK, and a lane listing a task its own branches cannot name fails instead of losing it (the project, 12-08:
rows named R5614zb were built, checked and pushed, never read back, and built again for days; 80% of the sessions).

Usage: py -3 tests/test_lost_work.py"""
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


def collect(queued=0, salvaged=0, silent=0, state="builds", ago=600):
    return {"event": f"cloud_{state}", "ts": now - ago, "queued": ["r"] * queued, "salvaged": ["r"] * salvaged,
            "landed": [], "released": [], "silent": ["r"] * silent}


healthy = [collect(8, 1, 1), collect(5, 2, 0)]
check("one session in eight ending silent raises nothing", beat_alarms.lost_work(healthy, now) == [],
      beat_alarms.lost_work(healthy, now))
lost = [collect(3, 2, 4), collect(1, 0, 3), collect(0, 0, 9, ago=8 * 3600)]
got = beat_alarms.lost_work(lost, now)
check("a lane whose sessions mostly end silent raises LOST-WORK naming it, with its counts in the window",
      len(got) == 1 and got[0].startswith("LOST-WORK builds: 7 of 13 sessions") and "claim to check to push" in got[0],
      got)
check("collect events from before the silent count (no `silent` key) are not counted",
      beat_alarms.lost_work([{"event": "cloud_builds", "ts": now, "queued": [], "salvaged": []}], now) == [])
src = (Path(beat_alarms.__file__).parent / "cloud.py").read_text(encoding="utf-8")
check("cloud.collect_lane records silent releases and fails on a task its lane's branches cannot name",
      'out["silent"].append(task)' in src and "lists tasks its own branches cannot name" in src)
check("fleet_beat raises it every beat",
      "beat_alarms.lost_work(ev, now)" in (Path(beat_alarms.__file__).parent / "fleet_beat.py").read_text(
          encoding="utf-8"))
print(f"{len(FAILS)} failed" if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
