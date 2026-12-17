"""Windows lock and reject-reason fixes from a node pilot: a lock is released only by the process that holds it (a
train_error cleanup had deleted another process's live state lock) and is broken at once when its holder process is
gone (a waiter once sat hours behind a killed holder), a PermissionError on a lock file being deleted is contention,
not a crash, a taker that fails to name itself leaves no lock, beat marks a holder's progress, a lock timeout names
the holder, CargoSlots retries os.replace while a reader holds the file, and a unit-red reject reason ends with the
failing tests' names (a 6000-char tail had cut them off). Temp state only.

  py -3 tests/test_windows_locks.py
"""
from __future__ import annotations

import errno, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-locks-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt"),
                   "HARNESS_STACK": "node"})
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402
import cargo_slots  # noqa: E402


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def held(pid: int) -> str:
    """A lock file's text: drivelock's JSON record naming pid."""
    return json.dumps({"pid": pid, "start": "", "owner": "fleet-train", "since": "2026-12-17T00:00:00"})


def holder(p: Path) -> int:
    """The pid the lock file p's JSON record names."""
    return json.loads(p.read_text(encoding="utf-8"))["pid"]


def test_release_only_own():
    h.ST.mkdir(parents=True, exist_ok=True)
    p = h.ST / "state.lock"
    p.write_text(held(999999), encoding="utf-8")  # another process's live lock
    h.drivelock.drop(h.ST / "state.lock")
    check("another process's lock survives drivelock.drop", p.exists())
    p.write_text(held(os.getpid()), encoding="utf-8")
    h.drivelock.drop(h.ST / "state.lock")
    check("own lock is released", not p.exists())
    with h.lock("state"):
        check("lock() writes this pid", holder(h.ST / "state.lock") == os.getpid())
    check("lock() releases on exit", not p.exists())


def dead_pid() -> int:
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_timeout_names_holder():
    p = h.ST / "train.lock"
    live = os.getppid()  # a running process that is not this one
    p.write_text(held(live), encoding="utf-8")
    try:
        with h.lock("train", wait=0):
            check("held lock times out", False)
    except TimeoutError as e:
        check("timeout names the holder pid", str(live) in str(e), str(e))
    p.unlink()


def test_dead_holder_breaks_at_once():
    p = h.ST / "train.lock"
    p.write_text(held(dead_pid()), encoding="utf-8")  # fresh mtime: only the dead holder can free it
    with h.lock("train", wait=0):
        check("a lock whose holder is gone is taken at once", holder(h.ST / "train.lock") == os.getpid())
    check("no aside file is left", not list(h.ST.glob("train.lock.stale-*")))


def failed_probe():
    """The OS process probe fails with an error that is not "no such pid": no evidence the holder is gone."""
    if os.name == "nt":
        return mock.patch.object(h.drivelock, "_open_nt", lambda pid, access: (None, 31))  # ERROR_GEN_FAILURE
    return mock.patch.object(h.drivelock.os, "kill", mock.Mock(side_effect=OSError(errno.EIO, "probe failed")))


def test_unknown_holder_stays_held():
    p = h.ST / "train.lock"
    unreadable = mock.patch.object(h.drivelock, "proc_start", lambda pid: "")  # it runs, its start cannot be read
    for why, probe in (("a failed probe", failed_probe()), ("a holder whose start cannot be read", unreadable)):
        p.write_text(held(dead_pid()), encoding="utf-8")
        with probe:
            try:
                with h.lock("train", wait=0):
                    check(f"{why}: a lock is broken only on evidence its holder is gone", False)
            except TimeoutError:
                check(f"{why} leaves the lock held", p.exists())
        p.unlink(missing_ok=True)


def test_permission_error_is_contention():
    real, calls = os.open, []

    def flaky(path, flags, *a):
        if str(path).endswith("state.lock") and not calls:
            calls.append(1)
            raise PermissionError(13, "pending delete")
        return real(path, flags, *a)

    with mock.patch.object(h.os, "open", flaky):
        with h.lock("state", wait=5):
            check("PermissionError on open is retried", calls == [1])


def test_failed_taker_leaves_no_lock():
    p = h.ST / "failed.lock"

    def boom(*_a):
        raise OSError(5, "disk")

    with mock.patch.object(h.os, "write", boom):
        try:
            with h.lock("failed", wait=1):
                check("a taker that cannot name itself holds nothing", False)
        except OSError:
            check("a taker whose holder write fails removes its lock file (12-09: an empty lock blocked starts)", not p.exists())
    with h.lock("failed", wait=1):
        check("the lock is free after a failed taker", holder(h.ST / "failed.lock") == os.getpid())


