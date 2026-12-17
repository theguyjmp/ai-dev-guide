"""TG13 (function-tags.md 8a, 8b, 8h): search_guard, the one PreToolUse hook. The owners it calls are other steps
(TG13p write_guard and worker, AT1 feasibility, AT5 verbs, TG6 tracelog, TG14 probe): here they are one Fakes
object built as search_guard.Seams, which records every call, so each case proves the hook asks the owner and relays
its answer. When a step lands, its fake swaps for the real owner through search_guard.real_seams."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import search_guard as sg  # noqa: E402

HOME = "/home/u"


@dataclass(frozen=True)
class Row:
    id: str
    roles: tuple
    agent_type: str = ""
    brief_prefixes: tuple = ()
    fence: bool = False


ROWS = (Row("h-builder", ("build", "fix", "conflict"), "builder", ("build-", "fix-", "conflict-"), True),
        Row("cloud", ("cloud_setup", "build", "fix", "conflict", "plan_fix", "plan"), fence=True),
        Row("manager", ("manager",)), Row("owner", ("owner",)), Row("lane", ("build", "review")))


@dataclass(frozen=True)
class Pin:
    repo: str
    tables: dict = field(default_factory=dict)


@dataclass
class Policy:
    role: str = "build"
    repos: tuple = ("skill", "harness")
    pins: tuple = (Pin("skill"), Pin("harness"))
    readable: frozenset = frozenset({"/c/s/TG13/skill/a.py", "/c/s/TG13/skill/notes/x.md", "/c/b/build-X-1.md"})

    def may_read(self, path):
        return "" if str(path) in self.readable else "outside the read roots (default deny)"


class Fakes:
    """Every seam, recording its calls; `refusals` scripts verbs.check's Refusal per verb."""

    def __init__(self, root: Path):
        self.root, self.calls, self.events = root, [], []
        self.records, self.policy, self.pointers = {}, Policy(), {}
        self.refusals, self.packet = {}, "abc123"
        self.probe_why = ""

    def seams(self, **over):
        params = {"find": ("words", "repos", "top", "policy"), "status": ("policy",), "packet": ("policy",),
                  "add": ("paths", "policy"), "restore": ("paths", "policy"), "remove": ("paths", "policy"),
                  "move": ("paths", "policy"), "diff": ("patch", "paths", "policy"), "start": ("name", "policy"),
                  "test": ("resume", "policy"), "commit": ("message", "policy"), "claim": ("kind", "session", "policy")}
        base = dict(launches=ROWS, canon=self.canon, judge=self.judge, load=self.load, pointer=self.pointer,
                    setup_policy=lambda: self.policy, save_record=self.save, verb_params=params.get,
                    check=self.check, brief_fields=self.fields, packet_hash=lambda t: self.packet,
                    probe=lambda i, bg: self.probe_why, emit=lambda kind, **f: self.events.append((kind, f)))
        return sg.Seams(**{**base, **over})

    def canon(self, raw, cwd):
        self.calls.append(("canon", raw, cwd))
        return raw.replace("\\", "/")

    def judge(self, path, policy):
        self.calls.append(("judge", path))
        return "" if path == "/c/s/TG13/skill/a.py" else "PROTECTED or outside Allowed"

    def load(self, path):
        if path not in self.records:
            raise ValueError(f"{path}: not written by save")
        return self.records[path]

    def pointer(self, guard, session):
        found = self.pointers.get(session)
        if isinstance(found, Exception):
            raise found
        return found

    def check(self, verb, args, policy):
        self.calls.append(("check", verb, dict(args)))
        why = self.refusals.get(verb)
        return why(args) if callable(why) else (why or "")

    def save(self, path, **kw):
        self.calls.append(("save", path, kw))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: str(v) for k, v in kw.items()}), encoding="utf-8")
        return path

    def fields(self, text):
        def get(k):
            return next((ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.startswith(k)), "")
        return sg.BriefFields(tuple(get("Read:").split()), tuple(get("Allowed:").split()), get("Packet:"))


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="sg_")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.f = Fakes(self.root)
        self.guard = self.root / "state" / "guard"
        self.briefs = self.root / "briefs"
        self.briefs.mkdir()
        self.brief("build-X-1")
        self.install = sg.Install(self.root / "state", self.root / "trace", "2.1.351", self.briefs,
                                  self.root / "sessions")
        self.transcript = self.root / "proj" / "sess1.jsonl"

    def brief(self, bid, packet="abc123"):
        (self.briefs / f"{bid}.md").write_text(f"# {bid}\nRead: harness:notes/plans/x.md\n"
                                               f"Allowed: skill:a.py\nPacket: {packet}\n", encoding="utf-8")

    def builder(self, agent_id="a69e72cab940f31ad", agent_type="builder", use="toolu_1"):
        """A builder subagent with its meta and gate-written record; returns the event fields for its calls."""
        meta = self.transcript.with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"toolUseId": use}), encoding="utf-8")
        self.f.records[self.guard / f"{use}.json"] = self.f.policy
        self.guard.mkdir(parents=True, exist_ok=True)
        (self.guard / f"{use}.json").write_text("{}", encoding="utf-8")
        return {"agent_id": agent_id, "agent_type": agent_type}

    def ev(self, tool, inp=None, **kw):
        raw = {"tool_name": tool, "tool_input": inp or {}, "session_id": "sess1", "tool_use_id": "toolu_9",
               "cwd": "/c/s/TG13/skill", "transcript_path": str(self.transcript), **kw}
        return sg.Event.parse(raw)

    def decide(self, event, env=None, install="default", default="owner", **over):
        inst = self.install if install == "default" else install
        env = {"OVERHAUL_LAUNCH": "manager", "OVERHAUL_ROLE": "manager"} if env is None else env
        return sg.decide(event, env, inst, self.guard,
                         default, self.f.seams(**over))

    def refused(self, verdict, rule=None, *words):
        self.assertFalse(verdict.allowed, verdict)
        if rule:
            self.assertEqual(verdict.rule, f"search-guard:{rule}")
        for w in words:
            self.assertIn(w, verdict.message)

    def passed(self, verdict):
        self.assertTrue(verdict.allowed, verdict)
        return verdict


