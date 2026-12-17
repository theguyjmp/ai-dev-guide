"""py311: every skill .py compiles under Python 3.11, and two 3.12-only patterns are refused by AST under any Python.

3.11 rejects a backslash inside an f-string expression (compile error) and an unhashable dataclass default such as a
mappingproxy (class-creation error at import). 3.12 accepts both, so the AST scan guards a host that has no 3.11."""
import ast
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[3]
UNHASHABLE_CALLS = {"MappingProxyType", "dict", "list", "set", "defaultdict", "OrderedDict", "deque"}
COMPILE_ALL = (
    "import sys\n"
    "bad = []\n"
    "for p in sys.argv[1:]:\n"
    "    try:\n"
    "        compile(open(p, encoding='utf-8').read(), p, 'exec')\n"
    "    except SyntaxError as e:\n"
    "        bad.append(f'{p}:{e.lineno}: {e.msg}')\n"
    "print('\\n'.join(bad))\n"
    "sys.exit(1 if bad else 0)\n"
)


def skill_files():
    return sorted(p for p in SKILLS.rglob("*.py") if "__pycache__" not in p.parts and ".git" not in p.parts)


def py311():
    """A Python 3.11 interpreter command, or None."""
    for cmd in (["uv", "python", "find", "3.11"], ["py", "-3.11", "-c", "import sys;print(sys.executable)"]):
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip().splitlines()[0]
    return shutil.which("python3.11")


def _name(node):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _unhashable(node):
    if isinstance(node, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    return isinstance(node, ast.Call) and _name(node.func) in UNHASHABLE_CALLS


def _is_dataclass(cls):
    return any(_name(d.func if isinstance(d, ast.Call) else d) == "dataclass" for d in cls.decorator_list)


def findings(text, label="<src>"):
    """`file:line: why` for each refused pattern in `text`."""
    tree = ast.parse(text, label)
    bound = {t.id for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and _unhashable(n.value)
             for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
    out = []
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and _is_dataclass(cls):
            for st in cls.body:
                v = st.value if isinstance(st, ast.AnnAssign) else None
                if v is not None and (_unhashable(v) or (isinstance(v, ast.Name) and v.id in bound)):
                    out.append(f"{label}:{st.lineno}: dataclass default is unhashable (use field(default_factory=...))")
    for n in ast.walk(tree):
        if isinstance(n, ast.FormattedValue) and "\\" in (ast.get_source_segment(text, n.value) or ""):
            out.append(f"{label}:{n.lineno}: backslash inside an f-string expression")
    return out


class Py311(unittest.TestCase):
    def test_every_skill_file_has_no_refused_pattern(self):
        files = skill_files()
        self.assertTrue(files)
        found = [f for p in files for f in findings(p.read_text(encoding="utf-8"), str(p.relative_to(SKILLS)))]
        self.assertEqual(found, [])

    def test_ast_scan_catches_both_patterns(self):
        dflt = "from dataclasses import dataclass\nfrom types import MappingProxyType\nM = MappingProxyType({})\n"
        self.assertEqual(len(findings(dflt + "@dataclass\nclass C:\n    a: dict = M\n    b: list = []\n")), 2)
        self.assertEqual(findings(dflt + "@dataclass(frozen=True)\nclass C:\n    a: int = 1\n"), [])
        self.assertEqual(len(findings("import re\nx = f\"{re.sub(r'\\w', '_', 'a')}\"\n")), 1)
        self.assertEqual(findings("import re\nsafe = re.sub(r'\\w', '_', 'a')\nx = f'{safe}'\n"), [])

    def test_every_skill_file_compiles_under_311(self):
        exe = py311()
        if exe is None:
            print("SKIPPED: no Python 3.11 on this host (uv python install 3.11)", file=sys.stderr)
            self.skipTest("no Python 3.11 on this host (uv python install 3.11)")
        r = subprocess.run([exe, "-I", "-c", COMPILE_ALL, *map(str, skill_files())], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
