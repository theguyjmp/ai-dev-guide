"""codewatch.py (R0): one content-id watcher of the code a loop loaded; the drive lock carries drive's code, land.py and
plan_land.py refuse NOT_NOW under a drive that loaded other code, and supervise.py restarts drive on new installed code.

Run from the scripts dir:  py -3 -m unittest tests.test_codewatch
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import codewatch  # noqa: E402
import drive  # noqa: E402
import drivelock  # noqa: E402
import plan_land  # noqa: E402
import supervise  # noqa: E402
from tests import test_drive, test_land, test_supervise  # noqa: E402  modules, so their tests are not collected twice

git = test_land.git


class Tmp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()


class StampTest(Tmp):
    def test_a_touched_file_with_the_same_bytes_is_no_change(self):
        a = self.dir / "a.py"
        a.write_bytes(b"x = 1\n")
        born = codewatch.stamp([a])
        time.sleep(0.05)
        a.write_bytes(b"x = 1\n")
        os.utime(a, (time.time() + 60, time.time() + 60))
        self.assertEqual(codewatch.changed(born, codewatch.stamp([a])), [])

    def test_the_stamp_is_the_content_id_and_crlf_reads_as_lf(self):
        a, b, gone = self.dir / "a.py", self.dir / "b.py", self.dir / "gone.py"
        a.write_bytes(b"x = 1\r\n")
        b.write_bytes(b"x = 1\n")
        born = codewatch.stamp([a, b, gone])
        self.assertEqual(set(born), {a, b})  # a missing module is left out
        self.assertEqual(born[a], born[b])
        self.assertEqual(born[a], codewatch.content_id(b))

    def test_new_bytes_that_parse_are_a_change_a_half_written_module_holds_it_back(self):
        a, b = self.dir / "a.py", self.dir / "b.py"
        a.write_text("x = 1\n", encoding="utf-8")
        b.write_text("y = 2\n", encoding="utf-8")
        born = codewatch.stamp([a, b])
        a.write_text("x = 2\n", encoding="utf-8")
        self.assertEqual(codewatch.changed(born, codewatch.stamp([a, b])), [a])
        b.write_text("def broken(:\n", encoding="utf-8")
        self.assertEqual(codewatch.changed(born, codewatch.stamp([a, b])), [])

    def test_code_id_is_order_free(self):
        self.assertEqual(codewatch.code_id(["b", "a"]), codewatch.code_id(["a", "b"]))
        self.assertNotEqual(codewatch.code_id(["a"]), codewatch.code_id(["b"]))


class ManifestTest(unittest.TestCase):
    def test_records_round_trip_through_the_text(self):
        files = [codewatch.CodeFile("gatekit/a.py", codewatch.RESIDENT), codewatch.CodeFile("qs/b.py", codewatch.PER_USE)]
        self.assertEqual(codewatch.read_manifest(codewatch.manifest(files)), files)
        self.assertEqual(codewatch.manifest(files), "resident gatekit/a.py\nper_use qs/b.py\n")

    def test_an_unknown_role_or_a_bare_path_is_refused(self):
        for text in ("kept gatekit/a.py\n", "gatekit/a.py\n", "resident a b.py\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                codewatch.read_manifest(text)


class LoadedTest(Tmp):
    def test_a_module_imported_at_call_time_joins_on_the_round_it_loads(self):
        (self.dir / "late_mod_r0.py").write_text("v = 1\n", encoding="utf-8")
        self.addCleanup(sys.modules.pop, "late_mod_r0", None)
        watch = codewatch.Watch([self.dir])
        self.assertEqual(watch.take(), {})  # named in no list, not loaded yet
        late = self.dir / "late_mod_r0.py"
        sys.modules["late_mod_r0"] = ModuleType("late_mod_r0")  # what an import leaves: a module with its file
        sys.modules["late_mod_r0"].__file__ = str(late)
        self.assertEqual(codewatch.loaded([self.dir]), [late])
        self.assertEqual(watch.changed(), [])  # joining is no change
        self.assertIn(late, watch.take())
        late.write_text("v = 2\n", encoding="utf-8")
        self.assertEqual(watch.changed(), [late])  # a later change to it restarts the loop

    def test_loaded_holds_only_modules_under_the_roots(self):
        mine = codewatch.loaded([SCRIPTS])
        self.assertIn(SCRIPTS / "codewatch.py", mine)
        self.assertIn(SCRIPTS / "drivelock.py", mine)
        self.assertNotIn(Path(json.__file__).resolve(), mine)


class Holder:
    """This test process as the drive lock's holder, its code recorded the way drive.py records it."""

    def __init__(self, case: unittest.TestCase, repo: Path):
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        case.addCleanup(env.stop)
        os.environ.pop(drivelock.ENV, None)
        self.repo = repo
        case.assertEqual(drivelock.acquire(repo, "drive.py"), "taken")
        case.addCleanup(drivelock.release, repo)

    def record(self, **edit) -> dict:
        code = codewatch.Watch([SCRIPTS]).take()
        for name, cid in edit.items():
            code[SCRIPTS / f"{name}.py"] = cid
        assert drivelock.record_code(self.repo, code)
        return code


