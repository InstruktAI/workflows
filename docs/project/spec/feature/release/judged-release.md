---
description: A project releases its default branch through one shared workflow; an AI judges the change since the last release, the version follows from that judgment, and the project's own build and publication receive it in the same run.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Spec

## What it is

A shared release workflow that a project calls from its own workflow to release
its default branch. A configured AI judges what changed since the project's last
completed release, the version follows from that judgment and the last release's
version, and the project's own build and publication receive that version in the
same run.

This context decides whether a run's branch and trigger are permitted, whether
a judgment is valid, which provider judges, which version a run hands over,
what it hands to the project, and how Codex's saved login is kept. Building,
publishing, recording a completed release, starting trusted default-branch
runs, scoping workflow credentials and environments, and queuing runs are the
project's, under `sdlc/policy/ci-pipeline-conventions` (Shared workflows).

## Canonical fields

### Interval and baseline

- A run judges, versions and hands over the commit the caller's run was started
  for: the commit the caller's earlier jobs checked. It never moves to a newer
  commit that lands on the default branch while the run is under way.
- The baseline is the project's last completed release, as the project's own
  record of completed releases holds it. The project's publication writes that
  record; this workflow reads it, as the baseline and as the versions already
  used.
- In a judged (automatic) run, when the captured commit is the baseline's
  commit, no provider is asked: the workflow finishes successfully without
  handing over a version and states that there is nothing new.

### Judgment

- The judge assesses the actual change between the baseline and the captured
  commit. It inspects the interval with bounded, read-only repository tools and
  traces the change's effect on public behavior through the code. Commit
  messages guide where it looks; they do not decide the classification.
- A judgment states a classification, whether the assessment completed, and a
  summary of the change for the project's users.
- A missing, malformed or incomplete report, or one with a classification
  outside the allowed values, is not a judgment. Only a valid, complete
  judgment decides a version.
- The judge's tools read the repository only. Nothing it holds changes the
  repository or publishes, and its report is validated before any later stage
  uses it.

### Providers and failover

- The project configures an ordered list of providers. Claude and Codex are
  supported, both on subscription auth; Claude judges first and Codex second
  unless the project orders them otherwise.
- A provider that does not return a valid judgment, for any reason, including
  exhausted quota, an execution error or an invalid report, is unsuccessful,
  and the next provider in the list judges.
- Every unsuccessful attempt remains visible in the run with its reason, also
  when a later provider succeeds, without disclosing caller-supplied or
  dynamically refreshed credentials.
- A valid judgment of `none` ends the assessment; no further provider is asked.
- When no provider returns a valid judgment, the workflow hands over no
  version and fails.
- Claude judges on the long-lived subscription token the project passes; a run
  stores nothing of it back for a later run.

### Codex saved login

- Codex judges on a saved subscription login that this workflow keeps for the
  project. A maintainer seeds it through the workflow, and reseeds it the same
  way after its refresh fails or is revoked.
- Every run in which Codex runs keeps the login Codex refreshed, for the next
  run. The login stays usable for failover through a stretch of runs in which
  Claude judged every time.
- Across seed/reseed intake, initial seeded state, and post-refresh persisted
  state — on a public repository too — this workflow protects the saved login so
  it cannot be read or reused from public repository outputs or without the
  caller-scoped access/credential boundary, and never discloses caller-supplied
  or dynamically refreshed credentials in logs, failure reasons, or release
  notes. Restricting that credential or environment access exclusively to the
  release workflow is the consuming project's part.
- One saved login serves one project's serialized release runs; the project
  queues its runs so that no two use it at once.
- When a caller configures Claude alone, this workflow completes judging,
  version decision, and handoff without a saved Codex login.

### Version decision

The version follows deterministically from the classification and the
baseline's version:

| Classification | Baseline 1.0.0 or later | Baseline below 1.0.0 |
| -------------- | ----------------------- | -------------------- |
| `major`        | next major              | next minor           |
| `minor`        | next minor              | next minor           |
| `patch`        | next patch              | next patch           |
| `none`         | no release              | no release           |

- 1.0.0 is reached only through a stated version.
- The workflow never decides or hands over a version at or below the
  baseline's, or one the project's record already holds.

### Stated version

- A maintainer can request a release at a stated version. It must be a stable
  semantic version, higher than the baseline's and not yet used.
