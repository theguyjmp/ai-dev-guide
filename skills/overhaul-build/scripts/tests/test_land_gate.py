"""land.py's gate through the judge (judge-files J1, part 5, the fix-8, fix-9 and fix-10 rulings, N38): a FUNCTIONS
edit and a proof-test change refuse; any other judge input lands the row `held` (no proven cell); a clean landing
proves it in its land commit; `--reprove` proves a held row on main by a run, never on a file's word; land.py's
`advance` marks its own update of main; `commit_status` is gone. The fixture's runner reports every id (a pytest -rA
stand-in) and its FUNCTIONS has the files column plan_validate requires.
Run from the scripts dir:  py -3 -m unittest tests.test_land_gate
"""
import ast
import inspect
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402
import land  # noqa: E402
from tests.test_index_api import FakeTagging  # noqa: E402
from tests.test_land import ACCEPTANCE, LAND, PY, PYTEST_LITE, _force_remove, git, toy, write  # noqa: E402

# A pytest stand-in that prints -rA lines and pytest's summary, so anchors.PYTEST reports each id.
REPORTED = '''import pathlib, runpy, sys
args = [a for a in sys.argv[1:] if a != "-rA"]
path, names = pathlib.Path(args[0]), args[1:]
files = sorted(path.glob("test_*.py")) if path.is_dir() else ([path] if path.exists() else [])
passed = failed = 0
for f in files:
    for key, fn in runpy.run_path(str(f)).items():
        if key.startswith("test") and callable(fn) and (not names or key in names):
            node = f"{f.as_posix()}::{key}"
            try:
                fn()
                passed += 1
                print(f"PASSED {node}")
            except Exception as e:
                failed += 1
                print(f"FAILED {node} - {e!r}")
print(f"{failed} failed, {passed} passed in 0.01s" if failed else f"{passed} passed in 0.01s")
sys.exit(5 if passed + failed == 0 else 1 if failed else 0)
'''

FUNCTIONS = """# Functions

| id | phase | module | deps | entry | files | acceptance | status |
|----|-------|--------|------|-------|-------|------------|--------|
| F1 | 1 | toy | - | toy.py | toy.py | `tests/acceptance/test_add.py::test_add` | proven |
| F2 | 1 | toy | F1 | toy.py | toy.py | `tests/acceptance/test_mul.py::test_mul` | planned |
"""

TOML = f"""[commands]
test = '"{PY}" pytest_lite.py tests/unit'
acceptance = '"{PY}" tools/pytest {{file}} {{test}}'
[paths]
functions = "spec/FUNCTIONS.md"
"""

MARKER = """#!/bin/sh
[ "$1" = committed ] && echo "${OVERHAUL_LAND_WRITE:-none}" >> "$(git rev-parse --git-dir)/land-marker.log"
exit 0
"""


