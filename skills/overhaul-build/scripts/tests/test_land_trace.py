"""land.py's trace (RELEASE-harness-next section 3, T2): a land writes a check event per step and one record for its
end, typed: a refusal names its step, rule and inputs, its branch sha and patch-id; a landing its kind, outcome and
patch-id. Runs real lands on test_land's toy repo; only this file's own tests (not test_land's again).

  py -3 tests/test_land_trace.py
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

import test_land  # beside this file: the toy repo and the land runner
from test_land import git, land

STEPS = ["judge", "red_before", "stub", "gate", "own_proof", "affected"]


def patch_id(repo, *diff):
    """The patch-id of `git diff <diff>`, read here with git itself, never through land or tracelog."""
    text = subprocess.run(["git", "-C", repo, "diff", *diff], capture_output=True, check=True).stdout
    return subprocess.run(["git", "patch-id", "--stable"], input=text, capture_output=True,
                          check=True).stdout.decode().split()[0]


class LandTraceTest(test_land.LandTest):
    def test_a_refusal_names_its_step_rule_inputs_and_change(self):
        repo = self.make_repo(main_toy=test_land.toy(mul="a * b"),
                              branch={"toy.py": test_land.toy(mul="a * b", extra="# tweak\n")})
        code, out, _ = self.land(repo)
        self.assertEqual((code, out), (1, "acceptance already green before change"))
        log = self.log(repo)
        checks = [(r["step"], r["outcome"]) for r in log if r["event"] == "check"]
        self.assertEqual(checks, [("judge", "pass"), ("red_before", "red")])
        end = log[-1]
        self.assertEqual((end["event"], end["kind"], end["step"], end["rule"], end["row"]),
                         ("land_fail", "refuse", "red_before", "red-before", "F2"))
        self.assertTrue(end["inputs"] and all("test_" in i for i in end["inputs"]), end)
        self.assertEqual(end["sha"], git(repo, "rev-parse", "fn/F2"))
        self.assertRegex(end["patch_id"], r"^[0-9a-f]{40}$")
        self.assertEqual(end["detail"], out)  # drive's readers read the same line as before
        self.assertEqual([r.get("patch_id") for r in log if r["event"] == "check"], [end["patch_id"]] * 2)
        self.assertFalse([r for r in log if r["kind"] == "verified"])

    def test_a_landing_writes_every_check_step_and_its_land(self):
        repo = self.make_repo()
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        log = self.log(repo)
        self.assertEqual([(r["step"], r["outcome"]) for r in log if r["event"] == "check"], [(s, "pass") for s in STEPS])
        end, verified = log[-2:]  # the land's line, then its row's verified record
        self.assertEqual(verified["kind"], "verified")
        self.assertEqual((end["event"], end["kind"], end["outcome"], end["row"]), ("land_ok", "land", "proven", "F2"))
        self.assertEqual(end["sha"], git(repo, "rev-parse", "main"))
        self.assertRegex(end["patch_id"], r"^[0-9a-f]{40}$")

    def test_every_record_of_a_land_carries_its_change_and_its_row_is_verified(self):  # T5 joins on patch_id (N65)
        repo = self.make_repo()
        pid = patch_id(repo, "main...fn/F2")
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        log, main = self.log(repo), git(repo, "rev-parse", "main")
        keyed = [r for r in log if r["kind"] in ("check", "land", "held", "refuse", "verified")]
        self.assertEqual({r.get("patch_id") for r in keyed}, {pid}, keyed)
        ver = [(r["event"], r["row"], r["sha"], r["step"]) for r in log if r["kind"] == "verified"]
        self.assertEqual(ver, [("verified", "F2", main, "land")])  # the proven mark, on the commit that writes it

    def reprove(self, repo):
        try:
            return land.main_reprove(repo, argparse.Namespace(main="main", timeout=300, fid="F2", evidence=""))
        finally:
            land.drivelock.drop(land.lock_path(repo))  # PB9a-r: drivelock owns the lock

    def test_a_reprove_keys_the_row_it_proves_by_its_proving_commit(self):  # no change of its own: no branch diff
        repo = self.make_repo(main_toy=test_land.toy(mul="a * b"),
                              branch={"toy.py": test_land.toy(mul="a * b", extra="# tweak\n")})
        self.assertEqual(self.reprove(repo), 0)
        sha = git(repo, "rev-parse", "main")
        pid = patch_id(repo, f"{sha}^", sha)
        got = [(r["kind"], r["row"], r["sha"], r["patch_id"]) for r in self.log(repo)
               if r["kind"] in ("land", "verified")]
        self.assertEqual(got, [("land", "F2", sha, pid), ("verified", "F2", sha, pid)])  # one land, one verified

    def test_a_reprove_that_proves_nothing_has_no_change_and_never_raises(self):
        repo = self.make_repo()  # main has no mul: F2's proof is red there
        self.assertEqual(self.reprove(repo), 1)
        log = self.log(repo)
        self.assertFalse([r for r in log if r["kind"] in ("verified", "land", "defect")], log)
        # F2 was planned and stays planned (outcome_at: the report is main's cell): no hold, its red ids on the line
        self.assertFalse([r for r in log if r["kind"] == "held"], log)
        line, = [r for r in log if r["kind"] == "verdict"]
        self.assertEqual((line["row"], line["outcome"], line.get("patch_id")), ("F2", "planned", None))  # nothing landed
        self.assertIn("F2 planned (red: tests/acceptance/test_mul.py::test_mul: fail)", line["detail"])

    def test_only_the_landing_own_row_is_held_on_its_change(self):  # T5 keys a hold on patch_id
        repo = tempfile.mkdtemp(prefix="land-trace-")
        self.addCleanup(test_land.shutil.rmtree, repo, True)
        why, pid, sha = land.anchors.HeldWhy("inputs"), "b" * 40, "a" * 40
        rows = tuple(SimpleNamespace(row=r, state=st) for r, st in (
            ("F3", land.RowState(land.HELD, why, ("spec/x.md",))), ("F2", land.RowState(land.PROVEN)),
            ("F4", land.RowState(land.HELD, why, ("spec/y.md",)))))
        land.trace_outcome(repo, "F2", "land_ok", "", 0.0, land.LandOutcome(sha, rows, 1), patch_id=pid)
        got = [(r["kind"], r["row"], r.get("patch_id")) for r in self.log(repo)]
        self.assertEqual(got, [("land", "F2", pid), ("held", "F3", None), ("verified", "F2", pid), ("held", "F4", None)])

    def test_the_seam_builds_strictly_and_writes_nothing_it_refuses(self):
        repo = tempfile.mkdtemp(prefix="land-trace-")
        self.addCleanup(test_land.shutil.rmtree, repo, True)
        path = land.trace_path(repo)
        with self.assertRaises(land.tracelog.TraceRefused):  # never demoted to extra, as legacy would
            land.trace(path, land.tracelog.Kind.CHECK, "F2", "check", patch_id="not-a-patch-id")
        self.assertFalse(os.path.exists(path))
        ev = land.trace(path, "check", "F2", "check", "judge", 1.24, step="judge", attempt=2)
        rec, = self.log(repo)
        self.assertEqual((rec["kind"], rec["row"], rec["fn"], rec["detail"], rec["seconds"], rec["step"],
                          rec["attempt"]), ("check", "F2", "F2", "judge", 1.2, "judge", 2))
        self.assertEqual(ev.record(), {**rec})
        land.trace(path, "verdict", "-", "verdict")
        self.assertNotIn("row", self.log(repo)[-1])  # drive's `-` is no row


if __name__ == "__main__":
    own = [n for n in vars(LandTraceTest) if n.startswith("test_")]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(LandTraceTest(n) for n in own))
    sys.exit(0 if result.wasSuccessful() else 1)
