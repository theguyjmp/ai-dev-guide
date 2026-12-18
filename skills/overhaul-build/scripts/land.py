"""Land one function's branch on main (overhaul v2). Deterministic, no LLM, Python stdlib only.

    py -3 land.py --repo R --fn ID [--main main] [--wait 30] [--timeout 1800] [--polish] [--parallel] [--target-dir D]

Sequential under the lock file R/.overhaul/lock (created with O_EXCL, removed on exit; drive.py takes the same lock to
write state.json and takes it through drivelock.take too). All work happens in the worktree
R/.overhaul/wt/land, never in R's own working tree. --parallel (what drive.py runs) gates steps 1-5 on main outside
the lock in R/.overhaul/wt/land-<ID> and takes the lock only for step 6; if main moved meanwhile it re-merges main
and reruns the whole-tree commands, its own acceptance and only the proven rows the newly landed work can affect
(regate_rows: newly proven rows, rows of touched modules and their `Depends on:` dependents; every row when a newly
landed file lies outside every module's Paths). [harness] heavy_tests (globs) run through [harness] heavy_runner
(placeholders {sha} {stem} {test} {file} {node} {slot}; exit 0 = pass; an unreachable host retries once, then runs
locally). [harness] land_timeout_min (default 20, 0 = off) stops the land: event land_timeout names the slowest test.

  1. The branch fn/<ID> must not edit plan files (spec/, tests/acceptance/, overhaul.toml): those change only in a plan
     commit on main. Planned tests are anchors (anchors.py): a test file that was in the plan commit may not be
     modified, renamed or deleted; new test files are fine.
  2. RED BEFORE: the function's acceptance must FAIL on main. If it passes: `acceptance already green before change`.
  3. Merge main into fn/<ID> (no force, no rewrite).
  4. The whole-tree commands test, lint, dup, literals, shape, cycles and entry_lint from overhaul.toml [commands] must
     pass on the merged tree, then every [commands.extra] command (name = command: project lints such as stylelint
     or an i18n check). A pytest exit of 5 (no tests collected) counts as pass.
  5. GREEN AFTER: the function's acceptance passes on the merged tree, and every row already `proven` still passes.
     Tests run batched: one command per test target (cargo `--test <stem>` with every exact name, one pytest call),
     failures mapped back to test ids; the first failing id then reruns alone so land.out holds its own output.
     A whole-tree `test` failure or a regression outside the branch's footprint reruns alone on clean main up to 3
     times; if it fails there too the reason starts `main flake: test=.. path=.. module=..` and drive.py sends it
     to a fix in the owning module instead of failing the function. A proven test whose file matches a [tiers]
     glob (`scale = ["tests/acceptance/scale_*.rs"]`) reruns only when its row's module is the function's own or a
     module whose ARCHITECTURE.md Paths the branch changes (or a stacked row's); the function's own always run.
     A tier test that fails reruns alone, serially after the batch, up to 2 more times before it is a regression
     (a timing bench starved by builders); a pass prints `tier rerun passed`. Acceptance runs at ABOVE_NORMAL.
  6. One commit sets the row's status cell to `proven` in FUNCTIONS.md; main fast-forwards to it (and fn/<ID> too).

FUNCTIONS.md rows: | id | phase | module | deps | entry | acceptance | status |, acceptance =
`tests/acceptance/<f>.py::<test>` (or `<f>.rs`) items separated by `;`. The acceptance command template takes {test}
(the test name), {file} (the test file), {stem} (the file name without suffix: a Rust [[test]] target) or {node}
(file::test); `{scripts}` in any command is this skill's scripts folder. [commands.acceptance_by] maps a glob on the test
file to its own template (`"tests/acceptance/scale_*.rs" = "cargo test --release --test {stem} -- --exact {test}
--test-threads=1"`); the first matching glob wins, else [commands] acceptance.

Writes the untracked R/.overhaul/state.json (functions[ID]: status proven on success, last_reason on failure; attempts
are drive.py's) and appends one line to R/.overhaul/log.jsonl. Any failure prints one reason line, exits 1 and leaves
main untouched. Started under a drive that loaded other code (an install since it started), it exits
drivelock.NOT_NOW at once with a `NOT NOW:` line (codewatch.not_now); drive requeues the row, not charged. The failing command's full output stays in R/.overhaul/land.out. CARGO_TARGET_DIR is set to
--target-dir (default R/.overhaul/target/land), reused by every land and never shared with a concurrent one.

--polish lands a polish fix branch fn/<ID> (no FUNCTIONS row, no red-before): steps 1, 3 and 4, then every proven row
still passes and main fast-forwards to the merged commit. It logs polish_land_ok or polish_land_fail and writes no
state.json entry.
"""
import argparse
import contextlib
import datetime
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import PurePosixPath

import anchors  # beside this script
import affected  # beside this script: the one affected-test selector and [tiers] reader
import archmap  # beside this script: the one ARCHITECTURE reader
import codewatch  # beside this script: refuse while the drive that started us runs other code
import drivelock  # beside this script: NOT_NOW
import fntable  # beside this script: the one FUNCTIONS reader
import index_api  # beside this script: the capability INDEX files and the semantic duplicate gate
import memcap  # beside this script: [limits] proc_mem_gb
import priority  # beside this script: Windows process priority classes
import rust_tests  # beside this script: the lister's stub markers (stub_rows), keyed by row id
import tracelog  # beside this script: the one trace writer (log.jsonl); every land decision emits through it (T2)
os.environ.setdefault("PROPTEST_DISABLE_FAILURE_PERSISTENCE", "1")  # no .proptest-regressions files (vc1)
os.environ.setdefault("PROPTEST_RNG_SEED", "0")  # fixed seed: a property green at land stays green on main (vc1)
os.environ.setdefault("OVERHAUL_HARNESS", "land")  # the main guard lets only the harness move main's code
# Every git call here names its repo by cwd, so an inherited GIT_DIR (set for hooks and `rebase -x`) is always wrong:
# it once sent a test's `git init` into the caller's repo.
GIT_LOCAL_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_NO_REPLACE_OBJECTS",
                 "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_INTERNAL_SUPER_PREFIX", "GIT_SHALLOW_FILE", "GIT_NAMESPACE")
for _var in GIT_LOCAL_ENV:  # drive.py imports land first, so this covers drive and every child it starts
    os.environ.pop(_var, None)

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPTS_DIR)
WHOLE_TREE = ("test", "lint", "dup", "literals", "shape", "cycles", "entry_lint")
LAND_WRITE = "OVERHAUL_LAND_WRITE"  # advance's marker: the new sha of its own update of main, in its git call only
FILES_COLUMN = "files"  # the FUNCTIONS column of a row's own files (plan_validate requires it); drive.py reads it
GREEN_BEFORE = "acceptance already green before change"
LAND_ENDS = ("land_ok", "land_fail", "land_timeout")  # the one record a function land ends with (finish writes it)


class LandFail(Exception):
    """One reason line; the land stops and main stays untouched. `rule` and `inputs` name what refused it and what it
    read, `step` the check step it came from (check_step sets it): the handler that ends the land emits them once
    (T2), `rule` defaulting to the type's name and `inputs` to the refs the land read.

    tags: error, exception, refuse, land, reason, rule, inputs, step, stop, failure, gate, main untouched, fail closed, type
    """

    def __init__(self, reason: str = "", *, rule: str = "", inputs: tuple[str, ...] = (), step: str = ""):
        super().__init__(reason)
        self.rule, self.inputs, self.step = rule, tuple(inputs), step


class MissingTarget(LandFail):
    """cargo was asked for a `--test` target that does not exist: an error, never the required red and never a pass
    (proof-integrity-core ruling 10; resolving a grouped file's target is studio-seams-core B1's).

    tags: cargo, test target, missing, unknown, error, refuse, land failure, not a pass, rust, exception, integration test, type
    """


NO_TARGET = re.compile(r"^error: no test target named `([^`]+)`", re.M)


def missing_target(cmd, output):
    """The MissingTarget reason when `output` (of `cmd`) is cargo refusing an unknown `--test` target, else ''.

    tags: cargo, test target, missing, unknown, parse, output, error message, detect, regex, reason, rust, refuse, command
    """
    m = NO_TARGET.search(output or "")
    return f"`{cmd}`: cargo has no test target `{m.group(1)}`; the command names none of the root Cargo.toml's " \
        "[[test]] targets" if m else ""


class NoVerdict(LandFail):
    """A test this host compiles out (its platform cfg is false here): a run of it proves nothing, so it is an error,
    never the required red and never a pass (proof-integrity-core ruling 12).

    tags: compiled out, platform, cfg, host, no verdict, error, refuse, land failure, not a pass, test, exception, type
    """


def gated(wt, nodes) -> dict[str, list[str]]:
    """{node: the platforms of its tests} of each node this host compiles out, as listed in wt's tree
    (anchors.compiled_out, the one owner); a test file the lister refuses is a LandFail with its reason.

    tags: platform, cfg, compiled out, tests, nodes, host, gate, os, list, lister, worktree, skip, no verdict
    """
    try:
        out = anchors.compiled_out(anchors.dir_reader(wt), nodes, anchors.host_os())
    except anchors.ListerError as e:
        raise LandFail(str(e)) from e
    return {n: sorted({c.text for t, c in out.items() if t == n or anchors.test_file(t) == n})
            for n in dict.fromkeys(nodes) if n in out or any(anchors.test_file(t) == n for t in out)}


def no_verdict(off) -> str:
    """The one line naming the nodes of gated(): what each needs and what this host is.

    tags: message, reason, platform, cfg, compiled out, host os, format, nodes, line, refuse, no verdict, summary
    """
    return f"no verdict on this host ({anchors.host_os()}): " + "; ".join(
        f"{n} compiles only under cfg({' / '.join(cfgs)})" for n, cfgs in off.items())


class LandTimeout(LandFail):
    """The land ran past [harness] land_timeout_min: logged as land_timeout, naming the slowest test.

    tags: timeout, time budget, land, exception, error, slowest test, minutes, refuse, failure, log, type, deadline
    """


LAND_TIMEOUT = "land timeout:"
LAND_TIMEOUT_MIN = 20.0  # [harness] land_timeout_min default; 0 = no budget
COMMAND_TIMEOUT_S = 1800.0  # seconds per command (--timeout default; drive.py's --mark-proven run too)
# The land's time budget: `end` (time.monotonic) or None, and (seconds, label) of every acceptance run so far.
BUDGET = {"end": None, "minutes": 0.0, "times": []}


def start_budget(minutes):
    """Start the land's time budget of the given minutes (0 means none).

    tags: timeout, budget, start, deadline, minutes, land, clock, monotonic, reset, timer, time limit
    """
    BUDGET.update(end=time.monotonic() + minutes * 60 if minutes > 0 else None, minutes=minutes, times=[])


def pause_budget(seconds):
    """Time spent waiting (for the lock, for stacked lands) is not the land's own: push the deadline back.

    tags: timeout, budget, pause, deadline, extend, wait, lock, stacked, push back, time spent, clock, timer
    """
    if BUDGET["end"] is not None:
        BUDGET["end"] += max(0.0, seconds)


def slowest():
    """(label, seconds) of the slowest acceptance run so far, or ("", 0).

    tags: slowest, test, acceptance, time, seconds, label, max, budget, timing, profile, report
    """
    return max(((lbl, s) for s, lbl in BUDGET["times"]), key=lambda x: x[1], default=("", 0.0))


def timeout_reason():
    """Build the land timeout reason naming the slowest test and the fix.

    tags: timeout, reason, message, slowest test, minutes, land, split, heavy tests, format, error text, budget, hint
    """
    lbl, secs = slowest()
    return (f"{LAND_TIMEOUT} over {BUDGET['minutes']:g} min ([harness] land_timeout_min); slowest test "
            f"{lbl or '?'} ({secs:.0f}s): split it or move it to [harness] heavy_tests")


def land_timeout_min(conf):
    """Read the land timeout in minutes from the config, with a default.

    tags: timeout, config, minutes, land, harness, setting, default, parse, float, read config, limit, toml
    """
    try:
        return float((conf.get("harness") or {}).get("land_timeout_min", LAND_TIMEOUT_MIN) or 0)
    except (TypeError, ValueError):
        return LAND_TIMEOUT_MIN


def now_iso():
    """Return the current local time as an ISO 8601 string to the second.

    tags: time, now, timestamp, iso, local, timezone, seconds, datetime, format, clock, date
    """
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def git(cwd, *args, check=True, env=None):
    """Run a git command in a directory and raise LandFail on a nonzero exit.

    tags: git, run, subprocess, command, cwd, output, error, check, exit code, wrapper, capture, utf-8, cli
    """
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env)
    if check and p.returncode != 0:
        msg = [ln.strip() for ln in (p.stderr.strip() or p.stdout.strip()).splitlines() if ln.strip()]
        text = " / ".join(msg)[:600] if msg else "exit %d" % p.returncode  # git's cause comes before "Aborting"
        raise LandFail(f"git {args[0]} failed: {text}")
    return p


# ---- lock -----------------------------------------------------------------------------------------------------------

LOCK_LEGACY = drivelock.Legacy.LAND  # .overhaul/lock's text "<owner> pid N since <iso>" while its old readers run


def lock_path(repo, name="lock"):
    """Return the path of a named lock file under the repo's state folder.

    tags: lock, path, file, overhaul, repo, state folder, name, join, drive lock, location
    """
    return os.path.join(repo, ".overhaul", name)




# ---- FUNCTIONS.md ---------------------------------------------------------------------------------------------------

def parse_functions(text):
    """{id: {"acceptance": [nodes], "status": str, "line": index, "module": str, "row": FnRow, "files": [paths]}}:
    land's projection of the one FUNCTIONS reader. Any table problem is a LandFail naming its line (fail closed: no landing).

    tags: parse, functions, table, rows, acceptance, status, module, files, read, fail closed, markdown, project, id, projection
    """
    try:
        table = fntable.read(text).by_id()
    except fntable.FnTableError as e:
        raise LandFail(str(e)) from e
    rows = {}
    for fid, r in table.items():
        nodes = anchors.acceptance_items(r.cell("acceptance"))
        files = [fntable.bare(x) for x in re.split(r"[,;]", r.cell(FILES_COLUMN))]
        rows[fid] = {"acceptance": [x for x in nodes if x != "-"], "status": r.status, "line": r.line,
                     "module": fntable.bare(r.cell("module")), "row": r,
                     "files": [f for f in files if f not in ("", "-")]}
    return rows


FID = r"[A-Za-z0-9][A-Za-z0-9._-]*"
# a land.py subject; group 1 its fid, if any (periodic.culprit_fid reads it)
LAND_MSG = re.compile(rf"^(?:(?:land|polish)\s+({FID})|reprove):")
LAND_SUBJECT = re.compile(
    rf"^(?:land (?P<lfid>{FID}): (?:(?P<proven>proven)|(?P<held>held \([^)]*\))|(?P<lmerge>(?:merge|stack) .+))"
    rf"|polish (?P<pfid>{FID}): (?:(?P<polish>regenerate INDEX)|(?P<pmerge>merge .+))"
    rf"|reprove: (?:proven (?P<rids>{FID}(?: {FID})*)|settle (?P<sids>{FID}(?: {FID})*))(?: \(evidence [^)]+\))?)"
    rf"(?:; proven (?P<ids>{FID}(?: {FID})*))?$")


class LandKind(StrEnum):
    """The shapes of land.py's commit subjects. Every kind but MERGE is a tip shape: the last commit of a landing's
    main update, proving the rows it names; a MERGE proves nothing and passes only below such a tip.

    tags: enum, commit subject, kind, proven, held, polish, reprove, merge, land, tip, type, shapes
    """
    PROVEN = "proven"  # land <fid>: proven[; proven <ids>]
    HELD = "held"  # land <fid>: held (<reason>)[; proven <ids>]
    POLISH = "polish"  # polish <fid>: regenerate INDEX[; proven <ids>]
    REPROVE = "reprove"  # reprove: proven <ids>|settle <ids>[ (evidence <file>)]; settle: moved cells, none proven
    MERGE = "merge"  # land <fid>: merge|stack ..., polish <fid>: merge ...


@dataclass(frozen=True)
class LandSubject:
    """A parsed land commit subject: its kind, function id and proven rows.

    tags: commit subject, parsed, kind, function id, proven rows, record, land, dataclass, type, tip
    """
    kind: LandKind
    fid: str | None
    proven: frozenset[str]  # the rows this commit may move to `proven`


def land_subject(subject: str) -> LandSubject | None:
    """The one typed parser of land.py's subjects (periodic, held_rows and hand_proven read it), None for any other.

    tags: parse, commit subject, regex, land, kind, function id, proven ids, merge, held, polish, reprove, typed parser
    """
    m = LAND_SUBJECT.match(subject or "")
    if not m:
        return None
    if m["lmerge"] or m["pmerge"]:
        return LandSubject(LandKind.MERGE, m["lfid"] or m["pfid"], frozenset())
    ids = frozenset((m["ids"] or "").split()) | frozenset((m["rids"] or "").split())
    if m["rids"] or m["sids"]:
        return LandSubject(LandKind.REPROVE, None, ids)
    if m["polish"]:
        return LandSubject(LandKind.POLISH, m["pfid"], ids)
    kind = LandKind.PROVEN if m["proven"] else LandKind.HELD
    return LandSubject(kind, m["lfid"], ids | ({m["lfid"]} if kind is LandKind.PROVEN else set()))


