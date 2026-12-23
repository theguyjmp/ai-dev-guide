# overhaul-build changelog

- 2026-12-22: searched.py owns the check that a lane searched before its first new public item (new_items, first_searches, problems; an all-at-once driver calls them with its own rows). `launch <tree>` records a lane in the common git dir and prints its search command, `check <tree> --base <ref>` refuses by item, commit and command; new items with no launch record are refused. codewatch.kit_layout ships each skill's references/*.md, so a kit's host can open search.md and tags.md. Tests: test_searched.py, test_codewatch.py PinTest.
- 2026-12-22: plan_validate holds only an unproven row's files to its module's Paths: a proven row is done and never builds again, so a done row spanning two modules passes; a planned one still fails. Test: test_plan_validate test_only_an_unproven_row_is_held_to_its_module_paths.
- 2026-12-20: index_api's Rust fn items carry `quals` (visibility and qualifiers as written: `pub(crate)`, `const`, `async`, `unsafe`, `extern "C"`; every item has it), `generics` (with bounds) and `where`; a parameter's type is split from its pattern at the first `:` outside brackets and braces, so `Pt { x: a, y }: Pt` reads type `Pt`. A contract freeze hashes these and the parameter types, never the names, so a stub's `_ctx` becoming `ctx` keeps its contract. `sig` and the INDEX lines keep their form. Test: test_index_api TestFnContractParts.
- 2026-12-19: references/harness.md, Scaling: shared steps get one owner and a public stub at contract time; a builder hands back a lift instead of copying; a first-read done with a near copy is refused and relaunched with the index's hits for each new function; a tip carrying another builder's agent files is refused.
- 2026-12-19: tags.aao_check is gone (it picked branches by a step name the driver no longer has, so it judged a branch that did not exist yet): the driver lists the branches it judges and calls `faults(repo, base, head=<sha>)` once per branch. Test: test_tags.py TestHead (a commit is judged, never the working tree).
- 2026-12-19: the semantic duplicate gate (index_api.semantic_problem) reads the paths a change deletes itself (`git diff --no-renames --diff-filter=D base...head`), so a renamed file's functions are gone, never a reuse target, whatever rename detection gave the caller's changed list. A function the change only moves (its content_hash that of one it removes) is not new code, so a near copy base already had elsewhere is not judged again. rust_src.cfg_test_files finds the file modules declared `#[cfg(test)] mod x;` and every module file below one (module_parents, module_ancestors); index items carry `test`, and a test-only item is never a production function's reuse target (test against test is judged as before). Tests: test_index_api.py (rename, deleted path read, copy kept, test module), test_rust.py (cfg_test_files).
- 2026-12-18: trace events record a machine hash (sha256 of the lower-cased host name, 16 hex, the aao launch stamp form), never the host name: `tracelog.host_id` is the one owner. Test: test_tracelog.py.

## plan_validate's cross-call check asks the matcher only of entries a row's calls can reach, 2026-12-18
entry_match.cross_problems ran `matches` for every row x entry pair (6.9M calls on a 2,666-row plan: 381 s of a
487 s plan_validate; now 8,093 calls, 6 s of 50 s, the same problem lines). EntryIndex keys each entry by a necessary condition of its matcher: a CLI entry by
its leading words (lead_words, with and without the program name) in a word trie, an http entry by its route's literal
head, a lib entry by its path's last segment; an entry with no key (no leading word, no route) is a candidate of every
row. `matches` stays the one judge and runs on candidates only, in plan order, so the problem list is the all-pairs
one, line for line. is_word, ROUTE_HOLE and HOST are the grammar, route and host rules the matchers and the index
share. Tests: test_cross_entry (golden list from the all-pairs loop, the index keeps every match the matcher accepts
over random CLI, http and lib shapes, matcher calls bounded on a 400-row plan; the four cases run the real matcher).

## index_api reads a struct's fields and an enum's variants as the item's `shape`, 2026-12-18
A Rust struct, enum or union item carries `shape`: its where clause and its fields (visibility, name, type) or
variants (name, payload, discriminant) in source order, each member joined by `join` with its attributes left out, so
docs, comments, attributes and a trailing comma change nothing (every other item's is ''). A contract freeze hashed
only kind, generics and return, so every struct and enum hashed alike and a field change passed; the hash of a frozen
struct or enum now reads this one parser's `shape`. INDEX lines keep their form.

## The run report counts a record its kind's schema refuses; searches read through Search, 2026-12-18
A SEARCH line without the hit count Search gained is read untyped (kind None), so the report's `searches` counted it
as no search at all: a silent 0. tracelog states a kind's schema once (`_kind_fault`: why, key, payload), which the
constructor refuses, `legacy` demotes and the new `untyped(ev) -> Untyped(kind, why) | None` reports. The report's
searches count events whose payload is a `Search`, and `Report.unreadable` (kind, why, n; text line `unreadable
records N: ...`, JSON `unreadable`) counts the window's untyped records, so a record the schema refuses is loud.

## land writes through stack.mark; a stub keeps a row planned; drive refuses a record no stage names, 2026-12-17
PB18-2's writer step. land.write_proven writes every landing cell through stack.mark (held rows, then the rows that
would prove), with the tree's keyed stub markers as its `stubs`, so the table is settled in the land commit and a row
whose dep is not proven lands `held` DEPS (`land <fid>: held (deps)`, state.json `held_why` deps naming the dep).
land.set_status and its STATUS_ALLOW entry are deleted: stack.mark is the one status writer on the skill path. One
term-1 rule, in stack.settle: a row with a stub marker keyed to it is `planned` (its code is not built, so a builder
takes it; a held row is never offered), whether settle demotes it or a write asks it proven; `Marked.kept` (a
Settle) replaces `Marked.held`. --reprove still proves the rest and gives the marked row HeldWhy.STUB, now on a
planned cell. drive's load refuses a state.json record whose status names no stage (stack.load_stage,
RecordRefused with RecordWhy.NO_STAGE): the reason names the row and the value, is printed (exit 1) and traced as a
refuse event, and state.json is left as it was; an older record's proven or held still loads as planned.

## The run report moves to tracereport.py; tracelog imports no scanner, 2026-12-17
RELEASE-harness-next section 3, T5 x T7. `report`, `Report` and its parts, and the CLI are tracereport.py's now:
`tracereport.py report [--trace T]... [--repo R] [--functions F] [--since ISO] [--json]` (was `tracelog.py report`).
tracelog, the writer and reader, imports nothing beside it but drivelock, so remote.EMIT_SHIPPED (host_seam,
host_link, drivelock, tracelog) holds every module an emit on another host imports; before, its anchors and fntable
imports pulled index_api, rust_src and rust_tests and the host's emit failed on `No module named 'anchors'`.

## Every push of the skill repo runs leaks.py, 2026-12-17
AT3d-2. `leaks.py --pre-push <remote>` judges git's pre-push lines, each pushed ref from its merge-base with the
remote's main, commit by commit (a term one commit adds and a later one removes is still published history). Term list:
VH_LEAK_TERMS, else the git setting `leaks.terms`. dev-setup's install_hooks.py writes the hook and points every clone
of the skill repo at it (global git `includeIf hasconfig:remote.*.url`); a missing leaks.py refuses the push.

## One leak check: leaks.py, 2026-12-17
Agent-tools plan AT3, part AT3d. `leaks.py` is the one leak check every push door calls (the harness door for the public
skill repo, lanegit.push, cloud's land): generic shapes (e-mail, private IPv4, user home paths), credential shapes (a
private-key block, Anthropic, GitHub and AWS keys, a quoted accessToken or refreshToken field) and a private term list
the caller names, over a range's added lines, new file names and commit messages. Term lines are read as `grep -Ei`
reads them (`ere`); a named list that is missing, blank or unreadable refuses; with no list named the verdict line says
only the generic and credential shapes ran. A hit names shape, source and place, never the matched text.

## --find reaches a public item's doc-comment tags through vocabulary synonyms, 2026-12-17
A public item's doc comment may hold a `tags: a, b` line (concept ids of vocabulary.toml, or free words).
index_api.doc_parts is now the one doc-comment reader of the Rust, Python and JS parsers: it keeps the tags line out
of the doc text and the INDEX line carries it as `  [tags: a, b]` (untagged lines unchanged; INDEX_LINE reads it as
its own group, so `rest` and helper_copies are untouched). `--find` expands the query through vocab.expand and
scores a tag by vocab.reach (synonym 1.0, narrower 0.7, broader 0.4) times its IDF times TAG_WEIGHT 3, above a name
word (2) or a doc word (1); rank takes typed Entry rows. A query of only a synonym finds the tagged item.

## A controlled vocabulary for synonym search, and words() keeps singulars whole, 2026-12-17
vocab.py (function-tags TG3) is the one owner of search terms and query expansion. It reads vocabulary.toml (24
categories, 337 concepts) plus a project's optional spec/vocabulary.toml, which may add but never rename. It refuses
a term that is not one search word, a term two concepts hold unless shared, a missing narrower id, a cycle and a
concept no category reaches. expand(words, vocabulary) reaches synonyms at 1.0, narrower at 0.7 and broader at 0.4,
and returns unknown words as gaps. Terms are kept as written; index_api.words normalizes them for the lookup.
index_api.singular is now the one plural rule: `calculus`, `analysis`, `axis` and `canvas` stay whole, `queries`
meets `query`, `aliases` meets `alias`, and a cut never lands on a stop word (`refs` stays `refs`).

## The run report, 2026-12-17
RELEASE-harness-next section 3, T5 (N65). `tracelog.report(events, cells, since)` over `read`'s typed events: rows
proven per hour (a change with a land and a verified event, counted at its verification, N57), push red share (per change)
and per check step, verifier round median and p90 (verified events with an end), the ten slowest steps, why each held
change waits (HeldWhy from its held event; FUNCTIONS' proven cell clears it), false refusals and defects. Every join
is on patch_id, never row: a row is only a label and the FUNCTIONS key, so a trunk push with no row still joins.
`tracelog.py report [--trace T]... [--since ISO] [--json]` reads every trace named, archives included; a missing
trace or an unreadable FUNCTIONS is exit 2, never an empty report.

## Drive keys every land record by its change and writes the verified mark (T5's report reads it), 2026-12-17
RELEASE-harness-next section 3, N65. T5's run report joins on patch_id and counts a land at its verification; drive
wrote no verified event and its check, held and some refuse and land records no patch_id, so it read 0 rows an hour.
`check_step(repo, fid, step, sha, patch_id)`: every check of a land carries the change's id (gate_branch reads it once
through `patch_of`, ctx carries it to gate_tree). `trace_outcome(..., *, patch_id)` (required): its line, one land_ok
per proven row the line is not the land of, one `verified` event per proven row (kind verified, keyed by the commit
that writes the proven mark and the id) and the own row's hold carry the id; another row's hold carries none (it waits
on its own earlier change). A polish land is keyed by its branch's change (read before it lands). A landing with no
change of its own (a reprove, `--mark-proven`) is keyed by `proving_patch`: the patch-id of the commit that writes its
proven cells; one that proves nothing wrote no commit and carries none. `Drive.log_why` takes `patch_id` (required):
a footprint defer names the branch's change, a reload, reset, request, slots or polish-revert refusal None. One
patch-id owner: tracelog.diff_patch_id; land's readers only build the diff.

## Every land decision emits, with its rule and inputs: the closure check, 2026-12-17
RELEASE-harness-next section 3, T2. Every decision goes through tracelog's strict emitters `emit_why` (refuse, held,
defer, defect) and `emit_defect`, defined once in tracelog with `Kind.DEFECT` (N64); T2 only calls them. land.py: `LandFail` carries `rule`, `inputs` and
`step`; `check_step` writes a check event per step (judge, red_before, stub, gate, own_proof, affected); the handler
that ends a land writes the one refuse, defer or defect record under today's event name; `trace_outcome` writes the
land line (kind, sha, outcome, patch-id) and one held event per held row. plan_land, drive's `*_refused` events, its
revert and mark_proven emit the same way. A crash of drive, supervise or the land worker is a defect event.
skill_lint --code refuses a silent refusal (`refusal_sites`): a refusal type handled without re-raising or emitting,
a refused return, a `*_refused` event, a held write, or a loop top without a defect handler. Old tests that assert a whole log read their own
records through `tracelog.events` (N69).
Claims, builds and verdicts emit typed too, through land.py's one seam `trace` (drive's line shape over
`tracelog.typed`, strict: a bad field is refused, never demoted to `extra`); `check_step`, `trace_outcome` and drive's
revert use it, and `Driver.log` no longer takes a kind. A fresh build start writes a `claim` (row, attempt, host, its
claimed paths; a resumed build continues its claim); `build_start` and `build_end` carry step build, attempt and host,
the end its outcome, `end` and fn/<id>'s sha and patch-id; every review, verifier and polish-review verdict carries its
step, outcome, the reviewed head and its patch-id; verdict.py's `verdict` its outcome and `end`. A step's start record
holds its start and its end record its end: each stamp stays the moment it was written, as verdict.py and watchdog
read it. `trace_outcome` writes one `land_ok` per other row a reprove or polish land proves (drive's own copy after a
reprove is gone: one writer). Left for a later step: drive's proven mark as a `verified` event (it needs a patch-id a
reprove has none of).

