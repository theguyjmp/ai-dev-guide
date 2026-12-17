"""drivelock.py: one drive per repo, no orphans, one job per slot target dir.

Measured 2026-11-09 on the pilot project: two supervise.py + drive.py pairs ran on one repo at once (a relaunch while the old one
was alive). They overwrote each other's .overhaul/state.json (manager resets "did not stick") and handed the same
.overhaul/target/slot-<k> to two worktrees, so a test ran a app.exe built from another worktree and reported a false
"acceptance red" (R0422). Builders started by an earlier drive kept running after that drive was killed.

- acquire(): .overhaul/drive.lock, created exclusively, holds {"pid", "start", "owner", "since"}. A lock is live only
  while that pid runs with that start time (the live process table, so a reused pid does not count); a dead holder's
  lock is taken over. A second drive or supervise exits at once with Held naming the running pid. The holder sets
  OVERHAUL_DRIVE_LOCK="<pid> <start>" in its environment, so drive.py started by supervise.py (and supervise's own
  `drive.py --reset`) runs under its parent's lock instead of refusing.
- kill_orphans(): leftover processes whose command line names this repo's .overhaul/wt or .overhaul/target dirs, killed
  by pid (taskkill /T on Windows) once the lock is held, so they can only belong to a dead drive.
- Slot markers: .overhaul/target/slot-<k>/.overhaul-slot names the drive (pid start) and the job (fid) that holds the
  slot. A slot whose marker names another live drive is never handed out; a job whose slot marker names another job
  rebuilds before its acceptance runs, and a red whose binary came from another dir or whose slot changed hands during
  the run is a rebuild, never a red.
- Lanes: every CARGO_TARGET_DIR under .overhaul/target is a lane `<kind>-<k>` (kind slot, land or plan: a builder, a
  land, a plan check) handed out by take_lane only, under .overhaul/target/lanes.lock, and marked as above. A lane
  whose marker names another live holder is never handed out; a dead holder's lane is reused. take_lane is the one
  place a target dir is assigned (PB13); fleet-train's cargo_slots only caps concurrent compiles and assigns none.
- Detached jobs: a local builder runs outside drive's kill-on-close job (worker.py's launcher) and has a pid file
  .overhaul/jobs/<id>.json (pid, start, kind, out, rc, started, slot, attempt, model). A new drive re-adopts a live one
  as a running job (Adopted: a Popen-like handle on a pid it did not start) instead of killing it; kill_orphans keeps
  every adopted tree. Only the owner's stop (`drive.py --stop`, Ctrl-C) kills them.
- Code: the holder's record also carries `code`, {module path: content id} of what the running drive loaded
  (record_code, re-taken each cycle). land.py and plan_land.py started under it exit NOT_NOW when a module both
  loaded differs (codewatch.not_now); supervise.py restarts drive when those modules' installed bytes moved.
The process table and kill are module functions (proc_start, processes, parents, kill_pid) so tests swap in a fake
table.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ENV = "OVERHAUL_DRIVE_LOCK"
LOCK = "drive.lock"
MARKER = ".overhaul-slot"
NOT_NOW = 3  # exit code: not now, the caller retries later (a stale-code land, a busy desk lease)
LANES_LOCK = "lanes.lock"  # .overhaul/target/lanes.lock: held only while a lane is picked and marked
LANE_KINDS = ("slot", "land", "plan")  # a builder's, a land's and a plan check's CARGO_TARGET_DIR
LANE_SPAN = 64  # free lanes looked at past the busy ones
REQUESTS = "requests"  # live re-plan's .overhaul/requests/reset-<id> (branch live-replan), when drive.py has it


class Held(Exception):
    """Another live drive or supervise holds this repo's drive lock."""


# ---- the live process table ------------------------------------------------------------------------------------------

