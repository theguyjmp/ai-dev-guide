"""body_check.py: contracts add no logic; stubs, trivial bodies, wiring, owned and moved bodies pass; logic fails;
another language fails closed.

  py -3 tests/test_body_check.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import body_check  # noqa: E402

BASE = "def old(x):\n    total = 0\n    for i in x:\n        total += i\n    return total\n"
STUBS = '''"""m"""
from x import y


class Unit:
    """t"""

    def get(self):
        return self.name


def a(v: int) -> int:
    """doc"""
    raise NotImplementedError


def b():
    not_built("F02")


def c(v):
    return y(v, 1)


def moved(x):
    total = 0
    for i in x:
        total += i
    return total


# plan-test: F03::test_f03_live
def live(x):
    return [i for i in x if i]


if __name__ == "__main__":
    a(1)
'''


def git(d, *args):
    subprocess.run(["git", "-C", str(d), *args], check=True, capture_output=True)


class BodyCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "old.py").write_text(BASE)
        self.commit("base")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, msg):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_stubs_wiring_owned_moved_pass(self):
        self.write("src/new.py", STUBS)
        self.write("tests/test_live.py", "def test_f03_live():\n    pass\n")
        self.commit("contracts")
        findings, counts, unsupported = body_check.check(self.repo, "HEAD~1")
        self.assertEqual((findings, unsupported), ([], []))
        self.assertEqual(counts, {"stub": 2, "trivial": 1, "wiring": 1, "moved": 1, "owned": 1})

    def test_a_registration_built_of_plain_records_is_wiring(self):
        self.write("src/cmd.py", "def register(sub):\n    command.register_command(sub, command.Command(\"week\", "
                                 "\"the ISO week\", (command.Arg(\"date\", \"ISO date\", str),), run))\n\n\n"
                                 "def bad(sub):\n    command.register_command(sub, command.Command(\"w\" + x))\n")
        self.commit("registration")
        findings, counts, _ = body_check.check(self.repo, "HEAD~1")
        self.assertEqual(counts, {"wiring": 1})
        self.assertEqual([n for _, _, n, _ in findings], ["bad"])

    def test_logic_is_a_finding(self):
        self.write("src/new.py", "def f(x):\n    if x:\n        return 1\n    return 2\n\n\nfor i in range(3):\n"
                                 "    pass\n")
        self.commit("logic")
        findings, _, _ = body_check.check(self.repo, "HEAD~1")
        self.assertEqual([(f, line, n) for f, line, n, _ in findings], [("src/new.py", 7, "<module>"),
                                                                       ("src/new.py", 1, "f")])
        self.assertIn("branch", findings[1][3])

    def test_owner_pointer_needs_a_real_test(self):
        self.write("src/new.py", "# plan-test: F03::test_missing\ndef live(x):\n    return [i for i in x if i]\n")
        self.commit("pointer")
        findings, _, _ = body_check.check(self.repo, "HEAD~1")
        self.assertEqual(len(findings), 1)

    def test_unchanged_body_is_not_judged(self):
        self.write("src/old.py", BASE + "\n\ndef s():\n    raise NotImplementedError\n")
        self.commit("add stub")
        self.assertEqual(body_check.check(self.repo, "HEAD~1")[:2], ([], {"stub": 1}))

    def test_other_language_fails_closed(self):
        self.write("src/lib.rs", "fn f() { loop {} }\n")
        self.commit("rust")
        self.assertEqual(body_check.main(["--repo", str(self.repo), "--base", "HEAD~1"]), 2)


if __name__ == "__main__":
    unittest.main()
