"""land.py selects through affected (parallel-build-core section 4, M5e): every set the old selector recorded on the
land fixtures (fixtures/land_selection.json: each regression call's ids by land step, each regate's rows) is a subset
of today's on the same fixtures, and the land gate leaves out a [tiers] test of a module the change does not touch.
Usage: py -3 -m unittest tests.test_land_selection (it runs the land suites once, recording)"""
import json
import os
import sys
import tempfile
import tomllib
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import affected  # noqa: E402
import land  # noqa: E402
from tests import land_selection as sel  # noqa: E402
from tests import test_land as tl  # noqa: E402

TEST_ADD = "tests/acceptance/test_add.py::test_add"


class OldSelectionIsASubset(unittest.TestCase):
    def test_each_recorded_set_is_in_todays_on_every_land_fixture(self):
        with open(sel.GOLDEN, encoding="utf-8") as f:
            golden = json.load(f)
        rec = os.path.join(tempfile.mkdtemp(prefix="landsel-"), "rec.jsonl")
        open(rec, "w").close()
        res = sel.run_suites(rec)
        self.assertLessEqual(set(sel.red(res)), set(golden[sel.RED]), "a land suite turned red")
        now = sel.read_records(rec)
        checked = 0
        for test, kinds in golden.items():
            if test == sel.RED:
                continue
            got = now.get(test, {})
            for kind, old in kinds.items():
                if test in sel.RACES and kind.startswith("nodes@regate") and kind not in got:
                    continue  # the other land regated this time
                # a regate's rows: the old regate_rows against what affected selected in that test
                new = (set().union(*(v for k, v in got.items() if k.startswith("rows@"))) if kind.startswith("rows@")
                       else set(got.get(kind, ())))
                self.assertLessEqual(set(old), new, f"{test} {kind}")
                checked += 1
        self.assertGreater(checked, 60)


class TiersByAffected(unittest.TestCase):  # test_land's fixture helpers, none of its tests
    make_repo = tl.LandTest.make_repo
    plan_commit = tl.TiersAndExtraTest.plan_commit
    tier_repo = tl.TiersAndExtraTest.tier_repo

    def test_a_tier_test_of_an_untouched_module_is_not_run(self):
        repo = self.tier_repo("`core/`")  # F1 (core) is broken by the branch, its test in the scale tier
        ran = []
        run_ids = land.run_ids

        def spy(template, ids, *a, **k):
            if k.get("sweep"):
                ran.extend(ids)
            return run_ids(template, ids, *a, **k)

        land.run_ids = spy
        try:
            ctx = land.gate_branch(repo, "F2", "main", 120, own=True)
        finally:
            land.run_ids = run_ids
        got = ctx["affected"]
        self.assertIsInstance(got, affected.Affected)
        self.assertEqual(got.rows.get("F1"), affected.Pick.FULL)  # the land gate selects every proven row
        self.assertNotIn(TEST_ADD, got.nodes)
        self.assertNotIn(TEST_ADD, ran)

    def test_regression_runs_exactly_the_nodes_it_is_given(self):
        repo = self.tier_repo("`core/`")
        git = tl.git
        git(repo, "checkout", "-q", "fn/F2")
        rows = land.parse_functions(git(repo, "show", "main:spec/FUNCTIONS.md"))
        commands = land.load_commands(tomllib.loads(git(repo, "show", "main:overhaul.toml")))
        out = os.path.join(repo, ".overhaul", "sel.out")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        hit = land.regression(rows, ["F1"], commands, repo, out, 120, tiers=("tests/acceptance/test_add*.py",))
        self.assertEqual(hit[:2], ("F1", TEST_ADD))  # no tier skip inside regression: the selection is affected's
        self.assertIsNone(land.regression(rows, ["F1"], commands, repo, out, 120, nodes=frozenset()))


if __name__ == "__main__":
    unittest.main()
