"""The one affected-test selector (parallel-build-core section 4, M5a): the rows and test ids a change base..head can
break. land.py, plan_land.py, drive.py, fleet-train and a project harness select through `affected` (M5b-M5g move
them onto it and delete their own selection code); none keeps a rule of its own.

Each rule is decided once, in `select`:
- touched modules: the modules whose declared ARCHITECTURE Paths hold a changed path (a rename counts both sides),
  plus each own row's module;
- their `Depends on:` closure and every row of a module ARCHITECTURE does not list: proven rows only;
- `newly`: rows proven at head and not at base; `direct`: proven rows whose acceptance file changed;
- [tiers]: a tier test of a row picked by closure, an unlisted module or the full trigger runs only when the row's
  module is touched or holds an own or newly proven row;
- held rows: exactly the ones the caller passes (J1's INPUTS and NO_VERDICT rows; with PB18 stack.ready_held's DEPS
  rows), whole; readiness is the caller's, and no held row enters by closure;
- the full trigger: a changed path outside every module's Paths other than spec/*.md, the FUNCTIONS file and a test
  file under `isolated` (.overhaul/ and tests/ included), unless `full_on_outside` is off; a `reach` setting whose
  index holds no test file at head (NO_INDEX: fail closed); then every proven row is picked;
- a changed test file present at head is a node of its own (its whole file);
- N81: a change that selects no node is NO_UNITS when it changes no code file ([select] docs: docs, notes, specs),
  else UNCOVERED, refused naming its code files (`Affected.cover`);
- `reach` (a project's test index): a test file reaching a module of the closure runs whole, whichever row owns it or
  none; a full selection runs every indexed file but a [tiers] file that reaches no module of the closure;
- `full_tests`: test files every full selection runs, [tiers] notwithstanding (a smoke set).
A project's selection differs only by `Settings`, never a fork: full_on_files, full_on_public_api, full_on_outside,
pin_dirs, reach, full_tests, isolated. N82: `settings_at`, the one config reader, takes them from the BASE commit's overhaul.toml, never the branch's own.

Unit: a node is a test id as FUNCTIONS acceptance cells and the lister (anchors.proof_tests) give it, or a whole test
file's path (no `::`); a caller that runs stems maps nodes through anchors.test_file. `Pick` says which rule chose
each row and node. A leaf: it imports archmap, anchors and fntable only, so land, plan_land, drive and the other
skills import it without the landing script's lock, gate and push code. Its CLI (`main`) is the push door's selector."""
from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase
from types import MappingProxyType
from typing import Callable, Iterable, Mapping, Sequence

import anchors  # beside this script: the test lister, kinds and the one rev reader
import archmap  # beside this script: the one ARCHITECTURE reader
import fntable  # beside this script: the one FUNCTIONS reader

PROVEN = "proven"
NO_INDEX = "no test index: reach.tests matches no test file at head"  # the reach floor's full reason
DOCS = ("*.md", "*.txt")  # [select] docs default: the paths that are no code (N81), matched over the whole path
NO_CODE = "no code file changed"  # N81's two reasons, worded once: land.py test and this CLI print them
UNCOVERED_WHY = "no test covers this change"
ARCHITECTURE_DEFAULT = "spec/ARCHITECTURE.md"
# A Rust public item a -U0 diff line adds or removes: full_on_public_api's default grammar.
PUB_ITEM = r"^[+-]\s*pub\s+(?:(?:async|unsafe|const|extern)\s+)*(?:fn|struct|enum|trait|type|const|static|mod|use|union|macro)\b"


class AffectedError(ValueError):
    """A selection asked for a row the FUNCTIONS table at head does not hold (fail closed: never a smaller set).

    tags: error, exception, selection, row, missing, functions table, fail closed, affected tests, validation, head, plan, value error
    """


