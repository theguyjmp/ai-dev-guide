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


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class TestHelperCopies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.put({"tests/acceptance/owner.rs": OWNER, "tests/acceptance/boxes.rs": TWO_BOXES, "src/lib.rs": "//! a\n"})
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

    def test_a_compound_name_is_refused_and_a_one_word_homonym_passes(self):
        self.assertIn("(same name)", self.change({"tests/property/p.rs": TWO_BOXES.replace("() -> u8", "(n: u8) -> u8")})[0])
        self.assertEqual(self.change({"tests/acceptance/h.rs": HOMONYM}), [])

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
