#!/usr/bin/env bash
# Evaluate Claude attempt or maintainer-stated inputs, compute SemVer decision, assemble notes, and emit handoff outputs.
set -euo pipefail

SCRIPTS_DIR="${SCRIPTS_DIR:?}"
WORK_DIR="${WORK_DIR:?}"
OUT_DIR="${OUT_DIR:?}"
REPO="${REPO:?}"
CAPTURED_SHA="${CAPTURED_SHA:?}"
OPERATION="${OPERATION:?}"
TAG_PREFIX="${TAG_PREFIX:-v}"
DECISION_MODE="${DECISION_MODE:?}"
AI_TASK="${AI_TASK:?}"
BASELINE_VERSION="${BASELINE_VERSION:-}"
BASELINE_COMMIT="${BASELINE_COMMIT:-}"
DECLARED_VERSION="${DECLARED_VERSION:-}"
STATED_VERSION="${STATED_VERSION:-}"
SUMMARY_INPUT="${SUMMARY_INPUT:-}"
CLAUDE_CODE_OAUTH_TOKEN="${CLAUDE_CODE_OAUTH_TOKEN:-}"
GITHUB_TOKEN="${GITHUB_TOKEN:-}"
JUDGE_RESULT="${JUDGE_RESULT:-skipped}"
JUDGE_VALID="${JUDGE_VALID:-}"
NOTES_ARTIFACT="${NOTES_ARTIFACT:-}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?}"
GITHUB_STEP_SUMMARY="${GITHUB_STEP_SUMMARY:-}"

dry_run="false"
if [[ "$OPERATION" == "dry-run" ]]; then
  dry_run="true"
fi

tmp="$(mktemp -d)"
chmod 0700 "$tmp"
trap 'rm -rf "$tmp"' EXIT

secrets_file="${tmp}/secrets.txt"
: > "$secrets_file"
chmod 0600 "$secrets_file"
if [[ -n "$CLAUDE_CODE_OAUTH_TOKEN" ]]; then
  printf '::add-mask::%s\n' "$CLAUDE_CODE_OAUTH_TOKEN"
  printf '%s\n' "$CLAUDE_CODE_OAUTH_TOKEN" >> "$secrets_file"
fi
if [[ -n "$GITHUB_TOKEN" ]]; then
  printf '::add-mask::%s\n' "$GITHUB_TOKEN"
  printf '%s\n' "$GITHUB_TOKEN" >> "$secrets_file"
fi

emit_outputs() {
  printf 'released=%s\nversion=%s\ntag=%s\ndry_run=%s\ndecision_mode=%s\nclassification=%s\nbaseline_version=%s\nbaseline_commit=%s\nnotes_artifact=%s\nnotes_truncated_for_github_release=%s\n' \
    "$1" "$2" "$3" "$dry_run" "$4" "$5" "$BASELINE_VERSION" "$BASELINE_COMMIT" "$6" "$7" >> "$GITHUB_OUTPUT"
}

printf '[]\n' > "${tmp}/attempts.json"
winner_valid="false"
winner_report=""

if [[ "$AI_TASK" != "none" ]]; then
  art_file="${WORK_DIR}/attempt/attempt.json"
  if [[ -f "$art_file" ]] && jq -e 'type == "object"' "$art_file" >/dev/null 2>&1; then
    jq --slurpfile a "$art_file" \
      '. + [{valid:($a[0].valid == true), category:($a[0].category // "unknown"), reason:($a[0].reason // "")}]' \
      "${tmp}/attempts.json" > "${tmp}/attempts.tmp"
    mv "${tmp}/attempts.tmp" "${tmp}/attempts.json"
    if [[ "$JUDGE_VALID" == "true" ]] && jq -e '.valid == true and (.report | type == "object")' "$art_file" >/dev/null 2>&1; then
      winner_valid="true"
      winner_report="${tmp}/winner-report.json"
      jq '.report' "$art_file" > "$winner_report"
    fi
  else
    jq --arg r "judge job ended with result '${JUDGE_RESULT}' without uploading an attempt artifact" \
      '. + [{valid:false, category:"missing-artifact", reason:$r}]' \
      "${tmp}/attempts.json" > "${tmp}/attempts.tmp"
    mv "${tmp}/attempts.tmp" "${tmp}/attempts.json"
  fi
fi

if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
  {
    printf "## Judged Release Decision\n\n- Mode: \`%s\` (operation: \`%s\`, commit: \`%s\`)\n" "$DECISION_MODE" "$OPERATION" "$CAPTURED_SHA"
    if [[ "$(jq 'length' "${tmp}/attempts.json")" -gt 0 ]]; then
      printf '\n| Valid | Category | Reason |\n| --- | --- | --- |\n'
      jq -r '.[] | "| \(.valid) | \(.category) | \(.reason | gsub("\\|"; "/")) |"' "${tmp}/attempts.json"
    fi
    printf '\n'
  } >> "$GITHUB_STEP_SUMMARY"
fi

