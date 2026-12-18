"""affected.py, the one affected-test selector (parallel-build-core section 4, M5a): one synthetic tree per rule (the
full trigger, the Depends-on closure and unlisted modules, `newly`, `direct`, [tiers], held rows, the own and changed
test files, renames) and per setting (full_on_files, full_on_public_api, pin_dirs); land's regate_rows and plan_land's
plan_rows, untouched, select a subset of it on the same trees; the module is a leaf.
Usage: py -3 -m pytest tests/test_affected.py"""
from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import affected  # noqa: E402
import land  # noqa: E402
import plan_land  # noqa: E402

Pick = affected.Pick
ARCH = """# Architecture

## Module alpha
Paths: src/alpha/
Depends on: -

## Module beta
Paths: src/beta/
Depends on: alpha

## Module gamma
Paths: src/gamma/
Depends on: -

## Module kit
Paths: tests/acceptance/
Depends on: -

## Module core
Paths: crates/core/
Depends on: -
"""
ROWS = [  # id, module, acceptance, status
    ("A1", "alpha", "tests/acceptance/test_a1.py::test_a1", "proven"),
    ("A2", "alpha", "tests/acceptance/test_a2.py::test_a2; tests/scale/test_a2_big.py::test_big", "proven"),
    ("B1", "beta", "tests/acceptance/test_b1.py::test_b1; tests/scale/test_b1_big.py::test_big", "proven"),
    ("G1", "gamma", "tests/acceptance/test_g1.py::test_g1", "proven"),
    ("U1", "ghost", "tests/acceptance/test_u1.py::test_u1", "proven"),
    ("P1", "gamma", "tests/acceptance/test_p1.py::test_p1", "planned"),
    ("H1", "gamma", "tests/acceptance/test_h1.py::test_h1", "planned"),
]
TIERS = affected.Settings(tiers=("tests/scale/",))


def functions(status=None):
    status = status or {}
    lines = ["| id | module | acceptance | status |", "|---|---|---|---|"]
    lines += [f"| {i} | {m} | {a} | {status.get(i, s)} |" for i, m, a, s in ROWS]
    return "\n".join(lines) + "\n"


def base_files():
    files = {"spec/ARCHITECTURE.md": ARCH, "spec/FUNCTIONS.md": functions(), "spec/NOTES.md": "notes\n",
             "src/alpha/a.py": "A = 1\n", "src/beta/b.py": "B = 1\n", "src/gamma/g.py": "G = 1\n",
             "crates/core/src/lib.rs": "pub fn one() -> u32 {\n    1\n}\n", "Makefile": "all:\n",
             "tests/property/test_a1.py": "def test_prop_a1():\n    assert True\n",
             "tests/acceptance/test_pin.py": 'SRC = "src/gamma/g.py"\n\ndef test_pin():\n    assert SRC\n',
             "tests/acceptance/test_dirpin.py": 'D = ROOT / "src/gamma"\n\ndef test_dirpin():\n    assert D\n'}
    for _, _, acc, _ in ROWS:
        for item in acc.split("; "):
            path, name = item.split("::")
            files[path] = f"def {name}():\n    assert True\n"
    return files


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def write(repo, files):
    for rel, text in files.items():
        p = Path(repo) / rel
        if text is None:
            p.unlink()
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")


def commit(repo, files, msg):
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


class Tree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "core.autocrlf", "false")
        self.base = commit(self.repo, base_files(), "base")

    def tearDown(self):
        self.tmp.cleanup()

    def change(self, files, own=(), settings=TIERS, held=(), renames=()):
        for old, new in renames:
            git(self.repo, "mv", old, new)
        head = commit(self.repo, files, "head")
        return affected.affected(self.repo, self.base, head, own, settings, held=held)


