#!/usr/bin/env bash
# Fail-closed trusted default-branch admission and input validation for judged-release.
set -euo pipefail

fail() {
  printf '::error::guard rejected run: %s\n' "$1" >&2
  exit 1
}

EVENT_NAME="${EVENT_NAME:-}"
DEFAULT_BRANCH="${DEFAULT_BRANCH:-}"
GITHUB_REF="${GITHUB_REF:-}"
GITHUB_SHA="${GITHUB_SHA:-}"
OPERATION="${OPERATION:-release}"
PROVIDERS="${PROVIDERS:-claude,codex}"
CODEX_ENVIRONMENT="${CODEX_ENVIRONMENT:-codex-release}"
CLAUDE_MODEL="${CLAUDE_MODEL:-}"
CODEX_MODEL="${CODEX_MODEL:-}"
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
  release|dry-run|seed|reseed) ;;
  *) fail "invalid operation '${OPERATION}'; allowed: release, dry-run, seed, reseed" ;;
esac

if [[ -z "$PROVIDERS" ]]; then
  fail "providers must be non-empty"
fi
if [[ "$PROVIDERS" == *, || "$PROVIDERS" == ,* || "$PROVIDERS" == *,,* ]]; then
  fail "providers contains empty entry"
fi

provider_1=""
provider_2=""
codex_configured="false"
seen_claude="false"
seen_codex="false"
OLD_IFS="$IFS"
IFS=','
# shellcheck disable=SC2086 # Intentional comma splitting after validating non-empty tokens above.
set -- $PROVIDERS
IFS="$OLD_IFS"

if [[ $# -lt 1 || $# -gt 2 ]]; then
  fail "providers must list one or two distinct providers from {claude, codex}"
fi

idx=0
for raw_p in "$@"; do
  idx=$((idx + 1))
  case "$raw_p" in
    claude)
      [[ "$seen_claude" == "true" ]] && fail "providers contains duplicate 'claude'"
      seen_claude="true"
      ;;
    codex)
      [[ "$seen_codex" == "true" ]] && fail "providers contains duplicate 'codex'"
      seen_codex="true"
      codex_configured="true"
      ;;
    *)
      fail "unknown provider '${raw_p}'; allowed: claude, codex"
      ;;
  esac
  if [[ "$idx" -eq 1 ]]; then
    provider_1="$raw_p"
  else
    provider_2="$raw_p"
  fi
done

# Validate codex-environment whenever Codex is configured or operation seeds/reseeds it.
if [[ "$codex_configured" == "true" || "$OPERATION" == "seed" || "$OPERATION" == "reseed" ]]; then
  if [[ ! "$CODEX_ENVIRONMENT" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}$ ]]; then
    fail "invalid codex-environment; must be non-blank with safe environment-name characters"
  fi
else
  CODEX_ENVIRONMENT=""
fi

if [[ -n "$CLAUDE_MODEL" && ! "$CLAUDE_MODEL" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$ ]]; then
  fail "invalid claude-model identifier"
fi
if [[ -n "$CODEX_MODEL" && ! "$CODEX_MODEL" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$ ]]; then
  fail "invalid codex-model identifier"
fi

if [[ -n "$TAG_PREFIX" ]]; then
  if [[ ! "$TAG_PREFIX" =~ ^[A-Za-z0-9._/-]{1,64}$ ]] \
    || [[ "$TAG_PREFIX" == *".."* ]] \
    || [[ "$TAG_PREFIX" == *"//"* ]] \
    || [[ "$TAG_PREFIX" == /* || "$TAG_PREFIX" == */ || "$TAG_PREFIX" == .* || "$TAG_PREFIX" == *.lock ]]; then
    fail "invalid tag-prefix; must be git-tag-safe"
  fi
fi

{
  printf 'captured_sha=%s\n' "$GITHUB_SHA"
  printf 'default_branch=%s\n' "$DEFAULT_BRANCH"
  printf 'operation=%s\n' "$OPERATION"
  printf 'provider_1=%s\n' "$provider_1"
  printf 'provider_2=%s\n' "$provider_2"
  printf 'codex_configured=%s\n' "$codex_configured"
  printf 'tag_prefix=%s\n' "$TAG_PREFIX"
  printf 'codex_environment=%s\n' "$CODEX_ENVIRONMENT"
  printf 'claude_model=%s\n' "$CLAUDE_MODEL"
  printf 'codex_model=%s\n' "$CODEX_MODEL"
} >> "$GITHUB_OUTPUT"
