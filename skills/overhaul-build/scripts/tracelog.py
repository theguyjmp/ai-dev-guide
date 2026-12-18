"""tracelog.py: the one trace owner (RELEASE-harness-next section 3, step T1): one schema, one writer, one reader.
Named tracelog, not the plan's trace.py: the stdlib's `trace` wins `import trace` wherever this folder is appended to
sys.path (fleet-train, the harness's skillmods).

A project's trace stays where it is kept today: drive's .overhaul/log.jsonl and fleet-train's state/events.jsonl. Every
record in either is a `TraceEvent`; `emit` is the only code that appends to them (skill_lint's trace-writer check
refuses any other append) and `read` loads both today's records and new ones as typed events.
`report` (T5) is the run report over `read`'s events, every join on patch_id (N65); `tracelog.py report` prints it.
A search, tag or vocab_gap event (function-tags plan, TG6) carries a typed payload (PAYLOADS). A process that shares a
trace with others (a hook, the codesearch server) writes its own `process_file`; `read` of the trace dir folds them, and
`read_ref` folds a cloud session's files pushed on its `trace_ref`, host cloud.

Why new: four writers kept their own shapes (drive `Driver.log`, land.py's two lines, watchdog, verdict; fleet-train
`harness.event`) and no reader joined them. Their bodies are here now; they call `log_event` or `emit`.

On disk a record is one JSON line: `t` (UTC ISO time, Z) and `ts` (epoch seconds) from `start`, `event` (the name
today's readers key on), then each set typed field under its own name, then `extra` (a legacy record's other keys,
such as drive's fn, detail, seconds and tokens). A key is written once: `extra` never repeats a set typed field.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import get_type_hints

import anchors  # beside this script: HeldWhy, the one held-reason type (N1a)
import drivelock  # beside this script: the skill's one exclusive-file lock
import fntable  # beside this script: the one FUNCTIONS reader

# The two files a project keeps today; skill_lint refuses an append to either outside this module.
TRACE_FILES = ("log.jsonl", "events.jsonl")
_STAMPS = ("t", "ts", "event")  # written from `start` and `name`, never taken from `extra`
_TEXT = ("row", "sha", "host", "step", "outcome", "rule", "run", "lane", "patch_id")
PATCH_ID = re.compile(r"[0-9a-f]{40}")  # `git patch-id --stable`: the change's id, the same across rebases
_APPEND = threading.Lock()  # threads of one process (drive's pool, fleet-train's pick threads) append in turn
MAX_BYTES = 4_000_000  # rotate a trace file over this size
KEEP_S = 48 * 3600  # a rotation keeps this span live: readers without the archives look back 24 h at most
RETRY_AFTER_BYTES = 1_000_000  # a file with nothing old enough is not re-read until it grew this much
LOCK_WAIT_S = 30.0  # emit waits this long for another process's append or rotation
_NOTHING_OLD_AT: dict[str, int] = {}
_STAMP = "%Y%m%dT%H%M%S.%fZ"  # an archive's name: <stem>-<its newest record's UTC time>.jsonl.gz
_STAMP_S = 1e-6  # that name's time is its newest record's ts rounded to the microsecond (ts itself is unrounded)


class Kind(StrEnum):
    CLAIM = "claim"
    BUILD = "build"
    CHECK = "check"
    VERDICT = "verdict"
    LAND = "land"
    VERIFIED = "verified"  # a land's verification: drive's proven mark, trunk's verified move, the integ verifier
    REVERT = "revert"
    REFUSE = "refuse"
    HELD = "held"
    DEFER = "defer"
    OVERRULE = "overrule"
    NOTE = "note"  # a free-text line a person or agent leaves in the trace (harness `note`)
    DEFECT = "defect"  # a loop top level's uncaught exception: the type is its rule, where it ran its inputs
    SEARCH = "search"  # a codesearch call (find, show, callers: the event's step), row the searching builder's
    TAG = "tag"  # one tagger call: its items, model, token counts and time (TagCall)
    VOCAB_GAP = "vocab_gap"  # a query word outside the vocabulary, searched as typed


NEEDS_WHY = frozenset({Kind.REFUSE, Kind.HELD, Kind.DEFECT})  # name the rule and the inputs it read (plan section 3)
WHY_KINDS = NEEDS_WHY | {Kind.DEFER}  # what emit_why writes: every decision that stops or holds a change
NEEDS_KEY = frozenset({Kind.VERIFIED})  # keyed by the verified commit's sha and the change's patch_id

# Legacy record names whose meaning is one kind. Only names that mean exactly the kind; never refuse or held, whose
# legacy records name no rule. T5's report and each emit step extend it here, the one table.
LEGACY_KINDS: Mapping[str, Kind] = MappingProxyType({
    "claim": Kind.CLAIM,
    "build_start": Kind.BUILD, "build_end": Kind.BUILD,
    "land": Kind.LAND, "land_ok": Kind.LAND,
    "verdict": Kind.VERDICT,
})


class TraceRefused(ValueError):
    """An event the schema refuses, with the reason. Raised at construction, so a bad event is never written."""


# ---- payloads: a kind's own fields, written under their names beside the typed fields (function-tags plan, TG6) ----
# Extension seam: a kind with fields of its own is one frozen dataclass of str and int fields and one PAYLOADS entry.

@dataclass(frozen=True)
class Search:
    """A codesearch call's query: find's words, or the item id show and callers take."""
    query: str


@dataclass(frozen=True)
class VocabGap:
    """A query word the vocabulary does not hold (searched as typed) and the query it came in."""
    word: str
    query: str


@dataclass(frozen=True)
class TagCall:
    """One tagger call: items tagged, the model, its tokens (input, output, cache write, cache read), its time in ms
    and the fixed prefix's size in tokens (the run's first call's cache write), which every later call reads whole."""
    items: int
    model: str
    input: int
    output: int
    cache_write: int
    cache_read: int
    ms: int
    prefix: int

    @property
    def under_prefix(self) -> bool:
        return self.cache_read < self.prefix


Payload = Search | VocabGap | TagCall
PAYLOADS: Mapping[Kind, type] = MappingProxyType({Kind.SEARCH: Search, Kind.TAG: TagCall, Kind.VOCAB_GAP: VocabGap})


