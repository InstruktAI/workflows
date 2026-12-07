#!/usr/bin/env bash
# Deterministic Setup / Seed entrypoint for hosted GitHub Actions verification.
# Mutates only an authorized private, non-archived sandbox repository.
# Usage:
#   verification/seed-sandbox.sh \
#     --sandbox-repo InstruktAI/remote-sandbox \
#     --candidate-sha <40-char-sha> \
#     --workflow <workflow-file> \
#     --scenario <scenario> \
#     --run-id <run-id> \
#     [--runner-label ubuntu-latest] \  # sets jobs.evidence.runs-on only; does not override called workflow job runs-on
#     [--input key=value ...] \
#     [--seed-dir <dir>]
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "${SCRIPT_DIR}/.." && pwd)
# shellcheck source=verification/lib.sh
source "${SCRIPT_DIR}/lib.sh"

usage() { sed -n '4,13p' "$0" | sed 's/^# \{0,1\}//'; }

validate_seed_dir() {
  local raw="$1"
  local cleaned="$raw"
  while [[ "$cleaned" == */ && "$cleaned" != "/" ]]; do
    cleaned="${cleaned%/}"
  done
  [[ "$cleaned" != "/" ]] || die "refusing filesystem root as --seed-dir: ${raw}"
  [[ ! -L "$cleaned" ]] || die "--seed-dir must not be a symbolic link: ${raw}"
  [[ -d "$cleaned" ]] || die "--seed-dir must be an existing directory: ${raw}"

  local abs_dir
  abs_dir=$(cd -- "$cleaned" && pwd -P) || die "failed to resolve --seed-dir: ${raw}"
  [[ "$abs_dir" != "/" ]] || die "refusing filesystem root as --seed-dir: ${raw}"

  local first_symlink
  first_symlink=$(find "$abs_dir" -type l -print -quit) \
    || die "failed to scan --seed-dir for symbolic links: ${raw}"
  [[ -z "$first_symlink" ]] || die "--seed-dir must not contain symbolic links: ${first_symlink}"

  [[ ! -e "${abs_dir}/.git" ]] \
    || die "--seed-dir collides with reserved path .git: ${raw}"
  [[ ! -e "${abs_dir}/.github" || -d "${abs_dir}/.github" ]] \
    || die "--seed-dir collides with reserved directory .github: ${raw}"
  [[ ! -e "${abs_dir}/.github/workflows" || -d "${abs_dir}/.github/workflows" ]] \
    || die "--seed-dir collides with reserved directory .github/workflows: ${raw}"
  [[ ! -e "${abs_dir}/.github/workflows/verify-hosted.yml" ]] \
    || die "--seed-dir collides with reserved path .github/workflows/verify-hosted.yml: ${raw}"
  [[ ! -e "${abs_dir}/.github/verify-hosted" ]] \
    || die "--seed-dir collides with reserved path .github/verify-hosted: ${raw}"

  seed_dir="$abs_dir"
}

sandbox_repo="" candidate_sha="" workflow="" scenario="" run_id="" seed_dir=""
runner_label="ubuntu-latest"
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
    --seed-dir)      [[ $# -ge 2 && -n "$2" ]] || die "missing value for $1"; seed_dir="$2"; shift 2 ;;
    -h|--help)       usage; exit 0 ;;
    *)               die "unknown argument: $1" ;;
  esac
done

require_tools gh git jq yq python3
[[ -n "$sandbox_repo" && -n "$candidate_sha" && -n "$workflow" && -n "$scenario" && -n "$run_id" ]] \
  || die "required flags: --sandbox-repo --candidate-sha --workflow --scenario --run-id"

if [[ -n "$seed_dir" ]]; then
  validate_seed_dir "$seed_dir"
fi

validate_sandbox_repo "$sandbox_repo"
validate_sha "$candidate_sha"
validate_workflow_file "$workflow"
validate_scenario "$scenario"
validate_run_id "$run_id"
validate_runner_label "$runner_label"

default_branch=$(get_sandbox_default_branch "$sandbox_repo")
event=$(scenario_event "$scenario")
target_branch=$(scenario_target_branch "$scenario" "$default_branch" "$run_id")
seeds_release=$(scenario_seeds_release "$scenario")

