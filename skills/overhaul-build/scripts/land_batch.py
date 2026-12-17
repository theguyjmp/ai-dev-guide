"""Batch land (parallel-build-hosts PB7): several reviewed rows land through one candidate and one gate.

    py -3 land.py --repo R --batch F2,F3 [--main main] [--wait 30] [--timeout 1800]

Why new: land.py holds the single-row path; the batch's typed placements and section 3's blame order are one
capability that only `--batch` calls, built on land.py's own pieces (judge_gate, run_proofs, run_ids, landed_rows,
write_proven, advance, apply_outcome), never a copy of them.

  1. stack.candidate composes main plus each member's fn/<row>, in the order given (plan order); a member that
     conflicts is ejected and goes back to its builder. Each member is judged (land.judge_gate) and must be red on
     main first (land.GREEN_BEFORE), as a single land is.
  2. One gate on the candidate: the whole-tree commands (a failure is the BUILD red), then by id every member's
     proof ids, the riders' (held rows ready to prove) and the selector set.
  3. `blame` places each member by section 3: LAND, BACK (to its builder, charged), REGATE (gates once more without
     the members that left) or SPLIT (an interaction: its halves land as separate candidates).
  4. A candidate whose members all LAND commits its outcome, each row's state being land.RowLanding.state, and moves
     main by compare-and-swap under .overhaul/lock. Every member's outcome goes to state.json and log.jsonl.

Seams the stacker swaps, each named where it sits: `riders` (stack.ready_held, A PB18), `selected` (the one
selector, A M5a through M5e), the cell write in `commit_outcome` (stack.mark, A PB18) and `move_main`
(land.advance_main, PB9b). A single-row `--fn` land keeps its own path until PB9b moves it onto this one.
"""
from __future__ import annotations

import argparse
import os
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import anchors  # beside this script: the judge and the by-id outcomes
import land  # beside this script: the single land's gate pieces, lock, state and trace writers
import stack  # beside this script: the candidate composer and the dep term
import tracelog  # beside this script: the one trace writer (log.jsonl)

BUILD = "<build>"  # the pseudo-id of a tree whose whole-tree commands fail: a red no proof id names
FAIL, PASS = anchors.IdOutcome.FAIL, anchors.IdOutcome.PASS


class Fate(StrEnum):
    LAND = "land"  # lands with the candidate; its cell is its RowLanding.state (proven or held)
    BACK = "back"  # leaves the candidate, back to its builder (charged)
    REGATE = "regate"  # leaves this candidate uncharged because another member left: gates once more without it
    SPLIT = "split"  # an interaction: lands in its half's own candidate


class Cause(StrEnum):
    """Why a member is placed where it is: blame's own reasons, never a row state. A landed row's state, held reason
    included, is land.RowLanding.state's as the writer settles it (anchors.HeldWhy is that reason's one enum)."""
    PASSED = "passed"  # every own proof id passed
    NOT_PASSED = "not_passed"  # an own id has no verdict (a StubRed reaches here as NONE, 2.2): lands, uncharged
    DEP_UNPROVEN = "dep_unproven"  # an own FAIL while a dep it calls is not proven: lands, uncharged (2.2 clause 2)
    JUDGE_CHANGED = "judge_changed"  # a judge input of its changed on the candidate (J1): lands, uncharged
    OWN_FAIL = "own_fail"  # an own FAIL with every dep proven (section 3 rule 1)
    BISECT = "bisect"  # reproduced a non-member red alone (rule 2)
    BUILD = "build"  # reproduced the candidate's broken whole-tree build alone (rule 3)
    INTERACTION = "interaction"  # in a half of a red no single member reproduces (rule 2)
    LEFT = "left"  # another member left the candidate
    CONFLICT = "conflict"  # did not merge into the candidate
    REFUSED = "refused"  # the single land's own refusals: judge, red-before, unknown or proven row


@dataclass(frozen=True)
class Member:
    """One member as the gate saw it: its proof ids, its deps not proven (stack.row_unproven) and the judge inputs
    that changed for it on the candidate (anchors.judge_call's INPUT_CHANGE)."""
    row: str
    ids: tuple[str, ...]
    unproven: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Placed:
    row: str
    fate: Fate
    cause: Cause
    names: tuple[str, ...] = ()  # the ids, deps, inputs or reason behind the placement

    @property
    def detail(self) -> str:
        return f"{self.fate.value} {self.cause.value}" + (f": {', '.join(self.names)[:300]}" if self.names else "")


