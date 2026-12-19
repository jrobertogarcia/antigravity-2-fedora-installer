"""Unit tests for uninstall and legacy migration flows in antigravity-update."""

from __future__ import annotations

import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_core_updater import (
    BaseUpdaterTestCase,
    FAKE_PNG,
    build_hub_tarball,
    cli,
    make_router,
)


def _fake_completed(cmd: list[str], returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)


class BaseMigrationTestCase(BaseUpdaterTestCase):
    isolate_rpm = False

    def _seed_variant(self, key: str, version: str = "2.36.0") -> None:
        variant = cli.VARIANTS[key]
        ver_dir = self.paths.versions_dir(key) / version
        ver_dir.mkdir(parents=True, exist_ok=True)
        (ver_dir / "version.txt").write_text(f"{version}\n", encoding="utf-8")
        bin_file = ver_dir / variant.binary_name
        bin_file.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(bin_file, 0o755)
        cli.atomic_symlink(Path("versions") / version, self.paths.current_link(key))
        cli.atomic_symlink(self.paths.current_link(key) / variant.binary_name, self.paths.bin_link(key))
        cli.atomic_write_bytes(self.paths.icon_path(key), FAKE_PNG, mode=0o644)
        self.paths.applications_dir.mkdir(parents=True, exist_ok=True)
        self.paths.desktop_path(key).write_text(
            f"[Desktop Entry]\nName={variant.pretty_name}\nExec={self.paths.bin_link(key)}\n",
            encoding="utf-8",
        )
        (self.paths.applications_dir / f"{variant.short_name}-2.desktop").write_text(
            "[Desktop Entry]\nName=Old\n",
            encoding="utf-8",
        )

    def _seed_legacy_opt(self, key: str, *, include_desktop: bool = True) -> None:
        variant = cli.VARIANTS[key]
        opt_dir = self.paths.legacy_opt_dirs(key)[0]
        opt_dir.mkdir(parents=True, exist_ok=True)
        (opt_dir / variant.binary_name).write_text("#!/bin/sh\n", encoding="utf-8")
        (self.sys_bin / variant.binary_name).write_text("#!/bin/sh\n", encoding="utf-8")
        if include_desktop:
            (self.sys_apps / f"{variant.short_name}.desktop").write_text(
                f"[Desktop Entry]\nExec=/opt/{opt_dir.name}/{variant.binary_name}\n",
                encoding="utf-8",
            )


