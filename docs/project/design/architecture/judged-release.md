---
description: Architectural design of the judged-release reusable GitHub Actions workflow — fail-closed default-branch guard, pinned commit capture, read-only native-CLI repo-tool judging, cached pinned binaries, ordered Claude/Codex failover, public-repo-safe Codex auth stream with cold-fallback keepalive, and unbounded release-notes handoff.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Design

## Purpose

Defines the durable structural architecture, security confinement, binary
integrity, state placement, and failure contracts of
`.github/workflows/judged-release.yml` and `scripts/judged-release/`, realizing
`project/workflows/spec/domain/release` and
`project/workflows/spec/feature/release/judged-release` under
`project/workflows/policy/reliability-checklist`,
`sdlc/policy/ci-pipeline-conventions`, `sdlc/policy/security-awareness`,
`sdlc/policy/state-storage`, `sdlc/policy/no-inline-logic`,
`sdlc/policy/substrate-anchoring`, `sdlc/policy/shell/core`,
`sdlc/policy/python/core`, `sdlc/policy/testing`, and
`general/principle/intelligence-boundaries`. Current input/output declarations,
defaults, retention periods, thresholds, schemas, and job expressions live in
their executable owners rather than being copied here.

## Inputs/Outputs

### Authoritative interface declarations

- **Workflow inputs, secrets, and outputs:** Declared authoritatively in
  `.github/workflows/judged-release.yml` (`on.workflow_call`), with workflow
  outputs coalescing across decision, seeding, and admission jobs.
- **Structured report schemas and auth envelope:** Owned authoritatively by
  `scripts/judged-release/prompts/judge.schema.json`,
  `scripts/judged-release/prompts/summary.schema.json`, and
  `scripts/judged-release/judge_logic.py`.

### Durable interface and secret-consumption boundaries

- **Input semantics:** `version` overrides AI version judgment and ignores
  `initial-version`; `initial-version` applies only on a project's first
  release when `version` is empty; `providers` is a non-empty ordered list
  without duplicates; `codex-environment` binds exclusively on Codex jobs via a
  guaranteed non-empty expression; optional model overrides and `tag-prefix`
  are validated against strict allowlists before any downstream step runs.
- **Secret consumption:**
  - `CLAUDE_CODE_OAUTH_TOKEN` is read only by Claude judge jobs and never
    stored back.
  - `CODEX_AUTH_AGE_IDENTITY` is stored in the caller's protected Codex
    environment and bound via `env:` strictly to Codex seed, pre-run restore,
    and post-run settle steps — never to `codex exec`.
  - `CODEX_AUTH_SEED` is stored in the caller's protected Codex environment and
    read only by `seed-codex` during `seed`/`reseed` — never passed via
    workflow inputs and never read during `release`/`dry-run`.
- **Handoff artifact invariants (`notes-artifact`):**
  - `release-notes.md` carries the validated AI summary (when present) and
    every commit in the interval (or an explicit zero-new-commit promotion note
    on a stated-version run at the baseline commit). It is never truncated and
    never routed through `GITHUB_OUTPUT`.
  - `github-release-body.md` is byte-identical to `release-notes.md` while
    within the GitHub Releases body ceiling owned by
    `scripts/judged-release/judge_logic.py`; above that ceiling it carries a
    bounded heading, AI summary (when present), commit count, comparison link,
    and explicit pointer to `release-notes.md`, paired with the overflow signal
    output.
  - `release-handoff.json` carries the structured decision, baseline, commit
    count, overflow flag, and sanitized per-slot attempt diagnostics.
- **Wire-schema invariants:** Judgment and summary reports are closed JSON
  objects (`additionalProperties: false`) requiring explicit completion
  booleans before authorization. `CodexAuthStream` records pair authenticated
  ciphertext (`auth-state.age`) with a strict provenance, generation,
  predecessor, pre-execution checkpoint, and freshness envelope
  (`auth-envelope.json`).

