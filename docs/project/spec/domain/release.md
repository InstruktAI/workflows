---
description: Canonical domain specification for the workflows release bounded context — trusted default-branch admission, read-only AI change judgment, provider failover, deterministic SemVer stepping, Codex saved-login stream, and same-run handoff.
delivered_by:
  - intelligence-operated-release
---

# Release — Spec

## What it is

The `release` bounded context owns reusable, intelligence-operated release
decisioning for consuming projects: admitting trusted default-branch runs,
evaluating actual changes with read-only AI judges across ordered failover
providers, maintaining a consuming project's serialized Codex saved-login
stream, calculating the next version, and handing the decision and release
notes to the consuming project within the same run. Consuming projects retain
trigger scheduling, prior CI verification, run serialization, environment and
secret governance, build, publication, and completed-release recording under
`sdlc/policy/ci-pipeline-conventions`.

## Canonical fields

### Aggregates

#### ReleaseRun

- **Root entity:** `ReleaseRun` — one release, dry-run, or Codex login-seeding
  invocation for a consuming project.
- **Contained entities and value objects:** `AdmissionVerdict` (trusted trigger
  and default-branch match plus captured commit), `BaselineSnapshot` (latest
  completed release and all recorded versions), `EvidenceBundle` (immutable
  read-only export of the captured commit, changed baseline files, commit log,
  bounded diffs, prompt, and schema), `ProviderAttempt` (ordered slot,
  provider, outcome, failure category, sanitized reason, and optional validated
  report), `VersionDecision` (resolution mode, classification, decided version,
  prefixed tag), and `ReleaseHandoff` (unbounded release notes, bounded release
  body, and dry-run signal).
- **Invariants:**
  - Every invocation passes `AdmissionVerdict` fail-closed before accessing
    protected environments, saved credentials, or AI providers.
  - The captured commit is fixed at run start and never advances to newer
    default-branch commits.
  - Behavioral rules for zero-commit short-circuiting, valid complete judgments,
    terminal `none` classification, SemVer stepping (including `< 1.0.0` and
    `1.0.0` promotion), non-judged first-release/stated-version summary
    degradation, and credential non-disclosure follow
    `project/workflows/spec/feature/release/judged-release`.
  - Input precedence across stated version, first-release declared version, and
    existing baselines is total and deterministic, as defined in
    `project/workflows/design/architecture/judged-release`.
- **Identifier:** `(repository, run_id, run_attempt)`.
- **Lifecycle:** Created at invocation entry, admitted by `AdmissionVerdict`,
  routed either to login seeding or to capture → ordered provider attempts →
  decision/handoff (plus optional Codex login keepalive), and finalized with
  immutable handoff outputs.

#### CodexAuthStream

- **Root entity:** `CodexAuthStream` — the single serialized, encrypted Codex
  subscription-login stream maintained for one consuming project's release
  workflow.
- **Contained entities and value objects:** `AuthRecord` (lifecycle phase,
  monotonic generation, verified producer provenance, predecessor link,
  pre-execution checkpoint reference, refresh timestamp, and reseed marker) and
  `EncryptedLogin` (authenticated ciphertext of the saved login bound to the
  active protection key).
