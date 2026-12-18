"""Size and rule limits (brevity_budget.json) on what agents read and write.

  py -3 brevity_check.py                        scan every covered file of the project; exit 1 on a breach
  py -3 brevity_check.py --tree DIR --base REF  the files a push changes, judged by REF's own limits
  py -3 brevity_check.py --hook                 PreToolUse Write|Edit: refuses a breaching write (exit 2)
  py -3 brevity_check.py --session-start        SessionStart: prints the project's rules file
  py -3 brevity_check.py --tighten              lower the ratchet to today's sizes (never raises)

The project is the nearest folder above the file holding brevity_budget.json (full scan: --root, else the current
folder). A doc's "read X" is also looked up in each --also folder. Limits only tighten; a loosening is refused.
"""
from __future__ import annotations

import argparse, ast, io, json, re, subprocess, sys, tokenize
from dataclasses import dataclass, field
from pathlib import Path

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
COPY_GLOBS = ("*-next.py", "*.bak*", "state/*.py", "state/*.bak*")
RULE_MIN_WORDS = 4  # a shorter rule is a phrase, too common to call a restatement
NO_ALLOWANCE = ("rule_words", "restated", "read_whole_lines", "read_whole_words", "parse_errors")  # today's rules, files, parse
TOTALS = {"events_max_bytes": 5_000_000, "live_notes_words": 60000}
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
    """The rules a doc may not restate, the folders a file it names may be in, the rules file's name.

    tags: context, rules, refs, rules file, restate, brevity, folders, doc, dataclass, lookup, limits
    """
    rules: list[str] = field(default_factory=list)
    refs: tuple = ()
    rules_file: str = "RULES.md"


def read(p: Path) -> str:
    """tags: read, file, text, utf-8, path, load, replace errors, helper, io, contents"""
    return p.read_text(encoding="utf-8", errors="replace")


def strict_json(text: str) -> dict:
    """JSON with no NaN or Infinity, which no comparison can judge.

    tags: json, parse, strict, nan, infinity, refuse, limits file, load, loads, validate, constants
    """
    def refuse(name: str) -> None:
        raise ValueError(f"{name} in a limits file")
    return json.loads(text, parse_constant=refuse)


def legacy_caps(own: dict) -> list[dict]:
    """The caps of an old flat file (no `caps`): the defaults edited by its folder keys.

    tags: legacy, caps, old format, flat file, migrate, defaults, limits, brevity, folder keys, state, convert, budget
    """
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


def resolve(own: dict) -> dict:
    """A limits file's content over the defaults; an old flat file's `code_ratchet` becomes `ratchet`.

    tags: resolve, limits, budget, defaults, merge, ratchet, caps, code ratchet, normalize, legacy, rules file, exclude, totals
    """
    ratchet = {k: dict(v) for k, v in own.get("ratchet", {}).items()}
    for name, rec in own.get("code_ratchet", {}).items():
        ratchet[name] = {"comment_share": rec.get("share", 0), "dated_comments": rec.get("dated", 0)}
    return {"rules_file": own.get("rules_file", "RULES.md"), "events_file": own.get("events_file", EVENTS), "exclude": own.get("exclude", []),
            "no_hand_writes": own.get("no_hand_writes", []), "closed": own.get("closed", []),
            "caps": own["caps"] if "caps" in own else legacy_caps(own), "ratchet": ratchet,
            **{k: own.get(k, d) for k, d in TOTALS.items()}}


def load_budget(root: Path) -> dict:
    """tags: load, read, budget, limits, brevity budget json, resolve, project root, defaults, config, caps, parse"""
    p = root / BUDGET
    return resolve(strict_json(read(p)) if p.is_file() else {})