@dataclass(frozen=True)
class Verdict:
    """A gate's placements, in member order; the riders it proves (every id passed: the writer's settle still holds
    one whose dep is not proven) and routes (a FAIL: that row is routed, no member blamed, rule 4); the non-member
    ids red on main too (main_flake, nobody blamed); the halves an interaction splits into."""
    placed: tuple[Placed, ...]
    proves: tuple[str, ...] = ()
    routed: tuple[str, ...] = ()
    flakes: tuple[str, ...] = ()
    halves: tuple[tuple[str, ...], ...] = ()

    def rows(self, fate: Fate) -> tuple[str, ...]:
        return tuple(p.row for p in self.placed if p.fate is fate)

    @property
    def lands(self) -> bool:
        return bool(self.placed) and all(p.fate is Fate.LAND for p in self.placed)


class Probe(Protocol):
    """The reruns blame asks for: the ids red on main_at_gate alone, and on main plus only some members."""

    def main_red(self, ids: frozenset[str]) -> frozenset[str]: ...

    def red_with(self, rows: tuple[str, ...], ids: frozenset[str]) -> frozenset[str]: ...


def own(m: Member, outcomes: Mapping[str, anchors.IdOutcome]) -> Placed | None:
    """Rule 1 and 2.2 on a member's own ids; None when none ran (the tree did not build: rule 3 places it)."""
    if not any(i in outcomes for i in m.ids):
        return None
    if m.inputs:
        return Placed(m.row, Fate.LAND, Cause.JUDGE_CHANGED, m.inputs)
    fails = tuple(i for i in m.ids if outcomes.get(i) is FAIL)
    if fails and not m.unproven:
        return Placed(m.row, Fate.BACK, Cause.OWN_FAIL, fails)
    if fails:
        return Placed(m.row, Fate.LAND, Cause.DEP_UNPROVEN, m.unproven)
    none = tuple(i for i in m.ids if outcomes.get(i) is not PASS)
    return Placed(m.row, Fate.LAND, Cause.NOT_PASSED, none) if none else Placed(m.row, Fate.LAND, Cause.PASSED)


Halves = tuple[tuple[str, ...], ...]


