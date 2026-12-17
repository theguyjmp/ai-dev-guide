"""dev-plan's fresh_check.py on plan_validate's toy plan, with feasibility's fake agent (no real claude).

Run from the scripts dir:  py -3 -m pytest -q tests/test_fresh_check.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import test_feasibility as tf  # noqa: E402  the one fake feasibility agent
import test_plan_validate as tpv  # noqa: E402  the one toy plan that is PLAN OK
from test_drive import put  # noqa: E402

FRESH = HERE.parents[2] / "dev-plan" / "scripts" / "fresh_check.py"  # dev-plan's done check, run as planners do
IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
# The toy's three rows behind two "now" features, so a feasible plan has 0 misses.
FEATURES = ("| System | Function | When | Source | Notes |\n|---|---|---|---|---|\n"
            "| calc | add and sub | now | x | - |\n| report | report | now | x | - |\n")
FEATURE_MAP = ("| # | System | Function | FUNCTIONS ids |\n|---|---|---|---|\n"
               "| 1 | calc | add and sub | F001, F002 |\n| 2 | report | report | F003 |\n")
MISSING_UNDO = {"files": [], "needs": {"undo": "MISSING"}, "fits": True}


class FreshCheck(tpv.Base):
    def fresh(self, answers, functions=None, prep=True):
        """A committed toy plan whose [harness] asks the fake agent; returns (exit, MISS lines, rows asked)."""
        agent_dir = Path(tempfile.mkdtemp(prefix="fc-agent-"))
        self.addCleanup(shutil.rmtree, agent_dir, ignore_errors=True)
        put(agent_dir / "agent.py", tf.FAKE_AGENT)
        put(agent_dir / "answers.json", json.dumps(answers))
        cmd = json.dumps([sys.executable, (agent_dir / "agent.py").as_posix()])
        repo = self.make(functions, toml_text=tpv.toml(cycles=tpv.OK, entry_lint=tpv.OK)
                         + f"[harness]\nfeasibility_cmd = {cmd}\n")
        if prep:
            put(repo / "prep" / "FEATURES.md", FEATURES)
            put(repo / "spec" / "FEATURE-MAP.md", FEATURE_MAP)
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "plan"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env={**os.environ, **IDENT})
        run = subprocess.run([sys.executable, str(FRESH), str(repo), "--no-run"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=300, check=False)
        self.repo = repo
        calls = agent_dir / "calls.txt"
        asked = sorted(calls.read_text(encoding="utf-8").split()) if calls.is_file() else []
        return run.returncode, [x for x in run.stdout.splitlines() if x.startswith("MISS")], asked

    def test_feasible_plan_is_plan_ok(self):
        self.assertEqual(self.fresh({}), (0, [], ["F002", "F003"]))  # every planned row asked; F001 is proven

    def test_infeasible_row_fails_plan_ok(self):
        code, misses, asked = self.fresh({"F003": MISSING_UNDO})
        self.assertEqual(code, 1)
        self.assertEqual(misses, ["MISS plan: F003: infeasible: needs `undo`: MISSING, "
                                  "no proven or dep row provides it"])
        self.assertEqual(asked, ["F002", "F003"])

    def test_existing_misses_unchanged(self):
        """A plan plan_validate refuses and no feature map: today's misses, and no agent call on that plan."""
        bad = tpv.table(tpv.R1, tpv.R2, tpv.r3(module="ghost"))
        code, misses, asked = self.fresh({"F003": MISSING_UNDO}, functions=bad, prep=False)
        today = subprocess.run([sys.executable, str(tpv.SCRIPTS / "plan_validate.py"), "--repo", str(self.repo)],
                               capture_output=True, text=True, check=False).stdout.splitlines()[:-1]
        self.assertEqual((code, asked), (1, []))
        self.assertTrue(today, "the refused plan has problem lines")
        self.assertEqual(misses, [f"MISS plan: {x.strip()}" for x in today if "critical path" not in x]
                         + ["MISS prep/FEATURES.md has no \"now\" row: run dev-prep first"]
                         + [f"MISS {i} in spec/FUNCTIONS.md has no feature behind it in spec/FEATURE-MAP.md"
                            for i in ("F001", "F002", "F003")])

if __name__ == "__main__":
    unittest.main()
