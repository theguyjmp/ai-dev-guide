"""Keep the installed ai-dev-guide skills and subagents current: every call compares the installed version with the
repo's head and installs the repo's skills when they differ.

Prints one line. The installed version is stored in ~/.claude/skills/.ai-dev-guide-check.json. The comparison is one
`git ls-remote` with a short timeout; offline, slow or no git prints one line and carries on with the installed
skills. --force reinstalls every repo skill even when the version is unchanged (dev-setup's install step and
install.ps1), so a missing or damaged skill folder is restored. The repo's agents/*.md (Claude Code subagents: search,
grep, audit) install into ~/.claude/agents the same way.
"""
import argparse, json, os, shutil, subprocess, tempfile

REPO = "https://github.com/theguyjmp/ai-dev-guide.git"
SKILLS = os.path.join(os.path.expanduser("~"), ".claude", "skills")
AGENTS = os.path.join(os.path.expanduser("~"), ".claude", "agents")
STAMP = os.path.join(SKILLS, ".ai-dev-guide-check.json")
LS_REMOTE_TIMEOUT = 15  # seconds: the check runs first in every skill, so a slow network must not stall it
CLONE_TIMEOUT = 120
MAX_SECONDS = LS_REMOTE_TIMEOUT + CLONE_TIMEOUT + 45  # the longest a call runs (the hook's timeout), copying included


def load():
    try:
        with open(STAMP, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(state):
    os.makedirs(SKILLS, exist_ok=True)
    with open(STAMP, "w", encoding="utf-8") as f:
        json.dump(state, f)


def install_dir(src, dst):
    """Replace the installed folder dst with src, never leaving it empty or half-copied: the new copy is staged beside
    it and swapped in. When dst cannot be moved (a running process holds it), the new copy is written over it instead.
    12-09: rmtree then copytree emptied overhaul-build when the copy hit a folder rmtree could not remove, and the
    harness that imports its scripts stopped."""
    new, old = dst + ".new", dst + ".old"
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(src, new)
    try:
        if os.path.exists(dst):
            os.replace(dst, old)
        os.replace(new, dst)
    except OSError:
        shutil.copytree(new, dst, dirs_exist_ok=True)
    finally:
        shutil.rmtree(new, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def git(*args, cwd=None, timeout=CLONE_TIMEOUT):
    """Stdout of a git command; it never waits on a credential prompt."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout, check=True,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout


def remote_head():
    return git("ls-remote", REPO, "refs/heads/main", timeout=LS_REMOTE_TIMEOUT).split()[0]


def install(tmp):
    """Clone the repo to tmp and install its skills and subagents; the installed skill names."""
    git("clone", "-q", "--depth", "1", REPO, tmp)
    src = os.path.join(tmp, "skills")
    names = sorted(n for n in os.listdir(src) if os.path.isfile(os.path.join(src, n, "SKILL.md")))
    for n in names:
        # Replace each repo skill whole; skill folders the owner has that are not in the repo are kept.
        install_dir(os.path.join(src, n), os.path.join(SKILLS, n))
    agents = os.path.join(tmp, "agents")
    os.makedirs(AGENTS, exist_ok=True)
    for n in sorted(os.listdir(agents)) if os.path.isdir(agents) else []:
        # Replace each repo subagent file; the owner's own agent files are kept.
        if n.endswith(".md"):
            shutil.copyfile(os.path.join(agents, n), os.path.join(AGENTS, n))
    return names


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="reinstall every repo skill even when the version is unchanged")
    return ap.parse_args(argv)


def report(state, result):
    state["result"] = result
    save(state)
    print("skills: " + result)


def main(argv=None):
    force = parse(argv).force
    state = load()
    try:
        remote = remote_head()
    except (OSError, subprocess.SubprocessError, IndexError) as e:
        # Offline, slow or no git: say so and carry on with the installed skills.
        return report(state, "check failed (" + type(e).__name__ + "), using installed skills")
    old = state.get("sha")
    if old == remote and not force:
        return report(state, "up to date at " + remote[:7])
    tmp = tempfile.mkdtemp(prefix="ai-dev-guide-")
    try:
        names = install(tmp)
    except (OSError, subprocess.SubprocessError) as e:
        return report(state, "update failed (" + type(e).__name__ + "), using installed skills")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    state["sha"] = remote
    if old == remote:
        report(state, "reinstalled at " + remote[:7] + " (" + ", ".join(names) + ")")
    else:
        report(state, "UPDATED " + (old or "unknown")[:7] + " -> " + remote[:7] + " (" + ", ".join(names)
               + "); re-read the SKILL.md you are running")


if __name__ == "__main__":
    main()