class Rules(Tree):
    def test_closure_and_unlisted_rows(self):
        got = self.change({"src/alpha/a.py": "A = 2\n"})
        self.assertFalse(got.full)
        self.assertEqual(set(got.modules), {"alpha", "beta"})
        self.assertEqual(dict(got.rows), {"A1": Pick.CLOSURE, "A2": Pick.CLOSURE, "B1": Pick.CLOSURE,
                                          "U1": Pick.UNLISTED})
        self.assertIn("tests/acceptance/test_b1.py::test_b1", got.nodes)
        self.assertNotIn("tests/acceptance/test_g1.py::test_g1", got.nodes)

    def test_tier_test_runs_only_in_a_touched_module(self):
        got = self.change({"src/alpha/a.py": "A = 2\n"})
        self.assertIn("tests/scale/test_a2_big.py::test_big", got.nodes)  # alpha touched
        self.assertNotIn("tests/scale/test_b1_big.py::test_big", got.nodes)  # beta only by closure

    def test_property_ids_follow_the_row(self):
        got = self.change({"src/alpha/a.py": "A = 2\n"})
        self.assertEqual(got.nodes.get("tests/property/test_a1.py::test_prop_a1"), Pick.CLOSURE)

    def test_own_row_adds_its_module_and_runs_whole(self):
        got = self.change({"src/alpha/a.py": "A = 2\n"}, own=("P1",))
        self.assertEqual(got.rows["P1"], Pick.OWN)
        self.assertEqual(got.rows["G1"], Pick.CLOSURE)  # P1's module gamma
        self.assertNotIn("H1", got.rows)
        self.assertEqual(got.nodes["tests/acceptance/test_p1.py::test_p1"], Pick.OWN)
        self.assertEqual(list(got.rows)[:1], ["A1"])  # plan order

    def test_newly_proven_rows_and_their_tier_tests(self):
        got = self.change({"spec/FUNCTIONS.md": functions({"P1": "proven", "B1": "planned"})})
        self.assertFalse(got.full)
        self.assertEqual(dict(got.rows), {"P1": Pick.NEWLY, "U1": Pick.UNLISTED})
        self.base = commit(self.repo, {"spec/FUNCTIONS.md": functions({"B1": "planned"})}, "B1 planned")
        got = self.change({"spec/FUNCTIONS.md": functions()})
        self.assertEqual(got.rows["B1"], Pick.NEWLY)
        self.assertIn("tests/scale/test_b1_big.py::test_big", got.nodes)  # a newly row's tier test runs

    def test_direct_rows_and_changed_test_files(self):
        got = self.change({"tests/acceptance/test_g1.py": "def test_g1():\n    assert 1\n"})
        self.assertFalse(got.full)
        self.assertEqual(got.rows["G1"], Pick.DIRECT)
        self.assertEqual(set(got.modules), {"kit"})
        self.assertEqual(got.nodes["tests/acceptance/test_g1.py"], Pick.CHANGED_TEST)

    def test_a_deleted_test_file_is_no_node(self):
        got = self.change({"tests/acceptance/test_g1.py": None})
        self.assertEqual(got.rows["G1"], Pick.DIRECT)
        self.assertNotIn("tests/acceptance/test_g1.py", got.nodes)

    def test_held_rows_run_only_when_passed(self):
        got = self.change({"src/gamma/g.py": "G = 2\n"}, held=("H1",))
        self.assertEqual(got.rows["H1"], Pick.HELD)
        self.assertEqual(got.nodes["tests/acceptance/test_h1.py::test_h1"], Pick.HELD)
        self.assertEqual(got.rows["G1"], Pick.CLOSURE)

    def test_a_held_row_never_enters_by_closure(self):
        got = self.change({"src/gamma/g.py": "G = 2\n"})
        self.assertNotIn("H1", got.rows)
        self.assertNotIn("P1", got.rows)

    def test_an_unknown_row_is_refused(self):
        with self.assertRaises(affected.AffectedError):
            self.change({"src/gamma/g.py": "G = 2\n"}, held=("Z9",))
        with self.assertRaises(affected.AffectedError):
            affected.affected(self.repo, self.base, self.base, ("Z9",), TIERS)

    def test_a_rename_touches_both_modules(self):
        got = self.change({}, renames=[("src/alpha/a.py", "src/gamma/a.py")])
        self.assertTrue({"alpha", "gamma"} <= set(got.modules))
        self.assertEqual(got.rows["G1"], Pick.CLOSURE)

    def test_no_change_selects_unlisted_rows_only(self):  # as footprint_rows: a row of no listed module always runs
        got = affected.affected(self.repo, self.base, self.base, (), TIERS)
        self.assertEqual((got.full, dict(got.rows)), (False, {"U1": Pick.UNLISTED}))


