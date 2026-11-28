---
description: Canonical domain specification for the workflows release bounded context — trusted default-branch admission, read-only AI change judgment, provider failover, deterministic SemVer stepping, Codex saved-login stream, and same-run handoff.
delivered_by:
  - intelligence-operated-release
---

# Release — Spec

## What it is

The `release` bounded context in `InstruktAI/workflows` owns reusable,
intelligence-operated release decisioning for consuming repositories: trusted
default-branch admission enforcement, triggering-commit capture and completed
baseline resolution, read-only repository-tool AI judgment and summary
generation, ordered provider failover across subscription-authenticated Claude
and Codex judges, Codex saved-login lifecycle management on public and private
repositories, deterministic SemVer calculation, complete release-notes
assembly, and same-run handoff to the consuming project's build and publication
jobs.

It does not own consuming-project trigger scheduling, prior CI checks or PR
admission, run serialization (`concurrency`), workflow-exclusive credential or
environment governance, manifest version storage or mutation, build/packaging,
publication, dry-run suppression, or recording completed releases; each
consuming project owns those responsibilities under
`sdlc/policy/ci-pipeline-conventions`.

## Canonical fields

### Aggregates

#### ReleaseRun

- **Root entity:** `ReleaseRun` — one serialized invocation of
  `.github/workflows/judged-release.yml` for a consuming repository.
- **Contained entities and value objects:** `AdmissionVerdict` (event name,
  repository default branch, ref match, captured commit SHA), `BaselineSnapshot`
  (latest completed non-draft, non-prerelease release version, tag, commit SHA,
  and set of all recorded versions/tags), `EvidenceBundle` (immutable SHA-256
  manifested export of `captured_sha`, changed `baseline` files, commit log,
  bounded per-file diffs, prompt, and schema), `ProviderAttempt` (ordered slot,
  provider name, status, failure category, sanitized reason, exit code, optional
  validated `JudgmentReport` or `SummaryReport`), `VersionDecision`
  (`decision_mode`, `classification`, decided bare `version`, prefixed `tag`),
  and `ReleaseHandoff` (unbounded `release-notes.md` artifact, GitHub-bounded
  `github-release-body.md`, `dry-run` signal).
- **Invariants:**
  - Every invocation (release, dry-run, seed, reseed) passes `AdmissionVerdict`
    before any protected environment attaches, any saved credential is read or
    written, or any AI provider runs.
  - `captured_sha` is fixed at `github.sha` of the triggering run and never
    advances to newer commits on the default branch.
  - In a judged run with `captured_sha == baseline_sha`, no provider is
    attempted and no version is handed over.
  - In a judged run, no version is handed over unless a provider returns a
    structurally valid report with `assessment_complete == true` and a
    classification in `{patch, minor, major}`; a valid `none` classification is
    terminal and triggers no further provider.
  - A decided, declared, or stated version is strictly greater than the
    baseline version (when present), is a stable `X.Y.Z` SemVer, and never
    collides with any recorded release or tag. Below `1.0.0`, judged `major`
    and `minor` both step to the next minor; `1.0.0` is reached only via a
    stated version.
  - On `first-release` and `stated` paths, an unsuccessful or structurally
    invalid summary attempt never blocks handoff and never enters release notes;
    complete deterministic commit-list notes remain handed over with every
    unsuccessful attempt's sanitized reason visible.
  - No caller-supplied or dynamically refreshed credential appears in run logs,
    failure reasons, step summaries, or release notes.
- **Identifier:** `(repository, run_id, run_attempt)`.
- **Lifecycle:** Created on `workflow_call` entry, progresses monotonically
  through `guard` → (`seed-codex` | `capture` → provider slots → `decide` [+
  optional `keepalive-codex`]), and terminates with immutable workflow outputs
  and run artifacts.

#### CodexAuthStream

- **Root entity:** `CodexAuthStream` — the single serialized, encrypted Codex
  ChatGPT subscription-login state maintained for one consuming repository.
- **Contained entities and value objects:** `AuthEnvelope` (`schema_version`,
  `phase`, monotonic `generation`, `workflow_producer`, `predecessor`,
  `begin_checkpoint`, `ciphertext_sha256`, `age_recipient_sha256`,
  `refreshed_at`, `reseed`), `EncryptedAuthPayload` (`age` v1 authenticated
  ciphertext of `auth.json`), and `ArtifactReference` (`artifact_id`, `name`,
  `digest`, `generation`, `run_id`, `run_attempt`, `age_recipient_sha256`).
