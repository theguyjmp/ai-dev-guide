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
import posixpath
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

import rust_src  # beside this script: the one Rust token and item scanner (read only inside test_fns)
import rust_tests  # beside this script: the one rule of which include! a test file may hold

# every skill module anchors reads (the lister's scanners; entry_match and fntable inside row_class and
# acceptance_items): its code identity
LISTER_MODULES = ("anchors", "rust_src", "rust_tests", "entry_match", "fntable")


def git(repo, *args):
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    return p.stdout if p.returncode == 0 else ""


def plan_commit(repo, base, functions="spec/FUNCTIONS.md"):
    try:
        conf = tomllib.loads(git(repo, "show", f"{base}:overhaul.toml"))
    except tomllib.TOMLDecodeError:
        conf = {}
    pinned = str((conf.get("probe") or {}).get("plan_commit") or "").strip()
    if pinned:
        return pinned
    added = git(repo, "log", "--diff-filter=A", "--format=%H", "--reverse", base, "--", functions).split()
    return added[0] if added else ""


def scope_dirs(kinds=None) -> list[str]:
    """The dirs every kind's anchor scope sits under (its dirs and property dir), as a git pathspec."""
    return sorted({d for k in (BUILTIN if kinds is None else kinds).values() for d in (*k.dirs, k.property_dir)})


def named_tests(text: str, kinds=None) -> set[str]:
    """Test paths FUNCTIONS names anywhere in its text (`<path>::`), outside fntable on purpose: a superset of the
    acceptance cells (prose and other tables included), so an anchor is never missed; a path in a kind's scope dirs
    with its suffix (the built-ins: tests/**.py, tests/**.rs)."""
    out = set()
    for k in (BUILTIN if kinds is None else kinds).values():
        dirs = "|".join(re.escape(d) for d in (*k.dirs, k.property_dir))
        out.update(re.findall(rf"((?:{dirs})/[\w./-]+{re.escape(k.suffix)})::", text))
    return out


def planned_tests(repo, base, functions="spec/FUNCTIONS.md", plan="", kinds=None):
    """Every anchor at base under `kinds` (BUILTIN when None): the plan commit's test files, the test files on base
    that FUNCTIONS at base names in an acceptance cell, and the test files any `plan:` commit up to base touched."""
    plan, scope = plan or plan_commit(repo, base, functions), scope_dirs(kinds)
    planned = set(git(repo, "ls-tree", "-r", "--name-only", plan, "--", *scope).splitlines()) if plan else set()
    on_base = set(git(repo, "ls-tree", "-r", "--name-only", base, "--", *scope).splitlines())
    planned |= on_base & named_tests(git(repo, "show", f"{base}:{functions}"), kinds)
    planned |= set(git(repo, "log", "--format=", "--name-only", "-E", "--grep=^plan:", base, "--", *scope).split())
    return {p for p in planned if is_test(p, BUILTIN if kinds is None else kinds)}


def touched_anchors(repo, base, head, functions="spec/FUNCTIONS.md", plan="", kinds=None):
    """Planned test files the branch head modifies, renames or deletes relative to base."""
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
    `held`, the harness's RowProof.HELD, J6 and C3 type theirs with it; a new reason is a member here, never a type."""
    INPUTS = "inputs"  # a judge input changed, the inputs named
    NO_VERDICT = "no_verdict"  # a proof test not reported passed, its ids and whys named
    HELPERS = "helpers"  # C3: a helper the proof tests load is not proven yet


def held_reason_types(text):
    """(line, name) of each enum class in Python source `text` with an INPUTS member: a held-reason type, which only
    HeldWhy may be. The skill's and the harness's tests scan their code with it (no second reason type, N1a)."""
    def names(node):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        return {t.id for t in targets if isinstance(t, ast.Name)}

    return [(c.lineno, c.name) for c in ast.walk(ast.parse(text)) if isinstance(c, ast.ClassDef)
            and any((b.id if isinstance(b, ast.Name) else getattr(b, "attr", "")).endswith("Enum") for b in c.bases)
            and any("INPUTS" in names(s) for s in c.body)]


