# Antigravity 2.0 Fedora Installer

Install and update Antigravity 2.0 (Hub) and Antigravity IDE on Traditional Fedora and Fedora Atomic (Silverblue, Kinoite, etc.) using `antigravity-update` — a stdlib-only Python CLI that installs into `~/.local` with zero `sudo`, zero `rpm-ostree`, and zero reboots.

## Quick Install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/jrobertogarcia/antigravity-2-fedora-installer/main/install.sh)
```

Or from a clone of this repository:

```bash
./install.sh
```

`install.sh` bootstraps `~/.local/bin/antigravity-update` (from the local clone or a SHA-256-verified GitHub Release) and delegates to `antigravity-update install`. Pass flags at the end of either command:

- `--mode app|ide`: install Antigravity 2.0 or Antigravity IDE (skips the interactive prompt; `agent` is accepted as an alias for `app`).
- `--user`: compatibility no-op (installations are always user-space in `~/.local`).
- `--dry-run`: preview checks and actions without writing to `~/.local`.
- `-y`, `--yes`: accept prompts automatically.
- `--url <url>`: override the upstream tarball download URL.
- `--no-timer`: skip installing or enabling the systemd user update timer.
- `-h`, `--help`: show all options without downloading or modifying disk.

Apps install under `~/.local/share/antigravity-2/` with launchers in `~/.local/bin/antigravity` (app) and `~/.local/bin/antigravity-ide` (IDE). Ensure `~/.local/bin` is on your `PATH`.

## Updating and Day-2 Usage

Once installed, manage updates directly with `antigravity-update`:

```bash
antigravity-update check                 # Check upstream versions without modifying disk
antigravity-update status                # Show installed variants, paths, and running PIDs
antigravity-update update                # Update installed variant(s)
antigravity-update self-update           # Update antigravity-update from GitHub Releases
```

### Automatic Checks, Notifications & Timer

By default, installation enables a systemd user timer that checks for updates in the background and sends a clickable desktop notification when a new release is available. You can also right-click the app launcher and choose **Check for Updates**.

```bash
antigravity-update timer status          # Check systemd user timer status
antigravity-update timer enable          # Enable background update checks
antigravity-update timer disable         # Disable background update checks
antigravity-update config --auto-update on|off  # Opt in or out of automatic updates
```

## Migrating from Legacy Installs & Antigravity 1.x

- **Legacy `/opt` or RPM installs**: `antigravity-update install` detects previous `/opt` installs or `antigravity2` / `antigravity2-ide` RPM packages and guides you through migrating to `~/.local` cleanly.
- **Antigravity 1.x coexistence**: if Antigravity 1.x is installed, its launcher is preserved as `<name>-legacy.desktop` so both versions remain available side by side.

## Uninstall

Remove installed variants with `antigravity-update uninstall` or the `./uninstall.sh` shim:

```bash
antigravity-update uninstall             # Interactive prompt
./uninstall.sh --app                     # Remove Antigravity 2.0
./uninstall.sh --ide                     # Remove Antigravity IDE
./uninstall.sh --both                    # Remove both variants
```

Common flags:

- `--app` (`--agent`), `--ide`, `--both`: choose which variant(s) to remove.
- `--user`: limit cleanup to `~/.local` without inspecting legacy system paths.
- `--self`, `--purge`: also remove `~/.local/bin/antigravity-update`.
- `--dry-run`: preview what would be removed without modifying disk.
- `-y`, `--yes`: skip confirmation prompts.

For a legacy RPM install:

```bash
sudo dnf remove antigravity2 antigravity2-ide
```

## RPM Build (Deprecated)

> **Deprecated:** Local RPM builds (`build.sh`, `build-ide.sh`) are deprecated and scheduled for removal in a future release. Use `antigravity-update` / `./install.sh` instead.

From a clone of this repository:

```bash
sudo dnf install -y spectool rpkg tar gzip
./build.sh       # Antigravity 2.0
./build-ide.sh   # Antigravity IDE
sudo dnf install ~/rpkg/$(uname -m)/antigravity2-2.37.0-*.rpm
sudo dnf install ~/rpkg/$(uname -m)/antigravity2-ide-2.9.0-*.rpm
```

Packages land in `~/rpkg/` (override with `OUTDIR`).

## License

This project is under the [MIT License](LICENSE). The upstream Antigravity binaries it installs are proprietary and subject to Google Terms of Service.
