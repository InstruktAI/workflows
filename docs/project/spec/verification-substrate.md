---
description: Live verification substrate for InstruktAI/workflows reusable GitHub Actions workflows, declaring archetypes, real observable surfaces, execution hosts, isolated private sandbox consumer, credential references, and blind spots.
delivered_by:
  - hosted-workflow-verification-bootstrap
---

# Verification Substrate — Spec

## What it is

Project fill for the `project/<project>/spec/verification-substrate` extension
point declared by `sdlc/procedure/lifecycle/work/verify` and governed by
`sdlc/policy/live-verification`. Declares the native, Docker-free hosted
verification substrate used to verify `InstruktAI/workflows` reusable workflows
and helper scripts against real GitHub Actions runners and an authorized private
sandbox consumer repository.

## Canonical fields

### System archetype and real observable surfaces

- **Archetype:** Reusable GitHub Actions workflows and narrow stdlib-only
  Python/Bash workflow helpers (Docker-free native CI and script pipeline; no
  web app, database, mobile simulator, or container verification stack).
- **Observable surfaces and cheapest honest oracles:**
  - **Static workflow, pinning, script, and documentation contracts**
    (`.github/workflows/*.yml`, `scripts/`, `docs/project/`): `actionlint.yml`,
    `scripts/check-pins.py`, `shellcheck`, `instrukt docs validate`, and
    `instrukt docs render --check`.
  - **Fixture-driven pull-request reusable workflows** (`ci-rust.yml`,
    `ci-python.yml`, `ci-node.yml`, `deps-audit.yml`, `bench.yml`,
    `company-skill.yml`, `company-skill-check.yml`, `dep-pr-review.yml`):
    in-repository `self-test*.yml` workflows executing on hosted `ubuntu-latest`
    runners.
  - **Trusted default-branch reusable workflows and consumer-state surfaces**
    (`judged-release.yml` and other reusable workflows that reject
    `pull_request` triggers, provision pinned Linux binaries, or depend on
    consumer GitHub Releases, tags, workflow artifacts, and authenticated
    subscription-CLI execution): exact-candidate GitHub-hosted `ubuntu-latest`
    verification executing against authorized private sandbox consumer
    `InstruktAI/remote-sandbox` pinned to the exact candidate commit SHA.

### Execution host and portability

- **`execution_host: ci`** (`ubuntu-latest` GitHub-hosted runners, parameterized
  by runner label for portability to self-hosted Linux runners without
  Docker-in-Docker) for hosted `workflow_call` DAG resolution, native Linux tool
  checksum verification and ELF execution, GitHub Actions cache and artifact
  transfer, event/sender admission behavior, and live `CLAUDE_CODE_OAUTH_TOKEN`
  CLI execution.
- **`execution_host: local`** for static checks (`shellcheck`,
  `scripts/check-pins.py`, `instrukt docs validate`, `instrukt docs render --check`)
  and deterministic pure-data helper verification. Local shims or stubs never
  substitute for required hosted `ci` observations.

### Isolation primitive, concurrency cap, and teardown

- **Runner isolation:** Ephemeral GitHub Actions `ubuntu-latest` VM per job
  with clean filesystem, job-scoped temporary directories, and no persistent
  host state between runs.
- **Sandbox consumer isolation:** Authorized private repository
  `InstruktAI/remote-sandbox` hosts disposable verification refs, tags, and
  GitHub Releases created per run with run-scoped identifiers so verification
  never mutates production consumer repositories or `InstruktAI/workflows`
  releases/tags.
- **Concurrency cap:** `max_parallel: 1` per sandbox consumer repository,
  enforced via a single non-cancelling concurrency group matching consuming
  projects' serialized release baseline contract.
- **Deterministic teardown:** Every sandbox verification run removes its
  disposable tags, releases, and temporary refs unconditionally (`if: always()`)
  in `InstruktAI/remote-sandbox`, leaving zero orphaned tags, releases, or
  branches.

