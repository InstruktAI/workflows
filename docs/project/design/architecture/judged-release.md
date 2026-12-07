---
description: Architectural design of the Claude-only judged-release reusable GitHub Actions workflow — fail-fast default-branch and version/summary-pair admission, pinned commit capture, read-only native Claude CLI judging with cached pinned binary, mandatory-summary enforcement, and unbounded/bounded release-notes handoff.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Design

## Purpose

Defines the durable structural architecture, admission boundaries, read-only
Claude confinement, binary integrity, state placement, and failure contracts of
`.github/workflows/judged-release.yml` and `scripts/judged-release/`, realizing
`project/workflows/spec/domain/release` and
`project/workflows/spec/feature/release/judged-release` under
`project/workflows/policy/reliability-checklist`,
`sdlc/policy/ci-pipeline-conventions`, `sdlc/policy/security-awareness`,
`sdlc/policy/state-storage`, `sdlc/policy/no-inline-logic`,
`sdlc/policy/substrate-anchoring`, `sdlc/policy/shell/core`,
`sdlc/policy/python/core`, `sdlc/policy/testing`, and
`general/principle/intelligence-boundaries`. Current input/output declarations,
defaults, retention periods, platform size ceilings, schemas, CLI flags, and
job expressions live in their executable owners rather than being copied here.

## Inputs/Outputs

### Authoritative interface declarations

- **Workflow inputs, secrets, and outputs:** Declared authoritatively in
  `.github/workflows/judged-release.yml` (`on.workflow_call`), with workflow
  outputs sourced from the admission and decision jobs.
- **Structured report schemas and handoff record:** Owned authoritatively by
  `scripts/judged-release/prompts/judge.schema.json`,
  `scripts/judged-release/prompts/summary.schema.json`, and
  `scripts/judged-release/judge_logic.py`.

### Durable interface and secret-consumption boundaries

- **Input semantics:**
  - `version` and `summary` form a mandatory pair: both empty/whitespace-only
    selects automatic mode; both non-blank selects explicit `stated` mode
    (skipping Claude and ignoring `initial-version`); supplying either without
    the other fails closed immediately at admission before repository checkout
    or credential access.
  - `initial-version` applies only on an automatic first release (no completed
    baseline and neither `version` nor `summary` supplied).
  - `operation` selects live release versus dry run; optional `claude-model`
    and `tag-prefix` are validated against strict allowlists before downstream
    jobs execute.
  - `summary` carries arbitrary user-facing prose and is passed strictly via
    `env:` into files — never interpolated into shell strings or routed through
    `GITHUB_OUTPUT`.
- **Secret consumption:**
  - `CLAUDE_CODE_OAUTH_TOKEN` is the sole secret, passed explicitly by name by
    the caller; it is read only by `judge` (and masked/checked for
    non-disclosure in `decide` when needed), never passed through workflow
    inputs, never stored back between runs, and requires no GitHub Environment
    or `secrets: inherit`.
- **Handoff artifact invariants (`notes-artifact`):**
  - `release-notes.md` carries a mandatory non-blank user-facing summary
    (produced by Claude on automatic runs or supplied with `version` on stated
    runs) together with every commit in the interval (or every commit reachable
    from the captured commit on a first release, or an explicit
    zero-new-commit promotion note on a stated-version run at the baseline
    commit). It is never truncated and never routed through `GITHUB_OUTPUT`.
  - `github-release-body.md` is byte-identical to `release-notes.md` while
    within the GitHub Releases body ceiling owned by
    `scripts/judged-release/judge_logic.py`; above that ceiling it carries a
    bounded heading, the summary, commit count, comparison link, and explicit
    pointer to `release-notes.md`, paired with the overflow signal output.
  - `release-handoff.json` carries the structured decision, baseline, commit
    count, overflow flag, and sanitized Claude attempt diagnostics using closed
    domain types.
- **Wire-schema invariants:** Judgment and summary reports are closed JSON
  objects (`additionalProperties: false`) requiring explicit completion
  booleans and a non-blank user-facing summary on every releasing outcome
  before authorization.

### Caller prerequisites

- **CI ordering:** Caller composes `.github/workflows/judged-release.yml` after
  its own verification jobs in the same workflow run.
