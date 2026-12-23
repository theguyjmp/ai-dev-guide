"""Each shared file's final owner on the combined tree (references/owners-stack.md "The combine keeps the final owner's file").
Git merges a tip's older copy or stub over finished code with no conflict; this names it. A file's final owner is the
only row listing it (FUNCTIONS files cell), else the last on the line: the listing row whose tip holds every other
changed listing tip. A line another tip holds in that file and the owner's history never held is named too: the combine
would drop it with no conflict and no red test.

  py -3 owners.py --repo R --base CONTRACTS [--combined REF] [--branch "row/{row}"] [--moves R1,R2]
  --combined  judge this tree; without it, only whether every listed file has one final owner to combine from
  --moves     pure file-move rows: planned after the combine, so never judged or merged here
Prints OK, or one line a problem, each naming the file and its rows. Exit 0 or 1; 2 on an unreadable table or repo.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the one bootstrap: skills' shared code
import fntable  # noqa: E402  the one FUNCTIONS reader

SPEC = "spec/FUNCTIONS.md"


def git(repo, *args, check=True):
    """tags: git, run, stdout, repo, error, command, all at once, owners"""
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip() if not r.returncode else ""


@lru_cache(maxsize=None)
def tree(repo, sha):
    """{path: blob} at a commit sha (never a branch name: the answer is kept), one git call however many files ask.

    tags: tree, blobs, ls-tree, cached, one git call, sha, paths, speed, owners
    """
    rows = (ln.partition("\t") for ln in git(repo, "ls-tree", "-r", "-z", sha).split("\0") if ln)
    return {path: head.split()[2] for head, _, path in rows}


def listed(repo, base, moves=()):
    """{file: rows listing it} of the FUNCTIONS table at base, move rows left out.

    tags: listed files, rows, files cell, functions table, shared file, move rows, owners, all at once
    """
    out = {}
    for r in fntable.read(git(repo, "show", f"{base}:{SPEC}")).require().rows:
        for f in re.findall(r"[\w./-]+", r.cell("files")) if r.id not in moves else ():
            out.setdefault(f, []).append(r.id)
    return out


def final(repo, base, path, tips):
    """(the final owner or "", problem or "") of a file from {listing row: tip}; base and tips are shas.

    tags: final owner, last on the line, ancestor, shared file, unsettled, chain, tips, combine
    """
    blob = lambda sha: tree(repo, sha).get(path, "")
    worked = {r: t for r, t in tips.items() if blob(t) != blob(base)}
    holds = lambda new, old: git(repo, "merge-base", new, old, check=False) == old
    last = [r for r, t in worked.items() if all(holds(t, o) for o in worked.values())]
    if worked and not last:
        return "", f"{path}: {', '.join(sorted(worked))} each changed it and none holds the others' tips"
    return (last or [""])[0], ""


def code(text):
    """tags: code lines, comments out, blanks out, set, compare, lost line, any language, owners"""
    return {x for x in map(str.strip, text.splitlines()) if re.search(r"\w", x) and not x.startswith(("#", "//", "*", "/*"))}


def left_behind(repo, base, path, row, tips):
    """The problem lines of a file's other tips ({row: tip}), one per copy: code its final owner's copy never held.

    tags: left behind, wiring, not a lister, silent loss, owner history, older copy, same copy, rows together
    """
    blob = lambda sha: tree(repo, sha).get(path, "")
    copies, out = {}, []
    for r, tip in sorted(tips.items()):
        copies.setdefault(blob(tip), []).append(r)
    for own in {blob(base), blob(tips[row]), ""}:
        copies.pop(own, None)
    if copies:
        log = git(repo, "log", "--format=", "--raw", "--no-abbrev", "--no-renames", "--full-history", "-m", tips[row], "--", path)
        held = {b for ln in log.splitlines() for b in ln.split()[2:4] if b.strip("0")}
        known = set().union(*(code(git(repo, "cat-file", "blob", b)) for b in held))
        for b, rows in sorted(copies.items()):
            if gone := sorted(code(git(repo, "cat-file", "blob", b)) - known):
                out.append(f"{path}: {', '.join(rows)} hold {len(gone)} code lines its final owner {row} never held, first `{gone[0][:80]}`")
    return out


def check(repo, base, combined="", branch="row/{row}", moves=()):
    """The problem lines: files with no one final owner, and those the combined tree does not hold at the owner's copy.

    tags: check, final owner, combined tree, lost work, silent revert, stub over body, older copy, exit check
    """
    base = git(repo, "rev-parse", "--verify", f"{base}^{{commit}}")
    files, out = listed(repo, base, moves), []
    tips = {r: git(repo, "rev-parse", "-q", "--verify", branch.format(row=r), check=False) for rows in files.values() for r in rows}
    for path, rows in sorted(files.items()):
        row, why = final(repo, base, path, {r: tips[r] for r in rows if tips[r]})
        if why:
            out.append(why)
        elif row:
            out += left_behind(repo, base, path, row, {r: t for r, t in tips.items() if t})
        if row and combined and git(repo, "diff", "--name-only", tips[row], combined, "--", path):
            by = git(repo, "log", "-1", "--format=%h %s", f"{base}..{combined}", "--", path)
            out.append(f"{path}: not its final owner {row}'s copy at {tips[row][:12]} (last changed by {by or 'a merge'})")
    return out


def main(argv=None):
    """The command line: OK or the problem lines.

    tags: main, cli, command line, owners, combined, exit code, problems, all at once
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--combined", default="")
    ap.add_argument("--branch", default="row/{row}")
    ap.add_argument("--moves", default="")
    a = ap.parse_args(argv)
    try:
        bad = check(a.repo, a.base, a.combined, a.branch, {m.strip() for m in a.moves.split(",") if m.strip()})
    except (RuntimeError, fntable.FnTableError) as e:
        print(f"owners: {e}")
        return 2
    print("\n".join(bad) or "OK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
