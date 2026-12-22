"""anchors.pytest_read: a parametrized test's instances fold onto its node, also when every instance id holds a
space (pytest's `-rA` line shows the id cut at the first space; skill trial 2: `test_f07_rot13[Hello, World!-...]`
had no verdict, so the plan check called a red test absent).

  py -3 tests/test_pytest_read.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import anchors  # noqa: E402
from testcheck import check, done  # noqa: E402

SPACED = ("FAILED tests/acceptance/test_c.py::test_f07_rot13[Hello, World!-Uryyb, Jbeyq!]\n"
          "FAILED tests/acceptance/test_c.py::test_f07_rot13[abc 123-nop 123] - assert 1\n")
facts = anchors.pytest_read(SPACED)
node = "tests/acceptance/test_c.py::test_f07_rot13"
check("ids with spaces fold onto the node", facts.get(node) is anchors.IdFact.FAILED, facts)
mixed = SPACED.replace("FAILED", "PASSED", 1)
check("one failing instance fails the node", anchors.pytest_read(mixed).get(node) is anchors.IdFact.FAILED)
ok = SPACED.replace("FAILED", "PASSED")
check("every instance passing passes the node", anchors.pytest_read(ok).get(node) is anchors.IdFact.OK)
plain = anchors.pytest_read("PASSED tests/t.py::test_a[x-1]\nPASSED tests/t.py::test_b\n")
check("plain ids still fold and read", plain.get("tests/t.py::test_a") is anchors.IdFact.OK
      and plain.get("tests/t.py::test_b") is anchors.IdFact.OK, plain)
done()