if [[ "$DECISION_MODE" == "no-change" ]]; then
  if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
    printf "No new commits since baseline \`%s\` (\`%s\`).\n" "$BASELINE_VERSION" "$BASELINE_COMMIT" >> "$GITHUB_STEP_SUMMARY"
  fi
  emit_outputs false "" "" "no-change" "" "" false
  exit 0
fi

fail_ai() {
  local mode="$1" msg="$2"
  while IFS= read -r line; do
    printf '::error::%s\n' "$line" >&2
  done < <(jq -r '.[] | "claude: \(.category) - \(.reason)"' "${tmp}/attempts.json")
  printf '::error::%s\n' "$msg" >&2
  if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
    printf '%s\n' "$msg" >> "$GITHUB_STEP_SUMMARY"
  fi
  emit_outputs false "" "" "$mode" "" "" false
  exit 1
}

final_version=""
final_tag=""
final_mode="$DECISION_MODE"
final_cls=""
summary_file="${tmp}/summary.md"
: > "$summary_file"
chmod 0600 "$summary_file"

case "$DECISION_MODE" in
  judged)
    if [[ "$winner_valid" != "true" || ! -f "$winner_report" ]]; then
      fail_ai "judged" "Claude failed to return a valid judgment"
    fi
    final_cls="$(jq -r '.classification' "$winner_report")"
    if [[ "$final_cls" == "none" ]]; then
      if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
        printf "Claude classified changes as \`none\`; no release warranted.\n" >> "$GITHUB_STEP_SUMMARY"
      fi
      emit_outputs false "" "" "no-release" "none" "" false
      exit 0
    fi
    step_json="$(python3 -I "${SCRIPTS_DIR}/judge_logic.py" semver \
      --mode step \
      --manifest-json "${WORK_DIR}/evidence/evidence/manifest.json" \
      --classification "$final_cls" \
      --tag-prefix "$TAG_PREFIX")"
    final_version="$(printf '%s' "$step_json" | jq -r '.version')"
    final_tag="$(printf '%s' "$step_json" | jq -r '.tag')"
    jq -r '.release_notes // ""' "$winner_report" > "$summary_file"
    ;;
  first-release)
    if [[ "$winner_valid" != "true" || ! -f "$winner_report" ]]; then
      fail_ai "first-release" "Claude failed to return a valid first-release summary; refusing to emit commit-list-only notes"
    fi
    final_version="$DECLARED_VERSION"
    final_tag="${TAG_PREFIX}${final_version}"
    jq -r '.release_notes // ""' "$winner_report" > "$summary_file"
    if [[ -z "$(LC_ALL=C tr -d ' \t\r\n' < "$summary_file")" ]]; then
      fail_ai "first-release" "Claude returned a blank first-release summary; refusing to emit commit-list-only notes"
    fi
    ;;
  stated)
    final_version="$STATED_VERSION"
    final_tag="${TAG_PREFIX}${final_version}"
    printf '%s' "$SUMMARY_INPUT" > "$summary_file"
    if [[ -z "$(LC_ALL=C tr -d ' \t\r\n' < "$summary_file")" ]]; then
      printf '::error::stated release requires a non-blank summary input\n' >&2
      emit_outputs false "" "" "stated" "" "" false
      exit 1
    fi
    ;;
  *)
    printf '::error::unexpected decision_mode: %s\n' "$DECISION_MODE" >&2
    exit 1
    ;;
esac

assemble_args=(
  assemble-notes
  --version "$final_version"
  --tag "$final_tag"
  --commit "$CAPTURED_SHA"
  --dry-run "$dry_run"
  --operation "$OPERATION"
  --decision-mode "$final_mode"
  --classification "$final_cls"
  --baseline-version "$BASELINE_VERSION"
  --baseline-commit "$BASELINE_COMMIT"
  --repository "$REPO"
  --notes-artifact "$NOTES_ARTIFACT"
  --summary-text-file "$summary_file"
  --attempts-json "${tmp}/attempts.json"
  --secrets-file "$secrets_file"
  --out-dir "$OUT_DIR"
)
if [[ -f "${WORK_DIR}/evidence/evidence/commits.txt" ]]; then
  assemble_args+=(--commits-file "${WORK_DIR}/evidence/evidence/commits.txt")
fi

if ! notes_meta="$(python3 -I "${SCRIPTS_DIR}/judge_logic.py" "${assemble_args[@]}")"; then
  printf '::error::release notes assembly failed\n' >&2
  emit_outputs false "" "" "$final_mode" "$final_cls" "" false
  exit 1
fi

truncated="$(printf '%s' "$notes_meta" | jq -r '.notes_truncated_for_github_release')"
if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
  printf "Decided release \`%s\` (version \`%s\`, dry-run: \`%s\`).\n" "$final_tag" "$final_version" "$dry_run" >> "$GITHUB_STEP_SUMMARY"
fi
emit_outputs true "$final_version" "$final_tag" "$final_mode" "$final_cls" "$NOTES_ARTIFACT" "$truncated"
