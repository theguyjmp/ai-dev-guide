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
- Detached jobs: a local builder runs outside drive's kill-on-close job (worker.py's launcher) and has a pid file
  .overhaul/jobs/<id>.json (pid, start, kind, out, rc, started, slot, attempt, model). A new drive re-adopts a live one
  as a running job (Adopted: a Popen-like handle on a pid it did not start) instead of killing it; kill_orphans keeps
  every adopted tree. Only the owner's stop (`drive.py --stop`, Ctrl-C) kills them.
- Other locks: take/drop/path_holder are the one exclusive-file lock of both skills and the harness (land's .overhaul/lock
  and plan_land.lock, fleet-train's and the harness's state/<name>.lock): a wait loop with on_wait notes, a stale age
  (a live holder older than it is hung and taken over), a probe interval and beat. While older readers still run, a
  lock written with a `Legacy` format keeps its old text; path_holder reads the JSON record and all three old formats.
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
import threading
import time
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable

ENV = "OVERHAUL_DRIVE_LOCK"
LOCK = "drive.lock"
MARKER = ".overhaul-slot"
NOT_NOW = 3  # exit code: not now, the caller retries later (a stale-code land, a busy desk lease)
REQUESTS = "requests"  # live re-plan's .overhaul/requests/reset-<id> (branch live-replan), when drive.py has it


class Held(Exception):
    """Another live drive or supervise holds this repo's drive lock.

    tags: lock, held, exception, error, drive, supervise, repo, conflict, busy, live holder, refuse, mutual exclusion
    """


# ---- the live process table ------------------------------------------------------------------------------------------

ACCESS_DENIED = 5  # ERROR_ACCESS_DENIED: the pid runs under another user
NO_SUCH_PID = 87  # ERROR_INVALID_PARAMETER: OpenProcess's answer for a pid no process has


def _open_nt(pid: int, access: int) -> tuple[int | None, int]:
    """OpenProcess(access, pid): (handle, 0), or (None, the Windows error) when it fails. The one OpenProcess call of
    this module; tests fail the OS probe here."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(access, False, pid)
    return (h, 0) if h else (None, ctypes.get_last_error())


def _start_nt(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes
    h, err = _open_nt(pid, 0x1000)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None if err == NO_SUCH_PID else ""  # access denied (it runs) or a failed probe: start unknown
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return ""  # a failed probe: no evidence it ended
        if code.value != 259:  # STILL_ACTIVE
            return None  # it has exited
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return ""
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        k32.CloseHandle(h)


def proc_start(pid: int) -> str | None:
    """pid's start time as a string; None only on positive evidence it is not running (no such pid, or it has exited);
    '' when it runs or may run but the start cannot be read (access denied, or the probe itself failed). A lock is
    broken only on that evidence (live).

    tags: process, pid, start time, liveness, probe, running, alive, stale lock, windows, proc stat, detect, identity
    """
    if pid <= 0:
        return None
    if os.name == "nt":
        return _start_nt(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except OSError:  # PermissionError (another user's process) or a failed probe: it may run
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
    one snapshot on Windows), else CIM (Windows) or /proc. [] when the table cannot be read.

    tags: process, list, table, pid, parent pid, command line, snapshot, psutil, cim, proc, enumerate, windows, posix
    """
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
    """(pid, command line) of every running process.

    tags: process, list, pid, command line, running, enumerate, snapshot, table, ps, find, inspect
    """
    return [(pid, cmd) for pid, _, cmd in process_table()]


def parents() -> dict[int, int]:
    """pid -> parent pid of every running process.

    tags: process, parent pid, ppid, map, tree, pid, lookup, snapshot, hierarchy, running
    """
    return {pid: ppid for pid, ppid, _ in process_table()}


def descendants(roots: set[int], table: dict[int, int] | None = None) -> set[int]:
    """roots and every process under them (by parent pid).

    tags: process tree, children, descendants, parent pid, roots, walk, traverse, pid set, subtree, collect
    """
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


