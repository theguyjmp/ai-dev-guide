"""vocab.py: the controlled vocabulary, the one owner of search terms and query expansion (function-tags section 2).

The base file is overhaul-build/vocabulary.toml (shared by every project); a project may add spec/vocabulary.toml.
One table per concept, its id the stable dotted path of the table header:

    [math.transform.rotate]
    label = "rotate"
    synonyms = ["rotation", "spin", "turn", "revolve"]
    narrower = []          # ids one level more specific; the only parent-to-child edge
    shared = []            # terms this concept also holds although another concept owns them

A category is a top-level id. Terms (label and synonyms) are kept as written; each must normalize through
index_api.words (the one tokenizer: lower case, stop words out, singular) to exactly one stable word, its search
word, which the term lookup and expand use. So "roll back" or "new" is refused, not lost.
Validation refuses, naming the ids: a duplicate table (the TOML error, naming the file), a table with no label or
an unknown key, an id segment outside [a-z][a-z0-9_]*, a term held by two concepts unless every holder but one
lists it in `shared`, a `shared` term no other concept holds, a narrower id that does not exist, a cycle, a concept
not reachable from a category. The extension may add concepts, synonyms, narrower ids and shared terms; it never
removes anything, and a label different from the base's is refused as a rename of a base id.

expand(words, vocabulary) maps each query word (index_api.words output) to every word it reaches: the word itself
at 1.0 (typed), each concept's label and synonyms that hold it at 1.0 (synonym), its own other forms at 0.9 (form:
hang, hanging, hanged), its narrower concepts' terms at 0.7 (narrower), its parents' terms at 0.4 (broader). A word that is no term comes back in `gaps`. Tags store
concept ids, never their terms, so a vocabulary edit needs no re-tag; `vocab_hash` versions the merged tables.

    py -3 vocab.py [repo]    validate the merged vocabulary; exit 1 with every problem
"""
import functools
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

import index_api

BASE = Path(__file__).resolve().parents[1] / "vocabulary.toml"
EXTENSION = Path("spec") / "vocabulary.toml"
FIELDS = ("label", "synonyms", "narrower", "shared")
SEGMENT = re.compile(r"[a-z][a-z0-9_]*\Z")


class VocabError(ValueError):
    """The vocabulary is malformed; `problems` holds one line per finding.

    tags: exception, vocabulary, malformed, validation error, problems, refused, findings, tags, terms, load error @@
    """

    def __init__(self, problems: Iterable[str]):
        self.problems = tuple(problems)
        super().__init__("vocabulary refused:\n  " + "\n  ".join(self.problems))


class Via(StrEnum):
    """How a query word reached a vocabulary concept.

    tags: enum, match kind, typed, synonym, word form, narrower, broader, query expansion, vocabulary, hit source, string enum
    """
    TYPED = "typed"
    SYNONYM = "synonym"
    FORM = "form"
    NARROWER = "narrower"
    BROADER = "broader"


WEIGHT = {Via.TYPED: 1.0, Via.SYNONYM: 1.0, Via.FORM: 0.9, Via.NARROWER: 0.7, Via.BROADER: 0.4}
PRECEDENCE = tuple(Via)  # at equal weight the earlier way wins


@dataclass(frozen=True)
class Concept:
    """One vocabulary concept with its label, synonyms and narrower concepts.

    tags: dataclass, concept, vocabulary, label, synonyms, narrower, search words, terms, id, taxonomy, thesaurus
    """
    id: str
    label: str
    synonyms: tuple[str, ...]  # as written, sorted, the label excluded
    narrower: tuple[str, ...]  # sorted ids
    words: tuple[str, ...]  # the terms' search words (index_api.words): the label's, then the rest sorted

    @property
    def terms(self) -> tuple[str, ...]:
        """The concept label followed by its synonyms.

        tags: terms, label, synonyms, concept, vocabulary, tuple, names, words, alternatives, property @@
        """
        return (self.label, *self.synonyms)