class IgnoreWhen(StrEnum):
    NEVER = "never"
    ALWAYS = "always"
    OFF_HOST = "off_host"  # ignored on a host where its cfg holds


class CfgOp(StrEnum):
    NAME = "name"  # `windows`
    KEY = "key"  # `target_os = "linux"`
    NOT = "not"


# Rust's target_os values whose target family is unix (rustc --print cfg); a host is named by its target_os
UNIX_OS = frozenset({"linux", "macos", "ios", "android", "freebsd", "netbsd", "openbsd", "dragonfly", "solaris", "illumos"})
CFG_NAMES = {"windows": lambda os: os == "windows", "unix": lambda os: os in UNIX_OS}  # each name's value on a host
CFG_KEYS = {"target_os": lambda value, os: value == os}  # each key's value on a host
HOSTS = {"win32": "windows", "linux": "linux", "darwin": "macos"}  # sys.platform -> target_os (FreeBSD: by prefix)


def host_os(platform: str = sys.platform) -> str:
    """The target_os of a host from its sys.platform; ValueError for a host no cfg value is known for."""
    os_ = HOSTS.get(platform) or ("freebsd" if platform.startswith("freebsd") else "")
    if not os_:
        raise ValueError(f"no target_os known for the host platform {platform!r}")
    return os_


@dataclass(frozen=True)
class Cfg:
    """A cfg predicate the grammar allows. A widening adds one op, name or key with its `on`, so `on` stays total."""
    op: CfgOp
    name: str = ""
    args: tuple[Cfg, ...] = ()
    value: str = ""  # a KEY's string

    def on(self, os: str) -> bool:
        if self.op is CfgOp.NAME:
            return CFG_NAMES[self.name](os)
        return CFG_KEYS[self.name](self.value, os) if self.op is CfgOp.KEY else not self.args[0].on(os)

    @property
    def text(self) -> str:  # for messages only
        if self.op is CfgOp.NOT:
            return f"not({self.args[0].text})"
        return self.name if self.op is CfgOp.NAME else f'{self.name} = "{self.value}"'


@dataclass(frozen=True)
class CfgGrammar:
    """The predicates one attribute position allows: its names, its keys, and whether `not(..)` wraps them."""
    names: frozenset[str]
    keys: frozenset[str] = frozenset()
    negation: bool = False


IGNORE_CFG = CfgGrammar(frozenset({"windows"}), negation=True)  # A3: `#[cfg_attr(<cfg>, ignore = "..")]`
PLATFORM_CFG = CfgGrammar(frozenset({"windows", "unix"}), frozenset({"target_os"}))  # P1: `#[cfg(<platform>)]` (ruling 12)


@dataclass(frozen=True)
class Ignore:
    when: IgnoreWhen
    cfg: Cfg | None = None  # set exactly when OFF_HOST

    def __post_init__(self):
        if (self.cfg is None) == (self.when is IgnoreWhen.OFF_HOST):
            raise ValueError(f"Ignore({self.when}) takes a cfg exactly when off_host")

    def runs_on(self, os: str) -> bool:
        return self.when is IgnoreWhen.NEVER or (self.when is IgnoreWhen.OFF_HOST and not self.cfg.on(os))


@dataclass(frozen=True)
class TestFn:
    """A test fn as cargo names it: `path` inside the file's module (the fn's name under this grammar), `id` =
    `rel::path`, `span` = (line, end_line), `proptest`: the fn sits in a `proptest!` block, `platform`: the cfg of
    its `#[cfg(..)]` (P1), None when every host compiles it."""
    path: str
    id: str
    ignore: Ignore
    span: tuple[int, int]
    proptest: bool
    platform: Cfg | None = None

    def compiled_on(self, os: str) -> bool:
        """Whether a host of target_os `os` compiles this test; where it does not, its proof is no verdict."""
        return self.platform is None or self.platform.on(os)


