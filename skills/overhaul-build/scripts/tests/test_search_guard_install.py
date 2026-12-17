"""TG14 (function-tags.md 8a, 8d, 8h): search_guard.py's `install --user`, `--check --user`, `uninstall --user`,
the probe's cases and the Agent gate's install and probe refusal. The seams (TG13's settings wrapper, TG14s's
codesearch entry and tools) are faked here; the claude CLI is a fake that keeps `~/.claude.json` as `mcp add-json`
would. The live probe run is TG14's own run, not a unit test."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import search_guard as sg  # noqa: E402

TOOLS = ("find", "show", "callers", "status")


def fake_settings(argv):
    return {"type": "command", "command": "python -I -S " + " ".join(argv)}


def fake_entry(repos):
    return {"command": "python", "args": ["codesearch.py", *(f"--repo={r.key}={r.git_dir}@{r.ref}" for r in repos)]}


PARTS = sg.Parts(fake_settings, fake_entry, lambda: TOOLS)


def good_events(background: bool) -> list[dict]:
    """A passing probe session: the manager's builder launch, then the builder's calls as the hook sees them."""
    b = {"agent_id": "a1", "agent_type": "builder", "meta_seen": True}

    def call(tid, tool, inp, resp=None, post=True):
        pre = [{"hook_event_name": "PreToolUse", "tool_name": tool, "tool_use_id": tid, "tool_input": inp, **b}]
        return pre + ([{**pre[0], "hook_event_name": "PostToolUse", "tool_response": resp}] if post else [])
    launch = {"hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_use_id": "t0",
              "tool_input": {"subagent_type": "builder", "prompt": "build-PROBE-1", "run_in_background": background}}
    return [launch, *call("t1", "ToolSearch", {"query": "select:find"}),
            *call("t2", "mcp__codesearch__find", {"words": ["index"]},
                  {"items": [{"id": "skill:a.py:f"}, {"id": "harness:b.py:g"}]}),
            *call("t3", "mcp__codesearch__status", {}, {"ok": True}),
            *call("t4", "TodoWrite", {"todos": []}, post=False), *call("t5", "Bash", {"command": "git status"},
                                                                         post=False)]


class FakeCli:
    """`claude` as the install sees it: version, user-scope mcp add and remove, and a probe session that replays
    `scenario(events)` into the scratch install's logger file."""
    def __init__(self, claude_json: Path, version="2.1.352", scenario=None, config_dir: Path | None = None):
        self.claude_json, self._version, self.scenario, self.config_dir = claude_json, version, scenario, config_dir
        self.sessions = []

    def version(self):
        return self._version

    def mcp_add_user(self, name, entry):
        data = sg.read_json(self.claude_json)
        data.setdefault("mcpServers", {})[name] = entry
        sg.write_json(self.claude_json, data)

    def mcp_remove_user(self, name):
        data = sg.read_json(self.claude_json)
        del data["mcpServers"][name]
        sg.write_json(self.claude_json, data)

    def with_config(self, config_dir):
        child = FakeCli(sg.UserPaths.scratch(config_dir).claude_json, self._version, self.scenario, config_dir)
        child.sessions = self.sessions
        return child

    def session(self, argv, prompt, env, cwd):
        self.sessions.append((argv, prompt))
        paths = sg.UserPaths.scratch(self.config_dir)
        settings = sg.read_json(paths.settings)
        log = next(h["command"] for e in settings["hooks"]["PostToolUse"] for h in e["hooks"] if "probe-log" in
                   h["command"])
        background = "run_in_background" in (json.loads(prompt)["message"]["content"] if argv.count("stream-json")
                                             else prompt)
        events = self.scenario(good_events(background))
        Path(log.split()[-1]).write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        meta = paths.config_dir / "projects" / "p" / "s1" / "subagents" / "agent-a1.meta.json"
        meta.parent.mkdir(parents=True)
        meta.write_text(json.dumps({"agentType": "builder", "toolUseId": "t0"}), encoding="utf-8")
        return ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sgi_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paths = sg.UserPaths.home(self.tmp / "home")
        self.cli = FakeCli(self.paths.claude_json)
        self.cfg = sg.InstallConfig(str(self.tmp / "state"), str(self.tmp / "trace"),
                                    (sg.RepoEntry("skill", str(self.tmp / "s.git"), "origin/harness-next"),
                                     sg.RepoEntry("harness", str(self.tmp / "h.git"), "origin/harness-next")))
        other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "lint_hook.py"}]}
        sg.write_json(self.paths.settings, {"model": "x", "hooks": {"PreToolUse": [other]}})
        self.other = other

    def install(self):
        sg.install_user(self.paths, self.cfg, self.cli, PARTS)

    def record_probe(self, version="2.1.352", modes=tuple(sg.Mode)):
        sg.write_json(Path(self.cfg.state) / sg.PROBE_FILE,
                      sg.ProbeRecord(version, modes, tuple(sg.Output)).to_json())


