"""Parallel-build term 1, PB12 commit 2: land.py refuses a landing to its builder while any file of the merged tree
holds a stub marker keyed to its row (rust_tests.stub_rows, the lister's one pass), and a landing that adds a marker
keyed to a proven row (a regression, never a demotion). N48: the one proven writer (write_proven) refuses a landing
or polish that would prove any marked row, and --reprove writes a marked row planned (its code is not built, stack's
one term-1 rule) with HeldWhy.STUB while the rest prove. N86: that row's cell is committed planned (builders are
offered it) and a typed refuse event names it and each marker's path:line; a landing's settle demotions are traced and
named in its commit body.
plan_validate reads the rows a plan adds (added_ids) from the rev it lands on (--base: plan_land.py and drive pass
main).
Run from the scripts dir:  py -3 -m unittest tests.test_stub_gate
"""
import argparse
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import drive  # noqa: E402
import land  # noqa: E402
import plan_land  # noqa: E402
import plan_validate as pv  # noqa: E402
import stack  # noqa: E402
from tests import test_land as tl  # noqa: E402

HEAD = tl.FUNCTIONS.split("| F1 |")[0]
F1 = "| F1 | 1 | toy | - | toy.py | toy.py{f1} | `tests/acceptance/test_add.py::test_add` | proven |\n"
F2 = "| F2 | 1 | toy | F1 | toy.py | toy.py{f2} | `tests/acceptance/test_mul.py::test_mul` | planned |\n"
F3 = "| F3 | 1 | toy | {deps} | toy.py | src/shared.rs | `tests/acceptance/test_sub.py::test_sub` | planned |\n"
SUB = "def test_sub():\n    assert True\n"


class Rows(SimpleNamespace):
    """The part of drive.Driver stack's adapters read, its row-state methods the real Driver's (stack.row_state)."""
    state, stage = drive.Driver.state, drive.Driver.stage


def land_held(repo, *ids):
    """ids landed held (inputs) on main: their cells written held by stack.mark in land's held commit (RS1)."""
    spec = Path(repo) / "spec" / "FUNCTIONS.md"
    spec.write_text(stack.mark(spec.read_text(encoding="utf-8"), ids, land.HELD).text, encoding="utf-8", newline="")
    tl.git(repo, "commit", "-qam", f"land {', '.join(ids)}: held (inputs)")


def rs(*markers):
    return "".join(f"pub fn f{i}() -> u32 {{\n    {m}\n}}\n\n" for i, m in enumerate(markers)) or "pub fn f() {}\n"


