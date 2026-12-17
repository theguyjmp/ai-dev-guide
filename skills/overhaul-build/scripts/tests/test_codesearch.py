"""codesearch.py: the agents' one search tool, a stdio MCP server whose find, show and callers call into index_api
(function-tags plan 8a, row TG12). Each repo is read at its ref through git, never its working tree."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codesearch  # noqa: E402
import index_api  # noqa: E402

ARCH = """# Architecture

## Module zeta
Paths: zeta/
Depends on: -

## Module beta
Paths: beta/
Depends on: zeta
"""

CORE = '''"""The fixture's core module."""


def before():
    """The item above helper: show never returns it."""
    return 0


def helper(x):
    """Double x."""
    return x * 2


def z_user(n):
    """Calls helper from its own module."""
    return helper(n) + 1


class Shape:
    """A shape with an area."""

    def area(self):
        """Its area."""
        secret = helper(3)
        return secret


def after():
    """The item below helper: show never returns it."""
    return 1
'''

SKILL = {
    "spec/ARCHITECTURE.md": ARCH,
    "zeta/core.py": CORE,
    "beta/b.py": '"""Another module."""\nfrom zeta.core import helper\n\n\ndef b_user():\n    """Calls helper '
                 'across modules."""\n    return helper(4)\n',
    "web/app.js": "export function draw(x) {\n  return x;\n}\n",
}
HARNESS = {
    "spec/ARCHITECTURE.md": "# Architecture\n\n## Module tools\nPaths: tools/\nDepends on: -\n",
    "tools/run.py": '"""Harness tools."""\n\n\ndef run_all():\n    """Calls the skill\'s helper."""\n    return '
                    'helper(1)\n\n\ndef unrelated():\n    """Calls nothing of the skill."""\n    return 2\n',
}


def make_repo(root, files):
    root.mkdir(parents=True)
    for p, text in files.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(text, encoding="utf-8", newline="\n")
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "t"], ["config", "user.email", "t@e.x"],
                 ["config", "commit.gpgsign", "false"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return str(root)


class FakeFind:
    """TG7's per-repo find, faked: one hit per repo it is asked about, scored by the order repos are served."""

    def __init__(self):
        self.asked = []

    def __call__(self, repo, words, top):
        self.asked.append(repo.key)
        return [{"id": f"{repo.key}:x.py:hit", "score": 1.0 + len(self.asked), "matched": [{"word": words}]}]


class Server(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.skill = codesearch.Repo("skill", make_repo(base / "s", SKILL), "main")
        self.harness = codesearch.Repo("harness", make_repo(base / "h", HARNESS), "main")
        self.events, self.finder = [], FakeFind()
        self.server = codesearch.Server([self.skill, self.harness], self.finder,
                                        lambda kind, data: self.events.append((kind, data)))

    def rpc(self, method, params=None, rid=1):
        return self.server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})

    def tool(self, name, **args):
        out = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        return out.get("isError", False), json.loads(out["content"][0]["text"])

    def test_the_server_lists_three_tools(self):
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]["serverInfo"]["name"],
                         "codesearch")
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = self.rpc("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["find", "show", "callers"])
        self.assertTrue(all(t["inputSchema"]["type"] == "object" for t in tools))
        self.assertEqual(self.rpc("nope")["error"]["code"], -32601)

    def test_show_never_leaves_the_span(self):
        err, out = self.tool("show", item_id="skill:zeta/core.py:helper")
        self.assertFalse(err, out)
        self.assertEqual(out["span"], 'def helper(x):\n    """Double x."""\n    return x * 2')
        self.assertEqual((out["id"], out["line"], out["kind"], out["doc"]),
                         ("skill:zeta/core.py:helper", 9, "fn", "Double x."))
        self.assertEqual(out["signature"], "pub fn helper(x)")
        self.assertNotIn("before", out["span"])
        self.assertNotIn("z_user", out["span"])
        self.assertEqual(set(out), {"id", "path", "line", "kind", "signature", "doc", "span"})  # never the file

    def test_a_class_shows_no_member_body(self):
        err, out = self.tool("show", item_id="skill:zeta/core.py:Shape")
        self.assertFalse(err, out)
        self.assertIn("class Shape:", out["span"])
        self.assertIn("def area(self):", out["span"])
        self.assertNotIn("secret", out["span"])
        self.assertNotIn('"""Its area."""', out["span"])

    def test_an_unknown_id_errors_naming_find(self):
        for bad in ("skill:zeta/core.py:nothing", "skill:zeta/gone.py:helper", "not an id", "project:a.py:x"):
            err, out = self.tool("show", item_id=bad)
            self.assertTrue(err, bad)
            self.assertIn("find", out["error"], bad)
        err, out = self.tool("callers", item_id="skill:zeta/core.py:nothing")
        self.assertTrue(err)
        self.assertIn("find", out["error"])

    def test_callers_lists_same_module_first_then_the_repo_then_a_second_repo(self):
        err, out = self.tool("callers", item_id="skill:zeta/core.py:helper")
        self.assertFalse(err, out)
        self.assertEqual([c["id"] for c in out], ["skill:zeta/core.py:z_user", "skill:zeta/core.py:Shape::area",
                                                  "skill:beta/b.py:b_user", "harness:tools/run.py:run_all"])
        self.assertTrue(all(c["via"] == "name" for c in out))
        self.assertEqual(out[2]["line"], 5)
        err, only = self.tool("callers", item_id="skill:zeta/core.py:helper", repos=["harness"])
        self.assertEqual([c["id"] for c in only], ["harness:tools/run.py:run_all"])

    def test_callers_are_built_once_per_tree_sha_into_the_cache_file(self):
        self.tool("callers", item_id="skill:zeta/core.py:helper")
        cache = Path(self.skill.git_dir) / ".overhaul" / "callers.json"
        saved = json.loads(cache.read_text(encoding="utf-8"))
        self.assertEqual(saved["tree"], self.skill.tree())
        self.assertIn("skill:beta/b.py:b_user", [c["id"] for c in saved["names"]["helper"]])

    def test_a_js_id_returns_unsupported(self):
        err, out = self.tool("callers", item_id="skill:web/app.js:draw")
        self.assertTrue(err)
        self.assertIn("unsupported", out["error"])

    def test_find_with_repos_returns_only_those_repos(self):
        err, out = self.tool("find", words="double a number", repos=["harness"])
        self.assertFalse(err, out)
        self.assertEqual(self.finder.asked, ["harness"])
        self.assertEqual([h["id"] for h in out], ["harness:x.py:hit"])
        err, both = self.tool("find", words="double", top=5)
        self.assertEqual([h["id"].split(":")[0] for h in both], ["harness", "skill"])  # best score first
        err, out = self.tool("find", words="double", repos=["project"])
        self.assertTrue(err)
        self.assertIn("project", out["error"])

    def test_show_of_another_repos_id_works(self):
        err, out = self.tool("show", item_id="harness:tools/run.py:run_all")
        self.assertFalse(err, out)
        self.assertIn("return helper(1)", out["span"])
        self.assertNotIn("unrelated", out["span"])

    def test_the_server_reads_the_ref_never_the_working_tree(self):
        Path(self.skill.git_dir, "zeta", "core.py").write_text("def helper():\n    pass\n", encoding="utf-8")
        err, out = self.tool("show", item_id="skill:zeta/core.py:helper")
        self.assertEqual(out["line"], 9)

    def test_every_call_emits_a_search_event(self):
        self.tool("show", item_id="skill:zeta/core.py:helper")
        self.tool("show", item_id="skill:zeta/core.py:nothing")
        self.assertEqual([k for k, _ in self.events], ["search", "search"])
        self.assertEqual(self.events[0][1]["tool"], "show")
        self.assertIn("error", self.events[1][1])

    def test_bad_arguments_are_refused_by_name(self):
        for name, args in (("find", {"words": ""}), ("find", {"words": "x", "top": 0}), ("show", {}),
                           ("callers", {"item_id": "skill:zeta/core.py:helper", "repos": "skill"})):
            err, out = self.tool(name, **args)
            self.assertTrue(err, (name, args))
            self.assertIn("error", out)
        self.assertTrue(self.rpc("tools/call", {"name": "grep", "arguments": {}})["result"]["isError"])


class RepoArg(unittest.TestCase):
    def test_a_repo_argument_reads_back_and_a_bad_one_refuses(self):
        r = codesearch.Repo.parse("skill=/tmp/x@harness-next")
        self.assertEqual((r.key, r.git_dir, r.ref, r.fetch), ("skill", "/tmp/x", "harness-next", False))
        for bad in ("skill", "skill=/tmp/x", "=/tmp/x@main", "a:b=/x@main"):
            with self.assertRaises(codesearch.ArgError, msg=bad):
                codesearch.Repo.parse(bad)


class IndexShow(unittest.TestCase):
    def test_show_and_callers_live_in_index_api(self):
        read = {"zeta/core.py": CORE}.__getitem__
        out = index_api.show("skill", read, index_api.ItemId.parse("skill:zeta/core.py:Shape::area"))
        self.assertEqual(out["span"].splitlines()[0], "    def area(self):")
        with self.assertRaises(index_api.UnknownItem) as e:
            index_api.show("skill", read, index_api.ItemId.parse("skill:zeta/core.py:area"))
        self.assertIn("find", str(e.exception))


if __name__ == "__main__":
    unittest.main()
