"""The host seam: host facts (`probe`), the one host record (`Host`) and its loader, and `place`.
[harness.remote] keys: references/harness.md. Stdlib only: remote.py ships it to ssh hosts."""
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


# ---- host facts ------------------------------------------------------------------------------------------------------

LANE_GB = 7.5  # free disk per lane; [model] lane_gb overrides it


@dataclass(frozen=True)
class HostFacts:
    """One host's facts at probe time.

    tags: host, facts, probe, platform, disks, free space, desktops, caps, lanes, capacity, dataclass, machine, scheduling
    """
    host: str
    platform: str
    work: str  # the lanes' drive
    disks: Mapping[str, int]  # free bytes per drive
    desktops: int
    caps_left: Mapping[str, int]
    lane_gb: float = LANE_GB

    def free_gb(self, drive: str, unit: float = 1e9) -> float | None:
        """Free space of a drive in gigabytes, or None when unknown

        tags: free space, disk, drive, gigabytes, bytes, convert, unit, lookup, host facts, capacity, storage, none if missing
        """
        b = self.disks.get(drive)
        return None if b is None else b / unit

    @property
    def lanes(self) -> int:
        """Free disk / lane_gb, within every cap.

        tags: lanes, capacity, free disk, caps, limit, minimum, parallel, slots, host, scheduling, concurrency, budget
        """
        gb = self.free_gb(self.work)
        by_disk = int(gb // self.lane_gb) if gb is not None and self.lane_gb > 0 else 0
        return max(0, min([by_disk, *self.caps_left.values()]))


FREE_GB_ENV = "OVERHAUL_FREE_GB"  # a test's free-disk reading (GB)


def free_bytes(path, usage=None, environ: Mapping[str, str] = os.environ) -> int | None:
    """Free bytes on path's drive, or None; FREE_GB_ENV keeps tests off the real disk.

    tags: disk usage, free space, bytes, drive, path, injected, environment, test seam, shutil, probe, os error, capacity
    """
    if usage is None:
        if injected := environ.get(FREE_GB_ENV):
            return int(float(injected) * 1e9)
        usage = shutil.disk_usage
    try:
        return int(usage(str(path)).free)
    except OSError:
        return None


def desktops(platform: str, environ: Mapping[str, str]) -> int:
    """Desktops a foreground test can take.

    tags: desktop, display, foreground, gui, platform, windows, macos, linux, wayland, x11, environment, probe, count
    """
    if platform == "win32" or platform == "darwin":
        return 1
    return 1 if environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY") else 0


def probe(host: str, work=".", drives=(), caps: Mapping[str, Callable[[], int]] | None = None, lane_gb=LANE_GB,
          platform=sys.platform, environ: Mapping[str, str] = os.environ, usage=None) -> HostFacts:
    """This machine's facts; each cap's reader is its owner's.

    tags: probe, host, machine, facts, disk, drives, caps, lanes, platform, desktops, capacity, inspect, scan, readers
    """
    anchor = lambda p: Path(p).resolve().anchor or str(Path(p).resolve())  # noqa: E731  "C:\\" or "/"
    work_drive = anchor(work)
    disks = {}
    for d in dict.fromkeys([work_drive, *(anchor(x) for x in drives)]):
        if (b := free_bytes(d, usage, environ)) is not None:
            disks[d] = b
    left = {name: max(0, int(read())) for name, read in (caps or {}).items()}
    return HostFacts(host, platform, work_drive, disks, desktops(platform, environ), left, float(lane_gb))


# ---- hosts -----------------------------------------------------------------------------------------------------------

class HostKind(str, Enum):
    """How the hub reaches a host; HUB is the hub, never placed.

    tags: host, kind, enum, ssh, cloud, hub, reach, remote, transport, placement, machine type
    """
    SSH = "ssh"
    CLOUD = "cloud"
    HUB = "hub"


CONFIGURED_KINDS = (HostKind.SSH, HostKind.CLOUD)


class JobKind(str, Enum):
    """A gate: a batch gate, a re-run or a shard.

    tags: job, kind, enum, build, review, gate, batch gate, shard, rerun, scheduling, task type
    """
    BUILD = "build"
    REVIEW = "review"
    GATE = "gate"


class HostRefusal(str, Enum):
    """A refuse trace event's rule.
    tags: host, refusal, reason, rule, error, entry, transport, config, enum"""
    ENTRY = "host_entry"
    DUPLICATE = "host_duplicate"
    ONE_BUILD_HOST = "one_build_host"  # N60, until PB17c
    TRANSPORT = "host_transport"


class HostError(ValueError):
    """A refused host config: `reason` and the host ids read.

    tags: error, exception, host, config, refused, reason, inputs, validation, ssh, duplicate, invalid entry, fail closed
    """

    def __init__(self, reason: HostRefusal, why: str, inputs: tuple[str, ...] = ()):
        super().__init__(why)
        self.reason, self.inputs = reason, inputs


HOST_KEYS = frozenset({"name", "host", "kind", "os", "lanes", "desktops", "target"})  # the rest: conf


@dataclass(frozen=True)
class Host:
    """The one host record. `os`: anchors' target_os; "" takes no gated job.

    tags: host, record, machine, ssh, cloud, hub, lanes, desktops, address, os, config, dataclass, scheduling, placement
    """
    id: str
    kind: HostKind
    os: str
    lanes: int
    desktops: int
    address: str = ""  # ssh destination
    target: str = ""
    conf: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}), hash=False)

    def probed(self, facts: HostFacts) -> Host:
        """Lanes within both caps; probed desktops.

        tags: probe, host, lanes, desktops, cap, minimum, update, copy, replace, facts, capacity, immutable
        """
        return replace(self, lanes=min(self.lanes, facts.lanes), desktops=facts.desktops)


