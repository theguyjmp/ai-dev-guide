"""tags.py: the tags-at-write push check (references/tags.md), the one owner of the tag gate.

A builder writes a `tags:` line in the doc comment of every public item it adds or changes: at least MIN_TAGS distinct,
comma-separated search tags and at most MAX_TAGS (what it does, the domain, the math or algorithm, inputs and outputs,
common synonyms), so `index_api.py --find` reaches it by any of those words. The line is search data this check owns:
brevity's caps skip it on the items this check judges (rulings N79, N79b; `judged`, the one item test; `tag_lines`), so the maximum is what keeps it from being padded. The parsing is index_api's (one doc reader: item["tags"]).

`faults(repo, base, head=None)` judges the working tree (or the commit `head`) against `base`: each public item (index_api's `vis`; const, static, test
items and test folders out) that is new, or whose own text changed, with fewer than MIN_TAGS or more than MAX_TAGS tags is
one Fault naming it. An item's own text runs from its doc comment and attributes to the next item's, so tagging one item never makes
its neighbour changed. `new_terms` lists tag words outside the vocabulary (vocab.py): allowed, reported so the
vocabulary grows from them. Every push door calls this module; none holds a copy of the rule. A driver that judges branches lists them itself and
calls `faults(repo, base, head=<branch sha>)` once per branch.

Tags written after the fact (tagger.py) live beside the source, in spec/tags/<module>.jsonl: one TagRecord per line,
sorted by id. `read_records` and `write_records` are the only reader and writer of those files. An item's own `tags:`
line wins over its record; a record whose hash no longer matches its item still serves search until it is refreshed.

    py -3 tags.py --check-diff <base> [repo]   exit 1 naming each item out of range; last line TAGS OK or TAGS REFUSED <n>
"""
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402
import rust_src  # noqa: E402

MIN_TAGS = 8  # owner 12-17: "no gaps"; the plan's provisional N (function-tags section 5) until its recall curve fixes it
MAX_TAGS = 20  # ruling N79: the tags line is outside brevity's comment caps, so this check bounds it
UNTAGGED_KINDS = frozenset({"const", "static"})  # their name is their purpose (the plan's taggable kinds)
HEAD_PREFIXES = ("///", "//", "#", "@", "/*", "*")  # doc comments, attributes and decorators above an item
DOC = "skills/overhaul-build/references/tags.md"
RECORD_DIR = Path("spec") / "tags"
MODULE = re.compile(r"[\w-]+")  # a module's name is its record file's stem


class RecordError(ValueError):
    """A tag record or record file out of shape; the message names the id or the file and line.

    tags: error, exception, tag record, sidecar, invalid, malformed, refuse, validation, parse, jsonl
    """


class TagSource(StrEnum):
    """Who wrote a record's tags.

    tags: enum, source, origin, tagger, author, tag record, provenance, model, written by
    """
    TAGGER = "tagger"
    AUTHOR = "author"


def distinct(tags):
    """The tags once each by index_api.tag_key, as first written, in order.

    tags: distinct, dedupe, unique, tags, repeats, order, normalize, case, plural
    """
    first = {}
    for t in tags:
        first.setdefault(index_api.tag_key(t), t)
    return tuple(first.values())


@dataclass(frozen=True)
class TagRecord:
    """The search tags of one item, kept outside its source. id is str(index_api.ItemId), hash the item's
    index_api.content_hash when it was tagged, prompt the version of the prompt that produced the tags. Refuses a shape
    search could not use: a bad id, tags outside MIN_TAGS to MAX_TAGS, a repeat, a blank or a comma.

    tags: tag record, dataclass, sidecar, item id, content hash, tags, source, model, prompt version, typed, search data
    """
    id: str
    hash: str
    tags: tuple[str, ...]
    source: TagSource
    model: str
    prompt: str

    def __post_init__(self):
        try:
            index_api.ItemId.parse(self.id)
            object.__setattr__(self, "source", TagSource(self.source))
        except ValueError as e:
            raise RecordError(str(e)) from e
        if not isinstance(self.hash, str) or not self.hash or not isinstance(self.model, str) or \
                not isinstance(self.prompt, str):
            raise RecordError(f"{self.id}: hash, model and prompt are text, hash never empty")
        if not isinstance(self.tags, (tuple, list)) or not all(
                isinstance(t, str) and index_api.split_tags(t) == [t] for t in self.tags):
            raise RecordError(f"{self.id}: tags are a list of texts, none blank, padded or holding a comma")
        object.__setattr__(self, "tags", tuple(self.tags))
        if len(distinct(self.tags)) != len(self.tags) or not MIN_TAGS <= len(self.tags) <= MAX_TAGS:
            raise RecordError(f"{self.id}: {len(distinct(self.tags))} distinct of {len(self.tags)} tags, need "
                              f"{MIN_TAGS} to {MAX_TAGS}, none repeated")


FIELDS = tuple(f.name for f in fields(TagRecord))