class FullTrigger(Tree):
    def test_a_file_outside_every_module_is_full(self):
        got = self.change({"Makefile": "all: x\n"})
        self.assertTrue(got.full)
        self.assertIn("Makefile", got.reason)
        self.assertEqual(dict(got.rows), {"A1": Pick.FULL, "A2": Pick.FULL, "B1": Pick.FULL, "G1": Pick.FULL,
                                          "U1": Pick.UNLISTED})
        self.assertIn("core", got.modules)
        self.assertNotIn("tests/scale/test_b1_big.py::test_big", got.nodes)  # [tiers] still holds

    def test_an_overhaul_file_is_full(self):
        self.assertTrue(self.change({".overhaul/state.json": "{}\n"}).full)

    def test_a_test_file_outside_every_module_is_full(self):
        got = self.change({"tests/property/test_a1.py": "def test_prop_a1():\n    assert 1\n"})
        self.assertTrue(got.full)
        self.assertEqual(got.nodes["tests/property/test_a1.py::test_prop_a1"], Pick.FULL)
        self.assertEqual(got.nodes["tests/property/test_a1.py"], Pick.CHANGED_TEST)

    def test_a_test_file_of_an_isolated_dir_is_its_own_node_not_full(self):
        s = affected.Settings(isolated=("tests/property",))
        got = self.change({"tests/property/test_a1.py": "def test_prop_a1():\n    assert 1\n"}, settings=s)
        self.assertFalse(got.full)
        self.assertEqual(got.nodes["tests/property/test_a1.py"], Pick.CHANGED_TEST)
        self.assertNotIn("tests/property/test_a1.py::test_prop_a1", got.nodes)
        self.assertTrue(self.change({"tests/property/data.json": "{}\n"}, settings=s).full)  # no test file: full
        self.assertEqual(affected.Settings.from_conf({"affected": {"isolated": ["tests/property"]}}).isolated,
                         ("tests/property",))

    def test_full_on_outside_off_leaves_an_outside_file_to_the_declared_triggers(self):
        s = affected.Settings(full_on_outside=False)
        got = self.change({"Makefile": "all: x\n"}, settings=s)
        self.assertFalse(got.full)
        self.assertEqual(dict(got.rows), {"U1": Pick.UNLISTED})
        self.assertTrue(self.change({"Makefile": "all: y\n"}, settings=affected.Settings(
            full_on_outside=False, full_on_files=("Makefile",))).full)  # a declared root file still is full
        self.assertFalse(affected.Settings.from_conf({"affected": {"full_on_outside": False}}).full_on_outside)
        self.assertTrue(affected.Settings.from_conf({}).full_on_outside)

    def test_spec_text_and_functions_are_not_full(self):
        got = self.change({"spec/NOTES.md": "more\n", "spec/FUNCTIONS.md": functions() + "\n"})
        self.assertFalse(got.full)
        self.assertEqual(dict(got.rows), {"U1": Pick.UNLISTED})


class Settings(Tree):
    def test_full_on_files(self):
        s = affected.Settings(full_on_files=("src/beta/",))
        got = self.change({"src/beta/b.py": "B = 2\n"}, settings=s)
        self.assertTrue(got.full)
        self.assertIn("full_on_files", got.reason)

    def test_full_on_public_api(self):
        s = affected.Settings(full_on_public_api=("crates/core/src",))
        body = self.change({"crates/core/src/lib.rs": "pub fn one() -> u32 {\n    2\n}\n"}, settings=s)
        self.assertFalse(body.full)
        sig = self.change({"crates/core/src/lib.rs": "pub fn one() -> u32 {\n    2\n}\npub fn two() {}\n"}, settings=s)
        self.assertTrue(sig.full)
        self.assertIn("pub fn two()", sig.reason)

    def test_pin_dirs_pick_tests_quoting_a_changed_path_or_its_dir(self):
        s = affected.Settings(pin_dirs=("tests/acceptance",), pin_roots=("src",))
        got = self.change({"src/gamma/g.py": "G = 2\n"}, settings=s)
        self.assertEqual(got.nodes.get("tests/acceptance/test_pin.py"), Pick.PIN)
        self.assertEqual(got.nodes.get("tests/acceptance/test_dirpin.py"), Pick.PIN)
        self.assertNotIn("tests/acceptance/test_a1.py", got.nodes)

    def test_no_pin_dirs_no_pins(self):
        got = self.change({"src/gamma/g.py": "G = 2\n"})
        self.assertNotIn("tests/acceptance/test_pin.py", got.nodes)

    def test_full_tests_run_on_every_full_selection_tiers_notwithstanding(self):
        s = affected.Settings(tiers=("tests/scale/",), full_tests=("tests/scale/test_a2_big.py",))
        got = self.change({"Makefile": "all: x\n"}, settings=s)
        self.assertEqual(got.nodes.get("tests/scale/test_a2_big.py"), Pick.FULL)
        self.assertNotIn("tests/scale/test_b1_big.py", got.nodes)
        self.base = git(self.repo, "rev-parse", "HEAD")
        got = self.change({"src/gamma/g.py": "G = 2\n"}, settings=s)
        self.assertNotIn("tests/scale/test_a2_big.py", got.nodes)

    def test_settings_read_from_overhaul_toml(self):
        conf = {"paths": {"functions": "spec/F.md"}, "tiers": {"scale": ["tests/scale/"]},
                "affected": {"full_on_files": ["Cargo.lock"], "pin_dirs": ["tests/acceptance"],
                             "full_tests": ["tests/scale/test_a2_big.py"]}}
        s = affected.Settings.from_conf(conf)
        self.assertEqual((s.functions, s.tiers, s.full_on_files, s.pin_dirs, s.full_tests),
                         ("spec/F.md", ("tests/scale/",), ("Cargo.lock",), ("tests/acceptance",),
                          ("tests/scale/test_a2_big.py",)))
        self.assertEqual(land.tier_globs(conf), list(s.tiers))


