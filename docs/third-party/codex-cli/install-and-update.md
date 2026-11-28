---
description: OpenAI Codex CLI distribution channels, standalone GitHub Release binaries, npm installation, and non-interactive CI provisioning caveats.
---

# Codex CLI install and update

OpenAI distributes the Codex CLI through multiple official channels suitable for
pinned, unattended installation on Linux CI runners:

- **Standalone prebuilt binaries (GitHub Releases):** Static Rust binaries
  published under `openai/codex` GitHub Releases (`rust-v<version>`), requiring
  no Node.js runtime and verifiable by release checksum before execution.
- **npm package (`@openai/codex`):** Pin to an exact version with
  `npm install --global --no-audit --no-fund "@openai/codex@<version>"` when
  Node.js is already present; updates are managed by the package manager.
- **Standalone install script:**
  `curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh`
  suppresses interactive prompts, though unpinned floating installs are
  unsuitable for reproducible CI pipelines.
- **Homebrew:** Supported for local macOS/Linux workstations; upgraded via
  Homebrew.

## Self-update

`codex update` checks for and applies updates when the installation method
supports self-update (standalone release builds). Package-manager installs are
updated through their package manager. Exit-code granularity is not formally
documented beyond non-zero indicating failure. Ephemeral CI jobs should install
a pinned release rather than invoking `codex update`.

## Sources

- https://developers.openai.com/codex/cli
- https://github.com/openai/codex/releases
- https://learn.chatgpt.com/docs/developer-commands?surface=cli
