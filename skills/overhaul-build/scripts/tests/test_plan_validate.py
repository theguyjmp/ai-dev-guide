"""Tests for plan_validate.py (overhaul v2). Run from the scripts dir:  py -3 -m unittest

Each test builds a toy repo in a temp dir: a tiny CLI (src/tiny.py), acceptance tests run by pytest, FUNCTIONS.md,
ARCHITECTURE.md and overhaul.toml. cycles and entry_lint are fake commands. Only the --run tests need pytest.
"""
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import fntable  # noqa: E402
import plan_validate as pv  # noqa: E402

try:
    import pytest  # noqa: F401
    HAVE_PYTEST = True
except ImportError:
    HAVE_PYTEST = False

PY = "py -3" if shutil.which("py") else ("python3" if shutil.which("python3") else "python")
OK = f'{PY} -c "import sys; sys.exit(0)"'
BAD = f'{PY} -c "import sys; sys.exit(1)"'
FAST = "exit 0"  # the same fake without a Python start-up, for the many tests that do not look at cycles or entry_lint
ACCEPT = f"{PY} -m pytest -q -p no:cacheprovider tests/acceptance -k {{test}}"

PROFILE = ('from hypothesis import Phase, settings\n\nsettings.register_profile("entry", max_examples=10, deadline=None, '
           'phases=(Phase.explicit, Phase.reuse, Phase.generate))\n'
           'settings.load_profile("entry")\n')
PROP = """from hypothesis import given, strategies as st


@given(st.integers())
def test_prop(n):
    assert False
"""

CLI = """import sys


def main(argv):
    if len(argv) == 3 and argv[0] == "add":
        print(int(argv[1]) + int(argv[2]))
        return 0
    print("usage: tiny add A B", file=sys.stderr)
    return 2


def sub(a: int, b: int) -> int:
    "The difference (stub)."
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
"""
REPORT_STUB = 'def report() -> str:\n    """Both totals (stub)."""\n    raise NotImplementedError\n'
MODULE_FILES = {"calc": "src/tiny.py", "report": "src/report.py"}
HEAD = """import subprocess
import sys
from pathlib import Path

CLI = Path(__file__).resolve().parents[2] / "src" / "tiny.py"


def tiny(*args):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True).stdout.strip()


"""
CALC = HEAD + """def test_add():
    assert tiny("add", "2", "3") == "5"


def test_sub():
    assert tiny("sub", "5", "3") == "2"
"""
REPORT = HEAD + """def test_report_a():
    assert tiny("report") == "ok"


def test_report_b():
    assert tiny("report", "--all") == "ok"
"""
ARCH = """# Architecture

## Module calc
Paths: src/tiny.py
Depends on: -
- `add(a: int, b: int) -> int` [F001]
  Packet: edit src/tiny.py after `main`; calls -; test pytest tests/acceptance/test_calc.py -k test_add
- `sub(a: int, b: int) -> int` [F002]
  Packet: edit src/tiny.py after `add`; calls -; test pytest tests/acceptance/test_calc.py -k test_sub

## Module report
Paths: src/report.py
Depends on: calc
- `report() -> str` [F003]
  Packet: edit src/report.py after `report`; calls calc.add, calc.sub; test pytest tests/acceptance/test_report.py

## Policies
Concurrency: calc - single-threaded CLI; one process per command
Persistence: calc - none; nothing is stored
Errors: calc - usage errors print one line to stderr and exit 2
Untrusted input: calc - argv only; a non-number prints usage and exits 2
Retries: calc - none; no retry loops
Concurrent writers: -
Multi-store writes: -
Boundaries: -
Domain rules: sum is a + b -> calc.add; difference is a - b -> calc.sub
"""
POLICIES = ARCH[ARCH.index("## Policies"):]
CALC_T = "tests/acceptance/test_calc.py"
REPORT_T = "tests/acceptance/test_report.py"


def row(i="F001", phase="1", module="calc", deps="-", entry="`tiny add A B`", acc=f"{CALC_T}::test_add", status="proven",
        files=None, needs="stub"):
    files = MODULE_FILES.get(module, "src/report.py") if files is None else files
    return f"| {i} | {phase} | {module} | {deps} | {entry} | {acc} | {status} | {files} | {needs} |"


def table(*rows):
    return ("# Functions\n\n| id | phase | module | deps | entry | acceptance | status | files | needs |\n"
            "|---|---|---|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n")


R1 = row()
R2 = row("F002", deps="F001", entry="`tiny sub A B`", acc=f"{CALC_T}::test_sub", status="planned")


def r3(**kw):
    d = dict(i="F003", phase="2", module="report", deps="F001, F002", entry="`tiny report`",
             acc=f"{REPORT_T}::test_report_a; {REPORT_T}::test_report_b", status="planned")
    d.update(kw)
    return row(**d)


CHAIN = table(R1, R2.replace("| stub |", "| behaviour |"), r3(needs="behaviour"))  # every dep blocks: F001 -> F002 -> F003


def toml(**over):
    cmds = {"test": OK, "acceptance": ACCEPT, "lint": OK, "dup": OK, "literals": FAST, "shape": FAST, "cycles": FAST, "entry_lint": FAST}
    cmds.update(over)
    body = "\n".join(f"{k} = '{v}'" for k, v in cmds.items() if v is not None)
    return f"[commands]\n{body}\n[limits]\nmax_parallel = 4\n[paths]\nfunctions = 'spec/FUNCTIONS.md'\n"


