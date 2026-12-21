# all-at-once changelog

## 2026-12-21: the skill (from the pilot project's run)
The pilot project moved from one-function-at-a-time landing (overhaul-build's drive.py, then fleet-train's train)
to coding every remaining task at once against frozen contracts. This skill writes that path down generically and
makes it the default build path; dev-build points here, and overhaul-build and fleet-train keep their engine scripts.

Measured on the pilot (about 150 tasks, one desktop build host, a laptop, cloud sessions):
- Contracts: about 17,000 public items frozen in under a minute; more than ten blind check rounds before PASS. Each round's
  finding class (stubless rows, work inside stubs, row cycles, shapes named only in words) became a script check, so
  no class came back.
- Code step: local lanes plus cloud batches of 6; the build host was CPU-bound at about 9 local row builds at once.
- Not yet measured: combine, build, blind review and fix rounds (steps 3-5); the run was still in the code step.

What each failure taught (now rules in SKILL.md and the references):
- Layers from git history and a ledger laid rows as roots that ran on stubs and handed back blocked-on: layers come
  from the spec deps only (`stack.table_layers`).
- Lanes cut by module crossed stack chains and moved each other's code: one owner per file, the owners-stack, and a
  lane never moves another row's code.
- Rows copied a private step from another row's file as a stand-in: lifts (`needs-lift <file>::<fn>`), never copies.
- Tips pushed before a reopen all lacked the new contracts head and each took minutes to refuse: the push gate checks
  contracts first; stale tips get the contracts merged in automatically (owner side, typed hunk list, NEEDS-LIFT).
- Judging on every read held the driver's lock for hours: a done is judged once per tip, outside the lock.
- One reopen per gap re-judged every tip each time: gaps batch into one reopen.
- A backup manager ran `next` beside the main one when beats were over 20 minutes apart: keep beats under its
  threshold and touch its beat file.
- Builds at normal priority starved git and the cloud collector: builds run below normal.
- A native library missing on the cloud image made some acceptance unprovable there: those tests are proven locally.
- A dispatcher that wrote every brief before any batch idled the cloud: batches of 6 with incremental READY lines
  and a firer.

Shipped: `scripts/layers.py`, `scripts/rulings.py`, `scripts/card.py`, and `stack.layer_preds`/`layers`/
`table_layers` in overhaul-build's stack.py. The driver doors (references/steps.md) are the project's, on the
fleet-train harness, until a generic driver is ported.
