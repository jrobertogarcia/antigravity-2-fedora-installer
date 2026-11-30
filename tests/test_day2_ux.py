"""Unit tests for Day-2 timer, clickable notifications, and opt-in auto-update."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from test_core_updater import (
    BaseUpdaterTestCase,
    build_hub_tarball,
    build_ide_tarball,
    cli,
    make_router,
)


def _fake_completed(cmd: list[str], returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)


class BaseDay2TestCase(BaseUpdaterTestCase):
    def _seed_installed(self, key: str, version: str = "2.35.0") -> None:
        variant = cli.VARIANTS[key]
        ver_dir = self.paths.versions_dir(key) / version
        ver_dir.mkdir(parents=True, exist_ok=True)
        (ver_dir / "version.txt").write_text(f"{version}\n", encoding="utf-8")
        bin_file = ver_dir / variant.binary_name
        bin_file.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(bin_file, 0o755)
        cli.atomic_symlink(Path("versions") / version, self.paths.current_link(key))
        cli.atomic_symlink(
            self.paths.current_link(key) / variant.binary_name,
            self.paths.bin_link(key),
        )

    def _seed_running_pid(self, key: str, pid: int = 4242) -> None:
        pid_dir = self.proc_root / str(pid)
        pid_dir.mkdir(parents=True, exist_ok=True)
        exe_target = self.paths.current_link(key) / cli.VARIANTS[key].binary_name
        os.symlink(str(exe_target), pid_dir / "exe")

    def _hub_routes(self, version: str = "2.36.0", exec_id: str = "100"):
        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": version, "execution_id": exec_id}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/{version}-{exec_id}/linux-x64/Antigravity.tar.gz"
        return {
            cli.HUB_RELEASES_URL: (rel_json, None),
            dl_url: (tarball, {"Content-Length": str(len(tarball))}),
        }, dl_url

    def _ide_routes(self, version: str = "2.9.0", exec_id: str = "200"):
        tarball = build_ide_tarball()
        sha = hashlib.sha256(tarball).hexdigest()
        rel_json = json.dumps({"version": version, "execution_id": exec_id}).encode()
        dl_url = f"https://storage.googleapis.com/antigravity-public/ide/{version}/linux-x64/Antigravity%20IDE.tar.gz"
        api_url = cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-x64")
        api_json = json.dumps({"sha256hash": sha, "url": dl_url}).encode()
        return {
            cli.IDE_RELEASES_URL: (rel_json, None),
            api_url: (api_json, None),
            dl_url: (tarball, {"Content-Length": str(len(tarball))}),
        }, dl_url


class TestSystemdTimerLifecycle(BaseDay2TestCase):
    def test_unit_file_contents_and_constraints(self) -> None:
        service = cli.render_service_unit()
        self.assertIn("Type=oneshot", service)
        self.assertIn("ExecStart=%h/.local/bin/antigravity-update background-check", service)
        self.assertNotIn("network-online.target", service)

        timer = cli.render_timer_unit()
        self.assertIn("Persistent=true", timer)
        self.assertIn("WantedBy=timers.target", timer)
        self.assertIn("OnBootSec=10m", timer)
        self.assertIn("OnUnitActiveSec=6h", timer)

    def test_install_enables_timer_by_default_and_respects_no_timer_dry_run_and_config(self) -> None:
        routes, _ = self._hub_routes("2.36.0")
        urlopen, _ = make_router(routes)
        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 0)

        # 1. --dry-run writes no units and invokes no systemctl
        out_dry = io.StringIO()
        rc_dry = cli.main(
            ["install", "--mode", "app", "--dry-run"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            is_tty=False,
            run_cmd=fake_run,
            out=out_dry,
        )
        self.assertEqual(rc_dry, 0)
        self.assertIn("[dry-run] Would install and enable systemd user timer.", out_dry.getvalue())
        self.assertFalse(self.paths.service_unit_path.exists())
        self.assertFalse(self.paths.timer_unit_path.exists())
        self.assertEqual(recorded, [])

        # 2. --no-timer writes no units and invokes no systemctl
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_no_timer = cli.main(
                ["install", "--mode", "app", "--no-timer"],
                paths=self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_no_timer, 0)
        self.assertFalse(self.paths.service_unit_path.exists())
        self.assertEqual(recorded, [])

        # 3. config timer_enabled=False skips timer installation
        cli.save_config(self.paths, {"timer_enabled": False, "auto_update": False})
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_cfg = cli.main(
                ["install", "--mode", "app", "--force"],
                paths=self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_cfg, 0)
        self.assertFalse(self.paths.service_unit_path.exists())
        self.assertEqual(recorded, [])

        # 4. Default (timer_enabled=True) installs units and calls daemon-reload + enable --now
        cli.save_config(self.paths, {"timer_enabled": True, "auto_update": False})
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_default = cli.main(
                ["install", "--mode", "app", "--force"],
                paths=self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_default, 0)
        self.assertTrue(self.paths.service_unit_path.is_file())
        self.assertTrue(self.paths.timer_unit_path.is_file())
        self.assertEqual(
            recorded,
            [
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "--now", "antigravity-update.timer"],
            ],
        )

    def test_systemctl_missing_or_failing_degrades_gracefully(self) -> None:
        def missing_run(_cmd, **_kwargs):
            raise FileNotFoundError("systemctl")

        out_missing = io.StringIO()
        ok = cli.install_timer(self.paths, run_cmd=missing_run, out=out_missing)
        self.assertFalse(ok)
        self.assertTrue(self.paths.service_unit_path.is_file())
        self.assertIn("Warning:", out_missing.getvalue())

        out_status = io.StringIO()
        rc_status = cli.timer_status(self.paths, run_cmd=missing_run, out=out_status)
        self.assertEqual(rc_status, 0)
        self.assertIn("unavailable", out_status.getvalue())

        def failing_run(cmd, **_kwargs):
            return _fake_completed(cmd, 1, stderr="Failed to connect to bus")

        out_fail = io.StringIO()
        ok_fail = cli.install_timer(self.paths, run_cmd=failing_run, out=out_fail)
        self.assertFalse(ok_fail)
        self.assertIn("Failed to connect to bus", out_fail.getvalue())

    def test_zero_variant_uninstall_teardown_and_partial_preservation(self) -> None:
        self._seed_installed("app")
        self._seed_installed("ide")
        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 0)

        cli.install_timer(self.paths, run_cmd=fake_run, out=io.StringIO())
        cli.save_state(self.paths, {"last_notified": {"app": "2.36.0"}})
        recorded.clear()

        # Removing only app keeps timer and state.json because ide remains
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_partial = cli.main(
                ["uninstall", "--app", "--user"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_partial, 0)
        self.assertTrue(self.paths.timer_unit_path.is_file())
        self.assertTrue(self.paths.notify_state_path.is_file())
        self.assertEqual(recorded, [])

        # Dry-run of removing the last variant prints planned teardown without mutating
        out_dry = io.StringIO()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_dry = cli.main(
                ["uninstall", "--ide", "--user", "--dry-run"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=out_dry,
            )
        self.assertEqual(rc_dry, 0)
        self.assertIn("[dry-run] Would disable and remove systemd user timer.", out_dry.getvalue())
        self.assertTrue(self.paths.timer_unit_path.is_file())
        self.assertEqual(recorded, [])

        # Removing the last variant disables/removes timer and cleans state.json
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_last = cli.main(
                ["uninstall", "--ide", "--user"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_last, 0)
        self.assertFalse(self.paths.timer_unit_path.exists())
        self.assertFalse(self.paths.service_unit_path.exists())
        self.assertFalse(self.paths.notify_state_path.exists())
        self.assertEqual(
            recorded,
            [
                ["systemctl", "--user", "disable", "--now", "antigravity-update.timer"],
                ["systemctl", "--user", "daemon-reload"],
            ],
        )

        # Subsequent uninstall when no timer files exist makes zero systemctl calls
        recorded.clear()
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_empty = cli.main(
                ["uninstall", "--both", "--user"],
                paths=self.paths,
                is_tty=False,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_empty, 0)
        self.assertEqual(recorded, [])

    def test_timer_subcommands_and_status_output(self) -> None:
        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            if "is-enabled" in cmd:
                return _fake_completed(cmd, 0, stdout="enabled\n")
            if "is-active" in cmd:
                return _fake_completed(cmd, 0, stdout="active\n")
            return _fake_completed(cmd, 0)

        rc_en = cli.main(
            ["timer", "enable"],
            paths=self.paths,
            run_cmd=fake_run,
            out=io.StringIO(),
        )
        self.assertEqual(rc_en, 0)
        self.assertTrue(cli.load_config(self.paths)["timer_enabled"])
        self.assertTrue(self.paths.timer_unit_path.is_file())

        out_tstatus = io.StringIO()
        rc_ts = cli.main(
            ["timer", "status"],
            paths=self.paths,
            run_cmd=fake_run,
            out=out_tstatus,
        )
        self.assertEqual(rc_ts, 0)
        self.assertIn("Unit files: installed", out_tstatus.getvalue())
        self.assertIn("Enabled: enabled", out_tstatus.getvalue())
        self.assertIn("Active: active", out_tstatus.getvalue())

        out_status = io.StringIO()
        rc_s = cli.main(["status"], paths=self.paths, out=out_status)
        self.assertEqual(rc_s, 0)
        self.assertIn("Auto-update: disabled", out_status.getvalue())
        self.assertIn("Background timer: installed", out_status.getvalue())

        rc_dis = cli.main(
            ["timer", "disable"],
            paths=self.paths,
            run_cmd=fake_run,
            out=io.StringIO(),
        )
        self.assertEqual(rc_dis, 0)
        self.assertFalse(cli.load_config(self.paths)["timer_enabled"])
        self.assertFalse(self.paths.timer_unit_path.exists())


class TestOfflineGuardAndBackgroundResilience(BaseDay2TestCase):
    def test_nm_online_offline_exits_zero_without_http(self) -> None:
        self._seed_installed("app", "2.35.0")
        self.nm_online.write_text("#!/bin/sh\n", encoding="utf-8")

        called_http = False

        def fail_urlopen(*_args, **_kwargs):
            nonlocal called_http
            called_http = True
            raise AssertionError("Should not query upstream when offline")

        def offline_run(cmd, **_kwargs):
            return _fake_completed(cmd, 1)

        rc = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=fail_urlopen,
            run_cmd=offline_run,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertFalse(called_http)

    def test_nm_online_online_proceeds_to_upstream(self) -> None:
        self._seed_installed("app", "2.36.0")
        self.nm_online.write_text("#!/bin/sh\n", encoding="utf-8")
        routes, _ = self._hub_routes("2.36.0")
        urlopen, seen = make_router(routes)

        def online_run(cmd, **_kwargs):
            return _fake_completed(cmd, 0)

        rc = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            run_cmd=online_run,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertIn(cli.HUB_RELEASES_URL, seen)

    def test_missing_nm_online_and_network_error_exits_zero_silently(self) -> None:
        self._seed_installed("app", "2.35.0")

        def network_fail(*_args, **_kwargs):
            raise urllib.error.URLError("Temporary failure in name resolution")

        rc = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=network_fail,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)

    def test_lock_held_and_zero_variants_exit_zero(self) -> None:
        called = False

        def fail_run(*_args, **_kwargs):
            nonlocal called
            called = True
            raise AssertionError("Should not run commands when zero variants are installed")

        # Zero variants installed
        self.nm_online.write_text("#!/bin/sh\n", encoding="utf-8")
        rc_none = cli.main(
            ["background-check"],
            paths=self.paths,
            run_cmd=fail_run,
            out=io.StringIO(),
        )
        self.assertEqual(rc_none, 0)
        self.assertFalse(called)

        # Lock held by another process
        self._seed_installed("app", "2.35.0")
        self.nm_online.unlink()
        with cli.FileLock(self.paths.lock_path):
            rc_locked = cli.main(
                ["background-check"],
                paths=self.paths,
                urlopen=fail_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc_locked, 0)


class TestNotificationDedupAndDispatch(BaseDay2TestCase):
    def test_dedup_re_notify_on_newer_version_and_clear_on_update(self) -> None:
        self._seed_installed("app", "2.35.0")
        routes_36, _ = self._hub_routes("2.36.0")
        urlopen_36, _ = make_router(routes_36)

        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 0)

        fake_which = lambda name: f"/usr/bin/{name}" if name in {"notify-send", "systemd-run", "systemctl"} else None

        # 1. First check dispatches transient unit and records state
        rc1 = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen_36,
            run_cmd=fake_run,
            which=fake_which,
            out=io.StringIO(),
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(len(recorded), 2)
        self.assertEqual(recorded[0], ["systemctl", "--user", "stop", "antigravity-notify.service"])
        self.assertEqual(recorded[1][:5], [
            "systemd-run",
            "--user",
            "--unit=antigravity-notify",
            "--collect",
            "--property=RuntimeMaxSec=300",
        ])
        self.assertIn("notify-wait", recorded[1])
        self.assertIn("--mode", recorded[1])
        self.assertEqual(recorded[1][recorded[1].index("--mode") + 1], "app")
        self.assertEqual(cli.load_state(self.paths)["last_notified"], {"app": "2.36.0"})

        # 2. Second check for same version skips notification
        recorded.clear()
        rc2 = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen_36,
            run_cmd=fake_run,
            which=fake_which,
            out=io.StringIO(),
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(recorded, [])

        # 3. Newer version re-notifies and updates state.json
        routes_37, _ = self._hub_routes("2.37.0")
        urlopen_37, _ = make_router(routes_37)
        rc3 = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen_37,
            run_cmd=fake_run,
            which=fake_which,
            out=io.StringIO(),
        )
        self.assertEqual(rc3, 0)
        self.assertEqual(len(recorded), 2)
        self.assertEqual(cli.load_state(self.paths)["last_notified"], {"app": "2.37.0"})

        # 4. Updating clears last_notified for that variant
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen_37,
                disk_usage=self.ok_disk,
                is_tty=False,
                out=io.StringIO(),
            )
        self.assertNotIn("app", cli.load_state(self.paths)["last_notified"])

    def test_combined_notification_fallback_missing_notify_send_and_corrupt_state(self) -> None:
        self._seed_installed("app", "2.35.0")
        self._seed_installed("ide", "2.8.0")
        hub_routes, _ = self._hub_routes("2.36.0")
        ide_routes, _ = self._ide_routes("2.9.0")
        urlopen, _ = make_router({**hub_routes, **ide_routes})

        # Corrupt state.json recovers cleanly
        self.paths.notify_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.notify_state_path.write_text("{corrupt-json", encoding="utf-8")

        # Combined update passes --mode all
        recorded: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            return _fake_completed(cmd, 0)

        fake_which_all = lambda name: f"/usr/bin/{name}" if name in {"notify-send", "systemd-run", "systemctl"} else None
        rc = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            run_cmd=fake_run,
            which=fake_which_all,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        systemd_cmd = recorded[-1]
        self.assertEqual(systemd_cmd[systemd_cmd.index("--mode") + 1], "all")
        self.assertEqual(
            cli.load_state(self.paths)["last_notified"],
            {"app": "2.36.0", "ide": "2.9.0"},
        )

        # Fallback when systemd-run is missing uses non-blocking notify-send without --action/--wait
        self.paths.notify_state_path.unlink()
        recorded.clear()
        fake_which_no_sr = lambda name: "/usr/bin/notify-send" if name == "notify-send" else None
        rc_fb = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            run_cmd=fake_run,
            which=fake_which_no_sr,
            out=io.StringIO(),
        )
        self.assertEqual(rc_fb, 0)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0][0], "notify-send")
        self.assertNotIn("-A", recorded[0])
        self.assertNotIn("--action", recorded[0])
        self.assertNotIn("--wait", recorded[0])
        self.assertNotIn("Click 'Update Now'", recorded[0][-1])
        self.assertIn("antigravity-update update", recorded[0][-1])

        # Fallback when systemd-run fails (non-zero) also falls back to notify-send
        self.paths.notify_state_path.unlink()
        recorded.clear()

        def failing_sr_run(cmd, **_kwargs):
            recorded.append(list(cmd))
            if cmd[0] == "systemd-run":
                return _fake_completed(cmd, 1, stderr="bus error")
            return _fake_completed(cmd, 0)

        rc_sr_fail = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            run_cmd=failing_sr_run,
            which=fake_which_all,
            out=io.StringIO(),
        )
        self.assertEqual(rc_sr_fail, 0)
        self.assertEqual(recorded[-1][0], "notify-send")
        self.assertNotIn("-A", recorded[-1])
        self.assertNotIn("Click 'Update Now'", recorded[-1][-1])
        self.assertIn("antigravity-update update", recorded[-1][-1])

        # Single-variant non-interactive fallback includes --mode <variant>
        recorded.clear()
        ok_single = cli.dispatch_update_notification(
            {"app": "2.36.0"},
            self.paths,
            run_cmd=fake_run,
            which=fake_which_no_sr,
        )
        self.assertTrue(ok_single)
        self.assertEqual(recorded[0][0], "notify-send")
        self.assertNotIn("Click 'Update Now'", recorded[0][-1])
        self.assertIn("antigravity-update update --mode app", recorded[0][-1])

        # Missing notify-send degrades gracefully and does NOT mark notified
        self.paths.notify_state_path.unlink()
        recorded.clear()
        rc_none = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            run_cmd=fake_run,
            which=lambda _name: None,
            out=io.StringIO(),
        )
        self.assertEqual(rc_none, 0)
        self.assertEqual(recorded, [])
        self.assertFalse(self.paths.notify_state_path.exists())


class TestNotifyWaitTerminalAndDesktopAction(BaseDay2TestCase):
    def test_notify_wait_click_dismiss_and_timeout(self) -> None:
        spawned: list[tuple[list[str], dict]] = []

        def fake_popen(cmd, **kwargs):
            spawned.append((list(cmd), kwargs))
            return mock.MagicMock()

        which_ptyxis = lambda name: "/usr/bin/ptyxis" if name == "ptyxis" else None

        # Click "update" spawns terminal launcher
        captured_kwargs: dict = {}

        def click_run(cmd, **kwargs):
            captured_kwargs.update(kwargs)
            return _fake_completed(cmd, 0, stdout="update\n")

        rc_click = cli.main(
            [
                "notify-wait",
                "--mode",
                "app",
                "--summary",
                "Update",
                "--body",
                "Body",
                "--icon",
                "antigravity",
                "--timeout",
                "120",
            ],
            paths=self.paths,
            run_cmd=click_run,
            which=which_ptyxis,
            popen=fake_popen,
        )
        self.assertEqual(rc_click, 0)
        self.assertEqual(captured_kwargs.get("timeout"), 120)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0][0][:2], ["/usr/bin/ptyxis", "--"])
        self.assertTrue(spawned[0][1].get("start_new_session"))

        # Dismiss (empty stdout) does not launch terminal
        spawned.clear()
        rc_dismiss = cli.cmd_notify_wait(
            "app",
            "Update",
            "Body",
            "antigravity",
            self.paths,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 0, stdout=""),
            which=which_ptyxis,
            popen=fake_popen,
        )
        self.assertEqual(rc_dismiss, 0)
        self.assertEqual(spawned, [])

        # TimeoutExpired exits 0 without launching terminal
        def timeout_run(cmd, **_kw):
            raise subprocess.TimeoutExpired(cmd, 300)

        rc_timeout = cli.cmd_notify_wait(
            "app",
            "Update",
            "Body",
            "antigravity",
            self.paths,
            run_cmd=timeout_run,
            which=which_ptyxis,
            popen=fake_popen,
        )
        self.assertEqual(rc_timeout, 0)
        self.assertEqual(spawned, [])

    def test_launch_update_in_terminal_uses_transient_unit_and_falls_back_to_popen(self) -> None:
        recorded_runs: list[list[str]] = []
        spawned: list[tuple[list[str], dict]] = []

        def fake_popen(cmd, **kwargs):
            spawned.append((list(cmd), kwargs))
            return mock.MagicMock()

        which_both = lambda name: f"/usr/bin/{name}" if name in {"systemd-run", "alacritty"} else None

        # Clicking "Update Now" launches terminal in its own transient systemd-run unit
        def click_and_launch_run(cmd, **_kwargs):
            recorded_runs.append(list(cmd))
            if cmd[0] == "notify-send":
                return _fake_completed(cmd, 0, stdout="update\n")
            return _fake_completed(cmd, 0)

        rc = cli.cmd_notify_wait(
            "app",
            "Update",
            "Body",
            "antigravity",
            self.paths,
            run_cmd=click_and_launch_run,
            which=which_both,
            popen=fake_popen,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(spawned, [])
        self.assertEqual(len(recorded_runs), 2)
        self.assertEqual(
            recorded_runs[1][:6],
            ["systemd-run", "--user", "--collect", "--", "/usr/bin/alacritty", "-e"],
        )

        # Fallback to popen when systemd-run fails with non-zero exit
        recorded_runs.clear()
        spawned.clear()
        rc_fail = cli.main(
            ["launch-update", "--mode", "ide"],
            paths=self.paths,
            run_cmd=lambda cmd, **_kw: _fake_completed(cmd, 1, stderr="bus error"),
            which=which_both,
            popen=fake_popen,
        )
        self.assertEqual(rc_fail, 0)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0][0][:2], ["/usr/bin/alacritty", "-e"])
        self.assertTrue(spawned[0][1].get("start_new_session"))

        # Fallback to popen when systemd-run raises OSError
        spawned.clear()

        def raise_oserror(_cmd, **_kw):
            raise OSError("exec failed")

        cli.launch_update_in_terminal(
            "app",
            self.paths,
            run_cmd=raise_oserror,
            which=which_both,
            popen=fake_popen,
        )
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0][0][:2], ["/usr/bin/alacritty", "-e"])
        self.assertTrue(spawned[0][1].get("start_new_session"))

    def test_terminal_fallback_order_and_missing_error(self) -> None:
        inner = ["bash", "-c", "echo hi"]

        cmd_xdg = cli.build_terminal_command(
            inner,
            which=lambda name: f"/usr/bin/{name}" if name in {"xdg-terminal-exec", "ptyxis"} else None,
        )
        self.assertEqual(cmd_xdg, ["/usr/bin/xdg-terminal-exec", *inner])

        cmd_ptyxis = cli.build_terminal_command(
            inner,
            which=lambda name: f"/usr/bin/{name}" if name in {"ptyxis", "konsole"} else None,
        )
        self.assertEqual(cmd_ptyxis, ["/usr/bin/ptyxis", "--", *inner])

        cmd_konsole = cli.build_terminal_command(
            inner,
            which=lambda name: f"/usr/bin/{name}" if name in {"konsole", "xterm"} else None,
        )
        self.assertEqual(cmd_konsole, ["/usr/bin/konsole", "-e", *inner])

        cmd_gnome = cli.build_terminal_command(
            inner,
            which=lambda name: f"/usr/bin/{name}" if name == "gnome-terminal" else None,
        )
        self.assertEqual(cmd_gnome, ["/usr/bin/gnome-terminal", "--", *inner])

        cmd_xterm = cli.build_terminal_command(
            inner,
            which=lambda name: f"/usr/bin/{name}" if name == "xterm" else None,
        )
        self.assertEqual(cmd_xterm, ["/usr/bin/xterm", "-e", *inner])

        with self.assertRaises(cli.UpdaterError):
            cli.build_terminal_command(inner, which=lambda _name: None)

    def test_desktop_entry_check_updates_action_without_terminal_true(self) -> None:
        for key in ("app", "ide"):
            content = cli.render_desktop_entry(
                cli.VARIANTS[key],
                self.paths.bin_link(key),
                cli_path=self.paths.cli_bin_path,
            )
            self.assertIn("Actions=new-empty-window;check-updates;", content)
            self.assertIn("[Desktop Action check-updates]", content)
            action_section = content.split("[Desktop Action check-updates]", 1)[1]
            self.assertIn("Name=Check for Updates", action_section)
            self.assertIn(
                f"Exec={self.paths.cli_bin_path} launch-update --mode {key}",
                action_section,
            )
            self.assertNotIn("Terminal=true", action_section)


class TestOptInAutoUpdate(BaseDay2TestCase):
    def test_config_defaults_and_toggle_atomic_write(self) -> None:
        out_show = io.StringIO()
        rc = cli.main(["config", "--show"], paths=self.paths, out=out_show)
        self.assertEqual(rc, 0)
        parsed = json.loads(out_show.getvalue())
        self.assertEqual(parsed, {"timer_enabled": True, "auto_update": False})
        self.assertFalse(self.paths.config_path.exists())

        out_on = io.StringIO()
        rc_on = cli.main(["config", "--auto-update", "on"], paths=self.paths, out=out_on)
        self.assertEqual(rc_on, 0)
        self.assertIn("Auto-update enabled.", out_on.getvalue())
        self.assertTrue(cli.load_config(self.paths)["auto_update"])
        self.assertEqual(stat.S_IMODE(self.paths.config_path.stat().st_mode), 0o600)

        out_off = io.StringIO()
        rc_off = cli.main(["config", "--auto-update", "off"], paths=self.paths, out=out_off)
        self.assertEqual(rc_off, 0)
        self.assertFalse(cli.load_config(self.paths)["auto_update"])

    def test_auto_update_swaps_atomically_when_not_running(self) -> None:
        self._seed_installed("app", "2.35.0")
        cli.save_config(self.paths, {"timer_enabled": True, "auto_update": True})
        routes, _ = self._hub_routes("2.36.0")
        urlopen, _ = make_router(routes)

        recorded_cmds: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            recorded_cmds.append(list(cmd))
            return _fake_completed(cmd, 0)

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.main(
                ["background-check"],
                paths=self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                run_cmd=fake_run,
                out=io.StringIO(),
            )
        self.assertEqual(rc, 0)
        ver, _ = cli.get_installed_version("app", self.paths)
        self.assertEqual(ver, "2.36.0")
        self.assertFalse(any(cmd[0] == "sudo" for cmd in recorded_cmds))

    def test_auto_update_defers_when_running_before_download(self) -> None:
        self._seed_installed("app", "2.35.0")
        self._seed_running_pid("app", pid=5555)
        cli.save_config(self.paths, {"timer_enabled": True, "auto_update": True})
        routes, dl_url = self._hub_routes("2.36.0")
        urlopen, seen = make_router(routes)

        rc = cli.main(
            ["background-check"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertNotIn(dl_url, seen)
        ver, _ = cli.get_installed_version("app", self.paths)
        self.assertEqual(ver, "2.35.0")

    def test_toctou_guard_defers_if_process_starts_before_swap_and_cleans_staging(self) -> None:
        self._seed_installed("app", "2.35.0")
        routes, _ = self._hub_routes("2.36.0")
        urlopen, _ = make_router(routes)

        real_extract_icon = cli.extract_icon

        def extract_and_launch(variant_key: str, bundle_dir: Path) -> bytes:
            data = real_extract_icon(variant_key, bundle_dir)
            self._seed_running_pid(variant_key, pid=7777)
            return data

        out = io.StringIO()
        with mock.patch.object(cli, "extract_icon", side_effect=extract_and_launch):
            rc = cli.install_or_update_variant(
                "app",
                self.paths,
                defer_if_running=True,
                assume_yes=False,
                is_tty=False,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                out=out,
            )

        self.assertEqual(rc, 0)
        self.assertIn("deferring update", out.getvalue())
        ver, _ = cli.get_installed_version("app", self.paths)
        self.assertEqual(ver, "2.35.0")
        self.assertEqual(os.readlink(self.paths.current_link("app")), str(Path("versions") / "2.35.0"))
        staging_entries = list(self.paths.staging_dir("app").iterdir())
        self.assertEqual(staging_entries, [])


if __name__ == "__main__":
    unittest.main()
