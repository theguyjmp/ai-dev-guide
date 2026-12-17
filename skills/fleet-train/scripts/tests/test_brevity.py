"""The brevity mechanisms: `harness.py note`, proven-row pruning, held rows and brevity_check.py (the write hook, the
push step, the session-start rules, the full scan, the shipped ratchet). Temp folders and temp git repos only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-brevity-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import brevity_check as bc  # noqa: E402
import harness as h  # noqa: E402

FUNCTIONS = """# Functions

| id | phase | module | deps | entry | files | status | tests |
|---|---|---|---|---|---|---|---|
| F01 | 1 | a | - | cli:x | a.rs | planned | t::a |
| F02 | 1 | a | - | cli:y | a.rs | planned | t::b |

- F01: `x` prints the thing
  and keeps going on this line.
- F02: `y` stays.
"""
PACKETS = "# Phase 1\n\n- `F01` [F01] Packet: build x.\n  more of F01.\n- `F02` [F02] Packet: build y.\n"


class Note(unittest.TestCase):
    def test_appends_dated_lines_and_refuses_bad_notes(self):
        mock.patch.object(h, "LOG_DIR", TMP / "log").start()
        self.addCleanup(mock.patch.stopall)
        at = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
        p = h.append_note("  first\n fact ", at)
        h.append_note("second", at)
        self.assertEqual(p.name, "2026-01.md")
        lines = p.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-2:], ["- 2026-01-02 03:04Z first fact", "- 2026-01-02 03:04Z second"])
        for bad in ("", "x" * (h.NOTE_MAX_CHARS + 1)):
            with self.assertRaises(ValueError):
                h.append_note(bad, at)


class Prune(unittest.TestCase):
    def test_proven_rows_lose_bullet_and_packet(self):
        mock.patch.object(h, "TRAIN", TMP / "train").start()
        self.addCleanup(mock.patch.stopall)
        (h.TRAIN / "spec" / "packets").mkdir(parents=True)
        (h.TRAIN / h.SPEC).write_text(FUNCTIONS, encoding="utf-8")
        (h.TRAIN / h.PACKETS / "phase-1.md").write_text(PACKETS, encoding="utf-8")
        with mock.patch.object(h, "sh"), mock.patch.object(h, "git"):  # the index refresh and the commit
            run = h.TestRun(ran=frozenset({"t::a"}))  # N8: a real run naming F01's test, passed
            h.finish_spec(h.Landing.of(["F01"], h.own_proof({"F01": ("t::a",)}, run, set())))
        spec = (h.TRAIN / h.SPEC).read_text(encoding="utf-8")
        self.assertRegex(spec, r"\| F01 \|.*\| proven +\|")  # the one cell rewrite keeps the cell width
        self.assertNotIn("F01: ", spec)
        self.assertNotIn("keeps going", spec)
        self.assertIn("- F02: `y` stays.", spec)
        self.assertEqual((h.TRAIN / h.PACKETS / "phase-1.md").read_text(encoding="utf-8"),
                         "# Phase 1\n\n- `F02` [F02] Packet: build y.\n")


class Held(unittest.TestCase):
    def test_held_rows_never_reach_the_frontier(self):
        rows = {i: {"id": i, "status": "planned", "deps": [], "module": "a", "file_list": []} for i in ("F01", "F02")}
        h.ST.mkdir(parents=True, exist_ok=True)
        (h.ST / "held-rows.txt").write_text("F01\n", encoding="utf-8")
        try:
            self.assertEqual(h.frontier(rows, {}, [], {}), ["F02"])
        finally:
            (h.ST / "held-rows.txt").unlink()


CHECK = HERE / "brevity_check.py"
RULES = ("# Rules\n\n1. Push only through the land script, never by hand.\n"
         "2. Never loosen a check to get green. (enforced: gate.py:loosened)\n")
CAPS = [{"glob": "RULES.md", "words": 200, "rules": 3},
        {"glob": "notes/*.md", "words": 50, "restated": 0, "read_whole_lines": 5, "missing_rules_pointer": 0},
        {"glob": "*.py", "lines": 20, "function_lines": 5, "parse_errors": 0}]
HELD = {("cloud.py", "comment_share"), ("fleet_beat.py", "comment_share"), ("fleet_beat.py", "dated_comments"),
        ("harness.py", "comment_share")}  # the scripts the shipped ratchet holds above their cap until they are cut
IDENT = ("-c", "user.name=t", "-c", "user.email=t@t")


def budget(ratchet=None, **extra) -> str:
    return json.dumps({"rules_file": "RULES.md", "events_max_bytes": 1000, "live_notes_words": 500, "exclude": [],
                       "no_hand_writes": ["notes/log/**/*"], "closed": ["notes/archive/**/*"], "caps": CAPS,
                       "ratchet": {"notes/big.md": {"words": 60}} if ratchet is None else ratchet, **extra},
                      indent=1) + "\n"


def git(d: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=d, capture_output=True, text=True, check=True).stdout.strip()


def commit(d: Path, files: dict, msg: str = "c") -> None:
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")
    git(d, "add", "-A")
    git(d, "commit", "-qm", msg)


def run(cwd: Path, *args: str, stdin=None, **env) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CHECK), *args], cwd=cwd, capture_output=True, text=True, timeout=60,
                          input=stdin if isinstance(stdin, str) else json.dumps(stdin) if stdin is not None else None,
                          env={**os.environ, **env})


class Project(unittest.TestCase):
    """A temp project on main: its limits (one listed offender, `notes/big.md`), rules file and two notes."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=TMP))
        git(self.d, "init", "-q", "-b", "main")
        commit(self.d, {"brevity_budget.json": budget(), "RULES.md": RULES, "notes/big.md": "word " * 60,
                        "notes/old.md": "Keep every brief short and to the point. See RULES.md."}, "base")

    def hook(self, tool: str, rel: str, **inp) -> str:
        """The refusal reason of the hook for one call on `rel`, "" when it lets the write through."""
        r = run(self.d, "--hook", stdin={"tool_name": tool, "tool_input": {"file_path": str(self.d / rel), **inp}})
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout.strip() else ""

    def put(self, rel: str, text: str) -> None:
        (self.d / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.d / rel).write_text(text, encoding="utf-8")


