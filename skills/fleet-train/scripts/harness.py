"""fleet-train harness v2: claim / release for builder agents, the writers' checks and the verifier's gate (gate_sha.py
calls `gate`); landing is CYCLE.md's cycle (push.sh, trunk.py). No LLM in here.

  py -3 harness.py frontier            # JSON summary of buildable rows
  py -3 harness.py claim --slot N [--wait S]
  py -3 harness.py release --slot N --row R --reason "..."
  py -3 harness.py status              # one-line rate
  py -3 harness.py note "<text>"       # append a line to <HARNESS_HOME>/notes/log/YYYY-MM.md
"""
from __future__ import annotations

import argparse, json, os, re, shutil, subprocess, sys, threading, time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

QS = Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"
sys.path.append(str(QS))
SKILLS = QS.parents[1]

import batch, cargo_failures as cf, desk, quarantine, rules_gate
import fntable

REPO = Path(os.environ.get("HARNESS_REPO", "."))
HOME = Path(os.environ.get("HARNESS_HOME", str(Path(__file__).parent)))
ST = HOME / "state"
BASE_REF = os.environ.get("HARNESS_BASE_REF", "main")  # the proven tree baselines compare with (merge first: verified)
WT = Path(os.environ.get("HARNESS_WT", str(REPO.parent / "vh")))  # per-slot worktrees, fixed paths -> warm incremental builds
TARGETS = REPO / ".overhaul" / "target"
SPEC = "spec/FUNCTIONS.md"
SPEC_REF = os.environ.get("HARNESS_SPEC_REF", "main")  # spec ref (check a branch before it lands)
CLAIM_TTL = 100 * 60
ST.mkdir(parents=True, exist_ok=True)
WT.mkdir(parents=True, exist_ok=True)


def now() -> float:
    return time.time()


def iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console windows for children


def kill_tree(pid: int, sig: int = 9) -> None:
    """Kill pid and its tree: taskkill /T on Windows, else its process group (sh() children lead one) or pid."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, creationflags=NO_WINDOW)
        return
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):  # default: already gone
        pass


def sh(cmd, cwd=REPO, check=True, env=None, timeout=None, stdin=None, low=False, on_start=None) -> subprocess.CompletedProcess:
    """Run cmd; a timeout kills its tree. low: below-normal priority; on_start(pid) once it runs."""
    flags = NO_WINDOW | (getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) if low else 0)
    p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", env=env, shell=isinstance(cmd, str),
                         stdin=subprocess.PIPE if stdin is not None else None, creationflags=flags,
                         start_new_session=os.name != "nt")
    if low and os.name != "nt":
        try:
            os.setpriority(os.PRIO_PGRP, p.pid, 10)
        except OSError:
            pass
    if on_start:
        on_start(p.pid)
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        # kill the tree: a grandchild (app.exe under a test) holds the pipes open
        kill_tree(p.pid)
        try:
            out, err = p.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
    r = subprocess.CompletedProcess(cmd, p.returncode, out, err)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd} -> {r.returncode}\n{(r.stdout + r.stderr)[-3000:]}")
    return r


def git(*a, cwd=REPO, check=True):
    return sh(["git", *a], cwd=cwd, check=check)


def lock_holder(name: str) -> str:
    try:
        return (ST / f"{name}.lock").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def release_lock(name: str) -> None:
    """Drop name's lock only if this process holds it; retry WinError 5, then leave it to lock()'s stale rule."""
    p = ST / f"{name}.lock"
    for _ in range(40):
        try:
            if lock_holder(name) == str(os.getpid()):
                p.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.25)
    event("lock_release_failed", lock=name)


LOCK_PROBE_SECS = 5.0  # a waiter asks whether the holder still runs at most this often


def pid_state(pid: int) -> bool | None:
    """The one process probe: True runs, False gone (positive evidence only), None unknown."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return None
        return True
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True,
                           timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode or not r.stdout.strip():
        return None
    return f'"{pid}"' in r.stdout


def pid_alive(pid: int) -> bool:
    return pid_state(pid) is True


def _break_dead(p: Path, stale: float, probe: bool = True) -> bool:
    """Move a dead lock aside: its holder pid is gone, or it is older than `stale` (hung). It goes back if it changed
    since read, so two waiters never both break it. True when p is gone."""
    try:
        seen, age = p.read_text(encoding="utf-8").strip(), now() - p.stat().st_mtime
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if age <= stale and not (probe and seen.isdigit() and pid_state(int(seen)) is False):
        return False
    aside = p.with_name(f"{p.name}.dead-{os.getpid()}-{threading.get_ident()}")
    try:
        os.replace(p, aside)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if aside.read_text(encoding="utf-8").strip() != seen:  # replaced since read: a live holder's lock
            os.rename(aside, p)
            return False
    except OSError:
        pass
    aside.unlink(missing_ok=True)
    return True


@contextmanager
def lock(name: str, wait: float = 600):
    """A taker whose write of its pid fails removes the file: an empty lock reads as a young holder."""
    p = ST / f"{name}.lock"
    t0, probed = now(), None
    while True:
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError):  # Windows: the holder's unlink is pending
            probe = probed is None or now() - probed >= LOCK_PROBE_SECS
            probed = now() if probe else probed
            if _break_dead(p, 120 if name == "state" else 3600, probe):  # stale (state sections are short)
                continue
            if now() - t0 > wait:
                raise TimeoutError(f"{name} lock held by pid {lock_holder(name) or '?'} for over {wait:.0f}s")
            time.sleep(0.5)
            continue
        try:
            try:
                os.write(fd, str(os.getpid()).encode())
            finally:
                os.close(fd)
        except BaseException:
            p.unlink(missing_ok=True)
            raise
        break
    try:
        yield
    finally:
        release_lock(name)


def beat(name: str) -> None:
    """Marks the holder of state/<name>.lock as making progress: its mtime."""
    try:
        os.utime(ST / f"{name}.lock")
    except FileNotFoundError:
        pass


def load(name, default):
    p = ST / name
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def save(name, obj):
    p = ST / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, p)


EVENT_LOCK = threading.Lock()  # pick threads log too


def event(kind, **kw):
    with EVENT_LOCK, open(ST / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": iso(), "ts": now(), "event": kind, **kw}) + "\n")


# ---------------------------------------------------------------- spec
ROW_RE = re.compile(r"^[A-Z]\d")


def parse_spec(text: str) -> dict:
    if not text.strip():
        return {}
    rows = {}
    for r in fntable.read(text).require().rows:
        if ROW_RE.match(r.id):
            rows[r.id] = {"id": r.id, "phase": r.cell("phase"), "module": r.cell("module"), "deps_raw": r.cell("deps"),
                          "entry": r.cell("entry"), "acceptance": r.cell("acceptance"), "status": r.status,
                          "files": r.cell("files")}
    for r in rows.values():
        r["deps"] = [d for d in re.findall(r"[A-Z]\d{2,4}", r["deps_raw"]) if d in rows and d != r["id"]]
        r["tests"] = [t.strip() for t in r["acceptance"].split(";") if "::" in t]
        r["file_list"] = [f.strip() for f in re.split(r"[;,]", r["files"]) if f.strip()]
    return rows


def main_spec() -> dict:
    return parse_spec(git("show", f"{SPEC_REF}:{SPEC}").stdout)


def old_state() -> dict:
    p = REPO / ".overhaul" / "state.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("functions", {})
    except Exception:
        return {}


def blockers(rows) -> dict:
    """How many open rows each open row (transitively) unblocks."""
    rev = {i: [] for i in rows}
    for r in rows.values():
        for d in r["deps"]:
            rev[d].append(r["id"])
    out = {}
    for i in rows:
        seen, stack = set(), [i]
        while stack:
            for n in rev[stack.pop()]:
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        out[i] = len(seen)
    return out


MODULE_CAP = {"kernel": 3}
DEFAULT_CAP = 6


def settled(rows) -> set:
    return {r for r, v in rows.items() if v["status"] in SETTLED}


def held_rows() -> set:
    """Rows a ruling holds back from builders (state/held-rows.txt)."""
    p = ST / "held-rows.txt"
    return set(p.read_text(encoding="utf-8").split()) if p.exists() else set()


SETTLED = ("proven", "deferred")  # statuses a row never leaves: nothing left to build


def startable(row, source, queued) -> bool:
    import stack
    deps = stack.states(row["deps"], lambda d: stack.dep_state(source.get(d, {}).get("status"), d in queued))
    return stack.buildable(deps, stack.StackMode.REVIEWED)


def ready_rows(rows, claims, queue, attempts, pri, held) -> list:
    """Rows startable by dependencies (open, not held or in flight), best first."""
    import stack
    busy = {c["row"] for c in claims.values()} | landing_ids(queue) | held
    queued = {q["row"] for q in queue}
    b = blockers(rows)
    out = [r["id"] for r in rows.values() if stack.open_row(r["status"]) and r["id"] not in busy
           and startable(r, rows, queued)]
    stacked = lambda i: sum(1 for d in rows[i]["deps"] if d in queued)
    out.sort(key=lambda i: (i not in pri, attempts.get(i, 0) >= 3, stacked(i) > 0, -b[i], attempts.get(i, 0), i))
    return out


def batch_cut(rows, ready, claims, queue, held, teams, claimable=None, admit=True) -> list:
    """`ready` cut to the open hourly batches' rows (all when off). Rolling out sees every ready row, so a row the
    footprint check or `claimable` delays keeps its batch place; only claimable rows join or are listed. `admit`
    False only reads the batches. `teams` is the batch record, updated in place."""
    switch = batch.parse_switch((ST / batch.FLAG).read_text(encoding="utf-8") if (ST / batch.FLAG).exists() else None)
    if switch is None:
        return ready
    cfg = batch.Config.read(harness_toml().get("batch", {}))
    ranked = [r for r in ready if claimable is None or claimable(r)]
    pool = batch.Pool(cfg.names(switch), lambda r: cfg.team_of(rows[r]["module"]), tuple(ready),
                      frozenset({c["row"] for c in claims.values()} | landing_ids(queue)),
                      frozenset(settled(rows)), frozenset(held))
    if admit and (events := batch.admit(teams, pool, ranked, cfg, cfg.limit(len(rows)), now())):
        save(batch.FILE, {"teams": teams})
        for kind, fields in events:
            event(kind, **fields)
    allowed = batch.listed(teams, pool.names)
    return [r for r in ranked if r in allowed]


def frontier(rows, claims, queue, attempts, claimable=None, admit=True, teams=None):
    """Claimable ready rows in the open batches, within the module cap and clear of files in flight."""
    inflight, busy_files = {}, set()
    for i in {c["row"] for c in claims.values()} & rows.keys():  # only claims count against the cap and overlap
        inflight[rows[i]["module"]] = inflight.get(rows[i]["module"], 0) + 1
        busy_files |= set(rows[i]["file_list"])
    b, pri, held = blockers(rows), load("priority.json", []), held_rows()
    teams = load(batch.FILE, {}).get("teams", {}) if teams is None else teams
    out = []
    for i in batch_cut(rows, ready_rows(rows, claims, queue, attempts, pri, held), claims, queue, held, teams,
                       claimable, admit):
        if i in pri:
            out.append(i)
        elif not (b[i] < 8 and inflight.get(rows[i]["module"], 0) >= MODULE_CAP.get(rows[i]["module"], DEFAULT_CAP)
                  or set(rows[i]["file_list"]) & busy_files):
            out.append(i)
    return out


# ---------------------------------------------------------------- worktrees
def slot_wt(slot: int) -> Path:
    return WT / f"s{slot}"


def copy_assets(dst: Path, src: Path = None, globs=None) -> int:
    """Copy the profile's `copy_ignored` globs from the main checkout into a worktree; the count."""
    src = Path(src or REPO).resolve()
    n = 0
    for g in (P["copy_ignored"] if globs is None else globs):
        for f in src.glob(g):
            rel = f.relative_to(src)
            if not f.is_file() or ".git" in rel.parts or "node_modules" in rel.parts:
                continue
            t = Path(dst) / rel
            if t.exists() and t.stat().st_size == f.stat().st_size and t.stat().st_mtime >= f.stat().st_mtime:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)
            n += 1
    return n


