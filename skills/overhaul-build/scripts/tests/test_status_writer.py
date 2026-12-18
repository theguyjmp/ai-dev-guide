"""PB18 (parallel-build-core section 2), the stack-level cases: stack.mark is the one status writer, settling the
whole table in the text it writes; stack.settle demotes a proven row whose dep is not proven (term 2, DEPS) or whose
code holds a stub keyed to it (term 1); stack.ready_held is which held rows a gate runs, transitively. All pure. An
AST check (skill_lint.status_writes) finds no status set_cell outside stack.mark. A reported row outcome is the cell
main holds after the step: land.outcome_at, the one LandOutcome constructor, refuses any other (an AST check keeps it
the only one).
Usage: py -3 -m unittest tests.test_status_writer"""
from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import fntable  # noqa: E402
import land  # noqa: E402
import skill_lint  # noqa: E402
import stack  # noqa: E402
from anchors import HeldWhy  # noqa: E402
from stack import Hold, MarkSettings  # noqa: E402

SKILLS = SCRIPTS.parents[1]
HARNESS = MarkSettings(held_as="planned")  # the harness path: HELD is RowProof's, the cell stays planned
# STATUS_ALLOW's ceiling: empty since land.set_status moved onto stack.mark (PB18-2). It never grows back.
TODAY: frozenset[tuple[str, str]] = frozenset()  # every status writer is stack.mark


def spec(*rows: tuple[str, str, str], needs: dict[str, str] | None = None) -> str:
    """A FUNCTIONS text of (id, deps, status) rows; `needs` adds the needs column."""
    cols = ["id", "deps", "status"] + (["needs"] if needs is not None else [])
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for fid, deps, status in rows:
        lines.append(f"| {fid} | {deps} | {status} |" + (f" {needs.get(fid, '-')} |" if needs is not None else ""))
    return "# Functions\n\n" + "\n".join(lines) + "\n"


def cells(text: str) -> dict[str, str]:
    return {r.id: r.status for r in fntable.read(text).require().rows}  # N32: read through fntable


def chain(n: int, status: str, base: str = "proven") -> str:
    """F00 (`base`), then F01..Fn, each on the one before, every one `status`."""
    return spec(("F00", "-", base), *((f"F{k:02}", f"F{k - 1:02}", status) for k in range(1, n + 1)))


