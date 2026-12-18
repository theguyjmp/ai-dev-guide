"""tracelog.py: the one trace owner (RELEASE-harness-next section 3, step T1): one schema, one writer, one reader.
Named tracelog, not the plan's trace.py: the stdlib's `trace` wins `import trace` wherever this folder is appended to
sys.path (fleet-train, the harness's skillmods).

A project's trace stays where it is kept today: drive's .overhaul/log.jsonl and fleet-train's state/events.jsonl. Every
record in either is a `TraceEvent`; `emit` is the only code that appends to them (skill_lint's trace-writer check
refuses any other append) and `read` loads both today's records and new ones as typed events.
The run report (T5) over `read`'s events is tracereport.py's: this module imports nothing beside it but drivelock, so
it ships to another host with drivelock alone (remote.EMIT_SHIPPED, T7).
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
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import get_type_hints

import drivelock  # beside this script: the skill's one exclusive-file lock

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
    """Kinds of trace event.

    tags: kind, enum, event type, trace, claim, build, check, verdict, land, verified, revert, refuse, held, defect, category, classification
    """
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
    """An event the schema refuses, with the reason. Raised at construction, so a bad event is never written.

    tags: error, exception, refused, trace, schema, validation, invalid event, value error, reject, construction, bad event, never written
    """


# ---- payloads: a kind's own fields, written under their names beside the typed fields (function-tags plan, TG6) ----
# Extension seam: a kind with fields of its own is one frozen dataclass of str and int fields and one PAYLOADS entry.

@dataclass(frozen=True)
class Search:
    """A search call's query (find's words, or the item id show and callers take) and how many results it gave.

    tags: search, query, codesearch, find, payload, show, callers, item id, words, hits, trace, event, dataclass, lookup
    """
    query: str
    hits: int


@dataclass(frozen=True)
class VocabGap:
    """A query word the vocabulary does not hold (searched as typed) and the query it came in.

    tags: vocabulary, gap, missing word, query word, search, unknown term, payload, trace, dataclass, typed as, coverage, synonym
    """
    word: str
    query: str


@dataclass(frozen=True)
class TagCall:
    """One tagger call: items tagged, the model, its tokens (input, output, cache write, cache read), its time in ms
    and the fixed prefix's size in tokens (the run's first call's cache write), which every later call reads whole.

    tags: tagger, tokens, cache, model, input, output, cache read, cache write, latency, prefix, payload, trace, items, llm call, dataclass
    """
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
        """Whether the call read less cache than the fixed prefix.

        tags: cache, prefix, tokens, cache read, compare, boolean, tagger, check, under, llm, prompt caching, miss
        """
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


def _kind_fault(kind: Kind | None, own: Mapping[str, object], extra: Mapping[str, object]) -> str | None:
    """Why a record with typed fields `own` and `extra` is no `kind` event (its why, key or payload missing), else
    None: the one statement of a kind's schema, which the constructor refuses, legacy demotes and untyped reports."""
    if kind in NEEDS_WHY and not (own.get("rule") and own.get("inputs")):
        return f"a {kind} event names its rule and the inputs it read"
    if kind in NEEDS_KEY and not (own.get("sha") and own.get("patch_id")):
        return f"a {kind} event is keyed by its sha and patch_id"
    return _payload_fault(kind, extra)


def payload(ev: TraceEvent) -> Payload | None:
    """ev's payload, typed; None for a kind without one.

    tags: payload, typed, event, kind, lookup, dataclass, fields, extract, trace, convert, none, decode, schema, parse
    """
    cls = PAYLOADS.get(ev.kind) if ev.kind is not None else None
    return None if cls is None else cls(**{f.name: ev.extra[f.name] for f in fields(cls)})


def payload_event(p: Payload, at: float | None = None, /, **kw: object) -> TraceEvent:
    """The event of payload p: its kind, the typed fields in kw (row, run, step, host...) and p's fields.

    tags: payload, event, build, typed, kind, dataclass, fields, trace, create, convert, row, run, step, host, encode
    """
    kind = next(k for k, cls in PAYLOADS.items() if type(p) is cls)
    return typed(kind, kind.value, at, **kw, **asdict(p))


# ---- the search door's lane: who searched, for ALL-AT-ONCE's `searched` check (a SEARCH event before new code) ----
SEARCH_ENV: Mapping[str, str] = MappingProxyType({"trace": "OVERHAUL_TRACE", "row": "OVERHAUL_ROW", "run": "OVERHAUL_RUN"})
SEARCH_SESSION = "search"  # a search process's file in the lane's trace dir: search-<pid>.jsonl


