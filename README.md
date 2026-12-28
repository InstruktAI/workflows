# InstruktAI workflows

Reusable GitHub Actions pipelines, consumed by version tag:

```yaml
jobs:
  ci:
    uses: InstruktAI/workflows/.github/workflows/ci-node.yml@v1
```

Every pipeline is thin by design: checkout → toolchain → the repo's `make`
buttons (`lint`, `test`, `e2e`) → optional deploy. The Makefile button
contract lives in the TeleClaude docs
(`sdlc/policy/ci-pipeline-conventions`); repos own their
toolchain, pipelines just push buttons.

## Catalog

| Workflow               | Purpose                                          |
| ---------------------- | ------------------------------------------------ |
| `ci-node.yml`          | Node/TS repos: install, `make lint test`, `make e2e` when present |
| `ci-python.yml`        | Python repos: uv install, `make lint test`, `make e2e` when present |
| `ci-rust.yml`          | Rust repos: toolchain, `make lint test`, `make e2e` when present |
| `deploy-cloudflare.yml`| Build and deploy `dist/` to a Cloudflare Pages project |
| `deps-audit.yml`       | Dependency safety gates, auto-detected per ecosystem (see below) |
| `dep-pr-review.yml`    | Provenance and AI code review of each dependency a Renovate PR updates (see below) |
| `bench.yml`            | CodSpeed benchmarks (Rust, Python) with regression reports on PRs (see below) |
| `company-skill.yml`    | Render a company's knowledge into `AGENTS.md`, `skills/<key>/` (or legacy `plugins/<slug>/`), and catalog; publish when changed (see below) |
| `company-skill-check.yml` | Read-only pull request validation for native and legacy company repositories (see below) |
| `domain-skill-check.yml` | Read-only pull request validation of the skills of a repository's own documentation domains (see below) |
| `domain-skill.yml`     | Publish those skills into `skills/<domain>/` and the catalog on the default branch, as a GitHub App (see below) |
| `domain-skill-release.yml` | Release one published domain skill as a versioned plugin, by manual dispatch (see below) |
| `judged-release.yml`   | Intelligence-operated release judgment via Claude subscription, mandatory release summary, SemVer decision, and same-run handoff (see below) |

This repo's own workflows, not for callers: `release.yml` (releases this
repo, see "Releasing"), `actionlint.yml`, `self-test.yml`,
`self-test-dep-pr-review.yml`, `self-test-bench.yml`,
`self-test-company-skill.yml`, `self-test-domain-skill.yml`,
`self-test-judged-release.yml`, and `verify-domain-skill.yml` (proves domain
publication in a verification sandbox; it refuses a repository without the
restore point `verification/seed-sandbox.sh` sets).

Shared config, not workflows:

| File                   | Purpose                                          |
| ---------------------- | ------------------------------------------------ |
| `renovate/default.json`| Renovate preset: green non-major updates auto-merge (see below) |
| `deny/default.toml`    | cargo-deny baseline `deps-audit.yml` uses when a repo ships no `deny.toml` |

## Dependency safety: `deps-audit.yml`

Every gate is a maintained third-party tool reading its own advisory
database; the workflow only detects ecosystems in `working-directory` and
wires the tools up. It needs `contents: read` and no secrets.

