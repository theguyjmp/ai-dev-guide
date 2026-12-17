"""TG15e (function-tags.md 8a, 8d): fleet-train's `claude` spawns name their launch row through spawn_env and carry the
codesearch server by argv. batch_review's command and env; remote.py's ssh command. spawn_env and mcp_config are
faked through launch_seam (their owners, TG13p and TG14s, are its seams); the reviewer binary is stubbed.

  py -3 tests/test_spawn_rows.py
"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402
import launch_seam  # noqa: E402

SERVER = {"command": "py", "args": ["codesearch.py"]}
calls: dict[str, list] = {"env": [], "mcp": []}


def fake_spawn_env(launch, role):
    calls["env"].append((launch, role))
    return {"OVERHAUL_LAUNCH": launch, "OVERHAUL_ROLE": str(role)}


def fake_mcp_config(repos):
    calls["mcp"].append(list(repos))
    return {"mcpServers": {"codesearch": {**SERVER, "repos": [r.key for r in repos]}}}


launch_seam.spawn_env, launch_seam.mcp_config = fake_spawn_env, fake_mcp_config


def g(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def flag_value(cmd, name):
    return cmd[cmd.index(name) + 1] if name in cmd else None


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    repo = root / "repo"
    repo.mkdir()
    os.environ.update(HARNESS_HOME=str(root / "home"), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(repo),
                      HARNESS_STACK="node", OVERHAUL_LAUNCH="manager", OVERHAUL_ROLE="manager")
    (root / "home" / "state").mkdir(parents=True)
    g(repo, "init", "-q", "-b", "main")
    g(repo, "config", "user.email", "t@t")
    g(repo, "config", "user.name", "t")
    (repo / "lib").mkdir()
    (repo / "lib" / "a.js").write_text("export function one() { return 1; }\n", encoding="utf-8")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "base")
    g(repo, "checkout", "-qb", "row")
    (repo / "lib" / "b.js").write_text("export function two() { return 2; }\n", encoding="utf-8")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "row")
    sys.path.insert(0, str(HERE))
    import harness as h  # noqa: E402

    sent, real_sh = {}, h.sh

    def fake_sh(cmd, cwd=None, check=True, env=None, timeout=None, stdin=None):
        if cmd[0] != h.CLAUDE_BIN:
            return real_sh(cmd, cwd=cwd, check=check, env=env, timeout=timeout, stdin=stdin)
        sent.update(cmd=cmd, env=env)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": '{"duplicates": []}'}), "")

    h.sh, h.event = fake_sh, lambda *a, **k: None
    h.batch_review([], cwd=repo, base="main")
    cmd, env = sent.get("cmd") or [], sent.get("env") or {}
    check("batch_review's child names the review row, not the shell's manager row",
          env.get("OVERHAUL_LAUNCH") == "review" and env.get("OVERHAUL_ROLE") == "review"
          and calls["env"] == [("review", launch_seam.Role.REVIEW)], calls["env"], env.get("OVERHAUL_LAUNCH"))
    check("batch_review's child keeps the rest of the environment", env.get("HARNESS_STACK") == "node")
    cfg = json.loads(flag_value(cmd, "--mcp-config") or "{}")
    check("batch_review's command holds the codesearch server from mcp_config",
          cfg.get("mcpServers", {}).get("codesearch", {}).get("command") == "py", cmd)
    git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=repo, capture_output=True,
                             text=True).stdout.strip()
    served = calls["mcp"][-1] if calls["mcp"] else []
    check("batch_review serves its tree's repo at HEAD, fetch off",
          [(r.git_dir, r.ref, r.fetch) for r in served] == [(git_dir, "HEAD", False)], served)
    check("--mcp-config is followed by a flag, never read as the prompt",
          "--mcp-config" in cmd and cmd[cmd.index("--mcp-config") + 2].startswith("--"), cmd)

    import remote  # noqa: E402
    calls["env"].clear()
    line = remote.claude_line(3, "D:\\v\\vh\\s3", "D:\\v\\vh\\target-3", "..\\mcp-3.json")
    check("remote.py's ssh command sets both variables for the ft-remote row",
          'set "OVERHAUL_LAUNCH=ft-remote"&&' in line and 'set "OVERHAUL_ROLE=build"&&' in line
          and calls["env"] == [("ft-remote", launch_seam.Role.BUILD)], line)
    check("remote.py's ssh command holds the codesearch config file",
          "claude -p --dangerously-skip-permissions --mcp-config ..\\mcp-3.json --max-turns 120" in line, line)
    check("the variables are set before claude starts", line.index("OVERHAUL_LAUNCH") < line.index("claude -p"), line)
    cfg_path = remote.write_mcp(root / "mcp.json", "D:\\v\\vh\\s3")
    served = calls["mcp"][-1]
    check("remote.py's config is mcp_config of the slot's worktree at HEAD, fetch off",
          json.loads(cfg_path.read_text(encoding="utf-8"))["mcpServers"]["codesearch"]["command"] == "py"
          and [(r.git_dir, r.ref, r.fetch) for r in served] == [("D:\\v\\vh\\s3\\.git", "HEAD", False)], served)
    launch_seam.spawn_env = lambda launch, role: {"OVERHAUL_LAUNCH": 'x" & del /q *'}
    try:
        bad = remote.claude_line(4, "D:\\w", "D:\\t", "m.json")
    except remote.UnsafeValue as e:
        bad = f"refused: {e}"
    check("a variable value cmd.exe would break out of is refused, never written into the ssh command",
          bad.startswith("refused:"), bad)

done()
