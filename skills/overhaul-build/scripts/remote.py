"""Remote builder slots: [harness.remote] in overhaul.toml runs build passes on a second machine over ssh.

drive.py fills its max_parallel local slots first, then gives a READY function to a free remote slot. A remote build
is one local process (this file, `remote.py build <job.json>`, spawned like a builder, so drive's timeout kills it):
  1. push the function's start sha to the host repo (refs/remote-builds/<id>) and main (fast-forward only);
  2. ssh to the host and run this same file there as `python -` (the job is prepended, so no remote shell
     quoting): it kills what a dropped session left in its slot, ships the harness scripts the brief's commands
     name, makes the worktree on fn/<id>, writes the brief (laptop paths mapped to host paths), runs the same
     builder command (model, caps) with the slot's CARGO_TARGET_DIR, and commits leftovers;
  3. fetch fn/<id> back into the laptop worktree. Review, the pre-review gate and land then run on the laptop.
The builder's JSON goes to stdout (drive's run file). Exit OFFLINE (75) means the host could not be used: ssh
dropped or the host is down, a git push or fetch failed, or the host has no Claude auth (one line says which). drive
then marks the host offline for offline_min, requeues the function without counting an attempt and kills what the
slot left on the host (`python -` with a kill job: the pid file of the slot, its whole tree).

[harness.remote] keys: host (ssh destination), name (label in events, default host), slots, repo (the host's git
dir the laptop pushes to), git (the laptop's remote name or URL for it, default name), work (host dir for worktrees,
briefs, slot targets and pid files, default <repo>.work), python (default "py -3"), claude (default "claude"),
ssh (command list), env (table), path_prefix (dirs put before PATH), path_map (laptop -> host path prefixes for the
brief), offline_min (default 10), remote_idle_min (default 5), heartbeat_s (default 30), timeout_min (default 45:
drive's deadline for a remote build instead of builder_timeout_min; the host shares its CPUs with heavy tests).

Hosts: each host is one `Host` record (id, kind ssh or cloud, os, lanes, desktops), loaded by `host_of` from
[harness.remote] (one ssh host, lanes = slots), from each [[harness.hosts]] table (its own keys name, host, kind, os,
lanes, desktops and target; the rest are its transport's, the [harness.remote] keys above for ssh) and from a JSON
host list (`hosts_from_json`). `place` puts a job (build, review or gate) on a host that meets its needs. The hub,
where drive runs, is a Host of kind hub (`hub`), never configured. Drive builds on one ssh host (`build_host`) until
PB17c: a second is a HostError whose typed `reason` and `inputs` a refuse trace event names (N60).

Host log and heartbeat: the host program appends its notes and one line per builder event to <work>/logs/<id>.log,
writes <work>/logs/<id>.hb every heartbeat_s and prints a `remote-hb` line on stderr; the builder's events go to stdout
as they come (drive's run file fills live). The laptop wrapper counts any line on the ssh stdout or stderr as life: none
for remote_idle_min means the host hung, so it kills the ssh session and exits OFFLINE (host offline, no attempt). On
any failure it fetches the host log into <runs>/<id>-host.log. A host the watchdog holds offline
(.overhaul/remote/<name>.offline, {"until": epoch, "why": ...}) is refused at once with OFFLINE.
Why (pilot 2026-11-10 05:57-06:10): five remote builds in 13 min timed out with no output and no host-side trace, so the
hang could not be diagnosed; the builder's output came back only after it exited.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

HOST_JOB = None  # the job, in the program host_program sends to the host
HOST_LINE = "HOST_JOB = None  # the job, in the program host_program sends to the host"
OFFLINE = 75  # EX_TEMPFAIL: the host could not be used; not the function's attempt
SSH_DROP = 255  # ssh's own exit code for a connection it could not make or lost
OFFLINE_MIN = 10
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30",
       "-o", "ServerAliveCountMax=4"]
KILL_TIMEOUT_S = 60
AUTH_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
# A builder that could not run on the host's account: no login, an expired token, a spent usage limit.
NO_ACCOUNT = re.compile(r"hit your (?:\w+ )?limit|usage limit|Invalid API key|Please run /login|OAuth token (?:has )?"
                        r"expired|authentication_error|Not logged in|Credit balance is too low", re.I)
SHIP_SKIP = ("tests", "__pycache__")
HB_S = 30.0  # host heartbeat interval
IDLE_MIN = 5.0  # no line from the host for this long: the host hung
TIMEOUT_MIN = 45.0  # [harness.remote] timeout_min: a remote build's deadline (remote-hang-report: rows ran 23-30 min)
HB_TAG = "remote-hb"
LOG_FETCH_S = 60
HOST_LOG = []  # host side: the job's log path, once known
LIMITS_FILE = ".claude/write-limits.json"  # one pass's write limits in a builder worktree (write_guard.py)


# ---- host side: runs on the second machine as `python -`, stdlib only ----------------------------------------------

def say(msg):
    print(f"remote: {msg}", file=sys.stderr, flush=True)
    host_log(f"remote: {msg}")


def host_log(line):
    """Append one timestamped line to the host log (host side; a no-op before the job names it)."""
    if not HOST_LOG:
        return
    try:
        with open(HOST_LOG[0], "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")
    except OSError:
        pass


def event_line(raw):
    """One short log line for a builder stream-json event."""
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        ev = json.loads(text)
    except ValueError:
        return f"builder: {text[:200]}"
    if not isinstance(ev, dict):
        return f"builder: {text[:200]}"
    kind = "/".join(str(ev[k]) for k in ("type", "subtype") if ev.get(k))
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
    tools = [c.get("name", "") for c in msg.get("content") or [] if isinstance(c, dict) and c.get("type") == "tool_use"]
    return f"builder: {kind}" + (f" tools={','.join(tools)}" if tools else "")


def heartbeat(hb_path, every, stats, stop):
    """Host side: every `every` s write the heartbeat file and a `remote-hb` stderr line, until stop is set."""
    while not stop.wait(every):
        line = f"{HB_TAG} {time.strftime('%Y-%m-%dT%H:%M:%S')} events={stats['events']} pid={stats['pid']}"
        try:
            Path(hb_path).write_text(line + "\n", encoding="utf-8")
        except OSError:
            pass
        print(line, file=sys.stderr, flush=True)


def hgit(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL)


def kill_slot(pidfile):
    """Kill the tree whose root pid the slot's pid file names (by PID, never by name), then drop the file."""
    p = Path(pidfile)
    try:
        pid = int(p.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, stdin=subprocess.DEVNULL)
    else:
        import signal
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    p.unlink(missing_ok=True)
    return True