### Caller prerequisites

- **CI ordering:** Caller composes `.github/workflows/judged-release.yml` after
  its own verification jobs in the same workflow run.
- **Serialization:** Caller serializes release runs under one non-cancelling
  concurrency group so no two runs access `CodexAuthStream` concurrently.
- **Completed-release record:** Caller publishes completed releases as
  non-draft, non-prerelease GitHub Releases matching `<tag-prefix>X.Y.Z` and
  honors the dry-run output by publishing nothing.
- **Least-privilege named secret passing and environment isolation:**
  - Callers pass only the named secrets required for their configured providers
    via explicit `secrets:` mapping (both within an organization and across
    organizations). GitHub Actions resolves named mappings for secrets stored
    solely in a protected environment when the called job binds that
    environment, with environment-secret precedence over repository or
    organization secrets; broad `secrets: inherit` is neither required nor
    prescribed.
  - When Codex is configured, the caller restricts `codex-environment`'s
    deployment branch policy exclusively to the default branch, stores
    `CODEX_AUTH_AGE_IDENTITY` and `CODEX_AUTH_SEED` strictly in that
    environment, and governs default-branch workflow edits so only the release
    workflow references `codex-environment` (or attaches a custom deployment
    protection rule GitHub App).
  - Claude-only callers configure Claude alone and pass only
    `CLAUDE_CODE_OAUTH_TOKEN`, without configuring any Codex environment or
    Codex secrets.

## Invariants

### 1. Fail-closed trusted default-branch admission and event compatibility

- The entry job `guard` runs unconditionally with read-only repository
  contents, no environment attachment, no secrets, and no bypass input. Every
  downstream job depends on `guard`.
- `scripts/judged-release/guard.sh` owns the exact allowlists and receives all
  trigger context and inputs via `env:`, rejecting fail-closed with a visible
  secret-free `::error::` whenever the trigger event is outside the trusted
  default-branch set, the ref does not match the repository's default branch,
  the commit SHA is malformed, or any operation, provider list, environment
  name, model override, or tag prefix violates its allowlist.
- **Event-path compatibility (`project/workflows/policy/reliability-checklist`):**
  Every third-party action invoked by `.github/workflows/judged-release.yml`
  (`actions/checkout`, `actions/cache`, `actions/upload-artifact`,
  `actions/download-artifact`) is event-agnostic across all admitted triggers.
  Claude runs via the direct pinned native `claude` CLI rather than
  `anthropics/claude-code-action`, because `claude-code-action` rejects `push`
  events with `Unsupported event type: push`.

### 2. Triggering-run capture and total version-input precedence

- `capture` holds read-only repository contents only, never reads
  `CodexAuthStream`, checks out the exact pinned triggering commit without
  persisting Git credentials, verifies `HEAD` against that SHA, and queries
  completed releases and Git tags via `gh api --paginate` in
  `scripts/judged-release/capture.sh` before passing the pre-fetched JSON to
  `scripts/judged-release/judge_logic.py`.
- Version-input precedence over baseline presence, explicit `version`, and
  `initial-version` is total and deterministic:
  1. Non-empty `version` selects `stated`, ignores `initial-version`, validates
     an unused stable SemVer strictly above any existing baseline, and bypasses
     AI providers with deterministic zero-new-commit promotion notes when the
     captured commit equals the baseline commit.
  2. Empty `version` with no baseline selects `first-release`, requires a
     valid unused stable SemVer in `initial-version`, and requests a summary
     over all commits reachable from the captured commit.
  3. Empty `version` with an existing baseline ignores `initial-version`,
     short-circuits as `no-change` (bypassing AI providers) when the captured
     commit equals the baseline commit, and otherwise selects `judged` over
     `baseline..captured`.

### 3. Read-only repository-tool confinement, binary integrity, and prompt-injection boundary

- All scripts, prompts, and schemas are checked out from the workflow
  repository at its exact executing SHA; no file from the calling repository is
  executed.
