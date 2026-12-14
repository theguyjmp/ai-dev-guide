"""devping's pace check: the expected speed and finish, the same for one developer, and agent health.

An adapter only feeds numbers (Pace.parse); the speeds are data in pace_benchmark.json, each with its source.
Health compares approvals with the agent-hours sampled here, once per tick, over the same window.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BENCH = json.loads(Path(__file__).with_name("pace_benchmark.json").read_text(encoding="utf-8"))
AGENT_LINES_H = BENCH["agent"]["builder"]["lines_per_hour"]
HUMAN = BENCH["human"]
HEALTH = BENCH["health"]
try:
    TZ = ZoneInfo("America/Chicago")
except ZoneInfoNotFoundError:    # a Python without tzdata (Windows): fixed standard time
    TZ = timezone(timedelta(hours=-6), "CST")
MAX_GAP_S = 15 * 60          # longer silences (machine off) add no agent time
CAUSES = ("rules the agents must read first have grown, files too large to read in one pass, tasks blocked on "
          "prerequisites that have not landed, slow full-test or gate time, sessions idle or blocked")


@dataclass(frozen=True)
class Pace:
    """What an adapter feeds; lines_per_unit is the project's measured median of finished lines."""
    left: int
    approved_times: tuple[float, ...]
    agents: int
    lines_per_unit: float
    window_h: float

    @classmethod
    def parse(cls, d: object) -> Pace:
        if not isinstance(d, dict):
            raise ValueError("pace must be an object")
        times = d.get("approved_times", [])
        num = lambda k, v: v if (type(v) in (int, float) and 0 <= v < 1e12) else _bad(k, v)  # noqa: E731
        if not isinstance(times, list):
            raise ValueError("pace.approved_times must be a list of epoch seconds")
        lines = num("lines_per_unit", d.get("lines_per_unit"))
        if not lines:
            raise ValueError("pace.lines_per_unit must be above 0")
        return cls(left=int(num("left", d.get("left"))), approved_times=tuple(num("approved_times", t) for t in times),
                   agents=int(num("agents", d.get("agents"))), lines_per_unit=float(lines),
                   window_h=float(num("window_h", d.get("window_h", 24)) or 24))


def _bad(key: str, value: object):
    raise ValueError("pace.%s must be a number from 0 to 1e12, got %r" % (key, value))


@dataclass(frozen=True)
class Verdict:
    tiles: tuple[tuple[str, str], ...]
    alert: str = ""
    amber: bool = False


def clock(ts: float, now: float) -> str:
    """'7:05 PM CST' today, 'Dec 14 5:30 AM CST' another day, 'Mar 2043' past a year."""
    dt, today = datetime.fromtimestamp(ts, TZ), datetime.fromtimestamp(now, TZ)
    if dt - today > timedelta(days=365):
        return dt.strftime("%b %Y")
    hm = dt.strftime("%I:%M %p").lstrip("0") + " " + dt.strftime("%Z")
    return hm if dt.date() == today.date() else dt.strftime("%b %d ").replace(" 0", " ") + hm


def agent_rate(lines_per_unit: float) -> float:
    """Units per agent-hour."""
    return AGENT_LINES_H / lines_per_unit


def human_rate(lines_per_unit: float) -> float:
    """Units per working hour of one developer."""
    return HUMAN["lines_per_day"] / HUMAN["hours_per_day"] / lines_per_unit


def finish(now: float, left: int, rate_h: float, working_days_only: bool = False) -> float | None:
    """Epoch of the finish at rate_h; a human's calendar stretches to its working days."""
    if rate_h <= 0:
        return None
    hours = left / rate_h
    if working_days_only:
        hours = hours / HUMAN["hours_per_day"] * 24 * 7 / HUMAN["workdays_per_week"]
    return now + hours * 3600


def sample(samples: list, now: float, agents: int, window_h: float) -> list:
    """The window's [time, agents] samples plus this tick's."""
    return [s for s in samples if s[0] >= now - window_h * 3600 and s[0] < now] + [[now, agents]]


def agent_hours(samples: list) -> float:
    """Each count holds until the next sample, at most MAX_GAP_S."""
    return sum(a[1] * min(b[0] - a[0], MAX_GAP_S) for a, b in zip(samples, samples[1:])) / 3600


def _rate_text(rate_h: float, per: str = "h") -> str:
    return "%.3g/%s" % (rate_h * (HUMAN["hours_per_day"] if per == "day" else 1), per)


def _speedup(rate_h: float, human_h: float) -> str:
    return "%.0fx" % (rate_h / human_h) if human_h > 0 else "-"


def evaluate(p: Pace, state: dict, now: float) -> Verdict:
    """The tiles and an alert text; `state` keeps the agent samples and when the pace first read low."""
    samples = state["samples"] = sample(state.get("samples", []), now, p.agents, p.window_h)
    exp_unit, hum_unit = agent_rate(p.lines_per_unit), human_rate(p.lines_per_unit)
    exp_rate = p.agents * exp_unit
    done_at = finish(now, p.left, exp_rate)
    expected = ("%s · done %s" % (_rate_text(exp_rate), clock(done_at, now)) if done_at
                else "no agents working") if p.left else "done"
    hum_done = finish(now, p.left, hum_unit, working_days_only=True)
    human = "%s · done %s" % (_rate_text(hum_unit, "day"), clock(hum_done, now)) if hum_done and p.left else "-"
    cover_h = (now - samples[0][0]) / 3600 if samples else 0.0
    spent = agent_hours(samples)
    approved = sum(1 for t in p.approved_times if t >= now - cover_h * 3600)
    want = spent * exp_unit
    enough = cover_h >= HEALTH["min_cover_hours"] and spent >= HEALTH["min_agent_hours"] and want > 0
    low = enough and approved < HEALTH["low_share"] * want
    since = state["low_since"] = (state.get("low_since") or now) if low else 0.0
    actual = approved / cover_h if cover_h >= 1 else 0.0
    if not enough:
        pace = "unknown · %.1f of %g agent-hours seen" % (spent, HEALTH["min_agent_hours"])
    else:
        pace = "%d%% of expected%s" % (round(100 * approved / want),
                                       " · low for %.1f h" % ((now - since) / 3600) if low else "")
    speed = "actual %s · expected %s vs one developer" % (_speedup(actual, hum_unit) if actual else "-",
                                                         _speedup(exp_rate, hum_unit) if exp_rate else "-")
    alert = ""
    if low and now - since >= HEALTH["low_hours"] * 3600:
        alert = ("agents are at %d%% of the expected pace for %.1f h (%d approved in %.0f agent-hours, about %.0f "
                 "expected). Something is slowing them; check: %s." % (round(100 * approved / want),
                                                                        (now - since) / 3600, approved, spent,
                                                                        want, CAUSES))
    return Verdict((("Expected", expected), ("Pace", pace), ("Human", human), ("Speedup", speed)), alert, bool(alert))


if __name__ == "__main__":
    print(json.dumps(BENCH, indent=1))
    print("unit rates at 100 lines per unit: agent %.3g/h, human %.3g/h" % (agent_rate(100), human_rate(100)))
