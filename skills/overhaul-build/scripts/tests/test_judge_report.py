"""anchors.judge_report over a fixture cargo workspace (judge-files J1): each allow-list shape and its planted
off-list change, the off-list classes, protected inputs, fail closed, and proof_test_changes. Fixture names are
generic. Run from the scripts dir:  py -3 -m unittest tests.test_judge_report
"""
import contextlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
from anchors import ALLOWED, PathClass as C, ProofPaths  # noqa: E402

ROOT_TOML = """[package]
name = "app"
edition = "2021"

[workspace]
members = ["crates/*"]

[dependencies]
core-k = { path = "crates/k" }
serde = "1"
store = { path = "crates/store" }

[dev-dependencies]
kit = { path = "crates/kit" }
proptest = "1"
store = { path = "crates/store", features = ["fixture"] }

[[test]]
name = "acc"
path = "tests/acceptance/acc.rs"
"""
LOCK = """version = 3
[[package]]
name = "app"
version = "0.1.0"
dependencies = ["core-k", "kit", "proptest"]
[[package]]
name = "core-k"
version = "0.1.0"
dependencies = ["rand"]
[[package]]
name = "kit"
version = "0.1.0"
[[package]]
name = "rand"
version = "0.8.0"
source = "registry+https://example.invalid/index"
[[package]]
name = "proptest"
version = "1.0.0"
source = "registry+https://example.invalid/index"
"""
UNIT = "pub mod a;\npub fn k() {}\n\n#[cfg(test)]\nmod tests {\n    #[test]\n    fn t1() {\n        assert!(true);\n    }\n}\n"
FILES = {
    "Cargo.toml": ROOT_TOML, "Cargo.lock": LOCK, "build.rs": "fn main() {}\n", "src/lib.rs": "pub fn app() {}\n",
    "crates/k/Cargo.toml": '[package]\nname = "core-k"\ndescription = "k"\n\n[dependencies]\nrand = "0.8"\n'
                           '\n[dev-dependencies]\nstore = { path = "../store", features = ["extra"] }\n',
    "crates/k/src/lib.rs": UNIT, "crates/k/src/a.rs": "pub fn a() {}\n", "crates/k/lists_left.txt": "# left\na.rs 3\nb.rs 2\n",
    "crates/kit/Cargo.toml": '[package]\nname = "kit"\n', "crates/kit/src/lib.rs": "pub fn kit() {}\n",
    "crates/store/Cargo.toml": '[package]\nname = "store"\n\n[features]\nfixture = []\nextra = []\nplain = []\n',
    "crates/store/src/lib.rs": '#[cfg(feature = "fixture")]\npub mod fx;\n#[cfg(feature = "plain")]\npub mod pl;\n'
                               'pub mod ex;\npub fn s() {}\n',
    "crates/store/src/fx.rs": "pub fn f() {}\n", "crates/store/src/pl.rs": "pub fn p() {}\n",
    "crates/store/src/ex.rs": '#[cfg(feature = "extra")]\npub fn e() {}\n',
    "spec/FUNCTIONS.md": "| id | status | acceptance |\n|---|---|---|\n| r1 | planned | tests/acceptance/acc.rs::a_r1 |\n",
    "spec/DECISIONS.md": "d\n", "spec/ARCHITECTURE.md": "a\n",
    "tests/acceptance/acc.rs": "// reads ARCHITECTURE.md\n#[test]\nfn a_r1() {\n    assert!(true);\n}\n",
    "tests/fixtures/data.txt": "x 1\n", "overhaul.toml": '[commands]\ntest = "cargo test"\n\n[harness]\nmain_branch = "main"\n',
}
SRC = frozenset({"src/lib.rs", "crates/k/src/lib.rs", "crates/k/src/a.rs", "crates/store/src/fx.rs",
                 "crates/store/src/pl.rs", "crates/store/src/ex.rs", "crates/store/src/lib.rs"})
