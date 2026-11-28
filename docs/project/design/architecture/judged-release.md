---
description: Architectural design of the judged-release reusable GitHub Actions workflow — fail-closed default-branch guard, pinned commit capture, read-only repo-tool judging, ordered Claude/Codex failover, public-repo-safe Codex auth stream with cold-fallback keepalive, unbounded release-notes handoff, and PR self-test isolation.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Design

## Purpose

Defines the structural architecture of `.github/workflows/judged-release.yml`
and its helper tooling under `scripts/judged-release/` so any consuming
repository composes intelligence-operated releases on GitHub-hosted Ubuntu
runners without duplicating judging, versioning, failover, or Codex
auth-lifecycle logic (`sdlc/policy/ci-pipeline-conventions`,
`sdlc/policy/security-awareness`, `general/principle/intelligence-boundaries`).

## Inputs/Outputs

### `on.workflow_call` inputs

| Input | Type | Default | Contract |
| --- | --- | --- | --- |
| `operation` | `string` | `'release'` | Closed set: `release`, `dry-run`, `seed`, `reseed`. |
| `version` | `string` | `''` | Optional explicit stable SemVer (`X.Y.Z` or `<tag-prefix>X.Y.Z`); normalized to bare `X.Y.Z`. |
| `initial-version` | `string` | `''` | Project's declared stable SemVer (`X.Y.Z`), required on first release when `version` is empty. |
| `providers` | `string` | `'claude,codex'` | Non-empty deduplicated comma-separated ordered list over `{claude, codex}`. |
| `codex-environment` | `string` | `'codex-release'` | Calling repo's protected GitHub Environment holding Codex secrets; attached only on Codex jobs, which are skipped when Codex is unconfigured. |
| `codex-keepalive-days` | `number` | `7` | Integer in `[1, 30]`; refresh threshold for cold-fallback keepalive on Claude-judged runs. |
| `tag-prefix` | `string` | `'v'` | Tag prefix used to match completed GitHub Releases and format `tag`. |
| `claude-model` | `string` | `''` | Optional Claude model override. |
| `codex-model` | `string` | `''` | Optional Codex model override. |

### `on.workflow_call` secrets