class Hook(Project):
    def test_caps(self):
        self.assertIn("words 51 > 50", self.hook("Write", "notes/new.md", content="w " * 51))
        self.assertEqual(self.hook("Write", "notes/new.md", content="w " * 49 + "RULES.md"), "")
        self.assertEqual(self.hook("Write", "notes/sub/x.txt", content="w " * 999), "")
        self.assertIn("a new offender", self.hook("Write", "NOTES/Upper.MD", content="w " * 51))

    def test_listed_offender_only_shrinks(self):
        self.assertEqual(self.hook("Edit", "notes/big.md", old_string="word word ", new_string=""), "")
        self.assertIn("may only shrink", self.hook("Edit", "notes/big.md", old_string="word ", new_string="word more "))
        self.put("notes/big.md", "word " * 70)  # held above its listed number by an earlier cap change
        self.assertEqual(self.hook("Edit", "notes/big.md", old_string="word word ", new_string="word "), "")
        self.assertIn("may only shrink", self.hook("Edit", "notes/big.md", old_string="word ", new_string="word more "))

    def test_rules_are_stated_once(self):
        say = "never loosen a check to get green."
        self.assertIn("restated 1 > 0", self.hook("Write", "notes/new.md", content=f"Remember: {say} RULES.md"))
        self.assertEqual(self.hook("Write", "notes/new.md", content="Checks: RULES.md 2."), "")
        self.assertIn("restated 1 > 0", self.hook("Write", "notes/new.md", content=f"Checks: RULES.md 2 ({say})"))
        self.assertIn("missing_rules_pointer 1 > 0", self.hook("Write", "notes/new.md", content="x"))
        more = RULES + "3. Three rule words here.\n4. Four rule words here.\n"
        self.assertIn("rules 4 > 3", self.hook("Write", "RULES.md", content=more))

    def test_code(self):
        self.assertIn("fn:f 6 > 5", self.hook("Write", "tool.py", content="def f():\n" + "    x = 1\n" * 5))
        self.assertIn("parse_errors 1 > 0", self.hook("Write", "tool.py", content="def g(:\n" + "    x = 1\n" * 9))

    def test_no_allowance_for_a_copy_a_read_whole_file_or_a_parse_failure(self):
        self.put("notes/long.txt", "x\n" * 9)
        stuck = {"notes/copy.md": "Never loosen a check to get green. RULES.md Today.",
                 "notes/reads.md": "Read whole notes/long.txt. RULES.md Today.", "tool.py": "def g(:\n    pass  # Today."}
        for rel, text in stuck.items():
            self.put(rel, text)
            self.assertIn("a new offender", self.hook("Edit", rel, old_string="Today.", new_string="Now."), rel)

    def test_a_file_over_a_cap_lowered_under_it_may_be_edited_without_growing(self):
        self.put("notes/legacy.md", "word " * 55 + "RULES.md")
        self.assertEqual(self.hook("Edit", "notes/legacy.md", old_string="word word ", new_string="word "), "")

    def test_edits_and_script_made_folders(self):
        self.assertIn("words 51 > 50", self.hook("Edit", "notes/made.md", old_string="", new_string="w " * 51))
        self.assertIn("cannot replay this Edit", self.hook("Edit", "notes/big.md", old_string="absent", new_string="x"))
        self.assertIn("made by a script", self.hook("Write", "notes/log/2026-12.md", content="w"))

    def test_a_refusal_exits_2_and_what_it_cannot_judge_is_refused(self):
        refused = run(self.d, "--hook", stdin={"tool_name": "Write", "tool_input": {
            "file_path": str(self.d / "notes/new.md"), "content": "w " * 51}})
        self.assertEqual(refused.returncode, 2, refused)
        broken = run(self.d, "--hook", stdin="{")
        self.assertTrue(broken.returncode == 2 and "could not judge" in broken.stdout, broken)

    def test_silent_outside_a_project_with_limits(self):
        bare = Path(tempfile.mkdtemp(dir=TMP))
        for where in (bare, self.d.parent):
            r = run(self.d, "--hook", stdin={"tool_name": "Write", "tool_input": {
                "file_path": str(where / "x.md"), "content": "w " * 999}})
            self.assertTrue(r.returncode == 0 and not r.stdout, r)


