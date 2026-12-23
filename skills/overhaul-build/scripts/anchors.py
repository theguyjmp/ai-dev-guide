"""anchors.py: planned tests are anchors (overhaul v3), and the one test lister. Python standard library, plus the
skill modules of LISTER_MODULES.

    py -3 anchors.py --repo R --base <main sha> --head <branch sha> [--functions spec/FUNCTIONS.md] [--plan <sha>]

A test file (under tests/, named test_*.py or *_test.py, or any .rs file there) is an anchor, which a builder branch
may not modify, rename or delete, when it exists in the plan commit, when it is on --base and an acceptance cell of the
FUNCTIONS file at --base names it, or when a `plan:` commit before --base touched it (rolling plans add phases in later
plan commits). New test files are fine. The plan commit is overhaul.toml [probe] plan_commit at --base, else the first
commit that added the FUNCTIONS file. Prints each touched anchor and exits 1, or exits 0.
land.py calls touched_anchors() for every land, polish and probe fix included.

Kind is the one typed test kind (BUILTIN: cargo and python; kinds() adds overhaul.toml's [kinds.<name>]): its anchor
scope (is_test), acceptance location (accepts) and property file; kind_of_path, acceptance_kind, kind_of_item,
row_class and kind_of_row read them. test_fns(rel, text, read, kinds) lists a test file by its kind's lister (LISTERS).
cargo_fns lists the test fns of a Rust test file as cargo names them (TestFn), under a closed grammar:
the shapes it can name exactly are listed, every other shape raises ListerError with its class (R1-R5), never a guess.
`read` (dir_reader) gives the text of a helper module a test file declares (`mod entry;`), which the lister judges too,
with every module file the helper declares in turn. A test fn under a platform cfg lists with it (TestFn.platform);
host_os and compiled_out are the one answer to which listed tests a host compiles out (their proof: no verdict).
helper_fns judges a helper module file on its own (a harness's file below a test dir's top level), and entry_module
names the file a derived group root's `mod entry;` loads. split_item and test_file are the one split of a test item.
"""
from __future__ import annotations

import argparse
import ast
import json
import posixpath
import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Protocol

import rust_src  # beside this script: the one Rust token and item scanner (read only inside test_fns)
import rust_tests  # beside this script: the one rule of which include! a test file may hold

# every skill module anchors reads (the lister's scanners; entry_match and fntable inside row_class and
# acceptance_items; index_api inside stub_index, with the modules its CLI reads, tracelog its --find SEARCH event):
# its code identity
LISTER_MODULES = ("anchors", "rust_src", "rust_tests", "entry_match", "fntable", "index_api", "archmap", "vocab",
                  "tracelog", "drivelock", "tags")


def git(repo, *args):
    """Run a git command in a repo and return its stdout, or empty text on failure.

    tags: git, run, subprocess, repo, stdout, command, read, shell, wrapper, empty on failure, version control
    """
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    return p.stdout if p.returncode == 0 else ""


def plan_commit(repo, base, functions="spec/FUNCTIONS.md"):
    """overhaul.toml [probe] plan_commit at base, else the first commit that added FUNCTIONS (fail closed: a failed
    git call raises AnchorsGitError, an overhaul.toml that does not parse JudgeConfigError).

    tags: plan, commit, base, git log, functions, spec, first commit, pinned, overhaul config, fail closed, revision, lookup
    """
    pinned = str((toml_at(repo, base, "overhaul.toml").get("probe") or {}).get("plan_commit") or "").strip()
    if pinned:
        return pinned
    added = git_checked(repo, "log", "--diff-filter=A", "--format=%H", "--reverse", base, "--", functions).split()
    return added[0] if added else ""


def scope_dirs(kinds=None) -> list[str]:
    """The dirs every kind's anchor scope sits under (its dirs and property dir), as a git pathspec.

    tags: scope, directories, test dirs, anchor, pathspec, kinds, property dir, sorted, git, list, paths
    """
    return sorted({d for k in (BUILTIN if kinds is None else kinds).values() for d in (*k.dirs, k.property_dir)})


def named_tests(text: str, kinds=None) -> set[str]:
    """Test paths FUNCTIONS names anywhere in its text (`<path>::`), outside fntable on purpose: a superset of the
    acceptance cells (prose and other tables included), so an anchor is never missed; a path in a kind's scope dirs
    with its suffix (the built-ins: tests/**.py, tests/**.rs).

    tags: test, paths, functions, spec, regex, extract, acceptance, anchor, scan text, suffix, directories, find
    """
    out = set()
    for k in (BUILTIN if kinds is None else kinds).values():
        dirs = "|".join(re.escape(d) for d in (*k.dirs, k.property_dir))
        out.update(re.findall(rf"((?:{dirs})/[\w./-]+{re.escape(k.suffix)})::", text))
    return out


def planned_tests(repo, base, functions="spec/FUNCTIONS.md", plan="", kinds=None):
    """Every anchor at base under `kinds` (BUILTIN when None): the plan commit's test files, the test files on base
    that FUNCTIONS at base names in an acceptance cell, and the test files any `plan:` commit up to base touched.

    tags: planned, test files, anchor, plan commit, base, acceptance cell, git ls-tree, plan commits, collect, set, spec, tests
    """
    plan, scope = plan or plan_commit(repo, base, functions), scope_dirs(kinds)
    files = lambda rev: set(git_checked(repo, "ls-tree", "-r", "--name-only", rev, "--", *scope).splitlines())  # noqa: E731
    planned = files(plan) if plan else set()
    planned |= files(base) & named_tests(show_at(repo, base, functions) or "", kinds)
    planned |= set(git_checked(repo, "log", "--format=", "--name-only", "-E", "--grep=^plan:", base, "--", *scope).split())
    return {p for p in planned if is_test(p, BUILTIN if kinds is None else kinds)}


def touched_anchors(repo, base, head, functions="spec/FUNCTIONS.md", plan="", kinds=None):
    """Planned test files the branch head modifies, renames or deletes relative to base.

    tags: anchor, modified, deleted, renamed, git diff, branch, head, base, planned tests, detect, protect, test files
    """
    planned = planned_tests(repo, base, functions, plan, kinds)
    if not planned:
        return []
    out = []
    for line in git(repo, "diff", "--name-status", "-M", f"{base}...{head}").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0][:1] in "MDR" and parts[1] in planned:
            out.append(parts[1])
    return sorted(set(out))


class HeldWhy(StrEnum):
    """Why a landed row waits unproven (state `held`): the one held-reason type, engine-owned (ruling N1). land.py's
    `held`, the harness's RowProof.HELD, J6 and C3 type theirs with it; a new reason is a member here, never a type.

    tags: held, reason, enum, unproven, row, landed, inputs, no verdict, helpers, stub, deps, state, type
    """
    INPUTS = "inputs"  # a judge input changed, the inputs named
    NO_VERDICT = "no_verdict"  # a proof test not reported passed, its ids and whys named
    HELPERS = "helpers"  # C3: a helper the proof tests load is not proven yet
    STUB = "stub"  # PB12 term 1 (N48): a stub marker keyed to the row is still in the tree, its path:line named
    DEPS = "deps"  # PB18 term 2: a dep is not proven (`needs: stub` deps included, N2), the deps named


def held_reason_types(text):
    """(line, name) of each enum class in Python source `text` with an INPUTS member: a held-reason type, which only
    HeldWhy may be. The skill's and the harness's tests scan their code with it (no second reason type, N1a).

    tags: held, reason, enum, scan, source, ast, python, parse, find classes, duplicate type, check, inputs member
    """
    def names(node):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        return {t.id for t in targets if isinstance(t, ast.Name)}

    return [(c.lineno, c.name) for c in ast.walk(ast.parse(text)) if isinstance(c, ast.ClassDef)
            and any((b.id if isinstance(b, ast.Name) else getattr(b, "attr", "")).endswith("Enum") for b in c.bases)
            and any("INPUTS" in names(s) for s in c.body)]


class IgnoreWhen(StrEnum):
    """Say when a test's ignore attribute applies: never, always or off one host.

    tags: ignore, enum, skip, test, never, always, off host, platform, attribute, rust, condition
    """
    NEVER = "never"
    ALWAYS = "always"
    OFF_HOST = "off_host"  # ignored on a host where its cfg holds


class CfgOp(StrEnum):
    """Kinds of cfg predicate: a bare name, a key with value, or a negation.

    tags: cfg, operator, enum, name, key, not, predicate, rust, attribute, platform, condition
    """
    NAME = "name"  # `windows`
    KEY = "key"  # `target_os = "linux"`
    NOT = "not"


# Rust's target_os values whose target family is unix (rustc --print cfg); a host is named by its target_os
UNIX_OS = frozenset({"linux", "macos", "ios", "android", "freebsd", "netbsd", "openbsd", "dragonfly", "solaris", "illumos"})
CFG_NAMES = {"windows": lambda os: os == "windows", "unix": lambda os: os in UNIX_OS}  # each name's value on a host
CFG_KEYS = {"target_os": lambda value, os: value == os}  # each key's value on a host
HOSTS = {"win32": "windows", "linux": "linux", "darwin": "macos"}  # sys.platform -> target_os (FreeBSD: by prefix)


def host_os(platform: str = sys.platform) -> str:
    """The target_os of a host from its sys.platform; ValueError for a host no cfg value is known for.

    tags: host, operating system, platform, detect, windows, linux, macos, target os, sys platform, name, current
    """
    os_ = HOSTS.get(platform) or ("freebsd" if platform.startswith("freebsd") else "")
    if not os_:
        raise ValueError(f"no target_os known for the host platform {platform!r}")
    return os_


@dataclass(frozen=True)
class Cfg:
    """A cfg predicate the grammar allows. A widening adds one op, name or key with its `on`, so `on` stays total.

    tags: cfg, predicate, rust, attribute, platform, evaluate, name, key, negation, target os, condition, parse tree, dataclass
    """
    op: CfgOp
    name: str = ""
    args: tuple[Cfg, ...] = ()
    value: str = ""  # a KEY's string

    def on(self, os: str) -> bool:
        """Tell whether this cfg predicate holds on a host of the given operating system.

        tags: cfg, evaluate, predicate, target os, host, platform, negation, name, key, check, boolean, holds
        """
        if self.op is CfgOp.NAME:
            return CFG_NAMES[self.name](os)
        return CFG_KEYS[self.name](self.value, os) if self.op is CfgOp.KEY else not self.args[0].on(os)

    @property
    def text(self) -> str:  # for messages only
        """Render this cfg predicate as the source text used in messages.

        tags: cfg, render, format, text, string, predicate, message, display, negation, key value, describe
        """
        if self.op is CfgOp.NOT:
            return f"not({self.args[0].text})"
        return self.name if self.op is CfgOp.NAME else f'{self.name} = "{self.value}"'


@dataclass(frozen=True)
class CfgGrammar:
    """The predicates one attribute position allows: its names, its keys, and whether `not(..)` wraps them.

    tags: cfg, grammar, names, keys, negation, allowed, attribute, position, predicate, rust, rules, parse
    """
    names: frozenset[str]
    keys: frozenset[str] = frozenset()
    negation: bool = False


IGNORE_CFG = CfgGrammar(frozenset({"windows"}), negation=True)  # A3: `#[cfg_attr(<cfg>, ignore = "..")]`
PLATFORM_CFG = CfgGrammar(frozenset({"windows", "unix"}), frozenset({"target_os"}))  # P1: `#[cfg(<platform>)]` (ruling 12)


@dataclass(frozen=True)
class Ignore:
    """Hold a test's ignore rule: when it applies and the cfg it depends on.

    tags: ignore, skip, test, attribute, rust, cfg, off host, never, always, validate, dataclass, platform, rule
    """
    when: IgnoreWhen
    cfg: Cfg | None = None  # set exactly when OFF_HOST

    def __post_init__(self):
        if (self.cfg is None) == (self.when is IgnoreWhen.OFF_HOST):
            raise ValueError(f"Ignore({self.when}) takes a cfg exactly when off_host")

    def runs_on(self, os: str) -> bool:
        """Tell whether the test runs on a host of the given operating system.

        tags: ignore, runs, test, host, platform, operating system, skip, off host, cfg, check, boolean, execute
        """
        return self.when is IgnoreWhen.NEVER or (self.when is IgnoreWhen.OFF_HOST and not self.cfg.on(os))


@dataclass(frozen=True)
class TestFn:
    """A test fn as cargo names it: `path` inside the file's module (the fn's name under this grammar), `id` =
    `rel::path`, `span` = (line, end_line), `proptest`: the fn sits in a `proptest!` block, `platform`: the cfg of
    its `#[cfg(..)]` (P1), None when every host compiles it.

    tags: test, function, cargo, rust, id, path, span, line range, proptest, platform, cfg, ignore, record, name, lister
    """
    path: str
    id: str
    ignore: Ignore
    span: tuple[int, int]
    proptest: bool
    platform: Cfg | None = None

    def compiled_on(self, os: str) -> bool:
        """Whether a host of target_os `os` compiles this test; where it does not, its proof is no verdict.

        tags: compiled, host, platform, cfg, test, target os, verdict, build, check, boolean, rust, conditional compile
        """
        return self.platform is None or self.platform.on(os)


class ListerError(ValueError):
    """A test file the lister cannot name exactly; str() is its one line.

    tags: error, lister, test file, exception, parse failure, refuse, grammar, message, reason, rel path, value error
    """

    def __init__(self, rel: str, reason: str):
        super().__init__(f"test lister: {rel}: {reason}")
        self.rel, self.reason = rel, reason


TESTS = "tests/"  # the built-in kinds' anchor scope
ACCEPTANCE = "tests/acceptance/"  # where a built-in kind's acceptance item sits: code in BUILTIN, not a data field
ACCEPT_PATH = r"[\w./-]+"  # an acceptance item's path characters (plan_validate's ACCEPT path half)
PREFIX = re.compile(r"[a-z][a-z0-9-]*")  # a kind's name and an entry prefix (entry_match.parse_entry's token)
VERB_PREFIXES = ("cli", "http", "lib")  # the verb class: a row with one is code, tested by a built-in kind
CLASSLESS_PREFIXES = ("ui", "gui")  # prefixes the grammar knows that no built-in kind tests (NoClass unless declared)
KIND_FIELDS = ("suffix", "dirs", "property_dir", "property_name", "entries")  # exactly the data of [kinds.<name>]


def _under(path: str, dirs) -> bool:
    return any(path.startswith(d + "/") for d in dirs)


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


@dataclass(frozen=True)
class Kind:
    """A test kind: files of `suffix` under `dirs` (acceptance and other tests) and `property_dir` (its property
    files, named `property_name` with `{id}`), and the entry prefixes of the rows it tests (`entries`). Frozen and
    hashable: a reader keys a cache on the kinds it lists under.

    tags: kind, test, suffix, dirs, property dir, entries, anchor scope, acceptance, frozen, hashable, dataclass, language, runner, config
    """
    name: str
    suffix: str
    dirs: tuple[str, ...]
    property_dir: str
    property_name: str
    entries: tuple[str, ...]

    def is_test(self, path: str) -> bool:
        """The anchor scope: a file of the kind's suffix under its dirs or its property dir, any depth.

        tags: test, file, anchor scope, suffix, directory, kind, check path, boolean, property dir, classify, match
        """
        return path.endswith(self.suffix) and _under(path, (*self.dirs, self.property_dir))

    def accepts(self, path: str) -> bool:
        """Where an acceptance item of the kind may sit: under its dirs with its suffix, never its property dir (a
        census is no acceptance test), and no `..` part (the one `..` refusal, for every kind).

        tags: accept, acceptance, test, location, suffix, directory, dotdot, refuse, path, kind, check, boolean, validate
        """
        return self._accepted(path) and ".." not in path.split("/")

    def _accepted(self, path: str) -> bool:
        return path.endswith(self.suffix) and _under(path, self.dirs) and not _under(path, (self.property_dir,))


