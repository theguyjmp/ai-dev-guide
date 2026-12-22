#!/usr/bin/env python3
"""body_check.py: the contracts body rule (references/steps.md "Body rule"): contracts add no logic.

  py -3 body_check.py --repo R --base BASE [--head HEAD] [--src src]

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
"""
import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

CODE_SUFFIXES = {".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".kt", ".cs", ".cpp", ".c", ".h", ".swift"}
PLAN_TEST = re.compile(r"#\s*plan-test:\s*(\S+)::(\w+)")
SIMPLE = (ast.Name, ast.Attribute, ast.Constant)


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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--src", default="src")
    a = ap.parse_args(argv)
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