@dataclass(frozen=True)
class SearchLane:
    """A coding agent's search identity as the driver's brief sets it: the absolute trace dir the driver reads
    (`aao start --trace`), the agent's key (its events' row) and the run.

    tags: search, lane, agent key, run, trace dir, env, identity, brief, driver, coding agent, searched, dataclass
    """
    trace: str
    row: str
    run: str

    def __post_init__(self) -> None:
        if missing := [SEARCH_ENV[f.name] for f in fields(self) if not getattr(self, f.name)]:
            raise TraceRefused(f"a search lane sets {', '.join(SEARCH_ENV.values())}; missing {', '.join(missing)}")
        if not Path(self.trace).is_absolute():
            raise TraceRefused(f"a search lane's trace dir is absolute, the one the driver reads: {self.trace!r}")

    def env(self) -> dict[str, str]:
        """The env that names this lane (what the brief's search command sets).

        tags: env, environment, lane, variables, brief, command, search, export, mapping, names, dict, driver
        """
        return {name: getattr(self, f) for f, name in SEARCH_ENV.items()}


def search_lane(env: Mapping[str, str] = os.environ) -> SearchLane | None:
    """The lane env names; None when it names none (a search outside a run). A half-set lane is refused.

    tags: search, lane, env, environment, read, identity, refuse, partial, none, agent key, run, trace dir
    """
    got = {f: env.get(name, "") for f, name in SEARCH_ENV.items()}
    return SearchLane(**got) if any(got.values()) else None


def emit_search(lane: SearchLane, step: str, query: str, hits: int) -> TraceEvent:
    """The one SEARCH emitter: a search door's call (step find, show, callers) as one typed event in this process's
    file of the lane's trace dir, its row the agent's key.

    tags: emit, search, event, trace, lane, query, hits, step, find, codesearch, searched, write, agent key, process file
    """
    ev = payload_event(Search(query, hits), row=lane.row, run=lane.run, step=step, host=host_id())
    emit(process_file(lane.trace, SEARCH_SESSION), ev)
    return ev


def _frozen(extra: Mapping[str, object]) -> Mapping[str, object]:
    return extra if isinstance(extra, MappingProxyType) else MappingProxyType(dict(extra))