def norm(text: str) -> str:
    """tags: normalize, lowercase, words, alphanumeric, text, tokens, compare, regex, canonical, whitespace, restatement"""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def rules_of(text: str) -> list[str]:
    """The numbered rules long enough to recognise elsewhere, normalized.

    tags: rules, numbered, list, extract, normalize, minimum words, enforced tag, restate, rules file, parse, regex
    """
    return [r for r in (norm(TAG.sub("", m)) for m in RULE_LINE.findall(text)) if len(r.split()) >= RULE_MIN_WORDS]


def rule_parts(text: str) -> tuple[list[str], list[str]]:
    """(list items with their indented lines, prose sentences); tags, headings, tables, code and front matter dropped.

    tags: rules, list items, prose, sentences, split, markdown, front matter, code blocks, tables, headings, parse, continuation lines
    """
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
    """The most words in one rule (a list item or a prose sentence; inline code is one word).

    tags: rule, words, count, longest, list item, sentence, inline code, brevity, measure, maximum, prose
    """
    items, sentences = rule_parts(text)
    return max((len(CODE_SPAN.sub("code", x).split()) for x in items + sentences), default=0)


def glob_re(glob: str) -> re.Pattern:
    """`**/` spans folders, `*` and `?` stay within one; case is ignored (Windows paths).

    tags: glob, regex, convert, path, pattern, double star, wildcard, case insensitive, windows, compile, match, folders
    """
    parts = re.split(r"(\*\*/|\*|\?)", glob)
    tr = {"**/": "(?:.*/)?", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(tr.get(p, re.escape(p)) for p in parts) + r"\Z", re.IGNORECASE)


def matches(b: dict, kind: str, rel: str) -> bool:
    """tags: match, glob, path, budget, list, exclude, closed, no hand writes, predicate, any, pattern"""
    return any(glob_re(x).match(rel) for x in b[kind])


def caps_for(b: dict, rel: str) -> dict:
    """The lowest cap per measure over the entries matching a file; {} when not covered. The rules file states
    the rules, so it has no `restated` cap.

    tags: caps, limits, file, glob, lowest cap, minimum, exclude, rules file, restated, covered, lookup, per file
    """
    if matches(b, "exclude", rel):
        return {}
    out: dict = {}
    for c in b["caps"]:
        if glob_re(c["glob"]).match(rel):
            for m, v in c.items():
                if m != "glob" and not (m == "restated" and rel == b["rules_file"]):
                    out[m] = min(v, out.get(m, v))
    return out


def fn_lines(tree: ast.AST) -> dict:
    """{`fn:<qualified name>`: lines}; a name defined twice keeps its longest.

    tags: function lines, length, ast, qualified name, python, walk, longest, class, nested, measure, line count, size
    """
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


TAGS_LINE = re.compile(r"tags:", re.I)  # search data (tags.md): not comment


def comment_stats(src: str, tree: ast.AST) -> tuple[float, int]:
    """(comment and docstring share of words, their dated lines); `tags:` lines are out.

    tags: comment share, docstring, words, dated lines, python, tokenize, ast, ratio, measure, comments, date, statistics
    """
    comment_words, dated, tag_words = 0, 0, 0
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            comment_words += len(tok.string.lstrip("#").split())
            dated += bool(DATED.search(tok.string))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False) or ""
            tags = [x for x in doc.splitlines() if TAGS_LINE.match(x.strip())]
            tag_words += sum(len(x.split()) for x in tags)
            comment_words += len(doc.split()) - sum(len(x.split()) for x in tags)
            dated += sum(bool(DATED.search(x)) for x in doc.splitlines())
    total = len(src.split()) - tag_words
    return (round(comment_words / total, 3) if total else 0.0), dated


def restated(text: str, ctx: Ctx) -> int:
    """Rules this doc states verbatim (a pointer names the rule's number, never its words).

    tags: restated, rules, verbatim, doc, duplicate, normalize, count, pointer, rules file, copy, brevity
    """
    body = f" {norm(text)} "
    return sum(f" {r} " in body for r in ctx.rules)


