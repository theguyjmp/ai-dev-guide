"""End to end, the run report over both landing paths (release plan section 3, T2, T3, T5, N65): a tiny drive land
(land.py on test_land's toy repo) and a tiny trunk round write their traces, and `tracereport.py report` reads both.
Drive: F2's gate (lint) is red once on the same branch tip (a flag file outside the tree), then F2 lands: a false
refusal. Trunk: a push refused for its check log, then the same change pushed and verified (row T1): a true refusal.
Every join is on patch_id, so both rows count as proven at their verification.

Usage: py -3 tests/test_report_e2e.py"""
from __future__ import annotations

import json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(HERE.parents[1] / "overhaul-build" / "scripts"))
import tracelog  # noqa: E402
from testcheck import check, done  # noqa: E402

OB = Path(tracelog.__file__).resolve().parent  # the engine's scripts: land.py, test_land's toy, tracereport
DRIVE = r'''
import os, sys
sys.path[:0] = [sys.argv[1], os.path.join(sys.argv[1], "tests")]
import test_land
from test_land import git, write
flag = sys.argv[2]
class Toy(test_land.LandTest):
    def runTest(self): pass
t = Toy()
repo = t.make_repo()
write(repo, {"lint.py": "import os, sys\nflag = %r\nif not os.path.exists(flag):\n    open(flag, 'w').close()\n"
             "    print('lint: flaky')\n    sys.exit(1)\nprint('lint: clean')\n" % flag})
git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "lint: red once")
print(t.land(repo)[:2]); print(t.land(repo)[:2])
print(repo)
'''
TRUNK = r'''
import sys, subprocess
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import trunk as tk
d = Path(sys.argv[2]); repo = d / "repo"; repo.mkdir(parents=True)
def git(*a):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()
git("init", "-q", "-b", "main"); (repo / "README").write_text("x\n"); git("add", "-A"); git("commit", "-qm", "root")
root = git("rev-parse", "HEAD"); git("branch", "integ"); git("branch", "verified")
git("checkout", "-q", "--detach", root); (repo / "t.txt").write_text("t1\n"); git("add", "-A"); git("commit", "-qm", "T1")
a = git("rev-parse", "HEAD")
t = tk.Trunk(repo, d / "state" / "trunk", d / "events.jsonl")
print(t.push(a, root, f"CHECKED {a} x\n", rows=("T1",)))
print(t.push(a, root, f"CHECKED {a} {t.patch_id(root, a)}\nGATES OK\n", rows=("T1",)))
print(t.verify(lambda sha: True).verified == a)
'''

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    d = subprocess.run([sys.executable, "-c", DRIVE, str(OB), str(tmp / "lint.flag")], capture_output=True, text=True,
                       timeout=900)
    check("the drive side lands F2 after one red gate on the same tip", d.returncode == 0, d.stderr[-800:])
    repo = Path(d.stdout.strip().splitlines()[-1])
    r = subprocess.run([sys.executable, "-c", TRUNK, str(HERE), str(tmp / "trunk")], capture_output=True, text=True,
                       timeout=300)
    check("the trunk side refuses one push, takes the same change and verifies it", r.returncode == 0
          and r.stdout.strip().splitlines()[-1] == "True", r.stdout + r.stderr[-800:])
    rep = subprocess.run([sys.executable, str(OB / "tracereport.py"), "report", "--repo", str(repo), "--trace",
                          str(repo / ".overhaul" / "log.jsonl"), "--trace", str(tmp / "trunk" / "events.jsonl"),
                          "--json"], capture_output=True, text=True)
    j = json.loads(rep.stdout) if rep.returncode == 0 else {}
    check("the report reads both traces: F2 and T1 proven, 8.0 rows an hour", sorted(j.get("proven", ())) == ["F2", "T1"]
          and j.get("proven_per_h") == 8.0, rep.stdout[-600:] + rep.stderr[-400:])
    false = [(f["row"], f["step"]) for f in j.get("false_refusals", ())]
    check("1 of the 2 refusals is false: F2's gate, red then green on the same change", j.get("refusals") == 2
          and false == [("F2", "gate")], (j.get("refusals"), false))
done()
