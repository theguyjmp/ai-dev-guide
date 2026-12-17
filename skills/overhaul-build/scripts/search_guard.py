"""search_guard.py: the fence's one hook (TG13 builds the hook) and its checks (TG16, plan function-tags.md 8g).

The checks refuse drift between what the fence's generators write and what a machine or a tree holds:
    search_guard.py --check <repo>     a tree's tracked settings.json and .mcp.json, its cloud kit and the probe;
                                       refuses when its overhaul.toml `[guard] fence` is on, else prints only
    search_guard.py --check --user     the hook host's install (no switch: the install is the switch)
    search_guard.py --brief <id> --brief-file F --changed F --repo-key K --trunk REF
                                       the door's claim check: the changed files against the brief's Allowed line,
                                       the brief's gate launch in the trace and its pin commits against the trunk
Each finding is one Drift with a stable key. Exit 0 clean (or fence off), 1 refused, 2 bad usage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SETTINGS = ".claude/settings.json"
MCP = ".mcp.json"
KIT_HOOK = "search_guard.py"
USER_SETTINGS = ".claude/settings.json"  # under the hook host's home
BUILDER = ".claude/agents/builder.md"
INSTALL_CONFIG = ".claude/overhaul-guard.json"
USER_MCP = ".claude.json"  # `claude mcp add --scope user` writes mcpServers here
CODESEARCH = "codesearch"
WATCHED = (".claude/skills", ".claude/agents")  # every file here is owned or adopted (the install manifest)


class SeamMissing(RuntimeError):
    """A step this check calls is not built yet: the check cannot pass, so it refuses (fail closed)."""


@dataclass(frozen=True)
class Drift:
    key: str  # stable: what drifted (repo.settings, user.hook, door.allowed, ...)
    path: str
    why: str

    def text(self) -> str:
        return f"{self.key} {self.path}: {self.why}"


class Pinned(Protocol):
    """The fields of write_guard's Pin (TG13p) the checks read."""
    repo: str
    commit: str


class GateLaunch(Protocol):
    """The Agent gate's launch event (TG13, read through tracelog): the brief or row it launched for, the record it
    saved with that record's sha256, and the pins."""
    brief: str
    record: str
    record_sha256: str
    pins: Sequence[Pinned]


@dataclass(frozen=True)
class Manifest:
    """The install manifest (8g, written by `install --user`, TG14): path under home -> sha256. `owned` is what a
    repo's install wrote; `adopted` every other file there at install, refreshed only by `install --user --adopt`."""
    owned: Mapping[str, str]
    adopted: Mapping[str, str]


@dataclass(frozen=True)
class UserGeneration:
    """What `install --user` writes (TG14), as the check compares it."""
    builder_md: bytes
    hook: Mapping[str, object]  # the PreToolUse entry in the user settings
    config: Mapping[str, object]  # the install config
    codesearch: Mapping[str, object]  # codesearch.mcp_config's server entry (TG12)
    manifest: Manifest


class Owners(Protocol):
    """The other steps' owners the checks call: one seam, swapped in one place (OWNERS below)."""
    def repo_files(self, repo: Path) -> Mapping[str, object]: ...  # SETTINGS and MCP as generated (TG13, TG12)
    def kit_files(self, repo: Path) -> frozenset[str] | None: ...  # the cloud kit this tree holds, None: no kit (TG15a)
    def probe_stale(self) -> str | None: ...  # why the probe is stale, None when it passed this version (TG14)
    def user_generation(self, home: Path) -> UserGeneration: ...  # TG14
    def launches(self) -> Sequence[GateLaunch]: ...  # the gate's launch events in the trace (TG13, TG6)
    def allowed_of(self, brief_text: str) -> tuple[str, ...]: ...  # the brief's Allowed line (AT1 packet_check)
    def outside_allowed(self, paths: Sequence[str], allowed: Sequence[str]) -> list[str]: ...  # write_guard (TG13p)