class HolderCodeLandTest(unittest.TestCase):
    make_repo, land, state = test_land.LandTest.make_repo, test_land.LandTest.land, test_land.LandTest.state

    def test_a_holder_whose_code_differs_refuses_a_land_with_not_now(self):
        repo = self.make_repo()
        Holder(self, Path(repo)).record(land="0" * 64)
        before = git(repo, "rev-parse", "main")
        code, out, _ = self.land(repo)
        self.assertEqual(code, drivelock.NOT_NOW, out)
        self.assertTrue(out.startswith("NOT NOW: installed code changed"), out)
        self.assertIn("land.py", out)
        self.assertEqual(git(repo, "rev-parse", "main"), before)

    def test_equal_ids_land_as_today(self):
        repo = self.make_repo()
        Holder(self, Path(repo)).record()
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)
        self.assertEqual(test_land.cell(repo, "F2"), "proven")

    def test_no_holder_and_a_holder_without_code_land_as_today(self):
        repo = self.make_repo()
        os.environ.pop(drivelock.ENV, None)
        self.assertEqual(codewatch.not_now(Path(repo), [SCRIPTS]), "")
        Holder(self, Path(repo))
        self.assertEqual(codewatch.not_now(Path(repo), [SCRIPTS]), "")
        code, out, _ = self.land(repo)
        self.assertEqual(code, 0, out)

    def test_plan_land_under_a_holder_whose_code_differs_exits_not_now(self):
        repo = Path(self.make_repo())
        holder = Holder(self, repo)
        holder.record(plan_land="0" * 64)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(plan_land.main(["--repo", str(repo), "--branch", "fn/F2"]), drivelock.NOT_NOW)
        self.assertIn("NOT NOW: installed code changed since the drive started (plan_land.py)", out.getvalue())
        holder.record()
        with mock.patch.object(plan_land, "held_by_caller", side_effect=RuntimeError("past the gate")):
            with self.assertRaisesRegex(RuntimeError, "past the gate"):
                plan_land.main(["--repo", str(repo), "--branch", "fn/F2"])


class DriveCodeTest(test_drive.Toy):
    def test_drive_records_its_loaded_code_in_the_holders_record_each_cycle(self):
        repo = self.make_repo()
        Holder(self, repo)
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        drv.cycle("start")  # every cycle re-takes and records it
        code = drivelock.holder_code(drivelock.holder(repo))
        self.assertEqual(code[SCRIPTS / "land.py"], codewatch.content_id(SCRIPTS / "land.py"))
        self.assertIn(SCRIPTS / "drive.py", code)
        self.assertEqual(code, drv.code.take())

    def test_a_not_now_land_is_requeued_not_charged_and_lands_wait(self):
        repo = self.make_repo()
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        fid = drv.order[0].id
        drv.set(fid, status="landing")
        attempts = drv.st["functions"][fid]["attempts"]
        out = repo / ".overhaul" / "nn.out"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("NOT NOW: installed code changed since the drive started (land.py); it restarts\n")
        job = SimpleNamespace(fn=fid, started=time.monotonic(), out=out, timed_out=False, log_at=drive.tracelog.Cursor(),
                              proc=SimpleNamespace(returncode=drivelock.NOT_NOW))
        drv.after_land(job)
        rec = drv.st["functions"][fid]
        self.assertEqual((rec["status"], rec["attempts"]), ("landing", attempts))
        self.assertEqual(drv.land_queue, [fid])
        self.assertTrue(drv.code_stale.startswith("NOT NOW"))
        self.assertFalse(drv.pump_land())  # no land starts until drive restarts on the new code