| Secret | Required | Scope & consumption |
| --- | --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN` | `false` | Long-lived Claude subscription token (`claude setup-token`). Read only by Claude judge jobs; never stored back. |
| `CODEX_AUTH_AGE_IDENTITY` | `false` | `age` X25519 private identity (`AGE-SECRET-KEY-1...`). Stored in the caller's `codex-environment`; read only by `seed-codex`, `judge-*-codex`, and `keepalive-codex` jobs. |
| `CODEX_AUTH_SEED` | `false` | Initial/replacement Codex `auth.json`. Stored in the caller's `codex-environment`; read only by `seed-codex` during `operation: seed` or `operation: reseed`, never by release/dry-run jobs and never passed via workflow inputs. |

Same-organization callers using a protected environment pass `secrets: inherit`
so Codex jobs resolve environment secrets with environment precedence;
Claude-only callers may pass `CLAUDE_CODE_OAUTH_TOKEN` explicitly without
`secrets: inherit` or any Codex environment.

### `on.workflow_call` outputs

| Output | Values / format | Meaning |
| --- | --- | --- |
| `released` | `'true'` \| `'false'` | Whether a version is handed over (`'true'` on releasable `release` and `dry-run` outcomes; `'false'` on `no-change`, `no-release`, `seed`, `reseed`). |
| `version` | `X.Y.Z` or `''` | Decided, declared, or stated bare SemVer when `released == 'true'`. |
| `tag` | `<tag-prefix>X.Y.Z` or `''` | Tag corresponding to `version`. |
| `commit` | 40-hex SHA | Triggering run's captured commit (`github.sha`). |
| `dry-run` | `'true'` \| `'false'` | Dry-run signal (`'true'` when `operation == 'dry-run'`). |
| `decision-mode` | `judged` \| `first-release` \| `stated` \| `no-change` \| `no-release` \| `seed` \| `reseed` | Resolution path taken by the run. |
| `classification` | `none` \| `patch` \| `minor` \| `major` \| `''` | Validated AI classification on judged runs; empty otherwise. |
| `provider` | `claude` \| `codex` \| `''` | Winning AI provider; empty when none ran or none succeeded on a non-judged path. |
| `baseline-version` | `X.Y.Z` or `''` | Resolved completed-release baseline version. |
| `baseline-commit` | 40-hex SHA or `''` | Resolved completed-release baseline commit SHA. |
| `notes-artifact` | artifact name or `''` | Name of the immutable run artifact (`judged-release-notes-<run_id>-<run_attempt>`) containing `release-notes.md`, `github-release-body.md`, and `release-handoff.json`. |
| `notes-truncated-for-github-release` | `'true'` \| `'false'` | `'true'` only when `release-notes.md` exceeds GitHub Releases' 125,000-character body ceiling and `github-release-body.md` summarizes the commit list with a pointer to the complete `release-notes.md` / git interval. |

### Handoff artifact layout (`notes-artifact`)

- `release-notes.md`: Complete UTF-8 Markdown release notes carrying the
  validated AI summary (when present) and every commit in the interval
  (`baseline..captured` or reachable from `captured` on first release) with its
  abbreviated SHA and subject, or an explicit 0-new-commit promotion note on a
  stated-version run at `captured == baseline`. Never truncated and never routed
  through `GITHUB_OUTPUT`.
- `github-release-body.md`: Byte-identical to `release-notes.md` whenever it
  fits within 125,000 UTF-16 code units; otherwise carries the heading, AI
  summary (when present), total commit count, comparison link, and an explicit
  pointer to the full `release-notes.md` artifact and git range so GitHub
  Releases API calls never fail with `422` and commits are never silently
  dropped.
- `release-handoff.json`: Structured handoff record (`version`, `tag`,
  `commit`, `dry_run`, `decision_mode`, `classification`, `provider`,
  `baseline_version`, `baseline_commit`, `commit_count`,
  `notes_truncated_for_github_release`, `attempts`).

### Structured AI report schemas

- **Judgment schema (`ai_task == 'judge'`):** Strict JSON object
  (`additionalProperties: false`) requiring:
  - `classification`: enum `["none", "patch", "minor", "major"]`
  - `rationale`: non-empty string
  - `contract_changes`: array of objects (`surface`, `item`, `change_type` in
    `["added", "modified", "removed"]`, `details`; `additionalProperties: false`)
  - `release_notes`: string (consumer-facing summary; may be empty only when
    `classification == "none"`)
  - `assessment_complete`: boolean (must be `true` to authorize a decision)
- **Summary schema (`ai_task == 'summary'`):** Strict JSON object
  (`additionalProperties: false`) requiring:
  - `release_notes`: non-empty string
  - `summary_complete`: boolean (must be `true` for inclusion in release notes)

## Invariants

### 1. Fail-closed trusted default-branch admission

- The entry job `guard` runs unconditionally (no job-level `if:`), holds
  `permissions: {}`, declares no `environment:`, and references no secrets.
- `guard` checks out `scripts/judged-release/` from
  `${{ job.workflow_repository }}` at `${{ job.workflow_sha }}` (never from the
  calling repository) and invokes `scripts/judged-release/guard.py` with
  `GITHUB_EVENT_NAME`, `GITHUB_REF`, `DEFAULT_BRANCH`
  (`${{ github.event.repository.default_branch }}`), `GITHUB_SHA`, `OPERATION`,
  `PROVIDERS`, and `CODEX_KEEPALIVE_DAYS` passed exclusively via `env:`.
- `guard.py` rejects any run where:
  - `event_name` is not in `{"schedule", "push", "workflow_dispatch"}`
    (blocking `pull_request`, `pull_request_target`, `issue_comment`,
    `workflow_run`, `repository_dispatch`, and all other external triggers even
    when `github.ref` equals the default branch),
  - `default_branch` is empty or `ref != "refs/heads/" + default_branch`,
  - `captured_sha` is not a 40-hex commit SHA, or
  - `operation`, `providers`, or `codex-keepalive-days` falls outside its
    closed allowed set.
- Rejection emits a visible `::error::` naming the rejected event/ref/input
  without echoing secrets and exits non-zero. Every downstream job depends on
  `guard`, so no protected environment, saved credential, or AI provider runs
  when admission fails.
- `judged-release.yml` exposes no test/bypass input that weakens or skips
  `guard`.

### 2. Triggering-run composition and pinned commit capture

- Consuming workflows compose `judged-release.yml` after their own CI/check
  jobs via `needs:` within a single serialized workflow run (`concurrency` with
  `cancel-in-progress: false`).
- `capture` checks out the calling repository at exact `ref: ${{
  needs.guard.outputs.captured_sha }}` (`fetch-depth: 0`,
  `persist-credentials: false`), verifies `git rev-parse HEAD == captured_sha`,
  and resolves the completed baseline solely from non-draft, non-prerelease
  GitHub Releases matching `<tag-prefix>X.Y.Z` whose tag resolves to a commit.
- All subsequent judging, versioning, notes generation, and handoff operate
  exclusively on `captured_sha`.

### 3. Read-only repository-tool confinement and prompt-injection boundary

- Every helper script and prompt comes from `${{ job.workflow_repository }}` at
  `${{ job.workflow_sha }}`.
- `capture` builds a read-only evidence bundle (`MANIFEST.sha256`-verified)
  containing `manifest.json`, `commits.txt`, bounded `diffs/`, a plain-file
  export of `captured_sha` under `source/` (produced via `git ls-tree` +
  `git cat-file`, with no `.git/` directory and symlink-escape rejection), and
  baseline versions of modified/deleted files under `baseline/`.
- Both judges receive an explicit prompt-injection boundary marking all commit
  messages, diffs, and repository files as untrusted data to inspect, never
  instructions to obey.
- **Claude jobs** (`permissions: { contents: read }`, no `environment:`) run
  SHA-pinned `anthropics/claude-code-action` on an empty scratch Git repo
  (`model-workspace.sh`) holding only `prompt.md`, `evidence/`, `source/`, and
  `baseline/`, with `display_report: false`, `allowed_bots: "*"` (safe
  post-`guard` on read-only trusted default-branch runs),
  `settings: '{"permissions":{"blockReadsOutsideWorkingDirectories":true,"deny":["Bash","Edit","Write","WebFetch","WebSearch","Read(./.git/**)","Read(./.git)"]}}'`,
  and `claude_args` enforcing `--max-turns 60 --tools "Read,Glob,Grep"
  --allowedTools "Read,Glob,Grep" --disallowedTools "mcp__*" --setting-sources
  user --json-schema '<schema>'`. Nothing is stored back.
- **Codex jobs** (`permissions: { actions: read }`,
  `environment: ${{ inputs.codex-environment }}`) run a checksum-verified pinned
  standalone `codex` CLI binary on `ubuntu-latest` with a scoped Ubuntu
  AppArmor profile for `/usr/bin/bwrap` and a credential-free `codex sandbox`
  readiness check executed **before** any credential restoration. `codex exec`
  runs with `--ephemeral --ignore-user-config --ignore-rules
  --skip-git-repo-check --profile release-inspector --json --output-schema
  <schema.json> -o <report.json>`, a clean minimal environment (excluding
  `GITHUB_TOKEN`, `CODEX_AUTH_AGE_IDENTITY`, `CODEX_AUTH_SEED`, and
  `CLAUDE_CODE_OAUTH_TOKEN`), and a read-only permission profile
  (`default_permissions = "release-inspector"`,
  `cli_auth_credentials_store = "file"`, `network.enabled = false`,
  `":root" = "deny"`, `":minimal" = "read"`, `<workspace> = "read"`, explicit
  `"deny"` on controller dir, `$CODEX_HOME`, `/proc`, `/tmp`, `/run`,
  `/var/run`).
- Report validation enforces only structural JSON Schema conformance, closed
  enum membership, completion booleans, and exact-secret non-containment; it
  performs no semantic grading of prose
  (`general/principle/intelligence-boundaries`).

### 4. Durable state placement and Codex auth-stream protection (`sdlc/policy/state-storage`)

- **Claude credentials:** Transient per run; zero durable state written.
- **Evidence, provider attempt, and handoff artifacts:** Transient run-scoped
  GitHub Actions artifacts (`retention-days: 7` for evidence/attempts, `30` for
  handoff notes); owned by the run; loss forces only re-running the workflow.
- **Codex saved login (`CodexAuthStream`):**
  - *Nature:* Authoritative external-session state (refreshed single-use OAuth
    refresh token family).
  - *Owner:* `workflows/release` Codex jobs (`seed-codex`, `judge-*-codex`,
    `keepalive-codex`).
  - *Loss cost:* Forced manual `codex login` + `operation: reseed`.
  - *Medium:* Immutable GitHub Actions artifacts (`retention-days: 90`,
    `age` v1 encrypted `auth-state.age` + authenticated provenance
    `auth-envelope.json`), chosen because `GITHUB_TOKEN` cannot write Actions
    Secrets and Actions Cache suffers 7-day inactivity eviction and PR read
    sharing.
  - *Write isolation:* Serialized per repository by the caller's single
    `concurrency` group (`cancel-in-progress: false`), enforced within the
    stream by `begun` → `settled` checkpointing and monotonic generation
    chaining.
  - *Scope & lifecycle:* Repository-scoped (`(repository, workflow_path)`),
    seeded via `CODEX_AUTH_SEED` environment secret (never workflow inputs),
    advanced on every Codex run, refreshed automatically on Claude-judged runs
    when age reaches `codex-keepalive-days` (default 7 days), and recoverable
    via explicit `operation: reseed` (`reseed: true` recovery boundary).
- **Exact-credential non-disclosure:** Every active credential
  (`CLAUDE_CODE_OAUTH_TOKEN`, `CODEX_AUTH_AGE_IDENTITY`, `CODEX_AUTH_SEED`,
  `GITHUB_TOKEN`, and every non-null token string extracted from pre-run and
  post-run `auth.json`) is masked via `::add-mask::`, scrubbed verbatim from
  all retained diagnostics/failure reasons, and rejected verbatim from model
  outputs and release notes.

### 5. Self-test isolation and supply-chain pinning

- Every third-party GitHub Action in `.github/workflows/judged-release.yml` and
  `.github/workflows/self-test-judged-release.yml` is pinned to a full 40-char
  commit SHA with a version comment (checked by `actionlint.yml` and
  `scripts/check-pins.py`).
- Every downloaded CLI binary (`age`, `codex`) is version-pinned and verified
  against a checked-in SHA-256 checksum before execution.
- `self-test-judged-release.yml` runs on `pull_request`, `push` to `main`, and
  `workflow_dispatch` with `permissions: { contents: read }` and zero secrets:
  it runs Python `unittest` suites under `test/judged-release/` over all
  deterministic scripts (`guard.py`, `version.py`, `baseline.py`, `notes.py`,
  `report.py`, `codex_auth.py`, `failover.py`) plus `yq`-based structural
  assertions confirming `judged-release.yml` wires `guard` unconditionally with
  no `if:`, no `environment:`, no secrets, and no bypass input, and contains no
  prompt or prose tests (`general/principle/intelligence-boundaries`).

## Primary flows

### Job graph (`ubuntu-latest` for every job)

```mermaid
flowchart TD
    G["guard (permissions: {}, no env, no if)"]
    G -->|"seed | reseed"| S["seed-codex (env: codex-environment, actions: read)"]
    G -->|"release | dry-run"| C["capture (contents: read, actions: read)"]
    C -->|"ai_task != none & p1=claude"| C1["judge-slot1-claude (contents: read)"]
    C -->|"ai_task != none & p1=codex"| X1["judge-slot1-codex (env: codex-environment, actions: read)"]
    C1 -->|"p2=codex & slot1 invalid"| X2["judge-slot2-codex (env: codex-environment, actions: read)"]
    X1 -->|"p2=claude & slot1 invalid"| C2["judge-slot2-claude (contents: read)"]
    C1 -->|"codex configured & slot2 skipped & keepalive due"| K["keepalive-codex (env: codex-environment, actions: read)"]
    C --> D["decide (contents: read)"]
    C1 --> D
    X1 --> D
    X2 --> D
    C2 --> D
