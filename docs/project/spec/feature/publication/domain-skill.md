---
description: A repository that owns a documentation domain checks its skill before merge, publishes it to its default branch after merge, and releases it as a versioned plugin through shared workflows; Instrukt decides the skill's content and version.
delivered_by: [publish-domain-skills]
---

# Domain Skill — Spec

## What it is

Three shared workflows a repository calls to turn the documentation domains it
owns into installable skills: `domain-skill-check.yml` before merge,
`domain-skill.yml` after merge, and `domain-skill-release.yml` when a maintainer
releases. The released Instrukt renderer decides which documents a skill holds,
which stay out, whether references are valid and which version follows. This
context decides whether a run may write, which paths it may write, and how a
published skill becomes a versioned plugin.

## Canonical fields

### Repository admission

- The called workflow fixes the kind of repository. Files left from a company
  or legacy layout never redirect a domain run.
- The repository's committed `instrukt.yaml` does not declare a company
  repository, and at least one domain position exists. Anything else is
  refused.

### Check

- The check runs on any trigger with read-only access and holds no credential.
- Its verdict is the renderer's own validation of the skills, the same verdict
  publication applies. It does not judge the repository's other documents.
- Committed skill output may lag behind the sources on a branch; that is not a
  finding.

### Publication

- A run writes only when a push or a manual dispatch started it on the
  repository's default branch. Every other run is refused before any writing
  credential is requested.
- The writer is the repository's dedicated GitHub App. A run without the App's
  credentials is refused; the job's own token is never used instead and can only
  read.
- Writable paths are the skill folder of each domain position present in the
  sources, opted-out positions included, and the plugin catalog. A change
  anywhere else stops the run before it commits.
- A renamed or deleted domain leaves its former skill folder and catalog entry
  in place. The repository's maintainer removes them through a reviewed change.
- When the default branch moves during a run, the run renders the new state
  again instead of overwriting it.
- Every successful run reports whether it published, the default-branch commit
  that holds the published skills, and each skill's version.

### Release

- Only a manual dispatch on the default branch releases. Publishing a skill
  never creates a release.
- The version is the one the catalog holds for the skill; the tag is
  `v<version>`.
- The tag's commit is a child of the default-branch commit. It adds
  `plugins/<name>/`, holding the published skill unchanged and a manifest with
  the catalog entry's name, version and description. The default branch does
  not receive it.
- The release carries that plugin folder as `<name>-plugin-v<version>.zip`.
- A release is refused while the committed skill lags behind its sources, and
  when the version is already released. A tag never moves. A tag that an
  interrupted run left without a release is completed only when its plugin is
  identical.

### Company publication

- Company publication keeps its own workflows, repository detection, inputs and
  output paths.

## Use cases

### UC-DS1: A maintainer checks proposed domain knowledge before merging it

```gherkin
Given a maintainer's repository owns a domain whose published skill is current
And a proposed change edits the domain and another proposed change adds a reference the skill cannot carry
When each proposed change is checked
Then the first change passes even though the committed skill does not yet show it
And the second change is refused with the invalid reference named
And neither check changes the repository
```

### UC-DS2: A maintainer publishes reviewed domain knowledge

```gherkin
Given a maintainer's repository owns a domain with a document kept local, a skill written by hand and an earlier plugin version
When the reviewed domain is published to the default branch
And it is published again without a change
And it is published again after a source document changed
Then the default branch holds the domain's skill without the local document, continuing from the earlier version
And the second publication adds nothing
And the third publication raises the version once and carries the changed text
And only the domain's skill and the plugin catalog changed, leaving the skill written by hand as it was
```

### UC-DS3: A maintainer releases a published skill for existing catalogs

```gherkin
Given a maintainer's repository holds a published domain skill
When the maintainer releases that skill
Then the version's tag holds a plugin folder with the published skill unchanged and a manifest carrying that version
And an archive of the same plugin is ready for the release
And the default branch is unchanged
```

## Known caveats

- Tags carry the version alone, so a repository that releases more than one
  domain cannot release two skills at the same version.
- Without a stable Instrukt release, runs resolve the current edge release. A
  new edge release can change rendered output without a source change; the next
  publication carries it, and a release waits for that publication.
- The renderer decides the catalog entry, including the folder it installs. With
  an entry whose source is the repository root, installing from the repository's
  own catalog copies every file, documents kept local included. The skill folder
  and a release's plugin folder never hold them.
- Existing releases are recorded by GitHub. The workflow reads no other record
  of released versions.

## See Also

- [project/workflows/spec/domain/publication](../../domain/publication.md)
- general/policy/commits
- sdlc/policy/ci-pipeline-conventions
