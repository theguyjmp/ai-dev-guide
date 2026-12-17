"""Stacked starts ([harness] stacked_starts, default false): a planned row may start while a dep's fn/<dep> branch has
passed review but not landed yet (status `landing`). Its worktree merges main and then each such dep branch, it
never lands before its deps, and it goes back to planned (no attempt counted) when a dep's branch changes.

rate_sim.py on the pilot project's dependency graph: only-proven deps hold the rate at ~7.5/h whatever the slots; stacking on
reviewed deps gives 14.5-15.8/h at 40 slots.

The record of a stacked row keeps `stacked_on` {dep: {kind, sha of fn/<dep> it merged}} (`keep` writes it,
`bases` alone reads it). Reviews, the pre-review checks and
the land footprint diff the row's branch against main + those shas (diff_range), so nobody judges a dep's code.

The one dep-state owner (parallel-build-core section 3, PB4): `DepState`, `StackMode`, `unproven_deps`, `buildable`
and the row-side `open_row` are pure (no Drive, no I/O). Every other "may this row build now" body is an adapter that
classifies its own records per dep and calls them; skill_lint.dep_walks refuses a dep-list walk outside this file.
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

import fntable  # beside this script: the one FUNCTIONS reader
import land  # PROVEN and HELD: the row states land.py writes

LANDED = (land.PROVEN, land.HELD)  # a landed row: `held` is landed (never rebuilt), not proven

RESET = "stack_reset"


class DepState(StrEnum):
    """What a row may make of one of its deps. `held` is landed but never proven (J1). A deferred dep is `planned`:
    `deferred` is a row's own cell, never a dep state (plan_validate refuses a live row with a deferred dep)."""
    PROVEN = "proven"
    HELD = "held"
    REVIEWED = "reviewed"  # its branch passed review and waits to land (drive: `landing`; fleet-train: queued)
    PLANNED = "planned"  # anything else: not built, building, in review, deferred or unknown


class StackMode(StrEnum):
    """Which unproven deps a row may build on. Plan B's `stubs` is one more member and one term in `buildable`."""
    OFF = "off"  # every dep proven
    REVIEWED = "reviewed"  # every dep proven or reviewed (stacked starts)

    @classmethod
    def load(cls, value: object) -> StackMode:
        """[harness] stacked_starts: true is reviewed, false or absent off; a mode's name loads as itself."""
        if value is None or isinstance(value, bool):
            return cls.REVIEWED if value else cls.OFF
        if isinstance(value, str):
            return cls(value)  # ValueError names an unknown mode
        raise ValueError(f"stacked_starts must be true, false or a mode name, not {value!r}")


@dataclass(frozen=True)
class StackBase:
    """One dep a stacked row merged: which dep, in what state it was built on, and the commit merged."""
    dep: str
    kind: DepState
    sha: str

    def __post_init__(self):
        if self.kind not in STACKABLE:
            raise ValueError(f"stacked_on {self.dep}: kind {self.kind!r} is no state a row builds on")


def dep_state(status: str | None, reviewed: bool) -> DepState:
    """The one map from a row's status cell to a dep state; `reviewed` is the caller's own "passed review, waits to
    land" (drive: status `landing`; fleet-train: in the queue). Proven, then held, win over reviewed."""
    if status == land.PROVEN:
        return DepState.PROVEN
    if status == land.HELD:
        return DepState.HELD
    return DepState.REVIEWED if reviewed else DepState.PLANNED


def states(deps: Iterable[str], state_of: Callable[[str], DepState]) -> dict[str, DepState]:
    """{dep: state} in dep order, each dep once: the one walk over a row's dep list an adapter needs."""
    return {d: state_of(d) for d in dict.fromkeys(deps)}


def unproven_deps(deps: Mapping[str, DepState]) -> list[str]:
    """The deps not proven, in order: the proof writers' dep term and `off`'s rule, one body for both."""
    return [d for d, s in deps.items() if s is not DepState.PROVEN]


