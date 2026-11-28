---
description: OpenAI Codex CLI subscription-managed authentication lifecycle in CI, including auth.json refresh rotation, serialization requirements, and structured non-interactive output.
---

# Codex-managed authentication in CI

OpenAI documents a managed-account path for trusted CI automation that requires
ChatGPT/Codex subscription entitlements (`auth_mode: "chatgpt"`). This path uses
a dedicated file-backed login created locally via `codex login` and stored in
`$CODEX_HOME/auth.json` (default `~/.codex/auth.json`). It applies to
Codex-managed ChatGPT credentials, not external-token host integrations or
pay-as-you-go API keys (`OPENAI_API_KEY`).

## Refresh and rotation lifecycle

An ephemeral runner restores the current `auth.json` from secure storage, runs
`codex exec`, and persists the updated `auth.json` after the process exits.

- **Built-in auto-refresh:** Codex performs its own OAuth refresh and retry
  during execution; callers do not implement the OAuth refresh protocol. When
  the short-lived access token expires (typically ~1 hour) or `last_refresh`
  exceeds the client's proactive staleness threshold (~8 days), Codex refreshes
  the bundle and rewrites `auth.json` in place with updated tokens and a new
  `last_refresh` timestamp.
- **Single-use refresh-token rotation:** Every refresh rotates the refresh token
  and invalidates the previous one. A single `auth.json` belongs to exactly one
  serialized execution stream. Sharing one login across parallel jobs or
  machines, or replaying the original seed on later runs, invalidates the token
  family (`refresh_token_already_used`, `refresh_token_invalidated`, or
  `token_revoked`).
- **Status inspection vs. refresh:** `codex login status` reports local auth
  state without executing a model turn or driving the refresh-and-retry path.
- **Reseed on failure or revocation:** When a refresh token expires, is revoked,
  or is lost mid-rotation before persistence completes, recovery requires
  generating and seeding a fresh `auth.json` via `codex login`.

## Non-interactive structured execution

`codex exec` reuses saved authentication from `$CODEX_HOME/auth.json` (with
`cli_auth_credentials_store = "file"`):

- `--output-schema <FILE>` constrains the agent's final response to a supplied
  JSON Schema file.
- `-o` / `--output-last-message <FILE>` writes the final message to disk.
- `--json` streams execution events as JSONL to stdout.
- Execution exit codes, timeouts, and schema validation remain separate
  outcomes: callers validate the final output file independently.

## Limits

- OpenAI's managed-auth guidance recommends `OPENAI_API_KEY` as the default for
  general CI/CD and excludes untrusted public/open-source triggers (such as
  external pull requests) from managed subscription auth.
- OpenAI does not document an indefinite lifetime for unused refresh tokens;
  long stretches without a refresh risk inactivity expiration.
- The guidance specifies the restore/run/persist lifecycle, not a specific
  secret-storage backend, and does not itself isolate a workflow's secrets or
  artifacts.

## Sources

- https://learn.chatgpt.com/docs/auth/ci-cd-auth
- https://learn.chatgpt.com/docs/non-interactive-mode
- https://learn.chatgpt.com/docs/permissions
- https://github.com/openai/codex