class Pick(StrEnum):
    """Why a row or node is selected; the first rule in this order wins.
    tags: pick, rule, reason, selection, why, own, closure, changed test, stem, enum"""
    OWN = "own"
    HELD = "held"
    NEWLY = "newly"
    DIRECT = "direct"
    CLOSURE = "closure"
    UNLISTED = "unlisted"
    FULL = "full"
    CHANGED_TEST = "changed_test"  # nodes only: a changed test file
    PIN = "pin"  # nodes only: a test quoting a changed source path (pin_dirs)
    STEM = "stem"  # nodes only, units = "stems": tests/test_<stem>.py beside a changed script
    REACH = "reach"  # nodes only: a test file reaching a module of the closure (Settings.reach)


class Cover(StrEnum):
    """What a selection says about its change (ruling N81): UNITS selected; NO_UNITS, none and no code file changed
    (passes); UNCOVERED, none for a change of code (refused, naming `Affected.code`).
    tags: n81, cover, no-units, uncovered, docs-only, verdict, refuse, pass, selection, coverage"""
    UNITS = "units"
    NO_UNITS = "no_units"
    UNCOVERED = "uncovered"


class Units(StrEnum):
    """[select] units: what a node is picked by. ROWS: FUNCTIONS rows through ARCHITECTURE (select); STEMS: a repo
    of script-style tests and no FUNCTIONS (the harness and skill repos): the changed test files plus
    tests/test_<stem>.py of each changed script in a [select] dirs folder (select_stems).
    tags: units, rows, stems, select, mode, overhaul-toml, settings, test files, enum, scripts"""
    ROWS = "rows"
    STEMS = "stems"


TIERED = frozenset({Pick.CLOSURE, Pick.UNLISTED, Pick.FULL})  # the picks whose [tiers] tests wait for their module


@dataclass(frozen=True)
class Reach:
    """A project's test index: which modules a test file can break through, read from text at head. `tests`: the
    files indexed (test files under these paths or globs; none: no index). A test reaches a module whose `sources`
    file holds a literal both quote (`literal`, one group: the literal; `skip` drops literals such as file names), and
    a module it names (`names`: its first non-empty group, a module name, `_` read as `-` when that is the module).

    tags: test index, reach, test file, module, literal, names, skip, regex, dependency, affected tests, source file, config, dataclass, coverage
    """
    tests: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    literal: str = ""
    skip: str = ""
    names: str = ""

    def __post_init__(self):
        for key in ("literal", "skip", "names"):
            if pat := getattr(self, key):
                try:
                    groups = re.compile(pat).groups
                except re.error as e:
                    raise ValueError(f"reach.{key} {pat!r}: {e}") from e
                if key == "literal" and groups != 1:
                    raise ValueError(f"reach.literal {pat!r}: needs exactly one group (the literal), has {groups}")

    @classmethod
    def from_conf(cls, own: dict) -> Reach:
        """[affected.reach] of overhaul.toml.

        tags: config, parse, toml, overhaul.toml, affected, reach, build, read settings, tests, sources, literal, names, skip, constructor
        """
        return cls(**{k: tuple(str(x) for x in own.get(k, ()) if str(x).strip()) for k in ("tests", "sources")},
                   **{k: str(own.get(k, "")) for k in ("literal", "skip", "names")})