## lanegit.py: the lane's one patch key and rebase, 2026-12-17
Agent-tools plan section 3, AT4a. `patch_key(base, sha, cwd, exclude=anchors.INDEX_PATHS)` is the change's one
freshness key (`--no-renames --full-index`, `git patch-id --stable` through tracelog.diff_patch_id; `exclude=()` is
integ's receipt id). `rebase(repo, target, pin, names, action)` starts, continues or aborts a lane's rebase and returns
a typed `RebaseResult` (target, base before and after, outcome clean, conflict or aborted, each `Conflict` with its
marker hunks, the commit being applied and the upstream commits with their push names from a `NameSource`). A start
refuses a dirty tree, a stopped rebase and a target whose .claude/ or .mcp.json differs from the pin commit. Settings:
overhaul.toml `[tools] trunk` (missing: `NO TRUNK set [tools] trunk in overhaul.toml`) and `[tools] names`, a kind
registered through `register_names` (built in: `receipts`). CLI `lanegit.py rebase [--continue|--abort] [--json]`,
traced as a `check` step rebase; `verb_argv` is the verb's argv.

## One owner of ssh to a host: host_link, 2026-12-17
T7's second pass. `host_link.py` is the one owner of ssh, scp and git over ssh to a host: the default clients and their
options (a host entry's `ssh`, `scp` and `python` keys replace them), `reach`, `ask` (moved from remote.py) and the
build's `push` and `fetch` to the host repo (moved from remote.py). `host_link.Link` binds a host to a caller's state
file, runner, slot locks, atomic write and event sink: bounded calls, a doubling backoff after a refusal with no client
started inside the window, at most `SLOTS` connections at once, one `link_down` and one `link_up` event per outage. A
harness reaches its desk only through a `Link` (its own ssh link is deleted). remote.py ships host_link to hosts.
test_host_link checks that no other script names an ssh or scp client or its options.

## A trace event sent to another host: remote.emit_on, 2026-12-17
RELEASE-harness-next step 86 (T7). `remote.emit_on(host, trace, ev)` appends a trace event to the trace file of an ssh
`host_seam.Host` through its one writer: the host program ships tracelog and drivelock and runs `tracelog.emit` there,
then prints one ack line. No retry; a send the host did not acknowledge (ssh down or dropped, a timeout, a failed emit,
exit 0 without the ack) raises `HostError` with the new reason `HostRefusal.TRANSPORT`, naming the host and the file.
`remote.ask` is the one synchronous host job runner (`fetch_log` uses it); `remote.reach` reads a host's ssh and python.

## Kind gains verified and note, 2026-12-17
RELEASE-harness-next section 3, T1's fix pass. `Kind.VERIFIED` is a land's verification (drive's proven mark, trunk's
verified move, the integ verifier); a verified event is keyed by its sha and patch_id and is refused without both (an old
line without them loads untyped). `Kind.NOTE` is a free-text line. `defect`, `typed()`, `emit_why` and `emit_defect` live here once (N64: T2 and T4 call them, neither defines them); a defect
needs its rule (the exception's type) and inputs (where it ran, the frame) like a refuse or held. The docstring line that raw-line readers stay is gone: they move in T1r.
## The trace's one reader, its rotation and the land order, 2026-12-17
`tracelog.read(path, since=, tail_bytes=, cursor=, archived=)` returns a typed `Trace` (events and a `Cursor`, the byte
offset past the last whole line plus that line's digest, so a read after a rotation resumes after the same line).
verdict, watchdog, router, periodic, land.wait_stack, drive.land_logged, both dashes, fleet-train read_events and the
desk relay read through it. Rotation moved here from the harness's jsonl_rotate: emit rotates over 4 MB under the
trace's lock file. trunk's push, verified and unhold events and its reverts go to the train's events.jsonl
(trunk-events.jsonl and reverted.jsonl retired). skill_lint --code refuses a raw trace reader (`trace_readers`) and a
`.jsonl` append that is no typed ledger's (`jsonl_logs`). `tracelog.py land` and `backfill-lands` write the door's land
events (RELEASE-harness-next section 3, T1r).

## One host seam: host_seam.Host, 2026-12-17
host_seam.py owns the one host record (PB17a; split out of remote.py, N73, stdlib only and shipped ahead of it in the
host program, with PB0's `probe` and the watchdog's holds): a typed `Host` (id, kind ssh or cloud, os, lanes, desktops)
loaded through `host_of` from [harness.remote], [[harness.hosts]] and a JSON host list; job kinds build, review and gate
with their needs, and `place`. remote.py keeps the ssh transport. The hub is a Host of kind hub (`hub`, drive's
`Driver.hub`), whose id is the trace's `tracelog.host_id`. Drive builds on one ssh host (`build_host`) until PB17c
(N60): a second refuses drive's start and a reload with `HostError` ONE_BUILD_HOST, written as a refuse trace event
naming the hosts it read.

## One trace writer and reader: tracelog.py, 2026-12-17
`t` is UTC with a Z on every record: one stamp format for both trace files (drive's lines were local before).
tracelog.py owns a project's trace (RELEASE-harness-next section 3, T1): the frozen `TraceEvent`, its ten `Kind`s, `emit`
(the one append to .overhaul/log.jsonl and fleet-train's state/events.jsonl) and `read` (old and new records as typed
events). A refuse or held event without its rule and inputs is refused when it is built; `patch_id`
(`diff_patch_id`, git's stable patch-id) ties a refusal to a later land of the same change. Driver.log, land.py's two
lines, watchdog's event and verdict's line call `log_event`; fleet-train harness.event calls `emit`. Lines keep the
keys their readers read, plus `ts` and the typed fields. skill_lint --code refuses any other append to either file
(`trace_writers`). Not trace.py: the stdlib's `trace` wins that import where this folder is appended to sys.path.

## A red inside a stacked stub dep's stub item is the required red (PB16), 2026-12-17
anchors.red_kind is the one rule of which red is the required red (parallel-build-hosts 2.2, ruling a): by panic-site
span, a failure whose every panic lies in a stub item of a dep the row stacked on is a StubRed, anything else a Fail (a
row's own `todo!("Fdep")` included). anchors builds the lookup (stub_index over index_api.items_by_row, stub_lookup)
and reads a whole run (stub_reds). id_results reports a StubRed id NONE STUB_RED; land.run_ids passes the lookup after
MissingTarget and NoVerdict and never reruns one. drive's pre-review gate and acceptance pass a run red only at stubs:
the row goes to review uncharged with `required_red` {test: dep}; a BLOCKED-BY inside a stub item starts no depfix and
no plan fix. plan_validate --run counts STUB_RED as the required red (its messages unchanged). router.STUB's marker half
is the lister's grammar; stack.brief_note names stub deps; skill_lint.red_owner refuses a second body and an anchors
load cycle. The stub deps are the record's `stub` bases (PB4s, stack.stub_owners); index_api.items_by_row is
SEAM(PB3) in anchors.stub_index: no index, so every red stays a Fail, until PB3 lands.

## stack.mark, the one status writer, settles the table it writes, 2026-12-17
stack.py gains the pure row-state rule (parallel-build PB18, first commit): `mark` writes status cells through
fntable.set_cell, proving only the ids whose deps are proven or proven with them (a chain proves together), and
settles the whole table in the same text; `settle` demotes a proven row with a keyed stub to planned and one with a
dep not proven, `needs: stub` deps included (N2), to held DEPS, its dependants following; `ready_held` is which held
rows a gate runs, transitively. anchors.HeldWhy gains DEPS. skill_lint.status_writes refuses a status set_cell
outside `mark`; land's `set_status` and fleet-train's `mark_proven` are allow-listed until their steps move them.

## The dep-walk lint follows a value derived from a row's deps, 2026-12-17
skill_lint.dep_walks now treats any value derived from a deps field through a call chain (split, strip, a helper, a
comprehension, `.get("deps")`, a local bound to one) as a dep list; len/any/sum and the owner's own answers end the
chain (N49 (3)). Its hits moved onto stack.py: parse_deps (the one reader of a deps cell, verdict's copy deleted),
well_formed, known_deps, dep_faults (plan_validate's unknown, later-phase and deferred dep checks) and chain_depth
(verdict.proof_depth). anchors' Cargo `_deps` is renamed `_cargo_deps`. Two module-graph walks join DEP_ALLOW.

## stack.mark, the one status writer, settles the table it writes, 2026-12-17
stack.py gains the pure row-state rule (parallel-build PB18, first commit): `mark` writes status cells through
fntable.set_cell, proving only the ids whose deps are proven or proven with them (a chain proves together), and
settles the whole table in the same text; `settle` demotes a proven row with a keyed stub to planned and one with a
dep not proven, `needs: stub` deps included (N2), to held DEPS, its dependants following; `ready_held` is which held
rows a gate runs, transitively. anchors.HeldWhy gains DEPS. skill_lint.status_writes refuses a status set_cell
outside `mark`; land's `set_status` is allow-listed until PB18-2 moves it (fleet-train's train writer left with PB18d).

## No row is proven while a stub marker keyed to it remains, 2026-12-17
land.write_proven, the one proven writer, attaches each row's keyed stub markers (parallel-build term 1, PB12) and
refuses a landing or polish that would prove a marked row, held rows included; --reprove keeps it held with the new
anchors.HeldWhy.STUB and proves the rest (N48). land.stub_gate refuses a builder's own marked row before the gates and
a change adding a marker keyed to a proven row (a regression; a held row is none). Every plan_validate caller passes
--base main (plan_land.py, supervise.py, drive.py), and fleet-train's row_plan_problems pass check_stubs the added rows.

## A failing batch with no failed id reruns each id alone, 2026-12-17
anchors.crashed now holds for any non-zero, non-timeout run whose output names no FAILED id (a summary line included), so land.run_ids reruns each id alone and an id is FAIL only on its own run (N45). land.kill_tree uses drivelock.kill_pid, the one process-tree killer.

## The judge lands every row: a typed outcome, held rows and one proof run by id, 2026-12-17
anchors.py judges a landing (J1): `judge_report(repo, main, tip, ProofPaths, index)` sorts each changed path into
eight closed shapes, fails closed on a git error (`git_checked`, `AnchorsGitError`), and names its `input_change`,
`shared_test`, `protected_inputs` and `proof_test_changes`; `gate_bar`, `judge_call` and `proof_ran` decide a row.
land.py's `apply_outcome` is the one writer of `proven`: a row lands `proven`, or `held` with an `anchors.HeldWhy`
(`RowLanding.state`), and every later landing, polish and `--reprove` re-runs the held rows' proof sets
(`land_subject`, `proven_moves`, `--hand-proven`; `commit_status` is gone). drive.py, stack.py and the status
views read `held`; `--mark-proven` proves only by a run (N41); the guard judges every main update through land.py
`--hand-proven` and plan_land.py refuses first. Test ids have one runner, `land.run_ids`: batched by target, read
by id through their runner's reporter (`anchors.register_reporter`, the one seam; an unknown runner has no verdict),
heavy tests through the heavy runner and the same reporter, a missing cargo target and a compiled-out id its errors;
a crashed batch (`anchors.crashed`) reruns each id alone, and each result keeps its own run (`anchors.IdRun`), whose
exit code and tail a regression names (N44).
`batch_results`, `red_nodes` and `run_node` are gone with their exit-code passes; a regression, a tier rerun, a
main-flake rerun and plan_validate --run count only PASS by id.
Tests: test_judge, test_judge_report, test_land, test_land_gate, test_land_outcome, test_land_throughput,
test_priority, test_rust, test_stacked, test_supervise, test_drive, test_proven_moves, test_main_guard.

## Engine imports nothing from fleet-train or a harness (M3b), 2026-12-17
skill_lint's keep-check gains the direction rule: code in overhaul-build/ may import only the stdlib, a file of
overhaul-build/ itself, or an installed package in `THIRD_PARTY`; importlib, `__import__`, spec_from_file_location,
SourceFileLoader and runpy count, and a load it cannot resolve is refused. Decided by resolution, never a list of
names (remote.py and dash.py exist in both skills). Its ALLOW is now empty: test_codewatch's late-load test no
longer imports a planted module.

## Keyed stub markers, 2026-12-17
`rust_tests.Marker` (path, line, macro, row) is a `todo!`/`unimplemented!` call keyed to the row id leading its
message (`todo!("F150: ...")`; any other message leaves it unkeyed), and `rust_tests.stub_rows(tree, owners)` lists
every marker of the tree by row in one pass: a keyed one for its row wherever it sits, an unkeyed one for every row
owning its file. `rust_stubbed` moved there from plan_validate (one scanner, `file_markers`).
check_stubs refuses an unkeyed marker in a row of its new `added` (the rows a plan adds; no caller passes it
yet), keyed by `ids` (default: the checked rows' ids).

## One bootstrap, no path-finders; pinned checks as a skills folder, 2026-12-17
Every skill reaches the shared code by testcheck.py's two-line bootstrap (`Path(__file__).resolve()` up to the skills
folder, then `overhaul-build/scripts`), inline or through a module-level name. `skill_lint.py --code <skills>`
(`keep_check`) reads code: it refuses any other sys.path write (a variable included) and any Path or os.path join
naming overhaul-build that is not the bootstrap's path, checks that each SKILL.md `Requires:` line (`requires()`, its
one reader) lists the shared modules the skill imports, and fails a partial install with that line; its `ALLOW` only
shrinks and a stale entry fails. `codewatch.pin(skills_root, skills, home)` copies the named skills' scripts folders
(no tests) into `<home>/state/pins/<content id>/<skill>/scripts`, so the bootstrap resolves inside the pin. legacy/
(tick_fleet.py, verdict_fleet.py, run and imported by nothing) is deleted, and remote.py's `SHIP_SKIP` entry with it.
`codewatch.kit_layout(skills_root, skills, home)` is the one kit layout for every host (N40): `{kit path: source}`
as `<skill>/scripts/...`, tests, caches and the home's state left out; `pin` copies it, fleet-train desk.py sends it
to the second machine, and a cloud bundle reuses it later. `ALLOW` is keyed by (file, exact expression), each entry
absorbing one finding, so a second path write in an allowed file fails. Not yet read by the keep-check: `joinpath`,
`expanduser` and f-string paths (a later small addition).
Tests: test_skill_lint, test_codewatch.

## Test kinds as data, row classes and the lister's kind dispatch, 2026-12-16
`anchors.Kind(name, suffix, dirs, property_dir, property_name, entries)` (frozen) is the one typed home of a test
kind: `BUILTIN` holds `cargo` and `python` (today's scopes, moved), and `anchors.kinds(conf)` adds each
`[kinds.<name>]` of overhaul.toml with exactly those five data fields, refusing (`KindError`, a `ListerError`) a
built-in section, a suffix a built-in suffix ends, dirs inside `tests/` or overlapping another kind's, a verb-class
entry prefix and a `property_name` without one `{id}`. `Kind.is_test` is the anchor scope and `Kind.accepts` the one
acceptance-location rule (the one `..` refusal); `kind_of_path`, `acceptance_kind`, `kind_of_item`, `row_class`
(`Verb | Declared | NoClass`) and `kind_of_row` read them. `entry_match.parse_entry` is the one entry parser (`tokens`,
plan_validate's `ui:` and verb checks and entry_lint call it): a prefix no kind knows (`anchors.known_prefixes`: the
verb class, `ui`, `gui` and the declared kinds' entries) is a `KindError`, one plan_validate line on its row, and
`name::` is no prefix but a Rust path, so a prefix-less `crate::path` reads as before; `anchors.acceptance_items` the one acceptance-cell
split (plan_validate, entry_lint, land and drive call it). `test_fns(rel, text, read, kinds=BUILTIN)` lists by the
file's kind (`LISTERS`: cargo unchanged, python an `ast` walk, playwright a spec scan); `property_file(fid, kind)`
takes a `Kind`; a `str` is refused with `KindError` (R7b). plan_validate checks a Python acceptance item as
a listed id whole, as a Rust one (`rust_test_fns`, which dispatches by kind): a method is named with its class (`x.py::C::t`), and a nested def or
a file that does not parse is refused, where the `def` regex passed them by name. Defaults keep every current call.
Tests: test_kinds, test_plan_validate.

## Tests read an injected free disk, never the machine's, 2026-12-16
`remote.free_bytes`, the one free-disk reading, takes the reading from `OVERHAUL_FREE_GB` (`remote.FREE_GB_ENV`)
when no reader is passed, so a test sets the free disk of every drive, watchdog or probe it starts. The toy fixture
(`test_drive.Toy.make_repo`) sets 500 GB for the test's life. Why: with the test drive under the 40 GB floor, every
toy drive run stopped at "disk low ... no new build starts" and exited 3 ("blocked on unproven deps"), about 60
tests red on an unchanged main. Tests: test_drive (a drive run exits 3 at an injected 10 GB and 0 at the fixture's
reading), test_wall_model (the injected reading; an explicit reader wins).

## The build's wall-clock model T(N), a per-tick row count, and one host probe, 2026-12-16
`verdict.py` measures the wall-clock model T(N) of a build (parallel-build-hosts plan section 4): build and review
minutes, re-run time t, review and proof-time failure shares q_b and q_p, the slowest row's reworks W_b, builds per
row a and proof depth D from log.jsonl and FUNCTIONS; the terms nothing logs yet (batch gate g, plan term P, final
retest f, plan fixes p and g_p) from overhaul.toml [model]. The proof chain is one closure gate t(K) plus D x q_p /
(1 - q_p) x (tail + t), never a gate per level. Per host count it writes clean, lower and upper minutes to
verdict.json `wall`; the VERDICT line is unchanged. Every tick a row count puts each FUNCTIONS id in one bucket
(claimable, held, built, proven, deferred, needs-plan); a dropped or extra row is a red. `remote.probe(host) ->
HostFacts` (stdlib only) is the one body of host facts: free bytes per drive, desktops, slots left under each named
cap, lanes; drive's and watchdog's free-disk readings call its `free_bytes`. Tests: test_wall_model (15), a synthetic
replay of section 4's table, and the expected-rate output byte-equal to before.

## One held-reason type: anchors.HeldWhy, 2026-12-16
`anchors.HeldWhy` (StrEnum: INPUTS, NO_VERDICT, HELPERS) is why a landed row waits unproven (state `held`),
engine-owned so land.py, the harness and later reasons type theirs with it and add a member, never a type. It has
no writer yet. `anchors.held_reason_types` finds any enum class with an INPUTS member; tests/test_held_why.py
refuses one outside anchors.py over skills/*/scripts, and a harness scans its own code with the same function.

## Test helpers are in the index; a test helper a change adds that another test file has fails, 2026-12-16
`index_api.py` writes `spec/index/tests.md` for the test-folder files no module claims (helpers only; test functions
stay out), so `--find` sees every test helper; the semantic gate still leaves them out. New `helper_copies.py`, run by
the rules gates, the one owner of test-helper copies: a helper a change adds to a test file or kit fails when another
test file or kit has its name and signature, its normalized body, or its call sequence (10+ calls, 6+ distinct: the
same callees in order, arguments, paths and literals dropped, which catches a copy that inlines a kit helper's
parameters); the line names that owner. A compound name alone is a hint on stderr and refuses nothing. Owners come
from the committed index plus the change's own helpers and are confirmed in the work tree; a body match is looked
for only in the files `git grep` finds holding every callee. Tests: test_helper_copies (7).

## Platform-gated tests list with their platform; helpers are checked at any depth, 2026-12-16
Ruling 12: a test fn under a leading `#[cfg(windows)]`, `#[cfg(unix)]` or `#[cfg(target_os = "..")]` lists (row P1)
with that platform (TestFn.platform, a Cfg; CfgGrammar keeps each attribute position's predicates apart, so the
`cfg_attr(.., ignore)` position is unchanged). Any other cfg on a test fn is refused as before. anchors.host_os names
this host and anchors.compiled_out is the one answer to which listed tests it compiles out. Their proof is no verdict:
land.batch_results, red_nodes and run_node raise NoVerdict (never the required red, never a pass); a regression sweep
and drive's footprint name them and leave them out; plan_validate --run reports each as a problem. Ruling 13: a
helper module may hold `mod x;` children, file or under an inline `mod`, resolved as rustc does (`entry.rs`'s under
`entry/`); each is judged as a helper in turn, so no test fn is reachable through a helper at any depth. Tests:
test_lister (8 new, two proven against rustc --list), test_rust (1 new).

## A test file's helper module lists, 2026-12-16
The one test lister (anchors.test_fns) refused every `mod` in a test file, so a plan from overhaul-plan's templates
(each test file its own `[[test]]`, reaching tests/acceptance/entry/mod.rs through `mod entry;`) listed nothing. One
closed shape is added, row M1: a member's `mod <name>;`, bare or under `#[path = "../<d>/<name>/mod.rs"]`, whose module
file exists once and holds helpers only (no test attribute, no attribute but rustc's lint, cfg, derive, doc, inline,
must_use and repr, no `mod x;`, no `include!`, no macro invocation where an item could stand; an inline `mod` is
judged with the file). test_fns takes a Reader (anchors.dir_reader) for the module file; with none the decl stays
R3. plan_validate and entry_match pass their repo's. Tests: test_lister (4 new), test_rust (1 new; the fixture plan
is in the template layout again).

## A run naming no cargo test target fails closed, 2026-12-16
cargo exits non-zero when a command names a `--test` target the root Cargo.toml lacks (a grouped file's stem under
`--test {stem}`), and plan_validate read that as the required red. land.batch_results now raises MissingTarget (a
LandFail) on cargo's "no test target named" output; plan_validate reports it as a problem line for the acceptance
and property runs; drive's pre-review footprint logs it and leaves the failure to land. Tests: test_rust (2 new).

## A drive start reads the process table once, 2026-12-16
`drivelock.process_table` took parent pids from psutil, whose `ppid()` snapshots every process on Windows per call: the
orphan scan at each drive start took 16 s with 575 processes running, 1 s now (one Toolhelp snapshot, `_ppids_nt`).
The test package turns off pytest plugin autoload for the toy repos' own pytest runs (about 1 s each). A toy drive run
in test_drive fell from about 38 s to 14 s. Tests: test_single_drive (1 new).

## A plan land no longer waits on its own lock, 2026-12-16
`Supervisor.land_plan` holds `plan_land.lock` and then runs `plan_land.py --tests-only`, which waited up to 6 h for that
same lock: every Exit-3 plan round hung, and test_supervise ran past 15 min. The holder now hands the lock down
(`plan_land.LOCK_ENV` = its pid); `plan_land.held_by_caller` accepts it only when the lock file names that live pid, and
the child then neither takes nor releases it. A live round's plan_land still takes the lock itself. supervise's lock
owner names `branch <b>`, so the wait note reads it. Tests: test_plan_land (2 new), test_supervise (1 new).

## Rule brevity pass 2026-12-13
SKILL.md and overhaul-difference/SKILL.md: every rule is at most 19 words. Long rules split in two; commands moved into code blocks, stack tools and supervise exit codes into tables. Dropped detail: "a red main is BAD" (verdict.py states it), the `.overhaul/state.json` attempts note (drive.py), "the function goes needs-plan" on an over-budget brief (Exit 3 intro), "with a brief it generates" (drive.py intro), `start_build` (beside `keep_branch`). The RULE ZERO block is one line; its sentence that every brief quotes it is gone. List items fell from 87 to 39: commands, exit codes and stack tools are in code blocks and tables, details in prose.

## A plan can no longer send a builder into a dead end, 2026-12-12
`plan_validate.check_deferred_green` refuses a row whose acceptance test says it goes green with a later row that waits
on it (that row cannot land alone). `entry_match.cross_problems`: waiting on a row that only extends a shared entry no
longer excuses calling it; the row that creates the entry (first in plan order) or a proven owner must be waited on.
A proven row is skipped; `stays green with` is no wait; only comments count. One line per shared entry.
Tests: test_plan_validate DeferredGreen (12 new), test_cross_entry (2 new, 1 changed).

## A test kit module is indexed, 2026-12-11
`index_api.source_files` still skips files under `tests/`, `benches/` and `examples/`, but indexes them when the module
they fall under names that folder in its own path pattern (a module that IS a shared test kit, e.g. `tests/entry-kit`).
Before, such a module had an index page with 0 items and the planner copied helpers the kit already had. `items_of`
no longer drops Python functions by a `tests` path part (`source_files` is the one rule). Tests: test_index_api (2 new).

## Derived test group roots, 2026-11-25
A group root (`group_<area>.rs`) may list no modules: it includes `$OUT_DIR/test_groups/<dir>/<area>.rs`, which the
repo's build.rs writes from the file names (every sibling test file whose stem starts with the area after an optional
`test_`; a file no area fits stops the build). Parallel branches adding test files then never edit one shared sorted
list, whose neighbouring lines made their diffs (and patch-ids) change on every rebase. rust_tests.py maps those files
(`member_area`, DERIVED), rust_test_groups.py adds no `mod` line to a derived root and drops one a merge brought in,
fmt_check.py checks the members rustfmt cannot reach through `include!`, and entry_lint.py allows exactly a derived
root's own include. Tests: test_rust (2 new), test_rust_tools (1 new).

## Per-file test targets move into their group target, 2026-11-24
`rust_test_groups.py <repo>` moves every test file a branch still adds as its own `[[test]]` target (or no target builds)
into its folder's group target: the root by the longest `<lead><area>` prefix its stem starts with, `mod <stem>;` in
sorted place, its helper `mod x;` turned into `use crate::x;` (or dropped when unused), its `[[test]]` block gone, and a
renamed file's old `mod` dropped. All or nothing, idempotent, line endings kept; it reuses rust_tests.targets/problem.
Run it after merging a branch made before the grouping, before the checks. Tests: test_rust RustTestGroupsTest (4).

## Ranked owner search and per-phase packets, 2026-11-15
`index_api.py --find "<purpose words>"` ranks the committed index lines for a search (builders use it instead of a raw grep; purpose tokens are computed, no longer stored in the index files, where they were 36% of the words). plan_validate reads work packets from ARCHITECTURE plus `[paths] packets` (default spec/packets/*.md) and no longer checks proven rows, whose packets the land deletes.

## Plan fixing critical path first, 2026-11-10
the pilot project 2026-11-10: Q09 (store::ids::next_id) blocked 80 rows and sat needs-plan for hours while live rounds fixed
low-value rows; ready rows were 0 most of the afternoon.
- drive.waiters / drive.rank_key are module helpers (Drive.waiters and Drive.rank call them): one critical-path weight
  for drive, supervise and the watchdog.
- supervise.live_step orders needs-plan rows by waiters; a row with `[harness] critical_waiters` (default 10) or more
  gets its own round at once, beside a batched round in flight (rounds run side by side: round.json names all of
  them, reserved ids never overlap, lands stay serial under .overhaul/lock). Ready rows 0 for 10 min: one round for the
  top-ranked rows up to plan_fix_parallel whatever their live_tried state; the cap stays 3 live rounds per row per
  reset count, and a row whose reset request waits for drive gets none.
- watchdog invariant critical_plan: such a row with no round in flight for 15 min -> `.overhaul/requests/planfix-<id>`
  (supervise starts its round and consumes the file) + ALERT line.
- Tests: test_supervise CriticalPath (6, an 80-waiter row), test_watchdog CriticalPlan (2).

## Audits lock nothing; a fix holds only its files, 2026-11-10
- the pilot project 17:02-17:34: a phase-3 lands audit locked 10 modules (its scope plus plan-gap modules) for 30+ min; every
  deps-proven row waited (Q09: 80), 0 builds ran, and the manager set phase_audit = false (pilot 01487f4).
- drive.py: an audit (checklist, arch, sweep) and its verify lock no module and wait for no build (polish_busy waits
  only for fix passes). fix_locks(): a polish/arch/gaps fix, queued or in flight until it lands, holds the files its
  verified findings name (fix_claims: file, the reused `other`, owner modules' paths; a finding without a file means
  the module's paths). startable() holds a row only on a file overlap with one (fix_holds); polish_ready waits only
  for builds in flight on the fix's files (builds_on). pol["locked"] stays as the audit's scope for the re-check
  filter; the start event says "scope ..., locks nothing".
- State `audit_locks` {module: first held}; watchdog invariant audit_lock: a module held over 20 min -> event, alert
  and request `release-audit-locks`, which drive applies by releasing the queued fixes' locks (st fix_released) and
  refuses (named) when only running fixes hold them.
- Tests: test_phase_audit AuditLocksOnlyFixFiles (8 ready rows in audited modules start beside a running audit; a fix
  holds only its file's row until it lands; lock age and release), old lock tests rewritten; test_watchdog audit_lock.

## Integration of passes A-D and live-retry, 2026-11-10
- Passes A (feasibility) and B (router files_gap) both grew a row's claim through state `files_extra`. One field, one
  reader (drive.extra, used by claims() and allowed_lists()) and one writer (router.add_files, which also logs
  `files_widened`); feasibility.py and router.widen both call it. SKILL.md lists `infeasible` with the router classes.
- Main moves without dirtying the checkout (coordinator 2026-11-10; the pilot project 07:35-08:10, twice): a guard refusal of
  `git merge --ff-only` came after git wrote the new files, so the live repo stayed dirty and blocked every land and
  plan round. plan_land.fast_forward (and `plan_land.py --ff`): dry-run the checkout update, `git update-ref` main
  (the one step the guard judges, no file touched), then `read-tree -m -u` old -> new; a refusal leaves main and
  `git status --porcelain` as they were (checked). supervise.py's two `merge --ff-only` calls use it. Tests:
  test_plan_land FastForward (3: fake refusing guard, allowed, overwriting local change).
- router.on_park never widens mainred's dead-depfix `plan gap: <dep file>` (pass B widened it; test_main_red).
- test_phase_audit Runs set pre_review_footprint = false: the toy's acceptance tests never pass, so every footprint
  check ran pytest three times for nothing (drive run 130-190 s under load, 39 s without; the 180 s cap tripped).
  Measured not a regression of last night's main fixes: fe88699 has the same events and took 189 s.
- Merged arch-sweep-live (arch_step condition).

## Watchdog: what should be happening is happening; remote timeouts, 2026-11-10
Owner 2026-11-10: "the heartbeat should check to make sure all things that are supposed to be happening are happening
... if a phase has gone from unfinished to finished, check that the appropriate checkers have audited or are auditing,
if not trigger them." the pilot project: 0 phase_audit events in two days with phase_audit = true (a finished final polish hid
every phase audit), the every-25-lands arch sweep never ran (at 0 with 79 proven), 55 periodic_red after the last
bisect; remote builds "silent" because slow rows timed out at 30 min and were benched as offline without an attempt.
- watchdog.py: INVARIANTS table (name, due, evidence, action); new phase_audit, arch_sweep, periodic, progress, reload,
  needs_plan, proof_check, dashboard checks. Acts by request files (audit-phase-<N>, arch-sweep, periodic-<gate>,
  reload-watchdog-*), dash.py, or an ALERT.txt line; reset/reload requests are aged by first sighting, not mtime.
- drive.py harness_requests(): applies audit-phase-<N> (st phase_force; polish_phase() returns it ahead of order and of
  a finished final polish; an audited phase is reset for one more audit), arch-sweep (sweep forced past the count and
  the final polish), periodic-<gate> (periodic.rearm: culprit cleared, depfix re-armed, at most PERIODIC_REARMS = 2);
  events request_applied / request_refused. A phase polish audit logs `phase_audit` "phase N round R start".
- Remote: timeouts with any output spend the attempt (silent = zero-byte run file); [harness.remote] timeout_min
  (default 45) is a remote build's deadline. Host stdout was already forwarded line by line (pass D).
- Tests: test_watchdog (phase 3 finished 20 min ago -> request + event; overdue sweep; red gate re-armed, broken gate
  to the owner; waiting request, needs-plan, stale dashboard), test_harness_g (drive honours the requests),
  test_remote (the first builder line reaches the laptop while the fake claude sleeps; remote timeout_min).

## One capability index, semantic duplicate gate (pass E), 2026-11-10
Owner 2026-11-10: builders must check an organized index of existing helpers before writing one; a textual dup check
let 4 private copies of app_core helpers through (`invalid` with swapped argument order, `bad_param`, `whole`,
`text_param`; briefs/manager-review-0822.md).
- scripts/index_api.py: `spec/index/<module>.md` per ARCHITECTURE.md module, every item (pub and private) as
  `path:line  kind name(signature) -> ret  // first doc line  [purpose: ..]`, and `spec/INDEX.md` (module -> items).
  Rust by rust_src's lexer (impl/trait owners, cfg(test) and fn bodies skipped), Python by ast, JS/TS by regex;
  deterministic. `--check` reports stale files, `--pairs N` lists the tree's strongest duplicate pairs.
- land.py regenerates and commits the INDEX with every land commit (and a polish land), one helper `stage_index`;
  the stacked-land same-tree check ignores the INDEX files. plan_land.py (pass D) should call
  `index_api.regen_and_stage(wt, mods)` before its commit once both are merged.
- Semantic duplicate gate (`index_api.semantic_problem`): each function the diff adds is scored against main's
  items: IDF-weighted purpose tokens 0.4, normalized signature 0.3 (parameter types as a multiset, return type;
  `String`=`str`), body identifiers 0.3; or by name: the same rare compound name, never for associated fns or a
  function returning its own file's type. Plan stubs (`todo!`, "not built") and sibling-convention names (the same
  name in 3+ files of one directory) are skipped. At `[harness] dup_semantic_min` (default 0.70; 0 off) drive.py
  sends the build back before the gate and review, naming `reuse <path::name>` (first time not counted, event
  dup_semantic), and land.py refuses the land.
- Threshold on the pilot project bae1ce5: the 4 review pairs score 1.00 (`invalid`), 0.75 (`bad_param`), 0.72 (`whole`), 0.71
  (`text_param`); 50 tree pairs at >= 0.70, all real duplicates on inspection (44 confirmed by blanked body shape
  >= 0.8 or the review, 6 by hand); the nearest non-duplicate is `parse_query` x2 at 0.689.
- Build brief: "Existing helpers you must reuse" with the ranked INDEX lines of the row's module and its
  dependencies (`[harness] index_top`, default 40, at most 1/8 of brief_max_tokens), the search command and the
  FAIL rule. Review brief: the same lines; C05 evidence cites the INDEX line checked for each new function.
- tests/test_index_api.py.
- Merged with pass D: plan_land.py, green with --wt, regenerates the INDEX and commits it on the plan branch through
  land.commit_index (the one helper a polish land uses too), so main fast-forwards to a matching spec/index.
  supervise.py's rebase takes main's copy when it stops only on spec/index or spec/INDEX.md; the plan_tests rerun
  after main moved regenerates them. tests/test_plan_land.py covers the branch commit.

## Plan lands gated, remote heartbeat, watchdog, 2026-11-10
Owner 2026-11-10 07:15: "Fix all of those permanently so those kinds won't happen again." Measured on the pilot project
(.overhaul/log.jsonl, 2026-11-09/10): a plan commit turned main red twice (23:08 stubs failed dup; the phase-10 stubs
failed proven tests and held every land 03:30-05:20), because plan commits ran only static checks; 5 `remote_offline`
in 13 min (05:57-06:10), all "timed out with no builder output", with no host-side trace to diagnose; 17 gaps of over
45 min between lands and 5 whole-build `stop`s, each found by the 30-min manager heartbeat or the owner.
- scripts/plan_land.py (new) `--repo R --branch B [--wt W] [--tests-only]`: on B merged with main, PLAN OK, dup and
  literals, then the proven acceptance tests the commit can break (rows whose test file it touches, land.py's
  footprint_rows of the modules it touches, every proven row for a file outside every module that is no spec/*.md and
  no acceptance file), batched with land.regression, CARGO_TARGET_DIR .overhaul/target/plan. `PLAN LAND OK|RED`.
- supervise.py: Exit-3 land_plan runs it (--tests-only) after the static gates; live rounds now run the static gates
  and it before taking .overhaul/lock (lands keep landing), and again under the lock only if main moved. Red: Stop,
  main never moves. overhaul-plan's SKILL.md: a planner moves main only at PLAN LAND OK.
- remote.py: the host streams the builder's events to stdout as they come (drive's run file fills live; before, the
  whole output came back at exit), writes <work>/logs/<id>.log (notes and a line per event) and <id>.hb every
  `heartbeat_s` (30) with a `remote-hb` stderr line. The laptop wrapper (relay) counts any line as life: none for
  `remote_idle_min` (5) kills the session and exits OFFLINE (host offline, requeue, no attempt). Any failure fetches
  the host log to .overhaul/runs/<id>-host.log. A host held by the watchdog (.overhaul/remote/<name>.offline) is
  refused at once.
- scripts/watchdog.py (new), a supervise.py thread every 5 min (`[harness] watchdog`, default on; `--once` by hand):
  starved (ready beside free slots 10 min, no build_start) -> reload request; no land_ok 45 min with rows landing ->
  stale lock removed or alert; free disk under `[limits] prune_at_gb` (80) -> incremental dirs quiet for 15 min
  pruned; a `stop` -> alert; a host offline twice in 30 min -> held 30 min. Each logs `watchdog`; unresolved ones go
  to .overhaul/ALERT.txt. A persisting breach repeats at most every 30 min (.overhaul/watchdog.json).
- tests: test_plan_land.py (8), test_watchdog.py (8), test_remote.py (+4: streamed events, host log, heartbeat,
  relay hang/heartbeat, hold), test_supervise.py PlanLandGate (2), test_live_replan.py (+1 live red).

## Builders outlive drive; disk never reaches the floor (pass C), 2026-11-10
the pilot project overnight 2026-11-09 22:25 -> 11-10 07:00 (log.jsonl): 73 of 248 builds were killed by drive restarts (every
code or config fix needed one), and the 40 GB `min_free_gb` floor blocked every local build.
- Local builds start detached (`[harness] detach_builders`, default true): CREATE_BREAKAWAY_FROM_JOB out of drive's
  kill-on-close job (memcap now sets JOB_OBJECT_LIMIT_BREAKAWAY_OK on it) into worker.py's launcher, which puts itself
  in its own job with the same `proc_mem_gb` cap and writes the builder's exit code to `<run>.rc`. A pid file
  `.overhaul/jobs/<id>.json` (pid, start, kind, out, rc, started, slot, attempt, model) is written per build. A job
  above drive that refuses breakaway: builders run attached as before (`detach_off`).
- A new drive re-adopts each live pid file as a running job (drivelock.Adopted, deadline from its own start, slot
  marker re-claimed, `build_adopted`), and kill_orphans spares adopted trees; dead ones go through the normal resume.
  A crash leaves detached builds running; Ctrl-C and `drive.py --stop` (new) kill them; `--stop --keep-builders` is
  the restart path.
- A job's or land's slot loses `debug|release/incremental` when it ends (deps stay); the disk guard prunes idle slots
  at `[limits] prune_at_gb` (default 80) with builds still starting, so the 40 GB floor is not reached.
- Tests: tests/test_detached_builders.py (a 12 s fake builder survives a drive crash and the next drive adopts it with
  one build_start; `--stop` kills it; launcher rc; Adopted; kill_orphans keeps adopted trees; prune_at and slot
  pruning). test_single_drive's bare driver gains `gating` (6 tests red on main 36a4f09).

## Router: files gaps widen the claim, missing capabilities and second BLOCKED-BY go to a plan fix, 2026-11-10
the pilot project overnight 2026-11-09 22:25 -> 11-10 07:00 (log.jsonl, runs/): of 248 builds, 16 went back to planning for a
file outside their `files` cell and 13 ended BLOCKED or "no committed change". Measured causes: all 12 visibility
files_gap and the review PLAN-GAPs named a file of the row's own module or a dep module; router.builder_text read only
single-JSON results, so on stream-json builds every thin reason ("no committed change", 112 events) was class `other`
and a charged retry (57 of 134 routed); a second BLOCKED-BY (R0519, R0801) and a BLOCKED-BY in the row's own module
(R0817, R0526) fell through to "no committed change"; capability gaps (R1002, R1005, R1031, R1033: the store cannot
add records) went to a one-shot depfix meant for bugs.
- files_gap for files of the row's own module or a module it depends on (ARCHITECTURE `Depends on:`): router.widen adds
  them to state `files_extra` (drive claims() and allowed_lists() read it), logs `files_widened` and resumes the build on
  its branch at once ("Retried at once: its files cell now also holds ..."), no attempt charged, once per file (a file
  already in the claim goes to a plan fix). Works for the visibility check, a review PLAN-GAP park and a BLOCKED-BY
  line on an own-module file. Files of any other module still go to a plan fix.
- New router class `missing_capability` (plan class): a BLOCKED-BY line with "can only", "cannot", "no way to", "does not
  support", "no <x> kind", "that adds a new", "is needed", ... and no stub marker. 11 of the pilot project's 55 BLOCKED-BY builds
  match, none a wrong result. Routed at once to a plan fix, never a depfix; plan-fix-brief.md option (4): one new row
  (a reserved id) for the owning module, its own failing acceptance test, ordered before the row, the row's deps name it.
- drive.blocked_by asks router.on_blocked first; a second BLOCKED-BY (its depfix spent) is a plan fix (missing_dep,
  "again after its dependency fix") instead of a charged "no committed change" retry.
- router.builder_text reads the last `result` event of a stream-json run. Fixture R0408 ("no revolve kind") is now
  missing_capability. Tests: test_router PermanentRoutes (8), test_drive blocked/widen (3).

## Feasibility check and work packet before the first build, 2026-11-10
the pilot project overnight 2026-11-09 22:25 -> 11-10 07:00 (log.jsonl): 248 builds started, 69 went back to planning AFTER a
builder spent 10-30 min: 16 needed a file outside the `files` cell, 13 BLOCKED on a capability no row provides, 8 real
timeouts on rows too big for one builder. Builders also explored: median 24 turns, 18 min, 940k tokens per build.
- scripts/feasibility.py: before a row's FIRST build (attempts 0, not a resume) one cheap agent call ([harness]
  feasibility_model, default sonnet; read-only lean flags from worker.py; prompt on stdin, fixed instructions first so
  calls share one cached prefix; DISABLE_PROMPT_CACHING* stripped; cache_read_input_tokens logged per check) gets the
  row, its acceptance test, its ARCHITECTURE section, the rows it may call, the exact commands and a grep map of main's
  definitions in its module and dep modules. It answers JSON `files`, `needs` (capability -> proven/dep row, `main`
  or MISSING), `fits` and a work `packet`. Cached in .overhaul/feasibility/<id>.json, valid while the row text and the
  blobs on main of its files cell, acceptance files and answered files are unchanged.
- A MISSING capability, a provider row neither proven nor a dep, a file outside the row's module and its dep modules,
  or fits=no parks the row needs-plan with router class `infeasible` and that exact evidence (route file, `routed`
  event; the plan-fix hint says add the capability row first, add the dep, or split) before any build. A file outside
  the cell but in its module or a dep module widens the claim: state `files_extra` (claims() and the allowed paths
  include it), event `files_widened`.
- Work packet: per file the symbol or line to edit after, the signatures to implement, the helpers to call (path::name
  with signature) and the test command. drive puts it under the build brief's title ("start here; do not explore
  beyond these files unless a test fails") and the first attempt runs with --max-turns [limits] packet_max_calls
  (default 20); a retry keeps the packet with the full builder_max_calls. Events `packet`, `feasibility_ok`.
- Checks run in daemon threads ([harness] feasibility_parallel, default 4; feasibility_timeout_s 300), up to 8 ready
  rows ahead of a free slot; a row being checked counts as busy, so the loop never waits and drive never finishes
  under it. A failed check logs `feasibility_error` and the build starts as before.
- `[harness] feasibility = true` default; false = old behaviour. A project with a custom worker_cmd and no
  feasibility_cmd has no agent to ask and skips it. `plan_validate.py --feasibility [ids]`: the same check for every
  planned row against HEAD for planners before a plan lands; a problem or a file the cell lacks is a PLAN FAIL line.
- tests/test_feasibility.py (fake agent command): parse/normalize, verdict, MISSING and too-big park before any build,
  widening into claim and brief, agent failure builds as before, off switch, cache invalidation on a main file or row
  change, prompt prefix and map, packet on top of the brief with the smaller --max-turns, retry budget,
  plan_validate --feasibility.

## One capability index, semantic duplicate gate (pass E), 2026-11-10
Owner 2026-11-10: builders must check an organized index of existing helpers before writing one; a textual dup check
let 4 private copies of app_core helpers through (`invalid` with swapped argument order, `bad_param`, `whole`,
`text_param`; briefs/manager-review-0822.md).
- scripts/index_api.py: `spec/index/<module>.md` per ARCHITECTURE.md module, every item (pub and private) as
  `path:line  kind name(signature) -> ret  // first doc line  [purpose: ..]`, and `spec/INDEX.md` (module -> items).
  Rust by rust_src's lexer (impl/trait owners, cfg(test) and fn bodies skipped), Python by ast, JS/TS by regex;
  deterministic. `--check` reports stale files, `--pairs N` lists the tree's strongest duplicate pairs.
- land.py regenerates and commits the INDEX with every land commit (and a polish land), one helper `stage_index`;
  the stacked-land same-tree check ignores the INDEX files. plan_land.py (pass D) should call
  `index_api.regen_and_stage(wt, mods)` before its commit once both are merged.
- Semantic duplicate gate (`index_api.semantic_problem`): each function the diff adds is scored against main's
  items: IDF-weighted purpose tokens 0.4, normalized signature 0.3 (parameter types as a multiset, return type;
  `String`=`str`), body identifiers 0.3; or by name: the same rare compound name, never for associated fns or a
  function returning its own file's type. Plan stubs (`todo!`, "not built") and sibling-convention names (the same
  name in 3+ files of one directory) are skipped. At `[harness] dup_semantic_min` (default 0.70; 0 off) drive.py
  sends the build back before the gate and review, naming `reuse <path::name>` (first time not counted, event
  dup_semantic), and land.py refuses the land.
- Threshold on the pilot project bae1ce5: the 4 review pairs score 1.00 (`invalid`), 0.75 (`bad_param`), 0.72 (`whole`), 0.71
  (`text_param`); 50 tree pairs at >= 0.70, all real duplicates on inspection (44 confirmed by blanked body shape
  >= 0.8 or the review, 6 by hand); the nearest non-duplicate is `parse_query` x2 at 0.689.
- Build brief: "Existing helpers you must reuse" with the ranked INDEX lines of the row's module and its
  dependencies (`[harness] index_top`, default 40, at most 1/8 of brief_max_tokens), the search command and the
  FAIL rule. Review brief: the same lines; C05 evidence cites the INDEX line checked for each new function.
- tests/test_index_api.py.

## pf-F: phase audits run, a verified duplicate fails review, 2026-11-10
- Phase audit (pilot: phase_audit = true, 0 phase_audit events in 3 days): a final polish that ended before the plan
  grew (st.polish status done) no longer blocks every phase audit; phases are scanned past the first unfinished one;
  a phase is also due after `[harness] phase_audit_every` (default 15) of its rows proven since its last audit (a
  "lands" audit locks only what its fixes edit, so builds go on beside it); a done audit re-arms on the next trigger;
  event phase_audit on start. Tests: test_phase_audit AppSettings.
- A verified C03/C05-class duplicate NO always fails review (was: "recorded as plan gap" and passed, 20 in the pilot project's
  log). One only another module can clear becomes a plan gap AND depfix-dup-<id> to that module; the function waits
  without spending an attempt, then retries with the NO. Retry NOs name the existing item to reuse (`other`).
  Tests: test_drive dedup_verified units, last-attempt dup now fails.

## Periodic gates act again, 2026-11-10
the pilot project 2026-11-09/10: 55 periodic_red, last bisect 2026-11-09 09:07, nothing since. A culprit, once found, stood while
the gate stayed red; one depfix per gate was allowed ever (gpu's failed to land on a memory-cap flake, so gpu never got
another); a culprit commit that was not `land F:` (`S09: use ...`) was the owner's; a gate whose command could not run
(linux, exit 127, a Windows path handed to bash) was treated as a code red.
- periodic.py: every red run is bisected again unless its depfix is in flight (or it has no green to bisect against),
  and the culprit's module gets one depfix per red run (`depfix-periodic-<gate>`, then `-2`, `-3`), up to
  `[gates.periodic] depfix_max` (default 3) while the gate stays red; then the owner line. The count resets on green.
- The culprit is the function of a `land F:` or `F: ...` commit, else the module that owns its first changed file.
- Config reds (exit 126/127, `command not found`, a Windows path in bash): state "periodic" config, a `gate_config`
  owner line in the verdict, never bisected, no depfix, not green. Unavailable (exit 75) unchanged.

## Retry memory, 2026-11-10
Gap 22 (overhaul-trial briefs/gaps-vs-owner-orders.md): a retry was a fresh session on a branch reset to main, with
only the failure reason. Now a retry continues the failed attempt:
- after_build keeps the builder's final message (state `last_summary`, last 1500 chars).
- start_build on a retry (attempts > 0, a last_reason, not a resume) puts a `## Retry: attempt N-1 failed` section at
  the top of the brief (template `{{retry}}`): the exact failure (gate tail or verified review NOs, as last_reason),
  attempt N-1's final message and `git diff --stat main...fn/<id>` (capped at 30 lines).
- The builder keeps its branch work: keep_branch commits a killed builder's leftovers, keeps fn/<id> and merges main
  into it. It starts from main instead (and says why in the brief and the `build_start` event) when the attempt left
  no commits, changed protected files, was stacked on a dep no longer in the stack, or no longer merges with main.
- tests/test_drive.py: attempt-2 brief carries attempt 1's failure, summary and diffstat above the function, and the
  retry commits on top of attempt 1's commit.

## Write limits per worker, 2026-11-10
Pi-harness gap 23: nothing capped a builder's writes until the post-build visibility check and the review.
- scripts/write_guard.py: a PreToolUse hook (Edit, Write, MultiEdit, NotebookEdit) that refuses, exit 2 with the
  allowed list, a write outside the worktree (temp dir excepted) or to a path in neither `allowed` (claim + unit-test
  dirs) nor `visibility` (rest of the module, deps' modules) of `.claude/write-limits.json`. No limits file: allows.
- drive.py writes the limits before each build and conflict pass (limit_writes) and installs the hook beside the lint
  hook; remote.lint_hook is now the one settings writer (laptop and host), clears stale limits on a fresh worktree,
  keeps the limits file out of git, and a remote build carries the laptop worktree's limits to the host.
- in_paths moved to write_guard.py (drive.py imports it). Bash writes stay covered only by the post-build checks.

## Stacked starts, 2026-11-09
Owner 2026-11-09: 40 slots, at least 10 functions/h, prove it. rate_sim.py (overhaul-trial; the pilot project's real dependency
graph and 58 measured cycles, briefs/rate-proof.md): with only proven deps the rate is width-bound at ~7.5/h whatever
the slots; letting a dependent start once its dep's branch has passed review (dep-at 0.5-0.7) gives 14.5-15.8/h at 40
slots with the cycle-time fixes.
- `[harness] stacked_starts` (default false), scripts/stack.py: a planned row is READY when each blocking dep is proven
  or `landing` (review passed, queued, landing or held on a main-flake fix). start_build merges main and then each such
  fn/<dep> in plan order into the fresh worktree, records `stacked_on` {dep: sha} and tells the builder "Built on
  unlanded deps: ...; do not edit them". A dep branch that does not merge logs `stack_conflict` and the row waits for
  its deps to land (`no_stack`).
- Land order: pump_land skips a queued row until every dep it stacked on is proven, then checks each recorded sha is
  on main (else `stack_reset`). When a dep lands, each queued dependent merges the new main in its worktree (no
  rebuild). When a dep leaves `landing` any other way (land failed, conflict pass, rebuilt, parked), every row built on
  it (and, in turn, on those) is killed if running and goes back to planned with no attempt counted (`stack_reset`).
- Review, the build checks (no change, protected files, visibility), plan-gap and footprint checks, and the land
  footprint diff a stacked row against main + its dep shas (a merge-tree commit), so a reviewer never sees a dep's code.
- `stacked` event per stacked start naming the deps; verdict `stacked N (R reset)` and a dash tile.
- tests/test_stacked.py: start on a reviewed dep, review diff without dep code, dep lands first then dependent (unit and
  a drive run), dep land fails -> stack_reset cascade, dep landed another sha -> reset, stack conflict waits.

## Remote builders, 2026-11-09
Owner 2026-11-09: "we have 2 computers... USE THEM." Measured on the pilot project: 2 lands/h, against the harness's expected
4.3/h with 13 laptop slots; every builder, review and test ran on the laptop and the desktop (16 logical CPUs) ran only the GPU
gate.
- remote.py (new) and `[harness.remote]`: build slots on a second machine on top of max_parallel. A remote build is one
  local process drive spawns like a builder (so its timeout applies): push the start sha (refs/remote-builds/<id>) and
  main, ssh `python -` with this file plus the job (no remote-shell quoting; cmd or sh alike), where it ships the
  harness scripts the brief names, makes the worktree on fn/<id>, maps laptop paths in the brief, runs the same builder
  command with the slot's CARGO_TARGET_DIR and the laptop repo's git identity, commits leftovers; then fetch fn/<id>
  into the laptop worktree. Review, gate and land are unchanged.
- An unusable host exits 75: `remote_offline` event, host offline for offline_min (10), function requeued with no
  attempt counted. No CLAUDE_CODE_OAUTH_TOKEN on the host fails in about 2 s with one line; a builder refused by the
  host's account (weekly limit, bad key) is the same. A timeout or drop kills the slot's tree on the host by pid file
  (checked on the desktop: killing the local ssh left the builder running; the kill job ended it).
- drive.py: `build_start ... host=<name>`, state `host`, local-slot counting; dash.py shows `on <host>` and a tile.
- Checked on the desktop with a scratch repo: build round trip 8-22 s overhead, brief and env mapped, fetch back.

## Lean workers, 2026-11-09
Measured on the pilot project (24 h to 16:48): the first API call of every worker session carried 34.6k to 37.9k tokens
(median 37.5k) of fixed context before the worker read anything: the coordinator's global CLAUDE.md, auto-memory,
the skills list and every MCP server's tools. That fixed context times each session's calls was 48% of the
1,455 M replayed context tokens. A GPU gate's ssh also hung a worker for 43 min unseen, because drive.py only
waited on a blind subprocess with a flat 30-min deadline.
- worker.py (new): lean flags for every claude worker drive.py starts (builder, conflict, reviewer, verifier,
  polish fix, polish and arch audit) and for supervise.py's plan-fix, integrator and proof-check agents:
  `--tools` by role, `--mcp-config '{"mcpServers":{}}' --strict-mcp-config`, `--setting-sources project,local`
  (the worktree lint hook still loads), `--disable-slash-commands`, env CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 and
  CLAUDE_CODE_DISABLE_AUTO_MEMORY=1. A flag the installed `claude --help` does not list is left out. A custom
  worker_cmd is unchanged. Measured on a scratch clone of app-rebuild, opus, the same edit + `cargo build -p
  app-core` + commit brief: first-call context 36,279 -> 7,537 tokens (-79%), whole session 190k -> 32k
  tokens, 35 -> 6 tools, 2 -> 0 MCP servers, 80 -> 0 skills and commands; cache_read non-zero from call 2 on
  (7,535, 7,710, 8,284). The worker still edited, built and committed.
- drive.py runs claude workers with `--output-format stream-json --verbose` and reads each run's events as they
  arrive (worker.Stream): `.overhaul/runs/<run>.progress` holds the last event age, turns, tokens so far, first-call
  context and last tool. A worker with no event for `[harness] worker_idle_min` (default 10, 0 = off) is killed
  and logged as a `timeout` event naming its last tool (e.g. `last tool Bash: ssh gpu-box ...`); the builder's
  retry reason says so. builder_timeout_min stays as the hard cap.
- read_result reads the stream's final `result` event (the same object `--output-format json` wrote); a stream
  killed before it gets its tokens and turns counted from the stream. dash.py and verdict.py read log.jsonl only
  and are unchanged; the new `timeout` event is additive.
- Tests: tests/test_lean_workers.py (9): the lean flags on every worker kind, tools by role, a missing flag left
  out, lean env only for lean commands, worker_idle_min from overhaul.toml, a stalled fake stream killed with its
  last tool named, a finished stream never stalled, the idle clock, and a stream-json toy run that lands.

## Builders prove before DONE (throughput pass B), 2026-11-09
Measured 2026-11-09 on the pilot project (log.jsonl): 18 of 49 lands failed, mostly regressions of proven tests
(s15_occurrences, s21_cpu_culling) and "test failed on merged tree"; 37 of 118 reviews failed, almost all C05.
- land.py: `footprint_rows(arch, rows, mods, fid)`, the regate's footprint rule, now shared with drive.py.
- build-brief.md: a "Proven tests your change can break" section with the exact batched commands of every proven
  test in the function's footprint (over its allowed paths), and a C05 section (`git grep -n`, dup, literals); rule 6
  makes own acceptance, the footprint tests and the dup check pass before DONE; a proven test it cannot keep green
  inside its paths is a BLOCKED-BY.
- drive.py pre-review gate: after the function's own acceptance, the footprint of its real diff runs batched on its
  slot (event `footprint`); a red test fails the attempt `regression before review: proven <row> <test>` with
  `.overhaul/runs/<id>-footprint.out`; a [tiers] test reruns alone up to 2 more times; a test red on clean main
  too is skipped (`footprint_main_red`); a timeout is left to land. `[harness] pre_review_footprint` (default true).

## Restart keeps work, disk guard, 2026-11-09
Measured on the pilot project 2026-11-09 (log.jsonl): 324 build_start, 237 build_end; 87 builds never ended, because every drive
restart turned building/review/landing back to planned and `worktree add -B` reset fn/<id> to main. Z: then filled to
0 GB from 20 slot target dirs of ~10 GB each and ENOSPC killed drive at 19:21.
- drive.py resume: on start a function left building, in review or landing (or marked by abort()) whose fn/<id> has
  commits ahead of main resumes at its stage: review and landing go straight back to review and the land queue,
  building restarts the builder on its own branch and worktree (leftover edits committed first; the brief says
  "Resumed"; resumed builds start first). Only a branch with no commits starts over. Event `resume`.
- drive.py disk guard: `[limits] min_free_gb` (default 40, 0 = off), checked before a build start and every cycle.
  Under it, cargo's incremental dirs under .overhaul/target are deleted oldest first, never a running job's or land's
  (`disk_pruned`, GB freed); still under, no build starts (`disk_low`; state.json `disk_low`, a verdict red).

## Live re-plan, 2026-11-09
Measured 2026-11-09 15:07 CST on the pilot project under supervise.py: verdict "rate 1.7/h of expected 1.8/h (slots 3, build
10.3m, 10 builds/land)". 7 functions sat needs-plan and most of 79 planned rows depended on them, so only 3 slots could
run; supervise.py ran a plan-fix round only when drive.py exited 3, and drive kept running while lands trickled.
- supervise.py: drive.py runs as a child; every 60 s, needs-plan functions with no plan fix in flight get a live round
  (same agents and integrator, ids L1, L2...): `plan_validate --run` on its branch, then under `.overhaul/lock` a rebase
  onto main, PLAN OK and a fast-forward, then `.overhaul/requests/reset-<id>` (or `reload-<round>`). One round at a
  time; one live try per function per reset count; a drive exit 3 waits for the live round, and one that landed reruns
  drive without using an Exit-3 round. `.overhaul/supervise/round.json` names the round in flight.
- drive.py: applies reset requests at the next cycle boundary like `--reset` (event `reset_applied`; a third is refused,
  `reset_refused`), re-reading the plan on main first (new and changed rows, no restart; `reload_refused` and no retry
  on the same sha if plan_validate static fails).
- verdict.py: the line shows `needs-plan N (round in flight: ids)`.
## Failure router, 2026-11-09
Measured on the pilot project: 7 lands since 8 AM (0.85/h) against a 10/h floor; 32 failed attempts since 12:34 PM: 8 review
failed, 7 acceptance red after merging main (several really files-cell gaps or oversized 1M rows), 6 timing/flaky tests
on main, 3 builder made no change, 2 outside files cell, 2 builder timed out, 1 contract defect, 1 plan gap. The verdict
showed an expected rate and a bottleneck stage, but nothing classified WHY attempts failed; the systemic detector needs
one normalized reason 3 times and never fired; the manager classified by hand, hours late.
- router.py (new): every failed attempt (drive.fail and drive.park: needs_plan, land_fail, review_fail, builder and
  land timeouts, failed dependency fixes) gets one class from its reason and, for a thin reason ("no committed
  change", "acceptance red"), from the builder's last output: files_gap, missing_dep, contract_defect, main_flake,
  load_flake, oversized, review_quality, other. Event `routed` (`class=<c> -> <route>: <evidence>`); rolling 60-min
  counts in `.overhaul/router/router.json`. `py -3 router.py --repo R` prints the last hour's classes.
- Routed at once, not at Exit 3: a plan class parks the function needs-plan with the class and evidence in its
  reason and writes `.overhaul/router/routes/<id>.json`; supervise.py, while drive runs, gives each routed function
  a plan-fix agent (class and evidence in the brief's mode line; oversized means split), one route per function, at
  most `[harness] plan_fix_parallel` at once, the integrator when more than one fixed, lands the plan under
  `.overhaul/lock`, and writes `.overhaul/requests/reset-<id>` (live-replan's request file). Until drive consumes
  requests itself (live-replan), supervise applies them with `drive --reset` when drive exits 3, then drives again
  without an Exit-3 round. With live-replan's live rounds present the router's round steps aside and the live round
  reads the class from the reason. main_flake: drive's existing fix packet to the owner module, plus lands of queued
  rows whose footprint reruns the test (same module, or a changed file in its module or the test file) are held
  until that fix settles. load_flake: no attempt charged, the land requeued (at most 2 per function).
- verdict.py: `failures` in verdict.json (counts per class, top class, a human line), ` failures N top <class>` on
  the VERDICT line, and a red when one class is over 30% of at least 3 failures in the last hour, in words: "most
  failures: builders cannot edit a needed file (5 of 9)". An older log without `routed` events is classified from its
  raw failure events, one per function per 2 min. dash.py shows the line.
- On the pilot project's log for 12:34-16:20 (raw): 30 failures: other 7 (regressions of proven rows the branch caused, empty
  builder output), review_quality 6, oversized 5, files_gap 4, missing_dep 3, main_flake 3, contract_defect 2.
## Single drive, 2026-11-09
Measured on the pilot project: two supervise.py + drive.py pairs ran on the same repo at once (a relaunch while the old one was
alive). They overwrote each other's .overhaul/state.json (manager resets "did not stick") and handed the same
.overhaul/target/slot-<k> to two worktrees, so a test ran a app.exe built from another worktree and reported a false
"acceptance red" (R0422). Builders started by an earlier drive kept running after that drive was killed.
- drivelock.py (new): `.overhaul/drive.lock` with pid + process start time, created exclusively and checked against the
  live process table (a dead or reused pid is stale and taken over). supervise.py and drive.py take it first; a second
  start exits 1 at once naming the running pid. drive.py started by supervise.py runs under its lock
  (OVERHAUL_DRIVE_LOCK; builders and plan-fix agents never get it). --reset/--mark-proven/--repolish refuse while
  another drive holds it, pointing at `.overhaul/requests/reset-<id>` when live re-plan is in drive.py, else at the pid
  to stop.
- No orphans: memcap.cap_self(gb, kill_on_close=True) makes one Job Object with both limits (memory cap and
  JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), so killing supervise or drive kills its builders, reviewers, lands and their
  cargo/test processes. At start drive kills leftover processes whose command line names this repo's .overhaul/wt or
  .overhaul/target (by pid, taskkill /T; event orphan_killed).
- Slots: drive persists the fid -> slot map in state.json (`slots`), checks it at start (a slot given twice or held by
  another live drive is dropped, event slot_dropped), and marks each slot dir (.overhaul-slot: drive pid/start and job).
  A slot another live drive holds is never handed out. Before a job's acceptance runs, a slot last built by another job
  is rebuilt (`[commands] build` when set); a red whose slot changed hands during the run, or whose cargo `Running`
  binary is outside the job's slot dir, is rebuilt and run once more, never reported red (event slot_rebuild).
- tests/test_single_drive.py: fake process table, stale and reused-pid locks, double start of drive/--reset/supervise
  as real processes, orphan matching, a real Job Object kill, slot persistence, reuse and the rebuild-not-red cases.

## Supervisor, 2026-11-09
Measured on the pilot project vc5: the build sat at 44 proven for 4+ hours. drive.py was fine; everything around it was run by
hand and failed: a bash launcher ran ONE serial headless manager per exit 3 (25+ min, one function at a time);
planners and managers ran `plan_validate --run` and 1M-fixture tests outside drive's memory cap (30 GB processes,
three Claude Code low-memory reaps); `memcap.py 12 -- bash` picked WSL bash and `-- claude` was not found, so
relaunches silently ran nothing; `plan_validate --run` failed on timing tests that pass alone. The parallel
plan-fix + integrator flow done by hand that day fixed 9 functions in ~6 min.
- supervise.py (new): the one launcher. It calls memcap.cap_self first, so every child is capped at
  `[limits] proc_mem_gb`; runs drive.py in the foreground; exit 0 runs the blind proof-check (only when every
  non-deferred row is proven) and stops; exit 3 runs one Exit-3 round and drives again (`--max-rounds`, default 12);
  any other exit runs drive once more, then stops with the error line. One line per step in
  `.overhaul/supervise.log`; it writes nothing outside `.overhaul/`. Exit 0 done, 4 proof not all REAL, 3 rounds
  used up, 1 error.
- Exit-3 round, parallel: one `claude -p --model opus` plan-fix agent per needs-plan function at once
  (`[harness] plan_fix_parallel`, default 12; `templates/plan-fix-brief.md`), each in its own worktree on
  `plan/fix-<id>` with 5 new ids reserved after the highest id, so splits never collide. One integrator
  (`templates/plan-fix-merge.md`, `[harness] plan_merge_model`, default sonnet; skipped for a single fix)
  cherry-picks the branches into `plan/fixes-r<round>` with the phase cap kept. supervise.py checks PLAN OK on it,
  fast-forwards main, runs `plan_validate --run` once and `drive.py --reset` for each fixed id still a row. A function
  with two plan fixes is never reset again: its agent must replace it with new ids (supervise stops if it did not).
- plan_validate.py --run: a proven acceptance that fails reruns ONCE alone, serially, before it counts; a pass then
  is a `flaky under load` note on stderr, only a second failure is a PLAN FAIL (`settle_flaky`).
- memcap.py: `which`/`resolve` find child programs like a shell: on Windows `bash` is Git Bash (from
  `git --exec-path`, else Program Files), never System32 or WindowsApps bash.exe (WSL); a bare name tries .exe, .cmd,
  .bat, so `claude` is the npm shim or claude.exe. `memcap.py GB -- cmd` exits 127 with `memcap: error: cannot find`
  instead of running nothing.
- Every headless claude supervise.py starts (and drive.py's, through the environment) gets
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`.
- tests: test_supervise.py (fake drive exit codes, fake claude, fake plan_validate; two needs-plan rows that would
  split into the same id).

## Main red, systemic failures, throughput tripwire, 2026-11-09
- Measured on the pilot project 2026-11-09: from 11:30 the phase 4-5 plan commit left main failing dup_blocks (three kernel stubs repeating one Params struct). Every build then failed "dup failed in the worktree after merging main, before review", each counted as that function's attempt, functions went needs-plan and nothing landed for hours. Before that, depfix passes kept ending "builder left no committed change" (53 dep_fix events). drive.py and verdict.py never said "main is red" or "the same failure is hitting every function"; the manager found it by hand hours later.
- Main red (scripts/mainred.py, hooked into drive.py fail/launch/pump_land/depfix_settled/blocked_by/finish): a whole-tree check (test, lint, dup, literals, shape, cycles, entry_lint, extras) failing in a worktree after merging main, or at land, is rerun on clean main (cached per main sha). Red there too: event `main_red`, the attempt is not counted, the function waits (before review, then goes to review; or at landing, then lands), new builds and plain lands hold, and main gets one fix: exit 3 `needs-plan: main red in plan stubs: <check> <files>` when every failing file was only touched by plan/m0 commits, else one depfix-main-<check> to the module owning the first failing file. Green again: event `main_green`, everything resumes.
- Systemic: 3 different functions failing one normalized reason (ids, paths after the first, numbers and backticked commands stripped) within [harness] systemic_window_min (default 30, 0 = off) log `systemic`; drive checks main for that check and, if main is green, exits 3 `needs-plan: systemic <reason>`.
- Dead depfix: a second "builder left no committed change" depfix for one owner module in the window parks the waiting function at once as `plan gap: <blocked-by text>` without spending attempts, and later BLOCKED-BY lines on that module park the same way without a depfix.
- verdict.py: `main red: <check>` is the top red with its action; `systemic: <n> functions ...` while in the window; the line shows `rate N/h of expected E/h (slots S, build Bm, B builds/land)`, where expected = min(slots x 60 / median build minutes / rolling builds per land, 60 / median land minutes) and slots is max_parallel capped by the ready functions that can build at once (module rule, files cells). `rate red` when the last 60 min landed under half the expected rate or under [harness] min_rate_per_hour (default 0 = off) while builders ran, naming the stage that costs most (idle slots, needs-plan, blocked on deps, rework builds per land, landing queue). Tests: tests/test_main_red.py.

## Land priority and tier reruns, 2026-11-09
- Measured 2026-11-09 13:00 CST on the pilot project with 16 builders running: S123 passed review, then failed at land with
  `regression: proven S02 tests/acceptance/s02_bench.rs::test_s02_stats_and_bench_record fails`, a timing benchmark
  that passes alone in 2.7 s; plan_validate --run failed the same way on S02/S06/S12/S15 under load. Timing tests in
  a [tiers] glob rerun at land when the footprint touches their module, so under load they rejected most lands.
- priority.py (new; Windows creationflags and ctypes SetPriorityClass, a no-op elsewhere): drive.py starts builders,
  reviewers, fix agents and probes (slot_env work) at BELOW_NORMAL, and their checks inherit it; land.py, the
  pre-review gate (whole-tree commands, cycles, the function's acceptance) and periodic gates run at NORMAL; land.py
  sets itself NORMAL and runs its acceptance batch, reruns and main-flake reruns at ABOVE_NORMAL.
- land.py: a proven test inside the footprint that matches a [tiers] glob and fails reruns alone, serially after the
  batch, up to 2 more times (TIER_RERUNS) before it counts as a regression; a recovery appends `tier rerun passed:
  ...` to land.out and prints it (rerun output in land-tier.out). Non-tier proven tests keep the old rule.
  Tests: scripts/tests/test_priority.py (fake Popen creationflags, a fake flaky tier test, an end-to-end land).

## Phase audit, 2026-11-09
- Owner requirement 2026-11-09: after each phase, a reality check that the whole platform still follows best coding
  practice and the architecture stays clean, organized, with no slop and no duplicate functionality in different
  areas. the pilot project ran with `phase_barrier = false` for throughput, which also turned off phase_polish, so no per-phase
  audit ran.
- `[harness] phase_audit` (default true, independent of phase_barrier): when every row of phase N is proven, drive.py
  runs phase N's polish (plan gaps, probes of the modules it finished, checklist rounds scoped to its modules, fixes
  landed by land.py --polish) beside the later builds. The modules it covers (state `phase_polish[N].locked`) and every
  module a queued or running polish or arch fix edits start no new build until that work lands; a fix waits for builds
  in flight in its modules; a re-check round audits only the changed files of its modules; a raised count is not
  reverted beside builds (a revert would drop their lands). With the barrier and phase_polish on, nothing changes.
- templates/arch-audit.md: one blind Opus reviewer (audit_model) beside polish round 1 (phase and final) reads
  ARCHITECTURE.md, every module's public API and the code in scope and answers A01 same capability in two modules (by
  behaviour), A02 reaching around the owner's API, A03 [P0] layer violation, A04 shape limits and god files, A05 slop,
  each NO with both locations. Its blocking NOs join round 1's checklist NOs (state `arch`), are verified the same way
  and go to one fix per module; A01/A02 route like C03/C05: the caller gets the dedup, the owner's own fix first.
- Every `[harness] arch_audit_every_lands` (default 25, 0 = off) proven functions, the arch audit runs over the whole
  tree mid-phase (state `arch_sweep`, files `.overhaul/polish/arch-sweep-<n>*.json`, fixes `arch-r<n>-<module>`), never
  beside a phase or final polish.
- verdict.py: `phase N audit: V open` on the line (dashboard); an ended phase audit with verified P0/P1 left, or a failed
  arch audit, is a `phase-audit` red. Tests: tests/test_phase_audit.py.

## Main guard, 2026-11-09
- Per commit, not per range: a commit whose subject starts with `plan` or `m0` may also add code (new files,
  added lines: the stubs and module skeletons overhaul-plan writes), never change or delete an existing line.
- guard/reference-transaction, installed by drive.py into the repo's git hooks at every start (shared by all
  worktrees): a ref update to main outside the harness is refused unless main moves forward and changes only spec/,
  tests/acceptance/, tests/property/, overhaul.toml, .github/workflows/ or dash/. Commits, ff-merges, `push .`,
  update-ref, reset, `branch -f` and deleting main are all covered. drive.py and land.py set OVERHAUL_HARNESS;
  slot_env drops it, so builders, polish agents and their checks cannot move main either. Reason: on 2026-11-09 a
  coordinator side agent fast-forwarded code onto main outside land.py. Tests: tests/test_main_guard.py.

## Gates and memory cap, 2026-11-09
- periodic.py: each gate keeps its own green (state `green: {gate: sha}`; an older state seeds it from last_green
  and from each gate's latest green run in log.jsonl). A red gate bisects over the lands since its own green, gates
  one after another, so one gate's red (or a never-green gate) no longer blocks another's bisect. A gate still red
  keeps the culprit found before instead of bisecting again every run.
- periodic.py ci: when the run failed and no job ran a step, the job annotations (`gh run view`) are read; jobs
  GitHub never started (billing, spending limit, unsupported runner) print `ci: unavailable: <reason>` and exit 75.
  periodic records such a gate under `unavailable`: never bisected, no depfix, not green. verdict.py shows it as an
  owner line (`parity gate unavailable: ...`). No threshold changed and no runnable gate is skipped.
- periodic.py: per-gate cadence. `every_lands` and `every_min` may be tables (`default` plus gate names), e.g.
  `[gates.periodic.every_min] parity = 10080` for a weekly paid CI gate. A gate with its own cadence runs only on the
  keys it names, and at the end once, only when every function is proven (once per plan size, state `finish`).
  Lands and run times are counted per gate (state `since`, `ran`); last_green moves only on a run of every gate.
- memcap.py (new): `[limits] proc_mem_gb` (default 12, 0 = off). drive.py (and land.py run by hand) put themselves
  in a Windows Job Object with JOB_OBJECT_LIMIT_PROCESS_MEMORY, so every process they start is capped; a process over
  the cap fails its allocation instead of starving the machine. Failure reasons with an allocation failure in the
  output (builder exit, pre-review gate and acceptance, land commands, periodic gates) start
  `process memory cap N GB hit`. ctypes only; nothing on other systems.
- tests: test_gates_memcap.py.

## Pass E: polish converges, 2026-11-08
- drive.py: visibility-only edits (pub / pub(crate) / export / a re-export of an existing item) are also allowed in
  the modules the fixing module depends on (ARCHITECTURE.md `Depends on:`), for builders and polish fixes alike;
  drive.py refuses any other change there before review.
- drive.py: a cross-module duplication issue (C03/C05) goes, as one fix, to the module that depends on every other
  one it names (the caller), with a note to export the owner's copy and import it; when the owner has its own fix
  that round, the owner's fix starts and lands first (`polish_order` log line).
- drive.py: a round fix that fails its review carries its verified NOs into the next round's fix brief for that
  module (state `failed_nos`).
- drive.py: polish fix rounds default and cap 3 (was 2); `[limits] fix_retries` (default 2, was a fixed 1).

## Pass C4: per-phase polish and visibility edits, 2026-11-08
- drive.py: deferred rows are out of the current plan; polish, probes and the verdict no longer wait for them (C3
  made polish wait, so a rolling plan would never polish).
- drive.py: per-phase polish (`[harness] phase_polish`, default true, with the barrier): once every function of
  phase N (not the last) is proven, phase N's plan gaps, the probes of the modules it finished and up to
  polish_rounds audit/fix rounds scoped to its modules run before phase N+1 starts; state `phase_polish.N`, files
  `.overhaul/polish/phase-N/`, briefs `polish-audit-pN-<round>.md`. The final whole-tree polish still runs and takes
  only the gaps no phase pass took.
- drive.py: a builder may make visibility-only edits (pub / pub(crate) / export / a re-export of an existing item)
  in other files of its own module; the briefs say so, drive.py refuses any other change there before review
  (visibility_only on the `git diff -U0`) and the review checks it.
- tests: test_harness_c4.py; the TestBudgets timeout test has an 18 s timeout and 30 s kill waits under load.

## Rust plan and land path, 2026-11-08
- rust_src.py (new): a stdlib Rust lexer (comments dropped, literals as one token) with fn spans, #[test] flags,
  calls, `#[cfg(test)]` and `proptest!` spans.
- entry_match.py: Rust acceptance tests are matched against cli/http entries; new `lib: <crate>::<path>::<fn>` entry;
  a CLI row whose .rs tests never run the built binary (`CARGO_BIN_EXE_` / `cargo_bin(`) is a problem.
- plan_validate.py: acceptance may be `tests/acceptance/<f>.rs::<test>` (a `#[test] fn`), each .rs file a root
  Cargo.toml `[[test]]` named by its stem; .rs stubs call `todo!()`/`unimplemented!()`; a clippy lint needs
  `-D warnings` and `--all-targets`; cargo lint-green gets 1200 s; no conftest.py for an all-Rust plan; property tests
  are 1 to 3 `#[test]` fns in `proptest!` in tests/property/test_<id>.rs; --run fills `{stem}`.
- land.py/drive.py: the acceptance template takes `{stem}`; the build brief shows the gate's exact commands; the Rust
  probe hands mutate.py the module's `#[cfg(test)]` files, `<path>/tests` dirs and .rs property files.
- anchors.py: every `tests/**.rs` file is an anchor; `property_file(fid, ".rs")`. Python behaviour unchanged.

## Rust probe, 2026-11-08
- mutate.py: when every --paths entry is Rust, the probe runs cargo-mutants on its own temp copy (never --in-place),
  samples --max-mutants of the listed mutants with --seed and runs only those; --tests map to cargo test targets
  (test files and dirs, src/ adds --lib, other words are name filters). Same JSON as Python plus "unviable" (mutants
  that do not compile, left out of the score). A red baseline reads proptest "minimal failing input" and panic lines.
  CARGO_TARGET_DIR is kept per repo under the system temp so reruns reuse compiled dependencies; the workspace's own
  packages are cleaned first, since the copy keeps source mtimes and cargo would reuse the last mutated build.
  Exit 3 when cargo-mutants is missing. Python paths are unchanged.

## v3 trials 7-9, 2026-11-08
Trials 7 and 8 stalled at 3/21: F02, which 16 functions waited on, parked over faults no F02 builder could fix.
- plan_validate: an acceptance test that drives another row's entry must wait on that row's behaviour (F02's test ran
  F05's `stock price`); lint must be green on the plan tree, so a manager plan fix cannot turn main red.
- drive: the pre-review gate runs the function's own acceptance (saved to runs/<id>-acceptance.out), so a red test
  no longer costs a review and a land; retries grow by one per 5 waiting functions (max +2); dedup-only verified NOs
  on the last attempt land and go to plan-gaps.
- drive: BLOCKED-BY (build brief rule 9). Trial 9's F02/F08/F09 failed on a core store-lock and money bug outside
  their paths; the owning module now gets one dep fix and the function rebuilds free.
- drive: a module below its mutation floor is mutated again after each landed probe fix (2 passes max); trial 7's
  verdict read the 72% from before the fix.

## v3 gap, 2026-11-07
Pass 2: a verified blocking NO of a dedup item (DEDUP_IDS: C03, C05, C06, C07, C08) tied to a PLAN-GAP passes the function and goes to plan-gaps.jsonl; only a behaviour NO parks it. The probe and polish fix retry count is kept in state.json.
Trial 6 lost 5 functions to needs-plan over PLAN-GAP lines about shared constants (F06's had 0 blocking NOs and
said "Optional"), and threw away probe-core's fix of 31 mutation survivors over one verified P1. Now a PLAN-GAP goes
to needs-plan only when it is tied to a verified blocking NO (its id or file named in the gap, or the NO itself says
PLAN-GAP or outside the allowed paths) on a diff that stayed inside them; otherwise the function passes or retries as
usual and the gap goes to .overhaul/plan-gaps.jsonl (event plan_gap). After the build and the probes, the gaps run as
ONE cross-module fix pass (polish-gaps, event plan_gaps) that may touch every module they name, alone, before polish
round 1. A probe or polish fix whose review has verified blocking NOs gets one retry pass on its branch carrying the
NO list, reviewed under the round rule, before it fails.

## v3 probe, 2026-11-07
mutate.py: a stdlib AST mutation tester (comparisons, boundaries, arithmetic, booleans, returns, raises), one
subprocess per mutant on a temp copy, at most [probe] max_mutants (40). drive.py runs it once a module's functions are
all proven (event probe_mutation); below [probe] mutation_floor (0.9), or with a property counterexample, the
survivors go to ONE fix pass for that module, reviewed and landed like a polish fix (event probe_fix); polish waits
for every probe. land.py rejects a branch that modifies, renames or deletes a test file from the plan commit
(anchors.py). Builder worktrees get a .claude/settings.json PostToolUse hook (lint_hook.py) that lints each edited
file and returns failures to the builder.

Why each rule exists, newest first. Full v1 history: `git log -- skills/overhaul-build` (71 commits, 2026-11-05 to 2026-11-07).

## v3 speed and conflicts, 2026-11-07
Trial 4's floor was the deps chain (29.8 of 41.7 min) and serial lands (48 s each). drive.py now starts a function
once its `behaviour` deps land; `stub` deps never block (the stub is on main). The file-footprint lock stays. After a
build (and after a conflict pass) drive.py merges main into fn/<id> and reruns the gate ([harness] pre_review, default
land.py's whole-tree commands) before review; a merge conflict there goes to the conflict-fix pass. The build brief
tells the builder to do the same before handing back. Lands whose footprints (claimed plus changed files) do not
overlap run at once ([harness] max_lands, default 3): land.py --stack gates outside the lock on main + the in-flight
branches + its own, waits for them, then commits under the lock with no second gate when exactly the stacked
functions landed; otherwise it regates on the new main, and a failed stacked gate retries as a plain land. main only
fast-forwards, and only to a tree the gate passed.
## v3 a fixed checklist with verified NOs is the bar, 2026-11-07
"A blind open audit scores 10/10" has no fixed point: each pass finds new things, and no source uses it as an exit
condition. The bar is now measurable (V3-DESIGN.md, "The bar" 4 and 5).
- `references/checklist.md` v1: K1-K4 contract items plus C01-C29 from the quality standard, each yes/no with a
  severity (P0, P1, nit) and how to decide it.
- Review answers the checklist as JSON and lists every NO at once; a verifier (`verify-brief.md`) must reproduce each
  blocking NO with a failing test or an exact line and input, or it does not block (review_unverified). The retry
  fixes the whole verified list. Round rule: a re-review blocks only on a still-NO item or a regression in changed
  code (review_overreach otherwise). Nits are capped at 5, logged and never dispatched.
- Polish is the checklist over the whole tree plus a dedup role, verified the same way, at most 2 fix rounds.
- verdict.py: GOOD = all proven, gates green, 0 verified P0/P1 (every blocking item YES), probe floors when
  probe_mutation events exist. Nits and the open-audit trend are reported (`nits J`, `trend`) and never gate.
- The final open audit (AUDIT-BRIEF) is a trend report: 7 scores plus NEW-RULE candidates for the next checklist.

## v2 one quality standard for every step, 2026-11-07
Trial 4's polish audit (sonnet, a condensed brief) ended at 4 issues while the final judge (opus, AUDIT-BRIEF)
found 18: polish optimised against a weaker, open-ended bar. The new issues were design-level (a two-store pay
that is not atomic, no stale-lock recovery, no socket timeout, unmapped OSError and RecursionError, unchecked
stored invariants, HTTP status chosen by message text). Proof marked F15 PARTIAL: its test drove `report sales`
while its row named `report [--kind <kind>]`.
- `references/quality-standard.md`: 36 numbered, checkable rules in the audit's 7 areas, covering every issue in
  trials 1, 3 and 4. Each says how to check it. New defects become NEW-RULE candidates and grow the file.
- Build and review briefs list the rules relevant to the function (a base set plus keyword triggers on its row,
  module section and acceptance test); the reviewer fails a change that breaks one, citing the number.
- Polish audits against the standard with the judge's model and method: `audit_model` defaults to opus, the
  template points at the standard and `templates/audit-brief.md` (the judge's brief), findings cite rule numbers.
  `polish_rounds` defaults to 3. A fix round that raises the issue count is reverted (polish_revert): main goes
  back to the best audited tree and the next round works from that audit's list.
- plan_validate.py (entry_match.py) fails a row whose acceptance tests never invoke its exact entry: a CLI call
  must match the entry's words, placeholders and optional groups; an HTTP call must hit the route and method.
## v2 depth: a critical-path check in plan_validate, 2026-11-07
plan_validate.py `check_depth` prints `critical path N functions, widest level W` and fails a deps chain longer than
max(4, ceil(N/4)) unless `[plan] max_depth` is set: each link lands one after another (about 2 min each), so the chain
is the build's floor. Trial 4: 7 deep, floor 29.8 of 41.7 min. Tests: DepthCheck.

## v2 speed: a file lock instead of a module lock, 2026-11-07
Trial 4 built 21 functions in 41.7 min wall for 51.9 builder-minutes, 1.24 builders at once (runs/speed-fix-4.md).
The critical path of dependencies (build + review + land per function) was 29.8 min; the module lock added about 12:
functions spent 30.2 function-minutes ready but waiting on a busy module, against 251.5 waiting on dependencies.
- drive.py locks a function's files, not its module: two functions build at once unless their file sets overlap.
  The files come from an optional FUNCTIONS.md `files` column (plan_validate.py accepts it and checks each file is
  inside the module's Paths); without it a function claims its module's Paths, as before. A module's `Shared:` line
  (an `__init__.py` export list, a registry) never locks; a clash there goes to the existing conflict-fix pass.
- Polish fix passes start in parallel under the same rule (module Paths plus Shared must not overlap).
- A land's heartbeat (verdict.py, dash.py) runs after the loop launches the functions the land unblocked, not before:
  3 to 7 s per land on the critical path in trial 4.
- `[harness] max_parallel` defaults to 6 (`[limits] max_parallel` is still read when `[harness]` has none).

## v2 polish phase, 2026-11-07
Every gate passed in trial 3 and its blind audit still found 14 issues: the gates check what a rule names, and an auditor finds what no rule named. drive.py now ends with the same blind audit inside the harness (findings as JSON, file:line, module, rule and evidence), one fix builder per module, each reviewed and landed by `land.py --polish` (whole-tree gates, every proven row green, no FUNCTIONS row), then a re-audit, for `[limits] polish_rounds` rounds (default 2). verdict.py prints the final issue count and VERDICT GOOD requires 0.
## v2 waste fixes from trial 3's pass count, 2026-11-07
Trial 3 spent 29 builder passes on 23 functions; 6 were waste (runs/waste-3.md): F10 and F15 twice each on a review fix
outside their allowed paths, F09 once on a cycles failure first seen at land.
- plan_validate.py fails a plan whose reuse target is not on its owner's `Public:` line: each domain rule home, and each
  API bullet naming a module that depends on the owner ("orders parses quantities with it").
- drive.py sends a review FAIL straight to needs-plan, without another builder pass, when the reviewer writes a
  `PLAN-GAP:` line or says "outside allowed paths" about a diff that stayed inside them. The review brief asks for
  in-scope fixes only and a `PLAN-GAP:` line otherwise.
- drive.py runs the `cycles` command in the worktree before review (the builder gate); a failure is a failed attempt
  with the check's first lines in the retry brief, so a cycle or a missing Public name never reaches land.

## v2 quality fixes 2 from trial 3's blind audit, 2026-11-07
Trial 3 scored 8 6 9 9 6 8 6 with 14 issues. New gates: the ruff strict set adds ARG A ANN201 PLR0915; shape_check.py (the `shape` command, run by land.py and plan_validate) fails functions over 30 lines, UPPER_CASE constants after the first def or class (unless built from the defs above), and a pytest fixture copied into two test files; check_cycles.py fails a Public entry that reaches past its package face's `__all__` (trial 3's `tinyshop.inventory.stock.whole`) or names a _private item. The polish phase (in-harness blind audit and fix passes) is not built yet.

## v2 quality fixes from trial 1's blind audit, 2026-11-07
Trial 1's rebuild scored 8/10: an unlocked load-modify-save with a fixed temp-file name under a ThreadingHTTPServer (lost orders and 500s, while every acceptance test was sequential), two stores with different error handling, three imports past a module's public API, one message written 3 times and a re-implemented helper, and 76 lines over 88 columns. Each now has a mechanism:
- check_cycles.py fails a Python import into another module that misses its `Public:` names (or, without that line, its `__init__.py` face and `__all__`).
- dup_literals.py (new `literals` gate in land.py) fails a 20+ char string literal written in 2+ places outside tests.
- plan_validate.py requires `literals`, a ruff lint selecting E501 and the strict set E W F I B UP SIM RUF, a `## Policies` section (Concurrency, Persistence and Errors, each with one owner module) and a `Concurrent writers:` line whose functions each have a `concurrent` acceptance test; an HTTP write route must be listed unless the server is single-threaded.
- entry_lint.py allows threading and concurrent.futures, so acceptance tests can drive parallel clients.
- drive.py puts the Policies section in the build and review briefs; the review brief is a 7-item checklist (scope, real behavior, concurrency, errors, public API, no re-implementation after a search, readability).

## v2 trial 1 fixes, 2026-11-07
Trial 1 took 26 builds for 20 functions. 5 landings failed with "merge conflict merging main into fn/<id>" between parallel builders in one module, and F05 and F08 spent 3 passes each on it, because every conflict cost a whole attempt (a rebuild from main). Now:
- A function never launches while another function of its module (the FUNCTIONS `module` column) is in flight, so parallelism comes from different modules.
- A merge conflict at landing is not an attempt: a conflict-fix builder pass (`templates/conflict-brief.md`) merges main into the same worktree and branch, then the function is reviewed and landed again. `[limits] conflict_retries` (default 2, per attempt) bounds it; after that the failure counts as an attempt, and so does a conflict pass that itself fails.
- `[harness] builder_model` (default opus) and `review_model` (default sonnet) become `claude -p --model`; build, conflict and review events in `.overhaul/log.jsonl` name the model.

## v2, 2026-11-07: the harness
Rewritten around a deterministic harness: drive.py builds, blind-reviews and lands one function at a time, land.py alone changes main, and the manager only starts it, fixes needs-plan functions through plan_validate, runs a blind proof-check and reports. Design and contracts: `skills/OVERHAUL-V2-DESIGN.md`. Evidence: harness `notes/failure-analysis-2026-11-07.md` (F1-F10, R1-R12 and its Confidence section), `proof-check-2026-11-07.md`, `code-quality-2026-11-07.md`, `build-vs-buy-2026-11-07.md`.

Measured on the the pilot project v1 run, and what each changed:
- Proven sat at 4 for about 8 h while about 60 packets merged; 31 PASS PRs waited at 6 landings/h; one batch blamed 6 PASS PRs for 2 culprits. Now one function per builder, and a sequential land.py whose failure blames only its own branch.
- About 20 protected batches in one day, most for plan DATA, and 48 rulings. Now plan data changes only as a plan fix that passes plan_validate; there are no rulings or protected batches.
- Of 10 functions counted proven, 2 were REAL, 7 PARTIAL (real library code that nothing in the product called) and 1 a STAND-IN: "proven" meant a named test passed, not that the product does it. Now acceptance drives the public entry, red before and green after, and a blind proof-check closes the run.
- Code quality 6.5/10: lint saw only changed files (148 whole-tree findings on main), 18 of 41 sampled merges tested a stand-in, 5 owner pairs imported each other. Now standard tools check lint, duplication and cycles on the whole tree at every landing, and entry_lint bans test doubles in acceptance tests.
- The 12-hourly auditor never produced a result; builders hit the 130k context guard and left their brief's scope. Now there are no scheduled agents, and drive.py generates every brief under brief_max_tokens with its allowed paths.
- The master broke its own rules: inline prompts, hand-edited DISPATCH rows, a duplicate ruling and duplicate builds, 250 to 350 turns/h, 650k context, and times written ahead of the clock. Now the manager launches nothing but the proof-check, waits on one command, copies the VERDICT line and reads every time from the clock.

Corrections from the Confidence section stand: the the pilot project plan was sound and its ownership model is kept; the stall was a counting gap, not unfinished functions; F6's stale-worker cause is unproven.
Kept from the unlanded draft `wip/overhaul-build-2a`: every rule names its mechanism (`scripts/skill_lint.py`); the manager is the main chat, never a subagent; a launch prompt is only "Read and do <brief>."; status is four lines copied from measurements; the owner is asked nothing routine.
Removed: the six v1 references (`heartbeat.md`, `heartbeat-brief.md`, `loop.md`, `m0.md`, `red-fix-brief.md`, `rulings.md`), still at 86668be. Added: `references/proof-check.md`, `references/legacy.md`.

## v1, 2026-11-05 to 2026-11-07: the master-run fleet
A master agent ran builder, review, ruling and heartbeat agents, after an M0 that built the fleet's own machinery (health.py, a gate bot, a check CLI, tick checks, guards, wait.sh, a dashboard generator).
- 2026-11-05: created with overhaul-check and overhaul-plan; ownership guards, the AI-slop lint, the look-alike lint and the `find` lookup; no deadlines for agents (call caps, exit checks, progress gates); the master must be the main chat; a work-style block in every brief; run-4 and run-5 fixes (no reshaping code to dodge a lint, hook first, supersede); a bug and feedback button in M0; the bottleneck watch.
- 2026-11-06: never stuck on the owner; a daily skills check; the fleet stays full (FLEET-TARGET, the H21 idle red); a heartbeat every 30, then 20 minutes, running every check; the token burn tripwire and launch brake (burn.py, burn-guard.py), then "waste, not spend"; the permissions paste; one dashboard template page, never stale, with history; the master loop enforced by script (master-status.py, master-stop-guard.py) and SKILL.md cut from 40.9 KB to 16.4 KB; the outcome brake; the proof path (a full main gate on the bot's clock, deploy only fully gated shas, host parity); the MANAGING verdict and the stall alarm.
- 2026-11-07: the phase gate's Acceptance gets owning packets; the gate bot runs current code (gate-fresh.py, scheduled pulls); MANAGING GOOD needs proven to rise; every phase function's Acceptance named before its build; the backlog brake; code quality as a standing measure; then "mechanisms first" (verdict, tick, launch guard, packet and plan validators, skill lint), which led to v2.
