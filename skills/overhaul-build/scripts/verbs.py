"""The verb registry (agent-tools.md AT5, function-tags.md 8h, ruling N75): a fenced agent has no shell, so every
action it takes is a typed verb, one row of `VERBS`, served by the one MCP server (codesearch.py).

One validator, `check(verb, args, policy) -> Args | Refusal`, is called by the hook (TG13, fenced callers) and by the
server (every call), so the two never disagree. This module is stdlib only and loads no owner: the hook imports it
under `py -3 -I -S`. A row names its owner's argv builder as `module:function` (`Verb.argv`); only the server loads
it (codesearch.owner_builder), so no argv is written here and no owner is imported by the hook.

Extension seam: a new verb is one `Verb` row here, its owner's `argv(verb, args, policy) -> Command` and its red
case; a new parameter kind is one `Kind` member and its branch in `_value`.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePath
from types import MappingProxyType
from typing import Protocol, Union

TEXT_MAX = 4096  # bytes of a Text value (8h)
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
RUN_ID = re.compile(r"[0-9a-f]{12}")
RESERVED = frozenset({"policy", "session"})  # filled by the hook through updatedInput, never typed by a caller

# SEAM(TG13p): worker.Role's values. Named by value so the hook's import stays stdlib; TG13p's Role must carry these.
H_BUILDER = "h_builder"
CLOUD = "cloud"
CLOUD_SETUP = "cloud_setup"
BUILDERS = frozenset({H_BUILDER, CLOUD})
# SEAM(AT2): where `test` keeps a run record (`<scratch>/<RUNS_DIR>/<RunId>.json`), the one place a RunId is read.
RUNS_DIR = "runs"


class Kind(StrEnum):
    """A parameter's kind (8h), closed: each is judged by `_value` and nothing else."""
    REPO_KEY = "RepoKey"  # a key of Policy.repos
    ALLOWED_PATH = "AllowedPath"  # a repo path through canon that judge allows
    READ_PATH = "ReadPath"  # a repo path through canon that may_read allows
    NAME = "Name"  # NAME, no `..`: never an option
    TEXT = "Text"  # printable, at most TEXT_MAX bytes; goes only as a fixed option's value or after `--`
    RUN_ID = "RunId"  # 12 hex, a run record under the policy's scratch
    CHOICE = "Choice"  # one of Param.values
    FLAG = "Flag"  # true or false
    INT_AT_MOST = "IntAtMost"  # 0..Param.limit


@dataclass(frozen=True)
class Param:
    """One parameter: `many` takes a list of the kind (paths, test files); `values` only for a Choice, `limit` only
    for an IntAtMost. A malformed parameter is refused at construction, so VERBS cannot hold one."""
    name: str
    kind: Kind
    required: bool = False
    values: tuple[str, ...] = ()
    limit: int | None = None
    many: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z_]*", self.name) or self.name in RESERVED:
            raise ValueError(f"param name {self.name!r}")
        if (self.kind is Kind.CHOICE) != bool(self.values):
            raise ValueError(f"{self.name}: values are a Choice's, and a Choice has some")
        if (self.kind is Kind.INT_AT_MOST) != (self.limit is not None):
            raise ValueError(f"{self.name}: a limit is an IntAtMost's, and an IntAtMost has one")


@dataclass(frozen=True)
class Verb:
    """One verb (8h). `owner` is the step that owns its CLI; `argv` its builder `module:function`, called by the
    server as `argv(verb_name, args, policy) -> Command`; `step` the trace step its owner emits; `faces` the CLI
    lines it fronts (script, first argument or None), so a shell line names its verb (`verb_for`)."""
    name: str
    owner: str
    params: tuple[Param, ...]
    argv: str
    roles: frozenset[str]
    step: str
    budget_secs: int
    faces: tuple[tuple[str, str | None], ...] = ()
    doc: str = ""

    def param(self, name: str) -> Param | None:
        return next((p for p in self.params if p.name == name), None)


