---
description: Architectural design of the judged-release reusable GitHub Actions workflow — fail-closed default-branch guard, pinned commit capture, read-only native-CLI repo-tool judging, cached pinned binaries, ordered Claude/Codex failover, public-repo-safe Codex auth stream with cold-fallback keepalive, and unbounded release-notes handoff.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Design

## Purpose

Defines the structural architecture, wire contracts, job topology, security
confinement, binary caching, and durable state machine of
`.github/workflows/judged-release.yml` and `scripts/judged-release/`, realizing
`project/workflows/spec/domain/release` and
`project/workflows/spec/feature/release/judged-release` under
`project/workflows/policy/reliability-checklist`,
`sdlc/policy/ci-pipeline-conventions`, `sdlc/policy/security-awareness`,
`sdlc/policy/state-storage`, `sdlc/policy/no-inline-logic`,
`sdlc/policy/substrate-anchoring`, `sdlc/policy/shell/core`,
`sdlc/policy/python/core`, `sdlc/policy/testing`, and
`general/principle/intelligence-boundaries`.

## Inputs/Outputs

### `on.workflow_call` inputs

| Input | Type | Default | Contract |
| --- | --- | --- | --- |
| `operation` | `string` | `'release'` | Closed set: `release`, `dry-run`, `seed`, `reseed`. |
| `version` | `string` | `''` | Optional explicit stable SemVer (`X.Y.Z` or `<tag-prefix>X.Y.Z`); normalized to bare `X.Y.Z`. |
| `initial-version` | `string` | `''` | Project's declared stable SemVer (`X.Y.Z`); consulted only on first release when `version` is empty. |
| `providers` | `string` | `'claude,codex'` | Non-empty comma-separated ordered list over `{claude, codex}`; duplicates are rejected fail-closed. |
| `codex-environment` | `string` | `'codex-release'` | Calling repo's protected GitHub Environment holding Codex secrets; attached only on Codex jobs via a guaranteed non-empty expression. |
| `tag-prefix` | `string` | `'v'` | Git-tag-safe prefix used to match completed GitHub Releases and format `tag` (regex-escaped on match). |
| `claude-model` | `string` | `''` | Optional Claude model override matching the strict identifier allowlist. |
| `codex-model` | `string` | `''` | Optional Codex model override matching the strict identifier allowlist. |

### `on.workflow_call` secrets