- **Invariants:**
  - Persisted login material is authenticated-encrypted before storage;
    plaintext never enters workflow inputs, run metadata, logs, or public
    outputs.
  - Every stored record passes producer provenance and integrity verification
    against the consuming project's default-branch release workflow and active
    protection key before restoration; expired records are never downloaded.
  - Every execution records a durable pre-execution checkpoint before invoking
    Codex and settles any valid post-run login after exit; any unsettled
    pre-execution checkpoint at or after the latest verified reseed boundary
    halts restoration fail-closed until an explicit reseed establishes a new
    recovery boundary.
  - Durable settlement of post-run login state and stream freshness are
    distinct: unconditional post-run settlement closes the checkpoint chain and
    preserves any rotated credential regardless of Codex execution outcome,
    while stream freshness advances only on seeding, reseeding, or a confirmed
    successful Codex execution (failed or timed-out executions carry forward
    the predecessor's freshness timestamp).
  - A Codex report is eligible for release or summary consumption only after
    post-run settlement is confirmed.
  - Initial seeding refuses to overwrite a live, provenance-verified stream;
    explicit reseeding succeeds over live, expired-only, or empty history and
    advances the generation monotonically.
  - When Codex is configured behind Claude, `CodexAuthStream`'s owner evaluates
    stream freshness on runs where Claude judged and Codex did not run,
    refreshing the login once it reaches the internal keepalive threshold and
    surfacing any failed or unsettled refresh visibly without blocking Claude's
    release handoff.
  - Claude-only configurations neither require nor evaluate `CodexAuthStream`.
- **Identifier:** `(repository, workflow_path)`.
- **Lifecycle:** Initialized by seeding, advanced monotonically on each Codex
  judgment or keepalive (pre-execution checkpoint → settled), and reset after
  expiry, revocation, or an unsettled failure by explicit reseeding.

### Domain events emitted

None. This context communicates synchronously with its calling workflow through
the `workflow_call` interface specified in
`project/workflows/design/architecture/judged-release`.

### Domain events consumed

None. Runs enter solely through caller invocation of the shared release
workflow.

## Ubiquitous language

- **Captured commit:** The exact triggering commit fixed at run start and used
  throughout comparison, evidence export, judging, notes assembly, and handoff.
- **Completed baseline:** The newest completed (non-draft, non-prerelease)
  release recorded by the consuming project whose tag resolves to a commit in
  repository history.
- **Trusted default-branch trigger:** A non-external repository trigger
  executing directly on the consuming repository's default branch, admitted
  by the allowlist owned by `scripts/judged-release/guard.sh`.
- **Judgment report:** The schema-validated structured decision returned on a
  judged run (`project/workflows/design/architecture/judged-release`).
- **Summary report:** The schema-validated optional summary returned on a
  non-judged run (`project/workflows/design/architecture/judged-release`).
- **Provider slot:** One ordered execution position in the caller's configured
  failover sequence.
- **Codex auth stream:** The single serialized, encrypted chain of seeded,
  pre-execution checkpoint, and settled login states owned by this context for
  one consuming release workflow.
- **Auth keepalive:** A serialized Codex login refresh owned by
  `CodexAuthStream` that keeps cold fallback usable across Claude-judged runs.
- **Release handoff:** The typed workflow outputs and immutable notes bundle
  delivered to downstream caller jobs in the same run
  (`project/workflows/design/architecture/judged-release`).

## Ownership boundary

- **Owns:**
  - Trusted default-branch admission rules and fail-closed refusal.
  - Triggering-commit capture, completed-release baseline resolution, total
    version-input precedence, and zero-commit short-circuiting.
  - Immutable read-only evidence bundling, prompt-injection framing, and
    read-only provider tool confinement.
  - Structural validation of judgment and summary reports
    (`general/principle/intelligence-boundaries`).
  - Ordered provider failover across Claude and Codex and visible sanitized
    per-attempt diagnostics.
  - `CodexAuthStream` encryption, provenance verification, pre-execution
    checkpointing and settlement, seed/reseed intake, and cold-fallback
    keepalive.
  - Deterministic SemVer calculation, monotonicity/anti-duplicate checks,
    complete commit-list release-notes assembly, exact-secret non-disclosure,
    and unbounded handoff transport.
- **Does not own:**
  - Consuming-project trigger selection (within trusted default-branch
    triggers), prior CI checks, or PR admission (consuming project).
  - Run serialization (`concurrency`) configuration (consuming project).
  - Consuming-repository environment deployment branch policies, default-branch
    review governance, optional custom deployment protection rules, and passing
    only the named secrets required for the configured providers (consuming
    project).
  - Manifest version declaration/mutation, build, packaging, installer proof,
    publication, dry-run suppression, and completed-release recording
    (consuming project).
  - `InstruktAI/workflows`'s own manual deploy-key self-release workflow.
- **Published contracts:**
  - Reusable workflow contract defined in
    `project/workflows/design/architecture/judged-release`.
- **Allowed dependencies:**
  - No sibling bounded contexts inside `InstruktAI/workflows`.
  - Inbound read-only dependency on each consuming project's completed-release
    record (published releases and Git tags).
- **Implementation roots:**
  - `.github/workflows/judged-release.yml`
  - `scripts/judged-release/`

## Event subjects and origins

This context emits no platform events.

## Use cases

- [project/workflows/spec/feature/release/judged-release](../feature/release/judged-release.md) — Shared default-branch release workflow with read-only AI judgment, ordered Claude/Codex failover, workflow-owned Codex login lifecycle, deterministic SemVer stepping, and same-run handoff.

## Governing designs and decisions

- [project/workflows/design/architecture/judged-release](../../design/architecture/judged-release.md) — Workflow job graph, wire contracts, fail-closed admission guard, read-only native-CLI provider confinement, pinned binary caching, Codex encrypted-artifact state machine and keepalive, and unbounded notes transport.
- [project/workflows/policy/reliability-checklist](../../policy/reliability-checklist.md) — Event-path compatibility verification across every trigger able to invoke the workflow (`schedule`, `push`, `workflow_dispatch`).

## Context map position

- **Consuming project release workflows (outbound handoff)** —
  `open-host-service` / `published-language`: `workflows/release` publishes one
  stable reusable-workflow contract consumed at a released tag; consuming
  projects compose their own checks, serialization, build, and publication
  around it.
- **Consuming project completed-release record (inbound read)** — `conformist`:
  `workflows/release` reads each consuming project's published completed
  releases and Git tags as its authoritative baseline and used-version record
  without owning publication or recovery.
- `InstruktAI/workflows` carries no `project/workflows/spec/domain/context-map`
  snippet while `release` is its sole modeled bounded context.

## Allowed values

Workflow input and output declarations live in
`.github/workflows/judged-release.yml`. Admission allowlists live in
`scripts/judged-release/guard.sh`, and closed state types live in
`scripts/judged-release/judge_logic.py`. Classification and provider semantics
are owned by
`project/workflows/spec/feature/release/judged-release`.

## Known caveats

- Standard GitHub Actions environments enforce branch/tag deployment policies
  natively, not workflow-filename restrictions; workflow-exclusive access to
  the Codex protection environment across workflows committed to the default
  branch relies on default-branch protection and review governance in the
  consuming repository unless the consumer additionally attaches a custom
  deployment protection rule GitHub App.
- If a GitHub Actions environment protection rule rejects the Codex keepalive
  job before job steps execute, that rejection occurs outside step-level
  error handling; keepalive runs only on default-branch runs where Claude
  judged and the consumer's Codex environment admits the default branch.
- Codex subscription-auth refresh tokens have no vendor-guaranteed indefinite
  inactivity lifetime; cold-fallback keepalive executes only on Claude-judged
  runs and requires explicit reseeding if a repository remains idle past token
  or artifact expiry.
- Model classification limits are governed by
  `project/workflows/spec/feature/release/judged-release`.
