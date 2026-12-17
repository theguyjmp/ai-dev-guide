"""tracelog.py: the one trace owner (RELEASE-harness-next section 3, step T1): one schema, one writer, one reader.
Named tracelog, not the plan's trace.py: the stdlib's `trace` wins `import trace` wherever this folder is appended to
sys.path (fleet-train, the harness's skillmods).

A project's trace stays where it is kept today: drive's .overhaul/log.jsonl and fleet-train's state/events.jsonl. Every
record in either is a `TraceEvent`; `emit` is the only code that appends to them (skill_lint's trace-writer check
refuses any other append) and `read` loads both today's records and new ones as typed events.

Why new: four writers kept their own shapes (drive `Driver.log`, land.py's two lines, watchdog, verdict; fleet-train
`harness.event`) and no reader joined them. Their bodies are here now; they call `log_event` or `emit`.

On disk a record is one JSON line: `t` (local ISO time) and `ts` (epoch seconds) from `start`, `event` (the name
today's readers key on), then each set typed field under its own name, then `extra` (a legacy record's other keys,
such as drive's fn, detail, seconds and tokens). A key is written once: `extra` never repeats a set typed field.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
import traceback
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

# The two files a project keeps today; skill_lint refuses an append to either outside this module.
TRACE_FILES = ("log.jsonl", "events.jsonl")
_STAMPS = ("t", "ts", "event")  # written from `start` and `name`, never taken from `extra`
_TEXT = ("row", "sha", "host", "step", "outcome", "rule", "run", "lane", "patch_id")
PATCH_ID = re.compile(r"[0-9a-f]{40}")  # `git patch-id --stable`: the change's id, the same across rebases
_APPEND = threading.Lock()  # threads of one process (drive's pool, fleet-train's pick threads) append in turn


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
        t = datetime.fromtimestamp(self.start, timezone.utc).astimezone().isoformat(timespec="seconds")
        return {"t": t, "ts": round(self.start, 3), "event": self.name, **self._set(), **self.extra}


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
    """Append ev to the trace file at path: the one writer of log.jsonl and events.jsonl. One line, one write call,
    under the process lock, LF endings; the folder is made when missing."""
    path = Path(path)
    line = json.dumps(ev.record()) + "\n"  # ASCII: every reader decodes it, whatever its encoding
    with _APPEND:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)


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


def read(path: Path | str, since: float | None = None) -> list[TraceEvent]:
    """The trace file's events in file order, from `since` (epoch seconds) on. Blank, half-written and non-object
    lines are skipped, as today's readers skip them; a record with no `event` name is not an event."""
    path = Path(path)
    if not path.is_file():
        return []
    out: list[TraceEvent] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("event"), str) or not rec["event"]:
            continue
        ev = legacy(rec["event"], rec, at=_when(rec) or 0.0)
        if since is None or ev.start >= since:
            out.append(ev)
    return out


def events(path: Path | str, *names: str) -> list[TraceEvent]:
    """The trace file's events whose record name (`event`) is one of `names`, in file order: the one reader for code
    that reads only its own records (a land's end, say) of a file every step writes to (N69)."""
    return [e for e in read(path) if e.name in names]


def diff_patch_id(diff: str, cwd: Path | str | None = None) -> str | None:
    """The stable patch-id of a diff (`git patch-id --stable`): equal for the same change on any base, whitespace in
    context aside. None for an empty diff, which has no id."""
    if not diff.strip():
        return None
    out = subprocess.run(["git", "patch-id", "--stable"], input=diff.encode("utf-8"), cwd=cwd, capture_output=True,
                         check=True).stdout.decode("ascii", "replace").split()
    return out[0] if out else None


def host_id() -> str:
    """This machine's id in trace events. PB17a re-points it to remote.Host's id."""
    return socket.gethostname().lower() or "unknown"