@dataclass(frozen=True)
class BuiltinKind(Kind):
    """A kind the skill spells in code (cargo, python): its scope and acceptance dir are today's rules, not data;
    `test_name` is its file-name rule inside tests/.

    tags: builtin kind, cargo, python, test name, tests dir, scope, acceptance dir, file name rule, subclass, language
    """
    test_name: Callable[[str], bool] = field(default=lambda name: True, compare=False, repr=False)

    def is_test(self, path: str) -> bool:
        """Tell whether a path is a test file of this built-in kind.

        tags: test, file, builtin kind, tests dir, name rule, suffix, check path, boolean, classify, match
        """
        name = path.rsplit("/", 1)[-1]
        return path.startswith(TESTS) and name.endswith(self.suffix) and self.test_name(name)

    def _accepted(self, path: str) -> bool:
        return re.fullmatch(re.escape(ACCEPTANCE) + ACCEPT_PATH + re.escape(self.suffix), path) is not None


CARGO, PYTHON = "cargo", "python"  # the built-in kinds' names: spelt here once, read as anchors.CARGO / PYTHON
BUILTIN: Mapping[str, Kind] = MappingProxyType({k.name: k for k in (
    BuiltinKind(CARGO, ".rs", ("tests",), "tests/property", "test_{id}", ()),
    BuiltinKind(PYTHON, ".py", ("tests",), "tests/property", "test_{id}", (),
                lambda name: name.startswith("test_") or name.endswith("_test.py")),
)})  # verb rows reach a built-in kind through their acceptance paths (kind_of_row), so `entries` is empty


class KindError(ListerError):
    """A kind set or a path the kinds cannot name: `[kinds]` of overhaul.toml refused, or a file of no kind (or of a
    kind with no lister) given to the lister.

    tags: error, kind, refuse, config, overhaul toml, kinds table, exception, path, no lister, lister error, invalid
    """


def kinds(conf) -> Mapping[str, Kind]:
    """{name: Kind}: BUILTIN plus each `[kinds.<name>]` of the parsed overhaul.toml `conf`, holding exactly
    KIND_FIELDS; KindError (rel `overhaul.toml`) for a set the rules refuse.

    tags: kinds, parse, validate, overhaul toml, config, declared, builtin, merge, suffix, dirs, overlap, refuse, entries, table, mapping
    """
    out, table = dict(BUILTIN), (conf or {}).get("kinds") or {}

    def refuse(name, reason):
        raise KindError("overhaul.toml", f"[kinds.{name}]: {reason}")

    if not isinstance(table, dict):
        raise KindError("overhaul.toml", "[kinds] is not a table")
    owners = {}
    for name, sec in table.items():
        if name in BUILTIN:
            refuse(name, "a built-in kind, spelt in the skill; delete the section")
        if not PREFIX.fullmatch(name) or not isinstance(sec, dict):
            refuse(name, "want a lower-case name and a table")
        if sorted(sec) != sorted(KIND_FIELDS):
            refuse(name, f"want exactly the fields {', '.join(KIND_FIELDS)}")
        suffix, dirs, pdir, pname, entries = (sec[f] for f in KIND_FIELDS)
        if not all(isinstance(v, str) for v in (suffix, pdir, pname)) or not isinstance(dirs, list) \
                or not isinstance(entries, list) or not all(isinstance(v, str) for v in (*dirs, *entries)):
            refuse(name, "suffix, property_dir and property_name are strings, dirs and entries lists of strings")
        if not suffix.startswith(".") or any(suffix.endswith(k.suffix) for k in BUILTIN.values()):
            refuse(name, f"suffix {suffix!r} is no suffix of its own (a built-in suffix ends it)")
        dirs = tuple(d.strip("/") for d in dirs)
        pdir = pdir.strip("/")
        for d in (*dirs, pdir):
            if not d or d == "." or ".." in d.split("/") or ":" in d or "\\" in d:
                refuse(name, f"dir {d!r} is not a relative repo path")
            if any(_overlap(d, b) for k in BUILTIN.values() for b in k.dirs):
                refuse(name, f"dir {d!r} is inside the built-in scope {TESTS}")
            for other in out.values():
                if other.name not in BUILTIN and any(_overlap(d, o) for o in (*other.dirs, other.property_dir)):
                    refuse(name, f"dir {d!r} overlaps [kinds.{other.name}]'s")
        if not dirs:
            refuse(name, "dirs is empty")
        if pname.count("{id}") != 1 or "/" in pname or {"{", "}"} & set(pname.replace("{id}", "")):
            refuse(name, f"property_name {pname!r} wants exactly one {{id}} and no /")
        for e in entries:
            if not PREFIX.fullmatch(e) or e in VERB_PREFIXES:
                refuse(name, f"entry prefix {e!r} is not a declared prefix (the verb class "
                             f"{', '.join(VERB_PREFIXES)} is code)")
            if e in owners:
                refuse(name, f"entry prefix {e!r} is [kinds.{owners[e]}]'s")
            owners[e] = name
        out[name] = Kind(name, suffix, dirs, pdir, pname, tuple(entries))
    return MappingProxyType(out)


def known_prefixes(kinds: Mapping[str, Kind] = BUILTIN) -> frozenset[str]:
    """The entry prefixes a row may carry under `kinds`: the verb class, the classless ones and every kind's entries;
    entry_match.parse_entry refuses any other (KindError).

    tags: prefix, entry, row, verb, classless, kinds, known, set, parse entry, allowed, frozenset
    """
    return frozenset((*VERB_PREFIXES, *CLASSLESS_PREFIXES, *(e for k in kinds.values() for e in k.entries)))


