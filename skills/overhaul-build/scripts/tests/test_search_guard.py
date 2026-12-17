"""search_guard.py's fence checks (TG16, plan function-tags.md 8g): `--check <repo>`, `--check --user` and the door's
claim check, each against a fake Owners (the seam the other steps fill) on temp trees.

Run from the scripts dir: py -3 tests/test_search_guard.py
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass, field, replace
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import search_guard as G  # noqa: E402

SETTINGS = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command",
                                                                  "command": "py -3 -I -S .overhaul-kit/search_guard.py"}]}]}}
MCP = {"mcpServers": {"codesearch": {"command": "py", "args": ["-3", "codesearch.py", "--repo", "product=.git@HEAD"]}}}
HOOK = {"matcher": "*", "hooks": [{"type": "command", "command": "py -3 -I -S /k/search_guard.py --state s --trace t"}]}
CODESEARCH = {"command": "py", "args": ["-3", "/k/codesearch.py", "--repo", "skill=/c/s.git@harness-next"]}
CONFIG = {"repos": [{"key": "skill", "git_dir": "/c/s.git", "ref": "harness-next"}]}
BUILDER = b"---\nname: builder\ntools: Read, Edit, Write, ToolSearch, TodoWrite\n---\n"
MANAGE = b"manage skill\n"


@dataclass(frozen=True)
class Pin:
    repo: str
    commit: str


@dataclass(frozen=True)
class Launch:
    brief: str
    record: str = ""
    record_sha256: str = ""
    pins: tuple = ()


@dataclass
class Fake:
    """Owners with fixed answers; the tests flip one field per case."""
    kit: frozenset | None = frozenset({"search_guard.py", "claim.sh"})
    stale: str | None = None
    adopted: dict = field(default_factory=lambda: {".claude/skills/manage/SKILL.md": G.sha256(MANAGE)})
    trace: tuple = ()
    allowed: tuple = ("skill:skills/overhaul-build/scripts/search_guard.py",)

    def repo_files(self, repo):
        return {G.SETTINGS: SETTINGS, G.MCP: MCP}

    def kit_files(self, repo):
        return self.kit

    def probe_stale(self):
        return self.stale

    def user_generation(self, home):
        owned = {G.BUILDER: G.sha256(BUILDER)}
        return G.UserGeneration(BUILDER, HOOK, CONFIG, CODESEARCH, G.Manifest(owned, self.adopted))

    def launches(self):
        return self.trace

    def allowed_of(self, text):
        return self.allowed

    def outside_allowed(self, paths, allowed):
        return [p for p in paths if f"skill:{p}" not in allowed]


def write(root: Path, rel: str, data) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        p.write_bytes(data)
    else:
        p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def run(argv, owners) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = G.main(argv, owners)
    return code, buf.getvalue()


class RepoCheck(unittest.TestCase):
    def tree(self, fence: bool) -> Path:
        root = Path(tempfile.mkdtemp(prefix="guard-repo-"))
        write(root, G.SETTINGS, SETTINGS)
        write(root, G.MCP, MCP)
        write(root, "overhaul.toml", f"[guard]\nfence = {'true' if fence else 'false'}\n")
        return root

    def test_a_generated_tree_passes(self):
        self.assertEqual(G.check_repo(self.tree(True), Fake()), [])

    def test_each_drift_refuses_when_the_fence_is_on(self):
        root = self.tree(True)
        write(root, G.SETTINGS, {"hooks": {}})  # a settings.json without the hook
        write(root, G.MCP, {"mcpServers": {}})  # a .mcp.json without codesearch
        fake = Fake(kit=frozenset({"claim.sh"}), stale="probe passed 2.0.1, claude is 2.0.9")
        keys = [(d.key, d.path) for d in G.check_repo(root, fake)]
        self.assertEqual(keys, [("repo.generated", G.SETTINGS), ("repo.generated", G.MCP),
                                ("repo.kit", G.KIT_HOOK), ("repo.probe", "guard-probe")])
        code, out = run(["--check", str(root)], fake)
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED repo.kit", out)

    def test_each_drift_only_prints_when_the_fence_is_off(self):
        root = self.tree(False)
        write(root, G.SETTINGS, {"hooks": {}})
        code, out = run(["--check", str(root)], Fake(kit=frozenset(), stale="stale"))
        self.assertEqual(code, 0, out)
        self.assertIn("FENCE OFF, printed only: repo.generated", out)
        self.assertIn("printed only: repo.kit", out)
        self.assertIn("printed only: repo.probe", out)

    def test_a_tree_with_no_kit_needs_no_hook_and_no_toml_is_off(self):
        root = self.tree(True)
        self.assertEqual(G.check_repo(root, Fake(kit=None)), [])
        (root / "overhaul.toml").unlink()
        self.assertFalse(G.fence_on(root))

    def test_an_unbuilt_seam_refuses_when_on_and_prints_when_off(self):
        self.assertEqual(run(["--check", str(self.tree(True))], G._Unbuilt())[0], 1)
        self.assertEqual(run(["--check", str(self.tree(False))], G._Unbuilt())[0], 0)


class UserCheck(unittest.TestCase):
    def home(self) -> Path:
        home = Path(tempfile.mkdtemp(prefix="guard-home-"))
        write(home, G.BUILDER, BUILDER)
        write(home, G.USER_SETTINGS, {"theme": "dark", "hooks": {"PreToolUse": [HOOK]}})
        write(home, G.INSTALL_CONFIG, CONFIG)
        write(home, G.USER_MCP, {"projects": {}, "mcpServers": {"codesearch": CODESEARCH}})
        write(home, ".claude/skills/manage/SKILL.md", MANAGE)
        return home

    def keys(self, home: Path, fake: Fake | None = None) -> list:
        return [(d.key, d.path) for d in G.check_user(home, fake or Fake())]

    def test_a_fresh_install_passes(self):
        self.assertEqual(self.keys(self.home()), [])
        self.assertEqual(run(["--check", "--user", "--home", str(self.home())], Fake())[0], 0)

    def test_a_drifted_builder_md_refuses(self):
        home = self.home()
        write(home, G.BUILDER, BUILDER + b"tools: Bash\n")
        self.assertIn(("user.builder", G.BUILDER), self.keys(home))
        self.assertIn(("user.changed", G.BUILDER), self.keys(home))  # owned by the manifest too

    def test_a_drifted_user_hook_refuses_one_without_isolation_included(self):
        home = self.home()
        loose = json.loads(json.dumps(HOOK).replace("-I -S ", ""))
        write(home, G.USER_SETTINGS, {"hooks": {"PreToolUse": [loose]}})
        self.assertEqual(self.keys(home), [("user.hook", G.USER_SETTINGS)])
        write(home, G.USER_SETTINGS, {"hooks": {"PreToolUse": [HOOK, loose]}})  # a second, drifted copy
        self.assertEqual(self.keys(home), [("user.hook", G.USER_SETTINGS)])
        write(home, G.USER_SETTINGS, {"hooks": {}})
        self.assertEqual(self.keys(home), [("user.hook", G.USER_SETTINGS)])

    def test_a_drifted_install_config_refuses(self):
        home = self.home()
        write(home, G.INSTALL_CONFIG, {"repos": []})
        self.assertEqual(self.keys(home), [("user.config", G.INSTALL_CONFIG)])

    def test_a_missing_or_drifted_codesearch_entry_refuses(self):
        home = self.home()
        write(home, G.USER_MCP, {"mcpServers": {}})
        self.assertEqual(self.keys(home), [("user.codesearch", G.USER_MCP)])
        write(home, G.USER_MCP, {"mcpServers": {"codesearch": {**CODESEARCH, "args": ["x"]}}})
        self.assertEqual(self.keys(home), [("user.codesearch", G.USER_MCP)])

    def test_an_extra_skill_file_or_a_changed_adopted_one_refuses_until_adopted(self):
        home = self.home()
        write(home, ".claude/skills/evil/SKILL.md", b"x")
        write(home, ".claude/skills/manage/SKILL.md", MANAGE + b"subagent_type: builder\n")
        self.assertEqual(self.keys(home), [("user.extra", ".claude/skills/evil/SKILL.md"),
                                           ("user.changed", ".claude/skills/manage/SKILL.md")])
        adopted = {".claude/skills/manage/SKILL.md": G.sha256(MANAGE + b"subagent_type: builder\n"),
                   ".claude/skills/evil/SKILL.md": G.sha256(b"x")}
        self.assertEqual(self.keys(home, Fake(adopted=adopted)), [])

    def test_a_record_unlike_its_launch_events_hash_refuses(self):
        home = self.home()
        rec = write(home, "guard/records/s1.json", b'{"role": "build"}')
        good = Launch("build-TG16-1", str(rec), G.sha256(b'{"role": "build"}'))
        self.assertEqual(self.keys(home, Fake(trace=(good,))), [])
        rec.write_bytes(b'{"role": "owner"}')
        self.assertEqual(self.keys(home, Fake(trace=(good,))), [("user.record", str(rec))])

    def test_the_user_check_has_no_switch_and_refuses(self):
        home = self.home()
        write(home, G.INSTALL_CONFIG, {})
        self.assertEqual(run(["--check", "--user", "--home", str(home)], Fake())[0], 1)
        self.assertEqual(run(["--check", "--user", "--home", str(home)], G._Unbuilt())[0], 1)  # fail closed


class ClaimCheck(unittest.TestCase):
    """The door's claim check and the pin rule land.py shares."""
    def repo(self) -> tuple[Path, str, str]:
        root = Path(tempfile.mkdtemp(prefix="guard-git-"))
        g = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "a"], check=True)
        on = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(g + ["checkout", "-q", "-b", "side"], check=True)
        subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "b"], check=True)
        off = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        return root, on, off

    def test_a_pin_off_the_trunk_refuses_and_an_ancestor_passes(self):
        root, on, off = self.repo()
        anc = G.git_is_ancestor(root, "main")
        self.assertEqual(G.pin_drifts((Pin("skill", on), Pin("harness", off)), "skill", anc), [])
        self.assertEqual([d.key for d in G.pin_drifts((Pin("skill", off),), "skill", anc)], ["land.pin"])
        self.assertEqual([d.key for d in G.pin_drifts((Pin("skill", "f" * 40),), "skill", anc)], ["land.pin"])

    def test_a_changed_file_outside_the_allowed_line_refuses(self):
        root, on, _ = self.repo()
        fake = Fake(trace=(Launch("build-TG16-1", pins=(Pin("skill", on),)),))
        changed = ["skills/overhaul-build/scripts/search_guard.py", "skills/overhaul-build/scripts/land.py"]
        got = G.check_claim("build-TG16-1", "Allowed: ...", changed, "skill", G.git_is_ancestor(root, "main"), fake)
        self.assertEqual([(d.key, d.path) for d in got], [("door.allowed", "skills/overhaul-build/scripts/land.py")])

    def test_a_branch_with_no_gate_launch_for_the_brief_refuses(self):
        root, on, _ = self.repo()
        fake = Fake(trace=(Launch("build-TG15a-1", pins=(Pin("skill", on),)),))
        got = G.check_claim("build-TG16-1", "", ["skills/overhaul-build/scripts/search_guard.py"], "skill",
                            G.git_is_ancestor(root, "main"), fake)
        self.assertEqual([d.key for d in got], ["door.launch"])

    def test_the_claims_launch_pin_off_the_trunk_refuses(self):
        root, _, off = self.repo()
        fake = Fake(trace=(Launch("build-TG16-1", pins=(Pin("skill", off),)),))
        got = G.check_claim("build-TG16-1", "", [], "skill", G.git_is_ancestor(root, "main"), fake)
        self.assertEqual([d.key for d in got], ["land.pin"])

    def test_the_brief_cli_reads_its_files_and_refuses(self):
        root, on, _ = self.repo()
        brief = write(root, "b.md", "Allowed: skill:skills/overhaul-build/scripts/search_guard.py\n")
        changed = write(root, "changed", "skills/x.py\n")
        argv = ["--brief", "build-TG16-1", "--brief-file", str(brief), "--changed", str(changed),
                "--repo-key", "skill", "--trunk", "main"]
        fake = Fake(trace=(Launch("build-TG16-1", pins=(Pin("skill", on),)),))
        with contextlib.chdir(root):  # the door runs it in its worktree: the trunk is that repo's
            code, out = run(argv, fake)
            passed = run(argv, replace(fake, allowed=("skill:skills/x.py",)))[0]
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED door.allowed skills/x.py", out)
        self.assertEqual(passed, 0)
        self.assertEqual(run(argv, G._Unbuilt())[0], 1)  # fail closed until AT1 and TG13p land


if __name__ == "__main__":
    unittest.main()