def row_unproven(row: fntable.FnRow, cells: Mapping[str, str]) -> list[str]:
    """A FUNCTIONS row's deps (its deps cell, `,` or `;` separated, `-` for none) not proven in `cells` ({id: status
    cell}), in order: the dep term a batch gate reads per member (PB7). A PB18's `table` and `proof_states` own this
    read once stacked; this body then goes, its callers kept."""
    deps = [fntable.bare(d) for d in re.split(r"[,;]", row.cell("deps"))]
    return unproven_deps(states((d for d in deps if d not in ("", "-")), lambda d: dep_state(cells.get(d), False)))


# The unproven dep states each mode builds on; held never (J1). Plan B's `stubs` adds its member and its entry here.
ADMITS: Mapping[StackMode, frozenset[DepState]] = {StackMode.OFF: frozenset(),
                                                   StackMode.REVIEWED: frozenset({DepState.REVIEWED})}
STACKABLE = frozenset().union(*ADMITS.values())  # the kinds a StackBase may record


def stacked_deps(deps: Mapping[str, DepState], mode: StackMode) -> list[str]:
    """The unproven deps the mode lets a row build on (their branches are merged into its worktree), in order."""
    return [d for d in unproven_deps(deps) if deps[d] in ADMITS[mode]]


def buildable(deps: Mapping[str, DepState], mode: StackMode) -> bool:
    """May a row with these deps build now: `off` needs every dep proven, `reviewed` also admits reviewed ones. A held
    dep never admits."""
    return all(deps[d] in ADMITS[mode] for d in unproven_deps(deps))


def open_row(cell: str) -> bool:
    """May this row be offered to a builder at all: only a `planned` one; held, proven and deferred never are."""
    return cell == land.PLANNED


def drive_state(drv, dep: str) -> DepState:
    """Drive's adapter for one dep: its state record's status, `landing` (reviewed, waiting to land) as reviewed."""
    st = drv.st["functions"].get(dep, {}).get("status")
    return dep_state(st, st == "landing")


def drive_deps(drv, f) -> dict[str, DepState]:
    """f's blocking deps as drive's records state them."""
    return states(f.blocking, lambda d: drive_state(drv, d))


def row_mode(drv, fid: str) -> StackMode:
    """drive's mode for one row: off when a stack conflict barred it (no_stack)."""
    return StackMode.OFF if drv.st["functions"][fid].get("no_stack") else drv.stack_mode


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def stackable(drv, dep: str) -> bool:
    """A new row may build on dep's unlanded branch now: dep reviewed and stacked starts on."""
    return bool(stacked_deps({dep: drive_state(drv, dep)}, drv.stack_mode))


def deps_ok(drv, f) -> bool:
    """drive.startable's dep clause: `buildable` over f's blocking deps in the row's mode."""
    return buildable(drive_deps(drv, f), row_mode(drv, f.id))


def to_stack(drv, f) -> list[str]:
    """The reviewed deps f would build on (merged into its worktree), in plan order; none with stacked starts off."""
    deps = stacked_deps(drive_deps(drv, f), drv.stack_mode)
    return sorted(deps, key=lambda d: drv.fns[d].order if d in drv.fns else 1 << 30)


def bases(rec: Mapping) -> list[StackBase]:
    """The one reader of a record's `stacked_on` {dep: {kind, sha}}, in merge order. State written before PB4 holds
    {dep: sha}: every dep stacked then was reviewed. An unknown kind raises ValueError."""
    return [StackBase(d, DepState.REVIEWED, v) if isinstance(v, str) else StackBase(d, DepState(v["kind"]), v["sha"])
            for d, v in (rec.get("stacked_on") or {}).items()]


def keep(rec: dict, on: list[StackBase]) -> None:
    """The one writer of a record's `stacked_on` (none when the row stacked on nothing)."""
    rec.pop("stacked_on", None)
    if on:
        rec["stacked_on"] = {b.dep: {"kind": b.kind.value, "sha": b.sha} for b in on}


