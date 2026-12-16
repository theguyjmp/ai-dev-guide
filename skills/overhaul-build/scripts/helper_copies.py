"""helper_copies.py: the diff-only owner check for test helpers (STANDARDS S1/S6), run by the rules gates.

A helper (a free function, not a test) that a change ADDS to a test file or a test kit is refused when a helper of
another test file or kit has its compound name (`two_boxes`), its one-word name and its signature, or its signature
and its normalized body (a renamed copy), and the refusal names that owner's path. A one-word name alone (`model`,
`line`) is a homonym, not an owner. Owners come from the committed capability index (index_api.py: spec/index, the one index,
test helpers included) plus the helpers the change adds to its other files, and each is confirmed in the work tree,
so a stale line or an owner the change deletes or moves into the kit is never named. Existing code is not re-judged:
a helper the file already had at base passes. Text similarity is not used: the copies this targets share a name or
a whole short body, which a share-of-the-longer-body measure scores 0. A helper two test files need moves to the kit.

    py -3 helper_copies.py [repo] --base <rev>    print the work tree's problems against base; exit 1 on any
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402
import rust_src  # noqa: E402

BODY_MIN = 12  # tokens: a shorter body is a call or a constant, which two helpers may share without one owning it
PARAM_NAME = re.compile(r"(?<=[(,] )(?:mut )?\w+: |(?<=\()(?:mut )?\w+: ")
PATH_PREFIX = re.compile(r"\b\w+::")


def in_tests(path):
    """True for a file in a tests/benches/examples folder (fixtures and build output excluded)."""
    dirs = set(path.split("/")[:-1])
    return bool(index_api.TEST_DIRS & dirs) and not index_api.SKIP_DIRS & dirs


def sig_key(rest):
    """The comparable signature of an INDEX line's rest: parameter types and return, names and paths dropped."""
    return PATH_PREFIX.sub("", PARAM_NAME.sub("", rest.split("  // ", 1)[0])).replace(" ", "")


def item_key(item):
    """sig_key of an index item, read as its INDEX line's rest (index_api.line_of)."""
    return sig_key(item["sig"] + (f" -> {item['ret']}" if item["ret"] else ""))


def shapes(path, text):
    """{fn name: body tokens} of a Rust file, its own parameter and `let` names numbered; {} for other languages."""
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
            out.setdefault(f["name"], tuple(num.get(t, t) if k == "ident" else t for k, t, _ in toks[a:b + 1]))
    return out


class Tree:
    """Texts of the work tree and of `base`, each file parsed once."""

    def __init__(self, repo, base):
        self.repo, self.base, self._items, self._shapes = repo, base, {}, {}

    def text(self, path, base=False):
        if base:
            r = subprocess.run(["git", "show", f"{self.base}:{path}"], cwd=self.repo, capture_output=True)
            return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
        p = os.path.join(self.repo, path)
        return open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""

    def helpers(self, path, base=False):
        """{name: index item} of the file's free functions (index_api's parser: tests and stubs are no items)."""
        if (path, base) not in self._items:
            items = index_api.items_of(path, self.text(path, base))
            self._items[path, base] = {i["name"]: i for i in items if i["kind"] == "fn" and not i.get("stub")}
        return self._items[path, base]

    def shape(self, path, name):
        if path not in self._shapes:
            self._shapes[path] = shapes(path, self.text(path))
        s = self._shapes[path].get(name)
        return s if s and len(s) >= BODY_MIN else None


def renamed(repo, base):
    """{new path: old path} of the files the change moves."""
    r = subprocess.run(["git", "diff", "--name-status", "-M", "--diff-filter=R", base], cwd=repo, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return {p[2]: p[1] for p in (ln.split("\t") for ln in r.stdout.splitlines()) if len(p) == 3}


def added(tree, changed, test_code):
    """[(path, item)] of the helpers the change adds: in a changed test-code file now, not in that file at base."""
    moved = renamed(tree.repo, tree.base)
    out = []
    for p in sorted(f for f in changed if test_code(f) and os.path.splitext(f)[1] in index_api.EXTS):
        had = tree.helpers(moved.get(p, p), base=True)
        out += [(p, it) for n, it in sorted(tree.helpers(p).items()) if n not in had]
    return out


def owners(tree, new, test_code):
    """[(path, name, sig key)] of the candidate owners: the committed index's test-code fns and the change's own."""
    out = {(m["path"], m["label"], sig_key(m["rest"])) for _, m in index_api.index_lines(tree.repo)
           if m["kind"] == "fn" and test_code(m["path"])}
    return sorted(out | {(p, it["name"], item_key(it)) for p, it in new})


def match(tree, path, it, opath, oname, okey):
    """How the helper `it` of `path` repeats the candidate owner, or ''."""
    name, key = it["name"], item_key(it)
    if name == oname and name not in index_api.COMMON and (okey == key or "_" in name):
        return "same name and signature" if okey == key else "same name"
    if okey == key and (s := tree.shape(path, name)) and s == tree.shape(opath, oname):
        return "same signature and body"
    return ""


def problems(repo, base, changed, kits=()):
    """One refusal line per helper the change against `base` adds that another test file or kit already has.
    kits: path prefixes of test kits outside a tests folder (a dev-only crate); in_tests covers the rest."""
    tree, test_code = Tree(repo, base), lambda f: in_tests(f) or f.startswith(tuple(kits))
    new = added(tree, changed, test_code)
    if not new:
        return []
    cands, out = owners(tree, new, test_code), []
    for path, it in new:
        hits = sorted({(opath, owner["line"], oname, how) for opath, oname, okey in cands if opath != path and
                       (owner := tree.helpers(opath).get(oname)) and (how := match(tree, path, it, opath, oname, okey))})
        if hits:
            opath, line, oname, how = hits[0]
            more = f", and {len(hits) - 1} more" if len(hits) > 1 else ""
            out.append(f"test copy (S1/S6): {path}::{it['name']} repeats {opath}:{line} `{oname}` ({how}{more}); "
                       "call it (a helper two test files need moves to the test kit) or name what differs")
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    repo = argv.pop(0) if argv and not argv[0].startswith("--") else "."
    base = argv[argv.index("--base") + 1] if "--base" in argv else "main"
    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", "--diff-filter=AM", base], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode:
        print(f"helper_copies: git diff against {base} failed: {r.stderr.strip()[-300:]}")
        return 2
    out = problems(repo, base, r.stdout.split())
    print("\n".join(out) if out else "HELPER COPIES OK")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
