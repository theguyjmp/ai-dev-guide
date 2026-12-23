"""Tabs: ordinary interactive Claude Code sessions, many at once, over one account pool.

`account_switch.py --config C tab [claude arguments]` runs one session in this terminal. It takes no manager lock: tabs
share only the pool record (limits, current account), each change through Pool.edit. Each tab has a folder
<state>/tabs/<id> with its record (tab.json), its injected settings, one file per hook event and a move request.
On a usage limit the tab marks the account and goes on with the same conversation on the next account that is signed in
and not limited; with none free it stays open and looks again every RECHECK_S. `move` does the same switch by hand.
SKILL.md, "Tabs", has the setup."""
from __future__ import annotations

import json, os, re, shutil, signal, subprocess, sys, time, uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import account_switch as A
import shared_home

RECHECK_S = 60.0  # every account limited: how often a waiting tab looks for a free one
LIMIT_EVENT, NEWER_EVENTS = "StopFailure", ("SessionStart", "UserPromptSubmit")  # a newer one ends the limit's hold
TAB_ENV = "ACCOUNT_SWITCH_TAB"
# The owner chose these accounts for one another, so Claude Code's "This session belongs to another account" question,
# which would stop an unattended switch, is off (its documented switch).
CHILD_ENV = {"CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG": "1"}
POOL_COMMANDS = ("list", "check", "add", "remove", "use", "login")  # the rest of the first words are Claude Code's
ONE_SESSION = ("--resume", "-r", "--continue", "-c", "--session-id", "--fork-session", "--from-pr", "--teleport",
               "--worktree", "-w", "--tmux")  # they pick or start a conversation: dropped when a tab resumes its own
# What a force-ended full-screen program leaves on: alternate screen, hidden cursor, mouse, paste and key modes.
TERMINAL_RESET = "\x1b[?1049l\x1b[?25h\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[<u\x1b[0m"


# ------------------------------------------------------------------ Claude Code's command line
def options(help_text: str) -> dict:
    """`claude --help` -> {option: "" (a flag), "?" (optional value), "1" (one value), "*" (many)}.
    tags: options, claude help, parse, arity, flag, value, variadic, command line, version proof"""
    out = {}
    for m in re.finditer(r"^  (-\S.*?)(?:\s{2,}.*)?$", help_text, re.M):
        value = re.search(r"[<\[][^>\]]+[>\]]", m[1])
        kind = "" if not value else "*" if "..." in value[0] else "?" if value[0][0] == "[" else "1"
        out |= {name: kind for name in re.findall(r"(?<![\w-])--?[A-Za-z][\w-]*", m[1].split("<")[0].split("[")[0])}
    return out


def commands(help_text: str) -> set:
    """tags: commands, claude help, subcommands, parse, mcp, update, names, aliases"""
    names = re.findall(r"^  ([a-z][\w|-]*)", help_text.partition("\nCommands:")[2], re.M)
    return {n for name in names for n in name.split("|")}


def split_args(args: list, kinds: dict) -> list:
    """The arguments as groups [option, its values...]; a prompt is a group of its own. An option the help does not name
    keeps a word after it.
    tags: split arguments, group, option values, positional, prompt, parse, claude args, variadic"""
    out, i = [], 0
    while i < len(args):
        group, kind = [args[i]], kinds.get(args[i], "?") if args[i].startswith("-") and "=" not in args[i] else ""
        i += 1
        while kind and i < len(args) and (kind == "1" or not args[i].startswith("-")):
            group.append(args[i])
            i += 1
            if kind != "*":
                break
        out.append(group)
    return out


def resume_args(args: list, kinds: dict, session: str) -> list:
    """The first launch's arguments, for going on with `session`: without its prompt and without what picked a session.
    tags: resume arguments, relaunch, same options, drop prompt, session id, switch, model, permission flags"""
    args = args[:args.index("--")] if "--" in args else args  # only a prompt can follow it
    keep = [g for g in split_args(args, kinds) if g[0].startswith("-") and g[0].split("=")[0] not in ONE_SESSION]
    return [*(x for g in keep for x in g), "--resume", session]


