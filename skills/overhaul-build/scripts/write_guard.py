"""write_guard.py: per-worker write limits (overhaul v3). A Claude Code PreToolUse hook for Edit, Write, MultiEdit and
NotebookEdit.

drive.py (and remote.py on a build host) writes it into each builder worktree's .claude/settings.json next to the
lint hook, and before each build or conflict pass writes that pass's limits to <worktree>/.claude/write-limits.json:
    {"job": "build F9", "allowed": ["src/alpha/f9.py", "tests/unit/"], "visibility": ["src/beta/"]}
`allowed` is the claim (the row's files cell or its module's paths) plus the unit-test dirs; `visibility` is where a
visibility-only edit is allowed (the content is checked after the build, as before). Paths are repo-relative: a dir
ends in /, * ? [ make a glob.

Reads the hook JSON on stdin (tool_input.file_path or notebook_path, cwd), finds write-limits.json at or above cwd and
refuses, with exit 2 and the reason on stderr (Claude Code hands it to the builder), a write outside the worktree
(scratch in the system temp dir excepted, never a git checkout there) or to a worktree path in neither list. No
limits file, or any setup problem, exits 0.
Bash can still write files: the post-build visibility check and the review stay the backstop for that.
That standalone hook and its three-key file are what every fence-off launch (worker.LAUNCHES) keeps.

The fenced policy (function-tags plan 8a), for a launch whose row has `fence` on: canon, the one path
canonicalizer (CanonPath); Policy, its one model, written once by save (with the session pointer) and read
by load; judge, the one write judgment (PROTECTED first, default deny); Policy.may_read, the one read
judgment; repo_path, the one map from a path to a pinned repo; outside_allowed, the door's Allowed test.
No policy, or any setup error, refuses every fenced write.
"""
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402  the source extensions (EXTS), one owner
from worker import Role  # noqa: E402  the one role list

LIMITS = Path(".claude") / "write-limits.json"
SHOW = 12  # allowed paths named in a refusal


def in_paths(path: str, allowed: list[str]) -> bool:
    """Whether a repo-relative file is under one of the allowed paths (a dir ends in /, * ? [ make a glob).

    tags: allowed paths, glob, fnmatch, prefix, directory, repo relative, predicate, write limit, match, path check, file scope @@
    """
    return any(fnmatch.fnmatchcase(path, p) if any(c in p for c in "*?[") else
               path.startswith(p) if p.endswith("/") else path == p for p in allowed)


def find_root(start: Path) -> Path | None:
    """Walk up from a directory to the one holding the limits file.

    tags: find, locate, project root, walk up, limits file, parent directories, search, directory, path, config lookup
    """
    for d in (start, *start.parents):
        if (d / LIMITS).is_file():
            return d
    return None


def under(path: str, root: str) -> bool:
    """Whether a path is the given root or lies under it.

    tags: path, under directory, prefix, normcase, containment, predicate, root, separator, subpath, inside, compare
    """
    path, root = os.path.normcase(path), os.path.normcase(root).rstrip("\\/")
    return path == root or path.startswith(root + os.sep)


def scratch(path: str) -> bool:
    """Whether path is a scratch file in the system temp dir: under it, and in no git checkout below it (a worktree
    or clone that itself sits under %TEMP% must not open its sibling checkouts to the builder).

    tags: scratch file, temp dir, system temp, git checkout, predicate, allowed write, path, realpath, sandbox, tempfile, outside repo @@
    """
    tmp = tempfile.gettempdir()
    for p, t in ((p, t) for p in (path, os.path.realpath(path)) for t in (tmp, os.path.realpath(tmp))):
        if under(p, t):
            dirs = (d for d in Path(p).parents if under(str(d), t) and os.path.normcase(str(d)) != os.path.normcase(t))
            return not any((d / ".git").exists() for d in dirs)
    return False


def refusal(event: dict) -> str:
    """Why this write is outside the limits, or '' when it is allowed (or there are no limits).

    tags: write guard, refuse, limits, allowed paths, tool input, file path, hook event, reason, scratch, notebook, root, deny write @@
    """
    tool = event.get("tool_input") or {}
    target = str(tool.get("file_path") or tool.get("notebook_path") or "")
    cwd = Path(os.path.abspath(event.get("cwd") or "."))
    root = find_root(cwd)
    if not target or root is None:
        return ""
    limits = json.loads((root / LIMITS).read_text(encoding="utf-8"))
    job = limits.get("job") or "pass"
    path = os.path.abspath(cwd / target)
    # a junction or subst drive may name the worktree two ways: plain first, then both fully resolved
    pairs = [(path, str(root)), (os.path.realpath(path), os.path.realpath(root))]
    inside = next(((p, r) for p, r in pairs if under(p, r)), None)
    if inside is None:
        if scratch(path):
            return ""
        return f"{Path(path).as_posix()} is outside your worktree {root.as_posix()}"
    rel = Path(os.path.relpath(*inside)).as_posix()
    allowed, vis = list(limits.get("allowed") or []), list(limits.get("visibility") or [])
    fold = (lambda s: s.lower()) if os.name == "nt" else (lambda s: s)
    if in_paths(fold(rel), [fold(p) for p in allowed + vis]):
        return ""
    more = f" (+{len(allowed) - SHOW} more)" if len(allowed) > SHOW else ""
    return (f"{rel} is outside the allowed paths of this {job}: "
            + ", ".join(allowed[:SHOW]) + more
            + (f"; visibility-only edits in: {', '.join(vis[:SHOW])}" if vis else ""))


