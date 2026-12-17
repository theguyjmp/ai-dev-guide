"""tagger.py: the one LLM call path for tags (function-tags plan section 3, TG5).

refresh(items, known, transport, vocabulary, model) gives every item a TagRecord. An item whose content hash already
has an llm record of this PROMPT_VERSION (in `known`: the sidecars plus the tag cache, keyed by hash) takes that record
under its id with no call, so unchanged and renamed items are never re-tagged. The rest go in batches of BATCH sorted
by id, one user message each, after a fixed system prefix: the instructions plus every vocabulary concept as
`id: label; synonyms`, sorted, byte-identical every call (nothing variable in it), so the CLI caches it.

Caching (owner rule): call 1 is sent alone and must cache at least the prefix; the rest fan out, FANOUT at a time,
after it returns, and every later call must read at least the prefix from the cache, or the run stops with CacheMiss
"cache miss on call n". The bar is prefix_floor, the prefix's bytes over BYTES_PER_TOKEN_MAX, a floor on its tokens:
call 1's own counts overstate it (measured 12-17 on the CLI: its writes hold the batch and about 1,500 tokens of the
CLI's per-call context, and a rerun batch reads itself), while the CLI's own prompt alone reads about 1,500, far under.
Failures: a malformed reply is sent once more, then its batch is split in two (a lone item malformed twice is
pending). An outage (TransportError) stops new calls; every item not yet tagged gets a pending record, which keeps the
`at` of an earlier pending record of the same hash so tags.check can age it. Unknown vocabulary ids in a reply are
dropped and returned in `gaps`; free words go through index_api.words, the one tokenizer.

Transport (ruling a: the claude CLI on the subscription, no API key): one Transport protocol, one class, CliTransport.
A Request carries no temperature, no thinking and no tool: each is refused when set, so no transport can send one.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import feasibility  # the owner of CACHE_ENV: prompt caching is never disabled for a claude child
import index_api
import worker
from vocab import Vocabulary

PROMPT_VERSION = "tg5.1"  # bump when the instructions change: records of an older version are re-tagged
BATCH = 25
FANOUT = 8
SPAN_CAP = 1500  # chars of an item's source in its prompt, head kept
TIMEOUT_S = 300.0
LAUNCH = "tagger"  # its launch registry row (plan 8d)
BYTES_PER_TOKEN_MAX = 6  # no tokenizer packs the prefix (English words, dotted ids) denser: bytes/6 floors its tokens
NO_THINKING = '{"alwaysThinkingEnabled":false}'  # thinking tokens would be uncosted

# ---- seams: each swaps for the real import once its step is on this branch's base ---------------------------------
ItemId = str  # SEAM(TG1): index_api.ItemId; the tagger only renders ids (str), sorts by that and copies them


class TagKind(StrEnum):  # SEAM(TG4): tags.TagKind
    LLM = "llm"
    PENDING = "pending"


@dataclass(frozen=True)
class TagSource:  # SEAM(TG4): tags.TagSource
    kind: TagKind
    model: str
    prompt: str
    vocab: str


@dataclass(frozen=True)
class TagRecord:  # SEAM(TG4): tags.TagRecord
    id: ItemId
    hash: str
    at: str
    categories: tuple[str, ...]
    concepts: tuple[str, ...]
    words: tuple[str, ...]
    source: TagSource


def spawn_env() -> dict[str, str]:  # SEAM(TG13p): worker.spawn_env(LAUNCH, worker.Role.feasibility)
    return {**os.environ, "OVERHAUL_LAUNCH": LAUNCH, "OVERHAUL_ROLE": "feasibility"}
# ---- end of seams ---------------------------------------------------------------------------------------------------


class TaggerError(RuntimeError):
    """A tagging run cannot go on; the message names why."""


class CacheMiss(TaggerError):
    """A call after the first read less than the prefix from the cache."""


class TransportError(TaggerError):
    """The model could not be reached or answered with an error: an outage, never the items' fault."""


class Malformed(TaggerError):
    """A reply not in the asked shape."""


