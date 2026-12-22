"""permissions.py on a temp project: the agent's own `--apply` run sets every rule a new project needs, so no owner
paste is needed; it keeps the owner's rules and hooks, changes nothing the second time, and the check then passes."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "permissions.py"
OWNER = {"permissions": {"allow": ["Bash(make:*)"], "deny": ["Bash(rm:*)"]},
         "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}, "model": "opus"}


def run(repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *extra],
                          capture_output=True, text=True, timeout=60)


class Permissions(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="permissions-"))
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.settings = self.repo / ".claude" / "settings.local.json"

    def test_a_new_project_is_set_by_the_agents_own_run_with_no_paste(self):
        before = run(self.repo)
        self.assertEqual(before.returncode, 1, before.stdout)
        self.assertIn("--apply", before.stdout)
        applied = run(self.repo, "--apply")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn("permissions set:", applied.stdout)
        after = run(self.repo)
        self.assertEqual((after.returncode, after.stdout.strip()), (0, "permissions: all set"))
        perm = json.loads(self.settings.read_text(encoding="utf-8"))["permissions"]
        self.assertEqual(perm["defaultMode"], "acceptEdits")
        for rule in ("Edit", "Bash(git commit:*)", "PowerShell(py -3:*)", "Bash(git worktree:*)"):
            self.assertIn(rule, perm["allow"])

    def test_apply_keeps_the_owners_settings_and_a_second_run_changes_nothing(self):
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps(OWNER), encoding="utf-8")
        extra = ("--dir", "D:\\data", "--host", "box", "--cli", "cargo", "--stop-guard", "stop.py")
        self.assertEqual(run(self.repo, *extra, "--apply").returncode, 0)
        first = self.settings.read_bytes()
        s = json.loads(first)
        self.assertEqual(s["model"], "opus")
        self.assertEqual(s["permissions"]["deny"], ["Bash(rm:*)"])
        self.assertEqual(s["permissions"]["allow"][0], "Bash(make:*)")
        self.assertIn("Bash(ssh box:*)", s["permissions"]["allow"])
        self.assertIn("Bash(cargo:*)", s["permissions"]["allow"])
        self.assertEqual(s["permissions"]["additionalDirectories"], ["D:/data"])
        self.assertEqual(len(s["hooks"]["Stop"]), 1)
        self.assertEqual([h["command"] for h in s["hooks"]["Stop"][0]["hooks"]], ["echo mine", 'py -3 "stop.py"'])
        self.assertEqual(run(self.repo, *extra, "--apply").returncode, 0)
        self.assertEqual(self.settings.read_bytes(), first)
        self.assertEqual(run(self.repo, *extra).returncode, 0)

    def test_a_check_with_more_needs_than_were_set_names_the_line_to_run(self):
        self.assertEqual(run(self.repo, "--apply").returncode, 0)
        out = run(self.repo, "--host", "box")
        self.assertEqual(out.returncode, 1)
        self.assertIn('--host "box" --apply', out.stdout)


if __name__ == "__main__":
    unittest.main()