# The fenced write policy (function-tags plan 8a, step TG13p). The hook (search_guard, TG13) resolves a session to
# (Role, Launch, Policy | None) and calls fenced_write_refusal, Policy.may_read and, for verbs, judge and canon.

NT = os.name == "nt"
SEP = "\\" if NT else "/"
POLICY_SCHEMA = "overhaul-policy/1"
LIMITS_NAME = "write-limits.json"
WRITTEN = "limits-written.json"  # in <guard>: the canonical key and sha256 of every limits file save wrote
LEAK_TERMS_ENV = "OVERHAUL_LEAK_TERMS"  # SEAM(AT3d): the path setting naming the private leak term list
PROTECTED_NAMES = frozenset({".git", ".claude", ".mcp.json", ".overhaul-kit"})  # any component, case-folded on NT
SHORT_GIT = re.compile(r"git~\d+")  # an 8.3 alias of .git that names no folder yet, so canon cannot resolve it
RESERVED = frozenset({"con", "prn", "aux", "nul", "conin$", "conout$",
                      *(f"{d}{n}" for d in ("com", "lpt") for n in "0123456789\u00b9\u00b2\u00b3")})
NT_BAD = frozenset('<>"|?*')
FENCED_EXTS = (".c", ".cc", ".cpp", ".h", ".hpp")  # [guard] read_fenced_exts' default: source a Read must be granted
PIN_TABLES = (("guard", None), ("commands", None), ("select", None), ("harness", "heavy_tests"), ("index", "repo"),
              ("tools", "floor"), ("tools", "trunk"))  # what the hook reads from a repo's overhaul.toml, copied at save
REPO_KEY = re.compile(r"[a-z][a-z0-9_-]{0,31}")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
GIT_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CEILING_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG",
                 "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
_MINT = object()  # only canon and HookSession.from_event hold it, so no caller types either


class PathRefused(ValueError):
    """A path form canon cannot resolve to one on-disk file: refused, never guessed (fail closed).

    tags: path, refuse, canonical, normalize, error, security, fence, windows, stream, device
    """


class PolicyError(ValueError):
    """A policy that cannot be built, saved or loaded: every fenced write is refused (default deny).

    tags: policy, error, refuse, fence, store, load, save, validate, security, config
    """


def _fold(s: str) -> str:
    return s.casefold() if NT else s


@dataclass(frozen=True)
class CanonPath:
    """An absolute path in its one on-disk form, made only by canon: every fence path decision takes one, never a
    str. Equal and hashed by `key` (case-folded on Windows, a case-insensitive volume; exact on Linux).

    tags: path, canonical, normalize, resolve, file, filesystem, fence, security, absolute, identity
    """
    path: str = field(compare=False)
    key: str = field(repr=False)
    _mint: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._mint is not _MINT:
            raise TypeError("a CanonPath is made only by write_guard.canon")

    def __str__(self) -> str:
        return self.path

    def under(self, other: "CanonPath") -> bool:
        """Whether this path is other or inside it, compared by key.

        tags: path, contains, inside, prefix, folder, tree, compare, filesystem, ancestor, check
        """
        return self.key == other.key or self.key.startswith(other.key.rstrip("\\/") + SEP)

    def parts(self) -> list[str]:
        """The key's components, the root and drive excluded.

        tags: path, split, component, segment, folder, name, parse, list, filesystem, key
        """
        return [p for p in self.key.split(SEP)[1:] if p]  # [0] is the drive (C:) on Windows, "" on Linux


def _made(path: str) -> CanonPath:
    return CanonPath(path, _fold(path), _MINT)


def _refuse(raw: str, why: str) -> PathRefused:
    return PathRefused(f"{raw!r}: {why}")


