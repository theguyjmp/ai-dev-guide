"""Main-red self-heal (quarantine.py, its wiring in harness.try_batch) and the beat alarms built on it. Temp folders;
git, cargo and the gate are fakes."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-quarantine-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import beat_alarms  # noqa: E402
import harness as h  # noqa: E402
import quarantine as Q  # noqa: E402

RED = "tests/acceptance/slow.rs::test_slow"  # a proven row's test, red on main
MINE = "tests/acceptance/new.rs::test_new"  # the batch row's own test
OTHER = "tests/acceptance/old.rs::test_old"  # a proven row's test, green on main
ROWS = {"R1": {"id": "R1", "tests": [MINE], "status": "planned", "file_list": ["src/a.rs"]},
        "R2": {"id": "R2", "tests": [], "status": "planned", "file_list": ["src/b.rs"]},
        "P1": {"id": "P1", "tests": [RED], "status": "proven", "file_list": ["src/slow.rs"]},
        "P2": {"id": "P2", "tests": [OTHER], "status": "proven", "file_list": ["src/old.rs"]}}
BATCH = [{"row": "R1", "sha": "1" * 40}, {"row": "R2", "sha": "2" * 40}]


class Fixture(unittest.TestCase):
    def setUp(self):
        for f in (h.ST / Q.KNOWN, h.ST / Q.BASELINE, h.ST / Q.CHECKS, h.ST / Q.BROKEN, h.ST / "events.jsonl"):
            f.unlink(missing_ok=True)
        for f in (h.HOME / "notes").rglob("*.md*") if (h.HOME / "notes").exists() else []:
            f.unlink()
        self.runs, self.log = [], []
        self.main("a" * 40, {})

    def main(self, sha, red, missing=(), moved=False):
        """main is `sha`; run_alone fails exactly the tests in `red` ({test: tail}); the files in `missing` are not on
        main; moved: main is no longer in the train tree."""
        self.sha, self.red = sha, red

        @contextmanager
        def at_main():
            yield sha

        def git(*a, **k):
            gone = a[:2] == ("cat-file", "-e") and a[2].split(":", 1)[1] in missing or moved and a[0] == "merge-base"
            return SimpleNamespace(stdout=sha + "\n" if a[:2] == ("rev-parse", "main") else "", returncode=int(gone))
        for name, fake in {"git": git,
                           "at_main": at_main,
                           "run_alone": lambda tests, timeout=1800: (self.runs.append(list(tests)),
                                                                     {t: red[t] for t in tests if t in red})[1]}.items():
            p = mock.patch.object(h, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def batch(self, gate_results, batch=None, rows=None):
        it = iter(gate_results)

        def gate(ids, rows, quick=False):  # verdicts as given: try_batch applies the known-red rule itself
            fails = list(next(it))
            self.log.append(("gate", tuple(fails)))
            return not fails, fails, ""
        fakes = {"build_train": lambda batch, rows: (list(batch), []), "batch_review": lambda merged, **k: [],
                 "finish_spec": lambda ids: self.log.append(("land", tuple(ids))),
                 "reject": lambda q, why: self.log.append(("reject", q["row"])),
                 "probe_culprit": lambda merged, rows, fails: self.log.append(("probe", tuple(fails))), "gate": gate}
        batch = batch or BATCH
        h.save("queue.json", list(batch))  # a row lands only while queued with its sha (harness.superseded)
        with mock.patch.multiple(h, **fakes):
            return h.try_batch(list(batch), {**ROWS, **(rows or {})})

    def events(self):
        return [e["event"] for e in h.read_events()]


class Heal(Fixture):
    def test_red_on_main_only_is_quarantined_and_the_batch_lands_on_that_verdict(self):
        self.main("a" * 40, {RED: "test_slow timed out after 900 seconds"})
        landed = self.batch([[RED]])
        self.assertEqual([q["row"] for q in landed], ["R1", "R2"])
        self.assertIn(("land", ("R1", "R2")), self.log)
        self.assertFalse([e for e in self.log if e[0] in ("reject", "probe")])
        self.assertEqual([e[0] for e in self.log].count("gate"), 1, "the run's verdict stands: no re-gate")
        only = [e for e in h.read_events() if e["event"] == "accept_main_red_only"]
        self.assertEqual([(e["tests"], e["rows"]) for e in only], [([RED], ["R1", "R2"])])
        entry = h.known_red()[RED]
        self.assertIn("timed out", entry["evidence"])
        self.assertTrue(entry["reason"].startswith("red alone on main"))
        req = h.HOME / entry["request"]
        self.assertIn("keep every assertion", req.read_text(encoding="utf-8"))
        self.assertIn("quarantine", self.events())
        n = len(self.runs)
        Q.main_baseline(h, [RED])
        self.assertEqual(len(self.runs), n, "verdicts are cached per main sha")

    def regated(self, red, gates, **main):
        self.main("a" * 40, red, **main)
        landed = self.batch(gates)
        self.assertGreaterEqual([e[0] for e in self.log].count("gate"), 2)
        self.assertNotIn("accept_main_red_only", self.events())
        return landed

    def test_main_red_plus_a_branch_failure_regates_then_probes(self):
        landed = self.regated({RED: "red on main"}, [[RED, OTHER]] * 6)
        self.assertIn(RED, h.known_red())
        self.assertNotIn(OTHER, h.known_red())
        self.assertIn(("probe", (OTHER,)), self.log)
        self.assertFalse(landed)

    def test_unbuilt_on_main_is_no_verdict_never_quarantined_and_left_to_blame(self):
        self.main("a" * 40, {RED: h.BUILD_FAILED + "extern location missing"})
        landed = self.batch([[RED]] * 3)
        self.assertNotIn(RED, h.known_red(), "an exe that did not build on main proves nothing")
        self.assertNotIn("quarantine", self.events())
        self.assertIn(("probe", (RED,)), self.log, "the failure stands for blame")
        self.assertFalse(landed)

    def test_main_moved_past_the_gated_tree_regates(self):
        self.assertEqual(len(self.regated({RED: "red on main"}, [[RED], []], moved=True)), 2)

    def test_one_known_red_rule_filters_every_gate_selection_and_verdict(self):
        h.save(Q.KNOWN, {RED: "manager entry", MINE: "quarantined"})
        self.assertEqual(h.gate_tests(["R1"], dict(ROWS)), [OTHER], "a landing row's known-red test is skipped too")
        landed = self.batch([[MINE, RED]])  # a verdict gated elsewhere may still name known-red tests
        self.assertEqual(len(landed), 2)
        self.assertFalse(self.runs, "a known-red failure is never run on main, blamed or probed")
        self.assertFalse([e for e in self.log if e[0] in ("reject", "probe")])

    def test_a_failing_test_not_on_main_is_the_batch_own(self):
        new = "tests/acceptance/added.rs::test_added"  # a test file only the batch adds, listed by no row
        self.main("a" * 40, {new: h.BUILD_FAILED + "no test target"}, missing=(new.split("::")[0],))
        landed = self.batch([[new]] * 6)
        self.assertFalse(self.runs)
        self.assertNotIn(new, h.known_red())
        self.assertIn(("probe", (new,)), self.log)
        self.assertFalse(landed)

    def test_an_absorbed_row_owns_its_test(self):
        absorbed = "tests/acceptance/abs.rs::test_abs"
        self.main("a" * 40, {RED: "red on main", absorbed: "red on main too"})
        batch = [dict(BATCH[0], absorbs=["A1"]), BATCH[1]]
        rows = {"A1": {"id": "A1", "tests": [absorbed], "status": "planned", "file_list": ["src/abs.rs"]}}
        self.batch([[absorbed, RED], [absorbed], []], batch=batch, rows=rows)
        self.assertNotIn(absorbed, h.known_red(), "a landing row's test is never main-red")
        self.assertNotIn("accept_main_red_only", self.events())
        self.assertIn(("reject", "R1"), self.log)

    def test_build_failure_is_not_cached(self):
        self.main("b" * 40, {OTHER: h.BUILD_FAILED + "extern location for sha2 does not exist"})
        red, unbuilt = Q.main_baseline(h, [OTHER])
        self.assertEqual((red, list(unbuilt)), ({}, [OTHER]), "unbuilt is reported apart, never as red")
        self.main("b" * 40, {})
        self.assertEqual(Q.main_baseline(h, [OTHER]), ({}, {}), "a test build failure is rerun, never cached red")

    def test_green_on_main_bisects_as_before(self):
        self.batch([[OTHER]] * 3)
        self.assertNotIn(OTHER, h.known_red())
        self.assertIn(("probe", (OTHER,)), self.log)
        self.assertIn("reject", [e[0] for e in self.log])

    def test_own_test_is_never_run_on_main(self):
        self.main("a" * 40, {MINE: "unbuilt"})
        self.batch([[MINE], []])
        self.assertFalse(any(MINE in r for r in self.runs))
        self.assertIn(("reject", "R1"), self.log)

    def test_cap_raises_main_broken_and_pauses_until_main_moves(self):
        h.save(Q.KNOWN, {f"tests/acceptance/x{i}.rs::t": "manager entry" for i in range(3)})
        self.main("b" * 40, {OTHER: "red too"})
        with self.assertRaises(Q.MainBroken):
            self.batch([[OTHER]])
        self.assertNotIn("reject", [e[0] for e in self.log])
        self.assertIn("quarantine_cap", self.events())
        self.assertTrue(Q.paused(h))
        self.main("c" * 40, {})
        self.assertFalse(Q.paused(h))
        self.assertIn("main_unpaused", self.events())

    def test_pause_leaves_only_fix_rows_and_clears_when_tests_pass_alone(self):
        pq = [{"row": "R1", "ts": 1}, {"row": "CLEAN-fix-main", "ts": 2}]
        broken = {"t": h.iso(), "sha": "e" * 40, "quarantined": [], "red": [OTHER]}
        h.save(Q.BROKEN, dict(broken))
        self.main("e" * 40, {OTHER: "still red"})
        self.assertEqual([q["row"] for q in Q.train_queue(h, pq)], ["CLEAN-fix-main"])
        self.assertTrue(Q.paused(h))
        self.assertEqual(Q.train_queue(h, pq[:1]), [])
        h.save(Q.BROKEN, dict(broken))  # forget the recheck throttle
        self.main("e" * 40, {})  # green alone now, main unchanged
        self.assertFalse(Q.paused(h))
        self.assertEqual(Q.train_queue(h, pq), pq)


class Release(Fixture):
    def test_green_on_main_returns_to_the_gate_and_is_throttled(self):
        self.main("a" * 40, {RED: "slow"})
        self.batch([[RED], []])
        h.save(Q.KNOWN, {**h.known_red(), "tests/acceptance/x0.rs::t": "manager entry"})
        self.main("d" * 40, {"tests/acceptance/x0.rs::t": "still red"})
        self.assertEqual(Q.release(h), [RED])
        self.assertEqual(list(h.known_red()), ["tests/acceptance/x0.rs::t"])
        req = Q.request_path(h, RED)
        self.assertFalse(req.exists())
        self.assertTrue(req.with_name(req.name + ".done").exists())
        self.assertIn("unquarantine", self.events())
        n = len(self.runs)
        self.assertEqual(Q.release(h), [])
        self.assertEqual(len(self.runs), n)


class Alarms(Fixture):
    def test_known_red_says_whether_a_fix_is_worked(self):
        h.save(Q.KNOWN, {RED: "manager entry"})
        self.assertIn("NO fix request", beat_alarms.known_red(h)[0])
        Q.write_request(h, RED, "tail", "e" * 40)
        self.assertIn("NOT dispatched", beat_alarms.known_red(h)[0])
        disp = h.HOME / "notes" / "DISPATCH.md"
        disp.write_text("fix-slow-1 | opus | notes/requests/fix-test-slow.md | open | -\n", encoding="utf-8")
        self.assertIn("fix worked by fix-slow-1", beat_alarms.known_red(h)[0])
        disp.write_text("fix-slow-1 | opus | notes/requests/fix-test-slow.md | done | x\n", encoding="utf-8")
        self.assertIn("still red", beat_alarms.known_red(h)[0])
        h.save(Q.KNOWN, {})
        self.assertEqual(beat_alarms.known_red(h), [])

    def test_repeat_test_fires_on_two_gates_unless_quarantined(self):
        ev = [{"event": "gate_stage", "stage": "acceptance", "failed": [OTHER]},
              {"event": "gate_stage", "stage": "acceptance-quick", "failed": [OTHER, MINE]}]
        out = beat_alarms.repeat_test(h, ev)
        self.assertTrue(out and out[0].startswith(f"REPEAT-TEST {OTHER} failed 2"))
        self.assertEqual(beat_alarms.repeat_test(h, ev[:1]), [])
        h.save(Q.KNOWN, {OTHER: "manager entry"})
        self.assertEqual(beat_alarms.repeat_test(h, ev), [])

    def test_origin_behind(self):
        self.assertEqual(beat_alarms.origin_behind(lambda *a: "0\n"), [])
        self.assertEqual(beat_alarms.origin_behind(lambda *a: ""), [])
        self.assertTrue(beat_alarms.origin_behind(lambda *a: "3\n")[0].startswith("ORIGIN-BEHIND origin main is 3"))


class MergedSpec(Fixture):
    def test_the_gate_reads_the_acceptance_the_batch_lands(self):
        """A batch that rewrites R1's acceptance (MINE -> OTHER) is gated with OTHER: main's old line names a test the
        row may have moved and deleted."""
        spec = h.TRAIN / h.SPEC
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("| id | phase | module | deps | entry | acceptance | status | files |\n" + "|---" * 8 + "|\n"
                        f"| R1 | 1 | a | - | src/a.rs | {OTHER} | planned | src/a.rs |\n", encoding="utf-8")
        self.addCleanup(spec.unlink)
        seen = []
        with mock.patch.object(h, "gate", lambda ids, rows, quick=False: (seen.append(rows["R1"]["tests"]), (True, [], ""))[1]), \
                mock.patch.multiple(h, build_train=lambda batch, rows: (list(batch), []), batch_review=lambda m, **k: [],
                                    finish_spec=lambda ids: None, reject=lambda q, why: None):
            h.save("queue.json", list(BATCH))
            h.try_batch(list(BATCH), dict(ROWS))
        self.assertEqual(seen, [[OTHER]])
        self.assertEqual(ROWS["R1"]["tests"], [MINE])  # main's rows are not mutated

    def test_no_train_spec_keeps_main_rows(self):
        self.assertIs(h.train_spec(ROWS), ROWS)


class Settings(Fixture):
    """Each setting of quarantine.Settings (h.QUARANTINE) and each per-call setting, against its default."""

    def settings(self, **kw):
        p = mock.patch.object(h, "QUARANTINE", Q.Settings(**kw))
        p.start()
        self.addCleanup(p.stop)

    def test_defaults_are_the_train_behaviour(self):
        self.assertEqual(h.QUARANTINE, Q.Settings())

    def test_base_judges_at_the_given_ref_and_none_at_base_ref(self):
        refs = []

        @contextmanager
        def at_main(ref=None):
            refs.append(ref)
            yield self.sha
        self.main("a" * 40, {RED: "red"})
        calls, git = [], h.git
        with mock.patch.multiple(h, at_main=at_main, git=lambda *a, **k: calls.append(a) or git(*a, **k)):
            self.assertTrue(Q.heal(h, BATCH, ROWS, [RED], base="verified"))
            Q.main_baseline(h, [OTHER])
        self.assertEqual(refs, ["verified", None], "base: at_main(base); none: the host's BASE_REF")
        self.assertIn(("cat-file", "-e", f"verified:{RED.split('::')[0]}"), calls)
        self.assertIn(("rev-parse", "verified"), calls)

    def test_ids_default_to_the_merged_rows(self):
        self.main("a" * 40, {MINE: "own red"})
        self.assertFalse(Q.heal(h, BATCH, ROWS, [MINE]), "R1 of the merged batch owns MINE")

    def test_no_verdict_tails_are_never_cached_nor_quarantined(self):
        tail = "no verdict alone: hit its cap twice"
        self.main("a" * 40, {RED: tail})
        with mock.patch.object(h, "QUARANTINE", Q.Settings(no_verdict=("no verdict alone: ",))):
            red, none = Q.main_baseline(h, [RED])
            self.assertEqual((red, list(none)), ({}, [RED]))
            self.assertFalse(Q.heal(h, BATCH, ROWS, [RED], ids=["R1", "R2"]))
            self.assertEqual(len(self.runs), 2, "a no-verdict tail is rerun, never cached")
        self.assertEqual(Q.main_baseline(h, [RED])[0], {RED: tail}, "default: only a build failure is no verdict")

    def test_stamped_keeps_the_baseline_through_the_host_checked_pair(self):
        stamp, saved = ["c1"], []

        def load_checked(name, default):
            got = h.load(name, None)
            return stamp[0], got["value"] if got and got["code"] == stamp[0] else default

        def save_checked(name, code, value):
            saved.append(code)
            h.save(name, {"code": code, "value": value})
        self.settings(stamped=True)
        self.main("a" * 40, {RED: "red"})
        with mock.patch.multiple(h, load_checked=load_checked, save_checked=save_checked, create=True):
            Q.main_baseline(h, [RED])
            Q.main_baseline(h, [RED])
            self.assertEqual((saved, len(self.runs)), (["c1"], 1), "stamped and cached")
            stamp[0] = "c2"
            Q.main_baseline(h, [RED])
        self.assertEqual((saved, len(self.runs)), (["c1", "c2"], 2), "a new code drops the cache")

    def test_on_known_runs_after_entries_and_before_release(self):
        calls = []
        self.settings(on_known=lambda hh: calls.append(sorted(hh.known_red())))
        self.main("a" * 40, {RED: "red"})
        Q.heal(h, BATCH, ROWS, [RED], ids=["R1", "R2"])
        self.assertEqual(calls, [[RED]], "after the entry is written")
        Q.release(h)
        self.assertEqual(calls, [[RED], [RED]], "release runs it first (a backfill)")

    def test_write_request_template(self):
        Q.write_request(h, RED, "tail", "b" * 40, Q.FLAKY_REQUEST)
        self.assertIn("FLAKY", Q.request_path(h, RED).read_text(encoding="utf-8"))
        Q.request_path(h, RED).unlink()
        Q.write_request(h, RED, "tail", "b" * 40)
        self.assertIn("fails run ALONE on main", Q.request_path(h, RED).read_text(encoding="utf-8"))


class Flaky(Fixture):
    def test_flaky_is_quarantined_and_released_only_once_its_request_is_closed(self):
        self.assertEqual(Q.flaky(h, {RED: "red in the gate, green alone"}, "c" * 40, "gate tail"), [RED])
        entry = h.known_red()[RED]
        self.assertTrue(Q.is_flaky(entry) and entry["evidence"] == "gate tail" and entry["sha"] == "c" * 40)
        self.assertIn("FLAKY", Q.request_path(h, RED).read_text(encoding="utf-8"))
        self.assertEqual(Q.flaky(h, {RED: "again"}, "c" * 40), [], "an entry is written once")
        self.assertEqual(Q.release(h), [], "green alone proves nothing for a flaky test while its request is open")
        self.assertTrue(Q.close_request(h, RED))
        self.assertFalse(Q.close_request(h, RED), "no request: nothing to close")
        self.assertEqual(Q.release(h), [RED])

    def test_flaky_past_cap_pauses(self):
        h.save(Q.KNOWN, {f"tests/acceptance/k{i}.rs::k": "red" for i in range(Q.CAP)})
        with self.assertRaises(Q.MainBroken):
            Q.flaky(h, {RED: "flaky"}, "c" * 40)
        self.assertNotIn(RED, h.known_red())
        self.assertTrue((h.ST / Q.BROKEN).exists())


class AloneRunner(unittest.TestCase):
    """run_tests and run_alone share one alone-runner: pass, failure tail, perf debt, timeout, missing binary."""
    OUT = {"t_ok": (0, "ok"), "t_red": (101, "assert left == right"), "t_perf": (101, "frame over budget: 12 ms"), "t_slow": None}
    T = [f"tests/acceptance/ra.rs::{n}" for n in ("t_ok", "t_red", "t_perf", "t_slow")] + ["tests/acceptance/rc.rs::t_ok"]

    def sh(self, cmd, cwd=None, check=True, env=None, timeout=None, stdin=None):
        if cmd[0] == "cargo":
            exe = json.dumps({"executable": "bin/ra", "target": {"name": "ra", "kind": ["test"]}})
            return SimpleNamespace(returncode=0, stdout=exe, stderr="")
        if self.OUT[cmd[-1]] is None:
            raise subprocess.TimeoutExpired(cmd, 900)
        rc, out = self.OUT[cmd[-1]] if cmd[2] == "--test-threads=1" else (101, "loaded")
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")

    def test_cargo(self):
        with mock.patch.object(h, "sh", self.sh), mock.patch.dict(h.P, accept="cargo"):
            want = sorted([self.T[1], self.T[3], self.T[4]])
            self.assertEqual(sorted(h.run_tests(self.T)), want)
            alone = h.run_alone(self.T)
        self.assertEqual(sorted(alone), want)
        self.assertIn("assert left", alone[self.T[1]])
        self.assertIn("900", alone[self.T[3]])
        self.assertIn("test build failed", alone[self.T[4]])

    def test_cmd_profile(self):
        def sh(argv, **k):
            name = next(a for a in argv if a.startswith("--n=")).split("=", 1)[1].strip("^$")
            if name == "t_slow":
                raise subprocess.TimeoutExpired(argv, 900)
            rc, out = self.OUT[name]
            return SimpleNamespace(returncode=rc, stdout=f"not ok 1 - {name}\n{out}" if rc else out, stderr="")
        prof = {"accept": "runner {names} {file}", "accept_name": "--n=^{name}$", "accept_fail_re": r"^not ok \d+ - (.+)$"}
        with mock.patch.object(h, "sh", sh), mock.patch.dict(h.P, prof):
            alone = h.run_alone(self.T[:4])
        self.assertEqual(sorted(alone), sorted([self.T[1], self.T[3]]))


if __name__ == "__main__":
    unittest.main()
