"""The desk: a second Windows machine (ssh, cmd shell) running tests from a git bundle. Cargo acceptance splits into
units across both machines for the earliest finish by measured throughput; other runners send every run there (`job`).
A timed-out unit is no verdict, never a train error: it splits. No verdict raises Unavailable. On with
<state>/desk-on or [desk] host; HARNESS_DESK=0/1 overrides.

  py -3 desk.py accept --rid R   # desk side (run.cmd)
"""
from __future__ import annotations

import argparse, hashlib, json, os, re, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class Conf:
    """tags: desk, config, remote, host, ssh, settings, dataclass, lease, project, root, environment, machine"""
    host: str
    root: str
    env: str  # cmd.exe prefix
    configured: bool
    lease: str = ""  # desk_lease.py home on a shared desk
    project: str = ""  # this project's name there


def load_conf(environ, home: Path) -> Conf:
    """HARNESS_REMOTE_* beat [desk] host, root, env, path (dirs put first on PATH), lease + project (a shared desk).

    tags: load, config, read, parse, toml, environment variables, desk, remote host, settings, override, path, lease
    """
    toml = home / "harness.toml"
    t = {}
    if toml.exists():
        import tomllib
        t = tomllib.loads(toml.read_text(encoding="utf-8")).get("desk", {})
    env = environ.get("HARNESS_REMOTE_ENV") or t.get("env") or "set CARGO_BUILD_JOBS=3"
    if t.get("path"):
        env += f'&& set "PATH={";".join(t["path"])};%PATH%"'
    lease, project = t.get("lease", ""), t.get("project", "")
    if bool(lease) != bool(project):
        raise ValueError("[desk] lease and project go together: the lease home on the desk and this project's name")
    return Conf(environ.get("HARNESS_REMOTE_HOST") or t.get("host") or "remote-host",
                environ.get("HARNESS_REMOTE_ROOT") or t.get("root") or "D:\\fleet", env, bool(t.get("host")), lease,
                project)


CONF = load_conf(os.environ, Path(os.environ.get("HARNESS_HOME", str(Path(__file__).parent))))
HOST, ROOT, ENV = CONF.host, CONF.root, CONF.env
LEASE, PROJECT = CONF.lease, CONF.project
KIT = ROOT + "\\desk-kit"
SCRIPTS = Path(__file__).resolve().parents[1].name + "\\scripts"  # this folder in the kit (codewatch.kit_layout)
ACCEPT = f"py -3 -u {SCRIPTS}\\desk.py accept --rid %1"  # from the kit root
RREPO = ROOT + "\\repo.git"
ON = "desk-on"
MAX_UNITS = 12  # place() tries 2^n splits
UNITS = min(MAX_UNITS, int(os.environ.get("HARNESS_DESK_UNITS", "8")))  # the parallel unit + solo units
MIN_TESTS = 60  # fewer (probe, bisect): setup outweighs the gain
POOL = 10  # run_tests_cargo's parallel binaries
LINK_SECS = 6.0
SOLO_SECS = 120.0  # solo test with no recorded run
LATE = (3.0, 1500.0)  # 3 x the unit's cost + 25 min (a cold build)
POLL_SECS = 20
BUSY_LOAD = 70.0  # cold start: no unit runs here above this CPU %
LOAD_SECS = 2.0
RATES = "unit-rates.json"  # {machine: {kind: [[ts, wall secs / unit cost], ...]}}, newest last
RATE_KEEP = 3  # samples kept per machine and kind (median)
RATE_TTL = {"here": 12 * 3600.0}  # this machine's load swings; the desk's samples do not age
MACHINES, KINDS = ("here", "desk"), ("par", "solo")
KIT_SIG = "desk-kit.json"
LOCAL_ONLY = ("HARNESS_HOME", "HARNESS_REPO", "HARNESS_WT", "HARNESS_DESK", "HARNESS_LOG_DIR",
              "HARNESS_REMOTE_", "HARNESS_CLOUD_")  # paths or switches of this machine: never forwarded


class Unavailable(Exception):
    """No desk verdict: never a pass or a fail.

    tags: error, exception, desk, no verdict, unavailable, remote, unreachable, timeout, refusal, fail, not pass
    """


def on(st: Path) -> bool:
    """tags: desk, enabled, switch, flag, check, on off, environment variable, state file, configured, remote, offload, toggle"""
    env = os.environ.get("HARNESS_DESK", "")
    return env == "1" if env in ("0", "1") else (st / ON).exists() or CONF.configured


def offload(h) -> bool:
    """Every test run goes to the desk (cargo splits acceptance only).

    tags: offload, send, remote, desk, test run, cargo, acceptance, predicate, decide, delegate, run tests, machine
    """
    return h.P["accept"] != "cargo" and on(h.ST)