class ListerError(ValueError):
    """A test file the lister cannot name exactly; str() is its one line."""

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
    hashable: a reader keys a cache on the kinds it lists under."""
    name: str
    suffix: str
    dirs: tuple[str, ...]
    property_dir: str
    property_name: str
    entries: tuple[str, ...]

    def is_test(self, path: str) -> bool:
        """The anchor scope: a file of the kind's suffix under its dirs or its property dir, any depth."""
        return path.endswith(self.suffix) and _under(path, (*self.dirs, self.property_dir))

    def accepts(self, path: str) -> bool:
        """Where an acceptance item of the kind may sit: under its dirs with its suffix, never its property dir (a
        census is no acceptance test), and no `..` part (the one `..` refusal, for every kind)."""
        return self._accepted(path) and ".." not in path.split("/")

    def _accepted(self, path: str) -> bool:
        return path.endswith(self.suffix) and _under(path, self.dirs) and not _under(path, (self.property_dir,))


@dataclass(frozen=True)
class BuiltinKind(Kind):
    """A kind the skill spells in code (cargo, python): its scope and acceptance dir are today's rules, not data;
    `test_name` is its file-name rule inside tests/."""
    test_name: Callable[[str], bool] = field(default=lambda name: True, compare=False, repr=False)

    def is_test(self, path: str) -> bool:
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
    kind with no lister) given to the lister."""


def kinds(conf) -> Mapping[str, Kind]:
    """{name: Kind}: BUILTIN plus each `[kinds.<name>]` of the parsed overhaul.toml `conf`, holding exactly
    KIND_FIELDS; KindError (rel `overhaul.toml`) for a set the rules refuse."""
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
    entry_match.parse_entry refuses any other (KindError)."""
    return frozenset((*VERB_PREFIXES, *CLASSLESS_PREFIXES, *(e for k in kinds.values() for e in k.entries)))