def count_key(entry: Mapping, key: str, default: int, hid: str) -> int:
    """Read a non-negative whole number from a host entry or refuse it

    tags: config, integer, whole number, validate, entry, key, default, non-negative, host, parse, refuse, bool rejected
    """
    v = entry.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise HostError(HostRefusal.ENTRY, f"host {hid}: {key} must be a whole number >= 0, not {v!r}", (hid,))
    return v


def host_of(entry: object, defaults: Mapping = MappingProxyType({})) -> Host:
    """One entry as a Host.

    tags: host, parse, entry, config, toml, table, defaults, ssh, cloud, name, address, lanes, validate, build host
    """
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
    """Refuse a host list in which one host id appears twice

    tags: hosts, unique, duplicate, id, validate, config, refuse, name, ssh, set, check, dedupe
    """
    seen = set()
    for h in hosts:
        if h.id in seen:
            raise HostError(HostRefusal.DUPLICATE, f"host {h.id} is configured twice (a host's id is its name, or its "
                            "host)", (h.id,))
        seen.add(h.id)
    return hosts


def remote_entry(conf: Mapping) -> dict:
    """[harness.remote] as an entry.

    tags: remote, config, harness, ssh, entry, slots, lanes, convert, host entry, toml, normalize, legacy
    """
    try:
        lanes = max(0, int(conf.get("slots", 1)))
    except (TypeError, ValueError):
        raise HostError(HostRefusal.ENTRY, f"[harness.remote] slots must be a whole number, not "
                        f"{conf.get('slots')!r}") from None
    return {**{k: v for k, v in conf.items() if k != "slots"}, "kind": HostKind.SSH.value, "lanes": lanes}


def load_hosts(har: Mapping) -> list[Host]:
    """Every configured host, in order.

    tags: hosts, load, config, harness, toml, remote, array of tables, list, parse, order, validate, fleet
    """
    rem = har.get("remote")
    entries: list = [remote_entry(rem)] if isinstance(rem, dict) and rem.get("host") else []
    listed = har.get("hosts", [])
    if not isinstance(listed, list):
        raise HostError(HostRefusal.ENTRY, "[harness] hosts must be an array of tables ([[harness.hosts]])")
    return unique_hosts([host_of(e) for e in [*entries, *listed]])


