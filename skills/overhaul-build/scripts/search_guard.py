"""search_guard.py: the one PreToolUse hook (function-tags.md 8a, 8b, 8h). Stdlib only: it runs as `py -3 -I -S`.

role_of resolves who is calling (a builder subagent by agent_type and its gate-written record, the spawn's env
launch, the cloud session pointer, the install's default launch); the session is fenced exactly when the resolved
launch row's `fence` is on. A fenced caller gets an allow-list: file writes through write_guard.judge, Read through
Policy.may_read, the codesearch server's tools through verbs.check (the hook fills `policy`, `repos` and `session`
through updatedInput), ToolSearch and TodoWrite. Every other tool is refused; Bash and PowerShell have no shell at
all (ruling N75) and their first word only picks a HINTS verb. The Agent gate runs on every Agent call: a brief goes
only to a `builder`, which gets its policy record through write_guard.save. A refusal exits 2, names the tool and
its hint and emits a `refuse` event. Any error exits 2 too (fail closed), and settings() maps every non-zero exit of
the wrapped hook to 2, since Claude Code blocks a call only on exit 2.

Seams: the owners below are other steps. Seams holds them as typed callables; real_seams() is the one binding site.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

SERVER = "codesearch"  # the one MCP server: its tools reach the hook as mcp__codesearch__<verb>
MCP = "mcp__"
WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
FREE_TOOLS = frozenset({"ToolSearch", "TodoWrite"})  # they load tool schemas or keep a list; no file is read
SHELLS = frozenset({"Bash", "PowerShell"})
AGENT = "Agent"
HOOK_FILLED = ("policy", "session")  # a caller-typed value refuses: only the hook knows the caller
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")  # agent_id and tool_use_id name files: no separator, no dot
PACKET_LINE = re.compile(r"^Packet:\s*(\S+)\s*$", re.M)
SEARCH_HINT = "use codesearch: find/show/callers"
HAND_BACK = "a hand-back line, never a command"
HINTS: Mapping[str, str] = {  # a refused shell head -> the verb that does its job; a hint never allows
    **dict.fromkeys(("pytest", "cargo", "py", "python", "python3", "node"), "the `test` or `check` verb"),
    **dict.fromkeys(("grep", "rg"), "the `find` verb, or `grep` over named files"),
    **dict.fromkeys(("sed", "cat", "head", "tail", "awk", "cut", "less"), "Read, or the `show` verb"),
    **dict.fromkeys(("ls", "find", "dir", "tree"), "the `files` verb"),
    **dict.fromkeys(("sleep", "while", "for", "until", "do", "done", "timeout"), "the `test` verb with `resume`"),
    **dict.fromkeys(("ssh", "scp", "curl", "wget"), HAND_BACK),
    "echo": "the `note` verb",
}
GIT_HINTS: Mapping[str, str] = {  # git's subcommand -> its lanegit verb (AT4, AT4d)
    **{v: v for v in ("log", "diff", "status", "add", "commit", "fetch", "rebase", "restore")},
    "rm": "remove", "mv": "move", "ls-files": "files", "grep": "grep", "show": "show", "push": "wip",
    "checkout": "restore", "switch": "start", "worktree": "start", "clone": "start", "branch": "start",
}
TOOL_HINTS: Mapping[str, str] = {"Grep": SEARCH_HINT, "Glob": "the `files` verb, or " + SEARCH_HINT,
                                 "Monitor": "the `test` verb with `resume`", AGENT: HAND_BACK,
                                 "WebFetch": HAND_BACK, "WebSearch": HAND_BACK}


class Pin(Protocol):
    """write_guard.Pin (TG13p): a repo's tables copied at save."""
    repo: str
    tables: Mapping[str, Mapping[str, object]]


class Policy(Protocol):
    """write_guard.Policy (TG13p): what a fenced session may touch."""
    role: str
    repos: tuple[str, ...]
    pins: tuple[Pin, ...]

    def may_read(self, path: object) -> str: ...  # '' allows, else the reason