- **Serialization:** Caller serializes release runs under one non-cancelling
  concurrency group so overlapping runs never read the same completed-release
  baseline and collide on the next version.
- **Completed-release record:** Caller publishes completed releases as
  non-draft, non-prerelease GitHub Releases matching `<tag-prefix>X.Y.Z` and
  honors the dry-run output by publishing nothing.
- **Least-privilege permissions and explicit secret passing:** Caller grants
  read-only contents permission and passes `CLAUDE_CODE_OAUTH_TOKEN` explicitly
  by name (no GitHub Environment setup, no `actions: read`, no write
  permissions, and no `secrets: inherit`).

## Invariants

### 1. Fail-fast trusted default-branch admission, pair enforcement, and event/sender compatibility

- The entry job `guard` runs unconditionally with read-only repository
  contents, no secrets, no environment attachment, and no bypass input. Every
  downstream job depends on `guard`.
- `scripts/judged-release/guard.sh` owns the exact allowlists and receives all
  trigger context and inputs via `env:`, failing closed visibly with a
  secret-free `::error::` — before repository checkout or credential access —
  whenever:
  - the trigger event is outside the closed trusted default-branch set,
  - the ref does not match the repository's default branch,
  - the commit SHA is malformed,
  - `operation`, `claude-model`, or `tag-prefix` violates its allowlist, or
  - after trimming leading and trailing whitespace, `version` is non-empty
    while `summary` is empty (error naming missing `summary`) or `summary` is
    non-empty while `version` is empty (error naming missing `version`).
- Admission never relies on a silently-green job `if:` skip for any refused
  trigger, branch, or unpaired explicit input.
- **Event-path and sender compatibility (`project/workflows/policy/reliability-checklist`):**
  Every third-party action invoked by `.github/workflows/judged-release.yml`
  (`actions/checkout`, `actions/cache`, `actions/upload-artifact`,
  `actions/download-artifact`) is event-agnostic and sender-agnostic across
  `schedule`, `push`, and `workflow_dispatch` and across user and bot/app
  senders. Claude executes via the direct pinned native `claude` CLI rather
  than `anthropics/claude-code-action`, avoiding both `claude-code-action`'s
  `push` rejection (`Unsupported event type: push`) and its sender actor gate
  (`checkHumanActor`).

### 2. Triggering-run capture and total version-input precedence

- `capture` holds read-only repository contents only, checks out the exact
  pinned triggering commit without persisting Git credentials, verifies `HEAD`
  against that SHA, and queries completed releases and Git tags via
  `gh api --paginate` in `scripts/judged-release/capture.sh` before passing the
  pre-fetched JSON to `scripts/judged-release/judge_logic.py`.
- Version-input precedence over baseline presence, paired `version`/`summary`,
  and `initial-version` is total and deterministic:
  1. Paired non-blank `version` and `summary` selects `stated`, ignores
     `initial-version`, validates an unused stable SemVer strictly above any
     existing baseline, bypasses `judge` completely (`ai_task = none`), and
     collects every commit in `baseline..captured` (or all reachable commits
     when no baseline exists, or explicit zero-new-commit promotion metadata
     when the captured commit equals the baseline commit).
  2. Automatic mode with no baseline selects `first-release`, requires a valid
     unused stable SemVer in `initial-version`, requests a mandatory Claude
     summary (`ai_task = summary`), and bundles all commits reachable from the
     captured commit.
  3. Automatic mode with an existing baseline ignores `initial-version`,
     short-circuits as `no-change` (`ai_task = none`, bypassing `judge`) when
     the captured commit equals the baseline commit, and otherwise selects
     `judged` (`ai_task = judge`) over `baseline..captured`.

### 3. Read-only Claude confinement, binary integrity, and prompt-injection boundary

- All scripts, prompts, and schemas are checked out from the workflow
  repository at its exact executing SHA; no file from the calling repository is
  executed.
- `capture.sh` seals a read-only evidence bundle (`MANIFEST.sha256`),
  streaming the captured source tree and changed baseline files from Git object
  storage through `judge_logic.py export-tree` without `.git/` and rejecting
  symlink or path escapes.
- Prompts establish an explicit prompt-injection boundary marking commit
  messages, diffs, and repository files as untrusted data to inspect.
