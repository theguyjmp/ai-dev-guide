"""tags.py: the one owner of tag records, their sidecars and the no-gaps gate (function-tags sections 1, 4, 5).

A TagRecord holds an item's tags by its stable id (index_api.ItemId) and content hash: categories and concepts are
vocabulary ids (vocab.py), words are free words already normalized by index_api.words. Ids are never expanded into
their labels or synonyms here: expansion happens at query time, so a vocabulary edit needs no re-tag.

Sidecars: spec/tags/<module>.jsonl beside spec/index/<module>.md, one record per line sorted by id, written only by
`write` (generated, committed, never hand-edited; a conflict is regenerated, never merged by hand).

The gate (`check`) refuses, naming each id, a taggable item of the census with no record, a record whose hash is
not the item's, fewer than `[tags] min_tags` distinct tags, no category, or an id the vocabulary lacks; a pending
record (a tagger outage) passes until it is older than `[tags] pending_hours`; and a rise of any unindexed count
against the base. With `[tags] gate` off it reports the same findings and refuses nothing. `attach` re-attaches a
record to a renamed or moved item by its content hash, with no tagger call.

    py -3 tags.py --check <repo> [--base <rev>]    print findings; exit 1 when the gate is on and any is found
"""
import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import anchors
import index_api
import vocab
from index_api import IdError, ItemId

TAGS_DIR = "spec/tags"
MODULE = re.compile(r"[A-Za-z0-9_][\w.-]*")  # a module name as spec/index/<module>.md uses it: never a path
HASH = re.compile(r"[0-9a-f]{64}")  # index_api.content_hash: sha256 hex
STAMP = "%Y-%m-%dT%H:%M:%SZ"  # `at`: UTC to the second
PENDING_HOURS = 24
FIELDS = ("id", "hash", "at", "categories", "concepts", "words", "source")


class TagError(ValueError):
    """A tag record, sidecar or census refused: the message names the record, file:line or the missing part."""


class TagKind(StrEnum):
    LLM = "llm"  # written by the tagger
    PENDING = "pending"  # a tagger outage: no tags yet, ages from `at` (the seam for a later `override`)


@dataclass(frozen=True)
class TagSource:
    kind: TagKind
    model: str
    prompt: str  # the tagger's prompt version
    vocab: str  # vocab.vocab_hash at tagging time

    def __post_init__(self):
        if not isinstance(self.kind, TagKind) or not all(isinstance(x, str) for x in (self.model, self.prompt,
                                                                                         self.vocab)):
            raise TagError(f"tag source {self!r}: kind is a TagKind, model, prompt and vocab are strings")


def stamp(t: datetime) -> str:
    """The `at` text of an aware datetime, in UTC.
    Tags: time.timestamp, time.timezone, time.date, text.format, io.serialize, storage.record, time, error.refuse"""
    if t.tzinfo is None:
        raise TagError(f"{t!r} has no time zone: `at` is UTC")
    return t.astimezone(timezone.utc).strftime(STAMP)


def _when(text: str) -> datetime:
    try:
        return datetime.strptime(text, STAMP).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as e:
        raise TagError(f"at {text!r} is not {STAMP} (UTC)") from e


def _normal(w) -> bool:
    return isinstance(w, str) and index_api.words(w) == [w]


def _record_problem(r) -> str:
    """The first field of a TagRecord its type refuses, or ''."""
    if not isinstance(r.id, ItemId):
        return "id is not an ItemId"
    if not isinstance(r.hash, str) or not HASH.fullmatch(r.hash):
        return f"hash {r.hash!r} is not sha256 hex"
    for f in ("categories", "concepts", "words"):
        value = getattr(r, f)
        if type(value) is not tuple or not all(isinstance(x, str) for x in value):
            return f"{f} is not a tuple of strings"
    bad = next((w for w in r.words if not _normal(w)), None)
    if bad is not None:
        return f"word {bad!r} is not its own index_api.words form"
    return "" if isinstance(r.source, TagSource) else "source is not a TagSource"


