"""verdict.py's T(N) model, its row count check and host_seam.probe, on a synthetic replay: no project log, no live ssh.

The replay log holds the event shapes drive, land and router write today (build_start, build_end, review_pass,
review_fail, land_ok, routed class=...). Terms nothing emits yet (g, P, f, p, g_p) come from overhaul.toml [model].
Run from the scripts dir: py -3 -m unittest tests.test_wall_model
"""
import dataclasses
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from collections import namedtuple

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import host_seam  # noqa: E402
import verdict as vd  # noqa: E402

T0 = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
MODEL = {"g": 3.0, "P": 84.0, "f": 84.0, "p": 1, "g_p": 2.8}  # the scenario terms: overhaul.toml [model]
# 49 builds: median 2.4 and p90 5.7 min; reviews 0.4 and 0.6; 16 lands, fastest 1.8 and p90 2.8 min
BUILD_MIN = [2.4] * 25 + [3.0] * 19 + [5.7] * 5
REVIEW_MIN = [0.4] * 25 + [0.5] * 19 + [0.6] * 5
LAND_MIN = [1.8] + [2.0] * 13 + [2.8] * 2
ROUTED = {"review_quality": 9, "other": 12, "missing_dep": 2, "files_gap": 3, "oversized": 1, "contract_defect": 1}


def rows():
    """93 rows, 3 deferred: F1..F11 a dependency chain (depth 11), F12..F90 free, F91..F93 deferred."""
    out = [{"id": f"F{i}", "status": "planned", "deps": f"F{i - 1}" if 1 < i <= 11 else "-"} for i in range(1, 91)]
    return out + [{"id": f"F{i}", "status": "deferred", "deps": "-"} for i in range(91, 94)]


def replay():
    """The synthetic run: F1 is built 6 times (5 build reworks), the other 43 builds one row each."""
    evs, n = [], 0

    def ev(kind, fn, minutes=0.0, detail=""):
        nonlocal n
        n += 1
        return {"t": vd.iso(T0 + dt.timedelta(minutes=n)), "fn": fn, "event": kind, "detail": detail,
                "seconds": round(minutes * 60, 1)}
    fns = ["F1"] * 6 + [f"F{i}" for i in range(12, 55)]
    for fn, b, r in zip(fns, BUILD_MIN, REVIEW_MIN):
        evs += [ev("build_start", fn), ev("build_end", fn, b), ev("review_pass", fn, r)]
    for k, m in enumerate(LAND_MIN):
        evs.append(ev("land_ok", f"F{12 + k}", m))
    for cls, count in ROUTED.items():
        evs += [ev("routed", "F12", detail=f"class={cls} -> route: evidence")] * count
    return evs


# Section 4's table (parallel-build-hosts plan): clean low-high, measured-rate lower low-high, upper.
TABLE = [(vd.Hosts("laptop", 8, 0, 1), (81, 223), (94, 94), 437),
         (vd.Hosts("laptop + desktop", 10, 0, 2), (66, 128), (79, 84), 330),
         (vd.Hosts("+ 6 cloud", 10, 6, 2), (57, 119), (78, 84), 302),
         (vd.Hosts("+ 40 cloud", 10, 40, 2), (46, 108), (78, 84), 268),
         (vd.Hosts("90 Windows hosts", 90, 0, 90), (19, 20), (54, 60), 178)]
WHOLE_MINUTES = 1.0  # the table rounds to whole minutes, not always the same way (65.1 is shown 66, 268.6 as 268)


