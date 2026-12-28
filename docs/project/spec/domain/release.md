---
description: Canonical domain specification for the workflows release bounded context — trusted default-branch admission, mandatory explicit version/summary pairing, read-only Claude change judgment and mandatory summarization, deterministic SemVer stepping, and same-run handoff.
---

# Release — Spec

## What it is

The `release` bounded context owns reusable, intelligence-operated release
decisioning for consuming projects: admitting trusted default-branch runs and
paired explicit-release requests fail-closed, evaluating actual changes and
writing mandatory user-facing summaries via Claude on subscription auth,
calculating the next semantic version deterministically, and handing the
decision, captured commit, and complete release notes to the consuming project
within the same run. Consuming projects retain trigger scheduling, prior CI
verification, run serialization, passing the Claude subscription token, build,
publication, and completed-release recording under
`sdlc/policy/ci-pipeline-conventions`.

## Canonical fields

### Aggregates

#### ReleaseRun

- **Root entity:** `ReleaseRun` — one automatic judged release, automatic first
  release, explicit version-and-summary release, or dry-run invocation for a
  consuming project.
- **Contained entities and value objects:** `AdmissionVerdict` (trusted trigger,
  default-branch match, captured commit, and explicit `version`/`summary` pair
  validation), `BaselineSnapshot` (latest completed release and all recorded
  versions), `EvidenceBundle` (immutable read-only gitless export of the
  captured commit, changed baseline files, commit log, bounded diffs, prompt,
  and schema), `JudgeAttempt` (Claude execution outcome, failure category,
  sanitized reason, and optional validated report), `VersionDecision`
  (resolution mode, classification, decided version, prefixed tag), and
  `ReleaseHandoff` (unbounded full release notes, bounded release body, and
  dry-run signal).
- **Invariants:**
  - Every invocation passes `AdmissionVerdict` fail-closed before repository
    checkout, credential access, or Claude invocation, rejecting untrusted
    triggers, non-default refs, malformed inputs, or an unpaired explicit
    `version` or `summary` immediately with a visible error naming the rejected
    or missing input.
  - The captured commit is fixed at run start and never advances to newer
    default-branch commits.
  - Behavioral rules for zero-commit short-circuiting, valid complete Claude
    judgments, terminal `none` classification, SemVer stepping (including
    `< 1.0.0` and `1.0.0` promotion), mandatory user-facing summaries on every
    handed-over release (zero summary-less degradation on automatic or explicit
    paths), explicit `version` + `summary` Claude bypass, and credential
    non-disclosure follow `project/workflows/spec/feature/release/judged-release`.
  - Input precedence across paired explicit `version`/`summary`, first-release
    declared version, and existing baselines is total and deterministic, as
    defined in `project/workflows/design/architecture/judged-release`.
- **Identifier:** `(repository, run_id, run_attempt)`.
- **Lifecycle:** Created at invocation entry, admitted by `AdmissionVerdict`,
  captured at the triggering commit, optionally judged or summarized by Claude
  on automatic runs (bypassed on `no-change` and paired explicit-version runs),
  and finalized with immutable handoff outputs.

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
  executing directly on the consuming repository's default branch, admitted by
  the allowlist owned by `scripts/judged-release/guard.sh`.
- **Stated version and summary pair:** A caller-supplied explicit stable
  semantic version paired with a non-blank user-facing summary that bypasses
  Claude and hands over a complete release in the same run.
- **Judgment report:** The schema-validated structured decision and mandatory
  releasing summary returned by Claude on an automatic judged run
  (`project/workflows/design/architecture/judged-release`).
- **Summary report:** The schema-validated mandatory user-facing summary
  returned by Claude on an automatic first release
  (`project/workflows/design/architecture/judged-release`).
- **Release handoff:** The typed workflow outputs and immutable notes bundle
  delivered to downstream caller jobs in the same run
  (`project/workflows/design/architecture/judged-release`).

## Ownership boundary

- **Owns:**
  - Trusted default-branch admission, input allowlists, and fail-fast mandatory
    `version`/`summary` pair enforcement.
  - Triggering-commit capture, completed-release baseline resolution, total
    version-input precedence, and zero-commit short-circuiting.
  - Immutable read-only evidence bundling, prompt-injection framing, and
    read-only Claude repository-tool confinement on subscription auth.
  - Structural validation of judgment and summary reports
    (`general/principle/intelligence-boundaries`) and visible sanitized failure
    reporting without credential disclosure.
  - Deterministic SemVer calculation, monotonicity/anti-duplicate checks,
    mandatory-summary complete commit-list release-notes assembly, exact-secret
    non-disclosure, and unbounded/bounded handoff transport.
- **Does not own:**
  - Consuming-project trigger selection (within trusted default-branch
    triggers), prior CI checks, or PR admission (consuming project).
  - Run serialization (`concurrency`) configuration and passing the named
    Claude subscription token secret (consuming project).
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

- [project/workflows/spec/feature/release/judged-release](../feature/release/judged-release.md) — Shared default-branch release workflow with read-only Claude judgment, mandatory user-facing summaries, explicit version-and-summary dispatch, deterministic SemVer stepping, and same-run handoff.

## Governing designs and decisions

- [project/workflows/design/architecture/judged-release](../../design/architecture/judged-release.md) — 4-job Claude-only workflow topology, fail-fast admission and version/summary pairing, read-only native-CLI confinement, pinned binary caching, mandatory-summary failure handling, and unbounded/bounded notes handoff.
- [project/workflows/policy/reliability-checklist](../../policy/reliability-checklist.md) — Event-path and event-sender compatibility verification across every trigger and sender identity able to invoke the workflow.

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
<!-- planned-change:publish-domain-skills -->
- `InstruktAI/workflows` carries no `project/workflows/spec/domain/context-map`
  snippet while `release` is its sole modeled bounded context.
<!-- change:publish-domain-skills -->
- `InstruktAI/workflows` carries no `project/workflows/spec/domain/context-map`
  snippet: `release` and `project/workflows/spec/domain/publication` exchange
  nothing.
<!-- /planned-change:publish-domain-skills -->

## Allowed values

Closed input, output, and mode enumerations are owned by the executable
declarations named in `project/workflows/design/architecture/judged-release`;
classification values and sole provider (Claude on subscription auth) are owned
by `project/workflows/spec/feature/release/judged-release`.

## Known caveats

- Claude CI quota exhaustion or service unavailability fails automatic runs
  cleanly without handing over a version or a summary-less release; a
  maintainer or local AI can dispatch a complete release via the paired
  explicit `version` and `summary` path without invoking Claude.
- Model classification limits are governed by
  `project/workflows/spec/feature/release/judged-release`.
