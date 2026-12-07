"""Scenario-bound functional acceptance tests for judged-release.

Drives real scripts/judged-release/*.sh and judge_logic.py entrypoints against
deterministic local git repos, faking only external process/network boundaries
(gh on PATH and claude at TOOL_BIN_DIR/claude).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from typing import Any

import pytest

SPEC_ID = "project/workflows/spec/feature/release/judged-release"
SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts" / "judged-release"
DUMMY_CLAUDE_TOKEN = "dummy-claude-subscription-token"
DUMMY_GITHUB_TOKEN = "dummy-github-token"
TIMEOUT_S = 30
BASE_RELEASES: list[dict[str, Any]] = [
    {"tag_name": "v0.2.0", "draft": False, "prerelease": False, "published_at": "2026-01-01T12:00:00Z"}
]
BASE_TAGS: list[dict[str, Any]] = [{"ref": "refs/tags/v0.2.0"}]


@dataclass(frozen=True)
class FixtureRepo:
    path: Path
    baseline_sha: str
    head_sha: str


@dataclass(frozen=True)
class PipelineResult:
    guard_rc: int
    guard_stderr: str
    guard_out: dict[str, str]
    capture_out: dict[str, str]
    judge_rc: int | None
    judge_out: dict[str, str]
    decide_rc: int
    decide_stderr: str
    decide_out: dict[str, str]
    evidence_dir: Path
    handoff_dir: Path
    step_summary: str


def _run(cmd: list[str], extra_env: dict[str, str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env={**os.environ, **extra_env}, capture_output=True, text=True, timeout=TIMEOUT_S, check=check)


def _git(repo: Path, *args: str, date: str = "2026-01-01T00:00:00Z") -> str:
    env = {
        "GIT_AUTHOR_NAME": "Test Maintainer", "GIT_AUTHOR_EMAIL": "maintainer@example.com", "GIT_AUTHOR_DATE": date,
        "GIT_COMMITTER_NAME": "Test Maintainer", "GIT_COMMITTER_EMAIL": "maintainer@example.com", "GIT_COMMITTER_DATE": date,
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    return _run(["git", "-C", str(repo), *args], env, check=True).stdout.strip()


def _init_repo(tmp_path: Path, *, with_second_commit: bool = True, tag_baseline: bool = True) -> FixtureRepo:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "-c", "init.defaultBranch=main", "init", "-q")
    # Persist core.abbrev=7 locally so capture.sh's `git log --format='%h %s'` is stable across git versions.
    for k, v in (("user.name", "Test Maintainer"), ("user.email", "maintainer@example.com"), ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.autocrlf", "false"), ("core.abbrev", "7")):
        _git(repo, "config", k, v)
    (repo / "app.py").write_text("def greet() -> str:\n    return 'hello'\n", encoding="utf-8", newline="\n")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-q", "-m", "feat: initial greeting helper", date="2026-01-01T00:00:00Z")
    baseline_sha = _git(repo, "rev-parse", "HEAD")
    if tag_baseline:
        _git(repo, "tag", "v0.2.0", baseline_sha)
    head_sha = baseline_sha
    if with_second_commit:
        (repo / "app.py").write_text("def greet(name: str = 'world') -> str:\n    return f'hello {name}'\n", encoding="utf-8", newline="\n")
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-q", "-m", "feat: support custom greeting target", date="2026-01-02T00:00:00Z")
        head_sha = _git(repo, "rev-parse", "HEAD")
    return FixtureRepo(path=repo, baseline_sha=baseline_sha, head_sha=head_sha)


def _write_fake_gh(bin_dir: Path, releases: list[dict[str, Any]], tags: list[dict[str, Any]]) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(
        f"#!/bin/sh\ncase \"$4\" in\n  */releases*) cat <<'JSON'\n{json.dumps([releases])}\nJSON\n    ;;\n  *) cat <<'JSON'\n{json.dumps([tags])}\nJSON\n    ;;\nesac\n",
        encoding="utf-8",
        newline="\n",
    )
    gh.chmod(0o755)


def _write_fake_claude(tool_bin_dir: Path, payload: dict[str, Any], *, sentinel: Path | None = None) -> None:
    # Placed in TOOL_BIN_DIR because run-claude.sh invokes `${TOOL_BIN_DIR}/claude` under `env -i`.
    tool_bin_dir.mkdir(parents=True, exist_ok=True)
    body = ["#!/bin/sh"]
    if sentinel is not None:
        body.append(f": > '{sentinel}'")
    body.append(f"cat <<'JSON'\n{json.dumps(payload)}\nJSON")
    claude = tool_bin_dir / "claude"
    claude.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")
    claude.chmod(0o755)


def _parse_kv(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)


def _judge_payload(cls: str, rationale: str, notes: str, *, complete: bool = True, changes: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {
        "is_error": False,
        "structured_output": {
            "classification": cls, "rationale": rationale, "contract_changes": changes or [],
            "release_notes": notes, "assessment_complete": complete,
        },
    }


def _run_pipeline(
    tmp_path: Path,
    repo: FixtureRepo,
    *,
    releases: list[dict[str, Any]],
    tags: list[dict[str, Any]],
    claude_payload: dict[str, Any] | None = None,
    claude_sentinel: Path | None = None,
    operation: str = "release",
    version_input: str = "",
    summary_input: str = "",
    initial_version_input: str = "",
) -> PipelineResult:
    fake_gh_dir, tool_bin_dir = tmp_path / "fake-gh", tmp_path / "tool-bin"
    _write_fake_gh(fake_gh_dir, releases, tags)
    if claude_payload is not None:
        _write_fake_claude(tool_bin_dir, claude_payload, sentinel=claude_sentinel)

    work_dir, handoff_dir = tmp_path / "work", tmp_path / "handoff"
    evidence_dir, attempt_dir = work_dir / "evidence", work_dir / "attempt"
    g_out, c_out, j_out, d_out, summary_p = (tmp_path / n for n in ("g.out", "c.out", "j.out", "d.out", "summary.md"))
    for p in (g_out, c_out, j_out, d_out, summary_p):
        p.write_text("", encoding="utf-8")

    g = _run([str(SCRIPTS_DIR / "guard.sh")], {
        "EVENT_NAME": "workflow_dispatch", "DEFAULT_BRANCH": "main", "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": repo.head_sha, "OPERATION": operation, "VERSION_INPUT": version_input,
        "SUMMARY_INPUT": summary_input, "TAG_PREFIX": "v", "GITHUB_OUTPUT": str(g_out),
    })
    guard_out = _parse_kv(g_out)
    if g.returncode != 0:
        return PipelineResult(g.returncode, g.stderr, guard_out, {}, None, {}, -1, "", {}, evidence_dir, handoff_dir, "")

    _run([str(SCRIPTS_DIR / "capture.sh")], {
        "PATH": f"{fake_gh_dir}:{os.environ['PATH']}", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "REPO_DIR": str(repo.path), "SCRIPTS_DIR": str(SCRIPTS_DIR), "OUT_DIR": str(evidence_dir),
        "REPO": "example-org/example-repo", "CAPTURED_SHA": guard_out["captured_sha"],
        "TAG_PREFIX": guard_out["tag_prefix"], "VERSION_INPUT": version_input,
        "INITIAL_VERSION_INPUT": initial_version_input, "GITHUB_OUTPUT": str(c_out),
    }, check=True)
    cap_out = _parse_kv(c_out)

    j_rc: int | None = None
    j_res, judge_out = "skipped", {}
    if cap_out["ai_task"] != "none":
        j = _run([str(SCRIPTS_DIR / "run-claude.sh")], {
            "SCRIPTS_DIR": str(SCRIPTS_DIR), "EVIDENCE_DIR": str(evidence_dir), "ATTEMPT_DIR": str(attempt_dir),
            "TOOL_BIN_DIR": str(tool_bin_dir), "AI_TASK": cap_out["ai_task"],
            "CLAUDE_CODE_OAUTH_TOKEN": DUMMY_CLAUDE_TOKEN, "GITHUB_OUTPUT": str(j_out),
        })
        j_rc, j_res, judge_out = j.returncode, ("success" if j.returncode == 0 else "failure"), _parse_kv(j_out)

    d = _run([str(SCRIPTS_DIR / "decide.sh")], {
        "SCRIPTS_DIR": str(SCRIPTS_DIR), "WORK_DIR": str(work_dir), "OUT_DIR": str(handoff_dir),
        "REPO": "example-org/example-repo", "CAPTURED_SHA": guard_out["captured_sha"],
        "OPERATION": guard_out["operation"], "TAG_PREFIX": guard_out["tag_prefix"],
        "DECISION_MODE": cap_out["decision_mode"], "AI_TASK": cap_out["ai_task"],
        "BASELINE_VERSION": cap_out["baseline_version"], "BASELINE_COMMIT": cap_out["baseline_commit"],
        "DECLARED_VERSION": cap_out["declared_version"], "STATED_VERSION": cap_out["stated_version"],
        "SUMMARY_INPUT": summary_input, "CLAUDE_CODE_OAUTH_TOKEN": DUMMY_CLAUDE_TOKEN,
        "GITHUB_TOKEN": DUMMY_GITHUB_TOKEN, "JUDGE_RESULT": j_res, "JUDGE_VALID": judge_out.get("valid", ""),
        "NOTES_ARTIFACT": "judged-release-notes-test-1", "GITHUB_OUTPUT": str(d_out), "GITHUB_STEP_SUMMARY": str(summary_p),
    })
    return PipelineResult(
        g.returncode, g.stderr, guard_out, cap_out, j_rc, judge_out,
        d.returncode, d.stderr, _parse_kv(d_out), evidence_dir, handoff_dir, summary_p.read_text(encoding="utf-8"),
    )


def _rendered_notes(result: PipelineResult) -> dict[str, list[str]]:
    notes = (result.handoff_dir / "release-notes.md").read_text(encoding="utf-8")
    assert (result.handoff_dir / "github-release-body.md").read_text(encoding="utf-8") == notes
    return {"release_notes": notes.split("\n"), "step_summary": result.step_summary.split("\n")}


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR1")
def test_judged_release_decides_version_and_handoff(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS,
        claude_payload=_judge_payload(
            "minor", "Added optional name parameter to greet().",
            "Added an optional `name` parameter to `greet()` so callers can customize the greeting target.",
            changes=[{"surface": "python-api", "item": "greet(name)", "change_type": "added", "details": "Optional name argument."}],
        ),
    )
    assert (res.guard_rc, res.judge_rc, res.decide_rc) == (0, 0, 0)
    assert res.decide_out["released"] == "true" and res.decide_out["version"] == "0.3.0" and res.decide_out["tag"] == "v0.3.0"
    assert res.guard_out["captured_sha"] == repo.head_sha and res.decide_out["decision_mode"] == "judged"
    assert res.decide_out["classification"] == "minor" and res.decide_out["dry_run"] == "false"
    handoff = json.loads((res.handoff_dir / "release-handoff.json").read_text(encoding="utf-8"))
    assert (handoff["version"], handoff["tag"], handoff["commit"], handoff["baseline_version"], handoff["baseline_commit"]) == ("0.3.0", "v0.3.0", repo.head_sha, "0.2.0", repo.baseline_sha)
    assert handoff["commit_count"] == 1 and handoff["dry_run"] is False and handoff["notes_truncated_for_github_release"] is False and "provider" not in handoff
    assert _rendered_notes(res) == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR2")
def test_none_classification_hands_over_no_version(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS,
        claude_payload=_judge_payload("none", "Internal cleanup with no public behavior change.", ""),
    )
    assert (res.guard_rc, res.judge_rc, res.decide_rc) == (0, 0, 0)
    assert (res.decide_out["released"], res.decide_out["version"], res.decide_out["tag"]) == ("false", "", "")
    assert (res.decide_out["decision_mode"], res.decide_out["classification"]) == ("no-release", "none")
    assert not (res.handoff_dir / "release-notes.md").exists()
    assert res.step_summary.split("\n") == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR4")
def test_invalid_judgment_or_summary_fails_without_version(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS,
        claude_payload=_judge_payload("minor", "Partial inspection only.", "   ", complete=False),
    )
    assert res.guard_rc == 0 and res.judge_rc != 0 and res.judge_out["valid"] == "false" and res.decide_rc != 0
    assert (res.decide_out["released"], res.decide_out["version"], res.decide_out["tag"]) == ("false", "", "")
    assert not (res.handoff_dir / "release-notes.md").exists() and not (res.handoff_dir / "release-handoff.json").exists()
    assert {"step_summary": res.step_summary.split("\n"), "stderr": res.decide_stderr.split("\n")} == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR5")
def test_first_release_uses_declared_version_with_claude_summary(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path, tag_baseline=False)
    res = _run_pipeline(
        tmp_path, repo, releases=[], tags=[], initial_version_input="0.1.0",
        claude_payload={"is_error": False, "structured_output": {"release_notes": "Initial public release introducing the `greet()` helper with customizable target names.", "summary_complete": True}},
    )
    assert (res.guard_rc, res.judge_rc, res.decide_rc) == (0, 0, 0)
    assert (res.decide_out["released"], res.decide_out["version"], res.decide_out["tag"], res.decide_out["decision_mode"]) == ("true", "0.1.0", "v0.1.0", "first-release")
    handoff = json.loads((res.handoff_dir / "release-handoff.json").read_text(encoding="utf-8"))
    assert handoff["commit_count"] == 2 and handoff["baseline_version"] == ""
    assert _rendered_notes(res) == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR6")
def test_stated_version_and_summary_skips_claude(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    sentinel = tmp_path / "claude-invoked"
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS,
        claude_payload={"is_error": False, "structured_output": {}}, claude_sentinel=sentinel,
        version_input="1.0.0", summary_input="First stable 1.0.0 release with customizable greetings.",
    )
    assert res.guard_rc == 0 and res.decide_rc == 0 and res.judge_rc is None and not sentinel.exists()
    assert (res.capture_out["decision_mode"], res.capture_out["ai_task"]) == ("stated", "none")
    assert (res.decide_out["released"], res.decide_out["version"], res.decide_out["tag"], res.decide_out["decision_mode"]) == ("true", "1.0.0", "v1.0.0", "stated")
    assert json.loads((res.handoff_dir / "release-handoff.json").read_text(encoding="utf-8"))["commit_count"] == 1
    assert _rendered_notes(res) == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR7")
def test_dry_run_emits_release_outputs_with_dry_run_signal(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS, operation="dry-run",
        claude_payload=_judge_payload(
            "patch", "Compatible greeting fix.", "Fixed default greeting formatting in `greet()`.",
            changes=[{"surface": "python-api", "item": "greet", "change_type": "modified", "details": "Fixed formatting."}],
        ),
    )
    assert (res.guard_rc, res.judge_rc, res.decide_rc) == (0, 0, 0)
    assert (res.decide_out["released"], res.decide_out["dry_run"], res.decide_out["version"], res.decide_out["tag"]) == ("true", "true", "0.2.1", "v0.2.1")
    assert (res.decide_out["decision_mode"], res.decide_out["classification"]) == ("judged", "patch")
    assert json.loads((res.handoff_dir / "release-handoff.json").read_text(encoding="utf-8"))["dry_run"] is True
    assert _rendered_notes(res) == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR8")
def test_no_change_skips_claude_without_version(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path, with_second_commit=False)
    sentinel = tmp_path / "claude-invoked"
    res = _run_pipeline(
        tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS,
        claude_payload={"is_error": False, "structured_output": {}}, claude_sentinel=sentinel,
    )
    assert res.guard_rc == 0 and res.decide_rc == 0 and res.judge_rc is None and not sentinel.exists() and not res.evidence_dir.exists()
    assert (res.capture_out["decision_mode"], res.capture_out["ai_task"]) == ("no-change", "none")
    assert (res.decide_out["released"], res.decide_out["version"], res.decide_out["tag"], res.decide_out["decision_mode"]) == ("false", "", "", "no-change")
    assert res.step_summary.split("\n") == snapshot


@pytest.mark.functional
@pytest.mark.spec(SPEC_ID, "UC-JR10")
def test_unpaired_version_or_summary_fails_at_admission(tmp_path: Path, snapshot: Any) -> None:
    repo = _init_repo(tmp_path)
    res = _run_pipeline(tmp_path, repo, releases=BASE_RELEASES, tags=BASE_TAGS, version_input="1.0.0", summary_input="   \t\n ")
    assert res.guard_rc != 0 and res.guard_out == {}
    assert res.guard_stderr.split("\n") == snapshot