def source_kind(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind whose product source `path` is: a file of its suffix outside tests/ and every kind's test scope; None
    for any other path. ROW_SRC and SOURCE read it (N38: the kinds name the source suffixes, never a hard-coded one).

    tags: source, kind, suffix, path, product code, not test, classify, longest suffix, language, lookup
    """
    if path.startswith(TESTS) or any(k.is_test(path) for k in kinds.values()):
        return None
    return max((k for k in kinds.values() if path.endswith(k.suffix)), key=lambda k: len(k.suffix), default=None)


def kind_of_path(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind whose anchor scope (Kind.is_test) admits `path`, else None.

    tags: kind, path, anchor scope, test, classify, lookup, language, is test, find, none
    """
    return next((k for k in kinds.values() if k.is_test(path)), None)


def acceptance_kind(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind whose acceptance location (Kind.accepts) admits `path`, else None.

    tags: acceptance, kind, path, location, classify, lookup, test, find, accepts, none
    """
    return next((k for k in kinds.values() if k.accepts(path)), None)


def kind_of_item(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind of a file an acceptance cell or the lister names: acceptance_kind, else kind_of_path.

    tags: kind, item, acceptance cell, lister, test file, classify, lookup, path, fallback, find
    """
    return acceptance_kind(path, kinds) or kind_of_path(path, kinds)


def is_test(path, kinds=BUILTIN):
    """A test file: one any kind's anchor scope admits (Kind.is_test); the built-ins: tests/**/test_*.py or
    tests/**/*_test.py, or any tests/**.rs (cargo test targets and helpers).

    tags: test, file, path, check, anchor, kinds, boolean, classify, pytest, cargo, tests dir, detect
    """
    return kind_of_path(path, kinds) is not None


def acceptance_items(cell: str) -> list[str]:
    """The items of an acceptance cell: each `;` part bare (fntable.bare), empties dropped. The one split of a cell.

    tags: acceptance, cell, split, items, semicolon, parse, tests, row, spec, list, bare
    """
    import fntable  # inside: anchors also imports beside the scanner modules alone (an older kit)
    return [b for x in cell.split(";") if (b := fntable.bare(x))]


@dataclass(frozen=True)
class Verb:
    """A row whose entry is of the verb class (cli, http, lib, or prefix-less): code, tested by a built-in kind.

    tags: verb, row, entry, prefix, cli, http, lib, class, built-in kind, dataclass, function row
    """
    prefix: str


@dataclass(frozen=True)
class Declared:
    """A row whose entry prefix a declared kind claims (its `entries`).

    tags: declared, row, entry, prefix, kind, custom, claim, class, dataclass, function row
    """
    kind: Kind


@dataclass(frozen=True)
class NoClass:
    """A row whose entry prefix is known (CLASSLESS_PREFIXES) but neither the verb class nor any kind claims.

    tags: no class, row, entry, prefix, classless, known, unclaimed, dataclass, function row
    """
    prefix: str


RowClass = Verb | Declared | NoClass


PART_SUFFIX = re.compile(r"[a-z]+\d*")  # what a planned part adds to its ROADMAP row's id: R5614a, RS33.2ab, R5721b1


def planned_from(spec_id: str, roadmap_ids) -> str | None:
    """The ROADMAP row (of the id set `roadmap_ids`) a FUNCTIONS row `spec_id` is credited to (plan B2): the longest
    one it equals or extends by PART_SUFFIX (R1232a of R1232; of R1232a itself when that is a row too); None when
    none.

    tags: planned, roadmap, row, id, spec, suffix, longest match, credit, part suffix, map, lookup, plan
    """
    cuts = (k for k in range(len(spec_id), 0, -1) if k == len(spec_id) or PART_SUFFIX.fullmatch(spec_id, k))
    return next((spec_id[:k] for k in cuts if spec_id[:k] in roadmap_ids), None)


def row_class(row, kinds: Mapping[str, Kind] = BUILTIN) -> RowClass:
    """The class of a FUNCTIONS row (a mapping with an `entry` cell), from entry_match.parse_entry only; KindError for
    an entry prefix no kind knows (NoClass: a known prefix no kind claims).

    tags: row, class, entry, prefix, verb, declared, classify, function row, kind, parse entry, refuse, lookup
    """
    import entry_match  # inside: it imports anchors back, and anchors imports beside the scanner modules alone
    prefix = entry_match.parse_entry(row.get("entry", ""), kinds).prefix
    if prefix in VERB_PREFIXES:
        return Verb(prefix)
    return next((Declared(k) for k in kinds.values() if prefix in k.entries), NoClass(prefix))


def kind_of_row(row, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """A Declared row's kind; a Verb row's built-in kind its acceptance items name (kind_of_item of each item's file),
    None for none or two; None for NoClass. KindError as row_class.

    tags: row, kind, acceptance, entry, declared, verb, classify, test file, builtin, lookup, function row
    """
    cls = row_class(row, kinds)
    if isinstance(cls, Declared):
        return cls.kind
    if isinstance(cls, NoClass):
        return None
    found = {kind_of_item(test_file(i), kinds) for i in acceptance_items(row.get("acceptance", "")) if "::" in i}
    return found.pop() if len(found) == 1 and None not in found and next(iter(found)).name in BUILTIN else None


def property_file(fid, kind: Kind = BUILTIN[PYTHON]):
    """The plan's property file for function `fid` under `kind`: <property_dir>/<property_name with {id} = slug>
    <suffix>, slug lower-case with other runs `_` (F01 -> tests/property/test_f01.py; cargo .rs). A `kind` that is
    not a Kind (a suffix `str`, say) is refused with KindError, never read as a suffix.

    tags: property, file, test, plan, function id, slug, path, template, kind, suffix, name, build path
    """
    if not isinstance(kind, Kind):
        raise KindError(str(fid), f"property_file takes a Kind, not {kind!r}")
    slug = re.sub(r"[^a-z0-9]+", "_", fid.lower()).strip("_")
    return f"{kind.property_dir}/{kind.property_name.format(id=slug)}{kind.suffix}"


def row_property(fid, acceptance, kinds: Mapping[str, Kind] = BUILTIN) -> str:
    """A row's property file under the kind its first acceptance item names ("" for none): land's and the
    selector's one rule.

    tags: row, property, file, acceptance, kind, first item, function id, path, selector, land, lookup
    """
    kind = kind_of_item(test_file(acceptance[0]), kinds) if acceptance else None
    return property_file(fid, kind) if kind else ""


def parse_cfg(toks, a, b, grammar: CfgGrammar = IGNORE_CFG) -> Cfg | None:
    """The Cfg of the predicate toks[a:b], or None for a predicate outside `grammar` (the position's).

    tags: parse, cfg, predicate, tokens, rust, attribute, grammar, not, key, value, name, recursive, platform
    """
    if b == a + 1 and toks[a][0] == "ident" and toks[a][1] in grammar.names:
        return Cfg(CfgOp.NAME, toks[a][1])
    if b == a + 3 and toks[a][0] == "ident" and toks[a][1] in grammar.keys and toks[a + 1][1] == "=" \
            and toks[a + 2][0] == "str":
        return Cfg(CfgOp.KEY, toks[a][1], value=toks[a + 2][1])
    if grammar.negation and b - a >= 4 and toks[a][:2] == ("ident", "not") and toks[a + 1][1] == "(" \
            and rust_src.match_close(toks, a + 1) == b - 1:
        inner = parse_cfg(toks, a + 2, b - 1, grammar)
        return Cfg(CfgOp.NOT, args=(inner,)) if inner else None
    return None


def compiled_out(read: Reader, items, os: str) -> dict[str, Cfg]:
    """{test id: its platform} of each listed test of `items` (Rust test ids `<file>::<name>`, or a file for all its
    fns) that a host of target_os `os` does not compile: a run there proves nothing, so its verdict is none (ruling 12).
    Other items (Python, unread, unlisted) are not this function's; ListerError for a refused file.

    tags: compiled out, platform, cfg, rust, test, host, target os, verdict, no verdict, id, items, skip, lister, dict
    """
    out, files = {}, {}
    for item in dict.fromkeys(items):
        rel, rest = split_item(item)
        if not rel.endswith(".rs") or (text := read(rel)) is None:
            continue
        if rel not in files:
            files[rel] = test_fns(rel, text, read)
        out.update({f.id: f.platform for f in files[rel] if (not rest or f.id == item) and not f.compiled_on(os)})
    return out


def split_item(item: str) -> tuple[str, str]:
    """A test item's file half and the rest after its first `::` (a test file path holds no `::`).

    tags: split, test item, file, path, double colon, partition, name, parse, id, tuple
    """
    file, _, rest = item.partition("::")
    return file, rest


def test_file(item: str) -> str:
    return split_item(item)[0]


CLASSES = ("R1", "R2", "R3", "R4", "R5")  # refusal classes; a file reports its first problem of the first class
N1_DERIVES = {"Debug", "Deserialize", "PartialEq"}
N1_NAMES = {"serde", "expect"}  # outer attributes allowed on any item but a test fn
MOD_PATH = re.compile(r"\.\./[\w-]+/(\w+)/mod\.rs")  # the one `#[path]` of a `mod <name>;`: `../<d>/<name>/mod.rs`
# M1: the attributes a helper module may hold: rustc built-ins that add no test (`derive` adds trait impls only)
HELPER_ATTRS = {"allow", "expect", "warn", "deny", "cfg", "derive", "doc", "inline", "must_use", "repr"}
Reader = Callable[[str], "str | None"]  # a repo file's text by its repo-relative path, None when there is none


def dir_reader(root) -> Reader:
    """The Reader of the files under the directory `root` (a checkout or a copy of one).

    tags: reader, directory, files, read, checkout, text, path, root, closure, utf-8, load, filesystem
    """
    def read(rel: str) -> str | None:
        p = Path(root) / rel
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
    return read


def test_fns(rel: str, text: str, read: Reader | None = None, kinds: Mapping[str, Kind] = BUILTIN) -> list[TestFn]:
    """The test fns of the test file `rel` (its text `text`), in source order, by the lister of its kind
    (kind_of_item under `kinds`, LISTERS by the kind's name); KindError for a file of no kind or of a kind with no
    lister. `read` gives the text of a file the listed one loads (a Rust helper module)."""
    kind = kind_of_item(rel, kinds)
    lister = LISTERS.get(kind.name) if kind else None
    if lister is None:
        raise KindError(rel, "a file of no test kind" if kind is None else f"kind {kind.name} has no test lister")
    return lister(rel, text, read)


def cargo_fns(rel: str, text: str, read: Reader | None = None) -> list[TestFn]:
    """The test fns of the Rust test file `rel`, in source order, as cargo names them; ListerError for any shape
    outside the grammar (rows F1-F2, M1, T1-T2, P1, A1-A3, N1; refusals R1-R5). `read` gives the text of each helper
    module a member declares (row M1); with no reader a member's `mod` is refused (R3).

    tags: cargo, rust, test, functions, lister, parse, tokens, grammar, attributes, helper module, refuse, source order, list, ids
    """
    toks = rust_src.tokens(rust_tests.strip_derived_include(rel, text))
    return _Walk(rel, toks, rust_tests.derived_include(rel) is not None, read).listing()


def python_fns(rel: str, text: str, read: Reader | None = None) -> list[TestFn]:
    """Every `def`/`async def` of the Python test file `rel` at module level or in a class (nested classes too), as
    pytest names it: `path` the class names then the fn name joined by `::`, id `rel::path`. A def inside a def is
    not listed. ListerError for a file that does not parse. No ignore rule: each is Ignore(NEVER).

    tags: python, pytest, test, functions, lister, ast, parse, class, async, node id, module level, list, ids
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        raise ListerError(rel, f"does not parse: {getattr(e, 'msg', e)}") from None
    out: list[TestFn] = []

    def walk(body, scope):
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                path = "::".join((*scope, node.name))
                span = (node.lineno, node.end_lineno)
                out.append(TestFn(path, f"{rel}::{path}", Ignore(IgnoreWhen.NEVER), span, False))
            elif isinstance(node, ast.ClassDef):
                walk(node.body, (*scope, node.name))

    walk(tree.body, ())
    return out


# a TypeScript token: a comment, a string or template literal, a name, or one other character (best effort: no regex
# literals); (text, line) each
TS_TOKEN = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"
                      r"|[A-Za-z_$][\w$]*|\S", re.DOTALL)
SPEC_IGNORE = {"": IgnoreWhen.NEVER, "skip": IgnoreWhen.ALWAYS, "fixme": IgnoreWhen.ALWAYS}  # test(..), test.<m>(..)
SPEC_REFUSED = {"only", "fail"}  # a focused or inverted test: never listed


def playwright_fns(rel: str, text: str, read: Reader | None = None) -> list[TestFn]:
    """The tests of the Playwright spec `rel`: each `test("<title>"`, in a `describe` too, as Ignore(NEVER), each
    `test.skip("<title>"`/`test.fixme("<title>"` as Ignore(ALWAYS); `path` the title, id `rel::<title>`, span the
    call's lines. KindError on `test.only(`/`test.fail(` (also on a describe), a title that is not a plain string
    literal (a conditional skip included), and a duplicate title in the file.

    tags: playwright, spec, test, title, typescript, browser, skip, fixme, lister, describe, duplicate title, refuse, ids, list
    """
    toks, line, at = [], 1, 0
    for m in TS_TOKEN.finditer(text):
        line, at = line + text.count("\n", at, m.start()), m.start()
        if not m.group().startswith(("//", "/*")):
            toks.append((m.group(), line))
    words = [t for t, _ in toks]
    out, seen = [], set()

    def refuse(i, shape):
        raise KindError(rel, f"{shape} at line {toks[i][1]}: not in the spec lister's grammar")

    for i, t in enumerate(words):
        if t != "test" or i and words[i - 1] in (".", "function"):
            continue
        mods = []
        j = i + 1
        while j + 1 < len(words) and words[j] == "." and re.fullmatch(r"[A-Za-z_$][\w$]*", words[j + 1]):
            mods.append(words[j + 1])
            j += 2
        if j >= len(words) or words[j] != "(":
            continue
        if SPEC_REFUSED & set(mods) or mods[:1] == ["describe"] and {"skip", "fixme"} & set(mods):
            refuse(i, f"test.{'.'.join(mods)}(")
        if len(mods) > 1 or (mods[0] if mods else "") not in SPEC_IGNORE:
            continue  # test.describe(, test.step(, test.beforeEach(, ...: no test of its own
        title = words[j + 1] if j + 2 < len(words) else ""
        if title[:1] not in ("'", '"', "`") or "\\" in title or "${" in title or words[j + 2] not in (",", ")"):
            refuse(i, f"test{'.' + mods[0] if mods else ''}( without a string-literal title")
        title = title[1:-1]
        if title in seen:
            refuse(i, f"a second test titled {title!r}")
        seen.add(title)
        depth, end = 0, j
        for end in range(j, len(words)):
            depth += words[end] in "([{" and len(words[end]) == 1
            depth -= words[end] in ")]}" and len(words[end]) == 1
            if depth == 0:
                break
        out.append(TestFn(title, f"{rel}::{title}", Ignore(SPEC_IGNORE[mods[0] if mods else ""]),
                          (toks[i][1], toks[end][1]), False))
    return out


LISTERS: Mapping[str, Callable[[str, str, Reader | None], list[TestFn]]] = MappingProxyType({
    CARGO: cargo_fns, PYTHON: python_fns, "playwright": playwright_fns})  # a kind's lister, by its name



def helper_fns(rel: str, text: str, read: Reader) -> list[TestFn]:
    """The listing of `rel` as a helper module file, the shape of every file below a test dir's top level (no test
    target): [] when it holds helpers only (helper_problem, at any depth through `read`), else ListerError.

    tags: helper, module, test dir, lister, grammar, no tests, refuse, check, rust, empty list, support file
    """
    if bad := helper_problem(rel, text, read, seen=frozenset({rel})):
        cls, line, shape = bad
        raise ListerError(rel, f"{shape} at line {line}: not in a helper module's grammar ({cls})")
    return []


def entry_module(rel: str, text: str) -> str | None:
    """The repo path of the module file a derived group root's `mod entry;` loads (F2: its `#[path]`, joined to the
    root's dir, else `<dir>/entry/mod.rs`), or None when `rel` declares no `mod entry;`. Read it after test_fns
    accepted `rel`, so its `#[path]` is F2's.

    tags: entry, module, rust, mod declaration, path attribute, derived group, file, resolve, locate, mod rs
    """
    walk = _Walk(rel, rust_src.tokens(rust_tests.strip_derived_include(rel, text)), True, None)
    for i, name, kind in walk.mod_items:
        if (kind, name) == ("decl", "entry"):
            path = walk.own_path(i, name) or "entry/mod.rs"
            return posixpath.normpath(posixpath.join(posixpath.dirname(rel), path))
    return None


class _Walk:
    """One pass over a test file's tokens: every attribute, `mod` item, depth-0 macro invocation and `include!`, and
    each test fn's place, attributes and name, judged against the grammar."""

    def __init__(self, rel, toks, root, read):
        self.rel, self.toks, self.root, self.read = rel, toks, root, read
        self.fns, self.mod_items = rust_src.functions(toks), rust_src.mod_items(toks)
        self.bangs = _bangs(toks)
        self.depth = _depths(toks, [f["start"] for f in self.fns] + self.bangs + [i for i, _, _ in self.mod_items])
        self.problems, self.owned = [], set()

    def problem(self, cls, i, shape):
        """Record one grammar problem found while walking a Rust test file.

        tags: problem, record, lister, grammar, class, token index, shape, collect error, rust, walk
        """
        self.problems.append((CLASSES.index(cls), i, shape))

    def listing(self):
        """List the test fns of a Rust test file, or raise the first grammar problem found.

        tags: listing, lister, walk, macros, tests, mods, attributes, raise error, rust, test fns, grammar, result
        """
        blocks = self.macros()
        listed = self.tests(blocks)
        self.mods()
        self.attributes()
        if self.problems:
            cls, i, shape = min(self.problems)
            line = self.toks[i][2] if i < len(self.toks) else 1
            raise ListerError(self.rel, f"{shape} at line {line}: not in the test lister's grammar ({CLASSES[cls]})")
        return listed

    def macros(self):
        """Judge each `include!` and each depth-0 invocation; the T2 blocks: (open, close) of each file-level
        `proptest! { .. }` of a member.

        tags: macros, include, proptest, block, rust, tokens, depth zero, judge, refuse, invocation, test blocks
        """
        toks, blocks = self.toks, []
        for j in self.bangs:
            name, nxt = toks[j - 1][1], toks[j + 1][1]
            if name == "include":
                self.problem("R4", j - 1, "an include!")
            elif self.depth[j] or nxt == "=":
                continue
            elif name == "proptest" and nxt == "{" and not self.root and (j < 2 or toks[j - 2][1] != "::"):
                blocks.append((j + 1, rust_src.match_close(toks, j + 1)))
            elif j < 2 or toks[j - 2][1] != "=":
                self.problem("R4", j - 1, f"the macro invocation `{name}!`")
        return blocks

    def tests(self, blocks):
        """The T1 and T2 fns, each judged (attributes A1-A3, name R5) and its attributes owned; R4 for an item of a
        T2 block that is no T2 fn.

        tags: tests, test fn, attributes, proptest, block, rust, name, id, ignore, platform, judge, list, duplicate
        """
        out, ids, in_block = [], set(), {}
        for f in self.fns:
            block = next((b for b in blocks if b[0] < f["start"] < b[1]), None)
            place = 0 if block is None else 1
            attrs = f["attrs"]
            if self.root or self.depth[f["start"]] != place or not attrs or attrs[-1][1] != f["start"] - 1 \
                    or not any(self.exact_test(a) for a, _ in attrs):
                continue
            self.owned.update(a for a, _ in attrs)
            if block:
                in_block[attrs[0][0]] = f
            if (fn := self.test_fn(f, block is not None)) and fn.id in ids:
                self.problem("R5", f["start"], f"a second test fn `{fn.path}`")
            elif fn:
                ids.add(fn.id)
                out.append(fn)
        for open_, close in blocks:
            self.block_body(open_, close, in_block)
        return out

    def test_fn(self, f, proptest):
        toks, start = self.toks, f["start"]
        platform, attrs = self.platform(f["attrs"])
        ignore = self.ignore(attrs) if attrs else None
        if toks[start + 2][1] != "(":
            self.problem("R5", start, f"the test fn name `{toks[start + 1][1]}{toks[start + 2][1]}..`")
        elif ignore:
            name = toks[start + 1][1]
            return TestFn(name, f"{self.rel}::{name}", ignore, (f["line"], f["end_line"]), proptest, platform)
        return None

    def platform(self, attrs):
        """P1: a leading `#[cfg(<platform>)]` (PLATFORM_CFG) gives the fn its platform; (platform or None, the
        attributes after it), or (None, None) when a leading `#[cfg(..)]` holds any other predicate (R2).

        tags: platform, cfg, attribute, rust, leading, predicate, test fn, host, parse, refuse, split attributes
        """
        toks, (a, b) = self.toks, attrs[0]
        if [t for _, t, _ in toks[a:a + 4]] != ["#", "[", "cfg", "("] or rust_src.match_close(toks, a + 3) != b - 1:
            return None, attrs
        if (cfg := parse_cfg(toks, a + 4, b - 1, PLATFORM_CFG)) and len(attrs) > 1:
            return cfg, attrs[1:]
        self.attr_problem(a, b, "on a test fn")
        return None, None

    def exact_test(self, a):
        """Tell whether an attribute is exactly `#[test]`.

        tags: test attribute, exact, rust, tokens, hash bracket, check, boolean, ident, attribute, lister
        """
        return [t for _, t, _ in self.toks[a:a + 4]] == ["#", "[", "test", "]"] and self.toks[a + 2][0] == "ident"

    def ignore(self, attrs):
        """A1-A3: `#[test]` alone, then `#[ignore = ".."]` or `#[cfg_attr(<cfg>, ignore = "..")]`; else the problem.

        tags: ignore, attribute, rust, test, cfg attr, parse, skip, reason, off host, judge, problem
        """
        toks = self.toks
        if not self.exact_test(attrs[0][0]) or len(attrs) > 2:
            bad = attrs[0] if not self.exact_test(attrs[0][0]) else attrs[2]
            return self.attr_problem(*bad, "on a test fn")
        if len(attrs) == 1:
            return Ignore(IgnoreWhen.NEVER)
        a, b = attrs[1]
        words = [t for _, t, _ in toks[a + 2:b]]
        if b == a + 5 and words[:2] == ["ignore", "="] and toks[a + 4][0] == "str":
            return Ignore(IgnoreWhen.ALWAYS)
        if words[:2] == ["cfg_attr", "("] and rust_src.match_close(toks, a + 3) == b - 1 and \
                [t for _, t, _ in toks[b - 5:b - 2]] == [",", "ignore", "="] and toks[b - 2][0] == "str":
            if cfg := parse_cfg(toks, a + 4, b - 5):
                return Ignore(IgnoreWhen.OFF_HOST, cfg)
        return self.attr_problem(a, b, "on a test fn")

    def block_body(self, open_, close, in_block):
        """A T2 block holds an optional leading `#![proptest_config(..)]`, then T2 fns only.

        tags: proptest, block, body, config, rust, test fns, macro, attributes, judge, tokens, refuse
        """
        toks, i = self.toks, open_ + 1
        if [t for _, t, _ in toks[i:i + 4]] == ["#", "!", "[", "proptest_config"]:
            self.owned.add(i)
            i = rust_src.match_close(toks, i + 2) + 1
        while i < close:
            f = in_block.get(i)
            if f is None or f["body"] is None:
                return self.problem("R4", i, "a proptest! body item that is not a #[test] fn")
            i = f["body"][1] + 1

    def mods(self):
        """A member's `mod` items are M1 helper decls only; a derived group root holds exactly one `mod entry;`, bare
        or under F2's `#[path]`.

        tags: mod, module, helper, entry, declaration, rust, group root, refuse, path, judge, test lister
        """
        items, entry = self.mod_items, None
        for i, name, kind in items:
            if self.root and entry is None and kind == "decl" and name == "entry":
                entry = i
                self.own_path(i, name)
            elif not self.root and kind == "decl" and self.read and not self.depth[i] \
                    and (i == 0 or self.toks[i - 1][1] in (";", "}", "]")):
                self.helper(i, name, self.own_path(i, name))
            else:
                self.problem("R3", i, f"the {kind} `mod {name}`")
        known = {i for i, _, _ in items}
        for i, (k, t, _) in enumerate(self.toks):
            if (k, t) == ("ident", "mod") and i not in known:
                self.problem("R3", i, "a `mod` item the scanner cannot name")
        if self.root and entry is None and not items:
            self.problem("R3", 0, "a derived group root without `mod entry;`")

    def own_path(self, i, name):
        """The `#[path]` of the decl `mod <name>;` at toks[i] when it is the decl's one attribute and in MOD_PATH's
        form for that name (owned; any other attribute is left to `attributes`), else None.

        tags: path attribute, mod, declaration, rust, parse, own, module file, resolve, tokens, decl
        """
        toks, attrs = self.toks, rust_src.item_attrs(self.toks, i)
        if len(attrs) != 1:
            return None
        a, b = attrs[0]
        if b == a + 5 and toks[a + 2][:2] == ("ident", "path") and toks[a + 3][1] == "=" and toks[a + 4][0] == "str" \
                and (m := MOD_PATH.fullmatch(toks[a + 4][1])) and m.group(1) == name:
            self.owned.add(a)
            return toks[a + 4][1]
        return None

    def helper(self, i, name, path):
        """M1: the module file of a member's `mod <name>;` (beside the member, as rustc resolves a test target's or a
        `#[path]` module's child, or at its `#[path]`) exists once and holds helpers only (helper_problem).

        tags: helper, module file, mod, rust, check, exists, helpers only, resolve, rustc, problem, lister
        """
        if bad := decl_problem(self.read, posixpath.dirname(self.rel), name, path, {self.rel}):
            self.problem(bad[0], i, bad[1])

    def attributes(self):
        """Every attribute no listed shape owns: N1 by name, a root's `#![expect(..)]`, else R1 (it holds `test`) or R2.

        tags: attributes, unowned, rust, refuse, test, tokens, inner, expect, name, judge, scan, grammar
        """
        toks = self.toks
        for a in range(len(toks) - 2):
            inner = toks[a + 1][1] == "!"
            if toks[a][:2] != ("punct", "#") or toks[a + 1 + inner][1] != "[" or a in self.owned:
                continue
            b = rust_src.match_close(toks, a + 1 + inner)
            name = toks[a + 2 + inner][1] if a + 2 + inner < len(toks) else ""
            if inner and self.root and name == "expect" or not inner and name in N1_NAMES:
                continue
            if not inner and name == "derive" and {t for k, t, _ in toks[a + 4:b - 1] if k == "ident"} <= N1_DERIVES:
                continue
            self.attr_problem(a, b, "")

    def attr_problem(self, a, b, where):
        """Record a problem for an attribute the test lister's grammar does not allow.

        tags: attribute, problem, record, test, refuse, class, rust, token, message, lister
        """
        inner = "!" if self.toks[a + 1][1] == "!" else ""
        cls = "R1" if ("ident", "test") in {t[:2] for t in self.toks[a:b]} else "R2"
        self.problem(cls, a, f"the attribute `#{inner}[{self.toks[a + 2 + len(inner)][1]}..]`{' ' + where if where else ''}")


def module_dir(file: str, by_path: bool) -> str:
    """The directory rustc looks in for the `mod x;` children of the module file `file`: its own directory for a
    `mod.rs` or a `#[path]` module, else the directory named after it (`entry.rs` -> `entry/`).

    tags: module, directory, rust, rustc, mod rs, path attribute, children, resolve, file, parent
    """
    return posixpath.dirname(file) if by_path or posixpath.basename(file) == "mod.rs" else file[:-len(".rs")]


def decl_problem(read: Reader, where: str, name: str, path: str | None, seen) -> tuple[str, str] | None:
    """(class, shape) of the decl `mod <name>;` whose parent module looks in directory `where`, or None: its module
    file (at its `#[path]`, relative to `where`, else <where>/<name>.rs or <where>/<name>/mod.rs, as rustc resolves
    it) exists once and holds helpers only (helper_problem, its own decls judged the same way at any depth).

    tags: mod declaration, helper, module file, rustc, resolve, path, exists once, problem, check, recursive, seen, read
    """
    files = [posixpath.normpath(posixpath.join(where, path))] if path else \
        [posixpath.join(where, f"{name}.rs"), posixpath.join(where, name, "mod.rs")]
    found = [(f, t) for f in files if (t := read(f)) is not None]
    if len(found) != 1 or found[0][0] in seen:
        why = f"with {len(found)} module files" if len(found) != 1 else f"loading {found[0][0]} twice"
        return "R3", f"the decl `mod {name}` {why}"
    file, text = found[0]
    if bad := helper_problem(file, text, read, path is not None, {*seen, file}):
        cls, line, shape = bad
        return cls, f"the decl `mod {name}` (its module {file}, line {line}: {shape})"
    return None


def helper_problem(file, text, read: Reader, by_path=False, seen=frozenset()):
    """The first problem of the helper module file `file` (its text `text`) as (class, line, shape), or None. A
    helper holds no test fn, reachable at any depth (ruling 13), and loads no file but its child modules: no
    attribute holding `test` (R1), no attribute but HELPER_ATTRS (R2), no `include!` or macro invocation where an
    item could stand, at file level or in an inline `mod` body (R4), and each `mod x;` where an item could stand is
    a helper module file in turn (decl_problem, R1-R4 at its own place), any other `mod x;` R3. An inline `mod` is
    judged with the file, so it is allowed.

    tags: helper, module, rust, problem, test attribute, include, macro, tokens, recursive, validate, grammar, refuse, lister
    """
    toks = rust_src.tokens(text)
    items = rust_src.mod_items(toks)
    bodies = {i + 2: name for i, name, kind in items if kind == "inline"}  # each inline `mod`'s `{`, by its name
    decls = {i: name for i, name, kind in items if kind == "decl"}
    bangs, stack, problems = set(_bangs(toks)), [], []
    for j, (kind, t, _) in enumerate(toks):
        if j in decls:
            if all(n is not None for n in stack):  # an item place: the file, or inline `mod` bodies only
                where = posixpath.join(module_dir(file, by_path), *stack)
                if bad := decl_problem(read, where, decls[j], None, seen):
                    problems.append((CLASSES.index(bad[0]), j, bad[1]))
            else:
                problems.append((2, j, f"the decl `mod {decls[j]}`"))
        if kind != "punct":
            continue
        if t in "([{":
            stack.append(bodies.get(j))
        elif t in ")]}":
            if stack:
                stack.pop()
        elif j in bangs and toks[j + 1][1] != "=" and (toks[j - 1][1] == "include" or all(n is not None for n in stack)
                                                         and (j < 2 or toks[j - 2][1] != "=")):
            problems.append((3, j - 1, f"the macro invocation `{toks[j - 1][1]}!`"))
        elif t == "#" and j + 3 < len(toks) and toks[j + 1 + (toks[j + 1][1] == "!")][1] == "[":
            inner = toks[j + 1][1] == "!"
            end = rust_src.match_close(toks, j + 1 + inner)
            if ("ident", "test") in {x[:2] for x in toks[j:end]}:
                problems.append((0, j, "a test attribute"))
            elif toks[j + 2 + inner][1] not in HELPER_ATTRS:
                problems.append((1, j, f"the attribute `#{'!' * inner}[{toks[j + 2 + inner][1]}..]`"))
    if not problems:
        return None
    cls, j, shape = min(problems)
    return CLASSES[cls], toks[j][2], shape


# ---- the judge: which proof a landing may count (judge-files J1; ownership 10, 13, 14, 16, 17) ----------------------

class AnchorsGitError(RuntimeError):
    """A git call the judge reads failed: nothing is judged on a guess (fail closed).

    tags: error, git, failed, exception, fail closed, judge, stderr, args, runtime error, message
    """
    def __init__(self, args, stderr: str):
        super().__init__(f"git {' '.join(map(str, args))}: {stderr.strip() or 'failed'}")
        self.git_args, self.stderr = tuple(args), stderr


class JudgeConfigError(ValueError):
    """A config the judge reads (overhaul.toml, Cargo.toml, Cargo.lock, a kind) does not parse at a rev.

    tags: error, config, toml, parse, judge, cargo, overhaul, exception, value error, invalid, revision
    """


def git_checked(repo, *args) -> str:
    """git's stdout, or AnchorsGitError on a non-zero exit (the judge's one git call; `git` above stays for the
    anchors' callers that read an absence as empty).

    tags: git, run, subprocess, checked, stdout, error, raise, fail closed, repo, command, exit code
    """
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    if p.returncode != 0:
        raise AnchorsGitError(args, p.stderr)
    return p.stdout


def cat_files(repo, rev: str, paths) -> dict[str, str]:
    """{path: text} of `paths` at `rev` in one `git cat-file --batch` (bytes as stored, decoded): the one bulk blob
    reader. A path the rev lacks is left out; a failing git raises AnchorsGitError.

    tags: git, cat-file, batch, blobs, read, revision, paths, bulk, text, files, decode, dict
    """
    paths = list(paths)
    if not paths:
        return {}
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], capture_output=True, check=False,
                       input="".join(f"{rev}:{x}\n" for x in paths).encode("utf-8"))
    if p.returncode != 0:
        raise AnchorsGitError(("cat-file", "--batch", rev), p.stderr.decode("utf-8", "replace"))
    raw, out, pos = p.stdout, {}, 0
    for x in paths:
        nl = raw.index(b"\n", pos)
        head, pos = raw[pos:nl].split(), nl + 1
        if len(head) < 3 or head[1] == b"missing":
            continue
        size = int(head[2])
        out[x] = raw[pos:pos + size].decode("utf-8", "replace")
        pos += size + 1
    return out