class _Unbuilt:
    """SEAM(TG13, TG13p, TG14, TG12, TG15a, AT1): each method becomes a call into its owner when that step lands."""
    def repo_files(self, repo: Path) -> Mapping[str, object]:
        raise SeamMissing("TG13 settings() and TG12 codesearch.mcp_config are not built")

    def kit_files(self, repo: Path) -> frozenset[str] | None:
        raise SeamMissing("TG15a's cloud kit is not built")

    def probe_stale(self) -> str | None:
        raise SeamMissing("TG14's probe is not built")

    def user_generation(self, home: Path) -> UserGeneration:
        raise SeamMissing("TG14's install --user is not built")

    def launches(self) -> Sequence[GateLaunch]:
        return ()  # no Agent gate yet (TG13), so the trace holds no launch event: the truth, not a guess

    def allowed_of(self, brief_text: str) -> tuple[str, ...]:
        raise SeamMissing("AT1's packet_check Allowed line is not built")

    def outside_allowed(self, paths: Sequence[str], allowed: Sequence[str]) -> list[str]:
        raise SeamMissing("TG13p's write_guard.outside_allowed is not built")


OWNERS: Owners = _Unbuilt()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(path: Path) -> object | None:
    """The file's JSON, or None when it is missing or unreadable (both are drift to the caller)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fence_on(repo: Path) -> bool:
    """The tree's `[guard] fence` switch; a tree with no overhaul.toml or no switch is off."""
    try:
        conf = tomllib.loads((repo / "overhaul.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    guard = conf.get("guard", {})
    return isinstance(guard, dict) and guard.get("fence") is True


def check_repo(repo: Path, owners: Owners) -> list[Drift]:
    """8g `--check <repo>`: tracked settings.json and .mcp.json equal generation, the kit holds the hook, the probe
    passed this Claude Code version."""
    out = [Drift("repo.generated", rel, "differs from generation (missing, unreadable or edited)")
           for rel, want in owners.repo_files(repo).items() if _json(repo / rel) != want]
    kit = owners.kit_files(repo)
    if kit is not None and KIT_HOOK not in kit:
        out.append(Drift("repo.kit", KIT_HOOK, "the cloud kit lacks the hook"))
    stale = owners.probe_stale()
    if stale is not None:
        out.append(Drift("repo.probe", "guard-probe", stale))
    return out


def _hook_entries(settings: object) -> list[object]:
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    pre = hooks.get("PreToolUse", []) if isinstance(hooks, dict) else []
    return pre if isinstance(pre, list) else []


def _watched(home: Path) -> dict[str, str]:
    return {p.relative_to(home).as_posix(): sha256(p.read_bytes())
            for d in WATCHED if (home / d).is_dir() for p in sorted((home / d).rglob("*")) if p.is_file()}


def check_user(home: Path, owners: Owners) -> list[Drift]:
    """8g `--check --user`: builder.md, the user hook, the install config and the user-scope codesearch entry equal
    generation; every file under WATCHED is in the manifest unchanged; each live record matches its launch hash."""
    gen = owners.user_generation(home)
    out: list[Drift] = []
    builder = home / BUILDER
    if not builder.is_file() or builder.read_bytes() != gen.builder_md:
        out.append(Drift("user.builder", BUILDER, "differs from generation"))
    entries = _hook_entries(_json(home / USER_SETTINGS))
    # a second guard entry (an old or edited copy, one without `-I -S` included) is drift too
    guards = [e for e in entries if KIT_HOOK in json.dumps(e)]
    if guards != [gen.hook]:
        out.append(Drift("user.hook", USER_SETTINGS, "the PreToolUse guard hook differs from generation"))
    if _json(home / INSTALL_CONFIG) != gen.config:
        out.append(Drift("user.config", INSTALL_CONFIG, "differs from generation"))
    servers = _json(home / USER_MCP)
    entry = servers.get("mcpServers", {}).get(CODESEARCH) if isinstance(servers, dict) else None
    if entry != gen.codesearch:
        out.append(Drift("user.codesearch", USER_MCP, "the user-scope codesearch entry is missing or differs"))
    known = {**gen.manifest.adopted, **gen.manifest.owned}
    for rel, digest in _watched(home).items():
        if rel not in known:
            out.append(Drift("user.extra", rel, "outside the install manifest (install --user --adopt to keep it)"))
        elif known[rel] != digest:
            out.append(Drift("user.changed", rel, "differs from the install manifest"))
    for ev in owners.launches():
        rec = Path(ev.record)
        if rec.is_file() and sha256(rec.read_bytes()) != ev.record_sha256:
            out.append(Drift("user.record", ev.record, f"differs from its launch event's hash ({ev.brief})"))
    return out


def pin_drifts(pins: Sequence[Pinned], repo_key: str, is_ancestor: Callable[[str], bool]) -> list[Drift]:
    """8a pins: a land refuses when its repo's launch pin commit is no ancestor of the lander's own fetched trunk."""
    return [Drift("land.pin", p.repo, f"launch pin {p.commit} is no ancestor of the fetched trunk")
            for p in pins if p.repo == repo_key and not is_ancestor(p.commit)]


def launches_for(brief: str, owners: Owners) -> list[GateLaunch]:
    return [ev for ev in owners.launches() if ev.brief == brief]


def check_claim(brief: str, brief_text: str, changed: Sequence[str], repo_key: str,
                is_ancestor: Callable[[str], bool], owners: Owners) -> list[Drift]:
    """8g, the door's claim check: every changed file inside the brief's Allowed line (read from the trunk, never the
    record), a gate builder launch for the brief in the trace, and that launch's pin for this repo on the trunk."""
    out = [Drift("door.allowed", p, f"outside {brief}'s Allowed line")
           for p in owners.outside_allowed(changed, owners.allowed_of(brief_text))]
    launched = launches_for(brief, owners)
    if not launched:
        out.append(Drift("door.launch", brief, "no gate builder launch for this brief in the trace"))
    for ev in launched:
        out += pin_drifts(ev.pins, repo_key, is_ancestor)
    return out


def git_is_ancestor(git_dir: Path, trunk: str) -> Callable[[str], bool]:
    def run(commit: str) -> bool:
        r = subprocess.run(["git", "-C", str(git_dir), "merge-base", "--is-ancestor", commit, trunk],
                           capture_output=True, text=True)
        return r.returncode == 0  # 1: not an ancestor; 128: an unknown commit, never an ancestor
    return run


def report(drifts: list[Drift], refuse: bool, what: str) -> int:
    for d in drifts:
        print(("REFUSED " if refuse else "FENCE OFF, printed only: ") + d.text())
    if drifts and refuse:
        print(f"NOT OK {what}: {len(drifts)} drift(s)")
        return 1
    print(f"OK {what}")
    return 0


def main(argv: list[str], owners: Owners | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", nargs="?", const="", metavar="REPO")
    ap.add_argument("--user", action="store_true")
    ap.add_argument("--home", default=str(Path.home()))
    ap.add_argument("--brief")
    ap.add_argument("--brief-file")
    ap.add_argument("--changed")
    ap.add_argument("--repo-key")
    ap.add_argument("--trunk")
    a = ap.parse_args(argv)
    src = owners or OWNERS
    try:
        if a.check is not None and a.user and not a.check:
            return report(check_user(Path(a.home), src), True, "user install")
        if a.check:
            repo = Path(a.check)
            on = fence_on(repo)
            try:
                drifts = check_repo(repo, src)
            except SeamMissing as e:
                drifts = [Drift("seam", repo.as_posix(), str(e))]
            return report(drifts, on, f"fence check of {repo.as_posix()}")
        if a.brief and a.brief_file and a.changed and a.repo_key and a.trunk:
            changed = [p for p in Path(a.changed).read_text(encoding="utf-8").splitlines() if p]
            text = Path(a.brief_file).read_text(encoding="utf-8")
            return report(check_claim(a.brief, text, changed, a.repo_key, git_is_ancestor(Path.cwd(), a.trunk), src),
                          True, f"claim of {a.brief}")
    except SeamMissing as e:
        print(f"REFUSED seam: {e}")
        return 1
    ap.print_usage()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
