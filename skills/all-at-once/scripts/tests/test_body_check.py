"""body_check.py: contracts add no logic; stubs, trivial bodies, wiring, owned and moved bodies pass; logic fails;
another language fails closed. A stub is the only placeholder: a row's waits name real ones, none is left at the end.

  py -3 tests/test_body_check.py
"""
import contextlib
import io
import json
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


class RepoCase(unittest.TestCase):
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


class BodyCheck(RepoCase):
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


TABLE = """# FUNCTIONS

| id | function | files | acceptance | status |
|---|---|---|---|---|
| F01 | add | src/add.py | test_f01_adds | planned |
| F02 | parse | src/parse.py | test_f02_parses | planned |
"""
ADD = "from parse import parse\n\n\ndef add(a, b):\n    return parse(a) + parse(b)\n"
STUB = "def {0}(*a):\n    raise NotImplementedError\n"
WAIT = {"row": "F02", "file": "src/parse.py", "symbol": "parse", "tests": ["test_f01_adds"]}


class Placeholders(RepoCase):
    def setUp(self):
        super().setUp()
        self.write("spec/FUNCTIONS.md", TABLE)
        self.write("src/add.py", STUB.format("add"))
        self.write("src/parse.py", STUB.format("parse"))
        self.commit("contracts")
        git(self.repo, "tag", "contracts")

    def code_f01(self, *waits, body=ADD):
        self.write("src/add.py", body)
        self.write(".waits/F01.json", json.dumps({"waits": list(waits)}))
        self.commit("F01")

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = body_check.main(["--repo", str(self.repo), *args])
        return code, out.getvalue()

    def hand_back(self):
        return self.run_main("--base", "contracts", "--row", "F01")

    def test_a_row_coded_against_a_real_stub_hands_back(self):
        self.code_f01(WAIT)
        code, out = self.hand_back()
        self.assertEqual(code, 0, out)
        self.assertIn("WAIT F01 on F02 src/parse.py::parse: test_f01_adds", out)

    def test_an_own_stub_left_is_refused(self):
        self.code_f01(WAIT, body=STUB.format("add"))
        self.assertEqual(self.hand_back()[0], 1)
        self.assertIn("own stub", self.hand_back()[1])

    def test_a_wait_on_no_stub_the_wrong_owner_or_a_foreign_test_is_refused(self):
        for bad, why in (({"symbol": "nope"}, "no such stub"), ({"row": "F01"}, "that stub is F02's"),
                         ({"tests": ["test_f02_parses"]}, "not an acceptance test of F01")):
            self.code_f01(WAIT | bad)
            code, out = self.hand_back()
            self.assertEqual(code, 1)
            self.assertIn(why, out)

    def test_a_malformed_waits_file_fails_closed(self):
        for bad in ({"tests": []}, {"extra": 1}, {"row": 3}):
            self.code_f01(WAIT | bad)
            self.assertEqual(self.hand_back()[0], 1)
            self.assertEqual(self.run_main("--left")[0], 1)

    def test_a_stub_left_after_the_combine_fails_and_holds_its_waiters_tests(self):
        self.code_f01(WAIT)
        code, out = self.run_main("--left")
        self.assertEqual(code, 1)
        self.assertIn("STUB src/parse.py:1 parse (F02)", out)
        self.assertIn("OPEN F01 on F02", out)
        self.assertNotIn("RERUN", out)

    def test_the_owners_body_resolves_the_wait_with_no_caller_edit(self):
        self.code_f01(WAIT)
        self.write("src/parse.py", "def parse(a):\n    return int(a)\n")
        self.commit("F02")
        code, out = self.run_main("--left")
        self.assertEqual(code, 0, out)
        self.assertIn("RESOLVED F01 on F02", out)
        self.assertIn("RERUN test_f01_adds", out)

    def test_a_refusal_naming_its_row_and_one_inside_a_body_are_stubs_an_abstract_method_is_not(self):
        self.write("src/more.py", "from abc import abstractmethod\n\n\ndef half(x):\n    if x:\n        return 1\n"
                                  "    raise not_built(\"F02 half\")\n\n\nclass B:\n    @abstractmethod\n"
                                  "    def m(self):\n        raise NotImplementedError\n")
        self.commit("more")
        got = [(s.symbol, s.owners) for s in body_check.stubs(self.repo)[0] if s.file == "src/more.py"]
        self.assertEqual(got, [("half", ("F02",))])

    def test_another_language_fails_closed_here_too(self):
        self.write("src/lib.rs", "fn f() {}\n")
        self.commit("rust")
        self.assertEqual(self.run_main("--left")[0], 2)


if __name__ == "__main__":
    unittest.main()