@dataclass(frozen=True)
class Vocabulary:
    """The validated tag vocabulary with its term index and hash.

    tags: dataclass, vocabulary, concepts, term index, broader, narrower, hash, thesaurus, taxonomy, search words, tags, merged
    """
    concepts: Mapping[str, Concept]
    by_term: Mapping[str, tuple[str, ...]]  # search word -> sorted ids of the concepts holding it
    broader: Mapping[str, tuple[str, ...]]  # id -> sorted ids listing it as narrower
    hash: str

    @property
    def categories(self) -> tuple[str, ...]:
        """Sorted ids of the top-level categories.

        tags: categories, top level, concepts, vocabulary, sorted, no dot, roots, list, taxonomy, property @@
        """
        return tuple(sorted(c for c in self.concepts if "." not in c))

    def below(self, cid: str) -> tuple[str, ...]:
        """Every concept reachable from `cid` through narrower edges, itself excluded, sorted.

        tags: descendants, narrower, traversal, reachable, concept, graph walk, sorted, transitive, children, vocabulary, taxonomy @@
        """
        seen, todo = set(), list(self.concepts[cid].narrower)
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(self.concepts[n].narrower)
        return tuple(sorted(seen))


@dataclass(frozen=True)
class Hit:
    """One expanded query word with its weight and the concept it came from.

    tags: dataclass, hit, weight, via, concept, search match, expansion, query word, gap word, score
    """
    weight: float
    via: Via
    concept: str | None  # the concept whose term this word is; None for a typed gap word and for a form


@dataclass(frozen=True)
class Expansion:
    """Result of expanding a query: weighted hits and words no concept knows.

    tags: dataclass, expansion, hits, gaps, query words, search, synonyms, weighted words, vocabulary, unknown words, result
    """
    hits: Mapping[str, Hit]  # word -> its best hit, in the order first reached
    gaps: tuple[str, ...]  # query words that are no term of any concept, in query order


@dataclass
class _Raw:
    """One table as read, before normalization; merged across the base and the extension."""
    label: str | None = None
    synonyms: tuple[str, ...] = ()
    narrower: tuple[str, ...] = ()
    shared: tuple[str, ...] = ()


def _tables(doc: Mapping, prefix: str, out: dict[str, _Raw], problems: list[str]) -> None:
    """Flatten nested TOML tables into id -> _Raw."""
    for key, val in doc.items():
        cid = f"{prefix}.{key}" if prefix else key
        if isinstance(val, Mapping):
            if not SEGMENT.match(key):
                problems.append(f"{cid}: id segment {key!r} is not [a-z][a-z0-9_]*")
            out[cid] = _Raw()
            _tables(val, cid, out, problems)
            continue
        if not prefix or key not in FIELDS:
            where = prefix or "<top>"
            problems.append(f"{where}: unknown key {key!r} (keys: {', '.join(FIELDS)}; a table is a concept)")
            continue
        raw = out[prefix]
        if key == "label":
            if not isinstance(val, str):
                problems.append(f"{prefix}: label is not a string")
            else:
                raw.label = val
        elif not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            problems.append(f"{prefix}: {key} is not a list of strings")
        else:
            setattr(raw, key, tuple(val))


def _merge(base: dict[str, _Raw], ext: dict[str, _Raw], problems: list[str]) -> dict[str, _Raw]:
    out = {cid: _Raw(r.label, r.synonyms, r.narrower, r.shared) for cid, r in base.items()}
    for cid, r in ext.items():
        if cid not in out:
            out[cid] = r
            continue
        have = out[cid]
        if r.label is not None and r.label != have.label:
            problems.append(f"{cid}: the extension renames a base id (label {have.label!r} -> {r.label!r})")
        have.synonyms += r.synonyms
        have.narrower += r.narrower
        have.shared += r.shared
    return out


def _word(cid: str, term: str, problems: list[str]) -> str | None:
    got = index_api.words(term)
    if len(got) != 1 or index_api.words(got[0]) != got:  # stable: "refs" cuts to the stop word "ref"
        problems.append(f"{cid}: term {term!r} is not one search word (index_api.words gives {got})")
        return None
    return got[0]


def _concepts(raws: Mapping[str, _Raw], problems: list[str]) -> tuple[dict[str, Concept], dict[str, set[str]]]:
    concepts, shared = {}, {}
    for cid, r in sorted(raws.items()):
        if r.label is None:
            problems.append(f"{cid}: no label")
            continue
        label = _word(cid, r.label, problems)
        found = [w for t in r.synonyms if (w := _word(cid, t, problems))]
        shared[cid] = {w for t in r.shared if (w := _word(cid, t, problems))}
        if label:
            syns = tuple(sorted(set(r.synonyms) - {r.label}))
            words = (label, *sorted(set(found) - {label}))
            concepts[cid] = Concept(cid, r.label, syns, tuple(sorted(set(r.narrower))), words)
    return concepts, shared