class GateTest(unittest.TestCase):
    def make_repo(self, branch=None):
        repo = tempfile.mkdtemp(prefix="landgate-")
        kw = {"onexc": _force_remove} if sys.version_info >= (3, 12) else {"onerror": _force_remove}
        self.addCleanup(shutil.rmtree, repo, **kw)
        subprocess.run(["git", "init", "-q", repo], check=True)
        git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
        for key, val in (("user.name", "toy"), ("user.email", "toy@example.com"), ("commit.gpgsign", "false"),
                         ("core.autocrlf", "false")):
            git(repo, "config", key, val)
        write(repo, {".gitignore": ".overhaul/\n__pycache__/\n", "overhaul.toml": TOML, "spec/FUNCTIONS.md": FUNCTIONS,
                     "pytest_lite.py": PYTEST_LITE, "tools/pytest": REPORTED, "toy.py": toy(),
                     "tests/acceptance/test_add.py": ACCEPTANCE.format(op="add", want=5),
                     "tests/acceptance/test_mul.py": ACCEPTANCE.format(op="mul", want=6),
                     "tests/unit/test_smoke.py": "def test_smoke():\n    assert True\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "plan")
        git(repo, "checkout", "-q", "-b", "fn/F2")
        write(repo, {"toy.py": toy(mul="a * b"), **(branch or {})})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "build F2")
        git(repo, "checkout", "-q", "main")
        write(repo, {"README.md": "toy\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "readme")
        return repo

    def run_land(self, repo, *args):
        r = subprocess.run([PY, LAND, "--repo", repo, "--wait", "0", *args], capture_output=True, text=True,
                           timeout=300)
        return r.returncode, r.stdout.strip()

    def status(self, repo, fid):
        return land.parse_functions(git(repo, "show", "main:spec/FUNCTIONS.md"))[fid]["status"]

    def record(self, repo, fid):
        with open(os.path.join(repo, ".overhaul", "state.json"), encoding="utf-8") as f:
            return json.load(f)["functions"][fid]

    def test_a_clean_landing_proves_its_row(self):
        repo = self.make_repo()
        code, out = self.run_land(repo, "--fn", "F2")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven")
        self.assertEqual((self.status(repo, "F2"), self.record(repo, "F2")["status"]), ("proven", "proven"))

    def test_an_input_change_lands_held_and_reprove_proves_it_by_a_run(self):
        repo = self.make_repo({"notes/extra.txt": "x\n"})
        code, out = self.run_land(repo, "--fn", "F2")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: held (inputs)")
        rec = self.record(repo, "F2")
        self.assertEqual((self.status(repo, "F2"), rec["status"], rec["held_why"]), ("planned", "held", "inputs"))
        self.assertIn("notes/extra.txt", rec["held_names"])
        code, out = self.run_land(repo, "--reprove")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "reprove: proven F2")
        self.assertEqual((self.status(repo, "F2"), self.record(repo, "F2")["status"]), ("proven", "proven"))

    def test_reprove_never_proves_a_failing_row_and_runs_once_per_main_sha(self):
        repo = self.make_repo({"notes/extra.txt": "x\n"})
        self.assertEqual(self.run_land(repo, "--fn", "F2")[0], 0)
        write(repo, {"toy.py": toy()})  # main loses mul: F2's proof test fails on main
        git(repo, "commit", "-qam", "fix: drop mul")
        before = git(repo, "rev-parse", "main")
        code, out = self.run_land(repo, "--reprove")
        self.assertEqual(code, 1, out)
        self.assertIn("F2", out)
        self.assertEqual((git(repo, "rev-parse", "main"), self.status(repo, "F2")), (before, "planned"))
        self.assertEqual(self.record(repo, "F2")["status"], "held")
        code, out = self.run_land(repo, "--reprove")
        self.assertEqual(code, 1, out)
        self.assertIn("already ran", out)

    def test_reprove_of_one_planned_row_proves_only_by_its_run_and_never_makes_it_held(self):
        repo = self.make_repo()
        code, out = self.run_land(repo, "--reprove", "--fn", "F2", "--evidence", "review.md")
        self.assertEqual(code, 1, out)  # main has no mul: F2's proof test fails
        self.assertIn("F2 held", out)
        with open(os.path.join(repo, ".overhaul", "state.json"), encoding="utf-8") as f:
            self.assertNotIn("F2", json.load(f)["functions"])  # refused: no record made, never `held`
        git(repo, "merge", "-q", "--no-edit", "fn/F2")
        code, out = self.run_land(repo, "--reprove", "--fn", "F2", "--evidence", "review.md")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "reprove: proven F2 (evidence review.md)")
        self.assertEqual(self.status(repo, "F2"), "proven")

    def polish_branch(self, repo, name, files):
        git(repo, "checkout", "-q", "-b", f"fn/{name}", "main")
        write(repo, files)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"polish {name}")
        git(repo, "checkout", "-q", "main")

    def test_a_polish_runs_the_held_rows_refusing_a_break_and_proving_a_pass(self):  # judge4 P3-1
        repo = self.make_repo({"notes/extra.txt": "x\n"})
        self.assertEqual(self.run_land(repo, "--fn", "F2")[0], 0)
        self.assertEqual(self.record(repo, "F2")["status"], "held")
        self.polish_branch(repo, "P1", {"toy.py": toy()})  # drops mul: breaks held F2's proof test
        before = git(repo, "rev-parse", "main")
        code, out = self.run_land(repo, "--fn", "P1", "--polish")
        self.assertEqual(code, 1, out)
        self.assertIn("regression: held F2 tests/acceptance/test_mul.py::test_mul fails", out)
        self.assertEqual((git(repo, "rev-parse", "main"), self.record(repo, "F2")["status"]), (before, "held"))
        self.polish_branch(repo, "P2", {"toy.py": toy(mul="a * b", extra="# tidy\n")})  # no judge change
        code, out = self.run_land(repo, "--fn", "P2", "--polish")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "polish P2: regenerate INDEX; proven F2")
        self.assertEqual((self.status(repo, "F2"), self.record(repo, "F2")["status"]), ("proven", "proven"))

    def test_the_index_writer_judges_an_index_path_derived_or_hand_edited(self):  # N38: judge_report's writer
        arch = "# Architecture\n\n## Module toy\n\nPaths: toy.py\n"
        repo = self.make_repo({"spec/ARCHITECTURE.md": arch})
        git(repo, "checkout", "-q", "fn/F2")
        index_api.write(repo, {"toy": ["toy.py"]})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "build F2: regenerate INDEX")
        git(repo, "checkout", "-q", "main")
        bar = land.judge_gate(repo, git(repo, "rev-parse", "main"), git(repo, "rev-parse", "fn/F2"), "fn/F2",
                              "spec/FUNCTIONS.md", land.parse_functions(FUNCTIONS), [], "F2")
        self.assertEqual(bar, frozenset())  # every index path equals the writer's generation: DERIVED_INDEX
        git(repo, "checkout", "-q", "fn/F2")
        write(repo, {"spec/INDEX.md": "# INDEX\nhand edited\n"})
        git(repo, "commit", "-q", "-am", "build F2: edit INDEX by hand")
        git(repo, "checkout", "-q", "main")
        bar = land.judge_gate(repo, git(repo, "rev-parse", "main"), git(repo, "rev-parse", "fn/F2"), "fn/F2",
                              "spec/FUNCTIONS.md", land.parse_functions(FUNCTIONS), [], "F2")
        self.assertIn("spec/INDEX.md", bar)  # one hand-edited line: every index path is OTHER

    def test_a_helper_beside_the_acceptance_lands_held_not_refused(self):
        repo = self.make_repo({"tests/acceptance/helper.py": "X = 1\n"})
        code, out = self.run_land(repo, "--fn", "F2")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.record(repo, "F2")["status"], "held")

    def test_a_functions_edit_and_a_proof_test_change_refuse(self):
        repo = self.make_repo({"spec/FUNCTIONS.md": FUNCTIONS.replace("| planned |", "| proven |")})
        before = git(repo, "rev-parse", "main")
        code, out = self.run_land(repo, "--fn", "F2")
        self.assertEqual((code, out), (1, "fn/F2 edits spec/FUNCTIONS.md"))
        self.assertEqual(git(repo, "rev-parse", "main"), before)
        repo = self.make_repo({"tests/acceptance/test_mul.py": ACCEPTANCE.format(op="mul", want=7)})
        code, out = self.run_land(repo, "--fn", "F2")
        self.assertEqual(code, 1, out)
        self.assertIn("changes proof tests: tests/acceptance/test_mul.py::test_mul", out)

    def test_advance_marks_its_own_update_of_main(self):
        repo = self.make_repo()
        write(repo, {".git/hooks/reference-transaction": MARKER})
        os.chmod(os.path.join(repo, ".git/hooks/reference-transaction"), 0o755)
        self.assertEqual(self.run_land(repo, "--fn", "F2")[0], 0)
        with open(os.path.join(repo, ".git", "land-marker.log"), encoding="utf-8") as f:
            self.assertIn(git(repo, "rev-parse", "main"), f.read().split())

    def test_commit_status_is_gone_and_set_status_needs_a_status(self):
        self.assertFalse(hasattr(land, "commit_status"))
        self.assertIs(inspect.signature(land.set_status).parameters["status"].default, inspect.Parameter.empty)


