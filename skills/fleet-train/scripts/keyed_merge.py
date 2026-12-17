"""`keyed` git merge driver: three-way merge of a spec file unit by unit, so branches editing their own units never
conflict.

  .gitattributes:  spec/FUNCTIONS.md merge=keyed
  .git/config:     merge.keyed.driver = py -3 <harness>/keyed_merge.py %O %A %B %L %P

Units (SPLITTERS): a .md table row keyed by its first cell within its table, a bullet with its continuation lines, any
other line; a .toml `[[test]]` block keyed by `name`. Per base unit one side's change wins; differing changes
conflict on that unit only. Added units follow their predecessor, ours first; a key both sides add differently
conflicts. Exit 0 clean, 1 with conflicts. A moved key, input markers, a duplicated key or an error falls back to
git's text merge.

Settings (Settings, flags before the five git arguments, each off or the default when absent; one test each):
  --table-key=header   a row is keyed by its table's header line and first cell; default `heading`: also the heading
                       above the table, so a heading edit re-keys its rows
  --merge-lines        one line both sides edited merges by token when the edits do not overlap, else it conflicts
  --common-start       an add/add (empty base) merges onto the sides' common leading units
  --rust-mods          a .rs file splits into units too: a `mod <file>;` line is keyed by its file
"""
from __future__ import annotations

import difflib
import re
import sys
import traceback
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the one bootstrap: skills' shared code
import fntable  # noqa: E402  overhaul-build's one table-row splitter
from lineset_merge import read, text_merge

Key = tuple
Lines = tuple[str, ...]
TABLE_KEYS = ("heading", "header")


@dataclass(frozen=True)
class Settings:
    """The merge's per-project choices; the defaults are the skill's own behaviour."""
    table_key: str = "heading"
    merge_lines: bool = False
    common_start: bool = False
    rust_mods: bool = False

    def __post_init__(self) -> None:
        if self.table_key not in TABLE_KEYS:
            raise ValueError(f"table_key {self.table_key!r} is not one of {TABLE_KEYS}")

    @classmethod
    def parse(cls, flags: list[str]) -> "Settings":
        """From driver flags (`--table-key=header`, `--merge-lines`, `--common-start`); an unknown flag raises."""
        kw: dict = {}
        for f in flags:
            name, eq, value = f.removeprefix("--").partition("=")
            field_ = name.replace("-", "_")
            if not f.startswith("--") or field_ not in cls.__dataclass_fields__:
                raise ValueError(f"unknown keyed_merge flag {f}")
            kw[field_] = value if eq else True
        return cls(**kw)

    def flags(self) -> list[str]:
        """The driver flags that parse back to this (the harness builds its driver command from it)."""
        return [*([f"--table-key={self.table_key}"] if self.table_key != "heading" else []),
                *(f"--{n.replace('_', '-')}" for n in ("merge_lines", "common_start", "rust_mods") if getattr(self, n))]


@dataclass(frozen=True)
class Unit:
    key: Key | None  # None: aligned by content
    lines: Lines


class Unmergeable(Exception):
    """git's text merge decides."""


HEADING = re.compile(r"#{1,6}\s")
BULLET = re.compile(r"([-*+]|\d+[.)])\s")
MARKER = re.compile(r"(<{7,}|>{7,})( |$)|={7,}$")  # criss-cross merges nest longer ones
TEST_NAME = re.compile(r'name\s*=\s*"([^"]+)"')


def split_markdown(lines: list[str], settings: Settings = Settings()) -> list[Unit]:
    units: list[Unit] = []
    seen: dict[tuple, int] = {}
    heading: tuple = ("", 0)
    table: tuple | None = None

    def occurrence(k: tuple) -> int:
        seen[k] = seen.get(k, -1) + 1
        return seen[k]

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("|") and i + 1 < len(lines) and fntable.is_separator(fntable.cells(lines[i + 1])):
            table = ((heading, line, occurrence((heading, line))) if settings.table_key == "heading" else line)
            units.append(Unit(None, (line, lines[i + 1])))
            i += 2
            continue
        if line.startswith("|") and table is not None:
            units.append(Unit(("row", table, (fntable.cells(line) or [""])[0]), (line,)))
        elif BULLET.match(line):
            j = i + 1
            while j < len(lines) and lines[j][:1].isspace() and lines[j].strip():
                j += 1
            units.append(Unit(None, tuple(lines[i:j])))
            table, i = None, j
            continue
        else:
            if HEADING.match(line):
                heading = (line, occurrence(("#", line)))
            units.append(Unit(None, (line,)))
            table = None if not line.startswith("|") else table
        i += 1
    return units


