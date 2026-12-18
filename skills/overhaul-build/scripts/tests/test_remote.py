"""[harness.remote]: builder slots on a second machine. A fake ssh (a local command) stands in for the host: it runs
the host program locally, and a bare clone stands in for the host repo."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests  # noqa: E402,F401  tests/__init__.py drops an inherited GIT_DIR & co (git hook, rebase -x, bisect run)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import anchors  # noqa: E402
import drive  # noqa: E402
import host_seam  # noqa: E402
import remote  # noqa: E402
import tracelog  # noqa: E402
from test_drive import THREE, Toy, git, pid_alive, put, wait_dead  # noqa: E402

FAKE_SSH = '''
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
args = sys.argv[1:]
while args and args[0] == "-o":
    args = args[2:]
host, cmd = args[0], args[1:]
with open(ROOT / "ssh.log", "a", encoding="utf-8") as fh:
    fh.write(host + " " + " ".join(cmd) + "\\n")
if (ROOT / "ssh_down").exists():
    print("ssh: connect to host " + host + " port 22: Connection timed out", file=sys.stderr)
    sys.exit(255)
sys.exit(subprocess.run(cmd).returncode)
'''


class RemoteToy(Toy):
    def make_remote(self, slots: int = 1, max_parallel: int = 1, down: bool = False, **kw) -> Path:
        self.root_hint = Path(tempfile.mkdtemp(prefix="remote-host-")).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root_hint, ignore_errors=True))
        host_git, work = self.root_hint / "host.git", self.root_hint / "work"
        put(self.root_hint / "fake_ssh.py", FAKE_SSH)
        py = Path(sys.executable).as_posix()
        extra = f"""
