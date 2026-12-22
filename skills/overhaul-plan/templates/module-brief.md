Plan module `{module}` of the rebuild at `{rebuild}`: write its stubs, acceptance tests and property tests, nothing else.
Cap: 40 tool calls. Read only spec/ARCHITECTURE.md, tests/acceptance/_entry.py and tests/conftest.py; never read
the old project, other modules' files or other rows. Your rows of spec/FUNCTIONS.md:

{rows}

Write, for each row:
1. Stub: every file in its `files` cell, inside the module's Paths: the signatures, types and docstrings of what the
   row's entry needs, every body `raise NotImplementedError`. It must import (`py -3 -c "import {package}"`), so no
   import of a module that does not exist yet; a dep's API comes from ARCHITECTURE's Public line. A function the
   entry discovers or registers (a command's `register`, a route table) is wiring, written in full now: it adds its
   parser, arguments or route and points at the row's handler; only the handler raises. A raising `register` breaks
   the entry for every row, so no row could pass alone.
2. Acceptance: its `acceptance` test(s) in tests/acceptance/, named exactly as in the row, through `_entry.py` only:
   no product imports, mocks, fakes or monkeypatching. Own `tmp_path` data dir; assert what the user sees (output,
   exit code, HTTP body) plus at least one error case; work each expected value out with a one-line `py -3 -c`
   (never by mental arithmetic); read results back only through this entry or a dep's entry.
   More cases are `@pytest.mark.parametrize` cases of the one test. Fixtures come from tests/conftest.py; add none.
   Every test function is annotated `-> None` (the strict lint's ANN201 covers tests) and lines stay within 88.
   Each test calls `run_cli` itself, inside the test function, with the entry's words as string literals and one
   argument per placeholder (`run_cli(d, "convert", value, src, dst)`): never `*args`, never through a helper and
   never the entry's own words as a parametrized value, or entry_match cannot see the entry. Import the door as
   `from _entry import run_cli` (entry_lint refuses `tests.acceptance._entry`). A test asserts only its own row's output, never another row's command.
   A stub file that holds data (a table) exposes it through a function whose stub raises NotImplementedError.
3. Property: tests/property/test_<id>.py with 1 to 3 Hypothesis `@given` tests through `_entry.py`, red now, with
   no `@settings`: tests/conftest.py's one profile sets the examples and the deadline. An input strategy another row
   also draws from comes from tests/property/_strategies.py, never a copy.
Rust plan: stub bodies are `todo!()`, the files compile (`cargo check --workspace --all-targets`); acceptance tests are
`#[test] fn`s in tests/acceptance/<f>.rs through `mod entry;` (tests/acceptance/entry/mod.rs), each file a root
Cargo.toml `[[test]]` named after its stem; property tests are 1 to 3 `#[test] fn`s inside `proptest!` in
tests/property/test_<id>.rs, also a `[[test]]`. Check with `cargo test --no-run --workspace` instead of pytest.
One body per entry point: when the registry calls a function, stub and register that function itself (it returns
the project's not-built refusal until built). Never a second function that only forwards to it (`run` calling
`apply`): the builder fills the one body, and the packet names it.

Never edit spec/, overhaul.toml, conftest.py, _entry.py or another module's files: report a needed change instead.
Check before handing back: `py -3 -m pytest --collect-only -q tests` exits 0, and your tests fail (the product is
missing), never error on a broken test. Hand back at most 5 lines: files written, collect result, any plan gap.
