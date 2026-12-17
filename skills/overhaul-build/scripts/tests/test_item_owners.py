"""PB5 (parallel-build-hosts section 5): item overlap and item ownership. index_api.items_overlap over spans,
index_api.foreign_items over a diff, drive.ready overlapping by item (with no index, by path as before) and land.py's
gate refusing a member that edits another row's item, naming item and owner. PB3's items_by_row is faked here
through index_api.row_items, the one SEAM(PB3) stub, so these cases need no stub-marker grammar.
Run from the scripts dir:  py -3 -m unittest tests.test_item_owners
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import drive  # noqa: E402
import index_api  # noqa: E402
import land  # noqa: E402
from tests.test_drive import Toy, put  # noqa: E402

LIB = 'pub fn a() -> u32 {\n    todo!("F1 a")\n}\n\npub fn b() -> u32 {\n    todo!("F2 b")\n}\n'


@dataclass(frozen=True)
class Item:
    """PB3's StubItem shape: what index_api.SpanItem reads."""
    path: str
    line: int
    end: int
    name: str
    rows: tuple[str, ...]

    @property
    def id(self) -> str:
        return f"{self.path}:{self.line} {self.name}"


A, B = Item("src/lib.rs", 1, 3, "a", ("F1",)), Item("src/lib.rs", 5, 7, "b", ("F2",))


def fake_index(*items):
    """index_api.row_items stand-in: the given items of the files read (PB3's items_by_row over those texts)."""
    def row_items(texts, owners):
        paths = {p for p, _ in texts}
        return tuple(it for it in items if it.path in paths)
    return mock.patch.object(index_api, "row_items", row_items)


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@e.x", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class Repo(unittest.TestCase):
    def make(self, files):
        root = Path(tempfile.mkdtemp(prefix="pb5-"))
        self.addCleanup(shutil.rmtree, root, onexc=drive.force_remove)
        git(root, "init", "-q", "-b", "main")
        for rel, text in files.items():
            put(root / rel, text)
        git(root, "add", "-A")
        git(root, "commit", "-qm", "plan")
        return root, git(root, "rev-parse", "HEAD")

    def edit(self, root, base, name, rel, text):
        git(root, "checkout", "-qb", name, base)
        put(root / rel, text)
        git(root, "commit", "-qam", name)
        git(root, "checkout", "-q", "main")
        return git(root, "rev-parse", name)


class TestOverlap(unittest.TestCase):
    def test_items_overlap_by_span_in_one_file(self):
        self.assertEqual(index_api.items_overlap([A], [B]), ())  # disjoint items of one file
        self.assertEqual(index_api.items_overlap([A], [A]), (A,))
        inner = Item("src/lib.rs", 2, 2, "a::x", ("F3",))
        self.assertEqual(index_api.items_overlap([A, B], [inner]), (A,))  # a nested item meets its holder
        self.assertEqual(index_api.items_overlap([A], [Item("src/x.rs", 1, 3, "a", ("F2",))]), ())


class TestForeign(Repo):
    def test_a_diff_into_another_rows_item_is_foreign_naming_item_and_owner(self):
        root, base = self.make({"src/lib.rs": LIB})
        tree = index_api.ItemTree(str(root), {"F1": ["src/lib.rs"], "F2": ["src/lib.rs"]})
        into_b = self.edit(root, base, "fn/F1", "src/lib.rs", LIB.replace('todo!("F2 b")', "2"))
        own = self.edit(root, base, "fn/F1b", "src/lib.rs", LIB.replace('todo!("F1 a")', "1"))
        insert = self.edit(root, base, "fn/F1c", "src/lib.rs", LIB.replace('    todo!("F2 b")\n',
                                                                         '    let _x = 0;\n    todo!("F2 b")\n'))
        after = self.edit(root, base, "fn/F1d", "src/lib.rs", LIB + "\npub fn c() -> u32 {\n    3\n}\n")
        with fake_index(A, B):
            got = index_api.foreign_items(tree, base, into_b, "F1")
            self.assertEqual(got, [index_api.ForeignItem(B, "F2")])
            self.assertEqual(str(got[0]), "src/lib.rs:5 b (owner F2)")
            self.assertEqual(index_api.foreign_items(tree, base, own, "F1"), [])  # its own item
            self.assertEqual(index_api.foreign_items(tree, base, insert, "F1"), [index_api.ForeignItem(B, "F2")])
            self.assertEqual(index_api.foreign_items(tree, base, after, "F1"), [])  # new code outside every item
            self.assertEqual(index_api.foreign_items(tree, base, into_b, ("F1", "F2")), [])  # a push of both rows
        self.assertEqual(index_api.foreign_items(tree, base, into_b, "F1"), [])  # no index: no item rule


