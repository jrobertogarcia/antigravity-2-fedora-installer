#!/usr/bin/env python3
"""Read-only upstream smoke test for Antigravity Hub and IDE releases."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import ssl
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_PATH = REPO_ROOT / "antigravity-update"
SUPPORTED_VARIANTS = ("app", "ide")


def load_cli_module(cli_path: Path = CLI_PATH) -> Any:
    module_name = "antigravity_update_cli"
    loader = importlib.machinery.SourceFileLoader(module_name, str(cli_path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    if spec is None:
        raise RuntimeError(f"Unable to load CLI module from {cli_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    loader.exec_module(module)
    return module


def _response_status(resp: Any) -> int | None:
    status = getattr(resp, "status", None)
    if isinstance(status, int):
        return status
    getcode = getattr(resp, "getcode", None)
    if callable(getcode):
        code = getcode()
        if isinstance(code, int):
            return code
    return None


def probe_url_reachable(
    cli: Any,
    url: str,
    *,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    timeout: int = 30,
) -> int:
    cli.require_https(url)
    user_agent = f"antigravity-update/{cli.VERSION}"
    context = ssl.create_default_context()

    def _send(method: str, extra_headers: dict[str, str] | None = None) -> int:
        headers = {"User-Agent": user_agent}
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, headers=headers, method=method)
        with urlopen(req, timeout=timeout, context=context) as resp:
            status = _response_status(resp)
        if status not in (200, 206):
            raise cli.UpdaterError(f"Unexpected HTTP status {status} probing {url} via {method}")
        return status

    try:
        return _send("HEAD")
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code != 405:
            raise cli.UpdaterError(f"HTTP {code} probing {url}") from exc
    except urllib.error.URLError as exc:
        raise cli.UpdaterError(f"Network error probing {url}: {exc.reason}") from exc
    except OSError as exc:
        raise cli.UpdaterError(f"Network error probing {url}: {exc}") from exc

    # Some origins reject HEAD; fall back to a 1-byte range GET.
    try:
        return _send("GET", {"Range": "bytes=0-0"})
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise cli.UpdaterError(f"HTTP {code} probing {url} via Range GET") from exc
    except urllib.error.URLError as exc:
        raise cli.UpdaterError(f"Network error probing {url} via Range GET: {exc.reason}") from exc
    except OSError as exc:
        raise cli.UpdaterError(f"Network error probing {url} via Range GET: {exc}") from exc


def smoke_test_variant(
    cli: Any,
    variant: str,
    *,
    resolve_only: bool = False,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
) -> str:
    info_x64 = cli.resolve_upstream(variant, machine="x86_64", urlopen=urlopen)
    info_arm64 = cli.resolve_upstream(variant, machine="aarch64", urlopen=urlopen)

    arm64_status = probe_url_reachable(cli, info_arm64.url, urlopen=urlopen)

    if resolve_only:
        x64_status = probe_url_reachable(cli, info_x64.url, urlopen=urlopen)
        return (
            f"version={info_x64.version} x86_64=HTTP {x64_status} "
            f"aarch64=HTTP {arm64_status} (resolve-only)"
        )

    with tempfile.TemporaryDirectory(prefix=f"antigravity-smoke-{variant}-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        archive_path = tmp_path / f"{variant}.tar.gz"
        extract_dir = tmp_path / "extract"

        digest = cli.download_and_verify(
            info_x64.url,
            archive_path,
            expected_sha256=info_x64.sha256 if variant == "ide" else None,
            require_content_length=(variant == "app"),
            urlopen=urlopen,
        )
        bundle_dir = cli.extract_tarball(archive_path, extract_dir)
        icon_bytes = cli.extract_icon(variant, bundle_dir)

    return (
        f"version={info_x64.version} sha256={digest[:12]}... "
        f"icon={len(icon_bytes)}B aarch64=HTTP {arm64_status}"
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only smoke test for Antigravity upstream endpoints and archives."
    )
    parser.add_argument(
        "--variant",
        choices=("all", *SUPPORTED_VARIANTS),
        default="all",
        help="Variant to test (default: all)",
    )
    parser.add_argument(
        "--resolve-only",
        action="store_true",
        help="Only verify JSON resolution and tarball URL reachability without downloading archives",
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    out: TextIO | None = None,
    cli: Any | None = None,
) -> int:
    args = parse_args(argv)
    stream = out if out is not None else sys.stdout
    cli_mod = cli if cli is not None else load_cli_module()

    variants = list(SUPPORTED_VARIANTS) if args.variant == "all" else [args.variant]
    failures = 0

    for variant in variants:
        try:
            detail = smoke_test_variant(
                cli_mod,
                variant,
                resolve_only=args.resolve_only,
                urlopen=urlopen,
            )
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {variant}: {exc}", file=stream)
        else:
            print(f"[PASS] {variant}: {detail}", file=stream)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
