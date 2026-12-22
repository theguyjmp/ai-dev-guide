"""entry_match.py: each function's acceptance tests must invoke the exact entry its FUNCTIONS row names.

Used by plan_validate.py. An entry is `cli: <prog> <words>` or `http: <METHOD> <route>` (the `cli:`/`http:` prefix
may be left out), `lib: <crate>::<path>`, or `ui:`/`gui:` or a declared kind's prefix (not checked here). A prefix is
a leading lower-case name and one `:`, case-folded (parse_entry); one no kind knows is refused (anchors.KindError).
`name::` is no prefix but a Rust path: a prefix-less `crate::path` entry reads as a prefix-less entry.
Grammar of the words: a literal word or flag, `<name>` or an all-caps `NAME` (one argument), `[...]` (optional),
`...` after an item (repeat it). A trailing `(...)` note is ignored.

CLI: some call in the named tests must have positional string arguments (from the first string literal on) that
match the grammar, with or without the program name. A non-literal argument matches one placeholder or word.
HTTP: some call must hold a string matching the route (`<id>` matches one path segment; a `?query` may follow) and,
for a method other than GET, the method as a string literal.
Rust acceptance tests (`tests/acceptance/<f>.rs::<fn>`, read by rust_src.py, best effort): a call is any call, macro
call or array literal in the named `fn`s, and a `.arg(..)`/`.args([..])` chain counts as one argument list, so
`run_cli(&dir, &["cart", "add", "MUG1", "2"])` and `Command::new(bin).arg("cart").arg("add")` both match. A CLI row's
test file, or a `mod x;` helper beside it, must also run the built binary: `env!("CARGO_BIN_EXE_<bin>")` (or
assert_cmd's `cargo_bin(`). A test file that is a module of a group target (rust_tests.py) reaches its helper through
`use crate::x;` instead, which counts only when its own group root declares `mod x;`. Library entry `lib: <crate>::<path>::<fn>` (Rust only): some call's path must be a
suffix of it by whole `::` segments, and a call shorter than the full path needs a `use` of the crate in the file.
"""
import ast
import functools
import re
from collections import defaultdict
from dataclasses import dataclass, field

import anchors  # beside this script: the one test lister and the one split of a test item
import rust_src  # beside this script
import rust_tests  # beside this script: which group root builds a grouped test file

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
ANY = object()  # a call argument that is not a string literal
NAME = re.compile(r"[A-Z][A-Z0-9_]*")  # an all-caps grammar token: one argument
ROUTE_HOLE = re.compile(r"(<[^>]*>|\{[^}]*\})")  # a route placeholder: `<id>` or `{id}`
HOST = re.compile(r"^[a-z]+://[^/]*")  # a URL's scheme and host, cut before a route is matched


# an entry's leading prefix token, case-folded; `name::` starts a Rust path (`crate::path`), never a prefix
PREFIX = re.compile(rf"({anchors.PREFIX.pattern})\s*:(?!:)", re.IGNORECASE)


@dataclass(frozen=True)
class Entry:
    """An entry cell parsed: `prefix` its leading token, case-folded (a prefix-less entry's is `http` when it starts
    with an HTTP method, else `cli`, and `implied` is True); `words` the text after it, a trailing `(...)` note and
    the cell's backticks dropped.

    tags: entry, cell, parsed, prefix, words, implied, http, cli, functions table, dataclass, record, token
    """
    prefix: str
    words: str
    implied: bool = False


def parse_entry(cell: str, kinds=anchors.BUILTIN) -> Entry:
    """The one entry parser: every reader of an entry's prefix calls it. anchors.KindError for a prefix that no kind
    of `kinds` knows (anchors.known_prefixes): never read as a word of a prefix-less entry.

    tags: parse, entry, cell, prefix, kind, http method, cli, lib, functions table, known prefixes, error, regex, case fold, implied
    """
    text = re.sub(r"\([^)]*\)\s*$", "", cell.strip().strip("`")).strip()
    if m := PREFIX.match(text):
        prefix, known = m.group(1).lower(), anchors.known_prefixes(kinds)
        if prefix not in known:
            raise anchors.KindError(f"entry `{text}`", f"entry prefix {prefix!r} names no test kind (known: "
                                    f"{', '.join(sorted(known))}); a Rust path is prefix-less `crate::path`")
        return Entry(prefix, text[m.end():].strip())
    first = text.split(None, 1)[0] if text else ""
    return Entry("http" if first.upper() in HTTP_METHODS else "cli", text, implied=True)


