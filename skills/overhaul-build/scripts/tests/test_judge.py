"""The judge's decisions in anchors.py (judge-files J1; ownership 13, 14, 16, 17): shrink_entry, proof_tests,
gate_bar, judge_call, the per-id reporters (id_results, on the shared fixture tests/fixtures/id_results.json) and
proof_ran. Run from the scripts dir:  py -3 -m unittest tests.test_judge
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
from anchors import BarPush, IdOutcome, IdResult, IdWhy, Judge, Ran  # noqa: E402

FIXTURE = json.loads((SCRIPTS / "tests/fixtures/id_results.json").read_text(encoding="utf-8"))
BY_NAME = {r.name: r for r in anchors.REPORTERS}


class ShrinkEntryTest(unittest.TestCase):
    def test_the_grammar(self):
        self.assertEqual(anchors.shrink_entry("src/a.rs 12"), ("src/a.rs", 12))
        self.assertEqual(anchors.shrink_entry("a key with spaces 3"), ("a key with spaces", 3))
        for line in ("# src/a.rs 12", "", "src/a.rs", "src/a.rs x", " 4", "src/a.rs -1"):
            self.assertIsNone(anchors.shrink_entry(line), line)


class ProofTestsTest(unittest.TestCase):
    def test_cell_ids_whole_plus_every_property_fn(self):
        with tempfile.TemporaryDirectory() as d:
            prop = "tests/property/test_f01.py"
            (Path(d) / prop).parent.mkdir(parents=True)
            (Path(d) / prop).write_text("def test_one():\n    pass\n\n\ndef test_two():\n    pass\n", encoding="utf-8")
            read = anchors.dir_reader(d)
            got = anchors.proof_tests(["tests/acceptance/test_a.py::test_a"], prop, read)
            self.assertEqual(got, {"tests/acceptance/test_a.py::test_a", f"{prop}::test_one", f"{prop}::test_two"})
            self.assertEqual(anchors.proof_tests(["x.py::t"], "tests/property/test_none.py", read), {"x.py::t"})
            self.assertEqual(anchors.proof_tests([], "", read), frozenset())


class JudgeCallTest(unittest.TestCase):
    def test_checked_in_order(self):
        self.assertEqual(anchors.judge_call("F1", frozenset(), None).verdict, Judge.NO_PROOF_TEST)
        self.assertEqual(anchors.judge_call("F1", frozenset({"t"}), None).verdict, Judge.UNKNOWN)
        call = anchors.judge_call("F1", frozenset({"t"}), frozenset({"file:build.rs"}))
        self.assertEqual((call.verdict, call.inputs), (Judge.INPUT_CHANGE, {"file:build.rs"}))
        self.assertEqual(anchors.judge_call("F1", frozenset({"t"}), frozenset()).verdict, Judge.UNCHANGED)

    def test_reads_narrows_the_bar_to_the_rows_that_read_it(self):
        reads = lambda entry, row: row == "F1"  # noqa: E731
        bar = frozenset({"spec/ARCHITECTURE.md"})
        self.assertEqual(anchors.judge_call("F1", frozenset({"t"}), bar, reads).verdict, Judge.INPUT_CHANGE)
        self.assertEqual(anchors.judge_call("F2", frozenset({"t"}), bar, reads).verdict, Judge.UNCHANGED)

    def test_gate_bar_drops_record_pushes(self):
        pushes = [BarPush(frozenset({"a"})), BarPush(frozenset({"b"}), record=True), BarPush(frozenset({"c"}))]
        self.assertEqual(anchors.gate_bar(pushes), {"a", "c"})
        self.assertEqual(anchors.gate_bar([]), frozenset())


class IdResultsTest(unittest.TestCase):
    def test_the_shared_fixture(self):
        for case in FIXTURE["cases"]:
            got = anchors.id_results(BY_NAME[case["reporter"]], case["output"], case["code"], list(case["ids"]))
            want = {i: IdResult(IdOutcome(o), IdWhy(w) if w else None) for i, (o, w) in case["ids"].items()}
            self.assertEqual(got, want, case["name"])

    def test_no_reporter_is_no_verdict_for_every_id(self):
        got = anchors.id_results(None, "test a ... ok\ntest result: ok.\n", 0, ["r.rs::a", "r.rs::b"])
        self.assertEqual(set(got.values()), {IdResult(IdOutcome.NONE, IdWhy.NO_REPORT)})
        self.assertIsNone(anchors.reporter_for("make check"))

    def test_report_makes_each_runner_name_every_test(self):
        lib, py, node = BY_NAME["libtest"].report, BY_NAME["pytest"].report, BY_NAME["node-test"].report
        self.assertEqual(lib("cargo test -q --test r -- a --exact"), "cargo test -q --test r -- --format pretty a --exact")
        self.assertEqual(lib("cargo test -q --test r"), "cargo test -q --test r -- --format pretty")
        self.assertEqual(py("py -3 -m pytest -q tests/t.py"), "py -3 -m pytest -q tests/t.py -rA")
        self.assertEqual(node("node --test tests/a.test.js"), "node --test --test-reporter=tap tests/a.test.js")
        self.assertEqual([anchors.reporter_for(c).name for c in ("cargo +nightly test", "python -m pytest x",
                                                                   "node --test x")], ["libtest", "pytest", "node-test"])


class ProofRanTest(unittest.TestCase):
    def test_failed_then_no_verdict_then_passed(self):
        ok, bad = IdResult(IdOutcome.PASS), IdResult(IdOutcome.FAIL)
        gone = IdResult(IdOutcome.NONE, IdWhy.ABSENT)
        proof = frozenset({"a", "b"})
        self.assertEqual(anchors.proof_ran("F1", proof, {"a": ok, "b": bad}).verdict, Ran.FAILED)
        call = anchors.proof_ran("F1", proof, {"a": ok, "b": gone})
        self.assertEqual((call.verdict, call.ids), (Ran.NO_VERDICT, (("b", IdWhy.ABSENT),)))
        self.assertEqual(anchors.proof_ran("F1", proof, {"a": ok}).ids, (("b", IdWhy.ABSENT),))
        self.assertEqual(anchors.proof_ran("F1", proof, {"a": ok, "b": ok}).verdict, Ran.PASSED)


if __name__ == "__main__":
    unittest.main()