PATHS = ProofPaths(SRC, frozenset({"tests/acceptance/acc.rs::a_r1"}), frozenset({"tests/acceptance/acc.rs"}))


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = cls.tmp.name
        cls.git("init", "-q", "-b", "main")
        cls.git("config", "user.email", "t@e.x")
        cls.git("config", "user.name", "t")
        cls.write(FILES)
        cls.base = cls.commit("plan: r1")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def git(cls, *args):
        return subprocess.run(["git", "-C", cls.repo, *args], capture_output=True, text=True, check=True).stdout.strip()

    @classmethod
    def write(cls, files):
        for rel, text in files.items():
            p = Path(cls.repo, rel)
            if text is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")

    @classmethod
    def commit(cls, msg):
        cls.git("add", "-A")
        cls.git("commit", "-q", "--allow-empty", "-m", msg)
        return cls.git("rev-parse", "HEAD")

    @contextlib.contextmanager
    def based(self, files, msg):
        """A temporary class base: the class base with `files` written, committed."""
        self.git("checkout", "-q", "--detach", type(self).base)
        self.write(files)
        old, type(self).base = type(self).base, self.commit(msg)
        try:
            yield
        finally:
            type(self).base = old

    def push(self, files):
        self.git("checkout", "-q", "--detach", self.base)
        self.write(files)
        return self.commit("push")

    def report(self, files, paths=PATHS, **kw):
        return anchors.judge_report(self.repo, self.base, self.push(files), paths, **kw)

    def cls_of(self, files, path=None, **kw):
        path = path or next(iter(files))
        return {e.path: e.cls for e in self.report(files, **kw).entries if e.cls is not C.INPUT}[path]

    def inputs(self, files):
        return {e.input for e in self.report(files).entries if e.cls is C.INPUT}


