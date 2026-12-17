"""M5c (parallel-build-core section 4): fleet-train's selection on replay-shaped pushes (fixtures/select_replay).
golden.json holds what today's code selects per push: finish's pinned test files and crate scope, pick-accept's
owner tests. It is recorded by the old code (`--record`) in the step's first commit; once the old bodies are deleted,
finish and pick-accept select through affected.affected, and each recorded set must be a subset of theirs.

  py -3 tests/test_select_replay.py [--record]
"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures" / "select_replay"
sys.path.append(str(HERE.parents[2] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def g(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write(repo: Path, files: dict) -> None:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8", newline="\n")


def build(repo: Path, fx: dict) -> dict:
    """One repo: a base branch per tree, a branch per push off its tree; {push id: (base sha, head sha)}."""
    g(repo, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        g(repo, "config", k, v)
    g(repo, "commit", "-q", "--allow-empty", "-m", "root")
    bases = {}
    for name, files in fx["trees"].items():
        g(repo, "checkout", "-q", "-B", f"tree-{name}", "main")
        g(repo, "rm", "-rqf", "--ignore-unmatch", ".")
        write(repo, files)
        g(repo, "add", "-A")
        g(repo, "commit", "-q", "-m", f"tree {name}")
        bases[name] = g(repo, "rev-parse", "HEAD")
    out = {}
    for p in fx["pushes"]:
        g(repo, "checkout", "-q", "-B", p["id"], bases[p["tree"]])
        for old, new in p.get("move", []):
            g(repo, "mv", old, new)
        write(repo, p.get("write", {}))
        g(repo, "add", "-A")
        g(repo, "commit", "-q", "-m", p["id"])
        out[p["id"]] = (bases[p["tree"]], g(repo, "rev-parse", "HEAD"))
    return out


def old_selection(f, h, repo: Path, base: str, head: str) -> dict:
    """Today's three selectors on base..head, as finish (three-dot, renames' old sides) and pick-accept (two-dot,
    no renames) read the change."""
    g(repo, "checkout", "-q", "--detach", head)
    files = f.changed(repo, base)
    flat = g(repo, "diff", "--name-only", "--no-renames", base, head).split()
    return {"pins": f.pinned_tests(repo, files), "pkgs": f.scope_pkgs(files),
            "owner": h.owner_tests(h.parse_spec(g(repo, "show", f"{base}:spec/FUNCTIONS.md")), flat)}


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    repo = root / "repo"
    repo.mkdir()
    os.environ.update(HARNESS_HOME=str(root / "home"), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(repo),
                      HARNESS_STACK="rust", HARNESS_CRATE="app")
    (root / "home" / "state").mkdir(parents=True)
    sys.path.insert(0, str(HERE.parent))
    import finish as f  # noqa: E402
    h = f.h
    fx = json.loads((FIX / "pushes.json").read_text(encoding="utf-8"))
    pushes = build(repo, fx)
    old = {pid: old_selection(f, h, repo, *bh) for pid, bh in pushes.items()}
    if sys.argv[1:] == ["--record"]:
        (FIX / "golden.json").write_text(json.dumps(old, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"recorded {len(old)} pushes")
        sys.exit(0)
    golden = json.loads((FIX / "golden.json").read_text(encoding="utf-8"))
    check("golden.json has one record per fixture push", golden.keys() == pushes.keys(), sorted(golden))
    for pid in pushes:
        check(f"{pid}: golden.json is today's selection", golden[pid] == old[pid], golden[pid], old[pid])

done()