@dataclass(frozen=True)
class Usage:
    input: int
    output: int
    cache_creation: int
    cache_read: int

    @classmethod
    def of(cls, usage: Mapping) -> Usage:
        """Usage from the CLI's (and the API's) `usage` object; a missing count is 0."""
        def n(key: str) -> int:
            v = usage.get(key)
            return v if isinstance(v, int) else 0
        return cls(n("input_tokens"), n("output_tokens"), n("cache_creation_input_tokens"),
                   n("cache_read_input_tokens"))


@dataclass(frozen=True)
class Request:
    model: str
    system: str
    user: str
    tools: tuple[str, ...] = ()
    thinking: bool = False
    temperature: float | None = None

    def __post_init__(self):
        # the models refuse temperature (400), thinking is uncosted, a tool could read files: none may be sent
        if self.temperature is not None:
            raise TaggerError("a tag request carries no temperature")
        if self.thinking:
            raise TaggerError("a tag request runs with thinking off")
        if self.tools:
            raise TaggerError(f"a tag request has no tool, not {', '.join(self.tools)}")


@dataclass(frozen=True)
class Reply:
    text: str
    usage: Usage


class Transport(Protocol):
    def send(self, request: Request) -> Reply:
        """The model's reply to one request; TransportError when it cannot be had."""
        raise NotImplementedError


@dataclass(frozen=True)
class TagInput:
    id: ItemId
    hash: str  # index_api.content_hash
    line: str  # the INDEX line (index_api.line_of)
    doc: str  # the doc paragraph
    span: str  # index_api.span; capped at SPAN_CAP in the prompt


@dataclass(frozen=True)
class Call:
    n: int
    items: int
    model: str
    usage: Usage
    ms: int
    outcome: str  # ok, cache miss, outage


@dataclass(frozen=True)
class Result:
    records: tuple[TagRecord, ...]  # one per item, sorted by id
    calls: tuple[Call, ...]  # in send order: the trace's `tag` events (TG6)
    gaps: tuple[str, ...]  # reply ids not in the vocabulary, sorted
    failed: Mapping[str, str]  # id -> why, for each pending record


INSTRUCTIONS = """You tag source code items for search. The user message is a JSON array of items, each with an id,
its index line, its doc paragraph and its source. Reply with only a JSON array, one object per item, in the same order:
{"id": "<the item's id>", "categories": [1-3 category ids], "concepts": [2-8 concept ids], "words": [5-12 words]}
categories are top-level ids of the vocabulary below (no dot); concepts are any of its ids, the most specific that fit.
words are free single words a searcher would type for this item that its name lacks: what it does, its domain,
inputs and outputs, synonyms. Use no id that is not in the vocabulary. No prose, no code fence.

Vocabulary, one concept per line as `id: label; synonyms`:
"""


def prefix_floor(system: str) -> int:
    """The fewest tokens the system prefix can take: the cache read every call after the first must reach."""
    return len(system.encode("utf-8")) // BYTES_PER_TOKEN_MAX


def system_prompt(vocabulary: Vocabulary) -> str:
    """The fixed system prefix: the instructions and every concept, sorted. Nothing variable, so it caches."""
    lines = []
    for cid, c in sorted(vocabulary.concepts.items()):
        lines.append(f"{cid}: {c.label}" + (f"; {', '.join(c.synonyms)}" if c.synonyms else ""))
    return INSTRUCTIONS + "\n".join(lines) + "\n"


def user_message(batch: Iterable[TagInput]) -> str:
    """One batch as a JSON array sorted by id, each source capped at SPAN_CAP (head kept)."""
    return json.dumps([{"id": str(i.id), "index": i.line, "doc": i.doc, "source": i.span[:SPAN_CAP]}
                       for i in sorted(batch, key=lambda i: str(i.id))], ensure_ascii=False)


def _array(text: str) -> list:
    start = text.find("[")
    if start < 0:
        raise Malformed("the reply holds no JSON array")
    try:
        doc, _ = json.JSONDecoder().raw_decode(text, start)
    except ValueError as e:
        raise Malformed(f"the reply's JSON does not parse: {e}") from e
    if not isinstance(doc, list) or not all(isinstance(x, dict) for x in doc):
        raise Malformed("the reply is not an array of objects")
    return doc


def _strings(obj: dict, key: str, iid: str) -> list[str]:
    v = obj.get(key)
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise Malformed(f"{iid}: `{key}` is not a list of strings")
    return v


