---
description: OpenAI Codex CLI distribution channels, standalone GitHub Release binaries, npm installation, and codex update behavior.
---

# Codex CLI install and update

OpenAI distributes the Codex CLI through four official channels:

- **Standalone prebuilt binaries (GitHub Releases):** Static Rust binaries
  published under `openai/codex` GitHub Releases (`rust-v<version>`), requiring
  no Node.js runtime and distributed alongside release checksums.
- **npm package (`@openai/codex`):** Installed via Node.js/npm
  (`@openai/codex@<version>`), shipping platform-specific native binary
  packages managed by the package manager.
- **Standalone install script:**
  `curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh`
  installs the latest standalone release non-interactively without version
  pinning.
- **Homebrew:** Supported for macOS and Linux installations; upgraded via
  Homebrew.

## Self-update

`codex update` checks for and applies updates in place when the installation
method supports self-update (standalone release builds). Package-manager
installs are upgraded through their package manager. Exit-code granularity is
not documented by the vendor beyond non-zero indicating failure.

## Sources

- https://developers.openai.com/codex/cli
- https://github.com/openai/codex/releases
- https://learn.chatgpt.com/docs/developer-commands?surface=cli