def kind_of_path(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind whose anchor scope (Kind.is_test) admits `path`, else None."""
    return next((k for k in kinds.values() if k.is_test(path)), None)


def acceptance_kind(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind whose acceptance location (Kind.accepts) admits `path`, else None."""
    return next((k for k in kinds.values() if k.accepts(path)), None)


def kind_of_item(path: str, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """The kind of a file an acceptance cell or the lister names: acceptance_kind, else kind_of_path."""
    return acceptance_kind(path, kinds) or kind_of_path(path, kinds)


def is_test(path, kinds=BUILTIN):
    """A test file: one any kind's anchor scope admits (Kind.is_test); the built-ins: tests/**/test_*.py or
    tests/**/*_test.py, or any tests/**.rs (cargo test targets and helpers)."""
    return kind_of_path(path, kinds) is not None


def acceptance_items(cell: str) -> list[str]:
    """The items of an acceptance cell: each `;` part bare (fntable.bare), empties dropped. The one split of a cell."""
    import fntable  # inside: anchors also imports beside the scanner modules alone (an older kit)
    return [b for x in cell.split(";") if (b := fntable.bare(x))]


@dataclass(frozen=True)
class Verb:
    """A row whose entry is of the verb class (cli, http, lib, or prefix-less): code, tested by a built-in kind."""
    prefix: str


@dataclass(frozen=True)
class Declared:
    """A row whose entry prefix a declared kind claims (its `entries`)."""
    kind: Kind


@dataclass(frozen=True)
class NoClass:
    """A row whose entry prefix is known (CLASSLESS_PREFIXES) but neither the verb class nor any kind claims."""
    prefix: str


RowClass = Verb | Declared | NoClass


def row_class(row, kinds: Mapping[str, Kind] = BUILTIN) -> RowClass:
    """The class of a FUNCTIONS row (a mapping with an `entry` cell), from entry_match.parse_entry only; KindError for
    an entry prefix no kind knows (NoClass: a known prefix no kind claims)."""
    import entry_match  # inside: it imports anchors back, and anchors imports beside the scanner modules alone
    prefix = entry_match.parse_entry(row.get("entry", ""), kinds).prefix
    if prefix in VERB_PREFIXES:
        return Verb(prefix)
    return next((Declared(k) for k in kinds.values() if prefix in k.entries), NoClass(prefix))


def kind_of_row(row, kinds: Mapping[str, Kind] = BUILTIN) -> Kind | None:
    """A Declared row's kind; a Verb row's built-in kind its acceptance items name (kind_of_item of each item's file),
    None for none or two; None for NoClass. KindError as row_class."""
    cls = row_class(row, kinds)
    if isinstance(cls, Declared):
        return cls.kind
    if isinstance(cls, NoClass):
        return None
    found = {kind_of_item(test_file(i), kinds) for i in acceptance_items(row.get("acceptance", "")) if "::" in i}
    return found.pop() if len(found) == 1 and None not in found and next(iter(found)).name in BUILTIN else None


def property_file(fid, kind: Kind | str = BUILTIN[PYTHON]):
    """The plan's property file for function `fid` under `kind`: <property_dir>/<property_name with {id} = slug>
    <suffix>, slug lower-case with other runs `_` (F01 -> tests/property/test_f01.py; cargo .rs). A `str` is read as
    the built-in Kind of that suffix (rollover R7b: harness code still passing ".rs")."""
    if isinstance(kind, str):
        kind = next((k for k in BUILTIN.values() if k.suffix == kind), None) or _no_suffix(fid, kind)
    slug = re.sub(r"[^a-z0-9]+", "_", fid.lower()).strip("_")
    return f"{kind.property_dir}/{kind.property_name.format(id=slug)}{kind.suffix}"


def _no_suffix(fid, suffix):
    raise KindError(str(fid), f"no built-in kind has the suffix {suffix!r}")


def parse_cfg(toks, a, b, grammar: CfgGrammar = IGNORE_CFG) -> Cfg | None:
    """The Cfg of the predicate toks[a:b], or None for a predicate outside `grammar` (the position's)."""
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
    Other items (Python, unread, unlisted) are not this function's; ListerError for a refused file."""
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
    """A test item's file half and the rest after its first `::` (a test file path holds no `::`)."""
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
    """The Reader of the files under the directory `root` (a checkout or a copy of one)."""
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
    module a member declares (row M1); with no reader a member's `mod` is refused (R3)."""
    toks = rust_src.tokens(rust_tests.strip_derived_include(rel, text))
    return _Walk(rel, toks, rust_tests.derived_include(rel) is not None, read).listing()


def python_fns(rel: str, text: str, read: Reader | None = None) -> list[TestFn]:
    """Every `def`/`async def` of the Python test file `rel` at module level or in a class (nested classes too), as
    pytest names it: `path` the class names then the fn name joined by `::`, id `rel::path`. A def inside a def is
    not listed. ListerError for a file that does not parse. No ignore rule: each is Ignore(NEVER)."""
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
    literal (a conditional skip included), and a duplicate title in the file."""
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
    target): [] when it holds helpers only (helper_problem, at any depth through `read`), else ListerError."""
    if bad := helper_problem(rel, text, read, seen=frozenset({rel})):
        cls, line, shape = bad
        raise ListerError(rel, f"{shape} at line {line}: not in a helper module's grammar ({cls})")
    return []


def entry_module(rel: str, text: str) -> str | None:
    """The repo path of the module file a derived group root's `mod entry;` loads (F2: its `#[path]`, joined to the
    root's dir, else `<dir>/entry/mod.rs`), or None when `rel` declares no `mod entry;`. Read it after test_fns
    accepted `rel`, so its `#[path]` is F2's."""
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
        self.problems.append((CLASSES.index(cls), i, shape))

    def listing(self):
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
        `proptest! { .. }` of a member."""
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
        T2 block that is no T2 fn."""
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
        attributes after it), or (None, None) when a leading `#[cfg(..)]` holds any other predicate (R2)."""
        toks, (a, b) = self.toks, attrs[0]
        if [t for _, t, _ in toks[a:a + 4]] != ["#", "[", "cfg", "("] or rust_src.match_close(toks, a + 3) != b - 1:
            return None, attrs
        if (cfg := parse_cfg(toks, a + 4, b - 1, PLATFORM_CFG)) and len(attrs) > 1:
            return cfg, attrs[1:]
        self.attr_problem(a, b, "on a test fn")
        return None, None

    def exact_test(self, a):
        return [t for _, t, _ in self.toks[a:a + 4]] == ["#", "[", "test", "]"] and self.toks[a + 2][0] == "ident"

    def ignore(self, attrs):
        """A1-A3: `#[test]` alone, then `#[ignore = ".."]` or `#[cfg_attr(<cfg>, ignore = "..")]`; else the problem."""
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
        """A T2 block holds an optional leading `#![proptest_config(..)]`, then T2 fns only."""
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
        or under F2's `#[path]`."""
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
        form for that name (owned; any other attribute is left to `attributes`), else None."""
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
        `#[path]` module's child, or at its `#[path]`) exists once and holds helpers only (helper_problem)."""
        if bad := decl_problem(self.read, posixpath.dirname(self.rel), name, path, {self.rel}):
            self.problem(bad[0], i, bad[1])

    def attributes(self):
        """Every attribute no listed shape owns: N1 by name, a root's `#![expect(..)]`, else R1 (it holds `test`) or R2."""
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
        inner = "!" if self.toks[a + 1][1] == "!" else ""
        cls = "R1" if ("ident", "test") in {t[:2] for t in self.toks[a:b]} else "R2"
        self.problem(cls, a, f"the attribute `#{inner}[{self.toks[a + 2 + len(inner)][1]}..]`{' ' + where if where else ''}")


def module_dir(file: str, by_path: bool) -> str:
    """The directory rustc looks in for the `mod x;` children of the module file `file`: its own directory for a
    `mod.rs` or a `#[path]` module, else the directory named after it (`entry.rs` -> `entry/`)."""
    return posixpath.dirname(file) if by_path or posixpath.basename(file) == "mod.rs" else file[:-len(".rs")]


def decl_problem(read: Reader, where: str, name: str, path: str | None, seen) -> tuple[str, str] | None:
    """(class, shape) of the decl `mod <name>;` whose parent module looks in directory `where`, or None: its module
    file (at its `#[path]`, relative to `where`, else <where>/<name>.rs or <where>/<name>/mod.rs, as rustc resolves
    it) exists once and holds helpers only (helper_problem, its own decls judged the same way at any depth)."""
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
    judged with the file, so it is allowed."""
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
    """A git call the judge reads failed: nothing is judged on a guess (fail closed)."""
    def __init__(self, args, stderr: str):
        super().__init__(f"git {' '.join(map(str, args))}: {stderr.strip() or 'failed'}")
        self.git_args, self.stderr = tuple(args), stderr


class JudgeConfigError(ValueError):
    """A config the judge reads (overhaul.toml, Cargo.toml, Cargo.lock, a kind) does not parse at a rev."""


def git_checked(repo, *args) -> str:
    """git's stdout, or AnchorsGitError on a non-zero exit (the judge's one git call; `git` above stays for the
    anchors' callers that read an absence as empty)."""
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    if p.returncode != 0:
        raise AnchorsGitError(args, p.stderr)
    return p.stdout


def show_at(repo, rev: str, path: str) -> str | None:
    """`path`'s text at `rev`, None when the rev holds no such path (the one allowed absence); any other failure
    (a bad rev, an unreadable object) raises AnchorsGitError."""
    if not git_checked(repo, "ls-tree", "--name-only", rev, "--", path).strip():
        return None
    return git_checked(repo, "show", f"{rev}:{path}")


def toml_at(repo, rev: str, path: str) -> dict:
    """A TOML file at `rev`, {} when absent; JudgeConfigError when it does not parse (never read as {})."""
    text = show_at(repo, rev, path)
    try:
        return tomllib.loads(text) if text is not None else {}
    except tomllib.TOMLDecodeError as e:
        raise JudgeConfigError(f"{path} at {rev}: {e}") from e


def functions_at(repo, rev: str) -> str:
    """The FUNCTIONS path `[paths] functions` of overhaul.toml at `rev` names (default spec/FUNCTIONS.md)."""
    return str((toml_at(repo, rev, "overhaul.toml").get("paths") or {}).get("functions") or "spec/FUNCTIONS.md")


def shrink_entry(line: str) -> tuple[str, int] | None:
    """(key, count) of a shrink-only list's `key count` line (no line ending), None for a comment or any other line:
    the one parser of the grammar (harness.list_entry delegates here)."""
    key, _, n = line.rpartition(" ")
    return (key, int(n)) if key and not line.startswith("#") and n.isdigit() else None


def proof_tests(ids, prop: str, read: Reader, kinds: Mapping[str, Kind] = BUILTIN) -> frozenset[str]:
    """A row's proof tests (ownership 14): its test-list ids taken whole, plus every test fn the lister finds in its
    property file `prop` in the tree `read` reads (none when the file is absent). The one builder of the set; a
    property file the lister refuses raises ListerError (never a smaller set)."""
    text = read(prop) if prop else None
    found = [] if text is None else test_fns(prop, text, read, kinds)
    return frozenset(ids) | {f.id for f in found}


@dataclass(frozen=True)
class BarPush:
    """One push of a gate's candidate: its judge-input change (`input_change`), and whether it is a record push (a
    commit the gate's own bookkeeping wrote, its paths pinned by its writer's guard)."""
    inputs: frozenset[str]
    record: bool = False


def gate_bar(pushes) -> frozenset[str]:
    """The judge inputs a candidate changes: the union of `inputs` over its pushes but the record ones."""
    return frozenset().union(*(p.inputs for p in pushes if not p.record))


class Judge(StrEnum):
    """The verdict on a row's judge at a gate, checked in this order; UNCHANGED is the one verdict a passing row may
    be proven under. A verdict, not a held reason: RowLanding.state maps it onto HeldWhy in one place (N1a)."""
    NO_PROOF_TEST = "no_proof_test"
    UNKNOWN = "unknown"  # no bar recorded (a record from before the bar): fail closed
    INPUTS = "inputs"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class JudgeCall:
    row: str
    verdict: Judge
    inputs: frozenset[str] = frozenset()  # the bar entries judging the row (INPUTS only)


def judge_call(row: str, proof: frozenset[str], bar: frozenset[str] | None,
               reads: Callable[[str, str], bool] | None = None) -> JudgeCall:
    """The one judge decision (ownership 16). `proof`: the row's proof tests after the caller's kind filter; `bar`:
    `gate_bar` of the candidate, None when unrecorded; `reads(input, row)`: the lister's reach fact, None until it
    exists (every bar entry then judges every row: fail closed)."""
    if not proof:
        return JudgeCall(row, Judge.NO_PROOF_TEST)
    if bar is None:
        return JudgeCall(row, Judge.UNKNOWN)
    hit = frozenset(i for i in bar if reads is None or reads(i, row))
    return JudgeCall(row, Judge.INPUTS, hit) if hit else JudgeCall(row, Judge.UNCHANGED)


class IdFact(StrEnum):
    """What a runner's report says of one test name, read by exact name only."""
    OK = "ok"
    FAILED = "failed"
    IGNORED = "ignored"  # a skip, an xfail or xpass, a TAP SKIP or TODO: no verdict, never OK


class IdOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NONE = "none"  # no verdict


class IdWhy(StrEnum):
    """Why an id has no verdict (verdict A1's names)."""
    NO_REPORT = "no_report"  # no reporter for the runner, or no summary line with exit 0
    ABSENT = "absent"  # the report holds no line for the id
    IGNORED = "ignored"


@dataclass(frozen=True)
class IdResult:
    outcome: IdOutcome
    why: IdWhy | None = None


def _fold(facts: dict[str, IdFact], name: str, fact: IdFact) -> None:
    """One name reported more than once (two targets, a parametrized node's instances): FAILED wins, then IGNORED;
    OK only when every report is OK."""
    old = facts.get(name)
    facts[name] = fact if old is None or fact is IdFact.FAILED or (fact is IdFact.IGNORED and old is IdFact.OK) \
        else old


LIBTEST_LINE = re.compile(r"^test (\S+) \.\.\. (ok|FAILED|ignored)\b", re.M)
LIBTEST_STDOUT = re.compile(r"^---- (\S+) stdout ----", re.M)
LIBTEST_FAILURES = re.compile(r"^failures:\r?\n((?:    \S+\r?\n?)+)", re.M)
LIBTEST_FACT = {"ok": IdFact.OK, "FAILED": IdFact.FAILED, "ignored": IdFact.IGNORED}


def libtest_read(output: str) -> dict[str, IdFact]:
    facts: dict[str, IdFact] = {}
    for name, word in LIBTEST_LINE.findall(output):
        _fold(facts, name, LIBTEST_FACT[word])
    names = set(LIBTEST_STDOUT.findall(output))
    for block in LIBTEST_FAILURES.findall(output):
        names.update(x.strip() for x in block.splitlines() if x.strip())
    for name in names:
        _fold(facts, name, IdFact.FAILED)
    return facts


def libtest_report(cmd: str) -> str:
    """`--format pretty` after the command's `--` (one added when absent): names every test, overriding `-q`."""
    head, sep, tail = cmd.partition(" -- ")
    return f"{head} -- --format pretty {tail}".rstrip() if sep else f"{cmd} -- --format pretty"


PYTEST_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS) (\S+)", re.M)
PYTEST_FACT = {"PASSED": IdFact.OK, "FAILED": IdFact.FAILED, "ERROR": IdFact.FAILED, "XFAIL": IdFact.IGNORED,
               "XPASS": IdFact.IGNORED}


