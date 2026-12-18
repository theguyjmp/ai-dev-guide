"""host_link: the one ssh link to a host (its client and options, and a bounded call with backoff and a slot cap).
A fake runner stands in for the ssh client, so no test opens a connection."""
from __future__ import annotations

import contextlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import tests  # noqa: E402,F401  tests/__init__.py drops an inherited GIT_DIR & co

import host_link  # noqa: E402
import host_seam  # noqa: E402

LOST = "kex_exchange_identification: read: Connection reset by peer"


class Fake:
    """The runner and slot locks a caller hands the link: scripted results, the argv each call ran."""

    def __init__(self):
        self.ran, self.script, self.held = [], [], set()

    def run(self, argv, timeout, env=None):
        self.ran.append((list(argv), env))
        rc, err = self.script.pop(0) if self.script else (0, "")
        if rc == 124:
            raise subprocess.TimeoutExpired(argv, timeout)
        return subprocess.CompletedProcess(argv, rc, "ok" if rc == 0 else "", err)

    @contextlib.contextmanager
    def slot(self, i, stale):
        if i in self.held:
            raise TimeoutError(i)
        self.held.add(i)
        try:
            yield
        finally:
            self.held.discard(i)


class TestHostLink(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="host-link-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        self.fake, self.clock, self.events = Fake(), [1000.0], []

    def link(self, **conf) -> host_link.Link:
        host = host_seam.host_of({"name": "desk", "host": "desk-host", **conf})
        return host_link.Link(host, self.dir / "link.json", self.fake.run, self.fake.slot, write=Path.write_text,
                              now=lambda: self.clock[0],
                              on_event=lambda name, **kw: self.events.append(name))

    def test_one_client_and_option_list_for_ssh_scp_and_git(self):
        lk = self.link()
        lk.ssh("echo ok")
        lk.scp([self.dir / "a", self.dir / "b"], "D:/kit")
        lk.git("fetch", "desk", cwd=self.dir)
        (ssh, _), (scp, _), (git, env) = self.fake.ran
        self.assertEqual(ssh, [*host_link.SSH, "desk-host", "echo ok"])
        self.assertEqual(scp[:1] + scp[1:len(host_link.SSH)], ["scp", *host_link.SSH[1:]])
        self.assertEqual(scp[-1], "desk-host:D:/kit")
        self.assertEqual(env["GIT_SSH_COMMAND"], " ".join(host_link.SSH))
        self.assertEqual(git[:3], ["git", "-C", str(self.dir)])

    def test_a_hosts_own_client_replaces_the_default(self):
        self.link(ssh=["fake-ssh"], scp="fake-scp -x").ssh("echo ok")
        self.assertEqual(self.fake.ran[0][0], ["fake-ssh", "desk-host", "echo ok"])
        self.assertEqual(host_link.reach(self.link(python="python3").host), (list(host_link.SSH), ["python3"]))
        self.link(scp="fake-scp -x").scp(self.dir / "a", "kit")
        self.assertEqual(self.fake.ran[-1][0], ["fake-scp", "-x", "-q", "-r", str(self.dir / "a"), "desk-host:kit"])

    def test_a_refusal_backs_off_doubling_with_no_client_inside_the_window(self):
        lk, waits = self.link(), []
        for _ in range(7):
            self.fake.script = [(255, LOST)]
            n = len(self.fake.ran)
            self.assertEqual(lk.ssh("echo ok").returncode, 255)
            refused = lk.ssh("echo ok")
            self.assertEqual((refused.returncode, len(self.fake.ran) - n), (255, 1))
            self.assertIn("backing off", refused.stderr)
            waits.append(round(lk.state()["until"] - self.clock[0]))
            self.clock[0] = lk.state()["until"] + 1
        self.assertEqual(waits, [30, 60, 120, 240, 480, 600, 600])
        self.assertEqual(self.events, ["link_down"])
        self.assertEqual(lk.ssh("echo ok").returncode, 0)
        self.assertEqual((lk.state(), self.events), ({}, ["link_down", "link_up"]))

    def test_a_remote_commands_own_fail_is_no_refusal(self):
        lk = self.link()
        self.fake.script = [(1, "The system cannot find the file specified."), (255, "ERROR: PID 1 not terminated")]
        self.assertEqual([lk.ssh("x").returncode, lk.ssh("y").returncode], [1, 255])
        self.assertEqual((lk.state(), self.events), ({}, []))

    def test_a_timeout_is_rc_124_and_backs_off(self):
        lk = self.link()
        self.fake.script = [(124, "")]
        self.assertEqual(lk.ssh("echo ok", timeout=4).returncode, 124)
        self.assertEqual(lk.state().get("fails"), 1)

    def test_no_free_slot_refuses_without_a_client_and_the_link_stays_up(self):
        lk = self.link()
        self.fake.held = set(range(host_link.SLOTS))
        saved, host_link.SLOT_WAIT = host_link.SLOT_WAIT, 0.3
        try:
            r = lk.ssh("echo ok")
        finally:
            host_link.SLOT_WAIT = saved
        self.assertEqual((r.returncode, self.fake.ran, lk.state()), (255, [], {}))
        self.assertIn("no free desk link slot", r.stderr)

    def test_one_owner_of_the_ssh_client_in_the_skill(self):
        """host_link is the only script naming an ssh or scp client or its options (one ssh owner)."""
        spawn = re.compile(r"""(?<![\w\]])\[\s*["'](ssh|scp)["']|ConnectTimeout|ServerAlive|BatchMode|GIT_SSH_COMMAND""")
        found = [f"{p.name}:{i}" for p in sorted(HERE.glob("*.py")) if p.name != "host_link.py"
                 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if spawn.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
