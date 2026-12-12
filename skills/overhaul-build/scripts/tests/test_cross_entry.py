"""entry_match.cross_problems: a row driving another row's entry must wait on that row, unless it waits on a row of
the same entry (VOIDCAD 12-08: R4527c waited on R4515d's `variable.measured` and was refused for R4517f, which
extends that verb). Run from the scripts dir:  py -3 -m unittest tests.test_cross_entry"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import entry_match  # noqa: E402


class CrossEntry(unittest.TestCase):
    def setUp(self):
        self.real = entry_match.read_calls, entry_match.matches
        drives = {"C": "variable.measured"}  # C's tests call `voidcad do variable.measured`
        entry_match.read_calls = lambda repo, r: ([drives[r["id"]]] if r["id"] in drives else [], set(), [])
        entry_match.matches = lambda kind, calls, parts, uses=(): (any(c in parts for c in calls), "")
        self.rows = [{"id": "A", "entry": "cli: voidcad do variable.measured --params <json>"},
                     {"id": "B", "entry": "cli: voidcad do variable.measured --params <json>"},
                     {"id": "C", "entry": "cli: voidcad do variable.eval --params <json>"}]

    def tearDown(self):
        entry_match.read_calls, entry_match.matches = self.real

    def test_waiting_on_one_owner_of_a_shared_entry_is_enough(self):
        self.assertEqual(entry_match.cross_problems(Path("."), self.rows, "F", lambda rid: {"A"} if rid == "C" else set()),
                         [])

    def test_waiting_only_on_a_later_extender_is_not_enough(self):
        p = entry_match.cross_problems(Path("."), self.rows, "F", lambda rid: {"B"} if rid == "C" else set())
        self.assertEqual(len(p), 1, p)  # B extends A's verb; only A is known to create it
        self.assertIn("add A to deps", p[0])

    def test_waiting_on_a_proven_extender_is_enough(self):
        self.rows[1]["st"] = "proven"
        waits = lambda rid: {"B"} if rid == "C" else set()  # noqa: E731
        self.assertEqual(entry_match.cross_problems(Path("."), self.rows, "F", waits), [])

    def test_waiting_on_no_owner_still_fails(self):
        p = entry_match.cross_problems(Path("."), self.rows, "F", lambda rid: set())
        self.assertEqual(len(p), 1, p)  # one line per entry, naming the creating row
        self.assertIn("add A to deps", p[0])


if __name__ == "__main__":
    unittest.main()
