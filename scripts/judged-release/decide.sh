#!/usr/bin/env bash
# Aggregate provider attempts, compute final SemVer decision, assemble notes, and emit handoff outputs.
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
SLOT1_PROVIDER="${SLOT1_PROVIDER:-}"; SLOT1_RESULT="${SLOT1_RESULT:-skipped}"; SLOT1_VALID="${SLOT1_VALID:-}"
SLOT2_PROVIDER="${SLOT2_PROVIDER:-}"; SLOT2_RESULT="${SLOT2_RESULT:-skipped}"; SLOT2_VALID="${SLOT2_VALID:-}"
NOTES_ARTIFACT="${NOTES_ARTIFACT:-}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?}"
GITHUB_STEP_SUMMARY="${GITHUB_STEP_SUMMARY:-}"

dry_run="false"; [[ "$OPERATION" == "dry-run" ]] && dry_run="true"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

emit_outputs() {
  printf 'released=%s\nversion=%s\ntag=%s\ndry_run=%s\ndecision_mode=%s\nclassification=%s\nprovider=%s\nbaseline_version=%s\nbaseline_commit=%s\nnotes_artifact=%s\nnotes_truncated_for_github_release=%s\n' \
    "$1" "$2" "$3" "$dry_run" "$4" "$5" "$6" "$BASELINE_VERSION" "$BASELINE_COMMIT" "$7" "$8" >> "$GITHUB_OUTPUT"
}

printf '[]\n' > "${tmp}/attempts.json"
winner_provider=""
winner_report=""

collect_slot() {
  local slot="$1" provider="$2" result="$3" job_valid="$4"
  [[ -z "$provider" || "$result" == "skipped" ]] && return 0
  local art_file="${WORK_DIR}/attempts/slot${slot}/attempt.json"
  if [[ -f "$art_file" ]] && jq -e 'type == "object"' "$art_file" >/dev/null 2>&1; then
    jq --slurpfile a "$art_file" \
      '. + [{slot:$a[0].slot, provider:$a[0].provider, valid:($a[0].valid == true), category:($a[0].category // "unknown"), reason:($a[0].reason // "")}]' \
      "${tmp}/attempts.json" > "${tmp}/attempts.tmp"
    mv "${tmp}/attempts.tmp" "${tmp}/attempts.json"
    if [[ -z "$winner_provider" && "$job_valid" == "true" ]] && jq -e '.valid == true' "$art_file" >/dev/null 2>&1; then
      winner_provider="$provider"
      winner_report="${tmp}/winner-report.json"
      jq '.report' "$art_file" > "$winner_report"
    fi
  else
    jq --argjson s "$slot" --arg p "$provider" --arg r "provider job ended with result '${result}' without uploading an attempt artifact" \
      '. + [{slot:$s, provider:$p, valid:false, category:"missing-artifact", reason:$r}]' \
      "${tmp}/attempts.json" > "${tmp}/attempts.tmp"
    mv "${tmp}/attempts.tmp" "${tmp}/attempts.json"
  fi
}

collect_slot 1 "$SLOT1_PROVIDER" "$SLOT1_RESULT" "$SLOT1_VALID"
collect_slot 2 "$SLOT2_PROVIDER" "$SLOT2_RESULT" "$SLOT2_VALID"

if [[ -n "$GITHUB_STEP_SUMMARY" ]]; then
  {
    printf "## Judged Release Decision\n\n- Mode: \`%s\` (operation: \`%s\`, commit: \`%s\`)\n" "$DECISION_MODE" "$OPERATION" "$CAPTURED_SHA"
    if [[ "$(jq 'length' "${tmp}/attempts.json")" -gt 0 ]]; then
      printf '\n| Slot | Provider | Valid | Category | Reason |\n| --- | --- | --- | --- | --- |\n'
      jq -r '.[] | "| \(.slot) | \(.provider) | \(.valid) | \(.category) | \(.reason | gsub("\\|"; "/")) |"' "${tmp}/attempts.json"
    fi
    printf '\n'
  } >> "$GITHUB_STEP_SUMMARY"
fi

