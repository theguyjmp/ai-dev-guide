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

The one status writer (parallel-build-core section 2, PB18): `mark` writes every FUNCTIONS status cell, through
fntable.set_cell, and settles the whole table in the same text; `settle` is its rule of when a row may stay proven
(term 1: no stub marker keyed to it; term 2: every dep proven, `needs: stub` deps included, N2), the seam every
later term joins; `ready_held` is which held rows a gate runs. All three are pure. skill_lint.status_writes refuses a
status set_cell outside `mark`. `record_history` is the one writer of proven_history, the count of proven cells.
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Protocol

import anchors  # HeldWhy: the one held-reason type
import fntable  # the one FUNCTIONS reader and cell rewrite (stack imports fntable, never the reverse)
import land  # PROVEN and HELD: the row states land.py writes

LANDED = (land.PROVEN, land.HELD)  # a landed row: `held` is landed (never rebuilt), not proven

RESET = "stack_reset"


class Stage(StrEnum):
    """drive's workflow stage of a row: all a state.json `functions` record keeps of it (RS1). The row's state
    (planned, held, proven) is its FUNCTIONS cell, read through fntable; a record never says proven or held.

    tags: workflow stage, row, state, enum, build, review, landing, needs plan, planned, record, status
    """
    PLANNED = "planned"
    BUILDING = "building"
    REVIEW = "review"
    LANDING = "landing"
    NEEDS_PLAN = "needs-plan"


def record_status(rec: Mapping | None) -> str:
    """The one reader of a state.json record's `status`: its stage's value; none, or the `proven` or `held` older code
    wrote, as planned (only the cell says proven or held); any other value as written, so a count names it and no
    builder is offered it.
    tags: row state, record, status, stage, state.json, read, legacy, unknown, owner, rs1"""
    status = (rec or {}).get("status") or Stage.PLANNED
    return Stage.PLANNED.value if status in LANDED else str(status)


class RecordWhy(StrEnum):
    """Why drive refuses a state.json record at load (its trace rule).
    tags: record, refuse, reason, stage, state.json, typed, load, drive, ruling"""
    NO_STAGE = "record_no_stage"  # its status names no Stage (nor the proven or held older code wrote)


class RecordRefused(ValueError):
    """A state.json record drive refuses at load, naming the row and the value: never built as planned, never left
    blocked (ruling, fix batch 1). The owner sets a stage or deletes the record; drive then reads the row's cell.
    tags: record, refuse, stage, state.json, load, typed, reason, drive, error, ruling"""

    def __init__(self, fid: str, value: str, why: RecordWhy = RecordWhy.NO_STAGE):
        self.fid, self.value, self.why = fid, value, why
        super().__init__(f"state.json record {fid}: status {value!r} names no stage ({', '.join(Stage)}); drive "
                         f"refuses it rather than build or block the row: set one of them, or delete the record")


def load_stage(fid: str, rec: Mapping | None) -> Stage:
    """drive's read of a record at load: record_status's stage, a value no stage names RecordRefused (never planned).
    tags: stage, record, load, refuse, state.json, drive, unknown, typed, reason, rs1"""
    status = record_status(rec)
    try:
        return Stage(status)
    except ValueError:
        raise RecordRefused(fid, status) from None


def stage_of(rec: Mapping | None) -> Stage:
    """A record's stage after drive's load (load_stage refused every unknown value then), and for verdict, watchdog
    and supervise without a Drive: record_status, an unknown value as planned (row_state still names it).
    tags: stage, record, state.json, workflow, read, drive, planned, building, landing, rs1"""
    try:
        return Stage(record_status(rec))
    except ValueError:
        return Stage.PLANNED


def row_state(cell: str | None, rec: Mapping | None) -> str:
    """The one read of a row's state: its FUNCTIONS cell's proven or held when it holds one, else its record's
    status (record_status). Drive, its fakes and verdict's view read it here.
    tags: row state, cell, functions, proven, held, stage, record, read, owner, rs1"""
    return cell if cell in LANDED else record_status(rec)


class DepState(StrEnum):
    """What a row may make of one of its deps. `held` is landed but never proven (J1). A deferred dep is `planned`:
    `deferred` is a row's own cell, never a dep state (plan_validate refuses a live row with a deferred dep).

    tags: dependency, state, proven, held, reviewed, planned, enum, row, stacked build, status, deps
    """
    PROVEN = "proven"
    HELD = "held"
    REVIEWED = "reviewed"  # its branch passed review and waits to land (drive: `landing`; fleet-train: queued)
    PLANNED = "planned"  # anything else: not built, building, in review, deferred or unknown