class Base(unittest.TestCase):
    def make(self, functions=None, arch=ARCH, toml_text=None, props=True, **cmds):
        root = Path(tempfile.mkdtemp(prefix="pv_toy_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        files = {"src/tiny.py": CLI, "src/report.py": REPORT_STUB, "tests/acceptance/test_calc.py": CALC, "tests/acceptance/test_report.py": REPORT,
                 "tests/conftest.py": PROFILE if props else "",
                 "spec/FUNCTIONS.md": functions if functions is not None else table(R1, R2, r3()),
                 "overhaul.toml": toml_text if toml_text is not None else toml(**cmds)}
        if arch is not None:
            files["spec/ARCHITECTURE.md"] = arch
        if props:  # v3: 1 to 3 Hypothesis property tests per function, planned with the acceptance tests
            for fid in (r.id for r in fntable.read(files["spec/FUNCTIONS.md"]).rows):
                files.setdefault(anchors.property_file(fid), PROP)
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return root

    def problems(self, root, **kw):
        return pv.validate(root, **kw)[0]

    def routed(self, root):
        """Problems other than the entry match: the toy's acceptance tests drive a CLI, not these HTTP routes."""
        return [p for p in self.problems(root) if "never invokes its entry" not in p]

    def has(self, problems, *needles):
        return any(all(n in p for n in needles) for p in problems)

    def only(self, problems, *needles):
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(self.has(problems, *needles), problems)


class StaticChecks(Base):
    def test_clean_plan_passes(self):
        self.assertEqual(pv.validate(self.make(cycles=OK, entry_lint=OK)), ([], 3))

    def test_malformed_rows(self):
        cases = {
            "8 cells": (f"| F003 | 2 | report | F001 | `x` | {REPORT_T}::test_report_a | planned | src/report.py |",
                        "row has 8 cells"),
            "phase 0": (r3(phase="0"), "malformed phase"),
            "phase text": (r3(phase="two"), "malformed phase"),
            "phase decimal": (r3(phase="1.5"), "malformed phase"),
            "status": (r3(status="done"), "malformed status"),
            "deps space": (r3(deps="F001 F002"), "malformed deps"),
            "deps empty item": (r3(deps="F001,,F002"), "malformed deps"),
            "deps blank": (r3(deps=""), "malformed deps"),
            "acceptance no prefix": (r3(acc="test_report.py::test_report_a"), "malformed acceptance"),
            "acceptance no test": (r3(acc=REPORT_T), "malformed acceptance"),
            "acceptance parent dir": (r3(acc="tests/acceptance/../x.py::test_a"), "malformed acceptance"),
            "acceptance empty": (r3(acc=""), "no acceptance"),
            "id": (r3(i="bad id"), "malformed id"),
            "module empty": (r3(module=""), "malformed module"),
        }
        for name, (bad, needle) in cases.items():
            with self.subTest(name):
                self.only(self.problems(self.make(table(R1, R2, bad))), needle)

    def test_duplicate_id_and_missing_table(self):
        # fntable's decided reading: DUP_ID on each copy, and plan_validate reports each, naming the other copy's line
        p = self.problems(self.make(table(R1, R2, r3(), r3(i="F002"))))
        pairs = [re.search(r":(\d+): F002: duplicate id \(also on line (\d+)\)", x) for x in p]
        self.assertEqual(len(p), 2, p)
        self.assertTrue(all(pairs), p)
        (a, b), (c, d) = (m.groups() for m in pairs)
        self.assertEqual((a, b), (d, c), p)
        self.assertNotEqual(a, b, p)
        self.only(self.problems(self.make("# Functions\n\nnothing here\n")), "no table with the header")
        self.assertTrue(self.has(self.problems(self.make(table())), "no function rows"))

    def test_acceptance_file_and_def_missing(self):
        p = self.problems(self.make(table(R1, R2, r3(acc="tests/acceptance/test_nope.py::test_x"))))
        self.only(p, "acceptance file tests/acceptance/test_nope.py is missing")
        p = self.problems(self.make(table(R1, R2, r3(acc=f"{REPORT_T}::test_report_a; {REPORT_T}::test_zzz"))))
        self.only(p, "test_report.py has no def test_zzz")
        p = self.problems(self.make(table(R1, row("F002", acc=f"{CALC_T}::test_ad", deps="F001", status="planned"))))
        self.only(p, "has no def test_ad")  # a prefix of test_add is not a match

    def test_unknown_entry_prefix(self):
        # N33: an unknown prefix is one problem line on its row, never a traceback nor a CLI word
        self.only(self.problems(self.make(table(R1, R2, r3(entry="`clu: tiny report`")))), "F003", "entry prefix 'clu'")
        for name, rows in {"a row others depend on": (R1.replace("`tiny add A B`", "`clu: tiny add A B`"), R2, r3()),
                           "a deferred row": (R1, R2, r3(entry="`clu: x`", status="deferred"))}.items():
            with self.subTest(name):
                p = self.problems(self.make(table(*rows)))
                self.assertTrue(self.has(p, "entry prefix 'clu'"), p)

    def test_python_method_needs_its_class(self):
        # N33: a Python test item is a listed id whole (pytest's node id), so a method needs its class and a nested
        # def is no test; the def regex admitted both by name
        root = self.make()
        (root / "tests/acceptance/test_cls.py").write_text(
            "class TestC:\n    def test_m(self):\n        pass\n\n\ndef test_outer():\n    def test_inner():\n"
            "        pass\n", encoding="utf-8")
        cls = "tests/acceptance/test_cls.py"
        for acc, needle in ((f"{cls}::test_m", f"{cls}::TestC::test_m"), (f"{cls}::test_inner", "has no def test_inner")):
            with self.subTest(acc):
                (root / "spec/FUNCTIONS.md").write_text(table(R1, R2, r3(acc=acc)), encoding="utf-8")
                self.assertTrue(self.has(self.problems(root), "F003", "has no def", needle), self.problems(root))
        (root / "spec/FUNCTIONS.md").write_text(table(R1, R2, r3(acc=f"{cls}::TestC::test_m; {cls}::test_outer")),
                                                encoding="utf-8")
        self.assertFalse(self.has(self.problems(root), "has no def"), self.problems(root))
        (root / cls).write_text("def test_m(:\n", encoding="utf-8")
        self.assertTrue(self.has(self.problems(root), "test_cls.py", "does not parse"), self.problems(root))

    def test_deps(self):
        self.only(self.problems(self.make(table(R1, R2, r3(deps="F001, F999")))), "dep F999 is unknown")
        later = table(R1, row("F002", deps="F003", entry="`tiny sub A B`", acc=f"{CALC_T}::test_sub", status="planned"), r3(deps="F001"))
        self.only(self.problems(self.make(later)), "F002", "dep F003 is in phase 2", "later phase")
        same = table(R1, R2, r3(phase="1"))  # the same phase is allowed
        self.assertEqual(self.problems(self.make(same)), [])
        loop = table(row(deps="F002"), R2, r3())
        self.only(self.problems(self.make(loop)), "dependency cycle")
        self.only(self.problems(self.make(table(row(deps="F001"), R2, r3()))), "dependency cycle F001 -> F001")

    def test_module_unknown_and_architecture_missing(self):
        self.only(self.problems(self.make(table(R1, R2, r3(module="ghost")))), "F003", "module 'ghost' is not in ARCHITECTURE")
        self.only(self.problems(self.make(arch=None)), "spec/ARCHITECTURE.md: missing")
        self.assertTrue(self.has(self.problems(self.make(arch="# Architecture\n\njust prose\n")), "no `## Module"))

    def test_only_an_unproven_row_is_held_to_its_module_paths(self):
        both = "src/tiny.py, src/report.py"  # the calc and report modules' Paths
        done = table(row(files=both), R2, r3())  # proven: done, it never builds again
        self.assertEqual(self.problems(self.make(done, cycles=OK, entry_lint=OK)), [])
        planned = table(R1, row("F002", deps="F001", entry="`tiny sub A B`", acc=f"{CALC_T}::test_sub", status="planned",
                                files=both), r3())
        self.only(self.problems(self.make(planned, cycles=OK, entry_lint=OK)), "F002",
                  "file 'src/report.py' is outside module 'calc' Paths")

    def test_architecture_structure(self):
        no_paths = ARCH.replace("Paths: src/tiny.py\n", "")
        self.only(self.problems(self.make(arch=no_paths)), "module calc", "no Paths:")
        no_deps = ARCH.replace("Depends on: -\n", "")
        self.only(self.problems(self.make(arch=no_deps)), "module calc", "no Depends on:")
        ghost = ARCH.replace("Depends on: calc", "Depends on: calc, ghost")
        self.only(self.problems(self.make(arch=ghost)), "Depends on unknown module ghost")
        cyc = ARCH.replace("Depends on: -", "Depends on: report")
        self.only(self.problems(self.make(arch=cyc)), "module cycle")
        styled = "## Module calc\n- **Paths:** `src/tiny.py`\n- **Depends on:** none\n### API\ntext\n## Module report\nPaths: src/report.py\nDepends on: calc\n"
        self.assertEqual(self.problems(self.make(table(R1), arch=styled + POLICIES)), [])

    def test_acceptance_driving_another_rows_entry_must_wait_on_it(self):
        # trial 8, F02: its test ran F05's `stock price`, so no F02 builder could turn it green
        uses_add = CALC.replace('assert tiny("sub", "5", "3") == "2"',
                                'assert tiny("add", "5", "0") == "5"' + chr(10) + '    assert tiny("sub", "5", "3") == "2"')
        root = self.make(table(R1, R2, r3()))
        (root / CALC_T).write_text(uses_add, encoding="utf-8")
        self.only(self.problems(root), "F002 acceptance drives F001's entry", "needs F001:behaviour")
        root = self.make(table(R1, row("F002", deps="F001", entry="`tiny sub A B`", acc=f"{CALC_T}::test_sub",
                                       status="planned", needs="F001:behaviour"), r3()))
        (root / CALC_T).write_text(uses_add, encoding="utf-8")
        self.assertEqual(self.problems(root), [])

    def test_control_characters_in_the_contract_fail(self):  # trial 9 F09: `\\b` written as a backspace
        root = self.make()
        (root / CALC_T).write_text(CALC.replace('"5"', '"5' + chr(8) + '"', 1), encoding="utf-8")
        self.only(self.problems(root), "test_calc.py:", "raw control character")

    def test_acceptance_must_invoke_the_exact_entry(self):
        # trial 4, F15: the row named `report --kind <kind>` and the test drove `report sales`
        self.only(self.problems(self.make(table(R1, R2, r3(entry="`cli: tiny report --kind <kind>`")))),
                  "F003", "never invokes its entry", "it runs `report`")
        sales = REPORT.replace('tiny("report", "--all")', 'tiny("report", "sales")')
        root = self.make(table(R1, R2, r3(entry="`cli: tiny report [--kind <kind>]`",
                                          acc=f"{REPORT_T}::test_report_b")))
        (root / REPORT_T).write_text(sales, encoding="utf-8")
        self.only(self.problems(root), "F003", "it runs `report sales`")
        for entry in ("`cli: tiny report [--kind <kind>]`", "`tiny report [--all]`", "`report`", "`tiny report ...`"):
            with self.subTest(entry=entry):
                self.assertEqual(self.problems(self.make(table(R1, R2, r3(entry=entry)))), [])
        self.only(self.problems(self.make(table(R1, R2, r3(entry="`tiny report --all <x>`")))), "never invokes")

    def test_entry_miss_names_why_the_call_is_unread(self):
        # skill trial 1: stubs called `tiny(*args)` or a helper; the MISS line gave no cause
        only_b = r3(acc=f"{REPORT_T}::test_report_b")
        root = self.make(table(R1, R2, only_b))
        (root / REPORT_T).write_text(REPORT.replace('tiny("report", "--all")', 'tiny(*("report", "--all"))'),
                                     encoding="utf-8")
        self.only(self.problems(root), "F003", "never invokes its entry", "passes `*args`")
        root = self.make(table(R1, R2, only_b))
        (root / REPORT_T).write_text(REPORT.replace('tiny("report", "--all")', 'report_all()'), encoding="utf-8")
        self.only(self.problems(root), "F003", "never invokes its entry", "a helper call hides them")

    def test_http_entry_must_be_requested(self):
        web = HEAD + ('def test_report_a():\n    http(base, "POST", f"/orders/{oid}/pay?x=1")\n\n\n'
                      'def test_report_b():\n    http(base, "GET", "/stock")\n')
        for entry, bad in (("`http: POST /orders/<id>/pay`", False), ("`POST /orders/<id>/cancel`", True),
                           ("`http: GET /stock (tiny serve)`", False), ("`http: DELETE /stock`", True)):
            with self.subTest(entry=entry):
                root = self.make(table(R1, R2, r3(entry=entry)))
                (root / REPORT_T).write_text(web, encoding="utf-8")
                self.assertEqual(self.has(self.problems(root), "F003", "never invokes"), bad)

    def test_no_entry(self):
        for entry in ("", "-", "`-`", "TBD"):
            with self.subTest(entry=entry):
                self.only(self.problems(self.make(table(R1, R2, r3(entry=entry)))), "F003", "no entry")

    def test_missing_commands(self):
        for k in pv.COMMANDS:
            with self.subTest(command=k):
                self.only(self.problems(self.make(**{k: None})), f"[commands].{k} is missing")
        self.only(self.problems(self.make(acceptance=f"{PY} -m pytest tests/acceptance")), "no {test} placeholder")
        self.only(self.problems(self.make(lint="  ")), "[commands].lint is missing")
        self.assertEqual(len(self.problems(self.make(toml_text="[limits]\nmax_parallel = 4\n"))), len(pv.COMMANDS))

    def test_toml_missing_or_broken(self):
        root = self.make()
        (root / "overhaul.toml").unlink()
        self.only(self.problems(root), "overhaul.toml: missing")
        self.only(self.problems(self.make(toml_text="[commands\nx = 1\n")), "overhaul.toml: unreadable")

    def test_cycles_and_entry_lint_run_through_toml(self):
        self.only(self.problems(self.make(cycles=BAD)), "cycles command exited 1")
        self.only(self.problems(self.make(entry_lint=BAD)), "entry_lint command exited 1")
        talk = f'{PY} -c "import sys; print(sys.argv[1]); sys.exit(3)" a-b-a'
        self.only(self.problems(self.make(cycles=talk)), "cycles command exited 3: a-b-a")
        both = self.problems(self.make(cycles=BAD, entry_lint=BAD))
        self.assertEqual(len(both), 2, both)
        at_root = f'{PY} -c "import os, sys; sys.exit(0 if os.path.isfile(sys.argv[1]) else 1)" overhaul.toml'
        self.assertEqual(self.problems(self.make(cycles=at_root, entry_lint=at_root)), [])

    def test_paths_table_moves_the_spec_files(self):
        root = self.make(toml_text=toml().replace("functions = 'spec/FUNCTIONS.md'", "functions = 'plan/F.md'"))
        self.only(self.problems(root), "plan/F.md: missing")
        (root / "plan").mkdir()
        (root / "plan" / "F.md").write_text(table(R1, R2, r3()), encoding="utf-8")
        self.assertEqual(self.problems(root), [])

    def test_toml_reader_without_tomllib_matches_tomllib(self):
        text = toml(cycles=BAD) + "# note\n[extra]\nn = 3 # c\nq = \"a \\\"b\\\" # not a comment\"\n"
        root = self.make(toml_text=text)
        want = pv.load_toml(root / "overhaul.toml")
        with mock.patch.dict(sys.modules, {"tomllib": None}):
            self.assertEqual(pv.load_toml(root / "overhaul.toml"), want)


@unittest.skipUnless(HAVE_PYTEST, "pytest is not installed (py -3 -m pip install pytest)")
class RunChecks(Base):
    def test_clean_plan_passes_with_run(self):
        self.assertEqual(pv.validate(self.make(), run=True), ([], 3))

    def test_nonproven_whose_acceptance_passes_fails(self):
        passing = table(R1, row("F002", deps="F001", acc=f"{CALC_T}::test_add", status="planned"))
        root = self.make(passing)
        self.assertEqual(self.problems(root), [])  # only --run looks
        self.only(self.problems(root, run=True), "F002", "planned", "already PASSES")
        for status in ("building", "review", "landing", "needs-plan"):
            with self.subTest(status=status):
                rows = table(row("F002", acc=f"{CALC_T}::test_add", status=status))
                self.only(self.problems(self.make(rows), run=True), "F002", status, "already PASSES")

    def test_every_test_of_a_nonproven_function_must_be_red(self):
        rows = table(r3(i="F009", phase="1", deps="-", acc=f"{REPORT_T}::test_report_a; {CALC_T}::test_add"))
        arch = ARCH.replace("[F003]", "[F009]")
        self.only(self.problems(self.make(rows, arch=arch), run=True), "F009", f"{CALC_T}::test_add",
                  "already PASSES")

    def test_proven_whose_acceptance_fails_fails(self):
        rows = table(R1, row("F002", deps="F001", entry="`tiny sub A B`", acc=f"{CALC_T}::test_sub", status="proven"))
        self.only(self.problems(self.make(rows), run=True), "F002", "proven", "FAILS")

    def test_run_skips_tests_that_do_not_exist(self):
        rows = table(R1, row("F002", deps="F001", acc=f"{CALC_T}::test_missing", status="planned"))
        self.only(self.problems(self.make(rows), run=True), "has no def test_missing")

    def test_a_hung_acceptance_test_is_killed(self):
        slow = f'{PY} -c "import time; time.sleep(60)" {{test}}'
        root = self.make(table(R1), acceptance=slow, arch=ARCH)
        t0 = time.time()
        p = self.problems(root, run=True, timeout=2)
        self.assertLess(time.time() - t0, 30)
        self.only(p, "F001", "proven", "FAILS (exit 124)", "timed out after 2s")


class Cli(Base):
    SCRIPT = str(SCRIPTS / "plan_validate.py")

    def cli(self, *args):
        r = subprocess.run([sys.executable, self.SCRIPT, *args], capture_output=True, text=True)
        return r.returncode, r.stdout.splitlines(), r.stderr

    def test_ok_exit_0(self):
        code, out, _ = self.cli("--repo", str(self.make(cycles=OK, entry_lint=OK)))
        self.assertEqual((code, out), (0, ["PLAN OK 3 functions"]))

    def test_fail_exit_1_counts_every_problem_line(self):
        code, out, _ = self.cli("--repo", str(self.make(table(R1, R2, r3(module="ghost", entry="")), cycles=BAD)))
        self.assertEqual(code, 1)
        self.assertEqual(out[-1], f"PLAN FAIL {len(out) - 1} problems")
        self.assertEqual(len(out) - 1, 3, out)

    def test_bad_usage_exit_2(self):
        self.assertEqual(self.cli()[0], 2)
        self.assertEqual(self.cli("--repo", str(Path(tempfile.gettempdir()) / "pv_no_such_dir_x"))[0], 2)

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_run_flag(self):
        self.assertEqual(self.cli("--repo", str(self.make()), "--run")[:2], (0, ["PLAN OK 3 functions"]))
        passing = table(R1, row("F002", deps="F001", acc=f"{CALC_T}::test_add", status="planned"))
        code, out, _ = self.cli("--repo", str(self.make(passing)), "--run")
        self.assertEqual((code, out[-1]), (1, "PLAN FAIL 1 problems"))


class QualityPolicies(Base):
    def test_policies_required(self):
        found = self.problems(self.make(arch=ARCH[:ARCH.index("## Policies")]))
        for key in ("`Concurrency:", "`Persistence:", "`Errors:", "`Untrusted input:", "`Retries:",
                    "`Concurrent writers:", "`Multi-store writes:", "`Boundaries:", "`Domain rules:"):
            self.assertTrue(self.has(found, "## Policies has no", key), found)

    def test_policy_owner_must_be_a_module(self):
        found = self.problems(self.make(arch=ARCH.replace("Errors: calc -", "Errors: nobody -")))
        self.only(found, "policy errors: owner nobody is no module")
        found = self.problems(self.make(arch=ARCH.replace("Errors: calc -", "Errors:")))
        self.only(found, "policy errors: write `<owner module> - <policy>`")

    def test_concurrent_writer_needs_concurrent_test(self):
        arch = ARCH.replace("Concurrent writers: -", "Concurrent writers: F001")
        self.only(self.problems(self.make(arch=arch)), "F001 writes shared state concurrently")
        acc = f"{CALC_T}::test_add; {CALC_T}::test_add_concurrent"
        root = self.make(functions=table(row(acc=acc), R2, r3()), arch=arch)
        (root / CALC_T).write_text(CALC + "\n\ndef test_add_concurrent():\n    assert tiny('add', '1', '1') == '2'\n",
                                   encoding="utf-8")
        self.assertEqual(self.problems(root), [])

    def test_multi_store_write_needs_a_crash_test(self):  # trial 11: pay crashed between saves took stock twice
        arch = ARCH.replace("Multi-store writes: -", "Multi-store writes: F001")
        self.only(self.problems(self.make(arch=arch)), "F001 saves more than once per operation")
        acc = f"{CALC_T}::test_add; {CALC_T}::test_add_crash_between_saves"
        root = self.make(functions=table(row(acc=acc), R2, r3()), arch=arch)
        (root / CALC_T).write_text(CALC + "\n\ndef test_add_crash_between_saves():\n    assert tiny('add', '1', '1') == '2'\n",
                                   encoding="utf-8")
        self.assertEqual(self.problems(root), [])

    def test_http_write_route_must_be_a_concurrent_writer(self):
        threaded = ARCH.replace("single-threaded CLI; one process per command", "threaded HTTP server; one lock")
        found = self.routed(self.make(functions=table(row(entry="`DELETE /add`"), R2, r3()), arch=threaded))
        self.only(found, "F001 is an HTTP write (`DELETE /add`) but not in Concurrent writers")
        self.assertEqual(self.routed(self.make(functions=table(row(entry="`DELETE /add`"), R2, r3()))), [])

    def test_ruff_lint_must_be_strict(self):
        found = self.problems(self.make(lint="py -3 -m ruff check ."))
        self.assertEqual(len(found), 2, found)
        self.assertTrue(self.has(found, "does not select E501"), found)
        self.assertTrue(self.has(found, "misses the strict set: select E W F I B UP SIM RUF ARG A ANN201 PLR0915"),
                        found)
        self.only(self.problems(self.make(lint="ruff check --select E501,F .")), "misses the strict set: select E W I")
        strict = "ruff check --select E,W,F,I,B,UP,SIM,RUF,ARG,A,ANN201,PLR0915 ."
        self.assertEqual(self.problems(self.make(lint=strict)), [])
        self.only(self.problems(self.make(lint=strict.replace("ANN201,", ""))), "select ANN201")
        self.assertEqual(self.problems(self.make(lint=strict.replace("ANN201,PLR0915", "ANN,PL"))), [])
        root = self.make(lint="py -3 -m ruff check .")
        (root / "pyproject.toml").write_text('[tool.ruff]\nline-length = 88\n[tool.ruff.lint]\n'
                                             'select = ["E", "W", "F", "I", "B", "UP", "SIM", "RUF", "C90",'
                                             ' "ARG", "A", "ANN201", "PLR0915"]\n',
                                             encoding="utf-8")
        found = self.problems(root)  # strict config passes; the fixture's own code is lint red, and that is reported
        self.assertEqual([p for p in found if not p.startswith("lint is red on the plan tree")], [])
        self.assertTrue(self.has(found, "lint is red on the plan tree"), found)

    def test_literals_command_required(self):
        self.only(self.problems(self.make(literals=None)), "[commands].literals is missing")

    def test_shape_command_and_conftest_required(self):
        self.only(self.problems(self.make(shape=None)), "[commands].shape is missing")
        root = self.make()
        (root / "tests" / "conftest.py").unlink()
        self.only(self.problems(root), "tests/conftest.py: missing")

    def test_property_settings_have_one_fast_profile_in_conftest(self):
        root = self.make()
        conftest = root / "tests" / "conftest.py"
        for text in ("", PROFILE.replace("max_examples=10", "max_examples=100"),
                     PROFILE.replace("deadline=None", "deadline=500"),
                     PROFILE.replace("Phase.generate)", "Phase.generate, Phase.shrink)"),
                     PROFILE.replace(", phases=(Phase.explicit, Phase.reuse, Phase.generate)", "")):
            conftest.write_text(text, encoding="utf-8")
            self.only(self.problems(root), "tests/conftest.py: no register_profile")
        conftest.write_text(PROFILE.split("settings.load_profile")[0], encoding="utf-8")
        self.only(self.problems(root), "tests/conftest.py: no load_profile call")

    def test_boundary_needs_negative_test(self):
        arch = ARCH.replace("Boundaries: -", "Boundaries: F001")
        self.only(self.problems(self.make(arch=arch)), "F001 reads untrusted input but has no negative acceptance test")
        acc = f"{CALC_T}::test_add; {CALC_T}::test_add_rejects_malformed"
        root = self.make(functions=table(row(acc=acc), R2, r3()), arch=arch)
        (root / CALC_T).write_text(CALC + "\n\ndef test_add_rejects_malformed():\n    assert tiny('add', 'x', '1')\n",
                                   encoding="utf-8")
        self.assertEqual(self.problems(root), [])

    def test_http_body_route_must_be_a_boundary(self):
        found = self.routed(self.make(functions=table(row(entry="`POST /add`"), R2, r3())))
        self.assertEqual(len(found), 2, found)
        self.assertTrue(self.has(found, "F001 takes an HTTP body (`POST /add`) but is not in Boundaries"), found)
        self.assertTrue(self.has(found, "F001 reads untrusted input but has no negative acceptance test"), found)

    def test_domain_rule_needs_one_home(self):
        found = self.problems(self.make(arch=ARCH.replace("-> calc.sub", "-> nowhere.sub")))
        self.only(found, "domain rule 'difference is a - b -> nowhere.sub': nowhere is no module")
        found = self.problems(self.make(arch=ARCH.replace("-> calc.sub", "")))
        self.only(found, "write `<rule> -> <module>.<function>`")
        found = self.problems(self.make(arch=ARCH.replace("difference is a - b", "sum is a + b")))
        self.only(found, "domain rule 'sum is a + b' is listed twice")

    # Trial 3, F10 and F15: the plan told orders and reports to reuse an inventory helper (whole, the stock value sum)
    # that inventory's Public line did not list; each caller may not edit inventory, so two passes each were lost.
    def test_reuse_target_must_be_on_its_owners_public_line(self):
        arch = ARCH.replace("Depends on: -\n", "Depends on: -\nPublic: tiny.add\n", 1)
        self.only(self.problems(self.make(arch=arch)),
                  "domain rule 'difference is a - b': calc.sub is not on module calc's Public line, so report cannot")
        self.assertEqual(self.problems(self.make(arch=arch.replace("Public: tiny.add", "Public: tiny.add, tiny.sub"))),
                         [])

    def test_a_whole_module_on_the_public_line_covers_the_names_it_defines(self):
        # skill trial 1: `Public: uconv.convert.engine` did not cover the rule home convert.convert defined there
        whole = ARCH.replace("Depends on: -\n", "Depends on: -\nPublic: tiny.add, tiny\n", 1)
        self.assertEqual(self.problems(self.make(arch=whole)), [])
        other = ARCH.replace("Depends on: -\n", "Depends on: -\nPublic: tiny.add, report\n", 1)
        self.only(self.problems(self.make(arch=other)), "calc.sub is not on module calc's Public line")

    def test_reuse_bullet_naming_a_dependent_module_must_be_public(self):
        bullet = "- `stock.whole(text) -> int` raises `qty must be a whole number`; report parses with it [F001]\n"
        arch = ARCH.replace("Depends on: -\n", "Depends on: -\nPublic: tiny.add, tiny.sub\n" + bullet, 1)
        self.only(self.problems(self.make(arch=arch)), "module calc: stock.whole is for report to call but is not on")
        for public in ("tiny.stock.whole", "tiny.stock"):
            ok = arch.replace("Public: tiny.add, tiny.sub", f"Public: tiny.add, tiny.sub, {public}")
            self.assertEqual(self.problems(self.make(arch=ok)), [], public)
        no_public = ARCH.replace("Depends on: -\n", "Depends on: -\n" + bullet, 1)
        self.assertEqual(self.problems(self.make(arch=no_public)), [])  # no Public line: the face decides later


if __name__ == "__main__":
    unittest.main()


class DepthCheck(Base):
    @staticmethod
    def rows(spec):
        return [{"id": i, "deps": d} for i, d in spec]

    def test_chain_depth_width_and_default_limit(self):
        chain = self.rows([(f"F{n}", f"F{n - 1}" if n else "-") for n in range(8)])  # 8 functions, limit 4
        p = []
        self.assertEqual(pv.check_depth(chain, {}, p, "F"), (8, 1, [f"F{n}" for n in range(8)]))
        self.only(p, "dependency depth 8 > 4", "F0 -> F1", "foundation", "[plan] max_depth")

    def test_wide_plan_passes_and_limit_grows_with_n(self):
        wide = self.rows([("F0", "-")] + [(f"F{n}", "F0") for n in range(1, 20)])
        p = []
        self.assertEqual(pv.check_depth(wide, {}, p, "F")[:2], (2, 19))
        self.assertEqual(p, [])
        chain = self.rows([(f"F{n}", f"F{n - 1}" if n < 6 else "-") for n in range(6)] +
                          [(f"G{n}", "-") for n in range(18)])  # depth 6, N 24: ceil(24/4) = 6
        p = []
        self.assertEqual(pv.check_depth(chain, {}, p, "F")[0], 6)
        self.assertEqual(p, [])

    def test_toml_max_depth_overrides_and_validate_reports_it(self):
        self.assertEqual(self.problems(self.make(CHAIN)), [])  # the toy chain F001 -> F002 -> F003 is under 4
        tight = toml() + "[plan]\nmax_depth = 2\n"
        self.only(self.problems(self.make(CHAIN, toml_text=tight)), "dependency depth 3 > 2", "F001 -> F002 -> F003")
        self.assertEqual(self.problems(self.make(toml_text=tight)), [])  # stub edges do not block: no chain
        p = []
        loose = self.rows([(f"F{n}", f"F{n - 1}" if n else "-") for n in range(8)])
        pv.check_depth(loose, {"plan": {"max_depth": 9}}, p, "F")
        self.assertEqual(p, [])

    def test_cycle_does_not_hang(self):
        p = []
        depth, _, _ = pv.check_depth(self.rows([("A", "B"), ("B", "A"), ("C", "A, B")]), {}, p, "F")
        self.assertLessEqual(depth, 3)

    def test_main_prints_depth_and_width(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pv.main(["--repo", str(self.make(CHAIN))]), 0)
        self.assertIn("critical path 3 functions, widest level 1", out.getvalue())


class StubsAndNeeds(Base):
    """v3: the plan commit lands a stub per function; `needs` says which deps must land first."""

    @staticmethod
    def row(rid, deps="-", needs="stub", files="", status="planned", line=1):
        return {"id": rid, "deps": deps, "needs": needs, "files": files, "status": status, "line": line}

    def stub_repo(self, files):
        root = Path(tempfile.mkdtemp(prefix="pv_stub_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return root

    STUB = 'def add(a: int, b: int) -> int:\n    """Sum."""\n    raise NotImplementedError\n'

    def test_needs_cell_forms(self):
        p = []
        rows = [self.row("A"), self.row("B", "A", "behaviour"), self.row("C", "A, B", "A:stub, B:behaviour"),
                self.row("D", "A", "sometimes"), self.row("E", "A", "Z:behaviour")]
        pv.check_needs(rows, p, "F")
        self.assertEqual(len(p), 2, p)
        self.assertTrue(self.has(p, "D: malformed needs") and self.has(p, "E: malformed needs"), p)

    def test_critical_path_counts_behaviour_edges_only(self):
        stub_chain = [self.row(f"F{n}", f"F{n - 1}" if n else "-") for n in range(8)]
        p = []
        self.assertEqual(pv.check_depth(stub_chain, {}, p, "F")[:2], (1, 8))  # all stub: no chain at all
        self.assertEqual(p, [])
        mixed = [self.row("F0"), self.row("F1", "F0", "behaviour"), self.row("F2", "F1", "stub"),
                 self.row("F3", "F1, F2", "F1:behaviour, F2:stub")]
        self.assertEqual(pv.check_depth(mixed, {}, [], "F")[2], ["F0", "F1", "F3"])
        legacy = [{k: v for k, v in r.items() if k != "needs"} for r in stub_chain]  # no column: every dep blocks
        self.assertEqual(pv.check_depth(legacy, {"plan": {"max_depth": 9}}, [], "F")[0], 8)

    def test_stubs_exist_raise_and_import(self):
        repo = self.stub_repo({"src/calc/__init__.py": "", "src/calc/add.py": self.STUB,
                               "src/calc/done.py": "def done():\n    return 1\n",
                               "src/calc/broken.py": "import no_such_module_xyz\nraise NotImplementedError\n"})
        rows = [self.row("A", files="src/calc/add.py"), self.row("B", files="src/calc/missing.py"),
                self.row("C", files="src/calc/done.py"), self.row("D", files="src/calc/broken.py"),
                self.row("E"), self.row("P", files="src/calc/done.py", status="proven")]
        p = []
        pv.check_stubs(rows, repo, p, "F")
        self.assertEqual(len(p), 4, p)
        self.assertTrue(self.has(p, "B: stub file missing", "src/calc/missing.py"), p)
        self.assertTrue(self.has(p, "C: no stub", "NotImplementedError"), p)
        self.assertTrue(self.has(p, "stub does not import", "calc.broken"), p)
        self.assertTrue(self.has(p, "E: no files cell"), p)

    @staticmethod
    def drop_columns(text, n):
        return "\n".join("| " + " | ".join(fntable.cells(ln)[:-n]) + " |" if ln.startswith("|") else ln
                         for ln in text.splitlines()) + "\n"

    def test_files_and_needs_columns_are_required(self):
        p = self.problems(self.make(self.drop_columns(table(R1, R2, r3()), 2)))
        self.assertTrue(self.has(p, "lacks the required column(s) files, needs"), p)
        self.assertTrue(self.has(p, "F002: no files cell") and self.has(p, "F003: no files cell"), p)
        p = self.problems(self.make(self.drop_columns(table(R1, R2, r3()), 1)))
        self.assertTrue(self.has(p, "lacks the required column(s) needs"), p)
        self.assertFalse(self.has(p, "no files cell") or self.has(p, "cells"), p)

    def test_a_row_without_a_stub_fails_validate(self):
        p = self.problems(self.make(table(R1, R2, r3(files="src/report_missing.py"))))
        self.assertTrue(self.has(p, "F003: stub file missing", "src/report_missing.py"), p)


SHARED = "# test_a goes green with F002\n\nimport os\n\n\ndef test_a():\n    pass\ndef test_b():\n    pass\n"


class DeferredGreen(Base):
    """A test that goes green only with a later row, which waits on this row, can never land alone."""
    row, stub_repo = staticmethod(StubsAndNeeds.row), StubsAndNeeds.stub_repo

    def check(self, comment, deps_of_later="F001", mine_deps="-", source=None):
        """Problems for F001's test_a; `comment` heads a file holding test_a, or `source` is the whole file."""
        repo = self.stub_repo({"tests/acceptance/t.py": source or f"{comment}\ndef test_a():\n    pass\n"})
        rows = [dict(self.row("F001", mine_deps), tests=[("tests/acceptance/t.py", "test_a")]),
                self.row("F002", deps_of_later, "behaviour")]
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))
        return p

    def test_green_with_a_row_that_waits_on_it_is_refused(self):
        p = self.check("# the verdict goes green with F002")
        self.only(p, "F001: acceptance test_a goes green only with F002", "waits on F001")

    def test_phrase_wrapped_over_two_comment_lines(self):
        self.assertEqual(len(self.check("# (green\n# with F002)")), 1)

    def test_green_with_an_unrelated_or_waited_on_row_passes(self):
        self.assertEqual(self.check("# goes green with F002", deps_of_later="-"), [])
        self.assertEqual(self.check("# goes green with F002", mine_deps="F002", deps_of_later="-"), [])
        self.assertEqual(self.check("# goes green with F009"), [])

    def test_a_proven_row_is_skipped(self):
        repo = self.stub_repo({"tests/acceptance/t.py": "# goes green with F002\ndef test_a():\n    pass\n"})
        rows = [dict(self.row("F001", status="proven"), st="proven", tests=[("tests/acceptance/t.py", "test_a")]),
                self.row("F002", "F001", "behaviour")]
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))
        self.assertEqual(p, [])

    def test_the_file_head_comment_counts(self):
        p = self.check("//! Drives `app do`.\n//! Green with F002 (the precedent): F001 wires the seam.\n")
        self.only(p, "F001: acceptance test_a goes green only with F002")

    def test_a_multiline_docstring_counts(self):
        self.assertEqual(len(self.check('"""Drives the CLI.\nIt goes green with F002 only."""')), 1)

    def test_stays_green_is_not_a_wait_and_code_is_not_a_comment(self):
        self.assertEqual(self.check("# stays green with F002"), [])
        self.assertEqual(self.check('x = "goes green with F002"'), [])

    def test_a_deferred_row_is_never_a_named_target(self):
        repo = self.stub_repo({"tests/acceptance/t.py": "# goes green with F002\ndef test_a():\n    pass\n"})
        rows = [dict(self.row("F001"), tests=[("tests/acceptance/t.py", "test_a")])]  # F002 deferred: not in rows
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))
        self.assertEqual(p, [])

    def test_a_head_comment_speaks_only_for_a_file_with_one_row(self):
        repo = self.stub_repo({"tests/acceptance/t.py": SHARED})
        rows = [dict(self.row("F001"), tests=[("tests/acceptance/t.py", "test_a")]),
                dict(self.row("F003"), tests=[("tests/acceptance/t.py", "test_b")]),
                self.row("F002", "F003", "behaviour")]  # F002 waits on F003, which shares the file
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))
        self.assertEqual(p, [])

    def test_a_deferred_row_sharing_the_file_silences_its_head_comment(self):
        repo = self.stub_repo({"tests/acceptance/t.py": SHARED})
        every = [dict(self.row("F001"), tests=[("tests/acceptance/t.py", "test_a")]),
                 dict(self.row("F003", status="deferred"), st="deferred", tests=[("tests/acceptance/t.py", "test_b")]),
                 self.row("F002", "F001", "behaviour")]
        rows = [r for r in every if r.get("st") != "deferred"]
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows), every)
        self.assertEqual(p, [])
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))  # without `every` the file looks unshared
        self.assertEqual(len(p), 1, p)

    def test_a_trailing_comment_counts_and_kept_green_does_not(self):
        self.assertEqual(len(self.check("", source="def test_a():\n    x = 1  # goes green with F002\n")), 1)
        self.assertEqual(self.check("# kept green with F002"), [])

    def test_a_stub_dep_is_not_a_wait(self):
        repo = self.stub_repo({"tests/acceptance/t.py": "# goes green with F002\ndef test_a():\n    pass\n"})
        rows = [dict(self.row("F001"), tests=[("tests/acceptance/t.py", "test_a")]), self.row("F002", "F001", "stub")]
        p = []
        pv.check_deferred_green(rows, repo, p, "F", pv.waits_on_fn(rows))
        self.assertEqual(p, [])


