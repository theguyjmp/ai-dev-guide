"""PB4s (parallel-build-hosts 2.1): stacked_starts = "stubs" builds a row on every dep whose called items are on main
(a stub signature or landed code), merging nothing; `buildable` gains `stubbed`, StackBase a `stub` kind that
stack.check keeps live until its dep parks; drive refuses stubs under the phase barrier. `off` and `reviewed` are
PB4's rule unchanged. The item index is PB3's (stack.CalledItems, faked here; SEAM(PB3) in stack.NoItemIndex).
Usage: py -3 -m unittest tests.test_stubs_mode"""
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stacked as ts  # noqa: E402  its toy repo, fake builder start and reviewed helper
from test_drive import drive, git  # noqa: E402
import stack  # noqa: E402
from stack import BaseKind as K, DepState as S, StackMode as M  # noqa: E402

STUBS = 'stacked_starts = "stubs"\nphase_barrier = false'


class FakeItems:
    """stack.CalledItems over a fixed table {row: {dep: called items on main}}; asks are recorded."""

    def __init__(self, table):
        self.table, self.asked = table, []

    def on_main(self, row, deps):
        self.asked.append(row)
        return dict(self.table.get(row, {}))


ALL_ON_MAIN = {"F2": {"F1": True}, "F3": {"F2": True}, "F4": {"F1": True}}


class Pure(unittest.TestCase):
    def test_stubs_admits_a_dep_only_by_its_called_items(self):
        self.assertTrue(stack.buildable({"A": S.PLANNED, "B": S.REVIEWED}, M.STUBS, {"A": True, "B": True}))
        self.assertFalse(stack.buildable({"A": S.PLANNED, "B": S.REVIEWED}, M.STUBS, {"A": True}))  # B's not on main
        self.assertFalse(stack.buildable({"A": S.PLANNED}, M.STUBS))  # no index: nothing is known on main
        self.assertTrue(stack.buildable({"A": S.HELD}, M.STUBS, {"A": True}))  # landed code is on main
        self.assertEqual(stack.stacked_deps({"A": S.REVIEWED, "B": S.PLANNED}, M.STUBS), [])  # nothing merged

    def test_off_and_reviewed_ignore_stubbed_on_every_combination(self):
        for a, b, mode in itertools.product(S, S, (M.OFF, M.REVIEWED)):
            deps = {"A": a, "B": b}
            for stubbed in ({"A": True, "B": True}, {"A": False}, {}):
                self.assertEqual(stack.buildable(deps, mode, stubbed), stack.buildable(deps, mode), (a, b, mode))

    def test_stubs_loads_and_its_base_is_typed(self):
        self.assertIs(M.load("stubs"), M.STUBS)
        rec = {}
        on = [stack.StackBase("F1", S.REVIEWED, "abc"), stack.StackBase("F2", K.STUB, "def")]
        stack.keep(rec, on)
        self.assertEqual(rec["stacked_on"]["F2"], {"kind": "stub", "sha": "def"})
        self.assertEqual(stack.bases(rec), on)
        self.assertEqual(stack.merged(rec), on[:1])  # a stub base merged nothing

    def test_stubs_under_the_barrier_is_refused_with_its_reason(self):
        no = stack.mode_refusal(M.STUBS, True)
        self.assertIsInstance(no, stack.ModeRefused)
        self.assertEqual(no.keys, ('stacked_starts = "stubs"', "phase_barrier = true"))
        self.assertEqual([stack.mode_refusal(m, b) for m, b in itertools.product(M, (True, False))
                          if (m, b) != (M.STUBS, True)], [None] * 5)


class StubsToy(ts.StackedToy):
    def stubs(self, table=ALL_ON_MAIN, functions=ts.td.CHAIN):
        drv = self.driver(functions, STUBS)
        drv.items = FakeItems(table)
        return drv

    def test_a_chain_starts_every_row_at_once(self):
        drv = self.stubs()
        self.assertEqual({f.id for f in drv.startable(set())}, {"F1", "F2", "F3", "F4"})
        self.assertEqual({f.id for f in drv.ready()}, {"F1", "F2", "F3", "F4"})
        for mode, want in ((M.OFF, {"F1"}), (M.REVIEWED, {"F1"})):
            drv.stack_mode = mode
            self.assertEqual({f.id for f in drv.startable(set())}, want, mode)  # PB4's set on the same fixture

    def test_a_dep_whose_called_item_is_not_on_main_does_not_admit(self):
        drv = self.stubs({"F2": {"F1": False}, "F3": {"F2": True}})
        self.assertEqual({f.id for f in drv.startable(set())}, {"F1", "F3"})  # F4's items unknown: not on main

    def test_off_and_reviewed_never_ask_the_index(self):
        for extra in ("", ts.STACKED):
            drv = self.driver(ts.td.CHAIN, extra)
            drv.items = FakeItems(ALL_ON_MAIN)
            self.assertEqual({f.id for f in drv.startable(set())}, {"F1"}, extra)
            self.assertEqual(drv.items.asked, [], extra)

    def test_drive_refuses_stubs_under_the_barrier(self):
        for extra in ('stacked_starts = "stubs"', 'stacked_starts = "stubs"\nphase_barrier = true'):
            repo = self.make_repo(functions=ts.td.CHAIN, harness_extra=extra)
            with self.assertRaises(drive.DriveError) as e:
                drive.Driver(repo, drive.load_config(repo))
            self.assertIn('stacked_starts = "stubs" with phase_barrier = true', str(e.exception))

    def test_a_row_starts_on_a_stub_base_and_merges_nothing(self):
        drv = self.stubs()
        main = git(self.repo, "rev-parse", "main").strip()
        wt = self.started(drv, "F2")
        rec = drv.st["functions"]["F2"]
        self.assertEqual(rec["stacked_on"], {"F1": {"kind": "stub", "sha": main}})
        self.assertEqual(git(wt, "rev-parse", "HEAD").strip(), main)  # nothing merged
        self.assertEqual(stack.base(drv, "F2"), "")  # its own diff is main...branch
        self.reviewed(drv, "F2")
        self.assertTrue(stack.landable(drv, "F2"))  # nothing to wait for: proof is the writer's, never here

    def test_check_keeps_a_stub_base_live_until_its_dep_parks(self):
        drv = self.stubs()
        recs = drv.st["functions"]
        self.started(drv, "F2")
        for st in ("planned", "building", "review", "landing", "held", "proven"):
            recs["F1"]["status"] = st
            self.assertFalse(stack.check(drv), st)
            self.assertEqual(recs["F2"]["status"], "building", st)
        recs["F1"]["status"] = "needs-plan"
        self.assertTrue(stack.check(drv))
        self.assertEqual((recs["F2"]["status"], recs["F2"]["attempts"]), ("planned", 0))
        self.assertNotIn("stacked_on", recs["F2"])


if __name__ == "__main__":
    unittest.main()