def read_whole(text: str, ctx: Ctx) -> list[str]:
    """tags: read whole, referenced files, regex, doc, refs, folders, load, read first, brief, lookup, texts"""
    found = (next((d / r for d in ctx.refs if (d / r).is_file()), None) for r in READ_WHOLE.findall(text))
    return [read(p) for p in found if p]


SIMPLE = {
    "words": lambda t, c: len(t.split()),
    "lines": lambda t, c: len(t.splitlines()),
    "line_chars": lambda t, c: max((len(x) for x in t.splitlines()), default=0),
    "dated_lines": lambda t, c: sum(bool(DATED_LINE.match(x)) for x in t.splitlines()),
    "first_line_words": lambda t, c: len(t.splitlines()[0].split()) if t.strip() else 0,
    "section_words": lambda t, c: max((len(s.split()) for s in re.split(r"^## ", t, flags=re.M)[1:]), default=0),
    "rules": lambda t, c: len(RULE_LINE.findall(t)),
    "rule_words": lambda t, c: rule_words(t),
    "restated": restated,
    "read_whole_lines": lambda t, c: max((len(x.splitlines()) for x in read_whole(t, c)), default=0),
    "read_whole_words": lambda t, c: max((len(x.split()) for x in read_whole(t, c)), default=0),
    "missing_rules_pointer": lambda t, c: int(c.rules_file not in t),
}


def measure(text: str, caps: dict, ctx: Ctx) -> dict:
    """The measures `caps` names; Python that does not parse counts a parse error, its code measures unknown.

    tags: measure, caps, text, words, lines, function lines, comment share, parse error, python, ast, metrics, brevity, size
    """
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
    """tags: cap, limit, measure, lookup, function lines, fn prefix, caps, brevity, name, value, get"""
    return caps.get("function_lines" if m.startswith("fn:") else m)


def judge(key: str, now: dict, caps: dict, listed: dict, before: dict | None) -> list[str]:
    """Over the cap, unlisted and not shrinking; or past its listed size (or, held above it, past its size before).

    tags: judge, breach, cap, ratchet, listed offender, shrink only, new offender, before, now, compare, brevity, verdict, refuse
    """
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
    """The caps of `old` that `new` raises or drops.

    tags: raised, caps, compare, old, new, loosen, removed, ratchet, tighten only, difference, limits
    """
    return [m for m, v in old.items() if m not in new or new[m] > v]


def loosened(old: dict, new: dict) -> list[str]:
    """How the resolved limits `new` loosen `old`.

    tags: loosened, limits, compare, old, new, caps, exclude, ratchet, totals, rules file, refuse, tighten only, changes, breaches
    """
    out, by_glob = [], {c["glob"]: c for c in new["caps"]}
    for c in old["caps"]:
        out += [f"BREVITY limits {c['glob']} {m} raised or removed"
                for m in raised({m: v for m, v in c.items() if m != "glob"}, by_glob.get(c["glob"], {}))]
    out += [f"BREVITY limits exclude {x} added" for x in sorted(set(new["exclude"]) - set(old["exclude"]))]
    out += [f"BREVITY limits {k} {x} removed" for k in ("no_hand_writes", "closed")
            for x in sorted(set(old[k]) - set(new[k]))]
    for key, ms in new["ratchet"].items():
        was = old["ratchet"].get(key, {})
        out += [f"BREVITY limits ratchet {key} {m} added or raised" for m, v in ms.items() if v > was.get(m, -1)]
    out += [f"BREVITY limits {k} raised" for k in TOTALS if new[k] > old[k]]
    return out + [f"BREVITY limits {k} changed" for k in ("rules_file", "events_file") if new[k] != old[k]]


def locate(path: Path) -> tuple[Path, str] | None:
    """(project folder, path in it): the nearest folder above the file holding the limits file.

    tags: locate, project folder, limits file, parents, nearest, relative path, budget, root, find, search upward, resolve
    """
    p = path.resolve()
    return next(((d, p.relative_to(d).as_posix()) for d in p.parents if (d / BUDGET).is_file()), None)