def repo_key(repo):
    """The repo part of every item id of `repo`: overhaul.toml's `[index] repo`, None when it names none.

    tags: repo key, item id, overhaul.toml, config, index, prefix, read, toml, identifier
    """
    path = Path(repo) / "overhaul.toml"
    key = tomllib.loads(path.read_text(encoding="utf-8")).get("index", {}).get("repo") if path.is_file() else None
    if why := index_api.key_change(None, key):
        raise index_api.IdError(why)
    return key


def _record(line):
    row = json.loads(line)
    if not isinstance(row, dict) or set(row) != set(FIELDS):
        raise RecordError(f"a record has exactly the keys {', '.join(FIELDS)}")
    return TagRecord(**row)


def read_records(repo) -> dict[str, TagRecord]:
    """{id: record} of every spec/tags/*.jsonl file, stale hashes included; {} when there are none. RecordError names
    the file and line of a broken record or of an id already read.

    tags: read, load, tag records, sidecar, jsonl, parse, spec tags, by id, search data, validation
    """
    out = {}
    for path in sorted((Path(repo) / RECORD_DIR).glob("*.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").removesuffix("\n").split("\n"), 1):
            if not line:  # an empty file, or a blank last line
                continue
            try:
                rec = _record(line)
                if rec.id in out:
                    raise RecordError(f"{rec.id} has a second record")
            except ValueError as e:
                raise RecordError(f"{path.name}:{n}: {e}") from e
            out[rec.id] = rec
    return out


def write_records(repo, module, records: Iterable[TagRecord]) -> Path:
    """Replace the module's record file with `records`, sorted by id, and return its path. A reader sees the old file
    or the new one, never half of it.

    tags: write, save, tag records, sidecar, jsonl, module, sorted, atomic, replace, spec tags, persist
    """
    if not MODULE.fullmatch(module):
        raise RecordError(f"module {module!r} cannot name a record file")
    rows = sorted(records, key=lambda r: r.id)
    if twice := {a.id for a, b in zip(rows, rows[1:], strict=False) if a.id == b.id}:
        raise RecordError(f"module {module}: more than one record for {', '.join(sorted(twice))}")
    path = Path(repo) / RECORD_DIR / f"{module}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text("".join(json.dumps(asdict(r), ensure_ascii=False) + "\n" for r in rows), encoding="utf-8",
                   newline="\n")
    os.replace(tmp, path)
    return path


@dataclass(frozen=True)
class Fault:
    """One public item with too few or too many tags; str() is the refusal line naming it.

    tags: tags, fault, finding, refusal, item, push check, gate, report, missing, padded
    """
    path: str
    line: int
    label: str
    count: int
    low: int
    high: int

    def __str__(self):
        return (f"{self.path}:{self.line} {self.label}: {self.count} tags, need {self.low} to {self.high} "
                f"(its doc comment's `tags:` line: {DOC})")


def _git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo}: {r.stderr.strip()[:200]}")
    return r.stdout


def _test_path(path):
    parts = path.split("/")
    return any(p in index_api.TEST_DIRS for p in parts[:-1]) or parts[-1].startswith("test_")


def taggable(path, item):
    """May this item of the file at path carry tags: a kind whose name is not its whole purpose, outside tests.
    Public and private alike; the push check judges the public ones (judged), the tagger both.

    tags: taggable, item test, kind, const, static, test files, scope, predicate, private, public
    """
    return item.get("kind") not in UNTAGGED_KINDS and not item.get("test") and not _test_path(path)


def judged(path, item):
    """Does the tags check judge this item of the file at path: public and taggable.

    tags: tags, judged, item test, public, visibility, kind, test files, scope, gate, predicate
    """
    return bool(item["vis"]) and taggable(path, item)


def tag_lines(path, text):
    """{line: text} of the `tags:` line in the docstring of each item of one Python file this check judges: the
    search data brevity's caps leave out (rulings N79, N79b). Other languages: none yet.

    tags: tags, judged, lines, docstring, brevity, comment share, line caps, skip, metadata, python
    """
    at = {it["line"] for it in index_api.items_of(path, text) if judged(path, it)}
    if not at or index_api.EXTS.get(os.path.splitext(path)[1]) != "python":
        return {}
    ast, lines, out = index_api.ast, text.splitlines(), {}
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.lineno in at and \
                ast.get_docstring(n, clean=False):
            first = n.body[0].lineno
            out |= next(({first + i: lines[first + i - 1]} for i, x in enumerate(n.body[0].value.value.splitlines())
                         if index_api.TAG_LINE.match(x.strip())), {})
    return out


def changed_files(repo, base, head=None):
    """Source files of an indexed language the working tree (or commit head) changes against base, test files out.

    tags: git, diff, changed, files, source, base, filter, push check, test files
    """
    names = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=AMR", base, *([head] if head else [])
                 ).split("\n")
    return [p for p in names if os.path.splitext(p)[1] in index_api.EXTS and not _test_path(p)]