def split_toml(lines: list[str], settings: Settings = Settings()) -> list[Unit]:
    units: list[Unit] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() != "[[test]]":
            units.append(Unit(None, (lines[i],)))
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].lstrip().startswith("["):
            j += 1
        names = [m.group(1) for line in lines[i:j] if (m := TEST_NAME.match(line.strip()))]
        if len(names) != 1:
            raise Unmergeable(f"a [[test]] block at line {i + 1} has {len(names)} names")
        units.append(Unit(("test", names[0]), tuple(lines[i:j])))
        i = j
    return units


MOD_LINE = re.compile(r"mod (\w+);")


def split_rust_mods(lines: list[str], settings: Settings = Settings()) -> list[Unit]:
    """A `mod <file>;` line is keyed by its file (a tests/*/group_*.rs list); any other line aligns by content."""
    return [Unit(("mod", m.group(1)) if (m := MOD_LINE.fullmatch(line.strip())) else None, (line,)) for line in lines]


SPLITTERS = {".md": split_markdown, ".toml": split_toml}
OPT_IN_SPLITTERS = {"rust_mods": (".rs", split_rust_mods)}  # a Settings flag adds each


def split(path: str, lines: list[str], settings: Settings = Settings()) -> list[Unit]:
    """The units of a file; a repeated key carries its occurrence, so every key is unique."""
    extra = dict(ext_fn for flag, ext_fn in OPT_IN_SPLITTERS.items() if getattr(settings, flag))
    splitter = {**SPLITTERS, **extra}.get(Path(path).suffix)
    if splitter is None:
        raise Unmergeable(f"no splitter for {path}")
    if any(MARKER.match(line) for line in lines):
        raise Unmergeable("conflict markers in an input")
    seen: Counter = Counter()
    units = []
    for u in splitter(lines, settings):
        if u.key is not None:
            seen[u.key] += 1
            u = Unit((*u.key, seen[u.key] - 1), u.lines)
        units.append(u)
    return units


def ids(units: list[Unit]) -> Counter:
    """{key without occurrence: count}."""
    return Counter(u.key[:-1] for u in units if u.key is not None)


@dataclass
class Side:
    state: list[Lines | None]  # per base unit; None: deleted
    added: dict[int, list[Unit]] = field(default_factory=dict)  # gap (after base unit g; -1 = first) -> units
    replaces: set[int] = field(default_factory=set)  # gaps whose additions replace deleted units


def align(base: list[Unit], side: list[Unit]) -> dict[int, int]:
    """side index -> base index: keyed units by key as anchors, then unkeyed units between anchors by content; an
    equal-length changed unkeyed run is an edit of each."""
    at = {u.key: i for i, u in enumerate(base) if u.key is not None}
    anchors = [(j, at[u.key]) for j, u in enumerate(side) if u.key in at]
    if any(i1 >= i2 for (_, i1), (_, i2) in zip(anchors, anchors[1:])):
        raise Unmergeable("a keyed unit moved")
    match = dict(anchors)

    def sig(u: Unit) -> tuple:
        return ("k", u.key) if u.key is not None else ("u", u.lines)

    for (j0, i0), (j1, i1) in zip([(-1, -1)] + anchors, anchors + [(len(side), len(base))]):
        b, s_ = base[i0 + 1:i1], side[j0 + 1:j1]
        if not b or not s_:
            continue
        sm = difflib.SequenceMatcher(None, [sig(u) for u in b], [sig(u) for u in s_], autojunk=False)
        for op, b1, b2, s1, s2 in sm.get_opcodes():
            unkeyed = all(u.key is None for u in b[b1:b2] + s_[s1:s2])
            if op == "equal" or (op == "replace" and b2 - b1 == s2 - s1 and unkeyed):
                match.update((j0 + 1 + j, i0 + 1 + i) for j, i in zip(range(s1, s2), range(b1, b2)))
    return match


def view(base: list[Unit], side: list[Unit]) -> Side:
    match = align(base, side)
    v = Side(state=[None] * len(base))
    anchor = -1
    for j, u in enumerate(side):
        if j in match:
            anchor = match[j]
            v.state[anchor] = u.lines
        else:
            v.added.setdefault(anchor, []).append(u)
    v.replaces = {g for g in v.added if g + 1 < len(base) and g + 1 not in match.values()}
    return v


_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")


