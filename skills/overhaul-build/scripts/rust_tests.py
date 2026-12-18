"""Rust integration-test targets: which cargo `--test` target builds a test file, and the name its tests run under.

A test file is either its own root Cargo.toml `[[test]]` target (its tests are named `<fn>`), or a module of a group
target: a `[[test]]` whose root file, in the same directory, declares `mod <file stem>;` (its tests are named
`<file stem>::<fn>`). A derived group root (`group_<area>.rs`) lists no modules: it includes
`$OUT_DIR/test_groups/<dir>/<area>.rs`, which the repo's build.rs writes, declaring every sibling test file of its
area (DERIVED, `member_area`), so two branches adding test files never touch one shared line. Grouping a few thousand
test files into a few targets keeps `cargo clippy --all-targets` and `cargo test --no-run` from checking and linking
one crate per file. A repo may hold these layouts side by side; a test's identity stays `<file>::<fn>` either way, and
callers turn it into the cargo command through `Target`.

It also lists the stub markers (`Marker`, `stub_rows`): a `todo!` or `unimplemented!` call, keyed to a row by the row
id leading its message (`todo!("F150: ...")`); an unkeyed one counts for every row owning its file.

  py -3 rust_tests.py <repo> <test file or stem>...   # per input: <target> <filter> (filter '' = the whole target)
"""
from __future__ import annotations

import os
import posixpath
import re
import sys
import tomllib
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType

import rust_src  # beside this script: the one Rust token scanner

MOD = re.compile(r"^mod (\w+);", re.M)  # a group root's out-of-line child modules (not `pub mod`, not inline ones)
DERIVED = 'include!(concat!(env!("OUT_DIR"), "/test_groups/'  # a derived group root (build.rs writes its modules)
DERIVED_ROOT = re.compile(r"group_(\w+)")  # a derived root's file stem: `group_<area>`
MEMBER_LEAD = "test_"  # what a derived member's stem may start with before its area (`test_r0530` in area r0)
STUB_MACROS = ("todo", "unimplemented")  # a stub marker's macros
STUB_PRINTED = MappingProxyType({"todo": "not yet implemented", "unimplemented": "not implemented"})  # their panics
# A marker in text: a macro call, or the message its panic prints (router.STUB's marker half reads it).
MARKER_TEXT = re.compile("|".join([*(rf"\b{m}!" for m in STUB_MACROS), *map(re.escape, STUB_PRINTED.values())]))
KEYED = ":"  # what may follow the row id leading a marker's message


def member_area(stem: str, areas) -> str | None:
    """The area of the derived group whose member the test file `stem` is: the longest area its stem starts with
    after an optional MEMBER_LEAD (None: no area fits, or `stem` is a group root). The repo's build.rs compiles the
    files by this same rule; a file no area fits stops that build.

    tags: test file, area, derived group, member, longest prefix, stem, rust, build script, classify, group root, lookup @@
    """
    if DERIVED_ROOT.fullmatch(stem):
        return None
    rest = stem.removeprefix(MEMBER_LEAD)
    fits = [a for a in areas if rest.startswith(a)]
    return max(fits, key=len) if fits else None


def derived_include(rel):
    """A derived group root's one `include!` (DERIVED); None for any other file.

    tags: derived group, include macro, root file, rust, build script, generated, path, regex, test group, folder, line @@
    """
    m = DERIVED_ROOT.fullmatch(posixpath.splitext(posixpath.basename(rel))[0])
    folder = posixpath.basename(posixpath.dirname(rel))
    return f'{DERIVED}{folder}/{m.group(1)}.rs"));' if m else None


def strip_derived_include(rel, text):
    """`text` less its derived include (once, its line kept).

    tags: strip, include, derived group, text, remove once, rust, root file, keep line, clean, test group @@
    """
    own = derived_include(rel)
    return text.replace(own, "", 1) if own else text