class Writer(unittest.TestCase):
    def test_a_chain_landed_in_one_candidate_proves_together(self):
        text = spec(("A", "-", "planned"), ("B", "A", "planned"), ("C", "B", "planned"), ("D", "X", "planned"),
                    ("X", "-", "planned"))
        got = stack.mark(text, ["C", "B", "A"], "proven")
        self.assertEqual(got.marked, ("A", "B", "C"))
        self.assertEqual(cells(got.text), {"A": "proven", "B": "proven", "C": "proven", "D": "planned", "X": "planned"})
        self.assertEqual((dict(got.kept.held), bool(got.demoted)), ({}, False))

    def test_dep_order_inside_one_outcome(self):
        text = spec(("A", "-", "planned"), ("B", "A", "planned"), ("C", "B, E", "planned"), ("E", "-", "planned"))
        for ids in (["C", "B", "A"], ["A", "C", "B"], ["B", "A", "C"]):  # the given order never matters
            got = stack.mark(text, ids, "proven")
            self.assertEqual(got.marked, ("A", "B"), ids)
            self.assertEqual(dict(got.kept.held), {"C": Hold(HeldWhy.DEPS, ("E",))}, ids)
            self.assertEqual(cells(got.text), {"A": "proven", "B": "proven", "C": "held", "E": "planned"}, ids)
        self.assertEqual(stack.dep_order({"C": ("B", "E"), "B": ("A",), "A": (), "E": ()}), ["A", "B", "E", "C"])

    def test_a_held_chain_of_eleven_rows_proves_in_one_evaluation(self):
        text = chain(11, "held")
        t = stack.table(text)
        ready = stack.ready_held(t.cells, t.deps, [])
        self.assertEqual(ready, {f"F{k:02}" for k in range(1, 12)})  # transitive: every level at once
        got = stack.mark(text, ready, "proven")
        self.assertEqual(got.marked, tuple(f"F{k:02}" for k in range(1, 12)))
        self.assertEqual(set(cells(got.text).values()), {"proven"})
        t = stack.table(chain(11, "held", base="planned"))  # the chain's root is not proven: nothing is ready
        self.assertEqual(stack.ready_held(t.cells, t.deps, []), set())
        self.assertEqual(stack.ready_held(t.cells, t.deps, ["F00"]), {f"F{k:02}" for k in range(1, 12)})

    def test_a_needs_stub_dep_not_proven_holds_the_row(self):
        text = spec(("F1", "-", "planned"), ("F2", "F1", "planned"), ("F3", "F1", "held"),
                    needs={"F2": "F1: stub", "F3": "stub"})
        got = stack.mark(text, ["F2"], "proven")  # its build never waited on F1; its proof does (N2)
        self.assertEqual((got.marked, dict(got.kept.held)), ((), {"F2": Hold(HeldWhy.DEPS, ("F1",))}))
        self.assertEqual(cells(got.text)["F2"], "held")
        t = stack.table(text)
        self.assertEqual(t.deps["F3"], ("F1",))
        self.assertEqual(stack.ready_held(t.cells, t.deps, []), set())
        self.assertEqual(stack.ready_held(t.cells, t.deps, ["F1"]), {"F3"})

    def test_re_planning_a_proven_row_demotes_its_proven_dependants_in_the_same_text(self):
        text = spec(("A", "-", "proven"), ("B", "A", "proven"), ("C", "B", "proven"), ("D", "-", "proven"))
        got = stack.mark(text, ["A"], "planned")
        self.assertEqual(cells(got.text), {"A": "planned", "B": "held", "C": "held", "D": "proven"})
        self.assertEqual(dict(got.demoted.held), {"B": Hold(HeldWhy.DEPS, ("A",)), "C": Hold(HeldWhy.DEPS, ("B",))})
        self.assertEqual(dict(got.demoted.planned), {})
        on_harness = stack.mark(text, ["A"], "planned", HARNESS)  # held_as planned: the same rule, another cell
        self.assertEqual(cells(on_harness.text), {"A": "planned", "B": "planned", "C": "planned", "D": "proven"})
        self.assertEqual(on_harness.demoted, got.demoted)

    def test_a_second_settle_changes_nothing(self):
        text = spec(("A", "-", "planned"), ("B", "A", "proven"), ("C", "B", "proven"), ("D", "C", "proven"),
                    ("E", "-", "proven"), ("F", "E", "proven"))
        stubs = MarkSettings(stubs={"E": ("src/e.rs:4",)})
        first = stack.mark(text, [], "proven", stubs)  # no ids: the writer's own recheck
        self.assertEqual(cells(first.text), {"A": "planned", "B": "held", "C": "held", "D": "held", "E": "planned",
                                             "F": "held"})
        self.assertEqual(dict(first.demoted.planned), {"E": Hold(HeldWhy.STUB, ("src/e.rs:4",))})
        t = stack.table(first.text)
        self.assertFalse(stack.settle(t.cells, t.deps, stubs.stubs))
        again = stack.mark(first.text, [], "proven", stubs)
        self.assertEqual((again.text, bool(again.demoted)), (first.text, False))  # byte-equal

    def test_a_proven_dep_the_same_write_demotes_admits_no_id(self):  # a table proven before the dep term
        text = spec(("X", "-", "planned"), ("D", "X", "proven"), ("R", "D", "planned"))
        got = stack.mark(text, ["R"], "proven")
        self.assertEqual((got.marked, dict(got.kept.held)), ((), {"R": Hold(HeldWhy.DEPS, ("D",))}))
        self.assertEqual((dict(got.demoted.held), dict(got.demoted.planned)), ({"D": Hold(HeldWhy.DEPS, ("X",))}, {}))
        self.assertEqual(cells(got.text), {"X": "planned", "D": "held", "R": "held"})

    def test_term_one_keeps_a_marked_row_from_proven_and_writes_it_planned(self):  # one rule: its code is not built
        text = spec(("A", "-", "held"), ("B", "A", "planned"), ("C", "-", "planned"))
        got = stack.mark(text, ["A", "B", "C"], "proven", MarkSettings(stubs={"A": ("src/a.rs:9",)}))
        self.assertEqual(got.marked, ("C",))
        self.assertEqual((dict(got.kept.planned), dict(got.kept.held)),
                         ({"A": Hold(HeldWhy.STUB, ("src/a.rs:9",))}, {"B": Hold(HeldWhy.DEPS, ("A",))}))
        self.assertEqual(cells(got.text), {"A": "planned", "B": "held", "C": "proven"})  # as settle demotes one

    def test_held_cells_and_planned_cells_are_written_as_asked(self):
        text = spec(("A", "-", "planned"), ("B", "A", "proven"))
        got = stack.mark(text, ["A"], "held")
        self.assertEqual((got.marked, cells(got.text)), (("A",), {"A": "held", "B": "held"}))
        self.assertEqual(cells(stack.mark(text, ["A"], "held", HARNESS).text), {"A": "planned", "B": "planned"})

    def test_only_the_status_cells_change_and_their_width_is_kept(self):
        text = "| id | deps | status    | entry |\n|---|---|---|---|\n| A | - | planned   | `a b` |\n"
        self.assertEqual(stack.mark(text, ["A"], "proven").text, text.replace("planned  ", "proven   "))

    def test_a_bad_write_is_refused_before_anything_is_written(self):
        text = spec(("A", "-", "planned"))
        self.assertRaises(stack.MarkError, stack.mark, text, ["A"], "landing")
        self.assertRaises(stack.MarkError, stack.mark, text, ["Z"], "proven")
        self.assertRaises(stack.MarkError, MarkSettings, held_as="proven")
        self.assertRaises(fntable.FnTableError, stack.mark, text + "| A | - | planned |\n", ["A"], "proven")

    def test_deps_is_a_held_reason(self):  # N1, N26: the one held-reason type gains DEPS, no type of its own
        self.assertEqual(HeldWhy.DEPS.value, "deps")


