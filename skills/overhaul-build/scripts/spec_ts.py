"""spec_ts.py: the one reader of Studio spec files (Playwright acceptance tests, `*.spec.ts`).

Used by plan_validate.py (acceptance lookup, test block, pattern proof) and entry_match.py (`surface(..)` calls).
A spec row's acceptance item is `studio/<pkg>/e2e/<stem>[_<slug>].spec.ts::test_<stem>_<words>`; the test is declared
`test("test_<stem>_<words>", async (...) => { ... });` and its block runs to the matching close of that call. Only
code counts: comments are blanked and string, template and regex literals are masked before any call is found.
"""
import re

PATH_RE = r"studio/(?:teams/[a-z0-9-]+|[a-z0-9-]+)/e2e/[a-z0-9_]+\.spec\.ts"
SPEC_PATH = re.compile(rf"^{PATH_RE}$")
MASK = "\0"  # replaces the contents of a literal, so quotes and brackets inside it never count
REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^") | {""}  # a `/` after one of these starts a regex literal


def is_spec(path):
    """A path under studio/ ending in .spec.ts is a Playwright test; nothing else decides the kind."""
    return path.startswith("studio/") and path.endswith(".spec.ts")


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
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            _blank(out, i + 1, j, MASK)
            i, prev = j + 1, c
        elif c == "`" or (c == "}" and resume and depth == resume[-1] + 1):
            if c == "}":
                resume.pop()
                depth -= 1
            j = i + 1
            while j < n and text[j] != "`" and not text.startswith("${", j):
                j += 2 if text[j] == "\\" else 1
            _blank(out, i + 1, j, MASK)
            if text.startswith("${", j):
                resume.append(depth)
                depth += 1
                i = j + 2
            else:
                i = j + 1
            prev = c
        elif c == "/" and prev in REGEX_AFTER:
            j, in_class = i + 1, False
            while j < n and text[j] != "\n" and (in_class or text[j] != "/"):
                in_class = (text[j] == "[") or (in_class and text[j] != "]")
                j += 2 if text[j] == "\\" else 1
            _blank(out, i + 1, j, MASK)
            i, prev = j + 1, "x"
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
    """The text of the double-quoted literal whose opening quote is at `quote_at`."""
    return text[quote_at + 1:masked.index('"', quote_at + 1)]


def _call_re(fn):
    return re.compile(rf"(?<![\w.$]){fn}\s*\(\s*\"")


def tests(text, masked=None):
    """{test name: (start, end)} of each `test("<name>", ...)` call: start at `test`, end after its closing paren."""
    masked = masked or mask(text)
    return {_literal(text, masked, m.end() - 1): (m.start(), _close(masked, m.start() + m.group(0).index("(")) + 1)
            for m in _call_re("test").finditer(masked)}


def block(text, name):
    """The source of test `name` (its `test(...)` call, with the `//` comment lines just above it); '' if absent."""
    span = tests(text).get(name)
    if not span:
        return ""
    start = text.rfind("\n", 0, span[0]) + 1
    above = text[:start].splitlines(keepends=True)
    while above and above[-1].lstrip().startswith("//"):
        start -= len(above.pop())
    return text[start:span[1]]


def literals(text, name, fn):
    """The first-argument double-quoted literals of each `fn("...")` call in test `name`'s code (comments excluded)."""
    masked = mask(text)
    span = tests(text, masked).get(name)
    if not span:
        return []
    return [_literal(text, masked, m.end() - 1) for m in _call_re(fn).finditer(masked, *span)]
