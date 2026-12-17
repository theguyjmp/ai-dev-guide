"""Hourly batches (CYCLE.md): rules over {team: {n, rows, opened, rolled}}; `admit` updates the record.
A batch holds at most `size` rows IN PROGRESS (not rolled, not done); carried in-flight rows are never cut, so more
than `size` carried over make it hold more until they settle. `ranked` is a list, or a function returning one that
`admit` calls at most once and only when a team has a row to add (a costly ranking).
A project's lane owns its state file and clock format and passes plain dicts and float seconds in.
Settings (Config): `hours` (0: no hourly cap, a batch ends only when settled), `held_as` (the reason a held row rolls
with) and `claimed_first` (claimed rows lead a new batch whatever their rank)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple

FILE, FLAG = "batch.json", "batch-on"


@dataclass(frozen=True)
class Config:
    size: int = 0
    hours: float = 1.0  # 0: no hourly cap
    default: str = "core"
    teams: tuple = ()  # ((team, (module, ...)), ...)
    held_as: str = "held"
    claimed_first: bool = False

    @classmethod
    def read(cls, table: dict) -> Config:
        return cls(table.get("size", 0), table.get("hours", 1.0), table.get("default", "core"),
                   tuple((t, tuple(m)) for t, m in table.get("teams", {}).items()),
                   table.get("held_as", "held"), table.get("claimed_first", False))

    def limit(self, spec_rows: int) -> int:
        return self.size or max(1, spec_rows // 100)

    def team_of(self, module: str) -> str:
        return next((t for t, mods in self.teams if module in mods), self.default)

    def names(self, switch: list) -> tuple:
        return tuple(switch or [self.default, *(t for t, _ in self.teams)])


@dataclass(frozen=True)
class Pool:
    names: tuple
    team_of: Callable
    tasks: tuple
    flying: frozenset
    done: frozenset
    held: frozenset


class Progress(NamedTuple):
    team: str
    n: int
    done: int
    total: int
    age_min: float


def parse_switch(text: str | None) -> list | None:
    """state/batch-on: None when the file is absent (no batches), [] for every team, else the named teams."""
    return None if text is None else [t.strip() for t in text.split(",") if t.strip()]


def listed(teams: dict, names) -> set:
    return {r for t, rec in teams.items() if t in names for r in rec["rows"] if r not in rec["rolled"]}


def roll_out(teams: dict, team: str, pool: Pool, held_as: str = "held") -> list:
    """Roll out held rows (reason `held_as`) and rows neither ready, in flight nor settled; the events."""
    rec, events = teams[team], []
    for row in rec["rows"]:
        if row in rec["rolled"] or row in pool.done or row in pool.flying:
            continue
        if why := held_as if row in pool.held else "not ready" if row not in pool.tasks else "":
            rec["rolled"][row] = why
            events.append(("batch_rolled", {"team": team, "n": rec["n"], "row": row, "reason": why}))
    return events


def due(rec: dict, pool: Pool, hours: float, now: float) -> bool:
    """Hours old (never, at 0) or every row settled."""
    return bool(hours) and now - rec["opened"] >= hours * 3600 or all(r in pool.done or r in rec["rolled"] for r in rec["rows"])


def pick_rows(team: str, pool: Pool, ranked: list, limit: int, old: tuple = (), claimed_first: bool = False) -> list:
    """Carried in-flight rows (never cut: claims stay valid), then the team's ready rows by rank (claimed ones first
    with `claimed_first`), `limit` in all."""
    carried = [r for r in old if r in pool.flying and r not in pool.done and r not in pool.held]
    mine = [r for r in ranked if pool.team_of(r) == team and r not in pool.held and r not in carried]
    if claimed_first:
        mine = [r for r in mine if r in pool.flying] + [r for r in mine if r not in pool.flying]
    return carried + mine[:max(0, limit - len(carried))]


def active(rec: dict) -> list:
    return [r for r in rec["rows"] if r not in rec["rolled"]]


def in_progress(rec: dict, done) -> list:
    return [r for r in active(rec) if r not in done]


def free_slots(rec: dict, pool: Pool, limit: int) -> int:
    return max(0, limit - len(in_progress(rec, pool.done)))


def has_open(team: str, pool: Pool, skip=()) -> bool:
    """The team has a ready row (not held, not done, not in `skip`): the cheap check before ranking."""
    return any(pool.team_of(r) == team and r not in pool.held and r not in pool.done and r not in skip
               for r in pool.tasks)


def top_up(rec: dict, team: str, pool: Pool, ranked: list, limit: int) -> list:
    """Fill free slots with ready rows not held, done or recorded; the events."""
    open_rows = [r for r in ranked if pool.team_of(r) == team and r not in pool.held and r not in pool.done
                 and r not in rec["rows"]]
    new = open_rows[:free_slots(rec, pool, limit)]
    rec["rows"] += new
    return [("batch_topped", {"team": team, "n": rec["n"], "rows": new})] if new else []


def admit(teams: dict, pool: Pool, ranked, cfg: Config, limit: int, now: float) -> list:
    """Roll out unbuildable rows, open due batches. Mutates `teams`; returns the events. `ranked`: a list or a function
    returning one, called at most once, when a team with a free slot or no batch has a ready row."""
    events, rank = [], [ranked, callable(ranked)]

    def ranks() -> list:
        if rank[1]:
            rank[:] = [ranked(), False]
        return rank[0]

    for team in pool.names:
        if team in teams:
            events += roll_out(teams, team, pool, cfg.held_as)
            if not due(teams[team], pool, cfg.hours, now):
                if free_slots(teams[team], pool, limit) and has_open(team, pool, teams[team]["rows"]):
                    events += top_up(teams[team], team, pool, ranks(), limit)
                continue
        if rows := pick_rows(team, pool, ranks() if has_open(team, pool) or not rank[1] else [], limit,
                             tuple(teams.get(team, {}).get("rows", ())), cfg.claimed_first):
            n = teams.get(team, {"n": 0})["n"] + 1
            teams[team] = {"n": n, "rows": rows, "opened": now, "rolled": {}}
            events.append(("batch_opened", {"team": team, "n": n, "rows": rows}))
    return events


def progress(teams: dict, settled: set, now: float) -> list:
    return [Progress(t, rec["n"], sum(r in settled for r in active(rec)), len(active(rec)), (now - rec["opened"]) / 60)
            for t, rec in teams.items()]


def totals(parts: list) -> tuple:
    """(settled, rows) over all of the Progress `parts`."""
    return sum(p.done for p in parts), sum(p.total for p in parts)
