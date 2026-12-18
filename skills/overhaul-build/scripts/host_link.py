"""The one owner of ssh, scp and git over ssh to a host. Stdlib only: remote.py ships it."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import host_seam

OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
SSH, SCP, PYTHON = ["ssh", *OPTS], ["scp", *OPTS], ["py", "-3"]
BACKOFF = (30.0, 600.0)  # doubling
REFUSED, TIMED_OUT = 255, 124
SLOTS = 3  # sshd MaxStartups drops bursts
SLOT_WAIT = 600.0
SLOT_STALE = 4 * 3600 + 600
LOST = re.compile(r"kex_exchange_identification|Connection (closed|reset|refused|timed out)|lost connection|"
                  r"connection abort|ssh: connect to host|banner exchange|Could not resolve hostname|"
                  r"No route to host|Network is unreachable|Permission denied \(publickey")


def as_list(v, default) -> list[str]:
    """tags: command, argv, list, parse, split, config, key, default"""
    if v is None or v == "" or v == []:
        return list(default)
    return [str(x) for x in v] if isinstance(v, list) else shlex.split(str(v), posix=False)


def reach(host: host_seam.Host) -> tuple[list[str], list[str]]:
    """tags: host, ssh, transport, command, python, remote, reach, client"""
    return as_list(host.conf.get("ssh"), SSH), as_list(host.conf.get("python"), PYTHON)


def wait(fails: int) -> float:
    """tags: backoff, wait, retry, delay, refusal, doubling, link, outage"""
    return min(BACKOFF[1], BACKOFF[0] * 2 ** max(0, fails - 1))


def ask(cmd: list, program: bytes, timeout: float) -> tuple[int | None, bytes, str]:
    """tags: host, job, ssh, run, program, remote, stdout, transport"""
    try:
        p = subprocess.run(cmd, input=program, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, b"", f"{type(e).__name__}: {e}"
    return p.returncode, p.stdout, p.stderr.decode("utf-8", errors="replace").strip()[-300:]


def push(loc, sha, fid):
    """'' or why not.
    tags: git, push, host, repo, build, sha, ref, remote"""
    import land
    p = land.git(loc["repo"], "push", "-q", "-f", loc["git"], f"{sha}:refs/remote-builds/{fid}", check=False)
    if p.returncode:
        return f"git push of fn/{fid} to {loc['git']} failed: {(p.stderr or p.stdout).strip()[:300]}"
    p = land.git(loc["repo"], "push", "-q", loc["git"], f"{loc['main']}:refs/heads/{loc['main']}", check=False)
    if p.returncode and land.UNREACHABLE.search(p.stderr or ""):
        return f"git push of {loc['main']} to {loc['git']} failed: {p.stderr.strip()[:300]}"
    return ""


def fetch(loc, fid):
    """'' or why not.
    tags: git, fetch, host, repo, build, worktree, reset, remote"""
    import land
    ref = f"refs/remote-builds/{fid}"
    p = land.git(loc["repo"], "fetch", "-q", loc["git"], f"+refs/heads/fn/{fid}:{ref}", check=False)
    if p.returncode:
        return f"git fetch of fn/{fid} from {loc['git']} failed: {(p.stderr or p.stdout).strip()[:300]}"
    p = land.git(loc["wt"], "reset", "-q", "--hard", ref, check=False)
    land.git(loc["repo"], "update-ref", "-d", ref, check=False)
    return "" if p.returncode == 0 else f"reset of the worktree to fetched fn/{fid} failed: {p.stderr.strip()[:300]}"


@dataclass(frozen=True)
class Link:
    """tags: host, ssh, link, transport, backoff, slot, connection, remote"""
    host: host_seam.Host
    state_file: Path
    run: Callable[..., subprocess.CompletedProcess]
    slot: Callable
    write: Callable[[Path, str], None]
    now: Callable[[], float] = time.time
    on_event: Callable[..., None] = lambda name, **kw: None

    def state(self) -> dict:
        """tags: link, state, backoff, read, status, outage, up, down"""
        try:
            return json.loads(Path(self.state_file).read_text(encoding="utf-8")) or {}
        except (OSError, ValueError):
            return {}

    def save(self, st: dict) -> None:
        """tags: link, state, save, write, atomic, backoff, file, persist"""
        self.write(Path(self.state_file), json.dumps(st))

    def ssh(self, cmd: str, timeout: float = 180) -> subprocess.CompletedProcess:
        """tags: ssh, run, command, remote, host, shell, execute, link"""
        return self._call([*reach(self.host)[0], self.host.address, cmd], timeout)

    def scp(self, src, dst: str, timeout: float = 600) -> bool:
        """tags: scp, copy, send, upload, file, remote, host, link"""
        srcs = [str(f) for f in src] if isinstance(src, (list, tuple)) else [str(src)]
        argv = [*as_list(self.host.conf.get("scp"), SCP), "-q", "-r", *srcs, f"{self.host.address}:{dst}"]
        return self._call(argv, timeout).returncode == 0

    def git(self, *a, cwd, timeout: float = 600) -> subprocess.CompletedProcess:
        """tags: git, fetch, push, remote, ssh, repo, host, link"""
        env = {**os.environ, "GIT_SSH_COMMAND": " ".join(reach(self.host)[0])}
        return self._call(["git", "-C", str(cwd), *a], timeout, env)

    def _call(self, argv: list, timeout: float, env=None) -> subprocess.CompletedProcess:
        if (r := self._backoff(argv)) is not None:
            return r
        held = self._slot(min(timeout, SLOT_WAIT))
        if held is None:
            return subprocess.CompletedProcess(argv, REFUSED, "", f"no free {self.host.id} link slot of {SLOTS} in "
                                               f"{round(min(timeout, SLOT_WAIT))}s")
        try:
            if (r := self._backoff(argv)) is not None:
                return r
            st, t = self.state(), self.now()
            if st.get("fails"):  # a probe claims the next window
                token = f"{os.getpid()}-{threading.get_ident()}-{t}"
                self.save({**st, "until": t + wait(st["fails"] + 1), "probe": token})
                if self.state().get("probe") != token:
                    return self._backoff(argv) or subprocess.CompletedProcess(argv, REFUSED, "", "another call probes")
            try:
                r = self.run(argv, timeout, env)
            except subprocess.TimeoutExpired as e:
                r = subprocess.CompletedProcess(argv, TIMED_OUT, e.output or "", f"timeout {timeout}s")
            self._note(r)
            return r
        finally:
            held.__exit__(None, None, None)

    def _slot(self, within: float):
        t0 = time.monotonic()
        while True:
            for i in range(SLOTS):
                held = self.slot(i, SLOT_STALE)
                try:
                    held.__enter__()
                    return held
                except TimeoutError:
                    pass
            if time.monotonic() - t0 >= within:
                return None
            time.sleep(0.25)

    def _backoff(self, argv: list):
        st, t = self.state(), self.now()
        if st.get("fails") and t < st.get("until", 0):
            return subprocess.CompletedProcess(argv, REFUSED, "", f"{self.host.id} link down since {st.get('since')}: "
                                               f"backing off {round(st['until'] - t)}s more ({st.get('why', '')})")
        return None

    def _note(self, r: subprocess.CompletedProcess) -> None:
        st, t = self.state(), self.now()
        lost = r.returncode == TIMED_OUT or r.returncode != 0 and bool(LOST.search(r.stderr or ""))
        if not lost:
            if st.get("fails"):
                self.save({})
                self.on_event("link_up", down_secs=round(t - st.get("t0", t)), fails=st["fails"])
            return
        fails = st.get("fails", 0) + 1
        why = ((r.stderr or "").strip().splitlines() or [f"exit {r.returncode}"])[-1][-200:]
        since = st.get("since") or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        self.save({"fails": fails, "until": t + wait(fails), "t0": st.get("t0", t), "since": since, "why": why})
        if fails == 1:
            self.on_event("link_down", why=why, retry_secs=wait(1))
