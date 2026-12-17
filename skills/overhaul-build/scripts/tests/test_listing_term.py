"""The lister's path term (plan studio-seams-cdeps B13s; ruling 20): rust_tests.listing_dirs and rust_tests.test_paths,
the one test-path filter every listing reads through. Run from the scripts dir:
py -3 -m unittest tests.test_listing_term
"""
import ast
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import rust_tests  # noqa: E402

# rust_src is the lister's own token scanner (anchors.LISTER_MODULES), stdlib only; rust_tests imports nothing else.
LISTER_SIBLINGS = {"rust_src"}


def _all(_p: str) -> bool:
    return True


class TestPaths(unittest.TestCase):
    def test_top_level_file_of_a_dir_passes_a_child_dir_file_does_not(self):
        got = rust_tests.test_paths(["tests/acceptance/a.rs", "tests/acceptance/entry/mod.rs"],
                                    ["tests/acceptance"], _all)
        self.assertEqual(got, ("tests/acceptance/a.rs",))

    def test_a_path_outside_every_dir_is_cut(self):
        self.assertEqual(rust_tests.test_paths(["src/x.rs", "tests/b.rs"], ["tests/acceptance"], _all), ())

    def test_a_path_runs_refuses_is_cut(self):
        got = rust_tests.test_paths(["t/a.rs", "t/b.spec.ts"], ["t"], lambda p: p.endswith(".rs"))
        self.assertEqual(got, ("t/a.rs",))

    def test_output_is_sorted_and_unique(self):
        got = rust_tests.test_paths(["t/b.rs", "u/a.rs", "t/b.rs", "t/a.rs"], ["u", "t"], _all)
        self.assertEqual(got, ("t/a.rs", "t/b.rs", "u/a.rs"))

    def test_runs_is_called_per_path_never_inlined(self):
        seen = []
        rust_tests.test_paths(["t/a.rs", "t/x/b.rs"], ["t"], lambda p: seen.append(p) or True)
        self.assertEqual(seen, ["t/a.rs"])


class ListingDirs(unittest.TestCase):
    def test_keeps_order_and_drops_a_repeated_dir(self):
        got = rust_tests.listing_dirs(["tests/acceptance", "tests/property"],
                                      ["web/e2e", "tests/property", "web/e2e"])
        self.assertEqual(got, ("tests/acceptance", "tests/property", "web/e2e"))

    def test_no_kind_dirs_is_test_dirs(self):
        self.assertEqual(rust_tests.listing_dirs(("a", "b"), ()), ("a", "b"))


class Imports(unittest.TestCase):
    def test_rust_tests_imports_stdlib_or_its_lister_sibling_only(self):
        tree = ast.parse((SCRIPTS / "rust_tests.py").read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree)
                  if isinstance(n, ast.ImportFrom) and n.module and not n.level}
        foreign = {n for n in names if n not in sys.stdlib_module_names and n != "__future__"}
        self.assertEqual(foreign - LISTER_SIBLINGS, set())
        self.assertNotIn("anchors", names)


if __name__ == "__main__":
    unittest.main()
