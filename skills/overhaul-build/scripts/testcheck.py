"""The one check helper of every skill's script-style tests: check() prints and records a verdict, done() ends a
script run (exit 1 on any failure), run_tests() runs a file's test_* functions. Under pytest a failed check raises
at once, so an import-time script fails its collection and a test function fails its test. Other skills reach it
beside them:

  sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
  from testcheck import check, done
"""
from __future__ import annotations

import sys

FAILS: list[str] = []


def under_pytest() -> bool:
    return "pytest" in sys.modules  # set from collection on, unlike PYTEST_CURRENT_TEST


def say(line: str) -> None:
    """Print a line the console's encoding cannot hold too: a verdict never dies in its own report."""
    enc = sys.stdout.encoding or "utf-8"
    print(line.encode(enc, "backslashreplace").decode(enc))


def check(name: str, ok: object, *detail: object) -> bool:
    """PASS or FAIL name, the detail only on a failure; a failure is recorded, and raised under pytest."""
    why = " ".join(map(str, detail))
    say(("PASS " if ok else "FAIL ") + name + (": " + why if why and not ok else ""))
    if not ok:
        FAILS.append(name)
        if under_pytest():
            raise AssertionError(f"{name}: {why}")
    return bool(ok)


def done() -> None:
    """End a script run: the summary, then exit 1 on any failure. Under pytest each failure already raised."""
    if under_pytest():
        return
    say(f"{len(FAILS)} FAILED: {FAILS}" if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


def run_tests(scope: dict) -> None:
    """Run every test_* function of scope in file order, a crash being that test's failure, then done()."""
    for name, fn in list(scope.items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, repr(e))
    done()
