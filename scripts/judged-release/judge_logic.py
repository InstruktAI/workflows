#!/usr/bin/env python3
"""Pure-data deterministic logic for the judged-release shared workflow.

Stdlib-only, zero-subprocess, zero-network helper invoked by
scripts/judged-release/*.sh across six subcommands: semver, export-tree,
validate-report, verify-auth-chain, assemble-notes, and scrub.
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
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path

SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
TRUSTED_EVENTS = frozenset({"schedule", "push", "workflow_dispatch"})
AUTH_ARTIFACT_PREFIX = "codex-auth-"
AUTH_SCHEMA_VERSION = 1
GITHUB_RELEASE_BODY_UTF16_LIMIT = 125_000
DEFAULT_KEEPALIVE_DAYS = 7


class Command(StrEnum):
    SEMVER = "semver"
    EXPORT_TREE = "export-tree"
    VALIDATE_REPORT = "validate-report"
    VERIFY_AUTH_CHAIN = "verify-auth-chain"
    ASSEMBLE_NOTES = "assemble-notes"
    SCRUB = "scrub"


class Operation(StrEnum):
    RELEASE = "release"
    DRY_RUN = "dry-run"
    SEED = "seed"
    RESEED = "reseed"


class DecisionMode(StrEnum):
    JUDGED = "judged"
    FIRST_RELEASE = "first-release"
    STATED = "stated"
    NO_CHANGE = "no-change"
    NO_RELEASE = "no-release"
    SEED = "seed"
    RESEED = "reseed"


class Classification(StrEnum):
    NONE = "none"
    PATCH = "patch"
    MINOR = "minor"
    MAJOR = "major"


class ChangeType(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    REMOVED = "removed"


class AuthPhase(StrEnum):
    SEEDED = "seeded"
    BEGUN = "begun"
    SETTLED = "settled"


class Provider(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"


class AiTask(StrEnum):
    NONE = "none"
    JUDGE = "judge"
    SUMMARY = "summary"


class SemverMode(StrEnum):
    CAPTURE = "capture"
    STEP = "step"


class AuthCheckMode(StrEnum):
    CHECK = "check"
    RESTORE = "restore"
    SEED = "seed"
    RESEED = "reseed"


class AuthStatus(StrEnum):
    OK = "ok"
    EXISTS = "exists"
    MISSING = "missing"
    UNSETTLED = "unsettled"
    INVALID = "invalid"


PHASE_ORDER: dict[AuthPhase, int] = {AuthPhase.SEEDED: 0, AuthPhase.BEGUN: 1, AuthPhase.SETTLED: 2}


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
class AuthRecord:
    artifact_id: int
    name: str
    digest: str
    phase: AuthPhase
    generation: int
    run_id: int
    run_attempt: int
    refreshed_at: datetime
    refreshed_at_raw: str
    reseed: bool
    predecessor: dict[str, object] | None
    begin_checkpoint: dict[str, object] | None
    age_recipient_sha256: str


@dataclass(frozen=True)
class ReleaseHandoff:
    version: str
    tag: str
    commit: str
    dry_run: bool
    decision_mode: DecisionMode
    classification: Classification | None
    provider: Provider | None
    baseline_version: str
    baseline_commit: str
    commit_count: int
    notes_truncated_for_github_release: bool
    attempts: list[dict[str, object]]

    def to_wire(self) -> dict[str, object]:
        data = asdict(self)
        data["decision_mode"] = self.decision_mode.value
        data["classification"] = self.classification.value if self.classification is not None else ""
        data["provider"] = self.provider.value if self.provider is not None else ""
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


def _as_int(v: object, label: str) -> int:
    if type(v) is not int:
        raise ValueError(f"{label} must be an integer")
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


def _parse_iso_utc(raw: str, label: str) -> datetime:
    dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    if dt.tzinfo is None:
        raise ValueError(f"{label} must include timezone offset")
    return dt.astimezone(timezone.utc)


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
        if a.version:
            raw_v = a.version[len(a.tag_prefix) :] if a.tag_prefix and a.version.startswith(a.tag_prefix) else a.version
            stated = _parse_semver(raw_v)
            if str(stated) in recorded:
                return _fail(f"stated version {stated} is already present in recorded releases or Git tags")
            if base is not None and stated <= base.version:
                return _fail(f"stated version {stated} must be strictly greater than baseline {base.version}")
            task = AiTask.NONE if base and a.captured_sha == base.commit else AiTask.SUMMARY
            dec = VersionDecision(DecisionMode.STATED, task, str(base.version) if base else "", base.commit if base else "", "", str(stated), rec_sorted)
        elif base is None:
            if not a.initial_version:
                return _fail("first release requires a valid stable SemVer in initial-version")
            declared = _parse_semver(a.initial_version)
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


def _run_provenance_ok(run: dict[str, object], repo: str, branch: str, wf_path: str) -> bool:
    r_obj, h_obj = run.get("repository"), run.get("head_repository")
    if not isinstance(r_obj, dict) or r_obj.get("full_name") != repo:
        return False
    if isinstance(h_obj, dict) and (h_obj.get("full_name") != repo or bool(h_obj.get("fork", False))):
        return False
    return run.get("head_branch") == branch and run.get("event") in TRUSTED_EVENTS and run.get("path") == wf_path


def _parse_envelope(
    art: dict[str, object], run: dict[str, object], env_dir: Path, repo: str, branch: str, wf_path: str, rcpt: str
) -> AuthRecord | None:
    aid, name = _as_int(art["id"], "artifact.id"), _as_str(art["name"], "artifact.name")
    digest = art["digest"] if isinstance(art.get("digest"), str) else ""
    ep, cp = env_dir / str(aid) / "auth-envelope.json", env_dir / str(aid) / "auth-state.age"
    if not ep.is_file() or not cp.is_file():
        return None
    env = _as_dict(_load_json(ep), "envelope")
    keys = {"schema_version", "phase", "generation", "workflow_producer", "predecessor", "begin_checkpoint", "ciphertext_sha256", "age_recipient_sha256", "refreshed_at", "reseed"}
    if set(env) != keys or _as_int(env["schema_version"], "schema_version") != AUTH_SCHEMA_VERSION:
        return None
    phase, gen = AuthPhase(_as_str(env["phase"], "phase")), _as_int(env["generation"], "generation")
    env_rcpt, ct_sha = _as_str(env["age_recipient_sha256"], "age_recipient_sha256"), _as_str(env["ciphertext_sha256"], "ciphertext_sha256")
    if gen < 0 or env_rcpt != rcpt or not SHA256_RE.fullmatch(ct_sha) or hashlib.sha256(cp.read_bytes()).hexdigest() != ct_sha:
        return None
    prod = _as_dict(env["workflow_producer"], "workflow_producer")
    rid, ratt, patt = _as_int(run["id"], "run.id"), _as_int(run.get("run_attempt", 1), "run.run_attempt"), _as_int(prod.get("run_attempt"), "producer.run_attempt")
    if (
        prod.get("repository") != repo or prod.get("workflow_path") != wf_path or prod.get("event") != run.get("event")
        or prod.get("ref") != f"refs/heads/{branch}" or prod.get("run_id") != rid or prod.get("head_sha") != run.get("head_sha")
        or not (1 <= patt <= ratt)
    ):
        return None
    ref_raw = _as_str(env["refreshed_at"], "refreshed_at")
    return AuthRecord(
        aid, name, digest, phase, gen, rid, patt, _parse_iso_utc(ref_raw, "refreshed_at"), ref_raw,
        _as_bool(env["reseed"], "reseed"),
        None if env["predecessor"] is None else _as_dict(env["predecessor"], "predecessor"),
        None if env["begin_checkpoint"] is None else _as_dict(env["begin_checkpoint"], "begin_checkpoint"),
        env_rcpt,
    )


def _rec_ref(r: AuthRecord) -> dict[str, object]:
    return {"artifact_id": r.artifact_id, "name": r.name, "digest": r.digest, "generation": r.generation, "run_id": r.run_id, "run_attempt": r.run_attempt, "age_recipient_sha256": r.age_recipient_sha256}


def _validate_active_chain(active: list[AuthRecord], by_id: dict[int, AuthRecord], rcpt: str) -> tuple[AuthStatus, str] | None:
    seen: set[tuple[int, AuthPhase]] = set()
    begun: dict[int, AuthRecord] = {}
    settled: dict[int, AuthRecord] = {}
    for r in active:
        if (r.generation, r.phase) in seen:
            return AuthStatus.INVALID, f"duplicate {r.phase.value} at generation {r.generation}; run operation=reseed"
        seen.add((r.generation, r.phase))
        if r.phase == AuthPhase.BEGUN:
            begun[r.generation] = r
        elif r.phase == AuthPhase.SETTLED:
            if r.begin_checkpoint is None or r.begin_checkpoint.get("generation") != r.generation:
                return AuthStatus.INVALID, f"settled generation {r.generation} missing matching begin_checkpoint; run operation=reseed"
            settled[r.generation] = r
    for gen, b in sorted(begun.items()):
        s = settled.get(gen)
        if s is None or s.begin_checkpoint is None:
            return AuthStatus.UNSETTLED, f"unsettled begun checkpoint at generation {gen}; run operation=reseed"
        cp = s.begin_checkpoint
        if cp.get("artifact_id") != b.artifact_id or cp.get("generation") != b.generation or (b.digest and cp.get("digest") not in (None, "", b.digest)):
            return AuthStatus.INVALID, f"settled generation {gen} mismatches begun checkpoint; run operation=reseed"
    for r in active:
        if r.predecessor is None:
            if r.phase != AuthPhase.SEEDED:
                return AuthStatus.INVALID, f"{r.phase.value} at generation {r.generation} missing predecessor; run operation=reseed"
            continue
        pgen, pid = r.predecessor.get("generation"), r.predecessor.get("artifact_id")
        if type(pgen) is not int or pgen >= r.generation or r.predecessor.get("age_recipient_sha256") != rcpt:
            return AuthStatus.INVALID, f"invalid predecessor link at generation {r.generation}; run operation=reseed"
        if type(pid) is int and pid in by_id:
            pred = by_id[pid]
            if pred.generation != pgen or (pred.digest and r.predecessor.get("digest") not in (None, "", pred.digest)):
                return AuthStatus.INVALID, f"predecessor digest/generation mismatch at generation {r.generation}; run operation=reseed"
    return None


def _cmd_verify_auth_chain(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py verify-auth-chain")
    p.add_argument("--mode", required=True, choices=[m.value for m in AuthCheckMode])
    p.add_argument("--artifacts-json", required=True, type=Path)
    p.add_argument("--runs-json", required=True, type=Path)
    p.add_argument("--envelopes-dir", required=True, type=Path)
    p.add_argument("--repository", required=True)
    p.add_argument("--default-branch", required=True)
    p.add_argument("--workflow-path", required=True)
    p.add_argument("--recipient-sha256", required=True)
    p.add_argument("--now-iso", default="")
    p.add_argument("--keepalive-days", type=int, default=DEFAULT_KEEPALIVE_DAYS)
    a = p.parse_args(argv)
    mode = AuthCheckMode(a.mode)
    if not SHA256_RE.fullmatch(a.recipient_sha256):
        return _fail("invalid --recipient-sha256")

    now = _parse_iso_utc(a.now_iso, "--now-iso") if a.now_iso else datetime.now(timezone.utc)
    runs_map = _as_dict(_load_json(a.runs_json), "runs")
    verified: list[AuthRecord] = []
    expired_n = rejected_n = 0
    for i, item in enumerate(_as_list(_load_json(a.artifacts_json), "artifacts")):
        art = _as_dict(item, f"artifacts[{i}]")
        name = art.get("name")
        if not isinstance(name, str) or not name.startswith(AUTH_ARTIFACT_PREFIX):
            continue
        if bool(art.get("expired", False)):
            expired_n += 1
            continue
        wf = art.get("workflow_run")
        run = runs_map.get(str(wf["id"])) if isinstance(wf, dict) and type(wf.get("id")) is int else None
        if not isinstance(run, dict) or not _run_provenance_ok(run, a.repository, a.default_branch, a.workflow_path):
            rejected_n += 1
            continue
        try:
            rec = _parse_envelope(art, run, a.envelopes_dir, a.repository, a.default_branch, a.workflow_path, a.recipient_sha256)
        except ValueError:
            rec = None
        if rec is None:
            rejected_n += 1
        else:
            verified.append(rec)

    verified.sort(key=lambda r: (r.generation, PHASE_ORDER[r.phase], r.artifact_id))
    max_gen = max((r.generation for r in verified), default=-1)
    meta: dict[str, object] = {"expired_count": expired_n, "rejected_count": rejected_n}

    def emit(payload: dict[str, object], ok: bool) -> int:
        print(json.dumps({**payload, **meta}, sort_keys=True))
        return 0 if (ok or mode == AuthCheckMode.CHECK) else 1

    if mode == AuthCheckMode.SEED:
        if verified:
            return emit({"status": AuthStatus.EXISTS, "allowed": False, "reason": "live verified Codex auth stream exists; use operation=reseed"}, False)
        return emit({"status": AuthStatus.OK, "allowed": True, "next_generation": 0, "reseed": False, "predecessor": None}, True)
    if mode == AuthCheckMode.RESEED:
        restorable = [r for r in verified if r.phase in (AuthPhase.SEEDED, AuthPhase.SETTLED)]
        return emit({"status": AuthStatus.OK, "allowed": True, "next_generation": max_gen + 1, "reseed": True, "predecessor": _rec_ref(restorable[-1]) if restorable else None}, True)
    if not verified:
        return emit({"status": AuthStatus.MISSING, "needs_refresh": False, "reason": "no live verified Codex auth stream; run operation=seed or reseed"}, False)

    boundary = max((r.generation for r in verified if r.phase == AuthPhase.SEEDED and r.reseed), default=-1)
    active = [r for r in verified if r.generation >= boundary]
    err = _validate_active_chain(active, {r.artifact_id: r for r in verified}, a.recipient_sha256)
    if err is not None:
        return emit({"status": err[0], "needs_refresh": False, "reason": err[1]}, False)
    restorable_active = [r for r in active if r.phase in (AuthPhase.SEEDED, AuthPhase.SETTLED)]
    if not restorable_active:
        return emit({"status": AuthStatus.MISSING, "needs_refresh": False, "reason": "no restorable seeded or settled record; run operation=reseed"}, False)
    head = restorable_active[-1]
    age = now - head.refreshed_at
    return emit(
        {
            "status": AuthStatus.OK,
            "head": _rec_ref(head),
            "head_artifact_id": head.artifact_id,
            "head_generation": head.generation,
            "next_generation": max_gen + 1,
            "refreshed_at": head.refreshed_at_raw,
            "age_days": round(age.total_seconds() / 86400.0, 2),
            "needs_refresh": age >= timedelta(days=a.keepalive_days),
        },
        True,
    )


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
    p.add_argument("--provider", default="")
    p.add_argument("--baseline-version", default="")
    p.add_argument("--baseline-commit", default="")
    p.add_argument("--repository", default="")
    p.add_argument("--notes-artifact", default="")
    p.add_argument("--commits-file", type=Path)
    p.add_argument("--summary-text-file", type=Path)
    p.add_argument("--attempts-json", required=True, type=Path)
    p.add_argument("--secrets-file", type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    a = p.parse_args(argv)

    decision_mode = DecisionMode(a.decision_mode)
    classification = Classification(a.classification) if a.classification else None
    provider = Provider(a.provider) if a.provider else None
    dry_run = a.operation == Operation.DRY_RUN if a.operation else a.dry_run == "true"
    secrets = _load_secrets(a.secrets_file)
    attempts = [_as_dict(x, f"attempts[{i}]") for i, x in enumerate(_as_list(_load_json(a.attempts_json), "attempts"))]
    if _has_secret(attempts, secrets):
        return _fail("handoff rejected: verbatim secret containment detected in attempts")

    commits = [ln.strip() for ln in a.commits_file.read_text(encoding="utf-8").splitlines() if ln.strip()] if a.commits_file and a.commits_file.exists() else []
    summary = a.summary_text_file.read_text(encoding="utf-8").strip() if a.summary_text_file and a.summary_text_file.exists() else ""

    lines = [f"# Release {a.tag}", ""]
    lines.append(f"Interval: `{a.baseline_commit[:12]}..{a.commit[:12]}` (baseline `{a.baseline_version}`)" if a.baseline_version and a.baseline_commit else f"Commit: `{a.commit[:12]}`")
    lines.append("")
    if summary:
        lines.extend(["## Summary", "", summary, ""])
    lines.extend(["## Commits", ""])
    if commits:
        lines.extend(f"- `{e.split(' ', 1)[0]}` {e.split(' ', 1)[1]}" if " " in e else f"- {e}" for e in commits)
    else:
        lines.append(f"No new commits since baseline `{a.baseline_version}` (`{a.baseline_commit}`); promoting commit `{a.commit}` as `{a.tag}`.")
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
        footer, header = "\n".join(footer_lines) + "\n", f"# Release {a.tag}\n\n"
        if summary:
            prefix = "## Summary\n\n"
            budget = GITHUB_RELEASE_BODY_UTF16_LIMIT - _utf16_len(header) - _utf16_len(prefix) - _utf16_len(footer) - 34
            gh_body = f"{header}{prefix}{_truncate_utf16(summary, max(budget, 0)).rstrip()}\n\n{footer}"
        else:
            gh_body = f"{header}{footer}"

    handoff = ReleaseHandoff(a.version, a.tag, a.commit, dry_run, decision_mode, classification, provider, a.baseline_version, a.baseline_commit, len(commits), truncated, attempts)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    (a.out_dir / "release-notes.md").write_text(notes, encoding="utf-8")
    (a.out_dir / "github-release-body.md").write_text(gh_body, encoding="utf-8")
    (a.out_dir / "release-handoff.json").write_text(json.dumps(handoff.to_wire(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"commit_count": len(commits), "notes_truncated_for_github_release": truncated, "utf16_length": u16}, sort_keys=True))
    return 0


def _cmd_scrub(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="judge_logic.py scrub")
    p.add_argument("--secrets-file", type=Path)
    a = p.parse_args(argv)
    text = sys.stdin.read()
    for secret in sorted(_load_secrets(a.secrets_file), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    sys.stdout.write(text)
    return 0


COMMANDS: dict[Command, Callable[[list[str]], int]] = {
    Command.SEMVER: _cmd_semver,
    Command.EXPORT_TREE: _cmd_export_tree,
    Command.VALIDATE_REPORT: _cmd_validate_report,
    Command.VERIFY_AUTH_CHAIN: _cmd_verify_auth_chain,
    Command.ASSEMBLE_NOTES: _cmd_assemble_notes,
    Command.SCRUB: _cmd_scrub,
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