def ensure_wt(slot: int, branch: str, base: str):
    """The writer's worktree for slot; its push.sh rebase needs the merge drivers."""
    ensure_merge_drivers()
    p = slot_wt(slot)
    if not (p / ".git").exists():
        git("worktree", "add", "-f", "--detach", str(p), "main")
    git("reset", "-q", "--hard", cwd=p, check=False)
    git("clean", "-qfd", "-e", "target", cwd=p, check=False)
    git("checkout", "-q", "-B", branch, base, cwd=p)
    copy_assets(p)
    return p


def stack_env(tmpl: dict, **kw) -> dict:
    """Resolve a profile env dict: "{targets}/x" -> TARGETS / x, "{repo}/x" -> REPO / x ({slot} etc. filled in)."""
    out = {}
    for k, v in tmpl.items():
        for tok, root in (("{targets}/", TARGETS), ("{repo}/", REPO.resolve())):
            if v.startswith(tok):
                v = str(root / v[len(tok):].format(**kw))
        out[k] = v
    return out


def env_for(slot) -> dict:
    return stack_env(P["slot_env"], slot=slot)


def cmd_frontier(a):
    rows = main_spec()
    claims, queue, attempts = load("claims.json", {}), load("queue.json", []), load("attempts.json", {})
    teams = load(batch.FILE, {}).get("teams", {})
    f = frontier(rows, claims, queue, attempts, admit=False, teams=teams)
    batches = batch.progress(teams, settled(rows), now())
    c = {}
    for r in rows.values():
        c[r["status"]] = c.get(r["status"], 0) + 1
    print(json.dumps({"frontier": len(f), "top": f[:20], "claimed": len(claims), "queued": len(queue), "status": c,
                      "batches": [p._asdict() for p in batches]}))


CLOUD_SLOT0 = int(os.environ.get("HARNESS_CLOUD_SLOT0", "1000"))  # cloud.py slots: expired by `cloud.py collect`, never by CLAIM_TTL


def is_cloud(slot) -> bool:
    return str(slot).isdigit() and int(slot) >= CLOUD_SLOT0


def previous_branch(rid):
    """An earlier attempt's branch still ahead of main (h/<row> or fn/<row>), or None."""
    for cand in (f"h/{rid}", f"fn/{rid}"):
        if git("rev-parse", "-q", "--verify", cand, check=False).returncode == 0:
            ahead = git("rev-list", "--count", f"main..{cand}", check=False).stdout.strip()
            if ahead and ahead != "0":
                return {"branch": cand, "commits_ahead_of_main": int(ahead)}
    return None


def take_row(slot, rid, rows, claims, attempts) -> dict:
    """Record slot's claim of rid (caller holds the state lock); return the claim fields every builder gets."""
    r = rows[rid]
    branch = f"h/{rid}-s{slot}"
    claims[str(slot)] = {"row": rid, "ts": now(), "branch": branch}
    save("claims.json", claims)
    attempts[rid] = attempts.get(rid, 0) + 1
    save("attempts.json", attempts)
    event("claim", slot=slot, row=rid, attempt=attempts[rid])
    return {"row": rid, "branch": branch, "module": r["module"], "entry": r["entry"], "deps": r["deps"],
            "tests": r["tests"], "files": r["file_list"], "attempt": attempts[rid],
            "previous_branch": previous_branch(rid),
            "old_harness_reason": old_state().get(rid, {}).get("last_reason", "")[:600],
            "recent_rejects": load("rejects.json", {}).get(rid, [])[-3:],
            "must_also_before_commit": QUALITY_BRIEF,
            "stack": {"label": P["stack_label"], "env_use": P["env_use"], "done": P["done_brief"], "tail": P["tail_brief"]}}


def cmd_claim(a):
    t0 = now()
    while True:
        with lock("state"):
            rows = main_spec()
            claims, queue, attempts = load("claims.json", {}), load("queue.json", []), load("attempts.json", {})
            for k in [k for k, c in claims.items() if not is_cloud(k) and now() - c["ts"] > CLAIM_TTL]:
                event("claim_expired", **claims.pop(k))
            claims.pop(str(a.slot), None)
            f = [] if (ST / "pause").exists() else frontier(rows, claims, queue, attempts)
            if f:
                info = take_row(a.slot, f[0], rows, claims, attempts)
                break
        if now() - t0 > a.wait:
            print(json.dumps({"row": None, "reason": "frontier empty", "queued": len(load("queue.json", []))}))
            return
        time.sleep(20)
    p = ensure_wt(a.slot, info["branch"], "main")  # outside the lock: worktree checkout is slow
    for q in [q for q in queue if q["row"] in info["deps"]]:  # stacked start: deps still waiting for the train
        if git("merge", "-q", "--no-edit", "-m", f"stack: {q['row']}", q["sha"], cwd=p, check=False).returncode != 0:
            git("merge", "--abort", cwd=p, check=False)
    e = env_for(a.slot)
    print(json.dumps({**info, "worktree": str(p).replace("\\", "/"), "env": e,
                      "env_prefix": " ".join(f"{k}={v}" for k, v in e.items()).replace("\\", "/")}, indent=1))


class QueueRefused(SystemExit):
    """queue_sha / queue_clean refused a sha (replace_refusal); cloud.py catches it."""


def replace_refusal(row, sha, slot, replace=False) -> str:
    """Why `slot` may not queue `sha` over row's queued entry, else "" (caller holds the state lock). Allowed when sha
    contains the queued sha, the same slot queued it, or the lane passes --replace."""
    q = next((q for q in load("queue.json", []) if q["row"] == row), None)
    if replace or not q or q.get("slot") == slot or git("merge-base", "--is-ancestor", q["sha"], sha, check=False).returncode == 0:
        return ""
    return (f"submit: {row} is already queued at {q['sha'][:12]} by slot {q.get('slot')} and {sha[:12]} does not contain it; "
            f"merge h/{row} into your branch and submit again, or pass --replace to drop that packet on purpose")


def queue_sha(slot, row, sha, since, replace=False) -> int:
    """Queue sha as slot's submission of row and drop slot's claim (caller holds the state lock); the queue length.
    QueueRefused when another slot's packet holds the row."""
    if why := replace_refusal(row, sha, slot, replace):
        raise QueueRefused(why)
    git("branch", "-f", f"h/{row}", sha)
    queue = [q for q in load("queue.json", []) if q["row"] != row] + [{"row": row, "sha": sha, "ts": now(), "slot": slot}]
    save("queue.json", queue)
    claims = load("claims.json", {})
    claims.pop(str(slot), None)
    save("claims.json", claims)
    event("submit", slot=slot, row=row, sha=sha, secs=round(now() - since))
    return len(queue)


def cmd_release(a):
    with lock("state"):
        claims = load("claims.json", {})
        c = claims.pop(str(a.slot), None)
        save("claims.json", claims)
        rj = load("rejects.json", {})
        rj.setdefault(a.row, []).append({"t": iso(), "by": "builder", "reason": a.reason[:1500]})
        save("rejects.json", rj)
        event("release", slot=a.slot, row=a.row, reason=a.reason[:300])
        print(json.dumps({"ok": True}))


