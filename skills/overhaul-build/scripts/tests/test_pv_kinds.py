"""pv's rules for `ui:` rows and a test's kind read only from anchors (plan B20, studio-seams-core.md): ACCEPT is the
item shape and anchors.acceptance_kind its location, the row check by TestFn ids, kind agreement, a `ui:` row's census
and verb dep, the NoClass refusal, the conftest rule and check_property per row by kind, --run on built-in kinds only,
and the suffix guard over plan_validate.py and entry_match.py. Run from the scripts dir:  py -3 -m unittest"""
import ast
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402
import entry_match  # noqa: E402
import plan_validate as pv  # noqa: E402
import test_plan_validate as tpv  # noqa: E402  (the toy repo: Base.make, row, table, ARCH, toml)

PLAYWRIGHT = {"suffix": ".spec.ts", "dirs": ["apps/studio/tests"], "property_dir": "apps/studio/tests/property",
              "property_name": "{id}", "entries": ["ui"]}
KINDS = anchors.kinds({"kinds": {"playwright": PLAYWRIGHT}})
KINDS_TOML = ("\n[kinds.playwright]\nsuffix = '.spec.ts'\ndirs = ['apps/studio/tests']\n"
              "property_dir = 'apps/studio/tests/property'\nproperty_name = '{id}'\nentries = ['ui']\n")
SPEC = "apps/studio/tests/rs/rs51_shell.spec.ts"
RS51 = f"{SPEC}::test_rs51_shell"
SHELL_SPEC = 'import { test } from "@playwright/test";\n\ntest("test_rs51_shell", async ({ page }) => {\n  await page.goto("/");\n});\n'
CENSUS = "apps/studio/tests/property/f004.spec.ts"
SHELL_SRC = "apps/studio/src/shell.ts"
WANT = "(want <test file>::<test>)"
FL = "spec/FUNCTIONS.md"
ARCH = tpv.ARCH.replace("## Policies", "## Module studio\nPaths: apps/studio/src/\nDepends on: calc\n"
                        "- `shell() -> void` [F004]\n  Packet: edit apps/studio/src/shell.ts after `shell`; calls -; "
                        f"test playwright {SPEC}\n\n## Policies")


VERB = tpv.row(entry="`cli: tiny add A B`")  # F001, the verb a ui row presents (a direct `cli:` dep)


def census(*titles, skip=()):
    return 'import { test } from "@playwright/test";\n\n' + "".join(
        f'test{".skip" if t in skip else ""}("{t}", async () => {{}});\n' for t in titles)


def ui_row(acc=RS51, deps="F001", files=SHELL_SRC, entry="`ui: shell`", status="planned", i="F004"):
    return tpv.row(i, "2", "studio", deps, entry, acc, status, files)


class UiPlans(tpv.Base):
    def ui(self, *rows, kinds=True, files=None):
        """The toy plan plus `rows` (a ui row by default), the studio files and [kinds.playwright] (`kinds`)."""
        root = self.make(tpv.table(VERB, tpv.R2, tpv.r3(), *(rows or (ui_row(),))), arch=ARCH,
                         toml_text=tpv.toml() + (KINDS_TOML if kinds else ""))
        base = {SPEC: SHELL_SPEC, CENSUS: census("census_a", "census_b"), SHELL_SRC: "export function shell() {}\n"}
        base.update(files or {})
        for rel, text in base.items():
            if text is not None:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
        return root

    def lines(self, root, **kw):
        return self.problems(root, **kw)


