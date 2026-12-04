#!/usr/bin/env bash
# Fail-closed trusted default-branch admission and input validation for judged-release.
set -euo pipefail

fail() {
  printf '::error::guard rejected run: %s\n' "$1" >&2
  exit 1
}

has_non_ws() {
  local stripped
  stripped="$(printf '%s' "$1" | LC_ALL=C tr -d ' \t\r\n')"
  [[ -n "$stripped" ]]
}

EVENT_NAME="${EVENT_NAME:-}"
DEFAULT_BRANCH="${DEFAULT_BRANCH:-}"
GITHUB_REF="${GITHUB_REF:-}"
GITHUB_SHA="${GITHUB_SHA:-}"
OPERATION="${OPERATION:-release}"
VERSION_INPUT="${VERSION_INPUT:-}"
SUMMARY_INPUT="${SUMMARY_INPUT:-}"
CLAUDE_MODEL="${CLAUDE_MODEL:-}"
TAG_PREFIX="${TAG_PREFIX:-v}"

case "$EVENT_NAME" in
  schedule|push|workflow_dispatch) ;;
  *) fail "untrusted event_name '${EVENT_NAME}'; allowed: schedule, push, workflow_dispatch" ;;
esac

if [[ -z "$DEFAULT_BRANCH" ]]; then
  fail "repository default_branch is empty"
fi
if [[ "$GITHUB_REF" != "refs/heads/${DEFAULT_BRANCH}" ]]; then
  fail "ref '${GITHUB_REF}' is not default branch 'refs/heads/${DEFAULT_BRANCH}'"
fi
if [[ ! "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  fail "github.sha is not a 40-character lowercase hex commit SHA"
fi

case "$OPERATION" in
  release|dry-run) ;;
  *) fail "invalid operation '${OPERATION}'; allowed: release, dry-run" ;;
esac

has_version="false"
if has_non_ws "$VERSION_INPUT"; then
  has_version="true"
fi
has_summary="false"
if has_non_ws "$SUMMARY_INPUT"; then
  has_summary="true"
fi

if [[ "$has_version" == "true" && "$has_summary" == "false" ]]; then
  fail "explicit version requires a non-blank summary input; provide both version and summary together"
fi
if [[ "$has_version" == "false" && "$has_summary" == "true" ]]; then
  fail "explicit summary requires a non-blank version input; provide both version and summary together"
fi

if [[ -n "$CLAUDE_MODEL" && ! "$CLAUDE_MODEL" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$ ]]; then
  fail "invalid claude-model identifier"
fi

if [[ -n "$TAG_PREFIX" ]]; then
  if [[ ! "$TAG_PREFIX" =~ ^[A-Za-z0-9._/-]{1,64}$ ]] \
    || [[ "$TAG_PREFIX" == *".."* ]] \
    || [[ "$TAG_PREFIX" == *"//"* ]] \
    || [[ "$TAG_PREFIX" == /* || "$TAG_PREFIX" == */ ]]; then
    fail "invalid tag-prefix; must be git-tag-safe"
  fi
  while IFS= read -r seg; do
    if [[ -z "$seg" || "$seg" == .* || "$seg" == *.lock ]]; then
      fail "invalid tag-prefix; path segments cannot be empty, start with '.', or end with '.lock'"
    fi
  done < <(printf '%s\n' "$TAG_PREFIX" | tr '/' '\n')
fi

{
  printf 'captured_sha=%s\n' "$GITHUB_SHA"
  printf 'default_branch=%s\n' "$DEFAULT_BRANCH"
  printf 'operation=%s\n' "$OPERATION"
  printf 'tag_prefix=%s\n' "$TAG_PREFIX"
  printf 'claude_model=%s\n' "$CLAUDE_MODEL"
} >> "$GITHUB_OUTPUT"