def ctx_for(b: dict, root: Path, rules_texts: list[str], also: tuple = ()) -> Ctx:
    """tags: context, rules, build, project root, rules texts, refs, also folders, rules file, restate, sorted, brevity"""
    return Ctx(sorted({r for t in rules_texts for r in rules_of(t)}), (root, *also), b["rules_file"])


def root_ctx(b: dict, root: Path, also: tuple = ()) -> Ctx:
    """tags: context, rules file, project root, read, rules, build, brevity, refs, also, load, default empty"""
    rules = root / b["rules_file"]
    return ctx_for(b, root, [read(rules)] if rules.is_file() else [], also)


def check_text(b: dict, rel: str, new: str, old: str | None, ctx: Ctx) -> list[str]:
    """Breaches of a file whose next text is `new` (`old`: None for a new file).

    tags: check, text, breaches, file, new text, old text, limits file, loosen, measure, judge, caps, ratchet, brevity
    """
    if rel == BUDGET:
        return loosened(resolve(strict_json(old)), resolve(strict_json(new))) if old else []
    caps = caps_for(b, rel)
    if not caps:
        return []
    before = measure(old, caps, ctx) if old is not None else None
    return judge(rel, measure(new, caps, ctx), caps, b["ratchet"].get(rel, {}), before)


def next_text(tool: str, inp: dict, path: Path) -> tuple[str, str | None]:
    """(text after, text before) a Write or Edit; an Edit with no old text creates the file.

    tags: write, edit, replay, tool input, new text, old text, replace, content, hook, create file, preview, diff
    """
    old = read(path) if path.is_file() else None
    if tool == "Write":
        return inp.get("content", ""), old
    a, z = inp.get("old_string", ""), inp.get("new_string", "")
    if not a and old is None:
        return z, None
    if old is None or not a or a not in old:
        raise ValueError("the hook cannot replay this Edit")
    return (old.replace(a, z) if inp.get("replace_all") else old.replace(a, z, 1)), old


def deny(reason: str) -> int:
    """The reason as JSON and on stderr; exit 2 blocks.

    tags: deny, refuse, hook, pretooluse, permission decision, json, stderr, exit code 2, block, reason, claude code
    """
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    print(reason, file=sys.stderr)
    return 2


def hook_breaches(event: dict) -> list[str]:
    """tags: hook, breaches, write, edit, tool event, limits, no hand writes, check, path, pretooluse, brevity, locate"""
    inp = event.get("tool_input") or {}
    if event.get("tool_name") not in ("Write", "Edit") or not inp.get("file_path"):
        return []
    path = Path(inp["file_path"])
    loc = locate(path)
    if loc is None:
        return []
    root, rel = loc
    b = load_budget(root)
    if matches(b, "no_hand_writes", rel):
        return [f"BREVITY {rel}: made by a script, never written by hand"]
    new, old = next_text(event["tool_name"], inp, path)
    return check_text(b, rel, new, old, root_ctx(b, root))


def hook(stdin) -> int:
    """Silent outside covered files; a breach, or any failure to judge, refuses.

    tags: hook, pretooluse, write, edit, stdin, json, refuse, fail closed, breach, deny, brevity, claude code, silent
    """
    try:
        found = hook_breaches(json.load(stdin))
    except Exception as e:  # fail closed
        return deny(f"BREVITY brevity_check.py could not judge this write ({type(e).__name__}: {e})")
    if not found:
        return 0
    return deny("\n".join(found[:8]) + f"\nLimits: {BUDGET} (one owner). Shrink the text or move it to its owner; "
                "never raise a limit.")


