"""AT2 (agent-tools.md section 3): `land.py test`, the one runner of test ids from the command line with no `--base`, the
SCRIPT reporter (`[commands] test_runner = "script"`), `[select] units = "stems"` in affected.py, run_ids's argv
batches (shell=False: a test id is one argv element) and `land.py gate <name>`, the one runner of a [commands] gate.
Temp git repos only: a bare origin with main and a clone of it.
Usage: py -3 -m pytest tests/test_test_tool.py"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import affected  # noqa: E402
import anchors  # noqa: E402
import land  # noqa: E402

TOML = """[commands]
test_runner = "script"
acceptance = "py -3 {file}"
lint = "py -3 -c \\"print('pin lint')\\""

[select]
units = "stems"
dirs = ["."]

[tools]
trunk = "main"

[test]
budget_secs = %d
"""
IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]


def git(cwd, *args) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")


def repo(files: dict[str, str], budget: int = 540) -> Path:
    """A clone of a bare origin whose main holds overhaul.toml and `files`."""
    root = Path(tempfile.mkdtemp(prefix="at2_"))
    git(root, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(root, "clone", "-q", "origin.git", "wt")
    wt = root / "wt"
    write(wt, {"overhaul.toml": TOML % budget, **files})
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "seed")
    git(wt, "push", "-q", "origin", "HEAD:main")
    return wt


def cli(wt: Path, *args: str) -> tuple[int, list[str]]:
    p = subprocess.run([sys.executable, str(SCRIPTS / "land.py"), *args], cwd=wt, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip().splitlines()


GREEN = "print('ALL PASS')\n"


class ScriptReporterTest(unittest.TestCase):
    """A script-style test file is one id: FAIL on a non-zero exit, PASS on exit 0 with a line, NONE with no output."""
    def setUp(self):
        land.load_commands({"commands": {"test_runner": "script", "acceptance": "py -3 {file}"}})

    def verdict(self, code: int, output: str) -> anchors.IdResult:
        cmd = land.acceptance_cmds("py -3 {file}", ["tests/test_x.py"])[0][1]
        rep = anchors.reporter_for(cmd)
        self.assertIsNotNone(rep)
        return anchors.id_results(rep, output, code, ["tests/test_x.py"])["tests/test_x.py"]

    def test_three_outcomes(self):
        self.assertIs(self.verdict(1, "1 failed\n").outcome, anchors.IdOutcome.FAIL)
        self.assertIs(self.verdict(0, "ALL PASS\n").outcome, anchors.IdOutcome.PASS)
        none = self.verdict(0, "")
        self.assertEqual((none.outcome, none.why), (anchors.IdOutcome.NONE, anchors.IdWhy.NO_REPORT))

    def test_registering_twice_is_one_entry(self):
        land.load_commands({"commands": {"test_runner": "script"}})
        self.assertEqual(sum(r.name == "script" for r in anchors.REPORTERS), 1)

    def test_an_unknown_runner_is_refused(self):
        with self.assertRaisesRegex(land.LandFail, "test_runner"):
            land.load_commands({"commands": {"test_runner": "make"}})


class ArgvTest(unittest.TestCase):
    """run_ids runs each batch as an argv list with shell=False: a test id is one element, never shell text."""
    def test_a_shell_name_runs_as_one_file(self):
        name = "tests/test_a&echo INJECTED&.py"
        wt = repo({name: "print('ran alone')\n"})
        land.load_commands({"commands": {"test_runner": "script"}})
        out = wt / "out.txt"
        res = land.run_ids("py -3 {file}", [name], str(wt), str(out), 60)
        self.assertIs(res[name].outcome, anchors.IdOutcome.PASS, out.read_text())
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertIn("ran alone", lines)
        self.assertNotIn("INJECTED", [x.strip() for x in lines])

    def test_the_command_line_is_the_argv_joined(self):
        cmd = land.batch_cmds("py -3 -m pytest -q {file} -k {test}", ["tests/a.py::t_x", "tests/a.py::t_y"])[0][1]
        self.assertEqual(cmd.argv, ("py", "-3", "-m", "pytest", "-q", "tests/a.py", "-k", "t_x or t_y"))
        self.assertEqual(cmd, 'py -3 -m pytest -q tests/a.py -k "t_x or t_y"')

    def test_a_heavy_id_runs_alone(self):
        seen = []

        def heavy(template, node, wt, out_path, timeout, rep):
            seen.append(node)
            return "h", 0, "ALL PASS"
        tmpl = {"default": "py -3 {file}", "by": [], "heavy": {"globs": ["tests/test_h*.py"], "runner": "r {file}"}}
        wt = repo({"tests/test_h.py": GREEN, "tests/test_l.py": GREEN})
        land.load_commands({"commands": {"test_runner": "script"}})
        with mock.patch.object(land, "heavy_run", heavy), mock.patch.object(land, "read_out", lambda p: "ALL PASS\n"):
            res = land.run_ids(tmpl, ["tests/test_h.py", "tests/test_l.py"], str(wt), str(wt / "o.txt"), 60)
        self.assertEqual(seen, ["tests/test_h.py"])
        self.assertEqual({k: v.outcome for k, v in res.items()}, dict.fromkeys(res, anchors.IdOutcome.PASS))


class StemsTest(unittest.TestCase):
    """[select] units = "stems": the changed test files plus tests/test_<stem>.py of each changed script."""
    def test_a_changed_script_selects_its_test_and_the_changed_tests(self):
        wt = repo({"integ.py": "x = 1\n", "other.py": "y = 1\n", "tests/test_integ.py": GREEN,
                   "tests/test_other.py": GREEN, "tests/test_new.py": GREEN, "notes/a.md": "a\n"})
        base = git(wt, "rev-parse", "HEAD")
        write(wt, {"integ.py": "x = 2\n", "tests/test_new.py": "print('OK')\n", "notes/a.md": "b\n"})
        conf = anchors.parse_toml((wt / "overhaul.toml").read_text(encoding="utf-8"), "overhaul.toml")
        got = affected.affected(str(wt), base, None, (), affected.Settings.from_conf(conf))
        self.assertEqual(dict(got.nodes), {"tests/test_new.py": affected.Pick.CHANGED_TEST,
                                           "tests/test_integ.py": affected.Pick.STEM})


class NoUnitsTest(unittest.TestCase):
    """Ruling N81: a change that selects no test unit is NO_UNITS. It passes only when no code file changed (docs,
    notes, specs: [select] docs); a code change no test covers is refused, naming its files."""
    def test_docs_only_passes(self):
        wt = repo({"notes/a.md": "a\n", "tests/test_x.py": GREEN})
        base = git(wt, "rev-parse", "HEAD")
        write(wt, {"notes/a.md": "b\n", "spec/s.txt": "s\n"})
        got = affected.affected(str(wt), base, None, (), affected.Settings.from_conf(anchors.parse_toml(TOML % 540, "t")))
        self.assertEqual((dict(got.nodes), got.code, got.cover), ({}, (), affected.Cover.NO_UNITS))
        self.assertEqual(cli(wt, "test"), (0, ["TEST GREEN 0 secs (no_units: no code file changed)"]))

    def test_uncovered_code_is_refused_naming_its_files(self):
        wt = repo({"helper.py": "x = 1\n", "push.sh": "#\n", "tests/test_x.py": GREEN})
        base = git(wt, "rev-parse", "HEAD")
        write(wt, {"helper.py": "x = 2\n", "push.sh": "# b\n", "notes/a.md": "a\n"})
        got = affected.affected(str(wt), base, None, (), affected.Settings.from_conf(anchors.parse_toml(TOML % 540, "t")))
        self.assertEqual((dict(got.nodes), got.code, got.cover), ({}, ("helper.py", "push.sh"), affected.Cover.UNCOVERED))
        self.assertEqual(cli(wt, "test"), (4, ["TEST NO-VERDICT no_units: no test covers this change: helper.py push.sh"]))

    def test_the_selector_cli_takes_base_and_head(self):
        wt = repo({"integ.py": "x = 1\n", "tests/test_integ.py": GREEN})
        revs = [git(wt, "rev-parse", "HEAD")]
        for files in ({"integ.py": "x = 2\n"}, {"notes/a.md": "a\n"}, {"push.sh": "#\n"}):
            write(wt, files)
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "c")
            revs.append(git(wt, "rev-parse", "HEAD"))

        def sel(base, head):
            p = subprocess.run([sys.executable, str(SCRIPTS / "affected.py"), "--repo", str(wt), "--base", base,
                                "--head", head], capture_output=True, text=True)
            return p.returncode, p.stdout.strip().splitlines()
        self.assertEqual(sel(revs[0], revs[1]), (0, ["tests/test_integ.py", "UNITS 1"]))
        self.assertEqual(sel(revs[1], revs[2]), (0, ["NO_UNITS pass: no code file changed"]))
        self.assertEqual(sel(revs[2], revs[3]), (1, ["UNCOVERED refused: no test covers this change: push.sh"]))
        self.assertEqual(sel(revs[0], "nosuchrev")[0], 2)


class BasePolicyTest(unittest.TestCase):
    """Ruling N82: the selection policy is the BASE commit's overhaul.toml, never the branch's own (a branch could widen
    its docs globs to skip its tests); a base with none selects by the built-in defaults (docs = *.md, *.txt)."""
    WIDE = (TOML % 540).replace('dirs = ["."]', 'dirs = ["."]\ndocs = ["*"]')

    def test_a_branch_widening_its_docs_globs_is_still_refused(self):
        wt = repo({"push.sh": "#\n", "tests/test_x.py": GREEN})
        base = git(wt, "rev-parse", "HEAD")
        write(wt, {"overhaul.toml": self.WIDE, "push.sh": "# b\n"})
        self.assertEqual(affected.settings_at(str(wt), base).docs, affected.DOCS)
        self.assertEqual(cli(wt, "test"), (4, ["TEST NO-VERDICT no_units: no test covers this change: overhaul.toml push.sh"]))
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", "widen")
        p = subprocess.run([sys.executable, str(SCRIPTS / "affected.py"), "--repo", str(wt), "--base", base, "--head",
                            "HEAD"], capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout.strip().splitlines()),
                         (1, ["UNCOVERED refused: no test covers this change: overhaul.toml push.sh"]))

    def test_a_base_without_overhaul_toml_selects_by_the_defaults(self):
        wt = repo({"notes/a.md": "a\n"})
        git(wt, "rm", "-q", "overhaul.toml")
        git(wt, "commit", "-qm", "no policy")
        got = affected.settings_at(str(wt), git(wt, "rev-parse", "HEAD"))
        self.assertEqual((got, got.docs), (affected.Settings(), ("*.md", "*.txt")))


class TestCliTest(unittest.TestCase):
    def test_selected_run_is_green_with_no_base(self):
        wt = repo({"integ.py": "x = 1\n", "tests/test_integ.py": GREEN, "tests/test_other.py": "import sys\nsys.exit(1)\n"})
        write(wt, {"integ.py": "x = 2\n"})
        code, out = cli(wt, "test")
        self.assertEqual((code, out[-1].split(" secs")[0].rsplit(" ", 1)[0]), (0, "TEST GREEN"), out)

    def test_files_run_only_those(self):
        wt = repo({"tests/test_x.py": "open('x.ran', 'w').close()\nprint('OK')\n",
                   "tests/test_y.py": "open('y.ran', 'w').close()\nprint('OK')\n"})
        code, out = cli(wt, "test", "--json", "--", "tests/test_x.py")
        self.assertEqual(code, 0, out)
        self.assertTrue((wt / "x.ran").exists())
        self.assertFalse((wt / "y.ran").exists())
        self.assertEqual(json.loads(out[-2])["units"], ["tests/test_x.py"])

    def test_red_names_the_failed_file(self):
        wt = repo({"tests/test_r.py": "print('1 failed')\nimport sys\nsys.exit(1)\n"})
        self.assertEqual(cli(wt, "test", "--", "tests/test_r.py"), (1, ["TEST RED 1 failed: tests/test_r.py"]))

    def test_no_output_is_no_verdict(self):
        wt = repo({"tests/test_q.py": ""})
        code, out = cli(wt, "test", "--", "tests/test_q.py")
        self.assertEqual(code, 4, out)
        self.assertTrue(out[-1].startswith("TEST NO-VERDICT "), out)

    def test_plan_prints_the_exact_command(self):
        wt = repo({"tests/test_x.py": GREEN})
        code, out = cli(wt, "test", "--plan", "--", "tests/test_x.py")
        self.assertEqual((code, out), (0, ["tests/test_x.py: py -3 tests/test_x.py", "TEST PLAN 1 units"]))

    def test_past_budget_is_partial_and_resume_finishes(self):
        wt = repo({"tests/test_a.py": GREEN, "tests/test_b.py": GREEN}, budget=0)
        code, out = cli(wt, "test", "--", "tests/test_a.py", "tests/test_b.py")
        self.assertEqual(code, 5, out)
        word, done, of, total, run = out[-1].split()
        self.assertEqual((word, done, of, total), ("PARTIAL", "1", "of", "2"))
        code, out = cli(wt, "test", "--resume", run)
        self.assertEqual((code, out[-1].split()[:2]), (0, ["TEST", "GREEN"]), out)
        self.assertEqual(cli(wt, "test", "--resume", "0123456789ab")[0], 4)

    def test_no_trunk_refuses(self):
        wt = repo({"tests/test_x.py": GREEN})
        write(wt, {"overhaul.toml": (TOML % 540).replace('trunk = "main"', "")})
        self.assertEqual(cli(wt, "test"), (4, ["TEST NO-VERDICT NO TRUNK set [tools] trunk in overhaul.toml"]))

    def test_the_verb_argv_has_no_base(self):
        self.assertEqual(land.test_argv()[1:], [str(SCRIPTS / "land.py"), "test", "--json"])
        self.assertEqual(land.test_argv(resume="0123456789ab", files=["tests/test_x.py"])[3:],
                         ["--json", "--resume", "0123456789ab", "--", "tests/test_x.py"])


class BudgetCutTest(unittest.TestCase):
    """A unit the call's clock kills is never RED: undone (PARTIAL) when another unit finished in the call, else
    NO-VERDICT over_budget."""
    def test_a_cut_unit_is_partial_or_over_budget(self):
        wt = repo({"tests/test_fast.py": GREEN, "tests/test_slow.py": "import time\ntime.sleep(20)\nprint('OK')\n"})
        land.load_commands({"commands": {"test_runner": "script"}})
        with mock.patch.object(land, "TEST_MIN_SECS", 2):
            run = land.run_tests(str(wt), "py -3 {file}", land.TestRun("0" * 12, ("tests/test_fast.py",
                                 "tests/test_slow.py"), {}, 0.0), 0.0)
            self.assertEqual(land.test_verdict(run)[1], "PARTIAL 1 of 2 000000000000")
            run = land.run_tests(str(wt), "py -3 {file}", run, 0.0)
        self.assertEqual(land.test_verdict(run), (land.TestVerdict.NO_VERDICT,
                         "TEST NO-VERDICT no_report (over_budget): tests/test_slow.py"))


class GateCliTest(unittest.TestCase):
    def test_gate_runs_the_pins_string_and_test_is_refused(self):
        wt = repo({})
        pin = git(wt, "rev-parse", "HEAD")
        write(wt, {"overhaul.toml": (TOML % 540).replace("pin lint", "checkout lint")})
        self.assertEqual(land.gate(str(wt), "lint", pin=pin, out_path=str(wt / "g.out")).code, 0)
        self.assertIn("pin lint", (wt / "g.out").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(land.LandFail, "not a gate"):
            land.gate(str(wt), "test", pin=pin)
        with self.assertRaisesRegex(ValueError, "not a gate"):
            land.gate_argv("test")
        code, out = cli(wt, "gate", "lint")
        self.assertEqual((code, out[-1].split(" PASS")[0]), (0, "GATE lint"), out)
        self.assertEqual(cli(wt, "gate", "test")[0], 4)


if __name__ == "__main__":
    unittest.main()
