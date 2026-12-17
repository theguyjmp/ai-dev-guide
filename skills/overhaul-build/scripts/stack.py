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
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Protocol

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
    """Which unproven deps a row may build on: one member each, and `stubs` one term in `buildable`."""
    OFF = "off"  # every dep proven
    REVIEWED = "reviewed"  # every dep proven or reviewed (stacked starts)
    STUBS = "stubs"  # every dep proven, or each item the row calls on it on main (stub or landed code); build only

    @classmethod
    def load(cls, value: object) -> StackMode:
        """[harness] stacked_starts: true is reviewed, false or absent off; a mode's name loads as itself."""
        if value is None or isinstance(value, bool):
            return cls.REVIEWED if value else cls.OFF
        if isinstance(value, str):
            return cls(value)  # ValueError names an unknown mode
        raise ValueError(f"stacked_starts must be true, false or a mode name, not {value!r}")


class BaseKind(StrEnum):
    """What a stacked row built on for one dep: its reviewed branch, merged, or its items on main (nothing merged)."""
    REVIEWED = DepState.REVIEWED.value
    STUB = "stub"  # stubs mode: the sha is the main commit the row's worktree started from


@dataclass(frozen=True)
class StackBase:
    """One dep a stacked row built on: which dep, as what (BaseKind), and the commit merged or started from."""
    dep: str
    kind: BaseKind
    sha: str

    def __post_init__(self):
        try:
            object.__setattr__(self, "kind", BaseKind(self.kind))  # a DepState.REVIEWED reads as its kind
        except ValueError:
            raise ValueError(f"stacked_on {self.dep}: kind {self.kind!r} is no state a row builds on") from None


DEP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def parse_deps(cell: str | None, own: str = "") -> list[str]:
    """The one reader of a deps cell: its ids in order, `-` and the row's own id left out."""
    return [d for d in DEP_ID.findall(cell or "") if d != own]


def well_formed(cell: str) -> bool:
    """Is a deps cell `-` or comma-separated ids (the plan's one spelling)."""
    cell = cell.strip().strip("`").strip()
    return cell == "-" or bool(cell) and all(DEP_ID.fullmatch(p.strip().strip("`").strip()) for p in cell.split(","))


def known_deps(deps: Iterable[str], ids: Container[str]) -> list[str]:
    """The deps that are rows of the plan (`ids`), in order."""
    return [d for d in deps if d in ids]


class DepFault(NamedTuple):
    """One plan fault in a row's deps: `kind` is `unknown`, `later_phase` or `deferred`."""
    dep: str
    kind: str


def dep_faults(deps: Iterable[str], phase_of: Mapping[str, int | None], ph: int | None,
               deferred: Callable[[str], bool], own_deferred: bool) -> list[DepFault]:
    """The plan faults of a row's deps, one per dep at most: unknown to the plan, in a later phase than the row, or
    (the row itself not deferred) deferred. Pure: the plan check's walk, with the dep list kept here."""
    out = []
    for d in deps:
        if d not in phase_of:
            out.append(DepFault(d, "unknown"))
        elif ph is not None and phase_of[d] is not None and phase_of[d] > ph:
            out.append(DepFault(d, "later_phase"))
        elif not own_deferred and deferred(d):
            out.append(DepFault(d, "deferred"))
    return out


def chain_depth(deps: Mapping[str, Iterable[str]]) -> int:
    """Levels of the longest dep chain over every edge among the rows (a chain of 11 rows is 11 levels); a cycle
    counts once."""
    memo: dict[str, int] = {}

    def depth(fid, seen):
        if fid not in memo:
            memo[fid] = 1 + max((depth(d, seen | {fid}) for d in deps.get(fid, ()) if d in deps and d not in seen),
                                default=0)
        return memo[fid]
    return max((depth(fid, frozenset()) for fid in deps), default=0)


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


# The unproven dep states each mode builds on by state alone; held never (J1). `stubs` admits by `stubbed` instead.
ADMITS: Mapping[StackMode, frozenset[DepState]] = {StackMode.OFF: frozenset(),
                                                   StackMode.REVIEWED: frozenset({DepState.REVIEWED}),
                                                   StackMode.STUBS: frozenset()}
