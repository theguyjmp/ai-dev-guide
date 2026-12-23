"""tabs and shared_home: the shared folder and what deleting it leaves alone, the first-start answers, Claude Code's
arguments across a switch, the watch loop, and a dry run: two real launchers at once on a fake claude at its limit.

Usage: py -3 tests/test_tabs.py"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, threading, time
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import account_switch as A  # noqa: E402
import shared_home as H  # noqa: E402
import tabs as T  # noqa: E402

sys.path.append(str(HERE.parents[2] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

SID = "00000000-0000-4000-8000-000000000000"
LIMIT = {"session_id": SID, "error": "rate_limit", "last_assistant_message": "You've hit your weekly limit \u00b7 resets 5am"}
FAKE = HERE / "fake_claude.py"
HELP = subprocess.run([sys.executable, str(FAKE), "--help"], capture_output=True, text=True).stdout
KINDS = T.options(HELP)
A.POLL_S = 0.02
quiet = lambda *_: None  # noqa: E731


class Home:
    """A throwaway home folder with an owner's ~/.claude, a login beside it, and the accounts main (it) and b."""

    def __enter__(self) -> "Home":
        self.root = Path(tempfile.mkdtemp())
        self.old = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = str(self.root)
        self.main, self.b = self.root / ".claude", self.root / ".claude-b"
        (self.main / "skills" / "one").mkdir(parents=True)
        (self.main / "skills" / "one" / "SKILL.md").write_text("skill")
        for name in ("settings.json", "CLAUDE.md", ".credentials.json"):
            (self.main / name).write_text(f'{{"of": "main {name}"}}')
        self.state = self.root / ".claude.json"
        self.state.write_text(json.dumps({"oauthAccount": {"accountUuid": "u-main"}, "mcpServers": {"m": {"command": "x"}},
                                          "projects": {"D:/w": {"hasTrustDialogAccepted": True, "lastCost": 3},
                                                       "D:/no": {"hasTrustDialogAccepted": False}}}))
        self.config = self.root / "tabs.json"
        self.config.write_text(json.dumps({"pool": "st/pool.json", "tabs": True}))
        self.cfg = A.Config.read(self.config)
        A.Pool([A.Account("main", "~/.claude"), A.Account("b", "~/.claude-b")], current="main").save(self.cfg.pool)
        return self

    def __exit__(self, *_) -> None:
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        if self.b.exists():
            H.delete(self.b)
        shutil.rmtree(self.root)


# ---------------------------------------------------------------- one home
with Home() as h:
    (h.b / "plans").mkdir(parents=True)
    (h.b / "plans" / "own.md").write_text("b's own")
    left = H.share(h.b)
    check("share: the owner's folders and settings are b's too", H.same(h.b / "skills", h.main / "skills")
          and H.same(h.b / "settings.json", h.main / "settings.json"), left)
    check("share: CLAUDE.md is the documented import", (h.b / "CLAUDE.md").read_text().strip() == "@~/.claude/CLAUDE.md")
    check("share: the login is never shared", not (h.b / ".credentials.json").exists() and not (h.b / ".claude.json").exists())
    check("share: a real folder stays and is reported", (h.b / "plans" / "own.md").exists() and len(left) == 1
          and "plans" in left[0], left)
    check("share: again changes nothing", H.share(h.b) == left)
    check("share: ~/.claude itself is left alone", H.share(h.main) == [] and not H.is_link(h.main / "skills"))

    (h.b / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "u-b"}}))
    before = h.state.read_bytes()
    check("seed writes once", H.seed(h.b, [h.main]) and not H.seed(h.b, [h.main]))
    got = json.loads((h.b / ".claude.json").read_text())
    check("seed: trust given on this machine comes along, the login and the rest stay apart", got == {
        "oauthAccount": {"accountUuid": "u-b"}, "hasCompletedOnboarding": True,
        "projects": {"D:/w": {"hasTrustDialogAccepted": True}}}, got)
    check("seed: ~/.claude.json is never written", not H.seed(h.main, [h.b]) and h.state.read_bytes() == before)
    check("mcp servers go by reference, only to another account", H.mcp_args(h.b) == ["--mcp-config", str(h.state)]
          and H.mcp_args(h.main) == [])

    t = h.main / "projects" / "D--w" / f"{SID}.jsonl"
    (t.parent / SID).mkdir(parents=True)
    t.write_text("line\n")
    check("carry: a shared projects folder is not copied onto itself", A.carry(SID, h.main, h.b) is not None
          and t.read_text() == "line\n" and H.same(h.b / t.relative_to(h.main), t))

    H.delete(h.b)
    check("delete: b is gone, everything behind its links stays", not h.b.exists() and t.exists()
          and (h.main / "skills" / "one" / "SKILL.md").exists() and (h.main / "settings.json").exists())
    H.link(h.main, h.b)
    try:
        H.delete(h.b)
        refused = False
    except ValueError:
        refused = True
    check("delete: a folder that leads to ~/.claude is refused", refused and (h.main / "settings.json").exists())
    H.unlink(h.b)