def unship(work, ship):
    """Unpack the shipped harness dirs ({host_dir: base64 zip}) where their content hash differs."""
    for host_dir, blob in ship.items():
        dest, raw = Path(host_dir), base64.b64decode(blob)
        mark, digest = dest / ".shipped", hashlib.sha256(raw).hexdigest()
        if mark.is_file() and mark.read_text(encoding="utf-8").strip() == digest:
            continue
        dest.mkdir(parents=True, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(raw)).extractall(dest)
        mark.write_text(digest, encoding="utf-8")


def fresh_worktree(repo, wt, branch, sha):
    """A clean worktree at wt on branch at sha in the host repo; '' or why not."""
    hgit("-C", repo, "worktree", "remove", "-f", wt)
    if Path(wt).exists():
        shutil.rmtree(wt, ignore_errors=True)
    hgit("-C", repo, "worktree", "prune")
    p = hgit("-C", repo, "worktree", "add", "-q", "-f", "-B", branch, wt, sha)
    return "" if p.returncode == 0 else f"git worktree add {wt} failed: {(p.stderr or p.stdout).strip()[:300]}"


def lint_hook(wt, script, guard=""):
    """The hooks drive.py gives a builder worktree (local or on the host): the PostToolUse lint hook (lint_hook.py)
    and, when guard names write_guard.py, the PreToolUse write limits hook. Kept out of git through info/exclude;
    skipped when the project tracks its own settings.json. A stale write-limits.json is removed (set_limits)."""
    if not Path(script).is_file() or hgit("-C", wt, "ls-files", "--error-unmatch",
                                          ".claude/settings.json").returncode == 0:
        return
    python = Path(sys.executable).as_posix()
    hooks = {"PostToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [
        {"type": "command", "command": f'"{python}" "{Path(script).as_posix()}"', "timeout": 90}]}]}
    if guard and Path(guard).is_file():
        hooks["PreToolUse"] = [{"matcher": "Edit|Write|MultiEdit|NotebookEdit", "hooks": [
            {"type": "command", "command": f'"{python}" "{Path(guard).as_posix()}"', "timeout": 30}]}]
    target = Path(wt) / ".claude" / "settings.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"hooks": hooks}, indent=2), encoding="utf-8")
    set_limits(wt, None)
    exclude = Path(hgit("-C", wt, "rev-parse", "--git-path", "info/exclude").stdout.strip())
    exclude = exclude if exclude.is_absolute() else Path(wt) / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    missing = [p for p in ("/.claude/settings.json", f"/{LIMITS_FILE}") if p not in text]
    if missing:
        with exclude.open("a", encoding="utf-8") as fh:
            fh.write("\n" + "\n".join(missing) + "\n")


