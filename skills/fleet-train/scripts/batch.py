"""Hourly batches (CYCLE.md): rules over {team: {n, rows, opened, rolled}}; `admit` updates the record.
A batch holds at most `size` rows IN PROGRESS (not rolled, not done); carried in-flight rows are never cut, so more
than `size` carried over make it hold more until they settle. `rank` is a plain list: no laziness."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple

FILE, FLAG = "batch.json", "batch-on"


@dataclass(frozen=True)
class Config:
    """tags: batch, config, settings, team, size, hours, module, dataclass, rollout, schedule"""
    size: int = 0
    hours: float = 1.0
    default: str = "core"
    teams: tuple = ()  # ((team, (module, ...)), ...)

    @classmethod
    def read(cls, table: dict) -> Config:
        """tags: parse, read, config, toml, table, batch, team, module, settings, load, default"""
        return cls(table.get("size", 0), table.get("hours", 1.0), table.get("default", "core"),
                   tuple((t, tuple(m)) for t, m in table.get("teams", {}).items()))

    def limit(self, spec_rows: int) -> int:
        """tags: limit, size, cap, batch, rows, spec, count, maximum, compute, budget"""
        return self.size or max(1, spec_rows // 100)

    def team_of(self, module: str) -> str:
        """tags: team, module, owner, lookup, map, batch, default, assign, routing, resolve"""
        return next((t for t, mods in self.teams if module in mods), self.default)

    def names(self, switch: list) -> tuple:
        """tags: team, names, switch, batch, list, default, select, enabled, resolve, filter"""
        return tuple(switch or [self.default, *(t for t, _ in self.teams)])


@dataclass(frozen=True)
class Pool:
    """tags: pool, rows, tasks, in flight, done, held, batch, dataclass, state, snapshot"""
    names: tuple
    team_of: Callable
    tasks: tuple
    flying: frozenset
    done: frozenset
    held: frozenset


class Progress(NamedTuple):
    """tags: progress, batch, team, done, total, age, status, report, record, namedtuple"""
    team: str
    n: int
    done: int
    total: int
    age_min: float


def parse_switch(text: str | None) -> list | None:
    """state/batch-on: None when the file is absent (no batches), [] for every team, else the named teams.

    tags: parse, switch, flag, batch on, file, teams, list, enable, text, split, config
    """
    return None if text is None else [t.strip() for t in text.split(",") if t.strip()]


def listed(teams: dict, names) -> set:
    """tags: list, rows, batch, team, active, rolled, filter, set, collect, select"""
    return {r for t, rec in teams.items() if t in names for r in rec["rows"] if r not in rec["rolled"]}


def roll_out(teams: dict, team: str, pool: Pool) -> list:
    """Roll out held rows and rows neither ready, in flight nor settled; the events.

    tags: roll out, batch, held, not ready, rows, events, skip, defer, team, state, reason
    """
    rec, events = teams[team], []
    for row in rec["rows"]:
        if row in rec["rolled"] or row in pool.done or row in pool.flying:
            continue
        if why := "held" if row in pool.held else "not ready" if row not in pool.tasks else "":
            rec["rolled"][row] = why
            events.append(("batch_rolled", {"team": team, "n": rec["n"], "row": row, "reason": why}))
    return events


def due(rec: dict, pool: Pool, hours: float, now: float) -> bool:
    """tags: due, batch, timeout, hours, elapsed, done, rolled, schedule, check, expiry, time"""
    return now - rec["opened"] >= hours * 3600 or all(r in pool.done or r in rec["rolled"] for r in rec["rows"])


def pick_rows(team: str, pool: Pool, ranked: list, limit: int, old: tuple = ()) -> list:
    """Carried in-flight rows (never cut: claims stay valid), then the team's ready rows by rank, `limit` in all.

    tags: pick, select, rows, rank, limit, carried, in flight, claims, team, batch, ready, top
    """
    carried = [r for r in old if r in pool.flying and r not in pool.done and r not in pool.held]
    mine = [r for r in ranked if pool.team_of(r) == team and r not in pool.held and r not in carried]
    return carried + mine[:max(0, limit - len(carried))]


def active(rec: dict) -> list:
    """tags: active, rows, batch, rolled, filter, open, remaining, list, current, select"""
    return [r for r in rec["rows"] if r not in rec["rolled"]]


def in_progress(rec: dict, done) -> list:
    """tags: in progress, rows, batch, done, active, pending, filter, remaining, open, count"""
    return [r for r in active(rec) if r not in done]


def top_up(rec: dict, team: str, pool: Pool, ranked: list, limit: int) -> list:
    """Fill free slots with ready rows not held, done or recorded; the events.

    tags: top up, fill, slots, free, ready rows, batch, held, done, events, rank, limit, add
    """
    open_rows = [r for r in ranked if pool.team_of(r) == team and r not in pool.held and r not in pool.done
                 and r not in rec["rows"]]
    new = open_rows[:max(0, limit - len(in_progress(rec, pool.done)))]
    rec["rows"] += new
    return [("batch_topped", {"team": team, "n": rec["n"], "rows": new})] if new else []


def admit(teams: dict, pool: Pool, ranked: list, cfg: Config, limit: int, now: float) -> list:
    """Roll out unbuildable rows, open due batches. Mutates `teams`; returns the events.

    tags: admit, open, batch, roll out, due, events, team, mutate, schedule, rows, admission, rotate
    """
    events = []
    for team in pool.names:
        if team in teams:
            events += roll_out(teams, team, pool)
            if not due(teams[team], pool, cfg.hours, now):
                events += top_up(teams[team], team, pool, ranked, limit)
                continue
        if rows := pick_rows(team, pool, ranked, limit, tuple(teams.get(team, {}).get("rows", ()))):
            n = teams.get(team, {"n": 0})["n"] + 1
            teams[team] = {"n": n, "rows": rows, "opened": now, "rolled": {}}
            events.append(("batch_opened", {"team": team, "n": n, "rows": rows}))
    return events


def progress(teams: dict, settled: set, now: float) -> list:
    """tags: progress, batch, team, settled, done, total, age, minutes, report, status, summary"""
    return [Progress(t, rec["n"], sum(r in settled for r in active(rec)), len(active(rec)), (now - rec["opened"]) / 60)
            for t, rec in teams.items()]