class ShapesTest(Fixture):
    def test_row_src_and_its_off_list_cases(self):
        self.assertEqual(self.cls_of({"src/lib.rs": "pub fn app() { }\npub fn more() {}\n"}), C.ROW_SRC)
        self.assertEqual(self.cls_of({"crates/k/src/a.rs": "pub fn a() { let _x = 1; }\n"}), C.ROW_SRC)
        self.assertEqual(self.cls_of({"src/lib.rs": None}), C.OTHER)
        self.assertEqual(self.cls_of({"crates/k/src/a.rs": "pub fn a() { let _x = 1; }\n"},
                                     paths=ProofPaths(frozenset(), PATHS.ids)), C.SOURCE)

    def test_row_src_comes_from_the_kinds(self):  # N38: a built-in python row source is ROW_SRC like a .rs one
        py = ProofPaths(SRC | {"tools/gen.py"}, PATHS.ids, PATHS.tests)
        self.assertEqual(self.cls_of({"tools/gen.py": "def gen():\n    return 1\n"}, paths=py), C.ROW_SRC)
        self.assertEqual(self.cls_of({"tools/gen.py": "def gen():\n    return 1\n"}), C.SOURCE)
        self.assertNotIn(self.cls_of({"tests/helper.py": "X = 1\n"},
                                     paths=ProofPaths(SRC | {"tests/helper.py"}, PATHS.ids, PATHS.tests)), ALLOWED)
        self.assertEqual(self.cls_of({"notes.txt": "x\n"}, paths=ProofPaths(SRC | {"notes.txt"}, PATHS.ids)),
                         C.OTHER)  # no kind's suffix: never a row source

    def test_build_script_is_other_and_an_input(self):
        self.assertEqual(self.cls_of({"build.rs": "fn main() { println!(); }\n"}), C.OTHER)
        self.assertIn("file:build.rs", self.inputs({"build.rs": "fn main() { println!(); }\n"}))
        got = self.inputs({"Cargo.toml": ROOT_TOML.replace('edition = "2021"', 'edition = "2021"\nbuild = "gen.rs"'),
                           "gen.rs": "fn main() {}\n"})
        self.assertLessEqual({"tomlof:Cargo.toml#package", "file:gen.rs"}, got)

    def test_a_dev_gated_file_is_shared_even_when_a_cell_names_it(self):
        self.assertEqual(self.cls_of({"crates/store/src/fx.rs": "pub fn f() { }\npub fn g() {}\n"}), C.SHARED_TEST)
        self.assertEqual(self.cls_of({"crates/store/src/ex.rs": '#[cfg(feature = "extra")]\npub fn e() { }\n'}),
                         C.SHARED_TEST)  # a feature only another crate's dev-dependency enables
        self.assertEqual(self.cls_of({"crates/store/src/pl.rs": "pub fn p() { }\n"}), C.ROW_SRC)  # no test enables it


    def test_the_unit_test_rule(self):
        changed = UNIT.replace("assert!(true)", "assert!(1 == 1)")
        self.assertEqual(self.cls_of({"crates/k/src/lib.rs": changed}), C.ROW_SRC)  # proof-free crate
        added = UNIT.replace("    #[test]\n    fn t1", "    #[test]\n    fn t_new() {}\n\n    #[test]\n    fn t1")
        self.assertEqual(self.cls_of({"crates/k/src/lib.rs": added}), C.ROW_SRC)
        ignored = UNIT.replace("    #[test]\n    fn t1", "    #[test]\n    #[ignore]\n    fn t_new() {}\n\n    #[test]\n    fn t1")
        self.assertEqual(self.cls_of({"crates/k/src/lib.rs": ignored}), C.OTHER)
        removed = UNIT[:UNIT.index("\n#[cfg(test)]")] + "\n"
        self.assertEqual(self.cls_of({"crates/k/src/lib.rs": removed}), C.ROW_SRC)
        named = ProofPaths(SRC, PATHS.ids | {"crates/k/src/lib.rs::t1"}, PATHS.tests)
        self.assertEqual(self.cls_of({"crates/k/src/lib.rs": changed}, paths=named), C.ROW_TEST)

    def test_shrink_lists(self):
        path = "crates/k/lists_left.txt"
        self.assertEqual(self.cls_of({path: "# left\na.rs 2\n"}), C.SHRINK_LOWERED)
        self.assertEqual(self.cls_of({path: "# left\na.rs 4\nb.rs 2\n"}), C.OTHER)
        self.assertEqual(self.cls_of({path: "# left\na.rs 3\nb.rs 2\nc.rs 1\n"}), C.OTHER)
        self.assertEqual(self.cls_of({"tests/fixtures/data.txt": "x 0\n"}), C.SHARED_TEST)

    def test_cargo_manifests_and_the_lock(self):
        k = FILES["crates/k/Cargo.toml"]
        self.assertEqual(self.cls_of({"crates/k/Cargo.toml": k.replace('"0.8"', '"0.9"')}), C.CARGO_PRODUCT)
        self.assertEqual(self.cls_of({"crates/k/Cargo.toml": k.replace('"k"', '"kk"')}), C.CARGO_PRODUCT)
        self.assertEqual(self.cls_of({"crates/k/Cargo.toml": k.replace('rand = "0.8"', 'rand = { version = "0.8", '
                                                                       'features = ["x"] }')}), C.OTHER)
        self.assertEqual(self.cls_of({"Cargo.toml": ROOT_TOML.replace("2021", "2024")}), C.OTHER)
        self.assertEqual(self.cls_of({"Cargo.lock": LOCK.replace('"0.8.0"', '"0.8.1"')}), C.LOCK_PRODUCT)
        bump = {"Cargo.lock": LOCK.replace('"1.0.0"', '"1.0.1"')}
        self.assertEqual(self.cls_of(bump), C.OTHER)
        self.assertIn("tomlof:Cargo.lock#package", self.inputs(bump))

    def test_spec_docs_status_files_and_the_rest(self):
        self.assertEqual(self.cls_of({"spec/DECISIONS.md": "e\n"}), C.SPEC_DOC)
        self.assertEqual(self.cls_of({"spec/ARCHITECTURE.md": "b\n"}), C.OTHER)  # a test file names it
        self.assertEqual(self.cls_of({"HANDOFF-build-R1.md": "h\n"}), C.STATUS_FILE)
        self.assertEqual(self.cls_of({"HANDOFF-build-R1.md": "h\n", "tests/fixtures/h.txt": "HANDOFF\n"},
                                     "HANDOFF-build-R1.md"), C.OTHER)
        self.assertEqual(self.cls_of({"tools/held-rows.txt": "r1\n"}), C.OTHER)
        self.assertEqual(self.cls_of({"spec/FUNCTIONS.md": FILES["spec/FUNCTIONS.md"].replace("a_r1", "a_r2")}), C.OTHER)
        self.assertEqual(self.cls_of({"tests/acceptance/new.rs": "#[test]\nfn n() {}\n"},
                                     named=frozenset({"tests/acceptance/new.rs"})), C.ROW_TEST)

    def test_own_test_fn(self):
        acc = FILES["tests/acceptance/acc.rs"]
        self.assertEqual(self.cls_of({"tests/acceptance/acc.rs": acc + "\n#[test]\nfn own_extra() {}\n"}), C.OWN_TEST_FN)
        for bad in (acc + "\n#[test]\n#[ignore]\nfn own_extra() {}\n", acc.replace("true", "1 == 1"),
                    acc + "\n#[test]\nfn a_r1_b() {}\n// a_r1_b\n"):
            self.assertNotEqual(self.cls_of({"tests/acceptance/acc.rs": bad}), C.OWN_TEST_FN, bad)

    def test_derived_index(self):
        files = {"spec/INDEX.md": "# index\n"}
        self.assertEqual(self.cls_of(files, index=lambda: {"spec/INDEX.md": "# index\n"}), C.DERIVED_INDEX)
        self.assertEqual(self.cls_of(files, index=lambda: {"spec/INDEX.md": "# other\n"}), C.OTHER)
        self.assertEqual(self.cls_of(files), C.OTHER)  # no writer given: fail closed