@dataclass(frozen=True)
class TagRecord:
    id: ItemId
    hash: str  # index_api.content_hash of the item when tagged
    at: str  # UTC time written, kept while the hash holds; a pending record ages from it
    categories: tuple[str, ...]  # top-level vocabulary ids
    concepts: tuple[str, ...]  # vocabulary ids
    words: tuple[str, ...]  # free words, each its own index_api.words form
    source: TagSource

    def __post_init__(self):
        why = _record_problem(self)
        if why:
            raise TagError(f"tag record {self.id}: {why}")
        _when(self.at)

    def when(self) -> datetime:
        """The aware UTC time the record was written.
        Tags: time.timestamp, time.age, time.parse, time.timezone, storage.record, parse.validate, time, storage"""
        return _when(self.at)

    def json(self) -> dict:
        """The record as its sidecar line's JSON object, the id in its one rendered form.
        Tags: io.serialize, parse.json, storage.record, io.file.save, text.format, storage, io, parse"""
        return {"id": str(self.id), "hash": self.hash, "at": self.at, "categories": list(self.categories),
                "concepts": list(self.concepts), "words": list(self.words),
                "source": {"kind": self.source.kind.value, "model": self.source.model, "prompt": self.source.prompt,
                           "vocab": self.source.vocab}}

    @classmethod
    def parse(cls, obj) -> "TagRecord":
        """The record a sidecar line's JSON object holds; TagError for any other shape.
        Tags: parse.json, parse.validate, io.serialize, storage.record, io.file.load, error.refuse, parse, storage"""
        src = obj.get("source") if isinstance(obj, dict) else None
        if not isinstance(obj, dict) or set(obj) != set(FIELDS) or not isinstance(src, dict) or \
                set(src) != {"kind", "model", "prompt", "vocab"} or src["kind"] not in set(TagKind):
            raise TagError(f"not a tag record: keys {sorted(obj) if isinstance(obj, dict) else type(obj).__name__}")
        try:
            iid = ItemId.parse(obj["id"])
        except IdError as e:
            raise TagError(str(e)) from e
        lists = [obj[f] for f in ("categories", "concepts", "words")]
        if not all(isinstance(x, list) for x in lists):
            raise TagError(f"tag record {iid}: categories, concepts and words are lists")
        return cls(iid, obj["hash"], obj["at"], *map(tuple, lists),
                   TagSource(TagKind(src["kind"]), src["model"], src["prompt"], src["vocab"]))


def tags(record: TagRecord) -> tuple[str, ...]:
    """Every searchable word of a record: its category ids, concept ids and free words, never their labels.
    Tags: text.search, text.word, storage.index, storage.record, storage.kv, parse.lex, text, storage"""
    return record.categories + record.concepts + record.words


def sidecar(repo, module: str) -> Path:
    """The sidecar path of `module` in `repo`; TagError for a module name that is a path.
    Tags: io.path, io.file, storage.index, storage.record, build.module, error.refuse, io, storage"""
    if not isinstance(module, str) or not MODULE.fullmatch(module):
        raise TagError(f"module {module!r} is not a module name")
    return Path(repo) / TAGS_DIR / f"{module}.jsonl"


def write(repo, module: str, records: Iterable[TagRecord]) -> Path:
    """Write `module`'s sidecar: one record per line sorted by id, LF endings; the only writer of spec/tags.
    Tags: io.file.save, io.serialize, io.newline, storage.record, storage.index, parse.json, io, storage"""
    path, rows = sidecar(repo, module), sorted(records, key=lambda r: str(r.id))
    dup = next((str(a.id) for a, b in zip(rows, rows[1:]) if a.id == b.id), None)
    if dup:
        raise TagError(f"{path.name}: {dup} holds two records")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r.json(), separators=(",", ":")) + "\n" for r in rows), encoding="utf-8",
                    newline="\n")
    return path