def ssh(h, cmd: str, timeout=180) -> subprocess.CompletedProcess:
    """tags: ssh, remote, command, run, execute, shell, timeout, connect, desk, subprocess, batch mode, host"""
    try:
        return h.sh(["ssh", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=30", "-o", "BatchMode=yes", HOST, cmd],
                    check=False, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(cmd, 124, "", f"timeout {e}")


def scp(h, src, dst: str, timeout=600) -> bool:
    """tags: scp, copy, upload, transfer, file, remote, desk, ssh, send, timeout, host, push file"""
    try:
        return h.sh(["scp", "-q", "-o", "ConnectTimeout=20", "-o", "BatchMode=yes", str(src), f"{HOST}:{dst}"],
                    check=False, timeout=timeout).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def send(h, sha: str) -> str:
    """main and sha into the desk's bare repo as a bundle (refs/desk/base: its main). "" or why not.

    tags: send, bundle, git, upload, sha, remote repo, desk, ref, scp, sync, push commits, incremental
    """
    work = h.ST / "desk"
    work.mkdir(exist_ok=True)
    h.git("update-ref", "refs/desk/gate", sha)
    base = h.git("rev-parse", "-q", "--verify", "refs/desk/base", check=False).stdout.strip()
    main = h.git("rev-parse", "main").stdout.strip()
    neg = [f"^{base}"] if base else []
    refs = [ref for ref, tip in (("refs/heads/main", main), ("refs/desk/gate", sha))
            if h.git("rev-list", "--count", tip, *neg, check=False).stdout.strip() != "0"]
    cmds, err = [], ""
    if refs:
        bundle = work / "send.bundle"
        bundle.unlink(missing_ok=True)
        r = h.git("bundle", "create", str(bundle), *refs, *neg, check=False)
        if r.returncode != 0 or not scp(h, bundle, f"{ROOT}\\desk.bundle"):
            return "bundle to desk failed: " + r.stderr[-200:]
        cmds.append(f"git -C {RREPO} fetch -q {ROOT}\\desk.bundle +refs/*:refs/desk-in/*")
    cmds += [f"git -C {RREPO} update-ref refs/heads/main {main}", f"git -C {RREPO} update-ref refs/desk/gate {sha}",
             f"git -C {RREPO} rev-parse refs/desk/gate"]
    r = ssh(h, " && ".join(cmds), timeout=600)
    if r.stdout.strip() != sha:
        h.git("update-ref", "-d", "refs/desk/base", check=False)  # the next gate sends everything
        err = "desk repo update failed: " + (r.stdout + r.stderr)[-200:]
    else:
        h.git("update-ref", "refs/desk/base", "main")
    return err


def kit_files(h) -> dict:
    """{kit path: source}: this code in the one kit layout (codewatch.kit_layout, N40), harness.toml at the root.

    tags: kit, files, layout, scripts, harness, toml, map, copy list, desk, package, source, bundle
    """
    import codewatch
    toml = h.HOME / "harness.toml"
    return codewatch.kit_layout(h.SKILLS, h.kit_skills(), h.HOME) | ({toml.name: toml} if toml.exists() else {})


def runner_scripts(h) -> dict:
    """tags: scripts, generate, cmd, powershell, start, stop, run, environment, desk, windows, process, detached, runner, batch file"""
    keep = {k: v for k, v in os.environ.items() if k.startswith("HARNESS_") and not k.startswith(LOCAL_ONLY)}
    env = "".join(f'set "{k}={v}"\r\n' for k, v in sorted({**keep, "HARNESS_HOME": KIT, "HARNESS_REPO": RREPO,
                                                           "HARNESS_WT": ROOT + "\\vh"}.items()))
    return {
        "run.cmd": f"@echo off\r\n{ENV}\r\n{env}cd /d {KIT}\r\n"
                   f"{leased(ACCEPT)} > runs\\%1.out 2>&1\r\n",
        "start.ps1": "param($rid)\r\n" f"$k = '{KIT}'\r\n"
                     "Remove-Item \"$k\\runs\\$rid.result.json\" -ErrorAction SilentlyContinue\r\n"
                     "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
                     "@{CommandLine=\"cmd /c `\"$k\\run.cmd`\" $rid\"; CurrentDirectory=$k}\r\n"
                     "Set-Content \"$k\\runs\\$rid.pid\" $r.ProcessId\r\n\"pid $($r.ProcessId) rc $($r.ReturnValue)\"\r\n",
        "stop.cmd": f"@echo off\r\nif exist {KIT}\\runs\\%1.pid for /f %%p in ({KIT}\\runs\\%1.pid) do taskkill /T /F /PID %%p\r\n",
    }


def lease(args: str) -> str:
    """desk_lease.py from the kit (N40); the lease home holds only config and state.

    tags: lease, command, build, desk lease, shared desk, project, ssh, priority, home, cli, arguments, kit
    """
    return f"py -3 {in_kit(SCRIPTS + '/desk_lease.py')} --home {LEASE} {args} --project {PROJECT}"


def leased(cmd: str) -> str:
    """cmd under the desk lease of a shared desk (desk_lease.py run: deferred or yielded = no verdict).

    tags: lease, wrap, command, shared desk, deferred, yield, run, result file, job, guard, defer, priority
    """
    if not LEASE:
        return cmd
    return lease("run") + f" --job %1 --result {KIT}\\runs\\%1.result.json -- {cmd}"


def lease_refusal(h) -> str:
    """Why the desk lease refuses a run now ("" = go), the kit sent first; any exit but not-now resends the kit.

    tags: lease, refuse, check, desk, may start, not now, reason, ssh, kit resend, shared desk, gate, decide
    """
    if not LEASE:
        return ""
    why = kit(h)
    if why:
        return "desk lease: " + why
    r = ssh(h, lease("may"), timeout=180)
    if r.returncode == 0:
        return ""
    import drivelock
    if r.returncode != drivelock.NOT_NOW:
        h.save(KIT_SIG, {})
    return "desk lease: " + ((r.stdout or r.stderr).strip().splitlines() or [f"exit {r.returncode}"])[0][:300]


def in_kit(rel: str) -> str:
    """tags: kit, path, join, windows path, backslash, desk, root, file, relative, convert, location, resolve"""
    return KIT + "\\" + rel.replace("/", "\\")


def kit(h) -> str:
    """The kit into <ROOT>\\desk-kit when it changed. "" or why not.

    tags: kit, sync, upload, hash, signature, scp, mkdir, desk, scripts, changed, cache, resend, deploy
    """
    local = h.ST / "desk" / "kit"
    local.mkdir(parents=True, exist_ok=True)
    for name, text in runner_scripts(h).items():
        (local / name).write_text(text, encoding="utf-8", newline="")
    files = sorted({**kit_files(h), **{p.name: p for p in local.iterdir()}}.items())
    sig = hashlib.sha1(b"".join(rel.encode() + p.read_bytes() for rel, p in files) + f"{HOST}|{KIT}".encode()).hexdigest()
    if h.load(KIT_SIG, {}).get("sig") == sig:
        return ""
    dirs = sorted({"runs", "state"} | {rel.rpartition("/")[0] for rel, _ in files} - {""})
    ssh(h, "mkdir " + " ".join(map(in_kit, dirs)) + " 2>nul & echo ok")
    bad = [rel for rel, p in files if not scp(h, p, in_kit(rel))]
    if bad:
        return "kit scp failed: " + " ".join(bad)
    h.save(KIT_SIG, {"sig": sig})
    return ""


def start(h, rid: str, spec: dict) -> str:
    """tags: start, launch, run, desk, spec, json, scp, powershell, detached process, remote, job, begin"""
    p = h.ST / "desk" / f"{rid}.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(spec), encoding="utf-8")
    r = ssh(h, f"powershell -NoProfile -ExecutionPolicy Bypass -File {KIT}\\start.ps1 {rid}") \
        if scp(h, p, f"{KIT}\\runs\\{rid}.json") else subprocess.CompletedProcess("", 1, "", "scp failed")
    if "rc 0" in r.stdout:
        return ""
    h.save(KIT_SIG, {})  # the desk may have lost its kit: resend next gate
    return (r.stdout + r.stderr)[-300:] or f"exit {r.returncode}"


def poll(h, rid: str):
    """tags: poll, result, read, json, ssh, desk, remote, wait, status, fetch, check done, file"""
    r = ssh(h, f"type {KIT}\\runs\\{rid}.result.json")
    if r.returncode == 0 and r.stdout.strip().startswith("{"):
        try:
            return json.loads(r.stdout)
        except ValueError:
            pass
    return None


def absorb(h, res: dict, head: str) -> str:
    """Merge a desk result's perf debt and events here. "" or why it is no verdict.

    tags: absorb, merge, result, perf debt, events, trace, desk, head check, env fault, validate, import, verdict
    """
    for line in res.get("perf_debt", []):
        try:
            h.record_perf_debt(h.PerfDebt(**json.loads(line)))
        except (ValueError, TypeError) as e:  # a desk on other code: named, never written untyped
            h.event("desk_perf_debt_refused", why=f"{type(e).__name__}: {e}"[:200], line=line[:200])
    for d in filter(None, map(h.tracelog.parse, res.get("events", []))):  # re-emitted typed, under its desk_ name
        h.tracelog.emit(h.ST / "events.jsonl", replace(d, name="desk_" + d.name))
    why = res.get("error") or ("" if res.get("head") == head else f"desk head {res.get('head')} != {head}")
    pat = h.P.get("env_fail_re")
    if not why and pat and re.search(pat, res.get("log") or ""):
        why = "desk toolchain env fault"
    return why or unit_env(h, res)


ENV_UNIT = "desk unit did not build: "
REMOVED = re.compile(r"Removed (\d+) files")


def workspace_packages(h, tree: str) -> dict:
    """{package or lib crate name: package} of the desk tree's cargo workspace; {} unreadable.

    tags: cargo, workspace, packages, metadata, crate names, lib targets, map, ssh, desk, rust, parse json, offline
    """
    r = ssh(h, f'{ENV}&& cd /d "{tree}" && cargo metadata --no-deps --format-version 1 --offline', timeout=300)
    try:
        pkgs = json.loads(r.stdout)["packages"]
    except (ValueError, KeyError, TypeError):
        return {}
    return {n: p["name"] for p in pkgs for n in [p["name"]] + [t["name"].replace("-", "_") for t in p.get("targets", [])
                                                               if "lib" in t.get("kind", []) or "rlib" in t.get("kind", [])]}


def clean_packages(h, tree: str, target: str, packages: list) -> dict:
    """`cargo clean -p <package> --release` in the desk's target dir: {package: files removed}, whatever the exit
    code.

    tags: cargo clean, packages, release, target dir, remove files, desk, rebuild, stale, count removed, ssh, rust, cache
    """
    if not packages or not tree:
        return {p: 0 for p in packages}
    each = " & ".join(f'echo @@{p} & cargo clean -p {p} --release --target-dir "{target}" --offline 2>&1'
                      for p in packages)
    out = ssh(h, f'{ENV}&& cd /d "{tree}" && ({each})', timeout=1800).stdout or ""
    got = {p: 0 for p in packages}
    for part in out.split("@@")[1:]:
        name, _, rest = part.partition("\n")
        if name.strip() in got:
            got[name.strip()] = sum(int(n) for n in REMOVED.findall(rest))
    return got


def unit_env(h, res: dict) -> str:
    """An unbuilt unit (build_failed) is an env fault, not a red: event, `cargo clean -p` in the desk's target dir the
    library packages its errors name (a bin's only if its own objects are: that rebuilds every test binary), ENV_UNIT
    + why; else "". Desk.poll re-runs it once.

    tags: env fault, unbuilt unit, build failed, cargo clean, library packages, event, retry, desk, linked, diagnose, stale objects, repair
    """
    ok = h.P.get("accept") == "cargo" and "tests" in res and res.get("fails") and res.get("target")
    f = h.cf.parse(res.get("log") or "") if ok else h.cf.CargoFailures()
    if not f.build_failed:
        return ""
    tree = res.get("tree") or ""
    ws = workspace_packages(h, tree) if f.linked and tree else {}
    stale = list(dict.fromkeys([ws[c] for c in f.linked if c in ws] + list(f.lib_packages)))
    removed = {p: n for p, n in clean_packages(h, tree, res["target"], stale).items() if n}
    h.event("desk_unit_env", rid=res.get("rid"), unbuilt=list(f.unbuilt), linked=list(f.linked), packages=stale,
            removed=removed, tests=len(res["tests"]), cleaned=bool(removed))
    return ENV_UNIT + ", ".join(f.unbuilt) + (f" (cargo clean -p {' -p '.join(removed)})" if removed
                                              else " (nothing cleaned)")


def run_op(h, spec: dict) -> dict:
    """tags: run, operation, tests, cmd, alone, spec, dispatch, desk side, result, unit runs, cargo, solo, fails, timings"""
    op = spec.get("op", "tests")
    if op == "cmd":
        runs = [{"rc": r.returncode, "out": r.stdout + r.stderr}
                for r in h.unit_runs(spec["cmds"], timeout=spec["timeout"], first_fail=spec["first_fail"])]
        return {"runs": runs, "log": "\n".join(r["out"] for r in runs if r["rc"])[-20000:]}
    if op == "alone":
        return {"red": h.run_alone(spec["tests"]), "tests": spec["tests"]}
    if op != "tests":
        raise ValueError(f"unknown desk op {op!r}")
    lg = h.ST / "last-gate.txt"
    fails = h.run_tests(spec["tests"], solo=spec["solo"])
    stems = {Path(t.split("::")[0]).stem for t in spec["tests"]}
    return dict(fails=fails, tests=spec["tests"], target=h.TRAIN_ENV.get("CARGO_TARGET_DIR", ""), tree=str(h.TRAIN),
                log=lg.read_text(encoding="utf-8", errors="replace")[-20000:] if fails and lg.exists() else "",
                times={s: v for s, v in h.load(h.ACCEPT_TIMES, {}).items() if s in stems},
                alone={t: v for t, v in h.load(h.ALONE_TIMES, {}).items() if t in set(spec["solo"]) | set(fails)})


def accept(h, rid: str) -> dict:
    """Desk side: run runs/<rid>.json at its sha, write its result.

    tags: accept, desk side, run spec, checkout, sha, worktree, result json, events, perf debt, tests, remote, atomic write, verdict
    """
    os.environ["HARNESS_DESK"] = "0"  # never offload from here
    runs = h.HOME / "runs"
    spec = json.loads((runs / f"{rid}.json").read_text(encoding="utf-8"))

    def lines(f):
        return (h.ST / f).read_text(encoding="utf-8").splitlines() if (h.ST / f).exists() else []
    ev0, pd0, t0, res = h.tracelog.end(h.ST / "events.jsonl"), len(lines("perf-debt.jsonl")), time.time(), {"rid": rid}
    try:
        if not (h.TRAIN / ".git").exists():
            h.git("worktree", "add", "-f", "--detach", str(h.TRAIN), spec["sha"])
        h.git("checkout", "-q", "--detach", "-f", spec["sha"], cwd=h.TRAIN)
        h.git("clean", "-qfd", cwd=h.TRAIN, check=False)
        (h.ST / "last-gate.txt").unlink(missing_ok=True)
        res.update(run_op(h, spec))
    except Exception as e:  # noqa: BLE001
        res["error"] = str(e)[-2000:]
    res["head"] = h.git("rev-parse", "HEAD", cwd=h.TRAIN, check=False).stdout.strip()
    res["secs"] = round(time.time() - t0)
    res["events"] = [json.dumps(e.record()) for e in h.tracelog.read(h.ST / "events.jsonl", cursor=ev0, archived=True).events]
    res["perf_debt"] = lines("perf-debt.jsonl")[pd0:]
    tmp = runs / f"{rid}.result.tmp"
    tmp.write_text(json.dumps(res), encoding="utf-8")
    os.replace(tmp, runs / f"{rid}.result.json")
    return res


def balance(groups: dict, cost: dict, n: int) -> list:
    """Longest-first greedy split of {key: [tests]} into at most n bins: [(cost, sorted tests)]. Deterministic.

    tags: balance, split, partition, greedy, bins, longest first, cost, groups, tests, load balancing, deterministic, scheduling
    """
    bins = [[0.0, []] for _ in range(max(1, min(n, len(groups))))]
    for g in sorted(groups, key=lambda g: (-cost[g], g)):
        b = min(bins, key=lambda b: b[0])
        b[0] += cost[g]
        b[1] += groups[g]
    return [(c, sorted(ts)) for c, ts in bins if ts]


def units(tests, solo: set, times: dict, alone: dict, n: int) -> list:
    """[{"cost", "tests", "solo"}], each test in one: the parallel unit, then up to n - 1 solo units, longest first.

    tags: units, split, parallel, solo, tests, cost, partition, acceptance, work units, schedule, balance, group
    """
    par = sorted(t for t in set(tests) if t not in solo)
    sol = {t: [t] for t in sorted(set(tests) & set(solo))}
    out = [{"cost": par_cost(par, times), "tests": par, "solo": []}] if par else []
    if not sol:
        return out
    sc = {t: float(alone.get(t, SOLO_SECS)) for t in sol}
    return out + sorted(({"cost": c, "tests": ts, "solo": ts} for c, ts in balance(sol, sc, max(1, n - 1))),
                        key=lambda u: (-u["cost"], u["tests"]))


def cpu_load(secs: float = LOAD_SECS):
    """CPU busy % over `secs`, None if unreadable (the idle split). Never raises.

    tags: cpu, load, busy percent, measure, windows, GetSystemTimes, loadavg, sample, utilization, idle, monitor, system
    """
    try:
        if os.name != "nt":
            return 100.0 * os.getloadavg()[0] / (os.cpu_count() or 1)
        import ctypes
        from ctypes import wintypes

        def snap():
            ft = [wintypes.FILETIME() for _ in range(3)]  # idle, kernel + idle, user
            if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(f) for f in ft)):
                raise OSError("GetSystemTimes failed")
            return [(f.dwHighDateTime << 32) | f.dwLowDateTime for f in ft]
        a = snap()
        time.sleep(secs)
        idle, kern, user = (y - x for x, y in zip(a, snap()))
        return 100.0 * (kern + user - idle) / (kern + user) if kern + user > 0 else None
    except Exception:  # noqa: BLE001
        return None