- `capture.sh` seals a read-only evidence bundle (`MANIFEST.sha256`),
  streaming the captured source tree and changed baseline files from Git object
  storage through `judge_logic.py export-tree` without `.git/` and rejecting
  symlink or path escapes.
- Prompts establish an explicit prompt-injection boundary marking commit
  messages, diffs, and repository files as untrusted data to inspect.
- **Cached pinned binaries (`sdlc/policy/ci-pipeline-conventions`):** Every
  downloaded outside tool binary (`claude`, `codex`, `age`) is version- and
  SHA-256-pinned, restored across runs by one SHA-pinned `actions/cache` step
  keyed on the pin, downloaded by `scripts/judged-release/install-tool.sh` only
  on cache miss, and verified with `sha256sum --check --strict` unconditionally
  before execution (closing public-repo cache-tampering exposure without
  re-downloading on cache hit).
- **Claude jobs** (read-only contents, no environment):
  - Execute the cached, checksum-verified native `claude` binary via
    `scripts/judged-release/run-claude.sh` directly inside the gitless exported
    workspace (requiring no Node.js, Bun, or scratch `.git` wrapper).
  - Enforce restricted, safe-mode, read-only workspace tool confinement with
    repository customizations, slash commands, MCP servers, web tools, shell,
    writes, and session persistence disabled while preserving subscription
    OAuth (`CLAUDE_CODE_OAUTH_TOKEN`) — never enabling modes that disable
    OAuth. Exact CLI flags and scrubbed minimal `env -i` allowlist (excluding
    API-key, GitHub, and Actions tokens) are owned by `run-claude.sh`.
  - Bound execution by an internal timeout shorter than the job timeout,
    capture stdout/stderr privately until masking and exact-secret scrubbing
    complete, validate `structured_output` independently via `judge_logic.py`,
    and persist nothing back.
- **Codex jobs** (read-only contents and actions, protected Codex environment):
  - Provision cached, checksum-verified `age` and `codex` binaries before
    running any model step.
  - Install a scoped Ubuntu AppArmor profile for `/usr/bin/bwrap` and pass a
    credential-free `codex sandbox` negative-path readiness probe (verifying
    evidence readability and denial of `$CODEX_HOME`, controller staging,
    `/proc`, and outbound network) **before** restoring any saved credential.
  - Stage a clean private `$CODEX_HOME` and invoke `codex exec` with strict
    profile loading (never passing flags that skip profile files) and discrete
    argv model overrides; profile rules, minimal `env -i` allowlist, and
    internal timeout headroom are owned by `scripts/judged-release/run-codex.sh`.
  - Step-level secret isolation binds `CODEX_AUTH_AGE_IDENTITY` and
    `GITHUB_TOKEN` strictly to separate pre-run restore/checkpoint and post-run
    settle steps, never to `codex exec`, unlinking temporary key files before
    step exit and capturing stdout/stderr privately until post-run `auth.json`
    token extraction, masking, and scrubbing complete.
- Report validation enforces only JSON Schema conformance, closed enum
  membership, completion booleans, and exact-secret non-containment
  (`general/principle/intelligence-boundaries`).

### 4. Durable state placement and `CodexAuthStream` lifecycle (`sdlc/policy/state-storage`)

- **Zero write permissions:** No job in `.github/workflows/judged-release.yml`
  requests repository or Actions write permissions; artifact uploads use
  GitHub Actions' internal runtime token.