NO_STUBS: Mapping[str, bool] = MappingProxyType({})  # no dep's called items known on main


def stacked_deps(deps: Mapping[str, DepState], mode: StackMode) -> list[str]:
    """The unproven deps the mode lets a row build on (their branches are merged into its worktree), in order."""
    return [d for d in unproven_deps(deps) if deps[d] in ADMITS[mode]]


def buildable(deps: Mapping[str, DepState], mode: StackMode, stubbed: Mapping[str, bool] = NO_STUBS) -> bool:
    """May a row with these deps build now: `off` needs every dep proven, `reviewed` also admits reviewed ones, and
    `stubs` admits a dep when `stubbed[dep]` (every item the row calls on it is on main: a stub signature, planned,
    or landed code, held). Outside `stubs` a held dep never admits and `stubbed` is not read."""
    return all(deps[d] in ADMITS[mode] or (mode is StackMode.STUBS and stubbed.get(d, False))
               for d in unproven_deps(deps))


class ModeRefused(NamedTuple):
    """A [harness] combination drive refuses at config load (S23): the keys, as set, and why."""
    keys: tuple[str, ...]
    why: str

    def __str__(self) -> str:
        return f"[harness] {' with '.join(self.keys)} is refused: {self.why}"


def mode_refusal(mode: StackMode, barrier: bool) -> ModeRefused | None:
    """The barrier holds every later phase until the earlier ones are proven, so `stubs` (build every row at once)
    under it would build nothing past phase 1: refused, never silently narrowed."""
    if mode is StackMode.STUBS and barrier:
        return ModeRefused(('stacked_starts = "stubs"', "phase_barrier = true"),
                           "the barrier holds every later phase, so stubs mode cannot start them; "
                           "set phase_barrier = false or another stacked_starts mode")
    return None


class CalledItems(Protocol):
    """PB3's item index read for one row: {dep: every item the row calls on dep is on main}."""
    def on_main(self, row: str, deps: Sequence[str]) -> Mapping[str, bool]: ...


class NoItemIndex:
    """SEAM(PB3): index_api.items_by_row with plan_validate's called names on main, wired when PB3 lands. Until
    then no called item is known on main, so no dep admits by its stubs (stubs mode starts as `off`)."""

    def on_main(self, row: str, deps: Sequence[str]) -> Mapping[str, bool]:
        return NO_STUBS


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


def drive_stubbed(drv, f, mode: StackMode) -> Mapping[str, bool]:
    """drive's `stubbed` for f: its item index's answer in `stubs` mode; nothing is asked in another mode."""
    return drv.items.on_main(f.id, f.blocking) if mode is StackMode.STUBS else NO_STUBS


def deps_ok(drv, f) -> bool:
    """drive.startable's dep clause: `buildable` over f's blocking deps in the row's mode."""
    mode = row_mode(drv, f.id)
    return buildable(drive_deps(drv, f), mode, drive_stubbed(drv, f, mode))


def stub_bases(drv, f, wt: Path) -> list[StackBase]:
    """The deps f starts on as stubs in `stubs` mode (every unproven one: `deps_ok` admitted each), at the main
    commit its fresh worktree wt holds (read before any merge)."""
    on = stub_starts(drv, f)
    sha = _git(wt, "rev-parse", "HEAD").stdout.strip() if on else ""
    return [StackBase(d, BaseKind.STUB, sha) for d in on]


def stub_starts(drv, f) -> list[str]:
    """The deps a new start of f builds on as stubs: every unproven one in `stubs` mode (deps_ok admitted each)."""
    return unproven_deps(drive_deps(drv, f)) if row_mode(drv, f.id) is StackMode.STUBS else []


def to_stack(drv, f) -> list[str]:
    """The reviewed deps f would build on (merged into its worktree), in plan order; none with stacked starts off."""
    deps = stacked_deps(drive_deps(drv, f), drv.stack_mode)
    return sorted(deps, key=lambda d: drv.fns[d].order if d in drv.fns else 1 << 30)