def take_settings(args: list, cwd: Path) -> tuple:
    """(args without --settings, the settings they named): Claude Code reads one --settings, and the tab needs it.
    tags: settings, user settings flag, file or json, extract, merge, hooks, command line"""
    rest, found, it = [], {}, iter(args)
    for x in it:
        if x == "--settings" or x.startswith("--settings="):
            value = x.partition("=")[2] or next(it, "{}")
            found = json.loads(value if value.lstrip().startswith("{") else (cwd / value).read_text(encoding="utf-8"))
        else:
            rest.append(x)
    return rest, found


def direct(claude: str) -> str:
    """npm's claude.cmd passes arguments through cmd, which breaks quotes, % and &: the program it starts, when there.
    tags: claude exe, npm shim, cmd quoting, windows, native binary, direct, resolve"""
    exe = Path(claude).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    return str(exe) if claude.lower().endswith(".cmd") and exe.exists() else claude


# ------------------------------------------------------------------ one tab's record and signals
@dataclass
class Tab:
    """One terminal's session: `id` names its folder; `owner` is the launcher process ("<pid> <start>").
    tags: tab, terminal, session, record, state folder, owner process, label, cwd, dataclass"""
    id: str
    owner: str
    cwd: str
    label: str = ""

    def folder(self, cfg: A.Config) -> Path:
        """tags: tab folder, state dir, markers, path, per tab"""
        return cfg.state_dir() / "tabs" / self.id

    def save(self, cfg: A.Config) -> None:
        """tags: save tab, record, json, atomic, state, label"""
        write(self.folder(cfg) / "tab.json", json.dumps(asdict(self)))


def write(p: Path, text: str) -> None:
    """tags: write, atomic, replace, temp file, state file, text"""
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def live_tabs(cfg: A.Config) -> list:
    """The tabs whose launcher runs; a dead one's folder is removed.
    tags: live tabs, list, running, stale, cleanup, launcher process, pid, records"""
    out = []
    for f in sorted((cfg.state_dir() / "tabs").glob("*/tab.json")):
        tab = Tab(**json.loads(f.read_text(encoding="utf-8")))
        pid, _, start = tab.owner.partition(" ")
        if A.drivelock.live(int(pid), start):
            out.append(tab)
        else:
            shutil.rmtree(f.parent, ignore_errors=True)
    return out


def event(folder: Path, name: str) -> tuple:
    """(when the hook event last came, its input); (0, {}) when it has not.
    tags: hook event, marker, mtime, payload, session start, stop failure, read, tab signal"""
    f = folder / f"{name}.json"
    try:
        return f.stat().st_mtime_ns, json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, {}


def open_limit(folder: Path) -> tuple:
    """The StopFailure the session still stands at: (when, input), or (0, {}) once a prompt or a session came after it.
    tags: open limit, stop failure, still stopped, newer prompt, superseded, waiting, tab signal"""
    at, d = event(folder, LIMIT_EVENT)
    return (at, d) if at > max(event(folder, n)[0] for n in NEWER_EVENTS) else (0, {})


def conversation(folder: Path) -> dict:
    """The newest hook input: it names the session the tab is in now (/clear, /resume and /branch change it).
    tags: conversation, current session id, cwd, newest event, clear, resume, branch"""
    return max((event(folder, n) for n in (LIMIT_EVENT, *NEWER_EVENTS)), key=lambda e: e[0])[1]


def tab_settings(folder: Path, user: dict) -> Path:
    """The tab's --settings file: the user's own --settings plus one hook per event the tab reads.
    tags: tab settings, hooks, inject, merge, user settings, events, file, per launch"""
    hooks = dict(user.get("hooks") or {})
    for name in (LIMIT_EVENT, *NEWER_EVENTS):
        ours = json.loads(A.hook_settings(folder / f"{name}.json"))["hooks"][LIMIT_EVENT]
        hooks[name] = [*hooks.get(name, []), *ours]
    write(folder / "settings.json", json.dumps({**user, "hooks": hooks}))
    return folder / "settings.json"