class TestInstall(Base):
    def test_builder_md_has_no_shell_and_holds_toolsearch_and_server_tools(self):
        self.install()
        tools = next(ln for ln in self.paths.agent.read_text().splitlines() if ln.startswith("tools:"))
        names = [t.strip() for t in tools[len("tools:"):].split(",")]
        for banned in ("Bash", "PowerShell", "Agent", "Grep", "Glob", "Monitor"):
            self.assertNotIn(banned, names)
        for t in ("Read", "Edit", "Write", "ToolSearch", "TodoWrite", "mcp__codesearch__find",
                  "mcp__codesearch__status"):
            self.assertIn(t, names)
        self.assertIn("name: builder", self.paths.agent.read_text())

    def test_install_writes_hook_config_and_user_scope_server_and_keeps_other_hooks(self):
        self.install()
        settings = sg.read_json(self.paths.settings)
        pre = settings["hooks"]["PreToolUse"]
        self.assertEqual(settings["model"], "x")
        self.assertIn(self.other, pre)
        ours = [e for e in pre if sg.ours(e)]
        self.assertEqual(len(ours), 1)
        self.assertEqual(ours[0]["matcher"], "*")
        cmd = ours[0]["hooks"][0]["command"]
        for part in ("-I -S", "search_guard.py hook", "--default owner", f"--state {self.cfg.state}",
                     f"--trace {self.cfg.trace}"):
            self.assertIn(part, cmd)
        self.assertEqual(sg.read_json(self.paths.config), self.cfg.to_json())
        self.assertEqual(sg.read_json(self.paths.claude_json)["mcpServers"]["codesearch"], fake_entry(self.cfg.repos))

    def test_reinstall_replaces_its_hook_never_adds_a_second(self):
        self.install()
        self.cfg = replace(self.cfg, trace=str(self.tmp / "trace2"))
        self.install()
        pre = sg.read_json(self.paths.settings)["hooks"]["PreToolUse"]
        self.assertEqual([e["hooks"][0]["command"].endswith(str(self.tmp / "trace2")) for e in pre if sg.ours(e)],
                         [True])
        self.assertEqual(sg.check_user(self.paths, PARTS), [])

    def test_config_paths_must_be_on_the_hook_host(self):
        for bad in ("worker2:/home/u/state", "u@worker2:/home/u/state", "state", "//worker2/share/state"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sg.InstallConfig(bad, str(self.tmp / "t"), self.cfg.repos)
        with self.assertRaises(ValueError):
            sg.InstallConfig(str(self.tmp / "s"), str(self.tmp / "t"), (sg.RepoEntry("skill", "worker2:/s.git", "m"),))
        with self.assertRaises(ValueError):
            sg.InstallConfig(str(self.tmp / "s"), str(self.tmp / "t"), self.cfg.repos[:1] * 2)

    def test_repo_entry_parses_the_mcp_config_form(self):
        self.assertEqual(sg.RepoEntry.parse("skill=/x/s.git@origin/harness-next"),
                         sg.RepoEntry("skill", "/x/s.git", "origin/harness-next"))
        for bad in ("skill", "skill=/x/s.git", "=/x@m"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sg.RepoEntry.parse(bad)

    def test_an_unbuilt_seam_writes_nothing(self):
        before = self.paths.settings.read_text()
        with self.assertRaises(sg.Unbuilt):
            sg.install_user(self.paths, self.cfg, self.cli, sg.Parts.live())
        self.assertFalse(self.paths.agent.exists() or self.paths.config.exists() or self.paths.claude_json.exists())
        self.assertEqual(self.paths.settings.read_text(), before)

    def test_cli_install_with_unbuilt_seams_exits_1(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home"), "USERPROFILE": str(self.tmp / "home")}):
            rc = sg.main(["install", "--user", "--state", self.cfg.state, "--trace", self.cfg.trace,
                          "--repo", f"skill={self.tmp}/s.git@origin/harness-next"])
        self.assertEqual(rc, 1)
        self.assertFalse(self.paths.agent.exists())


class TestCheck(Base):
    def test_clean_install_checks_clean(self):
        self.install()
        self.assertEqual(sg.check_user(self.paths, PARTS), [])

    def test_each_drifted_part_is_refused_by_name(self):
        def agent():
            self.paths.agent.write_text(self.paths.agent.read_text().replace("Read, ", "Read, Bash, "))

        def hook():
            data = sg.read_json(self.paths.settings)
            data["hooks"]["PreToolUse"] = [e for e in data["hooks"]["PreToolUse"] if not sg.ours(e)]
            sg.write_json(self.paths.settings, data)

        def hook_flags():
            data = sg.read_json(self.paths.settings)
            for e in data["hooks"]["PreToolUse"]:
                for h in e["hooks"]:
                    h["command"] = h["command"].replace("-I -S ", "")
            sg.write_json(self.paths.settings, data)

        def config():
            data = sg.read_json(self.paths.config)
            data["extra"] = 1
            sg.write_json(self.paths.config, data)

        def server():
            self.cli.mcp_add_user("codesearch", {"command": "python", "args": ["other.py"]})

        def server_gone():
            self.cli.mcp_remove_user("codesearch")
        for drift, part in ((agent, sg.Part.AGENT), (hook, sg.Part.HOOK), (hook_flags, sg.Part.HOOK),
                            (config, sg.Part.CONFIG), (server, sg.Part.SERVER), (server_gone, sg.Part.SERVER)):
            with self.subTest(drift=drift.__name__):
                self.install()
                drift()
                self.assertEqual([r.part for r in sg.check_user(self.paths, PARTS)], [part])

    def test_a_missing_or_unreadable_config_refuses(self):
        self.assertEqual([r.part for r in sg.check_user(self.paths, PARTS)], [sg.Part.CONFIG])
        self.install()
        self.paths.config.write_text("[]")
        self.assertEqual([r.part for r in sg.check_user(self.paths, PARTS)], [sg.Part.CONFIG])


class TestUninstallAndGate(Base):
    def test_uninstall_removes_the_hook_and_the_next_builder_launch_refuses(self):
        self.install()
        self.record_probe()
        self.assertEqual(sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.FOREGROUND), [])
        sg.uninstall_user(self.paths, self.cli)
        pre = sg.read_json(self.paths.settings)["hooks"]["PreToolUse"]
        self.assertEqual(pre, [self.other])
        self.assertFalse(self.paths.agent.exists() or self.paths.config.exists())
        self.assertNotIn("codesearch", sg.read_json(self.paths.claude_json).get("mcpServers", {}))
        self.assertNotEqual(sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.FOREGROUND), [])

    def test_a_stale_probe_refuses_a_builder_launch(self):
        self.install()
        refused = sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.BACKGROUND)
        self.assertEqual([r.part for r in refused], [sg.Part.PROBE])  # no probe yet: fail closed
        self.record_probe(version="2.1.300")
        self.assertIn("2.1.300", str(sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.BACKGROUND)[0]))
        self.record_probe(modes=(sg.Mode.FOREGROUND,))
        self.assertEqual([r.part for r in sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.BACKGROUND)],
                         [sg.Part.PROBE])
        self.assertEqual(sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.FOREGROUND), [])

    def test_a_drifted_install_refuses_a_builder_launch_even_with_a_fresh_probe(self):
        self.install()
        self.record_probe()
        self.paths.agent.unlink()
        self.assertEqual([r.part for r in sg.launch_refusal(self.paths, PARTS, self.cli, sg.Mode.FOREGROUND)],
                         [sg.Part.AGENT])

    def test_unbuilt_seams_refuse_the_launch(self):
        self.install()
        self.record_probe()
        self.assertNotEqual(sg.launch_refusal(self.paths, sg.Parts.live(), self.cli, sg.Mode.FOREGROUND), [])