@dataclass(frozen=True)
class Command:
    """What an owner's argv builder returns: the argv list (run with shell=False) and the verb's own variables, which
    the server adds to the environment it builds; never the caller's."""
    argv: tuple[str, ...]
    env: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not self.argv or not all(isinstance(a, str) for a in (*self.argv, *self.env, *self.env.values())):
            raise ValueError(f"a Command is a non-empty list of strings, got {self.argv!r}")


@dataclass(frozen=True)
class Refusal:
    """Why a call is refused: the verb, the parameter (None for the call) and the reason."""
    verb: str
    reason: str
    param: str | None = None

    def __str__(self) -> str:
        return f"REFUSED {self.verb}{f' {self.param}' if self.param else ''}: {self.reason}"


Value = Union[str, bool, int, tuple[str, ...]]
Args = MappingProxyType  # the judged arguments, name -> Value, read-only


class PolicyView(Protocol):
    """SEAM(TG13p): what `check` and the server read of write_guard.Policy. `canon` raises ValueError on a path it
    refuses and returns the canonical repo path; `judge` is the write rule, `may_read` the read rule; `checkout(key)`
    is the verb's working dir; `home` the key of the policy's own lane repo; `trace` its trace file."""
    role: str
    home: str
    repos: Mapping[str, object]
    scratch: Path
    trace: Path

    def canon(self, raw: str) -> object: ...
    def judge(self, path: object) -> bool: ...
    def may_read(self, path: object) -> bool: ...
    def checkout(self, repo: str) -> Path: ...


def _row(name: str, owner: str, argv: str, params: Iterable[Param] = (), *, step: str, budget: int = 60,
         roles: frozenset[str] = BUILDERS, faces: Iterable[tuple[str, str | None]] = (), doc: str = "") -> Verb:
    return Verb(name, owner, tuple(params), argv, roles, step, budget, tuple(faces), doc)


def _git(name: str, *params: Param, budget: int = 60, roles: frozenset[str] = BUILDERS, doc: str = "") -> Verb:
    """A lanegit verb (AT4d): its argv from lanegit.argv, step git, face `lanegit.py <name>`."""
    return _row(name, "AT4d", "lanegit:argv", params, step="git", budget=budget, roles=roles,
                faces=[("lanegit.py", name)], doc=doc)


_PATHS = Param("paths", Kind.ALLOWED_PATH, many=True)
_REPO = Param("repo", Kind.REPO_KEY, required=True)

