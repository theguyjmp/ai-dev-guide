"""PB4: the train's frontier and cloud assign decide readiness through the engine's dep-state owner (stack.py):
a held row is never offered, a held dep never admits, a queued dep stacks, and cloud reads origin's proven."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-depstate-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import cloud  # noqa: E402
import harness as h  # noqa: E402


def spec(**status):
    """{row: row dict}: R1 <- R2 <- R3 (each needs the one before), statuses given, one module each."""
    deps = {"R1": [], "R2": ["R1"], "R3": ["R2"]}
    return {r: {"id": r, "status": s, "deps": deps[r], "module": r.lower(), "file_list": [f"{r}.rs"]}
            for r, s in status.items()}


class Frontier(unittest.TestCase):
    def setUp(self):
        h.ST.mkdir(parents=True, exist_ok=True)
        for f in ("held-rows.txt", "priority.json", "batch.json"):
            (h.ST / f).unlink(missing_ok=True)

    def front(self, rows, queue=()):
        return h.frontier(rows, {}, [{"row": q} for q in queue], {})

    def test_today_s_rows(self):
        self.assertEqual(self.front(spec(R1="planned", R2="planned", R3="planned")), ["R1"])
        self.assertEqual(self.front(spec(R1="proven", R2="planned", R3="planned")), ["R2"])
        self.assertEqual(self.front(spec(R1="proven", R2="planned", R3="planned"), queue=["R2"]), ["R3"])
        self.assertEqual(self.front(spec(R1="deferred", R2="proven", R3="planned")), ["R3"])

    def test_a_held_row_is_never_listed_and_never_admits(self):
        self.assertEqual(self.front(spec(R1="held", R2="planned", R3="planned")), [])
        self.assertEqual(self.front(spec(R1="held", R2="planned", R3="planned"), queue=["R1"]), [])


class CloudAssign(unittest.TestCase):
    def test_proven_is_read_from_origin_not_main(self):
        main = spec(R1="proven", R2="planned", R3="planned")
        ok = cloud.deps_on_origin(spec(R1="planned", R2="planned", R3="planned"), main, [])
        self.assertFalse(ok("R2"))  # proven on main, not yet on origin/cloud-base: the session would branch without it
        self.assertTrue(cloud.deps_on_origin(main, main, [])("R2"))
        ready = cloud.deps_on_origin(spec(R1="planned", R2="planned", R3="planned"), main, [{"row": "R1"}])
        self.assertTrue(ready("R2"))
        self.assertFalse(cloud.deps_on_origin(spec(R1="held", R2="planned", R3="planned"), main, [{"row": "R1"}])("R2"))


if __name__ == "__main__":
    unittest.main()
