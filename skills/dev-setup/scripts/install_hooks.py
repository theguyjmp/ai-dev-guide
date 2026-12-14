"""Install the two hooks of the installed skills into the user's Claude settings file; safe to run again.

  py -3 install_hooks.py [--settings FILE] [--skills DIR]

SessionStart runs check_skills.py (the skills are current) and then prints the project's rules file; PreToolUse
Write|Edit runs `brevity_check.py --hook`, which judges only projects holding a brevity_budget.json and blocks the
write on any failure, a missing script included. The hooks merge into the file's own "hooks" block: other keys and
other hooks stay, our entries are replaced in place when their paths change, and the file is rewritten in place (the
same file may be hard-linked into several config folders). Refuses to touch a settings file it cannot parse, or to
install a checker that fails its own pipe test (a failing blocking hook would block every write).
"""
import argparse, json, os, re, subprocess, sys
from pathlib import Path

from check_skills import MAX_SECONDS

CONFIG = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
CHECK = ("dev-setup", "check_skills.py")
LIMITS = ("fleet-train", "brevity_check.py")


def entry(script: Path, *args: str, timeout: int = 30, **extra) -> dict:
    """A command hook that runs `script` with the python that runs this installer, no shell between."""
    return {"type": "command", "command": sys.executable, "args": ["-I", str(script), *args], "timeout": timeout, **extra}


def wanted(skills: Path) -> list[tuple[str, str | None, dict]]:
    """(event, matcher, hook) in the order they run."""
    check, limits = skills / CHECK[0] / "scripts" / CHECK[1], skills / LIMITS[0] / "scripts" / LIMITS[1]
    return [("SessionStart", None, entry(check, timeout=MAX_SECONDS)),  # a clone must fit in it
            ("SessionStart", None, entry(limits, "--session-start")),
            ("PreToolUse", "Write|Edit", entry(limits, "--hook", onFailure="block",
                                               statusMessage="Checking size and rule limits"))]


def ours(hook: dict, want: dict) -> bool:
    """The same script with the same mode, wherever it is installed; a hook with no args is its command line."""
    def key(h: dict) -> tuple:
        args = h.get("args") or []
        return (Path(args[1]).name if len(args) > 1 else h.get("command"), tuple(args[2:]))
    return key(hook) == key(want)


def merge(settings: dict, items: list) -> int:
    """Put each wanted (event, matcher, hook) into settings["hooks"], the one hook merger (permissions.py uses it
    too); the number of entries added or changed."""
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
    """"" when the hook lets an empty event through silently, else why not."""
    r = subprocess.run([hook["command"], *hook["args"]], input="{}", capture_output=True, text=True, timeout=60)
    return "" if r.returncode == 0 and not r.stdout.strip() else f"exit {r.returncode}: {(r.stdout + r.stderr).strip()[:200]}"


def dump(settings: dict, original: str) -> str:
    """The settings as JSON in the file's own indent and line endings, its trailing newline kept."""
    indent = re.search(r'^\{\r?\n( +)"', original)
    text = json.dumps(settings, indent=len(indent.group(1)) if indent else 2, ensure_ascii=False) \
        + ("\n" if original.endswith("\n") or not original else "")
    return text.replace("\n", "\r\n") if "\r\n" in original else text


def install(settings_file: Path, skills: Path) -> str:
    items = wanted(skills)
    missing = [str(h["args"][1]) for _, _, h in items if not Path(h["args"][1]).is_file()]
    if missing:
        return "NOT INSTALLED missing " + ", ".join(sorted(set(missing)))
    if why := pipe_test(items[-1][2]):
        return "NOT INSTALLED the limits hook fails its pipe test (" + why + ")"
    original = settings_file.read_bytes().decode("utf-8") if settings_file.is_file() else ""  # line endings kept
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
        f.truncate()  # in place: the same file may be linked from other config folders
    return f"hooks: {changed} entries installed in {settings_file}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--settings", type=Path, default=CONFIG / "settings.json")
    ap.add_argument("--skills", type=Path, default=Path.home() / ".claude" / "skills")
    a = ap.parse_args(argv)
    result = install(a.settings, a.skills)
    print(result)
    return 1 if result.startswith("NOT INSTALLED") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
