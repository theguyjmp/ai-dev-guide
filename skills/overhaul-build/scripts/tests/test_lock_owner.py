"""drivelock as the one lock owner (PB9a-r readers, PB9a-w writers): every lock holds the JSON record, old text holds
nothing and keeps the install off the host (install_gate), the wait loop, stale ages, beat and procs.

  py -3 tests/test_lock_owner.py
"""
import errno
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drivelock as dl  # noqa: E402

LIVE = os.getppid()  # a running process that is not this one
SKILLS = Path(__file__).resolve().parents[3]

# The three old text formats PB9a-r still wrote (land's, fleet-train's, the harness's), each naming a live pid.
OLD_TEXTS = (f"land.py pid {LIVE} since 2026-12-17T00:00:00\n", str(LIVE), f"{LIVE} {dl.proc_start(LIVE)}")


def rec(pid: int, start: str = "", owner: str = "land.py") -> str:
    """A lock file's JSON record text."""
    return json.dumps({"pid": pid, "start": start, "owner": owner, "since": "2026-12-17T00:00:00"})


def dead_pid() -> int:
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def probe_fails(gone: bool):
    """The OS process probe fails: with "no such pid" (gone), or with any other error (no evidence either way)."""
    if os.name == "nt":
        return mock.patch.object(dl, "_open_nt", lambda pid, access: (None, dl.NO_SUCH_PID if gone else 31))
    err = ProcessLookupError(errno.ESRCH, "no such pid") if gone else OSError(errno.EIO, "probe failed")
    return mock.patch.object(dl.os, "kill", mock.Mock(side_effect=err))


