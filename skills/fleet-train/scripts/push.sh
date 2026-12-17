#!/usr/bin/env bash
# The writer's only push path (CYCLE.md "The minimum cycle" step 2). Run it in the writer's committed worktree:
#   bash push.sh <slot> <name> [rows...]
# Exit codes are trunk.py push's: 0 PUSHED, 1 REFUSED, 3 HELD, 4 RECHECK (checks ran again, still stale), 5 RACE.
# A passed check log outlives an interrupted push and is reused by `PUSH_CHECKED=1 bash push.sh ...` (trunk.py push still
# sends back a changed patch as RECHECK). A push held by a verifier revert waits for it and pushes again, rebased.
# PUSH_CHECK_ONLY=1: the one writer floor (CYCLE.md "One floor"): every check above, no push; last line
# "CHECKED <name> <sha>". Briefs point here instead of listing checks; a later PUSH_CHECKED=1 push reuses it.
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
[ "${PUSH_CHECKED:-0}" = 1 ] && [ "${PUSH_CHECK_ONLY:-0}" != 1 ] && [ "$(tail -1 "$receipt" 2>/dev/null | tr -d '\r')" = "GATES OK" ] || rm -f "$receipt"
for _ in 1 2 3 4 5 6; do
  $PY "$S/trunk.py" --repo . rebase || exit 1  # lanegit's rebase; a conflict is aborted and REFUSED by trunk.py
  base=$(git rev-parse integ); sha=$(git rev-parse HEAD)
  if [ ! -s "$receipt" ]; then
    log=$(mktemp)
    FINISH_NO_SUBMIT=1 $PY "$S/finish.py" --slot "$slot" --name "$name" > "$log" 2>&1
    [ "$(tail -1 "$log" | tr -d '\r')" = "GATES OK" ] || { tail -5 "$log"; rm -f "$log"; echo "REFUSED the writer checks"; exit 1; }
    pid=$($PY "$S/trunk.py" --repo . patch-key --base "$base" --sha "$sha") || { rm -f "$log"; echo "REFUSED no patch key"; exit 1; }
    { echo "CHECKED $sha $pid"; cat "$log"; } > "$receipt"
    rm -f "$log"
  fi
  [ "${PUSH_CHECK_ONLY:-0}" = 1 ] && { echo "CHECKED $name $sha"; exit 0; }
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
