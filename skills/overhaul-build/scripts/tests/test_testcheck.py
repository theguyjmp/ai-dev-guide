"""testcheck.py, the one check helper of the script-style tests: a script exits 1, pytest fails, no copy returns."""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
SKILLS = SCRIPTS.parent.parent
HEAD = f"import sys\nsys.path.append({str(SCRIPTS)!r})\nfrom testcheck import check, done, run_tests\n"


def py(src: str, *pre: str, env: dict | None = None) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "test_probe.py"
        f.write_text(HEAD + src, encoding="utf-8")
        return subprocess.run([sys.executable, *pre, str(f)], cwd=d, capture_output=True, text=True, timeout=120,
                              env={**os.environ, **(env or {})}, encoding="ascii", errors="replace")


class Script(unittest.TestCase):
    def test_a_failed_check_is_recorded_the_script_goes_on_and_exits_1(self):
        r = py('check("one", False, "why")\ncheck("two", True)\ndone()\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL one: why", r.stdout)
        self.assertIn("PASS two", r.stdout)

    def test_a_detail_the_console_cannot_encode_is_still_a_failure_never_a_crash(self):
        r = py('check("one", False, "\u00b7 \u2192")\ndone()\n', env={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL one:", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_all_passing_exits_0(self):
        r = py('check("one", True)\ndone()\n')
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1]), (0, "ALL PASS"), r.stderr)

    def test_run_counts_a_crash_as_that_tests_failure_and_runs_the_rest(self):
        r = py('def test_a():\n    raise KeyError("k")\n\n\ndef test_b():\n    check("b ran", True)\n\n\n'
               'run_tests(globals())\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL test_a: KeyError('k')", r.stdout)
        self.assertIn("PASS b ran", r.stdout)


@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is not installed")
class Pytest(unittest.TestCase):
    def pytest(self, src: str) -> int:
        return py(src, "-m", "pytest", "-q", "-p", "no:cacheprovider").returncode

    def test_a_failed_check_at_import_fails_collection(self):
        self.assertEqual(self.pytest('check("one", False)\ndone()\n'), 2)

    def test_a_clean_import_time_script_collects_nothing_and_never_exits(self):
        self.assertEqual(self.pytest('check("one", True)\ndone()\n'), 5)

    def test_a_failed_check_in_a_test_function_fails_that_test(self):
        self.assertEqual(self.pytest('def test_a():\n    check("one", False)\n'), 1)


class OneCopy(unittest.TestCase):
    def test_no_test_file_defines_its_own_check_or_failure_list(self):
        own = re.compile(r"^(?:def check\(|FAILS\b.*=|failures = 0)", re.M)
        copies = [str(f.relative_to(SKILLS)) for f in sorted(SKILLS.glob("*/scripts/tests/*.py"))
                  if own.search(f.read_text(encoding="utf-8"))]
        self.assertEqual(copies, [], "use testcheck.check, done and run")


if __name__ == "__main__":
    unittest.main()
