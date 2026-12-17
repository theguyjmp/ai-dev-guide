"""Cloud hosts' ref transport (PB17b): a job file on the lane branch; under the prefix, a session's claim-<id>,
release-<id> (REASON file) and result <id> refs. fleet-train cloud.py keeps its frontier and state and calls this."""
from __future__ import annotations

import argparse
import json
import re
import shlex
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

import host_seam
import tracelog

EXIT_TRAILER = "Remote-Exit: "  # the job's exit code
NONE_OPEN = 3  # `serve --once`: no open job
NO_ACCOUNT_EXIT = 75  # remote.OFFLINE: account at its limit; never overage
JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._]*\Z")


class TransportError(RuntimeError):
    pass


class GitRun(Protocol):
    def __call__(self, *args: str, cwd: Path, check: bool = True, input: str | None = None
                 ) -> subprocess.CompletedProcess: ...


def run_git(*args: str, cwd: Path, check: bool = True, input: str | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", input=input, stdin=None if input is not None else subprocess.DEVNULL)
    if check and p.returncode:
        raise TransportError(f"git {' '.join(args[:2])} -> {p.returncode}: {(p.stderr or p.stdout).strip()[-300:]}")
    return p


class RefKind(str, Enum):
    CLAIM = "claim"
    RELEASE = "release"
    RESULT = "result"
    OTHER = "other"  # the caller's own refs


def silent(seen: float | None, now: float, ttl: float) -> bool:
    """A claim with no result expires `ttl` s after `seen`."""
    return bool(seen) and now - seen > ttl


@dataclass(frozen=True)
class RefTransport:
    repo: Path
    lane_wt: Path
    git: GitRun = run_git
    remote: str = "origin"
    prefix: str = "cloud/"
    lane: str = "harness-cloud"
    jobs: str = "assign"
    job_re: re.Pattern = JOB_ID

    def ref(self, name: str) -> str:
        return f"refs/heads/{self.prefix}{name}"

    def listing(self, under: str) -> dict[str, str]:
        out = self.git("ls-remote", self.remote, f"refs/heads/{under}*", cwd=self.repo).stdout
        refs = (ln.split("\t") for ln in out.splitlines() if "\t" in ln)
        return {ref.rsplit(f"refs/heads/{under}", 1)[1]: sha for sha, ref in refs}

    def heads(self) -> dict[str, str]:
        return self.listing(self.prefix)

    def parse(self, name: str) -> tuple[RefKind, str]:
        for kind in (RefKind.CLAIM, RefKind.RELEASE):
            if name.startswith(f"{kind.value}-"):
                return kind, name[len(kind.value) + 1:]
        return (RefKind.RESULT, name) if self.job_re.match(name) else (RefKind.OTHER, name)

    def fetch(self) -> None:
        self.git("fetch", "-q", "--prune", self.remote, f"+refs/heads/{self.prefix}*:refs/remotes/{self.remote}/"
                 f"{self.prefix}*", cwd=self.repo, check=False)

    def fetch_result(self, job: str, branch: str) -> str:
        """Fetched like an ssh build's fn/<id>; "" when absent."""
        if self.git("fetch", "-q", self.remote, f"+{self.ref(job)}:refs/heads/{branch}", cwd=self.repo,
                    check=False).returncode:
            return ""
        return self.git("rev-parse", branch, cwd=self.repo).stdout.strip()

    def exit_code(self, sha: str) -> int | None:
        msg = self.git("log", "-1", "--format=%B", sha, cwd=self.repo, check=False).stdout
        codes = [ln[len(EXIT_TRAILER):] for ln in msg.splitlines() if ln.startswith(EXIT_TRAILER)]
        return int(codes[-1]) if codes and codes[-1].lstrip("-").isdigit() else None

    def push(self, sha: str, name: str) -> bool:
        return self.git("push", "-q", "-f", self.remote, f"{sha}:{self.ref(name)}", cwd=self.repo,
                        check=False).returncode == 0

    def delete(self, names) -> None:
        if names:
            self.git("push", "-q", self.remote, "--delete", *[self.ref(n) for n in names], cwd=self.repo, check=False)

    def drop(self, ref: str, sha: str) -> None:
        """Only while `ref` still holds sha."""
        self.git("push", "-q", self.remote, f"--force-with-lease={ref}:{sha}", f":{ref}", cwd=self.repo, check=False)

    def reason(self, sha: str) -> str:
        return self.git("show", f"{sha}:REASON", cwd=self.repo, check=False).stdout.strip() or "no REASON file"

    # ---- hub: the lane branch

    def sync_lane(self, readme: str) -> None:
        """lane_wt at the lane branch, else an orphan holding `readme`."""
        have = self.git("ls-remote", self.remote, f"refs/heads/{self.lane}", cwd=self.repo).stdout.strip()
        if have:
            self.git("fetch", "-q", self.remote, f"+refs/heads/{self.lane}:refs/remotes/{self.remote}/{self.lane}",
                     cwd=self.repo)
        if not (self.lane_wt / ".git").exists():
            if have:
                self.git("worktree", "add", "-q", "-f", "-B", self.lane, str(self.lane_wt),
                         f"{self.remote}/{self.lane}", cwd=self.repo)
            else:
                self.git("worktree", "add", "-q", "--orphan", "-B", self.lane, str(self.lane_wt), cwd=self.repo)
                (self.lane_wt / "README.md").write_text(readme, encoding="utf-8")
        elif have:
            self.git("reset", "-q", "--hard", f"{self.remote}/{self.lane}", cwd=self.lane_wt)
        (self.lane_wt / self.jobs).mkdir(exist_ok=True)

    def write_job(self, job: str, data: Mapping) -> None:
        (self.lane_wt / self.jobs / f"{job}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")

    def job_ids(self) -> list[str]:
        return [p.stem for p in (self.lane_wt / self.jobs).glob("*.json")]

    def drop_job(self, job: str) -> None:
        (self.lane_wt / self.jobs / f"{job}.json").unlink(missing_ok=True)

    def publish(self, msg: str) -> None:
        self.git("add", "-A", ".", cwd=self.lane_wt)
        if self.git("status", "--porcelain", cwd=self.lane_wt).stdout.strip():
            self.git("commit", "-qm", msg, cwd=self.lane_wt)
            self.git("push", "-q", self.remote, f"HEAD:refs/heads/{self.lane}", cwd=self.lane_wt)

    # ---- session: a clone at `repo`

    def open_jobs(self) -> list[str]:
        """Jobs with no claim, release or result ref."""
        lane = f"{self.remote}/{self.lane}"
        self.git("fetch", "-q", self.remote, f"+refs/heads/{self.lane}:refs/remotes/{lane}", cwd=self.repo)
        files = self.git("ls-tree", "--name-only", lane, f"{self.jobs}/", cwd=self.repo).stdout.split()
        taken = {self.parse(n)[1] for n in self.heads()}
        return sorted(j for j in (Path(f).stem for f in files if f.endswith(".json")) if j not in taken)

    def read_job(self, job: str) -> dict:
        return json.loads(self.git("show", f"{self.remote}/{self.lane}:{self.jobs}/{job}.json", cwd=self.repo).stdout)

    def commit_tree(self, files: Mapping[str, str], parent: str, msg: str) -> str:
        blobs = {n: self.git("hash-object", "-w", "--stdin", cwd=self.repo, input=t).stdout.strip()
                 for n, t in files.items()}
        tree = self.git("mktree", "-z", cwd=self.repo, input="".join(f"100644 blob {b}\t{n}\0" for n, b in
                                                                       blobs.items())).stdout.strip()
        return self.git("commit-tree", tree, "-p", parent, "-m", msg, cwd=self.repo).stdout.strip()

    def claim(self, job: str, who: str) -> str:
        """A new commit, never forced: one taker wins; "" when taken."""
        c = self.commit_tree({"CLAIM": f"{job} {who}\n"}, f"{self.remote}/{self.lane}",
                             f"claim {job} {who} {time.time_ns()}")
        ok = self.git("push", "-q", self.remote, f"{c}:{self.ref(f'claim-{job}')}", cwd=self.repo, check=False)
        return c if ok.returncode == 0 else ""

    def release(self, job: str, reason: str, parent: str) -> bool:
        """As the kit's release.sh."""
        return self.push(self.commit_tree({"REASON": f"{reason}\n"}, parent, f"release {job}"), f"release-{job}")

    def push_result(self, job: str, sha: str) -> bool:
        return self.push(sha, job)


# ---- sessions

def starter(host: host_seam.Host) -> tuple[str, ...]:
    """The one way a cloud host's sessions start (argv)."""
    cmd = host.conf.get("starter")
    if host.kind is not host_seam.HostKind.CLOUD or not isinstance(cmd, list) or not cmd or \
            not all(isinstance(w, str) and w for w in cmd):
        raise host_seam.HostError(host_seam.HostRefusal.ENTRY, f"host {host.id}: a cloud host needs `starter`, a "
                                  f"non-empty list of words, not {cmd!r}", (host.id,))
    return tuple(cmd)


def start_session(host: host_seam.Host, cwd: Path, run: Callable = subprocess.run) -> subprocess.CompletedProcess:
    """The starter picks the account; never overage."""
    return run(list(starter(host)), cwd=str(cwd), capture_output=True, text=True)


@dataclass(frozen=True)
class Job:
    id: str
    command: tuple[str, ...]
    base: str
    timeout_s: float | None = None

    @classmethod
    def of(cls, job: str, data: object) -> Job:
        d = data if isinstance(data, dict) else {}
        cmd, base, t = d.get("command"), d.get("base"), d.get("timeout_s")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(w, str) for w in cmd):
            raise ValueError(f"job {job}: command must be a non-empty list of words, not {cmd!r}")
        if not isinstance(base, str) or not base:
            raise ValueError(f"job {job}: base must name a ref or sha, not {base!r}")
        if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0):
            raise ValueError(f"job {job}: timeout_s must be a positive number, not {t!r}")
        return cls(job, tuple(cmd), base, t)