def _start_nt(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "" if ctypes.get_last_error() == 5 else None  # access denied: it runs, start unknown
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return ""
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        k32.CloseHandle(h)


def proc_start(pid: int) -> str | None:
    """pid's start time as a string ('' when it runs but the start cannot be read), None when it is not running."""
    if pid <= 0:
        return None
    if os.name == "nt":
        return _start_nt(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _ppids_nt() -> dict[int, int] | None:
    """pid -> parent pid of every process from one Toolhelp snapshot; None when it cannot be taken. psutil's ppid()
    takes a whole-system snapshot per process on Windows: 16 s of every drive start with 575 processes running."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("ppid", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
                    ("exe", ctypes.c_wchar * 260)]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return None
    out, e = {}, Entry()
    e.dwSize = ctypes.sizeof(Entry)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.pid] = e.ppid
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def process_table() -> list[tuple[int, int, str]]:
    """(pid, parent pid, command line) of every running process, in one read: psutil when installed (parent pids from
    one snapshot on Windows), else CIM (Windows) or /proc. [] when the table cannot be read."""
    try:
        import psutil
        ppids = _ppids_nt() if os.name == "nt" else None
        out = []
        for p in psutil.process_iter(["pid", "cmdline"] if ppids is not None else ["pid", "ppid", "cmdline"]):
            ppid = ppids.get(p.info["pid"]) if ppids is not None else p.info.get("ppid")
            out.append((p.info["pid"], ppid or 0, " ".join(p.info.get("cmdline") or [])))
        return out
    except ImportError:
        pass
    if os.name == "nt":
        ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
              "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120, check=False,
                           creationflags=0x08000000)  # CREATE_NO_WINDOW
        try:
            rows = json.loads(r.stdout or "[]")
        except ValueError:
            return []
        rows = rows if isinstance(rows, list) else [rows]
        return [(int(x["ProcessId"]), int(x.get("ParentProcessId") or 0), x.get("CommandLine") or "") for x in rows]
    out = []
    for d in Path("/proc").glob("[0-9]*"):
        try:
            ppid = int((d / "stat").read_text().rsplit(")", 1)[1].split()[1])
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            out.append((int(d.name), ppid, cmd))
        except (OSError, IndexError, ValueError):
            pass
    return out


def processes() -> list[tuple[int, str]]:
    """(pid, command line) of every running process."""
    return [(pid, cmd) for pid, _, cmd in process_table()]


def parents() -> dict[int, int]:
    """pid -> parent pid of every running process."""
    return {pid: ppid for pid, ppid, _ in process_table()}


def descendants(roots: set[int], table: dict[int, int] | None = None) -> set[int]:
    """roots and every process under them (by parent pid)."""
    if not roots:
        return set()
    table = parents() if table is None else table
    kids: dict[int, list[int]] = {}
    for pid, ppid in table.items():
        kids.setdefault(ppid, []).append(pid)
    seen, todo = set(), list(roots)
    while todo:
        pid = todo.pop()
        if pid not in seen:
            seen.add(pid)
            todo += kids.get(pid, [])
    return seen


def kill_pid(pid: int, tree: bool = True) -> bool:
    """Kill pid and (tree) its children, by pid, never by name."""
    if os.name == "nt":
        return subprocess.run(["taskkill", "/PID", str(pid), *(["/T"] if tree else []), "/F"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0
    try:
        os.kill(pid, 9)
        return True
    except OSError:
        return False


def me() -> str:
    """This process as '<pid> <start>'."""
    return f"{os.getpid()} {proc_start(os.getpid()) or ''}".strip()


def live(pid: int, start: str) -> bool:
    """pid runs and, when both start times are known, it is the same process that took the lock."""
    now = proc_start(pid)
    return now is not None and (not start or not now or now == start)


# ---- the drive lock -------------------------------------------------------------------------------------------------

def lock_path(repo: Path) -> Path:
    return Path(repo) / ".overhaul" / LOCK


def holder(repo: Path) -> dict | None:
    """The live holder's record, or None when the lock is free or its holder is gone."""
    return path_holder(lock_path(repo))


def path_holder(path: Path) -> dict | None:
    """The live holder's record of the lock file `path`, or None when it is free or its holder is gone."""
    try:
        rec = json.loads(Path(path).read_text(encoding="utf-8"))
        pid, start = int(rec["pid"]), str(rec.get("start") or "")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return rec if live(pid, start) else None


def inherited(repo: Path) -> dict | None:
    """The holder's record when this process runs under it (started by it, OVERHAUL_DRIVE_LOCK names it)."""
    rec = holder(repo)
    mine = os.environ.get(ENV, "").split()
    if rec and mine and mine[0] == str(rec["pid"]) and (len(mine) < 2 or mine[1] == str(rec.get("start") or "")):
        return rec
    return None


def describe(rec: dict) -> str:
    return f"{rec.get('owner', '?')} pid {rec.get('pid')} (since {rec.get('since', '?')})"


def _take_stale(path: Path, seen: str) -> None:
    """Move a dead holder's lock aside; restore it if another process replaced it after we read it."""
    aside = path.with_name(f"{path.name}.stale-{os.getpid()}")
    try:
        os.replace(path, aside)
    except OSError:
        return
    try:
        if aside.read_text(encoding="utf-8") != seen:  # a live taker won the race: give its lock back
            os.rename(aside, path)
            return
    except OSError:
        pass
    aside.unlink(missing_ok=True)


def acquire(repo: Path, owner: str) -> str:
    """Take the drive lock, or run under the holder that started this process. Returns 'taken' or 'inherited';
    raises Held when another live drive or supervise holds it."""
    if inherited(repo):
        return "inherited"
    rec = take(lock_path(repo), owner, why="one drive per repo")
    os.environ[ENV] = f"{rec['pid']} {rec['start']}".strip()
    return "taken"


def take(path: Path, owner: str, why: str = "") -> dict:
    """Create the lock file `path` exclusively for this process, taking over a dead holder's; returns the record
    written. Raises Held at once while a live process holds it (callers that wait retry). The one exclusive-file lock
    of this skill and fleet-train's desk lease."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(20):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError):  # Windows: a holder's unlink may still be pending
            try:
                seen = path.read_text(encoding="utf-8")
            except OSError:
                time.sleep(0.05)
                continue
            rec = path_holder(path)
            if rec:
                raise Held(f"{path.as_posix()} is held by {describe(rec)}" + (f": {why}" if why else ""))
            if not seen.strip():  # being written by a taker right now
                time.sleep(0.05)
                continue
            _take_stale(path, seen)
            continue
        rec = {"pid": os.getpid(), "start": proc_start(os.getpid()) or "", "owner": owner,
               "since": datetime.now().isoformat(timespec="seconds")}
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec))
        return rec
    raise Held(f"{path.as_posix()}: could not take the lock")


def drop(path: Path) -> bool:
    """Remove the lock file `path` if this process holds it; True when it did."""
    try:
        if int(json.loads(Path(path).read_text(encoding="utf-8"))["pid"]) == os.getpid():
            Path(path).unlink()
            return True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return False


def release(repo: Path) -> None:
    """Remove the lock if this process holds it."""
    if drop(lock_path(repo)):
        os.environ.pop(ENV, None)


def record_code(repo: Path, code: dict) -> bool:
    """Write `code` ({path: content id}) into the live holder's record, held by this process or the one that started
    it; False when there is no holder or the write lost a race (the next cycle writes again)."""
    path = lock_path(repo)
    rec = holder(repo)
    if not rec or (rec["pid"] != os.getpid() and not inherited(repo)):
        return False
    rec = {**rec, "code": {Path(p).as_posix(): cid for p, cid in code.items()}}
    tmp = path.with_name(f"{path.name}.code-{os.getpid()}")
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    try:
        os.replace(tmp, path)
        return True
    except OSError:  # Windows: a reader has the lock file open
        tmp.unlink(missing_ok=True)
        return False


def holder_code(rec: dict | None) -> dict[Path, str]:
    """The `code` a holder's record carries, {path: content id}; {} when it has none."""
    code = (rec or {}).get("code")
    return {Path(p): str(cid) for p, cid in code.items()} if isinstance(code, dict) else {}


def refuse_admin(repo: Path, flag: str, live_replan: bool) -> str:
    """The error for --reset/--mark-proven/--repolish while another drive holds the lock."""
    rec = holder(repo)
    how = (f"write {(Path(repo) / '.overhaul' / REQUESTS).as_posix()}/reset-<id> and the running drive applies it "
           "at its next cycle (live re-plan)" if live_replan and flag == "--reset" else
           f"stop it (pid {rec['pid'] if rec else '?'}, which also stops its builders), then run {flag} again")
    return f"{flag} refused: {describe(rec) if rec else 'another drive'} holds {lock_path(repo).as_posix()}; {how}"


# ---- orphans --------------------------------------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"/+", "/", text.replace("\\", "/")).lower()


def orphan_pattern(repo: Path) -> re.Pattern:
    root = _norm(str(Path(repo).resolve())).rstrip("/") + "/.overhaul/"
    return re.compile(re.escape(root) + r"(?:wt|target)(?![\w.-])")


def kill_orphans(repo: Path, log=lambda pid, cmd: None, adopted: set[int] | None = None) -> list[int]:
    """Kill leftover processes whose command line names this repo's .overhaul/wt or .overhaul/target, except this
    process, the lock holder and the trees of adopted jobs (pids this drive re-adopted from .overhaul/jobs). Call only
    while holding the lock: every other such process then belongs to a dead drive."""
    pat = orphan_pattern(repo)
    rec = holder(repo) or {}
    keep = {os.getpid(), os.getppid(), int(rec.get("pid") or 0)} | descendants(set(adopted or ()))
    killed = []
    for pid, cmd in processes():
        if pid in keep or not cmd or not pat.search(_norm(cmd)):
            continue
        if kill_pid(pid):
            killed.append(pid)
            log(pid, cmd)
    return killed


# ---- slot target dirs -----------------------------------------------------------------------------------------------

def read_marker(slot_dir: Path) -> dict:
    try:
        rec = json.loads((Path(slot_dir) / MARKER).read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def held_by_other(slot_dir: Path, drive_id: str) -> bool:
    """The slot's marker names another drive that still runs."""
    rec = read_marker(slot_dir)
    other = str(rec.get("drive") or "")
    if not other or other == drive_id:
        return False
    parts = other.split()
    return live(int(parts[0]), parts[1] if len(parts) > 1 else "")


def claim(slot_dir: Path, drive_id: str, fid: str) -> None:
    Path(slot_dir).mkdir(parents=True, exist_ok=True)
    tmp = Path(slot_dir) / f"{MARKER}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps({"drive": drive_id, "fid": fid,
                               "since": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    os.replace(tmp, Path(slot_dir) / MARKER)


def owns(slot_dir: Path, drive_id: str, fid: str) -> bool:
    rec = read_marker(slot_dir)
    return rec.get("drive") == drive_id and rec.get("fid") == fid


@dataclass(frozen=True)
class Lane:
    """A job's own CARGO_TARGET_DIR: `<target>/<kind>-<k>`, marked for (holder, job) unless the holder is unnamed.
    `waited_s` is the time spent waiting for lanes.lock (PB0 reads the lane wait from it).

    tags: lane, target dir, cargo, build, slot, compile, worker, concurrency, lock, marker
    """
    kind: str
    k: int
    dir: Path
    waited_s: float = 0.0

    def env(self) -> dict[str, str]:
        """The environment entry that puts every cargo command of the job in this lane.

        tags: lane, env, environment, cargo, target dir, build, compile, variable
        """
        return {"CARGO_TARGET_DIR": str(self.dir)}


def lane_dir(target: Path, kind: str, k: int) -> Path:
    """The one name of lane k of `kind` under `target` (.overhaul/target).

    tags: lane, target dir, path, name, slot, land, plan, cargo, build
    """
    if kind not in LANE_KINDS:
        raise ValueError(f"lane kind {kind!r}: not one of {', '.join(LANE_KINDS)}")
    return Path(target) / f"{kind}-{int(k)}"


def take_lane(target: Path, kind: str, holder: str, job: str, busy: frozenset[int] | set[int] = frozenset(),
              prefer: int | None = None, wait: float = 30.0) -> Lane:
    """Hand `job` of `holder` ('<pid> <start>', me() or a drive's id) a lane of `kind`: `prefer` while it is not in
    `busy` (the holder's own running jobs' lanes) and no other live holder marks it, else the lowest such k. The pick
    and the marker are made under lanes.lock, so two processes never take one lane; a lane this job already marks is
    returned without the lock. An unnamed holder ('') picks without marking. Raises Held past `wait` seconds or with
    no free lane.

    tags: lane, assign, claim, target dir, slot, cargo, build, compile, concurrency, lock, marker, pick
    """
    target = Path(target)

    def free(i: int) -> bool:
        return i not in busy and not held_by_other(lane_dir(target, kind, i), holder)
    if prefer is not None and holder and free(prefer) and owns(lane_dir(target, kind, prefer), holder, job):
        return Lane(kind, prefer, lane_dir(target, kind, prefer))
    lock, t0 = target / LANES_LOCK, time.monotonic()
    while True:
        try:
            take(lock, f"lane {kind} for {job}", why="one pick of a lane at a time")
            break
        except Held:
            if time.monotonic() - t0 > wait:
                raise
            time.sleep(0.05)
    waited = time.monotonic() - t0
    try:
        k = prefer if prefer is not None and free(prefer) else next(
            (i for i in range(len(busy) + LANE_SPAN) if free(i)), None)
        if k is None:
            raise Held(f"no free {kind} lane under {target.as_posix()} ({len(busy)} busy)")
        if holder and not owns(lane_dir(target, kind, k), holder, job):
            claim(lane_dir(target, kind, k), holder, job)
        return Lane(kind, k, lane_dir(target, kind, k), round(waited, 3))
    finally:
        drop(lock)


def check_slots(slots: dict, target: Path, drive_id: str) -> tuple[dict[str, int], list[str]]:
    """The persisted fid -> k map, checked at start: one fid per slot, and no slot another live drive holds.
    Returns (kept, dropped notes).

    tags: slot, lane, check, restore, persist, start, drive, marker, target dir
    """
    kept: dict[str, int] = {}
    notes = []
    for fid, k in (slots or {}).items():
        try:
            k = int(k)
        except (TypeError, ValueError):
            notes.append(f"{fid}: bad slot {k!r}")
            continue
        if k in kept.values():
            notes.append(f"{fid}: slot-{k} already given to another job")
        elif held_by_other(lane_dir(target, "slot", k), drive_id):
            other = read_marker(lane_dir(target, "slot", k)).get("drive")
            notes.append(f"{fid}: slot-{k} is held by live drive {other}")
        else:
            kept[str(fid)] = k
    return kept, notes


BIN_RUN = re.compile(r"^\s*Running (?:unittests )?\S+ \(([^)]+)\)", re.M)


def foreign_binaries(output: str, slot_dir: Path, wt: Path) -> list[str]:
    """Test binaries the output says ran from outside this job's slot target dir (and outside its worktree)."""
    roots = [_norm(str(Path(slot_dir).resolve())), _norm(str(Path(wt).resolve()))]
    bad = []
    for path in BIN_RUN.findall(output or ""):
        p = _norm(path.strip())
        if (os.path.isabs(path.strip()) or re.match(r"^[a-z]:/", p)) and not any(p.startswith(r) for r in roots):
            bad.append(path.strip())
    return bad


# ---- detached jobs ----------------------------------------------------------------------------------------------------

JOBS = "jobs"  # .overhaul/jobs/<id>.json: a detached builder's pid file


def jobs_dir(ov: Path) -> Path:
    return Path(ov) / JOBS


def write_job(ov: Path, fid: str, rec: dict) -> None:
    d = jobs_dir(ov)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{fid}.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    os.replace(tmp, d / f"{fid}.json")


def read_jobs(ov: Path) -> dict[str, dict]:
    """fid -> pid file record of every detached job a drive left."""
    out = {}
    for path in sorted(jobs_dir(ov).glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = None
        if isinstance(rec, dict) and str(rec.get("pid", "")).isdigit():
            out[path.stem] = rec
        else:
            path.unlink(missing_ok=True)
    return out


def drop_job(ov: Path, fid: str) -> None:
    (jobs_dir(ov) / f"{fid}.json").unlink(missing_ok=True)


def job_live(rec: dict) -> bool:
    return live(int(rec.get("pid") or 0), str(rec.get("start") or ""))


class Adopted:
    """A Popen-like handle on a detached job's pid that this drive did not start: poll() is None while it runs; at
    its end returncode is what the launcher wrote to rec['rc'] (-1 when it was killed before writing one)."""

    def __init__(self, rec: dict):
        self.pid = int(rec["pid"])
        self.start = str(rec.get("start") or "")
        self.rc_path = Path(rec["rc"]) if rec.get("rc") else None
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is None and not live(self.pid, self.start):
            self.returncode = -1
            try:
                self.returncode = int(self.rc_path.read_text(encoding="utf-8").strip()) if self.rc_path else -1
            except (OSError, ValueError):
                pass
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        end = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if end is not None and time.monotonic() > end:
                raise subprocess.TimeoutExpired(f"pid {self.pid}", timeout)
            time.sleep(0.1)
        return self.returncode

    def kill(self) -> None:
        kill_pid(self.pid)