def _anchor(raw: str, s: str) -> tuple[str | None, str]:
    """(anchor, body) of an absolute form after the Git Bash and prefix mappings; (None, s) for a relative one."""
    if s == "~" or s.startswith(("~/", "~\\")):
        s = str(Path.home()) + s[1:]
    elif s.startswith("~"):
        raise _refuse(raw, "another user's home")
    if not NT:
        return ("/", s[1:]) if s.startswith("/") else (None, s)
    if s.startswith("/") and not s.startswith("//"):
        drive = re.match(r"/([A-Za-z])(?=/|$)", s)
        if drive:
            s = f"{drive.group(1).upper()}:\\" + s[2:]
        elif s == "/tmp" or s.startswith("/tmp/"):
            s = tempfile.gettempdir() + "\\" + s[4:]
        else:
            raise _refuse(raw, "a Git Bash path outside /<drive>/ and /tmp")
    s = s.replace("/", "\\")
    if s.startswith("\\\\?\\"):
        if not re.match(r"[A-Za-z]:\\", s[4:]):
            raise _refuse(raw, "a UNC or device path")
        s = s[4:]
    if s.startswith(("\\\\", "\\??\\")):
        raise _refuse(raw, "a UNC or device path")
    drive = re.match(r"([A-Za-z]):(.*)", s, re.DOTALL)
    if drive:
        if not drive.group(2).startswith("\\"):
            raise _refuse(raw, "a drive-relative path (no separator after the drive's colon)")
        return f"{drive.group(1).upper()}:\\", drive.group(2)[1:]
    if s.startswith("\\"):
        raise _refuse(raw, "a path from the current drive's root")
    return None, s


def _component(raw: str, comp: str) -> str:
    """One component in its on-disk spelling ('' to drop), or PathRefused."""
    if comp in ("", "."):
        return ""
    if comp == "..":
        raise _refuse(raw, "a .. component")
    if not NT:
        return comp
    if ":" in comp:
        comp, stream = comp.split(":", 1)
        if stream.casefold() not in (":$data", "$data"):
            raise _refuse(raw, "another stream")
    if set(comp) <= {".", " "}:
        raise _refuse(raw, "a component of dots and spaces only (.. included)")
    comp = comp.rstrip(". ")
    if NT_BAD & set(comp) or any(ord(c) < 32 for c in comp):
        raise _refuse(raw, "a character Windows refuses in a name")
    if comp.split(".")[0].rstrip(" ").casefold() in RESERVED:
        raise _refuse(raw, "a reserved device name")
    return comp


def canon(raw: str, cwd: str) -> CanonPath:
    """The one path canonicalizer of the fence (plan 8a): raw made absolute from cwd (Git Bash /c/, /tmp and ~
    mapped), then on Windows a long-path prefix, trailing dots and spaces and the default ::$DATA stream dropped, and
    every existing component's symlink, junction and 8.3 name resolved (a new file through its deepest existing
    ancestor). PathRefused for a form it cannot resolve: a .. component, a drive-relative path, another stream, a UNC
    or device path, a reserved name, an unreadable component. /dev/null is the one device.

    tags: path, canonical, normalize, resolve, symlink, junction, windows, security, fence, absolute
    """
    if not isinstance(raw, str) or not isinstance(cwd, str):
        raise TypeError("canon takes str raw and cwd")
    if not raw or "\x00" in raw:
        raise _refuse(raw, "empty or holding NUL")
    if raw == "/dev/null":
        return CanonPath("/dev/null", "/dev/null", _MINT)
    anchor, body = _anchor(raw, raw)
    if anchor is None:
        anchor, cbody = _anchor(raw, cwd)
        if anchor is None:
            raise _refuse(raw, f"relative to a relative cwd {cwd!r}")
        body = cbody + "/" + body
    comps = [c for c in (_component(raw, p) for p in re.split(r"[\\/]", body)) if c]
    for i in range(len(comps), -1, -1):
        try:
            real = os.path.realpath(os.path.join(anchor, *comps[:i]), strict=True)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as e:
            raise _refuse(raw, f"an unreadable component ({e.strerror or e})") from e
        if NT and real.startswith("\\\\"):
            raise _refuse(raw, "resolves to a UNC or device path")
        return _made(os.path.join(real, *comps[i:]))
    raise _refuse(raw, "no existing ancestor")


