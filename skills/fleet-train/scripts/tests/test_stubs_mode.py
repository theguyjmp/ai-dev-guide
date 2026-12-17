"""PB14: fleet-train in `stubs` mode. The frontier admits a row on its deps' stubs (PB4s's `stubbed`), keeps two
claims apart by item, not file (PB5's `items_overlap`), `Trunk.push` refuses a diff editing another row's item (PB5's
`foreign_items`), and the verifier's gate lands a landing row `held` DEPS, uncharged, on a stub red of a stacked dep
(PB16's `red_kind`) or an own FAIL while a dep is unproven (clause 2). The unbuilt steps are faked at seams.py.

Usage: py -3 tests/test_stubs_mode.py"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-stubs-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import gate_sha as g  # noqa: E402
import harness as h  # noqa: E402
import seams  # noqa: E402
import stack  # noqa: E402
import trunk as tk  # noqa: E402


def spec(deps, files=None, **status):
    """{row: row dict} with the given deps and statuses, one module each; `files` {row: [file]} (default R.rs)."""
    files = files or {}
    return {r: {"id": r, "status": s, "deps": deps.get(r, []), "module": r.lower(), "tests": [f"tests/{r}.rs::t"],
                "file_list": files.get(r, [f"{r}.rs"])} for r, s in status.items()}


CHAIN = {"R2": ["R1"], "R3": ["R2"]}


def fake_buildable(deps, mode, stubbed):
    """The test's stand-in for PB4s's rule: in stubs mode an unproven dep admits when its called items are on main."""
    if mode == seams.STUBS:
        return all(stubbed.get(d, False) for d in stack.unproven_deps(deps) if deps[d] is not stack.DepState.HELD)
    return stack.buildable(deps, mode)


class Frontier(unittest.TestCase):
    def setUp(self):
        h.ST.mkdir(parents=True, exist_ok=True)
        for f in ("held-rows.txt", "priority.json", "batch.json"):
            (h.ST / f).unlink(missing_ok=True)

    def front(self, rows, mode, stubbed=lambda row, deps: {d: True for d in deps}, claims=None):
        with mock.patch.object(h, "stack_mode", lambda: mode), mock.patch.object(seams, "buildable", fake_buildable), \
                mock.patch.object(seams, "stubbed", stubbed):
            return h.frontier(rows, claims or {}, [], {})

    def test_reviewed_mode_is_today_s_frontier(self):
        rows = spec(CHAIN, R1="planned", R2="planned", R3="planned")
        self.assertEqual(self.front(rows, stack.StackMode.REVIEWED), ["R1"])
        self.assertEqual(h.stack_mode(), stack.StackMode.REVIEWED)  # no harness.toml key: today's mode

    def test_stubs_mode_holds_every_planned_row_whose_called_items_are_stubs(self):
        rows = spec(CHAIN, R1="planned", R2="planned", R3="planned")
        self.assertEqual(self.front(rows, seams.STUBS), ["R1", "R2", "R3"])

    def test_a_dep_whose_called_item_is_not_on_main_does_not_admit(self):
        rows = spec(CHAIN, R1="planned", R2="planned", R3="planned")
        self.assertEqual(self.front(rows, seams.STUBS, stubbed=lambda row, deps: {d: d != "R2" for d in deps}),
                         ["R1", "R2"])

    def test_stubs_mode_is_read_from_harness_toml(self):
        with mock.patch.object(h, "harness_toml", lambda: {"stacked_starts": "stubs"}):
            self.assertEqual(h.stack_mode(), seams.STUBS)

    def test_stubs_mode_before_pb4s_is_refused_never_guessed(self):
        rows = spec(CHAIN, R1="planned", R2="planned", R3="planned")
        with mock.patch.object(h, "stack_mode", lambda: seams.STUBS), self.assertRaises(seams.NotBuilt):
            h.frontier(rows, {}, [], {})


class ItemOverlap(unittest.TestCase):
    def setUp(self):
        Frontier.setUp(self)
        self.rows = spec({}, {"A": ["lib.rs"], "B": ["lib.rs"]}, A="planned", B="planned")
        self.claims = {"1": {"row": "A"}}

    def front(self, overlap):
        with mock.patch.object(seams, "items_overlap", overlap):
            return h.frontier(self.rows, self.claims, [], {})

    def test_two_rows_with_disjoint_items_in_one_file_are_both_claimable(self):
        self.assertEqual(self.front(lambda a, b: False), ["B"])

    def test_rows_sharing_an_item_never_run_together(self):
        self.assertEqual(self.front(lambda a, b: True), [])

    def test_with_no_index_the_path_rule_holds(self):
        self.assertEqual(self.front(lambda a, b: None), [])
        self.assertEqual(h.frontier(self.rows, self.claims, [], {}), [])  # the seam's own answer on this base


def git(d, *a) -> str:
    return subprocess.run(["git", *a], cwd=d, check=True, capture_output=True, text=True).stdout.strip()


class ForeignItems(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp(dir=TMP))
        self.repo, st = d / "repo", d / "state"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "lib.rs").write_text("fn a() {}\nfn b() {}\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "root")
        self.root = git(self.repo, "rev-parse", "HEAD")
        for b in ("integ", "verified"):
            git(self.repo, "branch", "-f", b)
        (self.repo / "lib.rs").write_text("fn a() {}\nfn b() { 1; }\n", encoding="utf-8")
        git(self.repo, "commit", "-qam", "A edits b")
        self.sha = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "--detach", self.root)
        self.t = tk.Trunk(self.repo, st)
        self.log = f"CHECKED {self.sha} {self.t.patch_id(self.root, self.sha)}\nGATES OK\n"

    def test_a_push_editing_another_row_s_item_is_refused_with_foreign_item(self):
        seen = []

        def foreign(tree, base, head, row):
            seen.append((Path(tree), base, head, row))
            return [seams.ForeignItem("lib.rs::b", "B")] if row == "A" else []

        with mock.patch.object(seams, "foreign_items", foreign):
            code, why = self.t.push(self.sha, self.root, self.log, name="A", rows=("A",))
        self.assertEqual(code, tk.REFUSED)
        self.assertIn("ForeignItem lib.rs::b (owner B)", why)
        self.assertEqual(seen, [(self.repo, self.root, self.sha, "A")])
        self.assertEqual(self.t.rev(tk.TRUNK), self.root)  # nothing swapped
        self.assertEqual(self.t.receipts(), {})  # and no receipt

    def test_a_push_editing_only_its_own_items_is_pushed(self):
        code, _ = self.t.push(self.sha, self.root, self.log, name="A", rows=("A",))
        self.assertEqual(code, tk.PUSHED)


class VerifierClause(unittest.TestCase):
    """gate_sha.judge on a trunk push (never a train entry): the gated prefix lands A, which calls dep D."""

    def judge(self, d_status, own, stub_red=lambda node, log, row: None):
        rows = spec({"A": ["D"]}, D=d_status, A="planned")
        landed = []
        fakes = {"checkout": lambda sha: None}
        hfakes = {"batch_review": lambda *a, **k: [], "dup_text": lambda d: "", "save": lambda *a, **k: None,
                  "load": lambda name, default: default, "gate": lambda new, rows_: (True, [], ""),
                  "parse_spec": lambda text: rows, "known_red_tests": lambda: set()}
        sfakes = {"own_fails": lambda sha: own, "stub_red": stub_red, "land_held": landed.append}
        with mock.patch.multiple(g, **fakes), mock.patch.multiple(h, **hfakes), mock.patch.multiple(seams, **sfakes), \
                mock.patch.object(h.desk, "offload", lambda _h: False), \
                mock.patch.object(h.quarantine, "heal", lambda *a: self.fail("quarantine saw a landing row's own id")), \
                mock.patch.object(Path, "is_file", lambda p: True), \
                mock.patch.object(Path, "read_text", lambda p, **k: ""):
            code, fails = g.judge("abc", "def")
        return code, fails, landed

    def test_a_stub_red_of_a_stacked_dep_lands_the_row_held_deps_with_no_rejects_entry(self):
        code, fails, landed = self.judge("planned", {"A": ["tests/A.rs::t"]}, lambda node, log, row: "D")
        self.assertEqual((code, fails, landed), (g.GREEN, [], [{"A": ("D",)}]))

    def test_an_own_fail_over_a_planned_dep_lands_it_held_deps_uncharged(self):
        code, fails, landed = self.judge("planned", {"A": ["tests/A.rs::t"]})
        self.assertEqual((code, fails, landed), (g.GREEN, [], [{"A": ("D",)}]))

    def test_an_own_fail_with_every_dep_proven_blames_as_today(self):
        code, fails, landed = self.judge("proven", {"A": ["tests/A.rs::t"]})
        self.assertEqual((code, fails, landed), (g.RED, ["tests/A.rs::t"], []))

    def test_a_round_with_no_own_fail_writes_no_held_row(self):
        self.assertEqual(self.judge("planned", {}), (g.GREEN, [], []))

    def test_the_clause_is_pure(self):
        rows = spec({"A": ["D"], "B": ["D"]}, D="held", A="planned", B="planned")
        holds, charged = g.deps_clause({"A": ["a1"], "B": []}, rows, "")
        self.assertEqual((holds, charged), ({"A": ("D",)}, []))


if __name__ == "__main__":
    unittest.main()