def test_beat_marks_progress():
    p = h.ST / "cloud.lock"
    p.write_text(held(os.getpid()), encoding="utf-8")
    os.utime(p, (1, 1))
    h.beat("cloud")
    check("beat: the held lock's mtime is now (a watchdog reads progress from it)", time.time() - p.stat().st_mtime < 5)
    p.unlink()
    h.beat("cloud")
    check("beat: no lock is no error, and makes none", not p.exists())


def test_cargo_replace_retry():
    slots = cargo_slots.CargoSlots(lambda pid, start: True, path=TMP / "slots.json")
    real, calls = os.replace, []

    def flaky(src, dst):
        if len(calls) < 2:
            calls.append(1)
            raise PermissionError(13, "open by a reader")
        return real(src, dst)

    with mock.patch.object(cargo_slots.os, "replace", flaky):
        slots._write([])
    check("os.replace retried until the reader lets go", len(calls) == 2 and (TMP / "slots.json").exists())


def test_cargo_replace_gives_up():
    """The default writer's REPLACE_WAIT: past it the PermissionError is raised and no temp file is left."""
    d = TMP / "gives-up"
    d.mkdir()
    slots = cargo_slots.CargoSlots(lambda pid, start: True, path=d / "slots.json")
    with mock.patch.object(cargo_slots, "REPLACE_WAIT", 0), mock.patch.object(
            cargo_slots.os, "replace", side_effect=PermissionError(13, "held")):
        try:
            slots._write([{"pid": 1}])
            raised = False
        except PermissionError:
            raised = True
    check("past REPLACE_WAIT the default writer raises and leaves no temp", raised and list(d.iterdir()) == [])


def test_cargo_write_setting():
    """The `write` setting: a project's own writer gets (path, JSON text) and is the only thing that writes."""
    got = []
    d = TMP / "write-setting"
    d.mkdir()
    slots = cargo_slots.CargoSlots(lambda pid, start: True, path=d / "slots.json", write=lambda p, t: got.append((p, t)))
    pid, _ = slots.claim("f", "t", lambda: (11, "s"))
    check("a given writer receives the holders file and its JSON, and nothing else is written",
          pid == 11 and len(got) == 1 and got[0][0] == d / "slots.json" and json.loads(got[0][1])[0]["pid"] == 11
          and not any(d.glob("slots.json*")))


def test_cargo_lock_is_drivelocks():
    """CargoSlots' lock is drivelock's (N56, PB9a-x): its record names this process while held, a dead holder's lock
    is taken at once (the old body waited out LOCK_STALE), a live one waits, and one hung past LOCK_STALE is taken."""
    d = TMP / "cargo-lock"
    d.mkdir()
    slots = cargo_slots.CargoSlots(lambda pid, start: True, path=d / "slots.json")
    lk = d / "slots.json.lock"
    with slots._locked():
        rec = h.drivelock.path_holder(lk)
        check("the held cargo lock names this process", rec is not None and rec["pid"] == os.getpid())
    check("the cargo lock is dropped on exit", not lk.exists())
    lk.write_text(held(dead_pid()), encoding="utf-8")
    with slots._locked(wait=0):
        check("a dead holder's cargo lock is taken at once", h.drivelock.path_holder(lk)["pid"] == os.getpid())
    lk.write_text(held(os.getppid()), encoding="utf-8")
    try:
        with slots._locked(wait=0):
            check("a live holder's cargo lock is waited for", False)
    except TimeoutError:
        check("a live holder keeps the cargo lock", lk.exists())
    old = time.time() - cargo_slots.LOCK_STALE - 5
    os.utime(lk, (old, old))
    with slots._locked(wait=0):
        check("a cargo lock hung past LOCK_STALE is taken", h.drivelock.path_holder(lk)["pid"] == os.getpid())
    check("no aside file is left", sorted(p.name for p in d.iterdir()) == [])


def test_unit_red_log_names_tests():
    out = "x" * 9000 + "\nnot ok 3 - kit loads its manifest\n  ---\n  error: boom\n" + "y" * 7000
    r = h.unit_red_log(out)
    check("reason ends with the failing test names", "unit failures (1): kit loads its manifest" in r[-1500:])
    check("no failures: plain tail", h.unit_red_log("plain output") == "plain output")


for t in (test_release_only_own, test_timeout_names_holder, test_dead_holder_breaks_at_once, test_unknown_holder_stays_held,
          test_permission_error_is_contention, test_failed_taker_leaves_no_lock, test_beat_marks_progress,
          test_cargo_replace_retry, test_cargo_replace_gives_up, test_cargo_write_setting, test_cargo_lock_is_drivelocks,
          test_unit_red_log_names_tests):
    t()
done()