class Launch(Protocol):
    """worker.Launch (TG13p): one launch registry row."""
    id: str
    roles: tuple[str, ...]
    agent_type: str
    brief_prefixes: tuple[str, ...]
    fence: bool


@dataclass(frozen=True)
class BriefFields:
    """A brief's fence lines (AT1): Read and Allowed as `<repo>:<path>` entries, the Packet hash ('' when absent)."""
    read: tuple[str, ...]
    allowed: tuple[str, ...]
    packet: str


@dataclass(frozen=True)
class Seams:
    """The fence's owners outside this file, each one typed callable; '' from a judge allows, else the reason."""
    launches: tuple[Launch, ...]  # worker.LAUNCHES
    canon: Callable[[str, str], object]  # write_guard.canon(raw, cwd) -> CanonPath (str() its path); raises to refuse
    judge: Callable[[object, Policy], str]  # write_guard.judge
    load: Callable[[Path], Policy]  # write_guard.load of a record or limits file
    pointer: Callable[[Path, str], tuple[Path, Policy] | None]  # the session pointer's limits file and policy
    setup_policy: Callable[[], Policy]  # write_guard.setup_policy(kit), cloud_setup before a claim
    save_record: Callable[..., Path]  # write_guard.save of an H record; refuses an unfenced role or a second policy
    verb_params: Callable[[str], tuple[str, ...] | None]  # verbs.VERBS: a verb's parameter names, None if no verb
    check: Callable[[str, Mapping[str, object], Policy], str]  # verbs.check: '' or the Refusal's reason
    brief_fields: Callable[[str], BriefFields]  # AT1's brief lines
    packet_hash: Callable[[str], str]  # feasibility.packet_hash of a brief's packet block
    probe: Callable[[Install, bool], str]  # '' when the passing probe covers this mode and --check --user is green
    emit: Callable[..., None]  # tracelog.emit(kind, **fields)


@dataclass(frozen=True)
class Install:
    """~/.claude/overhaul-guard.json, written by `install --user` (TG14): the H fence is on exactly when it exists."""
    state: Path
    trace: Path
    probe_version: str
    briefs: Path  # the harness clone's notes/briefs/, at the trunk ref codesearch serves
    sessions: Path  # the folder holding each session's dir: roots and scratch of its builders' records
    repos: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Install:
        """Read the install config; raises on a missing or malformed file, so a builder call refuses.
        Tags: install, config, load, guard, fence, user, json, settings."""
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(Path(raw["state"]), Path(raw["trace"]), str(raw["probe_version"]), Path(raw["briefs"]),
                   Path(raw["sessions"]), {str(k): str(v) for k, v in dict(raw.get("repos") or {}).items()})


@dataclass(frozen=True)
class Event:
    """The PreToolUse JSON Claude Code sends; agent_id and agent_type only on a subagent's call (the 12-17 probe)."""
    tool: str
    input: Mapping[str, object]
    session_id: str
    tool_use_id: str
    cwd: str
    transcript: str
    agent_id: str
    agent_type: str

    @classmethod
    def parse(cls, raw: Mapping[str, object]) -> Event:
        """Type the hook's stdin JSON; a field of the wrong type raises, which refuses.
        Tags: hook, event, parse, stdin, json, pretooluse, typed, input."""
        def s(key: str) -> str:
            v = raw.get(key) or ""
            if not isinstance(v, str):
                raise TypeError(f"{key} is not a string")
            return v
        tool_input = raw.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            raise TypeError("tool_input is not an object")
        return cls(s("tool_name"), tool_input, s("session_id"), s("tool_use_id"), s("cwd"), s("transcript_path"),
                   s("agent_id"), s("agent_type"))


@dataclass(frozen=True)
class Resolution:
    """role_of's answer: the role, its launch row, and for a fenced session its policy and where that is stored."""
    role: str
    launch: Launch
    policy: Policy | None = None
    policy_ref: str = ""  # the record or limits file's path, or `setup`: what the hook fills as `policy`

    @property
    def fenced(self) -> bool:
        return self.launch.fence


