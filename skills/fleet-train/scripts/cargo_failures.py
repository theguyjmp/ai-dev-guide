"""The one `cargo test` output parser; a failed target no name accounts for is kept by its selector.
12-10: it also names the build files the toolchain itself calls damaged (damaged_files).

  py -3 cargo_failures.py <log>
"""
from __future__ import annotations

import re, sys
from dataclasses import dataclass, field

QUIET = re.compile(r"^(\S+) --- FAILED$", re.M)
VERBOSE = re.compile(r"^test (\S+)(?: - should panic)? \.\.\. FAILED$", re.M)
CAPTURED = re.compile(r"^---- (\S+) stdout ----$", re.M)
BLOCK_END = re.compile(r"^(?:---- \S+ stdout ----|failures:)$", re.M)  # the next captured block or cargo's name list
LISTED = re.compile(r"^failures:\n((?:    \S+\n)+)\ntest result: FAILED\.", re.M)
RESULT_FAILED = re.compile(r"^test result: FAILED\.", re.M)
# a workspace run names the package ("-p crate --lib"); a one-package run only the target ("--test acceptance_r1")
TARGET = re.compile(r"to rerun pass `((?:-p [\w-]+|--(?:lib|bins?|tests?|examples?|benches)(?: [\w-]+)?)"
                    r"(?: --(?:lib|bins?|tests?|examples?|benches)(?: [\w-]+)?)*)`")
CRASH = re.compile(r"to rerun pass `([^`]+)`\s*\n\s*Caused by:\s*\n\s*process didn't exit successfully: `[^`]*` "
                   r"\((exit code: (?!101\))[^)]*|signal: [^)]*)\)")
PASSED = re.compile(r"^test result: \w+\. (\d+) passed", re.M)
UNBUILT = re.compile(r"^error: could not compile `([\w-]+)`(?: \((?:\w+ )*?(?:lib|\w+ \"([\w-]+)\"))?", re.M)
LIB_UNBUILT = re.compile(r"^error: could not compile `([\w-]+)` \(lib\)", re.M)  # the library itself, not its tests
REFUSED = re.compile(r"^error: no (?:test|bin|example|bench) target named `([\w-]+)`", re.M)
# A link error's owners: the archive member or object holding an unresolved reference (`libX-<hash>.rlib(...)` or
# `X.<cgu>.<n>.rcgu.o`), never the linker's argument list. Logs may carry cargo's JSON escapes (a literal \r\n).
LINK_OWNER = re.compile(r"(?:\blib(\w+)-[0-9a-f]{16}\.rlib\([^)\s]*\)|(?<![\w.-])(\w+)\.\w+\.\w+\.rcgu\.o) : error LNK\d+")
UNRESOLVED = re.compile(r"unresolved external symbol (_R\w+)")
INSTANTIATING = re.compile(r".*Cs[0-9A-Za-z]*_(\d+)([A-Za-z]\w*)$")  # v0 mangling: the symbol's instantiating crate
# The toolchain's own "this build file is damaged, delete it and rebuild" errors, each naming the file: a PDB a killed
# link left corrupt (LNK1285) or could not write (LNK1201), a file the linker could not open (LNK1104: an output a dead
# process left locked, or a missing input, which the caller tells apart by where the file is), and a truncated rlib,
# rmeta or proc-macro dll rustc cannot read (E0786: the paths its notes name, up to the next error)
DAMAGED_LINK = re.compile(r"error (?:LNK1285: corrupt PDB file|LNK1201: error writing to program database"
                          r"|LNK1104: cannot open file) '([^'\n]+)'")
