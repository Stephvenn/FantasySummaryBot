#!/usr/bin/env bash
# Commits and pushes the history checkout. Exits non-zero unless the commit is on origin/history,
# so a lost posted_at can never pass as saved (a lost one makes the next check post again).
set -uo pipefail
message="$1"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd history
git add -A
if git diff --cached --quiet; then echo "No new history to save"; exit 0; fi
safe=(-c core.hooksPath=/dev/null -c user.name=fantasy-bot -c user.email=41898282+github-actions[bot]@users.noreply.github.com)
auth=(-c http.https://github.com/.extraheader="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$TOKEN" | base64 | tr -d '\n')")
git "${safe[@]}" commit -q -m "$message"

# In a rebase stage 2 (--ours) is origin/history and stage 3 (--theirs) is this run's commit being replayed.
resolve_clashes() {
  local f tmp clashed=
  while IFS= read -r -d '' f; do
    clashed=1
    case "$f" in
      board.json|*/board.json) git checkout --theirs -- "$f" || return 1 ;;
      *.json)
        tmp="$(mktemp -d)"
        git show ":2:$f" >"$tmp/upstream" && git show ":3:$f" >"$tmp/mine" &&
          PYTHONPATH="$root/src${PYTHONPATH:+:$PYTHONPATH}" python -m fantasybot.history merge "$tmp/upstream" "$tmp/mine" >"$tmp/merged" &&
          cp "$tmp/merged" "$f" || { rm -rf "$tmp"; return 1; }
        rm -rf "$tmp" ;;
      *) return 1 ;;
    esac
    git add -- "$f" || return 1
  done < <(git diff --name-only --diff-filter=U -z)
  [ -n "$clashed" ]
}

rebase_onto_upstream() {
  git "${safe[@]}" rebase -q origin/history && return 0
  while [ -d "$(git rev-parse --git-path rebase-merge)" ]; do
    resolve_clashes || return 1
    GIT_EDITOR=true git "${safe[@]}" rebase --continue >/dev/null && return 0
  done
  return 1
}

for attempt in 1 2 3 4 5; do
  git "${auth[@]}" ls-remote --exit-code -q origin history >/dev/null; found=$?
  if [ "$found" = 2 ]; then
    # The first save ever: there is no history branch to rebase onto yet, so this commit starts it.
    if git "${safe[@]}" "${auth[@]}" push -q origin HEAD:history && git "${auth[@]}" fetch -q origin history \
      && git merge-base --is-ancestor HEAD origin/history; then exit 0; fi
    sleep $((attempt * 3)); continue
  fi
  git "${auth[@]}" fetch -q origin history || { sleep 5; continue; }
  if ! rebase_onto_upstream; then
    git rebase --abort 2>/dev/null; echo "Rebase failed on attempt $attempt" >&2; sleep 5; continue
  fi
  if git "${safe[@]}" "${auth[@]}" push -q origin HEAD:history; then
    git "${auth[@]}" fetch -q origin history
    if git merge-base --is-ancestor HEAD origin/history; then exit 0; fi
  fi
  sleep $((attempt * 3))
done
echo "Could not save history" >&2; exit 1
