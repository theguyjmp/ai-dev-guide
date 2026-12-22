"""testrun.py: a finished run keeps its code; a silent idle run is killed by PID as HUNG; a busy silent run is not.

  py -3 tests/test_testrun.py
"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import testrun  # noqa: E402

PY = sys.executable


class TestRun(unittest.TestCase):
    def test_exit_code_and_output_kept(self):
        res = testrun.run([PY, "-c", "print('hi'); raise SystemExit(3)"], stall=30, tick=0.1)
        self.assertEqual((res.code, res.hung, res.lines), (3, "", ["hi"]))

    def test_idle_silent_child_is_hung_and_killed(self):
        start = time.monotonic()
        res = testrun.run([PY, "-c", "import time; print('test_x', flush=True); time.sleep(60)"], stall=1.5,
                          tick=0.2)
        self.assertEqual(res.code, testrun.HUNG_CODE)
        self.assertIn("no output and no CPU", res.hung)
        self.assertEqual(res.lines, ["test_x"])  # the tail names the hung test
        self.assertLess(time.monotonic() - start, 20)

    @unittest.skipIf(testrun.psutil is None, "process-tree CPU needs psutil")
    def test_busy_silent_grandchild_is_progress(self):
        busy = "import time\nt=time.time()\nwhile time.time()-t<3: pass\n"
        parent = f"import subprocess,sys; subprocess.run([sys.executable,'-c',{busy!r}])"
        res = testrun.run([PY, "-c", parent], stall=1.5, tick=0.2)
        self.assertEqual((res.code, res.hung), (0, ""))

    def test_wall_cap(self):
        res = testrun.run([PY, "-c", "import time\nwhile True: print('x', flush=True); time.sleep(0.1)"], stall=30,
                          wall=1, tick=0.2)
        self.assertEqual(res.code, testrun.HUNG_CODE)
        self.assertIn("wall cap", res.hung)

    def test_cli_prints_hung_line(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = testrun.main(["--stall", "1", "--", PY, "-c", "import time; time.sleep(30)"])
        self.assertEqual(code, testrun.HUNG_CODE)
        self.assertTrue(out.getvalue().strip().splitlines()[-1].startswith("HUNG "))


if __name__ == "__main__":
    unittest.main()