BAD_METADATA = re.compile(r"error\[E0786\]: found invalid metadata files for crate (.*?)(?=error[\[:]|\Z)", re.S)
ARCHIVE = re.compile(r"((?:[A-Za-z]:)?[\\/][^'\"\s]*?\.(?:rlib|rmeta|dll))(?![\w.])")
# A --message-format=json line (a test shard's build log), whole or cut at its start by the log's tail, and the string
# escapes in it
JSON_LINE = re.compile(r'^.*"message":.*\}\r?$', re.M)
JSON_ESCAPE = re.compile(r'\\(["\\/bfnrt]|u[0-9a-fA-F]{4})')
JSON_CHARS = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
# A rustc diagnostic's header and its primary span, the `-->` line right below it (a note's own `-->` comes later)
DIAGNOSTIC_AT = re.compile(r"^(error|warning)(?:\[\w+\])?: .*\n\s*--> (.+?):\d+:\d+[ \t]*$", re.M)
# A relative Rust source path a failure's text names (a test's panic message: `found: {"crates/a/src/b.rs": 2}`, either
# slash direction, a Debug-printed backslash doubled); never a `path:line` location, an absolute path or a longer word
NAMED_SOURCE = re.compile(r"(?<![\w./\\:-])((?:[\w.-]+[/\\]+)+[\w.-]+\.rs)(?!\w|:\d)")
SELECTOR = "-"  # a target selector ("-p crate --lib", "--test name") is a key; a test name never starts with it


@dataclass(frozen=True)
class CargoFailures:
    tests: tuple = ()  # failing test names, sorted
    targets: tuple = ()  # every failed target's selector ("-p crate --lib", "--test name"), in cargo's order
    unnamed: tuple = ()  # failed targets no printed name accounts for
    crashes: dict = field(default_factory=dict)  # {selector: "exit code: ..."}
    unbuilt: tuple = ()  # targets cargo could not compile, link or find (REFUSED), by crate or target name
    lib_packages: tuple = ()  # packages whose library cargo could not compile, as cargo names them
    linked: tuple = ()  # crates a link error names: its archive/object owners and unresolved symbols' crates
    damaged: tuple = ()  # build files the toolchain called damaged (damaged_files), as it names them

    @property
    def found(self) -> bool:
        return bool(self.tests or self.unnamed)

    @property
    def build_failed(self) -> bool:
        """A target did not build and no test ran to a failure: the output is a build or link error, not a red."""
        return bool(self.unbuilt) and not self.found

    def keys(self) -> list:
        """Plain strings for JSON (a name never starts with "-")."""
        return list(self.tests) + list(self.unnamed)

    def without(self, known: CargoFailures) -> CargoFailures:
        unnamed = tuple(t for t in self.unnamed if t not in known.unnamed)
        return CargoFailures(tuple(t for t in self.tests if t not in known.tests), self.targets, unnamed,
                             {t: c for t, c in self.crashes.items() if t in unnamed}, self.unbuilt, self.lib_packages,
                             self.linked, self.damaged)

    def describe(self, cap: int = 5) -> str:
        if not self.found:
            return "unit: no failed test target in the output (a build error?)"
        more = f" (+{len(self.tests) - cap} more)" if len(self.tests) > cap else ""
        parts = ["failing tests: " + ", ".join(self.tests[:cap]) + more] if self.tests else []
        parts += [f"`{t}` failed naming no test" + (f" ({self.crashes[t]})" if t in self.crashes else "")
                  for t in self.unnamed]
        return "unit: " + "; ".join(parts)


def parse(out: str) -> CargoFailures:
    out = (out or "").replace("\r\n", "\n")
    names = set(QUIET.findall(out)) | set(VERBOSE.findall(out)) | set(CAPTURED.findall(out))
    for block in LISTED.findall(out):
        names |= set(block.split())
    targets = tuple(dict.fromkeys(TARGET.findall(out)))
    crashes = {t: c for t, c in CRASH.findall(out) if t in targets}
    # an unaccounted target cannot be pinned: keep them all
    short = len(targets) - len(crashes) > len(RESULT_FAILED.findall(out))
    unnamed = tuple(t for t in targets if short or t in crashes)
    unbuilt_at = UNBUILT.findall(out)
    unbuilt = tuple(dict.fromkeys([(t or c).replace("-", "_") for c, t in unbuilt_at] + REFUSED.findall(out)))
    libs = tuple(dict.fromkeys(LIB_UNBUILT.findall(out)))
    return CargoFailures(tuple(sorted(names)), targets, unnamed, crashes, unbuilt, libs, linked_crates(out),
                         damaged_files(out))