class TestUninstallCLIAndTargets(BaseMigrationTestCase):
    def test_app_agent_ide_and_both_flags(self) -> None:
        self._seed_variant("app")
        self._seed_variant("ide")

        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 0)

        # --agent removes only app
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.main(
                ["uninstall", "--agent"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc, 0)
        self.assertFalse(self.paths.variant_root("app").exists())
        self.assertFalse(self.paths.bin_link("app").is_symlink())
        self.assertFalse(self.paths.desktop_path("app").exists())
        self.assertTrue(self.paths.variant_root("ide").is_dir())
        self.assertEqual(recorded, [])

        # --ide removes ide
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_ide = cli.main(
                ["uninstall", "--ide"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_ide, 0)
        self.assertFalse(self.paths.variant_root("ide").exists())
        self.assertEqual(recorded, [])

        # Re-seed both and remove with --both
        self._seed_variant("app")
        self._seed_variant("ide")
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_both = cli.main(
                ["uninstall", "--both"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_both, 0)
        self.assertFalse(self.paths.variant_root("app").exists())
        self.assertFalse(self.paths.variant_root("ide").exists())
        self.assertEqual(recorded, [])

    def test_interactive_menu_choices_and_invalid_input(self) -> None:
        # Choice 1 -> App only
        self._seed_variant("app")
        self._seed_variant("ide")
        out1 = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc1 = cli.main(
                ["uninstall"],
                paths=self.paths,
                is_tty=True,
                input_fn=lambda _p: "1",
                out=out1,
            )
        self.assertEqual(rc1, 0)
        self.assertFalse(self.paths.variant_root("app").exists())
        self.assertTrue(self.paths.variant_root("ide").is_dir())
        menu_text = out1.getvalue()
        self.assertIn("1) Antigravity 2.0", menu_text)
        self.assertIn("2) Antigravity IDE", menu_text)
        self.assertIn("3) Both", menu_text)
        self.assertNotIn("(Hub)", menu_text)

        # Choice 2 -> IDE only
        self._seed_variant("app")
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc2 = cli.main(
                ["uninstall"],
                paths=self.paths,
                is_tty=True,
                input_fn=lambda _p: "2",
                out=io.StringIO(),
            )
        self.assertEqual(rc2, 0)
        self.assertFalse(self.paths.variant_root("ide").exists())
        self.assertTrue(self.paths.variant_root("app").is_dir())

        # Choice 3 -> Both
        self._seed_variant("ide")
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc3 = cli.main(
                ["uninstall"],
                paths=self.paths,
                is_tty=True,
                input_fn=lambda _p: "3",
                out=io.StringIO(),
            )
        self.assertEqual(rc3, 0)
        self.assertFalse(self.paths.variant_root("app").exists())
        self.assertFalse(self.paths.variant_root("ide").exists())

        # Invalid choice
        err = io.StringIO()
        rc_bad = cli.main(
            ["uninstall"],
            paths=self.paths,
            is_tty=True,
            input_fn=lambda _p: "9",
            out=io.StringIO(),
            err=err,
        )
        self.assertEqual(rc_bad, 1)
        self.assertIn("Invalid selection", err.getvalue())

    def test_non_tty_without_flag_errors_and_empty_uninstall_succeeds(self) -> None:
        err = io.StringIO()
        rc_err = cli.main(["uninstall"], paths=self.paths, is_tty=False, err=err)
        self.assertEqual(rc_err, 1)
        self.assertIn("--app/--agent", err.getvalue())

        recorded: list[list[str]] = []
        out = io.StringIO()
        rc_empty = cli.main(
            ["uninstall", "--both"],
            paths=self.paths,
            is_tty=False,
            run_cmd=lambda cmd, **_kw: recorded.append(list(cmd)) or _fake_completed(cmd, 0),
            out=out,
        )
        self.assertEqual(rc_empty, 0)
        self.assertEqual(recorded, [])
        self.assertIn("No installed Antigravity files found", out.getvalue())

    def test_uninstall_dry_run_and_running_process_warning_without_kill(self) -> None:
        self._seed_variant("app")
        pdir = self.proc_root / "777"
        pdir.mkdir()
        os.symlink(str(self.paths.variant_root("app") / "versions" / "2.36.0" / "antigravity-app"), pdir / "exe")

        out = io.StringIO()
        with mock.patch.object(os, "kill") as mock_kill:
            rc = cli.main(
                ["uninstall", "--app", "--dry-run"],
                paths=self.paths,
                is_tty=False,
                out=out,
            )
        self.assertEqual(rc, 0)
        mock_kill.assert_not_called()
        self.assertIn("777", out.getvalue())
        self.assertIn("[dry-run]", out.getvalue())
        self.assertTrue(self.paths.variant_root("app").is_dir())
        self.assertFalse(self.paths.lock_path.exists())


class TestSudoSafetyAndLegacyPreservation(BaseMigrationTestCase):
    def test_user_flag_skips_opt_and_legacy_desktops_and_config_are_preserved(self) -> None:
        self._seed_variant("app")
        self._seed_legacy_opt("app")

        # User & system *-legacy.desktop + v1.x system desktop + ~/.config/Antigravity
        user_legacy = self.paths.applications_dir / "antigravity-legacy.desktop"
        user_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/bin\n", encoding="utf-8")
        sys_legacy = self.sys_apps / "antigravity-legacy.desktop"
        sys_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/bin\n", encoding="utf-8")
        sys_ide_legacy = self.sys_apps / "antigravity-ide-legacy.desktop"
        sys_ide_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/ide\n", encoding="utf-8")
        config_file = self.home / ".config" / "Antigravity" / "settings.json"
        config_file.parent.mkdir(parents=True)
        config_file.write_text('{"theme":"dark"}\n', encoding="utf-8")

        recorded: list[list[str]] = []
        out = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.main(
                ["uninstall", "--app", "--user"],
                paths=self.paths,
                is_tty=True,
                run_cmd=lambda cmd, **_kw: recorded.append(list(cmd)) or _fake_completed(cmd, 0),
                out=out,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(recorded, [])
        self.assertNotIn("sudo", out.getvalue())
        self.assertTrue(self.paths.legacy_opt_dirs("app")[0].is_dir())
        self.assertTrue(user_legacy.is_file())
        self.assertTrue(sys_legacy.is_file())
        self.assertTrue(sys_ide_legacy.is_file())
        self.assertTrue(config_file.is_file())

    def test_v1_system_and_user_desktop_with_legacy_marker_not_removed(self) -> None:
        self._seed_legacy_opt("app", include_desktop=False)
        v1_sys = self.sys_apps / "antigravity.desktop"
        v1_sys.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        sys_legacy = self.sys_apps / "antigravity-legacy.desktop"
        sys_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")

        self.paths.applications_dir.mkdir(parents=True, exist_ok=True)
        v1_user = self.paths.applications_dir / "antigravity.desktop"
        v1_user.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        v1_user_new = self.paths.desktop_path("app")
        v1_user_new.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")

        found = cli.find_legacy_system_paths(["app"], self.paths)
        self.assertNotIn(v1_sys, found)
        self.assertNotIn(sys_legacy, found)
        self.assertIn(self.paths.legacy_opt_dirs("app")[0], found)

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            cli.uninstall_variants(["app"], self.paths, user_only=True, is_tty=False, out=io.StringIO())
        self.assertTrue(v1_user.is_file())
        self.assertTrue(v1_user_new.is_file())

    def test_legacy_opt_non_tty_never_runs_sudo_even_with_yes(self) -> None:
        self._seed_legacy_opt("app")
        recorded: list[list[str]] = []

        for extra_flags in ([], ["-y"]):
            out = io.StringIO()
            rc = cli.main(
                ["uninstall", "--app", *extra_flags],
                paths=self.paths,
                is_tty=False,
                run_cmd=lambda cmd, **_kw: recorded.append(list(cmd)) or _fake_completed(cmd, 0),
                out=out,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(recorded, [])
            text = out.getvalue()
            self.assertIn("sudo rm -rf --", text)
            self.assertIn("sudo update-desktop-database", text)

    def test_legacy_opt_interactive_decline_accept_and_failure(self) -> None:
        self._seed_legacy_opt("app")
        recorded: list[list[str]] = []

        # Decline
        rc_no = cli.main(
            ["uninstall", "--app"],
            paths=self.paths,
            is_tty=True,
            input_fn=lambda _p: "n",
            run_cmd=lambda cmd, **_kw: recorded.append(list(cmd)) or _fake_completed(cmd, 0),
            out=io.StringIO(),
        )
        self.assertEqual(rc_no, 0)
        self.assertEqual(recorded, [])

        # Accept -> exact argv list invoked
        rc_yes = cli.main(
            ["uninstall", "--app"],
            paths=self.paths,
            is_tty=True,
            input_fn=lambda _p: "y",
            run_cmd=lambda cmd, **_kw: recorded.append(list(cmd)) or _fake_completed(cmd, 0),
            out=io.StringIO(),
        )
        self.assertEqual(rc_yes, 0)
        self.assertEqual(len(recorded), 2)
        self.assertEqual(recorded[0][:4], ["sudo", "rm", "-rf", "--"])
        self.assertIn(str(self.paths.legacy_opt_dirs("app")[0]), recorded[0])
        self.assertEqual(recorded[1], ["sudo", "update-desktop-database", str(self.sys_apps)])

        # Non-zero sudo exit fails cleanly with exit 1
        err = io.StringIO()
        rc_fail = cli.main(
            ["uninstall", "--app", "-y"],
            paths=self.paths,
            is_tty=True,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
            out=io.StringIO(),
            err=err,
        )
        self.assertEqual(rc_fail, 1)
        self.assertIn("Legacy system cleanup failed", err.getvalue())

        # Missing sudo binary fails cleanly with exit 1
        err_missing = io.StringIO()

        def raise_fnf(_cmd, **_kw):
            raise FileNotFoundError("sudo")

        rc_fnf = cli.main(
            ["uninstall", "--app", "-y"],
            paths=self.paths,
            is_tty=True,
            run_cmd=raise_fnf,
            out=io.StringIO(),
            err=err_missing,
        )
        self.assertEqual(rc_fnf, 1)
        self.assertIn("sudo", err_missing.getvalue())

    def test_shared_system_pixmap_preserved_until_last_opt_variant(self) -> None:
        self._seed_legacy_opt("app")
        self._seed_legacy_opt("ide")
        sys_pixmap = self.sys_pixmaps / "antigravity.png"
        sys_pixmap.write_bytes(FAKE_PNG)

        # Removing only app while ide /opt still exists preserves shared pixmap
        found_app_only = cli.find_legacy_system_paths(["app"], self.paths)
        self.assertNotIn(sys_pixmap, found_app_only)

        # Removing both includes shared pixmap
        found_both = cli.find_legacy_system_paths(["app", "ide"], self.paths)
        self.assertIn(sys_pixmap, found_both)


class TestStateCleanupAndSelfPurge(BaseMigrationTestCase):
    def test_state_preserved_when_other_variant_remains_and_cleaned_on_last(self) -> None:
        self._seed_variant("app")
        self._seed_variant("ide")
        self.paths.cli_bin_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.cli_bin_path.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

        # Remove app only -> state_dir and antigravity-2/ remain
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc1 = cli.main(
                ["uninstall", "--app"],
                paths=self.paths,
                is_tty=False,
                out=io.StringIO(),
            )
        self.assertEqual(rc1, 0)
        self.assertTrue(self.paths.state_dir.is_dir())
        self.assertTrue((self.paths.xdg_data_home / "antigravity-2").is_dir())

        # Remove last remaining variant (ide) -> state_dir and empty antigravity-2/ removed,
        # cli_bin_path kept by default and printed
        out = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc2 = cli.main(
                ["uninstall", "--ide"],
                paths=self.paths,
                is_tty=False,
                out=out,
            )
        self.assertEqual(rc2, 0)
        self.assertFalse(self.paths.state_dir.exists())
        self.assertFalse((self.paths.xdg_data_home / "antigravity-2").exists())
        self.assertTrue(self.paths.cli_bin_path.is_file())
        self.assertIn(str(self.paths.cli_bin_path), out.getvalue())

    def test_self_and_purge_flags_and_dry_run(self) -> None:
        for flag in ("--self", "--purge"):
            self._seed_variant("app")
            self.paths.cli_bin_path.parent.mkdir(parents=True, exist_ok=True)
            self.paths.cli_bin_path.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

            # Dry-run leaves cli_bin_path intact
            rc_dry = cli.main(
                ["uninstall", "--app", flag, "--dry-run"],
                paths=self.paths,
                is_tty=False,
                out=io.StringIO(),
            )
            self.assertEqual(rc_dry, 0)
            self.assertTrue(self.paths.cli_bin_path.is_file())

            # Real run removes cli_bin_path
            with mock.patch.object(cli, "_refresh_desktop_caches"):
                rc = cli.main(
                    ["uninstall", "--app", flag],
                    paths=self.paths,
                    is_tty=False,
                    out=io.StringIO(),
                )
            self.assertEqual(rc, 0)
            self.assertFalse(self.paths.cli_bin_path.exists())

    def test_kept_cli_note_omitted_when_cli_bin_missing(self) -> None:
        self._seed_variant("app")
        self.assertFalse(self.paths.cli_bin_path.exists())

        out = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.main(
                ["uninstall", "--app"],
                paths=self.paths,
                is_tty=False,
                out=out,
            )
        self.assertEqual(rc, 0)
        self.assertNotIn("was kept. Pass --self or --purge", out.getvalue())

        out_empty = io.StringIO()
        rc_empty = cli.main(
            ["uninstall", "--both"],
            paths=self.paths,
            is_tty=False,
            out=out_empty,
        )
        self.assertEqual(rc_empty, 0)
        self.assertNotIn("was kept", out_empty.getvalue())


class TestOptMigrationDuringInstall(BaseMigrationTestCase):
    def _hub_router(self, version: str = "2.36.0"):
        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": version, "execution_id": "42"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/{version}-42/linux-x64/Antigravity.tar.gz"
        return make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )

    def test_fresh_install_with_opt_non_tty_interactive_and_sudo_failure(self) -> None:
        self._seed_legacy_opt("app")
        urlopen, _ = self._hub_router()
        recorded: list[list[str]] = []

        def fake_run_non_tty(cmd, **_kw):
            recorded.append(list(cmd))
            if cmd[0] == "rpm":
                return _fake_completed(cmd, 1)
            return _fake_completed(cmd, 0)

        # Non-TTY completes install and prints sudo command without running sudo
        out = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=False,
                run_cmd=fake_run_non_tty,
                out=out,
            )
        self.assertEqual(rc, 0)
        self.assertTrue(self.paths.current_link("app").is_symlink())
        self.assertFalse(any(c[0] == "sudo" for c in recorded))
        text = out.getvalue()
        self.assertIn("~/.local", text)
        self.assertIn("~/.config/", text)
        self.assertIn("sudo rm -rf --", text)

        # Interactive confirmation runs sudo; if sudo fails, install still returns 0 with warning
        sudo_calls: list[list[str]] = []

        def fake_run_sudo_fail(cmd, **_kw):
            if cmd[0] == "rpm":
                return _fake_completed(cmd, 1)
            sudo_calls.append(list(cmd))
            return _fake_completed(cmd, 1)

        out_fail = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_fail = cli.install_or_update_variant(
                "app",
                self.paths,
                force=True,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=True,
                input_fn=lambda _p: "y",
                run_cmd=fake_run_sudo_fail,
                out=out_fail,
            )
        self.assertEqual(rc_fail, 0)
        self.assertEqual(len(sudo_calls), 1)
        self.assertEqual(sudo_calls[0][:4], ["sudo", "rm", "-rf", "--"])
        self.assertIn("Warning:", out_fail.getvalue())

    def test_dry_run_reports_opt_without_running_sudo(self) -> None:
        self._seed_legacy_opt("app")
        urlopen, _ = self._hub_router()
        recorded: list[list[str]] = []

        def fake_run(cmd, **_kw):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 1)

        out = io.StringIO()
        rc = cli.install_or_update_variant(
            "app",
            self.paths,
            dry_run=True,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            is_tty=True,
            run_cmd=fake_run,
            out=out,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(any(c[0] == "sudo" for c in recorded))
        self.assertIn("sudo rm -rf --", out.getvalue())
        self.assertIn("[dry-run]", out.getvalue())


class TestRPMAndOSDetection(BaseMigrationTestCase):
    def test_traditional_fedora_vs_atomic_and_absent_rpm(self) -> None:
        # Traditional Fedora (ostree_booted_path does not exist)
        out_trad = io.StringIO()
        detected = cli.report_legacy_rpm(
            "app",
            self.paths,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 0, stdout="antigravity2-2.0\n"),
            out=out_trad,
        )
        self.assertTrue(detected)
        self.assertIn("sudo dnf remove antigravity2", out_trad.getvalue())

        # Fedora Atomic (ostree_booted_path exists)
        self.ostree_booted.write_text("", encoding="utf-8")
        out_atomic = io.StringIO()
        detected_ide = cli.report_legacy_rpm(
            "ide",
            self.paths,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 0, stdout="antigravity2-ide-2.0\n"),
            out=out_atomic,
        )
        self.assertTrue(detected_ide)
        self.assertIn("rpm-ostree uninstall antigravity2-ide", out_atomic.getvalue())

        # RPM not installed (rc=1)
        out_none = io.StringIO()
        self.assertFalse(
            cli.report_legacy_rpm(
                "app",
                self.paths,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=out_none,
            )
        )
        self.assertEqual(out_none.getvalue(), "")

        # Missing rpm binary (FileNotFoundError)
        def raise_fnf(_cmd, **_kw):
            raise FileNotFoundError("rpm")

        out_fnf = io.StringIO()
        self.assertFalse(cli.report_legacy_rpm("app", self.paths, run_cmd=raise_fnf, out=out_fnf))
        self.assertEqual(out_fnf.getvalue(), "")


class TestLegacyUserUpgradeAndPixmapMigration(BaseMigrationTestCase):
    def test_upgrade_from_legacy_user_dir_and_pixmap_cleans_up(self) -> None:
        legacy_dir = self.paths.legacy_user_dirs("app")[0]
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "version.txt").write_text("2.35.0\n", encoding="utf-8")
        self.paths.pixmaps_dir.mkdir(parents=True)
        old_pixmap = self.paths.pixmaps_dir / "antigravity.png"
        old_pixmap.write_bytes(FAKE_PNG)

        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "7"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-7/linux-x64/Antigravity.tar.gz"
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )

        # Dry-run leaves legacy dir and pixmap intact
        rc_dry = cli.install_or_update_variant(
            "app",
            self.paths,
            dry_run=True,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
            out=io.StringIO(),
        )
        self.assertEqual(rc_dry, 0)
        self.assertTrue(legacy_dir.is_dir())
        self.assertTrue(old_pixmap.is_file())

        # Real upgrade extracts hicolor icon, removes old pixmap + empty pixmaps/, removes legacy dir
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=io.StringIO(),
            )
        self.assertEqual(rc, 0)
        self.assertTrue(self.paths.icon_path("app").is_file())
        self.assertFalse(old_pixmap.exists())
        self.assertFalse(self.paths.pixmaps_dir.exists())
        self.assertFalse(legacy_dir.exists())

    def test_up_to_date_legacy_user_migrates_pixmap_and_preserves_shared_for_other_variant(self) -> None:
        # App is already up to date in legacy user dir, without hicolor icon yet
        legacy_app = self.paths.legacy_user_dirs("app")[0]
        legacy_app.mkdir(parents=True)
        (legacy_app / "version.txt").write_text("2.36.0\n", encoding="utf-8")

        # IDE also has an unmigrated legacy user dir without hicolor icon
        legacy_ide = self.paths.legacy_user_dirs("ide")[0]
        legacy_ide.mkdir(parents=True)
        (legacy_ide / "version.txt").write_text("2.8.0\n", encoding="utf-8")

        self.paths.pixmaps_dir.mkdir(parents=True)
        shared_pixmap = self.paths.pixmaps_dir / "antigravity.png"
        shared_pixmap.write_bytes(FAKE_PNG)

        rel_json = json.dumps({"version": "2.36.0", "execution_id": "1"}).encode()
        urlopen, _ = make_router({cli.HUB_RELEASES_URL: (rel_json, None)})

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=io.StringIO(),
            )
        self.assertEqual(rc, 0)
        # App got its hicolor icon, but shared pixmap is preserved because IDE still needs it
        self.assertEqual(self.paths.icon_path("app").read_bytes(), FAKE_PNG)
        self.assertTrue(shared_pixmap.is_file())

        # Once IDE gets its hicolor icon, migrating removes shared pixmap and empty pixmaps/
        cli.atomic_write_bytes(self.paths.icon_path("ide"), FAKE_PNG, mode=0o644)
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            migrated = cli.migrate_legacy_user_pixmap("app", self.paths, out=io.StringIO())
        self.assertTrue(migrated)
        self.assertFalse(shared_pixmap.exists())
        self.assertFalse(self.paths.pixmaps_dir.exists())

    def test_up_to_date_legacy_user_ide_updates_desktop_icon_and_skips_v1_marker(self) -> None:
        legacy_ide = self.paths.legacy_user_dirs("ide")[0]
        legacy_ide.mkdir(parents=True)
        (legacy_ide / "version.txt").write_text("2.9.0\n", encoding="utf-8")

        self.paths.pixmaps_dir.mkdir(parents=True)
        shared_pixmap = self.paths.pixmaps_dir / "antigravity.png"
        shared_pixmap.write_bytes(FAKE_PNG)

        self.paths.applications_dir.mkdir(parents=True, exist_ok=True)
        ide_desktop = self.paths.desktop_path("ide")
        ide_desktop.write_text(
            "[Desktop Entry]\n"
            "Name=Antigravity IDE\n"
            f"Exec={self.paths.bin_link('ide')} %F\n"
            "Icon=antigravity\n"
            "\n"
            "[Desktop Action new-empty-window]\n"
            "Name=New Empty Window\n"
            "Icon=antigravity\n",
            encoding="utf-8",
        )

        ide_rel = json.dumps({"version": "2.9.0", "execution_id": "1"}).encode()
        ide_api_url = cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-x64")
        ide_api = json.dumps(
            {
                "sha256hash": "a" * 64,
                "url": "https://storage.googleapis.com/antigravity-public/ide/2.9.0/linux-x64/Antigravity%20IDE.tar.gz",
            }
        ).encode()
        urlopen, _ = make_router(
            {
                cli.IDE_RELEASES_URL: (ide_rel, None),
                ide_api_url: (ide_api, None),
            }
        )

        with mock.patch.object(cli, "_refresh_desktop_caches") as mock_refresh:
            rc = cli.install_or_update_variant(
                "ide",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=io.StringIO(),
            )
        self.assertEqual(rc, 0)
        self.assertEqual(self.paths.icon_path("ide").read_bytes(), FAKE_PNG)
        self.assertFalse(shared_pixmap.exists())
        updated_desktop = ide_desktop.read_text(encoding="utf-8")
        self.assertNotIn("Icon=antigravity\n", updated_desktop)
        self.assertEqual(updated_desktop.count("Icon=antigravity-ide\n"), 2)
        mock_refresh.assert_called_once()

        # v1.x legacy desktop with LEGACY_MARKER is never modified
        ide_desktop.write_text(
            "[Desktop Entry]\n"
            "Exec=/usr/share/antigravity/antigravity-ide\n"
            "Icon=antigravity\n",
            encoding="utf-8",
        )
        self.assertFalse(cli._update_legacy_desktop_icon("ide", self.paths))
        self.assertIn("Icon=antigravity\n", ide_desktop.read_text(encoding="utf-8"))

    def test_v1_url_handler_and_system_pixmap_preserved(self) -> None:
        self._seed_legacy_opt("app")
        url_handler = self.sys_apps / "antigravity-url-handler.desktop"
        url_handler.write_text(
            "[Desktop Entry]\nExec=/usr/share/antigravity/antigravity --open-url %U\n",
            encoding="utf-8",
        )
        sys_pixmap = self.sys_pixmaps / "antigravity.png"
        sys_pixmap.write_bytes(FAKE_PNG)
        self.legacy_v1_dir.mkdir()

        found = cli.find_legacy_system_paths(["app"], self.paths)
        self.assertNotIn(url_handler, found)
        self.assertNotIn(sys_pixmap, found)

        # Without v1.x markers, both legacy system files are included in cleanup
        url_handler.write_text(
            "[Desktop Entry]\nExec=/opt/antigravity-Linux/antigravity --open-url %U\n",
            encoding="utf-8",
        )
        self.legacy_v1_dir.rmdir()
        found_without_v1 = cli.find_legacy_system_paths(["app"], self.paths)
        self.assertIn(url_handler, found_without_v1)
        self.assertIn(sys_pixmap, found_without_v1)