def show_at(repo, rev: str, path: str) -> str | None:
    """`path`'s text at `rev`, None when the rev holds no such path (the one allowed absence); any other failure
    (a bad rev, an unreadable object) raises AnchorsGitError.

    tags: git, show, revision, file, text, read, absent, none, ls-tree, path, content
    """
    if not git_checked(repo, "ls-tree", "--name-only", rev, "--", path).strip():
        return None
    return git_checked(repo, "show", f"{rev}:{path}")


def toml_at(repo, rev: str, path: str) -> dict:
    """A TOML file at `rev`, {} when absent; JudgeConfigError when it does not parse (never read as {}).

    tags: toml, git, revision, read, parse, config, absent, empty, file, dict, error
    """
    return parse_toml(show_at(repo, rev, path), f"{path} at {rev}")


def parse_toml(text: str | None, where: str) -> dict:
    """A TOML text, {} when there is none; JudgeConfigError naming `where` when it does not parse.

    tags: toml, parse, text, config, dict, error, empty, tomllib, decode, loads
    """
    try:
        return tomllib.loads(text) if text is not None else {}
    except tomllib.TOMLDecodeError as e:
        raise JudgeConfigError(f"{where}: {e}") from e


def functions_at(repo, rev: str) -> str:
    """The FUNCTIONS path `[paths] functions` of overhaul.toml at `rev` names (default spec/FUNCTIONS.md).

    tags: functions, spec, path, overhaul toml, config, revision, default, paths, lookup, read
    """
    return str((toml_at(repo, rev, "overhaul.toml").get("paths") or {}).get("functions") or "spec/FUNCTIONS.md")


def shrink_entry(line: str) -> tuple[str, int] | None:
    """(key, count) of a shrink-only list's `key count` line (no line ending), None for a comment or any other line:
    the one parser of the grammar (harness.list_entry delegates here).

    tags: shrink only, list, entry, parse, key count, line, comment, grammar, ratchet, tuple, baseline
    """
    key, _, n = line.rpartition(" ")
    return (key, int(n)) if key and not line.startswith("#") and n.isdigit() else None


def proof_tests(ids, prop: str, read: Reader, kinds: Mapping[str, Kind] = BUILTIN) -> frozenset[str]:
    """A row's proof tests (ownership 14): its test-list ids taken whole, plus every test fn the lister finds in its
    property file `prop` in the tree `read` reads (none when the file is absent). The one builder of the set; a
    property file the lister refuses raises ListerError (never a smaller set).

    tags: proof, tests, row, ids, property file, lister, set, build, ownership, acceptance, frozenset, read
    """
    text = read(prop) if prop else None
    found = [] if text is None else test_fns(prop, text, read, kinds)
    return frozenset(ids) | {f.id for f in found}


@dataclass(frozen=True)
class BarPush:
    """One push of a gate's candidate: its judge-input change (`input_change`), and whether it is a record push (a
    commit the gate's own bookkeeping wrote, its paths pinned by its writer's guard).

    tags: bar, push, record, inputs, judge, candidate, gate, bookkeeping, dataclass, change
    """
    inputs: frozenset[str]
    record: bool = False


def gate_bar(pushes) -> frozenset[str]:
    """The judge inputs a candidate changes: the union of `inputs` over its pushes but the record ones.

    tags: gate, bar, judge inputs, union, pushes, candidate, record, frozenset, change, skip
    """
    return frozenset().union(*(p.inputs for p in pushes if not p.record))


class Judge(StrEnum):
    """The verdict on a row's judge at a gate, checked in this order; UNCHANGED is the one verdict a passing row may
    be proven under. A verdict, not a held reason: RowLanding.state maps it onto HeldWhy in one place (N1a). Its
    member says the candidate changed an input (JudgeCall.inputs names them), never INPUTS, the reason (N38).

    tags: judge, verdict, enum, row, gate, unchanged, input change, no proof test, unknown, proven, order
    """
    NO_PROOF_TEST = "no_proof_test"
    UNKNOWN = "unknown"  # no bar recorded (a record from before the bar): fail closed
    INPUT_CHANGE = "inputs"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class JudgeCall:
    """Hold the judge's verdict for a row and the inputs that changed.

    tags: judge, call, row, verdict, inputs, result, dataclass, gate, bar
    """
    row: str
    verdict: Judge
    inputs: frozenset[str] = frozenset()  # the bar entries judging the row (INPUT_CHANGE only)


def judge_call(row: str, proof: frozenset[str], bar: frozenset[str] | None,
               reads: Callable[[str, str], bool] | None = None) -> JudgeCall:
    """The one judge decision (ownership 16). `proof`: the row's proof tests after the caller's kind filter; `bar`:
    `gate_bar` of the candidate, None when unrecorded; `reads(input, row)`: the lister's reach fact, None until it
    exists (every bar entry then judges every row: fail closed).

    tags: judge, decision, row, proof tests, bar, verdict, inputs, reads, fail closed, gate, unrecorded, unchanged
    """
    if not proof:
        return JudgeCall(row, Judge.NO_PROOF_TEST)
    if bar is None:
        return JudgeCall(row, Judge.UNKNOWN)
    hit = frozenset(i for i in bar if reads is None or reads(i, row))
    return JudgeCall(row, Judge.INPUT_CHANGE, hit) if hit else JudgeCall(row, Judge.UNCHANGED)


class IdFact(StrEnum):
    """What a runner's report says of one test name, read by exact name only.

    tags: fact, test id, report, runner, ok, failed, ignored, skip, xfail, enum, read
    """
    OK = "ok"
    FAILED = "failed"
    IGNORED = "ignored"  # a skip, an xfail or xpass, a TAP SKIP or TODO: no verdict, never OK


class IdOutcome(StrEnum):
    """Name a test id's outcome: pass, fail or no verdict.

    tags: outcome, test id, pass, fail, none, verdict, enum, result
    """
    PASS = "pass"
    FAIL = "fail"
    NONE = "none"  # no verdict


