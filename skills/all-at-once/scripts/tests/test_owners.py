"""owners.py: the combined tree holds each file at its final owner's tip; a silent revert, a shared file with no last
owner and a missing predecessor are each named with their rows.

  py -3 tests/test_owners.py
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import owners  # noqa: E402

HEAD = "# Functions\n\n| id | phase | module | deps | entry | acceptance | files | status |\n" \
       "|----|-------|--------|------|-------|------------|-------|--------|\n"
FILES = {"F1": "src/a.py", "F2": "src/a.py, src/b.py", "F3": "src/c.py", "F4": "src/moved.py"}
SPEC = HEAD + "".join(f"| {r} | 1 | a | - | `a {r}` | tests/acceptance/test_{r}.py::t | {f} | planned |\n" for r, f in FILES.items())
STUB = "def f():\n    raise NotBuilt\n"


class Owners(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "contracts")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
            self.git("config", k, v)
        self.commit("contracts", {"spec/FUNCTIONS.md": SPEC, "src/a.py": STUB, "src/b.py": STUB, "src/c.py": STUB})
        self.start("F1", "contracts")
        self.commit("row/F1", {"src/a.py": "def f():\n    return 1\n"})
        self.start("F2", "row/F1")
        self.commit("row/F2", {"src/a.py": "def f():\n    return 1\n\n\ndef g():\n    return 2\n", "src/b.py": "def f():\n    return 3\n"})
        self.start("F3", "row/F1")
        self.commit("row/F3", {"src/c.py": "def f():\n    return 4\n"})

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True, text=True).stdout.strip()

    def start(self, row, at):
        self.git("branch", "-f", f"row/{row}", at)

    def commit(self, ref, files):
        if self.git("branch", "--show-current") != ref:
            self.git("checkout", "-q", ref)
        for p, text in files.items():
            (self.repo / p).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / p).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", f"work on {ref}")

    def combine(self):
        self.git("checkout", "-q", "-B", "combined", "contracts")
        for r in ("F1", "F2", "F3"):
            self.git("merge", "-q", "--no-ff", "--no-edit", f"row/{r}")

    def check(self, *more):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = owners.main(["--repo", str(self.repo), "--base", "contracts", *more])
        return code, out.getvalue().strip()

    def test_a_chain_combines_at_its_last_owner(self):
        self.combine()
        self.assertEqual(self.check(), (0, "OK"))
        self.assertEqual(self.check("--combined", "combined"), (0, "OK"))

    def test_a_revert_git_merges_without_a_conflict_is_named(self):
        self.start("F2", "row/F1")
        self.commit("row/F2", {"src/b.py": "def f():\n    return 3\n"})
        self.commit("row/F3", {"src/a.py": STUB})  # a hand merge that kept the stub in another row's file
        self.combine()
        code, out = self.check("--combined", "combined")
        self.assertEqual(code, 1)
        self.assertIn("src/a.py: not its final owner F2's copy", out)

    def test_wiring_in_a_file_only_another_row_lists_is_named_once_with_its_rows(self):
        wired = "def f():\n    fresh()\n    return 4\n"
        self.commit("row/F1", {"src/c.py": wired})
        self.start("F2", "row/F1")
        self.commit("row/F2", {"src/b.py": "def f():\n    return 3\n"})
        code, out = self.check()
        self.assertEqual((code, out), (1, "src/c.py: F1, F2 hold 1 code lines its final owner F3 never held, first `fresh()`"))
        self.commit("row/F3", {"src/c.py": wired})
        self.commit("row/F3", {"src/c.py": "def f():\n    return 5\n"})  # taken and replaced: the others' copy is an older one
        self.assertEqual(self.check(), (0, "OK"))

    def test_two_tips_on_no_one_line_have_no_final_owner(self):
        self.start("F2", "contracts")
        self.commit("row/F2", {"src/a.py": "def g():\n    return 2\n"})
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("src/a.py: F1, F2 each changed it", out)

    def test_move_rows_are_left_out_and_an_unreadable_table_exits_2(self):
        self.start("F4", "contracts")
        self.assertNotIn("src/moved.py", owners.listed(self.repo, "contracts", {"F4"}))
        self.assertEqual(self.check("--moves", "F4")[0], 0)
        self.assertEqual(owners.main(["--repo", str(self.repo), "--base", "no-such-ref"]), 2)


if __name__ == "__main__":
    unittest.main()
