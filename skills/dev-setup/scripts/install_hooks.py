"""Install the skills' hooks into the Claude settings file; safe to run again.

  py -3 install_hooks.py [--settings FILE] [--skills DIR]

SessionStart runs check_skills.py, then prints the rules file; PreToolUse Write|Edit runs `brevity_check.py --hook`,
which blocks a write that breaks a brevity_budget.json. Refuses an unparseable settings file or a failing checker.
git_hook: every clone of the public skill repo (check_skills.REPO) runs overhaul-build's leaks.py before each push.
"""
import argparse, json, os, re, subprocess, sys
from pathlib import Path

from check_skills import MAX_SECONDS, REPO

CONFIG = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
CHECK = ("dev-setup", "check_skills.py")
LIMITS = ("fleet-train", "brevity_check.py")
LEAKS = ("overhaul-build", "leaks.py")
PRE_PUSH = """#!/bin/sh
# Written by dev-setup's install_hooks.py: a push from a clone of the public skill repo runs its leak check first.
leaf='{leaf}'
[ -f "$leaf" ] || {{ echo "pre-push: no leak check at $leaf (install the skills); push refused"; exit 1; }}
exec '{py}' -I "$leaf" --pre-push "$1"
"""


def entry(script: Path, *args: str, timeout: int = 30, **extra) -> dict:
    """A command hook running `script` with this installer's python, no shell.

    tags: hook, command, entry, build, settings, python, script, args, timeout, no shell, claude code, config
    """
    return {"type": "command", "command": sys.executable, "args": ["-I", str(script), *args], "timeout": timeout, **extra}


def wanted(skills: Path) -> list[tuple[str, str | None, dict]]:
    """tags: hooks, wanted, list, settings, session start, pre tool use, limits, check, matcher, install, desired"""
    check, limits = skills / CHECK[0] / "scripts" / CHECK[1], skills / LIMITS[0] / "scripts" / LIMITS[1]
    return [("SessionStart", None, entry(check, timeout=MAX_SECONDS)),
            ("SessionStart", None, entry(limits, "--session-start")),
            ("PreToolUse", "Write|Edit", entry(limits, "--hook", onFailure="block",
                                               statusMessage="Checking size and rule limits"))]


def ours(hook: dict, want: dict) -> bool:
    """The same script and mode, wherever installed.

    tags: hook, compare, match, same script, mode, key, settings, installed, identify, own, dedupe
    """
    def key(h: dict) -> tuple:
        args = h.get("args") or []
        return (Path(args[1]).name if len(args) > 1 else h.get("command"), tuple(args[2:]))
    return key(hook) == key(want)


def merge(settings: dict, items: list) -> int:
    """Put each (event, matcher, hook) into settings["hooks"] (permissions.py shares it); the entries changed.

    tags: merge, hooks, settings, update, add, replace, idempotent, event, matcher, json, install, changed count
    """
    changed = 0
    for event, matcher, want in items:
        groups = settings.setdefault("hooks", {}).setdefault(event, [])
        found = next((h for g in groups for h in g.get("hooks", []) if ours(h, want)), None)
        if found is not None:
            changed += found != want
            found.clear()
            found.update(want)
            continue
        group = next((g for g in groups if g.get("matcher") == matcher), None)
        if group is None:
            groups.append(group := {**({"matcher": matcher} if matcher else {}), "hooks": []})
        group["hooks"].append(want)
        changed += 1
    return changed


def pipe_test(hook: dict) -> str:
    """"" when the hook passes an empty event silently, else why not.

    tags: hook, test, pipe, empty event, subprocess, exit code, stdin, verify, silent, smoke test, failure reason
    """
    r = subprocess.run([hook["command"], *hook["args"]], input="{}", capture_output=True, text=True, timeout=60)
    return "" if r.returncode == 0 and not r.stdout.strip() else f"exit {r.returncode}: {(r.stdout + r.stderr).strip()[:200]}"


def dump(settings: dict, original: str) -> str:
    """The settings as JSON in the file's indent and line endings.

    tags: json, dump, serialize, settings, indent, line endings, format, preserve, write, crlf, text
    """
    indent = re.search(r'^\{\r?\n( +)"', original)
    text = json.dumps(settings, indent=len(indent.group(1)) if indent else 2, ensure_ascii=False) \
        + ("\n" if original.endswith("\n") or not original else "")
    return text.replace("\n", "\r\n") if "\r\n" in original else text