REACH = affected.Reach(tests=("tests/acceptance/*.py",), sources=("src/*", "crates/*/src/*"),
                       literal=r'"([a-z]+(?:\.[a-z]+)+)"', skip=r"\.(?:txt|py)$",
                       names=r"\bproj_([a-z_]+)\b|crates/([a-z_-]+)/")


class Reach(Tree):
    """A project's test index as a setting: a test file reaches the modules whose sources hold a literal it quotes
    or that it names; it runs whole when it reaches a module of the closure, owned by any row or by none."""

    def setUp(self):
        super().setUp()
        self.base = commit(self.repo, {
            "src/alpha/a.py": 'A = 1\nVERB = "alpha.run"\nDATA = "alpha.txt"\n',
            "src/gamma/g.py": 'G = 1\nVERB = "gamma.run"\n',
            "tests/acceptance/test_g1.py": 'def test_g1():\n    assert call("alpha.run")\n',
            "tests/acceptance/test_free.py": 'def test_free():\n    assert call("alpha.run")\n',
            "tests/acceptance/test_data.py": 'def test_data():\n    assert read("alpha.txt")\n',
            "tests/acceptance/test_gam.py": 'def test_gam():\n    assert call("gamma.run")\n',
            "tests/acceptance/test_names.py": 'import proj_core\n\ndef test_names():\n    assert proj_core\n',
            "tests/scale/test_big_alpha.py": 'def test_big():\n    assert call("alpha.run")\n',
        }, "reach base")

    def test_a_test_quoting_a_closure_modules_literal_runs_owned_or_not(self):
        got = self.change({"src/alpha/a.py": 'A = 2\nVERB = "alpha.run"\nDATA = "alpha.txt"\n'}, settings=REACH_TIERS)
        self.assertFalse(got.full)
        self.assertEqual(got.nodes.get("tests/acceptance/test_g1.py"), Pick.REACH)  # G1's module gamma is untouched
        self.assertEqual(got.nodes.get("tests/acceptance/test_free.py"), Pick.REACH)  # no row owns it
        self.assertNotIn("G1", got.rows)

    def test_a_skipped_literal_and_an_untouched_modules_literal_reach_nothing(self):
        got = self.change({"src/alpha/a.py": 'A = 2\nVERB = "alpha.run"\nDATA = "alpha.txt"\n'}, settings=REACH_TIERS)
        self.assertNotIn("tests/acceptance/test_data.py", got.nodes)
        self.assertNotIn("tests/acceptance/test_gam.py", got.nodes)

    def test_a_test_naming_a_module_reaches_it(self):
        got = self.change({"crates/core/src/lib.rs": "pub fn one() -> u32 {\n    2\n}\n"}, settings=REACH_TIERS)
        self.assertEqual(got.nodes.get("tests/acceptance/test_names.py"), Pick.REACH)
        self.assertNotIn("tests/acceptance/test_free.py", got.nodes)

    def test_a_reached_tier_file_runs_like_its_reached_module(self):
        got = self.change({"src/alpha/a.py": 'A = 2\nVERB = "alpha.run"\nDATA = "alpha.txt"\n'},
                          settings=affected.Settings(tiers=("tests/scale/",), reach=affected.Reach(
                              **{**REACH.__dict__, "tests": ("tests/acceptance/*.py", "tests/scale/*.py")})))
        self.assertEqual(got.nodes.get("tests/scale/test_big_alpha.py"), Pick.REACH)

    def test_full_runs_every_indexed_file_but_unreached_tier_files(self):
        got = self.change({"Makefile": "all: x\n"}, settings=REACH_TIERS)
        self.assertTrue(got.full)
        for t in ("test_gam", "test_data", "test_free"):
            self.assertEqual(got.nodes.get(f"tests/acceptance/{t}.py"), Pick.FULL)

    def test_no_reach_setting_reaches_nothing(self):
        got = self.change({"src/alpha/a.py": 'A = 2\nVERB = "alpha.run"\nDATA = "alpha.txt"\n'})
        self.assertNotIn("tests/acceptance/test_free.py", got.nodes)

    def test_a_reach_setting_with_no_test_file_indexed_is_full(self):  # no test index: fail closed, never smaller
        s = affected.Settings(reach=affected.Reach(**{**REACH.__dict__, "tests": ("tests/none/*.py",)}))
        got = self.change({"src/alpha/a.py": 'A = 2\nVERB = "alpha.run"\nDATA = "alpha.txt"\n'}, settings=s)
        self.assertTrue(got.full)
        self.assertIn(affected.NO_INDEX, got.reason)
        self.assertFalse(affected.affected(self.repo, self.base, self.base, (), s).full)  # no change: nothing to judge

    def test_reach_read_from_overhaul_toml_and_a_bad_pattern_refused(self):
        conf = {"affected": {"reach": {"tests": ["tests/acceptance/*.py"], "sources": ["src/*"],
                                       "literal": '"([a-z.]+)"', "skip": "x$", "names": "proj_(\\w+)"}}}
        r = affected.Settings.from_conf(conf).reach
        self.assertEqual((r.tests, r.sources, r.literal, r.skip, r.names),
                         (("tests/acceptance/*.py",), ("src/*",), '"([a-z.]+)"', "x$", "proj_(\\w+)"))
        with self.assertRaises(ValueError):  # a literal needs exactly one group: the literal itself
            affected.Reach(tests=("tests/",), literal='"[a-z]+"')
        with self.assertRaises(ValueError):
            affected.Reach(tests=("tests/",), names="(")


