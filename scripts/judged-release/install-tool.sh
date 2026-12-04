#!/usr/bin/env bash
# Provision one SHA-256-pinned outside binary (claude, codex, age) from cache or upstream.
# Always verifies checksum before extracting or installing to block cache tampering.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf 'Usage: %s <claude|codex|age>\n' "$0" >&2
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
  age)
    VERSION="v1.4.0"
    SHA256="63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd"
    URL="https://github.com/FiloSottile/age/releases/download/${VERSION}/age-${VERSION}-linux-amd64.tar.gz"
    CACHED_FILE="${TOOL_CACHE_DIR}/age-${VERSION}-linux-amd64.tar.gz"
    ;;
  codex)
    VERSION="rust-v0.174.0"
    SHA256="f724403204e9c42ce4d4f7d4a3de15b1d7aadb267cd0dd86e1f8d6e6da54aca1"
    URL="https://github.com/openai/codex/releases/download/${VERSION}/codex-x86_64-unknown-linux-musl.tar.gz"
    CACHED_FILE="${TOOL_CACHE_DIR}/codex-x86_64-unknown-linux-musl.tar.gz"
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
  mv "$tmp_dl" "$CACHED_FILE"
  trap - EXIT
fi

if ! verify_sha256 "$SHA256" "$CACHED_FILE"; then
  printf '::error::SHA-256 verification failed for %s (%s)\n' "$TOOL" "$VERSION" >&2
  exit 1
fi

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

case "$TOOL" in
  claude)
    cp "$CACHED_FILE" "${TOOL_BIN_DIR}/claude"
    chmod 0755 "${TOOL_BIN_DIR}/claude"
    ;;
  age)
    tar -xzf "$CACHED_FILE" -C "$stage"
    cp "${stage}/age/age" "${TOOL_BIN_DIR}/age"
    cp "${stage}/age/age-keygen" "${TOOL_BIN_DIR}/age-keygen"
    chmod 0755 "${TOOL_BIN_DIR}/age" "${TOOL_BIN_DIR}/age-keygen"
    ;;
  codex)
    tar -xzf "$CACHED_FILE" -C "$stage"
    if [[ -f "${stage}/codex-x86_64-unknown-linux-musl" ]]; then
      cp "${stage}/codex-x86_64-unknown-linux-musl" "${TOOL_BIN_DIR}/codex"
    elif [[ -f "${stage}/codex" ]]; then
      cp "${stage}/codex" "${TOOL_BIN_DIR}/codex"
    else
      printf '::error::codex binary not found inside verified archive\n' >&2
      exit 1
    fi
    chmod 0755 "${TOOL_BIN_DIR}/codex"
    ;;
esac
