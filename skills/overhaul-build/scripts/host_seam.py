"""The host seam: each host's facts (`probe`) and its one record (`Host`), loaded from overhaul.toml or a JSON
host list, and where a job may run. Stdlib only: remote.py ships it ahead of itself in the host program.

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
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Protocol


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


# ---- holds: a host the watchdog holds offline, .overhaul/remote/<name>.offline ({"until": epoch, "why": ...}) -------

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
