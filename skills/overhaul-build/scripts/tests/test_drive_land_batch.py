"""PB8: drive.pump_land takes up to [harness] land_batch reviewed rows per candidate (one land.py --batch job, PB7);
[harness] land_parallel counts candidates. land.py --batch is PB7's: faked here through drive's one SEAM(PB7).

Run from the scripts dir:  py -3 -m unittest tests.test_drive_land_batch
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive  # noqa: E402
import land as land_mod  # noqa: E402
from test_drive import Toy  # noqa: E402

HEAD = """# Functions

| id | phase | module | deps | entry | acceptance | files | status |
|----|-------|--------|------|-------|------------|-------|--------|
"""


def rows(module: str, ids: range, prefix: str = "F") -> str:
    """One planned row per id in `module`, each owning its own file (footprints overlap only by module)."""
    return "".join(f"| {prefix}{i} | 1 | {module} | - | `toy add 1 2` | tests/acceptance/test_f1.py::test_add | "
                   f"src/{module}/{prefix.lower()}{i}.py | planned |\n" for i in ids)


TWENTY = HEAD + rows("alpha", range(1, 21))
TWO_MODULES = HEAD + rows("alpha", range(1, 4), "A") + rows("beta", range(1, 3), "B")


class LandBatch(Toy):
    def driver(self, functions: str, batch: int, lands: int = 3) -> drive.Driver:
        repo = self.make_repo(functions=functions,
                              harness_extra=f"land_batch = {batch}\nland_parallel = {lands}")
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        return drv

    def queue(self, drv: drive.Driver, ids: list[str]) -> None:
        for fid in ids:
            drv.set(fid, status="landing")
        drv.land_queue[:] = ids

    def pump(self, drv: drive.Driver, returncode: int = 0) -> list[list[str]]:
        """pump_land until it starts nothing; the command line of every land it spawned."""
        cmds: list[list[str]] = []

        def spawn(cmd, _cwd, _out):
            cmds.append(cmd)
            return SimpleNamespace(poll=lambda: None, returncode=returncode)
        with mock.patch.object(drive, "spawn", side_effect=spawn):
            while drv.pump_land():
                pass
        return cmds

    def disk(self, drv: drive.Driver, **recs: dict) -> None:
        """What land.py --batch leaves in state.json: each member's own record (PB7: stack.mark writes it)."""
        drv.save()
        data = json.loads(drv.state_path.read_text(encoding="utf-8"))
        for fid, fields in recs.items():
            data["functions"][fid].update(fields)
        drv.state_path.write_text(json.dumps(data), encoding="utf-8")


class TestPumpTakesABatch(LandBatch):
    def test_twenty_reviewed_rows_land_in_one_gate(self):
        drv = self.driver(TWENTY, batch=20)
        ids = [f"F{i}" for i in range(1, 21)]
        self.queue(drv, ids)
        cmds = self.pump(drv)
        self.assertEqual(len(cmds), 1)  # one candidate, one gate job
        self.assertEqual(cmds[0], drive.batch_land_cmd(drv.scripts, drv.repo, drv.main, ids) + cmds[0][-2:])
        job = drv.land_job
        self.assertEqual((job.fn, job.rows()), ("F1", tuple(ids)))
        self.assertEqual(drv.land_queue, [])
        self.assertTrue(set(ids) <= drv.busy())
        self.disk(drv, **{fid: {"status": land_mod.PROVEN} for fid in ids})
        drv.after_batch(job)
        self.assertEqual({drv.st["functions"][fid]["status"] for fid in ids}, {land_mod.PROVEN})

    def test_a_batch_of_one_is_todays_land(self):
        drv = self.driver(TWENTY, batch=20)
        self.queue(drv, ["F7"])
        cmds = self.pump(drv)
        self.assertEqual([c[c.index("--fn"):c.index("--fn") + 2] for c in cmds], [["--fn", "F7"]])
        self.assertNotIn(drive.BATCH_FLAG, cmds[0])
        self.assertEqual(drv.land_job.rows(), ("F7",))

    def test_land_batch_takes_no_more_than_its_number(self):
        drv = self.driver(TWENTY, batch=8, lands=1)
        self.queue(drv, [f"F{i}" for i in range(1, 21)])
        self.pump(drv)
        self.assertEqual(drv.land_job.rows(), tuple(f"F{i}" for i in range(1, 9)))
        self.assertEqual(len(drv.land_queue), 12)

    def test_land_parallel_counts_candidates_and_members_clear_the_flying_footprints(self):
        drv = self.driver(TWO_MODULES, batch=2, lands=2)
        self.queue(drv, ["A1", "A2", "B1", "A3", "B2"])
        cmds = self.pump(drv)
        self.assertEqual(len(cmds), 2)  # two candidates of two rows, never a third job
        self.assertEqual([j.rows() for j in drv.land_jobs()], [("A1", "A2"), ("B1", "B2")])  # A3 overlaps alpha
        self.assertEqual(drv.land_queue, ["A3"])


class TestBatchOutcome(LandBatch):
    def started(self, drv: drive.Driver, ids: list[str], returncode: int = 0, out: str = "") -> drive.Job:
        self.queue(drv, ids)
        self.pump(drv, returncode)
        job = drv.land_job
        job.out.parent.mkdir(parents=True, exist_ok=True)
        job.out.write_text(out, encoding="utf-8")
        return job

    def test_an_own_fail_member_goes_back_alone(self):
        drv = self.driver(TWENTY, batch=3)
        job = self.started(drv, ["F1", "F2", "F3"], out="BATCH LANDED 2 of 3\n")
        tries = drv.st["functions"]["F2"]["attempts"]
        self.disk(drv, F1={"status": land_mod.PROVEN}, F3={"status": land_mod.HELD, "held_why": "DEPS"},
                  F2={"last_reason": "acceptance FAIL: tests/acceptance/test_f1.py::test_add"})
        with mock.patch.object(drive.router, "on_failure", return_value=False):
            drv.after_batch(job)
        recs = drv.st["functions"]
        self.assertEqual((recs["F1"]["status"], recs["F3"]["status"], recs["F3"]["held_why"]),
                         (land_mod.PROVEN, land_mod.HELD, "DEPS"))
        self.assertEqual((recs["F2"]["status"], recs["F2"]["attempts"]), ("planned", tries + 1))
        self.assertIn("acceptance FAIL", recs["F2"]["last_reason"])

    def test_a_not_now_batch_requeues_every_member_uncharged(self):
        drv = self.driver(TWENTY, batch=2)
        job = self.started(drv, ["F1", "F2"], returncode=drive.drivelock.NOT_NOW, out="NOT NOW: code moved\n")
        drv.after_batch(job)
        self.assertEqual(drv.land_queue, ["F1", "F2"])
        self.assertEqual({drv.st["functions"][f]["attempts"] for f in ("F1", "F2")}, {0})

    def test_abort_returns_every_member_to_planned(self):
        drv = self.driver(TWENTY, batch=2)
        self.started(drv, ["F1", "F2"])
        with mock.patch.object(drive, "kill_tree"):
            drv.abort(owner=True)
        recs = drv.st["functions"]
        self.assertEqual([(recs[f]["status"], recs[f].get("resume")) for f in ("F1", "F2")],
                         [("planned", "landing")] * 2)

if __name__ == "__main__":
    unittest.main()