def bases(rec: Mapping) -> list[StackBase]:
    """The one reader of a record's `stacked_on` {dep: {kind, sha}}, in merge order. State written before PB4 holds
    {dep: sha}: every dep stacked then was reviewed. An unknown kind raises ValueError."""
    return [StackBase(d, BaseKind.REVIEWED, v) if isinstance(v, str) else StackBase(d, v["kind"], v["sha"])
            for d, v in (rec.get("stacked_on") or {}).items()]


def merged(rec: Mapping) -> list[StackBase]:
    """The bases whose branch was merged into the row (stub bases merge nothing): what landing waits on and diffs."""
    return [b for b in bases(rec) if b.kind is BaseKind.REVIEWED]


def keep(rec: dict, on: list[StackBase]) -> None:
    """The one writer of a record's `stacked_on` (none when the row stacked on nothing)."""
    rec.pop("stacked_on", None)
    if on:
        rec["stacked_on"] = {b.dep: {"kind": b.kind.value, "sha": b.sha} for b in on}


def stub_owners(drv, fid: str) -> dict[str, list[str]]:
    """{dep: its files} of the deps row fid built on as stubs (its record's `stub` bases, stub_bases wrote them), in
    order: the stub items anchors.red_kind reads and a resumed brief's stub note."""
    # Tags: stub, dep, stack, files, owners, row, record, required-red
    return {b.dep: list(drv.fns[b.dep].files) if b.dep in drv.fns else []
            for b in bases(drv.st["functions"].get(fid, {})) if b.kind is BaseKind.STUB}


def brief_note(deps, stubs=()) -> str:
    """The build brief's stack note: the reviewed deps merged in, and the stub deps built on (PB16, ruling a), whose
    stub items may leave the row's acceptance red only at their markers (anchors.red_kind's StubRed)."""
    note = ""
    if deps:
        note += (f"\nBuilt on unlanded deps: {', '.join(deps)}. Their reviewed branches are merged into this worktree; "
                 f"do not edit them (their files are theirs: a bug there is BLOCKED-BY, not a fix here).")
    if stubs:
        note += (f"\nBuilt on stub deps: {', '.join(stubs)}. Your acceptance may stay red only at their markers (a "
                 f"panic inside their stub items); do not fill their stubs, and leave no marker of your own.")
    return note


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


def base(drv, fid: str) -> str:
    """A commit equal to main (as fn/<fid> last merged it) + every dep sha it stacked on; '' if not stacked or
    the merge cannot be rebuilt (then callers fall back to main...branch)."""
    on = merged(drv.st["functions"].get(fid, {}))
    if not on:
        return ""
    branch = f"fn/{fid}"
    mb = _git(drv.repo, "merge-base", drv.main, branch)
    if mb.returncode != 0:
        return ""
    cur = mb.stdout.strip()
    for b in on:
        if _git(drv.repo, "merge-base", "--is-ancestor", b.sha, cur).returncode == 0:
            continue
        tree = _git(drv.repo, "merge-tree", "--write-tree", cur, b.sha)
        if tree.returncode != 0:
            return ""
        c = _git(drv.repo, "commit-tree", tree.stdout.split()[0], "-p", cur, "-p", b.sha, "-m", f"stack base {b.dep}")
        if c.returncode != 0:
            return ""
        cur = c.stdout.strip()
    return cur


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


# The dep statuses a base stays live in: a merged branch while it waits to land or has landed; a stub base while
# the dep is anywhere short of parked (needs-plan, failed) or gone, since its stubs stay on main.
LIVE: Mapping[BaseKind, frozenset[str]] = {
    BaseKind.REVIEWED: frozenset({"landing", *LANDED}),
    BaseKind.STUB: frozenset({land.PLANNED, "building", "review", "landing", *LANDED})}


def check(drv) -> bool:
    """Reset every in-flight row whose base left LIVE: a merged dep that left `landing` other than by landing (land
    failed, a conflict pass, a rebuild, parked), a stub dep parked or gone. Repeats so a reset reaches rows stacked
    on the reset row. True if any was reset."""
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
                if st not in LIVE[b.kind]:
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
    on = merged(rec)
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