def pytest_read(output: str) -> dict[str, IdFact]:
    """`-rA` summary lines by node id; a parametrized node's instances fold onto the node (OK only when every
    instance is OK). A skipped node prints no node line: absent."""
    facts: dict[str, IdFact] = {}
    for word, node in PYTEST_LINE.findall(output):
        fact = PYTEST_FACT[word]
        _fold(facts, node, fact)
        if node.endswith("]") and "[" in node:
            _fold(facts, node[:node.index("[")], fact)
    return facts


TAP_LINE = re.compile(r"^\s*(not ok|ok)\b(?:\s+\d+)?(?:\s+-)?\s*([^#\r\n]*?)\s*(#\s*(\w+).*)?$", re.M)


def tap_read(output: str) -> dict[str, IdFact]:
    """TAP `ok N - name` / `not ok N - name`; a `# SKIP` or `# TODO` directive (any case) is IGNORED."""
    facts: dict[str, IdFact] = {}
    for status, name, _, directive in TAP_LINE.findall(output):
        if name:
            fact = IdFact.IGNORED if directive.lower() in ("skip", "todo") else \
                IdFact.OK if status == "ok" else IdFact.FAILED
            _fold(facts, name, fact)
    return facts


@dataclass(frozen=True)
class Reporter:
    """One test runner's per-id report: `used_by` finds its commands, `report` makes a command name every test,
    `read` maps a run's output to {reported name: IdFact}, `summary` is the line a finished run prints, `name_of`
    the reported name of a test id (the one derivation the command builder's selector shares). A runner is one
    entry of REPORTERS (the extension seam)."""
    name: str
    used_by: re.Pattern
    report: Callable[[str], str]
    read: Callable[[str], dict[str, IdFact]]
    summary: re.Pattern
    name_of: Callable[[str], str]


