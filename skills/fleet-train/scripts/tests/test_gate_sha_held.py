"""PB18v on gate_sha.py: `judge` runs `held_run` only at a GREEN round, its outcome never changing the verdict; the
round's Landing (the prefix rows by `own_proof` over VERDICT_RUN, the held run's rows) is what `--bookkeep` writes as
the verifier's cells commit on the trunk head.

Usage: py -3 tests/test_gate_sha_held.py"""
from __future__ import annotations

import os, subprocess, sys, tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="fleet-gate-held-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gate_sha as g  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

h = g.h
A, B = "tests/acceptance/a.rs::test_a", "tests/acceptance/b.rs::test_b"
SPEC = f"""# Functions

| id | phase | module | deps | entry | files | status | acceptance |
|---|---|---|---|---|---|---|---|
| F01 | 1 | a | - | cli:x | a.rs | planned | {A} |
| F02 | 1 | a | - | cli:y | a.rs | {{s2}} | {B} |
"""
h.ST.mkdir(parents=True, exist_ok=True)
(h.TRAIN / "spec").mkdir(parents=True, exist_ok=True)
(h.TRAIN / h.SPEC).write_text(SPEC.format(s2="held"), encoding="utf-8")
g.checkout = lambda sha: None
h.desk.offload = lambda h_: False
h.batch_review = lambda merged, cwd=None, base="main": []
h.known_red_tests = lambda: set()
h.event = lambda *a, **k: None
g.prefix_rows = lambda sha, base: ("F01",)
g.base_spec = lambda base: h.parse_spec(SPEC.format(s2="held"))
held_calls, verdict = [], {"ok": True}


def gate(new_rows, rows, quick=False):
    h.VERDICT_RUN.clear()
    h.VERDICT_RUN["cand"] = h.TestRun(frozenset({A}))
    return (verdict["ok"], [] if verdict["ok"] else [A], "")


def held_run(rows, deps):
    held_calls.append(sorted(r for r, x in rows.items() if x["status"] == "held"))
    return h.HeldRun({"F02": (B,)}, h.TestRun(), h.Landing(("F02",), ("F02",)))


h.gate, h.held_run = gate, held_run
h.git = lambda *a, **k: type("R", (), {"stdout": "cand", "returncode": 0})()
code, _ = g.judge("cand", "base")
check("a GREEN round stays GREEN whatever the held run found", code == g.GREEN)
check("the held run reads the gated tree's held rows", held_calls == [["F02"]], held_calls)
landing = g.round_landing("cand")
check("the round's Landing: the prefix row proved over VERDICT_RUN, the held row by its run",
      landing is not None and landing.proven == ("F01", "F02"), landing)
verdict["ok"] = False
code, _ = g.judge("red", "base")
check("a RED round runs no held row and records no landing", code == g.RED and len(held_calls) == 1
      and g.round_landing("red") is None)

repo = TMP / "cells"
repo.mkdir()
run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e.invalid", *a],
                                check=True, capture_output=True, text=True).stdout.strip()
run("init", "-q", "-b", "main")
(repo / "spec").mkdir()
(repo / h.SPEC).write_text(SPEC.format(s2="held"), encoding="utf-8")
run("add", "-A")
run("commit", "-qm", "root")
head = run("rev-parse", "HEAD")
new = g.bookkeep("cand", head, repo)
cells = {r: x["status"] for r, x in h.parse_spec(run("show", f"{new}:{h.SPEC}")).items()} if new else {}
check("--bookkeep writes the round's cells on the head", cells == {"F01": "proven", "F02": "proven"}, cells)
check("its subject is verifier: proven, naming the proven ids", run("log", "-1", "--format=%s", new) ==
      "verifier: proven F01 F02")
check("a round with no landing writes nothing", g.bookkeep("red", head, repo) == "")
done()