@contextmanager
def terminal():
    """Yields a call that puts the terminal back as it was here, for after a full-screen program was force-ended.
    Ctrl+C belongs to Claude Code meanwhile (a handler, not SIG_IGN, which the child would inherit).
    tags: terminal, console mode, restore, alternate screen, raw mode, ctrl c, sigint, windows, termios"""
    old, put_back = signal.signal(signal.SIGINT, lambda *_: None), lambda: None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.GetStdHandle.restype = wintypes.HANDLE
        modes = []
        for h in (k32.GetStdHandle(-10), k32.GetStdHandle(-11)):
            if k32.GetConsoleMode(wintypes.HANDLE(h), ctypes.byref(mode := wintypes.DWORD())):
                modes.append((h, mode.value))
        put_back = lambda: [k32.SetConsoleMode(wintypes.HANDLE(h), m) for h, m in modes]  # noqa: E731
    elif sys.stdin.isatty():
        import termios
        was = termios.tcgetattr(sys.stdin)
        put_back = lambda: termios.tcsetattr(sys.stdin, termios.TCSADRAIN, was)  # noqa: E731

    def restore() -> None:
        if sys.stdout.isatty():
            sys.stdout.write(TERMINAL_RESET)
            sys.stdout.flush()
        put_back()
    try:
        yield restore
    finally:
        signal.signal(signal.SIGINT, old)


# ------------------------------------------------------------------ the session
def signed_in(acc: A.Account) -> bool:
    """tags: signed in, login, auth status, ready account, identity, usable, check"""
    return bool(acc.identity()) and bool(A.auth_status(acc).get("loggedIn"))


def next_account(cfg: A.Config, now: float, ready=signed_in) -> A.Account | None:
    """The pool's current account, or the next one that is free and signed in, which becomes the current one.
    tags: next account, choose, current, free, signed in, pool update, switch, tabs"""
    pool = A.Pool.load(cfg.pool)
    acc = A.choose(pool, now, pool.current, ready)  # the sign-in reads run outside the lock
    if acc and acc.label != pool.current:
        with A.Pool.edit(cfg.pool) as pool:
            pool.current = acc.label
    return acc


@dataclass
class Runner:
    """The parts a test replaces: starting and ending a process, the clock, the sign-in check, the log.
    tags: runner, dependencies, popen, end, clock, ready, log, test seam"""
    popen: object = subprocess.Popen
    end: object = A.end_tree
    now: object = time.time
    ready: object = signed_in
    log: object = print


def watch(cfg: A.Config, tab: Tab, acc: A.Account, child, r: Runner) -> tuple:
    """Wait until the session ends or the tab must move. -> (the account to go on with or None, whether a limit did it).
    A limit is marked once; the child is ended only when another account can take over.
    tags: watch, poll, usage limit, move request, mark, all limited, wait, end child, switch"""
    folder, marked, until, look = tab.folder(cfg), 0, 0.0, 0.0
    ask = folder / "move"
    while child.poll() is None:
        if ask.exists():
            to = A.Pool.load(cfg.pool).get(ask.read_text(encoding="utf-8"))
            ask.unlink()
            if to and to.label != acc.label:
                r.end(child)
                return to, False
        at, failure = open_limit(folder)
        if at and at != marked:
            marked, look, until = at, 0.0, limit(cfg, acc, failure, r)
        if at and until > r.now() and time.monotonic() >= look:
            if to := next_account(cfg, r.now(), r.ready):
                r.end(child)
                return to, True
            look = time.monotonic() + RECHECK_S
        time.sleep(A.POLL_S)
    at, failure = open_limit(folder)
    if at and at != marked:  # ended by itself on the limit (claude -p): the next session starts elsewhere
        limit(cfg, acc, failure, r)
    return None, False


