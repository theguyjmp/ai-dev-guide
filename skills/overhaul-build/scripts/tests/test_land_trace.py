"""land.py's trace (RELEASE-harness-next section 3, T2): a land writes a check event per step and one record for its
end, typed: a refusal names its step, rule and inputs, its branch sha and patch-id; a landing its kind, outcome and
patch-id. Runs real lands on test_land's toy repo; only this file's own tests (not test_land's again).

  py -3 tests/test_land_trace.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

import test_land  # beside this file: the toy repo and the land runner
from test_land import git, land

STEPS = ["judge", "red_before", "stub", "gate", "own_proof", "affected"]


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

    def test_a_landing_writes_every_check_step_and_its_land(self):
        repo = self.make_repo()
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        log = self.log(repo)
        self.assertEqual([(r["step"], r["outcome"]) for r in log if r["event"] == "check"], [(s, "pass") for s in STEPS])
        end = log[-1]
        self.assertEqual((end["event"], end["kind"], end["outcome"], end["row"]), ("land_ok", "land", "proven", "F2"))
        self.assertEqual(end["sha"], git(repo, "rev-parse", "main"))
        self.assertRegex(end["patch_id"], r"^[0-9a-f]{40}$")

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
