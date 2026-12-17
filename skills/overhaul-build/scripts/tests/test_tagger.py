"""tagger.py: the one LLM call path for tags (function-tags plan section 3, TG5), on a fake transport.

Run from the scripts dir:  py -3 -m pytest -q tests/test_tagger.py
The live CLI pair runs only with TAGGER_LIVE=<repo dir> set (it spends subscription usage).
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index_api  # noqa: E402
import tagger  # noqa: E402
import vocab  # noqa: E402
from tagger import Reply, Request, TagInput, Usage  # noqa: E402

VOCAB = vocab.build(tomllib.loads("""
[math]
label = "math"
narrower = ["math.rotate"]

[math.rotate]
label = "rotate"
synonyms = ["spin"]

[io]
label = "io"
narrower = ["io.save"]

[io.save]
label = "save"
synonyms = ["persist"]
"""))
PREFIX = tagger.prefix_floor(tagger.system_prompt(VOCAB))  # the bar every call after the first must read
MODEL = "haiku"


def item(n, hash_=None):
    return TagInput(id=f"skill:a.py:f{n:03d}", hash=hash_ or f"h{n}", line=f"- `f{n:03d}()` a.py:{n}",
                    doc="Rotates a shape.", span=f"def f{n:03d}():\n    return spin()\n")


def answer(ids, **extra):
    return json.dumps([{"id": i, "categories": ["math"], "concepts": ["math.rotate", "io.save"],
                        "words": ["rotate", "shape", "turn", "angle", "Pivots"], **extra} for i in ids])


def ids_of(request):
    return [x["id"] for x in json.loads(request.user)]


class Fake:
    """A transport that answers each request with `reply(n, request)`, counting calls (thread safe)."""

    def __init__(self, reply=None):
        self.requests, self.lock = [], threading.Lock()
        self.reply = reply or (lambda n, req: Reply(answer(ids_of(req)), self.usage(n)))

    @staticmethod
    def usage(n, read=None):
        if n == 1:
            return Usage(input=900, output=300, cache_creation=PREFIX + 400, cache_read=0)  # the prefix and its batch
        return Usage(input=900, output=300, cache_creation=0, cache_read=PREFIX + 60 if read is None else read)

    def send(self, request):
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
        return self.reply(n, request)


def run(items, fake, known=None):
    return tagger.refresh(items, known or {}, fake, VOCAB, MODEL, now=lambda: "2026-12-17T00:00:00Z")


class RequestShape(unittest.TestCase):
    def test_temperature_thinking_or_a_tool_is_refused(self):
        for bad in ({"temperature": 0.0}, {"thinking": True}, {"tools": ("Read",)}):
            with self.subTest(bad=bad), self.assertRaises(tagger.TaggerError):
                Request(model=MODEL, system="s", user="u", **bad)

    def test_the_tagger_sends_no_temperature_no_thinking_no_tool(self):
        fake = Fake()
        run([item(n) for n in range(60)], fake)
        self.assertEqual(len(fake.requests), 3)
        for req in fake.requests:
            self.assertEqual((req.temperature, req.thinking, req.tools, req.model), (None, False, (), MODEL))

    def test_cli_argv_names_no_tool_and_thinking_off(self):
        with tempfile.TemporaryDirectory() as d:
            cli = tagger.CliTransport(Path(d), base=["claude"])
            argv = cli.argv(Request(model=MODEL, system="s", user="u"))
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), {"alwaysThinkingEnabled": False})
        self.assertEqual(argv[argv.index("--model") + 1], MODEL)
        self.assertIn("--system-prompt-file", argv)
        self.assertNotIn("u", argv)  # the batch goes on stdin


FAKE_CLI = """import json, sys
sys.stdin.read()
print(json.dumps({"type": "result", "is_error": False, "result": "[]",
                  "usage": {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 5000,
                            "cache_read_input_tokens": 0}}))
