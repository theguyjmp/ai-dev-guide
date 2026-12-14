"""Studio spec rows (acceptance `studio/<pkg>/e2e/<stem>.spec.ts::test_<stem>_<words>`): spec_ts.py, the acceptance
lookup, pattern proof, the property and conftest rules, and `ui: studio <surface-id>` entries.

Run from the scripts dir: py -3 -m unittest tests.test_spec_rows
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import entry_match  # noqa: E402
import land  # noqa: E402
import plan_validate  # noqa: E402
import spec_ts  # noqa: E402
from tests.test_plan_validate import FAST, OK, Base  # noqa: E402

PATTERNS = ("# Patterns\n\n| id | pattern | rule |\n|---|---|---|\n| P01 | A pick selects | S20 |\n"
            "| P02 | Esc cancels | S20 |\n")
HEADER = ("| id | phase | module | deps | entry | acceptance | status | files | needs | rules |\n"
          "|---|---|---|---|---|---|---|---|---|---|\n")
PATH = "studio/teams/fab/e2e/rs54_12a.spec.ts"
GOOD = '''import { test } from "@studio/test";

test("test_rs54_12a_flat_pattern", async ({ page, surface, holds }) => {
  const s = await surface("sheet-metal-flat");
  await s.pick({ label: "a (b) {c}" });
  await holds("P01");
  await holds("P02");
});

// holds("P02") is only a comment here
test("test_rs54_12a_other", async ({ holds }) => {
  const re = /"holds\\("P01"\\)/;
  const t = `${"}"} holds("P01")`;
  await holds("P02" /* holds("P01") */);
});
'''


def row(rid="RS54.12a", acceptance=f"`{PATH}::test_rs54_12a_flat_pattern`", entry="ui: studio sheet-metal-flat",
        rules="P01, P02"):
    return (f"| {rid} | 101 | studio-fab | - | {entry} | {acceptance} | planned | studio/teams/fab/x.ts | stub "
            f"| {rules} |\n")


class Plan:
    """A scratch repo with one spec file and one row, checked by the same functions plan_validate runs."""

    def __init__(self, spec=GOOD, path=PATH, **kw):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / "spec").mkdir()
        (self.repo / "spec/PATTERNS.md").write_text(PATTERNS, encoding="utf-8")
        target = self.repo / path
        target.parent.mkdir(parents=True)
        target.write_text(spec, encoding="utf-8")
        self.problems = []
        self.rows = plan_validate.parse_functions(HEADER + row(**kw), self.problems, "F")
        plan_validate.check_rows(self.rows, None, self.repo, self.problems, "F")

    def text(self, *steps):
        for step in steps:
            step(self)
        return "\n".join(self.problems)

    def rules(self):
        paths = {"patterns": "spec/PATTERNS.md"}
        plan_validate.check_project_rules(self.rows, {}, paths, self.repo, self.problems, "F")

    def property(self):
        plan_validate.check_property(self.rows, {}, self.repo, self.problems, "F")

    def entry(self):
        self.problems += entry_match.entry_problems(self.repo, self.rows, "F")


class SpecReader(unittest.TestCase):
    def test_stem_is_one_function(self):
        self.assertEqual([spec_ts.stem(i) for i in ("RS54.12a", "U1", "E4", "RS5412a")],
                         ["rs54_12a", "u1", "e4", "rs5412a"])

    def test_block_runs_to_the_matching_close_through_strings_templates_regexes_and_comments(self):
        self.assertEqual(set(spec_ts.tests(GOOD)), {"test_rs54_12a_flat_pattern", "test_rs54_12a_other"})
        first = plan_validate.test_block(GOOD, "test_rs54_12a_flat_pattern", PATH)
        self.assertTrue(first.startswith("test(") and first.endswith("});"), first)
        self.assertNotIn("other", first)
        self.assertEqual(spec_ts.literals(GOOD, "test_rs54_12a_flat_pattern", "holds"), ["P01", "P02"])
        self.assertEqual(spec_ts.literals(GOOD, "test_rs54_12a_flat_pattern", "surface"), ["sheet-metal-flat"])
        self.assertEqual(spec_ts.literals(GOOD, "test_rs54_12a_other", "holds"), ["P02"])  # a comment, a regex and a
        self.assertEqual(spec_ts.literals(GOOD, "test_rs54_12a_other", "surface"), [])  # template are not calls
        self.assertEqual(plan_validate.test_block(GOOD, "test_rs54_12a_missing", PATH), "")

    def test_a_slash_after_a_keyword_starts_a_regex_and_leaks_nothing_into_the_next_test(self):
        text = ('test("test_a_x", async () => {\n  const f = (s) => { return /"/.test(s); };\n'
                '  surface("one");\n});\ntest("test_a_y", async () => {\n  holds("P01");\n});\n')
        self.assertEqual(set(spec_ts.tests(text)), {"test_a_x", "test_a_y"})
        self.assertEqual(spec_ts.literals(text, "test_a_x", "holds"), [])
        self.assertEqual(spec_ts.literals(text, "test_a_y", "holds"), ["P01"])
        for kw in ("typeof", "case", "do", "else", "in", "of", "void", "yield", "await", "delete", "instanceof", "new"):
            text = f'test("test_a_x", async () => {{ x = {kw} /"/; }});\ntest("test_a_y", () => {{ holds("P01"); }});\n'
            self.assertEqual(set(spec_ts.tests(text)), {"test_a_x", "test_a_y"}, kw)
        divided = 'test("test_a_x", () => { x = a / 2; holds("P01"); y = b / "c".length; });'
        self.assertEqual(spec_ts.literals(divided, "test_a_x", "holds"), ["P01"])

    def test_broken_source_is_not_a_traceback(self):
        for text in ('test("abc', 'test("a", () => { x = "a\\', "test(\"a\", () => { `abc\\", 'test("a\n"); holds("b")',
                     "test(\"a\", () => { holds(\"P01\"", "/*", "test(", 'test("a", () => { x = /[\\', "`${"):
            spec_ts.mask(text)
            self.assertIsInstance(spec_ts.tests(text), dict)
            self.assertEqual(spec_ts.literals(text, "a", "holds") in ([], ["P01"]), True)
        self.assertEqual(spec_ts.tests('test("abc'), {})
        self.assertEqual(spec_ts.tests('test("a\n"); holds("b")'), {})  # the name does not run into a later quote

    def test_a_comment_line_above_the_test_belongs_to_its_block(self):
        self.assertTrue(plan_validate.test_block(GOOD, "test_rs54_12a_other", PATH).startswith("// holds"))

    def test_only_a_double_quoted_literal_first_argument_counts(self):
        text = ("test('test_a_b', async () => { holds('P01'); surface(`x`); holds(id); xholds(\"P01\"); "
                "a.holds(\"P01\"); });")
        self.assertEqual(spec_ts.tests(text), {})
        text = 'test("test_a_b", async () => { holds(id); a.holds("P01"); xholds("P02"); holds ( "P03" ); });'
        self.assertEqual(spec_ts.literals(text, "test_a_b", "holds"), ["P03"])


class SpecRows(unittest.TestCase):
    def test_a_good_row_is_clean_and_stores_its_test(self):
        p = Plan()
        self.assertEqual(p.text(Plan.rules, Plan.property, Plan.entry), "")
        self.assertEqual(p.rows[0]["tests"], [(f"{PATH}::test_rs54_12a_flat_pattern", "test_rs54_12a_flat_pattern")])

    def test_wrong_path_is_malformed(self):
        for bad in ("studio/teams/fab/rs54_12a.spec.ts", "studio/teams/fab/e2e/rs54_12a.ts",
                    "studio/teams/Fab/e2e/rs54_12a.spec.ts", "studio/e2e/rs54_12a.spec.ts"):
            p = Plan(path=bad, acceptance=f"`{bad}::test_rs54_12a_flat_pattern`")
            self.assertIn("malformed acceptance", p.text(), bad)

    def test_missing_test_declaration(self):
        p = Plan(acceptance=f"`{PATH}::test_rs54_12a_absent`")
        self.assertIn(f'{PATH} has no test("test_rs54_12a_absent", ...)', p.text())

    def test_names_carry_the_dotted_id_stem(self):
        p = Plan(path="studio/teams/fab/e2e/rs5412a.spec.ts", acceptance="`studio/teams/fab/e2e/rs5412a.spec.ts"
                 "::test_rs54_12a_flat_pattern`")
        self.assertIn("must be named rs54_12a[_<slug>].spec.ts", p.text())
        p = Plan(spec=GOOD.replace("test_rs54_12a_flat", "test_rs5412a_flat"),
                 acceptance=f"`{PATH}::test_rs5412a_flat_pattern`")
        self.assertIn("must be named test_rs54_12a_<words>", p.text())

    def test_a_slug_after_the_stem_is_allowed(self):
        path = "studio/teams/fab/e2e/rs54_12a_flat.spec.ts"
        p = Plan(path=path, acceptance=f"`{path}::test_rs54_12a_flat_pattern`")
        self.assertEqual(p.text(), "")

    def test_a_cited_pattern_needs_a_holds_call_in_the_named_test(self):
        p = Plan(rules="P01, P02")
        self.assertEqual(p.text(Plan.rules), "")
        p = Plan(spec=GOOD, acceptance=f"`{PATH}::test_rs54_12a_other`", rules="P01, P02")
        self.assertIn("pattern P01 is not proven in its spec", p.text(Plan.rules))
        self.assertNotIn("pattern P02", p.text())

    def test_holds_only_in_a_comment_or_the_test_name_is_not_proof(self):
        spec = GOOD.replace('await holds("P01");', "// await holds(\"P01\");")
        self.assertIn("pattern P01 is not proven", Plan(spec=spec).text(Plan.rules))
        spec = GOOD.replace("flat_pattern", "p01_flat_pattern").replace('await holds("P01");', "")
        p = Plan(spec=spec, acceptance=f"`{PATH}::test_rs54_12a_p01_flat_pattern`")
        self.assertIn("pattern P01 is not proven", p.text(Plan.rules))

    def test_the_surface_call_is_required_and_must_match(self):
        self.assertEqual(Plan().text(Plan.entry), "")
        gone = Plan(spec=GOOD.replace('await surface("sheet-metal-flat");', "// surface(\"sheet-metal-flat\")"))
        self.assertIn("acceptance never invokes its entry `ui: studio sheet-metal-flat`", gone.text(Plan.entry))
        other = Plan(entry="ui: studio other-surface")
        self.assertIn("never invokes its entry `ui: studio other-surface`", other.text(Plan.entry))
        in_other_test = Plan(acceptance=f"`{PATH}::test_rs54_12a_other`")
        self.assertIn("never invokes", in_other_test.text(Plan.entry))

    def test_property_rule_skips_spec_rows(self):
        p = Plan()
        self.assertEqual(p.text(Plan.property), "")  # SpecPlan covers the conftest rule through the whole gate
        self.assertNotIn("property", p.rows[0])

    def test_a_mixed_row_proves_patterns_in_its_spec_not_in_a_python_or_rust_comment(self):
        p = Plan(acceptance=f"`{PATH}::test_rs54_12a_other`; `tests/acceptance/a.rs::t`")
        (p.repo / "tests/acceptance").mkdir(parents=True, exist_ok=True)
        (p.repo / "tests/acceptance/a.rs").write_text("// P01 proves the pick\n#[test]\nfn t() {}\n", encoding="utf-8")
        p.rows[0]["tests"].append(("tests/acceptance/a.rs::t", "t"))
        self.assertIn("pattern P01 is not proven in its spec", p.text(Plan.rules))

    def test_a_surface_entry_is_checked_in_spec_tests_only(self):
        p = Plan(path="tests/acceptance/a.rs", acceptance="`tests/acceptance/a.rs::t`", spec="#[test]\nfn t() {}\n")
        self.assertEqual(p.text(Plan.entry), "")

    def test_the_fault_hook_check_reads_a_spec_block(self):
        hit = plan_validate.test_block(GOOD, "test_rs54_12a_flat_pattern", PATH)
        self.assertIn("surface(", hit)
        self.assertEqual(plan_validate.test_block(GOOD, "test_rs54_12a_flat_pattern", "tests/acceptance/a.py"), "")

    def test_the_kind_is_decided_by_path(self):
        self.assertTrue(spec_ts.is_spec(PATH))
        self.assertFalse(spec_ts.is_spec("tests/acceptance/a.rs"))
        self.assertEqual(entry_match.tokens("ui: studio app"), ("studio", ["app"]))
        self.assertEqual(entry_match.tokens("gui: studio app")[0], "")
        self.assertEqual(entry_match.tokens("ui: pick face")[0], "")

    def test_dotted_ids_pass_deps_needs_and_green_with(self):
        dep = ("| RS54.1 | 101 | studio-fab | - | cli: tool a | `tests/acceptance/a.rs::t` | planned | a.rs | stub "
               "| - |\n")
        text = HEADER + dep + row().replace("| - | ui:", "| RS54.1 | ui:").replace("| stub |", "| RS54.1:behaviour |")
        problems = []
        rows = plan_validate.parse_functions(text, problems, "F")
        self.assertEqual([r["id"] for r in rows], ["RS54.1", "RS54.12a"])
        self.assertEqual(plan_validate.row_deps(rows[1]), ["RS54.1"])
        self.assertEqual(plan_validate.GREEN_WITH.findall("// goes green with RS54.12a."), ["RS54.12a"])
        plan_validate.check_needs(rows, problems, "F")
        self.assertEqual(problems, [])


STUDIO_ARCH = """# Architecture

