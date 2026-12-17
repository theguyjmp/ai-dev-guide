"""codesearch.py: the agents' one search tool, a stdio MCP server over index_api (plan function-tags.md 8a).

This file owns the repos the server serves and the one registration every session gets (`mcp_config`). The server's
tools (find, show, callers) are TG12's and enter at `serve`; index_api owns their logic.

Repos. The server reads each repo it serves as a typed `Repo(key, git_dir, ref, fetch)` through `git show
<tree>:<path>`, never a working tree, so an agent's unsaved edits never reach a search. `Repo.refresh` names the
tree a query reads:
- fetch off (lanes, worker2, cloud): the session's worktree at HEAD. Its registration names git dir "." with no key:
  the CLI starts a stdio server in the session's cwd, so one set of flags serves a laptop lane and a worker2 worktree
  alike (the flags are built before the worktree exists), and the key is the served tree's `[index] repo`.
- fetch on (H: the install config's clones at their trunk ref): the ref is fetched at most once a minute before a
  query; a failed fetch serves the last tree with `stale` set, which the server puts on each result.
Why the last tree and not a refusal: an offline laptop still searches landed code, and `stale` says how far to trust it.
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

SERVER = "codesearch"  # the mcpServers key, so the CLI names its tools mcp__codesearch__<tool>
SCRIPT = Path(__file__).resolve()
FETCH_EVERY_S = 60.0
FETCH_TIMEOUT_S = 60.0
GIT_TIMEOUT_S = 30.0
SESSION_DIR = "."  # the session's own worktree: the CLI starts the server in the session's cwd
INDEX_TOML = "overhaul.toml"  # its [index] repo names a repo's key (TG2)
KEY_RE = re.compile(r"[a-z][a-z0-9_-]*")


class CodesearchError(Exception):
    """A typed refusal: a malformed repo spec or argv, or a ref that names no tree."""


@dataclass(frozen=True)
class Tree:
    """The tree one query reads: its sha, its repo's key, and why it is stale ("" when fresh)."""
    sha: str
    key: str
    why_stale: str = ""

    @property
    def stale(self) -> bool:
        return bool(self.why_stale)


