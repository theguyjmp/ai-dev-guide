"""PB3: index_api.items_by_row (each stub item to the rows its markers name) and plan_validate's two item checks,
item ownership (one row per stub item) and interface completeness (every item a row calls on a dep exists).
Run from the scripts dir:  py -3 -m unittest tests.test_stub_items
"""
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import index_api  # noqa: E402
import plan_validate as pv  # noqa: E402
from tests.test_plan_validate import ARCH, OK, R1, R2, Base, r3, row, table  # noqa: E402

LIB = """pub struct Doc;

impl Doc {
    pub fn open(path: &str) -> Doc {
        todo!("F2: open")
    }
}

pub fn save(doc: &Doc) {
    let _ = || 1;
    todo!("F3: save")
}

pub fn both() {
    todo!()
}
"""


class ItemsByRow(unittest.TestCase):
    def index(self, owners, text=LIB):
        return index_api.items_by_row([("src/lib.rs", text)], owners)

    def test_keyed_markers_give_each_item_its_row(self):
        idx = self.index({"F2": ["src/lib.rs"]})
        self.assertEqual([(it.name, it.rows) for it in idx.items],
                         [("Doc::open", ("F2",)), ("save", ("F2",)), ("both", ("F2",))])
        self.assertEqual(idx.of("F2")[0].id, "src/lib.rs:4 Doc::open")
        self.assertEqual((idx.of("F2")[0].line, idx.of("F2")[0].end), (4, 6))
        self.assertEqual(idx.shared, ())

    def test_two_rows_in_one_file_own_disjoint_items(self):
        idx = self.index({"F2": ["src/lib.rs"], "F3": ["src/lib.rs"]})
        self.assertEqual({it.name: it.rows for it in idx.items},
                         {"Doc::open": ("F2",), "save": ("F3",), "both": ("F2", "F3")})
        self.assertEqual([it.name for it in idx.shared], ["both"])

    def test_two_keyed_markers_in_one_item_share_it(self):
        text = 'fn one() {\n    if x { todo!("F2") } else { todo!("F3: other") }\n}\n'
        self.assertEqual([it.rows for it in self.index({"F2": [], "F3": []}, text).shared], [("F2", "F3")])

    def test_no_marker_grammar_no_items(self):
        py = 'def f():\n    raise NotImplementedError("F2")\n'
        self.assertEqual(index_api.items_by_row([("src/a.py", py)], {"F2": ["src/a.py"]}).items, ())

    def test_index_lines_unchanged_by_the_span(self):
        it = index_api.items_of("src/lib.rs", LIB)[1]
        self.assertEqual((it["end"], index_api.line_of(it)),
                         (6, "src/lib.rs:4  pub method Doc::open(path: &str) -> Doc"))


SHARED_RS = "pub fn both() {\n    todo!()\n}\n"
CALC_ARCH = ARCH.replace("Paths: src/tiny.py", "Paths: src/tiny.py, src/calc.rs")


def calc_rows(f2_deps="F001"):
    """F001 and F002 both planned in module calc, both owning src/calc.rs; F003 waits on them."""
    return table(row(status="planned", files="src/tiny.py, src/calc.rs"),
                 row("F002", deps=f2_deps, entry="`tiny sub A B`", acc="tests/acceptance/test_calc.py::test_sub",
                     status="planned", files="src/tiny.py, src/calc.rs"), r3())


class PlanChecks(Base):
    def test_clean_plan_still_passes(self):
        self.assertEqual(pv.validate(self.make(cycles=OK, entry_lint=OK)), ([], 3))

    def test_a_shared_stub_item_is_refused_naming_item_and_rows(self):
        arch = CALC_ARCH.replace("calls calc.add, calc.sub", "calls calc.sub")
        root = self.make(calc_rows(), arch=arch, cycles=OK, entry_lint=OK)
        (root / "src/calc.rs").write_text(SHARED_RS, encoding="utf-8")
        self.assertTrue(self.has(self.problems(root), "stub item src/calc.rs:1 both", "rows F001, F002",
                                 "one row owns"))
        self.assertEqual([p for p in self.problems(root) if "stub item" in p or "calls" in p], [
            "spec/FUNCTIONS.md: stub item src/calc.rs:1 both is claimed by rows F001, F002: one row owns a stub item "
            "(key its marker with that row's id, or split the item)"])

    def test_keyed_markers_in_one_file_are_not_shared(self):
        root = self.make(calc_rows(), arch=CALC_ARCH, cycles=OK, entry_lint=OK)
        (root / "src/calc.rs").write_text('fn a() {\n    todo!("F001")\n}\n\nfn b() {\n    todo!("F002: b")\n}\n',
                                          encoding="utf-8")
        self.assertFalse([p for p in self.problems(root) if "stub item" in p])

    def test_a_missing_called_item_is_refused_naming_call_and_dep_rows(self):
        arch = CALC_ARCH.replace("calls calc.add, calc.sub", "calls calc.sub, calc.mul")
        root = self.make(calc_rows(), arch=arch, cycles=OK, entry_lint=OK)
        (root / "src/calc.rs").write_text('fn a() {\n    todo!("F001")\n}\n', encoding="utf-8")
        self.assertEqual([p for p in self.problems(root) if "calls" in p], [
            "spec/FUNCTIONS.md:7 F003: calls calc.mul on F001, F002, but no item of src/calc.rs, src/tiny.py defines "
            "it: the plan commit lands the stub signature of every item a row calls on a dep"])

    def test_a_call_into_a_module_with_a_proven_dep_is_not_judged(self):
        arch = ARCH.replace("calls calc.add, calc.sub", "calls calc.add, calc.mul")
        self.assertEqual(self.problems(self.make(arch=arch, cycles=OK, entry_lint=OK)), [])

    def test_free_text_and_non_dep_calls_are_not_judged(self):
        arch = ARCH.replace("calls calc.add, calc.sub", "calls `report`, nothing new, ->, other.thing")
        self.assertEqual(self.problems(self.make(arch=arch, cycles=OK, entry_lint=OK)), [])

    def test_call_names(self):
        self.assertEqual(pv.call_names("edit a after b; calls m::{x, y::Z}, `calc.add()`, nothing new, ->; test t"),
                         ["m::x", "m::y::Z", "calc.add"])
        items = index_api.items_of("src/lib.rs", LIB)
        self.assertTrue(pv.defines(items, "core::Doc::open"))
        self.assertFalse(pv.defines(items, "core::Other::open"))
        self.assertTrue(pv.defines(items, "core::save"))


if __name__ == "__main__":
    unittest.main()
