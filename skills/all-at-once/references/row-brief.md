# all-at-once: the coder's row brief

One brief file per run, one row per agent; the manager passes only the row id. Everything else the agent reads from
the driver and the layers file. Placeholders: `<row>`, `<run>`, `<host>`, `<hub>` (the driver's clone), `<driver>`
(the command that runs a driver door), `<state>` (the run's state folder). Ruling numbers in the brief are quoted
from the run's rulings file (`rulings.py quote`), never paraphrased.

```
RULE ZERO (owner): "<quote it in full>"

Input: one row id, <row>. Everything else comes from the driver and from the row's entry in <state>/layers.json
(computed by layers.py from the spec; never hand-edit it). Where: <host> only. Never git stash. Kill a process by
PID only. Call cap ~100.

## 0. Read the row and check it is yours to start
1. Read the row's entry in layers.json: layer, start (root | stack), stack_on, the files you may write (the printed
   brief's file list is the authority if they differ), where your old code is (if any), your acceptance tests,
   your build target.
2. `<driver> ledger --task <row>`: findings and the hand-back to fix (read there, never old briefs).
3. The row's branch checked out in another worktree: hand back BUSY <row>.
4. start = stack: merge only the stack_on rows already handed back on the contracts head (`git merge-base
   --is-ancestor origin/<run>/contracts origin/<run>/t/<pred>`). The rest: start without them, never wait: code
   against their stubs.

## 1. Worktree and target
Own worktree on the row's branch; its own build target. A local branch ahead of origin holds unpushed work: add the
worktree on the local branch, never reset it. A dirty reused worktree: hand back DIRTY <row>. One build at a time per
target (a build tool's own lock means wait; never delete a lock).

## 2. Start
Before any door that takes the driver's lock: check the lock's PID is alive; alive = wait.
- Claim first: `<driver> brief --task <row> --host <host>`; run the printed stamp command; follow the printed brief.
- start = root: `<driver> root <row>` ONLY if layers.json says root (or the manager's brief names `--at <sha>`).
- start = stack: merge each stack_on row's current origin tip by hand, then `<driver> restack --task <row> --onto
  <stack_on>` (dry run), then with `--apply`.

## 3. Contracts merge and port
- Root: merge the contracts branch (one merge commit, contracts content only).
- Any merge: in files your row does not own, keep the OWNER's newest tip, never the contracts stub.
- Conflict rule: your own files -> the frozen shape, then your code. A file another row owns -> that owner's tip. A
  file several rows list -> keep every side's lines, add nothing of theirs.
- Write ONLY this row's code into its files. Never move, write or fix another row's code; keep every frozen shape
  exactly; fix the ledger findings.
- Search before you write any function, with the search command the printed brief gives, as
  ~/.claude/skills/overhaul-build/references/search.md says; tag every public item. No search = refused by name.
- Another row's stub as the only red: you are done. Code all of your row against it (no fake data, copy or mock) and
  list a typed wait per stub in the status file: its row, file, symbol, and your acceptance tests red in it. A frozen shape that must change: add the gap
  to <state>/contract-gaps.txt and hand back BLOCKED-ON contracts with the shape named. A step you need in another
  row's file: hand back blocked-on with needs-lift <file>::<fn>. NEVER push a copy of another row's logic, even as a
  stand-in.

## 4. Gates, all green
Format check, compile of every target, strict lint, each of the row's acceptance tests (red only inside a
listed wait's stub), the driver's push checks
against <base> (the base the ledger prints). Run every build at below-normal priority, detached to a log, polled in
ONE until-loop.

## 5. Push
The rules gate with `--row <row>` against <base> and the contracts head (RULES OK); commit the brief's status file;
push the row's branch fast-forward only. Never force, never --no-verify, never push anything else. A push refused by
the frozen check after a contracts merge is a driver defect: commit locally, hand back PUSH-REFUSED with the line.

## Hand back, 3 lines
<row> pushed sha (or BLOCKED-ON / BUSY / DIRTY / PUSH-REFUSED <why>) | gates and tests pass/fail with
the first red | anything for the manager (a shape, a ruling, a row stacked wrong).
```

## Manager lines (appended as the run teaches them; each quotes its ruling number)
- Machine share: every build at below-normal priority; git and the driver need CPU.
- Self-serve a carried tip: if the row's origin tip carries other rows' commits and every one is on another origin
  branch, run `root <row> --at <last own sha> --why "<ruling>"` and go on; otherwise stop and report.
- Root or stack: look up layers.json first; `root` only for layer 0.
- Early start: the brief's contracts sha is the last pushed head that passed the script checks; code against it and
  let `refresh` bring later heads in. Tests run through the driver's test runner; a `Hung` is red, with its names.
- No copy, not even for now: a missing shape goes to contract-gaps.txt, the stub stays, hand back BLOCKED-ON contracts.
- An environment gap (a native library missing on the cloud image): prove those tests on a local host and say so in
  the hand-back; never skip them.

## Small run briefs (no driver; references/steps.md "Small run")
The main chat fills the placeholders and sends each brief as one Agent prompt: `<row>`, `<wt>` (the row's worktree),
`<project>` (one line: what it is). Commands are overhaul.toml `[commands]` keys, run from `<wt>`.

Coder (one per row):
```
RULE ZERO (owner): "<quote it in full>"

You code ONE row, <row>, of <project>, in your own worktree <wt> on branch row/<row>. Call cap ~40.
Read only: spec/FUNCTIONS.md (your row), spec/ARCHITECTURE.md (your module's section and Policies), your row's files,
its acceptance and property tests, and the Public stubs your row calls.
- Edit only your row's `files` cell, `.waits/<row>.json`, and new unit tests under tests/unit/ named for your row. Never edit spec/,
  tests/acceptance/, tests/property/, overhaul.toml, a conftest or another row's file; other rows' stubs stay stubs.
- A step another row owns is called, never copied. Errors are the project's typed ones (ARCHITECTURE Policies).
- Unit tests test your own code; never patch another row's stub in them (each row's copy of that patch fails the
  shape check at the combine, where the real step runs).
- Done = these overhaul.toml commands pass: `acceptance` with {test} = your row's acceptance test name, `property`
  on your row's property files, `test`, `lint`.
- Acceptance red only inside another row's stub (the traceback ends in its not-built raise): you are done. Commit
  `.waits/<row>.json`: {"waits": [{"row": "<its row>", "file": "<path>", "symbol": "<fn>", "tests": ["<your red
  acceptance test>"]}]}. Its body replaces the stub at the combine; never fake, copy or mock it.
- A wrong or missing public shape: never work around it; hand back BLOCKED-ON contracts: <shape, why>.
- Commit on your branch (`git add -A`, `git commit -m "<row>: <what>"`); never push, merge, stash or touch another
  worktree.
Hand back 2 lines: `<row> done|BLOCKED-ON <x>` and the commit sha; each done check pass/fail.
```

Blind contracts checker (and, with "tag `combined`" and "the code" for "the contracts", the blind reviewer):
```
RULE ZERO (owner): "<quote it in full>"

Blind check of <project>'s frozen contracts at tag `contracts` in <repo>. Read only spec/ARCHITECTURE.md,
spec/FUNCTIONS.md, src/ and tests/ (no other notes, no git log). Change nothing. Call cap ~30.
Find what would make two rows' code disagree or copy each other: a shared step with no one owner, a cross-module
protocol left open, an import cycle, a type two rows need defined twice or nowhere, a test asserting another row's
behaviour, a shape that cannot meet its acceptance test.
Hand back findings P0 first, one line each: `P<n> <file>::<symbol>: <gap> -> <the shape that closes it>`; none: PASS.
```
