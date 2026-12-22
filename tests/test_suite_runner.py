"""The suite's collection rule (conftest.py at the repo root): each test file runs as its own process; a file that
runs nothing as a script is a collection error, an exit 0 with no output is red, a failing file is red with its tail,
and state one file sets never reaches another (the order and load bug of the in-process suite).

  py -3 tests/test_suite_runner.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "test_ok.py": 'print("PASS ok")\nif __name__ == "__main__":\n    pass\n',
    "test_red.py": 'if __name__ == "__main__":\n    print("FAIL the red one")\n    raise SystemExit(1)\n',
    "test_silent.py": 'if __name__ == "__main__":\n    pass\n',
    "test_no_main.py": "import unittest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n",
    "test_sets_env.py": 'import os\nos.environ["SUITE_LEAK"] = "1"\nprint("set")\nif __name__ == "__main__":\n    pass\n',
    "test_sees_env.py": 'import os\nprint("leak" if "SUITE_LEAK" in os.environ else "clean")\n'
                        'if __name__ == "__main__":\n    raise SystemExit(1 if "SUITE_LEAK" in os.environ else 0)\n',
}


def run_suite(tmp: Path) -> str:
    """The toy suite's pytest output, run with the repo's conftest.py as a plugin."""
    for name, text in FILES.items():
        (tmp / "tests" / name).write_text(text, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    env.pop("SUITE_LEAK", None)
    p = subprocess.run([sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-rA",
                        "--continue-on-collection-errors", "--rootdir", str(tmp), str(tmp / "tests")], cwd=tmp, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    return p.stdout + p.stderr


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="suite-runner-") as d:
        tmp = Path(d)
        (tmp / "tests").mkdir()
        out = run_suite(tmp)
    want = {
        "PASSED tests/test_ok.py": "a file that runs and prints passes",
        "FAILED tests/test_red.py": "a file that exits non-zero fails",
        "FAIL the red one": "a failing file shows its tail",
        "FAILED tests/test_silent.py": "an exit 0 with no output is red (no verdict)",
        "ERROR tests/test_no_main.py": "a file that runs nothing as a script is a collection error",
        "PASSED tests/test_sees_env.py": "an env var one file sets never reaches another",
    }
    bad = [why for needle, why in want.items() if needle not in out]
    for why in want.values():
        print(("FAIL " if why in bad else "PASS ") + why)
    if bad:
        print(out[-3000:])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
