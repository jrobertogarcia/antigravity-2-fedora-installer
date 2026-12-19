# Antigravity 2.0 Fedora Installer

Install and update Antigravity 2.0 and Antigravity IDE on Fedora (including Atomic desktops like Silverblue and Kinoite) into `~/.local` without `sudo` or reboots.

## Install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/jrobertogarcia/antigravity-2-fedora-installer/main/install.sh)
```

Or from a local clone:

```bash
./install.sh
```

`install.sh` installs `antigravity-update` into `~/.local/bin` and runs `antigravity-update install`. Common flags:

- `--mode app|ide`: install Antigravity 2.0 or Antigravity IDE (`agent` is an alias for `app`).
- `--dry-run`: preview actions without making changes.
- `-y`, `--yes`: accept prompts automatically.
- `--no-timer`: skip enabling the systemd user update timer.

Run `./install.sh --help` or `antigravity-update install --help` for all options.

Apps install under `~/.local/share/antigravity-2/` with launchers at `~/.local/bin/antigravity-app` and `~/.local/bin/antigravity-ide`. Make sure `~/.local/bin` is on your `PATH`.

## Updating

```bash
antigravity-update check        # Check for upstream updates
antigravity-update status       # Show installed versions, paths, and running PIDs
antigravity-update update       # Update installed apps
antigravity-update self-update  # Update antigravity-update from GitHub Releases
```

Installation enables a systemd user timer by default that checks for updates in the background and sends a clickable desktop notification when a new release is available. You can also right-click the app launcher and choose **Check for Updates**.

```bash
antigravity-update timer status|enable|disable
antigravity-update config --auto-update on|off
```

Run `antigravity-update <command> --help` for extra flags.

## Migrating from Legacy Installs & Antigravity 1.x

- **Legacy `/opt` or RPM installs**: `antigravity-update install` detects prior `/opt` installs and `antigravity2` / `antigravity2-ide` RPM packages and walks through migrating to `~/.local`.
- **Antigravity 1.x coexistence**: if Antigravity 1.x is installed, `antigravity.desktop` is left in place alongside `antigravity-app.desktop` (and a duplicate `antigravity-legacy.desktop` is removed when the system entry exists). For IDE, a colliding entry is kept as `antigravity-ide-legacy.desktop`.

## Uninstall

```bash
antigravity-update uninstall     # Interactive prompt
./uninstall.sh --app             # Remove Antigravity 2.0
./uninstall.sh --ide             # Remove Antigravity IDE
./uninstall.sh --both            # Remove both
```

Pass `--self` to also remove `~/.local/bin/antigravity-update`. Run `antigravity-update uninstall --help` or `./uninstall.sh --help` for all options.

For a legacy RPM install:

```bash
sudo dnf remove antigravity2 antigravity2-ide
```

## RPM Build (Deprecated)

Local RPM builds (`build.sh`, `build-ide.sh`) are deprecated and scheduled for removal. Use `./install.sh` or `antigravity-update` instead.

## License

This project is under the [MIT License](LICENSE). The upstream Antigravity binaries it installs are proprietary and subject to Google Terms of Service.
