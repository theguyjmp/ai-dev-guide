"""PB18r (parallel-build-core section 2, "Settled on every write"): `land.py --recheck`, the one writer's own mode
(stack.mark with no ids, under the lock, through land's advance), settles a table written before the terms; drive
runs it at start whenever stack.settle finds a demotion, and never refuses for one. The Dictation-shaped table is the
pin's shape (F10 proven over planned `needs: stub` deps F02 and F03; F11 proven over its own `todo!` at
src/input/windows.rs:194; F12-F17 planned on F11; 14 other rows proven); the Dictation repo itself is not read here.
Run from the scripts dir:  py -3 -m unittest tests.test_recheck
"""
import functools
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import drive  # noqa: E402
import land  # noqa: E402
from tests import test_drive as td  # noqa: E402
from tests import test_land as tl  # noqa: E402

HEAD = "| id | phase | module | deps | entry | files | acceptance | status |\n|---|---|---|---|---|---|---|---|\n"
ACC = "`tests/acceptance/test_add.py::test_add`"
OTHERS = ["F01", *(f"F0{i}" for i in range(4, 10)), *(f"F{i}" for i in range(18, 25))]  # the 14 that stay proven
WINDOWS = "pub fn pump() {}\n" * 193 + '    todo!("F11: the Windows input pump")\n'


def _row(fid, deps, status, files="toy.py", acceptance=ACC):
    return f"| {fid} | 1 | toy | {deps} | toy.py | {files} | {acceptance} | {status} |\n"


def dictation(f11="proven", extra="", f10="proven", acc=ACC):
    """The pin's shape: 16 proven rows, F10 and F11 among them, before the terms."""
    row = functools.partial(_row, acceptance=acc)
    rows = [row("F01", "-", "proven"), row("F02", "-", "planned"), row("F03", "-", "planned")]
    rows += [row(f, "F01", "proven") for f in OTHERS[1:7]]
    rows += [row("F10", "F02, F03", f10), row("F11", "F01", f11, "src/input/windows.rs")]
    rows += [row(f"F{i}", "F11", "planned") for i in range(12, 18)]
    rows += [row(f, "F01", "proven") for f in OTHERS[7:]]
    return "# Functions\n\n" + HEAD + "".join(rows) + extra


def commit(repo, files, msg="plan: the table from before the terms"):
    tl.write(repo, files)
    tl.git(repo, "add", "-A")
    tl.git(repo, "commit", "-q", "-m", msg)


def statuses(text):
    return {fid: r["status"] for fid, r in land.parse_functions(text).items()}


