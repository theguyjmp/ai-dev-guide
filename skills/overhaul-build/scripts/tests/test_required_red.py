"""A red inside a stacked stub dep's stub item is the required red, at every place that meets it (parallel-build-hosts
2.2, ruling a; PB16 part 2): anchors builds the stub lookup (index_api.items_by_row, SEAM(PB3)) and reads a whole run
(stub_reds); drive's pre-review gate and acceptance pass such a red into the record's `required_red` and go on to
review uncharged; a BLOCKED-BY inside a stub item starts no depfix and no plan fix; land.run_ids reports it NONE
STUB_RED after MissingTarget and never reruns it. The row's stub deps are its record's `stub` bases (PB4s,
stack.stub_owners); with none, every red takes today's route. Run from the scripts dir:  py -3 -m unittest tests.test_required_red
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import drive  # noqa: E402
import index_api  # noqa: E402
import land  # noqa: E402
import router  # noqa: E402
import skill_lint  # noqa: E402
import stack  # noqa: E402
from anchors import IdOutcome, IdWhy  # noqa: E402
from tests.test_red_kind import RUN  # noqa: E402  (one libtest run: a dep-stub red, an own todo, an assert, a pass)

STUB_FILE = "crates/b/src/lib.rs"
OWNERS = {"F2": [STUB_FILE]}


class FakeIndex:
    """PB3's StubIndex shape: F2's stub item `b::solve` spans lines 3-8 of crates/b/src/lib.rs."""
    def of(self, row):
        return [SimpleNamespace(path=STUB_FILE, line=3, end=8)] if row == "F2" else []


def only(name):
    """RUN with just `name` failing: its result line, its block and the failures list."""
    keep = RUN.split("failures:\n\n", 1)[1].split("\nfailures:\n")[0]
    block = next(b for b in keep.split("\n---- ") if b.lstrip("- ").startswith(name))
    return (f"running 1 test\ntest {name} ... FAILED\n\nfailures:\n\n---- {block.lstrip('- ')}\nfailures:\n"
            f"    {name}\n\ntest result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out\n")


class LookupTest(unittest.TestCase):
    def test_the_lookup_gives_a_line_inside_a_stub_item_to_its_dep(self):
        stub_of = anchors.stub_lookup(FakeIndex(), ["F2"])
        self.assertEqual([stub_of(STUB_FILE, n) for n in (2, 3, 8, 9)], [None, "F2", "F2", None])
        self.assertIsNone(anchors.stub_lookup(FakeIndex(), ["F9"]))
        self.assertIsNone(anchors.stub_lookup(None, ["F2"]))

    def test_before_pb3_there_is_no_index_so_every_red_stays_a_fail(self):
        with mock.patch.object(index_api, "items_by_row", None, create=True):
            self.assertIsNone(anchors.stub_index(SCRIPTS, OWNERS))

    def test_the_index_reads_the_owners_files_in_the_given_tree(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "crates/b/src").mkdir(parents=True)
            (Path(d) / STUB_FILE).write_text("fn solve() {\n    todo!(\"F2\")\n}\n", encoding="utf-8")
            seen = []
            with mock.patch.object(index_api, "items_by_row", create=True,
                                   side_effect=lambda texts, owners: seen.append((texts, owners)) or FakeIndex()):
                self.assertIsInstance(anchors.stub_index(Path(d), {**OWNERS, "F3": ["gone.rs"]}), FakeIndex)
            self.assertEqual([p for p, _ in seen[0][0]], [STUB_FILE])
            self.assertIn("todo!", seen[0][0][0][1])

    def test_a_run_is_a_stub_red_only_when_every_failed_test_is_one(self):
        stub_of = anchors.stub_lookup(FakeIndex(), ["F2"])
        self.assertEqual(anchors.stub_reds(anchors.LIBTEST, only("acc_dep_stub"), 101, stub_of), {"acc_dep_stub": "F2"})
        self.assertEqual(anchors.stub_reds(anchors.LIBTEST, RUN, 101, stub_of), {})  # an own todo and an assert too
        self.assertEqual(anchors.stub_reds(anchors.LIBTEST, only("acc_own_todo"), 101, stub_of), {})
        self.assertEqual(anchors.stub_reds(anchors.LIBTEST, only("acc_dep_stub"), 101, None), {})
        self.assertEqual(anchors.stub_reds(None, only("acc_dep_stub"), 101, stub_of), {})
        crash = only("acc_dep_stub").rsplit("test result:", 1)[0]  # no summary line: crashed
        self.assertEqual(anchors.stub_reds(anchors.LIBTEST, crash, 101, stub_of), {})


class DriveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        drv = drive.Driver.__new__(drive.Driver)
        drv.repo, drv.ov, drv.main, drv.protected = repo, repo / ".overhaul", "main", ("tests/", "spec/")
        drv.ov.mkdir(parents=True)
        drv.jobs, drv.slots, drv.gating, drv.polish_lands, drv.order = {}, {}, {}, set(), []
        drv.st = {"functions": {"F1": {"status": "building", "attempts": 1, "depfixes": 0, "stacked_on": {
            "F2": {"kind": "stub", "sha": "abc"}, "F0": {"kind": "reviewed", "sha": "def"}}}}}
        drv.cfg = {"acceptance": "cargo test --test {stem} {test}", "commands": {"test": "cargo test"},
                   "harness": {"pre_review": ["test"], "pre_review_footprint": False}}
        drv.fns = {"F1": SimpleNamespace(id="F1", module="a", acceptance=["tests/acceptance/a.rs::acc_dep_stub"]),
                   "F2": SimpleNamespace(id="F2", files=[STUB_FILE]), "F0": SimpleNamespace(id="F0", files=["x.rs"])}
        drv.save = lambda: None
        self.drv, self.wt, self.outputs = drv, drv.ov / "wt" / "F1", []
        self.wt.mkdir(parents=True)
        drv.sh = lambda cmd, wt, fid="": self.outputs.pop(0)
        for p in (mock.patch.object(drive, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr="")),
                  mock.patch.object(anchors, "stub_index", lambda tree, owners: FakeIndex())):  # SEAM(PB3) faked
            p.start()
            self.addCleanup(p.stop)

    def red(self, name):
        return SimpleNamespace(returncode=101, stdout=only(name), stderr="")

    def test_a_row_red_only_at_a_stacked_stub_goes_to_review_with_required_red(self):
        self.outputs = [self.red("acc_dep_stub"), self.red("acc_dep_stub")]  # the gate's test, then acceptance
        self.assertEqual(self.drv.sync_problem("F1"), "")
        rec = self.drv.st["functions"]["F1"]
        self.assertEqual((rec["required_red"], rec["attempts"]), ({"acc_dep_stub": "F2"}, 1))

    def test_the_rows_own_todo_is_a_plain_red_and_a_stale_required_red_goes(self):
        self.drv.st["functions"]["F1"]["required_red"] = {"old": "F2"}
        self.outputs = [SimpleNamespace(returncode=0, stdout="ok", stderr=""), self.red("acc_own_todo")]
        self.assertIn("acceptance red", self.drv.sync_problem("F1"))
        self.assertNotIn("required_red", self.drv.st["functions"]["F1"])

    def test_the_record_names_only_its_stub_bases(self):
        self.assertEqual(stack.stub_owners(self.drv, "F1"), OWNERS)
        self.assertEqual(stack.stub_owners(self.drv, "F9"), {})

    def test_without_stub_deps_a_stub_red_takes_todays_route(self):
        self.drv.st["functions"]["F1"]["stacked_on"].pop("F2")
        self.outputs = [self.red("acc_dep_stub")]
        self.assertIn("test failed (exit 101)", self.drv.sync_problem("F1"))
        self.assertNotIn("required_red", self.drv.st["functions"]["F1"])

    def test_a_blocked_by_inside_a_stub_item_starts_no_depfix_and_no_plan_fix(self):
        with mock.patch.object(router, "on_blocked") as blocked, \
                mock.patch.object(drive.Driver, "start_polish_fix", create=True) as depfix:
            self.assertFalse(self.drv.blocked_by("F1", f"BLOCKED-BY: ./{STUB_FILE}:5 solve is todo!"))
        self.assertEqual((blocked.call_count, depfix.call_count), (0, 0))
        self.assertEqual(self.drv.st["functions"]["F1"]["required_red"], {f"{STUB_FILE}:5": "F2"})

    def test_a_blocked_by_outside_every_stub_item_keeps_todays_route(self):
        with mock.patch.object(router, "on_blocked", return_value=True) as blocked:
            self.assertTrue(self.drv.blocked_by("F1", f"BLOCKED-BY: {STUB_FILE}:12 the parser drops a field"))
        self.assertEqual(blocked.call_count, 1)
        self.assertNotIn("required_red", self.drv.st["functions"]["F1"])


class RunIdsTest(unittest.TestCase):
    def test_a_stub_red_id_is_none_after_missing_target_and_never_rerun(self):
        ids = ["tests/acc.rs::acc_dep_stub", "tests/acc.rs::acc_assert"]
        calls = []

        def runner(cmd):
            calls.append(cmd)
            return 101, "tail", RUN
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tests").mkdir()
            (Path(d) / "tests/acc.rs").write_text("#[test]\nfn acc_dep_stub() {}\n#[test]\nfn acc_assert() {}\n",
                                                  encoding="utf-8")
            res = land.run_ids("cargo test --test {stem} {test}", ids, Path(d), "", None, runner=runner,
                               stub_of=anchors.stub_lookup(FakeIndex(), ["F2"]))
            self.assertEqual((res[ids[0]].outcome, res[ids[0]].why), (IdOutcome.NONE, IdWhy.STUB_RED))
            self.assertEqual((res[ids[1]].outcome, len(calls)), (IdOutcome.FAIL, 1))
            with mock.patch.object(land, "missing_target", return_value="no test target acc"):
                self.assertRaises(land.MissingTarget, land.run_ids, "cargo test --test {stem} {test}", ids, Path(d),
                                  "", None, runner=runner, stub_of=anchors.stub_lookup(FakeIndex(), ["F2"]))


class RedOwnerLintTest(unittest.TestCase):
    def test_the_live_skills_hold_one_red_body_and_no_anchors_import_cycle(self):
        self.assertEqual(skill_lint.red_owner(SCRIPTS.parents[1]), [])

    def test_a_second_body_and_a_load_cycle_are_findings(self):
        with tempfile.TemporaryDirectory() as d:
            eng, other = Path(d) / skill_lint.SHARED / "scripts", Path(d) / "fleet-train/scripts"
            eng.mkdir(parents=True)
            other.mkdir(parents=True)
            (eng / "anchors.py").write_text("import index_api\n\n\ndef red_kind():\n    pass\n", encoding="utf-8")
            (eng / "index_api.py").write_text("try:\n    import anchors\nexcept ImportError:\n    pass\n",
                                              encoding="utf-8")
            (other / "gate.py").write_text("class StubRed:\n    pass\n", encoding="utf-8")
            kinds = sorted((f.path, f.kind) for f in skill_lint.red_owner(Path(d)))
        self.assertEqual(kinds, [("fleet-train/scripts/gate.py", "red-owner"),
                                 ("overhaul-build/scripts/index_api.py", "import-cycle")])


if __name__ == "__main__":
    unittest.main()