VERBS: tuple[Verb, ...] = (
    # search (TG12's tools, and AT5's grep)
    _row("find", "TG12", "codesearch:argv", [Param("query", Kind.TEXT, True), Param("repos", Kind.REPO_KEY, many=True)],
         step="search", faces=[("index_api.py", "--find"), ("codesearch.py", "find")], doc="find code by words"),
    _row("show", "TG12", "codesearch:argv", [Param("id", Kind.TEXT, True)], step="search",
         faces=[("codesearch.py", "show")], doc="show one item's span by its id"),
    _row("callers", "TG12", "codesearch:argv", [Param("id", Kind.TEXT, True)], step="search",
         faces=[("codesearch.py", "callers")], doc="list an item's callers"),
    _row("grep", "AT5", "codesearch:argv", [Param("pattern", Kind.TEXT, True),
                                             Param("files", Kind.READ_PATH, True, many=True)],
         step="search", budget=20, faces=[("codesearch.py", "grep")], doc="a regex over named readable files"),
    # git, through lanegit (AT4a, AT4d)
    _git("start", _REPO, Param("name", Kind.NAME), budget=300, doc="clone or add the lane tree at the pin commit"),
    _git("fetch", roles=BUILDERS | {CLOUD_SETUP}, budget=120, doc="fetch the trunk"),
    _git("status", doc="changed file names"),
    _git("files", Param("prefix", Kind.READ_PATH), doc="tracked file names under a prefix"),
    _git("diff", Param("mode", Kind.CHOICE, values=("stat", "name-only", "patch")), _PATHS, doc="base to tree"),
    _git("log", Param("trunk", Kind.FLAG), doc="HEAD, BASE and TRUNK, then own (or trunk's) subjects"),
    _git("add", _PATHS, doc="stage Allowed paths"),
    _git("restore", Param("paths", Kind.ALLOWED_PATH, True, many=True), doc="undo own edits of Allowed paths"),
    _git("remove", Param("paths", Kind.ALLOWED_PATH, True, many=True), doc="git rm of Allowed paths"),
    _git("move", Param("src", Kind.ALLOWED_PATH, True), Param("dst", Kind.ALLOWED_PATH, True), doc="git mv"),
    _git("commit", Param("message", Kind.TEXT, True), Param("allow_empty", Kind.FLAG), doc="commit the index"),
    _git("wip", budget=180, doc="push the lane ref through lanegit.push"),
    _row("rebase", "AT4a", "lanegit:argv", [_REPO, Param("action", Kind.CHOICE, True, ("start", "continue", "abort"))],
         step="rebase", budget=300, faces=[("lanegit.py", "rebase")], doc="rebase onto the fetched trunk"),
    # build context, tests, checks and floors
    _row("packet", "AT1", "feasibility:argv", step="packet", faces=[("feasibility.py", "packet")],
         doc="the policy's own brief or row packet"),
    _row("test", "AT2", "land:argv", [Param("plan", Kind.FLAG), Param("resume", Kind.RUN_ID),
                                      Param("files", Kind.READ_PATH, many=True)],
         step="test", budget=600, faces=[("land.py", "test"), ("test_*.py", None), ("pytest", None)],
         doc="the affected tests, or the named test files; PARTIAL past the budget, then resume"),
    _row("check", "AT2", "land:argv", [Param("name", Kind.NAME, True)], step="gate", budget=600,
         faces=[("land.py", "gate")], doc="one pinned [commands] gate by name"),
    _row("precheck", "AT3", "anchors:floor_argv", [_REPO], step="precheck", budget=1800,
         doc="the pinned floor's check-only entry"),
    _row("land", "AT3a", "cloud:argv", [_REPO], step="land", budget=1800, roles=frozenset({CLOUD}),
         doc="the kit's land script (cloud roles only)"),
    _row("note", "T7", "tracelog:note_argv", [Param("text", Kind.TEXT, True)], step="note",
         faces=[("harness.py", "note"), ("tracelog.py", "note")], doc="one line to the state host's trace"),
)
BY_NAME: Mapping[str, Verb] = MappingProxyType({v.name: v for v in VERBS})


def _path(v: Verb, p: Param, raw: object, policy: PolicyView) -> str | Refusal:
    if not isinstance(raw, str) or not raw:
        return Refusal(v.name, "a path is a non-empty string", p.name)
    try:
        path = policy.canon(raw)
    except ValueError as e:
        return Refusal(v.name, str(e), p.name)
    if p.kind is Kind.ALLOWED_PATH and not policy.judge(path):
        return Refusal(v.name, f"{raw} is outside Allowed", p.name)
    if p.kind is Kind.READ_PATH and not policy.may_read(path):
        return Refusal(v.name, f"{raw} is not readable", p.name)
    return str(path)


def _value(v: Verb, p: Param, raw: object, policy: PolicyView) -> Value | Refusal:
    """One value of `p`'s kind, or why not. Strings stay strings: no kind coerces another type."""
    def no(reason: str) -> Refusal:
        return Refusal(v.name, reason, p.name)
    if p.kind is Kind.FLAG:
        return raw if isinstance(raw, bool) else no("is true or false")
    if p.kind is Kind.INT_AT_MOST:
        ok = isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= (p.limit or 0)
        return raw if ok else no(f"is a whole number from 0 to {p.limit}")
    if p.kind in (Kind.ALLOWED_PATH, Kind.READ_PATH):
        return _path(v, p, raw, policy)
    if not isinstance(raw, str):
        return no("is a string")
    if p.kind is Kind.TEXT:
        if not all(c.isprintable() or c in "\t\n" for c in raw):
            return no("is printable text")
        return raw if len(raw.encode("utf-8")) <= TEXT_MAX else no(f"is at most {TEXT_MAX} bytes")
    if p.kind is Kind.NAME:
        return raw if NAME.fullmatch(raw) and ".." not in raw else no(f"{raw!r} is no Name ({NAME.pattern}, no ..)")
    if p.kind is Kind.REPO_KEY:
        return raw if raw in policy.repos else no(f"{raw!r} is not one of the policy's repos")
    if p.kind is Kind.CHOICE:
        return raw if raw in p.values else no(f"is one of {', '.join(p.values)}")
    if p.kind is Kind.RUN_ID:
        if not RUN_ID.fullmatch(raw):
            return no("is 12 hex")
        return raw if (policy.scratch / RUNS_DIR / f"{raw}.json").is_file() else no(f"no run record {raw}")
    return no(f"kind {p.kind} has no judge")  # unreachable while _value covers Kind: fail closed


