#!/usr/bin/env bash
# Codex AppArmor/bwrap sandbox preflight, isolated codex exec, and post-settle attempt finalization.
# Step-level secret isolation: never receives CODEX_AUTH_AGE_IDENTITY or GITHUB_TOKEN.
# Subcommands: sandbox-preflight | exec-judge | exec-keepalive | finalize-attempt | keepalive-summary
set -euo pipefail

[[ $# -eq 1 ]] || { printf 'Usage: %s <sandbox-preflight|exec-judge|exec-keepalive|finalize-attempt|keepalive-summary>\n' "$0" >&2; exit 1; }
SUBCMD="$1"
SCRIPTS_DIR="${SCRIPTS_DIR:?}"
TOOL_BIN_DIR="${TOOL_BIN_DIR:-}"
STATE_DIR="${STATE_DIR:?}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?}"

mkdir -p "$STATE_DIR"; chmod 0700 "$STATE_DIR"

codex_bin() { if [[ -n "$TOOL_BIN_DIR" && -x "${TOOL_BIN_DIR}/codex" ]]; then printf '%s' "${TOOL_BIN_DIR}/codex"; else command -v codex; fi; }

write_codex_profile() {
  local codex_home="$1" ws="$2" ctrl="$3" bin_path="$4"
  local ws_real ctrl_real bin_real
  ws_real="$(cd "$ws" && pwd -P)"
  ctrl_real="$(cd "$ctrl" && pwd -P)"
  bin_real="$(cd "$(dirname "$bin_path")" && pwd -P)/$(basename "$bin_path")"
  mkdir -p "$codex_home"; chmod 0700 "$codex_home"; rm -f "${codex_home}/config.toml"
  cat > "${codex_home}/release-inspector.config.toml" <<TOML
approval_policy = "never"
sandbox_mode = "read-only"
default_permissions = "release-inspector"
cli_auth_credentials_store = "file"
web_search = "disabled"
project_doc_max_bytes = 0

[permissions.release-inspector.filesystem]
":root" = "deny"
":minimal" = "read"
":slash_tmp" = "deny"
"/proc" = "deny"
"/run" = "deny"
"/var/run" = "deny"
"${ws_real}" = "read"
"${bin_real}" = "read"
"${ctrl_real}" = "deny"

[permissions.release-inspector.network]
enabled = false

[mcp_servers]
TOML
  chmod 0600 "${codex_home}/release-inspector.config.toml"
}

record_and_exit() {
  local attempt_dir="$1" slot="$2" valid="$3" cat="$4" raw_reason="$5" sf="${6:-}" report_file="${7:-}"
  mkdir -p "$attempt_dir"
  local clean_reason report_json="null"
  clean_reason="$(printf '%s' "$raw_reason" | tr '\r\n' '  ' | python3 -I "${SCRIPTS_DIR}/judge_logic.py" scrub --secrets-file "${sf:-/dev/null}" | head -c 500)"
  [[ -n "$report_file" && -f "$report_file" ]] && report_json="$(cat "$report_file")"
  jq -n --argjson slot "$slot" --argjson valid "$valid" --arg cat "$cat" --arg reason "$clean_reason" --argjson rep "$report_json" \
    '{slot:$slot, provider:"codex", valid:$valid, category:$cat, reason:$reason, report:$rep}' > "${attempt_dir}/attempt.json"
  printf 'valid=%s\n' "$valid" >> "$GITHUB_OUTPUT"
  [[ "$valid" == "true" ]] && exit 0 || exit 1
}

fail_pre() { printf '%s\n' "$1" > "${STATE_DIR}/preflight-error.txt"; exit 1; }

case "$SUBCMD" in
  sandbox-preflight)
    EVIDENCE_DIR="${EVIDENCE_DIR:-}"
    if [[ -n "$EVIDENCE_DIR" ]]; then
      [[ -f "${EVIDENCE_DIR}/MANIFEST.sha256" ]] || fail_pre "evidence MANIFEST.sha256 missing"
      if command -v sha256sum >/dev/null 2>&1; then
        (cd "$EVIDENCE_DIR" && sha256sum --check --strict MANIFEST.sha256 >/dev/null) || fail_pre "evidence MANIFEST.sha256 invalid"
      else
        (cd "$EVIDENCE_DIR" && shasum -a 256 -c MANIFEST.sha256 >/dev/null) || fail_pre "evidence MANIFEST.sha256 invalid"
      fi
    fi

    # Load scoped Ubuntu AppArmor /usr/bin/bwrap userns profile when present.
    if [[ "$(uname -s)" == "Linux" && -d /sys/kernel/security/apparmor && -x /usr/bin/bwrap ]] && command -v apparmor_parser >/dev/null 2>&1; then
      sudo -n tee /etc/apparmor.d/codex-bwrap >/dev/null <<'APPARMOR'
abi <abi/4.0>,
include <tunables/global>

profile codex-bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/codex-bwrap>
}
APPARMOR
      sudo -n apparmor_parser -r /etc/apparmor.d/codex-bwrap
    fi

    probe_root="$(mktemp -d)"; trap 'rm -rf "$probe_root"' EXIT
    mkdir -p "${probe_root}/ctrl/codex-home" "${probe_root}/ws"
    chmod 0700 "${probe_root}/ctrl" "${probe_root}/ctrl/codex-home"
    printf 'probe-ok\n' > "${probe_root}/ws/probe.txt"
    printf 'staging-canary\n' > "${probe_root}/ctrl/canary.txt"
    printf 'auth-canary\n' > "${probe_root}/ctrl/codex-home/auth.json"
    cbin="$(codex_bin)"
    write_codex_profile "${probe_root}/ctrl/codex-home" "${probe_root}/ws" "${probe_root}/ctrl" "$cbin"

    run_probe() {
      env -i HOME="${probe_root}/ctrl" PATH="${TOOL_BIN_DIR}:/usr/bin:/bin" TMPDIR="${probe_root}/ctrl" \
        CODEX_HOME="${probe_root}/ctrl/codex-home" LANG=C.UTF-8 LC_ALL=C.UTF-8 \
        "$cbin" sandbox -P release-inspector -p release-inspector -C "${probe_root}/ws" -- "$@"
    }

    [[ "$(run_probe /bin/cat "${probe_root}/ws/probe.txt" 2>/dev/null || true)" == "probe-ok" ]] || fail_pre "codex sandbox failed to read workspace evidence"
    run_probe /bin/cat "${probe_root}/ctrl/canary.txt" >/dev/null 2>&1 && fail_pre "codex sandbox leaked controller staging canary"
    run_probe /bin/cat "${probe_root}/ctrl/codex-home/auth.json" >/dev/null 2>&1 && fail_pre "codex sandbox leaked CODEX_HOME canary"
    if [[ -r /proc/self/environ ]] && run_probe /bin/cat /proc/self/environ >/dev/null 2>&1; then
      fail_pre "codex sandbox leaked /proc/self/environ"
    fi
    run_probe python3 -I -c "import socket; socket.create_connection(('1.1.1.1', 443), timeout=2)" >/dev/null 2>&1 && fail_pre "codex sandbox permitted outbound network connection"
    printf 'ready=true\n' >> "$GITHUB_OUTPUT"
    ;;

  exec-judge|exec-keepalive)
    CODEX_HOME="${CODEX_HOME:?}"; CTRL_DIR="${CTRL_DIR:?}"; CODEX_MODEL="${CODEX_MODEL:-}"; TIMEOUT_SECS="${TIMEOUT_SECS:-720}"
    cbin="$(codex_bin)"
    mkdir -p "${CTRL_DIR}/home" "${CTRL_DIR}/tmp"; chmod 0700 "${CTRL_DIR}/home" "${CTRL_DIR}/tmp"
    if [[ "$SUBCMD" == "exec-judge" ]]; then
      WS_DIR="${EVIDENCE_DIR:?}"; SCHEMA_FILE="${WS_DIR}/schema.json"; PROMPT_FILE="${WS_DIR}/prompt.md"
    else
      WS_DIR="${STATE_DIR}/keepalive-ws"; mkdir -p "$WS_DIR"
      SCHEMA_FILE="${STATE_DIR}/keepalive.schema.json"; PROMPT_FILE="${STATE_DIR}/keepalive.prompt.md"
      printf '{"type":"object","additionalProperties":false,"required":["ok"],"properties":{"ok":{"type":"boolean"}}}\n' > "$SCHEMA_FILE"
      printf 'Reply with JSON {"ok": true}.\n' > "$PROMPT_FILE"
    fi
    write_codex_profile "$CODEX_HOME" "$WS_DIR" "$CTRL_DIR" "$cbin"
    last_msg="${STATE_DIR}/codex-last-message.json"; stdout_file="${STATE_DIR}/codex.stdout"; stderr_file="${STATE_DIR}/codex.stderr"
    : > "$last_msg"; : > "$stdout_file"; : > "$stderr_file"; chmod 0600 "$last_msg" "$stdout_file" "$stderr_file"

    codex_args=(exec --strict-config --profile release-inspector --sandbox read-only --ephemeral --ignore-rules --skip-git-repo-check --output-schema "$SCHEMA_FILE" --output-last-message "$last_msg" --json)
    [[ -n "$CODEX_MODEL" ]] && codex_args+=(--model "$CODEX_MODEL")
    # Minimal 6-var env -i allowlist: zero CODEX_AUTH_AGE_IDENTITY or GITHUB_TOKEN.
    env_args=("HOME=${CTRL_DIR}/home" "PATH=${TOOL_BIN_DIR}:/usr/bin:/bin" "TMPDIR=${CTRL_DIR}/tmp" "CODEX_HOME=${CODEX_HOME}" "LANG=C.UTF-8" "LC_ALL=C.UTF-8")
    rc=0
    if command -v timeout >/dev/null 2>&1; then
      (cd "$WS_DIR" && timeout "$TIMEOUT_SECS" env -i "${env_args[@]}" "$cbin" "${codex_args[@]}" < "$PROMPT_FILE" > "$stdout_file" 2> "$stderr_file") || rc=$?
    else
      (cd "$WS_DIR" && env -i "${env_args[@]}" "$cbin" "${codex_args[@]}" < "$PROMPT_FILE" > "$stdout_file" 2> "$stderr_file") || rc=$?
    fi
    printf '%s\n' "$rc" > "${STATE_DIR}/codex-exit-code.txt"
    printf 'exit_code=%s\n' "$rc" >> "$GITHUB_OUTPUT"
    ;;

  finalize-attempt)
    ATTEMPT_DIR="${ATTEMPT_DIR:?}"; SLOT="${SLOT:?}"; AI_TASK="${AI_TASK:?}"
    SECRETS_FILE="${SECRETS_FILE:-}"; SETTLE_CONFIRMED="${SETTLE_CONFIRMED:-false}"
    [[ -s "${STATE_DIR}/preflight-error.txt" ]] && record_and_exit "$ATTEMPT_DIR" "$SLOT" false sandbox-failed "$(cat "${STATE_DIR}/preflight-error.txt")" "$SECRETS_FILE"
    [[ -s "${STATE_DIR}/auth-error.txt" ]] && record_and_exit "$ATTEMPT_DIR" "$SLOT" false auth-failed "$(cat "${STATE_DIR}/auth-error.txt")" "$SECRETS_FILE"
    [[ "$SETTLE_CONFIRMED" == "true" ]] || record_and_exit "$ATTEMPT_DIR" "$SLOT" false unsettled-auth "Codex auth settlement was not confirmed; report withheld" "$SECRETS_FILE"
    rc="$(cat "${STATE_DIR}/codex-exit-code.txt" 2>/dev/null || printf '1')"
    [[ "$rc" -eq 124 ]] && record_and_exit "$ATTEMPT_DIR" "$SLOT" false timeout "codex exec timed out" "$SECRETS_FILE"
    [[ "$rc" -eq 0 ]] || record_and_exit "$ATTEMPT_DIR" "$SLOT" false execution-failed "codex exec exited ${rc}: $(head -c 400 "${STATE_DIR}/codex.stderr" 2>/dev/null || printf 'execution error')" "$SECRETS_FILE"
    last_msg="${STATE_DIR}/codex-last-message.json"; valid_report="${STATE_DIR}/valid-report.json"
    [[ -s "$last_msg" ]] || record_and_exit "$ATTEMPT_DIR" "$SLOT" false invalid-report "codex produced no final structured message" "$SECRETS_FILE"
    if ! python3 -I "${SCRIPTS_DIR}/judge_logic.py" validate-report --kind "$AI_TASK" --report-json "$last_msg" --secrets-file "${SECRETS_FILE:-/dev/null}" --out "$valid_report" >/dev/null 2> "${STATE_DIR}/val.stderr"; then
      record_and_exit "$ATTEMPT_DIR" "$SLOT" false invalid-report "$(cat "${STATE_DIR}/val.stderr")" "$SECRETS_FILE"
    fi
    record_and_exit "$ATTEMPT_DIR" "$SLOT" true ok "" "$SECRETS_FILE" "$valid_report"
    ;;

  keepalive-summary)
    NEEDS_REFRESH="${NEEDS_REFRESH:-false}"; SETTLE_CONFIRMED="${SETTLE_CONFIRMED:-false}"; SECRETS_FILE="${SECRETS_FILE:-}"
    if [[ "$NEEDS_REFRESH" == "true" ]]; then
      exec_rc="$(tr -d '[:space:]' < "${STATE_DIR}/codex-exit-code.txt" 2>/dev/null || printf '1')"
      exec_rc="${exec_rc:-1}"; raw_err=""
      if [[ -s "${STATE_DIR}/preflight-error.txt" || -s "${STATE_DIR}/auth-error.txt" ]]; then raw_err="$(cat "${STATE_DIR}/preflight-error.txt" "${STATE_DIR}/auth-error.txt" 2>/dev/null || true)"
      elif [[ "$exec_rc" == "124" ]]; then raw_err="codex keepalive exec timed out"
      elif [[ "$exec_rc" != "0" ]]; then raw_err="codex keepalive exec exited ${exec_rc}: $(head -c 300 "${STATE_DIR}/codex.stderr" 2>/dev/null || printf 'execution error')"
      elif [[ "$SETTLE_CONFIRMED" != "true" ]]; then raw_err="keepalive auth settlement was not confirmed"
      fi
      if [[ -n "$raw_err" ]]; then
        [[ "$exec_rc" != "0" && "$SETTLE_CONFIRMED" != "true" ]] && raw_err="${raw_err}; auth settlement unconfirmed"
        clean_err="$(printf '%s' "$raw_err" | tr '\r\n' '  ' | python3 -I "${SCRIPTS_DIR}/judge_logic.py" scrub --secrets-file "${SECRETS_FILE:-/dev/null}" | head -c 300)"
        printf '::warning::Codex keepalive refresh failed without blocking Claude handoff: %s\n' "$clean_err"
        if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then printf '### Codex Keepalive\n\n- Refresh failed: %s\n' "$clean_err" >> "$GITHUB_STEP_SUMMARY"; fi
      fi
    fi
    ;;

  *) printf '::error::unknown run-codex subcommand: %s\n' "$SUBCMD" >&2; exit 1 ;;
esac
