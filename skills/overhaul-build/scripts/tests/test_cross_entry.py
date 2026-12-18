"""entry_match.cross_problems: a row driving another row's entry must wait on that row, unless it waits on a row of
the same entry (the project, 12-08: R4527c waited on R4515d's `variable.measured` and was refused for R4517f, which
extends that verb). EntryIndex prunes the entries a row's calls cannot match, so `matches` runs on candidates only and
the problem list stays the all-pairs one. Run from the scripts dir:  py -3 -m unittest tests.test_cross_entry"""
import ast
import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import entry_match  # noqa: E402


def py_call(src):
    """The one ast.Call of a Python expression."""
    return ast.parse(src, mode="eval").body


class CallsCase(unittest.TestCase):
    """read_calls answers from `self.calls` (row id -> its test calls); `matches` is the real one."""
    calls = {}

    def setUp(self):
        self.real = entry_match.read_calls
        entry_match.read_calls = lambda repo, r: (self.calls.get(r["id"], []), set(), [])

    def tearDown(self):
        entry_match.read_calls = self.real

    def cross(self, rows, waits):
        return entry_match.cross_problems(Path("."), rows, "F", waits)


class CrossEntry(CallsCase):
    calls = {"C": [py_call('run("app", "do", "variable.measured", "--params", "{}")')]}

    def setUp(self):
        super().setUp()
        self.rows = [{"id": "A", "entry": "cli: app do variable.measured --params <json>"},
                     {"id": "B", "entry": "cli: app do variable.measured --params <json>"},
                     {"id": "C", "entry": "cli: app do variable.eval --params <json>"}]

    def test_waiting_on_one_owner_of_a_shared_entry_is_enough(self):
        self.assertEqual(self.cross(self.rows, lambda rid: {"A"} if rid == "C" else set()), [])

    def test_waiting_only_on_a_later_extender_is_not_enough(self):
        p = self.cross(self.rows, lambda rid: {"B"} if rid == "C" else set())
        self.assertEqual(len(p), 1, p)  # B extends A's verb; only A is known to create it
        self.assertIn("add A to deps", p[0])

    def test_waiting_on_a_proven_extender_is_enough(self):
        self.rows[1]["st"] = "proven"
        self.assertEqual(self.cross(self.rows, lambda rid: {"B"} if rid == "C" else set()), [])

    def test_waiting_on_no_owner_still_fails(self):
        p = self.cross(self.rows, lambda rid: set())
        self.assertEqual(len(p), 1, p)  # one line per entry, naming the creating row
        self.assertIn("add A to deps", p[0])


# A plan of every entry shape and the calls that reach them; GOLDEN is the all-pairs loop's list (the code before
# EntryIndex, 53237c4), so the index changes no line and no order.
PLAN = [("P1", "cli: app cart add <sku> [QTY]"), ("P2", "app cart list"), ("P3", "cli: app sync ..."),
        ("P4", "cli: app [--verbose] stats"), ("P5", "cli: app cart add <sku> [QTY]"), ("P6", "http: GET /items/<id>"),
        ("P7", "http: POST /items"), ("P8", "http: DELETE /items/{id}/tags"), ("P9", "http: GET"),
        ("P10", "lib: shop-core::cart::total"), ("P11", "lib: shop_core::cart::add"), ("P12", "cli: <prog> help"),
        ("P13", "ui: the cart page"), ("P14", "GET /health")]
PLAN_CALLS = {
    "P2": [py_call('run("app", "cart", "add", sku, "2")'), py_call('run("sync", "a", "b")')],
    "P3": [py_call('cli("stats")'), py_call('client.get(f"http://localhost:8080/items/{n}")')],
    "P6": [py_call('client.request("POST", "/items", json={})'), py_call('client.get("/health?x=1")')],
    "P7": [py_call('client.request("DELETE", "/items/7/tags")'), py_call('run("app", "--verbose", "stats")')],
    "P11": [("cart::total", [None], []), ("shop_core::cart::add", [], [])],
    "P12": [py_call('run("anything", "help")'), py_call('run(*argv)')],
}
GOLDEN = [
    "F:?: P2 acceptance drives P1's entry `app cart add <sku> [ QTY ]` but P2 does not wait on the row that "
    'creates it: add P1 to deps with needs P1:behaviour, or set the state up another way',
    "F:?: P2 acceptance drives P9's entry `GET` but P2 does not wait on the row that creates it: add P9 to deps "
    'with needs P9:behaviour, or set the state up another way',
    "F:?: P3 acceptance drives P4's entry `app [ --verbose ] stats` but P3 does not wait on the row that creates "
    'it: add P4 to deps with needs P4:behaviour, or set the state up another way',
    "F:?: P3 acceptance drives P6's entry `GET /items/<id>` but P3 does not wait on the row that creates it: add "
    'P6 to deps with needs P6:behaviour, or set the state up another way',
    "F:?: P3 acceptance drives P9's entry `GET` but P3 does not wait on the row that creates it: add P9 to deps "
    'with needs P9:behaviour, or set the state up another way',
    "F:?: P6 acceptance drives P7's entry `POST /items` but P6 does not wait on the row that creates it: add P7 "
    'to deps with needs P7:behaviour, or set the state up another way',
    "F:?: P6 acceptance drives P9's entry `GET` but P6 does not wait on the row that creates it: add P9 to deps "
    'with needs P9:behaviour, or set the state up another way',
    "F:?: P6 acceptance drives P14's entry `GET /health` but P6 does not wait on the row that creates it: add P14"
    ' to deps with needs P14:behaviour, or set the state up another way',
    "F:?: P7 acceptance drives P4's entry `app [ --verbose ] stats` but P7 does not wait on the row that creates "
    'it: add P4 to deps with needs P4:behaviour, or set the state up another way',
    "F:?: P7 acceptance drives P8's entry `DELETE /items/{id}/tags` but P7 does not wait on the row that creates "
    'it: add P8 to deps with needs P8:behaviour, or set the state up another way',
    "F:?: P7 acceptance drives P9's entry `GET` but P7 does not wait on the row that creates it: add P9 to deps "
    'with needs P9:behaviour, or set the state up another way',
    "F:?: P11 acceptance drives P9's entry `GET` but P11 does not wait on the row that creates it: add P9 to deps"
    ' with needs P9:behaviour, or set the state up another way',
    "F:?: P12 acceptance drives P9's entry `GET` but P12 does not wait on the row that creates it: add P9 to deps"
    ' with needs P9:behaviour, or set the state up another way',
]


