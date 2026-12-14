"""spec_ts.py: the one reader of Studio spec files (Playwright acceptance tests, `*.spec.ts`).

Used by plan_validate.py (acceptance lookup, test block, pattern proof) and entry_match.py (`surface(..)` calls).
A spec row's acceptance item is `studio/<pkg>/e2e/<stem>[_<slug>].spec.ts::test_<stem>_<words>`; the test is declared
`test("test_<stem>_<words>", async (...) => { ... });` and its block runs to the matching close of that call. Only
code counts: comments are blanked and string, template and regex literals are masked before any call is found.
Reading never raises: an unterminated literal or call is simply not a declaration or a call.
"""
import re

PATH_RE = r"studio/(?:teams/[a-z0-9-]+|[a-z0-9-]+)/e2e/[a-z0-9_]+\.spec\.ts"
MASK = "\0"  # replaces the contents of a literal, so quotes and brackets inside it never count
PREFIX, SUFFIX = "studio/", ".spec.ts"
# a `/` after one of these tokens starts a regex literal, after any other (a name, `)`, `]`, a literal) it divides
REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^") | {"", "return", "typeof", "case", "do", "else", "in", "of", "void", "yield",
                                              "await", "delete", "instanceof", "new"}
WORD = re.compile(r"[\w$]+")


def is_spec(path):
    """A path under studio/ ending in .spec.ts is a Playwright test; nothing else decides the kind."""
    return path.startswith(PREFIX) and path.endswith(SUFFIX)


def path_ere():
    """The same rule as an ERE for `grep -E` (the main guard's hook), so the kind has one owner."""
    return "^" + re.escape(PREFIX) + ".*" + re.escape(SUFFIX) + "$"


def stem(rid):
    """The row id as it is written in spec file and test names: lower case, `.` becomes `_` (RS54.12a -> rs54_12a)."""
    return rid.lower().replace(".", "_")


def name_problem(rid, path, name):
    """What is wrong with a spec row's file or test name against its id ('' = fine)."""
    want = stem(rid)
    file_stem = path.rsplit("/", 1)[-1][: -len(".spec.ts")]
    if file_stem != want and not file_stem.startswith(want + "_"):
        return f"spec file {path} must be named {want}[_<slug>].spec.ts"
    if not re.fullmatch(rf"test_{re.escape(want)}_\w+", name):
        return f"test {name} must be named test_{want}_<words>"
    return ""


def _blank(out, a, b, ch=" "):
    for k in range(a, b):
        if out[k] not in "\r\n":
            out[k] = ch


def _scan(text, i, stop):
    """Index where a literal body starting at `i` ends: at an unescaped `stop` character (or `${` for a template),
    at a newline for a quoted string, or at the end of the text (an unterminated literal runs to there)."""
    n = len(text)
    while i < n and not stop(text, i):
        i += 2 if text[i] == "\\" else 1
    return min(i, n)


def mask(text):
    """`text` with comments blanked and the contents of string, template and regex literals masked, same length."""
    out, n, i = list(text), len(text), 0
    prev, depth, resume = "", 0, []  # resume: brace depth at each open `${` of a template being lexed
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            _blank(out, i, end)
            i = end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            _blank(out, i, end)
            i = end
        elif c in "'\"":
            j = _scan(text, i + 1, lambda t, k: t[k] in (c, "\n"))
            _blank(out, i + 1, j, MASK)
            i, prev = j + 1, c
        elif c == "`" or (c == "}" and resume and depth == resume[-1] + 1):
            if c == "}":
                resume.pop()
                depth -= 1
            j = _scan(text, i + 1, lambda t, k: t[k] == "`" or t.startswith("${", k))
            _blank(out, i + 1, j, MASK)
            if text.startswith("${", j):
                resume.append(depth)
                depth += 1
                i = j + 2
            else:
                i = j + 1
            prev = c
        elif c == "/" and prev in REGEX_AFTER:
            in_class = False

            def end_of_regex(t, k):
                nonlocal in_class
                in_class = t[k] == "[" or (in_class and t[k] != "]")
                return t[k] == "\n" or (t[k] == "/" and not in_class)
            j = _scan(text, i + 1, end_of_regex)
            _blank(out, i + 1, j, MASK)
            i, prev = j + 1, "x"
        elif m := WORD.match(text, i):
            i, prev = m.end(), m.group()
        else:
            depth += (c == "{") - (c == "}")
            if not c.isspace():
                prev = c
            i += 1
    return "".join(out)


def _close(masked, open_at):
    """Index of the `)` matching the `(` at `open_at` in masked text, else the end."""
    depth = 0
    for k in range(open_at, len(masked)):
        depth += (masked[k] == "(") - (masked[k] == ")")
        if depth == 0:
            return k
    return len(masked) - 1


def _literal(text, masked, quote_at):
    """The text of the double-quoted literal whose opening quote is at `quote_at`; None if it is unterminated."""
    end = quote_at + 1
    while end < len(masked) and masked[end] == MASK:
        end += 1
    return text[quote_at + 1:end] if masked[end:end + 1] == '"' else None


def _call_re(fn):
    return re.compile(rf"(?<![\w.$]){fn}\s*\(\s*\"")


def tests(text, masked=None):
    """{test name: (start, end)} of each `test("<name>", ...)` call: start at `test`, end after its closing paren.
    A call whose name literal is unterminated is not a declaration."""
    masked = masked or mask(text)
    found = {}
    for m in _call_re("test").finditer(masked):
        name = _literal(text, masked, m.end() - 1)
        if name is not None:
            found[name] = (m.start(), _close(masked, m.start() + m.group(0).index("(")) + 1)
    return found


def literals(text, name, fn):
    """The first-argument double-quoted literals of each `fn("...")` call in test `name`'s code (comments excluded)."""
    masked = mask(text)
    span = tests(text, masked).get(name)
    if not span:
        return []
    found = (_literal(text, masked, m.end() - 1) for m in _call_re(fn).finditer(masked, *span))
    return [lit for lit in found if lit is not None]
