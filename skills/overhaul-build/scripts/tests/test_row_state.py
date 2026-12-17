"""RS1, the one owner of row state (parallel-build-core section 2): the FUNCTIONS cell is the store, a state.json record
keeps drive's stage only. A record's `proven` over a planned cell is unproven everywhere; an older record's proven or held
loads as planned; Driver.set refuses a row state; skill_lint.row_state refuses a record read or a row-state write outside
stack.py, and its recorded list over this checkout is empty.

Usage: py -3 tests/test_row_state.py"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "tests"))
import test_drive as td  # noqa: E402  its toy repo; Toy has no tests of its own
import drive  # noqa: E402
import periodic  # noqa: E402
import skill_lint  # noqa: E402
import stack  # noqa: E402

SKILLS = SCRIPTS.parents[1]
PLANTED = f"{skill_lint.SHARED}/scripts/planted.py"
ALLOW = {(f"{skill_lint.SHARED}/scripts/drive.py",
          "{'status': 'proven' if r in proven else '', 'module': g.module}")}  # M5g deletes it


def lint(text: str) -> list:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / PLANTED
        f.parent.mkdir(parents=True)
        f.write_text(text, encoding="utf-8")
        return skill_lint.row_state(Path(d), allow={})


class RecordOverCell(td.Toy):
    def test_a_record_proven_over_a_planned_cell_is_unproven(self):
        repo = self.make_repo(functions=td.CHAIN)
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        first = next(iter(drv.fns))
        drv.st["functions"][first]["status"] = "proven"  # an older record: the cell says planned
        self.assertIn(first, [f.id for f in drv.startable(set())])  # startable offers it
        self.assertEqual(drv.state(first), "planned")
        self.assertNotIn(first, drv.proven())
        self.assertFalse(periodic.Periodic(drv, {}).all_proven())


class CellsAfterALand(td.Toy):
    def test_a_landed_cell_is_read_though_the_plan_would_not_validate(self):
        """land.py's outcome is its cells on main (stack.mark): the after-land read takes them whatever plan_validate
        says of the plan, and only them; a plan change waits for reload (the toy plan never validates)."""
        repo = self.make_repo(functions=td.CHAIN)
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        spec = repo / "spec" / "FUNCTIONS.md"
        text = stack.mark(spec.read_text(encoding="utf-8"), ["F1"], "proven").text
        td.put(spec, text + "| F5 | 1 | alpha | - | `toy add 5 5` | tests/acceptance/test_f1.py::test_add "
                            "| src/alpha/f5.py | planned |\n")
        td.git(repo, "commit", "-qam", "land F1 (and a plan row the land never adds)")
        drv.refresh_cells()
        self.assertEqual(drv.proven(), frozenset({"F1"}))
        self.assertEqual(drv.state("F1"), "proven")
        self.assertNotIn("F5", drv.fns)  # cells only: a new row joins through reload
        log = repo / ".overhaul" / "log.jsonl"
        self.assertNotIn("reload_refused", log.read_text(encoding="utf-8") if log.is_file() else "")


class Records(unittest.TestCase):
    def test_an_older_record_s_proven_or_held_loads_as_planned(self):
        for old in ("proven", "held", "bogus", None):
            self.assertIs(stack.stage_of({"status": old}), stack.Stage.PLANNED, old)
        self.assertIs(stack.stage_of(None), stack.Stage.PLANNED)
        self.assertIs(stack.stage_of({"status": "landing"}), stack.Stage.LANDING)

    def test_driver_set_refuses_a_row_state(self):
        drv = drive.Driver.__new__(drive.Driver)
        drv.st = {"functions": {"F1": {"status": "planned"}}}
        for state in ("proven", "held"):
            with self.assertRaises(ValueError, msg=state):
                drv.set("F1", status=state)
        self.assertEqual(drv.st["functions"]["F1"]["status"], "planned")


class RowStateLint(unittest.TestCase):
    def test_a_planted_record_read_is_refused(self):
        got = lint('def f(st, d):\n    recs = st["functions"]\n    s = recs[d]["status"]\n    return s\n')
        self.assertEqual([(x.line, x.kind) for x in got], [(3, "record-read")], got)
        got = lint('def f(st):\n    return [r.get("status") for r in st["functions"].values()]\n')
        self.assertEqual([x.kind for x in got], ["record-read"], got)

    def test_a_planted_row_state_write_is_refused(self):
        got = lint('def f(st, d):\n    rec = st["functions"].setdefault(d, {})\n    rec["status"] = "proven"\n')
        self.assertEqual([(x.line, x.kind) for x in got], [(3, "state-write")], got)
        got = lint('def f(drv, d):\n    drv.set(d, status=land.HELD)\n')
        self.assertEqual([x.kind for x in got], ["state-write"], got)

    def test_a_stage_read_and_write_pass(self):
        self.assertEqual(lint('import stack\ndef f(st, d):\n    rec = st["functions"][d]\n    rec["status"] = "landing"\n'
                              '    return stack.stage_of(rec)\n'), [])

    def test_the_recorded_list_is_empty_and_the_allow_list_only_shrinks(self):
        self.assertEqual([str(f) for f in skill_lint.row_state(SKILLS)], [])
        self.assertLessEqual(set(skill_lint.STATE_ALLOW), ALLOW)


if __name__ == "__main__":
    unittest.main()
