"""land.advance_main (PB9b, M8): the one code that moves main on the skill path. Under the main lock it compares main
with the gate's base and advances by compare-and-swap; when main moved it releases the lock, reruns on the merged tree
outside it and tries again. It runs only on the project's `[harness] main_host` (the hub when none is set).

Run from the scripts dir: py -3 -m unittest tests.test_advance_main
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import land  # noqa: E402
import remote  # noqa: E402
from tests import test_land_throughput as throughput  # noqa: E402  its make_par fixture, not its cases


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text):
    Path(repo, name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


class Fake:
    """A landing whose candidate is a commit on a side branch; it records whether the main lock was held at each
    step, and can move main once (a concurrent land) just before the first compare-and-swap."""

    def __init__(self, repo, race=0, red=False):
        self.repo, self.race, self.red, self.seen = repo, race, red, []

    def locked(self):
        return os.path.exists(land.lock_path(self.repo))

    def commit(self, main_at_gate):
        self.seen.append(("commit", main_at_gate, self.locked()))
        if self.race:
            self.race -= 1
            git(self.repo, "checkout", "-q", "main")
            commit(self.repo, f"other{self.race}.txt", "x\n")
        git(self.repo, "checkout", "-q", "-B", "cand", "main")
        return commit(self.repo, f"cand-{main_at_gate[:7]}.txt", "c\n")

    def move(self, new, main_at_gate):
        self.seen.append(("move", main_at_gate, self.locked()))
        land.advance(self.repo, "main", new, main_at_gate)

    def rerun(self, main_at_gate, main_now):
        self.seen.append(("rerun", main_at_gate, self.locked()))
        if self.red:
            raise land.LandFail("regression: proven F9 fails on the merged tree")


class AdvanceMain(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="advmain-")
        self.addCleanup(shutil.rmtree, self.repo, True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self.base = commit(self.repo, "overhaul.toml", "[commands]\n")
        git(self.repo, "checkout", "-q", "--detach")  # main is not checked out: advance moves the ref only

    def test_an_unmoved_main_advances_by_compare_and_swap_with_no_rerun(self):
        fake = Fake(self.repo)
        got = land.advance_main(self.repo, "main", self.base, fake)
        self.assertEqual(git(self.repo, "rev-parse", "main"), got.sha)
        self.assertEqual((got.main_at_gate, got.reruns), (self.base, 0))
        self.assertEqual([s[0] for s in fake.seen], ["commit", "move"])
        self.assertFalse(fake.locked(), "the main lock outlived the compare-and-swap")

    def test_a_moved_main_reruns_outside_the_lock_and_the_lock_is_held_only_for_the_swap(self):
        fake = Fake(self.repo, race=1)
        got = land.advance_main(self.repo, "main", self.base, fake)
        moved = git(self.repo, "rev-parse", "main~1")
        self.assertEqual(got.reruns, 1)
        self.assertEqual(got.main_at_gate, moved)
        self.assertEqual(git(self.repo, "rev-parse", "main"), got.sha)
        self.assertEqual(fake.seen, [("commit", self.base, False), ("rerun", self.base, False),
                                     ("commit", moved, False), ("move", moved, True)])

    def test_a_red_rerun_refuses_and_main_stays_where_the_other_land_put_it(self):
        fake = Fake(self.repo, race=1, red=True)
        with self.assertRaises(land.LandFail) as cm:
            land.advance_main(self.repo, "main", self.base, fake)
        self.assertIn("regression: proven F9", str(cm.exception))
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s", "main"), "other0.txt")
        self.assertNotIn("move", [s[0] for s in fake.seen])
        self.assertFalse(fake.locked())

    def test_a_main_that_keeps_moving_is_a_typed_refusal_after_the_retries(self):
        fake = Fake(self.repo, race=3)
        with self.assertRaises(land.MainKeptMoving) as cm:
            land.advance_main(self.repo, "main", self.base, fake, tries=3)
        self.assertEqual(cm.exception.tries, 3)
        self.assertNotIn("move", [s[0] for s in fake.seen])

    def test_on_a_host_other_than_main_host_it_refuses_with_a_typed_reason_and_touches_nothing(self):
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, "overhaul.toml", '[commands]\n\n[harness]\nmain_host = "worker2"\n')
        git(self.repo, "checkout", "-q", "--detach")
        head = git(self.repo, "rev-parse", "main")
        fake = Fake(self.repo)
        with mock.patch.object(remote, "this_host", return_value="laptop"):
            with self.assertRaises(land.NotMainHost) as cm:
                land.advance_main(self.repo, "main", head, fake)
        self.assertEqual((cm.exception.host, cm.exception.main_host), ("laptop", "worker2"))
        self.assertEqual((fake.seen, git(self.repo, "rev-parse", "main")), ([], head))
        with mock.patch.object(remote, "this_host", return_value="Worker2"):  # host names ignore case
            self.assertEqual(land.advance_main(self.repo, "main", head, fake).reruns, 0)

    def test_with_no_main_host_main_moves_on_the_hub_as_today(self):
        self.assertEqual(remote.main_host({}), "")
        self.assertEqual(remote.main_host({"harness": {"main_host": " hub-1 "}}), "hub-1")
        with mock.patch.object(remote, "this_host", return_value="anything"):
            self.assertEqual(land.advance_main(self.repo, "main", self.base, Fake(self.repo)).reruns, 0)

    def test_a_held_caller_lock_is_kept_and_never_taken_twice(self):
        self.assertTrue(land.acquire_lock(self.repo, 5))
        self.addCleanup(land.release_lock, self.repo)
        fake = Fake(self.repo, race=1)
        got = land.advance_main(self.repo, "main", self.base, fake, held=True)
        self.assertEqual(got.reruns, 1)
        self.assertTrue(all(s[2] for s in fake.seen), fake.seen)


class CommitLandOutsideTheLock(unittest.TestCase):
    """commit_land(held=False), main_stacked's path: a gate whose base moved reruns through `regate` outside the main
    lock; the lock is taken only for the compare-and-swap (land.advance of main)."""
    make_repo, land = throughput.LandTest.make_repo, throughput.LandTest.land  # fixtures only: no case reruns here
    make_par = throughput.ParallelLandTest.make_par

    def test_a_moved_base_regates_outside_the_lock_and_swaps_under_it(self):
        repo = self.make_par()
        ctx = land.gate_branch(repo, "F3", "main", 120, own=True)
        code, out, err = self.land(repo)  # F2 lands meanwhile
        self.assertEqual(code, 0, out + err)
        seen, regate, advance = [], land.regate, land.advance
        locked = lambda: os.path.exists(land.lock_path(repo))  # noqa: E731

        def spy_regate(*a, **k):
            seen.append(("regate", locked()))
            return regate(*a, **k)

        def spy_advance(r, branch, new, old):
            seen.append((f"advance {branch}", locked()))
            return advance(r, branch, new, old)
        with mock.patch.object(land, "regate", spy_regate), mock.patch.object(land, "advance", spy_advance):
            land.commit_land(repo, ctx, "main", 120, held=False)
        self.assertEqual(seen[:2], [("regate", False), ("advance main", True)])
        self.assertFalse(locked())
        self.assertEqual(ctx["regate"], "partial regate: 2 of 3 proven rows (landed modules: toy)")
        self.assertRegex(git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F3 \|.*\| proven *\|$")


if __name__ == "__main__":
    unittest.main()