- **Transient vs. authoritative placement:**
  - *Transient:* `CLAUDE_CODE_OAUTH_TOKEN` (never stored), run-scoped evidence,
    attempt, and handoff `notes-artifact` uploads (retention windows owned by
    `.github/workflows/judged-release.yml`), and `actions/cache` entries
    strictly for public checksum-pinned tool binaries (never credentials or
    auth state).
  - *Authoritative (`CodexAuthStream`):* External-session state and bookkeeping
    owned exclusively by Codex jobs (`seed-codex`, `judge-*-codex`,
    `keepalive-codex`); loss requires manual `codex login` and `reseed`.
    Stored in immutable GitHub Actions artifacts (retention owned by
    `.github/workflows/judged-release.yml`) carrying `age` ciphertext and
    provenance envelopes, accessed via `gh api` in
    `scripts/judged-release/codex-auth.sh` and serialized by the caller's
    concurrency group plus monotonic `begun`→`settled` generation chaining.
- **Stream integrity, persistence vs. freshness, and keepalive:**
  - `codex-auth.sh` and `judge_logic.py verify-auth-chain` skip `expired: true`
    artifacts without download and verify repository, non-fork, default-branch,
    trusted-event, exact caller `workflow_path`, digest, and active recipient
    provenance before restoration.
  - `seed` fails closed if any non-expired verified artifact for the active
    recipient exists; `reseed` succeeds over live, expired-only, or empty
    history and advances the generation monotonically to establish a new
    recovery boundary.
  - Once a pre-execution `begun` checkpoint is confirmed, post-run `auth.json`
    masking, validation, encryption, and `settled` upload/confirmation run
    unconditionally whenever valid `auth.json` remains on disk, preserving any
    rotated refresh token and closing the `begun`→`settled` chain. Report
    consumption requires confirmed `settled` persistence.
  - **Persistence is not freshness:** Unconditional `settled` persistence after a
    failed or timed-out `codex exec` closes the checkpoint chain without
    claiming a successful authenticated refresh. Envelope `refreshed_at`
    advances to the current timestamp only on `seed`/`reseed` or confirmed
    zero-exit `codex exec` execution; failed or timed-out executions carry
    forward the predecessor's `refreshed_at` so they never reset the keepalive
    staleness clock (threshold owned by
    `scripts/judged-release/judge_logic.py`).
  - `keepalive-codex` evaluates `codex exec` outcome and sanitized failure
    diagnostics independently of `settled` confirmation, surfacing any failed
    or unsettled refresh visibly without blocking Claude's release handoff.
- **Exact-credential non-disclosure:** Every active caller secret, GitHub
  token, and non-null credential extracted from pre-run or post-run `auth.json`
  is masked via `::add-mask::`, scrubbed verbatim from retained diagnostics,
  and rejected verbatim from model outputs and release notes.

### 5. Narrow script footprint, language boundaries, pinning, and verification

- **Strict shell/Python boundary:**
  - `.github/workflows/judged-release.yml` delegates every non-trivial `run:`
    step in a single line to `scripts/judged-release/*.sh`
    (`sdlc/policy/no-inline-logic`).
  - Narrow `shellcheck`-clean Bash scripts (`scripts/judged-release/*.sh`,
    `sdlc/policy/shell/core`) own all external CLI, GitHub REST API
    (`gh api --paginate`), `git`, `age`, `claude`, `codex`, `bwrap`, and
    Actions file plumbing.
  - A single narrow stdlib-only Python helper
    (`scripts/judged-release/judge_logic.py`, `sdlc/policy/python/core`)
    imports no `subprocess` and makes no network or third-party service calls,
    owning only pure deterministic stdin/file transforms alongside static
    prompts and schemas under `scripts/judged-release/prompts/`.
- **Supply-chain pinning:** Every third-party action is pinned to a 40-char
  commit SHA with a version comment (`actionlint.yml`, `scripts/check-pins.py`);
  every downloaded CLI binary is version- and SHA-256-pinned and cached via
  SHA-pinned `actions/cache`.
- **Verification without an unapproved test corpus (`sdlc/policy/testing`,
  `sdlc/policy/python/testing`, `sdlc/policy/live-verification`):** No
  persistent helper unit-test suite is authored without a project test-authorship
  opt-in. Verification relies on standing repo gates (`actionlint.yml`,
  `scripts/check-pins.py`, `shellcheck`, `instrukt docs validate`),
  `project/workflows/policy/reliability-checklist` event-path verification, and
  delivery-time live behavioral verification.

