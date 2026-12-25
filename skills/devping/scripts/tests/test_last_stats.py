"""A stats script that fails or is late: the card keeps the last stats with the time they were measured, turns amber
after OLD_STATS_S, and nothing the late script started outlives its timeout.

Usage: py -3 tests/test_last_stats.py"""
from __future__ import annotations

import json, os, sys, tempfile, time
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="devping-last-"))
os.environ["DEVPING_HOME"] = str(HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import devping  # noqa: E402
import pace  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
import drivelock  # noqa: E402
from testcheck import check, done  # noqa: E402

NOW = 1_800_000_000.0
SAID = "measured " + pace.clock(NOW, NOW)
SCRIPT, SAYS = HOME / "stats.py", HOME / "says.json"
SCRIPT.write_text("import pathlib, sys\nsys.stdout.write(pathlib.Path(%r).read_text())\n" % str(SAYS), encoding="utf-8")
p = devping.Project(name="P", dir=str(HOME), chat_dir=str(HOME), stats_cmd='"%s" "%s"' % (sys.executable, SCRIPT))


def reading(st: devping.CardState, now: float, **says: object) -> devping.Stats:
    """One collect; the script prints `says`, or fails when there is nothing to say."""
    SAYS.write_text(json.dumps(says) if says else "no numbers today", encoding="utf-8")
    return devping.collect(p, st, now)


def title(s: devping.Stats) -> str:
    return devping.card(p, devping.CardState(), s, 0.0, NOW)["embeds"][0]["title"]


never = reading(devping.CardState(), NOW)
check("no reading yet: a failed script is a red card", never.health == "red" and "failed" in never.headline, never)

st = devping.CardState()
good = {"health": "green", "headline": "Working", "progress": [1, 2], "tiles": [["Done", "50%"]], "quiet_ok": True,
        "alerts": [{"key": "k", "text": "t", "urgent": True}]}
fresh = reading(st, NOW, **good)
check("a good reading shows no time", fresh.headline == "Working" and "measured" not in title(fresh), fresh)
st.save("P")
st = devping.CardState.load("P")
kept = reading(st, NOW + 600)
check("a failed script keeps the last stats, from the state file", (kept.health, kept.progress, kept.tiles)
      == ("green", (1, 2), (("Done", "50%"),)), kept)
check("with the time they were measured, on a card with tiles too", SAID in title(kept) and "Working" in title(kept), title(kept))
check("kept stats raise no alert again and clear none", kept.alerts == () and not kept.read, kept)
check("green for 30 minutes, then amber, and a quiet chat is no longer fine",
      [(s.health, s.quiet_ok) for s in (reading(st, NOW + 1800), reading(st, NOW + 1801))]
      == [("green", True), ("amber", False)])
check("the time stays the one of the reading", SAID in title(reading(st, NOW + 7200)))
again = reading(st, NOW + 7300, health="red", headline="Broken")
check("the next good reading replaces them", again == devping.Stats(health="red", headline="Broken"), again)
check("a red reading stays red when old", reading(st, NOW + 99999).health == "red")
check("a wrong shape is a failed reading", reading(st, NOW + 7400, health="blue").headline.endswith("Broken"))
st.last = {"at": NOW, "stats": {"health": "blue"}}
check("kept stats this version cannot read are none", reading(st, NOW).headline.startswith("Stats adapter failed"))

# the pace: a failed reading is no sample, and its tiles are the ones of that time
H = 3600.0
unit = {"left": 100, "approved_times": [NOW - H], "agents": 10, "lines_per_unit": 230, "window_h": 24}
samples = [[NOW - i * H, 10] for i in range(30, 0, -1)]
st = devping.CardState(pace={"samples": samples, "low_since": NOW - 5 * H})
low = devping.with_pace(reading(st, NOW, tiles=[["Done", "1%"]], pace=unit), st, NOW)
before = json.dumps(st.pace)
late = devping.with_pace(reading(st, NOW + 900), st, NOW + 900)
check("a kept pace shows its own tiles and alerts nobody", low.alerts and late.tiles == low.tiles and not late.alerts, late)
check("a failed reading leaves the pace samples alone", json.dumps(st.pace) == before, st.pace)
devping.with_pace(devping.Stats.failed("x"), st, NOW + 900)
check("also with no stats to keep", json.dumps(st.pace) == before, st.pace)

# a late script: its grandchild holds the output open and would run on for a minute
PID = HOME / "grandchild.pid"
SLOW = HOME / "slow.py"
SLOW.write_text("import pathlib, subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "pathlib.Path(%r).write_text(str(c.pid))\ntime.sleep(60)\n" % str(PID), encoding="utf-8")
p.stats_cmd = '"%s" "%s"' % (sys.executable, SLOW)
devping.ADAPTER_TIMEOUT_S = 5
began = time.time()
late = devping.collect(p, st, NOW + 60)
took = time.time() - began
check("a late script keeps the last stats too", SAID in title(late), late)
check("collect is back soon after the timeout", took < 30, took)
check("the late script's children are gone", PID.exists() and drivelock.proc_start(int(PID.read_text())) is None)
done()
