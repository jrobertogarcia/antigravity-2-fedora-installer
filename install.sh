#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: install.sh [OPTIONS]

Bootstrap ~/.local/bin/antigravity-update and install Antigravity 2.0 or Antigravity IDE.

Options:
  --mode <app|ide|agent>  Variant to install (prompted if omitted)
  --user                  Compatibility no-op (always installs to ~/.local)
  --url <url>             Override the upstream tarball download URL
  --dry-run               Preview actions without modifying ~/.local
  -y, --yes               Accept prompts automatically
  --no-timer              Do not install or enable the systemd user timer
  -h, --help              Show this help message and exit

Environment:
  ANTIGRAVITY_RELEASE_REPO      GitHub repo for releases (default: jrobertogarcia/antigravity-2-fedora-installer)
  ANTIGRAVITY_RELEASE_BASE_URL  Override release download base URL
EOF
}

DRY_RUN=0
skip_next=0
for arg in "$@"; do
    if [[ "$skip_next" -eq 1 ]]; then
        skip_next=0
        continue
    fi
    case "$arg" in
        -h|--help)
            usage
            exit 0
            ;;
        --dry-run)
            DRY_RUN=1
            ;;
        --mode|--url)
            skip_next=1
            ;;
        --)
            break
            ;;
    esac
done

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required to run antigravity-update." >&2
    exit 1
fi

TMP_DIR=""
STAGE_CLI=""
cleanup() {
    if [[ -n "$STAGE_CLI" && -e "$STAGE_CLI" ]]; then
        rm -f "$STAGE_CLI"
    fi
    if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
fi

SOURCE_CLI=""
if [[ -z "${ANTIGRAVITY_RELEASE_BASE_URL:-}" && -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/antigravity-update" ]]; then
    SOURCE_CLI="$SCRIPT_DIR/antigravity-update"
else
    for tool in curl sha256sum; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            echo "Error: Required tool '${tool}' is missing." >&2
            exit 1
        fi
    done

    REPO="${ANTIGRAVITY_RELEASE_REPO:-jrobertogarcia/antigravity-2-fedora-installer}"
    BASE_URL="${ANTIGRAVITY_RELEASE_BASE_URL:-https://github.com/${REPO}/releases/latest/download}"
    BASE_URL="${BASE_URL%/}"

    TMP_DIR="$(mktemp -d)"
    curl -fsSL "${BASE_URL}/antigravity-update" -o "$TMP_DIR/antigravity-update"
    curl -fsSL "${BASE_URL}/SHA256SUMS" -o "$TMP_DIR/SHA256SUMS"

    checksum_line="$(grep -E '^[0-9a-fA-F]{64}[[:space:]]+\*?antigravity-update$' "$TMP_DIR/SHA256SUMS" | head -n 1 || true)"
    if [[ -z "$checksum_line" ]]; then
        echo "Error: SHA256SUMS does not contain a valid entry for antigravity-update." >&2
        exit 1
    fi

    if ! printf '%s\n' "$checksum_line" | (cd "$TMP_DIR" && sha256sum -c --status -); then
        echo "Error: SHA-256 verification failed for downloaded antigravity-update." >&2
        exit 1
    fi

    chmod 0755 "$TMP_DIR/antigravity-update"
    SOURCE_CLI="$TMP_DIR/antigravity-update"
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
    if [[ -x "$SOURCE_CLI" ]]; then
        "$SOURCE_CLI" install "$@"
    else
        python3 "$SOURCE_CLI" install "$@"
    fi
else
    TARGET_DIR="$HOME/.local/bin"
    TARGET_CLI="$TARGET_DIR/antigravity-update"
    mkdir -p "$TARGET_DIR"

    if [[ ! "$SOURCE_CLI" -ef "$TARGET_CLI" ]]; then
        STAGE_CLI="$TARGET_DIR/.antigravity-update.tmp.$$"
        cp "$SOURCE_CLI" "$STAGE_CLI"
        chmod 0755 "$STAGE_CLI"
        mv -f "$STAGE_CLI" "$TARGET_CLI"
        STAGE_CLI=""
    fi

    "$TARGET_CLI" install "$@"
fi
