"""The one FUNCTIONS reader (fntable): every decided case of tests/fixtures/fntable.json, the raising accessors and
the one cell rewrite. Run from the scripts dir:  py -3 -m unittest tests.test_fntable
"""
import json
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import fntable  # noqa: E402
from fntable import FnTableError, ProblemKind  # noqa: E402

CASES = json.loads((SCRIPTS / "tests" / "fixtures" / "fntable.json").read_text(encoding="utf-8"))["cases"]
HEAD = "| id | phase | module | deps | entry | acceptance | status |\n|---|---|---|---|---|---|---|\n"


class FixtureCases(unittest.TestCase):
    def test_every_case(self):
        for case in CASES:
            with self.subTest(case["name"]):
                t = fntable.read(case["text"])
                self.assertEqual([(p.line, p.kind.name) for p in t.problems], [tuple(p) for p in case["problems"]])
                self.assertEqual([(r.id, r.line, r.status) for r in t.rows],
                                 [(r["id"], r["line"], r["status"]) for r in case["rows"]])
                for want, got in zip(case["rows"], t.rows):
                    for name, text in want.get("cells", {}).items():
                        self.assertEqual(got.cell(name), text, name)
                if "header_lines" in case:
                    self.assertEqual(list(t.header_lines), case["header_lines"])
                if "set" in case:
                    s = case["set"]
                    row = next(r for r in t.rows if r.id == s["id"])
                    self.assertEqual(fntable.set_cell(case["text"], row, s["cell"], s["value"]), case["after"])


class Accessors(unittest.TestCase):
    def test_require_and_by_id_raise_on_any_problem(self):
        for case in CASES:
            with self.subTest(case["name"]):
                t = fntable.read(case["text"])
                if t.problems:
                    with self.assertRaises(FnTableError) as e:
                        t.by_id()
                    self.assertIn(f"line {t.problems[0].line + 1}", str(e.exception))
                    self.assertRaises(FnTableError, t.require)
                else:
                    self.assertEqual(list(t.by_id()), [r.id for r in t.rows])

    def test_header_of_names_each_rows_table(self):
        text = HEAD + "| F01 | 1 | m | - | f | a | planned |\n\n" + HEAD + "| F02 | 1 | m | - | f | a | planned |\n"
        t = fntable.read(text)
        self.assertEqual([t.header_of(r) for r in t.rows], [0, 4])

    def test_cells_splits_unescaped_pipes_only(self):
        self.assertEqual(fntable.cells("| a | b\\|c | `d` |"), ["a", "b|c", "`d`"])
        self.assertEqual(fntable.cells("a | b | c"), ["a", "b", "c"])
        self.assertTrue(fntable.is_separator(fntable.cells("|:--|--:|---|")))
        self.assertFalse(fntable.is_separator(fntable.cells("| - | a |")))

    def test_set_cell_escapes_a_pipe_and_refuses_a_stale_row(self):
        text = HEAD + "| F01 | 1 | m | - | f | a | planned |\n"
        row = fntable.read(text).rows[0]
        new = fntable.set_cell(text, row, "entry", "g(|x|)")
        self.assertEqual(fntable.read(new).rows[0].cell("entry"), "g(|x|)")
        self.assertRaises(FnTableError, fntable.set_cell, text.replace("| f |", "| ff |"), row, "status", "proven")
        self.assertRaises(FnTableError, fntable.set_cell, text, row, "notes", "x")

    def test_problem_kinds_are_closed(self):
        self.assertEqual({k.name for k in ProblemKind},
                         {"NO_TABLE", "DUP_COLUMN", "CELL_COUNT", "DUP_ID", "DECORATED", "ORPHAN_ROW"})


if __name__ == "__main__":
    unittest.main()