def _payload_fault(kind: Kind | None, extra: Mapping[str, object]) -> str | None:
    """Why extra does not hold kind's payload (a field missing, an empty text, a bool or negative count), else None."""
    cls = PAYLOADS.get(kind) if kind is not None else None
    if cls is None:
        return None
    bad = [n for n, t in get_type_hints(cls).items()
           if not (type(v := extra.get(n)) is t and (v != "" if t is str else v >= 0))]
    return f"a {kind} event's payload {cls.__name__} lacks or mistypes {', '.join(bad)}" if bad else None


def payload(ev: TraceEvent) -> Payload | None:
    """ev's payload, typed; None for a kind without one."""
    cls = PAYLOADS.get(ev.kind) if ev.kind is not None else None
    return None if cls is None else cls(**{f.name: ev.extra[f.name] for f in fields(cls)})


def payload_event(p: Payload, at: float | None = None, /, **kw: object) -> TraceEvent:
    """The event of payload p: its kind, the typed fields in kw (row, run, step, host...) and p's fields."""
    kind = next(k for k, cls in PAYLOADS.items() if type(p) is cls)
    return typed(kind, kind.value, at, **kw, **asdict(p))


def _frozen(extra: Mapping[str, object]) -> Mapping[str, object]:
    return extra if isinstance(extra, MappingProxyType) else MappingProxyType(dict(extra))


