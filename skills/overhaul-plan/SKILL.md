---
name: overhaul-plan
description: Plan a ground-up rebuild of a project as a new <name>-rebuild repo of checked contracts (FUNCTIONS, an acyclic ARCHITECTURE, failing acceptance tests through the public entry, overhaul.toml), done only at PLAN OK. Use when the owner asks to overhaul, rewrite or re-plan a whole project, after overhaul-check returns OVERHAUL, or when drive.py exits 3 with a needs-plan function.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# overhaul-plan

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).
What it does and what to do with its line: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

The plan is four things that scripts check, not prose. FUNCTIONS: what to build. ARCHITECTURE: where it goes. Acceptance tests: when it is done. overhaul.toml: how it is checked.
overhaul-build counts a function only when its acceptance test goes red to green through land.py. So every test exists before any code. Size follows the project: one function per user-visible behaviour, one module per domain or data store.
A 2k-line project plans in under 45 minutes. It yields 10 to 30 functions and 2 to 5 modules, never aiming at a target. plan_validate.py is the audit.

`<old>` is the old project and `<rebuild>` is `<old>-rebuild` beside it. `<pkg>` is the product's package or command name. `<overhaul-build>` is the absolute path of the installed overhaul-build skill.

## Step 1. Measure the old project (read-only, about 10 minutes)
Reuse an overhaul-check report's sizes and duplication if one exists. Launch three read-only agents in ONE message. Each is capped at 40 tool calls and returns at most 60 lines, never whole files. They report:
1. Entries: every CLI command and flag, HTTP route (method and path) and UI action.
2. Behaviours and data, per entry: inputs, output, errors and side effects.
3. Size and duplication: lines per top folder, duplicate blocks (pylint duplicate-code, jscpd), dead code, old tests.
Write each entry as `entry | file:line | what it does`. List every data store (files, tables, env vars, config, outside services) with the entries that use it. List user-visible fixes too, from `git log -i --grep=fix`.

## Step 2. Create the rebuild repo
`git init -b main <rebuild>`, same language and stack as `<old>` unless the owner says otherwise. Add `spec/` and `src/<pkg>/__init__.py` (empty). Add `tests/acceptance/` and `tests/unit/test_smoke.py` importing `<pkg>`.
Add a `.gitignore` with the Python caches and `.overhaul/` (never committed). Add `spec/OLD-ENTRIES.txt`, Step 1's entries one per line.
`pyproject.toml` holds only `[tool.pytest.ini_options]` with `pythonpath = ["src", "tests/acceptance"]` and `addopts = "--import-mode=importlib"`. Never copy old code into the rebuild.

## Step 3. spec/FUNCTIONS.md
plan_validate.py checks the table in exactly this form:
```
FUNCTIONS.md table: `| id | phase | module | deps | entry | acceptance | status | files | needs |`
  phase = integer from 1; deps = comma-separated ids or `-`; entry = the public CLI command, route or UI action;
  acceptance = `tests/acceptance/<f>.py::<test>` (Rust: `<f>.rs`), `;`-separated; status = planned|building|review|landing|proven|needs-plan.
  files = the function's own files (its stub), comma-separated, at most 3, inside its module's Paths. REQUIRED.
  needs = `stub` (default), `behaviour`, or `F03:behaviour, F04:stub` per dep. REQUIRED.
```
| Cell | Rule |
|---|---|
| id | `F01`, `F02`, ... unique, never reused. Phase 1 is the smallest set that makes the product usable end to end. |
| module | One from ARCHITECTURE. |
| deps | Each in the same or an earlier phase, and only functions that build an API item this one's code calls. Shared types, the store and errors come from the foundation, never from a sibling. Over the depth limit, move what siblings share into the foundation; never drop a real call. |
| entry | The public way a user does it: `cli: shop cart add <sku> <qty>`, `http: POST /cart/items`, `ui: /cart, click Add`. Never an internal function. |
| acceptance | `tests/acceptance/<file>.py::test_<id>_<what>`, the id in lower case so `-k` picks only it. A Rust item is a test id whole, read by the one test lister (anchors.test_fns): a listed .rs file holding a shape outside its grammar (a `mod` other than a helper module, a `#[cfg]`, an attribute macro, a `macro_rules!`) is one plan_validate line. |
| status | Write `planned`; only land.py writes `proven`, in its land commit. |
| files | Give each function its own file(s), such as `src/shop/cart/add.py`. Siblings build at once only when their files do not overlap. A file every function edits goes on the module's `Shared:` line, never in a files cell. Each function's files hold its stub from the plan commit (Step 5). |
| needs | Write `stub`: the dependent builds at once against the dep's stub. Use `behaviour` only when the dependent's acceptance test needs the dep's real output. The depth limit caps the chain of `behaviour` edges. |