def read_limits(wt):
    """The write limits drive.py set in a laptop worktree for this pass, or None."""
    try:
        return json.loads((Path(wt) / LIMITS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def set_limits(wt, limits):
    """Write one pass's write limits ({"job", "allowed", "visibility"}, repo-relative) for write_guard.py into the
    worktree, or remove them (None). Only where lint_hook installed the guard: elsewhere the file is not
    excluded from git and a builder's `git add -A` would commit it."""
    path, settings = Path(wt) / LIMITS_FILE, Path(wt) / ".claude" / "settings.json"
    if limits is None or "write_guard.py" not in (settings.read_text(encoding="utf-8") if settings.is_file() else ""):
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(limits, indent=2), encoding="utf-8")


def account_problem(code, out):
    """The host's Claude account refused the builder (see NO_ACCOUNT): its message, else ''."""
    text = out.decode("utf-8", errors="replace")
    try:
        res = json.loads(text.strip().splitlines()[-1]) if text.strip() else {}
    except ValueError:
        res = {}
    if isinstance(res, dict) and res.get("is_error"):
        msg = str(res.get("result") or "")
    else:
        msg = text[-2000:] if code else ""
    hit = NO_ACCOUNT.search(msg)
    return " ".join(msg.split())[:200] if hit else ""


def host_build(job):
    """Steps 2 of the module docstring, on the host. Returns the builder's exit code, or OFFLINE."""
    work, wt, pidfile = Path(job["work"]), job["wt"], job["pidfile"]
    os.environ.update(job["env"])  # the git identity too: the helper's own commit uses it
    if kill_slot(pidfile):
        say(f"killed what a dropped session left in slot {job['slot']}")
    env = {**os.environ, **job["env"]}
    if job["path_prefix"]:
        env["PATH"] = os.pathsep.join([*job["path_prefix"], env.get("PATH", "")])
    if job["auth"] and not env.get(AUTH_ENV):
        say(f"no Claude auth on {job['name']}: set {AUTH_ENV} there; build requeued")
        return OFFLINE
    (work / "logs").mkdir(parents=True, exist_ok=True)
    HOST_LOG[:] = [str(work / "logs" / f"{job['fid']}.log")]
    host_log(f"start {job['fid']} attempt {job['attempt']} slot {job['slot']} sha {job['sha'][:12]}")
    stats, stop = {"events": 0, "pid": 0}, threading.Event()
    threading.Thread(target=heartbeat, args=(work / "logs" / f"{job['fid']}.hb", float(job.get("hb_s") or HB_S),
                                             stats, stop), daemon=True).start()
    try:
        return host_run(job, work, wt, pidfile, env, stats)
    finally:
        stop.set()
        host_log("end")


def host_run(job, work, wt, pidfile, env, stats):
    """host_build after the auth check: worktree, brief, the builder (its events streamed), leftovers committed."""
    unship(work, job["ship"])
    if why := fresh_worktree(job["repo"], wt, job["branch"], job["sha"]):
        say(why)
        return OFFLINE
    if job.get("lint_hook"):
        lint_hook(wt, job["lint_hook"], job.get("write_guard") or "")
        if job.get("write_limits"):
            set_limits(wt, job["write_limits"])
    brief = work / "briefs" / f"{job['fid']}.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(job["brief"], encoding="utf-8")
    cmd = [*job["cmd"], f"Read and do {brief.as_posix()}"]
    cmd[0] = shutil.which(cmd[0], path=env.get("PATH")) or cmd[0]
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    try:
        proc = subprocess.Popen(cmd, cwd=wt, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, **group)
    except OSError as e:
        say(f"cannot start the builder {cmd[0]} on {job['name']}: {e}")
        return OFFLINE
    Path(pidfile).parent.mkdir(parents=True, exist_ok=True)
    Path(pidfile).write_text(str(proc.pid), encoding="utf-8")
    stats["pid"] = proc.pid
    host_log(f"builder pid {proc.pid}: {' '.join(cmd[:3])} ...")
    tail = b""
    for raw in proc.stdout:  # each event at once: drive's run file fills live, the log gets one line per event
        sys.stdout.buffer.write(raw)
        sys.stdout.flush()
        stats["events"] += 1
        host_log(event_line(raw))
        tail = (tail + raw)[-65536:]
    code = proc.wait()
    out = tail
    host_log(f"builder exit {code} after {stats['events']} events")
    Path(pidfile).unlink(missing_ok=True)
    if job["auth"] and (why := account_problem(code, out)):
        say(f"Claude account on {job['name']} refused the builder: {why}; build requeued")
        return OFFLINE
    if hgit("-C", wt, "status", "--porcelain").stdout.strip():
        hgit("-C", wt, "add", "-A")
        msg = f"{job['fid']}: build attempt {job['attempt']} (committed by drive.py on {job['name']})"
        if hgit("-C", wt, "commit", "-q", "-m", msg).returncode:
            hgit("-C", wt, "-c", "user.name=drive.py", "-c", "user.email=drive@localhost", "commit", "-q", "-m", msg)
    return code


def host_main(job):
    if job["action"] == "kill":
        kill_slot(job["pidfile"])
        return 0
    if job["action"] == "log":  # the laptop fetches a failed job's host log
        try:
            sys.stdout.buffer.write(Path(job["log"]).read_bytes())
        except OSError as e:
            print(f"no host log {job['log']}: {e}")
        return 0
    return host_build(job)


# ---- host facts: stdlib only, so the probe runs from any host's kit (and inside the host program) -------------------

LANE_GB = 7.5  # free disk one lane (worktree, target dir, test temp) needs; [model] lane_gb overrides it


@dataclass(frozen=True)
class HostFacts:
    """One host's facts at probe time, the one body of them: free bytes per drive, desktops for foreground tests and
    the slots left under each named cap (a compile cap, a push semaphore; the caller reads each from its owner).
    `platform` is sys.platform: anchors.host_os names its target_os on the hub, where the lister lives."""
    host: str
    platform: str
    work: str  # the drive anchor lanes live on
    disks: Mapping[str, int]  # {drive anchor: free bytes}; a drive that cannot be read is left out
    desktops: int
    caps_left: Mapping[str, int]  # {cap name: slots left under it}
    lane_gb: float = LANE_GB

    def free_gb(self, drive: str, unit: float = 1e9) -> float | None:
        b = self.disks.get(drive)
        return None if b is None else b / unit

    @property
    def lanes(self) -> int:
        """Lanes this host can run now: its work drive's free disk / lane_gb, never more than any cap's slots left."""
        gb = self.free_gb(self.work)
        by_disk = int(gb // self.lane_gb) if gb is not None and self.lane_gb > 0 else 0
        return max(0, min([by_disk, *self.caps_left.values()]))


FREE_GB_ENV = "OVERHAUL_FREE_GB"  # a test's injected free-disk reading (GB); a drive or watchdog child inherits it


def free_bytes(path, usage=None, environ: Mapping[str, str] = os.environ) -> int | None:
    """Free bytes on path's drive, None when it cannot be read: the one free-disk reading (drive, watchdog, probe).
    `usage` is the reader (shutil.disk_usage); with none given, FREE_GB_ENV in environ is the reading, so a test fixture
    sets the free disk of every process it starts and no test depends on the machine's own free space."""
    if usage is None:
        if injected := environ.get(FREE_GB_ENV):
            return int(float(injected) * 1e9)
        usage = shutil.disk_usage
    try:
        return int(usage(str(path)).free)
    except OSError:
        return None


def desktops(platform: str, environ: Mapping[str, str]) -> int:
    """Interactive desktops a foreground test can take: Windows and macOS have the logged-in one; Linux has one only
    under a display server."""
    if platform == "win32" or platform == "darwin":
        return 1
    return 1 if environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY") else 0


def probe(host: str, work=".", drives=(), caps: Mapping[str, Callable[[], int]] | None = None, lane_gb=LANE_GB,
          platform=sys.platform, environ: Mapping[str, str] = os.environ, usage=None) -> HostFacts:
    """This machine's facts as `host`: free disk of the work drive and each of `drives`, desktops, and each cap's
    slots left (`caps`: {name: reader}, each reader its owner's, so no second reader of a cap's state is written
    here). Run on the host itself (its kit, or the host program); tests pass fakes for usage and environ."""
    anchor = lambda p: Path(p).resolve().anchor or str(Path(p).resolve())  # noqa: E731  "C:\\" or "/"
    work_drive = anchor(work)
    disks = {}
    for d in dict.fromkeys([work_drive, *(anchor(x) for x in drives)]):
        if (b := free_bytes(d, usage, environ)) is not None:
            disks[d] = b
    left = {name: max(0, int(read())) for name, read in (caps or {}).items()}
    return HostFacts(host, platform, work_drive, disks, desktops(platform, environ), left, float(lane_gb))


# ---- hosts: the one host record, its one loader, and where a job may run (laptop side) -------------------------------

class HostKind(str, Enum):
    """How the hub reaches a host: ssh (this file's host program) or a cloud session. HUB is the hub itself, where
    drive runs (`hub`): never a configured entry, so never placed."""
    SSH = "ssh"
    CLOUD = "cloud"
    HUB = "hub"


CONFIGURED_KINDS = (HostKind.SSH, HostKind.CLOUD)  # the kinds a host entry may name


class JobKind(str, Enum):
    """What a job does off the hub: a row's build pass, a review, or a gate (a batch gate, an affected-test re-run, a
    `--run` shard). Its Needs, read from the tests it runs, decide which hosts may take it."""
    BUILD = "build"
    REVIEW = "review"
    GATE = "gate"


class HostRefusal(str, Enum):
    """Why the host seam refuses a config: the rule a refuse trace event names."""
    ENTRY = "host_entry"  # an entry or source the loader cannot read as a Host
    DUPLICATE = "host_duplicate"  # two entries with one id
    ONE_BUILD_HOST = "one_build_host"  # N60: drive builds on one ssh host until PB17c places jobs over hosts


class HostError(ValueError):
    """A host config the seam refuses: its typed `reason`, the ids of the hosts it read (`inputs`) and why."""

    def __init__(self, reason: HostRefusal, why: str, inputs: tuple[str, ...] = ()):
        super().__init__(why)
        self.reason, self.inputs = reason, inputs


HOST_KEYS = frozenset({"name", "host", "kind", "os", "lanes", "desktops", "target"})  # Host's fields; the rest: conf


@dataclass(frozen=True)
class Host:
    """The one host record: [harness.remote], [[harness.hosts]] and a JSON host list all load through `host_of`.
    `os` is the host's target_os in anchors' vocabulary (anchors.host_os: "windows", "linux", "macos"); "" (not
    configured) takes no platform-gated job. `lanes` is the owner's cap on its parallel jobs; `desktops` the
    interactive desktops a foreground test can take. `conf` holds its transport's keys (ssh: repo, git, work, ...)."""
    id: str
    kind: HostKind
    os: str
    lanes: int
    desktops: int
    address: str = ""  # the ssh destination (the entry's `host` key)
    target: str = ""  # the host's cargo target root; "" is <work>/target
    conf: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}), hash=False)

    def probed(self, facts: HostFacts) -> Host:
        """This host as probed on it: lanes within its configured cap (the owner's), never above the probe's (free
        disk, each cap's slots left), and the probed desktops."""
        return replace(self, lanes=min(self.lanes, facts.lanes), desktops=facts.desktops)


