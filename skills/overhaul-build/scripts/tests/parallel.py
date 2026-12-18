"""The script entry of the toy-repo suites: run one test module's tests in parallel, one test per process.

Each test_drive test that runs drive.py end to end spends its time waiting on child processes (workers, land, git and
the reference-transaction guard), not on this CPU, and every test owns its own temp repo (Toy.tmpdir), so they run
side by side. Run serially the file took 40-75 min under load (2026-12-17); one test per process also means a test
can never see another's module state. Named tests (`py tests/test_drive.py TestLock`) run in this process, as
unittest.main runs them. Processes at once: OVERHAUL_TEST_WORKERS, default a quarter of the CPUs (2..8): each drive run
starts up to six builders of its own.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKERS_ENV = "OVERHAUL_TEST_WORKERS"
SUMMARY = re.compile(r"^FAILED \((.*)\)\s*$", re.M)


def test_ids(module) -> list[str]:
    """Every test id of module, in definition order, as `<Class>.<test>`."""
    out: list[str] = []

    def walk(suite: unittest.TestSuite) -> None:
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                walk(item)
            else:
                out.append(item.id().split(".", 1)[1])
    walk(unittest.defaultTestLoader.loadTestsFromModule(module))
    return out


def workers() -> int:
    if (raw := os.environ.get(WORKERS_ENV, "").strip()).isdigit() and int(raw) > 0:
        return int(raw)
    return max(2, min(8, (os.cpu_count() or 8) // 4))


def outcome(rc: int, text: str) -> str:
    """ok, FAIL or ERROR from one child's unittest output; a child that died without a summary is an ERROR."""
    if rc == 0 and re.search(r"^OK\b", text, re.M):
        return "ok"
    m = SUMMARY.search(text)
    return "FAIL" if m and "failures=" in m.group(1) and "errors=" not in m.group(1) else "ERROR"


def run_one(name: str, test: str, cwd: Path) -> tuple[str, str, float, str]:
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-X", "faulthandler", "-m", "unittest", f"{name}.{test}"], cwd=cwd,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    text = p.stdout + p.stderr
    return test, outcome(p.returncode, text), time.monotonic() - start, text


def main(path: str) -> int:
    """Run the test module at path: its named tests in this process, else every test in parallel processes."""
    module = sys.modules["__main__"]
    if len(sys.argv) > 1:
        unittest.main(module=module)  # exits
    here, name = Path(path).resolve().parent, Path(path).stem
    tests, start = test_ids(module), time.monotonic()
    counts: dict[str, int] = {"ok": 0, "FAIL": 0, "ERROR": 0}
    reds: list[tuple[str, str, str]] = []
    with ThreadPoolExecutor(min(workers(), len(tests) or 1)) as pool:
        for test, verdict, secs, text in pool.map(lambda t: run_one(name, t, here), tests):
            counts[verdict] += 1
            print(f"{test} ... {verdict} ({secs:.1f}s)", flush=True)
            if verdict != "ok":
                reds.append((test, verdict, text))
    for test, verdict, text in reds:
        print(f"\n{'=' * 70}\n{verdict}: {test}\n{'-' * 70}\n{text.rstrip()}")
    print(f"\n{'-' * 70}\nRan {len(tests)} tests in {time.monotonic() - start:.3f}s\n")
    if reds:
        print(f"FAILED (failures={counts['FAIL']}, errors={counts['ERROR']})")
        return 1
    print("OK")
    return 0