class StackMode(StrEnum):
    """Which unproven deps a row may build on: one member each, and `stubs` one term in `buildable`.

    tags: stacked start, mode, off, reviewed, stubs, enum, dependency, build, unproven deps, config, setting
    """
    OFF = "off"  # every dep proven
    REVIEWED = "reviewed"  # every dep proven or reviewed (stacked starts)
    STUBS = "stubs"  # every dep proven, or each item the row calls on it on main (stub or landed code); build only

    @classmethod
    def load(cls, value: object) -> StackMode:
        """[harness] stacked_starts: true is reviewed, false or absent off; a mode's name loads as itself.

        tags: load, parse, config, harness, stacked starts, mode, bool, string, validate, setting, read, coerce
        """
        if value is None or isinstance(value, bool):
            return cls.REVIEWED if value else cls.OFF
        if isinstance(value, str):
            return cls(value)  # ValueError names an unknown mode
        raise ValueError(f"stacked_starts must be true, false or a mode name, not {value!r}")


class BaseKind(StrEnum):
    """What a stacked row built on for one dep: its reviewed branch, merged, or its items on main (nothing merged).

    tags: base kind, stack, stub, reviewed, merge, branch, dependency, enum, main commit, stacked row
    """
    REVIEWED = DepState.REVIEWED.value
    STUB = "stub"  # stubs mode: the sha is the main commit the row's worktree started from


@dataclass(frozen=True)
class StackBase:
    """One dep a stacked row built on: which dep, as what (BaseKind), and the commit merged or started from.

    tags: stack base, dependency, kind, sha, commit, record, stacked row, dataclass, merge, stub, validate, reviewed
    """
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
    """The one reader of a deps cell: its ids in order, `-` and the row's own id left out.

    tags: parse, deps, dependency, cell, ids, read, table, split, list, row, functions table, extract
    """
    return [d for d in DEP_ID.findall(cell or "") if d != own]


def well_formed(cell: str) -> bool:
    """Is a deps cell `-` or comma-separated ids (the plan's one spelling).

    tags: validate, check, deps, cell, format, dependency, ids, comma separated, plan, syntax, table, lint
    """
    cell = cell.strip().strip("`").strip()
    return cell == "-" or bool(cell) and all(DEP_ID.fullmatch(p.strip().strip("`").strip()) for p in cell.split(","))


def known_deps(deps: Iterable[str], ids: Container[str]) -> list[str]:
    """The deps that are rows of the plan (`ids`), in order.

    tags: filter, deps, dependency, known, plan, ids, rows, select, list, membership
    """
    return [d for d in deps if d in ids]


class DepFault(NamedTuple):
    """One plan fault in a row's deps: `kind` is `unknown`, `later_phase` or `deferred`.

    tags: fault, dependency, plan error, unknown, later phase, deferred, named tuple, validation, row
    """
    dep: str
    kind: str