def captured(out: str) -> dict:
    """{test: the output cargo captured for it}: from its `---- name stdout ----` line to the next block or cargo's
    `failures:` list (a panic's message and an assert_eq!'s `left:`/`right:` sides)."""
    out = (out or "").replace("\r\n", "\n")
    blocks = {}
    for m in CAPTURED.finditer(out):
        end = BLOCK_END.search(out, m.end())
        blocks.setdefault(m.group(1), out[m.end():end.start() if end else len(out)].strip("\n"))
    return blocks


def linked_crates(out: str) -> tuple:
    """Crate names a link error blames, in order: the archive or object owning each unresolved reference, then each
    unresolved symbol's instantiating crate (v0 `Cs<hash>_<len><name>` suffix). Std and registry crates may appear;
    the caller keeps the ones it can map to its workspace's packages."""
    out = unescaped(out)
    found = [a or o for a, o in LINK_OWNER.findall(out)]
    for sym in UNRESOLVED.findall(out):
        m = INSTANTIATING.search(sym)
        if m and len(m.group(2)) == int(m.group(1)):
            found.append(m.group(2))
    return tuple(dict.fromkeys(found))


def damaged_files(out: str) -> tuple:
    """The build files the toolchain called damaged, once each, as it names them: the linker's (DAMAGED_LINK), then
    every rlib, rmeta or proc-macro dll an E0786 error names. Deleting one and building again is the toolchain's own
    remedy; which of them a caller may delete (its own target's, never a toolchain or system library) is the
    caller's."""
    out = unescaped(out)
    return tuple(dict.fromkeys(DAMAGED_LINK.findall(out) + [p for b in BAD_METADATA.findall(out)
                                                            for p in ARCHIVE.findall(b)]))


def unescaped(out: str) -> str:
    """out with the string escapes of each --message-format=json line decoded (JSON_LINE: a link error's `\\r\\n`,
    a path's doubled backslashes), every other line as it is (a plain log's `\\\\?\\C:\\...` path is no escape)."""
    def line(m):
        return JSON_ESCAPE.sub(lambda e: chr(int(e.group(1)[1:], 16)) if e.group(1)[0] == "u"
                               else JSON_CHARS.get(e.group(1), e.group(1)), m.group(0))
    return JSON_LINE.sub(line, out or "")


def error_files(out: str) -> tuple:
    """The files rustc's errors are at, in order: each error's primary span (`--> path:line:col`, backslashes or not)
    as a repo-relative forward-slash path; never a warning's, nor an absolute path (a registry crate's)."""
    out = (out or "").replace("\r\n", "\n")
    files = (p.replace("\\", "/").removeprefix("./") for kind, p in DIAGNOSTIC_AT.findall(out) if kind == "error")
    return tuple(dict.fromkeys(f for f in files if not re.match(r"(?:[A-Za-z]:)?/", f)))


def named_files(out: str) -> tuple:
    """The repo-relative forward-slash Rust source paths a log's text names, in order, once: a tree-scan test's panic
    message lists the offending files. Never a `path:line:col` location (a panic's own test file, a diagnostic's
    span, a backtrace frame), nor an absolute path (a registry crate's)."""
    named = NAMED_SOURCE.findall((out or "").replace("\r\n", "\n"))
    return tuple(dict.fromkeys(re.sub(r"[/\\]+", "/", p).removeprefix("./") for p in named))


def from_keys(keys) -> CargoFailures:
    keys = list(keys or [])
    sel = tuple(k for k in keys if k.startswith(SELECTOR))
    return CargoFailures(tuple(sorted(k for k in keys if not k.startswith(SELECTOR))), sel, sel)


def passed(out: str) -> int:
    return sum(int(n) for n in PASSED.findall((out or "").replace("\r\n", "\n")))


if __name__ == "__main__":
    f = parse(open(sys.argv[1], encoding="utf-8", errors="replace").read())
    print(f.describe(cap=50), "| targets:", ", ".join(f.targets) or "-")
