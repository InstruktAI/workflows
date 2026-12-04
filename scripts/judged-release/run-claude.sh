#!/usr/bin/env bash
# Run pinned native Claude CLI inside the gitless read-only evidence workspace.
set -euo pipefail

SCRIPTS_DIR="${SCRIPTS_DIR:?}"
EVIDENCE_DIR="${EVIDENCE_DIR:?}"
ATTEMPT_DIR="${ATTEMPT_DIR:?}"
TOOL_BIN_DIR="${TOOL_BIN_DIR:?}"
AI_TASK="${AI_TASK:?}"
SLOT="${SLOT:?}"
CLAUDE_MODEL="${CLAUDE_MODEL:-}"
CLAUDE_CODE_OAUTH_TOKEN="${CLAUDE_CODE_OAUTH_TOKEN:-}"
MAX_TURNS="${MAX_TURNS:-25}"
TIMEOUT_SECS="${TIMEOUT_SECS:-720}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?}"

mkdir -p "$ATTEMPT_DIR"
work="$(mktemp -d)"
chmod 0700 "$work"
trap 'rm -rf "$work"' EXIT

secrets_file="${work}/secrets.txt"
: > "$secrets_file"
chmod 0600 "$secrets_file"
if [[ -n "$CLAUDE_CODE_OAUTH_TOKEN" ]]; then
  printf '::add-mask::%s\n' "$CLAUDE_CODE_OAUTH_TOKEN"
  printf '%s\n' "$CLAUDE_CODE_OAUTH_TOKEN" >> "$secrets_file"
fi

scrub_stdin() {
  [[ ! -s "$secrets_file" ]] && { cat; return 0; }
  awk -v sf="$secrets_file" '
    BEGIN { while ((getline s < sf) > 0) if (length(s) > 0) pats[++n] = s; close(sf) }
    { line = $0; for (i = 1; i <= n; i++) { p = pats[i]; pl = length(p); o = ""; while ((k = index(line, p)) > 0) { o = o substr(line, 1, k - 1) "[REDACTED]"; line = substr(line, k + pl) } line = o line } print line }
  '
}

record_and_exit() {
  local valid="$1" category="$2" raw_reason="$3" report_file="${4:-}"
  local clean_reason report_json="null"
  clean_reason="$(printf '%s' "$raw_reason" | tr '\r\n' '  ' | scrub_stdin | head -c 500)"
  [[ -n "$report_file" && -f "$report_file" ]] && report_json="$(cat "$report_file")"
  jq -n --argjson slot "$SLOT" --argjson valid "$valid" --arg cat "$category" --arg reason "$clean_reason" --argjson rep "$report_json" \
    '{slot: $slot, provider: "claude", valid: $valid, category: $cat, reason: $reason, report: $rep}' > "${ATTEMPT_DIR}/attempt.json"
  printf 'valid=%s\n' "$valid" >> "$GITHUB_OUTPUT"
  [[ "$valid" == "true" ]] && exit 0 || exit 1
}

verify_manifest() {
  [[ -f "${EVIDENCE_DIR}/MANIFEST.sha256" ]] || return 1
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$EVIDENCE_DIR" && sha256sum --check --strict MANIFEST.sha256 >/dev/null)
  else
    (cd "$EVIDENCE_DIR" && shasum -a 256 -c MANIFEST.sha256 >/dev/null)
  fi
}

verify_manifest || record_and_exit false bundle-invalid "evidence MANIFEST.sha256 verification failed"
[[ -n "$CLAUDE_CODE_OAUTH_TOKEN" ]] || record_and_exit false missing-credentials "CLAUDE_CODE_OAUTH_TOKEN is not configured"
[[ -x "${TOOL_BIN_DIR}/claude" ]] || record_and_exit false execution-failed "pinned claude binary is not installed"

