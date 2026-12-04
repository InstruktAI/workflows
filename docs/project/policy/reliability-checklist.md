---
description: Diff-triggered live verification checks for workflows born solely from confirmed real occurrences with auditable evidence, governed by sdlc/policy/live-verification.
---

# Reliability Checklist — Policy

## Rules

Project fill for the `project/<project>/policy/reliability-checklist` extension
point declared by `sdlc/procedure/lifecycle/work/verify`. Semantic diff-trigger
evaluation and Promote -> Automate -> Prune maintenance follow
`sdlc/policy/live-verification`.

<!-- planned-change:layer2-trigger-workflow-sender-identity -->
| Semantic Diff Trigger | Mandatory Live Check | Originating Real Occurrence |
| --- | --- | --- |
| Diff adds or alters a workflow's `on:` triggers, or adds or alters a job that runs a third-party action or calls a reusable workflow | For every job the diff adds or alters, and every job of a workflow whose `on:` the diff alters, list each event able to start it (a job of a reusable workflow runs under its caller's event) and confirm, per event, that the job's `if:` skips it or that every third-party action the job runs, directly or through the reusable workflow it calls, accepts that event at its pinned ref. A `pull_request` run is evidence only for the `pull_request` path, never for `push`, `schedule` or any other event path | Issue [#18](https://github.com/InstruktAI/workflows/issues/18) and its escape-assessment (`trigger-added`): at `f49bed4` through `04689c8`, `self-test-dep-pr-review` started its model jobs on `push` to main as well as on `pull_request`, and the `anthropics/claude-code-action` pinned there failed them with `Unsupported event type: push`, so every pull_request run passed while every push run on main failed ([42082966456](https://github.com/InstruktAI/workflows/actions/runs/42082966456), [42260322810](https://github.com/InstruktAI/workflows/actions/runs/42260322810), [42281537769](https://github.com/InstruktAI/workflows/actions/runs/42281537769), [44231671484](https://github.com/InstruktAI/workflows/actions/runs/44231671484), [45063700053](https://github.com/InstruktAI/workflows/actions/runs/45063700053), [45709075580](https://github.com/InstruktAI/workflows/actions/runs/45709075580)) |
<!-- change:layer2-trigger-workflow-sender-identity -->
| Semantic Diff Trigger | Mandatory Live Check | Originating Real Occurrence |
| --- | --- | --- |
| Diff adds or alters a workflow's `on:` triggers, or adds or alters a job that runs a third-party action or calls a reusable workflow | For every job the diff adds or alters, and every job of a workflow whose `on:` the diff alters, list each event able to start it (a job of a reusable workflow runs under its caller's event) and confirm, per event, that the job's `if:` skips it or that every third-party action the job runs, directly or through the reusable workflow it calls, accepts that event at its pinned ref. A `pull_request` run is evidence only for the `pull_request` path, never for `push`, `schedule` or any other event path | Issue [#18](https://github.com/InstruktAI/workflows/issues/18) and its escape-assessment (`trigger-added`): at `f49bed4` through `04689c8`, `self-test-dep-pr-review` started its model jobs on `push` to main as well as on `pull_request`, and the `anthropics/claude-code-action` pinned there failed them with `Unsupported event type: push`, so every pull_request run passed while every push run on main failed ([42082966456](https://github.com/InstruktAI/workflows/actions/runs/42082966456), [42260322810](https://github.com/InstruktAI/workflows/actions/runs/42260322810), [42281537769](https://github.com/InstruktAI/workflows/actions/runs/42281537769), [44231671484](https://github.com/InstruktAI/workflows/actions/runs/44231671484), [45063700053](https://github.com/InstruktAI/workflows/actions/runs/45063700053), [45709075580](https://github.com/InstruktAI/workflows/actions/runs/45709075580)) |
| Diff changes which identity opens or pushes to pull requests, or adds or alters a job whose action or step gates on the event sender | For every job such an identity can start, and every job the diff adds or alters whose action or step gates on the event sender, list each sender able to start it and confirm, per sender, that the job is skipped for it or that every sender gate the job runs, directly or through the reusable workflow it calls, admits it at its pinned ref; confirm the workflow states any sender condition it enforces. A run sent by one identity is evidence only for that sender, never for another | Issue [#21](https://github.com/InstruktAI/workflows/issues/21) (todo `fix-dep-pr-review-selftest-red-on-bot-prs`): `self-test-dep-pr-review` admitted its model jobs by event and token, and the `dep-pr-review.yml` that `time-fix` calls admitted it by fixture inputs, while `anthropics/claude-code-action@d535f5172dec02b204866b393d6b20b9b2aaf98d`, run with `allowed_bots: renovate`, gated on the event sender. On PR #20, opened by the `instruktai-author` app, run [46328364522](https://github.com/InstruktAI/workflows/actions/runs/46328364522) (`pull_request`, sent by `instruktai-author[bot]`) failed in `sandbox-probe` and `time-fix / code review (model)` with `Workflow initiated by non-human actor: instruktai-author (type: Bot)`, while run [46330485050](https://github.com/InstruktAI/workflows/actions/runs/46330485050) on the same PR, sent by a User, passed |
<!-- /planned-change:layer2-trigger-workflow-sender-identity -->

## Rationale

Each entry captures a failure mode that escaped review and pre-merge CI in real
use and pins it to an auditable source occurrence, so live verification
concentrates on proven regression surfaces. Candidate CI runs only the
`pull_request` path, so an action that rejects another event a job can start
on first fails on main unless review and verification account for that event.

<!-- planned:layer2-trigger-workflow-sender-identity -->
A candidate run is sent by whoever opened or pushed to its pull request, so a
step that gates on the event sender first fails for a new identity on that
identity's own pull request unless review and verification account for every
sender able to start the job.
<!-- /planned:layer2-trigger-workflow-sender-identity -->

## Scope

All candidate changes in the `workflows` repository evaluated by build review
and live verification.

## Enforcement

`verifier` evaluates this checklist against the candidate diff during
`sdlc/procedure/lifecycle/work/verify`. `todo-orchestrator` and `build-reviewer`
verify that every entry cites an inspectable real occurrence and obeys
`sdlc/policy/live-verification`.

## Exceptions

- Tier 0 changes skip live execution.

## See Also

- sdlc/policy/live-verification
- sdlc/procedure/lifecycle/work/verify