def local_ok(load) -> bool:
    """Units may run here: load unknown or at most BUSY_LOAD.

    tags: local, load, threshold, busy, predicate, run here, cpu, idle, decide, cold start, machine, check
    """
    return load is None or load <= BUSY_LOAD


def par_cost(tests, times: dict) -> float:
    """A parallel unit's cost: its binaries' recorded seconds (unknown 5.0) plus LINK_SECS each, over POOL.

    tags: cost, estimate, parallel, binaries, link time, seconds, pool, test time, unit cost, compute, schedule, cargo
    """
    return sum((times.get(s, 5.0) + LINK_SECS) / POOL for s in {Path(t.split("::")[0]).stem for t in tests})


def halve(u: dict, times: dict, alone: dict) -> list:
    """A timed-out unit as two parts of about equal cost (by binary, or by test if solo); [] if smallest.

    tags: halve, split, timeout, retry, two parts, equal cost, binary, solo, unit, bisect, balance, divide
    """
    if u["solo"]:
        groups, cost = {t: [t] for t in u["tests"]}, {t: float(alone.get(t, SOLO_SECS)) for t in u["tests"]}
    else:
        groups = {}
        for t in u["tests"]:
            groups.setdefault(Path(t.split("::")[0]).stem, []).append(t)
        cost = {g: times.get(g, 5.0) + LINK_SECS for g in groups}
    halves = balance(groups, cost, 2)
    if len(halves) < 2:
        return []
    return [{"cost": c if u["solo"] else par_cost(ts, times), "tests": ts, "solo": ts if u["solo"] else [], "part": True}
            for c, ts in halves]


