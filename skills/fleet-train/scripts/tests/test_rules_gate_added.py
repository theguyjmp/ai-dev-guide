"""rules_gate.row_plan_problems passes check_stubs the rows the plan adds (parallel-build PB12 commit 2): an unkeyed
stub marker in an added row is refused, never one in a row of an unchanged FUNCTIONS; markers are keyed by every row
id of the plan, not only the rows the diff reaches. Run from the tests dir:  py -3 -m unittest test_rules_gate_added
"""
import test_rules_gate as t

ADDED = "spec/FUNCTIONS.md R6: unkeyed stub at crates/a/src/six.rs in a row this plan adds"  # stub_lines drops :N


class AddedRows(t.Base):
    row_plan = t.RowPlan.row_plan

    def test_an_unchanged_functions_adds_no_row(self):  # was_rows is {} then: not the base table
        other = "pub fn f() -> u32 {\n    unimplemented!()\n}\n"
        self.assertEqual(self.row_plan({"crates/a/src/one.rs": other}, landing=()), [])

    def test_an_unkeyed_marker_in_an_added_row_is_refused(self):
        p = self.row_plan({"spec/FUNCTIONS.md": t.FNS + t.fn_row("R6", "planned", "crates/a/src/six.rs"),
                           "crates/a/src/six.rs": t.STUB}, landing=())
        self.assertTrue(len(p) == 1 and ADDED in p[0] and 'todo!("R6: ...")' in p[0], p)

    def test_a_keyed_marker_in_an_added_row_passes(self):
        six = 'pub fn f() -> u32 {\n    todo!("R6: build")\n}\n'
        self.assertEqual(self.row_plan({"spec/FUNCTIONS.md": t.FNS + t.fn_row("R6", "planned", "crates/a/src/six.rs"),
                                        "crates/a/src/six.rs": six}, landing=()), [])

    def test_a_marker_keyed_to_a_row_the_diff_does_not_reach_is_keyed(self):
        six = 'pub fn f() -> u32 {\n    todo!("R6: build")\n}\n\npub fn g() -> u32 {\n    todo!("R3: later")\n}\n'
        self.assertEqual(self.row_plan({"spec/FUNCTIONS.md": t.FNS + t.fn_row("R6", "planned", "crates/a/src/six.rs"),
                                        "crates/a/src/six.rs": six}, landing=()), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
