"""codewatch.py: the one owner of "the code a loop loaded changed" (parallel-build-core section 6, R0).

- One definition of changed: the content id (sha256 of the bytes, CRLF read as LF), so a touched file with the same
  bytes is no change and a copy on another drive or clock compares equal. `code_id` folds many into one short id.
- What is watched is what the loop loaded, never a hand list: `loaded(roots)` is the file of every module in
  sys.modules under `roots`. A loop re-takes it each round (Watch), so a module it imports at call time joins on the
  round it loads, with the content it loaded, and only a later change to it counts.
- `changed` holds a restart back while any watched module fails to parse (an install still writing files).
- `kit_layout` is the one kit layout for every host (N40): named skills' scripts as a skills folder
  (`<skill>/scripts/...`, the engine beside fleet-train), so the one bootstrap resolves inside any copy of it.
  `pin` copies it into a folder keyed by its content id, so a check re-enters from a copy that a skill sync mid-check
  never changes (M3d); fleet-train desk.py sends it to a second machine; a cloud bundle reuses it (M3c).
- A code manifest (`CodeFile` records, `manifest`/`read_manifest`) lists what a process installed elsewhere runs: a
  RESIDENT file it loads once and keeps, a PER_USE file it reads again at each use.
Callers: drive.py records its Watch in the drive lock (drivelock.record_code); land.py and plan_land.py started under
that holder refuse with drivelock.NOT_NOW when a module both loaded differs; supervise.py restarts drive when the
installed bytes of drive's modules moved.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import drivelock  # beside this script: the drive lock's record carries the holder's code


def content_id(f: Path) -> str:
    """Return the sha256 of a file's bytes with line endings normalized.

    tags: hash, content, id, sha256, file, bytes, line endings, normalize, fingerprint, identity, digest, checksum
    """
    return hashlib.sha256(Path(f).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_id(ids) -> str:
    """Combine content ids into one short sorted sha256 id.

    tags: hash, id, sha256, combine, ids, sorted, fingerprint, identity, digest, short id, pin, checksum
    """
    return hashlib.sha256("".join(sorted(ids)).encode()).hexdigest()[:16]


def stamp(paths) -> dict[Path, str]:
    """{path: content id} of the paths that exist (one removed between listing and read is left out).

    tags: hash, stamp, content id, paths, files, fingerprint, snapshot, missing file, race, map, checksum, code watch
    """
    out = {}
    for p in paths:
        try:
            out[p] = content_id(p)
        except FileNotFoundError:
            continue
    return out


def changed(born: dict, now: dict) -> list:
    """Paths whose stamp moved or that went away, when every path in `now` parses; else [] (wait for the writer).

    tags: change, detect, modified, moved, removed, files, stamp, compare, syntax check, compile, parse, wait for writer, code watch
    """
    def parses(p: Path) -> bool:
        return subprocess.run([sys.executable, "-c", f"compile(open(r'{p}',encoding='utf-8').read(),'m','exec')"],
                              capture_output=True).returncode == 0
    moved = [p for p in now if now[p] != born.get(p)] + [p for p in born if p not in now]
    return moved if moved and all(parses(p) for p in now) else []


def differs(theirs: dict, ours: dict) -> list:
    """Paths both stamps hold with different content ids: two processes running different code.

    tags: compare, differ, stamps, content id, mismatch, different code, two processes, stale code, diff, paths
    """
    return sorted(p for p in ours if p in theirs and theirs[p] != ours[p])


def loaded(roots) -> list[Path]:
    """The resolved file of every module in sys.modules (the running script included) under one of `roots`.

    tags: loaded modules, sys.modules, python, files, roots, resolve, imported code, running script, list, introspect, scan
    """
    tops = [Path(r).resolve() for r in roots]
    out = set()
    for mod in list(sys.modules.values()):  # a copy: another thread may import meanwhile
        f = getattr(mod, "__file__", None)
        if f and str(f).endswith(".py") and any((p := Path(f).resolve()).is_relative_to(t) for t in tops):
            out.add(p)
    return sorted(out)


def not_now(repo: Path, roots) -> str:
    """Why a process started under the drive lock's holder must not act: a module both loaded differs (an install
    landed after the holder started). '' when it runs under no holder, the holder recorded no code, or they agree.

    tags: stale code, refuse, drive lock, holder, installed code changed, restart, guard, compare, loaded modules, process, upgrade, mismatch
    """
    theirs = drivelock.holder_code(drivelock.inherited(repo))
    if moved := differs(theirs, stamp(loaded(roots))):
        return (f"NOT NOW: installed code changed since the drive started ({', '.join(p.name for p in moved)}); "
                "it restarts on the new code")
    return ""


class Watch:
    """The code a loop loaded, re-taken each round: `take()` adds modules loaded since, with their content then.

    tags: watch, code, loaded modules, snapshot, change detection, reload, restart, loop, stamp, content id, self update, monitor
    """

    def __init__(self, roots):
        self.roots = list(roots)
        self.born: dict[Path, str] = {}
        self.take()

    def take(self) -> dict[Path, str]:
        """Record modules loaded since the last call and return every module's content id.

        tags: snapshot, take, loaded modules, stamp, record, content id, watch, refresh, update, code
        """
        now = loaded(self.roots)
        self.born.update(stamp(p for p in now if p not in self.born))
        return dict(self.born)

    def changed(self) -> list:
        """The loop's modules whose installed bytes moved since they loaded (all parse); [] while none did.

        tags: change, detect, modified, installed code, loaded modules, bytes, stamp, compare, watch, reload, restart, syntax check
        """
        born = self.take()
        return changed(born, stamp(born))


PIN_SKIP = frozenset({"tests", "__pycache__"})  # never part of the code a kit runs
KIT_DOCS = "references"  # a skill's texts its briefs point to (search.md, tags.md), shipped beside its scripts


def kit_layout(skills_root: Path, skills, home: Path) -> dict[str, Path]:
    """The one kit layout (N40): {posix path in the kit: source file} for each named skill's scripts folder as
    `<skill>/scripts/...`, tests and caches left out, and `<home>/state` (pins included) when a home lies inside a
    scripts folder: state is never code; and its `<skill>/references/*.md`, which a host with no installed skills has
    nowhere else. A named skill with no scripts folder is a partial install.

    tags: layout, kit, skills, scripts folder, source files, posix path, state, exclude, tests, caches, partial install, walk, map
    """
    root, state = Path(skills_root), (Path(home) / "state").resolve()
    out: dict[str, Path] = {}
    for skill in skills:
        src = root / skill / "scripts"
        if not src.is_dir():
            raise FileNotFoundError(f"no {skill}/scripts in {root}: a partial install (see its SKILL.md Requires: line)")
        for folder, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in PIN_SKIP and (Path(folder) / d).resolve() != state)
            for name in sorted(files):
                f = Path(folder) / name
                out[f"{skill}/scripts/{f.relative_to(src).as_posix()}"] = f
        out |= {f"{skill}/{KIT_DOCS}/{f.name}": f for f in sorted((root / skill / KIT_DOCS).glob("*.md"))}
    return out


def pin(skills_root: Path, skills, home: Path) -> Path:
    """The pinned skills folder `<home>/state/pins/<id>/`: kit_layout copied, so the one bootstrap resolves inside the
    pin. `<id>` is the content id over every copied file's path and bytes, taken from the copy: a sync mid-copy pins
    what was copied, and the same files reuse one folder.

    tags: pin, copy, skills, snapshot, content id, immutable, state, folder, bootstrap, atomic, rename, install, version, freeze
    """
    pins = (Path(home) / "state").resolve() / "pins"
    pins.mkdir(parents=True, exist_ok=True)
    files = kit_layout(skills_root, skills, home)
    tmp = pins / f".new-{os.getpid()}-{time.monotonic_ns()}"
    try:
        for rel, src in files.items():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, tmp / rel)
        ids = stamp(tmp / rel for rel in files)
        dst = pins / code_id(f"{f.relative_to(tmp).as_posix()}:{cid}" for f, cid in ids.items())
        try:
            tmp.rename(dst)
        except OSError:  # the same files are pinned already (another check pinned them first)
            pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not dst.is_dir():
        raise OSError(f"pin {dst} not written")
    return dst


RESIDENT, PER_USE = "resident", "per_use"
MANIFEST = "code-manifest.txt"


@dataclass(frozen=True)
class CodeFile:
    """One file of a process's code: `path` relative to its install, `role` RESIDENT or PER_USE.

    tags: code file, path, role, resident, per use, manifest entry, validate, dataclass, process code, record, type
    """
    path: str
    role: str

    def __post_init__(self):
        if self.role not in (RESIDENT, PER_USE) or not self.path or " " in self.path:
            raise ValueError(f"not a code file: {self.role!r} {self.path!r}")


def manifest(files) -> str:
    """The manifest's text: one `<role> <path>` line per CodeFile.

    tags: manifest, serialize, text, lines, role, path, code files, write, format, list, encode
    """
    return "".join(f"{f.role} {f.path}\n" for f in files)


def read_manifest(text: str) -> list[CodeFile]:
    """The CodeFiles of a manifest's text; ValueError on a line that is not one.

    tags: manifest, parse, text, lines, role, path, code files, read, deserialize, decode, validate, error
    """
    return [CodeFile(path, role) for role, _, path in (line.partition(" ") for line in text.splitlines() if line)]