- **Cached pinned `claude` binary (`sdlc/policy/ci-pipeline-conventions`):**
  The standalone native `claude` binary is version- and SHA-256-pinned,
  restored across runs by one SHA-pinned `actions/cache` step keyed on the pin,
  downloaded by `scripts/judged-release/install-tool.sh` only on cache miss,
  and verified with `sha256sum --check --strict` unconditionally before
  execution (closing public-repo cache-tampering exposure without
  re-downloading on cache hit).
- **Claude execution confinement (`judge` job, read-only contents only):**
  - `scripts/judged-release/run-claude.sh` runs the verified native `claude`
    binary directly inside the gitless exported workspace (no Node.js, Bun, or
    scratch `.git` wrapper).
  - Enforces restricted, safe-mode, read-only workspace tool confinement with
    repository customizations, slash commands, MCP servers, web tools, shell,
    writes, and session persistence disabled while preserving subscription
    OAuth (`CLAUDE_CODE_OAUTH_TOKEN`) — never enabling modes that disable
    OAuth. Exact CLI flags, scrubbed minimal `env -i` allowlist (excluding
    `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `GITHUB_TOKEN`, and Actions
    tokens), and internal timeout headroom live in `run-claude.sh`.
  - Captures stdout/stderr strictly to private runner-local files until
    masking and exact-secret scrubbing complete, extracts `structured_output`,
    and validates independently via `judge_logic.py validate-report`.
- **Mandatory-summary & intelligence-boundary validation:**
  - Report validation enforces only JSON Schema conformance, closed enum
    membership, completion booleans, non-blank user-facing summary presence on
    every releasing classification and automatic first release, and exact-secret
    non-containment (`general/principle/intelligence-boundaries`).
  - Neither automatic `judged` runs nor automatic `first-release` runs ever
    degrade to commit-list-only notes without a valid Claude summary.

### 4. State classification, zero write permissions, and exact-secret non-disclosure (`sdlc/policy/state-storage`)

- **Zero write permissions and zero authoritative auth state:** Every job in
  `.github/workflows/judged-release.yml` holds only read-only repository
  contents; artifact uploads use GitHub Actions' internal runtime token. No
  authoritative state, credential, or provider session is persisted across
  runs.
- **Transient state (in-flight within one run):**
  - `CLAUDE_CODE_OAUTH_TOKEN` lives only in runner memory during `judge` (and
    for non-disclosure checks) and is never written to artifacts, cache, logs,
    or outputs.
  - Run-scoped evidence, attempt diagnostics, and handoff `notes-artifact`
    uploads are transient run artifacts (retention windows owned by
    `.github/workflows/judged-release.yml`).
- **Derived state (cross-run pinned `claude` binary cache):**
  - *Nature:* `Derived` binary cache rebuilt from Anthropic's pinned native
    release distribution; never holds credentials, authoritative state, or
    release outputs.
  - *Owner:* `judge` job (`actions/cache` +
    `scripts/judged-release/install-tool.sh`).
  - *Rebuild path and loss cost:* On cache miss or eviction,
    `scripts/judged-release/install-tool.sh` re-downloads the pinned native
    `claude` binary over the network and verifies `sha256sum --check --strict`
    before execution (network transfer of the standalone binary, with zero data
    or intent loss).
  - *Write isolation:* Immutable key per pinned binary version and SHA-256
    digest (written once on miss; subsequent hits are read-only).
  - *Scope:* Per consuming repository.
  - *Bound and retirement:* Bounded by GitHub Actions repository cache capacity
    and retired automatically through GitHub Actions cache eviction when older
    pins stop being accessed.
- **Exact-credential non-disclosure:** Active caller secrets and `GITHUB_TOKEN`
  are masked via `::add-mask::`, scrubbed verbatim from retained attempt
  diagnostics by one authoritative redaction path, and rejected verbatim from
  Claude reports, caller-supplied summaries, and assembled release notes.

### 5. Narrow script footprint, language boundaries, pinning, and verification

- **Strict shell/Python boundary:**
  - `.github/workflows/judged-release.yml` delegates every non-trivial `run:`
    step in a single line to `scripts/judged-release/*.sh`
    (`sdlc/policy/no-inline-logic`).
  - Five narrow `shellcheck`-clean Bash scripts (`scripts/judged-release/` —
    `guard.sh`, `install-tool.sh`, `capture.sh`, `run-claude.sh`, `decide.sh`;
    `sdlc/policy/shell/core`) own all external CLI, GitHub REST API
    (`gh api --paginate`), `git`, native `claude`, and Actions file plumbing.
  - One narrow stdlib-only Python helper
    (`scripts/judged-release/judge_logic.py`, `sdlc/policy/python/core`)
    imports no `subprocess` and makes no network or third-party service calls,
    owning strictly deterministic stdin/file transforms (`semver`,
    `export-tree`, `validate-report`, `assemble-notes`) with closed domain
    types alongside static prompts and schemas under
    `scripts/judged-release/prompts/`.
- **Supply-chain pinning:** Every third-party action is pinned to a 40-char
  commit SHA with a version comment (`actionlint.yml`, `scripts/check-pins.py`);
  the downloaded `claude` binary is version- and SHA-256-pinned and cached via
  SHA-pinned `actions/cache`.
- **Scenario-bound functional acceptance testing and live verification (`sdlc/policy/testing`, `sdlc/policy/python/testing`, `sdlc/concept/functional-test-boundary`, `sdlc/policy/live-verification`):**
  - Test authorship applies by default under `sdlc/policy/testing` (no project opt-out ruling exists), while helper unit-test suites remain forbidden (`sdlc/policy/python/testing` Rule 1) and `scripts/judged-release/judge_logic.py` stays 100% stdlib-only with zero runtime dependencies.
  - `tests/release/test_judged_release.py` mirrors `project/workflows/spec/feature/release/judged-release` and binds every scenario 1:1 with `@pytest.mark.functional` and `@pytest.mark.spec`, driving the real `scripts/judged-release/` pipeline (`guard.sh`, `capture.sh`, `run-claude.sh`, `decide.sh`, `judge_logic.py`) against temporary Git repositories with deterministic fixture commit metadata while faking only external process/network boundaries: `gh` supplied on `PATH` (for `capture.sh`) and `claude` supplied via `TOOL_BIN_DIR` (`"${TOOL_BIN_DIR}/claude"`, honoring `run-claude.sh`'s scrubbed `env -i` `PATH`).
  - Rendered release notes (`release-notes.md` and `github-release-body.md`) and emitted admission or step-summary prose are verified via `syrupy` snapshots (`sdlc/policy/testing` Rule 12, `sdlc/policy/python/testing` Rule 5) rather than literal or substring string-content assertions; CI never updates snapshots.
  - The minimal test harness consists of a root `pyproject.toml` and `uv.lock` declaring dev-only `pytest` and `syrupy` plus marker/testpath configuration (no runtime dependencies), `.gitignore` exclusions for local virtual-environment and pytest cache directories, and `.github/workflows/self-test-judged-release.yml` (read-only contents permission on `pull_request`, `push` to `main`, and `workflow_dispatch`, using SHA-pinned `actions/checkout` and `astral-sh/setup-uv` to run `uv run --locked pytest -m functional`).
  - Standing repository gates (`actionlint.yml`, `scripts/check-pins.py`, `shellcheck`, `instrukt docs validate`), `project/workflows/policy/reliability-checklist` event-path and sender verification, and hosted live verification (`project/workflows/spec/verification-substrate`, `verification/`) remain unchanged alongside the functional acceptance suite.

## Primary flows

### Job topology

Exact `needs:`, `if:`, `timeout-minutes`, `continue-on-error`, and
`retention-days` declarations live in `.github/workflows/judged-release.yml`.

```mermaid
flowchart TD
    G["guard (unconditional, secret-free admission & pair check)"]
    G --> C["capture (pin SHA, baseline, precedence & evidence)"]
    C -->|"automatic judged or first-release"| J["judge (read-only native Claude CLI, non-fatal)"]
    C --> D["decide (SemVer, mandatory summary & handoff)"]
    J --> D
```

### Flow 1 — Automatic judged release and dry run

1. `guard` enforces trusted default-branch admission, allowlists, and paired
   `version`/`summary` absence, pinning the triggering commit.
2. `capture` checks out that commit, resolves the completed-release baseline,
   and applies total version-input precedence. On `no-change`, `judge` is
   skipped; otherwise `capture` uploads the sealed gitless evidence bundle.
3. `judge` runs non-fatally so any timeout, crash, or validation failure flows
   cleanly to `decide`, always uploading sanitized attempt diagnostics on
   non-cancelled exit and emitting a positive validity sentinel only after
   strict schema, completion, non-blank releasing summary, and exact-secret
   validation pass.
4. `decide` verifies the attempt outcome (synthesizing a sanitized failure
   reason if `judge` crashed before upload), writes diagnostics to
   `$GITHUB_STEP_SUMMARY`, and:
   - on `no-change` or valid `none`, finishes successfully with non-releasing
     outputs stating why;
   - on any missing, failed, incomplete, or summary-less judgment, emits a
     visible secret-free `::error::`, hands over no version, and exits
     non-zero;
   - on a valid releasing classification, computes the deterministic SemVer
     step, uploads `notes-artifact`, and emits the handoff outputs (with the
     dry-run signal when requested).

### Flow 2 — Automatic first release

1. `capture` validates the caller's declared `initial-version` (unused stable
   SemVer) and bundles all commits reachable from the captured commit for
   summarization.
2. `judge` runs Claude under the summary schema requiring a completed,
   non-blank user-facing summary.
3. `decide` fails closed without handing over a version if `judge` did not
   produce a valid non-blank summary (never degrading to commit-list-only
   notes); otherwise it combines the summary with every reachable commit,
   uploads `notes-artifact`, and hands over `initial-version`.

### Flow 3 — Explicit version and summary pair (skips Claude)

1. `guard` verifies both `version` and `summary` are non-blank after trimming
   (failing closed immediately naming the missing input if unpaired).
2. `capture` validates `version` (unused stable SemVer strictly above any
   existing baseline), sets `ai_task = none` so `judge` is skipped completely,
   and collects the interval commit list (or all reachable commits on a first
   release, or zero-new-commit promotion metadata at the baseline commit).
3. `decide` writes the caller-supplied `summary` safely from `env:` to a
   private file (never shell-interpolated), rejects any verbatim secret match,
   assembles complete unbounded and bounded release notes, uploads
   `notes-artifact`, and hands over the explicit version in the same run.

## Failure modes

| Failure | Detection | Behavior |
| --- | --- | --- |
| Non-default branch, untrusted trigger, or invalid input (`operation`, `claude-model`, `tag-prefix`) | `guard.sh` in unconditional `guard` job | Fails closed visibly with `::error::` before repository checkout, credential access, or Claude invocation; hands over no version. |
| Explicit `version` supplied without non-blank `summary`, or `summary` supplied without non-blank `version` (including whitespace-only strings) | `guard.sh` trimmed pair check in `guard` | Fails closed immediately with `::error::` naming the missing input before checkout, credential access, or Claude invocation; hands over no version. |
| Claude quota exhausted, execution error, timeout, runner crash before upload, or invalid/incomplete/blank-summary/token-leaking report on automatic `judged` or `first-release` | Non-fatal `judge` + absent validity sentinel + `decide` missing-artifact synthesis | Emits visible sanitized `::error::` and `$GITHUB_STEP_SUMMARY` diagnostics, hands over no version, and exits non-zero (never publishes a summary-less release). |
| Cached or downloaded `claude` binary fails checksum verification | `install-tool.sh` | Fails closed before execution; flows cleanly into `decide` failure reporting without exposing credentials. |
| Caller-supplied `summary` on `stated` discloses an active credential | `decide.sh` + `judge_logic.py assemble-notes` | Fails closed visibly without disclosing the secret or handing over a version. |
| Release notes exceed GitHub Releases body ceiling | `judge_logic.py assemble-notes` | Preserves 100% of commits in `release-notes.md`, sets overflow signal output, and writes a bounded summary with pointer in `github-release-body.md`. |
| Stated version invalid, at/below baseline, or already used; or missing/invalid/used `initial-version` on first release | `judge_logic.py semver` in `capture` | Fails closed visibly with `::error::` before `judge` or handoff runs. |

## See Also

- [project/workflows/spec/domain/release](../../spec/domain/release.md)
- [project/workflows/spec/feature/release/judged-release](../../spec/feature/release/judged-release.md)
- [project/workflows/policy/reliability-checklist](../../policy/reliability-checklist.md)
