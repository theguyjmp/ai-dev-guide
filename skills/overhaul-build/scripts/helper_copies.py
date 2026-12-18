"""helper_copies.py: the diff-only owner check for test helpers (STANDARDS S1/S6), run by the rules gates.

A helper (a free function, not a test) that a change ADDS to a test file or a test kit repeats a helper of another
test file or kit when it has
  - its name and its signature (a one-word name in index_api.COMMON excepted),
  - its normalized body: the same tokens, its own parameter and `let` names numbered (a renamed copy), or
  - its call sequence: the same callees in the same order, arguments, paths and literals dropped (a copy that inlines
    the owner's parameters as constants or adds a field to a JSON literal; at least CALLS_MIN calls).
Those are refused, naming the owner's path. A compound name alone (`two_sets`, another signature) is a hint only:
printed, never refused. Text similarity is not used: the copies this targets score 0 on a share-of-body measure.
Owners come from the committed capability index (index_api.py: spec/index, the one index, test helpers and kits
included) plus the helpers the change adds to its other files, each confirmed in the work tree, so a stale line or an
owner the change deletes or moves is never named. Existing code is not re-judged: a helper its file had at base
passes. A helper two test files need moves to the test kit.

    py -3 helper_copies.py [repo] --base <rev>    print the problems and hints against base; exit 1 on a problem
"""
import os
import re
import subprocess
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402
import rust_src  # noqa: E402

BODY_MIN = 12  # tokens: a shorter body is a call or a constant, which two helpers may share without one owning it
CALLS_MIN, CALLS_DISTINCT = 10, 6  # fewer calls, or fewer distinct callees, is an idiom (a json! table, a lookup)
PARAM_NAME = re.compile(r"(?<=[(,] )(?:mut )?\w+: |(?<=\()(?:mut )?\w+: ")
PATH_PREFIX = re.compile(r"\b\w+::")
SAME_NAME, SAME_SIG, SAME_BODY, SAME_CALLS = "same name", "same name and signature", "same body", "same calls"


class Body(NamedTuple):
    """The comparable forms of a helper's body, each None when too short to tell an owner from an idiom.

    tags: body, shape, calls, helper, function, comparable, rust, tokens, duplicate, named tuple, idiom, fingerprint
    """
    shape: tuple | None
    calls: tuple | None


class Copy(NamedTuple):
    """A helper the change adds (`path`::`name`), the first helper it repeats and how; `more` further owners.

    tags: copy, helper, duplicate, test, added, owner, repeat, named tuple, report, refused, rust, test kit, hint
    """
    path: str
    name: str
    owner: str
    line: int
    owner_name: str
    how: str
    more: int

    @property
    def refused(self):
        """Whether the copy is refused rather than only hinted

        tags: refused, copy, same name, hint, predicate, duplicate helper, refusal, test copy, property, severity, gate, check
        """
        return self.how != SAME_NAME

    def __str__(self):
        head = (f"{self.path}::{self.name} repeats {self.owner}:{self.line} `{self.owner_name}` "
                f"({self.how}{f', and {self.more} more' if self.more else ''})")
        if self.refused:
            return f"test copy (S1/S6): {head}; call it (a helper two test files need moves to the test kit) or name " \
                   "what differs"
        return f"test copy hint: {head}, another signature; call it if it is the same helper"


def in_tests(path):
    """True for a file in a tests/benches/examples folder (fixtures and build output excluded).

    tags: tests, folder, path, benches, examples, directory, predicate, test code, fixtures, skip, detect, classify, file
    """
    dirs = set(path.split("/")[:-1])
    return bool(index_api.TEST_DIRS & dirs) and not index_api.SKIP_DIRS & dirs


def sig_key(rest):
    """The comparable signature of an INDEX line's rest: parameter types and return, names and paths dropped.

    tags: signature, key, normalize, parameter types, return type, index line, comparable, names dropped, paths dropped, regex, function, compare
    """
    return PATH_PREFIX.sub("", PARAM_NAME.sub("", rest.split("  // ", 1)[0])).replace(" ", "")


def item_key(item):
    """sig_key of an index item, read as its INDEX line's rest (index_api.line_of).

    tags: signature, key, index item, sig, return, normalize, comparable, function, helper, compare, index line, item
    """
    return sig_key(item["sig"] + (f" -> {item['ret']}" if item["ret"] else ""))


