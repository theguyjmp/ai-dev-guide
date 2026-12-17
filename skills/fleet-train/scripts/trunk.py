"""Trunk refs of the landing cycle (CYCLE.md "What ships and what you build"): receipts, the CAS push, `verified`.

    py -3 trunk.py push --sha S --base B --log CHECK.log --name N [--rows R ...] [--kind lane]
    py -3 trunk.py verify --gate-cmd "<cmd; {sha} is replaced; exit 0 green, 1 red, other no verdict>"
    py -3 trunk.py status
    py -3 trunk.py unhold --why "<fix>"
    py -3 trunk.py wait-revert   waits out a revert; exit 3 when held
    py -3 trunk.py mirror        each remote of harness.toml [trunk] mirrors gets its refs (default: origin, all three)
Each push outcome, hold, revert, unhold and round is a trace event (tracelog.py, `--trace`); receipts.jsonl is state.
"""
from __future__ import annotations

import argparse, json, os, shlex, subprocess, sys, tempfile, time
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import Callable

from keepalive import alive

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the one bootstrap: skills' shared code
import tracelog  # noqa: E402  the one trace writer
from tracelog import Kind, TraceEvent  # noqa: E402

TRUNK, MAIN, VERIFIED = "integ", "main", "verified"
PUSHED, REFUSED, HELD, RECHECK, RACE = 0, 1, 3, 4, 5
PUSH_CODES = {PUSHED: "PUSHED", REFUSED: "REFUSED", HELD: "HELD", RECHECK: "RECHECK", RACE: "RACE"}
MAX_PUSHES = 32
REVERT_TRIES, REVERT_STALE = 5, 900  # swap attempts; seconds before a revert marker is dead
REVERT_POLL = float(os.environ.get("HARNESS_REVERT_POLL", "15"))  # seconds between looks at a revert
PUSH_KINDS = {PUSHED: Kind.LAND, REFUSED: Kind.REFUSE, HELD: Kind.HELD, RECHECK: Kind.DEFER, RACE: Kind.DEFER}
_TYPED = frozenset(f.name for f in fields(TraceEvent)) - {"kind", "name", "start", "extra"}


class Rule(StrEnum):
    """Why trunk refused, held or deferred: each event's `rule`, one name per decision in this module."""
    HOLD = "trunk.hold"
    REVERTING = "trunk.reverting"
    CHECK_LOG = "trunk.check_log"
    TRUNK_MOVED = "trunk.trunk_moved"
    NOT_LINEAR = "trunk.not_linear"
    PATCH_CHANGED = "trunk.patch_changed"
    LOST_SWAP = "trunk.lost_swap"
    MAIN_DIVERGED = "trunk.main_diverged"
    REVERT_FAILED = "trunk.revert_failed"
    REVERT_LOST = "trunk.revert_lost"
    UNHOLD = "trunk.unhold"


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


