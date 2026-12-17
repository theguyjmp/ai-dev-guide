"""Kind data, row classes and the lister's kind dispatch (anchors.Kind, kinds, BUILTIN, kind_of_path,
acceptance_kind, kind_of_item, row_class, kind_of_row, acceptance_items, test_fns(kinds=), property_file) and the one
entry parser (entry_match.parse_entry)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anchors
import entry_match
from anchors import BUILTIN, Declared, KindError, ListerError, NoClass, Verb

PLAYWRIGHT = {"suffix": ".spec.ts", "dirs": ["apps/studio/tests"], "property_dir": "apps/studio/tests/property",
              "property_name": "{id}", "entries": ["ui"]}
KINDS = anchors.kinds({"kinds": {"playwright": PLAYWRIGHT}})
TREE = ["tests/acceptance/a.rs", "tests/acceptance/entry/mod.rs", "tests/entry-kit/src/bim/x.rs",
        "tests/property/test_f01.rs", "tests/x/test_y.py", "tests/fixtures/fonts/make_fonts.py", "src/a.rs",
        "apps/studio/tests/rs/a.spec.ts", "apps/studio/tests/property/rs51.spec.ts", "apps/studio/src/x.ts"]
SPEC = "apps/studio/tests/rs/a.spec.ts"


def kinds_with(**fields):
    return anchors.kinds({"kinds": {"playwright": {**PLAYWRIGHT, **fields}}})


class ParseEntryTest(unittest.TestCase):
    def test_samples(self):
        p = entry_match.parse_entry
        self.assertEqual(p("ui: shell"), entry_match.Entry("ui", "shell"))
        self.assertEqual(p("UI:x").prefix, "ui")
        self.assertEqual(p("GET /x"), entry_match.Entry("http", "GET /x", implied=True))
        self.assertEqual(p("tool x"), entry_match.Entry("cli", "tool x", implied=True))
        self.assertEqual(p("`lib: app::run`"), entry_match.Entry("lib", "app::run"))
        self.assertEqual(p("lib: app::run (the core)").words, "app::run")

    def test_unknown_prefix_refused(self):
        # N33: a prefix names a known kind (the verb class, ui/gui, a declared kind's entries), else KindError;
        # never read as a CLI word or a crate path
        for reader in (entry_match.parse_entry, entry_match.tokens, lambda c: anchors.row_class({"entry": c}),
                       lambda c: anchors.kind_of_row({"entry": c, "acceptance": "tests/acceptance/a.rs::t"})):
            with self.subTest(reader=reader), self.assertRaises(KindError) as e:
                reader("clu: x")
            self.assertIn("'clu'", e.exception.reason)
        web = anchors.kinds({"kinds": {"playwright": {**PLAYWRIGHT, "entries": ["web"]}}})
        self.assertEqual(entry_match.parse_entry("web: x", web), entry_match.Entry("web", "x"))
        self.assertRaises(KindError, entry_match.parse_entry, "web: x")
        self.assertEqual(entry_match.parse_entry("gui: x").prefix, "gui")

    def test_rust_path_is_prefix_less(self):
        # a prefix-less `crate::path` is the Rust path form: no prefix, read as before (implied cli)
        p = entry_match.parse_entry
        self.assertEqual(p("app::run"), entry_match.Entry("cli", "app::run", implied=True))
        self.assertEqual(p("app ::run").implied, True)
        self.assertEqual(entry_match.tokens("app::run x"), ("cli", ["app::run", "x"]))
        self.assertEqual(p("lib:app::run"), entry_match.Entry("lib", "app::run"))

    def test_tokens_reads_it(self):
        self.assertEqual(entry_match.tokens("cli: app open <file>"), ("cli", ["app", "open", "<file>"]))
        self.assertEqual(entry_match.tokens("GET /x")[0], "http")
        self.assertEqual(entry_match.tokens("ui: shell")[0], "")


class KindsTest(unittest.TestCase):
    def test_builtin_and_declared(self):
        self.assertEqual(sorted(KINDS), ["cargo", "playwright", "python"])
        self.assertEqual(KINDS["playwright"].dirs, ("apps/studio/tests",))
        self.assertEqual(dict(anchors.kinds({})), dict(BUILTIN))
        hash(tuple(sorted(KINDS.values(), key=lambda k: k.name)))  # frozen: a cache key

    def test_refusals(self):
        cases = {
            "builtin section": {"cargo": PLAYWRIGHT},
            "product suffix .rs": {"playwright": {**PLAYWRIGHT, "suffix": ".rs"}},
            "suffix ending with .py": {"playwright": {**PLAYWRIGHT, "suffix": ".test.py"}},
            "dirs over tests/acceptance": {"playwright": {**PLAYWRIGHT, "dirs": ["tests/acceptance"]}},
            "property dir under tests/": {"playwright": {**PLAYWRIGHT, "property_dir": "tests/spec"}},
            "claims cli:": {"playwright": {**PLAYWRIGHT, "entries": ["cli"]}},
            "property_name without {id}": {"playwright": {**PLAYWRIGHT, "property_name": "census"}},
            "property_name with /": {"playwright": {**PLAYWRIGHT, "property_name": "a/{id}"}},
            "a sixth field": {"playwright": {**PLAYWRIGHT, "probe": "x"}},
            "overlapping kinds": {"playwright": PLAYWRIGHT,
                                  "vitest": {**PLAYWRIGHT, "suffix": ".test.ts", "dirs": ["apps/studio/tests/u"],
                                             "property_dir": "apps/u/property", "entries": []}},
        }
        for what, table in cases.items():
            with self.subTest(what), self.assertRaises(KindError) as cm:
                anchors.kinds({"kinds": table})
            self.assertIsInstance(cm.exception, ListerError)
            self.assertTrue(str(cm.exception).startswith("test lister: overhaul.toml: [kinds."), str(cm.exception))


    def test_projects_optional(self):
        # B3a: the five-field table reads as before, `projects` () when absent; a present one is a list of non-empty
        # strings, kept in order as a tuple; any other value or an undeclared key is a type fault of the data
        self.assertEqual(KINDS["playwright"].projects, ())
        self.assertEqual(BUILTIN["cargo"].projects, ())
        self.assertEqual(kinds_with(projects=["a", "b"])["playwright"].projects, ("a", "b"))
        for what, fields in {"a string": {"projects": "a"}, "a number": {"projects": [1]},
                             "an empty name": {"projects": [""]}, "an undeclared key": {"browsers": ["a"]}}.items():
            with self.subTest(what), self.assertRaises(KindError) as cm:
                kinds_with(**fields)
            self.assertTrue(str(cm.exception).startswith("test lister: overhaul.toml: [kinds.playwright]"))


class ScopeTest(unittest.TestCase):
    def test_is_test(self):
        self.assertEqual([p for p in TREE if anchors.is_test(p)], TREE[:5])
        self.assertEqual([p for p in TREE if anchors.is_test(p, KINDS)], [*TREE[:5], *TREE[7:9]])

    def test_acceptance_kind(self):
        tree = [*TREE, "tests/acceptance/t.py", "tests/acceptance/sub/x.rs"]
        got = {p: (k.name if (k := anchors.acceptance_kind(p)) else None) for p in tree}
        self.assertEqual({p for p, k in got.items() if k == "cargo"},
                         {"tests/acceptance/a.rs", "tests/acceptance/entry/mod.rs", "tests/acceptance/sub/x.rs"})
        self.assertEqual({p for p, k in got.items() if k == "python"}, {"tests/acceptance/t.py"})
        for p in ("tests/property/test_f01.rs", "tests/entry-kit/src/bim/x.rs", "tests/x/test_y.py",
                  "apps/studio/tests/property/rs51.spec.ts"):
            self.assertIsNone(got[p], p)
            self.assertIsNone(anchors.acceptance_kind(p, KINDS), p)
        self.assertEqual(anchors.acceptance_kind(SPEC, KINDS).name, "playwright")
        self.assertIsNone(anchors.acceptance_kind("tests/acceptance/../x.rs"))
        self.assertIsNone(anchors.acceptance_kind("apps/studio/tests/../tests/rs/a.spec.ts", KINDS))

    def test_kind_of_item_differs_from_kind_of_path_only_on_a_plain_py_acceptance_file(self):
        self.assertEqual(anchors.kind_of_item("tests/acceptance/t.py").name, "python")
        self.assertIsNone(anchors.kind_of_path("tests/acceptance/t.py"))
        for p in TREE:
            self.assertEqual(anchors.kind_of_item(p, KINDS), anchors.kind_of_path(p, KINDS), p)


class RowsTest(unittest.TestCase):
    def test_row_class(self):
        self.assertEqual(anchors.row_class({"entry": "cli: app x"}), Verb("cli"))
        self.assertEqual(anchors.row_class({"entry": "GET /x"}), Verb("http"))
        self.assertEqual(anchors.row_class({"entry": "ui: shell"}, KINDS), Declared(KINDS["playwright"]))
        self.assertEqual(anchors.row_class({"entry": "ui: shell"}), NoClass("ui"))
        self.assertEqual(anchors.row_class({"entry": "gui: x"}, KINDS), NoClass("gui"))

    def test_kind_of_row(self):
        k = anchors.kind_of_row
        rs, py = "tests/acceptance/a.rs::t", "tests/acceptance/t.py::test_x"
        self.assertEqual(k({"entry": "ui: shell", "acceptance": f"`{SPEC}::x`"}, KINDS).name, "playwright")
        self.assertEqual(k({"entry": "cli: app x", "acceptance": f"`{rs}`"}).name, "cargo")
        self.assertEqual(k({"entry": "cli: app x", "acceptance": f"{py}"}).name, "python")
        self.assertIsNone(k({"entry": "cli: app x", "acceptance": f"{rs}; {py}"}))
        self.assertEqual(k({"entry": "http: GET /x", "acceptance": f"{rs};"}).name, "cargo")
        self.assertIsNone(k({"entry": "gui: x", "acceptance": rs}, KINDS))
        self.assertIsNone(k({"entry": "cli: app x", "acceptance": "-"}))
        self.assertIsNone(k({"entry": "cli: app x", "acceptance": f"{SPEC}::x"}, KINDS))

    def test_acceptance_items(self):
        self.assertEqual(anchors.acceptance_items(" `a.rs::t` ;; b.py::x ; "), ["a.rs::t", "b.py::x"])
        self.assertEqual(anchors.acceptance_items("-"), ["-"])


class PropertyFileTest(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(anchors.property_file("F01", BUILTIN["cargo"]), "tests/property/test_f01.rs")
        self.assertEqual(anchors.property_file("F01", BUILTIN["python"]), "tests/property/test_f01.py")
        self.assertEqual(anchors.property_file("RS51", KINDS["playwright"]), "apps/studio/tests/property/rs51.spec.ts")

    def test_str_suffix_is_the_builtin_kind(self):
        for k in BUILTIN.values():
            self.assertEqual(anchors.property_file("F01", k.suffix), anchors.property_file("F01", k))
        self.assertEqual(anchors.property_file("F01"), anchors.property_file("F01", BUILTIN["python"]))
        self.assertRaises(KindError, anchors.property_file, "F01", ".ts")


PY = '''\
import pytest


class C:
    def t(self):
        def nested():
            pass

    class D:
        async def u(self):
            pass


async def test_a():
    pass
'''

SPEC_TEXT = '''\
import { test } from "@playwright/test";
// test.only("not code")
test.describe("group", () => {
  test("opens", async ({ page }) => {
    await test.step("s", async () => {});
  });
  test.skip('later', async () => {});
});
test.fixme(`broken`, async () => {
});
'''


class ListerDispatchTest(unittest.TestCase):
    def test_python_body(self):
        fns = anchors.test_fns("tests/acceptance/x.py", PY)
        self.assertEqual([f.id for f in fns], ["tests/acceptance/x.py::C::t", "tests/acceptance/x.py::C::D::u",
                                               "tests/acceptance/x.py::test_a"])
        self.assertEqual([f.path for f in fns], ["C::t", "C::D::u", "test_a"])
        self.assertEqual(fns[0].span, (5, 7))
        self.assertTrue(all(f.ignore == anchors.Ignore(anchors.IgnoreWhen.NEVER) and not f.proptest
                            and f.platform is None for f in fns))
        with self.assertRaises(ListerError) as cm:
            anchors.test_fns("tests/acceptance/x.py", "def broken(:\n")
        self.assertIn("does not parse", str(cm.exception))

    def test_spec_body(self):
        fns = anchors.test_fns(SPEC, SPEC_TEXT, None, KINDS)
        self.assertEqual([(f.id, f.ignore.when, f.span) for f in fns], [
            (f"{SPEC}::opens", anchors.IgnoreWhen.NEVER, (4, 6)),
            (f"{SPEC}::later", anchors.IgnoreWhen.ALWAYS, (7, 7)),
            (f"{SPEC}::broken", anchors.IgnoreWhen.ALWAYS, (9, 10))])

    def test_spec_refusals(self):
        for what, text in {"only": 'test.only("x", () => {});', "fail": 'test.fail("x", () => {});',
                           "conditional skip": 'test("x", () => { test.skip(cond, "why"); });',
                           "describe only": 'test.describe.only("g", () => {});',
                           "computed title": 'test(name, () => {});',
                           "duplicate title": 'test("x", () => {});\ntest("x", () => {});'}.items():
            with self.subTest(what), self.assertRaises(KindError):
                anchors.test_fns(SPEC, text, None, KINDS)

    def test_no_kind_or_no_lister(self):
        self.assertRaises(KindError, anchors.test_fns, SPEC, SPEC_TEXT)  # BUILTIN: a spec is of no kind
        self.assertRaises(KindError, anchors.test_fns, "src/lib.rs", "")
        vitest = anchors.kinds({"kinds": {"vitest": {**PLAYWRIGHT, "suffix": ".test.ts"}}})
        with self.assertRaises(KindError) as cm:
            anchors.test_fns("apps/studio/tests/a.test.ts", "", None, vitest)
        self.assertIn("no test lister", str(cm.exception))

    def test_cargo_body_unchanged(self):
        text = "#[test]\nfn a() {}\n"
        self.assertEqual(anchors.test_fns("tests/acceptance/r.rs", text), anchors.cargo_fns("tests/acceptance/r.rs", text))


if __name__ == "__main__":
    unittest.main()


class PlannedUnderKindsTest(unittest.TestCase):
    def test_a_named_spec_is_planned_under_its_kinds_only(self):
        import subprocess
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="kinds_planned_"))
        files = {"spec/FUNCTIONS.md": f"| id | status | acceptance |\n|---|---|---|\n| RS1 | planned | {SPEC}::x |\n"
                                      "| F1 | planned | tests/acceptance/a.rs::t |\n",
                 SPEC: 'test("x", () => {});\n', "tests/acceptance/a.rs": "#[test]\nfn t() {}\n"}
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        git = ["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "add"], check=True)
        self.assertEqual(anchors.named_tests(files["spec/FUNCTIONS.md"]), {"tests/acceptance/a.rs"})
        self.assertEqual(anchors.planned_tests(str(d), "HEAD"), {"tests/acceptance/a.rs"})
        self.assertEqual(anchors.planned_tests(str(d), "HEAD", kinds=KINDS), {"tests/acceptance/a.rs", SPEC})