class StatusWriteCheck(unittest.TestCase):
    PLANTED = {
        "x/lit.py": "import fntable\ndef w(t, r):\n    return fntable.set_cell(t, r, 'status', 'proven')\n",
        "x/kw.py": "from fntable import set_cell\ndef w(t, r, v):\n    return set_cell(t, r, name='status', value=v)\n",
        "x/var.py": "import fntable\ndef w(t, r, col):\n    return fntable.set_cell(t, r, col, 'x')\n",
        "x/top.py": "import fntable\nT = fntable.set_cell('', None, 'status', 'held')\n",
        "x/alias.py": "from fntable import set_cell as put\ndef w(t, r):\n    return put(t, r, 'status', 'x')\n",
        "x/ref.py": "import fntable\nWRITE = fntable.set_cell\n",
        "x/entry.py": "import fntable\ndef w(t, r):\n    return fntable.set_cell(t, r, 'entry', 'cli x')\n",
        "x/tests/fixture.py": "import fntable\ndef w(t, r):\n    return fntable.set_cell(t, r, 'status', 'x')\n",
        skill_lint.STATUS_OWNER[0]: ("import fntable\ndef mark(t, r):\n"
                                     "    return fntable.set_cell(t, r, 'status', 'p')\n"
                                     "def other(t, r):\n    return fntable.set_cell(t, r, 'status', 'p')\n"),
    }

    def tree(self, d: str) -> Path:
        for name, text in self.PLANTED.items():
            (Path(d) / name).parent.mkdir(parents=True, exist_ok=True)
            (Path(d) / name).write_text(text, encoding="utf-8")
        return Path(d)

    def test_a_status_set_cell_outside_mark_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            got = {(f.path, f.line) for f in skill_lint.status_writes(self.tree(d), {})}
        self.assertEqual(got, {("x/lit.py", 3), ("x/kw.py", 3), ("x/var.py", 3), ("x/top.py", 2), ("x/alias.py", 1),
                               ("x/ref.py", 2), (skill_lint.STATUS_OWNER[0], 5)})

    def test_an_entry_absorbs_its_function_and_a_stale_one_fails(self):
        with tempfile.TemporaryDirectory() as d:
            allow = {("x/lit.py", "w"): "test", ("x/gone.py", "w"): "test"}
            got = {(f.path, f.kind) for f in skill_lint.status_writes(self.tree(d), allow) if f.path.startswith("x/")}
        self.assertEqual(got, {("x/kw.py", "status-write"), ("x/var.py", "status-write"), ("x/top.py", "status-write"),
                               ("x/alias.py", "status-write"), ("x/ref.py", "status-write"),
                               ("x/gone.py", "stale-allow")})

    def test_this_checkout_writes_status_cells_only_in_stack_mark(self):
        self.assertLessEqual(set(skill_lint.STATUS_ALLOW), TODAY, "the allow-list only shrinks")
        self.assertTrue(all(skill_lint.STATUS_ALLOW.values()), "each entry names the step that moves it")
        self.assertEqual([str(f) for f in skill_lint.status_writes(SKILLS)], [])