@dataclass(frozen=True)
class RepoPath:
    """A git tree path in a named repo, written `<repo>:<path>` with the ItemId repo key: a file, a folder ending in
    /, or '' for the whole tree. Not a filesystem path, so not canon's: compared byte for byte at the door.

    tags: repo, path, git, tree, claim, allowed, key, parse, policy, scope
    """
    repo: str
    path: str

    def __post_init__(self):
        p = self.path
        if not isinstance(self.repo, str) or not REPO_KEY.fullmatch(self.repo):
            raise PolicyError(f"repo key {self.repo!r} is no [index] repo key")
        if (not isinstance(p, str) or "\\" in p or "\x00" in p or p.startswith("/")
                or (p and any(c in ("", ".", "..") for c in p.removesuffix("/").split("/")))):
            raise PolicyError(f"{self.repo}:{p} is no git tree path")

    @classmethod
    def parse(cls, text: str) -> "RepoPath":
        """`<repo>:<path>` read back; PolicyError for a form with no repo key.

        tags: repo, path, parse, read, text, claim, key, git, policy, decode
        """
        repo, sep, path = str(text).partition(":")
        if not sep:
            raise PolicyError(f"{text!r} names no repo (write <repo>:<path>)")
        return cls(repo, path)

    def __str__(self) -> str:
        return f"{self.repo}:{self.path}"

    def covers(self, other: "RepoPath", fold: bool = False) -> bool:
        """Whether other is this entry's file, inside its folder, or in its whole tree; fold compares case-folded.

        tags: repo, path, contains, match, claim, allowed, compare, folder, prefix, check
        """
        mine, theirs = (self.path.casefold(), other.path.casefold()) if fold else (self.path, other.path)
        return self.repo == other.repo and (not mine or theirs == mine or
                                            (mine.endswith("/") and theirs.startswith(mine)))


def _freeze(v: object) -> object:
    if isinstance(v, Mapping):
        return MappingProxyType({str(k): _freeze(x) for k, x in v.items()})
    return tuple(_freeze(x) for x in v) if isinstance(v, (list, tuple)) else v


def _thaw(v: object) -> object:
    if isinstance(v, Mapping):
        return {k: _thaw(x) for k, x in v.items()}
    return [_thaw(x) for x in v] if isinstance(v, tuple) else v


@dataclass(frozen=True)
class Pin:
    """What the hook reads from one repo, fixed when the policy is saved: the remote's trunk commit (ls-remote, never
    a local ref) and the overhaul.toml tables PIN_TABLES names, so a session cannot move them after its save.

    tags: pin, repo, commit, config, toml, remote, trunk, policy, freeze, security
    """
    repo: str
    url: str
    commit: str
    toml_sha256: str
    tables: Mapping[str, Mapping[str, object]]

    def __post_init__(self):
        object.__setattr__(self, "tables", _freeze(self.tables))
        if not REPO_KEY.fullmatch(self.repo) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.commit):
            raise PolicyError(f"pin {self.repo}@{self.commit} names no repo key or commit")


def _git(cwd: str | Path | None, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in GIT_REDIRECTS}
    return subprocess.run(["git", *(["-C", str(cwd)] if cwd else []), *args], capture_output=True, env=env,
                          timeout=120, stdin=subprocess.DEVNULL, check=False)


def make_pin(repo: str, url: str, ref: str, git_dir: str | Path) -> Pin:
    """Pin repo at the remote's value of ref: `git ls-remote <url> <ref>`, fetch that commit into git_dir and copy the
    hook's tables from its overhaul.toml. PolicyError when the remote has no such ref or the fetch fails.

    tags: pin, remote, fetch, commit, toml, config, trunk, policy, git, save
    """
    full = ref if ref.startswith("refs/") else f"refs/heads/{ref}"
    out = _git(None, "ls-remote", url, full)
    shas = [ln.split("\t")[0] for ln in out.stdout.decode().splitlines() if ln.endswith("\t" + full)]
    if out.returncode or len(shas) != 1:
        raise PolicyError(f"ls-remote {url} {full}: no single ref ({out.stderr.decode().strip()[:200]})")
    if _git(git_dir, "fetch", "-q", "--no-tags", url, shas[0]).returncode:
        raise PolicyError(f"cannot fetch {shas[0]} from {url} into {git_dir}")
    blob = _git(git_dir, "cat-file", "blob", f"{shas[0]}:overhaul.toml")
    data = blob.stdout if blob.returncode == 0 else b""
    try:
        toml = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise PolicyError(f"{repo}@{shas[0]}: overhaul.toml unreadable: {e}") from e
    tables: dict[str, dict] = {}
    for table, key in PIN_TABLES:
        got = toml.get(table)
        if isinstance(got, dict) and (key is None or key in got):
            tables.setdefault(table, {}).update(got if key is None else {key: got[key]})
    return Pin(repo, url, shas[0], hashlib.sha256(data).hexdigest(), tables)