class MoveWhy(StrEnum):
    """Why a row counts as moved to proven: moved, added or kept.

    tags: enum, proven, move, reason, added, kept, status change, hand edit, type, row
    """
    TO_PROVEN = "to_proven"  # a status cell moved to `proven`
    ADDED_PROVEN = "added_proven"  # a row added as `proven` (a renamed id is an added row)
    KEPT_PROVEN = "kept_proven"  # `proven` kept over an acceptance cell that changed: tests that never ran


@dataclass(frozen=True)
class ProvenMove:
    """One row moved to proven and why it moved.

    tags: record, proven, move, row, reason, status change, dataclass, hand edit, type, detection
    """
    row: str
    why: MoveWhy


def _fn_rows(text: str | None) -> dict[str, fntable.FnRow]:
    """{id: row} of a FUNCTIONS text (None: no such file, no rows); FnTableError on any table problem."""
    return {} if text is None else fntable.read(text).by_id()


def _moves(before: dict, after: dict) -> dict[str, MoveWhy]:
    out = {}
    for fid, r in after.items():
        b = before.get(fid)
        if r.status != "proven" or (b is not None and b.status == "proven"
                                    and b.cell("acceptance") == r.cell("acceptance")):
            continue
        out[fid] = MoveWhy.ADDED_PROVEN if b is None else \
            MoveWhy.KEPT_PROVEN if b.status == "proven" else MoveWhy.TO_PROVEN
    return out


def proven_moves(before: str | None, after: str | None, merged=()) -> tuple[ProvenMove, ...]:
    """The rows a FUNCTIONS change moves to `proven` (read through fntable only; FnTableError on any problem in any
    text: fail closed). `merged`: a merge commit's other parents' texts; a move holds only against every parent (a
    cell `proven` in any parent is a carried land commit, no move). A demotion, a deleted row and a re-render are no
    move. None: no such file.

    tags: proven, moves, functions table, diff, before after, status, rows, merge, parents, fail closed, hand edit, detect, demotion
    """
    rows = _fn_rows(after)
    moves = _moves(_fn_rows(before), rows)
    for other in merged:
        theirs = _moves(_fn_rows(other), rows)
        moves = {f: w for f, w in moves.items() if f in theirs}
    return tuple(ProvenMove(f, w) for f, w in moves.items())


def hand_held(before: str | None, after: str | None, merged=()) -> frozenset[str]:
    """The rows a FUNCTIONS change moves to `held` (an added row included, against every parent as proven_moves) that
    are not settle's. A move is settle's when stack.settle, over the after table with every moved row back at its cell
    before, holds that row (DEPS): it was proven, and a dep is not, so a chain demoted in one change passes whole and
    a hand move (a proven row whose deps are proven, a planned or an added row) is returned. FnTableError: fail closed.

    tags: held, moves, hand edit, functions table, diff, settle, deps, demotion, rows, merge parents, detect, fail closed, dependency
    """
    import stack  # noqa: PLC0415 - stack imports land (PROVEN, HELD)
    if after is None:
        return frozenset()
    was, t = _fn_rows(before), stack.table(after)
    moved = {f for f, cell in t.cells.items() if cell == HELD}
    for text in (before, *merged):
        prior = _fn_rows(text)
        moved -= {f for f in moved if f in prior and prior[f].status == HELD}
    if not moved:
        return frozenset()
    back = {**t.cells, **{f: was[f].status if f in was else PLANNED for f in moved}}
    return frozenset(moved - set(stack.settle(back, t.deps).held))


def _named(subject: LandSubject | None) -> frozenset[str]:
    return subject.proven if subject and subject.kind is not LandKind.MERGE else frozenset()


def _commit_moves(repo, sha: str, parents: list[str]) -> tuple[ProvenMove, ...]:
    """A commit's moves against every parent (the root against no file), FUNCTIONS at its own overhaul.toml's path."""
    fpath = anchors.functions_at(repo, sha)
    texts = [anchors.show_at(repo, p, fpath) for p in parents] or [None]
    return proven_moves(texts[0], anchors.show_at(repo, sha, fpath), texts[1:])


def _commit_hand_held(repo, sha: str, parents: list[str]) -> frozenset[str]:
    fpath = anchors.functions_at(repo, sha)
    texts = [anchors.show_at(repo, p, fpath) for p in parents] or [None]
    return hand_held(texts[0], anchors.show_at(repo, sha, fpath), texts[1:])


def hand_proven(repo, old: str, new: str, writer: str) -> list[str]:
    """One line per refused `proven` move in the main update old..new (old empty or zeros: from the root). Only
    land.py's tip commit (`writer` == "land") may move rows, exactly those its subject names; a move to `held` is
    admitted only as that tip's own `land <fid>: held` row or as stack.settle's (RS1); a land subject on any
    other commit, a MERGE tip and every KEPT_PROVEN are refused; then the net check over old..new. AnchorsGitError,
    JudgeConfigError or FnTableError on a failure: fail closed.

    tags: hand edit, proven, refuse, main update, commit range, rev-list, writer, guard, audit, tip commit, subject, net check, fail closed
    """
    whole = not old or not old.strip("0")
    lines = anchors.git_checked(repo, "rev-list", "--reverse", "--parents", new if whole else f"{old}..{new}")
    commits = [line.split() for line in lines.splitlines() if line.strip()]
    tip = commits[-1][0] if commits else ""
    out = []
    for sha, *parents in commits:
        subject = land_subject(anchors.git_checked(repo, "log", "-1", "--format=%s", sha).strip())
        own_tip = writer == "land" and sha == tip and subject is not None and subject.kind is not LandKind.MERGE
        if subject and writer != "land":
            out.append(f"{sha[:12]}: a land subject on a {writer} commit")
        elif subject and not own_tip and subject.kind is not LandKind.MERGE:
            out.append(f"{sha[:12]}: a land subject below land.py's tip")
        elif subject and sha == tip and subject.kind is LandKind.MERGE:
            out.append(f"{sha[:12]}: a merge is no landing's tip")
        moved = _commit_moves(repo, sha, parents)
        named = _named(subject) if own_tip else frozenset()
        exact = {m.row for m in moved if m.why is not MoveWhy.KEPT_PROVEN} == named
        out += [f"{sha[:12]} {m.row}: {m.why.value} by {writer}" for m in moved
                if m.why is MoveWhy.KEPT_PROVEN or not exact or m.row not in named]
        out += [f"{sha[:12]} {row}: to_held by {writer}" for row in sorted(_commit_hand_held(repo, sha, parents))
                if not (own_tip and subject.kind is LandKind.HELD and row == subject.fid)]
    tip_named = _named(land_subject(anchors.git_checked(repo, "log", "-1", "--format=%s", tip).strip())) \
        if tip and writer == "land" else frozenset()
    fpath = anchors.functions_at(repo, new)
    net = proven_moves(None if whole else anchors.show_at(repo, old, fpath), anchors.show_at(repo, new, fpath))
    out += [f"net {m.row}: {m.why.value} that no land tip names" for m in net
            if m.why is not MoveWhy.KEPT_PROVEN and m.row not in tip_named]
    return out


def hand_proven_main(argv) -> int:
    """`land.py --hand-proven OLD NEW --writer W --repo R`: exit 1 with the refused moves, 2 on a failure.

    tags: command line, hand edit, proven, refuse, guard, argparse, cli, exit code, main update, writer, old new, check
    """
    ap = argparse.ArgumentParser(description="refuse a main update that moves a row to proven by hand")
    ap.add_argument("--hand-proven", nargs=2, metavar=("OLD", "NEW"), required=True)
    ap.add_argument("--writer", required=True)
    ap.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    try:
        bad = hand_proven(a.repo, *a.hand_proven, a.writer)
    except (anchors.AnchorsGitError, anchors.JudgeConfigError, fntable.FnTableError) as e:
        print(f"overhaul guard: cannot judge proven moves: {e}", file=sys.stderr)
        return 2
    for line in bad:
        print(f"overhaul guard: {line}", file=sys.stderr)
    return 1 if bad else 0


# ---- the landing's outcome (judge-files J1, the fix-8 and fix-9 rulings): typed, one writer of row states ----------

PROVEN, PLANNED, HELD = "proven", "planned", "held"  # HELD: landed, not proven (not proven for every count)


@dataclass(frozen=True)
class RowState:
    """A row's state after a landing: its cell (PROVEN, PLANNED or HELD) and, when it is not proven, why and the names
    behind it.
    tags: row state, proven, held, planned, held_why, names, outcome, landing, cell"""
    status: str  # PROVEN, PLANNED or HELD
    held_why: anchors.HeldWhy | None = None  # why not proven: every HELD row, and a PLANNED one stack.mark kept (STUB)
    names: tuple[str, ...] = ()  # the inputs (INPUTS) or `<id>: <why>` (NO_VERDICT) behind a held state

    def reason(self) -> str:
        """`<held_why>: <names>`, how a commit body and a report line name why the row is not proven.

        tags: reason, held why, names, format, report, commit body, row state, not proven, text, label
        """
        return f"{self.held_why.value if self.held_why else '-'}: {', '.join(self.names)}"


@dataclass(frozen=True)
class Demotion:
    """A row a landing's write moved off proven that the landing did not ask about (stack.mark's `demoted`, settle's
    terms over the whole table): the row, its state now (the cell written and its Hold) and its cell before. settle
    demotes proven rows only, so `was` is PROVEN.
    tags: demotion, demoted, proven, settle, row state, landing, stack.mark, held, planned, trace"""
    row: str
    now: RowState
    was: str = PROVEN


@dataclass(frozen=True)
class RowLanding:
    """One row's landing: the judge's verdict, whether its proof tests ran and passed, by id, and, when the write left
    the row's cell other than its verdict asks (`kept`, write_proven attaches it), that cell: stack.mark kept it from
    proven (settle's terms: a stub marker keyed to it, a dep not proven) with its Hold, or a reprove left a planned
    row's red proof unwritten (planned: never proven, nothing to hold).
    tags: landing, row, judge, ran, kept, hold, stack.mark, outcome, proof"""
    call: anchors.JudgeCall
    ran: anchors.RanCall
    kept: RowState | None = None

    @property
    def row(self) -> str:
        """Return the id of the row this landing is for.

        tags: row, id, function id, landing, accessor, property, judge call, name
        """
        return self.call.row

    @property
    def state(self) -> RowState:
        """The one rule: the cell the write left the row at when it is not the verdict's (`kept`), else the verdict's.
        tags: row state, rule, verdict, judge, proven, held, kept, stub, deps, n1a"""
        return self.kept or self.asked

    @property
    def asked(self) -> RowState:
        """The state the verdict asks (N1a maps the verdict onto anchors.HeldWhy here only): UNCHANGED and PASSED is
        proven; NO_PROOF_TEST stays planned; INPUTS or UNKNOWN is held INPUTS; UNCHANGED but not PASSED is held
        NO_VERDICT. write_proven writes it, and stack.mark's terms may keep the row from it (`kept`).
        tags: row state, verdict, judge, asked, proven, held, planned, no verdict, inputs, n1a"""
        verdict = self.call.verdict
        if verdict is anchors.Judge.NO_PROOF_TEST:
            return RowState(PLANNED)
        if verdict in (anchors.Judge.INPUT_CHANGE, anchors.Judge.UNKNOWN):
            return RowState(HELD, anchors.HeldWhy.INPUTS, tuple(sorted(self.call.inputs)))
        if self.ran.verdict is anchors.Ran.PASSED:
            return RowState(PROVEN)
        return RowState(HELD, anchors.HeldWhy.NO_VERDICT, self.red())

    def red(self) -> tuple[str, ...]:
        """`<id>: <why>` of each proof id that did not pass (a failed one's why is `fail`).

        tags: red, proof ids, failed, no verdict, why, names, report, ran
        """
        return tuple(f"{i}: {why.value if why else 'fail'}" for i, why in self.ran.ids)

    def reason(self) -> str:
        """Why the row is not proven, as a report line names it: its state's Hold, else (a planned row) its red proof
        ids, else that it has no proof test.

        tags: reason, not proven, report, held why, red, no proof test, planned, text, refusal
        """
        if self.state.held_why is not None:
            return self.state.reason()
        if self.call.verdict is anchors.Judge.NO_PROOF_TEST:
            return anchors.Judge.NO_PROOF_TEST.value
        return "red: " + ", ".join(self.red())


@dataclass(frozen=True)
class LandOutcome:
    """The result of one landing: new main sha, row landings and proven cell count.

    tags: outcome, landing result, sha, rows, proven cells, record, dataclass, type, land, history, count
    """
    sha: str
    rows: tuple[RowLanding, ...]  # the landing's own row (none for a polish or --reprove) and every held row
    cells: int  # the proven cells of FUNCTIONS at `sha`: proven_history's count
    demoted: tuple[Demotion, ...] = ()  # the other rows its write moved off proven, each traced and named in its body


class OutcomeMismatch(RuntimeError):
    """A defect, never a refusal: a step would report a row state its FUNCTIONS cell does not hold (outcome_at's
    invariant). Raised before main moves.

    tags: outcome, mismatch, invariant, cell, defect, row state, report, check"""


def outcome_at(sha: str, text: str, rows: tuple[RowLanding, ...], demoted: tuple[Demotion, ...] = ()) -> LandOutcome:
    """The one constructor of a step's LandOutcome (a landing, a polish, a reprove), from the FUNCTIONS `text` main
    holds at `sha` after the step. The invariant lives here, once: every row it reports and every demotion has the
    state its cell holds (a reader never sees a state main does not hold); OutcomeMismatch otherwise. Each step
    calls it before it advances main.
    tags: outcome, constructor, invariant, cell, row state, check, proven count, landing, polish, reprove"""
    import stack  # noqa: PLC0415 - stack imports land (PROVEN, HELD)
    cells = stack.table(text).cells
    bad = [f"{row} reported {status}, cell {cells.get(row, 'absent')}"
           for row, status in [(r.row, r.state.status) for r in rows] + [(d.row, d.now.status) for d in demoted]
           if cells.get(row) != status]
    if bad:
        raise OutcomeMismatch(f"outcome at {sha[:12]} disagrees with its cells: " + "; ".join(bad))
    return LandOutcome(sha, tuple(rows), sum(c == PROVEN for c in cells.values()), tuple(demoted))


@dataclass(frozen=True)
class Written:
    """write_proven's result: the rows as landed, the other rows the same write demoted, and every row whose cell the
    write changed (none: FUNCTIONS is as it was, so nothing needs a commit).

    tags: write, written, cells, rows, demoted, moved, landing, commit, status writer, result
    """
    rows: tuple[RowLanding, ...]
    demoted: tuple[Demotion, ...]
    moved: tuple[str, ...]
    text: str  # the FUNCTIONS text written: outcome_at's cells

    def body(self) -> str:
        """The commit body naming each cell settle decided: a row kept from proven, a row demoted.

        tags: commit body, message, demoted, kept, planned, held, stub, deps, settle, cells, text
        """
        return "\n".join([f"{r.kept.status} {r.row} ({r.kept.reason()})" for r in self.rows if r.kept and r.kept.held_why] +
                         [f"demoted {d.row}: {d.was} -> {d.now.status} ({d.now.reason()})" for d in self.demoted])


def apply_outcome(state: dict, outcome: LandOutcome) -> dict:
    """Write a landing's held evidence (held_why, held_names; a demoted row's too) into state.json's record, never a
    row state: the row's
    state is its cell, write_proven's (RS1). proven_history counts the proven cells (stack.record_history).
    tags: outcome, state.json, held_why, held_names, record, evidence, history, rs1, landing"""
    import stack  # noqa: PLC0415 - stack imports land (PROVEN, HELD)
    for row, rs in [(r.row, r.state) for r in outcome.rows] + [(d.row, d.now) for d in outcome.demoted]:
        entry = state["functions"].setdefault(row, {"attempts": 0})
        if rs.held_why is not None:
            entry.update(held_why=rs.held_why.value, held_names=list(rs.names))
        else:
            entry.pop("held_why", None)
            entry.pop("held_names", None)
    if any(landing.state.status == PROVEN for landing in outcome.rows):
        stack.record_history(state, outcome.cells)
    return state


def held_rows(rows: dict) -> frozenset[str]:
    """The rows landed `held` (the one reader): their FUNCTIONS cell (RS1).

    tags: held, rows, functions table, status, set, reader, filter, frozenset, cell, list
    """
    return frozenset(fid for fid, row in rows.items() if row["status"] == HELD)


def prop_of(row, fid) -> str:
    """The row's property file under the kind its first acceptance item names ("" for none).

    tags: property, file, row, acceptance, kind, path, lookup, first item, test, function, anchors
    """
    return anchors.row_property(fid, row["acceptance"])


def row_proof(rows, fid, read) -> frozenset[str]:
    """A row's proof tests in the tree `read` reads: anchors.proof_tests, the one builder of the set.

    tags: proof tests, row, acceptance, tree, read, set, lookup, anchors, builder, ids, test set
    """
    return anchors.proof_tests(rows[fid]["acceptance"], prop_of(rows[fid], fid), read)


def index_writer(repo, rev, apath):
    """judge_report's index writer for the tree at rev: index_api's generation from its ARCHITECTURE modules, or None
    (every index path judged OTHER, fail closed) when rev has no ARCHITECTURE file.

    tags: index, generate, capability, architecture, modules, revision, writer, judge report, fail closed, tree, paths, callable
    """
    arch = anchors.show_at(repo, rev, apath)
    return (lambda: index_api.generated(repo, archmap.read(arch).declared_paths(), rev)) if arch is not None else None