def read(repo) -> dict[ItemId, TagRecord]:
    """Every record of `repo`'s sidecars by id; TagError naming file:line for a bad line or an id held twice.
    Tags: io.file.load, parse.json, parse.validate, storage.record, storage.index, error.refuse, io, storage"""
    out: dict[ItemId, TagRecord] = {}
    for path in sorted((Path(repo) / TAGS_DIR).glob("*.jsonl")):
        rel = f"{TAGS_DIR}/{path.name}"
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            try:
                r = TagRecord.parse(json.loads(line))
            except (TagError, ValueError) as e:
                raise TagError(f"{rel}:{n}: {e}") from e
            if r.id in out:
                raise TagError(f"{rel}:{n}: {r.id} holds two records")
            out[r.id] = r
    return out


@dataclass(frozen=True)
class Taggable:
    """A taggable item as the census lists it (section 1's kinds; tests, consts and nested defs out)."""
    id: ItemId
    hash: str
    module: str  # its sidecar


@dataclass(frozen=True)
class Census:
    items: tuple[Taggable, ...]
    unindexed: Mapping[str, int]  # counted gaps: an extension ("cpp", "sh") or "tests" -> files or items


class CensusOf(Protocol):
    def __call__(self, repo, rev: str | None) -> Census: ...


def census(repo, rev: str | None = None) -> Census:
    """SEAM(TG2): index_api's census, the taggable items of `repo` at `rev` (None: the work tree) with their hashes
    and modules, and its unindexed counts. Unbuilt until TG2 lands; refuses rather than pass on an empty census.
    Tags: storage.index, parse.source, build.module, test.coverage, error.refuse, vcs.commit, storage, parse"""
    raise TagError(f"the census of {repo} is unbuilt (SEAM TG2: index_api's census lists taggable items)")


def attach(items: Iterable[Taggable], records: Mapping[ItemId, TagRecord]) -> dict[ItemId, TagRecord]:
    """Each item's record: its own id's when the hash holds, else any record with the item's hash moved to its id (a
    rename or a move keeps its tags with no tagger call), else its own stale record; an item with neither is absent.
    Tags: storage.record, storage.cache, security.hash, io.file.rename, storage.index, storage.kv, storage, io"""
    by_hash: dict[str, TagRecord] = {}
    for r in sorted(records.values(), key=lambda r: str(r.id)):
        by_hash.setdefault(r.hash, r)
    out = {}
    for item in items:
        own, twin = records.get(item.id), by_hash.get(item.hash)
        if own is not None and own.hash == item.hash:
            out[item.id] = own
        elif twin is not None:
            out[item.id] = replace(twin, id=item.id)
        elif own is not None:
            out[item.id] = own
    return out


@dataclass(frozen=True)
class TagConfig:
    gate: bool
    min_tags: int
    pending_hours: float
    recall: bool = False


def config(conf: Mapping) -> TagConfig:
    """The `[tags]` settings of a parsed overhaul.toml; the ratcheted ones read through anchors.setting.
    Tags: config.file, config.default, config.flag, config.limit, parse.toml, parse.validate, config, parse"""
    sect = conf.get("tags", {})
    hours = sect.get("pending_hours", PENDING_HOURS) if isinstance(sect, Mapping) else None
    if type(hours) not in (int, float) or hours <= 0:
        raise anchors.SettingError(f"[tags] pending_hours = {hours!r}: a number of hours above 0")
    return TagConfig(anchors.setting(conf, "tags", "gate"), anchors.setting(conf, "tags", "min_tags"), hours,
                     anchors.setting(conf, "tags", "recall"))


class Why(StrEnum):
    MISSING = "missing"
    STALE = "stale"
    FEW = "few"
    NO_CATEGORY = "no-category"
    UNKNOWN = "unknown"
    PENDING = "pending"
    UNINDEXED = "unindexed"


@dataclass(frozen=True)
class Finding:
    id: ItemId | None  # None for a tree-wide finding (an unindexed count)
    why: Why
    detail: str

    def __str__(self):
        return f"{self.id or 'tree'} {self.why}: {self.detail}"