def _check_terms(concepts: Mapping[str, Concept], shared: Mapping[str, set[str]], problems: list[str]) -> dict:
    by_term: dict[str, list[str]] = {}
    for c in concepts.values():
        for t in c.words:
            by_term.setdefault(t, []).append(c.id)
    for t, ids in sorted(by_term.items()):
        owners = [cid for cid in ids if t not in shared.get(cid, ())]
        if len(ids) > 1 and len(owners) != 1:
            problems.append(f"term {t!r} is held by {', '.join(ids)}: every holder but one lists it in shared")
    for cid, terms in sorted(shared.items()):
        for t in sorted(terms):
            if cid in concepts and (t not in concepts[cid].words or len(by_term.get(t, ())) < 2):
                problems.append(f"{cid}: shared term {t!r} is not a term both it and another concept hold")
    return {t: tuple(sorted(ids)) for t, ids in by_term.items()}


def _check_graph(concepts: Mapping[str, Concept], problems: list[str]) -> dict[str, tuple[str, ...]]:
    parents: dict[str, set[str]] = {cid: set() for cid in concepts}
    for c in concepts.values():
        for n in c.narrower:
            if n in concepts:
                parents[n].add(c.id)
            else:
                problems.append(f"{c.id}: narrower id {n!r} does not exist")
    state: dict[str, int] = {}  # 1 on the walk, 2 done

    def walk(cid: str, path: list[str]) -> None:
        state[cid] = 1
        for n in concepts[cid].narrower:
            if state.get(n) == 1:
                problems.append("narrower cycle: " + " -> ".join(path[path.index(n):] + [n]))
            elif n in concepts and n not in state:
                walk(n, path + [n])
        state[cid] = 2

    for cid in sorted(concepts):
        if cid not in state:
            walk(cid, [cid])
    reached, todo = set(), [c for c in concepts if "." not in c]
    while todo:
        cid = todo.pop()
        if cid not in reached:
            reached.add(cid)
            todo.extend(n for n in concepts[cid].narrower if n in concepts)
    for cid in sorted(set(concepts) - reached):
        problems.append(f"{cid}: not reachable from a category (no concept lists it in narrower)")
    return {cid: tuple(sorted(ps)) for cid, ps in parents.items()}


def _digest(concepts: Mapping[str, Concept]) -> str:
    rows = [[c.id, c.label, list(c.synonyms), list(c.narrower), list(c.words)] for _, c in sorted(concepts.items())]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def build(base: Mapping, extension: Mapping | None = None) -> Vocabulary:
    """The validated Vocabulary from parsed TOML documents; VocabError lists every problem.

    tags: build, vocabulary, validate, toml, parse, merge extension, problems, concepts, synonyms, narrower, load, construct, taxonomy @@
    """
    problems: list[str] = []
    raw_base: dict[str, _Raw] = {}
    _tables(base, "", raw_base, problems)
    raws = raw_base
    if extension:
        raw_ext: dict[str, _Raw] = {}
        _tables(extension, "", raw_ext, problems)
        raws = _merge(raw_base, raw_ext, problems)
    concepts, shared = _concepts(raws, problems)
    by_term = _check_terms(concepts, shared, problems)
    broader = _check_graph(concepts, problems)
    if problems:
        raise VocabError(problems)
    return Vocabulary(MappingProxyType(concepts), MappingProxyType(by_term), MappingProxyType(broader),
                      _digest(concepts))


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise VocabError([f"{path}: {e}"]) from e


@functools.cache
def _load(extension: Path | None) -> Vocabulary:
    return build(_read(BASE), _read(extension) if extension else None)


def load(repo: str | Path | None = None) -> Vocabulary:
    """The base vocabulary merged with `repo`'s spec/vocabulary.toml when it has one; loaded once per process.

    tags: load, vocabulary, base, extension, repo, toml, cached once, merge, spec vocabulary, read, process cache @@
    """
    ext = Path(repo).resolve() / EXTENSION if repo is not None else None
    return _load(ext if ext and ext.is_file() else None)


