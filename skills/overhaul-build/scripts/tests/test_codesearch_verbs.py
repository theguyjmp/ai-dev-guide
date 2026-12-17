"""The server's verb half (agent-tools.md AT5, function-tags.md 8h): codesearch.py lists every VERBS row as a tool and
runs a call as its owner's argv, shell=False, in the server-built environment and the policy's checkout, from the
installed owner; `grep` runs in a child of the installed codesearch.py killed at its budget. Owners not yet built
(T7's note, TG13p's policy loader) are faked here. Run from the scripts dir:
  py -3 -m unittest tests.test_codesearch_verbs
"""
import json
import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import codesearch as cs  # noqa: E402
import tracelog  # noqa: E402
import verbs  # noqa: E402
from verbs import Kind, Param, Refusal, Verb  # noqa: E402
from tests.test_verbs import FakePolicy  # noqa: E402

# A fake owner: its argv runs a one-line Python child; `note` appends one line to the policy's trace (T7's stand-in).
OWNER = '''
import sys
from verbs import Command

def argv(verb, args, policy):
    if verb == "env":
        return Command((sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"), {"OWN": "1"})
    if verb == "where":
        return Command((sys.executable, "-c", "import os; print(os.getcwd())"))
    if verb == "big":
        return Command((sys.executable, "-c", "print('x' * 5000)"))
    if verb == "note":
        code = "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + chr(10))"
        return Command((sys.executable, "-c", code, str(policy.trace) + ".notes", args["text"]))
    return Command((sys.executable, "-c", "print('install')"))
'''
ROLES = frozenset({verbs.H_BUILDER})


def fake(name: str, *params: Param, budget: int = 30) -> Verb:
    return Verb(name, "AT5", params, "fakeowner:argv", ROLES, "test-step", budget)


TABLE = {v.name: v for v in (fake("env"), fake("where", Param("repo", Kind.REPO_KEY)), fake("big"),
                             fake("which"), fake("note", Param("text", Kind.TEXT, True)))}


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.install = root / "install"
        self.install.mkdir()
        (self.install / "fakeowner.py").write_text(OWNER, encoding="utf-8")
        self.policy = FakePolicy(root)
        for repo in self.policy.repos:
            (root / repo / "src").mkdir(parents=True)
        sys.modules.pop("fakeowner", None)

    def tearDown(self):
        sys.modules.pop("fakeowner", None)
        self.tmp.cleanup()

    def call(self, name: str, args: dict, table=TABLE, **kw) -> cs.Result:
        return cs.call(name, {"policy": "/fake/record.json", **args}, load_policy=lambda _p: self.policy,
                       install=self.install, table=table, **kw)

    def refuses(self) -> list:
        if not self.policy.trace.is_file():
            return []
        return [e for e in tracelog.read(self.policy.trace).events if e.kind is tracelog.Kind.REFUSE]

    def test_every_verb_is_a_tool(self):
        tools = {t["name"]: t for t in cs.tool_entries()}
        self.assertEqual(sorted(tools), sorted(v.name for v in verbs.VERBS))
        grep = tools["grep"]["inputSchema"]
        self.assertEqual(grep["required"], ["pattern", "files"])
        self.assertEqual(grep["properties"]["files"], {"type": "array", "items": {"type": "string"}, "minItems": 1})
        self.assertEqual(tools["rebase"]["inputSchema"]["properties"]["action"]["enum"], ["start", "continue", "abort"])
        self.assertIn("policy", grep["properties"])  # filled by the hook through updatedInput

    def test_a_call_with_no_policy_refuses(self):
        r = cs.call("status", {}, load_policy=lambda _p: self.policy, install=self.install)
        self.assertIn("unfenced: run the CLI", str(r.refusal))

    def test_a_refused_call_runs_nothing_and_is_traced_once(self):
        r = self.call("note", {"text": "a\x1b"})
        self.assertIsInstance(r.refusal, Refusal)
        self.assertIsNone(r.code)
        self.assertEqual([(e.rule, e.step) for e in self.refuses()], [("verbs:note", "test-step")])

    def test_a_builder_note_through_the_face_reaches_the_trace_once(self):  # T7's owner faked: one line, one call
        r = self.call("note", {"text": "AT5 --policy /x started"})
        self.assertEqual(r.code, 0, r.out)
        lines = Path(str(self.policy.trace) + ".notes").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["AT5 --policy /x started"])

    def test_the_childs_environment_holds_no_caller_variable(self):
        os.environ["AT5_CALLER_SECRET"] = "leak"
        try:
            env = json.loads(self.call("env", {}).out)
        finally:
            del os.environ["AT5_CALLER_SECRET"]
        self.assertNotIn("AT5_CALLER_SECRET", env)
        self.assertEqual(env["OWN"], "1")
        self.assertIn("PATH", env)
        self.assertFalse([k for k in env if k.startswith("PYTHON")])

    def test_the_working_dir_is_the_policys_checkout(self):
        self.assertEqual(Path(self.call("where", {}).out.strip()), self.policy.checkout("skill"))
        self.assertEqual(Path(self.call("where", {"repo": "harness"}).out.strip()), self.policy.checkout("harness"))

    def test_an_owner_runs_from_the_install_folder_never_a_clone(self):
        clone = Path(self.tmp.name) / "skill"
        (clone / "fakeowner.py").write_text(OWNER.replace("'install'", "'clone'"), encoding="utf-8")
        old = os.getcwd()
        os.chdir(clone)
        try:
            self.assertEqual(self.call("which", {}).out.strip(), "install")
        finally:
            os.chdir(old)
        sys.modules.pop("fakeowner", None)
        sys.path.insert(0, str(clone))
        try:
            __import__("fakeowner")  # a clone's copy already loaded: refused, never run
            self.assertIn("not the install", str(self.call("which", {}).refusal))
        finally:
            sys.path.remove(str(clone))

    def test_an_owner_not_installed_refuses_naming_it(self):
        r = self.call("x", {}, table={"x": replace(fake("x"), argv="nosuchowner:argv")})
        self.assertIn("nosuchowner", str(r.refusal))

    def test_output_is_cut_at_out_bytes_and_the_cut_is_named(self):
        r = self.call("big", {}, out_bytes=1000)
        self.assertTrue(r.out.startswith("x" * 1000))
        self.assertIn("cut at 1000 of 5001 bytes", r.out)


