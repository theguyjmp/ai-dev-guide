"""skill_lint.py: keeps overhaul skills from accreting rules kept by memory (R7).
Fails when, in SKILL.md:
  - a rule bullet ("- " line under a "## " section other than Why/Changelog) names no mechanism: `[by <script, hook,
    lint or check>]`;
  - an incident date note ("owner 2026-", "(2026-") appears: incidents go to CHANGELOG.md;
  - the file is over 200 lines.
  py -3 skill_lint.py <skill dir>...   exit 1 on any breach

The keep-check (`keep_check`, skill-shared-code rulings 1-3) reads code, not prose, over a skills folder laid out by
check_skills.py. Shared engine code lives in overhaul-build/scripts and is reached by ONE bootstrap, two lines per
file (testcheck.py's docstring shows them), inline or through a module-level name bound to the path:

  sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # parents[3] from tests/

It fails on:
  - a sys.path write of anything but the bootstrap or a folder of the file's own skill built from `__file__` alone
    (parent, parents[k], dirname, resolve, abspath), a variable included;
  - a Path or os.path join whose literal parts name overhaul-build, unless it is the bootstrap's path;
  - code importing a shared module its SKILL.md `Requires:` line does not list, and a partial install: a skill or
    module that line names is missing from the skills folder (the line is printed);
  - direction (M3b): code in overhaul-build/ that imports anything but the stdlib or a file of overhaul-build/ itself,
    decided by resolution, never by a list of names (fleet-train and the engine both hold remote.py and dash.py);
    only the installed packages in THIRD_PARTY are named.
    importlib.import_module, __import__, spec_from_file_location, SourceFileLoader and runpy count as imports; a load
    whose target is not a literal name or a path built from `__file__` alone is refused as unresolvable.
ALLOW holds path-finders still to delete, keyed by (file, exact expression) (N40); it only shrinks, and an entry
that matches nothing fails.

The dep-walk check (`dep_walks`, parallel-build-core section 3, PB4) refuses, outside stack.py (the one dep-state
owner), any `for` statement, comprehension, generator or `any`/`all` whose iterable is a row's dep list: an attribute,
key or call named `deps`, `blocking`, `needs`, `_deps`, `row_deps` or `parse_deps` (also `.get("deps")`), that inside list/sorted/set and the like, or a
local bound (`=`, `:=`) to one in the same or an enclosing function, whatever its test. DEP_ALLOW lists each walk that
reads no dep state, keyed by (file, exact walk) with its reason; it only shrinks. The harness runs it over its own tree.
A value derived from such a list through any call chain (split, strip, a helper, a comprehension) counts, as does a
local bound to one; len/any/sum and the like end the chain. Not seen: a dep list passed in as a parameter or kept in an
attribute or container.

The status-write check (`status_writes`, parallel-build-core section 2, PB18) refuses a fntable.set_cell of the status
column (or of a column that is not a literal) outside stack.mark, the one status writer. STATUS_ALLOW lists the
writers still to move onto it, keyed by (file, function) with the step that moves each; it only shrinks.
  py -3 skill_lint.py --code <skills folder>   exit 1 on any finding (every check)
"""
from __future__ import annotations

import ast
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

MECH = re.compile(r"\[by [^\]]+\]")
DATE = re.compile(r"owner 20\d\d-|\(20\d\d-\d\d-\d\d")


def lint(skill_dir):
    path = os.path.join(skill_dir, "SKILL.md")
    lines = open(path, encoding="utf-8").read().splitlines()
    bad, section = [], ""
    if len(lines) > 200:
        bad.append(f"{path}: {len(lines)} lines > 200")
    for i, line in enumerate(lines, 1):
        if line.startswith("## "):
            section = line[3:].strip().lower()
        if DATE.search(line):
            bad.append(f"{path}:{i}: incident note in SKILL.md; move it to CHANGELOG.md")
        if section.startswith("rules") and line.startswith("- ") and not MECH.search(line):
            bad.append(f"{path}:{i}: rule names no mechanism [by ...]")
    return bad


