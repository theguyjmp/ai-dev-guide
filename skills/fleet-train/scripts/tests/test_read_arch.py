"""rules_gate.read_arch is an adapter over archmap (parallel-build-core PB1): the Arch it gives for one fixture is the
one the deleted inline Overlaps read and plan_validate.parse_architecture gave.
Usage: py -3 -m pytest tests/test_read_arch.py"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import rules_gate as g  # noqa: E402

ARCH = """# Architecture

## Module alpha
Paths: `src/alpha/`, src/alpha_extra.py
Depends on: -
Forbidden types: AlphaCache
Overlaps: `src/alpha/cache.py::AlphaCache`

## Module gamma
Depends on: alpha
"""


class ReadArch(unittest.TestCase):
    def test_arch_of_one_fixture(self):
        arch = g.read_arch(ARCH)
        self.assertEqual(arch.paths, {"alpha": ["src/alpha/", "src/alpha_extra.py"], "gamma": []})
        self.assertEqual(arch.stems, {"alpha": ["AlphaCache"], "gamma": []})
        self.assertEqual(arch.overlaps, {"src/alpha/cache.py::AlphaCache"})
        self.assertEqual(arch.module_of("src/alpha/x.py"), "alpha")
        self.assertIsNone(arch.module_of("src/gamma/x.py"))  # no Paths line: the derived default never owns


if __name__ == "__main__":
    unittest.main()
