---
description: A project releases its default branch through one shared workflow; Claude judges the change since the last release, the version follows from that judgment, and the project's own build and publication receive the version and complete release notes in the same run.
delivered_by:
  - intelligence-operated-release
---

# Judged Release — Spec

## What it is

A shared release workflow that a project calls from its own workflow to release
its default branch. Claude judges what changed since the project's last
completed release and writes a user-facing summary, the version follows from
that judgment and the last release's version, and the project's own build and
publication receive that version, the captured commit, and complete release
notes in the same run. When Claude is unavailable or a maintainer chooses an
explicit milestone (such as `1.0.0`), a maintainer or a local AI acting for them
can dispatch the release with a mandatory explicit version and summary pair,
skipping Claude and handing over a complete release in the same run. No release
ever hands over without a summary.

This context decides whether a run's branch, trigger, and explicit-release
inputs are permitted, whether Claude's judgment or summary is valid, which
version a run hands over, and what it hands to the project. Building,
publishing, recording a completed release, starting trusted default-branch
runs, passing the Claude subscription token, and queuing runs are the project's,
under `sdlc/policy/ci-pipeline-conventions` (Shared workflows).

## Canonical fields

### Interval and baseline

- A run judges, versions, and hands over the commit the caller's run was started
  for: the commit the caller's earlier jobs checked. It never moves to a newer
  commit that lands on the default branch while the run is under way.
- The baseline is the project's last completed release, as the project's own
  record of completed releases holds it. The project's publication writes that
  record; this workflow reads it, as the baseline and as the versions already
  used.
- In an automatic judged run, when the captured commit is the baseline's commit,
  Claude is not invoked: the workflow finishes successfully without handing over
  a version and states that there is nothing new.

### Judgment

- Claude assesses the actual change between the baseline and the captured
  commit. It inspects the interval with bounded, read-only repository tools and
  traces the change's effect on public behavior through the code. Commit
  messages guide where it looks; they do not decide the classification.
- A judgment states a classification, whether the assessment completed, and —
  for any releasing classification — a non-blank user-facing summary of the
  change for the project's users.
- A missing, malformed, or incomplete report, a classification outside the
  allowed values, or a releasing classification without a non-blank summary is
  not a valid judgment. Only a valid, complete judgment decides a version.
- Claude's tools read the repository only. Nothing it holds changes the
  repository or publishes, and its report is validated before any later stage
  uses it.

### AI provider and authentication

- Claude is the sole AI provider for automatic judging and summarization.
- Claude runs on subscription auth using only the long-lived subscription token
  the project passes; no paid API keys are used, no per-repository environment
  setup is required, and a run stores nothing of the credential back for a later
  run.
- A valid judgment of `none` ends the assessment successfully without handing
  over a version and states why.
- When Claude does not return a valid, complete judgment (on an automatic judged
  run) or a valid non-blank summary (on an automatic first release) — for any
  reason, including exhausted quota, an execution error, or an invalid or
  incomplete report — the workflow hands over no version and fails visibly with
  the reason, without disclosing caller-supplied credentials.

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

### Stated version and summary

- A maintainer, or a local AI acting for them, can request a release at a stated
  version together with a non-blank user-facing summary.
- Stated version and summary are a mandatory pair:
  - Supplying a stated version without a non-blank summary fails immediately at
    admission — without invoking Claude, accessing provider credentials, or
    handing over a version — with a clear error stating that a summary is
    mandatory when a version is specified.
  - Supplying a summary without a stated version fails immediately at admission
    — without invoking Claude, accessing provider credentials, or handing over a
    version — with a clear error stating that a version is mandatory when a
    summary is specified.
- When both a stated version and a non-blank summary are supplied, the workflow
  skips Claude altogether, verifies that the stated version is a stable semantic
  version higher than the baseline (when one exists) and not yet used, combines
  the supplied summary with every commit in the interval (or every commit
  reachable from the captured commit when no baseline exists), and hands the
  release over in the same run.

### First release

- For a project with no completed release, an automatic first run (neither
  stated version nor summary supplied) hands the project's build and publication
  the version the caller declares — provided it is a valid stable semantic
  version not yet used — with no judgment of a version step.
- Claude produces a non-blank user-facing summary of the reachable history; the
  release notes combine that summary with every commit reachable from the
  captured commit.
