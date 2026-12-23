"""searched.py: a lane's search counts only before its first new public item; no launch record refuses; any worktree of
the clone reads the lane; the printed command and the refusal's are one text."""
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import searched  # noqa: E402
import tracelog  # noqa: E402

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class TestSearched(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit({"a.py": "def old():\n    return 1\n"})
        self.git("checkout", "-q", "-b", "fix/one")

    def git(self, *args, at=None, cwd=None):
        env = {**os.environ, **ENV, **({"GIT_COMMITTER_DATE": f"{int(at)} +0000"} if at else {})}
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, files, at=None):
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "w", at=at)
        return self.git("rev-parse", "HEAD")

    def cli(self, *args, cwd=None):
        r = subprocess.run([sys.executable, searched.__file__, *args], cwd=cwd or self.repo, capture_output=True, text=True)
        return r.returncode, r.stdout.strip()

    def search(self, command):
        words = shlex.split(command)
        env = dict(w.split("=", 1) for w in words if w.startswith("OVERHAUL_"))
        argv = [w for w in words if not w.startswith("OVERHAUL_")]
        subprocess.run(argv, cwd=self.repo, env={**os.environ, **env}, check=True, capture_output=True)

    def test_a_search_before_the_first_new_item_passes(self):
        _, command = self.cli("launch", ".")
        self.search(command)
        self.commit({"b.py": "def fresh():\n    return 1\n"}, at=time.time() + 60)
        self.assertEqual(self.cli("check", ".", "--base", "main"), (0, "SEARCHED OK"))

    def test_no_search_and_a_late_one_are_refused_by_item_commit_and_command(self):
        _, command = self.cli("launch", ".")
        sha = self.commit({"b.py": "def fresh():\n    return 1\n"}, at=time.time() - 60)
        for late in (False, True):
            if late:
                self.search(command)
            code, out = self.cli("check", ".", "--base", "main")
            self.assertEqual(code, 1)
            self.assertIn("b.py:fresh", out)
            self.assertIn(sha[:10], out)
            self.assertTrue(out.endswith(command), out)
        self.git("commit", "-q", "--amend", "--no-edit", at=time.time() + 60)
        self.assertEqual(self.cli("check", ".", "--base", "main")[0], 0)

    def test_no_launch_record_is_refused_only_when_an_item_is_new(self):
        self.commit({"a.py": "def old():\n    return 2\n"})
        self.assertEqual(self.cli("check", ".", "--base", "main")[0], 0)
        self.commit({"b.py": "def fresh():\n    return 1\n"})
        code, out = self.cli("check", ".", "--base", "main")
        self.assertEqual(code, 1)
        self.assertIn("no launch record", out)
        self.assertIn("launch .", out)

    def test_another_branchs_search_never_counts_and_another_worktree_reads_the_lane(self):
        self.search(self.cli("launch", ".")[1])
        self.git("checkout", "-q", "-b", "fix/two")
        self.cli("launch", ".")
        self.commit({"b.py": "def fresh():\n    return 1\n"}, at=time.time() + 60)
        self.assertEqual(self.cli("check", ".", "--base", "main")[0], 1)
        self.search(self.cli("launch", ".")[1])
        other = self.repo.parent / "other"
        self.git("worktree", "add", "-q", "--detach", str(other), "fix/two")
        self.assertEqual(self.cli("check", ".", "--base", "main", "--branch", "fix/two", cwd=other)[0], 0)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_relaunch_on_the_same_work_keeps_the_lane_and_a_recut_branch_opens_a_new_one(self):
        first = searched.launch(self.repo)
        self.commit({"a.py": "def old():\n    return 2\n"})
        self.assertEqual(searched.launch(self.repo), first)
        self.git("checkout", "-q", "--orphan", "tmp")
        self.git("commit", "-q", "-m", "other history")
        self.git("branch", "-f", "fix/one", "tmp")
        self.git("checkout", "-q", "fix/one")
        self.assertNotEqual(searched.launch(self.repo).lane.run, first.lane.run)

    def test_a_broken_record_and_a_detached_launch_are_refused(self):
        rec = searched.launch(self.repo)
        (Path(rec.lane.trace).parent / searched.RECORD).write_text("{}", encoding="utf-8")
        self.commit({"b.py": "def fresh():\n    return 1\n"})
        self.assertEqual(self.cli("check", ".", "--base", "main")[0], 1)
        self.git("checkout", "-q", "--detach")
        self.assertEqual(self.cli("launch", ".")[0], 1)

    def test_items_are_listed_per_module_oldest_first(self):
        self.commit({"m/x.py": "def one():\n    return 1\n"}, at=1.7e9)
        self.commit({"n/y.py": "def two():\n    return 1\n", "m/x.py": "def one():\n    return 2\n"}, at=1.8e9)
        got = list(searched.new_items(self.repo, "main", "HEAD", {"m": ["m"], "n": ["n"]}))
        self.assertEqual([(m, i.id, i.at) for m, i in got][0], ("m", "m/x.py:one", 1.7e9))
        self.assertIn(("n", "n/y.py:two", 1.8e9), [(m, i.id, i.at) for m, i in got])

    def test_commits_of_a_known_ref_are_not_the_lanes(self):
        self.commit({"b.py": "def theirs():\n    return 1\n"})
        self.git("branch", "trunk")
        self.assertEqual(searched.check_lane(self.repo, "main", known=["trunk"]), [])
        self.assertEqual(len(searched.check_lane(self.repo, "main")), 1)

    def test_a_search_event_of_another_run_is_not_counted(self):
        ev = tracelog.payload_event(tracelog.Search("q", 1), 5.0, row="r", run="old", step="find")
        self.assertEqual(searched.first_searches([ev], "new"), {})
        self.assertEqual(searched.first_searches([ev], "old"), {"r": 5.0})


if __name__ == "__main__":
    unittest.main()
