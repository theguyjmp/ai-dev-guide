"""The open hourly batches (CYCLE.md "Hourly batches")."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple

FILE, FLAG = "batch.json", "batch-on"
HOURS, DEFAULT_TEAM = 1.0, "core"


@dataclass(frozen=True)
class Pool:
    """What one admission reads from the build lane."""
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


def config(h) -> dict:
    return h.harness_toml().get("batch", {})


def size(h, rows: dict) -> int:
    return config(h).get("size") or max(1, len(rows) // 100)


def on(h) -> list | None:
    """Teams in state/batch-on ([] = all); None when absent."""
    path = h.ST / FLAG
    if not path.exists():
        return None
    return [t.strip() for t in path.read_text(encoding="utf-8").split(",") if t.strip()]


def team_names(h, switch: list) -> tuple:
    """The teams that run."""
    cfg = config(h)
    return tuple(switch or [cfg.get("default", DEFAULT_TEAM), *cfg.get("teams", {})])


def team_of(h, module: str) -> str:
    cfg = config(h)
    return next((t for t, mods in cfg.get("teams", {}).items() if module in mods), cfg.get("default", DEFAULT_TEAM))


def current(h) -> dict:
    """{team: its open batch record}."""
    return h.load(FILE, {}).get("teams", {})


def listed(h, names) -> set:
    """Open batches' rows of `names`, less rolled ones."""
    return {r for t, rec in current(h).items() if t in names for r in rec["rows"] if r not in rec["rolled"]}


def roll(h, teams: dict, team: str, row: str, why: str) -> None:
    """Move `row` out of the team's batch (the caller saves)."""
    teams[team]["rolled"][row] = why
    h.event("batch_rolled", team=team, n=teams[team]["n"], row=row, reason=why)


def roll_out(h, teams: dict, team: str, pool: Pool) -> None:
    """Roll rows held, or neither open, in flight nor proven."""
    rec = teams[team]
    for row in rec["rows"]:
        if row in rec["rolled"] or row in pool.done or row in pool.flying:
            continue
        if row in pool.held:
            roll(h, teams, team, row, "held")
        elif row not in pool.tasks:
            roll(h, teams, team, row, "not ready")


def due(h, rec: dict, pool: Pool, now: float) -> bool:
    """`hours` old, or every row proven or rolled."""
    hours = config(h).get("hours", HOURS)
    return now - rec["opened"] >= hours * 3600 or all(r in pool.done or r in rec["rolled"] for r in rec["rows"])


def pick_rows(team: str, pool: Pool, ranked: list, limit: int, old: tuple = ()) -> list:
    """Up to `limit` rows: carried in-flight, other claimed, then open by rank."""
    carried = [r for r in old if r in pool.flying and r not in pool.done and r not in pool.held]
    mine = [r for r in ranked if pool.team_of(r) == team and r not in pool.held and r not in carried]
    return (carried + [r for r in mine if r in pool.flying] + [r for r in mine if r not in pool.flying])[:limit]


def admit(h, pool: Pool, rank: Callable, limit: int, now: float | None = None) -> None:
    """Roll out unbuildable rows; open due batches. Caller holds the state lock."""
    now, teams, ranked, changed = h.now() if now is None else now, current(h), None, False
    for team in pool.names:
        if team in teams:
            before = len(teams[team]["rolled"])
            roll_out(h, teams, team, pool)
            changed |= len(teams[team]["rolled"]) != before
            if not due(h, teams[team], pool, now):
                continue
        ranked = rank() if ranked is None else ranked
        if rows := pick_rows(team, pool, ranked, limit, tuple(teams.get(team, {}).get("rows", ()))):
            n = teams.get(team, {"n": 0})["n"] + 1
            teams[team] = {"n": n, "rows": rows, "opened": now, "rolled": {}}
            h.event("batch_opened", team=team, n=n, rows=rows)
            changed = True
    if changed:
        h.save(FILE, {"teams": teams})


def restrict(h, rows: dict, ready: list, claims: dict, queue: list, switch: list) -> list:
    """`ready` (best first) cut to the open batches' rows."""
    held = h.held_rows()
    pool = Pool(team_names(h, switch), lambda r: team_of(h, rows[r]["module"]), tuple(ready),
                frozenset({c["row"] for c in claims.values()} | {q["row"] for q in queue}),
                frozenset(r for r, v in rows.items() if v["status"] == "proven"), frozenset(held))
    admit(h, pool, lambda: ready, size(h, rows))
    allowed = listed(h, pool.names)
    return [r for r in ready if r in allowed]


def progress(h, rows: dict, now: float | None = None) -> list:
    """One Progress per open batch."""
    now = h.now() if now is None else now
    return [Progress(t, rec["n"], sum(rows[r]["status"] == "proven" for r in rec["rows"] if r in rows),
                     len(rec["rows"]), (now - rec["opened"]) / 60) for t, rec in current(h).items()]
