#!/usr/bin/env python3
"""body_check.py: the contracts body rule (references/steps.md "Body rule") and the placeholders it leaves: contracts
add no logic, a stub is the only placeholder, and none is left after the combine.

  py -3 body_check.py --repo R --base BASE [--head HEAD] [--src src]
  py -3 body_check.py --repo R --base contracts --row F01 [--head HEAD]   a row's hand-back
  py -3 body_check.py --repo R --left [--head HEAD]                       the combined tree

Classes every new or changed function body in the BASE..HEAD diff of the source files under --src:
- stub: after a docstring, only a refusal (`raise NotImplementedError(...)`, or a raise or call of `not_built(...)`);
- trivial: `pass`, `...`, `return <name, attribute or constant>`, or `self.<field> = <name or constant>`;
- wiring: only calls whose arguments are names, attributes, constants, or tuples, lists and calls built only of
  those (a command record handed to its registrar; no loop, branch or computation);
- owned: a `# plan-test: <row>::<test fn>` comment on the line above the def, the test fn existing under tests/;
- moved: a body equal to a base function's body at another path;
- anything else is a finding (a loop, a branch, a computation, an I/O call with computed arguments).
Module level code outside defs and classes (a loop, a branch) is a finding too; imports, constants, type aliases,
`if __name__ == "__main__":` blocks and bare calls are not.
Python only: a changed source file in another language exits 2 naming it (fail closed, never a silent pass).
Prints one `FINDING <file>:<line> <fn>: <why>` per finding, then `BODY OK <counts>` (exit 0) or `BODY FAIL <n>` (1).

Waits (references/steps.md "Placeholders"): a row coded against another row's stub commits `.waits/<row>.json`:
  {"waits": [{"row": "F02", "file": "src/x.py", "symbol": "parse", "tests": ["test_f01_adds"]}]}
A stub's owner is the row its refusal names, else the FUNCTIONS row whose files cell lists its file.
--row: none of the row's own stubs is left, and each wait names a stub of that owner at --base and at least one of
the row's own acceptance tests; `WAITS OK` or `WAITS FAIL` (1).
--left: each stub left is `STUB <file>:<line> <fn> (<owner>)`; each wait is `OPEN` (its stub is left) or `RESOLVED`
(its owner's body is in), then `RERUN <test>` once per test whose waits are all resolved; a red one of those is a
fix-round failure, an open wait is its stub owner's. `LEFT OK` (0) or `LEFT FAIL` (1) while a stub is left.
"""
import argparse
import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the skills' shared code
import fntable  # noqa: E402  the one FUNCTIONS reader

