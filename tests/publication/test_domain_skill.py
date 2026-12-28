"""Functional tests for the domain-skill commands the shared workflows run.

Each test drives scripts/company-skill/domain.py with the released instrukt
binary against a synthetic repository and a local bare remote.
"""

from __future__ import annotations

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
from typing import Any
import zipfile

import pytest

SPEC_ID = "project/workflows/spec/feature/publication/domain-skill"
REPO = Path(__file__).resolve().parents[2]
DOMAIN_CLI = REPO / "scripts" / "company-skill" / "domain.py"
FIXTURE = REPO / "test" / "fixtures" / "domain-skill"
ORDERS = "docs/domain/workshop/policy/orders.md"
INDEX = "docs/domain/workshop/index.yaml"
CATALOG = ".claude-plugin/marketplace.json"
MAIN = "refs/heads/main"

pytestmark = pytest.mark.functional


def _run(cwd: Path, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False, timeout=120)


def _git(cwd: Path, *args: str) -> str:
    result = _run(cwd, "git", *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@dataclass(frozen=True)
class Workshop:
    """A maintainer's checkout, its remote, and the released renderer."""

    checkout: Path
    remote: Path
    instrukt: Path

    def commit(self, message: str) -> None:
        _git(self.checkout, "add", "--all")
        _git(self.checkout, "commit", "--quiet", "-m", message)

    def merge(self, message: str) -> None:
        self.commit(message)
        _git(self.checkout, "push", "--quiet", "origin", "HEAD:main")

    def edit(self, path: str, old: str, new: str) -> None:
        target = self.checkout / path
        text = target.read_text(encoding="utf-8")
        assert old in text
        target.write_text(text.replace(old, new), encoding="utf-8")

    def cli(self, command: str, *args: str) -> subprocess.CompletedProcess[str]:
        return _run(self.checkout, sys.executable, "-I", str(DOMAIN_CLI), command, "--root", str(self.checkout), "--instrukt-bin", str(self.instrukt), *args)

    def publish(self) -> dict[str, str]:
        output = self.checkout.parent / "publish-output"
        output.unlink(missing_ok=True)
        result = self.cli("publish", "--ref", MAIN, "--github-output", str(output))
        assert result.returncode == 0, result.stderr
        return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())

    def head(self) -> str:
        return _git(self.remote, "rev-parse", "main")

    def show(self, revision_path: str) -> str:
        return _git(self.remote, "show", revision_path)

    def files(self, revision: str) -> list[str]:
        return _git(self.remote, "ls-tree", "-r", "--name-only", revision).splitlines()

    def changed(self, before: str, after: str) -> set[str]:
        return set(_git(self.remote, "diff", "--name-only", before, after).splitlines())


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workshop:
    for name in _git(REPO, "rev-parse", "--local-env-vars").splitlines():
        monkeypatch.delenv(name, raising=False)
    found = os.environ.get("INSTRUKT_BIN") or shutil.which("instrukt")
    assert found, "set INSTRUKT_BIN or install instrukt"
    remote, checkout = tmp_path / "remote.git", tmp_path / "checkout"
    _git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(remote))
    shutil.copytree(FIXTURE, checkout)
    _git(checkout, "init", "--quiet", "--initial-branch=main")
    _git(checkout, "config", "user.name", "Example Maintainer")
    _git(checkout, "config", "user.email", "maintainer@example.com")
    _git(checkout, "remote", "add", "origin", str(remote))
    repository = Workshop(checkout, remote, Path(found).resolve())
    repository.merge("docs: add the workshop domain")
    return repository


@pytest.mark.spec(SPEC_ID, "UC-DS1")
def test_a_maintainer_checks_proposed_domain_knowledge(workshop: Workshop) -> None:
    workshop.publish()
    published = workshop.head()
    workshop.edit(ORDERS, "with a due date", "with a due date and a contact")
    workshop.commit("docs: ask for a contact")
    proposal = _git(workshop.checkout, "rev-parse", "HEAD")

    accepted = workshop.cli("check")
    assert accepted.returncode == 0, accepted.stderr

    workshop.edit(ORDERS, "# Orders — Policy\n", "# Orders — Policy\n\n## Required reads\n\n- elsewhere/policy/unknown\n")
    workshop.commit("docs: require another domain")
    refused = workshop.cli("check")
    assert refused.returncode == 1
    assert "elsewhere/policy/unknown" in refused.stderr

    assert _git(workshop.checkout, "status", "--porcelain") == ""
    assert _git(workshop.checkout, "rev-parse", "HEAD~1") == proposal
    assert workshop.head() == published


