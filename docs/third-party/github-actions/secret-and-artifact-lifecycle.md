---
description: GitHub Actions secrets, environments, workflow_call inheritance and conclusion propagation, trusted event refs, immutable artifacts, cache eviction, and output/release size limits.
---

# GitHub Actions secret, environment, event, and artifact lifecycle

## Secrets, environments, and `workflow_call`

- **Secret resolution timing:** Repository and organization secrets are read
  when a workflow run is queued; environment secrets are read when their job
  starts. Updating a secret does not change the value already captured by a
  queued run. The Actions Secrets API requires a PAT or GitHub App with
  `Secrets: write`; `GITHUB_TOKEN` cannot write repository or environment
  secrets.
- **Reusable workflows (`workflow_call`) and `environment`:** A caller job using
  `uses:` cannot declare `environment:`. Environment attachment lives on a job
  inside the called reusable workflow. Environment secrets take precedence over
  repository or caller-passed secrets of the same name.
- **`secrets: inherit` vs. explicit mapping:** Within the same organization or
  enterprise, `secrets: inherit` passes all caller repository and organization
  secrets and allows inner jobs declaring `environment:` to resolve that
  environment's secrets. Explicit `secrets:` mapping works across
  organizations, but the caller job cannot bind an environment to read
  environment-only secrets.
- **Empty `environment:` expression vs. skipped job:** An `environment:`
  expression that evaluates to an empty string (`""`) fails workflow validation
  before execution. When a job with a non-empty `environment:` name is skipped
  via `if:`, GitHub does not execute the job, evaluate deployment protection
  rules, or create the environment.
- **Inner-job conclusion propagation:** A `workflow_call` invocation concludes
  `failure` if any non-skipped inner job concludes `failure` without job-level
  `continue-on-error: true`. Under default `if: success()`, downstream jobs in
  `needs:` are skipped whenever any upstream dependency is `skipped` or
  `failure`; expressions evaluating upstream `needs.<job>.*` can read only jobs
  listed in `needs:`.
- **Environment protection rules:** Built-in GitHub Actions environment
  deployment policies support **branch or tag patterns** (matching
  `GITHUB_REF`), **required reviewers** (manual human approval), and **wait
  timers**. Standard GitHub Actions has no built-in rule restricting an
  environment to a specific workflow file; programmatic workflow-file gating
  uses a custom deployment protection rule backed by a GitHub App webhook (or
  an external OIDC-gated secret store checking `job_workflow_ref`).

## Event triggers and `github.ref`

- `pull_request_target` executes from the default branch with `GITHUB_REF` set
  to `refs/heads/<default_branch>` even when triggered by an external fork PR.
- `issue_comment` executes from the default branch with `GITHUB_REF` set to
  `refs/heads/<default_branch>` even on PR comments from external users.
- `workflow_run` executes from the default branch context and can be triggered
  by an upstream fork PR workflow run.
- `schedule` runs on the default branch (`refs/heads/<default_branch>`).
- `push` sets `github.ref` to the pushed branch or tag ref.
- `workflow_dispatch` sets `github.ref` to the ref chosen by an actor with write
  access.
- `github.event.repository.default_branch` exposes the repository's configured
  default branch name dynamically.
- A job-level `if:` condition evaluating to `false` marks the job `skipped`
  without failing the workflow run.

## Artifacts vs. cache

- **Actions Artifacts:** `actions/upload-artifact` v4+ uses the job's internal
  Actions Runtime token (requiring no `actions: write` permission on
  `GITHUB_TOKEN`) to finalize immutable artifacts and returns `artifact-id` and
  `artifact-digest` (`sha256:...`). Cross-run artifact listing, download, and
  workflow-run provenance queries via REST API require `actions: read`.
  - **Public-repository visibility:** Any signed-in GitHub user with read access
    to a public repository can download workflow artifacts.
  - **Retention and expiration:** Configurable 1–90 days on public repositories
    (default 90; fixed countdown from upload, not extendable in place). Expired
    artifacts remain listed with `expired: true` until purged; downloading an
    expired artifact returns `410 Gone`.
  - **Provenance API:** `GET /repos/{owner}/{repo}/actions/artifacts` returns
    `id`, `name`, `digest`, `expired`, `created_at`, and nested `workflow_run`
    (`id`, `repository_id`, `head_repository_id`, `head_branch`, `head_sha`),
    cross-checkable against
    `GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt}`
    (`path`, `event`, `head_branch`, `head_sha`).
- **Actions Cache (`actions/cache`):** Evicted after **7 days** of inactivity
  and subject to LRU eviction under the 10 GB repository cap; default-branch
  cache entries are readable by pull requests.

## Output, expression, and release body limits

- `GITHUB_OUTPUT` / job outputs: **1 MB** per job, **50 MB** per workflow run
  (UTF-16 approximation), shared by `workflow_call` outputs.
- Workflow expression length: **21,000 characters** per expression block.
- GitHub Releases API `body`: **125,000 characters** maximum (`422 Validation
  Failed` when exceeded).
- `::add-mask::` masks matching strings only in log output emitted after the
  command runs; lines already flushed are not retroactively redacted.
- Cancellation imposes a bounded shutdown window; `if: always()` steps are not
  guaranteed to complete on forced termination or runner loss.

## Sources

- https://docs.github.com/en/actions/reference/security/secrets
- https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows
- https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments
- https://docs.github.com/en/actions/reference/events-that-trigger-workflows
- https://docs.github.com/en/rest/actions/artifacts
- https://docs.github.com/en/actions/reference/limits
- https://docs.github.com/en/rest/releases/releases
- https://github.com/actions/upload-artifact