@dataclass(frozen=True)
class Policy:
    """What one fenced session may touch (plan 8a), the one model of both stores (an H record in <guard>, a worktree's
    limits file). Built by the Agent gate, the kit's claim or setup_policy; written once by save, read by load.
    guard is the hook's guard folder (PROTECTED); worktree is the limits file's worktree (None for an H record).

    tags: policy, fence, permission, write, read, claim, scope, security, model, session
    """
    role: Role
    repos: tuple[str, ...]
    roots: tuple[CanonPath, ...]
    allowed: tuple[RepoPath, ...]
    visibility: tuple[RepoPath, ...]
    read: tuple[RepoPath, ...]
    lane_ref: str
    scratch: CanonPath
    trace: CanonPath | None
    brief: CanonPath | None
    packet: str
    pins: tuple[Pin, ...]
    guard: CanonPath
    worktree: CanonPath | None = None

    def __post_init__(self):
        try:
            object.__setattr__(self, "role", Role(self.role))
        except ValueError as e:
            raise PolicyError(f"{self.role!r} is no worker.Role") from e
        paths = (self.scratch, self.guard, *self.roots, *(p for p in (self.trace, self.brief, self.worktree) if p))
        entries = (*self.allowed, *self.visibility, *self.read)
        problems = [
            (not self.repos or len(set(self.repos)) != len(self.repos)
             or not all(isinstance(r, str) and REPO_KEY.fullmatch(r) for r in self.repos), "distinct repo keys"),
            (not self.roots, "at least one root"),
            (not all(isinstance(p, CanonPath) for p in paths), "CanonPath paths"),
            (not all(isinstance(e, RepoPath) and e.repo in self.repos for e in entries), "entries of its repos"),
            (not all(isinstance(p, Pin) for p in self.pins)
             or sorted(p.repo for p in self.pins) != sorted(self.repos), "one pin per repo")]
        if any(bad for bad, _ in problems):
            raise PolicyError("a policy needs " + "; ".join(what for bad, what in problems if bad))

    def pin(self, repo: str) -> Pin:
        """The pin of one of this policy's repos.

        tags: pin, repo, lookup, policy, config, commit, toml, table, find, key
        """
        return next(p for p in self.pins if p.repo == repo)

    def checkout(self, key: str) -> CanonPath:
        """The working dir of a verb on repo key: the H brief folder's `<roots>/<key>` clone, or the limits file's
        worktree; PolicyError for a key outside repos.

        tags: checkout, worktree, clone, repo, folder, cwd, verb, policy, path, git
        """
        if key not in self.repos:
            raise PolicyError(f"repo {key!r} is outside this policy's repos: {', '.join(self.repos)}")
        return self.worktree or canon(os.path.join(self.roots[0].path, key), self.roots[0].path)

    def may_read(self, path: CanonPath) -> bool:
        """The one read judgment, default deny: its scratch and brief; on cloud the claim's .overhaul-kit/row/; a path
        under read, allowed or visibility; a file of a named repo that is no source file and that git tracks at
        its checkout's HEAD. A PROTECTED path refuses in every case but the first two.

        tags: read, permission, policy, fence, deny, file, access, security, allow, check
        """
        if not isinstance(path, CanonPath):
            raise TypeError("may_read takes a CanonPath (write_guard.canon), never a str")
        if path.under(self.scratch) or path == self.brief:
            return True
        try:
            if self.worktree and path.under(canon(os.path.join(self.worktree.path, ".overhaul-kit", "row"), "/")):
                return True
            found = None if protected(path, self) else _locate(path, self)
        except (PathRefused, PolicyError, OSError):
            return False
        if found is None:
            return False
        top, rp = found
        if any(e.covers(rp, NT) for e in (*self.read, *self.allowed, *self.visibility)):
            return True
        guard = self.pin(rp.repo).tables.get("guard", {})
        exts = {e.casefold() for e in (*index_api.EXTS, *guard.get("read_fenced_exts", FENCED_EXTS))}
        if not rp.path or os.path.splitext(rp.path)[1].casefold() in exts:
            return False
        return _git(top.path, "cat-file", "-e", f"HEAD:{rp.path}").returncode == 0


def _home_protected() -> list[CanonPath]:
    """The user-level PROTECTED locations: ~/.claude/ whole, the config dir and its .claude.json, the leak list."""
    home = str(Path.home())
    raws = [os.path.join(home, ".claude"), os.path.join(home, ".claude.json")]
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config:
        raws += [config, os.path.join(config, ".claude.json")]
    if os.environ.get(LEAK_TERMS_ENV):
        raws.append(os.environ[LEAK_TERMS_ENV])
    return [canon(r, home) for r in raws]


def _protected_name(name: str) -> bool:
    name = name.rstrip(". ").casefold() if NT else name
    return name in PROTECTED_NAMES or bool(NT and SHORT_GIT.fullmatch(name))


