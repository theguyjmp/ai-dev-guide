"""push.sh on a toy repo (stub finish.py): a clean push lands, a push held by a verifier revert waits for it and pushes
again without running its checks twice (the project, 12-09: a held push threw away 90 minutes of checks), a held push's
passed checks are reused by PUSH_CHECKED=1, and a changed patch is never reused.

Usage: py -3 tests/test_push_sh.py"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"  # PATH order: on Windows Git bash, not System32 WSL


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402
from skill_lint import SHARED  # noqa: E402  (the engine skill's folder name, from its one owner)


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    skills, repo, home = d / "skills", d / "repo", d / "home"
    kit = skills / "fleet-train" / "scripts"  # a skills folder laid out as check_skills.py installs it
    for skill in ("fleet-train", SHARED):
        shutil.copytree(SCRIPTS.parents[1] / skill / "scripts", skills / skill / "scripts",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        shutil.copy(SCRIPTS.parents[1] / skill / "SKILL.md", skills / skill / "SKILL.md")
    (kit / "finish.py").write_text(f"open({str(d / 'checks')!r}, 'a').write('x')\nprint('unit ok')\nprint('GATES OK')\n",
                                   encoding="utf-8")
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    git(repo, "branch", "integ")
    git(repo, "branch", "verified")
    state = home / "state" / "trunk"
    state.mkdir(parents=True)
    env = {**os.environ, "HARNESS_REPO": str(repo), "HARNESS_HOME": str(home), "HARNESS_REVERT_POLL": "0.2",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "t"}

    def push(name: str, **extra) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(kit / "push.sh"), "1", name, "R1"], cwd=repo, capture_output=True, text=True,
                              env={**env, **extra})

    def work(name: str, text: str) -> None:
        git(repo, "checkout", "-q", "-B", f"work-{name}", "integ")
        (repo / f"{name}.txt").write_text(text, encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", name)

    def checks() -> int:
        return len((d / "checks").read_text(encoding="utf-8")) if (d / "checks").exists() else 0

    work("a", "a\n")
    r = push("a")
    check("a clean push lands after one run of the checks", r.returncode == 0 and checks() == 1
          and "a.txt" in git(repo, "ls-tree", "--name-only", "integ"), (r.returncode, r.stdout[-300:], r.stderr[-300:]))

    work("b", "b\n")
    marker = state / "reverting.json"
    marker.write_text(json.dumps({"specs": ["x"], "t": time.time(), "pid": os.getpid()}), encoding="utf-8")
    threading.Timer(1.0, lambda: marker.unlink()).start()
    t0 = time.time()
    r = push("b")
    check("a push held by a revert waits for it, then lands without running its checks again",
          r.returncode == 0 and time.time() - t0 >= 0.9 and checks() == 2
          and "b.txt" in git(repo, "ls-tree", "--name-only", "integ"), (r.returncode, checks(), r.stdout[-300:]))

    work("c", "c\n")
    (state / "hold.txt").write_text("held by hand\n", encoding="utf-8")
    r = push("c")
    check("a held push exits 3 and keeps its passed checks", r.returncode == 3 and checks() == 3
          and (state / "push-c.receipt").exists(), (r.returncode, r.stdout[-200:]))
    (state / "hold.txt").unlink()
    r = push("c", PUSH_CHECKED="1")
    check("PUSH_CHECKED=1 pushes with the kept checks, running none", r.returncode == 0 and checks() == 3
          and "c.txt" in git(repo, "ls-tree", "--name-only", "integ"), (r.returncode, checks(), r.stdout[-300:]))

    work("e", "e\n")
    (state / "hold.txt").write_text("held by hand\n", encoding="utf-8")
    push("e")
    (state / "hold.txt").unlink()
    (repo / "e.txt").write_text("e changed\n", encoding="utf-8")
    git(repo, "commit", "-qam", "e changed")
    r = push("e", PUSH_CHECKED="1")
    check("a changed patch is never reused: the checks run again", r.returncode == 0 and checks() == 5,
          (r.returncode, checks(), r.stdout[-300:]))

    # the one floor: a check-only run runs every check and pushes nothing; the push after it reuses that check
    work("g", "g\n")
    r = push("g", PUSH_CHECK_ONLY="1")
    check("PUSH_CHECK_ONLY=1 runs the checks, ends CHECKED and pushes nothing", r.returncode == 0 and checks() == 6
          and r.stdout.strip().splitlines()[-1].startswith("CHECKED g ")
          and "g.txt" not in git(repo, "ls-tree", "--name-only", "integ"), (r.returncode, checks(), r.stdout[-300:]))
    r = push("g", PUSH_CHECKED="1")
    check("the push after a check-only run reuses its checks", r.returncode == 0 and checks() == 6
          and "g.txt" in git(repo, "ls-tree", "--name-only", "integ"), (r.returncode, checks(), r.stdout[-300:]))

    # a skill sync lands mid-check: the push keeps running the scripts it started on (its pinned copy)
    work("f", "f\n")
    real_trunk = (kit / "trunk.py").read_bytes()
    (kit / "finish.py").write_text(f"open({str(kit / 'trunk.py')!r}, 'w').write('raise SystemExit(9)')\n"
                                   "print('GATES OK')\n", encoding="utf-8")
    r = push("f")
    synced = (kit / "trunk.py").read_text(encoding="utf-8")
    (kit / "trunk.py").write_bytes(real_trunk)
    check("a check pins its scripts: a sync mid-check changes neither its trunk.py nor its verdict",
          r.returncode == 0 and synced.startswith("raise") and "f.txt" in git(repo, "ls-tree", "--name-only", "integ"),
          (r.returncode, r.stdout[-300:], r.stderr[-300:]))

    # the pin is a skills folder: the pinned push imports overhaul-build code through the one bootstrap, inside the pin
    work("h", "h\n")
    shared = skills / SHARED / "scripts" / "fntable.py"
    real_shared = shared.read_bytes()
    (kit / "finish.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        'sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))\n'
        f"open({str(shared)!r}, 'w').write('raise SystemExit(9)')\n"
        f"import fntable\nopen({str(d / 'loaded')!r}, 'w').write(fntable.__file__)\nprint('GATES OK')\n", encoding="utf-8")
    r = push("h")
    shared.write_bytes(real_shared)
    loaded = Path((d / "loaded").read_text(encoding="utf-8")) if (d / "loaded").exists() else Path()
    check("the pinned push resolves an overhaul-build module inside the pin; a sync of it mid-check changes nothing",
          r.returncode == 0 and (home / "state" / "pins") in loaded.parents and "h.txt" in git(repo, "ls-tree", "--name-only", "integ"),
          (r.returncode, loaded, r.stdout[-300:], r.stderr[-300:]))
    pins = {p.name for p in (home / "state" / "pins").iterdir()}
    again = subprocess.run([sys.executable, str(kit / "harness.py"), "pin"], capture_output=True, text=True, env=env)
    check("the same files reuse one pin folder", again.returncode == 0 and Path(again.stdout.strip()).name in pins
          and {p.name for p in (home / "state" / "pins").iterdir()} == pins, (again.stdout, again.stderr[-300:], pins))

done()