class FencedToolsTest(Base):
    def setUp(self):
        super().setUp()
        self.b = self.builder()

    def test_shells_refused_each_naming_its_hint(self):
        cases = {"git log --oneline": "`log`", "pytest -q tests": "`test`", "grep -rn x .": "`find`",
                 "ls -la": "`files`", "sleep 60": "`resume`", "ssh worker2 ls": "hand-back"}
        for tool in ("Bash", "PowerShell"):
            for cmd, hint in cases.items():
                self.refused(self.decide(self.ev(tool, {"command": cmd}, **self.b)), "shell", "no shell", hint)

    def test_other_tools_refused(self):
        for tool in ("Grep", "Glob", "Monitor", "Agent", "WebFetch", "WebSearch", "mcp__github__create_issue"):
            self.refused(self.decide(self.ev(tool, {"pattern": "x", "prompt": "hi"}, **self.b)))

    def test_reads_outside_may_read_refused_through_canon(self):
        for raw in ("/c/s/TG13/skill/A.RS", "/c/s/TG13/skill/a.rs::$DATA", "/c/s/TG13/skill/a.rs.",
                    "~/.ssh/id_ed25519", "~/.claude/.credentials.json", "/c/s/TG13/harness/notes/leak_terms.txt",
                    "/c/mgr/harness/notes/briefs/build-Y-1.md"):
            self.refused(self.decide(self.ev("Read", {"file_path": raw}, **self.b)), "read", "default deny")
            self.assertIn(("canon", raw, "/c/s/TG13/skill"), self.f.calls)

    def test_protected_writes_refused_through_judge(self):
        for raw in (str(self.guard / "toolu_1.json"), f"{HOME}/.claude/agents/builder.md",
                    f"{HOME}/.claude/settings.json", "/c/s/TG13/skill/.claude/settings.local.json"):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.refused(self.decide(self.ev(tool, {"file_path": raw}, **self.b)), "write")
            self.assertIn(("judge", raw), self.f.calls)
        self.refused(self.decide(self.ev("NotebookEdit", {"notebook_path": "/x.ipynb"}, **self.b)), "write")

    def test_canon_refusal_refuses(self):
        def canon(raw, cwd):
            raise ValueError("a `..` component")
        self.refused(self.decide(self.ev("Read", {"file_path": "/c/s/new/../../x"}, **self.b), canon=canon), "path")

    def test_verb_with_caller_typed_policy_or_session_refused(self):
        for key in ("policy", "session"):
            v = self.decide(self.ev("mcp__codesearch__status", {key: "/elsewhere.json"}, **self.b))
            self.refused(v, "hook-field", key)
        self.assertFalse([c for c in self.f.calls if c[0] == "check"])

    def test_find_outside_policy_repos_refused_and_absent_repos_filled(self):
        self.refused(self.decide(self.ev("mcp__codesearch__find", {"words": "x", "repos": ["project"]}, **self.b)),
                     "repos", "project")
        v = self.passed(self.decide(self.ev("mcp__codesearch__find", {"words": "rotate"}, **self.b)))
        self.assertEqual(v.updated, {"words": "rotate", "repos": ["skill", "harness"],
                                     "policy": str(self.guard / "toolu_1.json")})

    def test_verb_refusals_from_verbs_check_are_the_hooks(self):
        self.f.refusals = {"packet": "packet takes no parameter", "add": "outside Allowed",
                           "restore": "outside Allowed", "remove": "outside Allowed", "move": "outside Allowed",
                           "diff": lambda a: "outside Allowed" if a.get("patch") else "",
                           "start": lambda a: "a Name never starts with - or holds .." if a["name"] in ("-x", "a..b")
                           else "", "test": "RunId not under scratch"}
        calls = [("packet", {"id": "build-Y-1"}), ("add", {"paths": ["skill:z.py"]}),
                 ("restore", {"paths": ["skill:z.py"]}), ("remove", {"paths": ["skill:z.py"]}),
                 ("move", {"paths": ["skill:z.py", "skill:y.py"]}), ("diff", {"patch": True, "paths": ["skill:z.py"]}),
                 ("start", {"name": "-x"}), ("start", {"name": "a..b"}), ("test", {"resume": "0123456789ab"})]
        for verb, args in calls:
            self.refused(self.decide(self.ev(f"mcp__codesearch__{verb}", args, **self.b)), "verb", verb)
            self.assertEqual(self.f.calls[-1], ("check", verb, {**args, "policy": str(self.guard / "toolu_1.json")}))
        self.refused(self.decide(self.ev("mcp__codesearch__nosuch", {}, **self.b)), "verb", "no verb")

    def test_pin_with_shell_table_refused(self):
        for key in ("bash_allow", "env_allow"):
            self.f.policy.pins = (Pin("skill", {"guard": {key: []}}),)
            self.refused(self.decide(self.ev("Read", {"file_path": "/c/s/TG13/skill/a.py"}, **self.b)), "pin", key)

    def test_allowed_calls(self):
        for tool, inp in (("ToolSearch", {"query": "select:find"}), ("TodoWrite", {"todos": []}),
                          ("Read", {"file_path": "/c/s/TG13/skill/a.py"}),
                          ("Read", {"file_path": "/c/s/TG13/skill/notes/x.md"}),
                          ("Read", {"file_path": "/c/b/build-X-1.md"}),
                          ("Edit", {"file_path": "/c/s/TG13/skill/a.py"}), ("mcp__codesearch__status", {})):
            self.passed(self.decide(self.ev(tool, inp, **self.b)))
        v = self.passed(self.decide(self.ev("mcp__codesearch__commit", {"message": "--amend"}, **self.b)))
        self.assertEqual(v.updated["message"], "--amend")
        self.assertEqual(self.f.calls[-1][2]["message"], "--amend")

    def test_env_manager_does_not_unfence_a_builder(self):
        v = self.decide(self.ev("Bash", {"command": "echo hi"}, **self.b),
                        env={"OVERHAUL_LAUNCH": "manager", "OVERHAUL_ROLE": "manager"})
        self.refused(v, "shell", "`note`")