[harness.remote]
host = "remote-host"
name = "desk"
slots = {slots}
repo = '{host_git.as_posix()}'
git = '{host_git.as_posix()}'
work = '{work.as_posix()}'
python = ['{py}']
ssh = ['{py}', '{(self.root_hint / "fake_ssh.py").as_posix()}']
env = {{ APP_NATIVE_DIR = "D:/dev/native-sdk-1.0" }}
"""
        repo = self.make_repo(functions=THREE, max_parallel=max_parallel, harness_extra=extra, **kw)
        subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(host_git)], check=True, capture_output=True)
        # no git identity on the host: the builder commits with the laptop repo's (Pool.start)
        if down:
            put(self.root_hint / "ssh_down", "1")
        return repo


class TestRemoteDrive(RemoteToy):
    def test_a_ready_function_builds_on_the_free_remote_slot_and_lands(self):
        repo = self.make_remote()
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        recs = self.state(repo)["functions"]
        self.assertEqual({self.cell(repo, k) for k in recs}, {"proven"})  # a row's state is its cell (RS1)
        starts = {e["fn"]: e["detail"] for e in self.events(repo) if e["event"] == "build_start"}
        self.assertIn("host=desk", starts["F2"])  # F1 took the one local slot, F2 the remote one
        self.assertNotIn("host=", starts["F1"])
        brief = self.seen("F2-build-1.md")
        self.assertIn((self.root_hint / "work" / "wt" / "F2").as_posix(), brief)  # the host's worktree path
        self.assertNotIn((repo / ".overhaul" / "wt" / "F2").as_posix(), brief)
        self.assertIn("fn/F2", git(self.root_hint / "host.git", "branch", "--list", "fn/F2"))
        self.assertIn("remote-host", (self.root_hint / "ssh.log").read_text(encoding="utf-8"))
        self.assertFalse(list((self.root_hint / "work").glob("slot-*.pid")))  # the builder exited: no pid left
        self.assertIn("F2", git(repo, "log", "--oneline", "main"))  # fetched back, reviewed and landed on main

    def test_an_unreachable_host_goes_offline_and_requeues_without_an_attempt(self):
        repo = self.make_remote(down=True)
        rc, out = self.drive_cli(repo)
        self.assertEqual(rc, 0, out)
        recs = self.state(repo)["functions"]
        self.assertEqual({self.cell(repo, k) for k in recs}, {"proven"})  # a row's state is its cell (RS1)
        self.assertEqual(recs["F2"]["attempts"], recs["F1"]["attempts"])  # the offline try cost nothing
        offline = [e for e in self.events(repo) if e["event"] == "remote_offline"]
        self.assertEqual(len(offline), 1, offline)  # 10 min offline: no second try in this run
        self.assertIn("host=desk for 10 min", offline[0]["detail"])
        self.assertIn("unreachable", offline[0]["detail"])
        starts = [e["detail"] for e in self.events(repo) if e["event"] == "build_start" and e["fn"] == "F2"]
        self.assertTrue(starts[0].endswith("host=desk") and "host=" not in starts[-1], starts)


class TestOneBuildHost(RemoteToy):
    """N60: drive builds on one ssh host until PB17c places jobs over hosts; a second one is a typed refusal."""
    SECOND = "\n[[harness.hosts]]\nname = \"w2\"\nhost = \"w2.lan\"\nrepo = \"E:/r.git\"\n"

    def refusals(self, repo: Path) -> list:
        return [e for e in tracelog.read(repo / ".overhaul" / "log.jsonl").events if e.kind is tracelog.Kind.REFUSE]

    def test_two_ssh_build_hosts_refuse_drive_start_with_a_typed_reason_and_a_trace_event(self):
        repo = self.make_remote()
        with (repo / "overhaul.toml").open("a", encoding="utf-8") as fh:
            fh.write(self.SECOND)
        with self.assertRaisesRegex(drive.DriveError, "one_build_host"):
            drive.Driver(repo, drive.load_config(repo))
        (ev,) = self.refusals(repo)
        self.assertEqual((ev.rule, ev.inputs, ev.host, ev.name), (host_seam.HostRefusal.ONE_BUILD_HOST.value,
                                                                  ("desk", "w2"), tracelog.host_id(), "hosts_refused"))

    def test_a_reload_that_adds_a_second_build_host_is_refused_and_keeps_the_old_lanes(self):
        repo = self.make_remote(slots=2)
        drv = drive.Driver(repo, drive.load_config(repo))
        with (repo / "overhaul.toml").open("a", encoding="utf-8") as fh:
            fh.write(self.SECOND)
        drv.reload_slots()
        self.assertEqual(drv.remote.slots, 2)
        (ev,) = self.refusals(repo)
        self.assertEqual((ev.rule, ev.inputs, ev.name), ("one_build_host", ("desk", "w2"), "slots_reload_refused"))

    def test_the_hub_is_a_host_whose_id_is_the_trace_host_id(self):
        repo = self.make_remote(max_parallel=3)
        hub = drive.Driver(repo, drive.load_config(repo)).hub
        self.assertEqual((hub.id, hub.kind, hub.lanes, hub.address),
                         (tracelog.host_id(), host_seam.HostKind.HUB, 3, ""))
        self.assertEqual(hub.os, anchors.host_os())


class TestHostProgram(unittest.TestCase):
    """The program `python -` runs on the host, run here directly."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="remote-prog-")).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))

    def run_prog(self, job: dict, env: dict | None = None, wait: bool = True):
        p = subprocess.Popen([sys.executable, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env)
        p.stdin.write(remote.host_program(job))
        p.stdin.close()
        if wait:
            p.wait(timeout=60)
        return p

    def job(self, **kw) -> dict:
        base = {"action": "build", "fid": "F9", "attempt": 1, "slot": 0, "name": "desk", "host": "desk",
                "repo": "", "work": (self.root / "work").as_posix(),
                "wt": (self.root / "work" / "wt" / "F9").as_posix(),
                "branch": "fn/F9", "sha": "", "pidfile": (self.root / "work" / "slot-0.pid").as_posix(), "env": {},
                "path_prefix": [], "auth": False, "cmd": [], "brief": "# Build F9\n", "ship": {}, "lint_hook": ""}
        return {**base, **kw}

    def test_no_claude_auth_fails_fast_with_one_line(self):
        home = self.root / "home"
        home.mkdir()
        env = {k: v for k, v in os.environ.items() if k != remote.AUTH_ENV}
        env.update(HOME=str(home), USERPROFILE=str(home))
        p = self.run_prog(self.job(auth=True), env)
        self.assertEqual(p.returncode, remote.OFFLINE)
        err = p.stderr.read().decode().strip().splitlines()
        self.assertEqual(len(err), 1, err)
        self.assertIn("no Claude auth on desk: set CLAUDE_CODE_OAUTH_TOKEN", err[0])

    def test_a_spent_account_is_an_offline_host_not_an_attempt(self):
        spent = json.dumps({"type": "result", "is_error": True,
                            "result": "You've hit your weekly limit · resets Nov 11, 3am (America/Chicago)"})
        self.assertIn("weekly limit", remote.account_problem(0, spent.encode()))
        ok = json.dumps({"type": "result", "is_error": False, "result": "DONE: kept under the usage limit"})
        self.assertEqual(remote.account_problem(0, ok.encode()), "")
        self.assertIn("Invalid API key", remote.account_problem(1, "Invalid API key · Please run /login".encode()))
        self.assertEqual(remote.account_problem(1, b"error: tests failed"), "")

    def test_kill_job_kills_what_a_dropped_session_left_in_the_slot(self):
        src = self.root / "src"
        src.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@e"), ("config", "user.name", "t"),
                     ("commit", "-q", "--allow-empty", "-m", "base")):
            git(src, *args)
        subprocess.run(["git", "clone", "-q", "--bare", str(src), str(self.root / "host.git")], check=True)
        sha = git(src, "rev-parse", "HEAD").strip()
        hang = [sys.executable, "-c", "import time; time.sleep(300)"]
        job = self.job(repo=(self.root / "host.git").as_posix(), sha=sha, cmd=hang)
        helper = self.run_prog(job, wait=False)
        pidfile = Path(job["pidfile"])
        end = time.monotonic() + 30
        while not pidfile.is_file() and time.monotonic() < end:
            time.sleep(0.2)
        builder = int(pidfile.read_text(encoding="utf-8"))
        helper.kill()  # the session drops: only the helper dies, the builder runs on
        helper.wait(timeout=15)
        self.assertTrue(pid_alive(builder))
        self.addCleanup(lambda: pid_alive(builder) and subprocess.run(["taskkill", "/PID", str(builder), "/F"]
                                                                      if os.name == "nt" else ["kill", str(builder)]))
        k = self.run_prog({"action": "kill", "pidfile": pidfile.as_posix()})
        self.assertEqual(k.returncode, 0)
        self.assertTrue(wait_dead(builder))
        self.assertFalse(pidfile.exists())
        self.assertTrue((self.root / "work" / "briefs" / "F9.md").is_file())


    def test_builder_events_stream_to_stdout_and_the_host_log_with_a_heartbeat(self):
        src = self.root / "src"
        src.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@e"), ("config", "user.name", "t"),
                     ("commit", "-q", "--allow-empty", "-m", "base")):
            git(src, *args)
        subprocess.run(["git", "clone", "-q", "--bare", str(src), str(self.root / "host.git")], check=True)
        events = ('import json, sys, time\n'
                  'for i in range(3):\n'
                  '    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", '
                  '"name": "Bash"}]}}), flush=True)\n'
                  '    time.sleep(0.5)\n'
                  'print(json.dumps({"type": "result", "subtype": "success", "is_error": False}), flush=True)\n')
        job = self.job(repo=(self.root / "host.git").as_posix(), sha=git(src, "rev-parse", "HEAD").strip(),
                       cmd=[sys.executable, "-c", events], hb_s=0.3)
        p = self.run_prog(job)
        self.assertEqual(p.returncode, 0)
        out = p.stdout.read().decode().splitlines()
        self.assertEqual(len(out), 4)
        self.assertIn('"result"', out[-1])
        err = p.stderr.read().decode()
        self.assertIn(remote.HB_TAG, err)  # the laptop's relay reads these as life and drops them
        log = (self.root / "work" / "logs" / "F9.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("builder: assistant tools=Bash"), 3)
        self.assertIn("builder: result/success", log)
        self.assertIn("builder exit 0 after 4 events", log)
        self.assertIn("events=", (self.root / "work" / "logs" / "F9.hb").read_text(encoding="utf-8"))
        fetched = self.run_prog({"action": "log", "log": (self.root / "work" / "logs" / "F9.log").as_posix()})
        self.assertEqual(fetched.stdout.read(), (self.root / "work" / "logs" / "F9.log").read_bytes())


    def test_the_first_builder_line_reaches_the_laptop_before_the_builder_exits(self):
        """remote-hang-report 2026-11-10: proc.communicate() held every line until claude exited, so each slow remote
        build looked silent. A fake claude prints one event, then sleeps: that line must arrive while it sleeps."""
        src = self.root / "src"
        src.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@e"), ("config", "user.name", "t"),
                     ("commit", "-q", "--allow-empty", "-m", "base")):
            git(src, *args)
        subprocess.run(["git", "clone", "-q", "--bare", str(src), str(self.root / "host.git")], check=True)
        fake = ('import json, time\n'
                'print(json.dumps({"type": "system", "subtype": "init"}), flush=True)\n'
                'time.sleep(60)\n')
        job = self.job(repo=(self.root / "host.git").as_posix(), sha=git(src, "rev-parse", "HEAD").strip(),
                       cmd=[sys.executable, "-c", fake])
        p = self.run_prog(job, wait=False)
        got: list[bytes] = []
        reader = threading.Thread(target=lambda: got.append(p.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout=40)
        try:
            self.assertTrue(got and b'"init"' in got[0], f"no line before exit: {got}")
            self.assertIsNone(p.poll())  # the builder still sleeps: the line was streamed, not buffered
        finally:
            pidfile = Path(job["pidfile"])
            if pidfile.is_file():
                self.run_prog({"action": "kill", "pidfile": pidfile.as_posix()})
            p.kill()
            p.wait(timeout=15)


class TestRelay(unittest.TestCase):
    """The laptop side of a remote build: live output, heartbeats as life, a silent host killed."""

    def relay(self, code: str, idle_s: float):
        out, err = mock.Mock(buffer=io.BytesIO()), mock.Mock(buffer=io.BytesIO())
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            t0 = time.monotonic()
            res = remote.relay([sys.executable, "-c", code], b"", idle_s, poll_s=0.1)
        return res, out.buffer.getvalue().decode(), err.buffer.getvalue().decode(), time.monotonic() - t0

    def test_a_host_that_sends_nothing_is_killed_as_hung(self):
        (code, _, hung), _, _, took = self.relay("import time; time.sleep(60)", 1.0)
        self.assertTrue(hung)
        self.assertLess(took, 20)

    def test_heartbeats_keep_a_quiet_build_alive_and_never_reach_the_err_file(self):
        prog = ("import sys, time\n"
                "for i in range(8):\n"
                "    print('remote-hb t events=0 pid=1', file=sys.stderr, flush=True)\n"
                "    time.sleep(0.25)\n"
                "print('remote: note', file=sys.stderr, flush=True)\n"
                "print('{\"type\": \"result\"}', flush=True)\n")
        (code, err_text, hung), out, err, _ = self.relay(prog, 1.0)
        self.assertEqual((code, hung), (0, False))
        self.assertIn('"result"', out)
        self.assertEqual(err.strip(), "remote: note")
        self.assertNotIn("remote-hb", err_text)

    def test_a_host_the_watchdog_holds_is_refused_until_its_time(self):
        repo = Path(tempfile.mkdtemp())
        self.assertEqual(host_seam.held(repo, "desk"), "")
        path = host_seam.hold_path(repo, "desk")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"until": 1000.0, "why": "offline twice in 30 min"}), encoding="utf-8")
        self.assertIn("offline twice in 30 min", host_seam.held(repo, "desk", now=999.0))
        self.assertEqual(host_seam.held(repo, "desk", now=1001.0), "")


