#!/usr/bin/env bash
# CodexAuthStream artifact I/O, age encryption/decryption, token masking, and provenance verification.
# Subcommands: seed | check-stream | restore-and-begin | confirm-artifact | settle
set -euo pipefail

[[ $# -eq 1 ]] || { printf 'Usage: %s <seed|check-stream|restore-and-begin|confirm-artifact|settle>\n' "$0" >&2; exit 1; }
SUBCMD="$1"
SCRIPTS_DIR="${SCRIPTS_DIR:?}"
TOOL_BIN_DIR="${TOOL_BIN_DIR:-}"
REPO="${REPO:?}"
RUN_ID="${RUN_ID:?}"
RUN_ATTEMPT="${RUN_ATTEMPT:-1}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?}"

work="$(mktemp -d)"
chmod 0700 "$work"
trap 'rm -rf "$work"' EXIT

sha256_file() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
sha256_str() { if command -v sha256sum >/dev/null 2>&1; then printf '%s' "$1" | sha256sum | awk '{print $1}'; else printf '%s' "$1" | shasum -a 256 | awk '{print $1}'; fi; }
age_bin() { if [[ -n "$TOOL_BIN_DIR" && -x "${TOOL_BIN_DIR}/$1" ]]; then printf '%s' "${TOOL_BIN_DIR}/$1"; else command -v "$1"; fi; }

mask_auth_tokens() {
  local auth_file="$1" secrets_out="${2:-}"
  if [[ -n "$secrets_out" ]]; then touch "$secrets_out"; chmod 0600 "$secrets_out"; fi
  while IFS= read -r tok; do
    [[ -z "$tok" ]] && continue
    printf '::add-mask::%s\n' "$tok"
    if [[ -n "$secrets_out" ]]; then printf '%s\n' "$tok" >> "$secrets_out"; fi
  done < <(jq -r 'paths(scalars) as $p | getpath($p) | select(type == "string" and length > 0) | select(($p[-1] | tostring | test("token|secret|key|credential|password|cookie|jwt"; "i")) and ($p[-1] | tostring | test("^(auth_mode|last_refresh)$") | not))' "$auth_file")
}

prepare_age_identity() {
  local id_val="${CODEX_AUTH_AGE_IDENTITY:-}"
  [[ -n "$id_val" ]] || return 1
  printf '::add-mask::%s\n' "$id_val"
  AGE_KEY_FILE="${work}/age.key"
  : > "$AGE_KEY_FILE"; chmod 0600 "$AGE_KEY_FILE"
  printf '%s\n' "$id_val" > "$AGE_KEY_FILE"
  AGE_RECIPIENT="$("$(age_bin age-keygen)" -y "$AGE_KEY_FILE")"
  RECIPIENT_SHA256="$(sha256_str "$AGE_RECIPIENT")"
}

resolve_workflow_path() { if [[ -n "${WORKFLOW_PATH:-}" ]]; then printf '%s' "$WORKFLOW_PATH"; else gh api "/repos/${REPO}/actions/runs/${RUN_ID}" | jq -r '.path'; fi; }

fetch_and_verify_chain() {
  local mode="$1" out_json="$2" wf_path="$3" branch="$4"
  ENVELOPES_DIR="${work}/envelopes"
  mkdir -p "$ENVELOPES_DIR"
  gh api --paginate --slurp "/repos/${REPO}/actions/artifacts?per_page=100" | jq '[.[] | .artifacts[]?]' > "${work}/artifacts.json"
  printf '{}\n' > "${work}/runs.json"

  while IFS=$'\t' read -r aid rid; do
    [[ -z "$aid" || -z "$rid" ]] && continue
    if ! jq -e --arg r "$rid" 'has($r)' "${work}/runs.json" >/dev/null; then
      run_json="$(gh api "/repos/${REPO}/actions/runs/${rid}" 2>/dev/null || printf 'null')"
      if [[ "$run_json" != "null" ]]; then
        jq --arg r "$rid" --argjson v "$run_json" '. + {($r): $v}' "${work}/runs.json" > "${work}/runs.tmp"
        mv "${work}/runs.tmp" "${work}/runs.json"
      fi
    fi
    if jq -e --arg r "$rid" --arg repo "$REPO" --arg br "$branch" --arg wp "$wf_path" '
      .[$r] != null and .[$r].repository.full_name == $repo
      and (.[$r].head_repository == null or (.[$r].head_repository.full_name == $repo and (.[$r].head_repository.fork | not)))
      and .[$r].head_branch == $br and .[$r].path == $wp
      and (.[$r].event == "schedule" or .[$r].event == "push" or .[$r].event == "workflow_dispatch")
    ' "${work}/runs.json" >/dev/null; then
      mkdir -p "${ENVELOPES_DIR}/${aid}"
      if gh api "/repos/${REPO}/actions/artifacts/${aid}/zip" > "${work}/art-${aid}.zip" 2>/dev/null; then
        unzip -qo "${work}/art-${aid}.zip" -d "${ENVELOPES_DIR}/${aid}" || true
      fi
    fi
  done < <(jq -r '.[] | select((.name | startswith("codex-auth-")) and (.expired | not) and (.workflow_run.id != null)) | "\(.id)\t\(.workflow_run.id)"' "${work}/artifacts.json")

  local rc=0
  python3 -I "${SCRIPTS_DIR}/judge_logic.py" verify-auth-chain \
    --mode "$mode" --artifacts-json "${work}/artifacts.json" --runs-json "${work}/runs.json" \
    --envelopes-dir "$ENVELOPES_DIR" --repository "$REPO" --default-branch "$branch" \
    --workflow-path "$wf_path" --recipient-sha256 "$RECIPIENT_SHA256" > "$out_json" || rc=$?
  return "$rc"
}

write_envelope() {
  local out_file="$1" phase="$2" gen="$3" wp="$4" br="$5" ev="$6" sha="$7" pred="$8" cp="$9" ct_sha="${10}" reseed="${11}" ts="${12}"
  jq -n \
    --arg ph "$phase" --argjson g "$gen" --arg repo "$REPO" --arg wp "$wp" --arg ev "$ev" \
    --arg ref "refs/heads/${br}" --argjson rid "$RUN_ID" --argjson ratt "$RUN_ATTEMPT" --arg sha "$sha" \
    --argjson pred "$pred" --argjson cp "$cp" --arg ct "$ct_sha" --arg rcpt "$RECIPIENT_SHA256" \
    --arg ts "$ts" --argjson rs "$reseed" \
    '{schema_version:1, phase:$ph, generation:$g, workflow_producer:{repository:$repo, workflow_path:$wp, event:$ev, ref:$ref, run_id:$rid, run_attempt:$ratt, head_sha:$sha}, predecessor:$pred, begin_checkpoint:$cp, ciphertext_sha256:$ct, age_recipient_sha256:$rcpt, refreshed_at:$ts, reseed:$rs}' \
    > "$out_file"
}

case "$SUBCMD" in
  seed)
    OPERATION="${OPERATION:?}"; DEFAULT_BRANCH="${DEFAULT_BRANCH:?}"; EVENT_NAME="${EVENT_NAME:?}"; CAPTURED_SHA="${CAPTURED_SHA:?}"; STAGE_DIR="${STAGE_DIR:?}"
    prepare_age_identity || { printf '::error::CODEX_AUTH_AGE_IDENTITY is not configured in codex-environment\n' >&2; exit 1; }
    [[ -n "${CODEX_AUTH_SEED:-}" ]] || { printf '::error::CODEX_AUTH_SEED is not configured in codex-environment\n' >&2; exit 1; }
    seed_file="${work}/seed.json"; : > "$seed_file"; chmod 0600 "$seed_file"
    printf '%s' "$CODEX_AUTH_SEED" > "$seed_file"
    jq -e 'type == "object"' "$seed_file" >/dev/null 2>&1 || { printf '::error::CODEX_AUTH_SEED must be a valid JSON object\n' >&2; exit 1; }
    mask_auth_tokens "$seed_file"
    wf_path="$(resolve_workflow_path)"
    if ! fetch_and_verify_chain "$OPERATION" "${work}/chain.json" "$wf_path" "$DEFAULT_BRANCH"; then
      printf '::error::%s\n' "$(jq -r '.reason // "seed verification failed"' "${work}/chain.json" 2>/dev/null || printf 'seed verification failed')" >&2
      exit 1
    fi
    gen="$(jq -r '.next_generation' "${work}/chain.json")"
    reseed_flag="$(jq -r '.reseed' "${work}/chain.json")"
    pred_json="$(jq -c '.predecessor' "${work}/chain.json")"
    rm -rf "$STAGE_DIR"; mkdir -p "$STAGE_DIR"
    "$(age_bin age)" -r "$AGE_RECIPIENT" -o "${STAGE_DIR}/auth-state.age" "$seed_file"
    write_envelope "${STAGE_DIR}/auth-envelope.json" "seeded" "$gen" "$wf_path" "$DEFAULT_BRANCH" "$EVENT_NAME" "$CAPTURED_SHA" "$pred_json" "null" "$(sha256_file "${STAGE_DIR}/auth-state.age")" "$reseed_flag" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'artifact_name=codex-auth-g%s-seeded-%s-%s\ngeneration=%s\nreleased=false\ndry_run=false\ndecision_mode=%s\nnotes_truncated_for_github_release=false\n' \
      "$gen" "$RUN_ID" "$RUN_ATTEMPT" "$gen" "$OPERATION" >> "$GITHUB_OUTPUT"
    ;;

  check-stream)
    DEFAULT_BRANCH="${DEFAULT_BRANCH:?}"
    if ! prepare_age_identity; then
      msg="Codex keepalive skipped: CODEX_AUTH_AGE_IDENTITY is not configured; seed Codex auth before relying on fallback."
      printf '::warning::%s\n' "$msg"
      [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] && printf '### Codex Keepalive\n\n- %s\n' "$msg" >> "$GITHUB_STEP_SUMMARY"
      printf 'status=missing\nneeds_refresh=false\n' >> "$GITHUB_OUTPUT"
      exit 0
    fi
    wf_path="$(resolve_workflow_path)"
    fetch_and_verify_chain "check" "${work}/chain.json" "$wf_path" "$DEFAULT_BRANCH"
    status="$(jq -r '.status' "${work}/chain.json")"
    needs_refresh="$(jq -r '.needs_refresh' "${work}/chain.json")"
    if [[ "$status" != "ok" ]]; then
      reason="$(jq -r '.reason // "Codex auth stream requires reseed"' "${work}/chain.json")"
      printf '::warning::Codex keepalive: %s\n' "$reason"
      [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] && printf "### Codex Keepalive\n\n- Status: \`%s\` — %s\n" "$status" "$reason" >> "$GITHUB_STEP_SUMMARY"
      printf 'status=%s\nneeds_refresh=false\n' "$status" >> "$GITHUB_OUTPUT"
      exit 0
    fi
    printf 'status=ok\nneeds_refresh=%s\nage_days=%s\n' "$needs_refresh" "$(jq -r '.age_days' "${work}/chain.json")" >> "$GITHUB_OUTPUT"
    ;;

  restore-and-begin)
    DEFAULT_BRANCH="${DEFAULT_BRANCH:?}"; EVENT_NAME="${EVENT_NAME:?}"; CAPTURED_SHA="${CAPTURED_SHA:?}"
    CODEX_HOME="${CODEX_HOME:?}"; STATE_DIR="${STATE_DIR:?}"; BEGUN_STAGE_DIR="${BEGUN_STAGE_DIR:?}"; SECRETS_FILE="${SECRETS_FILE:?}"
    mkdir -p "$CODEX_HOME" "$STATE_DIR" "$BEGUN_STAGE_DIR"; chmod 0700 "$CODEX_HOME" "$STATE_DIR"
    prepare_age_identity || { printf 'CODEX_AUTH_AGE_IDENTITY is not configured in codex-environment\n' > "${STATE_DIR}/auth-error.txt"; exit 1; }
    wf_path="$(resolve_workflow_path)"
    if ! fetch_and_verify_chain "restore" "${work}/chain.json" "$wf_path" "$DEFAULT_BRANCH"; then
      jq -r '.reason // "Codex auth restore failed"' "${work}/chain.json" > "${STATE_DIR}/auth-error.txt" 2>/dev/null || printf 'Codex auth restore failed\n' > "${STATE_DIR}/auth-error.txt"
      exit 1
    fi
    head_id="$(jq -r '.head_artifact_id' "${work}/chain.json")"
    next_gen="$(jq -r '.next_generation' "${work}/chain.json")"
    head_json="$(jq -c '.head' "${work}/chain.json")"
    pred_refreshed="$(jq -r '.refreshed_at' "${work}/chain.json")"
    ct_src="${ENVELOPES_DIR}/${head_id}/auth-state.age"
    auth_dest="${CODEX_HOME}/auth.json"; : > "$auth_dest"; chmod 0600 "$auth_dest"
    "$(age_bin age)" -d -i "$AGE_KEY_FILE" -o "$auth_dest" "$ct_src" || { printf 'failed to decrypt Codex auth ciphertext\n' > "${STATE_DIR}/auth-error.txt"; exit 1; }
    mask_auth_tokens "$auth_dest" "$SECRETS_FILE"
    rm -rf "$BEGUN_STAGE_DIR"; mkdir -p "$BEGUN_STAGE_DIR"
    cp "$ct_src" "${BEGUN_STAGE_DIR}/auth-state.age"
    write_envelope "${BEGUN_STAGE_DIR}/auth-envelope.json" "begun" "$next_gen" "$wf_path" "$DEFAULT_BRANCH" "$EVENT_NAME" "$CAPTURED_SHA" "$head_json" "null" "$(sha256_file "${BEGUN_STAGE_DIR}/auth-state.age")" "false" "$pred_refreshed"
    art_name="codex-auth-g${next_gen}-begun-${RUN_ID}-${RUN_ATTEMPT}"
    jq -n --argjson gen "$next_gen" --argjson pred "$head_json" --arg wp "$wf_path" --arg rcpt "$RECIPIENT_SHA256" --arg name "$art_name" --arg ref "$pred_refreshed" \
      '{generation:$gen, predecessor:$pred, workflow_path:$wp, age_recipient_sha256:$rcpt, begun_artifact_name:$name, predecessor_refreshed_at:$ref}' > "${STATE_DIR}/begin-meta.json"
    printf 'begun_artifact_name=%s\ngeneration=%s\n' "$art_name" "$next_gen" >> "$GITHUB_OUTPUT"
    ;;

  confirm-artifact)
    ARTIFACT_NAME="${ARTIFACT_NAME:?}"; CONFIRM_OUT_JSON="${CONFIRM_OUT_JSON:-}"; GENERATION="${GENERATION:-0}"
    found=""
    for _ in 1 2 3 4 5; do
      found="$(gh api --paginate --slurp "/repos/${REPO}/actions/runs/${RUN_ID}/artifacts?per_page=100" | jq -c --arg n "$ARTIFACT_NAME" '[.[] | .artifacts[]? | select(.name == $n and (.expired | not))] | last // empty')"
      [[ -n "$found" ]] && break
      sleep 2
    done
    if [[ -z "$found" ]]; then
      printf '::error::failed to confirm uploaded artifact %s on run %s\n' "$ARTIFACT_NAME" "$RUN_ID" >&2
      printf 'confirmed=false\n' >> "$GITHUB_OUTPUT"; exit 1
    fi
    if [[ -n "$CONFIRM_OUT_JSON" ]]; then
      printf '%s\n' "$found" | jq --argjson gen "$GENERATION" --argjson rid "$RUN_ID" --argjson ratt "$RUN_ATTEMPT" \
        '{artifact_id:.id, name:.name, digest:(.digest // ""), generation:$gen, run_id:$rid, run_attempt:$ratt}' > "$CONFIRM_OUT_JSON"
    fi
    printf 'confirmed=true\n' >> "$GITHUB_OUTPUT"
    ;;

  settle)
    DEFAULT_BRANCH="${DEFAULT_BRANCH:?}"; EVENT_NAME="${EVENT_NAME:?}"; CAPTURED_SHA="${CAPTURED_SHA:?}"
    CODEX_HOME="${CODEX_HOME:?}"; STATE_DIR="${STATE_DIR:?}"; SETTLE_STAGE_DIR="${SETTLE_STAGE_DIR:?}"; SECRETS_FILE="${SECRETS_FILE:?}"
    prepare_age_identity || { printf '::error::CODEX_AUTH_AGE_IDENTITY unavailable during settle\n' >&2; exit 1; }
    auth_file="${CODEX_HOME}/auth.json"
    if [[ ! -f "$auth_file" ]] || ! jq -e 'type == "object"' "$auth_file" >/dev/null 2>&1; then
      printf '::error::post-run Codex auth.json missing or invalid during settle\n' >&2; exit 1
    fi
    mask_auth_tokens "$auth_file" "$SECRETS_FILE"
    gen="$(jq -r '.generation' "${STATE_DIR}/begin-meta.json")"
    pred_json="$(jq -c '.predecessor' "${STATE_DIR}/begin-meta.json")"
    wf_path="$(jq -r '.workflow_path' "${STATE_DIR}/begin-meta.json")"
    pred_refreshed="$(jq -r '.predecessor_refreshed_at' "${STATE_DIR}/begin-meta.json")"
    cp_json="$(jq -c '.' "${STATE_DIR}/begin-confirmed.json")"
    # Persistence is not freshness: advance refreshed_at only on confirmed zero-exit codex exec.
    exec_rc="$(tr -d '[:space:]' < "${STATE_DIR}/codex-exit-code.txt" 2>/dev/null || printf '1')"
    if [[ "$exec_rc" == "0" ]]; then settle_ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; else settle_ts="$pred_refreshed"; fi
    rm -rf "$SETTLE_STAGE_DIR"; mkdir -p "$SETTLE_STAGE_DIR"
    "$(age_bin age)" -r "$AGE_RECIPIENT" -o "${SETTLE_STAGE_DIR}/auth-state.age" "$auth_file"
    rm -f "$auth_file"
    write_envelope "${SETTLE_STAGE_DIR}/auth-envelope.json" "settled" "$gen" "$wf_path" "$DEFAULT_BRANCH" "$EVENT_NAME" "$CAPTURED_SHA" "$pred_json" "$cp_json" "$(sha256_file "${SETTLE_STAGE_DIR}/auth-state.age")" "false" "$settle_ts"
    printf 'settle_artifact_name=codex-auth-g%s-settled-%s-%s\ngeneration=%s\nready=true\n' "$gen" "$RUN_ID" "$RUN_ATTEMPT" "$gen" >> "$GITHUB_OUTPUT"
    ;;

  *) printf '::error::unknown codex-auth subcommand: %s\n' "$SUBCMD" >&2; exit 1 ;;
esac
