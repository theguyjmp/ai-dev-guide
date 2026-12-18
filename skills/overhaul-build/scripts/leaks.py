"""leaks.py: the one leak check of a push (agent-tools plan AT3, part AT3d). Every push door calls it: the harness door
for the public skill repo, lanegit.push for every fenced push, cloud's land. stdlib only, so a door runs it alone.

It judges a range's added lines, new file names and commit messages against three shape groups:
  - generic: an e-mail address, a private IPv4 address, a user's home path (public placeholders pass: noreply and
    reserved-name addresses, one-letter and placeholder users such as `<you>` and runner);
  - credential: a private-key block, Anthropic, GitHub and AWS keys, a quoted `accessToken`/`refreshToken` field
    (a `.credentials.json` a test child read);
  - term: the private term list, a file the caller names (never in a public repo). Its lines are `grep -Ei`
    patterns, read as grep reads them; `allow <exact string>` lines cut that string from a text before any shape
    judges it. A named list that is missing, blank or unreadable refuses; no list named (a host with none) runs the
    other two groups and the verdict line says so.
A hit names the shape, the source and where (path:line, a new path, a commit), never the matched text.

  py -3 leaks.py --range <base>..<head> [--cwd <repo>] [--terms <file>]
  py -3 leaks.py --pre-push <remote> [--cwd <repo>]   git's pre-push lines on stdin; the term list is VH_LEAK_TERMS,
      else the git setting leaks.terms (install_hooks.py writes the hook and the setting for clones of the skill repo)
  last line: LEAKS OK ... (exit 0), LEAKS FOUND <n> ... (exit 1) or LEAKS REFUSED <reason> (exit 2)
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class ShapeKind(StrEnum):
    """Enum of leak pattern kinds: generic, credential or term

    tags: shape, kind, enum, generic, credential, term, leak, classification, scan, secret, pattern, category
    """
    GENERIC = "generic"
    CREDENTIAL = "credential"
    TERM = "term"


class Source(StrEnum):
    """Enum of where scanned text came from: a line, a file path or a message

    tags: source, enum, line, file, message, leak, commit, added line, path, scan, origin, text kind
    """
    LINE = "line"  # an added line, where = path:line
    FILE = "file"  # a new file's path
    MESSAGE = "message"  # a commit message line, where = the commit


class Refused(ValueError):
    """The check could not judge (a term list missing, blank or unreadable; a range git cannot read): never a pass.

    tags: refused, error, exception, leak check, term list, missing, unreadable, git range, never a pass, fail closed, value error
    """


@dataclass(frozen=True)
class Shape:
    """A named leak pattern with an optional public-value exemption

    tags: shape, pattern, regex, leak, credential, public, match, name, kind, secret, scan, allow, dataclass, detector
    """
    name: str
    kind: ShapeKind
    pattern: re.Pattern[str]
    public: re.Pattern[str] | None = None  # a match whose `v` group (or whole text) fully matches this is public

    def hits(self, text: str) -> bool:
        """Tell whether a text matches the pattern with a non-public value

        tags: hits, pattern, regex, match, text, public, exemption, leak, secret, detect, search, predicate
        """
        for m in self.pattern.finditer(text):
            v = m.group("v") if "v" in self.pattern.groupindex else m.group(0)
            if self.public is None or not self.public.fullmatch(v):
                return True
        return False


@dataclass(frozen=True)
class Text:
    """One text to scan, with its source and location

    tags: text, scanned, source, where, line, path, message, leak scan, dataclass, input, unit, record
    """
    source: Source
    where: str
    text: str


@dataclass(frozen=True)
class Hit:
    """One leak finding with its shape, kind and location

    tags: hit, leak, finding, shape, kind, source, where, report, dataclass, match, secret, string form
    """
    shape: str
    kind: ShapeKind
    source: Source
    where: str

    def __str__(self) -> str:
        return f"{self.source} {self.where}: {self.kind} {self.shape}"


@dataclass(frozen=True)
class Terms:
    """A private term list loaded as patterns and allow strings

    tags: terms, term list, private, shapes, allow, path, leak, patterns, dataclass, config, denylist, strings
    """
    path: Path
    shapes: tuple[Shape, ...]
    allow: tuple[str, ...]


@dataclass(frozen=True)
class LeakVerdict:
    """The result of a leak scan: its hits, count and term list

    tags: verdict, leaks, hits, texts, terms, result, ok, report, dataclass, scan, summary, pass fail
    """
    hits: tuple[Hit, ...]
    texts: int
    terms: Path | None

    @property
    def ok(self) -> bool:
        """True when the scan found no leaks

        tags: ok, pass, no hits, verdict, leaks, success, property, clean, predicate, result, check, boolean
        """
        return not self.hits

    def line(self) -> str:
        """The one-line summary of a leak verdict

        tags: summary, line, verdict, leaks ok, leaks found, report, format, count, texts, terms, status, message
        """
        groups = f"terms {self.terms}" if self.terms else "no term list: generic and credential shapes only"
        head = "LEAKS OK" if self.ok else f"LEAKS FOUND {len(self.hits)} in"
        return f"{head} {self.texts} texts ({groups})"


_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
_NAME = r"(?P<v>[^\\/\s\"'<>:*?|${}%]+)"
_PLACEHOLDER = re.compile(r"(?i)[a-z]|you|user|username|name|me|public|default|runner|example|foo|bar")
GENERIC = (
    Shape("email", ShapeKind.GENERIC,
          re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
          re.compile(r"(?i)(?:no-?reply|git)@.*|.*@(?:[\w.-]+\.)?(?:noreply\.github\.com|example\.(?:com|org|net))"
                     r"|.*\.(?:invalid|test|example|localhost)")),  # RFC 2606 reserved names
    Shape("private-ip", ShapeKind.GENERIC, re.compile(
        rf"(?<![\d.])(?:10(?:\.{_OCTET}){{3}}|192\.168(?:\.{_OCTET}){{2}}"
        rf"|172\.(?:1[6-9]|2\d|3[01])(?:\.{_OCTET}){{2}})(?!\.?\d)")),
    Shape("user-path", ShapeKind.GENERIC, re.compile(rf"(?i)\b[a-z]:[\\/]+users[\\/]+{_NAME}"), _PLACEHOLDER),
    Shape("user-path", ShapeKind.GENERIC, re.compile(rf"(?<![\w.~])/(?:home|Users)/{_NAME}"), _PLACEHOLDER),
)
CREDENTIAL = (
    Shape("private-key", ShapeKind.CREDENTIAL, re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    Shape("anthropic-key", ShapeKind.CREDENTIAL, re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    Shape("github-token", ShapeKind.CREDENTIAL, re.compile(r"\bgh[opusr]_[A-Za-z0-9]{30,}")),
    Shape("github-pat", ShapeKind.CREDENTIAL, re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}")),
    Shape("aws-key", ShapeKind.CREDENTIAL, re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    Shape("token-field", ShapeKind.CREDENTIAL,
          re.compile(r"(?i)\b(?:access|refresh)_?token[\"']?\s*[:=]\s*[\"'][^\"'\s]{16,}[\"']")),
)
_POSIX = {"alpha": "a-zA-Z", "digit": "0-9", "alnum": "a-zA-Z0-9", "space": r"\s", "upper": "A-Z", "lower": "a-z"}


def ere(pattern: str) -> str:
    """A `grep -E` pattern as Python re reads it: inside a bracket a backslash is literal (`[\\/]` is backslash or
    slash) and POSIX classes map; `\\<` and `\\>` are word boundaries. Raises re.error where grep would refuse.

    tags: regex, grep, extended, posix, bracket, translate, convert, pattern, python re, word boundary, character class, backslash
    """
    out, i, n = [], 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\" and i + 1 < n:
            out.append(r"\b" if pattern[i + 1] in "<>" else pattern[i:i + 2])
            i += 2
        elif c == "[":
            j = i + 1 + (pattern[i + 1:i + 2] == "^")
            j += pattern[j:j + 1] == "]"  # a leading ] is a member
            while j < n and pattern[j] != "]":
                j = pattern.index(":]", j) + 2 if pattern.startswith("[:", j) and ":]" in pattern[j:] else j + 1
            if j >= n:
                raise re.error("unterminated bracket")
            out.append("[" + _members(pattern[i + 1:j]) + "]")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _members(body: str) -> str:
    out, k = [], 0
    while k < len(body):
        if body.startswith("[:", k) and ":]" in body[k:]:
            end = body.index(":]", k)
            if body[k + 2:end] not in _POSIX:
                raise re.error(f"unknown class {body[k:end + 2]}")
            out.append(_POSIX[body[k + 2:end]])
            k = end + 2
        else:
            out.append({"\\": "\\\\", "[": "\\["}.get(body[k], body[k]))
            k += 1
    return "".join(out)


def load_terms(path: Path | str) -> Terms:
    """The private term list at `path` (CRLF or LF; blank lines skipped). Refused: missing, no pattern line, or a
    pattern grep -E would not read.

    tags: load, terms, term list, file, leak, patterns, grep, allow, crlf, refuse, parse, private, regex, shapes
    """
    path = Path(path)
    try:
        lines = [ln.strip("\r") for ln in path.read_text(encoding="utf-8").split("\n")]
    except OSError:
        raise Refused(f"no leak list ({path})") from None
    allow = tuple(ln[len("allow "):] for ln in lines if ln.startswith("allow "))
    pats = [(no, ln) for no, ln in enumerate(lines, 1) if ln.strip() and not ln.startswith("allow ")]
    if not pats:
        raise Refused(f"no leak list ({path}: no pattern line)")
    shapes = []
    for no, ln in pats:
        try:
            shapes.append(Shape(f"term:{no}", ShapeKind.TERM, re.compile(ere(ln), re.IGNORECASE)))
        except re.error:
            raise Refused(f"bad leak list ({path}: line {no} is no pattern grep -E reads)") from None
    return Terms(path, tuple(shapes), allow)


def scan(texts: Iterable[Text], terms: Terms | None) -> LeakVerdict:
    """Judge each text by every shape: the allow strings cut first, one hit per (shape, text).

    tags: scan, texts, leak, shapes, verdict, allow, credential, generic, terms, hits, judge, secrets, filter, detect
    """
    shapes = GENERIC + CREDENTIAL + (terms.shapes if terms else ())
    allow = terms.allow if terms else ()
    hits, count = [], 0
    for t in texts:
        count += 1
        body = t.text
        for a in allow:
            body = body.replace(a, "")
        hits += [Hit(s.name, s.kind, t.source, t.where) for s in shapes if s.hits(body)]
    return LeakVerdict(tuple(hits), count, terms.path if terms else None)


def _git(cwd: Path | str, *args: str) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        raise Refused(f"git {args[0]} failed: {(r.stderr.strip().splitlines() or ['no message'])[-1][:200]}")
    return r.stdout


def range_texts(cwd: Path | str, base: str, head: str) -> list[Text]:
    """What `base..head` adds, commit by commit (a pushed history is public, so a line a later commit removes still
    counts): each added line (path:line), each new or renamed path, each commit message line. A merge's own diff is
    not read; the commits it brings in are.

    tags: git, log, range, diff, added lines, new files, commit message, patch, history, leak scan, base head, paths, extract
    """
    for ref in (base, head):
        _git(cwd, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}")
    texts, path, no, in_hunk = [], "", 0, False
    patches = _git(cwd, "log", "-p", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--format=",
                   f"{base}..{head}")
    for ln in patches.split("\n"):
        if ln.startswith("diff --git "):
            in_hunk = False  # a file header follows: `+++ ` is a path only here, never an added `++ ` line
        elif not in_hunk and ln.startswith("+++ "):
            path = ln[6:] if ln.startswith("+++ b/") else ln[4:]
        elif ln.startswith("@@ "):
            in_hunk, no = True, int(m.group(1)) if (m := re.match(r"@@ -\S+ \+(\d+)", ln)) else 0
        elif in_hunk and ln.startswith("+"):
            texts.append(Text(Source.LINE, f"{path}:{no}", ln[1:]))
            no += 1
    names = _git(cwd, "log", "--format=", "--name-only", "--diff-filter=ACR", "-z", f"{base}..{head}")
    texts += [Text(Source.FILE, p, p) for p in dict.fromkeys(n.strip("\n") for n in names.split("\0")) if p]
    for rec in _git(cwd, "log", "--format=%H%x1f%B%x1e", f"{base}..{head}").split("\x1e"):
        sha, _, body = rec.strip("\n").partition("\x1f")
        texts += [Text(Source.MESSAGE, sha[:12], ln) for ln in body.split("\n") if ln.strip()]
    return texts


def check_range(cwd: Path | str, base: str, head: str, terms: Terms | None) -> LeakVerdict:
    """The push doors' entry: scan what `base..head` adds in the repo at `cwd`.

    tags: leak, check, git range, base, head, scan, push door, verdict, added, commits, repo, entry point, gate
    """
    return scan(range_texts(cwd, base, head), terms)


def push_base(cwd: Path | str, remote: str, local: str, old: str) -> str:
    """Where a pushed ref's new text starts: its merge-base with the remote's trunk (`<remote>/HEAD`, else
    `<remote>/main`), so a branch is judged whole however often it is pushed; else the remote's old tip. Refused when
    neither exists (a new root, a push to a bare url).

    tags: push, base, merge base, remote, trunk, git, pre-push, branch, old tip, refuse, ref, history, judge whole
    """
    for trunk in (f"refs/remotes/{remote}/HEAD", f"refs/remotes/{remote}/main"):
        try:
            return _git(cwd, "merge-base", local, trunk).strip()
        except Refused:
            continue
    if set(old) != {"0"}:
        try:
            return _git(cwd, "merge-base", local, old).strip()
        except Refused:
            pass
    raise Refused(f"no base to judge {local[:12]} from (no {remote}/main and no shared history with the remote)")


def check_push(cwd: Path | str, remote: str, updates: Iterable[str], terms: Terms | None) -> LeakVerdict:
    """The pre-push hook's entry: each `<local ref> <local sha> <remote ref> <remote sha>` line git gives the hook,
    judged from push_base; a delete adds nothing. One verdict for the whole push.

    tags: pre-push, hook, leak, check, push, updates, refs, verdict, git, delete, remote, scan, gate, stdin lines
    """
    hits, count = [], 0
    for line in updates:
        parts = line.split()
        if len(parts) != 4 or set(parts[1]) == {"0"}:
            continue
        v = check_range(cwd, push_base(cwd, remote, parts[1], parts[3]), parts[1], terms)
        hits += v.hits
        count += v.texts
    return LeakVerdict(tuple(hits), count, terms.path if terms else None)


def push_terms(cwd: Path | str) -> Terms | None:
    """The pre-push hook's term list: VH_LEAK_TERMS, else the git setting leaks.terms; None when neither names one.

    tags: pre-push, terms, term list, environment, git config, leaks terms, load, hook, path, setting, lookup, private
    """
    named = os.environ.get("VH_LEAK_TERMS") or subprocess.run(
        ["git", "config", "--get", "leaks.terms"], cwd=cwd, capture_output=True, text=True).stdout.strip()
    return load_terms(named) if named else None


def main(argv: list[str] | None = None) -> int:
    """Run the leak check on a git range or a pre-push from the command line

    tags: leaks, cli, entry point, argparse, range, pre-push, terms, scan, exit code, report, git, gate, hook, refused
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--range", help="<base>..<head>")
    mode.add_argument("--pre-push", metavar="REMOTE", help="judge git's pre-push lines on stdin")
    ap.add_argument("--cwd", default=".")
    ap.add_argument("--terms", help="the private term list; refused when missing")
    a = ap.parse_args(argv)
    base, sep, head = (a.range or "").partition("..")
    try:
        if a.pre_push:
            v = check_push(a.cwd, a.pre_push, sys.stdin.read().splitlines(), push_terms(a.cwd))
        elif not (sep and base and head):
            raise Refused(f"--range needs <base>..<head>, got {a.range!r}")
        else:
            v = check_range(a.cwd, base, head, load_terms(a.terms) if a.terms else None)
    except Refused as e:
        print(f"LEAKS REFUSED {e}")
        return 2
    for h in v.hits[:20]:
        print(h)
    print(v.line())
    return 0 if v.ok else 1


if __name__ == "__main__":
    sys.exit(main())