def tokens(entry):
    """(kind, tokens) of an entry cell; kind is cli, http, lib or '' (not checkable); KindError as parse_entry.

    tags: tokens, entry, cell, kind, cli, http, lib, split, regex, words, checkable, parse, verb prefix, arguments
    """
    e = parse_entry(entry)
    return (e.prefix if e.prefix in anchors.VERB_PREFIXES else ""), re.findall(r"\[|\]|<[^>]*>|[^\s\[\]]+", e.words)


def is_word(tok):
    """A CLI grammar token that matches one literal argument: not `[`, `]`, `...`, `<name>` or an all-caps NAME.

    tags: grammar, token, literal, word, cli, placeholder, optional, repeat, classify, argument, entry, predicate
    """
    return tok not in ("[", "]", "...") and not tok.startswith("<") and not NAME.fullmatch(tok)


def lead_words(parts):
    """The literal arguments every call matching the CLI grammar `parts` starts with, one per argument: its leading
    words up to the first other token (a word repeated by `...` is the last, its next argument may repeat it).

    tags: grammar, leading words, literal, prefix, cli, index key, arguments, stream, entry, repeat, candidates, match
    """
    out = []
    for n, tok in enumerate(parts):
        if not is_word(tok) or "\0" in tok or "\x01" in tok:  # a NUL or the wildcard byte spans stream items
            break
        out.append(tok)
        if parts[n + 1:n + 2] == ["..."]:
            break
    return tuple(out)


def grammar_regex(parts):
    """A regex over a token stream (each argument followed by NUL) for the CLI grammar. Compiled once per grammar:
    a plan asks for the same few hundred entries once per row that can reach them (EntryIndex).

    tags: regex, grammar, cli, token stream, compile, cache, arguments, match, entries, performance, memoize, pattern
    """
    return _grammar_regex(tuple(parts))


@functools.lru_cache(maxsize=None)
def _grammar_regex(parts):
    out = []
    for tok in parts:
        if tok == "[":
            out.append("(?:")
        elif tok == "]":
            out.append(")?")
        elif tok == "...":
            if out:
                out[-1] = ")*" if out[-1] == ")?" else f"(?:{out[-1]})+"
        elif not is_word(tok):
            out.append("(?:[^\0]*)\0")
        else:
            out.append(f"(?:{re.escape(tok)}|\x01)\0")
    return re.compile("".join(out))


def call_args(node):
    """Positional arguments of a call from its first string literal on: str for a literal, ANY otherwise.

    tags: call, arguments, positional, string literal, ast, rust call, wildcard, extract, test call, first literal, starred, any
    """
    if isinstance(node, tuple):  # a Rust call: (path, args, texts), None for a non-literal argument
        args = node[1]
    else:
        if any(isinstance(a, ast.Starred) for a in node.args):
            return None
        args = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args]
    first = next((n for n, a in enumerate(args) if a is not None), len(args))
    return [a if a is not None else ANY for a in args[first:]]


def stream(args):
    """Join call arguments into one NUL-separated token stream string

    tags: stream, join, arguments, nul, separator, string, encode, wildcard, call, cli grammar, serialize
    """
    return "".join(("\x01" if a is ANY else a.replace("\0", "")) + "\0" for a in args)


def test_calls(tree, names):
    """Every call inside the named test functions."""
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name in names:
            yield from (n for n in ast.walk(fn) if isinstance(n, ast.Call))


STARRED_HINT = ("; a call passes `*args`, which the check cannot read: write the entry words as literal arguments "
                "in the test function")
NO_WORDS_HINT = "; no call in the test function passes the entry's words as literal arguments"
HELPER_HINT = (" (a helper call hides them): call the CLI door with the entry words as literals in the test function "
               "itself")


def cli_ok(calls, parts):
    """Check that some test call runs the CLI entry; on a miss, say why: the nearest call it runs, else a `*args`
    call (unreadable), else no call passing the entry's words (hidden in a helper when no call has a literal).

    tags: cli, entry, match, calls, grammar, regex, verify, acceptance test, arguments, invoke, hint, subcommand, check, full match, starred, helper, why
    """
    full, short = grammar_regex(parts), grammar_regex(parts[1:]) if len(parts) > 1 else None
    seen, starred = [], False
    for call in calls:
        args = call_args(call)
        starred = starred or args is None
        if not args:
            continue
        s = stream(args)
        if full.fullmatch(s) or (short and short.fullmatch(s)):
            return True, ""
        heads = {parts[0]} | ({parts[1]} if len(parts) > 1 else set())
        if args[0] in heads and not seen:
            seen.append(" ".join("<expr>" if a is ANY else a for a in args))
    if seen:
        return False, f"; it runs `{seen[0]}`"
    if starred:
        return False, STARRED_HINT
    return False, NO_WORDS_HINT + ("" if any(call_args(c) for c in calls) else HELPER_HINT)


