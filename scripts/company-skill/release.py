#!/usr/bin/env python3
"""Resolve, verify, and install the released `instrukt` binary for native company and domain repos."""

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
from urllib import error as url_error, request as url_request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from http.client import HTTPMessage, HTTPResponse
from pathlib import Path
from typing import IO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detect import DetectionError, RepoMode, detect_domains, detect_repo  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

RELEASES_BASE = "https://github.com/InstruktAI/instrukt/releases"
TARGETS: dict[tuple[str, str], str] = {("Linux", "x86_64"): "x86_64-unknown-linux-gnu", ("Linux", "aarch64"): "aarch64-unknown-linux-gnu", ("Linux", "arm64"): "aarch64-unknown-linux-gnu", ("Darwin", "arm64"): "aarch64-apple-darwin"}
HEX64, VERSION_RE = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]*$")
TARGET_RE = "|".join(re.escape(t) for t in sorted(frozenset(TARGETS.values())))
EDGE_ASSET_RE = re.compile(rf"^instrukt-v([0-9A-Za-z.-]+)-edge\.([0-9a-f]{{12}})-({TARGET_RE})\.tar\.gz$")
STABLE_ASSET_RE = re.compile(rf"^instrukt-(v[0-9A-Za-z][0-9A-Za-z.+-]*)-({TARGET_RE})\.tar\.gz$")


class ReleaseError(Exception):
    pass


class ReleaseChannel(StrEnum):
    EDGE = "edge"
    STABLE = "stable"


class OutputKey(StrEnum):
    MODE = "mode"
    CACHE_KEY = "cache-key"
    RELEASE_TAG = "release-tag"
    ASSET_NAME = "asset-name"
    ASSET_SHA256 = "asset-sha256"
    EXPECTED_VERSION = "expected-version"


@dataclass(frozen=True)
class ReleaseAsset:
    tag: str
    asset: str
    sha256: str
    expected_version: str
    target: str