TREE_PASSES = 50  # a hang guard on kill_pid's walk; a process tree deeper than this is not one drive starts


def kill_pid(pid: int, tree: bool = True) -> bool:
    """Kill pid and (tree) every process under it, by pid, never by name: the one process-tree killer. True when pid ran
    and has ended. Windows: `taskkill /T` walked the tree once, so a child the process started during the walk outlived
    it (test_drive TestBudgets: a worker killed inside its child's Popen left the child running). Here each pass kills,
    parents first, and waits until each kill has ended before one snapshot finds the next generation; the walk ends when
    a pass finds no live process under the killed ones (a dead process starts nothing). A process counts as a child only
    while its start time is not before its parent's, so a reused pid is never taken for one.
    POSIX: a pid that leads its own process group (spawn's start_new_session) takes its whole group.

    tags: kill, process, tree, pid, terminate, taskkill, stop, child, descendants, process group, windows, posix, reuse
    """
    if os.name != "nt":
        return _kill_posix(pid, tree)
    start = proc_start(pid)
    if start is None:
        return False
    family, dead = {pid: start}, set()
    for _ in range(TREE_PASSES):
        killed = [p for p, s in family.items() if p not in dead and _terminate_nt(p, s)]
        dead.update(family)
        found = _children_nt(family, _ppids_nt() or {}) if tree else {}
        if not killed and not found:
            break
        family.update(found)
    return proc_start(pid) != start  # the root ended


def kill_tree(proc) -> None:
    """Kill a process this drive started (a Popen, or an Adopted job) and its whole tree (kill_pid), then reap it.

    tags: kill, process, tree, popen, job, terminate, reap, children, stop, adopted, cleanup
    """
    if proc.poll() is None:
        kill_pid(proc.pid)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=15)


def _kill_posix(pid: int, tree: bool) -> bool:
    import signal
    try:
        if tree and os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
        return True
    except OSError:
        return False


def _children_nt(family: dict[int, str], table: dict[int, int]) -> dict[int, str]:
    """{pid: start} of the live processes table names under a family member and not in it yet."""
    out = {}
    for pid, ppid in table.items():
        if ppid in family and pid not in family and pid != ppid:
            start, parent = proc_start(pid), family[ppid]
            if start is not None and not (start and parent and int(start) < int(parent)):
                out[pid] = start
    return out


