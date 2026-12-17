"""The run report (release plan section 3, T5): `tracelog.report` over the trace, one fixture event file per number
in tests/fixtures/trace/, a false-refusal and a true-refusal case among them. Run from the scripts dir:
  py -3 -m unittest tests.test_trace_report
"""
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
CLI = str(SCRIPTS / "tracelog.py")
sys.path.insert(0, str(SCRIPTS))
import fntable  # noqa: E402
import tracelog as tr  # noqa: E402
from anchors import HeldWhy  # noqa: E402

FIX = SCRIPTS / "tests" / "fixtures" / "trace"
HEAD = "| id | module | deps | status |\n|---|---|---|---|\n"


def at(hhmm: str) -> float:
    return dt.datetime.fromisoformat(f"2026-12-17T{hhmm}:00+00:00").timestamp()


def rows(*pairs: tuple[str, str]) -> dict:
    return fntable.read(HEAD + "".join(f"| {i} | m | - | {s} |\n" for i, s in pairs)).by_id()


def run(name: str, cells=None, since=None, **kw) -> "tr.Report":
    return tr.report(tr.read(FIX / f"{name}.jsonl"), cells or {}, since, **kw)


class Numbers(unittest.TestCase):
    def test_rows_proven_per_hour(self):  # distinct rows reaching `proven` in [since, last event]; held is not proven
        rep = run("proven_rate", since=at("10:00"))
        self.assertEqual(rep.proven, ("R1", "R2"))
        self.assertEqual(rep.hours, 2.0)
        self.assertEqual(rep.proven_per_h, 1.0)

    def test_red_share_per_check_step(self):  # check events only, worst first; a red build is not a check
        rep = run("red_share")
        self.assertEqual([(s.step, s.red, s.runs) for s in rep.red], [("test", 1, 1), ("clippy", 2, 4), ("fmt", 0, 2)])
        self.assertEqual(rep.red[1].share, 0.5)

    def test_verifier_round_median_and_p90(self):  # verdict events with an end; p90 is the nearest rank
        rep = run("verifier_round")
        self.assertEqual((rep.round_median, rep.round_p90), (330.0, 540.0))

    def test_ten_slowest_steps(self):
        rep = run("slowest")
        self.assertEqual([s.step for s in rep.slowest], [f"step{i}" for i in range(12, 2, -1)])
        top = rep.slowest[0]
        self.assertEqual((top.kind, top.row, top.seconds), (tr.Kind.BUILD, "S12", 720.0))

    def test_why_each_held_row_waits(self):
        rep = run("held", rows(("H1", "planned"), ("H2", "planned"), ("H3", "proven")))
        h1, h4 = rep.held  # H2 proven after its hold; H3 proven in FUNCTIONS, the committed truth
        self.assertEqual((h1.row, h1.status, h1.why, h1.rule, h1.inputs), ("H1", "planned", HeldWhy.INPUTS,
                                                                           "RULES.md 48", ("tests/a.rs",)))
        self.assertEqual((h4.row, h4.status, h4.why, h4.rule), ("H4", "", None, "N1a"))  # not in FUNCTIONS; no such why

    def test_false_refusals(self):  # the same patch lands with no code change after an overrule, an admit or a rerun
        rep = run("false_refusal", patch_id={"b2": "pb", "b1": "pb"}.get)
        self.assertEqual(rep.refusals, 3)
        self.assertEqual([(f.row, f.because, f.rule) for f in rep.false_refusals],
                         [("F1", tr.Kind.OVERRULE, "RULES.md 41"), ("F2", tr.Kind.DEFER, "RULES.md 41"),
                          ("F3", tr.Kind.CHECK, "StubLeft")])

    def test_true_refusals(self):  # code changed, never landed, another check passed, excused after the land, parked
        rep = run("true_refusal")
        self.assertEqual((rep.refusals, rep.false_refusals), (5, ()))

    def test_since_drops_older_events(self):
        self.assertEqual(run("proven_rate", since=at("11:00")).proven, ("R1",))

    def test_since_windows_the_rates_never_the_held_rows(self):  # H1 was held at 10:00 and still waits at 11:00
        rep = run("held", rows(("H1", "planned")), since=at("11:00"))
        self.assertEqual(([h.row for h in rep.held], rep.refusals), (["H1", "H3", "H4"], 0))

    def test_a_refusal_in_the_window_reads_what_followed_it(self):
        self.assertEqual(len(run("false_refusal", since=at("10:00")).false_refusals), 2)
        self.assertEqual(run("false_refusal", since=at("10:01")).false_refusals, ())


class Cli(unittest.TestCase):
    def cli(self, *args: str) -> str:
        with tempfile.TemporaryDirectory() as d:
            fns = Path(d) / "FUNCTIONS.md"
            fns.write_text(HEAD + "| H1 | m | - | planned |\n", encoding="utf-8")
            r = subprocess.run([sys.executable, CLI, "report", "--log", str(FIX / "held.jsonl"),
                                "--functions", str(fns), "--repo", d, *args], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_json_is_the_typed_report(self):
        out = json.loads(self.cli("--json", "--since", "2026-12-17T10:00:00+00:00"))
        self.assertEqual(out["held"][0], {"row": "H1", "status": "planned", "why": "inputs", "rule": "RULES.md 48",
                                          "inputs": ["tests/a.rs"], "at": at("10:30")})
        self.assertEqual((out["proven"], out["refusals"], out["false_refusals"]), (["H2"], 1, []))

    def test_an_unreadable_functions_is_exit_2_not_a_report(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, CLI, "report", "--repo", d], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))

    def test_text_names_each_number(self):
        out = self.cli()
        for word in ("proven/h", "red share", "verifier round", "slowest", "held H1", "false refusals"):
            self.assertIn(word, out)


if __name__ == "__main__":
    unittest.main()
