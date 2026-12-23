"""tagger.py: the one LLM call path for search tags, driven here by a fake transport (no model is ever called)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tagger  # noqa: E402
import tags  # noqa: E402

ARCHITECTURE = """# Architecture

## Module geo
Paths: src/geo

## Module sheet
Paths: src/sheet
"""
TAGS = ("curve", "arc", "circle", "round", "geometry", "math", "radius", "distance")
OWN = "tags: disc, area, circle, surface, geometry, math, radius, round"


def source(names, private=()):
    """A Rust file with one public fn per name and one private fn per private name."""
    return "".join(f"/// Works out {n}.\n{'' if n in private else 'pub '}fn {n}(r: f64) -> f64 {{\n    r\n}}\n\n"
                   for n in (*names, *private))


def names(prefix, n):
    """n item names no two of which share a word."""
    return [f"{prefix}{chr(97 + i // 26)}{chr(97 + i % 26)}q" for i in range(n)]


def own_tags(item):
    """TAGS made this item's own: a tag every item of a batch has would be dropped as filler."""
    return [f"{t} {item['key'].split()[1]}" for t in TAGS]


class Fake:
    """A transport answering every item with `answer(item)`; it keeps each batch it was sent."""

    def __init__(self, answer=own_tags, cache_read=10_000, before=None):
        self.answer, self.cache_read, self.before = answer, cache_read, before
        self.batches, self._lock = [], threading.Lock()

    def send(self, batch):
        items = json.loads(batch)["items"]
        with self._lock:
            self.batches.append(items)
            n = len(self.batches)
        if self.before:
            self.before(n, items)
        got = {it["key"]: a for it in items if (a := self.answer(it)) is not None}
        return tagger.Reply(json.dumps(got), tagger.Usage(10, 20, 0, self.cache_read if n > 1 else 0), 5)


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.put("spec/ARCHITECTURE.md", ARCHITECTURE)
        self.put("overhaul.toml", "[index]\nrepo = 'demo'\n")

    def put(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def fill(self, transport, jobs=2, **pick):
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out):
            targets = tagger.scan(self.repo)
            return tagger.fill(self.repo, targets, tagger.pick(targets, **pick), transport,
                               tagger.Stamp("m1", "p1"), prefix=100, jobs=jobs)

    def labels(self):
        return {r.split(":")[2] for r in tags.read_records(self.repo)}


class TestPick(Tree):
    def test_only_items_that_need_tags_are_picked_public_first(self):
        self.put("src/geo/a.rs", source(["span"], ["inner"]) + "pub const K: f64 = 1.0;\npub static S: u8 = 1;\n"
                 f"/// Area.\n///\n/// {OWN}\npub fn area() {{}}\n#[cfg(test)]\nmod tests {{\n    fn probe() {{}}\n}}\n")
        self.put("src/geo/tests/t.rs", source(["in_test_dir"]))
        targets = tagger.scan(self.repo)
        self.assertEqual([t.label for t in tagger.pick(targets)], ["span"])
        self.assertEqual([t.label for t in tagger.pick(targets, private=True)], ["span", "inner"])

    def test_modules_are_chosen_by_name_and_an_unknown_one_is_refused(self):
        self.put("src/geo/a.rs", source(["span"]))
        self.put("src/sheet/b.rs", source(["bend"]))
        self.assertEqual([t.label for t in tagger.pick(tagger.scan(self.repo, ["sheet"]))], ["bend"])
        with self.assertRaisesRegex(tagger.TaggerError, "nope.*geo, sheet"):
            tagger.scan(self.repo, ["nope"])

    def test_a_limit_takes_an_even_spread_and_the_same_one_each_time(self):
        self.put("src/geo/a.rs", source(names("g", 30)))
        self.put("src/sheet/b.rs", source(names("s", 10)))
        got = tagger.pick(tagger.scan(self.repo), limit=8)
        self.assertEqual(len(got), 8)
        self.assertEqual({t.module for t in got}, {"geo", "sheet"})
        self.assertEqual(got, tagger.pick(tagger.scan(self.repo), limit=8))

    def test_a_repo_with_no_key_is_refused(self):
        self.put("overhaul.toml", "")
        with self.assertRaisesRegex(tagger.TaggerError, r"\[index\] repo"):
            tagger.scan(self.repo)


