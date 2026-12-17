"""The land suites' pytest_lite.py stand-in (tests/test_land.py PYTEST_LITE) as a runner with its own reporter,
registered through anchors.register_reporter, the seam a project's runner uses (N39), never a built-in REPORTERS
entry; output it does not print stays unreported (fail closed). Run as a script it is land.py's CLI with that
reporter registered, as the suites start land.py in a subprocess.
"""
import os
import re
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import anchors  # noqa: E402

LITE_LINE = re.compile(r"^(PASS|FAIL) (\S+?)(?::\s.*)?\r?$", re.M)  # Windows runs print \r\n


def lite_read(output: str) -> dict[str, anchors.IdFact]:
    """pytest_lite's `PASS <file>::<fn>` and `FAIL <file>::<fn>: <error>` lines, by id."""
    facts: dict[str, anchors.IdFact] = {}
    for status, node in LITE_LINE.findall(output):
        anchors.fold_fact(facts, node, anchors.IdFact.OK if status == "PASS" else anchors.IdFact.FAILED)
    return facts


LITE = anchors.Reporter("pytest-lite", re.compile(r"\bpytest_lite\.py\b"), lambda cmd: cmd, lite_read,
                        re.compile(r"^\d+ ran, \d+ failed\r?$", re.M), lambda item: item)
anchors.register_reporter(LITE)

if __name__ == "__main__":
    import land
    sys.exit(land.main())