## Module studio-fab
Paths: studio/teams/fab/
Depends on: -
- `flatPattern() -> void` [RS54.12a]
  Packet: edit studio/teams/fab/x.ts after `main`; calls -; test playwright e2e/rs54_12a.spec.ts

""" + """## Policies
Concurrency: studio-fab - single page
Persistence: studio-fab - none
Errors: studio-fab - shown in the status bar
Untrusted input: studio-fab - none
Retries: studio-fab - none
Concurrent writers: -
Multi-store writes: -
Boundaries: -
Domain rules: -
"""
STUDIO_TOML = (f"[commands]\ntest = '{OK}'\nacceptance = '{OK} {{test}}'\nlint = '{OK}'\ndup = '{OK}'\n"
               f"literals = '{FAST}'\n"
               f"shape = '{FAST}'\ncycles = '{FAST}'\nentry_lint = '{FAST}'\n"
               "[commands.acceptance_by]\n\"studio/**/e2e/*.spec.ts\" = 'pnpm -C studio check --specs {file}'\n"
               "[limits]\nmax_parallel = 4\n"
               "[paths]\nfunctions = 'spec/FUNCTIONS.md'\npatterns = 'spec/PATTERNS.md'\n")


class MixedProperty(unittest.TestCase):
    """A plan with Rust or Python rows beside a spec row: the property rule binds the others, never the spec row."""

    def check(self, other_path):
        p = Plan()
        (p.repo / other_path).parent.mkdir(parents=True)
        source = "#[test]\nfn t() {}\n" if other_path.endswith(".rs") else "def t():\n    pass\n"
        (p.repo / other_path).write_text(source, encoding="utf-8")
        other = f"| E1 | 1 | m | - | cli: tool a | `{other_path}::t` | planned | a | stub | - |\n"
        rows = plan_validate.parse_functions(HEADER + row() + other, [], "F")
        problems = []
        plan_validate.check_rows(rows, None, p.repo, problems, "F")
        self.assertEqual(problems, [])
        plan_validate.check_property(rows, {}, p.repo, problems, "F")
        return problems

    def test_rust_plan_asks_a_property_file_of_the_rust_row_only(self):
        problems = self.check("tests/acceptance/a.rs")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(" E1: no property tests", problems[0])

    def test_python_plan_asks_a_property_file_of_the_python_row_only(self):
        problems = self.check("tests/acceptance/a.py")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(" E1: no property tests", problems[0])


class SpecPlan(Base):
    """The whole gate on a plan whose only row is a spec row: no conftest, no property file, nothing Python."""

    def plan(self, spec=GOOD, **kw):
        root = Path(tempfile.mkdtemp(prefix="pv_studio_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        files = {"spec/FUNCTIONS.md": "# Functions\n\n" + HEADER + row(**kw), "spec/ARCHITECTURE.md": STUDIO_ARCH,
                 "spec/PATTERNS.md": PATTERNS, "overhaul.toml": STUDIO_TOML, PATH: spec,
                 "studio/teams/fab/x.ts": "export const x = 1;\n", "tests/acceptance/.keep": ""}  # the dir exists
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return root

    def test_a_dotted_spec_row_validates_clean(self):
        self.assertEqual(self.problems(self.plan()), [])

    def test_a_spec_with_no_acceptance_by_glob_is_a_problem_not_a_cargo_run(self):
        root = self.plan()
        toml = root / "overhaul.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace("studio/**/e2e/", "other/"), encoding="utf-8")
        self.only(self.problems(root), "is a Studio spec but no [commands.acceptance_by] glob matches it")

    def test_planted_bad_variants_each_fail_clearly(self):
        bad = {
            "no holds": (dict(spec=GOOD.replace('await holds("P01");', "")), "pattern P01 is not proven in its spec"),
            "no surface": (dict(spec=GOOD.replace("surface(", "other(")), "never invokes its entry"),
            "no test": (dict(acceptance=f"`{PATH}::test_rs54_12a_absent`"), "has no test(\"test_rs54_12a_absent\""),
            "wrong stem": (dict(acceptance=f"`{PATH}::test_rs5412a_flat`"), "has no test("),
        }
        for name, (kw, needle) in bad.items():
            with self.subTest(name):
                self.only(self.problems(self.plan(**kw)), needle)


class LandSide(unittest.TestCase):
    NODE = f"{PATH}::test_rs54_12a_flat_pattern"
    BY = {"default": "pytest {test}", "by": [("studio/**/e2e/*.spec.ts", "pnpm -C studio check --specs {file}")],
          "heavy": None}

    def test_a_spec_never_runs_under_the_default_template(self):
        want = f"pnpm -C studio check --specs {PATH}"
        self.assertEqual(land.acceptance_cmds(self.BY, [self.NODE]), [(self.NODE, want)])
        for template in ("pytest {test}", {**self.BY, "by": []}):
            with self.assertRaises(land.LandFail):
                land.acceptance_cmds(template, [self.NODE])
        self.assertEqual(land.acceptance_cmds("pytest {test}", ["tests/acceptance/a.py::t"])[0][1], "pytest t")

    def test_a_builder_may_not_edit_a_spec_or_plan_data(self):
        for path in (PATH, "studio/app/e2e/u1.spec.ts", "spec/FUNCTIONS.md", "tests/acceptance/a.rs", "overhaul.toml"):
            self.assertTrue(land.is_plan_path(path), path)
        for path in ("studio/teams/fab/x.ts", "src/a.py", "studio/specs.md"):
            self.assertFalse(land.is_plan_path(path), path)


class CrossOwners(unittest.TestCase):
    def test_a_surface_row_owns_no_verb(self):
        rows = [{"id": "A", "entry": "ui: studio app"}, {"id": "B", "entry": "cli: app"},
                {"id": "C", "entry": "cli: tool other"}]
        real = entry_match.read_calls
        entry_match.read_calls = lambda repo, r: (["app"] if r["id"] == "C" else [], set(), [])
        matches = entry_match.matches
        entry_match.matches = lambda kind, calls, parts, uses=(): (any(c in parts for c in calls), "")
        try:
            p = entry_match.cross_problems(Path("."), rows, "F", lambda rid: {"A"} if rid == "C" else set())
        finally:
            entry_match.read_calls, entry_match.matches = real, matches
        self.assertEqual(len(p), 1, p)
        self.assertIn("add B to deps", p[0])


if __name__ == "__main__":
    unittest.main()
