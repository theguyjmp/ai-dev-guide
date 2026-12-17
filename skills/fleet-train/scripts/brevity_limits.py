"""brevity_check.py's limits model: limits, caps, measures, verdicts, and a host's `Project`."""
from __future__ import annotations

import ast, io, json, re, tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

BUDGET = "brevity_budget.json"
DATED = re.compile(r"\b20\d\d-\d\d-\d\d\b")
DATED_LINE = re.compile(r"^\s*(?:[-*]\s*)?(?:20\d\d-\d\d-\d\d|\d\d:\d\d(?::\d\d)?Z)")
READ_WHOLE = re.compile(r"\b[Rr]ead(?: first:| whole)? ([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)\b")
RULE_LINE = re.compile(r"^\s*\d+\.\s+(.+)$", re.M)
TAG = re.compile(r"\(enforced:[^)]*\)")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n\s*\n")
CODE_SPAN = re.compile(r"`[^`\n]*`")
LIST_ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(.*)$")
NOT_RULE = re.compile(r"(?ms)\A---\n.*?\n---\n|^\s*```.*?^\s*```|^#.*?$|^\s*\|.*?$")
CASE = re.compile(r'\bcheck\(\s*f?"([^"]+)"')
COPY_GLOBS = ("*-next.py", "*.bak*", "state/*.py", "state/*.bak*")
RULE_MIN_WORDS = 4  # a shorter rule is a phrase, too common to call a restatement
NO_ALLOWANCE = ("rule_words", "restated", "read_whole_lines", "read_whole_words", "parse_errors")  # today's rules, files, parse
TOTALS = {"events_max_bytes": 5_000_000, "live_notes_words": 60000}
FIXED = ("rules_file", "events_file", "session_docs")  # a change is a loosening
EVENTS = "state/events.jsonl"
CODE = {"comment_share": 0.2, "dated_comments": 0, "parse_errors": 0}
DEFAULT_CAPS = [
    {"glob": "STATE.md", "words": 800, "lines": 60, "line_chars": 200, "dated_lines": 0},
    {"glob": "notes/briefs/*.md", "words": 700, "restated": 0, "read_whole_lines": 300, "read_whole_words": 3000},
    {"glob": "notes/handbacks/*.md", "words": 400, "first_line_words": 30},
    {"glob": "notes/rulings/*.md", "words": 400},
    {"glob": "notes/RUNBOOK.md", "section_words": 400},
    {"glob": "**/*.py", **CODE},
]
LEGACY = {"brief_words": ("notes/briefs/*.md", "words"), "handback_words": ("notes/handbacks/*.md", "words"),
          "handback_first_line_words": ("notes/handbacks/*.md", "first_line_words"),
          "ruling_words": ("notes/rulings/*.md", "words"), "runbook_heading_words": ("notes/RUNBOOK.md", "section_words"),
          "read_whole_max_lines": ("notes/briefs/*.md", "read_whole_lines"),
          "read_whole_max_words": ("notes/briefs/*.md", "read_whole_words"), "comment_share_max": ("**/*.py", "comment_share")}


@dataclass
class Ctx:
    root: Path = Path(".")
    rules: list[str] = field(default_factory=list)
    refs: tuple = ()
    rules_file: str = "RULES.md"


@dataclass(frozen=True)
class Root:
    """A covered folder; a named one keys files `name:path` and takes caps whose `root` is its name."""
    name: str
    folder: Path
    limits: bool = True  # holds its own limits file
    tracked: bool = False  # git-tracked files only
    session: bool = True  # sessions here get the rules
    elsewhere: tuple = ()  # other checkouts of it

    def key(self, rel: str) -> str:
        return f"{self.name}:{rel}" if self.name else rel


@dataclass(frozen=True)
class Guard:
    """A push changing `files` passes the base's `test` (run from stdin, BREVITY_TREE set)."""
    test: str
    files: tuple = ()


@dataclass(frozen=True)
class Project:
    """The settings: `home` holds the limits and rules; defaults are one unnamed folder."""
    home: Path
    roots: tuple = ()
    also: tuple = ()  # folders "read X" may name
    frozen: tuple = ()  # never hand-edited
    kept_cases: tuple = ()  # tests whose cases stay
    guard: Guard | None = None
    copy_globs: tuple = COPY_GLOBS
    defaults: dict = field(default_factory=lambda: dict(TOTALS))
    finder: Callable | None = None  # path -> (Root, rel)

    def covered(self) -> tuple:
        return self.roots or (Root("", self.home),)

    def root(self, name: str) -> Root | None:
        return next((r for r in self.covered() if r.name == name), None)

    def split(self, key: str) -> tuple[Root | None, str]:
        name, rel = key.split(":", 1) if self.roots and ":" in key else ("", key)
        return self.root(name), rel


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def strict_json(text: str) -> dict:
    """JSON with no NaN or Infinity, which no comparison can judge."""
    def refuse(name: str) -> None:
        raise ValueError(f"{name} in a limits file")
    return json.loads(text, parse_constant=refuse)


