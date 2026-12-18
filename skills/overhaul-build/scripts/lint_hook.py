"""lint_hook.py: lint on every edit (overhaul v3). A Claude Code PostToolUse hook for Edit and Write.

drive.py writes it into each builder worktree's .claude/settings.json:
    {"hooks": {"PostToolUse": [{"matcher": "Edit|Write|MultiEdit",
                                "hooks": [{"type": "command", "command": "\"<python>\" \"<this file>\""}]}]}}

Reads the hook JSON on stdin, finds overhaul.toml at or above cwd and lints the edited file: [commands].lint_file with
{file}, else [commands].lint with its last token (`.` or a directory) replaced by the file; a ruff lint skips non-.py
files. A failure goes to stderr with exit 2, back to the builder; anything else, setup problems included, exits 0.
"""
import json
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import land  # noqa: E402  beside this script: fill, the one expansion of a command's {scripts}

TAIL = 40
LINT_TIMEOUT_S = 60
CODE_SUFFIXES = {".py", ".rs", ".js", ".ts", ".jsx", ".tsx", ".mjs"}


def find_root(start: Path) -> Path | None:
    """Walk up from a directory to the one holding the project config file.

    tags: find, locate, project root, walk up, parent directories, overhaul config, search, directory, path
    """
    for d in (start, *start.parents):
        if (d / "overhaul.toml").is_file():
            return d
    return None


def file_cmd(commands: dict, rel: str, root: Path) -> str:
    """The lint command for one file, or '' when this file is not linted per edit.

    tags: lint, command, per file, edit hook, build command, config lookup, linter, ruff, suffix filter, skip, shell command, fill template @@
    """
    if commands.get("lint_file"):
        return land.fill(str(commands["lint_file"]), file=f'"{rel}"')
    lint = land.fill(str(commands.get("lint") or "")).strip()
    if not lint or ("ruff" in lint and not rel.endswith(".py")) or Path(rel).suffix not in CODE_SUFFIXES:
        return ""
    parts = lint.rsplit(" ", 1)
    if len(parts) < 2 or not (parts[1] == "." or (root / parts[1].strip('"')).is_dir()):
        return ""
    return f'{parts[0]} "{rel}"'


def main() -> int:
    """Hook entry: lint the edited file and report failures to the agent.

    tags: hook, entry point, lint, after edit, stdin, json event, run linter, report errors, exit code, subprocess, timeout, cli
    """
    try:
        event = json.loads(sys.stdin.read() or "{}")
        path = Path((event.get("tool_input") or {}).get("file_path") or "")
        root = find_root(Path(event.get("cwd") or ".").resolve())
        if not path.name or root is None or not path.is_file():
            return 0
        rel = path.resolve().relative_to(root).as_posix()
        commands = tomllib.loads((root / "overhaul.toml").read_text(encoding="utf-8")).get("commands") or {}
        cmd = file_cmd(commands, rel, root)
        if not cmd:
            return 0
        proc = subprocess.run(cmd, cwd=root, shell=True, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=LINT_TIMEOUT_S, check=False)
    except (ValueError, OSError, tomllib.TOMLDecodeError, subprocess.TimeoutExpired):
        return 0
    if proc.returncode == 0:
        return 0
    out = (proc.stdout + proc.stderr).strip().splitlines()[-TAIL:]
    print(f"lint failed on {rel} ({shlex.split(cmd, posix=False)[0]} ...); fix it before the next edit:", file=sys.stderr)
    print("\n".join(out), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