def hosts_from_json(path, key: str | None = None, defaults: Mapping = MappingProxyType({})) -> list[Host]:
    """A JSON host list through host_of.

    tags: hosts, json, load, file, list, key, defaults, parse, config, host entry, read, import, fleet
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get(key) if key is not None and isinstance(data, dict) else data
    if not isinstance(items, list):
        raise HostError(HostRefusal.ENTRY, f"{Path(path).name}: no host list{f' under {key!r}' if key else ''}")
    return unique_hosts([host_of(e, defaults) for e in items])


def build_host(har: Mapping) -> Host | None:
    """Drive's one ssh build host, or None (N60).

    tags: build host, ssh, repo, lanes, select, single, one host, drive, refuse, harness, remote builder, config
    """
    builders = [h for h in load_hosts(har) if h.kind is HostKind.SSH and h.conf.get("repo") and h.lanes > 0]
    if len(builders) > 1:
        ids = tuple(h.id for h in builders)
        raise HostError(HostRefusal.ONE_BUILD_HOST, f"drive builds on one ssh host until PB17c, not {len(ids)}: "
                        f"{', '.join(ids)}", ids)
    return builders[0] if builders else None


def hub(id: str, os: str, lanes: int, desktops: int = 0) -> Host:
    """The hub as a Host, from what drive owns.

    tags: hub, host, local machine, lanes, desktops, os, construct, record, drive, factory, scheduler, coordinator
    """
    return Host(id, HostKind.HUB, os, lanes, desktops)


class Platform(Protocol):
    """anchors.Cfg.

    tags: platform, protocol, os, on, interface, config, target os, gate, anchors, predicate, type
    """
    def on(self, os: str) -> bool:
        """Whether the platform matches the named operating system.

        tags: platform, operating system, os, match, check, host, protocol, seam, windows, linux
        """
        ...


@dataclass(frozen=True)
class Needs:
    """What a job's host must have.

    tags: needs, job, requirements, platforms, foreground, host, os, desktop, constraints, dataclass, placement
    """
    platforms: tuple[Platform, ...] = ()
    foreground: bool = False

    def os_ok(self, os: str) -> bool:
        """Unknown os: only if nothing is gated.

        tags: os, platform, gate, host, unknown os, compatible, predicate, requirements, allowed, check, match
        """
        return not self.platforms or (bool(os) and all(p.on(os) for p in self.platforms))


@dataclass(frozen=True)
class Job:
    """A schedulable job with a kind, an id and the needs of its host

    tags: job, kind, id, needs, task, scheduling, dataclass, build, review, gate, placement, work unit
    """
    kind: JobKind
    id: str
    needs: Needs = Needs()


@dataclass(frozen=True)
class Load:
    """Running jobs' use.

    tags: load, running jobs, lanes, desktops, usage, host, counters, scheduling, dataclass, in use, capacity
    """
    lanes: int = 0
    desktops: int = 0


class Wait(str, Enum):
    """Why a job waits.

    tags: wait, enum, reason, job, no host, lanes, desktop, queue, scheduling, blocked, placement
    """
    NO_HOST = "no_host"  # runs on the hub
    LANES = "lanes"
    DESKTOP = "desktop"


@dataclass(frozen=True)
class Placement:
    """A host or a wait.

    tags: placement, host, wait, result, job, scheduling, exactly one, dataclass, assignment, decision, validate
    """
    host: Host | None = None
    wait: Wait | None = None

    def __post_init__(self):
        if (self.host is None) == (self.wait is None):
            raise ValueError("a Placement has a host or a wait, exactly one")


def place(job: Job, hosts: list[Host], used: Mapping[str, Load] = MappingProxyType({})) -> Placement:
    """The first fitting free host, else why not.

    tags: place, schedule, job, host, assign, lanes, desktop, foreground, os, free, first fit, wait, capacity, load
    """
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


# ---- holds -----------------------------------------------------------------------------------------------------------

def hold_path(repo, name):
    """The watchdog's hold file.

    tags: hold, watchdog, offline, file, path, remote, repo, sanitize name, overhaul, marker, host
    """
    safe = re.sub(r"[^\w.-]", "_", name)  # built outside the f-string: 3.11 refuses a backslash inside one
    return Path(repo) / ".overhaul" / "remote" / f"{safe}.offline"


def held(repo, name, now=None):
    """Why `name` is held now, else ''.

    tags: held, offline, watchdog, hold, host, reason, until, time, expiry, json, read, status, why
    """
    try:
        doc = json.loads(hold_path(repo, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    until = float(doc.get("until") or 0) if isinstance(doc, dict) else 0
    if until <= (now if now is not None else time.time()):
        return ""
    return f"held offline by the watchdog until {time.strftime('%H:%M', time.localtime(until))}: {doc.get('why', '')}"
