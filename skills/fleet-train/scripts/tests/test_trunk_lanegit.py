"""AT4b (plan agent-tools.md AT4): trunk.py's patch id and push.sh's rebase step go through the one lanegit leaf.
The engine is faked here (AT4a's seam): trunk asks it for the patch key and the rebase, and keeps no git of its own
for either; push.sh holds no inline `git rebase` or `git patch-id`.

Usage: py -3 tests/test_trunk_lanegit.py"""
from __future__ import annotations

import re, subprocess, sys, tempfile
from dataclasses import dataclass
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import trunk as tk  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


@dataclass(frozen=True)
class FakeConflict:
    path: str


@dataclass(frozen=True)
class FakeResult:
    outcome: str
    conflicts: tuple = ()


class FakeLane:
    """Records every call; answers the key and rebase outcomes a case sets."""

    def __init__(self, key: str | None = "k" * 40, outcome: str = "clean", conflicts: tuple = ()):
        self.key, self.outcome, self.conflicts, self.calls = key, outcome, conflicts, []

    def patch_key(self, base: str, sha: str, cwd: str | Path) -> str | None:
        self.calls.append(("patch_key", base, sha, Path(cwd)))
        return self.key

    def rebase(self, cwd: str | Path, target: str, pin: str | None, action: str = "start") -> FakeResult:
        self.calls.append(("rebase", Path(cwd), target, pin, action))
        return FakeResult(self.outcome if action == "start" else "aborted", self.conflicts if action == "start" else ())


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


with tempfile.TemporaryDirectory() as d:
    repo, st = Path(d) / "repo", Path(d) / "state"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "integ")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "b")
    sha = git(repo, "rev-parse", "HEAD")

    lane = FakeLane()
    t = tk.Trunk(repo, st, lane)
    check("trunk.patch_id is the engine's patch_key of (base, sha) in the trunk's repo",
          t.patch_id(base, sha) == "k" * 40 and lane.calls == [("patch_key", base, sha, repo)], lane.calls)
    check("an empty patch (no key) keeps its receipt id `empty`", tk.Trunk(repo, st, FakeLane(None)).patch_id(base, base)
          == "empty")

    # the push compares the CHECKED line against the engine's key: the same key on a new sha keeps the checks
    other = Path(d) / "state2"
    code, msg = tk.Trunk(repo, other, FakeLane()).push(sha, base, f"CHECKED {'0' * 40} {'k' * 40}\nGATES OK\n")
    check("a push whose CHECKED key equals the engine's patch_key lands without a recheck", code == tk.PUSHED,
          (code, msg))
    git(repo, "update-ref", "refs/heads/integ", base)
    code, msg = tk.Trunk(repo, other, FakeLane("j" * 40)).push(sha, base, f"CHECKED {'0' * 40} {'k' * 40}\nGATES OK\n")
    check("a CHECKED key the engine no longer gives is RECHECK", code == tk.RECHECK, (code, msg))

    lane = FakeLane()
    code, msg = tk.Trunk(repo, st, lane).rebase()
    check("a clean rebase goes through the engine onto the trunk ref, with no pin (an unfenced writer)",
          code == tk.PUSHED and lane.calls == [("rebase", repo, tk.TRUNK, None, "start")], (code, msg, lane.calls))

    lane = FakeLane(outcome="conflict", conflicts=(FakeConflict("x.rs"), FakeConflict("y.rs")))
    code, msg = tk.Trunk(repo, st, lane).rebase()
    check("a two-file conflict is aborted through the engine and refused naming both paths",
          code == tk.REFUSED and "x.rs" in msg and "y.rs" in msg and "conflict with integ" in msg
          and [c[-1] for c in lane.calls] == ["start", "abort"], (code, msg, lane.calls))

    lane = FakeLane(outcome="refused")
    code, msg = tk.Trunk(repo, st, lane).rebase()
    check("any engine outcome but clean or conflict is refused, nothing aborted",
          code == tk.REFUSED and "refused" in msg and len(lane.calls) == 1, (code, msg, lane.calls))

    # the CLI: what push.sh calls; its key line is the one Trunk.patch_id gives
    r = subprocess.run([sys.executable, str(HOME / "trunk.py"), "--repo", str(repo), "--state", str(st), "patch-key",
                        "--base", base, "--sha", sha], capture_output=True, text=True)
    check("`trunk.py patch-key` prints Trunk.patch_id's key", r.returncode == 0
          and r.stdout.strip() == tk.Trunk(repo, st).patch_id(base, sha), (r.returncode, r.stdout, r.stderr[-300:]))

sh = (HOME / "push.sh").read_text(encoding="utf-8")
check("push.sh holds no inline `git rebase` or `git patch-id`: both go through trunk.py's engine calls",
      not re.search(r"\bgit (rebase|patch-id)\b", sh) and re.search(r'trunk\.py" --repo \. rebase\b', sh)
      and re.search(r'trunk\.py" --repo \. patch-key\b', sh), sh[-600:])

done()
