#!/usr/bin/env python3
"""Check, publish and package the skills of the documentation domains a repository owns."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from urllib import parse as url_parse, request as url_request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detect import DetectionError, detect_domains, run_instrukt_commands  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from publish import ATTEMPTS, BOT_EMAIL, BOT_NAME, PublishError, commit_and_push, confined_paths, git, must, setup_branch, skill_version  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from render import CATALOG, Catalog, JsonObject, RenderError  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

MANIFEST_FIELDS = ("name", "version", "description", "author")


class Operation(StrEnum):
    PUBLISH = "publish"
    RELEASE = "release"


# A release reaches every installed catalog, so only a person's dispatch starts one.
TRUSTED_EVENTS: dict[Operation, tuple[str, ...]] = {
    Operation.PUBLISH: ("push", "workflow_dispatch"),
    Operation.RELEASE: ("workflow_dispatch",),
}


@dataclass(frozen=True)
class Publication:
    changed: bool
    commit: str
    skills: dict[str, str]


@dataclass(frozen=True)
class PluginPackage:
    tag: str
    commit: str
    archive: Path


def _read(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = git(root, *args, env=env)
    must(result)
    return result.stdout.strip()


def _instrukt(instrukt_bin: Path, root: Path, *args: str) -> None:
    with tempfile.TemporaryDirectory(prefix="instrukt-home-") as home:
        run_instrukt_commands(instrukt_bin, root, (args,), Path(home))


def _catalog(root: Path) -> Catalog | None:
    path = root / CATALOG
    return Catalog.parse(path.read_text(encoding="utf-8")) if path.is_file() else None


def _write_output(path: Path | None, values: dict[str, str]) -> None:
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in values.items())


def admit(operation: Operation, event: str, ref: str, default_branch: str) -> str:
    """Refuse a writing run unless a trusted event started it on the default branch."""
    if event not in TRUSTED_EVENTS[operation]:
        raise PublishError(f"event '{event}' may not {operation.value}; allowed: {', '.join(TRUSTED_EVENTS[operation])}")
    if not default_branch or ref != f"refs/heads/{default_branch}":
        raise PublishError(f"'{ref}' is not the default branch '{default_branch}'")
    return f"admitted {operation.value} from {event} on {default_branch}"


def require_restore_point(root: Path) -> str:
    """Refuse a repository that verification/seed-sandbox.sh has not prepared for a run."""
    if not _read(root, "ls-remote", "origin", "refs/tags/verify-baseline/*"):
        raise PublishError("this repository holds no verification restore point; call domain-skill.yml")
    return "found the verification restore point"


def writer_email(api_url: str, login: str) -> str:
    """The address that attributes a commit to the GitHub App account `login`."""
    request = url_request.Request(f"{api_url}/users/{url_parse.quote(login)}", headers={"Accept": "application/vnd.github+json", "User-Agent": "InstruktAI-workflows-company-skill"})
    # Unredirected: a redirect to another host must not receive the token.
    request.add_unredirected_header("Authorization", f"Bearer {os.environ.get('GH_TOKEN', '')}")
    try:
        with url_request.urlopen(request, timeout=30) as response:
            account = json.load(response)
    except OSError as error:
        raise PublishError(f"cannot resolve the account id of '{login}': {error}") from error
    if not isinstance(account, dict) or not isinstance(account.get("id"), int):
        raise PublishError(f"cannot resolve the account id of '{login}': the answer holds none")
    return f"{account['id']}+{login}@users.noreply.github.com"


def check(root: Path, instrukt_bin: Path) -> str:
    names = detect_domains(root)
    _instrukt(instrukt_bin, root, "docs", "skills", "--validate")
    return f"validated the skills of {', '.join(names)} without findings"


def publish(root: Path, ref: str, instrukt_bin: Path, name: str, email: str) -> Publication:
    """Render every domain skill and push the generated paths when they changed."""
    branch = setup_branch(root, ref, name, email)
    for attempt in range(1, ATTEMPTS + 1):
        names = detect_domains(root)
        _instrukt(instrukt_bin, root, "docs", "skills")
        paths = confined_paths(root, frozenset({CATALOG}), tuple(f"skills/{domain}/" for domain in names))
        catalog = _catalog(root)
        entries = {domain: catalog.entry(domain) for domain in names} if catalog is not None else {}
        skills = {domain: skill_version(entry, domain) for domain, entry in entries.items() if entry is not None}
        if not paths:
            return Publication(False, _read(root, "rev-parse", "HEAD"), skills)
        must(git(root, "add", "--all", "--", *paths))
        listed = ", ".join(f"{domain} {version}" for domain, version in skills.items()) or "none"
        if commit_and_push(root, branch, attempt, f"chore: publish domain skills ({listed})", clean=True):
            return Publication(True, _read(root, "rev-parse", "HEAD"), skills)
    raise PublishError(f"could not publish the domain skills after {ATTEMPTS} attempts")


def _plugin_commit(root: Path, skill: str, manifest: JsonObject, message: str) -> str:
    """Commit the published skill as a plugin on top of HEAD, leaving index and files alone."""
    folder = f"plugins/{skill}"
    with tempfile.TemporaryDirectory(prefix="plugin-index-") as tmp:
        index, source = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}, Path(tmp) / "plugin.json"
        source.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        blob = _read(root, "hash-object", "-w", "--no-filters", str(source))
        _read(root, "read-tree", "HEAD", env=index)
        _read(root, "rm", "-r", "--cached", "--quiet", "--ignore-unmatch", "--", folder, env=index)
        _read(root, "read-tree", f"--prefix={folder}/skills/{skill}/", f"HEAD:skills/{skill}", env=index)
        _read(root, "update-index", "--add", "--cacheinfo", f"100644,{blob},{folder}/.claude-plugin/plugin.json", env=index)
        tree = _read(root, "write-tree", env=index)
    return _read(root, "commit-tree", tree, "-p", "HEAD", "-m", message)


def package(root: Path, ref: str, skill: str, instrukt_bin: Path, output_dir: Path) -> PluginPackage:
    """Tag the published skill as a versioned plugin and archive it."""
    setup_branch(root, ref)
    if skill not in (names := detect_domains(root)):
        raise PublishError(f"'{skill}' is not a domain of this repository; choose from {', '.join(names)}")
    _instrukt(instrukt_bin, root, "docs", "skills", "--check")
    catalog = _catalog(root)
    entry = catalog.entry(skill) if catalog is not None else None
    if entry is None:
        raise PublishError(f"{CATALOG} lists no skill '{skill}'")
    version = skill_version(entry, skill)
    tag = f"v{version}"
    commit = _plugin_commit(root, skill, {key: entry[key] for key in MANIFEST_FIELDS if key in entry}, f"chore: package {skill} plugin {version}")
    if _read(root, "ls-remote", "origin", f"refs/tags/{tag}"):
        # A run that stopped between tag and release is completed; anything else keeps its tag.
        must(git(root, "fetch", "--quiet", "--depth=1", "origin", f"refs/tags/{tag}"))
        tagged, plugin = _read(root, "rev-parse", "FETCH_HEAD^{commit}"), f"plugins/{skill}"
        existing = git(root, "rev-parse", "--verify", "--quiet", f"{tagged}:{plugin}")
        if existing.stdout.strip() != _read(root, "rev-parse", f"{commit}:{plugin}"):
            raise PublishError(f"tag {tag} already exists and holds another plugin; publish a new version")
        commit = tagged
    else:
        must(git(root, "push", "origin", f"{commit}:refs/tags/{tag}"))
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"{skill}-plugin-{tag}.zip"
    must(git(root, "archive", "--format=zip", f"--prefix={skill}/", f"--output={archive}", f"{commit}:plugins/{skill}"))
    return PluginPackage(tag, commit, archive)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    adm, res, wri, chk, pub, pkg = (sub.add_parser(name) for name in ("admit", "require-restore-point", "writer", "check", "publish", "package"))
    adm.add_argument("--operation", type=Operation, choices=list(Operation), required=True)
    for flag in ("--event", "--ref", "--default-branch"):
        adm.add_argument(flag, required=True)
    for command in (res, chk, pub, pkg):
        command.add_argument("--root", type=Path, required=True)
    for command in (chk, pub, pkg):
        command.add_argument("--instrukt-bin", type=Path, required=True)
    for flag in ("--api-url", "--login"):
        wri.add_argument(flag, required=True)
    for command in (pub, pkg):
        command.add_argument("--ref", required=True)
    for command in (wri, pub, pkg):
        command.add_argument("--github-output", type=Path, default=None)
    pub.add_argument("--committer-name", default=BOT_NAME)
    pub.add_argument("--committer-email", default=BOT_EMAIL)
    pkg.add_argument("--skill", required=True)
    pkg.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "admit":
            print(admit(args.operation, args.event, args.ref, args.default_branch))
            return 0
        if args.command == "require-restore-point":
            print(require_restore_point(args.root.resolve()))
            return 0
        if args.command == "writer":
            email = writer_email(args.api_url, args.login)
            _write_output(args.github_output, {"name": args.login, "email": email})
            print(f"commits as {args.login} <{email}>")
            return 0
        root, instrukt_bin = args.root.resolve(), args.instrukt_bin.resolve()
        if args.command == "check":
            print(check(root, instrukt_bin))
        elif args.command == "publish":
            done = publish(root, args.ref, instrukt_bin, args.committer_name, args.committer_email)
            _write_output(args.github_output, {"changed": str(done.changed).lower(), "commit": done.commit, "skills": json.dumps(done.skills)})
            print(f"{'published' if done.changed else 'unchanged'} at {done.commit}: {json.dumps(done.skills)}")
        else:
            packed = package(root, args.ref, args.skill, instrukt_bin, args.output_dir.resolve())
            _write_output(args.github_output, {"tag": packed.tag, "commit": packed.commit, "archive": str(packed.archive)})
            print(f"packaged {args.skill} as {packed.tag} at {packed.commit}")
    except (DetectionError, RenderError, PublishError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
