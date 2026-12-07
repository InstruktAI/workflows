#!/usr/bin/env python3
"""Resolve, verify, and install the released `instrukt` binary for native company repos."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from http.client import HTTPMessage, HTTPResponse
from pathlib import Path
from typing import IO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detect import DetectionError, RepoMode, detect_repo  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

RELEASES_BASE = "https://github.com/InstruktAI/instrukt/releases"
TARGETS: dict[tuple[str, str], str] = {
    ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
    ("Linux", "aarch64"): "aarch64-unknown-linux-gnu",
    ("Linux", "arm64"): "aarch64-unknown-linux-gnu",
    ("Darwin", "arm64"): "aarch64-apple-darwin",
}
SUPPORTED_TARGETS = frozenset(TARGETS.values())
HEX64, VERSION_RE = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]*$")
EDGE_ASSET_RE = re.compile(r"^instrukt-v([0-9A-Za-z.-]+)-edge\.([0-9a-f]{12})-([a-z0-9-]+)\.tar\.gz$")
STABLE_ASSET_RE = re.compile(r"^instrukt-(v[0-9A-Za-z][0-9A-Za-z.+-]*)-([a-z0-9-]+)\.tar\.gz$")


class ReleaseError(Exception):
    pass


class ReleaseChannel(StrEnum):
    EDGE = "edge"
    STABLE = "stable"


@dataclass(frozen=True)
class ReleaseAsset:
    tag: str
    asset: str
    sha256: str
    expected_version: str
    target: str


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> urllib.request.Request | None:
        if not newurl.startswith("https://"):
            raise ReleaseError(f"refused non-HTTPS redirect: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def _https_stream(url: str) -> Iterator[HTTPResponse]:
    if not url.startswith("https://"):
        raise ReleaseError(f"refused non-HTTPS URL: {url}")
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler(), urllib.request.HTTPSHandler(context=ctx))
    req = urllib.request.Request(url, headers={"User-Agent": "InstruktAI-workflows-company-skill"})
    try:
        with opener.open(req, timeout=30) as response:
            if not str(response.geturl()).startswith("https://"):
                raise ReleaseError(f"refused non-HTTPS final URL: {response.geturl()}")
            yield response
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ReleaseError(f"HTTPS request failed for {url}: {error}") from error


def _resolve_channel_and_tag(version_raw: str, channel_raw: str) -> tuple[ReleaseChannel, str]:
    version, channel_text = version_raw.strip(), channel_raw.strip()
    try:
        channel = ReleaseChannel(channel_text) if channel_text else (ReleaseChannel.STABLE if version else ReleaseChannel.EDGE)
    except ValueError as error:
        raise ReleaseError(f"unknown channel '{channel_text}'; choose stable or edge") from error
    if channel is ReleaseChannel.EDGE:
        if version:
            raise ReleaseError(f"edge channel takes no version (got '{version}')")
        return channel, "edge"
    if version:
        tag = version if version.startswith("v") else f"v{version}"
    else:
        with _https_stream(f"{RELEASES_BASE}/latest") as response:
            final_url = str(response.geturl())
        if "/releases/tag/" not in final_url:
            raise ReleaseError(f"cannot resolve latest stable release from {final_url}")
        tag = final_url.rsplit("/releases/tag/", 1)[1].split("?", 1)[0].split("#", 1)[0]
    if tag == "edge" or not tag.startswith("v") or not VERSION_RE.match(tag.removeprefix("v")):
        raise ReleaseError(f"invalid stable release tag '{tag}'")
    return channel, tag


def _parse_checksums(text: str, channel: ReleaseChannel, tag: str, target: str) -> ReleaseAsset:
    matches: list[ReleaseAsset] = []
    expected_stable = f"instrukt-{tag}-{target}.tar.gz"
    for line in (raw.strip() for raw in text.splitlines() if raw.strip()):
        parts = line.split()
        if len(parts) != 2:
            raise ReleaseError(f"malformed SHA256SUMS line: {line}")
        digest, filename = parts
        if channel is ReleaseChannel.EDGE and filename.startswith("instrukt-v") and filename.endswith(f"-{target}.tar.gz"):
            m = EDGE_ASSET_RE.match(filename)
            if not m or m.group(3) != target or not HEX64.match(digest):
                raise ReleaseError(f"malformed edge SHA256SUMS entry for {target}: {line}")
            matches.append(ReleaseAsset(tag, filename, digest, f"{m.group(1)}+edge.{m.group(2)}", target))
        elif channel is ReleaseChannel.STABLE and filename == expected_stable:
            if not HEX64.match(digest):
                raise ReleaseError(f"malformed SHA256SUMS digest for {filename}: {line}")
            matches.append(ReleaseAsset(tag, filename, digest, tag.removeprefix("v"), target))
    if len(matches) != 1:
        raise ReleaseError(f"expected 1 SHA256SUMS entry for {tag}/{target}, found {len(matches)}")
    return matches[0]


def _write_github_output(path: Path | None, values: dict[str, str]) -> None:
    if any("\n" in k or "\r" in k or "\n" in v or "\r" in v for k, v in values.items()):
        raise ReleaseError("invalid newline in github output field")
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in values.items())


def _binary_version_matches(binary: Path, expected_version: str) -> bool:
    if binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
        return False
    # Verify the compiled Rust binary executes on this host and reports the expected version.
    try:
        res = subprocess.run([str(binary), "--version"], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return res.returncode == 0 and res.stdout.strip() == f"instrukt {expected_version}"


def _extract_verified_binary(archive_path: Path, asset: str, work_dir: Path) -> Path:
    stem, binary_member, readme_count = asset.removesuffix(".tar.gz"), None, 0
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            for member in tar.getmembers():
                if not (member.isfile() or member.isdir()) or member.name.startswith("/") or "\\" in member.name or ".." in Path(member.name).parts:
                    raise ReleaseError(f"archive {asset} contains unsafe entry: {member.name}")
                clean = member.name.rstrip("/")
                if member.isdir() and clean == stem:
                    continue
                if member.isfile() and clean == f"{stem}/instrukt" and binary_member is None:
                    binary_member = member
                elif member.isfile() and clean == f"{stem}/README.md":
                    readme_count += 1
                else:
                    raise ReleaseError(f"archive {asset} contains unexpected entry: {member.name}")
            if binary_member is None or readme_count != 1 or (extracted := tar.extractfile(binary_member)) is None:
                raise ReleaseError(f"archive {asset} has incomplete layout")
            unpacked = work_dir / "instrukt"
            unpacked.write_bytes(extracted.read())
            unpacked.chmod(0o755)
            return unpacked
    except tarfile.TarError as error:
        raise ReleaseError(f"cannot read tar archive {asset}: {error}") from error


def prepare(root: Path, version: str, channel: str, github_output: Path | None) -> str:
    detected = detect_repo(root)
    if detected.mode is RepoMode.LEGACY:
        _write_github_output(github_output, {"mode": RepoMode.LEGACY.value})
        return "detected legacy company repository; skipping instrukt download"
    resolved_channel, tag = _resolve_channel_and_tag(version, channel)
    host = (platform.system(), platform.machine())
    if host not in TARGETS:
        raise ReleaseError(f"unsupported platform {host[0]}/{host[1]}; supported: {', '.join(sorted(SUPPORTED_TARGETS))}")
    with _https_stream(f"{RELEASES_BASE}/download/{tag}/SHA256SUMS") as response:
        rel = _parse_checksums(bytes(response.read()).decode("utf-8"), resolved_channel, tag, TARGETS[host])
    _write_github_output(
        github_output,
        {
            "mode": RepoMode.NATIVE.value,
            "cache-key": f"instrukt-{rel.target}-{rel.sha256}",
            "release-tag": rel.tag,
            "asset-name": rel.asset,
            "asset-sha256": rel.sha256,
            "expected-version": rel.expected_version,
        },
    )
    return f"detected native '{detected.company_key}'; resolved instrukt {rel.expected_version} ({rel.target})"


def install(tag: str, asset: str, sha256: str, expected_version: str, bin_dir: Path) -> str:
    if not HEX64.match(sha256) or not VERSION_RE.match(expected_version):
        raise ReleaseError(f"invalid install metadata: sha256='{sha256}' expected_version='{expected_version}'")
    if tag == "edge":
        m = EDGE_ASSET_RE.match(asset)
        if not m or m.group(3) not in SUPPORTED_TARGETS or f"{m.group(1)}+edge.{m.group(2)}" != expected_version:
            raise ReleaseError(f"invalid edge asset '{asset}' for expected version '{expected_version}'")
    else:
        m = STABLE_ASSET_RE.match(asset)
        if not m or m.group(1) != tag or m.group(2) not in SUPPORTED_TARGETS or tag.removeprefix("v") != expected_version:
            raise ReleaseError(f"invalid stable asset '{asset}' for tag '{tag}' and expected version '{expected_version}'")
    dest = bin_dir / "instrukt"
    if dest.is_dir():
        raise ReleaseError(f"install destination is a directory: {dest}")
    if _binary_version_matches(dest, expected_version):
        return f"using cached instrukt {expected_version} at {dest}"
    with tempfile.TemporaryDirectory(prefix="instrukt-release-") as tmp:
        work_dir = Path(tmp)
        archive_path, digest = work_dir / asset, hashlib.sha256()
        with _https_stream(f"{RELEASES_BASE}/download/{tag}/{asset}") as response, archive_path.open("wb") as handle:
            while chunk := response.read(65536):
                digest.update(chunk)
                handle.write(chunk)
        if digest.hexdigest() != sha256:
            raise ReleaseError(f"checksum mismatch for {asset}: expected {sha256}, got {digest.hexdigest()}")
        unpacked = _extract_verified_binary(archive_path, asset, work_dir)
        if not _binary_version_matches(unpacked, expected_version):
            raise ReleaseError(f"downloaded {asset} failed --version check for 'instrukt {expected_version}'")
        bin_dir.mkdir(parents=True, exist_ok=True)
        staged_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=bin_dir, prefix=".instrukt.", delete=False) as staged:
                staged_path = Path(staged.name)
                staged.write(unpacked.read_bytes())
            staged_path.chmod(0o755)
            os.replace(staged_path, dest)
            staged_path = None
        finally:
            if staged_path is not None and staged_path.exists():
                staged_path.unlink()
    return f"installed verified instrukt {expected_version} to {dest}"


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--root", type=Path, required=True)
    prep.add_argument("--version", default="")
    prep.add_argument("--channel", default="")
    prep.add_argument("--github-output", type=Path, default=None)
    inst = sub.add_parser("install")
    for flag in ("--tag", "--asset", "--sha256", "--expected-version"):
        inst.add_argument(flag, required=True)
    inst.add_argument("--bin-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(
            prepare(args.root.resolve(), args.version, args.channel, args.github_output)
            if args.command == "prepare"
            else install(args.tag, args.asset, args.sha256, args.expected_version, args.bin_dir.resolve())
        )
    except (DetectionError, ReleaseError, UnicodeDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
