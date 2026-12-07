"""Functional CLI tests for native company-skill detection, release, check, and publish."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts" / "company-skill"
NATIVE_FIXTURE = REPO / "test" / "fixtures" / "company-skill-native"
LEGACY_FIXTURE = REPO / "test" / "fixtures" / "company-skill"
SECRET_ROTATIONS = (
    ("EXAMPLE_OPS_APP_TOKEN", "ROTATED_OPS_APP_TOKEN"),
    ("EXAMPLE_OPS_BOT_TOKEN", "ROTATED_OPS_BOT_TOKEN"),
    ("EXAMPLE_ALEX_ERP_KEY", "ROTATED_ALEX_ERP_KEY"),
    ("EXAMPLE_ERP_WEBHOOK_SECRET", "ROTATED_ERP_WEBHOOK_SECRET"),
)

sys.path.insert(0, str(SCRIPTS))
from detect import RepoMode  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from release import OutputKey  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I
from render import CATALOG, ENTRYPOINT, MASTER  # noqa: E402 module-import-not-at-top: sibling script dir must be on sys.path under python3 -I


def _instrukt_bin() -> Path:
    found = os.environ.get("INSTRUKT_BIN") or shutil.which("instrukt")
    if not found:
        raise RuntimeError("instrukt binary not found; set INSTRUKT_BIN or install instrukt on PATH")
    return Path(found).resolve()


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.relative_to(root).parts}


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _cli(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-I", str(SCRIPTS / script), *args], capture_output=True, text=True, check=False)


def _write_stale_unit(home: Path, *, drop_off: bool) -> None:
    if drop_off:
        idx = home / "docs/project/index.yaml"
        idx.write_text(idx.read_text().replace("compression: off\n", ""))
    unit = home / "docs/_compressed/project/concept/company.md"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("---\nsource_sha256: " + "0" * 64 + "\n---\n# Stale\n")


def _symlink_company_yaml(home: Path) -> None:
    target = home / "real-company.yaml"
    (home / "company.yaml").rename(target)
    (home / "company.yaml").symlink_to(target.name)


class NativeCompanySkillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="company-skill-test-"))
        self.instrukt = _instrukt_bin()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _assert_fails(self, res: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.strip())

    def _init_repo(self, fixture: Path, name: str = "company-example", *, with_remote: bool = False) -> tuple[Path, Path | None]:
        home = self.tmp / name
        shutil.copytree(fixture, home)
        _git(home, "init", "-q", "-b", "main")
        _git(home, "config", "user.name", "Test")
        _git(home, "config", "user.email", "test@example.invalid")
        _git(home, "add", "--all")
        _git(home, "commit", "-q", "-m", "initial")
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
        for old, new in SECRET_ROTATIONS:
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
        head1 = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(int(_git(remote, "rev-list", "--count", f"{base_sha}..{head1}").stdout.strip()), 1)
        changed = _git(remote, "diff", "--name-only", f"{base_sha}..{head1}").stdout.splitlines()
        self.assertTrue(changed)
        self.assertTrue(all(p in {ENTRYPOINT, CATALOG} or p.startswith("skills/example/") for p in changed), changed)

        # Exact byte parity against a reference render with rotated secret refs proves both
        # native command parity and non-interference (zero secrets enter rendered outputs).
        self.assertEqual((home / ENTRYPOINT).read_bytes(), (ref_home / ENTRYPOINT).read_bytes())
        self.assertEqual((home / "skills/example/SKILL.md").read_bytes(), (ref_home / "skills/example/SKILL.md").read_bytes())
        self.assertEqual(
            (home / "skills/example/references/project/company-example/concept/systems.md").read_bytes(),
            (ref_home / "skills/example/references/project/company-example/concept/systems.md").read_bytes(),
        )
        self.assertEqual((home / MASTER).read_bytes(), before_master)
        self.assertEqual((home / "plugins/example/.claude-plugin/plugin.json").read_bytes(), before_plugin)

        plugins = {p["name"]: p for p in json.loads((home / CATALOG).read_text())["plugins"]}
        ref_plugins = {p["name"]: p for p in json.loads((ref_home / CATALOG).read_text())["plugins"]}
        self.assertEqual(plugins["erpnext"], expected_erpnext)
        self.assertEqual(plugins["example"], ref_plugins["example"])
        after_ver = tuple(int(n) for n in plugins["example"]["version"].split("."))
        self.assertEqual(after_ver, (before_ver[0], before_ver[1], before_ver[2] + 1))

        snap_after_run1 = _snapshot(home)
        run2 = _cli("publish.py", "--root", str(home), "--mode", RepoMode.NATIVE, "--instrukt-bin", str(self.instrukt), "--ref", "refs/heads/main")
        self.assertEqual(run2.returncode, 0, run2.stderr)
        self.assertEqual(_snapshot(home), snap_after_run1)
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), head1)
        run2_ver = tuple(int(n) for n in {p["name"]: p for p in json.loads((home / CATALOG).read_text())["plugins"]}["example"]["version"].split("."))
        self.assertEqual(run2_ver, after_ver)

    def test_native_check_read_only_on_unrendered_and_lagging_branch(self) -> None:
        home, _ = self._init_repo(NATIVE_FIXTURE)
        before = _snapshot(home)
        res = _cli("check.py", "--root", str(home), "--mode", "native", "--instrukt-bin", str(self.instrukt))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(_snapshot(home), before)

        doc = home / "docs/project/concept/company.md"
        doc.write_text(doc.read_text() + "\nAdditional branch edit without re-rendering AGENTS.md.\n")
        after_edit = _snapshot(home)
        res2 = _cli("check.py", "--root", str(home), "--mode", "native", "--instrukt-bin", str(self.instrukt))
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(_snapshot(home), after_edit)

    def test_native_check_fails_closed_without_writing(self) -> None:
        cases: tuple[tuple[str, Callable[[Path], object]], ...] = (
            ("missing_unit", lambda h: (h / "docs/project/index.yaml").write_text((h / "docs/project/index.yaml").read_text().replace("compression: off\n", ""))),
            ("stale_unit", lambda h: _write_stale_unit(h, drop_off=True)),
            ("orphaned_unit", lambda h: _write_stale_unit(h, drop_off=False)),
            ("missing_company_yaml", lambda h: (h / "company.yaml").unlink()),
            ("invalid_company_yaml", lambda h: (h / "company.yaml").write_text("schema_version: 8\ncompany: wrong\n")),
            ("symlink_company_yaml", _symlink_company_yaml),
            ("malformed_catalog", lambda h: (h / ".claude-plugin/marketplace.json").write_text("{not-json\n")),
            ("missing_index", lambda h: (h / "docs/project/index.yaml").unlink()),
            ("missing_prereq", lambda h: (h / "docs/project/concept/systems.md").write_text((h / "docs/project/concept/systems.md").read_text() + "\n## Required reads\n\n- project/company-example/concept/missing\n")),
            ("outside_ref", lambda h: (h / "docs/project/concept/systems.md").write_text((h / "docs/project/concept/systems.md").read_text() + "\n## Required reads\n\n- general/concept/erp\n")),
        )
        for label, mutate in cases:
            with self.subTest(case=label):
                home, _ = self._init_repo(NATIVE_FIXTURE, f"bad-{label}")
                mutate(home)
                before = _snapshot(home)
                self._assert_fails(_cli("check.py", "--root", str(home), "--mode", "native", "--instrukt-bin", str(self.instrukt)))
                self.assertEqual(_snapshot(home), before)

    def test_native_publish_refuses_out_of_scope_dirty_paths(self) -> None:
        home, remote = self._init_repo(NATIVE_FIXTURE, "dirty-native", with_remote=True)
        assert remote is not None
        base_sha = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        (home / "untracked.txt").write_text("out of scope\n")
        self._assert_fails(_cli("publish.py", "--root", str(home), "--mode", "native", "--instrukt-bin", str(self.instrukt), "--ref", "refs/heads/main"))
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), base_sha)

    def test_mode_detection_and_release_fail_closed_guards(self) -> None:
        empty, sym, malformed = self.tmp / "empty", self.tmp / "sym", self.tmp / "malformed"
        for d in (empty, sym, malformed):
            d.mkdir()
        (sym / "real.yaml").write_text("company_repository: true\nproject: company-example\n")
        (sym / "instrukt.yaml").symlink_to("real.yaml")
        (malformed / "instrukt.yaml").write_text("company_repository: [not: valid\n")
        for bad_dir in (empty, sym, malformed):
            self._assert_fails(_cli("release.py", "prepare", "--root", str(bad_dir)))

        no_fallback, _ = self._init_repo(NATIVE_FIXTURE, "no-fallback")
        (no_fallback / "docs/project/index.yaml").unlink()
        self._assert_fails(_cli("check.py", "--root", str(no_fallback), "--instrukt-bin", str(self.instrukt), "--name", "Example", "--slug", "example"))

        gh_out = self.tmp / "github_output.txt"
        res_leg = _cli("release.py", "prepare", "--root", str(LEGACY_FIXTURE), "--github-output", str(gh_out))
        self.assertEqual(res_leg.returncode, 0, res_leg.stderr)
        parsed_out = dict(line.split("=", 1) for line in gh_out.read_text().splitlines())
        self.assertEqual(parsed_out, {OutputKey.MODE: RepoMode.LEGACY})

        self._assert_fails(_cli("release.py", "prepare", "--root", str(NATIVE_FIXTURE), "--channel", "edge", "--version", "v0.1.0"))
        self._assert_fails(_cli(
            "release.py", "install", "--tag", "v0.1.0", "--asset", "instrukt-v0.1.0-x86_64-unknown-linux-gnu.tar.gz",
            "--sha256", "not-a-sha", "--expected-version", "0.1.0", "--bin-dir", str(self.tmp / "bin"),
        ))

    def test_legacy_check_and_publish_preserved(self) -> None:
        home, remote = self._init_repo(LEGACY_FIXTURE, "legacy-home", with_remote=True)
        assert remote is not None
        expected_other = json.loads((home / ".claude-plugin/marketplace.json").read_text())["plugins"][0]
        before = _snapshot(home)

        chk = _cli("check.py", "--root", str(home), "--name", "Example", "--slug", "example")
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self.assertEqual(_snapshot(home), before)
        for script, extra in (("check.py", ()), ("publish.py", ("--ref", "refs/heads/main"))):
            self._assert_fails(_cli(script, "--root", str(home), "--slug", "example", *extra))

        people = home / "docs/people.md"
        people.write_text(people.read_text() + "\n- Sam Example joined.\n")
        _git(home, "add", "docs/people.md")
        _git(home, "commit", "-q", "-m", "edit doc")
        _git(home, "push", "-q", "origin", "main")
        base_sha = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()

        pub1 = _cli("publish.py", "--root", str(home), "--name", "Example", "--slug", "example", "--ref", "refs/heads/main")
        self.assertEqual(pub1.returncode, 0, pub1.stderr)
        head1 = _git(remote, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(int(_git(remote, "rev-list", "--count", f"{base_sha}..{head1}").stdout.strip()), 1)
        self.assertEqual(json.loads((home / ".claude-plugin/marketplace.json").read_text())["plugins"][0], expected_other)

        pub2 = _cli("publish.py", "--root", str(home), "--name", "Example", "--slug", "example", "--ref", "refs/heads/main")
        self.assertEqual(pub2.returncode, 0, pub2.stderr)
        self.assertEqual(_git(remote, "rev-parse", "refs/heads/main").stdout.strip(), head1)


if __name__ == "__main__":
    unittest.main()
