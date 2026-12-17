"""Which red is the required red (parallel-build-hosts 2.2, ruling a; PB16): anchors.red_kind, by panic-site span.
A test of a row stacked on a stub dep that panics inside that dep's stub item is a StubRed, which id_results reports
NONE STUB_RED; every other red (the row's own `todo!("Fdep")`, a dep the row did not stack on, a runner that cannot
split its output) is a plain FAIL, as before. router.STUB's marker half is the lister's grammar, and stack.brief_note
names the stub deps. Run from the scripts dir:  py -3 -m unittest tests.test_red_kind
"""
import ast
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILLS = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import router  # noqa: E402
import rust_tests  # noqa: E402
import stack  # noqa: E402
from anchors import Fail, IdOutcome, IdResult, IdWhy, PanicSite, StubRed, red_kind  # noqa: E402

# F2's stub item `b::solve` spans lines 3-8 of crates/b/src/lib.rs; the row's own item is in crates/a.
SPANS = {"F2": [("crates/b/src/lib.rs", 3, 8)]}


def stub_of(path, line):
    return next((dep for dep, items in SPANS.items() for p, lo, hi in items if p == path and lo <= line <= hi), None)


RUN = """running 4 tests
test acc_dep_stub ... FAILED
test acc_own_todo ... FAILED
test acc_assert ... FAILED
test acc_green ... ok

failures:

---- acc_dep_stub stdout ----
thread 'acc_dep_stub' panicked at crates/b/src/lib.rs:5:9:
not yet implemented: F2
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace

---- acc_own_todo stdout ----
thread 'acc_own_todo' panicked at crates/a/src/lib.rs:12:5:
not yet implemented: F2

---- acc_assert stdout ----
thread 'acc_assert' panicked at crates/a/tests/acc.rs:20:5:
assertion `left == right` failed

failures:
    acc_dep_stub
    acc_own_todo
    acc_assert

test result: FAILED. 1 passed; 3 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
"""
IDS = [f"crates/a/tests/acc.rs::{n}" for n in ("acc_dep_stub", "acc_own_todo", "acc_assert", "acc_green")]


class RedKindTest(unittest.TestCase):
    def test_a_panic_inside_a_stacked_dep_stub_item_is_the_required_red(self):
        text = anchors.libtest_failure(RUN, "acc_dep_stub")
        self.assertEqual(red_kind("n", text, stub_of), StubRed("n", "F2", PanicSite("crates/b/src/lib.rs", 5)))

    def test_the_old_panic_format_and_windows_paths_read_the_same_site(self):
        text = "thread 'x' panicked at 'not yet implemented: F2', crates\\b\\src\\lib.rs:7:5\n"
        self.assertEqual(red_kind("n", text, stub_of), StubRed("n", "F2", PanicSite("crates/b/src/lib.rs", 7)))

    def test_the_rows_own_todo_naming_the_dep_is_a_plain_fail(self):  # by span, never by the marker's text
        self.assertEqual(red_kind("n", anchors.libtest_failure(RUN, "acc_own_todo"), stub_of), Fail("n"))

    def test_a_stub_of_a_dep_the_row_did_not_stack_on_is_a_plain_fail(self):
        text = anchors.libtest_failure(RUN, "acc_dep_stub")
        self.assertEqual(red_kind("n", text, None), Fail("n"))
        self.assertEqual(red_kind("n", text, lambda path, line: None), Fail("n"))

    def test_every_block_of_a_name_reported_twice_counts(self):  # a real failure in a second target's block
        two = RUN.replace("---- acc_own_todo stdout ----", "---- acc_dep_stub stdout ----")
        self.assertEqual(red_kind("n", anchors.libtest_failure(two, "acc_dep_stub"), stub_of), Fail("n"))

    def test_no_panic_site_or_a_site_outside_any_stub_is_a_plain_fail(self):
        self.assertEqual(red_kind("n", "", stub_of), Fail("n"))
        self.assertEqual(red_kind("n", anchors.libtest_failure(RUN, "acc_assert"), stub_of), Fail("n"))
        both = ("panicked at crates/b/src/lib.rs:5:9:\nx\n"  # one site in the stub, one in the row's own code
                "panicked at crates/a/src/lib.rs:12:5:\ny\n")
        self.assertEqual(red_kind("n", both, stub_of), Fail("n"))


class IdResultsTest(unittest.TestCase):
    def test_a_stub_red_id_is_none_with_its_why_and_every_other_red_fails(self):
        res = anchors.id_results(anchors.LIBTEST, RUN, 101, IDS, stub_of=stub_of)
        self.assertEqual(res[IDS[0]], IdResult(IdOutcome.NONE, IdWhy.STUB_RED))
        self.assertEqual([res[i].outcome for i in IDS[1:]], [IdOutcome.FAIL, IdOutcome.FAIL, IdOutcome.PASS])

    def test_without_stacked_stubs_the_results_are_todays(self):
        old = anchors.id_results(anchors.LIBTEST, RUN, 101, IDS)
        self.assertEqual([old[i].outcome for i in IDS], [IdOutcome.FAIL] * 3 + [IdOutcome.PASS])

    def test_a_runner_that_cannot_split_its_output_keeps_its_reds_fail(self):
        out = "FAILED t.py::test_a - x\npanicked at crates/b/src/lib.rs:5:9:\n1 failed in 0.1s\n"
        res = anchors.id_results(anchors.PYTEST, out, 1, ["t.py::test_a"], stub_of=stub_of)
        self.assertEqual(res["t.py::test_a"].outcome, IdOutcome.FAIL)


class MarkerGrammarTest(unittest.TestCase):
    def test_router_stub_marker_half_is_the_listers_grammar(self):
        self.assertIn(rust_tests.MARKER_TEXT.pattern, router.STUB.pattern)
        for text in ("todo!(\"F2\")", "unimplemented!()", "not yet implemented: F2", "not implemented", "a stub",
                     "F2 is not yet proven", "unimplemented"):
            self.assertTrue(router.STUB.search(text), text)
        self.assertTrue(router.capability("BLOCKED-BY: x.rs:3 the store cannot save files"))
        self.assertFalse(router.capability("BLOCKED-BY: x.rs:3 the engine has no revolve kind (todo!())"))

    def test_brief_note_names_stub_deps_and_keeps_todays_text_without_them(self):
        self.assertEqual(stack.brief_note([]), "")
        self.assertEqual(stack.brief_note(["F1"]), "\nBuilt on unlanded deps: F1. Their reviewed branches are merged "
                         "into this worktree; do not edit them (their files are theirs: a bug there is BLOCKED-BY, "
                         "not a fix here).")
        note = stack.brief_note([], ["F2", "F3"])
        self.assertIn("Built on stub deps: F2, F3.", note)
        self.assertIn("red only at their markers", note)


class OneOwnerTest(unittest.TestCase):
    def test_no_red_kind_or_panic_site_body_outside_anchors(self):
        found = []
        for f in sorted(SKILLS.glob("*/scripts/**/*.py")):
            if f.name == "anchors.py" or "tests" in f.relative_to(SKILLS).parts:
                continue
            text = f.read_text(encoding="utf-8")
            defs = {n.name for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            found += [(f.name, d) for d in defs & {"red_kind", "panic_sites", "StubRed", "PanicSite"}]
            if "panicked at (" in text:  # a regex reading the site; mutate.RUST_CEX only asks whether one panicked
                found.append((f.name, "panicked at ("))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