CODE_SUFFIXES = {".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".kt", ".cs", ".cpp", ".c", ".h", ".swift"}
PLAN_TEST = re.compile(r"#\s*plan-test:\s*(\S+)::(\w+)")
SIMPLE = (ast.Name, ast.Attribute, ast.Constant)
WAITS_DIR = ".waits"
SPEC = "spec/FUNCTIONS.md"
WAIT_KEYS = ("row", "file", "symbol", "tests")


def git(repo, *args):
    """stdout of a git command in repo ('' when it fails, e.g. a file absent at a ref).

    tags: git, run, command, show, diff, stdout, subprocess
    """
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    return r.stdout if r.returncode == 0 else ""


def functions(text):
    """{qualified name: (FunctionDef, body dump)} of a Python source text ({} if it does not parse).

    tags: ast, functions, methods, qualified name, body, dump, parse, python
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    out = {}

    def walk(node, prefix):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[prefix + n.name] = (n, ast.dump(ast.Module(body=n.body, type_ignores=[])))
                walk(n, prefix + n.name + ".")
            elif isinstance(n, ast.ClassDef):
                walk(n, prefix + n.name + ".")
    walk(tree, "")
    return out


def _strip_doc(body):
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _named(node, name):
    f = node.func if isinstance(node, ast.Call) else node
    return (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute) and f.attr == name)


def _refusal(stmt):
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        return _named(stmt.exc, "NotImplementedError") or _named(stmt.exc, "not_built")
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and _named(stmt.value, "not_built")


def _plain(node):
    """A name, attribute or constant, or a tuple, list or call built only of those: data, no logic."""
    if isinstance(node, SIMPLE):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_plain(e) for e in node.elts)
    return _simple_call(node)


def _simple_call(node):
    return isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)) and \
        all(_plain(a) for a in node.args) and all(_plain(k.value) for k in node.keywords)


def _trivial(stmt):
    if isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
        return True
    if isinstance(stmt, ast.Return):
        return stmt.value is None or isinstance(stmt.value, SIMPLE)
    return isinstance(stmt, ast.Assign) and isinstance(stmt.value, SIMPLE) and all(
        isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self" for t in stmt.targets)


def _wiring(stmt):
    value = stmt.value if isinstance(stmt, (ast.Expr, ast.Return)) else None
    return value is not None and _simple_call(value)


def classify(fn):
    """'stub', 'trivial', 'wiring' or '' (logic) for one function node.

    tags: classify, body rule, stub, trivial, wiring, logic, refusal, not_built, contracts
    """
    body = _strip_doc(fn.body)
    if not body:
        return "trivial"
    if len(body) == 1 and _refusal(body[0]):
        return "stub"
    if all(_trivial(s) for s in body):
        return "trivial"
    if all(_wiring(s) or _trivial(s) for s in body):
        return "wiring"
    return ""


def why(fn):
    """The first logic statement of a body, in a few words.

    tags: reason, finding, loop, branch, computation, explain
    """
    for node in ast.walk(ast.Module(body=_strip_doc(fn.body), type_ignores=[])):
        if isinstance(node, (ast.For, ast.While, ast.AsyncFor, ast.comprehension)):
            return f"a loop at line {getattr(node, 'lineno', fn.lineno)}"
        if isinstance(node, (ast.If, ast.IfExp, ast.Match, ast.Try)):
            return f"a branch at line {node.lineno}"
        if isinstance(node, (ast.BinOp, ast.BoolOp, ast.Compare)):
            return f"a computation at line {node.lineno}"
    return "a body that is not a stub, trivial or wiring"


def module_findings(text):
    """Module level logic of a source text: [(line, why)].

    tags: module level, top level, loop, branch, logic, finding, main guard
    """
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [(e.lineno or 1, "does not parse")]
    out = []
    for n in tree.body:
        if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) \
                and n.test.left.id == "__name__":
            continue
        if isinstance(n, (ast.For, ast.While, ast.If, ast.Try, ast.With, ast.Match, ast.AsyncFor, ast.AsyncWith)):
            out.append((n.lineno, f"module level {type(n).__name__.lower()}"))
    return out


def owned(repo, lines, fn):
    """Whether the def carries a `# plan-test: <row>::<test>` pointer to a test fn that exists under tests/.

    tags: owned, plan-test, pointer, owner, live logic, test exists, contracts
    """
    above = lines[fn.lineno - 2] if fn.lineno >= 2 else ""
    m = PLAN_TEST.search(above)
    if not m:
        return False
    tests = Path(repo) / "tests"
    return tests.is_dir() and any(f"def {m.group(2)}(" in p.read_text(encoding="utf-8", errors="replace")
                                  for p in tests.rglob("*.py"))


def check(repo, base, head="HEAD", src="src"):
    """(findings [(file, line, fn, why)], counts {class: n}, unsupported [files]) for BASE..HEAD.

    tags: body check, contracts, diff, classify, findings, base, head, python, fail closed
    """
    changed = git(repo, "diff", "--name-only", "--diff-filter=AMR", f"{base}..{head}", "--", src).split()
    unsupported = [f for f in changed if Path(f).suffix in CODE_SUFFIXES]
    py = [f for f in changed if f.endswith(".py")]
    base_bodies = {}
    for f in git(repo, "ls-tree", "-r", "--name-only", base, "--", src).split():
        if f.endswith(".py"):
            base_bodies.update({dump: f for _, dump in functions(git(repo, "show", f"{base}:{f}")).values()})
    findings, counts = [], {}
    for f in py:
        text = git(repo, "show", f"{head}:{f}")
        old = functions(git(repo, "show", f"{base}:{f}"))
        findings += [(f, line, "<module>", w) for line, w in module_findings(text)]
        for name, (fn, dump) in functions(text).items():
            if name in old and old[name][1] == dump:
                continue
            kind = classify(fn) or ("moved" if dump in base_bodies else "") or \
                ("owned" if owned(repo, text.splitlines(), fn) else "")
            if kind:
                counts[kind] = counts.get(kind, 0) + 1
            else:
                findings.append((f, fn.lineno, name, why(fn)))
    return findings, counts, unsupported


@dataclass(frozen=True)
class Stub:
    """A function that still refuses not-built, and the rows that own it (one, when the plan is sound).

    tags: stub, placeholder, not built, refusal, owner row, file, line, symbol
    """
    file: str
    line: int
    symbol: str
    owners: tuple


@dataclass(frozen=True)
class Wait:
    """One placeholder a coded row waits on: whose stub, where, and the waiting row's tests red until it lands.

    tags: wait, placeholder, waiting row, owner row, contract symbol, acceptance tests, typed, hand-back
    """
    waiter: str
    row: str
    file: str
    symbol: str
    tests: tuple

    def __str__(self):
        return f"{self.waiter} on {self.row} {self.file}::{self.symbol}"


class WaitError(ValueError):
    """A waits file that does not hold the typed shape: fail closed.

    tags: error, waits file, malformed, schema, fail closed, json
    """


def _refusal_row(fn, rows):
    """The row a refusal names: the first row id in a string of its call ('' when it names none)."""
    for s in (n for n in ast.walk(fn) if isinstance(n, (ast.Raise, ast.Expr)) and _refusal(n)):
        for c in ast.walk(s):
            if isinstance(c, ast.Constant) and isinstance(c.value, str):
                for word in re.findall(r"\w+", c.value):
                    if word in rows:
                        return word
    return ""


def _is_stub(fn):
    """Still refuses: a stub body, or any not_built refusal inside; an abstract method is no placeholder."""
    if any(_named(d, "abstractmethod") for d in fn.decorator_list):
        return False
    own = [n for n in ast.walk(fn) if isinstance(n, (ast.Raise, ast.Expr)) and _refusal(n)]
    return classify(fn) == "stub" or any(_named(n.exc if isinstance(n, ast.Raise) else n.value, "not_built") for n in own)


def _row_cells(repo, ref):
    """{row: (its files cell, its whole row's text)} of the FUNCTIONS table at ref."""
    rows = fntable.read(git(repo, "show", f"{ref}:{SPEC}")).require().rows
    return {r.id: (r.cell("files"), " ".join(c.text for c in r.cells.values())) for r in rows}


def _paths(cell):
    return set(re.findall(r"[\w./-]+", cell))


def stubs(repo, ref="HEAD", src="src"):
    """([Stub], unsupported [files]) of every function under src at ref that still refuses not-built.

    tags: stubs left, placeholder, not built, owner, functions table, combined tree, fail closed, python
    """
    files = git(repo, "ls-tree", "-r", "--name-only", ref, "--", src).split("\n")
    cells, out = _row_cells(repo, ref), []
    for f in (f for f in files if f.endswith(".py")):
        for name, (fn, _) in functions(git(repo, "show", f"{ref}:{f}")).items():
            if _is_stub(fn):
                named = _refusal_row(fn, cells)
                owners = (named,) if named else tuple(r for r, (c, _) in cells.items() if f in _paths(c))
                out.append(Stub(f, fn.lineno, name, owners))
    return out, [f for f in files if Path(f).suffix in CODE_SUFFIXES]


def waits(repo, ref="HEAD"):
    """[Wait] of every waits file at ref; WaitError when one is not the typed shape.

    tags: waits, read, typed, json, waits file, hand-back, placeholder, fail closed
    """
    out = []
    for f in git(repo, "ls-tree", "-r", "--name-only", ref, "--", WAITS_DIR).split("\n"):
        if not f:
            continue
        try:
            items = json.loads(git(repo, "show", f"{ref}:{f}"))["waits"]
            for w in items:
                texts = [w[k] for k in WAIT_KEYS[:3]] + w["tests"]
                if set(w) != set(WAIT_KEYS) or not w["tests"] or not all(isinstance(t, str) and t for t in texts):
                    raise ValueError("each wait has row, file, symbol and at least one test")
                out.append(Wait(Path(f).stem, w["row"], w["file"], w["symbol"], tuple(w["tests"])))
        except (ValueError, KeyError, TypeError) as e:
            raise WaitError(f"{f}: {e}") from None
    return out


def hand_back(repo, row, base, head="HEAD", src="src"):
    """(problems, the row's waits) of one coded row: no own stub left, each wait a real stub of its owner at base.

    tags: hand back, row, waits check, own stub, contract stub, acceptance test, problems, done
    """
    mine = [w for w in waits(repo, head) if w.waiter == row]
    here, unsupported = stubs(repo, head, src)
    frozen = {(s.file, s.symbol): s.owners for s in stubs(repo, base, src)[0]}
    cells = _row_cells(repo, base)
    if row not in cells:
        return [f"{row} is no row of {SPEC} at {base}"], mine, unsupported
    out = [f"{s.file}:{s.line} {s.symbol} is {row}'s own stub, not built" for s in here if row in s.owners]
    for w in mine:
        owners = frozen.get((w.file, w.symbol))
        if owners is None:
            out.append(f"{w}: no such stub at {base}")
        elif w.row == row or w.row not in owners:
            out.append(f"{w}: that stub is {', '.join(owners) or 'no row'}'s")
        out += [f"{w}: {t} is not an acceptance test of {row}" for t in w.tests
                if t.split("::")[-1] not in re.findall(r"\w+", cells[row][1])]
    return out, mine, unsupported


def left(repo, head="HEAD", src="src"):
    """(stubs left, open waits, resolved waits, tests to rerun, unsupported) of the combined tree.

    tags: left, combined tree, stub left, open wait, resolved wait, rerun tests, fix round, final check
    """
    here, unsupported = stubs(repo, head, src)
    still = {(s.file, s.symbol) for s in here}
    all_waits = waits(repo, head)
    open_ = [w for w in all_waits if (w.file, w.symbol) in still]
    done = [w for w in all_waits if w not in open_]
    held = {t for w in open_ for t in w.tests}
    return here, open_, done, sorted({t for w in done for t in w.tests} - held), unsupported


def _unsupported(files):
    print(f"UNSUPPORTED body_check reads Python only: {', '.join(files)}")
    return 2


def _print_hand_back(a):
    problems, mine, unsupported = hand_back(a.repo, a.row, a.base, a.head, a.src)
    if unsupported:
        return _unsupported(unsupported)
    print("\n".join([f"FINDING {p}" for p in problems] + [f"WAIT {w}: {', '.join(w.tests)}" for w in mine]
                    + [f"WAITS FAIL {len(problems)}" if problems else f"WAITS OK {a.row}, {len(mine)} waits"]))
    return 1 if problems else 0


def _print_left(a):
    here, open_, done, rerun, unsupported = left(a.repo, a.head, a.src)
    if unsupported:
        return _unsupported(unsupported)
    print("\n".join([f"STUB {s.file}:{s.line} {s.symbol} ({', '.join(s.owners) or 'no owner'})" for s in here]
                    + [f"OPEN {w}" for w in open_] + [f"RESOLVED {w}" for w in done] + [f"RERUN {t}" for t in rerun]
                    + [f"LEFT FAIL {len(here)} stubs, {len(open_)} open waits" if here else
                       f"LEFT OK no stub, {len(done)} waits resolved"]))
    return 1 if here else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--src", default="src")
    ap.add_argument("--row", help="check this row's hand-back: its own stubs built, its waits real")
    ap.add_argument("--left", action="store_true", help="the combined tree: stubs left, waits open or resolved")
    a = ap.parse_args(argv)
    if a.left == bool(a.base):
        ap.error("give --base (the contracts diff, or --row's contracts), or --left")
    try:
        if a.left:
            return _print_left(a)
        if a.row:
            return _print_hand_back(a)
    except (WaitError, fntable.FnTableError) as e:
        print(f"WAITS FAIL {e}")
        return 1
    findings, counts, unsupported = check(a.repo, a.base, a.head, a.src)
    if unsupported:
        print(f"UNSUPPORTED body_check reads Python only; changed: {', '.join(unsupported)}")
        return 2
    for f, line, name, w in findings:
        print(f"FINDING {f}:{line} {name}: {w}")
    summary = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no changed bodies"
    print(f"BODY FAIL {len(findings)}" if findings else f"BODY OK {summary}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
