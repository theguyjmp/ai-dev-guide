"""searched.py: was a coding agent's search made before its first new public item? The one owner of that check.

A lane (one agent on one branch) opens once, and its land script checks it before any rebase:

    py -3 searched.py launch <tree>                 record the lane, print the search command to run as given
    py -3 searched.py check <tree> --base <ref>     exit 1 with the refusal; run it before a rebase renews commit times

The record and the lane's trace dir live in the clone's common git dir under search-lanes/<branch>/, so every worktree
of the clone reads them and the tree stays clean. A driver with its own launch record (an all-at-once run) calls
new_items and problems with its own rows and events. What the check proves: one search of the lane's own came before
the commit that first adds a public item, by commit time, not one search per item.
"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
import uuid
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

import anchors
import archmap
import index_api
import tracelog

LANES = "search-lanes"  # in the common git dir
RECORD = "launch.json"
WHOLE_TREE = {"": ["."]}  # the module map of a repo with no ARCHITECTURE
PURPOSE = '--find "<purpose words>"'


@dataclass(frozen=True)
class NewItem:
    """A public item a branch adds, and the commit (sha, epoch seconds) that first adds it.

    tags: new item, public item, commit, sha, commit time, added, branch, record, dataclass, search check, first
    """
    id: str
    sha: str
    at: float


@dataclass(frozen=True)
class Launch:
    """A lane's launch record: its branch, the commit it started at and its search lane (trace dir, row, run).

    tags: launch, record, lane, branch, start commit, search lane, trace dir, row, run, dataclass, coding agent
    """
    branch: str
    start: str
    lane: tracelog.SearchLane


def modules(repo: Path | str, rev: str) -> dict[str, list[str]]:
    """{module: [paths]} of spec/ARCHITECTURE.md at rev; the whole tree as one module when the repo has none.

    tags: modules, architecture, paths, revision, module map, whole tree, fallback, git show, index, repo
    """
    arch = "spec/ARCHITECTURE.md"
    if not anchors.git_checked(repo, "ls-tree", "--name-only", rev, "--", arch).strip():
        return WHOLE_TREE
    return archmap.read(anchors.git_checked(repo, "show", f"{rev}:{arch}")).declared_paths()


def new_items(repo: Path | str, base: str, head: str, mods: Mapping[str, list[str]],
              known: Iterable[str] = ()) -> Iterator[tuple[str, NewItem]]:
    """(module, item) for each public item a commit of base..head adds that base lacks, oldest commit first; commits
    reachable from a `known` ref are someone else's.

    tags: new items, public items, added, commits, branch, base, module, rev list, index, oldest first, iterate, diff
    """
    label = index_api.label
    had = {(it["path"], label(it)) for v in index_api.index_at(str(repo), base, mods).values() for it in v}
    for c in anchors.git_checked(repo, "rev-list", "--reverse", head, "--not", base, *known).split():
        names = anchors.git_checked(repo, "diff-tree", "--no-commit-id", "--name-only", "-z", "-r", c).split("\0")
        text = index_api.cat_files(str(repo), c, [n for n in names if n])
        found = [(m, f"{p}:{label(it)}") for m, paths in index_api.source_files(text, mods).items() for p in paths
                 for it in index_api.items_of(p, text[p]) if it["vis"] and (p, label(it)) not in had]
        if found:
            at = float(anchors.git_checked(repo, "log", "-1", "--format=%ct", c))
            yield from ((m, NewItem(item, c, at)) for m, item in found)


def first_searches(events: Iterable[tracelog.TraceEvent], run: str) -> dict[str, float]:
    """{row: the time of its first SEARCH event} in `run` (an event that names no run counts).

    tags: first search, search events, row, run, time, earliest, trace, tracelog, fold, lookup, coding agent
    """
    first: dict[str, float] = {}
    for e in events:
        if e.kind == tracelog.Kind.SEARCH and e.row and getattr(e, "run", None) in (None, run):
            first[e.row] = min(first.get(e.row, e.start), e.start)
    return first


def problems(who: str, where: str, item: NewItem | None, searched: float | None, command: str) -> list[str]:
    """The refusal of `who` when `item`, its first new public item on `where`, has no search before it: the item, the
    commit and the search command to run. [] when it searched first or adds none. Commit times are whole seconds, so a
    search in the commit's own second counts as before it.

    tags: problems, refusal, search check, searched first, new public item, commit, command, message, before, agent, verdict
    """
    if item is None or searched is not None and searched < item.at + 1:
        return []
    return [f"{who}: no SEARCH event before its first new public item ({item.sha[:10]} on {where}): {item.id}. "
            f"Run the search, reuse what it finds, then commit the work again: {command}"]


def command(env: Mapping[str, str], py: str, door: str) -> str:
    """The search command as an agent runs it: the lane's env words, the interpreter and index_api.py's path, each
    already quoted for the shell.

    tags: search command, command line, shell, env, lane, index, find, brief, refusal, render, quote, print
    """
    return " ".join([*(f"{k}={v}" for k, v in env.items()), py, door, PURPOSE])


def local_command(lane: tracelog.SearchLane) -> str:
    """command() for this machine: this interpreter and the index_api.py beside this file.

    tags: search command, local, interpreter, lane, quote, shell, index, find, this machine, print, launch
    """
    return command({k: shlex.quote(v) for k, v in lane.env().items()}, shlex.quote(Path(sys.executable).as_posix()),
                   shlex.quote(Path(index_api.__file__).resolve().as_posix()))


def lane_dir(repo: Path | str, branch: str) -> Path:
    """The folder of the branch's launch record and trace in the clone's common git dir.

    tags: lane dir, folder, common git dir, worktree, branch, record, trace, path, locate, search lane
    """
    common = anchors.git_checked(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common) / LANES / quote(branch, safe="")


def launched(repo: Path | str, branch: str) -> Launch | None:
    """The branch's launch record, None when it has none. An unreadable record raises ValueError.

    tags: launched, read, launch record, branch, lane, json, none, lookup, load, parse, search lane
    """
    path = lane_dir(repo, branch) / RECORD
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Launch(data["branch"], data["start"], tracelog.SearchLane(**data["lane"]))
    except (KeyError, TypeError, tracelog.TraceRefused) as e:
        raise ValueError(f"{path} is no launch record: {e!r}") from e


def launch(repo: Path | str) -> Launch:
    """Open the lane of the checked-out branch, or return the one already open on this work (its start is in the
    branch's history).

    tags: launch, open lane, record, write, branch, start commit, search lane, trace dir, coding agent, idempotent
    """
    branch, head = current_branch(repo), anchors.git_checked(repo, "rev-parse", "HEAD").strip()
    if not branch:
        raise ValueError("a lane needs a branch: git checkout -b <branch> first")
    old = launched(repo, branch)
    if old and old.start in anchors.git_checked(repo, "rev-list", head).split():
        return old
    home = lane_dir(repo, branch)
    new = Launch(branch, head, tracelog.SearchLane(str(home / "trace"), branch, uuid.uuid4().hex))
    home.mkdir(parents=True, exist_ok=True)
    (home / RECORD).write_text(json.dumps(asdict(new)), encoding="utf-8")
    return new


def current_branch(repo: Path | str) -> str:
    """The checked-out branch, "" when HEAD is detached.

    tags: current branch, git, head, detached, symbolic ref, name, checkout, worktree, lookup, lane
    """
    return anchors.git_checked(repo, "branch", "--show-current").strip()


def check_lane(repo: Path | str, base: str, branch: str = "", known: Iterable[str] = ()) -> list[str]:
    """The problems of the lane on `branch` (default: the checked-out one) from its fork off base to HEAD, judged by
    its launch record (`known`: new_items); new public items with no record are refused.

    tags: check lane, search check, land, push, branch, launch record, refuse, base, fork, trace, gate, problems
    """
    fork = anchors.git_checked(repo, "merge-base", base, "HEAD").strip()
    item = next((i for _, i in new_items(repo, fork, "HEAD", modules(repo, fork), known)), None)
    if item is None:
        return []
    branch = branch or current_branch(repo)
    rec = launched(repo, branch)
    if rec is None:
        me = f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(Path(__file__).resolve().as_posix())}"
        return problems(branch or "detached HEAD", branch or "HEAD", item, None,
                        f"{me} launch . (no launch record; it prints the search to run)")
    trace = Path(rec.lane.trace)
    first = first_searches(tracelog.read(trace).events, rec.lane.run) if trace.is_dir() else {}
    return problems(branch, branch, item, first.get(rec.lane.row), local_command(rec.lane))


def main(argv: list[str] | None = None) -> int:
    """tags: main, cli, launch, check, search lane, arguments, exit code, entry point, land script, print"""
    p = argparse.ArgumentParser(description="a lane's search before its first new public item")
    p.add_argument("step", choices=("launch", "check"))
    p.add_argument("tree")
    p.add_argument("--base", default="")
    p.add_argument("--branch", default="", help="the lane's branch when HEAD is detached at its tip")
    a = p.parse_args(argv)
    if a.step == "check" and not a.base:
        p.error("check needs --base")
    try:
        if a.step == "launch":
            print(local_command(launch(a.tree).lane))
            return 0
        probs = check_lane(a.tree, a.base, a.branch)
    except (ValueError, anchors.AnchorsGitError) as e:
        probs = [f"search check: {e}"]
    print("\n".join(probs) or "SEARCHED OK")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
