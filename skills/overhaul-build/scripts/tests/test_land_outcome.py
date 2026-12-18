"""The landing's typed outcome (judge-files J1, the fix-8 and fix-9 rulings): RowLanding.state maps the judge's
verdict and the per-id run onto proven, planned or held (typed by anchors.HeldWhy, N1a); apply_outcome is the one
writer of a landing's row states in state.json; held_rows reads them back, from git when state.json is gone.
Run from the scripts dir:  py -3 -m unittest tests.test_land_outcome
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import land  # noqa: E402
from anchors import HeldWhy, IdWhy, Judge, JudgeCall, Ran, RanCall  # noqa: E402
from land import LandOutcome, RowLanding, RowState  # noqa: E402

PASSED = RanCall("F1", Ran.PASSED)
NONE = RanCall("F1", Ran.NO_VERDICT, (("t.rs::a", IdWhy.ABSENT),))


class StateTest(unittest.TestCase):
    def test_the_one_rule(self):
        cases = [(JudgeCall("F1", Judge.UNCHANGED), PASSED, RowState(land.PROVEN)),
                 (JudgeCall("F1", Judge.NO_PROOF_TEST), PASSED, RowState(land.PLANNED)),
                 (JudgeCall("F1", Judge.INPUT_CHANGE, frozenset({"file:build.rs"})), PASSED,
                  RowState(land.HELD, HeldWhy.INPUTS, ("file:build.rs",))),
                 (JudgeCall("F1", Judge.UNKNOWN), PASSED, RowState(land.HELD, HeldWhy.INPUTS)),
                 (JudgeCall("F1", Judge.UNCHANGED), NONE, RowState(land.HELD, HeldWhy.NO_VERDICT, ("t.rs::a: absent",)))]
        for call, ran, want in cases:
            self.assertEqual(RowLanding(call, ran).state, want, call.verdict)


class ApplyOutcomeTest(unittest.TestCase):
    def test_writes_held_with_its_reason_then_proven(self):
        state = {"functions": {"F1": {"status": "planned", "attempts": 1}}, "proven_history": []}
        held = LandOutcome("abc", (RowLanding(JudgeCall("F1", Judge.INPUT_CHANGE, frozenset({"toml:commands.test"})), PASSED),), 0)
        land.apply_outcome(state, held)
        self.assertEqual(state["functions"]["F1"], {"status": "held", "attempts": 1, "held_why": "inputs",
                                                     "held_names": ["toml:commands.test"]})
        self.assertEqual(state["proven_history"], [])
        land.apply_outcome(state, LandOutcome("def", (RowLanding(JudgeCall("F1", Judge.UNCHANGED), PASSED),), 3))
        self.assertEqual(state["functions"]["F1"], {"status": "proven", "attempts": 1})
        self.assertEqual(state["proven_history"][-1][1], 3)  # FUNCTIONS' proven cells


class HeldRowsTest(unittest.TestCase):
    def test_from_state_and_from_main_when_state_is_gone(self):
        with tempfile.TemporaryDirectory() as repo:
            git = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True,  # noqa: E731
                                            check=True).stdout.strip()
            git("init", "-q", "-b", "main")
            git("config", "user.email", "t@e.x")
            git("config", "user.name", "t")
            fn = Path(repo, "spec/FUNCTIONS.md")
            fn.parent.mkdir()
            fn.write_text("| id | status | acceptance |\n|---|---|---|\n| F1 | planned | t.rs::a |\n"
                          "| F2 | planned | t.rs::b |\n| F3 | proven | t.rs::c |\n| F-4.x | planned | t.rs::d |\n", encoding="utf-8")
            git("add", "-A")
            git("commit", "-qm", "plan: F1 F2 F3")
            for subject in ("land F1: merge main into fn/F1", "land F1: held (inputs)", "land F2: proven",
                            "land F-4.x: held (no_verdict)"):
                git("commit", "-q", "--allow-empty", "-m", subject)
            rows = land.parse_functions(fn.read_text(encoding="utf-8"))
            empty = {"functions": {}, "proven_history": []}
            self.assertEqual(land.held_rows(repo, empty, "main", rows), {"F1", "F-4.x"})
            recorded = {"functions": {"F1": {"status": "planned"}, "F2": {"status": "held"}}, "proven_history": []}
            self.assertEqual(land.held_rows(repo, recorded, "main", rows), {"F2", "F-4.x"})  # F-4.x: no record


class FakeClock:
    """wait_stack's injected clock: sleep advances it, so a wait is counted in polls, never timed on the wall."""
    def __init__(self):
        self.now, self.sleeps = 0.0, 0

    def __call__(self):
        return self.now

    def sleep(self, secs):
        self.now, self.sleeps = self.now + secs, self.sleeps + 1


class StackedLandTest(unittest.TestCase):
    """judge4 P2-2: a held lower ends the upper's wait at once and never lets it skip its regate."""
    def test_a_held_lower_ends_the_wait_at_once_a_planned_one_waits_the_timeout(self):
        with tempfile.TemporaryDirectory() as repo:
            git = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True,  # noqa: E731
                                            check=True).stdout.strip()
            git("init", "-q", "-b", "main")
            git("config", "user.email", "t@e.x")
            git("config", "user.name", "t")
            fn = Path(repo, "spec/FUNCTIONS.md")
            fn.parent.mkdir()
            fn.write_text("| id | status | acceptance |\n|---|---|---|\n| F1 | planned | t.rs::a |\n"
                          "| F2 | planned | t.rs::b |\n", encoding="utf-8")
            git("add", "-A")
            git("commit", "-qm", "plan: F1 F2")
            git("commit", "-q", "--allow-empty", "-m", "land F1: held (inputs)")
            for stack, sleeps in ((["F1"], 0), (["F1", "F2"], 10)):
                clock = FakeClock()
                land.wait_stack(repo, "main", "spec/FUNCTIONS.md", stack, land.tracelog.Cursor(), 5.0, clock, clock.sleep)
                self.assertEqual(clock.sleeps, sleeps, stack)

    def test_stack_ok_counts_only_the_stacked_rows_that_landed_proven(self):
        before = {"F1": {"status": "planned"}, "F2": {"status": "planned"}, "F3": {"status": "proven"}}
        both = {**before, "F1": {"status": "proven"}, "F2": {"status": "proven"}}
        held = {**before, "F1": {"status": "proven"}}  # F2 landed held: its cell stays planned
        self.assertTrue(land.stack_ok(before, both, ["F1", "F2"]))
        self.assertFalse(land.stack_ok(before, held, ["F1", "F2"]))
        self.assertFalse(land.stack_ok(before, {**both, "F4": {"status": "proven"}}, ["F1", "F2"]))
        self.assertFalse(land.stack_ok(before, before, []))


class OneTypeTest(unittest.TestCase):
    def test_land_defines_no_held_reason_body(self):
        self.assertEqual(anchors.held_reason_types((SCRIPTS / "land.py").read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