def route_regex(route):
    """Compile an HTTP route with placeholders into a regex

    tags: route, regex, http, path, url, placeholder, compile, template, query string, segment, match, escape
    """
    body = "".join("[^/?]+" if p.startswith("<") or p.startswith("{") else re.escape(p)
                   for p in ROUTE_HOLE.split(route))
    return re.compile(body + r"(?:\?.*)?")


def strings(call):
    """String literals and f-string patterns among a call's arguments, as regex-ready text and literals.

    tags: strings, literals, call, arguments, f-string, ast, keywords, regex ready, extract, rust, wildcard, text
    """
    if isinstance(call, tuple):
        return list(call[2])
    out = []
    for a in [*call.args, *(k.value for k in call.keywords)]:
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            out.append(a.value)
        elif isinstance(a, ast.JoinedStr):
            out.append("".join(v.value if isinstance(v, ast.Constant) else "\x01" for v in a.values))
    return out


def http_ok(calls, parts):
    """Check that some test call requests the HTTP entry route and method

    tags: http, entry, match, route, method, calls, verify, acceptance test, url, get, check, regex, request
    """
    method = parts[0].upper() if parts and parts[0].upper() in HTTP_METHODS else "GET"
    route = next((p for p in parts if p.startswith("/")), None)
    if not route:
        return True, ""
    rx = route_regex(route)
    for call in calls:
        texts = strings(call)
        hit = any(rx.fullmatch(t.replace("\x01", "x")) or rx.fullmatch(HOST.sub("", t))
                  for t in texts)
        if hit and (method == "GET" or any(t.upper() == method for t in texts)):
            return True, ""
    return False, ""


def lib_ok(calls, parts, uses=()):
    """A Rust call whose path is a whole-segment suffix of the `lib:` entry path; a partial path needs a `use` of
    the entry's crate (uses: the crate names the test files `use`).

    tags: lib, rust, entry, path, suffix, segment, call, use, crate, match, verify, acceptance test, library
    """
    want = parts[0].replace("-", "_").split("::") if parts else []
    for call in calls:
        if not isinstance(call, tuple) or not call[0]:
            continue
        have = call[0].split("::")
        if len(have) <= len(want) and want[-len(have):] == have and (len(have) == len(want) or want[0] in uses):
            return True, ""
    return False, ""


def matches(kind, calls, parts, uses=()):
    """Dispatch an entry check to the cli, http or lib matcher

    tags: match, entry, kind, dispatch, cli, http, lib, calls, verify, acceptance test, check, router, parts
    """
    if kind == "lib":
        return lib_ok(calls, parts, uses)
    return (cli_ok if kind == "cli" else http_ok)(calls, parts)


def rust_uses(toks):
    """Crate names `use`d at the top of a path (`use shop_core::cart;` -> shop_core).

    tags: rust, use, crate, names, tokens, extract, imports, top of path, ident, collect, set, statement
    """
    return {toks[i + 1][1] for i in range(len(toks) - 1) if toks[i][1] == "use" and toks[i + 1][0] == "ident"}


