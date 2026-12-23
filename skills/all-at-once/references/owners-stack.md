# all-at-once: one owner per file and the owners-stack

## One owner per file, at every moment
- Every task lists its files (FUNCTIONS files cell plus files given to it). No two agents edit one file at once:
  every claim goes through one claim ledger at claim time, and the exit check reads diffs, not only claims (each
  coder's changed files from its own base, both paths of a rename): a file outside its list is refused, and two
  coders changing one file pass only when one's tip holds the other's.
- A file several rows list (a crate root, a module index): keep every side's lines, add nothing of theirs.
- In a file's owners chain, the earliest row by spec dependency owns it; later rows stack on it. A re-porting
  earlier owner reclaims its file without a give.
- The row that removes a symbol owns its last caller: one owner of the removal, no shim.
- A one-line wiring stray in another row's file is given to the row that needs it (`give --why`), never edited in
  place.

## The owners-stack
An owner holds its files until its hand-back (done or blocked-on) is read at its tip; then it pushes nothing more. A
task needing a handed-back owner's file is briefed stacked on that owner's tip: its claim takes the files over in the
one ledger (owners, tips, start), its branch starts there, and every reader of the task's base (coders, the empty
branch and copy checks) reads that start. The combine then merges each file's edits as one line, owner before
successor.

- **Several owners.** A task taking files of several handed-back owners whose tips are not one line starts on the
  driver's merge of their tips: made with merge-tree, agent files dropped, a fixed identity, date and message naming
  the rows and tips, so the same tips give the same sha. A conflict launches nothing: the task waits, named with the
  paths.
- **Auto contracts merge into stale tips (`refresh`).** Each handed-back tip that lacks the current contracts head
  gets it merged in, one conflict block at a time: a block of use, import or
  module declaration lines takes the union of both sides, and a frozen declaration is never lost; a frozen shape or its doc keeps the contracts side; any other block takes its file owner's side (from the claim
  ledger), and every hunk from the other side is listed for the agent as a typed hunk (file, lines, owner, why). A
  block in a file neither side owns, or code that moved, refuses (NEEDS-LIFT or a conflict line), never guessed. Every
  harness merge, a clean one too, passes the push gate's own whole-workspace compile check before it is published (one
  cached verdict for both): a check of the touched packages alone misses their callers.
- **Reads never compile.** A read (status, card, stall check, dry run) and a command holding the state lock only look
  the cached verdict up; a start with none is typed unchecked, which counts as launchable. The launch command compiles
  before it takes the lock, then launches in a second pass. The heartbeat runs one at a time with a hard time limit
  and names what it did not check: one beat waiting for a build slot otherwise stacks up behind every later one.
- **`refresh --redo`.** A tip whose last commit is a harness contracts merge that does not compile is rewound to that
  merge's row-side parent (the row's own work, nothing lost) and merged again by the fixed path, one event per tip.
  A red parent or a red re-merge becomes a typed re-port task for its row; nobody hand-edits another row's branch.
- **Lagging successors.** A commit landing on an owner after its successors stacked (a push fix, a tags commit)
  leaves them off its line. Nobody restacks them for the combine: it takes each file from its final owner, so a
  successor's older copy is only read for lines the owner never held. The driver prints how many it left alone.
- **Two rows on one file, before the combine.** The one-owner check asks the combine's own plan, never git's line alone:
  a pair passes where the final owner's copy holds both rows' work. Refused, with the reason: a file with no settled
  final owner, a copy lacking the other row's lines, a file the plan cannot place. A file a row lists nowhere (hand
  merges bring other rows' files into a tip) is asked the same way; one that no row lists goes to the row that wrote it.
- **Recorded hand-merges.** Tips a task merged by hand are recorded with `restack --task T --onto A,B` (a dry run
  until `--apply`). It refuses a tip not in the task's tip, one its start already holds, and a start hiding other
  tasks' work (a take-back). The push gate judges each tip against its recorded base as is.

## The combine keeps the final owner's file
Git merges a stacked tip's older copy, or a contracts stub a hand merge put back, over finished code with no conflict.
So one rule, read by the combine and by every harness merge:
- A file has one final owner: the last row in its owners chain. The combined tree holds that owner's tip of the file,
  never another tip's copy. Files no row owns merge as git does. The history stays plain merges on a tag.
- Before the combine, a final owner whose tip lacks a predecessor's work refuses, both rows named; so does a shared
  file whose listing tips are on no one line. The repair is a merge into the owner's branch, never a pick at the combine.
- Every tip is read, not only the listing ones: code a task wired into a file another row owns, which the owner's copy
  never held, refuses by name; the owner takes it. Lines the owner held and only a merge took out are printed for a
  reader with the merge commit, never a refusal: a right join of two edits replaces both lines.
- After it, the check reads the real tree, whatever made it: each file at its owner's copy, each built body in it.
- Every merge brief says: in files the row does not own, keep the OWNER's newest tip, never the contracts stub.
- The gates judge a file on its final owner's tip, for all of it; another row's tip answers only for a copy the owner
  never had. The combined tree is judged whole.
- A pure file move is a step after the combine, not a parallel task: it is redone on the combined tree (move, module
  and path lines, bodies byte-identical), in its own round before any other fix. A parallel move leaves two copies.
`scripts/owners.py` is this check for a run on plain git.

## Lifts, never copies
A coder that needs a step that is private or type-specific in another row's file neither copies nor edits it. It
pushes its own work with status `blocked-on` plus `needs-lift <file>::<fn>`, and a red near-copy line is allowed only
then (never a copy in its own files). The driver gives it that file (`give`) and relaunches it stacked on the owner,
to lift the step there as a shared public one (a relaunch the owners-stack refuses is held as the failure
`lift:<file>::<fn>` for the first fix round, never waited for; once every other row is accepted all given lifts are held so, the combined tree
having every caller); the owner's behaviour and tests stay unchanged. A near copy between a
row's new code and an earlier owner's code becomes ONE shared step in the earlier owner's file, given to the row
doing the extraction.

## Layers and roots
- Predecessors come from the spec deps only (`scripts/layers.py`). The pilot first took them from git history and a
  ledger; rows were laid as roots, ran on stubs and handed back blocked-on. Order on shared files is the owners-stack,
  not the layers. Layers never hold a launch: every remaining task launches at once, and a row stacks only on
  predecessors already handed back; one that meets an open row's stub codes against it and hands back done with a
  typed wait (references/steps.md "Placeholders").
- A root (layer 0) merges the contracts head itself (one merge commit, contracts content only; conflicts resolved to
  the frozen shapes) and is marked with `root T`, its start at its own tip. A row with predecessors is never rooted:
  `brief` stacks it. A wrong mark is cleared with `root --clear T`.
- A branch carrying other rows' commits on top of its own is reset to its own tip (`root T --at <sha>`) only after
  every dropped commit is shown to exist on its owner's branch (`git rev-list <own>..<tip> --not <owner branch>` is
  empty); otherwise stop and report. A row's branch keeps only its own commits plus merges of owners' pushed tips.
- A deps loop is cut in the plan at the row lowest in spec order, never by the driver.

## Move rows last
A move row (a planned move or removal of frozen items) is never a predecessor and never an owner others stack on
(`layers.py --last`). It runs after everything it moves is handed back, stacked on every owner and caller of those
files, and keeps its own work when relaunched.