def count_key(entry: Mapping, key: str, default: int, hid: str) -> int:
    v = entry.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise HostError(HostRefusal.ENTRY, f"host {hid}: {key} must be a whole number >= 0, not {v!r}", (hid,))
    return v


def host_of(entry: object, defaults: Mapping = MappingProxyType({})) -> Host:
    """One source entry (defaults under it) as a Host; HostError names a refused entry."""
    if not isinstance(entry, Mapping):
        raise HostError(HostRefusal.ENTRY, f"a host entry must be a table, not {entry!r}")
    e = {**defaults, **entry}
    address = str(e.get("host") or "")
    hid = str(e.get("name") or address)
    if not hid:
        raise HostError(HostRefusal.ENTRY, "a host entry needs a name or a host")
    kind = next((k for k in CONFIGURED_KINDS if k.value == str(e.get("kind") or HostKind.SSH.value)), None)
    if kind is None:
        raise HostError(HostRefusal.ENTRY, f"host {hid}: kind must be ssh or cloud, not {e.get('kind')!r}", (hid,))
    if kind is HostKind.SSH and not address:
        raise HostError(HostRefusal.ENTRY, f"host {hid}: an ssh host needs its host (the ssh destination)", (hid,))
    return Host(hid, kind, str(e.get("os") or "").lower(), count_key(e, "lanes", 1, hid),
                count_key(e, "desktops", 0, hid), address, str(e.get("target") or ""),
                MappingProxyType({k: v for k, v in e.items() if k not in HOST_KEYS}))