schema_content="$(cat "${EVIDENCE_DIR}/schema.json")"
claude_args=(
  -p --restricted --safe-mode
  --tools "Read,Glob,Grep" --allowedTools "Read,Glob,Grep" --disallowedTools "mcp__*"
  --strict-mcp-config --mcp-config '{"mcpServers":{}}' --disable-slash-commands
  --permission-mode dontAsk --permission-prompts none --no-session-persistence
  --max-turns "$MAX_TURNS" --output-format json --json-schema "$schema_content"
)
[[ -n "$CLAUDE_MODEL" ]] && claude_args+=(--model "$CLAUDE_MODEL")

mkdir -p "${work}/home" "${work}/tmp"
chmod 0700 "${work}/home" "${work}/tmp"
stdout_file="${work}/claude.stdout"
stderr_file="${work}/claude.stderr"
: > "$stdout_file"; : > "$stderr_file"
chmod 0600 "$stdout_file" "$stderr_file"

# Minimal env -i allowlist: omits ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, GITHUB_TOKEN, and runner tokens.
env_args=(
  "HOME=${work}/home" "PATH=${TOOL_BIN_DIR}:/usr/bin:/bin" "TMPDIR=${work}/tmp"
  "LANG=C.UTF-8" "LC_ALL=C.UTF-8" "CLAUDE_CODE_OAUTH_TOKEN=${CLAUDE_CODE_OAUTH_TOKEN}"
)
[[ -n "${SSL_CERT_FILE:-}" ]] && env_args+=("SSL_CERT_FILE=${SSL_CERT_FILE}")
[[ -n "${SSL_CERT_DIR:-}" ]] && env_args+=("SSL_CERT_DIR=${SSL_CERT_DIR}")

rc=0
if command -v timeout >/dev/null 2>&1; then
  (cd "$EVIDENCE_DIR" && timeout "$TIMEOUT_SECS" env -i "${env_args[@]}" "${TOOL_BIN_DIR}/claude" "${claude_args[@]}" < "${EVIDENCE_DIR}/prompt.md" > "$stdout_file" 2> "$stderr_file") || rc=$?
else
  (cd "$EVIDENCE_DIR" && env -i "${env_args[@]}" "${TOOL_BIN_DIR}/claude" "${claude_args[@]}" < "${EVIDENCE_DIR}/prompt.md" > "$stdout_file" 2> "$stderr_file") || rc=$?
fi

[[ "$rc" -eq 124 ]] && record_and_exit false timeout "claude timed out after ${TIMEOUT_SECS}s"
if [[ "$rc" -ne 0 ]]; then
  err_hint="$(head -c 400 "$stderr_file" 2>/dev/null || true)"
  [[ -z "$err_hint" ]] && err_hint="$(jq -r '.result // .error // empty' "$stdout_file" 2>/dev/null || true)"
  record_and_exit false execution-failed "claude exited ${rc}: ${err_hint:-execution error}"
fi
jq -e 'type == "object"' "$stdout_file" >/dev/null 2>&1 || record_and_exit false invalid-report "claude stdout was not a JSON object"
if jq -e '.is_error == true' "$stdout_file" >/dev/null 2>&1; then
  record_and_exit false cli-error "$(jq -r '.result // .error // "claude returned is_error=true"' "$stdout_file" 2>/dev/null || printf 'claude returned is_error=true')"
fi
if ! jq -e '.structured_output != null and (.structured_output | type == "object")' "$stdout_file" >/dev/null 2>&1; then
  record_and_exit false invalid-report "$(jq -r '.result // "claude returned no structured_output"' "$stdout_file" 2>/dev/null || printf 'claude returned no structured_output')"
fi

raw_report="${work}/raw-report.json"
valid_report="${work}/valid-report.json"
: > "$raw_report"; chmod 0600 "$raw_report"
jq '.structured_output' "$stdout_file" > "$raw_report"
if ! python3 -I "${SCRIPTS_DIR}/judge_logic.py" validate-report --kind "$AI_TASK" --report-json "$raw_report" --secrets-file "$secrets_file" --out "$valid_report" >/dev/null 2> "${work}/val.stderr"; then
  record_and_exit false invalid-report "$(cat "${work}/val.stderr")"
fi
record_and_exit true ok "" "$valid_report"
