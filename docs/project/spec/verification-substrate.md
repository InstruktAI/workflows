---
description: Live verification substrate for InstruktAI/workflows reusable GitHub Actions workflows, declaring archetypes, real observable surfaces, execution hosts, isolated private sandbox consumer, exact seed/invoke/teardown entrypoints, credential references, and blind spots.
---

# Verification Substrate — Spec

## What it is

Project fill for the `project/<project>/spec/verification-substrate` extension
point declared by `sdlc/procedure/lifecycle/work/verify` and governed by
`sdlc/policy/live-verification`. Declares the native, Docker-free hosted
verification substrate used to verify `InstruktAI/workflows` reusable workflows
and helper scripts against real GitHub Actions runners and the authorized
private sandbox consumer repository `InstruktAI/remote-sandbox`.

## Canonical fields

### System archetype and real observable surfaces

- **Archetype:** Reusable GitHub Actions workflows and narrow stdlib-only
  Python/Bash workflow helpers (Docker-free native CI and script pipeline; no
  web app, database, mobile simulator, or container verification stack).
- **Observable surfaces and cheapest honest oracles:**
  - **Static workflow, action-pinning, script, and documentation contracts**
    (`.github/workflows/*.yml`, `scripts/`, `docs/project/`): `actionlint.yml`
    (`actionlint` with embedded `shellcheck` plus `scripts/check-pins.py`),
    `shellcheck`, `instrukt docs validate`, and `instrukt docs render --check`.
  - **In-repository `self-test*.yml` workflows on `ubuntu-latest` in
    `InstruktAI/workflows`:**
    - `self-test.yml` exercising reusable `deps-audit.yml`;
    - `self-test-bench.yml` exercising reusable `bench.yml`;
    - `self-test-dep-pr-review.yml` exercising reusable `dep-pr-review.yml`;
    - `self-test-company-skill.yml` exercising `scripts/company-skill/` static
      type-checking, linting, and renderer tests.
  - **Reusable consumer workflows without in-repository `workflow_call`
    self-tests** — specifically trusted default-branch workflows such as
    `judged-release.yml` (which reject `pull_request` triggers, install
    checksum-pinned Linux binaries, and depend on consumer GitHub Releases,
    tags, workflow artifacts, and live `CLAUDE_CODE_OAUTH_TOKEN` execution) as
    well as `ci-rust.yml`, `ci-python.yml`, `ci-node.yml`, `company-skill.yml`,
    and `company-skill-check.yml` when modified with live behavioral risk:
    exact-candidate GitHub-hosted `ubuntu-latest` execution inside authorized
    private sandbox consumer `InstruktAI/remote-sandbox` calling
    `InstruktAI/workflows/.github/workflows/<workflow-file>@<candidate-sha>`.

### Execution host and portability