class Grep(unittest.TestCase):
    """The real grep verb through the real installed codesearch.py, with the fake policy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.policy = FakePolicy(Path(self.tmp.name))
        self.src = self.policy.checkout("skill") / "src"
        self.src.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def grep(self, pattern: str, files: list, table=None) -> cs.Result:
        return cs.call("grep", {"policy": "/fake", "pattern": pattern, "files": files},
                       load_policy=lambda _p: self.policy, table=table or verbs.BY_NAME)

    def test_a_text_option_reaches_the_child_as_one_value(self):
        (self.src / "a.py").write_text("x = 1\nrun('--policy /x')\n", encoding="utf-8")
        r = self.grep("--policy /x", ["src/a.py"])
        self.assertEqual(r.code, 0, r.out)
        self.assertEqual(json.loads(r.out)["matches"], [{"path": "src/a.py", "line": 2, "text": "run('--policy /x')"}])

    def test_a_bad_regex_or_missing_file_is_a_refusal_line(self):
        (self.src / "a.py").write_text("x\n", encoding="utf-8")
        self.assertIn("bad regex", self.grep("(", ["src/a.py"]).out)
        self.assertIn("no file src/b.py", self.grep("x", ["src/b.py"]).out)

    def test_a_catastrophic_regex_returns_at_its_budget(self):
        (self.src / "a.py").write_text("a" * 40 + "!\n", encoding="utf-8")
        table = {"grep": replace(verbs.BY_NAME["grep"], budget_secs=2)}
        began = time.monotonic()
        r = self.grep("^(a+)+$", ["src/a.py"], table=table)
        self.assertLess(time.monotonic() - began, 10)
        self.assertTrue(r.timed_out)
        self.assertIn("TIMEOUT grep after 2 s", r.out)


if __name__ == "__main__":
    unittest.main()
