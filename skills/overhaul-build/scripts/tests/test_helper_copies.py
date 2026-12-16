"""helper_copies: a test helper a change adds is refused when another test file or kit owns it; the index lists them."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import helper_copies  # noqa: E402
import index_api  # noqa: E402

OWNER = """use std::path::Path;

/// A dimension across part 1 in `view`; its id.
fn dimension(dir: &Path, view: u64) -> u64 {
    let d = probe::across(dir, PART, Some(view));
    d.as_u64().expect("dimension id")
}

/// The model of the scene.
fn model(dir: &Path) -> u64 {
    open(dir)
}

#[test]
fn test_reads() {
    dimension(Path::new("."), 1);
}
"""
COPY = OWNER.split("/// The model")[0]
RENAMED = COPY.replace("fn dimension", "fn dim_id").replace("let d ", "let id ").replace("    d.as", "    id.as")
HOMONYM = "use std::path::Path;\n\nfn model(dir: &Path, n: u8) -> u64 {\n    open(dir) + u64::from(n)\n}\n"
CALLER = "fn wired() -> u64 {\n    kit::dimension()\n}\n"
TWO_BOXES = "fn two_boxes() -> u8 {\n    2\n}\n"
KIT = """pub fn patterned_cylinder(dir: &Path, doc: &str, op: &str, params: &Value) -> Value {
    super::new_part(dir, doc);
    cylinder(dir, doc, 0.005, 0.01, [0.0; 3]);
    let mut p = json!({"path": doc, "feature": "Cylinder 1"});
    let fields = p.as_object_mut().expect("params");
    fields.extend(params.as_object().expect("pattern params").clone());
    ok(dir, op, &p)
}
"""
INLINED = """fn linear(dir: &std::path::Path, extra: &Value) {
    entry::new_part(dir, DOC);
    entry::shapes::cylinder(dir, DOC, 0.005, 0.01, [0.0; 3]);
    let mut p = json!({"path": DOC, "feature": "Cylinder 1", "direction": [1.0, 0.0, 0.0]});
    let params = p.as_object_mut().expect("params");
    params.extend(extra.as_object().expect("extra").clone());
    entry::ok(dir, "part.pattern_linear", &p);
}
"""
KIT_CALLER = "fn linear(dir: &std::path::Path, extra: &Value) {\n    entry::shapes::patterned_cylinder(dir, DOC, \"part.pattern_linear\", extra);\n}\n"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class TestHelperCopies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.put({"tests/acceptance/owner.rs": OWNER, "tests/acceptance/boxes.rs": TWO_BOXES,
                  "tests/kit/src/shapes.rs": KIT, "src/lib.rs": "//! a\n"})
        git(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                     ("core.autocrlf", "false")):
            git(self.repo, "config", k, v)
        index_api.write(self.repo, {"core": ["src/"]})
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")

    def put(self, files):
        for p, text in files.items():
            (self.repo / p).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / p).write_text(text, encoding="utf-8", newline="\n")

    def change(self, files):
        self.put(files)
        return helper_copies.problems(self.repo, "main", list(files))

    def test_the_index_lists_test_helpers_but_no_test_function(self):
        text = (self.repo / index_api.INDEX_DIR / f"{index_api.TESTS_MODULE}.md").read_text(encoding="utf-8")
        self.assertIn("tests/acceptance/owner.rs:4  fn dimension(dir: &Path, view: u64) -> u64", text)
        self.assertNotIn("test_reads", text)
        self.assertEqual(index_api.find(self.repo, "dimension across view")[0].split("  ")[0],
                         "tests/acceptance/owner.rs:4")

    def test_a_copy_and_a_renamed_copy_are_refused_naming_the_owner(self):
        for name, text in (("dimension", COPY), ("dim_id", RENAMED)):
            with self.subTest(name=name):
                got = self.change({"tests/acceptance/new.rs": text})
                self.assertEqual(len(got), 1, got)
                self.assertIn(f"tests/acceptance/new.rs::{name} repeats tests/acceptance/owner.rs:4 `dimension`",
                              got[0])

    def test_a_name_and_signature_copy_is_refused_and_a_compound_name_alone_only_hints(self):
        self.assertIn("(same name and signature)", self.change({"tests/property/p.rs": TWO_BOXES})[0])
        hints = []
        self.put({"tests/property/p.rs": TWO_BOXES.replace("() -> u8", "(n: u8) -> u8")})
        self.assertEqual(helper_copies.problems(self.repo, "main", ["tests/property/p.rs"], hint=hints.append), [])
        self.assertEqual(len(hints), 1, hints)
        self.assertTrue(hints[0].startswith("test copy hint: tests/property/p.rs::two_boxes repeats "
                                            "tests/acceptance/boxes.rs:1 `two_boxes` (same name)"), hints)

    def test_a_one_word_homonym_passes_without_a_hint(self):
        self.put({"tests/acceptance/h.rs": HOMONYM})
        self.assertEqual(helper_copies.copies(self.repo, "main", ["tests/acceptance/h.rs"]), [])

    def test_a_copy_inlining_the_kit_helpers_parameters_is_refused_and_a_caller_passes(self):
        got = self.change({"tests/acceptance/pattern.rs": INLINED})
        self.assertEqual(len(got), 1, got)
        self.assertIn("tests/acceptance/pattern.rs::linear repeats tests/kit/src/shapes.rs:1 `patterned_cylinder` "
                      "(same calls)", got[0])
        self.assertEqual(self.change({"tests/acceptance/pattern.rs": KIT_CALLER}), [])

    def test_a_caller_an_existing_helper_and_a_move_into_the_kit_pass(self):
        self.assertEqual(self.change({"tests/acceptance/new.rs": CALLER}), [])
        self.assertEqual(self.change({"tests/acceptance/owner.rs": OWNER + "\n// edited\n"}), [])
        self.assertEqual(self.change({"tests/acceptance/owner.rs": "", "tests/kit/src/lib.rs": COPY.replace("fn ", "pub fn ")}), [])

    def test_two_copies_one_change_adds_name_each_other(self):
        got = self.change({"tests/acceptance/a.rs": RENAMED, "tests/acceptance/b.rs": RENAMED})
        self.assertEqual([g.split(" (same")[0].split("): ")[1] for g in got],
                         ["tests/acceptance/a.rs::dim_id repeats tests/acceptance/b.rs:4 `dim_id`",
                          "tests/acceptance/b.rs::dim_id repeats tests/acceptance/a.rs:4 `dim_id`"])


if __name__ == "__main__":
    unittest.main()