class Trunk:
    def __init__(self, repo: str | Path, state: str | Path, trace: str | Path | None = None):
        self.repo, self.state = Path(repo), Path(state)
        self.trace = Path(trace) if trace else self.state.parent / "events.jsonl"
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
        """The change base..sha's id: tracelog.diff_patch_id's (the one owner); "empty" for no change."""
        return tracelog.diff_patch_id(self.git("diff", "--binary", base, sha) + "\n", cwd=self.repo) or "empty"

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
        held = self.hold()
        (self.state / "hold.txt").unlink(missing_ok=True)
        self._event("unhold", Kind.OVERRULE, rule=Rule.UNHOLD, inputs=("hold.txt", f"why: {why}"), outcome=held or None)

    def _hold(self, why: str, rule: Rule, inputs: tuple, sha: str | None = None) -> None:  # hold.txt's one writer
        (self.state / "hold.txt").write_text(why + "\n", encoding="utf-8")
        self._event("hold", Kind.HELD, rule=rule, inputs=inputs, sha=sha, outcome=why)

    def _event(self, name: str, kind: Kind, start: float | None = None, **kw) -> TraceEvent:
        """One trace event: kw naming a TraceEvent field fills it, the rest is `extra`; a non-patch-id is dropped."""
        typed = {k: kw.pop(k) for k in list(kw) if k in _TYPED}
        if typed.get("patch_id") is not None and not tracelog.PATCH_ID.fullmatch(typed["patch_id"]):
            typed["patch_id"] = None
        if typed.get("rule") is not None:
            typed["rule"] = str(typed["rule"])
        ev = TraceEvent(kind, name=name, start=time.time() if start is None else start,
                        host=typed.pop("host", None) or tracelog.host_id(), extra=kw, **typed)
        tracelog.emit(self.trace, ev)
        return ev

    def follow_main(self) -> bool:
        """`main` fast-forwards to the trunk; a lost swap is lag, never a hold."""
        head, main = self.rev(TRUNK), self.rev(MAIN)
        if not head or head == main:
            return True
        if main and not self.ancestor(main, head):
            self._hold(f"main {main[:12]} is no ancestor of {TRUNK}", Rule.MAIN_DIVERGED, (f"{MAIN}@{main}",
                                                                                        f"{TRUNK}@{head}"), head)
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
        start = time.time()
        code, msg, rule, inputs, pid = self._push(sha, base, log, kind, name, rows, reverts, selection)
        if pid is None:
            pid = self.patch_id(base, sha) if self.rev(base) and self.rev(sha) else None
        self._event("push", PUSH_KINDS[code], start, end=time.time(), sha=sha, patch_id=pid, rule=rule, inputs=inputs,
                    outcome=PUSH_CODES[code])
        return code, msg

    def _push(self, sha: str, base: str, log: str, kind: str, name: str, rows: tuple, reverts: tuple,
              selection: str) -> tuple:
        if (why := self.hold()) and kind == "lane":
            return HELD, why, Rule.HOLD, ("hold.txt",), None
        if kind == "lane" and (busy := self.reverting()):
            return (HELD, f"a revert of {busy['specs']} is in progress: push again once it lands", Rule.REVERTING,
                    ("reverting.json",), None)
        lines = [l for l in log.splitlines() if l.strip()]
        head = lines[0].split() if lines else []
        if len(head) != 3 or head[0] != "CHECKED" or lines[-1].strip() != "GATES OK":
            return (REFUSED, "the check log must start `CHECKED <sha> <patch-id>` and end `GATES OK`", Rule.CHECK_LOG,
                    ("check log",), None)
        trunk = self.rev(TRUNK)
        if base != trunk:
            return (RACE, f"the trunk moved to {trunk[:12]}: rebase onto it and push again", Rule.TRUNK_MOVED,
                    (f"base@{base}", f"{TRUNK}@{trunk}"), None)
        if not self.ancestor(base, sha) or self.git("rev-list", "--merges", f"{base}..{sha}"):
            return (REFUSED, "not a linear descendant of the trunk (rebase; merge commits are refused)",
                    Rule.NOT_LINEAR, (f"{base}..{sha}",), None)
        pid = self.patch_id(base, sha)
        if head[1] != sha and head[2] != pid:
            return (RECHECK, "the patch changed since its checks ran: run the checks again", Rule.PATCH_CHANGED,
                    ("check log", f"{base}..{sha}"), pid)
        r = Receipt(f"{kind}@{sha[:12]}", base, sha, kind, name, tuple(rows), pid, selection, tuple(reverts),
                    time.time(), head[1] if head[1] != sha else "")
        self._record(r)  # before the swap: a trunk commit without a receipt is reverted as unrecorded
        if not self.cas(TRUNK, sha, base):
            return (RACE, "lost the swap: rebase onto the trunk and push again", Rule.LOST_SWAP,
                    (f"{TRUNK}@{base}",), pid)
        self.follow_main()
        return PUSHED, r.id, None, (), pid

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
            self._hold(f"revert of {specs} lost its swap {REVERT_TRIES} times", Rule.REVERT_LOST, tuple(specs))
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
                self._hold(f"revert of {specs} failed: {e}", Rule.REVERT_FAILED, tuple(specs), head)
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
        self._event("revert", Kind.REVERT, sha=new, patch_id=pid, inputs=tuple(specs), outcome=reason)
        return new

    def verify(self, gate: Callable[[str], bool | None], max_pushes: int = MAX_PUSHES) -> Round:
        """Reverts unrecorded commits first; then gates closed prefixes n, n/2 ... longest first: `verified` takes the
        longest green, a red single push is reverted. gate(sha): True, False or None (no verdict)."""
        if why := self.hold():
            self._event("verify", Kind.HELD, rule=Rule.HOLD, inputs=("hold.txt",), outcome=why)
            return Round(held=why)
        start = time.time()
        pushes, bad = self.pushes()
        out = Round([s for s, _ in pushes], unrecorded=bad)
        if bad:
            for s in bad:  # recorded as `unrecorded` so the chain stays whole; the revert undoes them
                self._record(Receipt(f"unrecorded@{s[:12]}", self.rev(f"{s}^"), s, "unrecorded", t=time.time()))
            self.revert(bad, "unrecorded push")
            return out
        n, sha = min(len(pushes), max_pushes), ""
        for size in sorted({max(1, n >> k) for k in range(n.bit_length())}, reverse=True):
            if not closed(pushes, size):
                continue
            sha, r = pushes[size - 1]
            verdict = gate(sha)
            if verdict is None:
                out.no_verdict.append(sha)
                break
            if verdict:
                out.verified = sha
                if self.move_verified(sha):
                    self._verified(pushes[:size], start, waiting=len(pushes))
                    return out
                break
            if size == 1 and r.kind == "lane":
                out.culprit = sha
                self.revert([f"{r.base}..{sha}"], "red at the verifier's full gate")
        if sha:
            outcome = "no verdict" if out.no_verdict else "not moved" if out.verified else "red"
            self._event("round", Kind.VERDICT, start, end=time.time(), sha=sha, outcome=outcome, waiting=len(pushes))
        return out


    def _verified(self, moved: list, start: float, waiting: int) -> None:
        """`verified` moved over the pushes `moved`: one verified event per row of each (one with no row for a push
        that names none), keyed by the push's sha and patch-id, stamped at the move (T5 counts a land at its
        verification). The push `verified` moved to carries the round, once: its start, end and pushes (T5's
        verifier round, the scaling alarm). A push with no patch-id (an empty change) has no key and no event."""
        end, last = time.time(), len(moved) - 1
        for i, (sha, r) in enumerate(moved):
            if not tracelog.PATCH_ID.fullmatch(r.patch_id):
                continue
            for j, row in enumerate(r.rows or (None,)):
                timed = i == last and j == 0
                more = dict(end=end, pushes=len(moved), waiting=waiting) if timed else {}
                self._event("verified", Kind.VERIFIED, start if timed else end, sha=sha, patch_id=r.patch_id, row=row,
                            **more)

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
    ap.add_argument("--trace", default=str(Path(os.environ.get("HARNESS_HOME", ".")) / "state" / "events.jsonl"))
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
    p = sp.add_parser("patch-id", help="the change base..sha's patch-id (push.sh's CHECKED line), 'empty' for none")
    p.add_argument("--base", required=True)
    p.add_argument("--sha", required=True)
    a = ap.parse_args(argv)
    t = Trunk(a.repo, a.state, a.trace)
    if a.cmd == "patch-id":
        print(t.patch_id(a.base, a.sha))
        return 0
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