SHARED = "overhaul-build"  # the one home of code more than one skill needs (ruling 1)
BOOT = (SHARED, "scripts")  # the bootstrap's target, relative to the skills folder
REQUIRES = re.compile(r"^Requires:.*$", re.M)
REQ_SKILL = re.compile(r"\bthe ([\w-]+) skill\b")
REQ_MODULE = re.compile(r"`(\w+)\.py`")
LOADERS = {"import_module": 0, "__import__": 0, "run_module": 0, "run_path": 0, "spec_from_file_location": 1,
           "SourceFileLoader": 1, "load_source": 1}  # call name -> index of the argument naming what is loaded
NAMED = ("import_module", "__import__", "run_module")  # loaders whose argument is a module name, not a path
# Third-party packages the engine may import (each guarded by an ImportError fallback): installed, never a file of
# another skill or the harness. Decided by name because an installed package has no file in the skills folder.
# This is the ONE declaration of the engine's third-party imports (no requirements file or pyproject exists here).
THIRD_PARTY = frozenset({"psutil", "pytest"})
EXPR_KINDS = ("path-write", "join", "direction")  # the findings whose text is the expression itself
# (path, exact expression) not yet rewritten (N40): each entry absorbs one finding, so a second write in the same
# file, even the same expression again, fails. Only shrinks.
ALLOW: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True)
class Requires:
    """A skill's SKILL.md requirements line: the skills it needs beside it and the shared modules it imports."""
    line: str  # "" when the skill has none
    skills: tuple[str, ...]
    modules: tuple[str, ...]  # stems of files in overhaul-build/scripts


def requires(skill_dir: Path) -> Requires:
    """The one reader of a SKILL.md `Requires:` line."""
    md = Path(skill_dir) / "SKILL.md"
    m = REQUIRES.search(md.read_text(encoding="utf-8")) if md.is_file() else None
    line = m.group(0).strip() if m else ""
    return Requires(line, tuple(dict.fromkeys(REQ_SKILL.findall(line))), tuple(dict.fromkeys(REQ_MODULE.findall(line))))


@dataclass(frozen=True)
class Finding:
    path: str  # relative to the skills folder, posix
    line: int
    kind: str  # parse | path-write | join | direction | requires | partial-install | stale-allow
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.text}"


@dataclass(frozen=True)
class _Loc:
    """A path built from `__file__`: `up` folders above the file, then the literal `parts`."""
    up: int
    parts: tuple[str, ...]

    def parent(self, n: int = 1) -> _Loc:
        cut = min(n, len(self.parts))
        return _Loc(self.up + n - cut, self.parts[:len(self.parts) - cut])


_SAME = {"resolve", "absolute", "abspath", "realpath", "normpath", "str", "Path", "PurePath", "fspath"}


def _call_name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


class _Paths:
    """Evaluates one file's path expressions built from `__file__` alone (module-level names followed)."""

    def __init__(self, tree: ast.Module, rel: tuple[str, ...]):
        self.rel = rel
        self.names: dict[str, ast.expr | None] = {}
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(t, ast.Name):
                        self.names[t.id] = node.value if t.id not in self.names else None  # bound twice: unknown

    def loc(self, e: ast.expr | None, depth: int = 0) -> _Loc | None:
        if e is None or depth > 20:
            return None
        if isinstance(e, ast.Name):
            return _Loc(0, ()) if e.id == "__file__" else self.loc(self.names.get(e.id), depth + 1)
        if isinstance(e, ast.Attribute) and e.attr == "parent":
            inner = self.loc(e.value, depth + 1)
            return inner.parent() if inner else None
        if isinstance(e, ast.Subscript) and isinstance(e.value, ast.Attribute) and e.value.attr == "parents":
            k, inner = e.slice, self.loc(e.value.value, depth + 1)
            return inner.parent(k.value + 1) if inner and isinstance(k, ast.Constant) and isinstance(k.value, int) else None
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Div):
            inner = self.loc(e.left, depth + 1)
            lit = e.right.value if isinstance(e.right, ast.Constant) and isinstance(e.right.value, str) else None
            return _Loc(inner.up, inner.parts + tuple(lit.split("/"))) if inner and lit else None
        if isinstance(e, ast.Call):
            f = _call_name(e)
            if f in ("resolve", "absolute") and isinstance(e.func, ast.Attribute):
                return self.loc(e.func.value, depth + 1)
            if f in _SAME and len(e.args) == 1:
                return self.loc(e.args[0], depth + 1)
            if f == "dirname" and len(e.args) == 1:
                inner = self.loc(e.args[0], depth + 1)
                return inner.parent() if inner else None
            if f == "join" and e.args and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in e.args[1:]):
                inner = self.loc(e.args[0], depth + 1)
                return _Loc(inner.up, inner.parts + tuple(a.value for a in e.args[1:])) if inner else None
        return None

    def where(self, e: ast.expr | None) -> tuple[str, ...] | None:
        """The folder e names, relative to the skills folder; None when it is not built from `__file__` alone."""
        loc = self.loc(e)
        if loc is None or loc.up > len(self.rel):
            return None
        return self.rel[:len(self.rel) - loc.up] + loc.parts


