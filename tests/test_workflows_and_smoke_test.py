"""Offline unit tests for release/smoke-test workflows and upstream-smoke-test.py."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

from test_core_updater import build_hub_tarball, build_ide_tarball, cli

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
RELEASE_WORKFLOW = WORKFLOWS_DIR / "release.yml"
SMOKE_WORKFLOW = WORKFLOWS_DIR / "upstream-smoke-test.yml"
CHECK_UPDATES_WORKFLOW = WORKFLOWS_DIR / "check-updates.yml"
SMOKE_SCRIPT = REPO_ROOT / ".github" / "scripts" / "upstream-smoke-test.py"
CLI_SCRIPT = REPO_ROOT / "antigravity-update"
INSTALL_SH = REPO_ROOT / "install.sh"

_smoke_loader = importlib.machinery.SourceFileLoader("upstream_smoke_test", str(SMOKE_SCRIPT))
_smoke_spec = importlib.util.spec_from_loader("upstream_smoke_test", _smoke_loader)
assert _smoke_spec is not None
smoke_test = importlib.util.module_from_spec(_smoke_spec)
sys.modules["upstream_smoke_test"] = smoke_test
_smoke_loader.exec_module(smoke_test)


class FakeHTTPResponse:
    def __init__(
        self,
        body: bytes = b"",
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._buf = io.BytesIO(body)
        self.status = status
        self.headers = {} if headers is None else dict(headers)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._buf.close()


def _load_workflow(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data, dict), f"{path} did not parse to a YAML mapping"
    return data


def _workflow_triggers(workflow: dict) -> dict:
    # PyYAML 1.1 parses bare `on:` as boolean True.
    triggers = workflow.get("on")
    if triggers is None:
        triggers = workflow.get(True)
    assert isinstance(triggers, dict)
    return triggers


@unittest.skipIf(yaml is None, "PyYAML not installed")
class TestWorkflowDefinitions(unittest.TestCase):
    def test_release_workflow_structure_and_permissions(self) -> None:
        wf = _load_workflow(RELEASE_WORKFLOW)
        triggers = _workflow_triggers(wf)

        self.assertEqual(triggers["push"]["tags"], ["v*.*.*"])
        self.assertEqual(wf["permissions"], {"contents": "write"})
        self.assertEqual(wf["concurrency"]["group"], "release-${{ github.ref }}")
        self.assertFalse(wf["concurrency"]["cancel-in-progress"])

        job = wf["jobs"]["release"]
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        self.assertEqual(job["timeout-minutes"], 10)

        steps = job["steps"]
        self.assertEqual(steps[0]["uses"], "actions/checkout@v7")

        run_scripts = "\n".join(step.get("run", "") for step in steps)
        self.assertIn("^v[0-9]+\\.[0-9]+\\.[0-9]+$", run_scripts)
        self.assertIn("VERSION", run_scripts)
        self.assertIn("python3 -m py_compile", run_scripts)
        self.assertIn(".github/scripts/upstream-smoke-test.py", run_scripts)
        self.assertIn("bash -n install.sh uninstall.sh build.sh build-ide.sh", run_scripts)
        self.assertIn("python3 -m unittest discover -s tests -v", run_scripts)
        self.assertIn("sha256sum antigravity-update > SHA256SUMS", run_scripts)
        self.assertIn("sha256sum -c --strict SHA256SUMS", run_scripts)
        self.assertIn("gh release create", run_scripts)
        self.assertIn("dist/antigravity-update", run_scripts)
        self.assertIn("dist/SHA256SUMS", run_scripts)
        self.assertIn("--verify-tag", run_scripts)

        publish_step = steps[-1]
        self.assertEqual(publish_step["env"]["GH_TOKEN"], "${{ secrets.GITHUB_TOKEN }}")

    def test_upstream_smoke_test_workflow_structure_and_permissions(self) -> None:
        wf = _load_workflow(SMOKE_WORKFLOW)
        triggers = _workflow_triggers(wf)

        self.assertEqual(triggers["schedule"], [{"cron": "0 6 * * *"}])
        dispatch_inputs = triggers["workflow_dispatch"]["inputs"]
        self.assertEqual(dispatch_inputs["resolve_only"]["type"], "boolean")
        self.assertFalse(dispatch_inputs["resolve_only"]["default"])

        self.assertEqual(wf["permissions"], {"contents": "read"})
        self.assertEqual(wf["concurrency"]["group"], "upstream-smoke-test")
        self.assertTrue(wf["concurrency"]["cancel-in-progress"])

        job = wf["jobs"]["smoke-test"]
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        self.assertEqual(job["timeout-minutes"], 15)
        self.assertEqual(job["steps"][0]["uses"], "actions/checkout@v7")

        smoke_step = job["steps"][1]
        self.assertEqual(smoke_step["env"]["RESOLVE_ONLY"], "${{ inputs.resolve_only }}")
        self.assertIn("python3 .github/scripts/upstream-smoke-test.py", smoke_step["run"])
        self.assertIn("--resolve-only", smoke_step["run"])

    def test_check_updates_workflow_preserved(self) -> None:
        wf = _load_workflow(CHECK_UPDATES_WORKFLOW)
        triggers = _workflow_triggers(wf)

        self.assertEqual(triggers["schedule"], [{"cron": "0 0 * * *"}])
        self.assertIn("workflow_dispatch", triggers)
        self.assertIn("check-and-update", wf["jobs"])

    def test_smoke_script_is_executable(self) -> None:
        mode = SMOKE_SCRIPT.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, f"{SMOKE_SCRIPT} must be executable")


class TestReleaseChecksumRoundTrip(unittest.TestCase):
    def test_sha256sums_matches_cli_and_install_sh(self) -> None:
        expected_digest = hashlib.sha256(CLI_SCRIPT.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            dist.mkdir()
            staged_cli = dist / "antigravity-update"
            shutil.copy2(CLI_SCRIPT, staged_cli)
            os.chmod(staged_cli, 0o755)

            gen = subprocess.run(
                ["sha256sum", "antigravity-update"],
                cwd=dist,
                capture_output=True,
                text=True,
                check=True,
            )
            checksums_file = dist / "SHA256SUMS"
            checksums_file.write_text(gen.stdout, encoding="utf-8")

            strict_check = subprocess.run(
                ["sha256sum", "-c", "--strict", "SHA256SUMS"],
                cwd=dist,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(strict_check.returncode, 0, strict_check.stderr)

            parsed = cli.parse_sha256sums(gen.stdout, "antigravity-update")
            self.assertEqual(parsed, expected_digest)

            # Verify install.sh's exact grep pattern and sha256sum check pipeline.
            install_text = INSTALL_SH.read_text(encoding="utf-8")
            pattern = r"^[0-9a-fA-F]{64}[[:space:]]+\*?antigravity-update$"
            self.assertIn(pattern, install_text)

            shell_verify = subprocess.run(
                [
                    "bash",
                    "-euo",
                    "pipefail",
                    "-c",
                    (
                        f"line=\"$(grep -E '{pattern}' SHA256SUMS | head -n 1)\"; "
                        'test -n "$line"; '
                        'printf "%s\\n" "$line" | sha256sum -c --status -'
                    ),
                ],
                cwd=dist,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(shell_verify.returncode, 0, shell_verify.stderr)


class TestUpstreamSmokeTestScript(unittest.TestCase):
    def setUp(self) -> None:
        self.hub_tarball = build_hub_tarball(binary_name="antigravity-app", nested_icon=True)
        self.ide_tarball = build_ide_tarball()
        self.ide_sha256 = hashlib.sha256(self.ide_tarball).hexdigest()

        self.hub_x64_url = (
            f"{cli.HUB_DOWNLOAD_BASE}/2.40.0-1001/linux-x64/Antigravity.tar.gz"
        )
        self.hub_arm64_url = (
            f"{cli.HUB_DOWNLOAD_BASE}/2.40.0-1001/linux-arm/Antigravity.tar.gz"
        )
        self.ide_x64_url = (
            "https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/"
            "1.25.0-2002/linux-x64/Antigravity%20IDE.tar.gz"
        )
        self.ide_arm64_url = (
            "https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/"
            "1.25.0-2002/linux-arm/Antigravity%20IDE.tar.gz"
        )

    def _make_mock_urlopen(
        self,
        *,
        ide_sha_override: str | None = None,
        head_405_urls: set[str] | None = None,
        fail_urls: dict[str, int] | None = None,
    ):
        head_405 = head_405_urls or set()
        failures = fail_urls or {}
        calls: list[tuple[str, str, str | None]] = []

        json_routes = {
            cli.HUB_RELEASES_URL: json.dumps(
                [{"version": "2.40.0", "execution_id": "1001"}]
            ).encode("utf-8"),
            cli.IDE_RELEASES_URL: json.dumps(
                [{"version": "1.25.0", "execution_id": "2002"}]
            ).encode("utf-8"),
            cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-x64"): json.dumps(
                {
                    "url": self.ide_x64_url,
                    "sha256hash": ide_sha_override or self.ide_sha256,
                }
            ).encode("utf-8"),
            cli.IDE_UPDATE_API_TMPL.format(api_arch="linux-arm64"): json.dumps(
                {
                    "url": self.ide_arm64_url,
                    "sha256hash": self.ide_sha256,
                }
            ).encode("utf-8"),
        }
        tarball_routes = {
            self.hub_x64_url: self.hub_tarball,
            self.hub_arm64_url: self.hub_tarball,
            self.ide_x64_url: self.ide_tarball,
            self.ide_arm64_url: self.ide_tarball,
        }

        def fake_urlopen(req, timeout=30, context=None):
            url = req.full_url
            method = req.get_method()
            range_hdr = req.get_header("Range")
            calls.append((method, url, range_hdr))

            if url in failures:
                raise urllib.error.HTTPError(
                    url, failures[url], "mock error", {}, io.BytesIO(b"")
                )

            if url in json_routes:
                return FakeHTTPResponse(json_routes[url], status=200)

            if url in tarball_routes:
                data = tarball_routes[url]
                if method == "HEAD":
                    if url in head_405:
                        raise urllib.error.HTTPError(
                            url, 405, "Method Not Allowed", {}, io.BytesIO(b"")
                        )
                    return FakeHTTPResponse(
                        b"",
                        status=200,
                        headers={"Content-Length": str(len(data))},
                    )
                if method == "GET" and range_hdr == "bytes=0-0":
                    return FakeHTTPResponse(
                        data[:1],
                        status=206,
                        headers={"Content-Length": "1"},
                    )
                return FakeHTTPResponse(
                    data,
                    status=200,
                    headers={"Content-Length": str(len(data))},
                )

            raise AssertionError(f"Unexpected URL requested: {method} {url}")

        return fake_urlopen, calls

    def test_happy_path_all_variants(self) -> None:
        urlopen, calls = self._make_mock_urlopen()
        buf = io.StringIO()

        rc = smoke_test.main(["--variant", "all"], urlopen=urlopen, out=buf, cli=cli)
        output = buf.getvalue()

        self.assertEqual(rc, 0, output)
        self.assertIn("[PASS] app:", output)
        self.assertIn("binary=antigravity-app", output)
        self.assertIn("[PASS] ide:", output)
        self.assertIn("binary=antigravity-ide", output)
        self.assertIn(("HEAD", self.hub_arm64_url, None), calls)
        self.assertIn(("HEAD", self.ide_arm64_url, None), calls)
        self.assertIn(("GET", self.hub_x64_url, None), calls)
        self.assertIn(("GET", self.ide_x64_url, None), calls)

    def test_resolve_only_and_http_405_range_fallback(self) -> None:
        urlopen, calls = self._make_mock_urlopen(
            head_405_urls={self.hub_arm64_url, self.ide_x64_url}
        )
        buf = io.StringIO()

        rc = smoke_test.main(
            ["--variant", "all", "--resolve-only"],
            urlopen=urlopen,
            out=buf,
            cli=cli,
        )
        output = buf.getvalue()

        self.assertEqual(rc, 0, output)
        self.assertIn("[PASS] app:", output)
        self.assertIn("[PASS] ide:", output)
        self.assertIn("(resolve-only)", output)
        self.assertIn(("GET", self.hub_arm64_url, "bytes=0-0"), calls)
        self.assertIn(("GET", self.ide_x64_url, "bytes=0-0"), calls)
        # Ensure no full tarball GET occurred.
        full_tarball_gets = [
            (m, u)
            for m, u, r in calls
            if m == "GET" and u.endswith(".tar.gz") and r is None
        ]
        self.assertEqual(full_tarball_gets, [])

    def test_partial_failure_runs_all_variants(self) -> None:
        urlopen, _ = self._make_mock_urlopen(fail_urls={cli.HUB_RELEASES_URL: 503})
        buf = io.StringIO()

        rc = smoke_test.main(["--variant", "all"], urlopen=urlopen, out=buf, cli=cli)
        output = buf.getvalue()

        self.assertEqual(rc, 1)
        self.assertIn("[FAIL] app:", output)
        self.assertIn("[PASS] ide:", output)

    def test_ide_sha256_mismatch_fails(self) -> None:
        urlopen, _ = self._make_mock_urlopen(ide_sha_override="0" * 64)
        buf = io.StringIO()

        rc = smoke_test.main(["--variant", "ide"], urlopen=urlopen, out=buf, cli=cli)
        output = buf.getvalue()

        self.assertEqual(rc, 1)
        self.assertIn("[FAIL] ide:", output)
        self.assertIn("SHA-256 mismatch", output)

    def test_aarch64_404_reachability_fails(self) -> None:
        urlopen, _ = self._make_mock_urlopen(fail_urls={self.hub_arm64_url: 404})
        buf = io.StringIO()

        rc = smoke_test.main(["--variant", "app"], urlopen=urlopen, out=buf, cli=cli)
        output = buf.getvalue()

        self.assertEqual(rc, 1)
        self.assertIn("[FAIL] app:", output)
        self.assertIn("404", output)

    def test_hub_fallback_binary_passes(self) -> None:
        self.hub_tarball = build_hub_tarball(binary_name="antigravity", nested_icon=True)
        urlopen, _ = self._make_mock_urlopen()
        buf = io.StringIO()

        rc = smoke_test.main(["--variant", "app"], urlopen=urlopen, out=buf, cli=cli)
        output = buf.getvalue()

        self.assertEqual(rc, 0, output)
        self.assertIn("[PASS] app:", output)
        self.assertIn("binary=antigravity", output)

    def test_missing_expected_binary_fails(self) -> None:
        self.hub_tarball = build_hub_tarball(binary_name="renamed-bin", nested_icon=True)
        urlopen, _ = self._make_mock_urlopen()
        buf = io.StringIO()
        rc_app = smoke_test.main(["--variant", "app"], urlopen=urlopen, out=buf, cli=cli)
        output_app = buf.getvalue()
        self.assertEqual(rc_app, 1)
        self.assertIn("[FAIL] app:", output_app)
        self.assertIn("Expected binary", output_app)

        self.ide_tarball = build_ide_tarball(binary_name="renamed-ide")
        self.ide_sha256 = hashlib.sha256(self.ide_tarball).hexdigest()
        urlopen_ide, _ = self._make_mock_urlopen()
        buf_ide = io.StringIO()
        rc_ide = smoke_test.main(["--variant", "ide"], urlopen=urlopen_ide, out=buf_ide, cli=cli)
        output_ide = buf_ide.getvalue()
        self.assertEqual(rc_ide, 1)
        self.assertIn("[FAIL] ide:", output_ide)
        self.assertIn("Expected binary", output_ide)

    def test_read_only_workspace_guarantee(self) -> None:
        before = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

        urlopen, _ = self._make_mock_urlopen()
        buf = io.StringIO()
        rc = smoke_test.main(["--variant", "all"], urlopen=urlopen, out=buf, cli=cli)
        self.assertEqual(rc, 0, buf.getvalue())

        after = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