class TestFill(Tree):
    def test_tags_are_written_and_a_rerun_makes_no_call_until_the_item_changes(self):
        self.put("src/geo/a.rs", source(["span", "gap"]))
        run = self.fill(Fake(lambda _it: list(TAGS)))
        self.assertEqual((run.tagged, run.failed), (2, {}))
        rec = tags.read_records(self.repo)["demo:src/geo/a.rs:span"]
        self.assertEqual((rec.tags, rec.source, rec.model, rec.prompt), (TAGS, tags.TagSource.TAGGER, "m1", "p1"))
        again = Fake()
        self.fill(again)
        self.assertEqual(again.batches, [])
        self.put("src/geo/a.rs", source(["span", "gap"]).replace("Works out gap", "The gap between"))
        self.fill(again)
        self.assertEqual([it["key"] for b in again.batches for it in b], ["1 gap"])

    def test_the_first_call_ends_before_any_other_starts(self):
        self.put("src/geo/a.rs", source(names("g", 80)))
        ended, early = threading.Event(), []

        def before(n, _items):
            if n == 1:
                ended.wait(0.2)
                ended.set()
            elif not ended.is_set():
                early.append(n)
        fake = Fake(before=before)
        self.assertEqual(self.fill(fake, jobs=4).tagged, 80)
        self.assertEqual((len(fake.batches), early), (4, []))

    def test_only_the_refused_items_are_asked_again_then_split_then_listed(self):
        self.put("src/geo/a.rs", source(["good", "worse", "bad", "poor"]))
        fake = Fake(lambda it: list(TAGS) if it["key"].endswith("good") else ["few"])
        run = self.fill(fake)
        self.assertEqual([len(b) for b in fake.batches], [4, 3, 1, 2])
        self.assertIn("1 tags", fake.batches[1][0]["refused"])
        self.assertEqual(self.labels(), {"good"})
        self.assertEqual({i.split(":")[2] for i in run.failed}, {"worse", "bad", "poor"})
        self.assertIn("demo:src/geo/a.rs:bad", self.out.getvalue())

    def test_an_unreadable_reply_is_asked_again(self):
        self.put("src/geo/a.rs", source(["span"]))
        texts = iter(["Sorry, no.", json.dumps({"1 span": TAGS})])

        class Rough(Fake):
            def send(self, batch):
                super().send(batch)
                return tagger.Reply(next(texts), tagger.Usage(1, 1, 0, 10_000), 1)
        self.assertEqual(self.fill(Rough()).tagged, 1)

    def test_a_usage_limit_stops_the_run_and_the_next_run_goes_on(self):
        self.put("src/geo/a.rs", source(names("g", 100)))

        def limit(n, _items):
            if n == 3:
                raise tagger.UsageLimit("You've hit your limit")
        run = self.fill(Fake(before=limit), jobs=1)
        self.assertIn("hit your limit", run.stopped)
        self.assertEqual((run.tagged, run.failed), (50, {}))
        rest = Fake()
        self.assertEqual(self.fill(rest).tagged, 50)
        self.assertEqual(len(rest.batches), 2)

    def test_a_transport_that_keeps_failing_stops_the_run(self):
        self.put("src/geo/a.rs", source(names("g", 250)))

        def down(_n, _items):
            raise tagger.TransportError("no answer")
        fake = Fake(before=down)
        run = self.fill(fake, jobs=1)
        self.assertIn("no answer", run.stopped)
        self.assertLess(len(fake.batches), 10)

    def test_calls_that_miss_the_cached_prefix_stop_the_run(self):
        self.put("src/geo/a.rs", source(names("g", 250)))
        fake = Fake(cache_read=50)
        run = self.fill(fake, jobs=1)
        self.assertIn("cache", run.stopped)
        self.assertEqual(len(fake.batches), 4)

    def test_a_few_cold_calls_late_in_a_long_run_stop_it_too(self):
        self.put("src/geo/a.rs", source(names("g", 500)))

        class Cooling(Fake):
            def send(self, batch):
                self.cache_read = 10_000 if len(self.batches) < 14 else 0
                return super().send(batch)
        run = self.fill(Cooling(), jobs=1)
        self.assertIn("cache", run.stopped)
        self.assertEqual(run.tagged, 17 * 25)

    def test_a_run_on_one_module_leaves_the_other_modules_file_alone(self):
        self.put("src/geo/a.rs", source(["span"]))
        self.put("src/sheet/b.rs", source(["bend"]))
        self.fill(Fake())
        geo = self.repo / "spec/tags/geo.jsonl"
        geo.write_text("", encoding="utf-8")
        self.put("src/sheet/b.rs", source(["bend", "fold"]))
        with contextlib.redirect_stdout(io.StringIO()):
            targets = tagger.scan(self.repo, ["sheet"])
            tagger.fill(self.repo, targets, tagger.pick(targets), Fake(), tagger.Stamp("m1", "p1"), prefix=1)
        self.assertEqual(geo.read_text(encoding="utf-8"), "")
        self.assertEqual(self.labels(), {"bend", "fold"})

    def test_a_record_of_an_item_that_is_gone_goes_with_the_next_write(self):
        self.put("src/geo/a.rs", source(["span"]))
        self.fill(Fake())
        self.put("src/geo/a.rs", source(["gap"]))
        self.fill(Fake())
        self.assertEqual(self.labels(), {"gap"})


