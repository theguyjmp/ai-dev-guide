"""tags.py: tag records, sidecars and the no-gaps gate; anchors.switch_ratchet (function-tags sections 1, 4, 5, TG4)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import anchors  # noqa: E402
import tags  # noqa: E402
import vocab  # noqa: E402
from index_api import ItemId  # noqa: E402
from tags import Census, TagConfig, TagKind, TagRecord, TagSource, Taggable, Why  # noqa: E402

VOCAB = vocab.build(tomllib.loads("""
[io]
label = "io"
narrower = ["io.save", "io.load"]
[io.save]
label = "save"
synonyms = ["persist"]
[io.load]
label = "load"
synonyms = ["read"]
[text]
label = "text"
narrower = ["text.split"]
[text.split]
label = "split"
"""))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
H1, H2 = "a" * 64, "b" * 64
SAVE = ItemId("skill", "a.py", "save_file")
LOAD = ItemId("skill", "a.py", "load_file")
LLM = TagSource(TagKind.LLM, "haiku", "p1", VOCAB.hash)
ON = TagConfig(gate=True, min_tags=8, pending_hours=24)
OFF = replace(ON, gate=False)


def record(iid=SAVE, h=H1, categories=("io",), concepts=("io.save", "io.load"),
           words=("file", "disk", "write", "store", "path"), source=LLM, at=NOW):
    return TagRecord(iid, h, tags.stamp(at), categories, concepts, words, source)


def census(*items, **unindexed):
    return Census(tuple(items), unindexed)


def gate(records, items=(Taggable(SAVE, H1, "a"),), cfg=ON, base=None, head=None, now=NOW):
    head = head or census(*items)
    return tags.check(head, base or {}, tags.attach(head.items, {r.id: r for r in records}), VOCAB, cfg, now)


def whys(report):
    return {(str(f.id) if f.id else None, f.why) for f in report.findings}


class GateTest(unittest.TestCase):
    def test_a_full_record_passes(self):
        report = gate([record()])
        self.assertEqual(report.findings, ())
        self.assertFalse(report.refuses)

    def test_seven_tags_fail_by_id(self):
        report = gate([record(words=("file", "disk", "write", "store"))])
        self.assertEqual(whys(report), {(str(SAVE), Why.FEW)})
        self.assertTrue(report.refuses)

    def test_no_category_fails_by_id(self):
        report = gate([record(categories=(), concepts=("io.save", "io.load", "text.split"))])
        self.assertEqual(whys(report), {(str(SAVE), Why.NO_CATEGORY)})

    def test_a_stale_hash_fails_by_id(self):
        self.assertEqual(whys(gate([record(h=H2)])), {(str(SAVE), Why.STALE)})

    def test_an_unknown_id_fails_by_id(self):
        report = gate([record(concepts=("io.save", "io.burn"))])
        self.assertEqual(whys(report), {(str(SAVE), Why.UNKNOWN)})
        self.assertIn("io.burn", report.findings[0].detail)

    def test_a_concept_given_as_category_is_unknown(self):
        report = gate([record(categories=("io.save",))])
        self.assertIn((str(SAVE), Why.UNKNOWN), whys(report))

    def test_no_record_fails_by_id(self):
        self.assertEqual(whys(gate([])), {(str(SAVE), Why.MISSING)})

    def test_off_reports_without_refusing(self):
        report = gate([record(h=H2)], cfg=OFF)
        self.assertEqual(whys(report), {(str(SAVE), Why.STALE)})
        self.assertFalse(report.refuses)

    def test_a_renamed_item_reattaches_by_hash(self):
        renamed = ItemId("skill", "a.py", "persist_file")
        attached = tags.attach((Taggable(renamed, H1, "a"),), {SAVE: record()})
        self.assertEqual(list(attached), [renamed])
        self.assertEqual(attached[renamed], replace(record(), id=renamed))
        self.assertEqual(gate([record()], items=(Taggable(renamed, H1, "a"),)).findings, ())

    def test_a_record_of_its_own_id_wins_over_a_hash_twin(self):
        mine = record(iid=LOAD, h=H1, words=("load", "disk", "read", "input", "path"))
        attached = tags.attach((Taggable(LOAD, H1, "a"),), {SAVE: record(), LOAD: mine})
        self.assertIs(attached[LOAD], mine)

    def test_an_old_pending_record_fails_and_a_young_one_passes(self):
        pending = TagSource(TagKind.PENDING, "", "p1", VOCAB.hash)
        young = record(categories=(), concepts=(), words=(), source=pending, at=NOW - timedelta(hours=23))
        old = replace(young, at=tags.stamp(NOW - timedelta(hours=25)))
        self.assertEqual(gate([young]).findings, ())
        self.assertEqual(whys(gate([old])), {(str(SAVE), Why.PENDING)})

    def test_a_rise_of_unindexed_files_fails(self):
        head = census(Taggable(SAVE, H1, "a"), cpp=3, tests=1)
        report = gate([record()], head=head, base={"cpp": 2, "tests": 1})
        self.assertEqual(whys(report), {(None, Why.UNINDEXED)})
        self.assertIn("unindexed cpp 2 -> 3", report.findings[0].detail)
        self.assertEqual(gate([record()], head=head, base={"cpp": 3, "tests": 2}).findings, ())

    def test_a_new_unindexed_kind_is_a_rise_from_zero(self):
        self.assertEqual(whys(gate([record()], head=census(Taggable(SAVE, H1, "a"), sh=1))), {(None, Why.UNINDEXED)})


class RecordTest(unittest.TestCase):
    def test_tags_are_ids_and_words_never_expanded(self):
        self.assertEqual(tags.tags(record()), ("io", "io.save", "io.load", "file", "disk", "write", "store", "path"))

    def test_bad_fields_are_refused(self):
        for bad in (dict(h="xyz"), dict(words=("Files",)), dict(words=("two words",)), dict(categories=["io"])):
            with self.subTest(bad), self.assertRaises(tags.TagError):
                record(**bad)
        with self.assertRaises(tags.TagError):
            replace(record(), at="2026-12-17 12:00")

    def test_json_round_trips(self):
        r = record()
        self.assertEqual(tags.TagRecord.parse(json.loads(json.dumps(r.json()))), r)


class SidecarTest(unittest.TestCase):
    def test_write_sorts_by_id_and_read_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            load = record(iid=LOAD, h=H2)
            tags.write(d, "a", [record(), load])
            lines = (Path(d) / "spec/tags/a.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(x)["id"] for x in lines], [str(LOAD), str(SAVE)])
            self.assertEqual(tags.read(d), {LOAD: load, SAVE: record()})

    def test_read_refuses_a_bad_line_naming_file_and_line(self):
        with tempfile.TemporaryDirectory() as d:
            tags.write(d, "a", [record()])
            with (Path(d) / "spec/tags/a.jsonl").open("a", encoding="utf-8") as f:
                f.write("{not json\n")
            with self.assertRaisesRegex(tags.TagError, r"spec/tags/a.jsonl:2"):
                tags.read(d)

    def test_read_refuses_an_id_in_two_lines(self):
        with tempfile.TemporaryDirectory() as d:
            tags.write(d, "a", [record()])
            tags.write(d, "b", [record()])
            with self.assertRaisesRegex(tags.TagError, str(SAVE)):
                tags.read(d)

    def test_write_refuses_a_module_name_that_is_a_path(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(tags.TagError):
            tags.write(d, "../x", [record()])


class ConfigTest(unittest.TestCase):
    def test_defaults_are_off_eight_and_a_day(self):
        self.assertEqual(tags.config({}), TagConfig(gate=False, min_tags=8, pending_hours=24))

    def test_read_from_overhaul_toml(self):
        conf = tomllib.loads('[tags]\ngate = "on"\nmin_tags = 9\npending_hours = 6\n')
        self.assertEqual(tags.config(conf), TagConfig(gate=True, min_tags=9, pending_hours=6))

    def test_bad_values_are_refused(self):
        for text in ('[tags]\ngate = true', '[tags]\ngate = "yes"', '[tags]\nmin_tags = 4', '[tags]\nmin_tags = "8"',
                     '[tags]\npending_hours = -1', '[tags]\nrecall = "maybe"'):
            with self.subTest(text), self.assertRaises(anchors.SettingError):
                tags.config(tomllib.loads(text))


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, files):
    for rel, text in files.items():
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c", "--allow-empty")
    return git(repo, "rev-parse", "HEAD")


class RatchetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        git(self.repo, "init", "-q")

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_to_off_is_refused_with_every_switch_off(self):
        base = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "on"\n'})
        head = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "off"\n'})
        problems = anchors.switch_ratchet(self.repo, base, head)
        self.assertEqual(len(problems), 1)
        self.assertIn("tags.gate", problems[0])

    def test_a_dropped_key_or_file_is_off(self):
        base = commit(self.repo, {"overhaul.toml": '[tags]\nrecall = "on"\n[guard]\nfence = "on"\n'})
        head = commit(self.repo, {"overhaul.toml": '[guard]\n'})
        self.assertEqual(len(anchors.switch_ratchet(self.repo, base, head)), 2)

    def test_a_ruling_with_a_switch_off_line_allows_it(self):
        base = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "on"\nrecall = "on"\n'})
        ruling = "switch-off: tags.gate the revert\n"
        head = commit(self.repo, {"overhaul.toml": "", "notes/rulings/rollback.md": ruling})
        problems = anchors.switch_ratchet(self.repo, base, head)
        self.assertEqual([("tags.recall" in p) for p in problems], [True])

    def test_a_ruling_already_on_base_does_not_allow_it(self):
        commit(self.repo, {"notes/rulings/old.md": "switch-off: tags.gate old\n"})
        base = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "on"\n'})
        head = commit(self.repo, {"overhaul.toml": ""})
        self.assertEqual(len(anchors.switch_ratchet(self.repo, base, head)), 1)

    def test_off_to_on_and_a_higher_min_tags_pass(self):
        base = commit(self.repo, {"overhaul.toml": "[tags]\nmin_tags = 8\n"})
        head = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "on"\nmin_tags = 9\n'})
        self.assertEqual(anchors.switch_ratchet(self.repo, base, head), [])

    def test_a_lower_min_tags_is_refused_even_with_a_ruling(self):
        base = commit(self.repo, {"overhaul.toml": "[tags]\nmin_tags = 9\n"})
        head = commit(self.repo, {"overhaul.toml": "", "notes/rulings/r.md": "switch-off: tags.min_tags lower\n"})
        problems = anchors.switch_ratchet(self.repo, base, head)
        self.assertEqual(len(problems), 1)
        self.assertIn("tags.min_tags 9 -> 8", problems[0])

    def test_a_bad_value_on_head_is_a_problem_not_a_pass(self):
        base = commit(self.repo, {"overhaul.toml": ""})
        head = commit(self.repo, {"overhaul.toml": '[tags]\ngate = "of"\n'})
        self.assertEqual(len(anchors.switch_ratchet(self.repo, base, head)), 1)


class CliTest(unittest.TestCase):
    def run_cli(self, conf, records):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "overhaul.toml").write_text(conf, encoding="utf-8")
            tags.write(d, "a", records)
            out = io.StringIO()
            fake = {None: census(Taggable(SAVE, H1, "a"))}
            with contextlib.redirect_stdout(out):
                code = tags.main(["--check", d], census_of=lambda repo, rev: fake[rev], vocabulary=VOCAB, now=NOW)
            return code, out.getvalue()

    def test_off_prints_findings_and_exits_zero(self):
        code, out = self.run_cli("", [record(h=H2)])
        self.assertEqual(code, 0)
        self.assertIn(f"{SAVE} stale", out)

    def test_on_refuses_naming_the_id(self):
        code, out = self.run_cli('[tags]\ngate = "on"\n', [record(h=H2)])
        self.assertEqual(code, 1)
        self.assertIn(f"{SAVE} stale", out)

    def test_the_unbuilt_census_refuses_with_a_reason(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(tags.TagError, "TG2"):
            tags.census(d, None)


if __name__ == "__main__":
    unittest.main()
