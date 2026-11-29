"""Unit tests for the core antigravity-update CLI."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import struct
import tarfile
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "antigravity-update"

_loader = importlib.machinery.SourceFileLoader("antigravity_update", str(SCRIPT_PATH))
_spec = importlib.util.spec_from_loader("antigravity_update", _loader)
assert _spec is not None
cli = importlib.util.module_from_spec(_spec)
_loader.exec_module(cli)

FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDRfake-png-payload"
DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])


class FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(body)
        self.headers = {} if headers is None else dict(headers)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._buf.close()


def build_asar(files_tree: dict, payloads: bytes) -> bytes:
    """Build a Chromium Pickle ASAR binary matching Electron's layout."""
    json_bytes = json.dumps({"files": files_tree}).encode("utf-8")
    pad = (4 - (len(json_bytes) % 4)) % 4
    padded_json = json_bytes + (b"\x00" * pad)
    header_payload_size = 4 + len(padded_json)
    header_size = 4 + header_payload_size
    prefix = struct.pack("<IIII", 4, header_size, header_payload_size, len(json_bytes))
    return prefix + padded_json + payloads


def build_hub_tarball(
    *,
    binary_name: str = "antigravity",
    icon_bytes: bytes = FAKE_PNG,
    nested_icon: bool = False,
) -> bytes:
    if nested_icon:
        tree = {
            "assets": {
                "files": {
                    "icon.png": {"size": len(icon_bytes), "offset": "0"},
                }
            }
        }
    else:
        tree = {"icon.png": {"size": len(icon_bytes), "offset": "0"}}
    asar_bytes = build_asar(tree, icon_bytes)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        bin_data = b"#!/bin/sh\necho hub\n"
        info = tarfile.TarInfo(f"Antigravity/{binary_name}")
        info.size = len(bin_data)
        info.mode = 0o644
        tf.addfile(info, io.BytesIO(bin_data))

        asar_info = tarfile.TarInfo("Antigravity/resources/app.asar")
        asar_info.size = len(asar_bytes)
        asar_info.mode = 0o644
        tf.addfile(asar_info, io.BytesIO(asar_bytes))
    return buf.getvalue()