@dataclass(frozen=True)
class TraceEvent:
    """One trace record. `kind` is None only for a legacy name outside the kinds; `name` is the record's `event`
    (the kind's value when not given). `start` and `end` are epoch seconds. `rule` names a RULES.md number, a ruling
    id or a typed refusal's name; `inputs` what it read. A refuse or held event without both is refused. `patch_id`
    ties a refusal to a later land of the same change (T5's false refusals): claim, build, check, verdict, land and
    revert events of a change set it; a set one that is not a patch-id is refused. A verified event is keyed by both
    its sha and its patch_id (a land is counted at its verification, never at the land)."""
    kind: Kind | None
    row: str | None = None
    sha: str | None = None
    host: str | None = None
    step: str | None = None
    start: float = field(default_factory=time.time)
    end: float | None = None
    outcome: str | None = None
    rule: str | None = None
    inputs: tuple[str, ...] = ()
    run: str | None = None
    lane: str | None = None
    patch_id: str | None = None  # the change's stable id (diff_patch_id); None only where no diff exists
    name: str = ""
    extra: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.kind is not None and not isinstance(self.kind, Kind):
            raise TraceRefused(f"kind {self.kind!r} is not a trace Kind")
        if not self.name:
            if self.kind is None:
                raise TraceRefused("an event with no kind needs its legacy name")
            object.__setattr__(self, "name", self.kind.value)
        inputs = tuple(self.inputs)
        if not all(isinstance(i, str) and i for i in inputs):
            raise TraceRefused(f"{self.name}: inputs are non-empty strings, got {self.inputs!r}")
        object.__setattr__(self, "inputs", inputs)
        if self.patch_id is not None and not PATCH_ID.fullmatch(self.patch_id):
            raise TraceRefused(f"{self.name}: patch_id {self.patch_id!r} is not a git patch-id")
        if self.kind in NEEDS_WHY and not (self.rule and inputs):
            raise TraceRefused(f"a {self.kind} event names its rule and the inputs it read (row {self.row})")
        if self.kind in NEEDS_KEY and not (self.sha and self.patch_id):
            raise TraceRefused(f"a {self.kind} event is keyed by its sha and patch_id (row {self.row})")
        if fault := _payload_fault(self.kind, self.extra):
            raise TraceRefused(f"{fault} (row {self.row})")
        object.__setattr__(self, "extra", _frozen(self.extra))
        clash = [k for k in self.extra if k in _STAMPS or k in self._set()]
        if clash:
            raise TraceRefused(f"{self.name}: extra repeats {', '.join(sorted(clash))}")

    def _set(self) -> dict[str, object]:
        """The typed fields with a value, in schema order: what the record writes under their own names."""
        skip = {"start", "name", "extra"}
        out: dict[str, object] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name not in skip and v is not None and v != ():
                out[f.name] = list(v) if f.name == "inputs" else v
        return out

    def record(self) -> dict[str, object]:
        """The JSON object `emit` writes (see the module docstring)."""
        t = datetime.fromtimestamp(self.start, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # one format: UTC Z
        # ts unrounded: a reader's `since` taken just before an emit never loses the event to rounding
        return {"t": t, "ts": self.start, "event": self.name, **self._set(), **self.extra}


def _when(rec: Mapping[str, object]) -> float | None:
    """A record's start: `ts`, else its ISO `t` (drive's lines have no ts)."""
    ts = rec.get("ts")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        return float(ts)
    t = rec.get("t")
    if not isinstance(t, str):
        return None
    try:
        at = datetime.fromisoformat(t.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return at.timestamp()


def legacy(name: str, rec: Mapping[str, object], at: float | None = None) -> TraceEvent:
    """A record in today's shape as a typed event: a key named like a typed field fills it when its value has the
    field's type; drive's `fn` fills `row` too (`-` is no row); everything else stays in `extra`. The kind comes
    from a valid `kind` key, else LEGACY_KINDS. `at` defaults to the record's own time, then now."""
    typed: dict[str, object] = {}
    rest = {k: v for k, v in rec.items() if k not in _STAMPS}
    for k in _TEXT:
        if isinstance(rest.get(k), str) and rest[k] and (k != "patch_id" or PATCH_ID.fullmatch(rest[k])):
            typed[k] = rest.pop(k)  # a malformed patch_id stays in extra: an old line is read, never refused
    if isinstance(rest.get("end"), (int, float)) and not isinstance(rest["end"], bool):
        typed["end"] = float(rest.pop("end"))
    inputs = rest.get("inputs")
    if isinstance(inputs, list) and inputs and all(isinstance(i, str) and i for i in inputs):
        typed["inputs"] = tuple(rest.pop("inputs"))
    fn = rest.get("fn")
    if "row" not in typed and "row" not in rest and isinstance(fn, str) and fn and fn != "-":
        typed["row"] = fn
    raw_kind = rest.get("kind")
    kind = Kind(rest.pop("kind")) if raw_kind in Kind.__members__.values() else None
    if kind is None and "kind" not in rest:
        kind = LEGACY_KINDS.get(name)
    if kind in NEEDS_WHY and not (typed.get("rule") and typed.get("inputs")):
        rest["kind"], kind = kind.value, None  # an old refuse or held line without its why: kept, never typed
    if kind in NEEDS_KEY and not (typed.get("sha") and typed.get("patch_id")):
        rest["kind"], kind = kind.value, None  # an old verified line without its key: kept, never typed
    if _payload_fault(kind, rest):
        rest["kind"], kind = kind.value, None  # a line without its kind's payload: kept, never typed
    start = at if at is not None else _when(rec)
    return TraceEvent(kind, start=time.time() if start is None else start, name=name, extra=rest, **typed)


_TYPED = frozenset(f.name for f in fields(TraceEvent)) - {"kind", "start", "name", "extra"}


def typed(kind: Kind | str, name: str, at: float | None = None, /, **kw: object) -> TraceEvent:
    """A new emit site's event, strict where `legacy` is lenient: a key named like a typed field fills it (a bad value
    is refused at construction), every other key goes to `extra`; `at` defaults to now. kind, name and at are positional-only, so a data key
    named name or at stays data (kind is a typed field). The harness's `event` builds
    with it when a caller names the kind."""
    own = {k: (tuple(v) if k == "inputs" and isinstance(v, list) else v) for k, v in kw.items() if k in _TYPED}
    rest = {k: v for k, v in kw.items() if k not in _TYPED}
    try:
        kind = Kind(kind)
    except ValueError as e:
        raise TraceRefused(f"{name}: kind {kind!r} is not a trace Kind") from e
    return TraceEvent(kind, start=time.time() if at is None else at, name=name, extra=rest, **own)


def emit(path: Path | str, ev: TraceEvent) -> None:
    """Append ev to the trace file at path, then rotate it when over MAX_BYTES: the one writer of log.jsonl and
    events.jsonl. One line, one write call, LF endings; the folder is made when missing. Threads take the process lock,
    processes (drive and land.py share log.jsonl) the trace's lock file, so a rotation never drops another's line."""
    path = Path(path)
    line = json.dumps(ev.record()) + "\n"  # ASCII: every reader decodes it, whatever its encoding
    with _APPEND:
        path.parent.mkdir(parents=True, exist_ok=True)
        held = _hold(path.with_name(f"{path.name}.lock"))
        try:
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
            try:
                rotate(path, now=ev.start)
            except OSError:  # Windows: another handle has the file open; the line stands, the next emit retries
                pass
        finally:
            drivelock.drop(held)


def _hold(lock: Path, wait_s: float = LOCK_WAIT_S) -> Path:
    """Take the trace's lock file (drivelock.take, the skill's one exclusive-file lock; a dead holder's is taken over),
    retrying while a live process holds it; Held after wait_s, so a stuck holder is loud, never a lost line."""
    end = time.monotonic() + wait_s
    while True:
        try:
            drivelock.take(lock, "tracelog.emit")
            return lock
        except drivelock.Held:
            if time.monotonic() > end:
                raise
            time.sleep(0.01)


def log_event(path: Path | str, fn: str | None, event: str, detail: str = "", seconds: float = 0.0,
              tokens: int | None = None, at: float | None = None, **more: object) -> TraceEvent:
    """Drive's line (Driver.log's body, land.py, watchdog and verdict call it): fn, event, detail, seconds and tokens
    as drive's readers read them, `more` after them. Returns the event written."""
    rec = {"fn": fn, "detail": detail, "seconds": round(seconds, 1), "tokens": tokens, **more}
    ev = legacy(event, rec, at)
    emit(path, ev)
    return ev


def emit_why(path: Path | str, kind: Kind, rule: str, inputs: tuple[str, ...] | list[str], fn: str | None = None,
             event: str = "", detail: str = "", seconds: float = 0.0, at: float | None = None,
             **typed: object) -> TraceEvent:
    """The one emitter of a refusal, hold, defer or defect (T2; skill_lint's closure check reads calls to it): drive's
    line shape (log_event's), its kind, the rule it applied and the inputs it read. Built strictly, never through
    `legacy`'s demotion: a kind outside WHY_KINDS, an empty rule or no inputs is refused before anything is written.
    `event` keeps the name today's readers key on (land_fail, reset_refused); `typed` sets step, sha, outcome and
    the other typed fields, any other key goes after drive's (slowest). `fn` is the row unless `row` is given."""
    if kind not in WHY_KINDS:
        raise TraceRefused(f"emit_why writes {', '.join(sorted(WHY_KINDS))}, not {kind!r}")
    inputs = tuple(inputs)
    if not rule or not inputs:
        raise TraceRefused(f"a {kind} event names its rule and the inputs it read (row {fn}, event {event or kind})")
    own = {f.name for f in fields(TraceEvent)} - {"kind", "rule", "inputs", "start", "name", "extra"}
    fixed = {k: v for k, v in typed.items() if k in own}
    if "row" not in fixed and fn and fn != "-":
        fixed["row"] = fn
    extra = {"fn": fn, "detail": detail, "seconds": round(seconds, 1), "tokens": None,
             **{k: v for k, v in typed.items() if k not in own}}  # more of drive's keys, such as slowest
    ev = TraceEvent(kind, rule=rule, inputs=inputs, name=event or kind.value, extra=extra,
                    start=time.time() if at is None else at, **fixed)  # type: ignore[arg-type]
    emit(path, ev)
    return ev


def emit_defect(path: Path | str, e: BaseException, where: str, fn: str | None = None, event: str = "defect",
                detail: str = "", seconds: float = 0.0, **typed: object) -> TraceEvent:
    """A loop top level's uncaught exception (T2): kind defect, the exception's type its rule, where it ran and the
    frame it was raised in (`file:line`) its inputs."""
    tb = traceback.extract_tb(e.__traceback__)
    frame = f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "no traceback"
    return emit_why(path, Kind.DEFECT, type(e).__name__, (where, frame), fn, event,
                    detail or f"{type(e).__name__}: {e}", seconds, **typed)


# ---- rotation: old records move to a dated gzip archive beside the file (moved from the harness's jsonl_rotate) -----

def archive_dir(path: Path) -> Path:
    return path.with_name(f"{path.stem}-archive")


def _line_when(line: bytes | str) -> float | None:
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    return _when(rec) if isinstance(rec, dict) else None


def _newest_in(archive: Path) -> float:
    """An archive's newest record time, from its name."""
    stamp = archive.name.split("-", 1)[1].removesuffix(".jsonl.gz")
    return datetime.strptime(stamp, _STAMP).replace(tzinfo=timezone.utc).timestamp()


def _replace(path: Path, data: bytes) -> None:
    """Write path whole through a fsynced temp beside it: a reader sees the old file or the new one."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def rotate(path: Path | str, max_bytes: int = MAX_BYTES, keep_s: float = KEEP_S, now: float | None = None) -> Path | None:
    """Over max_bytes, archive the records older than keep_s: archive first, then cut, so a crash duplicates (read
    drops them), never loses. The caller holds the trace's lock (emit does). Returns the archive written, or None."""
    path = Path(path)
    size = path.stat().st_size
    if size <= max_bytes or size < _NOTHING_OLD_AT.get(str(path), 0):
        return None
    data = path.read_bytes()
    cutoff, cut, newest = (time.time() if now is None else now) - keep_s, 0, 0.0
    for line in data.splitlines(keepends=True):
        at = _line_when(line)
        if at is not None and at >= cutoff:
            break
        cut, newest = cut + len(line), max(newest, at or 0.0)
    if not cut:
        _NOTHING_OLD_AT[str(path)] = len(data) + RETRY_AFTER_BYTES
        return None
    out = archive_dir(path) / f"{path.stem}-{datetime.fromtimestamp(newest, timezone.utc).strftime(_STAMP)}.jsonl.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    _replace(out, gzip.compress(data[:cut], mtime=0))
    _replace(path, data[cut:])
    return out


def slim_if_over(path: Path, to: Path, max_bytes: int, keep_s: float, now: float,
                 when: Callable[[dict], float | None], slim: Callable[[dict], dict | None]) -> Path | None:
    """A typed ledger's rotation (the harness's receipts and perf debt): over max_bytes, each record older than keep_s
    that `slim` shortens (None = lean) is rewritten in place, its full line archived first (a crash duplicates, never
    loses). No line moves, so the ledger's keys stay where its readers look. The caller holds the ledger's lock."""
    size = path.stat().st_size
    if size <= max_bytes or size < _NOTHING_OLD_AT.get(str(path), 0):
        return None
    old, kept, newest = [], [], 0.0
    for line in path.read_bytes().splitlines(keepends=True):
        try:
            rec = json.loads(line)
            at = when(rec)
            lean = slim(rec) if at is not None and at < now - keep_s else None
        except (ValueError, AttributeError, TypeError):
            lean = None
        if lean is None:
            kept.append(line)
            continue
        old.append(line)
        newest = max(newest, at)
        kept.append((json.dumps(lean) + "\n").encode("utf-8"))
    if not old:
        _NOTHING_OLD_AT[str(path)] = size + RETRY_AFTER_BYTES
        return None
    to.mkdir(parents=True, exist_ok=True)
    out = to / f"{path.stem}-{datetime.fromtimestamp(newest, timezone.utc).strftime(_STAMP)}.jsonl.gz"
    _replace(out, (out.read_bytes() if out.exists() else b"") + gzip.compress(b"".join(old), mtime=0))
    _replace(path, b"".join(kept))
    return out


def _archived(path: Path, since: float | None, first: float | None, after: Cursor | None) -> list[TraceEvent]:
    """The archives' events older than the live file's first (`first`, a crash's duplicates dropped), oldest first:
    back to `since`, or after the cursor's line when `after` is given (all of them if no archive holds that line: a
    reader sees a line twice rather than never)."""
    chunks: list[list[TraceEvent]] = []
    for f in sorted(archive_dir(path).glob("*.jsonl.gz"), reverse=True):
        if since is not None and _newest_in(f) + _STAMP_S < since:
            break
        data = gzip.decompress(f.read_bytes())
        begin = None if after is None else _resume(data, after)
        chunks.append([e for e in map(parse, data[begin or 0:].splitlines()) if e and (first is None or e.start < first)])
        if begin is not None or since is not None and chunks[-1] and chunks[-1][0].start < since:
            break
    return [e for chunk in reversed(chunks) for e in chunk]


# ---- reading: the one parse of a trace line, and of a file's span ---------------------------------------------------

@dataclass(frozen=True)
class Cursor:
    """Where a read stopped: the byte offset just past the last whole line it returned, and that line's sha1 and length.
    A rotation cuts the file's head, so an offset alone goes stale: a read from a cursor whose line no longer ends at
    its offset finds the line again and resumes after it (archived=True also returns the rotated lines after it)."""
    offset: int = 0
    mark: str = ""  # sha1 hex of the last line read, newline included; "" is the file's start
    mark_len: int = 0


@dataclass(frozen=True)
class Trace:
    """A read's events in file order (archived ones first) and the cursor to read on from."""
    events: tuple[TraceEvent, ...]
    cursor: Cursor


def parse(line: bytes | str) -> TraceEvent | None:
    """One trace line as a typed event; None for a blank, half-written or non-object line or one with no `event` name,
    as every reader skipped them. The desk relay parses its shipped lines here too."""
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict) or not isinstance(rec.get("event"), str) or not rec["event"]:
        return None
    return legacy(rec["event"], rec, at=_when(rec) or 0.0)


def _digest(line: bytes) -> str:
    return hashlib.sha1(line).hexdigest()


def _resume(data: bytes, cur: Cursor) -> int | None:
    """The offset to read data on from: the cursor's own when its line still ends there, else just past the first line
    with its digest (the file was rotated under it); None when that line is gone from data."""
    if not cur.mark:
        return 0
    if cur.mark_len <= cur.offset <= len(data) and _digest(data[cur.offset - cur.mark_len:cur.offset]) == cur.mark:
        return cur.offset
    at = 0
    for line in data.splitlines(keepends=True):
        at += len(line)
        if len(line) == cur.mark_len and _digest(line) == cur.mark:
            return at
    return None


def read(path: Path | str, since: float | None = None, tail_bytes: int | None = None, cursor: Cursor | None = None,
         archived: bool = False) -> Trace:
    """The trace file's events in file order and a cursor past the last whole line. `since` (epoch seconds) keeps the
    events from it on; `tail_bytes` reads only the file's last bytes (its first, cut line dropped); `cursor` reads
    what was appended after an earlier read; `archived` puts the rotated archives back first (back to `since`, or
    after the cursor's line), a crash's duplicates dropped. A half-written last line is left for the next read.
    A trace dir folds its process files (`process_file`): their events in time order and no cursor (one is a file's)."""
    if tail_bytes is not None and (cursor is not None or archived or tail_bytes < 0):
        raise TraceRefused("tail_bytes reads the live file's end: never with a cursor or the archives, never negative")
    path = Path(path)
    if path.is_dir():
        if cursor is not None or tail_bytes is not None:
            raise TraceRefused(f"a trace dir's read folds its process files: no cursor or tail_bytes ({path})")
        files = sorted(f for f in path.glob("*.jsonl") if _PROCESS_FILE.fullmatch(f.name))
        return Trace(_by_time(e for f in files for e in read(f, since, archived=archived).events), Cursor())
    data, base = _load(path, tail_bytes, cursor)
    begin, lost = 0, False
    if tail_bytes is not None:
        begin = 0 if base == 0 else data.find(b"\n") + 1 or len(data)
    elif cursor is not None:
        found = cursor.mark_len if base and _digest(data[:cursor.mark_len]) == cursor.mark else None
        if found is None and base:
            data, base = _load(path, None, None)
        found = _resume(data, cursor) if found is None else found
        begin, lost = (0, True) if found is None else (found, False)
    stop = data.rfind(b"\n") + 1
    lines = data[begin:stop].splitlines(keepends=True)
    events = [e for e in map(parse, lines) if e is not None]
    if archived and (cursor is None or lost):
        first = events[0].start if events else None
        events = _archived(path, since, first, cursor if lost else None) + events
    if since is not None:
        events = [e for e in events if e.start >= since]
    last = data[data.rfind(b"\n", 0, stop - 1) + 1:stop] if stop else b""
    return Trace(tuple(events), Cursor(base + stop, _digest(last), len(last)) if stop else cursor or Cursor())


# ---- per-process files and a cloud session's trace ref (function-tags plan 8f, TG6) ---------------------------------
# Hooks and the codesearch server are processes of their own and _APPEND is one process's lock, so each writes its own
# file; `read` of the dir folds them. A cloud session's files reach the project as a commit on its trace_ref (the kit's
# push); `read_ref` folds them with host cloud (the fetch, the write into the project trace and the ref's delete: T7).
CLOUD_HOST = "cloud"
_PROCESS_FILE = re.compile(r"(?P<session>.+)-(?P<pid>[0-9]+)\.jsonl")


def _session(session: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", session):
        raise TraceRefused(f"session {session!r} is no file or ref name: letters, digits, '.', '_' and '-' only")
    return session


def process_file(trace_dir: Path | str, session: str, pid: int | None = None) -> Path:
    """The trace file of one process of a session: `<trace_dir>/<session>-<pid>.jsonl` (pid default this one's)."""
    return Path(trace_dir) / f"{_session(session)}-{os.getpid() if pid is None else pid}.jsonl"


def trace_ref(session: str) -> str:
    """The ref a cloud session's trace files are pushed on and fetched from."""
    return f"refs/trace/{_session(session)}"


def _by_time(events: Iterable[TraceEvent]) -> tuple[TraceEvent, ...]:
    return tuple(sorted(events, key=lambda e: e.start))  # stable: one file's events with one start keep their order


def read_ref(repo: Path | str, session: str) -> tuple[TraceEvent, ...]:
    """The events of the session's process files in the commit at its fetched trace_ref (any folder), in time order,
    each with host CLOUD_HOST. A ref not in repo is refused, never an empty fold."""
    ref = trace_ref(session)
    got = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], cwd=repo, capture_output=True)
    if got.returncode:
        raise TraceRefused(f"no trace ref {ref} in {repo}")
    names = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", ref], cwd=repo, capture_output=True,
                           check=True).stdout.decode("utf-8").split("\0")
    out = []
    for name in names:
        m = _PROCESS_FILE.fullmatch(name.rsplit("/", 1)[-1])
        if m and m["session"] == session:
            data = subprocess.run(["git", "show", f"{ref}:{name}"], cwd=repo, capture_output=True, check=True).stdout
            out += [replace(e, host=CLOUD_HOST) for e in map(parse, data.splitlines()) if e is not None]
    return _by_time(out)


