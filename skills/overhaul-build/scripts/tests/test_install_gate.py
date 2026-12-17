"""install_gate.py (PB9a-w): the install that makes every lock a JSON record refuses while code from before PB9a-r
still runs (procs, by bare script name, started before the install stamp) or an old-format lock file remains.

  py -3 tests/test_install_gate.py
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drivelock as dl  # noqa: E402
import install_gate as ig  # noqa: E402

STAMP = 1_000_000.0  # the installed drivelock.py's mtime: when the skills folder was last installed


class InstallGate(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="install-gate-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.skills, self.harness = tmp / "skills", tmp / "harness"
        self.installed = self.skills / "overhaul-build" / "scripts" / "drivelock.py"
        self.installed.parent.mkdir(parents=True)
        self.put_installed("NOT_NOW = 3\n")  # PB9a-r's drivelock: no LOCK_FORMAT, it may still write old text
        (self.harness / "state").mkdir(parents=True)
        (self.harness / "landing_worker.py").write_text("", encoding="utf-8")
        (self.harness / "tests").mkdir()
        (self.harness / "tests" / "test_only.py").write_text("", encoding="utf-8")
        self.env = {"VH_HOME": str(self.harness), "VH_REPO": str(tmp / "repo")}
        self.host = ig.host(self.skills, self.env)
        self.table = []

    def put_installed(self, text: str) -> None:
        self.installed.write_text(text, encoding="utf-8")
        os.utime(self.installed, (STAMP, STAMP))

    def run_gate(self) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.object(dl, "process_table", lambda: [(pid, 1, cmd) for pid, cmd, _ in self.table]), \
                mock.patch.object(dl, "proc_start", lambda pid: next((s for p, _, s in self.table if p == pid), None)), \
                mock.patch.object(dl, "start_epoch", float), mock.patch.dict(os.environ, self.env, clear=True), \
                contextlib.redirect_stdout(out):
            return ig.main([str(self.skills)]), out.getvalue()

    def test_a_pre_stamp_landing_worker_by_bare_name_refuses(self):
        self.table = [(41, "py -3 -u landing_worker.py 1", str(STAMP - 60)),
                      (42, "py -3 -u landing_worker.py 2", str(STAMP + 60)),
                      (43, "py -3 test_only.py", str(STAMP - 60))]
        code, out = self.run_gate()
        self.assertEqual(code, dl.NOT_NOW)
        self.assertEqual(out.splitlines(), ["install waits: process: pid 41: py -3 -u landing_worker.py 1"])
        self.table = self.table[1:]  # only code started after the stamp runs
        self.assertEqual(self.run_gate(), (0, ""))

    def test_an_old_format_lock_refuses_in_each_lock_dir(self):
        dirs = {"harness": self.harness / "state", "fleet-train": self.skills / "fleet-train" / "scripts" / "state",
                "project": self.harness.parent / "repo" / ".overhaul"}
        self.assertEqual(set(self.host.lock_dirs), set(dirs.values()))
        for name, d in dirs.items():
            d.mkdir(parents=True, exist_ok=True)
            lock = d / ("lock" if name == "project" else "state.lock")
            lock.write_text(f"{os.getpid()} 1", encoding="utf-8")
            code, out = self.run_gate()
            self.assertEqual((code, out.strip()), (dl.NOT_NOW, f"install waits: old lock: {lock.as_posix()}"), name)
            lock.write_text(json.dumps(dl.record("t")), encoding="utf-8")  # the JSON record is no block
            self.assertEqual(self.run_gate(), (0, ""), name)

    def test_once_the_json_writer_is_installed_nothing_blocks(self):
        self.table = [(41, "py -3 -u landing_worker.py 1", str(STAMP - 60))]
        (self.harness / "state" / "x.lock").write_text("123", encoding="utf-8")
        self.put_installed(f"LOCK_FORMAT = {dl.LOCK_FORMAT!r}\n")
        self.assertEqual(self.run_gate(), (0, ""))
        self.installed.unlink()  # a first install: nothing old here
        self.assertEqual(self.run_gate(), (0, ""))

    def test_procs_looks_for_every_script_of_the_skills_and_the_harness(self):
        names = ig.script_names([self.skills, self.harness])
        self.assertEqual(names, {"drivelock.py", "landing_worker.py"})


if __name__ == "__main__":
    unittest.main()
