"""tags.py: the tags-at-write push check (references/tags.md), the one owner of the tag gate.

A builder writes a `tags:` line in the doc comment of every public item it adds or changes: at least MIN_TAGS distinct,
comma-separated search tags and at most MAX_TAGS (what it does, the domain, the math or algorithm, inputs and outputs,
common synonyms), so `index_api.py --find` reaches it by any of those words. The line is search data this check owns:
brevity's caps skip it on the items this check judges (rulings N79, N79b; `judged`, the one item test; `tag_lines`), so the maximum is what keeps it from being padded. The parsing is index_api's (one doc reader: item["tags"]).

`faults(repo, base, head=None)` judges the working tree (or the commit `head`) against `base`: each public item (index_api's `vis`; const, static, test
items and test folders out) that is new, or whose own text changed, with fewer than MIN_TAGS or more than MAX_TAGS tags is
one Fault naming it. An item's own text runs from its doc comment and attributes to the next item's, so tagging one item never makes
its neighbour changed. `new_terms` lists tag words outside the vocabulary (vocab.py): allowed, reported so the
vocabulary grows from them. Every push door calls this module; none holds a copy of the rule. `aao_check(run)` is
the all-at-once driver's "tags" item (harness aao.CHECKS): each wave task branch, or combined after the wave, against
the contracts branch.

    py -3 tags.py --check-diff <base> [repo]   exit 1 naming each item out of range; last line TAGS OK or TAGS REFUSED <n>
"""
import os
import subprocess
import sys
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402
import rust_src  # noqa: E402

MIN_TAGS = 8  # owner 12-17: "no gaps"; the plan's provisional N (function-tags section 5) until its recall curve fixes it
MAX_TAGS = 20  # ruling N79: the tags line is outside brevity's comment caps, so this check bounds it
UNTAGGED_KINDS = frozenset({"const", "static"})  # their name is their purpose (the plan's taggable kinds)
HEAD_PREFIXES = ("///", "//", "#", "@", "/*", "*")  # doc comments, attributes and decorators above an item
DOC = "skills/overhaul-build/references/tags.md"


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


def judged(path, item):
    """Does the tags check judge this item of the file at path: public, a taggable kind, outside test files.

    tags: tags, judged, item test, public, visibility, kind, test files, scope, gate, predicate
    """
    return bool(item["vis"]) and item.get("kind") not in UNTAGGED_KINDS and not _test_path(path)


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


def _sha(repo, ref):
    r = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"], cwd=repo, capture_output=True,
                       text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def aao_check(run):
    """The all-at-once driver's tags item: "<who>: <fault>" per item out of range on each wave task branch (or on
    combined after the wave) against the contracts branch; a missing branch is a problem (fails closed). `run` is the
    driver's Run: repo, step, branch(kind), wave_tasks() of tasks with a row.

    tags: all at once, aao, driver, check, tags, branches, wave, combined, contracts, gate
    """
    pairs = ([("t/" + t.row, t.row) for t in run.wave_tasks()] if run.step == "wave" else [("combined", "combined")])
    base = _sha(run.repo, run.branch("contracts"))
    if not base:
        return [f"contracts: no branch {run.branch('contracts')}"]
    out = []
    for kind, who in pairs:
        head = _sha(run.repo, run.branch(kind))
        out += [f"{who}: {f}" for f in faults(run.repo, base, head=head)] if head else [
            f"{who}: no branch {run.branch(kind)}"]
    return out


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