def _kept(at: tuple[str, ...] | None, rel: tuple[str, ...]) -> bool:
    """The bootstrap's path, or a place inside the file's own skill: never another way to the shared code."""
    return at == BOOT or bool(at) and at[0] == rel[0] and (rel[0] == SHARED or SHARED not in at)


def _join_root(node: ast.AST, up: dict) -> ast.AST | None:
    """The whole path expression a literal naming overhaul-build is part of; None when it is in no path join."""
    parent, top = up.get(node), None
    while isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Div):
        top, parent = parent, up.get(parent)
    if top is not None:
        return top
    call = up.get(node)
    if isinstance(call, ast.Call) and node in call.args and _call_name(call) in ("join", "Path", "PurePath"):
        return call
    return None


@dataclass(frozen=True)
class _Load:
    """One import in a file: `top` the top-level module it names, or `at` the path it loads, or neither: unresolvable."""
    line: int
    text: str
    top: str | None = None
    at: tuple[str, ...] | None = None


def _load_of(node: ast.Call, paths: _Paths) -> _Load | None:
    """The _Load of an importlib-style call; None when the call loads nothing."""
    name = _call_name(node)
    if name not in LOADERS:
        return None
    arg = node.args[LOADERS[name]] if len(node.args) > LOADERS[name] else None
    if name in NAMED:
        lit = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
        if lit is not None and lit.startswith("."):
            return None  # relative to the file's own package
        return _Load(node.lineno, ast.unparse(node), top=lit.split(".")[0] if lit else None)
    return _Load(node.lineno, ast.unparse(node), at=paths.where(arg) if arg is not None else None)


