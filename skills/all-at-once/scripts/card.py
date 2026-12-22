"""The owner's progress card of an all-at-once run, as a devping stats adapter (devping SKILL.md "Stats adapter").

Main does not move before the combine, so the card counts the run itself: every task once, in one state. Only DONE
(every gate green at its pushed tip) fills the bar; a blocked-on hand-back is waiting, never done. A run with agents
out and no hand-back for STALL_S is amber with one alert; so is one with tasks to launch, free slots and no launch for
LAUNCH_STALL_S, its cause named.

  py -3 card.py <run-state.json> [--now EPOCH]
The run-state file is the driver's (one writer): {"run": name, "step": one of STEPS, "started": epoch,
"tasks": {task: state}, "backs": [epoch of each hand-back]}; a state is a TaskState value. For the launch
stall: "capacity": agents allowed at once, "launches": [epoch of each launch], "hold": why the last launch was refused,
"touched": [tasks a contracts reopen holds].
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

STEPS = ("contracts", "code", "combine", "review", "fix")
RATE_H = 3  # the hand-back rate's window, hours
STALL_S = 2 * 3600  # agents out and no hand-back this long: amber, one alert
LAUNCH_STALL_S = 600  # a task to launch, a free slot and no launch this long: amber, one alert


class TaskState(StrEnum):
    """A task's one state on the card.

    tags: task state, enum, done, blocked on, coding, pushed, queued, not briefed, ended, card, all at once
    """
    DONE = "done"  # handed back done: every gate green at its pushed tip
    BLOCKED = "blocked"  # handed back blocked-on a row, a lift or the contracts: waiting
    CODING = "coding"  # an agent is out on it
    PUSHED = "pushed"  # work pushed, no hand-back yet
    QUEUED = "queued"  # briefed or refused for capacity, not launched
    NOT_BRIEFED = "not_briefed"
    ENDED = "ended"  # its agent ended with no work: briefable again


@dataclass(frozen=True)
class Split:
    """Every task counted once.

    tags: split, counts, partition, tasks, done, waiting, coding, sum check, card, typed
    """
    counts: Counter
    total: int

    def __post_init__(self) -> None:
        if sum(self.counts.values()) != self.total:
            raise ValueError(f"the task split does not sum to {self.total}: {dict(self.counts)}")

    def __getitem__(self, s: TaskState) -> int:
        return self.counts[s]

    @property
    def out(self) -> int:
        """Agents out: coding, or pushed with no hand-back.

        tags: agents out, coding, pushed, in flight, card, all at once, progress, run state
        """
        return self[TaskState.CODING] + self[TaskState.PUSHED]

    @property
    def not_launched(self) -> int:
        """tags: not launched, queued, not briefed, ended, waiting, card, all at once, progress"""
        return self[TaskState.QUEUED] + self[TaskState.NOT_BRIEFED] + self[TaskState.ENDED]


def split(tasks: dict) -> Split:
    """tags: split, tasks, states, parse, typed, unknown state refused, card, all at once"""
    return Split(Counter(TaskState(s) for s in tasks.values()), len(tasks))


def rate(backs: list, started: float, now: float) -> float:
    """Hand-backs per hour over the last RATE_H hours (or since the start, at least half an hour).

    tags: rate, hand-backs per hour, window, throughput, card, all at once, progress, run state
    """
    span = max(min(RATE_H * 3600, now - started) if started else RATE_H * 3600, 1800)
    return sum(1 for t in backs if t >= now - span) * 3600 / span


def stalled(s: Split, step: str, backs: list, started: float, now: float) -> float:
    """Seconds with no hand-back while agents are out in the code step, once past STALL_S; else 0.

    tags: stalled, quiet, no hand-back, agents out, code step, alert, card, all at once
    """
    if step != "code" or not s.out:
        return 0.0
    quiet = now - max(backs[-1] if backs else 0.0, started or now)
    return quiet if quiet > STALL_S else 0.0


def launch_stall(state: dict, s: Split, now: float) -> float:
    """Seconds with a launchable task, a free slot and no launch in the code step, once past LAUNCH_STALL_S; else 0.

    tags: launch stall, launchable, free slot, capacity, no launch, reopen, touched tasks, alert, card
    """
    ready = s.not_launched - len(state.get("touched", ()))
    if state["step"] != "code" or ready <= 0 or s.out >= state.get("capacity", 0):
        return 0.0
    idle = now - max([state.get("started") or now, *state.get("launches", ())])
    return idle if idle > LAUNCH_STALL_S else 0.0


def hours(sec: float) -> str:
    """tags: duration, text, hours, minutes, card, all at once, progress, run state"""
    return "%dh%02dm" % (sec // 3600, sec % 3600 // 60)


def fields(state: dict, now: float) -> dict:
    """The devping adapter object for a run state.

    tags: fields, card, devping, headline, progress, tiles, alert, health, quiet ok, all at once
    """
    s, step = split(state["tasks"]), state["step"]
    backs, started = sorted(state.get("backs", ())), state.get("started", 0.0)
    quiet, idle = stalled(s, step, backs, started, now), launch_stall(state, s, now)
    head = "%s: step %d/%d %s · %d done, %d blocked-on, %d coding, %d not launched of %d" % (
        "Slow: no hand-back for %s" % hours(quiet) if quiet else "Slow: no launch for %s" % hours(idle) if idle else "Working", STEPS.index(step) + 1, len(STEPS), step,
        s[TaskState.DONE], s[TaskState.BLOCKED], s.out, s.not_launched, s.total)
    alerts = [{"key": "aao-stalled", "cooldown_min": 120, "text": "no task handed back for %s while %d agents code "
               "(run %s, step %s)." % (hours(quiet), s.out, state.get("run", "?"), step)}] if quiet else []
    if idle:
        alerts.append({"key": "aao-launch-stall", "cooldown_min": 60, "text": "no launch for %s with %d tasks waiting and "
                       "%d of %d agents out: %s." % (hours(idle), s.not_launched, s.out, state["capacity"],
                                                     state.get("hold") or "nobody launched them")})
    return {"health": "amber" if alerts else "green", "headline": head, "alerts": alerts, "quiet_ok": not alerts,
            "progress": [s[TaskState.DONE], s.total] if s.total else None,
            "tiles": [["Done", "%d of %d · %d blocked-on · not on main" % (s[TaskState.DONE], s.total,
                                                                          s[TaskState.BLOCKED])],
                      ["Rate", "%.1f hand-backs/h · %d last hour" % (rate(backs, started, now),
                                                                     sum(1 for t in backs if t >= now - 3600))],
                      ["Agents", "%d out · %d not launched" % (s.out, s.not_launched)]]}


def main(argv: list[str] | None = None) -> int:
    """The command line: read the run-state file, print the devping adapter object (a red card when unreadable).

    tags: main, cli, command line, run state, devping, adapter, card, json, all at once
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("state")
    ap.add_argument("--now", type=float)
    a = ap.parse_args(argv)
    try:
        out = fields(json.loads(Path(a.state).read_text(encoding="utf-8")), a.now or time.time())
    except (OSError, ValueError, KeyError) as e:
        out = {"health": "red", "headline": "Stopped: the run state could not be read (%s)" % e, "progress": None,
               "alerts": [], "quiet_ok": False}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
