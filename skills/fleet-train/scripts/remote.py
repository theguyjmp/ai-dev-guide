"""Desktop builder loop, run on the laptop: claim a row here, build it on a second machine (ssh host HARNESS_REMOTE_HOST) with `claude -p`,
fetch the branch back, push it through push.sh (CYCLE.md's one push path).   py -3 remote.py --slot 100
"""
import argparse, json, subprocess, sys, time
from pathlib import Path

H = Path(__file__).parent
import os
from desk import ENV, HOST, ROOT  # the second machine's config has one owner
sys.path.append(str(H.parents[1] / "overhaul-build" / "scripts"))
import launch_seam as seam  # spawn_env (TG13p) and mcp_config (TG14s): the builder on worker2 names its launch row
REPO = os.environ.get("HARNESS_REPO", ".")
LOCAL_WT = os.environ.get("HARNESS_WT", str(Path(REPO).parent / "vh"))


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def hz(*a):
    return run(["py", "-3", str(H / "harness.py"), *a])


BRIEF = """You are a builder for the rebuild (Rust workspace) on the desktop PC. One row, end to end.
Row claim (JSON): {claim}
Your worktree is the current directory, already on branch {branch}. Run cargo here with CARGO_TARGET_DIR={target}.
Read the row's line in spec/FUNCTIONS.md, its acceptance tests and only the source you need. If previous_branch is set,
`git merge --no-edit origin/{branch_prev}` is NOT available; ignore it. old_harness_reason and recent_rejects say why
earlier attempts failed - fix exactly that. You OWN the row: if a dependency capability is missing, a stub is in the way or
a file is outside the row's list, implement what is needed in the module where it belongs, minimal and clean, clippy -D warnings clean.
Done = each test in "tests" passes: `cargo test -q --test <stem> -- --exact <name>` (s*.rs tests: add --release if debug is
slow), then `cargo clippy -q -p <crate> --all-targets -- -D warnings` for each crate you touched. Never run the whole suite.
Never edit the status column of spec/FUNCTIONS.md or other rows' tests. About 90 tool calls max; if stuck, commit what compiles.
Finish with `git add -A && git commit -m "<row>: <what>"`. Your last line of output must be exactly DONE or BLOCKED: <reason>."""


LAUNCH = "ft-remote"  # this loop's row in worker.LAUNCHES (fence off; codesearch by argv in the ssh command)
CMD_UNSAFE = set('"%^&|<>\r\n')  # cmd.exe would end or expand a quoted `set` at any of these


class UnsafeValue(ValueError):
    """A launch variable holds a character cmd.exe would act on: refused, never written into the ssh command."""


def claude_line(slot: int, wt: str, tgt: str, mcp: str) -> str:
    """The cmd.exe line run over ssh: the second machine's env, the launch row's variables, then `claude -p` in the
    slot's worktree with the codesearch config file mcp (a file: JSON in an ssh command line would need quoting)."""
    sets = []
    for k, v in seam.spawn_env(LAUNCH, seam.Role.BUILD).items():
        if CMD_UNSAFE & set(k + v):
            raise UnsafeValue(f"{k}: {v[:80]!r}")
        sets.append(f'set "{k}={v}"&& ')
    return (f"{ENV}&& set CARGO_TARGET_DIR={tgt}&& {''.join(sets)}cd /d {wt} && type ..\\brief-{slot}.txt"
            f" | claude -p --dangerously-skip-permissions --mcp-config {mcp} --max-turns 120")


def write_mcp(path: Path, wt: str) -> Path:
    """Write the codesearch config for the slot's worktree on the second machine (its repo at HEAD, fetch off)."""
    path.write_text(json.dumps(seam.mcp_config([seam.Repo(seam.PRODUCT_REPO, f"{wt}\\.git", "HEAD", False)])),
                    encoding="utf-8")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--max", type=int, default=40)
    a = ap.parse_args()
    wt, tgt = f"{ROOT}\\vh\\s{a.slot}", f"{ROOT}\\vh\\target-{a.slot}"
    line = claude_line(a.slot, wt, tgt, f"..\\mcp-{a.slot}.json")  # UnsafeValue stops the loop before any claim
    for _ in range(a.max):
        out = hz("claim", "--slot", str(a.slot), "--wait", "540")
        try:
            c = json.loads(out.stdout)
        except ValueError:
            print(f"s{a.slot} claim error: {out.stderr[-300:]}", flush=True)
            time.sleep(60)
            continue
        if not c.get("row"):
            continue
        row, br = c["row"], c["branch"]
        run(["git", "-C", REPO, "push", "-q", "-f", "desk", f"main:refs/heads/main", f"main:refs/heads/{br}"])
        setup = (f"cd /d {ROOT}\\repo.git && (if not exist {wt}\\.git git worktree add -q -f {wt} {br})"
                 f" & cd /d {wt} && git checkout -q -f -B {br} {br} 2>nul & git -C {wt} reset -q --hard {br} & git -C {wt} clean -qfd")
        run(["ssh", HOST, setup])
        Path(H / "state" / f"remote-{a.slot}.brief").write_text(
            BRIEF.format(claim=json.dumps(c), branch=br, target=tgt, branch_prev=br), encoding="utf-8")
        run(["scp", "-q", str(H / "state" / f"remote-{a.slot}.brief"), f"{HOST}:{wt}\\..\\brief-{a.slot}.txt"])
        mcp = write_mcp(H / "state" / f"remote-{a.slot}.mcp.json", wt)
        run(["scp", "-q", str(mcp), f"{HOST}:{wt}\\..\\mcp-{a.slot}.json"])
        t0 = time.time()
        r = run(["ssh", "-o", "ServerAliveInterval=30", HOST, line],
                timeout=3 * 3600)
        tail = (r.stdout or "").strip().splitlines()[-1:] or [""]
        f = run(["git", "-C", REPO, "fetch", "-q", "desk", f"+refs/heads/{br}:refs/remotes/desk/{br}"])
        lw = f"{LOCAL_WT}/s{a.slot}"
        run(["git", "-C", lw, "reset", "-q", "--hard", f"desk/{br}"])
        ahead = run(["git", "-C", REPO, "rev-list", "--count", f"main..desk/{br}"]).stdout.strip()
        if tail[0].startswith("DONE") and ahead not in ("", "0"):
            s = run(["bash", str(H / "push.sh"), str(a.slot), row, row], cwd=lw)
            print(f"s{a.slot} {row} pushed {round(time.time()-t0)}s {s.stdout.strip()[:80]} {s.stderr.strip()[:120]}", flush=True)
        else:
            hz("release", "--slot", str(a.slot), "--row", row, "--reason", f"desktop builder: {tail[0][:400]} {f.stderr[:200]}")
            print(f"s{a.slot} {row} released: {tail[0][:120]}", flush=True)


if __name__ == "__main__":
    main()
