"""tags.py: the tags-at-write push check (references/tags.md). Each new or changed public item in a diff carries a
`tags:` line in its doc comment with at least MIN_TAGS distinct tags; a missing or short one refuses, naming the item."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index_api  # noqa: E402
import tags  # noqa: E402

EIGHT = "tags: tangent, arc, geometry, math, curve, circle, fillet, touching"
SEVEN = "tags: tangent, arc, geometry, math, curve, circle, fillet"

BASE_RS = """//! Shapes.

/// Radius of an arc.
pub fn radius(r: f64) -> f64 {
    r
}

/// Area of a disc.
pub fn area(r: f64) -> f64 {
    r * r * 3.14
}
"""

BASE_PY = '''"""Tools."""


def keep(x):
    """Return x."""
    return x
'''


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class Repo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self.put("src/geo.rs", BASE_RS)
        self.put("tools/util.py", BASE_PY)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD").strip()

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def commit(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "change")

    def faults(self):
        return [str(f) for f in tags.faults(self.repo, self.base)]

    def add_rs(self, block):
        self.put("src/geo.rs", BASE_RS + "\n" + block)


class TestParse(unittest.TestCase):
    def test_rust_tags_line_parsed_and_kept_out_of_the_doc(self):
        it = index_api.rust_items(f"/// Tangent arc.\n///\n/// {EIGHT}\npub fn tangent_arc() {{}}\n", "a.rs")[0]
        self.assertEqual(len(it["tags"]), 8)
        self.assertEqual(it["doc"], "Tangent arc.")
        self.assertNotIn("fillet", it["para"])

    def test_python_tags_line_parsed_and_kept_out_of_the_doc(self):
        it = index_api.python_items(f'def solve(x):\n    """Solve it.\n\n    {EIGHT}\n    """\n', "a.py")[0]
        self.assertEqual(len(it["tags"]), 8)
        self.assertNotIn("tangent", it["para"])

    def test_tag_lines_are_the_tags_lines_of_the_items_the_check_judges(self):
        src = (f'"""Mod.\n\n{EIGHT}\n"""\n\n\ndef pub(x):\n    """P.\n\n    {EIGHT}\n    """\n\n    def inner():\n'
               f'        """I.\n\n        {EIGHT}\n        """\n\n\ndef _priv():\n    """Q.\n\n    {EIGHT}\n    """\n\n\n'
               f'class Box:\n    """B.\n\n    {EIGHT}\n    """\n\n    def size(self):\n        """S."""\n')
        line = "    " + EIGHT  # pub's and Box's; Box.size has none, the module, inner and _priv are not judged
        self.assertEqual(tags.tag_lines("tools/a.py", src), {10: line, 30: line})
        self.assertEqual(tags.tag_lines("tests/a.py", src), {})
        self.assertEqual(tags.tag_lines("tools/test_a.py", src), {})
        self.assertEqual(tags.tag_lines("tools/a.txt", src), {})
        self.assertEqual(tags.tag_lines("tools/a.py", "def pub(:\n"), {})

    def test_repeats_count_once(self):
        it = index_api.rust_items("/// tags: arc, Arc, ARC,  arc , , geometry\npub fn f() {}\n", "a.rs")[0]
        self.assertEqual(it["tags"], ("arc", "geometry"))


class TestCheck(Repo):
    def test_new_pub_fn_without_tags_is_refused_by_name(self):
        self.add_rs("/// Tangent arc.\npub fn tangent_arc() {}\n")
        self.commit()
        f = self.faults()
        self.assertEqual(len(f), 1, f)
        self.assertIn("src/geo.rs", f[0])
        self.assertIn("tangent_arc", f[0])
        self.assertIn("0 tags", f[0])

    def test_seven_tags_refused_eight_pass(self):
        self.add_rs(f"/// Tangent arc.\n/// {SEVEN}\npub fn tangent_arc() {{}}\n")
        self.commit()
        f = self.faults()
        self.assertEqual(len(f), 1, f)
        self.assertIn("7 tags", f[0])
        self.add_rs(f"/// Tangent arc.\n/// {EIGHT}\npub fn tangent_arc() {{}}\n")
        self.commit()
        self.assertEqual(self.faults(), [])

    def test_more_than_max_tags_refused_max_passes(self):
        many = lambda n: "tags: " + ", ".join(f"tag{chr(97 + i)}" for i in range(n))  # noqa: E731
        self.add_rs(f"/// Tangent arc.\n/// {many(tags.MAX_TAGS + 1)}\npub fn tangent_arc() {{}}\n")
        self.commit()
        f = self.faults()
        self.assertEqual(len(f), 1, f)
        self.assertIn(f"{tags.MAX_TAGS + 1} tags, need {tags.MIN_TAGS} to {tags.MAX_TAGS}", f[0])
        self.add_rs(f"/// Tangent arc.\n/// {many(tags.MAX_TAGS)}\npub fn tangent_arc() {{}}\n")
        self.commit()
        self.assertEqual(self.faults(), [])

    def test_changed_body_of_an_untagged_pub_fn_is_refused(self):
        self.put("src/geo.rs", BASE_RS.replace("r * r * 3.14", "r * r * std::f64::consts::PI"))
        self.commit()
        f = self.faults()
        self.assertEqual(len(f), 1, f)
        self.assertIn("area", f[0])

    def test_untouched_neighbours_private_and_test_items_pass(self):
        self.add_rs("fn helper() {}\n\n#[test]\nfn checks() {}\n")
        self.put("tests/more.rs", "pub fn fixture() {}\n")
        self.put("tools/util.py", BASE_PY + "\n\ndef _inner():\n    return 1\n")
        self.commit()
        self.assertEqual(self.faults(), [])

    def test_a_test_module_after_the_last_pub_fn_leaves_it_unchanged(self):
        self.add_rs("#[cfg(test)]\nmod tests {\n    #[test]\n    fn checks() {}\n}\n")
        self.put("tools/util.py", BASE_PY + "\n\ndef test_keep():\n    assert keep(1) == 1\n")
        self.commit()
        self.assertEqual(self.faults(), [])

    def test_tagging_an_item_does_not_make_its_neighbour_changed(self):
        self.put("src/geo.rs", BASE_RS.replace("/// Area of a disc.\n", f"/// Area of a disc.\n/// {EIGHT}\n"))
        self.commit()
        self.assertEqual(self.faults(), [])

    def test_new_public_python_def_is_refused(self):
        self.put("tools/util.py", BASE_PY + "\n\ndef spin(body):\n    \"\"\"Rotate a body.\"\"\"\n    return body\n")
        self.commit()
        f = self.faults()
        self.assertEqual(len(f), 1, f)
        self.assertIn("tools/util.py", f[0])
        self.assertIn("spin", f[0])

    def test_working_tree_is_judged_when_uncommitted(self):
        self.add_rs("pub fn loose() {}\n")
        self.assertIn("loose", " ".join(self.faults()))

    def test_cli_refuses_with_the_item_and_passes_clean(self):
        script = Path(tags.__file__)
        self.add_rs("pub fn loose() {}\n")
        self.commit()
        r = subprocess.run([sys.executable, str(script), "--check-diff", self.base, str(self.repo)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("loose", r.stdout)
        self.add_rs(f"/// Loose.\n/// {EIGHT}\npub fn loose() {{}}\n")
        self.commit()
        r = subprocess.run([sys.executable, str(script), "--check-diff", self.base, str(self.repo)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("TAGS OK", r.stdout)

    def test_new_terms_are_reported_not_refused(self):
        self.add_rs("/// Loose.\n/// tags: tangent, arc, geometry, math, curve, circle, fillet, zorblax\n"
                    "pub fn loose() {}\n")
        self.commit()
        self.assertEqual(self.faults(), [])
        self.assertIn("zorblax", tags.new_terms(self.repo, self.base))
        self.assertNotIn("tangent", tags.new_terms(self.repo, self.base))


class TestAao(Repo):
    """aao_check(run): the all-at-once driver's tags item (harness aao.CHECKS "tags" -> "tags:aao_check"): each
    wave task branch, or the combined branch after the wave, judged against the contracts branch; a missing branch
    fails closed."""

    def branch(self, name, files):
        git(self.repo, "checkout", "-q", "-b", name, self.base)
        for rel, text in files.items():
            self.put(rel, text)
        self.commit()

    def aao_run(self, step, rows):
        task = [SimpleNamespace(row=r) for r in rows]
        return SimpleNamespace(repo=str(self.repo), step=step, branch=lambda kind: f"aao/r/{kind}",
                               wave_tasks=lambda: task)

    def setUp(self):
        super().setUp()
        git(self.repo, "branch", "aao/r/contracts", self.base)
        self.branch("aao/r/t/A", {"src/geo.rs": BASE_RS + "\npub fn loose() {}\n"})
        self.branch("aao/r/t/B", {"src/geo.rs": BASE_RS + f"\n/// Tight.\n/// {EIGHT}\npub fn tight() {{}}\n"})
        self.branch("aao/r/combined", {"src/geo.rs": BASE_RS + "\npub fn loose() {}\n"})
        git(self.repo, "checkout", "-q", "--detach", self.base)

    def test_wave_names_each_task_branch_short_of_tags(self):
        p = tags.aao_check(self.aao_run("wave", ["A", "B"]))
        self.assertEqual(len(p), 1, p)
        self.assertTrue(p[0].startswith("A: src/geo.rs:") and "loose" in p[0], p)

    def test_missing_branch_fails_closed(self):
        p = tags.aao_check(self.aao_run("wave", ["B", "C"]))
        self.assertEqual(p, ["C: no branch aao/r/t/C"])

    def test_after_the_wave_the_combined_branch_is_judged(self):
        p = tags.aao_check(self.aao_run("fix", ["B"]))
        self.assertEqual(len(p), 1, p)
        self.assertTrue(p[0].startswith("combined: src/geo.rs:") and "loose" in p[0], p)

    def test_the_working_tree_is_not_judged(self):
        self.put("src/geo.rs", BASE_RS + "\npub fn stray() {}\n")
        self.assertEqual(tags.aao_check(self.aao_run("wave", ["B"])), [])


if __name__ == "__main__":
    unittest.main()