### Verification entrypoints and evidence boundary

- **First-time bootstrap admission (before the verification workflow lands on
  canonical `main`):** Executed on the bootstrap branch via branch `push` or
  `pull_request`, running the checked-in self-contained baseline smoke against
  the exact candidate commit SHA (`sdlc/procedure/verification-bootstrap`).
- **Post-bootstrap candidate verification (once on canonical `main`):** Trusted
  default-branch `workflow_dispatch` accepting explicit `candidate_ref`,
  `candidate_sha`, and read-only Layer 3 handoff inputs, exercising the exact
  `candidate_sha` as the verified subject (`sdlc/procedure/lifecycle/work/verify`).
- **Setup -> code-blind Driver -> Checker separation and public/private
  publication boundary (`sdlc/policy/live-verification`):**
  - `InstruktAI/workflows` is a **public** repository; raw CI verification logs,
    diagnostic bundles, and unredacted execution artifacts never upload to
    public `InstruktAI/workflows` workflow artifacts.
  - Authorized private repository `InstruktAI/remote-sandbox` serves as both the
    isolated sandbox consumer and the private raw-evidence store (private GitHub
    Actions workflow artifacts with bounded retention TTL) for independent
    Checker inspection.
  - Only sanitized, credential-free verdicts and findings enter todo
    `verification-findings` or public repository surfaces.

### Verification container image and seed stack

- **Container stack:** Not warranted. This repository's reusable workflows run
  natively on `ubuntu-latest` runners with standard preinstalled tools (`git`,
  `gh`, `jq`, `python3`) and checksum-pinned binaries; no
  `verification/Dockerfile.verify`, Compose stack, or browser driver is used.
- **Deterministic seeding:** Owned by the hosted verification harness's
  Setup stage inside `InstruktAI/remote-sandbox` (creating disposable commits,
  tags, and GitHub Releases scoped to the run before invoking the candidate
  workflow).

### Organization sandbox credential-pool references

Secret names only; values never enter documentation, logs, or artifacts.

- **`CLAUDE_CODE_OAUTH_TOKEN`:** Existing `InstruktAI` organization Actions
  secret (visible to all organization repositories, inherited by both
  `InstruktAI/workflows` and `InstruktAI/remote-sandbox`). Used solely for
  stateless Claude subscription CLI execution; no paid API keys, no protected
  Codex environments, and no rotating OAuth artifact chains are used.
- **`GITHUB_TOKEN`:** Ephemeral per-job GitHub Actions token scoped to minimum
  permissions (`contents: read` inside verified read-only workflow jobs;
  `contents: write` strictly in `InstruktAI/remote-sandbox` Setup/Teardown steps
  for disposable sandbox tags and releases).

### Explicitly declared blind spots

- **`deploy-cloudflare.yml` live Cloudflare account deployment:** No dedicated
  organization Cloudflare sandbox account is provisioned in the credential pool;
  verified via static workflow linting, action-pinning checks, and `actionlint`
  unless a dedicated sandbox Cloudflare credential is added.
- **`release.yml` live tag push on `InstruktAI/workflows`:** Protected by the
  repository's production `release` environment deploy key and tag ruleset; live
  verification never pushes production `v*` tags on `InstruktAI/workflows`.

## Known caveats

- Transient subscription quota exhaustion on `CLAUDE_CODE_OAUTH_TOKEN` is an
  external availability block, not a declared blind spot: live verification
  returns `Verdict: BLOCKED` until quota resets rather than waiving live Claude
  observations.
- `InstruktAI/remote-sandbox` is shared across serialized hosted verification
  runs (`max_parallel: 1`); a crashed or forcibly cancelled run before teardown
  requires cleaning its disposable verification tags/releases before subsequent
  baseline assertions.

## See Also

- [project/workflows/policy/reliability-checklist](../policy/reliability-checklist.md)
- sdlc/policy/live-verification
- sdlc/procedure/verification-bootstrap
- sdlc/procedure/lifecycle/work/verify
