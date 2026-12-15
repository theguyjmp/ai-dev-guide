"""devping's pace check: expected pace and finish from the generic benchmark, the one-developer comparison, the
low-pace timer, the alert and the card tiles.

Usage: py -3 tests/test_pace.py"""
from __future__ import annotations

import dataclasses, os, sys, tempfile
from pathlib import Path

os.environ["DEVPING_HOME"] = tempfile.mkdtemp(prefix="devping-pace-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import devping  # noqa: E402
import pace  # noqa: E402

FAILS: list[str] = []
H = 3600.0
NOW = 1_800_000_000.0


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        FAILS.append(name)


def feed(agents=10, approved=(), left=800, lines=200.0, window=24) -> pace.Pace:
    return pace.Pace.parse({"left": left, "approved_times": list(approved), "agents": agents,
                            "lines_per_unit": lines, "window_h": window})


def ev(p: pace.Pace, samples: list, low_since: float = 0.0) -> tuple:
    """(verdict, state) for samples taken before NOW; state is what the card keeps between ticks."""
    state = {"samples": [s for s in samples if s[0] < NOW], "low_since": low_since}
    return pace.evaluate(p, state, NOW), state


def hourly(hours: float, agents: int = 10) -> list:
    """One sample every 5 minutes over `hours`, ending at NOW (the shape tick() builds)."""
    out: list = []
    n = int(hours * 12)
    for i in range(n + 1):
        out = pace.sample(out, NOW - (n - i) * 300, agents, 24)
    return out


# the benchmark is data with sources
check("every benchmark carries its source and date",
      all(pace.BENCH[k]["source"] and pace.BENCH[k]["dated"] for k in ("human",)) and
      pace.BENCH["agent"]["builder"]["source"] and pace.BENCH["agent"]["builder"]["dated"])
runs = sorted(r["lines_per_hour"] for r in pace.BENCH["agent"]["builder"]["runs"])
check("the agent speed is the median of the calibration runs, each rate lines over seconds",
      len(runs) == 3 and pace.AGENT_LINES_H == runs[1] and all(
          r["lines_per_hour"] == round(r["lines"] / r["seconds"] * 3600) for r in pace.BENCH["agent"]["builder"]["runs"]),
      pace.AGENT_LINES_H)
check("the benchmark says it is measured", pace.BENCH["agent"]["builder"]["source"].startswith("measured: calibration task v2"))
check("units per agent-hour follow the project's lines per unit", abs(pace.agent_rate(200) - pace.AGENT_LINES_H / 200) < 1e-9)
check("a developer does lines per day / hours per day per hour", abs(pace.human_rate(200) - 12.8 / 8 / 200) < 1e-9)

# expected pace and finish
v, _ = ev(feed(agents=10, left=800), hourly(1))
tiles = dict(v.tiles)
rate = 10 * pace.AGENT_LINES_H / 200
check("expected rate is agents x speed / lines per unit", tiles["Expected"].startswith("%.0f/h" % rate), tiles["Expected"])
check("expected finish is rows left / rate, in 12-hour CST",
      tiles["Expected"].endswith(pace.clock(NOW + 800 / rate * H, NOW)) and ("AM" in tiles["Expected"]
      or "PM" in tiles["Expected"]), tiles["Expected"])
check("no agents shows no finish, never a division error",
      dict(ev(feed(agents=0), hourly(1, 0))[0].tiles)["Expected"] == "no agents working")
check("nothing left reads done", dict(ev(feed(left=0), hourly(1))[0].tiles)["Expected"] == "done")

# one developer
hum = pace.human_rate(200)
check("the human finish stretches by working days only",
      pace.finish(NOW, 8, hum, working_days_only=True) == NOW + 8 / hum / 8 * 24 * 7 / 5 * H)
check("a finish beyond a year shows month and year", len(pace.clock(NOW + 3000 * 86400, NOW).split()) == 2)
check("the human tile shows a daily rate and a date", "/day · done" in tiles["Human"], tiles["Human"])
check("speedup is the ratio of the two finish durations, not of rates per different hours",
      dict(ev(feed(agents=10, left=800, approved=[NOW - 60 * i for i in range(48)]), hourly(1))[0].tiles)["Speedup"]
      == "actual %.0fx · expected %.0fx vs one developer" % (2 / pace.wall_rate(200), rate / pace.wall_rate(200)),
      dict(ev(feed(approved=[NOW - 60 * i for i in range(48)]), hourly(1))[0].tiles)["Speedup"])
check("the actual tile shows the approvals over the window and its finish",
      dict(ev(feed(left=800, approved=[NOW - 60 * i for i in range(48)]), hourly(1))[0].tiles)["Actual"]
      .startswith("2/h · done "), dict(ev(feed(approved=[NOW - 60 * i for i in range(48)]), hourly(1))[0].tiles)["Actual"])

# health: enough agent-hours against approvals over the same window
want = 10 * 6 * pace.agent_rate(200)
slow_times = [NOW - i for i in range(int(want * 0.4))]
v1, s1 = ev(feed(approved=slow_times), hourly(6.5))
check("under the low share the timer starts and nothing alerts yet", s1["low_since"] == NOW and not v1.alert, v1)
v2, s2 = ev(feed(approved=slow_times), hourly(6.5), NOW - 1.5 * H)
check("low for over the hour alerts and turns the card amber", v2.amber and v2.alert and s2["low_since"] == NOW - 1.5 * H, v2)
check("the alert lists the causes to check",
      all(w in v2.alert for w in ("rules", "too large", "prerequisites", "gate", "idle or blocked")), v2.alert)
ok_times = [NOW - i for i in range(int(want * 0.8))]
v3, s3 = ev(feed(approved=ok_times), hourly(6.5), NOW - 2 * H)
check("a recovered pace clears the timer", s3["low_since"] == 0.0 and not v3.alert and not v3.amber, v3)
v4, s4 = ev(feed(approved=[]), hourly(2))
check("too little history reads unknown, never low", "unknown" in dict(v4.tiles)["Pace"] and not s4["low_since"], v4)
check("a gap in the ticks adds no more than MAX_GAP_S of agent time",
      abs(pace.agent_hours([[0.0, 4], [5 * H, 4], [5 * H + 300, 4]]) - 4 * (pace.MAX_GAP_S + 300) / H) < 1e-9)

# stale readings and absurd finishes
gap = [[s[0] - 2 * H, s[1]] for s in hourly(6.5)[:-1]]
v5, s5 = ev(feed(approved=slow_times), gap, NOW - 3 * H)
check("a low reading from before a gap in the ticks starts again, never alerts at once",
      not v5.alert and s5["low_since"] == NOW, (v5, s5["low_since"]))
check("a finish past a thousand years is none, never an overflow", pace.finish(NOW, 10 ** 12, 1 / 24) is None)
gone = devping.CardState(pace={"low_since": 5.0})
devping.with_pace(devping.Stats(), gone, NOW)
check("a card without pace clears the low-pace state", gone.pace == {}, gone.pace)

# the contract
check("an explicit null pace is no pace", devping.Stats.parse({"pace": None}).pace is None)
for bad in ({"left": float("inf"), "agents": 1, "lines_per_unit": 5}, {"left": 1}, {"left": 1, "agents": 1, "lines_per_unit": 0}, {"left": -1, "agents": 1, "lines_per_unit": 5},
            {"left": 1, "agents": 1, "lines_per_unit": 5, "approved_times": "x"}):
    try:
        devping.Stats.parse({"pace": bad})
        check("a bad pace object breaks the contract: %s" % bad, False)
    except ValueError:
        check("a bad pace object breaks the contract: %s" % bad, True)

# on the card
st = devping.CardState(pace={"samples": hourly(6.5)[:-1], "low_since": NOW - 1.5 * H})
s = devping.with_pace(devping.Stats.parse({"tiles": [["Done", "1%"]], "pace": {
    "left": 800, "approved_times": slow_times, "agents": 10, "lines_per_unit": 200}}), st, NOW)
check("the pace tiles follow the adapter's tiles", [t[0] for t in s.tiles] == ["Done", "Expected", "Actual", "Pace", "Human", "Speedup"], s.tiles)
check("a low pace goes through the existing alert path and turns a green card amber",
      s.health == "amber" and [a.key for a in s.alerts] == ["pace-low"], (s.health, s.alerts))
check("the card shows no alert twice (cooldown by key)",
      devping.send_alert(st, s.alerts[0], NOW) and not devping.send_alert(st, s.alerts[0], NOW + 60))
red = devping.with_pace(devping.Stats.parse({"health": "red", "pace": {
    "left": 800, "approved_times": slow_times, "agents": 10, "lines_per_unit": 200}}),
    devping.CardState(pace={"samples": hourly(6.5)[:-1], "low_since": NOW - 2 * H}), NOW)
check("a red card stays red", red.health == "red")
shown = devping.card(devping.Project(name="P", dir=".", chat_dir="."), devping.CardState(), s, 0.0, NOW)
check("the card itself lists the causes to check while the pace is low",
      "Check: rules the agents must read first" in shown["embeds"][0]["description"], shown["embeds"][0]["description"])
plain = devping.with_pace(devping.Stats.parse({"lines": ["a"], "pace": {"left": 5, "agents": 1, "lines_per_unit": 100}}),
                          devping.CardState(), NOW)
check("without adapter tiles the pace shows as lines", plain.tiles == () and len(plain.lines) == 6, plain.lines)
check("an adapter without pace is untouched", devping.with_pace(devping.Stats(), devping.CardState(), NOW) == devping.Stats())

# owner 12-15: a card can show only some pace tiles (it has its own rate tile); the alert still works
few = pace.Pace.parse({"left": 10, "approved_times": [], "agents": 2, "lines_per_unit": 100, "show": ["Human", "Speedup"]})
names = [k for k, _ in pace.evaluate(few, {}, NOW).tiles]
check("pace.show keeps only the named tiles, in their order", names == ["Human", "Speedup"], names)
check("no show list keeps all five", [k for k, _ in pace.evaluate(dataclasses.replace(few, show=pace.TILE_NAMES), {}, NOW).tiles]
      == list(pace.TILE_NAMES))
try:
    pace.Pace.parse({"left": 1, "agents": 1, "lines_per_unit": 1, "show": ["Bogus"]})
    check("an unknown tile name is refused", False)
except ValueError as e:
    check("an unknown tile name is refused", "pace.show" in str(e), str(e))

print(f"{len(FAILS)} failed" if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