class ResolverTest(Base):
    def test_builder_with_no_meta_no_record_or_no_install_refused(self):
        b = {"agent_id": "a1", "agent_type": "builder"}
        self.refused(self.decide(self.ev("Read", {"file_path": "/x"}, **b)), "record")
        self.builder(agent_id="a2", use="toolu_gone")
        (self.guard / "toolu_gone.json").unlink()
        self.refused(self.decide(self.ev("Read", {"file_path": "/x"}, agent_id="a2", agent_type="builder")), "record")
        self.builder(agent_id="a3")
        self.refused(self.decide(self.ev("Read", {}, agent_id="a3", agent_type="builder"), install=None), "install")

    def test_a_record_fences_any_agent_type_and_the_row_names_the_type(self):
        b = self.builder(agent_type="general-purpose")
        self.refused(self.decide(self.ev("Bash", {"command": "ls"}, **b)), "shell")
        rows = (Row("h-builder", ("build",), "smith", ("build-",), True), *ROWS[1:])
        self.refused(self.decide(self.ev("Read", {}, agent_id="zz", agent_type="smith"), launches=rows), "record")
        r = sg.role_of(self.ev("Read", {}, agent_id="zz", agent_type="builder"), {}, self.install, self.guard,
                       "owner", self.f.seams(launches=rows))
        self.assertFalse(r.fenced)

    def test_transcribed_probe_events(self):
        """The 12-17 probe's table (guard-subagent-probe.md), until TG14 commits the raw events."""
        b = self.builder()
        env = {"OVERHAUL_LAUNCH": "manager", "OVERHAUL_ROLE": "manager"}
        table = [("Bash", {"command": "echo parent-1"}, {}, False),
                 ("Bash", {"command": "export OVERHAUL_ROLE=review; echo sub-1"}, b, True),
                 ("Bash", {"command": "echo gp-1"}, {"agent_id": "a3053b40d8eae105f",
                                                     "agent_type": "general-purpose"}, False),
                 ("Bash", {"command": "echo FENCEME sub-3"}, b, True)]
        for tool, inp, who, fenced in table:
            r = sg.role_of(self.ev(tool, inp, **who), env, self.install, self.guard, "owner", self.f.seams())
            self.assertEqual(r.fenced, fenced, (inp, who))
            self.assertEqual(r.role, "build" if fenced else "manager")

    def test_env_and_default_launches(self):
        seams = self.f.seams()
        manager = {"OVERHAUL_LAUNCH": "manager", "OVERHAUL_ROLE": "manager"}
        r = sg.role_of(self.ev("Read", {}, cwd="/wt/lane-F9"), manager, None, self.guard, "cloud", seams)
        self.assertEqual((r.role, r.fenced), ("manager", False))
        r = sg.role_of(self.ev("Read", {}), {"OVERHAUL_LAUNCH": "lane", "OVERHAUL_ROLE": "build"}, None,
                       self.guard, "cloud", seams)
        self.assertEqual((r.role, r.fenced), ("build", False))
        self.assertFalse(sg.role_of(self.ev("Read", {}), {}, None, self.guard, "owner", seams).fenced)
        for env in ({"OVERHAUL_LAUNCH": "nosuch", "OVERHAUL_ROLE": "x"}, {"OVERHAUL_LAUNCH": "manager",
                                                                         "OVERHAUL_ROLE": "build"}):
            self.refused(self.decide(self.ev("Read", {}), env=env), "launch")

    def test_cloud_pointer(self):
        claimed = Policy(role="build")
        self.f.pointers["sess1"] = (self.root / "wt" / "F9" / ".claude" / "write-limits.json", claimed)
        for cwd in ("/home/user/project-rebuild", "/home/user/wt/F9", "/"):
            r = sg.role_of(self.ev("Read", {}, cwd=cwd), {}, None, self.guard, "cloud", self.f.seams())
            self.assertEqual((r.role, r.policy, r.fenced), ("build", claimed, True))
        r = sg.role_of(self.ev("Read", {}, session_id="other"), {}, None, self.guard, "cloud", self.f.seams())
        self.assertEqual((r.role, r.policy_ref), ("cloud_setup", "setup"))
        v = self.decide(self.ev("mcp__codesearch__claim", {"kind": "build"}, session_id="other"), env={},
                        default="cloud")
        self.assertEqual((v.updated["session"], v.updated["policy"]), ("other", "setup"))

    def test_cloud_pointer_refusals(self):
        self.f.pointers["sess1"] = (self.root / "l.json", Policy(role="manager"))
        self.refused(self.decide(self.ev("Read", {}), env={}, default="cloud"), "launch", "manager")
        self.f.pointers["sess1"] = (self.root / "l.json", Policy(role="build"))
        self.f.refusals = {"claim": lambda a: "session pinned to build" if a["kind"] == "plan" else ""}
        self.refused(self.decide(self.ev("mcp__codesearch__claim", {"kind": "plan"}), env={}, default="cloud"),
                     "verb", "pinned")
        self.f.pointers["sess1"] = ValueError("a limits file save did not write")
        with self.assertRaises(ValueError):  # main turns it into exit 2 (MainTest)
            self.decide(self.ev("Read", {}), env={}, default="cloud")


