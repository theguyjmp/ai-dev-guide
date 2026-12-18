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
MAX_HOURS = 24 * 365 * 1000   # a thousand years
MAX_GAP_S = 15 * 60          # longer silences (machine off) add no agent time
CAUSES = ("rules the agents must read first have grown, files too large to read in one pass, tasks blocked on "
          "prerequisites that have not landed, slow full-test or gate time, sessions idle or blocked")


TILE_NAMES = ("Expected", "Actual", "Pace", "Human", "Speedup")


def _show(v: object) -> tuple[str, ...]:
    """The pace tiles an adapter asks to show (pace.show); all when it names none."""
    if v is None:
        return TILE_NAMES
    if not isinstance(v, list) or not all(x in TILE_NAMES for x in v):
        raise ValueError("pace.show must be a list of %s" % "/".join(TILE_NAMES))
    return tuple(v)


@dataclass(frozen=True)
class Pace:
    """What an adapter feeds; lines_per_unit is the project's measured median of finished lines.

    tags: pace, input, adapter, data model, dataclass, remaining, approved times, agents, lines per unit, window, project, progress
    """
    left: int
    approved_times: tuple[float, ...]
    agents: int
    lines_per_unit: float
    window_h: float
    show: tuple[str, ...] = TILE_NAMES  # the pace tiles the card shows; the alert works whatever is shown

    @classmethod
    def parse(cls, d: object) -> Pace:
        """tags: parse, validate, json, pace, decode, number, range, list, error, input, class method, epoch"""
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
                   window_h=float(num("window_h", d.get("window_h", 24)) or 24), show=_show(d.get("show")))


def _bad(key: str, value: object):
    raise ValueError("pace.%s must be a number from 0 to 1e12, got %r" % (key, value))


@dataclass(frozen=True)
class Verdict:
    """tags: verdict, result, tiles, alert, amber, notes, pace, dashboard, data model, dataclass, status, output"""
    tiles: tuple[tuple[str, str], ...]
    alert: str = ""
    amber: bool = False
    notes: tuple[str, ...] = ()

    def shown(self, tiles: tuple, lines: tuple) -> dict:
        """Tiles after the adapter's, or all as lines when it has none.

        tags: verdict, tiles, lines, format, display, adapter, dashboard, merge, notes, render, show, fallback
        """
        if tiles:
            return {"tiles": tiles + self.tiles, "lines": lines + self.notes}
        return {"lines": lines + tuple("**%s** %s" % t for t in self.tiles) + self.notes}


def clock(ts: float, now: float) -> str:
    """'7:05 PM CST' today, 'Dec 14 5:30 AM CST' another day, 'Mar 2043' past a year.

    tags: clock, time, format, timezone, CST, date, today, human readable, strftime, epoch, display, 12 hour
    """
    dt, today = datetime.fromtimestamp(ts, TZ), datetime.fromtimestamp(now, TZ)
    if dt - today > timedelta(days=365):
        return dt.strftime("%b %Y")
    hm = dt.strftime("%I:%M %p").lstrip("0") + " " + dt.strftime("%Z")
    return hm if dt.date() == today.date() else dt.strftime("%b %d ").replace(" 0", " ") + hm


def agent_rate(lines_per_unit: float) -> float:
    """Units per agent-hour.

    tags: rate, agent, units per hour, lines, throughput, pace, estimate, speed, compute, median, division
    """
    return AGENT_LINES_H / lines_per_unit


def human_rate(lines_per_unit: float) -> float:
    """Units per working hour of one developer.

    tags: rate, human, developer, units per hour, working hours, lines per day, pace, estimate, speed, compute
    """
    return HUMAN["lines_per_day"] / HUMAN["hours_per_day"] / lines_per_unit


def finish(now: float, left: int, rate_h: float, working_days_only: bool = False) -> float | None:
    """Epoch of the finish at rate_h; a human's calendar stretches to its working days.

    tags: finish, estimate, eta, forecast, remaining, rate, epoch, working days, calendar, hours, pace, completion
    """
    if rate_h <= 0 or left / rate_h > MAX_HOURS:
        return None
    hours = left / rate_h
    if working_days_only:
        hours = hours / HUMAN["hours_per_day"] * 24 * 7 / HUMAN["workdays_per_week"]
    return now + hours * 3600


def sample(samples: list, now: float, agents: int, window_h: float) -> list:
    """The window's [time, agents] samples plus this tick's.

    tags: sample, window, agents, time series, trim, append, history, rolling, samples, pace, tick, filter
    """
    return [s for s in samples if s[0] >= now - window_h * 3600 and s[0] < now] + [[now, agents]]