- **`execution_host: ci`** (GitHub-hosted `ubuntu-latest` runners inside
  `InstruktAI/remote-sandbox`) for hosted `workflow_call` DAG resolution,
  native Linux tool checksum verification and ELF execution, GitHub Actions
  cache and artifact transfer, event/sender admission behavior, consumer GitHub
  Release/tag mutations, and live `CLAUDE_CODE_OAUTH_TOKEN` CLI execution.
  Under GitHub Actions reusable-workflow semantics, a `workflow_call` caller
  job cannot set `runs-on`; each called reusable workflow owns its own jobs'
  `runs-on` declarations (`ubuntu-latest` in this repository's workflows).
  `--runner-label` (default `ubuntu-latest`) selects the Linux runner label
  strictly for the generated caller workflow's own `evidence` job and never
  overrides target workflow job runners. Moving target workflow jobs onto
  self-hosted Linux runners requires the called reusable workflow itself to
  declare or parameterize its jobs' `runs-on`.
- **`execution_host: local`** for static checks (`shellcheck`,
  `scripts/check-pins.py`, `instrukt docs validate`,
  `instrukt docs render --check`) and deterministic pure-data helper checks.
  Local shims or stubs never substitute for required hosted `ci` observations.

### Isolation primitive, concurrency cap, and executable entrypoints

All hosted sandbox orchestration scripts live under `verification/` in
`InstruktAI/workflows` and execute from the verifier's checkout using the
host's authenticated `gh`/`git` session against private
`InstruktAI/remote-sandbox`. The generated thin caller workflow
`.github/workflows/verify-hosted.yml` executes inside
`InstruktAI/remote-sandbox`, calling the candidate reusable workflow (whose
jobs declare `runs-on: ubuntu-latest`) and running its own `evidence` job on
`--runner-label` (default `ubuntu-latest`), keeping every GitHub Actions
`GITHUB_TOKEN` strictly repository-scoped with zero cross-repository PATs.

- **Runner isolation:** Ephemeral GitHub Actions `ubuntu-latest` VM per job
  inside `InstruktAI/remote-sandbox` with clean filesystem, job-scoped
  temporary directories, and no persistent runner state between runs.
- **Sandbox consumer isolation:** Authorized private repository
  `InstruktAI/remote-sandbox` (`default_branch: main`) hosts all disposable
  verification commits, branches (`verify/<run-id>`), tags, GitHub Releases,
  and temporary caller workflow definitions so verification never mutates
  production consumer repositories or `InstruktAI/workflows` tags/releases.
- **Concurrency cap:** `max_parallel: 1` on `InstruktAI/remote-sandbox`,
  enforced both by Setup checking that no active `verify-baseline/*` tag exists
  before mutating the sandbox and by `.github/workflows/verify-hosted.yml`
  declaring a single non-cancelling concurrency group
  (`group: hosted-verify-sandbox`, `cancel-in-progress: false`).
<!-- planned-change:hosted-sandbox-fixture-seeding -->
- **Deterministic Setup / Seed entrypoint (in `InstruktAI/workflows`,
  mutating `InstruktAI/remote-sandbox`):**
  ```bash
  verification/seed-sandbox.sh \
    --sandbox-repo InstruktAI/remote-sandbox \
    --candidate-sha <40-char-sha> \
    --workflow <workflow-file> \
    --scenario <scenario> \
    --run-id <run-id> \
    [--runner-label ubuntu-latest]
  ```
  Verifies `<40-char-sha>` is published on `InstruktAI/workflows` (`origin`)
  and no `verify-baseline/*` tag is active in `InstruktAI/remote-sandbox`;
  tags `InstruktAI/remote-sandbox`'s pre-run `main` SHA as
  `verify-baseline/<run-id>`; seeds deterministic scenario commits, baseline
  tags, and GitHub Releases when required by `<scenario>`; and commits
  `.github/workflows/verify-hosted.yml` declaring only the `on:` trigger matching
  `<scenario>` (`workflow_dispatch`, `push`, or `pull_request` so seeding never
  fires an unintended event), pinning verbatim
  `uses: InstruktAI/workflows/.github/workflows/<workflow-file>@<40-char-sha>`,
  and uploading private raw evidence (`actions/upload-artifact`,
  `retention-days: 7`) from `jobs.evidence` (running on `--runner-label`,
  default `ubuntu-latest`; called reusable workflows retain their own job
  `runs-on` declarations) under `if: always()` — committed onto `main` for
  trusted default-branch scenarios or onto disposable branch `verify/<run-id>`
  (plus disposable PR when testing `pull_request`) for fail-closed rejection
  scenarios.
- **Exact hosted invocation and evidence-collection entrypoint (in
  `InstruktAI/workflows`, executing `.github/workflows/verify-hosted.yml` in
  `InstruktAI/remote-sandbox`):**
  ```bash
  verification/run-hosted.sh \
    --sandbox-repo InstruktAI/remote-sandbox \
    --candidate-sha <40-char-sha> \
    --workflow <workflow-file> \
    --scenario <scenario> \
    --run-id <run-id> \
    [--runner-label ubuntu-latest] \
    [--input key=value ...]
  ```
  For `workflow_dispatch` scenarios on `InstruktAI/remote-sandbox`'s default
  branch, invokes:
  ```bash
  gh workflow run verify-hosted.yml \
    -R InstruktAI/remote-sandbox \
    --ref main \
    -f run_id=<run-id> \
    -f candidate_sha=<40-char-sha> \
    -f scenario=<scenario> \
    -f runner_label=<runner-label>
  ```
  (where `runner_label` selects `jobs.evidence.runs-on`, and explicit `--input`
  pairs such as `operation`, `version`, and `summary` forward to the called
  workflow). For `push` and `pull_request` admission scenarios, observes the
  Actions run triggered in `InstruktAI/remote-sandbox` by the seeded ref or PR
  push. Waits for completion, verifies run identity via
  `gh api repos/InstruktAI/remote-sandbox/actions/runs/<actions-run-id>`
  (`.repository.full_name`, `.path`, `.head_branch`, sandbox `.head_sha`,
  `.run_attempt`, `.html_url`, and the run's recorded `InstruktAI/workflows`
  reusable-workflow subject SHA matching `<40-char-sha>`), and downloads
  private raw evidence artifacts into the verifier's managed temporary directory
  via `gh run download <actions-run-id> -R InstruktAI/remote-sandbox -D <temp-dir>`.
<!-- change:hosted-sandbox-fixture-seeding -->
- **Deterministic Setup / Seed entrypoint (in `InstruktAI/workflows`,
  mutating `InstruktAI/remote-sandbox`):**
  ```bash
  verification/seed-sandbox.sh \
    --sandbox-repo InstruktAI/remote-sandbox \
    --candidate-sha <40-char-sha> \
    --workflow <workflow-file> \
    --scenario <scenario> \
    --run-id <run-id> \
    [--runner-label ubuntu-latest] \
    [--input key=value ...] \
    [--seed-dir <dir>]
  ```
  Verifies `<40-char-sha>` is published on `InstruktAI/workflows` (`origin`)
  and no `verify-baseline/*` tag is active in `InstruktAI/remote-sandbox`;
  tags `InstruktAI/remote-sandbox`'s pre-run `main` SHA as
  `verify-baseline/<run-id>`; seeds deterministic scenario commits, baseline
  tags, and GitHub Releases when required by `<scenario>`; and commits
  `.github/workflows/verify-hosted.yml` declaring only the `on:` trigger matching
  `<scenario>` (`workflow_dispatch`, `push`, or `pull_request` so seeding never
  fires an unintended event), pinning verbatim
  `uses: InstruktAI/workflows/.github/workflows/<workflow-file>@<40-char-sha>`,
  and uploading private raw evidence (`actions/upload-artifact`,
  `retention-days: 7`) from `jobs.evidence` (running on `--runner-label`,
  default `ubuntu-latest`; called reusable workflows retain their own job
  `runs-on` declarations) under `if: always()` — committed onto `main` for
  trusted default-branch scenarios or onto disposable branch `verify/<run-id>`
  (plus disposable PR when testing `pull_request`) for fail-closed rejection
  scenarios. When optional `--seed-dir <dir>` is supplied, Setup fails closed
  before mutating `InstruktAI/remote-sandbox` if `<dir>` is missing, not an
  existing directory, is or contains any symbolic link anywhere under `<dir>`,
  or collides with `.git`, `.github/workflows/verify-hosted.yml`, or
  `.github/verify-hosted` (including non-directory `.github` or
  `.github/workflows` paths); otherwise Setup clears existing tracked sandbox
  repository files (excluding `.git`), copies `<dir>` into the sandbox
  checkout, writes `.github/workflows/verify-hosted.yml` and
  `.github/verify-hosted/write-evidence.sh`, stages all changes with
  `git add -A`, commits, and pushes to the scenario target branch. Omitting
  `--seed-dir` preserves baseline/release-only seeding without clearing
  existing sandbox files.
- **Exact hosted invocation and evidence-collection entrypoint (in
  `InstruktAI/workflows`, executing `.github/workflows/verify-hosted.yml` in
  `InstruktAI/remote-sandbox`):**
  ```bash
  verification/run-hosted.sh \
    --sandbox-repo InstruktAI/remote-sandbox \
    --candidate-sha <40-char-sha> \
    --workflow <workflow-file> \
    --scenario <scenario> \
    --run-id <run-id> \
    [--runner-label ubuntu-latest] \
    [--input key=value ...] \
    [--evidence-dir <dir>]
  ```
  For `workflow_dispatch` scenarios on `InstruktAI/remote-sandbox`'s default
  branch, invokes:
  ```bash
  gh workflow run verify-hosted.yml \
    -R InstruktAI/remote-sandbox \
    --ref main \
    -f run_id=<run-id> \
    -f candidate_sha=<40-char-sha> \
    -f scenario=<scenario> \
    -f runner_label=<runner-label>
  ```
  (where `runner_label` selects `jobs.evidence.runs-on`, and explicit `--input`
  pairs such as `operation`, `version`, and `summary` forward to the called
  workflow). For `push` and `pull_request` admission scenarios, observes the
  Actions run triggered in `InstruktAI/remote-sandbox` by the seeded ref or PR
  push. Waits for completion, verifies run identity via
  `gh api repos/InstruktAI/remote-sandbox/actions/runs/<actions-run-id>`
  (`.repository.full_name`, `.path`, `.head_branch`, sandbox `.head_sha`,
  `.run_attempt`, `.html_url`, and the run's recorded `InstruktAI/workflows`
  reusable-workflow subject SHA matching `<40-char-sha>`), and downloads
  private raw evidence artifacts into the verifier's managed temporary directory
  via `gh run download <actions-run-id> -R InstruktAI/remote-sandbox -D <temp-dir>`,
  verifying `.run_id`, `.candidate_sha`, and `.actions_run_id` in the
  downloaded `verify-evidence.json`. For multi-run / two-render idempotence
  verification on `workflow_dispatch` scenarios, `verification/run-hosted.sh`
  supports repeated dispatches with the same `--run-id` before
  `verification/teardown-sandbox.sh` runs: each dispatch re-resolves the target
  branch's current head SHA, snapshots prior run IDs before invoking
  `gh workflow run` so discovery binds solely to the newly created Actions run,
  and keeps each dispatch's private evidence isolated by creating a fresh
  temporary directory when `--evidence-dir` is omitted or failing closed before
  dispatch if an explicit `--evidence-dir` already exists and is non-empty.
<!-- /planned-change:hosted-sandbox-fixture-seeding -->
- **Deterministic Teardown entrypoint (in `InstruktAI/workflows`, restoring
  `InstruktAI/remote-sandbox`):**
  ```bash
  verification/teardown-sandbox.sh \
    --sandbox-repo InstruktAI/remote-sandbox \
    --run-id <run-id>
  ```
  Executed unconditionally after every verification run and callable standalone
  for crash recovery: closes any disposable verification PRs, deletes
  disposable `verify/<run-id>` branches, removes all disposable GitHub Releases
  and Git tags created for `<run-id>`, resets `InstruktAI/remote-sandbox`'s
  `refs/heads/main` to the exact SHA recorded by `verify-baseline/<run-id>`,
  deletes `verify-baseline/<run-id>`, and asserts zero leftover `verify/*`
  branches, `verify-baseline/*` markers, disposable tags/releases, or open
  verification PRs remain.

### Verification invocation modes and evidence boundary

- **Standalone bootstrap or harness-migration verification:** When a standalone
  candidate introduces or replaces the `verification/` harness without mixed
  application changes, the verifier invokes the candidate's checked-in
  `verification/seed-sandbox.sh`, `verification/run-hosted.sh`, and
  `verification/teardown-sandbox.sh` against `InstruktAI/remote-sandbox` pinned
  to exact `<candidate-sha>`, with the independent host Checker auditing
  downloaded private artifacts alongside static `build-reviewer` review
  (`sdlc/procedure/verification-bootstrap`).
- **Standard candidate verification:** The host `verifier` confirms the
  candidate commit includes canonical `main`'s `verification/` tree and invokes
  canonical `main`'s `verification/` entrypoints targeting the pushed exact
  `<candidate-sha>` (`sdlc/procedure/lifecycle/work/verify`).
- **Setup -> code-blind Driver -> Checker separation and public/private
  publication boundary (`sdlc/policy/live-verification`):**
  - `InstruktAI/workflows` is a **public** repository; raw CI verification
    logs, diagnostic bundles, and unredacted execution artifacts never upload
    to public `InstruktAI/workflows` workflow artifacts.
  - Authorized private repository `InstruktAI/remote-sandbox` serves as both
    the isolated sandbox consumer and the private raw-evidence store (private
    GitHub Actions workflow artifacts with bounded 7-day retention TTL) for
    independent host Checker inspection.
  - Only sanitized, credential-free verdicts, run URLs/IDs, and findings enter
    todo `verification-findings` or public repository surfaces.

### Verification container image and seed stack

- **Container stack:** Not warranted. Reusable workflows in this repository run
  natively on `ubuntu-latest` runners with preinstalled `git`, `gh`, `jq`, and
  `python3` plus checksum-pinned binaries; no `verification/Dockerfile.verify`,
  Compose stack, or browser driver is used.
- **Deterministic seeding:** Implemented by `verification/seed-sandbox.sh` in
  `InstruktAI/workflows` operating on `InstruktAI/remote-sandbox` as declared
  above.

### Organization sandbox credential-pool references

Secret names only; values never enter documentation, logs, or artifacts.

- **`CLAUDE_CODE_OAUTH_TOKEN`:** Existing `InstruktAI` organization Actions
  secret (`visibility: all`, inherited directly by `InstruktAI/remote-sandbox`
  and `InstruktAI/workflows`). Used solely for stateless Claude subscription
  CLI execution; no paid API keys, no protected Codex environments, and no
  rotating OAuth artifact chains are used.
- **`GITHUB_TOKEN`:** Ephemeral per-job GitHub Actions token scoped strictly to
  the executing repository (`InstruktAI/remote-sandbox` during sandbox runs:
  `contents: read` inside verified read-only jobs; `contents: write` only for
  sandbox release/tag steps). No cross-repository GitHub PAT is stored in
  Actions secrets.
- **Verifier host `gh`/`git` authentication:** Existing authorized host CLI
  session used by `verification/seed-sandbox.sh`, `verification/run-hosted.sh`,
  and `verification/teardown-sandbox.sh` to seed, dispatch, inspect, download
  private artifacts from, and reset `InstruktAI/remote-sandbox`.

### Explicitly declared blind spots

- **`deploy-cloudflare.yml` live Cloudflare account deployment:** No dedicated
  organization Cloudflare sandbox account is provisioned in the credential
  pool; verified via static workflow linting, action-pinning checks, and
  `actionlint` unless a dedicated sandbox Cloudflare credential is added.
- **`release.yml` live tag push on `InstruktAI/workflows`:** Protected by the
  repository's production `release` environment deploy key and tag ruleset;
  live verification never pushes production `v*` tags on `InstruktAI/workflows`.

## Known caveats

- Transient weekly subscription quota exhaustion on `CLAUDE_CODE_OAUTH_TOKEN`
  is an external availability block, not a declared blind spot: live
  verification returns `Verdict: BLOCKED` until quota resets rather than
  waiving live Claude observations.
- GitHub Actions `schedule` cron triggers cannot be fired synchronously on
  demand; trusted default-branch execution is exercised synchronously via
  `push` and `workflow_dispatch` on `InstruktAI/remote-sandbox`'s `main`, which
  share the same default-branch admission contract.
- `InstruktAI/remote-sandbox` is serialized (`max_parallel: 1`); a crashed or
  forcibly cancelled run that leaves a `verify-baseline/<run-id>` marker blocks
  subsequent runs until `verification/teardown-sandbox.sh --sandbox-repo InstruktAI/remote-sandbox --run-id <run-id>` restores baseline state.

## See Also

- [project/workflows/policy/reliability-checklist](../policy/reliability-checklist.md)
- sdlc/policy/live-verification
- sdlc/procedure/verification-bootstrap
- sdlc/procedure/lifecycle/work/verify
