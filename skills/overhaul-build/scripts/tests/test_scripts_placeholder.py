"""`{scripts}` in an overhaul.toml command: every runner expands it, through land.fill, to its own scripts folder.

Run from the scripts dir: py -3 -m unittest tests.test_scripts_placeholder
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import drive  # noqa: E402
import land  # noqa: E402
import lint_hook  # noqa: E402
import plan_validate  # noqa: E402

HERE = Path(SCRIPTS).as_posix()
TOML = '[commands]\nlint = "py -3 {scripts}/fmt_check.py"\nextra_x = "{scripts}/x"\n[commands.extra]\ng = "{scripts}/g"\n'


class ScriptsPlaceholder(unittest.TestCase):
    def test_fill_expands_to_this_scripts_folder(self):
        self.assertEqual(land.fill("py -3 {scripts}/a.py {test}", test="t"), f"py -3 {HERE}/a.py t")
        self.assertEqual(land.fill("<skill>/scripts/a.py"), f"{Path(SCRIPTS).parent.as_posix()}/scripts/a.py")

    def test_a_folder_with_a_space_is_quoted(self):
        old = land.SCRIPTS_DIR
        land.SCRIPTS_DIR = "C:\\Program Files\\skill\\scripts"
        try:
            self.assertEqual(land.fill("py {scripts}/a.py"), 'py "C:/Program Files/skill/scripts"/a.py')
        finally:
            land.SCRIPTS_DIR = old

    def test_drive_config_expands_commands_and_extra(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "overhaul.toml").write_text(TOML, encoding="utf-8")
            cfg = drive.load_config(Path(d))
        self.assertEqual(cfg["commands"]["lint"], f"py -3 {HERE}/fmt_check.py")
        self.assertEqual(cfg["extra"], [("extra.g", f"{HERE}/g")])

    def test_plan_validate_runs_the_expanded_command(self):
        with tempfile.TemporaryDirectory() as d:
            code, tail = plan_validate.run_cmd('py -3 -c "import os; print(os.path.isfile(r\'{scripts}/land.py\'))"', d, 60)
        self.assertEqual((code, tail), (0, "True"))

    def test_lint_hook_expands_lint_file(self):
        cmd = lint_hook.file_cmd({"lint_file": "py {scripts}/x.py {file}"}, "a.py", Path("."))
        self.assertEqual(cmd, f'py {HERE}/x.py "a.py"')


if __name__ == "__main__":
    unittest.main()