def session_start(stdin) -> int:
    """In a project with limits, print its rules file into the context.

    tags: session start, hook, print, rules file, context, stdin, cwd, project, limits, inject, claude code
    """
    raw = stdin.read()
    loc = locate(Path((json.loads(raw) if raw.strip() else {}).get("cwd") or ".") / "_")
    if loc and (rules := loc[0] / load_budget(loc[0])["rules_file"]).is_file():
        print(read(rules))
    return 0


def git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    """tags: git, run, subprocess, command, folder, capture, output, utf-8, wrapper, process, helper"""
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def changes(name_status_z: str) -> list[tuple[str, str | None, str]]:
    """(status, path at base or None, path now) per file of `git diff --name-status -z`.

    tags: git diff, name status, parse, renamed, copied, added, deleted, paths, nul separated, changes, base path, status
    """
    f, out = name_status_z.split("\0"), []
    while len(f) > 1:
        st = f[0][:1]
        if st in "RC":
            out.append((st, f[1] if st == "R" else None, f[2]))
            f = f[3:]
        else:
            out.append((st, None if st == "A" else f[1], f[1]))
            f = f[2:]
    return out


def covered(b: dict, folder: Path) -> list[Path]:
    """tags: covered, files, glob, caps, project, folder, git excluded, list, sorted, limits, scan, brevity"""
    found = {p for c in b["caps"] for p in folder.glob(c["glob"]) if p.is_file() and ".git" not in p.parts}
    return sorted(p for p in found if caps_for(b, p.relative_to(folder).as_posix()))


def base_text(top: Path, base: str, rel: str) -> str | None:
    """tags: git show, base, commit, file, text, content, absent none, revision, read, history, previous version"""
    shown = git(top, "show", f"{base}:{rel}")
    return shown.stdout if shown.returncode == 0 else None


def tree_breaches(folder: Path, base: str, also: tuple = ()) -> list[str]:
    """The push step: covered files changed since `base`, each against its text there, judged by `base`'s own
    limits and rules (a push never loosens the limits it is judged by); every doc when the rules file changes.

    tags: tree, push, breaches, diff, base, changed files, limits, ratchet, rules file, closed folder, deleted, renamed, git, loosen refused
    """
    top = Path(git(folder, "rev-parse", "--show-toplevel").stdout.strip() or folder)
    was_text = base_text(top, base, BUDGET)
    if not (top / BUDGET).is_file():
        return [f"BREVITY {BUDGET} deleted or renamed: the limits' own files stay"] if was_text else []
    diff = git(top, "diff", "--name-status", "-z", "-M", f"{base}...HEAD")
    if diff.returncode:
        return [f"BREVITY git diff {base}: {diff.stderr.strip()[-200:]}"]
    now = load_budget(top)
    b = resolve(strict_json(was_text)) if was_text else now  # no limits on main yet: this push introduces them
    moved, locked = changes(diff.stdout), (BUDGET, b["rules_file"])
    out = [f"BREVITY {was} deleted or renamed: the limits' own files stay" for st, was, _ in moved
           if st in "DR" and was in locked]
    pairs = {to: was if was == to else None for st, was, to in moved if st != "D"}  # a moved file is new
    out += [f"BREVITY {to} added to a closed folder (git history is the archive)" for to, was in pairs.items()
            if was is None and matches(b, "closed", to)]
    if b["rules_file"] in pairs:
        pairs.update({p.relative_to(top).as_posix(): p.relative_to(top).as_posix() for p in covered(b, top)
                      if p.suffix == ".md"})
    mine = top / now["rules_file"]
    ctx = ctx_for(b, top, [t for t in (base_text(top, base, b["rules_file"]), read(mine) if mine.is_file() else None)
                           if t is not None], also)
    for rel, was in sorted(pairs.items()):
        if (top / rel).is_file():
            out += check_text(b, rel, read(top / rel), base_text(top, base, was) if was else None, ctx)
    return out