| Gate | Runs when | Fails on |
| ---- | --------- | -------- |
| `actions/dependency-review-action` | `pull_request`, public repo (private repos need GitHub Advanced Security; `dependency-review: always` forces it, `never` skips it) | a dependency added or changed with an advisory at `fail-on-severity` (default `low`) or above |
| `google/osv-scanner-action` | always: a full scan of every lockfile in the head commit (on `pull_request` also an informational report of what the PR introduces) | any osv.dev finding, including `MAL-` malicious-package entries (OpenSSF malicious-packages), whether or not the change introduced it |
| `cargo-deny` (`advisories bans sources`) | `Cargo.toml` | vulnerabilities, yanked crates, non-crates.io registries, git sources; unmaintained crates only warn. Uses the repo's `deny.toml` if present, else `deny/default.toml` from the same workflow commit. `cargo-deny-licenses: true` adds `licenses`. |
| MSRV `cargo check --all-targets --locked` | any workspace member declares `rust-version` (read from `cargo metadata`, so inherited and virtual workspaces count) | the code not building on exactly that toolchain: one check per distinct rust-version, `--workspace` when every member shares it, else `-p` for the members that declare it |
| `pip-audit` over `uv export` | `pyproject.toml` (a missing `uv.lock` fails) | any known vulnerability in the locked set: every workspace member (`--all-packages`), all groups and extras; `--strict`, so a locked package PyPI no longer serves (typical for removed malicious ones) fails instead of being skipped |
| `npm audit` / `pnpm audit` | `package.json` with `package-lock.json` / `pnpm-lock.yaml` (no lockfile fails) | advisories at `node-audit-level` (default `low`) or above |

Each gate has a boolean input to switch it off: `osv-scanner`, `cargo-deny`,
`msrv`, `pip-audit`, `node-audit`.

`pip-audit` only knows PyPI. Workspace members and local path dependencies are
not exported, so they are never looked up; but a locked package that comes
from a private index, and so is unknown to PyPI, fails under `--strict` the
same way a removed malicious package does. That is intentional: a package the
gate cannot audit is never passed as clean. A repo that depends on a private
index sets `pip-audit: false` and keeps the `osv-scanner` gate, which audits the
same lockfile against osv.dev.

```yaml
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  deps:
    uses: InstruktAI/workflows/.github/workflows/deps-audit.yml@v1
    # with:
    #   working-directory: crates/app
    #   node-audit-level: moderate
```

`self-test.yml` runs it against the fixtures in `test/fixtures/` on every
change to this repo.

## Renovate preset

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["github>InstruktAI/workflows//renovate/default#v1"]
}
```

What it sets: `config:recommended`, `:semanticCommits` and
`helpers:pinGitHubActionDigestsToSemver`, so every action is pinned to a full
commit SHA with its version as a comment (`@<sha> # v1.2.3`); minor, patch, pin
and digest updates auto-merge with `automergeType: "pr"` and
`platformAutomerge: false`, so Renovate merges itself only once every status
check and check run present on the PR is green (see the limit below); majors
never auto-merge; non-security updates wait `minimumReleaseAge: "3 days"`,
vulnerability fixes skip the wait and get the `security` label; lock file
maintenance is off: it would move every transitive dependency to brand-new
versions with no release age to wait for, which is the window malicious
releases use. Transitive dependencies move with their direct dependency, and
vulnerable ones get vulnerability PRs. Those need the repo's Dependabot alerts
on.

Add `dep-pr-review.yml` to the repo's own workflows (below): its check is one
of the checks Renovate waits for, so a dependency PR merges only after its
provenance and code change were reviewed.

### Checks Renovate cannot wait for

Renovate's wait covers only the checks that already exist when it evaluates
the branch: it reads the commit statuses and check runs on the head and
merges when all of them are green (`getBranchStatus` in
`lib/modules/platform/github/index.ts`, Renovate 44.219.0). It has no setting
that names a check it must wait for. The repo's own workflow runs start on
the push, and Renovate only tries to automerge on a later run, so their jobs
are in place by then. A check posted by a third-party app (Socket, for
example) can arrive after Renovate has evaluated, and the PR merges without
it. Requiring a check also covers your own jobs if you want that guarantee.

Make every such check a required status check with a repository ruleset that
no one bypasses, Renovate included. GitHub then refuses the merge until the
check has passed. Find the exact check name and app id on a recent PR:

```sh
gh api repos/OWNER/REPO/commits/SHA/check-runs \
  --jq '.check_runs[] | "\(.name)  app=\(.app.id)"'
```

Then create the ruleset (repo admin):

