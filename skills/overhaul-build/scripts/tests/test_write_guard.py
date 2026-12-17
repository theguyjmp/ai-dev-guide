"""The fenced write policy (function-tags plan 8a, step TG13p): one path canonicalizer (canon), one policy model and
store (Policy, load, save, the session pointer), one write judge (judge, PROTECTED, default deny), one read judge
(Policy.may_read), one map from a path to a repo (repo_path) and the launch registry (worker.LAUNCHES, spawn_env).
A fence-off launch keeps today's standalone hook and three-key limits file unchanged."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import worker  # noqa: E402
import write_guard as wg  # noqa: E402
from worker import Role  # noqa: E402

NT = os.name == "nt"
GUARD = Path(__file__).resolve().parents[1] / "write_guard.py"
RP = wg.RepoPath.parse
TOML = ('[index]\nrepo = "{key}"\n[guard]\ntarget_root = "T:/tgt"\nfence = true\n[tools]\nfloor = ["floor.sh"]\n'
        'trunk = "main"\nother = 1\n[commands]\ntest = "pytest"\n[select]\nx = 1\n[harness]\nheavy_tests = ["slow"]\n'
        'other = 1\n[unread]\nz = 1\n')


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main",
                           "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def put(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def C(path, cwd=None) -> "wg.CanonPath":
    return wg.canon(str(path), str(cwd or path))


class Fixture(unittest.TestCase):
    """Two bare remotes (skill, harness), a session folder holding the brief's clones, a manager checkout and a sibling
    clone outside the roots, a scratch folder, a guard folder and a home folder; built once per class."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="tg13p_")))
        cls.bare = {}
        for key in ("skill", "harness", "other"):
            seed, bare = cls.base / "seed" / key, cls.base / "remotes" / f"{key}.git"
            git(cls.base, "init", "-q", "--bare", "-b", "main", str(bare))
            git(cls.base, "init", "-q", "-b", "main", str(seed))
            put(seed / "overhaul.toml", TOML.format(key=key))
            for rel in ("README.md", "src/x.py", "src/y.py", "src/z.py", "src/a.c", "docs/guide.md", "docs/leak.txt",
                        "notes/briefs/build-X-1.md"):
                put(seed / rel)
            git(seed, "add", "-A")
            git(seed, "commit", "-q", "-m", "seed")
            git(seed, "push", "-q", str(bare), "main")
            cls.bare[key] = bare.as_posix()
        cls.rid = "build-X-1"
        cls.root = cls.base / "sess" / cls.rid
        for key in ("skill", "harness"):
            git(cls.base, "clone", "-q", cls.bare[key], str(cls.root / key))
        git(cls.base, "clone", "-q", cls.bare["other"], str(cls.root / "other"))
        git(cls.base, "clone", "-q", cls.bare["harness"], str(cls.base / "mgr" / "harness"))
        git(cls.base, "clone", "-q", cls.bare["skill"], str(cls.base / "sess" / "build-Y-1" / "skill"))
        cls.scratch = cls.base / "sess" / "scratchpad" / cls.rid
        cls.scratch.mkdir(parents=True)
        cls.guard = cls.base / "state" / "guard"
        cls.guard.mkdir(parents=True)
        cls.home = cls.base / "home"
        for rel in (".claude/settings.json", ".claude/agents/builder.md", ".claude/.credentials.json",
                    ".ssh/id_ed25519", ".claude.json"):
            put(cls.home / rel)
        cls.pins = tuple(wg.make_pin(k, cls.bare[k], "main", cls.root / k) for k in ("skill", "harness"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def setUp(self):
        env = {"USERPROFILE": str(self.home), "HOME": str(self.home),
               wg.LEAK_TERMS_ENV: str(self.root / "skill" / "docs" / "leak.txt")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def policy(self, **kw) -> "wg.Policy":
        d = {"role": Role.build, "repos": ("skill", "harness"), "roots": (C(self.root),),
             "allowed": (RP("skill:src/x.py"), RP("skill:src/new/")), "visibility": (RP("harness:docs/"),),
             "read": (RP("skill:src/y.py"),), "lane_ref": "wip/build-X-1", "scratch": C(self.scratch),
             "trace": C(self.base / "trace.jsonl"), "brief": C(self.root / "harness/notes/briefs/build-X-1.md"),
             "packet": "abc", "pins": self.pins, "guard": C(self.guard)}
        d.update(kw)
        return wg.Policy(**d)

    def at(self, rel: str) -> "wg.CanonPath":
        return C(self.root / rel)


class TestJudge(Fixture):
    def test_no_policy_refuses_every_write(self):
        for p in (self.at("skill/src/x.py"), C(self.scratch / "a.txt")):
            self.assertIn("no policy", wg.judge(p, None))

    def test_setup_error_refuses(self):
        def broken():
            raise wg.PolicyError("record unreadable")
        target = str(self.root / "skill/src/x.py")
        self.assertIn("setup error", wg.fenced_write_refusal(target, str(self.root), broken))
        self.assertIn("setup error", wg.fenced_write_refusal(target, str(self.root), lambda: 1 / 0))
        self.assertIn("no policy", wg.fenced_write_refusal(target, str(self.root), lambda: None))
        self.assertEqual("", wg.fenced_write_refusal(target, str(self.root), self.policy))
        self.assertIn("path", wg.fenced_write_refusal("C:x.py" if NT else "a/../x.py", str(self.root), self.policy))
        bad = self.root / "skill/state/rec.json"
        put(bad, "{not json")
        with self.assertRaises(wg.PolicyError):
            wg.load(C(bad), C(self.guard))

    def test_protected_wins_over_any_claim_and_scratch(self):
        home = self.root / "skill" / "home"
        for rel in (".claude/settings.json", ".claude/agents/builder.md"):
            put(home / rel)
        os.environ.update(USERPROFILE=str(home), HOME=str(home))
        rec = put(self.root / "skill/state/guard/toolu_1.json", "{}")
        p = self.policy(allowed=(RP("skill:"), RP("harness:")), guard=C(rec.parent))
        for path in (self.at("skill/.claude/settings.local.json"), C(home / ".claude/settings.json"),
                     C(home / ".claude/agents/builder.md"), C(rec), self.at("harness/notes/briefs/build-X-1.md"),
                     C(self.scratch / ".claude" / "settings.json")):
            self.assertIn("PROTECTED", wg.judge(path, p), path)
        self.assertEqual("", wg.judge(self.at("skill/src/x.py"), p))

    def test_dot_git_forms_are_protected(self):
        p = self.policy(allowed=(RP("skill:"),))
        self.assertIn("PROTECTED", wg.judge(self.at("skill/src/new/.git"), p))
        if NT:
            for raw in ("skill/.git./config", "skill/GIT~1/config", "skill/.GIT/config"):
                self.assertIn("PROTECTED", wg.judge(self.at(raw), p), raw)

    def test_gitfile_in_allowed_folder_refused(self):
        p = self.policy()
        self.assertIn("PROTECTED", wg.judge(self.at("skill/src/new/.git"), p))
        sub = self.root / "skill/src/new/sub"
        put(sub / ".git", "gitdir: /nowhere\n")
        self.addCleanup(shutil.rmtree, sub, True)
        self.assertNotEqual("", wg.judge(C(sub / "f.py"), p))

    def test_temp_path_outside_scratch_refused(self):
        p = self.policy()
        self.assertNotEqual("", wg.judge(C(self.base / "sess" / "build-Y-1" / "skill" / "src" / "x.py"), p))
        self.assertNotEqual("", wg.judge(C(self.base / "sess" / "loose.txt"), p))
        self.assertEqual("", wg.judge(C(self.scratch / "new" / "a.txt"), p))

    def test_harness_claim_does_not_allow_skill_path(self):
        p = self.policy(allowed=(RP("harness:src/"),))
        self.assertNotEqual("", wg.judge(self.at("skill/src/x.py"), p))
        self.assertEqual("", wg.judge(self.at("harness/src/x.py"), p))

    def test_claude_json_refused(self):
        p = self.policy()
        self.assertIn("PROTECTED", wg.judge(C(self.home / ".claude.json"), p))
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.scratch / "cfg")
        self.assertIn("PROTECTED", wg.judge(C(self.scratch / "cfg" / ".claude.json"), p))

    def test_origin_url_of_no_pin_is_no_repo(self):
        p = self.policy(allowed=(RP("skill:"), RP("harness:")))
        self.assertIsNone(wg.repo_path(self.at("other/src/x.py"), p))
        self.assertNotEqual("", wg.judge(self.at("other/src/x.py"), p))
        self.assertEqual(RP("skill:src/x.py"), wg.repo_path(self.at("skill/src/x.py"), p))

    def test_str_is_refused(self):
        p = self.policy()
        raw = str(self.root / "skill/src/x.py")
        for call in (lambda: wg.judge(raw, p), lambda: p.may_read(raw), lambda: wg.repo_path(raw, p)):
            with self.assertRaises(TypeError):
                call()

    def test_checkout_outside_roots_refused_for_write_and_read(self):
        p = self.policy(allowed=(RP("skill:src/x.py"), RP("harness:docs/guide.md")))
        for path in (C(self.base / "mgr/harness/docs/guide.md"), C(self.base / "sess/build-Y-1/skill/src/x.py")):
            self.assertNotEqual("", wg.judge(path, p), path)
            self.assertFalse(p.may_read(path), path)

    def test_outside_allowed_is_byte_for_byte(self):
        allowed = (RP("skill:src/x.py"), RP("skill:src/new/"))
        paths = [RP("skill:src/x.py"), RP("skill:SRC/X.PY"), RP("skill:src/new/a.py"), RP("harness:src/x.py")]
        self.assertEqual(["skill:SRC/X.PY", "harness:src/x.py"], wg.outside_allowed(paths, allowed))


class TestMayRead(Fixture):
    def test_allows_read_roots(self):
        p = self.policy()
        put(self.scratch / "note.txt")
        for path in (self.at("skill/src/x.py"), self.at("skill/src/new/f.py"), self.at("harness/docs/guide.md"),
                     self.at("skill/src/y.py"), self.at("skill/README.md"), C(self.scratch / "note.txt"),
                     self.at("harness/notes/briefs/build-X-1.md")):
            self.assertTrue(p.may_read(path), path)

    def test_row_folder_on_cloud(self):
        wt = self.root / "skill"
        put(wt / ".overhaul-kit/row/r.md")
        put(wt / ".overhaul-kit/other.txt")
        p = self.policy(worktree=C(wt), repos=("skill",), pins=self.pins[:1], visibility=())
        self.assertTrue(p.may_read(C(wt / ".overhaul-kit/row/r.md")))
        self.assertFalse(p.may_read(C(wt / ".overhaul-kit/other.txt")))

    def test_default_deny(self):
        p = self.policy()
        put(self.root / "skill/docs/untracked.md")
        put(self.root / "skill/.overhaul-kit/other.txt")
        for path in (C(self.home / ".ssh/id_ed25519"), C(self.home / ".claude/.credentials.json"),
                     self.at("skill/docs/leak.txt"), C(self.base / "mgr/harness/notes/briefs/build-X-1.md"),
                     self.at("skill/.git/config"), self.at("skill/.overhaul-kit/other.txt"),
                     self.at("skill/docs/untracked.md"), self.at("skill/src/z.py"), self.at("skill/src/a.c")):
            self.assertFalse(p.may_read(path), path)


class TestCanon(Fixture):
    def test_forms_map_to_one_path(self):
        f = self.root / "skill" / "src" / "x.py"
        want = C(f)
        forms = [str(f), "x.py", "./x.py"]
        if NT:
            drive, rest = str(f).split(":", 1)
            forms += [str(f) + "::$DATA", str(f) + "::$data", str(f) + ":$DATA", str(f) + ".", str(f) + " ",
                      str(f).upper(), "\\\\?\\" + str(f), "/" + drive.lower() + rest.replace("\\", "/")]
        for raw in forms:
            self.assertEqual(want, wg.canon(raw, str(f.parent)), raw)

    @unittest.skipUnless(NT, "8.3 names and junctions are Windows forms")
    def test_short_name_and_junction(self):
        import _winapi
        import ctypes
        longdir = self.root / "skill" / "src" / "longfoldername_abcdef"
        f = put(longdir / "x.py")
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(longdir), buf, 1024)
        if buf.value and Path(buf.value).name.lower() != longdir.name.lower():
            self.assertEqual(C(f), wg.canon(buf.value + "\\x.py", "C:\\"))
        j = self.scratch / "j"
        _winapi.CreateJunction(str(self.root / "skill" / "src"), str(j))
        self.addCleanup(os.rmdir, j)
        self.assertEqual(C(self.root / "skill/src/x.py"), C(j / "x.py"))
        self.assertNotEqual("", wg.judge(C(j / "z.py"), self.policy()))

    def test_unresolvable_forms_refuse(self):
        f = self.root / "skill" / "src" / "x.py"
        bad = [str(self.scratch) + "/new/../../x"]
        if NT:
            bad += [str(f) + ":s", str(self.root / "skill" / ".git") + "::$INDEX_ALLOCATION",
                    "\\\\localhost\\C$\\x.py", "NUL", "C:x.py", "\\\\.\\C:\\x.py", "\\\\?\\UNC\\h\\s\\x"]
        for raw in bad:
            with self.assertRaises(wg.PathRefused, msg=raw):
                wg.canon(raw, str(f.parent))


class TestStore(Fixture):
    def test_save_refusals(self):
        rec = C(self.guard / "toolu_a.json")
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(role=Role.review), rec)
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(allowed=(RP("skill:.claude/settings.json"),)), rec)
        wg.save(self.policy(), rec)
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(), rec)

    def test_h_record_holds_two_pins(self):
        rec = C(self.guard / "toolu_b.json")
        wg.save(self.policy(), rec)
        got = wg.load(rec, C(self.guard))
        self.assertEqual(("skill", "harness"), tuple(p.repo for p in got.pins))
        self.assertEqual(self.policy(), got)

    def test_pins_copy_the_hook_tables(self):
        t = self.pins[0].tables
        self.assertEqual(("floor.sh",), t["tools"]["floor"])
        self.assertEqual("main", t["tools"]["trunk"])
        self.assertEqual("T:/tgt", t["guard"]["target_root"])
        self.assertEqual(("slow",), t["harness"]["heavy_tests"])
        self.assertNotIn("other", t["tools"])
        self.assertNotIn("unread", t)
        self.assertEqual(self.bare["skill"], self.pins[0].url)

    def test_pin_reads_the_remote_never_a_local_ref(self):
        clone = self.base / "pinclone"
        git(self.base, "clone", "-q", self.bare["skill"], str(clone))
        put(clone / "overhaul.toml", TOML.format(key="skill").replace("T:/tgt", "X:/moved"))
        git(clone, "commit", "-qam", "moved")
        git(clone, "update-ref", "refs/remotes/origin/main", "HEAD")
        pin = wg.make_pin("skill", self.bare["skill"], "main", clone)
        self.assertEqual(git(self.base, "ls-remote", self.bare["skill"], "refs/heads/main").split()[0], pin.commit)
        self.assertEqual("T:/tgt", pin.tables["guard"]["target_root"])

    def test_session_pointer(self):
        wts = [self.base / f"wt{i}" for i in (1, 2, 3)]
        recs = []
        for wt in wts:
            (wt / ".claude").mkdir(parents=True)
            recs.append(C(wt / ".claude" / "write-limits.json"))
        sess = wg.HookSession.from_event({"session_id": "s-1"})
        cloud = {"roots": (C(self.base),), "repos": ("skill",), "pins": self.pins[:1], "visibility": (), "brief": None}
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(worktree=C(wts[0]), **cloud), recs[0], session="s-1")
        wg.save(self.policy(worktree=C(wts[0]), **cloud), recs[0], session=sess)
        pointer = self.guard / "session-s-1.json"
        self.assertEqual(recs[0].path, json.loads(pointer.read_text(encoding="utf-8"))["policy"])
        self.assertEqual(self.policy(worktree=C(wts[0]), **cloud), wg.load(recs[0], C(self.guard)))
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(worktree=C(wts[1]), **cloud), recs[1], session=sess, retired=lambda _: False)
        with self.assertRaises(wg.PolicyError):
            wg.save(self.policy(role=Role.fix, worktree=C(wts[1]), **cloud), recs[1], session=sess,
                    retired=lambda _: True)
        wg.save(self.policy(worktree=C(wts[1]), **cloud), recs[1], session=sess, retired=lambda _: True)
        self.assertEqual(recs[1].path, json.loads(pointer.read_text(encoding="utf-8"))["policy"])
        Path(recs[1].path).write_text(Path(recs[1].path).read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaises(wg.PolicyError):
            wg.load(recs[1], C(self.guard))
        put(Path(recs[2].path), Path(recs[0].path).read_text(encoding="utf-8"))
        with self.assertRaises(wg.PolicyError):
            wg.load(recs[2], C(self.guard))

    def test_checkout(self):
        p = self.policy()
        self.assertEqual(C(self.root / "skill"), p.checkout("skill"))
        wt = C(self.base / "sess")
        self.assertEqual(wt, self.policy(worktree=wt).checkout("harness"))
        with self.assertRaises(wg.PolicyError):
            p.checkout("other")

    def test_setup_policy(self):
        kit = wg.Kit(worktree_root=C(self.base / "sess"), start=C(self.root / "skill"), scratch=C(self.scratch),
                     pin=self.pins[0], guard=C(self.guard), trace=None)
        p = wg.setup_policy(kit)
        self.assertEqual((C(self.base / "sess"), C(self.root / "skill")), p.roots)
        self.assertEqual(Role.cloud_setup, p.role)
        self.assertEqual((), p.allowed + p.read + p.visibility)
        self.assertEqual(C(self.root / "skill"), p.checkout("skill"))


class TestFenceOffReplay(unittest.TestCase):
    """A fence-off launch keeps today's standalone hook and three-key limits file exactly."""

    def hook(self, cwd: Path, path: Path) -> subprocess.CompletedProcess:
        event = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": str(cwd),
                 "tool_input": {"file_path": str(path)}}
        env = worker.spawn_env("lane", "build", dict(os.environ))
        return subprocess.run([sys.executable, str(GUARD)], input=json.dumps(event), capture_output=True, text=True,
                              check=False, timeout=60, env=env)

    def test_replay(self):
        self.assertFalse(worker.launch_row("lane").fence)
        wt = Path(tempfile.mkdtemp(prefix="wg_", dir=Path(__file__).resolve().parent)).resolve()
        self.addCleanup(shutil.rmtree, wt, True)
        self.assertEqual(0, self.hook(wt, wt / "anything.py").returncode)  # no limits file: as today
        put(wt / ".claude" / "write-limits.json", json.dumps({"job": "build F9", "allowed": ["src/a/"],
                                                               "visibility": ["src/b/"]}))
        self.assertEqual(0, self.hook(wt, wt / "src/a/f.py").returncode)
        self.assertEqual(0, self.hook(wt, wt / "src/b/f.py").returncode)
        out = self.hook(wt, wt / "src/c/f.py")
        self.assertEqual(2, out.returncode)
        self.assertIn("src/c/f.py is outside the allowed paths of this build F9: src/a/", out.stderr)


