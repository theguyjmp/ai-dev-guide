#!/usr/bin/env python3
"""testrun.py: the one test runner of an all-at-once run, with its hang watchdog.

  py -3 testrun.py [--stall 300] [--wall 3600] [--cwd DIR] -- <command ...>

Runs the command (a list, or one string run by the shell), streaming its output. Progress is new output or new CPU
time anywhere in its process tree (psutil when installed; without it, output only, which is stricter). A run with no
progress for `--stall` seconds, or past `--wall` seconds, has its whole tree killed by PID and is red: the last line is
`HUNG <reason>` and the exit code 124. A parent idle while a child works is progress, not a hang. The tail of the
output is printed so the hung test's name shows. Every other run exits with the command's own code.
Every test run of the small run (gates.py, the combine build, fix rounds) goes through `run()`; never a copy.
"""
import argparse
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

HUNG_CODE = 124
TAIL_LINES = 8

try:  # optional: process-tree CPU; without it only output counts as progress
    import psutil
except ImportError:  # pragma: no cover - depends on the machine
    psutil = None


@dataclass
class Result:
    """One finished run: its exit code, its output lines, and why it was killed ('' when it was not)."""
    code: int
    lines: list = field(default_factory=list)
    hung: str = ""


def tree_cpu(pid):
    """Total CPU seconds of a process and all its children (None without psutil or once it is gone).

    tags: cpu, process tree, children, psutil, progress, watchdog, seconds, usage
    """
    if psutil is None:
        return None
    try:
        root = psutil.Process(pid)
        procs = [root, *root.children(recursive=True)]
    except psutil.Error:
        return None
    total = 0.0
    for p in procs:
        try:
            t = p.cpu_times()
            total += t.user + t.system
        except psutil.Error:
            continue
    return total


def kill_tree(pid):
    """Kill a process and every child by PID, never by name.

    tags: kill, process tree, pid, children, taskkill, terminate, hung, cleanup
    """
    if psutil is not None:
        try:
            root = psutil.Process(pid)
            procs = [*root.children(recursive=True), root]
        except psutil.Error:
            procs = []
        for p in procs:
            try:
                p.kill()
            except psutil.Error:
                continue
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(pid, 9)
        except OSError:
            pass


def _reader(stream, lines, seen, echo):
    for line in iter(stream.readline, ""):
        lines.append(line.rstrip("\n"))
        seen[0] = time.monotonic()
        if echo:
            sys.stdout.write(line)
            sys.stdout.flush()
    stream.close()


def _start(cmd, cwd):
    kw = {"start_new_session": True} if os.name != "nt" else {}
    return subprocess.Popen(cmd, cwd=cwd, shell=isinstance(cmd, str), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **kw)


def _why_stop(proc, start, seen, cpu, stall, wall):
    """The hang reason for a still-running process, or '' while it makes progress (updates seen/cpu in place)."""
    now = time.monotonic()
    used = tree_cpu(proc.pid)
    if used is not None and cpu[0] is not None and used > cpu[0] + 0.05:
        seen[0] = now
    if used is not None:
        cpu[0] = used
    if now - start > wall:
        return f"past the wall cap of {wall:g} s"
    if now - seen[0] > stall:
        return f"no output and no CPU over its process tree for {stall:g} s"
    return ""


def run(cmd, cwd=None, stall=300.0, wall=3600.0, tick=1.0, echo=False):
    """Run `cmd` under the hang watchdog; a Result with the exit code (HUNG_CODE when killed) and output lines.

    tags: test runner, watchdog, hang, stall, wall cap, kill, process tree, pid, subprocess, output, hung
    """
    proc = _start(cmd, cwd)
    lines, start = [], time.monotonic()
    seen, cpu = [start], [tree_cpu(proc.pid)]
    reader = threading.Thread(target=_reader, args=(proc.stdout, lines, seen, echo), daemon=True)
    reader.start()
    hung = ""
    while proc.poll() is None:
        time.sleep(tick)
        hung = _why_stop(proc, start, seen, cpu, stall, wall)
        if hung:
            kill_tree(proc.pid)
            break
    proc.wait()
    reader.join(timeout=5)
    return Result(HUNG_CODE if hung else proc.returncode, lines, hung)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--stall", type=float, default=300.0)
    ap.add_argument("--wall", type=float, default=3600.0)
    ap.add_argument("--cwd")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not cmd:
        ap.error("no command")
    res = run(cmd, cwd=a.cwd, stall=a.stall, wall=a.wall, echo=True)
    if res.hung:
        print("\n".join(res.lines[-TAIL_LINES:]))
        print(f"HUNG {res.hung}")
    return res.code


if __name__ == "__main__":
    sys.exit(main())