class RecheckTest(unittest.TestCase):
    make_repo = tl.LandTest.make_repo

    def dictation_repo(self, extra=""):
        repo = self.make_repo()
        commit(repo, {"spec/FUNCTIONS.md": dictation(extra=extra), "src/input/windows.rs": WINDOWS})
        return repo

    def main_text(self, repo):
        return tl.git(repo, "show", "main:spec/FUNCTIONS.md") + "\n"

    def test_the_dictation_table_demotes_exactly_f10_held_deps_and_f11_planned(self):
        repo = self.dictation_repo()
        before = tl.git(repo, "rev-parse", "main")
        out = land.recheck(repo, "main")
        self.assertEqual({r.row: r.state for r in out.rows},
                         {"F10": land.RowState(land.HELD, anchors.HeldWhy.DEPS, ("F02", "F03")),
                          "F11": land.RowState(land.PLANNED)})
        self.assertEqual(next(r.hold.names for r in out.rows if r.row == "F11"), ("src/input/windows.rs:194",))
        cells = statuses(self.main_text(repo))
        self.assertEqual(sorted(f for f, s in cells.items() if s == land.PROVEN), sorted(OTHERS))
        self.assertEqual((cells["F10"], cells["F11"], out.cells), (land.HELD, land.PLANNED, 14))
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "recheck: planned F11; held F10")
        self.assertEqual(tl.git(repo, "rev-parse", "main^"), before)  # one commit, a fast-forward
        self.assertEqual(land.hand_proven(repo, before, out.sha, "land"), [])  # the guard admits it

    def test_a_second_run_changes_nothing(self):
        repo = self.dictation_repo()
        land.recheck(repo, "main")
        after = tl.git(repo, "rev-parse", "main")
        out = land.recheck(repo, "main")
        self.assertEqual((out.rows, out.sha, tl.git(repo, "rev-parse", "main")), ((), after, after))

    def test_a_settled_tree_is_byte_equal_after_recheck(self):
        repo = self.make_repo()  # test_land's plan: F1 proven, F2 planned on F1
        before, text = tl.git(repo, "rev-parse", "main"), tl.git(repo, "show", "main:spec/FUNCTIONS.md")
        _, marked = land.settled_at(repo, before)
        self.assertEqual((marked.text, bool(marked.demoted)), (tl.FUNCTIONS, False))
        self.assertEqual(land.recheck(repo, "main").rows, ())
        self.assertEqual((tl.git(repo, "rev-parse", "main"), tl.git(repo, "show", "main:spec/FUNCTIONS.md")),
                         (before, text))

    def test_a_proven_dependant_of_a_demoted_row_follows_it(self):
        repo = self.dictation_repo(extra=_row("F25", "F10", "proven") + _row("F26", "F25, F11", "proven"))
        out = land.recheck(repo, "main")
        states = {r.row: r.state for r in out.rows}
        self.assertEqual((states["F25"], states["F26"]),
                         (land.RowState(land.HELD, anchors.HeldWhy.DEPS, ("F10",)),
                          land.RowState(land.HELD, anchors.HeldWhy.DEPS, ("F25", "F11"))))
        self.assertEqual(tl.git(repo, "log", "-1", "--format=%s", "main"), "recheck: planned F11; held F10 F25 F26")

    def test_the_cli_records_the_demotions_in_state_json_and_exits_0(self):
        repo = self.dictation_repo()
        tl.write(repo, {".overhaul/state.json": json.dumps({"cycle": 3, "proven_history": [["t", 16]], "functions": {
            f: {"status": "proven", "attempts": 1} for f in [*OTHERS, "F10", "F11"]}})})
        r = subprocess.run([tl.PY, tl.LAND, "--repo", repo, "--recheck", "--wait", "0"], capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        recs = tl.LandTest.state(self, repo)["functions"]
        self.assertEqual((recs["F11"]["status"], recs["F10"]["status"], recs["F10"]["held_why"],
                          recs["F10"]["held_names"]), (land.PLANNED, land.HELD, "deps", ["F02", "F03"]))
        self.assertEqual(sum(v["status"] == land.PROVEN for v in recs.values()), 14)
        self.assertEqual([e["event"] for e in tl.LandTest.log(self, repo)], ["recheck"])
        r = subprocess.run([tl.PY, tl.LAND, "--repo", repo, "--recheck", "--wait", "0"], capture_output=True,
                           text=True, timeout=300)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "settled"))

    def test_the_subject_is_a_tip_that_proves_nothing(self):
        for subject in ("recheck: planned F11; held F10", "recheck: held F10", "recheck: planned F11"):
            self.assertEqual(land.land_subject(subject), land.LandSubject(land.LandKind.RECHECK, None, frozenset()))
        self.assertIsNone(land.land_subject("recheck: planned F11; proven F2"))
        self.assertTrue(land.LAND_MSG.match("recheck: held F10"))


class DriveRecheckTest(td.Toy):
    """drive's start: a state.json from before the terms (F10 and F11 proven) over the Dictation table."""

    def drive_repo(self, f11="proven", f10="proven"):
        repo = self.make_repo(functions=dictation(f11, f10=f10, acc="tests/acceptance/test_f1.py::test_add"))
        commit(repo, {"src/input/windows.rs": WINDOWS})
        (repo / ".overhaul").mkdir(exist_ok=True)
        recs = {f: {"status": "proven", "attempts": 1} for f in [*OTHERS, "F10", "F11"]}
        (repo / ".overhaul" / "state.json").write_text(json.dumps({"functions": recs}), encoding="utf-8")
        return repo

    def test_drive_rechecks_at_start_rebuilds_f11_and_f12_to_f17_wait(self):
        repo = self.drive_repo()
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.recheck_step()
        drv.load()
        recs = drv.st["functions"]
        self.assertEqual((recs["F11"]["status"], recs["F10"]["status"]), (land.PLANNED, land.HELD))
        startable = {f.id for f in drv.startable(set())}
        self.assertIn("F11", startable)  # rebuilt: drive is not done, so it cannot exit 0 over F12-F17
        self.assertFalse(startable & {f"F{i}" for i in range(12, 18)})
        self.assertEqual(sum(recs[f]["status"] == land.PROVEN for f in drv.fns), 14)

    def test_drive_takes_no_lock_and_moves_nothing_on_a_settled_table(self):
        repo = self.drive_repo(f11="planned", f10="held")
        before = tl.git(str(repo), "rev-parse", "main")
        drv = drive.Driver(repo, drive.load_config(repo))
        with mock.patch.object(drive, "acquire_lock") as lock:
            drv.recheck_step()
        lock.assert_not_called()
        self.assertEqual(tl.git(str(repo), "rev-parse", "main"), before)

    def test_drive_never_refuses_for_a_due_demotion_when_the_lock_is_held(self):
        repo = self.drive_repo()
        before = tl.git(str(repo), "rev-parse", "main")
        drv = drive.Driver(repo, drive.load_config(repo))
        with mock.patch.object(drive, "acquire_lock", return_value=False):
            drv.recheck_step()  # said, not raised: drive goes on
        drv.load()
        self.assertEqual(tl.git(str(repo), "rev-parse", "main"), before)
        self.assertTrue(os.path.isfile(repo / ".overhaul" / "state.json"))


if __name__ == "__main__":
    unittest.main()
