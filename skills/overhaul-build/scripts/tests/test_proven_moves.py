"""One writer of `proven` (judge-files ownership 1, the fix-10 ruling): land.proven_moves on the shared fixture
tests/fixtures/proven_moves.json, land.land_subject, and land.hand_proven over fixture repos (the guard's and
plan_land's one check). Run from the scripts dir:  py -3 -m unittest tests.test_proven_moves
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import fntable  # noqa: E402
import land  # noqa: E402
import periodic  # noqa: E402
from land import LandKind, LandSubject, MoveWhy, ProvenMove  # noqa: E402

FIXTURE = json.loads((SCRIPTS / "tests/fixtures/proven_moves.json").read_text(encoding="utf-8"))
HEAD = "| id | status | acceptance |\n|---|---|---|\n"


def table(**rows):
    return HEAD + "".join(f"| {fid} | {status} | tests/acceptance/{fid}.rs::t |\n" for fid, status in rows.items())


class ProvenMovesTest(unittest.TestCase):
    def test_the_shared_fixture(self):
        for c in FIXTURE["cases"]:
            got = land.proven_moves(c["before"], c["after"], c["merged"])
            self.assertEqual(got, tuple(ProvenMove(r, MoveWhy(w)) for r, w in c["moves"]), c["name"])

    def test_every_table_problem_raises(self):
        good = table(r1="planned")
        for c in FIXTURE["problems"]:
            for before, after in ((c["text"], good), (good, c["text"])):
                with self.assertRaises(fntable.FnTableError, msg=c["name"]):
                    land.proven_moves(before, after)

    def test_no_file_is_no_rows(self):
        self.assertEqual(land.proven_moves(None, table(r1="proven")), (ProvenMove("r1", MoveWhy.ADDED_PROVEN),))
        self.assertEqual(land.proven_moves(table(r1="proven"), None), ())


class LandSubjectTest(unittest.TestCase):
    def test_each_kind(self):
        cases = {"land F1: proven": LandSubject(LandKind.PROVEN, "F1", frozenset({"F1"})),
                 "land F1: proven; proven F2 F3": LandSubject(LandKind.PROVEN, "F1", frozenset({"F1", "F2", "F3"})),
                 "land F1: held (inputs); proven F2": LandSubject(LandKind.HELD, "F1", frozenset({"F2"})),
                 "polish x-1: regenerate INDEX; proven F2": LandSubject(LandKind.POLISH, "x-1", frozenset({"F2"})),
                 "reprove: proven F2 F3": LandSubject(LandKind.REPROVE, None, frozenset({"F2", "F3"})),
                 "reprove: proven F2 (evidence notes/e.md)": LandSubject(LandKind.REPROVE, None, frozenset({"F2"})),
                 "land F1: merge main into fn/F1": LandSubject(LandKind.MERGE, "F1", frozenset()),
                 "polish x-1: merge main into fix/x-1": LandSubject(LandKind.MERGE, "x-1", frozenset())}
        for subject, want in cases.items():
            self.assertEqual(land.land_subject(subject), want, subject)
        for other in ("plan: F1 proven", "land F1 proven", "fix F1: proven", "land F1: proven by hand"):
            self.assertIsNone(land.land_subject(other), other)

    def test_culprit_fid_reads_the_same_subjects(self):
        self.assertEqual(periodic.culprit_fid("land F012: proven"), "F012")
        self.assertEqual(periodic.culprit_fid("reprove: proven F1"), "")


class HandProvenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@e.x")
        self.git("config", "user.name", "t")
        self.base = self.commit(table(r1="planned", r2="planned"), "plan: r1 r2")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, text, subject):
        path = Path(self.repo, "spec/FUNCTIONS.md")
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def test_only_land_tip_naming_exactly_its_rows_passes(self):
        new = self.commit(table(r1="proven", r2="planned"), "land r1: proven")
        self.assertEqual(land.hand_proven(self.repo, self.base, new, "land"), [])
        for writer in ("plan", "hand", "drive", "fix"):
            self.assertTrue(land.hand_proven(self.repo, self.base, new, writer), writer)

    def test_a_tip_moving_a_row_it_does_not_name_is_refused(self):
        new = self.commit(table(r1="proven", r2="proven"), "land r1: proven")
        bad = land.hand_proven(self.repo, self.base, new, "land")
        self.assertTrue(any(" r2: to_proven" in b for b in bad), bad)

    def test_a_land_subject_below_the_tip_and_a_merge_tip_are_refused(self):
        self.commit(table(r1="proven", r2="planned"), "land r1: proven")
        new = self.commit(table(r1="proven", r2="planned") + "\n", "land r2: held (inputs)")
        self.assertTrue(any("below land.py's tip" in b for b in land.hand_proven(self.repo, self.base, new, "land")))
        merge_tip = self.commit(table(r1="planned", r2="planned"), "land r1: merge main into fn/r1")
        self.assertTrue(any("no landing's tip" in b for b in land.hand_proven(self.repo, new, merge_tip, "land")))

    def test_kept_proven_and_an_added_proven_row_are_refused(self):
        proven = self.commit(table(r1="proven", r2="planned"), "land r1: proven")
        kept = self.commit(table(r1="proven", r2="planned").replace("r1.rs::t", "r1.rs::u"), "plan: retarget r1")
        self.assertTrue(any("kept_proven" in b for b in land.hand_proven(self.repo, proven, kept, "plan")))
        added = self.commit(table(r1="proven", r2="planned", r3="proven"), "plan: r3")
        self.assertTrue(any("r3: added_proven" in b for b in land.hand_proven(self.repo, kept, added, "plan")))

    def test_a_branch_merged_into_main_holding_a_move_is_refused(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit(table(r1="proven", r2="planned"), "fix: tidy")
        self.git("checkout", "-q", "main")
        Path(self.repo, "notes.txt").write_text("x\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "notes")
        self.git("merge", "-q", "--no-edit", "side")
        new = self.git("rev-parse", "HEAD")
        self.assertTrue(land.hand_proven(self.repo, self.base, new, "plan"))

    def chain(self, *cells):
        """A FUNCTIONS text of rows r1..rn, each depending on the one before (stack.settle's dep term)."""
        return "| id | deps | status | acceptance |\n|---|---|---|---|\n" + "".join(
            f"| r{i} | {f'r{i - 1}' if i > 1 else '-'} | {c} | tests/acceptance/r{i}.rs::t |\n" for i, c in enumerate(cells, 1))

    def test_settle_s_held_moves_pass_and_a_hand_move_to_held_is_refused(self):
        """RS1: a move to held is settle's (a proven row whose dep is not proven, a chain in one commit) or J1's own
        `land <fid>: held`; a proven row whose deps are proven, or a planned row, moved to held by hand is refused."""
        old = self.commit(self.chain("proven", "proven", "proven", "planned"), "land r3: proven")
        new = self.commit(self.chain("planned", "held", "held", "planned"), "reprove: settle (r1's stub came back)")
        self.assertEqual([b for b in land.hand_proven(self.repo, old, new, "plan") if "to_held" in b], [])
        old = self.commit(self.chain("proven", "proven", "proven", "planned"), "land r1: proven; proven r2 r3")
        for cells in (("proven", "held", "proven", "planned"), ("proven", "proven", "proven", "held")):
            new = self.commit(self.chain(*cells), "plan: hold by hand")
            bad = [b for b in land.hand_proven(self.repo, old, new, "plan") if "to_held" in b]
            self.assertEqual([b.split()[1] for b in bad], [f"r{cells.index('held') + 1}:"], (cells, bad))
            self.commit(self.chain("proven", "proven", "proven", "planned"), "revert")
            old = self.git("rev-parse", "HEAD")
        new = self.commit(self.chain("proven", "proven", "proven", "held"), "land r4: held (inputs)")
        self.assertEqual([b for b in land.hand_proven(self.repo, old, new, "land") if "to_held" in b], [])

    def test_the_cli_exits_1_with_lines_and_2_on_a_failure(self):
        new = self.commit(table(r1="proven", r2="planned"), "plan: r1 proven")
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPTS / "land.py"), "--hand-proven", *a,  # noqa: E731
                                         "--repo", self.repo], capture_output=True, text=True)
        self.assertEqual(run(self.base, new, "--writer", "plan").returncode, 1)
        self.assertEqual(run(self.base, "nosuchrev", "--writer", "plan").returncode, 2)


if __name__ == "__main__":
    unittest.main()
