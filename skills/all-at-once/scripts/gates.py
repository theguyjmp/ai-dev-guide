#!/usr/bin/env python3
"""gates.py: the product's own gate tests on a candidate head, before any pre-check or blind check.

  py -3 gates.py --repo R [--skip acceptance,property] [--stall 300] [--wall 1800] [--fresh]

Runs every overhaul.toml [commands] entry without a `{...}` placeholder (test, lint, dup, literals, shape, cycles,
entry_lint and any project gate), except the --skip names, from the repo root, each through testrun.run (the one
test runner, so a hang is red `Hung`). The tree must be clean: a dirty tree is refused, since its sha would not name
what ran. A result is cached per (head sha, gate code version) in .overhaul/gates/<sha>-<version>.json, written only
if the head did not move meanwhile; --fresh ignores the cache. A run where no gate ran fails closed.
Prints one `RED <name>: <last line>` per failing gate, then `GATES PASS <n>` (exit 0) or `GATES FAIL <names>` (1).
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import testrun  # noqa: E402  beside this script: the one test runner

DEFAULT_SKIP = ("acceptance",)
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def git(repo, *args):
    """stdout of a git command in repo, stripped.

    tags: git, run, command, sha, status, stdout, subprocess
    """
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False).stdout.strip()


def gate_commands(repo, skip):
    """{name: command} of overhaul.toml [commands] that run on the whole tree (no placeholder), minus skip.

    tags: overhaul.toml, commands, gates, read, toml, placeholder, skip
    """
    cfg = tomllib.loads((Path(repo) / "overhaul.toml").read_text(encoding="utf-8"))
    cmds = cfg.get("commands", {})
    return {k: v for k, v in cmds.items() if isinstance(v, str) and not PLACEHOLDER.search(v) and k not in skip}


def version(repo):
    """A short hash of the gate code: this script, testrun.py and the repo's overhaul.toml.

    tags: version, hash, cache key, gate code, overhaul.toml
    """
    h = hashlib.sha256()
    for p in (Path(__file__), Path(testrun.__file__), Path(repo) / "overhaul.toml"):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def run_gates(repo, skip=DEFAULT_SKIP, stall=300.0, wall=1800.0, fresh=False):
    """(ok, {name: last line or ''}, cached) for the repo's clean head; refuses a dirty tree.

    tags: gates, gate tests, run, cache, sha, clean tree, fail closed, testrun, hung
    """
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("REFUSED the tree is dirty: commit first, so the head sha names what the gates ran on")
    sha = git(repo, "rev-parse", "HEAD")
    cache = Path(repo) / ".overhaul" / "gates" / f"{sha}-{version(repo)}.json"
    if cache.is_file() and not fresh:
        rec = json.loads(cache.read_text(encoding="utf-8"))
        return rec["ok"], rec["red"], True
    cmds = gate_commands(repo, skip)
    red = {}
    for name, cmd in cmds.items():
        res = testrun.run(cmd, cwd=repo, stall=stall, wall=wall)
        if res.code != 0:
            red[name] = f"HUNG {res.hung}" if res.hung else (res.lines[-1] if res.lines else f"exit {res.code}")
    ok = bool(cmds) and not red
    if not cmds:
        red["(none)"] = "no gate command ran"
    if git(repo, "rev-parse", "HEAD") == sha:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"sha": sha, "ok": ok, "red": red, "ran": sorted(cmds)}), encoding="utf-8")
    return ok, red, False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--skip", default=",".join(DEFAULT_SKIP))
    ap.add_argument("--stall", type=float, default=300.0)
    ap.add_argument("--wall", type=float, default=1800.0)
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args(argv)
    ok, red, cached = run_gates(a.repo, tuple(s for s in a.skip.split(",") if s), a.stall, a.wall, a.fresh)
    for name, last in red.items():
        print(f"RED {name}: {last[:200]}")
    note = " (cached)" if cached else ""
    n = len(gate_commands(a.repo, tuple(a.skip.split(","))))
    print(f"GATES PASS {n}{note}" if ok else f"GATES FAIL {', '.join(red)}{note}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