class PlanCasesTest(Fixture):
    """The plan's remaining planted changes (judge-files J1 tests), one assertion each."""
    def test_more_cfg_test_shapes_in_a_proof_free_crate(self):
        k = "crates/k/src/lib.rs"
        for changed in (UNIT.replace("        assert!(true);", "        return;\n        assert!(true);"),
                        UNIT.replace("mod tests {", "mod tests {\n    use super::k;"),
                        UNIT + "\n#[cfg(test)]\nmod more {\n    #[test]\n    fn m1() {}\n}\n"):
            self.assertEqual(self.cls_of({k: changed}), C.ROW_SRC, changed)
        stub = UNIT + "\n#[cfg(test)]\nmod r1_plan {\n    #[test]\n    #[ignore]\n    fn stub() {}\n}\n"
        self.assertEqual(self.cls_of({k: stub}), C.OTHER)  # a new fn carrying #[ignore]
        with self.based({k: stub}, "plan: r1 stub"):
            self.assertEqual(self.cls_of({k: UNIT}), C.ROW_SRC)  # the row's own stub removed, no new test fn

    def test_a_helper_in_a_crate_a_test_list_names_is_other(self):
        named = ProofPaths(SRC, PATHS.ids | {"crates/k/src/lib.rs::t1"}, PATHS.tests)
        helper = "pub fn a() {}\n\n#[cfg(test)]\nmod help {\n    pub fn h() -> u8 { 1 }\n}\n"
        with self.based({"crates/k/src/a.rs": helper}, "plan: helper"):
            self.assertEqual(self.cls_of({"crates/k/src/a.rs": helper.replace("1 }", "2 }")}, paths=named), C.OTHER)
            self.assertEqual(self.cls_of({"crates/k/src/a.rs": helper.replace("1 }", "2 }")}), C.ROW_SRC)

    def test_feature_gates(self):
        lib = FILES["crates/store/src/lib.rs"]
        inline = {"crates/store/src/fx.rs": "pub mod deep;\npub fn f() {}\n", "crates/store/src/fx/deep.rs": "pub fn d() {}\n"}
        with self.based(inline, "plan: deep"):
            self.assertEqual(self.cls_of({"crates/store/src/fx/deep.rs": "pub fn d() { }\npub fn e() {}\n"},
                                         paths=ProofPaths(SRC | {"crates/store/src/fx/deep.rs"}, PATHS.ids)), C.SHARED_TEST)
        self.assertEqual(self.cls_of({"crates/store/src/lib.rs": lib.replace("pub fn s() {}", "pub fn s() { }")},
                                     paths=PATHS), C.SHARED_TEST)  # the file holds a test-feature cfg

    def test_more_manifest_edits_are_other(self):
        k = FILES["crates/k/Cargo.toml"]
        for path, text in (("Cargo.toml", ROOT_TOML + '\n[workspace.package]\nedition = "2021"\n'),
                           ("Cargo.toml", ROOT_TOML.replace('proptest = "1"', 'proptest = "1.1"')),
                           ("crates/k/Cargo.toml", k + "\n[features]\nx = []\n"),
                           ("Cargo.toml", ROOT_TOML.replace('name = "acc"', 'name = "acc2"'))):
            self.assertEqual(self.cls_of({path: text}), C.OTHER, text)

    def test_more_inputs(self):
        self.assertEqual(self.inputs({"Cargo.toml": ROOT_TOML.replace('serde = "1"', 'serde = { version = "1", '
                                                                      'features = ["derive"] }')}), set())
        self.assertIn("tomlof:Cargo.toml#patch", self.inputs({"Cargo.toml": ROOT_TOML + '\n[patch.crates-io]\nserde = '
                                                                '{ path = "x" }\n'}))
        ws = ROOT_TOML + '\n[workspace.dependencies]\nkit = { path = "crates/kit" }\nserde = "1"\n'
        with self.based({"Cargo.toml": ws}, "plan: ws deps"):
            self.assertIn("tomlof:Cargo.toml#workspace.dependencies",
                          self.inputs({"Cargo.toml": ws.replace('{ path = "crates/kit" }', '{ path = "crates/kit2" }')}))
            self.assertNotIn("tomlof:Cargo.toml#workspace.dependencies",
                             self.inputs({"Cargo.toml": ws.replace('serde = "1"\n', 'serde = { version = "1", '
                                                                   'features = ["x"] }\n')}))
        bad_kind = FILES["overhaul.toml"] + '\n[kinds.web]\nsuffix = ".x"\n'
        self.assertIn("toml:kinds", self.inputs({"overhaul.toml": bad_kind}))
        harnessed = ROOT_TOML + "harness = false\n"
        with self.based({"Cargo.toml": harnessed}, "plan: a harness-free target"):
            self.assertEqual(self.inputs({"src/lib.rs": "pub fn app() { }\n"}), set())  # an unchanged entry
        renamed = self.report({"tests/fixtures/data.txt": None, "HANDOFF-x.md": "x 1\n"})
        self.assertEqual({e.path: e.cls for e in renamed.entries}.get("HANDOFF-x.md"), C.SHARED_TEST)
        grouped = ROOT_TOML + '\n[[test]]\nname = "more"\npath = "tests/acceptance/more.rs"\n'
        self.assertNotIn("tomlof:Cargo.toml#test", self.inputs({"Cargo.toml": grouped}))


