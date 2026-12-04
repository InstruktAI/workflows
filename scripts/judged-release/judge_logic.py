#!/usr/bin/env python3
"""Pure-data deterministic logic for the Claude-only judged-release workflow.

Stdlib-only, zero-subprocess, zero-network helper invoked by
scripts/judged-release/*.sh across four subcommands: semver, export-tree,
validate-report, and assemble-notes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
GITHUB_RELEASE_BODY_UTF16_LIMIT = 125_000


class Command(StrEnum):
    SEMVER = "semver"
    EXPORT_TREE = "export-tree"
    VALIDATE_REPORT = "validate-report"
    ASSEMBLE_NOTES = "assemble-notes"


class Operation(StrEnum):
    RELEASE = "release"
    DRY_RUN = "dry-run"


class DecisionMode(StrEnum):
    JUDGED = "judged"
    FIRST_RELEASE = "first-release"
    STATED = "stated"
    NO_CHANGE = "no-change"
    NO_RELEASE = "no-release"


class Classification(StrEnum):
    NONE = "none"
    PATCH = "patch"
    MINOR = "minor"
    MAJOR = "major"


class ChangeType(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    REMOVED = "removed"


class AiTask(StrEnum):
    NONE = "none"
    JUDGE = "judge"
    SUMMARY = "summary"


class SemverMode(StrEnum):
    CAPTURE = "capture"
    STEP = "step"


@dataclass(frozen=True, order=True)
class SemVer:
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class BaselineSnapshot:
    version: SemVer
    commit: str
    tag: str
    published_at: str


@dataclass(frozen=True)
class VersionDecision:
    decision_mode: DecisionMode
    ai_task: AiTask
    baseline_version: str
    baseline_commit: str
    declared_version: str
    stated_version: str
    recorded_versions: list[str]


@dataclass(frozen=True)
class ContractChange:
    surface: str
    item: str
    change_type: ChangeType
    details: str


@dataclass(frozen=True)
class JudgmentReport:
    classification: Classification
    rationale: str
    contract_changes: list[ContractChange]
    release_notes: str
    assessment_complete: bool


@dataclass(frozen=True)
class SummaryReport:
    release_notes: str
    summary_complete: bool


@dataclass(frozen=True)
class ReleaseHandoff:
    version: str
    tag: str
    commit: str
    dry_run: bool
    decision_mode: DecisionMode
    classification: Classification | None
    baseline_version: str
    baseline_commit: str
    commit_count: int
    notes_truncated_for_github_release: bool
    attempts: list[dict[str, object]]

    def to_wire(self) -> dict[str, object]:
        data = asdict(self)
        data["decision_mode"] = self.decision_mode.value
        data["classification"] = self.classification.value if self.classification is not None else ""
        return data


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def _reject_const(token: str) -> object:
    raise ValueError(f"unsupported JSON constant: {token}")


def _load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_const)


def _as_dict(v: object, label: str) -> dict[str, object]:
    if not isinstance(v, dict) or not all(isinstance(k, str) for k in v):
        raise ValueError(f"{label} must be a JSON object")
    return {str(k): val for k, val in v.items()}


def _as_list(v: object, label: str) -> list[object]:
    if not isinstance(v, list):
        raise ValueError(f"{label} must be a JSON array")
    return list(v)


def _as_str(v: object, label: str) -> str:
    if not isinstance(v, str):
        raise ValueError(f"{label} must be a string")
    return v


def _as_bool(v: object, label: str) -> bool:
    if type(v) is not bool:
        raise ValueError(f"{label} must be a boolean")
    return v


def _parse_semver(raw: str) -> SemVer:
    m = SEMVER_RE.fullmatch(raw)
    if m is None:
        raise ValueError(f"invalid stable SemVer: {raw!r}")
    return SemVer(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _match_prefixed(tag: str, prefix: str) -> SemVer | None:
    if prefix and not tag.startswith(prefix):
        return None
    m = SEMVER_RE.fullmatch(tag[len(prefix) :])
    return SemVer(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _load_secrets(path: Path | None) -> list[str]:
    if path is None or not path.is_file():
        return []
    return [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln]


def _has_secret(node: object, secrets: Sequence[str]) -> bool:
    if not secrets:
        return False
    if isinstance(node, str):
        return any(s in node for s in secrets)
    if isinstance(node, list):
        return any(_has_secret(i, secrets) for i in node)
    if isinstance(node, dict):
        return any((isinstance(k, str) and any(s in k for s in secrets)) or _has_secret(v, secrets) for k, v in node.items())
    return False


def _step_semver(base: SemVer, cls: Classification) -> SemVer:
    if cls == Classification.PATCH:
        return SemVer(base.major, base.minor, base.patch + 1)
    if cls == Classification.MINOR or (cls == Classification.MAJOR and base.major == 0):
        # Below 1.0.0, major and minor both advance minor; 1.0.0 requires a stated version.
        return SemVer(base.major, base.minor + 1, 0)
    if cls == Classification.MAJOR:
        return SemVer(base.major + 1, 0, 0)
    raise ValueError(f"cannot step SemVer for classification {cls.value!r}")


def _resolve_baseline(
    releases: list[object], tags: list[object], tag_commits: dict[str, str], prefix: str
) -> tuple[BaselineSnapshot | None, set[str]]:
    recorded: set[str] = set()
    candidates: list[BaselineSnapshot] = []
    for i, item in enumerate(releases):
        rel = _as_dict(item, f"releases[{i}]")
        tag = rel.get("tag_name")
        parsed = _match_prefixed(tag, prefix) if isinstance(tag, str) and tag else None
        if parsed is None:
            continue
        draft, pre = bool(rel.get("draft", False)), bool(rel.get("prerelease", False))
        if not draft:
            recorded.add(str(parsed))
        commit = tag_commits.get(str(tag), "")
        if not draft and not pre and SHA40_RE.fullmatch(commit):
            pub = rel.get("published_at") or rel.get("created_at") or ""
            candidates.append(BaselineSnapshot(parsed, commit, str(tag), pub if isinstance(pub, str) else ""))
    for i, item in enumerate(tags):
        ref = _as_dict(item, f"tags[{i}]").get("ref")
        if isinstance(ref, str) and ref.startswith("refs/tags/"):
            parsed = _match_prefixed(ref[len("refs/tags/") :], prefix)
            if parsed is not None:
                recorded.add(str(parsed))
    return (max(candidates, key=lambda s: (s.published_at, s.version)) if candidates else None), recorded


def _cmd_semver(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py semver")
    p.add_argument("--mode", required=True, choices=[m.value for m in SemverMode])
    p.add_argument("--tag-prefix", default="v")
    p.add_argument("--releases-json", type=Path)
    p.add_argument("--tags-json", type=Path)
    p.add_argument("--tag-commits-json", type=Path)
    p.add_argument("--captured-sha", default="")
    p.add_argument("--version", default="")
    p.add_argument("--initial-version", default="")
    p.add_argument("--manifest-json", type=Path)
    p.add_argument("--classification", default="")
    a = p.parse_args(argv)

    if SemverMode(a.mode) == SemverMode.CAPTURE:
        if not (a.releases_json and a.tags_json and a.tag_commits_json) or not SHA40_RE.fullmatch(a.captured_sha):
            return _fail("capture mode requires valid --releases-json, --tags-json, --tag-commits-json, and 40-hex --captured-sha")
        tag_commits = {k: _as_str(v, f"tag_commits[{k}]") for k, v in _as_dict(_load_json(a.tag_commits_json), "tag_commits").items()}
        base, recorded = _resolve_baseline(_as_list(_load_json(a.releases_json), "releases"), _as_list(_load_json(a.tags_json), "tags"), tag_commits, a.tag_prefix)
        rec_sorted = sorted(recorded, key=_parse_semver)
        version_trimmed = a.version.strip()
        if version_trimmed:
            raw_v = version_trimmed[len(a.tag_prefix) :] if a.tag_prefix and version_trimmed.startswith(a.tag_prefix) else version_trimmed
            stated = _parse_semver(raw_v)
            if str(stated) in recorded:
                return _fail(f"stated version {stated} is already present in recorded releases or Git tags")
            if base is not None and stated <= base.version:
                return _fail(f"stated version {stated} must be strictly greater than baseline {base.version}")
            # Explicit paired version + summary always skips Claude (ai_task = none).
            dec = VersionDecision(DecisionMode.STATED, AiTask.NONE, str(base.version) if base else "", base.commit if base else "", "", str(stated), rec_sorted)
        elif base is None:
            initial_trimmed = a.initial_version.strip()
            if not initial_trimmed:
                return _fail("first release requires a valid stable SemVer in initial-version")
            declared = _parse_semver(initial_trimmed)
            if str(declared) in recorded:
                return _fail(f"initial-version {declared} is already present in recorded releases or Git tags")
            dec = VersionDecision(DecisionMode.FIRST_RELEASE, AiTask.SUMMARY, "", "", str(declared), "", rec_sorted)
        elif a.captured_sha == base.commit:
            dec = VersionDecision(DecisionMode.NO_CHANGE, AiTask.NONE, str(base.version), base.commit, "", "", rec_sorted)
        else:
            dec = VersionDecision(DecisionMode.JUDGED, AiTask.JUDGE, str(base.version), base.commit, "", "", rec_sorted)
        print(json.dumps(asdict(dec), sort_keys=True))
        return 0

    if a.manifest_json is None:
        return _fail("step mode requires --manifest-json")
    manifest = _as_dict(_load_json(a.manifest_json), "manifest")
    cls = Classification(a.classification)
    base_ver = _parse_semver(_as_str(manifest.get("baseline_version", ""), "manifest.baseline_version"))
    rec_set = {_as_str(v, "manifest.recorded_versions[]") for v in _as_list(manifest.get("recorded_versions", []), "manifest.recorded_versions")}
    nxt = _step_semver(base_ver, cls)
    if nxt <= base_ver or str(nxt) in rec_set:
        return _fail(f"decided version {nxt} violates monotonicity or already exists in recorded versions")
    print(json.dumps({"version": str(nxt), "tag": f"{a.tag_prefix}{nxt}"}, sort_keys=True))
    return 0


def _validate_rel_path(rel: str) -> Path:
    if not rel or rel.startswith("/") or rel.endswith("/") or "\x00" in rel:
        raise ValueError(f"unsafe export path: {rel!r}")
    parts = rel.split("/")
    if any(part in ("", ".", "..") or part.lower() == ".git" for part in parts):
        raise ValueError(f"forbidden path component in export path: {rel!r}")
    return Path(*parts)


def _write_manifest(root: Path, out: Path) -> None:
    out_resolved = out.resolve()
    lines: list[str] = []
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for n in sorted(files):
            full = Path(d, n)
            if full.resolve() != out_resolved:
                lines.append(f"{hashlib.sha256(full.read_bytes()).hexdigest()}  {full.relative_to(root).as_posix()}\n")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(lines), encoding="utf-8")


def _cmd_export_tree(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py export-tree")
    p.add_argument("--ls-tree-file", type=Path)
    p.add_argument("--dest", required=True, type=Path)
    p.add_argument("--manifest-out", type=Path)
    p.add_argument("--manifest-only", action="store_true")
    a = p.parse_args(argv)
    a.dest.mkdir(parents=True, exist_ok=True)
    if a.manifest_only:
        if a.manifest_out is None:
            return _fail("--manifest-only requires --manifest-out")
        _write_manifest(a.dest, a.manifest_out)
        print(json.dumps({"manifest": str(a.manifest_out)}, sort_keys=True))
        return 0
    if a.ls_tree_file is None:
        return _fail("export-tree requires --ls-tree-file")

    dest_res = a.dest.resolve()
    entries: list[tuple[str, str, str, str]] = []
    for rec in a.ls_tree_file.read_bytes().split(b"\0"):
        if not rec:
            continue
        meta, raw_path = rec.split(b"\t", 1)
        m_b, k_b, o_b = meta.split(b" ")
        rel = raw_path.decode("utf-8")
        _validate_rel_path(rel)
        entries.append((m_b.decode("ascii"), k_b.decode("ascii"), o_b.decode("ascii"), rel))

    stream = sys.stdin.buffer
    for mode, kind, oid, rel in entries:
        target = a.dest / _validate_rel_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.parent.resolve().is_relative_to(dest_res):
            return _fail(f"path escapes destination: {rel!r}")
        if kind == "blob":
            hdr = stream.readline().rstrip(b"\n").split(b" ")
            if len(hdr) != 3 or hdr[0].decode("ascii") != oid or hdr[1] != b"blob":
                return _fail(f"unexpected git cat-file header for {rel}")
            size = int(hdr[2])
            body = stream.read(size)
            if len(body) != size or stream.read(1) != b"\n":
                return _fail(f"truncated blob payload for {rel}")
            target.write_bytes(b"symlink -> " + body + b"\n" if mode == "120000" else body)
            if mode == "100755":
                target.chmod(0o755)
        elif kind == "commit":
            target.write_bytes(b"gitlink " + oid.encode("ascii") + b"\n")
        else:
            return _fail(f"unsupported git tree entry kind {kind!r} for {rel}")

    if stream.read(1):
        return _fail("unexpected trailing bytes in git cat-file stream")
    expected = {rel for _, _, _, rel in entries}
    written = {Path(d, n).relative_to(a.dest).as_posix() for d, _, names in os.walk(a.dest) for n in names}
    if written != expected:
        return _fail(f"exported tree mismatch: missing={sorted(expected - written)[:10]} extra={sorted(written - expected)[:10]}")
    if a.manifest_out is not None:
        _write_manifest(a.dest, a.manifest_out)
    print(json.dumps({"exported": len(expected)}, sort_keys=True))
    return 0


def _cmd_validate_report(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py validate-report")
    p.add_argument("--kind", required=True, choices=[AiTask.JUDGE.value, AiTask.SUMMARY.value])
    p.add_argument("--report-json", required=True, type=Path)
    p.add_argument("--secrets-file", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)

    raw = a.report_json.read_text(encoding="utf-8")
    secrets = _load_secrets(a.secrets_file)
    if any(s in raw for s in secrets):
        return _fail("report rejected: verbatim secret containment detected")
    data = _as_dict(json.loads(raw, parse_constant=_reject_const), "report")
    if _has_secret(data, secrets):
        return _fail("report rejected: verbatim secret containment detected")

    if AiTask(a.kind) == AiTask.JUDGE:
        if set(data) != {"classification", "rationale", "contract_changes", "release_notes", "assessment_complete"}:
            return _fail("judge report keys mismatch")
        cls = Classification(_as_str(data["classification"], "classification"))
        rationale = _as_str(data["rationale"], "rationale")
        notes = _as_str(data["release_notes"], "release_notes")
        if not rationale.strip() or (cls != Classification.NONE and not notes.strip()) or not _as_bool(data["assessment_complete"], "assessment_complete"):
            return _fail("judge report incomplete or missing required non-empty fields")
        changes: list[ContractChange] = []
        for i, item in enumerate(_as_list(data["contract_changes"], "contract_changes")):
            obj = _as_dict(item, f"contract_changes[{i}]")
            if set(obj) != {"surface", "item", "change_type", "details"}:
                return _fail(f"contract_changes[{i}] keys mismatch")
            changes.append(ContractChange(_as_str(obj["surface"], "surface"), _as_str(obj["item"], "item"), ChangeType(_as_str(obj["change_type"], "change_type")), _as_str(obj["details"], "details")))
        validated: JudgmentReport | SummaryReport = JudgmentReport(cls, rationale, changes, notes, True)
    else:
        if set(data) != {"release_notes", "summary_complete"}:
            return _fail("summary report keys mismatch")
        notes = _as_str(data["release_notes"], "release_notes")
        if not notes.strip() or not _as_bool(data["summary_complete"], "summary_complete"):
            return _fail("summary report incomplete or empty release_notes")
        validated = SummaryReport(notes, True)

    payload = json.dumps(asdict(validated), sort_keys=True)
    if a.out is not None:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _truncate_utf16(text: str, max_units: int) -> str:
    if _utf16_len(text) <= max_units:
        return text
    raw = text.encode("utf-16-le")
    cut = max_units * 2
    if cut >= 2 and 0xD800 <= int.from_bytes(raw[cut - 2 : cut], "little") <= 0xDBFF:
        cut -= 2
    return raw[:cut].decode("utf-16-le")


def _cmd_assemble_notes(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py assemble-notes")
    p.add_argument("--version", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--dry-run", required=True, choices=["true", "false"])
    p.add_argument("--operation", choices=[o.value for o in Operation], default="")
    p.add_argument("--decision-mode", required=True, choices=[m.value for m in DecisionMode])
    p.add_argument("--classification", default="")
    p.add_argument("--baseline-version", default="")
    p.add_argument("--baseline-commit", default="")
    p.add_argument("--repository", default="")
    p.add_argument("--notes-artifact", default="")
    p.add_argument("--commits-file", type=Path)
    p.add_argument("--summary-text-file", required=True, type=Path)
    p.add_argument("--attempts-json", required=True, type=Path)
    p.add_argument("--secrets-file", type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    a = p.parse_args(argv)

    decision_mode = DecisionMode(a.decision_mode)
    classification = Classification(a.classification) if a.classification else None
    dry_run = a.operation == Operation.DRY_RUN if a.operation else a.dry_run == "true"
    secrets = _load_secrets(a.secrets_file)

    attempts = [_as_dict(x, f"attempts[{i}]") for i, x in enumerate(_as_list(_load_json(a.attempts_json), "attempts"))]
    if _has_secret(attempts, secrets):
        return _fail("handoff rejected: verbatim secret containment detected in attempts")

    if not a.summary_text_file.is_file():
        return _fail("release notes rejected: mandatory summary file is missing")
    summary = a.summary_text_file.read_text(encoding="utf-8").strip()
    if not summary:
        return _fail("release notes rejected: mandatory user-facing summary must be non-blank")
    if any(s in summary for s in secrets):
        return _fail("release notes rejected: verbatim secret containment detected in summary")

    commits = [ln.strip() for ln in a.commits_file.read_text(encoding="utf-8").splitlines() if ln.strip()] if a.commits_file and a.commits_file.is_file() else []

    lines = [f"# Release {a.tag}", ""]
    lines.append(f"Interval: `{a.baseline_commit[:12]}..{a.commit[:12]}` (baseline `{a.baseline_version}`)" if a.baseline_version and a.baseline_commit else f"Commit: `{a.commit[:12]}`")
    lines.extend(["", "## Summary", "", summary, "", "## Commits", ""])
    if commits:
        lines.extend(f"- `{e.split(' ', 1)[0]}` {e.split(' ', 1)[1]}" if " " in e else f"- {e}" for e in commits)
    elif a.baseline_version and a.baseline_commit:
        lines.append(f"No new commits since baseline `{a.baseline_version}` (`{a.baseline_commit}`); promoting commit `{a.commit}` as `{a.tag}`.")
    else:
        lines.append(f"Promoting commit `{a.commit}` as `{a.tag}`.")
    notes = "\n".join(lines).rstrip() + "\n"
    if any(s in notes for s in secrets):
        return _fail("release notes rejected: verbatim secret containment detected")

    u16 = _utf16_len(notes)
    truncated = u16 > GITHUB_RELEASE_BODY_UTF16_LIMIT
    if not truncated:
        gh_body = notes
    else:
        cmp_url = f"https://github.com/{a.repository}/compare/{a.baseline_commit}...{a.commit}" if a.repository and a.baseline_commit else (f"https://github.com/{a.repository}/commits/{a.commit}" if a.repository else "")
        interval = f"{a.baseline_commit}..{a.commit}" if a.baseline_commit else a.commit
        footer_lines = [
            "## Full Commit List", "",
            f"This release includes **{len(commits)} commits**, exceeding GitHub Releases' {GITHUB_RELEASE_BODY_UTF16_LIMIT:,} UTF-16 code-unit body limit.",
            f"- Complete release notes: `release-notes.md` in workflow artifact `{a.notes_artifact or 'notes-artifact'}`",
            f"- Git interval: `{interval}`",
        ]
        if cmp_url:
            footer_lines.append(f"- Comparison: {cmp_url}")
        footer, header, prefix = "\n".join(footer_lines) + "\n", f"# Release {a.tag}\n\n", "## Summary\n\n"
        budget = GITHUB_RELEASE_BODY_UTF16_LIMIT - _utf16_len(header) - _utf16_len(prefix) - _utf16_len(footer) - 34
        gh_body = f"{header}{prefix}{_truncate_utf16(summary, max(budget, 0)).rstrip()}\n\n{footer}"
    if any(s in gh_body for s in secrets):
        return _fail("release notes rejected: verbatim secret containment detected")

    handoff = ReleaseHandoff(a.version, a.tag, a.commit, dry_run, decision_mode, classification, a.baseline_version, a.baseline_commit, len(commits), truncated, attempts)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    (a.out_dir / "release-notes.md").write_text(notes, encoding="utf-8")
    (a.out_dir / "github-release-body.md").write_text(gh_body, encoding="utf-8")
    (a.out_dir / "release-handoff.json").write_text(json.dumps(handoff.to_wire(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"commit_count": len(commits), "notes_truncated_for_github_release": truncated, "utf16_length": u16}, sort_keys=True))
    return 0


COMMANDS: dict[Command, Callable[[list[str]], int]] = {
    Command.SEMVER: _cmd_semver,
    Command.EXPORT_TREE: _cmd_export_tree,
    Command.VALIDATE_REPORT: _cmd_validate_report,
    Command.ASSEMBLE_NOTES: _cmd_assemble_notes,
}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in ("-h", "--help"):
        print(f"Usage: judge_logic.py <{'|'.join(c.value for c in Command)}> [options]")
        return 0
    try:
        cmd = Command(args[0])
    except ValueError:
        return _fail(f"unknown subcommand: {args[0]!r}")
    try:
        return COMMANDS[cmd](args[1:])
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        return _fail(str(exc))


if __name__ == "__main__":
    sys.exit(main())
