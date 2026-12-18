"""archmap.py, the one ARCHITECTURE reader (parallel-build-core PB1): one fixture read once gives every reader's
view (drive's claims and dep paths, land's footprint rows, check_cycles' problems and graph, the feasibility row's
section and paths, the rules gate's Arch, fresh_check's module set), a module with no Paths gets the derived
default only through `paths`, and skill_lint.arch_parsers refuses a second `## Module` parser.
Usage: py -3 -m pytest tests/test_archmap.py"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parent.parent
SKILLS = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
import archmap  # noqa: E402
import check_cycles  # noqa: E402
import drive  # noqa: E402
import land  # noqa: E402
import skill_lint  # noqa: E402

ARCH = """# Architecture

## Module alpha
Paths: `src/alpha/`, src/alpha_extra.py
Depends on: -
Shared: src/alpha/__init__.py
Public: alpha.add
Forbidden types: AlphaCache
Capability: adds numbers
- `alpha.add(a, b)`: beta calls it
Overlaps: `src/alpha/cache.py::AlphaCache`

## Module beta
Paths: src/beta/
Depends on: alpha, beta
Why new: alpha cannot double

## Module gamma
Depends on: beta

```
## Module ghost
Paths: src/ghost/
```

## Policies
Concurrency: alpha - one writer at a time
"""

ROWS = {"F1": {"status": "proven", "module": "alpha"}, "F2": {"status": "proven", "module": "beta"},
        "F3": {"status": "proven", "module": "gamma"}, "F4": {"status": "proven", "module": "delta"},
        "F5": {"status": "planned", "module": "alpha"}}


class TestRecord(unittest.TestCase):
    def setUp(self):
        self.am = archmap.read(ARCH)

    def test_module_record(self):
        a = self.am.modules["alpha"]
        self.assertEqual((a.name, a.line, a.paths, a.declared), ("alpha", 3, ("src/alpha/", "src/alpha_extra.py"), True))
        self.assertEqual((a.depends_on, a.public, a.shared), ((), ("alpha.add",), ("src/alpha/__init__.py",)))
        self.assertEqual((a.stems, a.why, a.capability), (("AlphaCache",), None, "adds numbers"))
        self.assertEqual(a.api, ((10, "- `alpha.add(a, b)`: beta calls it"),))
        self.assertEqual(a.overlaps, ("src/alpha/cache.py::AlphaCache",))
        self.assertEqual(self.am.overlaps, frozenset({"src/alpha/cache.py::AlphaCache"}))
        b = self.am.modules["beta"]
        self.assertEqual((b.depends_on, b.dep_modules(), b.why), (("alpha", "beta"), ("alpha",), "alpha cannot double"))
        self.assertEqual(dict(b.key_lines), {"paths": 14, "depends on": 15})

    def test_fenced_heading_is_a_module_as_plan_validate_read_it(self):
        self.assertEqual(list(self.am.modules), ["alpha", "beta", "gamma", "ghost"])

    def test_no_paths_derived_only_through_paths(self):
        g = self.am.modules["gamma"]
        self.assertEqual((g.paths, g.declared), (("src/gamma/",), False))
        self.assertEqual(self.am.declared_paths()["gamma"], [])  # land's callers keep declared-only
        self.assertEqual(self.am.module("pkg.sub").paths, ("src/pkg/sub/",))
        self.assertEqual(self.am.module("tools/x.py").paths, ("tools/x.py",))
        self.assertFalse(self.am.module("pkg.sub").declared)

    def test_section_text(self):
        self.assertEqual(self.am.section("Policies"), "## Policies\nConcurrency: alpha - one writer at a time")
        self.assertEqual(self.am.section("nope"), "")
        self.assertTrue(self.am.section("beta").startswith("## Module beta\nPaths: src/beta/"))

    def test_heading_named_section_reads_with_the_same_keys(self):
        am = archmap.read("# Architecture\n\n## core\npaths: `src/core/`\nshared: `src/core/mod.rs`\nDepends on: -\n")
        self.assertEqual(dict(am.modules), {})
        core = am.module("core")
        self.assertEqual((core.paths, core.declared, core.shared, core.depends_on),
                         (("src/core/",), True, ("src/core/mod.rs",), ()))

    def test_read_is_frozen(self):
        with self.assertRaises(AttributeError):
            self.am.modules["alpha"].paths = ()  # type: ignore[misc]
        with self.assertRaises(TypeError):
            self.am.modules["zeta"] = self.am.modules["alpha"]  # type: ignore[index]


class TestReadersOnOneFixture(unittest.TestCase):
    """Each reader's view of ARCH, as the deleted parsers gave it."""

    def test_drive_claims_and_dep_paths(self):
        fake = SimpleNamespace(arch=ARCH, extra=lambda fid: [])
        fake.dep_paths = lambda mods: drive.Driver.dep_paths(fake, mods)
        fn = SimpleNamespace(id="F1", module="alpha", files=[])
        self.assertEqual(drive.Driver.claims(fake, fn), ["src/alpha/", "src/alpha_extra.py"])
        self.assertEqual(drive.Driver.dep_paths(fake, ["gamma"]), ["src/beta/"])
        self.assertEqual(drive.Driver.dep_paths(fake, ["beta"]), ["src/alpha/", "src/alpha_extra.py"])
        self.assertEqual(drive.Driver.claims(fake, SimpleNamespace(id="F3", module="gamma", files=[])), ["src/gamma/"])

    def test_land_footprint_rows(self):
        self.assertEqual(land.footprint_rows(ARCH, ROWS, {"alpha"}), {"F1", "F2", "F3", "F4"})
        self.assertEqual(land.footprint_rows(ARCH, ROWS, {"gamma"}, "F3"), {"F4"})
        self.assertEqual(land.dependents(ARCH, {"beta"}), {"beta", "gamma"})

    def test_dependency_path_explains_a_dependent(self):  # the closure's why: each module depends on the one before
        am = archmap.read(ARCH)
        self.assertEqual(am.dependency_path({"alpha"}, "gamma"), ("alpha", "beta", "gamma"))
        self.assertEqual(am.dependency_path({"alpha", "beta"}, "gamma"), ("beta", "gamma"))
        self.assertEqual(am.dependency_path({"gamma"}, "gamma"), ("gamma",))
        self.assertEqual(am.dependency_path({"gamma"}, "alpha"), ())  # not a dependent: no path
        self.assertTrue(all(am.dependency_path({"alpha"}, m) for m in am.dependents({"alpha"})))

    def test_check_cycles_problems_and_graph(self):
        am = archmap.read(ARCH)
        self.assertEqual(check_cycles.arch_problems(am), [(15, "module beta depends on itself"),
                                                          (18, "module gamma has no 'Paths:' line"),
                                                          (22, "module ghost has no 'Depends on:' line")])
        allowed = {m: {d for d in v.dep_modules() if d in am.modules} for m, v in am.modules.items()}
        self.assertEqual(allowed, {"alpha": set(), "beta": {"alpha"}, "gamma": {"beta"}, "ghost": set()})
        self.assertEqual(check_cycles.owner(am.modules, "src/alpha/x.py"), "alpha")
        self.assertIsNone(check_cycles.owner(am.modules, "src/gamma/x.py"))  # derived paths own nothing here

    def test_feasibility_row_inputs(self):
        am = archmap.read(ARCH)  # feasibility.Row's section and own paths
        self.assertTrue(am.section("alpha").startswith("## Module alpha"))
        self.assertEqual(list(am.module("alpha").paths), ["src/alpha/", "src/alpha_extra.py"])

    def test_fresh_check_module_set(self):
        self.assertEqual(set(archmap.read(ARCH).modules), {"alpha", "beta", "gamma", "ghost"})


class TestOneParser(unittest.TestCase):
    def test_skills_hold_one_reader(self):
        self.assertEqual([str(f) for f in skill_lint.arch_parsers(SKILLS)], [])

    def test_second_module_parser_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "x" / "scripts" / "p.py"
            f.parent.mkdir(parents=True)
            f.write_text('import re\nMODS = re.findall(r"^## Module (\\S+)", "", re.M)\n'
                         'DEPS = re.compile(rf"^Depends on:\\s*(.*)")\nOK = re.match(r"^#{1,2}\\s", "")\n')
            found = skill_lint.arch_parsers(Path(tmp))
        self.assertEqual([(x.path, x.line, x.kind) for x in found],
                         [("x/scripts/p.py", 2, "arch-parser"), ("x/scripts/p.py", 3, "arch-parser")])


if __name__ == "__main__":
    unittest.main()