def callees(toks, a, b):
    """The callee names of the body span toks[a..b] in order: `x(` and `x!(`, paths and arguments dropped.

    tags: callee, call, function, names, tokens, rust, macro, body, span, extract, ordered, calls list
    """
    out = []
    for i in range(a + 1, b):
        k, t, _ = toks[i]
        if k == "ident" and t not in index_api.BODY_STOP and (
                toks[i + 1][1] == "(" or toks[i + 1][1] == "!" and toks[i + 2][1] in "([{"):
            out.append(t + "!" * (toks[i + 1][1] == "!"))
    return tuple(out)


def bodies(path, text):
    """{fn name: Body} of a Rust file's non-test functions; {} for other languages.

    tags: body, rust, function, shape, calls, tokens, normalize, locals, fingerprint, non-test, parse, duplicate, comparable
    """
    if not path.endswith(".rs") or not text:
        return {}
    toks, out = rust_src.tokens(text), {}
    for f in rust_src.functions(toks):
        if f["body"] and not f["test"]:
            a, b = f["body"]
            sig = toks[f["start"]:a]
            local = [t for (k, t, _), n in zip(sig, sig[1:]) if k == "ident" and n[1] == ":" and t != "self"]
            local += [toks[i + 1 + (toks[i + 1][1] == "mut")][1] for i in range(a, b) if toks[i][1] == "let"]
            num = {n: f"${i}" for i, n in enumerate(dict.fromkeys(local))}
            shape = tuple(num.get(t, t) if k == "ident" else t for k, t, _ in toks[a:b + 1])
            calls = callees(toks, a, b)
            out.setdefault(f["name"], Body(shape if len(shape) >= BODY_MIN else None,
                                           calls if len(calls) >= CALLS_MIN and len(set(calls)) >= CALLS_DISTINCT
                                           else None))
    return out