def kind(u: dict) -> str:
    """tags: kind, unit, solo, parallel, classify, label, type, test unit, par, category, tag, key"""
    return "solo" if u["solo"] else "par"


def learn(hist: dict, work: dict, ts: float) -> dict:
    """hist plus a gate's work {machine: {kind: [wall secs, cost]}}.

    tags: learn, throughput, history, samples, rate, wall time, cost, keep recent, update, machine, seconds per cost, record
    """
    out = {m: {k: list(v) for k, v in ks.items()} for m, ks in hist.items()}
    for m, ks in work.items():
        for k, (secs, cost) in ks.items():
            if cost > 0:
                out.setdefault(m, {}).setdefault(k, []).append([round(ts), round(secs / cost, 4)])
                out[m][k] = out[m][k][-RATE_KEEP:]
    return out


def rates(hist: dict, here: bool, now: float) -> dict:
    """{(machine, kind): wall secs per cost-second}: median of fresh samples (here: else its other kind's); cold: desk
    1.0, here the desk's when idle, else never.

    tags: rates, throughput, median, fresh samples, ttl, machine, here, desk, cold start, estimate, speed, fallback
    """
    def med(m, k):
        xs = [r for ts, r in hist.get(m, {}).get(k, []) if now - ts <= RATE_TTL.get(m, float("inf"))]
        return statistics.median(xs) if xs else None
    out = {}
    for m in ("desk", "here"):
        for k, o in zip(KINDS, reversed(KINDS)):
            r = med(m, k)
            r = med(m, o) if r is None and m == "here" else r
            out[m, k] = r if r is not None else 1.0 if m == "desk" else out["desk", k] if here else float("inf")
    return out