def build_ide_tarball(
    *,
    binary_name: str = "antigravity-ide",
    icon_bytes: bytes = FAKE_PNG,
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        bin_data = b"#!/bin/sh\necho ide\n"
        info = tarfile.TarInfo(f"Antigravity IDE/{binary_name}")
        info.size = len(bin_data)
        info.mode = 0o644
        tf.addfile(info, io.BytesIO(bin_data))

        icon_info = tarfile.TarInfo("Antigravity IDE/resources/app/resources/linux/code.png")
        icon_info.size = len(icon_bytes)
        icon_info.mode = 0o644
        tf.addfile(icon_info, io.BytesIO(icon_bytes))
    return buf.getvalue()


def make_router(routes: dict[str, tuple[bytes, dict[str, str] | None]]):
    seen_urls: list[str] = []

    def fake_urlopen(req, timeout=30, context=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        if url not in routes:
            raise AssertionError(f"Unexpected URL requested: {url}")
        body, headers = routes[url]
        return FakeResponse(body, headers)

    return fake_urlopen, seen_urls


class BaseUpdaterTestCase(unittest.TestCase):
    isolate_rpm = True

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.proc_root = self.root / "proc"
        self.proc_root.mkdir()
        self.sys_apps = self.root / "sys_apps"
        self.sys_apps.mkdir()
        self.opt_dir = self.root / "opt"
        self.opt_dir.mkdir()
        self.sys_bin = self.root / "sys_bin"
        self.sys_bin.mkdir()
        self.sys_pixmaps = self.root / "sys_pixmaps"
        self.sys_pixmaps.mkdir()
        self.ostree_booted = self.root / "ostree-booted"
        self.nm_online = self.root / "nm-online"
        self.paths = cli.Paths(
            home=self.home,
            xdg_data_home=self.home / ".local" / "share",
            xdg_state_home=self.home / ".local" / "state",
            xdg_config_home=self.home / ".config",
            proc_root=self.proc_root,
            system_applications_dir=self.sys_apps,
            opt_dir=self.opt_dir,
            system_bin_dir=self.sys_bin,
            system_pixmaps_dir=self.sys_pixmaps,
            ostree_booted_path=self.ostree_booted,
            nm_online_path=self.nm_online,
        )
        self.ok_disk = lambda _p: DiskUsage(10**10, 10**9, 2 * 10**9)
        if self.isolate_rpm:
            rpm_patch = mock.patch.object(cli, "detect_installed_rpm", return_value=None)
            rpm_patch.start()
            self.addCleanup(rpm_patch.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class TestUpstreamResolution(BaseUpdaterTestCase):
    def test_hub_dict_and_list_payloads_x86_64_and_aarch64(self) -> None:
        dict_body = json.dumps({"version": "2.36.0", "execution_id": "123456"}).encode()
        urlopen_x64, _ = make_router({cli.HUB_RELEASES_URL: (dict_body, None)})
        rel_x64 = cli.resolve_upstream("app", machine="x86_64", urlopen=urlopen_x64)
        self.assertEqual(rel_x64.version, "2.36.0")
        self.assertEqual(
            rel_x64.url,
            f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-123456/linux-x64/Antigravity.tar.gz",
        )

        list_body = json.dumps(
            [
                {"version": "2.35.0", "execution_id": "111"},
                {"version": "2.37.1", "execution_id": "987654"},
            ]
        ).encode()
        urlopen_arm, _ = make_router({cli.HUB_RELEASES_URL: (list_body, None)})
        rel_arm = cli.resolve_upstream("app", machine="aarch64", urlopen=urlopen_arm)
        self.assertEqual(rel_arm.version, "2.37.1")
        self.assertEqual(
            rel_arm.url,
            f"{cli.HUB_DOWNLOAD_BASE}/2.37.1-987654/linux-arm/Antigravity.tar.gz",
        )

    def test_ide_arm64_preserves_linux_arm_and_percent_encodes_space(self) -> None:
        sha = "a" * 64
        ide_releases = json.dumps({"version": "2.9.0", "execution_id": "555"}).encode()
        ide_update = json.dumps(
            {
                "sha256hash": sha,
                "url": "https://storage.googleapis.com/antigravity-public/ide/2.9.0/linux-arm/Antigravity IDE.tar.gz",
            }
        ).encode()
        api_url = cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-arm64")
        urlopen, _ = make_router(
            {
                cli.IDE_RELEASES_URL: (ide_releases, None),
                api_url: (ide_update, None),
            }
        )
        rel = cli.resolve_upstream("ide", machine="aarch64", urlopen=urlopen)
        self.assertEqual(rel.version, "2.9.0")
        self.assertEqual(rel.sha256, sha)
        self.assertIn("/linux-arm/Antigravity%20IDE.tar.gz", rel.url)

    def test_invalid_payloads_and_unsupported_arch_fail_cleanly(self) -> None:
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_upstream("app", machine="riscv64")

        bad_ver = json.dumps({"version": "2.36", "execution_id": "123"}).encode()
        urlopen, _ = make_router({cli.HUB_RELEASES_URL: (bad_ver, None)})
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_upstream("app", machine="x86_64", urlopen=urlopen)

        bad_exec = json.dumps({"version": "2.36.0", "execution_id": "abc"}).encode()
        urlopen, _ = make_router({cli.HUB_RELEASES_URL: (bad_exec, None)})
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_upstream("app", machine="x86_64", urlopen=urlopen)

        urlopen, _ = make_router({cli.HUB_RELEASES_URL: (b"{not-json", None)})
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_upstream("app", machine="x86_64", urlopen=urlopen)

        ide_rel = json.dumps({"version": "2.9.0", "execution_id": "1"}).encode()
        ide_missing_sha = json.dumps(
            {"url": "https://example.com/Antigravity IDE.tar.gz"}
        ).encode()
        urlopen, _ = make_router(
            {
                cli.IDE_RELEASES_URL: (ide_rel, None),
                cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-x64"): (ide_missing_sha, None),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_upstream("ide", machine="x86_64", urlopen=urlopen)

    def test_up_to_date_skips_download_unless_force(self) -> None:
        ver_dir = self.paths.versions_dir("app") / "2.36.0"
        ver_dir.mkdir(parents=True)
        (ver_dir / "version.txt").write_text("2.36.0\n", encoding="utf-8")
        cli.atomic_symlink(Path("versions") / "2.36.0", self.paths.current_link("app"))

        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "99"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-99/linux-x64/Antigravity.tar.gz"
        urlopen, seen = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )

        out = io.StringIO()
        rc = cli.install_or_update_variant(
            "app",
            self.paths,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            out=out,
            is_tty=False,
        )
        self.assertEqual(rc, 0)
        self.assertNotIn(dl_url, seen)

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc_force = cli.install_or_update_variant(
                "app",
                self.paths,
                force=True,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                out=out,
                is_tty=False,
            )
        self.assertEqual(rc_force, 0)
        self.assertIn(dl_url, seen)


class TestDownloadIntegrityAndStaging(BaseUpdaterTestCase):
    def test_hub_missing_content_length_truncated_and_corrupt_gzip(self) -> None:
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "10"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-10/linux-x64/Antigravity.tar.gz"

        # Missing Content-Length
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (b"payload", {}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen, disk_usage=self.ok_disk
            )
        self.assertEqual(list(self.paths.staging_dir("app").iterdir()), [])

        # Truncated stream
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (b"short", {"Content-Length": "999"}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen, disk_usage=self.ok_disk
            )
        self.assertEqual(list(self.paths.staging_dir("app").iterdir()), [])

        # Corrupt gzip
        corrupt = b"not-a-valid-gzip-stream"
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (corrupt, {"Content-Length": str(len(corrupt))}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen, disk_usage=self.ok_disk
            )
        self.assertEqual(list(self.paths.staging_dir("app").iterdir()), [])

    def test_extract_tarball_missing_tar_raises_updater_error(self) -> None:
        archive = self.root / "dummy.tar.gz"
        archive.write_bytes(b"")
        with mock.patch.object(cli.subprocess, "run", side_effect=FileNotFoundError("tar")):
            with self.assertRaises(cli.UpdaterError) as ctx:
                cli.extract_tarball(archive, self.root / "extract")
        self.assertIn("tar", str(ctx.exception))

    def test_ide_sha256_valid_and_mismatch_preserves_current(self) -> None:
        # Pre-existing v1 install
        v1 = self.paths.versions_dir("ide") / "2.8.0"
        v1.mkdir(parents=True)
        (v1 / "version.txt").write_text("2.8.0\n", encoding="utf-8")
        cli.atomic_symlink(Path("versions") / "2.8.0", self.paths.current_link("ide"))

        tarball = build_ide_tarball()
        good_sha = hashlib.sha256(tarball).hexdigest()
        bad_sha = "0" * 64
        dl_url = "https://storage.googleapis.com/antigravity-public/ide/2.9.0/linux-x64/Antigravity%20IDE.tar.gz"
        ide_rel = json.dumps({"version": "2.9.0", "execution_id": "2"}).encode()
        api_url = cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-x64")

        # Mismatch must fail and preserve current -> 2.8.0
        bad_update = json.dumps({"sha256hash": bad_sha, "url": dl_url}).encode()
        urlopen_bad, _ = make_router(
            {
                cli.IDE_RELEASES_URL: (ide_rel, None),
                api_url: (bad_update, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "ide", self.paths, machine="x86_64", urlopen=urlopen_bad, disk_usage=self.ok_disk
            )
        self.assertEqual(self.paths.current_link("ide").resolve(), v1.resolve())
        self.assertEqual(list(self.paths.staging_dir("ide").iterdir()), [])

        # Valid SHA-256 succeeds
        good_update = json.dumps({"sha256hash": good_sha, "url": dl_url}).encode()
        urlopen_good, _ = make_router(
            {
                cli.IDE_RELEASES_URL: (ide_rel, None),
                api_url: (good_update, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            rc = cli.install_or_update_variant(
                "ide", self.paths, machine="x86_64", urlopen=urlopen_good, disk_usage=self.ok_disk
            )
        self.assertEqual(rc, 0)
        self.assertEqual(
            self.paths.current_link("ide").resolve(),
            (self.paths.versions_dir("ide") / "2.9.0").resolve(),
        )
        self.assertEqual(list(self.paths.staging_dir("ide").iterdir()), [])

    def test_non_https_rejected_and_low_disk_space_aborts_before_download(self) -> None:
        with self.assertRaises(cli.UpdaterError):
            cli.resolve_custom_url("app", "http://example.com/Antigravity.tar.gz")

        rel_json = json.dumps({"version": "2.36.0", "execution_id": "1"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-1/linux-x64/Antigravity.tar.gz"
        urlopen, seen = make_router({cli.HUB_RELEASES_URL: (rel_json, None)})
        low_disk = lambda _p: DiskUsage(10**9, 9 * 10**8, 100 * 1024 * 1024)
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen, disk_usage=low_disk
            )
        self.assertNotIn(dl_url, seen)

    def test_staging_uses_variant_staging_dir_not_tmp(self) -> None:
        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "5"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-5/linux-x64/Antigravity.tar.gz"
        urlopen, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )
        observed_dirs: list[Path] = []
        orig_extract = cli.extract_tarball

        def spy_extract(archive_path: Path, extract_dir: Path) -> Path:
            observed_dirs.append(archive_path.parent)
            return orig_extract(archive_path, extract_dir)

        with mock.patch.object(cli, "extract_tarball", side_effect=spy_extract), mock.patch.object(
            cli, "_refresh_desktop_caches"
        ):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen, disk_usage=self.ok_disk
            )
        self.assertEqual(len(observed_dirs), 1)
        self.assertEqual(observed_dirs[0].parent, self.paths.staging_dir("app"))
        self.assertEqual(list(self.paths.staging_dir("app").iterdir()), [])


class TestAtomicSwapAndLock(BaseUpdaterTestCase):
    def test_fresh_install_upgrade_prune_and_failure_rollback(self) -> None:
        tar1 = build_hub_tarball()
        rel1 = json.dumps({"version": "2.35.0", "execution_id": "1"}).encode()
        url1 = f"{cli.HUB_DOWNLOAD_BASE}/2.35.0-1/linux-x64/Antigravity.tar.gz"
        urlopen1, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel1, None),
                url1: (tar1, {"Content-Length": str(len(tar1))}),
            }
        )
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen1, disk_usage=self.ok_disk
            )

        v1_dir = self.paths.versions_dir("app") / "2.35.0"
        self.assertTrue(v1_dir.is_dir())
        self.assertEqual(self.paths.current_link("app").resolve(), v1_dir.resolve())
        self.assertEqual(
            self.paths.bin_link("app").resolve(), (v1_dir / "antigravity").resolve()
        )
        self.assertTrue(os.access(v1_dir / "antigravity", os.X_OK))

        # Mid-way failure preserves v1
        rel_bad = json.dumps({"version": "2.36.0", "execution_id": "2"}).encode()
        url_bad = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-2/linux-x64/Antigravity.tar.gz"
        urlopen_bad, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_bad, None),
                url_bad: (b"corrupt", {"Content-Length": "7"}),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen_bad, disk_usage=self.ok_disk
            )
        self.assertEqual(self.paths.current_link("app").resolve(), v1_dir.resolve())

        # Successful upgrade swaps to v2 and prunes v1
        tar2 = build_hub_tarball()
        urlopen2, _ = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_bad, None),
                url_bad: (tar2, {"Content-Length": str(len(tar2))}),
            }
        )
        with mock.patch.object(cli, "_refresh_desktop_caches"):
            cli.install_or_update_variant(
                "app", self.paths, machine="x86_64", urlopen=urlopen2, disk_usage=self.ok_disk
            )
        v2_dir = self.paths.versions_dir("app") / "2.36.0"
        self.assertEqual(self.paths.current_link("app").resolve(), v2_dir.resolve())
        self.assertFalse(v1_dir.exists())

    def test_file_lock_blocks_concurrent_holder_and_succeeds_after_release(self) -> None:
        with cli.FileLock(self.paths.lock_path):
            with self.assertRaises(cli.LockError):
                with cli.FileLock(self.paths.lock_path):
                    pass
        with cli.FileLock(self.paths.lock_path):
            pass