def agent_hours(samples: list) -> float:
    """Each count holds until the next sample, at most MAX_GAP_S.

    tags: agent hours, integrate, samples, gap cap, sum, time, workload, area, pace, usage, duration, compute
    """
    return sum(a[1] * min(b[0] - a[0], MAX_GAP_S) for a, b in zip(samples, samples[1:])) / 3600


def wall_rate(lines_per_unit: float) -> float:
    """Units per calendar hour of one developer.

    tags: rate, calendar, wall clock, developer, units per hour, working days, week, pace, estimate, human, convert
    """
    return human_rate(lines_per_unit) * HUMAN["hours_per_day"] / 24 * HUMAN["workdays_per_week"] / 7


def _text(rate_h: float, left: int, now: float, per_day: bool = False) -> str:
    """'3.73/h · done Dec 23 12:52 AM CST'; a developer's rate is per working day."""
    if not left:
        return "done"
    at = finish(now, left, rate_h, working_days_only=per_day)
    n = rate_h * (HUMAN["hours_per_day"] if per_day else 1)
    shown = "%s/%s" % (("%.0f" if n >= 100 else "%.3g") % n, "day" if per_day else "h")
    return "%s · done %s" % (shown, clock(at, now)) if at else "none yet"


def _times(rate_h: float, human_h: float) -> str:
    return "%.0fx" % (rate_h / human_h) if rate_h > 0 and human_h > 0 else "-"


def _standing(p: Pace, state: dict, now: float, exp_unit: float) -> tuple:
    """(pace text, low, approved, want, spent) over the sampled span."""
    last = (state.get("samples") or [[now, 0]])[-1][0]
    if now - last > HEALTH["low_hours"] * 3600:    # stale low reading
        state["low_since"] = 0.0
    samples = state["samples"] = sample(state.get("samples", []), now, p.agents, p.window_h)
    cover_h, spent = (now - samples[0][0]) / 3600, agent_hours(samples)
    approved = sum(1 for t in p.approved_times if t >= now - cover_h * 3600)
    want = spent * exp_unit
    if not (cover_h >= HEALTH["min_cover_hours"] and spent >= HEALTH["min_agent_hours"] and want > 0):
        return "unknown · %.1f of %g agent-hours seen" % (spent, HEALTH["min_agent_hours"]), False, approved, want, spent
    low = approved < HEALTH["low_share"] * want
    since = state["low_since"] = (state.get("low_since") or now) if low else 0.0
    text = "%d%% of expected%s" % (round(100 * approved / want), " · low for %.1f h" % ((now - since) / 3600) if low else "")
    return text, low, approved, want, spent


def evaluate(p: Pace, state: dict, now: float) -> Verdict:
    """Tiles, alert and causes line; `state` keeps the samples and when the pace first read low.

    tags: evaluate, pace, verdict, tiles, alert, compare, expected, actual, approved, agents, low, state, forecast, finish
    """
    exp_unit, hum_wall = agent_rate(p.lines_per_unit), wall_rate(p.lines_per_unit)
    exp_rate, actual = p.agents * exp_unit, sum(1 for t in p.approved_times if t >= now - p.window_h * 3600) / p.window_h
    pace_text, low, approved, want, spent = _standing(p, state, now, exp_unit)
    if not low:
        state["low_since"] = 0.0
    held = low and now - state["low_since"] >= HEALTH["low_hours"] * 3600
    alert = ("agents are at %d%% of the expected pace for %.1f h (%d approved in %.0f agent-hours, about %.0f expected)."
             " Something is slowing them; check: %s." % (round(100 * approved / want), (now - state["low_since"]) / 3600,
                                                          approved, spent, want, CAUSES)) if held else ""
    tiles = (("Expected", _text(exp_rate, p.left, now) if exp_rate else "no agents working"),
             ("Actual", _text(actual, p.left, now)), ("Pace", pace_text),
             ("Human", _text(human_rate(p.lines_per_unit), p.left, now, per_day=True)),
             ("Speedup", "actual %s · expected %s vs one developer" % (_times(actual, hum_wall), _times(exp_rate, hum_wall))))
    tiles = tuple(t for t in tiles if t[0] in p.show)
    return Verdict(tiles, alert, held, ("**Pace is low.** Check: " + CAUSES,) if held else ())


if __name__ == "__main__":
    print(json.dumps(BENCH, indent=1))
    print("unit rates at 100 lines per unit: agent %.3g/h, human %.3g/h" % (agent_rate(100), human_rate(100)))