def brief_note(deps) -> str:
    if not deps:
        return ""
    names = ", ".join(deps)
    return (f"\nBuilt on unlanded deps: {names}. Their reviewed branches are merged into this worktree; "
            f"do not edit them (their files are theirs: a bug there is BLOCKED-BY, not a fix here).")


def merge_deps(drv, fid: str, wt: Path, deps: list[str]) -> list[StackBase] | None:
    """Merge each dep's fn/<dep> into fid's fresh worktree; what was merged, each dep in the state it had then. None
    on a conflict: the worktree goes back to main and the row waits for its deps to land (no_stack), as without
    stacked starts."""
    on: list[StackBase] = []
    for d in deps:
        sha = _git(drv.repo, "rev-parse", "--verify", f"refs/heads/fn/{d}^{{commit}}").stdout.strip()
        p = _git(wt, "merge", "-q", "--no-edit", "-m", f"{fid}: stack on fn/{d}", sha) if sha else None
        if p is None or p.returncode != 0:
            _git(wt, "merge", "--abort")
            _git(wt, "checkout", "-q", "-f", "-B", f"fn/{fid}", drv.main)
            _git(wt, "clean", "-fdq")
            lines = [] if p is None else (p.stdout + p.stderr).strip().splitlines()
            why = "no branch" if p is None else (lines[-1] if lines else "merge conflict")
            drv.st["functions"][fid]["no_stack"] = True
            drv.log(fid, "stack_conflict", f"cannot merge fn/{d}: {why}; waits for its deps to land")
            return None
        on.append(StackBase(d, drive_state(drv, d), sha))
    return on


@dataclass(frozen=True)
class Candidate:
    """A composed commit: `sha` is `start` plus each part merged in order (start its first parent, so start..sha is
    its change); `parts` the names merged, `ejected` {name: why} the ones left out by a conflict."""
    sha: str
    parts: tuple[str, ...]
    ejected: Mapping[str, str]


def compose(repo: Path, start: str, parts: Sequence[tuple[str, str]], message: Callable[[str], str]) -> Candidate:
    """The one composer of a commit from shas, by `git merge-tree` (no worktree, no index): each (name, sha) of
    `parts` merged onto the running commit, an ancestor of it skipped. A part that conflicts is ejected, named with
    git's first CONFLICT line, and the rest go on (a batch member goes back to its builder, parallel-build-hosts 2.3
    Claim; a stack base with any ejected part cannot be rebuilt)."""
    cur, merged, ejected = start, [], {}
    for name, sha in parts:
        if _git(repo, "merge-base", "--is-ancestor", sha, cur).returncode == 0:
            merged.append(name)
            continue
        tree = _git(repo, "merge-tree", "--write-tree", cur, sha)
        c = _git(repo, "commit-tree", tree.stdout.split()[0], "-p", cur, "-p", sha, "-m", message(name)) \
            if tree.returncode == 0 else None
        if c is None or c.returncode != 0:
            lines = [x for x in (tree.stdout + tree.stderr).splitlines() if x.startswith("CONFLICT")]
            ejected[name] = lines[0] if lines else f"cannot merge {sha[:12]} onto {start[:12]}"
            continue
        cur = c.stdout.strip()
        merged.append(name)
    return Candidate(cur, tuple(merged), MappingProxyType(ejected))


def candidate(repo: Path, main_sha: str, members: Sequence[tuple[str, str]]) -> Candidate:
    """The batch candidate (parallel-build-hosts PB7, 2.3 step 2): main_sha plus each member's (row, sha), in the
    given order; a member that conflicts is ejected. The tree carries code only: a member never edits FUNCTIONS
    (land.judge_gate refuses it), so no status cell is merged by git (2.4, ruling H1 (part 5))."""
    return compose(repo, main_sha, members, lambda row: f"land {row}: stack batch onto {main_sha[:12]}")