def protected(path: CanonPath, policy: Policy) -> str:
    """Why path is PROTECTED, '' when it is not: a .git (folder or gitfile, `.git.` and `GIT~1` included), .claude,
    .mcp.json or .overhaul-kit component; ~/.claude/; the config dir's .claude.json; the guard folder (records,
    session pointers, limits-written.json); the leak term list; the policy's own brief. Checked before any claim.

    tags: protected, fence, security, deny, path, config, secret, guard, settings, write
    """
    if not isinstance(path, CanonPath):
        raise TypeError("protected takes a CanonPath")
    name = next((p for p in path.parts() if _protected_name(p)), None)
    if name:
        return f"{path} holds the protected name {name}"
    for loc in (*_home_protected(), policy.guard):
        if path.under(loc):
            return f"{path} is under the protected {loc}"
    return f"{path} is this session's own brief" if path == policy.brief else ""


def _locate(path: CanonPath, policy: Policy) -> tuple[CanonPath, RepoPath] | None:
    """(git top-level, RepoPath) of path: its nearest ancestor holding .git, under policy.roots, whose origin URL is
    a pin's url; None for any other path."""
    d = path.path
    while not os.path.lexists(os.path.join(d, ".git")):
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up
    top = _made(d)
    if not any(top.under(r) for r in policy.roots):
        return None
    out = _git(d, "config", "--get", "remote.origin.url")
    url = out.stdout.decode("utf-8", "replace").strip() if out.returncode == 0 else None
    pin = next((p for p in policy.pins if p.url == url), None)
    if pin is None:
        return None
    return top, RepoPath(pin.repo, path.path[len(d):].lstrip("\\/").replace("\\", "/"))


def repo_path(path: CanonPath, policy: Policy) -> RepoPath | None:
    """The one map from a path to a repo: its git top-level must be under policy.roots (so the manager's or the
    stacker's checkout of the same remote is no repo) and its origin URL a pin's url; None for any other path.

    tags: repo, path, git, map, toplevel, remote, url, policy, pin, resolve
    """
    if not isinstance(path, CanonPath):
        raise TypeError("repo_path takes a CanonPath (write_guard.canon), never a str")
    found = _locate(path, policy)
    return found[1] if found else None


def judge(path: CanonPath, policy: Policy | None) -> str:
    """The one write judgment of a fenced session, '' to allow: no policy refuses everything; PROTECTED refuses before
    any claim or scratch; a path whose repo_path is under allowed or visibility, or under the policy's own scratch, is
    allowed; the rest refuses (default deny).

    tags: write, judge, permission, fence, policy, deny, allow, security, check, claim
    """
    if not isinstance(path, CanonPath):
        raise TypeError("judge takes a CanonPath (write_guard.canon), never a str")
    if policy is None:
        return "no policy for this fenced session: every write is refused"
    try:
        why = protected(path, policy)
        if why:
            return f"PROTECTED: {why}"
        rp = repo_path(path, policy)
    except (PathRefused, PolicyError, OSError) as e:
        return f"setup error, every write refused: {e}"
    if rp and any(e.covers(rp, NT) for e in (*policy.allowed, *policy.visibility)):
        return ""
    if path.under(policy.scratch):
        return ""
    allowed = [str(e) for e in (*policy.allowed, *policy.visibility)]
    more = f" (+{len(allowed) - SHOW} more)" if len(allowed) > SHOW else ""
    return (f"{rp or path} is outside this {policy.role} policy: allowed {', '.join(allowed[:SHOW]) or 'nothing'}"
            f"{more}, scratch {policy.scratch}")


def fenced_write_refusal(raw: str, cwd: str, load_policy: Callable[[], Policy | None]) -> str:
    """The hook's whole write decision for a fenced session, '' to allow: load_policy's error (any setup error) or
    None refuses every write, a path canon refuses is refused, the rest is judge's.

    tags: write, hook, fence, refuse, policy, setup, deny, judge, security, guard
    """
    try:
        policy = load_policy()
    except Exception as e:  # noqa: BLE001  any setup error refuses (fail closed) and is named, never swallowed
        return f"setup error, every write refused: {type(e).__name__}: {e}"
    try:
        path = canon(raw, cwd)
    except (PathRefused, TypeError) as e:
        return f"path refused: {e}"
    return judge(path, policy)


def outside_allowed(paths: Iterable[RepoPath], allowed: Iterable[RepoPath]) -> list[str]:
    """Each changed git tree path no Allowed entry covers, byte for byte (a case variant is outside): the one test the
    door, lanegit.push and the cloud landing call.

    tags: allowed, claim, diff, push, door, check, path, git, refuse, land
    """
    allowed = tuple(allowed)
    paths = tuple(paths)
    if not all(isinstance(p, RepoPath) for p in (*allowed, *paths)):
        raise TypeError("outside_allowed takes RepoPath paths and entries")
    return [str(p) for p in paths if not any(a.covers(p) for a in allowed)]


