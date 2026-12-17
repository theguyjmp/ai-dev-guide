"""Parallel-build term 1, PB12 commit 2: land.py refuses a landing to its builder while any file of the merged tree
holds a stub marker keyed to its row (rust_tests.stub_rows, the lister's one pass), and a landing that adds a marker
keyed to a landed row (a regression, never a demotion); reprove never proves a row holding one. plan_validate reads
the rows a plan adds (added_ids) from the rev it lands on (--base, which plan_land.py passes).
Run from the scripts dir:  py -3 -m unittest tests.test_stub_gate
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import land  # noqa: E402
import plan_land  # noqa: E402
import plan_validate as pv  # noqa: E402
import stack  # noqa: E402
from tests import test_land as tl  # noqa: E402

HEAD = tl.FUNCTIONS.split("| F1 |")[0]
F1 = "| F1 | 1 | toy | - | toy.py | toy.py{f1} | `tests/acceptance/test_add.py::test_add` | proven |\n"
F2 = "| F2 | 1 | toy | F1 | toy.py | toy.py{f2} | `tests/acceptance/test_mul.py::test_mul` | planned |\n"
F3 = "| F3 | 1 | toy | F2 | toy.py | src/shared.rs | `tests/acceptance/test_sub.py::test_sub` | planned |\n"


def rs(*markers):
    return "".join(f"pub fn f{i}() -> u32 {{\n    {m}\n}}\n\n" for i, m in enumerate(markers)) or "pub fn f() {}\n"


class StubGateLandTest(unittest.TestCase):
    """The fixture of test_land (F1 proven, F2 planned, fn/F2 builds mul green), its methods borrowed, not its tests."""
    make_repo, land, log, state, assert_failed = (tl.LandTest.make_repo, tl.LandTest.land, tl.LandTest.log,
                                                  tl.LandTest.state, tl.LandTest.assert_failed)

    def planned(self, main_files, branch=None, f1="", f2="", f3=False):
        """make_repo, then a plan commit on main: F1's and F2's extra files, F3 when asked, and `main_files`."""
        repo = self.make_repo(branch=branch)
        rows = HEAD + F1.format(f1=f1) + F2.format(f2=f2) + (F3 if f3 else "")
        tl.write(repo, {"spec/FUNCTIONS.md": rows, **main_files})
        tl.git(repo, "add", "-A")
        tl.git(repo, "commit", "-q", "-m", "plan rust files")
        return repo

    def refused(self, repo, prefix):
        before = tl.git(repo, "rev-parse", "main")
        code, out, _ = self.land(repo)
        self.assert_failed(repo, before, code, out, prefix)
        return out

    def test_a_marker_keyed_to_the_row_in_its_own_file_refuses_its_green_landing(self):
        repo = self.planned({"src/f2.rs": rs('todo!("F2: mul")')}, f2=", src/f2.rs")
        self.assertIn("src/f2.rs:2", self.refused(repo, "F2 still holds stub markers: "))

    def test_a_marker_keyed_to_the_row_in_another_rows_file_refuses_too(self):
        repo = self.planned({"src/f1.rs": rs("1", 'unimplemented!("F2: the rest")')}, f1=", src/f1.rs")
        self.assertIn("src/f1.rs:6", self.refused(repo, "F2 still holds stub markers: "))

    def test_an_unkeyed_marker_counts_for_every_row_owning_its_file(self):
        repo = self.planned({"src/shared.rs": rs("todo!()")}, f2=", src/shared.rs", f3=True)
        self.refused(repo, "F2 still holds stub markers: src/shared.rs:2")

    def test_adding_a_marker_keyed_to_a_proven_row_is_a_regression_not_a_demotion(self):
        repo = self.planned({}, branch={"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F1: redo add")')},
                            f2=", src/f2.rs")
        self.refused(repo, "regression: adds a stub marker keyed to landed F1: src/f2.rs:2")
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F1 \|.*\| proven *\|$")

    def test_a_marker_main_already_holds_for_a_proven_row_refuses_no_one(self):
        old = rs('todo!("F1: from before the term")')
        # the branch touches src/f1.rs (it adds it too, the same text): its marker is main's, not the landing's
        repo = self.planned({"src/f1.rs": old}, branch={"toy.py": tl.toy(mul="a * b"), "src/f1.rs": old}, f1=", src/f1.rs")
        code, out, err = self.land(repo)  # it lands held (it changed F1's file, a judge input), not refused
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: held (inputs)"),
                         out + err)

    def test_a_shared_file_holding_the_next_rows_keyed_markers_proves_the_row_and_the_next_one_builds(self):
        shared = rs("2", 'todo!("F3: index")', 'unimplemented!("F3: reindex")')
        repo = self.planned({"src/shared.rs": shared}, f2=", src/shared.rs", f3=True)
        code, out, err = self.land(repo)
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: proven"), out + err)
        proven = {r for r, x in self.state(repo)["functions"].items() if x["status"] == "proven"} | {"F1"}
        drv = SimpleNamespace(stacked=False, st={"functions": {"F3": {"status": "planned"}}})  # stacked_starts = false
        self.assertTrue(stack.deps_ok(drv, SimpleNamespace(id="F3", blocking=["F2"]), proven))

    def test_reprove_never_proves_a_row_holding_a_keyed_marker(self):
        repo = self.planned({"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F2: left")')}, f2=", src/f2.rs")
        before = tl.git(repo, "rev-parse", "main")
        with self.assertRaisesRegex(land.LandFail, r"^F2 still holds stub markers: src/f2.rs:2"):
            land.reprove(repo, "main", 120, fids=["F2"])
        self.assertEqual(tl.git(repo, "rev-parse", "main"), before)


class AddedRowsTest(unittest.TestCase):
    ROWS = [{"id": "A1"}, {"id": "`B2`"}, {"id": "C3"}]

    def test_the_rows_the_base_table_lacks_are_added(self):
        was = HEAD + "| A1 | 1 | toy | - | x | a.rs | `t.py::a` | proven |\n| B2 | 1 | toy | - | x | b.rs | `t.py::b` | deferred |\n"
        self.assertEqual(pv.added_ids(self.ROWS, was), {"C3"})  # a deferred row of the base is not added

    def test_no_base_table_adds_every_row(self):
        self.assertEqual(pv.added_ids(self.ROWS, ""), {"A1", "B2", "C3"})

    def test_validate_passes_check_stubs_the_rows_its_base_lacks(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (("init", "-q"), ("config", "user.email", "t@e.x"), ("config", "user.name", "t")):
                tl.git(d, *args)
            rows = HEAD + F1.format(f1="") + F2.format(f2="")
            tl.write(d, {"overhaul.toml": "", "spec/FUNCTIONS.md": rows})
            tl.git(d, "add", "-A")
            tl.git(d, "commit", "-q", "-m", "plan")
            tl.write(d, {"spec/FUNCTIONS.md": rows + F3})
            seen = []
            with mock.patch.object(pv, "check_stubs", lambda *a, **kw: seen.append((kw["added"], kw["ids"]))):
                pv.validate(d, lint=False, base="HEAD")
                pv.validate(d, lint=False)
        self.assertEqual(seen, [({"F3"}, {"F1", "F2", "F3"}), ((), {"F1", "F2", "F3"})])

    def test_plan_land_names_main_as_the_base(self):
        done = subprocess.CompletedProcess([], 0, "PLAN OK 3 functions\n", "")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(plan_land.subprocess, "run", return_value=done) as run:
            self.assertEqual(plan_land.static_check(Path(d), {"commands": {}}, Path(d) / "out", "main"), "")
        self.assertEqual(run.call_args_list[0].args[0][-2:], ["--base", "main"])


if __name__ == "__main__":
    unittest.main()