@dataclass(frozen=True)
class Plan:
    """tags: plan, placement, units, here, desk, steal, expect, dataclass, schedule, split, assignment, frozen"""
    here: frozenset  # units here; the desk runs the rest
    steal: frozenset  # desk units here may take when idle
    back: frozenset  # units here the idle desk may take
    expect: tuple  # planned wall secs (here, desk)


def place(us: list, rate: dict) -> Plan:
    """Of every split (<= MAX_UNITS units), the one with the earliest later finish; ties: less here.

    tags: place, schedule, assign, units, machines, earliest finish, makespan, brute force, subsets, rates, plan, optimize
    """
    inf = float("inf")
    t = [{m: u["cost"] * rate[m, kind(u)] if rate[m, kind(u)] != inf else inf for m in MACHINES} for u in us]

    def cost(s):
        here = sum(t[k]["here"] for k in s)
        return max(here, sum(x["desk"] for k, x in enumerate(t) if k not in s)), here, sorted(s)
    best = min((frozenset(k for k in range(len(us)) if b >> k & 1) for b in range(1 << len(us))), key=cost)
    _, here, _ = cost(best)
    rest = frozenset(range(len(us))) - best
    return Plan(best, frozenset(k for k in rest if t[k]["here"] <= t[k]["desk"]),
                frozenset(k for k in best if t[k]["desk"] <= t[k]["here"]),
                (round(here), round(sum(t[k]["desk"] for k in rest))))


