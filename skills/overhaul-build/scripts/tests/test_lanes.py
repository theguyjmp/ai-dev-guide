"""One lane owner (PB13): drivelock.take_lane hands every job, a plan check's included, its own CARGO_TARGET_DIR
(.overhaul/target/<kind>-<k>) and marks it; no other script names a lane dir."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import drive  # noqa: E402
import drivelock  # noqa: E402
import land  # noqa: E402
import memcap  # noqa: E402
import plan_land  # noqa: E402

ME = os.getpid()
OTHER = "4242 999"  # a live process that is not this one (the fake table below)


class LaneTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.target = self.repo / ".overhaul" / "target"
        table = {ME: "111", 4242: "999"}
        patch = mock.patch.object(drivelock, "proc_start", side_effect=table.get)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_lane_another_live_holder_marks_is_skipped_and_a_dead_holders_is_reused(self):
        drivelock.claim(drivelock.lane_dir(self.target, "plan", 0), OTHER, "plan b1")
        drivelock.claim(drivelock.lane_dir(self.target, "plan", 1), "77 1", "plan b0")  # dead: reusable
        lane = drivelock.take_lane(self.target, "plan", f"{ME} 111", "plan b2")
        self.assertEqual((lane.kind, lane.k, lane.dir), ("plan", 1, self.target / "plan-1"))
        self.assertEqual(drivelock.read_marker(lane.dir)["fid"], "plan b2")
        self.assertEqual(lane.env(), {"CARGO_TARGET_DIR": str(self.target / "plan-1")})
        self.assertFalse((self.target / drivelock.LANES_LOCK).exists())

    def test_kinds_are_separate_lanes_and_busy_and_prefer_are_kept(self):
        me = f"{ME} 111"
        self.assertEqual(drivelock.take_lane(self.target, "slot", me, "F1").dir, self.target / "slot-0")
        self.assertEqual(drivelock.take_lane(self.target, "land", me, "F1").dir, self.target / "land-0")
        self.assertEqual(drivelock.take_lane(self.target, "slot", me, "F2", busy={0}).k, 1)
        self.assertEqual(drivelock.take_lane(self.target, "slot", me, "F2", busy={0}, prefer=5).k, 5)
        with self.assertRaises(ValueError):
            drivelock.lane_dir(self.target, "scratch", 0)

    def test_a_held_lane_lock_is_waited_for_then_refused(self):
        lock = self.target / drivelock.LANES_LOCK
        lock.parent.mkdir(parents=True)
        lock.write_text('{"pid": 4242, "start": "999", "owner": "lane"}', encoding="utf-8")
        with self.assertRaises(drivelock.Held):
            drivelock.take_lane(self.target, "plan", f"{ME} 111", "plan b", wait=0.2)

    def test_a_plan_check_takes_its_own_plan_lane(self):
        drivelock.claim(drivelock.lane_dir(self.target, "plan", 0), OTHER, "plan other")
        seen = {}

        def check(*_a):
            seen["dir"] = os.environ["CARGO_TARGET_DIR"]
            return 0, "PLAN LAND OK"
        with mock.patch.dict(os.environ, {memcap.ENV: "1"}), mock.patch.object(plan_land, "check", check), \
                mock.patch.object(plan_land.codewatch, "not_now", return_value=""):
            self.assertEqual(plan_land.main(["--repo", str(self.repo), "--branch", "plan/x"]), 0)
        self.assertEqual(Path(seen["dir"]), self.target / "plan-1")
        self.assertEqual(drivelock.read_marker(self.target / "plan-1")["fid"], "plan plan/x")

    def test_a_land_by_hand_takes_a_land_lane_and_a_given_dir_wins(self):
        drivelock.claim(drivelock.lane_dir(self.target, "land", 0), OTHER, "F9")
        self.assertEqual(Path(land.target_dir(str(self.repo), "", "F1")), self.target / "land-1")
        self.assertEqual(drivelock.read_marker(self.target / "land-1")["drive"], drivelock.me())
        self.assertEqual(Path(land.target_dir(str(self.repo), "x/t", "F1")), (self.repo / "x" / "t").resolve())

    def test_drive_hands_its_lands_drivelock_lanes(self):
        drivelock.claim(drivelock.lane_dir(self.target, "land", 0), OTHER, "F9")
        drv = drive.Driver.__new__(drive.Driver)
        drv.repo, drv.ov, drv.drive_id = self.repo, self.repo / ".overhaul", f"{ME} 111"
        self.assertEqual(drv.land_lane("F1", set()), 1)
        self.assertEqual(drv.land_lane("F2", {1}), 2)
        self.assertEqual(drivelock.read_marker(self.target / "land-2")["fid"], "F2")


class RaceTest(unittest.TestCase):
    def test_processes_taking_lanes_at_once_never_share_one(self):
        """Real processes, so each marker names a live holder: N takers at once get N distinct lanes."""
        with tempfile.TemporaryDirectory() as tmp:
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import drivelock; "
                    "print(drivelock.take_lane(sys.argv[2], 'plan', drivelock.me(), 'p').k, flush=True); "
                    "sys.stdin.read()")
            procs = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), tmp], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True) for _ in range(6)]
            try:
                ks = [int(p.stdout.readline()) for p in procs]
            finally:
                for p in procs:
                    p.stdin.close()
                    p.wait(30)
                    p.stdout.close()
            self.assertEqual(sorted(ks), list(range(6)))


LANE_NAME = (re.compile(r"""["']target["']\s*/\s*f?["'](?:slot|land|plan)\b"""),  # "target" / f"slot-{k}"
             re.compile(r"""["']target["']\s*,\s*f?["'](?:slot|land|plan)-"""),  # join(.., "target", f"land-{x}")
             re.compile(r"""f["'][^"'\n]*/target/(?:slot|land|plan)\b"""))  # f"{work}/target/slot-{k}"
# A lane on another host: local markers cannot govern it; remote.py's host seam owns it (PB17a).
ALLOWED = {"remote.py": "self.work}/target/slot-"}


class OneOwnerTest(unittest.TestCase):
    def test_no_target_dir_is_assigned_outside_drivelock(self):
        found = []
        for path in sorted(SCRIPTS.glob("*.py")):
            if path.name == "drivelock.py":
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if any(r.search(line) for r in LANE_NAME) and ALLOWED.get(path.name, "\0") not in line:
                    found.append(f"{path.name}:{n}: {line.strip()}")
        self.assertEqual(found, [], "a lane dir named outside drivelock.lane_dir / take_lane")


if __name__ == "__main__":
    unittest.main()
