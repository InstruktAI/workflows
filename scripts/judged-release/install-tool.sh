#!/usr/bin/env bash
# Provision the SHA-256-pinned Claude Code binary from cache or upstream.
# Verifies SHA-256 before moving into the cache directory and before installing.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf 'Usage: %s <claude>\n' "$0" >&2
  exit 1
fi

TOOL="$1"
TOOL_CACHE_DIR="${TOOL_CACHE_DIR:?TOOL_CACHE_DIR is required}"
TOOL_BIN_DIR="${TOOL_BIN_DIR:?TOOL_BIN_DIR is required}"

mkdir -p "$TOOL_CACHE_DIR" "$TOOL_BIN_DIR"

verify_sha256() {
  local expected="$1"
  local file_path="$2"
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s  %s\n' "$expected" "$file_path" | sha256sum --check --strict >/dev/null
  else
    printf '%s  %s\n' "$expected" "$file_path" | shasum -a 256 -c >/dev/null
  fi
}

case "$TOOL" in
  claude)
    VERSION="2.1.332"
    SHA256="a2df1f41bb00250992926420d0063f89b127cb81abdd284dbefb80c50ff1d026"
    URL="https://downloads.claude.ai/claude-code-releases/${VERSION}/linux-x64/claude"
    CACHED_FILE="${TOOL_CACHE_DIR}/claude"
    ;;
  *)
    printf '::error::unsupported tool: %s\n' "$TOOL" >&2
    exit 1
    ;;
esac

if [[ ! -f "$CACHED_FILE" ]]; then
  tmp_dl="$(mktemp "${TOOL_CACHE_DIR}/${TOOL}.XXXXXX")"
  trap 'rm -f "$tmp_dl"' EXIT
  if ! curl -fsSLo "$tmp_dl" "$URL"; then
    printf '::error::failed to download pinned %s (%s)\n' "$TOOL" "$VERSION" >&2
    exit 1
  fi
  if ! verify_sha256 "$SHA256" "$tmp_dl"; then
    printf '::error::SHA-256 verification failed for downloaded %s (%s)\n' "$TOOL" "$VERSION" >&2
    exit 1
  fi
  mv "$tmp_dl" "$CACHED_FILE"
  trap - EXIT
fi

if ! verify_sha256 "$SHA256" "$CACHED_FILE"; then
  printf '::error::SHA-256 verification failed for cached %s (%s)\n' "$TOOL" "$VERSION" >&2
  exit 1
fi

cp "$CACHED_FILE" "${TOOL_BIN_DIR}/claude"
chmod 0755 "${TOOL_BIN_DIR}/claude"
