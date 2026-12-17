"""The generic floor's precheck (agent-tools plan section 3, AT3c): FLOOR_STAGES=precheck stops finish.py after its
cheap prefix and traces the verdict; the self-review is cached by (patch key, base); push.sh records the pass as
refs/precheck/<patch key> and its door refuses a patch with none. The patch key is AT4a's seam, faked here where
finish.py calls it. Temp repos, a stub finish.py in the push runs (as test_push_sh.py), fakes only.

  py -3 tests/test_precheck_floor.py
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"  # PATH order: on Windows Git bash, not System32 WSL

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402
from skill_lint import SHARED  # noqa: E402  (the engine skill's folder name, from its one owner)


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


def events(home: Path, step: str) -> list:
    p = home / "state" / "events.jsonl"
    rows = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return [r for r in rows if r.get("step") == step]


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    home, repo = d / "home", d / "repo"
    (home / "state").mkdir(parents=True)
    repo.mkdir()
    os.environ.update(HARNESS_HOME=str(home), HARNESS_WT=str(d / "wt"), HARNESS_REPO=str(repo),
                      HARNESS_STACK="rust", HARNESS_CRATE="app")
    git(repo, "init", "-q", "-b", "main")
    (repo / "README").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    sys.path.insert(0, str(SCRIPTS))
    import finish as f  # noqa: E402
    h = f.h

    # ---- finish.py: the cheap prefix only, through fakes of every stage
    ran, reviews, keys = [], [], []
    f.ready_to_submit = lambda cwd: ran.append("ready")
    h.slot_wt = lambda slot: repo
    h.submit_dup = lambda cwd: reviews.append(1) or ""
    h.static_problems = lambda cwd, base: ran.append("static") or ""
    f.limits_problems = lambda cwd, base: ran.append("limits") or ""
    f.run = lambda cmd, *a, **k: ran.append(f"run {cmd}") or 0
    f.unit_red = lambda cmd, *a, **k: ran.append(f"unit {cmd}") or ""
    h.quality_problems = lambda cwd, base: ran.append("quality") or ""
    f.patch_key = lambda base, sha, cwd: keys.append((base, sha)) or "a" * 40  # SEAM(AT4a) faked

    def main(stages: str, *argv: str) -> tuple[int, str]:
        os.environ["FLOOR_STAGES"] = stages
        out = d / "out.txt"
        sys.argv = ["finish.py", "--slot", "1", "--name", "n", "--tests", "tests/a.rs", *argv]
        old = sys.stdout
        with open(out, "w", encoding="utf-8") as sys.stdout:
            try:
                rc = f.main()
            finally:
                sys.stdout = old
        return rc, out.read_text(encoding="utf-8").strip().splitlines()[-1]

    rc, last = main("precheck")
    check("FLOOR_STAGES=precheck runs the cheap prefix and no test, unit, lint or quality step",
          rc == 0 and ran == ["ready", "static", "limits"] and len(reviews) == 2, (rc, ran, reviews))
    check("a precheck ends PRECHECK OK and never submits", last == "PRECHECK OK", last)
    ev = events(home, "precheck")
    check("a passed precheck is a check event, step precheck, outcome pass",
          [(e["event"], e["outcome"]) for e in ev] == [("check", "pass")] and ev[0]["inputs"], ev)
    base = git(repo, "rev-parse", "origin/main")
    check("the self-review is keyed by the patch key of origin/main..HEAD (AT4a's seam)",
          bool(keys) and keys[-1] == (base, git(repo, "rev-parse", "HEAD")), keys)

    ran.clear()
    rc, last = main("precheck")
    check("a cached self-review PASS is reused for the same patch key and base", rc == 0 and len(reviews) == 2, reviews)
    git(repo, "commit", "-q", "--allow-empty", "-m", "main moves")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    rc, last = main("precheck")
    check("a cached self-review PASS is not reused on another base", rc == 0 and len(reviews) == 4, reviews)

    h.submit_dup = lambda cwd: reviews.append(1) or "dup of x"
    f.patch_key = lambda base, sha, cwd: "b" * 40
    for _ in (1, 2):
        rc, last = main("precheck")
    check("a duplicate verdict is never cached: each run reviews again", rc == 1 and len(reviews) == 6
          and last.startswith("NOT SUBMITTED self-review"), (rc, last, reviews))
    ev = events(home, "precheck")
    check("a red precheck is a check event, outcome red, inputs the failing stage",
          (ev[-1]["outcome"], ev[-1]["inputs"]) == ("red", ["self-review"]), ev[-1])

    h.submit_dup = lambda cwd: ""
    h.static_problems = lambda cwd, base: "S25 unwrap"
    rc, last = main("precheck")
    ev = events(home, "precheck")
    check("a static red names the static stage", rc == 1 and ev[-1]["inputs"] == ["static"], (rc, ev[-1]))
    rc, last = main("lint")
    check("an unknown FLOOR_STAGES is refused, never run as all stages",
          rc == 1 and last.startswith("NOT SUBMITTED FLOOR_STAGES=lint"), (rc, last))

    # ---- push.sh: the pass ref and the door (stub finish.py, as test_push_sh.py)
    skills, prepo = d / "skills", d / "prepo"
    kit = skills / "fleet-train" / "scripts"
    for skill in ("fleet-train", SHARED):
        shutil.copytree(SCRIPTS.parents[1] / skill / "scripts", skills / skill / "scripts",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        shutil.copy(SCRIPTS.parents[1] / skill / "SKILL.md", skills / skill / "SKILL.md")
    (kit / "finish.py").write_text(
        "import os\n"
        f"open({str(d / 'checks')!r}, 'a').write('x')\n"
        "print('PRECHECK OK' if os.environ.get('FLOOR_STAGES') == 'precheck' else 'GATES OK')\n", encoding="utf-8")
    prepo.mkdir()
    git(prepo, "init", "-q", "-b", "main")
    (prepo / "README").write_text("x\n", encoding="utf-8")
    git(prepo, "add", "-A")
    git(prepo, "commit", "-qm", "root")
    git(prepo, "branch", "integ")
    git(prepo, "branch", "verified")
    phome = d / "phome"
    (phome / "state" / "trunk").mkdir(parents=True)
    env = {**os.environ, "HARNESS_REPO": str(prepo), "HARNESS_HOME": str(phome), "HARNESS_REVERT_POLL": "0.2",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "t"}
    env.pop("FLOOR_STAGES", None)

    def push(name: str, cwd: Path = prepo, **extra) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(kit / "push.sh"), "1", name, "R1"], cwd=cwd, capture_output=True, text=True,
                              env={**env, **extra})

    def work(name: str, cwd: Path = prepo) -> None:
        git(cwd, "checkout", "-q", "-B", f"work-{name}", "integ")
        (cwd / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        git(cwd, "add", "-A")
        git(cwd, "commit", "-qm", name)

    def checks() -> int:
        return len((d / "checks").read_text(encoding="utf-8")) if (d / "checks").exists() else 0

    def passes() -> dict:
        refs = git(prepo, "for-each-ref", "--format=%(refname) %(subject)", "refs/precheck/")
        return {ln.split()[0].rsplit("/", 1)[1]: ln.split(" ", 1)[1] for ln in refs.splitlines()}

    work("a")
    r = push("a", FLOOR_STAGES="precheck")
    last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    key = last.split()[2] if last.startswith("PRECHECK OK ") else ""
    check("a precheck run records refs/precheck/<patch key>, a commit `PRECHECK OK <key> <base>`, last line the same",
          r.returncode == 0 and passes().get(key) == last and last == f"PRECHECK OK {key} {git(prepo, 'rev-parse', 'integ')}",
          (r.returncode, r.stdout[-300:], r.stderr[-300:], passes()))
    check("a precheck run pushes nothing and keeps no receipt for a later PUSH_CHECKED push",
          "a.txt" not in git(prepo, "ls-tree", "--name-only", "integ")
          and not (phome / "state" / "trunk" / "push-a.receipt").exists(), r.stdout[-200:])

    git(prepo, "checkout", "-q", "integ")
    (prepo / "other.txt").write_text("o\n", encoding="utf-8")
    git(prepo, "add", "-A")
    git(prepo, "commit", "-qm", "integ moves")
    git(prepo, "checkout", "-q", "work-a")
    r = push("a", PUSH_CHECK_ONLY="1")
    n = checks()
    git(prepo, "checkout", "-q", "integ")
    (prepo / "more.txt").write_text("m\n", encoding="utf-8")
    git(prepo, "add", "-A")
    git(prepo, "commit", "-qm", "integ moves again")
    git(prepo, "checkout", "-q", "work-a")
    r = push("a", PUSH_CHECKED="1")
    check("a clean rebase keeps the pass: the rebased commit finds it by key and the kept checks push, none rerun",
          r.returncode == 0 and checks() == n and list(passes()) == [key]
          and "a.txt" in git(prepo, "ls-tree", "--name-only", "integ"), (r.returncode, checks(), n, r.stdout[-300:], passes()))

    git(prepo, "checkout", "-q", "-B", "work-e", "integ")
    r = push("e")
    ev = events(phome, "precheck")
    check("a push whose patch has no pass (an empty patch) is refused at the door, traced refuse rule AT-P2",
          r.returncode == 1 and r.stdout.strip().splitlines()[-1] == "NOT PUSHED no precheck pass for this patch"
          and ev and ev[-1]["event"] == "precheck" and ev[-1]["kind"] == "refuse" and ev[-1]["rule"] == "AT-P2",
          (r.returncode, r.stdout[-300:], r.stderr[-300:], ev))

    wt2 = d / "wt2"
    git(prepo, "worktree", "add", "-q", "-b", "work-c", str(wt2), "integ")
    work("b")
    work("c", wt2)
    res: dict = {}
    runs = [threading.Thread(target=lambda n=n, c=c: res.__setitem__(n, push(n, c, FLOOR_STAGES="precheck")))
            for n, c in (("b", prepo), ("c", wt2))]
    for t in runs:
        t.start()
    for t in runs:
        t.join()
    keys2 = [res[n].stdout.strip().splitlines()[-1].split()[2] for n in ("b", "c") if res[n].returncode == 0]
    check("two builders' passes are written at once, one ref per patch key",
          len(keys2) == 2 and keys2[0] != keys2[1] and all(k in passes() for k in keys2),
          ({n: (r.returncode, r.stdout[-200:]) for n, r in res.items()}, passes()))

done()