# ---------------------------------------------------------------- stack profile
# Every stack-specific command and pattern lives here; HARNESS_STACK (else harness.toml `stack`, else rust) picks the
# profile and a harness.toml [profile] table overrides any key. Placeholders: see expand(); "" turns a step off.
JS_EXTS = [".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"]
STACKS = {
    "rust": {
        "src_exts": [".rs"],
        "src_dirs": ["crates", "src"],  # product code: review diff, quality scripts, grep hint
        "size_dirs": ["crates", "src", "tests"],  # S8 size gate
        "test_file_re": r"(^|/)tests/|(^|/)tests\.rs$|_tests\.rs$",  # gets the test-file size cap
        "slot_env": {"CARGO_TARGET_DIR": "{targets}/slot-{slot}", "CARGO_INCREMENTAL": "1"},
        "train_env": {"CARGO_TARGET_DIR": "{targets}/land-0", "CARGO_PROFILE_RELEASE_INCREMENTAL": "true",
                      "PROPTEST_DISABLE_FAILURE_PERSISTENCE": "1"},
        "fmt": "rustfmt",  # batched rustfmt over every workspace target root (fmt_tree)
        "unit": "cargo test -q --workspace --lib --bins --no-fail-fast -- --test-threads=4",  # 4: one per core flakes lock-wait tests (the project, 11-26)
        "unit_one": "cargo test -q --workspace --lib --bins -- --exact {name} --test-threads=1",
        "name_escape": False,  # unit_one gets the raw test name
        "unit_parser": "cargo",  # cargo_failures.parse; a binary that crashed naming no test is kept by selector
        "unit_target": "cargo test -q {target} -- --test-threads=1",
        "lint": "cargo clippy -q --workspace --all-targets -- -D warnings",
        "lint_strict": ("cargo clippy -q --workspace --all-targets -- -D warnings -D clippy::too_many_lines "
                        "-D clippy::unwrap_used -D clippy::cognitive_complexity"),
        "lint_strict_brief": ("cargo clippy -q -p <each crate you touched> --all-targets -- -D warnings "
                              "-D clippy::too_many_lines -D clippy::unwrap_used -D clippy::cognitive_complexity"),
        "copy_ignored": [],  # gitignored globs copied into slot and train trees
        "stack_label": "Rust workspace",
        "env_use": "<env_prefix> cargo ...",
        "done_brief": ("`cargo test -q --test <stem> -- --exact <test_name>` for each test in \"tests\" (tests under "
                       "tests/acceptance/s*.rs may be slow in debug: add --release for those if a debug run takes over "
                       "3 min), then `cargo clippy -q -p <crate> --all-targets -- -D warnings` for each crate you touched"),
        "tail_brief": "pipe cargo output through tail -30 or grep error",
        "qa": ["dup_blocks.py", "dup_literals.py", "shape_check.py", "check_cycles.py"],  # in QS, run over src_dirs
        "accept": "cargo",  # build the test binaries once, run each (run_tests_cargo)
        "check": "cargo check -q --workspace --tests",
        "check_exts": [".rs"],
        "check_hint": "cargo check -q --workspace --tests 2>&1 | grep -E '^error' -A5 | head -40",
        # the pick check's compile of main + one row
        "pick_build": "cargo check -q --profile test --lib --bins --workspace",
        "pick_env": {"CARGO_TARGET_DIR": "{targets}/pick"},
        "pick_err_re": r"^error(\[E\d+\])?: (?!could not compile)",
        "fn_added_re": r"^\+\s*(pub(\([a-z]+\))?\s+)?fn\s+\w+",
        "fn_def_re": r"\bfn\s+{name}\b",
        "review_skip_re": r"/tests/",
        "path_re": r"((?:crates|src|tests)[\\/][\w\\/.-]+\.rs)",  # repo files a failure log names
        "quoted_path_re": r"[\"'`]((?:crates|src|tests)/[\w/.-]+\.rs)[\"'`]",  # repo files a test reads
        "strip_root": False,
        "assert_sides_re": r"^\s*left: (.*)\n\s*right: (.*)$",
        "shrink_cmd": "",  # e.g. "cargo test -q --workspace --lib --bins --no-fail-fast -- only_shrink --nocapture"
        "scope_flag": "--workspace",  # finish.py's crates scope swaps in -p flags
        "pin_dirs": ["tests"],
        "test_file": "cargo test -q --test {stem}",
        "include_re": r"include_(?:str|bytes)!\(\s*\"([^\"]+)\"\s*\)",
        "include_const_re": r"(?:const|static)\s+(\w+)\s*:[^=;]*=\s*include_(?:str|bytes)!\(\s*\"([^\"]+)\"\s*\)",
        # MSVC and cc builds need ProgramFiles(x86), which Git Bash drops
        "require_env": ["ProgramFiles(x86)"] if os.name == "nt" else [],
        # a gate log line meaning a wrong toolchain env, not a bad row (fleet_beat TRAIN-ENV)
        "env_fail_re": r"linker `link\.exe` not found|cannot open input file 'kernel32\.lib'",
        "crate_blame": True,  # unit failures name `-p <CRATE>-x` -> crates/x/
        "owner_fns": True,  # flag local copies of fns core owns (owner_copies)
        "lang": "Rust",
        "owners": "app_core::math, app_core::param, app_core::refusal (+ core::invalid), and the owners in",
        "owner_note": ("(core owns refusals and error builders, geom owns maths; vectors, param parsing, not_found/malformed/"
                       "invalid builders must come from their owner, never a local copy)"),
    },
    "node": {
        "src_exts": JS_EXTS,
        "src_dirs": ["."],
        "size_dirs": [],
        "test_file_re": r"(^|/)(tests?|__tests__)/|[._-](test|spec)\.[mc]?[jt]sx?$",
        "slot_env": {"NODE_PATH": "{repo}/node_modules"},  # worktrees have no node_modules (CommonJS only; ESM ignores it)
        "train_env": {"NODE_PATH": "{repo}/node_modules"},
        "fmt": "",  # prettier on changed files, when the project has it
        "unit": "node --test --test-reporter=tap",
        "unit_one": "node --test --test-reporter=tap --test-name-pattern=\"^{name}$\"",
        "name_escape": True,  # unit_one gets re.escape(name)
        "unit_parser": "regex",
        "unit_target": "",
        "unit_fail_re": [r"^\s*not ok \d+ - (.+?)(?: # .*)?$", r"^\s*[✖✕×] (.+?)(?: \([\d.]+ ?m?s\))?$"],
        "lint": "",
        "lint_strict": "",  # eslint on {files} when the project has eslint (load_profile)
        "lint_strict_brief": "",
        "copy_ignored": [],
        "stack_label": "Node project",
        "env_use": "<env_prefix> node ...",
        "done_brief": ("`node --test --test-name-pattern=\"^<test_name>$\" <test file>` for each test in \"tests\" "
                       "(`<file>::*` is the whole file), then `node --check` on each .js/.mjs file you changed"),
        "tail_brief": "pipe test output through tail -30 or grep \"not ok\"",
        "qa": [],  # {changed} = files the batch changed vs main
        "accept": "node --test --test-reporter=tap {names} {file}",  # one run per test file
        "accept_name": "--test-name-pattern=^{name}$",  # `file::*` runs the whole file
        "accept_fail_re": r"^\s*not ok \d+ - (.+?)(?: # .*)?$",
        "check": "node --check {file}",
        "check_exts": [".js", ".mjs", ".cjs"],
        "check_hint": "node --check <each conflicted .js/.mjs file>",
        "pick_build": "",  # no compile step
        "pick_env": {},
        "pick_err_re": "",
        "fn_added_re": (r"^\+\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?\s+\w+|"
                        r"(?:const|let)\s+\w+\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)"),
        "fn_def_re": r"(?:\bfunction\*?\s+{name}\b|\b(?:const|let|var)\s+{name}\s*=)",
        "review_skip_re": r"(^|/)(tests?|__tests__)/|[._-](test|spec)\.[mc]?[jt]sx?$",
        "path_re": r"((?:[\w.-]+[\\/])+[\w.-]+\.(?:[mc]?js|jsx|[mc]?ts|tsx))",
        "quoted_path_re": r"[\"'`]((?:\.{1,2}/)*[\w./-]+\.(?:[mc]?js|jsx|[mc]?ts|tsx|json))[\"'`]",
        "strip_root": True,  # make logs' absolute paths repo-relative
        "assert_sides_re": "",
        "shrink_cmd": "",
        "include_re": "",
        "include_const_re": "",
        "scope_flag": "",
        "pin_dirs": ["test", "tests"],
        "test_file": "node --test {file}",
        "require_env": [],
        "env_fail_re": "",
        "crate_blame": False,
        "owner_fns": False,
        "lang": "JavaScript/TypeScript",
        "owners": "the owners in",
        "owner_note": "(the owners are listed in spec/ARCHITECTURE.md; never a local copy)",
    },
}


def derive_unit_one(unit: str, template: str) -> str:
    """The one-test rerun for an overridden `unit`: a `node --test` unit gets the name filter, any other ""."""
    if unit.startswith("node --test") and "--test-name-pattern=" in template:
        return f"{unit} --test-name-pattern=" + template.split("--test-name-pattern=", 1)[1]
    return ""


def harness_toml() -> dict:
    """The project's harness.toml, {} when it has none."""
    if not (HOME / "harness.toml").exists():
        return {}
    import tomllib
    return tomllib.loads((HOME / "harness.toml").read_text(encoding="utf-8"))


def load_profile() -> tuple:
    cfg = harness_toml()
    name = os.environ.get("HARNESS_STACK") or cfg.get("stack") or "rust"
    if name not in STACKS:
        sys.exit(f"HARNESS_STACK={name}: known stacks are {', '.join(STACKS)}")
    p = dict(STACKS[name])
    if name == "node":  # the project's own tools, when it has them
        pkg = json.loads((REPO / "package.json").read_text(encoding="utf-8")) if (REPO / "package.json").exists() else {}
        dev = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        if "test" in pkg.get("scripts", {}):
            p.update(unit="npm test --silent", unit_one="")
        if "prettier" in dev:
            p["fmt"] = "npx --no-install prettier --write {files}"
        if "eslint" in dev:
            p["lint_strict"] = "npx --no-install eslint --max-warnings 0 {files}"
            p["lint_strict_brief"] = "npx eslint --max-warnings 0 <the files you changed>"
    over = cfg.get("profile", {})
    p.update(over)
    if name == "node" and "unit" in over and "unit_one" not in over:
        p["unit_one"] = derive_unit_one(over["unit"], STACKS[name]["unit_one"])
    return name, p


STACK, P = load_profile()


def changed_files(cwd, base: str, dirs=None, exts=None) -> list:
    """Repo paths under `dirs` with one of `exts` added or modified at `cwd` against `base`."""
    r = git("diff", "--name-only", "--no-renames", "--diff-filter=AM", base, "--", *(dirs or []), cwd=cwd, check=False)
    exts = tuple(exts or P["src_exts"])
    return [f for f in r.stdout.split() if f.endswith(exts) and (Path(cwd) / f).exists()]


def expand(cmd: str, files: list) -> list:
    """The command(s) to run for a profile string: {QS} filled, {files} once over all, {file} once per file; [] = skip."""
    cmd = cmd.replace("{QS}", str(QS)).replace("{changed}", "{files}")
    if "{file}" in cmd:
        return [cmd.replace("{file}", f'"{f}"') for f in files]
    if "{files}" in cmd:
        return [cmd.replace("{files}", " ".join(f'"{f}"' for f in files[i:i + 60])) for i in range(0, len(files), 60)]
    return [cmd] if cmd else []


# ---------------------------------------------------------------- train
TRAIN = WT / "train"
FIXTURES = WT / "fixture-cache-train"
CRATE = os.environ.get("HARNESS_CRATE", "app")  # workspace crate prefix: <CRATE>-<name> lives in crates/<name>/
FIXTURE_EXT = os.environ.get("HARNESS_FIXTURE_EXT", ".fixture")
TRAIN_ENV = {os.environ.get("HARNESS_FIXTURE_VAR", "APP_FIXTURE_CACHE"): str(FIXTURES), **stack_env(P["train_env"])}


def run_env(extra):
    e = dict(os.environ)
    e.update(extra)
    return e


