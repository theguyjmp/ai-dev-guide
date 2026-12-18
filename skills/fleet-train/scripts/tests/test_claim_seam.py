"""A project's claim-time check (harness.toml [seams] claim_check, claim_seam.py) runs inside `claim`'s state lock:
two slots claiming rows that edit the same file at once, exactly one wins; the check is asked while the lock is held,
by the holder's pid; a refused row is skipped for the next; a check that fails admits nothing; no seam, no change.
The fake project check below keeps no lock of its own: only the harness's one lock makes its check-and-record atomic.
Temp repo and state only.

  py -3 tests/test_claim_seam.py
"""
from __future__ import annotations

import argparse, io, json, os, subprocess, sys, tempfile, threading
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

FAKE = r'''import json, os, sys, time
from pathlib import Path
home = Path(sys.argv[1])
held = (home / "state" / "state.lock").read_text().split()[:1] == [os.environ.get("HARNESS_LOCK_HOLDER")]
ask = json.load(sys.stdin)
if not held or ask.get("version") != 1:
    sys.exit("claim check: the state lock is not held by HARNESS_LOCK_HOLDER")
files = {"R1": ["x.rs"], "R2": ["x.rs"], "R3": ["y.rs"]}
led = home / "owners.json"
owners = json.loads(led.read_text()) if led.exists() else {}
time.sleep(0.4)  # widen the window: a check outside the lock lets both claims through
row, refused = None, []
for r in ask["rows"]:
    clash = [f for f in files[r] if owners.get(f, r) != r]
    if clash:
        refused.append({"row": r, "why": f"{clash[0]} is owned by {owners[clash[0]]}"})
    elif row is None:
        row = r
        owners.update({f: r for f in files[r]})
led.write_text(json.dumps(owners))
(home / "asks.jsonl").open("a").write(json.dumps(ask) + "\n")
print(json.dumps({"version": 1, "row": row, "refused": refused}))
'''


class ByThread(io.TextIOBase):
    """sys.stdout per thread: each racing claim's printed JSON apart (redirect_stdout is process-wide)."""

    def __init__(self, real):
        self.real, self.local = real, threading.local()

    def write(self, s):
        return (getattr(self.local, "buf", None) or self.real).write(s)


sys.stdout = OUT = ByThread(sys.stdout)


def claim(h, slot) -> str:
    OUT.local.buf = io.StringIO()
    try:
        h.cmd_claim(argparse.Namespace(slot=slot, wait=0))
    except SystemExit as e:
        return f"exit {e.code}"
    finally:
        got, OUT.local.buf = OUT.local.buf.getvalue(), None
    return got


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    home, repo = root / "home", root / "repo"
    (home / "state").mkdir(parents=True)
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    os.environ.update(HARNESS_HOME=str(home), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(repo))
    (home / "fake_check.py").write_text(FAKE, encoding="utf-8")
    sys.path.insert(0, str(HERE))
    import harness as h  # noqa: E402
    row = {"module": "m", "entry": "e", "deps": [], "tests": [], "file_list": []}
    rows = {"R1": dict(row), "R2": dict(row), "R3": dict(row)}
    offered = ["R1", "R2"]
    h.main_spec = lambda: rows
    h.frontier = lambda rows, claims, queue, attempts: [r for r in offered if r not in {c["row"] for c in claims.values()}]
    h.ensure_wt = lambda slot, branch, base: root / "wt" / str(slot)
    h.env_for = lambda slot: {}
    toml = home / "harness.toml"

    def reset(seam=True):
        for f in ("claims.json", "attempts.json"):
            (home / "state" / f).unlink(missing_ok=True)
        for f in ("owners.json", "asks.jsonl"):
            (home / f).unlink(missing_ok=True)
        cmd = f'"{sys.executable}" fake_check.py "{home}"'.replace("\\", "/")
        toml.write_text(f"[seams]\nclaim_check = '{cmd}'\n" if seam else "", encoding="utf-8")

    reset()
    gate, got = threading.Barrier(2), {}

    def racer(slot):
        gate.wait()
        got[slot] = claim(h, slot)

    ts = [threading.Thread(target=racer, args=(s,)) for s in (1, 2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    held = {c["row"] for c in h.load("claims.json", {}).values()}
    check("two concurrent claims of rows sharing a file: exactly one wins", len(held) == 1, (held, got))
    asks = [json.loads(x) for x in (home / "asks.jsonl").read_text().splitlines()] if (home / "asks.jsonl").exists() else []
    check("the check is asked once per claim, inside the lock (it verified the holder's pid)",
          len(asks) == 2 and all(a["lane"] == "desk" for a in asks), asks)
    check("the losing slot gets no row", sum('"row": null' in v or "frontier empty" in v for v in got.values()) == 1, got)

    reset()
    offered[:] = ["R1", "R2", "R3"]
    h.save("claims.json", {"1": {"row": "R1", "ts": h.now(), "branch": "h/R1-s1"}})
    (home / "owners.json").write_text(json.dumps({"x.rs": "R1"}))
    out = claim(h, 2)
    check("a refused row is skipped: the next row the check admits is taken", '"row": "R3"' in out, out)
    ev = [json.loads(x) for x in (home / "state" / "events.jsonl").read_text().splitlines()]
    check("a refusal is an event naming the row and why", any(e.get("event") == "claim_refused" and e.get("row") == "R2"
                                                              and "x.rs" in e.get("why", "") for e in ev), ev[-3:])

    reset()
    (home / "fake_check.py").write_text("import sys; sys.exit('boom')\n", encoding="utf-8")
    out = claim(h, 3)
    check("a check that fails admits nothing (fails closed)", "exit" in out and h.load("claims.json", {}) == {}, out)

    reset(seam=False)
    out = claim(h, 4)
    check("no seam configured: the first frontier row is claimed as before", '"row": "R1"' in out, out)
done()