def _code_findings(path: Path, rel: tuple[str, ...]) -> tuple[list[Finding], set[str], list[_Load]]:
    """(path-write and join findings, top-level module names imported, every import with its line) of one file."""
    name = "/".join(rel)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError) as e:
        return [Finding(name, getattr(e, "lineno", 0) or 0, "parse", str(e))], set(), []
    paths, up, out, imported, loads = _Paths(tree, rel), {}, [], set(), []
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            up[child] = node
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
            loads += [_Load(node.lineno, ast.unparse(node), top=a.name.split(".")[0]) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            imported.add(node.module.split(".")[0])
            loads.append(_Load(node.lineno, ast.unparse(node), top=node.module.split(".")[0]))
        elif isinstance(node, ast.Call) and (load := _load_of(node, paths)) is not None:
            loads.append(load)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("append", "insert", "extend") and ast.unparse(node.func.value) == "sys.path":
            at = paths.where(node.args[-1]) if node.args and node.func.attr != "extend" else None
            if not _kept(at, rel):
                out.append(Finding(name, node.lineno, "path-write", ast.unparse(node)))
        elif isinstance(node, (ast.Assign, ast.AugAssign)) and any(
                ast.unparse(t).startswith("sys.path") for t in (node.targets if isinstance(node, ast.Assign) else [node.target])):
            out.append(Finding(name, node.lineno, "path-write", ast.unparse(node)))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and SHARED in node.value:
            root = _join_root(node, up)
            if root is not None and not _kept(paths.where(root), rel):
                out.append(Finding(name, node.lineno, "join", ast.unparse(root)))
    return out, imported, loads


def _direction(loads: list[_Load], name: str, own: set[str], root: Path) -> list[Finding]:
    """The engine's imports that leave overhaul-build/: each must resolve to the stdlib or a file of the engine."""
    out = []
    for ld in loads:
        if ld.top is not None:
            ok = ld.top in sys.stdlib_module_names or ld.top in own or ld.top in THIRD_PARTY
        else:
            ok = ld.at is not None and ld.at[:1] == (SHARED,) and root.joinpath(*ld.at).exists()
        if not ok:
            out.append(Finding(name, ld.line, "direction", ld.text))
    return out


def keep_check(root: Path) -> list[Finding]:
    """Every keep-check finding over the skills folder root, ALLOW applied (a stale entry is itself a finding)."""
    root = Path(root)
    shared = {p.stem for p in (root / SHARED / "scripts").glob("*.py")}
    found: list[Finding] = []
    for skill in sorted(p.parent for p in root.glob("*/SKILL.md")):
        files = sorted(f for f in skill.rglob("*.py") if "__pycache__" not in f.parts)
        own, first = {f.stem for f in files}, {}
        for f in files:
            rel = f.relative_to(root).parts
            got, names, loads = _code_findings(f, rel)
            found += got
            if skill.name == SHARED:
                found += _direction(loads, "/".join(rel), own | {d.name for d in skill.rglob("*") if d.is_dir()}, root)
            for n in names:
                first.setdefault(n, "/".join(rel))
        if skill.name == SHARED:
            continue
        req = requires(skill)
        for mod in sorted((set(first) & shared) - own - set(req.modules)):
            found.append(Finding(first[mod], 0, "requires",
                                 f"imports {SHARED}'s `{mod}.py`; {skill.name}/SKILL.md's Requires: line does not list it"))
        if req.modules and SHARED not in req.skills:
            found.append(Finding(f"{skill.name}/SKILL.md", 0, "requires", f"Requires: lists shared modules, not the {SHARED} skill"))
        missing = [s for s in req.skills if not (root / s / "SKILL.md").is_file()] + [
            f"{m}.py" for m in req.modules if m not in shared]
        if missing:
            found.append(Finding(f"{skill.name}/SKILL.md", 0, "partial-install", f"missing {', '.join(missing)}; {req.line}"))
    unused, kept = set(ALLOW), []
    for f in found:
        if f.kind in EXPR_KINDS and (f.path, f.text) in unused:
            unused.discard((f.path, f.text))
        else:
            kept.append(f)
    return kept + [Finding(p, 0, "stale-allow", f"ALLOW entry ({p}, {e}) matches nothing: delete it") for p, e in sorted(unused)]


DEP_NAMES = frozenset({"deps", "blocking", "needs", "_deps", "row_deps", "parse_deps"})  # a row's dep list: attribute, key or call
DEP_WRAPS = frozenset({"list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "enumerate", "fromkeys"})
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
DEP_OWNER = f"{SHARED}/scripts/stack.py"  # the one dep-state owner (PB4): it alone walks a dep list for its state
WALK_CALLS = ("any", "all")
# (file, exact walk) -> why it reads no dep state. Each entry absorbs one walk; an adapter step deletes its entries.
_FT, _OB = "fleet-train/scripts", f"{SHARED}/scripts"
_UI_VERB = ("((e := entry_match.parse_entry(by_id[d]['entry'])).prefix in ('cli', 'http') and (not e.implied) "
            "for d in row_deps(r) if d in by_id)")
DEP_ALLOW: Mapping[tuple[str, str], str] = MappingProxyType({
    (f"{_FT}/harness.py", "for d in r['deps']"): "blockers: the reverse index of the rows each row unblocks",
    (f"{_FT}/harness.py", "(1 for d in rows[i]['deps'] if d in queued)"):
        "ready_rows' rank: counts queued deps, admits no row",
    (f"{_FT}/task_loader.py", "(d in plan.gate_packets for d in fp.deps)"):
        "a cloud task's footprint over delivered packets (M6-task_loader)",
    (f"{_FT}/task_loader.py", "(d for d in fp.deps if d not in done)"):
        "a cloud task's footprint over done tasks (M6-task_loader)",
    (f"{_OB}/check_cycles.py", "for (dep, n) in mod['deps']"): "a module's Depends on: list, not a row's deps",
    (f"{_OB}/check_cycles.py", "{d for d, _ in v['deps'] if d in mods and d != m}"):
        "a module's Depends on: list, not a row's deps",
    (f"{_OB}/check_cycles.py", "for cyc in cycles(allowed)"):
        "the cycles of a module graph built from Depends on: lists, not a row's deps",
    (f"{_OB}/plan_validate.py", "for cyc in find_cycles({k: v['deps'] or [] for k, v in mods.items()})"):
        "the cycles of a module graph built from Depends on: lists, not a row's deps",
    (f"{_OB}/drive.py", "for d in f.blocking"):
        "waiters: the reverse index of the rows a dep unblocks (its proven read is RS1's)",
    (f"{_OB}/drive.py", "[d for d in f.deps if d in self.deferred]"):
        "plan_problem: a deferred dep is a plan error, not a state",
    (f"{_OB}/drive.py", "[d for d in f.deps if d not in self.fns]"):
        "plan_problem: an unknown dep is a plan error, not a state",
    (f"{_OB}/plan_validate.py", "for d in m['deps']"):
        "the ARCHITECTURE module graph's structure check, not a row's deps",
    (f"{_OB}/plan_validate.py", _UI_VERB):
        "check_ui_verb: a ui row's deps include a verb row, a plan check, not a state",
})


DEP_CUTS = frozenset({"len", "any", "all", "sum", "min", "max", "bool", "int", "float", "str", "repr", "isinstance",
                       "dep_faults", "well_formed", "chain_depth"})  # + the owner's answers that are no dep list


def _dep_list(node: ast.AST | None, local: frozenset[str] | set[str] = frozenset()) -> bool:
    """Is node derived from a row's dep list: a dep-named attribute, key or call anywhere in it, or a local bound to
    such a value, through any call chain (split, strip, a helper, a comprehension). A reducer (len, any, sum...) ends it."""
    if node is None or isinstance(node, ast.Lambda):
        return False
    if isinstance(node, ast.Name):
        return node.id in local
    if isinstance(node, ast.Attribute) and node.attr in DEP_NAMES:
        return True
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value in DEP_NAMES:
        return True
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name in DEP_NAMES or name == "get" and node.args and isinstance(node.args[0], ast.Constant) \
                and node.args[0].value == "deps":
            return True
        if name in DEP_CUTS:
            return False
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):  # a filter adds no value
        parts = [g.iter for g in node.generators] + ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])
        return any(_dep_list(c, local) for c in parts)
    return any(_dep_list(c, local) for c in ast.iter_child_nodes(node))


