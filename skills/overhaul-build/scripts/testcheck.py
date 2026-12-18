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
    """Whether the code is running under pytest collection or a test run.

    tags: pytest, detect, running under test, sys modules, predicate, collection, test runner, environment, mode, check
    """
    return "pytest" in sys.modules  # set from collection on, unlike PYTEST_CURRENT_TEST


def say(line: str) -> None:
    """Print a line the console's encoding cannot hold too: a verdict never dies in its own report.

    tags: print, console, encoding, backslashreplace, safe output, unicode, report line, stdout, never fail, write line @@
    """
    enc = sys.stdout.encoding or "utf-8"
    print(line.encode(enc, "backslashreplace").decode(enc))


def check(name: str, ok: object, *detail: object) -> bool:
    """PASS or FAIL name, the detail only on a failure; a failure is recorded, and raised under pytest.

    tags: assertion, pass fail, test check, record failure, raise under pytest, detail, report, name, verdict, script test, assert
    """
    why = " ".join(map(str, detail))
    say(("PASS " if ok else "FAIL ") + name + (": " + why if why and not ok else ""))
    if not ok:
        FAILS.append(name)
        if under_pytest():
            raise AssertionError(f"{name}: {why}")
    return bool(ok)


def done() -> None:
    """End a script run: the summary, then exit 1 on any failure. Under pytest each failure already raised.

    tags: finish, summary, exit code, failures, all pass, script run, sys exit, test report, end, pytest, verdict
    """
    if under_pytest():
        return
    say(f"{len(FAILS)} FAILED: {FAILS}" if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


def run_tests(scope: dict) -> None:
    """Run every test_* function of scope in file order, a crash being that test's failure, then done().

    tags: run tests, test functions, scope, file order, crash is failure, test_ prefix, discover, runner, done, exception, script @@
    """
    for name, fn in list(scope.items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, repr(e))
    done()