@dataclass(frozen=True)
class Settings:
    """What a project changes about selection. tiers: [tiers] globs. full_on_files: paths whose change selects every
    row. full_on_public_api: dirs where a public item (`public_item`, a -U0 diff line) added or removed selects every
    row. pin_dirs: dirs whose tests run when they quote a changed path under pin_roots (any changed path when empty)
    or a quoted dir holding one below those roots. reach: the test index (`Reach`), off by default. full_tests:
    test files (paths or globs) every full selection runs. isolated: dirs whose test files break only themselves (each
    its own target): a changed one there is its own node, never the full trigger. full_on_outside: whether a changed
    path outside every module is the full trigger (off: a project whose full triggers are all declared, full_on_files
    and full_on_public_api).
    tags: settings, config, overhaul-toml, select, tiers, docs, stems, units, pins, full-trigger"""
    functions: str = anchors.FUNCTIONS_DEFAULT
    architecture: str = ARCHITECTURE_DEFAULT
    tiers: tuple[str, ...] = ()
    kinds: Mapping[str, anchors.Kind] = field(default_factory=lambda: anchors.BUILTIN)
    full_on_files: tuple[str, ...] = ()
    full_on_public_api: tuple[str, ...] = ()
    public_item: str = PUB_ITEM
    pin_dirs: tuple[str, ...] = ()
    pin_roots: tuple[str, ...] = ()
    units: Units = Units.ROWS
    stem_dirs: tuple[str, ...] = (".",)
    docs: tuple[str, ...] = DOCS
    reach: Reach = Reach()
    full_tests: tuple[str, ...] = ()
    isolated: tuple[str, ...] = ()
    full_on_outside: bool = True

    @classmethod
    def from_conf(cls, conf: dict) -> Settings:
        """Settings from overhaul.toml: [paths] functions and architecture, [tiers], [kinds], [affected], [affected.reach]
        and [select]
        (units, dirs: the script folders of units = "stems", "." the root; docs: the globs of no code, N81).
        tags: settings, config, overhaul-toml, parse, read, select, tiers, docs, stems, kinds"""
        paths, own, sel = conf.get("paths", {}), conf.get("affected", {}), conf.get("select", {})
        if str(sel.get("units", Units.ROWS)) not in tuple(Units):
            raise AffectedError(f"[select] units {sel.get('units')!r} is not one of: {', '.join(Units)}")

        def strs(key):
            return tuple(str(x) for x in own.get(key, ()) if str(x).strip())

        return cls(functions=paths.get("functions", anchors.FUNCTIONS_DEFAULT),
                   architecture=paths.get("architecture", ARCHITECTURE_DEFAULT), tiers=tuple(tier_globs(conf)),
                   kinds=anchors.kinds(conf), full_on_files=strs("full_on_files"),
                   full_on_public_api=strs("full_on_public_api"), public_item=own.get("public_item", PUB_ITEM),
                   pin_dirs=strs("pin_dirs"), pin_roots=strs("pin_roots"), units=Units(sel.get("units", Units.ROWS)),
                   stem_dirs=tuple(str(d) for d in sel.get("dirs", (".",)) if str(d).strip()),
                   docs=tuple(str(g) for g in sel.get("docs", DOCS) if str(g).strip()),
                   reach=Reach.from_conf(own.get("reach", {})), full_tests=strs("full_tests"),
                   isolated=strs("isolated"), full_on_outside=bool(own.get("full_on_outside", True)))


def settings_at(repo, base: str) -> Settings:
    """N82: the selection policy of a change from `base`, read from the BASE commit's overhaul.toml, never the
    branch's own (a branch could widen its [select] docs globs to skip its tests); a base with no overhaul.toml
    selects by the built-in defaults (docs = *.md, *.txt). A file that does not parse raises JudgeConfigError.
    tags: n82, settings, policy, base, overhaul-toml, config, read, select, docs, defaults"""
    return Settings.from_conf(anchors.toml_at(repo, base, "overhaul.toml"))


def tier_globs(conf: dict) -> list[str]:
    """Every glob of every [tiers] list (scale, gpu, ...): test files whose proven tests rerun only by footprint.

    tags: tier, glob, config, toml, scale, gpu, test files, footprint, rerun, proven tests, pattern, list, collect, affected tests
    """
    tiers = conf.get("tiers")
    if not isinstance(tiers, dict):
        return []
    return [str(g) for v in tiers.values() for g in (v if isinstance(v, list) else [v]) if str(g).strip()]


@dataclass(frozen=True)
class Row:
    """The selector's projection of a FUNCTIONS row.

    tags: row, functions table, projection, selector, status, module, acceptance, id, dataclass, plan row, affected tests, record
    """
    id: str
    status: str
    module: str
    acceptance: tuple[str, ...]


@dataclass(frozen=True)
class Changed:
    """One changed path of base..head; `present` when head holds it (a deleted file is no node).

    tags: changed path, diff, base, head, present, deleted file, node, git, file change, dataclass, record, affected tests
    """
    path: str
    present: bool


