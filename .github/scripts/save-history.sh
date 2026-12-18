#!/usr/bin/env bash
# Commits and pushes the history checkout. Exits non-zero unless the commit is on origin/history,
# so a lost posted_at can never pass as saved (a lost one makes the next check post again).
set -uo pipefail
message="$1"
cd history
git add -A
if git diff --cached --quiet; then echo "No new history to save"; exit 0; fi
safe=(-c core.hooksPath=/dev/null -c user.name=fantasy-bot -c user.email=41898282+github-actions[bot]@users.noreply.github.com)
auth=(-c http.https://github.com/.extraheader="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$TOKEN" | base64 -w0)")
git "${safe[@]}" commit -q -m "$message"
for attempt in 1 2 3 4 5; do
  git "${auth[@]}" fetch -q origin history || { sleep 5; continue; }
  # In a rebase "theirs" is the commit being replayed: this run's records win a clash (board.json, rebuilt every run).
  if ! git "${safe[@]}" rebase -q -X theirs origin/history; then
    git rebase --abort 2>/dev/null; echo "Rebase failed on attempt $attempt" >&2; sleep 5; continue
  fi
  if git "${safe[@]}" "${auth[@]}" push -q origin HEAD:history; then
    git "${auth[@]}" fetch -q origin history
    if git merge-base --is-ancestor HEAD origin/history; then exit 0; fi
  fi
  sleep $((attempt * 3))
done
echo "Could not save history" >&2; exit 1
