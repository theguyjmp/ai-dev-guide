"""drive.py's trace (RELEASE-harness-next section 3, T2): a fresh start claims its row; a build writes its start and
its end (step build, host, attempt, the branch's sha and patch-id at the end); a review writes its verdict (step,
outcome, the reviewed head and its patch-id); a reprove writes one land per row it proves, once. Each record is typed
and keeps its stamp at the moment it is written (verdict.py and watchdog read `t`/`ts` as when the step ended). Runs
real drives on test_drive's toy repo; only this file's own tests.

  py -3 tests/test_drive_trace.py
"""
from __future__ import annotations

import sys
import unittest

import test_drive  # beside this file: the toy repo, the fake worker and land
from test_drive import git, put

HEX40 = r"^[0-9a-f]{40}$"


class DriveTraceTest(test_drive.Toy):
    def of(self, repo, *names):
        return [e for e in self.events(repo) if e["event"] in names]

    def test_a_fresh_start_claims_its_row_before_its_build_starts(self):
        repo = self.make_repo()
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        ev = self.events(repo)
        claims = [e for e in ev if e["event"] == "claim"]
        starts = [e for e in ev if e["event"] == "build_start" and not e["detail"].endswith("resumed")]
        self.assertEqual([(c["row"], c["attempt"]) for c in claims], [(s["row"], s["attempt"]) for s in starts])
        self.assertEqual([c["row"] for c in claims], ["F1", "F2"])
        for c in claims:
            self.assertEqual((c["kind"], c["step"], c["fn"]), ("claim", "build", c["row"]))
            self.assertTrue(c["host"] and c["paths"], c)
            self.assertLess(ev.index(c), next(i for i, e in enumerate(ev) if e["event"] == "build_start"
                                              and e["row"] == c["row"]))

    def test_a_build_writes_its_start_and_its_end_with_the_branch_change(self):
        repo = self.make_repo()
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        for row in ("F1", "F2"):
            start, = [e for e in self.of(repo, "build_start") if e["row"] == row]
            end, = [e for e in self.of(repo, "build_end") if e["row"] == row]
            for e in (start, end):
                self.assertEqual((e["kind"], e["step"], e["attempt"], e["fn"]), ("build", "build", 1, row), e)
                self.assertTrue(e["host"], e)
            self.assertEqual(end["outcome"], "ok")
            self.assertRegex(end["sha"], HEX40)
            self.assertRegex(end["patch_id"], HEX40)
            self.assertLessEqual(start["ts"], end["ts"])
            self.assertAlmostEqual(end["ts"], end["end"], delta=1.0)  # the stamp stays when the build ended

    def test_a_review_writes_its_verdict_on_the_reviewed_change(self):
        repo = self.make_repo()
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        verdicts = self.of(repo, "review_pass")
        self.assertEqual([e["row"] for e in verdicts], ["F1", "F2"])
        for e in verdicts:
            self.assertEqual((e["kind"], e["step"], e["outcome"]), ("verdict", "review", "pass"), e)
            self.assertRegex(e["sha"], HEX40)
            self.assertRegex(e["patch_id"], HEX40)
            self.assertAlmostEqual(e["ts"], e["end"], delta=1.0)
            end, = [b for b in self.of(repo, "build_end") if b["row"] == e["row"]]
            self.assertEqual(e["patch_id"], end["patch_id"])  # the change the build ended with is the one reviewed

    def test_a_reprove_writes_one_land_per_row_it_proves(self):
        repo = self.make_repo()
        put(repo / "toy.py", "import sys\nprint('ok' if sys.argv[1:] == ['add'] else 'no')\n")
        git(repo, "add", "toy.py")
        git(repo, "commit", "-q", "-m", "toy: add")
        test_drive.TestManagerCommands.held_f1(self, repo)
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        reprove = git(repo, "log", "--format=%H %s", "main").splitlines()
        sha = next(ln.split()[0] for ln in reprove if " reprove: proven F1" in ln)
        lands = [e for e in self.of(repo, "land_ok") if e["fn"] == "F1"]
        self.assertEqual(len(lands), 1, lands)  # one writer: land's outcome, never drive's copy beside it
        self.assertEqual((lands[0]["kind"], lands[0]["step"], lands[0]["outcome"], lands[0]["sha"]),
                         ("land", "reprove", "proven", sha))
        diff = test_drive.subprocess.run(["git", "-C", str(repo), "diff", f"{sha}^", sha], capture_output=True,
                                         check=True).stdout
        pid = test_drive.subprocess.run(["git", "patch-id", "--stable"], input=diff, capture_output=True,
                                        check=True).stdout.decode().split()[0]  # the proving commit's id
        self.assertEqual(lands[0]["patch_id"], pid)
        ver = [(e["row"], e["sha"], e["patch_id"]) for e in self.of(repo, "verified") if e["row"] == "F1"]
        self.assertEqual(ver, [("F1", sha, pid)])


if __name__ == "__main__":
    own = [n for n in vars(DriveTraceTest) if n.startswith("test_")]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(DriveTraceTest(n) for n in own))
    sys.exit(0 if result.wasSuccessful() else 1)