def _edits(base: list[str], side: list[str]) -> list[tuple[int, int, list[str]]]:
    """The side's changes to `base` as (start, end, new tokens), base positions."""
    sm = difflib.SequenceMatcher(None, base, side, autojunk=False)
    return [(i1, i2, side[j1:j2]) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal"]


def merge_line(base: str, ours: str, theirs: str) -> str | None:
    """One line both sides edited, merged by token when their edits do not overlap; two insertions at one spot are
    both kept, ours first (11-28: fixes each appending their own `module (CU-nnn)` note to one shared ROADMAP row,
    R5621, were sent back for 1-5 h re-checks as conflicts). None: the edits overlap or touch, a real conflict."""
    b = _TOKEN.findall(base)
    edits = [(i1, i2, new, 0) for i1, i2, new in _edits(b, _TOKEN.findall(ours))]
    edits += [(i1, i2, new, 1) for i1, i2, new in _edits(b, _TOKEN.findall(theirs))]
    for i1, i2, _, s in edits:
        for k1, k2, _, r in edits:
            if s == r or (s, r) == (1, 0):
                continue
            if i1 == i2 == k1 == k2:
                continue  # both insert at one spot: both kept
            point = i1 == i2 or k1 == k2
            if (max(i1, k1) <= min(i2, k2)) if point else (max(i1, k1) < min(i2, k2)):
                return None
    out, pos = [], 0
    for i1, i2, new, _ in sorted(edits, key=lambda e: (e[0], e[3])):
        out += b[pos:i1] + new
        pos = max(pos, i2)
    return "".join(out + b[pos:])


def merge_unit(base: Lines, ours: Lines, theirs: Lines) -> list[str] | None:
    """A unit both sides edited, line by line (merge_line), when all three have the same number of lines."""
    if not (len(base) == len(ours) == len(theirs)):
        return None
    out = []
    for b, x, y in zip(base, ours, theirs):
        line = x if y == b or x == y else y if x == b else merge_line(b, x, y)
        if line is None:
            return None
        out.append(line)
    return out


def merge(base: list[Unit], ours: list[Unit], theirs: list[Unit], marker: int = 7,
          settings: Settings = Settings()) -> tuple[list[str], int]:
    """The merged lines and the number of conflicts left in them as markers."""
    if settings.common_start and not base:  # two parts each starting spec/packets/phase-<N>.md
        base = list(next((ours[:i] for i, (a, b) in enumerate(zip(ours, theirs)) if a != b), ours[:len(theirs)]))
    o, t = view(base, ours), view(base, theirs)
    out: list[str] = []
    conflicts = 0

    def conflict(a: Lines | list[str], b: Lines | list[str]) -> None:
        nonlocal conflicts
        conflicts += 1
        out.extend(["<" * marker + " ours", *a, "=" * marker, *b, ">" * marker + " theirs"])

    ours_added = {u.key: u for us in o.added.values() for u in us if u.key is not None}
    clash: dict[Key, Unit] = {}  # key added differently: conflict at ours' place
    theirs_added: dict[int, list[Unit]] = {}
    for g, us in t.added.items():
        if [u.lines for u in us] == [u.lines for u in o.added.get(g, [])]:
            continue  # same additions on both sides
        keep = []
        for u in us:
            if u.key in ours_added:
                if ours_added[u.key].lines != u.lines:
                    clash[u.key] = u
            else:
                keep.append(u)
        theirs_added[g] = keep

    def emit_added(g: int) -> None:
        oa, ta = o.added.get(g, []), theirs_added.get(g, [])
        if oa and ta and g in o.replaces and g in t.replaces:
            conflict([x for u in oa for x in u.lines], [x for u in ta for x in u.lines])
            return
        for u in oa:
            if u.key in clash:
                conflict(u.lines, clash[u.key].lines)
            else:
                out.extend(u.lines)
        for u in ta:
            out.extend(u.lines)

    emit_added(-1)
    for i, b in enumerate(base):
        x, y = o.state[i], t.state[i]
        if x == y or y == b.lines:
            out.extend(x or ())
        elif x == b.lines:
            out.extend(y or ())
        elif settings.merge_lines and x and y and (both := merge_unit(b.lines, x, y)) is not None:
            out.extend(both)
        else:
            conflict(x or (), y or ())
        emit_added(i)
    return out, conflicts


def main(argv: list[str]) -> int:
    flags = [a for a in argv[1:] if a.startswith("--")]
    base, ours, theirs, size, path = [a for a in argv[1:] if not a.startswith("--")]
    settings = Settings.parse(flags)
    try:
        (b, _, _), (a, eol, tail), (t, _, _) = read(base), read(ours), read(theirs)
        sides = [split(path, x, settings) for x in (b, a, t)]
        out, conflicts = merge(*sides, int(size), settings)
        held = ids(split(path, out, settings)) if not conflicts else Counter()
        most = [ids(u) for u in sides]
        if any(n > max(c[k] for c in most) for k, n in held.items()):
            raise Unmergeable("the result holds a key more often than any input")
    except Unmergeable:
        return text_merge(base, ours, theirs)
    except Exception:  # noqa: BLE001 - a dead driver leaves ours unmarked; git decides
        traceback.print_exc()
        return text_merge(base, ours, theirs)
    text = eol.join(out) + (eol if out and (tail or not a) else "")
    Path(ours).write_bytes(text.encode("utf-8"))
    return 1 if conflicts else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