class PhaseSize(unittest.TestCase):
    def test_a_phase_over_max_phase_size_is_a_problem(self):
        rows = [{"ph": 1}] * 41 + [{"ph": 2}] * 3 + [{"ph": None}]
        p = []
        pv.check_phase_size(rows, {}, p, "F")
        self.assertEqual(len(p), 1)
        self.assertIn("phase 1 has 41 functions > max_phase_size 40", p[0])
        p = []
        pv.check_phase_size(rows, {"plan": {"max_phase_size": 2}}, p, "F")
        self.assertEqual([x.split(";")[0] for x in p], ["F: phase 1 has 41 functions > max_phase_size 2",
                                                        "F: phase 2 has 3 functions > max_phase_size 2"])
        p = []
        pv.check_phase_size(rows, {"plan": {"max_phase_size": 50}}, p, "F")
        self.assertEqual(p, [])



F001_PACKET = "  Packet: edit src/tiny.py after `main`; calls -; test pytest tests/acceptance/test_calc.py -k test_add\n"
F002_PACKET = "  Packet: edit src/tiny.py after `add`; calls -; test pytest tests/acceptance/test_calc.py -k test_sub\n"


class WorkPackets(Base):
    """A row is one function or one verb behaviour in 1-3 files, with a work packet on its ARCHITECTURE bullet."""

    def checked(self, root):
        notes = []
        return pv.validate(root, notes=notes)[0], notes

    def git(self, root, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                       capture_output=True)

    def test_planned_row_without_a_packet_fails(self):
        p, _ = self.checked(self.make(arch=ARCH.replace(F002_PACKET, "")))
        self.only(p, "F002", "no work packet", "Packet: edit <file> after <symbol>")

    def test_proven_row_without_a_packet_is_not_checked(self):
        p, notes = self.checked(self.make(arch=ARCH.replace(F001_PACKET, "")))
        self.assertEqual(p, [])
        self.assertFalse(any("F001" in n for n in notes), notes)  # its packet was deleted at land (2026-11-15)

    def test_packet_in_a_per_phase_file_counts(self):
        repo = self.make(arch=ARCH.replace(F002_PACKET, ""))
        self.only(self.checked(repo)[0], "F002", "no work packet")
        (repo / "spec/packets").mkdir()
        (repo / "spec/packets/phase-1.md").write_text(f"# Work packets\n\n- `F002` [F002] {F002_PACKET.strip()}\n",
                                                      encoding="utf-8")
        self.assertEqual(self.checked(repo)[0], [])

    def test_packet_needs_edit_calls_test_and_stays_in_the_files_cell(self):
        no_test = ARCH.replace("calls -; test pytest tests/acceptance/test_calc.py -k test_sub", "calls -")
        self.only(self.checked(self.make(arch=no_test))[0], "F002", "lacks test")
        no_after = ARCH.replace("edit src/tiny.py after `add`;", "edit src/tiny.py;")
        self.only(self.checked(self.make(arch=no_after))[0], "F002", "lacks edit <file> after <symbol>")
        stray = ARCH.replace("edit src/tiny.py after `add`", "edit src/report.py after `report`")
        self.only(self.checked(self.make(arch=stray))[0], "F002", "outside its files cell (src/report.py)")
        untagged = ARCH.replace("[F002]", "[F099]")
        self.only(self.checked(self.make(arch=untagged))[0], "F002", "no ARCHITECTURE API bullet tagged [F002]")

    def test_shared_bullet_takes_one_packet_per_row(self):
        shared = ARCH.replace("[F002]\n  Packet:", "[F002, F003]\n  Packet F002:")
        shared = shared.replace("- `report() -> str` [F003]\n", "- `report() -> str` [F099]\n")
        self.only(self.checked(self.make(arch=shared))[0], "F003", "no work packet")

    def test_more_than_three_files_fails_unless_work_packets_is_off(self):
        root = self.make(table(R1, R2, r3(files="src/report.py, src/r2.py, src/r3.py, src/r4.py")))
        for name in ("r2", "r3", "r4"):
            (root / "src" / f"{name}.py").write_text(REPORT_STUB, encoding="utf-8")
        self.assertTrue(self.has(self.checked(root)[0], "F003", "files cell names 4 files (max 3)"))
        (root / "overhaul.toml").write_text(toml() + "[plan]\nwork_packets = false\n", encoding="utf-8")
        p, notes = self.checked(root)
        self.assertFalse(self.has(p, "names 4 files"), p)
        self.assertTrue(any("names 4 files" in n and "(warning)" in n for n in notes), notes)

    def test_existing_rows_only_warn_even_when_changed(self):
        root = self.make(arch=ARCH.replace(F002_PACKET, ""))
        self.git(root, "init", "-q", "-b", "main")
        self.git(root, "add", "-A")
        self.git(root, "commit", "-qm", "plan")
        p, notes = self.checked(root)  # F001 is proven: a live build, so main is the baseline
        self.assertEqual(p, [])
        self.assertTrue(any("F002" in n and "(warning)" in n for n in notes), notes)
        fun = root / "spec" / "FUNCTIONS.md"
        fun.write_text(fun.read_text(encoding="utf-8").replace(R2, R2.replace("| stub |", "| F001:behaviour |")),
                       encoding="utf-8")
        p2, notes2 = self.checked(root)  # an edited existing row warns (pilot 2026-11-10: dep renames over 49 rows)
        self.assertEqual(p2, [])
        self.assertTrue(any("F002" in n and "(warning)" in n for n in notes2), notes2)
