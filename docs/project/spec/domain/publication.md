---
description: Canonical domain specification for the workflows publication bounded context — admitting trusted writers, confining generated skill output, and packaging a published domain skill as a versioned plugin, while Instrukt owns the rendering.
delivered_by: [publish-domain-skills]
---

# Publication — Spec

## What it is

The `publication` bounded context runs the released Instrukt renderer in CI for
the repository that calls it, commits the generated output, and packages a
published domain skill for release.

## Canonical fields

### Aggregates

#### SkillPublication

- **Root entity:** `SkillPublication` — one run that renders a repository's
  skills and brings its default branch up to date.
- **Contained entities and value objects:** the repository mode, the verified
  renderer release, the set of writable paths, and the resulting commit and
  versions.
- **Invariants:** `project/workflows/spec/feature/publication/domain-skill`
  states them for domains.
- **Identifier:** `(repository, run_id, run_attempt)`.
- **Lifecycle:** admitted, rendered, confined, then committed or found unchanged.

#### PluginRelease

- **Root entity:** `PluginRelease` — one published skill packaged at one version.
- **Invariants:** `project/workflows/spec/feature/publication/domain-skill`
  states them.
- **Identifier:** `(repository, tag)`.
- **Lifecycle:** packaged, tagged, then released; never changed afterwards.

### Domain events emitted

None.

### Domain events consumed

None. Runs enter through the caller's `workflow_call`.

## Ubiquitous language

- **Repository mode:** whether a run publishes a native company, a legacy
  company or a repository's domains.
- **Writable paths:** the generated paths one run may commit.
- **Plugin tree:** `plugins/<name>/` as the tag of a release holds it.

## Ownership boundary

- **Owns:** selection and verification of the renderer binary, repository mode,
  admission of writing runs, confinement, the publication commit, and the
  plugin tree, tag and archive of a release.
- **Does not own:** document selection, visibility, compression, reference
  validation, skill layout and versions (the Instrukt renderer);
  the caller's triggers, run serialization, GitHub App, rulesets and choice of
  when to release (the calling repository).
- **Published contracts:** the `workflow_call` interfaces of `company-skill.yml`,
  `company-skill-check.yml`, `domain-skill.yml`, `domain-skill-check.yml` and
  `domain-skill-release.yml`.
- **Allowed dependencies:** released Instrukt binaries, over HTTPS with their
  published checksums.
- **Implementation roots:** `scripts/company-skill/` and
  `.github/actions/instrukt-renderer/`.

## Event subjects and origins

This context emits no platform events.

## Use cases

- [project/workflows/spec/feature/publication/domain-skill](../feature/publication/domain-skill.md)

## Governing designs and decisions

- A shared workflow writes generated output to a default branch only through a
  dedicated GitHub App with minimal privileges and refuses every other path
  (`general/policy/commits`).

## Context map position

- **Instrukt publication (inbound)** — `conformist`: this context runs the
  renderer and takes its output and verdicts as they are.
- **Calling repositories (outbound)** — `open-host-service`: one released
  workflow contract for every caller.
- `project/workflows/spec/domain/release` and this context exchange nothing.