@pytest.mark.spec(SPEC_ID, "UC-DS2")
def test_a_maintainer_publishes_reviewed_domain_knowledge(workshop: Workshop) -> None:
    reviewed = workshop.head()

    first = workshop.publish()
    assert first == {"changed": "true", "commit": workshop.head(), "skills": '{"workshop": "0.3.1"}'}
    skill_files = [path for path in workshop.files("main") if path.startswith("skills/workshop/")]
    assert "skills/workshop/references/procedure/finish-order.md" in skill_files
    assert not any("bench-access" in path for path in skill_files)
    assert not any("copper-lantern" in workshop.show(f"main:{path}") for path in skill_files)

    second = workshop.publish()
    assert second == {**first, "changed": "false"}
    assert workshop.head() == first["commit"]

    workshop.edit(ORDERS, "with a due date", "with a due date and a contact")
    workshop.merge("docs: ask for a contact")
    merged = workshop.head()
    third = workshop.publish()
    assert third["skills"] == '{"workshop": "0.3.2"}'
    assert "with a due date and a contact" in workshop.show("main:skills/workshop/SKILL.md")

    for before, after in ((reviewed, first["commit"]), (merged, third["commit"])):
        assert _git(workshop.remote, "rev-list", "--count", f"{before}..{after}") == "1"
        assert all(path == CATALOG or path.startswith("skills/workshop/") for path in workshop.changed(before, after))
    entries = {entry["name"]: entry for entry in json.loads(workshop.show(f"main:{CATALOG}"))["plugins"]}
    assert entries["house-rules"] == json.loads((FIXTURE / CATALOG).read_text(encoding="utf-8"))["plugins"][0]


@pytest.mark.spec(SPEC_ID, "UC-DS3")
def test_a_maintainer_releases_a_published_skill(workshop: Workshop, tmp_path: Path) -> None:
    published = workshop.publish()["commit"]
    result = workshop.cli("package", "--ref", MAIN, "--skill", "workshop", "--output-dir", str(tmp_path / "plugin"))
    assert result.returncode == 0, result.stderr

    assert _git(workshop.remote, "rev-parse", "v0.3.1^") == published
    assert _git(workshop.remote, "rev-parse", "v0.3.1:plugins/workshop/skills/workshop") == _git(workshop.remote, "rev-parse", f"{published}:skills/workshop")
    manifest = json.loads(workshop.show("v0.3.1:plugins/workshop/.claude-plugin/plugin.json"))
    assert (manifest["name"], manifest["version"]) == ("workshop", "0.3.1")
    assert manifest["description"] == "How the example workshop takes and finishes orders."
    assert workshop.head() == published

    with zipfile.ZipFile(tmp_path / "plugin" / "workshop-plugin-v0.3.1.zip") as archive:
        archived = {name for name in archive.namelist() if not name.endswith("/")}
        assert archived == {path.removeprefix("plugins/") for path in workshop.files("v0.3.1") if path.startswith("plugins/workshop/")}


def _package(workshop: Workshop) -> subprocess.CompletedProcess[str]:
    return workshop.cli("package", "--ref", MAIN, "--skill", "workshop", "--output-dir", str(workshop.checkout.parent / "plugin"))


def test_a_release_waits_for_the_publication_of_its_sources(workshop: Workshop) -> None:
    workshop.publish()
    workshop.edit(ORDERS, "with a due date", "with a due date and a contact")
    workshop.merge("docs: ask for a contact")
    assert _package(workshop).returncode == 1
    assert _git(workshop.remote, "tag") == ""


def test_an_interrupted_release_resumes_on_the_same_tag(workshop: Workshop) -> None:
    workshop.publish()
    assert _package(workshop).returncode == 0
    tagged = _git(workshop.remote, "rev-parse", "v0.3.1")
    (workshop.checkout / "README.md").write_text("Example tools.\n", encoding="utf-8")
    workshop.merge("docs: add a readme")
    resumed = _package(workshop)
    assert resumed.returncode == 0, resumed.stderr
    assert _git(workshop.remote, "rev-parse", "v0.3.1") == tagged


def test_a_release_never_moves_a_tag_that_holds_another_plugin(workshop: Workshop) -> None:
    before = workshop.head()
    _git(workshop.checkout, "push", "--quiet", "origin", f"{before}:refs/tags/v0.3.1")
    workshop.publish()
    refused = _package(workshop)
    assert refused.returncode == 1
    assert _git(workshop.remote, "rev-parse", "v0.3.1") == before


def test_publication_refuses_a_change_outside_the_generated_paths(workshop: Workshop, snapshot: Any) -> None:
    before = workshop.head()
    (workshop.checkout / "skills" / "house-rules" / "SKILL.md").write_text("changed\n", encoding="utf-8")
    refused = workshop.cli("publish", "--ref", MAIN)
    assert refused.returncode == 1
    assert refused.stderr == snapshot
    assert workshop.head() == before