class SuperviseRestartTest(test_supervise.Toy, Tmp):
    def setUp(self):
        Tmp.setUp(self)
        self.make()

    def test_new_installed_code_stops_drive_for_a_restart(self):
        mod = self.dir / "drive_mod.py"
        mod.write_text("v = 1\n", encoding="utf-8")
        Holder(self, self.repo)
        assert drivelock.record_code(self.repo, codewatch.stamp([mod]))
        sup = supervise.Supervisor(self.repo, drive_cmd=[sys.executable, "-c", "import time; time.sleep(120)"])
        self.assertEqual(sup.drive_code_moved(), [])
        mod.write_text("v = 2\n", encoding="utf-8")
        started = time.monotonic()
        with mock.patch.object(supervise, "LIVE_POLL_S", 0.2), mock.patch.object(sup, "live_step"):
            rc, why = sup.run_drive()
        self.assertIsNone(rc)
        self.assertIn("installed code changed (drive_mod.py)", why)
        self.assertLess(time.monotonic() - started, 60)
        self.assertEqual(sup.drive_code_moved(), [])  # the old drive's code is gone: the new one is not stopped

    def test_a_restart_spends_no_round_and_is_no_failure(self):
        sup = self.sup(max_rounds=0)
        runs = iter([(None, "installed code changed (land.py)"), (None, "installed code changed (land.py)"),
                     (0, "every function proven")])
        with mock.patch.object(sup, "run_drive", side_effect=lambda: next(runs)), \
                mock.patch.object(sup, "proof", return_value=0) as proof:
            self.assertEqual(sup.loop(), 0)
        proof.assert_called_once()
        log = (self.repo / ".overhaul" / "supervise.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("drive restart: installed code changed (land.py)"), 2)


class NotNowOwnerTest(unittest.TestCase):
    def test_fleet_train_desk_lease_uses_drivelocks_not_now(self):
        path = SCRIPTS.parents[1] / "fleet-train" / "scripts" / "desk_lease.py"
        out = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import desk_lease, "
                              "drivelock; print(desk_lease.NOT_NOW == drivelock.NOT_NOW == 3)", str(path.parent)],
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True", out.stderr)


class PinTest(Tmp):
    """codewatch.pin (M3d): a check's code copied as a skills folder keyed by its content id."""

    def skills(self):
        root = self.dir / "skills"
        for skill, files in (("a", {"push.sh": "echo a\n", "x.py": "import y\n", "tests/t.py": ""}), ("b", {"y.py": "v = 1\n"})):
            for name, text in files.items():
                (root / skill / "scripts" / name).parent.mkdir(parents=True, exist_ok=True)
                (root / skill / "scripts" / name).write_text(text, encoding="utf-8")
        return root

    def test_the_pin_is_a_skills_folder_the_bootstrap_resolves_in(self):
        root, home = self.skills(), self.dir / "home"
        pin = codewatch.pin(root, ["a", "b"], home)
        self.assertEqual(pin.parent, home / "state" / "pins")
        self.assertEqual(sorted(f.relative_to(pin).as_posix() for f in pin.rglob("*") if f.is_file()),
                         ["a/scripts/push.sh", "a/scripts/x.py", "b/scripts/y.py"])  # tests are never pinned

    def test_the_same_files_reuse_one_pin_and_a_sync_after_it_changes_nothing(self):
        root, home = self.skills(), self.dir / "home"
        pin = codewatch.pin(root, ["a", "b"], home)
        self.assertEqual(codewatch.pin(root, ["a", "b"], home), pin)
        (root / "b" / "scripts" / "y.py").write_text("v = 2\n", encoding="utf-8")  # a sync of the shared skill
        self.assertEqual((pin / "b" / "scripts" / "y.py").read_text(encoding="utf-8"), "v = 1\n")
        self.assertNotEqual(codewatch.pin(root, ["a", "b"], home), pin)
        self.assertEqual(len([d for d in (home / "state" / "pins").iterdir()]), 2)  # no temp folder left behind

    def test_a_kit_ships_the_texts_its_briefs_point_to(self):
        kit = codewatch.kit_layout(SCRIPTS.parents[1], ["overhaul-build"], self.dir / "home")
        for doc in ("search.md", "tags.md"):
            self.assertTrue(kit[f"overhaul-build/references/{doc}"].is_file())

    def test_a_missing_skill_is_a_partial_install(self):
        home = self.dir / "home"
        with self.assertRaisesRegex(FileNotFoundError, "partial install"):
            codewatch.pin(self.skills(), ["a", "gone"], home)
        self.assertEqual(list((home / "state" / "pins").iterdir()), [])  # no half copy left behind

    def test_a_home_inside_a_pinned_scripts_folder_is_never_copied(self):
        root = self.skills()
        home = root / "a" / "scripts"  # harness.py's HOME when HARNESS_HOME is unset
        pin = codewatch.pin(root, ["a", "b"], home)
        self.assertEqual(codewatch.pin(root, ["a", "b"], home), pin)
        self.assertFalse((pin / "a" / "scripts" / "state").exists())


if __name__ == "__main__":
    unittest.main()