@dataclass(frozen=True)
class Affected:
    """The selection: `full` with its `reason`; the modules the change can break (every module when full); the rows
    and nodes in plan order, each with the rule that picked it; `code`, the changed paths that are code (not docs).
    Tags: selection, affected, result, rows, nodes, modules, code-files, full, picks, units."""
    full: bool
    reason: str
    modules: frozenset[str]
    rows: Mapping[str, Pick]
    nodes: Mapping[str, Pick]
    code: tuple[str, ...]

    @property
    def cover(self) -> Cover:
        """N81: UNITS when a node is selected, else NO_UNITS with no code changed, else UNCOVERED.
        tags: n81, no-units, uncovered, coverage, docs-only, refuse, pass, selection, code-change, verdict"""
        return Cover.UNITS if self.nodes else Cover.UNCOVERED if self.code else Cover.NO_UNITS

    def line(self) -> str:
        """The selection's last line: `UNITS n`, `NO_UNITS pass: ...` or `UNCOVERED refused: ...: <code files>`.
        Tags: line, report, verdict, units, no-units, uncovered, cli, door, summary, text."""
        return {Cover.UNITS: f"UNITS {len(self.nodes)}", Cover.NO_UNITS: f"NO_UNITS pass: {NO_CODE}",
                Cover.UNCOVERED: f"UNCOVERED refused: {UNCOVERED_WHY}: {' '.join(self.code)}"}[self.cover]


def rows_of(text: str | None) -> dict[str, Row]:
    """{id: Row} in plan order from FUNCTIONS text (none for no file); a table problem raises FnTableError.

    tags: rows, parse, functions table, text, read, id, status, module, acceptance, plan order, map, dict, fail closed, table error
    """
    if text is None:
        return {}
    return {fid: Row(fid, r.status, fntable.bare(r.cell("module")),
                     tuple(x for x in anchors.acceptance_items(r.cell("acceptance")) if x != "-"))
            for fid, r in fntable.read(text).by_id().items()}


def code_files(changes: Sequence[Changed], docs: Sequence[str]) -> tuple[str, ...]:
    """The changed paths, deleted ones too, that match no `docs` glob: the code a change touches (N81).
    tags: code, files, docs, glob, changed, n81, filter, paths, non-docs, change"""
    return tuple(sorted(c.path for c in changes if not any(fnmatchcase(c.path, g) for g in docs)))


def public_api_change(diff: str, item: str = PUB_ITEM) -> list[str]:
    """The public item signatures a -U0 diff adds or removes (a body edit on a signature line keeps its signature).

    tags: public api, signature, diff, added, removed, compare, unified diff, regex, counter, change detection, interface, body edit
    """
    pat, sides = re.compile(item), {"+": Counter(), "-": Counter()}
    for line in diff.splitlines():
        if pat.match(line) and not line.startswith(("+++", "---")):
            sides[line[0]][line[1:].split("{")[0].strip().rstrip(";").strip()] += 1
    return sorted(((sides["+"] - sides["-"]) + (sides["-"] - sides["+"])).keys())


def pin_words(paths: Iterable[str], roots: Sequence[str]) -> list[str]:
    """What a pinned test quotes: each changed path under `roots` bare, and each dir holding one below the roots
    with a closing quote (`dir"` or `dir/"`).

    tags: pinned test, quote, path, root, directory, parent, quoting, words, search terms, changed paths, bare path, closing quote
    """
    stop = {r.rstrip("/") for r in roots}
    src = [p for p in paths if not roots or archmap.under(p, roots)]
    dirs = {d for p in src for d in _parents(p) if d not in stop and not any(r.startswith(d + "/") for r in stop)}
    return list(dict.fromkeys([*src, *(f'{d}"' for d in sorted(dirs)), *(f'{d}/"' for d in sorted(dirs))]))


def _parents(path: str):
    d = posixpath.dirname(path)
    while d:
        yield d
        d = posixpath.dirname(d)


def indexed(path: str, arch: archmap.ArchMap, reach: Reach, kinds: Mapping[str, anchors.Kind]) -> tuple[bool, bool]:
    """(an indexed test file, a source file) for `path` under `reach`.

    tags: index, test file, source file, classify, path, reach, module, architecture, predicate, test detection, affected tests, kinds
    """
    return (archmap.under(path, reach.tests) and anchors.is_test(path, kinds),
            bool(reach.literal) and archmap.under(path, reach.sources) and bool(arch.modules_of(path)))


