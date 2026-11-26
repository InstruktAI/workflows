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

This context decides whether a judgment is valid, which provider judges, which
version a run hands over, and what it hands to the project. Building,
publishing, recording a completed release and starting a run are the project's,
under `sdlc/policy/ci-pipeline-conventions` (Shared workflows).

## Canonical fields

### Interval and baseline

- A run captures one revision of the default branch when it starts. The
  judgment, the version and the handoff all concern that revision, whatever
  lands on the branch while the run is under way.
- The baseline is the project's last completed release, as the project's own
  record of completed releases holds it. The project's publication writes that
  record; this workflow reads it, as the baseline and as the versions already
  used.

### Judgment

- The judge assesses the actual change between the baseline and the captured
  revision. Commit messages guide where it looks; they do not decide the
  classification.
- A judgment states a classification, whether the assessment completed, and a
  summary of the change for the project's users.
- A missing, malformed or incomplete report, or one with a classification
  outside the allowed values, is not a judgment. Only a valid, complete
  judgment decides a version.
- The judge can read the interval only. Nothing it holds changes the repository
  or publishes, and its report is validated before any later stage uses it.

### Providers and failover

- The project configures an ordered list of providers and passes each
  provider's credential. Claude, on its long-lived subscription token, and
  Codex are supported; Claude judges first and Codex second unless the project
  orders them otherwise.
- A provider that does not return a valid judgment, for any reason, including
  exhausted quota, an execution error or an invalid report, is unsuccessful,
  and the next provider in the list judges.
- Every unsuccessful attempt remains visible in the run with its reason, also
  when a later provider succeeds.
- A valid judgment of `none` ends the assessment; no further provider is asked.
- When no provider returns a valid judgment, the workflow hands over no
  version and fails.
- A run uses Claude's credential as the project passes it and stores nothing of
  it back for a later run.

### Version decision

The version follows deterministically from the classification and the
baseline's version:

| Classification | Baseline 1.0.0 or later | Baseline below 1.0.0 |
| -------------- | ----------------------- | -------------------- |
| `minor`        | next minor              | next minor           |
| `patch`        | next patch              | next patch           |
| `none`         | no release              | no release           |

- From 1.0.0, a `major` classification takes the next major.
- The workflow never decides or hands over a version at or below the
  baseline's, or one the project's record already holds.

### Stated version

- A maintainer can request a release at a stated version. It must be a stable
  semantic version, higher than the baseline's and not yet used.
- The stated version replaces the judged one. The judge is asked only for a
  summary, and a missing summary does not hold the release back.

### First release

- A project with no completed release hands its build and publication the
  version it currently declares, with no judgment of a version step.

### Dry run

- A dry run judges, decides the version and hands over the version, the
  captured revision and the release notes exactly as a release would, together
  with a dry-run signal.

### Handoff

- The run hands the project's build and publication the decided version, the
  captured revision and the release notes, in the same run.
- The release notes carry the judgment's summary, when there is one, and every
  commit in the interval with its subject. A summary never shortens that list.

### Execution

- Every stage of this workflow runs on a GitHub-hosted runner.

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
And the project's build and publication receive that version, the judged revision and its release notes in the same run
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
And the project's build and publication receive that version, the judged revision and the release notes together with a dry-run signal
```

## Known caveats

- The classification is a model's assessment of the change. Nothing checks it
  against the project's published interface independently; a project that needs
  a different version states it.
- Below 1.0.0, the version a `major` classification leads to is not yet
  specified.