def legacy_caps(own: dict) -> list[dict]:
    """The caps of an old flat file (no `caps`): the defaults edited by its folder keys."""
    caps = [dict(c) for c in DEFAULT_CAPS]
    st = own.get("state", {})
    edits = [LEGACY[k] + (v,) for k, v in own.items() if k in LEGACY]
    edits += [(st.get("file", "STATE.md"), m, st[k]) for k, m in
              (("max_words", "words"), ("max_lines", "lines"), ("max_line_chars", "line_chars")) if k in st]
    for glob, m, v in edits:
        entry = next((c for c in caps if c["glob"] == glob), None)
        if entry is None:
            caps.append(entry := {"glob": glob})
        entry[m] = v
    return caps


def resolve(own: dict, defaults: dict | None = None) -> dict:
    """A limits file over the defaults (old flat files converted); a host's own keys kept."""
    ratchet = {k: dict(v) for k, v in own.get("ratchet", {}).items()}
    for name, rec in own.get("code_ratchet", {}).items():
        ratchet[name] = {"comment_share": rec.get("share", 0), "dated_comments": rec.get("dated", 0)}
    kept = {k: v for k, v in own.items() if k not in LEGACY and k not in ("state", "code_ratchet")}
    return {**kept, "rules_file": own.get("rules_file", "RULES.md"), "events_file": own.get("events_file", EVENTS),
            "exclude": own.get("exclude", []), "no_hand_writes": own.get("no_hand_writes", []),
            "closed": own.get("closed", []), "caps": own["caps"] if "caps" in own else legacy_caps(own),
            "ratchet": ratchet, **{k: own.get(k, d) for k, d in (TOTALS if defaults is None else defaults).items()}}


def load_budget(root: Path, defaults: dict | None = None) -> dict:
    p = root / BUDGET
    return resolve(strict_json(read(p)) if p.is_file() else {}, defaults)


def norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def rules_of(text: str) -> list[str]:
    """The numbered rules long enough to recognise elsewhere, normalized."""
    return [r for r in (norm(TAG.sub("", m)) for m in RULE_LINE.findall(text)) if len(r.split()) >= RULE_MIN_WORDS]


def rule_parts(text: str) -> tuple[list[str], list[str]]:
    """(list items, prose sentences); tags, headings, tables, code dropped."""
    items, prose, open_ = [], [], False
    for line in NOT_RULE.sub("", TAG.sub("", text.replace("\r\n", "\n"))).splitlines():
        m = LIST_ITEM.match(line)
        cont = open_ and line.startswith("  ") and bool(line.strip())
        if m:
            items.append(m.group(1))
        elif cont:
            items[-1] += " " + line.strip()
        else:
            prose.append(line)
        open_ = bool(m) or cont
    return items, [x for x in SENTENCE_END.split("\n".join(prose)) if x.strip()]


def rule_words(text: str) -> int:
    """The most words in one rule (a list item or a prose sentence; inline code is one word)."""
    items, sentences = rule_parts(text)
    return max((len(CODE_SPAN.sub("code", x).split()) for x in items + sentences), default=0)


def glob_re(glob: str) -> re.Pattern:
    """`**/` spans folders, `*` and `?` stay within one; case is ignored (Windows paths)."""
    parts = re.split(r"(\*\*/|\*|\?)", glob)
    tr = {"**/": "(?:.*/)?", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(tr.get(p, re.escape(p)) for p in parts) + r"\Z", re.IGNORECASE)


def matches(b: dict, kind: str, key: str) -> bool:
    """A key in exclude, no_hand_writes or closed."""
    return any(glob_re(x).match(key) for x in b.get(kind, []))


def caps_for(b: dict, rel: str, root: str = "") -> dict:
    """The lowest cap per measure of `root`'s entries for a file; the rules file has no `restated` cap."""
    if matches(b, "exclude", f"{root}:{rel}" if root else rel):
        return {}
    out: dict = {}
    for c in b["caps"]:
        if c.get("root", "") == root and glob_re(c["glob"]).match(rel):
            for m, v in c.items():
                if m not in ("root", "glob") and not (m == "restated" and rel == b["rules_file"]):
                    out[m] = min(v, out.get(m, v))
    return out


def fn_lines(tree: ast.AST) -> dict:
    """{`fn:<qualified name>`: lines}; a name defined twice keeps its longest."""
    out: dict = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for ch in ast.iter_child_nodes(node):
            named = isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                k = f"fn:{prefix}{ch.name}"
                out[k] = max(out.get(k, 0), ch.end_lineno - ch.lineno + 1)
            walk(ch, f"{prefix}{ch.name}." if named else prefix)

    walk(tree, "")
    return out


def comment_stats(src: str, tree: ast.AST) -> tuple[float, int]:
    """(comment and docstring share of words, their dated lines)."""
    comment_words, dated = 0, 0
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            comment_words += len(tok.string.lstrip("#").split())
            dated += bool(DATED.search(tok.string))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False) or ""
            comment_words += len(doc.split())
            dated += sum(bool(DATED.search(x)) for x in doc.splitlines())
    total = len(src.split())
    return (round(comment_words / total, 3) if total else 0.0), dated


def section_words(text: str) -> int:
    return max((len(s.split()) for s in re.split(r"^## ", text, flags=re.M)[1:]), default=0)


