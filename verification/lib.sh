# shellcheck shell=bash
# Shared validation, private-sandbox guards, scenario mapping, and GitHub API
# helpers for the hosted GitHub Actions verification harness.
# Strictly Bash 3.2-compatible (macOS /usr/bin/env bash).

# Exported so sourcing scripts and standalone shellcheck runs treat these
# non-secret repository/action constants as shared across entrypoints.
export WORKFLOWS_REPO="InstruktAI/workflows"
export CHECKOUT_ACTION="actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
export CHECKOUT_VERSION="v7.0.1"
export UPLOAD_ARTIFACT_ACTION="actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
export UPLOAD_ARTIFACT_VERSION="v7.0.2"
export SANDBOX_DEFAULT_BRANCH=""

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

require_tools() {
  local tool
  for tool in "$@"; do
    command -v "$tool" >/dev/null 2>&1 || die "required tool not found: ${tool}"
  done
}

validate_sandbox_repo() {
  local repo="${1:-}"
  [[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || die "invalid --sandbox-repo: ${repo}"
  local meta
  meta=$(gh api "repos/${repo}" --jq '{private, archived, default_branch}') \
    || die "failed to query sandbox repository ${repo}"
  local is_private is_archived default_branch
  is_private=$(jq -r '.private' <<<"$meta")
  is_archived=$(jq -r '.archived' <<<"$meta")
  default_branch=$(jq -r '.default_branch // ""' <<<"$meta")
  [[ "$is_private" == "true" ]] || die "refusing to mutate non-private sandbox repository: ${repo}"
  [[ "$is_archived" == "false" ]] || die "refusing to mutate archived sandbox repository: ${repo}"
  [[ "$default_branch" =~ ^[A-Za-z0-9._/-]+$ ]] || die "unexpected default branch on ${repo}: ${default_branch}"
  SANDBOX_DEFAULT_BRANCH="$default_branch"
}

get_sandbox_default_branch() {
  local repo="${1:-}"
  if [[ -z "$SANDBOX_DEFAULT_BRANCH" ]]; then
    validate_sandbox_repo "$repo"
  fi
  printf '%s\n' "$SANDBOX_DEFAULT_BRANCH"
}

validate_sha() {
  local sha="${1:-}"
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid 40-char lowercase --candidate-sha: ${sha}"
}

validate_run_id() {
  local run_id="${1:-}"
  [[ "$run_id" =~ ^[A-Za-z0-9._-]{1,80}$ && "$run_id" != *..* && "$run_id" != -* && "$run_id" != .* ]] \
    || die "invalid --run-id (allowed [A-Za-z0-9._-]{1,80}, no '..' or leading '-' or '.'): ${run_id}"
}

validate_workflow_file() {
  local file="${1:-}"
  [[ "$file" =~ ^[A-Za-z0-9._-]+\.yml$ && "$file" != *..* ]] \
    || die "invalid --workflow filename (expected <name>.yml): ${file}"
}

validate_runner_label() {
  local label="${1:-}"
  [[ "$label" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid --runner-label: ${label}"
}

validate_scenario() {
  local scenario="${1:-}"
  case "$scenario" in
    workflow-dispatch|workflow-dispatch-with-release|push-main|push-main-with-release|push-branch|pull-request)
      return 0
      ;;
    *)
      die "unsupported --scenario: ${scenario}"
      ;;
  esac
}

validate_input_pair() {
  local pair="${1:-}"
  [[ "$pair" == *=* ]] || die "invalid --input (expected key=value): ${pair}"
  local key="${pair%%=*}"
  [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_-]*$ ]] || die "invalid --input key: ${key}"
}

scenario_event() {
  case "${1:-}" in
    workflow-dispatch|workflow-dispatch-with-release) printf 'workflow_dispatch\n' ;;
    push-main|push-main-with-release|push-branch)     printf 'push\n' ;;
    pull-request)                                     printf 'pull_request\n' ;;
    *) die "unsupported scenario: ${1:-}" ;;
  esac
}

scenario_target_branch() {
  local scenario="${1:-}"
  local default_branch="${2:-}"
  local run_id="${3:-}"
  case "$scenario" in
    workflow-dispatch|workflow-dispatch-with-release|push-main|push-main-with-release)
      printf '%s\n' "$default_branch"
      ;;
    push-branch|pull-request)
      printf 'verify/%s\n' "$run_id"
      ;;
    *)
      die "unsupported scenario: ${scenario}"
      ;;
  esac
}

scenario_seeds_release() {
  case "${1:-}" in
    workflow-dispatch-with-release|push-main-with-release) printf 'true\n' ;;
    *) printf 'false\n' ;;
  esac
}

list_baseline_tags() {
  local repo="${1:-}"
  gh api --paginate "repos/${repo}/git/matching-refs/tags/verify-baseline/" --jq '.[].ref'
}
