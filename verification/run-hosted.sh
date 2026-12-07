#!/usr/bin/env bash
# Hosted run Driver and private evidence collector for GitHub Actions verification.
# Verifies exact-SHA .referenced_workflows binding and downloads private artifacts.
# Usage:
#   verification/run-hosted.sh \
#     --sandbox-repo InstruktAI/remote-sandbox \
#     --candidate-sha <40-char-sha> \
#     --workflow <workflow-file> \
#     --scenario <scenario> \
#     --run-id <run-id> \
#     [--runner-label ubuntu-latest] \  # sets jobs.evidence.runs-on only; does not override called workflow job runs-on
#     [--input key=value ...] \
#     [--evidence-dir <dir>] \
#     [--timeout-secs 900]
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=verification/lib.sh
source "${SCRIPT_DIR}/lib.sh"

usage() { sed -n '4,14p' "$0" | sed 's/^# \{0,1\}//'; }

validate_evidence_dir() {
  local raw="$1"
  local cleaned="$raw"
  while [[ "$cleaned" == */ && "$cleaned" != "/" ]]; do
    cleaned="${cleaned%/}"
  done
  if [[ -L "$cleaned" && ! -d "$cleaned" ]]; then
    die "--evidence-dir must not be a broken or non-directory symbolic link: ${raw}"
  fi
  if [[ -e "$cleaned" ]]; then
    [[ -d "$cleaned" ]] || die "--evidence-dir exists and is not a directory: ${raw}"
    local evidence_abs
    evidence_abs=$(cd -- "$cleaned" && pwd -P) || die "failed to resolve --evidence-dir: ${raw}"
    local existing_entry
    existing_entry=$(find "$evidence_abs" -mindepth 1 -maxdepth 1 -print -quit) \
      || die "failed to inspect --evidence-dir: ${raw}"
    [[ -z "$existing_entry" ]] || die "--evidence-dir must be empty: ${raw}"
  fi
}