@dataclass(frozen=True)
class Verdict:
    """The hook's decision: refused (rule and message) or allowed, with the input to run when the hook filled it."""
    rule: str = ""
    message: str = ""
    updated: Mapping[str, object] | None = None

    @property
    def allowed(self) -> bool:
        return not self.rule


class Refused(Exception):
    """A typed refusal raised inside the resolver or the gate; `rule` is its `search-guard:<case>`."""
    def __init__(self, case: str, message: str) -> None:
        super().__init__(message)
        self.rule = f"search-guard:{case}"


def refuse(case: str, message: str) -> Verdict:
    return Verdict(f"search-guard:{case}", message)


def row(seams: Seams, launch_id: str) -> Launch:
    found = [r for r in seams.launches if r.id == launch_id]
    if len(found) != 1:
        raise Refused("launch", f"launch {launch_id!r} has no registry row")
    return found[0]


def fenced_types(seams: Seams) -> dict[str, Launch]:
    return {r.agent_type: r for r in seams.launches if r.fence and r.agent_type}


def check_pins(policy: Policy) -> Policy:
    """Refuse a policy whose pin holds a shell table N75 dropped: a stale table is drift, never a loosening."""
    for pin in policy.pins:
        stale = sorted(k for k in ("bash_allow", "env_allow") if k in (pin.tables.get("guard") or {}))
        if stale:
            raise Refused("pin", f"pin {pin.repo} holds [guard] {', '.join(stale)}")
    return policy


def record_of(event: Event, guard: Path) -> Path | None:
    """agent_id -> the session's subagents/agent-<id>.meta.json -> its toolUseId -> <guard>/<toolUseId>.json, or None
    when there is no meta. Tags: subagent, meta, record, lookup, agent, policy, guard, session."""
    if not SAFE_ID.fullmatch(event.agent_id) or not event.transcript:
        raise Refused("meta", "the subagent call has no usable agent_id or transcript_path")
    meta = Path(event.transcript).with_suffix("") / "subagents" / f"agent-{event.agent_id}.meta.json"
    if not meta.is_file():
        return None
    use = json.loads(meta.read_text(encoding="utf-8")).get("toolUseId")
    if not isinstance(use, str) or not SAFE_ID.fullmatch(use):
        raise Refused("meta", f"{meta.name} names no tool_use_id")
    return guard / f"{use}.json"


def role_of(event: Event, env: Mapping[str, str], install: Install | None, guard: Path, default: str,
            seams: Seams) -> Resolution:
    """Resolve the caller (8a, steps 1, 3, 4, 5); raises Refused on any setup error of a fenced path (fail closed).
    Tags: role, resolve, launch, fence, subagent, session, environment, policy."""
    if event.agent_id:  # 1. a subagent call: agent_type is stamped by the harness, never by the subagent
        fenced = fenced_types(seams).get(event.agent_type)
        if fenced is not None and install is None:
            raise Refused("install", "a builder call with no readable install config")
        rec = record_of(event, guard)
        if rec is not None and rec.is_file():
            launch = fenced or next(r for r in seams.launches if r.fence and r.agent_type)
            policy = check_pins(seams.load(rec))
            return Resolution(policy.role, launch, policy, str(rec))
        if fenced is not None:
            raise Refused("record", "a builder call with no meta or no policy record")
    launch_id, role = env.get("OVERHAUL_LAUNCH", ""), env.get("OVERHAUL_ROLE", "")
    if launch_id or role:  # 3. spawn_env sets both for the session it starts
        launch = row(seams, launch_id)
        if role not in launch.roles:
            raise Refused("launch", f"role {role!r} is outside launch {launch_id!r}")
        if not launch.fence:
            return Resolution(role, launch)
        return from_pointer(event, guard, launch, seams)
    launch = row(seams, default)  # 4 and 5: no env role
    if not launch.fence:
        return Resolution(launch.roles[0], launch)
    return from_pointer(event, guard, launch, seams)


