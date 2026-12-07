#!/usr/bin/env bash
# Standalone runner-side evidence serializer invoked via single-line delegation
# from generated .github/workflows/verify-hosted.yml (sdlc/policy/no-inline-logic).
# Reads all GitHub Actions context/output fields strictly from env vars.
set -euo pipefail

output_file="${OUTPUT_FILE:-}"
run_id="${RUN_ID:-}"
candidate_sha="${CANDIDATE_SHA:-}"
target_outputs="${TARGET_OUTPUTS_JSON:-}"
if [[ -z "$target_outputs" ]]; then
  target_outputs='{}'
fi

[[ -n "$output_file" ]] || { printf 'error: OUTPUT_FILE is required\n' >&2; exit 1; }
[[ -n "$run_id" ]] || { printf 'error: RUN_ID is required\n' >&2; exit 1; }
[[ -n "$candidate_sha" ]] || { printf 'error: CANDIDATE_SHA is required\n' >&2; exit 1; }
jq -e . >/dev/null 2>&1 <<<"$target_outputs" \
  || { printf 'error: TARGET_OUTPUTS_JSON is not valid JSON\n' >&2; exit 1; }

mkdir -p "$(dirname "$output_file")"
tmp_file="${output_file}.tmp.$$"
trap 'rm -f "$tmp_file"' EXIT

jq -n \
  --arg run_id "$run_id" \
  --arg actions_run_id "${ACTIONS_RUN_ID:-}" \
  --arg run_attempt "${RUN_ATTEMPT:-}" \
  --arg repository "${REPOSITORY:-}" \
  --arg event_name "${EVENT_NAME:-}" \
  --arg github_ref "${GITHUB_REF_VALUE:-}" \
  --arg ref_name "${REF_NAME:-}" \
  --arg head_ref "${HEAD_REF:-}" \
  --arg base_ref "${BASE_REF:-}" \
  --arg sandbox_sha "${SANDBOX_SHA:-}" \
  --arg actor "${ACTOR:-}" \
  --arg candidate_sha "$candidate_sha" \
  --arg workflow_file "${WORKFLOW_FILE:-}" \
  --arg scenario "${SCENARIO:-}" \
  --arg target_result "${TARGET_RESULT:-}" \
  --argjson target_outputs "$target_outputs" \
  '{
    run_id: $run_id,
    actions_run_id: $actions_run_id,
    run_attempt: $run_attempt,
    repository: $repository,
    event_name: $event_name,
    github_ref: $github_ref,
    ref_name: $ref_name,
    head_ref: $head_ref,
    base_ref: $base_ref,
    sandbox_sha: $sandbox_sha,
    actor: $actor,
    candidate_sha: $candidate_sha,
    workflow_file: $workflow_file,
    scenario: $scenario,
    target_result: $target_result,
    target_outputs: $target_outputs
  }' >"$tmp_file"

mv -f "$tmp_file" "$output_file"