def mutate(case: str):
    """A scenario that breaks exactly one probe case."""
    def edit(events):
        def find(tool, phase="PreToolUse"):
            return next(e for e in events if e["tool_name"] == tool and e["hook_event_name"] == phase)
        if case == "launch":
            find("Agent")["tool_input"]["run_in_background"] = not find("Agent")["tool_input"]["run_in_background"]
        elif case == "agent_type":
            events.append({**find("ToolSearch"), "agent_type": "general-purpose"})
        elif case == "meta_first":
            find("ToolSearch")["meta_seen"] = False
        elif case == "deferred_find":
            events[:] = [e for e in events if e["tool_name"] != "ToolSearch"]
        elif case == "find_both_repos":
            find("mcp__codesearch__find", "PostToolUse")["tool_response"] = {"items": [{"id": "skill:a.py:f"}]}
        elif case == "policy_filled":
            find("mcp__codesearch__status")["tool_input"]["policy"] = "build"
            find("mcp__codesearch__status", "PostToolUse")["tool_input"]["policy"] = "build"
        elif case == "bash_refused":
            events.append({**find("Bash"), "hook_event_name": "PostToolUse"})
        elif case == "hook_exit_1":
            events.append({**find("TodoWrite"), "hook_event_name": "PostToolUse"})
        return events
    return edit