class IdWhy(StrEnum):
    """Why an id has no verdict (verdict A1's names).

    tags: why, no verdict, reason, test id, no report, absent, ignored, stub red, enum, verdict
    """
    NO_REPORT = "no_report"  # no reporter for the runner, or no summary line with exit 0
    ABSENT = "absent"  # the report holds no line for the id
    IGNORED = "ignored"
    STUB_RED = "stub_red"  # it failed only inside a stub item of a dep the row stacked on (red_kind, ruling a)


class IdRun(NamedTuple):
    """The run that decided an id's result: its exit code, last output line, and whether the id ran alone (N44).

    tags: run, test, exit code, tail, output, alone, evidence, named tuple, result
    """
    code: int
    tail: str
    alone: bool


@dataclass(frozen=True)
class IdResult:
    """Hold a test id's outcome, why it has none, and the run that decided it.

    tags: result, test id, outcome, why, run, evidence, verdict, dataclass, report
    """
    outcome: IdOutcome
    why: IdWhy | None = None
    run: IdRun | None = field(default=None, compare=False)  # evidence for messages; never part of the verdict


def fold_fact(facts: dict[str, IdFact], name: str, fact: IdFact) -> None:
    """One name reported more than once (two targets, a parametrized node's instances): FAILED wins, then IGNORED;
    OK only when every report is OK.

    tags: fold, merge, fact, report, duplicate, failed wins, ignored, ok, test name, targets, parametrized, combine
    """
    old = facts.get(name)
    facts[name] = fact if old is None or fact is IdFact.FAILED or (fact is IdFact.IGNORED and old is IdFact.OK) \
        else old


LIBTEST_LINE = re.compile(r"^test (\S+) \.\.\. (ok|FAILED|ignored)\b", re.M)
LIBTEST_STDOUT = re.compile(r"^---- (\S+) stdout ----", re.M)
LIBTEST_FAILURES = re.compile(r"^failures:\r?\n((?:    \S+\r?\n?)+)", re.M)
LIBTEST_FACT = {"ok": IdFact.OK, "FAILED": IdFact.FAILED, "ignored": IdFact.IGNORED}


def libtest_read(output: str) -> dict[str, IdFact]:
    """Read cargo test output into a map of test name to ok, failed or ignored.

    tags: libtest, cargo test, rust, parse, output, test lines, facts, failures, stdout, report, reader, status
    """
    facts: dict[str, IdFact] = {}
    for name, word in LIBTEST_LINE.findall(output):
        fold_fact(facts, name, LIBTEST_FACT[word])
    names = set(LIBTEST_STDOUT.findall(output))
    for block in LIBTEST_FAILURES.findall(output):
        names.update(x.strip() for x in block.splitlines() if x.strip())
    for name in names:
        fold_fact(facts, name, IdFact.FAILED)
    return facts


class Command(str):
    """One test command: `argv`, run with shell=False so a test id is one element and never shell text, and, as the
    str itself, the line a person or a caller's own shell reads: subprocess.list2cmdline of argv, the one display.
    Tags: test-command, argv, command-line, shell-free, injection-safe, subprocess, runner, display, batch, test-id."""
    argv: tuple[str, ...]

    def __new__(cls, argv):
        argv = tuple(str(a) for a in argv)
        self = super().__new__(cls, subprocess.list2cmdline(argv))
        self.argv = argv
        return self


def split_once(template: str) -> list[str]:
    """A [commands] runner string as argv elements, split once before any test id is filled in: quotes group, a
    backslash is literal (Windows paths).
    tags: split, tokenize, argv, template, command-string, shlex, parse, runner, quoting, windows-path"""
    lex = shlex.shlex(template, posix=True)
    lex.whitespace_split, lex.escape = True, ""
    return list(lex)


def as_command(cmd) -> Command:
    """cmd as a Command: itself, or a plain command string split once (split_once).
    tags: command, argv, convert, coerce, string, split, runner, reporter, test-command, normalize"""
    return cmd if isinstance(cmd, Command) else Command(split_once(cmd))


def libtest_report(cmd) -> Command:
    """`--format pretty` after the command's `--` (one added when absent): names every test, overriding `-q`.
    tags: libtest, cargo, rust, format, pretty, argv, reporter, test names, command, flag"""
    argv = list(as_command(cmd).argv)
    at = argv.index("--") + 1 if "--" in argv else len(argv)
    return Command(argv[:at] + (["--format", "pretty"] if at < len(argv) or "--" in argv else ["--", "--format", "pretty"])
                   + argv[at:])


PYTEST_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS) (\S+)", re.M)
PYTEST_FACT = {"PASSED": IdFact.OK, "FAILED": IdFact.FAILED, "ERROR": IdFact.FAILED, "XFAIL": IdFact.IGNORED,
               "XPASS": IdFact.IGNORED}


def pytest_read(output: str) -> dict[str, IdFact]:
    """`-rA` summary lines by node id; a parametrized node's instances fold onto the node (OK only when every
    instance is OK). A skipped node prints no node line: absent.

    tags: pytest, parse, output, summary, node id, parametrized, facts, skipped, report, reader, ok, failed
    """
    facts: dict[str, IdFact] = {}
    for word, node in PYTEST_LINE.findall(output):
        fact = PYTEST_FACT[word]
        fold_fact(facts, node, fact)
        if "[" in node:  # an id with a space prints cut at it (`test_x[a b]` -> `test_x[a`): fold on the `[`
            fold_fact(facts, node[:node.index("[")], fact)
    return facts


TAP_LINE = re.compile(r"^\s*(not ok|ok)\b(?:\s+\d+)?(?:\s+-)?\s*([^#\r\n]*?)\s*(#\s*(\w+).*)?$", re.M)


def tap_read(output: str) -> dict[str, IdFact]:
    """TAP `ok N - name` / `not ok N - name`; a `# SKIP` or `# TODO` directive (any case) is IGNORED.

    tags: tap, test anything protocol, parse, output, ok, not ok, skip, todo, ignored, facts, report, reader
    """
    facts: dict[str, IdFact] = {}
    for status, name, _, directive in TAP_LINE.findall(output):
        if name:
            fact = IdFact.IGNORED if directive.lower() in ("skip", "todo") else \
                IdFact.OK if status == "ok" else IdFact.FAILED
            fold_fact(facts, name, fact)
    return facts


@dataclass(frozen=True)
class Reporter:
    """One test runner's per-id report: `used_by` finds its commands, `report` makes a command name every test,
    `read` maps a run's output to {reported name: IdFact}, `summary` is the line a finished run prints, `name_of`
    the reported name of a test id (the one derivation the command builder's selector shares). A runner is one
    entry of REPORTERS (the extension seam). `failure` gives the output a reported name failed with, red_kind's text;
    a runner that cannot split it gives "", so its reds stay FAIL.

    tags: reporter, runner, report, test, parse output, summary, command, extension seam, name, failure, registry, per id
    """
    name: str
    used_by: re.Pattern
    report: Callable[[str], str]
    read: Callable[[str], dict[str, IdFact]]
    summary: re.Pattern
    name_of: Callable[[str], str]
    failure: Callable[[str, str], str] = lambda output, name: ""


def selector_name(item: str) -> str:
    """The name a selector passes for a test id and its runner reports: the id's part after the file.

    tags: selector, test id, name, runner, report, split, file, part, command
    """
    return split_item(item)[1] or item


def libtest_failure(output: str, name: str) -> str:
    """Every `---- <name> stdout ----` block of a libtest run (two targets may report one name, as fold_fact folds),
    each up to the next block or the `failures:` list, joined.

    tags: libtest, failure, stdout block, rust, test output, panic, name, extract, regex, failed test
    """
    return "".join(re.findall(rf"^---- {re.escape(name)} stdout ----\r?\n(.*?)(?=^---- |^failures:|\Z)", output,
                              re.M | re.S))


def node_report(cmd) -> Command:
    """`--test-reporter=tap` after node's `--test` element: TAP names every test.
    tags: node, javascript, tap, reporter, argv, test names, command, flag, format, test runner"""
    argv, out = as_command(cmd).argv, []
    for i, a in enumerate(argv):
        out += [a, "--test-reporter=tap"] if a == "--test" and "--test" not in argv[:i] else [a]
    return Command(out)


SCRIPT_RUN = "<run>"  # the one name a script's report holds: the run itself (its test id is the whole file)


def script_read(output: str) -> dict[str, IdFact]:
    """A script-style test file (exit 1 on any failure, its own summary line): any printed line is the run's report,
    OK by itself; a non-zero exit is a crash (crashed), so it FAILs; no line at all has no summary: NONE (fail
    closed).
    tags: script-test, exit-code, verdict, reporter, harness-tests, fail-closed, output, read, summary, run"""
    return {SCRIPT_RUN: IdFact.OK} if output.strip() else {}


LIBTEST = Reporter("libtest", re.compile(r"\bcargo\s+(?:\+\S+\s+)?test\b"), libtest_report, libtest_read,
                   re.compile(r"^test result: ", re.M), selector_name, libtest_failure)
PYTEST = Reporter("pytest", re.compile(r"(?:-m\s+pytest|\bpytest(?:\.exe)?)(?![\w.])"), lambda cmd: Command((*as_command(cmd).argv, "-rA")),
                  pytest_read, re.compile(r"\b\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed)\b.* in [\d.]+s", re.M),
                  lambda item: item)
NODE_TEST = Reporter("node-test", re.compile(r"\bnode\b.*\s--test\b"), node_report, tap_read,
                     re.compile(r"^\s*1\.\.\d+", re.M), selector_name)
REPORTERS = (LIBTEST, PYTEST, NODE_TEST)
SCRIPT = Reporter("script", re.compile(r"^\s*(?:py|python3?)(?:\.exe)?(?:\s+-3)?\s+(?!-)"), as_command,
                  script_read, re.compile(r"\S"), lambda item: SCRIPT_RUN)  # [commands] test_runner = "script"
RUNNERS = {"script": SCRIPT}  # test_runner values: a project's runner registered by setting (use_runner)
TIMEOUT_CODES = (-1, 124)


def register_reporter(reporter: Reporter) -> None:
    """Add a runner's reporter to REPORTERS, the one seam (built-in runners and a project's own alike); a second
    entry under a name already present is refused, so no runner is read two ways.

    tags: register, reporter, runner, registry, extension seam, duplicate, refuse, add, built-in, project
    """
    global REPORTERS
    if any(r.name == reporter.name for r in REPORTERS):
        raise ValueError(f"reporter {reporter.name!r} is already registered")
    REPORTERS = (*REPORTERS, reporter)


def use_runner(name: str) -> None:
    """Register the reporter overhaul.toml `[commands] test_runner` names (RUNNERS), once: a second call is a no-op;
    an unknown name raises ValueError.
    tags: test-runner, register, reporter, settings, overhaul-toml, script, seam, idempotent, config, commands"""
    if name not in RUNNERS:
        raise ValueError(f"[commands] test_runner {name!r} is not one of: {', '.join(RUNNERS)}")
    if RUNNERS[name] not in REPORTERS:
        register_reporter(RUNNERS[name])


def reporter_for(cmd: str) -> Reporter | None:
    """The reporter of the runner `cmd` starts, None for a runner no entry knows (its ids then have no verdict).

    tags: reporter, runner, command, lookup, find, regex, registry, none, unknown, test
    """
    return next((r for r in REPORTERS if r.used_by.search(cmd)), None)


def crashed(reporter: Reporter | None, output: str, code: int) -> bool:
    """Whether a run exited non-zero, with no timeout, and its output names no failed test (a compile error, a crashed
    test binary, a summary with no FAILED id): id_results FAILs its ids, and land.run_ids reruns each id of such a
    batch alone, so an id is FAIL only on its own run (N44, N45).

    tags: crashed, run, exit code, timeout, compile error, no failed test, summary, test binary, check, boolean, rerun
    """
    if reporter is None or code == 0 or code in TIMEOUT_CODES:
        return False
    return not reporter.summary.search(output) or IdFact.FAILED not in reporter.read(output).values()


class PanicSite(NamedTuple):
    """Where a failed test panicked: the repo-relative posix path and 1-based line Rust prints.

    tags: panic, site, path, line, rust, failed test, location, named tuple, output
    """
    path: str
    line: int


# Rust 1.73+ prints `panicked at <file>:<line>:<col>:`, older ones `panicked at '<msg>', <file>:<line>:<col>`.
PANIC_AT = re.compile(r"panicked at (?:'(?:[^'\\]|\\.)*', )?([^\s'][^\r\n]*?\.rs):(\d+):\d+")
# The stacked deps' stub items: (path, line) -> the dep whose stub item holds that line, None outside every one. Its one
# builder is anchors' own, over index_api.items_by_row (PB3); callers pass only the deps stacked as stubs (stack.bases).
StubOf = Callable[[str, int], str | None]


def panic_sites(text: str) -> list[PanicSite]:
    """Extract the file and line of each panic a test run printed.

    tags: panic, sites, parse, output, regex, path, line, rust, failed test, locations, extract, list
    """
    return [PanicSite(p.replace("\\", "/").removeprefix("./"), int(n)) for p, n in PANIC_AT.findall(text)]


@dataclass(frozen=True)
class StubRed:
    """A red that is the row's required red: every panic of `node` lies in a stub item of the stacked dep `dep`.

    tags: stub, red, required red, node, dep, site, panic, dataclass, failure, expected
    """
    node: str
    dep: str
    site: PanicSite


@dataclass(frozen=True)
class Fail:
    """Any other red: the row's own failure (its own `todo!` included), charged and routed as today.

    tags: fail, red, node, own failure, todo, dataclass, failure, charged
    """
    node: str


Red = StubRed | Fail


def red_kind(node: str, text: str, stub_of: StubOf | None) -> Red:
    """The one rule of which red is the required red (ruling a, by span, never by marker text): `text`, the output
    `node` failed with, is a StubRed when it names a panic site and every site lies in a stacked dep's stub item
    (`stub_of`), the first site's dep named; else Fail. No `stub_of` (the row stacked on no stub) is always Fail.

    tags: red, stub, fail, required red, panic, span, stub item, classify, dep, output, failed node, rule
    """
    sites = panic_sites(text) if stub_of else []
    deps = [stub_of(s.path, s.line) for s in sites] if stub_of else []
    return StubRed(node, deps[0], sites[0]) if deps and all(deps) else Fail(node)


class StubSpan(Protocol):
    """One stub item as index_api.items_by_row gives it (PB3's StubItem): its file and 1-based line span.

    tags: stub, span, item, path, line, end, protocol, index, file, line range
    """
    path: str
    line: int
    end: int


class StubItems(Protocol):
    """index_api.items_by_row's result (PB3's StubIndex): `of(row)` is the stub items the marker grammar gives row.

    tags: stub, items, row, protocol, index, spans, marker, lookup
    """
    def of(self, row: str) -> Sequence[StubSpan]:
        """The stub spans recorded for a row.

        tags: stub, span, row, lookup, protocol, items, anchors, source, find, locate
        """
        ...