class LimitsFile(Project):
    def refused(self, text: str) -> str:
        return self.hook("Write", "brevity_budget.json", content=text)

    def test_loosening_is_refused(self):
        self.assertIn("ratchet notes/big.md words added or raised", self.refused(budget({"notes/big.md": {"words": 61}})))
        self.assertIn("notes/other.md words added", self.refused(
            budget({"notes/big.md": {"words": 60}, "notes/other.md": {"words": 70}})))
        self.assertIn("notes/*.md words raised or removed", self.refused(budget().replace('"words": 50', '"words": 80')))
        self.assertIn("exclude notes/x.md added", self.refused(budget(exclude=["notes/x.md"])))
        self.assertIn("closed notes/archive/**/* removed", self.refused(budget(closed=[])))
        self.assertIn("events_max_bytes raised", self.refused(budget(events_max_bytes=2000)))
        self.assertIn("rules_file changed", self.refused(budget(rules_file="R.md")))

    def test_what_no_comparison_can_judge_is_refused(self):
        self.assertIn("could not judge", self.refused(budget().replace('"words": 60', '"words": NaN')))

    def test_tightening_passes(self):
        self.assertEqual(self.refused(budget({"notes/big.md": {"words": 55}})), "")
        self.assertEqual(self.refused(budget({})), "")


