"""Lane finisher: the writer's checks on a committed CLEAN branch, cheapest first (push.sh runs it before a trunk push).

  py -3 finish.py --slot N --name NAME [--tests ID_OR_FILE ...]

Last line: GATES OK or NOT SUBMITTED <reason>. Logs: state/finish/<name>-<step>.txt.
"""
from __future__ import annotations

import argparse, os, posixpath, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cargo_slots  # noqa: E402
import cargo_failures as cf  # noqa: E402
import harness as h  # noqa: E402
import drivelock  # noqa: E402  overhaul-build's, on the path harness set

COMPILE_STAGES = ("clippy", "unit", "quality")  # the gate's train_stage marks
TRAIN_WAIT = int(os.environ.get("FINISH_TRAIN_WAIT", "2700"))
POLL = 20


class NotSubmitted(Exception):
    """tags: not submitted, error, exception, finish, refusal, gate, branch, check failed, reason, lane, push"""
    pass


def train_compiling() -> str:
    """tags: train, compile, stage, running, pid, live, mark, clippy, unit, quality, status, wait"""
    mark = h.load(h.TRAIN_STAGE, {})
    stage = mark.get("stage", "")
    return stage if stage in COMPILE_STAGES and mark.get("pid") and drivelock.live(int(mark["pid"]), "") else ""


def run(cmd: str, cwd: Path, log: Path, slots, sleep=time.sleep, compiling=train_compiling) -> int:
    """cmd's exit code, output in log: after the train's compile stage (bounded) and inside one machine-wide slot.

    tags: run, command, shell, log, slot, cargo, wait, train, compile stage, exit code, subprocess, machine wide
    """
    waited = 0
    while compiling() and waited < TRAIN_WAIT:
        sleep(POLL)
        waited += POLL
    if waited:
        print(f"waited {waited}s for the train's compile stage")
    log.parent.mkdir(parents=True, exist_ok=True)
    procs: list = []
    with open(log, "w", encoding="utf-8") as out:
        def spawn():
            p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, env=h.run_env(h.qc_env(cwd)))
            procs.append(p)
            return p.pid, h.proc_start(p.pid)
        while not procs:
            try:
                slots.claim("finish", log.stem, spawn)
            except cargo_slots.Full:
                sleep(15)
        return procs[0].wait()




def changed(cwd: Path, base: str) -> list:
    """tags: changed, files, git diff, name status, rename, base, branch, list, sorted, merge base, source"""
    names = h.git("diff", "--name-only", f"{base}...HEAD", cwd=cwd).stdout.split()
    status = h.git("diff", "--name-status", f"{base}...HEAD", cwd=cwd).stdout.splitlines()
    return sorted(set(names) | {ln.split("\t")[1] for ln in status if ln.startswith("R")})


def _parents(f: str):
    p = posixpath.dirname(f)
    while p:
        yield p
        p = posixpath.dirname(p)


def pinned_tests(cwd: Path, files: list) -> list:
    """Test files under pin_dirs quoting a changed source file, or a directory holding one (below a source root).

    tags: pinned tests, test files, changed source, quote, directories, pin dirs, search, scan, select, affected, finish
    """
    src = [f for f in files if h.in_src(f) and f.endswith(tuple(h.P["src_exts"]))]
    roots = {d.rstrip("/") for d in h.P["src_dirs"]}
    dirs = {d for f in src for d in _parents(f) if d not in roots}
    quoted = [f'"{p}"' for p in src] + [f'"{d}"' for d in dirs] + [f'"{d}/"' for d in dirs]
    out = []
    for d in h.P["pin_dirs"]:
        for t in sorted((cwd / d).rglob("*")) if (cwd / d).is_dir() else []:
            if t.is_file() and t.suffix in h.P["src_exts"] and any(q in t.read_text(encoding="utf-8", errors="replace") for q in quoted):
                out.append(t.relative_to(cwd).as_posix())
    return out


def scope_pkgs(files: list) -> str:
    """tags: scope, packages, crates, cargo, selector, changed files, pkg, flags, workspace, rust, narrow, sort"""
    pk = {f"-p {h.CRATE}-{f.split('/')[1]}" if f.startswith("crates/") else f"-p {h.CRATE}"
          for f in files if f.startswith(("crates/", "src/", "tests/"))}
    return " ".join(sorted(pk))