def install(settings_file: Path, skills: Path) -> str:
    """tags: install, hooks, settings, json, write, claude code, session, backup, pipe test, missing, update, file"""
    items = wanted(skills)
    missing = [str(h["args"][1]) for _, _, h in items if not Path(h["args"][1]).is_file()]
    if missing:
        return "NOT INSTALLED missing " + ", ".join(sorted(set(missing)))
    if why := pipe_test(items[-1][2]):
        return "NOT INSTALLED the limits hook fails its pipe test (" + why + ")"
    original = settings_file.read_bytes().decode("utf-8") if settings_file.is_file() else ""
    try:
        settings = json.loads(original) if original.strip() else {}
    except ValueError as e:
        return f"NOT INSTALLED {settings_file} is not valid JSON ({e}); left untouched"
    if not isinstance(settings, dict) or not isinstance(settings.get("hooks", {}), dict):
        return f"NOT INSTALLED {settings_file} has no JSON object to merge into; left untouched"
    if not (changed := merge(settings, items)):
        return f"hooks: already current in {settings_file}"
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    with open(settings_file, "r+" if settings_file.is_file() else "w", encoding="utf-8", newline="") as f:
        f.seek(0)
        f.write(dump(settings, original))
        f.truncate()  # in place: it may be hard-linked
    return f"hooks: {changed} entries installed in {settings_file}"


def repo_globs(url: str = REPO) -> list[str]:
    """`hasconfig:remote.*.url` globs for the repo's clones, its url written as https or ssh, with or without .git.

    tags: git, glob, remote url, includeIf, https, ssh, repo, clones, config, patterns, match, hasconfig
    """
    path = re.sub(r"\.git$", "", url.split("://", 1)[-1].split("/", 1)[1])
    return [f"{lead}{path}{tail}" for lead in ("**/", "*:") for tail in ("", ".git")]


def git_hook(skills: Path, config: Path, gitconfig: Path | None = None) -> str:
    """A pre-push hook under <config>/githooks/ai-dev-guide that runs leaks.py --pre-push (refusing when leaks.py is
    gone), and git includeIf entries (global, or `gitconfig`) giving the skill repo's clones that hooks folder, plus
    leaks.terms when VH_LEAK_TERMS names the private term list. A second run rewrites the same entries.

    tags: git, hook, pre-push, install, leak check, includeIf, gitconfig, config, write, rewrite, scan, safety
    """
    hooks, leaf = config / "githooks" / "ai-dev-guide", skills / LEAKS[0] / "scripts" / LEAKS[1]
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-push").write_text(PRE_PUSH.format(leaf=leaf.as_posix(), py=Path(sys.executable).as_posix()),
                                    encoding="utf-8", newline="\n")
    include = hooks.parent / "ai-dev-guide.gitconfig"
    include.unlink(missing_ok=True)
    sets = [("--file", include.as_posix(), "core.hooksPath", hooks.as_posix())]
    if terms := os.environ.get("VH_LEAK_TERMS"):
        sets.append(("--file", include.as_posix(), "leaks.terms", Path(terms).as_posix()))
    where = ("--file", str(gitconfig)) if gitconfig else ("--global",)
    sets += [(*where, "--replace-all", f"includeIf.hasconfig:remote.*.url:{g}.path", include.as_posix())
             for g in repo_globs()]
    for args in sets:
        r = subprocess.run(["git", "config", *args], capture_output=True, text=True)
        if r.returncode:
            return f"NOT INSTALLED git config {args[-2]}: {(r.stderr or r.stdout).strip()[:200]}"
    return f"pre-push leak check: clones of {REPO} run {leaf}" + ("" if terms else " (no VH_LEAK_TERMS: no term list)")


def main(argv: list[str]) -> int:
    """tags: cli, main, entry point, install, hooks, settings, skills, argparse, git hook, exit code, setup"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--settings", type=Path, default=CONFIG / "settings.json")
    ap.add_argument("--skills", type=Path, default=Path.home() / ".claude" / "skills")
    a = ap.parse_args(argv)
    results = [install(a.settings, a.skills), git_hook(a.skills, CONFIG)]
    print("\n".join(results))
    return 1 if any(r.startswith("NOT INSTALLED") for r in results) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