class TestJudge(unittest.TestCase):
    """tagger.judge: which tags of one reply are kept, and which items are asked again."""

    def targets(self, *item_names, source_text=""):
        return [tagger.Target(f"demo:src/geo/a.rs:{n}", "geo", n, n, "fn", "src/geo/a.rs", "h", True, 0, None,
                              source_text or f"fn {n}()") for n in item_names]

    def test_tags_are_cleaned_and_the_items_own_name_is_no_tag(self):
        got = tagger.judge(self.targets("tangent_arc"), {"1 tangent_arc": ["Tangent_Arc", "tangent arc", " Curve ",
                                                                          "arcs", *TAGS[1:]]})
        self.assertEqual(got.tags["demo:src/geo/a.rs:tangent_arc"], ("curve", "arcs", *TAGS[2:]))

    def test_a_one_word_name_is_still_a_tag(self):
        got = tagger.judge(self.targets("arc"), {"1 arc": list(TAGS)})
        self.assertIn("arc", got.tags["demo:src/geo/a.rs:arc"])

    def test_a_tag_on_most_of_a_batch_is_dropped_where_the_source_does_not_say_it(self):
        many = self.targets(*names("g", 11)) + self.targets("wall", source_text="/// Building part.\nfn wall()")
        reply = {f"{n} {t.label}": [*TAGS, *(f"own{t.name}{k}" for k in "abcdefgh"), "building"]
                 for n, t in enumerate(many, 1)}
        got = tagger.judge(many, reply)
        self.assertNotIn("building", got.tags[many[0].id])
        self.assertNotIn("curve", got.tags[many[0].id])
        self.assertIn("building", got.tags[many[-1].id])

    def test_unknown_keys_missing_items_and_bad_shapes_are_never_kept(self):
        got = tagger.judge(self.targets("span", "gap", "slot"),
                           {"9 other": list(TAGS), "1 span": "curve, arc", "2 gap": [*TAGS[:7], 4]})
        self.assertEqual(got.tags, {})
        self.assertEqual(len(got.refused), 3)


class TestPromptAndTransport(Tree):
    def test_the_prompt_is_the_same_bytes_every_time_and_holds_rules_and_vocabulary(self):
        self.put("spec/vocabulary.toml", '[geometry]\nsynonyms = ["zigzaggy"]\n')
        a = tagger.system_prompt(self.repo)
        self.assertEqual(a, tagger.system_prompt(self.repo))
        self.assertIn("A wrong tag is worse than a missing one", a)
        self.assertIn("zigzaggy", a)
        self.assertNotEqual(tagger.prompt_version(a), tagger.prompt_version(a + " "))

    def test_a_cli_reply_is_read_with_its_usage(self):
        out = json.dumps({"type": "result", "is_error": False, "result": "{}", "duration_ms": 9, "usage": {
            "input_tokens": 2, "output_tokens": 3, "cache_creation_input_tokens": 4, "cache_read_input_tokens": 5}})
        self.assertEqual(tagger.read_reply(0, out), ("{}", tagger.Usage(2, 3, 4, 5)))

    def test_a_cli_refusal_is_a_usage_limit_or_a_transport_error(self):
        def out(text):
            return json.dumps({"type": "result", "is_error": True, "result": text})
        with self.assertRaises(tagger.UsageLimit):
            tagger.read_reply(1, out("You've hit your weekly limit · resets 5am"))
        for code, text in ((1, out("API Error: 500")), (1, ""), (0, "not json"), (0, "[]")):
            with self.subTest(text), self.assertRaises(tagger.TransportError):
                tagger.read_reply(code, text)

    def test_the_command_gives_the_model_no_tools_and_no_project_files(self):
        cmd = tagger.cli_command("claude", "m1", Path("sys.txt"))
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--system-prompt-file") + 1], "sys.txt")
        self.assertIn("--strict-mcp-config", cmd)


class TestStatus(Tree):
    def test_status_counts_public_and_private_per_module(self):
        self.put("src/geo/a.rs", source(["span", "gap"], ["inner"]))
        self.put("src/sheet/b.rs", source(["bend"]))
        self.fill(Fake(), limit=1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(tagger.main(["status", str(self.repo)]), 0)
        rows = {ln.split()[0]: ln.split()[1:] for ln in out.getvalue().splitlines() if ln}
        self.assertEqual(rows["total"], ["3", "1", "2", "1", "0", "1"])
        self.assertEqual(rows["sheet"][0], "1")


if __name__ == "__main__":
    unittest.main()
