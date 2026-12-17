"""Keep-check: fntable.py is the one FUNCTIONS reader and the one table-row splitter of every module that reads
FUNCTIONS. Run from the scripts dir:  py -3 -m unittest tests.test_fntable_owner

Over every .py under skills/*/scripts (tests included), a module whose source names FUNCTIONS (the path, a constant
or the `[paths] functions` key) or imports fntable holds no pipe split outside fntable.py: a str split, rsplit,
partition, rpartition, find, rfind, index, rindex or count of a lone pipe (spaces aside: a search for a
whole row's text is not a split); an `re` call whose pattern
matches a literal pipe (an escaped pipe or a pipe inside a character class); an `==` or `!=` against a lone pipe.
No exemption list: a module splitting another table there uses fntable.cells. Stated bound: a module handed a
FUNCTIONS path by argument without naming it is outside the check; the landing review holds that.
"""
import ast
import re
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILLS = SCRIPTS.parents[1]
OWNER = SCRIPTS / "fntable.py"
NAMES_FUNCTIONS = re.compile(r"FUNCTIONS|[\"']functions[\"']|\bfntable\b")
STR_SPLITS = {"split", "rsplit", "partition", "rpartition", "find", "rfind", "index", "rindex", "count"}
RE_CALLS = {"split", "compile", "match", "fullmatch", "search", "findall", "finditer", "sub", "subn"}
PIPE = "|"


def matches_pipe(pattern):
    """True when a regex pattern matches a literal pipe: an escaped one, or one inside a character class."""
    i, in_class = 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            if pattern[i + 1:i + 2] == PIPE:
                return True
            i += 2
            continue
        if in_class and ch == PIPE:
            return True
        if ch == "[" and not in_class:
            in_class = True
            i += 2 if pattern[i + 1:i + 2] in ("]", "^") else 1  # `[]` or `[^]` opens with a literal `]`
            continue
        if ch == "]":
            in_class = False
        i += 1
    return False


def lone_pipe(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip() == PIPE


def pipe_splits(source):
    """[(line, what)] of the pipe splits in one module's source."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            f, arg = node.func, node.args[0]
            if isinstance(f.value, ast.Name) and f.value.id == "re" and f.attr in RE_CALLS:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and matches_pipe(arg.value):
                    out.append((node.lineno, f"re.{f.attr} of a pipe"))
            elif f.attr in STR_SPLITS and lone_pipe(arg):
                out.append((node.lineno, f"{f.attr} of a pipe"))
        elif isinstance(node, ast.Compare) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
            if any(isinstance(x, ast.Constant) and x.value == PIPE for x in [node.left, *node.comparators]):
                out.append((node.lineno, "comparison with a pipe"))
    return out


def problems(files):
    out = []
    for path in files:
        if path.resolve() == OWNER.resolve():
            continue
        source = path.read_text(encoding="utf-8-sig")
        if NAMES_FUNCTIONS.search(source):
            out += [f"{path.relative_to(SKILLS).as_posix()}:{line}: {what}" for line, what in pipe_splits(source)]
    return out


class OneReader(unittest.TestCase):
    def test_no_module_naming_functions_splits_a_pipe(self):
        files = sorted(SKILLS.glob("*/scripts/**/*.py"))
        self.assertGreater(len(files), 100, "the scan must see the skills")
        self.assertEqual(problems(files), [])

    def test_a_planted_split_is_refused(self):
        planted = {
            'FUNCTIONS = "spec/FUNCTIONS.md"\ndef ids(line):\n    return line.split("|")[1]\n': "split of a pipe",
            'import re\nFN = cfg["paths"]["functions"]\nCELL = re.compile(r"[^|]+")\n': "re.compile of a pipe",
            'import fntable\ndef first(s):\n    return s.rsplit("|", 2)[0]\n': "rsplit of a pipe",
            '# spec/FUNCTIONS.md\nimport re\ndef f(s):\n    return re.split(r"(?<!\\\\)\\|", s)\n': "re.split of a pipe",
            '# FUNCTIONS\ndef f(s):\n    return [i for i, c in enumerate(s) if c == "|"]\n': "comparison with a pipe",
            '# FUNCTIONS\ndef f(s):\n    return s.partition(" | ")\n': "partition of a pipe",
        }
        for source, what in planted.items():
            with self.subTest(what):
                self.assertEqual([w for _, w in pipe_splits(source)], [what])
        tmp = SCRIPTS / "tests" / "fixtures" / "_planted_fntable_owner.py"
        try:
            tmp.write_text(next(iter(planted)), encoding="utf-8")
            self.assertEqual(len(problems([tmp])), 1)
        finally:
            tmp.unlink()

    def test_other_pipe_uses_pass(self):
        ok = ('# FUNCTIONS\nimport re\nA = re.compile(r"a|b")\nB = "|".join(["x"])\nC = "|" in "a|b"\n'
              'D = "x".strip("|")\nE = re.compile(r"[a-z]+")\n'
              'F = "a | b".count("| b |")\n')
        self.assertEqual(pipe_splits(ok), [])

    def test_a_module_not_naming_functions_may_split(self):
        tmp = SCRIPTS / "tests" / "fixtures" / "_planted_dispatch.py"
        try:
            tmp.write_text('def cells(line):\n    return line.split("|")\n', encoding="utf-8")
            self.assertEqual(problems([tmp]), [])
        finally:
            tmp.unlink()


if __name__ == "__main__":
    sys.exit(unittest.main())
