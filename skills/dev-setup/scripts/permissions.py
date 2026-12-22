"""Every permission (and a non-auto default mode) a project's agents will need, granted once by one owner paste.

A fleet missing a permission mid-build stalls for hours, so dev-setup runs `--apply` itself when it makes the project
(the harness asks the owner once, as for any command). Only when that run is refused (auto mode's classifier refuses
self-modification) does the owner paste the line the check prints.

  py -3 permissions.py --repo <repo> [--dir <folder>]... [--host <ssh host>]... [--cli <tool>]... [--guard <script>]
                       [--stop-guard <script>]
      --guard adds <script> as a PreToolUse hook on Agent|Task|Workflow (overhaul-build's burn-guard.py);
      --stop-guard adds <script> as a Stop hook (overhaul-build's master-stop-guard.py)
      prints the line to paste (the same command with --apply) and exits 1 when rules are missing, 0 when all are set
  ... --apply
      merges the rules into <repo>/.claude/settings.local.json (existing rules and hooks kept), checks them again and
      prints "permissions set: ..." (exit 0), or the rules still missing (exit 1)
"""
import argparse, copy, json, os, sys

import install_hooks

TOOLS = ["Read", "Edit", "Write", "Glob", "Grep", "Artifact", "Agent", "WebFetch", "WebSearch"]
COMMANDS = ["gh pr", "gh api", "gh run", "gh repo", "gh issue",
            "git push", "git merge", "git fetch", "git pull", "git worktree", "git branch", "git checkout",
            "git switch", "git commit", "git add", "git rm", "git mv", "git rebase", "git reset", "git tag",
            "git -C", "git -c", "scp", "py -3", "python", "python3", "node", "npm", "npx", "schtasks"]


def rules(a):
    """tags: permissions, rules, allow, bash, powershell, commands, ssh, hosts, tools, settings, build list"""
    cmds = COMMANDS + [f"ssh {h}" for h in a.host] + a.cli
    return TOOLS + [f"{shell}({c}:*)" for shell in ("Bash", "PowerShell") for c in cmds]


def settings_path(repo):
    """tags: settings, path, local, project, claude, json, file, repo, locate, join"""
    return os.path.join(repo, ".claude", "settings.local.json")


def load(path):
    """tags: load, read, json, settings, file, default empty, error, utf-8, bom, parse"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def merged(a):
    """tags: merge, settings, permissions, allow, directories, hooks, default mode, update, idempotent, json, add"""
    s = load(settings_path(a.repo))
    perm = s.setdefault("permissions", {})
    perm["defaultMode"] = a.mode  # never "auto": its classifier overrides allow rules (merges, own settings)
    allow = perm.setdefault("allow", [])
    allow += [r for r in rules(a) if r not in allow]
    dirs = perm.setdefault("additionalDirectories", [])
    dirs += [d.replace("\\", "/") for d in a.dir if d.replace("\\", "/") not in dirs]
    install_hooks.merge(s, hooks(a))
    return s


def hooks(a):
    """The (event, matcher, hook) the guards add.

    tags: hooks, guard, stop guard, pre tool use, stop, command, settings, build, event, agent, tuples
    """
    out = []
    if a.guard:
        out.append(("PreToolUse", "Agent|Task|Workflow", {"type": "command", "command": f'py -3 "{a.guard}"'}))
    if a.stop_guard:
        out.append(("Stop", None, {"type": "command", "command": f'py -3 "{a.stop_guard}"'}))
    return out


def missing(a):
    """tags: missing, check, permissions, diff, settings, allow, directories, hooks, default mode, verify, gap"""
    s = load(settings_path(a.repo))
    perm = s.get("permissions", {})
    if perm.get("defaultMode") != a.mode:
        return ["defaultMode=" + a.mode]
    have = set(perm.get("allow", [])) | {d.replace("\\", "/") for d in perm.get("additionalDirectories", [])}
    want = rules(a) + [d.replace("\\", "/") for d in a.dir]
    gone = [w for w in want if w not in have]
    return gone + [f"{ev} hook {h['command']}" for ev, m, h in hooks(a) if install_hooks.merge(copy.deepcopy(s), [(ev, m, h)])]


def paste_line(a):
    """tags: paste, command line, build, cli, arguments, quote, permissions, repo, flags, reproduce, instructions"""
    q = lambda v: '"' + v + '"'
    parts = ["py -3", q(os.path.abspath(__file__)), "--repo", q(a.repo)]
    for flag, vals in (("--dir", a.dir), ("--host", a.host), ("--cli", a.cli)):
        for v in vals:
            parts += [flag, q(v)]
    if a.guard:
        parts += ["--guard", q(a.guard)]
    if a.stop_guard:
        parts += ["--stop-guard", q(a.stop_guard)]
    return " ".join(parts + ["--apply"])


def main():
    """tags: cli, main, entry point, permissions, argparse, apply, check, repo, settings, write, report, mode"""
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--dir", action="append", default=[])
    p.add_argument("--host", action="append", default=[])
    p.add_argument("--cli", action="append", default=[])
    p.add_argument("--guard")
    p.add_argument("--stop-guard")
    p.add_argument("--mode", default="acceptEdits", choices=["acceptEdits", "default"])
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if a.apply:
        s = merged(a)
        path = settings_path(a.repo)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(s, f, indent=2)
        perm = s["permissions"]
        nh = sum(len(e.get("hooks", [])) for v in s.get("hooks", {}).values() for e in v)
        if gone := missing(a):
            print(f"permissions: written but still missing: {', '.join(gone)}")
            return 1
        print(f"permissions set: {len(perm['allow'])} allow rules, {len(perm['additionalDirectories'])} folders, {nh} hooks in {path}")
        return 0
    gone = missing(a)
    if not gone:
        print("permissions: all set")
        return 0
    print(f"permissions: {len(gone)} missing. Run this once (the owner pastes it in PowerShell or cmd only if the run is refused):")
    print(paste_line(a))
    return 1


if __name__ == "__main__":
    sys.exit(main())
