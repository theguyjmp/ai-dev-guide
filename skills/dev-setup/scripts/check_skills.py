"""Keep the installed ai-dev-guide skills and subagents (agents/*.md) current; prints one line.

One `git ls-remote` compares the stored version (~/.claude/skills/.ai-dev-guide-check.json) with the repo's head and
installs on a difference; offline, slow or no git carries on with the installed skills. --force reinstalls even when
the version is unchanged, restoring a damaged skill folder.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile

REPO = "https://github.com/theguyjmp/ai-dev-guide.git"
SKILLS = os.path.join(os.path.expanduser("~"), ".claude", "skills")
AGENTS = os.path.join(os.path.expanduser("~"), ".claude", "agents")
STAMP = os.path.join(SKILLS, ".ai-dev-guide-check.json")
LS_REMOTE_TIMEOUT = 15  # seconds; the check runs first in every skill
CLONE_TIMEOUT = 120
GATE = os.path.join("scripts", "install_gate.py")  # a skill's own say on whether this host may install it now
GATE_TIMEOUT = 30
MAX_SECONDS = GATE_TIMEOUT + LS_REMOTE_TIMEOUT + CLONE_TIMEOUT + 45  # the hook's timeout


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
    """Replace the installed folder dst with src without ever leaving it empty: stage the copy beside it and swap it in,
    or write it over dst when a running process holds dst (rmtree then copytree once emptied overhaul-build)."""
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


class Refused(Exception):
    """A skill's install gate says this host may not install it now (its lines say why); the next check retries."""


def gate(src, names):
    """Run each new skill's install gate (GATE, from the clone) against the installed skills before any is replaced;
    raise Refused when one exits non-zero."""
    for n in names:
        path = os.path.join(src, n, GATE)
        if os.path.isfile(path):
            r = subprocess.run([sys.executable, "-I", path, SKILLS], capture_output=True, text=True,
                               timeout=GATE_TIMEOUT)
            if r.returncode:
                raise Refused(n + ": " + "; ".join((r.stdout + r.stderr).split("\n")[:3]).strip("; "))


def install(tmp):
    """Clone the repo to tmp and install its skills and subagents; the installed skill names."""
    git("clone", "-q", "--depth", "1", REPO, tmp)
    src = os.path.join(tmp, "skills")
    names = sorted(n for n in os.listdir(src) if os.path.isfile(os.path.join(src, n, "SKILL.md")))
    gate(src, names)
    for n in names:
        install_dir(os.path.join(src, n), os.path.join(SKILLS, n))
    agents = os.path.join(tmp, "agents")
    os.makedirs(AGENTS, exist_ok=True)
    for n in sorted(os.listdir(agents)) if os.path.isdir(agents) else []:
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
    except Refused as e:
        return report(state, "update refused (" + str(e) + "), using installed skills")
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