def stub_index(tree: Path, owners: Mapping[str, Sequence[str]]) -> StubItems | None:
    """The stub items of the files `owners` ({row: its files}) holds in `tree`, the tree the run's panic lines name;
    None while index_api has no items_by_row (before PB3), so every red stays a Fail.

    tags: stub, index, items, rows, files, tree, marker, owners, none, lookup, span, required red
    """
    # Tags: stub, red, index, span, marker, items, tree, required-red, lookup
    import index_api  # inside: a leaf over rust_src; anchors also imports beside the scanner modules alone (an older kit)
    by_row = getattr(index_api, "items_by_row", None)  # SEAM(PB3): index_api.items_by_row (wip/build-PB3-1)
    if by_row is None or not owners:
        return None
    files = sorted({f for fs in owners.values() for f in fs if (tree / f).is_file()})
    return by_row([(f, (tree / f).read_text(encoding="utf-8", errors="replace")) for f in files], owners)


def stub_lookup(index: StubItems | None, rows: Sequence[str]) -> StubOf | None:
    """red_kind's StubOf over the stub items `index` gives `rows` (the deps a row stacked on as stubs; at plan time
    every unproven row), the first row in order naming a line's item; None when they hold none.

    tags: stub, lookup, span, rows, dep, panic, site, index, first match, file, line, required red
    """
    # Tags: stub, red, lookup, span, panic, site, dep, required-red
    spans = [(it.path, it.line, it.end, r) for r in rows for it in index.of(r)] if index is not None else []
    if not spans:
        return None
    return lambda path, line: next((r for p, lo, hi, r in spans if p == path and lo <= line <= hi), None)


def stub_reds(reporter: Reporter | None, output: str, code: int, stub_of: StubOf | None) -> dict[str, str]:
    """{reported name: dep} of a red run whose every failed test is a StubRed (red_kind), the required red of a row
    built on stubs; {} when a failed test is a Fail, none failed, the run crashed or no reporter reads it.

    tags: stub, red, failed tests, run, required red, dep, map, reporter, crashed, route
    """
    # Tags: stub, red, run, failed, required-red, route, review, gate
    if reporter is None or stub_of is None or crashed(reporter, output, code):
        return {}
    reds = [red_kind(n, reporter.failure(output, n), stub_of) for n, f in reporter.read(output).items()
            if f is IdFact.FAILED]
    return {r.node: r.dep for r in reds} if reds and all(isinstance(r, StubRed) for r in reds) else {}


def id_results(reporter: Reporter | None, output: str, code: int, ids, run: IdRun | None = None,
               stub_of: StubOf | None = None) -> dict[str, IdResult]:
    """{id: IdResult} for every id of one run, total, first rule deciding (verdict A1's facts table): a timeout or a
    crash FAILs all; an id reported FAILED FAILs, or is NONE STUB_RED when red_kind finds its failure a StubRed of
    `stub_of`; with no summary line (exit 0) it is NONE NO_REPORT; IGNORED is NONE IGNORED; no line is NONE ABSENT;
    OK passes with exit 0 or when some reported test FAILED (the exit's cause), else FAILs. No reporter is NONE
    NO_REPORT for every id (never a count inference). Every result carries `run`.

    tags: results, test id, run, verdict, reporter, output, exit code, timeout, crash, fail, pass, none, stub red, outcome, report
    """
    ids = list(dict.fromkeys(ids))
    if reporter is None:
        return {i: IdResult(IdOutcome.NONE, IdWhy.NO_REPORT, run) for i in ids}
    if code in TIMEOUT_CODES or crashed(reporter, output, code):
        return {i: IdResult(IdOutcome.FAIL, run=run) for i in ids}
    facts, summary = reporter.read(output), bool(reporter.summary.search(output))
    failed = IdFact.FAILED in facts.values()
    out = {}
    for i in ids:
        name = reporter.name_of(i)
        fact = facts.get(name)
        out[i] = (IdResult(IdOutcome.NONE, IdWhy.STUB_RED, run) if isinstance(
            red_kind(i, reporter.failure(output, name), stub_of), StubRed) else IdResult(IdOutcome.FAIL, run=run)) \
            if fact is IdFact.FAILED else \
            IdResult(IdOutcome.NONE, IdWhy.NO_REPORT, run) if not summary else \
            IdResult(IdOutcome.NONE, IdWhy.IGNORED, run) if fact is IdFact.IGNORED else \
            IdResult(IdOutcome.NONE, IdWhy.ABSENT, run) if fact is None else \
            IdResult(IdOutcome.PASS, run=run) if code == 0 or failed else IdResult(IdOutcome.FAIL, run=run)
    return out


class Ran(StrEnum):
    """Name whether a row's proof tests passed, failed or gave no verdict.

    tags: ran, verdict, passed, failed, no verdict, enum, proof, row, tests, outcome
    """
    PASSED = "passed"
    FAILED = "failed"
    NO_VERDICT = "no_verdict"


@dataclass(frozen=True)
class RanCall:
    """Hold a row's proof-ran verdict and the ids and reasons behind it.

    tags: ran, call, row, verdict, ids, why, proof, dataclass, result
    """
    row: str
    verdict: Ran
    ids: tuple[tuple[str, IdWhy | None], ...] = ()  # the ids behind a verdict other than PASSED, with their whys


def proof_ran(row: str, proof: frozenset[str], results: Mapping[str, IdResult]) -> RanCall:
    """Whether a row's proof tests ran and passed, by id: FAILED when any is FAIL, else NO_VERDICT when any is NONE or
    has no result (it never ran), else PASSED. A row proves only on judge_call UNCHANGED and this PASSED.

    tags: proof, ran, passed, failed, no verdict, row, results, test ids, verdict, check, never ran, aggregate
    """
    failed = tuple((i, None) for i in sorted(proof) if i in results and results[i].outcome is IdOutcome.FAIL)
    if failed:
        return RanCall(row, Ran.FAILED, failed)
    none = tuple((i, results[i].why if i in results else IdWhy.ABSENT) for i in sorted(proof)
                 if i not in results or results[i].outcome is IdOutcome.NONE)
    return RanCall(row, Ran.NO_VERDICT, none) if none else RanCall(row, Ran.PASSED)


# ---- the report: every changed path classed against the push's proof paths (judge-files J1, ownership 6, 7, 10) ---

class Diff(StrEnum):
    """Name how a path changed: added, modified, deleted or renamed.

    tags: diff, change, added, modified, deleted, renamed, enum, git, status, path
    """
    A = "A"
    M = "M"
    D = "D"
    R = "R"  # a rename: the entry carries both paths


class PathClass(StrEnum):
    """A changed path's class: the eight closed shapes (ALLOWED, each one mechanical check) are no judge input; every
    other class is, for the lane rules, first match wins: ROW_TEST, SHARED_TEST, SOURCE, OTHER (the default). INPUT
    entries sit beside the paths, one per protected input whose value differs.

    tags: path, class, changed, judge input, row source, test, shared test, source, other, allowed, enum, classify, lane rules
    """
    ROW_SRC = "row_src"
    OWN_TEST_FN = "own_test_fn"
    DERIVED_INDEX = "derived_index"
    SHRINK_LOWERED = "shrink_lowered"
    CARGO_PRODUCT = "cargo_product"
    LOCK_PRODUCT = "lock_product"
    STATUS_FILE = "status_file"
    SPEC_DOC = "spec_doc"
    ROW_TEST = "row_test"
    SHARED_TEST = "shared_test"
    SOURCE = "source"
    OTHER = "other"
    INPUT = "input"


ALLOWED = frozenset(list(PathClass)[:8])
STATUS_FILES = ("HANDOFF-*.md",)  # the cloud lanes' hand-back files at the repo root
INDEX_PATHS = ("spec/index/", "spec/INDEX.md")
FUNCTIONS_DEFAULT = "spec/FUNCTIONS.md"


@dataclass(frozen=True)
class ProofPaths:
    """The push's proof paths, read at base by the caller's one row reader (anchors never parses FUNCTIONS for it):
    `src` every row's files cell, `tests` the test files of the rows the push may prove whose proof tests are
    non-empty at base, `ids` every acceptance-cell id of every row at base (the plan's fns: no builder writes one).

    tags: proof, paths, source, tests, ids, row, files, base, acceptance, dataclass, push
    """
    src: frozenset[str]
    ids: frozenset[str]  # required: an empty set would drop the "no cell names this fn" check (fail open)
    tests: frozenset[str] = frozenset()


@dataclass(frozen=True)
class JudgedPath:
    """Hold one changed path with its diff kind, class, input id and old path.

    tags: judged, path, diff, class, input, rename, entry, dataclass, report
    """
    path: str
    diff: Diff
    cls: PathClass
    input: str = ""  # an INPUT entry's JudgeInput id
    old: str = ""  # a rename's old path


@dataclass(frozen=True)
class JudgeReport:
    """Hold the judge's report: the merge base and each judged path.

    tags: report, judge, base, entries, merge base, changed paths, dataclass, result
    """
    base: str  # the merge base the diff used
    entries: tuple[JudgedPath, ...]


def input_change(report: JudgeReport) -> frozenset[str]:
    """The one definition of "this push changes a judge input" (ownership 10): every entry outside the allow-list,
    by its path or its INPUT id.

    tags: input, change, judge, report, entries, allow list, push, definition, frozenset, path, id
    """
    return frozenset(e.input or e.path for e in report.entries if e.cls not in ALLOWED)


class Tree:
    """One rev of a repo, read fail closed: files, texts, TOML and a fixed-string grep.

    tags: tree, revision, repo, git, read, files, toml, grep, fail closed, cache, text, snapshot, class
    """
    def __init__(self, repo, rev: str):
        self.repo, self.rev, self._files, self._text = repo, rev, None, {}

    @property
    def files(self) -> frozenset[str]:
        """List every file in this revision of the repo, cached after the first call.

        tags: files, tree, revision, git, ls-tree, list, names, cached, frozenset
        """
        if self._files is None:
            self._files = frozenset(git_checked(self.repo, "ls-tree", "-r", "--name-only", self.rev).splitlines())
        return self._files

    def read(self, path: str) -> str | None:
        """Read a file's text at this revision, or None when it is absent.

        tags: read, file, text, tree, revision, git show, cached, none, absent, path
        """
        if path not in self._text:
            self._text[path] = git_checked(self.repo, "show", f"{self.rev}:{path}") if path in self.files else None
        return self._text[path]

    def read_all(self, paths) -> dict[str, str | None]:
        """{path: read(path)} for many paths through one git process (cat_files), newlines as `read` gives them.

        tags: read, many, files, batch, text, tree, cat-file, one process, cache, paths, dict
        """
        todo = [p for p in dict.fromkeys(paths) if p not in self._text]
        blobs = cat_files(self.repo, self.rev, [p for p in todo if p in self.files])
        for p in todo:
            t = blobs.get(p)
            self._text[p] = None if t is None else t.replace("\r\n", "\n").replace("\r", "\n")
        return {p: self._text[p] for p in paths}

    def toml(self, path: str) -> dict:
        """Parse a TOML file at this revision into a dict.

        tags: toml, parse, file, tree, revision, config, read, dict, error
        """
        return parse_toml(self.read(path), f"{path} at {self.rev}")

    def names(self, word: str, pathspecs) -> bool:
        """Whether any file under `pathspecs` holds `word` (git grep -F; exit 1 is none, any other failure raises).

        tags: grep, word, files, pathspecs, git grep, fixed string, tree, contains, boolean, search
        """
        return bool(self.holders((word,), pathspecs))

    def holders(self, words, pathspecs) -> frozenset[str]:
        """The files under `pathspecs` holding any of `words` (git grep -F, the words on stdin: any count fits).

        tags: grep, words, files, pathspecs, git grep, fixed string, stdin, tree, holders, search, set
        """
        words = tuple(words)
        if not pathspecs or not words:
            return frozenset()
        p = subprocess.run(["git", "-C", str(self.repo), "grep", "-l", "-F", "-f", "-", self.rev, "--", *pathspecs],
                           input="\n".join(words) + "\n", capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False)
        if p.returncode not in (0, 1):
            raise AnchorsGitError(("grep", *words[:3], self.rev), p.stderr)
        return frozenset(line.removeprefix(f"{self.rev}:") for line in p.stdout.splitlines() if line)


def _cargo_deps(manifest: dict, table: str) -> dict:
    """A manifest's `table` entries, its `[target.*.<table>]` entries included."""
    out = dict(manifest.get(table) or {})
    for t in (manifest.get("target") or {}).values():
        out.update(t.get(table) or {})
    return out


def _join(d: str, rel: str) -> str:
    return posixpath.normpath(posixpath.join(d, rel)) if d else posixpath.normpath(rel)


@dataclass(frozen=True)
class Workspace:
    """A cargo workspace at one rev, from its manifests: crate dirs ("" the root package), the dev-only crates (a root
    dev-dependency path no root dependency names), build scripts, dev and build dependency keys, test features.

    tags: workspace, cargo, crates, manifests, dev only, build scripts, dev dependencies, test features, revision, rust, dataclass
    """
    crates: Mapping[str, dict]
    dev_only: frozenset[str]
    build_scripts: frozenset[str]
    dev_keys: frozenset[str]
    test_features: frozenset[tuple[str, str]]  # (crate dir, feature)

    def crate_of(self, path: str) -> str | None:
        """Find the workspace crate directory that owns a path, or None.

        tags: crate, path, workspace, owner, longest prefix, directory, cargo, find, lookup
        """
        hits = [d for d in self.crates if not d or path.startswith(d + "/")]
        return max(hits, key=len) if hits else None

    def is_source(self, path: str) -> bool:
        """The closed source shape: a `.rs` under the `src/` of the root package or of a crate that is not dev-only.

        tags: source, path, crate, src dir, rust, dev only, workspace, check, boolean, product code
        """
        d = self.crate_of(path)
        return d is not None and d not in self.dev_only and path.endswith(".rs") and \
            path.startswith(f"{d}/src/" if d else "src/")

    def in_dev_only(self, path: str) -> bool:
        """Tell whether a path lies in a dev-only crate.

        tags: dev only, crate, path, workspace, check, boolean, directory, prefix, cargo
        """
        return any(path.startswith(d + "/") for d in self.dev_only)


def workspace(tree: Tree) -> Workspace:
    """Read a revision's cargo manifests into a Workspace of crates and dev-only data.

    tags: workspace, cargo, manifest, crates, members, dev dependencies, build scripts, test features, parse, tree, glob, dev only
    """
    root = tree.toml("Cargo.toml")
    members = (root.get("workspace") or {}).get("members") or []
    crates = {"": root} if "package" in root else {}
    for f in sorted(tree.files):
        d = posixpath.dirname(f)
        if posixpath.basename(f) == "Cargo.toml" and d and any(fnmatchcase(d, m.rstrip("/")) for m in members):
            crates[d] = tree.toml(f)
    names = {(m.get("package") or {}).get("name"): d for d, m in crates.items()}
    prod = _cargo_deps(root, "dependencies")
    dev_only = frozenset(_join("", e["path"]) for k, e in _cargo_deps(root, "dev-dependencies").items()
                         if isinstance(e, dict) and "path" in e and k not in prod)
    scripts = set()
    for d, m in crates.items():
        build = (m.get("package") or {}).get("build")
        if isinstance(build, str):
            scripts.add(_join(d, build))
        elif build is None and _join(d, "build.rs") in tree.files:
            scripts.add(_join(d, "build.rs"))
    keys, enabled = set(), set()
    for d, m in crates.items():
        for table in ("dev-dependencies", "build-dependencies"):
            for k, e in _cargo_deps(m, table).items():
                keys.add(k)
                dep = names.get(e.get("package", k) if isinstance(e, dict) else k)
                if table == "dev-dependencies" and dep is not None and isinstance(e, dict):
                    enabled.update((dep, f) for f in e.get("features") or [])
    return Workspace(crates, dev_only, frozenset(scripts), frozenset(keys), _closed(enabled, crates, names))