class Replay(unittest.TestCase):
    def setUp(self):
        self.terms = vd.measure(replay(), rows(), MODEL)

    def test_terms_from_the_log_are_section_4s(self):
        t = self.terms
        got = {k: (getattr(t, k).low, getattr(t, k).high) for k in ("b50", "b90", "r50", "r90", "t", "q_b", "q_p",
                                                                     "W_b", "a", "D", "R", "K")}
        self.assertEqual(got, {"b50": (2.4, 2.4), "b90": (5.7, 5.7), "r50": (0.4, 0.4), "r90": (0.6, 0.6),
                               "t": (1.8, 2.8), "q_b": (0.18, 0.18), "q_p": (0.24, 0.43), "W_b": (3, 5),
                               "a": (1.75, 3.06), "D": (11, 11), "R": (90, 90), "K": (90, 90)})
        self.assertAlmostEqual(t.tail(), 9.3)
        self.assertEqual((t.g.src, t.P.src, t.b50.src), (vd.Source.SCENARIO, vd.Source.SCENARIO, vd.Source.MEASURED))

    def test_the_replay_reproduces_the_table(self):
        plan_fix_tail = self.terms.p.low * self.terms.tail()
        for hosts, clean, lower, upper in TABLE:
            w = vd.wall(self.terms, hosts)
            with self.subTest(hosts.name):
                for got, want in zip((*w.clean, *w.lower), (*clean, *lower)):
                    self.assertLessEqual(abs(got - want), WHOLE_MINUTES, (w, clean, lower))
                # T(N)'s plan-fix term is p x (a_p + g_p + tail); the table's upper column took p x g_p only
                self.assertLessEqual(abs(w.upper - (upper + plan_fix_tail)), WHOLE_MINUTES, w)

    def test_a_held_chain_of_11_rows_costs_one_closure_gate_not_11(self):
        h = TABLE[1][0]
        flat = dataclasses.replace(self.terms, q_p=vd.Term.of(0), D=vd.Term.of(1))
        chain = dataclasses.replace(flat, D=vd.Term.of(11))
        self.assertEqual(vd.t_n(chain, h, vd.LOW), vd.t_n(flat, h, vd.LOW))  # depth alone adds no gate
        self.assertAlmostEqual(vd.t_k(chain, h, 90, 1.8), 1.8 + 8 * chain.r_t.low)  # one t(K) on 10 lanes

    def test_each_proof_time_rework_adds_a_tail_and_a_t(self):
        h, base = TABLE[1][0], dataclasses.replace(self.terms, q_p=vd.Term.of(0))
        one = dataclasses.replace(base, D=vd.Term.of(1), q_p=vd.Term.of(0.5))  # D x q_p / (1 - q_p) = 1 rework
        self.assertAlmostEqual(vd.t_n(one, h, vd.LOW) - vd.t_n(base, h, vd.LOW), base.tail() + base.t.low, places=6)

    def test_no_terms_without_builds_or_scenario(self):
        self.assertIsNone(vd.measure([], rows(), MODEL))
        self.assertIsNone(vd.measure(replay(), rows(), {k: v for k, v in MODEL.items() if k != "P"}))

    def test_as_many_own_failures_as_builds_gives_no_model_never_a_crash(self):
        evs = [e for e in replay() if e["event"] != "routed"]
        evs += [{"t": vd.iso(T0), "fn": "F1", "event": "routed", "detail": "class=other -> x"}] * len(BUILD_MIN)
        self.assertIsNone(vd.measure(evs, rows(), MODEL))
        doc = vd.judge(dict(project(["planned"]), every=rows()), {}, vd.now(), None, evs, [TABLE[0][0]])
        self.assertIsNone(doc["wall"])


Usage = namedtuple("Usage", "total used free")


