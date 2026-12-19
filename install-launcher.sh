#!/usr/bin/env bash
# Install (or uninstall) the NiimBlue Linux desktop launcher.
#
#   ./install-launcher.sh            # install for the current user
#   ./install-launcher.sh --uninstall
#
# Installs into the per-user XDG locations (no root required):
#   ~/.local/share/applications/                  - the .desktop launcher
#   ~/.local/share/icons/hicolor/scalable/apps/   - the icon
set -euo pipefail

# Absolute path to this repository (where main.py lives).
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ASSETS_DIR="$REPO_DIR/assets"

DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_DIR/applications"
ICON_DIR="$DATA_DIR/icons/hicolor/scalable/apps"

DESKTOP_FILE=niimblue-linux.desktop
ICON_NAME=niimblue-linux.svg

update_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -f -i -t "$DATA_DIR/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

do_uninstall() {
    rm -f "$APP_DIR/$DESKTOP_FILE"
    rm -f "$ICON_DIR/$ICON_NAME"
    update_caches
    echo "Removed NiimBlue Linux launcher."
}

do_install() {
    if ! command -v python3 >/dev/null 2>&1; then
        echo "Error: python3 is not installed." >&2
        exit 1
    fi
    if ! python3 -c "import PyQt6.QtWebEngineWidgets, bleak, serial" >/dev/null 2>&1; then
        # Prefer the distro's own packages (PEP 668 friendly); package names
        # differ between distributions, so pip is given as the fallback.
        echo "Warning: some dependencies (PyQt6 + QtWebEngine, bleak, pyserial) are missing." >&2
        echo "Install them with your package manager (e.g. python3-pyqt6," >&2
        echo "python3-pyqt6.qtwebengine, python3-bleak, python3-serial), or with pip:" >&2
        printf '    python3 -m pip install --user -r %q\n' "$REPO_DIR/requirements.txt" >&2
    fi

    mkdir -p "$APP_DIR" "$ICON_DIR"
    install -m 0644 "$ASSETS_DIR/$ICON_NAME" "$ICON_DIR/$ICON_NAME"

    # Substitute the placeholder with the real repo path. python3 does a literal
    # replacement that is safe for any characters in the path.
    python3 -c 'import sys; sys.stdout.write(sys.stdin.read().replace("__INSTALL_DIR__", sys.argv[1]))' \
        "$REPO_DIR" < "$ASSETS_DIR/$DESKTOP_FILE" > "$APP_DIR/$DESKTOP_FILE"
    # Executable: some file managers treat a non-executable .desktop as untrusted.
    chmod 0755 "$APP_DIR/$DESKTOP_FILE"

    update_caches
    echo "Installed NiimBlue Linux launcher into $APP_DIR"
    echo "Look for 'NiimBlue Linux' in your application menu."
}

case "${1:-}" in
    "")             do_install ;;
    -u|--uninstall) do_uninstall ;;
    -h|--help)
        echo "Usage: $0 [options]"
        echo "  (no args)        Install the launcher and icon"
        echo "  -u, --uninstall  Uninstall the launcher and icon"
        echo "  -h, --help       Show this help message"
        ;;
    *)
        echo "Unknown option: $1" >&2
        echo "Try '$0 --help'." >&2
        exit 1
        ;;
esac