def base(drv, fid: str) -> str:
    """A commit equal to main (as fn/<fid> last merged it) + every dep sha it stacked on; '' if not stacked or
    the merge cannot be rebuilt (then callers fall back to main...branch)."""
    on = bases(drv.st["functions"].get(fid, {}))
    if not on:
        return ""
    mb = _git(drv.repo, "merge-base", drv.main, f"fn/{fid}")
    if mb.returncode != 0:
        return ""
    got = compose(drv.repo, mb.stdout.strip(), [(b.dep, b.sha) for b in on], lambda dep: f"stack base {dep}")
    return "" if got.ejected else got.sha


def diff_range(drv, branch: str) -> list[str]:
    """`git diff` arguments for what branch itself changes: main...branch, or base..branch for a stacked row."""
    fid = branch[3:] if branch.startswith("fn/") else ""
    b = base(drv, fid) if fid else ""
    return [b, branch] if b else [f"{drv.main}...{branch}"]


def reset(drv, fid: str, dep: str, why: str) -> None:
    """fid was built on dep's branch, which changed: stop its work and requeue it, no attempt counted."""
    rec = drv.st["functions"][fid]
    job = drv.jobs.pop(fid, None)
    if job is not None:
        drv.kill(job)
    drv.verify_meta.pop(fid, None)
    if fid in drv.land_queue:
        drv.land_queue.remove(fid)
    was = rec.get("status")
    rec.pop("stacked_on", None)
    drv.set(fid, status="planned", host=None)
    drv.log(fid, RESET, f"dep {dep} {why}; was {was}, back to planned, attempt not counted")
    drv.say(f"{fid} stack reset: dep {dep} {why}")


def check(drv) -> bool:
    """Reset every in-flight row whose stacked-on dep left `landing` other than by landing (land failed, a conflict
    pass, a rebuild, parked). Repeats so a reset reaches rows stacked on the reset row. True if any was reset."""
    if drv.stack_mode is StackMode.OFF:
        return False
    recs, any_reset = drv.st["functions"], False
    while True:
        hit = None
        for fid, rec in recs.items():
            on = bases(rec)
            if not on or rec.get("status") in ("planned", "needs-plan", *LANDED):
                continue
            for b in on:
                st = recs.get(b.dep, {}).get("status")
                if st not in ("landing", *LANDED):
                    hit = (fid, b.dep, f"is {st}" if st else "is gone")
                    break
            if hit:
                break
        if not hit:
            return any_reset
        reset(drv, *hit)
        any_reset = True


def landable(drv, fid: str) -> bool:
    """A queued row lands only after every dep it stacked on is proven with the sha it merged. A dep that landed a
    different branch resets the row. Once checked, stacked_on is kept only as `stacked` (the deps' names)."""
    rec = drv.st["functions"].get(fid, {})
    on = bases(rec)
    if not on:
        return True
    recs = drv.st["functions"]
    if any(recs.get(b.dep, {}).get("status") not in LANDED for b in on):  # a held dep ends the wait (judge4 P2-2)
        return False
    for b in on:
        if _git(drv.repo, "merge-base", "--is-ancestor", b.sha, drv.main).returncode != 0:
            reset(drv, fid, b.dep, f"landed a branch other than {b.sha[:12]}")
            return False
    rec.pop("stacked_on", None)
    drv.set(fid, stacked=[b.dep for b in on])
    return True


def landed(drv, dep: str) -> None:
    """dep landed: each queued row stacked on it merges the new main (no rebuild), so its branch is main + its own
    work again. A conflict is left for land.py to meet (a conflict-fix pass)."""
    for fid, rec in drv.st["functions"].items():
        if rec.get("status") != "landing" or fid in drv.jobs or dep not in {b.dep for b in bases(rec)}:
            continue
        wt = drv.ov / "wt" / fid
        if not (wt / ".git").exists():
            continue
        p = _git(wt, "merge", "-q", "--no-edit", "-m", f"{fid}: merge {drv.main} after {dep} landed", drv.main)
        if p.returncode != 0:
            _git(wt, "merge", "--abort")
            drv.log(fid, "stack_merge_conflict", f"merging {drv.main} after {dep} landed; land.py will meet it")