def test_publication_removes_an_opted_out_domain_only(workshop: Workshop) -> None:
    workshop.publish()
    workshop.edit(INDEX, "expanded:", "skill: false\nexpanded:")
    workshop.merge("docs: keep the workshop domain local")
    assert workshop.publish()["skills"] == "{}"
    assert [path for path in workshop.files("main") if path.startswith("skills/")] == ["skills/house-rules/SKILL.md"]


def test_publication_renders_again_when_the_default_branch_moved(workshop: Workshop) -> None:
    other = workshop.checkout.parent / "other"
    _git(workshop.checkout.parent, "clone", "--quiet", str(workshop.remote), str(other))
    orders = other / ORDERS
    orders.write_text(orders.read_text(encoding="utf-8").replace("with a due date", "with a signed quote"), encoding="utf-8")
    _git(other, "-c", "user.name=Example Colleague", "-c", "user.email=colleague@example.com", "commit", "--quiet", "--all", "-m", "docs: ask for a quote")
    _git(other, "push", "--quiet", "origin", "HEAD:main")
    moved = workshop.head()

    published = workshop.publish()
    assert _git(workshop.remote, "rev-parse", f"{published['commit']}^") == moved
    assert "with a signed quote" in workshop.show("main:skills/workshop/SKILL.md")


def test_a_company_repository_is_refused(workshop: Workshop, snapshot: Any) -> None:
    workshop.edit("instrukt.yaml", "project: example-tools", "project: company-example\ncompany_repository: true")
    refused = workshop.cli("check")
    assert refused.returncode == 1
    assert refused.stderr == snapshot


def _writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, body: str) -> tuple[int, str, str]:
    """Resolve the App's commit identity against a GitHub API that knows one account and one token."""

    class Api(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            known = self.path == "/users/example-publisher%5Bbot%5D" and self.headers["Authorization"] == "Bearer example-token"
            self.send_response(status if known else 500)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    output = tmp_path / "writer-output"
    output.touch()
    monkeypatch.setenv("GH_TOKEN", "example-token")
    with HTTPServer(("127.0.0.1", 0), Api) as api:
        serving = Thread(target=api.serve_forever)
        serving.start()
        try:
            result = _run(tmp_path, sys.executable, "-I", str(DOMAIN_CLI), "writer", "--api-url", f"http://127.0.0.1:{api.server_port}", "--login", "example-publisher[bot]", "--github-output", str(output))
        finally:
            api.shutdown()
            serving.join()
    return result.returncode, result.stderr, output.read_text(encoding="utf-8")


def test_the_app_commits_under_its_own_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot: Any) -> None:
    assert _writer(tmp_path, monkeypatch, 200, '{"id": 1234567}') == snapshot


def test_an_unknown_app_account_stops_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot: Any) -> None:
    assert _writer(tmp_path, monkeypatch, 404, "{}") == snapshot


def test_an_answer_without_an_account_id_stops_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot: Any) -> None:
    assert _writer(tmp_path, monkeypatch, 200, "{}") == snapshot


def _require_restore_point(workshop: Workshop) -> subprocess.CompletedProcess[str]:
    return _run(workshop.checkout, sys.executable, "-I", str(DOMAIN_CLI), "require-restore-point", "--root", str(workshop.checkout))


def test_the_sandbox_proof_runs_only_where_a_restore_point_exists(workshop: Workshop, snapshot: Any) -> None:
    refused = _require_restore_point(workshop)
    assert (refused.returncode, refused.stderr) == snapshot
    _git(workshop.checkout, "push", "--quiet", "origin", "HEAD:refs/tags/verify-baseline/example-run")
    assert _require_restore_point(workshop).returncode == 0


def _admit(cwd: Path, operation: str, event: str, ref: str) -> int:
    return _run(cwd, sys.executable, "-I", str(DOMAIN_CLI), "admit", "--operation", operation, "--event", event, "--ref", ref, "--default-branch", "main").returncode


def test_a_push_to_the_default_branch_publishes_but_never_releases(tmp_path: Path) -> None:
    assert _admit(tmp_path, "publish", "push", MAIN) == 0
    assert _admit(tmp_path, "release", "push", MAIN) == 1
    assert _admit(tmp_path, "release", "workflow_dispatch", MAIN) == 0


def test_a_pull_request_event_never_publishes(tmp_path: Path) -> None:
    assert _admit(tmp_path, "publish", "pull_request_target", MAIN) == 1


def test_another_branch_never_publishes(tmp_path: Path) -> None:
    assert _admit(tmp_path, "publish", "workflow_dispatch", "refs/heads/feature") == 1