# ---------------------------------------------------------------- Claude Code's arguments
check("options: flag, one, optional, many, aliases", [KINDS.get(k) for k in ("-c", "--model", "--resume", "-r", "--mcp-config",
      "--allowed-tools", "--allowedTools")] == ["", "1", "?", "?", "*", "*", "*"], KINDS)
check("commands: with aliases", T.commands(HELP) == {"mcp", "plugin", "plugins"}, T.commands(HELP))
for name, args, want in (
        ("model and flags stay, the prompt goes", ["--model", "opus", "--dangerously-skip-permissions", "fix it"],
         ["--model", "opus", "--dangerously-skip-permissions"]),
        ("the old session goes", ["--resume", "old", "--model=opus"], ["--model=opus"]),
        ("--continue and a prompt", ["-c", "go on"], []),
        ("many values", ["--allowedTools", "Bash", "Read", "--model", "opus"], ["--allowedTools", "Bash", "Read", "--model", "opus"]),
        ("an unknown flag before an option", ["--new-flag", "--model", "opus", "hi"], ["--new-flag", "--model", "opus"]),
        ("a worktree is not made again", ["-w", "tree", "hi"], []),
        ("a prompt behind --", ["--model", "opus", "--", "-odd prompt"], ["--model", "opus"])):
    check(f"resume arguments: {name}", T.resume_args(args, KINDS, SID) == [*want, "--resume", SID],
          T.resume_args(args, KINDS, SID))
rest, user = T.take_settings(["--settings", '{"hooks": {"StopFailure": [1]}, "model": "x"}', "hi"], Path("."))
with tempfile.TemporaryDirectory() as d:
    s = json.loads(T.tab_settings(Path(d), user).read_text(encoding="utf-8"))
    check("the user's --settings are kept beside the tab's hooks", rest == ["hi"] and s["model"] == "x"
          and s["hooks"]["StopFailure"][0] == 1 and len(s["hooks"]["StopFailure"]) == 2 and "SessionStart" in s["hooks"], s)


# ---------------------------------------------------------------- the watch loop
class Child:
    """A session that stays open until it is ended.
    """
    returncode = None

    def poll(self):
        return self.returncode


def tab_of(h: Home) -> T.Tab:
    tab = T.Tab("t1", A.drivelock.me(), str(h.root), "main")
    tab.folder(h.cfg).mkdir(parents=True)
    tab.save(h.cfg)
    return tab


def watching(h: Home, tab: T.Tab, ready) -> tuple:
    """Runs the watch loop beside the test. -> (thread, its result, the child)."""
    child, got = Child(), []
    r = T.Runner(end=lambda c: setattr(c, "returncode", -1), ready=ready, log=quiet)
    th = threading.Thread(target=lambda: got.append(T.watch(h.cfg, tab, A.Pool.load(h.cfg.pool).get("main"), child, r)))
    th.start()
    return th, got, child


with Home() as h:
    T.RECHECK_S, free = 0.05, []
    tab = tab_of(h)
    th, got, child = watching(h, tab, lambda a: a.label in free)
    T.write(tab.folder(h.cfg) / "StopFailure.json", json.dumps({**LIMIT, "error": "server_error"}))
    time.sleep(0.2)
    check("another failure marks nothing", child.poll() is None and not A.Pool.load(h.cfg.pool).limits)
    T.write(tab.folder(h.cfg) / "StopFailure.json", json.dumps(LIMIT))
    time.sleep(0.3)
    check("no other account free: marked, and the session stays open", child.poll() is None
          and A.limited(A.Pool.load(h.cfg.pool), "main", time.time()))
    T.write(tab.folder(h.cfg) / "UserPromptSubmit.json", json.dumps({"session_id": SID}))
    free.append("b")
    time.sleep(0.3)
    check("a newer prompt ends the hold: a working session is never cut", child.poll() is None)
    T.write(tab.folder(h.cfg) / "StopFailure.json", json.dumps(LIMIT))
    th.join(5)
    check("an account came free: the tab goes on with it", child.poll() == -1 and got[0][0].label == "b" and got[0][1]
          and A.Pool.load(h.cfg.pool).current == "b", got)

with Home() as h:
    tab, said = tab_of(h), []
    th, got, child = watching(h, tab, lambda a: True)
    os.environ[T.TAB_ENV] = tab.id
    yes = lambda a: True  # noqa: E731
    check("move refuses an unknown label", T.cmd_move(h.cfg, ["nope"], said.append, yes) == 1)
    check("move refuses an account not signed in", T.cmd_move(h.cfg, ["b"], said.append, lambda a: False) == 1)
    check("move from inside the tab", T.cmd_move(h.cfg, ["b"], said.append, yes) == 0, said)
    del os.environ[T.TAB_ENV]
    th.join(5)
    check("move: the tab goes on with b, no limit marked", got and got[0][0].label == "b" and not got[0][1]
          and not A.Pool.load(h.cfg.pool).limits and A.Pool.load(h.cfg.pool).current == "main", got)
    dead = T.Tab("dead", "999999 1", ".", "b")
    dead.folder(h.cfg).mkdir()
    dead.save(h.cfg)
    check("a dead launcher's tab is dropped", [t.id for t in T.live_tabs(h.cfg)] == ["t1"] and not dead.folder(h.cfg).exists())