class LockOwner(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="lock-owner-"))
        self.path = self.dir / "x.lock"

    def put(self, text: str, age: float = 0.0) -> None:
        self.path.write_text(text, encoding="utf-8")
        t = time.time() - age
        os.utime(self.path, (t, t))

    def test_a_reused_pid_holds_no_lock(self):
        for text in (rec(os.getpid(), "1"),):
            self.put(text)
            self.assertIsNone(dl.path_holder(self.path), text)
            self.assertEqual(dl.take(self.path, "t")["pid"], os.getpid())  # taken over at once
            self.assertTrue(dl.drop(self.path))

    def test_a_json_lock_with_a_live_pid_is_held(self):
        for text in (rec(LIVE), rec(LIVE, dl.proc_start(LIVE) or "")):
            self.put(text)
            self.assertEqual((dl.path_holder(self.path) or {}).get("pid"), LIVE, text)
            with self.assertRaises(dl.Held):
                dl.take(self.path, "t")
            self.assertFalse(dl.drop(self.path))  # another process's lock stays
            self.assertTrue(self.path.exists())

    def test_old_text_holds_no_record_and_is_an_old_lock(self):
        """PB9a-w deletes the old-format reader: old text is no holder (an unwritten lock, by age), and old_locks
        lists it so the install waits; the JSON record and an empty file (a taker mid-write) are not old."""
        for text in OLD_TEXTS:
            self.put(text)
            self.assertIsNone(dl.parse(text), text)
            self.assertIsNone(dl.path_holder(self.path), text)
            self.assertEqual(dl.old_locks([self.dir]), [self.path], text)
        for text in (rec(LIVE), ""):
            self.put(text)
            self.assertEqual(dl.old_locks([self.dir]), [], text)

    def test_take_with_wait_calls_on_wait_with_the_holder(self):
        self.put(rec(LIVE, owner="plan_land.py branch plan/a"))
        seen = []
        t0 = time.monotonic()
        with self.assertRaises(dl.Held):
            dl.take(self.path, "t", wait=0.5, on_wait=seen.append)
        self.assertGreaterEqual(time.monotonic() - t0, 0.5)
        self.assertEqual([(r["pid"], r["owner"]) for r in seen], [(LIVE, "plan_land.py branch plan/a")])

    def test_take_writes_the_json_record(self):
        took = dl.take(self.path, "land.py")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), took)
        self.assertEqual((took["pid"], took["owner"]), (os.getpid(), "land.py"))
        self.assertEqual(dl.path_holder(self.path)["pid"], os.getpid())
        self.assertTrue(dl.drop(self.path))
        self.assertFalse(self.path.exists())

    def test_stale_ages_hold(self):
        for stale in (120.0, 3600.0):
            self.put(rec(LIVE), age=stale - 30)
            with self.assertRaises(dl.Held):
                dl.take(self.path, "t", stale=stale)
            self.put(rec(LIVE), age=stale + 30)  # a live holder that stopped beating: hung, taken over
            self.assertEqual(dl.take(self.path, "t", stale=stale)["pid"], os.getpid())
            self.assertTrue(dl.drop(self.path))
        self.put(rec(LIVE), age=99_999)  # no stale age (land's lock): a live holder holds
        with self.assertRaises(dl.Held):
            dl.take(self.path, "t")

    def test_an_unwritten_lock_is_a_young_holder(self):
        self.put("", age=1)
        with self.assertRaises(dl.Held):
            dl.take(self.path, "t")
        self.assertFalse(dl.breakable(self.path))
        self.put("", age=dl.UNWRITTEN_S + 5)
        self.assertTrue(dl.breakable(self.path))
        self.assertEqual(dl.take(self.path, "t")["pid"], os.getpid())

    def test_the_probe_interval_caches_a_holder(self):
        self.put(rec(LIVE))
        with mock.patch.object(dl, "live", wraps=dl.live) as probe, mock.patch.object(dl, "POLL_SECS", 0.05):
            with self.assertRaises(dl.Held):
                dl.take(self.path, "t", wait=0.6)
        self.assertEqual(probe.call_count, 1)  # one probe per PROBE_SECS, not one per poll

    def test_a_holder_is_gone_only_on_evidence(self):
        """A lock is broken only on positive evidence its holder is gone: no such pid, or another start time (a reused
        pid). A probe that fails any other way keeps it held, as fleet-train's pid_state None did."""
        pid = dead_pid()
        for text in (rec(pid), rec(pid, "1")):
            self.put(text)
            with probe_fails(gone=False):
                self.assertEqual(dl.proc_start(pid), "", "a failed probe is no evidence the pid is gone")
                self.assertIsNotNone(dl.path_holder(self.path), text)
                self.assertFalse(dl.breakable(self.path), text)
                with self.assertRaises(dl.Held):
                    dl.take(self.path, "t")
            self.assertEqual(self.path.read_text(encoding="utf-8"), text, "the held lock is untouched")
            with probe_fails(gone=True):
                self.assertIsNone(dl.proc_start(pid))
                self.assertEqual(dl.take(self.path, "t")["pid"], os.getpid())  # no such pid: taken at once
            self.assertTrue(dl.drop(self.path))

    def test_a_lock_that_cannot_be_moved_waits_not_spins(self):
        self.put("", age=dl.UNWRITTEN_S + 5)
        with mock.patch.object(dl, "set_aside", return_value=False) as move, mock.patch.object(dl, "POLL_SECS", 0.1):
            with self.assertRaises(dl.Held):
                dl.take(self.path, "t", wait=0.3)
        self.assertLess(move.call_count, 10)

    def test_drop_reads_again_when_the_lock_is_unreadable_a_moment(self):
        dl.take(self.path, "t")
        real, calls = dl._seen, []
        with mock.patch.object(dl, "_seen", lambda p: None if not calls and not calls.append(1) else real(p)):
            self.assertTrue(dl.drop(self.path))
        self.assertFalse(self.path.exists())

    def test_beat_moves_the_mtime(self):
        self.put(rec(LIVE), age=500)
        dl.beat(self.path)
        self.assertLess(time.time() - self.path.stat().st_mtime, 5)
        dl.beat(self.dir / "gone.lock")  # no lock: nothing to do

    def test_procs_lists_a_bare_name_started_before_the_stamp(self):
        table = [(11, 1, "py -3 -u worker_loop.py 1"), (12, 1, "py -3 -u worker_loop.py 2"),
                 (13, 1, '"C:\\Program Files\\Python\\python.exe" C:\\h\\worker_loop.py 3'),
                 (14, 1, "notepad worker_loop.py"), (15, 1, "py -3 my_worker_loop.py"), (16, 1, "")]
        starts = {11: "100", 12: "300", 13: "100", 14: "100", 15: "100", 16: "100"}
        with mock.patch.object(dl, "process_table", lambda: table), \
                mock.patch.object(dl, "proc_start", lambda pid: starts.get(pid)), \
                mock.patch.object(dl, "start_epoch", lambda s: float(s)):
            self.assertEqual([pid for pid, _ in dl.procs(["worker_loop.py"], before=200.0)], [11, 13])

    def test_start_epoch_reads_this_process(self):
        when = dl.start_epoch(dl.proc_start(os.getpid()) or "")
        self.assertIsNotNone(when)
        self.assertLessEqual(when, time.time() + 1)
        self.assertGreater(when, time.time() - 86_400)

    def test_set_aside_keeps_the_lock_it_was_shown(self):
        """set_aside removes the lock whose text it was shown, keep() given its bytes first (code_channel's killed
        merge's index.lock), and gives back a lock a live taker wrote meanwhile."""
        self.put("git index bytes \x00")
        kept = []
        self.assertTrue(dl.set_aside(self.path, "git index bytes \x00", keep=kept.append))
        self.assertEqual((kept, self.path.exists()), ([b"git index bytes \x00"], False))
        self.put(f"{LIVE}")
        self.assertFalse(dl.set_aside(self.path, f"{dead_pid()}", keep=kept.append))
        self.assertEqual((self.path.read_text(encoding="utf-8"), len(kept)), (f"{LIVE}", 1))
        self.assertTrue(dl.set_aside(self.dir / "gone.lock", "x"))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["x.lock"])

    def test_break_dead_removes_only_a_lock_that_holds_nothing(self):
        """watchdog's stale .overhaul/lock: a dead holder's lock is removed, a live or young unwritten one stays."""
        self.put(rec(LIVE))
        self.assertFalse(dl.break_dead(self.path))
        self.put("", age=1)
        self.assertFalse(dl.break_dead(self.path))
        self.put(rec(dead_pid()))
        self.assertTrue(dl.break_dead(self.path))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_the_lock_body_grep_lists_drivelock_and_the_bodies_left(self):
        """N56's extension of the adapter grep: an exclusive create or a lock file's removal outside drivelock is a
        lock body. After PB9a-x only devping's remains (a skill of its own, without overhaul-build's drivelock)."""
        pat = re.compile(r"os\.O_EXCL|\b(lock|lk)\.unlink\b")
        hits = sorted(p.relative_to(SKILLS).as_posix() for p in SKILLS.rglob("*.py")
                      if "tests" not in p.parts and pat.search(p.read_text(encoding="utf-8", errors="replace")))
        self.assertEqual(hits, ["devping/scripts/devping.py", "overhaul-build/scripts/drivelock.py"])

    def test_no_legacy_symbol_remains(self):
        """PB9a-w deletes the per-adapter `legacy` setting and its formats: no skill file names them, tests included."""
        pat = re.compile(r"\bLegacy\b|\blegacy=|LOCK_LEGACY")
        hits = [p.relative_to(SKILLS).as_posix() for p in SKILLS.rglob("*.py")
                if p.name != Path(__file__).name and pat.search(p.read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual(hits, [])

    def test_the_adapter_grep_lists_the_fleet_train_files(self):
        """The plan's recorded adapter grep, `(\\bh\\.|with )lock\\(` over *.py, tests excluded: this repo's five files
        (the harness's nine are recorded in its own test)."""
        pat = re.compile(r"(\bh\.|with )lock\(")
        hits = sorted(p.relative_to(SKILLS).as_posix() for p in SKILLS.rglob("*.py")
                      if "tests" not in p.parts and pat.search(p.read_text(encoding="utf-8", errors="replace")))
        self.assertEqual(hits, [f"fleet-train/scripts/{n}.py"
                                for n in ("alarm_dispatch", "cloud", "gate_sha", "harness", "quarantine")])


if __name__ == "__main__":
    unittest.main()