def judge_gate(repo, main_sha, fn_sha, branch, fpath, rows, touched, own="",
               apath="spec/ARCHITECTURE.md") -> frozenset[str]:
    """The landing's judge (judge-files J1 part 5): an edit of the FUNCTIONS file and a change of any row's proof test
    (its cell ids at main and at the merge base, unioned, and its property fns) refuse; any other judge input lands
    the row unproven. Returns the bar: gate_bar of the push's report's input_change. Fails closed (LandFail).

    tags: judge, gate, functions file, proof test, input change, refuse, edit, bar, merge base, landing, fail closed, report, check
    """
    if fpath in touched:
        raise LandFail(f"{branch} edits {fpath}")
    try:
        mb = anchors.git_checked(repo, "merge-base", main_sha, fn_sha).strip()
        base = parse_functions(anchors.show_at(repo, mb, fpath) or "")
        cells = {r: (sorted(set(rows.get(r, {}).get("acceptance", [])) | set(base.get(r, {}).get("acceptance", []))),
                     prop_of(rows.get(r) or base[r], r)) for r in {*rows, *base}}
        changed = anchors.proof_test_changes(repo, main_sha, fn_sha, cells)
        if changed:
            raise LandFail(f"{branch} changes proof tests: {', '.join(changed[:5])}")
        tests = frozenset()
        if own in base:
            proof = row_proof(base, own, anchors.Tree(repo, mb).read)
            tests = frozenset(anchors.test_file(i) for i in proof) | ({prop_of(base[own], own)} - {""})
        paths = anchors.ProofPaths(frozenset(f for r in base.values() for f in r["files"]),
                                   frozenset(i for r in base.values() for i in r["acceptance"]), tests)
        report = anchors.judge_report(repo, main_sha, fn_sha, paths, index=index_writer(repo, fn_sha, apath))
    except (anchors.AnchorsGitError, anchors.JudgeConfigError, anchors.ListerError) as e:
        raise LandFail(f"judge: {e}") from e
    return anchors.gate_bar([anchors.BarPush(anchors.input_change(report))])


def run_proofs(repo, wt, rows, rids, commands, out_path, timeout):
    """(proof, results): each of `rids`' whole proof set (anchors.proof_tests) at the tree checked out in wt, every id
    run through run_ids. The one proof run of a landing, a polish and --reprove (the fix-9 ruling).

    tags: proof, run, tests, ids, worktree, results, timeout, commands, landing, polish, reprove, checkout, execute
    """
    read = anchors.Tree(repo, git(wt, "rev-parse", "HEAD").stdout.strip()).read
    try:
        proof = {r: row_proof(rows, r, read) for r in rids}
    except (anchors.ListerError, anchors.AnchorsGitError) as e:
        raise LandFail(f"judge: {e}") from e
    ids = sorted(frozenset().union(*proof.values())) if proof else []
    res = run_ids(acceptance_template(commands), ids, wt, out_path, timeout, sweep=True) if ids else {}
    absent = anchors.IdResult(anchors.IdOutcome.NONE, anchors.IdWhy.ABSENT)  # compiled out here: no line reports it
    return proof, {i: res.get(i, absent) for i in ids}


def refuse_red(proof, results, own=""):
    """A proof id reported FAIL refuses: the own row's is still red, a held row's is a regression (a NONE is not).

    tags: red, fail, refuse, regression, acceptance, proof ids, held row, merge, still red, check, outcome, land failure
    """
    for rid, ids in proof.items():
        bad = [i for i in sorted(ids) if results[i].outcome is anchors.IdOutcome.FAIL]
        if bad:
            raise LandFail(f"acceptance still red after merge: {bad[0]}" if rid == own else
                           f"regression: held {rid} {bad[0]} fails")


def marker_names(markers) -> tuple[str, ...]:
    """`path:line` of each stub marker, an unkeyed one told how to key it: the names a refusal and HeldWhy.STUB give.

    tags: stub, markers, names, path line, unkeyed, row id, message, format, refusal, held why, list, label
    """
    return tuple(f"{m.path}:{m.line}" + ("" if m.row else " (unkeyed: lead its message with its row id)")
                 for m in markers)


STUB_RULE = "stub-marker"  # the rule a stub-marker refusal names (term 1, PB12; N48, N86)


def stub_inputs(rid, names) -> tuple[str, ...]:
    """`<row>: <path:line>` per marker: what a stub-marker refusal read, naming the row and each marker.

    tags: stub, markers, inputs, refusal, row, path line, trace, names, format, n86
    """
    return tuple(f"{rid}: {n}" for n in names)


def stub_refusal(rid, names) -> LandFail:
    """Build the refusal for a row that still holds stub markers, typed: rule STUB_RULE, the row and its markers.

    tags: stub, markers, refuse, row, land failure, message, names, error, unfinished, placeholder, reason
    """
    return LandFail(f"{rid} still holds stub markers: " + ", ".join(names[:5]), rule=STUB_RULE,
                    inputs=stub_inputs(rid, names))


def stub_gate(repo, wt, base, rows, own, touched) -> None:
    """Parallel-build term 1 (PB12) on the tree checked out in wt, before the gates: the row of `own` (the landing's
    builder; none for a polish) is refused while any file of the tree holds a stub marker keyed to it, whatever its
    outcome would be (it never lands, RULES 15), and a change that adds a marker keyed to a proven row is refused as a
    regression, never a demotion (a held row is no regression, N48). Added: more of that row's markers in the changed
    Rust files `touched` than they hold at `base`, so a marker a table carries from before the term refuses no landing
    (PB18's settle demotes its row). write_proven holds the term for every row a landing would prove. LandFail.

    tags: stub, markers, gate, refuse, regression, parallel build, rust files, touched, base, row, keyed, added, tree, proven row, check
    """
    owners = {r: row["files"] for r, row in rows.items()}
    now = rust_tests.stub_rows(wt, owners)
    for rid in own:
        if ms := now.get(rid):
            raise stub_refusal(rid, marker_names(ms))
    rs = sorted({f for f in touched if f.endswith(".rs")})
    try:
        was = rust_tests.keyed_rows(((f, t) for f in rs if (t := anchors.show_at(repo, base, f)) is not None), owners)
    except anchors.AnchorsGitError as e:
        raise LandFail(f"stub markers at {base[:12]} unreadable: {e}") from e
    for rid in sorted(r for r, row in rows.items() if row["status"] == PROVEN and r not in own):
        ms = [m for m in now.get(rid, ()) if m.path in rs]
        if len(ms) > len(was.get(rid, ())):
            raise LandFail(f"regression: adds a stub marker keyed to proven {rid}: "
                           + ", ".join(f"{m.path}:{m.line}" for m in ms[:5]))


def landed_rows(rids, proof, bar, results) -> tuple[RowLanding, ...]:
    """Each row's landing: the judge's call under `bar` and whether its proof tests ran and passed, by id.

    tags: rows, landing, judge call, proof ran, results, bar, tuple, build, outcome, tests passed, verdict, collect
    """
    return tuple(RowLanding(anchors.judge_call(r, proof[r], bar), anchors.proof_ran(r, proof[r], results))
                 for r in rids)


def landing_subject(fid, rows: tuple[RowLanding, ...]) -> str:
    """`land <fid>: proven` or `land <fid>: held (<reason>)`, plus `; proven <ids>` for the held rows it proves.

    tags: commit subject, format, land, proven, held, reason, rows, message, build, ids, commit message, tip
    """
    own, others = rows[0].state, [r.row for r in rows[1:] if r.state.status == PROVEN]
    head = f"land {fid}: proven" if own.status == PROVEN else \
        f"land {fid}: held ({own.held_why.value if own.held_why else anchors.Judge.NO_PROOF_TEST.value})"
    return head + (f"; proven {' '.join(others)}" if others else "")


def write_proven(wt, fpath, rows: tuple[RowLanding, ...], reprove=False) -> Written:
    """A step's cells in its commit's tree, written by stack.mark (the one status writer: the held rows, the rows
    asked planned, then the rows that would prove), given the stub markers keyed to each row in that tree
    (parallel-build term 1, PB12: rust_tests.stub_rows, the lister's one pass), so settle's terms decide every cell
    and the table is settled in the same commit. A row a marker keeps from proven, whatever its prior state, refuses a
    landing or a polish (StubRefused, to its builder); a reprove's write (`reprove`) writes it planned STUB and the
    rest prove (N48), and never writes a row held: a row not held whose proof is red keeps its cell and is reported
    as it (planned: never proven, nothing to hold). A row whose dep is not proven lands held DEPS. A held
    NO_PROOF_TEST row is written planned; no other cell is asked planned. Returns the rows
    as landed (each one's state its cell, outcome_at's invariant), every other row the writes demoted, the rows whose
    cell changed and the text written.
    tags: status writer, stack.mark, cells, proven, held, stub, deps, reprove, landing, pb18"""
    import stack  # noqa: PLC0415 - stack imports land (PROVEN, HELD)
    fp = os.path.join(wt, fpath)
    with open(fp, encoding="utf-8", newline="") as f:
        text = f.read()
    before = stack.table(text).cells
    marks = rust_tests.stub_rows(wt, {r: row["files"] for r, row in parse_functions(text).items()})
    settings = stack.MarkSettings(stubs={r: marker_names(ms) for r, ms in marks.items() if ms})
    unwritten = {r.row for r in rows if reprove and r.asked.status == HELD and before[r.row] != HELD}
    writes = []
    for status in (HELD, PLANNED, PROVEN):  # PLANNED: a held row with no proof test; no other cell is asked planned
        ids = [r.row for r in rows if r.asked.status == status and r.row not in unwritten
               and (status != PLANNED or before[r.row] == HELD)]
        writes.append(stack.mark(writes[-1].text if writes else text, ids, status, settings))
    done = writes[-1]
    if (stuck := [r.row for r in rows if r.row in done.kept.planned]) and not reprove:
        raise stub_refusal(stuck[0], done.kept.planned[stuck[0]].names)
    cells = stack.table(done.text).cells
    rows = tuple(replace(r, kept=RowState(cells[r.row], h.why, h.names))
                 if (h := done.kept.planned.get(r.row) or done.kept.held.get(r.row)) else
                 replace(r, kept=RowState(before[r.row])) if r.row in unwritten else r for r in rows)
    demoted = tuple(Demotion(r, RowState(cells[r], h.why, h.names)) for m in writes
                    for r, h in (*m.demoted.planned.items(), *m.demoted.held.items()))
    with open(fp, "w", encoding="utf-8", newline="") as f:
        f.write(done.text)
    git(wt, "add", "--", fpath)
    return Written(rows, demoted, tuple(r for r in cells if cells[r] != before[r]), done.text)


def commit(wt, subject: str, out: Written, *flags: str) -> None:
    """The land commit of a write: `subject`, and a body naming each cell settle decided (Written.body) when any.

    tags: commit, land commit, subject, body, demoted, kept, settle, git, message, write
    """
    body = out.body()
    git(wt, "commit", "-q", *flags, "-m", subject, *(("-m", body) if body else ()))


def proven_ids(rows: tuple[RowLanding, ...]) -> list[str]:
    """List the ids of the landed rows whose state is proven.

    tags: proven, ids, rows, filter, status, landing, list, rows landed, collect, functions
    """
    return [r.row for r in rows if r.state.status == PROVEN]


def passes(cmd, code):
    """Exit 0 passes; a pytest command that collected no tests (exit 5) passes too.

    tags: pass, exit code, command, pytest, no tests collected, success, result, test runner, check, code 5, status
    """
    return code == 0 or (code == 5 and "pytest" in cmd)


def fill(template, quote=True, **values):
    """A command template with this skill's folders filled in: `{scripts}` is this scripts folder and `<skill>`
    the skill folder, wherever the skill is installed; every other {key} comes from values. The one expansion.
    `quote=False` fills one argv element (command): a path with a space stays bare.
    tags: fill, template, command, placeholders, values, sha, file, stem, format, substitute"""
    def path_text(path):
        path = path.replace("\\", "/")
        return f'"{path}"' if quote and " " in path else path
    out = template.replace("{scripts}", path_text(SCRIPTS_DIR)).replace("<skill>", path_text(SKILL_DIR))
    for key, val in values.items():
        out = out.replace("{%s}" % key, val)
    return out


def kill_tree(proc):
    """Kill a shell command and its children (cargo under cmd.exe), by PID.

    tags: kill, process tree, child processes, shell, terminate, pid, timeout, cargo, cmd, stop, abort
    """
    drivelock.kill_tree(proc)  # the one process-tree killer


RUN_HEAD = "$ "  # run's first output line names the command; run_body drops it before a reporter reads the run


def run_body(text):
    """A run's output without run's own `$ <command>` line: what the command printed (a script that printed nothing
    has no verdict, anchors.SCRIPT).
    tags: run, command, argv, process, output, exit code, timeout, subprocess, capture, body"""
    return text.split("\n", 1)[1] if text.startswith(RUN_HEAD) and "\n" in text else \
        "" if text.startswith(RUN_HEAD) else text


def run(cmd, cwd, out_path, timeout, level=priority.NORMAL, label=""):
    """Run one command in cwd (an anchors.Command as argv with shell=False, a [commands] string through the shell) at priority `level` (Windows); output goes to out_path. Returns (exit code,
    last output line). Inside the land's time budget (BUDGET) a command still running at its end is killed and
    LandTimeout raised. `label` (a test id) records the run's seconds for the land_timeout event.
    tags: run, command, shell, process, output, exit code, timeout, subprocess, log, tail"""
    end = BUDGET["end"]
    left = None if end is None else end - time.monotonic()
    if left is not None and left <= 0:
        raise LandTimeout(timeout_reason())
    wait = timeout if left is None else min(timeout, left)
    t0 = time.monotonic()
    shell = not isinstance(cmd, anchors.Command)  # a test command is argv (AT2); a [commands] gate string is the pin's
    if not shell and not cmd.argv:
        raise LandFail("empty test command: set [commands] acceptance")
    args = cmd if shell else [shutil.which(cmd.argv[0]) or cmd.argv[0], *cmd.argv[1:]]  # a .cmd shim needs its path
    with open(out_path, "wb") as out:
        out.write(f"{RUN_HEAD}{cmd}\n".encode())
        out.flush()
        proc = subprocess.Popen(args, cwd=cwd, shell=shell, stdout=out, stderr=subprocess.STDOUT,
                                **priority.popen_kwargs(level))
        try:
            code = proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            if label:
                BUDGET["times"].append((time.monotonic() - t0, label))
            if wait < timeout:
                raise LandTimeout(timeout_reason())
            return -1, f"timeout after {timeout}s"
    if label:
        BUDGET["times"].append((time.monotonic() - t0, label))
    with open(out_path, "rb") as f:
        text = f.read().decode("utf-8", "replace")
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    tail = lines[-1] if len(lines) > 1 else ""
    return code, (memcap.note(text, tail[:200]) if code else tail[:200])


ACCEPTANCE, ACCEPTANCE_BY, HEAVY_TESTS, HEAVY_RUNNER = anchors.TEMPLATE_KEYS  # the selector's keys: one tuple


def acceptance_template(commands):
    """The acceptance template of a [commands] table: the plain string, or with [commands.acceptance_by] or a
    heavy runner (load_commands) a dict {"default": str, "by": [(glob, str)], "heavy": {...} or None} that
    tmpl_for resolves per test file.

    tags: acceptance, command template, config, commands, acceptance by, heavy runner, glob, default, resolve, per test file, parse, settings, dict
    """
    by = anchors.conf_value({"commands": commands}, ACCEPTANCE_BY)
    by = [(str(g), str(t)) for g, t in by.items() if str(t).strip()] if isinstance(by, dict) else []
    default = str(anchors.conf_value({"commands": commands}, ACCEPTANCE) or "")
    heavy = commands.get(HEAVY_KEY)
    return {"default": default, "by": by, "heavy": heavy} if by or heavy else default


# ---- heavy tests: [harness] heavy_tests run through [harness] heavy_runner on another machine ----------------------

HEAVY_KEY = "_heavy"  # load_commands puts {"globs", "runner"} under this key of the commands table
# A runner that could not reach its host: ssh's own exit code, or git/ssh connection errors in its output.
UNREACHABLE = re.compile(r"Could not resolve hostname|ssh: connect to host|Connection (?:timed out|refused|reset|"
                         r"closed)|No route to host|Network is unreachable|Could not read from remote repository|"
                         r"kex_exchange_identification|Host key verification failed", re.I)


def load_commands(conf):
    """[commands] of overhaul.toml, plus the heavy runner from [harness] heavy_tests (globs on test files) and
    heavy_runner (a command template) when both are set.
    tags: commands, overhaul-toml, config, load, gates, acceptance, lint, test runner, read, settings"""
    commands = dict(conf.get("commands", {}))
    globs = anchors.conf_value(conf, HEAVY_TESTS) or []
    globs = [str(g) for g in ([globs] if isinstance(globs, str) else globs) if str(g).strip()]
    runner = str(anchors.conf_value(conf, HEAVY_RUNNER) or "").strip()
    if globs and runner:
        commands[HEAVY_KEY] = {"globs": globs, "runner": runner}
    if "test_runner" in commands:  # a project's runner, registered by setting (anchors.use_runner)
        try:
            anchors.use_runner(str(commands["test_runner"]))
        except ValueError as e:
            raise LandFail(str(e)) from None
    return commands


def heavy_of(template, node):
    """The heavy runner config when node's test file matches [harness] heavy_tests, else None.

    tags: heavy, runner, template, test file, glob, harness, heavy tests, match, node, config, select, lookup
    """
    heavy = template.get("heavy") if isinstance(template, dict) else None
    return heavy if heavy and under(anchors.test_file(node).replace("\\", "/"), heavy["globs"]) else None


