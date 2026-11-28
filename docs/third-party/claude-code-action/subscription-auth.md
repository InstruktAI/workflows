---
description: anthropics/claude-code-action subscription authentication, CLI tool confinement, structured output, display_report vs track_progress, actor checks, and Git credential behavior.
---

# Claude Code Action subscription authentication

Anthropic's official GitHub Action (`anthropics/claude-code-action`) supports
subscription authentication via a long-lived OAuth token generated locally with
`claude setup-token` and supplied through the `claude_code_oauth_token` input
(conventionally stored in `CLAUDE_CODE_OAUTH_TOKEN`). Subscription auth requires
no post-run credential write-back. GitHub repository authorization
(`github_token`) is separate from model authentication.

## Automation mode, reporting, tools, and structured output

- **Prompt-driven execution:** Providing the `prompt` input runs the action in
  agent/automation mode on triggers including `schedule`, `push`,
  `workflow_dispatch`, `pull_request`, and `workflow_call`, without requiring an
  interactive `@claude` mention.
- **`display_report` vs. `track_progress`:** `display_report` (default `true`)
  controls whether the action writes its final report to
  `$GITHUB_STEP_SUMMARY`. `track_progress` (default `false`) controls whether
  the action enters tag mode and posts live tracking comments on supported PR
  and issue events; in prompt mode, tracking comments are off by default unless
  `track_progress: true` is set.
- **Tool and read confinement:** Passing `claude_args` forwards CLI flags such
  as `--max-turns`, `--tools "Read,Glob,Grep"` (restricts which built-in tools
  exist), `--allowedTools "Read,Glob,Grep"`, `--disallowedTools "mcp__*"`,
  `--setting-sources user`, and `--json-schema '<schema>'`. The `settings`
  input is written to `~/.claude/settings.json`, where
  `permissions.blockReadsOutsideWorkingDirectories: true` and `deny` rules
  (`Bash`, `Edit`, `Write`, `WebFetch`, `WebSearch`, `Read(./.git/**)`,
  `Read(./.git)`) restrict tool operations.
- **Structured output:** When `--json-schema` is supplied, the action exposes
  the model's JSON result on the step output `structured_output`. The action
  does not enforce caller-specific invariants on `structured_output`.

## Actor validation (`checkHumanActor`)

`src/github/validation/actor.ts` checks `github.actor` via the GitHub Users API
and rejects non-`"User"` actors (such as bots or GitHub Apps) unless matched by
the `allowed_bots` input (comma-separated bot logins without `[bot]`, or `"*"`
to permit any bot actor). On `schedule`, `push`, and `workflow_dispatch` runs
whose attributed actor is a bot or app, an unset `allowed_bots` input causes
the action to reject the run before model execution.

## GitHub credential side effects

During setup, the action requires a Git repository in the working directory and
configures `origin` with the job's `github_token` (or a Git credential helper),
overwriting `actions/checkout`'s `persist-credentials: false`.

## Limits

- Secret presence does not verify subscription validity or remaining quota.
- Claude Code documentation describes `permissions.deny` path rules for `Glob`
  and `Grep` as best-effort.
- Action internals (`actor.ts`, `git-config.ts`, `setup-claude-code-settings.ts`)
  are version-specific.

## Sources

- https://code.claude.com/docs/en/github-actions
- https://code.claude.com/docs/en/authentication#generate-a-long-lived-token
- https://code.claude.com/docs/en/cli-reference
- https://code.claude.com/docs/en/permissions
- https://github.com/anthropics/claude-code-action/blob/main/action.yml
- https://github.com/anthropics/claude-code-action/blob/main/docs/usage.md
