"""brevity_check.py's `Project` settings (M6-brevity): one test per setting, each against the one-folder default.
Temp folders and temp git repos only."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import brevity_check as bc  # noqa: E402

IDENT = ("-c", "user.name=t", "-c", "user.email=t@t")
CAPS = [{"root": "a", "glob": "*.md", "words": 5}, {"root": "b", "glob": "*.md", "words": 50}]


def git(d: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=d, capture_output=True, text=True, check=True).stdout.strip()


def write(d: Path, files: dict) -> None:
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")


def event(path: Path, content: str) -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}


class Settings(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="brevity-project-"))
        self.a, self.b = self.d / "a", self.d / "b"
        write(self.a, {bc.BUDGET: json.dumps({"caps": CAPS, "ratchet": {}}), "RULES.md": "1. one two three four.\n"})
        write(self.b, {"x.md": "w " * 9})
        self.roots = (bc.Root("a", self.a), bc.Root("b", self.b, limits=False, session=False))
        self.project = bc.Project(self.a, roots=self.roots, defaults={}, finder=self.find)

    def find(self, path: Path):
        p = path.resolve()
        return next(((r, p.relative_to(r.folder.resolve()).as_posix()) for r in self.roots
                     if p.is_relative_to(r.folder.resolve())), None)

    def test_named_roots_key_files_and_take_their_own_caps(self):
        write(self.a, {"y.md": "w " * 9})
        self.assertEqual(sorted(bc.scan(bc.load_budget(self.a), project=self.project)), ["a:RULES.md", "a:y.md", "b:x.md"])
        self.assertEqual(bc.breaches(project=self.project), ["BREVITY a:y.md words 9 > 5 (cap; a new offender)"])
        self.assertEqual(sorted(bc.scan(bc.load_budget(self.a), self.a)), [], "an unnamed root takes no named caps")

    def test_a_finder_places_a_file_in_its_root(self):
        self.assertEqual(bc.hook_breaches(event(self.b / "n.md", "w " * 60), self.project),
                         ["BREVITY b:n.md words 60 > 50 (cap; a new offender)"])
        self.assertEqual(bc.hook_breaches(event(self.d / "n.md", "w " * 60), self.project), [])

    def test_frozen_files_are_never_edited_in_place(self):
        frozen = bc.Project(self.a, roots=self.roots, finder=self.find, frozen=(self.a / bc.BUDGET,))
        self.assertIn("own checker and limits", bc.hook_breaches(event(self.a / bc.BUDGET, "{}"), frozen)[0])
        self.assertIn("raised or removed", bc.hook_breaches(event(self.a / bc.BUDGET, '{"caps": []}'),
                                                            self.project)[0], "unfrozen: judged as a limits change")

    def test_a_root_without_limits_never_judges_its_limits_file_as_one(self):
        self.assertEqual(bc.hook_breaches(event(self.b / bc.BUDGET, '{"caps": []}'), self.project), [])

    def test_kept_cases_may_not_be_dropped(self):
        write(self.a, {"t.py": 'check("one")\n'})
        kept = bc.Project(self.a, roots=self.roots, finder=self.find, kept_cases=("a:t.py",))
        self.assertEqual(bc.hook_breaches(event(self.a / "t.py", "pass\n"), kept), ["BREVITY t.py drops a case: one"])
        self.assertEqual(bc.hook_breaches(event(self.a / "t.py", "pass\n"), self.project), [])

    def test_defaults_are_the_totals_a_limits_file_omits(self):
        self.assertIn("live_notes_words", bc.load_budget(self.a))
        self.assertNotIn("live_notes_words", bc.load_budget(self.a, {}))

    def test_copy_globs_and_every_max_bytes_log(self):
        write(self.a, {"x.old": "", "state/big-log.jsonl": "x" * 9})
        b = {**bc.load_budget(self.a, {}), "big_log_max_bytes": 5}
        project = bc.Project(self.a, roots=self.roots, defaults={}, copy_globs=("*.old",))
        self.assertEqual(bc.totals_breaches(b, project), ["BREVITY copies 1 > 0 (x.old): delete them, git history "
                                                          "keeps them", "BREVITY state/big-log.jsonl bytes 9 > 5"])

    def test_session_rules_count_the_rules_file_and_each_root_doc(self):
        write(self.b, {"S.md": "- one\n- two\n"})
        b = {**bc.load_budget(self.a, {}), "session_rules": 2, "session_docs": ["b:S.md"]}
        self.assertEqual(len(bc.session_breaches(b, self.project)), 1)
        self.assertEqual(bc.session_breaches({**b, "session_rules": 3}, self.project), [])
        self.assertIn("session_rules raised", " ".join(bc.loosened(b, {**b, "session_rules": 4})))

    def test_session_start_prints_the_home_rules_only_where_a_root_asks(self):
        out = io.StringIO()
        sys.stdout, was = out, sys.stdout
        try:
            bc.session_start(io.StringIO(json.dumps({"cwd": str(self.b)})), self.project)
            bc.session_start(io.StringIO(json.dumps({"cwd": str(self.a)})), self.project)
        finally:
            sys.stdout = was
        self.assertEqual(out.getvalue(), "1. one two three four.\n\n")

    def test_tracked_roots_cover_git_files_only(self):
        git(self.b, "init", "-q")
        git(self.b, "add", "x.md")
        write(self.b, {"loose.md": "w"})
        roots = (self.roots[0], bc.Root("b", self.b, limits=False, tracked=True))
        b = bc.load_budget(self.a, {})
        self.assertEqual([p.name for p in bc.covered(b, roots[1])], ["x.md"])
        self.assertEqual([p.name for p in bc.covered(b, self.roots[1])], ["loose.md", "x.md"])

    def test_elsewhere_keeps_a_listed_file_of_another_checkout(self):
        other = self.d / "main"
        write(other, {"z.md": "w"})
        ratchet = {"b:z.md": {"words": 60}, "b:gone.md": {"words": 60}, "c:x.md": {"words": 60}}
        write(self.a, {bc.BUDGET: json.dumps({"caps": CAPS, "ratchet": ratchet})})
        roots = (self.roots[0], bc.Root("b", self.b, limits=False, elsewhere=(other,)))
        bc.tighten(project=bc.Project(self.a, roots=roots, defaults={}))
        left = json.loads((self.a / bc.BUDGET).read_text(encoding="utf-8"))["ratchet"]
        self.assertEqual(sorted(left), ["b:z.md", "c:x.md"], "a root not here keeps its entries")

    def test_the_guard_runs_the_base_test_on_a_push_changing_a_guarded_file(self):
        git(self.a, "init", "-q", "-b", "main")
        write(self.a, {"t.py": "import sys\nprint('FAIL never')\nsys.exit(1)\n", "g.sh": "x\n"})
        git(self.a, "add", "-A")
        git(self.a, "commit", "-qm", "base")
        git(self.a, "checkout", "-qb", "push")
        write(self.a, {"g.sh": "y\n"})
        git(self.a, "commit", "-qam", "change")
        guarded = bc.Project(self.a, roots=self.roots, finder=self.find, guard=bc.Guard("t.py", ("g.sh",)))
        self.assertEqual(bc.tree_breaches(self.a, "main", project=guarded), ["BREVITY main's t.py fails on this "
                                                                             "tree: FAIL never"])
        self.assertEqual(bc.tree_breaches(self.a, "main", project=self.project), [])

    def test_register_measure_adds_a_measure_and_never_replaces_a_built_in(self):
        bc.register_measure("missing_x", lambda t, c: int("X" not in t))
        self.assertEqual(bc.measure("no", {"missing_x": 0}, bc.Ctx()), {"missing_x": 1})
        with self.assertRaises(ValueError):
            bc.register_measure("words", lambda t, c: 0)


if __name__ == "__main__":
    unittest.main()