@dataclass(frozen=True)
class GateReport:
    findings: tuple[Finding, ...]
    on: bool

    @property
    def refuses(self) -> bool:
        return self.on and bool(self.findings)


def _record_findings(r: TagRecord, v: vocab.Vocabulary, cfg: TagConfig, now: datetime) -> list[tuple[Why, str]]:
    if r.source.kind is TagKind.PENDING:
        age = now - r.when()
        late = age > timedelta(hours=cfg.pending_hours)
        return [(Why.PENDING, f"pending since {r.at}, over {cfg.pending_hours} h")] if late else []
    out, n = [], len(set(tags(r)))
    if n < cfg.min_tags:
        out.append((Why.FEW, f"{n} tags, {cfg.min_tags} needed"))
    if not r.categories:
        out.append((Why.NO_CATEGORY, "no category"))
    unknown = [c for c in r.categories if c not in v.categories] + [c for c in r.concepts if c not in v.concepts]
    if unknown:
        out.append((Why.UNKNOWN, f"not in the vocabulary as used: {', '.join(unknown)}"))
    return out


def check(head: Census, base_unindexed: Mapping[str, int], records: Mapping[ItemId, TagRecord],
          v: vocab.Vocabulary, cfg: TagConfig, now: datetime) -> GateReport:
    """The no-gaps gate over `head`'s taggable items and their attached `records`, and its unindexed counts against
    the base's; refuses (when cfg.gate is on) on any finding, each naming its id.
    Tags: test.coverage, error.refuse, security.guard, build.ci, storage.record, config.flag, error.report, test"""
    findings = []
    for item in sorted(head.items, key=lambda it: str(it.id)):
        r = records.get(item.id)
        if r is None:
            findings.append(Finding(item.id, Why.MISSING, "no tag record"))
        elif r.hash != item.hash:
            findings.append(Finding(item.id, Why.STALE, f"tagged at hash {r.hash[:12]}, the item is {item.hash[:12]}"))
        else:
            findings.extend(Finding(item.id, why, d) for why, d in _record_findings(r, v, cfg, now))
    for kind in sorted(head.unindexed):
        old, new = base_unindexed.get(kind, 0), head.unindexed[kind]
        if new > old:
            findings.append(Finding(None, Why.UNINDEXED, f"unindexed {kind} {old} -> {new}: it never rises"))
    return GateReport(tuple(findings), cfg.gate)


def main(argv=None, census_of: CensusOf = census, vocabulary: vocab.Vocabulary | None = None,
         now: datetime | None = None) -> int:
    """`tags.py --check <repo> [--base <rev>]`: print the gate's findings; 1 when it refuses or cannot judge.
    Tags: cli.args, cli.exit, cli.output, test.coverage, error.refuse, build.ci, config.file, cli"""
    ap = argparse.ArgumentParser(prog="tags.py")
    ap.add_argument("--check", required=True, metavar="REPO")
    ap.add_argument("--base", help="the rev whose unindexed counts may not rise (default: no rise check)")
    args = ap.parse_args(argv)
    repo = Path(args.check)
    try:
        conf_path = repo / "overhaul.toml"
        text = conf_path.read_text(encoding="utf-8") if conf_path.is_file() else None
        cfg = config(anchors.parse_toml(text, str(conf_path)))
        v = vocabulary or vocab.load(repo)
        head = census_of(repo, None)
        base = census_of(repo, args.base).unindexed if args.base else head.unindexed
        report = check(head, base, attach(head.items, read(repo)), v, cfg, now or datetime.now(timezone.utc))
    except (TagError, anchors.JudgeConfigError, vocab.VocabError, OSError) as e:
        print(f"tags.py: {e}")
        return 1
    for f in report.findings:
        print(f)
    print(f"tags gate {'on' if report.on else 'off'}: {len(report.findings)} finding(s)"
          + (", refused" if report.refuses else ""))
    return 1 if report.refuses else 0


if __name__ == "__main__":
    sys.exit(main())
