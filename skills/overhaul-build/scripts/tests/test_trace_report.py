"""The run report (release plan section 3, T5): `tracereport.report` over `tracelog.read`'s events, one fixture event
file per number in tests/fixtures/trace/, a false-refusal and a true-refusal case among them. Every join is on
patch_id, never row (N65): no_row_join.jsonl pins it. Run from the scripts dir:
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
CLI = str(SCRIPTS / "tracereport.py")
sys.path.insert(0, str(SCRIPTS))
import fntable  # noqa: E402
import tracelog as tr  # noqa: E402
import tracereport as rp  # noqa: E402
from anchors import HeldWhy  # noqa: E402

FIX = SCRIPTS / "tests" / "fixtures" / "trace"
HEAD = "| id | module | deps | status |\n|---|---|---|---|\n"


def at(hhmm: str) -> float:
    return dt.datetime.fromisoformat(f"2026-12-17T{hhmm}:00+00:00").timestamp()


def rows(*pairs: tuple[str, str]) -> dict:
    return fntable.read(HEAD + "".join(f"| {i} | m | - | {s} |\n" for i, s in pairs)).by_id()


def run(name: str, cells=None, since=None, **kw) -> "rp.Report":
    return rp.report(tr.read(FIX / f"{name}.jsonl").events, cells or {}, since, **kw)


class Numbers(unittest.TestCase):
    def test_rows_proven_per_hour(self):  # distinct rows whose change landed and was verified in [since, last event]
        rep = run("proven_rate", since=at("10:00"))
        self.assertEqual(rep.proven, ("R1", "R2"))
        self.assertEqual(rep.hours, 2.0)
        self.assertEqual(rep.proven_per_h, 1.0)

    def test_red_share_per_check_step(self):  # check events only, worst first; a red build is not a check
        rep = run("red_share")
        self.assertEqual([(s.step, s.red, s.runs) for s in rep.red], [("test", 1, 1), ("clippy", 2, 4), ("fmt", 0, 2)])
        self.assertEqual(rep.red[1].share, 0.5)
        self.assertEqual((rep.pushes.red, rep.pushes.runs), (2, 3))  # per change (patch_id): R1 red once is red

    def test_verifier_round_median_and_p90(self):  # verified events with an end; p90 is the nearest rank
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
        rep = run("false_refusal")  # F2 landed rebased (another sha): the same patch_id, so no code change
        self.assertEqual(rep.refusals, 3)
        self.assertEqual([(f.row, f.because, f.rule) for f in rep.false_refusals],
                         [("F1", tr.Kind.OVERRULE, "RULES.md 41"), ("F2", tr.Kind.DEFER, "RULES.md 41"),
                          ("F3", tr.Kind.CHECK, "StubLeft")])

    def test_true_refusals(self):  # code changed, never landed, another check passed, excused after the land, parked
        rep = run("true_refusal")
        self.assertEqual((rep.refusals, rep.false_refusals), (5, ()))

    def test_a_rerun_on_another_tree_is_no_excuse(self):  # the same change rebased passed: the refusal stands
        self.assertEqual(run("rerun_other_tree").false_refusals, ())

    def test_since_drops_older_events(self):
        self.assertEqual(run("proven_rate", since=at("11:00")).proven, ("R1",))

    def test_since_windows_the_rates_never_the_held_rows(self):  # H1 was held at 10:00 and still waits at 11:00
        rep = run("held", rows(("H1", "planned")), since=at("11:00"))
        self.assertEqual(([h.row for h in rep.held], rep.refusals), (["H1", "H3", "H4"], 0))

    def test_a_refusal_in_the_window_reads_what_followed_it(self):
        self.assertEqual(len(run("false_refusal", since=at("10:00")).false_refusals), 3)
        self.assertEqual(run("false_refusal", since=at("10:01")).false_refusals, ())

    def test_joins_are_on_patch_id_never_row(self):  # N65: one row's other change neither excuses, clears nor proves
        rep = run("no_row_join", rows(("J2", "planned")))
        self.assertEqual((rep.refusals, rep.false_refusals), (2, ()))
        self.assertEqual([(h.row, h.why, h.rule) for h in rep.held], [("J2", HeldWhy.INPUTS, "N38")])
        self.assertEqual(rep.proven, ("J2",))  # J3's verified change never landed

    def test_defects_count(self):
        evs = [tr.TraceEvent(tr.Kind.DEFECT, rule="KeyError", inputs=("drive.py:1",)), tr.typed("note", "n")]
        self.assertEqual(rp.report(evs, {}).defects, 1)

    def test_every_fixture_key_is_typed(self):  # a malformed patch_id or unkeyed verified would load quietly as extra
        for f in sorted(FIX.glob("*.jsonl")):
            for e in tr.read(f).events:
                self.assertTrue(e.kind is not None and "patch_id" not in e.extra, f"{f.name}: {e.name} {e.row}")


class Cli(unittest.TestCase):
    def cli(self, *args: str, traces=("held",)) -> str:
        with tempfile.TemporaryDirectory() as d:
            fns = Path(d) / "FUNCTIONS.md"
            fns.write_text(HEAD + "| H1 | m | - | planned |\n", encoding="utf-8")
            named = [a for t in traces for a in ("--trace", str(FIX / f"{t}.jsonl"))]
            r = subprocess.run([sys.executable, CLI, "report", *named,
                                "--functions", str(fns), "--repo", d, *args], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_json_is_the_typed_report(self):
        out = json.loads(self.cli("--json", "--since", "2026-12-17T10:00:00+00:00"))
        self.assertEqual(out["held"][0], {"row": "H1", "status": "planned", "why": "inputs", "rule": "RULES.md 48",
                                          "inputs": ["tests/a.rs"], "at": at("10:30")})
        self.assertEqual((out["proven"], out["refusals"], out["false_refusals"]), (["H2"], 1, []))
        self.assertEqual((out["proven_per_h"], out["red_share"]), (1 / out["hours"], None))  # derived once, here

    def test_an_unreadable_functions_is_exit_2_not_a_report(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, CLI, "report", "--trace", str(FIX / "held.jsonl"), "--repo", d],
                               capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))

    def test_a_missing_trace_is_exit_2_not_an_empty_report(self):
        r = subprocess.run([sys.executable, CLI, "report", "--trace", str(FIX / "nothing.jsonl")], capture_output=True,
                           text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))

    def test_reads_every_trace_named(self):  # a project may keep two: fleet-train's events.jsonl and drive's log.jsonl
        out = json.loads(self.cli("--json", traces=("held", "proven_rate")))
        self.assertEqual(out["proven"], ["R4", "R1", "H2", "R2"])

    def test_text_names_each_number(self):
        out = self.cli()
        for word in ("proven/h", "red share", "verifier round", "slowest", "held H1", "false refusals", "defects 0"):
            self.assertIn(word, out)


class SearchAndTags(unittest.TestCase):  # TG6: function-tags plan sections 3, 7 and 8f over tags.jsonl
    def setUp(self):
        self.rep = run("tags", since=at("10:00"))

    def test_searches_per_row(self):  # a search with no row is "-"; one before `since` is outside the window
        self.assertEqual(self.rep.searches, (rp.Count("S1", 2), rp.Count("-", 1), rp.Count("S2", 1)))

    def test_refusals_by_rule(self):
        self.assertEqual(self.rep.refusal_rules, (rp.Count("8b fence", 2), rp.Count("8h policy", 1)))

    def test_top_gap_words(self):
        self.assertEqual(self.rep.gaps, (rp.Count("spin", 2), rp.Count("gyroid", 1)))

    def test_tag_cost_per_run(self):
        self.assertEqual(self.rep.tag_cost, (
            rp.TagCost("t1", calls=3, items=75, input=2700, output=1200, cache_write=9900, cache_read=5100, ms=24000),
            rp.TagCost("t2", calls=1, items=25, input=900, output=400, cache_write=5000, cache_read=0, ms=8000)))

    def test_reads_under_the_prefix_not_first_of_its_hour(self):
        self.assertEqual(self.rep.under_prefix, (rp.UnderPrefix("t1", at("10:14"), cache_read=100, prefix=5000),))

    def test_text_and_json_name_each(self):
        text = "\n".join(self.rep.lines())
        for word in ("searches per row S1 2, - 1, S2 1", "refusals by rule 8b fence 2, 8h policy 1",
                     "top gap words spin 2, gyroid 1", "tag cost t1: 3 calls", "reads under the prefix t1 100/5000"):
            self.assertIn(word, text)
        out = self.rep.to_json()
        self.assertEqual((out["gaps"][0], out["under_prefix"][0]["cache_read"]), ({"key": "spin", "n": 2}, 100))

    def test_a_trace_dir_is_read_folded(self):  # the CLI's --trace takes a per-process trace dir too
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "s1-4.jsonl").write_bytes((FIX / "tags.jsonl").read_bytes())
            fns = Path(d) / "FUNCTIONS.md"
            fns.write_text(HEAD, encoding="utf-8")
            r = subprocess.run([sys.executable, CLI, "report", "--trace", d, "--functions", str(fns), "--json"],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["gaps"][0], {"key": "spin", "n": 2})


class Unreadable(unittest.TestCase):  # a record naming a kind its schema refuses is counted by kind and why, never 0
    LINE = {"t": "2026-12-17T10:00:00Z", "event": "search", "kind": "search", "row": "S1", "step": "find",
            "query": "rotate body"}  # a search door's line from before Search gained its hit count

    def test_a_search_without_its_hits_is_counted_unreadable_not_dropped(self):
        rep = rp.report([tr.parse(json.dumps(self.LINE)), tr.parse(json.dumps(self.LINE | {"hits": 3}))], {})
        self.assertEqual(rep.searches, (rp.Count("S1", 1),))
        self.assertEqual(rep.unreadable, (rp.Unreadable(
            tr.Kind.SEARCH, "a search event's payload Search lacks or mistypes hits", 1),))
        text = "\n".join(rep.lines())
        self.assertIn("unreadable records 1: search 1 (a search event's payload Search lacks or mistypes hits)", text)
        self.assertEqual(rep.to_json()["unreadable"], [{"kind": "search", "why": rep.unreadable[0].why, "n": 1}])

    def test_a_typed_trace_has_none(self):
        rep = run("tags", since=at("10:00"))
        self.assertEqual(rep.unreadable, ())
        self.assertIn("unreadable records 0", rep.lines())


if __name__ == "__main__":
    unittest.main()