A row is one function or one verb behaviour, built in about 50-150 lines in 1-3 files. Unit tests are included. Split bigger rows by sub-behaviour (`report --csv`, `report --pdf`).
A capability a row calls must exist on main (`spec/index/<module>.md`) or in a dep row. Otherwise add that row first. Helpers, refactors and infrastructure are never rows of their own.
F01 is the smallest entry that proves the product starts (`shop --help` exits 0, or `GET /healthz` answers 200). F01 is the foundation: it builds the shared types, store, errors and entry dispatch.
If that is too big, the first data behaviour (`shop product add`) carries the domain types as a second foundation. Every function reaches a foundation through deps. Old entries that do the same thing become one function.
Map each OLD-ENTRIES.txt line with ` -> F04` (or ` -> F04,F05`), or ` -> D3` when decision D3 drops it. Repeat until `grep -vE -- '-> [FD][0-9]+(,[FD][0-9]+)*$' spec/OLD-ENTRIES.txt` prints nothing.

## Step 4. spec/ARCHITECTURE.md
check_cycles.py states the format (`py -3 <overhaul-build>/scripts/check_cycles.py --help`):
```
ARCHITECTURE.md format: one section per module; any other line in it (public API, notes) is free text.
    ## Module <name>
    Paths: src/shop/core/, src/shop/money.py
    Depends on: base, util
    Public: shop.core, shop.money.cents
Paths: repo-relative, comma-separated; a trailing / is a directory; * ? [ make a glob; a file belongs to the module
whose matching path is the longest. Depends on: the modules it may import, comma-separated; - or none for none.
Public (optional, Python): the dotted modules and names other modules may import; a whole module listed allows every
name in it. Without it, a module's public face is the __init__.py of each Paths directory and each Paths file, and an
__init__.py with a literal __all__ exports only those names.
```
A section may add `Shared: src/shop/core/__init__.py`. Shared files are ones any function of the module may edit; they never lock a build (drive.py). A clash there goes to the conflict-fix pass.
Example (only `Public:` is checked):
```
## Module cart
Paths: src/shop/cart/
Depends on: app, catalog
Public: shop.cart.add_line, shop.cart.lines, shop.cart.register
Owns: the cart table.
- `add_line(sku: str, qty: int) -> Line` [F04]
  Packet: edit src/shop/cart/add.py after `class Line`; calls catalog.find_sku, money.cents; test py -3 -m pytest tests/acceptance/test_cart.py -k test_f04_cart_add
- `lines() -> list[Line]` [F03]
  Packet: edit src/shop/cart/show.py after `def _fmt`; calls -; test py -3 -m pytest tests/acceptance/test_cart.py -k test_f03_cart_show
- `register(sub)` adds the `cart` commands [F03, F04]
```
**Work packet** [by plan_validate.py]: each row's API bullet (exact signature, `[<id>]`) has an indented `Packet:` line. On a shared bullet it reads `Packet F04:`. It gives `edit <file> after <symbol>` per file, only from the row's `files` cell.
It names the helpers it reuses as `spec/index/<module>.md` lists them: `calls`, or `-` for none. It ends with `test`, the row's acceptance command. Proven rows only warn.
**Policies** [by plan_validate.py]: one `## Policies` section, each line `<owner module> - <policy>`. The lines are:

| Line | Content |
|---|---|
| `Concurrency:` | Server model, what locks. |
| `Persistence:` | The ONE module that reads and writes stored state. Every non-temp write, exports too, is atomic: unique temp file, then replace. |
| `Errors:` | Typed errors, how the entry reports them, what is logged. |
| `Untrusted input:` | HTTP framing: Content-Length missing, negative or malformed gives 400; over the body cap gives 413. Files read from disk are checked for encoding and schema; damage is reported as corrupt. CSV and other exports neutralise formula injection. |
| `Retries:` | Bounded, with backoff. |
| `Concurrent writers:` | Each gets a `test_<f>_concurrent` with readers running alongside the writers. |
| `Multi-store writes:` | Every function whose one operation saves more than once. Each gets a `test_<f>_crash...` that makes the second save fail. It then checks the stored state is consistent and a retry applies the change once. |
| `Boundaries:` | Every function reading untrusted input. Each gets a negative acceptance test, e.g. `test_<f>_rejects_malformed`. |
| `Domain rules: <rule> -> <module>.<function>; ...` | Each calculation or validation rule (value = qty * price, qty must be positive) lives in that one function. All others call it. |

`Public:` lists each domain rule home and each API bullet naming a dependent module [by plan_validate.py]. Policies opens with `Standard: overhaul-build/references/quality-standard.md`, the one bar every step checks by rule number.
Unit tests for module m go in `tests/unit/m/`. Each data store has one owning module; the others use its API. Every module owns a function. The graph is acyclic: code two modules need lives in the lower one or the foundation.
Entry wiring is discovered, never edited. The entry module (F01) finds each module's `register(sub)` or HTTP router by scanning the package. So builders stay in their Paths. Its section gives the start command and env vars, and the handler contract every command follows (how `register` attaches its handler, what the handler returns, how a typed error becomes the exit code and message). Registration itself is one typed entry step (`register_command(sub, name, help, handler, args)` or a `Command` record), refusing a duplicate name or a missing handler; a module never repeats the parser calls. An argument's type is one of the entry's own parsers (date, year, bounded int), never a raw `int` or `float`: one parser, one error path. The entry writes UTF-8 and `_entry.py` decodes UTF-8. Each step two rows share (input parsing, output formatting, a shared type alias) is an API bullet of one owner, on its Public line, never left to the rows. A type a table file and its reader both import lives in its own file (no import cycle).