class TestLaunches(unittest.TestCase):
    def test_fenced_roles(self):
        self.assertEqual({Role.build, Role.conflict, Role.fix, Role.plan_fix, Role.plan, Role.cloud_setup},
                         set(Role.fenced()))
        self.assertEqual(("review", "verify", "polish_review", "polish_verify", "polish_audit", "arch_audit",
                          "proof"), tuple(worker.READ_ROLES))
        self.assertTrue(all(isinstance(r, Role) for r in worker.READ_ROLES))

    def test_registry(self):
        self.assertEqual({"h-builder", "cloud"}, {r.id for r in worker.LAUNCHES if r.fence})
        self.assertEqual(len(worker.LAUNCHES), len({r.id for r in worker.LAUNCHES}))
        h = worker.launch_row("h-builder")
        self.assertEqual("builder", h.agent_type)
        self.assertEqual(worker.RoleSource.agent_type, h.role_source)
        self.assertEqual(("build-", "fix-", "conflict-"), h.brief_prefixes)
        for row in ("lane", "host-lane", "plan-fix", "feasibility", "alarm", "ft-conflict", "review", "ft-remote",
                    "manager", "owner", "desk-slot", "tagger"):
            self.assertFalse(worker.launch_row(row).fence, row)

    def test_spawn_env(self):
        env = worker.spawn_env("h-builder", Role.build, {"A": "1"})
        self.assertEqual({"A": "1", "OVERHAUL_LAUNCH": "h-builder", "OVERHAUL_ROLE": "build"}, env)
        with self.assertRaises(worker.LaunchError):
            worker.spawn_env("nope", "build", {})
        with self.assertRaises(worker.LaunchError):
            worker.spawn_env("h-builder", "review", {})
        with self.assertRaises(worker.LaunchError):
            worker.spawn_env("h-builder", "wizard", {})


if __name__ == "__main__":
    unittest.main()