- **Invariants:**
  - Every persisted `auth.json` payload is authenticated-encrypted with `age` to
    the public recipient derived from `CODEX_AUTH_AGE_IDENTITY` before upload;
    plaintext never enters workflow inputs, run metadata, logs, or artifacts.
  - Every artifact in the chain is verified against GitHub Actions API
    provenance (same repository, non-fork `head_repository_id`, default branch,
    trusted event, exact caller release workflow path, matching archive
    SHA-256 digest, matching active `age_recipient_sha256`).
  - Before invoking `codex exec`, a `begun` checkpoint artifact for `generation
    + 1` is uploaded and confirmed; after exit, the refreshed `auth.json` is
    validated, encrypted, uploaded, and confirmed as `settled` for the same
    generation.
  - An unsettled `begun` checkpoint at or after the latest verified `reseed`
    generation halts restoration fail-closed until an explicit `reseed`
    establishes a new recovery boundary.
  - A Codex judgment or summary is eligible for consumption only when post-run
    `settled` persistence is confirmed.
  - When Codex is configured behind Claude, runs where Claude judges refresh
    Codex auth once the latest verified state reaches `codex-keepalive-days`,
    resetting both refresh-token and artifact-retention lifetimes without
    blocking Claude's release handoff.
  - Claude-only configurations neither require nor evaluate `CodexAuthStream`.
- **Identifier:** `(repository, workflow_path, generation)`.
- **Lifecycle:** Initialized by `operation: seed` (`generation = 1`), advanced
  on each Codex judgment or keepalive (`begun` → `settled`, `generation + 1`),
  and reset after expiry, revocation, or unsettled crash by `operation: reseed`
  (`reseed: true`, `generation = max + 1`).

### Domain events emitted

None. This context communicates synchronously with its calling workflow through
GitHub Actions `workflow_call` outputs and immutable run artifacts.

### Domain events consumed

None. Runs enter solely through `on: workflow_call` invoked by a consuming
repository's workflow.

## Ubiquitous language

- **Captured commit:** The exact triggering commit (`github.sha`) recorded once
  at run entry and used across baseline comparison, evidence export, judging,
  notes assembly, and handoff.
- **Completed baseline:** The newest non-draft, non-prerelease GitHub Release
  whose tag matches `<tag-prefix>X.Y.Z` and resolves to a commit in repository
  history. Failed candidates and unpublished tags are never baselines.
- **Trusted default-branch trigger:** One of the closed GitHub Actions events
  `schedule`, `push`, or `workflow_dispatch` executing with `github.ref` equal
  to `refs/heads/<default_branch>`.
- **Judgment report:** The schema-validated JSON output of a judged run
  carrying `classification`, `rationale`, `contract_changes`, `release_notes`,
  and `assessment_complete`.
- **Summary report:** The schema-validated JSON output of a non-judged run
  (`first-release` or `stated`) carrying `release_notes` and `summary_complete`.
- **Provider slot:** One ordered execution position (`provider_1`, optional
  `provider_2`) in the caller's configured failover sequence.
- **Codex auth stream:** The single serialized chain of immutable `age`-encrypted
  `seeded`, `begun`, and `settled` GitHub Actions artifacts holding a consuming
  repository's refreshed Codex `auth.json`.
- **Auth keepalive:** A bounded, serialized Codex auth refresh executed on a
  Claude-judged run when the saved Codex login exceeds `codex-keepalive-days`.
- **Release handoff:** The workflow outputs (`released`, `version`, `tag`,
  `commit`, `dry-run`, `decision-mode`, `classification`, `provider`,
  `baseline-version`, `baseline-commit`, `notes-artifact`,
  `notes-truncated-for-github-release`) and the immutable notes artifact passed
  to downstream caller jobs in the same run.

## Ownership boundary