def from_pointer(event: Event, guard: Path, launch: Launch, seams: Seams) -> Resolution:
    """Step 4: the session pointer save moved; with none the session is unclaimed (cloud_setup, setup_policy)."""
    found = seams.pointer(guard, event.session_id)
    if found is None:
        return Resolution(launch.roles[0], launch, check_pins(seams.setup_policy()), "setup")
    path, policy = found
    if policy.role not in launch.roles:
        raise Refused("launch", f"the limits file's role {policy.role!r} is outside launch {launch.id!r}")
    return Resolution(policy.role, launch, check_pins(policy), str(path))


def shell_hint(command: str) -> str:
    """The HINTS verb for a refused shell command's first word (git: by its subcommand); a hint never allows.
    Tags: shell, hint, bash, powershell, refuse, verb, command, head."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    head = Path(words[0]).name.casefold().removesuffix(".exe") if words else ""
    if head == "git":
        sub = next((w for w in words[1:] if not w.startswith("-")), "")
        return f"the `{GIT_HINTS[sub]}` verb" if sub in GIT_HINTS else "a lanegit verb (status, diff, log, ...)"
    return HINTS.get(head, SEARCH_HINT + ", or " + HAND_BACK)


def judge_path(event: Event, res: Resolution, seams: Seams, write: bool) -> Verdict:
    policy = res.policy
    if policy is None:
        return refuse("policy", "a fenced session with no policy")
    raw = event.input.get("notebook_path" if event.tool == "NotebookEdit" else "file_path")
    if not isinstance(raw, str) or not raw:
        return refuse("path", f"{event.tool} names no path")
    try:
        path = seams.canon(raw, event.cwd)
    except (ValueError, OSError) as e:
        return refuse("path", f"{raw}: {e}")
    why = seams.judge(path, policy) if write else policy.may_read(path)
    return refuse("write" if write else "read", f"{raw}: {why}") if why else Verdict()


def judge_verb(event: Event, verb: str, res: Resolution, seams: Seams) -> Verdict:
    """A codesearch tool call: refuse caller-typed hook fields, fill policy, repos and session, then verbs.check.
    Tags: verb, mcp, codesearch, check, policy, repos, updatedinput, fill."""
    if res.policy is None:
        return refuse("policy", "a fenced session with no policy")
    params = seams.verb_params(verb)
    if params is None:
        return refuse("verb", f"{verb} is no verb")
    typed = [k for k in HOOK_FILLED if k in event.input]
    if typed:
        return refuse("hook-field", f"{verb}: {', '.join(typed)} is filled by the hook, never by the caller")
    args = {**event.input, "policy": res.policy_ref}
    if "session" in params:
        args["session"] = event.session_id
    if "repos" in params:
        asked = event.input.get("repos")
        if asked is None:
            args["repos"] = list(res.policy.repos)
        elif not isinstance(asked, list) or any(r not in res.policy.repos for r in asked):
            return refuse("repos", f"{verb}: repos {asked!r} outside this policy's {list(res.policy.repos)}")
    why = seams.check(verb, args, res.policy)
    return refuse("verb", f"{verb}: {why}") if why else Verdict(updated=args)


def judge_tool(event: Event, res: Resolution, seams: Seams) -> Verdict:
    """The fenced allow-list (8b): writes, Read, the server's tools, ToolSearch, TodoWrite; the rest refuses.
    Tags: allowlist, fence, tool, refuse, write, read, mcp, builder."""
    tool = event.tool
    if tool in WRITE_TOOLS or tool == "Read":
        return judge_path(event, res, seams, write=tool != "Read")
    if tool in FREE_TOOLS:
        return Verdict()
    if tool.startswith(f"{MCP}{SERVER}__"):
        return judge_verb(event, tool.removeprefix(f"{MCP}{SERVER}__"), res, seams)
    if tool in SHELLS:
        hint = shell_hint(str(event.input.get("command") or ""))
        return refuse("shell", f"{tool} is not available to a fenced session (no shell); use {hint}")
    return refuse("tool", f"{tool} is not available to a fenced session; use {TOOL_HINTS.get(tool, SEARCH_HINT)}")


def brief_ids(prompt: str, prefixes: tuple[str, ...], briefs: Path) -> dict[str, Path | None]:
    """The brief ids a prompt names, casefolded: a `<prefix><id>-<n>` token at a token edge in any form (path,
    bare id, `.md` or not) that names a brief in briefs/, or any such token on a `# ` heading line (a pasted brief).
    Tags: brief, agent, gate, prompt, token, match, prefix, id."""
    if not prefixes:
        return {}
    text = prompt.replace("\\", "/").casefold()
    alt = "|".join(re.escape(p.casefold()) for p in prefixes)
    token = re.compile(rf"(?<![a-z0-9-])(?:{alt})[a-z0-9][a-z0-9_.-]*?-\d+(?![a-z0-9_-])")
    known = {p.stem.casefold(): p for p in briefs.glob("*.md")} if briefs.is_dir() else {}
    found: dict[str, Path | None] = {}
    for line in text.splitlines():
        heading = line.lstrip().startswith("# ")
        for m in token.finditer(line):
            bid = m.group(0).removesuffix(".md")
            if bid in known or heading:
                found[bid] = known.get(bid)
    return found


def agent_gate(event: Event, res: Resolution, install: Install | None, guard: Path, seams: Seams) -> Verdict:
    """The Agent call (8a step 2): a brief goes only to a `builder`, which gets its policy record through save.
    Tags: agent, gate, builder, brief, packet, record, subagent, launch."""
    if res.fenced:
        return refuse("agent-type", "a fenced session cannot start an agent")
    fenced = fenced_types(seams)
    prefixes = tuple(p for r in fenced.values() for p in r.brief_prefixes)
    kind = str(event.input.get("subagent_type") or "")
    briefs = install.briefs if install else Path()
    ids = brief_ids(str(event.input.get("prompt") or ""), prefixes, briefs)
    if kind not in fenced:
        if ids:
            return refuse("agent-type", f"{', '.join(sorted(ids))} is a brief: launch it as subagent_type "
                          f"{' or '.join(sorted(fenced))}, not {kind or 'none'}")
        return Verdict()
    if install is None:
        return refuse("install", "no readable install config: run `search_guard.py install --user`")
    if len(ids) != 1:
        return refuse("agent-type", f"a {kind} launch names {len(ids)} briefs; it takes exactly one")
    (bid, path), = ids.items()
    if path is None:
        return refuse("brief", f"{bid} names no brief in {briefs}")
    text = Path(str(seams.canon(str(path), event.cwd))).read_text(encoding="utf-8")
    lines = seams.brief_fields(text)
    if not lines.packet or lines.packet != seams.packet_hash(text):
        return refuse("packet", f"{bid}: the Packet: line is missing or stale")
    why = seams.probe(install, bool(event.input.get("run_in_background")))
    if why:
        return refuse("probe", why)
    if not SAFE_ID.fullmatch(event.tool_use_id) or not SAFE_ID.fullmatch(event.session_id):
        return refuse("meta", "the Agent call has no usable tool_use_id or session_id")
    session = install.sessions / event.session_id
    rec = seams.save_record(guard / f"{event.tool_use_id}.json", role=fenced[kind].roles[0], brief=path,
                            read=lines.read, allowed=lines.allowed, roots=(session / bid,),
                            scratch=session / "scratchpad" / bid, lane_ref=f"refs/heads/wip/{bid}",
                            trace=install.trace, packet=lines.packet)
    seams.emit("launch", step="build", brief=bid, launch=fenced[kind].id,
               record=hashlib.sha256(Path(rec).read_bytes()).hexdigest())
    return Verdict()


def decide(event: Event, env: Mapping[str, str], install: Install | None, guard: Path, default: str,
           seams: Seams) -> Verdict:
    """The hook's one decision for one tool call; a Refused anywhere is a refusal, never a pass.
    Tags: hook, decide, fence, guard, refuse, allow, pretooluse, verdict."""
    try:
        res = role_of(event, env, install, guard, default, seams)
        if event.tool == AGENT:
            return agent_gate(event, res, install, guard, seams)
        return judge_tool(event, res, seams) if res.fenced else Verdict()
    except Refused as r:
        return Verdict(r.rule, str(r))


def unbuilt(step: str) -> Callable[..., object]:
    """A seam whose owner step has not landed: calling it raises, so the hook refuses (fail closed)."""
    def missing(*_: object, **__: object) -> object:
        raise NotImplementedError(f"SEAM({step}) not landed")
    return missing


def real_seams() -> Seams:
    """The one binding site of the seams; `-I` drops the script dir from sys.path, so it is put back here.
    Tags: seams, bind, import, owners, wiring, stdlib, isolated, hook."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import feasibility  # noqa: PLC0415  SEAM(AT1): brief_fields and packet_hash
    import worker  # noqa: PLC0415  SEAM(TG13p): LAUNCHES
    import write_guard as wg  # noqa: PLC0415  SEAM(TG13p): canon, judge, load, session_policy, setup_policy, save

    # SEAM(AT5): verb_params from verbs.VERBS and check from verbs.check (its Refusal's reason, else '').
    # SEAM(TG14): probe, the passing probe for this mode and a green --check --user. SEAM(TG6): tracelog.emit.
    return Seams(tuple(worker.LAUNCHES), wg.canon, wg.judge, wg.load, wg.session_policy, wg.setup_policy,
                 wg.save, unbuilt("AT5"), unbuilt("AT5"), feasibility.brief_fields, feasibility.packet_hash,
                 unbuilt("TG14"), unbuilt("TG6"))