class TagsLandTest(unittest.TestCase):
    """TG8a: land.py regenerates through index_api.regenerate, so the tag gate holds an untagged new fn; and it runs
    switch_ratchet (TG4's seam) on every land, whatever the switches say."""
    make_repo = GateTest.make_repo
    TIMES = "\n\ndef times(a, b):\n    return a * b\n"

    def tagged_repo(self):
        repo = self.make_repo({"toy.py": toy(mul="a * b", extra=self.TIMES)})
        write(repo, {"spec/ARCHITECTURE.md": "# Architecture\n\n## Module toy\n\nPaths: toy.py\n",
                     "overhaul.toml": TOML + '[tags]\ngate = "on"\n',
                     "spec/tags/fake.jsonl": '{"id": "skill:toy.py:main"}\n'})  # main's items already tagged
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "plan: index and tag toy.py, tag gate on")
        return repo

    def test_an_untagged_new_fn_is_held_then_tagged_and_landed(self):
        repo = self.tagged_repo()
        before = git(repo, "rev-parse", "main")
        with mock.patch.object(index_api, "tagging", lambda: FakeTagging(tags=False)):
            with self.assertRaises(land.LandFail) as e:
                land.land(repo, "F2", "main", 120)
        self.assertIn("skill:toy.py:times", str(e.exception))
        self.assertEqual(land.why_fields(e.exception), {"rule": "tags-gate", "inputs": ["skill:toy.py:times"]})
        self.assertEqual(git(repo, "rev-parse", "main"), before)
        with mock.patch.object(index_api, "tagging", lambda: FakeTagging()):
            land.land(repo, "F2", "main", 120)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven")
        self.assertIn('"skill:toy.py:times"', git(repo, "show", "main:spec/tags/fake.jsonl"))
        self.assertIn("spec/tags/fake.jsonl", git(repo, "diff", "--name-only", "main~1", "main"))

    def test_land_runs_switch_ratchet_with_every_switch_off(self):
        repo = self.make_repo()
        main, fn = git(repo, "rev-parse", "main"), git(repo, "rev-parse", "fn/F2")
        ratchet = mock.Mock(return_value="")
        with mock.patch.object(land, "switch_ratchet", ratchet):
            land.land(repo, "F2", "main", 120)
        ratchet.assert_called_once_with(repo, main, fn)
        self.assertEqual(git(repo, "log", "-1", "--format=%s", "main"), "land F2: proven")

    def test_land_refuses_an_on_to_off_flip(self):
        repo = self.make_repo()
        before = git(repo, "rev-parse", "main")
        why = "switch_ratchet: [tags] gate on -> off with no notes/rulings switch-off line"
        with mock.patch.object(land, "switch_ratchet", mock.Mock(return_value=why)):
            with self.assertRaises(land.LandFail) as e:
                land.land(repo, "F2", "main", 120)
        self.assertEqual(str(e.exception), why)
        self.assertEqual(git(repo, "rev-parse", "main"), before)


