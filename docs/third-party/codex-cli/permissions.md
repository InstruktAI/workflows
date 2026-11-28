---
description: OpenAI Codex CLI sandbox modes, non-interactive config isolation flags, fine-grained permission profiles, and Linux Bubblewrap/seccomp mechanics.
---

# Codex CLI permissions and sandboxing

Codex CLI separates command sandboxing (what agent-spawned commands may access)
from approval policy (whether Codex may prompt before running an action).
Permission profiles govern sandboxed command execution, not the outbound
authentication and model API calls performed by the Codex process itself.

## Non-interactive isolation flags

Verified against `codex-cli 0.172.0` (`codex exec --help`,
`codex sandbox --help`, and direct CLI execution):

- `-s` / `--sandbox <MODE>`: selects the legacy sandbox mode (`read-only`,
  `workspace-write`, `danger-full-access`). `codex exec` defaults to
  `read-only`, which permits file inspection while denying writes and network
  access.
- `--ephemeral`: runs without persisting session transcript files to disk.
- `--ignore-user-config`: skips user configuration loading under `$CODEX_HOME`,
  including **both** `$CODEX_HOME/config.toml` and named profile files
  (`$CODEX_HOME/<NAME>.config.toml`) requested via `--profile`, while still
  reading authentication from `$CODEX_HOME/auth.json`. Combining
  `--ignore-user-config` with `--profile` silently bypasses the profile file.
- `--ignore-rules`: skips user and project execpolicy `.rules` files.
- `--strict-config`: fails immediately on unrecognized keys in loaded TOML
  configuration.
- `--skip-git-repo-check`: permits execution in a plain directory without a
  `.git` repository.
- `-p` / `--profile <NAME>`: layers `$CODEX_HOME/<NAME>.config.toml` on top of
  base `$CODEX_HOME/config.toml` (only effective when `--ignore-user-config` is
  not passed).

## Fine-grained permission profiles and tool controls

Codex supports named permission profiles configured via
`default_permissions = "<name>"` with `[permissions.<name>.filesystem]` and
`[permissions.<name>.network]` tables, alongside top-level tool and context
settings (all validated empirically on `codex-cli 0.172.0` via
`codex sandbox -p <profile> -P <permission-profile>`):

- Filesystem entries accept `"read"`, `"write"`, and `"deny"`, including special
  roots such as `":root"` and `":minimal"`. More specific path entries override
  broader grants.
- `[permissions.<name>.network]` supports `enabled = false` to disable outbound
  network access for sandboxed child commands.
- `web_search = "disabled"` disables Codex's built-in web-search tool (which
  defaults to `"cached"` and executes outside the local command sandbox).
- `[mcp_servers]` (empty table) declares no MCP servers in the profile.
- `project_doc_max_bytes = 0` disables automatic loading of repository
  instruction files (such as `AGENTS.md`).
- Fine-grained permission profiles do not compose with legacy `--sandbox` /
  `sandbox_mode`; passing `--sandbox` selects the legacy sandbox model instead
  of `default_permissions`.
- `codex sandbox -p <profile> -P <permission-profile> -- <cmd>` executes a
  command under the resolved sandbox profile without invoking the model or
  loading authentication credentials.

## Linux sandboxing mechanism

On Linux, Codex enforces command sandboxing using Bubblewrap (`bwrap`) and
seccomp filters. Sandbox startup requires the host kernel and AppArmor policy
to allow `/usr/bin/bwrap` to create unprivileged user namespaces; conflicting
AppArmor profiles attached to `/usr/bin/bwrap` prevent profile attachment and
break sandbox initialization.

## Limits

- Permission profiles govern local sandboxed child commands; built-in model
  tools (`web_search`) and MCP servers are governed by separate configuration
  keys.
- Availability of system `bwrap` and AppArmor profile layout depends on the
  Linux distribution release.

## Sources

- https://learn.chatgpt.com/docs/agent-approvals-security
- https://learn.chatgpt.com/docs/sandboxing
- https://learn.chatgpt.com/docs/non-interactive-mode
- https://learn.chatgpt.com/docs/permissions
- https://learn.chatgpt.com/docs/developer-commands?surface=cli
