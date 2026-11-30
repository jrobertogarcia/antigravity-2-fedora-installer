"""Offline unit and subprocess tests for shell shims and transition scripts."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"
BUILD_SH = REPO_ROOT / "build.sh"
BUILD_IDE_SH = REPO_ROOT / "build-ide.sh"
UPDATE_CHECKER_PY = REPO_ROOT / ".github" / "scripts" / "update-checker.py"
README_MD = REPO_ROOT / "README.md"
APP_SPEC = REPO_ROOT / "antigravity2.spec"
IDE_SPEC = REPO_ROOT / "antigravity2-ide.spec"
BASH_BIN = shutil.which("bash") or "/bin/bash"

_loader = importlib.machinery.SourceFileLoader("update_checker", str(UPDATE_CHECKER_PY))
_spec = importlib.util.spec_from_loader("update_checker", _loader)
assert _spec is not None
update_checker = importlib.util.module_from_spec(_spec)
_loader.exec_module(update_checker)


def _write_stub_cli(path: Path, tag: str) -> None:
    """Write an executable stub antigravity-update that records invocations as JSON."""
    script = f"""#!{sys.executable}
import json
import os
import sys

record_path = os.environ["STUB_RECORD_PATH"]
payload = {{"tag": {tag!r}, "argv": sys.argv[1:], "executable": os.path.abspath(__file__)}}
with open(record_path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)
"""
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)


def _write_release_dir(release_dir: Path, tag: str = "remote", corrupt_sha: bool = False, omit_entry: bool = False) -> Path:
    """Create a local release directory with stub antigravity-update and SHA256SUMS."""
    release_dir.mkdir(parents=True, exist_ok=True)
    cli_path = release_dir / "antigravity-update"
    _write_stub_cli(cli_path, tag)
    digest = hashlib.sha256(cli_path.read_bytes()).hexdigest()
    if corrupt_sha:
        digest = "0" * 64

    lines = [
        f"{'a' * 64}  README.md",
        f"{'b' * 64}  antigravity2.spec",
    ]
    if not omit_entry:
        lines.append(f"{digest}  antigravity-update")
    (release_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cli_path


def _base_env(home: Path, tmpdir: Path, record_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "TMPDIR": str(tmpdir),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "STUB_RECORD_PATH": str(record_path),
    }
    if extra:
        env.update(extra)
    return env


class TestInstallShim(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.tmpdir = self.root / "tmp"
        self.tmpdir.mkdir()
        self.record = self.root / "record.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_local_sibling_bootstrap_and_flag_forwarding(self) -> None:
        clone_dir = self.root / "clone"
        clone_dir.mkdir()
        shutil.copy2(INSTALL_SH, clone_dir / "install.sh")
        _write_stub_cli(clone_dir / "antigravity-update", "local-sibling")

        args = [
            "--mode",
            "app",
            "--user",
            "-y",
            "--url",
            "https://example.com/Antigravity IDE.tar.gz",
            "--no-timer",
        ]
        res = subprocess.run(
            [BASH_BIN, str(clone_dir / "install.sh"), *args],
            env=_base_env(self.home, self.tmpdir, self.record),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        installed = self.home / ".local" / "bin" / "antigravity-update"
        self.assertTrue(installed.is_file())
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o755)

        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "local-sibling")
        self.assertEqual(recorded["argv"], ["install", *args])
        self.assertEqual(Path(recorded["executable"]).resolve(), installed.resolve())

    def test_remote_download_verifies_sha256_and_installs(self) -> None:
        release_dir = self.root / "release"
        _write_release_dir(release_dir, tag="remote-release")

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(INSTALL_SH), "--mode", "ide", "-y"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        installed = self.home / ".local" / "bin" / "antigravity-update"
        self.assertTrue(installed.is_file())
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o755)

        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "remote-release")
        self.assertEqual(recorded["argv"], ["install", "--mode", "ide", "-y"])
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_help_flags_exit_zero_without_writing_or_downloading(self) -> None:
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                env = _base_env(
                    self.home,
                    self.tmpdir,
                    self.record,
                    {"ANTIGRAVITY_RELEASE_BASE_URL": "file:///nonexistent/release"},
                )
                res = subprocess.run(
                    [BASH_BIN, str(INSTALL_SH), flag],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("--mode", res.stdout)
                self.assertIn("--dry-run", res.stdout)
                self.assertIn("--no-timer", res.stdout)
                self.assertFalse((self.home / ".local" / "bin" / "antigravity-update").exists())
                self.assertFalse(self.record.exists())

    def test_dry_run_local_sibling_does_not_write_local_bin(self) -> None:
        clone_dir = self.root / "clone"
        clone_dir.mkdir()
        shutil.copy2(INSTALL_SH, clone_dir / "install.sh")
        _write_stub_cli(clone_dir / "antigravity-update", "local-dry-run")

        res = subprocess.run(
            [BASH_BIN, str(clone_dir / "install.sh"), "--dry-run", "--mode", "app"],
            env=_base_env(self.home, self.tmpdir, self.record),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((self.home / ".local" / "bin" / "antigravity-update").exists())

        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "local-dry-run")
        self.assertEqual(recorded["argv"], ["install", "--dry-run", "--mode", "app"])
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_dry_run_remote_download_does_not_write_local_bin_and_cleans_tmp(self) -> None:
        release_dir = self.root / "release"
        _write_release_dir(release_dir, tag="remote-dry-run")

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(INSTALL_SH), "--mode", "ide", "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((self.home / ".local" / "bin" / "antigravity-update").exists())

        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "remote-dry-run")
        self.assertEqual(recorded["argv"], ["install", "--mode", "ide", "--dry-run"])
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_no_stale_jssroberto_reference(self) -> None:
        self.assertNotIn("jssroberto/", INSTALL_SH.read_text(encoding="utf-8"))

    def test_mismatched_sha256_fails_without_executing_or_installing(self) -> None:
        release_dir = self.root / "bad-sha"
        _write_release_dir(release_dir, tag="bad", corrupt_sha=True)

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(INSTALL_SH), "--mode", "app"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("SHA-256", res.stderr)
        self.assertFalse(self.record.exists())
        self.assertFalse((self.home / ".local" / "bin" / "antigravity-update").exists())
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_missing_sha256_entry_fails(self) -> None:
        release_dir = self.root / "missing-entry"
        _write_release_dir(release_dir, tag="missing", omit_entry=True)

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(INSTALL_SH), "--mode", "app"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("SHA256SUMS", res.stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_missing_python3_fails_clearly(self) -> None:
        empty_path = self.root / "empty-path"
        empty_path.mkdir()
        env = _base_env(self.home, self.tmpdir, self.record, {"PATH": str(empty_path)})

        res = subprocess.run(
            [BASH_BIN, str(INSTALL_SH), "--mode", "app"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("python3", res.stderr)


class TestUninstallShim(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.tmpdir = self.root / "tmp"
        self.tmpdir.mkdir()
        self.record = self.root / "record.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_installed_local_bin_takes_precedence_and_forwards_flags(self) -> None:
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        _write_stub_cli(local_bin / "antigravity-update", "installed-local")

        clone_dir = self.root / "clone"
        clone_dir.mkdir()
        shutil.copy2(UNINSTALL_SH, clone_dir / "uninstall.sh")
        _write_stub_cli(clone_dir / "antigravity-update", "sibling")

        flag_sets = [
            ["--app", "--user"],
            ["--ide", "--dry-run", "-y"],
            ["--both", "--self"],
            ["--agent"],
        ]
        for flags in flag_sets:
            with self.subTest(flags=flags):
                if self.record.exists():
                    self.record.unlink()
                res = subprocess.run(
                    [BASH_BIN, str(clone_dir / "uninstall.sh"), *flags],
                    env=_base_env(self.home, self.tmpdir, self.record),
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                recorded = json.loads(self.record.read_text(encoding="utf-8"))
                self.assertEqual(recorded["tag"], "installed-local")
                self.assertEqual(recorded["argv"], ["uninstall", *flags])

    def test_falls_back_to_local_sibling(self) -> None:
        clone_dir = self.root / "clone"
        clone_dir.mkdir()
        shutil.copy2(UNINSTALL_SH, clone_dir / "uninstall.sh")
        _write_stub_cli(clone_dir / "antigravity-update", "sibling")

        res = subprocess.run(
            [BASH_BIN, str(clone_dir / "uninstall.sh"), "--ide", "-y"],
            env=_base_env(self.home, self.tmpdir, self.record),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "sibling")
        self.assertEqual(recorded["argv"], ["uninstall", "--ide", "-y"])

    def test_falls_back_to_verified_remote_download_without_persisting(self) -> None:
        release_dir = self.root / "release"
        _write_release_dir(release_dir, tag="remote-uninstall")

        standalone_dir = self.root / "standalone"
        standalone_dir.mkdir()
        shutil.copy2(UNINSTALL_SH, standalone_dir / "uninstall.sh")

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(standalone_dir / "uninstall.sh"), "--both", "-y"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(recorded["tag"], "remote-uninstall")
        self.assertEqual(recorded["argv"], ["uninstall", "--both", "-y"])
        self.assertFalse((self.home / ".local" / "bin" / "antigravity-update").exists())
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_help_flags_exit_zero_without_invoking_cli(self) -> None:
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        _write_stub_cli(local_bin / "antigravity-update", "should-not-run")

        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                res = subprocess.run(
                    [BASH_BIN, str(UNINSTALL_SH), flag],
                    env=_base_env(self.home, self.tmpdir, self.record),
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("--app", res.stdout)
                self.assertIn("--self", res.stdout)
                self.assertFalse(self.record.exists())

    def test_corrupted_sha256_on_fallback_download_fails(self) -> None:
        release_dir = self.root / "bad-release"
        _write_release_dir(release_dir, tag="bad", corrupt_sha=True)

        standalone_dir = self.root / "standalone"
        standalone_dir.mkdir()
        shutil.copy2(UNINSTALL_SH, standalone_dir / "uninstall.sh")

        env = _base_env(
            self.home,
            self.tmpdir,
            self.record,
            {"ANTIGRAVITY_RELEASE_BASE_URL": release_dir.as_uri()},
        )
        res = subprocess.run(
            [BASH_BIN, str(standalone_dir / "uninstall.sh"), "--app"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("SHA-256", res.stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual(list(self.tmpdir.iterdir()), [])


class TestBuildScriptsDeprecation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.stub_bin = self.root / "bin"
        self.stub_bin.mkdir()
        self.log_file = self.root / "calls.log"
        self.outdir = self.root / "out"

        for tool in ("spectool", "rpkg"):
            stub = self.stub_bin / tool
            stub.write_text(
                f"#!/usr/bin/env bash\necho \"{tool} $*\" >> \"{self.log_file}\"\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_build_scripts_warn_and_run_packaging_tools(self) -> None:
        cases = [
            (BUILD_SH, "antigravity2.spec"),
            (BUILD_IDE_SH, "antigravity2-ide.spec"),
        ]
        for script, spec_name in cases:
            with self.subTest(script=script.name):
                if self.log_file.exists():
                    self.log_file.unlink()
                env = {
                    "HOME": str(self.root),
                    "OUTDIR": str(self.outdir),
                    "PATH": f"{self.stub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                }
                res = subprocess.run(
                    [BASH_BIN, str(script)],
                    cwd=str(REPO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("deprecated", res.stderr.lower())
                self.assertIn("antigravity-update", res.stderr)

                calls = self.log_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    calls,
                    [
                        f"spectool -gS {spec_name}",
                        f"rpkg local --outdir {self.outdir} --spec {spec_name}",
                    ],
                )

    def test_build_scripts_warn_before_missing_tool_error(self) -> None:
        empty_path = self.root / "empty-path"
        empty_path.mkdir()
        for script in (BUILD_SH, BUILD_IDE_SH):
            with self.subTest(script=script.name):
                env = {"HOME": str(self.root), "PATH": str(empty_path)}
                res = subprocess.run(
                    [BASH_BIN, str(script)],
                    cwd=str(REPO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("deprecated", res.stderr.lower())
                self.assertIn("antigravity-update", res.stderr)
                self.assertIn("spectool", res.stderr)


class TestUpdateCheckerAndReadmeTransition(unittest.TestCase):
    def _make_repo_fixture(self, dest: Path) -> None:
        for src in (APP_SPEC, IDE_SPEC, INSTALL_SH, README_MD):
            shutil.copy2(src, dest / src.name)

    def test_update_app_and_ide_leave_install_sh_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            self._make_repo_fixture(repo_dir)
            install_before = (repo_dir / "install.sh").read_bytes()

            update_checker.update_app(str(repo_dir), "2.99.0", "123456")
            update_checker.update_ide(str(repo_dir), "2.88.0", "654321")

            self.assertEqual((repo_dir / "install.sh").read_bytes(), install_before)
            self.assertEqual(update_checker.get_current_spec_version(str(repo_dir / "antigravity2.spec")), "2.99.0")
            self.assertEqual(update_checker.get_current_spec_version(str(repo_dir / "antigravity2-ide.spec")), "2.88.0")

            readme = (repo_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("antigravity2-2.99.0-", readme)
            self.assertIn("antigravity2-ide-2.88.0-", readme)

    def test_main_pr_body_omits_install_sh_for_all_update_modes(self) -> None:
        cases = [
            ("app-only", {"app": ("9.0.0", "111"), "ide": ("2.9.0", "222")}, ["antigravity2.spec", "README.md"]),
            ("ide-only", {"app": ("2.36.0", "111"), "ide": ("9.1.0", "222")}, ["antigravity2-ide.spec", "README.md"]),
            (
                "both",
                {"app": ("9.0.0", "111"), "ide": ("9.1.0", "222")},
                ["antigravity2.spec", "antigravity2-ide.spec", "README.md"],
            ),
        ]
        for label, releases, expected_files in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                repo_dir = Path(tmp) / "repo"
                repo_dir.mkdir()
                self._make_repo_fixture(repo_dir)
                gh_out = Path(tmp) / "github_output.txt"

                with (
                    mock.patch.object(update_checker, "fetch_latest_release", side_effect=lambda t: releases[t]),
                    mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(gh_out)}),
                    mock.patch.object(sys, "argv", ["update-checker.py", "--repo-dir", str(repo_dir)]),
                ):
                    update_checker.main()

                output = gh_out.read_text(encoding="utf-8")
                self.assertIn("update_needed=true", output)
                self.assertNotIn("install.sh", output)
                for expected in expected_files:
                    self.assertIn(f"- `{expected}`", output)

    def test_readme_matches_current_spec_versions(self) -> None:
        app_ver = update_checker.get_current_spec_version(str(APP_SPEC))
        ide_ver = update_checker.get_current_spec_version(str(IDE_SPEC))
        readme = README_MD.read_text(encoding="utf-8")

        self.assertRegex(readme, rf"antigravity2-{re.escape(app_ver)}-")
        self.assertRegex(readme, rf"antigravity2-ide-{re.escape(ide_ver)}-")


if __name__ == "__main__":
    unittest.main()