def _ends(path, text):
    """{item line: its last line} where the language says it (Rust: the closing brace or `;`; Python: ast end_lineno);
    an item with no entry ends at the next item's head. Folds into index_api's span() when TG1 lands.

    tags: span, end, line, rust, python, brace, ast, item, boundary, parse
    """
    lang, out = index_api.EXTS.get(os.path.splitext(path)[1]), {}
    if lang == "python":
        try:
            nodes = index_api.ast.walk(index_api.ast.parse(text))
        except (SyntaxError, ValueError):
            return out
        return {n.lineno: n.end_lineno for n in nodes if hasattr(n, "end_lineno") and
                isinstance(n, (index_api.ast.FunctionDef, index_api.ast.AsyncFunctionDef, index_api.ast.ClassDef))}
    if lang == "rust":
        toks = rust_src.tokens(text)
        for i, (k, t, ln) in enumerate(toks):
            if k != "ident" or t not in index_api.ITEM_KW | {"fn", "macro_rules"} or ln in out:
                continue
            depth = 0
            for j in range(i + 1, len(toks)):
                c = toks[j][1]
                if toks[j][0] == "ident":
                    continue
                if c in "([":
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif depth == 0 and c in "{;":
                    out[ln] = toks[min(rust_src.match_close(toks, j) if c == "{" else j, len(toks) - 1)][2]
                    break
    return out


def regions(path, text):
    """{(label, ordinal): (item, own text)} of one file's items, ordinal counting a repeated label in source order.
    Own text runs from the item's head (doc comment, attributes, decorators) to its end (_ends) or the next item's
    head, whichever is first; trailing blank lines and line-end spaces are out.

    tags: item, span, region, text, doc comment, compare, change detection, ordinal, label, source
    """
    lines = text.splitlines()
    items = sorted(index_api.items_of(path, text), key=lambda it: it["line"])
    starts = []
    for it in items:
        i = it["line"] - 1
        while i > 0 and lines[i - 1].strip().startswith(HEAD_PREFIXES):
            i -= 1
        starts.append(i)
    out, seen, ends = {}, {}, _ends(path, text)
    for k, it in enumerate(items):
        end = starts[k + 1] if k + 1 < len(items) and starts[k + 1] > starts[k] else len(lines)
        end = min(end, ends.get(it["line"], end))
        own = [ln.rstrip() for ln in lines[starts[k]:max(end, it["line"])]]
        while own and not own[-1]:
            own.pop()
        lab = index_api.label(it)
        seen[lab] = seen.get(lab, 0) + 1
        out[(lab, seen[lab])] = (it, "\n".join(own))
    return out


def _worktree_text(repo, paths):
    out = {}
    for p in paths:
        with open(os.path.join(repo, p), encoding="utf-8", errors="replace") as fh:
            out[p] = fh.read()
    return out


def touched(repo, base, head=None):
    """The public items of the working tree (or commit head) that are new or whose own text changed against base.

    tags: git, diff, changed, new, public, items, compare, base, push check, tags
    """
    paths = changed_files(repo, base, head)
    old = index_api.cat_files(repo, base, paths)
    texts = index_api.cat_files(repo, head, paths) if head else _worktree_text(repo, paths)
    out = []
    for p in paths:
        now = regions(p, texts.get(p, ""))
        was = regions(p, old.get(p, ""))
        for key, (it, own) in now.items():
            if judged(p, it) and (key not in was or was[key][1] != own):
                out.append(it)
    return out


def faults(repo, base, min_tags=MIN_TAGS, max_tags=MAX_TAGS, head=None):
    """One Fault per touched public item with fewer than min_tags or more than max_tags tags, in path and line order.

    tags: tags, gate, check, refuse, count, minimum, maximum, public, items, push check, validation
    """
    return [Fault(it["path"], it["line"], index_api.label(it), len(it["tags"]), min_tags, max_tags)
            for it in touched(repo, base, head) if not min_tags <= len(it["tags"]) <= max_tags]


def new_terms(repo, base):
    """Sorted tag words of the touched items that no vocabulary concept holds (reported, never refused).

    tags: tags, vocabulary, terms, unknown, gap, synonyms, report, search, grow
    """
    import vocab  # lazy: vocab imports index_api
    v = vocab.load(repo)
    return sorted({w for it in touched(repo, base) for t in it["tags"] for w in index_api.tag_key(t).split() if w not in v.by_term})


def main(argv):
    """The CLI: --check-diff <base> [repo]; exit 1 naming each item short of tags or over the maximum.

    tags: cli, command line, entry point, push check, tags, gate, exit code, report
    """
    if len(argv) < 2 or argv[0] != "--check-diff":
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    base, repo = argv[1], argv[2] if len(argv) > 2 else "."
    found = faults(repo, base)
    for f in found:
        print(f)
    terms = new_terms(repo, base)
    if terms:
        print("new tag terms (allowed; add recurring ones to vocabulary.toml): " + ", ".join(terms))
    print(f"TAGS REFUSED {len(found)}" if found else "TAGS OK")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
