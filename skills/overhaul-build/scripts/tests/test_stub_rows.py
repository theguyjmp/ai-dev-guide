"""Keyed stub markers (parallel-build PB12): rust_tests.stub_rows keys every `todo!`/`unimplemented!` of a tree to the
row id that leads its message; an unkeyed one counts for every row owning its file; plan_validate refuses an unkeyed
marker in a file an unproven row shares with another row. Run from the scripts dir:
py -3 -m unittest tests.test_stub_rows
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import plan_validate as pv  # noqa: E402
import rust_tests  # noqa: E402
from rust_tests import Marker  # noqa: E402

# A shared-file tree: src/core/store.rs holds proven F01's and F10's code beside two markers of F20 (which needs F10);
# src/app/run.rs is F05's file and holds F21's marker; a comment and a string are no markers.
STORE = """pub fn open() -> u32 { 1 }

pub fn save(x: u32) -> u32 { x + 1 }

pub fn index() -> u32 {
    todo!("F20: index the store")
}

pub fn reindex() -> u32 {
    // todo!("F01: a comment is no marker")
    let _ = "unimplemented!(\\"F10\\")";
    unimplemented!("F20: reindex")
}
"""
RUN = 'pub fn run() -> u32 {\n    0\n}\n\npub fn later() -> u32 {\n    unimplemented!("F21")\n}\n'
SEARCH = "pub fn search() -> u32 {\n    7\n}\n"
SHARED_OWNERS = {"F01": ["src/core/store.rs"], "F10": ["src/core/store.rs"], "F05": ["src/app/run.rs"],
                 "F20": ["src/core/store.rs"], "F21": ["src/app/search.rs"]}


def tree(files):
    d = Path(tempfile.mkdtemp(prefix="stub_rows_"))
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")
    return d


def row(rid, files, status="planned", line=5):
    return {"id": rid, "status": status, "files": files, "line": line}


class StubRowsTest(unittest.TestCase):
    def make(self, files):
        d = tree(files)
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def test_keyed_markers_count_for_their_row_only_tree_wide(self):
        d = self.make({"src/core/store.rs": STORE, "src/app/run.rs": RUN, "src/app/search.rs": SEARCH})
        got = rust_tests.stub_rows(d, SHARED_OWNERS)
        self.assertEqual(dict(got), {
            "F20": (Marker("src/core/store.rs", 6, "todo", "F20"),
                    Marker("src/core/store.rs", 12, "unimplemented", "F20")),
            "F21": (Marker("src/app/run.rs", 6, "unimplemented", "F21"),)})

    def test_an_unkeyed_marker_lists_under_every_row_owning_its_file(self):
        shared = 'pub fn a() -> u32 {\n    todo!()\n}\n\npub fn b() -> u32 {\n    todo!("shop sum A B")\n}\n' \
                 'pub fn c() -> u32 {\n    todo!("F99: no such row")\n}\n'
        d = self.make({"src/shared.rs": shared, "src/own.rs": SEARCH})
        got = rust_tests.stub_rows(d, {"A1": ["src/shared.rs"], "B2": ["./src/shared.rs", "src/own.rs"],
                                       "C3": ["src/own.rs"]})
        unkeyed = (Marker("src/shared.rs", 2, "todo", None), Marker("src/shared.rs", 6, "todo", None),
                   Marker("src/shared.rs", 9, "todo", None))
        self.assertEqual(dict(got), {"A1": unkeyed, "B2": unkeyed})

    def test_build_output_and_hidden_folders_are_not_the_tree(self):
        d = self.make({"src/own.rs": SEARCH, "target/debug/build/x/out/gen.rs": 'fn g() { todo!("C3") }\n',
                       ".git/x.rs": 'fn g() { todo!("C3") }\n'})
        self.assertEqual(dict(rust_tests.stub_rows(d, {"C3": ["src/own.rs"]})), {})


class PlanRefusesUnkeyedTest(unittest.TestCase):
    def check(self, files, rows):
        d = tree(files)
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        out = []
        pv.check_stubs(rows, d, out, "spec/FUNCTIONS.md")
        return out

    def test_an_unkeyed_marker_in_a_shared_file_of_an_added_row_is_refused(self):
        store = STORE.replace('todo!("F20: index the store")', "todo!()")
        out = self.check({"src/core/store.rs": store},
                         [row("F01", "src/core/store.rs", "proven", 4), row("F20", "`src/core/store.rs`", line=6)])
        self.assertEqual(out, ["spec/FUNCTIONS.md:6 F20: unkeyed stub at src/core/store.rs:6, a file F01 also owns: "
                               "lead its message with the row id, todo!(\"F20: ...\")"])

    def test_keyed_markers_and_an_unkeyed_marker_in_an_own_file_pass(self):
        own = "pub fn f() -> u32 {\n    todo!()\n}\n"
        out = self.check({"src/core/store.rs": STORE, "src/own.rs": own},
                         [row("F01", "src/core/store.rs", "proven", 4), row("F20", "src/core/store.rs", line=6),
                          row("F30", "src/own.rs", line=7)])
        self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()
