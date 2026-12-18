"""Stand-in for land.py in test_drive.py: land.py's lock protocol, a merge, state.json and log.jsonl lines."""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import fntable  # copied beside this fake by the toy: the one FUNCTIONS reader

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--fn", required=True)
ap.add_argument("--main", default="main")
ap.add_argument("--polish", action="store_true")
ap.add_argument("--stack", default="")
ap.add_argument("--parallel", action="store_true")
ap.add_argument("--target-dir", default="")
a = ap.parse_args()
repo = Path(a.repo)
(repo / ".overhaul").mkdir(parents=True, exist_ok=True)
(repo / ".overhaul" / "land-argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
scenario = json.loads((Path(__file__).resolve().parent.parent / "scenario.json").read_text(encoding="utf-8"))
seq = scenario.get(a.fn, {}).get("land") or ["ok"]  # the Nth land of a function uses entry N, the last repeats
counter = repo / ".overhaul" / f"land-count-{a.fn}.txt"
calls = int(counter.read_text(encoding="utf-8")) + 1 if counter.exists() else 1
counter.write_text(str(calls), encoding="utf-8")
mode = seq[min(calls, len(seq)) - 1]
lock, end = repo / ".overhaul" / "lock", time.monotonic() + 5
while True:  # like land.py: O_EXCL create, wait a little, else one reason line
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, f"land.py pid {os.getpid()} since now\n".encode())
        os.close(fd)
        break
    except FileExistsError:
        if time.monotonic() > end:
            print("lock held: .overhaul/lock (" + lock.read_text().strip() + ")")
            sys.exit(1)
        time.sleep(0.1)


def log(event, detail):
    with (repo / ".overhaul" / "log.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": "now", "fn": a.fn, "event": event, "detail": detail}) + "\n")


def git(*args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def git_out(*args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


try:
    if mode == "green_before":
        log("land_fail", "acceptance already green before change")
        print(a.fn + ": acceptance already green before change")
        sys.exit(1)
    if mode == "conflict":  # main moved under the branch: land.py logs its own land_fail and prints the reason
        log("land_fail", f"merge conflict merging {a.main} into fn/{a.fn}")
        print(f"merge conflict merging {a.main} into fn/{a.fn}")
        sys.exit(1)
    if mode == "flake":  # its red test fails on clean main too: land.py's main-flake reason
        why = (f"main flake: test=tests/acceptance/test_f1.py::test_add path=src/alpha/f1.py module=alpha fails on "
               f"clean main 0123456789ab too (run 1/3); on the merged tree: regression: proven F1")
        log("land_fail", why)
        print(why)
        sys.exit(1)
    if mode == "timeout":  # over [harness] land_timeout_min: land.py's land_timeout line and reason
        why = ("land timeout: over 20 min ([harness] land_timeout_min); slowest test "
               "tests/acceptance/test_f1.py::test_add (1500s): split it or move it to [harness] heavy_tests")
        log("land_timeout", why)
        print(why)
        sys.exit(1)
    if mode == "die":  # exits without writing its own log line
        print(a.fn + ": land died")
        sys.exit(1)
    if mode == "slow":
        time.sleep(1.5)  # a long land keeps the lock this long
    git("merge", "--no-edit", "fn/" + a.fn)
    if a.polish:  # no FUNCTIONS row, no state.json entry
        log("polish_land_ok", "landed")
        print("landed " + a.fn)
        sys.exit(0)
    spec = repo / "spec" / "FUNCTIONS.md"
    text = re.sub(r"^(\| " + re.escape(a.fn) + r" \|.*)\| planned \|[ \t]*$", r"\1| proven |",
                  spec.read_text(encoding="utf-8"), flags=re.M)
    spec.write_text(text, encoding="utf-8", newline="\n")
    git("add", "spec/FUNCTIONS.md")
    # as land.py's advance: the land commit made off the ref, then main moved to it marked OVERHAUL_LAND_WRITE, the
    # one mark the main guard reads as writer land (judge-files J1, the fix-10 ruling)
    old = git_out("rev-parse", "HEAD")
    new = git_out("commit-tree", git_out("write-tree"), "-p", old, "-m", f"land {a.fn}: proven")
    subprocess.run(["git", "update-ref", "refs/heads/main", new, old], cwd=repo, check=True, capture_output=True,
                   env={**os.environ, "OVERHAUL_LAND_WRITE": new})
    sp = repo / ".overhaul" / "state.json"
    st = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"cycle": 0, "functions": {}, "proven_history": []}
    st["functions"].setdefault(a.fn, {})  # the row's state is the cell written above; the record keeps the stage
    st["proven_history"].append(["now", sum(r.status == "proven" for r in fntable.read(text).rows)])
    sp.write_text(json.dumps(st), encoding="utf-8")
    log("land_ok", "landed")
    print("landed " + a.fn)
finally:
    lock.unlink(missing_ok=True)
