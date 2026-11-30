#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: uninstall.sh [OPTIONS]

Delegate Antigravity 2.0 / Antigravity IDE uninstallation to antigravity-update.

Options:
  --app, --agent   Uninstall Antigravity 2.0
  --ide            Uninstall Antigravity IDE
  --both           Uninstall both variants
  --user           Limit cleanup to ~/.local without inspecting legacy system paths
  --self, --purge  Also remove ~/.local/bin/antigravity-update
  --dry-run        Preview actions without modifying disk
  -y, --yes        Accept prompts automatically
  -h, --help       Show this help message and exit

Environment:
  ANTIGRAVITY_RELEASE_REPO      GitHub repo for releases (default: jrobertogarcia/antigravity-2-fedora-installer)
  ANTIGRAVITY_RELEASE_BASE_URL  Override release download base URL
EOF
}

for arg in "$@"; do
    case "$arg" in
        -h|--help)
            usage
            exit 0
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
cleanup() {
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

CLI_PATH=""
if [[ -f "$HOME/.local/bin/antigravity-update" ]]; then
    CLI_PATH="$HOME/.local/bin/antigravity-update"
elif [[ -z "${ANTIGRAVITY_RELEASE_BASE_URL:-}" && -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/antigravity-update" ]]; then
    CLI_PATH="$SCRIPT_DIR/antigravity-update"
elif command -v antigravity-update >/dev/null 2>&1; then
    CLI_PATH="$(command -v antigravity-update)"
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
    CLI_PATH="$TMP_DIR/antigravity-update"
fi

if [[ -x "$CLI_PATH" ]]; then
    "$CLI_PATH" uninstall "$@"
else
    python3 "$CLI_PATH" uninstall "$@"
fi