```sh
gh api -X POST repos/OWNER/REPO/rulesets --input - <<'JSON'
{
  "name": "required third-party checks",
  "target": "branch",
  "enforcement": "active",
  "bypass_actors": [],
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "rules": [
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": false,
        "required_status_checks": [
          { "context": "CHECK NAME", "integration_id": APP_ID }
        ]
      }
    }
  ]
}
JSON
```

`integration_id` ties the check to that app, so no other app or workflow can
satisfy it by reusing the name. A required check also applies to direct pushes
to the default branch: if release automation pushes there, give only that
identity a bypass, never Renovate.

## Dependency PR review: `dep-pr-review.yml`

For a pull request opened by `renovate[bot]` (others only with
`review-all-authors: true`), every updated GitHub Action, crate, PyPI package
and npm package gets two answers:

- **Provenance**, decided by scripts (`scripts/dep-pr-review/collect.py`).
  It fails the check outright when the new version is not the upstream
  project's official release:
  - action: the pinned SHA is the commit of the upstream tag named in its
    version comment, and a GitHub release exists for that tag;
  - crate: the `.crate` matches its crates.io checksum, declares the same
    `repository` as the previous version, and its `.cargo_vcs_info.json`
    commit is the upstream release tag. A workspace crate without a tag of
    its own passes only when that commit is contained in a release tag
    verified in the same PR for a sibling crate of the same repository;
  - npm: the npm registry signature verifies; the declared repository is the
    one the previous version came from; a SLSA provenance attestation, when
    present, names that repository and the tarball's digest and was built
    from the upstream release tag of exactly this version at the tagged
    commit (a branch build fails, and so does dropping provenance); without
    one, the upstream release tag must exist;
  - PyPI: every distribution matches its PyPI digest; the source repository
    and trusted publisher are the previous version's; a PEP 740 attestation's
    signing certificate names the release tag of exactly this version at the
    tagged commit (a branch build fails, and so does dropping attestations or
    attesting only some files); without one, the upstream release tag must
    exist.

  Identity is anchored on the previous version's publication, never on the
  new one's own metadata. A new dependency has nothing to anchor on and
  blocks for a human. Sigstore bundles are not verified cryptographically
  here; the registries verify them on upload.

  Where a source cannot be tied to a release, the result is `unverifiable`,
  which blocks the PR with its reason just as `fail` does: only positive
  provenance for every update lets it pass.
  The PR's base and head trees are written from git objects (`git ls-tree`
  and `git cat-file`), never with `git archive`, whose `export-ignore` and
  `export-subst` attributes a PR could use to hide a lockfile; the written
  paths must equal `git ls-tree`. A changed submodule pointer blocks.
- **Sanity**, decided by the model: the diff between the old and new
  *published artifacts* (not the lockfile) must match the release notes. New
  network calls, secret, credential or environment access, install or build
  scripts, and encoded or obfuscated blobs are flagged to it by pattern.

The model runs in its own job with a read-only token and no pull-request
checkout. Its working directory holds only `prompt.md`, the bundle and an
empty git repository, which the action requires (it fetches the base branch
on pull requests); the action stores this job's read-only `GITHUB_TOKEN` in
that repository's remote, so reads under `.git/` are denied, a verdict that
contains the token is discarded, and the token expires when the job ends,
before anything is posted. `--tools
"Read,Glob,Grep"` leaves it no other built-in tool, `--disallowedTools
"mcp__*"` no MCP tool, and the `blockReadsOutsideWorkingDirectories` setting
makes its file tools refuse anything outside that directory, such as
`/proc` or `$HOME`. `self-test-dep-pr-review.yml`'s `sandbox-probe` asks the
real model to read a canary outside and checks the canary never reaches the
transcript. Its JSON is validated with jq.