def _own_nodes(scope: ast.AST):
    """The nodes of one scope, nested function and class bodies left to their own pass (each node once)."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, _SCOPES):
            todo.extend(ast.iter_child_nodes(n))


def _binds(n: ast.AST):
    """(name, value) of a plain binding: `x = v` (each Name target), `x: T = v`, `(x := v)`."""
    if isinstance(n, ast.Assign):
        yield from ((t.id, n.value) for t in n.targets if isinstance(t, ast.Name))
    elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and isinstance(n.target, ast.Name) and n.value is not None:
        yield n.target.id, n.value


def _walks(scope: ast.AST, outer: frozenset[str] = frozenset()):
    """(line, exact text) of each walk over a dep list in scope and the scopes inside it: a `for` header, a
    comprehension or generator whole, or an any/all call over the list itself (directly or through map/filter). A
    local bound to a dep list counts as one, here and in the functions nested here."""
    nodes = list(_own_nodes(scope))
    local, grew = set(outer), True
    while grew:  # to a fixed point: `mine = ds` after `ds = row.deps`, in any order
        grew = False
        for name, value in (b for n in nodes for b in _binds(n)):
            if name not in local and _dep_list(value, local):
                local.add(name)
                grew = True
    for n in sorted(nodes, key=lambda x: (getattr(x, "lineno", 0), getattr(x, "col_offset", 0))):
        if isinstance(n, (ast.For, ast.AsyncFor)) and _dep_list(n.iter, local):
            yield n.lineno, f"for {ast.unparse(n.target)} in {ast.unparse(n.iter)}"
        elif isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)) \
                and any(_dep_list(g.iter, local) for g in n.generators):
            yield n.lineno, ast.unparse(n)
        elif isinstance(n, ast.Call) and _call_name(n) in WALK_CALLS and n.args and not isinstance(
                n.args[0], (ast.ListComp, ast.SetComp, ast.GeneratorExp)) and (  # a comprehension is walked once, above
                _dep_list(n.args[0], local) or isinstance(n.args[0], ast.Call)
                and _call_name(n.args[0]) in ("map", "filter") and any(_dep_list(a, local) for a in n.args[0].args)):
            yield n.lineno, ast.unparse(n)
        if isinstance(n, _SCOPES):
            yield from _walks(n, frozenset(local))


def dep_walks(root: Path, allow: Mapping[tuple[str, str], str] = DEP_ALLOW, owner: str = DEP_OWNER) -> list[Finding]:
    """Every walk over a row's dep list in the .py files under root, outside `owner`, `allow` applied (a stale entry
    is itself a finding). The skill passes its skills folder; the harness its tree and its own list."""
    root, found, unused = Path(root), [], set(allow)
    for f in sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts):
        rel = f.relative_to(root).as_posix()
        if rel == owner:
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError) as e:
            found.append(Finding(rel, 0, "parse", str(e)))
            continue
        for line, text in _walks(tree):
            if (rel, text) in unused:
                unused.discard((rel, text))
            else:
                found.append(Finding(rel, line, "dep-walk", f"{text}: a row's dep list is walked through stack.py"))
    return found + [Finding(p, 0, "stale-allow", f"DEP_ALLOW entry ({p}, {e}) matches nothing: delete it")
                    for p, e in sorted(unused)]


STATUS_OWNER = (f"{SHARED}/scripts/stack.py", "mark")  # the one status writer (parallel-build-core section 2, PB18)
# (file, function) -> the step that moves its status set_cell onto stack.mark. Each entry absorbs that function's
# writes; it only shrinks.
STATUS_ALLOW: Mapping[tuple[str, str], str] = MappingProxyType({
    (f"{_OB}/land.py", "set_status"): "land's cell writer: PB18-2 moves apply_outcome onto stack.mark and deletes it",
    (f"{_FT}/harness.py", "mark_proven"): "fleet-train's proven writer: PB18v moves finish_spec onto stack.mark",
})


def _set_cells(tree: ast.AST):
    """(line, enclosing function, text) of each fntable.set_cell use that may write a status cell, in source order: a
    call whose column is `status` or not a literal, and any other reference (an alias import, a value taken) since its
    calls are out of sight; a use outside any function has the function ''."""
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}

    def visit(node, fn):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, ast.Call) and _call_name(n) == "set_cell":
                col = n.args[2] if len(n.args) > 2 else next((k.value for k in n.keywords if k.arg == "name"), None)
                if not (isinstance(col, ast.Constant) and col.value != "status"):
                    yield n.lineno, fn, ast.unparse(n)
            elif id(n) not in called and (getattr(n, "attr", None) == "set_cell" or isinstance(n, ast.Name)
                                          and n.id == "set_cell") or isinstance(n, ast.alias) and n.name == "set_cell" \
                    and n.asname not in (None, "set_cell"):
                yield getattr(n, "lineno", getattr(node, "lineno", 0)), fn, ast.unparse(n)
            yield from visit(n, n.name if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn)
    yield from visit(tree, "")


def status_writes(root: Path, allow: Mapping[tuple[str, str], str] = STATUS_ALLOW,
                  owner: tuple[str, str] = STATUS_OWNER) -> list[Finding]:
    """Every status set_cell in the .py files under root outside `owner`'s function, `allow` applied (a stale entry is
    itself a finding). Tests build their fixtures as they need and are not read. Not seen: set_cell reached under
    another name, or a cell rewritten by other means."""
    root, found, unused = Path(root), [], set(allow)
    for f in sorted(p for p in root.rglob("*.py") if not {"__pycache__", "tests"} & set(p.relative_to(root).parts)):
        rel = f.relative_to(root).as_posix()
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError) as e:
            found.append(Finding(rel, 0, "parse", str(e)))
            continue
        for line, fn, text in _set_cells(tree):
            if (rel, fn) == owner:
                continue
            if (rel, fn) in allow:
                unused.discard((rel, fn))
            else:
                found.append(Finding(rel, line, "status-write", f"{text}: a status cell is written through stack.mark"))
    return found + [Finding(p, 0, "stale-allow", f"STATUS_ALLOW entry ({p}, {e}) matches nothing: delete it")
                    for p, e in sorted(unused)]


# The row-state checks (parallel-build-core section 2, RS1): the FUNCTIONS cell is the one store of a row's state.
# A state.json `functions` record holds drive's stage only, read through stack.stage_of; a `proven` or `held` given
# to a `status` key or keyword is written by stack.mark alone. Test and legacy trees are not product code.
STATE_OWNERS = {f"{SHARED}/scripts/stack.py": frozenset({"stage_of", "mark"})}
ROW_STATES = frozenset({"proven", "held"})
_SKIP_DIRS = frozenset({"tests", "legacy", "__pycache__"})
# (file, exact expression) -> why it is no row-state write; it only shrinks (RS1 or M5g, whichever lands second).
STATE_ALLOW: Mapping[tuple[str, str], str] = MappingProxyType({
    (f"{SHARED}/scripts/drive.py", "{'status': 'proven' if r in proven else '', 'module': g.module}"):
        "proven_footprint's local projection for land.footprint_rows; M5g deletes it",
})


def _is_fns_map(e: ast.AST, maps: set[str]) -> bool:
    """A state.json `functions` map: x["functions"], x.get("functions"[, d]), (that or d), or a local bound to one."""
    if isinstance(e, ast.Name):
        return e.id in maps
    if isinstance(e, ast.BoolOp):
        return _is_fns_map(e.values[0], maps)
    if isinstance(e, ast.Subscript):
        return isinstance(e.slice, ast.Constant) and e.slice.value == "functions"
    return isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get" and bool(e.args) \
        and isinstance(e.args[0], ast.Constant) and e.args[0].value == "functions"


def _is_record(e: ast.AST, maps: set[str], recs: set[str]) -> bool:
    """One row's record: recs[k], recs.get(k[, d]), recs.setdefault(k, d), (that or d), or a local bound to one."""
    if isinstance(e, ast.Name):
        return e.id in recs
    if isinstance(e, ast.BoolOp):
        return _is_record(e.values[0], maps, recs)
    if isinstance(e, ast.Subscript):
        return _is_fns_map(e.value, maps)
    return isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and \
        e.func.attr in ("get", "setdefault") and _is_fns_map(e.func.value, maps) and not _is_fns_map(e, maps)