if [[ "$DECISION_MODE" == "no-change" ]]; then
  [[ -n "$GITHUB_STEP_SUMMARY" ]] && printf "No new commits since baseline \`%s\` (\`%s\`).\n" "$BASELINE_VERSION" "$BASELINE_COMMIT" >> "$GITHUB_STEP_SUMMARY"
  emit_outputs false "" "" "no-change" "" "" "" false
  exit 0
fi

final_version=""; final_tag=""; final_mode="$DECISION_MODE"; final_cls=""
summary_file="${tmp}/summary.md"; : > "$summary_file"

case "$DECISION_MODE" in
  judged)
    if [[ -z "$winner_provider" || ! -f "$winner_report" ]]; then
      while IFS= read -r line; do printf '::error::%s\n' "$line" >&2; done < <(jq -r '.[] | "slot \(.slot) (\(.provider)): \(.category) - \(.reason)"' "${tmp}/attempts.json")
      printf '::error::all configured AI providers failed to return a valid judgment\n' >&2
      emit_outputs false "" "" "judged" "" "" "" false
      exit 1
    fi
    final_cls="$(jq -r '.classification' "$winner_report")"
    if [[ "$final_cls" == "none" ]]; then
      [[ -n "$GITHUB_STEP_SUMMARY" ]] && printf "Provider \`%s\` classified changes as \`none\`; no release warranted.\n" "$winner_provider" >> "$GITHUB_STEP_SUMMARY"
      emit_outputs false "" "" "no-release" "none" "$winner_provider" "" false
      exit 0
    fi
    step_json="$(python3 -I "${SCRIPTS_DIR}/judge_logic.py" semver --mode step --manifest-json "${WORK_DIR}/evidence/evidence/manifest.json" --classification "$final_cls" --tag-prefix "$TAG_PREFIX")"
    final_version="$(printf '%s' "$step_json" | jq -r '.version')"
    final_tag="$(printf '%s' "$step_json" | jq -r '.tag')"
    jq -r '.release_notes // ""' "$winner_report" > "$summary_file"
    ;;
  first-release)
    final_version="$DECLARED_VERSION"; final_tag="${TAG_PREFIX}${final_version}"
    if [[ -n "$winner_report" && -f "$winner_report" ]]; then jq -r '.release_notes // ""' "$winner_report" > "$summary_file"; fi
    ;;
  stated)
    final_version="$STATED_VERSION"; final_tag="${TAG_PREFIX}${final_version}"
    if [[ -n "$winner_report" && -f "$winner_report" ]]; then jq -r '.release_notes // ""' "$winner_report" > "$summary_file"; fi
    ;;
  *) printf '::error::unexpected decision_mode: %s\n' "$DECISION_MODE" >&2; exit 1 ;;
esac

assemble_args=(
  assemble-notes --version "$final_version" --tag "$final_tag" --commit "$CAPTURED_SHA"
  --dry-run "$dry_run" --operation "$OPERATION" --decision-mode "$final_mode"
  --classification "$final_cls" --provider "$winner_provider"
  --baseline-version "$BASELINE_VERSION" --baseline-commit "$BASELINE_COMMIT"
  --repository "$REPO" --notes-artifact "$NOTES_ARTIFACT"
  --attempts-json "${tmp}/attempts.json" --out-dir "$OUT_DIR"
)
[[ -s "$summary_file" ]] && assemble_args+=(--summary-text-file "$summary_file")
[[ "$AI_TASK" != "none" && -f "${WORK_DIR}/evidence/evidence/commits.txt" ]] && assemble_args+=(--commits-file "${WORK_DIR}/evidence/evidence/commits.txt")

notes_meta="$(python3 -I "${SCRIPTS_DIR}/judge_logic.py" "${assemble_args[@]}")"
truncated="$(printf '%s' "$notes_meta" | jq -r '.notes_truncated_for_github_release')"
[[ -n "$GITHUB_STEP_SUMMARY" ]] && printf "Decided release \`%s\` (version \`%s\`, dry-run: \`%s\`, provider: \`%s\`).\n" "$final_tag" "$final_version" "$dry_run" "${winner_provider:-none}" >> "$GITHUB_STEP_SUMMARY"
emit_outputs true "$final_version" "$final_tag" "$final_mode" "$final_cls" "$winner_provider" "$NOTES_ARTIFACT" "$truncated"