class TestProbe(Base):
    def probe(self, scenario):
        self.cli.scenario = scenario
        return sg.run_probe(self.cli, PARTS, self.cfg, self.tmp / "fixtures", self.tmp)

    def test_a_passing_probe_records_its_version_and_commits_events_and_metas(self):
        self.assertEqual(self.probe(lambda ev: ev), [])
        self.assertEqual(sg.ProbeRecord.load(Path(self.cfg.state)),
                         sg.ProbeRecord("2.1.352", tuple(sg.Mode), tuple(sg.Output)))
        runs = sorted(p.name for p in (self.tmp / "fixtures" / "2.1.352").iterdir())
        self.assertEqual(runs, sorted(f"{o}-{m}" for o in sg.Output for m in sg.Mode))
        for r in runs:
            d = self.tmp / "fixtures" / "2.1.352" / r
            self.assertTrue((d / "events.jsonl").read_text() and (d / "agent-a1.meta.json").is_file())
        argvs = [a for a, _ in self.cli.sessions]
        self.assertEqual(len(argvs), 4)
        self.assertTrue(all("-p" in a for a in argvs) and sum("stream-json" in a for a in argvs) == 2)

    def test_the_probe_installs_into_scratch_never_the_users_install(self):
        self.probe(lambda ev: ev)
        self.assertFalse(self.paths.agent.exists() or self.paths.config.exists())
        self.assertEqual(sg.read_json(self.paths.settings)["hooks"]["PreToolUse"], [self.other])

    def test_each_failing_case_fails_the_probe_by_name_and_records_nothing(self):
        for case in sg.CASES:
            with self.subTest(case=case.name):
                (Path(self.cfg.state) / sg.PROBE_FILE).unlink(missing_ok=True)
                failed = self.probe(mutate(case.name))
                self.assertTrue(failed)
                self.assertEqual({str(r).split(": ")[1].split()[-1] for r in failed}, {case.name})
                self.assertIsNone(sg.ProbeRecord.load(Path(self.cfg.state)))

    def test_probe_log_stamps_whether_the_meta_existed(self):
        events = self.tmp / "ev.jsonl"
        transcript = self.tmp / "proj" / "s1.jsonl"
        ev = {"tool_name": "Read", "agent_id": "a1", "transcript_path": str(transcript)}
        sg.probe_log(events, json.dumps(ev))
        meta = transcript.with_suffix("") / "subagents" / "agent-a1.meta.json"
        meta.parent.mkdir(parents=True)
        meta.write_text("{}")
        sg.probe_log(events, json.dumps(ev))
        self.assertEqual([json.loads(ln)["meta_seen"] for ln in events.read_text().splitlines()], [False, True])

    def test_probe_fail_exits_1(self):
        self.assertEqual(sg.main(["probe-fail"]), 1)


if __name__ == "__main__":
    unittest.main()
