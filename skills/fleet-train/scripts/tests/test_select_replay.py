"""M5c (parallel-build-core section 4): fleet-train's selection on replay-shaped pushes (fixtures/select_replay).
golden.json holds what the old code (finish.pinned_tests and scope_pkgs, harness.owner_tests, deleted by M5c) selected
per push, recorded in the step's first commit; finish and pick-accept now select through affected.affected, and
each recorded set is a subset of theirs (the old-behaviour test), the crate scope included.

  py -3 tests/test_select_replay.py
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


def new_selection(f, h, repo: Path, base: str, head: str) -> dict:
    """finish's and pick-accept's selection through affected on base..head."""
    g(repo, "checkout", "-q", "--detach", head)
    sel = f.selection(repo, base)
    return {"tests": set(sel.tests), "pkgs": sel.pkgs, "pick": set(h.pick_tests(base, head))}


def covers(new_pkgs, old_pkgs: str) -> bool:
    """The new crate scope holds the old one: the whole workspace (None) holds every package."""
    return new_pkgs is None or set(old_pkgs.split()[1::2]) <= set(new_pkgs.split()[1::2])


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
    golden = json.loads((FIX / "golden.json").read_text(encoding="utf-8"))
    check("golden.json has one record per fixture push", golden.keys() == pushes.keys(), sorted(golden))
    for pid, (base, head) in pushes.items():
        new, old = new_selection(f, h, repo, base, head), golden[pid]
        check(f"{pid}: finish runs every test file today's pins ran", set(old["pins"]) <= new["tests"],
              old["pins"], sorted(new["tests"]))
        check(f"{pid}: finish's crate scope holds today's", covers(new["pkgs"], old["pkgs"]), old["pkgs"], new["pkgs"])
        check(f"{pid}: pick-accept runs every owner test today's ran", set(old["owner"]) <= new["pick"],
              old["owner"], sorted(new["pick"]))
    check("geo-shared: a row whose files cell names the changed file runs though its module is not in the closure",
          "tests/acceptance/x1.rs::x1" in new_selection(f, h, repo, *pushes["geo-shared"])["pick"])
    check("the deleted selectors are gone: finish.pinned_tests, finish.scope_pkgs, harness.owner_tests",
          not any(hasattr(m, n) for m, n in ((f, "pinned_tests"), (f, "scope_pkgs"), (h, "owner_tests"))))

done()
