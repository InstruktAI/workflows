"""Identify company and domain repositories and run isolated `instrukt` commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import MASTER, SLUG  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I

CONFIG, COMPANY_PREFIX = "instrukt.yaml", "company-"
DOMAINS, INDEX = "docs/domain", "index.yaml"


class DetectionError(Exception):
    pass


class RepoMode(StrEnum):
    NATIVE = "native"
    LEGACY = "legacy"
    DOMAIN = "domain"


@dataclass(frozen=True)
class DetectedRepo:
    mode: RepoMode
    company_key: str


def _parse_yaml(path: Path) -> object:
    # Python stdlib has no YAML parser under python3 -I; delegate to conforming yq.
    try:
        parsed = subprocess.run(["yq", "-o=json", ".", str(path)], capture_output=True, text=True, check=False)
    except OSError as error:
        raise DetectionError(f"cannot run yq for {path.name}: {error}") from error
    if parsed.returncode != 0:
        raise DetectionError(f"{path.name}: yq failed: {parsed.stderr.strip()}")
    try:
        return json.loads(parsed.stdout or "null")
    except json.JSONDecodeError as error:
        raise DetectionError(f"{path.name}: invalid JSON from yq: {error}") from error


def _is_regular_file(path: Path) -> bool:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise DetectionError(f"{path.name} must be a regular file")
    return path.is_file()


def _read_config(config: Path) -> tuple[bool, object]:
    """Whether instrukt.yaml declares a company repository, and its project value."""
    doc = _parse_yaml(config)
    if not isinstance(doc, dict):
        raise DetectionError(f"{CONFIG} must contain a YAML mapping")
    flag = doc.get("company_repository")
    if flag is not None and not isinstance(flag, bool):
        raise DetectionError(f"{CONFIG}: company_repository must be a boolean")
    return flag is True, doc.get("project")


def detect_domains(root: Path) -> tuple[str, ...]:
    """The domain positions of a non-company checkout, opted-out ones included."""
    if not _is_regular_file(config := root / CONFIG):
        raise DetectionError(f"no {CONFIG} in {root}")
    if _read_config(config)[0]:
        raise DetectionError(f"{CONFIG} declares a company repository; use the company-skill workflows")
    names = tuple(sorted(index.parent.name for index in (root / DOMAINS).glob(f"*/{INDEX}")))
    if not names:
        raise DetectionError(f"no domain position ({DOMAINS}/<name>/{INDEX}) in {root}")
    if invalid := [name for name in names if not SLUG.match(name)]:
        raise DetectionError(f"invalid domain name: {', '.join(invalid)}")
    return names


def detect_repo(root: Path) -> DetectedRepo:
    """Classify a company checkout as native (instrukt.yaml) or legacy (AGENTS.master.md)."""
    if _is_regular_file(config := root / CONFIG):
        is_company, project = _read_config(config)
        if is_company:
            if not isinstance(project, str) or not project.startswith(COMPANY_PREFIX) or not SLUG.match(key := project.removeprefix(COMPANY_PREFIX)):
                raise DetectionError(f"{CONFIG}: project must be '{COMPANY_PREFIX}<slug>'")
            return DetectedRepo(RepoMode.NATIVE, key)
    if _is_regular_file(root / MASTER):
        return DetectedRepo(RepoMode.LEGACY, "")
    raise DetectionError(f"neither native {CONFIG} nor legacy {MASTER} found in {root}")


def resolve_repo(root: Path, expected_mode: str = "") -> DetectedRepo:
    """Detect repository mode and cross-check an explicit --mode when provided."""
    detected = detect_repo(root)
    if expected_mode:
        try:
            expected = RepoMode(expected_mode)
        except ValueError as error:
            raise DetectionError(f"unknown mode '{expected_mode}'") from error
        if detected.mode is not expected:
            raise DetectionError(f"mode mismatch: expected {expected.value}, detected {detected.mode.value}")
    return detected


def run_instrukt(instrukt_bin: Path, root: Path, args: Sequence[str], home_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run the compiled instrukt CLI against root with an isolated INSTRUKT_HOME."""
    # instrukt is an external compiled Rust binary invoked over its CLI contract.
    return subprocess.run([str(instrukt_bin), *args], cwd=root, env={**os.environ, "INSTRUKT_HOME": str(home_dir)}, capture_output=True, text=True, check=False)


def run_instrukt_commands(instrukt_bin: Path | None, root: Path, commands: Sequence[Sequence[str]], home_dir: Path) -> None:
    """Validate executable binary and run a sequence of instrukt commands, failing closed."""
    if instrukt_bin is None or not instrukt_bin.is_file() or not os.access(instrukt_bin, os.X_OK):
        raise DetectionError(f"an executable --instrukt-bin is required (got {instrukt_bin})")
    for cmd in commands:
        res = run_instrukt(instrukt_bin, root, cmd, home_dir)
        if res.returncode != 0:
            detail = "\n".join(p for p in (res.stdout.strip(), res.stderr.strip()) if p)
            raise DetectionError(f"instrukt {' '.join(cmd)} failed (exit {res.returncode})" + (f":\n{detail}" if detail else ""))