"""


class SystemBytes(unittest.TestCase):
    def test_every_call_of_a_run_sends_the_same_system_bytes(self):
        fake = Fake()
        run([item(n) for n in range(80)], fake)
        self.assertEqual({r.system for r in fake.requests}, {tagger.system_prompt(VOCAB)})
        self.assertNotRegex(tagger.system_prompt(VOCAB), r"20\d\d-|run id")

    def test_cli_refuses_a_second_call_whose_system_bytes_differ(self):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "fake_claude.py"
            script.write_text(FAKE_CLI, encoding="utf-8")
            cli = tagger.CliTransport(Path(d), base=[sys.executable, str(script)])
            reply = cli.send(Request(model=MODEL, system="prefix one", user="[]"))
            self.assertEqual((reply.text, reply.usage.cache_creation), ("[]", 5000))
            self.assertEqual(cli.system_file.read_bytes(), b"prefix one")
            with self.assertRaisesRegex(tagger.TaggerError, "system prompt changed"):
                cli.send(Request(model=MODEL, system="prefix two", user="[]"))

    def test_cli_failure_is_an_outage(self):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "down.py"
            script.write_text("import sys\nsys.stdin.read()\nprint('rate limited')\nsys.exit(1)\n", encoding="utf-8")
            cli = tagger.CliTransport(Path(d), base=[sys.executable, str(script)])
            with self.assertRaisesRegex(tagger.TransportError, "rate limited"):
                cli.send(Request(model=MODEL, system="s", user="[]"))


class CacheReads(unittest.TestCase):
    def test_call_2_reading_under_the_prefix_stops_the_run(self):
        fake = Fake(lambda n, req: Reply(answer(ids_of(req)), Fake.usage(n, read=PREFIX - 1)))
        with self.assertRaisesRegex(tagger.CacheMiss, "cache miss on call 2"):
            run([item(n) for n in range(30)], fake)

    def test_reads_at_the_prefix_pass_and_call_1_is_sent_alone(self):
        order = []

        def reply(n, req):
            if n > 1:
                self.assertIn((1, "end"), order)  # call 1 returned before any other call started
            order.append((n, "end"))
            return Reply(answer(ids_of(req)), Fake.usage(n))
        result = run([item(n) for n in range(100)], Fake(reply))
        self.assertEqual(order[0], (1, "end"))
        self.assertEqual(len(result.calls), 4)
        self.assertEqual(result.calls[0].usage.cache_creation, PREFIX + 400)
        self.assertEqual(len(result.records), 100)

    def test_a_first_call_with_nothing_cached_stops_the_run(self):
        for usage in (Usage(1, 1, 0, 0), Usage(1, 1, PREFIX - 1, 0)):
            fake = Fake(lambda n, req, u=usage: Reply(answer(ids_of(req)), u))
            with self.subTest(usage=usage), self.assertRaisesRegex(tagger.CacheMiss, "cache miss on call 1"):
                run([item(1)], fake)

    def test_a_call_1_that_read_its_own_batch_raises_no_later_bar(self):
        # a rerun of the same batch reads prefix and batch on call 1; call 2's other batch reads the prefix only
        def reply(n, req):
            u = Usage(2, 300, 0, PREFIX * 3) if n == 1 else Fake.usage(n, read=PREFIX)
            return Reply(answer(ids_of(req)), u)
        self.assertEqual(len(run([item(n) for n in range(30)], Fake(reply)).calls), 2)

    def test_the_bar_is_a_floor_on_the_prefix_tokens(self):
        system = tagger.system_prompt(vocab.load())
        self.assertEqual(tagger.prefix_floor(system), len(system.encode("utf-8")) // tagger.BYTES_PER_TOKEN_MAX)
        self.assertGreater(tagger.prefix_floor(system), 2000)  # far over the CLI's own ~1,500 framing tokens


class Outage(unittest.TestCase):
    def test_an_outage_writes_pending_records(self):
        def reply(n, req):
            if n == 2:
                raise tagger.TransportError("claude exited 1: overloaded")
            return Reply(answer(ids_of(req)), Fake.usage(n))
        result = run([item(n) for n in range(50)], Fake(reply))
        kinds = {r.source.kind for r in result.records}
        self.assertEqual(kinds, {tagger.TagKind.LLM, tagger.TagKind.PENDING})
        pending = [r for r in result.records if r.source.kind == tagger.TagKind.PENDING]
        self.assertEqual(len(pending), 25)
        self.assertEqual({r.categories + r.concepts + r.words for r in pending}, {()})
        self.assertTrue(all("overloaded" in why for why in result.failed.values()))
        self.assertEqual(len(result.records), 50)

    def test_a_pending_record_keeps_its_age_through_another_outage(self):
        old = tagger.TagRecord(id=item(1).id, hash="h1", at="2026-12-16T00:00:00Z", categories=(), concepts=(),
                               words=(), source=tagger.TagSource(tagger.TagKind.PENDING, MODEL,
                                                                 tagger.PROMPT_VERSION, VOCAB.hash))

        def down(n, req):
            raise tagger.TransportError("down")
        result = run([item(1)], Fake(down), known={"h1": old})
        self.assertEqual(result.records[0].at, "2026-12-16T00:00:00Z")


class Unchanged(unittest.TestCase):
    def test_unchanged_items_make_zero_calls(self):
        first = run([item(n) for n in range(30)], Fake())
        known = {r.hash: r for r in first.records}
        fake = Fake()
        again = run([item(n) for n in range(30)], fake, known)
        self.assertEqual(fake.requests, [])
        self.assertEqual(again.records, first.records)

    def test_a_renamed_item_takes_its_record_with_no_call(self):
        first = run([item(1)], Fake())
        moved = TagInput(id="skill:b.py:g", hash="h1", line="", doc="", span="")
        fake = Fake()
        again = run([moved], fake, {r.hash: r for r in first.records})
        self.assertEqual((fake.requests, again.records[0].id, again.records[0].words),
                         ([], "skill:b.py:g", first.records[0].words))

    def test_a_pending_or_older_prompt_record_is_tagged_again(self):
        first = run([item(1), item(2)], Fake())
        a, b = first.records
        known = {a.hash: tagger.dataclasses.replace(a, source=tagger.dataclasses.replace(a.source, prompt="old")),
                 b.hash: tagger.dataclasses.replace(b, source=tagger.dataclasses.replace(b.source,
                                                                                         kind=tagger.TagKind.PENDING))}
        fake = Fake()
        run([item(1), item(2)], fake, known)
        self.assertEqual(ids_of(fake.requests[0]), [item(1).id, item(2).id])


class Malformed(unittest.TestCase):
    def test_a_malformed_reply_is_retried_once_then_split(self):
        def reply(n, req):
            ids = ids_of(req)
            text = "not json" if len(ids) == 25 else answer(ids)
            return Reply(text, Fake.usage(n))
        fake = Fake(reply)
        result = run([item(n) for n in range(25)], fake)
        self.assertEqual([len(ids_of(r)) for r in fake.requests], [25, 25, 12, 13])
        self.assertEqual(len(result.records), 25)
        self.assertEqual({r.source.kind for r in result.records}, {tagger.TagKind.LLM})

    def test_a_retry_that_parses_needs_no_split(self):
        fake = Fake(lambda n, req: Reply("[{]" if n == 1 else answer(ids_of(req)), Fake.usage(n)))
        run([item(n) for n in range(25)], fake)
        self.assertEqual([len(ids_of(r)) for r in fake.requests], [25, 25])

    def test_a_reply_missing_an_item_is_malformed(self):
        with self.assertRaisesRegex(tagger.Malformed, "f002"):
            tagger.parse_reply(answer([item(1).id]), [item(1), item(2)], VOCAB)

    def test_a_single_item_malformed_twice_is_pending_with_why(self):
        result = run([item(1)], Fake(lambda n, req: Reply("nope", Fake.usage(n))))
        self.assertEqual(result.records[0].source.kind, tagger.TagKind.PENDING)
        self.assertIn("malformed", result.failed[item(1).id])


class Reply_(unittest.TestCase):
    def test_unknown_ids_are_dropped_and_reported_and_words_normalized(self):
        text = answer([item(1).id], categories=["math", "cooking"], concepts=["math.rotate", "math.fly"])
        tags, gaps = tagger.parse_reply("```json\n" + text + "\n```", [item(1)], VOCAB)
        cats, concepts, words = tags[item(1).id]
        self.assertEqual((cats, concepts), (("math",), ("math.rotate",)))
        self.assertEqual(gaps, ("cooking", "math.fly"))
        self.assertIn("pivot", words)
        self.assertEqual(list(words), list(dict.fromkeys(index_api.words(" ".join(words)))))

    def test_the_user_message_is_sorted_and_the_span_capped(self):
        big = TagInput(id="skill:a.py:a", hash="x", line="l", doc="d", span="y" * 4000)
        msg = json.loads(tagger.user_message([item(2), big]))
        self.assertEqual([m["id"] for m in msg], ["skill:a.py:a", item(2).id])
        self.assertEqual(len(msg[0]["source"]), tagger.SPAN_CAP)

    def test_the_prefix_lists_every_concept_sorted(self):
        lines = [x for x in tagger.system_prompt(VOCAB).splitlines() if x.startswith(("math", "io"))]
        self.assertEqual(lines, ["io: io", "io.save: save; persist", "math: math", "math.rotate: rotate; spin"])


@unittest.skipUnless(os.environ.get("TAGGER_LIVE"), "live CLI pair: set TAGGER_LIVE=<repo dir>")
class LivePair(unittest.TestCase):
    def test_live_cli_pair_call_2_reads_at_least_the_prefix(self):
        repo = Path(os.environ["TAGGER_LIVE"])
        inputs = []
        for path in sorted(repo.rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            for it in index_api.items_of(path.relative_to(repo).as_posix(), text):
                # SEAM(TG1): index_api.span and ItemId replace this cut and id once TG1 is on the base
                inputs.append(TagInput(id=f"live:{it['path']}:{index_api.label(it)}", hash=f"{it['path']}:{it['line']}",
                                       line=index_api.line_of(it), doc=it.get("doc") or "",
                                       span="\n".join(lines[it["line"] - 1:it["line"] + 30])))
        inputs = list({str(i.id): i for i in inputs}.values())[:50]
        self.assertEqual(len(inputs), 50)
        with tempfile.TemporaryDirectory() as d:
            result = tagger.refresh(inputs, {}, tagger.CliTransport(Path(d)), vocab.load(repo),
                                    os.environ.get("TAGGER_MODEL", "haiku"))
        print("live", [(c.n, c.usage, c.ms) for c in result.calls])
        floor = tagger.prefix_floor(tagger.system_prompt(vocab.load(repo)))
        self.assertGreaterEqual(result.calls[1].usage.cache_read, floor)


if __name__ == "__main__":
    unittest.main()
