"""PB18's dep term on the skill path (parallel-build-core section 2, J1 clauses 2-4 as M7 accepted them): a row is
proven only when every dep is proven, evaluated in dep order within one outcome; a FAIL waiting on a dep lands held
DEPS, uncharged; a DEPS row's own FAIL with every dep proven goes back to its builder (planned, charged) in that
commit; a plan commit re-planning a proven row demotes its proven dependants in that same commit, and the main guard
admits it. Every cell goes through stack.mark, the one status writer.
Run from the scripts dir:  py -3 -m unittest tests.test_dep_term
"""
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import drive  # noqa: E402
import land  # noqa: E402
import plan_land  # noqa: E402
from anchors import HeldWhy, IdWhy, Judge, JudgeCall, Ran, RanCall  # noqa: E402
from land import LandOutcome, RowLanding, RowState  # noqa: E402
from tests import test_land as tl  # noqa: E402

HEAD = tl.FUNCTIONS.split("| F1 |")[0]
CALL = JudgeCall("F2", Judge.UNCHANGED)
PASSED, FAILED = RanCall("F2", Ran.PASSED), RanCall("F2", Ran.FAILED, (("t.py::m", None),))
DEPS = RowState(land.HELD, HeldWhy.DEPS, ("F1",))


def table(f1="proven", f2="planned", f3=""):
    """F1 <- F2 <- F3 (F3 only when given a status); F3's test is test_add, green on any toy."""
    return (HEAD + f"| F1 | 1 | toy | - | toy.py | toy.py | `tests/acceptance/test_add.py::test_add` | {f1} |\n"
            f"| F2 | 1 | toy | F1 | toy.py | toy.py | `tests/acceptance/test_mul.py::test_mul` | {f2} |\n"
            + (f"| F3 | 1 | toy | F2 | toy.py | toy.py | `tests/acceptance/test_add.py::test_add` | {f3} |\n" if f3 else ""))


def cell(repo, fid, rev="main"):
    return land.parse_functions(tl.git(repo, "show", f"{rev}:spec/FUNCTIONS.md"))[fid]["status"]


class StateTest(unittest.TestCase):
    def test_the_dep_term_and_the_rework(self):
        cases = [(RowLanding(CALL, PASSED, unproven=("F1",)), DEPS),  # a dep stub's panic caught: still not proven
                 (RowLanding(CALL, FAILED, unproven=("F1",)), DEPS),  # its verdict waits on the dep, uncharged
                 (RowLanding(CALL, FAILED, unproven=("F1",), prior=HeldWhy.DEPS), DEPS),
                 (RowLanding(CALL, FAILED, prior=HeldWhy.DEPS), RowState(land.PLANNED, charged=True)),
                 (RowLanding(CALL, PASSED, prior=HeldWhy.DEPS), RowState(land.PROVEN)),
                 (RowLanding(CALL, FAILED), RowState(land.HELD, HeldWhy.NO_VERDICT, ("t.py::m: fail",))),  # as today
                 (RowLanding(CALL, RanCall("F2", Ran.NO_VERDICT, (("t.py::m", IdWhy.ABSENT),)), prior=HeldWhy.DEPS),
                  RowState(land.HELD, HeldWhy.NO_VERDICT, ("t.py::m: absent",)))]
        for landing, want in cases:
            self.assertEqual(landing.state, want, landing)

    def test_apply_outcome_charges_a_rework_and_records_the_demotions(self):
        state = {"functions": {"F2": {"status": "held", "attempts": 1, "held_why": "deps", "held_names": ["F1"]}},
                 "proven_history": []}
        out = LandOutcome("abc", (RowLanding(CALL, FAILED, prior=HeldWhy.DEPS),), 0,
                          {"F3": RowState(land.HELD, HeldWhy.DEPS, ("F2",))})
        land.apply_outcome(state, out)
        self.assertEqual(state["functions"]["F2"], {"status": "planned", "attempts": 2})
        self.assertEqual(state["functions"]["F3"], {"status": "held", "attempts": 0, "held_why": "deps",
                                                     "held_names": ["F2"]})