def dep_faults(deps: Iterable[str], phase_of: Mapping[str, int | None], ph: int | None,
               deferred: Callable[[str], bool], own_deferred: bool) -> list[DepFault]:
    """The plan faults of a row's deps, one per dep at most: unknown to the plan, in a later phase than the row, or
    (the row itself not deferred) deferred. Pure: the plan check's walk, with the dep list kept here.

    tags: validate, check, plan, deps, dependency, fault, unknown, phase, deferred, row, pure, error, ordering
    """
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
    counts once.

    tags: depth, chain, dependency, graph, longest path, levels, cycle, memoize, recursion, rows, count, deps
    """
    memo: dict[str, int] = {}

    def depth(fid, seen):
        if fid not in memo:
            memo[fid] = 1 + max((depth(d, seen | {fid}) for d in deps.get(fid, ()) if d in deps and d not in seen),
                                default=0)
        return memo[fid]
    return max((depth(fid, frozenset()) for fid in deps), default=0)


class LayerLoop(ValueError):
    """A loop in the run rows' spec deps: the layers refuse it, naming it; the plan cuts it, never the driver.

    tags: loop, cycle, layers, refused, spec deps, plan error, all at once, error
    """


@dataclass(frozen=True)
class Preds:
    """A run row's predecessors in the all-at-once layers, from its spec deps only (never git history or a ledger):
    `rows` the laid rows it stacks on, `met` deps a merge-only pass finishes (already met: they count as layer 0),
    `last` move rows it names but never waits on (move rows run last, stacked on every owner of what they move).

    tags: predecessors, layers, spec deps, stack on, met rows, move rows last, all at once, row, typed
    """
    rows: tuple[str, ...] = ()
    met: tuple[str, ...] = ()
    last: tuple[str, ...] = ()

    @property
    def stacked(self) -> bool:
        """Does the row start on predecessors' tips (else it is a root and starts on the contracts head).

        tags: stacked, root, start, predecessors, layers, contracts head, all at once, dependency
        """
        return bool(self.rows or self.met)


def layer_preds(deps: Mapping[str, Sequence[str]], run: Iterable[str], met: Iterable[str] = (),
                last: Iterable[str] = ()) -> dict[str, Preds]:
    """Each laid row's Preds: the run's rows less the met and move rows, a dep outside the run (proven, or not a row)
    no predecessor. Pure; `deps` is {row: its deps cell read by parse_deps}.

    tags: predecessors, layers, spec deps, run rows, met rows, move rows, laid, pure, all at once, dependency
    """
    met, last = frozenset(met), frozenset(last)
    laid = frozenset(run) - met - last
    out = {}
    for r in sorted(laid):
        own = [d for d in deps.get(r, ()) if d != r]
        out[r] = Preds(*(tuple(d for d in own if d in s) for s in (laid, met, last)))
    return out


def layers(preds: Mapping[str, Preds]) -> dict[str, int]:
    """Each laid row's layer: 0 for a root (no laid or met predecessor), else 1 + its deepest laid predecessor's (a row
    on met rows only is 1). Iterative, so a long chain needs no recursion; a loop raises LayerLoop naming it.

    tags: layers, depth, topological, root, stack, predecessors, loop refused, iterative, all at once, waves
    """
    out: dict[str, int] = {}
    for root in sorted(preds):
        path, todo, on = [root], [iter(preds[root].rows)], {root}
        while path:
            nxt = next((d for d in todo[-1] if d not in out), None)
            if nxt is None:
                r = path.pop()
                todo.pop()
                on.discard(r)
                p = preds[r]
                out[r] = 1 + max([out[d] for d in p.rows] + [0 if p.met else -1])
            elif nxt in on:
                raise LayerLoop("spec deps loop: " + " -> ".join((*path[path.index(nxt):], nxt)))
            else:
                path.append(nxt)
                todo.append(iter(preds[nxt].rows))
                on.add(nxt)
    return out


@dataclass(frozen=True)
class Layer:
    """A laid row's layer and its predecessors.

    tags: layer, predecessors, row, typed, all at once, stack, root, dependency
    """
    n: int
    preds: Preds


def table_layers(rows: Iterable[fntable.FnRow], run: Iterable[str] | None = None, met: Iterable[str] = (),
                 last: Iterable[str] = ()) -> dict[str, Layer]:
    """The layers of a FUNCTIONS table's run rows (None: every planned row), from their deps cells only.

    tags: layers, functions table, run rows, planned, deps cells, spec deps, all at once, root, stacked
    """
    rows = list(rows)
    deps = {r.id: parse_deps(r.cell("deps"), r.id) for r in rows}
    run = list(run) if run is not None else [r.id for r in rows if open_row(r.status)]
    missing = sorted(set(run) - set(deps))
    if missing:
        raise ValueError("not rows of the spec: " + ", ".join(missing))
    preds = layer_preds(deps, run, met, last)
    return {r: Layer(n, preds[r]) for r, n in layers(preds).items()}


def dep_state(status: str | None, reviewed: bool) -> DepState:
    """The one map from a row's status cell to a dep state; `reviewed` is the caller's own "passed review, waits to
    land" (drive: status `landing`; fleet-train: in the queue). Proven, then held, win over reviewed.

    tags: map, status, dependency, state, proven, held, reviewed, planned, cell, convert, row
    """
    if status == land.PROVEN:
        return DepState.PROVEN
    if status == land.HELD:
        return DepState.HELD
    return DepState.REVIEWED if reviewed else DepState.PLANNED


def states(deps: Iterable[str], state_of: Callable[[str], DepState]) -> dict[str, DepState]:
    """{dep: state} in dep order, each dep once: the one walk over a row's dep list an adapter needs.

    tags: map, deps, dependency, state, dict, walk, adapter, lookup, ordered, dedupe, row
    """
    return {d: state_of(d) for d in dict.fromkeys(deps)}


def unproven_deps(deps: Mapping[str, DepState]) -> list[str]:
    """The deps not proven, in order: the proof writers' dep term and `off`'s rule, one body for both. The proof term
    is given every dep of the row's deps cell (`RowTable.deps`), a `needs: stub` one included: such a dep never blocks
    a build, but no row is proven before it (N2).

    tags: filter, unproven, dependency, deps, proven, blocking, list, proof, stubs, ordered, row
    """
    return [d for d, s in deps.items() if s is not DepState.PROVEN]


# The unproven dep states each mode builds on by state alone; held never (J1). `stubs` admits by `stubbed` instead.
ADMITS: Mapping[StackMode, frozenset[DepState]] = {StackMode.OFF: frozenset(),
                                                   StackMode.REVIEWED: frozenset({DepState.REVIEWED}),
                                                   StackMode.STUBS: frozenset()}
NONE_ON_MAIN: Mapping[str, bool] = MappingProxyType({})  # no dep's called items known on main


def stacked_deps(deps: Mapping[str, DepState], mode: StackMode) -> list[str]:
    """The unproven deps the mode lets a row build on (their branches are merged into its worktree), in order.

    tags: stacked, dependency, deps, mode, unproven, admit, merge, worktree, filter, build on, reviewed
    """
    return [d for d in unproven_deps(deps) if deps[d] in ADMITS[mode]]


def buildable(deps: Mapping[str, DepState], mode: StackMode, stubbed: Mapping[str, bool] = NONE_ON_MAIN) -> bool:
    """May a row with these deps build now: `off` needs every dep proven, `reviewed` also admits reviewed ones, and
    `stubs` admits a dep when `stubbed[dep]` (every item the row calls on it is on main: a stub signature, planned,
    or landed code, held). Outside `stubs` a held dep never admits and `stubbed` is not read.
    tags: buildable, deps, dep state, stack mode, stubs, admit, start, reviewed, held, pb4"""
    return all(deps[d] in ADMITS[mode] or (mode is StackMode.STUBS and stubbed.get(d, False))
               for d in unproven_deps(deps))


class ModeRefused(NamedTuple):
    """A [harness] combination drive refuses at config load (S23): the keys, as set, and why.

    tags: refusal, config, harness, mode, keys, reason, named tuple, error, combination, validation
    """
    keys: tuple[str, ...]
    why: str

    def __str__(self) -> str:
        return f"[harness] {' with '.join(self.keys)} is refused: {self.why}"


def mode_refusal(mode: StackMode, barrier: bool) -> ModeRefused | None:
    """The barrier holds every later phase until the earlier ones are proven, so `stubs` (build every row at once)
    under it would build nothing past phase 1: refused, never silently narrowed.

    tags: validate, config, refuse, stubs, barrier, phase barrier, harness, mode, conflict, setting, error, load
    """
    if mode is StackMode.STUBS and barrier:
        return ModeRefused(('stacked_starts = "stubs"', "phase_barrier = true"),
                           "the barrier holds every later phase, so stubs mode cannot start them; "
                           "set phase_barrier = false or another stacked_starts mode")
    return None


class CalledItems(Protocol):
    """PB3's item index read for one row: {dep: every item the row calls on dep is on main}.

    tags: protocol, item index, called items, on main, deps, interface, seam, row, stubs, lookup
    """
    def on_main(self, row: str, deps: Sequence[str]) -> Mapping[str, bool]:
        """Per dep, whether every item the row calls on it is on main.

        tags: on main, called items, dep, row, index, lookup, protocol, stubs, admit, seam
        """
        ...


class NoItemIndex:
    """SEAM(PB3): index_api.items_by_row with plan_validate's called names on main, wired when PB3 lands. Until
    then no called item is known on main, so no dep admits by its stubs (stubs mode starts as `off`).

    tags: item index, placeholder, default, seam, stubs, none, called items, on main, null object, deps, off
    """

    def on_main(self, row: str, deps: Sequence[str]) -> Mapping[str, bool]:
        """No dep's called items on main, for any row.
        tags: item index, called items, on main, stubs, seam, pb3, deps, default, none, placeholder"""
        return NONE_ON_MAIN


def open_row(cell: str) -> bool:
    """May this row be offered to a builder at all: only a `planned` one; held, proven and deferred never are.

    tags: check, row, planned, offer, builder, status, startable, held, proven, deferred, predicate
    """
    return cell == land.PLANNED


# ---- row states: the one status writer and its settle rule (parallel-build-core section 2, PB18) --------------------

WRITES = (land.PLANNED, land.HELD, land.PROVEN)  # the status values `mark` writes
HELD_AS = (land.HELD, land.PLANNED)  # a held row's cell: `held`, or `planned` where HELD is read elsewhere (harness)
NO_STUBS: Mapping[str, Sequence[str]] = MappingProxyType({})  # no stub marker keyed to any row


class MarkError(ValueError):
    """A write `mark` refuses before writing anything: an unknown status or row id, or a held cell no row state.

    tags: error, exception, mark, write, unknown status, unknown row, refuse, validation, status, held
    """


@dataclass(frozen=True)
class Hold:
    """Why a row is not proven after a write: DEPS naming its unproven deps (term 2), or STUB naming the stub markers
    keyed to it, `path:line` (term 1).

    tags: hold, reason, held, deps, stub, markers, unproven, row, proof, dataclass, why
    """
    why: anchors.HeldWhy
    names: tuple[str, ...]


@dataclass(frozen=True)
class Settle:
    """settle's demotions of proven rows, each with its Hold: to `planned` (term 1, its code holds a stub) and to held
    (term 2, DEPS). Falsy when the table is settled.

    tags: settle, demotion, proven, planned, held, rows, hold, result, dataclass, table, falsy
    """
    planned: Mapping[str, Hold]
    held: Mapping[str, Hold]

    def __bool__(self) -> bool:
        return bool(self.planned or self.held)


@dataclass(frozen=True)
class MarkSettings:
    """What differs between the writer's paths, as settings, never a fork. `held_as`: the cell a held row gets (`held`
    on the skill and fleet-train paths; `planned` on the harness path, whose HELD is RowProof's). `stubs`: term 1's
    facts, {row: names of the stub markers keyed to it} in the tree being written (rust_tests.stub_rows), from a caller
    that has the tree; none where the path keeps its own stub rules (the harness).
    tags: settings, mark, status writer, held_as, stubs, markers, harness, defaults, pb18, write"""
    held_as: str = land.HELD
    stubs: Mapping[str, Sequence[str]] = field(default_factory=lambda: NO_STUBS)  # a mappingproxy: unhashable on 3.11

    def __post_init__(self):
        if self.held_as not in HELD_AS:
            raise MarkError(f"held_as {self.held_as!r}: a held row's cell is one of {', '.join(HELD_AS)}")


@dataclass(frozen=True)
class Marked:
    """One write: the new text; the ids written as asked, in dep order; the ids asked proven that a term keeps from
    proven, each with its Hold, by settle's one rule (`kept`: term 1 planned, term 2 `held_as`); and the other proven
    rows settle demoted in the same text, by the same rule.
    tags: mark, write, status writer, kept, demoted, settle, hold, cells, pb18"""
    text: str
    marked: tuple[str, ...]
    kept: Settle
    demoted: Settle


@dataclass(frozen=True)
class RowTable:
    """A FUNCTIONS text as the writer reads it, in plan order: each row as read (set_cell's handle), its status cell,
    and every dep its deps cell names (the proof term's list, `needs: stub` deps included, N2).

    tags: table, functions table, rows, status cells, deps, read, plan order, dataclass, writer, snapshot
    """
    rows: Mapping[str, fntable.FnRow]
    cells: Mapping[str, str]
    deps: Mapping[str, tuple[str, ...]]


def table(text: str) -> RowTable:
    """The writer's read of `text`; fntable.FnTableError on any table problem (fail closed: nothing is written).

    tags: read, parse, functions table, rows, status, deps, writer, fail closed, plan, text, load
    """
    rows = fntable.read(text).by_id()
    return RowTable(MappingProxyType(rows), MappingProxyType({i: r.status for i, r in rows.items()}),
                    MappingProxyType({i: tuple(parse_deps(r.cell("deps"), i)) for i, r in rows.items()}))


def dep_order(deps: Mapping[str, Sequence[str]]) -> list[str]:
    """The ids of `deps`, each after its deps among them, ties in the map's order; a cycle (plan_validate refuses one)
    is broken where it is first met. Iterative: a long chain needs no recursion.

    tags: topological sort, order, dependency, deps first, cycle, iterative, graph, rows, traversal, no recursion
    """
    out: dict[str, None] = {}
    for root in deps:
        path, seen = [(root, iter(deps[root]))], {root}
        while path:
            fid, rest = path[-1]
            nxt = next((d for d in rest if d in deps and d not in out and d not in seen), None)
            if nxt is None:
                path.pop()
                out.setdefault(fid, None)
            else:
                seen.add(nxt)
                path.append((nxt, iter(deps[nxt])))
    return list(out)


def proof_states(deps: Sequence[str], cells: Mapping[str, str], counted: Container[str] = ()) -> dict[str, DepState]:
    """The proof term's view of a row's deps: a dep in `counted` (proven by the same write, or run by the same gate)
    is proven; any other is read from its status cell, an unknown dep as planned.

    tags: proof, states, deps, dependency, counted, status cell, proven, planned, view, row, map
    """
    return states(deps, lambda d: DepState.PROVEN if d in counted else dep_state(cells.get(d), False))


def ready_held(rows: Mapping[str, str], deps: Mapping[str, Sequence[str]], candidate: Iterable[str]) -> set[str]:
    """The held rows a gate runs beside `candidate` (the rows it lands): each whose every dep is proven, a member of
    the candidate, or itself a ready held row, so readiness is transitive and a held chain proves in one gate (its
    reason, INPUTS, NO_VERDICT or DEPS, does not matter). `rows` is {id: status cell}, `deps` {id: every dep}. A held
    row of the candidate is the candidate's own, not in the result.

    tags: held, ready, rows, gate, candidate, transitive, deps, proven, fixpoint, dependency order, landing, chain
    """
    cand = frozenset(candidate)
    held = {r: deps.get(r, ()) for r, cell in rows.items() if cell == land.HELD and r not in cand}
    ok, ready = set(cand), set()
    for r in dep_order(held):  # deps first, so one pass reaches the fixpoint
        if not unproven_deps(proof_states(held[r], rows, ok)):
            ok.add(r)
            ready.add(r)
    return ready


def settle(rows: Mapping[str, str], deps: Mapping[str, Sequence[str]],
           stubs: Mapping[str, Sequence[str]] = NO_STUBS) -> Settle:
    """When a row may stay proven, over a whole table (pure, no test run), in dep order to a fixpoint: a proven row
    with a stub marker keyed to it goes to `planned` (term 1, PB12: its code is not built) and one with a dep not proven
    to held DEPS (term 2), so its proven dependants follow in the same call; settling the result finds nothing.
    `rows` is {id: status cell}, `deps` {id: every dep}, `stubs` {id: marker names}. A later term joins here.

    tags: settle, demote, proven, planned, held, stub marker, deps, fixpoint, dependency order, table, pure, no test run, status
    """
    now, planned, held = dict(rows), {}, {}
    order = dep_order({r: deps.get(r, ()) for r in rows})
    moved = True
    while moved:  # one pass in dep order settles an acyclic table; the loop closes a cycle too
        moved = False
        for r in order:
            if now[r] != land.PROVEN:
                continue
            if names := tuple(stubs.get(r, ())):
                now[r], planned[r], moved = land.PLANNED, Hold(anchors.HeldWhy.STUB, names), True
            elif miss := unproven_deps(proof_states(deps.get(r, ()), now)):
                now[r], held[r], moved = land.HELD, Hold(anchors.HeldWhy.DEPS, tuple(miss)), True
    return Settle(MappingProxyType(planned), MappingProxyType(held))


def mark(text: str, ids: Iterable[str], status: str, settings: MarkSettings = MarkSettings()) -> Marked:
    """The one status writer: `text` with each of `ids` written `status` (proven, held or planned) through
    fntable.set_cell, then the whole table settled in the same text. A write of `proven` keeps only the ids `settle`
    admits, over the table with every id given proven, so a chain given together proves together; each other id is
    written as settle demotes a row (`planned` STUB, `held_as` DEPS), with its Hold. With no ids it only settles (the
    writer's own recheck); a settled table comes back byte-equal. MarkError on an unknown status or id,
    fntable.FnTableError on a table problem: nothing is written then.
    tags: status writer, mark, settle, cells, proven, held, planned, stub, deps, pb18"""
    if status not in WRITES:
        raise MarkError(f"status {status!r}: mark writes one of {', '.join(WRITES)}")
    t = table(text)
    want = frozenset(ids)
    if unknown := sorted(i for i in want if i not in t.rows):
        raise MarkError(f"no FUNCTIONS row {', '.join(unknown)}")
    order = dep_order(t.deps)
    asked = settings.held_as if status == land.HELD else status
    cells = {**t.cells, **{r: asked for r in want}}
    found = settle(cells, t.deps, settings.stubs)  # the one body of the terms: an asked id it demotes is held
    cells.update({r: land.PLANNED for r in found.planned} | {r: settings.held_as for r in found.held})

    def part(asked: bool) -> Settle:
        return Settle(MappingProxyType({r: h for r, h in found.planned.items() if (r in want) is asked}),
                      MappingProxyType({r: h for r, h in found.held.items() if (r in want) is asked}))
    out = text
    for r, row in t.rows.items():
        if cells[r] != t.cells[r]:
            out = fntable.set_cell(out, row, "status", cells[r])
    kept = part(True)
    return Marked(out, tuple(r for r in order if r in want and r not in kept.planned and r not in kept.held), kept,
                  part(False))


def record_history(state: dict, cells: int) -> bool:
    """The one writer of state.json's proven_history ([[iso, n], ...], verdict's rate): `cells` proven cells now,
    appended only when the count changed since the last entry. True when it appended.

    tags: history, record, proven count, state, append, log, rate, timestamp, json, changed, writer, cells
    """
    hist = state.setdefault("proven_history", [])
    if hist and hist[-1][1] == cells:
        return False
    hist.append([land.now_iso(), cells])
    return True


def drive_state(drv, dep: str) -> DepState:
    """Drive's adapter for one dep: its state (the cell's proven or held, else its stage), stage `landing`
    (reviewed, waiting to land) as reviewed.

    tags: adapter, dep, dependency, state, drive, stage, landing, reviewed, proven, held, status
    """
    return dep_state(drv.state(dep), drv.stage(dep) is Stage.LANDING)


def drive_deps(drv, f) -> dict[str, DepState]:
    """f's blocking deps as drive's records state them.

    tags: adapter, deps, blocking, dependency, state, drive, row, map, records, lookup
    """
    return states(f.blocking, lambda d: drive_state(drv, d))


def row_mode(drv, fid: str) -> StackMode:
    """drive's mode for one row: off when a stack conflict barred it (no_stack).

    tags: mode, row, stack, off, no stack, conflict, drive, stacked start, setting, lookup
    """
    return StackMode.OFF if drv.st["functions"][fid].get("no_stack") else drv.stack_mode


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def stackable(drv, dep: str) -> bool:
    """A new row may build on dep's unlanded branch now: dep reviewed and stacked starts on.

    tags: stack, reviewed, dependency, branch, unlanded, stacked start, check, predicate, mode, build on
    """
    return bool(stacked_deps({dep: drive_state(drv, dep)}, drv.stack_mode))


def drive_stubbed(drv, f, mode: StackMode) -> Mapping[str, bool]:
    """drive's `stubbed` for f: its item index's answer in `stubs` mode; nothing is asked in another mode.
    tags: stubs, called items, on main, deps, drive, adapter, stack mode, item index, pb3, pb4"""
    return drv.items.on_main(f.id, f.blocking) if mode is StackMode.STUBS else NONE_ON_MAIN


def deps_ok(drv, f) -> bool:
    """drive.startable's dep clause: `buildable` over f's blocking deps in the row's mode.

    tags: deps, check, startable, buildable, blocking, mode, stubs, predicate, row, dependency, drive, clause
    """
    mode = row_mode(drv, f.id)
    return buildable(drive_deps(drv, f), mode, drive_stubbed(drv, f, mode))


def stub_bases(drv, f, wt: Path) -> list[StackBase]:
    """The deps f starts on as stubs in `stubs` mode (every unproven one: `deps_ok` admitted each), at the main
    commit its fresh worktree wt holds (read before any merge).

    tags: stub, bases, deps, stubs mode, main commit, worktree, sha, start, unproven, row, git, record
    """
    on = stub_starts(drv, f)
    sha = _git(wt, "rev-parse", "HEAD").stdout.strip() if on else ""
    return [StackBase(d, BaseKind.STUB, sha) for d in on]


def stub_starts(drv, f) -> list[str]:
    """The deps a new start of f builds on as stubs: every unproven one in `stubs` mode (deps_ok admitted each).

    tags: stub, start, deps, stubs mode, unproven, row, build, dependency, list, drive
    """
    return unproven_deps(drive_deps(drv, f)) if row_mode(drv, f.id) is StackMode.STUBS else []


def to_stack(drv, f) -> list[str]:
    """The reviewed deps f would build on (merged into its worktree), in plan order; none with stacked starts off.

    tags: stack, reviewed, deps, merge, worktree, plan order, sort, build on, row, dependency, select
    """
    deps = stacked_deps(drive_deps(drv, f), drv.stack_mode)
    return sorted(deps, key=lambda d: drv.fns[d].order if d in drv.fns else 1 << 30)


def bases(rec: Mapping) -> list[StackBase]:
    """The one reader of a record's `stacked_on` {dep: {kind, sha}}, in merge order. State written before PB4 holds
    {dep: sha}: every dep stacked then was reviewed. An unknown kind raises ValueError.

    tags: read, bases, stacked on, record, dependency, kind, sha, merge order, legacy state, parse, reader, state
    """
    return [StackBase(d, BaseKind.REVIEWED, v) if isinstance(v, str) else StackBase(d, v["kind"], v["sha"])
            for d, v in (rec.get("stacked_on") or {}).items()]


def merged(rec: Mapping) -> list[StackBase]:
    """The bases whose branch was merged into the row (stub bases merge nothing): what landing waits on and diffs.

    tags: merged, bases, filter, stub, reviewed, landing, diff, record, branch, dependency
    """
    return [b for b in bases(rec) if b.kind is BaseKind.REVIEWED]


def keep(rec: dict, on: list[StackBase]) -> None:
    """The one writer of a record's `stacked_on` (none when the row stacked on nothing).

    tags: write, stacked on, record, bases, pop, state, dependency, kind, sha, writer, clear
    """
    rec.pop("stacked_on", None)
    if on:
        rec["stacked_on"] = {b.dep: {"kind": b.kind.value, "sha": b.sha} for b in on}


def stub_owners(drv, fid: str) -> dict[str, list[str]]:
    """{dep: its files} of the deps row fid built on as stubs (its record's `stub` bases, stub_bases wrote them), in
    order: the stub items anchors.red_kind reads and a resumed brief's stub note.

    tags: stub, owners, files, deps, record, row, brief, red, resume, bases, map, dependency
    """
    # Tags: stub, dep, stack, files, owners, row, record, required-red
    return {b.dep: list(drv.fns[b.dep].files) if b.dep in drv.fns else []
            for b in bases(drv.st["functions"].get(fid, {})) if b.kind is BaseKind.STUB}


def brief_note(deps, stubs=()) -> str:
    """The build brief's stack note: the reviewed deps merged in, and the stub deps built on (PB16, ruling a), whose
    stub items may leave the row's acceptance red only at their markers (anchors.red_kind's StubRed).

    tags: brief, note, build, stack, deps, stubs, reviewed, unlanded, worktree, text, prompt, builder
    """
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
    stacked starts.

    tags: merge, deps, dependency, worktree, branch, git, conflict, stacked start, abort, no stack, reviewed, sha
    """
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
    the merge cannot be rebuilt (then callers fall back to main...branch).

    tags: base, commit, merge base, git, stacked, deps, sha, merge tree, branch, main, rebuild, diff
    """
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
    """`git diff` arguments for what branch itself changes: main...branch, or base..branch for a stacked row.

    tags: git diff, range, branch, base, main, stacked row, arguments, changes, merge base, review
    """
    fid = branch[3:] if branch.startswith("fn/") else ""
    b = base(drv, fid) if fid else ""
    return [b, branch] if b else [f"{drv.main}...{branch}"]


def reset(drv, fid: str, dep: str, why: str) -> None:
    """fid was built on dep's branch, which changed: stop its work and requeue it, no attempt counted.

    tags: reset, requeue, row, stack, kill, job, planned, dep changed, no attempt counted, log, drive, state
    """
    rec = drv.st["functions"][fid]
    job = drv.jobs.pop(fid, None)
    if job is not None:
        drv.kill(job)
    drv.verify_meta.pop(fid, None)
    if fid in drv.land_queue:
        drv.land_queue.remove(fid)
    was = drv.state(fid)
    rec.pop("stacked_on", None)
    drv.set(fid, status="planned", host=None)
    drv.log(fid, RESET, f"dep {dep} {why}; was {was}, back to planned, attempt not counted")
    drv.say(f"{fid} stack reset: dep {dep} {why}")


# The dep states (drv.state: the cell's proven or held, else the stage) a base stays live in: a merged branch while
# it waits to land or has landed; a stub base while the dep is anywhere short of parked (needs-plan) or gone, since
# its stubs stay on main.
LIVE: Mapping[BaseKind, frozenset[str]] = {
    BaseKind.REVIEWED: frozenset({"landing", *LANDED}),
    BaseKind.STUB: frozenset({land.PLANNED, "building", "review", "landing", *LANDED})}


def sha_on_main(drv, sha: str) -> bool:
    """Is a stacked-on dep's merged sha on main: the dep landed the branch the row built on.

    tags: git, sha, main, ancestor, landed, merge base, commit, check, dependency, predicate
    """
    return _git(drv.repo, "merge-base", "--is-ancestor", sha, drv.main).returncode == 0


def check(drv) -> bool:
    """Reset every in-flight row whose base left LIVE: a merged dep that left `landing` other than by landing the sha
    it merged (land failed, a conflict pass, a rebuild, parked; one that landed it, proven, held or NO_PROOF_TEST,
    never resets it), a stub dep parked or gone. Repeats so a reset reaches rows stacked on the reset row. True if
    any was reset.

    tags: check, reset, stacked rows, in flight, base, live, dep, parked, landed, loop, repeat, drive, stale
    """
    if drv.stack_mode is StackMode.OFF:
        return False
    recs, any_reset = drv.st["functions"], False
    while True:
        hit = None
        for fid, rec in recs.items():
            on = bases(rec)
            if not on or stage_of(rec) in (Stage.PLANNED, Stage.NEEDS_PLAN):
                continue
            for b in on:
                st = drv.state(b.dep) if b.dep in recs else ""
                if st not in LIVE[b.kind] and not (b.kind is BaseKind.REVIEWED and sha_on_main(drv, b.sha)):
                    hit = (fid, b.dep, f"is {st}" if st else "is gone")
                    break
            if hit:
                break
        if not hit:
            return any_reset
        reset(drv, *hit)
        any_reset = True


def landable(drv, fid: str) -> bool:
    """A queued row lands only after every dep it stacked on left stage `landing` with the sha it merged on main (the
    dep's proof is not waited for: PB18 lands the row held DEPS). A dep that landed a different branch resets the
    row. Once checked, stacked_on is kept only as `stacked` (the deps' names).

    tags: landing, queue, row, stacked on, deps, sha on main, reset, check, predicate, gate, branch, held
    """
    rec = drv.st["functions"].get(fid, {})
    on = merged(rec)
    if not on:
        return True
    recs = drv.st["functions"]
    if any(stage_of(recs.get(b.dep)) is Stage.LANDING for b in on):
        return False
    for b in on:
        if not sha_on_main(drv, b.sha):
            reset(drv, fid, b.dep, f"landed a branch other than {b.sha[:12]}")
            return False
    rec.pop("stacked_on", None)
    drv.set(fid, stacked=[b.dep for b in on])
    return True


def landed(drv, dep: str) -> None:
    """dep landed: each queued row stacked on it merges the new main (no rebuild), so its branch is main + its own
    work again. A conflict is left for land.py to meet (a conflict-fix pass).

    tags: landing, merge, main, stacked rows, queued, worktree, conflict, git, dependency, update, no rebuild
    """
    for fid, rec in drv.st["functions"].items():
        if stage_of(rec) is not Stage.LANDING or fid in drv.jobs or dep not in {b.dep for b in bases(rec)}:
            continue
        wt = drv.ov / "wt" / fid
        if not (wt / ".git").exists():
            continue
        p = _git(wt, "merge", "-q", "--no-edit", "-m", f"{fid}: merge {drv.main} after {dep} landed", drv.main)
        if p.returncode != 0:
            _git(wt, "merge", "--abort")
            drv.log(fid, "stack_merge_conflict", f"merging {drv.main} after {dep} landed; land.py will meet it")