def unique_hosts(hosts: list[Host]) -> list[Host]:
    seen = set()
    for h in hosts:
        if h.id in seen:
            raise HostError(HostRefusal.DUPLICATE, f"host {h.id} is configured twice (a host's id is its name, or its "
                            "host)", (h.id,))
        seen.add(h.id)
    return hosts


def remote_entry(conf: Mapping) -> dict:
    """[harness.remote] as a host entry: an ssh host whose lanes are its slots (read as Pool always read them)."""
    try:
        lanes = max(0, int(conf.get("slots", 1)))
    except (TypeError, ValueError):
        raise HostError(HostRefusal.ENTRY, f"[harness.remote] slots must be a whole number, not "
                        f"{conf.get('slots')!r}") from None
    return {**{k: v for k, v in conf.items() if k != "slots"}, "kind": HostKind.SSH.value, "lanes": lanes}


def load_hosts(har: Mapping) -> list[Host]:
    """Every host the [harness] table configures: [harness.remote] (with a host) as one ssh host, then each
    [[harness.hosts]] entry, in order; ids unique."""
    rem = har.get("remote")
    entries: list = [remote_entry(rem)] if isinstance(rem, dict) and rem.get("host") else []
    listed = har.get("hosts", [])
    if not isinstance(listed, list):
        raise HostError(HostRefusal.ENTRY, "[harness] hosts must be an array of tables ([[harness.hosts]])")
    return unique_hosts([host_of(e) for e in [*entries, *listed]])


def hosts_from_json(path, key: str | None = None, defaults: Mapping = MappingProxyType({})) -> list[Host]:
    """A JSON host list (a list of entries, or the list under `key` of an object) through the TOML sources' loader;
    `defaults` fills what the file leaves out (a list of one OS's workers gives its os). OSError or ValueError for an
    unreadable or malformed file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get(key) if key is not None and isinstance(data, dict) else data
    if not isinstance(items, list):
        raise HostError(HostRefusal.ENTRY, f"{Path(path).name}: no host list{f' under {key!r}' if key else ''}")
    return unique_hosts([host_of(e, defaults) for e in items])


def build_host(har: Mapping) -> Host | None:
    """The one ssh host drive builds on (a repo to push to and a lane), or None. HostError ONE_BUILD_HOST for more
    than one (N60): drive gives builds to one host until PB17c places jobs over hosts. Its start and its reload of
    the lanes both read it here."""
    builders = [h for h in load_hosts(har) if h.kind is HostKind.SSH and h.conf.get("repo") and h.lanes > 0]
    if len(builders) > 1:
        ids = tuple(h.id for h in builders)
        raise HostError(HostRefusal.ONE_BUILD_HOST, f"drive builds on one ssh host until PB17c, not {len(ids)}: "
                        f"{', '.join(ids)}", ids)
    return builders[0] if builders else None


def hub(id: str, os: str, lanes: int, desktops: int = 0) -> Host:
    """The hub, where drive runs, as a Host. Its caller composes it from what it owns: the trace's host id
    (tracelog.host_id), the hub's target_os (anchors.host_os) and its lanes (drive's max_parallel); this file imports
    neither, since it ships itself to ssh hosts (host_program)."""
    return Host(id, HostKind.HUB, os, lanes, desktops)


class Platform(Protocol):
    """A test's platform predicate (anchors.Cfg, a TestFn.platform): whether a host of target_os `os` compiles it."""
    def on(self, os: str) -> bool: ...


@dataclass(frozen=True)
class Needs:
    """What a host must have to run a job: `platforms`, the platform of each platform-gated test it runs; `foreground`,
    whether one of its tests takes a desktop."""
    platforms: tuple[Platform, ...] = ()
    foreground: bool = False

    def os_ok(self, os: str) -> bool:
        """Whether a host of target_os `os` compiles every test the job runs; an unknown os only when none is gated."""
        return not self.platforms or (bool(os) and all(p.on(os) for p in self.platforms))


@dataclass(frozen=True)
class Job:
    kind: JobKind
    id: str  # the row id, or the gate's own id
    needs: Needs = Needs()


@dataclass(frozen=True)
class Load:
    """What a host's running jobs take now."""
    lanes: int = 0
    desktops: int = 0


class Wait(str, Enum):
    """Why a job has no host now."""
    NO_HOST = "no_host"  # no configured host meets its needs: it runs on the hub
    LANES = "lanes"  # every host that meets them has no free lane now
    DESKTOP = "desktop"  # every one of those with a free lane has its desktops taken


@dataclass(frozen=True)
class Placement:
    """Where a job goes: a host, or why it waits; exactly one is set."""
    host: Host | None = None
    wait: Wait | None = None

    def __post_init__(self):
        if (self.host is None) == (self.wait is None):
            raise ValueError("a Placement has a host or a wait, exactly one")


