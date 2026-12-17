"""PB5 at the trunk push: a lane push that edits another row's item (index_api.foreign_items, owners from the spec at
the base) is REFUSED naming item and owner; its own item, a push of both rows and a tree with no index push as today.
PB3's index is faked through index_api.row_items, the one SEAM(PB3) stub.

Usage: py -3 tests/test_trunk_items.py"""
from __future__ import annotations

import subprocess, sys, tempfile
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import trunk as tk  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
import index_api  # noqa: E402
from testcheck import check, done  # noqa: E402

LIB = 'pub fn a() -> u32 {\n    todo!("F1 a")\n}\n\npub fn b() -> u32 {\n    todo!("F2 b")\n}\n'
SPEC = """# Functions

| id | phase | module | deps | entry | acceptance | files | status |
|----|-------|--------|------|-------|------------|-------|--------|
| F1 | 1 | a | - | - | tests/a.rs::a | src/lib.rs | planned |
| F2 | 1 | a | - | - | tests/a.rs::b | src/lib.rs | planned |
"""


@dataclass(frozen=True)
class Item:
    path: str
    line: int
    end: int
    name: str
    rows: tuple

    @property
    def id(self) -> str:
        return f"{self.path}:{self.line} {self.name}"


def fake(texts, owners):
    """PB3's items_by_row stand-in: lib.rs's two stub items when it is read."""
    return tuple(it for it in (Item("src/lib.rs", 1, 3, "a", ("F1",)), Item("src/lib.rs", 5, 7, "b", ("F2",)))
                 if it.path in {p for p, _ in texts})


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(d, text: str, base: str) -> str:
    git(d, "checkout", "-q", "--detach", base)
    Path(d, "src", "lib.rs").write_text(text, encoding="utf-8")
    git(d, "commit", "-qam", "edit")
    return git(d, "rev-parse", "HEAD")


def log_for(t: tk.Trunk, base: str, sha: str) -> str:
    return f"CHECKED {sha} {t.patch_id(base, sha)}\nunit ok\nGATES OK\n"


with tempfile.TemporaryDirectory() as d:
    repo, st = Path(d) / "repo", Path(d) / "state"
    (repo / "spec").mkdir(parents=True)
    (repo / "src").mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "spec" / "FUNCTIONS.md").write_text(SPEC, encoding="utf-8")
    (repo / "src" / "lib.rs").write_text(LIB, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "plan")
    root = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "integ")
    git(repo, "branch", "verified")
    t = tk.Trunk(repo, st)
    into_b = commit(repo, LIB.replace('todo!("F2 b")', "2"), root)
    code, msg = t.push(into_b, root, log_for(t, root, into_b), name="F1", rows=("F1",))
    check("no index: the push is not item-checked (today's push)", code == tk.PUSHED, msg)
    git(repo, "update-ref", "refs/heads/integ", root)  # back, for the indexed cases
    with mock.patch.object(index_api, "row_items", fake):
        code, msg = t.push(into_b, root, log_for(t, root, into_b), name="F1", rows=("F1",))
        check("a push editing another row's item is REFUSED naming item and owner",
              code == tk.REFUSED and msg == "edits another row's item: src/lib.rs:5 b (owner F2)", code, msg)
        check("a refused push moves no ref", t.rev("integ") == root)
        code, msg = t.push(into_b, root, log_for(t, root, into_b), name="F12", rows=("F1", "F2"))
        check("a push of both owners is not foreign", code == tk.PUSHED, msg)
        own = commit(repo, LIB.replace('todo!("F2 b")', "2").replace('todo!("F1 a")', "1"), into_b)
        code, msg = t.push(own, into_b, log_for(t, into_b, own), name="F1", rows=("F1",))
        check("a push editing only its own item lands", code == tk.PUSHED, msg)
done()
