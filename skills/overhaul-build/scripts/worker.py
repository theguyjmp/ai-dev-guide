"""worker.py: how drive.py launches a `claude -p` worker lean, and watches its event stream.

Lean launch. A worker gets only what its role needs: no user or global CLAUDE.md, no auto-memory, no skills list,
no MCP servers and a short tool list. The project's own rules reach it through its brief. The `project` setting
source stays, so the worktree's lint hook (.claude/settings.json) still loads. Prompt caching is untouched.
Measured on the pilot project (2026-11-09): the first call of a default worker carried 37.5k tokens of fixed context before
it read anything, 48% of all replayed context.

Streamed output. Workers write `--output-format stream-json --verbose`, one JSON event per line. Stream reads the new
lines as they arrive and keeps the age of the last event, the turn count, the tokens so far and the last tool run;
drive.py writes them to .overhaul/runs/<run>.progress and kills a worker with no event for [harness]
worker_idle_min minutes (default 10). The last line of the stream is the same `result` object `--output-format
json` writes, so drive.read_result reads both.

Detached launch. `py -3 worker.py --mem GB --rc FILE -- cmd...` is how drive.py starts a local builder outside its own
kill-on-close job: the launcher puts itself in a new job with the same per-process memory cap (memcap.cap_self, kill on
close, so killing the launcher's pid kills its builder tree), runs cmd with the inherited stdout and stderr, writes
cmd's exit code to FILE and exits with it. A drive that restarts reads FILE for a builder it re-adopted (pilot
2026-11-09: 73 of 248 builds were killed by drive restarts).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import cache
from pathlib import Path

BUILD_TOOLS = "Read,Edit,Write,Bash,Grep,Glob"  # builders, conflict and fix passes, plan fixes
READ_TOOLS = "Read,Grep,Glob,Bash"  # reviewers, verifiers, auditors: they write their one file with a script
LEAN_ENV = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
LEAN_MARK = "--strict-mcp-config"  # a command carrying it is a lean claude worker and gets LEAN_ENV
STREAM = ["--output-format", "stream-json", "--verbose"]
IDLE_MIN = 10.0
PROGRESS_EVERY_S = 5.0


class Role(StrEnum):
    """Every pass a launcher starts, the one role list (function-tags plan 8a): the fence, lean_flags and the launch
    registry read it. A str value, so a role read from a toml, an env var or a hook event compares equal to it.

    tags: role, worker, pass, fence, permission, policy, enum, launch, agent, session
    """
    build = "build"
    conflict = "conflict"
    fix = "fix"
    plan_fix = "plan_fix"
    plan = "plan"
    feasibility = "feasibility"
    review = "review"
    verify = "verify"
    polish_review = "polish_review"
    polish_verify = "polish_verify"
    polish_audit = "polish_audit"
    arch_audit = "arch_audit"
    proof = "proof"
    manager = "manager"
    audit = "audit"
    owner = "owner"
    cloud_setup = "cloud_setup"

    @classmethod
    def fenced(cls) -> frozenset[Role]:
        """The roles a write policy may carry (write_guard.save refuses the rest). Whether a session is fenced is its
        launch row's `fence`, never its role alone.

        tags: fence, role, policy, permission, write, guard, security, sandbox, restrict, limit
        """
        return frozenset({cls.build, cls.conflict, cls.fix, cls.plan_fix, cls.plan, cls.cloud_setup})

    @classmethod
    def read_only(cls) -> tuple[Role, ...]:
        """The reviewer, verifier and auditor roles: Read, Grep, Glob and Bash, no Edit or Write (lean_flags).

        tags: role, review, verify, audit, read, tools, permission, worker, lean, restrict
        """
        return (cls.review, cls.verify, cls.polish_review, cls.polish_verify, cls.polish_audit, cls.arch_audit,
                cls.proof)


READ_ROLES = Role.read_only()


class RoleSource(StrEnum):
    """Where search_guard.role_of reads a launch's role: the subagent's agent_type, a cloud claim, the env pair
    spawn_env sets, or the install's default launch.

    tags: role, source, launch, resolve, hook, agent, env, claim, default, enum
    """
    agent_type = "agent_type"
    claim = "claim"
    env = "env"
    default = "default"


class Store(StrEnum):
    """Where a launch's write policy lives: an H record in the guard folder, a worktree limits file, or none.

    tags: store, policy, record, limits, file, launch, fence, persist, storage, enum
    """
    h_record = "h_record"
    limits_file = "limits_file"
    none = "none"


class Search(StrEnum):
    """How a launch's session gets the codesearch server: a user-scope entry, `--mcp-config` on its argv, the
    product's tracked .mcp.json, or none (a session given no file tool).

    tags: search, codesearch, mcp, registration, launch, config, server, tool, session, enum
    """
    user_scope = "user_scope"
    argv = "argv"
    product_mcp = "product_mcp"
    none = "none"


class LaunchError(ValueError):
    """A spawn naming no launch row, or a role outside its row.

    tags: launch, error, refuse, spawn, role, registry, worker, fence, validate, exception
    """


@dataclass(frozen=True)
class Launch:
    """One way a Claude session starts (function-tags plan 8a, N74). Every list of who is fenced reads LAUNCHES;
    turning a row's fence on is its policy writer, store, search and red cases, never a change to the hook.

    tags: launch, registry, worker, spawn, fence, role, session, agent, config, policy
    """
    id: str
    roles: tuple[Role, ...]
    launcher: str
    role_source: RoleSource
    policy_writer: str
    store: Store
    search: Search
    brief_prefixes: tuple[str, ...] = ()
    agent_type: str = ""
    fence: bool = False


_BUILDS = (Role.build, Role.fix, Role.conflict, Role.plan)
LAUNCHES: tuple[Launch, ...] = (
    Launch("h-builder", (Role.build, Role.fix, Role.conflict), "the manager's Agent tool, subagent_type builder",
           RoleSource.agent_type, "search_guard's Agent gate through write_guard.save", Store.h_record,
           Search.user_scope, ("build-", "fix-", "conflict-"), "builder", fence=True),
    # cloud: the kit's default cloud_setup until a claim, then the claimed job's role (role_of steps 5 and 4)
    Launch("cloud", (Role.cloud_setup, Role.build, Role.fix, Role.plan), "cloud.py's routine fire", RoleSource.claim,
           "the kit's claim through write_guard.save", Store.limits_file, Search.product_mcp, fence=True),
    Launch("lane", _BUILDS, "drive.py, local", RoleSource.env, "drive.limit_writes (three keys)", Store.limits_file,
           Search.argv),
    Launch("host-lane", _BUILDS, "remote.py over ssh", RoleSource.env, "remote.set_limits (three keys)",
           Store.limits_file, Search.argv),
    Launch("plan-fix", (Role.plan_fix,), "supervise.py agents", RoleSource.env, "", Store.none, Search.argv),
    Launch("feasibility", (Role.feasibility,), "drive.py feasibility pass", RoleSource.env, "", Store.none,
           Search.argv),
    Launch("alarm", (Role.build, Role.fix), "fleet-train alarm_dispatch.py", RoleSource.env, "", Store.none,
           Search.argv),
    Launch("ft-conflict", (Role.conflict,), "fleet-train resolve_conflict", RoleSource.env, "", Store.none,
           Search.argv),
    Launch("review", Role.read_only(), "drive.py review passes, gatekit review.py", RoleSource.env, "", Store.none,
           Search.argv),
    Launch("ft-remote", (Role.build,), "fleet-train remote.py over ssh", RoleSource.env, "", Store.none, Search.argv),
    Launch("manager", (Role.manager, Role.audit), "the manager's own session and subagents", RoleSource.env, "",
           Store.none, Search.user_scope),
    Launch("owner", (Role.owner,), "the owner's own session", RoleSource.default, "", Store.none, Search.user_scope),
    Launch("desk-slot", (Role.build, Role.fix), "the manager's Agent tool with a desk- brief, over ssh",
           RoleSource.env, "", Store.none, Search.user_scope),
    Launch("tagger", (Role.feasibility,), "tagger.py CliTransport, no tools", RoleSource.env, "", Store.none,
           Search.none),
)


def launch_row(launch: str) -> Launch:
    """The LAUNCHES row named launch; LaunchError when none is: a launch that is no row cannot start.

    tags: launch, registry, lookup, row, worker, spawn, fence, config, find, id
    """
    row = next((r for r in LAUNCHES if r.id == launch), None)
    if row is None:
        raise LaunchError(f"no launch row {launch!r} in worker.LAUNCHES")
    return row


def spawn_env(launch: str, role: Role | str, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """base (default os.environ) plus OVERHAUL_LAUNCH and OVERHAUL_ROLE for a session this launch row starts in this
    role; LaunchError for a launch with no row or a role outside its row. search_guard.role_of step 3 reads the pair.

    tags: spawn, env, environment, launch, role, worker, process, fence, session, variable
    """
    row = launch_row(launch)
    try:
        r = Role(role)
    except ValueError as e:
        raise LaunchError(f"{role!r} is no worker.Role") from e
    if r not in row.roles:
        raise LaunchError(f"role {r} is outside launch {row.id}'s roles: {', '.join(row.roles)}")
    return {**(dict(os.environ) if base is None else base), "OVERHAUL_LAUNCH": row.id, "OVERHAUL_ROLE": r.value}


@cache
def help_text(exe: str) -> str:
    """Output of the program run with --help, or empty when it fails.

    tags: help, claude, cli, subprocess, flags, --help, executable, supported options, timeout, output, probe @@
    """
    try:
        return subprocess.run([exe, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60, stdin=subprocess.DEVNULL, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def lean_flags(exe: str, role: str) -> list[str]:
    """The lean flags for a worker of this role, each one only if the installed claude lists it in --help.

    tags: lean, flags, claude cli, tools, mcp config, setting sources, slash commands, worker role, read only, help check, build tools, options @@
    """
    tools = READ_TOOLS if role in READ_ROLES else BUILD_TOOLS
    # --tools and --mcp-config take a variable number of values: a plain flag follows each, never the prompt
    wanted = [("--tools", [tools]), ("--mcp-config", ['{"mcpServers":{}}']), ("--setting-sources", ["project,local"]),
              ("--strict-mcp-config", []), ("--disable-slash-commands", [])]
    have = help_text(exe)
    flags: list[str] = []
    for name, args in wanted:
        if not have or name + " " in have or name + "\n" in have or name + "," in have:
            flags += [name, *args]
    return flags


def env(cmd: list[str], base: dict[str, str] | None) -> dict[str, str] | None:
    """base plus LEAN_ENV for a lean claude command; a custom worker_cmd keeps base unchanged.

    tags: environment, lean, base env, worker command, merge, claude, variables, copy, custom command, subprocess @@
    """
    if LEAN_MARK not in cmd:
        return base
    return {**(base if base is not None else dict(os.environ)), **LEAN_ENV}


def tool_label(block: dict) -> str:
    """`Bash: cargo test -q` from a tool_use block: the tool and the first 100 characters of what it ran.

    tags: tool use, label, bash command, file path, truncate, stream json, block, describe, name, summary, claude event, first 100 characters @@
    """
    name, arg = str(block.get("name") or "?"), block.get("input") or {}
    if isinstance(arg, dict):
        what = next((arg[k] for k in ("command", "file_path", "pattern", "path", "url") if arg.get(k)), "")
    else:
        what = ""
    what = " ".join(str(what).split())[:100]
    return f"{name}: {what}" if what else name


class Stream:
    """Reads a worker's stream-json output as it grows. poll() parses the new complete lines.

    tags: stream json, worker output, reader, incremental, poll, events, usage, tokens, progress, idle, claude cli, tail file, parser
    """

    def __init__(self, out: Path, started: float):
        self.out, self.pos, self.rest = out, 0, b""
        self.started = self.last_event = started
        self.usage: dict[str, int] = {}  # assistant message id -> its context + output tokens
        self.events = 0
        self.first_ctx: int | None = None
        self.ctx = 0
        self.last_tool = ""
        self.result: dict | None = None
        self.written = 0.0

    def poll(self, now: float | None = None) -> bool:
        """Parse what the worker wrote since the last poll; True if it wrote at least one event.

        tags: poll, read new lines, stream json, parse events, file offset, incremental, worker output, tail, complete lines, events written, bool @@
        """
        now = time.monotonic() if now is None else now
        try:
            with open(self.out, "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
        except OSError:
            return False
        if not chunk:
            return False
        self.pos += len(chunk)
        *lines, self.rest = (self.rest + chunk).split(b"\n")
        seen = False
        for raw in lines:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict):
                self.take(ev)
                seen = True
        if seen:
            self.last_event = now
        return seen

    def take(self, ev: dict) -> None:
        """Fold one stream event into the reader's counters and last result.

        tags: take event, process event, stream json, assistant message, result, usage, tokens, last tool, count events, update state
        """
        self.events += 1
        kind = ev.get("type")
        if kind == "result":
            self.result = ev
            return
        if kind != "assistant":
            return
        msg = ev.get("message") or {}
        u = msg.get("usage") or {}
        ctx = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                "cache_creation_input_tokens"))
        if ctx:
            self.ctx = ctx
            if self.first_ctx is None:
                self.first_ctx = ctx
            self.usage[str(msg.get("id") or self.events)] = ctx + int(u.get("output_tokens") or 0)
        for block in msg.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                self.last_tool = tool_label(block)

    @property
    def turns(self) -> int:
        """Number of assistant turns seen so far.

        tags: turns, count, assistant messages, usage, worker, stream, number of turns, property, metric, conversation @@
        """
        return len(self.usage)

    @property
    def tokens(self) -> int:
        """Total context and output tokens used so far.

        tags: tokens, total, usage, sum, context, output, worker, stream, property, metric, cost @@
        """
        return sum(self.usage.values())

    def idle_s(self, now: float) -> float:
        """Seconds since the worker last wrote an event.

        tags: idle seconds, last event, elapsed, worker, stall, time since, silence, stream, duration, now @@
        """
        return now - self.last_event

    def progress(self, now: float) -> dict:
        """Snapshot dict of the worker run: age, idle time, turns, tokens, last tool.

        tags: progress, snapshot, dict, age, idle, events, turns, tokens, context, last tool, done, worker status, timestamp @@
        """
        return {"t": datetime.now().astimezone().isoformat(timespec="seconds"),
                "age_s": round(now - self.started), "idle_s": round(self.idle_s(now)), "events": self.events,
                "turns": self.turns, "tokens": self.tokens, "ctx": self.ctx, "first_ctx": self.first_ctx,
                "last_tool": self.last_tool, "done": self.result is not None}

    def write_progress(self, now: float, force: bool = False) -> None:
        """One JSON line in <run>.progress beside the run file, at most every PROGRESS_EVERY_S seconds.

        tags: write progress, json line, progress file, throttle, every seconds, force, worker, status file, heartbeat, persist @@
        """
        if not force and now - self.written < PROGRESS_EVERY_S:
            return
        self.written = now
        try:
            self.out.with_suffix(".progress").write_text(json.dumps(self.progress(now)) + "\n", encoding="utf-8")
        except OSError:
            pass

    def stalled(self, now: float, idle_min: float) -> str:
        """'' while the worker is live; else the timeout note naming the last tool it ran.

        tags: stalled, idle timeout, worker, no events, last tool, note, detect hang, minutes, watchdog, stuck, timeout message @@
        """
        if idle_min <= 0 or self.result is not None or self.idle_s(now) < idle_min * 60:
            return ""
        return (f"no worker event for {self.idle_s(now) / 60:.0f} min (worker_idle_min {idle_min:g}); "
                f"last tool {self.last_tool or 'none'}")


def launch_cmd(cmd: list[str], mem_gb: float, rc: Path) -> list[str]:
    """cmd wrapped in the detached launcher (this file's main).

    tags: launch, wrap command, detached launcher, memory cap, exit code file, subprocess, worker, python, argv, run in job, prefix @@
    """
    return [sys.executable, str(Path(__file__).resolve()), "--mem", f"{float(mem_gb or 0):g}", "--rc", str(rc),
            "--", *cmd]


def main(argv: list[str]) -> int:
    """--mem GB --rc FILE -- cmd...: run cmd in a fresh job with the cap, write its exit code to FILE.

    tags: cli, entry point, launcher, memory cap, exit code file, run command, fresh job, detached, worker, argv, subprocess, rc file
    """
    try:
        cut = argv.index("--")
        opts, cmd = dict(zip(argv[:cut:2], argv[1:cut:2])), argv[cut + 1:]
        gb, rc = float(opts.get("--mem") or 0), Path(opts["--rc"])
    except (ValueError, KeyError):
        print("usage: worker.py --mem GB --rc FILE -- cmd [args...]", file=sys.stderr)
        return 2
    if not cmd:
        print("usage: worker.py --mem GB --rc FILE -- cmd [args...]", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import memcap
    note = memcap.cap_self(gb, kill_on_close=True)
    if note.startswith("process memory cap not set"):
        print(f"worker.py: {note}", file=sys.stderr, flush=True)
    try:
        code = subprocess.call(cmd, stdin=subprocess.DEVNULL)
    except OSError as e:
        print(f"worker.py: cannot start {cmd[0]}: {e}", file=sys.stderr, flush=True)
        code = 127
    tmp = rc.with_name(rc.name + ".tmp")
    try:
        tmp.write_text(str(code), encoding="utf-8")
        os.replace(tmp, rc)
    except OSError:
        pass
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
