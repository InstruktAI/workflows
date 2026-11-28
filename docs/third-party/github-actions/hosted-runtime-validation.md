---
description: GitHub-hosted Ubuntu VM runner isolation, passwordless sudo, Ubuntu 24.04 AppArmor unprivileged userns restrictions for Bubblewrap, and ubuntu-slim limitations.
---

# GitHub-hosted Ubuntu runtime characteristics

Standard GitHub-hosted Ubuntu runners (`ubuntu-latest`, currently
`ubuntu-24.04`) provision a fresh virtual machine per job and decommission it
when the job exits.

## Privileges and isolation

- Standard Ubuntu VM runners include passwordless `sudo` for the `runner` user
  and full `systemd`/AppArmor support inside the ephemeral job VM.
- `ubuntu-slim` runs in an unprivileged container on a shared host without VM
  administrative capabilities and cannot install or load AppArmor profiles.

## Ubuntu 24.04 AppArmor and Bubblewrap (`bwrap`)

Ubuntu 24.04 enables `kernel.apparmor_restrict_unprivileged_userns = 1` by
default, blocking unprivileged `bwrap` user-namespace creation (`bwrap: setting
up uid map: Permission denied` or `Operation not permitted`) unless a scoped
AppArmor profile grants `userns` to `/usr/bin/bwrap`. On Ubuntu 24.04,
installing `bubblewrap`, `apparmor-profiles`, and `apparmor-utils` provides
`/usr/share/apparmor/extra-profiles/bwrap-userns-restrict`, which can be
installed to `/etc/apparmor.d/bwrap-userns-restrict` and loaded via
`apparmor_parser -r`. Alternatively, `sysctl -w
kernel.apparmor_restrict_unprivileged_userns=0` lifts the restriction across
the entire VM.

## Sources

- https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