def mark_proven(text: str, ids) -> str:
    for r in fntable.read(text).require().rows:
        if r.id in ids:
            text = fntable.set_cell(text, r, "status", "proven")
    return text


def run_tests(tests, timeout=1800, solo=None):
    """Acceptance tests 'file::name' failing on the train tree (or the desk); empty = pass."""
    if desk.offload(sys.modules[__name__]):
        res = desk.job(sys.modules[__name__], "tests", timeout, tests=sorted(set(tests)), solo=sorted(solo or []))
        lg = ST / "last-gate.txt"
        lg.unlink(missing_ok=True)
        if res["fails"] and res.get("log"):
            lg.write_text(res["log"], encoding="utf-8")
        return res["fails"]
    return run_tests_cargo(tests, timeout, solo) if P["accept"] == "cargo" else run_tests_cmd(tests, timeout)


def unit_runs(cmds, timeout=1800, first_fail=False, cwd=None) -> list:
    """[CompletedProcess] of each unit command, in order, in the train tree (or the desk), or in `cwd` here."""
    if cwd is None and desk.offload(sys.modules[__name__]):
        res = desk.job(sys.modules[__name__], "cmd", timeout * len(cmds), cmds=list(cmds), timeout=timeout,
                       first_fail=first_fail)
        return [subprocess.CompletedProcess(c, r["rc"], r["out"], "") for c, r in zip(cmds, res["runs"])]
    out = []
    for c in cmds:
        out.append(sh(c, cwd=cwd or TRAIN, check=False, env=run_env(TRAIN_ENV), timeout=timeout))
        if first_fail and out[-1].returncode != 0:
            break
    return out


def acceptance_tests(tests):
    with train_stage("acceptance"):
        return desk.run(sys.modules[__name__], tests) if desk.on(ST) else run_tests(tests)


BUILD_FAILED = "test build failed: "  # run_alone's tail when a test exe did not build (quarantine never caches it)


def run_alone(tests, timeout=1800) -> dict:
    """{test: failure tail} of the tests failing alone in the train tree (or the desk)."""
    if desk.offload(sys.modules[__name__]):
        return desk.job(sys.modules[__name__], "alone", timeout + 900 * len(tests), tests=sorted(tests))["red"]
    env = run_env(TRAIN_ENV)
    if P["accept"] == "cargo":
        exes, r = build_test_exes(sorted({Path(t.split("::")[0]).stem for t in tests}), env, timeout)
        build = BUILD_FAILED + r.stdout[-300:] + r.stderr[-1200:]
        tails = {t: run_one_alone(exes, t, env) if Path(t.split("::")[0]).stem in exes else build for t in tests}
    else:
        tails = {}
        for t in tests:
            bad, log = run_cmd_test(t.split("::")[0], [t.split("::", 1)[1]], env)
            tails[t] = (log or "failed") if bad and not perf_debt(t, log) else ""
    return {t: tail for t, tail in tails.items() if tail}


def perf_debt(t, out) -> bool:
    """A perf budget failed: meaningless under load, so record it for a quiet machine."""
    if not re.search(r"over budget|under floor|over the budget|over limit|^BENCH ", out, re.M):
        return False
    with open(ST / "perf-debt.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": iso(), "test": t, "out": out[-400:]}) + chr(10))
    event("perf_debt", test=t)
    return True


def run_cmd_test(f, names, env) -> tuple:
    argv = []
    for tok in P["accept"].split():
        if tok == "{names}":
            argv += [P["accept_name"].replace("{name}", re.escape(n)) for n in names if n != "*"]
        else:
            argv.append(tok.replace("{file}", f))
    argv[0] = shutil.which(argv[0]) or argv[0]
    try:
        rr = sh(argv, cwd=TRAIN, check=False, env=env, timeout=900)
    except subprocess.TimeoutExpired:
        return names, "timeout 900s"
    if rr.returncode == 0:
        return [], ""
    out = rr.stdout + rr.stderr
    bad = set(re.findall(P["accept_fail_re"], out, re.M))
    return [n for n in names if n in bad] or names, out[-1500:]


def run_tests_cmd(tests, timeout=1800):
    """One profile `accept` run per test file, in parallel, failures parsed by `accept_fail_re`; each re-runs alone,
    serially, before it counts (perf tests fail under load)."""
    if not tests:
        return []
    from concurrent.futures import ThreadPoolExecutor
    by_file, env = {}, run_env(TRAIN_ENV)
    for t in tests:
        by_file.setdefault(t.split("::")[0], []).append(t.split("::", 1)[1])
    retry, fails, logs = [], [], []
    with ThreadPoolExecutor(10) as ex:
        for f, (bad, _) in zip(sorted(by_file), ex.map(lambda f: run_cmd_test(f, by_file[f], env), sorted(by_file))):
            retry += [f"{f}::{n}" for n in bad]
    for t in retry:
        bad, out = run_cmd_test(t.split("::")[0], [t.split("::", 1)[1]], env)
        if bad and not perf_debt(t, out):
            fails.append(t)
            logs.append(f"== {t} (alone): {out}")
    if logs:
        (ST / "last-gate.txt").write_text(chr(10).join(logs)[-20000:], encoding="utf-8")
    return fails


def build_test_exes(stems, env, timeout=1800) -> tuple:
    cmd = ["cargo", "test", "--release", "--no-run", "--message-format=json", "-q"] + sum((["--test", s] for s in stems), [])
    r = sh(cmd, cwd=TRAIN, check=False, env=env, timeout=timeout)
    exes = {}
    for line in r.stdout.splitlines():
        if line.startswith("{") and '"executable"' in line:
            m = json.loads(line)
            if m.get("executable") and m.get("target", {}).get("kind") == ["test"]:
                exes[m["target"]["name"]] = m["executable"]
    return exes, r


TIME_CAP = "time cap: "  # run_one_alone's tail when the alone run was killed by its cap
CAPPED = "capped.json"  # {test: tail} the last acceptance run's time-capped tests (gate_sha.py judges them)


def run_one_alone(exes, t, env) -> str:
    """Failure tail of one test run alone; "" on a pass or perf debt; TIME_CAP... when killed by its cap."""
    stem, name = Path(t.split("::")[0]).stem, t.split("::")[1]
    if stem not in exes:
        return "no executable"
    try:
        rr = sh([exes[stem], "--exact", "--test-threads=1", name], cwd=TRAIN, check=False, env=env, timeout=900)
        out = rr.stdout + rr.stderr
        m = re.search(r"sample.generate ([\w-]+): .*locked by another writer", out)
        if rr.returncode != 0 and m:  # stale fixture lock: drop the fixture, regenerate once
            for f in FIXTURES.glob(m.group(1) + FIXTURE_EXT + "*"):
                f.unlink(missing_ok=True)
            rr = sh([exes[stem], "--exact", "--test-threads=1", name], cwd=TRAIN, check=False, env=env, timeout=900)
            out = rr.stdout + rr.stderr
    except subprocess.TimeoutExpired as e:
        return f"{TIME_CAP}{e.timeout}s"
    except Exception as e:  # noqa: BLE001
        return str(e) or type(e).__name__
    if rr.returncode == 0 or perf_debt(t, out):
        return ""
    return out[-1500:] or f"exit {rr.returncode}"


ACCEPT_TIMES = "accept-times.json"  # {stem: seconds its binary last took in the parallel phase}: start order
ALONE_TIMES = "alone-times.json"  # {test: last alone seconds}
SOLO_DAYS = 2  # a test with a perf-budget miss this recent runs alone only (see solo_tests)


