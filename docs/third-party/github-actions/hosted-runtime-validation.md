---
description: GitHub-hosted Ubuntu VM runner isolation, passwordless sudo, AppArmor unprivileged userns restrictions affecting Bubblewrap, and ubuntu-slim limitations.
---

# GitHub-hosted Ubuntu runtime characteristics

Standard GitHub-hosted Ubuntu runners (`ubuntu-latest`, currently
`ubuntu-24.04`) provision a fresh virtual machine per job and decommission it
when the job exits.

## Privileges and isolation

- Standard Ubuntu VM runners include passwordless `sudo` for the `runner` user
  and full `systemd`/AppArmor support inside the ephemeral job VM.
- `ubuntu-slim` runs in an unprivileged container on a shared host without VM
  administrative capabilities; it cannot install or load AppArmor profiles for
  Bubblewrap sandboxing.

## Ubuntu 24.04 AppArmor and Bubblewrap (`bwrap`)

Ubuntu 24.04 enables `kernel.apparmor_restrict_unprivileged_userns = 1` by
default, causing unprivileged `bwrap` invocations (such as Codex CLI's Linux
sandbox) to fail with `bwrap: setting up uid map: Permission denied` or
`Operation not permitted` unless a scoped AppArmor profile grants `userns` to
`/usr/bin/bwrap` (for example, installing `bubblewrap`, `apparmor-profiles`,
and `apparmor-utils` and loading
`/usr/share/apparmor/extra-profiles/bwrap-userns-restrict` into
`/etc/apparmor.d/bwrap-userns-restrict` with `apparmor_parser -r`, or an
equivalent scoped profile for `/usr/bin/bwrap` when the extra profile path
differs). Disabling `kernel.apparmor_restrict_unprivileged_userns` globally
weakens host isolation unnecessarily when a scoped `/usr/bin/bwrap` profile
works.

## Sources

- https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