def settings(script: Path, state: Path, trace: Path, default: str, cloud: bool = False) -> dict:
    """The PreToolUse entry for every tool: the hook run isolated (`-I -S`), every non-zero exit mapped to 2.
    Tags: settings, hook, wrapper, isolated, install, command, exit, json."""
    py = "python3" if cloud else "py -3"
    args = " ".join(shlex.quote(str(a)) for a in (script, "--state", state, "--trace", trace, "--default", default))
    command = f"{py} -I -S {args} || exit 2"
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": command}]}]}}


def main(argv: list[str] | None = None, seams: Seams | None = None) -> int:
    """Run the hook on one stdin event: exit 0 (stdout carries an updatedInput) or 2 with the reason on stderr.
    Tags: hook, main, cli, stdin, exit, refuse, trace, fence."""
    ap = argparse.ArgumentParser(prog="search_guard.py")
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--trace", type=Path, required=True)
    ap.add_argument("--default", required=True, help="the install's default launch id")
    args = ap.parse_args(argv)
    try:
        seams = seams or real_seams()
        event = Event.parse(json.loads(sys.stdin.read() or "{}"))
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        try:
            install: Install | None = Install.load(home / "overhaul-guard.json")
        except (OSError, ValueError, KeyError, TypeError):
            install = None
        verdict = decide(event, os.environ, install, args.state / "guard", args.default, seams)
    except Exception as e:  # noqa: BLE001  fail closed: a hook that cannot judge refuses
        print(f"search-guard: refused (setup error: {type(e).__name__}: {e})", file=sys.stderr)
        return 2
    if not verdict.allowed:
        print(f"{verdict.rule}: refused {event.tool}. {verdict.message}", file=sys.stderr)
        try:
            seams.emit("refuse", rule=verdict.rule, tool=event.tool, why=verdict.message)
        except Exception as e:  # noqa: BLE001  the call is refused either way; the lost event is named
            print(f"search-guard: refuse event not traced ({type(e).__name__}: {e})", file=sys.stderr)
        return 2
    if verdict.updated is not None:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                 "updatedInput": dict(verdict.updated)}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
