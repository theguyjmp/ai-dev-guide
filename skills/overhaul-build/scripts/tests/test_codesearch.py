"""codesearch for every session (TG14s): lean_flags registers it, `Repo.refresh` names the tree each query reads.

The server's tools are TG12's (`codesearch.serve`, a SEAM): `FakeServe` stands in for them, finding a `def <word>` in
the tree `Repo.refresh` names, so these tests pin what this row owns, the registration and the served tree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import codesearch  # noqa: E402
import worker  # noqa: E402

HELP = "  --tools <tools...>\n  --mcp-config <configs...>\n  --allowedTools, --allowed-tools <tools...>\n" \
       "  --setting-sources <s>\n  --strict-mcp-config\n  --disable-slash-commands\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def make_repo(root: Path, key: str = "skill") -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    (root / "overhaul.toml").write_text(f'[index]\nrepo = "{key}"\n', encoding="utf-8")
    (root / "spin.py").write_text("def spin_body():\n    return 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    return root


def commit(root: Path, name: str, body: str) -> None:
    (root / name).write_text(body, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", name)


class FakeServe:
    """TG12's find, faked: each repo's `def <word>` hits in its refreshed tree, as `{id, stale}` results."""

    def __init__(self, word: str):
        self.word, self.results = word, []

    def __call__(self, repos) -> int:
        for r in repos:
            tree = r.refresh()
            for path in git(Path(r.git_dir), "ls-tree", "-r", "--name-only", tree.sha).splitlines():
                body = git(Path(r.git_dir), "show", f"{tree.sha}:{path}")
                if f"def {self.word}(" in body:
                    self.results.append({"id": f"{tree.key}:{path}:{self.word}", "stale": tree.stale})
        return 0


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)

    def lean_server(self, role: str = "build") -> tuple[dict, list[str]]:
        """The codesearch server entry of a lean worker's flags and its argv after the script."""
        with mock.patch.object(worker, "help_text", return_value=HELP):
            flags = worker.lean_flags("claude", role)
        conf = json.loads(flags[flags.index("--mcp-config") + 1])
        self.assertEqual(list(conf["mcpServers"]), ["codesearch"])
        entry = conf["mcpServers"]["codesearch"]
        self.assertEqual(Path(entry["args"][0]), codesearch.SCRIPT)
        self.assertEqual(flags[flags.index("--allowedTools") + 1], "mcp__codesearch")  # pre-allowed: no stop
        self.assertIn("--strict-mcp-config", flags)
        return entry, entry["args"][1:]

    def serve_in(self, cwd: Path, argv: list[str], word: str) -> list[dict]:
        """Run the server's main as the CLI starts it: in the session's cwd."""
        os.chdir(cwd)
        fake = FakeServe(word)
        with mock.patch.object(codesearch, "serve", fake):
            self.assertEqual(codesearch.main(argv), 0)
        return fake.results


class TestLeanWorker(Base):
    def test_a_headless_lean_worker_finds_its_worktree_head_locally(self):
        lane = make_repo(self.tmp / "lane")
        (lane / "spin.py").write_text("def unsaved_edit():\n    pass\n", encoding="utf-8")  # never searched
        for role in ("build", "review"):
            _, argv = self.lean_server(role)
            self.assertEqual(self.serve_in(lane, argv, "spin_body"),
                             [{"id": "skill:spin.py:spin_body", "stale": False}], role)
            self.assertEqual(self.serve_in(lane, argv, "unsaved_edit"), [], role)

    def test_the_same_flags_serve_a_rog_worktree(self):
        laptop = make_repo(self.tmp / "laptop")
        entry, argv = self.lean_server()
        self.assertNotIn(str(laptop), json.dumps(entry))  # no worktree path: the flags are host-independent
        host = make_repo(self.tmp / "host" / "repo", key="project")  # worker2's repo, a worktree on fn/<id> as remote.py
        commit(host, "drill.py", "def drill_hole():\n    pass\n")
        wt = self.tmp / "host" / "work" / "wt-f1"
        git(host, "worktree", "add", "-q", "-b", "fn/f1", str(wt), git(host, "rev-parse", "HEAD"))
        self.assertEqual(self.serve_in(wt, argv, "drill_hole"),
                         [{"id": "project:drill.py:drill_hole", "stale": False}])

    def test_a_worktree_with_no_index_key_refuses_by_name(self):
        lane = make_repo(self.tmp / "lane")
        commit(lane, "overhaul.toml", "[harness]\n")
        os.chdir(lane)
        with self.assertRaisesRegex(codesearch.CodesearchError, r"names no \[index\] repo key"):
            codesearch.Repo.session().refresh()