def place(job: Job, hosts: list[Host], used: Mapping[str, Load] = MappingProxyType({})) -> Placement:
    """The first host, in configured order, that meets the job's needs and has a free lane (and, for a foreground
    job, a free desktop), given each host's `used` load; else why it waits."""
    n = job.needs
    fit = [h for h in hosts if h.lanes > 0 and n.os_ok(h.os) and (h.desktops > 0 or not n.foreground)]
    if not fit:
        return Placement(wait=Wait.NO_HOST)
    free = [h for h in fit if used.get(h.id, Load()).lanes < h.lanes]
    if not free:
        return Placement(wait=Wait.LANES)
    if n.foreground:
        free = [h for h in free if used.get(h.id, Load()).desktops < h.desktops]
    return Placement(host=free[0]) if free else Placement(wait=Wait.DESKTOP)


# ---- laptop side ----------------------------------------------------------------------------------------------------

def as_list(v, default):
    if v is None or v == "" or v == []:
        return list(default)
    return [str(x) for x in v] if isinstance(v, list) else shlex.split(str(v), posix=False)


class Pool:
    """The remote slots of one host: which are busy, whether the host is offline, and the jobs that start them."""

    def __init__(self, spec: Host | Mapping, log=None, say_=None):
        """spec: the ssh Host this pool builds on; a [harness.remote] table loads as one through host_of."""
        self.spec = spec if isinstance(spec, Host) else host_of(remote_entry(spec))
        conf = self.spec.conf
        self.host = self.spec.address
        self.name = self.spec.id
        self.repo = str(conf["repo"]).replace("\\", "/")
        self.git = str(conf.get("git") or self.name)
        self.work = str(conf.get("work") or f"{self.repo}.work").replace("\\", "/").rstrip("/")
        self.target = (self.spec.target.replace("\\", "/").rstrip("/") or f"{self.work}/target")  # slot dirs' root
        self.python = as_list(conf.get("python"), ["py", "-3"])
        self.claude = str(conf.get("claude") or "claude")
        self.ssh = as_list(conf.get("ssh"), SSH)
        self.env = {str(k): str(v) for k, v in (conf.get("env") or {}).items()}
        self.path_prefix = [str(p) for p in as_list(conf.get("path_prefix"), [])]
        self.path_map = {str(k).replace("\\", "/"): str(v).replace("\\", "/")
                         for k, v in (conf.get("path_map") or {}).items()}
        self.offline_s = float(conf.get("offline_min", OFFLINE_MIN)) * 60
        self.idle_s = float(conf.get("remote_idle_min", IDLE_MIN)) * 60
        self.hb_s = float(conf.get("heartbeat_s", HB_S))
        self.timeout_s = float(conf.get("timeout_min", TIMEOUT_MIN)) * 60  # drive's deadline for a remote build
        self.offline_until = 0.0
        self.busy: dict[int, str] = {}  # slot -> fid
        self.killers: list[subprocess.Popen] = []
        self.log = log or (lambda *a, **k: None)
        self.say = say_ or (lambda msg: None)

    @classmethod
    def from_harness(cls, har, log=None, say_=None):
        """The pool of the one ssh host that builds (build_host), or None; HostError as build_host refuses."""
        spec = build_host(har)
        return cls(spec, log, say_) if spec else None

    @property
    def slots(self) -> int:
        """Its host's lanes: the one record of them is self.spec."""
        return self.spec.lanes

    @slots.setter
    def slots(self, n: int) -> None:
        self.spec = replace(self.spec, lanes=max(0, int(n)))

    def lanes_in(self, har) -> int:
        """Its host's lanes as `har` configures them now (0 when it is no longer the build host), for drive's reload
        of the slot counts; HostError as build_host refuses."""
        spec = build_host(har)
        return spec.lanes if spec and spec.id == self.name else 0

    @property
    def load(self) -> Load:
        """What this pool's running builds take on its host, for `place`."""
        return Load(lanes=len(self.busy))

    # ---- slots ----
    def free_slot(self, now=None):
        """A free slot number, or None when all are busy or the host is offline."""
        if (now if now is not None else time.monotonic()) < self.offline_until:
            return None
        return next((k for k in range(self.slots) if k not in self.busy), None)

    def slot_of(self, fid):
        return next((k for k, f in self.busy.items() if f == fid), None)

    def pidfile(self, k):
        return f"{self.work}/slot-{k}.pid"

    def wt(self, fid):
        return f"{self.work}/wt/{fid}"

    # ---- start ----
    def ship(self, dirs):
        """{host_dir: base64 zip} of the laptop harness dirs ({laptop_dir: host_dir}), tests and caches left out."""
        out = {}
        for local, host in dirs.items():
            buf, root = io.BytesIO(), Path(local)
            if not root.is_dir():
                continue
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for p in sorted(root.rglob("*")):
                    rel = p.relative_to(root)
                    if p.is_file() and not any(part in SHIP_SKIP for part in rel.parts):
                        z.write(p, rel.as_posix())
            out[host] = base64.b64encode(buf.getvalue()).decode("ascii")
        return out

    def host_dirs(self, scripts, references):
        """{laptop dir: host dir} for the harness scripts and references the brief's commands and rules name."""
        return {Path(scripts).as_posix(): f"{self.work}/skill/scripts",
                Path(references).as_posix(): f"{self.work}/skill/references"}

    def map_text(self, text, pairs):
        """The brief with every laptop path prefix in pairs replaced by its host path (case-insensitive on
        Windows-style drive paths, longest first)."""
        import re
        for local, host in sorted(pairs.items(), key=lambda kv: -len(kv[0])):
            text = re.sub(re.escape(local), lambda _m, h=host: h, text, flags=re.I)
        return text

    def start(self, k, fid, attempt, cmd, custom, brief, wt, repo, main, out_dir, scripts, references, spawn,
              lean_env=None):
        """Write the job file and spawn the wrapper (`remote.py build <job>`) through drive's spawn(cmd); lean_env
        (worker.LEAN_ENV for a lean claude command) goes into the builder's environment on the host."""
        sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL).stdout.strip()
        dirs = self.host_dirs(scripts, references)
        ident = {}  # the laptop repo's git identity, for commits on a host that may have none
        for key, names in (("user.name", ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")),
                           ("user.email", ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"))):
            val = subprocess.run(["git", "-C", str(repo), "config", key], capture_output=True, text=True,
                                 stdin=subprocess.DEVNULL).stdout.strip()
            ident.update({n: val for n in names} if val else {})
        pairs = {Path(wt).as_posix(): self.wt(fid), **dirs, **self.path_map}
        lint = Path(scripts) / "lint_hook.py"
        host_cmd = list(cmd) if custom else [self.claude, *cmd[1:]]
        job = {"action": "build", "fid": fid, "attempt": attempt, "slot": k, "name": self.name, "host": self.host,
               "repo": self.repo, "work": self.work, "wt": self.wt(fid), "branch": f"fn/{fid}", "sha": sha,
               "pidfile": self.pidfile(k), "hb_s": self.hb_s,
               "env": {**ident, **(lean_env or {}), **self.env, "CARGO_TARGET_DIR": f"{self.target}/slot-{k}"},
               "path_prefix": self.path_prefix, "auth": not custom, "cmd": host_cmd,
               "brief": self.map_text(Path(brief).read_text(encoding="utf-8"), pairs),
               "ship": self.ship(dirs),
               "lint_hook": f"{self.work}/skill/scripts/lint_hook.py" if lint.is_file() else "",
               "write_guard": f"{self.work}/skill/scripts/write_guard.py",
               "write_limits": read_limits(wt),
               # laptop side only
               "local": {"repo": str(repo), "wt": str(wt), "main": main, "git": self.git, "ssh": self.ssh,
                         "python": self.python, "idle_s": self.idle_s}}
        path = Path(out_dir) / f"{fid}-a{attempt}-remote.json"
        path.write_text(json.dumps(job), encoding="utf-8")
        proc = spawn([sys.executable, str(Path(__file__).resolve()), "build", str(path)])
        self.busy[k] = fid
        return proc

    # ---- finish ----
    def after(self, fid, code, timed_out, err_path, now=None, silent=False):
        """Free fid's slot. True when the host was unusable (exit OFFLINE, or `silent`: timed out with a zero-byte
        stream, which with line forwarding means a dead host; the pilot project 2026-11-10 04:05-04:35, 14 of 22 remote builds, which the router had sent to plan fix as
        oversized): the host goes offline for offline_min, its slot is cleaned on the host, and drive requeues fid
        without counting an attempt."""
        k = self.slot_of(fid)
        if k is not None:
            del self.busy[k]
        if timed_out and k is not None:
            self.kill(k)
        if not silent and (timed_out or code != OFFLINE):
            return False
        now = now if now is not None else time.monotonic()
        self.offline_until = now + self.offline_s
        why = "timed out with no builder output (host stalled or throttled)" if silent else             (last_line(err_path) or "no output")
        self.log(fid, "remote_offline", f"host={self.name} for {self.offline_s / 60:g} min: {why}"[:600])
        self.say(f"remote {self.name} offline for {self.offline_s / 60:g} min: {why}; {fid} requeued")
        if k is not None:
            self.kill(k)
        return True

    def kill_cmd(self, k):
        return [*self.ssh, self.host, *self.python, "-"]

    def kill(self, k, wait=False):
        """Kill what slot k left on the host (its pid file's tree). Fire-and-forget unless wait."""
        program = host_program({"action": "kill", "pidfile": self.pidfile(k)})
        self.killers = [p for p in self.killers if p.poll() is None]
        try:
            p = subprocess.Popen(self.kill_cmd(k), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            p.stdin.write(program)
            p.stdin.close()
        except OSError:
            return
        self.killers.append(p)
        if wait:
            try:
                p.wait(timeout=KILL_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                p.kill()

    def abort(self):
        """drive is stopping: kill every busy slot's tree on the host."""
        for k in list(self.busy):
            self.kill(k, wait=True)
        self.busy.clear()


def last_line(path):
    try:
        lines = [ln.strip() for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
                 if ln.strip()]
    except OSError:
        return ""
    tagged = [ln for ln in lines if ln.startswith("remote:")]
    return (tagged or lines or [""])[-1]


def host_program(job):
    """This file's text with the job prepended: what `python -` runs on the host."""
    src = Path(__file__).read_text(encoding="utf-8")
    return src.replace(HOST_LINE, f"HOST_JOB = {json.dumps(job)!r}", 1).encode("utf-8")


def push(loc, sha, fid):
    """sha as refs/remote-builds/<id> (forced; a branch checked out in a host worktree refuses a push, so the host
    program makes fn/<id> from it) and main (fast-forward only, a refusal is fine) to the host repo; '' or why not."""
    import land
    p = land.git(loc["repo"], "push", "-q", "-f", loc["git"], f"{sha}:refs/remote-builds/{fid}", check=False)
    if p.returncode:
        return f"git push of fn/{fid} to {loc['git']} failed: {(p.stderr or p.stdout).strip()[:300]}"
    p = land.git(loc["repo"], "push", "-q", loc["git"], f"{loc['main']}:refs/heads/{loc['main']}", check=False)
    if p.returncode and land.UNREACHABLE.search(p.stderr or ""):
        return f"git push of {loc['main']} to {loc['git']} failed: {p.stderr.strip()[:300]}"
    return ""


def fetch(loc, fid):
    """fn/<id> from the host repo into the laptop worktree (its branch reset to it); '' or why not."""
    import land
    ref = f"refs/remote-builds/{fid}"
    p = land.git(loc["repo"], "fetch", "-q", loc["git"], f"+refs/heads/fn/{fid}:{ref}", check=False)
    if p.returncode:
        return f"git fetch of fn/{fid} from {loc['git']} failed: {(p.stderr or p.stdout).strip()[:300]}"
    p = land.git(loc["wt"], "reset", "-q", "--hard", ref, check=False)
    land.git(loc["repo"], "update-ref", "-d", ref, check=False)
    return "" if p.returncode == 0 else f"reset of the worktree to fetched fn/{fid} failed: {p.stderr.strip()[:300]}"


def hold_path(repo, name):
    """The file the watchdog writes to hold a host offline: <repo>/.overhaul/remote/<name>.offline."""
    return Path(repo) / ".overhaul" / "remote" / f"{re.sub(r'[^\w.-]', '_', name)}.offline"


def held(repo, name, now=None):
    """Why the watchdog holds host `name` offline right now, else ''."""
    try:
        doc = json.loads(hold_path(repo, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    until = float(doc.get("until") or 0) if isinstance(doc, dict) else 0
    if until <= (now if now is not None else time.time()):
        return ""
    return f"held offline by the watchdog until {time.strftime('%H:%M', time.localtime(until))}: {doc.get('why', '')}"


def relay(cmd, program, idle_s, poll_s=1.0):
    """Run cmd with program on stdin; its stdout goes to ours as it comes, its stderr to ours minus heartbeat lines.
    Any line on either stream is life; none for idle_s kills cmd. (exit code, stderr text, hung)."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    last, err = [time.monotonic()], []

    def pump(stream, out, keep):
        for raw in iter(stream.readline, b""):
            last[0] = time.monotonic()
            if keep and raw.startswith(HB_TAG.encode()):
                continue
            out.write(raw)
            out.flush()
            if keep:
                err.append(raw)
    readers = [threading.Thread(target=pump, args=(proc.stdout, sys.stdout.buffer, False), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, sys.stderr.buffer, True), daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.stdin.write(program)
        proc.stdin.close()
    except OSError:
        pass
    hung = False
    while True:
        try:
            proc.wait(timeout=poll_s)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() - last[0] > idle_s:
                hung = True
                proc.kill()
                proc.wait()
                break
    for t in readers:
        t.join(timeout=5)
    return proc.returncode, b"".join(err).decode("utf-8", errors="replace"), hung


def fetch_log(loc, job, dest):
    """Copy the job's host log to dest (laptop) over ssh; True when something came back."""
    log = f"{job['work']}/logs/{job['fid']}.log"
    try:
        p = subprocess.run([*loc["ssh"], job["host"], *loc["python"], "-"], input=host_program(
            {"action": "log", "log": log}), capture_output=True, timeout=LOG_FETCH_S)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if not p.stdout:
        return False
    Path(dest).write_bytes(p.stdout)
    return True


def run_build(job_path):
    """The wrapper drive spawns: push, run the build on the host, fetch. Builder events to stdout as they come,
    notes to stderr; on any failure the host log is fetched into <runs>/<id>-host.log."""
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    loc = job.pop("local")
    if why := held(loc["repo"], job["name"]):
        say(why)
        return OFFLINE
    code = build_on_host(job, loc)
    if code:
        dest = Path(job_path).parent / f"{job['fid']}-host.log"
        if fetch_log(loc, job, dest):  # untagged: the `remote:` line naming the cause stays the last one
            print(f"host log: {dest.as_posix()}", file=sys.stderr, flush=True)
    return code


def build_on_host(job, loc):
    import land
    if why := push(loc, job["sha"], job["fid"]):
        say(why)
        return OFFLINE
    idle_s = float(loc.get("idle_s") or IDLE_MIN * 60)
    code, err, hung = relay([*loc["ssh"], job["host"], *loc["python"], "-"], host_program(job), idle_s)
    if hung:
        say(f"{job['name']} sent nothing (no event, no heartbeat) for {idle_s / 60:g} min: host hung; build requeued")
        return OFFLINE
    if code == SSH_DROP or (code not in (0, OFFLINE) and land.UNREACHABLE.search(err)):
        say(f"{job['name']} unreachable or the session dropped (ssh exit {code}); build requeued")
        return OFFLINE
    if code:
        return code
    if why := fetch(loc, job["fid"]):
        say(why)
        return OFFLINE
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "build":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        return run_build(argv[1])
    print("usage: remote.py build <job.json>   (drive.py runs it)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(host_main(json.loads(HOST_JOB)) if HOST_JOB else main())
