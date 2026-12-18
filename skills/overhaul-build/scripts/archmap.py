"""The one ARCHITECTURE.md reader: its `## Module <name>` sections as typed Module records, and a heading section's
text by name. Every script that reads a module's paths, deps, public face, shared files, X16 owner lines or Overlaps
reads them here (skill_lint.arch_parsers refuses a second reader). A leaf: it imports nothing beside it, so land,
drive, plan_validate, check_cycles and the other skills can all read through it."""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Mapping

MODULE_HEAD = re.compile(r"^##\s+Module\s*:?\s+(\S+)", re.I)
TOP_HEAD = re.compile(r"^#{1,2}\s")  # a `#` or `##` heading ends a module section; `###` stays inside it
ANY_HEAD = re.compile(r"(#{1,6})\s+(.*)")
API_BULLET = re.compile(r"^\s*[-*]\s+`")
KEY_LINE = re.compile(r"^[\s>*-]*\**\s*(paths|depends on|public|shared|overlaps)\s*\**\s*:\s*\**\s*(.*)$", re.I)
OWNER_LINE = re.compile(r"^[\s>*-]*\**\s*(forbidden[ _-]types|why[ _-]new|capability)\s*\**\s*:\s*(.*)$", re.I)
OVERLAP_ITEM = re.compile(r"`?([\w./-]+\.\w+::\w+)`?")  # `<path>::<Name>`: a type two modules may both define
NO_ENTRY = frozenset({"", "-", "--", "none", "n/a", "na", "tbd", "todo", "?"})  # an empty cell or key, any table
NO_DEPS = ("-", "none")


def under(path: str, pats) -> bool:
    """Whether a repo path lies in one of pats (a file, a directory with or without /, or a glob): the one match of a
    path against a Paths list, a [tiers] list or any other path-pattern setting.

    tags: path, match, pattern, glob, directory, prefix, fnmatch, paths list, tiers, check, boolean, setting
    """
    for p in pats:
        if any(c in p for c in "*?["):
            if fnmatch.fnmatchcase(path, p):
                return True
        elif path == p or path.startswith(p.rstrip("/") + "/"):
            return True
    return False


def derived_paths(name: str) -> tuple[str, ...]:
    """A module's paths when its section declares none: the name itself when it is a path, else src/<name>/.

    tags: module, paths, default, derived, name, src dir, architecture, declared, tuple
    """
    return (name,) if "/" in name else (f"src/{name.replace('.', '/')}/",)


@dataclass(frozen=True)
class Module:
    """One ARCHITECTURE module. `paths` is the declared `Paths:` list when `declared`, else derived_paths(name):
    readers that must not guess (land, plan_validate, check_cycles, the rules gate) read `paths` only when
    `declared`. None for depends_on, public and why means the section has no such line; key_lines maps each key
    present (paths, depends on, public, shared) to its line, 1-based like `line`.

    tags: module, architecture, section, paths, depends on, public, why, declared, key lines, line, dataclass, record
    """
    name: str
    line: int
    paths: tuple[str, ...]
    declared: bool
    depends_on: tuple[str, ...] | None
    public: tuple[str, ...] | None
    shared: tuple[str, ...]
    api: tuple[tuple[int, str], ...]
    stems: tuple[str, ...]
    why: str | None
    capability: str
    overlaps: tuple[str, ...]
    key_lines: Mapping[str, int]

    def named_deps(self) -> tuple[str, ...]:
        """The module names its Depends on line gives, once each, `-` and `none` left out (itself kept).

        tags: module, dependencies, depends on, names, dedupe, none, architecture, list, tuple
        """
        return tuple(dict.fromkeys(d for d in self.depends_on or () if d.lower() not in NO_DEPS))

    def dep_modules(self) -> tuple[str, ...]:
        """The modules this one depends on, itself left out.

        tags: module, dependencies, depends on, other modules, self excluded, architecture, tuple, graph
        """
        return tuple(d for d in self.named_deps() if d != self.name)