def _load(path: Path, tail_bytes: int | None, cursor: Cursor | None) -> tuple[bytes, int]:
    """The bytes a read needs and the file offset they start at: the tail (one byte early, to see a line start), from
    the cursor's line on while it can still be there, else the whole file."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            base = 0
            if tail_bytes is not None:
                base = max(0, size - tail_bytes - 1)
            elif cursor is not None and cursor.mark and cursor.mark_len <= cursor.offset <= size:
                base = cursor.offset - cursor.mark_len
            fh.seek(base)
            return fh.read(), base
    except FileNotFoundError:
        return b"", 0


def end(path: Path | str) -> Cursor:
    """A cursor at the file's last whole line, read from the end: where a reader of only what follows starts."""
    try:
        fh = Path(path).open("rb")
    except FileNotFoundError:
        return Cursor()
    with fh:
        size, chunk = fh.seek(0, os.SEEK_END), 4096
        while True:
            base = max(0, size - chunk)
            fh.seek(base)
            data = fh.read()
            stop = data.rfind(b"\n") + 1
            start = data.rfind(b"\n", 0, max(stop - 1, 0)) + 1
            if stop and (start or not base):
                return Cursor(base + stop, _digest(data[start:stop]), stop - start)
            if not base:
                return Cursor()
            chunk *= 2