class Push(Project):
    def tree(self, base: str = "main") -> subprocess.CompletedProcess:
        return run(self.d, "--tree", str(self.d), "--base", base)

    def test_a_push_is_judged_by_the_files_it_changes(self):
        git(self.d, "checkout", "-qb", "push")
        commit(self.d, {"notes/big.md": "word " * 58})
        self.assertEqual(self.tree().returncode, 0, self.tree())
        commit(self.d, {"notes/new.md": "w " * 50 + "RULES.md"})
        bad = self.tree()
        self.assertTrue(bad.returncode == 1 and "notes/new.md words 51" in bad.stdout, bad.stdout)

    def test_a_push_never_loosens_the_limits_it_is_judged_by(self):
        git(self.d, "checkout", "-qb", "push")
        commit(self.d, {"brevity_budget.json": budget({"notes/big.md": {"words": 99}})})
        self.assertIn("added or raised", self.tree().stdout)
        git(self.d, "reset", "-q", "--hard", "main")
        commit(self.d, {"brevity_budget.json": budget().replace('"words": 50', '"words": 99'),
                        "notes/new.md": "w " * 80 + "RULES.md"})
        out = self.tree().stdout
        self.assertTrue("raised or removed" in out and "notes/new.md words 81 > 50" in out, out)

    def test_a_new_rule_an_untouched_doc_states_fails(self):
        git(self.d, "checkout", "-qb", "push")
        commit(self.d, {"RULES.md": RULES + "3. Keep every brief short and to the point.\n"})
        out = self.tree().stdout
        self.assertIn("notes/old.md restated 1", out)

    def test_the_limits_own_files_stay_and_a_closed_folder_takes_nothing(self):
        for verb, args in (("deletes", ("rm", "-q", "RULES.md")), ("renames", ("mv", "brevity_budget.json", "b.json"))):
            git(self.d, "checkout", "-qfB", "push", "main")
            git(self.d, *args)
            git(self.d, "commit", "-qm", verb)
            self.assertIn("deleted or renamed", self.tree().stdout, verb)
        git(self.d, "checkout", "-qfB", "push", "main")
        commit(self.d, {"notes/archive/old.md": "w"})
        self.assertIn("notes/archive/old.md added to a closed folder", self.tree().stdout)

    def test_a_moved_file_is_new_and_an_unreadable_base_fails(self):
        git(self.d, "checkout", "-qb", "push")
        commit(self.d, {"notes/sub/long.md": "w " * 99})
        git(self.d, "mv", "notes/sub/long.md", "notes/moved.md")
        git(self.d, "commit", "-qm", "move it under a cap")
        self.assertIn("notes/moved.md words 99 > 50 (cap; a new offender)", self.tree("HEAD~1").stdout)
        bad = self.tree("no-such-ref")
        self.assertTrue(bad.returncode == 1 and "git diff no-such-ref" in bad.stdout, bad)

    def test_a_push_that_introduces_the_limits_is_judged_by_them(self):
        git(self.d, "checkout", "-qb", "push")
        git(self.d, "rm", "-q", "brevity_budget.json")
        git(self.d, "commit", "-qm", "no limits on main")
        git(self.d, "checkout", "-qfB", "first", "push")
        commit(self.d, {"brevity_budget.json": budget(), "notes/new.md": "w " * 50 + "RULES.md"})
        self.assertIn("notes/new.md words 51", self.tree("push").stdout)


