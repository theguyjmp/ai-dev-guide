"""check_skills.py on temp folders and a local repo: every call compares the installed version with the remote head."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_skills as cs  # noqa: E402

IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **IDENT})


class CheckSkills(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="check-skills-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.work, self.home = tmp / "work", tmp / "home"
        self.work.mkdir()
        git(self.work, "init", "-q", "-b", "main")
        (self.work / "agents").mkdir()
        (self.work / "agents" / "scout.md").write_text("scout 1", encoding="utf-8")
        self.publish("one")
        skills, agents = self.home / "skills", self.home / "agents"
        for name, value in (("REPO", str(self.work)), ("SKILLS", str(skills)), ("AGENTS", str(agents)),
                            ("STAMP", str(skills / "stamp.json"))):
            patcher = mock.patch.object(cs, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, text):
        (self.work / "skills" / "demo").mkdir(parents=True, exist_ok=True)
        (self.work / "skills" / "demo" / "SKILL.md").write_text(text, encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", text)

    def call(self, *flags):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["check_skills.py", *flags]), contextlib.redirect_stdout(out):
            cs.main()
        return out.getvalue().strip()

    def installed(self):
        return (self.home / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8")

    def test_first_call_installs_and_every_later_call_compares(self):
        self.assertIn("UPDATED unknown ->", self.call())
        self.assertEqual(self.installed(), "one")
        self.assertTrue((self.home / "agents" / "scout.md").is_file())
        with mock.patch.object(cs, "install", side_effect=AssertionError("no clone when unchanged")):
            self.assertIn("up to date at", self.call())
        self.publish("two")  # the same day: the new head is still seen
        self.assertRegex(self.call(), r"UPDATED \w{7} -> \w{7} \(demo\); re-read the SKILL.md")
        self.assertEqual(self.installed(), "two")

    def test_a_skills_install_gate_refuses_and_keeps_the_installed_skills(self):
        """A skill's scripts/install_gate.py, run from the new clone against the installed skills folder, refuses the
        install when it exits non-zero (PB9a-w: old lock code still runs); the next check tries again."""
        self.call()
        gate = self.work / "skills" / "demo" / "scripts" / "install_gate.py"
        gate.parent.mkdir()
        gate.write_text("import sys\nprint('install waits: process: pid 7: py -3 -u landing_worker.py 1 '\n"
                        "      + sys.argv[1])\n"
                        "sys.exit(3)\n", encoding="utf-8")
        self.publish("two")
        out = self.call()
        self.assertIn("update refused (demo: install waits: process: pid 7: py -3 -u landing_worker.py 1", out)
        self.assertIn(str(self.home / "skills"), out)  # the gate was told where the installed skills are
        self.assertEqual(self.installed(), "one")
        gate.write_text("", encoding="utf-8")
        self.publish("three")
        self.assertIn("UPDATED", self.call())
        self.assertEqual(self.installed(), "three")

    def test_help_and_a_bad_flag_never_run_a_check(self):
        with mock.patch.object(cs, "remote_head", side_effect=AssertionError("ran a check")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for argv in (["--help"], ["--nonsense"]):
                with self.assertRaises(SystemExit):
                    cs.main(argv)

    def test_offline_prints_one_line_and_keeps_the_installed_skills(self):
        self.call()
        with mock.patch.object(cs, "REPO", str(self.home / "no-such-repo")):
            line = self.call()
        self.assertTrue(line.startswith("skills: check failed") and "\n" not in line, line)
        self.assertEqual(self.installed(), "one")

    def test_a_failed_clone_keeps_the_installed_skills(self):
        self.call()
        self.publish("two")
        with mock.patch.object(cs, "install", side_effect=OSError("disk full")):
            self.assertIn("update failed (OSError)", self.call())
        self.assertEqual(self.installed(), "one")

    def test_force_restores_a_damaged_skill_at_the_same_version(self):
        self.call()
        (self.home / "skills" / "demo" / "SKILL.md").unlink()
        self.assertIn("reinstalled at", self.call("--force"))
        self.assertEqual(self.installed(), "one")

    def test_the_remote_check_never_waits_on_a_prompt_and_is_short(self):
        with mock.patch.object(cs.subprocess, "run") as run:
            run.return_value.stdout = "abc123\trefs/heads/main\n"
            cs.remote_head()
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertLessEqual(kwargs["timeout"], 30)


if __name__ == "__main__":
    unittest.main()
