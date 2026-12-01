#!/usr/bin/env bash
# Succeeds when the given time (default: now, UTC) is the first Wednesday of its month: the monthly dynasty outlook's day.
# cron can't say "first Wednesday", so the Wednesday runs and the runs that follow them check here.
set -euo pipefail
when="${1:-now}"
[ "$(date -u -d "$when" +%u)" = 3 ] && [ "$(date -u -d "$when" +%-d)" -le 7 ]