| Secret | Required | Scope & consumption |
| --- | --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN` | `false` | Long-lived Claude subscription token (`claude setup-token`). Read only by Claude judge jobs; never stored back. |
| `CODEX_AUTH_AGE_IDENTITY` | `false` | `age` X25519 private identity. Stored in `codex-environment`; bound via `env:` only on Codex seed, pre-run restore, and post-run settle steps. |
| `CODEX_AUTH_SEED` | `false` | Initial or replacement Codex `auth.json`. Stored in `codex-environment`; read only by `seed-codex` during `operation: seed` or `reseed`, never via workflow inputs and never during `release`/`dry-run`. |

### Caller prerequisites

- **CI ordering:** Caller composes `judged-release.yml` after its own check
  jobs via `needs:` in the same workflow run.
- **Serialization:** Caller serializes release runs under one `concurrency`
  group with `cancel-in-progress: false`.
- **Completed-release record:** Caller publishes completed releases as
  non-draft, non-prerelease GitHub Releases tagged `<tag-prefix>X.Y.Z` and
  honors `dry-run == 'true'` by publishing nothing.
- **Environment and secret isolation:**
  - When Codex is configured (same-organization/enterprise callers), the caller
    passes `secrets: inherit`, configures `codex-environment` with a deployment
    branch policy restricted exclusively to the default branch, keeps
    `CODEX_AUTH_AGE_IDENTITY` and `CODEX_AUTH_SEED` strictly in
    `codex-environment`, governs default-branch workflow edits so only the
    release workflow references `codex-environment` (or attaches a custom
    deployment protection rule GitHub App), and isolates unrelated
    publish/deploy/signing secrets in separate GitHub Environments rather than
    repository or organization scope.
  - Claude-only callers pass `providers: claude` and explicit
    `CLAUDE_CODE_OAUTH_TOKEN` without `secrets: inherit` or any Codex
    environment.
  - Cross-organization callers cannot use `secrets: inherit` and therefore use
    Claude-only explicit secret passing or an intra-organization mirror.

### `on.workflow_call` outputs

Workflow outputs coalesce across `jobs.decide.outputs.*` and
`jobs.seed-codex.outputs.*`, with `commit` sourced from
`jobs.guard.outputs.captured_sha`:

| Output | Values / format | Meaning |
| --- | --- | --- |
| `released` | `'true'` \| `'false'` | `'true'` on releasable `release`/`dry-run` outcomes; `'false'` on `no-change`, `no-release`, `seed`, `reseed`. |
| `version` | `X.Y.Z` or `''` | Decided, declared, or stated bare SemVer when `released == 'true'`. |
| `tag` | `<tag-prefix>X.Y.Z` or `''` | Tag corresponding to `version`. |
| `commit` | 40-hex SHA | Triggering run's captured commit (`github.sha`). |
| `dry-run` | `'true'` \| `'false'` | `'true'` when `operation == 'dry-run'`, `'false'` otherwise (including `seed`/`reseed`). |
| `decision-mode` | `judged` \| `first-release` \| `stated` \| `no-change` \| `no-release` \| `seed` \| `reseed` | Resolution path taken by the run. |
| `classification` | `none` \| `patch` \| `minor` \| `major` \| `''` | Validated AI classification on judged runs; empty otherwise. |
| `provider` | `claude` \| `codex` \| `''` | Winning AI provider; empty when none ran or none succeeded on a non-judged path. |
| `baseline-version` | `X.Y.Z` or `''` | Resolved completed-release baseline version. |
| `baseline-commit` | 40-hex SHA or `''` | Resolved completed-release baseline commit SHA. |
| `notes-artifact` | artifact name or `''` | Name of the immutable run artifact (`judged-release-notes-<run_id>-<run_attempt>`) on releasable runs; empty otherwise. |
| `notes-truncated-for-github-release` | `'true'` \| `'false'` | `'true'` only when `release-notes.md` exceeds the 125,000 UTF-16 code-unit GitHub Releases body ceiling; `'false'` otherwise (including `seed`/`reseed`). |

### Handoff artifact layout (`notes-artifact`)

- `release-notes.md`: Complete UTF-8 Markdown release notes carrying the
  validated AI summary (when present) and every commit in the interval
  (`baseline..captured`, reachable from `captured` on first release, or an
  explicit 0-new-commit promotion note on a stated-version run at
  `captured == baseline`) with abbreviated SHA and subject. Never truncated and
  never routed through `GITHUB_OUTPUT`.
- `github-release-body.md`: Byte-identical to `release-notes.md` when within
  the GitHub Releases body ceiling; otherwise carries heading, AI summary (when
  present), total commit count, comparison link, and explicit pointer to the
  complete `release-notes.md` artifact and Git interval.
- `release-handoff.json`: Structured handoff record (`version`, `tag`,
  `commit`, `dry_run`, `decision_mode`, `classification`, `provider`,
  `baseline_version`, `baseline_commit`, `commit_count`,
  `notes_truncated_for_github_release`, `attempts`).

### Wire schemas

- **Judgment report (`ai_task == 'judge'`):** Strict JSON object
  (`additionalProperties: false`, schema file
  `scripts/judged-release/prompts/judge.schema.json`, validated by
  `scripts/judged-release/judge_logic.py`) requiring `classification` (`none` |
  `patch` | `minor` | `major`), non-empty `rationale`, `contract_changes`
  (array of strict objects with `surface`, `item`, `change_type` in `added` |
  `modified` | `removed`, `details`), `release_notes` (string, empty permitted
  only when `classification == 'none'`), and `assessment_complete` (boolean,
  must be `true` to authorize a decision).
- **Summary report (`ai_task == 'summary'`):** Strict JSON object
  (`additionalProperties: false`, schema file
  `scripts/judged-release/prompts/summary.schema.json`, validated by
  `scripts/judged-release/judge_logic.py`) requiring non-empty `release_notes`
  and `summary_complete` (boolean, must be `true` for inclusion in release
  notes).
- **`CodexAuthStream` wire record (`auth-envelope.json` + `auth-state.age`):**
  Strict JSON envelope validated by `scripts/judged-release/judge_logic.py`
  recording `schema_version`, `phase` (`seeded` | `begun` | `settled`),
  monotonic `generation`, `workflow_producer` (`repository`, `workflow_path`,
  `event`, `ref`, `run_id`, `run_attempt`, `head_sha`), `predecessor`
  (`artifact_id`, `name`, `digest`, `generation`, `run_id`, `run_attempt`,
  `age_recipient_sha256`), `begin_checkpoint`, `ciphertext_sha256`,
  `age_recipient_sha256`, `refreshed_at`, and `reseed`.

## Invariants

### 1. Fail-closed trusted default-branch admission and event compatibility

- The entry job `guard` runs unconditionally (no job-level `if:`), checks out
  `scripts/judged-release/` from `${{ job.workflow_repository }}` at
  `${{ job.workflow_sha }}` under `permissions: { contents: read }`, attaches
  no `environment:`, and references no secrets.
- `scripts/judged-release/guard.sh` receives all context values via `env:` and
  rejects any run where:
  - `github.event_name` is outside the closed allowlist
    `{"schedule", "push", "workflow_dispatch"}`,
  - `github.event.repository.default_branch` is empty or
    `github.ref != "refs/heads/" + default_branch`,
  - `github.sha` is not a 40-hex commit SHA,
  - `operation` is outside `{"release", "dry-run", "seed", "reseed"}`,
  - `providers` is empty, contains unknown names, or contains duplicates,
  - `codex-environment` is blank, contains whitespace, or violates safe
    environment-name characters when Codex is in `providers` or `operation` is
    `seed`/`reseed`,
  - `claude-model` or `codex-model` is non-empty and fails the strict
    identifier allowlist (`^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$`, no
    whitespace, quotes, newlines, or leading `-`), or
  - `tag-prefix` is non-empty and fails the strict git-tag-safe allowlist.
- Rejection emits a visible `::error::` naming the rejected field without
  echoing secrets and exits non-zero. Every downstream job depends on `guard`.
- `judged-release.yml` exposes no bypass input that skips or weakens `guard`.
- **Event-path compatibility (`project/workflows/policy/reliability-checklist`):**
  Every third-party action invoked by `judged-release.yml` (`actions/checkout`,
  `actions/cache`, `actions/upload-artifact`, `actions/download-artifact`) is
  event-agnostic across `schedule`, `push`, and `workflow_dispatch`. Claude runs
  via the direct pinned native `claude` CLI rather than
  `anthropics/claude-code-action`, because `claude-code-action` rejects `push`
  events with `Unsupported event type: push`.

### 2. Triggering-run capture and total version-input precedence

- `capture` holds `permissions: { contents: read }` only, never reads
  `CodexAuthStream`, checks out exact `ref: ${{ needs.guard.outputs.captured_sha
  }}` (`fetch-depth: 0`, `persist-credentials: false`), verifies
  `git rev-parse HEAD == captured_sha`, and queries completed releases and Git
  tags via `gh api --paginate` directly inside `scripts/judged-release/capture.sh`
  (passing the pre-fetched JSON to `scripts/judged-release/judge_logic.py` for
  pure SemVer evaluation).
- Version-input precedence over `(has_baseline, version, initial-version)` is
  total:
  1. `version != ''`: selects `decision-mode = stated` and ignores
     `initial-version`; validates stable SemVer (stripped of optional
     `<tag-prefix>`), unused in completed releases and Git tags, and strictly
     `> baseline_version` when a baseline exists. The interval is
     `baseline..captured` when a baseline exists, else all commits reachable
     from `captured_sha`. When `captured_sha == baseline_sha`, sets
     `ai_task = none` and produces deterministic 0-new-commit promotion notes.
  2. `version == ''` and no baseline: selects `decision-mode = first-release`,
     requiring a valid, unused stable SemVer in `initial-version`, with
     `ai_task = summary` over all commits reachable from `captured_sha`.
  3. `version == ''` and baseline exists: ignores `initial-version` completely;
     selects `decision-mode = no-change` (`ai_task = none`) when
     `captured_sha == baseline_sha`, else `decision-mode = judged`
     (`ai_task = judge`) over `baseline..captured`.

### 3. Read-only repository-tool confinement and prompt-injection boundary

- All scripts, prompts, and schemas come from `${{ job.workflow_repository }}`
  at `${{ job.workflow_sha }}`; no file from the calling repository is executed.
- `capture.sh` exports a `MANIFEST.sha256`-sealed read-only evidence bundle
  (`manifest.json`, `commits.txt`, bounded `diffs/`, plain-file gitless
  `source/` tree streamed from `git ls-tree -r -z` + `git cat-file --batch`
  through `judge_logic.py export-tree` with `.git/` exclusion and symlink/path
  escape rejection, changed `baseline/` files, `prompt.md`, and `schema.json`).
- Prompts declare an explicit prompt-injection boundary marking all commit
  messages, diffs, and repository files as untrusted data to inspect.
- **Pinned tool binary caching (`sdlc/policy/ci-pipeline-conventions`):**
  Every downloaded outside binary (`claude`, `codex`, `age`) is version- and
  SHA-256-pinned, restored across runs via one SHA-pinned `actions/cache` step
  keyed on `<tool>-linux-<arch>-<version>-<sha256>`, downloaded by
  `scripts/judged-release/install-tool.sh` only on cache miss, and verified with
  `sha256sum --check --strict` unconditionally before execution (closing
  public-repo cache-tampering exposure without re-downloading on cache hit).
- **Claude jobs** (`permissions: { contents: read }`, no `environment:`):
  - Provision the cached, SHA-256-verified pinned native `claude` binary (no
    Node.js, Bun, or scratch `.git` wrapper required).
  - Run `scripts/judged-release/run-claude.sh` directly inside the gitless
    exported inspection workspace holding only `prompt.md`, `evidence/`,
    `source/`, and `baseline/`.
  - Invoke `claude -p` with `--restricted`, `--safe-mode`,
    `--tools "Read,Glob,Grep"`, `--allowedTools "Read,Glob,Grep"`,
    `--disallowedTools "mcp__*"`, `--strict-mcp-config`,
    `--mcp-config '{"mcpServers":{}}'`, `--disable-slash-commands`,
    `--permission-mode dontAsk`, `--permission-prompts none`,
    `--no-session-persistence`, `--max-turns <N>`, `--output-format json`,
    `--json-schema <schema>`, and optional `--model <validated-claude-model>`
    passed as discrete argv tokens (never `--bare`, which disables OAuth).
  - Run under `env -i` with ONLY `HOME` (fresh temp dir), `PATH`, `TMPDIR`,
    `LANG`, `LC_ALL`, `SSL_CERT_FILE`/`SSL_CERT_DIR`, and
    `CLAUDE_CODE_OAUTH_TOKEN` (explicitly scrubbing `ANTHROPIC_API_KEY`,
    `ANTHROPIC_AUTH_TOKEN`, `GITHUB_TOKEN`, and all runner/Actions tokens),
    bounded by an internal `timeout` shorter than job `timeout-minutes`.
  - Capture stdout/stderr strictly to private `0600` files until masking and
    exact-secret scrubbing complete; extract `.structured_output` and validate
    independently via `judge_logic.py validate-report`. Nothing is written back.
- **Codex jobs** (`permissions: { contents: read, actions: read }`,
  `environment: ${{ inputs.codex-environment || 'codex-release' }}`):
  - Provision cached, SHA-256-verified pinned standalone `age` and `codex`
    binaries via `actions/cache` + `install-tool.sh`, failing closed on any
    download or checksum error.
  - Configure a scoped Ubuntu AppArmor profile for `/usr/bin/bwrap` and execute
    a credential-free `codex sandbox` readiness probe verifying read access to
    evidence and negative-path denial of `$CODEX_HOME`, controller staging dir,
    `/proc`, and outbound network **before** restoring any auth credential.
  - Stage a clean private `$CODEX_HOME` containing only `auth.json` and the
    generated `release-inspector.config.toml` (no user `config.toml`), and
    invoke `codex exec` with `--strict-config` and `--profile
    release-inspector` (never `--ignore-user-config`, which skips profile
    loading), passing any validated `codex-model` strictly as discrete argv
    tokens.
  - The generated profile enforces file-backed auth storage, read-only
    filesystem confinement over the workspace, explicit denial of controller
    staging, `$CODEX_HOME`, `/proc`, `/tmp`, `/run`, and `/var/run`, disabled
    sandbox network, disabled built-in `web_search`, empty `[mcp_servers]`, and
    disabled repository project-doc loading (`project_doc_max_bytes = 0`).
  - Step-level secret isolation: `CODEX_AUTH_AGE_IDENTITY` and `GITHUB_TOKEN`
    are bound via `env:` strictly to separate pre-run restore/`begun` and
    post-run encrypt/`settled` steps, never to the `codex exec` step; any
    temporary `age` identity file is unlinked before the restore step exits.
  - `codex exec` runs under `env -i` with a strict minimal environment allowlist
    (`HOME`, `PATH`, `TMPDIR`, `CODEX_HOME`, `LANG`, `LC_ALL`), an internal
    `timeout` strictly shorter than job `timeout-minutes`, and stdout/stderr
    redirected strictly to private runner-local files (`0600`) until post-run
    `auth.json` token extraction, `::add-mask::` registration, and scrubbing
    complete.
  - Once the `begun` checkpoint upload is confirmed, post-run `auth.json`
    masking, validation, encryption, and `settled` upload/confirmation run
    unconditionally under
    `if: always() && !cancelled() && steps.begun_confirm.outputs.confirmed == 'true'`
    whenever valid `auth.json` remains on disk. Report consumption requires
    confirmed `settled` persistence.
- Report validation enforces only JSON Schema conformance, closed enum
  membership, completion booleans, and exact-secret non-containment
  (`general/principle/intelligence-boundaries`).

### 4. Durable state placement and `CodexAuthStream` lifecycle (`sdlc/policy/state-storage`)

- **Zero write permissions:** Every job in `judged-release.yml` holds at most
  `contents: read` and `actions: read`; artifact uploads use GitHub Actions'
  internal runtime token.
- **Transient state:** `CLAUDE_CODE_OAUTH_TOKEN` (never persisted); run-scoped
  evidence/attempt artifacts (7-day retention) and handoff `notes-artifact`
  (30-day retention); `actions/cache` entries strictly for public checksum-pinned
  tool binaries (`claude`, `codex`, `age`), never for credentials or auth state.
- **Authoritative state (`CodexAuthStream`):**
  - *Nature:* Authoritative external-session state + external bookkeeping.
  - *Owner:* Codex jobs (`seed-codex`, `judge-*-codex`, `keepalive-codex`)
    exclusively.
  - *Loss cost:* Lost single-use refresh-token family requiring manual
    `codex login` and `operation: reseed`.
  - *Medium:* Immutable GitHub Actions artifacts (90-day retention) carrying
    `age` v1 ciphertext (`auth-state.age`) and `auth-envelope.json`, accessed
    via maintained `gh api` CLI inside `scripts/judged-release/codex-auth.sh`.
  - *Write isolation:* Caller's serialized `concurrency` group plus internal
    `begun` → `settled` monotonic generation chaining.
  - *Scope & lifecycle:* Repository-scoped `(repository, workflow_path)`.
    `codex-auth.sh` and `judge_logic.py verify-auth-chain` never download
    `expired: true` artifacts. `operation: seed` fails closed if any non-expired
    provenance-verified artifact for the active recipient exists;
    `operation: reseed` succeeds on live, expired-only, or empty history
    (`generation = max_seen_gen + 1`, default `0`, `reseed: true`).
    Cold-fallback keepalive uses an internal 7-day staleness threshold owned by
    `judge_logic.py verify-auth-chain` and evaluated exclusively by
    `keepalive-codex`.
- **Exact-credential non-disclosure:** Every active credential
  (`CLAUDE_CODE_OAUTH_TOKEN`, `CODEX_AUTH_AGE_IDENTITY`, `CODEX_AUTH_SEED`,
  `GITHUB_TOKEN`, and all non-null tokens extracted from pre-run and post-run
  `auth.json`) is masked via `::add-mask::`, scrubbed verbatim from retained
  diagnostics, and rejected verbatim from model outputs and release notes.

### 5. Narrow script footprint, language boundaries, pinning, and verification

- **Strict shell/Python boundary (no growing Python library, no Python service-CLI shelling):**
  - *Workflow edge:* `.github/workflows/judged-release.yml` delegates every
    non-trivial `run:` step in a single line to `scripts/judged-release/*.sh`
    (`sdlc/policy/no-inline-logic`).
  - *Narrow Bash scripts (`scripts/judged-release/*.sh`, `sdlc/policy/shell/core`,
    `set -euo pipefail`, `shellcheck`-clean):* Own all external CLI, GitHub REST
    API (`gh api --paginate`), `git`, `age`, `claude`, `codex`, `bwrap`, and
    Actions file plumbing — `guard.sh`, `install-tool.sh`, `capture.sh`,
    `run-claude.sh`, `codex-auth.sh`, `run-codex.sh`, and `decide.sh`.
  - *Single narrow pure-data Python helper (`scripts/judged-release/judge_logic.py`,
    stdlib-only, `sdlc/policy/python/core`):* Imports no `subprocess` and makes
    no network, GitHub API, or external-CLI calls. Implements strictly
    deterministic stdin/file-to-JSON/file transforms (`semver`, `export-tree`,
    `validate-report`, `verify-auth-chain`, `assemble-notes`) alongside static
    prompt/schema files under `scripts/judged-release/prompts/`.
- **Supply-chain pinning:** Every third-party action is pinned to a 40-char
  commit SHA with a version comment (`actionlint.yml`, `scripts/check-pins.py`);
  every downloaded CLI binary (`claude`, `codex`, `age`) is version- and
  SHA-256-pinned and cached via SHA-pinned `actions/cache`.
- **Verification without an unapproved test corpus (`sdlc/policy/testing`,
  `sdlc/policy/python/testing`, `sdlc/policy/live-verification`):**
  `InstruktAI/workflows` has no project test-authorship opt-in ruling; no
  persistent helper unit-test suite or `test/judged-release/` corpus is
  authored. Delivery and ongoing verification rely on existing repository gates
  (`actionlint.yml`, `scripts/check-pins.py`, `shellcheck`,
  `instrukt docs validate`), `project/workflows/policy/reliability-checklist`
  per-event trigger verification (`schedule`, `push`, `workflow_dispatch`), and
  delivery-time behavioral checks under `sdlc/policy/live-verification`.

## Primary flows

### Job graph (`ubuntu-latest` for every job)

```mermaid
flowchart TD
    G["guard (contents: read, no env, no if)"]
    G -->|"operation in {seed, reseed}"| S["seed-codex (contents: read, actions: read, env)"]
    G -->|"operation in {release, dry-run}"| C["capture (contents: read)"]
    C -->|"ai_task != none & p1=claude"| C1["judge-slot1-claude (contents: read, continue-on-error)"]
    C -->|"ai_task != none & p1=codex"| X1["judge-slot1-codex (contents: read, actions: read, env, continue-on-error)"]
    C1 -->|"p2=codex & slot1 != valid"| X2["judge-slot2-codex (contents: read, actions: read, env, continue-on-error)"]
    X1 -->|"p2=claude & slot1 != valid"| C2["judge-slot2-claude (contents: read, continue-on-error)"]
    C1 -->|"p1=claude & valid & slot2 skipped"| K["keepalive-codex (contents: read, actions: read, env, continue-on-error)"]
    X2 --> K
    C --> D["decide (contents: read)"]
    C1 --> D
    X1 --> D
    X2 --> D
    C2 --> D
```

### Flow 1 — Judged release / dry-run (default `providers: claude,codex`)

1. `guard` enforces trusted default-branch admission and input allowlists via
   `guard.sh`, pinning `captured_sha = github.sha`.
2. `capture` checks out `captured_sha`, resolves the completed baseline via
   `gh api --paginate` in `capture.sh`, and applies total version-input
   precedence via `judge_logic.py semver`. On `captured_sha == baseline_sha`
   (`no-change`), `ai_task = none` skips all provider jobs and
   `keepalive-codex`; otherwise `capture.sh` streams the gitless `source/` and
   `baseline/` trees through `judge_logic.py export-tree` and uploads the
   `MANIFEST.sha256`-sealed evidence bundle.
3. All four provider jobs declare job-level `continue-on-error: true`, bounded
   `timeout-minutes` (with shorter internal `timeout`), SHA-pinned
   `actions/cache` + `install-tool.sh` checksum verification, an
   `if: always() && !cancelled()` sanitized attempt-artifact upload step, and an
   explicit positive `valid: 'true'` output emitted only after full validation
   (and confirmed `settled` persistence for Codex).
4. Slot-2 jobs gate on
   `if: always() && !cancelled() && needs.capture.result == 'success' && <p2 matches> && needs.<slot1>.result != 'skipped' && needs.<slot1>.outputs.valid != 'true'`.
   A valid `none` classification emits `valid: 'true'`, terminating failover.
5. `keepalive-codex` declares
   `needs: [guard, capture, judge-slot1-claude, judge-slot2-codex]`, job-level
   `continue-on-error: true`, bounded `timeout-minutes`, and gates on
   `if: always() && !cancelled() && needs.capture.result == 'success' && needs.guard.outputs.codex_configured == 'true' && needs.guard.outputs.provider_1 == 'claude' && needs.capture.outputs.ai_task != 'none' && needs.judge-slot1-claude.outputs.valid == 'true' && needs.judge-slot2-codex.result == 'skipped'`.
   It evaluates `CodexAuthStream` with full `age_recipient_sha256` provenance:
   - Fresh verified stream → exits `0` immediately without installing `codex`
     or calling the model.
   - Zero live verified artifacts or unsettled `begun` at/after latest verified
     `reseed` → emits visible `::warning::` + `$GITHUB_STEP_SUMMARY` reseed
     guidance and exits `0`.
   - Stale verified stream → provisions cached `codex`, runs sandbox readiness →
     restore → `begun` → minimal empty-dir `codex exec` refresh → unconditional
     `settled` upload & confirm. An `if: always() && !cancelled()` step emits a
     visible sanitized `::warning::` and `$GITHUB_STEP_SUMMARY` notice on any
     unconfirmed refresh without blocking Claude's handoff.
6. `decide` (without `continue-on-error`) gates on
   `if: always() && !cancelled() && needs.capture.result == 'success'`, inspects
   every slot where `needs.<slot>.result != 'skipped'`, synthesizes a visible
   sanitized failure record if an attempted slot uploaded no attempt artifact,
   writes all attempt outcomes to `$GITHUB_STEP_SUMMARY`, computes the next
   SemVer deterministically via `judge_logic.py assemble-notes`, uploads
   `notes-artifact`, and emits the handoff outputs.

### Flow 2 — First release and stated version

1. `capture` routes via the total precedence contract to `stated` or
   `first-release`. On `stated` with `captured_sha == baseline_sha`,
   `ai_task = none` bypasses providers and emits deterministic 0-new-commit
   promotion notes.
2. Otherwise `ai_task = summary` runs the ordered provider slots under the
   summary schema. Any provider error, malformed JSON, `summary_complete !=
   true`, empty `release_notes`, secret hit, or unsettled Codex auth leaves
   `valid != 'true'`, records a sanitized failure reason, and triggers slot 2.
   If no valid summary is produced, `decide` succeeds with the declared/stated
   version and complete deterministic commit-list notes.

### Flow 3 — Codex seed and reseed

1. Maintainer stores `auth.json` in `codex-environment`'s `CODEX_AUTH_SEED`
   secret and dispatches the release workflow on the default branch with
   `operation: seed` or `reseed`.
2. `guard` enforces trusted default-branch execution and input allowlists first.
3. `seed-codex` gates solely on `operation in {'seed', 'reseed'}` (independent
   of `providers`), attaches `codex-environment`, provisions cached `age`,
   validates `CODEX_AUTH_AGE_IDENTITY` and `CODEX_AUTH_SEED`, masks all
   extracted tokens, enforces `seed` non-overwrite over non-expired verified
   artifacts and `reseed` advancement over live/expired/empty history via
   `codex-auth.sh` + `judge_logic.py verify-auth-chain`, encrypts with `age`,
   uploads and confirms the immutable `seeded` artifact, scrubs staging files,
   and emits `released='false'`, `dry-run='false'`, `decision-mode`, and
   `notes-truncated-for-github-release='false'`.

### Flow 4 — Claude-only consumer

Caller sets `providers: claude` and passes `CLAUDE_CODE_OAUTH_TOKEN`. On
`release` and `dry-run` operations, all Codex jobs (`seed-codex`,
`judge-slot1-codex`, `judge-slot2-codex`, `keepalive-codex`) evaluate
`if: false` and are skipped without evaluating or creating `codex-environment`;
`capture`, `judge-slot1-claude`, and `decide` require only `contents: read`.

## Failure modes

| Failure | Detection | Behavior |
| --- | --- | --- |
| Non-default branch, untrusted trigger, or invalid input (`providers`, `codex-environment`, `claude-model`, `codex-model`, `tag-prefix`) | `guard.sh` in unconditional `guard` job | Fails visibly with `::error::` without attaching environments, reading secrets, calling providers, or handing over a version. |
| Provider job fails, times out, crashes before artifact upload, or returns invalid/incomplete/token-leaking report | Provider `continue-on-error: true` + `valid != 'true'` + `decide` missing-artifact synthesis | Triggers slot-2 provider automatically; records or synthesizes sanitized failure reason in `$GITHUB_STEP_SUMMARY` and `release-handoff.json` even when slot 2 succeeds. |
| All configured providers fail on judged run | `decide.sh` + `judge_logic.py` | Emits `released=false`, prints every provider's sanitized reason via `::error::`, exits non-zero; no version handed over. |
| All configured providers fail or return invalid summary on `first-release` / `stated` | `decide.sh` + `judge_logic.py` | Rejects invalid summaries, records sanitized failure reasons in `$GITHUB_STEP_SUMMARY`, succeeds with declared/stated version and complete deterministic commit-list notes. |
| Cached or downloaded tool binary fails SHA-256 verification | `install-tool.sh` (`sha256sum --check --strict`) | Fails closed before execution; provider job fails over cleanly without exposing credentials. |
| Codex sandbox preflight fails before auth restore | Credential-free `codex sandbox` negative-path probe in `run-codex.sh` | Records sanitized setup failure without restoring credentials or writing `begun`; triggers fallback provider without burning `CodexAuthStream`. |
| `codex exec` exits non-zero or hits internal timeout after `begun` | Internal `timeout` + unconditional post-run settle step | Masks, validates, encrypts, and settles valid post-run `auth.json` on disk; fails over cleanly without bricking `CodexAuthStream`. |
| Hard runner loss or forced cancellation after `begun` before `settled` | `judge_logic.py verify-auth-chain` on next Codex run | Halts Codex restoration fail-closed with explicit `operation: reseed` guidance; falls over to next provider if configured. |
| `keepalive-codex` detects missing/expired/unsettled stream or fails during refresh | `keepalive-codex` (`continue-on-error: true`) + `if: always() && !cancelled()` summary step | Emits visible sanitized `::warning::` and `$GITHUB_STEP_SUMMARY` reseed notice without blocking Claude's valid release handoff. |
| Spoofed or expired artifact in repository artifact list | `codex-auth.sh` + `judge_logic.py verify-auth-chain` | Skips `expired: true` artifacts without download; rejects any artifact failing repository, non-fork, default-branch, trusted-event, exact caller `workflow_path`, digest, or `age_recipient_sha256` checks. |
| Release notes exceed GitHub Releases body ceiling | `judge_logic.py assemble-notes` UTF-16 length check | Keeps 100% of commits in `release-notes.md`, sets `notes-truncated-for-github-release=true`, and writes a bounded summary with pointer in `github-release-body.md`. |
| Stated version invalid, `<= baseline`, or already used; or missing/invalid `initial-version` on first release | `judge_logic.py semver` in `capture` | Fails closed visibly with `::error::` before any provider runs. |

## See Also

- [project/workflows/spec/domain/release](../../spec/domain/release.md)
- [project/workflows/spec/feature/release/judged-release](../../spec/feature/release/judged-release.md)
- [project/workflows/policy/reliability-checklist](../../policy/reliability-checklist.md)