class TestPool(unittest.TestCase):
    CONF = {"host": "remote-host", "name": "desk", "slots": 2, "repo": "D:\\app\\v.git"}

    def test_no_table_or_zero_slots_means_no_pool(self):
        self.assertIsNone(remote.Pool.from_harness({}))
        self.assertIsNone(remote.Pool.from_harness({"remote": {**self.CONF, "slots": 0}}))
        pool = remote.Pool.from_harness({"remote": self.CONF})
        self.assertEqual((pool.repo, pool.work, pool.git, pool.python), ("D:/app/v.git", "D:/app/v.git.work",
                                                                         "desk", ["py", "-3"]))

    def test_remote_builds_get_their_own_timeout(self):
        self.assertEqual(remote.Pool(self.CONF).timeout_s, remote.TIMEOUT_MIN * 60)
        self.assertEqual(remote.Pool({**self.CONF, "timeout_min": 50}).timeout_s, 3000)

    def test_a_silent_timeout_is_the_host_not_the_row(self):
        log = mock.Mock()
        pool = remote.Pool(self.CONF, log)
        pool.busy = {0: "F1", 1: "F2"}
        err = Path(tempfile.mkdtemp()) / "x.err"
        err.write_text("", encoding="utf-8")
        with mock.patch.object(pool, "kill"):
            self.assertFalse(pool.after("F1", 1, True, err, now=0.0))  # timed out after real turns: the row's
            self.assertTrue(pool.after("F2", 1, True, err, now=0.0, silent=True))
        self.assertIsNone(pool.free_slot(1.0))
        self.assertIn("no builder output", log.call_args[0][2])

    def test_offline_window_and_slots(self):
        log = mock.Mock()
        pool = remote.Pool(self.CONF, log)
        pool.busy = {0: "F1", 1: "F2"}
        self.assertIsNone(pool.free_slot(0.0))
        err = Path(tempfile.mkdtemp()) / "x.err"
        err.write_text("noise\nremote: desk unreachable (ssh exit 255)\n", encoding="utf-8")
        with mock.patch.object(pool, "kill") as kill:
            self.assertFalse(pool.after("F1", 1, False, err, now=0.0))  # an ordinary builder failure
            self.assertTrue(pool.after("F2", remote.OFFLINE, False, err, now=0.0))
            kill.assert_called_once_with(1)
        self.assertIsNone(pool.free_slot(599.0))
        self.assertEqual(pool.free_slot(601.0), 0)
        log.assert_called_once()
        self.assertIn("host=desk for 10 min: remote: desk unreachable", log.call_args[0][2])

    def test_a_timed_out_build_is_killed_on_the_host_and_counts(self):
        pool = remote.Pool(self.CONF)
        pool.busy = {1: "F3"}
        with mock.patch.object(pool, "kill") as kill:
            self.assertFalse(pool.after("F3", -1, True, Path("missing.err"), now=0.0))
        kill.assert_called_once_with(1)
        self.assertEqual(pool.free_slot(0.0), 0)

    def test_brief_paths_map_to_the_host(self):
        pool = remote.Pool(self.CONF)
        text = "cd C:/Repo/.overhaul/wt/F1 && py -3 ~/.claude/skills/overhaul-build/scripts/dup.py"
        out = pool.map_text(text, {"C:/Repo/.overhaul/wt/F1": pool.wt("F1"),
                                   "~/.claude/skills/overhaul-build/scripts": "D:/w/skill/scripts"})
        self.assertEqual(out, "cd D:/app/v.git.work/wt/F1 && py -3 D:/w/skill/scripts/dup.py")