@dataclass(frozen=True)
class TraceEvent:
    """One trace record. `kind` is None only for a legacy name outside the kinds; `name` is the record's `event`
    (the kind's value when not given). `start` and `end` are epoch seconds. `rule` names a RULES.md number, a ruling
    id or a typed refusal's name; `inputs` what it read. A refuse or held event without both is refused. `patch_id`
    ties a refusal to a later land of the same change (T5's false refusals): claim, build, check, verdict, land and
    revert events of a change set it; a set one that is not a patch-id is refused. A verified event is keyed by both
    its sha and its patch_id (a land is counted at its verification, never at the land).

    tags: event, trace, record, dataclass, kind, row, sha, patch id, rule, inputs, refuse, held, verified, schema, timestamp, extra, validate
    """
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
        own = {"rule": self.rule, "inputs": inputs, "sha": self.sha, "patch_id": self.patch_id}
        if fault := _kind_fault(self.kind, own, self.extra):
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
        """The JSON object `emit` writes (see the module docstring).

        tags: serialize, json, record, event, timestamp, utc, format, dict, trace, write, epoch, convert, line, name, fields
        """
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
    from a valid `kind` key, else LEGACY_KINDS. `at` defaults to the record's own time, then now.

    tags: legacy, parse, convert, lenient, record, event, typed, fields, kind, extra, patch id, drive, migrate, compatibility, timestamp
    """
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
    if _kind_fault(kind, typed, rest):  # a line without its kind's why, key or payload: kept, never typed (untyped)
        rest["kind"], kind = kind.value, None
    start = at if at is not None else _when(rec)
    return TraceEvent(kind, start=time.time() if start is None else start, name=name, extra=rest, **typed)


@dataclass(frozen=True)
class Untyped:
    """A read record that names a kind whose schema it fails (legacy keeps it with kind None): the kind and why.

    tags: untyped, unreadable, record, schema, kind, why, legacy, demoted, payload missing, trace, read, dataclass
    """
    kind: Kind
    why: str


def untyped(ev: TraceEvent) -> Untyped | None:
    """The kind ev's record names and why it is no such event, when legacy kept it untyped; None for a typed event or
    a name with no kind. A reader counts these: a record its kind's schema refuses is never silently no event.

    tags: untyped, unreadable, schema, kind, why, legacy, demoted, count, reader, report, payload, refuse, loud
    """
    named = ev.extra.get("kind") if ev.kind is None else None
    if named not in Kind.__members__.values():
        return None
    kind = Kind(named)
    own = {"rule": ev.rule, "inputs": ev.inputs, "sha": ev.sha, "patch_id": ev.patch_id}
    why = _kind_fault(kind, own, {k: v for k, v in ev.extra.items() if k != "kind"})
    return Untyped(kind, why) if why else None


_TYPED = frozenset(f.name for f in fields(TraceEvent)) - {"kind", "start", "name", "extra"}


def typed(kind: Kind | str, name: str, at: float | None = None, /, **kw: object) -> TraceEvent:
    """A new emit site's event, strict where `legacy` is lenient: a key named like a typed field fills it (a bad value
    is refused at construction), every other key goes to `extra`; `at` defaults to now. kind, name and at are positional-only, so a data key
    named name or at stays data (kind is a typed field). The harness's `event` builds
    with it when a caller names the kind.

    tags: typed, strict, event, build, kind, fields, validate, refuse, extra, factory, constructor, trace, positional only, create
    """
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
    processes (drive and land.py share log.jsonl) the trace's lock file, so a rotation never drops another's line.

    tags: emit, write, append, trace, file, jsonl, rotate, lock, thread, process, event, log, atomic, one line, ascii, persist, logging
    """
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
    as drive's readers read them, `more` after them. Returns the event written.

    tags: log, event, emit, drive, detail, seconds, tokens, legacy, trace, write, record, helper, wrapper, timing
    """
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
    the other typed fields, any other key goes after drive's (slowest). `fn` is the row unless `row` is given.

    tags: emit, refusal, hold, defer, defect, rule, inputs, why, trace, strict, validate, kind, event, reason, audit, log
    """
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
    frame it was raised in (`file:line`) its inputs.

    tags: defect, exception, traceback, emit, uncaught, error, frame, trace, log, crash, rule, location, file line, report
    """
    tb = traceback.extract_tb(e.__traceback__)
    frame = f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "no traceback"
    return emit_why(path, Kind.DEFECT, type(e).__name__, (where, frame), fn, event,
                    detail or f"{type(e).__name__}: {e}", seconds, **typed)


# ---- rotation: old records move to a dated gzip archive beside the file (moved from the harness's jsonl_rotate) -----

def archive_dir(path: Path) -> Path:
    """Return the archive folder path beside a trace file.

    tags: archive, directory, path, trace, stem, name, rotation, folder, location, resolve, log, sibling
    """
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
    drops them), never loses. The caller holds the trace's lock (emit does). Returns the archive written, or None.

    tags: rotate, archive, trace, log, size, max bytes, old records, cut, crash safe, duplicate, cutoff, retention, file, truncate, jsonl
    """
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
    loses). No line moves, so the ledger's keys stay where its readers look. The caller holds the ledger's lock.

    tags: slim, rotate, ledger, archive, shorten, size, retention, records, rewrite, in place, crash safe, receipts, compact, old lines, callback
    """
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
    its offset finds the line again and resumes after it (archived=True also returns the rotated lines after it).

    tags: cursor, offset, resume, read, trace, mark, sha1, rotation, byte offset, line, dataclass, position, incremental, checkpoint, tail
    """
    offset: int = 0
    mark: str = ""  # sha1 hex of the last line read, newline included; "" is the file's start
    mark_len: int = 0


@dataclass(frozen=True)
class Trace:
    """A read's events in file order (archived ones first) and the cursor to read on from.

    tags: trace, events, cursor, read result, dataclass, file order, archived, tuple, result, log, history, container, reader
    """
    events: tuple[TraceEvent, ...]
    cursor: Cursor