def limit(cfg: A.Config, acc: A.Account, failure: dict, r: Runner) -> float:
    """Mark the account limited when the StopFailure input is a usage limit. -> its reset time, else 0.
    tags: limit, mark account, stop failure, reset, twins, pool edit, usage limit"""
    until = A.hook_limit(failure, r.now())
    if until is None:
        return 0.0
    with A.Pool.edit(cfg.pool) as pool:
        A.mark(pool, acc.label, until, f"usage limit (session {failure.get('session_id', '')})")
    return until


def start_account(cfg: A.Config, r: Runner) -> A.Account | None:
    """The account a new tab starts on; with every one limited, the current one, so its conversations stay readable.
    tags: start account, new tab, all limited, current, signed in, fallback, open"""
    pool = A.Pool.load(cfg.pool)
    return next_account(cfg, r.now(), r.ready) or next(
        (a for a in sorted(pool.accounts, key=lambda a: a.label != pool.current) if r.ready(a)), None)


def run_tab(cfg: A.Config, args: list, r: Runner) -> int:
    """One terminal's session across accounts. -> Claude Code's exit code.
    tags: run tab, interactive, launch, switch, resume, session, account, loop, exit code"""
    acc = start_account(cfg, r)
    if acc is None:
        r.log("no account is signed in: `check` names the login command of each")
        return 1
    live_tabs(cfg)  # clears what dead tabs left
    claude, cwd = direct(A.claude_bin()), Path.cwd()
    tab = Tab(uuid.uuid4().hex[:6], A.drivelock.me(), str(cwd))
    folder = tab.folder(cfg)
    folder.mkdir(parents=True)
    try:
        args, user = take_settings([*cfg.claude_args, *args], cwd)
        settings, launch = tab_settings(folder, user), args
        open_home(cfg, acc, r.log)
        with terminal() as restore:
            while True:
                tab.label = acc.label
                tab.save(cfg)
                (folder / f"{LIMIT_EVENT}.json").unlink(missing_ok=True)  # the last account's, never this one's
                servers = [] if "--strict-mcp-config" in args else shared_home.mcp_args(acc.path())
                argv = [claude, *servers, "--settings", str(settings), *launch]
                child = r.popen(argv, cwd=tab.cwd, env=acc.env() | CHILD_ENV | {TAB_ENV: tab.id})
                to, limited = watch(cfg, tab, acc, child, r)
                if to is None:
                    return child.returncode or 0
                restore()
                at = conversation(folder)
                session = at.get("session_id", "")
                open_home(cfg, to, r.log)  # before the carry, which would make a projects folder of its own there
                if A.transcript(acc.path(), session):
                    A.carry(session, acc.path(), to.path())
                    tab.cwd = at.get("cwd") or tab.cwd
                    launch = resume_args(args, options(claude_help(claude)), session) + [A.CONTINUE] * limited
                r.log(f"{'LIMITED' if limited else 'MOVED'} {acc.label}: this session goes on with {to.label}")
                acc = to
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def open_home(cfg: A.Config, acc: A.Account, log) -> None:
    """Ready the account's folder for a session: the shared home, and the answers given on the pool's other accounts.
    tags: open home, share, seed, trust, links, prepare account, before launch"""
    for line in shared_home.share(acc.path()):
        log(f"NOT SHARED {line}")
    shared_home.seed(acc.path(), [a.path() for a in A.Pool.load(cfg.pool).accounts if a.label != acc.label])