def unit_red(cmd: str, cwd: Path, log: Path, slots) -> str:
    """'' or the new failures; main's own (the train's cached baseline) never count.

    tags: unit, red, tests, failures, baseline, new failures, cargo, verdict, log, known red, run, finish
    """
    rc = run(cmd, cwd, log, slots)
    text = log.read_text(encoding="utf-8", errors="replace")
    base = cf.from_keys(h.load("unit-baseline.json", {}).get("fails", []))
    red, failing = h.unit_verdict(subprocess.CompletedProcess(cmd, rc, text, ""), lambda: base, cwd=cwd)
    if not red:
        return ""
    return "; ".join(failing.without(base).keys()[:5]) or "the unit run failed and named no test"


def limits_problems(cwd: Path, base: str) -> str:
    """What the push breaks of the project's size and rule limits, by `base`'s own limits; the checker also refuses a
    push that deletes the limits file ('' when neither `base` nor the push has one).

    tags: limits, brevity, size, rules, check, push, base, problems, limits file, subprocess, refuse, quality
    """
    chk = Path(__file__).with_name("brevity_check.py")
    r = subprocess.run([sys.executable, str(chk), "--tree", str(cwd), "--base", base, "--also", str(h.REPO)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return "" if r.returncode == 0 else (r.stdout or r.stderr).strip()


def ready_to_submit(cwd) -> None:
    """A clean tree that fetches main and merges with it.

    tags: ready, submit, clean tree, fetch, merge tree, conflicts, main, dirty, git, precheck, refuse, branch
    """
    if h.git("status", "--porcelain", cwd=cwd).stdout.strip():
        raise NotSubmitted("dirty tree")
    if h.git("fetch", "-q", "origin", "main", cwd=cwd, check=False).returncode:
        raise NotSubmitted("fetch failed")
    if h.git("merge-tree", "--write-tree", "HEAD", "origin/main", cwd=cwd, check=False).returncode:
        raise NotSubmitted("conflicts with main")


def finish(slot: int, name: str, tests: list, scope: str, slots) -> None:
    """tags: finish, gates, lane, checks, self review, static, limits, tests, ratchets, unit, lint, quality, submit"""
    cwd, logs = h.slot_wt(slot), h.ST / "finish"
    step = lambda s: logs / f"{name}-{s}.txt"
    tmp = h.WT / "tmp" / f"{name}-{os.getpid()}"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp))
    ready_to_submit(cwd)
    for i in (1, 2):
        if dup := h.submit_dup(cwd):
            raise NotSubmitted(f"self-review {i}: {dup[:300]}")
    if bad := h.static_problems(cwd, "origin/main"):
        raise NotSubmitted(f"static checks: {bad[-600:]}")
    if bad := limits_problems(cwd, "origin/main"):
        raise NotSubmitted(f"size and rule limits: {bad[-600:]}")
    print("self-review x2, static and limits ok")
    files = changed(cwd, "origin/main")
    for t in sorted({t.split("::")[0] for t in tests} | set(pinned_tests(cwd, files))):
        if run(h.P["test_file"].replace("{file}", t).replace("{stem}", Path(t).stem), cwd, step(Path(t).stem), slots):
            raise NotSubmitted(f"test {t} red")
        print(f"test {t} ok")
    if h.P["shrink_cmd"] and run(h.P["shrink_cmd"], cwd, step("ratchets"), slots):
        raise NotSubmitted("shrink-only ratchets red")
    flag = h.P["scope_flag"] if scope == "crates" else ""
    if flag:
        if not (pkgs := scope_pkgs(files)):
            return print("no crate touched: unit and lint skipped")
        if red := unit_red(h.P["unit"].replace(flag, pkgs), cwd, step("unit"), slots):
            raise NotSubmitted(f"unit tests: {red}")
        lint = h.P["lint_strict"] or h.P["lint"]
        if lint and run(lint.replace(flag, pkgs), cwd, step("lint"), slots):
            raise NotSubmitted("strict lint")
        return print(f"unit and lint ok ({pkgs})")
    if red := unit_red(h.P["unit"], cwd, step("unit"), slots):
        raise NotSubmitted(f"unit tests: {red}")
    if q := h.quality_problems(cwd, "origin/main"):
        raise NotSubmitted(f"quality check: {q[-600:]}")
    print("unit and quality ok")


def main() -> int:
    """tags: main, cli, argparse, finish, slot, name, tests, entry point, exit code, gates ok, not submitted"""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--tests", nargs="*", default=[])
    a = ap.parse_args()
    slots = cargo_slots.CargoSlots(drivelock.live)
    try:
        finish(a.slot, a.name, a.tests, os.environ.get("FINISH_SCOPE", "crates"), slots)
        print("GATES OK")
        return 0
    except NotSubmitted as e:
        print(f"NOT SUBMITTED {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