if [[ "$event" == "workflow_dispatch" && ${#input_pairs[@]} -gt 0 ]]; then
  die "--input on workflow_dispatch scenarios must be passed to run-hosted.sh, not seed-sandbox.sh"
fi

# Verify candidate SHA is published on origin and fetch its workflow_call schema.
published_sha=$(gh api "repos/${WORKFLOWS_REPO}/commits/${candidate_sha}" --jq '.sha') \
  || die "candidate SHA ${candidate_sha} not found on ${WORKFLOWS_REPO}"
[[ "$published_sha" == "$candidate_sha" ]] \
  || die "resolved SHA ${published_sha} does not match ${candidate_sha}"

callee_json=$(
  gh api -H 'Accept: application/vnd.github.raw+json' \
    "repos/${WORKFLOWS_REPO}/contents/.github/workflows/${workflow}?ref=${candidate_sha}" \
    | yq -o=json '.'
) || die "failed to fetch or parse ${WORKFLOWS_REPO}/.github/workflows/${workflow}@${candidate_sha}"

jq -e '(.on | type == "object") and (.on | has("workflow_call"))' >/dev/null <<<"$callee_json" \
  || die "${workflow}@${candidate_sha} does not declare on.workflow_call"

bad_keys=$(jq -r '
  (.on.workflow_call.inputs // {}) | keys[]
  | select(. == "run_id" or . == "candidate_sha" or . == "scenario" or . == "runner_label"
           or (test("^[A-Za-z_][A-Za-z0-9_-]*$") | not))
' <<<"$callee_json")
[[ -z "$bad_keys" ]] || die "callee declares colliding or invalid workflow_call input(s): ${bad_keys}"

# Build typed static inputs for push/pull_request scenarios.
static_with_json='{}'
if [[ ${#input_pairs[@]} -gt 0 ]]; then
  for pair in "${input_pairs[@]}"; do
    validate_input_pair "$pair"
    key="${pair%%=*}"; val="${pair#*=}"
    jq -e --arg k "$key" '(.on.workflow_call.inputs // {}) | has($k)' >/dev/null <<<"$callee_json" \
      || die "--input key '${key}' is not declared in ${workflow}@${candidate_sha} on.workflow_call.inputs"
    in_type=$(jq -r --arg k "$key" '(.on.workflow_call.inputs[$k].type // "string")' <<<"$callee_json")
    case "$in_type" in
      boolean)
        [[ "$val" == "true" || "$val" == "false" ]] || die "--input ${key} expects boolean (true|false), got: ${val}"
        static_with_json=$(jq --arg k "$key" --argjson v "$val" '.[$k] = $v' <<<"$static_with_json") ;;
      number)
        [[ "$val" =~ ^-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?$ ]] || die "--input ${key} expects JSON number, got: ${val}"
        static_with_json=$(jq --arg k "$key" --argjson v "$val" '.[$k] = $v' <<<"$static_with_json") ;;
      *)
        static_with_json=$(jq --arg k "$key" --arg v "$val" '.[$k] = $v' <<<"$static_with_json") ;;
    esac
  done
fi

# Merge callee top-level and job-level permissions by max rank (write > read > none) within allowlist.
target_perms_json=$(jq '
  def allow: ["contents", "pull-requests", "checks", "statuses", "issues", "actions"];
  def rank: if . == "write" then 2 elif . == "read" then 1 else 0 end;
  def unrank: if . == 2 then "write" elif . == 1 then "read" else "none" end;
  def expand:
    if type == "object" then .
    elif . == "write-all" then (allow | map({(.): "write"}) | add)
    elif . == "read-all" then (allow | map({(.): "read"}) | add)
    else {} end;
  ([.permissions, ((.jobs // {}) | to_entries[] | .value.permissions)] | map(select(. != null) | expand)) as $maps
  | (reduce ($maps[] | to_entries[]) as $e ({};
      if (allow | index($e.key)) != null then
        ($e.value | rank) as $r | if (.[$e.key] // -1) < $r then .[$e.key] = $r else . end
      else . end
    ) | with_entries(.value |= unrank))
  | if length == 0 then {contents: "read"} else . end
' <<<"$callee_json")

# Explicit CLAUDE_CODE_OAUTH_TOKEN allowlist (never secrets: inherit; sandbox inherits unrelated org secrets).
unauth_secrets=$(jq -r '
  (.on.workflow_call.secrets // {}) | to_entries[]
  | select((.key != "CLAUDE_CODE_OAUTH_TOKEN" and .key != "claude_code_oauth_token") and (.value.required // false) == true)
  | .key
' <<<"$callee_json")
[[ -z "$unauth_secrets" ]] || die "callee requires unauthorized secret(s): ${unauth_secrets}"

target_secrets_json=$(jq '
  (.on.workflow_call.secrets // {}) | to_entries
  | map(select(.key == "CLAUDE_CODE_OAUTH_TOKEN" or .key == "claude_code_oauth_token")
        | {(.key): "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}"})
  | add // {}
' <<<"$callee_json")

workdir=$(mktemp -d)
lock_acquired=false
cleanup_on_exit() {
  local rc=$?
  [[ -n "$workdir" && -d "$workdir" ]] && rm -rf "$workdir"
  if [[ "$rc" -ne 0 && "$lock_acquired" == "true" ]]; then
    printf 'warn: seed failed after lock; running teardown for %s\n' "$run_id" >&2
    if ! "${SCRIPT_DIR}/teardown-sandbox.sh" --sandbox-repo "$sandbox_repo" --run-id "$run_id" >/dev/null; then
      printf 'error: automatic teardown failed; run manually:\n  verification/teardown-sandbox.sh --sandbox-repo %s --run-id %s\n' \
        "$sandbox_repo" "$run_id" >&2
    fi
  fi
  exit "$rc"
}
trap cleanup_on_exit EXIT

# Generate and pin-check verify-hosted.yml before mutating remote sandbox state.
generated_wf="${workdir}/verify-hosted.yml"
jq -n \
  --arg event "$event" --arg run_id "$run_id" --arg candidate_sha "$candidate_sha" \
  --arg workflow "$workflow" --arg workflows_repo "$WORKFLOWS_REPO" --arg scenario "$scenario" \
  --arg runner_label "$runner_label" --arg default_branch "$default_branch" \
  --arg target_branch "$target_branch" --arg checkout_action "$CHECKOUT_ACTION" \
  --arg upload_action "$UPLOAD_ARTIFACT_ACTION" --argjson callee "$callee_json" \
  --argjson static_with "$static_with_json" --argjson target_perms "$target_perms_json" \
  --argjson target_secrets "$target_secrets_json" '
  ($callee.on.workflow_call.inputs // {}) as $cinputs
  | (if $event == "workflow_dispatch" then
      { workflow_dispatch: { inputs: (
          { run_id: {type: "string", required: true}, candidate_sha: {type: "string", required: true},
            scenario: {type: "string", required: true},
            runner_label: {type: "string", required: false, default: $runner_label} }
          + ($cinputs | with_entries(
              (.value.type // "string") as $t
              | .value = ({ type: (if $t == "boolean" then "boolean" else "string" end),
                            required: (.value.required // false) }
                          + (if (.value | has("default")) then
                               { default: (if $t == "boolean" then .value.default else (.value.default | tostring) end) }
                             else {} end))
            ))
        ) } }
    elif $event == "push" then { push: { branches: [$target_branch] } }
    else { pull_request: { branches: [$default_branch] } } end) as $on_block
  | (if $event == "workflow_dispatch" then
      ($cinputs | with_entries(
        if (.value.type // "string") == "number" then .value = "${{ fromJSON(inputs[\u0027" + .key + "\u0027]) }}"
        else .value = "${{ inputs[\u0027" + .key + "\u0027] }}" end
      ))
    else $static_with end) as $target_with
  | ({ uses: ($workflows_repo + "/.github/workflows/" + $workflow + "@" + $candidate_sha), permissions: $target_perms }
     + (if ($target_with | length) > 0 then { with: $target_with } else {} end)
     + (if ($target_secrets | length) > 0 then { secrets: $target_secrets } else {} end)) as $target_job
  | (if $event == "workflow_dispatch" then
      { run_name: "verify-hosted ${{ inputs.run_id }}", runs_on: "${{ inputs.runner_label || \u0027ubuntu-latest\u0027 }}",
        ev_run_id: "${{ inputs.run_id }}", ev_candidate: "${{ inputs.candidate_sha }}",
        ev_scenario: "${{ inputs.scenario }}", artifact_name: "verify-evidence-${{ inputs.run_id }}" }
    else
      { run_name: ("verify-hosted " + $run_id), runs_on: $runner_label,
        ev_run_id: $run_id, ev_candidate: $candidate_sha,
        ev_scenario: $scenario, artifact_name: ("verify-evidence-" + $run_id) } end) as $ctx
  | {
      name: "verify-hosted", "run-name": $ctx.run_name, on: $on_block,
      concurrency: { group: "hosted-verify-sandbox", "cancel-in-progress": false },
      permissions: { contents: "read" },
      jobs: {
        target: $target_job,
        evidence: {
          needs: ["target"], if: "always()", "runs-on": $ctx.runs_on, permissions: { contents: "read" },
          steps: [
            { uses: $checkout_action, with: { "sparse-checkout": ".github/verify-hosted", "persist-credentials": false } },
            { name: "Write hosted verification evidence",
              env: {
                RUN_ID: $ctx.ev_run_id, ACTIONS_RUN_ID: "${{ github.run_id }}",
                RUN_ATTEMPT: "${{ github.run_attempt }}", REPOSITORY: "${{ github.repository }}",
                EVENT_NAME: "${{ github.event_name }}", GITHUB_REF_VALUE: "${{ github.ref }}",
                REF_NAME: "${{ github.ref_name }}", HEAD_REF: "${{ github.head_ref }}",
                BASE_REF: "${{ github.base_ref }}", SANDBOX_SHA: "${{ github.sha }}",
                ACTOR: "${{ github.actor }}", CANDIDATE_SHA: $ctx.ev_candidate,
                WORKFLOW_FILE: $workflow, SCENARIO: $ctx.ev_scenario,
                TARGET_RESULT: "${{ needs.target.result }}",
                TARGET_OUTPUTS_JSON: "${{ toJSON(needs.target.outputs) }}",
                OUTPUT_FILE: "${{ runner.temp }}/verify-evidence.json"
              },
              run: ".github/verify-hosted/write-evidence.sh" },
            { uses: $upload_action,
              with: { name: $ctx.artifact_name, path: "${{ runner.temp }}/verify-evidence.json",
                      "retention-days": 7, "if-no-files-found": "error" } }
          ]
        }
      }
    }
' | yq -P '
  .jobs.target.uses line_comment = "candidate"
  | .jobs.evidence.steps[0].uses line_comment = strenv(CHECKOUT_VERSION)
  | .jobs.evidence.steps[2].uses line_comment = strenv(UPLOAD_ARTIFACT_VERSION)
' >"$generated_wf"

python3 -I "${REPO_ROOT}/scripts/check-pins.py" "$generated_wf" >/dev/null \
  || die "generated verify-hosted.yml failed scripts/check-pins.py"

# Enforce max_parallel: 1 before mutating remote sandbox.
active_locks=$(list_baseline_tags "$sandbox_repo")
[[ -z "$active_locks" ]] || die "sandbox ${sandbox_repo} is locked by active baseline tag(s): ${active_locks}"

baseline_tags_json=$(gh api --paginate "repos/${sandbox_repo}/git/matching-refs/tags/" \
  --jq '.[].ref | sub("^refs/tags/"; "")' | jq -R . | jq -s .)
baseline_releases_json=$(gh api --paginate "repos/${sandbox_repo}/releases" --jq '.[].id' | jq -s .)

clone_dir="${workdir}/sandbox"
git_sandbox() { git -C "$clone_dir" -c user.name=hosted-verify -c user.email=hosted-verify@invalid "$@"; }
gh repo clone "$sandbox_repo" "$clone_dir" -- --depth=1 --branch "$default_branch" --quiet \
  || die "failed to clone ${sandbox_repo}"
baseline_sha=$(git_sandbox rev-parse HEAD)

baseline_meta=$(jq -cn \
  --arg baseline_sha "$baseline_sha" --arg default_branch "$default_branch" \
  --argjson baseline_tags "$baseline_tags_json" --argjson baseline_release_ids "$baseline_releases_json" \
  '{baseline_sha: $baseline_sha, default_branch: $default_branch, baseline_tags: $baseline_tags, baseline_release_ids: $baseline_release_ids}')

git_sandbox tag -a "verify-baseline/${run_id}" -m "$baseline_meta" "$baseline_sha"
git_sandbox push --quiet origin "refs/tags/verify-baseline/${run_id}"

# Re-check for a concurrent lock race; release only our own tag if another raced in.
post_locks=$(list_baseline_tags "$sandbox_repo")
if [[ "$post_locks" != "refs/tags/verify-baseline/${run_id}" ]]; then
  gh api -X DELETE "repos/${sandbox_repo}/git/refs/tags/verify-baseline/${run_id}" >/dev/null 2>&1 || true
  die "concurrent sandbox lock race detected on ${sandbox_repo}; active tags: ${post_locks}"
fi
lock_acquired=true

# Seed baseline release before verify-hosted.yml exists so no unintended run fires.
if [[ "$seeds_release" == "true" ]]; then
  printf 'run_id=%s\nstage=baseline\n' "$run_id" >"${clone_dir}/verify-seed.txt"
  git_sandbox add verify-seed.txt
  git_sandbox commit --quiet -m "verify(${run_id}): seed baseline release commit"
  git_sandbox push --quiet origin "HEAD:refs/heads/${default_branch}"
  git_sandbox tag -a v0.1.0 -m "Deterministic hosted verification baseline release."
  git_sandbox push --quiet origin refs/tags/v0.1.0
  gh release create v0.1.0 -R "$sandbox_repo" --verify-tag \
    --title "v0.1.0" --notes "Deterministic hosted verification baseline release." >/dev/null
  printf 'run_id=%s\nstage=candidate\n' "$run_id" >"${clone_dir}/verify-seed.txt"
  git_sandbox add verify-seed.txt
fi

[[ "$target_branch" == "$default_branch" ]] || git_sandbox checkout --quiet -b "$target_branch"

if [[ -n "$seed_dir" ]]; then
  git_sandbox rm -rf --quiet --ignore-unmatch -- .
  cp -R "${seed_dir}/." "${clone_dir}/"
fi

mkdir -p "${clone_dir}/.github/workflows" "${clone_dir}/.github/verify-hosted"
cp "$generated_wf" "${clone_dir}/.github/workflows/verify-hosted.yml"
cp "${SCRIPT_DIR}/write-evidence.sh" "${clone_dir}/.github/verify-hosted/write-evidence.sh"
chmod 0755 "${clone_dir}/.github/verify-hosted/write-evidence.sh"

if [[ -n "$seed_dir" ]]; then
  git_sandbox add -A
  git_sandbox add -f .github/workflows/verify-hosted.yml .github/verify-hosted/write-evidence.sh
else
  git_sandbox add .github/workflows/verify-hosted.yml .github/verify-hosted/write-evidence.sh
fi
git_sandbox commit --quiet -m "verify(${run_id}): seed ${workflow}@${candidate_sha} (${scenario})"
seeded_sha=$(git_sandbox rev-parse HEAD)
git_sandbox push --quiet origin "HEAD:refs/heads/${target_branch}"

pr_number=""
if [[ "$scenario" == "pull-request" ]]; then
  pr_url=$(gh pr create -R "$sandbox_repo" --base "$default_branch" --head "$target_branch" \
    --title "verify: ${run_id}" --body "Automated hosted verification run ${run_id}.")
  pr_number="${pr_url##*/}"
fi

jq -n --arg sandbox_repo "$sandbox_repo" --arg run_id "$run_id" --arg scenario "$scenario" \
  --arg target_branch "$target_branch" --arg seeded_sha "$seeded_sha" \
  --arg baseline_sha "$baseline_sha" --arg pr_number "$pr_number" \
  '{sandbox_repo: $sandbox_repo, run_id: $run_id, scenario: $scenario, target_branch: $target_branch,
    seeded_sha: $seeded_sha, baseline_sha: $baseline_sha}
   + (if $pr_number != "" then { pr_number: ($pr_number | tonumber) } else {} end)'