class SameList(CallsCase):
    calls = PLAN_CALLS

    def test_every_entry_shape_gives_the_all_pairs_list(self):
        rows = [{"id": i, "entry": e} for i, e in PLAN]
        self.assertEqual(self.cross(rows, lambda rid: {"P10"} if rid == "P11" else set()), GOLDEN)


WORDS = ["app", "cart", "add", "list", "sync", "--all", "x", "do", "v.m"]


def grammar(rnd):
    """A random CLI grammar: a program word or placeholder (a grammar opening `[` has no valid short form), then
    words, placeholders, optional groups and repeats."""
    out = [rnd.choice(WORDS + ["<prog>"])]
    for _ in range(rnd.randint(1, 5)):
        pick = rnd.random()
        if pick < 0.55:
            out.append(rnd.choice(WORDS))
        elif pick < 0.7:
            out.append(rnd.choice(["<id>", "NAME"]))
        elif pick < 0.85:
            out += ["[", rnd.choice(WORDS), "]"]
        elif out:
            out.append("...")
    return out


def cli_call(rnd):
    """A random Python call: string literals and other expressions."""
    args = [repr(rnd.choice(WORDS)) if rnd.random() < 0.8 else "v" for _ in range(rnd.randint(0, 5))]
    return py_call(f"run({', '.join(args)})")


class IndexKeepsEveryMatch(unittest.TestCase):
    """Soundness: every (entry, call) the real matcher accepts is a candidate, over random shapes of each kind."""

    def assert_sound(self, entries, calls, uses=()):
        index = entry_match.EntryIndex(entries)
        for call in calls:
            got = index.candidates([call])
            for n, (kind, parts) in enumerate(entries):
                if entry_match.matches(kind, [call], parts, uses)[0]:
                    self.assertIn(n, got, (kind, parts, ast.dump(call) if isinstance(call, ast.AST) else call))

    def test_cli(self):
        rnd = random.Random(7)
        self.assert_sound([("cli", grammar(rnd)) for _ in range(300)], [cli_call(rnd) for _ in range(300)])

    def test_http(self):
        rnd = random.Random(8)
        routes = ["/items", "/items/<id>", "/items/{id}/tags", "/a/<x>/b", "/"]
        entries = [("http", [m] + ([r] if rnd.random() < 0.9 else [])) for m in ("GET", "POST") for r in routes]
        texts = ["/items", "/items/3", "/items/3/tags", "/a/1/b", "/", "/items?q=1", "http://h:1/items/9", "POST"]
        calls = [py_call(f"c.r({', '.join(repr(t) for t in rnd.sample(texts, 2))})") for _ in range(100)]
        calls += [py_call('c.get(f"/items/{i}")'), py_call('c.get(f"https://h/a/{i}/b")')]
        self.assert_sound(entries, calls)

    def test_lib(self):
        entries = [("lib", ["shop-core::cart::total"]), ("lib", ["shop_core::cart::add"]), ("lib", ["other::add"])]
        calls = [(p, [], []) for p in ("total", "cart::total", "shop_core::cart::total", "add", "x::add", "")]
        self.assert_sound(entries, calls, uses={"shop_core"})


class MatcherWork(CallsCase):
    """Red before EntryIndex: a row x entry plan of N rows asked `matches` N x (N - 1) times."""
    N = 400

    def test_matches_runs_on_candidates_only(self):
        rows = [{"id": f"R{i}", "entry": f"cli: app do verb{i} --params <json>"} for i in range(self.N)]
        self.calls = {r["id"]: [py_call(f'run("app", "do", "verb{i}", "--params", p)')] for i, r in enumerate(rows)}
        real, asked = entry_match.matches, []
        entry_match.matches = lambda *a, **k: (asked.append(1), real(*a, **k))[1]
        try:
            start = time.perf_counter()
            self.assertEqual(self.cross(rows, lambda rid: set()), [])
            secs = time.perf_counter() - start
        finally:
            entry_match.matches = real
        print(f"cross_problems: {self.N} rows in {secs:.3f} s, {len(asked)} matches calls", file=sys.stderr)
        self.assertLessEqual(len(asked), self.N)  # its own entry only, skipped as the row's own


if __name__ == "__main__":
    unittest.main()