Tags = tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]  # categories, concepts, words


def parse_reply(text: str, batch: Sequence[TagInput], vocabulary: Vocabulary) -> tuple[dict[str, Tags], tuple]:
    """({id: (categories, concepts, words)} for every batch item, unknown ids dropped; the unknown ids, sorted).
    Malformed when the reply is no array of objects, misses or adds an item, or a field is not a list of strings."""
    want = {str(i.id) for i in batch}
    got: dict[str, Tags] = {}
    gaps: set[str] = set()
    cats = set(vocabulary.categories)
    for obj in _array(text):
        iid = obj.get("id")
        if not isinstance(iid, str) or iid not in want or iid in got:
            raise Malformed(f"the reply names {iid!r}, no item of this batch or a repeat")
        c = _strings(obj, "categories", iid)
        k = _strings(obj, "concepts", iid)
        gaps.update(x for x in c if x not in cats)
        gaps.update(x for x in k if x not in vocabulary.concepts)
        words = index_api.words(" ".join(_strings(obj, "words", iid)))
        got[iid] = (tuple(dict.fromkeys(x for x in c if x in cats)),
                    tuple(dict.fromkeys(x for x in k if x in vocabulary.concepts)), tuple(dict.fromkeys(words)))
    if missing := sorted(want - got.keys()):
        raise Malformed(f"the reply misses {', '.join(missing)}")
    return got, tuple(sorted(gaps))


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Stopped(Exception):
    """The run stopped (outage or cache miss) before this batch was sent."""


class _Run:
    """One refresh run's shared state: the call counter, the prefix size, the tags so far and the stop flag."""

    def __init__(self, transport: Transport, system: str, model: str, vocabulary: Vocabulary):
        self.transport, self.system, self.model, self.vocabulary = transport, system, model, vocabulary
        self.lock, self.stop = threading.Lock(), threading.Event()
        self.n, self.prefix = 0, prefix_floor(system)
        self.calls: list[Call] = []
        self.done: dict[str, Tags] = {}
        self.gaps: set[str] = set()
        self.failed: dict[str, str] = {}
        self.outage = ""
        self.miss: CacheMiss | None = None

    def send(self, batch: Sequence[TagInput]) -> Reply:
        with self.lock:
            if self.stop.is_set():
                raise _Stopped
            self.n += 1
            n = self.n
        t0 = time.monotonic()
        try:
            reply = self.transport.send(Request(self.model, self.system, user_message(batch)))
        except TransportError as e:
            with self.lock:
                self.calls.append(Call(n, len(batch), self.model, Usage(0, 0, 0, 0), _ms(t0), "outage"))
                self.outage = self.outage or str(e)
                self.stop.set()
            raise
        u = reply.usage
        with self.lock:
            got = u.cache_creation + u.cache_read if n == 1 else u.cache_read
            short = got < self.prefix
            self.calls.append(Call(n, len(batch), self.model, u, _ms(t0), "cache miss" if short else "ok"))
            if short:
                self.miss = self.miss or CacheMiss(f"cache miss on call {n}: {'cached' if n == 1 else 'read'} {got} "
                                                   f"of a {self.prefix}-token prefix")
                self.stop.set()
                raise self.miss
        return reply

    def tag(self, batch: Sequence[TagInput]) -> None:
        """Tag one batch into `done`: retried once when malformed, then split; a lone item malformed twice fails."""
        why = ""
        for _ in range(2):
            try:
                tags, gaps = parse_reply(self.send(batch).text, batch, self.vocabulary)
            except Malformed as e:
                why = str(e)
                continue
            with self.lock:
                self.done.update(tags)
                self.gaps.update(gaps)
            return
        if len(batch) == 1:
            with self.lock:
                self.failed[str(batch[0].id)] = f"malformed reply twice: {why}"
            return
        half = len(batch) // 2
        self.tag(batch[:half])
        self.tag(batch[half:])

    def guarded(self, batch: Sequence[TagInput]) -> None:
        """tag(), recording the batch's untagged items as failed when the run stopped (outage, miss or a stop
        before sending): refresh makes each a pending record, or raises the miss."""
        try:
            self.tag(batch)
        except (TransportError, CacheMiss, _Stopped) as e:
            with self.lock:
                for i in batch:
                    if str(i.id) not in self.done:
                        self.failed.setdefault(str(i.id), f"outage: {self.outage}" if self.outage else str(e))


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def refresh(items: Iterable[TagInput], known: Mapping[str, TagRecord], transport: Transport,
            vocabulary: Vocabulary, model: str, now: Callable[[], str] = _utc_now) -> Result:
    """A TagRecord for every item: reused by content hash with no call, tagged by the model, or pending after an
    outage. CacheMiss when a call after the first reads under the prefix (no records: the run is void)."""
    items = sorted(items, key=lambda i: str(i.id))
    at = now()
    source = TagSource(TagKind.LLM, model, PROMPT_VERSION, vocabulary.hash)
    records: dict[str, TagRecord] = {}
    todo: list[TagInput] = []
    for i in items:
        old = known.get(i.hash)
        if old and old.source.kind == TagKind.LLM and old.source.prompt == PROMPT_VERSION:
            records[str(i.id)] = dataclasses.replace(old, id=i.id)
        else:
            todo.append(i)
    run = _Run(transport, system_prompt(vocabulary), model, vocabulary)
    batches = [todo[k:k + BATCH] for k in range(0, len(todo), BATCH)]
    if batches:
        run.guarded(batches[0])  # call 1 alone: it writes the cache every later call must read
        with ThreadPoolExecutor(FANOUT) as pool:
            list(pool.map(run.guarded, batches[1:]))
    if run.miss:
        raise run.miss
    for i in todo:
        iid = str(i.id)
        if iid in run.done:
            records[iid] = TagRecord(i.id, i.hash, at, *run.done[iid], source)
            continue
        old = known.get(i.hash)
        kept = old.at if old and old.source.kind == TagKind.PENDING else at  # a pending record ages from its first
        records[iid] = TagRecord(i.id, i.hash, kept, (), (), (), dataclasses.replace(source, kind=TagKind.PENDING))
    return Result(tuple(records[str(i.id)] for i in items), tuple(sorted(run.calls, key=lambda c: c.n)),
                  tuple(sorted(run.gaps)), dict(run.failed))