@dataclass
class Repo:
    """One served repo. key "" means the served tree's `[index] repo` names it (a session's own worktree)."""
    key: str
    git_dir: str
    ref: str
    fetch: bool = False
    _tried: float | None = field(default=None, init=False, repr=False, compare=False)  # last fetch attempt
    _why_stale: str = field(default="", init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.key and not KEY_RE.fullmatch(self.key):
            raise CodesearchError(f"repo key {self.key!r} is not [a-z][a-z0-9_-]*")
        if not self.git_dir:
            raise CodesearchError("repo git dir is empty")
        if not self.ref or "@" in self.ref or self.ref.startswith("-"):
            raise CodesearchError(f"repo ref {self.ref!r} is empty, holds '@' or reads as a flag")
        if self.fetch and (not self.key or "/" not in self.ref):
            # a fetched repo is a named clone at a remote-tracking ref: the fetch needs both halves
            raise CodesearchError(f"fetched repo {self.spec} needs a key and a <remote>/<branch> ref")

    @classmethod
    def session(cls) -> Repo:
        """The session's own worktree at HEAD, unfetched: what every lean worker serves, local or on worker2."""
        return cls("", SESSION_DIR, "HEAD")

    @property
    def spec(self) -> str:
        """`<key>=<git_dir>@<ref>`, the server's `--repo` value."""
        return f"{self.key}={self.git_dir}@{self.ref}"

    @classmethod
    def parse(cls, spec: str, fetch: bool = False) -> Repo:
        """The inverse of `spec`. The git dir is everything between the first '=' and the last '@', so a path
        may hold '@'."""
        key, eq, rest = spec.partition("=")
        git_dir, at, ref = rest.rpartition("@")
        if not eq or not at:
            raise CodesearchError(f"repo spec {spec!r} is not <key>=<git_dir>@<ref>")
        return cls(key, git_dir, ref, fetch)

    def refresh(self, now: float | None = None) -> Tree:
        """The tree the next query reads. With fetch on, fetches the ref first when the last try is a minute old
        or more; a failed fetch keeps the last fetched tree, marked stale until a fetch succeeds."""
        now = time.monotonic() if now is None else now
        if self.fetch and (self._tried is None or now - self._tried >= FETCH_EVERY_S):
            self._tried = now
            remote, _, branch = self.ref.partition("/")
            done = self._git("fetch", "-q", remote, f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}",
                             timeout=FETCH_TIMEOUT_S)
            self._why_stale = "" if done.returncode == 0 else f"fetch {self.ref} failed: {_tail(done)}"
        got = self._git("rev-parse", "--verify", "-q", f"{self.ref}^{{tree}}")
        if got.returncode:
            raise CodesearchError(f"repo {self.spec}: {self.ref} names no tree ({_tail(got)})")
        sha = got.stdout.strip()
        return Tree(sha, self.key or self._key_at(sha), self._why_stale)

    def _key_at(self, tree: str) -> str:
        got = self._git("show", f"{tree}:{INDEX_TOML}")
        try:
            key = tomllib.loads(got.stdout).get("index", {}).get("repo", "") if got.returncode == 0 else ""
        except tomllib.TOMLDecodeError as e:
            raise CodesearchError(f"repo {self.spec}: {INDEX_TOML} at {tree[:12]} does not parse: {e}") from e
        if not isinstance(key, str) or not KEY_RE.fullmatch(key):
            raise CodesearchError(f"repo {self.spec}: {INDEX_TOML} at {tree[:12]} names no [index] repo key")
        return key

    def _git(self, *args: str, timeout: float = GIT_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
        cmd = ["git", "-C", self.git_dir, *args]
        try:
            return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:  # typed as a failed run: refresh decides stale or refuse
            return subprocess.CompletedProcess(cmd, 1, "", f"{type(e).__name__}: {e}")


def _tail(done: subprocess.CompletedProcess[str]) -> str:
    lines = (done.stderr or "").strip().splitlines()
    return lines[-1] if lines else f"exit {done.returncode}"


def server_argv(repos: Sequence[Repo]) -> list[str]:
    """The server's arguments after its script: one `--repo <spec>` per repo, then `--fetch <key>` per fetched one."""
    if not repos:
        raise CodesearchError("codesearch serves at least one repo")
    out: list[str] = []
    for r in repos:
        out += ["--repo", r.spec]
    for r in repos:
        out += ["--fetch", r.key] if r.fetch else []
    return out


def parse_argv(argv: Sequence[str]) -> tuple[Repo, ...]:
    """The inverse of server_argv: the repos the server serves. A repeated key or a `--fetch` of no repo refuses."""
    specs: list[str] = []
    fetched: set[str] = set()
    it = iter(argv)
    for flag in it:
        val = next(it, None)
        if flag not in ("--repo", "--fetch") or val is None:
            raise CodesearchError(f"codesearch argv: expected --repo <spec> or --fetch <key>, got {flag!r}")
        (specs.append if flag == "--repo" else fetched.add)(val)
    repos = tuple(Repo.parse(s, s.partition("=")[0] in fetched) for s in specs)
    keys = [r.key for r in repos]
    if len(set(keys)) != len(keys):
        raise CodesearchError(f"codesearch argv: a repo key is served twice: {keys}")
    if unknown := fetched - set(keys):
        raise CodesearchError(f"codesearch argv: --fetch names no served repo: {sorted(unknown)}")
    if not repos:
        raise CodesearchError("codesearch argv: no --repo")
    return repos


def mcp_config(repos: Sequence[Repo]) -> dict:
    """The one codesearch registration, `{"mcpServers": {"codesearch": ...}}`: what `--mcp-config` (lanes, worker2
    and the other argv launches), the product's `.mcp.json` and the user-scope install all write."""
    return {"mcpServers": {SERVER: {"type": "stdio", "command": sys.executable,
                                    "args": [str(SCRIPT), *server_argv(repos)]}}}


def serve(repos: Sequence[Repo]) -> int:
    # SEAM(TG12): the stdio JSON-RPC loop and its find, show and callers tools over index_api, each query reading
    # `Repo.refresh`'s tree and putting `stale: true` on each result of a stale one.
    raise CodesearchError(f"codesearch server not built (TG12); repos {[r.spec for r in repos]}")


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return serve(parse_argv(sys.argv[1:] if argv is None else argv))
    except CodesearchError as e:
        print(f"codesearch: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
