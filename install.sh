#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

MODE="symlink"
CS2_CFG_DIR=""
INSTALL_HOTKEY=0
UNINSTALL=0

usage() {
    cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Install CS2 AutoClip scripts and Game State Integration (GSI) configuration.

Options:
  --copy                  Copy scripts to ~/.local/bin instead of symlinking (default: symlink)
  --cs2-cfg-dir <path>    Explicitly set CS2's game/csgo/cfg directory
  --install-hotkey-entry  Also install cs2-autoclip-manual.desktop to ~/.local/share/applications/
  --uninstall             Remove installed scripts, GSI config, and desktop hotkey entry
  -h, --help              Show this help message and exit
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --copy)
            MODE="copy"
            shift
            ;;
        --cs2-cfg-dir)
            if [[ $# -lt 2 || -z "$2" ]]; then
                echo "Error: --cs2-cfg-dir requires a directory path." >&2
                exit 1
            fi
            CS2_CFG_DIR="$2"
            shift 2
            ;;
        --install-hotkey-entry)
            INSTALL_HOTKEY=1
            shift
            ;;
        --uninstall)
            UNINSTALL=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

detect_cs2_cfg_dir() {
    local steam_roots=(
        "$HOME/.local/share/Steam"
        "$HOME/.steam/steam"
        "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam"
    )
    local root candidate vdf lib_path
    for root in "${steam_roots[@]}"; do
        candidate="$root/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg"
        if [[ -d "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    for root in "${steam_roots[@]}"; do
        vdf="$root/steamapps/libraryfolders.vdf"
        [[ -f "$vdf" ]] || continue
        while IFS= read -r lib_path; do
            lib_path="${lib_path//\\\\/\\}"
            candidate="$lib_path/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg"
            if [[ -d "$candidate" ]]; then
                printf '%s\n' "$candidate"
                return 0
            fi
        done < <(grep -oE '"path"[[:space:]]+"[^"]+"' "$vdf" | sed -E 's/^"path"[[:space:]]+"(.*)"$/\1/' || true)
    done
    return 1
}

if [[ "$UNINSTALL" -eq 1 ]]; then
    echo "Uninstalling CS2 AutoClip..."
    rm -f "$BIN_DIR/cs2-autoclip.sh" "$BIN_DIR/cs2-gsi-clipper.py"
    echo "Removed scripts from $BIN_DIR"

    if [[ -n "$CS2_CFG_DIR" ]]; then
        rm -f "$CS2_CFG_DIR/gamestate_integration_autoclip.cfg"
        echo "Removed GSI config from $CS2_CFG_DIR"
    elif detected_cfg="$(detect_cs2_cfg_dir)"; then
        rm -f "$detected_cfg/gamestate_integration_autoclip.cfg"
        echo "Removed GSI config from $detected_cfg"
    fi

    if [[ -f "$APPS_DIR/cs2-autoclip-manual.desktop" ]]; then
        rm -f "$APPS_DIR/cs2-autoclip-manual.desktop"
        echo "Removed $APPS_DIR/cs2-autoclip-manual.desktop"
    fi
    echo "Uninstall complete."
    exit 0
fi

# Check prerequisites (warn clearly if missing, but continue installing files)
echo "Checking prerequisites..."
if ! command -v gpu-screen-recorder >/dev/null 2>&1; then
    echo "WARNING: 'gpu-screen-recorder' not found in PATH. Auto-clipping will not record until it is installed." >&2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "WARNING: 'python3' not found in PATH. The GSI listener requires Python 3.10+." >&2
elif ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    py_ver="$(python3 --version 2>&1 || echo "unknown")"
    echo "WARNING: $py_ver found, but Python 3.10+ is required for cs2-gsi-clipper.py." >&2
fi
if ! command -v notify-send >/dev/null 2>&1; then
    echo "NOTE: 'notify-send' not found in PATH. Desktop notifications will be skipped (optional)."
fi
if ! command -v curl >/dev/null 2>&1; then
    echo "NOTE: 'curl' not found in PATH. Needed only for the manual clip hotkey trigger (optional)."
fi

mkdir -p "$BIN_DIR"

install_script() {
    local src="$1"
    local dst="$2"
    if [[ "$MODE" == "symlink" ]]; then
        ln -sfn "$src" "$dst"
    else
        install -m 0755 "$src" "$dst"
    fi
}

install_script "$REPO_DIR/cs2-autoclip.sh" "$BIN_DIR/cs2-autoclip.sh"
install_script "$REPO_DIR/cs2-gsi-clipper.py" "$BIN_DIR/cs2-gsi-clipper.py"
echo "Installed scripts ($MODE) into $BIN_DIR:"
echo "  - $BIN_DIR/cs2-autoclip.sh"
echo "  - $BIN_DIR/cs2-gsi-clipper.py"

if [[ -z "$CS2_CFG_DIR" ]]; then
    if detected_cfg="$(detect_cs2_cfg_dir)"; then
        CS2_CFG_DIR="$detected_cfg"
    fi
fi

if [[ -n "$CS2_CFG_DIR" ]]; then
    if [[ ! -d "$CS2_CFG_DIR" ]]; then
        echo "WARNING: Specified --cs2-cfg-dir does not exist: $CS2_CFG_DIR" >&2
        echo "Please copy $REPO_DIR/config/gamestate_integration_autoclip.cfg manually to your CS2 game/csgo/cfg/ folder." >&2
    else
        cp "$REPO_DIR/config/gamestate_integration_autoclip.cfg" "$CS2_CFG_DIR/gamestate_integration_autoclip.cfg"
        echo "Installed GSI config to: $CS2_CFG_DIR/gamestate_integration_autoclip.cfg"
    fi
else
    echo "WARNING: Could not auto-detect CS2's game/csgo/cfg directory." >&2
    echo "Copy $REPO_DIR/config/gamestate_integration_autoclip.cfg manually to your CS2 installation's game/csgo/cfg/ folder." >&2
fi

if [[ "$INSTALL_HOTKEY" -eq 1 ]]; then
    mkdir -p "$APPS_DIR"
    cp "$REPO_DIR/config/cs2-autoclip-manual.desktop" "$APPS_DIR/cs2-autoclip-manual.desktop"
    echo "Installed desktop hotkey entry to: $APPS_DIR/cs2-autoclip-manual.desktop"
fi

cat <<EOF

Installation complete!

Next step: Set your Counter-Strike 2 Launch Options in Steam:
  Steam -> Counter-Strike 2 -> Properties -> General -> Launch Options:

    $BIN_DIR/cs2-autoclip.sh %command%

(If you already use wrappers like gamemoderun or game-performance, place them after cs2-autoclip.sh, e.g.:
  $BIN_DIR/cs2-autoclip.sh game-performance %command% -novid)
EOF