class CliTransport:
    """`claude -p --output-format json` on the subscription: no tool, thinking off, the fixed prefix as its system
    prompt from a file written once per transport (a later request with other system bytes is refused), the batch
    on stdin. Rate limits are the CLI's own retry."""

    def __init__(self, workdir: Path, base: Sequence[str] | None = None, timeout: float = TIMEOUT_S):
        self.system_file = Path(workdir) / "tagger-system.txt"
        self.base = list(base) if base else [shutil.which("claude") or "claude"]
        self.timeout = timeout
        self._system: str | None = None
        self._lock = threading.Lock()

    def argv(self, request: Request) -> list[str]:
        return [*self.base, "-p", "--output-format", "json", "--model", request.model, "--tools", "",
                "--system-prompt-file", str(self.system_file), "--settings", NO_THINKING,
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands"]

    def _pin(self, system: str) -> None:
        with self._lock:
            if self._system is None:
                self.system_file.write_bytes(system.encode("utf-8"))
                self._system = system
            elif system != self._system:
                raise TaggerError("system prompt changed between calls: the cached prefix would be lost")

    @staticmethod
    def env() -> dict[str, str]:
        env = {**spawn_env(), **worker.LEAN_ENV}
        for k in feasibility.CACHE_ENV:
            env.pop(k, None)
        return env

    def send(self, request: Request) -> Reply:
        self._pin(request.system)
        try:
            p = subprocess.run(self.argv(request), input=request.user, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=self.env(), timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TransportError(f"claude did not answer: {e}") from e
        tail = " ".join((p.stdout + " " + p.stderr).split())[-300:]
        try:
            doc = json.loads(p.stdout)
        except ValueError:
            doc = None
        if p.returncode != 0 or not isinstance(doc, dict) or doc.get("is_error") or not isinstance(
                doc.get("result"), str):
            raise TransportError(f"claude exited {p.returncode}: {tail}")
        usage = doc.get("usage")
        return Reply(doc["result"], Usage.of(usage if isinstance(usage, dict) else {}))