class InputsTest(Fixture):
    def test_run_keys_and_test_targets(self):
        conf = FILES["overhaul.toml"]
        self.assertEqual(self.inputs({"overhaul.toml": conf.replace('"cargo test"', '"cargo test -q"')}),
                         {"toml:commands.test"})
        self.assertEqual(self.inputs({"overhaul.toml": conf.replace('"main"', '"trunk"')}), set())
        self.assertEqual(len(anchors.TEMPLATE_KEYS), 4)
        self.assertIn("tomlof:Cargo.toml#test", self.inputs({"Cargo.toml": ROOT_TOML + "harness = false\n"}))
        self.assertIn("file:.cargo/config.toml", self.inputs({".cargo/config.toml": "[build]\n"}))
        self.assertIn("file:crates/kit/Cargo.toml",
                      self.inputs({"crates/kit/Cargo.toml": '[package]\nname = "kit"\n\n[lib]\npath = "x.rs"\n'}))
        self.assertIn("tomlof:Cargo.toml#profile", self.inputs({"Cargo.toml": ROOT_TOML + "\n[profile.test]\nopt-level = 1\n"}))
        self.assertNotIn("tomlof:Cargo.toml#profile",
                         self.inputs({"Cargo.toml": ROOT_TOML + "\n[profile.release]\nopt-level = 1\n"}))


