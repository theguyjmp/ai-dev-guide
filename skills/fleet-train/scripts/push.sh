#!/usr/bin/env bash
# The writer's only push path (CYCLE.md "The minimum cycle" step 2). Run it in the writer's committed worktree:
#   bash push.sh <slot> <name> [rows...]
# Exit codes are trunk.py push's: 0 PUSHED, 1 REFUSED, 3 HELD, 4 RECHECK (checks ran again, still stale), 5 RACE.
# A passed check log outlives an interrupted push and is reused by `PUSH_CHECKED=1 bash push.sh ...` (trunk.py push still
# sends back a changed patch as RECHECK). A push held by a verifier revert waits for it and pushes again, rebased.
# PUSH_CHECK_ONLY=1: the one writer floor (CYCLE.md "One floor"): every check above, no push; last line
# "CHECKED <name> <sha>". Briefs point here instead of listing checks; a later PUSH_CHECKED=1 push reuses it.
# FLOOR_STAGES=precheck (the `precheck` verb, agent-tools plan AT3): finish.py's cheap prefix only, always check-only,
# no receipt; last line "PRECHECK OK <patch key> <base>". Every passed check records refs/precheck/<patch key>, a
# commit with that message, so a clean rebase keeps it; the door pushes no patch without one.
set -uo pipefail
S=$(cd "$(dirname "$0")" && pwd)
PY=${PY:-$(command -v py >/dev/null 2>&1 && echo "py -3" || echo python3)}
# A check runs the scripts it started on (CYCLE.md "Pinned checks"): `harness.py pin` copies this skill's scripts and
# the skills it requires into a skills folder keyed by content id, and the push re-enters from that copy, so a skill
# sync or harness push mid-check never changes this push.
if [ -z "${PUSH_PIN:-}" ]; then
  pin=$($PY "$S/harness.py" pin | tr -d '\r')
  [ -f "$pin/fleet-train/scripts/push.sh" ] || { echo "REFUSED no pinned scripts in ${pin:-state/pins}"; exit 1; }
  PUSH_PIN=$pin exec bash "$pin/fleet-train/scripts/push.sh" "$@"
fi
slot=$1; name=$2; shift 2
receipt="${HARNESS_HOME:-.}/state/trunk/push-$name.receipt"
mkdir -p "$(dirname "$receipt")"
want="GATES OK"
[ "${FLOOR_STAGES:-}" = precheck ] && { want="PRECHECK OK"; PUSH_CHECK_ONLY=1; }
passed() { git log -1 --format=%s "refs/precheck/$1" 2>/dev/null | grep -q "^PRECHECK OK $1 "; }
record() {  # <key> <base> <sha>: an empty patch's key ("empty") gets no pass
  [[ $1 =~ ^[0-9a-f]{40}$ ]] || return 0
  c=$(git -c user.name=precheck -c user.email=precheck@invalid commit-tree "$3^{tree}" -m "PRECHECK OK $1 $2") \
    && git update-ref "refs/precheck/$1" "$c"
}
refused() {  # <key> <sha>: the door's refusal in the trace (refuse, rule AT-P2, step precheck)
  $PY -c 'import sys; sys.path.insert(0, sys.argv[1]); import tracelog as t
t.emit_why(sys.argv[2], t.Kind.REFUSE, "AT-P2", sys.argv[3:], event="precheck", step="precheck", sha=sys.argv[4])' \
    "$S/../../overhaul-build/scripts" "${HARNESS_HOME:-.}/state/events.jsonl" "$1" "$2"
}
[ "${PUSH_CHECKED:-0}" = 1 ] && [ "${PUSH_CHECK_ONLY:-0}" != 1 ] && [ "$(tail -1 "$receipt" 2>/dev/null | tr -d '\r')" = "GATES OK" ] || rm -f "$receipt"
for _ in 1 2 3 4 5 6; do
  git rebase -q integ || { git rebase --abort; echo "REFUSED conflict with integ: rebase, resolve, push again"; exit 1; }
  base=$(git rev-parse integ); sha=$(git rev-parse HEAD)
  pid=$(git diff --binary "$base" "$sha" | git patch-id --stable | cut -d' ' -f1); pid=${pid:-empty}
  passed "$pid" || rm -f "$receipt"  # kept checks count only for the patch a pass names
  if [ ! -s "$receipt" ]; then
    log=$(mktemp)
    FINISH_NO_SUBMIT=1 $PY "$S/finish.py" --slot "$slot" --name "$name" > "$log" 2>&1
    [ "$(tail -1 "$log" | tr -d '\r')" = "$want" ] || { tail -5 "$log"; rm -f "$log"; echo "REFUSED the writer checks"; exit 1; }
    record "$pid" "$base" "$sha" || { rm -f "$log"; echo "REFUSED the precheck pass was not recorded"; exit 1; }
    [ "$want" = "GATES OK" ] || { rm -f "$log"; echo "PRECHECK OK $pid $base"; exit 0; }
    { echo "CHECKED $sha $pid"; cat "$log"; } > "$receipt"
    rm -f "$log"
  fi
  [ "${PUSH_CHECK_ONLY:-0}" = 1 ] && { echo "CHECKED $name $sha"; exit 0; }
  passed "$pid" || { refused "$pid" "$sha"; echo "NOT PUSHED no precheck pass for this patch"; exit 1; }
  $PY "$S/trunk.py" push --sha "$sha" --base "$base" --log "$receipt" --name "$name" --rows "$@"; rc=$?
  case $rc in
    0) $PY "$S/trunk.py" mirror; rm -f "$receipt"; exit 0 ;;
    3) $PY "$S/trunk.py" wait-revert || exit 3 ;;
    4) rm -f "$receipt" ;;
    5) ;;
    *) rm -f "$receipt"; exit "$rc" ;;
  esac
done
exit "$rc"