def scan(b: dict, root: Path, also: tuple = ()) -> dict:
    """{path: (caps, measures)} of every covered file.

    tags: scan, covered files, caps, measures, project, root, per file, brevity, metrics, map, measure, rules context
    """
    ctx = root_ctx(b, root, also)
    rels = {p.relative_to(root).as_posix(): p for p in covered(b, root)}
    return {rel: (caps_for(b, rel), measure(read(p), caps_for(b, rel), ctx)) for rel, p in rels.items()}


def totals_breaches(b: dict, root: Path) -> list[str]:
    """The stray copies, the events log's size, the words of the live notes.

    tags: totals, stray copies, events log, size, bytes, notes, live words, archive, breach, copy globs, brevity, limits
    """
    copies = sorted({p.relative_to(root).as_posix() for g in COPY_GLOBS for p in root.glob(g)})
    out = [f"BREVITY copies {len(copies)} > 0 ({', '.join(copies[:3])}): delete them, git history keeps them"] \
        if copies else []
    events = root / b["events_file"]
    if events.exists() and events.stat().st_size > b["events_max_bytes"]:
        out.append(f"BREVITY {b['events_file']} bytes {events.stat().st_size} > {b['events_max_bytes']}")
    notes = root / "notes"
    live = sum(len(read(p).split()) for p in notes.rglob("*.md") if "archive" not in p.relative_to(notes).parts) \
        if notes.is_dir() else 0
    return out + ([f"BREVITY notes/ live-words {live} > {b['live_notes_words']}"] if live > b["live_notes_words"] else [])


def breaches(root: Path, also: tuple = ()) -> list[str]:
    """tags: breaches, scan, project, judge, totals, limits, brevity, offenders, full scan, ratchet, report"""
    b = load_budget(root)
    out = [x for rel, (caps, now) in scan(b, root, also).items() for x in judge(rel, now, caps, b["ratchet"].get(rel, {}), None)]
    return out + totals_breaches(b, root)


def tighten(root: Path) -> int:
    """Lower each ratchet value to today's; drop values within their cap and the files that are gone. An old flat
    file is rewritten in the caps format.

    tags: tighten, ratchet, lower, today's sizes, never raises, limits file, drop, within cap, gone files, write json, brevity
    """
    p = root / BUDGET
    if not p.is_file():
        return 0
    b = load_budget(root)
    now, changed = scan(b, root), 0
    for rel, listed in list(b["ratchet"].items()):
        if rel not in now:
            if not caps_for(b, rel) or not (root / rel).is_file():
                changed += len(listed)
                del b["ratchet"][rel]
            continue
        caps, m = now[rel]
        for k in list(listed):
            cap, v = cap_of(caps, k), m.get(k, 0)
            if cap is None or v <= cap or v < listed[k]:
                changed += 1
                listed[k] = v
                if cap is None or v <= cap:
                    del listed[k]
        if not listed:
            del b["ratchet"][rel]
    p.write_text(json.dumps(b, indent=1) + "\n", encoding="utf-8")
    return changed


def main(argv: list[str]) -> int:
    """tags: cli, main, argparse, hook, session start, tighten, tree, base, root, also, scan, brevity, exit code, entry point"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--hook", action="store_true")
    mode.add_argument("--session-start", action="store_true")
    mode.add_argument("--tighten", action="store_true")
    mode.add_argument("--tree", type=Path)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--also", type=Path, action="append", default=[], help="another folder a doc's \"read X\" may name")
    a = ap.parse_args(argv)
    if a.hook or a.session_start:
        sys.stdin.reconfigure(encoding="utf-8")
        return hook(sys.stdin) if a.hook else session_start(sys.stdin)
    if a.tighten:
        print(f"tightened {tighten(a.root)} ratchet values")
        return 0
    also = tuple(a.also)
    found = tree_breaches(a.tree, a.base, also) if a.tree else breaches(a.root, also)
    print("\n".join(found) if found else "BREVITY OK")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
