"""The one FUNCTIONS reader: spec/FUNCTIONS.md text to typed rows, and the one cell rewrite.

Every skill reads FUNCTIONS rows through `read` and writes a cell through `set_cell`; every other markdown table a
FUNCTIONS reader splits goes through `cells` (tests/test_fntable_owner.py refuses any other pipe split there).
Each reading rule is decided once here, with a case in tests/fixtures/fntable.json:

- a BOM is dropped; cells split on unescaped `|` only and `\\|` reads `|`;
- a header is a table row whose bare cells (backticks stripped, lower-cased) hold `id` and `status`; a header naming
  a column twice is DUP_COLUMN and its table is unread;
- a non-table line ends the table (no default columns carry past it); a separator row is skipped;
- a row whose cell count differs from its header's is CELL_COUNT; an id or status cell decorated past backticks
  (`**proven**`) is DECORATED; neither is a row;
- a duplicated id is DUP_ID on each copy, both rows kept in order;
- rows after a non-table line with no header of their own (no separator under their first line) are ORPHAN_ROW;
- a text with no header at all is NO_TABLE.

Callers decide problems and none reads past one silently: `require()` and `by_id()` raise FnTableError on any
problem (the default accessor); only a reporter (plan_validate, verdict) reads `problems` itself.
Extension seam: a new column is a header name, read through `FnRow.cell(name)`; each caller's view (drive's Fn,
plan_validate's row dicts, verdict's rows) is a projection built from FnRow, never from a line.
Lines are 0-based indexes into `text.splitlines()`.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping

BOM = "﻿"
SEPARATOR_CELL = re.compile(r":?-+:?")
UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
DECORATION = "*_~"


class ProblemKind(StrEnum):
    """Enum of the kinds of problem found in a FUNCTIONS table

    tags: problem, kind, enum, table, error, no table, duplicate column, cell count, duplicate id, decorated, orphan row, functions table
    """
    NO_TABLE = "NO_TABLE"
    DUP_COLUMN = "DUP_COLUMN"
    CELL_COUNT = "CELL_COUNT"
    DUP_ID = "DUP_ID"
    DECORATED = "DECORATED"
    ORPHAN_ROW = "ORPHAN_ROW"


@dataclass(frozen=True)
class Cell:
    """One cell: `text` stripped and unescaped; [start, end) the raw cell's span in its line (BOM and EOL aside).

    tags: cell, table, text, span, start, end, stripped, unescaped, markdown, column, position, dataclass, functions table
    """
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class FnRow:
    """One parsed FUNCTIONS table row with its id, line and cells

    tags: row, functions table, id, line, cells, status, plan row, record, dataclass, markdown, table row, cell access
    """
    id: str
    line: int
    cells: Mapping[str, Cell]

    @property
    def status(self) -> str:
        """The row's status cell, bare and lowercased

        tags: status, row, cell, lowercase, bare, strip, functions table, read, plan row, state, backticks, property
        """
        return bare(self.cell("status")).lower()

    def cell(self, name: str) -> str:
        """The named cell's text; "" when the row's table has no such column.

        tags: cell, row, column, name, text, lookup, functions table, empty, missing column, get, read, accessor
        """
        c = self.cells.get(name)
        return c.text if c else ""


@dataclass(frozen=True)
class TableProblem:
    """One problem found in a FUNCTIONS table, printable with its line

    tags: problem, table, line, kind, text, error report, functions table, message, dataclass, validation, format, diagnostic
    """
    line: int
    kind: ProblemKind
    text: str

    def __str__(self) -> str:
        return f"line {self.line + 1}: {self.kind.value}: {self.text}"


class FnTableError(Exception):
    """A FUNCTIONS text with problems was read through a raising accessor; `problems` lists them.

    tags: error, exception, functions table, problems, unreadable, fail closed, raise, table, validation, message, parse, plan
    """

    def __init__(self, problems: tuple[TableProblem, ...] | list[TableProblem], detail: str = ""):
        self.problems = tuple(problems)
        shown = "; ".join(str(p) for p in self.problems[:5])
        more = f" (+{len(self.problems) - 5} more)" if len(self.problems) > 5 else ""
        super().__init__(detail or f"FUNCTIONS table unreadable: {shown}{more}")


@dataclass(frozen=True)
class FnTable:
    """A parsed FUNCTIONS table: rows, problems and header lines

    tags: functions table, table, rows, problems, header lines, parsed, markdown, plan, dataclass, fail closed, ids, read
    """
    rows: tuple[FnRow, ...]
    problems: tuple[TableProblem, ...]
    header_lines: tuple[int, ...]

    def require(self) -> FnTable:
        """This table, or FnTableError when it has any problem (fail closed).

        tags: require, table, problems, raise, fail closed, error, validate, functions table, guard, strict, unreadable, check
        """
        if self.problems:
            raise FnTableError(self.problems)
        return self

    def by_id(self) -> dict[str, FnRow]:
        """{id: row} in plan order; FnTableError on any problem (a DUP_ID included).

        tags: map, id, rows, plan order, dict, lookup, functions table, index, duplicate id, fail closed, row by id, group
        """
        return {r.id: r for r in self.require().rows}

    def header_of(self, row: FnRow) -> int:
        """The header line of the table holding `row`.

        tags: header, line, row, table, bisect, functions table, find, locate, binary search, section, position, lookup
        """
        return self.header_lines[bisect.bisect_right(self.header_lines, row.line) - 1]


def bare(text: str) -> str:
    """Strip whitespace and backticks around a cell's text

    tags: strip, backticks, whitespace, text, clean, normalize, cell, markdown, trim, plain, format, bare text
    """
    return text.strip().strip("`").strip()


def _spans(body: str) -> list[tuple[int, int]]:
    """[start, end) of each raw cell of one table line: unescaped pipes split; an outer pipe opens or closes."""
    pipes = [m.start() for m in UNESCAPED_PIPE.finditer(body)]
    lead = len(body) - len(body.lstrip())
    end = len(body.rstrip())
    bounds = [lead - 1] if not pipes or pipes[0] != lead else []
    bounds += pipes
    if not pipes or pipes[-1] != end - 1:
        bounds.append(end)
    return [(bounds[k] + 1, bounds[k + 1]) for k in range(len(bounds) - 1)]


def _cells(body: str) -> list[Cell]:
    return [Cell(body[a:b].replace("\\|", "|").strip(), a, b) for a, b in _spans(body)]


def cells(line: str) -> list[str]:
    """The stripped, unescaped cells of one table row (or any pipe-separated line): the one row splitter.

    tags: cells, split, pipe, table row, markdown, strip, unescape, line, parse, text, columns, splitter, separator
    """
    return [c.text for c in _cells(line.rstrip("\r\n"))]


def is_separator(texts: list[str]) -> bool:
    """True for a header separator row's cells (`---`, `:--`, `--:`).

    tags: separator, header, table, markdown, dashes, row, predicate, detect, alignment, cells, parse, divider
    """
    return any(texts) and all(SEPARATOR_CELL.fullmatch(t) for t in texts if t)


def _is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|")


def _decorated(text: str) -> bool:
    b = bare(text)
    return b != b.strip(DECORATION)


def read(text: str) -> FnTable:
    """Every FUNCTIONS table of `text` as rows and problems; never raises.

    tags: read, parse, functions table, markdown, rows, problems, headers, never raises, bom, orphan row, duplicate column, plan, validate
    """
    lines = text.splitlines()
    if lines and lines[0].startswith(BOM):
        lines[0] = lines[0][len(BOM):]
    rows: list[FnRow] = []
    problems: list[TableProblem] = []
    headers: list[int] = []
    names: list[str] | None = None  # the current table's columns
    run = None  # None (no table line), "fn", "unread", "other", "first" (a headerless run's first line), "orphan"
    first = -1
    seen_header = False

    def orphan(n):
        problems.append(TableProblem(n, ProblemKind.ORPHAN_ROW, "a table row under no header (a blank or prose "
                                                                "line inside a table?)"))

    for n, line in enumerate(lines):
        if not _is_table_line(line):
            if run == "first":
                orphan(first)
            run, names = None, None
            continue
        cs = _cells(line)
        texts = [c.text for c in cs]
        heads = [bare(t).lower() for t in texts]
        if "id" in heads and "status" in heads:
            seen_header = True
            if run == "first":
                orphan(first)
            twice = sorted({h for h in heads if h and heads.count(h) > 1})
            if twice:
                problems.append(TableProblem(n, ProblemKind.DUP_COLUMN, f"the header names {', '.join(twice)} twice"))
                run, names = "unread", None
            else:
                headers.append(n)
                run, names = "fn", heads
            continue
        if run == "fn":
            if is_separator(texts):
                continue
            if len(cs) != len(names):
                problems.append(TableProblem(n, ProblemKind.CELL_COUNT, f"row has {len(cs)} cells, want {len(names)}"))
                continue
            by_name = dict(zip(names, cs))
            bad = [k for k in ("id", "status") if _decorated(by_name[k].text)]
            if bad:
                problems.append(TableProblem(n, ProblemKind.DECORATED,
                                             f"the {' and '.join(bad)} cell is decorated: {by_name[bad[0]].text}"))
                continue
            rows.append(FnRow(bare(by_name["id"].text), n, MappingProxyType(by_name)))
        elif run is None:
            run, first = "first", n
        elif run == "first":
            if is_separator(texts):
                run = "other"
            else:
                orphan(first)
                orphan(n)
                run = "orphan"
        elif run == "orphan":
            orphan(n)
    if run == "first":
        orphan(first)
    lines_of: dict[str, list[int]] = {}
    for r in rows:
        lines_of.setdefault(r.id, []).append(r.line)
    for r in rows:
        others = [x + 1 for x in lines_of[r.id] if x != r.line]
        if others:
            problems.append(TableProblem(r.line, ProblemKind.DUP_ID,
                                         f"{r.id}: duplicate id (also on line {', '.join(map(str, others))})"))
    if not seen_header:
        problems.append(TableProblem(0, ProblemKind.NO_TABLE, "no table with an id and a status column"))
    problems.sort(key=lambda p: p.line)
    return FnTable(tuple(rows), tuple(problems), tuple(headers))


def set_cell(text: str, row: FnRow, name: str, value: str) -> str:
    """`text` with `row`'s `name` cell set to `value` (a pipe in it escaped): only that cell's span changes, its width
    kept when the value fits. FnTableError when the row's table has no such column or `text` no longer holds the
    row as read.

    tags: set, cell, edit, update, replace, row, column, functions table, markdown, escape pipe, width, text, write, in place
    """
    cell = row.cells.get(name)
    if cell is None:
        raise FnTableError((), f"{row.id}: no {name} column")
    lines = text.splitlines(keepends=True)
    raw = lines[row.line] if row.line < len(lines) else ""
    lead = BOM if row.line == 0 and raw.startswith(BOM) else ""
    body = raw[len(lead):].rstrip("\r\n")
    now = {c.start: c for c in _cells(body)}.get(cell.start)
    if now != cell:
        raise FnTableError((), f"{row.id}: line {row.line + 1} no longer holds the row as read")
    value = value.replace("|", "\\|")
    width = cell.end - cell.start
    new = f" {value} " if width <= len(value) + 2 else f" {value}".ljust(width)
    lines[row.line] = lead + body[:cell.start] + new + body[cell.end:] + raw[len(lead) + len(body):]
    return "".join(lines)
