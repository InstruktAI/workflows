#!/usr/bin/env bash
# Asserts, for every pipeline call of this self-test-ci run, the check name GitHub
# reported and whether the fixture's `make e2e` ran, read from the job's log.
set -euo pipefail

deferred=false
if [ "$EVENT" = pull_request ] && [ "$HEAD_REPO" = "$GITHUB_REPOSITORY" ] && [[ "$HEAD_REF" == */work ]]; then
  deferred=true
fi
echo "event $EVENT, head ${HEAD_REF:-none}: opted-in calls leave e2e to integration: $deferred"

jobs=$(gh api --paginate "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT/jobs" \
  --jq '.jobs[] | [.id, .name] | @tsv')
status=0

# check CALL NAME E2E: the call reported exactly one job, named NAME; its log
# shows the fixture's fast checks, and its e2e exactly when E2E is true.
check() {
  local call=$1 name=$2 e2e=$3 found id log ran=false
  found=$(awk -F'\t' -v prefix="$call / " 'index($2, prefix) == 1' <<<"$jobs")
  if [ "$(cut -f2 <<<"$found")" != "$call / $name" ]; then
    echo "::error::$call: expected one check '$call / $name', got '$(cut -f2 <<<"$found")'"
    status=1
    return
  fi
  id=$(cut -f1 <<<"$found")
  # The log holds terminal colours, which gh refuses by default. It is searched
  # here and never printed.
  log=$(gh api --allow-escape-sequences "repos/$GITHUB_REPOSITORY/actions/jobs/$id/logs")
  if ! grep -q 'fixture test ran' <<<"$log"; then
    echo "::error::$call: make test did not run"
    status=1
  fi
  if grep -q 'fixture e2e ran' <<<"$log"; then ran=true; fi
  if [ "$ran" != "$e2e" ]; then
    echo "::error::$call: '$name' reported with make e2e run: expected $e2e, got $ran"
    status=1
    return
  fi
  echo "$call / $name: make e2e run: $ran"
}

for call in rust python node; do
  check "$call" ci true
  if [ "$deferred" = true ]; then
    check "$call-opted-in" 'ci (development)' false
  else
    check "$call-opted-in" ci true
  fi
done
exit "$status"
