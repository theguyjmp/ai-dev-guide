"""layers.py: the run's layers from a FUNCTIONS table's deps cells only; proven rows are no predecessors; a loop exits 2.

  py -3 tests/test_layers.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import layers  # noqa: E402

HEAD = "# Functions\n\n| id | phase | module | deps | entry | acceptance | files | status |\n" \
       "|----|-------|--------|------|-------|------------|-------|--------|\n"


def row(rid, deps, status="planned"):
    return f"| {rid} | 1 | a | {deps} | `a {rid}` | tests/acceptance/test_{rid}.py::t | src/{rid}.py | {status} |\n"


SPEC = HEAD + row("F1", "-", "proven") + row("F2", "F1") + row("F3", "F2") + row("F4", "F2, F3") + row("F5", "F9x") \
    + row("F6", "F7") + row("F7", "F1") + row("F9x", "-")


class Layers(unittest.TestCase):
    def test_default_run_is_every_planned_row_and_proven_deps_are_no_predecessor(self):
        out = layers.plan(SPEC, None, [], [])
        self.assertEqual(sorted(out["rows"]), ["F2", "F3", "F4", "F5", "F6", "F7", "F9x"])
        self.assertEqual(out["rows"]["F2"], {"layer": 0, "start": "root", "stack_on": [], "met": [], "last": []})
        self.assertEqual(out["rows"]["F4"]["layer"], 2)
        self.assertEqual(out["rows"]["F4"]["stack_on"], ["F2", "F3"])

    def test_met_and_move_rows(self):
        out = layers.plan(SPEC, None, ["F9x"], ["F7"])
        self.assertEqual(out["rows"]["F5"], {"layer": 1, "start": "stack", "stack_on": [], "met": ["F9x"], "last": []})
        self.assertEqual(out["rows"]["F6"], {"layer": 0, "start": "root", "stack_on": [], "met": [], "last": ["F7"]})
        self.assertNotIn("F7", out["rows"])
        self.assertEqual(out["counts"], [2, 2, 1])

    def test_a_loop_exits_2_naming_it(self):
        path = Path(tempfile.mkdtemp(prefix="aao-layers-")) / "FUNCTIONS.md"
        path.write_text(HEAD + row("F1", "F2") + row("F2", "F1"), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(layers.main([str(path)]), 2)
        self.assertIn("F1 -> F2 -> F1", err.getvalue())

    def test_cli_prints_json(self):
        path = Path(tempfile.mkdtemp(prefix="aao-layers-")) / "FUNCTIONS.md"
        path.write_text(SPEC, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(layers.main([str(path), "--rows", "F2,F3"]), 0)
        self.assertEqual(json.loads(out.getvalue())["counts"], [1, 1])


if __name__ == "__main__":
    unittest.main()