@dataclass(frozen=True)
class HookSession:
    """A session id as the hook read it from the event, never one a caller typed: save takes only this type.

    tags: session, hook, id, event, pointer, fence, cloud, claim, identity, security
    """
    id: str
    _mint: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._mint is not _MINT:
            raise TypeError("a HookSession is made only by HookSession.from_event")
        if not SESSION_ID.fullmatch(self.id):
            raise PolicyError(f"session id {self.id!r} is malformed")

    @classmethod
    def from_event(cls, event: Mapping[str, object]) -> "HookSession":
        """The session of a hook event (its session_id).

        tags: session, hook, event, id, parse, read, fence, cloud, claim, pointer
        """
        return cls(str(event.get("session_id") or ""), _MINT)


def kit_row_retired(limits: CanonPath) -> bool:
    """Whether the row of this limits file is retired (its land landed or `kit release` released it), by the kit's
    own records. SEAM(TG15a): the kit's records do not exist yet, so no row is retired and the pointer never moves.

    tags: kit, row, retired, released, landed, cloud, claim, seam, session, pointer
    """
    return False


def _json_file(path: str, data: object) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise PolicyError(f"{path} unreadable: {e}") from e
    if not isinstance(got, dict):
        raise PolicyError(f"{path} holds no JSON object")
    return got


def _dump(policy: Policy) -> str:
    def opt(p: CanonPath | None) -> str | None:
        return p.path if p else None
    return json.dumps({
        "schema": POLICY_SCHEMA, "role": policy.role.value, "repos": list(policy.repos),
        "roots": [r.path for r in policy.roots], "allowed": [str(e) for e in policy.allowed],
        "visibility": [str(e) for e in policy.visibility], "read": [str(e) for e in policy.read],
        "lane_ref": policy.lane_ref, "scratch": policy.scratch.path, "trace": opt(policy.trace),
        "brief": opt(policy.brief), "packet": policy.packet,
        "pins": [{"repo": p.repo, "url": p.url, "commit": p.commit, "toml_sha256": p.toml_sha256,
                  "tables": _thaw(p.tables)} for p in policy.pins]}, indent=1) + "\n"


def _limits_store(at: CanonPath) -> CanonPath | None:
    """The worktree of a limits-file store path, None for any other."""
    head, name = os.path.split(at.path)
    if _fold(name) == _fold(LIMITS_NAME) and _fold(os.path.basename(head)) == ".claude":
        return canon(os.path.dirname(head), "/")
    return None