def pick(us: list, todo: list, machine: str, desk_up: bool = True, here: bool = True, plan: Plan = None) -> list:
    """Unit indices `machine` ("here" | "desk") runs next in one call; todo: unstarted indices; plan default: cold
    start. Own units first, then steal. Desk out: here takes every whole unit in one call, then parts one by one; the
    desk takes parts first.

    tags: pick, next units, scheduler, steal, machine, todo, plan, work stealing, desk, here, parts, choose
    """
    plan = plan or place(us, rates({}, here, 0.0))
    if machine == "here":
        if not desk_up:
            return [k for k in sorted(todo) if not us[k].get("part")] or sorted(todo)[:1]
        return ([k for k in sorted(todo) if k in plan.here] or [k for k in sorted(todo) if k in plan.steal])[:1]
    own = sorted((k for k in todo if k not in plan.here), key=lambda k: (not us[k].get("part"), k))  # parts first
    return (own or [k for k in sorted(todo) if k in plan.back][-1:])[:1]


def remote(h, rid: str, sha: str, spec: dict, limit: float, alive=lambda: True, poll_secs: float = POLL_SECS) -> dict:
    """`spec` at `sha` on the desk, its result absorbed; Unavailable when late or not alive().

    tags: remote, run, desk, spec, sha, send, poll, timeout, preempt, result, absorb, lease, unavailable, wait
    """
    t0 = time.time()
    if ssh(h, "echo ok", timeout=60).stdout.strip() != "ok":
        raise Unavailable(f"{HOST} unreachable")
    why = lease_refusal(h)
    if why:
        raise Unavailable(why)
    why = send(h, sha) or kit(h)
    why = why or (start(h, rid, {**spec, "rid": rid, "sha": sha}) if alive() else "preempted")
    if why:
        raise Unavailable(f"desk run did not start: {why[-200:]}")
    sent = time.time()
    while (res := poll(h, rid)) is None:
        if not alive() or time.time() - sent > limit:
            ssh(h, f"{KIT}\\stop.cmd {rid}", timeout=120)
            raise Unavailable(f"desk run {rid} preempted or late")
        time.sleep(poll_secs)
    why = absorb(h, res, sha)
    if why:
        raise Unavailable(why)
    return {**res, "send_secs": round(sent - t0)}


HELD = "desk-held.json"  # the train's desk job


def held(h) -> bool:
    """tags: held, desk job, pid, live, state file, drivelock, check, claim, process alive, predicate, running, owner"""
    cur = h.load(HELD, None)
    import drivelock  # noqa: PLC0415  overhaul-build's, on the path harness set
    return bool(cur) and drivelock.live(int(cur["pid"]), "")


def job(h, op: str, limit: float, **spec) -> dict:
    """One train test run on the desk at TRAIN's HEAD: op tests, alone or cmd.

    tags: job, desk, train, test run, remote, claim, event, record, rid, sha, held marker, op, execute, timing
    """
    sha = h.git("rev-parse", "HEAD", cwd=h.TRAIN).stdout.strip()
    rid = f"{op}-{sha[:12]}-{int(time.time()) % 1000000}"
    h.save(HELD, {"pid": os.getpid(), "rid": rid})
    h.event("desk_claim", kind="claim", sha=sha, run=rid, host=HOST or "desk", step=op)
    try:
        res = remote(h, rid, sha, {"op": op, **spec}, limit + LATE[1])
    except Unavailable as e:
        h.event("desk_error", op=op, rid=rid, reason=str(e)[-300:])
        raise
    finally:
        (h.ST / HELD).unlink(missing_ok=True)
    fill_times(h, res.get("times", {}), res.get("alone", {}))
    h.event("desk_job", op=op, rid=rid, secs=res.get("secs"), send_secs=res["send_secs"],
            fails=len(res.get("fails") or res.get("red") or []))
    return res


def fill_times(h, times: dict, alone: dict) -> None:
    """Desk seconds fill only gaps here.

    tags: times, merge, timings, fill gaps, desk, record, acceptance times, save, seconds, history, cache, solo times
    """
    h.save(h.ACCEPT_TIMES, {**times, **h.load(h.ACCEPT_TIMES, {})})
    h.save(h.ALONE_TIMES, {**alone, **h.load(h.ALONE_TIMES, {})})