# ---------------------------------------------------------------- use, login, check
with Home() as h:
    said, ran, signed = [], [], {"main"}

    def run(argv, env=None, **_):
        ran.append((argv[1:], env["ACCOUNT_SWITCH_LABEL"], env.get("CLAUDE_CONFIG_DIR", "")))
        return SimpleNamespace(stdout=json.dumps({"loggedIn": env["ACCOUNT_SWITCH_LABEL"] in signed}), returncode=0)

    cmd = lambda c, **k: A.cmd_accounts(h.cfg, Namespace(cmd=c, **k), run=run, log=said.append)  # noqa: E731
    check("use refuses an account not signed in", cmd("use", label="b") == 1 and A.Pool.load(h.cfg.pool).current == "main")
    check("check names the pool's own login command", cmd("check") == 1 and "NOT SIGNED IN b: login b" in said, said)
    check("login runs in the account's own folder", cmd("login", label="b") == 0
          and ran[-1] == (["auth", "login"], "b", str(h.b)), ran[-1])
    signed.add("b")
    check("use: the next sessions start on b", cmd("use", label="b") == 0 and A.Pool.load(h.cfg.pool).current == "b")
    with A.Pool.edit(h.cfg.pool) as pool:
        A.mark(pool, "main", time.time() + 99, "limit")
    check("use refuses a limited account", cmd("use", label="main") == 1 and A.Pool.load(h.cfg.pool).current == "b")
    check("use and login refuse an unknown label", cmd("use", label="x") == 1 and cmd("login", label="x") == 1)

# ---------------------------------------------------------------- the launcher files
with Home() as h:
    said = []
    check("launcher: written", T.cmd_launcher(h.config, ["zz-tab", str(h.root / "bin")], said.append) == 0, said)
    text = (h.root / "bin" / "zz-tab").read_text()
    check("launcher: names this script, the config and tab", "account_switch.py" in text and 'tabs.json" tab "$@"' in text, text)
    (h.root / "bin" / "other").write_text("someone else's")
    check("launcher: never over another program's file", T.cmd_launcher(h.config, ["other", str(h.root / "bin")], said.append) == 1
          and T.cmd_launcher(h.config, ["git", str(h.root / "bin")], said.append) == 1)

# ---------------------------------------------------------------- dry run: two launchers at once, both at the limit
with Home() as h:
    (h.b / "x").mkdir(parents=True)
    (h.b / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "u-b"}}))
    (h.root / "world").mkdir()
    T.cmd_launcher(h.config, ["zz-tab", str(h.root / "bin")], quiet)
    fake = h.root / "bin" / ("claude.cmd" if os.name == "nt" else "claude")
    fake.write_text(f'@"{sys.executable}" "{FAKE}" %*\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    fake.chmod(0o755)
    system = [os.path.join(os.environ["SystemRoot"], "System32")] if os.name == "nt" else ["/usr/bin", "/bin"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")} | {  # no real claude on this PATH
        "PATH": os.pathsep.join([str(fake.parent), os.path.dirname(shutil.which("py") or sys.executable), *system]),
        "FAKE_WORLD": str(h.root / "world"), "FAKE_LIMITED": "main", "FAKE_TOGETHER": "2"}
    launcher = [str(h.root / "bin" / ("zz-tab.cmd" if os.name == "nt" else "zz-tab"))]
    tabs = [subprocess.Popen([*launcher, "--model", m, "say hi"], cwd=h.root, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for m in ("m1", "m2")]
    out = [t.communicate(timeout=120)[0] for t in tabs]
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((h.root / "world").glob("run-*"))]
    by_tab = {}
    for r in runs:
        by_tab.setdefault(r["tab"], []).append(r)
    check("dry run: both tabs end well", [t.returncode for t in tabs] == [0, 0], out)
    check("dry run: each tab ran on main, then on b, in its own session", len(by_tab) == 2 and all(
        [r["label"] for r in rs] == ["main", "b"] and rs[0]["session"] == rs[1]["session"] for rs in by_tab.values())
        and len({r["session"] for r in runs}) == 2, runs, out)
    check("dry run: b resumes with the same options and goes on by itself", all(
        rs[1]["args"][-5:] == ["--model", rs[0]["args"][-2], "--resume", rs[0]["session"], A.CONTINUE]
        and "--mcp-config" in rs[1]["args"] and rs[1]["dialog"] == "1" for rs in by_tab.values()), runs)
    check("dry run: one transcript per conversation, in the shared folder", all(
        (h.main / "projects" / "D--w" / f"{rs[0]['session']}.jsonl").read_text().split() == ["main", "b"]
        for rs in by_tab.values()), [(f, f.read_text()) for f in h.root.rglob("*.jsonl")], out)
    pool = A.Pool.load(h.cfg.pool)
    check("dry run: main is marked, b is current, no tab is left", A.limited(pool, "main", time.time())
          and pool.current == "b" and T.live_tabs(h.cfg) == [] and "main" in pool.limits and "b" not in pool.limits)
done()