## Primary flows

### Job topology

Exact `needs:`, `if:`, `timeout-minutes`, `continue-on-error`, and
`retention-days` declarations live in `.github/workflows/judged-release.yml`.

```mermaid
flowchart TD
    G["guard (unconditional, secret-free)"]
    G -->|"seed / reseed"| S["seed-codex (protected env)"]
    G -->|"release / dry-run"| C["capture (pin SHA + evidence)"]
    C -->|"slot 1 = claude"| C1["judge-slot1-claude (non-fatal)"]
    C -->|"slot 1 = codex"| X1["judge-slot1-codex (protected env, non-fatal)"]
    C1 -->|"failover to codex"| X2["judge-slot2-codex (protected env, non-fatal)"]
    X1 -->|"failover to claude"| C2["judge-slot2-claude (non-fatal)"]
    C1 -->|"Claude succeeded; slot 2 skipped"| K["keepalive-codex (protected env, non-fatal)"]
    X2 --> K
    C --> D["decide (version + handoff)"]
    C1 --> D
    X1 --> D
    X2 --> D
    C2 --> D
```

### Flow 1 — Judged release and dry run

1. `guard` enforces trusted default-branch admission and input allowlists and
   pins the triggering commit.
2. `capture` checks out that commit, resolves the completed-release baseline,
   and applies total version-input precedence. On `no-change`, provider and
   keepalive jobs are skipped; otherwise `capture` uploads the sealed gitless
   evidence bundle.
3. Provider jobs run non-fatally so failures flow to slot 2 and `decide`,
   always uploading sanitized attempt diagnostics on non-cancelled exit and
   emitting a positive validity sentinel only after full validation (and
   confirmed `settled` persistence for Codex). A valid `none` classification
   emits the validity sentinel and ends failover.
4. Slot 2 runs only when slot 1 was attempted and did not emit a valid
   sentinel.
5. `keepalive-codex` runs in parallel with `decide` only when Codex is
   configured behind Claude, Claude succeeded at slot 1, and slot-2 Codex was
   skipped. It evaluates `CodexAuthStream` freshness once:
   - Fresh verified stream → exits cleanly without installing or invoking
     `codex`.
   - Missing, expired-only, or unsettled stream → emits visible reseed guidance
     without blocking Claude's handoff.
   - Stale verified stream → provisions cached `codex`, runs sandbox preflight,
     restores auth, writes `begun`, executes a minimal empty-workspace refresh,
     unconditionally settles valid post-run `auth.json` (advancing
     `refreshed_at` only on zero-exit execution), and reports any execution or
     settlement failure visibly without blocking Claude's handoff.
6. `decide` inspects every attempted slot, synthesizes a sanitized failure
   record if an attempted slot uploaded no attempt artifact, writes all attempt
   outcomes to `$GITHUB_STEP_SUMMARY`, computes the next SemVer
   deterministically, uploads `notes-artifact`, and emits the handoff outputs.

### Flow 2 — First release and stated version

1. `capture` routes via total precedence to `stated` or `first-release`. On
   `stated` at the baseline commit, providers are bypassed and deterministic
   zero-new-commit promotion notes are assembled.
2. Otherwise ordered providers run under the summary schema; any error, invalid
   summary, secret hit, or unsettled Codex auth falls over to slot 2. If no
   valid summary succeeds, `decide` still succeeds with the declared or stated
   version and complete deterministic commit-list notes while preserving
   sanitized attempt failure reasons.

### Flow 3 — Codex seed and reseed

1. Maintainer stores `auth.json` in `codex-environment`'s `CODEX_AUTH_SEED`
   secret and dispatches the release workflow on the default branch with
   `seed` or `reseed`.
