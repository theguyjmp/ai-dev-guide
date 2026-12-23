"""A stand-in for Claude Code in test_tabs.py: `--help`, `auth status`, and a session that writes its transcript, runs the
hooks of its --settings and, on the account the test names in FAKE_LIMITED, reports a usage limit and stays open."""
from __future__ import annotations

import json, os, subprocess, sys, time, uuid
from pathlib import Path

HELP = """Usage: claude [options] [command] [prompt]

Options:
  -c, --continue                        Continue the most recent conversation
  --dangerously-skip-permissions        Bypass all permission checks
  --mcp-config <configs...>             Load MCP servers
  --allowedTools, --allowed-tools <tools...>
      Tool names to allow
  --model <model>                       Model for the current session
  -r, --resume [value]                  Resume a conversation
  --settings <file-or-json>             Settings file
  -w, --worktree [name]                 A git worktree

Commands:
  mcp                                   Configure MCP servers
  plugin|plugins                        Manage plugins
"""
args, label = sys.argv[1:], os.environ.get("ACCOUNT_SWITCH_LABEL", "")
home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
if args == ["--help"]:
    print(HELP)
    sys.exit()
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": label not in os.environ.get("FAKE_SIGNED_OUT", "").split()}))
    sys.exit()

world = Path(os.environ["FAKE_WORLD"])
session = args[args.index("--resume") + 1] if "--resume" in args else str(uuid.uuid4())
hooks = json.loads(Path(args[args.index("--settings") + 1]).read_text(encoding="utf-8"))["hooks"]
transcript = home / "projects" / "D--w" / f"{session}.jsonl"
transcript.parent.mkdir(parents=True, exist_ok=True)


def fire(name: str, **more) -> None:
    for h in hooks[name][-1]["hooks"]:
        subprocess.run(h["command"], shell=True, check=True, text=True, input=json.dumps(
            {"session_id": session, "cwd": os.getcwd(), "hook_event_name": name, **more}))


fire("SessionStart")
with transcript.open("a", encoding="utf-8") as f:
    f.write(label + "\n")
run = {"label": label, "session": session, "args": args, "tab": os.environ["ACCOUNT_SWITCH_TAB"],
       "dialog": os.environ.get("CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG")}
(world / f"run-{time.time_ns()}-{os.getpid()}.json").write_text(json.dumps(run), encoding="utf-8")
if label in os.environ.get("FAKE_LIMITED", "").split():
    while len(list(world.glob("run-*"))) < int(os.environ["FAKE_TOGETHER"]):  # every tab is up before any hits it
        time.sleep(0.05)
    fire("StopFailure", error="rate_limit", last_assistant_message="You've hit your weekly limit \u00b7 resets 5am")
    time.sleep(120)  # the open session at its limit; the launcher ends it