def _iter_binds(target: ast.AST, it: ast.AST, maps: set[str], recs: set[str]):
    """(name, kind) a loop or comprehension target takes from a functions map: values() and items()' second."""
    if not (isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and _is_fns_map(it.func.value, maps)):
        return
    if it.func.attr == "values" and isinstance(target, ast.Name):
        yield target.id, "rec"
    elif it.func.attr == "items" and isinstance(target, ast.Tuple) and isinstance(target.elts[1], ast.Name):
        yield target.elts[1].id, "rec"


def _state_binds(nodes, maps: set[str], recs: set[str]):
    for n in nodes:
        for name, value in _binds(n):
            yield name, "map" if _is_fns_map(value, maps) else "rec" if _is_record(value, maps, recs) else ""
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Tuple) and isinstance(n.value, ast.Tuple):
            for t, v in zip(n.targets[0].elts, n.value.elts):
                if isinstance(t, ast.Name):
                    yield t.id, "map" if _is_fns_map(v, maps) else "rec" if _is_record(v, maps, recs) else ""
        gens = n.generators if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)) else \
            [n] if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)) else []
        for g in gens:
            yield from _iter_binds(g.target, g.iter, maps, recs)


def _status_read(n: ast.AST, maps: set[str], recs: set[str]) -> bool:
    if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
        return isinstance(n.slice, ast.Constant) and n.slice.value == "status" and _is_record(n.value, maps, recs)
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and bool(n.args) \
        and isinstance(n.args[0], ast.Constant) and n.args[0].value == "status" and _is_record(n.func.value, maps, recs)


