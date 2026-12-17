"""packet_check.py's packet (agent-tools AT1): the frozen Packet, its hash and embed, and the build-brief check.

Run from the scripts dir:  py -3 tests/test_packet_check.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import feasibility
import packet_check as pc
import stack

READ = "Read: harness:notes/briefs/_HEADER.md, harness:RULES.md, skill:skills/overhaul-build/scripts/drive.py\n"
ALLOWED = "Allowed: skill:skills/x/scripts/a.py, skill:skills/x/scripts/tests/test_a.py\n"
BRIEF = f"# build-X1-1 (dispatcher)\n{READ}{ALLOWED}Lines: 300\nGoal: do it.\n"


class FakeStubs:
    def __init__(self, items):
        self.by_row = items

    def items(self, row):
        return self.by_row.get(row, ())


class FakePlan:
    def __init__(self):
        self.asked = []

    def command(self, tests):
        self.asked.append(tuple(tests))
        return "py -3 land.py test -- " + " ".join(tests)


class FakeCaps:
    def __init__(self, capped):
        self.capped = capped  # {glob suffix: (limit, size)}

    def caps(self, paths):
        return tuple(pc.Cap(p, *v) for p in paths for g, v in self.capped.items() if p.endswith(g))


SRC = (FakeStubs({"F1": ("skill:src/a.rs:Store::add",), "F2": ("skill:src/b.rs:undo", "skill:src/b.rs:redo")}),
       FakePlan(), FakeCaps({"/a.py": (500, 577)}))


class TestRowPacket(unittest.TestCase):
    def packet(self, agent=None):
        cells = {"F1": "proven", "F2": "building", "F3": "planned"}  # the FUNCTIONS status cells
        deps = stack.states(["F1", "F2"], lambda d: stack.dep_state(cells.get(d), False))
        return pc.row_packet("F3", deps, ["src/c.py", "src/a.py", "src/c.py"], ["tests/acceptance/test_c.py"], SRC,
                             agent)

    def test_proven_and_planned_stub_deps_list_status_and_items(self):
        p = self.packet()
        self.assertEqual(p.upstream, (pc.Dep("F1", "proven", ("skill:src/a.rs:Store::add",)),
                                  pc.Dep("F2", "planned", ("skill:src/b.rs:undo", "skill:src/b.rs:redo"))))
        self.assertIn("Dep F1 proven: skill:src/a.rs:Store::add", p.text())
        self.assertIn("Dep F2 planned: skill:src/b.rs:undo, skill:src/b.rs:redo", p.text())

    def test_agent_off_the_deterministic_part_is_whole(self):
        p = self.packet()
        self.assertIsNone(p.agent)
        self.assertEqual(p.files, ("src/c.py", "src/a.py"))
        self.assertEqual(p.tests, ("tests/acceptance/test_c.py",))
        for part in ("Files: src/c.py, src/a.py", "Tests: tests/acceptance/test_c.py", "Test command: `py -3"):
            self.assertIn(part, p.text())
        with self.assertRaises(FrozenInstanceError):
            p.files = ()

    def test_agent_part_is_the_norm_packet_dict_frozen(self):
        raw = {"edits": [{"file": "src/a.py", "after": "def f", "what": "add g"}], "implement": ["def g()"],
               "helpers": [{"ref": "src/b.py::h", "signature": "def h()"}], "test": "pytest"}
        p = self.packet(feasibility.norm_packet(raw))
        self.assertEqual(p.agent.edits, (pc.Edit("src/a.py", "def f", "add g"),))
        self.assertEqual(p.agent.helpers, (pc.Helper("src/b.py::h", "def h()"),))
        self.assertIsNone(pc.AgentPart.of(feasibility.norm_packet({"edits": []})))

    def test_test_command_equals_the_test_plan(self):
        plan = FakePlan()
        p = pc.row_packet("F3", {}, ["src/c.py"], ["tests/test_c.py"], (SRC[0], plan, SRC[2]))
        self.assertEqual(plan.asked, [("tests/test_c.py",)])
        self.assertEqual(p.command, plan.command(["tests/test_c.py"]))

    def test_land_plan_reads_the_command_test_plan_prints(self):
        with tempfile.TemporaryDirectory() as tmp:
            land = Path(tmp) / "land.py"
            land.write_text("import json, sys\nprint(json.dumps({'command': 'py -3 run ' + ' '.join(sys.argv[3:])}))\n",
                            encoding="utf-8")
            self.assertEqual(pc.LandPlan((sys.executable, str(land), "--plan")).command(["tests/test_a.py"]),
                             "py -3 run tests/test_a.py")
            land.write_text("import sys\nprint('no such verb', file=sys.stderr)\nsys.exit(2)\n", encoding="utf-8")
            with self.assertRaisesRegex(pc.PacketRefused, "exit 2: no such verb"):
                pc.LandPlan((sys.executable, str(land))).command(["t"])

    def test_capped_file_shows_limit_and_size(self):
        p = self.packet()
        self.assertEqual(p.caps, (pc.Cap("src/a.py", 500, 577),))
        self.assertIn("Cap src/a.py: limit 500, size 577", p.text())


class TestBriefCheck(unittest.TestCase):
    def check(self, text, name="build-X1-1.md"):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("h/notes/briefs/_HEADER.md", "h/RULES.md", "s/skills/overhaul-build/scripts/drive.py"):
                (Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / rel).write_text("x\n", encoding="utf-8")
            brief = Path(tmp) / name
            brief.write_text(text, encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPTS / "packet_check.py"), "brief", str(brief), "--root",
                                f"harness={tmp}/h", "--root", f"skill={tmp}/s"], capture_output=True, text=True,
                               check=False)
            return r.returncode, r.stdout

    def test_a_whole_build_brief_passes(self):
        rc, out = self.check(BRIEF)
        self.assertEqual(rc, 0, out)

    def test_a_build_brief_without_read_allowed_or_lines_is_refused(self):
        for line, why in ((READ, "no Read: line"), (ALLOWED, "no Allowed: line"), ("Lines: 300\n", "no Lines: line")):
            rc, out = self.check(BRIEF.replace(line, ""))
            self.assertEqual(rc, 1, out)
            self.assertIn(f"FAIL {why}", out)

    def test_a_read_line_without_header_or_rules_is_refused(self):
        for need in pc.HEADER_READS:
            rc, out = self.check(BRIEF.replace(need + ", ", ""))
            self.assertEqual(rc, 1, out)
            self.assertIn(f"FAIL Read: line lacks {need}", out)

    def test_an_entry_without_a_repo_key_is_refused(self):
        rc, out = self.check(BRIEF.replace("skill:skills/x/scripts/a.py", "skills/x/scripts/a.py"))
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL Allowed: `skills/x/scripts/a.py` is not `<repo>:<path>`", out)


class TestEmbed(unittest.TestCase):
    def run_cli(self, text, *flags):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "build-X1-1.md"
            brief.write_text(text, encoding="utf-8")
            rc = pc.packet_cli(["packet", str(brief), *flags, "--trace", "t.jsonl"], SRC[1:],
                               lambda trace, p: events.append((trace, p.id, pc.packet_hash(p))))
            return rc, brief.read_bytes(), events

    def test_embed_twice_is_byte_identical_and_carries_the_hash(self):
        rc, once, events = self.run_cli(BRIEF, "--embed")
        self.assertEqual(rc, 0)
        rc2, twice, _ = self.run_cli(once.decode(), "--embed")
        self.assertEqual((rc2, once), (0, twice))
        p = pc.brief_packet(BRIEF, "build-X1-1", *SRC[1:])
        self.assertIn(f"\nPacket: {pc.packet_hash(p)}\n".encode(), once)
        self.assertEqual(pc.bare(once.decode()), BRIEF)
        self.assertEqual(events, [("t.jsonl", "build-X1-1", pc.packet_hash(p))])  # build step packet: id and hash

    def test_brief_packet_files_tests_and_caps(self):
        p = pc.brief_packet(BRIEF, "build-X1-1", *SRC[1:])
        self.assertEqual(p.tests, ("skill:skills/x/scripts/tests/test_a.py",))
        self.assertEqual(p.caps, (pc.Cap("skill:skills/x/scripts/a.py", 500, 577),))
        self.assertEqual((p.lines, p.read[:2]), (300, pc.HEADER_READS))

    def test_a_refused_brief_writes_nothing_and_emits_nothing(self):
        bad = BRIEF.replace("Lines: 300\n", "")
        rc, after, events = self.run_cli(bad, "--embed")
        self.assertEqual((rc, after, events), (1, bad.encode(), []))

    def test_the_cli_is_feasibility_packet(self):
        self.assertIs(feasibility.packet_hash, pc.packet_hash)
        r = subprocess.run([sys.executable, str(SCRIPTS / "feasibility.py"), "packet"], capture_output=True, text=True,
                           check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("feasibility.py packet <brief>", r.stdout)

    def test_drive_work_packet_still_goes_under_the_title(self):
        self.assertEqual(feasibility.embed("# T\nbody", "P\n"), textwrap.dedent("# T\n\nP\n\nbody"))


if __name__ == "__main__":
    unittest.main()