class AcceptLocation(UiPlans):
    def test_builtin_items_admitted_as_today(self):
        self.assertEqual(pv.item_kind("tests/acceptance/t.py::test_x").name, anchors.PYTHON)
        self.assertEqual(pv.item_kind("tests/acceptance/sub/x.rs::t").name, anchors.CARGO)
        self.assertEqual(pv.item_kind(RS51, KINDS).name, "playwright")
        self.assertIsNone(pv.item_kind(RS51))  # no [kinds]: no kind's acceptance dir

    def test_property_items_are_malformed(self):
        cli = tpv.row("F004", "2", "calc", "F001", "`tiny add A B`", "tests/property/test_f01.rs::prop_x", "planned")
        out = self.lines(self.ui(cli))
        self.assertIn(f"{FL}:8 F004: malformed acceptance 'tests/property/test_f01.rs::prop_x' {WANT}", out)
        out = self.lines(self.ui(ui_row(acc=f"{CENSUS}::census_a")))
        self.assertIn(f"{FL}:8 F004: malformed acceptance '{CENSUS}::census_a' {WANT}", out)

    def test_dotdot_refused_by_the_kind_alone(self):
        out = self.lines(self.ui(ui_row(acc="apps/studio/tests/rs/../x.spec.ts::t")))
        self.assertIn(f"{FL}:8 F004: malformed acceptance 'apps/studio/tests/rs/../x.spec.ts::t' {WANT}", out)
        cli = tpv.row("F004", "2", "calc", "F001", "`tiny add A B`", "tests/acceptance/../x.py::test_x", "planned")
        self.assertIn(f"{FL}:8 F004: malformed acceptance 'tests/acceptance/../x.py::test_x' {WANT}",
                      self.lines(self.ui(cli)))
        consts = [n.value for n in ast.walk(ast.parse((SCRIPTS / "plan_validate.py").read_text(encoding="utf-8")))
                  if isinstance(n, ast.Constant)]
        self.assertNotIn("..", consts)  # pv's own `..` test is gone: Kind.accepts is the one refusal

    def test_no_and_malformed_acceptance_whole_lines(self):
        problems = []
        rows = pv.parse_functions(tpv.table(tpv.row(acc=""), tpv.row("F002", acc="x")), problems, FL)
        pv.check_rows(rows, None, Path("."), problems, FL)
        self.assertIn(f"{FL}:5 F001: no acceptance {WANT}", problems)
        self.assertIn(f"{FL}:6 F002: malformed acceptance 'x' {WANT}", problems)


class UiRows(UiPlans):
    def test_clean_ui_plan_passes(self):
        self.assertEqual(self.routed(self.ui()), [])

    def test_rs51_found_by_the_row_check_and_a_missing_title_is_one_line(self):
        root = self.ui(ui_row(acc=f"{SPEC}::test_rs51_gone"))
        self.assertEqual([x for x in self.routed(root) if "F004" in x],
                         [f"{FL}:8 F004: {SPEC} has no test test_rs51_gone"])

    def test_refusals(self):
        cases = {
            "no verb dep": (dict(row=ui_row(deps="-")), "ui row depends on no cli: or http: row"),
            "no census": (dict(files={CENSUS: None}), f"no census: write {CENSUS}"),
            "4 census tests": (dict(files={CENSUS: census("a", "b", "c", "d")}), f"{CENSUS} has 4 tests, want 1 to 3"),
            "ignored census test": (dict(files={CENSUS: census("a", "b", skip=("b",))}), "census test 'b' is ignored"),
            "non-identifier title": (dict(files={CENSUS: census("a b")}), "census test 'a b' is not an identifier"),
            ".rs in files": (dict(row=ui_row(files=f"{SHELL_SRC}, src/x.rs")), "names src/x.rs, a cargo source"),
            "ui row listing a .rs test": (dict(row=ui_row(acc="tests/acceptance/x.rs::t")), "is a cargo test"),
        }
        for name, (kw, needle) in cases.items():
            with self.subTest(name):
                root = self.ui(kw.get("row", ui_row()), files=kw.get("files"))
                self.assertTrue(self.has(self.routed(root), "F004", needle), self.routed(root))

    def test_cli_row_listing_a_spec_is_a_kind_mismatch(self):
        cli = tpv.row("F004", "2", "calc", "F001", "`tiny add A B`", RS51, "planned")
        self.assertTrue(self.has(self.routed(self.ui(cli)), "F004", "is a playwright test"))

    def test_no_class_no_plan(self):
        gui = ui_row(entry="`gui: shell`")
        self.assertIn(f"{FL}:8: F004 entry prefix `gui:` is in no class: `cli:`, `http:`, `lib:` or a declared kind's",
                      self.routed(self.ui(gui)))
        self.assertTrue(self.has(self.routed(self.ui(ui_row(entry="`clu: shell`"))), "F004", "clu"))
        self.assertFalse(self.has(self.routed(self.ui(ui_row(entry="`gui: shell`", status="deferred"))), "F004"))
        self.assertIn(f"{FL}:8: F004 entry prefix `ui:` is in no class: `cli:`, `http:`, `lib:` or a declared kind's",
                      self.routed(self.ui(kinds=False)))  # [kinds.playwright] deleted under a planned ui row

    def test_census_counted_through_test_fns(self):
        with mock.patch.object(pv.anchors, "test_fns", wraps=anchors.test_fns) as fns:
            self.problems(self.ui())
        self.assertIn(CENSUS, [c.args[0] for c in fns.call_args_list])

    def test_run_starts_no_playwright(self):
        root = self.ui()
        ran = []

        def run_ids(acc, nodes, *a, **kw):
            ran.extend(nodes)
            return {n: SimpleNamespace(outcome=anchors.IdOutcome.FAIL, why="") for n in nodes}
        notes = []
        with mock.patch.object(pv.drive.land_mod, "run_ids", run_ids), \
                mock.patch.object(pv.drive.land_mod, "gated", lambda repo, nodes: {}):
            out = pv.validate(root, run=True, notes=notes)[0]
        self.assertTrue(ran and not any(".spec.ts" in n for n in ran), ran)
        self.assertIn(f"{FL}:8 F004: pv runs built-in kinds only: playwright not run", notes)
        self.assertFalse(self.has(out, "F004", "PASS"), out)


