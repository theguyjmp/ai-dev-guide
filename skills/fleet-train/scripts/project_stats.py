"""Codebase stats of a repo's main for the rebuild dashboard; a script run reads HARNESS_REPO and prints JSON."""
from __future__ import annotations

import json, os, re, subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAIN = "main"
FN = re.compile(r"^\s*(?:pub(?:\([a-z]+\))?\s+)?(?:const\s+|async\s+)?fn\s+\w+", re.M)


@dataclass(frozen=True)
class Sources:
    source: tuple[str, ...]
    tests: tuple[str, ...]
    cpp: tuple[str, ...]


@dataclass(frozen=True)
class Measure:
    loc: int
    fns: int
    todo: int


def today_sources(files: list[str]) -> Sources:
    """SEAM(B7): rules_gate.SOURCES' per-language sets replace this split, Rust numbers unchanged."""
    rs = [f for f in files if f.endswith(".rs")]
    return Sources(source=tuple(f for f in rs if f.startswith(("crates/", "src/")) and "/tests/" not in f),
                   tests=tuple(f for f in rs if f.startswith("tests/")),
                   cpp=tuple(f for f in files if f.endswith((".cpp", ".h", ".hpp"))))


def git(repo: Path | str, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout


def measure(repo: Path | str, paths: tuple[str, ...]) -> Measure:
    loc = fns = todo = 0
    for p in paths:
        t = git(repo, "show", f"{MAIN}:{p}")
        loc += sum(1 for l in t.splitlines() if l.strip() and not l.strip().startswith("//"))
        fns += len(FN.findall(t))
        todo += t.count("todo!(")
    return Measure(loc, fns, todo)


def stats(repo: Path | str, sources: Callable[[list[str]], Sources] = today_sources) -> dict:
    files = git(repo, "ls-tree", "-r", "--name-only", MAIN).split()
    s = sources(files)
    src, tests, cpp = measure(repo, s.source), measure(repo, s.tests), measure(repo, s.cpp)
    return {"sha": git(repo, "rev-parse", "--short", MAIN).strip(),
            "crates": len({f.split("/")[1] for f in s.source if f.startswith("crates/")}),
            "source_files": len(s.source), "source_loc": src.loc, "functions": src.fns, "todo_stubs": src.todo,
            "test_files": len(s.tests), "test_loc": tests.loc, "test_fns": tests.fns, "cpp_files": len(s.cpp),
            "cpp_loc": cpp.loc, "tracked_files": len(files)}


if __name__ == "__main__":
    print(json.dumps(stats(os.environ.get("HARNESS_REPO", "."))))
