"""install_hooks.py on temp folders: a merge that keeps everything else, in place, twice over, never a broken hook."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import install_hooks as ih  # noqa: E402

LIMITS = HERE.parents[1] / "fleet-train" / "scripts" / "brevity_check.py"
OTHER = {"type": "command", "command": "echo", "args": ["mine"]}
MINE = {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [OTHER]}],
                                   "SessionStart": [{"hooks": [OTHER]}]}, "env": {"A": "1"}}


class InstallHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="install-hooks-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.skills = self.skills_at("skills")
        self.settings = self.tmp / "settings.json"
        self.settings.write_text(json.dumps(MINE, indent=4) + "\n", encoding="utf-8")

    def skills_at(self, name: str) -> Path:
        root = self.tmp / name
        for rel, src in ((Path("dev-setup/scripts/check_skills.py"), HERE / "check_skills.py"),
                         (Path("fleet-train/scripts/brevity_check.py"), LIMITS)):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, root / rel)
        return root

    def run_install(self, skills=None) -> str:
        return ih.install(self.settings, skills or self.skills)

    def hooks(self) -> dict:
        return json.loads(self.settings.read_text(encoding="utf-8"))["hooks"]

    def test_merges_into_the_hooks_block_and_keeps_everything_else(self):
        self.assertIn("3 entries installed", self.run_install())
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual((data["model"], data["env"]), ("opus", {"A": "1"}))
        self.assertEqual(data["hooks"]["PreToolUse"][0], {"matcher": "Bash", "hooks": [OTHER]})
        start = data["hooks"]["SessionStart"]
        self.assertEqual(start[0]["hooks"][0], OTHER)
        names = [Path(h["args"][1]).name for h in start[0]["hooks"][1:]]
        self.assertEqual(names, ["check_skills.py", "brevity_check.py"])
        self.assertEqual(start[0]["hooks"][2]["args"][2], "--session-start")
        write = data["hooks"]["PreToolUse"][1]
        self.assertEqual(write["matcher"], "Write|Edit")
        hook = write["hooks"][0]
        self.assertEqual((hook["command"], hook["args"][0], hook["args"][2], hook["onFailure"]),
                         (sys.executable, "-I", "--hook", "block"))
        self.assertTrue(all(Path(h["args"][1]).is_absolute() and Path(h["args"][1]).is_file()
                            for h in start[0]["hooks"][1:] + write["hooks"]))
        self.assertTrue(self.settings.read_text(encoding="utf-8").startswith('{\n    "model"'), "the file's indent")

    def test_a_second_run_changes_nothing_and_a_moved_install_updates_in_place(self):
        self.run_install()
        first = self.settings.read_bytes()
        self.assertIn("already current", self.run_install())
        self.assertEqual(self.settings.read_bytes(), first)
        moved = self.skills_at("elsewhere")
        self.assertIn("3 entries installed", self.run_install(moved))
        hooks = self.hooks()
        mine = [h for g in hooks["SessionStart"] + hooks["PreToolUse"] for h in g["hooks"] if h != OTHER]
        self.assertEqual(len(mine), 3)
        self.assertTrue(all(str(moved) in h["args"][1] for h in mine))

    def test_the_file_is_written_in_place_so_its_hard_links_stay(self):
        link = self.tmp / "other-account.json"
        os.link(self.settings, link)
        self.run_install()
        self.assertEqual(os.stat(self.settings).st_nlink, 2)
        self.assertEqual(link.read_bytes(), self.settings.read_bytes())
        self.assertIn("hooks", json.loads(link.read_text(encoding="utf-8")))

    def test_a_missing_settings_file_is_created_with_only_the_hooks(self):
        self.settings.unlink()
        self.run_install()
        self.assertEqual(list(json.loads(self.settings.read_text(encoding="utf-8"))), ["hooks"])

    def test_what_it_cannot_parse_or_trust_is_left_untouched(self):
        self.settings.write_text("{ not json", encoding="utf-8")
        self.assertIn("NOT INSTALLED", self.run_install())
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{ not json")
        self.settings.write_text(json.dumps(MINE), encoding="utf-8")
        (self.skills / "fleet-train" / "scripts" / "brevity_check.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        self.assertIn("pipe test", self.run_install())
        shutil.rmtree(self.skills / "fleet-train")
        self.assertIn("missing", self.run_install())
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), MINE)

    def test_the_installed_hooks_run_and_a_missing_script_blocks(self):
        self.run_install()
        hooks = self.hooks()
        write = hooks["PreToolUse"][-1]["hooks"][0]
        ok = subprocess.run([write["command"], *write["args"]], input="{}", capture_output=True, text=True)
        self.assertEqual((ok.returncode, ok.stdout), (0, ""))
        gone = [write["command"], "-I", str(self.tmp / "no-such-script.py"), "--hook"]
        self.assertEqual(subprocess.run(gone, capture_output=True, text=True).returncode, 2)  # exit 2 blocks


if __name__ == "__main__":
    unittest.main()