def bisect(group: tuple[str, ...], reds: frozenset[str], probe: Probe) -> tuple[tuple[str, ...], Halves]:
    """(blamed, halves): the members of `group` that reproduce `reds` alone, by halving; when no half of a group
    reproduces, nobody is blamed and that group's two halves are returned (an interaction). A group of one is
    blamed outright: main is green there (the main rerun came first), so the member alone carries the red."""
    if len(group) == 1:
        return group, ()
    half = (group[:len(group) // 2], group[len(group) // 2:])
    blamed: list[str] = []
    split: Halves = ()
    for h in half:
        if red := probe.red_with(h, reds):
            got, sub = bisect(h, red, probe)
            blamed += got
            split = split or sub
    if blamed:
        return tuple(blamed), ()
    return (), split or half


def blame(members: Sequence[Member], riders: Mapping[str, Sequence[str]], outcomes: Mapping[str, anchors.IdOutcome],
          probe: Probe) -> Verdict:
    """Section 3's blame order over one gate's by-id outcomes (BUILD for a broken build): rule 1 and 2.2 on each
    member's own ids; a non-member red reruns on main alone (red there: main_flake), else bisects by member (rule 2;
    a broken build, rule 3, bisects with no main rerun); a rider's FAIL routes the rider only (rule 4). When any member
    leaves (BACK), the rest that would land REGATE: their gate saw a tree that will not land."""
    placed = {m.row: own(m, outcomes) for m in members}
    mine = {i for m in members for i in m.ids} | {i for ids in riders.values() for i in ids}
    reds = frozenset(i for i, o in outcomes.items() if o is FAIL and i not in mine)
    tests = reds - {BUILD}
    flakes = probe.main_red(tests) if tests else frozenset()
    still = reds - flakes
    staying = tuple(m.row for m in members if (p := placed[m.row]) is None or p.fate is Fate.LAND)
    blamed, halves = bisect(staying, still, probe) if still and staying else ((), ())
    cause = Cause.BUILD if BUILD in still else Cause.BISECT
    split = {r for h in halves for r in h}
    out = []
    for m in members:
        p = placed[m.row]
        if m.row in blamed:
            p = Placed(m.row, Fate.BACK, cause, tuple(sorted(still)))
        elif m.row in split:
            p = Placed(m.row, Fate.SPLIT, Cause.INTERACTION, tuple(sorted(still)))
        elif p is None:
            p = Placed(m.row, Fate.LAND, Cause.NOT_PASSED, m.ids)
        out.append(p)
    if any(p.fate is Fate.BACK for p in out):
        out = [Placed(p.row, Fate.REGATE, Cause.LEFT) if p.fate is Fate.LAND else p for p in out]
    proves = tuple(r for r, ids in riders.items() if ids and all(outcomes.get(i) is PASS for i in ids))
    routed = tuple(r for r, ids in riders.items() if any(outcomes.get(i) is FAIL for i in ids))
    return Verdict(tuple(out), proves, routed, tuple(sorted(flakes)), halves)


def land_rows(rows: Sequence[str], gate: Callable[[tuple[str, ...]], Verdict]) -> dict[str, Placed]:
    """The batch's loop over `gate` (one candidate, gated, committed when every member lands): the rows placed BACK
    or LAND are final; the REGATE rows gate once more together, and a REGATE after that one re-gate stays queued
    (uncharged, its placement kept); each SPLIT half gates as its own candidate, halves in plan order."""
    final: dict[str, Placed] = {}
    queue: list[tuple[tuple[str, ...], bool]] = [(tuple(rows), True)]
    while queue:
        group, again = queue.pop(0)
        v = gate(group)
        for p in v.placed:
            if p.fate is Fate.SPLIT or (p.fate is Fate.REGATE and again):
                continue
            final[p.row] = p
        if again and (re := v.rows(Fate.REGATE)):
            queue.append((re, False))
        queue.extend((h, again) for h in v.halves)
    return final


# ---- the gate on a repo: land.py's pieces over one candidate --------------------------------------------------------

@dataclass(frozen=True)
class Gate:
    """One repo's batch gate context, read at main_at_gate."""
    repo: str
    main: str
    main_sha: str
    commands: Mapping
    fpath: str
    apath: str
    rows: Mapping[str, dict]
    wt: str
    out_path: str
    timeout: float

    def checkout(self, sha: str) -> None:
        land.git(self.wt, "checkout", "-q", "--detach", "-f", sha)

    def built(self) -> bool:
        """The whole-tree commands on the checked-out tree (land.gate_cmds, as the single gate runs them)."""
        for _name, cmd in land.gate_cmds(self.commands):
            cmd = land.fill(cmd)
            code, _tail = land.run(cmd, self.wt, self.out_path, self.timeout)
            if not land.passes(cmd, code):
                return False
        return True

    def outcomes(self, ids) -> dict[str, anchors.IdOutcome]:
        res = land.run_ids(land.acceptance_template(self.commands), sorted(ids), self.wt, self.out_path,
                           self.timeout) if ids else {}
        return {i: r.outcome for i, r in res.items()}

    def reds(self, ids) -> frozenset[str]:
        return frozenset(i for i, o in self.outcomes(ids).items() if o is FAIL)


@dataclass(frozen=True)
class TreeProbe:
    """blame's reruns on the gate's worktree: main alone, or main plus some members composed by stack.candidate."""
    gate: Gate
    shas: Mapping[str, str]

    def main_red(self, ids: frozenset[str]) -> frozenset[str]:
        self.gate.checkout(self.gate.main_sha)
        return self.gate.reds(ids)

    def red_with(self, rows: tuple[str, ...], ids: frozenset[str]) -> frozenset[str]:
        got = stack.candidate(Path(self.gate.repo), self.gate.main_sha, [(r, self.shas[r]) for r in rows])
        self.gate.checkout(got.sha)
        if BUILD in ids and not self.gate.built():
            return frozenset({BUILD})
        return self.gate.reds(ids - {BUILD})


def read_gate(repo: str, main: str, timeout: float) -> Gate:
    """The gate context at main as it is now; LandFail when overhaul.toml or FUNCTIONS is missing or unreadable."""
    main_sha = land.git(repo, "rev-parse", "--verify", f"refs/heads/{main}^{{commit}}").stdout.strip()
    src = land.git(repo, "show", f"{main_sha}:overhaul.toml", check=False)
    try:
        conf = tomllib.loads(src.stdout) if src.returncode == 0 else None
    except tomllib.TOMLDecodeError as e:
        raise land.LandFail(f"overhaul.toml unreadable: {e}") from e
    if conf is None:
        raise land.LandFail(f"overhaul.toml not on {main}")
    commands = land.load_commands(conf)
    if not commands.get("acceptance"):
        raise land.LandFail("overhaul.toml has no [commands] acceptance")
    fpath = conf.get("paths", {}).get("functions", "spec/FUNCTIONS.md")
    ftext = land.git(repo, "show", f"{main_sha}:{fpath}", check=False)
    if ftext.returncode != 0:
        raise land.LandFail(f"{fpath} not on {main}")
    ovh = os.path.join(repo, ".overhaul")
    return Gate(repo, main, main_sha, commands, fpath, land.arch_path(conf), land.parse_functions(ftext.stdout),
                os.path.join(ovh, "wt", "batch"), os.path.join(ovh, "land-batch.out"), timeout)


def refusal(g: Gate, row: str) -> str:
    """The single land's refusals of a row before any gate ("" when none)."""
    r = g.rows.get(row)
    if r is None:
        return f"unknown function {row} in {g.fpath}"
    if r["status"] == land.PROVEN:
        return f"function {row} already proven"
    return "" if r["acceptance"] else f"no acceptance for {row} in {g.fpath}"


def riders(g: Gate, group: Sequence[str]) -> dict[str, tuple[str, ...]]:
    """The held rows this gate runs beside the members. Seam: A PB18's stack.ready_held fills it once stacked; until
    then no rider rides, and held rows prove through --reprove as today."""
    return {}


def selected(g: Gate, members: Sequence[str]) -> frozenset[str]:
    """The non-member ids the gate runs: every proven row's acceptance ids. Seam: the one selector's set over
    main_at_gate..candidate (A M5a through M5e) replaces this whole-table set once stacked."""
    return frozenset(i for r, row in g.rows.items() if row["status"] == land.PROVEN and r not in members
                     for i in row["acceptance"])


def gate_once(g: Gate, group: tuple[str, ...]) -> tuple[Verdict, land.LandOutcome | None]:
    """One candidate of `group` at g.main_sha: the single land's refusals, judge and red-before per member, the
    composed candidate, the gate, blame; when every member lands, the outcome commit and main's move."""
    early: dict[str, Placed] = {}
    shas, bars, touched = {}, [], {}
    for row in group:
        sha = land.git(g.repo, "rev-parse", "--verify", f"refs/heads/fn/{row}^{{commit}}", check=False)
        why = refusal(g, row) or ("" if sha.returncode == 0 else f"no branch fn/{row}")
        if not why:
            shas[row] = sha.stdout.strip()
            touched[row] = land.git(g.repo, "diff", "--name-only", f"{g.main_sha}...{shas[row]}").stdout.splitlines()
            try:
                bars.append(land.judge_gate(g.repo, g.main_sha, shas[row], f"fn/{row}", g.fpath, g.rows, touched[row],
                                            row, g.apath))
            except land.LandFail as e:
                why = str(e)
        if why:
            early[row] = Placed(row, Fate.BACK, Cause.REFUSED, (why,))
    land.prepare_worktree(g.repo, g.wt)
    g.checkout(g.main_sha)
    live = [r for r in group if r not in early]
    before = g.outcomes({i for r in live for i in g.rows[r]["acceptance"]})
    for r in live:
        if not any(before.get(i) is FAIL for i in g.rows[r]["acceptance"]):
            early[r] = Placed(r, Fate.BACK, Cause.REFUSED, (land.GREEN_BEFORE,))
    cand = stack.candidate(Path(g.repo), g.main_sha, [(r, shas[r]) for r in group if r not in early])
    early.update({r: Placed(r, Fate.BACK, Cause.CONFLICT, (why,)) for r, why in cand.ejected.items()})
    if not cand.parts:
        return Verdict(tuple(early[r] for r in group)), None
    g.checkout(cand.sha)
    ride = riders(g, cand.parts)
    proof, results = land.run_proofs(g.repo, g.wt, g.rows, [*cand.parts, *ride], g.commands, g.out_path, g.timeout) \
        if g.built() else ({r: frozenset(g.rows[r]["acceptance"]) for r in cand.parts}, None)
    outcomes = {BUILD: FAIL} if results is None else \
        {**{i: r.outcome for i, r in results.items()}, **g.outcomes(selected(g, cand.parts) - set(results))}
    bar = frozenset().union(*bars) if bars else frozenset()
    cells = {r: row["status"] for r, row in g.rows.items()}
    members = [Member(r, tuple(sorted(proof[r])), tuple(stack.row_unproven(g.rows[r]["row"], cells)),
                      tuple(sorted(anchors.judge_call(r, proof[r], bar).inputs))) for r in cand.parts]
    v = blame(members, {r: tuple(sorted(proof.get(r, ()))) for r in ride}, outcomes, TreeProbe(g, shas))
    got = {p.row: p for p in v.placed}
    every = replace(v, placed=tuple(early.get(r) or got[r] for r in group))
    if not v.lands or results is None:  # the gated tree lands only when each member composed into it lands
        return every, None
    g.checkout(cand.sha)
    return every, commit_outcome(g, cand, [*cand.parts, *v.proves], proof, bar, results)


def commit_outcome(g: Gate, cand: stack.Candidate, rows: Sequence[str], proof, bar, results) -> land.LandOutcome:
    """The outcome commit on the candidate: each row's RowLanding.state through land.write_proven (seam: A PB18's
    stack.mark writes the cells, held reasons and settle included, once stacked), then main moves."""
    landings = land.write_proven(g.wt, g.fpath, land.landed_rows(rows, proof, bar, results))
    land.stage_index(g.wt, g.apath)
    land.git(g.wt, "commit", "-q", "--allow-empty", "-m", land.landing_subject(rows[0], landings))
    new = land.git(g.wt, "rev-parse", "HEAD").stdout.strip()
    move_main(g, new)
    return land.LandOutcome(new, landings, land.proven_cells(g.wt, g.fpath))


def move_main(g: Gate, new: str) -> None:
    """Main's compare-and-swap from main_at_gate under .overhaul/lock (land.advance). Seam: PB9b's
    land.advance_main takes this call (its moved-main retry included); until then a moved main refuses."""
    if not land.acquire_lock(g.repo, g.timeout, owner="land.py --batch"):
        raise land.LandFail(f"lock held: .overhaul/lock ({land.lock_holder(g.repo)})")
    try:
        land.advance(g.repo, g.main, new, g.main_sha)
    finally:
        land.release_lock(g.repo)


def record(repo: str, placed: Mapping[str, Placed], outcomes: Sequence[land.LandOutcome], start: float) -> None:
    """Every member's outcome into state.json (land.apply_outcome for the landed rows; last_reason for the rest) and
    one log.jsonl event each through tracelog, under .overhaul/lock (drive.py writes state.json under it)."""
    if not land.acquire_lock(repo, 60.0, owner="land.py --batch"):
        raise land.LandFail(f"lock held: .overhaul/lock ({land.lock_holder(repo)})")
    try:
        spath = land.state_path(repo)
        state = land.read_state(spath)
        for row, p in placed.items():
            entry = state["functions"].setdefault(row, {"status": land.PLANNED, "attempts": 0})
            entry.setdefault("attempts", 0)
            entry.update(branch=f"fn/{row}", updated=land.now_iso(),
                         last_reason="" if p.fate is Fate.LAND else p.detail)
        for out in outcomes:
            land.apply_outcome(state, out)
        land.write_state(spath, state)
    finally:
        land.release_lock(repo)
    log = os.path.join(repo, ".overhaul", "log.jsonl")
    for row, p in placed.items():
        tracelog.log_event(log, row, "land_ok" if p.fate is Fate.LAND else "land_fail", p.detail,
                           time.monotonic() - start, batch=sorted(placed))


def main(argv: Sequence[str]) -> int:
    ap = argparse.ArgumentParser(description="land several reviewed rows through one candidate and one gate")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--batch", required=True, help="row ids, comma separated, in plan order")
    ap.add_argument("--main", default="main")
    ap.add_argument("--wait", type=float, default=30.0, help="seconds to wait for .overhaul/lock")
    ap.add_argument("--timeout", type=float, default=land.COMMAND_TIMEOUT_S, help="seconds per command")
    a = ap.parse_args(list(argv))
    repo, start = os.path.abspath(a.repo), time.monotonic()
    rows = list(dict.fromkeys(x.strip() for x in a.batch.split(",") if x.strip()))
    if not rows:
        ap.error("--batch names no row")
    outcomes: list[land.LandOutcome] = []

    def gate(group: tuple[str, ...]) -> Verdict:
        """One candidate; a refusal of the step itself (a moved main, the lock, a stub the outcome write meets)
        charges nobody: its members REGATE, so they gate once more and then stay queued."""
        try:
            v, out = gate_once(read_gate(repo, a.main, a.timeout), group)
        except land.LandFail as e:
            return Verdict(tuple(Placed(r, Fate.REGATE, Cause.REFUSED, (str(e),)) for r in group))
        outcomes.extend([out] if out else [])
        return v
    try:
        placed = land_rows(rows, gate)
        record(repo, placed, outcomes, start)
    except (land.LandFail, OSError, ValueError) as e:
        print(f"batch refused, main untouched by this step: {e}")
        return 1
    for row in rows:
        print(f"{row}: {placed[row].detail}")
    return 0 if all(p.fate is Fate.LAND for p in placed.values()) else 1
