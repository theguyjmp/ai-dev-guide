"""PB18v (parallel-build-core section 2, the H3 map): `own_proof` over a `TestRun`, the `Landing` `finish_spec` writes
through `stack.mark`, the held subject of `gate_tests`, `held_run`, and `record_reject`'s held entries. Temp folders
only; the run is a fake `TestRun`, never a runner."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-held-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402

A, B, C = "tests/acceptance/a.rs::test_a", "tests/acceptance/b.rs::test_b", "tests/acceptance/c.rs::test_c"
TABLE = """# Functions

| id | phase | module | deps | entry | files | status | tests |
|---|---|---|---|---|---|---|---|
| F01 | 1 | a | - | cli:x | a.rs | {s1} | {A} |
| F02 | 1 | a | F01 | cli:y | a.rs | {s2} | {B} |
| F03 | 1 | a | - | cli:z | a.rs | {s3} | {C} |
"""


def table(s1="planned", s2="planned", s3="planned") -> str:
    return TABLE.format(s1=s1, s2=s2, s3=s3, A=A, B=B, C=C)


def run(passed=(), failed=(), capped=()) -> h.TestRun:
    return h.TestRun(ran=frozenset(passed) | frozenset(failed), fails=frozenset(failed) | frozenset(capped),
                     capped=frozenset(capped))


class OwnProof(unittest.TestCase):
    def test_a_row_proves_only_when_every_own_id_ran_and_passed(self):
        p = h.own_proof({"F01": (A,), "F02": (B, C)}, run(passed=[A, B]), set())
        self.assertEqual(p.proven, ("F01",))
        self.assertEqual(p.no_verdict, ("F02",), "an id the run does not name is no verdict, never a pass")

    def test_capped_known_red_and_no_run_are_no_verdict(self):
        self.assertEqual(h.own_proof({"F01": (A,)}, run(capped=[A]), set()).no_verdict, ("F01",))
        self.assertEqual(h.own_proof({"F01": (A,)}, run(failed=[A]), {A}).no_verdict, ("F01",))
        self.assertEqual(h.own_proof({"F01": (A,)}, None, set()).no_verdict, ("F01",), "no run proves nothing")

    def test_no_own_id_is_no_verdict(self):
        self.assertEqual(h.own_proof({"F01": ()}, run(passed=[A]), set()).no_verdict, ("F01",))

    def test_a_failed_own_id_is_failed_with_its_ids(self):
        p = h.own_proof({"F01": (A, C)}, run(passed=[C], failed=[A]), set())
        self.assertEqual(dict(p.failed), {"F01": (A,)})
        self.assertEqual(p.proven, ())


class FinishSpec(unittest.TestCase):
    def setUp(self):
        self.train = TMP / "train"
        (self.train / "spec").mkdir(parents=True, exist_ok=True)
        patches = [mock.patch.object(h, "TRAIN", self.train), mock.patch.object(h, "sh"),
                   mock.patch.object(h, "tighten_shrink_lists")]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.git = mock.patch.object(h, "git").start()

    def spec(self) -> str:
        return (self.train / h.SPEC).read_text(encoding="utf-8")

    def cells(self) -> dict:
        return {i: r.status for i, r in h.fntable.read(self.spec()).by_id().items()}

    def test_a_bare_id_list_is_refused_never_proven(self):
        (self.train / h.SPEC).write_text(table(), encoding="utf-8")
        with self.assertRaises(TypeError):
            h.finish_spec(["F01"])
        self.assertEqual(self.spec(), table())

    def test_the_landing_iterates_as_its_ids(self):
        landing = h.Landing.of(["F01", "F02"], h.own_proof({"F01": (A,), "F02": (B,)}, run(passed=[A]), set()))
        self.assertEqual(sorted(landing), ["F01", "F02"])
        self.assertEqual((landing.proven, landing.held), (("F01",), ("F02",)))

    def test_held_first_so_a_same_batch_dependant_is_held_deps(self):
        (self.train / h.SPEC).write_text(table(), encoding="utf-8")
        proof = h.own_proof({"F01": (A,), "F02": (B,), "F03": (C,)}, run(passed=[B, C]), set())
        h.finish_spec(h.Landing.of(["F01", "F02", "F03"], proof))
        self.assertEqual(self.cells(), {"F01": "held", "F02": "held", "F03": "proven"})
        subject = [c.args for c in self.git.call_args_list if c.args[:1] == ("commit",)][0]
        self.assertEqual("train: proven F03\n\nheld NO_VERDICT: F01\nheld DEPS: F02", subject[2])
        self.assertNotIn("F02", subject[2].splitlines()[0], "the subject names only the proven ids")

    def test_a_sent_back_row_is_written_planned(self):
        (self.train / h.SPEC).write_text(table("held"), encoding="utf-8")
        h.finish_spec(h.Landing(("F01",), (), (), ("F01",)))
        self.assertEqual(self.cells(), {"F01": "planned", "F02": "planned", "F03": "planned"})


if __name__ == "__main__":
    unittest.main()