RUST_PLATFORMS = ("#[cfg(windows)]\n#[test]\nfn on_win() {}\n\n#[test]\nfn anywhere() {}\n\n"
                  "#[cfg(unix)]\n#[test]\nfn on_unix() {}\n")


class TestHosts(unittest.TestCase):
    """The one host record (Host), its one loader and `place`: the host seam every off-hub job goes through."""
    REMOTE = {"host": "remote-host", "name": "desk", "slots": 2, "repo": "D:\\app\\v.git", "timeout_min": 50,
              "python": "python3", "env": {"A": "1"}}

    def platforms(self):
        import anchors
        return {f.id.split("::")[1]: f.platform for f in anchors.test_fns("tests/a.rs", RUST_PLATFORMS)}

    def gate(self, *names, foreground=False):
        p = self.platforms()
        return host_seam.Job(host_seam.JobKind.GATE, "G1",
                          host_seam.Needs(tuple(p[n] for n in names if p[n] is not None), foreground))

    def host(self, hid, os, lanes=2, desktops=0):
        return host_seam.host_of({"name": hid, "host": hid, "os": os, "lanes": lanes, "desktops": desktops})

    def test_a_remote_table_loads_as_one_ssh_host_and_todays_pool(self):
        (h,) = host_seam.load_hosts({"remote": self.REMOTE})
        self.assertEqual((h.id, h.kind, h.address, h.lanes, h.os, h.desktops), ("desk", host_seam.HostKind.SSH,
                                                                                "remote-host", 2, "", 0))
        pool = remote.Pool.from_harness({"remote": self.REMOTE})
        self.assertEqual(pool.spec, h)
        self.assertEqual((pool.host, pool.name, pool.slots, pool.repo, pool.git, pool.work, pool.python, pool.env,
                          pool.timeout_s, pool.target),
                         ("remote-host", "desk", 2, "D:/app/v.git", "desk", "D:/app/v.git.work", ["python3"],
                          {"A": "1"}, 3000, "D:/app/v.git.work/target"))
        self.assertEqual(remote.Pool(self.REMOTE).spec, h)  # a table given straight to Pool loads the same way
        self.assertIsNone(remote.Pool.from_harness({"remote": {**self.REMOTE, "slots": -1}}))
        self.assertIsNone(remote.Pool.from_harness({"remote": {k: v for k, v in self.REMOTE.items() if k != "repo"}}))
        self.assertEqual(host_seam.load_hosts({"remote": {"slots": 2}}), [])  # no host: no host record, as no pool

    def test_slots_is_the_host_records_lanes_and_a_reload_rereads_them_through_the_loader(self):
        pool = remote.Pool.from_harness({"remote": self.REMOTE})
        pool.free_slot()
        pool.slots = 3
        self.assertEqual((pool.spec.lanes, pool.load), (3, host_seam.Load(0, 0)))
        pool.busy[0] = "F1"
        self.assertEqual(pool.load, host_seam.Load(1, 0))
        self.assertEqual(pool.lanes_in({"remote": {**self.REMOTE, "slots": 5}}), 5)
        self.assertEqual(pool.lanes_in({"hosts": [{"name": "desk", "host": "h2", "repo": "r", "lanes": 4}]}), 4)
        self.assertEqual(pool.lanes_in({}), 0)

    def test_a_hosts_table_gives_the_build_pool_its_target_and_two_build_hosts_are_refused(self):
        one = {"name": "w1", "host": "w1.lan", "repo": "E:/r.git", "lanes": 3, "os": "Windows", "target": "X:\\t\\w1"}
        pool = remote.Pool.from_harness({"hosts": [one, {"name": "c1", "kind": "cloud", "os": "linux"}]})
        self.assertEqual((pool.name, pool.slots, pool.spec.os, pool.target), ("w1", 3, "windows", "X:/t/w1"))
        with self.assertRaises(host_seam.HostError):
            remote.Pool.from_harness({"remote": self.REMOTE, "hosts": [one]})

    def test_each_refusal_names_its_typed_reason_and_the_hosts_it_read(self):
        one = {"name": "w1", "host": "w1.lan", "repo": "E:/r.git"}
        cases = [({"remote": self.REMOTE, "hosts": [one]}, host_seam.HostRefusal.ONE_BUILD_HOST, ("desk", "w1")),
                 ({"hosts": [one, {**one, "host": "x"}]}, host_seam.HostRefusal.DUPLICATE, ("w1",)),
                 ({"hosts": [{"name": "h", "host": "h", "kind": "hub"}]}, host_seam.HostRefusal.ENTRY, ("h",)),
                 ({"hosts": [{}]}, host_seam.HostRefusal.ENTRY, ()),
                 ({"remote": {**self.REMOTE, "slots": "two"}}, host_seam.HostRefusal.ENTRY, ())]
        for har, reason, inputs in cases:
            with self.subTest(reason=reason, inputs=inputs), self.assertRaises(host_seam.HostError) as cm:
                remote.Pool.from_harness(har)
            self.assertEqual((cm.exception.reason, cm.exception.inputs), (reason, inputs))
        with self.assertRaises(host_seam.HostError) as cm:
            remote.Pool.from_harness({"remote": self.REMOTE}).lanes_in({"remote": self.REMOTE, "hosts": [one]})
        self.assertIs(cm.exception.reason, host_seam.HostRefusal.ONE_BUILD_HOST)  # a reload refuses as a start does
        no_repo, cloud = {"name": "w3", "host": "w3.lan"}, {"name": "c1", "kind": "cloud"}
        self.assertEqual(remote.Pool.from_harness({"remote": self.REMOTE, "hosts": [no_repo, cloud]}).name, "desk")

    def test_a_windows_gated_gate_job_never_goes_to_a_non_windows_host(self):
        linux, unknown, win = self.host("lin", "linux", 8), self.host("odd", "", 8), self.host("win", "windows", 1)
        job = self.gate("on_win", "anywhere")
        self.assertEqual(host_seam.place(job, [linux, unknown]), host_seam.Placement(wait=host_seam.Wait.NO_HOST))
        self.assertEqual(host_seam.place(job, [linux, unknown, win]).host, win)
        busy = {"win": host_seam.Load(lanes=1)}
        self.assertEqual(host_seam.place(job, [linux, unknown, win], busy).wait, host_seam.Wait.LANES)
        self.assertEqual(host_seam.place(self.gate("on_unix"), [win, unknown, linux]).host, linux)
        self.assertEqual(host_seam.place(self.gate("on_win", "on_unix"), [win, linux]).wait, host_seam.Wait.NO_HOST)
        self.assertEqual(host_seam.place(self.gate("anywhere"), [unknown, win]).host, unknown)  # nothing gated

    def test_a_foreground_job_waits_for_a_free_desktop(self):
        win = self.host("win", "windows", lanes=2, desktops=1)
        fg = self.gate("on_win", foreground=True)
        self.assertEqual(host_seam.place(fg, [win], {"win": host_seam.Load(1, 1)}).wait, host_seam.Wait.DESKTOP)
        self.assertEqual(host_seam.place(fg, [win], {"win": host_seam.Load(1, 0)}).host, win)
        self.assertEqual(host_seam.place(self.gate("on_win"), [win], {"win": host_seam.Load(1, 1)}).host, win)
        self.assertEqual(host_seam.place(fg, [self.host("w0", "windows", 2, 0)]).wait, host_seam.Wait.NO_HOST)
        with self.assertRaises(ValueError):
            host_seam.Placement()

    def test_a_json_host_list_and_its_toml_form_give_equal_host_records(self):
        import tomllib
        toml = tomllib.loads('[[harness.hosts]]\nname = "w1"\nhost = "w1.lan"\ntarget = "X:/t/w1"\nos = "windows"\n'
                            '[[harness.hosts]]\nname = "w2"\nhost = "w2.lan"\ntarget = "X:/t/w2"\nos = "windows"\n'
                            'env = { CARGO_INCREMENTAL = "1" }\n')
        data = {"workers": [{"name": "w1", "host": "w1.lan", "target": "X:/t/w1"},
                            {"name": "w2", "host": "w2.lan", "target": "X:/t/w2", "env": {"CARGO_INCREMENTAL": "1"}}]}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "workers.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            from_json = host_seam.hosts_from_json(path, key="workers", defaults={"os": "windows"})
            path.write_text(json.dumps(data["workers"]), encoding="utf-8")  # a bare list loads the same
            self.assertEqual(host_seam.hosts_from_json(path, defaults={"os": "windows"}), from_json)
            with self.assertRaisesRegex(host_seam.HostError, "no host list under 'hosts'"):
                path.write_text(json.dumps(data), encoding="utf-8")
                host_seam.hosts_from_json(path, key="hosts")
        self.assertEqual(from_json, host_seam.load_hosts(toml["harness"]))
        self.assertEqual([h.target for h in from_json], ["X:/t/w1", "X:/t/w2"])

    def test_bad_host_entries_are_refused_with_their_reason(self):
        bad = [({"name": "a", "host": "a", "kind": "lan"}, "kind"), ({"name": "a"}, "ssh destination"),
               ({"name": "a", "host": "a", "lanes": -1}, "lanes"), ({"name": "a", "host": "a", "desktops": True},
                                                                    "desktops"), ({}, "name or a host"), ("a", "table")]
        for entry, why in bad:
            with self.subTest(entry=entry), self.assertRaisesRegex(host_seam.HostError, why):
                host_seam.host_of(entry)
        with self.assertRaisesRegex(host_seam.HostError, "twice"):
            host_seam.load_hosts({"remote": self.REMOTE, "hosts": [{"name": "desk", "host": "x"}]})
        with self.assertRaisesRegex(host_seam.HostError, "array of tables"):
            host_seam.load_hosts({"hosts": {"name": "x"}})
        self.assertEqual(host_seam.host_of({"name": "c", "kind": "cloud"}).kind, host_seam.HostKind.CLOUD)

    def test_probed_lanes_stay_within_the_owner_cap(self):
        h = self.host("desk2", "windows", lanes=4)
        facts = host_seam.HostFacts("desk2", "win32", "C:\\", {"C:\\": int(100e9)}, 1, {"cargo": 2})
        self.assertEqual((h.probed(facts).lanes, h.probed(facts).desktops), (2, 1))
        roomy = host_seam.HostFacts("desk2", "win32", "C:\\", {"C:\\": int(100e9)}, 1, {})
        self.assertEqual(h.probed(roomy).lanes, 4)  # the probe's 13 lanes never lift the configured cap


