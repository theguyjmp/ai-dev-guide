"""rust_src.py: a small Rust lexer for the plan checks (entry_match, entry_lint, shape_check, plan_validate).

Best effort, Python standard library only: comments are dropped; string, raw string, byte string and char literals
become one `str` token; lifetimes are not chars. Each token is (kind, text, line) with kind ident, str, num or punct;
`::` is one punct token. Enough to find fn bodies, #[test] attributes, calls and their string arguments.
"""
import re

TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<line>//[^\n]*)
  | (?P<raw>b?r(?P<hashes>\#*)")
  | (?P<str>b?"(?:[^"\\]|\\.)*")
  | (?P<char>b?'(?:[^'\\\n]|\\.[^']*)')
  | (?P<life>'[A-Za-z_]\w*)
  | (?P<ident>[A-Za-z_]\w*)
  | (?P<num>\d[\w.]*)
  | (?P<punct>::|->|=>|\.\.=?|.)
""", re.X | re.S)
CFG_TEST = re.compile(r"cfg\s*\(\s*test\s*\)")  # the cheap pre-check of a file before its lexing
TOKEN_KIND = {"life": "punct", "char": "str"}  # tokens(): a lifetime is punctuation, a char a one-char string
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'"}


def unescape(body):
    """Decode the escape sequences in a Rust string literal body.

    tags: unescape, string literal, escape sequences, unicode, hex escape, regex, rust, decode, line continuation, body, lexer
    """
    return re.sub(r"\\(u\{[0-9a-fA-F]+\}|x[0-9a-fA-F]{2}|\n\s*|.)", lambda m: _esc(m.group(1)), body, flags=re.S)


def _esc(e):
    if e.startswith("u{"):
        return chr(int(e[2:-1], 16))
    if e.startswith("x") and len(e) == 3:
        return chr(int(e[1:], 16))
    return "" if e.startswith("\n") else ESCAPES.get(e, e)


def spans(text):
    """[(kind, text, line, start, end)]: the lexer's tokens with each one's [start, end) in `text`, comments none; kind
    ident, num, punct, life (a lifetime), str (string, raw string, byte string) or char (char, byte char).

    tags: tokenize, lexer, rust, offsets, spans, positions, comments, strings, raw strings, char literals, lifetimes, line numbers
    """
    out, pos, line, n = [], 0, 1, len(text)
    while pos < n:
        if text.startswith("/*", pos):
            depth, i = 0, pos
            while i < n:
                if text.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif text.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                    if not depth:
                        break
                else:
                    i += 1
            line += text.count("\n", pos, i)
            pos = i
            continue
        m = TOKEN.match(text, pos)
        kind = m.lastgroup if m.lastgroup != "hashes" else "raw"
        end = m.end()
        if kind == "raw":
            close = '"' + m.group("hashes")
            stop = text.find(close, end)
            stop = n if stop < 0 else stop
            body, end = text[end:stop], min(n, stop + len(close))
            out.append(("str", body, line, pos, end))
        elif kind == "str":
            body = m.group(kind)
            out.append(("str", unescape(body[body.index('"') + 1:-1]), line, pos, end))
        elif kind == "char":
            out.append(("char", unescape(m.group(kind).split("'", 1)[1][:-1]), line, pos, end))
        elif kind in ("ident", "num", "punct", "life"):
            out.append((kind, m.group(kind), line, pos, end))
        line += text.count("\n", pos, end)
        pos = end
    return out


def tokens(text):
    """[(kind, text, line)]; a string token's text is its value.

    tags: tokenize, lexer, rust, source, comments, strings, line numbers, tokens, punctuation, identifiers, nested comments, scan @@
    """
    return [(TOKEN_KIND.get(k, k), t, ln) for k, t, ln, _, _ in spans(text)]


def string_literals(text):
    """[(line, value)] of the string, raw string and byte string literals: never a char literal or a lifetime
    (`<'s>` and `'s` are code), never a comment.

    tags: string literals, rust, lexer, raw strings, byte strings, char literals skipped, lifetimes skipped, line numbers, values, extract
    """
    return [(ln, v) for k, v, ln, _, _ in spans(text) if k == "str"]


def code_only(text):
    """`text` with its comments and its string, raw string, byte string and char literals blanked to spaces (newlines
    kept, so offsets and line numbers hold): a scan for paths in code never reads a path written in text.

    tags: blank, strip strings, strip comments, code only, rust, lexer, raw strings, char literals, lifetimes kept, offsets, line numbers, imports
    """
    out = [c if c == "\n" else " " for c in text]
    for kind, _, _, a, b in spans(text):
        if kind not in ("str", "char"):
            out[a:b] = text[a:b]
    return "".join(out)


def match_close(toks, i):
    """Index of the bracket closing the one at toks[i] ( ( [ { ), or len(toks).

    tags: bracket matching, closing bracket, parentheses, braces, stack, tokens, index, rust, balance, find end, pair @@
    """
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for j in range(i, len(toks)):
        k, t, _ = toks[j]
        if k != "punct":
            continue
        if t in pairs:
            stack.append(pairs[t])
        elif stack and t == stack[-1]:
            stack.pop()
            if not stack:
                return j
    return len(toks)


def is_test_attr(toks, i):
    """True when toks[i] starts `#[test]` or `#[<path>::test]` (tokio::test and the like).

    tags: test attribute, rust, detect, tokio test, attribute, tokens, predicate, hash bracket, unit test, path attribute @@
    """
    if not (toks[i][1] == "#" and i + 1 < len(toks) and toks[i + 1][1] == "["):
        return False
    j = match_close(toks, i + 1)
    inner = [t for _, t, _ in toks[i + 2:j]]
    return bool(inner) and inner[-1] == "test" and all(t == "::" or re.fullmatch(r"\w+", t) for t in inner)


def item_attrs(toks, i):
    """(`#`, `]`) token spans of the `#[..]`s before the item keyword toks[i] and its bare qualifiers, in order.

    tags: attributes, rust, item, qualifiers, pub async unsafe, token spans, hash bracket, preceding, extract, decorators, parse @@
    """
    out, j = [], i - 1
    while j >= 0 and toks[j][0] == "ident" and toks[j][1] in ("pub", "async", "unsafe", "const", "extern"):
        j -= 1
    while j >= 0 and toks[j][1] == "]":
        depth, a = 0, j
        while a >= 0:
            depth += {"]": 1, "[": -1}.get(toks[a][1], 0) if toks[a][0] == "punct" else 0
            if depth == 0:
                break
            a -= 1
        if a > 0 and toks[a - 1][1] == "#":
            out.append((a - 1, j))
            j = a - 2
        else:
            break
    return out[::-1]


def functions(toks):
    """[{name, line, end_line, body: (start, end) or None, test, attrs: item_attrs, start}] for every `fn` item.

    tags: rust functions, fn items, parse, name, line, body span, test flag, attributes, tokens, end line, extract, scan, index @@
    """
    out = []
    for i, (k, t, ln) in enumerate(toks):
        if not (k == "ident" and t == "fn" and i + 1 < len(toks) and toks[i + 1][0] == "ident"):
            continue
        attrs = item_attrs(toks, i)
        depth, body, m = 0, None, i + 2
        while m < len(toks):
            kk, tt, _ = toks[m]
            if kk == "punct" and tt in "([":
                m = match_close(toks, m) + 1
                continue
            if kk == "punct" and tt == ";":
                break
            if kk == "punct" and tt == "{":
                body = (m, match_close(toks, m))
                break
            m += 1
        end_line = toks[min(body[1], len(toks) - 1)][2] if body else ln
        out.append({"name": toks[i + 1][1], "line": ln, "end_line": end_line, "body": body,
                    "test": any(is_test_attr(toks, a) for a, _ in attrs), "attrs": attrs, "start": i})
    return out


def _cfg_test_items(toks):
    """(i, j) of each `#[cfg(test)]` item: i its `#`, j its first `{` or `;` (len(toks) when it has none)."""
    for i in range(len(toks) - 6):
        if [t for _, t, _ in toks[i:i + 6]] == ["#", "[", "cfg", "(", "test", ")"]:
            j = i + 7
            while j < len(toks) and toks[j][1] != "{" and toks[j][1] != ";":
                j += 1
            yield i, j


def cfg_test_spans(toks):
    """Token spans of `#[cfg(test)] mod x { ... }` blocks (in-crate unit tests).

    tags: cfg test, test module, spans, unit tests, rust, in crate tests, tokens, mod block, find, exclude tests @@
    """
    return [(i, match_close(toks, j)) for i, j in _cfg_test_items(toks) if j < len(toks) and toks[j][1] == "{"]


def cfg_test_mods(toks):
    """Names of the file modules declared `#[cfg(test)] mod x;`: the files cfg_test_spans' blocks live in.

    tags: cfg test, test module, file module, mod declaration, unit tests, rust, tokens, tests rs, find, exclude tests @@
    """
    return [toks[j - 1][1] for i, j in _cfg_test_items(toks)
            if j < len(toks) and toks[j][1] == ";" and toks[j - 2][1] == "mod" and toks[j - 1][0] == "ident"]


CRATE_ROOTS = ("lib.rs", "main.rs")


def module_parents(path):
    """(module name, the files that may declare it) of Rust file `path`: `a/b.rs` and `a/b/mod.rs` are `mod b;` of
    a.rs, a/mod.rs, a/lib.rs or a/main.rs; a crate root has no parent.

    tags: module tree, parent module, mod declaration, file module, mod rs, crate root, rust, path, resolve, declare @@
    """
    d, _, name = path.rpartition("/")
    if name in CRATE_ROOTS:
        return "", []
    stem = name[:-len(".rs")]
    if stem == "mod":
        d, _, stem = d.rpartition("/")
    up = d + "/" if d else ""
    return stem, [x for x in (d + ".rs" if d else "", up + "mod.rs", up + "lib.rs", up + "main.rs") if x and x != path]


def module_ancestors(paths):
    """Every file that may declare a Rust file of `paths`, or declare one of those (module_parents up to the root):
    what cfg_test_files reads besides `paths` to judge them.

    tags: module tree, ancestors, parent module, mod declaration, file module, rust, paths, resolve, read set, walk @@
    """
    out, todo = set(), [p for p in paths if p.endswith(".rs")]
    while todo:
        for q in module_parents(todo.pop())[1]:
            if q not in out:
                out.add(q)
                todo.append(q)
    return out


def cfg_test_files(paths, read):
    """The Rust files of `paths` that compile only in tests: a file module its parent declares `#[cfg(test)] mod x;`,
    and every module file below one. read(path) is the text of a path of `paths`; a parent outside `paths` is not
    read, so its children are not known to be test-only.

    tags: cfg test, test only, file module, unit tests, rust, module tree, tests rs, files, find, exclude tests @@
    """
    paths = {p for p in paths if p.endswith(".rs")}
    mods, memo = {}, {}

    def declared(q):
        if q not in mods:
            text = read(q) or ""
            mods[q] = set(cfg_test_mods(tokens(text))) if CFG_TEST.search(text) else set()
        return mods[q]

    def test_only(p):
        if p not in memo:
            memo[p] = False  # a cycle is no test module
            name, parents = module_parents(p)
            memo[p] = any(q in paths and (name in declared(q) or test_only(q)) for q in parents)
        return memo[p]

    return {p for p in paths if test_only(p)}


def macro_spans(toks, name):
    """Token spans of `name! { ... }` / `name!( ... )` invocations.

    tags: macro, invocation, spans, rust, name bang, tokens, find, brackets, match close, locate, macro call @@
    """
    spans = []
    for i in range(len(toks) - 2):
        if toks[i][1] == name and toks[i + 1][1] == "!" and toks[i + 2][1] in "({[":
            spans.append((i, match_close(toks, i + 2)))
    return spans


def calls(toks, start, end):
    """(path, args, texts) for every call, macro call, array literal and `.arg(..)`/`.args([..])` chain in a span.
    args: each top-level item, a str for a lone string literal, else None (any expression); texts: every string
    literal in the call, `{..}` format holes as \\x01.

    tags: calls, macro calls, array literals, arguments, string literals, format holes, args chain, rust, tokens, extract, command arguments, parse @@
    """
    out, i = [], start
    while i < end:
        k, t, _ = toks[i]
        if k == "punct" and t in "([":
            close = min(match_close(toks, i), end)
            items, cur = [], []
            for j in range(i + 1, close):
                if toks[j][1] == "," and toks[j][0] == "punct" and depth(toks, i + 1, j) == 0:
                    items.append(cur)
                    cur = []
                else:
                    cur.append(toks[j])
            if cur:
                items.append(cur)
            args = [it[0][1] if len(it) == 1 and it[0][0] == "str" else None for it in items]
            texts = [re.sub(r"\{[^{}]*\}", "\x01", tk[1]) for tk in toks[i + 1:close] if tk[0] == "str"]
            out.append((_path_before(toks, i), args, texts))
        i += 1
    return out + _arg_chains(toks, start, end)


def depth(toks, a, b):
    """Net bracket nesting depth across a token range.

    tags: bracket depth, nesting, tokens, count, parens braces, balance, rust, range, net depth, level
    """
    d = 0
    for k, t, _ in toks[a:b]:
        if k == "punct":
            d += 1 if t in "([{" else -1 if t in ")]}" else 0
    return d


def _path_before(toks, i):
    """`a::b::c` written just before toks[i] (a `!` of a macro call is skipped), else ''."""
    j = i - 1
    if j >= 0 and toks[j][1] == "!":
        j -= 1
    parts = []
    while j >= 0 and toks[j][0] == "ident":
        parts.append(toks[j][1])
        if j >= 1 and toks[j - 1][1] == "::":
            j -= 2
        else:
            break
    return "::".join(reversed(parts))


def _arg_chains(toks, start, end):
    """Command-builder chains `.arg("a").arg(x).args(["b", "c"])` as one argument list."""
    out, i = [], start
    while i < end - 2:
        if toks[i][1] == "." and toks[i + 1][1] in ("arg", "args") and toks[i + 2][1] == "(":
            args, texts = [], []
            while i < end - 2 and toks[i][1] == "." and toks[i + 1][1] in ("arg", "args") and toks[i + 2][1] == "(":
                close = min(match_close(toks, i + 2), end)
                inner = toks[i + 3:close]
                if toks[i + 1][1] == "arg":
                    args.append(inner[0][1] if len(inner) == 1 and inner[0][0] == "str" else None)
                else:
                    lst = [x for x in inner if x[1] not in ("&", "[", "]", "vec", "!")]
                    parts = [[]]
                    for x in lst:
                        if x[1] == ",":
                            parts.append([])
                        else:
                            parts[-1].append(x)
                    args += [p[0][1] if len(p) == 1 and p[0][0] == "str" else None for p in parts if p]
                texts += [x[1] for x in inner if x[0] == "str"]
                i = close + 1
            out.append(("", args, texts))
        else:
            i += 1
    return out


def mod_items(toks):
    """[(token index, name, "decl" or "inline")] of every `mod x;` and `mod x { .. }`.

    tags: rust modules, mod declarations, inline, out of line, tokens, parse, names, find, index, mod x @@
    """
    return [(i, toks[i + 1][1], "decl" if toks[i + 2][1] == ";" else "inline") for i in range(len(toks) - 2)
            if toks[i][:2] == ("ident", "mod") and toks[i + 1][0] == "ident" and toks[i + 2][1] in (";", "{")]


def mod_decls(toks):
    """Names of `mod x;` declarations (out-of-line modules).

    tags: rust modules, mod declarations, out of line, names, parse, tokens, files, list, mod x semicolon, submodule @@
    """
    return [n for _, n, k in mod_items(toks) if k == "decl"]


def crate_uses(toks):
    """First path segments a `use crate::` names, in order, once each: `use crate::entry;`,
    `use crate::entry::run;` and `use crate::{entry, fixtures::load};` name entry (and fixtures).

    tags: use crate, rust, imports, first path segment, tokens, dependencies, modules, parse, use tree, ordered unique, extract @@
    """
    out = {}
    for i in range(len(toks) - 3):
        if not (toks[i][:2] == ("ident", "use") and toks[i + 1][:2] == ("ident", "crate") and toks[i + 2][1] == "::"):
            continue
        if toks[i + 3][0] == "ident":
            out[toks[i + 3][1]] = None
        elif toks[i + 3][1] == "{":
            depth = 0
            for k in range(i + 3, len(toks)):
                kind, text = toks[k][:2]
                if text == "{":
                    depth += 1
                elif text == "}":
                    depth -= 1
                    if not depth:
                        break
                elif depth == 1 and kind == "ident" and toks[k - 1][1] in ("{", ","):
                    out[text] = None
    return list(out)