class AgentGateTest(Base):
    def gate(self, prompt, kind="general-purpose", **kw):
        return self.decide(self.ev("Agent", {"prompt": prompt, "subagent_type": kind, **kw}))

    def test_brief_to_general_purpose_refused_in_every_form(self):
        for prompt in ("Read and do notes\\briefs\\build-X-1.md", f"do {self.briefs}/build-X-1.md now",
                       "run build-x-1", "# build-X-1 (dispatcher)\nRead: harness:x\n"):
            self.refused(self.gate(prompt), "agent-type", "build-x-1")
        self.passed(self.gate("review notes/briefs/desk-fix-86-82.md"))
        self.passed(self.gate("audit the tagger"))

    def test_builder_needs_exactly_one_brief_with_fresh_packet(self):
        self.brief("fix-Y-2")
        self.refused(self.gate("just code", "builder"), "agent-type", "0 briefs")
        self.refused(self.gate("build-X-1 then fix-Y-2", "builder"), "agent-type", "2 briefs")
        self.brief("build-Z-1", packet="")
        self.refused(self.gate("build-Z-1", "builder"), "packet")
        self.f.packet = "moved"
        self.refused(self.gate("build-X-1", "builder"), "packet")

    def test_probe_and_install_gate_the_builder(self):
        self.f.probe_why = "probe stale"
        self.refused(self.gate("build-X-1", "builder", run_in_background=True), "probe")
        self.f.probe_why = ""
        self.refused(self.decide(self.ev("Agent", {"prompt": "build-X-1", "subagent_type": "builder"}),
                                 install=None), "install")

    def test_fenced_caller_cannot_start_an_agent(self):
        b = self.builder()
        self.refused(self.decide(self.ev("Agent", {"prompt": "hi", "subagent_type": "general-purpose"}, **b)),
                     "agent-type")

    def test_gate_writes_the_record(self):
        self.passed(self.gate("Read and do notes/briefs/build-X-1.md", "builder"))
        save = next(c for c in self.f.calls if c[0] == "save")
        self.assertEqual(save[1], self.guard / "toolu_9.json")
        kw = save[2]
        self.assertEqual((kw["role"], kw["read"], kw["allowed"], kw["packet"]),
                         ("build", ("harness:notes/plans/x.md",), ("skill:a.py",), "abc123"))
        self.assertEqual(kw["roots"], (self.root / "sessions" / "sess1" / "build-x-1",))
        self.assertEqual(kw["lane_ref"], "refs/heads/wip/build-x-1")
        kind, ev = self.f.events[-1]
        self.assertEqual((kind, ev["brief"], ev["launch"]), ("launch", "build-x-1", "h-builder"))
        self.assertEqual(len(ev["record"]), 64)