2. `guard` enforces trusted default-branch admission first; `seed-codex` then
   validates credentials, masks extracted tokens, enforces `seed` non-overwrite
   or `reseed` monotonic advancement, encrypts with `age`, uploads and confirms
   the immutable `seeded` artifact with current `refreshed_at`, scrubs staging
   files, and emits non-releasing outputs.

### Flow 4 — Claude-only consumer

Caller configures Claude alone and passes only `CLAUDE_CODE_OAUTH_TOKEN`. All
Codex jobs are skipped without evaluating or creating `codex-environment`.

## Failure modes

| Failure | Detection | Behavior |
| --- | --- | --- |
| Non-default branch, untrusted trigger, or invalid input | `guard.sh` in unconditional `guard` job | Fails closed visibly with `::error::` without attaching environments, reading secrets, invoking providers, or handing over a version. |
| Provider job fails, times out, crashes before upload, or returns invalid/incomplete/token-leaking report | Non-fatal provider job + absent positive validity sentinel + `decide` missing-artifact synthesis | Triggers slot-2 provider automatically; records or synthesizes sanitized failure reason in `$GITHUB_STEP_SUMMARY` and `release-handoff.json` even when slot 2 succeeds. |
| All configured providers fail on a judged run | `decide.sh` + `judge_logic.py` | Emits non-releasing outputs, reports every provider's sanitized reason via `::error::`, and exits non-zero. |
| All configured providers fail or return invalid summary on `first-release` / `stated` | `decide.sh` + `judge_logic.py` | Rejects invalid summaries, records sanitized failure reasons in `$GITHUB_STEP_SUMMARY`, and succeeds with declared/stated version and complete deterministic commit-list notes. |
| Cached or downloaded tool binary fails checksum verification | `install-tool.sh` | Fails closed before execution; provider job fails over cleanly without exposing credentials. |
| Codex sandbox preflight fails before auth restore | Credential-free `codex sandbox` negative-path probe in `run-codex.sh` | Records sanitized setup failure without restoring credentials or writing `begun`; fails over without burning `CodexAuthStream`. |
| `codex exec` exits non-zero or hits internal timeout after `begun` | Internal `timeout` + unconditional post-run settle step | Masks, validates, encrypts, and settles valid post-run `auth.json` while carrying forward predecessor `refreshed_at` (never claiming a fresh refresh); fails over cleanly without bricking `CodexAuthStream`. |
| Hard runner loss or forced cancellation after `begun` before `settled` | `judge_logic.py verify-auth-chain` on next Codex run | Halts Codex restoration fail-closed with explicit `reseed` guidance; fails over to next provider if configured. |
| `keepalive-codex` detects missing/expired/unsettled stream, or `codex exec` fails/times out, or settlement fails | `keepalive-codex` execution-status and settlement check | Emits visible sanitized `::warning::` and `$GITHUB_STEP_SUMMARY` notice independently of settlement confirmation; failed execution never advances `refreshed_at`, and Claude's valid release handoff remains unaffected. |
| Spoofed or expired artifact in repository artifact list | `codex-auth.sh` + `judge_logic.py verify-auth-chain` | Skips `expired: true` artifacts without download; rejects any artifact failing provenance, digest, or active recipient checks. |
| Release notes exceed GitHub Releases body ceiling | `judge_logic.py assemble-notes` | Preserves 100% of commits in `release-notes.md`, sets overflow signal output, and writes a bounded summary with pointer in `github-release-body.md`. |
| Stated version invalid, at/below baseline, or already used; or missing/invalid `initial-version` on first release | `judge_logic.py semver` in `capture` | Fails closed visibly with `::error::` before any provider runs. |

## See Also

- [project/workflows/spec/domain/release](../../spec/domain/release.md)
- [project/workflows/spec/feature/release/judged-release](../../spec/feature/release/judged-release.md)
- [project/workflows/policy/reliability-checklist](../../policy/reliability-checklist.md)