def solo_tests(tests) -> set:
    """Tests with a perf-budget miss (state/perf-debt.jsonl) within SOLO_DAYS: they fail under load, so run alone
    only."""
    p = ST / "perf-debt.jsonl"
    if not p.exists():
        return set()
    cut = datetime.fromtimestamp(now() - SOLO_DAYS * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = set()
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("t", "") >= cut:
            recent.add(e.get("test"))
    return recent & set(tests)


def longest_first(stems, known: dict) -> list:
    """`stems` in start order: unknown (new) binaries, then longest recorded time first, so no slow tail."""
    return sorted(stems, key=lambda s: (-known.get(s, float("inf")), s))


def run_tests_cargo(tests, timeout=1800, solo=None):
    """Build the test binaries once (release, incremental) and run them in parallel, longest first; `solo` tests
    (default solo_tests) alone. Failed 'file::name' (empty = pass)."""
    if not tests:
        return []
    from concurrent.futures import ThreadPoolExecutor
    t0 = now()
    solo = solo_tests(tests) if solo is None else set(solo) & set(tests)
    by_stem = {}
    for t in tests:
        if t not in solo:
            by_stem.setdefault(Path(t.split("::")[0]).stem, []).append(t.split("::")[1])
    env = run_env(TRAIN_ENV)
    stems = sorted(set(by_stem) | {Path(t.split("::")[0]).stem for t in solo})
    exes, r = build_test_exes(stems, env, timeout)
    if r.returncode != 0:
        (ST / "last-gate.txt").write_text((r.stdout[-5000:] + r.stderr[-15000:]), encoding="utf-8")
        missing = [s for s in stems if s not in exes]
        return [t for t in sorted(set(tests)) if Path(t.split("::")[0]).stem in (missing or stems)] or ["build"]
    t_build = now()

    def one(stem):
        exe, s0 = exes.get(stem), now()
        if not exe:
            return stem, by_stem[stem], "no executable", 0.0
        try:
            rr = sh([exe, "--exact", "--test-threads=4", *by_stem[stem]], cwd=TRAIN, check=False, env=env, timeout=900)
        except subprocess.TimeoutExpired:
            return stem, by_stem[stem], "timeout 900s", round(now() - s0, 1)
        secs = round(now() - s0, 1)
        if rr.returncode == 0:
            return stem, [], "", secs
        out = rr.stdout + rr.stderr
        bad = set(re.findall(r"^test (test_\w+) \.\.\. FAILED", out, re.M)) | set(re.findall(r"^\s{4}(test_\w+)$", out, re.M))
        return stem, [n for n in by_stem[stem] if n in bad] or by_stem[stem], out[-1500:], secs

    fails, logs, took = [], [], {}
    with ThreadPoolExecutor(10) as ex:
        for stem, bad, log, secs in ex.map(one, longest_first(by_stem, load(ACCEPT_TIMES, {}))):
            took[stem] = secs
            fails += [f"tests/acceptance/{stem}.rs::{n}" for n in bad]
            if bad:
                logs.append(f"== {stem}: {log}")
    t_par = now()
    # perf tests fail under load: re-run each failure alone, serially, with the solo tests
    retry, fails, logs, alone, capped = fails + sorted(solo), [], [], {}, {}
    for t in retry:
        s0 = now()
        tail = run_one_alone(exes, t, env)
        alone[t] = round(now() - s0)
        if tail.startswith(TIME_CAP):
            capped[t] = tail
        if tail:
            fails.append(t)
            logs.append(f"== {Path(t.split('::')[0]).stem}::{t.split('::')[1]} (serial): {tail}")
    save(CAPPED, {**load(CAPPED, {}), **capped})
    if logs:
        (ST / "last-gate.txt").write_text(chr(10).join(logs)[-20000:], encoding="utf-8")
    save(ACCEPT_TIMES, {**load(ACCEPT_TIMES, {}), **took})
    save(ALONE_TIMES, {**load(ALONE_TIMES, {}), **alone})
    event("accept_split", build=round(t_build - t0), parallel=round(t_par - t_build), serial=round(now() - t_par),
          tests=len(set(tests)), solo=len(solo), retried=len(retry) - len(solo),
          slowest=sorted(took.items(), key=lambda kv: -kv[1])[:10],
          alone=sorted(((t.split("/")[-1], v) for t, v in alone.items()), key=lambda kv: -kv[1])[:10])
    want = set(tests)
    return [f for f in fails if f in want] or fails


def fmt_tree(cwd):
    """rustfmt each workspace target root in batches and commit (`cargo fmt --all` overflows Windows' command line);
    other stacks: the profile's `fmt` on files changed vs main."""
    if P["fmt"] != "rustfmt":
        for c in expand(P["fmt"], changed_files(cwd, "main")):
            sh(c, cwd=cwd, check=False, timeout=600)
        if git("status", "--porcelain", cwd=cwd, check=False).stdout.strip():
            git("commit", "-qam", "train: format", cwd=cwd, check=False)
        return
    import fmt_check as fc
    for ed, files in fc.roots(Path(cwd)).items():
        for i in range(0, len(files), 60):
            subprocess.run(["rustfmt", "--edition", ed, *files[i:i + 60]], cwd=cwd, capture_output=True, creationflags=NO_WINDOW)
    if git("status", "--porcelain", cwd=cwd, check=False).stdout.strip():
        git("commit", "-qam", "train: rustfmt", cwd=cwd, check=False)


def regen_tree(cwd) -> str:
    """Run the profile's `regen` commands in the train tree and commit them ("train: regen"): generated files come
    from the merged batch. "" or the failure text."""
    for c in P.get("regen") or []:
        try:
            r = sh(c, cwd=cwd, check=False, timeout=600)
        except subprocess.TimeoutExpired:
            event("regen_error", cmd=c, rc="timeout")
            return f"regen: `{c}` timed out after 600s"
        if r.returncode != 0:
            event("regen_error", cmd=c, rc=r.returncode)
            return f"regen: `{c}` exited {r.returncode}{chr(10)}{(r.stdout + r.stderr)[-3000:]}"
    if git("status", "--porcelain", cwd=cwd, check=False).stdout.strip():
        git("add", "-A", cwd=cwd, check=False)
        git("commit", "-qm", "train: regen", cwd=cwd, check=False)
    return ""


def unit_failures(out: str) -> cf.CargoFailures:
    """The one reading of a unit run: names, and (cargo) each failed target no name accounts for."""
    if P["unit_parser"] == "cargo":
        return cf.parse(out)
    return cf.CargoFailures(tuple(sorted(set().union(*(re.findall(p, out, re.M) for p in P["unit_fail_re"])))))


UNIT_BLOCK_CAP = 12000  # chars of a failing test's captured output in a red unit log (whole lines)


def unit_red_log(out: str, new: "cf.CargoFailures | None" = None) -> str:
    """Output tail, each new failing test's own output (cargo: its captured block; main's failures never feed blame),
    names last (reject reasons)."""
    failing = unit_failures(out)
    if not failing.found:
        return out[-6000:]
    blocks, shown = cf.captured(out) if P["unit_parser"] == "cargo" else {}, []
    for t in [t for t in (new or failing).tests if t in blocks][:5]:
        lines, size = [], 0
        for line in blocks[t].splitlines():  # whole lines: a cut assert side names nothing
            if size + len(line) + 1 > UNIT_BLOCK_CAP:
                break
            lines.append(line)
            size += len(line) + 1
        shown.append(f"---- {t} stdout ----" + chr(10) + chr(10).join(lines))
    if not shown:
        hits = sorted((i, n) for n in (new or failing).tests if (i := out.find(n)) >= 0)
        per = max(200, 1400 // max(1, len(hits[:4])))
        shown = [out[i:i + per].rstrip() for i, _ in hits[:4]]
    keys = failing.keys()
    return chr(10).join([out[-6000:], *shown, f"unit failures ({len(keys)}): " + "; ".join(keys[:8])])


def unit_flaky(failing: cf.CargoFailures, cwd=None) -> bool:
    """True when each failing test, and each target crashed naming none, passes alone on one thread (load flakiness).
    A cargo rerun must pass a test (`--exact` matching nothing exits 0). cwd as unit_runs."""
    keys = failing.keys()
    if not keys or len(keys) > 5 or not P["unit_one"] or (failing.unnamed and not P["unit_target"]):
        return False
    cmds = [P["unit_target"].replace("{target}", k) if k in failing.unnamed else
            P["unit_one"].replace("{name}", re.escape(k).replace('"', ".") if P["name_escape"] else k) for k in keys]
    for key, r in zip(keys, unit_runs(cmds, timeout=900, first_fail=True, cwd=cwd)):
        if r.returncode != 0 or (P["unit_parser"] == "cargo" and not cf.passed(r.stdout)):
            event("gate_stage", stage="unit-red-alone", failing=key, rc=r.returncode)
            return False
    event("gate_stage", stage="unit-flaky-passed-alone", failing=keys)
    return True


def unit_verdict(r, base, cwd=None) -> tuple:
    """(red, failing) of unit run r, the gate's one rule: green when it passed, when every failure is main's own
    (base(), called only after a failure), or when each other failure passes alone (unit_flaky). A failed run naming no
    failure is red."""
    if r.returncode == 0:
        return False, cf.from_keys([])
    failing = unit_failures(r.stdout + r.stderr)
    left = failing.without(base())
    if failing.found and not left.found:  # main is red on exactly these
        event("gate_stage", stage="unit-baseline-red", failing=failing.keys()[:5])
        return False, failing
    if left.found and unit_flaky(left, cwd):
        return False, failing
    return True, failing


@contextmanager
def at_main():
    """The train tree at BASE_REF for a baseline run, restored after."""
    sha = git("rev-parse", BASE_REF).stdout.strip()
    cur = git("rev-parse", "HEAD", cwd=TRAIN).stdout.strip()
    git("checkout", "-q", "--detach", "-f", sha, cwd=TRAIN)
    try:
        yield sha
    finally:
        git("checkout", "-q", "--detach", "-f", cur, cwd=TRAIN)


def main_unit_baseline() -> cf.CargoFailures:
    """Unit failures on BASE_REF itself (cached per sha)."""
    sha = git("rev-parse", BASE_REF).stdout.strip()
    cache = load("unit-baseline.json", {})
    if cache.get("sha") != sha:
        with at_main():
            rr = unit_runs([P["unit"]])[0]
        fails = unit_failures(rr.stdout + rr.stderr).keys()
        cache = {"sha": sha, "fails": fails}
        save("unit-baseline.json", cache)
        event("unit_baseline", sha=sha, fails=fails[:10])
    return cf.from_keys(cache["fails"])


PY = "py -3" if os.name == "nt" else "python3"
QUALITY_CMDS = [c.replace("{QS}", str(QS)) if " " in c else f"{PY} {QS}/{c} {' '.join(P['src_dirs'])}" for c in P["qa"]]
CLIPPY_STRICT = P["lint_strict"]  # the strict linter (name kept from the rust-only harness)
FILE_LINES = int(os.environ.get("HARNESS_FILE_LINES", "500"))  # spec/STANDARDS.md S8 module-size cap
TEST_FILE_LINES = int(os.environ.get("HARNESS_TEST_FILE_LINES", "600"))  # the same cap for test files
RULES_CHECK = f"{PY} {Path(__file__).with_name('rules_gate.py').as_posix()} check --dir . --lang {STACK}"
FIND_OWNER = f'{PY} {QS}/index_api.py --find "<purpose words>"'
RULES_BRIEF = (f"{RULES_CHECK} (must print RULES OK: no swallowed error or silent default, no expect/panic or silenced "
               "lint in product code, no type named like another owner's Forbidden types, no spec or CLAUDE.md text "
               "over its [text] caps, no new plan_validate problem)")
CHECKS_BRIEF = " ; and ".join(x for x in (" ; ".join(QUALITY_CMDS + [RULES_BRIEF]), P["lint_strict_brief"]) if x)
QUALITY_BRIEF = ("The plan forbids second copies (spec/STANDARDS.md S1, S5, S6, S44): before writing ANY function, "
                 f"private helpers included, find the owner that already has it with {FIND_OWNER} "
                 + P["owner_note"] + " and extend the owner instead. "
                 f"Keep every file you add or grow at most {FILE_LINES} lines (tests {TEST_FILE_LINES}; STANDARDS S8): split into modules. "
                 "Clean code is part of done. "
                 + ("Before committing, from your worktree run each of: " + CHECKS_BRIEF
                    + ". Fix every problem they report in files you changed (extract repeated blocks into one named fn, "
                    "name repeated literals as consts, split functions over 30 lines into named steps). " if CHECKS_BRIEF else "")
                 + "Before writing a helper, find its owner with index_api.py --find and reuse it. "
                 "The land train rejects branches that add any of these.")


MERGE_DRIVERS = {  # name -> (description, command) of each .gitattributes driver
    "lineset": ("three-way merge of a line-set data file (fleet-train harness)",
                f"{PY} {(HOME / 'lineset_merge.py').as_posix()} %O %A %B %P"),
    "keyed": ("three-way merge of a keyed spec file by row, bullet or [[test]] entry (fleet-train harness)",
              f"{PY} {(HOME / 'keyed_merge.py').as_posix()} %O %A %B %L %P"),
}


def ensure_merge_drivers() -> None:
    """Register every MERGE_DRIVERS driver in the repo config, shared by every local merge and merge-tree. Another
    clone runs the same `git config` lines once (SKILL.md)."""
    for name, (description, command) in MERGE_DRIVERS.items():
        if git("config", "--get", f"merge.{name}.driver", check=False).stdout.strip() != command:
            git("config", f"merge.{name}.name", description)
            git("config", f"merge.{name}.driver", command)


def quality_on() -> bool:
    return True  # never optional: removing it takes a code change


OWNED_FN = re.compile(r"^\s*(?:pub(?:\([a-z]+\))?\s+)?fn\s+(unit|unit_above|unit_scaled|cross|cross2|dot|norm|point2|point3|"
                      r"not_found|malformed|conflict|positive|finite)\s*[<(]", re.M)


def owner_copies(cwd) -> set:
    """`file::fn` for every fn outside crates/core named like a capability core owns (math, params, refusals)."""
    found = set()
    if not P["owner_fns"]:
        return found
    for f in Path(cwd).glob("crates/*/src/**/*.rs"):
        rel = f.relative_to(cwd).as_posix()
        if rel.startswith("crates/core/"):
            continue
        for m in OWNED_FN.finditer(f.read_text(encoding="utf-8", errors="replace")):
            found.add(f"{rel}::{m.group(1)}")
    return found


def file_line_cap(rel: str) -> int:
    """The S8 cap for repo path `rel`: test files (profile test_file_re) get TEST_FILE_LINES."""
    return TEST_FILE_LINES if re.search(P["test_file_re"], rel) else FILE_LINES


def oversized_files(cwd, base: str) -> list:
    """Size gate: source files (src_exts under size_dirs) the tree at `cwd` adds or grows past the cap against
    `base`. A file over at `base` is grandfathered until split; renames count as adds."""
    r = git("diff", "--name-only", "--no-renames", "--diff-filter=AM", base, "--", *P["size_dirs"],
            cwd=cwd, check=False)
    if r.returncode != 0:
        return [f"size gate: git diff against {base} failed: {(r.stderr or '').strip()[-300:]}"]
    out = []
    for rel in r.stdout.split():
        f = Path(cwd) / rel
        if not rel.endswith(tuple(P["src_exts"])) or not f.exists():
            continue
        cap, now_n = file_line_cap(rel), len(f.read_text(encoding="utf-8", errors="replace").splitlines())
        if now_n <= cap:
            continue
        old = git("show", f"{base}:{rel}", cwd=cwd, check=False)
        before = len(old.stdout.splitlines()) if old.returncode == 0 else 0
        if before <= cap:
            out.append(f"{rel}:1: {now_n} lines (was {before}); STANDARDS S8 caps a file at {cap}: split it into modules")
    return out


def quality_problems(cwd, base: str = "main", landing=(), plan: str = "spec") -> str:
    """Output of every failing quality check (empty = clean); the size gate measures growth from `base`."""
    static = static_problems(cwd, base, plan, landing)
    out = [static] if static else []
    env = run_env(qc_env(cwd))
    with lock("qc-other", wait=4000) if Path(env.get("CARGO_TARGET_DIR", "")).name == "qc-other" else nullcontext():
        for c in expand(CLIPPY_STRICT, changed_files(cwd, base) if "{file" in CLIPPY_STRICT else []):
            r = sh(c, cwd=cwd, check=False, env=env, timeout=1800)
            if r.returncode != 0:
                out.append((r.stdout + r.stderr)[-4000:])
    return chr(10).join(out)


def qc_env(cwd) -> dict:
    """TRAIN_ENV for linting cwd: train target, caller's CARGO_TARGET_DIR, slot target, else qc-other (hold its lock)."""
    env = dict(TRAIN_ENV)
    if "CARGO_TARGET_DIR" not in env or Path(cwd).resolve() == TRAIN.resolve():
        return env
    m = re.match(r"s(\d+)$", Path(cwd).name)
    env["CARGO_TARGET_DIR"] = (os.environ.get("CARGO_TARGET_DIR")
                               or (env_for(int(m.group(1))).get("CARGO_TARGET_DIR") if m else "")
                               or str(TARGETS / "qc-other"))
    return env


def static_problems(cwd, base: str = "main", plan: str = "spec", landing=()) -> str:
    """quality_problems without the lint (no build); plan="off" skips the plan check (minutes)."""
    out = []
    allow = set((ST / "owner-allowlist.txt").read_text(encoding="utf-8").split()) if (ST / "owner-allowlist.txt").exists() else set()
    new_copies = sorted(owner_copies(cwd) - allow)
    if new_copies:
        out.append("second copy of a capability core owns (STANDARDS S1/S6; use app_core::math/param/refusal): "
                   + " ".join(c.split("::")[0] + ":1: " + c.split("::")[1] for c in new_copies))
    big = oversized_files(cwd, base)
    if big:
        out.append("file over the S8 size cap (new or newly over; existing big files are grandfathered until split): "
                   + chr(10) + chr(10).join(big))
    rules = rules_gate.problems(cwd, base, ST, WT, STACK, plan=plan, landing=landing)
    if rules:
        out.append(f"rule ratchet (rules_gate.py; a file may not grow past its state/{rules_gate.DEBT} count): "
                   + chr(10) + chr(10).join(rules))
    env = run_env(TRAIN_ENV)
    changed = changed_files(cwd, base) if any("{changed}" in c for c in QUALITY_CMDS) else []
    for c in [x for c in QUALITY_CMDS for x in (expand(c, changed) if "{changed}" in c else [c])]:
        r = sh(c, cwd=cwd, check=False, env=env, timeout=1800)
        if r.returncode != 0:
            out.append((r.stdout + r.stderr)[-4000:])
    return chr(10).join(out)


def cmd_quality_check(a):
    """Used by <repo>/.git/hooks/pre-push: refuse to publish a tree with quality problems."""
    d = Path(a.dir) if a.dir else REPO
    # --regen: regenerate first, as the train does, so its fixable drift does not fail
    if getattr(a, "regen", False):
        bad = regen_tree(d)
        if bad:
            print(bad[-3000:])
            sys.exit(1)
    # local main: origin/main lags when a push is refused
    q = quality_problems(d, a.base or "main")
    if q:
        print(q[-3000:])
        sys.exit(1)
    print("QUALITY OK")


def cmd_clean_start(a):
    p = ensure_wt(a.slot, f"clean/{a.name}-s{a.slot}", "main")
    e = env_for(a.slot)
    print(json.dumps({"worktree": str(p).replace(chr(92), "/"), "env_prefix": " ".join(f"{k}={v}" for k, v in e.items()).replace(chr(92), "/")}))


def cmd_review_prompt(a):
    d = Path(a.dir) if a.dir else REPO
    print(review_prompt(added_functions(d, a.base or "main")), end="")


def cmd_unit_baseline(a):
    """Main's unit failures for the tree --dir (at main) to --out as {"sha", "fails"}: `unit-check`'s baseline. A
    builder outside the train caches it per main sha."""
    d = Path(a.dir)
    r = unit_runs([P["unit"]], cwd=d)[0]
    data = {"sha": git("rev-parse", "HEAD", cwd=d).stdout.strip(), "fails": unit_failures(r.stdout + r.stderr).keys()}
    tmp = Path(f"{a.out}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, a.out)
    print(f"UNIT BASELINE {data['sha'][:12]}: {len(data['fails'])} failing on main")


def cmd_unit_check(a):
    """unit_verdict on the tree --dir against --baseline. Prints MAIN-RED <names> for main's own failures, then RED
    <names> and exit 1 when the tree fails tests main passes that also fail alone, else UNIT OK."""
    base = cf.from_keys(json.loads(Path(a.baseline).read_text(encoding="utf-8"))["fails"])
    if base.found:
        print("MAIN-RED " + "; ".join(base.keys()[:20]))
    r = unit_runs([P["unit"]], cwd=Path(a.dir))[0]
    red, failing = unit_verdict(r, lambda: base, cwd=Path(a.dir))
    if red:
        print(unit_red_log(r.stdout + r.stderr, failing.without(base))[-4000:])
        print("RED " + ("; ".join(failing.without(base).keys()[:20]) or "(the unit run failed and named no test)"))
        sys.exit(1)
    print("UNIT OK")


def cmd_self_review(a):
    """Run the land train's duplicate-capability reviewer on a slot's branch (functions it adds vs main)."""
    wt = slot_wt(a.slot)
    base = git("merge-base", "main", "HEAD", cwd=wt).stdout.strip() or "main"
    try:
        dups = batch_review([], cwd=wt, base=base)
    except ReviewUnavailable as e:
        sys.exit(f"self-review: reviewer unavailable twice ({e}); run it again before submitting")
    print(json.dumps({"duplicates": dups}, indent=1))


def queue_clean(name, sha, slot, front=False, absorbs=None, replace=False) -> None:
    """Queue sha as row CLEAN-<name> (caller holds the state lock). front: ahead of every row (ts = oldest - 1).
    absorbs: rows it lands too (lands_rows), each verified against sha; None keeps the queued entry's."""
    row = f"CLEAN-{name}"
    if why := replace_refusal(row, sha, slot, replace):  # QueueRefused: another slot's packet holds the row
        raise QueueRefused(why)
    queue = load("queue.json", [])
    if absorbs is None:
        absorbs = next((q.get("absorbs", []) for q in queue if q["row"] == row), [])
    absorbs = [r for r in dict.fromkeys(r.strip() for r in absorbs) if r and r != row]
    if bad := absorbs_unverified(sha, absorbs):
        sys.exit(f"clean-submit: {sha[:12]} does not contain the commits of absorbed rows {bad} (each needs commits under "
                 "its own subject in main..sha and, when h/<row> exists, that tip as an ancestor)")
    rest = [q for q in queue if q["row"] != row]
    ts = min([now()] + [q["ts"] for q in rest]) - 1 if front else now()
    entry = {"row": row, "sha": sha, "ts": ts, "slot": slot, **({"absorbs": absorbs} if absorbs else {})}
    absorb_own_rows(entry, rest)  # its commits' spec rows, so a lane never names them
    extra = {"absorbs": entry["absorbs"]} if entry.get("absorbs") else {}
    save("queue.json", rest + [entry])
    event("submit", slot=slot, row=row, sha=sha, **extra)


def known_red() -> dict:
    """Known-red entries (quarantine.py); the rule is known_red_tests()."""
    return load(quarantine.KNOWN, {})


def known_red_tests() -> set:
    """The one known-red rule: never gated, never a failure, blame input, probe target or pick red."""
    return set(known_red())


TRAIN_STAGE = "train-stage.json"


@contextmanager
def train_stage(stage: str):
    """Mark `stage` (alarm_dispatch waits out acceptance; finish.py and priority_keeper.ps1 the compile stages)."""
    save(TRAIN_STAGE, {"stage": stage, "pid": os.getpid(), "t": iso()})
    try:
        yield
    finally:
        save(TRAIN_STAGE, {})


def gate_tests(new_rows, rows) -> list:
    """Both gate paths' acceptance tests: landing and proven rows', less known_red_tests()."""
    tests = {t for i in new_rows for t in rows[i]["tests"]}
    tests |= {t for r_ in rows.values() if r_["status"] == "proven" for t in r_["tests"]}
    if skipped := sorted(tests & known_red_tests()):
        event("gate_stage", stage="known-red-skipped", tests=skipped[:5], n=len(skipped))
    return sorted(tests - set(skipped))


def gate(new_rows, rows, quick=False):
    """Return (ok, failed_tests, log)."""
    env = run_env(TRAIN_ENV)
    fmt_tree(TRAIN)  # auto-fix formatting, never fail on it
    bad = regen_tree(TRAIN)  # a failing regen fails the batch
    if bad:
        return False, ["quality"], bad
    if quick:  # retry after ejecting rows whose tests failed: lint passed; unit re-runs (removing a branch can
        # break another that used it)
        with train_stage("unit"):
            r = unit_runs([P["unit"]])[0]
        red, failing = unit_verdict(r, main_unit_baseline)
        if red:
            return False, ["unit"], unit_red_log(r.stdout + r.stderr, failing.without(main_unit_baseline()))
        with train_stage("quality"):
            q = quality_problems(TRAIN, landing=new_rows, plan="always")
        if q:
            return False, ["quality"], q
        t0 = now()
        fails = acceptance_tests(gate_tests(new_rows, rows))
        event("gate_stage", stage="acceptance-quick", secs=round(now() - t0), fails=len(fails), failed=sorted(fails)[:20])
        log = (ST / "last-gate.txt").read_text(encoding="utf-8", errors="replace")[-20000:] if fails else ""
        return (not fails), fails, log
    if not quality_on():  # the quality stage's strict clippy is a superset
        t0 = now()
        with train_stage("clippy"):
            r = sh(P["lint"] or "exit 0", cwd=TRAIN, check=False, env=env, timeout=1800)
        event("gate_stage", stage="clippy", secs=round(now() - t0), rc=r.returncode)
        if r.returncode != 0:
            return False, ["clippy"], (r.stdout + r.stderr)[-6000:]
    t0 = now()
    with train_stage("unit"):
        r = unit_runs([P["unit"]])[0]
    event("gate_stage", stage="unit", secs=round(now() - t0), rc=r.returncode)
    red, failing = unit_verdict(r, main_unit_baseline)
    out = r.stdout + r.stderr
    if red and not P["crate_blame"]:
        return False, ["unit"], unit_red_log(out, failing.without(main_unit_baseline()))
    if red:
        pkgs = sorted({t.split()[1] for t in failing.targets if t.split()[1].startswith(CRATE)})
        dirs = " ".join("src/" if p == CRATE else "crates/" + p[len(CRATE) + 1:] + "/" for p in pkgs)
        # the description sits above `failing crates:`, which try_batch splits into blame paths
        return False, ["unit"], (failing.describe() + chr(10) + f"failing crates: {dirs}" + chr(10)
                                 + unit_red_log(out, failing.without(main_unit_baseline())))
    if quality_on():
        t0 = now()
        with train_stage("quality"):
            q = quality_problems(TRAIN, landing=new_rows, plan="always")
        event("gate_stage", stage="quality", secs=round(now() - t0), rc=1 if q else 0)
        if q:
            return False, ["quality"], q
    tests = gate_tests(new_rows, rows)
    t0 = now()
    fails = acceptance_tests(tests)
    event("gate_stage", stage="acceptance", secs=round(now() - t0), n=len(tests), fails=len(fails), failed=sorted(fails)[:20])
    # an empty log would send every unowned acceptance failure to bisect
    log = (ST / "last-gate.txt").read_text(encoding="utf-8", errors="replace")[-20000:] if fails else ""
    return (not fails), fails, log


# A proven row's prose is dead text (its test is the contract): the proven commit deletes it.
PACKETS = "spec/packets"
BULLET_RE = re.compile(r"^- ([A-Za-z0-9][\w.-]*): ")
PACKET_RE = re.compile(r"^- `([A-Za-z0-9][\w.-]*)` ")


def drop_items(text: str, ids, head: re.Pattern) -> str:
    """text without the list items `head` matches with group 1 in ids, continuation lines included."""
    out, skip = [], False
    for line in text.splitlines(keepends=True):
        if skip and line[:1] in (" ", "\t") and line.strip():
            continue
        m = head.match(line)
        skip = bool(m) and m.group(1) in ids
        if not skip:
            out.append(line)
    return "".join(out)


def finish_spec(ids):
    ids = set(ids)
    p = TRAIN / SPEC
    p.write_text(drop_items(mark_proven(p.read_text(encoding="utf-8"), ids), ids, BULLET_RE), encoding="utf-8")
    for f in sorted((TRAIN / PACKETS).glob("*.md")):
        text = f.read_text(encoding="utf-8")
        if (pruned := drop_items(text, ids, PACKET_RE)) != text:
            f.write_text(pruned, encoding="utf-8")
    # keep spec/INDEX.md + spec/index/* current: builders search them before writing any function (STANDARDS S6)
    sh([*PY.split(), f"{QS}/index_api.py"], cwd=TRAIN, check=False, timeout=600)
    tighten_shrink_lists(TRAIN, "main")  # tracked product lists: `commit -a` takes them
    git("add", "-A", "spec", cwd=TRAIN, check=False)
    git("commit", "-qam", f"train: proven {' '.join(ids)}", cwd=TRAIN, check=False)


# The product's shrink-only list tests print each list tightened between these marks (SKILL.md "Gate rules")
SHRINK_BEGIN = re.compile(r"--- tightened (\S+) ---")  # unanchored: progress dots share the line
SHRINK_END = "--- end tightened ---"


def printed_lists(out: str) -> dict:
    """{list path: tightened text} of every complete marked block in out."""
    lists = {}
    for m in SHRINK_BEGIN.finditer(out):
        body, sep, _ = out[m.end():].partition(SHRINK_END)
        if sep:
            lists[m.group(1)] = body
    return lists


def lowered_list(old: str, printed: str) -> tuple:
    """(text, changes): each `path count` line of old lowered to printed's count (absent 0, dropped at 0), never raised."""
    def entry(line):
        file, _, n = line.rpartition(" ")
        return (file, int(n)) if file and not line.startswith("#") and n.isdigit() else None
    now_ = dict(e for e in map(entry, printed.splitlines()) if e)
    out, changes = [], []
    for line in old.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if (e := entry(body)) is None:
            out.append(line)
            continue
        file, n = e
        if (m := min(n, now_.get(file, 0))) < n:
            changes.append(f"{file} {n}->{m}")
        if m:
            out.append(f"{file} {m}{line[len(body):]}")
    return "".join(out), changes


def in_src(rel: str) -> bool:
    return any(d in (".", "") or rel.startswith(d.rstrip("/") + "/") for d in P["src_dirs"])


def tighten_shrink_lists(tree, base) -> list:
    """When base..HEAD changed product files, lower each tracked .txt list shrink_cmd prints; anything else keeps them."""
    if not P["shrink_cmd"]:
        return []
    changed = git("diff", "--name-only", "--no-renames", base, "HEAD", cwd=tree, check=False).stdout.split()
    if not any(in_src(f) and f.endswith((*P["src_exts"], ".txt")) for f in changed):
        return []
    try:
        r = sh(P["shrink_cmd"], cwd=tree, check=False, env=run_env(TRAIN_ENV), timeout=900)
    except subprocess.TimeoutExpired:
        event("shrink_lists_error", error="timeout")
        return []
    printed = printed_lists(r.stdout) if not r.returncode else {}
    if not printed:
        event("shrink_lists_error", rc=r.returncode, error=(r.stdout + r.stderr)[-300:])
        return []
    tracked = set(git("ls-files", "--", "*.txt", cwd=tree, check=False).stdout.split())
    cut = []
    for rel, text in printed.items():
        if rel not in tracked:
            continue
        p = Path(tree) / rel
        new, changes = lowered_list(p.read_bytes().decode("utf-8"), text)
        if changes:
            p.write_bytes(new.encode("utf-8"))
            cut += [f"{rel}: {c}" for c in changes]
    if cut:
        event("shrink_lists_tightened", changes=cut[:20], n=len(cut))
    return cut


def dup_text(dups) -> str:
    """The one refusal text for duplicates (pick time, submit time, cloud collect)."""
    why = "; ".join(f"{d['file']}::{d['fn']} duplicates {d['existing']} ({d.get('why', '')[:120]})" for d in dups)
    return ("duplicate capability (STANDARDS S1/S6): reuse or extend the owner, delete your copy: " + why) if why else ""


def submit_dup(cwd) -> str:
    """Refusal text when the branch in cwd adds a duplicate capability (batch_review on merge-base..HEAD, so every
    duplicate is the row's own), else "". An unavailable reviewer is no verdict: warn on stderr and let the row queue;
    the pick-time review still guards it."""
    base = git("merge-base", "main", "HEAD", cwd=cwd).stdout.strip() or "main"
    try:
        return dup_text(batch_review([], cwd=cwd, base=base))
    except ReviewUnavailable as e:
        print(f"submit: duplicate reviewer unavailable twice ({e}); queued, the pick-time review decides", file=sys.stderr)
        return ""


REVIEW_PROMPT = """You are the duplicate-capability reviewer for the rebuild (@LANG@). Your cwd is the merged train tree.
These functions were ADDED by the batch about to land (file: signature):
{added}
For each one, decide whether the codebase ALREADY has a function doing the same job (same input meaning, same output,
possibly different name/wording): search spec/index/*.md and grep @GREP@, and read both bodies before deciding.
Owners to prefer: @OWNERS@
spec/ARCHITECTURE.md. Report ONLY verified duplicates. Thin wrappers that call the owner are fine. Be fast: at most 40 tool calls.
Final answer: ONLY a JSON object {{"duplicates": [{{"file": "<path of the NEW copy>", "fn": "<name>", "existing": "<file:line>", "why": "<short>"}}]}}"""
REVIEW_PROMPT = (REVIEW_PROMPT.replace("@LANG@", P["lang"]).replace("@OWNERS@", P["owners"])
                 .replace("@GREP@", " ".join(d.rstrip("/") + "/" for d in P["src_dirs"])))


CLAUDE_BIN = (shutil.which("claude.exe") or shutil.which("claude")
              or str(Path.home() / "AppData/Roaming/npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"))
REVIEW_MAX_FNS = 300


class ReviewUnavailable(Exception):
    """The reviewer gave no usable answer twice: the batch waits, never landing unreviewed."""


def added_functions(cwd, base: str) -> list:
    """`file: signature` of each function HEAD at `cwd` adds against `base` (review_skip_re files left out)."""
    diff = git("diff", "-U0", base, "HEAD", "--", *P["src_dirs"], cwd=cwd, check=False).stdout
    added, cur = [], ""
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
        elif line.startswith("+") and re.match(P["fn_added_re"], line) and not re.search(P["review_skip_re"], cur):
            added.append(f"{cur}: {line[1:].strip()[:160]}")
    return added


def review_prompt(added: list) -> str:
    """The one duplicate-review prompt for `added`; "" when nothing is added."""
    return REVIEW_PROMPT.format(added=chr(10).join(added[:REVIEW_MAX_FNS])) if added else ""


def review_verdict(answer: str) -> dict:
    """The first JSON object in the reviewer's answer holding "duplicates"; braces before it (quoted code) are skipped."""
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", answer):
        try:
            obj, _ = decoder.raw_decode(answer, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "duplicates" in obj:
            return obj
    raise ValueError("no JSON verdict in the reviewer's answer: " + answer[-200:])


def batch_review(merged, cwd=None, base="main") -> list:
    """Headless reviewer over the functions this batch adds, fail-CLOSED: an empty or unparseable answer is retried
    once, then ReviewUnavailable defers the batch. Builders run it as `self-review --slot N`."""
    cwd = cwd or TRAIN
    added = added_functions(cwd, base)
    if not added:
        return []
    t0, last = now(), ""
    for attempt in (1, 2):
        try:
            r = sh([CLAUDE_BIN, "-p", "--output-format", "json", "--model", "sonnet", "--max-turns", "60",
                    "--dangerously-skip-permissions"], cwd=cwd, check=False, timeout=1500,
                   stdin=review_prompt(added))
            res = json.loads(r.stdout).get("result", "")
            dups = review_verdict(res).get("duplicates", [])
            dups = [d for d in dups if isinstance(d, dict) and d.get("file") and d.get("fn")]
            event("review", added=len(added), duplicates=len(dups), secs=round(now() - t0), attempt=attempt)
            return dups
        except Exception as e:  # noqa: BLE001 - logged, retried once, then the batch is deferred
            last = str(e)[-400:]
            event("review_error", error=last, secs=round(now() - t0), attempt=attempt)
    raise ReviewUnavailable(last)


CLOUD_STATE = "cloud.json"  # owned here, written by cloud.py


def lands_rows(q) -> list:
    """The rows queue entry q lands: its own, then its `absorbs`; the one answer for the hold rule, frontier, gate's
    new rows, finish_spec and land event. In a train gate_rows adds `proves` (memory only): rows the branch's spec marks
    proven and main's does not."""
    return [q["row"], *q.get("absorbs", []), *q.get("proves", [])]


def landing_ids(entries) -> set:
    """Every row the queue entries land (lands_rows)."""
    return {i for q in entries for i in lands_rows(q)}


def absorbs_unverified(sha: str, absorbs) -> list:
    """`absorbs` rows sha does not verify: it must carry commits under the row's subject (main..sha) and, if h/<row>
    exists, descend from its tip."""
    if not absorbs:
        return []
    spec = {**main_spec(), **parse_spec(git("show", f"{sha}:{SPEC}", check=False).stdout)}
    carried = carried_rows({"row": "", "sha": sha}, spec)
    bad = []
    for r in absorbs:
        tip = git("rev-parse", "--verify", "-q", f"h/{r}", check=False).stdout.strip()
        if r not in carried or (tip and git("merge-base", "--is-ancestor", tip, sha, check=False).returncode != 0):
            bad.append(r)
    return bad


def carried_rows(q, spec: dict) -> set:
    """Rows other than q's own (lands_rows) whose unlanded commits q's branch carries, by subject (`<row id>:` or
    `stack: <row id>`); landing without them fails the plan check."""
    subj = git("log", "--no-merges", "--format=%s", f"main..{q['sha']}", check=False).stdout
    return {i for i in subject_ids(subj) if i in spec or i.startswith("CLEAN-")} - set(lands_rows(q))


def subject_ids(subj: str) -> list:
    """The row ids commit subjects name (`<row id>: ...` or `stack: <row id>`), first seen first."""
    return list(dict.fromkeys(m.group(1).rstrip(":") for m in re.finditer(r"^(?:stack: )?(\S+)", subj, re.M)))


def own_spec_rows(q: dict, queue: list) -> list:
    """The spec rows q's own commits (main..sha minus those of queued entries it stacks on) carry that no other entry
    lands: q should absorb them. None when they still carry another CLEAN-* row (an unqueued parent's rows are its own
    to absorb). Kept: rows main does not mark proven, no other entry lands (landing_ids) and absorbs_unverified passes."""
    sha, others = q["sha"], [o for o in queue if o["row"] != q["row"]]
    mine = set(git("rev-list", f"main..{sha}", check=False).stdout.split())
    own = lambda under: subject_ids(git("log", "--reverse", "--no-merges", "--format=%s", sha, "--not", "main", *under,
                                        check=False).stdout)
    under = [o["sha"] for o in others if o["sha"] in mine]
    found = own(under)
    parents = [o["sha"] for o in others if o["row"] in found and o["sha"] not in under]
    if parents:
        found = own(under + parents)
    taken = landing_ids(others) | set(lands_rows(q))
    ids = [i for i in found if ROW_RE.match(i) and i not in taken]  # parse_spec's id shape
    if not ids or any(i.startswith("CLEAN-") and i != q["row"] for i in found):
        return []
    main = main_spec()
    spec = {**main, **parse_spec(git("show", f"{sha}:{SPEC}", check=False).stdout)}
    ids = [i for i in ids if i in spec and main.get(i, {}).get("status") != "proven"]
    bad = absorbs_unverified(sha, ids)
    return [i for i in ids if i not in bad]


def absorb_own_rows(q: dict, queue: list) -> list:
    """Add own_spec_rows to q's absorbs and log absorbs_auto (caller holds the state lock, saves the queue): the one
    writer of automatic absorbs; the ids added."""
    add = own_spec_rows(q, queue)
    if add:
        q["absorbs"] = [*q.get("absorbs", []), *add]
        event("absorbs_auto", row=q["row"], ids=add)
    return add


def proc_start(pid: int) -> str:
    """pid's start time ('' if gone), from overhaul-build's drivelock."""
    import drivelock
    return drivelock.proc_start(pid) or ""


def read_events() -> list:
    """events.jsonl, skipping blank or half-written lines."""
    out = []
    if (ST / "events.jsonl").exists():
        for line in open(ST / "events.jsonl", encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def cmd_status(a):
    ev = read_events()
    t = now()
    landed = lambda h: len({r for e in ev if e["event"] == "land" and t - e["ts"] < h * 3600 for r in e["rows"]})
    rows = main_spec()
    proven = sum(1 for r in rows.values() if r["status"] == "proven")
    print(json.dumps({"landed_1h": landed(1), "landed_3h": landed(3), "proven": proven, "total": len(rows),
                      "claimed": len(load("claims.json", {})), "queued": len(load("queue.json", [])),
                      "rejects_1h": sum(1 for e in ev if e["event"] == "reject" and t - e["ts"] < 3600)}))


LOG_DIR = Path(os.environ.get("HARNESS_LOG_DIR", str(HOME / "notes" / "log")))
NOTE_MAX_CHARS = 300


def append_note(text: str, at: datetime | None = None) -> Path:
    """Append one timestamped line to this month's log without reading it."""
    line = " ".join(text.split())
    if not line:
        raise ValueError("empty note")
    if len(line) > NOTE_MAX_CHARS:
        raise ValueError(f"note is {len(line)} chars, cap {NOTE_MAX_CHARS}: put details in a hand-back or commit")
    at = at or datetime.now(timezone.utc)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"{at:%Y-%m}.md"
    head = "" if path.exists() else f"# Harness log, {at:%Y-%m}\nAppend-only: `harness.py note \"<text>\"`.\n\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{head}- {at:%Y-%m-%d %H:%M}Z {line}\n")
    return path


def kit_skills() -> list:  # this skill and its Requires: skills, in every kit (N40)
    import skill_lint
    here = Path(__file__).resolve().parents[1]
    return [here.name, *skill_lint.requires(here).skills]


def cmd_pin(a):
    import codewatch
    print(codewatch.pin(SKILLS, kit_skills(), HOME).as_posix())


def cmd_note(a):
    try:
        print(append_note(a.text))
    except ValueError as e:
        sys.exit(f"note refused: {e}")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("frontier")
    p = sp.add_parser("claim"); p.add_argument("--slot", type=int, required=True); p.add_argument("--wait", type=float, default=0)
    p = sp.add_parser("release"); p.add_argument("--slot", type=int, required=True); p.add_argument("--row", required=True); p.add_argument("--reason", required=True)
    sp.add_parser("status")
    p = sp.add_parser("quality-check"); p.add_argument("--dir", default=""); p.add_argument("--base", default="")
    p.add_argument("--regen", action="store_true", help="run the profile's regen commands first, as the train does")
    p = sp.add_parser("clean-start"); p.add_argument("--slot", type=int, required=True); p.add_argument("--name", required=True)
    p = sp.add_parser("self-review"); p.add_argument("--slot", type=int, required=True)
    p = sp.add_parser("review-prompt", help="print the duplicate reviewer's prompt for a tree's added functions")
    p.add_argument("--dir", default=""); p.add_argument("--base", default="")
    p = sp.add_parser("unit-baseline", help="write main's unit failures for a tree checked out at main")
    p.add_argument("--dir", required=True); p.add_argument("--out", required=True)
    p = sp.add_parser("unit-check", help="the train's unit verdict on a tree against a unit-baseline file")
    p.add_argument("--dir", required=True); p.add_argument("--baseline", required=True)
    sp.add_parser("note", help="append one line to the dated log").add_argument("text")
    sp.add_parser("pin", help="print the pinned skills folder push.sh re-enters from (this skill and its Requires:)")
    a = ap.parse_args()
    {"frontier": cmd_frontier, "claim": cmd_claim, "release": cmd_release, "status": cmd_status, "note": cmd_note,
     "pin": cmd_pin, "clean-start": cmd_clean_start, "self-review": cmd_self_review, "review-prompt": cmd_review_prompt,
     "unit-baseline": cmd_unit_baseline, "unit-check": cmd_unit_check, "quality-check": cmd_quality_check}[a.cmd](a)


if __name__ == "__main__":
    main()