def _terminate_nt(pid: int, start: str) -> bool:
    """Terminate pid if it still runs with that start time and wait (at most 10 s) until it has ended; True when it
    was killed. Access denied: taskkill, as before."""
    import ctypes
    from ctypes import wintypes
    h, err = _open_nt(pid, 0x1 | 0x1000 | 0x100000)  # TERMINATE, QUERY_LIMITED_INFORMATION, SYNCHRONIZE
    if not h:
        if err != ACCESS_DENIED:
            return False  # gone, or it cannot be opened: not killed
        return subprocess.run(["taskkill", "/PID", str(pid), "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, check=False).returncode == 0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        if proc_start(pid) != start or not k32.TerminateProcess(h, 1):  # the handle pins pid: no reuse past here
            return False
        k32.WaitForSingleObject(h, 10_000)
        return True
    finally:
        k32.CloseHandle(h)


def me() -> str:
    """This process as '<pid> <start>'.

    tags: process, identity, pid, start time, self, current, owner, lock, stamp, id
    """
    return f"{os.getpid()} {proc_start(os.getpid()) or ''}".strip()


def live(pid: int, start: str) -> bool:
    """pid runs and, when both start times are known, it is the same process that took the lock.

    tags: process, alive, running, pid, start time, liveness, same process, check, lock, holder, pid reuse
    """
    now = proc_start(pid)
    return now is not None and (not start or not now or now == start)


PYTHON = re.compile(r"(?:py|pythonw?)(?:\d+(?:\.\d+)*)?(?:\.exe)?", re.I)
_TOKEN = re.compile(r'"([^"]*)"|(\S+)')


def start_epoch(start: str) -> float | None:
    """A proc_start value as epoch seconds; None when it cannot be read.

    tags: start time, epoch, seconds, parse, convert, process, timestamp, pid, time, unix
    """
    try:
        if os.name == "nt":
            return int(start) / 1e7 - 11644473600  # FILETIME: 100 ns since 1601
        boot = next(float(x.split()[1]) for x in Path("/proc/stat").read_text().splitlines() if x.startswith("btime"))
        return boot + int(start) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, StopIteration, AttributeError):
        return None


def procs(names: Iterable[str], before: float) -> list[tuple[int, str]]:
    """(pid, command line) of each live Python process running a script named in `names` (by file name, with any path
    or none: a host loop may run `py -3 -u <script> N` after a cd) that started before `before` (epoch s): code
    from before an install stamp, still running. One process_table read; a start it cannot read counts as before.

    tags: process, python, script, stale code, started before, install stamp, find, running, command line, scan, old
    """
    want, out = {n.lower() for n in names}, []
    for pid, _, cmd in process_table():
        toks = [re.split(r"[\\/]", a or b)[-1].lower() for a, b in _TOKEN.findall(cmd or "")]
        if not toks or not PYTHON.fullmatch(toks[0]) or not want & set(toks[1:]):
            continue
        start = proc_start(pid)
        when = start_epoch(start) if start else None
        if start is not None and (when is None or when < before):
            out.append((pid, cmd))
    return out


# ---- the drive lock -------------------------------------------------------------------------------------------------

def lock_path(repo: Path) -> Path:
    """Returns the drive lock file path under a repo.

    tags: lock, path, file, repo, overhaul, location, drive lock, resolve
    """
    return Path(repo) / ".overhaul" / LOCK


def holder(repo: Path) -> dict | None:
    """The live holder's record, or None when the lock is free or its holder is gone.

    tags: lock, holder, owner, live, record, query, free, drive, who holds, read, repo
    """
    return path_holder(lock_path(repo))


class Legacy(Enum):
    """A lock's old text format, still written while a reader from before the JSON record runs (PB9a-r); None: JSON.

    tags: lock, legacy, format, enum, text, compatibility, record, json, old, reader, migration
    """
    LAND = "land"  # "<owner> pid N since <iso>": land.py's .overhaul/lock and plan_land.lock
    FLEET = "fleet"  # "N": fleet-train's state/<name>.lock
    HARNESS = "harness"  # "N start" (me()): a harness's state/<name>.lock


PROBE_SECS = 5.0  # a waiter asks the process table about one holder at most this often
UNWRITTEN_S = 60.0  # an empty or unreadable lock younger than this is a taker mid-write (no stale age given)
NOTE_SECS = 60.0  # take calls on_wait at most this often
POLL_SECS = 0.2
_LAND_TEXT = re.compile(r"(?P<owner>.*?) ?\bpid (?P<pid>\d+)\b(?:.*? since (?P<since>.*))?.*", re.S)  # any "pid N", as land
_PID_TEXT = re.compile(r"(?P<pid>\d+)(?: (?P<start>\d*))?")


def parse(text: str) -> dict | None:
    """The record a lock file's text holds ({"pid": int, "start", "owner", "since"}), from the JSON record or any of
    the three Legacy formats; None when it holds none (empty, or being written).

    tags: parse, lock, record, json, legacy, text, pid, owner, read, decode, format, holder
    """
    try:
        rec = json.loads(text)
    except ValueError:
        rec = None
    if isinstance(rec, dict):
        try:
            return {**rec, "pid": int(rec["pid"]), "start": str(rec.get("start") or "")}
        except (KeyError, TypeError, ValueError):
            return None
    m = _LAND_TEXT.fullmatch(text.strip()) or _PID_TEXT.fullmatch(text.strip())
    if not m:
        return None
    got = m.groupdict()
    return {"pid": int(got["pid"]), "start": got.get("start") or "", "owner": got.get("owner") or "?",
            "since": got.get("since") or ""}


def render(rec: dict, legacy: Legacy | None) -> str:
    """The text take writes for rec: the JSON record, or the lock's old format.

    tags: render, lock, record, json, legacy, text, write, serialize, format, encode, holder
    """
    if legacy is Legacy.LAND:
        return f"{rec['owner']} pid {rec['pid']} since {rec['since']}\n"
    if legacy is Legacy.FLEET:
        return str(rec["pid"])
    if legacy is Legacy.HARNESS:
        return f"{rec['pid']} {rec['start']}".strip()
    return json.dumps(rec)


def _seen(path: Path) -> tuple[str, float] | None:
    """(text, age in s) of the lock file; None when it is gone or cannot be read this moment."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace"), time.time() - Path(path).stat().st_mtime
    except OSError:
        return None


def path_holder(path: Path) -> dict | None:
    """The live holder's record of the lock file `path`, or None when it is free or its holder is gone.

    tags: lock, holder, file, path, live, record, owner, free, dead, query
    """
    seen = _seen(path)
    rec = parse(seen[0]) if seen else None
    return rec if rec and live(rec["pid"], rec["start"]) else None


def who(path: Path) -> str:
    """The live holder of `path` for a message, '?' when there is none.

    tags: lock, holder, message, owner, describe, who, live, path, text, display
    """
    rec = path_holder(path)
    return describe(rec) if rec else "?"


def breakable(path: Path, stale: float | None = None) -> bool:
    """The lock file `path` exists and holds nothing: its holder is gone, it stayed unwritten (UNWRITTEN_S, or `stale`
    when given), or it is older than `stale` s (a hung holder; beat keeps a working one young).

    tags: lock, stale, break, takeover, hung, unwritten, age, expired, dead holder, mtime, check
    """
    seen = _seen(path)
    if not seen:
        return False
    rec = parse(seen[0])
    return age_over(seen[1], stale, rec) or (rec is not None and not live(rec["pid"], rec["start"]))


def beat(path: Path) -> None:
    """The holder of `path` is making progress: the lock's mtime says when it last did (the stale age reads it).

    tags: lock, heartbeat, mtime, touch, progress, alive, stale, keepalive, holder, refresh
    """
    try:
        os.utime(path)
    except FileNotFoundError:
        pass


def inherited(repo: Path) -> dict | None:
    """The holder's record when this process runs under it (started by it, OVERHAUL_DRIVE_LOCK names it).

    tags: lock, inherit, child process, holder, environment, started by, drive, record, nested, parent
    """
    rec = holder(repo)
    mine = os.environ.get(ENV, "").split()
    if rec and mine and mine[0] == str(rec["pid"]) and (len(mine) < 2 or mine[1] == str(rec.get("start") or "")):
        return rec
    return None


def describe(rec: dict) -> str:
    """Formats a lock record as owner, pid and start date text.

    tags: lock, holder, describe, text, owner, pid, since, format, message, display
    """
    return f"{rec.get('owner', '?')} pid {rec.get('pid')}" + (f" (since {rec['since']})" if rec.get("since") else "")


def _take_stale(path: Path, seen: str) -> bool:
    """Move a dead holder's lock aside; restore it if another process replaced it after we read it. True when gone."""
    aside = path.with_name(f"{path.name}.stale-{os.getpid()}-{threading.get_ident()}")
    try:
        os.replace(path, aside)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if aside.read_text(encoding="utf-8") != seen:  # a live taker won the race: give its lock back
            os.rename(aside, path)
            return False
    except OSError:
        pass
    aside.unlink(missing_ok=True)
    return True


def acquire(repo: Path, owner: str) -> str:
    """Take the drive lock, or run under the holder that started this process. Returns 'taken' or 'inherited';
    raises Held when another live drive or supervise holds it.

    tags: lock, acquire, take, drive, inherit, repo, held, exclusive, owner, taken, start
    """
    if inherited(repo):
        return "inherited"
    rec = take(lock_path(repo), owner, why="one drive per repo")
    os.environ[ENV] = f"{rec['pid']} {rec['start']}".strip()
    return "taken"


def take(path: Path, owner: str, why: str = "", wait: float = 0.0, stale: float | None = None,
         on_wait: Callable[[dict], object] | None = None, legacy: Legacy | None = None) -> dict:
    """Create the lock file `path` exclusively for this process and return the record written (in `legacy`'s text
    when given). A free, dead or (`stale`) hung holder's lock is taken over; a live holder is waited for up to `wait`
    s, its liveness probed at most once per PROBE_SECS, on_wait(holder record) called every NOTE_SECS. Raises Held
    when it is still held at the end. The one exclusive-file lock of both skills, fleet-train's desk lease and the
    harness.

    tags: lock, take, exclusive, file, create, wait, stale, takeover, probe, timeout, holder, lease, mutex, atomic
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    end, noted, probe, blips = time.monotonic() + max(wait, 0.0), None, ("", 0.0, False), 0
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError):  # Windows: a holder's unlink may still be pending
            seen = _seen(path)
            if seen is None and blips < 20:  # gone or unreadable this moment: not a holder
                blips += 1
                time.sleep(0.05)
                continue
            rec = parse(seen[0]) if seen else None
            if rec and (seen[0] != probe[0] or time.monotonic() - probe[1] >= PROBE_SECS):
                probe = (seen[0], time.monotonic(), live(rec["pid"], rec["start"]))
            if seen and (age_over(seen[1], stale, rec) or (rec is not None and not probe[2])):
                if _take_stale(path, seen[0]):
                    continue  # else it could not be moved this moment: wait as for a holder, never spin
            if time.monotonic() >= end:
                held = describe(rec) if rec else "a taker mid-write"
                raise Held(f"{path.as_posix()} is held by {held}" + (f": {why}" if why else ""))
            if on_wait and (noted is None or time.monotonic() - noted >= NOTE_SECS):
                noted = time.monotonic()
                on_wait(rec or {})
            time.sleep(POLL_SECS)
            continue
        rec = {"pid": os.getpid(), "start": proc_start(os.getpid()) or "", "owner": owner,
               "since": datetime.now().isoformat(timespec="seconds")}
        try:
            try:
                os.write(fd, render(rec, legacy).encode("utf-8"))
            finally:
                os.close(fd)
        except BaseException:  # an empty lock reads as a young holder: a taker that cannot name itself holds nothing
            path.unlink(missing_ok=True)
            raise
        return rec


def try_take(path: Path, owner: str, **how) -> dict | None:
    """take(path, owner, **how), or None when a live holder keeps it (Held).

    tags: lock, take, try, nonblocking, none, held, holder, exclusive, attempt, lease
    """
    try:
        return take(path, owner, **how)
    except Held:
        return None


def age_over(age: float, stale: float | None, rec: dict | None) -> bool:
    """A lock this old is taken over: past `stale` (hung), or unwritten past UNWRITTEN_S when no stale age is set.

    tags: lock, age, stale, expired, hung, unwritten, takeover, threshold, mtime, check
    """
    return age > stale if stale is not None else rec is None and age > UNWRITTEN_S


def drop(path: Path, tries: int = 100) -> bool:
    """Remove the lock file `path` if this process holds it (any format); True when it did. A reader holding the file
    open makes Windows refuse the remove, so it retries, and raises once `tries` are spent.

    tags: lock, release, remove, delete, unlink, retry, windows, holder, file, drop
    """
    for n in range(tries):
        seen = _seen(path)
        if seen is None and Path(path).exists() and n < tries - 1:  # unreadable this moment, not gone: read again
            time.sleep(0.05)
            continue
        rec = parse(seen[0]) if seen else None
        if rec is None or rec["pid"] != os.getpid():
            return False
        try:
            Path(path).unlink()
            return True
        except FileNotFoundError:
            return False
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(0.05)
    return False


def release(repo: Path) -> None:
    """Remove the lock if this process holds it.

    tags: lock, release, remove, drive, repo, holder, unlock, drop, free, cleanup
    """
    if drop(lock_path(repo)):
        os.environ.pop(ENV, None)


def record_code(repo: Path, code: dict) -> bool:
    """Write `code` ({path: content id}) into the live holder's record, held by this process or the one that started
    it; False when there is no holder or the write lost a race (the next cycle writes again).

    tags: lock, record, code, content id, write, holder, hash, path map, update, race, stamp
    """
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
    """The `code` a holder's record carries, {path: content id}; {} when it has none.

    tags: lock, code, content id, holder, record, path map, read, hash, stamp, query
    """
    code = (rec or {}).get("code")
    return {Path(p): str(cid) for p, cid in code.items()} if isinstance(code, dict) else {}


def refuse_admin(repo: Path, flag: str, live_replan: bool) -> str:
    """The error for --reset/--mark-proven/--repolish while another drive holds the lock.

    tags: lock, refuse, admin, error, reset, mark proven, repolish, flag, drive, message, held
    """
    rec = holder(repo)
    how = (f"write {(Path(repo) / '.overhaul' / REQUESTS).as_posix()}/reset-<id> and the running drive applies it "
           "at its next cycle (live re-plan)" if live_replan and flag == "--reset" else
           f"stop it (pid {rec['pid'] if rec else '?'}, which also stops its builders), then run {flag} again")
    return f"{flag} refused: {describe(rec) if rec else 'another drive'} holds {lock_path(repo).as_posix()}; {how}"


# ---- orphans --------------------------------------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"/+", "/", text.replace("\\", "/")).lower()


def orphan_pattern(repo: Path) -> re.Pattern:
    """Builds a regex matching command lines inside a repo's worktree or target dirs.

    tags: orphan, pattern, regex, worktree, target, command line, repo, overhaul, match, path, compile
    """
    root = _norm(str(Path(repo).resolve())).rstrip("/") + "/.overhaul/"
    return re.compile(re.escape(root) + r"(?:wt|target)(?![\w.-])")


def kill_orphans(repo: Path, log=lambda pid, cmd: None, adopted: set[int] | None = None) -> list[int]:
    """Kill leftover processes whose command line names this repo's .overhaul/wt or .overhaul/target, except this
    process, the lock holder and the trees of adopted jobs (pids this drive re-adopted from .overhaul/jobs). Call only
    while holding the lock: every other such process then belongs to a dead drive.

    tags: orphan, kill, leftover, process, worktree, target, cleanup, dead drive, adopted, lock, repo, command line
    """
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
    """Reads a slot directory's marker record, or an empty dict if missing or invalid.

    tags: slot, marker, read, json, drive id, fid, record, claim, parse, file, tolerant
    """
    try:
        rec = json.loads((Path(slot_dir) / MARKER).read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def held_by_other(slot_dir: Path, drive_id: str) -> bool:
    """The slot's marker names another drive that still runs.

    tags: slot, marker, held, other drive, running, check, drive id, live, conflict, ownership
    """
    rec = read_marker(slot_dir)
    other = str(rec.get("drive") or "")
    if not other or other == drive_id:
        return False
    parts = other.split()
    return live(int(parts[0]), parts[1] if len(parts) > 1 else "")


def claim(slot_dir: Path, drive_id: str, fid: str) -> None:
    """Writes the marker that claims a slot directory for a drive and function.

    tags: slot, claim, marker, write, drive id, fid, atomic, replace, ownership, directory, tmp file
    """
    Path(slot_dir).mkdir(parents=True, exist_ok=True)
    tmp = Path(slot_dir) / f"{MARKER}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps({"drive": drive_id, "fid": fid,
                               "since": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    os.replace(tmp, Path(slot_dir) / MARKER)


def owns(slot_dir: Path, drive_id: str, fid: str) -> bool:
    """Tells whether a slot's marker names this drive and function.

    tags: slot, marker, owns, ownership, drive id, fid, check, match, claim, verify
    """
    rec = read_marker(slot_dir)
    return rec.get("drive") == drive_id and rec.get("fid") == fid


def check_slots(slots: dict, target: Path, drive_id: str) -> tuple[dict[str, int], list[str]]:
    """The persisted fid -> k map, checked at start: one fid per slot, and no slot another live drive holds.
    Returns (kept, dropped notes).

    tags: slot, check, validate, fid, drive id, kept, dropped, persisted, conflict, target, startup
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
        elif held_by_other(Path(target) / f"slot-{k}", drive_id):
            notes.append(f"{fid}: slot-{k} is held by live drive {read_marker(Path(target) / f'slot-{k}').get('drive')}")
        else:
            kept[str(fid)] = k
    return kept, notes


BIN_RUN = re.compile(r"^\s*Running (?:unittests )?\S+ \(([^)]+)\)", re.M)


def foreign_binaries(output: str, slot_dir: Path, wt: Path) -> list[str]:
    """Test binaries the output says ran from outside this job's slot target dir (and outside its worktree).

    tags: binary, foreign, test output, slot, target dir, worktree, outside, detect, cargo, contamination, check
    """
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
    """Returns the directory of detached job records.

    tags: jobs, directory, path, overhaul, detached, location, pid file, resolve
    """
    return Path(ov) / JOBS


def write_job(ov: Path, fid: str, rec: dict) -> None:
    """Writes a detached job's record atomically as a JSON file.

    tags: job, write, record, json, atomic, detached, pid file, fid, replace, tmp file
    """
    d = jobs_dir(ov)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{fid}.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    os.replace(tmp, d / f"{fid}.json")


def read_jobs(ov: Path) -> dict[str, dict]:
    """fid -> pid file record of every detached job a drive left.

    tags: job, read, records, detached, pid file, fid, load, adopt, json, map, leftover
    """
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
    """Deletes a detached job's record file.

    tags: job, remove, delete, record, detached, pid file, fid, unlink, cleanup, drop
    """
    (jobs_dir(ov) / f"{fid}.json").unlink(missing_ok=True)


def job_live(rec: dict) -> bool:
    """Tells whether a detached job's process still runs.

    tags: job, live, running, pid, start time, detached, check, alive, record, liveness
    """
    return live(int(rec.get("pid") or 0), str(rec.get("start") or ""))


class Adopted:
    """A Popen-like handle on a detached job's pid that this drive did not start: poll() is None while it runs; at
    its end returncode is what the launcher wrote to rec['rc'] (-1 when it was killed before writing one).

    tags: job, adopted, popen, handle, detached, pid, poll, return code, wait, kill, process, reattach
    """

    def __init__(self, rec: dict):
        self.pid = int(rec["pid"])
        self.start = str(rec.get("start") or "")
        self.rc_path = Path(rec["rc"]) if rec.get("rc") else None
        self.returncode: int | None = None

    def poll(self) -> int | None:
        """Returns the job's exit code, or None while it still runs.

        tags: poll, process, return code, exit, alive, detached, job, adopted, rc file, status
        """
        if self.returncode is None and not live(self.pid, self.start):
            self.returncode = -1
            try:
                self.returncode = int(self.rc_path.read_text(encoding="utf-8").strip()) if self.rc_path else -1
            except (OSError, ValueError):
                pass
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        """Waits for the adopted job to end and returns its exit code.

        tags: wait, process, timeout, poll, exit, return code, block, detached, job, adopted
        """
        end = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if end is not None and time.monotonic() > end:
                raise subprocess.TimeoutExpired(f"pid {self.pid}", timeout)
            time.sleep(0.1)
        return self.returncode

    def kill(self) -> None:
        """Kills the adopted job's process tree.

        tags: kill, process, tree, adopted, job, terminate, pid, stop, detached, handle
        """
        kill_pid(self.pid)
