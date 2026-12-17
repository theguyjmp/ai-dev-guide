"""plan_validate lines cached per git tree."""
from __future__ import annotations

import json, os, subprocess, tempfile, threading
from pathlib import Path

PLAN_CACHE = "plan-validate-base.json"


def tree_id(cwd) -> str | None:
    """The cache key: the tree id with uncommitted files; None if git fails.

    The scratch index lives in a private directory, never loose in the temp root: git writes `<index>.lock`
    and renames it, and a busy temp root (scanners, 25k stale files) refuses that rename ("unable to write
    new index file"), which made every key None and the cache a no-op.
    """
    with tempfile.TemporaryDirectory(prefix="pv-idx-") as d:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index")}
        run = lambda *a: subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8")
        if run("read-tree", "HEAD").returncode or run("add", "-A").returncode:
            return None
        r = run("write-tree")
        return r.stdout.strip() if r.returncode == 0 else None


_CACHE_LOCK = threading.Lock()


def cached_plan_lines(key: str | None, st, compute) -> list | None:
    """The lines cached for tree id `key` in `st`, else `compute()`."""
    p = Path(st) / PLAN_CACHE

    def load():
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except ValueError:
            return {}
    if key and key in (c := load()):
        return c[key]
    lines = compute()
    if lines is not None and key:
        with _CACHE_LOCK:
            cache = {k: v for k, v in list(load().items())[-7:]}
            cache[key] = lines
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(tmp, p)
    return lines