class _HttpsOnlyRedirect(url_request.HTTPRedirectHandler):
    def redirect_request(self, req: url_request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str) -> url_request.Request | None:
        if not newurl.startswith("https://"):
            raise ReleaseError(f"refused non-HTTPS redirect: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def _https_stream(url: str) -> Iterator[HTTPResponse]:
    if not url.startswith("https://"):
        raise ReleaseError(f"refused non-HTTPS URL: {url}")
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with url_request.build_opener(_HttpsOnlyRedirect(), url_request.HTTPSHandler(context=ctx)).open(url_request.Request(url, headers={"User-Agent": "InstruktAI-workflows-company-skill"}), timeout=30) as response:
            if not str(response.geturl()).startswith("https://"):
                raise ReleaseError(f"refused non-HTTPS final URL: {response.geturl()}")
            yield response
    except (url_error.URLError, TimeoutError, OSError) as error:
        raise ReleaseError(f"HTTPS request failed for {url}: {error}") from error


def _expected_version(tag: str, asset: str, target: str | None = None) -> str:
    if tag == "edge":
        m = EDGE_ASSET_RE.match(asset)
        if not m or (target is not None and m.group(3) != target):
            raise ReleaseError(f"invalid edge asset '{asset}'")
        return f"{m.group(1)}+edge.{m.group(2)}"
    m = STABLE_ASSET_RE.match(asset)
    if not m or m.group(1) != tag or (target is not None and m.group(2) != target):
        raise ReleaseError(f"invalid stable asset '{asset}' for tag '{tag}'")
    return tag.removeprefix("v")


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
    if not version:
        with _https_stream(f"{RELEASES_BASE}/latest") as response:
            final_url = str(response.geturl())
        if "/releases/tag/" not in final_url:
            raise ReleaseError(f"cannot resolve latest stable release from {final_url}")
        version = final_url.rsplit("/releases/tag/", 1)[1].split("?", 1)[0].split("#", 1)[0]
    tag = version if version.startswith("v") else f"v{version}"
    if tag == "edge" or not tag.startswith("v") or not VERSION_RE.match(tag.removeprefix("v")):
        raise ReleaseError(f"invalid stable release tag '{tag}'")
    return channel, tag


def _parse_checksums(text: str, channel: ReleaseChannel, tag: str, target: str) -> ReleaseAsset:
    matches, expected_stable = [], f"instrukt-{tag}-{target}.tar.gz"
    for line in (raw.strip() for raw in text.splitlines() if raw.strip()):
        if len(parts := line.split()) != 2:
            raise ReleaseError(f"malformed SHA256SUMS line: {line}")
        digest, filename = parts
        if (filename.startswith("instrukt-v") and filename.endswith(f"-{target}.tar.gz")) if channel is ReleaseChannel.EDGE else (filename == expected_stable):
            if not HEX64.match(digest):
                raise ReleaseError(f"malformed SHA256SUMS digest for {filename}: {line}")
            matches.append(ReleaseAsset(tag, filename, digest, _expected_version(tag, filename, target), target))
    if len(matches) != 1:
        raise ReleaseError(f"expected 1 SHA256SUMS entry for {tag}/{target}, found {len(matches)}")
    return matches[0]


def _write_output(path: Path | None, values: dict[OutputKey, str]) -> None:
    if any("\n" in s or "\r" in s for pair in values.items() for s in pair):
        raise ReleaseError("invalid newline in github output field")
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.writelines(f"{k.value}={v}\n" for k, v in values.items())


def _version_matches(binary: Path, expected_version: str) -> bool:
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
            for m in tar.getmembers():
                clean = m.name.rstrip("/")
                if not (m.isfile() or m.isdir()) or m.name.startswith("/") or "\\" in m.name or ".." in Path(m.name).parts:
                    raise ReleaseError(f"archive {asset} contains unsafe entry: {m.name}")
                if m.isfile() and clean == f"{stem}/instrukt" and binary_member is None:
                    binary_member = m
                elif m.isfile() and clean == f"{stem}/README.md":
                    readme_count += 1
                elif not (m.isdir() and clean == stem):
                    raise ReleaseError(f"archive {asset} contains unexpected entry: {m.name}")
            if binary_member is None or readme_count != 1 or (extracted := tar.extractfile(binary_member)) is None:
                raise ReleaseError(f"archive {asset} has incomplete layout")
            unpacked = work_dir / "instrukt"
            unpacked.write_bytes(extracted.read())
            unpacked.chmod(0o755)
            return unpacked
    except tarfile.TarError as error:
        raise ReleaseError(f"cannot read tar archive {asset}: {error}") from error


def prepare(root: Path, version: str, channel: str, github_output: Path | None, *, domain: bool = False) -> str:
    if domain:
        mode, name = RepoMode.DOMAIN, ", ".join(detect_domains(root))
    else:
        detected = detect_repo(root)
        mode, name = detected.mode, detected.company_key
    if mode is RepoMode.LEGACY:
        _write_output(github_output, {OutputKey.MODE: RepoMode.LEGACY.value})
        return "detected legacy company repository; skipping instrukt download"
    resolved_channel, tag = _resolve_channel_and_tag(version, channel)
    if (host := (platform.system(), platform.machine())) not in TARGETS:
        raise ReleaseError(f"unsupported platform {host[0]}/{host[1]}")
    with _https_stream(f"{RELEASES_BASE}/download/{tag}/SHA256SUMS") as response:
        rel = _parse_checksums(bytes(response.read()).decode("utf-8"), resolved_channel, tag, TARGETS[host])
    _write_output(github_output, {OutputKey.MODE: mode.value, OutputKey.CACHE_KEY: f"instrukt-{rel.target}-{rel.sha256}", OutputKey.RELEASE_TAG: rel.tag, OutputKey.ASSET_NAME: rel.asset, OutputKey.ASSET_SHA256: rel.sha256, OutputKey.EXPECTED_VERSION: rel.expected_version})
    return f"detected {mode.value} '{name}'; resolved instrukt {rel.expected_version} ({rel.target})"


def install(tag: str, asset: str, sha256: str, expected_version: str, bin_dir: Path) -> str:
    if not HEX64.match(sha256) or not VERSION_RE.match(expected_version) or _expected_version(tag, asset) != expected_version:
        raise ReleaseError(f"invalid install metadata for {tag}/{asset} ({expected_version})")
    if (dest := bin_dir / "instrukt").is_dir():
        raise ReleaseError(f"install destination is a directory: {dest}")
    if _version_matches(dest, expected_version):
        return f"using cached instrukt {expected_version} at {dest}"
    with tempfile.TemporaryDirectory(prefix="instrukt-release-") as tmp:
        archive_path, digest = Path(tmp) / asset, hashlib.sha256()
        with _https_stream(f"{RELEASES_BASE}/download/{tag}/{asset}") as response, archive_path.open("wb") as handle:
            while chunk := response.read(65536):
                digest.update(chunk)
                handle.write(chunk)
        if digest.hexdigest() != sha256:
            raise ReleaseError(f"checksum mismatch for {asset}: expected {sha256}, got {digest.hexdigest()}")
        if not _version_matches(unpacked := _extract_verified_binary(archive_path, asset, Path(tmp)), expected_version):
            raise ReleaseError(f"downloaded {asset} failed --version check for 'instrukt {expected_version}'")
        bin_dir.mkdir(parents=True, exist_ok=True)
        staged = bin_dir / f".instrukt.{os.getpid()}.tmp"
        try:
            staged.write_bytes(unpacked.read_bytes())
            staged.chmod(0o755)
            os.replace(staged, dest)
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    return f"installed verified instrukt {expected_version} to {dest}"


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prep, inst = sub.add_parser("prepare"), sub.add_parser("install")
    prep.add_argument("--root", type=Path, required=True)
    prep.add_argument("--github-output", type=Path, default=None)
    prep.add_argument("--domain", action="store_true", help="the checkout publishes its domain positions")
    for flag in ("--version", "--channel"):
        prep.add_argument(flag, default="")
    for flag in ("--tag", "--asset", "--sha256", "--expected-version"):
        inst.add_argument(flag, required=True)
    inst.add_argument("--bin-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(prepare(args.root.resolve(), args.version, args.channel, args.github_output, domain=args.domain) if args.command == "prepare" else install(args.tag, args.asset, args.sha256, args.expected_version, args.bin_dir.resolve()))
    except (DetectionError, ReleaseError, UnicodeDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