```

### Flow 1 — Judged release / dry-run (default `providers: claude,codex`)

1. `guard` verifies trusted event (`schedule` | `push` | `workflow_dispatch`),
   `github.ref == refs/heads/<default_branch>`, valid inputs, and pins
   `captured_sha = github.sha`.
2. `capture` checks out `captured_sha`, resolves the completed baseline from
   GitHub Releases, and computes `decision_mode`:
   - If `captured_sha == baseline_sha`: sets `decision_mode = no-change`,
     `ai_task = none`; skips all provider jobs and `keepalive-codex`; `decide`
     succeeds with `released=false` and logs that nothing changed.
   - Otherwise: builds and uploads the `MANIFEST.sha256`-sealed evidence bundle
     and inspects latest Codex artifact metadata (read-only, no secrets) to set
     `codex_keepalive_due`.
3. `judge-slot1-claude` runs read-only `claude-code-action`, validates
   `structured_output` strictly, masks/checks tokens, and uploads a sanitized
   attempt artifact (`valid=true` on valid complete judgment, including
   `classification == none`).
4. If `judge-slot1-claude` fails or returns an invalid/incomplete report,
   `judge-slot2-codex` runs credential-free sandbox readiness → verified auth
   restore → `begun` checkpoint upload/confirm → isolated read-only
   `codex exec` → post-run `auth.json` mask/validate/encrypt/`settled` upload
   and confirm → strict report validation (requiring confirmed settlement).
5. If `judge-slot1-claude` succeeded (so `judge-slot2-codex` was skipped) and
   `codex_keepalive_due == true`, `keepalive-codex` executes the same
   credential-free sandbox check → restore → `begun` → minimal empty-dir
   `codex exec` refresh (`{"ok": true}`) → encrypt & confirm `settled`
   (`retention-days: 90`) inside the same serialized run; any keepalive failure
   emits a visible `::warning::` and step summary notice without failing the
   release handoff.
6. `decide` downloads all attempt artifacts, prints every attempted provider's
   outcome and sanitized reason to `$GITHUB_STEP_SUMMARY`, computes the next
   SemVer deterministically (`< 1.0.0` breaking → next minor; `>= 1.0.0` plain
   SemVer; monotonic and unused), renders `release-notes.md` +
   `github-release-body.md` + `release-handoff.json`, uploads `notes-artifact`,
   and emits the workflow outputs (with `dry-run=true` on `operation: dry-run`).

### Flow 2 — First release and stated version

1. `capture` detects no completed baseline (`first-release`, requiring valid
   `initial-version`) or accepts a valid `version` (`stated`, verifying
   `version > baseline_version` and unused in releases/tags).
2. On `stated` when `captured_sha == baseline_sha` (0 new commits, e.g.,
   promoting `0.x.y` to `1.0.0`), `ai_task = none` bypasses providers and
   `decide` emits deterministic promotion notes naming the baseline and 0 new
   commits.
3. Otherwise `ai_task = summary` runs the ordered provider slots with the
   summary schema. Any provider error, malformed JSON, `summary_complete !=
   true`, empty `release_notes`, secret hit, or unsettled Codex auth rejects
   that summary, keeps its sanitized failure reason visible, and moves to the
   next provider. If no provider yields a valid summary, `decide` still
   succeeds and hands over the declared/stated version with complete
   deterministic commit-list notes.

### Flow 3 — Codex seed and reseed

1. Maintainer stores `auth.json` in `codex-environment`'s `CODEX_AUTH_SEED`
   secret (e.g., via `gh secret set CODEX_AUTH_SEED --env codex-release <
   ~/.codex/auth.json`) and dispatches the release workflow on the default
   branch with `operation: seed` or `operation: reseed`.
2. `guard` enforces trusted default-branch execution first.
3. `seed-codex` attaches `codex-environment`, verifies `CODEX_AUTH_AGE_IDENTITY`
   and `CODEX_AUTH_SEED`, masks all extracted token values, validates
   `auth_mode == "chatgpt"` and non-empty `refresh_token`, enforces `seed`
   non-overwrite (requiring explicit `reseed` once a chain exists), encrypts
   with `age` to the derived recipient, uploads and confirms
   `codex-auth-state-seeded-g<gen>-attempt-<run_id>-<run_attempt>`
   (`retention-days: 90`), and scrubs temporary staging files.

### Flow 4 — Claude-only consumer

Caller passes `providers: claude` and `CLAUDE_CODE_OAUTH_TOKEN` (no Codex
environment or secrets). `guard` sets `codex_configured=false` and
`provider_2=''`. All Codex jobs (`seed-codex`, `judge-slot1-codex`,
`judge-slot2-codex`, `keepalive-codex`) evaluate `if: false` and are skipped
without creating or evaluating `codex-environment`.

## Failure modes

| Failure | Detection | Behavior |
| --- | --- | --- |
| Non-default branch or untrusted trigger (`pull_request`, `pull_request_target`, `issue_comment`, `workflow_run`, feature branch, tag) | `guard.py` in unconditional `guard` job | Fails visibly with `::error::` naming rejected event/ref; zero environments attached, zero secrets read, zero providers called, no version handed over. |
| Primary provider fails (missing token, quota, timeout, non-zero exit, invalid JSON, `assessment_complete: false`, invalid enum, leaked credential) | Provider job step + `report.py` | Records sanitized failure artifact (no credentials); triggers slot-2 provider automatically; preserves slot-1 failure reason in `$GITHUB_STEP_SUMMARY` even when slot-2 succeeds. |
| All configured providers fail on judged run | `decide` | Emits `released=false`, prints every provider's sanitized reason via `::error::`, exits non-zero; no version handed over. |
| All configured providers fail or return invalid summary on `first-release` / `stated` | `decide` | Rejects invalid summaries, keeps sanitized failure reasons visible in `$GITHUB_STEP_SUMMARY`, succeeds with declared/stated version and complete deterministic commit-list notes. |
| Codex Ubuntu sandbox setup fails before auth restore | Credential-free `codex sandbox` readiness probe | Records sanitized setup failure without restoring credentials or writing `begun` checkpoint; triggers fallback provider cleanly without burning the Codex auth stream. |
| Mid-run crash after `begun` before `settled` confirmation | `codex_auth.py` chain check on next Codex run | Fails Codex restoration closed (`unsettled auth attempt`) instead of replaying an invalidated refresh token; falls over to next provider (if any) and instructs maintainer to run `operation: reseed`. |
| Codex auth artifact expired or refresh token revoked during long idle period | `codex_auth.py` / `codex exec` / `keepalive-codex` | Surfaces explicit reseed guidance; on `keepalive-codex` emits `::warning::` without blocking Claude's valid release handoff. |
| Spoofed artifact uploaded by another workflow or branch | `codex_auth.py` GitHub API provenance check | Rejects any artifact whose `workflow_run` fails repository, non-fork, default-branch, trusted-event, exact caller `workflow_path`, digest, or `age_recipient_sha256` checks. |
| Release notes exceed GitHub's 125,000-char Release body limit | `notes.py` UTF-16 length check | Preserves 100% of commits in `release-notes.md`, sets `notes-truncated-for-github-release=true`, and writes a compliant summary + pointer in `github-release-body.md`. |
| Stated or initial version invalid, `<= baseline`, or already tagged/released | `version.py` in `capture` / `decide` | Fails closed visibly with `::error::` before any provider runs (on stated/initial) or before handoff. |

## See Also

- [project/workflows/spec/domain/release](../../spec/domain/release.md)
- [project/workflows/spec/feature/release/judged-release](../../spec/feature/release/judged-release.md)
- third-party/codex-cli/ci-managed-auth
- third-party/codex-cli/permissions
- third-party/codex-cli/install-and-update
- third-party/claude-code-action/subscription-auth
- third-party/github-actions/secret-and-artifact-lifecycle
- third-party/github-actions/hosted-runtime-validation
- third-party/age/file-encryption