THREE = """# Functions

| id | phase | module | deps | entry | acceptance | files | status |
|----|-------|--------|------|-------|------------|-------|--------|
| F1 | 1 | alpha | - | `toy add 1 2` | tests/acceptance/test_f1.py::test_add | src/alpha/lib.rs | planned |
| F2 | 1 | alpha | - | `toy double 4` | tests/acceptance/test_f2.py::test_double | src/alpha/lib.rs | planned |
| F3 | 1 | alpha | - | `toy triple 4` | tests/acceptance/test_f3.py::test_triple | src/alpha/lib.rs | planned |
"""


class TestReady(Toy):
    def driver(self):
        repo = self.make_repo(functions=THREE, max_parallel=6)
        put(repo / "src" / "alpha" / "lib.rs", LIB)
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "stubs"], cwd=repo, check=True)
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        return drv

    def test_rows_with_disjoint_items_in_one_file_run_together_and_a_shared_item_never(self):
        drv = self.driver()
        shared = Item("src/alpha/lib.rs", 5, 7, "b", ("F2", "F3"))
        with fake_index(Item("src/alpha/lib.rs", 1, 3, "a", ("F1",)), shared):
            self.assertEqual([f.id for f in drv.ready()], ["F1", "F2"])  # F3 shares item b with F2
            drv.jobs["F2"] = None  # F2 in flight: F3 still waits on item b
            self.assertEqual([f.id for f in drv.ready()], ["F1"])

    def test_with_no_index_one_file_is_one_lock(self):
        drv = self.driver()
        self.assertEqual([f.id for f in drv.ready()], ["F1"])  # today's path rule: all three claim lib.rs


FNS = """# Functions

| id | phase | module | deps | entry | acceptance | files | status |
|----|-------|--------|------|-------|------------|-------|--------|
| F1 | 1 | a | - | - | `tests/unit/test_a.py::test_a` | src/lib.rs | planned |
| F2 | 1 | a | - | - | `tests/unit/test_a.py::test_b` | src/lib.rs | planned |
"""


class TestLandGate(Repo):
    def test_a_member_editing_another_rows_item_is_refused_naming_item_and_owner(self):
        root, base = self.make({"spec/FUNCTIONS.md": FNS, "src/lib.rs": LIB,
                                "tests/unit/test_a.py": "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n"})
        sha = self.edit(root, base, "fn/F1", "src/lib.rs", LIB.replace('todo!("F2 b")', "2"))
        rows = land.parse_functions(FNS)
        with fake_index(A, B):
            with self.assertRaises(land.LandFail) as cm:
                land.judge_gate(str(root), base, sha, "fn/F1", "spec/FUNCTIONS.md", rows, [], "F1")
            self.assertIn("fn/F1 edits another row's item: src/lib.rs:5 b (owner F2)", str(cm.exception))
            own = self.edit(root, base, "fn/F1b", "src/lib.rs", LIB.replace('todo!("F1 a")', "1"))
            land.judge_gate(str(root), base, own, "fn/F1b", "spec/FUNCTIONS.md", rows, [], "F1")  # its own item
        land.judge_gate(str(root), base, sha, "fn/F1", "spec/FUNCTIONS.md", rows, [], "F1")  # no index: as today


if __name__ == "__main__":
    unittest.main()
