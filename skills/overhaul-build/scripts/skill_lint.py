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
    module that line names is missing from the skills folder (the line is printed).
ALLOW holds path-finders still to delete, keyed by (file, exact expression) (N40); it only shrinks, and an entry
that matches nothing fails.
  py -3 skill_lint.py --code <skills folder>   exit 1 on any finding
"""
from __future__ import annotations

import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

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
EXPR_KINDS = ("path-write", "join")  # the findings whose text is the expression itself
# (path, exact expression) not yet rewritten (N40): each entry absorbs one finding, so a second write in the same
# file, even the same expression again, fails. Only shrinks.
ALLOW: frozenset[tuple[str, str]] = frozenset({
    ("overhaul-build/scripts/tests/test_codewatch.py", "sys.path.insert(0, str(self.dir))"),  # its planted module folder
})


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
    kind: str  # parse | path-write | join | requires | partial-install | stale-allow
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


def _code_findings(path: Path, rel: tuple[str, ...]) -> tuple[list[Finding], set[str]]:
    """(path-write and join findings, top-level module names imported) of one file."""
    name = "/".join(rel)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError) as e:
        return [Finding(name, getattr(e, "lineno", 0) or 0, "parse", str(e))], set()
    paths, up, out, imported = _Paths(tree, rel), {}, [], set()
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            up[child] = node
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            imported.add(node.module.split(".")[0])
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
    return out, imported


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
            got, names = _code_findings(f, rel)
            found += got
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


def main():
    if sys.argv[1:2] == ["--code"]:
        bad = [str(f) for f in keep_check(Path(sys.argv[2]))]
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