def read_calls(repo, r):
    """(every call inside a row's acceptance tests, crates the Rust files `use`, [(path, tokens, text)] of each Rust
    test file read).

    tags: read, calls, acceptance test, row, rust, python, parse, ast, test functions, crates, use, tokens, files, collect
    """
    calls, uses, rust_files = [], set(), []
    names = {name for _, name in r.get("tests") or []}
    items = {item for item, _ in r.get("tests") or []}
    for path in sorted({anchors.test_file(item) for item in items}):
        try:
            text = (repo / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if path.endswith(".rs"):
            toks = rust_src.tokens(text)
            spans = {f.span for f in anchors.test_fns(path, text, anchors.dir_reader(repo)) if f.id in items}  # the listed tests, by id
            for f in rust_src.functions(toks):
                if f["test"] and (f["line"], f["end_line"]) in spans and f["body"]:
                    calls += rust_src.calls(toks, *f["body"])
            uses |= rust_uses(toks)
            rust_files.append((path, toks, text))
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        calls += list(test_calls(tree, names))
    return calls, uses, rust_files


def helper_files(repo, rel, toks, table):
    """The helper module files the Rust test file `rel` (its tokens `toks`) reaches: a `mod x;` it declares (x.rs or
    x/mod.rs beside it), and, when it is a module of a group target (rust_tests `table`), each `use crate::x` that its
    own group root declares as `mod x;` (beside the root). A `use crate::x` the root does not declare reaches nothing.

    tags: rust, helper, module, mod declaration, test file, group root, use crate, file, mod.rs, resolve, reach, target
    """
    found = [((repo / rel).parent, m) for m in rust_src.mod_decls(toks)]
    root = rust_tests.root_of(table, rel)
    if root:
        try:
            declared = set(rust_src.mod_decls(rust_src.tokens((repo / root).read_text(encoding="utf-8", errors="replace"))))
        except OSError:
            declared = set()
        found += [((repo / root).parent, m) for m in rust_src.crate_uses(toks) if m in declared]
    return [p for here, m in found for p in (here / f"{m}.rs", here / m / "mod.rs") if p.is_file()]


def binary_texts(repo, rust_files, table):
    """The text of each Rust test file and of every helper module it reaches (helper_files).

    tags: rust, test file, helper module, text, read, binary, collect, reach, source, group target, files, content
    """
    out = []
    for rel, toks, text in rust_files:
        out.append(text)
        out += [p.read_text(encoding="utf-8", errors="replace") for p in helper_files(repo, rel, toks, table)]
    return out


RUNS_BINARY = re.compile(r"CARGO_BIN_EXE_|cargo_bin\s*\(")


def entry_problems(repo, rows, flabel):
    """Rows whose acceptance tests never invoke the row's entry, as plan_validate problem lines.

    tags: entry, acceptance, problems, rows, verify, invoke, plan validate, binary, cli, report, never invokes, rust, check, functions table
    """
    problems = []
    table = rust_tests.targets(repo)  # once per plan: every grouped test file's group root
    for r in rows:
        kind, parts = tokens(r.get("entry", ""))
        if not kind or not parts or not r.get("tests"):
            continue
        calls, uses, rust_files = read_calls(repo, r)
        if kind == "lib" and not rust_files:
            continue  # a library entry is checked in Rust tests only
        where = f"{flabel}:{r.get('line', '?')}: {r.get('id', '?')}"
        ok, hint = matches(kind, calls, parts, uses)
        if not ok:
            problems.append(f"{where} acceptance never invokes its entry "
                            f"`{r['entry'].strip().strip('`')}`{hint}: drive the exact entry, or fix the row")
        if kind == "cli" and rust_files and not any(RUNS_BINARY.search(t) for t in binary_texts(repo, rust_files, table)):
            problems.append(f"{where} acceptance does not run the built binary: drive the CLI through "
                            'env!("CARGO_BIN_EXE_<bin>") in the test file or its `mod` helper (in a group target: '
                            "a `use crate::<helper>;` its group root declares as `mod <helper>;`)")
    return problems


def row_calls(repo, r):
    """Every call inside a row's acceptance tests.

    tags: row, calls, acceptance test, collect, read, every call, test file, entry, wrapper, python, rust, tests
    """
    return read_calls(repo, r)[0]


@dataclass
class _Node:
    """A word trie node of EntryIndex: the entries whose leading words end here, the next word's nodes."""
    ends: list = field(default_factory=list)
    next: dict = field(default_factory=dict)


class EntryIndex:
    """The entries a row's test calls can match at all, so `matches` runs only on those (not every row x entry): a
    CLI entry by its leading words (lead_words, with and without the program name) in a word trie, an http entry by
    its route's literal head before the first placeholder, a lib entry by its path's last segment. Each key is a
    necessary condition of its matcher, so `matches` stays the one judge and a pruned entry is one it refuses; an
    entry no key covers (no leading word, no route) is a candidate of every row. A new kind adds its key here.

    tags: index, entries, candidates, cross call, trie, cli, http, lib, route, prefix, performance, prune, matches
    """

    def __init__(self, entries):
        """entries: [(kind, parts)], an entry's position its id; an entry with no kind or no parts is never a candidate."""
        self.always, self.cli, self.lib, self.http = set(), _Node(), defaultdict(list), defaultdict(list)
        for n, (kind, parts) in enumerate(entries):
            if not kind or not parts:
                continue
            if kind == "lib":
                self.lib[parts[0].replace("-", "_").split("::")[-1]].append(n)
            elif kind == "cli":
                for words in [lead_words(parts)] + ([lead_words(parts[1:])] if len(parts) > 1 else []):
                    node = self.cli
                    for w in words:
                        node = node.next.setdefault(w, _Node())
                    node.ends.append(n)
            elif route := next((p for p in parts if p.startswith("/")), None):
                self.http[ROUTE_HOLE.split(route)[0]].append(n)
            else:
                self.always.add(n)  # http_ok passes an entry with no route
        self.always.update(self.cli.ends)
        self.longest = max(map(len, self.http), default=0)

    def candidates(self, calls):
        """The positions of the entries some call in `calls` may match; every other entry `matches` refuses.

        tags: candidates, calls, entries, cross call, index lookup, trie walk, route prefix, lib path, prune, set
        """
        out = set(self.always)
        for call in calls:
            out |= self._cli(call_args(call)) | self._http(strings(call))
            if isinstance(call, tuple) and call[0]:
                out.update(self.lib.get(call[0].split("::")[-1], ()))
        return out

    def _cli(self, args):
        """Entries whose leading words the call's arguments start with; a non-literal argument may be any word."""
        out, nodes = set(), [self.cli] if args else []
        for a in args or ():
            word = "\x01" if a is ANY else a.replace("\0", "")
            nodes = [c for node in nodes
                     for c in (node.next.values() if word == "\x01" else [node.next.get(word)]) if c]
            for node in nodes:
                out.update(node.ends)
            if not nodes:
                break
        return out

    def _http(self, texts):
        """Entries whose route head starts a call string, as http_ok reads it (placeholder bytes as x, or no host)."""
        out = set()
        for t in texts:
            for form in {t.replace("\x01", "x"), HOST.sub("", t)}:
                for i in range(min(len(form), self.longest) + 1):
                    out.update(self.http.get(form[:i], ()))
        return out


def cross_problems(repo, rows, flabel, waits_on):
    """Rows whose acceptance tests drive another row's entry without waiting on that row's behaviour: the builder
    cannot make such a test green inside its own paths (trial 8: F02's test ran F05's `stock price`).
    waits_on(id) is the set of rows whose real behaviour the row's build waits for, transitively.

    tags: cross call, entry, row, acceptance, waits on, dependency, behaviour, problems, plan validate, other row, transitive, owner, creator, fix
    """
    problems = []
    entries = [(r.get("id", "?"), *tokens(r.get("entry", ""))) for r in rows]
    owners = {}  # one entry may be several rows' (a verb a later row extends), in plan order: the first creates it
    for oid, _, parts in entries:
        owners.setdefault(tuple(parts or ()), []).append(oid)
    proven = {r.get("id") for r in rows if r.get("st") == "proven"}
    index = EntryIndex([(kind, parts) for _, kind, parts in entries])
    for r in rows:
        calls, uses, _ = read_calls(repo, r)
        if not calls:
            continue
        mine, before, own = r.get("id", "?"), waits_on(r.get("id", "?")), tokens(r.get("entry", ""))[1]
        seen = set()  # one line per entry: the fix is the same for every owner of it
        for oid, kind, parts in (entries[n] for n in sorted(index.candidates(calls))):  # in plan order
            if oid == mine or oid in before or not kind or not parts or parts == own or tuple(parts) in seen:
                continue  # same entry as the row's own: not a cross call
            created = {owners[tuple(parts)][0]} | (proven & set(owners[tuple(parts)]))
            if created & before:  # the entry's creator (or a proven owner) is waited on (the project, 12-08:
                continue  # R4527c waited on R4515d's variable.measured and was refused for R4517f, which extends it).
                # Waiting only on a later extender is no proof the verb exists (the project, 12-12: R4512c, R4520b)
            ok, _ = matches(kind, calls, parts, uses)
            if ok:
                seen.add(tuple(parts))
                fix = owners[tuple(parts)][0]
                problems.append(f"{flabel}:{r.get('line', '?')}: {mine} acceptance drives {oid}'s entry "
                                f"`{' '.join(parts)}` but {mine} does not wait on the row that creates it: add "
                                f"{fix} to deps with needs {fix}:behaviour, or set the state up another way")
    return problems