def selector_name(item: str) -> str:
    """The name a selector passes for a test id and its runner reports: the id's part after the file."""
    return split_item(item)[1] or item


LIBTEST = Reporter("libtest", re.compile(r"\bcargo\s+(?:\+\S+\s+)?test\b"), libtest_report, libtest_read,
                   re.compile(r"^test result: ", re.M), selector_name)
PYTEST = Reporter("pytest", re.compile(r"(?:-m\s+pytest|\bpytest(?:\.exe)?)(?![\w.])"), lambda cmd: f"{cmd} -rA",
                  pytest_read, re.compile(r"\b\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed)\b.* in [\d.]+s", re.M),
                  lambda item: item)
NODE_TEST = Reporter("node-test", re.compile(r"\bnode\b.*\s--test\b"),
                     lambda cmd: re.sub(r"\s--test\b", " --test --test-reporter=tap", cmd, count=1), tap_read,
                     re.compile(r"^\s*1\.\.\d+", re.M), selector_name)
REPORTERS = (LIBTEST, PYTEST, NODE_TEST)
TIMEOUT_CODES = (-1, 124)


def reporter_for(cmd: str) -> Reporter | None:
    """The reporter of the runner `cmd` starts, None for a runner no entry knows (its ids then have no verdict)."""
    return next((r for r in REPORTERS if r.used_by.search(cmd)), None)