## Step 5. Scaffold, then stubs and tests in parallel (failing now)
Write the shared scaffold yourself, after Steps 3, 4 and 6. It is the package skeleton (`__init__.py`, `__main__.py`, entry dispatch) and `tests/conftest.py` holding every shared fixture once (copies fail shape_check.py) and, for a Python plan, `tests/property/_strategies.py` (each input strategy two rows draw from; `tests/property` joins pytest's `pythonpath`) and the one Hypothesis profile in conftest.py (`settings.register_profile("entry", max_examples=10, deadline=None, phases=(Phase.explicit, Phase.reuse, Phase.generate))`, `settings.load_profile("entry")`: every example starts a process, so no deadline and no shrinking; plan_validate checks it).
`tests/acceptance/_entry.py` is the only door into the product. `run_cli(data, *args)` runs `sys.executable -m <pkg>`. `server(data)` starts `-m <pkg> serve --port <free port>` and yields the base URL once `/healthz` answers.
It fails at once if the process exits. UI tests drive that URL with Playwright. Rust or JS: the same, via its binary. Then fan out ONE subagent per module, all in a SINGLE message of parallel Agent calls (model sonnet).
Brief each from `templates/module-brief.md` (beside this file) filled with that module's rows only. Each subagent reads ARCHITECTURE and writes the module's stubs, for every function's files.
A stub has signatures, types, docstrings and a body raising NotImplementedError, and is importable. It also writes acceptance tests (`templates/acceptance-example.md`).
It also writes 1 to 3 Hypothesis tests per function in `tests/property/test_<id>.py`. Never write them serially yourself; the fan-out targets under 10 minutes. When every subagent has handed back (files on disk are not a hand-back), run Step 7 once and fix what fails.
An outside service a test cannot reach: assert up to the product's boundary through a public entry. Add one DECISIONS line for it. Planned tests are anchors.

## Step 6. overhaul.toml
The commands are the gates land.py runs on the whole tree. Python, with `<overhaul-build>` filled in:
```toml
[commands]
test       = "py -3 -m pytest -q tests/unit"
acceptance = "py -3 -m pytest -q tests/acceptance -k {test}"
property   = "py -3 -m pytest -q {file}"
lint       = "py -3 -m ruff check --line-length 88 --select E,W,F,I,B,UP,SIM,C4,RET,PIE,RUF,C90,ARG,A,ANN201,PLR0915 ."
dup        = "py -3 -m pylint --disable=all --enable=duplicate-code --min-similarity-lines=6 --recursive=y src"
literals   = "py -3 <overhaul-build>/scripts/dup_literals.py src"
shape      = "py -3 <overhaul-build>/scripts/shape_check.py src tests"
cycles     = "py -3 <overhaul-build>/scripts/check_cycles.py src"
entry_lint = "py -3 <overhaul-build>/scripts/entry_lint.py tests/acceptance"
[harness]
max_parallel = 6
[limits]
builder_max_calls = 60
brief_max_tokens = 40000
retries_per_function = 1
[probe]  # paths default to spec/FUNCTIONS.md, spec/ARCHITECTURE.md, .overhaul/state.json
mutation_floor = 0.9
max_mutants = 40
```
Optional keys and the Rust and JS commands: `templates/overhaul-toml.md`.
Install what is missing now (`py -3 -m pip install ruff pylint pytest hypothesis`); every command but acceptance exits 0 on the skeleton.

## Step 7. Validate until PLAN OK
Run `py -3 <overhaul-build>/scripts/plan_validate.py --repo <rebuild> --run`, fix the first reported line, repeat. Usual fixes: move a function to its dep's phase. Move what two modules need into the lower one or the foundation.
Drive through `_entry.py`. A test that passes now asserts nothing. Never loosen a check, skip or xfail a test to reach PLAN OK. Same failure three times: split or merge the function, with a DECISIONS line.
## Step 8. Commit and report
Run `git add -A` and `git commit -m "plan: N functions, M modules, PLAN OK"` on main. Report three lines: the `<rebuild>` path, `PLAN OK, N functions, M modules`, and next: run the all-at-once skill (the build).
## spec/DECISIONS.md
One numbered line per decision, no ceremony (for example `D3: drop export-xml; nothing reaches it.`). Write one for every dropped old entry and every deliberate behaviour change.
Write one for every dependency added after the plan and every acceptance test changed after it.
## Re-plan a needs-plan function (drive.py exited 3)
Follow `templates/replan.md`. A row parked oversized comes back split, never tweaked. Every row you add keeps the row size and its work packet. Main moves only at PLAN LAND OK.

A good acceptance test: `templates/acceptance-example.md`.
## Rules
- The plan is done only at PLAN OK [by plan_validate.py --run].
- Every function has a public entry and an acceptance test that exists and fails now [by plan_validate.py --run].
- Deps sit in the same or an earlier phase [by plan_validate.py --run].
- Every row is one function or verb behaviour in at most 3 files, with a work packet [by plan_validate.py].
- Every capability a row calls exists on main or in a dep row [by plan_validate.py].
- Acceptance tests reach the product only through `_entry.py`: no product imports, mocks or fakes [by entry_lint.py].
- The module graph is acyclic and modules import each other only through `Public:` names [by check_cycles.py].
- Each cross-cutting policy has one owner and each domain rule one function [by plan_validate.py].
- Every concurrent writer has a concurrent test and every boundary a negative test [by plan_validate.py].
- Lint enforces line length and the strict set [by plan_validate.py].
- No 20+ char literal is written twice [by dup_literals.py].
- Functions stay within 30 lines, constants sit at the top and no fixture is copied [by shape_check.py].
- The plan commit lands a stub per function in its `files` cell, and the stub imports [by plan_validate.py].
- The longest chain of blocking (`behaviour`) deps is at most max(4, ceil(N/4)), or `[plan] max_depth` [by plan_validate.py].
- No plan commit moves main of a project with proven rows until PLAN LAND OK [by plan_land.py].
- `plan_land.py --repo R --branch B` prints PLAN LAND OK only if PLAN OK, dup and literals pass [by plan_land.py].
- Every proven acceptance test the commit can break must be green on B merged with main [by plan_land.py].
- A planner moves main only with `plan_land.py --repo R --branch B --ff` (B rebased onto main) [by plan_land.py].
- Never use `git merge --ff-only`: the guard must judge the ref before any file changes [by plan_land.py].
- A function counts only when its test is red on main and green after the merge [by land.py].
- Every proven test stays green [by land.py].

- Builders never edit tests/acceptance or leave their module's Paths [by drive.py's brief and the blind review].
