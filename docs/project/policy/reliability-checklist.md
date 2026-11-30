---
description: Diff-triggered live verification checks for workflows born solely from confirmed real occurrences with auditable evidence, governed by sdlc/policy/live-verification.
delivered_by: [layer2-trigger-workflow-event-paths]
---

# Reliability Checklist — Policy

## Rules

Project fill for the `project/<project>/policy/reliability-checklist` extension
point declared by `sdlc/procedure/lifecycle/work/verify`. Semantic diff-trigger
evaluation and Promote -> Automate -> Prune maintenance follow
`sdlc/policy/live-verification`.

| Semantic Diff Trigger | Mandatory Live Check | Originating Real Occurrence |
| --- | --- | --- |
| Diff adds or alters a workflow's `on:` triggers, or adds or alters a job that runs a third-party action or calls a reusable workflow | For every job the diff adds or alters, and every job of a workflow whose `on:` the diff alters, list each event able to start it (a job of a reusable workflow runs under its caller's event) and confirm, per event, that the job's `if:` skips it or that every third-party action the job runs, directly or through the reusable workflow it calls, accepts that event at its pinned ref. A `pull_request` run is evidence only for the `pull_request` path, never for `push`, `schedule` or any other event path; an event path that cannot run before merge stays an open live check on its first run on main after integration | Issue [#18](https://github.com/InstruktAI/workflows/issues/18) and its escape-assessment (`trigger-added`): `self-test-dep-pr-review` triggers on `pull_request`, `push` (main) and `workflow_dispatch`; its pinned `anthropics/claude-code-action` rejects `push` (`Unsupported event type: push`), so every pull_request run passed while push runs on main failed from `f49bed4` through `04689c8` ([42082966456](https://github.com/InstruktAI/workflows/actions/runs/42082966456), [42260322810](https://github.com/InstruktAI/workflows/actions/runs/42260322810), [42281537769](https://github.com/InstruktAI/workflows/actions/runs/42281537769), [44231671484](https://github.com/InstruktAI/workflows/actions/runs/44231671484), [45063700053](https://github.com/InstruktAI/workflows/actions/runs/45063700053), [45709075580](https://github.com/InstruktAI/workflows/actions/runs/45709075580)) |

## Rationale

Each entry captures a failure mode that escaped review and pre-merge CI in real
use and pins it to an auditable source occurrence, so live verification
concentrates on proven regression surfaces. Candidate CI runs only the
`pull_request` path, so an action that rejects another event a job can start
on first fails on main unless review and verification account for that event.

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