class Scan(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=TMP))
        (self.d / "notes" / "briefs").mkdir(parents=True)

    def test_a_project_with_no_limits_file_has_the_default_caps(self):
        (self.d / "STATE.md").write_text("- 2026-01-02 a dated line\n" + "word " * 900, encoding="utf-8")
        (self.d / "notes" / "briefs" / "b.md").write_text("Read big.md first.\n", encoding="utf-8")
        (self.d / "big.md").write_text("line\n" * 400, encoding="utf-8")
        (self.d / "notes" / "handbacks").mkdir()
        (self.d / "notes" / "handbacks" / "x.md").write_text("w " * 40, encoding="utf-8")
        (self.d / "harness.py.bak").write_text("", encoding="utf-8")
        found = bc.breaches(self.d)
        for want in ("STATE.md words", "STATE.md dated_lines", "notes/briefs/b.md read_whole_lines",
                     "notes/handbacks/x.md first_line_words", "copies 1 > 0"):
            self.assertTrue(any(want in f for f in found), (want, found))

    def test_the_default_python_cap_reaches_into_folders(self):
        (self.d / "src").mkdir()
        (self.d / "src" / "a.py").write_text("def (\n", encoding="utf-8")
        self.assertTrue(any("src/a.py parse_errors" in f for f in bc.breaches(self.d)), bc.breaches(self.d))

    def test_a_named_events_log_and_extra_folders_for_read_whole_files(self):
        (self.d / "logs").mkdir()
        (self.d / "logs" / "e.jsonl").write_text("x" * 200, encoding="utf-8")
        (self.d / "brevity_budget.json").write_text(json.dumps({"events_file": "logs/e.jsonl", "events_max_bytes": 100}),
                                                    encoding="utf-8")
        self.assertTrue(any("logs/e.jsonl bytes 200 > 100" in f for f in bc.breaches(self.d)))
        other = Path(tempfile.mkdtemp(dir=TMP))
        (other / "big.md").write_text("line\n" * 400, encoding="utf-8")
        (self.d / "notes" / "briefs" / "b.md").write_text("Read big.md first.\n", encoding="utf-8")
        self.assertFalse(any("read_whole" in f for f in bc.breaches(self.d)))
        self.assertTrue(any("read_whole_lines" in f for f in bc.breaches(self.d, (other,))))

    def test_the_runtime_totals(self):
        (self.d / "state").mkdir()
        (self.d / "state" / "events.jsonl").write_text("x" * 6_000_000, encoding="utf-8")
        (self.d / "notes" / "big.md").write_text("w " * 61000, encoding="utf-8")
        found = bc.breaches(self.d)
        self.assertTrue(any("state/events.jsonl bytes" in f for f in found) and any("live-words" in f for f in found), found)

    def test_the_full_scan_runs_by_its_command_line_in_the_given_root(self):
        (self.d / "STATE.md").write_text("word " * 900, encoding="utf-8")
        r = run(Path(tempfile.gettempdir()), "--root", str(self.d))
        self.assertTrue(r.returncode == 1 and "BREVITY STATE.md words 900 > 800" in r.stdout, r)
        (self.d / "STATE.md").write_text("word", encoding="utf-8")
        ok = run(Path(tempfile.gettempdir()), "--root", str(self.d))
        self.assertEqual((ok.returncode, ok.stdout.strip()), (0, "BREVITY OK"), ok)

    def test_an_old_flat_limits_file_keeps_its_ratchet_and_its_numbers(self):
        old = {"code_ratchet": {"tool.py": {"share": 0.9, "dated": 0}}, "brief_words": 5, "state": {"max_words": 3}}
        (self.d / "brevity_budget.json").write_text(json.dumps(old), encoding="utf-8")
        (self.d / "tool.py").write_text("# a comment of several words here\nx = 1\n", encoding="utf-8")
        (self.d / "notes" / "briefs" / "b.md").write_text("one two three four five six", encoding="utf-8")
        (self.d / "STATE.md").write_text("one two three four", encoding="utf-8")
        found = bc.breaches(self.d)
        self.assertEqual(sorted(x.split()[1] + " " + x.split()[2] for x in found), ["STATE.md words",
                                                                                    "notes/briefs/b.md words"], found)
        self.assertEqual(bc.tighten(self.d), 2)
        fresh = json.loads((self.d / "brevity_budget.json").read_text(encoding="utf-8"))
        self.assertTrue("caps" in fresh and fresh["ratchet"] == {"tool.py": {"comment_share": 0.6}}, fresh)