def heavy_run(template, node, wt, out_path, timeout, rep):
    """Run one heavy test through the heavy runner: {sha} (wt's HEAD, the tree under test), {test}, {file},
    {stem}, {node} and {slot} (this land's target dir name, so concurrent lands use separate remote checkouts),
    passed through `rep.report`, the reporter of the test's own command, which reads its output (run_ids); argv split
    before filling, as every test command (command). A runner that cannot reach its host retries once, then the test runs locally. Returns (the command run, code, tail).
    tags: heavy, slow test, run alone, test ids, runner, argv, timeout, process, output, isolate"""
    heavy = heavy_of(template, node)
    file, name = anchors.split_item(node)
    sha = git(wt, "rev-parse", "HEAD").stdout.strip()
    slot = os.path.basename(os.environ.get("CARGO_TARGET_DIR", "") or "land") or "land"
    values = {"sha": sha, "test": name or file, "file": file, "stem": PurePosixPath(file).stem, "node": node, "slot": slot}
    cmd = anchors.Command([fill(x, quote=False, **values) for x in anchors.split_once(heavy["runner"])])  # argv (AT2)
    cmd = rep.report(cmd) if rep else cmd
    for k in (1, 2):
        code, tail = run(cmd, wt, out_path, timeout, ACCEPTANCE_PRIORITY, label=node)
        if not (code == 255 or (code not in (0, -1) and UNREACHABLE.search(read_out(out_path)))):
            return cmd, code, tail
        note = f"heavy runner unreachable (exit {code}, try {k}/2): {tail}"
        print(note, flush=True)
    local = acceptance_cmds(template, [node])[0][1]
    local = rep.report(local) if rep else local
    code, tail = run(local, wt, out_path, timeout, ACCEPTANCE_PRIORITY, label=node)
    print(f"heavy test {node} ran locally (exit {code})", flush=True)
    return local, code, tail


def tmpl_for(template, node):
    """The command template for one test id: the first acceptance_by glob matching its file, else the default.

    tags: command template, test id, acceptance by, glob, file match, default, select, resolve, fnmatch, runner, lookup, per test
    """
    if isinstance(template, str):
        return template
    file = anchors.test_file(node).replace("\\", "/")
    return next((t for g, t in template["by"] if fnmatch.fnmatchcase(file, g)), template["default"])


def extra_cmds(commands):
    """[(name, command)] of [commands.extra]: project gates run after the whole-tree commands.

    tags: extra, commands, project gates, whole tree, config, list, name, run after, custom checks, table, gates
    """
    extra = commands.get("extra")
    return [(f"extra.{k}", str(v)) for k, v in extra.items() if str(v).strip()] if isinstance(extra, dict) else []


def gate_cmds(commands, names=WHOLE_TREE):
    """[(name, command)] the whole-tree gate runs: the named commands that are set, then [commands.extra].

    tags: gate, commands, whole tree, names, config, extra, list, build, test, lint, run, set commands
    """
    return [(n, str(commands[n])) for n in names if isinstance(commands.get(n), str) and commands[n]] +         extra_cmds(commands)


tier_globs = affected.tier_globs  # the one [tiers] reader (drive reads it as land.tier_globs)
under = archmap.under  # the one path-pattern match (drive and plan_land read it as land.under)


def touched_modules(arch, touched):
    """The modules whose Paths hold at least one touched file.

    tags: modules, touched files, architecture, paths, changed, footprint, match, set, owner, diff, affected
    """
    return {m for m, pats in archmap.read(arch).declared_paths().items() if any(under(t, pats) for t in touched)}


def dependents(arch, mods):
    """mods plus every module that depends on one of them, directly or through others.

    tags: dependents, modules, dependency, transitive, architecture, depends on, closure, affected, graph, reverse deps, expand
    """
    return set(archmap.read(arch).dependents(mods))


def regate_rows(repo, old, new, fpath, apath, rows_now, fid):
    """What a land whose base moved from `old` to `new` must rerun on the re-merged tree: (row ids, newly proven
    row ids, modules) or None for every proven row. The rows are those newly proven between old and new, every
    proven row of a module the newly landed changes touch or of a module depending on one (ARCHITECTURE.md
    `Depends on:`), and every row whose module ARCHITECTURE.md does not list. A newly landed file outside every
    module's Paths (a lock file, a test, overhaul.toml), other than spec/*.md, means every row.

    tags: regate, rows, rerun, main moved, merge, footprint, modules, proven, depends on, newly proven, base change, every row, affected tests
    """
    files = [f for f in git(repo, "diff", "--name-only", old, new).stdout.splitlines() if f and f != fpath]
    old_rows = parse_functions(git(repo, "show", f"{old}:{fpath}", check=False).stdout)
    proven = {r for r, row in rows_now.items() if row["status"] == "proven" and r != fid}
    newly = {r for r in proven if old_rows.get(r, {}).get("status") != "proven"}
    arch = git(repo, "show", f"{new}:{apath}", check=False).stdout
    paths = archmap.read(arch).declared_paths()
    hit = set()
    for f in files:
        mods = {m for m, pats in paths.items() if under(f, pats)}
        if not mods and not (f.startswith("spec/") and f.endswith(".md")):
            return None
        hit |= mods
    return newly | footprint_rows(arch, rows_now, hit, fid), newly, hit


def footprint_rows(arch, rows, mods, fid=""):
    """The proven rows (fid aside) a change to modules `mods` can break: rows of those modules or of a module
    depending on one (ARCHITECTURE.md `Depends on:`), and every row whose module it does not list. regate_rows and
    drive.py pick a footprint this way.

    tags: footprint, proven rows, modules, depends on, affected, change, architecture, unlisted, select, rows, rerun, blast radius
    """
    listed, affected = archmap.read(arch).modules, dependents(arch, mods)
    return {r for r, row in rows.items() if row["status"] == "proven" and r != fid
            and (row.get("module", "") in affected or row.get("module", "") not in listed)}


PLACEHOLDERS = ("{test}", "{file}", "{node}", "{stem}")


def command(template, nodes) -> anchors.Command:
    """The one command for nodes of one test target: the runner string split once (anchors.split_once), then each
    element filled; a `{node}` or `{test}` element becomes one element per id (`-k {test}`: one `a or b` element), so
    an id is never shell text. {file} and {stem} come from the first node; a template with no placeholder gets the
    ids appended.
    tags: test-command, argv, batch, fill, template, placeholder, test-id, shell-free, runner, build"""
    file, nodes = anchors.test_file(nodes[0]), list(nodes)
    names = [anchors.split_item(n)[1] or n for n in nodes]
    parts = anchors.split_once(template)
    if not any(p in template for p in PLACEHOLDERS):
        return anchors.Command([fill(x, quote=False) for x in parts] + nodes)
    values = {"file": file, "stem": PurePosixPath(file).stem, "node": " ".join(nodes), "test": " ".join(names)}
    out = []
    for i, part in enumerate(parts):
        if part == "{node}":
            out += nodes
        elif part == "{test}":
            out += [" or ".join(names)] if i and parts[i - 1] == "-k" else names
        else:
            out.append(fill(part, quote=False, **values))
    return anchors.Command(out)


def acceptance_cmds(template, nodes):
    """[(node, command)], one per test id; template is a string or an acceptance_template dict.
    tags: acceptance, commands, test ids, batch, template, argv, run, file, nodes, plan"""
    return [(node, command(tmpl_for(template, node), [node])) for node in nodes]


# ---- batched runs: one command per test target, failures mapped back to test ids -------------------------------------

CARGO_TEST = anchors.LIBTEST.used_by  # the runners' one home: anchors.REPORTERS
PYTEST = anchors.PYTEST.used_by
BATCH_MAX = 6000  # characters per batched command line (cmd.exe stops at 8191)
LIBTEST_FAIL = re.compile(r"^(?:---- (\S+) stdout ----|test (\S+) \.\.\. FAILED)", re.M)
LIBTEST_LIST = re.compile(r"^failures:\r?\n((?:    \S+\r?\n?)+)", re.M)
PYTEST_FAIL = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)
SUMMARY = re.compile(r"^test result: |\b\d+ (?:passed|failed|errors?)\b.* in [\d.]+s", re.M)


def batchable(template):
    """Whether one command can run several tests of a target: cargo test with {test} (libtest takes several exact
    filters) or pytest with {test} or {node}. Any other runner keeps one command per test id.

    tags: batch, tests, command, template, cargo test, pytest, filters, one command, runner, node, check, group
    """
    if CARGO_TEST.search(template):
        return "{test}" in template and "{node}" not in template
    return bool(PYTEST.search(template)) and ("{test}" in template or "{node}" in template)


def _joined(template, nodes):
    """The one command for nodes of one target: {file} and {stem} from the first, the test names joined."""
    return command(template, nodes)


def batch_cmds(template, nodes):
    """[(nodes, command)]: the nodes of one test target (the same command but for the test names) share one
    command, split only to keep a command line under BATCH_MAX. A lone node gets exactly its per-id command.

    tags: batch, commands, nodes, tests, group, target, command line limit, split, template, dedupe, cargo, pytest, run once
    """
    nodes = list(dict.fromkeys(nodes))
    if not isinstance(template, str):  # acceptance_by: each template batches its own nodes
        per = {}
        for node in nodes:
            per.setdefault(tmpl_for(template, node), []).append(node)
        return [x for t, group in per.items() for x in batch_cmds(t, group)]
    if not batchable(template) or len(nodes) < 2:
        return [([n], c) for n, c in acceptance_cmds(template, nodes)]
    groups = {}
    for node in nodes:
        file = anchors.test_file(node)
        groups.setdefault(fill(template, file=file, stem=PurePosixPath(file).stem), []).append(node)
    chunks = []
    for group in groups.values():
        chunk = []
        for node in group:
            if chunk and len(_joined(template, chunk + [node])) > BATCH_MAX:
                chunks.append(chunk)
                chunk = []
            chunk.append(node)
        chunks.append(chunk)
    return [(c, acceptance_cmds(template, c)[0][1] if len(c) == 1 else _joined(template, c)) for c in chunks]


def failed_names(output):
    """Test names a libtest or pytest run reports as failed.

    tags: failed tests, names, parse, output, libtest, pytest, regex, failures, extract, cargo, test report, list
    """
    names = {a or b for a, b in LIBTEST_FAIL.findall(output)}
    for block in LIBTEST_LIST.findall(output):
        names.update(x.strip() for x in block.splitlines() if x.strip())
    names.update(PYTEST_FAIL.findall(output))
    return names


def _hit(node, names):
    """Whether a failed test name belongs to node (file::test): a libtest name may carry a module path, a pytest
    node id a path and parameters, and a pytest -k name matches as a substring."""
    file, name = anchors.split_item(node)
    name = name or file
    for got in names:
        last = got.split("::")[-1].split("[")[0]
        if got in (node, name) or got.endswith("::" + name) or last == name or (".py::" in got and name in last):
            return True
    return False


def run_ids(template, ids, wt, out_path, timeout, runner=None, sweep=False,
            stub_of: anchors.StubOf | None = None) -> dict[str, anchors.IdResult]:
    """{id: IdResult}, the one runner of test ids (the fix-9 ruling, ownership 17): batched by test target
    (batch_cmds), each command passed through its runner's reporter (anchors.REPORTERS) and read by
    anchors.id_results; an id NONE in a batch of several reruns alone once, and every id of a crashed batch
    (anchors.crashed) reruns alone, so only the ids that fail alone FAIL (N44). Each IdResult keeps its deciding
    run (anchors.IdRun: exit code, tail, alone). A runner no reporter knows gives NONE
    NO_REPORT, never an exit-code guess. Heavy ids ([harness] heavy_tests) run one by one through heavy_run in a
    thread beside the local batches, read by their own command's reporter; their output goes to <out_path>-heavy.out
    and is copied to out_path when the first id not passing is heavy. A run naming no cargo test target raises
    MissingTarget. An id this host compiles out raises NoVerdict before anything runs; a `sweep` prints it and leaves
    it out of the result. `runner(cmd) -> (code, tail, output)` runs every id's own command where the caller runs
    them (drive's footprint, plan_validate --run: no heavy runner, as before); by default land's run in wt. `stub_of`
    goes to every id_results call after MissingTarget (PB16): a StubRed id is NONE STUB_RED, decided, never rerun.
    tags: run, test ids, runner, batch, reporter, outcome, verdict, heavy, acceptance, timeout"""
    ids = list(dict.fromkeys(ids))
    if off := gated(wt, ids):
        if not sweep:
            raise NoVerdict(no_verdict(off))
        print(f"{no_verdict(off)}; left out of this sweep", flush=True)
        ids = [i for i in ids if i not in off]
    heavy = [] if runner else [i for i in ids if heavy_of(template, i)]
    local = [i for i in ids if i not in heavy]

    def execute(cmd, label):
        if runner:
            return runner(cmd)
        code, tail = run(cmd, wt, out_path, timeout, ACCEPTANCE_PRIORITY, label=label)
        return code, tail, run_body(read_out(out_path))

    def one(group, cmd):
        """({id: IdResult}, whether the run crashed) for one command over group."""
        rep = anchors.reporter_for(cmd)
        label = group[0] if len(group) == 1 else f"{anchors.test_file(group[0])} ({len(group)} tests)"
        code, tail, output = execute(rep.report(cmd) if rep else cmd, label)
        if why := missing_target(cmd, output):  # named by the command the plan wrote
            raise MissingTarget(why)
        ran = anchors.IdRun(code, tail, len(group) == 1)
        return anchors.id_results(rep, output, code, group, ran, stub_of), anchors.crashed(rep, output, code)
    res, errors, heavy_out = {}, [], os.path.splitext(out_path)[0] + "-heavy.out"

    def remote():
        try:
            for i in heavy:
                rep = anchors.reporter_for(acceptance_cmds(template, [i])[0][1])
                cmd, code, tail = heavy_run(template, i, wt, heavy_out, timeout, rep)
                output = run_body(read_out(heavy_out))
                if why := missing_target(cmd, output):
                    raise MissingTarget(why)
                res.update(anchors.id_results(rep, output, code, [i], anchors.IdRun(code, tail, True), stub_of))
        except BaseException as e:  # noqa: BLE001 - re-raised on the calling thread
            errors.append(e)
    thread = threading.Thread(target=remote, daemon=True) if heavy else None
    if thread:
        thread.start()
    try:
        for group, cmd in batch_cmds(template, local):
            got, crash = one(group, cmd)
            if len(group) > 1:
                again = [i for i in group if crash or got[i].outcome is anchors.IdOutcome.NONE
                         and got[i].why is not anchors.IdWhy.STUB_RED]
                for node, alone in acceptance_cmds(template, again):
                    got.update(one([node], alone)[0])
            res.update(got)
    finally:
        if thread:
            thread.join()
    if errors:
        raise errors[0]
    bad = [i for i in ids if res[i].outcome is not anchors.IdOutcome.PASS]
    if bad and bad[0] in heavy:
        shutil.copyfile(heavy_out, out_path)
    return {i: res[i] for i in ids}


def id_verdict(result: anchors.IdResult) -> str:
    """How a reason names an id's result: `passes`, `fails` or `has no verdict (<why>)`.

    tags: test id, result, passes, fails, no verdict, message, outcome, format, reason, text, word
    """
    return {anchors.IdOutcome.PASS: "passes", anchors.IdOutcome.FAIL: "fails"}.get(
        result.outcome, f"has no verdict ({result.why})")


def read_out(path):
    """Read a command's output file as text, or an empty string if missing.

    tags: read, output, file, bytes, utf-8, decode, replace, missing file, empty, log, text, io
    """
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


# ---- the land -------------------------------------------------------------------------------------------------------

def prepare_worktree(repo, wt):
    """Create or reset the land worktree at a clean state.

    tags: worktree, prepare, reset, hard, merge abort, clean, git, checkout, create, land, directory, toplevel, reuse
    """
    if os.path.isdir(wt):
        top = git(wt, "rev-parse", "--show-toplevel", check=False).stdout.strip()
        if top and os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(wt)):
            git(wt, "merge", "--abort", check=False)
            git(wt, "reset", "-q", "--hard")
            git(wt, "clean", "-ffdq")
            return
        shutil.rmtree(wt, ignore_errors=True)
    git(repo, "worktree", "prune")
    os.makedirs(os.path.dirname(wt), exist_ok=True)
    git(repo, "worktree", "add", "-q", "--detach", wt, "HEAD")


DIRTY_MAIN = "uncommitted changes to tracked files in the main checkout"


def dirty_tracked(wt):
    """Tracked files with uncommitted changes in a worktree (untracked files do not count).

    tags: dirty, tracked, uncommitted, changes, git status, porcelain, worktree, files, list, modified, untracked ignored
    """
    out = git(wt, "status", "--porcelain", "--untracked-files=no", check=False).stdout
    return [ln[3:].strip() for ln in out.splitlines() if ln.strip()]