def reach_index(texts: Mapping[str, str], arch: archmap.ArchMap, reach: Reach,
                kinds: Mapping[str, anchors.Kind] = anchors.BUILTIN) -> dict[str, frozenset[str]]:
    """{test file: the modules it reaches} for the indexed test files among `texts` (path -> text at head, sources
    included): `reach`'s literal and name rules, pure.

    tags: test index, reach, test file, module, literal, regex, names, holders, map, dependency, impact, affected tests, pure, skip
    """
    lit, skip, names = (re.compile(p) if p else None for p in (reach.literal, reach.skip, reach.names))
    holders: dict[str, set[str]] = {}
    for path, text in texts.items():
        mods = arch.modules_of(path) if indexed(path, arch, reach, kinds)[1] else ()
        for v in set(lit.findall(text)) if mods else ():
            if not (skip and skip.search(v)):
                holders.setdefault(v, set()).update(mods)
    out = {}
    for path, text in texts.items():
        if not indexed(path, arch, reach, kinds)[0]:
            continue
        mods = {m for v in (set(lit.findall(text)) if lit else ()) for m in holders.get(v, ())}
        for hit in names.finditer(text) if names else ():
            name = next((g for g in hit.groups() if g), hit.group(0))
            mods.update(next(({n} for n in (name, name.replace("_", "-")) if n in arch.modules), ()))
        out[path] = frozenset(mods)
    return out


def select(changes: Sequence[Changed], arch: archmap.ArchMap, before: Mapping[str, Row], now: Mapping[str, Row],
           own: Iterable[str], held: Iterable[str], settings: Settings, full_why: Sequence[str] = (),
           pins: Iterable[str] = (), proof: Callable[[Row], Iterable[str]] = lambda r: r.acceptance,
           reach: Mapping[str, frozenset[str]] = MappingProxyType({}), full_tests: Iterable[str] = ()) -> Affected:
    """The rules over one change, pure: `full_why`, `pins`, `reach` (reach_index) and `full_tests` (the setting's
    files at head) are the settings' git-read findings, `proof` a row's ids (acceptance and property).
    tags: select, rules, rows, closure, modules, nodes, tiers, held, newly, pure"""
    own, held = tuple(own), tuple(held)
    unknown = sorted({*own, *held} - now.keys())
    if unknown:
        raise AffectedError(f"rows not in the FUNCTIONS table at head: {', '.join(unknown)}")
    touched, full, tests, paths = set(), list(full_why), [], {c.path for c in changes}
    for c in changes:
        hit, test = arch.modules_of(c.path), anchors.is_test(c.path, settings.kinds)
        touched |= hit
        if not hit and settings.full_on_outside and c.path != settings.functions \
                and not (c.path.startswith("spec/") and c.path.endswith(".md")) \
                and not (test and archmap.under(c.path, settings.isolated)):
            full.append(f"outside every module: {c.path}")
        if archmap.under(c.path, settings.full_on_files):
            full.append(f"full_on_files: {c.path}")
        if c.present and test:
            tests.append(c.path)
    touched |= {now[r].module for r in own} - {""}
    proven = [r for r in now.values() if r.status == PROVEN]
    newly = [r.id for r in proven if before.get(r.id, Row(r.id, "", "", ())).status != PROVEN]
    closure = arch.dependents(touched)
    picks: dict[str, Pick] = {}
    for ids, why in ((own, Pick.OWN), (held, Pick.HELD), (newly, Pick.NEWLY)):
        for rid in ids:
            picks.setdefault(rid, why)
    for r in proven:
        if any(anchors.test_file(n) in paths for n in r.acceptance):
            picks.setdefault(r.id, Pick.DIRECT)
        elif r.module in closure:
            picks.setdefault(r.id, Pick.CLOSURE)
        elif r.module not in arch.modules:
            picks.setdefault(r.id, Pick.UNLISTED)
        elif full:
            picks.setdefault(r.id, Pick.FULL)
    near = touched | {now[r].module for r in newly}
    rows = {rid: picks[rid] for rid in now if rid in picks}
    nodes: dict[str, Pick] = {}
    for rid, why in rows.items():
        r = now[rid]
        for n in proof(r):
            if not (why in TIERED and r.module not in near and archmap.under(anchors.test_file(n), settings.tiers)):
                nodes.setdefault(n, why)
    for t in tests:
        nodes.setdefault(t, Pick.CHANGED_TEST)
    for t in sorted(pins):
        nodes.setdefault(t, Pick.PIN)
    for t, mods in sorted(reach.items()):
        if mods & closure:
            nodes.setdefault(t, Pick.REACH)
        elif full and not archmap.under(t, settings.tiers):
            nodes.setdefault(t, Pick.FULL)
    for t in sorted(full_tests) if full else ():
        nodes.setdefault(t, Pick.FULL)
    mods = frozenset(arch.modules) | closure if full else closure
    reason = ("full: " + "; ".join(full[:3]) + (f" (+{len(full) - 3} more)" if len(full) > 3 else "") if full
              else f"modules: {', '.join(sorted(closure)) or 'none'}")
    return Affected(bool(full), reason, mods, MappingProxyType(rows), MappingProxyType(nodes),
                    code_files(changes, settings.docs))