- If Claude fails to produce a valid non-blank summary, the workflow hands over
  no version and fails visibly with the reason (without disclosing
  caller-supplied credentials); it never hands over a summary-less release.
- When a maintainer or local AI supplies both a stated version and a non-blank
  summary for a project with no completed release, the run follows the stated
  version and summary path above and skips Claude.

### Dry run

- A dry run evaluates the release (automatic judged run, automatic first
  release, or stated version and summary) and hands over the decided version,
  the captured commit, and the complete release notes exactly as a live release
  would, together with a dry-run signal.

### Handoff

- The run hands the project's build and publication the decided version, the
  captured commit, and the complete release notes in the same run.
- Every handed-over release carries a non-blank user-facing summary together
  with every commit in the interval (or reachable from the captured commit on a
  first release) and its subject, in an unbounded full release-notes form (a
  summary never shortens that list) alongside a bounded release-body form
  suitable for size-limited publication surfaces, and discloses no
  caller-supplied credentials.

### Execution

- Every stage of this workflow runs on a GitHub-hosted runner.
- Runs of this workflow execute only on the default branch from trusted triggers
  (such as schedule, push to the default branch, or manual dispatch), excluding
  pull-request and other untrusted external triggers. An invocation from a
  non-default branch or an untrusted trigger fails closed visibly with a reason
  without invoking Claude, accessing provider credentials, or handing over a
  version.

## Allowed values

- Classification: `none` (no functional or public-contract change), `patch`
  (a compatible fix), `minor` (a compatible addition or deprecation), `major`
  (a backward-incompatible change to public behavior).
- Provider: Claude (subscription auth).

## Use cases

### UC-JR1: A maintainer releases what changed, at the version it warrants

```gherkin
Given a maintainer's project calls the shared release workflow and has a completed release
And its default branch has changed since that release
When an automatic release run starts
Then Claude judges the change since that release and writes a user-facing summary
And the version follows from that judgment and the last release's version
And the project's build and publication receive that version, the judged commit and complete release notes carrying that summary and every commit since that release in the same run
```

### UC-JR2: A change that warrants no release hands over no version

```gherkin
Given a maintainer's project has no functional or public-contract change since its last completed release
When an automatic release run starts
Then the workflow finishes successfully without handing over a version
And it states that the change warranted no release
```

### UC-JR4: Without a valid judgment or summary no version is handed over

```gherkin
Given a maintainer's project starts an automatic release run
And Claude does not return a valid, complete judgment (on a judged run) or a valid non-blank summary (on a first release)
When the workflow validates Claude's result
Then no version is handed to the project's build and publication
And the workflow fails, showing the reason
```

### UC-JR5: A project makes its first release

```gherkin
Given a maintainer's project calls the shared release workflow and has never released
When its automatic first release run starts
Then Claude produces a user-facing summary of the reachable history
And the project's build and publication receive the version the project currently declares, the captured commit and complete release notes carrying that summary and every commit reachable from that commit in the same run
```

### UC-JR6: A maintainer releases a version they choose

```gherkin
Given a maintainer, or a local AI acting for them, supplies a stable semantic version higher than the project's last release (when one exists) and not yet used, together with a non-blank summary
When they request a release with that version and summary
Then Claude is not invoked
And the project's build and publication receive that version, the captured commit and complete release notes combining the supplied summary with every commit in the interval in the same run
```

### UC-JR7: A dry run shows what would be released

```gherkin
Given a maintainer's project has changes since its last completed release
When the maintainer requests a dry run
Then they see the judgment and the version it leads to
And the project's build and publication receive that version, the judged commit and the complete release notes together with a dry-run signal
```

### UC-JR8: A run with nothing new asks no AI

```gherkin
Given a maintainer's project has no commit since its last completed release
When an automatic judged release run starts
Then Claude is not invoked
And the workflow finishes successfully without handing over a version, stating that there is nothing new
```

### UC-JR10: An explicit release request without both version and summary fails immediately

```gherkin
Given a maintainer, or a local AI acting for them, supplies a stated version without a non-blank summary, or a summary without a stated version
When they start a release run
Then the workflow fails immediately at admission, naming the missing input
And Claude is not invoked and no version is handed to the project's build and publication
```

## Known caveats

- The classification is a model's assessment of the change. Nothing checks it
  against the project's published interface independently; a project that needs
  a different version states it with a summary.