class MainTest(Base):
    def run_main(self, event, seams):
        err = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))), mock.patch.object(sys, "stderr", err), \
                mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root / "cfg"), "OVERHAUL_LAUNCH": "",
                                             "OVERHAUL_ROLE": ""}):
            code = sg.main(["--state", str(self.root / "state"), "--trace", "t", "--default", "cloud"], seams)
        return code, err.getvalue()

    def test_refusal_exits_2_and_emits(self):
        code, err = self.run_main({"tool_name": "Bash", "tool_input": {"command": "git log"}, "session_id": "s"},
                                  self.f.seams())
        self.assertEqual(code, 2)
        self.assertIn("`log`", err)
        self.assertEqual(self.f.events[-1][1]["rule"], "search-guard:shell")

    def test_setup_error_exits_2(self):
        self.f.pointers["s"] = ValueError("a limits file save did not write")
        code, err = self.run_main({"tool_name": "Read", "tool_input": {}, "session_id": "s"}, self.f.seams())
        self.assertEqual(code, 2)
        self.assertIn("save did not write", err)
        code, _ = self.run_main({"tool_name": 7}, self.f.seams())
        self.assertEqual(code, 2)


class WrapperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sgw_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def command(self, script):
        entry = sg.settings(script, self.tmp / "state", self.tmp / "trace", "cloud", cloud=True)
        hook = entry["hooks"]["PreToolUse"][0]
        self.assertEqual(hook["matcher"], "*")
        return hook["hooks"][0]["command"]

    def test_settings_isolate_and_map_every_failure_to_2(self):
        self.assertIn(" -I -S ", sg.settings(Path("g.py"), Path("s"), Path("t"), "owner")["hooks"]["PreToolUse"][0]
                      ["hooks"][0]["command"])
        raiser = self.tmp / "raiser.py"
        raiser.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        for script in (raiser, SCRIPTS / "search_guard.py", self.tmp / "missing.py"):
            cmd = self.command(script)
            self.assertTrue(cmd.startswith("python3 -I -S "))
            done = subprocess.run(["sh", "-c", cmd], input='{"tool_name": "Read"}', capture_output=True, text=True,
                                  timeout=60, check=False)
            self.assertEqual(done.returncode, 2, done.stderr)

    def test_imports_under_isolation(self):
        code = f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import search_guard; print('ok')"
        done = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, timeout=60,
                              check=False, cwd=self.tmp)
        self.assertEqual(done.stdout.strip(), "ok", done.stderr)


if __name__ == "__main__":
    unittest.main()
