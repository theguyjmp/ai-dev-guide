"""gates.py: every whole-tree overhaul.toml command runs; a red one fails; a clean pass is cached per sha; a dirty
tree is refused; no command fails closed.

  py -3 tests/test_gates.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gates  # noqa: E402

PY = Path(sys.executable).as_posix()


def git(d, *args):
    subprocess.run(["git", "-C", str(d), *args], check=True, capture_output=True)


class Gates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        (self.repo / ".gitignore").write_text(".overhaul/\n")

    def tearDown(self):
        self.tmp.cleanup()

    def toml(self, commands):
        lines = ["[commands]"] + [f'{k} = "{v}"' for k, v in commands.items()]
        (self.repo / "overhaul.toml").write_text("\n".join(lines) + "\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "toml")

    def test_pass_then_cached(self):
        ok = f"{PY} -c pass"
        self.toml({"test": ok, "lint": ok, "acceptance": f"{PY} -c pass {{test}}"})
        self.assertEqual(gates.run_gates(self.repo), (True, {}, False))
        self.assertEqual(gates.run_gates(self.repo), (True, {}, True))

    def test_red_gate_fails_with_its_name(self):
        self.toml({"test": f"{PY} -c pass", "lint": f"{PY} -c 'raise SystemExit(1)'"})
        ok, red, _ = gates.run_gates(self.repo)
        self.assertFalse(ok)
        self.assertEqual(list(red), ["lint"])

    def test_no_gate_fails_closed(self):
        self.toml({"acceptance": f"{PY} -c pass {{test}}"})
        ok, red, _ = gates.run_gates(self.repo)
        self.assertFalse(ok)
        self.assertIn("(none)", red)

    def test_dirty_tree_refused(self):
        self.toml({"test": f"{PY} -c pass"})
        (self.repo / "overhaul.toml").write_text("[commands]\n")
        with self.assertRaises(SystemExit):
            gates.run_gates(self.repo)


if __name__ == "__main__":
    unittest.main()
