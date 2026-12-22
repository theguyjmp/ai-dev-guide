"""card.py: only done fills the bar, blocked-on counts as waiting, every task counted once, a quiet code step alerts.

  py -3 tests/test_card.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import card  # noqa: E402

NOW = 1_000_000.0
TASKS = {"F1": "done", "F2": "done", "F3": "blocked", "F4": "coding", "F5": "pushed", "F6": "queued",
         "F7": "not_briefed", "F8": "ended"}


def state(**kw):
    return {"run": "r1", "step": "code", "started": NOW - 5 * 3600, "tasks": TASKS, "backs": [NOW - 600]} | kw


class Card(unittest.TestCase):
    def test_only_done_fills_the_bar(self):
        out = card.fields(state(), NOW)
        self.assertEqual(out["progress"], [2, 8])
        self.assertIn("2 done, 1 blocked-on, 2 coding, 3 not launched of 8", out["headline"])
        self.assertEqual((out["health"], out["alerts"], out["quiet_ok"]), ("green", [], True))

    def test_a_quiet_code_step_with_agents_out_alerts(self):
        out = card.fields(state(backs=[NOW - 3 * 3600]), NOW)
        self.assertEqual(out["health"], "amber")
        self.assertTrue(out["headline"].startswith("Slow: no hand-back for 3h00m"))
        self.assertEqual(out["alerts"][0]["key"], "aao-stalled")

    def test_no_alert_outside_the_code_step_or_with_no_agents_out(self):
        self.assertEqual(card.fields(state(step="combine", backs=[]), NOW)["health"], "green")
        idle = {k: v for k, v in TASKS.items() if v not in ("coding", "pushed")}
        self.assertEqual(card.fields(state(tasks=idle, backs=[]), NOW)["health"], "green")

    def test_launchable_tasks_with_free_slots_and_no_launch_alert_with_the_cause(self):
        idle = {"capacity": 6, "launches": [NOW - 700]}
        out = card.fields(state(hold="contracts are reopened", **idle), NOW)
        self.assertEqual((out["health"], out["alerts"][0]["key"]), ("amber", "aao-launch-stall"))
        self.assertIn("contracts are reopened", out["alerts"][0]["text"])
        for calm in ({"launches": [NOW - 500]}, {"capacity": 2}, {"touched": ["F6", "F7", "F8"]}, {"step": "combine"}):
            self.assertEqual(card.fields(state(**(idle | calm)), NOW)["alerts"], [], calm)

    def test_an_unknown_state_is_refused(self):
        with self.assertRaises(ValueError):
            card.split({"F1": "almost"})

    def test_an_unreadable_state_file_is_a_red_card(self):
        path = Path(tempfile.mkdtemp(prefix="aao-card-")) / "run.json"
        path.write_text(json.dumps(state(tasks={"F1": "almost"})), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            card.main([str(path), "--now", str(NOW)])
        self.assertEqual(json.loads(out.getvalue())["health"], "red")


if __name__ == "__main__":
    unittest.main()