class PerKind(unittest.TestCase):
    def test_conftest_rule_counts_python_items_only(self):
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="pv_conftest_"))
        (root / "tests" / "acceptance").mkdir(parents=True)
        cargo = {"acceptance": "tests/acceptance/x.rs::t", "entry": "`tiny add A B`"}
        spec = {"acceptance": RS51, "entry": "`ui: shell`"}
        python = {"acceptance": "tests/acceptance/t.py::test_x", "entry": "`tiny add A B`"}
        for rows, want in (([spec, cargo], 0), ([spec, python], 1), ([], 1)):
            problems = []
            pv.check_conftest(rows, root, problems, KINDS)
            self.assertEqual(len(problems), want, (rows, problems))

    def test_check_property_by_each_rows_kind(self):
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="pv_prop_"))
        rows = [{"rid": "F001", "line": 5, "entry": "`tiny add A B`", "acceptance": "tests/acceptance/t.py::test_x"},
                {"rid": "F002", "line": 6, "entry": "`tiny sub A B`", "acceptance": "tests/acceptance/x.rs::t"}]
        problems = []
        pv.check_property(rows, {}, root, problems, FL)
        self.assertEqual(problems, [
            f"{FL}:5 F001: no property tests: write tests/property/test_f001.py with 1 to 3 Hypothesis @given tests",
            f"{FL}:6 F002: no property tests: write tests/property/test_f002.rs with 1 to 3 #[test] fns inside proptest!"])


GUARDED = ("plan_validate.py", "entry_match.py")
ALLOW = {("check_stubs", ".py"): 1, ("check_stubs", ".rs"): 1, ("<module>", ".py"): 1, ("<module>", ".rs"): 1}
LOCATION = re.compile(r"tests/acceptance|py\|rs|rs\|py")


def guard(name, text):
    """Lines of the suffix guard over one module's source: a `.py`/`.rs` string constant outside ALLOW (f-string parts
    do not count), or a re.compile argument holding `tests/acceptance` or a py|rs alternation."""
    out, seen, tree = [], {}, ast.parse(text)
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}

    def owner(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return "<module>"

    def in_fstring(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, ast.JoinedStr):
                return True
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in (".py", ".rs") and not in_fstring(node):
            key = (owner(node), node.value)
            seen[key] = seen.get(key, 0) + 1
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "compile" \
                and getattr(node.func.value, "id", None) == "re":
            for a in node.args:
                for c in ast.walk(a):
                    if isinstance(c, ast.Constant) and isinstance(c.value, str) and LOCATION.search(c.value):
                        out.append(f"{name}:{c.lineno}: re.compile holds an acceptance location {c.value!r}")
    out += [f"{name}: {v!r} {n}x in {f} (allowed {ALLOW.get((f, v), 0)})" for (f, v), n in sorted(seen.items())
            if n > ALLOW.get((f, v), 0)]
    return out


class SuffixGuard(unittest.TestCase):
    def source(self, name):
        return (SCRIPTS / name).read_text(encoding="utf-8")

    def test_guard_passes_on_the_skill(self):
        for name in GUARDED:
            self.assertEqual(guard(name, self.source(name)), [])

    def test_guard_fails_on_planted_reads(self):
        text = self.source("plan_validate.py")
        planted = text.replace("def check_rows(rows, mods, repo, problems, flabel",
                               "def check_rows(rows, mods, repo, problems, flabel, _x='a'.endswith('.rs')", 1)
        self.assertNotEqual(planted, text)
        self.assertTrue(any("check_rows" in x for x in guard("plan_validate.py", planted)))
        for pattern in (r'r"^tests/acceptance/[\w./-]+\.(py|rs)(::[A-Za-z_]\w*)+$"', r'r"\.(py|rs)$"',
                        r'"^tests/acceptance/"'):
            planted = text + f"\nOLD = re.compile({pattern})\n"
            self.assertTrue(any("re.compile" in x for x in guard("plan_validate.py", planted)), pattern)

    def test_no_plan_c_in_scripts(self):
        hits = [p.name for p in SCRIPTS.rglob("*.py") if "plan C" in p.read_text(encoding="utf-8", errors="replace")
                and p.name != Path(__file__).name]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