class Outcome(str, Enum):
    RESULT = "result"
    RELEASED = "released"
    NO_ACCOUNT = "no_account"  # released; the session stops


@dataclass(frozen=True)
class Served:
    job: str
    outcome: Outcome
    code: int | None = None
    sha: str = ""
    why: str = ""


def run_job(t: RefTransport, job: Job) -> tuple[int | None, str]:
    """(None, why) when it could not run."""
    if t.git("fetch", "-q", t.remote, job.base, cwd=t.repo, check=False).returncode or \
            t.git("checkout", "-q", "-f", "--detach", "FETCH_HEAD", cwd=t.repo, check=False).returncode:
        return None, f"base {job.base} could not be fetched and checked out"
    try:
        p = subprocess.run(list(job.command), cwd=str(t.repo), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=job.timeout_s, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, f"command timed out after {job.timeout_s:g} s"
    except OSError as e:
        return None, f"command could not start: {e}"
    return p.returncode, p.stdout + p.stderr


def serve_one(t: RefTransport, who: str, no_account: re.Pattern) -> Served | None:
    for jid in t.open_jobs():
        claim = t.claim(jid, who)
        if not claim:
            continue
        try:
            code, out = run_job(t, Job.of(jid, t.read_job(jid)))
        except ValueError as e:
            code, out = None, str(e)
        if code is None or no_account.search(out):
            kind = Outcome.RELEASED if code is None else Outcome.NO_ACCOUNT
            why = out if code is None else f"the session's account hit its limit: {no_account.search(out)[0]}"
            t.release(jid, why, claim)
            return Served(jid, kind, code, "", why)
        t.git("add", "-A", cwd=t.repo)
        t.git("-c", "user.name=remote serve", "-c", "user.email=serve@remote.invalid", "commit", "-q", "--allow-empty",
              "-m", f"result {jid} {who}\n\n{EXIT_TRAILER}{code}", cwd=t.repo)
        sha = t.git("rev-parse", "HEAD", cwd=t.repo).stdout.strip()
        return Served(jid, Outcome.RESULT, code, sha if t.push_result(jid, sha) else "")
    return None


def serve(t: RefTransport, minutes: float, once: bool, no_account: re.Pattern, sleep_s: float = 20.0,
          trace: Path | None = None) -> int:
    who, ran, t_end = f"{socket.gethostname()}-{time.time_ns()}", 0, time.time() + minutes * 60
    while True:
        s = serve_one(t, who, no_account)
        if s:
            rec = {**s.__dict__, "row": s.job, "outcome": s.outcome.value}
            print(json.dumps(rec), flush=True)
            if trace:
                tracelog.emit(trace, tracelog.legacy("remote_serve", rec))
            ran += 1
            if s.outcome is Outcome.NO_ACCOUNT:
                return NO_ACCOUNT_EXIT
        if once:
            return 0 if s else NONE_OPEN
        if not s and time.time() >= t_end:
            print(f"IDLE ran={ran}", flush=True)
            return 0
        if not s:
            time.sleep(sleep_s)


def main(argv: list[str], no_account: re.Pattern) -> int:
    """`remote.py serve`; a failed --setup claims nothing."""
    ap = argparse.ArgumentParser(prog="remote.py serve")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--lane", default="harness-cloud")
    ap.add_argument("--prefix", default="cloud/")
    ap.add_argument("--jobs", default="assign")
    ap.add_argument("--setup", default="", help="the session's setup command, e.g. 'bash tools/cloud/setup.sh'")
    ap.add_argument("--minutes", type=float, default=9.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--trace", type=Path, help="a trace file (tracelog) each served job is recorded in")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    if a.setup and subprocess.run(shlex.split(a.setup), cwd=str(repo)).returncode:
        print(f"SETUP FAILED: {a.setup}; nothing claimed", file=sys.stderr)
        return 1
    t = RefTransport(repo, repo, prefix=a.prefix, lane=a.lane, jobs=a.jobs)
    return serve(t, a.minutes, a.once, no_account, trace=a.trace)