sandbox_repo="" candidate_sha="" workflow="" scenario="" run_id=""
runner_label="ubuntu-latest" evidence_dir="" timeout_secs=900
input_pairs=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sandbox-repo)  [[ $# -ge 2 ]] || die "missing value for $1"; sandbox_repo="$2"; shift 2 ;;
    --candidate-sha) [[ $# -ge 2 ]] || die "missing value for $1"; candidate_sha="$2"; shift 2 ;;
    --workflow)      [[ $# -ge 2 ]] || die "missing value for $1"; workflow="$2"; shift 2 ;;
    --scenario)      [[ $# -ge 2 ]] || die "missing value for $1"; scenario="$2"; shift 2 ;;
    --run-id)        [[ $# -ge 2 ]] || die "missing value for $1"; run_id="$2"; shift 2 ;;
    --runner-label)  [[ $# -ge 2 ]] || die "missing value for $1"; runner_label="$2"; shift 2 ;;
    --input)         [[ $# -ge 2 ]] || die "missing value for $1"; input_pairs+=("$2"); shift 2 ;;
    --evidence-dir)  [[ $# -ge 2 && -n "$2" ]] || die "missing value for $1"; evidence_dir="$2"; shift 2 ;;
    --timeout-secs)  [[ $# -ge 2 ]] || die "missing value for $1"; timeout_secs="$2"; shift 2 ;;
    -h|--help)       usage; exit 0 ;;
    *)               die "unknown argument: $1" ;;
  esac
done

require_tools gh jq
[[ -n "$sandbox_repo" && -n "$candidate_sha" && -n "$workflow" && -n "$scenario" && -n "$run_id" ]] \
  || die "required flags: --sandbox-repo --candidate-sha --workflow --scenario --run-id"

if [[ -n "$evidence_dir" ]]; then
  validate_evidence_dir "$evidence_dir"
fi

validate_sandbox_repo "$sandbox_repo"
validate_sha "$candidate_sha"
validate_workflow_file "$workflow"
validate_scenario "$scenario"
validate_run_id "$run_id"
validate_runner_label "$runner_label"
[[ "$timeout_secs" =~ ^[1-9][0-9]*$ ]] || die "invalid --timeout-secs: ${timeout_secs}"

default_branch=$(get_sandbox_default_branch "$sandbox_repo")
expected_event=$(scenario_event "$scenario")
expected_branch=$(scenario_target_branch "$scenario" "$default_branch" "$run_id")

if [[ "$expected_event" != "workflow_dispatch" && ${#input_pairs[@]} -gt 0 ]]; then
  die "--input is only supported on workflow_dispatch scenarios; bake push/pull_request inputs in seed-sandbox.sh"
fi
if [[ ${#input_pairs[@]} -gt 0 ]]; then
  for pair in "${input_pairs[@]}"; do
    validate_input_pair "$pair"
  done
fi

gh api "repos/${sandbox_repo}/git/ref/tags/verify-baseline/${run_id}" --jq '.object.sha' >/dev/null \
  || die "missing verify-baseline/${run_id} tag in ${sandbox_repo}; run seed-sandbox.sh first"

expected_sandbox_sha=$(gh api "repos/${sandbox_repo}/git/ref/heads/${expected_branch}" --jq '.object.sha') \
  || die "failed to resolve refs/heads/${expected_branch} in ${sandbox_repo}"

branch_uri=$(jq -rn --arg b "$expected_branch" '$b | @uri')
runs_endpoint="repos/${sandbox_repo}/actions/runs?event=${expected_event}&branch=${branch_uri}&per_page=20"
pre_ids_json='[]'

if [[ "$expected_event" == "workflow_dispatch" ]]; then
  # Wait up to 60s for GitHub Actions to index verify-hosted.yml on default_branch.
  wf_ready=false
  waited=0
  while [[ "$waited" -le 60 ]]; do
    if gh api "repos/${sandbox_repo}/actions/workflows/verify-hosted.yml" --jq '.state' >/dev/null 2>&1; then
      wf_ready=true
      break
    fi
    sleep 3
    waited=$((waited + 3))
  done
  [[ "$wf_ready" == "true" ]] || die "verify-hosted.yml was not indexed in ${sandbox_repo} within 60s"

  pre_ids_json=$(gh api "$runs_endpoint" --jq '[.workflow_runs[].id]')
  dispatch_args=(
    workflow run verify-hosted.yml -R "$sandbox_repo" --ref "$default_branch"
    -f "run_id=${run_id}" -f "candidate_sha=${candidate_sha}"
    -f "scenario=${scenario}" -f "runner_label=${runner_label}"
  )
  if [[ ${#input_pairs[@]} -gt 0 ]]; then
    for pair in "${input_pairs[@]}"; do
      dispatch_args+=(-f "$pair")
    done
  fi
  gh "${dispatch_args[@]}" >/dev/null
fi

# Branch-independent runs query works even when verify-hosted.yml exists only on verify/<run-id>.
expected_title="verify-hosted ${run_id}"
actions_run_id=""
waited=0
while [[ "$waited" -le 90 ]]; do
  actions_run_id=$(gh api "$runs_endpoint" | jq -r \
    --arg title "$expected_title" --arg sha "$expected_sandbox_sha" --argjson pre "$pre_ids_json" '
    [.workflow_runs[]
      | .id as $id
      | select(.path == ".github/workflows/verify-hosted.yml"
               and .display_title == $title
               and .head_sha == $sha
               and (($pre | index($id)) == null))
    ] | .[0].id // ""')
  [[ -n "$actions_run_id" ]] && break
  sleep 3
  waited=$((waited + 3))
done
[[ -n "$actions_run_id" ]] \
  || die "timed out after 90s waiting for ${expected_event} run '${expected_title}' at ${expected_sandbox_sha}"

# Poll single-run endpoint until completion within bounded timeout.
waited=0
run_json=""
while true; do
  run_json=$(gh api "repos/${sandbox_repo}/actions/runs/${actions_run_id}")
  run_status=$(jq -r '.status // ""' <<<"$run_json")
  [[ "$run_status" == "completed" ]] && break
  [[ "$waited" -lt "$timeout_secs" ]] \
    || die "timed out after ${timeout_secs}s waiting for run ${actions_run_id} (status: ${run_status})"
  sleep 5
  waited=$((waited + 5))
done

# Strictly verify run identity and exact candidate SHA in .referenced_workflows.
expected_ref_path="${WORKFLOWS_REPO}/.github/workflows/${workflow}@${candidate_sha}"
jq -e \
  --arg repo "$sandbox_repo" --arg event "$expected_event" \
  --arg branch "$expected_branch" --arg sha "$expected_sandbox_sha" \
  --arg ref_path "$expected_ref_path" --arg cand "$candidate_sha" '
  .repository.full_name == $repo
  and .path == ".github/workflows/verify-hosted.yml"
  and .event == $event
  and .head_branch == $branch
  and .head_sha == $sha
  and ((.referenced_workflows // []) | any(.path == $ref_path and .sha == $cand))
' >/dev/null <<<"$run_json" \
  || die "run ${actions_run_id} failed identity or .referenced_workflows check for ${expected_ref_path}"

jobs_json=$(gh api --paginate "repos/${sandbox_repo}/actions/runs/${actions_run_id}/jobs?per_page=100" \
  | jq -s '(map(.jobs // []) | add) // [] | map({id, name, status, conclusion, started_at, completed_at, steps: [(.steps // [])[] | {name, status, conclusion}]})')
artifacts_json=$(gh api --paginate "repos/${sandbox_repo}/actions/runs/${actions_run_id}/artifacts?per_page=100" \
  | jq -s '(map(.artifacts // []) | add) // [] | map(.name)')

if [[ -z "$evidence_dir" ]]; then
  evidence_dir=$(mktemp -d)
else
  mkdir -p "$evidence_dir"
fi

gh run download "$actions_run_id" -R "$sandbox_repo" -D "$evidence_dir" \
  || die "failed to download private artifacts for run ${actions_run_id}"

evidence_file="${evidence_dir}/verify-evidence-${run_id}/verify-evidence.json"
[[ -f "$evidence_file" ]] || die "missing downloaded evidence file: ${evidence_file}"
jq -e --arg run_id "$run_id" --arg cand "$candidate_sha" --arg actions_run_id "$actions_run_id" \
  '.run_id == $run_id and .candidate_sha == $cand and .actions_run_id == $actions_run_id' >/dev/null "$evidence_file" \
  || die "downloaded evidence file failed run_id/candidate_sha/actions_run_id verification: ${evidence_file}"

summary_json=$(jq -n \
  --arg run_id "$run_id" --arg workflow "$workflow" --arg candidate_sha "$candidate_sha" \
  --arg scenario "$scenario" --arg evidence_dir "$evidence_dir" \
  --argjson run "$run_json" --argjson artifacts "$artifacts_json" --argjson jobs "$jobs_json" '
  {
    run_id: $run_id,
    actions_run_id: $run.id,
    run_attempt: $run.run_attempt,
    html_url: $run.html_url,
    repository: $run.repository.full_name,
    path: $run.path,
    event: $run.event,
    head_branch: $run.head_branch,
    head_sha: $run.head_sha,
    referenced_workflows: ($run.referenced_workflows // []),
    workflow: $workflow,
    candidate_sha: $candidate_sha,
    scenario: $scenario,
    status: $run.status,
    conclusion: $run.conclusion,
    evidence_dir: $evidence_dir,
    artifacts: $artifacts,
    jobs: $jobs
  }')

printf '%s\n' "$summary_json" >"${evidence_dir}/run-metadata.json"
printf '%s\n' "$summary_json"