class TestRunningProcessDetection(BaseUpdaterTestCase):
    def _add_fake_proc(self, pid: int, target: str) -> None:
        pdir = self.proc_root / str(pid)
        pdir.mkdir(parents=True)
        os.symlink(target, pdir / "exe")

    def test_detects_active_and_deleted_and_ignores_unrelated_or_vanished(self) -> None:
        active_exe = self.paths.variant_root("app") / "versions" / "2.35.0" / "antigravity"
        self._add_fake_proc(101, str(active_exe))
        self._add_fake_proc(202, f"{active_exe} (deleted)")
        self._add_fake_proc(303, "/usr/bin/bash")
        (self.proc_root / "404").mkdir()  # vanished exe symlink
        (self.proc_root / "not-a-pid").mkdir()

        pids = cli.find_running_pids("app", self.paths)
        self.assertEqual(pids, [101, 202])

    def test_defer_non_interactive_and_interactive_decline_or_accept(self) -> None:
        active_exe = self.paths.variant_root("app") / "versions" / "2.35.0" / "antigravity"
        self._add_fake_proc(505, str(active_exe))

        tarball = build_hub_tarball()
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "1"}).encode()
        dl_url = f"{cli.HUB_DOWNLOAD_BASE}/2.36.0-1/linux-x64/Antigravity.tar.gz"
        urlopen, seen = make_router(
            {
                cli.HUB_RELEASES_URL: (rel_json, None),
                dl_url: (tarball, {"Content-Length": str(len(tarball))}),
            }
        )

        # Non-interactive defers without swapping
        rc = cli.install_or_update_variant(
            "app",
            self.paths,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            is_tty=False,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertNotIn(dl_url, seen)

        # Explicit --defer-if-running defers even on TTY
        rc_defer = cli.install_or_update_variant(
            "app",
            self.paths,
            defer_if_running=True,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            is_tty=True,
            out=io.StringIO(),
        )
        self.assertEqual(rc_defer, 0)
        self.assertNotIn(dl_url, seen)

        # Interactive decline aborts cleanly
        rc_no = cli.install_or_update_variant(
            "app",
            self.paths,
            machine="x86_64",
            urlopen=urlopen,
            disk_usage=self.ok_disk,
            is_tty=True,
            input_fn=lambda _p: "n",
            out=io.StringIO(),
        )
        self.assertEqual(rc_no, 0)
        self.assertNotIn(dl_url, seen)

        # Interactive accept proceeds without killing
        with mock.patch.object(cli, "_refresh_desktop_caches"), mock.patch.object(
            os, "kill"
        ) as mock_kill:
            rc_yes = cli.install_or_update_variant(
                "app",
                self.paths,
                machine="x86_64",
                urlopen=urlopen,
                disk_usage=self.ok_disk,
                is_tty=True,
                input_fn=lambda _p: "y",
                out=io.StringIO(),
            )
        self.assertEqual(rc_yes, 0)
        self.assertIn(dl_url, seen)
        mock_kill.assert_not_called()


class TestIconExtraction(BaseUpdaterTestCase):
    def test_asar_root_and_nested_icon_extraction(self) -> None:
        for nested in (False, True):
            bundle = self.root / f"hub_{nested}"
            asar_path = bundle / "resources" / "app.asar"
            asar_path.parent.mkdir(parents=True)
            if nested:
                tree = {"icons": {"files": {"icon.png": {"size": len(FAKE_PNG), "offset": "0"}}}}
            else:
                tree = {"icon.png": {"size": len(FAKE_PNG), "offset": "0"}}
            asar_path.write_bytes(build_asar(tree, FAKE_PNG))
            extracted = cli.extract_icon("app", bundle)
            self.assertEqual(extracted, FAKE_PNG)

    def test_ide_icon_extraction(self) -> None:
        bundle = self.root / "ide_bundle"
        code_png = bundle / "resources" / "app" / "resources" / "linux" / "code.png"
        code_png.parent.mkdir(parents=True)
        code_png.write_bytes(FAKE_PNG)
        self.assertEqual(cli.extract_icon("ide", bundle), FAKE_PNG)

    def test_corrupt_asar_missing_icon_and_non_png_fail(self) -> None:
        bad_asar = self.root / "bad.asar"
        bad_asar.write_bytes(b"short")
        with self.assertRaises(cli.UpdaterError):
            cli.extract_hub_icon_from_asar(bad_asar)

        missing_asar = self.root / "missing_icon.asar"
        missing_asar.write_bytes(build_asar({"other.txt": {"size": 3, "offset": "0"}}, b"abc"))
        with self.assertRaises(cli.UpdaterError):
            cli.extract_hub_icon_from_asar(missing_asar)

        non_png_asar = self.root / "non_png.asar"
        non_png_asar.write_bytes(
            build_asar({"icon.png": {"size": 8, "offset": "0"}}, b"NOTAPNG!")
        )
        with self.assertRaises(cli.UpdaterError):
            cli.extract_hub_icon_from_asar(non_png_asar)


class TestDesktopIntegration(BaseUpdaterTestCase):
    def test_desktop_entry_content_and_v1_coexistence(self) -> None:
        # User legacy v1.x desktop + stale -2.desktop
        self.paths.applications_dir.mkdir(parents=True)
        user_legacy = self.paths.desktop_path("app")
        user_legacy.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/bin\n", encoding="utf-8")
        stale = self.paths.applications_dir / "antigravity-2.desktop"
        stale.write_text("stale", encoding="utf-8")

        # System legacy v1.x desktop for IDE
        sys_ide = self.sys_apps / "antigravity-ide.desktop"
        sys_ide.write_text("[Desktop Entry]\nExec=/usr/share/antigravity/ide\n", encoding="utf-8")

        with mock.patch.object(cli, "_refresh_desktop_caches"):
            repo_app = cli.write_desktop_integration("app", self.paths)
            repo_ide = cli.write_desktop_integration("ide", self.paths)

        self.assertTrue(repo_app)
        self.assertTrue(repo_ide)
        self.assertFalse(stale.exists())
        self.assertTrue((self.paths.applications_dir / "antigravity-legacy.desktop").is_file())
        self.assertTrue((self.paths.applications_dir / "antigravity-ide-legacy.desktop").is_file())

        app_desktop = self.paths.desktop_path("app").read_text(encoding="utf-8")
        self.assertIn("StartupWMClass=Antigravity", app_desktop)
        self.assertIn("Icon=antigravity", app_desktop)
        self.assertIn(cli.WAYLAND_FLAGS, app_desktop)
        self.assertIn("Actions=new-empty-window;", app_desktop)

        ide_desktop = self.paths.desktop_path("ide").read_text(encoding="utf-8")
        self.assertIn("StartupWMClass=antigravity-ide", ide_desktop)
        self.assertIn("Icon=antigravity-ide", ide_desktop)


class TestSelfUpdate(BaseUpdaterTestCase):
    def test_self_update_success_and_atomic_chmod(self) -> None:
        target = self.root / "antigravity-update"
        target.write_text("#!/usr/bin/env python3\nVERSION = '0.1.0'\n", encoding="utf-8")
        new_script = b"#!/usr/bin/env python3\nVERSION = '0.2.0'\nprint('ok')\n"
        new_sha = hashlib.sha256(new_script).hexdigest()

        api_url = "https://api.github.com/repos/test/repo/releases/latest"
        sums_url = "https://github.com/test/repo/releases/download/v0.2.0/SHA256SUMS"
        bin_url = "https://github.com/test/repo/releases/download/v0.2.0/antigravity-update"
        release_json = json.dumps(
            {
                "tag_name": "v0.2.0",
                "assets": [
                    {"name": "SHA256SUMS", "browser_download_url": sums_url},
                    {"name": "antigravity-update", "browser_download_url": bin_url},
                ],
            }
        ).encode()
        sums_body = f"{new_sha}  antigravity-update\n".encode()
        urlopen, _ = make_router(
            {
                api_url: (release_json, None),
                sums_url: (sums_body, None),
                bin_url: (new_script, {"Content-Length": str(len(new_script))}),
            }
        )

        rc = cli.self_update(
            target_script=target,
            env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
            urlopen=urlopen,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(target.read_bytes(), new_script)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)

    def test_self_update_rejects_bad_sha_missing_entry_and_syntax_error(self) -> None:
        target = self.root / "antigravity-update"
        original = b"#!/usr/bin/env python3\nVERSION = '0.1.0'\n"
        target.write_bytes(original)

        api_url = "https://api.github.com/repos/test/repo/releases/latest"
        sums_url = "https://github.com/test/repo/releases/download/v0.2.0/SHA256SUMS"
        bin_url = "https://github.com/test/repo/releases/download/v0.2.0/antigravity-update"
        release_json = json.dumps(
            {
                "tag_name": "v0.2.0",
                "assets": [
                    {"name": "SHA256SUMS", "browser_download_url": sums_url},
                    {"name": "antigravity-update", "browser_download_url": bin_url},
                ],
            }
        ).encode()

        # 1. Mismatched SHA-256
        urlopen, _ = make_router(
            {
                api_url: (release_json, None),
                sums_url: (f"{'f' * 64}  antigravity-update\n".encode(), None),
                bin_url: (b"print('hi')\n", None),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.self_update(
                target_script=target,
                env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
                urlopen=urlopen,
            )
        self.assertEqual(target.read_bytes(), original)

        # 2. Missing entry in SHA256SUMS
        urlopen, _ = make_router(
            {
                api_url: (release_json, None),
                sums_url: (f"{'a' * 64}  other-file\n".encode(), None),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.self_update(
                target_script=target,
                env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
                urlopen=urlopen,
            )

        # 3. Non-UTF-8 SHA256SUMS
        urlopen, _ = make_router(
            {
                api_url: (release_json, None),
                sums_url: (b"\xff\xfe invalid utf-8", None),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.self_update(
                target_script=target,
                env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
                urlopen=urlopen,
            )
        self.assertEqual(target.read_bytes(), original)

        # 4. Python SyntaxError
        bad_py = b"def broken(:\n"
        bad_sha = hashlib.sha256(bad_py).hexdigest()
        urlopen, _ = make_router(
            {
                api_url: (release_json, None),
                sums_url: (f"{bad_sha}  antigravity-update\n".encode(), None),
                bin_url: (bad_py, None),
            }
        )
        with self.assertRaises(cli.UpdaterError):
            cli.self_update(
                target_script=target,
                env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
                urlopen=urlopen,
            )
        self.assertEqual(target.read_bytes(), original)
        leftover_tmps = [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftover_tmps, [])

    def test_self_update_already_latest_and_dry_run(self) -> None:
        target = self.root / "antigravity-update"
        original = b"original\n"
        target.write_bytes(original)
        api_url = "https://api.github.com/repos/test/repo/releases/latest"

        same_json = json.dumps({"tag_name": f"v{cli.VERSION}", "assets": []}).encode()
        urlopen, _ = make_router({api_url: (same_json, None)})
        rc = cli.self_update(
            target_script=target,
            env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
            urlopen=urlopen,
            out=io.StringIO(),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(target.read_bytes(), original)

        newer_json = json.dumps({"tag_name": "v9.9.9", "assets": []}).encode()
        urlopen_new, _ = make_router({api_url: (newer_json, None)})
        out = io.StringIO()
        rc_dry = cli.self_update(
            target_script=target,
            dry_run=True,
            env={"ANTIGRAVITY_RELEASE_API_URL": api_url},
            urlopen=urlopen_new,
            out=out,
        )
        self.assertEqual(rc_dry, 0)
        self.assertIn("[dry-run]", out.getvalue())
        self.assertEqual(target.read_bytes(), original)


class TestCLIErgonomics(BaseUpdaterTestCase):
    def test_agent_alias_user_flag_dry_run_and_non_tty_error(self) -> None:
        # Non-TTY install without --mode exits non-zero
        err = io.StringIO()
        rc_err = cli.main(["install"], paths=self.paths, is_tty=False, err=err)
        self.assertEqual(rc_err, 1)
        self.assertIn("--mode is required", err.getvalue())

        # --mode agent + --user + --dry-run writes no files
        rel_json = json.dumps({"version": "2.36.0", "execution_id": "1"}).encode()
        urlopen, _ = make_router({cli.HUB_RELEASES_URL: (rel_json, None)})
        out = io.StringIO()
        rc = cli.main(
            ["install", "--mode", "agent", "--user", "--dry-run"],
            paths=self.paths,
            machine="x86_64",
            urlopen=urlopen,
            is_tty=False,
            out=out,
        )
        self.assertEqual(rc, 0)
        self.assertIn("[dry-run]", out.getvalue())
        self.assertFalse(self.paths.variant_root("app").exists())
        self.assertFalse(self.paths.lock_path.exists())


if __name__ == "__main__":
    unittest.main()