class Tighten(Project):
    def test_it_lowers_and_drops_the_files_that_are_gone(self):
        (self.d / "brevity_budget.json").write_text(budget({"notes/big.md": {"words": 70}, "notes/gone.md": {"words": 70}}),
                                                    encoding="utf-8")
        run(self.d, "--root", str(self.d), "--tighten")
        left = json.loads((self.d / "brevity_budget.json").read_text(encoding="utf-8"))["ratchet"]
        self.assertEqual(left, {"notes/big.md": {"words": 60}})


class SessionStart(Project):
    def test_it_prints_the_rules_file_inside_a_project_only(self):
        inside = run(self.d, "--session-start", stdin={"cwd": str(self.d / "notes")})
        self.assertEqual(inside.stdout.strip(), RULES.strip())
        outside = run(self.d, "--session-start", stdin={"cwd": str(self.d.parent)})
        self.assertTrue(outside.returncode == 0 and outside.stdout == "", outside)
        self.assertEqual(run(self.d, "--session-start", stdin="").stdout.strip(), RULES.strip())
        (self.d / "RULES.md").unlink()
        self.assertEqual(run(self.d, "--session-start", stdin={"cwd": str(self.d)}).stdout, "")


class RuleWords(unittest.TestCase):
    def words(self, n: int) -> str:
        return " ".join(["w"] * n)

    def test_a_list_item_of_twenty_words_is_refused_and_nineteen_pass(self):
        self.assertEqual(bc.rule_words(f"1. {self.words(20)}\n"), 20)
        self.assertEqual(bc.rule_words(f"- {self.words(19)}\n* {self.words(5)}\n"), 19)
        caps = {"rule_words": 19}
        self.assertTrue(bc.judge("a.md", bc.measure(f"1. {self.words(20)}", caps, bc.Ctx()), caps, {}, None))
        self.assertEqual(bc.judge("a.md", bc.measure(f"1. {self.words(19)}", caps, bc.Ctx()), caps, {}, None), [])

    def test_an_enforced_tag_does_not_count_and_a_continuation_line_does(self):
        self.assertEqual(bc.rule_words(f"1. {self.words(19)} (enforced: some_check.py x)\n"), 19)
        self.assertEqual(bc.rule_words(f"1. {self.words(10)}\n   {self.words(10)}\n"), 20)
        self.assertEqual(bc.rule_words(f"- {self.words(10)}\n- {self.words(10)}\n"), 10)

    def test_a_prose_sentence_counts_but_headings_tables_code_and_front_matter_do_not(self):
        text = f"---\ndescription: {self.words(40)}\n---\n# {self.words(30)}\n| {self.words(30)} |\n" \
               f"```\n{self.words(30)}\n- {self.words(30)}\n```\nShort one. {self.words(12)}\n{self.words(8)}.\n"
        self.assertEqual(bc.rule_words(text), 20)
        self.assertEqual(bc.rule_words("See `a very long inline code span` here.\n"), 3)
        self.assertEqual(bc.rule_words(f"{self.words(19)}? {self.words(19)}!\n"), 19)

    def test_a_rule_over_the_cap_is_refused_even_when_the_file_was_longer_before(self):
        caps = {"rule_words": 19}
        now = {"rule_words": 25}
        self.assertTrue(bc.judge("a.md", now, caps, {}, {"rule_words": 30}))


class Shipped(unittest.TestCase):
    def test_the_scripts_hold_their_own_limits(self):
        self.assertEqual(bc.breaches(HERE), [])

    def test_the_ratchet_lists_only_the_held_scripts_and_each_is_still_over_its_cap(self):
        b = bc.load_budget(HERE)
        self.assertEqual({(k, m) for k, ms in b["ratchet"].items() for m in ms}, HELD)
        for rel, (caps, now) in bc.scan(b, HERE).items():
            for m, v in b["ratchet"].get(rel, {}).items():
                self.assertGreater(now[m], bc.cap_of(caps, m), (rel, m))


if __name__ == "__main__":
    unittest.main()