def checked_out_at(repo, branch):
    """Path of the worktree that has `branch` checked out, else None.

    tags: branch, worktree, checked out, path, git, porcelain, lookup, find, list, where, location
    """
    path = None
    for line in git(repo, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def advance(repo, branch, new, old):
    """Fast-forward `branch` from old to new; the worktree holding it (if any) moves with it.

    tags: fast-forward, branch, move, update ref, git, worktree, old new sha, race, merge, land, push, guard
    """
    if git(repo, "rev-parse", f"refs/heads/{branch}").stdout.strip() != old:
        raise LandFail(f"{branch} moved during land")
    wt = checked_out_at(repo, branch)
    env = {**os.environ, LAND_WRITE: new}  # this git call only: the guard's `land` writer is this sha, no import's env
    if wt:
        dirty = dirty_tracked(wt)
        if dirty:
            raise LandFail(f"{DIRTY_MAIN} {wt}: {', '.join(dirty[:5])}")
        git(wt, "merge", "--ff-only", "-q", new, env=env)
    else:
        git(repo, "update-ref", f"refs/heads/{branch}", new, old, env=env)


def land(repo, fid, main, timeout):
    """The whole land under the caller's lock: gate, then commit and fast-forward.

    tags: land, gate, commit, fast-forward, merge, main, function, branch, tests, whole land, lock, pipeline, deliver
    """
    return commit_land(repo, gate_branch(repo, fid, main, timeout), main, timeout)


def gate_branch(repo, fid, main, timeout, stack=(), own=False):
    """Steps 1 to 5 on main as it is now; returns the context commit_land needs. With `stack` (functions whose lands
    are in flight, footprints disjoint from this one) the gate runs on main + their branches + this branch, so this
    land can commit right after theirs without a second gate. Runs without the lock when stacked or `own` (a
    parallel land: its own worktree and output file, gated on main alone).

    tags: gate, branch, merge, main, checks, tests, stack, parallel, worktree, judge, red before, acceptance, steps, context, land
    """
    ovh = os.path.join(repo, ".overhaul")
    own = own or bool(stack)
    out_path = os.path.join(ovh, f"land-{fid}.out" if own else "land.out")
    wt = os.path.join(ovh, "wt", f"land-{fid}" if own else "land")
    branch = f"fn/{fid}"

    main_sha = git(repo, "rev-parse", "--verify", f"refs/heads/{main}^{{commit}}").stdout.strip()
    fn = git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}", check=False)
    if fn.returncode != 0:
        raise LandFail(f"no branch {branch}")
    fn_sha = fn.stdout.strip()
    pid = patch_of(repo, main, fn_sha)  # every check of this land names its change (T5 joins on it)

    toml_src = git(repo, "show", f"{main_sha}:overhaul.toml", check=False)
    if toml_src.returncode != 0:
        raise LandFail(f"overhaul.toml not on {main}")
    try:
        conf = tomllib.loads(toml_src.stdout)
    except tomllib.TOMLDecodeError as e:
        raise LandFail(f"overhaul.toml unreadable: {e}")
    commands = load_commands(conf)
    fpath = conf.get("paths", {}).get("functions", "spec/FUNCTIONS.md")
    if not commands.get("acceptance"):
        raise LandFail("overhaul.toml has no [commands] acceptance")

    ftext = git(repo, "show", f"{main_sha}:{fpath}", check=False)
    if ftext.returncode != 0:
        raise LandFail(f"{fpath} not on {main}")
    rows = parse_functions(ftext.stdout)
    if fid not in rows:
        raise LandFail(f"unknown function {fid} in {fpath}")
    if rows[fid]["status"] == "proven":
        raise LandFail(f"function {fid} already proven")
    if not rows[fid]["acceptance"]:
        raise LandFail(f"no acceptance for {fid} in {fpath}")
    acc = acceptance_template(commands)
    mine = acceptance_cmds(acc, rows[fid]["acceptance"])

    touched = git(repo, "diff", "--name-only", f"{main_sha}...{fn_sha}").stdout.splitlines()
    with check_step(repo, fid, "judge", fn_sha, pid):
        bar = judge_gate(repo, main_sha, fn_sha, branch, fpath, rows, touched, fid, arch_path(conf))
    held = held_rows(rows) - {fid}
    if dup := semantic_dup(repo, conf, main_sha, fn_sha, touched):
        raise LandFail(dup)

    prepare_worktree(repo, wt)

    # RED BEFORE, on main's tree: only an id reported FAIL is red (a NONE is not)
    git(wt, "checkout", "-q", "--detach", main_sha)
    with check_step(repo, fid, "red_before", fn_sha, pid):
        before = run_ids(acc, rows[fid]["acceptance"], wt, out_path, timeout)
        if not any(r.outcome is anchors.IdOutcome.FAIL for r in before.values()):
            raise LandFail(GREEN_BEFORE, rule="red-before", inputs=tuple(rows[fid]["acceptance"]))

    # Merge main into the branch
    git(wt, "checkout", "-q", "--detach", fn_sha)
    merged = git(wt, "merge", "-q", "--no-edit", "-m", f"land {fid}: merge {main} into {branch}", main_sha, check=False)
    if merged.returncode != 0:
        git(wt, "merge", "--abort", check=False)
        raise LandFail(f"merge conflict merging {main} into {branch}")
    plain = git(wt, "rev-parse", "HEAD").stdout.strip()
    stacked = [s for s in stack if s in rows and rows[s]["status"] != "proven"]
    for sid in stacked:
        got = git(wt, "merge", "-q", "--no-edit", "-m", f"land {fid}: stack fn/{sid}", f"refs/heads/fn/{sid}",
                  check=False)
        if got.returncode != 0:  # overlaps after all: land unstacked, commit_land regates on the new main
            git(wt, "merge", "--abort", check=False)
            git(wt, "checkout", "-q", "--detach", plain)
            stacked = []
            break
    ctx = dict(repo=repo, fid=fid, wt=wt, out_path=out_path, branch=branch, main_sha=main_sha, fn_sha=fn_sha, pid=pid,
               commands=commands, fpath=fpath, apath=arch_path(conf), rows=rows, mine=mine, stacked=stacked,
               touched=touched, bar=bar, held=held,
               tiers=tier_globs(conf), near=footprint_modules(repo, main_sha, conf, touched))
    gate_tree(ctx, rows, stacked, timeout)
    ctx["gated"] = git(wt, "rev-parse", "HEAD").stdout.strip()
    return ctx


def gate_tree(ctx, rows, extra, timeout, only=None, near_add=()):
    """Steps 4 and 5 on the tree checked out in ctx's worktree: whole-tree commands, this function's acceptance,
    then every proven row (and every stacked row in `extra`) still passes. With `only` (a re-gate after main
    moved) just those proven rows rerun, with `near_add` modules added to the [tiers] footprint.

    tags: gate, tree, whole tree, commands, acceptance, proven rows, regate, rerun, tiers, stacked, tests, worktree, regression, verify
    """
    wt, out_path, commands, fid = ctx["wt"], ctx["out_path"], ctx["commands"], ctx["fid"]
    base = ctx.get("main_now") or ctx["main_sha"]  # main_now: the main a regate merged
    repo, sha, pid = ctx["repo"], ctx["fn_sha"], ctx["pid"]
    with check_step(repo, fid, "stub", sha, pid):
        stub_gate(repo, wt, base, rows, [fid], ctx["touched"])
    with check_step(repo, fid, "gate", sha, pid):
        for name, cmd in gate_cmds(commands):
            cmd = fill(cmd)
            code, tail = run(cmd, wt, out_path, timeout)
            if not passes(cmd, code):
                reason = f"{name} failed (exit {code}) on merged tree: {tail}"
                if name == "test":
                    flake = unit_flake(ctx, cmd, read_out(out_path), timeout)
                    if flake:
                        raise LandFail(f"{flake}; on the merged tree: {reason}", rule=name, inputs=(cmd,))
                raise LandFail(reason, rule=name, inputs=(cmd,))

    # GREEN AFTER by id over the own row's and every held row's whole proof set, then no regression of proven rows
    acc = acceptance_template(commands)
    with check_step(repo, fid, "own_proof", sha, pid):
        proof, results = run_proofs(repo, wt, rows, [fid, *sorted(ctx["held"] & rows.keys())], commands, out_path,
                                    timeout)
        refuse_red(proof, results, fid)
    ctx["proof"], ctx["results"] = proof, results
    keep = [rid for rid, row in rows.items() if (row["status"] == "proven" or rid in extra) and rid != fid
            and (only is None or rid in only or rid in extra)]
    near = (set(ctx.get("near", ())) | {rows[fid].get("module", "")} | {rows[r].get("module", "") for r in extra}
            | set(near_add))
    with check_step(repo, fid, "affected", sha, pid):
        _affected(ctx, rows, keep, near, extra, timeout, acc)


def _affected(ctx, rows, keep, near, extra, timeout, acc):
    """No regression of the proven (and stacked) rows `keep` whose footprint the change touches: gate_tree's last step."""
    wt, out_path, commands, fid = ctx["wt"], ctx["out_path"], ctx["commands"], ctx["fid"]
    hit = regression(rows, keep, commands, wt, out_path, timeout, ctx.get("tiers", ()), near, extra)
    if hit:
        rid, node, reason = hit
        row = rows[rid]
        if row.get("module") != rows[fid].get("module"):
            flake = flake_on_main(ctx, node, anchors.test_file(node), row.get("module", ""),
                                  acceptance_cmds(acc, [node])[0][1], timeout, acc)
            if flake:
                raise LandFail(f"{flake}; on the merged tree: {reason}", rule="regression", inputs=(f"{rid}: {node}",))
        raise LandFail(reason, rule="regression", inputs=(f"{rid}: {node}",))


def footprint_modules(repo, main_sha, conf, touched):
    """The modules whose ARCHITECTURE.md Paths hold a file the branch changes (empty without [tiers]).

    tags: footprint, modules, branch, changed files, architecture, paths, tiers, git show, touched, set, owner
    """
    if not tier_globs(conf):
        return set()
    apath = conf.get("paths", {}).get("architecture", "spec/ARCHITECTURE.md")
    arch = git(repo, "show", f"{main_sha}:{apath}", check=False).stdout
    return touched_modules(arch, touched)


def arch_path(conf):
    """Return the architecture file's path from the config, with a default.

    tags: architecture, path, config, default, spec, file, setting, lookup, paths, location
    """
    return conf.get("paths", {}).get("architecture", "spec/ARCHITECTURE.md")


def semantic_dup(repo, conf, main_sha, fn_sha, touched):
    """The semantic duplicate gate (index_api) on what the branch adds against main's tree, or ''. [harness]
    dup_semantic_min (0 turns it off) is the threshold.

    tags: duplicate, semantic, gate, index, similarity, threshold, branch, added code, main tree, config, refuse, near duplicate, check
    """
    thr = float(conf.get("harness", {}).get("dup_semantic_min", index_api.DUP_SEMANTIC_MIN))
    if thr <= 0:
        return ""
    mods = archmap.read(git(repo, "show", f"{main_sha}:{arch_path(conf)}", check=False).stdout).declared_paths()
    return index_api.semantic_problem(repo, main_sha, fn_sha, touched, mods, thr)


def stage_index(wt, apath):
    """Regenerate the capability INDEX files on the merged tree in wt and stage them (S28: generated, never edited
    by hand). True when they changed.

    tags: index, regenerate, capability, stage, git add, merged tree, generated, files, changed, worktree, architecture, never by hand
    """
    arch = os.path.join(wt, apath)
    if not os.path.isfile(arch):
        return False
    with open(arch, encoding="utf-8") as f:
        index_api.regen_and_stage(wt, archmap.read(f.read()).declared_paths())
    return git(wt, "diff", "--cached", "--quiet", "--", index_api.INDEX_DIR, index_api.SUMMARY,
               check=False).returncode != 0


def commit_index(wt, apath, msg):
    """stage_index, then commit the INDEX files alone when they changed: a polish land, and plan_land.py on a plan
    branch. True when it committed.

    tags: index, commit, regenerate, stage, generated files, polish, plan branch, git commit, alone, summary, changed, worktree
    """
    if not stage_index(wt, apath):
        return False
    git(wt, "commit", "-q", "-m", msg, "--", index_api.INDEX_DIR, index_api.SUMMARY)
    return True


def regression(rows, ids, commands, wt, out_path, timeout, tiers=(), near=None, extra=()):
    """(row id, node, reason) of the first of `ids` whose acceptance fails in wt, or None; tests run batched by target. With `near` (a module set), a test whose file matches a
    [tiers] glob runs only when its row is in `extra` or its module is in `near`.

    tags: regression, acceptance, rows, run, batched, tiers, near, failing row, first failure, test target, node, proven, check, wt
    """
    owner = {}
    for rid in ids:
        for node in rows[rid]["acceptance"]:
            if (near is not None and rid not in extra and rows[rid].get("module", "") not in near
                    and under(anchors.test_file(node), tiers)):
                continue
            owner.setdefault(node, rid)
    if not owner:
        return None
    template = acceptance_template(commands)
    res = run_ids(template, list(owner), wt, out_path, timeout, sweep=True)
    bad = [(n, r) for n, r in res.items() if r.outcome is not anchors.IdOutcome.PASS]  # anything but PASS refuses
    bad = tier_recovered(bad, template, tiers, owner, wt, out_path, timeout)
    if not bad:
        return None
    node, result = bad[0]  # run_ids sets every result's run: the exit code and tail of the id's own run (N44)
    return owner[node], node, (f"regression: proven {owner[node]} {node} {id_verdict(result)} "
                               f"(exit {result.run.code}): {result.run.tail}")


TIER_RERUNS = 2  # a failed [tiers] test (a timing bench) reruns alone this many more times before it counts
ACCEPTANCE_PRIORITY = priority.ABOVE_NORMAL  # land's acceptance runs: ahead of the BELOW_NORMAL builders


def tier_recovered(bad, template, tiers, owner, wt, out_path, timeout):
    """bad [(id, IdResult)] without the [tiers] tests that pass by id when rerun alone (a timing bench starved by 16
    builders): each reruns by itself through run_ids, serially after the batch, up to TIER_RERUNS times; a PASS drops
    it and prints `tier rerun passed`. Reruns write <out_path>-tier.out, so land.out keeps the batch's output.

    tags: tier, rerun, flaky, timing, bench, retry, serial, pass by id, recover, starved, output file, tests, drop failure
    """
    keep, rerun_out = [], os.path.splitext(out_path)[0] + "-tier.out"
    for node, result in bad:
        if not under(anchors.test_file(node), tiers):
            keep.append((node, result))
            continue
        for k in range(1, TIER_RERUNS + 1):
            got = run_ids(template, [node], wt, rerun_out, timeout)[node]
            if got.outcome is anchors.IdOutcome.PASS:
                note = (f"tier rerun passed: proven {owner.get(node, '?')} {node} {id_verdict(result)} in the "
                        f"batch, passed alone on rerun {k}/{TIER_RERUNS} (output {rerun_out})")
                with open(out_path, "a", encoding="utf-8") as f:
                    f.write(note + "\n")
                print(note, flush=True)
                break
            result = got
        else:
            keep.append((node, result))
    return keep


# ---- main flakes: a test outside the function's footprint that fails on clean main too ------------------------------

MAIN_FLAKE = "main flake:"
FLAKE_RUNS = 3
RUNNING = re.compile(r"^\s*Running (?:unittests )?(\S+) \((?:.*[\\/])?([A-Za-z0-9_]+)-[0-9a-f]+(?:\.exe)?\)", re.M)


def flake_on_main(ctx, test, path, module, cmd, timeout, template=None):
    """A test that failed on the merged tree outside the function's footprint reruns alone on clean main up to
    FLAKE_RUNS times. If it fails there too the branch did not cause it: returns the `main flake:` reason drive.py
    routes to the owning module; else ''.

    tags: flaky, flake, main, rerun, clean main, outside footprint, test, not caused, route, module, failure, retry, reason
    """
    if not test or (path and path in ctx.get("touched", ())):
        return ""
    wt, main = ctx["wt"], ctx.get("main_now") or ctx["main_sha"]
    out = os.path.join(os.path.dirname(ctx["out_path"]), f"land-{ctx['fid']}-flake.out")
    if git(wt, "checkout", "-q", "--detach", main, check=False).returncode != 0:
        return ""
    for k in range(1, FLAKE_RUNS + 1):
        if template is not None:  # an acceptance id: red on main unless it passes by id (run_ids)
            red = run_ids(template, [test], wt, out, timeout)[test].outcome is not anchors.IdOutcome.PASS
        else:  # a unit-test command: a whole-tree run, read by its exit code
            red = run(cmd, wt, out, timeout, ACCEPTANCE_PRIORITY)[0] != 0
        if red:
            return (f"{MAIN_FLAKE} test={test} path={path or '?'} module={module or '?'} fails on clean main "
                    f"{main[:12]} too (run {k}/{FLAKE_RUNS}, output {out})")
    return ""


def unit_test_cmd(cmd, name):
    """The whole-tree test command narrowed to one failed test, when the runner allows it.

    tags: unit test, command, narrow, one test, exact, cargo, pytest, runner, failed test, filter, rerun, name
    """
    if CARGO_TEST.search(cmd):
        return f"{cmd} {'' if ' -- ' in cmd else '-- '}--exact {name}"
    m = PYTEST.search(cmd)
    return f"{cmd[:m.end()]} -q {name}" if m and "::" in name else cmd


def crate_dir(wt, crate):
    """The package directory (relative, posix) whose Cargo.toml names `crate` (- and _ alike), or ''.

    tags: crate, cargo, directory, package, Cargo.toml, name, hyphen underscore, find, walk, worktree, relative path, posix
    """
    want = crate.replace("-", "_")
    for root, dirs, files in os.walk(wt):
        dirs[:] = [d for d in dirs if d not in ("target", ".git", ".overhaul", "node_modules")]
        if "Cargo.toml" in files:
            try:
                with open(os.path.join(root, "Cargo.toml"), "rb") as f:
                    pkg = tomllib.load(f).get("package", {})
            except (OSError, tomllib.TOMLDecodeError):
                continue
            if str(pkg.get("name", "")).replace("-", "_") == want:
                rel = os.path.relpath(root, wt).replace("\\", "/")
                return "" if rel == "." else rel
    return ""