What remains: everything inside the bundle is attacker-controllable text the
model reads (prompt injection is mitigated, not impossible), which is why
provenance is decided by scripts and a verdict only ever blocks or allows
together with them. The read boundary is Claude Code's own enforcement;
its docs call path rules best-effort for Grep and Glob. A separate job posts the outcome as a PR comment
and fails the check on a provenance failure, a `not_sane` verdict, any
dependency file it cannot review, or any missing result.

```yaml
on:
  pull_request:

permissions:
  contents: read

jobs:
  dep-review:
    permissions:
      contents: read
      pull-requests: write
    uses: InstruktAI/workflows/.github/workflows/dep-pr-review.yml@v1
    secrets:
      claude_code_oauth_token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

Known limits: minified or bundled code (an action's `dist/`, a minified npm
build) cannot be reviewed reliably; for ordinary updates the 3-day release age
is the backstop, and advisory fixes skip it. Actions pinned to a branch rather
than a release (`# master`, `# stable`) fail provenance and wait for a human.
What is reviewed: GitHub Actions `uses:` in workflow and `action.yml` files
(block or flow style), crates.io entries of `Cargo.lock`, PyPI entries of
`uv.lock`, and default-registry entries of npm v2/v3 `package-lock.json` and
pnpm 9 `pnpm-lock.yaml`. Every other added or changed entry in those files
is blocked by name as unhandled: Cargo git sources and alternate registries,
uv git, URL and non-PyPI registry sources, npm entries resolved anywhere but
`registry.npmjs.org`, npm v1 lockfiles, other pnpm lockfile versions and
resolutions, `docker://` actions. Changes to `go.sum`, `yarn.lock`,
`poetry.lock`, `Pipfile.lock`, `requirements*.txt`, Dockerfiles and toolchain
pins (`.nvmrc`, `rust-toolchain`, ...) block too. Repository-local entries
(path, editable, workspace members, `./` actions) are part of the PR itself
and are not treated as dependencies.

## Benchmarks: `bench.yml`

Runs a repository's [CodSpeed](https://codspeed.io) benchmarks in CPU
simulation mode and uploads the results. CodSpeed compares every pull request
with the latest run on the default branch and reports regressions on the PR.
Simulation counts instructions under emulation instead of timing them, so
results on shared hosted runners stay stable enough to compare. Ecosystems are
detected in `working-directory`, as in `deps-audit.yml`; each gets its own job:

| Ecosystem | Runs when | Does |
| --------- | --------- | ---- |
| Rust | `Cargo.toml` | installs `cargo-codspeed` (`cargo install --locked`, exact `cargo-codspeed-version`), `cargo codspeed build <rust-selectors> <rust-build-args>`, then `cargo codspeed run <rust-selectors>` under CodSpeed. Benchmarks use `codspeed-divan-compat` (or the criterion/bencher compat crates). |
| Python | `pyproject.toml` and `uv.lock` (no `uv.lock` fails) | Python from `actions/setup-python`, which CodSpeed requires for tracing (`python-version`, else `.python-version`, else `requires-python`), `uv sync --locked <uv-sync-args>` on that interpreter, then `pytest <python-path> --codspeed [-m <python-marker>] <python-args>` under CodSpeed. `pytest-codspeed` must be in the synced groups (default `--group dev`). |

`rust-selectors` takes only `-p`/`--package`, `--bench`, `--workspace` and
`--exclude`, and goes to both commands: `cargo codspeed run` selects by its
own flags, and without them runs the workspace default members' benchmarks,
whatever the build selected. Build-only flags (`--features`, `--locked`, ...)
go in `rust-build-args`, which refuses selectors.

The Python job first collects the selection, reading the node ids from a
pytest collection hook rather than from `--collect-only` output, so `-q` in
the caller's `addopts` changes nothing. A missing `pytest-codspeed` or a
selection with no benchmark fails before CodSpeed runs. Under `--codspeed`
only benchmark tests (`@pytest.mark.benchmark` or the `benchmark` fixture) are
selected, so `python-path` may point at the whole test tree.