class Tree:
    """Texts of the work tree and of `base`, each file parsed once.

    tags: tree, git, work tree, base, files, text, parse once, cache, helpers, grep, repository, snapshot, class
    """

    def __init__(self, repo, base):
        self.repo, self.base, self._items, self._bodies = repo, base, {}, {}

    def text(self, path, base=False):
        """Read a file's text from the work tree or from the base revision

        tags: text, file, read, git show, base, work tree, content, path, decode, utf-8, revision, load
        """
        if base:
            r = subprocess.run(["git", "show", f"{self.base}:{path}"], cwd=self.repo, capture_output=True)
            return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
        p = os.path.join(self.repo, path)
        return open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""

    def helpers(self, path, base=False):
        """{name: index item} of the file's free functions (index_api's parser: tests and stubs are no items).

        tags: helpers, functions, index, items, file, free functions, parse, cache, stubs, tests excluded, name map, rust
        """
        if (path, base) not in self._items:
            items = index_api.items_of(path, self.text(path, base))
            self._items[path, base] = {i["name"]: i for i in items if i["kind"] == "fn" and not i.get("stub")}
        return self._items[path, base]

    def body(self, path, name):
        """Get a function's comparable body from the work tree, cached per file

        tags: body, function, helper, cache, parse, file, shape, calls, lookup, name, rust, fingerprint
        """
        if path not in self._bodies:
            self._bodies[path] = bodies(path, self.text(path))
        return self._bodies[path].get(name) or Body(None, None)

    def holding(self, words):
        """The work tree's files (tracked or new) holding every word: the only files a body match can be in.

        tags: grep, git grep, files, words, all match, untracked, rust, search, candidates, fixed string, work tree, find
        """
        args = [a for w in sorted(words) for a in ("-e", w)]
        r = subprocess.run(["git", "grep", "-l", "-w", "-F", "--untracked", "--all-match", *args, "--", "*.rs"],
                           cwd=self.repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode > 1:
            raise RuntimeError(f"git grep in {self.repo} failed: {r.stderr.strip()[-300:]}")
        return set(r.stdout.split())


def renamed(repo, base):
    """{new path: old path} of the files the change moves.

    tags: rename, git diff, moved files, base, new path, old path, name status, map, similarity, change, repo, files
    """
    r = subprocess.run(["git", "diff", "--name-status", "-M", "--diff-filter=R", base], cwd=repo, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return {p[2]: p[1] for p in (ln.split("\t") for ln in r.stdout.splitlines()) if len(p) == 3}


def added(tree, changed, test_code):
    """[(path, item)] of the helpers the change adds: in a changed test-code file now, not in that file at base.

    tags: added, helpers, new functions, changed files, test code, base, diff, compare, rename aware, detect, additions, test files
    """
    moved = renamed(tree.repo, tree.base)
    out = []
    for p in sorted(f for f in changed if test_code(f) and os.path.splitext(f)[1] in index_api.EXTS):
        had = tree.helpers(moved.get(p, p), base=True)
        out += [(p, it) for n, it in sorted(tree.helpers(p).items()) if n not in had]
    return out


def owners(tree, new, test_code):
    """[(path, name, sig key)] of the candidate owners: the committed index's test-code fns and the change's own.

    tags: owners, candidates, helpers, test code, index, signature key, functions, committed index, new, collect, duplicate, lookup
    """
    out = {(m["path"], m["label"], sig_key(m["rest"])) for _, m in index_api.index_lines(tree.repo)
           if m["kind"] == "fn" and test_code(m["path"])}
    return sorted(out | {(p, it["name"], item_key(it)) for p, it in new})


def match(tree, path, it, opath, oname, okey):
    """How the helper `it` of `path` repeats the candidate owner, or ''.

    tags: match, helper, duplicate, compare, signature, body, calls, same name, same body, owner, copy detection, shape, how
    """
    name, key = it["name"], item_key(it)
    if name == oname and name not in index_api.COMMON and (okey == key or "_" in name):
        return SAME_SIG if okey == key else SAME_NAME
    mine, theirs = tree.body(path, name), tree.body(opath, oname)
    if mine.shape and mine.shape == theirs.shape:
        return SAME_BODY
    return SAME_CALLS if mine.calls and mine.calls == theirs.calls else ""


def copies(repo, base, changed, kits=()):
    """[Copy] of the helpers the change against `base` adds that another test file or kit already has.
    kits: path prefixes of test kits outside a tests folder (a dev-only crate); in_tests covers the rest.

    tags: copy, duplicate, helper, test file, test kit, added, base, owner, detect, git, rust, repeat, report, change
    """
    tree, test_code = Tree(repo, base), lambda f: in_tests(f) or f.startswith(tuple(kits))
    new = added(tree, changed, test_code)
    if not new:
        return []
    cands, out = owners(tree, new, test_code), []
    for path, it in new:
        b = tree.body(path, it["name"])
        words = {c.rstrip("!") for c in b.calls or ()} or {t for t in b.shape or () if t.isidentifier()}
        near = tree.holding(words) if words else set()
        hits = sorted({(opath, owner["line"], oname, how) for opath, oname, okey in cands
                       if opath != path and (oname == it["name"] or opath in near)
                       and (owner := tree.helpers(opath).get(oname))
                       and (how := match(tree, path, it, opath, oname, okey))},
                      key=lambda h: (h[3] == SAME_NAME, h))
        if hits:
            out.append(Copy(path, it["name"], hits[0][0], hits[0][1], hits[0][2], hits[0][3], len(hits) - 1))
    return out


def problems(repo, base, changed, kits=(), hint=lambda line: print(line, file=sys.stderr)):
    """The refusal lines of copies(); each hint line goes to `hint` (stderr by default) and refuses nothing.

    tags: problems, refusal, copies, hint, report, stderr, lines, duplicate helper, gate, test copy, format, filter
    """
    found = copies(repo, base, changed, kits)
    for c in found:
        if not c.refused:
            hint(str(c))
    return [str(c) for c in found if c.refused]


def main(argv=None):
    """Check changed files for helper copies from the command line

    tags: helper, copies, duplicate, cli, entry point, git diff, base, check, exit code, report, test helper, gate, argparse, lint
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    repo = argv.pop(0) if argv and not argv[0].startswith("--") else "."
    base = argv[argv.index("--base") + 1] if "--base" in argv else "main"
    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", "--diff-filter=AM", base], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode:
        print(f"helper_copies: git diff against {base} failed: {r.stderr.strip()[-300:]}")
        return 2
    out = problems(repo, base, r.stdout.split(), hint=print)
    print("\n".join(out) if out else "HELPER COPIES OK")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