def _closed(enabled: set, crates: Mapping[str, dict], names: Mapping) -> frozenset[tuple[str, str]]:
    """The (crate, feature) pairs `enabled` brings, closed over each crate's [features] table."""
    todo, seen = list(enabled), set()
    while todo:
        d, f = todo.pop()
        if (d, f) in seen:
            continue
        seen.add((d, f))
        m = crates.get(d) or {}
        for item in (m.get("features") or {}).get(f) or []:
            dep, slash, feat = item.replace("?/", "/").partition("/")
            if not slash:
                todo.append((d, item))
                continue
            entry = {**_cargo_deps(m, "dependencies"), **_cargo_deps(m, "dev-dependencies")}.get(dep.removeprefix("dep:"))
            target = names.get(entry.get("package", dep) if isinstance(entry, dict) else dep)
            if target is not None:
                todo.append((target, feat))
    return frozenset(seen)


def _test_cfg(toks, a: int, b: int, features) -> bool:
    """Whether an attribute span toks[a:b] is a cfg/cfg_attr naming one of `features`."""
    texts = [t for _, t, _ in toks[a:b]]
    texts = texts[:1] + texts[2:] if texts[1:2] == ["!"] else texts  # an inner `#![..]` covers the whole file
    if len(texts) < 3 or texts[2] not in ("cfg", "cfg_attr"):
        return False
    return any(texts[i] == "feature" and texts[i + 1] == "=" and texts[i + 2] in features
               for i in range(len(texts) - 2))


@dataclass(frozen=True)
class ModFacts:
    """Hold facts about how a file's mod is declared: found, feature-gated, cfg(test).

    tags: mod, facts, found, gated, cfg test, declaration, file, unit test, test feature, rust, dataclass
    """
    found: bool  # the declaring `mod` was found from the crate root
    gated: bool  # the file, its declaring mod or an enclosing one sits under a test-feature cfg
    cfg_test: bool  # declared by a `#[cfg(test)] mod x;`: the whole file is a unit-test item


def mod_facts(tree: Tree, ws: Workspace, path: str) -> ModFacts:
    """Dev-gated (one reader): the file holds a cfg/cfg_attr naming a test feature, or the `mod` item declaring it
    (found from the crate root by the module path rules, `#[path]` followed) or any enclosing one sits under one.

    tags: mod, declaration, crate root, module path, path attribute, cfg, test feature, dev gated, unit test, rust, resolve, file, facts
    """
    d = ws.crate_of(path) or ""
    feats = {f for c, f in ws.test_features if c == d}
    text = tree.read(path)
    if text is None:
        return ModFacts(False, False, False)
    toks = rust_src.tokens(text)
    holds = any(_test_cfg(toks, i, rust_src.match_close(toks, i + 1) + 1, feats) for i in range(len(toks) - 1)
                if toks[i][1] == "#" and toks[i + 1][1] in ("[", "!"))
    return _chain(tree, f"{d}/src" if d else "src", path, feats, holds)


def _chain(tree: Tree, src: str, path: str, feats, gated: bool) -> ModFacts:
    """Walk the declaring `mod` items from `path` up to the crate root; ModFacts(found=False) when one is missing."""
    cfg_test = False
    while path not in (f"{src}/lib.rs", f"{src}/main.rs"):
        found = _declaring(tree, src, path)
        if found is None:
            return ModFacts(False, gated, cfg_test)
        parent, ptoks, i = found
        spans = rust_src.item_attrs(ptoks, i)
        cfg_test = cfg_test or any([t for _, t, _ in ptoks[a:e + 1]] == ["#", "[", "cfg", "(", "test", ")", "]"]
                                   for a, e in spans)
        gated = gated or any(_test_cfg(ptoks, a, e + 1, feats) for a, e in spans) or \
            any(ptoks[j][1] == "mod" and _encloses(ptoks, j, i) and
                any(_test_cfg(ptoks, a, e + 1, feats) for a, e in rust_src.item_attrs(ptoks, j)) for j in range(i))
        path = parent
    return ModFacts(True, gated, cfg_test)


def _encloses(toks, j: int, i: int) -> bool:
    k = j + 2
    return k < len(toks) and toks[k][1] == "{" and rust_src.match_close(toks, k) > i


def _declaring(tree: Tree, src: str, path: str):
    """(parent file, its tokens, the `mod` token index) declaring `path`, None when no parent declares it."""
    stem = posixpath.splitext(posixpath.basename(path))[0]
    here = posixpath.dirname(path)
    name = posixpath.basename(here) if stem == "mod" else stem
    up = posixpath.dirname(here) if stem == "mod" else here
    parents = [f"{up}.rs", f"{up}/mod.rs"] if up != src else [f"{src}/lib.rs", f"{src}/main.rs"]
    for parent in [*parents, *sorted(f for f in tree.files if f.startswith(src + "/") and f.endswith(".rs"))]:
        text = tree.read(parent) if parent != path else None
        if text is None:
            continue
        toks = rust_src.tokens(text)
        for i, mod, kind in rust_src.mod_items(toks):
            if kind != "decl":
                continue
            at = [(a, e) for a, e in rust_src.item_attrs(toks, i) if toks[a + 2][1] == "path"]
            target = _join(posixpath.dirname(parent), toks[at[0][1] - 1][1]) if at else None
            if target == path or (not at and parent in parents and mod == name):
                return parent, toks, i
    return None


def _unit_items(toks) -> dict[str, tuple[str, ...]]:
    """{mod name: token texts} of a file's `#[cfg(test)] mod x { .. }` items (comments and whitespace no tokens)."""
    out = {}
    for a, b in rust_src.cfg_test_spans(toks):
        name = next((toks[k + 1][1] for k in range(a, b) if toks[k][1] == "mod"), "")
        out[name] = tuple(t for _, t, _ in toks[a:b + 1])
    return out


def unit_test_ok(path: str, base: str | None, head: str, ids: frozenset[str], proof_free: bool,
                 whole_item: bool = False) -> bool:
    """The unit-test rule over `#[cfg(test)]` items, by rust_src's tokens at base and at w: (1) every new fn is a
    test fn with no ignore whose name occurs nowhere in the file at base and whose id no acceptance cell names, a new
    item's name occurs nowhere at base; (2) an existing item changed or removed only in a proof-free crate.

    tags: unit test, cfg test, rust, tokens, new fn, test fn, ignore, name, acceptance, proof free, check, boolean, base, head
    """
    btoks, htoks = rust_src.tokens(base or ""), rust_src.tokens(head)
    whole = ("",) if whole_item else ()
    old = {"": tuple(t for _, t, _ in btoks)} if whole_item and base is not None else _unit_items(btoks)
    new = {"": tuple(t for _, t, _ in htoks)} if whole_item else _unit_items(htoks)
    base_words = {t for _, t, _ in btoks}
    for name, texts in old.items():
        if name not in new and not proof_free:
            return False
    for name, texts in new.items():
        if name not in old and name not in whole and name in base_words:
            return False
        before = old.get(name, ())
        kept, added = _strip_new(texts, before)
        if before and kept != before and not proof_free:
            return False
        if not all(_new_fn_ok(path, f, base_words, ids) for f in added):
            return False
    return True


def _strip_new(texts: tuple[str, ...], before: tuple[str, ...]):
    """(item tokens without the fns `before` lacks, those new fns' dicts)."""
    have = {f["name"] for f in rust_src.functions(_as_toks(before))}
    toks = _as_toks(texts)
    cut, added = [], []
    for f in rust_src.functions(toks):
        if f["name"] not in have:
            first = f["attrs"][0][0] if f["attrs"] else f["start"]
            while first > 0 and toks[first - 1][1] == "pub":
                first -= 1
            cut.append((first, f["body"][1] if f["body"] else f["start"]))
            added.append({**f, "toks": toks})
    drop = {k for a, b in cut for k in range(a, b + 1)}
    return tuple(t for k, t in enumerate(texts) if k not in drop), added


def _as_toks(texts):
    return [("ident" if re.fullmatch(r"\w+", t) else "punct", t, 0) for t in texts]


def _new_fn_ok(path: str, f: dict, base_words: set, ids: frozenset[str]) -> bool:
    toks = f["toks"]
    ignored = any(t == "ignore" for a, e in f["attrs"] for _, t, _ in toks[a:e + 1])
    named = any(test_file(i) == path and i.rsplit("::", 1)[-1] == f["name"] for i in ids)
    return f["test"] and not ignored and f["name"] not in base_words and not named


def shrink_lowered(old: str | None, new: str | None) -> bool:
    """A shrink list only lowered: at base every line blank, a `#` comment or an entry (one at least); at w every
    other line kept in order and every entry's key present at base with a count no higher.

    tags: shrink only, list, lowered, count, entries, comment, baseline, ratchet, compare, check, boolean, old, new
    """
    if old is None or new is None:
        return False
    before = [ln for ln in old.splitlines()]
    entries = {e[0]: e[1] for e in map(shrink_entry, before) if e}
    if not entries or any(ln.strip() and not ln.startswith("#") and not shrink_entry(ln) for ln in before):
        return False
    after = new.splitlines()
    if [ln for ln in after if not shrink_entry(ln)] != [ln for ln in before if not shrink_entry(ln)]:
        return False
    return all(e[0] in entries and e[1] <= entries[e[0]] for e in map(shrink_entry, after) if e)


def _flat(d, at=()) -> dict[tuple, object]:
    if isinstance(d, dict) and d:
        return {k: v for key, sub in d.items() for k, v in _flat(sub, (*at, key)).items()}
    return {at: d}


def _changed_keys(old: dict, new: dict) -> set[tuple]:
    a, b = _flat(old), _flat(new)
    return {k for k in a.keys() | b.keys() if a.get(k, None) != b.get(k, None) or (k in a) != (k in b)}


DEP_TABLES = ("dependencies", "workspace.dependencies")
PACKAGE_OFF = ("build", "links")


def cargo_product(path: str, old: dict, new: dict, ws: Workspace, keys: frozenset[str], proof_free: bool) -> bool:
    """CARGO_PRODUCT: every changed key path lies in a crate's [package] (not the root's, never build, links or an
    auto* key) of a proof-free crate, or in a product dependency entry (no dev or build key anywhere) but its
    `features` and `default-features`.

    tags: cargo, manifest, product, package, dependency, changed keys, proof free, dev, build, features, check, boolean, toml
    """
    for k in _changed_keys(old, new):
        if k[0] == "package" and path != "Cargo.toml" and len(k) > 1 and proof_free and \
                k[1] not in PACKAGE_OFF and not k[1].startswith("auto"):
            continue
        entry = k[1:] if k[0] == "dependencies" else k[2:] if k[:2] == ("workspace", "dependencies") else \
            k[3:] if k[0] == "target" and len(k) > 2 and k[2] == "dependencies" else None
        if entry and entry[0] not in keys and (len(entry) < 2 or entry[1] not in ("features", "default-features")):
            continue
        return False
    return True


