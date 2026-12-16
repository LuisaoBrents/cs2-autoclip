#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
USER_CONFIG="${CS2_AUTOCLIP_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/cs2-autoclip/config.env}"

STEAM_ROOTS=(
    "$HOME/.local/share/Steam"
    "$HOME/.steam/steam"
    "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam"
)

MODE="symlink"
CS2_CFG_DIR=""
INSTALL_HOTKEY=0
UNINSTALL=0
CHECK_ONLY=0

usage() {
    cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Install CS2 AutoClip scripts and Game State Integration (GSI) configuration.

Options:
  --copy                  Copy scripts to ~/.local/bin instead of symlinking (default: symlink)
  --cs2-cfg-dir <path>    Explicitly set CS2's game/csgo/cfg directory
  --install-hotkey-entry  Also install cs2-autoclip-manual.desktop to ~/.local/share/applications/
  --check                 Run health diagnostics without modifying any files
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
        --check)
            CHECK_ONLY=1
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
    local root candidate vdf lib_path
    for root in "${STEAM_ROOTS[@]}"; do
        candidate="$root/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg"
        if [[ -d "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    for root in "${STEAM_ROOTS[@]}"; do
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

run_doctor() {
    local has_failures=0
    local cfg_dir="${1:-}"
    local gsr_help="" getcap_bin="" caps="" py_ver=""
    local vdf_found=0 launch_configured=0 root vdf

    echo ""
    echo "=== CS2 AutoClip Health Check ==="

    # 1. gpu-screen-recorder + -ipc support
    if command -v gpu-screen-recorder >/dev/null 2>&1; then
        gsr_help="$(gpu-screen-recorder --help 2>&1 || true)"
        if [[ "$gsr_help" == *"-ipc"* ]]; then
            echo "[OK]   gpu-screen-recorder found with -ipc support"
        else
            echo "[WARN] gpu-screen-recorder found, but -ipc flag was not detected in --help"
        fi
    else
        echo "[FAIL] gpu-screen-recorder not found in PATH"
        has_failures=1
    fi

    # 2. Wayland KMS capabilities
    if [[ -e /usr/bin/gsr-kms-server ]]; then
        if command -v getcap >/dev/null 2>&1; then
            getcap_bin="getcap"
        elif [[ -x /usr/sbin/getcap ]]; then
            getcap_bin="/usr/sbin/getcap"
        fi
        if [[ -n "$getcap_bin" ]]; then
            caps="$("$getcap_bin" /usr/bin/gsr-kms-server 2>/dev/null || true)"
            if [[ "$caps" == *"cap_sys_admin"* ]]; then
                echo "[OK]   /usr/bin/gsr-kms-server has cap_sys_admin"
            else
                echo "[WARN] /usr/bin/gsr-kms-server lacks cap_sys_admin (Wayland capture may fail)."
                echo "       Fix: sudo setcap cap_sys_admin+ep /usr/bin/gsr-kms-server"
            fi
        else
            echo "[INFO] getcap not found; skipping /usr/bin/gsr-kms-server capability check"
        fi
    fi

    # 3. Python 3.10+
    if ! command -v python3 >/dev/null 2>&1; then
        echo "[FAIL] python3 not found in PATH (Python 3.10+ required)"
        has_failures=1
    elif python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
        py_ver="$(python3 --version 2>&1 || echo "Python 3.10+")"
        echo "[OK]   $py_ver"
    else
        py_ver="$(python3 --version 2>&1 || echo "unknown")"
        echo "[FAIL] $py_ver found, but Python 3.10+ is required"
        has_failures=1
    fi

    # 4. Optional tools
    if command -v notify-send >/dev/null 2>&1; then
        echo "[OK]   notify-send available (desktop notifications enabled)"
    else
        echo "[INFO] notify-send not found (desktop notifications will be skipped)"
    fi
    if command -v curl >/dev/null 2>&1; then
        echo "[OK]   curl available (manual hotkey endpoint supported)"
    else
        echo "[INFO] curl not found (optional; needed for /manual hotkey)"
    fi

    # 5. Installed scripts
    if [[ -x "$BIN_DIR/cs2-autoclip.sh" && -x "$BIN_DIR/cs2-gsi-clipper.py" ]]; then
        echo "[OK]   Scripts installed and executable in $BIN_DIR"
    else
        echo "[FAIL] Scripts missing or not executable in $BIN_DIR"
        has_failures=1
    fi

    # 6. CS2 GSI config
    if [[ -z "$cfg_dir" ]]; then
        cfg_dir="$(detect_cs2_cfg_dir || true)"
    fi
    if [[ -n "$cfg_dir" && -f "$cfg_dir/gamestate_integration_autoclip.cfg" ]]; then
        echo "[OK]   GSI config present: $cfg_dir/gamestate_integration_autoclip.cfg"
    elif [[ -n "$cfg_dir" ]]; then
        echo "[FAIL] GSI config missing in $cfg_dir"
        has_failures=1
    else
        echo "[FAIL] CS2 game/csgo/cfg directory not detected (pass --cs2-cfg-dir <path>)"
        has_failures=1
    fi

    # 7. Read-only check of Steam Launch Options in localconfig.vdf
    shopt -s nullglob
    for root in "${STEAM_ROOTS[@]}"; do
        for vdf in "$root"/userdata/*/config/localconfig.vdf; do
            vdf_found=1
            if grep -q "cs2-autoclip.sh" "$vdf" 2>/dev/null; then
                launch_configured=1
            fi
        done
    done
    shopt -u nullglob

    if [[ "$launch_configured" -eq 1 ]]; then
        echo "[OK]   Steam Launch Options reference cs2-autoclip.sh"
    elif [[ "$vdf_found" -eq 1 ]]; then
        echo "[ACTION NEEDED] Steam Launch Options do not reference cs2-autoclip.sh yet."
        echo "       Set Steam -> CS2 -> Properties -> Launch Options to:"
        echo "       $BIN_DIR/cs2-autoclip.sh %command%"
    else
        echo "[INFO] Steam localconfig.vdf not found; ensure CS2 Launch Options include:"
        echo "       $BIN_DIR/cs2-autoclip.sh %command%"
    fi

    # 8. Optional user config file
    if [[ -f "$USER_CONFIG" ]]; then
        echo "[OK]   User config loaded from $USER_CONFIG"
    else
        echo "[INFO] Using built-in defaults (optional user config: $USER_CONFIG)"
    fi

    return "$has_failures"
}

if [[ "$CHECK_ONLY" -eq 1 ]]; then
    run_doctor "$CS2_CFG_DIR"
    exit $?
fi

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

run_doctor "$CS2_CFG_DIR" || true

cat <<EOF

Installation complete!
Tip: To customize settings without editing scripts or Launch Options, copy:
  mkdir -p "$(dirname "$USER_CONFIG")"
  cp "$REPO_DIR/config/config.env.example" "$USER_CONFIG"
EOF
