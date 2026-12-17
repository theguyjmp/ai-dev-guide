"""PB17b: cloud.py's assign, claim, result, release and expiry ride the engine's ref transport (ref_transport.py) and
give today's results: an assignment file on harness-cloud, a pushed cloud/<row> queued, a kit release.sh REASON
released, a silent claim expired and offered again. Temp repo, temp bare origin, temp state.

  py -3 tests/test_cloud_refs.py
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RELEASE_SH = HERE.parent / "cloud" / "release.sh"
BASH = shutil.which("bash") or "bash"

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def git(cwd, *a) -> str:
    r = subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {a}: {r.stderr[-400:]}")
    return r.stdout.strip()


def info(row):
    return {"row": row, "deps": [], "previous_branch": None, "must_also_before_commit": ""}


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    origin, repo, sess = root / "origin.git", root / "repo", root / "sess"
    git(root, "init", "-q", "--bare", str(origin))
    git(root, "init", "-q", "-b", "main", str(repo))
    for k, v in (("user.email", "t@t.invalid"), ("user.name", "t")):
        git(repo, "config", k, v)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main", "main:cloud-base")
    home = root / "home"
    (home / "state").mkdir(parents=True)
    os.environ.update(HARNESS_HOME=str(home), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(repo))
    sys.path.insert(0, str(HERE))
    import harness as h  # noqa: E402
    import cloud  # noqa: E402
    import ref_transport  # noqa: E402

    check("cloud.py's refs travel through the engine's one ref transport", isinstance(
        getattr(cloud, "T", None), ref_transport.RefTransport))
    released, queued = [], []
    cloud.release = lambda slot, row, reason: released.append((slot, row, reason))
    cloud.review_dup = lambda sha: ""
    h.queue_sha = lambda slot, row, sha, ts: queued.append((slot, row, sha))
    h.main_spec = lambda: {}
    h.take_row = lambda slot, row, rows, claims, attempts: info(row)
    h.save("claims.json", {str(1000 + i): {"row": r, "ts": 1} for i, r in enumerate(("R1", "R2", "R3"))})
    h.save(cloud.STATE, {"rows": {"R3": {"claim_seen": 1}}})

    cloud.sync_wt()
    for slot, row in ((1000, "R1"), (1001, "R2"), (1002, "R3")):
        cloud.write_assignment(slot, info(row), {})
    cloud.publish("assign R1 R2 R3")
    on_lane = json.loads(git(origin, "show", "harness-cloud:assign/R1.json"))
    check("assign publishes the job file on the lane branch", on_lane["slot"] == 1000
          and on_lane["branch"] == "cloud/R1" and on_lane["base"] == "origin/cloud-base", on_lane)

    git(root, "clone", "-q", "-b", "main", str(origin), str(sess))
    for k, v in (("user.email", "s@t.invalid"), ("user.name", "s")):
        git(sess, "config", k, v)
    claim = git(sess, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "claim")
    git(sess, "push", "-q", "origin", *(f"{claim}:refs/heads/cloud/claim-{r}" for r in ("R1", "R2", "R3")))
    (sess / "r1.txt").write_text("built\n", encoding="utf-8")
    git(sess, "add", "-A")
    git(sess, "commit", "-q", "-m", "R1: built")
    result = git(sess, "rev-parse", "HEAD")
    git(sess, "push", "-q", "origin", "HEAD:refs/heads/cloud/R1")
    git(sess, "reset", "-q", "--hard", "origin/main")
    r = subprocess.run([BASH, str(RELEASE_SH), "R2", "no toolchain"], cwd=str(sess), capture_output=True, text=True)
    check("the kit's release.sh pushes cloud/release-R2", r.returncode == 0, r.stdout + r.stderr)

    out = cloud.collect()
    left = set(cloud.heads())
    check("a pushed cloud/<row> is queued and its refs dropped", queued == [(1000, "R1", result)]
          and "R1" in out["done"] and not {"R1", "claim-R1"} & left, (queued, out, left))
    check("a release ref releases the row with its REASON", (1001, "R2", "cloud: no toolchain") in released
          and not {"release-R2", "claim-R2"} & left, (released, left))
    check("a silent claim expires: released, claim ref freed, row offered again", any(
        s == 1002 and r == "R3" and why.startswith("cloud timeout") for s, r, why in released)
          and out["readd"] == ["R3"] and "claim-R3" not in left, (released, out, left))
    lane = set(git(origin, "ls-tree", "--name-only", "harness-cloud", "assign/").split())
    check("done rows' job files are withdrawn; the offered row's stays", lane == {"assign/R3.json"}, lane)
done()