- **Owns:**
  - Trusted default-branch admission rules and fail-closed refusal.
  - Triggering-commit capture, completed-release baseline resolution, and
    zero-commit short-circuiting.
  - Immutable read-only evidence bundling, prompt-injection framing, and
    read-only provider tool confinement.
  - Structural validation of judgment and summary JSON reports
    (`general/principle/intelligence-boundaries`).
  - Ordered provider failover across Claude and Codex and visible sanitized
    per-attempt diagnostics.
  - Codex saved-login encryption, provenance verification, begin/settle
    checkpointing, seed/reseed intake, and cold-fallback keepalive.
  - Deterministic SemVer calculation (including `< 1.0.0` rules and
    monotonicity/anti-duplicate checks).
  - Deterministic complete commit-list release-notes assembly, exact-secret
    redaction, and unbounded artifact handoff.
- **Does not own:**
  - When a consuming repository starts a release run (within trusted
    default-branch triggers), prior CI checks, or PR admission (consuming
    project).
  - Run serialization `concurrency` group configuration (consuming project).
  - Repository-side environment deployment branch policy, branch protection, or
    optional custom deployment protection rule restricting environment access to
    the release workflow (consuming project).
  - Manifest version declaration/mutation, build, packaging, installer proof,
    publication, dry-run suppression, or recording a completed release
    (consuming project).
  - `InstruktAI/workflows`'s own manual deploy-key `release.yml` (repository
    self-release plumbing).
- **Published contracts:**
  - Reusable workflow interface: `.github/workflows/judged-release.yml`
    (`on: workflow_call` inputs, secrets, outputs, and `notes-artifact` file
    layout defined in `project/workflows/design/architecture/judged-release`).
- **Allowed dependencies:**
  - GitHub Actions runtime, REST API (Releases, Actions Runs, Actions
    Artifacts), and GitHub-hosted Ubuntu VM runners.
  - Subscription-authenticated AI providers (`anthropics/claude-code-action`
    and standalone `codex` CLI) and `age` CLI (`FiloSottile/age`).
- **Implementation roots:**
  - `.github/workflows/judged-release.yml`
  - `scripts/judged-release/`
  - `.github/workflows/self-test-judged-release.yml`
  - `test/judged-release/`

## Event subjects and origins

This context emits no platform events.

## Use cases

- [project/workflows/spec/feature/release/judged-release](../feature/release/judged-release.md) — Shared default-branch release workflow with read-only AI judgment, ordered Claude/Codex failover, workflow-owned Codex login lifecycle, deterministic SemVer stepping, and same-run handoff.

## Governing designs and decisions

- [project/workflows/design/architecture/judged-release](../../design/architecture/judged-release.md) — Workflow job graph, fail-closed admission guard, read-only evidence and provider confinement, Codex encrypted-artifact state machine and cold-fallback keepalive, notes transport, and PR self-test isolation.

## Context map position

- **Consuming project release workflows** — `open-host-service` /
  `published-language`: `workflows/release` publishes one stable `workflow_call`
  contract consumed at a released tag (`@v1`); consuming projects remain
  independent owners of their CI checks, serialization, credentials governance,
  build, and publication.
- Note: `InstruktAI/workflows` has no multi-context `spec/domain/context-map`
  snippet; `release` is the first bounded context modeled in this repository.

## Allowed values

- `operation`: `release`, `dry-run`, `seed`, `reseed`.
- `providers`: non-empty deduplicated comma-separated ordered list over
  `{claude, codex}` (default `claude,codex`).
- `classification`: `none`, `patch`, `minor`, `major`.
- `decision-mode`: `judged`, `first-release`, `stated`, `no-change`,
  `no-release`, `seed`, `reseed`.
- `auth_phase` (Codex auth stream): `seeded`, `begun`, `settled`.
- `trusted_events`: `schedule`, `push`, `workflow_dispatch`.

## Known caveats

- Standard GitHub Actions environments enforce branch/tag deployment policies
  natively, not workflow-filename restrictions; workflow-exclusive access to
  `codex-environment` across workflows committed to the default branch relies on
  default-branch protection and review in the consuming repository unless the
  consumer additionally attaches a custom deployment protection rule GitHub App.
- Release classification is an AI assessment of the captured interval; no
  automated static analyzer independently verifies public API compatibility.
- Codex subscription-auth refresh tokens have no vendor-guaranteed indefinite
  inactivity lifetime; cold-fallback keepalive depends on periodic runs
  executing within the refresh-token window and requires explicit `reseed` if a
  repository remains completely idle past token expiry or revocation.
