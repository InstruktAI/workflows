#!/usr/bin/env python3
"""Render a company's knowledge in its checkout and push the result when it changed."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detect import DetectionError, RepoMode, detect_repo, resolve_repo, run_instrukt_commands  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from render import CATALOG, ENTRYPOINT, Catalog, JsonObject, RenderError, manifest_version, render_into, resolve_repository_name, resolve_slug  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

ATTEMPTS = 3
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class PublishError(Exception):
    pass


def git(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    # git has no Python API in the standard library; workflow scripts run under python3 -I.
    return subprocess.run(["git", *args], cwd=root, env={**os.environ, **(env or {})}, capture_output=True, text=True)


def must(result: subprocess.CompletedProcess[str]) -> None:
    if result.returncode != 0:
        raise PublishError(f"git {' '.join(result.args[1:])} failed: {result.stderr.strip()}")


def branch_of(ref: str) -> str:
    if not ref.startswith("refs/heads/"):
        raise PublishError(f"publishing needs a branch; {ref} is not one")
    return ref.removeprefix("refs/heads/")


def setup_branch(root: Path, ref: str, name: str = BOT_NAME, email: str = BOT_EMAIL) -> str:
    branch = branch_of(ref)
    must(git(root, "config", "user.name", name))
    must(git(root, "config", "user.email", email))
    return branch


def confined_paths(root: Path, files: frozenset[str], folders: tuple[str, ...]) -> list[str]:
    """Every changed path, refusing any outside the given files and folders."""
    status = git(root, "status", "--porcelain=v1", "-z", "-uall")
    must(status)
    tokens, paths = iter(status.stdout.split("\0")), []
    for entry in tokens:
        if entry:
            paths.append(entry[3:])
            if ("R" in entry[:2] or "C" in entry[:2]) and (orig := next(tokens, "")):
                paths.append(orig)
    disallowed = [p for p in paths if p not in files and not p.startswith(folders)]
    if disallowed:
        raise PublishError(f"refusing out-of-scope changes: {', '.join(disallowed)}")
    return paths


def skill_version(entry: JsonObject | None, name: str) -> str:
    version = entry.get("version") if entry is not None else None
    if not isinstance(version, str) or not SEMVER.match(version):
        raise PublishError(f"{CATALOG}: missing valid SemVer version for '{name}'")
    return version


def commit_and_push(root: Path, branch: str, attempt: int, message: str, *, clean: bool = False) -> bool:
    must(git(root, "commit", "--quiet", "--message", message))
    pushed = git(root, "push", "origin", f"HEAD:refs/heads/{branch}")
    if pushed.returncode == 0:
        return True
    print(f"push {attempt} refused; rendering again on top of {branch}: {pushed.stderr.strip()}")
    must(git(root, "fetch", "--quiet", "origin", branch))
    must(git(root, "reset", "--quiet", "--hard", "FETCH_HEAD"))
    if clean:
        must(git(root, "clean", "--quiet", "-fd"))
    return False


def publish_native(root: Path, ref: str, instrukt_bin: Path | None) -> str:
    """Render native company knowledge with instrukt and push declared paths when changed."""
    branch, company_key = setup_branch(root, ref), ""
    for attempt in range(1, ATTEMPTS + 1):
        detected = detect_repo(root)
        if detected.mode is not RepoMode.NATIVE:
            raise PublishError(f"expected native repository, detected {detected.mode.value}")
        company_key = detected.company_key
        with tempfile.TemporaryDirectory(prefix="instrukt-home-") as home:
            run_instrukt_commands(instrukt_bin, root, (("docs", "render"), ("docs", "skills")), Path(home))
        confined_paths(root, frozenset({ENTRYPOINT, CATALOG}), (f"skills/{company_key}/",))
        must(git(root, "add", "--all", "--", ENTRYPOINT, f"skills/{company_key}", CATALOG))
        if git(root, "diff", "--cached", "--quiet").returncode == 0:
            return f"the rendering of {company_key} is unchanged; nothing to publish"
        version = skill_version(Catalog.parse((root / CATALOG).read_text(encoding="utf-8")).entry(company_key), company_key)
        if commit_and_push(root, branch, attempt, f"chore: render {company_key} knowledge, skill {version}", clean=True):
            return f"published {company_key} skill {version} to {branch}"
    raise PublishError(f"could not publish the rendering of {company_key} after {ATTEMPTS} attempts")


def publish(root: Path, name: str, slug: str, ref: str, repository_name: str = "") -> str:
    """Publish the legacy rendering to the branch of ref; what was done, as one line."""
    branch = setup_branch(root, ref)
    plugin_json = root / "plugins" / slug / ".claude-plugin" / "plugin.json"
    for attempt in range(1, ATTEMPTS + 1):
        render_into(root, name, slug, repository_name)
        must(git(root, "add", "--all", "--", ENTRYPOINT, f"plugins/{slug}", CATALOG))
        if git(root, "diff", "--cached", "--quiet").returncode == 0:
            return f"the rendering of {slug} is unchanged; nothing to publish"
        version = manifest_version(plugin_json.read_text(encoding="utf-8"))
        if commit_and_push(root, branch, attempt, f"chore: render {slug} knowledge, plugin {version}"):
            return f"published {slug} plugin {version} to {branch}"
    raise PublishError(f"could not publish the rendering of {slug} after {ATTEMPTS} attempts")


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--instrukt-bin", type=Path, default=None)
    for flag in ("--mode", "--name", "--slug", "--repository"):
        parser.add_argument(flag, default="")
    parser.add_argument("--ref", required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        detected = resolve_repo(root, args.mode)
        if detected.mode is RepoMode.NATIVE:
            instrukt_bin = args.instrukt_bin.resolve() if args.instrukt_bin is not None else None
            print(publish_native(root, args.ref, instrukt_bin))
        else:
            if not args.name.strip():
                raise PublishError("--name is required for legacy repositories")
            slug = resolve_slug(args.slug, args.repository)
            print(publish(root, args.name, slug, args.ref, resolve_repository_name(slug, args.repository)))
    except (DetectionError, RenderError, PublishError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