def select_stems(changes: Sequence[Changed], exists: Callable[[str], bool], dirs: Sequence[str],
                 docs: Sequence[str] = DOCS) -> Affected:
    """units = "stems", pure: in a folder matching a `dirs` glob ("." the root), each changed test file
    <folder>/tests/test_*.py present at head (CHANGED_TEST), then <folder>/tests/test_<stem>.py of each changed
    <folder>/<stem>.py when `exists` (STEM). No rows, no full trigger.
    tags: stems, affected-tests, select, script, test-file, changed-files, harness, selection, pick, units"""
    def folder(path: str) -> str:
        return posixpath.dirname(path) or "."

    def in_dirs(d: str) -> bool:
        return any(fnmatchcase(d, g) for g in dirs)
    nodes: dict[str, Pick] = {}
    for c in sorted(changes, key=lambda c: c.path):
        up = posixpath.dirname(folder(c.path)) or "."
        if c.present and posixpath.basename(folder(c.path)) == "tests" and in_dirs(up) \
                and fnmatchcase(posixpath.basename(c.path), "test_*.py"):
            nodes.setdefault(c.path, Pick.CHANGED_TEST)
    for c in sorted(changes, key=lambda c: c.path):
        if c.path.endswith(".py") and in_dirs(folder(c.path)):
            test = posixpath.join("" if folder(c.path) == "." else folder(c.path), "tests",
                                  f"test_{posixpath.basename(c.path)[:-3]}.py")
            if exists(test):
                nodes.setdefault(test, Pick.STEM)
    return Affected(False, f"stems: {len(nodes)} test files", frozenset(), MappingProxyType({}),
                    MappingProxyType(nodes), code_files(changes, docs))


def worktree_changed(repo, base: str) -> list[Changed]:
    """base to the working tree's changed paths (staged, unstaged and untracked), a rename as its two sides; present
    when the file is on disk.
    tags: worktree, changed, files, git, diff, untracked, staged, base, paths, change"""
    out = anchors.git_checked(repo, "diff", "--name-only", "--no-renames", base).splitlines()
    out += anchors.git_checked(repo, "ls-files", "--others", "--exclude-standard").splitlines()
    return [Changed(p, os.path.isfile(os.path.join(repo, p))) for p in dict.fromkeys(out) if p]


def changed(repo, base: str, head: str, at: anchors.Tree) -> list[Changed]:
    """base..head's changed paths, a rename as its two sides.

    tags: changed files, git diff, name only, base, head, rename, deleted, paths, list, no renames, tree, affected tests
    """
    out = anchors.git_checked(repo, "diff", "--name-only", "--no-renames", base, head).splitlines()
    return [Changed(p, p in at.files) for p in dict.fromkeys(out) if p]