def _row_state(v: ast.AST | None) -> bool:
    """A `proven` or `held` value: the literal, a PROVEN/HELD name (land.PROVEN, land_mod.HELD), or either arm."""
    if isinstance(v, ast.IfExp):
        return _row_state(v.body) or _row_state(v.orelse)
    if isinstance(v, ast.Constant):
        return v.value in ROW_STATES
    name = v.attr if isinstance(v, ast.Attribute) else v.id if isinstance(v, ast.Name) else ""
    return name in ("PROVEN", "HELD")


def _status_writes(n: ast.AST):
    if isinstance(n, ast.Dict):
        yield from (v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value == "status")
    elif isinstance(n, ast.Call):
        yield from (k.value for k in n.keywords if k.arg == "status")
    elif isinstance(n, ast.Assign):
        yield from (n.value for t in n.targets if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                    and t.slice.value == "status")


def _state_findings(scope: ast.AST, rel: str, owned: frozenset[str], outer=(frozenset(), frozenset())):
    nodes = list(_own_nodes(scope))
    maps, recs, grew = set(outer[0]), set(outer[1]), True
    while grew:  # to a fixed point, as _walks: a local bound to a map or record, in any order
        grew = False
        for name, kind in _state_binds(nodes, maps, recs):
            into = maps if kind == "map" else recs if kind == "rec" else None
            if into is not None and name not in into:
                into.add(name)
                grew = True
    mine = getattr(scope, "name", "") in owned
    for n in sorted(nodes, key=lambda x: (getattr(x, "lineno", 0), getattr(x, "col_offset", 0))):
        if not mine and _status_read(n, maps, recs):
            yield Finding(rel, n.lineno, "record-read", f"{ast.unparse(n)}: a row's record is read through stack.stage_of")
        for v in () if mine else _status_writes(n):
            if _row_state(v):
                yield Finding(rel, n.lineno, "state-write", f"{ast.unparse(n)}: a row's state is written by stack.mark")
        if isinstance(n, _SCOPES):
            yield from _state_findings(n, rel, owned, (frozenset(maps), frozenset(recs)))