def events(path: Path | str, *names: str) -> list[TraceEvent]:
    """The trace file's events whose record name (`event`) is one of `names`, in file order: the one reader for code
    that reads only its own records (a land's end, say) of a file every step writes to (N69)."""
    return [e for e in read(path).events if e.name in names]


def diff_patch_id(diff: str, cwd: Path | str | None = None) -> str | None:
    """The stable patch-id of a diff (`git patch-id --stable`): equal for the same change on any base, whitespace in
    context aside. None for an empty diff, which has no id."""
    if not diff.strip():
        return None
    out = subprocess.run(["git", "patch-id", "--stable"], input=diff.encode("utf-8"), cwd=cwd, capture_output=True,
                         check=True).stdout.decode("ascii", "replace").split()
    return out[0] if out else None


def host_id() -> str:
    """This machine's id in trace events: the hub Host's id (drive's `Driver.hub` builds host_seam.hub from it), so
    this module stays a leaf that imports no host code."""
    return socket.gethostname().lower() or "unknown"



# ---- land order (plan section 3): the door's land event, and the one backfill of earlier lands ----------------------

def _git(repo: Path | str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def land_event(repo: Path | str, base: str, head: str, lane: str, row: str | None = None, step: str = "door",
               at: float | None = None) -> TraceEvent:
    """One land: `head` landed on branch `lane` over `base`. sha is head's, patch_id the change's (base to head), and
    extra.repo the repo's name, so one trace holds both repos' lands in order."""
    url = _git(repo, "remote", "get-url", "origin") if _git(repo, "remote") else str(Path(repo).resolve())
    name = re.sub(r"\.git$", "", re.split(r"[\\/:]", url.rstrip("/\\"))[-1])
    sha = _git(repo, "rev-parse", f"{head}^{{commit}}")
    pid = diff_patch_id(_git(repo, "diff", "--binary", base, head) + "\n", cwd=repo)
    return TraceEvent(Kind.LAND, row=row, sha=sha, host=host_id(), step=step, lane=lane, patch_id=pid,
                      start=time.time() if at is None else at, extra={"repo": name})


def backfill_lands(trace: Path | str, repo: Path | str, ref: str, lane: str, before: str) -> list[TraceEvent]:
    """Emit a land event for each first-parent commit of `ref` not in `before`, oldest first, at its commit time;
    a sha the trace already has a land for is skipped, so a second run writes nothing."""
    have = {e.sha for e in read(trace, archived=True).events if e.kind is Kind.LAND}
    out = []
    for line in _git(repo, "rev-list", "--first-parent", "--reverse", "--format=%ct", f"{before}..{ref}").splitlines():
        if line.startswith("commit "):
            sha = line.split()[1]
            continue
        if sha in have:
            continue
        ev = land_event(repo, f"{sha}^1", sha, lane, step="backfill", at=float(line))
        emit(trace, ev)
        out.append(ev)
    return out


# ---- the run report (plan section 3, T5): one pure function over the typed events, one CLI --------------------------
# Every join between events is on patch_id, never row (N65: trunk pushes carry no row); a row is only an output label
# and the FUNCTIONS key. Extension seam: a new number is a Report field filled by its own `_<number>` function and named
# in `lines`; readers (verdict.py's rate, the harness's throughput and devping card) read Report, never a trace file.
MIN_HOURS = 0.25  # a window shorter than this would swing the rate (verdict.py's floor)
SLOWEST = 10
TOP_GAPS = 10  # the vocabulary grows from this list by a reviewed edit (function-tags plan section 7)
CACHE_HOUR_S = 3600  # a tag call with another this close before it reads the whole prefix (plan section 3)


class Outcome(StrEnum):
    """The outcomes the report decides on; a held event's outcome is an anchors.HeldWhy value instead."""
    PASS = "pass"  # a check that passed; any other check outcome is red
    ADMIT = "admit"  # a `defer admit`: the deferred change is let through


@dataclass(frozen=True)
class StepRed:
    step: str  # "-" for a check event with no step
    red: int
    runs: int

    @property
    def share(self) -> float:
        return self.red / self.runs


@dataclass(frozen=True)
class Slow:
    kind: Kind | None
    step: str | None
    row: str | None
    run: str | None
    seconds: float


@dataclass(frozen=True)
class Held:
    """A change that waits unverified: its row, the row's FUNCTIONS status cell ("" when FUNCTIONS has no such row),
    why (None for a reason HeldWhy does not name: fail closed, shown as unknown) and the rule and inputs of the
    change's last refuse or held event."""
    row: str | None
    status: str
    why: anchors.HeldWhy | None
    rule: str | None
    inputs: tuple[str, ...]
    at: float  # epoch seconds


@dataclass(frozen=True)
class FalseRefusal:
    """A refusal whose change (the same patch_id: no code change) later landed after `because`: an OVERRULE, a DEFER
    admit or a CHECK, the refused step passing on the same change."""
    row: str | None
    step: str | None
    rule: str | None
    patch_id: str
    at: float
    because: Kind


@dataclass(frozen=True)
class Count:
    """How many events share a key: a row ("-" for none), a rule or a word."""
    key: str
    n: int


@dataclass(frozen=True)
class TagCost:
    """A tag run's calls and TagCall's sums (run "-" for calls with none)."""
    run: str
    calls: int
    items: int
    input: int
    output: int
    cache_write: int
    cache_read: int
    ms: int


@dataclass(frozen=True)
class UnderPrefix:
    """A tag call that read less than its prefix while another call ran less than CACHE_HOUR_S before it."""
    run: str | None
    at: float
    cache_read: int
    prefix: int


@dataclass(frozen=True)
class Report:
    since: float | None  # epoch seconds, as TraceEvent's start and end
    until: float | None
    hours: float | None  # the window, at least MIN_HOURS; None with no events
    proven: tuple[str, ...]  # rows whose change has a land and a verified event, by verification time (N57)
    red: tuple[StepRed, ...]  # per check step, worst share first
    pushes: StepRed  # every checked change (step "*"): red when any of its checks is red
    round_median: float | None  # verifier round seconds, from verified events with an end
    round_p90: float | None
    slowest: tuple[Slow, ...]  # the SLOWEST longest events with an end
    held: tuple[Held, ...]  # by row
    refusals: int
    false_refusals: tuple[FalseRefusal, ...]
    defects: int
    searches: tuple[Count, ...] = ()  # per row, most first
    refusal_rules: tuple[Count, ...] = ()  # refuse events per rule, most first
    gaps: tuple[Count, ...] = ()  # the TOP_GAPS vocab_gap words, most first
    tag_cost: tuple[TagCost, ...] = ()  # per run
    under_prefix: tuple[UnderPrefix, ...] = ()

    @property
    def proven_per_h(self) -> float:
        return len(self.proven) / self.hours if self.hours else 0.0

    @property
    def red_share(self) -> float | None:
        """The push red share: red checked changes over all of them; None with no check."""
        return self.pushes.share if self.pushes.runs else None

    def to_json(self) -> dict:
        """The fields, and the shares and rate derived from them, so no reader derives them again."""
        out = json.loads(json.dumps(asdict(self)))
        for step, red in zip(out["red"], self.red):
            step["share"] = red.share
        return out | {"proven_per_h": self.proven_per_h, "red_share": self.red_share}

    def lines(self) -> list[str]:
        def sec(s: float | None) -> str:
            return "-" if s is None else f"{s / 60:.1f}m"
        out = [f"proven/h {self.proven_per_h:.2f} ({len(self.proven)} rows in {self.hours or 0:.2f} h)",
               "red share " + (f"{self.red_share:.0%} of {self.pushes.runs} pushes; " +
                               ", ".join(f"{s.step} {s.red}/{s.runs}" for s in self.red) if self.red else "none"),
               f"verifier round median {sec(self.round_median)} p90 {sec(self.round_p90)}",
               "slowest " + (", ".join(f"{s.kind or '-'}:{s.step} {s.row or '-'} {sec(s.seconds)}"
                                       for s in self.slowest) or "none")]
        out += [f"held {h.row or '-'} [{h.status or 'not in FUNCTIONS'}] {h.why or 'unknown'}: {h.rule} "
                f"({', '.join(h.inputs)})" for h in self.held]
        out.append(f"false refusals {len(self.false_refusals)} of {self.refusals}" +
                   "".join(f"; {f.row or '-'} {f.step} {f.rule} after {f.because}" for f in self.false_refusals))
        out.append(f"defects {self.defects}")

        def counts(cs: tuple[Count, ...]) -> str:
            return ", ".join(f"{c.key} {c.n}" for c in cs) or "none"
        out += [f"searches per row {counts(self.searches)}", f"refusals by rule {counts(self.refusal_rules)}",
                f"top gap words {counts(self.gaps)}",
                "tag cost " + ("; ".join(f"{t.run}: {t.calls} calls, {t.items} items, tokens in {t.input} out "
                                         f"{t.output} cache write {t.cache_write} read {t.cache_read}, "
                                         f"{t.ms / 1000:.1f}s" for t in self.tag_cost) or "none"),
                "reads under the prefix " + (", ".join(f"{u.run or '-'} {u.cache_read}/{u.prefix}"
                                                       for u in self.under_prefix) or "none")]
        return out


class _Changes:
    """The events joined on patch_id: the one join of the report (N65). A change's row is the first row any of its
    events names (a trunk push names none; its land or claim does)."""

    def __init__(self, events: list[TraceEvent]) -> None:
        self.of: dict[str, list[TraceEvent]] = {}
        for e in events:
            if e.patch_id:
                self.of.setdefault(e.patch_id, []).append(e)

    def row(self, e: TraceEvent) -> str | None:
        return e.row or next((o.row for o in self.of.get(e.patch_id or "", ()) if o.row), None)

    def landed(self, patch_id: str) -> bool:
        return any(o.kind is Kind.LAND for o in self.of.get(patch_id, ()))


def _ended(e: TraceEvent) -> float:
    return e.end or e.start


def _seconds(e: TraceEvent) -> float | None:
    return e.end - e.start if e.end is not None else None


def _proven(win: list[TraceEvent], changes: _Changes) -> tuple[str, ...]:
    """Rows of the changes verified in the window that also landed, in verification order."""
    return tuple(dict.fromkeys(row for e in win if e.kind is Kind.VERIFIED and e.patch_id
                               and changes.landed(e.patch_id) and (row := changes.row(e))))


def _red(win: list[TraceEvent]) -> tuple[StepRed, ...]:
    runs: dict[str, list[bool]] = {}
    for e in win:
        if e.kind is Kind.CHECK:
            runs.setdefault(e.step or "-", []).append(e.outcome != Outcome.PASS)
    return tuple(sorted((StepRed(s, sum(r), len(r)) for s, r in runs.items()), key=lambda s: (-s.share, s.step)))


def _pushes(win: list[TraceEvent]) -> StepRed:
    """The checked changes, joined on patch_id (a check with none is a change of its own), and the red ones."""
    red: dict[object, bool] = {}
    for e in win:
        if e.kind is Kind.CHECK:
            key = e.patch_id or id(e)
            red[key] = red.get(key, False) or e.outcome != Outcome.PASS
    return StepRed("*", sum(red.values()), len(red))


def _rounds(win: list[TraceEvent]) -> tuple[float | None, float | None]:
    secs = sorted(s for e in win if e.kind is Kind.VERIFIED and (s := _seconds(e)) is not None)
    if not secs:
        return None, None
    return statistics.median(secs), secs[math.ceil(0.9 * len(secs)) - 1]  # p90: the nearest rank


def _slowest(win: list[TraceEvent], changes: _Changes) -> tuple[Slow, ...]:
    timed = [Slow(e.kind, e.step, changes.row(e), e.run, s) for e in win if (s := _seconds(e)) is not None]
    return tuple(sorted(timed, key=lambda s: -s.seconds)[:SLOWEST])


def _why(outcome: str | None) -> anchors.HeldWhy | None:
    try:
        return anchors.HeldWhy(outcome)
    except ValueError:
        return None


def _held(evs: list[TraceEvent], changes: _Changes, cells: Mapping[str, fntable.FnRow]) -> tuple[Held, ...]:
    """Each row's last held change that no later verified event of the same change follows, unless FUNCTIONS, the
    committed truth, says the row is proven. A held event with no patch_id never clears from the trace."""
    waiting: dict[object, TraceEvent] = {}
    said: dict[object, TraceEvent] = {}  # the last refuse or held event per change
    for e in evs:
        key = e.patch_id or id(e)
        if e.kind is Kind.HELD:
            waiting[key] = e
        elif e.kind is Kind.VERIFIED:
            waiting.pop(key, None)
        if e.kind in (Kind.HELD, Kind.REFUSE):
            said[key] = e
    by_row: dict[str | None, Held] = {}
    for key, e in sorted(waiting.items(), key=lambda held: held[1].start):  # a row's later hold overwrites
        row = changes.row(e)
        status = cells[row].status if row in cells else ""
        if status != "proven":
            last = said[key]
            by_row[row] = Held(row, status, _why(e.outcome), last.rule, last.inputs, last.start)
    return tuple(by_row[r] for r in sorted(by_row, key=lambda r: (r is None, r or "")))


def _excuse(refused: TraceEvent, between: Iterable[TraceEvent]) -> Kind | None:
    """The first event of the refused change in `between` that lets it through unchanged: a rerun counts only on the
    same tree (the refused sha), so the change passing on another base is no excuse."""
    for e in between:
        if e.kind is Kind.OVERRULE or (e.kind is Kind.DEFER and e.outcome == Outcome.ADMIT) or (
                e.kind is Kind.CHECK and e.step == refused.step and e.outcome == Outcome.PASS
                and refused.sha is not None and e.sha == refused.sha):
            return e.kind
    return None


def _false_refusals(evs: list[TraceEvent], changes: _Changes, since: float | None) -> tuple[FalseRefusal, ...]:
    """The refusals from `since` on whose change later landed after an excuse; what followed each is read from every
    later event of the same patch_id. A refusal with no patch_id has no change to follow: never counted false."""
    out = []
    for r in evs:
        if r.kind is not Kind.REFUSE or not r.patch_id or (since is not None and r.start < since):
            continue
        change = changes.of[r.patch_id]
        later = change[next(i for i, e in enumerate(change) if e is r) + 1:]
        land = next((i for i, e in enumerate(later) if e.kind is Kind.LAND), None)
        because = None if land is None else _excuse(r, later[:land])
        if because is not None:
            out.append(FalseRefusal(changes.row(r), r.step, r.rule, r.patch_id, r.start, because))
    return tuple(out)


def _counts(keys: Iterable[str], top: int | None = None) -> tuple[Count, ...]:
    return tuple(Count(k, n) for k, n in sorted(Counter(keys).items(), key=lambda kn: (-kn[1], kn[0]))[:top])


def _tag_cost(win: list[TraceEvent]) -> tuple[TagCost, ...]:
    runs: dict[str, list[TagCall]] = {}
    for e in win:
        if isinstance(c := payload(e), TagCall):
            runs.setdefault(e.run or "-", []).append(c)
    sums = ("items", "input", "output", "cache_write", "cache_read", "ms")
    return tuple(TagCost(run, len(cs), **{f: sum(getattr(c, f) for c in cs) for f in sums})
                 for run, cs in sorted(runs.items()))


def _under_prefix(evs: list[TraceEvent], since: float | None) -> tuple[UnderPrefix, ...]:
    """The window's tag calls under their prefix that are not the first of their hour (any earlier call counts)."""
    calls = [(e, c) for e in evs if isinstance(c := payload(e), TagCall)]
    return tuple(UnderPrefix(e.run, e.start, c.cache_read, c.prefix) for i, (e, c) in enumerate(calls)
                 if (since is None or e.start >= since) and c.under_prefix
                 and i and e.start - calls[i - 1][0].start < CACHE_HOUR_S)


def report(events: Iterable[TraceEvent], cells: Mapping[str, fntable.FnRow], since: float | None = None, *,
           until: float | None = None) -> Report:
    """The run report of `events` (whole traces, as `read` returns them; several files' events may be mixed): the
    rates, red shares, rounds, slowest steps, refusals and defects of the events starting at or after `since` up to
    `until` (default: the last one's end), both epoch seconds; why each held change waits and what followed a refusal
    read every event. `cells`: the FUNCTIONS rows by id (fntable.FnTable.by_id)."""
    evs = sorted(events, key=lambda e: e.start)  # stable: one file's events with one start keep their order
    changes = _Changes(evs)
    win = [e for e in evs if since is None or e.start >= since]  # the rates' window; held and landings read all
    if not win:
        return Report(since, until, None, (), (), StepRed("*", 0, 0), None, None, (), _held(evs, changes, cells), 0,
                      (), 0)
    until = until or max(_ended(e) for e in win)
    hours = max((until - (win[0].start if since is None else since)) / 3600, MIN_HOURS)
    median, p90 = _rounds(win)
    return Report(since, until, hours, _proven(win, changes), _red(win), _pushes(win), median, p90,
                  _slowest(win, changes),
                  _held(evs, changes, cells), sum(e.kind is Kind.REFUSE for e in win),
                  _false_refusals(evs, changes, since), sum(e.kind is Kind.DEFECT for e in win),
                  searches=_counts(e.row or "-" for e in win if e.kind is Kind.SEARCH),
                  refusal_rules=_counts(e.rule or "-" for e in win if e.kind is Kind.REFUSE),
                  gaps=_counts((g.word for e in win if isinstance(g := payload(e), VocabGap)), TOP_GAPS),
                  tag_cost=_tag_cost(win), under_prefix=_under_prefix(evs, since))


def _report_cli(a) -> int:
    """`report`: every trace file named (default the project's drive log), read whole with its archives."""
    repo = Path(a.repo)
    traces = [Path(t) for t in a.trace or [repo / ".overhaul" / "log.jsonl"]]
    try:
        missing = [str(t) for t in traces if not t.exists()]  # a file, or a dir of process files
        if missing:  # fail closed: a mistyped path is no empty report
            raise FileNotFoundError(f"no trace file {', '.join(missing)}")
        cells = fntable.read(Path(a.functions or repo / anchors.FUNCTIONS_DEFAULT).read_text(encoding="utf-8")).by_id()
        rep = report([e for t in traces for e in read(t, archived=True).events], cells, a.since)
    except (OSError, fntable.FnTableError) as err:  # fail closed: no report from an unreadable trace or FUNCTIONS
        print(f"tracelog.py report: {err}", file=sys.stderr)
        return 2
    print(json.dumps(rep.to_json(), indent=1) if a.json else "\n".join(rep.lines()))
    return 0


def main(argv: list[str] | None = None) -> int:
    """py -3 tracelog.py land --trace T --repo R --base B --head H --lane L [--row BRANCH]
       py -3 tracelog.py backfill-lands --trace T --repo R --ref origin/harness-next --lane harness-next --before origin/main
    Prints the land events written, one line each.
       py -3 tracelog.py report [--trace T]... [--repo R] [--functions F] [--since ISO] [--json]
    Prints the run report (exit 2, no report, on a missing trace or an unreadable FUNCTIONS)."""
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="trace land events and the run report (RELEASE-harness-next section 3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("land")
    many = sub.add_parser("backfill-lands")
    rep = sub.add_parser("report", help="the run report over the project's trace files")
    rep.add_argument("--trace", action="append",
                     help="a trace file or process files' dir, once each (default <repo>/.overhaul/log.jsonl)")
    rep.add_argument("--repo", default=".")
    rep.add_argument("--functions", help=f"FUNCTIONS (default <repo>/{anchors.FUNCTIONS_DEFAULT})")
    rep.add_argument("--since", type=lambda s: datetime.fromisoformat(s).timestamp(), help="ISO time")
    rep.add_argument("--json", action="store_true")
    for p in (one, many):
        p.add_argument("--trace", required=True)
        p.add_argument("--repo", required=True)
        p.add_argument("--lane", required=True)
    one.add_argument("--base", required=True)
    one.add_argument("--head", required=True)
    one.add_argument("--row")
    many.add_argument("--ref", required=True)
    many.add_argument("--before", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "report":
        return _report_cli(a)
    if a.cmd == "land":
        evs = [land_event(a.repo, a.base, a.head, a.lane, a.row)]
        emit(a.trace, evs[0])
    else:
        evs = backfill_lands(a.trace, a.repo, a.ref, a.lane, a.before)
    for ev in evs:
        print(f"LAND {ev.extra['repo']} {ev.lane} {ev.sha[:12]} {ev.step}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