def restated(text: str, ctx: Ctx) -> int:
    """Rules this doc states verbatim (a pointer names the rule's number, never its words)."""
    body = f" {norm(text)} "
    return sum(f" {r} " in body for r in ctx.rules)


def read_whole(text: str, ctx: Ctx) -> list[str]:
    found = (next((d / r for d in ctx.refs if (d / r).is_file()), None) for r in READ_WHOLE.findall(text))
    return [read(p) for p in found if p]


SIMPLE = {
    "words": lambda t, c: len(t.split()),
    "lines": lambda t, c: len(t.splitlines()),
    "line_chars": lambda t, c: max((len(x) for x in t.splitlines()), default=0),
    "dated_lines": lambda t, c: sum(bool(DATED_LINE.match(x)) for x in t.splitlines()),
    "first_line_words": lambda t, c: len(t.splitlines()[0].split()) if t.strip() else 0,
    "section_words": lambda t, c: section_words(t),
    "rules": lambda t, c: len(RULE_LINE.findall(t)),
    "rule_words": lambda t, c: rule_words(t),
    "restated": restated,
    "read_whole_lines": lambda t, c: max((len(x.splitlines()) for x in read_whole(t, c)), default=0),
    "read_whole_words": lambda t, c: max((len(x.split()) for x in read_whole(t, c)), default=0),
    "missing_rules_pointer": lambda t, c: int(c.rules_file not in t),
}


BUILT_IN = frozenset(SIMPLE)


def register_measure(name: str, fn: Callable[[str, Ctx], float]) -> None:
    """A host's measure; never a built-in one."""
    if name in BUILT_IN:
        raise ValueError(f"measure {name} is built in")
    SIMPLE[name] = fn


def measure(text: str, caps: dict, ctx: Ctx) -> dict:
    """The measures `caps` names; Python that does not parse counts a parse error, its code measures unknown."""
    out = {m: SIMPLE[m](text, ctx) for m in caps if m in SIMPLE}
    if not caps.keys() & {"function_lines", "comment_share", "dated_comments", "parse_errors"}:
        return out
    try:
        tree = ast.parse(text)
        if "function_lines" in caps:
            out.update(fn_lines(tree))
        if "comment_share" in caps or "dated_comments" in caps:
            out["comment_share"], out["dated_comments"] = comment_stats(text, tree)
        out["parse_errors"] = 0
    except (SyntaxError, tokenize.TokenError, ValueError):
        out["parse_errors"] = 1
    return out


def cap_of(caps: dict, m: str) -> float | None:
    return caps.get("function_lines" if m.startswith("fn:") else m)


def judge(key: str, now: dict, caps: dict, listed: dict, before: dict | None) -> list[str]:
    """Over the cap, unlisted and not shrinking; or past its listed size (or, held above it, past its size before)."""
    out = []
    for m, v in now.items():
        cap = cap_of(caps, m)
        if cap is None or v <= cap:
            continue
        if m not in listed and m not in NO_ALLOWANCE and before is not None and m in before and v <= before[m]:
            continue
        if m not in listed:
            out.append(f"BREVITY {key} {m} {v:g} > {cap:g} (cap; a new offender)")
            continue
        was = before.get(m) if before else None
        allowed = listed[m] if was is None else was if was > listed[m] else min(listed[m], max(was, cap))
        if v > allowed:
            out.append(f"BREVITY {key} {m} {v:g} > {allowed:g} (a listed offender may only shrink)")
    return out


def raised(old: dict, new: dict) -> list[str]:
    """The caps of `old` that `new` raises or drops."""
    return [m for m, v in old.items() if m not in new or new[m] > v]


def loosened(old: dict, new: dict) -> list[str]:
    """How the resolved limits `new` loosen `old`."""
    out, by_glob = [], {(c.get("root", ""), c["glob"]): c for c in new["caps"]}
    for c in old["caps"]:
        name = f"{c['root']}:{c['glob']}" if c.get("root") else c["glob"]
        out += [f"BREVITY limits {name} {m} raised or removed" for m in raised(
            {m: v for m, v in c.items() if m not in ("root", "glob")}, by_glob.get((c.get("root", ""), c["glob"]), {}))]
    out += [f"BREVITY limits exclude {x} added" for x in sorted(set(new["exclude"]) - set(old["exclude"]))]
    out += [f"BREVITY limits {k} {x} removed" for k in ("no_hand_writes", "closed")
            for x in sorted(set(old[k]) - set(new[k]))]
    for key, ms in new["ratchet"].items():
        was = old["ratchet"].get(key, {})
        out += [f"BREVITY limits ratchet {key} {m} added or raised" for m, v in ms.items() if v > was.get(m, -1)]
    totals = {k for k in {*new, *old} if k in TOTALS or k.endswith("_max_bytes") or k == "session_rules"}
    out += [f"BREVITY limits {k} raised or removed" for k in sorted(totals)
            if new.get(k, float("inf")) > old.get(k, float("inf"))]
    return out + [f"BREVITY limits {k} changed" for k in FIXED if new.get(k) != old.get(k)]