class Desk:
    """The desk for one gate, one unit at a time. why != "": not usable.

    tags: desk, gate, unit runner, remote, poll, start, late, stop, session, one at a time, class, acceptance, state
    """

    def __init__(self, h, gid: str, sha: str):
        self.h, self.gid, self.sha, self.k, self.t0, self.env = h, gid, sha, None, 0.0, set()
        self.why = self.setup()

    def setup(self) -> str:
        """tags: setup, check, ssh, reachable, lease refusal, send, kit, why, ready, desk, prepare, init"""
        if ssh(self.h, "echo ok", timeout=60).stdout.strip() != "ok":
            return f"{HOST} unreachable"
        return lease_refusal(self.h) or send(self.h, self.sha) or kit(self.h)

    def rid(self, k: int) -> str:
        """tags: run id, unit, name, gate id, env retry, suffix, identifier, format, rid, key, desk, label"""
        return f"{self.gid}-{k}" + ("-env" if k in self.env else "")

    def start(self, k: int, unit: dict) -> bool:
        """tags: start, unit, launch, desk, tests, solo, spec, rid, timer, failure reason, run, begin"""
        why = start(self.h, self.rid(k), {"rid": self.rid(k), "sha": self.sha, "tests": unit["tests"],
                                          "solo": unit["solo"]})
        self.why = f"unit {k} did not start: {why}" if why else ""
        if not why:
            self.k, self.t0 = k, time.time()
        return not why

    def poll(self, unit: dict):
        """None while the unit runs, else (k, result); result None = no verdict (self.why says why).

        tags: poll, unit, result, late, timeout, stop, env retry, absorb, verify tests, desk, status, verdict
        """
        k, res = self.k, poll(self.h, self.rid(self.k))
        if res is None:
            if time.time() - self.t0 < LATE[0] * unit["cost"] + LATE[1]:
                return None
            ssh(self.h, f"{KIT}\\stop.cmd {self.rid(k)}", timeout=120)
            self.why = f"unit {k} late ({round(time.time() - self.t0)}s)"
        else:
            why = absorb(self.h, res, self.sha)
            if why.startswith(ENV_UNIT) and k not in self.env:
                self.env.add(k)
                if self.start(k, unit):
                    return None
                why = self.why
            if not why and sorted(res.get("tests") or []) != unit["tests"]:
                why = "desk ran other tests than its unit"
            self.why = f"unit {k}: {why[-300:]}" if why else ""
        self.k = None
        return k, (None if self.why else res)


def run(h, tests, timeout=1800):
    """Same contract as h.run_tests(tests).

    tags: run, tests, desk, split, acceptance, cargo, minimum tests, dispatch, contract, local fallback, entry, execute
    """
    if h.P["accept"] != "cargo" or len(set(tests)) < MIN_TESTS:
        return h.run_tests(tests, timeout=timeout)
    return run_desk(h, tests, timeout)


