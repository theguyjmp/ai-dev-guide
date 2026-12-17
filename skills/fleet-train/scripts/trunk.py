"""Trunk refs of the landing cycle (CYCLE.md "What ships and what you build"): receipts, the CAS push, `verified`.

    py -3 trunk.py push --sha S --base B --log CHECK.log --name N [--rows R ...] [--kind lane]
    py -3 trunk.py verify --gate-cmd "<cmd; {sha} is replaced; exit 0 green, 1 red, other no verdict>"
    py -3 trunk.py status
    py -3 trunk.py unhold --why "<fix>"
    py -3 trunk.py wait-revert   waits out a revert; exit 3 when held
    py -3 trunk.py mirror        each remote of harness.toml [trunk] mirrors gets its refs (default: origin, all three)
    py -3 trunk.py rebase        exit 1 on a conflict
    py -3 trunk.py patch-key --base B --sha S
"""
from __future__ import annotations

import argparse, json, os, shlex, subprocess, sys, tempfile, time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Protocol, Sequence

from keepalive import alive

TRUNK, MAIN, VERIFIED = "integ", "main", "verified"
PUSHED, REFUSED, HELD, RECHECK, RACE = 0, 1, 3, 4, 5
PUSH_CODES = {PUSHED: "PUSHED", REFUSED: "REFUSED", HELD: "HELD", RECHECK: "RECHECK", RACE: "RACE"}
MAX_PUSHES = 32
REVERT_TRIES, REVERT_STALE = 5, 900  # swap attempts; seconds before a revert marker is dead
REVERT_POLL = float(os.environ.get("HARNESS_REVERT_POLL", "15"))  # seconds between looks at a revert


@dataclass(frozen=True)
class Receipt:
    id: str
    base: str
    sha: str
    kind: str  # lane | revert | verifier
    name: str = ""
    rows: tuple = ()
    patch_id: str = ""
    selection: str = ""
    reverts: tuple = ()
    t: float = 0.0
    rebased_from: str = ""


@dataclass
class Round:
    pushes: list = field(default_factory=list)
    verified: str = ""  # the sha `verified` moved to, "" when it did not move
    culprit: str = ""  # the one push a red isolated (reverted)
    unrecorded: list = field(default_factory=list)  # trunk commits with no valid receipt (reverted first)
    no_verdict: list = field(default_factory=list)
    held: str = ""  # a hold stops the round: nothing gated, moved or reverted


class Conflicted(Protocol):
    @property
    def path(self) -> str: ...


class Rebased(Protocol):
    @property
    def outcome(self) -> str: ...

    @property
    def conflicts(self) -> Sequence[Conflicted]: ...


class LaneGit(Protocol):
    """AT4a's lanegit.py (None: no patch)."""

    def patch_key(self, base: str, sha: str, cwd: str | Path) -> str | None: ...

    def rebase(self, cwd: str | Path, target: str, pin: str | None, action: str = "start") -> Rebased: ...


@dataclass(frozen=True)
class _Rebased:
    outcome: str
    conflicts: tuple = ()


class _PreLaneGit:
    """SEAM(AT4a): deleted with _Rebased."""

    def patch_key(self, base: str, sha: str, cwd: str | Path) -> str | None:
        g = ["git", "-C", str(cwd)]
        diff = subprocess.run([*g, "diff", "--binary", base, sha], capture_output=True, text=True, check=True).stdout
        out = subprocess.run([*g, "patch-id", "--stable"], input=diff + "\n", capture_output=True, text=True,
                             check=True).stdout.split() if diff else []
        return out[0] if out else None

    def rebase(self, cwd: str | Path, target: str, pin: str | None, action: str = "start") -> _Rebased:
        args = ["--abort"] if action == "abort" else ["-q", target]
        r = subprocess.run(["git", "-C", str(cwd), "rebase", *args], capture_output=True, text=True)
        return _Rebased("aborted" if action == "abort" else "conflict" if r.returncode else "clean")


def engine() -> LaneGit:
    """Tags: lanegit, engine, seam, git, rebase, patch-key, trunk, push."""
    return _PreLaneGit()  # SEAM(AT4a): import lanegit; return lanegit