@dataclass(frozen=True)
class ArchMap:
    """ARCHITECTURE.md read once: its `## Module` sections in order, each later heading of a name already defined
    (name, line; its lines continue that module), and every Overlaps entry in the file.

    tags: architecture, map, modules, sections, duplicates, overlaps, read once, markdown, dataclass, document
    """
    lines: tuple[str, ...]
    modules: Mapping[str, Module]
    duplicates: tuple[tuple[str, int], ...]
    overlaps: frozenset[str]

    def declared_paths(self) -> dict[str, list[str]]:
        """{module: its declared Paths} for every `## Module` section, [] for one that declares none.

        tags: declared paths, module, architecture, map, dict, section, list, paths
        """
        return {n: list(m.paths) if m.declared else [] for n, m in self.modules.items()}

    def dep_graph(self) -> dict[str, set[str]]:
        """{module: the modules its `Depends on:` line names} for every `## Module` section.

        tags: dependency graph, module, depends on, architecture, map, dict, sets, edges
        """
        return {n: set(m.named_deps()) for n, m in self.modules.items()}

    def modules_of(self, path: str) -> frozenset[str]:
        """The modules whose declared Paths hold `path` (a derived default is a guess, never a claim on a file).

        tags: module, path, owner, declared paths, architecture, lookup, claim, frozenset, find
        """
        return frozenset(n for n, m in self.modules.items() if m.declared and under(path, m.paths))

    def dependents(self, mods) -> frozenset[str]:
        """mods plus every module that depends on one of them, directly or through others (`Depends on:`).

        tags: dependents, transitive, reverse dependencies, modules, depends on, graph, closure, architecture, impact, fixed point
        """
        graph, out = self.dep_graph(), set(mods)
        grew = True
        while grew:
            grew = False
            for m, on in graph.items():
                if m not in out and on & out:
                    out.add(m)
                    grew = True
        return frozenset(out)

    def dependency_path(self, mods, to: str) -> tuple[str, ...]:
        """Why `to` is in dependents(mods): a shortest chain from a module of `mods` to `to`, each module depending on
        the one before (`Depends on:`); () when `to` is not one of them.
        tags: dependency, path, chain, closure, dependents, why, graph, bfs, depends-on, module"""
        graph, came, todo = self.dep_graph(), {m: None for m in sorted(mods)}, sorted(mods)
        while todo and to not in came:
            m = todo.pop(0)
            for d in sorted(n for n, on in graph.items() if m in on and n not in came):
                came[d] = m
                todo.append(d)
        if to not in came:
            return ()
        chain = [to]
        while came[chain[-1]] is not None:
            chain.append(came[chain[-1]])
        return tuple(reversed(chain))

    def section(self, name: str) -> str:
        """The text of the first heading section that names `name` (to the next heading of its level or above), or
        ''. Prompts quote it and drive reads non-module sections (`## Policies`) through it.

        tags: section, heading, text, architecture, markdown, name, extract, policies, prompt, level
        """
        span = self._span(name)
        return "\n".join(self.lines[span[0]:span[1]]).strip() if span else ""

    def module(self, name: str) -> Module:
        """The `## Module <name>` record; for a name no such heading defines, the section that names it read with
        the same key grammar (drive's lookup), or a bare record with the derived paths.

        tags: module, record, section, lookup, architecture, key grammar, fallback, derived paths, heading, get
        """
        if name in self.modules:
            return self.modules[name]
        span = self._span(name)
        return _module(name, span[0] + 1 if span else 0, list(enumerate(self.lines[span[0]:span[1]], span[0] + 1))
                       if span else [])

    def _span(self, name: str) -> tuple[int, int] | None:
        if not name:
            return None
        word = re.compile(rf"(?<![\w./-]){re.escape(name)}(?![\w-])")
        for i, line in enumerate(self.lines):
            m = ANY_HEAD.match(line)
            if m and word.search(m.group(2).replace("`", "")):
                level = len(m.group(1))
                end = next((j for j in range(i + 1, len(self.lines))
                            if (h := re.match(r"(#{1,6})\s", self.lines[j])) and len(h.group(1)) <= level),
                           len(self.lines))
                return i, end
        return None


def items(rest: str) -> list[str]:
    """The comma- or semicolon-separated entries of a key line's value, backticks and bold marks dropped.

    tags: items, split, comma, semicolon, backticks, bold, key line, value, parse, list, markdown, clean
    """
    vals = (x.strip().strip("`").strip() for x in re.split(r"[,;]", rest.strip().strip("*")))
    return [x for x in vals if x]


def _module(name: str, line: int, body: list[tuple[int, str]]) -> Module:
    """A Module from its section's numbered lines (heading excluded). The last line of a key wins."""
    keys: dict[str, int] = {}
    paths = deps = public = why = None
    shared, api, stems, over, capability = [], [], [], [], ""
    for n, text in body:
        if API_BULLET.match(text):
            api.append((n, text.strip()))
        m = OWNER_LINE.match(text)
        if m:  # X16: the type stems only this owner may define, why no existing owner fits, what it does
            key, rest = m.group(1).lower(), re.sub(r"^\*\*\s*", "", m.group(2).strip())  # `**X:** a`: drop the bold
            if key.startswith("forbidden"):
                stems += [x.strip("`\"' ") for x in re.split(r"[,;\s]+", rest.strip("[]")) if x.strip("`\"' ")]
            elif key.startswith("why"):
                why = "" if rest.lower() in NO_ENTRY else rest
            else:
                capability = rest
            continue
        m = KEY_LINE.match(text)
        if not m:
            continue
        key, vals = m.group(1).lower(), items(m.group(2))
        if key == "overlaps":
            over += OVERLAP_ITEM.findall(m.group(2))
            continue
        keys[key] = n
        if key == "paths":
            paths = vals
        elif key == "public":
            public = vals
        elif key == "shared":
            shared = vals
        elif vals:
            deps = [] if [x.lower() for x in vals] in (["-"], ["none"]) else vals
    return Module(name, line, tuple(paths) if paths else derived_paths(name), bool(paths),
                  None if deps is None else tuple(deps), None if public is None else tuple(public), tuple(shared),
                  tuple(api), tuple(stems), why, capability, tuple(over), MappingProxyType(keys))


@lru_cache(maxsize=16)
def read(text: str) -> ArchMap:
    """ARCHITECTURE.md text as an ArchMap. A heading repeated later continues its module (its last key line wins).

    tags: read, parse, architecture, markdown, modules, headings, key lines, overlaps, duplicates, text, sections, map
    """
    lines, heads, dups, over = tuple(text.splitlines()), [], [], set()
    bodies: dict[str, list[tuple[int, str]]] = {}
    cur = None
    for n, line in enumerate(lines, 1):
        m = KEY_LINE.match(line)
        if m and m.group(1).lower() == "overlaps":
            over.update(OVERLAP_ITEM.findall(m.group(2)))
        m = MODULE_HEAD.match(line)
        if m:
            name = m.group(1).strip("`:*")
            if name in bodies:
                dups.append((name, n))
                cur = bodies[name]
            else:
                heads.append((name, n))
                cur = bodies[name] = []
            continue
        if TOP_HEAD.match(line):
            cur = None
        if cur is not None:
            cur.append((n, line))
    mods = {name: _module(name, n, bodies[name]) for name, n in heads}
    return ArchMap(lines, MappingProxyType(mods), tuple(dups), frozenset(over))
