"""One home for many logins: another account's config folder uses the files of ~/.claude, its login stays its own.

`share` links the owner's folders (junctions on Windows, symlinks elsewhere) and settings files into the account's
folder; CLAUDE.md is a one-line import, the form Claude Code documents for a second CLAUDE_CONFIG_DIR. `seed` keeps the
account's own .claude.json past the questions already answered on this machine (first start, folder trust). `delete`
removes an account's folder and never anything behind a link. Never read, linked or copied: .credentials.json and the
oauthAccount part of .claude.json. An entry that is there already as a real file is left alone and reported."""
from __future__ import annotations

import json, os, shutil, time
from pathlib import Path

HOME = "~/.claude"
SHARED_DIRS = ("projects", "skills", "agents", "commands", "rules", "output-styles", "workflows", "themes", "plugins",
               "agent-memory", "file-history", "tasks", "plans", "paste-cache", "ide")
SHARED_FILES = ("settings.json", "keybindings.json", "history.jsonl")
MEMORY_IMPORT = f"@{HOME}/CLAUDE.md"
ANSWERED = ("hasTrustDialogAccepted", "hasClaudeMdExternalIncludesApproved", "hasClaudeMdExternalIncludesWarningShown")
STATE_LOCK_S = 5.0  # how long a running Claude Code may hold its .claude.json before this gives up


def home() -> Path:
    """tags: home, default config folder, dot claude, owner files, expanduser, path, source of links"""
    return Path(os.path.expanduser(HOME))


def is_link(p: Path) -> bool:
    """tags: link, symlink, junction, reparse point, detect, shared entry, windows, path"""
    return p.is_symlink() or os.path.isjunction(p)


def same(a: Path, b: Path) -> bool:
    """Both paths exist and are one file or folder, through any link.
    tags: same file, samefile, link target, resolve, compare paths, shared, exists, identity"""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def link(src: Path, dst: Path) -> None:
    """tags: make link, junction, symlink, create, windows, folder link, file link, privilege"""
    if os.name == "nt" and src.is_dir():
        import _winapi
        _winapi.CreateJunction(str(src), str(dst))  # needs no privilege, unlike a symlink
    else:
        os.symlink(src, dst)


def unlink(p: Path) -> None:
    """Remove the link itself; what it points to stays.
    tags: unlink, remove link, junction, symlink, rmdir, keep target, safe delete"""
    os.rmdir(p) if os.name == "nt" and p.is_dir() else p.unlink()


def share(folder: Path) -> list:
    """Link the shared entries of ~/.claude into `folder`; safe to run again. -> one line per entry not shared.
    tags: share, link folders, one home, settings, skills, transcripts, account folder, idempotent, conflicts, report"""
    if same(folder, home()):
        return []
    folder.mkdir(parents=True, exist_ok=True)
    left = []
    for name in SHARED_DIRS + SHARED_FILES:
        src, dst = home() / name, folder / name
        if name in SHARED_DIRS:
            src.mkdir(parents=True, exist_ok=True)
        if same(src, dst) or not src.exists():
            continue
        if is_link(dst) or (dst.exists() and not (dst.is_dir() and not any(dst.iterdir()))):
            left.append(f"{dst}: this account has its own (move it away to share the one of {HOME})")
            continue
        try:
            if dst.is_dir():
                dst.rmdir()
            link(src, dst)
        except OSError as e:
            left.append(f"{dst}: no link possible ({e.strerror or e}); on Windows a file link needs Developer Mode")
    memory = folder / "CLAUDE.md"
    if not memory.exists():
        memory.write_text(MEMORY_IMPORT + "\n", encoding="utf-8")
    elif not same(memory, home() / "CLAUDE.md") and MEMORY_IMPORT not in memory.read_text(encoding="utf-8").splitlines():
        left.append(f"{memory}: add the line {MEMORY_IMPORT}")
    return left


def delete(folder: Path) -> None:
    """Delete an account's folder: its links first, as links, so nothing behind one is touched. Raises when the folder
    is ~/.claude or a file cannot be deleted.
    tags: delete account folder, remove, links first, rmtree, never follow, junction, safe, owner files"""
    if same(folder, home()):
        raise ValueError(f"{folder} is {HOME}")
    if is_link(folder):
        return unlink(folder)
    if folder.exists():
        for p in folder.iterdir():
            if is_link(p):
                unlink(p)
        shutil.rmtree(folder)


# ------------------------------------------------------------------ the account's own .claude.json
def state_file(folder: Path) -> Path:
    """The folder's .claude.json; for ~/.claude it is ~/.claude.json.
    tags: state file, claude json, config folder, default folder, path, oauth account, trust"""
    return Path.home() / ".claude.json" if folder == home() else folder / ".claude.json"


def read_state(folder: Path) -> dict | None:
    """tags: read state, claude json, parse, missing, unreadable, dict, none"""
    try:
        d = json.loads(state_file(folder).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def answered(state: dict, others: list) -> bool:
    """Add to `state` what `others` have answered already: the first-start setup and each folder's trust. -> changed.
    tags: answered, onboarding, trust dialog, projects, merge flags, unattended switch, no question, changed"""
    before = json.dumps(state)
    state.setdefault("hasCompletedOnboarding", True)
    for other in others:
        for project, rec in (other.get("projects") or {}).items():
            if got := {k: True for k in ANSWERED if isinstance(rec, dict) and rec.get(k) is True}:
                state.setdefault("projects", {}).setdefault(project, {}).update(got)
    return json.dumps(state) != before


def seed(folder: Path, others: list) -> bool:
    """Carry the answers given in the `others` folders into `folder`'s .claude.json, so a switch never stops at a
    question. ~/.claude itself is never written. Holds Claude Code's own lock on the file. -> written.
    tags: seed, claude json, onboarding, trust, carry answers, lock, atomic write, account folder, login untouched"""
    if same(folder, home()):
        return False
    known = [s for f in others if (s := read_state(f))]
    f = state_file(folder)
    held, stop = f.with_name(f.name + ".lock"), time.monotonic() + STATE_LOCK_S
    while True:
        try:
            held.mkdir()
            break
        except FileExistsError:
            if time.monotonic() > stop:
                return False
            time.sleep(0.05)
    try:
        state = read_state(folder)
        if state is None or not answered(state, known):
            return False
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, f)
        return True
    finally:
        held.rmdir()


def mcp_args(folder: Path) -> list:
    """The arguments that give another account's session the user MCP servers of ~/.claude.json, by reference: a copy
    would spread the keys in their env.
    tags: mcp servers, mcp config, by reference, shared, claude json, arguments, no copy, keys"""
    if same(folder, home()) or not (read_state(home()) or {}).get("mcpServers"):
        return []
    return ["--mcp-config", str(state_file(home()))]
