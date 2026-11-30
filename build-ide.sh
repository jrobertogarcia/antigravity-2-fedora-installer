#!/usr/bin/env bash
set -euo pipefail

RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${YELLOW}Warning: Local RPM builds (build-ide.sh) are deprecated and scheduled for removal in a future release.${NC}" >&2
echo -e "${YELLOW}Use antigravity-update (or ./install.sh) for user-space installation and automatic updates instead.${NC}" >&2

for tool in spectool rpkg; do
    if ! command -v "$tool" &> /dev/null; then
        echo -e "${RED}Error: Required packaging utility '${tool}' is missing.${NC}" >&2
        echo -e "Please install it by running: ${BLUE}sudo dnf install -y ${tool}${NC}" >&2
        exit 1
    fi
done

OUTDIR="${OUTDIR:-$HOME/rpkg/}"
mkdir -p "$OUTDIR"

echo "Downloading sources for antigravity2-ide..."
spectool -gS antigravity2-ide.spec

echo "Building antigravity2-ide RPM package..."
rpkg local --outdir "$OUTDIR" --spec antigravity2-ide.spec

echo "Done! Built RPMs can be found in $OUTDIR"