class StubGateLandTest(unittest.TestCase):
    """The fixture of test_land (F1 proven, F2 planned, fn/F2 builds mul green), its methods borrowed, not its tests."""
    make_repo, land, log, state, assert_failed = (tl.LandTest.make_repo, tl.LandTest.land, tl.LandTest.log,
                                                  tl.LandTest.state, tl.LandTest.assert_failed)

    def planned(self, main_files, branch=None, f1="", f2="", f3=""):
        """make_repo, then a plan commit on main: F1's and F2's extra files, F3 with deps `f3` when given, and
        `main_files`."""
        repo = self.make_repo(branch=branch)
        rows = HEAD + F1.format(f1=f1) + F2.format(f2=f2) + (F3.format(deps=f3) if f3 else "")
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
        repo = self.planned({"src/shared.rs": rs("todo!()")}, f2=", src/shared.rs", f3="F2")
        self.refused(repo, "F2 still holds stub markers: src/shared.rs:2")

    def test_adding_a_marker_keyed_to_a_proven_row_is_a_regression_not_a_demotion(self):
        repo = self.planned({}, branch={"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F1: redo add")')},
                            f2=", src/f2.rs")
        self.refused(repo, "regression: adds a stub marker keyed to proven F1: src/f2.rs:2")
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F1 \|.*\| proven *\|$")

    def test_a_marker_main_already_holds_for_a_proven_row_refuses_no_one(self):
        old = rs('todo!("F1: from before the term")')
        # the branch touches src/f1.rs (it adds it too, the same text): its marker is main's, not the landing's
        repo = self.planned({"src/f1.rs": old}, branch={"toy.py": tl.toy(mul="a * b"), "src/f1.rs": old}, f1=", src/f1.rs")
        code, out, err = self.land(repo)  # it lands held (it changed F1's file, a judge input), not refused
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: held (inputs)"),
                         out + err)
        # settle demotes F1 in the same land commit: its cell, the commit body and one typed event record it
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F1 \|.*\| planned *\|$")
        self.assertIn("demoted F1: proven -> planned (stub: src/f1.rs:2)", tl.git(repo, "log", "-1", "--format=%b", "main"))
        ev, = [r for r in self.log(repo) if r["event"] == "demoted"]
        self.assertEqual((ev["kind"], ev["row"], ev["outcome"], ev["was"], ev["now"], ev["by"], ev["inputs"]),
                         ("held", "F1", "stub", "proven", "planned", "F2", ["src/f1.rs:2"]))
        self.assertEqual((ev["sha"], ev.get("patch_id")), (tl.git(repo, "rev-parse", "main"), None))

    def test_a_polish_that_only_demotes_commits_the_demotion(self):  # outcome and main agree
        repo = self.planned({"src/f1.rs": rs('todo!("F1: from before the term")')}, f1=", src/f1.rs")
        tl.git(repo, "checkout", "-q", "-b", "fn/P1")
        tl.write(repo, {"toy.py": tl.toy(extra="# polished\n")})
        tl.git(repo, "commit", "-q", "-am", "polish P1")
        tl.git(repo, "checkout", "-q", "main")
        out = land.land_polish(repo, "P1", "main", 120)
        stub = land.RowState(land.PLANNED, anchors.HeldWhy.STUB, ("src/f1.rs:2",))
        self.assertEqual(out.demoted, (land.Demotion("F1", stub),))
        self.assertEqual(out.sha, tl.git(repo, "rev-parse", "main"))
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F1 \|.*\| planned *\|$")
        self.assertIn("demoted F1: proven -> planned (stub: src/f1.rs:2)", tl.git(repo, "log", "-1", "--format=%b", "main"))

    def test_a_shared_file_holding_the_next_rows_keyed_markers_proves_the_row_and_the_next_one_builds(self):
        shared = rs("2", 'todo!("F3: index")', 'unimplemented!("F3: reindex")')
        repo = self.planned({"src/shared.rs": shared}, f2=", src/shared.rs", f3="F2")
        code, out, err = self.land(repo)
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: proven"), out + err)
        recs = {**self.state(repo)["functions"], "F3": {"status": "planned"}}
        fns = {f.id: f for f in drive.parse_functions(tl.git(repo, "show", "main:spec/FUNCTIONS.md"))}
        drv = Rows(stack_mode=stack.StackMode.OFF, st={"functions": recs}, fns=fns)  # stacked_starts = false
        self.assertTrue(stack.deps_ok(drv, SimpleNamespace(id="F3", blocking=["F2"])))

    def held_f3(self, main_files, branch=None, f2="", f3="F2"):
        """planned with F3 (deps `f3`), its proof test green on any tree, then F3 landed held on main."""
        repo = self.planned({"tests/acceptance/test_sub.py": SUB, **main_files}, branch=branch, f2=f2, f3=f3)
        land_held(repo, "F3")
        return repo

    def test_a_landing_that_would_prove_a_marked_held_row_is_refused(self):  # N48: the writer covers every row
        repo = self.held_f3({"src/shared.rs": rs('todo!("F3: index")')})
        self.assertIn("src/shared.rs:2", self.refused(repo, "F3 still holds stub markers: "))
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F3 \|.*\| held *\|$")  # untouched
        last = self.log(repo)[-1]  # N86: the refusal names the marked row and its marker, typed
        self.assertEqual((last["kind"], last["rule"], last["inputs"]), ("refuse", "stub-marker", ["F3: src/shared.rs:2"]))

    def test_a_polish_that_would_prove_a_marked_held_row_is_refused(self):
        repo = self.held_f3({"src/shared.rs": rs('todo!("F3: index")')})
        tl.git(repo, "checkout", "-q", "-b", "fn/P1")
        tl.write(repo, {"toy.py": tl.toy(extra="# polished\n")})  # a row file: no judge input, so F3 would prove
        tl.git(repo, "commit", "-q", "-am", "polish P1")
        tl.git(repo, "checkout", "-q", "main")
        before = tl.git(repo, "rev-parse", "main")
        with self.assertRaisesRegex(land.LandFail, r"^F3 still holds stub markers: src/shared.rs:2$"):
            land.land_polish(repo, "P1", "main", 120)
        self.assertEqual(tl.git(repo, "rev-parse", "main"), before)

    def marked_f2_held(self):
        """F2 held with a marker keyed to it, F3 held and green on F1 (on F2 the dep term would hold it DEPS,
        test_land_deps, and these cases are term 1's)."""
        repo = self.held_f3({"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F2: left")')}, f2=", src/f2.rs",
                            f3="F1")
        land_held(repo, "F2")
        return repo

    def test_reprove_sends_a_marked_row_back_to_planned_and_proves_the_rest(self):  # N48, N86: never refuses the sweep
        repo = self.marked_f2_held()
        out = land.reprove(repo, "main", 120)
        states = {r.row: r.state for r in out.rows}
        self.assertEqual(states["F2"], land.RowState(land.PLANNED, anchors.HeldWhy.STUB, ("src/f2.rs:2",)))
        self.assertEqual(states["F3"], land.RowState(land.PROVEN))
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "reprove: proven F3")
        self.assertIn("planned F2 (stub: src/f2.rs:2)", tl.git(repo, "log", "-1", "--format=%b", "main"))
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F2 \|.*\| planned *\|$")  # rebuilt
        state = land.apply_outcome({"functions": {}, "proven_history": []}, out)
        self.assertEqual((state["functions"]["F2"]["held_why"], state["functions"]["F2"]["held_names"]),
                         ("stub", ["src/f2.rs:2"]))

    def test_a_reprove_traces_a_refuse_event_naming_the_marked_row_and_its_marker(self):  # N86
        repo = self.marked_f2_held()
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                code = land.main_reprove(repo, argparse.Namespace(main="main", timeout=120, fid="", evidence=""))
        finally:
            land.drivelock.drop(land.lock_path(repo))
        self.assertEqual(code, 1)  # F2 is not proven: the sweep reports it, it never fails for it
        self.assertIn("F2 planned (stub: src/f2.rs:2)", printed.getvalue())
        ev, = [r for r in self.log(repo) if r.get("row") == "F2" and r["kind"] in ("refuse", "held")]
        self.assertEqual((ev["kind"], ev["event"], ev["rule"], ev["inputs"], ev["outcome"]),
                         ("refuse", "stub_refused", "stub-marker", ["F2: src/f2.rs:2"], "planned"))

    def test_reprove_of_one_marked_held_row_commits_it_planned(self):  # N86: the outcome and main's cell agree
        repo = self.planned({"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F2: left")')}, f2=", src/f2.rs")
        land_held(repo, "F2")
        before = tl.git(repo, "rev-parse", "main")
        out = land.reprove(repo, "main", 120, fids=["F2"])
        new = tl.git(repo, "rev-parse", "main")
        self.assertEqual(([(r.row, r.state.status, r.state.held_why) for r in out.rows], out.sha),
                         ([("F2", land.PLANNED, anchors.HeldWhy.STUB)], new))
        self.assertNotEqual(new, before)
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F2 \|.*\| planned *\|$")
        subject = tl.git(repo, "log", "-1", "--format=%s", "main")
        self.assertEqual(subject, "reprove: settle F2")
        self.assertEqual(land.land_subject(subject), land.LandSubject(land.LandKind.REPROVE, None, frozenset()))
        self.assertIn("planned F2 (stub: src/f2.rs:2)", tl.git(repo, "log", "-1", "--format=%b", "main"))
        self.assertEqual(land.hand_proven(repo, before, new, "land"), [])

    def test_reprove_of_one_marked_row_holds_it_and_moves_nothing(self):
        repo = self.planned({"toy.py": tl.toy(mul="a * b"), "src/f2.rs": rs('todo!("F2: left")')}, f2=", src/f2.rs")
        before = tl.git(repo, "rev-parse", "main")
        out = land.reprove(repo, "main", 120, fids=["F2"])
        self.assertEqual([(r.row, r.state.held_why) for r in out.rows], [("F2", anchors.HeldWhy.STUB)])
        self.assertEqual((out.sha, tl.git(repo, "rev-parse", "main")), (before, before))

    def test_reprove_of_a_planned_row_whose_proof_is_red_reports_it_planned(self):  # outcome == main's cell
        repo = self.make_repo()  # F2 planned, mul not built on main: its proof is red
        before = tl.git(repo, "rev-parse", "main")
        out = land.reprove(repo, "main", 120, fids=["F2"])
        row, = out.rows
        self.assertEqual((row.state, out.sha, tl.git(repo, "rev-parse", "main")), (land.RowState(land.PLANNED), before, before))
        self.assertRegex(tl.git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F2 \|.*\| planned *\|$")
        self.assertRegex(row.reason(), r"^red: tests/acceptance/test_mul.py::test_mul: ")

    def test_drive_validates_its_plan_against_main(self):  # N48: no plan_validate caller runs baseless
        done = subprocess.CompletedProcess([], 0, "PLAN OK 3 functions\n", "")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(drive, "run", return_value=done) as run, \
                mock.patch.object(drive.land_mod, "checked_out_at", return_value=d):
            me = SimpleNamespace(scripts=Path(d), repo=Path(d), main="trunk")
            self.assertEqual(drive.Driver.validate_static(me), "")
        self.assertEqual(run.call_args.args[0][-2:], ["--base", "trunk"])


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