class Probe(unittest.TestCase):
    def usage(self, free):
        def read(path):
            if path not in free:
                raise OSError(f"no drive {path}")
            return Usage(0, 0, free[path])
        return read

    def test_facts_from_fakes_lanes_by_disk_and_caps(self):
        work = os.path.abspath(SCRIPTS)
        drive = os.path.splitdrive(work)[0] + os.sep if os.name == "nt" else "/"
        facts = host_seam.probe("hostA", work=work, drives=["Q:/x"], caps={"cargo": lambda: 2}, lane_gb=7.5,
                             platform="win32", environ={}, usage=self.usage({drive: int(80e9)}))
        self.assertEqual((facts.host, facts.desktops, dict(facts.disks)), ("hostA", 1, {drive: int(80e9)}))
        self.assertEqual(facts.lanes, 2)  # 80 GB / 7.5 = 10 lanes by disk, the cargo cap leaves 2
        self.assertEqual(dataclasses.replace(facts, caps_left={}).lanes, 10)
        self.assertAlmostEqual(facts.free_gb(drive, 2 ** 30), 80e9 / 2 ** 30)

    def test_an_injected_reading_is_the_free_disk_and_an_explicit_reader_wins(self):
        env = {host_seam.FREE_GB_ENV: "12.5"}
        self.assertEqual(host_seam.free_bytes(SCRIPTS, environ=env), int(12.5e9))
        self.assertIsNone(host_seam.free_bytes(SCRIPTS, self.usage({}), env))
        facts = host_seam.probe("h", work=SCRIPTS, platform="win32", environ=env)
        self.assertEqual(list(facts.disks.values()), [int(12.5e9)])

    def test_linux_without_a_display_has_no_desktop(self):
        self.assertEqual(host_seam.desktops("linux", {}), 0)
        self.assertEqual(host_seam.desktops("linux", {"WAYLAND_DISPLAY": "w"}), 1)

    def test_an_unreadable_drive_is_left_out_and_gives_no_lanes(self):
        facts = host_seam.probe("h", work=SCRIPTS, platform="win32", environ={}, usage=self.usage({}))
        self.assertEqual((dict(facts.disks), facts.lanes), ({}, 0))
        self.assertIsNone(host_seam.free_bytes(SCRIPTS, self.usage({})))

    def test_the_probes_numbers_reach_the_table(self):
        drive = os.path.splitdrive(os.path.abspath(SCRIPTS))[0] + os.sep if os.name == "nt" else "/"
        facts = host_seam.probe("laptop", work=SCRIPTS, lane_gb=9, platform="win32", environ={},
                             usage=self.usage({drive: int(75e9)}))  # 75 GB at 9 GB a lane: 8 lanes, 1 desktop
        linux = dataclasses.replace(facts, host="cloudbox", platform="linux")  # gates no Windows test: no lanes
        hosts = vd.Hosts.of("laptop", [facts, linux], "windows")
        self.assertEqual((hosts.lanes, hosts.cloud, hosts.desktops), (8, 0, 1))
        terms = vd.measure(replay(), rows(), MODEL)
        self.assertEqual(vd.wall(terms, hosts), dataclasses.replace(vd.wall(terms, TABLE[0][0]), hosts=hosts))
        p = project(["planned"])
        p["every"] = rows()
        doc = vd.judge(p, {}, vd.now(), None, replay(), [hosts])
        self.assertIn("wall laptop 8/0/1 clean 81", doc["wall"]["text"])
        self.assertNotIn("wall", doc["line"])  # the verdict line is unchanged; T(N) is in verdict.json


def project(statuses, state_status=None, ids=None, model=MODEL):
    every = [{"id": f"F{i}", "status": (state_status or {}).get(f"F{i}", s), "deps": "-", "module": "m",
              "files": "", "blocked_on": None, "attempts": 0, "last_reason": "", "updated": None, "cycle": None}
             for i, s in enumerate(statuses, 1)]
    view = [f for f in every if f["status"] != "deferred"]
    return {"cfg": {"model": model}, "view": view, "every": every, "state": {}, "total": len(view),
            "proven": sum(f["status"] == "proven" for f in view), "fpath": "spec/FUNCTIONS.md",
            "count": vd.row_count(ids or [f["id"] for f in every], every)}


