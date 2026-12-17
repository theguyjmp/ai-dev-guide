"""A queued row's carried and absorbed rows, read by git (the cloud collector's queue_clean): carried_rows names the
rows whose unlanded commits a branch carries, by subject; absorbs_unverified refuses an absorbed row the branch does
not carry; queue_clean records an entry's absorbs and keeps them on a resubmit. The live cases of the deleted train's
test_carried_hold.py (ruling H3, N53), assertions unchanged. Temp state and a fixture git repo.

  py -3 tests/test_carried_rows.py
"""
from __future__ import annotations

import os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-carried-rows-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def git(*a):
    return subprocess.run(["git", *a], cwd=str(h.REPO), capture_output=True, text=True, check=True).stdout.strip()


h.REPO.mkdir(parents=True, exist_ok=True)
h.ST.mkdir(parents=True, exist_ok=True)
git("init", "-q", "-b", "main")
git("config", "user.email", "t@t")
git("config", "user.name", "t")
(h.REPO / "a.txt").write_text("0")
git("add", "-A")
git("commit", "-q", "-m", "base")
shas = {}
for row, parent, f in (("R1", "main", "r1.txt"), ("R2", "R1", "r2.txt"), ("R3", "main", "r3.txt")):
    git("checkout", "-q", "-B", row, parent)
    (h.REPO / f).write_text(row)
    git("add", "-A")
    git("commit", "-q", "-m", f"{row}: work")
    shas[row] = git("rev-parse", "HEAD")
git("checkout", "-q", "main")
planned = {"R1": {"status": "planned"}, "R2": {"status": "planned"}, "R3": {"status": "planned"}}
h.main_spec = lambda: planned
q = lambda *rs: [{"row": r, "sha": shas[r]} for r in rs]
check("carried rows read from subjects", h.carried_rows(q("R2")[0], planned) == {"R1"})
# an integration row absorbs rows on purpose: INT merges CLEAN-k (neither queued, claimed nor proven) and adds spec
# row R9
git("checkout", "-q", "-b", "CLEAN-k", "main")
(h.REPO / "k.txt").write_text("k")
git("add", "-A")
git("commit", "-q", "-m", "CLEAN-k: work")
git("branch", "h/CLEAN-k", "HEAD")
git("checkout", "-q", "-b", "int", "main")
git("merge", "-q", "--no-ff", "-m", "Merge CLEAN-k into int", "CLEAN-k")
(h.REPO / "spec").mkdir(exist_ok=True)
(h.REPO / "spec" / "FUNCTIONS.md").write_text("| id | phase | module | deps | entry | acceptance | status | files |" + chr(10)
                                           + "|---|---|---|---|---|---|---|---|" + chr(10)  # the one reader: a header
                                           + "| R9 | 1 | m | - | cli | tests/acceptance/r9.rs::t_r9 | planned | r9.txt |" + chr(10)
                                           + "| R10 | 1 | m | - | cli | tests/acceptance/r10.rs::t_r10 | proven | r10.txt |" + chr(10))
git("add", "-A")
git("commit", "-q", "-m", "R9: work")
int_sha = git("rev-parse", "HEAD")
git("checkout", "-q", "main")
spec9 = h.parse_spec(git("show", f"{int_sha}:spec/FUNCTIONS.md"))
check("fixture spec row parses", "R9" in spec9, spec9)
check("absorbed rows verified by git", h.absorbs_unverified(int_sha, ["CLEAN-k", "R9"]) == [])
check("a row the branch does not carry is unverified", h.absorbs_unverified(int_sha, ["R7"]) == ["R7"])
h.save("queue.json", [])
h.queue_clean("int", int_sha, 1, absorbs=["CLEAN-k", "R9"])
h.queue_clean("int", int_sha, 1)
check("clean-submit --absorbs is recorded and kept on resubmit", h.load("queue.json", [])[0].get("absorbs") == ["CLEAN-k", "R9"])
done()
