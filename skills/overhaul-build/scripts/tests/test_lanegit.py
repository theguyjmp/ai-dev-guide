"""lanegit.py, the lane's pure-git leaf (agent-tools plan section 3, AT4a): the one patch key, the rebase engine's typed
result, the pin refusal, the `[tools]` settings and the rebase CLI with its verb argv and trace.

  py -3 tests/test_lanegit.py
"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import lanegit as lg  # noqa: E402
import tracelog as tl  # noqa: E402
from testcheck import check, done  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="test-lanegit-"))
ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
SETTINGS = '{"permissions": {"allow": []}}\n'


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True,
                          check=True, env=ENV).stdout.strip()


def local(repo: Path) -> None:
    """The repo's own settings, whatever the machine's global git config holds."""
    for k, v in (("core.autocrlf", "false"), ("merge.conflictStyle", "merge"), ("rebase.backend", "merge")):
        git(repo, "config", k, v)


def put(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def commit(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def toml(receipts: Path | None, trunk: str | None = "main") -> str:
    out = "[tools]\n" + (f'trunk = "{trunk}"\n' if trunk else "")
    return out + (f'names = {{ kind = "receipts", path = "{receipts.as_posix()}" }}\n' if receipts else "")


def fixture(name: str, upstream_settings: str = SETTINGS, trunk: str | None = "main") -> tuple[Path, Path, Path]:
    """(up, lane, receipts): the lane changed lines 2 of a.txt and b.txt, upstream's push `push-7` changed the same
    lines (and .claude/settings.json to `upstream_settings`); the lane has fetched it."""
    up, lane, receipts = TMP / f"{name}-up", TMP / f"{name}-lane", TMP / f"{name}-receipts.jsonl"
    git(TMP, "init", "-q", "-b", "main", str(up))
    local(up)
    for f in ("a.txt", "b.txt"):
        put(up, f, "one\ntwo\nthree\n")
    put(up, "overhaul.toml", toml(receipts, trunk))
    put(up, ".claude/settings.json", SETTINGS)
    base = commit(up, "base")
    git(TMP, "clone", "-q", str(up), str(lane))
    local(lane)
    for f in ("a.txt", "b.txt"):
        put(lane, f, "one\nlane two\nthree\n")
    commit(lane, "lane edit")
    for f in ("a.txt", "b.txt"):
        put(up, f, "one\nupstream two\nthree\n")
    put(up, ".claude/settings.json", upstream_settings)
    sha = commit(up, "upstream edit")
    receipts.write_text(json.dumps({"id": "P1", "name": "push-7", "base": base, "sha": sha}) + "\n", encoding="utf-8")
    git(lane, "fetch", "-q", "origin")
    return up, lane, receipts


def cli(lane: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "lanegit.py"), *args], cwd=lane, capture_output=True,
                          text=True, env=ENV)


def test_patch_key() -> None:
    repo = TMP / "key"
    git(TMP, "init", "-q", "-b", "main", str(repo))
    put(repo, "src/a.py", "x = 1\n")
    put(repo, "spec/INDEX.md", "# index\n")
    base = commit(repo, "base")
    put(repo, "src/a.py", "x = 2\n")
    code = commit(repo, "code")
    put(repo, "spec/INDEX.md", "# index\nnew row\n")
    put(repo, "spec/index/a.md", "a\n")
    indexed = commit(repo, "index")
    key = lg.patch_key(base, code, repo)
    check("patch_key is a git patch-id", bool(key and tl.PATCH_ID.fullmatch(key)), key)
    check("patch_key ignores a spec/INDEX.md and spec/index/ change", lg.patch_key(base, indexed, repo) == key)
    raw = subprocess.run("git diff --no-renames --full-index " + f"{base} {indexed} | git patch-id --stable",
                         cwd=repo, shell=True, capture_output=True, text=True).stdout.split()[0]
    full = lg.patch_key(base, indexed, repo, exclude=())
    check("patch_key with no exclusion is integ's receipt id (--no-renames --full-index --stable)", full == raw)
    check("an INDEX change is in the unexcluded key", full != key)
    check("an empty change has no key", lg.patch_key(code, code, repo) is None)


def test_conflict_and_continue() -> None:
    up, lane, _ = fixture("two")
    lane_head = git(lane, "rev-parse", "HEAD")
    target = git(lane, "rev-parse", "origin/main")
    pin = git(up, "rev-parse", "HEAD")
    conf = lg.tools_conf(lane)
    check("[tools] trunk names the target", conf.target == "origin/main", conf)
    r = lg.rebase(lane, conf.target, pin, conf.names)
    check("a two-file conflict is the conflict outcome", r.outcome is lg.Outcome.CONFLICT, r)
    check("it returns both paths", [c.path for c in r.conflicts] == ["a.txt", "b.txt"], r.conflicts)
    up_commit = lg.Commit(target, "upstream edit", "push-7")
    check("each path names the upstream commit and its push name",
          all(c.upstream == (up_commit,) for c in r.conflicts), r.conflicts)
    check("each path names the commit being applied",
          all(c.applying == lg.Commit(lane_head, "lane edit") for c in r.conflicts), r.conflicts)
    check("each path's hunk is its marker lines", all(c.hunks == (lg.Hunk(2, 6),) for c in r.conflicts), r.conflicts)
    check("base before and after", (r.base_before, r.base_after) == (git(up, "rev-parse", "HEAD~1"), target), r)
    for f in ("a.txt", "b.txt"):
        put(lane, f, "one\nmerged two\nthree\n")
    p = cli(lane, "rebase", "--continue", "--json")
    out = json.loads(p.stdout.splitlines()[-1]) if p.stdout.strip() else {}
    check("--continue after a fix completes", p.returncode == 0 and out.get("outcome") == "clean", p.stdout, p.stderr)
    check("the lane sits on the target", git(lane, "rev-parse", "HEAD~1") == target)
    check("the fix is the lane's commit", (lane / "a.txt").read_text(encoding="utf-8") == "one\nmerged two\nthree\n")
    events = [e for e in tl.read(lane / ".overhaul" / "log.jsonl").events if e.step == "rebase"]
    check("the CLI traces a check step rebase with its outcome",
          [(e.kind, e.outcome) for e in events] == [(tl.Kind.CHECK, "clean")], events)


def test_cli_conflict_markers_and_abort() -> None:
    _, lane, _ = fixture("abort")
    head = git(lane, "rev-parse", "HEAD")
    p = cli(lane, "rebase")
    check("the CLI's conflict exits 1 with the verdict last", p.returncode == 1
          and p.stdout.splitlines()[-1].startswith("REBASE CONFLICT 2 files"), p.stdout, p.stderr)
    check("the CLI prints the push name", "push-7" in p.stdout, p.stdout)
    p = cli(lane, "rebase", "--continue")
    check("--continue with markers left stays a conflict", p.returncode == 1, p.stdout, p.stderr)
    p = cli(lane, "rebase", "--abort", "--json")
    check("--abort is the aborted outcome", p.returncode == 0 and '"aborted"' in p.stdout, p.stdout, p.stderr)
    check("--abort restores the lane", git(lane, "rev-parse", "HEAD") == head)
    events = [e for e in tl.read(lane / ".overhaul" / "log.jsonl").events if e.step == "rebase"]
    check("a conflict's trace inputs are its paths", events and events[0].inputs == ("a.txt", "b.txt"), events)
    p = cli(lane, "rebase", "--continue")
    check("--continue with no rebase in progress is refused", p.returncode == 2 and "REFUSED" in p.stdout, p.stdout)
    check("the refusal is traced with its rule", any(e.kind is tl.Kind.REFUSE and e.rule == "NOT_IN_PROGRESS"
          for e in tl.read(lane / ".overhaul" / "log.jsonl").events))


def test_pin_refusal() -> None:
    up, lane, _ = fixture("pin", upstream_settings='{"permissions": {"allow": ["Bash"]}}\n')
    head = git(lane, "rev-parse", "HEAD")
    pin = git(up, "rev-parse", "HEAD~1")
    try:
        lg.rebase(lane, "origin/main", pin, None)
        refused = None
    except lg.RebaseRefused as e:
        refused = e
    check("a target whose .claude/settings.json differs from the pin commit's refuses",
          refused is not None and refused.rule is lg.Refusal.PIN_DIFFERS, refused)
    check("the refusal starts no rebase", git(lane, "rev-parse", "HEAD") == head and not lg.in_progress(lane))


def test_settings() -> None:
    _, lane, _ = fixture("notrunk", trunk=None)
    p = cli(lane, "rebase")
    check("a missing [tools] trunk refuses with the plan's line",
          p.returncode == 2 and "NO TRUNK set [tools] trunk in overhaul.toml" in p.stdout, p.stdout, p.stderr)
    try:
        lg.register_names("receipts", lambda repo, conf: None)
        twice = False
    except ValueError:
        twice = True
    check("a second name source under a registered kind is refused", twice)


def test_verb_argv() -> None:
    me = str(SCRIPTS / "lanegit.py")
    check("the rebase verb's argv", lg.verb_argv(lg.Action.START) == [sys.executable, me, "rebase", "--json"])
    check("the continue verb's argv",
          lg.verb_argv(lg.Action.CONTINUE) == [sys.executable, me, "rebase", "--continue", "--json"])
    check("the abort verb's argv", lg.verb_argv(lg.Action.ABORT) == [sys.executable, me, "rebase", "--abort", "--json"])
    check("the git argv of a start", lg.rebase_argv(lg.Action.START, "origin/main")
          == ["git", "rebase", "--merge", "--no-autostash", "origin/main"])


if __name__ == "__main__":
    test_patch_key()
    test_conflict_and_continue()
    test_cli_conflict_markers_and_abort()
    test_pin_refusal()
    test_settings()
    test_verb_argv()
    done()
