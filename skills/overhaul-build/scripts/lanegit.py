"""lanegit.py: the one pure-git leaf of a builder's lane (agent-tools plan section 3, AT4a).

`patch_key` is the change's one freshness key; `rebase` moves a lane onto its target and returns a typed
`RebaseResult`, each conflicted file a `Conflict` naming the commit being applied and the upstream commits (with their
push names, from a `NameSource`) that touched it. The rebase refuses a target whose .claude/ or .mcp.json differs from
the pin commit (function-tags 8h). Settings come from overhaul.toml `[tools]` through anchors' one config reader:
`trunk` (required) and `names` (a registered NameSource kind and its arguments). Floors and fleet-train import this
module; it imports nothing of theirs.

    py -3 lanegit.py rebase [--continue|--abort] [--json] [--trace PATH]
Last line is the verdict (with --json, the one JSON line): REBASE CLEAN, CONFLICT, ABORTED, REFUSED, FAILED; exit 0,
1, 0, 2, 3.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402  beside this script: INDEX_PATHS and the one overhaul.toml reader
import tracelog  # noqa: E402  beside this script: the one trace writer and the one patch-id

PINNED = (".claude", ".mcp.json")  # what a target may not change against the pin commit (function-tags 8h)
MARKERS = ("<<<<<<<", ">>>>>>>")  # a conflict hunk's first and last marker line


class Outcome(StrEnum):
    """Enum of how a lane rebase ended: clean, conflict or aborted

    tags: outcome, rebase, result, clean, conflict, aborted, enum, status, git, lane, state, merge result
    """
    CLEAN = "clean"
    CONFLICT = "conflict"
    ABORTED = "aborted"


class Action(StrEnum):
    """Enum of the rebase actions: start, continue or abort

    tags: action, rebase, start, continue, abort, enum, git, lane, command, step, operation, resolve
    """
    START = "start"
    CONTINUE = "continue"
    ABORT = "abort"


class Refusal(StrEnum):
    """A typed refusal's name: the trace's rule.

    tags: refusal, rebase, typed, no trunk, pin differs, in progress, dirty, bad names, enum, rule, trace, git, lane
    """
    NO_TRUNK = "NO_TRUNK"
    PIN_DIFFERS = "PIN_DIFFERS"
    IN_PROGRESS = "IN_PROGRESS"
    NOT_IN_PROGRESS = "NOT_IN_PROGRESS"
    DIRTY = "DIRTY"
    BAD_NAMES = "BAD_NAMES"


class RebaseRefused(RuntimeError):
    """Error raised when a lane rebase is refused, with its rule and inputs

    tags: rebase, refused, error, exception, rule, inputs, why, typed refusal, git, lane, runtime error, reason
    """
    def __init__(self, rule: Refusal, inputs: Sequence[str], why: str):
        super().__init__(why)
        self.rule, self.inputs, self.why = rule, tuple(inputs), why


class LaneGitError(RuntimeError):
    """A git call that failed where nothing but success is expected.

    tags: git, error, exception, failure, call, lane, subprocess, runtime error, unexpected, command failed, success only
    """


@dataclass(frozen=True)
class Commit:
    """A commit with its sha, subject and the push that landed it

    tags: commit, sha, subject, push, name, git, record, dataclass, landed, lane, history, upstream
    """
    sha: str
    subject: str
    push: str | None = None  # the push that landed it, from the NameSource; None when no source names it


@dataclass(frozen=True)
class Hunk:
    """A conflict hunk's start and end marker lines in a working file

    tags: hunk, conflict, marker, line, start, end, working file, merge, git, range, dataclass, region
    """
    start: int  # 1-based line of the <<<<<<< marker in the working file
    end: int  # 1-based line of the >>>>>>> marker


@dataclass(frozen=True)
class Conflict:
    """A conflicted file with its hunks, the applying commit and upstream commits

    tags: conflict, path, hunks, applying commit, upstream, rebase, merge, git, commits touching, dataclass, file, lane
    """
    path: str
    hunks: tuple[Hunk, ...]
    applying: Commit
    upstream: tuple[Commit, ...]  # base_before..target commits touching path, oldest first


@dataclass(frozen=True)
class RebaseResult:
    """The outcome of a lane rebase with its target, bases and conflicts

    tags: rebase, result, target, base before, base after, outcome, conflicts, git, lane, dataclass, report, paths
    """
    target: str
    base_before: str
    base_after: str
    outcome: Outcome
    conflicts: tuple[Conflict, ...] = ()

    def paths(self) -> tuple[str, ...]:
        """The paths of the conflicted files of a rebase

        tags: paths, conflicts, files, list, rebase, result, tuple, conflicted files, git, lane, extract, names
        """
        return tuple(c.path for c in self.conflicts)


class NameSource(Protocol):
    """Protocol that maps commit shas to the names of the pushes that landed them

    tags: name source, push, names, sha, protocol, lookup, interface, commit, receipts, mapping, git, provider
    """
    def names(self, shas: Sequence[str]) -> Mapping[str, str]:
        """{sha: push name} for the shas this source knows.

        tags: names, sha, push name, lookup, mapping, commits, source, protocol, resolve, push, git, receipts
        """


@dataclass(frozen=True)
class ReceiptNames:
    """Push names from a receipts JSONL (integ's shape: id, name, base, sha): a commit is named by the newest receipt
    whose base..sha range holds it.

    tags: push, names, receipts, jsonl, ledger, commit, sha, base, range, newest, lookup, source, record, rev-list
    """
    path: Path
    repo: Path

    def names(self, shas: Sequence[str]) -> Mapping[str, str]:
        """tags: push, commit, remote, upstream, lookup, record, ancestor, jsonl, ledger, mergebase"""
        left, out = set(shas), {}
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.is_file() else []
        for line in reversed(lines):
            if not left:
                break
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or not rec.get("sha") or not rec.get("base"):
                continue
            p = _git(self.repo, "rev-list", f"{rec['base']}..{rec['sha']}")
            hit = left & set(p.stdout.split()) if p.returncode == 0 else set()
            out.update((s, str(rec.get("name") or rec.get("id") or "")) for s in hit)
            left -= hit
        return MappingProxyType({s: n for s, n in out.items() if n})


    @classmethod
    def from_conf(cls, repo: Path, conf: Mapping[str, object]) -> ReceiptNames:
        """`[tools] names = {kind = "receipts", path = ...}`, the path relative to repo; ValueError without one.
        tags: config, setting, path, source, push, jsonl, parse, ledger, refuse, record"""
        if not isinstance(conf.get("path"), str) or not conf["path"]:
            raise ValueError("a receipts name source needs its path")
        return cls(Path(repo, str(conf["path"])), Path(repo))


NameFactory = Callable[[Path, Mapping[str, object]], NameSource]
NAME_SOURCES: Mapping[str, NameFactory] = MappingProxyType({"receipts": ReceiptNames.from_conf})


def register_names(kind: str, factory: NameFactory) -> None:
    """Add a NameSource kind `[tools] names` may select, the one seam; a kind already registered is refused.
    tags: registry, source, setting, config, extension, push, refuse, catalog, upstream, override"""
    global NAME_SOURCES
    if kind in NAME_SOURCES:
        raise ValueError(f"name source {kind!r} is already registered")
    NAME_SOURCES = MappingProxyType({**NAME_SOURCES, kind: factory})


@dataclass(frozen=True)
class ToolsConf:
    """Tools settings: the trunk branch and an optional commit name source

    tags: config, tools, trunk, names, name source, settings, toml, dataclass, target, lane, git, remote branch
    """
    trunk: str
    names: NameSource | None

    @property
    def target(self) -> str:
        """The remote trunk ref the lane rebases onto

        tags: target, trunk, origin, remote branch, ref, property, rebase, config, git, upstream, name, branch
        """
        return f"origin/{self.trunk}"


def tools_conf(repo: Path | str, rev: str = "HEAD") -> ToolsConf:
    """overhaul.toml `[tools]` at `rev` (the pin commit for a fenced caller): trunk, refused when missing, and the
    NameSource `names` selects (`{kind = ..., ...}`), None when unset.
    tags: config, setting, toml, trunk, branch, source, refuse, parse, overhaultoml, upstream"""
    tools = anchors.toml_at(repo, rev, "overhaul.toml").get("tools") or {}
    trunk = str(tools.get("trunk") or "").strip()
    if not trunk:
        raise RebaseRefused(Refusal.NO_TRUNK, ("overhaul.toml",), "NO TRUNK set [tools] trunk in overhaul.toml")
    names = tools.get("names")
    if names is None:
        return ToolsConf(trunk, None)
    kind = names.get("kind") if isinstance(names, dict) else None
    if kind not in NAME_SOURCES:
        raise RebaseRefused(Refusal.BAD_NAMES, ("overhaul.toml", str(kind)),
                            f"[tools] names kind {kind!r} is none of {', '.join(sorted(NAME_SOURCES))}")
    try:
        return ToolsConf(trunk, NAME_SOURCES[kind](Path(repo), MappingProxyType(dict(names))))
    except ValueError as e:
        raise RebaseRefused(Refusal.BAD_NAMES, ("overhaul.toml", kind), f"[tools] names: {e}") from e


def patch_key(base: str, sha: str, cwd: Path | str, exclude: Sequence[str] = anchors.INDEX_PATHS) -> str | None:
    """The change base..sha's one freshness key: `git patch-id --stable` of `diff --no-renames --full-index` without
    the `exclude` paths (the generated spec index by default), so an INDEX or sidecar commit keeps the key; with
    `exclude=()` it is integ's receipt id. None for an empty change.
    tags: patch, patchid, diff, hash, fingerprint, key, change, commit, rebase, filter"""
    spec = ["--", ".", *(f":(exclude){p}" for p in exclude)] if exclude else []
    diff = _ok(cwd, "diff", "--no-renames", "--full-index", base, sha, *spec)
    return tracelog.diff_patch_id(diff, cwd)


def rebase_argv(action: Action, target: str) -> list[str]:
    """The git argv of one rebase action: the merge backend, never an autostash.
    tags: rebase, argv, argument, git, command, build, vcs, args, cherrypick, replay"""
    if action is Action.START:
        return ["git", "rebase", "--merge", "--no-autostash", target]
    return ["git", "rebase", f"--{action.value}"]


def verb_argv(action: Action) -> list[str]:
    """The `rebase` verb's argv: this CLI with --json, what the verb server runs (FT 8h).
    tags: verb, argv, argument, cli, subcommand, command, rebase, server, build, args"""
    flag = [] if action is Action.START else [f"--{action.value}"]
    return [sys.executable, str(Path(__file__).resolve()), "rebase", *flag, "--json"]


def in_progress(repo: Path | str) -> bool:
    """Whether a rebase is stopped in repo (its merge or apply state folder exists).
    tags: rebase, progress, conflict, check, folder, vcs, status, unmerged, git, path"""
    return any(Path(repo, _ok(repo, "rev-parse", "--git-path", d).strip()).is_dir()
               for d in ("rebase-merge", "rebase-apply"))


def rebase(repo: Path | str, target: str, pin: str | None, names: NameSource | None,
           action: Action = Action.START) -> RebaseResult:
    """Start, continue or abort the lane's rebase onto `target`. A start refuses a dirty tree, a rebase already
    stopped and a target whose PINNED paths differ from `pin` (None: an unfenced caller, no pin). A continue stages
    the conflicted files left with no markers; one with markers keeps the conflict and runs no git.
    tags: rebase, conflict, lane, target, trunk, pin, refuse, result, git, merge"""
    repo = Path(_ok(repo, "rev-parse", "--show-toplevel").strip())
    stopped = in_progress(repo)
    if action is Action.START:
        if stopped:
            raise RebaseRefused(Refusal.IN_PROGRESS, (target,), "a rebase is stopped here: --continue or --abort")
        dirty = _ok(repo, "status", "--porcelain", "--untracked-files=no").split("\n")
        if any(dirty):
            raise RebaseRefused(Refusal.DIRTY, tuple(d[3:] for d in dirty if d),
                                "uncommitted changes: commit or restore them first")
        same = _git(repo, "diff", "--quiet", pin, target, "--", *PINNED) if pin else None
        if same and same.returncode > 1:
            raise LaneGitError(f"git diff {pin} {target}: {same.stderr.strip() or 'failed'}")
        if same and same.returncode:
            raise RebaseRefused(Refusal.PIN_DIFFERS, (pin, target, *PINNED),
                                f"{target} changes {' or '.join(PINNED)} against the pin commit {pin}")
        before = _ok(repo, "merge-base", "HEAD", target).strip()
    elif not stopped:
        raise RebaseRefused(Refusal.NOT_IN_PROGRESS, (target,), f"no rebase is stopped here to {action.value}")
    else:
        before = _ok(repo, "merge-base", _state(repo, "orig-head"), _state(repo, "onto")).strip()
    if action is Action.CONTINUE:
        left = [c for c in _conflicts(repo, before, names) if c.hunks]
        if left:
            return RebaseResult(target, before, _state(repo, "onto"), Outcome.CONFLICT, tuple(left))
        unmerged = _unmerged(repo)
        if unmerged:
            _ok(repo, "add", "-A", "--", *unmerged)
    argv = rebase_argv(action, target)
    p = _run(repo, argv)
    if in_progress(repo):
        conflicts = _conflicts(repo, before, names)
        if not conflicts:
            raise LaneGitError(f"git rebase stopped with no conflicted file: {p.stderr.strip()}")
        return RebaseResult(target, before, _state(repo, "onto"), Outcome.CONFLICT, conflicts)
    if p.returncode:
        raise LaneGitError(f"{' '.join(argv)}: {p.stderr.strip()}")
    outcome = Outcome.ABORTED if action is Action.ABORT else Outcome.CLEAN
    return RebaseResult(target, before, _ok(repo, "merge-base", "HEAD", target).strip(), outcome)


def _run(repo: Path | str, argv: Sequence[str]) -> subprocess.CompletedProcess:
    """One git argv in repo, no shell, no editor (a continue keeps the commit's message), never a pager."""
    env = {**os.environ, "GIT_EDITOR": ":", "GIT_SEQUENCE_EDITOR": ":", "GIT_PAGER": "cat"}
    return subprocess.run(list(argv), cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env)


def _git(repo: Path | str, *args: str) -> subprocess.CompletedProcess:
    return _run(repo, ["git", *args])


def _ok(repo: Path | str, *args: str) -> str:
    p = _git(repo, *args)
    if p.returncode:
        raise LaneGitError(f"git {' '.join(args)}: {p.stderr.strip() or 'failed'}")
    return p.stdout


def _state(repo: Path, name: str) -> str:
    """A stopped rebase's state value (onto, orig-head) from its merge-backend folder."""
    file = Path(repo, _ok(repo, "rev-parse", "--git-path", f"rebase-merge/{name}").strip())
    if not file.is_file():
        raise LaneGitError(f"a stopped rebase with no {file}: not the merge backend this module starts")
    return file.read_text(encoding="utf-8").strip()


def _unmerged(repo: Path) -> list[str]:
    return sorted({p for p in _ok(repo, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p})


def _commit(repo: Path, rev: str) -> Commit:
    sha, _, subject = _ok(repo, "log", "-1", "--format=%H%x1f%s", rev).strip().partition("\x1f")
    return Commit(sha, subject)


def _hunks(file: Path) -> tuple[Hunk, ...]:
    if not file.is_file():
        return ()
    out, start = [], 0
    for n, line in enumerate(file.read_bytes().decode("utf-8", "replace").splitlines(), 1):
        if line.startswith(MARKERS[0]):
            start = n
        elif line.startswith(MARKERS[1]) and start:
            out.append(Hunk(start, n))
            start = 0
    return tuple(out)


def _conflicts(repo: Path, before: str, names: NameSource | None) -> tuple[Conflict, ...]:
    paths = _unmerged(repo)
    if not paths:
        return ()
    applying, onto = _commit(repo, "REBASE_HEAD"), _state(repo, "onto")
    ups = {}
    for path in paths:
        log = _ok(repo, "log", "--reverse", "--format=%H%x1f%s", f"{before}..{onto}", "--", path)
        ups[path] = [Commit(*line.partition("\x1f")[::2]) for line in log.splitlines() if line]
    named = names.names(sorted({c.sha for cs in ups.values() for c in cs})) if names else {}
    return tuple(Conflict(p, _hunks(repo / p), applying,
                          tuple(Commit(c.sha, c.subject, named.get(c.sha)) for c in ups[p])) for p in paths)


def _print(r: RebaseResult) -> None:
    for c in r.conflicts:
        spans = ", ".join(f"L{h.start}-L{h.end}" for h in c.hunks) or "no markers"
        print(f"CONFLICT {c.path} ({spans}) applying {c.applying.sha[:12]} {c.applying.subject}")
        for u in c.upstream:
            print(f"  upstream {u.sha[:12]} {u.subject}" + (f" [push {u.push}]" if u.push else ""))
    if r.outcome is Outcome.CONFLICT:
        print(f"REBASE CONFLICT {len(r.conflicts)} files onto {r.target}: fix them, then --continue (or --abort)")
    else:
        print(f"REBASE {r.outcome.value.upper()} {r.target} {r.base_before[:12]} -> {r.base_after[:12]}")


def main(argv: Sequence[str] | None = None) -> int:
    """The rebase CLI over the cwd's repo, its target `origin/<[tools] trunk>`; traced as a `check` step rebase.
    tags: cli, main, rebase, subcommand, args, trace, json, output, exit, lane"""
    ap = argparse.ArgumentParser(prog="lanegit.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rb = sub.add_parser("rebase")
    act = rb.add_mutually_exclusive_group()
    act.add_argument("--continue", dest="action", action="store_const", const=Action.CONTINUE)
    act.add_argument("--abort", dest="action", action="store_const", const=Action.ABORT)
    rb.add_argument("--json", action="store_true")
    rb.add_argument("--trace", type=Path, help="trace file (default: the repo's .overhaul/log.jsonl)")
    a = ap.parse_args(argv)
    action = a.action or Action.START
    repo = Path(_ok(".", "rev-parse", "--show-toplevel").strip())
    trace = a.trace or repo / ".overhaul" / "log.jsonl"
    try:
        conf = tools_conf(repo)
        r = rebase(repo, conf.target, None, conf.names, action)
    except RebaseRefused as e:
        tracelog.emit_why(trace, tracelog.Kind.REFUSE, e.rule.value, e.inputs, event="rebase_refused",
                          detail=e.why, step="rebase")
        out = {"outcome": "refused", "rule": e.rule.value, "why": e.why}
        print(json.dumps(out) if a.json else f"REBASE REFUSED {e.why}")
        return 2
    except LaneGitError as e:
        tracelog.emit_defect(trace, e, "lanegit.rebase", step="rebase")
        print(json.dumps({"outcome": "failed", "why": str(e)}) if a.json else f"REBASE FAILED {e}")
        return 3
    tracelog.emit(trace, tracelog.typed(tracelog.Kind.CHECK, "rebase", step="rebase", outcome=r.outcome.value,
                                        inputs=r.paths(), target=r.target, base_before=r.base_before,
                                        base_after=r.base_after))
    if a.json:
        print(json.dumps(asdict(r)))
    else:
        _print(r)
    return 1 if r.outcome is Outcome.CONFLICT else 0


if __name__ == "__main__":
    sys.exit(main())
