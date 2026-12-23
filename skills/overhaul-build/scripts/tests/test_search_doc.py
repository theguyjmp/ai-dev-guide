"""references/search.md is the one text on searching before writing: every brief that starts a code-writing agent points
to it, and none tells its agent to start with a raw grep."""
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[3]
OWNER = Path(__file__).resolve().parents[2] / "references" / "search.md"
DOC = "references/search.md"  # as a brief names it
BRIEFS = (  # every text a code-writing agent starts from; a new one joins here
    "all-at-once/SKILL.md", "all-at-once/references/row-brief.md", "all-at-once/references/steps.md",
    "fleet-train/CYCLE.md", "fleet-train/cloud/BUILDER.md", "fleet-train/cloud/FIXER.md",
    "fleet-train/scripts/alarm_briefs/fix-test.md", "fleet-train/scripts/alarm_briefs/harness-fix.md",
    "fleet-train/scripts/alarm_briefs/main-red.md", "fleet-train/scripts/alarm_briefs/request.md",
    "fleet-train/scripts/harness.py", "fleet-train/workflows/builders.js", "fleet-train/workflows/cleanup.js",
    "overhaul-build/scripts/templates/build-brief.md", "overhaul-build/scripts/templates/polish-fix-brief.md",
)


class TestSearchDoc(unittest.TestCase):
    def test_every_code_writing_brief_points_to_the_one_text(self):
        self.assertTrue(OWNER.is_file())
        self.assertEqual([b for b in BRIEFS if DOC not in (SKILLS / b).read_text(encoding="utf-8")], [])

    def test_the_text_searches_by_purpose_first_then_greps_then_tags(self):
        text = OWNER.read_text(encoding="utf-8")
        at = [text.find(w) for w in ("--find", "--module", "Reuse what you find", "Raw grep only after that", "tags.md")]
        self.assertEqual(at, sorted(at))
        self.assertNotIn(-1, at)


if __name__ == "__main__":
    unittest.main()