def parse(line: bytes | str) -> TraceEvent | None:
    """One trace line as a typed event; None for a blank, half-written or non-object line or one with no `event` name,
    as every reader skipped them. The desk relay parses its shipped lines here too.

    tags: parse, line, json, event, trace, decode, typed, skip blank, half written, legacy, bytes, record, validate, read
    """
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
    A trace dir folds its process files (`process_file`): their events in time order and no cursor (one is a file's).

    tags: read, trace, events, file, cursor, since, tail, archived, rotate, incremental, filter, directory, fold, log, jsonl, tail bytes
    """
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
    """The trace file of one process of a session: `<trace_dir>/<session>-<pid>.jsonl` (pid default this one's).

    tags: path, trace, process, session, pid, file name, jsonl, directory, per process, resolve, location, format, log
    """
    return Path(trace_dir) / f"{_session(session)}-{os.getpid() if pid is None else pid}.jsonl"


def trace_ref(session: str) -> str:
    """The ref a cloud session's trace files are pushed on and fetched from.

    tags: git ref, trace, session, push, fetch, cloud, name, refs, path, format, remote, resolve, branch, ref name
    """
    return f"refs/trace/{_session(session)}"


def _by_time(events: Iterable[TraceEvent]) -> tuple[TraceEvent, ...]:
    return tuple(sorted(events, key=lambda e: e.start))  # stable: one file's events with one start keep their order


def read_ref(repo: Path | str, session: str) -> tuple[TraceEvent, ...]:
    """The events of the session's process files in the commit at its fetched trace_ref (any folder), in time order,
    each with host CLOUD_HOST. A ref not in repo is refused, never an empty fold.

    tags: read, git, ref, trace, session, commit, events, cloud, fetch, ls tree, fold, time order, host, refuse, missing, subprocess
    """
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
    """A cursor at the file's last whole line, read from the end: where a reader of only what follows starts.

    tags: cursor, end of file, last line, seek, read backwards, chunk, trace, tail, position, resume, offset, whole line, new events
    """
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
    that reads only its own records (a land's end, say) of a file every step writes to (N69).

    tags: events, filter, name, read, trace, file order, select, records, reader, log, lookup, match, list, land end
    """
    return [e for e in read(path).events if e.name in names]


def diff_patch_id(diff: str, cwd: Path | str | None = None) -> str | None:
    """The stable patch-id of a diff (`git patch-id --stable`): equal for the same change on any base, whitespace in
    context aside. None for an empty diff, which has no id.

    tags: patch id, git, diff, stable, hash, change, identity, subprocess, whitespace, base independent, empty diff, none, id, compute
    """
    if not diff.strip():
        return None
    out = subprocess.run(["git", "patch-id", "--stable"], input=diff.encode("utf-8"), cwd=cwd, capture_output=True,
                         check=True).stdout.decode("ascii", "replace").split()
    return out[0] if out else None


MACHINE_ID_HEX = 16  # the machine hash's length: the form aao's launch stamp (.aao/launch.json "machine") uses


def host_id() -> str:
    """This machine's id in trace events and the hub Host's id (drive's `Driver.hub` builds host_seam.hub from it), so
    this module stays a leaf that imports no host code. It is a hash, never the host name: a trace is committed to
    product branches and the name is private infrastructure. Same form as the aao launch stamp: sha256 of the
    stripped, lower-cased host name, first 16 hex.

    tags: host, machine, id, hostname, hash, sha256, socket, lowercase, trace, identity, leak, name, unknown, leaf, local, event, compute
    """
    name = socket.gethostname().strip().lower() or "unknown"
    return hashlib.sha256(name.encode()).hexdigest()[:MACHINE_ID_HEX]



# ---- land order (plan section 3): the door's land event, and the one backfill of earlier lands ----------------------

def _git(repo: Path | str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def land_event(repo: Path | str, base: str, head: str, lane: str, row: str | None = None, step: str = "door",
               at: float | None = None) -> TraceEvent:
    """One land: `head` landed on branch `lane` over `base`. sha is head's, patch_id the change's (base to head), and
    extra.repo the repo's name, so one trace holds both repos' lands in order.

    tags: land, event, git, repo, base, head, lane, branch, patch id, sha, remote url, trace, row, step, build, record, merge
    """
    url = _git(repo, "remote", "get-url", "origin") if _git(repo, "remote") else str(Path(repo).resolve())
    name = re.sub(r"\.git$", "", re.split(r"[\\/:]", url.rstrip("/\\"))[-1])
    sha = _git(repo, "rev-parse", f"{head}^{{commit}}")
    pid = diff_patch_id(_git(repo, "diff", "--binary", base, head) + "\n", cwd=repo)
    return TraceEvent(Kind.LAND, row=row, sha=sha, host=host_id(), step=step, lane=lane, patch_id=pid,
                      start=time.time() if at is None else at, extra={"repo": name})


def backfill_lands(trace: Path | str, repo: Path | str, ref: str, lane: str, before: str) -> list[TraceEvent]:
    """Emit a land event for each first-parent commit of `ref` not in `before`, oldest first, at its commit time;
    a sha the trace already has a land for is skipped, so a second run writes nothing.

    tags: backfill, land, events, git, rev list, first parent, commit time, trace, idempotent, skip existing, lane, history, emit, dedupe
    """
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


def main(argv: list[str] | None = None) -> int:
    """py -3 tracelog.py land --trace T --repo R --base B --head H --lane L [--row BRANCH]
       py -3 tracelog.py backfill-lands --trace T --repo R --ref origin/harness-next --lane harness-next --before origin/main
    Prints the land events written, one line each (the run report: tracereport.py).

    tags: main, cli, entry point, argparse, subcommand, land, backfill lands, trace, repo, lane, print, usage, exit code, command line
    """
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="trace land events (RELEASE-harness-next section 3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("land")
    many = sub.add_parser("backfill-lands")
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