def top_imports(path: Path) -> set[str]:
    """The modules path imports at its top level (an import inside a function runs only when that function does)."""
    import ast
    out: set[str] = set()
    for n in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module.split(".")[0])
    return out


class TestEmitOn(unittest.TestCase):
    """T7: a trace event sent to another host's trace file through the host transport (the fake ssh runs it here)."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="remote-emit-")).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        put(self.root / "fake_ssh.py", FAKE_SSH)
        self.py = Path(sys.executable).as_posix()
        self.trace = (self.root / "state-home" / "state" / "events.jsonl").as_posix()
        self.ev = tracelog.typed(tracelog.Kind.NOTE, "note", 1765000000.0, text="laptop line", host="laptop")

    def host(self, python=None) -> host_seam.Host:
        return host_seam.host_of({"name": "state", "host": "state-host", "ssh": [self.py, str(self.root / "fake_ssh.py")],
                                  "python": python or [self.py, "-I"]})  # -I: no cwd or PYTHONPATH, as on the host

    def test_event_reaches_the_hosts_trace_once(self):
        remote.emit_on(self.host(), self.trace, self.ev)
        lines = Path(self.trace).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x) for x in lines], [self.ev.record()])
        self.assertEqual([e.kind for e in tracelog.read(self.trace).events], [tracelog.Kind.NOTE])

    def test_record_round_trips_through_parse(self):
        back = tracelog.parse(json.dumps(self.ev.record()))
        self.assertEqual((back.kind, back.record()), (tracelog.Kind.NOTE, self.ev.record()))

    def test_the_shipped_set_holds_every_module_it_imports_from_beside_it(self):
        """The host has none of these scripts: each module EMIT_SHIPPED sends imports at its top level only modules
        it also sends (or the stdlib), whatever the cwd the host program runs in."""
        scripts = Path(remote.__file__).resolve().parent
        beside = {p.stem for p in scripts.glob("*.py")}
        missing = {f"{name} imports {dep}" for name in remote.EMIT_SHIPPED
                   for dep in top_imports(scripts / f"{name}.py") & beside if dep not in remote.EMIT_SHIPPED}
        self.assertEqual(missing, set())

    def test_dropped_transport_refuses_with_its_reason(self):
        (self.root / "ssh_down").touch()
        with self.assertRaises(host_seam.HostError) as c:
            remote.emit_on(self.host(), self.trace, self.ev)
        self.assertIs(c.exception.reason, host_seam.HostRefusal.TRANSPORT)
        self.assertEqual(c.exception.inputs, ("state", self.trace))
        self.assertIn("ssh exit 255", str(c.exception))
        self.assertFalse(Path(self.trace).exists())

    def test_exit_zero_without_the_ack_refuses(self):
        with self.assertRaises(host_seam.HostError) as c:  # a host python that reads nothing and exits 0
            remote.emit_on(self.host(python=[self.py, "-c", "pass"]), self.trace, self.ev)
        self.assertIs(c.exception.reason, host_seam.HostRefusal.TRANSPORT)
        self.assertIn("no ack", str(c.exception))
        self.assertFalse(Path(self.trace).exists())


if __name__ == "__main__":
    unittest.main()