@dataclass(frozen=True)
class Target:
    """A cargo test target and the module a test file has inside it.

    tags: dataclass, cargo test target, module, rust test file, group target, libtest, test name, own target, name, mapping
    """
    name: str  # the cargo `--test` target
    module: str = ""  # the file's module in a group target; '' when the file is its own target

    def test(self, fn: str) -> str:
        """The libtest name of the file's `fn`: what `--exact` matches and what a run prints.

        tags: libtest name, test name, module path, function, exact match, rust, prefix, cargo test, qualify, filter, printed @@
        """
        return f"{self.module}::{fn}" if self.module else fn

    def fn(self, printed: str) -> str:
        """The file's fn name of a libtest name this target printed (`test` undone).

        tags: function name, libtest name, printed, strip module, undo, rust, parse output, test result, unqualify, cargo test @@
        """
        return printed.removeprefix(f"{self.module}::") if self.module else printed

    @property
    def filter(self) -> str:
        """The libtest filter that runs every test of this file and no other ('' = the whole target).

        tags: libtest filter, module prefix, run one file, cargo test, rust, whole target, test selection, name filter, tests of file @@
        """
        return f"{self.module}::" if self.module else ""


def targets(repo) -> dict[str, Target]:
    """{repo-relative posix path: Target} of every Rust test file the root Cargo.toml builds ({} without one).

    tags: cargo toml, test targets, rust test files, map, path to target, parse toml, group modules, build, workspace, discover, table, test files @@
    """
    repo = Path(repo)
    try:
        conf = tomllib.loads((repo / "Cargo.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    own = {}
    for t in conf.get("test") or []:
        if isinstance(t, dict) and t.get("path") and t.get("name"):
            own[str(t["path"]).replace("\\", "/").removeprefix("./")] = Target(str(t["name"]))
    out = dict(own)
    derived: dict[PurePosixPath, dict[str, str]] = {}  # folder: {area: target}
    for rel, t in own.items():
        try:
            text = (repo / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        folder = PurePosixPath(rel).parent
        if DERIVED in text and (m := DERIVED_ROOT.fullmatch(PurePosixPath(rel).stem)):
            derived.setdefault(folder, {})[m.group(1)] = t.name
        for m in MOD.finditer(text):
            child = str(folder / f"{m.group(1)}.rs")
            if child not in own and (repo / child).is_file():
                out.setdefault(child, Target(t.name, m.group(1)))
    for folder, areas in derived.items():
        for p in sorted((repo / folder).glob("*.rs")):
            child = str(folder / p.name)
            if child not in own and (area := member_area(p.stem, areas)) is not None:
                out.setdefault(child, Target(areas[area], p.stem))
    return out


def target_of(table: dict[str, Target], rel: str) -> Target:
    """`rel`'s Target in `table`; a file it lacks is taken as its own target named after its stem (cargo then names
    the missing target).

    tags: lookup, test target, path, rust, own target, stem, fallback, cargo, table, normalize path, resolve @@
    """
    rel = rel.replace("\\", "/").removeprefix("./")
    return table.get(rel) or Target(PurePosixPath(rel).stem)


def root_of(table: dict[str, Target], rel: str) -> str:
    """The group root file that declares the test file `rel` as a module ('' when `rel` is its own target or no
    target builds it).

    tags: group root, test file, module, declare, lookup, rust, target, table, owner file, find root, parent @@
    """
    t = table.get(rel.replace("\\", "/").removeprefix("./"))
    if t is None or not t.module:
        return ""
    return next((p for p, x in table.items() if x.name == t.name and not x.module), "")


def problem(rel: str, table: dict[str, Target]) -> str:
    """A problem line when the Rust test file `rel` is not built by any test target, else ''.

    tags: validate, rust test file, no target, not built, problem line, cargo, group root, table, missing, diagnostic, orphan test @@
    """
    if rel in table:
        return ""
    stem, folder = PurePosixPath(rel).stem, PurePosixPath(rel).parent
    grouped = {t.name for t in table.values() if t.module}
    roots = sorted(p for p, t in table.items() if not t.module and t.name in grouped and PurePosixPath(p).parent == folder)
    if roots:
        return (f"{rel} is not a cargo test module: declare `mod {stem};` in its area's group root, or (a derived "
                f"root) start its name with the root's area ({', '.join(roots)})")
    return f'{rel} is not a cargo test target: add [[test]] name = "{stem}" path = "{rel}" to the root Cargo.toml'


@dataclass(frozen=True)
class Marker:
    """One stub marker: a `todo!` or `unimplemented!` call (as code, not in a comment or string) of a Rust file.

    tags: stub marker, todo, unimplemented, rust, dataclass, line, path, macro, row id, keyed, unkeyed, placeholder
    """
    path: str  # repo-relative posix path of its file
    line: int  # 1-based
    macro: str  # one of STUB_MACROS
    row: str | None  # the row id that leads its message (KEYED); None: unkeyed, it counts for every row owning its file


def _key(message: str, ids: Collection[str]) -> str | None:
    """The marker grammar: the row id first in the message, `F150: ...` (or `F150 ...`, or `F150` alone); a first word
    that is no row id of `ids` leaves the marker unkeyed."""
    words = message.split(None, 1)
    head = words[0].removesuffix(KEYED) if words else ""
    return head if head in ids else None


def file_markers(rel: str, text: str, ids: Collection[str] = ()) -> tuple[Marker, ...]:
    """The stub markers of the Rust file `rel` (its text `text`), each keyed to a row of `ids` by its message.

    tags: stub markers, todo macro, unimplemented, rust, tokens, scan, row id, keyed, message, find stubs, placeholder, file @@
    """
    toks = rust_src.tokens(text)
    out = []
    for i, (kind, word, line) in enumerate(toks[:-1]):
        if kind == "ident" and word in STUB_MACROS and toks[i + 1][1] == "!":
            arg = toks[i + 3] if i + 3 < len(toks) and toks[i + 2][1] in ("(", "[", "{") else None
            out.append(Marker(rel, line, word, _key(arg[1], ids) if arg and arg[0] == "str" else None))
    return tuple(out)


def rust_stubbed(path) -> bool:
    """True when the Rust file at `path` holds a stub marker.

    tags: stubbed, rust file, todo, unimplemented, predicate, marker, placeholder, check, read file, has stub @@
    """
    p = Path(path)
    return bool(file_markers(p.name, p.read_text(encoding="utf-8", errors="replace")))


def _norm(rel: str) -> str:
    return rel.replace("\\", "/").removeprefix("./")


def tree_files(tree) -> list[str]:
    """The repo-relative posix paths of the Rust files of `tree`, sorted; build output (`target`) and hidden folders
    are not the tree.

    tags: rust files, walk tree, repo relative, sorted, skip target, skip hidden, list, directory, posix paths, source files @@
    """
    tree, out = Path(tree), []
    for folder, dirs, files in os.walk(tree):
        dirs[:] = sorted(d for d in dirs if d != "target" and not d.startswith("."))
        rel = Path(folder).relative_to(tree).as_posix()
        out += [f if rel == "." else f"{rel}/{f}" for f in files if f.endswith(".rs")]
    return sorted(out)


def stub_rows(tree, owners: Mapping[str, Sequence[str]]) -> Mapping[str, tuple[Marker, ...]]:
    """{row id: its stub markers} over every Rust file of `tree`, in one pass (keyed_rows).

    tags: stub markers, rows, tree, rust files, owners, one pass, map, row id, placeholder, scan, ownership @@
    """
    tree = Path(tree)
    return keyed_rows(((rel, (tree / rel).read_text(encoding="utf-8", errors="replace")) for rel in tree_files(tree)),
                      owners)


def keyed_rows(texts: Iterable[tuple[str, str]],
               owners: Mapping[str, Sequence[str]]) -> Mapping[str, tuple[Marker, ...]]:
    """{row id: its stub markers} of the Rust files `texts` (repo-relative path, text): a keyed marker counts for its
    row wherever it sits (another row's file included), an unkeyed one for every row of `owners` ({row id: its
    files}) owning its file. A row with no marker is not a key. land.py reads a landing's files at main through it.

    tags: stub markers, row id, keyed, unkeyed, owners, file ownership, rust, map, texts, landing, group by row, placeholder @@
    """
    held: dict[str, list[str]] = {}  # file: the rows owning it
    for rid, files in owners.items():
        for f in files:
            if rid not in (rows := held.setdefault(_norm(f), [])):
                rows.append(rid)
    out: dict[str, list[Marker]] = {}
    for rel, text in texts:
        for m in file_markers(_norm(rel), text, owners.keys()):
            for rid in [m.row] if m.row else held.get(m.path, ()):
                out.setdefault(rid, []).append(m)
    return MappingProxyType({rid: tuple(ms) for rid, ms in out.items()})


def main(argv: list[str]) -> int:
    """CLI entry: print the cargo target and filter for each Rust test file.

    tags: cli, entry point, rust tests, target name, filter, print, test files, argv, lookup, exit code, command line
    """
    table = targets(argv[1])
    for item in argv[2:]:
        rel = item if item.endswith(".rs") else next((p for p in table if PurePosixPath(p).stem == item), item)
        t = target_of(table, rel)
        print(t.name, t.filter)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
