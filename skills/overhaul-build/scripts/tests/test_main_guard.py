"""The main guard: outside the harness, main moves only forward and only with plan data and configuration."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive  # noqa: E402


def run(cwd, *args, env=None):
    e = {k: v for k, v in os.environ.items() if k != "OVERHAUL_HARNESS"}
    e.update(env or {})
    return subprocess.run(["git", *args], cwd=cwd, env=e, capture_output=True, text=True)


def subject(cwd):
    return run(cwd, "log", "-1", "--format=%s", "main").stdout.strip()


class MainGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name) / "r"
        self.r.mkdir()
        for a in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                  ("config", "core.autocrlf", "false")):
            run(self.r, *a)
        (self.r / "spec").mkdir()
        (self.r / "crates").mkdir()
        (self.r / "spec" / "a.md").write_text("a\n")
        (self.r / "crates" / "x.rs").write_text("x\n")
        run(self.r, "add", ".")
        run(self.r, "commit", "-qm", "init")
        drive.install_guard(self.r)
        run(self.r, "checkout", "-q", "-b", "fn/X")
        (self.r / "crates" / "x.rs").write_text("x\nz\n")
        run(self.r, "commit", "-qam", "fn code")
        run(self.r, "checkout", "-q", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def test_installed_once_and_idempotent(self):
        hook = Path(run(self.r, "rev-parse", "--git-common-dir").stdout.strip())
        hook = (hook if hook.is_absolute() else self.r / hook) / "hooks" / "reference-transaction"
        self.assertTrue(hook.is_file())
        drive.install_guard(self.r)
        self.assertEqual(hook.read_bytes(), drive.guard_body("main"))  # the template with py=, land=, main= filled

    def test_plan_commit_on_main_allowed(self):
        (self.r / "spec" / "a.md").write_text("a\nb\n")
        self.assertEqual(run(self.r, "commit", "-qam", "plan edit").returncode, 0)
        self.assertEqual(subject(self.r), "plan edit")

    def test_plan_commit_may_add_stubs_but_never_change_code(self):
        (self.r / "crates" / "new.rs").write_text("pub fn f() { todo!() }\n")
        with open(self.r / "crates" / "x.rs", "a") as fh:
            fh.write("mod new;\n")
        run(self.r, "add", ".")
        self.assertEqual(run(self.r, "commit", "-qm", "plan: S99 stub").returncode, 0)
        self.assertEqual(subject(self.r), "plan: S99 stub")
        (self.r / "crates" / "x.rs").write_text("changed\n")
        self.assertNotEqual(run(self.r, "commit", "-qam", "plan: S99 rewrite").returncode, 0)
        self.assertEqual(subject(self.r), "plan: S99 stub")
        run(self.r, "checkout", "-q", "--", ".")
        (self.r / "crates" / "other.rs").write_text("pub fn g() {}\n")
        run(self.r, "add", ".")
        self.assertNotEqual(run(self.r, "commit", "-qm", "wire it").returncode, 0)

    def test_plan_may_reshape_a_pure_plan_stub_only(self):
        (self.r / "crates" / "stub.rs").write_text("pub struct P { a: u8 }\npub fn f() { todo!() }\n")
        run(self.r, "add", ".")
        self.assertEqual(run(self.r, "commit", "-qm", "plan: S98 stub").returncode, 0)
        (self.r / "crates" / "stub.rs").write_text("pub use crate::shared::P;\npub fn f() { todo!() }\n")
        self.assertEqual(run(self.r, "commit", "-qam", "plan: dedupe stub params").returncode, 0)
        self.assertEqual(subject(self.r), "plan: dedupe stub params")

    def test_code_reaches_main_only_through_the_harness(self):
        (self.r / "crates" / "x.rs").write_text("x\ny\n")
        self.assertNotEqual(run(self.r, "commit", "-qam", "code").returncode, 0)
        run(self.r, "checkout", "-q", "--", ".")
        self.assertNotEqual(run(self.r, "merge", "-q", "--ff-only", "fn/X").returncode, 0)
        self.assertNotEqual(run(self.r, "update-ref", "refs/heads/main", "fn/X").returncode, 0)
        self.assertEqual(subject(self.r), "init")
        ok = run(self.r, "update-ref", "refs/heads/main", "fn/X", env={"OVERHAUL_HARNESS": "land"})
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(subject(self.r), "fn code")

    def test_main_never_rewinds_or_disappears(self):
        run(self.r, "update-ref", "refs/heads/main", "fn/X", env={"OVERHAUL_HARNESS": "land"})
        self.assertNotEqual(run(self.r, "reset", "-q", "--hard", "HEAD~1").returncode, 0)
        run(self.r, "checkout", "-q", "fn/X")
        self.assertNotEqual(run(self.r, "branch", "-f", "main", "HEAD~1").returncode, 0)
        self.assertEqual(subject(self.r), "fn code")
        self.assertNotEqual(run(self.r, "branch", "-D", "main").returncode, 0)

    def test_builders_do_not_inherit_the_marker(self):
        os.environ["OVERHAUL_HARNESS"] = "drive"
        drv = drive.Driver.__new__(drive.Driver)
        drv.ov = self.r / ".overhaul"
        drv.slots, drv.jobs, drv.gating = {}, {}, {}
        env = drv.slot_env("F01")
        self.assertNotIn("OVERHAUL_HARNESS", env)


FNS = ("| id | phase | module | deps | entry | files | acceptance | status |\n"
       "|----|-------|--------|------|-------|-------|------------|--------|\n"
       "| F1 | 1 | a | - | a.py | a.py | `tests/acceptance/test_a.py::test_a` | {f1} |\n"
       "| F2 | 1 | a | - | a.py | a.py | `tests/acceptance/test_b.py::test_b` | {f2} |\n")


class HandProvenGuard(unittest.TestCase):
    """The fix-10 ruling (judge-files J1): every update of main, under the harness too, is judged by land.py
    --hand-proven; only land.py's tip, marked by OVERHAUL_LAND_WRITE, moves a row to its done state."""

    def setUp(self, main="main"):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.r, self.main = Path(self.tmp.name) / "r", main
        self.r.mkdir()
        for a in (("init", "-q", "-b", main), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                  ("config", "core.autocrlf", "false")):
            run(self.r, *a)
        self.fns("planned", "planned")
        run(self.r, "add", ".")
        run(self.r, "commit", "-qm", "plan: rows")
        drive.install_guard(self.r, main)

    def subject(self):
        return run(self.r, "log", "-1", "--format=%s", self.main).stdout.strip()

    def fns(self, f1, f2):
        (self.r / "spec").mkdir(exist_ok=True)
        (self.r / "spec" / "FUNCTIONS.md").write_text(FNS.format(f1=f1, f2=f2), newline="\n")

    def commit(self, msg, f1="proven", f2="planned", env=None):
        self.fns(f1, f2)
        return run(self.r, "commit", "-qam", msg, env=env)

    def land_update(self, msg, f1="proven", f2="planned", marker=True):
        """A commit made off main, then main moved to it by update-ref as land.py's advance does."""
        old = run(self.r, "rev-parse", self.main).stdout.strip()
        run(self.r, "checkout", "-q", "--detach")
        self.fns(f1, f2)
        run(self.r, "commit", "-qam", msg, env={"OVERHAUL_HARNESS": "land"})
        new = run(self.r, "rev-parse", "HEAD").stdout.strip()
        env = {"OVERHAUL_HARNESS": "land", **({"OVERHAUL_LAND_WRITE": new} if marker else {})}
        p = run(self.r, "update-ref", f"refs/heads/{self.main}", new, old, env=env)
        run(self.r, "checkout", "-q", "-f", self.main)
        return p

    def test_a_hand_plan_or_fix_commit_moving_a_cell_is_refused(self):
        for msg in ("plan: prove F1", "manager: F1 done", "fix F1"):
            with self.subTest(msg=msg):
                p = self.commit(msg)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("F1: to_proven by hand", p.stderr)
                self.assertEqual(self.subject(), "plan: rows")
                run(self.r, "checkout", "-q", "--", ".")

    def test_a_harness_commit_moving_a_cell_is_refused(self):
        p = self.commit("drive: F1", env={"OVERHAUL_HARNESS": "drive"})
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("F1: to_proven by drive", p.stderr)

    def test_only_lands_own_marked_tip_moves_exactly_the_rows_it_names(self):
        self.assertNotEqual(self.land_update("land F1: proven", marker=False).returncode, 0)  # env land, no marker
        self.assertNotEqual(self.land_update("land F1: proven", f2="proven").returncode, 0)  # F2 not named
        self.assertEqual(self.subject(), "plan: rows")
        p = self.land_update("land F1: proven")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.subject(), "land F1: proven")

    def test_a_non_land_commit_with_a_land_subject_is_refused(self):
        p = self.commit("land F1: proven")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("a land subject on a hand commit", p.stderr)

    def test_a_guard_whose_interpreter_is_gone_refuses(self):
        hook = Path(run(self.r, "rev-parse", "--git-path", "hooks/reference-transaction").stdout.strip())
        hook = hook if hook.is_absolute() else self.r / hook
        hook.write_bytes(drive.guard_body(self.main).replace(Path(sys.executable).as_posix().encode(), b"/no/python"))
        (self.r / "spec" / "notes.md").write_text("n\n")
        run(self.r, "add", ".")
        p = run(self.r, "commit", "-qm", "plan: notes")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("reinstall the guard (run drive.py)", p.stderr)

    def test_the_guard_reads_no_status(self):
        text = (drive.HERE / "guard" / "reference-transaction").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"(?<!hand-)\bproven\b|FUNCTIONS\.md", text), [])


class HandProvenGuardOnTrunk(HandProvenGuard):
    def setUp(self):
        super().setUp(main="trunk")

    def test_a_hand_commit_on_trunk_is_judged(self):
        p = self.commit("fix F1")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("F1: to_proven by hand", p.stderr)



if __name__ == "__main__":
    unittest.main()