class TestFetch(Base):
    def setUp(self):
        super().setUp()
        self.origin = make_repo(self.tmp / "origin")
        self.clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.clone)], check=True, capture_output=True)
        self.repo = codesearch.Repo("skill", str(self.clone), "origin/main", fetch=True)

    def tree(self, root: Path, ref: str) -> str:
        return git(root, "rev-parse", f"{ref}^{{tree}}")

    def test_a_failed_fetch_serves_the_last_tree_marked_stale(self):
        commit(self.origin, "two.py", "def two():\n    pass\n")
        got = self.repo.refresh(now=0.0)
        self.assertEqual((got.sha, got.stale), (self.tree(self.origin, "main"), False))  # fetched before the query
        last = got.sha
        git(self.clone, "remote", "set-url", "origin", str(self.tmp / "gone"))
        stale = self.repo.refresh(now=60.0)
        self.assertEqual((stale.sha, stale.stale, stale.key), (last, True, "skill"))
        self.assertIn("fetch origin/main failed", stale.why_stale)
        results = FakeServe("two")
        results([self.repo])
        self.assertEqual(results.results, [{"id": "skill:two.py:two", "stale": True}])  # stale on each result

    def test_fetches_at_most_once_a_minute_and_recovers(self):
        bad = str(self.tmp / "gone")
        git(self.clone, "remote", "set-url", "origin", bad)
        self.assertTrue(self.repo.refresh(now=100.0).stale)
        git(self.clone, "remote", "set-url", "origin", str(self.origin))
        commit(self.origin, "three.py", "def three():\n    pass\n")
        held = self.repo.refresh(now=159.0)  # under a minute since the failed try: no fetch, still stale
        self.assertEqual((held.sha, held.stale), (self.tree(self.origin, "main~1"), True))
        fresh = self.repo.refresh(now=160.0)
        self.assertEqual((fresh.sha, fresh.stale), (self.tree(self.origin, "main"), False))
        with mock.patch.object(codesearch.subprocess, "run", wraps=subprocess.run) as run:
            self.repo.refresh(now=200.0)
        self.assertFalse(any("fetch" in c.args[0] for c in run.call_args_list))

    def test_an_unfetched_repo_never_fetches(self):
        repo = codesearch.Repo("skill", str(self.clone), "HEAD")
        with mock.patch.object(codesearch.subprocess, "run", wraps=subprocess.run) as run:
            self.assertFalse(repo.refresh().stale)
        self.assertFalse(any("fetch" in c.args[0] for c in run.call_args_list))


class TestRegistration(unittest.TestCase):
    def test_mcp_config_round_trips_through_the_server_argv(self):
        repos = (codesearch.Repo("skill", "C:/a@b/skill", "origin/harness-next", fetch=True),
                 codesearch.Repo("harness", "/h/harness", "origin/harness-next", fetch=True))
        entry = codesearch.mcp_config(repos)["mcpServers"]["codesearch"]
        self.assertEqual((entry["type"], entry["command"]), ("stdio", sys.executable))
        self.assertEqual(entry["args"][1:3], ["--repo", "skill=C:/a@b/skill@origin/harness-next"])
        self.assertEqual(codesearch.parse_argv(entry["args"][1:]), repos)

    def test_untrusted_specs_and_argv_refuse(self):
        bad_repos = [("Skill", ".", "HEAD", False), ("skill", "", "HEAD", False), ("skill", ".", "a@b", False),
                     ("skill", ".", "--upload-pack=x", False), ("skill", ".", "HEAD", True), ("", ".", "o/m", True)]
        for key, d, ref, fetch in bad_repos:
            with self.assertRaises(codesearch.CodesearchError, msg=(key, d, ref, fetch)):
                codesearch.Repo(key, d, ref, fetch)
        bad_argv = [[], ["--repo"], ["--repo", "noequals@HEAD"], ["--repo", "skill=."], ["--x", "y"],
                    ["--repo", "skill=.@HEAD", "--repo", "skill=..@HEAD"],
                    ["--repo", "skill=.@o/m", "--fetch", "harness"]]
        for argv in bad_argv:
            with self.assertRaises(codesearch.CodesearchError, msg=argv):
                codesearch.parse_argv(argv)
        with mock.patch.object(sys, "stderr"):
            self.assertEqual(codesearch.main(["--repo"]), 2)  # main refuses with a typed reason, no traceback


if __name__ == "__main__":
    unittest.main()