class FailClosedTest(Fixture):
    def test_an_unreadable_rev_and_a_bad_toml_raise(self):
        with self.assertRaises(anchors.AnchorsGitError):
            anchors.judge_report(self.repo, "nosuchrev", self.base, PATHS)
        with self.assertRaises(anchors.JudgeConfigError):
            self.report({"Cargo.toml": "[package\n"})


class ProofTestChangesTest(Fixture):
    def test_tokens_change_comments_do_not(self):
        rows = {"r1": (["tests/acceptance/acc.rs::a_r1"], "tests/property/test_r1.rs")}
        acc = FILES["tests/acceptance/acc.rs"]
        edited = self.push({"tests/acceptance/acc.rs": acc.replace("true", "false")})
        self.assertEqual(anchors.proof_test_changes(self.repo, self.base, edited, rows), ("tests/acceptance/acc.rs::a_r1",))
        comment = self.push({"tests/acceptance/acc.rs": acc.replace("assert!(true);", "assert!(true); // why")})
        self.assertEqual(anchors.proof_test_changes(self.repo, self.base, comment, rows), ())
        gone = self.push({"tests/acceptance/acc.rs": None})
        self.assertEqual(anchors.proof_test_changes(self.repo, self.base, gone, rows), ("tests/acceptance/acc.rs::a_r1",))


class GeneratedPathsTest(Fixture):
    """TG8e (function-tags 4): anchors reads the one typed list of generated spec paths (`generated`, TG8a's
    index_api.generated); `bytes` paths are byte-compared with the index writer, `check` paths (spec/tags/) are judged
    by the injected tags check, never regenerated."""
    TAGS = {"spec/tags/m.jsonl": '{"id": "skill:a.py:f"}\n'}
    INDEX = {"spec/INDEX.md": "# index\n"}

    def test_spec_tags_is_judged_by_the_tags_check(self):
        self.assertIn(C.DERIVED_TAGS, ALLOWED)
        self.assertEqual(self.cls_of(self.TAGS, tags=lambda: True), C.DERIVED_TAGS)
        self.assertEqual(self.cls_of(self.TAGS, tags=lambda: False), C.OTHER)
        self.assertEqual(self.cls_of(self.TAGS), C.OTHER)  # no check given: fail closed, never SPEC_DOC

    def test_the_byte_compare_reads_only_the_index_paths(self):
        got = {e.path: e.cls for e in self.report({**self.INDEX, **self.TAGS}, index=lambda: dict(self.INDEX),
                                                  tags=lambda: True).entries}
        self.assertEqual(got, {"spec/INDEX.md": C.DERIVED_INDEX, "spec/tags/m.jsonl": C.DERIVED_TAGS})

    def test_anchors_follows_the_one_generated_list(self):
        fake = (anchors.GenPath("spec/extra/", anchors.Regen.BYTES), anchors.GenPath("spec/side/", anchors.Regen.CHECK))
        with mock.patch.object(anchors, "generated", lambda p: next((g for g in fake if p.startswith(g.prefix)), None)):
            self.assertEqual(self.cls_of({"spec/extra/a.md": "x\n"}, index=lambda: {"spec/extra/a.md": "x\n"}),
                             C.DERIVED_INDEX)
            self.assertEqual(self.cls_of({"spec/side/b.jsonl": "{}\n"}, tags=lambda: True), C.DERIVED_TAGS)
            self.assertEqual(self.cls_of({"spec/side/b.jsonl": "{}\n"}, tags=lambda: False), C.OTHER)

    def test_no_second_list_of_index_paths_is_left(self):
        needle = "INDEX" + "_PATHS"  # split so this file is no hit
        hits = subprocess.run(["git", "grep", "-n", "-e", needle], cwd=SCRIPTS, capture_output=True, text=True)
        self.assertEqual((hits.returncode, hits.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