class DepLandTest(unittest.TestCase):
    """test_land's fixture (F1 <- F2, fn/F2 builds mul), its methods borrowed, not its tests."""
    make_repo, land, state, assert_failed = (tl.LandTest.make_repo, tl.LandTest.land, tl.LandTest.state,
                                             tl.LandTest.assert_failed)

    def plan(self, repo, rows, files=None, msg="plan: rows"):
        tl.write(repo, {"spec/FUNCTIONS.md": rows, **(files or {})})
        tl.git(repo, "add", "-A")
        tl.git(repo, "commit", "-q", "-m", msg)

    def test_a_passing_row_whose_dep_is_not_proven_lands_held_deps(self):
        repo = self.make_repo()
        self.plan(repo, table(f1="planned"))
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "land F2: held (deps)")
        self.assertEqual(cell(repo, "F2"), "held")
        rec = self.state(repo)["functions"]["F2"]
        self.assertEqual((rec["status"], rec["held_why"], rec["held_names"]), ("held", "deps", ["F1"]))

    def test_a_first_landing_fail_while_a_dep_is_not_proven_lands_held_deps_uncharged(self):
        repo = self.make_repo(branch={"toy.py": tl.toy(mul="a + b")})
        self.plan(repo, table(f1="planned"))
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        self.assertEqual((tl.git(repo, "log", "-1", "--format=%s", "main"), cell(repo, "F2")),
                         ("land F2: held (deps)", "held"))
        self.assertEqual(self.state(repo)["functions"]["F2"]["held_why"], "deps")

    def test_the_same_fail_with_every_dep_proven_is_refused_as_today(self):
        repo = self.make_repo(branch={"toy.py": tl.toy(mul="a + b")})
        before = tl.git(repo, "rev-parse", "main")
        code, out, _ = self.land(repo)
        self.assertEqual(tl.git(repo, "rev-parse", "main"), before)
        self.assertEqual(code, 1, out)
        self.assertIn("acceptance still red after merge", out)

    def test_reprove_proves_a_ready_deps_row_and_leaves_an_unready_one(self):
        repo = self.make_repo()
        self.plan(repo, table(f1="planned", f2="held"), {"toy.py": tl.toy(mul="a * b")})
        before = tl.git(repo, "rev-parse", "main")
        self.assertEqual(land.reprove(repo, "main", 120).rows, ())  # F1 not proven: F2 is not ready, nothing runs
        self.assertEqual(tl.git(repo, "rev-parse", "main"), before)
        self.plan(repo, table(f2="held"), msg="plan: F1 proven by another landing's re-evaluation")
        out = land.reprove(repo, "main", 120)
        self.assertEqual([(r.row, r.state) for r in out.rows], [("F2", RowState(land.PROVEN))])
        self.assertEqual((tl.git(repo, "log", "-1", "--format=%s", "main"), cell(repo, "F2")),
                         ("reprove: proven F2", "proven"))

    def test_a_held_chain_proves_in_one_run(self):
        repo = self.make_repo()
        self.plan(repo, table(f2="held", f3="held"), {"toy.py": tl.toy(mul="a * b")})
        land.reprove(repo, "main", 120)
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "reprove: proven F2 F3")
        self.assertEqual((cell(repo, "F2"), cell(repo, "F3")), ("proven", "proven"))

    def test_a_deps_row_fail_with_every_dep_proven_is_planned_in_that_commit_and_charged(self):
        repo = self.make_repo()
        self.plan(repo, table(f2="held"))  # main's toy has no mul: F2's own test fails
        out = land.reprove(repo, "main", 120)
        self.assertEqual([r.state for r in out.rows], [RowState(land.PLANNED, charged=True)])
        self.assertEqual((tl.git(repo, "log", "-1", "--format=%s", "main"), cell(repo, "F2")),
                         ("reprove: status F2", "planned"))
        state = land.apply_outcome({"functions": {"F2": {"status": "held", "attempts": 1}}, "proven_history": []},
                                   out)
        self.assertEqual(state["functions"]["F2"], {"status": "planned", "attempts": 2})

    def test_a_plan_commit_replanning_a_proven_row_demotes_its_dependants_in_that_commit(self):
        repo = self.make_repo()
        self.plan(repo, table(f2="proven", f3="proven"), {"toy.py": tl.toy(mul="a * b")})
        drive.install_guard(Path(repo))
        old = tl.git(repo, "rev-parse", "main")
        tl.git(repo, "checkout", "-q", "-b", "plan/replan")
        self.plan(repo, table(f1="planned", f2="proven", f3="proven"), msg="plan: re-plan F1")
        tl.git(repo, "checkout", "-q", "main")
        ok, line = plan_land.fast_forward(Path(repo), "plan/replan", "main", harness=False)  # a non-harness caller
        self.assertTrue(ok, line)
        self.assertEqual(tl.git(repo, "rev-parse", "main^"), old)  # one commit: the plan commit carries them
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "plan: re-plan F1")
        self.assertEqual(tl.git(repo, "rev-parse", "plan/replan"), tl.git(repo, "rev-parse", "main"))
        self.assertEqual([cell(repo, f) for f in ("F1", "F2", "F3")], ["planned", "held", "held"])

    def test_a_settled_plan_commit_lands_as_is(self):
        repo = self.make_repo()
        tl.git(repo, "checkout", "-q", "-b", "plan/x")
        self.plan(repo, table(f3="planned"), msg="plan: add F3")
        tip = tl.git(repo, "rev-parse", "plan/x")
        tl.git(repo, "checkout", "-q", "main")
        ok, line = plan_land.fast_forward(Path(repo), "plan/x", "main", harness=False)
        self.assertTrue(ok, line)
        self.assertEqual(tl.git(repo, "rev-parse", "main"), tip)


if __name__ == "__main__":
    unittest.main()
