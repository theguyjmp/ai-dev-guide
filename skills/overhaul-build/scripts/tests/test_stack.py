"""stack.layer_preds and stack.layers (the all-at-once skill's layers): a row's predecessors are its spec deps among
the run's rows, never git ancestry (a row laid as a root by history ran on stubs and handed back blocked-on); met rows
count as layer 0; a move-row dep is flagged, never waited on; a loop refuses, named.

  py -3 tests/test_stack.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import stack  # noqa: E402

DEPS = {"A1": [], "B1": ["A1"], "B2": ["A1", "X9"], "C1": [], "C2": ["C1", "B1"], "D1": ["B1", "B2"],
        "E1": [], "E2": ["E1", "P7"], "G1": ["G2"], "G2": ["M1"], "M1": ["B1"]}
RUN = ["B1", "B2", "C1", "C2", "D1", "E1", "E2", "G1", "G2", "M1"]
P = stack.layer_preds(DEPS, RUN, met={"B2"}, last={"M1"})
L = stack.layers(P)


class Layers(unittest.TestCase):
    def test_every_run_row_is_laid_but_met_and_move_rows(self):
        self.assertEqual(sorted(P), sorted(set(RUN) - {"B2", "M1"}))

    def test_predecessors_are_spec_deps_among_laid_rows(self):
        self.assertEqual(P["C2"], stack.Preds(("C1", "B1")))
        self.assertEqual(L["C2"], 1)

    def test_a_dep_outside_the_run_is_no_predecessor(self):
        self.assertEqual(P["B1"], stack.Preds())
        self.assertEqual(P["E2"], stack.Preds(("E1",)))
        self.assertEqual((L["B1"], L["E2"]), (0, 1))

    def test_a_met_dep_counts_as_layer_zero(self):
        self.assertEqual(P["D1"], stack.Preds(("B1",), ("B2",)))
        self.assertTrue(P["D1"].stacked)
        self.assertEqual(L["D1"], 1)

    def test_a_move_row_dep_is_flagged_never_waited_on(self):
        self.assertEqual(P["G2"], stack.Preds((), (), ("M1",)))
        self.assertFalse(P["G2"].stacked)
        self.assertEqual((L["G2"], L["G1"]), (0, 1))

    def test_roots(self):
        self.assertEqual([r for r in sorted(P) if not P[r].stacked], ["B1", "C1", "E1", "G2"])

    def test_a_long_chain_needs_no_recursion(self):
        n = 5000
        deps = {f"R{i}": [f"R{i - 1}"] if i else [] for i in range(n)}
        self.assertEqual(stack.layers(stack.layer_preds(deps, deps))[f"R{n - 1}"], n - 1)

    def test_a_loop_refuses_naming_it(self):
        loop = stack.layer_preds({"A": ["B"], "B": ["A"]}, ["A", "B"])
        with self.assertRaises(stack.LayerLoop) as e:
            stack.layers(loop)
        self.assertIn("A -> B -> A", str(e.exception))


if __name__ == "__main__":
    unittest.main()
