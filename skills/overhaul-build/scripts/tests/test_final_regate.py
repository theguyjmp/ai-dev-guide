"""The final regate (parallel-build PB11): after drive's last batch, land.py --regate runs one full regate of main
before Exit 0. land.py's side on a pytest_lite toy (LandTest); drive.py's side on test_drive's toy, whose fake
land.py plays scenario["regate"].

Run from the scripts dir: py -3 -m unittest tests.test_final_regate
"""
import os
import subprocess
import sys
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import land  # noqa: E402
from tests.test_drive import Toy  # noqa: E402
from tests import test_land  # noqa: E402  (a module import: its LandTest cases are not collected again here)
from tests.test_land import LAND, PY, git, toy, write  # noqa: E402


class LandRegate(unittest.TestCase):
    make_repo, log, state = test_land.LandTest.make_repo, test_land.LandTest.log, test_land.LandTest.state

    def regate(self, repo):
        r = subprocess.run([PY, LAND, "--repo", repo, "--regate", "--wait", "0"], capture_output=True, text=True,
                           timeout=300)
        return r.returncode, r.stdout.strip()

    def record(self, repo):
        return land.Regated.read(self.state(repo).get("regated"))

    def test_a_green_regate_moves_nothing_and_records_the_sha(self):
        repo = self.make_repo()
        before = git(repo, "rev-parse", "main")
        code, out = self.regate(repo)
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "rev-parse", "main"), before)
        self.assertEqual(self.record(repo), land.Regated(before))
        self.assertEqual(self.log(repo)[-1]["event"], "regate")

    def test_a_red_proven_row_is_sent_back_planned_with_its_log(self):
        repo = self.make_repo(main_toy=toy(add="a - b"))  # F1 is proven on main, its acceptance red there
        before = git(repo, "rev-parse", "main")
        code, out = self.regate(repo)
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("F1: regression: proven F1 tests/acceptance/test_add.py::test_add"), out)
        self.assertEqual(git(repo, "rev-parse", "main~1"), before)  # one commit, main fast-forwarded to it
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "regate: planned F1")
        row = next(ln for ln in git(repo, "show", "main:spec/FUNCTIONS.md").splitlines() if ln.startswith("| F1 "))
        self.assertTrue(row.rstrip().endswith("| planned |"), row)
        rec = self.record(repo)
        self.assertEqual((rec.sha, rec.row), (before, "F1"))
        self.assertTrue(rec.reason.startswith("regression: proven F1"), rec.reason)
        self.assertTrue(os.path.isfile(rec.log), rec.log)

    def test_a_red_whole_tree_command_names_no_row_and_moves_nothing(self):
        repo = self.make_repo()
        write(repo, {"tests/unit/test_bad.py": "def test_bad():\n    assert False\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "a red unit test")
        before = git(repo, "rev-parse", "main")
        code, out = self.regate(repo)
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("whole tree: test failed"), out)
        self.assertEqual(git(repo, "rev-parse", "main"), before)
        rec = self.record(repo)
        self.assertEqual((rec.sha, rec.row, rec.green), (before, "", False))


class DriveRegate(Toy):
    def regates(self, repo) -> int:
        return sum(e["event"] == "regate" for e in self.events(repo))

    def builds(self, repo, fid: str) -> int:
        return sum(e["event"] == "build_start" and e["fn"] == fid for e in self.events(repo))

    def test_exit_0_after_one_green_final_regate(self):  # the Exit 0 path, unchanged
        repo = self.make_repo()
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        self.assertIn("DRIVE EXIT 0 proven 2/2", out)
        self.assertEqual(self.regates(repo), 1)

    def test_a_red_final_regate_sends_the_row_back_to_its_builder_with_its_log(self):
        repo = self.make_repo({"regate": ["red F1"]})
        rc, out = self.drive_cli(repo)
        why = (f"final regate: regression: proven F1 tests/acceptance/test_f1.py::test_x fail (exit 1): boom "
               f"(log {repo / '.overhaul' / 'regate.out'})")
        self.assertIn(f"F1 attempt 1 failed: {why}", out)  # charged, through drive's one failure route
        self.assertEqual((self.builds(repo, "F1"), self.builds(repo, "F2"), self.regates(repo)), (2, 1, 1))
        self.assertIn(why, self.seen("F1-build-2.md"))  # the retry brief carries the reason and the log
        # the toy's builder rebuilds the same tree, so the rebuild changes nothing and the row parks
        self.assertEqual(rc, 3, out)

    def test_a_red_whole_tree_stops_the_drive_once_per_main(self):
        repo = self.make_repo({"regate": ["tree"]})
        for _ in range(2):
            rc, out = self.drive_cli(repo)
            self.assertEqual(rc, 3, out)
            self.assertIn("needs-plan: final regate: test failed (exit 1) on merged tree: boom", out)
        self.assertEqual(self.regates(repo), 1)  # once per main sha, never a loop


if __name__ == "__main__":
    unittest.main()