`mode` is `simulation` (default), `memory`, or `simulation,memory` (both
instruments, one build). `walltime` is refused: it needs CodSpeed's macro
runners and a separate build. `rust: false` and `python: false` switch an
ecosystem off. `build-only: true` skips CodSpeed and uploads nothing: Rust
builds and then runs `cargo codspeed run` once per mode, uninstrumented;
Python installs and collects. `self-test-bench.yml` uses it, since CodSpeed
has not imported this repository.

For public repositories only. Uploads are tokenless, which CodSpeed accepts
from public repositories ("CodSpeed allows tokenless uploads for public
repositories, allowing runs to be triggered from public forks directly",
[CodSpeed docs](https://codspeed.io/docs/integrations/ci/github-actions/configuration#tokenless)).
`bench.yml` needs no secrets and requests no OIDC permission: its jobs hold
`contents: read` and nothing else, so the caller grants no `id-token: write`.
CodSpeed recommends OIDC, but with it the benchmark code, its build scripts and
pytest collection could mint OIDC tokens for any audience, and a pull request
from a fork runs that code. Pull requests from forks of a public repository
are benchmarked and reported like any other.

One-time setup (org admin): import the repository at
[codspeed.io](https://codspeed.io), which installs the CodSpeed GitHub App on
it. Do this before adding the workflow; without it CodSpeed has no project to
report against.

Trigger on `pull_request` and on `push` to the default branch: the push runs
record the baseline pull requests are compared against. A
`workflow_dispatch` trigger may be added to let CodSpeed backtest earlier
commits. The caller for InstruktAI/logging:

```yaml
name: bench

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  bench:
    uses: InstruktAI/workflows/.github/workflows/bench.yml@v1
    with:
      rust-selectors: -p instrukt-ai-logging --bench writer
      python-path: benchmarks
```

## Company knowledge: `company-skill.yml` and `company-skill-check.yml`

A company InstruktAI serves has one private repository, `company-<key>`, which
is its company home. Both workflows detect the repository mode from the checkout
with no breaking changes for `@v1` callers:

- **Native Instrukt company repositories** (`instrukt.yaml` declares
  `company_repository: true` and `project: company-<key>`, alongside committed
  schema-v8 `company.yaml` and `docs/project/index.yaml`): `company-skill.yml`
  resolves the released `instrukt` binary over HTTPS with `SHA256SUMS`, tar
  layout, and `--version` verification (cached via `actions/cache` keyed on the
  archive SHA-256), then renders `AGENTS.md` via `instrukt docs render` and
  `skills/<key>/` plus `.claude-plugin/marketplace.json` via
  `instrukt docs skills`. Unrelated catalog entries (such as separately released
  plugins) are preserved verbatim, and secret references in `company.yaml`
  never enter rendered output. Staging is strictly confined to `AGENTS.md`,
  `skills/<key>/`, and `.claude-plugin/marketplace.json`.
- **Read-only PR validation** (`company-skill-check.yml`, `contents: read`,
  `persist-credentials: false`): validates native sources
  (`instrukt docs validate --no-todo-lookup`), compressed units
  (`instrukt docs units`), `instrukt.yaml` identity, `company.yaml`, and
  catalog/renderability (`instrukt docs skills --validate`) without writing
  files. Committed `AGENTS.md` and `skills/<key>/` on a PR branch may lag;
  `company-skill.yml` brings both current once merged to the default branch.
- **Deterministic idempotent publication**: running `company-skill.yml` on
  unchanged sources produces zero diff, zero commits, and keeps the catalog
  version unchanged. When output changes, the job commits and pushes with the
  caller's `GITHUB_TOKEN` (starting no follow-up workflow) and retries up to
  three times on push refusal. Put every workflow that pushes to the default
  branch in one `main-writer` concurrency group so writers serialize cleanly.

```yaml
name: knowledge

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  validate:
    if: github.event_name == 'pull_request'
    permissions:
      contents: read
    uses: InstruktAI/workflows/.github/workflows/company-skill-check.yml@v1

  publish:
    if: github.event_name != 'pull_request'
    # Every workflow that pushes to the default branch queues in one group.
    concurrency:
      group: main-writer
      cancel-in-progress: false
    permissions:
      contents: write
    uses: InstruktAI/workflows/.github/workflows/company-skill.yml@v1
```

Optional inputs on both workflows:

- `instrukt-version`: pin a specific stable `instrukt` SemVer release (such as
  `v0.1.0`; leading `v` optional).
- `instrukt-channel`: select `stable` or `edge` (defaults to `edge` when neither
  input is supplied; cannot combine `edge` with `instrukt-version`).
- `company-name` / `company-slug`: omitted for native repositories (identity
  comes from `instrukt.yaml`); used by legacy callers below.

### Transition from legacy `AGENTS.master.md` and legacy caller support

Once `instrukt.yaml` declares `company_repository: true`, native mode takes
precedence even while `AGENTS.master.md` and `plugins/<key>/` remain in the
repository — the workflow never falls back to `scripts/company-skill/render.py`.
`instrukt docs skills` carries the patch version forward from
`plugins/<key>/.claude-plugin/plugin.json` into
`.claude-plugin/marketplace.json` and leaves legacy files untouched until the
repository owner removes them.

Repositories without `company_repository: true` that carry `AGENTS.master.md`
continue running the legacy `render.py` path with no `instrukt` download: pass
`company-name` (and optional `company-slug`, defaulting from `company-<slug>`),
rendering `AGENTS.md`, `plugins/<slug>/`, and `.claude-plugin/marketplace.json`.

## Domain skills: `domain-skill-check.yml`, `domain-skill.yml` and `domain-skill-release.yml`

A repository that owns documentation domains (`docs/domain/<name>/index.yaml`,
with a committed `instrukt.yaml` that declares no company repository) publishes
each domain as a skill. Instrukt decides which documents a skill holds, keeps
`visibility: local` documents out, validates references and raises the version.
These workflows add no selection of their own.

| Workflow | Runs on | Caller job grants | Writes |
| -------- | ------- | ----------------- | ------ |
| `domain-skill-check.yml` | any event | `contents: read` | nothing |
| `domain-skill.yml` | `push` or `workflow_dispatch` on the default branch | `contents: read` | `skills/<domain>/` and `.claude-plugin/marketplace.json`, as the GitHub App |
| `domain-skill-release.yml` | `workflow_dispatch` on the default branch | `contents: write` | the tag `v<version>` and its GitHub Release |

```yaml
name: domain-skill

on:
  pull_request:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  check:
    if: github.event_name == 'pull_request'
    uses: InstruktAI/workflows/.github/workflows/domain-skill-check.yml@v1

  publish:
    if: github.event_name != 'pull_request'
    # Every workflow that pushes to the default branch queues in one group.
    concurrency:
      group: main-writer
      cancel-in-progress: false
    uses: InstruktAI/workflows/.github/workflows/domain-skill.yml@v1
    with:
      app-client-id: ${{ vars.SKILL_PUBLISHER_CLIENT_ID }}
    secrets:
      app-private-key: ${{ secrets.SKILL_PUBLISHER_PRIVATE_KEY }}
```

```yaml
name: release-skill

on:
  workflow_dispatch:

permissions: {}

jobs:
  release:
    permissions:
      contents: write
    uses: InstruktAI/workflows/.github/workflows/domain-skill-release.yml@v1
    with:
      skill: <domain>
```

All three take the optional `instrukt-version` and `instrukt-channel` inputs
described under company knowledge.

- **Check** fails exactly when publication would. It does not judge the
  repository's other documents, and a committed skill that lags behind its
  sources on a branch is not a finding.
- **Publish** refuses any change outside its two paths and pushes nothing when
  the rendering is unchanged. Its push starts the repository's push workflows
  once more, and that run finds nothing to do. Outputs: `changed`, `commit` (the
  default-branch commit that holds the skills) and `skills` (a JSON object of
  names and versions).
- **Release** tags a commit that adds `plugins/<domain>/` on top of the default
  branch, which itself is not written. That folder holds the published skill and
  a `.claude-plugin/plugin.json` with its name, version and description, so
  catalogs that install `git-subdir` `plugins/<domain>` at a release tag keep
  working. The release carries the same folder as
  `<domain>-plugin-v<version>.zip`. It refuses a skill that lags behind its
  sources and a version that is already released. Outputs: `tag` and `commit`.
  Catalogs that follow the latest release pick it up, which is why publishing
  never releases.

### Set up by the repository's owner

1. Create or choose a GitHub App whose only repository permission is
   `contents: write`, and install it on this repository alone.
2. Store its client id as an Actions variable and its private key as an Actions
   secret. `domain-skill.yml` refuses to run without them.
3. Where a ruleset protects the default branch, add that App as a bypass actor.
   Its generated commits then reach the branch without the required checks or
   review; the sources they come from were reviewed. Never add a bypass for
   GitHub Actions itself: it would apply to every workflow in the repository.
4. `domain-skill-release.yml` creates its tag with the caller's job token. It
   cannot release where a ruleset reserves `v*` tags for another actor.

### Adopt in a repository that built its own plugin

1. Mark documents that must stay on the computer `visibility: local` and remove
   references to them until `domain-skill-check.yml` passes.
2. If the repository holds such documents, first wait for an Instrukt release
   that resolves
   [InstruktAI/instrukt#335](https://github.com/InstruktAI/instrukt/issues/335).
   Until then the catalog entry it writes has `"source": "./"`, and installing
   from that catalog copies the whole repository, `local` documents included.
   Neither the check nor `claude plugin validate` reports it. A plugin installed
   from a release tag's `plugins/<domain>` holds the skill alone.
3. Add the callers above, pinned to a release that has these workflows.
4. Publish once while `plugins/<domain>/.claude-plugin/plugin.json` is still
   committed: Instrukt continues from its version.
5. Then remove the committed `plugins/<domain>/`, the old builder and the old
   release workflow in a reviewed change, and release with
   `domain-skill-release.yml`.

### Roll back

- Disable the caller workflows, revert the adoption change and the generated
  commits in a reviewed change, and the earlier builder and release path work
  as before. Removing the App's bypass closes the write path at once.
- Tags never move. A catalog returns to an earlier plugin by pinning that
  release's tag. When catalogs follow the latest release, mark the earlier
  release as latest.
- After a rollback, release with a version above every existing tag.
- To stay on an earlier version of these workflows, pin its exact
  `InstruktAI/workflows` release tag instead of `@v1`.

## Intelligence-operated releases: `judged-release.yml`

Evaluates default-branch changes since the last completed GitHub Release via a
pinned, read-only native Claude Code CLI (`CLAUDE_CODE_OAUTH_TOKEN`, created
with `claude setup-token`), computes the next SemVer (`<1.0.0` maps `major` and
`minor` to the next minor; `1.0.0` requires an explicit `version`), and hands
version, captured commit, and release notes to caller jobs in the same run.

Every released run produces a non-blank user-facing summary alongside the
release commit list — automatic runs fail closed if Claude cannot produce one,
and maintainer-stated runs must pass both `version` and `summary` together (an
unpaired input fails fast in `guard`, and a valid pair bypasses Claude while
still assembling the full commit list). Runs fail closed outside trusted
default-branch triggers (`schedule`, `push` to default branch,
`workflow_dispatch`). No GitHub Environment setup is required, and the reusable
workflow requires only `permissions: { contents: read }`.

Callers serialize with a non-cancelling `concurrency` group, compose after
checks via `needs:`, publish non-draft, non-prerelease `<tag-prefix>X.Y.Z`
releases at `needs.release.outputs.commit`, and skip publication when
`needs.release.outputs.dry-run == 'true'`.

```yaml
name: release

on:
  schedule: [{ cron: '0 6 * * *' }]
  workflow_dispatch:
    inputs:
      operation: { description: 'release or dry-run', type: choice, options: [release, dry-run], default: release }
      version: { description: 'Optional explicit SemVer (requires summary)', type: string, default: '' }
      summary: { description: 'User-facing release summary (requires version)', type: string, default: '' }

concurrency: { group: release, cancel-in-progress: false }
permissions: { contents: read }

jobs:
  checks:
    uses: InstruktAI/workflows/.github/workflows/ci-rust.yml@v1
  release:
    needs: [checks]
    permissions: { contents: read }
    uses: InstruktAI/workflows/.github/workflows/judged-release.yml@v1
    with:
      operation: ${{ inputs.operation || 'release' }}
      version: ${{ inputs.version || '' }}
      summary: ${{ inputs.summary || '' }}
      initial-version: '0.1.0'
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
  publish:
    needs: [release]
    if: needs.release.outputs.released == 'true' && needs.release.outputs.dry-run != 'true'
    runs-on: ubuntu-latest
    permissions: { contents: write }
    steps:
      - uses: actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2
        with: { name: "${{ needs.release.outputs.notes-artifact }}", path: release-handoff }
      # Build at commit, tag with tag, publish github-release-body.md (full release-notes.md + release-handoff.json).
```

## Releasing this repository

`release.yml` (Actions → release → Run workflow on `main`, `version` vX.Y.Z)
creates the immutable tag vX.Y.Z and moves the floating major tag vX to it in
one atomic push, then publishes the GitHub Release.

A tag ruleset (`.github/rulesets/release-tags.json`) blocks creating,
updating and deleting `refs/tags/v*` for everyone but its bypass actor. A
ruleset cannot exempt a single workflow: its bypass actors are roles, teams,
apps, deploy keys and users
(docs.github.com/en/rest/repos/rules), and exempting GitHub Actions' token
would exempt every workflow in the repo, including one pushed on a branch.
The bypass is therefore a deploy key whose private half is a secret of the
`release` environment, which admits `main` only, so only `release.yml` on main
can push tags. One-time setup (repo admin):

```sh
ssh-keygen -t ed25519 -N '' -C 'InstruktAI/workflows release' -f release_key
gh repo deploy-key add release_key.pub -R InstruktAI/workflows --allow-write --title release
gh api -X PUT repos/InstruktAI/workflows/environments/release \
  -F 'deployment_branch_policy[protected_branches]=false' \
  -F 'deployment_branch_policy[custom_branch_policies]=true'
gh api -X POST repos/InstruktAI/workflows/environments/release/deployment-branch-policies \
  -f name=main -f type=branch
gh secret set RELEASE_DEPLOY_KEY --env release -R InstruktAI/workflows < release_key
rm release_key release_key.pub
gh api -X POST repos/InstruktAI/workflows/rulesets --input .github/rulesets/release-tags.json
```

The `DeployKey` bypass covers every deploy key of the repo, so keep the
release key the only one with write access. Repo admins can still edit or
disable the ruleset.

## Not here on purpose

itsUP deploys stay in `InstruktAI/itsUP` (`reconcile.yml`) — the deployment
target owns its plumbing. Call it directly with `secrets: inherit`.

## Notes

- Private-repo reuse requires this repo's Actions access setting
  "Accessible from repositories in the organization" (set once, already on).
- Version with tags: breaking changes bump `v1` → `v2`. InstruktAI repos
  consume a released tag (`@v1`), per `sdlc/policy/ci-pipeline-conventions`.
  Other organisations should pin the commit SHA of a release (`@<sha> #
  v1.2.3`): every action this repo calls is SHA-pinned too, so that pin holds
  all the way down.
