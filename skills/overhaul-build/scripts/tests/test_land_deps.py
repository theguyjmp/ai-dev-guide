"""PB18-2, land writes through stack.mark (parallel-build-core section 2): a landing's cells are written by the one
status writer, so the dep term holds a green row whose dep is not proven (`held` DEPS, naming the dep, uncharged) and
the subject, state.json and the cells agree. land.py writes no status cell of its own.
Run from the scripts dir:  py -3 -m unittest tests.test_land_deps
"""
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import fntable  # noqa: E402
from tests import test_land as tl  # noqa: E402


def cells(repo) -> dict[str, str]:
    return {r.id: r.status for r in fntable.read(tl.git(repo, "show", "main:spec/FUNCTIONS.md")).rows}


class LandDepsTest(unittest.TestCase):
    """The fixture of test_land (F1 proven, F2 planned with dep F1, fn/F2 builds mul green), its methods borrowed."""
    make_repo, land, state = tl.LandTest.make_repo, tl.LandTest.land, tl.LandTest.state

    def test_a_green_landing_whose_dep_is_not_proven_lands_held_deps(self):
        repo = self.make_repo()
        spec = Path(repo) / "spec" / "FUNCTIONS.md"
        text = spec.read_text(encoding="utf-8")
        spec.write_text(text.replace(next(ln for ln in text.splitlines() if ln.startswith("| F1 |")),
                                     next(ln for ln in text.splitlines() if ln.startswith("| F1 |"))
                                     .replace("proven", "planned")), encoding="utf-8", newline="")
        tl.git(repo, "commit", "-qam", "plan: F1 re-planned")
        code, out, err = self.land(repo)
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: held (deps)"),
                         out + err)
        self.assertEqual((cells(repo)["F1"], cells(repo)["F2"]), ("planned", "held"))
        rec = self.state(repo)["functions"]["F2"]
        self.assertEqual((rec["held_why"], rec["held_names"]), ("deps", ["F1"]))

    def test_a_green_landing_whose_deps_are_proven_proves_as_today(self):
        repo = self.make_repo()
        code, out, err = self.land(repo)
        self.assertEqual((code, tl.git(repo, "log", "-1", "--format=%s", "main")), (0, "land F2: proven"), out + err)
        self.assertEqual(cells(repo)["F2"], "proven")


if __name__ == "__main__":
    unittest.main()
