"""The run's rulings file (SKILL.md "Rulings"): numbered, appended, never edited, quoted by number in briefs.

A ruling is one bullet `- <PREFIX><n>[letter] (<when>): <text>`, wrapped lines indented; a letter (K3a) amends Kn.
  py -3 rulings.py add <file> --prefix K [--when "09:08 AM"] "<text>"   appends the next number, prints it
  py -3 rulings.py quote <file> K3 K7 ...                               prints those rulings whole, for a brief
  py -3 rulings.py check <file> [--base <git ref>]                      exit 1: a number used twice, or (with --base)
                                                                        a ruling at the base changed or removed
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HEAD = re.compile(r"^- ([A-Z]+)(\d+)([a-z]?)\b")


@dataclass(frozen=True)
class Ruling:
    """tags: ruling, id, prefix, number, letter, text, typed, rulings file"""
    prefix: str
    n: int
    letter: str
    text: str

    @property
    def id(self) -> str:
        """tags: ruling id, prefix, number, letter, quote key, all at once, rulings, append only"""
        return f"{self.prefix}{self.n}{self.letter}"


def parse(text: str) -> list[Ruling]:
    """Every ruling, its wrapped lines joined; any other line ends one.

    tags: parse, rulings, bullets, wrapped lines, join, regex, read, file
    """
    out: list[Ruling] = []
    open_ = False
    for line in text.splitlines():
        m = HEAD.match(line)
        if m:
            out.append(Ruling(m[1], int(m[2]), m[3], line[2:].strip()))
            open_ = True
        elif open_ and line.startswith("  ") and line.strip():
            last = out[-1]
            out[-1] = Ruling(last.prefix, last.n, last.letter, last.text + " " + line.strip())
        else:
            open_ = False
    return out


def problems(now: list[Ruling], base: list[Ruling] | None = None) -> list[str]:
    """Duplicate ids; with a base, every base ruling must still be there with the same text (append only).

    tags: check, problems, duplicate, append only, changed, removed, base, rulings, gate
    """
    ids = [r.id for r in now]
    out = [f"{i}: number used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    have = {r.id: r.text for r in now}
    for r in base or ():
        if r.id not in have:
            out.append(f"{r.id}: removed (rulings are appended, never removed)")
        elif have[r.id] != r.text:
            out.append(f"{r.id}: changed (amend with a new ruling, e.g. {r.id}a, never edit)")
    return out


def add(path: Path, prefix: str, text: str, when: str = "") -> Ruling:
    """Append the next ruling of `prefix` (its highest number + 1).

    tags: add, append, next number, ruling, write, file, prefix, when
    """
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    n = 1 + max((r.n for r in parse(old) if r.prefix == prefix), default=0)
    line = f"- {prefix}{n}" + (f" ({when})" if when else "") + f": {text.strip()}"
    path.write_text(old + ("" if not old or old.endswith("\n") else "\n") + line + "\n", encoding="utf-8")
    return parse(line)[0]


def at_base(path: Path, ref: str) -> list[Ruling]:
    """The rulings in `path` at git `ref` (none when the file is new there).

    tags: git show, base, ref, rulings, read, history, append only, all at once
    """
    r = subprocess.run(["git", "-C", str(path.parent), "show", f"{ref}:./{path.name}"], capture_output=True,
                       text=True, encoding="utf-8")
    return parse(r.stdout) if r.returncode == 0 else []


def parser() -> argparse.ArgumentParser:
    """The command line's three subcommands.

    tags: parser, argparse, cli, subcommands, add, quote, check, rulings, all at once
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_add = sub.add_parser("add")
    a_add.add_argument("file", type=Path)
    a_add.add_argument("--prefix", required=True)
    a_add.add_argument("--when", default="")
    a_add.add_argument("text")
    a_quote = sub.add_parser("quote")
    a_quote.add_argument("file", type=Path)
    a_quote.add_argument("ids", nargs="+")
    a_check = sub.add_parser("check")
    a_check.add_argument("file", type=Path)
    a_check.add_argument("--base")
    return ap


def quote(have: list[Ruling], ids: list[str]) -> int:
    """Print the named rulings whole; exit 1 naming any missing id.

    tags: quote, print, brief, rulings, ids, missing, exit code, all at once
    """
    by_id = {r.id: r for r in have}
    missing = [i for i in ids if i not in by_id]
    for i in ids:
        if i in by_id:
            print(f"- {by_id[i].text}")
    if missing:
        print("no such ruling: " + ", ".join(missing), file=sys.stderr)
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    """The command line: add, quote or check the rulings file.

    tags: main, cli, command line, rulings, add, quote, check, append only, all at once
    """
    a = parser().parse_args(argv)
    if a.cmd == "add":
        print(add(a.file, a.prefix, a.text, a.when).id)
        return 0
    have = parse(a.file.read_text(encoding="utf-8"))
    if a.cmd == "quote":
        return quote(have, a.ids)
    found = problems(have, at_base(a.file, a.base) if a.base else None)
    print("\n".join(found) or f"RULINGS OK ({len(have)})")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
