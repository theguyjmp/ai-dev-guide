"""Reachability (PB18d, ruling H3): every function and class of fleet-train/scripts is reached from a live entry.
The dead batch land train was deleted, not kept beside the landing cycle; this check keeps a second dead closure from
growing back. An AST call graph over scripts/*.py, seeded from the live entries (ENTRIES and the .py commands of the
.sh entries); a module runs its `__main__` block only as an entry or when reached code names its file ("x.py"), and
its other module-level code when it is imported. A name resolves through the module's own defs and its imports; an
attribute on a receiver that is no package module alias (a module passed in as `h`) matches every def of that name.

Usage: py -3 tests/test_reachable.py"""
from __future__ import annotations

import ast, re, sys
from dataclasses import dataclass, field
from pathlib import Path

S = Path(__file__).resolve().parent.parent
sys.path.append(str(S.parents[1] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

# the live entries (CYCLE.md's landing cycle and the lane tools); harness.py's are its remaining subcommands
ENTRIES = ("trunk.py", "gate_sha.py", "verify_loop.sh", "push.sh", "finish.py", "cloud.py", "desk.py", "fleet_beat.py",
           "harness.py")
PY_NAME = re.compile(r"\b(\w+)\.py\b")
# defs kept unreached for the step that calls them; it only shrinks, and an entry that is reached or gone fails
PENDING = {
    "harness.finish_spec": "PB18v: the verifier's bookkeeping push calls it (plan section 2's H3 map, 'unchanged')",
    "harness.mark_proven": "PB18v: finish_spec's spec writer until PB18's stack.mark replaces it",
    "harness.drop_items": "PB18v: finish_spec drops a proven row's bullets and packet items",
    "harness.tighten_shrink_lists": "PB18v: finish_spec tightens the product's shrink-only lists",
    "harness.printed_lists": "PB18v: tighten_shrink_lists reads the printed lists",
    "harness.lowered_list": "PB18v: tighten_shrink_lists lowers each list",
}


@dataclass(frozen=True, order=True)
class Node:
    module: str
    name: str  # a top-level def or class; "" is the module's import-time code, "__main__" its main block


@dataclass
class Graph:
    defs: dict[str, set[str]] = field(default_factory=dict)  # module -> top-level def and class names
    edges: dict[Node, set[Node]] = field(default_factory=dict)


def is_main_block(stmt: ast.stmt) -> bool:
    t = stmt.test if isinstance(stmt, ast.If) else None
    return isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"


def bound(d: ast.stmt) -> set[str]:
    """Names a top-level function binds itself (parameters, stores), which shadow the module's defs inside it."""
    if not isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set()
    glob = {x for n in ast.walk(d) if isinstance(n, ast.Global) for x in n.names}
    own = {a.arg for n in ast.walk(d) if isinstance(n, ast.arguments)
           for a in (*n.posonlyargs, *n.args, *n.kwonlyargs, n.vararg, n.kwarg) if a}
    return (own | {n.id for n in ast.walk(d) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}) - glob


def refs(mod: str, body: list[ast.stmt], g: Graph, aliases: dict[str, str], names: dict[str, Node],
         foreign: set[str]) -> set[Node]:
    out: set[Node] = set()
    local = set().union(*map(bound, body))
    for stmt in body:
        for n in ast.walk(stmt):
            if isinstance(n, ast.Name) and n.id in names and n.id not in local:
                out.add(names[n.id])
            elif isinstance(n, ast.Attribute):
                v = n.value
                if isinstance(v, ast.Name) and v.id in aliases:
                    if n.attr in g.defs[aliases[v.id]]:
                        out.add(Node(aliases[v.id], n.attr))
                elif not (isinstance(v, ast.Name) and v.id in foreign):  # a module passed in (`h`), self, an object
                    out |= {Node(m, n.attr) for m, ds in g.defs.items() if n.attr in ds}
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    m = n.module if isinstance(n, ast.ImportFrom) else a.name
                    if m in g.defs:
                        out.add(Node(m, ""))
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                out |= {Node(m, "__main__") for m in PY_NAME.findall(n.value) if m in g.defs}
    return out


def graph(trees: dict[str, ast.Module]) -> Graph:
    g = Graph(defs={m: {s.name for s in t.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
                    for m, t in trees.items()})
    for mod, tree in trees.items():
        aliases: dict[str, str] = {}
        foreign: set[str] = set()  # names bound to modules outside the package (subprocess, os, json)
        names = {d: Node(mod, d) for d in g.defs[mod]}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                aliases |= {(a.asname or a.name): a.name for a in n.names if a.name in g.defs}
                foreign |= {(a.asname or a.name).split(".")[0] for a in n.names if a.name not in g.defs}
            elif isinstance(n, ast.ImportFrom) and n.module in g.defs:
                names |= {(a.asname or a.name): Node(n.module, a.name) for a in n.names if a.name in g.defs[n.module]}
        defs = [s for s in tree.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        top = [s for s in tree.body if s not in defs and not is_main_block(s)]
        main = [s for s in tree.body if is_main_block(s)]
        for d in defs:
            g.edges[Node(mod, d.name)] = refs(mod, [d], g, aliases, names, foreign)
        g.edges[Node(mod, "")] = refs(mod, top, g, aliases, names, foreign)
        g.edges[Node(mod, "__main__")] = refs(mod, main, g, aliases, names, foreign) | {Node(mod, "")}
    return g


def unreached(scripts: Path, entries=ENTRIES) -> list[Node]:
    trees = {p.stem: ast.parse(p.read_text(encoding="utf-8"), str(p)) for p in sorted(scripts.glob("*.py"))}
    g = graph(trees)
    todo = [Node(Path(e).stem, "__main__") for e in entries if e.endswith(".py")]
    todo += [Node(m, "__main__") for e in entries if e.endswith(".sh")
             for m in PY_NAME.findall((scripts / e).read_text(encoding="utf-8")) if m in trees]
    seen: set[Node] = set()
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += g.edges.get(n, ())
    imported = {n.module for n in seen if n.name == ""}
    return sorted(n for n in g.edges if n.name not in ("", "__main__") and n not in seen and n.module in imported)


def beat_starts() -> list[str]:
    """What in fleet_beat.py starts or probes a process (the train's restart): read, never run, so no beat starts one."""
    src = (S / "fleet_beat.py").read_text(encoding="utf-8")
    return [w for w in ("start_train", "train_cmdline", "Win32_Process", "train --loop", "train.pid") if w in src]


if __name__ == "__main__":
    import subprocess
    r = subprocess.run([sys.executable, str(S / "harness.py"), "train"], capture_output=True, text=True, timeout=120)
    check("harness.py train is an unknown command", r.returncode == 2 and "invalid choice: 'train'" in r.stderr,
          r.stderr[-300:])
    check("the beat starts no process", not beat_starts(), beat_starts())
    found = {f"{n.module}.{n.name}" for n in unreached(S)}
    dead = sorted(found - set(PENDING))
    for n in dead:
        print(f"unreached: {n}")
    check("no function of fleet-train/scripts is unreached from the live entries", not dead, dead[:40])
    check("every PENDING entry is still unreached (the list only shrinks)", set(PENDING) <= found,
          sorted(set(PENDING) - found))
    done()
