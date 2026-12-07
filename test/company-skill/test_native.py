"""Functional CLI tests for native company-skill detection, release, check, and publish."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts" / "company-skill"
NATIVE_FIXTURE = REPO / "test" / "fixtures" / "company-skill-native"
LEGACY_FIXTURE = REPO / "test" / "fixtures" / "company-skill"
ENV_VAR_SUBSTITUTIONS = (
    ("EXAMPLE_OPS_APP_TOKEN", "ROTATED_OPS_APP_TOKEN"),
    ("EXAMPLE_OPS_BOT_TOKEN", "ROTATED_OPS_BOT_TOKEN"),
    ("EXAMPLE_ALEX_ERP_KEY", "ROTATED_ALEX_ERP_KEY"),
    ("EXAMPLE_ERP_WEBHOOK_SECRET", "ROTATED_ERP_WEBHOOK_SECRET"),
)

sys.path.insert(0, str(SCRIPTS))
from detect import RepoMode  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from release import TARGETS, OutputKey  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from render import CATALOG, ENTRYPOINT, MASTER  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I


def _instrukt_bin() -> Path:
    found = os.environ.get("INSTRUKT_BIN") or shutil.which("instrukt")
    if not found:
        raise RuntimeError("instrukt binary not found; set INSTRUKT_BIN or install instrukt on PATH")
    return Path(found).resolve()


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "--all")
    _git(repo, "commit", "-q", "-m", message)


def _cli(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-I", str(SCRIPTS / script), *args], capture_output=True, text=True, check=False)


class NativeCompanySkillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="company-skill-test-"))
        self.instrukt = _instrukt_bin()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _assert_fails(self, res: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.strip())

    def _assert_clean_worktree(self, repo: Path) -> None:
        self.assertFalse(_git(repo, "status", "--porcelain=v1", "-uall").stdout)

    def _init_repo(self, fixture: Path, name: str = "company-example", *, with_remote: bool = False) -> tuple[Path, Path | None]:
        home = self.tmp / name
        shutil.copytree(fixture, home)
        _git(home, "init", "-q", "-b", "main")
        _git(home, "config", "user.name", "Test")
        _git(home, "config", "user.email", "test@example.invalid")
        _commit_all(home, "initial")
        if not with_remote:
            return home, None
        remote = self.tmp / f"{name}.git"
        _git(self.tmp, "init", "-q", "--bare", "-b", "main", str(remote))
        _git(home, "remote", "add", "origin", str(remote))
        _git(home, "push", "-q", "-u", "origin", "main")
        return home, remote

    def test_native_transition_publish_and_two_render_idempotence(self) -> None:
        home, remote = self._init_repo(NATIVE_FIXTURE, with_remote=True)
        assert remote is not None
        ref_home, _ = self._init_repo(NATIVE_FIXTURE, "ref-render")
        ref_company = ref_home / "company.yaml"
        rotated_yaml = ref_company.read_text()
        for old, new in ENV_VAR_SUBSTITUTIONS:
            rotated_yaml = rotated_yaml.replace(old, new)
        ref_company.write_text(rotated_yaml)
        with tempfile.TemporaryDirectory(prefix="instrukt-ref-home-") as ref_ihome:
            env = {**os.environ, "INSTRUKT_HOME": ref_ihome}
            for cmd in (("docs", "render"), ("docs", "skills")):
                ref_res = subprocess.run([str(self.instrukt), *cmd], cwd=ref_home, env=env, capture_output=True, text=True, check=False)
                self.assertEqual(ref_res.returncode, 0, ref_res.stderr)
        expected_erpnext = json.loads((home / CATALOG).read_text())["plugins"][0]
        before_master = (home / MASTER).read_bytes()
        before_plugin = (home / "plugins/example/.claude-plugin/plugin.json").read_bytes()
        before_ver = tuple(int(n) for n in json.loads(before_plugin)["version"].split("."))
        base_sha = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()

        run1 = _cli("publish.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt), "--ref", "refs/heads/main")
        self.assertEqual(run1.returncode, 0, run1.stderr)
        self._assert_clean_worktree(home)
        head1 = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(int(_git(remote, "rev-list", "--count", f"{base_sha}..{head1}").stdout.strip()), 1)
        changed = _git(remote, "diff", "--name-only", f"{base_sha}..{head1}").stdout.splitlines()
        self.assertTrue(changed)
        self.assertTrue(all(p in {ENTRYPOINT, CATALOG} or p.startswith("skills/example/") for p in changed), changed)

        # Exact byte parity against a reference render with rotated secret refs proves both
        # native command parity and non-interference (zero secrets enter rendered outputs).
        agents_after_run1 = (home / ENTRYPOINT).read_bytes()
        catalog_after_run1 = (home / CATALOG).read_bytes()
        self.assertEqual(agents_after_run1, (ref_home / ENTRYPOINT).read_bytes())
        self.assertEqual((home / "skills/example/SKILL.md").read_bytes(), (ref_home / "skills/example/SKILL.md").read_bytes())
        self.assertEqual(
            (home / "skills/example/references/project/company-example/concept/systems.md").read_bytes(),
            (ref_home / "skills/example/references/project/company-example/concept/systems.md").read_bytes(),
        )
        self.assertEqual((home / MASTER).read_bytes(), before_master)
        self.assertEqual((home / "plugins/example/.claude-plugin/plugin.json").read_bytes(), before_plugin)

        plugins = {p["name"]: p for p in json.loads(catalog_after_run1)["plugins"]}
        ref_plugins = {p["name"]: p for p in json.loads((ref_home / CATALOG).read_text())["plugins"]}
        self.assertEqual(plugins["erpnext"], expected_erpnext)
        self.assertEqual(plugins["example"], ref_plugins["example"])
        after_ver = tuple(int(n) for n in plugins["example"]["version"].split("."))
        self.assertEqual(after_ver, (before_ver[0], before_ver[1], before_ver[2] + 1))

        run2 = _cli("publish.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt), "--ref", "refs/heads/main")
        self.assertEqual(run2.returncode, 0, run2.stderr)
        self._assert_clean_worktree(home)
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), head1)
        self.assertEqual((home / ENTRYPOINT).read_bytes(), agents_after_run1)
        self.assertEqual((home / CATALOG).read_bytes(), catalog_after_run1)

    def test_native_check_read_only_on_unrendered_and_lagging_branch(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE)
        res = _cli("check.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt))
        self.assertEqual(res.returncode, 0, res.stderr)
        self._assert_clean_worktree(home)

        doc = home / "docs/project/concept/company.md"
        doc.write_text(doc.read_text() + "\nAdditional branch edit without re-rendering AGENTS.md.\n")
        _commit_all(home, "branch edit")
        res2 = _cli("check.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt))
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self._assert_clean_worktree(home)

    def test_native_check_fails_when_docs_validate_finds_invalid_snippet(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE, "bad-validate")
        (home / "docs/project/concept/extra.md").write_text("---\ndescription: Incomplete snippet.\n---\n\n# Extra — Concept\n\n## What\n\nOnly what.\n")
        _commit_all(home, "add invalid snippet")
        self._assert_fails(_cli("check.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt)))
        self._assert_clean_worktree(home)

    def test_native_check_fails_when_compressed_units_are_owed(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE, "bad-units")
        idx = home / "docs/project/index.yaml"
        idx.write_text(idx.read_text().replace("compression: off\n", ""))
        _commit_all(home, "require compressed units")
        self._assert_fails(_cli("check.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt)))
        self._assert_clean_worktree(home)

    def test_native_check_fails_when_company_config_is_missing(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE, "bad-company")
        (home / "company.yaml").unlink()
        _commit_all(home, "remove company.yaml")
        self._assert_fails(_cli("check.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt)))
        self._assert_clean_worktree(home)

    def test_native_publish_refuses_out_of_scope_dirty_paths(self) -> None:
        home, remote = self._init_repo(NATIVE_FIXTURE, "dirty-native", with_remote=True)
        assert remote is not None
        base_sha = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        (home / "untracked.txt").write_text("out of scope\n")
        self._assert_fails(_cli("publish.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt), "--ref", "refs/heads/main"))
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), base_sha)

    def test_native_mode_refuses_fallback_to_legacy_when_index_missing(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE, "no-fallback")
        (home / "docs/project/index.yaml").unlink()
        _commit_all(home, "remove index")
        self._assert_fails(_cli("check.py", "--root", str(home), "--instrukt-bin", str(self.instrukt), "--name", "Example", "--slug", "example"))
        self._assert_clean_worktree(home)

    def test_release_prepare_emits_legacy_mode_without_network(self) -> None:
        gh_out = self.tmp / "github_output.txt"
        res = _cli("release.py", "prepare", "--root", str(LEGACY_FIXTURE), "--github-output", str(gh_out))
        self.assertEqual(res.returncode, 0, res.stderr)
        parsed = dict(line.split("=", 1) for line in gh_out.read_text().splitlines())
        self.assertEqual(parsed, {OutputKey.MODE: RepoMode.LEGACY})

    def test_release_prepare_refuses_symlinked_config(self) -> None:
        sym = self.tmp / "sym"
        sym.mkdir()
        (sym / "real.yaml").write_text("company_repository: true\nproject: company-example\n")
        (sym / "instrukt.yaml").symlink_to("real.yaml")
        self._assert_fails(_cli("release.py", "prepare", "--root", str(sym)))

    def test_release_prepare_refuses_edge_channel_with_version(self) -> None:
        self._assert_fails(_cli("release.py", "prepare", "--root", str(NATIVE_FIXTURE), "--channel", "edge", "--version", "v0.1.0"))

    def test_release_install_refuses_invalid_sha256(self) -> None:
        self._assert_fails(_cli(
            "release.py", "install", "--tag", "v0.1.0", "--asset", f"instrukt-v0.1.0-{TARGETS[('Linux', 'x86_64')]}.tar.gz",
            "--sha256", "not-a-sha", "--expected-version", "0.1.0", "--bin-dir", str(self.tmp / "bin"),
        ))

    def test_release_install_accepts_linux_x86_64_asset_on_cache_hit(self) -> None:
        bin_dir = self.tmp / "cached-bin"
        bin_dir.mkdir()
        shutil.copy2(self.instrukt, bin_dir / "instrukt")
        ver = subprocess.run([str(self.instrukt), "--version"], capture_output=True, text=True, check=True).stdout.strip().split()[-1]
        target = TARGETS[("Linux", "x86_64")]
        tag = "edge" if "+edge." in ver else f"v{ver}"
        asset = f"instrukt-v{ver.replace('+edge.', '-edge.')}-{target}.tar.gz" if tag == "edge" else f"instrukt-{tag}-{target}.tar.gz"
        res = _cli("release.py", "install", "--tag", tag, "--asset", asset, "--sha256", "0" * 64, "--expected-version", ver, "--bin-dir", str(bin_dir))
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_legacy_check_and_publish_preserved(self) -> None:
        home, remote = self._init_repo(LEGACY_FIXTURE, "legacy-home", with_remote=True)
        assert remote is not None
        expected_other = json.loads((home / CATALOG).read_text())["plugins"][0]

        chk = _cli("check.py", "--root", str(home), "--name", "Example", "--slug", "example")
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self._assert_clean_worktree(home)

        people = home / "docs/people.md"
        people.write_text(people.read_text() + "\n- Sam Example joined.\n")
        _commit_all(home, "edit doc")
        _git(home, "push", "-q", "origin", "main")
        base_sha = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()

        pub1 = _cli("publish.py", "--root", str(home), "--name", "Example", "--slug", "example", "--ref", "refs/heads/main")
        self.assertEqual(pub1.returncode, 0, pub1.stderr)
        self._assert_clean_worktree(home)
        head1 = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(int(_git(remote, "rev-list", "--count", f"{base_sha}..{head1}").stdout.strip()), 1)
        self.assertEqual(json.loads((home / CATALOG).read_text())["plugins"][0], expected_other)

        pub2 = _cli("publish.py", "--root", str(home), "--name", "Example", "--slug", "example", "--ref", "refs/heads/main")
        self.assertEqual(pub2.returncode, 0, pub2.stderr)
        self._assert_clean_worktree(home)
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), head1)

    def test_legacy_publish_requires_company_name(self) -> None:
        home, _ = self._init_repo(LEGACY_FIXTURE, "legacy-no-name")
        self._assert_fails(_cli("publish.py", "--root", str(home), "--slug", "example", "--ref", "refs/heads/main"))


if __name__ == "__main__":
    unittest.main()