- The stated version replaces the judged one. The judge is asked only for a
  summary; every unsuccessful summary attempt and its reason remain visible in
  the run (without disclosing credentials), and an absent summary does not
  prevent this workflow from handing over the stated version and deterministic
  commit-list notes.

### First release

- For a project with no completed release, this workflow hands the project's
  build and publication the version the caller declares, with no judgment of a
  version step.
- Its release notes list every commit reachable from the captured commit, with
  an AI summary when a provider can produce one; every unsuccessful summary
  attempt and its reason remain visible in the run (without disclosing
  credentials), and an absent summary does not prevent this workflow from
  handing over the declared version and deterministic commit-list notes.

### Dry run

- A dry run judges, decides the version and hands over the version, the
  captured commit and the release notes exactly as a release would, together
  with a dry-run signal.

### Handoff

- The run hands the project's build and publication the decided version, the
  captured commit and the release notes, in the same run.
- The release notes carry the AI summary, when there is one, and every commit in
  the interval with its subject, and disclose no caller-supplied or dynamically
  refreshed credentials. A summary never shortens that list.

### Execution

- Every stage of this workflow runs on a GitHub-hosted runner.
- Runs of this workflow — release runs and Codex seed/reseed runs alike —
  execute only on the default branch from trusted triggers (such as schedule,
  push to the default branch, or manual dispatch), excluding pull-request and
  other untrusted external triggers. An invocation from a non-default branch or
  an untrusted trigger fails closed visibly with a reason without invoking any
  AI provider, accessing saved provider credentials, or handing over a version.

## Allowed values

- Classification: `none` (no functional or public-contract change), `patch`
  (a compatible fix), `minor` (a compatible addition or deprecation), `major`
  (a backward-incompatible change to public behavior).
- Providers: Claude, Codex.

## Use cases

### UC-JR1: A maintainer releases what changed, at the version it warrants

```gherkin
Given a maintainer's project calls the shared release workflow and has a completed release
And its default branch has changed since that release
When a release run starts
Then an AI judges the change since that release
And the version follows from that judgment and the last release's version
And the project's build and publication receive that version, the judged commit and its release notes in the same run
```

### UC-JR2: A change that warrants no release hands over no version

```gherkin
Given a maintainer's project has no functional or public-contract change since its last completed release
When a release run starts
Then the workflow finishes successfully without handing over a version
And it states that the change warranted no release
```

### UC-JR3: An AI that cannot judge hands over to the next

```gherkin
Given a maintainer's project configures more than one AI provider
And the first provider cannot judge, whether from exhausted quota, an error or an invalid report
When a release run starts
Then the next provider judges the change
And the first provider's failure and its reason remain visible in the run
```

### UC-JR4: Without a valid judgment no version is handed over

```gherkin
Given no provider a maintainer's project configures returns a valid, complete judgment
When a release run starts
Then no version is handed to the project's build and publication
And the workflow fails, showing each provider's reason
```

### UC-JR5: A project makes its first release

```gherkin
Given a maintainer's project calls the shared release workflow and has never released
When its first release run starts
Then the project's build and publication receive the version the project currently declares
And its release notes list every commit reachable from the released commit
```

### UC-JR6: A maintainer releases a version they choose

```gherkin
Given a maintainer states a version higher than their project's last release and not yet used
When they request a release at that version
Then the project's build and publication receive that version
And the release notes list every commit since the last release
```

### UC-JR7: A dry run shows what would be released

```gherkin
Given a maintainer's project has changes since its last completed release
When the maintainer requests a dry run
Then they see the judgment and the version it leads to
And the project's build and publication receive that version, the judged commit and the release notes together with a dry-run signal
```

### UC-JR8: A run with nothing new asks no AI

```gherkin
Given a maintainer's project has no commit since its last completed release
When a judged release run starts without a stated version
Then no AI provider is asked to judge
And the workflow finishes successfully without handing over a version, stating that there is nothing new
```

### UC-JR9: A maintainer sets up Codex as a fallback judge

```gherkin
Given a maintainer's project releases through the shared release workflow
When the maintainer seeds Codex's subscription login through the workflow
Then later release runs can fall back to Codex
And each run in which Codex judges leaves its refreshed login for the next run
```

## Known caveats

- The classification is a model's assessment of the change. Nothing checks it
  against the project's published interface independently; a project that needs
  a different version states it.