def id_results(reporter: Reporter | None, output: str, code: int, ids) -> dict[str, IdResult]:
    """{id: IdResult} for every id of one run, total, first rule deciding (verdict A1's facts table): a timeout
    FAILs all; an id reported FAILED FAILs; with no summary line exit 0 is NONE NO_REPORT, else FAIL (a crash);
    IGNORED is NONE IGNORED; no line is NONE ABSENT; OK passes with exit 0 or when some reported test FAILED (the
    exit's cause), else FAILs. No reporter is NONE NO_REPORT for every id (never a count inference)."""
    ids = list(dict.fromkeys(ids))
    if reporter is None:
        return {i: IdResult(IdOutcome.NONE, IdWhy.NO_REPORT) for i in ids}
    if code in TIMEOUT_CODES:
        return {i: IdResult(IdOutcome.FAIL) for i in ids}
    facts, summary = reporter.read(output), bool(reporter.summary.search(output))
    failed = IdFact.FAILED in facts.values()
    out = {}
    for i in ids:
        fact = facts.get(reporter.name_of(i))
        out[i] = IdResult(IdOutcome.FAIL) if fact is IdFact.FAILED else \
            (IdResult(IdOutcome.NONE, IdWhy.NO_REPORT) if code == 0 else IdResult(IdOutcome.FAIL)) if not summary else \
            IdResult(IdOutcome.NONE, IdWhy.IGNORED) if fact is IdFact.IGNORED else \
            IdResult(IdOutcome.NONE, IdWhy.ABSENT) if fact is None else \
            IdResult(IdOutcome.PASS) if code == 0 or failed else IdResult(IdOutcome.FAIL)
    return out


class Ran(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NO_VERDICT = "no_verdict"


@dataclass(frozen=True)
class RanCall:
    row: str
    verdict: Ran
    ids: tuple[tuple[str, IdWhy | None], ...] = ()  # the ids behind a verdict other than PASSED, with their whys


def proof_ran(row: str, proof: frozenset[str], results: Mapping[str, IdResult]) -> RanCall:
    """Whether a row's proof tests ran and passed, by id: FAILED when any is FAIL, else NO_VERDICT when any is NONE or
    has no result (it never ran), else PASSED. A row proves only on judge_call UNCHANGED and this PASSED."""
    failed = tuple((i, None) for i in sorted(proof) if i in results and results[i].outcome is IdOutcome.FAIL)
    if failed:
        return RanCall(row, Ran.FAILED, failed)
    none = tuple((i, results[i].why if i in results else IdWhy.ABSENT) for i in sorted(proof)
                 if i not in results or results[i].outcome is IdOutcome.NONE)
    return RanCall(row, Ran.NO_VERDICT, none) if none else RanCall(row, Ran.PASSED)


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
