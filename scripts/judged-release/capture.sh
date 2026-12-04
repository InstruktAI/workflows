#!/usr/bin/env bash
# Resolve completed baseline, apply total version precedence, and export read-only evidence.
set -euo pipefail

REPO_DIR="${REPO_DIR:?REPO_DIR is required}"
SCRIPTS_DIR="${SCRIPTS_DIR:?SCRIPTS_DIR is required}"
OUT_DIR="${OUT_DIR:?OUT_DIR is required}"
REPO="${REPO:?REPO is required}"
CAPTURED_SHA="${CAPTURED_SHA:?CAPTURED_SHA is required}"
TAG_PREFIX="${TAG_PREFIX:-v}"
VERSION_INPUT="${VERSION_INPUT:-}"
INITIAL_VERSION_INPUT="${INITIAL_VERSION_INPUT:-}"
GITHUB_OUTPUT="${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"

trim_ws() {
  local s="$1"
  s="${s#"${s%%[! $'\t'$'\r'$'\n']*}"}"
  s="${s%"${s##*[! $'\t'$'\r'$'\n']}"}"
  printf '%s' "$s"
}

VERSION_INPUT="$(trim_ws "$VERSION_INPUT")"
INITIAL_VERSION_INPUT="$(trim_ws "$INITIAL_VERSION_INPUT")"

actual_head="$(git -C "$REPO_DIR" rev-parse HEAD)"
if [[ "$actual_head" != "$CAPTURED_SHA" ]]; then
  printf '::error::checked-out HEAD (%s) does not match captured_sha (%s)\n' "$actual_head" "$CAPTURED_SHA" >&2
  exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

gh api --paginate --slurp "/repos/${REPO}/releases?per_page=100" \
  | jq 'add // []' > "${work}/releases.json"
gh api --paginate --slurp "/repos/${REPO}/git/matching-refs/tags?per_page=100" \
  | jq 'add // []' > "${work}/tags.json"

printf '{}\n' > "${work}/tag-commits.json"
while IFS= read -r tag_name; do
  [[ -z "$tag_name" ]] && continue
  sha="$(git -C "$REPO_DIR" rev-list -n 1 "refs/tags/${tag_name}" 2>/dev/null || true)"
  if [[ -n "$sha" ]]; then
    jq --arg k "$tag_name" --arg v "$sha" '. + {($k): $v}' "${work}/tag-commits.json" > "${work}/tag-commits.tmp"
    mv "${work}/tag-commits.tmp" "${work}/tag-commits.json"
  fi
done < <(jq -r '.[] | select((.draft | not) and (.prerelease | not) and (.tag_name != null)) | .tag_name' "${work}/releases.json")

if ! decision_json="$(python3 -I "${SCRIPTS_DIR}/judge_logic.py" semver \
  --mode capture \
  --tag-prefix "$TAG_PREFIX" \
  --releases-json "${work}/releases.json" \
  --tags-json "${work}/tags.json" \
  --tag-commits-json "${work}/tag-commits.json" \
  --captured-sha "$CAPTURED_SHA" \
  --version "$VERSION_INPUT" \
  --initial-version "$INITIAL_VERSION_INPUT")"; then
  printf '::error::capture semver evaluation failed\n' >&2
  exit 1
fi

decision_mode="$(printf '%s' "$decision_json" | jq -r '.decision_mode')"
ai_task="$(printf '%s' "$decision_json" | jq -r '.ai_task')"
baseline_version="$(printf '%s' "$decision_json" | jq -r '.baseline_version')"
baseline_commit="$(printf '%s' "$decision_json" | jq -r '.baseline_commit')"
declared_version="$(printf '%s' "$decision_json" | jq -r '.declared_version')"
stated_version="$(printf '%s' "$decision_json" | jq -r '.stated_version')"

if [[ -n "$baseline_commit" ]]; then
  commit_count="$(git -C "$REPO_DIR" rev-list --count "${baseline_commit}..${CAPTURED_SHA}")"
else
  commit_count="$(git -C "$REPO_DIR" rev-list --count "${CAPTURED_SHA}")"
fi

{
  printf 'decision_mode=%s\n' "$decision_mode"
  printf 'ai_task=%s\n' "$ai_task"
  printf 'baseline_version=%s\n' "$baseline_version"
  printf 'baseline_commit=%s\n' "$baseline_commit"
  printf 'declared_version=%s\n' "$declared_version"
  printf 'stated_version=%s\n' "$stated_version"
  printf 'commit_count=%s\n' "$commit_count"
} >> "$GITHUB_OUTPUT"

# Exit early only when no release will be emitted.
if [[ "$decision_mode" == "no-change" ]]; then
  exit 0
fi

rm -rf "$OUT_DIR"
mkdir -p "${OUT_DIR}/evidence"

if [[ -n "$baseline_commit" ]]; then
  git -C "$REPO_DIR" log --format='%h %s' "${baseline_commit}..${CAPTURED_SHA}" > "${OUT_DIR}/evidence/commits.txt"
else
  git -C "$REPO_DIR" log --format='%h %s' "${CAPTURED_SHA}" > "${OUT_DIR}/evidence/commits.txt"
fi

printf '%s\n' "$decision_json" | jq \
  --arg repo "$REPO" \
  --arg sha "$CAPTURED_SHA" \
  --arg prefix "$TAG_PREFIX" \
  --argjson commits "$commit_count" \
  '. + {repository: $repo, captured_sha: $sha, tag_prefix: $prefix, commit_count: $commits}' \
  > "${OUT_DIR}/evidence/manifest.json"

# Stated releases skip Claude and only need commits.txt and manifest.json for notes assembly.
if [[ "$ai_task" == "none" ]]; then
  exit 0
fi

mkdir -p "${OUT_DIR}/evidence/diffs" "${OUT_DIR}/source" "${OUT_DIR}/baseline"

if [[ -n "$baseline_commit" ]]; then
  git -C "$REPO_DIR" diff --stat "${baseline_commit}..${CAPTURED_SHA}" > "${OUT_DIR}/evidence/diffs/stat.txt"
  git -C "$REPO_DIR" diff "${baseline_commit}..${CAPTURED_SHA}" > "${work}/raw.diff"
else
  git -C "$REPO_DIR" show --stat --format='' "${CAPTURED_SHA}" > "${OUT_DIR}/evidence/diffs/stat.txt"
  : > "${work}/raw.diff"
fi

max_diff_bytes=524288
diff_bytes="$(wc -c < "${work}/raw.diff" | tr -d ' ')"
if [[ "$diff_bytes" -gt "$max_diff_bytes" ]]; then
  head -c "$max_diff_bytes" "${work}/raw.diff" > "${OUT_DIR}/evidence/diffs/interval.diff"
  printf '\n[diff truncated at %s bytes; inspect source/ and baseline/ directly]\n' "$max_diff_bytes" >> "${OUT_DIR}/evidence/diffs/interval.diff"
else
  cp "${work}/raw.diff" "${OUT_DIR}/evidence/diffs/interval.diff"
fi

git -C "$REPO_DIR" ls-tree -r -z --full-tree "$CAPTURED_SHA" > "${work}/source.ls"
git -C "$REPO_DIR" ls-tree -r --full-tree "$CAPTURED_SHA" \
  | awk '$2 == "blob" { print $3 }' \
  | git -C "$REPO_DIR" cat-file --batch \
  | python3 -I "${SCRIPTS_DIR}/judge_logic.py" export-tree \
      --ls-tree-file "${work}/source.ls" \
      --dest "${OUT_DIR}/source" >/dev/null

if [[ -n "$baseline_commit" ]]; then
  git -C "$REPO_DIR" diff --no-renames --diff-filter=MDT --name-only -z "$baseline_commit" "$CAPTURED_SHA" > "${work}/changed.z"
  if [[ -s "${work}/changed.z" ]]; then
    xargs -0 git -C "$REPO_DIR" ls-tree -r -z --full-tree "$baseline_commit" -- < "${work}/changed.z" > "${work}/baseline.ls"
    xargs -0 git -C "$REPO_DIR" ls-tree -r --full-tree "$baseline_commit" -- < "${work}/changed.z" \
      | awk '$2 == "blob" { print $3 }' \
      | git -C "$REPO_DIR" cat-file --batch \
      | python3 -I "${SCRIPTS_DIR}/judge_logic.py" export-tree \
          --ls-tree-file "${work}/baseline.ls" \
          --dest "${OUT_DIR}/baseline" >/dev/null
  fi
fi

cp "${SCRIPTS_DIR}/prompts/${ai_task}.md" "${OUT_DIR}/prompt.md"
cp "${SCRIPTS_DIR}/prompts/${ai_task}.schema.json" "${OUT_DIR}/schema.json"

python3 -I "${SCRIPTS_DIR}/judge_logic.py" export-tree \
  --manifest-only \
  --dest "$OUT_DIR" \
  --manifest-out "${OUT_DIR}/MANIFEST.sha256" >/dev/null