if __name__ == "__main__":
    unittest.main()


class OutcomeInvariant(unittest.TestCase):
    """A step reports each row's outcome as the cell main holds after it, checked in one place (land.outcome_at)."""
    TEXT = spec(("F1", "-", "proven"), ("F2", "F1", "planned"), ("F3", "-", "held"))

    @staticmethod
    def row(fid, ran=anchors.Ran.PASSED, kept=None):
        return land.RowLanding(anchors.JudgeCall(fid, anchors.Judge.UNCHANGED), anchors.RanCall(fid, ran), kept)

    def test_an_outcome_whose_rows_are_their_cells_counts_the_proven_ones(self):
        red = self.row("F3", anchors.Ran.FAILED)  # held NO_VERDICT, its cell held
        out = land.outcome_at("a" * 40, self.TEXT, (red,))
        self.assertEqual((out.sha, out.rows, out.cells), ("a" * 40, (red,), 1))

    def test_a_row_reported_other_than_its_cell_is_a_defect(self):
        with self.assertRaisesRegex(land.OutcomeMismatch, r"F2 reported proven, cell planned"):
            land.outcome_at("a" * 40, self.TEXT, (self.row("F2"),))
        with self.assertRaisesRegex(land.OutcomeMismatch, r"F2 reported held, cell planned"):
            land.outcome_at("a" * 40, self.TEXT, (self.row("F2", anchors.Ran.FAILED),))

    def test_a_demotion_reported_other_than_its_cell_is_a_defect(self):
        demoted = land.Demotion("F1", land.RowState(land.PLANNED, HeldWhy.STUB, ("src/a.rs:2",)))
        with self.assertRaisesRegex(land.OutcomeMismatch, r"F1 reported planned, cell proven"):
            land.outcome_at("a" * 40, self.TEXT, (), (demoted,))

    def test_a_planned_rows_red_proof_left_unwritten_reports_planned(self):  # a reprove's: never proven, nothing held
        row = self.row("F2", anchors.Ran.FAILED, kept=land.RowState(land.PLANNED))
        self.assertEqual((row.state, row.asked.status), (land.RowState(land.PLANNED), land.HELD))
        self.assertEqual(land.outcome_at("a" * 40, self.TEXT, (row,)).rows[0].state.status, land.PLANNED)

    def test_outcome_at_is_the_one_land_outcome_constructor(self):  # the check stays in the one place outcomes come from
        for path in sorted(SCRIPTS.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                         and getattr(n.func, "id", getattr(n.func, "attr", "")) == "LandOutcome"]
                if calls and (path.name, fn.name) != ("land.py", "outcome_at"):
                    self.fail(f"{path.name}:{calls[0].lineno}: {fn.name} builds a LandOutcome; use land.outcome_at")
