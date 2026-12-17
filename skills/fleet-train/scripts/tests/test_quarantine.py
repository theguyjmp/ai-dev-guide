"""Main-red self-heal (quarantine.py, its wiring in the verifier's gate gate_sha.judge) and the beat alarms built on it. Temp folders;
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
import gate_sha  # noqa: E402
import harness as h  # noqa: E402
import quarantine as Q  # noqa: E402

RED = "tests/acceptance/slow.rs::test_slow"  # a proven row's test, red on main
MINE = "tests/acceptance/new.rs::test_new"  # a planned row's test
OTHER = "tests/acceptance/old.rs::test_old"  # a proven row's test, green on main
ROWS = {"R1": {"id": "R1", "tests": [MINE], "status": "planned", "file_list": ["src/a.rs"]},
        "R2": {"id": "R2", "tests": [], "status": "planned", "file_list": ["src/b.rs"]},
        "P1": {"id": "P1", "tests": [RED], "status": "proven", "file_list": ["src/slow.rs"]},
        "P2": {"id": "P2", "tests": [OTHER], "status": "proven", "file_list": ["src/old.rs"]}}
CAND = "1" * 40  # the trunk sha gated


class Fixture(unittest.TestCase):
    def setUp(self):
        for f in (h.ST / Q.KNOWN, h.ST / Q.BASELINE, h.ST / Q.CHECKS, h.ST / "events.jsonl"):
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

    def judge(self, fails):
        """gate_sha.judge on CAND over main, its gate failing exactly `fails`: (code, fails)."""
        def gate(ids, rows, quick=False):  # verdicts as given: judge applies the known-red rule itself
            self.log.append(("gate", tuple(fails)))
            return not fails, list(fails), ""
        with mock.patch.multiple(h, gate=gate, batch_review=lambda merged, **k: []), \
                mock.patch.object(gate_sha, "checkout", lambda sha: None), mock.patch.object(h.desk, "offload", lambda h: False):
            return gate_sha.judge(CAND, self.sha)

    def events(self):
        return [e["event"] for e in h.read_events()]


class Heal(Fixture):
    def test_red_on_main_only_is_quarantined_and_the_candidate_is_green(self):
        self.main("a" * 40, {RED: "test_slow timed out after 900 seconds"})
        self.assertEqual(self.judge([RED]), (gate_sha.GREEN, [RED]))
        self.assertEqual([e[0] for e in self.log].count("gate"), 1, "the run's verdict stands: no re-gate")
        entry = h.known_red()[RED]
        self.assertIn("timed out", entry["evidence"])
        self.assertTrue(entry["reason"].startswith("red alone on main"))
        req = h.HOME / entry["request"]
        self.assertIn("keep every assertion", req.read_text(encoding="utf-8"))
        self.assertIn("quarantine", self.events())
        n = len(self.runs)
        Q.main_baseline(h, [RED])
        self.assertEqual(len(self.runs), n, "verdicts are cached per main sha")

    def test_main_red_plus_a_candidate_failure_is_red(self):
        self.main("a" * 40, {RED: "red on main"})
        self.assertEqual(self.judge([RED, OTHER])[0], gate_sha.RED)
        self.assertIn(RED, h.known_red())
        self.assertNotIn(OTHER, h.known_red())

    def test_unbuilt_on_main_is_no_verdict_never_quarantined_and_left_failing(self):
        self.main("a" * 40, {RED: h.BUILD_FAILED + "extern location missing"})
        self.assertEqual(self.judge([RED])[0], gate_sha.RED)
        self.assertNotIn(RED, h.known_red(), "an exe that did not build on main proves nothing")
        self.assertNotIn("quarantine", self.events())

    def test_one_known_red_rule_filters_every_gate_selection_and_verdict(self):
        h.save(Q.KNOWN, {RED: "manager entry", MINE: "quarantined"})
        self.assertEqual(h.gate_tests(["R1"], dict(ROWS)), [OTHER], "a landing row's known-red test is skipped too")
        # a verdict gated elsewhere may still name known-red tests
        self.assertEqual(self.judge([MINE, RED])[0], gate_sha.GREEN)
        self.assertFalse(self.runs, "a known-red failure is never run on main")

    def test_a_failing_test_not_on_main_is_the_candidate_own(self):
        new = "tests/acceptance/added.rs::test_added"  # a test file only the candidate adds, listed by no row
        self.main("a" * 40, {new: h.BUILD_FAILED + "no test target"}, missing=(new.split("::")[0],))
        self.assertEqual(self.judge([new])[0], gate_sha.RED)
        self.assertFalse(self.runs)
        self.assertNotIn(new, h.known_red())

    def test_build_failure_is_not_cached(self):
        self.main("b" * 40, {OTHER: h.BUILD_FAILED + "extern location for sha2 does not exist"})
        red, unbuilt = Q.main_baseline(h, [OTHER])
        self.assertEqual((red, list(unbuilt)), ({}, [OTHER]), "unbuilt is reported apart, never as red")
        self.main("b" * 40, {})
        self.assertEqual(Q.main_baseline(h, [OTHER]), ({}, {}), "a test build failure is rerun, never cached red")

    def test_green_on_main_is_the_candidate_red(self):
        self.assertEqual(self.judge([OTHER])[0], gate_sha.RED)
        self.assertNotIn(OTHER, h.known_red())

    def test_cap_raises_main_broken(self):
        h.save(Q.KNOWN, {f"tests/acceptance/x{i}.rs::t": "manager entry" for i in range(3)})
        self.main("b" * 40, {OTHER: "red too"})
        with self.assertRaises(Q.MainBroken):  # gate_sha.main: no verdict
            self.judge([OTHER])
        self.assertIn("quarantine_cap", self.events())
        self.assertNotIn(OTHER, h.known_red())


class Release(Fixture):
    def test_green_on_main_returns_to_the_gate_and_is_throttled(self):
        self.main("a" * 40, {RED: "slow"})
        self.judge([RED])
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


class TreeSpec(Fixture):
    def test_the_gate_reads_the_acceptance_the_candidate_lands(self):
        """A candidate that rewrites R1's acceptance (MINE -> OTHER) is gated with OTHER: main's old line names a test the
        row may have moved and deleted."""
        spec = h.TRAIN / h.SPEC
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("| id | phase | module | deps | entry | acceptance | status | files |\n" + "|---" * 8 + "|\n"
                        f"| R1 | 1 | a | - | src/a.rs | {OTHER} | planned | src/a.rs |\n", encoding="utf-8")
        self.addCleanup(spec.unlink)
        seen = []
        with mock.patch.object(h, "gate", lambda ids, rows, quick=False: (seen.append(rows["R1"]["tests"]), (True, [], ""))[1]), \
                mock.patch.multiple(h, batch_review=lambda m, **k: []), mock.patch.object(gate_sha, "checkout", lambda sha: None), \
                mock.patch.object(h.desk, "offload", lambda h: False):
            gate_sha.judge(CAND, self.sha)
        self.assertEqual(seen, [[OTHER]])
        self.assertEqual(ROWS["R1"]["tests"], [MINE])  # main's rows are not mutated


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