def unit_test_path(wt, name, output):
    """Best guess at the source file of a failed unit test: a pytest node id's file, or for libtest the module file
    of `name` inside the crate whose `Running` line precedes its failure.

    tags: unit test, source file, path, failed test, guess, pytest node, libtest, crate, running line, output, locate, module file
    """
    if "::" in name and anchors.test_file(name).endswith(".py"):
        return anchors.test_file(name)
    at = output.find(f"---- {name} stdout ----")
    runs = [m for m in RUNNING.finditer(output) if at < 0 or m.start() < at]
    if not runs:
        return ""
    src, crate = runs[-1].group(1).replace("\\", "/"), runs[-1].group(2)
    pkg = crate_dir(wt, crate)
    base = f"{pkg}/" if pkg else ""
    parts = [p for p in name.split("::")[:-1] if p != "tests"]
    for cand in ([f"src/{'/'.join(parts)}.rs", f"src/{'/'.join(parts)}/mod.rs"] if parts else []):
        if os.path.isfile(os.path.join(wt, base + cand)):
            return base + cand
    return base + src


def unit_flake(ctx, cmd, output, timeout):
    """The whole-tree test command failed: route its first failed test through flake_on_main.

    tags: flake, unit test, failed, whole tree, command, route, first failure, output, rerun, main, names, check
    """
    names = sorted(failed_names(output))
    if not names:
        return ""
    name = names[0]
    path = unit_test_path(ctx["wt"], name, output)
    return flake_on_main(ctx, name, path, "", unit_test_cmd(cmd, name), timeout)


def commit_land(repo, ctx, main, timeout):
    """Step 6 under the lock. When main has not moved and nothing was stacked, the gated tree lands as is. When
    main moved, main is merged in: if every stacked function landed and nothing else did, the tree equals the gated
    one (FUNCTIONS.md aside) and no gate reruns; otherwise the branch is merged with main afresh and gated again.
    main only fast-forwards, and only to a tree the gate passed.

    tags: commit, land, merge, main moved, fast-forward, lock, gate, regate, stacked, proven, step six, tree, finalize, advance
    """
    wt, fpath, fid, branch = ctx["wt"], ctx["fpath"], ctx["fid"], ctx["branch"]
    cur = git(repo, "rev-parse", "--verify", f"refs/heads/{main}^{{commit}}").stdout.strip()
    if cur != ctx["main_sha"] or ctx["stacked"]:
        now = parse_functions(git(repo, "show", f"{cur}:{fpath}").stdout)
        if now.get(fid, {}).get("status") == PROVEN:
            raise LandFail(f"function {fid} already proven")
        ok = stack_ok(ctx["rows"], now, ctx["stacked"])
        git(wt, "checkout", "-q", "--detach", ctx["gated"] if ok else ctx["fn_sha"])
        merged = git(wt, "merge", "-q", "--no-edit", "-m", f"land {fid}: merge {main} into {branch}", cur,
                     check=False)
        if merged.returncode != 0:
            git(wt, "merge", "--abort", check=False)
            raise LandFail(f"merge conflict merging {main} into {branch}")
        same = ok and git(wt, "diff", "--quiet", ctx["gated"], "HEAD", "--", ".", f":(exclude){fpath}",
                                f":(exclude){index_api.INDEX_DIR}", f":(exclude){index_api.SUMMARY}",
                                check=False).returncode == 0
        ctx["regated"] = not same
        if not same:  # main moved by something the gate did not see: judge and gate the real tree, under the lock
            ctx["main_now"] = cur
            ctx["bar"] = judge_gate(repo, cur, ctx["fn_sha"], branch, fpath, now, ctx["touched"], fid, ctx["apath"])
            ctx["held"] = held_rows(now) - {fid}
            regate(repo, ctx, cur, now, timeout)
        ctx["main_sha"] = cur

    # The land commit: the outcome's proven cells (none for a held row), then main and the branch fast-forward to it
    main_sha, fn_sha = ctx["main_sha"], ctx["fn_sha"]
    out = write_proven(wt, fpath, landed_rows([fid, *sorted(r for r in ctx["proof"] if r != fid)], ctx["proof"],
                                              ctx["bar"], ctx["results"]))
    stage_index(wt, ctx.get("apath", "spec/ARCHITECTURE.md"))
    commit(wt, landing_subject(fid, out.rows), out, "--allow-empty")
    new = git(wt, "rev-parse", "HEAD").stdout.strip()
    outcome = outcome_at(new, out.text, out.rows, out.demoted)
    advance(repo, main, new, main_sha)
    try:
        advance(repo, branch, new, fn_sha)
    except LandFail as e:  # main has landed; a busy builder worktree keeps its branch where it is
        tracelog.emit_why(trace_path(repo), tracelog.Kind.DEFER, *refusal_of(e, branch, new), fid, "branch_kept", str(e),
                          step="advance_branch", sha=new)
    return outcome


def stack_ok(before: dict, after: dict, stacked) -> bool:
    """The gated stacked tree stands (no second gate) only when every stacked row landed `proven` and nothing else
    did: a held lower (its cell stays planned) makes it false, so the upper regates on the new main (judge4 P2-2).

    tags: stack, stacked, landed, proven, rows, held, compare, before after, gate, regate, valid, decision, check
    """
    newly = {r for r, row in after.items() if row["status"] == PROVEN} - \
        {r for r, row in before.items() if row["status"] == PROVEN}
    return bool(stacked) and newly == set(stacked)


def regate(repo, ctx, cur, now, timeout):
    """The re-merged tree's gate after main moved to `cur`: the whole-tree commands and this function's acceptance,
    then only the proven rows the newly landed footprints can affect (regate_rows), else every one; ctx["regate"] says which.

    tags: regate, gate, merge, main moved, rerun, footprint, whole tree, acceptance, proven rows, base, config, affected
    """
    gated_base = ctx["main_sha"]
    conf_src = git(repo, "show", f"{cur}:overhaul.toml", check=False).stdout
    try:
        conf = tomllib.loads(conf_src)
    except tomllib.TOMLDecodeError:
        conf = {}
    if conf.get("commands", {}).get("acceptance"):
        ctx["commands"] = load_commands(conf)
    apath = conf.get("paths", {}).get("architecture", "spec/ARCHITECTURE.md")
    sel = regate_rows(repo, gated_base, cur, ctx["fpath"], apath, now, ctx["fid"])
    total = sum(1 for r, row in now.items() if row["status"] == "proven" and r != ctx["fid"])
    if sel is None:
        ctx["regate"] = f"full regate: {total} proven rows"
        gate_tree(ctx, now, (), timeout)
        return
    keep, newly, mods = sel
    ctx["regate"] = (f"partial regate: {len(keep)} of {total} proven rows (landed modules: "
                     f"{', '.join(sorted(mods)) or 'none'})")
    gate_tree(ctx, now, sorted(newly), timeout, only=keep, near_add=mods)


def gate_merged(repo, wt, rows, held, commands, out_path, timeout):
    """Whole-tree commands, every held row's whole proof set by id (a FAIL refuses: a polish that breaks a held row
    is refused like a regression), then every proven row's acceptance, on the merged tree in wt. (proof, results).

    tags: gate, merged tree, whole tree, held rows, proof set, proven rows, acceptance, polish, regression, commands, refuse
    """
    for name, cmd in gate_cmds(commands):
        cmd = fill(cmd)
        code, tail = run(cmd, wt, out_path, timeout)
        if not passes(cmd, code):
            raise LandFail(f"{name} failed (exit {code}) on merged tree: {tail}")
    proof, results = run_proofs(repo, wt, rows, held, commands, out_path, timeout)
    refuse_red(proof, results)
    hit = regression(rows, [r for r, row in rows.items() if row["status"] == "proven"], commands, wt, out_path,
                     timeout)
    if hit:
        raise LandFail(hit[2])
    return proof, results


def land_polish(repo, fid, main, timeout) -> LandOutcome:
    """Land a polish fix: no FUNCTIONS row, no red-before; merge, gate, keep every proven row green, fast-forward.
    A landing with no own row (judge4 P3-1): its outcome re-evaluates the held rows under its report's bar, and the
    ones UNCHANGED and PASSED are proven in its tip, `polish <fid>: regenerate INDEX; proven <ids>`.

    tags: polish, land, merge, gate, fast-forward, held rows, proven, index, outcome, no row, fix, regenerate, keep green
    """
    ovh = os.path.join(repo, ".overhaul")
    wt, branch = os.path.join(ovh, "wt", "land"), f"fn/{fid}"
    main_sha = git(repo, "rev-parse", "--verify", f"refs/heads/{main}^{{commit}}").stdout.strip()
    fn = git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}", check=False)
    if fn.returncode != 0:
        raise LandFail(f"no branch {branch}")
    conf = tomllib.loads(git(repo, "show", f"{main_sha}:overhaul.toml").stdout)
    commands = load_commands(conf)
    fpath = conf.get("paths", {}).get("functions", "spec/FUNCTIONS.md")
    if not commands.get("acceptance"):
        raise LandFail("overhaul.toml has no [commands] acceptance")
    rows = parse_functions(git(repo, "show", f"{main_sha}:{fpath}").stdout)
    touched = git(repo, "diff", "--name-only", f"{main_sha}...{fn.stdout.strip()}").stdout.splitlines()
    bar = judge_gate(repo, main_sha, fn.stdout.strip(), branch, fpath, rows, touched, apath=arch_path(conf))
    if not touched:
        raise LandFail(f"{branch} changes nothing")
    held = sorted(held_rows(rows))
    prepare_worktree(repo, wt)
    git(wt, "checkout", "-q", "--detach", fn.stdout.strip())
    merged = git(wt, "merge", "-q", "--no-edit", "-m", f"polish {fid}: merge {main} into {branch}", main_sha,
                 check=False)
    if merged.returncode != 0:
        git(wt, "merge", "--abort", check=False)
        raise LandFail(f"merge conflict merging {main} into {branch}")
    stub_gate(repo, wt, main_sha, rows, (), touched)
    proof, results = gate_merged(repo, wt, rows, held, commands, os.path.join(ovh, "land.out"), timeout)
    out = write_proven(wt, fpath, landed_rows(held, proof, bar, results))
    proven = proven_ids(out.rows)
    if stage_index(wt, arch_path(conf)) or out.moved:
        commit(wt, f"polish {fid}: regenerate INDEX" + (f"; proven {' '.join(proven)}" if proven else ""), out)
    new = git(wt, "rev-parse", "HEAD").stdout.strip()
    outcome = outcome_at(new, out.text, out.rows, out.demoted)
    advance(repo, main, new, main_sha)
    return outcome


def reprove(repo, main, timeout, fids=(), evidence="") -> LandOutcome:
    """A landing with an empty candidate (main itself, `bar` empty): each held row's (or each of `fids`', mark_proven's
    one row, planned or held) whole proof set runs at main by id, and the rows UNCHANGED and PASSED are proven in one
    status commit `reprove: proven <ids>`, never on a file's word. A marked row goes planned (N86) and a commit that
    proves nothing but moves a cell is `reprove: settle <ids>`. A reprove never moves a row to held (held is a
    landing's): a planned row's red proof writes nothing and reports it planned. outcome_at holds every row it reports
    to main's cell. The held rows' run happens
    once per main sha. The caller holds the lock.

    tags: reprove, proven, held rows, rerun, proof set, main, status commit, evidence, outcome, lock, rows, planned, mark
    """
    main_sha = git(repo, "rev-parse", "--verify", f"refs/heads/{main}^{{commit}}").stdout.strip()
    conf = main_conf(repo, main_sha)
    fpath, commands = conf.get("paths", {}).get("functions", "spec/FUNCTIONS.md"), load_commands(conf)
    if not commands.get("acceptance"):
        raise LandFail("overhaul.toml has no [commands] acceptance")
    text = git(repo, "show", f"{main_sha}:{fpath}").stdout
    rows = parse_functions(text)
    state = read_state(state_path(repo))
    if not fids and state.get("reproved") == main_sha:
        held = sorted(held_rows(rows))
        raise LandFail(f"reprove already ran at {main_sha[:12]}; held: " + ", ".join(
            f"{r} ({state['functions'].get(r, {}).get('held_why', '?')})" for r in held))
    targets = sorted(fids) if fids else sorted(held_rows(rows))
    for rid in targets:
        if rid not in rows:
            raise LandFail(f"unknown function {rid} in {fpath}")
        if rows[rid]["status"] == PROVEN:
            raise LandFail(f"function {rid} already proven")
    if not targets:
        return outcome_at(main_sha, text, ())
    wt = os.path.join(repo, ".overhaul", "wt", "land")
    prepare_worktree(repo, wt)
    git(wt, "checkout", "-q", "--detach", main_sha)
    proof, results = run_proofs(repo, wt, rows, targets, commands, os.path.join(repo, ".overhaul", "land.out"),
                                timeout)
    out = write_proven(wt, fpath, landed_rows(targets, proof, frozenset(), results), reprove=True)
    if not out.moved:
        return outcome_at(main_sha, out.text, out.rows)
    proven = proven_ids(out.rows)
    why = f" (evidence {evidence})" if evidence else ""
    head = f"proven {' '.join(proven)}" if proven else f"settle {' '.join(out.moved)}"
    commit(wt, f"reprove: {head}{why}", out)
    new = git(wt, "rev-parse", "HEAD").stdout.strip()
    outcome = outcome_at(new, out.text, out.rows, out.demoted)
    advance(repo, main, new, main_sha)
    return outcome


def main_reprove(repo, a):
    """--reprove under the lock: the outcome into state.json through apply_outcome, one log line; exit 0 when every
    row it ran is proven (or none is held), 1 with each still-held row's reason.

    tags: reprove, command line, lock, state.json, outcome, log, exit code, held rows, apply, entry point, status, report
    """
    start = time.monotonic()
    try:
        spath = state_path(repo)
        try:
            outcome = reprove(repo, a.main, a.timeout, (a.fid,) if a.fid else (), a.evidence)
            state = read_state(spath)
        except (LandFail, OSError, ValueError) as e:
            rule, inputs = refusal_of(e, a.main) if isinstance(e, LandFail) else (type(e).__name__, (a.main,))
            tracelog.emit_why(trace_path(repo), tracelog.Kind.REFUSE, rule, inputs, a.fid or None, "reprove_fail", str(e),
                              time.monotonic() - start, step="reprove", patch_id=None)  # nothing landed: no change
            print(e)
            return 1
        if not a.fid or all(r.state.status == PROVEN for r in outcome.rows):
            apply_outcome(state, outcome)  # one named row (mark_proven's route) not proven: refused, record untouched
        state["reproved"] = outcome.sha
        write_state(spath, state)
        held = [f"{r.row} {r.state.status} ({r.reason()})" for r in outcome.rows if r.state.status != PROVEN]
        proven = [r.row for r in outcome.rows if r.state.status == PROVEN]
        detail = "; ".join(([f"proven {' '.join(proven)}"] if proven else []) + held) or "nothing held"
        trace_outcome(repo, a.fid, "reprove", detail, time.monotonic() - start, outcome, kind=tracelog.Kind.VERDICT,
                      step_of="reprove", patch_id=proving_patch(repo, outcome))
        print(detail)
        return 1 if held else 0
    finally:
        drivelock.drop(lock_path(repo))


def trace_path(repo) -> str:
    """The project's trace file (drive's .overhaul/log.jsonl): the one place land and plan_land name it.

    tags: trace, log, path, jsonl, overhaul, repo, location, events, file, join, drive
    """
    return os.path.join(repo, ".overhaul", "log.jsonl")


def trace(path, kind, fid, event, detail="", seconds=0.0, tokens=None, at=None, **fields) -> tracelog.TraceEvent:
    """A typed record of a step in drive's line shape (fn, detail, seconds, tokens; T2): built by tracelog.typed, so
    a bad field is refused before anything is written, never demoted to `extra` as an old line is; appended by
    tracelog.emit to the trace file at `path`. drive, land and verdict write every claim, build, check, verdict and
    land through it (a refusal, hold or defer through tracelog.emit_why). `fid` is the row too, but `-` (drive's no
    row). `at` is the record's stamp, now by default: a step's end record keeps the moment it ended, its typed `end`,
    and the start record of the same step (row and attempt) its start.

    tags: trace, event, record, log, typed, emit, step, patch id, timestamp, tokens, seconds, append, jsonl, land
    """
    ev = tracelog.typed(kind, event, at, row=fid if fid and fid != "-" else None, fn=fid, detail=detail,
                        seconds=round(seconds, 1), tokens=tokens, **fields)
    tracelog.emit(path, ev)
    return ev


def change_of(repo, main, branch) -> tuple[str | None, str | None]:
    """(tip sha, patch-id) of branch's change against main, read once before a land (T2: T5 joins a refusal to a
    later land of the same change by it); (None, None) when the branch is gone, the patch-id None for no diff.

    tags: change, branch, tip sha, patch id, diff, main, read, refusal, join, git, before land, identity
    """
    sha = git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", check=False).stdout.strip()
    if not sha:
        return None, None
    return sha, patch_of(repo, main, sha)


def patch_of(repo, main, sha) -> str | None:
    """The patch-id of sha's change against main (`main...sha`), the one place a change's id is read (T2): None for
    no diff or a sha git cannot read.

    tags: patch id, diff, change, sha, main, git, identity, read, fingerprint, three dot, hash, stable id
    """
    return tracelog.diff_patch_id(git(repo, "diff", f"refs/heads/{main}...{sha}", check=False).stdout, repo)