def row_state(root: Path, allow: Mapping[tuple[str, str], str] = STATE_ALLOW,
              owners: Mapping[str, frozenset[str]] = STATE_OWNERS) -> list[Finding]:
    """Every read of a state.json record's `status` outside stack.stage_of, and every `proven`/`held` given to a
    `status` key or keyword outside stack.mark, in the .py files under root (test and legacy trees skipped); `allow`
    by (file, exact expression), a stale entry itself a finding. Followed through locals (=, :=, tuple targets, for and
    comprehension targets over values()/items()). Not seen: a map passed as a parameter or kept in an attribute."""
    root, found, unused = Path(root), [], set(allow)
    for f in sorted(p for p in root.rglob("*.py") if not _SKIP_DIRS & set(p.relative_to(root).parts[:-1])):
        rel = f.relative_to(root).as_posix()
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError) as e:
            found.append(Finding(rel, 0, "parse", str(e)))
            continue
        for x in _state_findings(tree, rel, owners.get(rel, frozenset())):
            key = (rel, x.text.split(": a row's")[0])
            if x.kind == "state-write" and key in unused:
                unused.discard(key)
            elif not (x.kind == "state-write" and key in allow):
                found.append(x)
    return found + [Finding(p, 0, "stale-allow", f"STATE_ALLOW entry ({p}, {e}) matches nothing: delete it")
                    for p, e in sorted(unused)]


def main():
    if sys.argv[1:2] == ["--code"]:
        root = Path(sys.argv[2])
        bad = [str(f) for f in keep_check(root) + dep_walks(root) + status_writes(root) + row_state(root)]
        for b in bad:
            print("FAIL", b)
        print("PASS" if not bad else f"FAIL {len(bad)}")
        return 1 if bad else 0
    bad = [b for d in sys.argv[1:] for b in lint(d)]
    for b in bad:
        print("FAIL", b)
    print("PASS" if not bad else f"FAIL {len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
