"""anchors.py: planned tests are anchors (overhaul v3), and the one test lister. Python standard library, plus the
skill's Rust scanner modules (LISTER_MODULES).

    py -3 anchors.py --repo R --base <main sha> --head <branch sha> [--functions spec/FUNCTIONS.md] [--plan <sha>]

A test file (under tests/, named test_*.py or *_test.py, or any .rs file there) is an anchor, which a builder branch
may not modify, rename or delete, when it exists in the plan commit, when it is on --base and an acceptance cell of the
FUNCTIONS file at --base names it, or when a `plan:` commit before --base touched it (rolling plans add phases in later
plan commits). New test files are fine. The plan commit is overhaul.toml [probe] plan_commit at --base, else the first
commit that added the FUNCTIONS file. Prints each touched anchor and exits 1, or exits 0.
land.py calls touched_anchors() for every land, polish and probe fix included.

test_fns(rel, text) lists the test fns of a Rust test file as cargo names them (TestFn), under a closed grammar: the
shapes it can name exactly are listed, every other shape raises ListerError with its class (R1-R5), never a guess.
split_item and test_file are the one split of a test item (`<file>::<rest>`).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from enum import StrEnum

import rust_src  # beside this script: the one Rust token and item scanner (read only inside test_fns)
import rust_tests  # beside this script: the one rule of which include! a test file may hold

LISTER_MODULES = ("anchors", "rust_src", "rust_tests")  # every skill module the test lister reads: its code identity


def property_file(fid, suffix=".py"):
    """The plan's property tests for function `fid`: tests/property/test_<id>.py (F01 -> test_f01.py); Rust plans
    pass suffix=".rs" (proptest)."""
    return f"tests/property/test_{re.sub(r'[^a-z0-9]+', '_', fid.lower()).strip('_')}{suffix}"


def git(repo, *args):
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    return p.stdout if p.returncode == 0 else ""


def is_test(path):
    """A test file: tests/**/test_*.py or tests/**/*_test.py, or any tests/**.rs (cargo test targets and helpers)."""
    name = path.rsplit("/", 1)[-1]
    if path.startswith("tests/") and name.endswith(".rs"):
        return True
    return path.startswith("tests/") and name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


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


NAMED = re.compile(r"(tests/[\w./-]+\.(?:py|rs))::")


def planned_tests(repo, base, functions="spec/FUNCTIONS.md", plan=""):
    """Every anchor at base: the plan commit's test files, the test files on base that FUNCTIONS at base names in an
    acceptance cell, and the test files any `plan:` commit up to base touched."""
    plan = plan or plan_commit(repo, base, functions)
    planned = set(git(repo, "ls-tree", "-r", "--name-only", plan, "--", "tests").splitlines()) if plan else set()
    on_base = set(git(repo, "ls-tree", "-r", "--name-only", base, "--", "tests").splitlines())
    planned |= on_base & set(NAMED.findall(git(repo, "show", f"{base}:{functions}")))
    planned |= set(git(repo, "log", "--format=", "--name-only", "-E", "--grep=^plan:", base, "--", "tests").split())
    return {p for p in planned if is_test(p)}


def touched_anchors(repo, base, head, functions="spec/FUNCTIONS.md", plan=""):
    """Planned test files the branch head modifies, renames or deletes relative to base."""
    planned = planned_tests(repo, base, functions, plan)
    if not planned:
        return []
    out = []
    for line in git(repo, "diff", "--name-status", "-M", f"{base}...{head}").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0][:1] in "MDR" and parts[1] in planned:
            out.append(parts[1])
    return sorted(set(out))


class IgnoreWhen(StrEnum):
    NEVER = "never"
    ALWAYS = "always"
    OFF_HOST = "off_host"  # ignored on a host where its cfg holds


class CfgOp(StrEnum):
    NAME = "name"
    NOT = "not"


CFG_NAMES = {"windows": lambda os: os == "windows"}  # the cfg names the grammar allows, each with its value on a host


@dataclass(frozen=True)
class Cfg:
    """A cfg predicate the grammar allows. A widening adds one op or name with its `on`, so `on` stays total."""
    op: CfgOp
    name: str = ""
    args: tuple[Cfg, ...] = ()

    def on(self, os: str) -> bool:
        return CFG_NAMES[self.name](os) if self.op is CfgOp.NAME else not self.args[0].on(os)

    @property
    def text(self) -> str:  # for messages only
        return self.name if self.op is CfgOp.NAME else f"not({self.args[0].text})"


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
    `rel::path`, `span` = (line, end_line), `proptest`: the fn sits in a `proptest!` block."""
    path: str
    id: str
    ignore: Ignore
    span: tuple[int, int]
    proptest: bool


class ListerError(ValueError):
    """A test file the lister cannot name exactly; str() is its one line."""

    def __init__(self, rel: str, reason: str):
        super().__init__(f"test lister: {rel}: {reason}")
        self.rel, self.reason = rel, reason


def parse_cfg(toks, a, b) -> Cfg | None:
    """The Cfg of the predicate toks[a:b], or None for a predicate outside the grammar."""
    if b == a + 1 and toks[a][0] == "ident" and toks[a][1] in CFG_NAMES:
        return Cfg(CfgOp.NAME, toks[a][1])
    if b - a >= 4 and toks[a][:2] == ("ident", "not") and toks[a + 1][1] == "(" and rust_src.match_close(toks, a + 1) == b - 1:
        inner = parse_cfg(toks, a + 2, b - 1)
        return Cfg(CfgOp.NOT, args=(inner,)) if inner else None
    return None


def split_item(item: str) -> tuple[str, str]:
    """A test item's file half and the rest after its first `::` (a test file path holds no `::`)."""
    file, _, rest = item.partition("::")
    return file, rest


def test_file(item: str) -> str:
    return split_item(item)[0]


CLASSES = ("R1", "R2", "R3", "R4", "R5")  # refusal classes; a file reports its first problem of the first class
N1_DERIVES = {"Debug", "Deserialize", "PartialEq"}
N1_NAMES = {"serde", "expect"}  # outer attributes allowed on any item but a test fn
ENTRY_PATH = re.compile(r"\.\./[\w-]+/entry/mod\.rs")  # a group root's one `#[path]` form: a sibling test dir's entry


def test_fns(rel: str, text: str) -> list[TestFn]:
    """The test fns of the Rust test file `rel`, in source order, as cargo names them; ListerError for any shape
    outside the grammar (rows F1-F2, T1-T2, A1-A3, N1; refusals R1-R5)."""
    toks = rust_src.tokens(rust_tests.strip_derived_include(rel, text))
    return _Walk(rel, toks, rust_tests.derived_include(rel) is not None).listing()



class _Walk:
    """One pass over a test file's tokens: every attribute, `mod` item, depth-0 macro invocation and `include!`, and
    each test fn's place, attributes and name, judged against the grammar."""

    def __init__(self, rel, toks, root):
        self.rel, self.toks, self.root = rel, toks, root
        self.fns = rust_src.functions(toks)
        self.bangs = [j for j in range(1, len(toks) - 1) if toks[j][:2] == ("punct", "!") and toks[j - 1][0] == "ident"]
        self.depth = _depths(toks, [f["start"] for f in self.fns] + self.bangs)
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
        ignore = self.ignore(f["attrs"])
        if toks[start + 2][1] != "(":
            self.problem("R5", start, f"the test fn name `{toks[start + 1][1]}{toks[start + 2][1]}..`")
        elif ignore:
            name = toks[start + 1][1]
            return TestFn(name, f"{self.rel}::{name}", ignore, (f["line"], f["end_line"]), proptest)
        return None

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
        """A member holds no `mod` item; a derived group root holds exactly one `mod entry;`, bare or under F2's
        `#[path]`."""
        items, entry = rust_src.mod_items(self.toks), None
        for i, name, kind in items:
            if self.root and entry is None and kind == "decl" and name == "entry":
                entry = i
                attrs = rust_src.item_attrs(self.toks, i)
                if len(attrs) == 1 and self.entry_path(*attrs[0]):
                    self.owned.add(attrs[0][0])
            else:
                self.problem("R3", i, f"the {kind} `mod {name}`")
        known = {i for i, _, _ in items}
        for i, (k, t, _) in enumerate(self.toks):
            if (k, t) == ("ident", "mod") and i not in known:
                self.problem("R3", i, "a `mod` item the scanner cannot name")
        if self.root and entry is None and not items:
            self.problem("R3", 0, "a derived group root without `mod entry;`")

    def entry_path(self, a, b):
        toks = self.toks
        return b == a + 5 and toks[a + 2][:2] == ("ident", "path") and toks[a + 3][1] == "=" \
            and toks[a + 4][0] == "str" and bool(ENTRY_PATH.fullmatch(toks[a + 4][1]))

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