def run_desk(h, tests, timeout=1800, desk_cls=Desk):
    """tags: acceptance, split, desk, parallel, scheduler, timeout, halve, steal, units, throughput, rates, events, cargo, run tests, fails, merge"""
    t0 = time.time()
    load = cpu_load()
    here = local_ok(load)
    times, alone = h.load(h.ACCEPT_TIMES, {}), h.load(h.ALONE_TIMES, {})
    us = units(tests, h.solo_tests(tests), times, alone, UNITS)
    hist = h.load(RATES, {})
    rate = rates(hist, here, t0)
    plan = place(us, rate)
    sha = h.git("rev-parse", "HEAD", cwd=h.TRAIN).stdout.strip()
    gid = f"{sha[:12]}-{int(t0) % 1000000}"
    fails, logs, where, todo = {}, {}, {}, list(range(len(us)))
    busy, dtimes, dalone = {"here": 0.0, "desk": 0.0}, {}, {}
    work = {m: {} for m in MACHINES}  # {machine: {kind: [wall secs, cost]}}
    lg = h.ST / "last-gate.txt"
    desk, skipped, opened = None, "every unit here", False

    def local(ks):  # (ks, fails or None on timeout, log, wall secs)
        s0 = time.time()
        lg.unlink(missing_ok=True)
        try:
            f = h.run_tests(sorted(t for k in ks for t in us[k]["tests"]), timeout=timeout,
                            solo=sorted(t for k in ks for t in us[k]["solo"]))
        except subprocess.TimeoutExpired:
            return ks, None, "", time.time() - s0
        return ks, f, (lg.read_text(encoding="utf-8", errors="replace") if f and lg.exists() else ""), time.time() - s0

    def open_desk():
        nonlocal desk, skipped, opened
        desk, opened = desk_cls(h, gid, sha), True
        skipped = desk.why
        if skipped:
            h.event("desk_skip", kind="defer", rule="desk.Desk.why", inputs=[f"desk {HOST}"], sha=sha, run=gid,
                    reason=skipped[-300:])
            desk = None

    def take(k, f, log, machine, secs):  # first verdict of a unit wins
        if k not in fails:
            h.event("gate_unit", started=time.time() - secs, kind="check", step="gate_unit", sha=sha, run=gid,
                    host=machine, end=time.time(), outcome="red" if f else "pass", unit=k, n=len(us[k]["tests"]))
            fails[k], where[k] = f, machine
            busy[machine] += secs
            if log:
                logs[k] = log

    def did(machine, ks, wall):  # a one-kind run is a throughput sample (timed out: a lower bound)
        if len({kind(us[k]) for k in ks}) == 1:
            w = work[machine].setdefault(kind(us[ks[0]]), [0.0, 0.0])
            w[0], w[1] = w[0] + wall, w[1] + sum(us[k]["cost"] for k in ks)

    def give(machine, desk_up):  # pick()'s next units, taken off todo
        ks = pick(us, todo, machine, desk_up, plan=plan)
        todo[:] = [k for k in todo if k not in ks]
        return ks

    def timed_out(ks, secs):  # no verdict: units retired for parts
        nonlocal plan
        if not opened:
            open_desk()
        did("here", ks, secs)
        busy["here"] += secs
        for k in ks:
            u = us[k]
            parts = halve(u, times, alone) if len(ks) == 1 else [dict(u, part=True)]
            h.event("unit_timeout", gate=gid, unit=k, machine="here", secs=round(secs), n=len(u["tests"]),
                    binaries=len({Path(t.split("::")[0]).stem for t in u["tests"]}), tests=u["tests"][:20],
                    parts=len(parts), desk=desk is not None)
            shared = bool(parts)  # halves: here may take them while the desk is busy
            if not parts and desk is not None:  # the smallest unit: once more, on the desk only
                parts = [dict(u, part=True)]
            if not parts:
                raise TimeoutError(f"acceptance unit {k} ({len(u['tests'])} tests, {u['tests'][0]}) timed out here "
                                   f"after {round(secs)} s and is the smallest unit; no desk: no verdict")
            fails[k], where[k] = [], "split"
            us.extend(parts)
            new = frozenset(range(len(us) - len(parts), len(us)))
            todo.extend(sorted(new))
            plan = replace(plan, steal=plan.steal | new) if shared else plan

    with ThreadPoolExecutor(1) as pool:
        ks = give("here", True)
        fut = pool.submit(local, ks) if ks else None
        if len(plan.here) < len(us):
            open_desk()
        else:
            h.event("desk_skip", gate=gid, reason=skipped)
        while len(fails) < len(us):
            desk_first = False
            if fut is not None and fut.done():
                ks, f, log, secs = fut.result()
                fut = None
                if f is None:
                    timed_out(ks, secs)
                    desk_first = True
                else:
                    mine = [{t for t in f if t in set(us[k]["tests"])} for k in ks]
                    mine[0] |= set(f) - set().union(*mine)  # a name of no unit ("build") counts too
                    for i, k in enumerate(ks):
                        take(k, sorted(mine[i]), log if i == 0 else "", "here", secs if i == 0 else 0.0)
                    did("here", ks, secs)
            if desk is not None and desk.k is not None:
                got = desk.poll(us[desk.k])
                if got is not None and got[1] is None:
                    h.event("desk_error", gate=gid, reason=desk.why)
                    desk = None
                    todo.append(got[0])
                elif got is not None:
                    res = got[1]
                    if got[0] not in fails:
                        did("desk", [got[0]], time.time() - dt0)
                    take(got[0], res["fails"], res.get("log", ""), "desk", res.get("secs", 0))
                    dtimes.update(res.get("times", {}))
                    dalone.update(res.get("alone", {}))
            todo[:] = [k for k in todo if k not in fails]
            for m in ("desk", "here") if desk_first else ("here", "desk"):  # a timeout's parts: the desk first
                if m == "here" and fut is None:
                    ks = give("here", desk is not None)
                    fut = pool.submit(local, ks) if ks else None
                if m == "desk" and desk is not None and desk.k is None:
                    ks = give("desk", True)
                    k, dt0 = (ks[0] if ks else None), time.time()
                    if k is not None and not desk.start(k, us[k]):
                        h.event("desk_error", gate=gid, reason=desk.why)
                        desk = None
                        todo.append(k)
            if len(fails) < len(us) and (fut is None or not fut.done()):
                time.sleep(POLL_SECS)
    fill_times(h, dtimes, dalone)
    h.save(RATES, learn(hist, work, time.time()))
    work = {m: {k: [round(s), round(c)] for k, (s, c) in ks.items()} for m, ks in work.items() if ks}
    out = sorted({t for f in fails.values() for t in f})
    if out:
        lg.write_text("\n".join(logs[k] for k in sorted(logs))[-20000:], encoding="utf-8")
    h.event("gate_stage", stage="acceptance-desk", gate=gid, units=len(us),
            desk=sum(1 for v in where.values() if v == "desk"), desk_skip=skipped[-200:],
            solo_units=sum(1 for u in us if u["solo"]),
            solo_here=sum(1 for k, v in where.items() if v == "here" and us[k]["solo"]),
            timeouts=sum(1 for v in where.values() if v == "split"),
            here_secs=round(busy["here"]), desk_secs=round(busy["desk"]), secs=round(time.time() - t0),
            cpu_load=None if load is None else round(load), local_ok=here, n=len(set(tests)), fails=len(out),
            rates={f"{m}/{k}": round(r, 3) for (m, k), r in rate.items() if r != float("inf")},
            plan_here=sorted(plan.here), expect=list(plan.expect), work=work)
    want = set(tests)
    return [f for f in out if f in want] or out


def main():
    """tags: cli, main, entry, argparse, accept, rid, desk side, subcommand, print json, harness, run, command line"""
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("accept").add_argument("--rid", required=True)
    a = ap.parse_args()
    import harness
    res = accept(harness, a.rid)
    print(json.dumps({k: res.get(k) for k in ("fails", "error", "secs")})[:2000], flush=True)


if __name__ == "__main__":
    sys.exit(main())
