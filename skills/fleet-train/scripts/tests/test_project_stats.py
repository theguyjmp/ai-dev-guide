"""Tests of project_stats.py, the one owner of the rebuild repo's codebase stats (M6-project_stats): one per setting
(the repo the caller passes, HARNESS_REPO for a script run) and the B7 seam (which files count as what), faked.

  py -3 tests/test_project_stats.py
"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import project_stats as ps  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

FILES = {
    "crates/acme-doc/src/lib.rs": "// a comment\npub fn a() {}\npub(crate) fn b() { todo!() }\n\nconst fn c() {}\n",
    "crates/acme-view/src/view.rs": "async fn d() {}\n",
    "crates/acme-doc/tests/inner.rs": "fn not_source() {}\n",
    "src/main.rs": "fn main() {\n    todo!()\n}\n",
    "tests/acceptance.rs": "fn t1() {}\nfn t2() {}\n",
    "native/k.cpp": "int k() { return 1; }\n// two\n",
    "native/k.h": "int k();\n",
    "README.md": "words\n",
}


def repo(files: dict, branch: str = "main") -> Path:
    """A git repo whose `branch` holds `files`, and an untracked file main must never count."""
    root = Path(tempfile.mkdtemp(prefix="test-project-stats-"))
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)  # noqa: E731
    git("init", "-q", "-b", branch)
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fixture")
    (root / "src" / "untracked.rs").write_text("fn u() {}\n", encoding="utf-8")
    return root


R = repo(FILES)
SHA = subprocess.run(["git", "-C", str(R), "rev-parse", "--short", "main"], capture_output=True, text=True).stdout.strip()

# ------------------------------------------------------------------ setting: the repo the caller passes (the harness)
got = ps.stats(R)
check("repo setting: the passed repo's main, every key of today's report", got == {
    "sha": SHA, "crates": 2, "source_files": 3, "source_loc": 7, "functions": 5, "todo_stubs": 2, "test_files": 1,
    "test_loc": 2, "test_fns": 2, "cpp_files": 2, "cpp_loc": 2, "tracked_files": 8}, got)
check("repo setting: another repo is read only through its own argument", ps.stats(repo({"src/x.rs": "fn x() {}\n"}))[
    "source_files"] == 1 and ps.stats(R) == got)

# ------------------------------------------------------------------ setting: HARNESS_REPO for a script run (fleet-train)
run = subprocess.run([sys.executable, str(HOME / "project_stats.py")], capture_output=True, text=True,
                     env={**os.environ, "HARNESS_REPO": str(R)}, cwd=tempfile.gettempdir())
check("HARNESS_REPO setting: a script run prints the same report as one JSON line",
      run.returncode == 0 and json.loads(run.stdout) == got and len(run.stdout.splitlines()) == 1, run.stdout, run.stderr)
check("import has no effect: no git call and no print at import (the harness loads it)",
      subprocess.run([sys.executable, "-c", "import project_stats"], capture_output=True, text=True, cwd=str(HOME),
                     env={**os.environ, "HARNESS_REPO": str(R / "missing")}).stdout == "")

# ------------------------------------------------------------------ the B7 seam: which tracked files count as what
fake = lambda files: ps.Sources(source=tuple(f for f in files if f.endswith(".md")), tests=(), cpp=())  # noqa: E731
got = ps.stats(R, sources=fake)
check("sources seam: the split it returns is what each count reads (B7's SOURCES plugs in here)",
      (got["source_files"], got["source_loc"], got["test_files"], got["cpp_files"], got["crates"]) == (1, 1, 0, 0, 0)
      and got["tracked_files"] == 8, got)
check("sources seam: today's split is the default, Rust numbers unchanged",
      ps.today_sources(sorted(FILES)) == ps.Sources(
          source=("crates/acme-doc/src/lib.rs", "crates/acme-view/src/view.rs", "src/main.rs"),
          tests=("tests/acceptance.rs",), cpp=("native/k.cpp", "native/k.h")), ps.today_sources(sorted(FILES)))

done()