def proving_patch(repo, outcome: LandOutcome) -> str | None:
    """The id of a landing with no change of its own (a reprove, drive's --mark-proven): the patch-id of the commit
    that wrote its proven cells (`sha^..sha`), stable for that commit and shared by its land and verified records.
    None when it proved nothing: it wrote no commit, so no change exists to name.

    tags: patch id, proving, reprove, mark proven, commit, proven cells, outcome, no change, stable, land, verified, fingerprint
    """
    if not any(r.state.status == PROVEN for r in outcome.rows):
        return None
    return tracelog.diff_patch_id(git(repo, "diff", f"{outcome.sha}^", outcome.sha, check=False).stdout, repo)


def refusal_of(e: LandFail, *read: str | None) -> tuple[str, tuple[str, ...]]:
    """The rule and inputs a refusal names: its own, else its type's name and the refs the land read.

    tags: refusal, rule, inputs, reason, exception, land fail, type name, refs, read, extract, tuple, trace
    """
    return e.rule or type(e).__name__, e.inputs or tuple(r for r in read if r)


@contextlib.contextmanager
def check_step(repo, fid, step, sha, patch_id):
    """One check step of a land (judge, red_before, stub, gate, own_proof, affected; T2): a check event with its
    start, end and outcome (pass, else red), on the branch's sha and its change's patch-id; a LandFail out of it
    names the step for the refusal's record.

    tags: check step, land, trace, event, start, end, outcome, pass, red, judge, gate, own proof, timing, refusal, context manager
    """
    t0, outcome = time.time(), "red"
    try:
        yield
        outcome = "pass"
    except LandFail as e:
        e.step = e.step or step
        raise
    finally:
        end = time.time()
        trace(trace_path(repo), tracelog.Kind.CHECK, fid, "check", step, end - t0, at=t0, step=step, outcome=outcome,
              end=end, sha=sha, patch_id=patch_id)


def trace_outcome(repo, fid, event, detail, seconds, outcome: LandOutcome, *, patch_id: str | None,
                  kind=tracelog.Kind.LAND, step_of="land", **more):
    """A landing's records (T2), every one keyed by `patch_id`, the landing's change (its branch's, read before the
    land; proving_patch's for a landing with none): its line (`event`, kind `kind`, the new main sha, outcome proven
    when its own row is); one land event (land_ok, step `step_of`) per row it proves that the line is not the land of
    (drive's readers count each row's land_ok); one verified event per row it proves, on the commit that writes the
    proven mark (T5 counts a land at its verification); one held event per row it leaves unproven with a HeldWhy
    (held; a row kept planned STUB is a typed refuse event instead, N86: rule STUB_RULE, `<row>: <path:line>` per
    marker), naming it and the names behind it (the landed sha when none); one held event `demoted` per row its write
    demoted (was, now, by: the landing's row, else its step), no patch_id. Only the landing's own
    row's hold carries its id: another row it leaves held waits on its own earlier change, not this one (T5 keys a
    hold on its id: two holds on one id would collapse, and a sibling row's verified would clear them). A proven row
    with no id gets no verified event.
    tags: trace, outcome, land, verified, held, held_why, patch_id, events, t2, landing"""
    path = trace_path(repo)
    own = next((r.state for r in outcome.rows if r.row == fid), None)
    trace(path, kind, fid, event, detail, seconds, sha=outcome.sha, outcome=own.status if own else "landed",
          patch_id=patch_id, **more)
    for r in outcome.rows:
        if r.state.status == PROVEN:
            if r.row != fid or kind is not tracelog.Kind.LAND:
                trace(path, tracelog.Kind.LAND, r.row, "land_ok", f"proven by {event} {outcome.sha[:12]}",
                      step=step_of, sha=outcome.sha, outcome=PROVEN, patch_id=patch_id)
            if patch_id:
                trace(path, tracelog.Kind.VERIFIED, r.row, "verified", f"proven mark at {outcome.sha[:12]}",
                      step=step_of, sha=outcome.sha, patch_id=patch_id)
        pid = patch_id if r.row == fid else None
        if (rs := r.state).status == PLANNED and rs.held_why is anchors.HeldWhy.STUB:
            tracelog.emit_why(path, tracelog.Kind.REFUSE, STUB_RULE, stub_inputs(r.row, rs.names), r.row,
                              "stub_refused", ", ".join(rs.names)[:300], outcome=PLANNED, sha=outcome.sha,
                              step=step_of, patch_id=pid)
        elif rs.held_why is not None:
            tracelog.emit_why(path, tracelog.Kind.HELD, f"HeldWhy.{rs.held_why.name}", rs.names or (outcome.sha,),
                              r.row, "held", ", ".join(rs.names)[:300], outcome=rs.held_why.value, sha=outcome.sha,
                              patch_id=pid)
    for d in outcome.demoted:
        tracelog.emit_why(path, tracelog.Kind.HELD, f"HeldWhy.{d.now.held_why.name}", d.now.names or (outcome.sha,),
                          d.row, "demoted", f"{d.was} -> {d.now.status} by {event} {outcome.sha[:12]}",
                          outcome=d.now.held_why.value, sha=outcome.sha, step=step_of, was=d.was, now=d.now.status,
                          by=fid or step_of)


def log_line(repo, fid, event, detail, start):
    """Append one event line to the trace log with its elapsed seconds.

    tags: log, event, trace, append, jsonl, elapsed, monotonic, seconds, write, fid, detail
    """
    tracelog.log_event(trace_path(repo), fid, event, detail, time.monotonic() - start)


def main_polish(repo, fid, main, timeout):
    """--polish under the lock: the held rows' outcome into state.json through apply_outcome, one log line.

    tags: polish, command line, lock, state.json, outcome, log, held rows, patch id, apply, entry point, land, report
    """
    start = time.monotonic()
    sha, pid = change_of(repo, main, f"fn/{fid}")  # before the land: after it the diff is empty
    try:
        outcome = land_polish(repo, fid, main, timeout)
        if outcome.rows:  # held rows re-evaluated; a polish with none writes no state entry
            spath = state_path(repo)
            write_state(spath, apply_outcome(read_state(spath), outcome))
        proven = [r.row for r in outcome.rows if r.state.status == PROVEN]
        ok, detail = True, f"{main} -> {outcome.sha[:12]}" + (f"; proven {' '.join(proven)}" if proven else "")
    except LandFail as e:
        ok, detail = False, str(e)
        tracelog.emit_why(trace_path(repo), tracelog.Kind.REFUSE, *refusal_of(e, fid, main), fid, "polish_land_fail",
                          detail, time.monotonic() - start, step=e.step or None, sha=sha, patch_id=pid)
    except Exception as e:  # noqa: BLE001 - any crash is one reason line, main untouched
        ok, detail = False, f"land error: {type(e).__name__}: {e}"
        tracelog.emit_defect(trace_path(repo), e, f"polish land {fid}", fid, "polish_land_fail", detail,
                             time.monotonic() - start, sha=sha, patch_id=pid)
    if ok:
        trace_outcome(repo, fid, "polish_land_ok", detail, time.monotonic() - start, outcome, step_of="polish",
                      patch_id=pid)
    print(f"landed {fid}: {detail}" if ok else detail)
    return 0 if ok else 1


# ---- state and log --------------------------------------------------------------------------------------------------

def read_state(path):
    """Read the state file, returning an empty state when it is missing.

    tags: state, read, json, load, state.json, defaults, cycle, functions, history, file, missing, parse
    """
    if not os.path.exists(path):
        return {"cycle": 0, "functions": {}, "proven_history": []}
    with open(path, encoding="utf-8") as f:
        state = json.load(f)
    state.setdefault("cycle", 0)
    state.setdefault("functions", {})
    state.setdefault("proven_history", [])
    return state


def write_state(path, state):
    """Write the state file atomically through a temporary file.

    tags: state, write, json, atomic, tmp, replace, save, state.json, persist, file, dump
    """
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)


def state_path(repo):
    """Find the state file's path from the config on HEAD, with a default.

    tags: state, path, config, toml, state.json, git show, default, lookup, overhaul, resolve, location
    """
    src = git(repo, "show", "HEAD:overhaul.toml", check=False).stdout
    try:
        rel = tomllib.loads(src).get("paths", {}).get("state", ".overhaul/state.json") if src else None
    except tomllib.TOMLDecodeError:
        rel = None
    return os.path.join(repo, rel or ".overhaul/state.json")


def wait_stack(repo, main, fpath, stack, log_at, timeout, clock=time.monotonic, sleep=time.sleep):
    """Wait, without the lock, until every stacked function landed on main (proven, or `held` by held_rows, the one
    reader: a held lower ends the wait at once, judge4 P2-2) or has a land_fail logged after cursor `log_at` in
    log.jsonl. commit_land checks the outcome (stack_ok); this only avoids taking the lock too early. Tests inject
    `clock` and `sleep`.

    tags: wait, stack, stacked, lands, main, proven, held, land fail, log cursor, timeout, poll, without lock, injectable clock
    """
    end, log = clock() + timeout, os.path.join(repo, ".overhaul", "log.jsonl")
    while stack and clock() < end:
        rows = parse_functions(git(repo, "show", f"{main}:{fpath}", check=False).stdout)
        failed = {e.extra.get("fn") for e in tracelog.read(log, cursor=log_at).events
                  if e.name in ("land_fail", "land_timeout")}
        held = held_rows(rows)
        if all(s in failed or s in held or rows.get(s, {}).get("status") == PROVEN for s in stack):
            return
        sleep(0.5)


def target_dir(repo, given, stacked_fid=""):
    """The cargo target dir this land reuses across lands: never shared with a builder slot or another land that
    runs at the same time, so a land worktree does not cold-build the workspace.

    tags: cargo, target dir, build cache, reuse, land, worktree, isolate, path, stacked, absolute, slot, cold build
    """
    path = given or os.path.join(repo, ".overhaul", "target", f"land-{stacked_fid}" if stacked_fid else "land")
    return os.path.abspath(path if os.path.isabs(path) else os.path.join(repo, path))


def proc_mem_gb(repo):
    """[limits] proc_mem_gb of the working tree's overhaul.toml (default 12; 0 = no cap).

    tags: memory, limit, gigabytes, process, config, limits, toml, default, cap, overhaul.toml, setting, read
    """
    try:
        with open(os.path.join(repo, "overhaul.toml"), "rb") as f:
            lim = tomllib.load(f).get("limits") or {}
    except (OSError, tomllib.TOMLDecodeError):
        lim = {}
    try:
        return float(lim.get("proc_mem_gb", 12) or 0)
    except (TypeError, ValueError):
        return 12.0


# ---- the test tool (AT2): `land.py test` and `land.py gate <name>`, a builder's runner of test ids and of one gate ----

TEST_BUDGET_SECS = 540  # [test] budget_secs default: a `test` call past it stops at a unit boundary with PARTIAL
TEST_MIN_SECS = 30.0  # a started batch gets at least this long, so a call ends within budget + 30 s (MCP: budget + 60)
RUN_ID = re.compile(r"[0-9a-f]{12}")  # a RunId (function-tags.md 8h): the run record `--resume` continues


class TestVerdict(StrEnum):
    """`land.py test`'s last line word, and its exit code (TEST_EXIT).
    tags: verdict, green, red, no verdict, partial, exit code, test run, last line, result, enum"""
    GREEN = "GREEN"
    RED = "RED"
    NO_VERDICT = "NO-VERDICT"
    PARTIAL = "PARTIAL"


TEST_EXIT = {TestVerdict.GREEN: 0, TestVerdict.RED: 1, TestVerdict.NO_VERDICT: 4, TestVerdict.PARTIAL: 5}


class TestWhy(StrEnum):
    """Why a `test` or `gate` call has no verdict: the typed reason its NO-VERDICT line starts with.
    tags: reason, no verdict, refusal, why, typed, no units, budget, unknown run, gate, enum"""
    NO_TRUNK = "NO TRUNK"
    NO_BASE = "no_base"
    NO_RUNNER = "no_runner"
    NO_UNITS = "no_units"
    NO_REPORT = "no_report"
    OVER_BUDGET = "over_budget"  # a unit the call's clock killed in a call that finished nothing else
    UNKNOWN_RUN = "unknown_run"
    NOT_A_GATE = "not_a_gate"
    RUN_ERROR = "run_error"


class TestRefusal(LandFail):
    """A `test` or `gate` call that cannot run: `why` typed, the message its NO-VERDICT line prints.
    tags: refusal, error, test call, gate call, no verdict, reason, exception, refuse, typed, fail closed"""
    def __init__(self, why: TestWhy, detail: str):
        self.why = why
        super().__init__(detail if why is TestWhy.NO_TRUNK else f"{why.value}: {detail}")


@dataclass(frozen=True)
class TestRun:
    """One `test` call's state, the run record `--resume` continues: the units in run order, each finished unit's
    outcome and no-verdict reason, and the seconds spent so far.
    tags: test run, record, resume, run id, units, done, budget, partial, state, json"""
    run_id: str
    units: tuple[str, ...]
    done: dict
    secs: float

    def to_json(self) -> dict:
        """The run record as JSON data.
        tags: json, record, serialize, test run, resume, run id, units, save, state, dict"""
        return {"run_id": self.run_id, "units": list(self.units), "done": self.done, "secs": round(self.secs, 1)}


@dataclass(frozen=True)
class GateRun:
    """One `gate` call: the gate's name, exit code, last output line and seconds.
    tags: gate, run, result, exit code, tail, seconds, check, lint, record, outcome"""
    name: str
    code: int
    tail: str
    secs: float


# what a `test` or `gate` call reports as NO-VERDICT RUN_ERROR rather than a traceback: its own refusals, run_ids's
# plan errors, a git or selection failure, an overhaul.toml that is missing or does not parse
TEST_ERRORS = (LandFail, affected.AffectedError, anchors.AnchorsGitError, anchors.JudgeConfigError, OSError)


def trace_check(step: str, outcome: str, **inputs) -> None:
    """The `check` trace event of a `test` or `gate` call (agent-tools.md section 2: step test or gate, the outcome,
    the inputs). Seam: T1's tracelog is not on this base, so this one call site emits nothing until the stacker
    points it at tracelog's emit; no other writer.
    tags: trace, check, event, test-run, gate, outcome, tracelog, seam, telemetry, audit"""
    return None


def repo_conf(repo, pin=None) -> dict:
    """overhaul.toml of the checkout `repo`, or of commit `pin` (a policy's pin: never the checkout's copy).
    Tags: overhaul-toml, config, pin, commit, read, settings, commands, checkout, toml, policy."""
    if pin:
        return anchors.parse_toml(anchors.git_checked(repo, "show", f"{pin}:overhaul.toml"), f"overhaul.toml at {pin}")
    path = os.path.join(repo, "overhaul.toml")
    with open(path, encoding="utf-8") as f:
        return anchors.parse_toml(f.read(), path)


def test_base(repo, conf) -> str:
    """The base a `test` call selects from with no policy: the merge-base of HEAD and origin/<[tools] trunk>.
    Tags: base, merge-base, trunk, origin, git, selection, tools, overhaul-toml, branch, diff-base."""
    trunk = str(conf.get("tools", {}).get("trunk", "")).strip()
    if not trunk:
        raise TestRefusal(TestWhy.NO_TRUNK, "NO TRUNK set [tools] trunk in overhaul.toml")
    try:
        return anchors.git_checked(repo, "merge-base", "HEAD", f"origin/{trunk}").strip()
    except anchors.AnchorsGitError as e:
        raise TestRefusal(TestWhy.NO_BASE, f"no merge-base of HEAD and origin/{trunk} (fetch it): {e}") from None


def test_units(repo, conf) -> list[str]:
    """The test units a change since test_base can break, through affected.py, the one selector: stems repos from the
    working tree, rows repos from HEAD, by the base's overhaul.toml (N82: affected.settings_at, never the branch's);
    a code change it finds no unit for is refused (N81: NO_UNITS, naming the files), a change of docs only has none.
    Tags: affected, select, units, test-ids, change, base, stems, rows, plan, tests-to-run."""
    base = test_base(repo, conf)
    settings = affected.settings_at(repo, base)
    head = None if settings.units is affected.Units.STEMS else "HEAD"
    got = affected.affected(repo, base, head, (), settings)
    if got.cover is affected.Cover.UNCOVERED:
        raise TestRefusal(TestWhy.NO_UNITS, f"{affected.UNCOVERED_WHY}: {' '.join(got.code)}")
    return list(got.nodes)


def runs_dir(repo) -> str:
    """Where `test` keeps its run records and output: under the repo's git dir, so no commit ever holds them.
    tags: runs, folder, git dir, records, output, resume, path, storage, test run, state"""
    path = anchors.git_checked(repo, "rev-parse", "--git-path", "overhaul-test").strip()
    path = path if os.path.isabs(path) else os.path.join(repo, path)
    os.makedirs(os.path.join(path, "runs"), exist_ok=True)
    return path


def load_run(repo, run_id) -> TestRun:
    """The run record of `run_id`; an unknown or malformed id is refused (UNKNOWN_RUN).
    tags: resume, run-id, record, load, partial, continue, state, json, test-run, budget"""
    path = os.path.join(runs_dir(repo), "runs", f"{run_id}.json")
    if not RUN_ID.fullmatch(run_id or "") or not os.path.isfile(path):
        raise TestRefusal(TestWhy.UNKNOWN_RUN, f"no test run {run_id!r} to resume")
    with open(path, encoding="utf-8") as f:
        rec = json.load(f)
    return TestRun(rec["run_id"], tuple(rec["units"]), dict(rec["done"]), float(rec["secs"]))


def save_run(repo, run: TestRun) -> None:
    """Write `run`'s record where load_run reads it.
    tags: save, record, json, test run, resume, run id, write, state, persist, store"""
    with open(os.path.join(runs_dir(repo), "runs", f"{run.run_id}.json"), "w", encoding="utf-8") as f:
        json.dump(run.to_json(), f)


