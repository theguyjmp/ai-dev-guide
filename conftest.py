"""The guide suite's one collection rule (`py -3 -m pytest`, serial, or `-n 8`): each test file is one item, run as
its own process the way its Usage line says (`py -3 tests/test_x.py`) and the way this repo's overhaul.toml runs it
(`test_runner = "script"`, `py -3 {file}`); exit 0 is a pass. Every file's `__main__` (unittest.main, run_tests,
testcheck's done) runs all its tests.

Imported into one pytest process instead, the files shared sys.modules (one `harness` configured by env vars for the
first file's temp repo), os.environ and the cwd with every file collected before them: a pass depended on the order
and the load, not on the code. Each file runs under testrun.run, the one test runner with the hang watchdog: a hung
file is red with its tail shown, never a stuck suite. A file with no `__main__` block and no module-level `done()` runs
nothing as a script, so it is a collection error; an exit 0 with no output is no verdict, so it is red.
"""
import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "skills" / "all-at-once" / "scripts"))
import testrun  # noqa: E402  the one test runner and its hang watchdog

STALL_SECS = 600.0  # no output and no CPU in the script's process tree for this long: hung
WALL_SECS = 1800.0  # one script file's whole run
TICK_SECS = 0.2  # watchdog poll; a finished script is seen within it


def runs_as_script(text: str) -> bool:
    """Whether a test file runs its tests when started as a script: an `if __name__ == "__main__":` block or a
    module-level `done()` (testcheck's summary) call.

    tags: test file, script, __main__, done, testcheck, runs, collect, ast, module level
    """
    for node in ast.parse(text).body:
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
            return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "done":
            return True
    return False


class ScriptFile(pytest.File):
    """A test file: one item, the file run as its own process."""

    def collect(self):
        if not runs_as_script(self.path.read_text(encoding="utf-8", errors="replace")):
            raise self.CollectError(f"{self.path.name} runs nothing as a script: end it with an "
                                    "`if __name__ == \"__main__\":` block (unittest.main(), run_tests) or `done()`")
        yield ScriptItem.from_parent(self, name=self.path.name)


class ScriptItem(pytest.Item):
    """The script run from its scripts folder (the parent of tests/), as its Usage line runs it."""

    def runtest(self):
        res = testrun.run([sys.executable, str(self.path)], cwd=str(self.path.parent.parent),
                          stall=STALL_SECS, wall=WALL_SECS, tick=TICK_SECS)
        if res.code != 0 or not any(line.strip() for line in res.lines):
            raise ScriptFailed(res)

    def repr_failure(self, excinfo, style=None):
        if isinstance(excinfo.value, ScriptFailed):
            res = excinfo.value.res
            head = f"HUNG {res.hung}" if res.hung else f"exit {res.code}" if res.code else "exit 0, no output: no verdict"
            return "\n".join([f"{self.path.name}: {head}", *res.lines[-40:]])
        return super().repr_failure(excinfo, style)

    def reportinfo(self):
        return self.path, None, f"script {self.path.name}"


class ScriptFailed(Exception):
    """A test file that exited non-zero or hung; `res` is its testrun.Result."""

    def __init__(self, res):
        super().__init__(res.code)
        self.res = res


@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makemodule(module_path, parent):
    """Every test file collects as a ScriptFile instead of an imported Module."""
    return ScriptFile.from_parent(parent, path=module_path)
