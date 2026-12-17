"""TG15e (function-tags.md 8d): supervise's plan-fix and merge agents and feasibility's agent name their launch row
through spawn_env, over whatever row the calling shell carries. spawn_env is faked through launch_seam (its owner,
TG13p, is the seam); no real claude starts.

Run from the scripts dir:  py -3 -m pytest -q tests/test_spawn_rows.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import drive
import feasibility
import launch_seam
import supervise

SHELL_ROW = {"OVERHAUL_LAUNCH": "manager", "OVERHAUL_ROLE": "manager"}


def fake_spawn_env(calls: list):
    def spawn_env(launch, role):
        calls.append((launch, role))
        return {"OVERHAUL_LAUNCH": launch, "OVERHAUL_ROLE": str(role)}
    return spawn_env


class Done:
    """A child that has already exited 0."""
    returncode = 0

    def poll(self):
        return 0


class SpawnRows(unittest.TestCase):
    def setUp(self):
        self.calls: list = []
        patches = [mock.patch.object(launch_seam, "spawn_env", fake_spawn_env(self.calls)),
                   mock.patch.dict(os.environ, {**SHELL_ROW, "DISABLE_PROMPT_CACHING": "1"})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_plan_fix_agents_carry_the_plan_fix_row(self):
        envs = []
        sup = mock.Mock(parallel=2, agent_timeout_s=60.0)
        sup.claude.return_value = ["claude"]
        sup.env.return_value = {**os.environ, "KEEP": "1"}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(drive, "spawn", lambda cmd, cwd, out, env: envs.append(env) or Done()), \
                mock.patch.object(supervise, "POLL_S", 0):
            w = Path(d)
            supervise.Supervisor.agents(sup, [("fix-A", w, w / "a.md", w / "a.json", "m"),
                                              ("merge", w, w / "b.md", w / "b.json", "m")])
        self.assertEqual(self.calls, [("plan-fix", launch_seam.Role.PLAN_FIX)] * 2)
        self.assertEqual([(e["OVERHAUL_LAUNCH"], e["OVERHAUL_ROLE"], e["KEEP"]) for e in envs],
                         [("plan-fix", "plan_fix", "1")] * 2)

    def test_feasibility_agent_carries_the_feasibility_row(self):
        env = feasibility.agent_env(["claude", "-p", "--strict-mcp-config"])
        self.assertEqual(self.calls, [("feasibility", launch_seam.Role.FEASIBILITY)])
        self.assertEqual((env["OVERHAUL_LAUNCH"], env["OVERHAUL_ROLE"]), ("feasibility", "feasibility"))
        self.assertNotIn("DISABLE_PROMPT_CACHING", env)  # prompt caching still never disabled

    def test_a_custom_feasibility_command_names_its_row_too(self):
        env = feasibility.agent_env(["py", "fake_agent.py"])
        self.assertEqual(env["OVERHAUL_LAUNCH"], "feasibility")


if __name__ == "__main__":
    unittest.main()
