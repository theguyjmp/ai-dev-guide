"""The one held-reason type (parallel-build-core N1a, ruling N1): anchors.HeldWhy, why a landed row waits unproven.
No skill script names a second one: anchors.held_reason_types finds every enum class with an INPUTS member, and over
skills/*/scripts (tests and legacy included) it finds HeldWhy and J1's Judge verdict (two types by N1a) alone. The
harness scans its own code with the same function (its tests/test_held_why.py). Run from the scripts dir:  py -3 -m unittest tests.test_held_why
"""
import sys
import unittest
from enum import StrEnum
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILLS = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
from anchors import HeldWhy  # noqa: E402


class HeldWhyTest(unittest.TestCase):
    def test_the_reasons_are_engine_owned_strings(self):  # later members (PB18's DEPS) add, never rename
        self.assertTrue(issubclass(HeldWhy, StrEnum))
        self.assertLessEqual({"INPUTS": "inputs", "NO_VERDICT": "no_verdict", "HELPERS": "helpers"}.items(),
                             {m.name: m.value for m in HeldWhy}.items())

    def test_a_held_reason_type_is_any_enum_with_an_inputs_member(self):
        src = ("import enum\nfrom enum import Enum, StrEnum\n"
               "class A(StrEnum):\n    INPUTS = 'inputs'\n"
               "class B(enum.StrEnum):\n    INPUTS: str = 'inputs'\n"
               "class C(Enum):\n    NO_VERDICT = 1\n    INPUTS = 2\n"
               "class D(StrEnum):\n    INPUT = 'input'\n"
               "class E:\n    INPUTS = ()\n")
        self.assertEqual(anchors.held_reason_types(src), [(3, "A"), (5, "B"), (7, "C")])

    def test_no_second_held_reason_type_in_the_skills(self):
        found = [(p.relative_to(SKILLS).as_posix(), name) for p in sorted(SKILLS.glob("*/scripts/**/*.py"))
                 for _, name in anchors.held_reason_types(p.read_text(encoding="utf-8"))]
        self.assertEqual(found, [("overhaul-build/scripts/anchors.py", "HeldWhy"),  # Judge: a verdict, not a reason (N1a)
                                 ("overhaul-build/scripts/anchors.py", "Judge")])


if __name__ == "__main__":
    unittest.main()
