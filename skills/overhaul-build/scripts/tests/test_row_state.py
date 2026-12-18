"""RS1, the one owner of row state (parallel-build-core section 2): the FUNCTIONS cell is the store, a state.json record
keeps drive's stage only. A record's `proven` over a planned cell is unproven everywhere; an older record's proven or held
loads as planned; Driver.set refuses a row state; skill_lint.row_state refuses a record read or a row-state write outside
stack.py, and its recorded list over this checkout is empty.

Usage: py -3 tests/test_row_state.py"""
from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "tests"))
import test_drive as td  # noqa: E402  its toy repo; Toy has no tests of its own
import drive  # noqa: E402
import land  # noqa: E402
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


class History(unittest.TestCase):
    """proven_history ([[iso, n], ...], verdict's rate) counts the proven cells; stack.record_history is its one
    writer and records a count only when it changed."""

    def test_a_count_is_recorded_only_when_it_changed(self):
        st = {"proven_history": []}
        self.assertTrue(stack.record_history(st, 0))
        self.assertFalse(stack.record_history(st, 0))
        self.assertTrue(stack.record_history(st, 1))
        self.assertEqual([n for _, n in st["proven_history"]], [0, 1])
        self.assertTrue(all(isinstance(t, str) and t for t, _ in st["proven_history"]))

    def test_no_history_write_outside_stack(self):
        """An append/extend/insert on a `proven_history` subscript, or on a name bound to one, outside stack.py."""
        found = []
        for f in sorted(SKILLS.rglob("*.py")):
            if "tests" in f.relative_to(SKILLS).parts or f == SCRIPTS / "stack.py":
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                    continue
                hist = lambda n: isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and \
                    n.slice.value == "proven_history"  # noqa: E731
                bound = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign) and hist(n.value)
                         for t in n.targets if isinstance(t, ast.Name)}
                for n in ast.walk(fn):
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and \
                            n.func.attr in ("append", "extend", "insert") and \
                            (hist(n.func.value) or (isinstance(n.func.value, ast.Name) and n.func.value.id in bound)):
                        found.append(f"{f.relative_to(SKILLS).as_posix()}:{n.lineno}")
        self.assertEqual(sorted(set(found)), [])


class MarkProvenHistory(td.Toy):
    def test_mark_proven_records_the_count_of_the_cells_it_landed(self):
        """--mark-proven's reprove lands F1's cell on main: the history's last count is 1, never the stale 0 of
        cells read before the land (RS1 regression: mark_proven counted them unrefreshed)."""
        repo = self.make_repo(functions=td.CHAIN)
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        drv.record_proven()

        def reprove(repo_s, main, timeout, fids, evidence):
            spec = Path(repo_s) / "spec" / "FUNCTIONS.md"
            td.put(spec, stack.mark(spec.read_text(encoding="utf-8"), fids, land.PROVEN).text)
            td.git(Path(repo_s), "commit", "-qam", f"reprove: proven {' '.join(fids)}")
            sha = td.git(Path(repo_s), "rev-parse", main).strip()
            return land.LandOutcome(sha, (SimpleNamespace(row=fids[0], state=land.RowState(land.PROVEN)),), 1)

        evidence = self.root / "review-F1.txt"
        td.put(evidence, "PASS\n")
        with mock.patch.object(drive.land_mod, "reprove", reprove):
            drv.mark_proven("F1", evidence)
        self.assertEqual(drv.proven(), frozenset({"F1"}))
        self.assertEqual([n for _, n in drv.st["proven_history"]], [0, 1])
        self.assertEqual([n for _, n in self.state(repo)["proven_history"]], [0, 1])


class Records(unittest.TestCase):
    def test_an_older_record_s_proven_or_held_loads_as_planned(self):
        for old in ("proven", "held", "bogus", None):
            self.assertIs(stack.stage_of({"status": old}), stack.Stage.PLANNED, old)
        self.assertIs(stack.stage_of(None), stack.Stage.PLANNED)
        self.assertIs(stack.stage_of({"status": "landing"}), stack.Stage.LANDING)

    def test_drive_s_load_read_refuses_a_record_no_stage_names_never_planned(self):
        self.assertIs(stack.load_stage("F1", {"status": "landing"}), stack.Stage.LANDING)
        for old in ("proven", "held", None):  # the legacy row states load as planned (RS1)
            self.assertIs(stack.load_stage("F1", {"status": old}), stack.Stage.PLANNED, old)
        self.assertIs(stack.load_stage("F1", None), stack.Stage.PLANNED)
        with self.assertRaises(stack.RecordRefused) as got:
            stack.load_stage("F7", {"status": "landed"})
        e = got.exception
        self.assertEqual((e.fid, e.value, e.why), ("F7", "landed", stack.RecordWhy.NO_STAGE))
        self.assertIn("F7", str(e))
        self.assertIn("'landed'", str(e))

    def test_a_row_s_state_is_its_held_or_proven_cell_else_its_record_an_unknown_value_named(self):
        self.assertEqual([stack.row_state(c, {"status": "landing"}) for c in ("proven", "held", "planned", "", None)],
                         ["proven", "held", "landing", "landing", "landing"])
        self.assertEqual([stack.row_state("planned", {"status": s}) for s in ("proven", "held", None, "landed")],
                         ["planned", "planned", "planned", "landed"])  # "landed": no stage, so every count names it
        self.assertEqual(stack.row_state("planned", None), "planned")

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