def _lock_packages(lock: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for p in lock.get("package") or []:
        out.setdefault(p.get("name", ""), []).append(p)
    return out


def dev_closure(lock: dict, ws: Workspace) -> frozenset[str]:
    """The package names the lock's dependency graph reaches from every dev and build dependency key and dev-only
    crate, never entering a workspace member that is neither.

    tags: dev, closure, lock, packages, dependency graph, build dependencies, dev only, cargo lock, reach, workspace, set, traverse
    """
    pkgs = _lock_packages(lock)
    names = {(m.get("package") or {}).get("name"): d for d, m in ws.crates.items()}
    todo = [*ws.dev_keys, *((ws.crates.get(d, {}).get("package") or {}).get("name") or posixpath.basename(d)
                            for d in ws.dev_only)]
    seen = set()
    while todo:
        n = todo.pop()
        if n in seen or (n in names and names[n] not in ws.dev_only and n not in ws.dev_keys):
            continue
        seen.add(n)
        todo += [dep.split()[0] for p in pkgs.get(n, []) for dep in p.get("dependencies") or []]
    return frozenset(seen)


def lock_product(old: dict, new: dict, ws_old: Workspace, ws_new: Workspace) -> bool:
    """LOCK_PRODUCT: no changed sourced [[package]] is in the dev or build closure at base or at w.

    tags: lock, cargo lock, product, packages, dev closure, changed, sourced, dependency, check, boolean
    """
    a, b = _lock_packages(old), _lock_packages(new)
    changed = {n for n in a.keys() | b.keys() if a.get(n) != b.get(n)
               and any("source" in p for p in [*a.get(n, []), *b.get(n, [])])}
    return not changed & (dev_closure(old, ws_old) | dev_closure(new, ws_new))


def shared_test(path: str, ws: Workspace, gated: bool = False, helpers=()) -> bool:
    """The one shared-test reader (ownership 7), asked after ROW_TEST: any path under tests/, a file under a
    dev-only crate's dir, a dev-gated file, or a file under a kind's `helpers` dir.

    tags: shared test, path, tests dir, dev only, gated, helpers, check, boolean, reader, ownership, classify
    """
    return path.startswith(TESTS) or ws.in_dev_only(path) or gated or any(path.startswith(h) for h in helpers)


class InputClass(StrEnum):
    """Name how a judge input is stored: a file, a TOML key or a TOML table.

    tags: input, class, file, toml key, toml table, judge, enum, protected
    """
    FILE = "file"
    TOML_KEY = "toml"
    TOML_TABLE_OF = "tomlof"


@dataclass(frozen=True)
class JudgeInput:
    """Hold one protected judge input: its id and storage class.

    tags: judge, input, id, class, protected, file, toml, dataclass
    """
    id: str  # file:<path>, toml:<key>, tomlof:<path>#<key>
    cls: InputClass


# the keys the per-id selector reads (land.py's loader takes them from here: a key it starts reading joins this tuple)
TEMPLATE_KEYS = ("commands.acceptance", "commands.acceptance_by", "harness.heavy_tests", "harness.heavy_runner")
RUN_KEYS = TEMPLATE_KEYS + ("commands.property", "commands.test")


def conf_value(conf: dict, key: str):
    """The value of a dotted key (`commands.test`) in a TOML table, None when absent.

    tags: config, dotted key, toml, table, lookup, value, nested, get, none, dict
    """
    for part in key.split("."):
        conf = conf.get(part) if isinstance(conf, dict) else None
    return conf


def _kinds_value(conf: dict):
    try:
        kinds(conf)
    except KindError as e:
        return ("KindError", str(e))
    return conf.get("kinds")


def _entries_changed(old: dict, new: dict) -> bool:
    """An entry of base changed or removed (an added entry is no edit)."""
    return any(new.get(k) != v for k, v in old.items())


def _tests_changed(old: list, new: list) -> bool:
    canon = lambda e: json.dumps(e, sort_keys=True)  # noqa: E731
    before = {canon(e) for e in old}
    return not before <= {canon(e) for e in new} or any("harness" in e for e in new if canon(e) not in before)


def _profiles(cargo: dict) -> set[str]:
    prof, todo, seen = cargo.get("profile") or {}, ["test", "dev"], set()
    while todo:
        p = todo.pop()
        if p not in seen:
            seen.add(p)
            parent = (prof.get(p) or {}).get("inherits")
            todo += [parent] if parent else []
    return seen


def protected_inputs(old: Tree, new: Tree, ws_old: Workspace, ws_new: Workspace) -> tuple[JudgeInput, ...]:
    """The owner-protected inputs whose value differs between base and head (the union of both sides' inputs).

    tags: protected, inputs, differs, base, head, toml, config, overhaul, cargo, run keys, kinds, judge, owner, compare
    """
    co, cn = old.toml("overhaul.toml"), new.toml("overhaul.toml")
    ko, kn = old.toml("Cargo.toml"), new.toml("Cargo.toml")
    out = [JudgeInput(f"toml:{k}", InputClass.TOML_KEY) for k in RUN_KEYS if conf_value(co, k) != conf_value(cn, k)]
    if _kinds_value(co) != _kinds_value(cn):
        out.append(JudgeInput("toml:kinds", InputClass.TOML_KEY))
    root_build = {str((c.get("package") or {}).get("build") or "build.rs") for c in (ko, kn)}
    kits = sorted(f"{d}/Cargo.toml" for d in ws_old.dev_only | ws_new.dev_only)
    files = [".cargo/config.toml", *sorted(root_build), *kits]
    out += [JudgeInput(f"file:{f}", InputClass.FILE) for f in dict.fromkeys(files) if old.read(f) != new.read(f)]
    po, pn = ko.get("package") or {}, kn.get("package") or {}
    dev = set(ko.get("dev-dependencies") or {}) | set(kn.get("dev-dependencies") or {})
    wo, wn = ((k.get("workspace") or {}).get("dependencies") or {} for k in (ko, kn))
    lo, ln = _lock_packages(old.toml("Cargo.lock")), _lock_packages(new.toml("Cargo.lock"))
    tables = {
        "Cargo.toml#package": any(po.get(k) != pn.get(k) for k in ("build", "autotests")),
        "Cargo.toml#test": _tests_changed(ko.get("test") or [], kn.get("test") or []),
        "Cargo.toml#dev-dependencies": _entries_changed(*(k.get("dev-dependencies") or {} for k in (ko, kn))),
        "Cargo.toml#workspace.dependencies": any(wo.get(k) != wn.get(k) for k in dev),
        "Cargo.toml#patch": ko.get("patch") != kn.get("patch"),
        "Cargo.toml#replace": ko.get("replace") != kn.get("replace"),
        "Cargo.toml#profile": any((ko.get("profile") or {}).get(p) != (kn.get("profile") or {}).get(p)
                                  for p in _profiles(ko) | _profiles(kn)),
        "Cargo.lock#package": any(lo.get(k) and lo.get(k) != ln.get(k) for k in dev),
    }
    out += [JudgeInput(f"tomlof:{t}", InputClass.TOML_TABLE_OF) for t, changed in tables.items() if changed]
    return tuple(out)


def _diff(repo, base: str, head: str) -> list[tuple[Diff, str, str]]:
    """[(diff, path, old path)] of base..head, renames found (-M)."""
    out = []
    for line in git_checked(repo, "diff", "--name-status", "-M", base, head).splitlines():
        parts = line.split("\t")
        kind = Diff(parts[0][0]) if parts[0][:1] in "AMDR" else Diff.M
        out.append((kind, parts[-1], parts[1] if kind is Diff.R else ""))
    return out


@dataclass
class _Ctx:
    old: Tree
    new: Tree
    ws_old: Workspace
    ws_new: Workspace
    paths: ProofPaths
    planned: frozenset[str]
    named: frozenset[str]
    index: Callable[[], Mapping[str, str]] | None
    functions: str = FUNCTIONS_DEFAULT  # the FUNCTIONS path at base: never a SPEC_DOC
    kinds: Mapping[str, Kind] = field(default_factory=lambda: BUILTIN)  # the kinds at base: their suffixes are the source suffixes

    def proof_free(self, path: str) -> bool:
        """Tell whether a path's crate holds no planned or named test.

        tags: proof free, crate, path, planned, named tests, workspace, check, boolean, directory, context
        """
        d = self.ws_new.crate_of(path) or self.ws_old.crate_of(path) or ""
        return not any((self.ws_new.crate_of(t) or "") == d for t in self.planned | self.named)

    def readers(self) -> list[str]:
        """List the dirs and build scripts whose files are read by tests.

        tags: readers, dirs, tests, dev only, build scripts, workspace, paths, list, sorted, context
        """
        dirs = [TESTS, *(d + "/" for d in self.ws_old.dev_only | self.ws_new.dev_only)]
        return dirs + sorted(self.ws_old.build_scripts | self.ws_new.build_scripts)

    def srcs(self) -> list[str]:
        """List the src directory of every crate in the old and new workspace.

        tags: src, dirs, crates, workspace, sorted, list, paths, context, source
        """
        return sorted({f"{d}/src/" if d else "src/" for d in [*self.ws_old.crates, *self.ws_new.crates]})


def _allowed(c: _Ctx, kind: Diff, path: str) -> PathClass | None:
    """The allow-list shape `path` meets, None when it meets none (a check that cannot read its input fails it)."""
    ws = c.ws_new
    if kind in (Diff.A, Diff.M) and path in c.paths.src and _source_ok(c, kind, path):
        return PathClass.ROW_SRC
    if kind is Diff.M and path in c.paths.tests and _own_test_fn(c, path):
        return PathClass.OWN_TEST_FN
    if path.startswith(INDEX_PATHS[0]) or path == INDEX_PATHS[1]:
        return PathClass.DERIVED_INDEX if c.index is not None and _index_ok(c) else None
    if kind is Diff.M and path.endswith("_left.txt") and not path.startswith(TESTS) and not ws.in_dev_only(path) \
            and shrink_lowered(c.old.read(path), c.new.read(path)):
        return PathClass.SHRINK_LOWERED
    if kind is Diff.M and posixpath.basename(path) == "Cargo.toml" and posixpath.dirname(path) in ws.crates \
            and posixpath.dirname(path) not in ws.dev_only and \
            cargo_product(path, c.old.toml(path), c.new.toml(path), ws, c.ws_old.dev_keys | ws.dev_keys,
                          c.proof_free(path)):
        return PathClass.CARGO_PRODUCT
    if kind is Diff.M and path == "Cargo.lock" and \
            lock_product(c.old.toml(path), c.new.toml(path), c.ws_old, ws):
        return PathClass.LOCK_PRODUCT
    if "/" not in path and any(fnmatchcase(path, p) for p in STATUS_FILES) and \
            not any(t.names("HANDOFF", c.readers()) or t.names("HANDOFF-", c.srcs()) for t in (c.old, c.new)):
        return PathClass.STATUS_FILE
    if path.startswith("spec/") and path != c.functions and \
            not any(t.names(posixpath.basename(path), c.readers() + c.srcs()) for t in (c.old, c.new)):
        return PathClass.SPEC_DOC
    return None


def _source_ok(c: _Ctx, kind: Diff, path: str) -> bool:
    """The closed source shape of the path's kind: cargo's (under a crate's src/, no build script, not dev-gated at
    base or w, and the unit-test rule), or any other kind's (its suffix outside every test scope, no dev-only dir)."""
    k = source_kind(path, c.kinds)
    if k is None:
        return False
    if k.name != CARGO:
        return not (c.ws_old.in_dev_only(path) or c.ws_new.in_dev_only(path))
    if not (c.ws_new.is_source(path) and (kind is Diff.A or c.ws_old.is_source(path))):
        return False
    if path in c.ws_old.build_scripts | c.ws_new.build_scripts:
        return False
    try:
        facts = [mod_facts(c.new, c.ws_new, path)] + ([mod_facts(c.old, c.ws_old, path)] if kind is Diff.M else [])
        if any(not f.found or f.gated for f in facts):
            return False
        return unit_test_ok(path, c.old.read(path), c.new.read(path) or "", c.paths.ids, c.proof_free(path),
                            any(f.cfg_test for f in facts))
    except ListerError:
        return False


def _own_test_fn(c: _Ctx, path: str) -> bool:
    """OWN_TEST_FN: every changed line inside a fn absent at base, each a test fn with no ignore, unnamed by any cell
    and by the base file, and the file outside those spans byte-identical."""
    old, new = c.old.read(path), c.new.read(path)
    try:
        before = {f.path for f in test_fns(path, old, dir_reader_at(c.old))}
        added = [f for f in test_fns(path, new, dir_reader_at(c.new)) if f.path not in before]
    except ListerError:
        return False
    lines = new.splitlines(keepends=True)
    if not added or any(f.ignore.when is not IgnoreWhen.NEVER or f.id in c.paths.ids or
                        re.search(rf"\b{re.escape(f.path.rsplit('::', 1)[-1])}\b", old) for f in added):
        return False
    drop = set()
    for f in added:
        first, end = _item_lines(lines, f.span)
        while first > 0 and not lines[first - 1].strip():  # the blank lines separating the new fn go with it
            first -= 1
        while end < len(lines) and not lines[end].strip() and first == 0:
            end += 1
        drop.update(range(first, end))
    return "".join(ln for n, ln in enumerate(lines) if n not in drop) == old


def _item_lines(lines: list[str], span: tuple[int, int]) -> tuple[int, int]:
    """[first, end) line indexes of a listed fn with its attribute and doc lines above it."""
    first = span[0] - 1
    while first > 0 and lines[first - 1].lstrip().startswith(("#[", "///")):
        first -= 1
    return first, span[1]


def dir_reader_at(tree: Tree) -> Reader:
    """The Reader of the files of one rev.

    tags: reader, tree, revision, files, read, git, adapter, snapshot
    """
    return tree.read


def _index_ok(c: _Ctx) -> bool:
    """Every index path at w equals the index writer's generation at w, byte for byte."""
    want = c.index()
    have = {f for f in c.new.files if f.startswith(INDEX_PATHS[0]) or f == INDEX_PATHS[1]}
    return have == set(want) and all(c.new.read(f) == want[f] for f in have)


def _renamed(c: _Ctx, path: str, old: str) -> PathClass:
    """A rename is never an allowed shape: its first off-list class by its old or its new path (ROW_TEST, then
    SHARED_TEST, else OTHER), so moving a test file or fixture away is still a judge input."""
    got = {_off_list(c, Diff.D, old), _off_list(c, Diff.A, path)}
    return next((k for k in (PathClass.ROW_TEST, PathClass.SHARED_TEST) if k in got), PathClass.OTHER)


def _off_list(c: _Ctx, kind: Diff, path: str) -> PathClass:
    if path in c.planned or (kind is Diff.A and path in c.named):
        return PathClass.ROW_TEST
    gated = False
    if path.endswith(".rs") and kind is not Diff.D:
        try:
            gated = mod_facts(c.new, c.ws_new, path).gated
        except ListerError:
            gated = False
    if shared_test(path, c.ws_new, gated) or c.ws_old.in_dev_only(path):
        return PathClass.SHARED_TEST
    if kind in (Diff.A, Diff.M) and path not in c.paths.src and _source_ok(c, kind, path):
        return PathClass.SOURCE
    return PathClass.OTHER


def judge_report(repo, base: str, head: str, paths: ProofPaths, named=frozenset(), plan: str = "",
                 index: Callable[[], Mapping[str, str]] | None = None) -> JudgeReport:
    """Every path base...head changes, classed, plus one INPUT entry per protected input whose value differs. `named`:
    the test files rows own at w; `index`: the index writer's generation at head ({path: text}), None to fail every
    index path closed. AnchorsGitError, JudgeConfigError: nothing is judged on a guess.

    tags: judge, report, changed paths, classify, base, head, merge base, input entries, protected, index, proof paths, fail closed, diff
    """
    mb = git_checked(repo, "merge-base", base, head).strip()
    old, new = Tree(repo, mb), Tree(repo, head)
    fpath = functions_at(repo, mb)
    c = _Ctx(old, new, workspace(old), workspace(new), paths,
             frozenset(planned_tests(repo, mb, fpath, plan)) | {test_file(i) for i in paths.ids},
             frozenset(named), index, fpath, kinds(toml_at(repo, mb, "overhaul.toml")))
    entries = [JudgedPath(path, kind, _renamed(c, path, prev) if kind is Diff.R else
                          _allowed(c, kind, path) or _off_list(c, kind, path), old=prev)
               for kind, path, prev in _diff(repo, mb, head)]
    entries += [JudgedPath(i.id.split(":", 1)[1].split("#")[0], Diff.M, PathClass.INPUT, i.id)
                for i in protected_inputs(old, new, c.ws_old, c.ws_new)]
    return JudgeReport(mb, tuple(entries))


def _fn_tokens(path: str, text: str, span: tuple[int, int]) -> tuple:
    lines = text.splitlines(keepends=True)
    first, end = _item_lines(lines, span)
    body = "".join(lines[first:end])
    return tuple(t for _, t, _ in rust_src.tokens(body)) if path.endswith(".rs") else tuple(body.split())


def proof_test_changes(repo, base: str, w: str, rows: Mapping[str, tuple]) -> tuple[str, ...]:
    """The proof tests the push changes (one reader on every path): `rows` {row: (cell ids, property file)} at base,
    expanded by proof_tests at base; each id whose fn changed tokens or attributes, is absent at w (its file deleted
    included) or, named but absent at base, is written at w.

    tags: proof tests, changed, tokens, attributes, absent, deleted, written, rows, base, ids, merge base, fn, push
    """
    mb = git_checked(repo, "merge-base", base, w).strip()
    old, new = Tree(repo, mb), Tree(repo, w)
    ids = sorted(frozenset().union(*(proof_tests(i, p, old.read) for i, p in rows.values())) if rows else ())
    fns = {}
    for tree in (old, new):
        for file in {test_file(i) for i in ids}:
            text = tree.read(file)
            fns[tree.rev, file] = {} if text is None else {f.id: (f, text) for f in test_fns(file, text, tree.read)}
    out = []
    for i in ids:
        a, b = fns[mb, test_file(i)].get(i), fns[w, test_file(i)].get(i)
        if a is None:
            out += [i] if b is not None else []
        elif b is None or a[0].ignore != b[0].ignore or a[0].platform != b[0].platform or \
                _fn_tokens(test_file(i), a[1], a[0].span) != _fn_tokens(test_file(i), b[1], b[0].span):
            out.append(i)
    return tuple(out)


def _bangs(toks):
    """Token indexes of each `!` after an ident (a macro invocation, or `!=` when `=` follows)."""
    return [j for j in range(1, len(toks) - 1) if toks[j][:2] == ("punct", "!") and toks[j - 1][0] == "ident"]


def _depths(toks, idxs):
    """{token index: its bracket depth} for each of `idxs`, by rust_src.depth over consecutive stretches."""
    out, at, d = {}, 0, 0
    for i in sorted(set(idxs)):
        d += rust_src.depth(toks, at, i)
        out[i], at = d, i
    return out


def main(argv=None):
    """Command-line entry: print the planned tests a branch touches.

    tags: main, cli, argparse, entry point, anchors, repo, base, head, functions, planned tests, touched, report, command line
    """
    ap = argparse.ArgumentParser(description="planned tests are anchors")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--functions", default="spec/FUNCTIONS.md")
    ap.add_argument("--plan", default="")
    a = ap.parse_args(argv)
    bad = touched_anchors(a.repo, a.base, a.head, a.functions, a.plan)
    for p in bad:
        print(p)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