class Trunk:
    def __init__(self, repo: str | Path, state: str | Path, lane: LaneGit | None = None):
        self.repo, self.state = Path(repo), Path(state)
        self.lane = lane or engine()
        self.state.mkdir(parents=True, exist_ok=True)

    def git(self, *args: str, check: bool = True, input: str | None = None) -> str:
        r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, input=input)
        if check and r.returncode:
            raise RuntimeError(f"git {' '.join(args[:3])}: {r.stderr.strip()[-300:]}")
        return r.stdout.strip() if r.returncode == 0 else ""

    def rev(self, ref: str) -> str:
        return self.git("rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False)

    def ancestor(self, a: str, b: str) -> bool:
        return subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", a, b]).returncode == 0

    def cas(self, ref: str, new: str, old: str) -> bool:
        """Moves refs/heads/<ref> only while it holds `old`."""
        r = subprocess.run(["git", "-C", str(self.repo), "update-ref", f"refs/heads/{ref}", new, old or "0" * 40],
                           capture_output=True, text=True)
        return r.returncode == 0

    def patch_id(self, base: str, sha: str) -> str:
        """Tags: patch-id, patch-key, receipt, diff, fingerprint, freshness, lanegit, recheck."""
        return self.lane.patch_key(base, sha, self.repo) or "empty"

    def rebase(self) -> tuple:
        """(code, message); a conflict aborts. Tags: rebase, conflict, abort, trunk, worktree, lanegit, push, refuse."""
        r = self.lane.rebase(self.repo, TRUNK, None)  # unfenced: no pin
        if r.outcome == "clean":
            return PUSHED, f"rebased onto {TRUNK}"
        if r.outcome != "conflict":
            return REFUSED, f"rebase onto {TRUNK} {r.outcome}"
        self.lane.rebase(self.repo, TRUNK, None, "abort")
        paths = " ".join(c.path for c in r.conflicts)
        return REFUSED, f"conflict with {TRUNK}{' in ' + paths if paths else ''}: rebase, resolve, push again"

    def receipts(self) -> dict:
        p = self.state / "receipts.jsonl"
        if not p.exists():
            return {}
        rs = (json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip())
        return {r["sha"]: Receipt(**{**r, "rows": tuple(r["rows"]), "reverts": tuple(r["reverts"])}) for r in rs}

    def _record(self, r: Receipt) -> None:
        with open(self.state / "receipts.jsonl", "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(asdict(r)) + "\n")

    def hold(self) -> str:
        p = self.state / "hold.txt"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""

    def mirror(self, plan: list) -> list:
        """Fast-forwards each remote's refs; returns the failures."""
        bad = []
        for remote, refs in plan:
            pairs = [(r.split(":", 1) + [""])[:2] for r in refs]  # "integ" or "integ:refs/trunk/integ" (no CI trigger)
            have = [f"refs/heads/{a}:{b or 'refs/heads/' + a}" for a, b in pairs if self.rev(a)]
            r = subprocess.run(["git", "-C", str(self.repo), "push", "-q", remote, *have], capture_output=True,
                               text=True, check=False)
            if r.returncode:
                bad.append(f"{remote}: {r.stderr.strip()[-200:]}")
        return bad

    def unhold(self, why: str) -> None:
        (self.state / "hold.txt").unlink(missing_ok=True)
        self._event("unhold", why=why)

    def _event(self, kind: str, **kw) -> None:
        with open(self.state / "trunk-events.jsonl", "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"event": kind, "t": time.time(), **kw}) + "\n")

    def follow_main(self) -> bool:
        """`main` fast-forwards to the trunk; a lost swap is lag, never a hold."""
        head, main = self.rev(TRUNK), self.rev(MAIN)
        if not head or head == main:
            return True
        if main and not self.ancestor(main, head):
            (self.state / "hold.txt").write_text(f"main {main[:12]} is no ancestor of {TRUNK}\n", encoding="utf-8")
            return False
        return self.cas(MAIN, head, main)

    def reverting(self) -> dict:
        """The revert in progress ({specs, t, pid}); {} when none, stale or its writer is gone."""
        try:
            busy = json.loads((self.state / "reverting.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        gone = busy.get("pid") and alive(busy["pid"]) is False
        return {} if gone or time.time() - busy.get("t", 0) >= REVERT_STALE else busy

    def wait_revert(self, poll: float = REVERT_POLL, sleep=time.sleep) -> bool:
        """Waits out a revert; True once pushes may go on, False when held."""
        while self.reverting() and not self.hold():
            sleep(poll)
        return not self.hold()

    def push(self, sha: str, base: str, log: str, kind: str = "lane", name: str = "", rows: tuple = (),
             reverts: tuple = (), selection: str = "") -> tuple:
        """(code, message). The log's first line is `CHECKED <sha> <patch-id>` and its last `GATES OK`."""
        if (why := self.hold()) and kind == "lane":
            return HELD, why
        if kind == "lane" and (busy := self.reverting()):
            return HELD, f"a revert of {busy['specs']} is in progress: push again once it lands"
        lines = [l for l in log.splitlines() if l.strip()]
        head = lines[0].split() if lines else []
        if len(head) != 3 or head[0] != "CHECKED" or lines[-1].strip() != "GATES OK":
            return REFUSED, "the check log must start `CHECKED <sha> <patch-id>` and end `GATES OK`"
        trunk = self.rev(TRUNK)
        if base != trunk:
            return RACE, f"the trunk moved to {trunk[:12]}: rebase onto it and push again"
        if not self.ancestor(base, sha) or self.git("rev-list", "--merges", f"{base}..{sha}"):
            return REFUSED, "not a linear descendant of the trunk (rebase; merge commits are refused)"
        pid = self.patch_id(base, sha)
        if head[1] != sha and head[2] != pid:
            return RECHECK, "the patch changed since its checks ran: run the checks again"
        r = Receipt(f"{kind}@{sha[:12]}", base, sha, kind, name, tuple(rows), pid, selection, tuple(reverts),
                    time.time(), head[1] if head[1] != sha else "")
        self._record(r)  # before the swap: a trunk commit without a receipt is reverted as unrecorded
        if not self.cas(TRUNK, sha, base):
            return RACE, "lost the swap: rebase onto the trunk and push again"
        self.follow_main()
        self._event("push", id=r.id, sha=sha)
        return PUSHED, r.id

    def pushes(self) -> tuple:
        """([(sha, Receipt)] after `verified`, [unrecorded shas])."""
        v, head = self.rev(VERIFIED), self.rev(TRUNK)
        shas = self.git("rev-list", "--first-parent", "--reverse", f"{v}..{head}" if v else head).split() if head else []
        recs, out, bad, pending = self.receipts(), [], [], []
        base = self.rev(f"{shas[0]}^") if shas else ""
        undone = {x.split("..")[-1] for s in shas if (r := recs.get(s)) and r.kind == "revert" for x in r.reverts}
        for s in shas:
            r = recs.get(s)
            if r is None:
                pending.append(s)
                continue
            if r.base == base and (r.kind != "lane" or self.patch_id(r.base, s) == r.patch_id) and (
                    r.kind != "unrecorded" or s in undone):
                out.append((s, r))
            else:
                bad += [*pending, s]
            pending, base = [], s
        return out, bad + pending

    def move_verified(self, sha: str) -> bool:
        old = self.rev(VERIFIED)
        if old and not self.ancestor(old, sha):
            return False
        return self.ancestor(sha, self.rev(TRUNK)) and self.cas(VERIFIED, sha, old)

    def revert(self, specs: list, reason: str) -> str:
        """One recorded revert of `specs` (shas or `base..tip`, oldest first); "" and a hold on failure. Lane pushes
        wait while it runs; a lost swap is tried again."""
        marker = self.state / "reverting.json"
        marker.write_text(json.dumps({"specs": specs, "t": time.time(), "pid": os.getpid()}), encoding="utf-8")
        try:
            for _ in range(REVERT_TRIES):
                if (new := self._revert_once(specs, reason)) is not None:
                    return new
            (self.state / "hold.txt").write_text(f"revert of {specs} lost its swap {REVERT_TRIES} times\n",
                                                 encoding="utf-8")
            return ""
        finally:
            marker.unlink(missing_ok=True)

    def _revert_once(self, specs: list, reason: str) -> str | None:
        """The revert's sha; "" (and a hold) when it cannot be made, None when the swap was lost."""
        head, who = self.rev(TRUNK), ("-c", "user.name=verifier", "-c", "user.email=verifier@example.invalid")
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "wt"
            self.git("worktree", "add", "-q", "--detach", str(wt), head)
            try:
                w = Trunk(wt, self.state)
                w.git(*who, "revert", "--no-commit", *reversed(specs))
                w.git(*who, "commit", "-qm", f"revert {' '.join(x[-12:] for x in specs)}: {reason}")
                new = w.rev("HEAD")
            except RuntimeError as e:
                (self.state / "hold.txt").write_text(f"revert of {specs} failed: {e}\n", encoding="utf-8")
                return ""
            finally:
                self.git("worktree", "remove", "--force", str(wt), check=False)
        pid = self.patch_id(head, new)
        self._record(Receipt(f"revert@{new[:12]}", head, new, "revert", reason, (), pid, "", tuple(specs), time.time()))
        if not self.cas(TRUNK, new, head):
            return None
        self.follow_main()
        with open(self.state / "reverted.jsonl", "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"reverted": specs, "reason": reason, "revert_sha": new}) + "\n")
        return new

    def verify(self, gate: Callable[[str], bool | None], max_pushes: int = MAX_PUSHES) -> Round:
        """Reverts unrecorded commits first; then gates closed prefixes n, n/2 ... longest first: `verified` takes the
        longest green, a red single push is reverted. gate(sha): True, False or None (no verdict)."""
        if why := self.hold():
            return Round(held=why)
        pushes, bad = self.pushes()
        out = Round([s for s, _ in pushes], unrecorded=bad)
        if bad:
            for s in bad:  # recorded as `unrecorded` so the chain stays whole; the revert undoes them
                self._record(Receipt(f"unrecorded@{s[:12]}", self.rev(f"{s}^"), s, "unrecorded", t=time.time()))
            self.revert(bad, "unrecorded push")
            return out
        n = min(len(pushes), max_pushes)
        for size in sorted({max(1, n >> k) for k in range(n.bit_length())}, reverse=True):
            if not closed(pushes, size):
                continue
            sha, r = pushes[size - 1]
            verdict = gate(sha)
            if verdict is None:
                out.no_verdict.append(sha)
                return out
            if verdict:
                if self.move_verified(sha):
                    self._event("verified", sha=sha, pushes=size, waiting=len(pushes))  # beat_alarms.scaling reads it
                out.verified = sha
                return out
            if size == 1 and r.kind == "lane":
                out.culprit = sha
                self.revert([f"{r.base}..{sha}"], "red at the verifier's full gate")
        return out


def closed(pushes: list, size: int) -> bool:
    """False when a push in the first `size` is undone by a revert after them."""
    undone = {spec.split("..")[-1] for _, r in pushes[size:] if r.kind == "revert" for spec in r.reverts}
    return not undone & {s for s, _ in pushes[:size]}


def mirror_plan(home: Path) -> list:
    """[(remote, refs)] from harness.toml `[trunk] mirrors`."""
    p = Path(home) / "harness.toml"
    if p.exists():
        import tomllib
        ms = tomllib.loads(p.read_text(encoding="utf-8")).get("trunk", {}).get("mirrors")
        if ms is not None:
            return [(m["remote"], tuple(m["refs"])) for m in ms]
    return [("origin", (TRUNK, MAIN, VERIFIED))]


def run_gate(cmd: str) -> Callable[[str], bool | None]:
    def gate(sha: str) -> bool | None:
        rc = subprocess.run(cmd.replace("{sha}", shlex.quote(sha)), shell=True).returncode
        return {0: True, 1: False}.get(rc)
    return gate


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.environ.get("HARNESS_REPO", "."))
    ap.add_argument("--state", default=str(Path(os.environ.get("HARNESS_HOME", ".")) / "state" / "trunk"))
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("push")
    for a in ("--sha", "--base", "--log", "--name"):
        p.add_argument(a, required=True)
    p.add_argument("--rows", nargs="*", default=[])
    p.add_argument("--kind", default="lane")
    sp.add_parser("verify").add_argument("--gate-cmd", required=True)
    sp.add_parser("status")
    sp.add_parser("unhold").add_argument("--why", required=True)
    sp.add_parser("wait-revert")
    sp.add_parser("mirror")
    sp.add_parser("rebase")
    p = sp.add_parser("patch-key")
    for a in ("--base", "--sha"):
        p.add_argument(a, required=True)
    a = ap.parse_args(argv)
    t = Trunk(a.repo, a.state)
    if a.cmd == "patch-key":
        print(t.patch_id(a.base, a.sha))
        return 0
    if a.cmd == "rebase":
        code, msg = t.rebase()
        if code:
            print(f"{PUSH_CODES[code]} {msg}")
        return code
    if a.cmd == "mirror":
        bad = t.mirror(mirror_plan(Path(os.environ.get("HARNESS_HOME", "."))))
        print("\n".join(f"MIRROR LAG {b}" for b in bad) or "MIRRORED")
        return 1 if bad else 0
    if a.cmd == "wait-revert":
        return 0 if t.wait_revert() else HELD
    if a.cmd == "push":
        code, msg = t.push(a.sha, a.base, Path(a.log).read_text(encoding="utf-8"), a.kind, a.name, tuple(a.rows))
        print(f"{PUSH_CODES[code]} {msg}")
        return code
    if a.cmd == "verify":
        print(json.dumps(asdict(t.verify(run_gate(a.gate_cmd)))))
    elif a.cmd == "unhold":
        t.unhold(a.why)
    pushes, bad = t.pushes()
    print(f"{MAIN} {t.rev(MAIN)[:12]} {VERIFIED} {t.rev(VERIFIED)[:12]} | {len(pushes)} unverified, "
          f"{len(bad)} unrecorded | hold: {t.hold() or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
