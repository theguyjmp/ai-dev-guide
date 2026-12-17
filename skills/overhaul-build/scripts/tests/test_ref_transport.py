"""PB17b: the cloud host kind's ref transport (ref_transport.py) and `remote.py serve`. A bare repo stands in for the
shared remote, a hub clone writes the job files, a session clone serves them; no harness file is involved."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests  # noqa: E402,F401  tests/__init__.py drops an inherited GIT_DIR & co
import host_seam  # noqa: E402
import ref_transport as rt  # noqa: E402
import remote  # noqa: E402
import tracelog  # noqa: E402

REMOTE_PY = Path(remote.__file__).resolve()


def git(cwd, *a) -> str:
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, check=True).stdout.strip()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin, self.hub, self.sess = root / "origin.git", root / "hub", root / "sess"
        git(root, "init", "-q", "--bare", str(self.origin))
        git(root, "init", "-q", "-b", "main", str(self.hub))
        for k, v in (("user.email", "t@t.invalid"), ("user.name", "t")):
            git(self.hub, "config", k, v)
        (self.hub / "a.txt").write_text("base\n", encoding="utf-8")
        git(self.hub, "add", "-A")
        git(self.hub, "commit", "-q", "-m", "base")
        git(self.hub, "remote", "add", "origin", str(self.origin))
        git(self.hub, "push", "-q", "origin", "main")
        self.t = rt.RefTransport(self.hub, root / "lane")
        self.t.sync_lane("jobs\n")
        git(self.t.lane_wt, "config", "user.email", "t@t.invalid")
        git(self.t.lane_wt, "config", "user.name", "t")
        git(root, "clone", "-q", str(self.origin), str(self.sess))
        self.s = rt.RefTransport(self.sess, self.sess)

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, job, **data):
        self.t.write_job(job, {"base": "main", **data})
        self.t.publish(f"job {job}")

    def serve(self, *extra):
        return subprocess.run([sys.executable, str(REMOTE_PY), "serve", "--repo", str(self.sess), "--once", *extra],
                              capture_output=True, text=True)


class TransportTest(Fixture):
    def test_job_file_claim_release_and_parse(self):
        self.post("J1", command=["true"])
        self.assertEqual(self.s.open_jobs(), ["J1"])
        claim = self.s.claim("J1", "s1")
        self.assertTrue(claim)
        self.assertEqual(self.s.claim("J1", "s2"), "", "one taker wins: a claim is never forced")
        self.assertEqual(self.s.open_jobs(), [])
        self.assertTrue(self.s.release("J1", "toolchain missing", claim))
        hd = self.t.heads()
        self.t.fetch()
        self.assertEqual({self.t.parse(n) for n in hd}, {(rt.RefKind.CLAIM, "J1"), (rt.RefKind.RELEASE, "J1")})
        self.assertEqual(self.t.reason(hd["release-J1"]), "toolchain missing")
        self.assertEqual(self.t.parse("prev-J1"), (rt.RefKind.OTHER, "prev-J1"))
        self.assertEqual(self.t.parse("J2"), (rt.RefKind.RESULT, "J2"))
        self.t.delete(["claim-J1", "release-J1"])
        self.assertEqual(self.t.heads(), {})
        self.assertEqual(self.t.job_ids(), ["J1"])
        self.t.drop_job("J1")
        self.assertEqual(self.t.job_ids(), [])

    def test_silent_claim_expiry(self):
        self.assertTrue(rt.silent(100.0, 100.0 + 7201, 7200))
        self.assertFalse(rt.silent(100.0, 100.0 + 7200, 7200))
        self.assertFalse(rt.silent(None, 10 ** 9, 7200), "a claim never seen is not expired")

    def test_fetch_result_of_no_job_is_empty(self):
        self.assertEqual(self.t.fetch_result("J9", "fn/J9"), "")


class ServeTest(Fixture):
    def test_serve_runs_a_job_end_to_end_and_the_hub_fetches_its_result(self):
        cmd = [sys.executable, "-c", "open('report.json', 'w').write('{\"fails\": []}')"]
        self.post("G1", command=cmd)
        p = self.serve()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        sha = self.t.fetch_result("G1", "fn/G1")
        self.assertTrue(sha)
        self.assertEqual(self.t.exit_code(sha), 0)
        self.assertEqual(json.loads(git(self.hub, "show", f"{sha}:report.json")), {"fails": []})
        self.assertIn("claim-G1", self.t.heads())
        self.assertEqual(self.serve().returncode, rt.NONE_OPEN, "a served job is not served again")

    def test_serve_records_each_job_in_its_trace(self):
        self.post("G6", command=[sys.executable, "-c", "raise SystemExit(2)"])
        trace = Path(self.tmp.name) / "log.jsonl"
        self.assertEqual(self.serve("--trace", str(trace)).returncode, 0)
        evs = tracelog.read(trace)
        self.assertEqual([(e.name, e.row, e.outcome, e.extra.get("code")) for e in evs],
                         [("remote_serve", "G6", "result", 2)])

    def test_a_failing_command_still_pushes_its_exit_code(self):
        self.post("G2", command=[sys.executable, "-c", "raise SystemExit(4)"])
        self.assertEqual(self.serve().returncode, 0)
        self.assertEqual(self.t.exit_code(self.t.fetch_result("G2", "fn/G2")), 4)

    def test_a_bad_job_is_released_with_its_reason(self):
        self.post("G3", command="make test")
        self.assertEqual(self.serve().returncode, 0)
        hd = self.t.heads()
        self.t.fetch()
        self.assertNotIn("G3", hd)
        self.assertIn("command must be a non-empty list of words", self.t.reason(hd["release-G3"]))

    def test_an_account_at_its_limit_releases_and_stops(self):
        self.post("G4", command=[sys.executable, "-c", "print('You have hit your usage limit')"])
        self.assertEqual(self.serve().returncode, rt.NO_ACCOUNT_EXIT)
        self.t.fetch()
        self.assertIn("account hit its limit", self.t.reason(self.t.heads()["release-G4"]))

    def test_a_failed_setup_claims_nothing(self):
        self.post("G5", command=["true"])
        p = self.serve("--setup", f"{sys.executable} -c 'raise SystemExit(1)'")
        self.assertEqual(p.returncode, 1)
        self.assertIn("SETUP FAILED", p.stderr)
        self.assertEqual(self.t.heads(), {})


class StarterTest(unittest.TestCase):
    def test_a_cloud_host_starts_through_its_configured_starter(self):
        host = host_seam.host_of({"name": "c1", "kind": "cloud", "starter": ["bash", "cloud/setup.sh"]})
        seen = []
        rt.start_session(host, Path("."), run=lambda cmd, **kw: seen.append(cmd))
        self.assertEqual(seen, [["bash", "cloud/setup.sh"]])

    def test_a_cloud_host_without_a_starter_is_refused(self):
        for entry in ({"name": "c2", "kind": "cloud"}, {"name": "c3", "kind": "cloud", "starter": "setup.sh"},
                      {"name": "s1", "host": "box", "starter": ["x"]}):
            with self.assertRaises(host_seam.HostError) as e:
                rt.starter(host_seam.host_of(entry))
            self.assertIs(e.exception.reason, host_seam.HostRefusal.ENTRY)


if __name__ == "__main__":
    unittest.main()