class RowCountCheck(unittest.TestCase):
    def test_every_id_in_one_bucket_is_ok(self):
        c = vd.row_count(["F1", "F2", "F3", "F4", "F5", "F6", "F7"],
                         [{"id": f"F{i}", "status": s} for i, s in enumerate(
                             ["planned", "held", "building", "review", "proven", "deferred", "needs-plan"], 1)])
        self.assertTrue(c.ok)
        self.assertEqual(c.text(), "claimable 1 held 1 built 2 proven 1 deferred 1 needs-plan 1")

    def test_a_dropped_row_fails_the_check(self):
        p = project(["planned", "proven", "planned"], state_status={"F3": "landed"})  # no bucket takes "landed"
        self.assertEqual(p["count"].dropped, ("F3",))
        doc = vd.judge(p, {}, vd.now(), None, [])
        self.assertEqual(doc["reds"][0]["kind"], "count")
        self.assertIn("dropped F3", doc["reds"][0]["what"])
        self.assertFalse(doc["row_count"]["ok"])

    def test_through_fntable_an_unknown_status_and_a_duplicated_id_are_named(self):
        d = tempfile.mkdtemp(prefix="rowcount-")
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "spec"))
        os.makedirs(os.path.join(d, ".overhaul"))
        head = "| id | phase | module | deps | entry | acceptance | status |\n|---|---|---|---|---|---|---|\n"
        body = "".join(f"| {i} | 1 | m | - | src/m.py:run | test_x | {s} |\n" for i, s in (
            ("F1", "planned"), ("F2", "proven"), ("F3", "deferred"), ("F4", "planned"), ("F4", "planned")))
        with open(os.path.join(d, "spec", "FUNCTIONS.md"), "w", encoding="utf-8") as f:
            f.write(head + body)
        with open(os.path.join(d, ".overhaul", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"functions": {"F1": {"status": "landed"}}}, f)  # a status no bucket takes
        count = vd.load_project(d)["count"]
        self.assertEqual((count.dropped, count.buckets[vd.Bucket.PROVEN], count.buckets[vd.Bucket.DEFERRED]),
                         (("F1", "F4"), ("F2",), ("F3",)))  # F4: fntable's DUP_ID rows are not counted

    def test_a_row_the_view_lost_and_an_extra_row_fail_it(self):
        c = vd.row_count(["F1", "F2"], [{"id": "F1", "status": "planned"}, {"id": "F9", "status": "planned"}])
        self.assertEqual((c.dropped, c.extra, c.ok), (("F2",), ("F9",), False))


class OldExpectedRate(unittest.TestCase):
    """The expected-rate output and the verdict line, byte-equal to before T(N) on today's throughput fixtures."""

    def test_expected_rate_and_line_unchanged(self):
        now = vd.now()
        ev = lambda kind, ago, s=0.0: {"t": vd.iso(now - dt.timedelta(minutes=ago)), "fn": "F1",  # noqa: E731
                                       "event": kind, "seconds": s}
        evs = [ev("build_start", 90 - k) for k in range(6)] + [ev("build_end", 50, 600)] * 3
        evs += [ev("land_ok", 40, 120), ev("land_ok", 30, 120)]
        p = project(["planned"] * 6)
        p["cfg"] = {"harness": {"max_parallel": 6}}
        tp = vd.throughput(p, evs, now)
        self.assertEqual(tp, {"expected": 2.0, "slots": 1, "build_min": 10.0, "builds_per_land": 3.0,
                              "landed_60m": 2, "builders_ran": True, "top_stage": "blocked on deps", "top_cost": 10.0,
                              "costs": {"idle slots": 2.0, "needs-plan": 0.0, "blocked on deps": 10.0,
                                        "rework builds per land": 2.0, "landing queue": 0.0}})
        self.assertEqual(vd.expected_text(tp), " of expected 2.0/h (slots 1, build 10m, 3 builds/land)")
        line = vd.judge(p, {"proven": 0}, now, None, evs)["line"]
        self.assertEqual(line, "VERDICT BAD proven 0/6 rate 0.0/h of expected 2.0/h (slots 1, build 10m, 3 builds/land)"
                         " reds: proven stuck at 0 (previous verdict 0) -> start drive.py --repo R: nothing is in "
                         "flight")


if __name__ == "__main__":
    unittest.main()
