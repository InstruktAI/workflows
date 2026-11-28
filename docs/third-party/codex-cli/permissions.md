---
description: OpenAI Codex CLI sandbox modes, non-interactive config isolation flags, fine-grained permission profiles, and Linux Bubblewrap/AppArmor prerequisites.
---

# Codex CLI permissions and sandboxing

Codex CLI separates command sandboxing (what agent-spawned commands may access)
from approval policy (whether Codex may prompt before running an action).
Permission profiles govern sandboxed command execution, not the outbound
authentication and model API calls performed by the Codex process itself.

## Non-interactive isolation flags

Verified against `codex-cli 0.172.0` (`codex exec --help` and
`codex sandbox --help`):

- `-s` / `--sandbox <MODE>`: selects the standard sandbox mode (`read-only`,
  `workspace-write`, `danger-full-access`). `codex exec` defaults to
  `read-only`, which permits file inspection while denying writes and network
  access.
- `--ephemeral`: runs without persisting session transcript files to disk.
- `--ignore-user-config`: skips `$CODEX_HOME/config.toml` while still reading
  authentication from `$CODEX_HOME/auth.json`.
- `--ignore-rules`: skips user and project execpolicy `.rules` files.
- `--strict-config`: fails on unrecognized keys in loaded TOML config.
- `--skip-git-repo-check`: permits execution in a plain directory without a
  `.git` repository.
- `-p` / `--profile <NAME>`: layers `$CODEX_HOME/<NAME>.config.toml` on top of
  base config.

## Fine-grained permission profiles

Codex supports named permission profiles configured via
`default_permissions = "<name>"` with `[permissions.<name>.filesystem]` and
`[permissions.<name>.network]` tables:

- Filesystem entries accept `"read"`, `"write"`, and `"deny"`, including special
  roots such as `":root"` and `":minimal"`. Specific path entries override
  broader grants, enabling explicit denial of controller directories,
  `$CODEX_HOME`, `/proc`, `/tmp`, `/run`, and `/var/run` while granting `"read"`
  to the prepared workspace.
- `[permissions.<name>.network]` supports `enabled = false` to disable outbound
  network access for sandboxed commands.
- Fine-grained permission profiles do not compose with legacy `--sandbox` /
  `sandbox_mode`; passing `--sandbox` selects the legacy sandbox model instead
  of `default_permissions`.
- `codex sandbox -p <profile> -P <permission-profile> -- <cmd>` exercises the
  exact resolved sandbox profile without invoking the model or loading auth
  credentials.

## Linux Bubblewrap and AppArmor prerequisites

On Linux, Codex enforces command sandboxing using Bubblewrap (`bwrap`) and
seccomp filters. On Ubuntu 24.04+, kernel hardening
(`kernel.apparmor_restrict_unprivileged_userns = 1`) blocks unprivileged user
namespaces for `/usr/bin/bwrap` unless a scoped AppArmor profile authorizes
`userns` for `bwrap` (for example, Ubuntu's `apparmor-profiles` extra profile
`/usr/share/apparmor/extra-profiles/bwrap-userns-restrict` installed to
`/etc/apparmor.d/bwrap-userns-restrict` and loaded with `apparmor_parser -r`).
Stacking conflicting AppArmor profiles on `/usr/bin/bwrap` prevents profile
attachment and breaks sandbox startup.

## Limits

- Permission profiles govern local sandboxed commands; MCP servers and external
  connectors have separate controls.
- Exact AppArmor extra-profile paths vary across Ubuntu releases; readiness
  probes should verify `bwrap` and `codex sandbox` before restoring credentials.

## Sources

- https://learn.chatgpt.com/docs/agent-approvals-security
- https://learn.chatgpt.com/docs/sandboxing
- https://learn.chatgpt.com/docs/non-interactive-mode
- https://learn.chatgpt.com/docs/permissions
- https://learn.chatgpt.com/docs/developer-commands?surface=cli
