"""Hourly batches (batch.py): admission, carry-over, roll-out, the team split and the frontier's gate."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="fleet-batch-"))
os.environ.update({"HARNESS_HOME": str(TMP / "home"), "HARNESS_REPO": str(TMP / "repo"), "HARNESS_WT": str(TMP / "wt")})
sys.path.insert(0, str(HERE))
import batch as B  # noqa: E402
import harness as h  # noqa: E402

HOUR = 3600.0
TOML = '[batch]\nsize = 2\nhours = 1.0\ndefault = "core"\n[batch.teams]\ndesign = ["ui"]\n'


def spec(**mods):
    """{row: row dict}; mods maps a module to its row ids (all planned, no deps)."""
    return {r: {"id": r, "status": "planned", "deps": [], "module": m, "file_list": [f"{r}.rs"]}
            for m, ids in mods.items() for r in ids}


class Fixture(unittest.TestCase):
    def setUp(self):
        h.ST.mkdir(parents=True, exist_ok=True)
        for f in (B.FILE, B.FLAG, "held-rows.txt", "events.jsonl", "priority.json"):
            (h.ST / f).unlink(missing_ok=True)
        (h.HOME / "harness.toml").write_text(TOML, encoding="utf-8")
        self.addCleanup((h.HOME / "harness.toml").unlink)

    def current(self):
        return h.load(B.FILE, {}).get("teams", {})

    def switch(self, text=""):
        (h.ST / B.FLAG).write_text(text, encoding="utf-8")

    def front(self, rows, claims=None, queue=None):
        return h.frontier(rows, claims or {}, queue or [], {})

    def events(self, kind):
        return [e for e in h.read_events() if e["event"] == kind]


class Config(Fixture):
    def test_off_without_the_switch_lists_everything(self):
        self.assertEqual(sorted(self.front(spec(a=["R1", "R2", "R3"]))), ["R1", "R2", "R3"])
        self.assertEqual(B.parse_switch(None), None)

    def test_switch_names_the_teams(self):
        cfg = B.Config.read(h.harness_toml()["batch"])
        self.assertEqual(B.parse_switch("design, core"), ["design", "core"])
        self.assertEqual(B.parse_switch(""), [])
        self.assertEqual(cfg.names([]), ("core", "design"))
        self.assertEqual(cfg.names(["design"]), ("design",))

    def test_team_of_module_falls_back_to_the_default(self):
        cfg = B.Config.read(h.harness_toml()["batch"])
        self.assertEqual((cfg.team_of("ui"), cfg.team_of("net")), ("design", "core"))

    def test_size_is_a_hundredth_of_the_spec_when_unset(self):
        cfg = B.Config.read({})
        self.assertEqual((cfg.limit(250), cfg.limit(1), B.Config.read({"size": 5}).limit(250)), (2, 1, 5))


class Batches(Fixture):
    def test_one_batch_per_team_of_size_rows(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3"], ui=["U1", "U2", "U3"])
        self.assertEqual(self.front(rows), ["R1", "R2", "U1", "U2"])
        self.assertEqual([e["team"] for e in self.events("batch_opened")], ["core", "design"])

    def test_only_the_switched_teams_run(self):
        self.switch("design")
        self.assertEqual(self.front(spec(net=["R1"], ui=["U1"])), ["U1"])

    def test_batch_stays_open_until_due_then_replaced(self):
        self.switch()
        self.front(spec(net=["R1", "R2", "R3", "R4"]))
        t0 = self.current()["core"]["opened"]
        cfg = B.Config.read({"size": 2})
        pool = B.Pool(("core",), lambda r: "core", ("R1", "R2", "R3", "R4"), frozenset(), frozenset(), frozenset())
        teams = self.current()
        B.admit(teams, pool, ["R1", "R2", "R3", "R4"], cfg, 2, t0 + HOUR - 1)
        self.assertEqual(teams["core"]["rows"], ["R1", "R2"])
        B.admit(teams, pool, ["R3", "R4"], cfg, 2, t0 + HOUR)
        self.assertEqual((teams["core"]["n"], teams["core"]["rows"]), (2, ["R3", "R4"]))

    def test_settled_batch_is_replaced_before_the_hour(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3"])
        self.front(rows)
        rows["R1"]["status"] = "proven"
        rows["R2"]["status"] = "deferred"
        self.assertEqual(self.front(rows), ["R3"])
        self.assertEqual(self.current()["core"]["n"], 2)

    def test_rows_in_flight_carry_over_and_count_against_the_size(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3", "R4"])
        self.front(rows)
        t0 = self.current()["core"]["opened"]
        pool = B.Pool(("core",), lambda r: "core", ("R3", "R4"), frozenset({"R2"}), frozenset({"R1"}), frozenset())
        teams = self.current()
        B.admit(teams, pool, ["R3", "R4"], B.Config.read({}), 2, t0 + HOUR)
        self.assertEqual(teams["core"]["rows"], ["R2", "R3"])

    def test_carried_rows_are_never_cut_by_the_size(self):
        pool = B.Pool(("core",), lambda r: "core", ("R4",), frozenset({"R1", "R2", "R3"}), frozenset(), frozenset())
        self.assertEqual(B.pick_rows("core", pool, ["R4"], 2, ("R1", "R2", "R3")), ["R1", "R2", "R3"])
        self.assertEqual(B.pick_rows("core", pool, ["R4"], 4, ("R1", "R2", "R3")), ["R1", "R2", "R3", "R4"])

    def test_cloud_admits_only_rows_it_can_claim(self):
        import cloud
        rows = spec(net=["R1", "R2", "R3"])
        rows["R1"]["deps"] = ["D1"]  # D1 is proven on main but not yet on the cloud base
        rows["D1"] = {"id": "D1", "status": "proven", "deps": [], "module": "z", "file_list": []}
        self.switch()
        claimable = cloud.deps_on_origin({"D1": {"status": "planned"}}, rows, [])
        self.assertEqual(h.frontier(rows, {}, [], {}, claimable=claimable), ["R2", "R3"])
        self.assertEqual(self.current()["core"]["rows"], ["R2", "R3"], "R1 holds no slot while cloud cannot claim it")
        queued = cloud.deps_on_origin({"D1": {"status": "planned"}}, rows, [{"row": "D1"}])
        self.assertTrue(queued("R1"))

    def test_a_short_batch_tops_up_when_a_row_of_its_team_opens(self):
        self.switch()
        rows = spec(net=["R1"])
        self.assertEqual(self.front(rows), ["R1"])
        rows.update(spec(net=["R2", "R3"]))  # opened mid-hour (a dependency landed)
        opened = self.current()["core"]["opened"]
        self.assertEqual(self.front(rows), ["R1", "R2"])
        self.assertEqual(self.current()["core"]["opened"], opened)
        self.assertEqual([e["rows"] for e in self.events("batch_topped")], [["R2"]])

    def test_a_full_batch_does_not_top_up(self):
        self.switch()
        self.front(spec(net=["R1", "R2"]))
        self.assertEqual(self.front(spec(net=["R1", "R2", "R3"])), ["R1", "R2"])
        self.assertEqual(self.events("batch_topped"), [])

    def test_a_rolled_rows_slot_is_refilled_and_carried_rows_are_not_cut(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3", "R4"])
        self.front(rows)
        (h.ST / "held-rows.txt").write_text("R1\n", encoding="utf-8")
        self.assertEqual(self.front(rows), ["R2", "R3"])
        self.assertEqual(self.current()["core"]["rolled"], {"R1": "held"})
        self.assertEqual(self.current()["core"]["rows"], ["R1", "R2", "R3"])
        pool = B.Pool(("core",), lambda r: "core", ("R4",), frozenset({"R2", "R3", "R5"}), frozenset(), frozenset())
        rec = {"n": 1, "rows": ["R2", "R3", "R5"], "opened": 0.0, "rolled": {}}
        B.top_up(rec, "core", pool, ["R4"], 2)
        self.assertEqual(rec["rows"], ["R2", "R3", "R5"], "three active rows over the size: nothing added, none cut")

    def test_a_cloud_filter_narrows_the_listing_but_never_rolls_a_row_out(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3"])
        self.assertEqual(self.front(rows), ["R1", "R2"])
        cloud_cannot = lambda r: r != "R1"
        self.assertEqual(h.frontier(rows, {}, [], {}, claimable=cloud_cannot), ["R2"])
        self.assertEqual(self.current()["core"]["rolled"], {})
        self.assertEqual(self.front(rows), ["R1", "R2"], "the local lane still lists R1")

    def test_the_status_command_reads_batches_without_changing_them(self):
        self.switch()
        self.assertEqual(h.frontier(spec(net=["R1"]), {}, [], {}, admit=False), [])
        self.assertEqual(self.current(), {})
        self.front(spec(net=["R1"]))
        self.assertEqual(h.frontier(spec(net=["R1", "R2"]), {}, [], {}, admit=False), ["R1"])

    def test_a_batch_whose_rows_all_rolled_is_replaced_at_once(self):
        self.switch()
        rows = spec(net=["R1", "R2"])
        self.front(rows)
        (h.ST / "held-rows.txt").write_text("R1\nR2\n", encoding="utf-8")
        rows["R3"] = {"id": "R3", "status": "planned", "deps": [], "module": "net", "file_list": []}
        self.assertEqual(self.front(rows), ["R3"])
        self.assertEqual(self.current()["core"]["n"], 2)

    def test_progress_counts_only_active_rows_and_a_top_up_skips_done_rows(self):
        teams = {"core": {"n": 1, "rows": ["R1", "R2", "R3"], "opened": 0.0, "rolled": {"R3": "held"}}}
        p = B.progress(teams, {"R1", "R3"}, 60.0)[0]
        self.assertEqual((p.done, p.total), (1, 2))
        pool = B.Pool(("core",), lambda r: "core", ("R4",), frozenset(), frozenset({"R4"}), frozenset())
        self.assertEqual(B.top_up(teams["core"], "core", pool, ["R4"], 5), [], "a done row is no candidate")

    def test_a_rolled_rows_slot_is_refilled_so_the_batch_keeps_size_active_rows(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3", "R4"])
        self.front(rows)
        (h.ST / "held-rows.txt").write_text("R1\n", encoding="utf-8")
        self.assertEqual(self.front(rows), ["R2", "R3"])
        rec = self.current()["core"]
        self.assertEqual((rec["rows"], len(rec["rows"]) - len(rec["rolled"])), (["R1", "R2", "R3"], 2))

    def test_rows_a_queued_entry_absorbs_do_not_roll_out(self):
        self.switch()
        rows = spec(net=["R1", "R2"])
        self.front(rows)
        queue = [{"row": "R1", "sha": "a" * 40, "absorbs": ["R2"]}]
        self.front(rows, queue=queue)
        self.assertEqual(self.current()["core"]["rolled"], {})

    def test_held_and_unready_rows_roll_out_with_their_reason(self):
        self.switch()
        rows = spec(net=["R1", "R2"])
        self.front(rows)
        (h.ST / "held-rows.txt").write_text("R1\n", encoding="utf-8")
        rows["R2"]["deps"] = ["R9"]  # no longer ready
        rows["R9"] = {"id": "R9", "status": "planned", "deps": [], "module": "z", "file_list": []}
        self.assertEqual(self.front(rows), ["R9"])  # everything settled: the next batch opens at once
        self.assertEqual({e["row"]: e["reason"] for e in self.events("batch_rolled")},
                         {"R1": "held", "R2": "not ready"})
        self.assertEqual(self.current()["core"]["rows"], ["R9"])

    def test_a_row_in_flight_never_rolls_out(self):
        self.switch()
        rows = spec(net=["R1", "R2"])
        self.front(rows)
        self.front(rows, claims={"1": {"row": "R1"}}, queue=[{"row": "R2"}])
        self.assertEqual(self.current()["core"]["rolled"], {})

    def test_a_row_waiting_on_a_busy_file_keeps_its_batch_place(self):
        self.switch()
        rows = spec(net=["R1", "R2", "R3"])
        rows["R2"]["file_list"] = ["R1.rs"]  # R2 shares a file with the claimed R1
        self.assertEqual(self.front(rows), ["R1", "R2"])
        busy = self.front(rows, claims={"1": {"row": "R1"}})
        self.assertEqual(busy, [])  # R2 waits on R1's file; R3 is outside the batch
        self.assertEqual(self.current()["core"]["rolled"], {})
        self.assertEqual(self.front(rows, queue=[{"row": "R1"}]), ["R2"])
        self.assertEqual(self.current()["core"]["rows"], ["R1", "R2"])

    def test_team_with_nothing_to_admit_keeps_its_batch(self):
        self.switch()
        rows = spec(net=["R1"])
        self.front(rows)
        before = self.current()
        rows["R1"]["status"] = "proven"
        self.assertEqual(self.front(rows), [])
        self.assertEqual(self.current(), before)

    def test_priority_order_ranks_the_admission(self):
        self.switch()
        h.save("priority.json", ["R3"])
        self.assertEqual(self.front(spec(net=["R1", "R2", "R3"]))[0], "R3")
        self.assertEqual(self.current()["core"]["rows"][0], "R3")

    def test_progress_counts_settled_rows_per_open_batch(self):
        self.switch()
        rows = spec(net=["R1", "R2"], ui=["U1"])
        self.front(rows)
        rows["R1"]["status"] = "proven"
        got = {p.team: (p.n, p.done, p.total) for p in B.progress(self.current(), h.settled(rows), h.now())}
        self.assertEqual(got, {"core": (1, 1, 2), "design": (1, 0, 1)})


class Settings(unittest.TestCase):
    """One test per Config setting a project lane relies on (M6-batch): the lane passes plain dicts and float seconds."""

    @staticmethod
    def pool(tasks, flying=(), done=(), held=(), names=("core",)):
        return B.Pool(tuple(names), lambda r: "core", tuple(tasks), frozenset(flying), frozenset(done), frozenset(held))

    def test_held_as_names_the_reason_a_held_row_rolls_with(self):
        for cfg, why in ((B.Config(size=2), "held"), (B.Config(size=2, held_as="parked"), "parked"),
                         (B.Config.read({"size": 2, "held_as": "parked"}), "parked")):
            teams = {"core": {"n": 1, "rows": ["A", "B"], "opened": 0.0, "rolled": {}}}
            events = B.admit(teams, self.pool(["A", "B"], held=["A"]), ["B"], cfg, 2, 10.0)
            self.assertEqual(teams["core"]["rolled"], {"A": why})
            self.assertEqual(events[0], ("batch_rolled", {"team": "core", "n": 1, "row": "A", "reason": why}))

    def test_zero_hours_is_no_hourly_cap(self):
        rec = {"n": 1, "rows": ["A", "B"], "opened": 0.0, "rolled": {}}
        pool = self.pool(["A", "B"])
        self.assertTrue(B.due(rec, pool, 1.0, 3600.0))
        self.assertFalse(B.due(rec, pool, 0, 10 ** 9))
        self.assertTrue(B.due(rec, self.pool([], done=["A", "B"]), 0, 1.0))  # settled still ends it
        self.assertEqual(B.Config.read({"hours": 0}).hours, 0)

    def test_claimed_first_leads_a_new_batch_with_claimed_rows(self):
        pool = self.pool(["A", "B", "C"], flying=["C"])
        self.assertEqual(B.pick_rows("core", pool, ["A", "B", "C"], 2), ["A", "B"])
        self.assertEqual(B.pick_rows("core", pool, ["A", "B", "C"], 2, claimed_first=True), ["C", "A"])
        self.assertTrue(B.Config.read({"claimed_first": True}).claimed_first)
        teams = {}
        B.admit(teams, pool, ["A", "B", "C"], B.Config(size=2, claimed_first=True), 2, 0.0)
        self.assertEqual(teams["core"]["rows"], ["C", "A"])

    def test_ranked_may_be_lazy_and_is_called_once_and_only_when_needed(self):
        calls = []
        rank = lambda: calls.append(1) or ["A", "B"]  # noqa: E731
        cfg, teams = B.Config(size=2), {}
        B.admit(teams, self.pool(["A", "B"], names=("core", "ui")), rank, cfg, 2, 0.0)
        self.assertEqual((teams["core"]["rows"], len(calls)), (["A", "B"], 1))  # two teams, one call
        B.admit(teams, self.pool(["A", "B"]), rank, cfg, 2, 10.0)  # open batch, no free slot: no ranking
        self.assertEqual(len(calls), 1)
        B.admit({}, self.pool([]), rank, cfg, 2, 10.0)  # nothing to add: no ranking
        self.assertEqual(len(calls), 1)

    def test_free_slots_has_open_and_totals(self):
        rec = {"n": 1, "rows": ["A", "B", "C"], "opened": 0.0, "rolled": {"C": "held"}}
        pool = self.pool(["D"], done=["A"], held=["E"])
        self.assertEqual(B.free_slots(rec, pool, 3), 2)
        self.assertEqual(B.free_slots(rec, pool, 1), 0)
        self.assertTrue(B.has_open("core", pool))
        self.assertFalse(B.has_open("core", pool, skip=["D"]))
        self.assertEqual(B.totals([B.Progress("a", 1, 1, 2, 0), B.Progress("b", 1, 2, 3, 0)]), (3, 5))


if __name__ == "__main__":
    unittest.main()