def vocab_hash(repo: str | Path | None = None) -> str:
    """sha256 of the merged, sorted tables: the version a TagSource records.

    tags: hash, sha256, vocabulary, version, merged tables, tag source, fingerprint, digest, repo, cache key @@
    """
    return load(repo).hash


FORM_ENDS = ("ing", "ed")
MIN_BASE = 3  # letters a word keeps without its ending: "hanging" is a form of "hang", "ring" of nothing


def word_forms(word: str) -> tuple[str, ...]:
    """The other forms of a search word, sorted: its base and the base with each of FORM_ENDS, a final e or a doubled
    last letter allowed for (trim: trimming; bake: baking). By spelling alone, so some are no real words: they match
    nothing.

    tags: word forms, inflection, stemming, verb endings, hang hanging, spelling, base word, search words, query expansion, variants
    """
    base = next((word[:-len(end)] for end in FORM_ENDS if word.endswith(end)), word)
    if len(base) < MIN_BASE or not re.search("[aeiouy]", base):
        base = word
    if base == word:
        base = word[:-1] if word.endswith("e") and len(word) > MIN_BASE else word
    elif base[-1] == base[-2] and len(base) > MIN_BASE and base[-1] not in "lsz":  # trimming, not filling
        base = base[:-1]
    ends = [base + end for end in ("", "e", *FORM_ENDS)] + [base + base[-1] + end for end in FORM_ENDS]
    return tuple(sorted(w for end in set(ends) for w in index_api.words(end) if w != word))


def expand(words: Iterable[str], v: Vocabulary) -> Expansion:
    """Every word the query words reach in `v` (load(repo): the base plus that repo's extension), each at its best
    weight; words that are no term come back in gaps. No default vocabulary: a caller never drops an extension.

    tags: query expansion, synonyms, narrower, broader, weights, search words, gaps, vocabulary, hits, thesaurus, search, typed word @@
    """
    hits: dict[str, Hit] = {}
    gaps: list[str] = []

    def put(word: str, via: Via, concept: str | None) -> None:
        new, old = Hit(WEIGHT[via], via, concept), hits.get(word)
        if old is None or (new.weight, -PRECEDENCE.index(via)) > (old.weight, -PRECEDENCE.index(old.via)):
            hits[word] = new

    for w in dict.fromkeys(words):
        ids = v.by_term.get(w, ())
        put(w, Via.TYPED, ids[0] if ids else None)
        if not ids:
            gaps.append(w)
        for form in word_forms(w):
            put(form, Via.FORM, None)
        for cid in ids:
            for t in v.concepts[cid].words:
                put(t, Via.SYNONYM, cid)
            for way, others in ((Via.NARROWER, v.concepts[cid].narrower), (Via.BROADER, v.broader[cid])):
                for o in others:
                    for t in v.concepts[o].words:
                        put(t, way, o)
    return Expansion(MappingProxyType(hits), tuple(gaps))


def tag_words(tag: str, v: Vocabulary) -> tuple[str, ...]:
    """The search words a tag stands for: a concept id's label and synonyms, any other tag's own words.

    tags: tag, words, concept, label, synonyms, free word, phrase, tokenize, search words, vocabulary, index
    """
    return v.concepts[tag].words if tag in v.concepts else tuple(index_api.words(tag))


def reach(tag: str, e: Expansion, v: Vocabulary) -> float:
    """How strongly an expanded query reaches an item's tag, 0.0 to 1.0: the best hit on any of its tag_words; 0.0
    when the query does not reach it.

    tags: relevance, score, tag, expanded query, weight, concept, search ranking, match strength, vocabulary, free word, hit @@
    """
    return max((e.hits[w].weight for w in tag_words(tag, v) if w in e.hits), default=0.0)


def main(argv: list[str]) -> int:
    """CLI entry: load the vocabulary and print how many concepts it holds.

    tags: cli, entry point, vocabulary check, load, validate, print counts, categories, concepts, search words, exit code, command line
    """
    try:
        v = load(argv[0] if argv else None)
    except VocabError as e:
        print(e)
        return 1
    print(f"vocabulary ok: {len(v.categories)} categories, {len(v.concepts)} concepts, {len(v.by_term)} search words, "
          f"hash {v.hash[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