def run_tests(repo, template, run: TestRun, budget: float) -> TestRun:
    """Run `run`'s units not yet done through run_ids, one batch (batch_cmds) at a time, until all are done or
    `budget` seconds of this call have passed. Each batch is killed at the budget left (at least TEST_MIN_SECS); a
    unit so cut is never RED: it stays undone (PARTIAL, resumed later) when the call finished another unit, else it
    is NONE over_budget. The first batch always starts, so a resume makes progress.
    Tags: run-tests, budget, partial, batch, run-ids, resume, time-bound, test-units, runner, slice."""
    t0, done = time.monotonic(), dict(run.done)
    out_path = os.path.join(runs_dir(repo), "test.out")
    for nodes, _ in batch_cmds(template, [u for u in run.units if u not in done]):
        left = budget - (time.monotonic() - t0)
        if len(done) > len(run.done) and left <= 0:
            break
        got = run_ids(template, nodes, repo, out_path, max(left, TEST_MIN_SECS))
        cut = {n for n, r in got.items() if r.run and r.run.code in anchors.TIMEOUT_CODES}
        if cut and len(done) > len(run.done):
            break
        for node, res in got.items():
            done[node] = [anchors.IdOutcome.NONE.value, TestWhy.OVER_BUDGET.value] if node in cut else \
                [res.outcome.value, res.why.value if res.why else ""]
        if cut:
            break
    return replace(run, done=done, secs=run.secs + time.monotonic() - t0)


def test_verdict(run: TestRun) -> tuple[TestVerdict, str]:
    """(verdict, last line) of a run: PARTIAL while units remain, RED naming every failed unit, NO-VERDICT naming
    every unit with no verdict, else GREEN; a run of no unit (N81: a change of docs only) is GREEN no_units.
    Tags: verdict, last-line, green, red, no-verdict, partial, exit-code, report, test-result, summary."""
    if not run.units:
        return TestVerdict.GREEN, f"TEST GREEN 0 secs ({TestWhy.NO_UNITS.value}: {affected.NO_CODE})"
    if len(run.done) < len(run.units):
        return TestVerdict.PARTIAL, f"PARTIAL {len(run.done)} of {len(run.units)} {run.run_id}"
    red = [u for u in run.units if run.done[u][0] == anchors.IdOutcome.FAIL.value]
    none = [u for u in run.units if run.done[u][0] == anchors.IdOutcome.NONE.value]
    if red:
        return TestVerdict.RED, f"TEST RED {len(red)} failed: {' '.join(red)}"
    if none:
        whys = sorted({run.done[u][1] or TestWhy.NO_REPORT.value for u in none})
        return TestVerdict.NO_VERDICT, f"TEST NO-VERDICT {TestWhy.NO_REPORT.value} ({', '.join(whys)}): {' '.join(none)}"
    return TestVerdict.GREEN, f"TEST GREEN {run.secs:.0f} secs"


def test_argv(plan=False, resume="", files=()) -> list[str]:
    """The `test` verb's argv (function-tags.md 8h: a list, no shell, every path after `--`), from this installed
    land.py; no `--base`: the base is the policy's merge-base, or the cwd's. Tags: verb, argv, test, builder, mcp,
    fence, command-line, resume, files, install."""
    if resume and not RUN_ID.fullmatch(resume):
        raise ValueError(f"{resume!r} is not a RunId")
    return [sys.executable, os.path.join(SCRIPTS_DIR, "land.py"), "test", "--json", *(["--plan"] if plan else []),
            *(["--resume", resume] if resume else []), *(["--", *files] if files else [])]


def test_main(argv) -> int:
    """`land.py test [--repo R] [--json] [--plan] [--resume RUNID] [-- <test file>...]`: run the units a change
    since the base can break (affected.py), or the named test files, through run_ids. Last line `TEST GREEN n secs`,
    `TEST RED n failed: <ids>`, `TEST NO-VERDICT <reason>` or `PARTIAL <done> of <all> <RunId>` (exit 0, 1, 4, 5);
    `--plan` prints each batch's exact command and `TEST PLAN n units`. Tags: test, cli, runner, affected, verdict,
    partial, resume, plan, builder-tool, land."""
    ap = argparse.ArgumentParser(prog="land.py test", description=test_main.__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--resume", default="")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    try:
        conf = repo_conf(repo)
        template = acceptance_template(load_commands(conf))
        if not template:
            raise TestRefusal(TestWhy.NO_RUNNER, "[commands] acceptance is not set")
        if a.resume:
            run = load_run(repo, a.resume)
        else:
            units = tuple(dict.fromkeys(f.replace("\\", "/") for f in a.files)) or tuple(test_units(repo, conf))
            run = TestRun(os.urandom(6).hex(), units, {}, 0.0)
        if a.plan:
            for nodes, cmd in batch_cmds(template, [u for u in run.units if u not in run.done]):
                print(f"{', '.join(nodes)}: {cmd}")
            print(f"TEST PLAN {len(run.units)} units")
            return 0
        budget = float(conf.get("test", {}).get("budget_secs", TEST_BUDGET_SECS))
        run = run_tests(repo, template, run, budget)
        save_run(repo, run)
        verdict, line = test_verdict(run)
    except TEST_ERRORS as e:
        why = e.why if isinstance(e, TestRefusal) else TestWhy.RUN_ERROR
        run, verdict, line = None, TestVerdict.NO_VERDICT, f"TEST NO-VERDICT {e}"
        trace_check("test", verdict.value, reason=why.value, units=0)
    else:
        trace_check("test", verdict.value, reason=line, units=len(run.units))
    if a.json:
        print(json.dumps({"verdict": verdict.value, "line": line, **(run.to_json() if run else {})}))
    print(line)
    return TEST_EXIT[verdict]


def gate_names(commands) -> list[str]:
    """The gates `gate` runs by name: the set whole-tree commands but `test` (that is `land.py test`), then
    [commands.extra].
    tags: gate, names, commands, lint, check, whole-tree, extra, choice, verb, overhaul-toml"""
    return [n for n, _ in gate_cmds(commands, tuple(n for n in WHOLE_TREE if n != "test"))]


def gate(repo, name, pin=None, out_path=None, timeout=COMMAND_TIMEOUT_S) -> GateRun:
    """Run one [commands] gate by name, the string of `pin`'s overhaul.toml (a policy's pin) or the checkout's with
    none, through the shell as land does; `test` and unknown names are refused.
    tags: gate, check, lint, run, commands, pin, whole-tree, verb, refuse, builder-tool"""
    commands = load_commands(repo_conf(repo, pin))
    if name not in gate_names(commands):
        raise TestRefusal(TestWhy.NOT_A_GATE, f"{name!r} is not a gate here (one of: "
                          f"{', '.join(gate_names(commands)) or 'none'}; tests run through `land.py test`)")
    cmd = fill(dict(gate_cmds(commands))[name])
    out_path = out_path or os.path.join(runs_dir(repo), f"gate-{name}.out")
    t0 = time.monotonic()
    code, tail = run(cmd, repo, out_path, timeout)
    return GateRun(name, 0 if passes(cmd, code) else code, tail, time.monotonic() - t0)


def gate_argv(name) -> list[str]:
    """The `check` verb's argv: `land.py gate <name> --json` from this installed land.py; `test` is never a gate.
    Tags: verb, argv, check, gate, builder, mcp, fence, command-line, lint, install."""
    if name == "test" or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
        raise ValueError(f"{name!r} is not a gate (tests run through the test verb)")
    return [sys.executable, os.path.join(SCRIPTS_DIR, "land.py"), "gate", name, "--json"]


def gate_main(argv) -> int:
    """`land.py gate <name> [--repo R] [--json]`: last line `GATE <name> PASS n secs`, `GATE <name> RED exit c:
    <tail>` or `GATE NO-VERDICT <reason>` (exit 0, 1, 4).
    tags: gate, cli, check, lint, run, verdict, commands, builder-tool, land, exit-code"""
    ap = argparse.ArgumentParser(prog="land.py gate", description=gate_main.__doc__.splitlines()[0])
    ap.add_argument("name")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        g = gate(os.path.abspath(a.repo), a.name)
        verdict = TestVerdict.GREEN if g.code == 0 else TestVerdict.RED
        line = f"GATE {a.name} PASS {g.secs:.0f} secs" if g.code == 0 else f"GATE {a.name} RED exit {g.code}: {g.tail}"
    except TEST_ERRORS as e:
        g, verdict, line = None, TestVerdict.NO_VERDICT, f"GATE NO-VERDICT {e}"
    trace_check("gate", verdict.value, gate=a.name)
    if a.json:
        print(json.dumps({"verdict": verdict.value, "line": line, "gate": a.name}))
    print(line)
    return TEST_EXIT[verdict]


def main(argv=None):
    """The command line: `test` and `gate` run the test tool, `--hand-proven` the guard's call, else one landing.
    tags: cli, command line, entry point, land, test, gate, landing, lock, push, arguments"""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] in (["test"], ["gate"]):  # the test tool (AT2): no lock, no landing
        return (test_main if args[0] == "test" else gate_main)(args[1:])
    if "--hand-proven" in (sys.argv[1:] if argv is None else argv):  # the guard's call: no lock, no landing
        return hand_proven_main(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--fn", default="", dest="fid")
    ap.add_argument("--reprove", action="store_true", help="prove held rows (or --fn's one row) on main by a run")
    ap.add_argument("--evidence", default="", help="with --reprove --fn: the evidence file named in the subject")
    ap.add_argument("--main", default="main")
    ap.add_argument("--wait", type=float, default=30.0, help="seconds to wait for .overhaul/lock")
    ap.add_argument("--timeout", type=float, default=COMMAND_TIMEOUT_S, help="seconds per command")
    ap.add_argument("--polish", action="store_true", help="land a polish fix branch (no FUNCTIONS row)")
    ap.add_argument("--stack", default="", help="ids of in-flight lands (disjoint footprints) to gate on top of; "
                    "the gate runs without the lock, which is taken only to commit")
    ap.add_argument("--target-dir", default="", help="CARGO_TARGET_DIR for every command (default "
                    ".overhaul/target/land, or land-<ID> when stacked); drive.py passes one per concurrent land")
    ap.add_argument("--parallel", action="store_true", help="gate on main outside the lock in its own worktree, "
                    "take the lock only to commit; if main moved meanwhile, re-merge and rerun only the tests the "
                    "newly landed footprints affect (drive.py runs up to [harness] land_parallel of these)")
    a = ap.parse_args(argv)
    if not (a.fid or a.reprove):
        ap.error("--fn is required (but for --reprove)")
    repo = os.path.abspath(a.repo)
    if why := codewatch.not_now(repo, [SCRIPTS_DIR]):  # an old drive must not land with new code
        print(why, flush=True)
        return drivelock.NOT_NOW
    stack = [x.strip() for x in a.stack.split(",") if x.strip()]
    priority.set_self(priority.NORMAL)  # a land outranks the BELOW_NORMAL builders even if started from one
    own = (bool(stack) or a.parallel) and not a.polish
    os.environ["CARGO_TARGET_DIR"] = target_dir(repo, a.target_dir, a.fid if own else "")
    if not os.environ.get(memcap.ENV):  # run by hand, not under drive.py: take the same [limits] proc_mem_gb cap
        memcap.cap_self(proc_mem_gb(repo))
    start_budget(0 if a.polish else land_timeout_min(main_conf(repo, a.main)))
    if own:
        return main_stacked(repo, a, stack)

    if not drivelock.try_take(lock_path(repo), "land.py", wait=a.wait, legacy=LOCK_LEGACY):
        print(f"lock held: .overhaul/lock ({drivelock.who(lock_path(repo))})")
        return 1
    if a.reprove:
        return main_reprove(repo, a)
    if a.polish:
        try:
            return main_polish(repo, a.fid, a.main, a.timeout)
        finally:
            drivelock.drop(lock_path(repo))
    return finish(repo, a, time.monotonic(), lambda: (land(repo, a.fid, a.main, a.timeout),))


def main_conf(repo, main):
    """overhaul.toml on main, parsed ({} when missing or unreadable).

    tags: config, overhaul.toml, main, parse, toml, git show, empty, read, settings, branch
    """
    src = git(repo, "show", f"{main}:overhaul.toml", check=False).stdout
    try:
        return tomllib.loads(src) if src else {}
    except tomllib.TOMLDecodeError:
        return {}


def functions_path(repo, main):
    """Return the FUNCTIONS file's path from main's config, with a default.

    tags: functions, path, config, default, spec, file, main, setting, lookup, location
    """
    return main_conf(repo, main).get("paths", {}).get("functions", "spec/FUNCTIONS.md")


def main_stacked(repo, a, stack):
    """--stack or --parallel: gate outside the lock (on main + the stacked branches, or on main alone), wait for
    the stacked lands, then commit under the lock; a base that moved meanwhile is re-merged and re-gated
    (commit_land, regate). If a stacked gate fails, a stacked branch may be the cause: once the stack is done it
    lands alone, gated under the lock on main as it is then (a plain land). A parallel gate's failure is the
    land's failure.

    tags: stack, parallel, gate, outside lock, wait, stacked lands, commit, regate, base moved, plain land, fallback, command line, entry point
    """
    start, log = time.monotonic(), os.path.join(repo, ".overhaul", "log.jsonl")
    log_at = tracelog.end(log)
    failed = None
    try:
        ctx = gate_branch(repo, a.fid, a.main, a.timeout, stack, own=True)
    except LandFail as e:  # finish's step raises it and records the refusal; stacked, retried once as a plain land
        ctx, failed = None, (e if isinstance(e, LandTimeout) or not stack else None)
        if failed is None:
            tracelog.emit_why(trace_path(repo), tracelog.Kind.DEFER, *refusal_of(e, f"fn/{a.fid}", a.main), a.fid,
                              "stack_retry", str(e), step=e.step or None)
    except Exception as e:  # noqa: BLE001 - a crash: retried once as a plain land when stacked
        ctx, failed = None, (None if stack else LandFail(f"land error: {type(e).__name__}: {e}", rule=type(e).__name__))
        if failed is None:
            tracelog.emit_defect(trace_path(repo), e, f"stacked land fn/{a.fid}", a.fid, "stack_retry")
    t0 = time.monotonic()
    wait_stack(repo, a.main, functions_path(repo, a.main), stack if ctx is None else ctx["stacked"], log_at,
               a.timeout)
    if not drivelock.try_take(lock_path(repo), "land.py", wait=a.timeout, legacy=LOCK_LEGACY):
        print("lock held: .overhaul/lock")
        return 1
    pause_budget(time.monotonic() - t0)

    def step():
        if failed is not None:
            raise failed
        if ctx is None:
            return land(repo, a.fid, a.main, a.timeout), " (stacked gate failed; gated alone on the new main)"
        outcome = commit_land(repo, ctx, a.main, a.timeout)
        how = (f"regated on the new main, {ctx.get('regate', '')}" if ctx.get("regated") else "no second gate")
        if not stack:
            return outcome, f" (parallel, {how})"
        return outcome, f" (stacked on {', '.join(ctx['stacked']) or 'nothing'}, {how})"
    return finish(repo, a, start, step)


def finish(repo, a, start, step):
    """Run `step` (the land) under the held lock, record state.json and log.jsonl, then release the lock.

    tags: finish, lock, release, state.json, log, land, record, step, run, cleanup, end, outcome, entry point
    """
    try:
        spath = state_path(repo)
        try:
            state = read_state(spath)
        except (OSError, ValueError) as e:
            print(f"state.json unreadable: {e}")
            return 1
        sha = pid = None

        def refused(e, event, **more):
            tracelog.emit_why(trace_path(repo), tracelog.Kind.REFUSE, *refusal_of(e, f"fn/{a.fid}", a.main), a.fid,
                              event, str(e), time.monotonic() - start, step=e.step or None, sha=sha, patch_id=pid,
                              **more)
        try:
            sha, pid = change_of(repo, a.main, f"fn/{a.fid}")  # before the step: after a land the diff is empty
            outcome, *note = step()
            own = next((r.state for r in outcome.rows if r.row == a.fid), None)
            held = f" (held {own.held_why.value}: {', '.join(own.names)[:300]})" if own and own.status == HELD else ""
            ok, detail = True, f"{a.main} -> {outcome.sha[:12]}" + "".join(note) + held
        except LandTimeout as e:
            ok, detail = False, str(e)
            name, secs = slowest()
            refused(e, "land_timeout", slowest=name, slowest_s=round(secs, 1))
        except LandFail as e:
            ok, detail = False, str(e)
            refused(e, "land_fail")
        except Exception as e:  # noqa: BLE001 - any crash is one reason line, main untouched
            ok, detail = False, f"land error: {type(e).__name__}: {e}"
            tracelog.emit_defect(trace_path(repo), e, f"land fn/{a.fid}", a.fid, "land_fail", detail,
                                 time.monotonic() - start, sha=sha, patch_id=pid)
        entry = state["functions"].setdefault(a.fid, {"attempts": 0})
        entry.setdefault("attempts", 0)
        entry.update(branch=f"fn/{a.fid}", updated=now_iso(), last_reason="" if ok else detail)
        if ok:
            apply_outcome(state, outcome)
        write_state(spath, state)
        if ok:
            trace_outcome(repo, a.fid, "land_ok", detail, time.monotonic() - start, outcome, patch_id=pid)
        print(f"landed {a.fid}: {detail}" if ok else detail)
        return 0 if ok else 1
    finally:
        drivelock.drop(lock_path(repo))


if __name__ == "__main__":
    sys.exit(main())