class TestAntigravityAppMigrationAndGuards(BaseMigrationTestCase):
    def _seed_v010_app(self, version: str = "2.41.3") -> tuple[Path, Path, Path]:
        ver_dir = self.paths.versions_dir("app") / version
        ver_dir.mkdir(parents=True, exist_ok=True)
        (ver_dir / "version.txt").write_text(f"{version}\n", encoding="utf-8")
        old_bin = ver_dir / "antigravity"
        old_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(old_bin, 0o755)
        cli.atomic_symlink(Path("versions") / version, self.paths.current_link("app"))
        old_link = self.paths.bin_dir / "antigravity"
        cli.atomic_symlink(self.paths.current_link("app") / "antigravity", old_link)
        self.paths.applications_dir.mkdir(parents=True, exist_ok=True)
        old_desktop = self.paths.applications_dir / "antigravity.desktop"
        old_desktop.write_text(f"[Desktop Entry]\nExec={old_link} %F\n", encoding="utf-8")
        stale_two = self.paths.applications_dir / "antigravity-2.desktop"
        stale_two.write_text("[Desktop Entry]\nName=Stale\n", encoding="utf-8")
        return old_link, old_desktop, stale_two

    def test_v010_upgrade_migrates_launcher_and_desktop_and_dry_run_is_readonly(self) -> None:
        old_link, old_desktop, stale_two = self._seed_v010_app()
        tarball = build_hub_tarball(binary_name="antigravity-app")
        rel_json = json.dumps({"version": "2.42.0", "execution_id": "42"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.42.0-42/linux-x64/Antigravity.tar.gz"
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )

        dry_out = io.StringIO()
        rc_dry = cli.install_or_update_variant(
            "app",
            self.paths,
            dry_run=True,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
            out=dry_out,
        )
        self.assertEqual(rc_dry, 0)
        self.assertIn(f"[dry-run] Would migrate CLI launcher {old_link} -> {self.paths.bin_link('app')}.", dry_out.getvalue())
        self.assertIn(f"[dry-run] Would remove legacy desktop entry {old_desktop}.", dry_out.getvalue())
        self.assertIn(f"[dry-run] Would remove legacy desktop entry {stale_two}.", dry_out.getvalue())
        self.assertTrue(old_link.is_symlink())
        self.assertTrue(old_desktop.is_file())
        self.assertTrue(stale_two.is_file())

        out = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=out,
            )
        self.assertEqual(rc, 0)
        self.assertFalse(old_link.exists() or old_link.is_symlink())
        self.assertFalse(old_desktop.exists())
        self.assertFalse(stale_two.exists())
        self.assertEqual(
            self.paths.bin_link("app").resolve(),
            (self.paths.versions_dir("app") / "2.42.0" / "antigravity-app").resolve(),
        )
        self.assertTrue(self.paths.desktop_path("app").is_file())
        self.assertIn(f"Migrated CLI launcher: {old_link} -> {self.paths.bin_link('app')}.", out.getvalue())

    def test_failed_upgrade_preserves_old_managed_launcher_and_desktop(self) -> None:
        old_link, old_desktop, stale_two = self._seed_v010_app()
        rel_json = json.dumps({"version": "2.42.0", "execution_id": "42"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.42.0-42/linux-x64/Antigravity.tar.gz"
        bad_tar = build_hub_tarball(binary_name="missing-bin")
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (bad_tar, {"Content-Length": str(len(bad_tar))}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1),
                out=io.StringIO(),
            )
        self.assertTrue(old_link.is_symlink())
        self.assertTrue(old_desktop.is_file())
        self.assertTrue(stale_two.is_file())

    def test_legacy_bin_link_guards_and_symlinked_home(self) -> None:
        self.paths.bin_dir.mkdir(parents=True, exist_ok=True)
        old_link = self.paths.bin_dir / "antigravity"
        variant_root = self.paths.variant_root("app")
        variant_root.mkdir(parents=True, exist_ok=True)

        # Preserved non-managed entries
        old_link.write_text("#!/bin/sh\necho wrapper\n", encoding="utf-8")
        self.assertEqual(cli._find_legacy_user_bin_links("app", self.paths), [])
        old_link.unlink()

        old_link.mkdir()
        self.assertEqual(cli._find_legacy_user_bin_links("app", self.paths), [])
        old_link.rmdir()

        prefix_collision = self.paths.app_data_root / "app-other" / "antigravity"
        outside = self.root / "outside"
        outside.mkdir()
        repointed_current = variant_root / "current"
        os.symlink(outside, repointed_current)
        unsafe_targets = [
            "/usr/share/antigravity/antigravity",
            str(self.root / "other-app"),
            str(prefix_collision),
            str(variant_root / ".." / "other" / "antigravity"),
            str(repointed_current / "antigravity"),
            str(variant_root),
        ]
        for target in unsafe_targets:
            with self.subTest(target=target):
                if old_link.is_symlink():
                    old_link.unlink()
                os.symlink(target, old_link)
                self.assertEqual(cli._find_legacy_user_bin_links("app", self.paths), [])
        old_link.unlink()
        repointed_current.unlink()

        # Relative managed symlink and dangling post-prune symlink are removed
        os.symlink(Path("..") / "share" / "antigravity-2" / "app" / "current" / "antigravity", old_link)
        cli.atomic_symlink(Path("versions") / "2.41.3", repointed_current)
        self.assertEqual(cli._find_legacy_user_bin_links("app", self.paths), [old_link])
        self.assertEqual(cli._cleanup_legacy_user_bin_links("app", self.paths), [old_link])
        self.assertFalse(old_link.is_symlink())

        # Fedora Atomic /home -> /var/home style symlinked HOME
        real_home = self.root / "var_home"
        real_home.mkdir()
        home_alias = self.root / "home_alias"
        os.symlink(real_home, home_alias)
        alias_paths = cli.Paths(
            home=home_alias,
            xdg_data_home=home_alias / ".local" / "share",
            xdg_state_home=home_alias / ".local" / "state",
            xdg_config_home=home_alias / ".config",
        )
        alias_paths.bin_dir.mkdir(parents=True, exist_ok=True)
        alias_link = alias_paths.bin_dir / "antigravity"
        os.symlink(
            real_home / ".local" / "share" / "antigravity-2" / "app" / "current" / "antigravity",
            alias_link,
        )
        self.assertEqual(cli._find_legacy_user_bin_links("app", alias_paths), [alias_link])

    def test_duplicate_v1_legacy_desktop_guard_and_dir_safety(self) -> None:
        self.paths.applications_dir.mkdir(parents=True, exist_ok=True)
        sys_v1 = self.sys_apps / "antigravity.desktop"
        user_legacy_copy = self.paths.applications_dir / "antigravity-legacy.desktop"
        old_desktop = self.paths.applications_dir / "antigravity.desktop"

        # Directory entries are never returned for removal
        old_desktop.mkdir()
        self.assertEqual(cli._find_legacy_user_desktops_to_remove("app", self.paths), [])
        old_desktop.rmdir()

        # Without system v1.x entry, keep antigravity-legacy.desktop
        user_legacy_copy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        self.assertNotIn(user_legacy_copy, cli._find_legacy_user_desktops_to_remove("app", self.paths))

        # System entry without marker still keeps antigravity-legacy.desktop
        sys_v1.write_text("[Desktop Entry]\nExec=/opt/antigravity-Linux/antigravity\n", encoding="utf-8")
        self.assertNotIn(user_legacy_copy, cli._find_legacy_user_desktops_to_remove("app", self.paths))

        # Both exist with marker -> remove duplicate user copy
        sys_v1.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        self.assertIn(user_legacy_copy, cli._find_legacy_user_desktops_to_remove("app", self.paths))

        # User legacy copy without marker -> keep
        user_legacy_copy.write_text("[Desktop Entry]\nExec=/custom/antigravity\n", encoding="utf-8")
        self.assertNotIn(user_legacy_copy, cli._find_legacy_user_desktops_to_remove("app", self.paths))

        # Managed old desktop without marker is removed; v1.x old desktop with marker is kept
        old_desktop.write_text("[Desktop Entry]\nExec=/home/user/.local/bin/antigravity\n", encoding="utf-8")
        self.assertIn(old_desktop, cli._find_legacy_user_desktops_to_remove("app", self.paths))
        old_desktop.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        self.assertNotIn(old_desktop, cli._find_legacy_user_desktops_to_remove("app", self.paths))

    def test_uninstall_removes_managed_legacy_and_keeps_unmanaged(self) -> None:
        self._seed_variant("app", version="2.42.0")
        old_link = self.paths.bin_dir / "antigravity"
        os.symlink(self.paths.current_link("app") / "antigravity", old_link)
        old_desktop = self.paths.applications_dir / "antigravity.desktop"
        old_desktop.write_text("[Desktop Entry]\nExec=/home/u/.local/bin/antigravity\n", encoding="utf-8")
        stale_two = self.paths.applications_dir / "antigravity-2.desktop"
        stale_two.write_text("stale", encoding="utf-8")
        sys_v1 = self.sys_apps / "antigravity.desktop"
        sys_v1.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        dup_legacy = self.paths.applications_dir / "antigravity-legacy.desktop"
        dup_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")

        dry_out = io.StringIO()
        rc_dry = cli.main(["uninstall", "--app", "--user", "--dry-run"], paths=self.paths, is_tty=False, out=dry_out)
        self.assertEqual(rc_dry, 0)
        for p in (self.paths.bin_link("app"), old_link, old_desktop, stale_two, dup_legacy):
            self.assertIn(f"[dry-run] Would remove {p}.", dry_out.getvalue())
            self.assertTrue(p.exists() or p.is_symlink())

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.main(["uninstall", "--app", "--user"], paths=self.paths, is_tty=False, out=io.StringIO())
        self.assertEqual(rc, 0)
        for p in (self.paths.bin_link("app"), old_link, self.paths.desktop_path("app"), old_desktop, stale_two, dup_legacy):
            self.assertFalse(p.exists() or p.is_symlink())
        self.assertTrue(sys_v1.is_file())

        # Unmanaged launcher and v1.x user desktop survive uninstall
        self._seed_variant("app", version="2.42.0")
        os.symlink("/usr/share/antigravity/antigravity", old_link)
        old_desktop.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/antigravity\n", encoding="utf-8")
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_keep = cli.main(["uninstall", "--app", "--user"], paths=self.paths, is_tty=False, out=io.StringIO())
        self.assertEqual(rc_keep, 0)
        self.assertTrue(old_link.is_symlink())
        self.assertTrue(old_desktop.is_file())

    def test_find_legacy_system_paths_detects_old_names(self) -> None:
        old_bin = self.sys_bin / "antigravity"
        old_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        old_desktop = self.sys_apps / "antigravity.desktop"
        old_desktop.write_text("[Desktop Entry]\nExec=/opt/Antigravity-x64/antigravity\n", encoding="utf-8")
        old_two = self.sys_apps / "antigravity-2.desktop"
        old_two.write_text("[Desktop Entry]\nName=Antigravity 2\n", encoding="utf-8")

        found = cli.find_legacy_system_paths(["app"], self.paths)
        self.assertIn(old_bin, found)
        self.assertIn(old_desktop, found)
        self.assertIn(old_two, found)


if __name__ == "__main__":
    unittest.main()