def check(verb: Verb | str, args: Mapping[str, object], policy: PolicyView | None) -> Args | Refusal:
    """The one judge of a verb call (8h): the hook's and the server's. Refuses an unknown verb, a call with no policy
    (an unfenced caller runs the CLI), a role the verb does not serve, a caller-typed `policy` or `session`, an
    unknown or missing parameter and a value outside its kind; returns the judged values (paths canonical)."""
    v = BY_NAME.get(verb) if isinstance(verb, str) else verb
    if v is None:
        return Refusal(str(verb), "no verb of that name; see verbs.VERBS")
    if policy is None:
        return Refusal(v.name, "no policy (unfenced: run the CLI)")
    if policy.role not in v.roles:
        return Refusal(v.name, f"role {policy.role} has no such verb ({', '.join(sorted(v.roles))})")
    out: dict[str, Value] = {}
    for name, raw in args.items():
        if name in RESERVED:
            return Refusal(v.name, "filled by the hook, never typed by a caller", name)
        p = v.param(name)
        if p is None:
            return Refusal(v.name, f"no parameter {name} ({', '.join(q.name for q in v.params) or 'none'})")
        if p.many:
            if not isinstance(raw, (list, tuple)) or (p.required and not raw):
                return Refusal(v.name, "is a list" + (" of at least one" if p.required else ""), name)
            got = tuple(_value(v, p, r, policy) for r in raw)
            bad = next((g for g in got if isinstance(g, Refusal)), None)
            if bad:
                return bad
            out[name] = got  # type: ignore[assignment]
        else:
            got1 = _value(v, p, raw, policy)
            if isinstance(got1, Refusal):
                return got1
            out[name] = got1
    missing = [p.name for p in v.params if p.required and p.name not in out]
    if missing:
        return Refusal(v.name, "required", missing[0])
    return MappingProxyType(out)


def _face(script: str, arg: str | None, face: tuple[str, str | None]) -> bool:
    return PurePath(script).match(face[0]) and (face[1] is None or face[1] == arg)


def verb_for(line: Sequence[str]) -> str | None:
    """The verb a CLI line (one shell segment's words) fronts, or None: a `py`/`python` line by its script and first
    argument, any other by its head. An inline script (`-`, `-c`) fronts none: a hand-back (agent-tools.md 1)."""
    words = list(line)
    if words and PurePath(words[0]).stem.lower() in ("py", "python", "python3"):
        words = words[1:]
        while words and words[0] in ("-3", "-I", "-S", "-u", "-X", "utf8"):
            words = words[1:]
    if not words or words[0].startswith("-"):
        return None
    arg = words[1] if len(words) > 1 else None
    return next((v.name for v in VERBS for f in v.faces if _face(words[0].replace("\\", "/"), arg, f)), None)


@dataclass(frozen=True)
class Routes:
    """The py segments of a transcript, routed: a count per verb, and the hand-backs (no verb fronts them)."""
    mapped: Counter
    hand_back: tuple[tuple[str, ...], ...]


def py_routes(segments: Iterable[Sequence[str]]) -> Routes:
    """Routes each segment (agent-tools.md 1: every `py` segment maps to a verb or counts as a hand-back; reported,
    never a gate)."""
    mapped: Counter = Counter()
    back = []
    for s in segments:
        name = verb_for(s)
        if name:
            mapped[name] += 1
        else:
            back.append(tuple(s))
    return Routes(mapped, tuple(back))