def affected(tree, base: str, head: str, rows: Iterable[str], settings: Settings,
             held: Iterable[str] = ()) -> Affected:
    """What base..head in the repo `tree` can break, read at head (rows, ARCHITECTURE, test files) with base's
    FUNCTIONS for `newly`. `rows`: the subject's own rows (a landing's members); `held`: the held rows the caller
    found ready. A git failure raises anchors.AnchorsGitError, a FUNCTIONS problem fntable.FnTableError.
    units = "stems" selects by select_stems; there `head` None is the working tree (the `land.py test` tool's).
    Tags: affected, select, change, base, head, git, rows, stems, worktree, tests-to-run."""
    if settings.units is Units.STEMS:
        if head is None:
            return select_stems(worktree_changed(tree, base), lambda p: os.path.isfile(os.path.join(tree, p)),
                                settings.stem_dirs, settings.docs)
        at = anchors.Tree(tree, head)
        return select_stems(changed(tree, base, head, at), lambda p: p in at.files, settings.stem_dirs, settings.docs)
    if head is None:
        raise AffectedError("units = \"rows\" selects base..head of commits: pass a head rev")
    at, was = anchors.Tree(tree, head), anchors.Tree(tree, base)
    changes = changed(tree, base, head, at)
    paths = [c.path for c in changes]
    full_why = []
    if settings.full_on_public_api and paths:
        diff = anchors.git_checked(tree, "diff", "-U0", "--no-renames", base, head, "--",
                                   *settings.full_on_public_api)
        full_why += [f"public API: {s}" for s in public_api_change(diff, settings.public_item)[:3]]
    pins = set()
    if settings.pin_dirs and paths:
        pins = {p for p in at.holders(pin_words(paths, settings.pin_roots), settings.pin_dirs)
                if anchors.is_test(p, settings.kinds)}

    def proof(r: Row) -> list[str]:  # the acceptance cell in order, then the property file's ids
        ids = anchors.proof_tests(r.acceptance, anchors.row_property(r.id, r.acceptance, settings.kinds), at.read,
                                  settings.kinds)
        return [*r.acceptance, *sorted(ids - set(r.acceptance))]

    arch = archmap.read(at.read(settings.architecture) or "")
    # one git process for every test file the proofs read and every file the test index reads
    tests = [p for p in sorted(at.files) if anchors.is_test(p, settings.kinds)]
    texts = at.read_all([*tests, *(p for p in sorted(at.files)
                                   if any(indexed(p, arch, settings.reach, settings.kinds)))])
    index = reach_index({p: t for p, t in texts.items() if t is not None}, arch, settings.reach, settings.kinds) \
        if settings.reach.tests else {}
    if settings.reach.tests and paths and not index:
        full_why.append(NO_INDEX)
    return select(changes, arch, rows_of(was.read(settings.functions)), rows_of(at.read(settings.functions)), rows,
                  held, settings, full_why, pins, proof, index,
                  [p for p in tests if archmap.under(p, settings.full_tests)])


def main(argv=None) -> int:
    """`affected.py --base B --head H [--repo R]`: the units base..head can break, by B's overhaul.toml (N82), one
    per line, then Affected.line: `UNITS n` or `NO_UNITS pass: ...` (exit 0), `UNCOVERED refused: ...` (exit 1);
    `AFFECTED ERROR <why>` (exit 2). The push door's selector.
    tags: cli, select, affected, door, push, units, base, head, n81, stems"""
    ap = argparse.ArgumentParser(prog="affected.py", description=main.__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    a = ap.parse_args(argv)
    try:
        got = affected(a.repo, a.base, a.head, (), settings_at(a.repo, a.base))
    except (AffectedError, anchors.AnchorsGitError, anchors.JudgeConfigError, fntable.FnTableError, OSError) as e:
        print(f"AFFECTED ERROR {e}")
        return 2
    print(*got.nodes, got.line(), sep="\n")
    return 1 if got.cover is Cover.UNCOVERED else 0


if __name__ == "__main__":
    sys.exit(main())