def proven_writes(path):
    """`<x>["status"] = <proven>`, `status=<proven>` and `{"status": <proven>}` outside apply_outcome, where
    <proven> is the literal "proven" or a name or attribute PROVEN: (line, function) each."""
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))

    def proven(v):
        return (isinstance(v, ast.Constant) and v.value == "proven") or \
            (isinstance(v, ast.Name) and v.id == "PROVEN") or (isinstance(v, ast.Attribute) and v.attr == "PROVEN")

    def status(k):
        return isinstance(k, ast.Constant) and k.value == "status"

    out = []

    def walk(node, fn):
        fn = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
        hit = (isinstance(node, ast.Assign) and proven(node.value) and any(
            isinstance(t, ast.Subscript) and status(t.slice) for t in node.targets)) or \
            (isinstance(node, ast.Call) and any(k.arg == "status" and proven(k.value) for k in node.keywords)) or \
            (isinstance(node, ast.Dict) and any(status(k) and proven(v) for k, v in zip(node.keys, node.values)))
        if hit and fn != "apply_outcome":
            out.append((node.lineno, fn))
        for child in ast.iter_child_nodes(node):
            walk(child, fn)
    walk(tree, "")
    return out


class OneWriterTest(unittest.TestCase):
    """judge-files J1 (the fix-10 ruling, judge5 P3-1): `proven` reaches state.json only through apply_outcome, which
    takes a LandOutcome; HeldWhy (anchors.py) is the one StrEnum with an INPUTS member (N26)."""

    def test_no_proven_status_write_outside_apply_outcome(self):
        for name in ("land.py", "drive.py"):
            with self.subTest(name=name):
                self.assertEqual(proven_writes(os.path.join(SCRIPTS, name)), [])

    def test_no_second_strenum_with_an_inputs_member(self):
        hits = []
        for path in sorted(pathlib.Path(SCRIPTS).glob("*.py")):
            if path.name == "anchors.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef) and any(getattr(b, "id", getattr(b, "attr", "")) == "StrEnum"
                                                          for b in node.bases) and any(
                        isinstance(s, ast.Assign) and any(getattr(t, "id", "") == "INPUTS" for t in s.targets)
                        for s in node.body):
                    hits.append(f"{path.name}:{node.lineno} {node.name}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
