#!/usr/bin/env bash
# Idempotent crash-safe Teardown entrypoint for hosted GitHub Actions verification.
# Restores sandbox default branch, releases, tags, branches, and PRs via GitHub API.
# Usage:
#   verification/teardown-sandbox.sh \
#     --sandbox-repo InstruktAI/remote-sandbox \
#     --run-id <run-id>
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=verification/lib.sh
source "${SCRIPT_DIR}/lib.sh"

usage() { sed -n '4,7p' "$0" | sed 's/^# \{0,1\}//'; }

sandbox_repo="" run_id=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --sandbox-repo) [[ $# -ge 2 ]] || die "missing value for $1"; sandbox_repo="$2"; shift 2 ;;
    --run-id)       [[ $# -ge 2 ]] || die "missing value for $1"; run_id="$2"; shift 2 ;;
    -h|--help)      usage; exit 0 ;;
    *)              die "unknown argument: $1" ;;
  esac
done

require_tools gh jq
[[ -n "$sandbox_repo" && -n "$run_id" ]] || die "required flags: --sandbox-repo --run-id"
validate_sandbox_repo "$sandbox_repo"
validate_run_id "$run_id"

# Fail closed if baseline tag is missing so teardown never guesses a reset SHA.
tag_ref=$(gh api "repos/${sandbox_repo}/git/ref/tags/verify-baseline/${run_id}") \
  || die "baseline tag verify-baseline/${run_id} not found in ${sandbox_repo}"
[[ "$(jq -r '.object.type // ""' <<<"$tag_ref")" == "tag" ]] \
  || die "verify-baseline/${run_id} is not an annotated tag"
tag_obj_sha=$(jq -r '.object.sha' <<<"$tag_ref")
baseline_meta=$(gh api "repos/${sandbox_repo}/git/tags/${tag_obj_sha}" --jq '.message') \
  || die "failed to read annotated tag object ${tag_obj_sha}"

baseline_sha=$(jq -r '.baseline_sha // ""' <<<"$baseline_meta")
default_branch=$(jq -r '.default_branch // ""' <<<"$baseline_meta")
baseline_tags_json=$(jq -c '.baseline_tags // []' <<<"$baseline_meta")
baseline_releases_json=$(jq -c '.baseline_release_ids // []' <<<"$baseline_meta")
validate_sha "$baseline_sha"
[[ "$default_branch" =~ ^[A-Za-z0-9._/-]+$ ]] || die "invalid baseline default_branch: ${default_branch}"

# Cancel any active verify-hosted.yml runs (branch-independent endpoint; ignore 409 completion races).
active_runs=$(gh api "repos/${sandbox_repo}/actions/runs?per_page=30" \
  --jq '.workflow_runs[] | select((.status == "queued" or .status == "in_progress") and .path == ".github/workflows/verify-hosted.yml") | .id')
while IFS= read -r active_id; do
  [[ -n "$active_id" ]] || continue
  gh api -X POST "repos/${sandbox_repo}/actions/runs/${active_id}/cancel" >/dev/null 2>&1 || true
done <<<"$active_runs"

# Close any open disposable verification PRs for this run.
open_prs=$(gh api --paginate "repos/${sandbox_repo}/pulls?state=open&per_page=100" \
  | jq -r --arg h "verify/${run_id}" '.[] | select(.head.ref == $h) | .number')
while IFS= read -r pr_num; do
  [[ -n "$pr_num" ]] || continue
  gh pr close "$pr_num" -R "$sandbox_repo" >/dev/null
done <<<"$open_prs"

# Delete disposable verify/<run-id> branch if present.
if gh api "repos/${sandbox_repo}/git/ref/heads/verify/${run_id}" >/dev/null 2>&1; then
  gh api -X DELETE "repos/${sandbox_repo}/git/refs/heads/verify/${run_id}" >/dev/null
fi

# Delete disposable GitHub Releases created after baseline snapshot.
extra_releases=$(gh api --paginate "repos/${sandbox_repo}/releases" --jq '.[].id' | jq -s \
  --argjson base "$baseline_releases_json" '.[] | . as $id | select(($base | index($id)) == null)')
while IFS= read -r rel_id; do
  [[ -n "$rel_id" ]] || continue
  gh api -X DELETE "repos/${sandbox_repo}/releases/${rel_id}" >/dev/null
done <<<"$extra_releases"

# Delete disposable Git tags (keeping baseline_tags and verify-baseline/<run-id> until last).
extra_tags=$(gh api --paginate "repos/${sandbox_repo}/git/matching-refs/tags/" \
  --jq '.[].ref | sub("^refs/tags/"; "")' | jq -R . | jq -s -r \
  --argjson base "$baseline_tags_json" --arg lock "verify-baseline/${run_id}" \
  '.[] | . as $t | select($t != $lock and (($base | index($t)) == null))')
while IFS= read -r tag_name; do
  [[ -n "$tag_name" ]] || continue
  tag_uri=$(jq -rn --arg t "$tag_name" '$t | split("/") | map(@uri) | join("/")')
  gh api -X DELETE "repos/${sandbox_repo}/git/refs/tags/${tag_uri}" >/dev/null
done <<<"$extra_tags"

# Force-reset default branch to exact baseline SHA, then delete baseline tag LAST for crash safety.
gh api -X PATCH "repos/${sandbox_repo}/git/refs/heads/${default_branch}" \
  -f "sha=${baseline_sha}" -F force=true >/dev/null
gh api -X DELETE "repos/${sandbox_repo}/git/refs/tags/verify-baseline/${run_id}" >/dev/null

# Verify zero leftover state in the sandbox repository.
final_sha=$(gh api "repos/${sandbox_repo}/git/ref/heads/${default_branch}" --jq '.object.sha')
[[ "$final_sha" == "$baseline_sha" ]] || die "reset failed: ${default_branch} is ${final_sha}, expected ${baseline_sha}"

leftover_branches=$(gh api --paginate "repos/${sandbox_repo}/git/matching-refs/heads/verify/" --jq '.[].ref')
[[ -z "$leftover_branches" ]] || die "leftover verify/* branches remain: ${leftover_branches}"

leftover_locks=$(list_baseline_tags "$sandbox_repo")
[[ -z "$leftover_locks" ]] || die "leftover verify-baseline/* tags remain: ${leftover_locks}"

leftover_prs=$(gh api --paginate "repos/${sandbox_repo}/pulls?state=open&per_page=100" \
  | jq -r '.[] | select(.head.ref | startswith("verify/")) | .number')
[[ -z "$leftover_prs" ]] || die "leftover open verify/* PRs remain: ${leftover_prs}"

final_tags=$(gh api --paginate "repos/${sandbox_repo}/git/matching-refs/tags/" \
  --jq '.[].ref | sub("^refs/tags/"; "")' | jq -R . | jq -s 'sort')
final_releases=$(gh api --paginate "repos/${sandbox_repo}/releases" --jq '.[].id' | jq -s 'sort')
jq -en --argjson got "$final_tags" --argjson want "$baseline_tags_json" '($got | sort) == ($want | sort)' >/dev/null \
  || die "leftover tags mismatch baseline: got=${final_tags} want=${baseline_tags_json}"
jq -en --argjson got "$final_releases" --argjson want "$baseline_releases_json" '($got | sort) == ($want | sort)' >/dev/null \
  || die "leftover releases mismatch baseline: got=${final_releases} want=${baseline_releases_json}"

jq -n --arg sandbox_repo "$sandbox_repo" --arg run_id "$run_id" \
  --arg default_branch "$default_branch" --arg restored_sha "$final_sha" \
  '{sandbox_repo: $sandbox_repo, run_id: $run_id, default_branch: $default_branch, restored_sha: $restored_sha, clean: true}'
