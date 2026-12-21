"""rulings.py: next number per prefix, wrapped lines joined, quote by id, append-only check against a git base.

  py -3 tests/test_rulings.py
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rulings  # noqa: E402

TEXT = "# Rulings\n\n- K1 (01:00 AM): one owner per file.\n- K2: a lift, never a copy;\n  the owner shares the step.\n" \
       "- K2a: amends K2.\n- D1: planned move.\n"


def git(d, *args):
    subprocess.run(["git", "-C", str(d), *args], check=True, capture_output=True)


class Rulings(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="aao-rulings-"))
        self.file = self.dir / "RULINGS.md"
        self.file.write_text(TEXT, encoding="utf-8")

    def test_parse_joins_wrapped_lines(self):
        got = rulings.parse(TEXT)
        self.assertEqual([r.id for r in got], ["K1", "K2", "K2a", "D1"])
        self.assertEqual(got[1].text, "K2: a lift, never a copy; the owner shares the step.")

    def test_add_takes_the_next_number_of_its_prefix(self):
        self.assertEqual(rulings.add(self.file, "K", "next", "02:00 AM").id, "K3")
        self.assertEqual(rulings.add(self.file, "D", "next").id, "D2")
        self.assertTrue(self.file.read_text(encoding="utf-8").endswith("- K3 (02:00 AM): next\n- D2: next\n"))

    def test_quote_prints_whole_rulings_and_fails_on_a_missing_id(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(rulings.main(["quote", str(self.file), "K2"]), 0)
            self.assertEqual(rulings.main(["quote", str(self.file), "K9"]), 1)
        self.assertIn("the owner shares the step", out.getvalue())

    def test_a_number_used_twice_fails(self):
        self.assertEqual(rulings.problems(rulings.parse(TEXT + "- K1: again\n")), ["K1: number used twice"])

    def test_check_is_append_only_against_the_base(self):
        git(self.dir, "init", "-q")
        git(self.dir, "-c", "user.name=t", "-c", "user.email=t@t", "add", "RULINGS.md")
        git(self.dir, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
        rulings.add(self.file, "K", "appended")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rulings.main(["check", str(self.file), "--base", "HEAD"]), 0)
        self.file.write_text(self.file.read_text(encoding="utf-8").replace("one owner per file", "two owners")
                             .replace("- D1: planned move.\n", ""), encoding="utf-8")
        got = rulings.problems(rulings.parse(self.file.read_text(encoding="utf-8")), rulings.at_base(self.file, "HEAD"))
        self.assertEqual(sorted(got), ["D1: removed (rulings are appended, never removed)",
                                       "K1: changed (amend with a new ruling, e.g. K1a, never edit)"])


if __name__ == "__main__":
    unittest.main()
