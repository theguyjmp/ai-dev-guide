"""land.py --batch (parallel-build-hosts PB7): section 3's blame over typed outcomes, the candidate composer, and a
batch land on the toy repo of test_land.

Run from the scripts dir: py -3 -m unittest tests.test_land_batch
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import anchors  # noqa: E402
import land_batch as lb  # noqa: E402
import stack  # noqa: E402
from tests import test_land  # noqa: E402
from tests.test_land import ACCEPTANCE, FUNCTIONS, LAND, PY, git, write  # noqa: E402

P, F, N = anchors.IdOutcome.PASS, anchors.IdOutcome.FAIL, anchors.IdOutcome.NONE


class Reruns:
    """A Probe whose reds are rules: `on_main` the ids red on main; `by` {frozenset of rows that must all be on the
    tree: ids red then}. It records every rerun asked for."""

    def __init__(self, on_main=(), by=None):
        self.on_main, self.by, self.asked = frozenset(on_main), by or {}, []

    def main_red(self, ids):
        self.asked.append(("main", ids))
        return ids & self.on_main

    def red_with(self, rows, ids):
        self.asked.append((rows, ids))
        return frozenset(i for need, red in self.by.items() if need <= set(rows) for i in red) & ids


def member(row, *ids, unproven=(), inputs=()):
    return lb.Member(row, tuple(ids) or (f"t_{row}",), tuple(unproven), tuple(inputs))


def fates(v):
    return {p.row: (p.fate, p.cause) for p in v.placed}


class BlameTest(unittest.TestCase):
    def test_all_green_lands_every_member_proven_by_its_ids(self):
        v = lb.blame([member("A"), member("B")], {}, {"t_A": P, "t_B": P}, Reruns())
        self.assertTrue(v.lands)
        self.assertEqual(fates(v), {"A": (lb.Fate.LAND, lb.Cause.PASSED), "B": (lb.Fate.LAND, lb.Cause.PASSED)})

    def test_own_fail_goes_back_alone_and_the_rest_regate(self):
        probe = Reruns()
        v = lb.blame([member("A"), member("B")], {}, {"t_A": F, "t_B": P}, probe)
        self.assertEqual(fates(v), {"A": (lb.Fate.BACK, lb.Cause.OWN_FAIL), "B": (lb.Fate.REGATE, lb.Cause.LEFT)})
        self.assertEqual(probe.asked, [])  # an own FAIL needs no rerun

    def test_a_stub_red_member_lands_held_uncharged(self):
        v = lb.blame([member("A", unproven=("D",)), member("B")], {}, {"t_A": N, "t_B": P}, Reruns())
        self.assertTrue(v.lands)
        self.assertEqual(fates(v)["A"], (lb.Fate.LAND, lb.Cause.NOT_PASSED))

    def test_a_fail_over_an_unproven_dep_lands_held_deps_and_with_every_dep_proven_goes_back(self):
        v = lb.blame([member("A", unproven=("D",)), member("B")], {}, {"t_A": F, "t_B": P}, Reruns())
        self.assertEqual(fates(v)["A"], (lb.Fate.LAND, lb.Cause.DEP_UNPROVEN))
        self.assertEqual(v.placed[0].names, ("D",))
        self.assertTrue(v.lands)
        back = lb.blame([member("A"), member("B")], {}, {"t_A": F, "t_B": P}, Reruns())
        self.assertEqual(back.rows(lb.Fate.BACK), ("A",))  # back to its builder; B is not refused, it re-gates

    def test_a_non_member_red_also_red_on_main_is_a_main_flake_and_nobody_is_blamed(self):
        probe = Reruns(on_main={"t_P"})
        v = lb.blame([member("A"), member("B")], {}, {"t_A": P, "t_B": P, "t_P": F}, probe)
        self.assertTrue(v.lands)
        self.assertEqual(v.flakes, ("t_P",))
        self.assertEqual(probe.asked, [("main", frozenset({"t_P"}))])

    def test_a_cross_member_helper_break_is_blamed_by_bisect(self):
        probe = Reruns(by={frozenset({"C"}): {"t_P"}})
        v = lb.blame([member(r) for r in "ABCD"], {}, {**{f"t_{r}": P for r in "ABCD"}, "t_P": F}, probe)
        self.assertEqual(v.rows(lb.Fate.BACK), ("C",))
        self.assertEqual(fates(v)["C"], (lb.Fate.BACK, lb.Cause.BISECT))
        self.assertEqual(v.rows(lb.Fate.REGATE), ("A", "B", "D"))

    def test_an_interaction_splits_into_halves(self):
        probe = Reruns(by={frozenset({"A", "C"}): {"t_P"}})
        v = lb.blame([member(r) for r in "ABCD"], {}, {**{f"t_{r}": P for r in "ABCD"}, "t_P": F}, probe)
        self.assertEqual(v.halves, (("A", "B"), ("C", "D")))
        self.assertEqual(v.rows(lb.Fate.SPLIT), ("A", "B", "C", "D"))
        self.assertEqual(v.rows(lb.Fate.BACK), ())

    def test_a_broken_build_bisects_by_member_with_no_main_rerun(self):
        probe = Reruns(by={frozenset({"B"}): {lb.BUILD}})
        v = lb.blame([member("A"), member("B")], {}, {lb.BUILD: F}, probe)
        self.assertEqual(fates(v), {"A": (lb.Fate.REGATE, lb.Cause.LEFT), "B": (lb.Fate.BACK, lb.Cause.BUILD)})
        self.assertNotIn("main", [a for a, _ in probe.asked])

    def test_a_helper_edit_that_changes_another_members_judge_lands_it_held_inputs(self):
        v = lb.blame([member("A", inputs=("tests/helpers.py",)), member("B")], {}, {"t_A": F, "t_B": P}, Reruns())
        self.assertEqual(fates(v)["A"], (lb.Fate.LAND, lb.Cause.JUDGE_CHANGED))
        self.assertTrue(v.lands)

    def test_ready_held_riders_prove_in_the_gate_with_no_build_and_a_held_chain_in_one_gate(self):
        v = lb.blame([member("Y")], {"H1": ("t_H1",), "H2": ("t_H2",)}, {"t_Y": P, "t_H1": P, "t_H2": P}, Reruns())
        self.assertEqual(v.proves, ("H1", "H2"))

    def test_a_held_riders_fail_routes_it_and_blames_no_member(self):
        probe = Reruns()
        v = lb.blame([member("A")], {"H": ("t_H",)}, {"t_A": P, "t_H": F}, probe)
        self.assertTrue(v.lands)
        self.assertEqual((v.routed, v.proves, probe.asked), (("H",), (), []))


class LandRowsTest(unittest.TestCase):
    def test_the_rest_regate_once_then_stay_queued_and_halves_gate_alone_in_plan_order(self):
        seen = []

        def gate(group):
            seen.append(group)
            if group == ("A", "B", "C", "D"):
                return lb.Verdict((lb.Placed("A", lb.Fate.BACK, lb.Cause.OWN_FAIL),
                                   *(lb.Placed(r, lb.Fate.REGATE, lb.Cause.LEFT) for r in "BCD")))
            if group == ("B", "C", "D"):
                return lb.Verdict(tuple(lb.Placed(r, lb.Fate.SPLIT, lb.Cause.INTERACTION) for r in group),
                                  halves=(("B",), ("C", "D")))
            return lb.Verdict(tuple(lb.Placed(r, lb.Fate.LAND, lb.Cause.PASSED) for r in group))
        got = lb.land_rows("ABCD", gate)
        self.assertEqual(seen, [("A", "B", "C", "D"), ("B", "C", "D"), ("B",), ("C", "D")])
        self.assertEqual({r: p.fate for r, p in got.items()},
                         {"A": lb.Fate.BACK, "B": lb.Fate.LAND, "C": lb.Fate.LAND, "D": lb.Fate.LAND})


class CandidateTest(unittest.TestCase):
    def repo(self):
        repo = tempfile.mkdtemp(prefix="batchcand-")
        subprocess.run(["git", "init", "-q", repo], check=True)
        for key, val in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            git(repo, "config", key, val)
        git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
        write(repo, {"a.txt": "a\n", "b.txt": "b\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        return repo

    def branch(self, repo, name, files):
        git(repo, "checkout", "-q", "-b", name, "main")
        write(repo, files)
        git(repo, "commit", "-qam", name)
        git(repo, "checkout", "-q", "main")
        return git(repo, "rev-parse", name)

    def test_main_plus_each_member_with_main_first_parent_and_a_conflict_ejected(self):
        repo = self.repo()
        main = git(repo, "rev-parse", "main")
        x = self.branch(repo, "x", {"a.txt": "ax\n"})
        y = self.branch(repo, "y", {"b.txt": "by\n"})
        z = self.branch(repo, "z", {"a.txt": "az\n"})
        got = stack.candidate(Path(repo), main, [("X", x), ("Y", y), ("Z", z)])
        self.assertEqual(got.parts, ("X", "Y"))
        self.assertEqual(list(got.ejected), ["Z"])
        self.assertIn("a.txt", got.ejected["Z"])
        self.assertEqual(git(repo, "show", f"{got.sha}:a.txt") + git(repo, "show", f"{got.sha}:b.txt"), "axby")
        first = git(repo, "rev-list", "--first-parent", got.sha).splitlines()
        self.assertEqual(first[-1], main)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", got.sha), f"land Y: stack batch onto {main[:12]}")


SUB = ("import sys\n\nop, a, b = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])\n"
       "print({expr} if op == 'sub' else '?')\n")


class BatchLandTest(unittest.TestCase):
    """`land.py --batch F2,F3` on test_land's toy repo: F2 (toy.py mul) and F3 (extra.py sub), disjoint files."""
    make_repo, state, log = test_land.LandTest.make_repo, test_land.LandTest.state, test_land.LandTest.log

    def make_batch(self, sub="a - b"):
        repo = self.make_repo()
        rows = FUNCTIONS + ("| F3 | 1 | toy | F1 | extra.py | extra.py | `tests/acceptance/test_sub.py::test_sub` "
                            "| planned |\n")
        sub_test = ACCEPTANCE.format(op="sub", want=-1).replace('"toy.py"', '"extra.py"')
        write(repo, {"spec/FUNCTIONS.md": rows, "tests/acceptance/test_sub.py": sub_test})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "plan F3")
        git(repo, "checkout", "-q", "-b", "fn/F3")
        write(repo, {"extra.py": SUB.format(expr=sub)})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "build F3")
        git(repo, "checkout", "-q", "main")
        return repo

    def batch(self, repo, rows="F2,F3"):
        r = subprocess.run([PY, LAND, "--repo", repo, "--batch", rows, "--wait", "0", "--timeout", "120"],
                           capture_output=True, text=True, timeout=300)
        return r.returncode, r.stdout.strip(), r.stderr

    def test_two_members_land_proven_through_one_candidate(self):
        repo = self.make_batch()
        before = git(repo, "rev-parse", "main")
        code, out, err = self.batch(repo)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven; proven F3")
        self.assertEqual(git(repo, "rev-parse", "main~3"), before)  # the candidate: main first, then F2, then F3
        text = git(repo, "show", "main:spec/FUNCTIONS.md")
        self.assertRegex(text, r"(?m)^\| F2 \|.*\| proven *\|$")
        self.assertRegex(text, r"(?m)^\| F3 \|.*\| proven *\|$")
        st = self.state(repo)["functions"]
        self.assertEqual((st["F2"]["status"], st["F3"]["status"]), ("proven", "proven"))
        events = [(e["fn"], e["event"]) for e in self.log(repo)]
        self.assertEqual(events[-2:], [("F2", "land_ok"), ("F3", "land_ok")])

    def test_a_member_that_conflicts_is_ejected_and_the_rest_land_without_it(self):
        repo = self.make_batch()
        git(repo, "checkout", "-q", "fn/F3")
        write(repo, {"toy.py": test_land.toy(mul="b * a")})
        git(repo, "commit", "-qam", "F3 also edits toy.py")
        git(repo, "checkout", "-q", "main")
        code, out, err = self.batch(repo)
        self.assertEqual(code, 1, out + err)
        self.assertIn("F3: back conflict", out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven")
        self.assertEqual(self.state(repo)["functions"]["F2"]["status"], "proven")

    def test_an_own_fail_member_goes_back_alone_and_the_other_lands_after_one_regate(self):
        repo = self.make_batch(sub="a + b")
        code, out, err = self.batch(repo)
        self.assertEqual(code, 1, out + err)
        self.assertIn("F3: back own_fail", out)
        self.assertIn("F2: land passed", out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven")
        self.assertRegex(git(repo, "show", "main:spec/FUNCTIONS.md"), r"(?m)^\| F3 \|.*\| planned *\|$")
        st = self.state(repo)["functions"]
        self.assertEqual((st["F2"]["status"], st["F3"]["status"]), ("proven", "planned"))
        self.assertTrue(st["F3"]["last_reason"].startswith("back own_fail"), st["F3"])


if __name__ == "__main__":
    unittest.main()