def claude_help(claude: str) -> str:
    """tags: claude help, options, commands, run, text, version"""
    return subprocess.run([claude, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=60).stdout


# ------------------------------------------------------------------ commands
def cmd_move(cfg: A.Config, args: list, log=print, ready=signed_in) -> int:
    """`move <label> [tab]`: the running tab goes on with that account. Inside a tab (`!<launcher> move <label>`) the
    tab is known; outside, name it unless only one runs.
    tags: move, by hand, switch running tab, request, label, tab id, inside session, refuse"""
    tabs, label = live_tabs(cfg), args[0] if args else ""
    tab_id = args[1] if len(args) > 1 else os.environ.get(TAB_ENV) or (tabs[0].id if len(tabs) == 1 else "")
    pool = A.Pool.load(cfg.pool)
    tab, acc = next((t for t in tabs if t.id == tab_id), None), pool.get(label)
    if acc is None or A.limited(pool, label, time.time()) or not ready(acc):
        log(f"REFUSED {label or 'no label'}: not an account of the pool that is signed in and not limited")
        return 1
    if tab is None:
        log("REFUSED name the tab: move <label> <tab>\n" + tab_lines(tabs))
        return 1
    write(tab.folder(cfg) / "move", label)
    log(f"MOVING tab {tab.id} to {label}")
    return 0


def tab_lines(tabs: list) -> str:
    """tags: tab lines, list tabs, id, account, folder, print, status"""
    return "\n".join(f"{t.id}  {t.label:<12} {t.cwd}" for t in tabs) or "no tabs"


def cmd_launcher(config: Path, args: list, log=print) -> int:
    """`launcher <name> [folder]`: write the command that opens a tab, for PowerShell, cmd and a POSIX shell. Refuses a
    name another program has.
    tags: launcher, command, shim, powershell, cmd, bash, path, install, name taken"""
    name, folder = args[0], Path(os.path.expanduser(args[1] if len(args) > 1 else "~/.local/bin"))
    taken = shutil.which(name)
    if taken and not shared_home.same(Path(taken).parent, folder):
        log(f"REFUSED {name} is {taken}")
        return 1
    files = {name: '#!/bin/sh\nexec {py} "$@"\n'}
    if os.name == "nt":
        files |= {f"{name}.cmd": "@{py} %*\n", f"{name}.ps1": "if ($MyInvocation.ExpectingInput) {{ $input | & {py} @args }}"
                  " else {{ & {py} @args }}\nexit $LASTEXITCODE\n"}
    run = "py -3" if os.name == "nt" else "python3"
    py = f'{run} "{Path(A.__file__).resolve().as_posix()}" --config "{config.resolve().as_posix()}" tab'
    folder.mkdir(parents=True, exist_ok=True)
    for file, text in files.items():
        p = folder / file
        if p.exists() and Path(A.__file__).name not in p.read_text(encoding="utf-8", errors="replace"):
            log(f"REFUSED {p} is not this launcher's file")
            return 1
        p.write_text(text.format(py=py), encoding="utf-8", newline="\r\n" if file.endswith(".cmd") else "\n")
        p.chmod(0o755)
    log(f"LAUNCHER {name} in {folder}")
    return 0


def main(config: Path, args: list) -> int:
    """`tab ...`: a pool command, a tab command, one of Claude Code's own commands (run as plain `claude`, on
    ~/.claude), or a session with these arguments.
    tags: main, dispatch, tab, pool commands, move, tabs, launcher, claude subcommand, session"""
    cfg, first = A.Config.read(config), args[0] if args else ""
    if first == "remove" and (busy := [t for t in live_tabs(cfg) if t.label in args[1:]]):
        print("REFUSED a tab runs on it\n" + tab_lines(busy))
        return 1
    if first in POOL_COMMANDS:
        return A.main(["--config", str(config), *args])
    if first == "tabs":
        print(tab_lines(live_tabs(cfg)))
        return 0
    if first == "move":
        return cmd_move(cfg, args[1:])
    if first == "launcher" and len(args) > 1:
        return cmd_launcher(config, args[1:])
    claude = direct(A.claude_bin())
    if args in (["--help"], ["-h"], ["--version"], ["-v"]) or (
            re.fullmatch(r"[a-z][\w-]*", first) and first in commands(claude_help(claude))):
        return subprocess.run([claude, *args]).returncode
    return run_tab(cfg, args, Runner())