REACH_TIERS = affected.Settings(tiers=("tests/scale/",), reach=REACH)


class OldSelectorsAreSubsets(Tree):
    """The old selectors stay untouched until M5c-M5g switch them; on the same tree each set is in affected's."""

    def old_and_new(self, files):
        head = commit(self.repo, files, "head")
        got = affected.affected(self.repo, self.base, head, (), TIERS)
        rows = land.parse_functions(git(self.repo, "show", f"{head}:spec/FUNCTIONS.md"))
        sel = land.regate_rows(self.repo, self.base, head, "spec/FUNCTIONS.md", "spec/ARCHITECTURE.md", rows, "")
        regate = {r for r, row in rows.items() if row["status"] == "proven"} if sel is None else sel[0]
        changed = git(self.repo, "diff", "--name-only", self.base, head).splitlines()
        plan = plan_land.plan_rows(ARCH, rows, changed, "spec/FUNCTIONS.md")[0]
        return got, regate, plan

    def test_subsets(self):
        for files in ({"src/alpha/a.py": "A = 3\n"}, {"Makefile": "x:\n"},
                      {"tests/acceptance/test_g1.py": "def test_g1():\n    assert 2\n"}):
            got, regate, plan = self.old_and_new(files)
            self.assertLessEqual(regate, set(got.rows), files)
            self.assertLessEqual(plan, set(got.rows), files)


class Leaf(unittest.TestCase):
    def test_imports_archmap_anchors_and_fntable_only(self):
        tree = ast.parse((SCRIPTS / "affected.py").read_text(encoding="utf-8"))
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        local = {p.stem for p in SCRIPTS.glob("*.py")}
        self.assertEqual(mods & local, {"archmap", "anchors", "fntable"})


if __name__ == "__main__":
    unittest.main()