def save(policy: Policy, at: CanonPath, session: HookSession | None = None,
         retired: Callable[[CanonPath], bool] = kit_row_retired) -> None:
    """Write policy once to its store: an H record in policy.guard, or its worktree's .claude/write-limits.json
    (recorded with its sha256 in <guard>/limits-written.json). With the hook's session, move the session pointer
    <guard>/session-<id>.json to it: the first save pins the session's role, a later one moves it only for the same
    role once retired(current limits file). PolicyError for an unfenced role, an allowed entry under PROTECTED,
    a second policy at the same store, a caller-typed session or a pointer move it may not make.

    tags: save, write, policy, store, session, pointer, fence, record, limits, persist
    """
    if not isinstance(policy, Policy) or not isinstance(at, CanonPath):
        raise TypeError("save takes a Policy and a CanonPath")
    if session is not None and not isinstance(session, HookSession):
        raise PolicyError("a caller-typed session is refused: the hook fills it")
    if policy.role not in Role.fenced():
        raise PolicyError(f"role {policy.role} is unfenced: no policy is saved for it")
    claims = [str(e) for e in policy.allowed if any(_protected_name(c) for c in e.path.split("/"))]
    if claims:
        raise PolicyError(f"allowed entries under PROTECTED: {', '.join(claims)}")
    if policy.worktree is not None and _limits_store(at) != policy.worktree:
        raise PolicyError(f"{at} is not {policy.worktree}'s .claude/{LIMITS_NAME}")
    if policy.worktree is None and (session is not None or at == policy.guard or not at.under(policy.guard)):
        raise PolicyError(f"an H record lives in {policy.guard} and moves no session pointer")
    pointer = os.path.join(policy.guard.path, f"session-{session.id}.json") if session else ""
    cur = _read_json(pointer) if pointer else {}
    if cur and cur.get("role") != policy.role.value:
        raise PolicyError(f"session {session.id} is pinned to role {cur.get('role')}, not {policy.role}")
    if cur and not retired(canon(str(cur.get("policy")), "/")):
        raise PolicyError(f"session {session.id}'s current row ({cur.get('policy')}) is not retired")
    data = _dump(policy)
    try:
        with open(at.path, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(data)
    except FileExistsError as e:
        raise PolicyError(f"{at} already holds a policy: a session's policy is written once") from e
    if policy.worktree is not None:
        written = os.path.join(policy.guard.path, WRITTEN)
        _json_file(written, {**_read_json(written), at.key: hashlib.sha256(data.encode("utf-8")).hexdigest()})
    if pointer:
        _json_file(pointer, {"policy": at.path, "role": policy.role.value})


def _canon_stored(s: object) -> CanonPath:
    """A path save stored, which must still be canonical."""
    got = canon(s, "/") if isinstance(s, str) else None
    if got is None or got.key != _fold(s):
        raise PolicyError(f"stored path {s!r} is no longer canonical")
    return got


def load(at: CanonPath, guard: CanonPath) -> Policy:
    """The policy save wrote at `at`, read under the hook's guard folder: an H record must lie in guard, a limits
    file must match the sha256 save recorded in <guard>/limits-written.json. PolicyError for anything else.

    tags: load, read, policy, store, record, limits, fence, verify, session, parse
    """
    if not isinstance(at, CanonPath) or not isinstance(guard, CanonPath):
        raise TypeError("load takes CanonPaths")
    try:
        with open(at.path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise PolicyError(f"{at} unreadable: {e}") from e
    worktree = _limits_store(at)
    if worktree is not None:
        if _read_json(os.path.join(guard.path, WRITTEN)).get(at.key) != hashlib.sha256(raw).hexdigest():
            raise PolicyError(f"{at} is a limits file save did not write")
    elif not at.under(guard) or at == guard:
        raise PolicyError(f"{at} is outside the guard folder {guard}")
    try:
        d = json.loads(raw)
        if d.get("schema") != POLICY_SCHEMA:
            raise PolicyError(f"{at}: schema {d.get('schema')!r} is not {POLICY_SCHEMA}")

        def opt(k: str) -> CanonPath | None:
            return None if d[k] is None else _canon_stored(d[k])
        return Policy(role=Role(d["role"]), repos=tuple(d["repos"]),
                      roots=tuple(_canon_stored(r) for r in d["roots"]),
                      allowed=tuple(RepoPath.parse(e) for e in d["allowed"]),
                      visibility=tuple(RepoPath.parse(e) for e in d["visibility"]),
                      read=tuple(RepoPath.parse(e) for e in d["read"]), lane_ref=str(d["lane_ref"]),
                      scratch=_canon_stored(d["scratch"]), trace=opt("trace"), brief=opt("brief"),
                      packet=str(d["packet"]), pins=tuple(Pin(**p) for p in d["pins"]), guard=guard,
                      worktree=worktree)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise PolicyError(f"{at}: malformed policy: {e}") from e


@dataclass(frozen=True)
class Kit:
    """The cloud kit's constants a session's setup policy is built from (TG15a builds the kit): the worktree root
    every claim adds a row's worktree under, the start checkout holding the kit, scratch, guard, trace and the pin
    cloud.py wrote into it.

    tags: kit, cloud, setup, worktree, checkout, pin, policy, constants, claim, session
    """
    worktree_root: CanonPath
    start: CanonPath
    scratch: CanonPath
    pin: Pin
    guard: CanonPath
    trace: CanonPath | None


def setup_policy(kit: Kit) -> Policy:
    """The policy of a cloud session before its first claim, built in code and never stored: role cloud_setup, roots
    the kit's worktree root and start checkout (so the claim's `worktree add` has roots), scratch, no read or allowed.

    tags: setup, cloud, policy, kit, claim, default, worktree, fence, session, build
    """
    return Policy(role=Role.cloud_setup, repos=(kit.pin.repo,), roots=(kit.worktree_root, kit.start), allowed=(),
                  visibility=(), read=(), lane_ref="", scratch=kit.scratch, trace=kit.trace, brief=None, packet="",
                  pins=(kit.pin,), guard=kit.guard, worktree=kit.start)


def main() -> int:
    """Hook entry: block an edit outside the allowed paths and say why.

    tags: hook, entry point, write guard, stdin json, refuse write, exit code, permission, pre tool use, deny, stderr message, cli
    """
    try:
        why = refusal(json.loads(sys.stdin.read() or "{}"))
    except (ValueError, OSError, AttributeError, TypeError):
        return 0
    if not why:
        return 0
    print(f"write-limits: refused. {why}. Do not write it another way. If the function cannot be built without "
          "this file, stop: a landed dependency's bug gets a BLOCKED-BY line, any other missing file a BLOCKED "
          "final message naming it.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
