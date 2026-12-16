#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 ]]; then
    echo "Usage: $0 <command...>" >&2
    echo "Example (Steam Launch Options): $0 %command%" >&2
    exit 1
fi

# Load optional user config (~/.config/cs2-autoclip/config.env) without overwriting explicit env vars.
CONFIG_FILE="${CS2_AUTOCLIP_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/cs2-autoclip/config.env}"
load_config_file() {
    local cfg="$1" line key val
    [[ -f "$cfg" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        [[ -z "$line" || "$line" == \#* ]] && continue
        line="${line#export }"
        if [[ "$line" =~ ^(CS2_AUTOCLIP_[A-Z0-9_]+)[[:space:]]*=[[:space:]]*(.*)$ ]]; then
            key="${BASH_REMATCH[1]}"
            val="${BASH_REMATCH[2]}"
            if [[ "$val" =~ ^\"(.*)\"$ ]]; then
                val="${BASH_REMATCH[1]}"
            elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
                val="${BASH_REMATCH[1]}"
            else
                val="${val%%#*}"
                val="${val%"${val##*[![:space:]]}"}"
            fi
            val="${val//\$\{HOME\}/$HOME}"
            val="${val//\$HOME/$HOME}"
            if [[ "$val" == "~/"* ]]; then
                val="$HOME/${val#\~/}"
            fi
            if [[ -z "${!key+x}" ]]; then
                export "$key=$val"
            fi
        fi
    done < "$cfg"
}
load_config_file "$CONFIG_FILE"

# --- Configuration (override via config.env or environment variables) ---
CLIP_DIR="${CS2_AUTOCLIP_CLIP_DIR:-$HOME/Videos/CS2-Clips}"
LOG_DIR="${CS2_AUTOCLIP_LOG_DIR:-$HOME/.local/state/cs2-autoclip}"
IPC_SOCK="${XDG_RUNTIME_DIR:-/tmp}/cs2-autoclip-gsr-$$.sock"
REPLAY_SECONDS="${CS2_AUTOCLIP_REPLAY_SEC:-30}"
FPS="${CS2_AUTOCLIP_FPS:-60}"
# "high" keeps crisp 1080p60 quality while cutting file sizes ~40-50% vs very_high.
QUALITY="${CS2_AUTOCLIP_QUALITY:-high}"
# "aac" ensures audio plays everywhere (WhatsApp, iOS, Safari, Discord, desktop players).
AUDIO_CODEC="${CS2_AUTOCLIP_AUDIO_CODEC:-aac}"
# Max total size of CLIP_DIR in GB (0 = unlimited); oldest clips are pruned automatically.
MAX_CLIP_DIR_GB="${CS2_AUTOCLIP_MAX_GB:-20}"
# Set to 1 to also auto-clip multi-kill streaks in Deathmatch (0 = disabled to save disk space; manual hotkey still works).
CLIP_DEATHMATCH="${CS2_AUTOCLIP_DM:-0}"
# Round-based match event triggers (1 = enabled, 0 = disabled).
CLIP_DEATHS="${CS2_AUTOCLIP_DEATHS:-0}"
CLIP_DEFUSES="${CS2_AUTOCLIP_DEFUSES:-0}"
CLIP_CLUTCHES="${CS2_AUTOCLIP_CLUTCHES:-1}"
# Desktop notifications (1 = enabled, 0 = disabled).
NOTIFY="${CS2_AUTOCLIP_NOTIFY:-1}"
# "-w screen" captures the active screen automatically.
# Change to a specific output (e.g., "DP-1" from `gpu-screen-recorder --list-capture-options`) on multi-monitor setups.
MONITOR="${CS2_AUTOCLIP_MONITOR:-screen}"
# Captures desktop/game audio + microphone. Remove "|default_input" to exclude your mic.
AUDIO="${CS2_AUTOCLIP_AUDIO:-default_output|default_input}"

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
GSI_SCRIPT="$SCRIPT_DIR/cs2-gsi-clipper.py"
if [[ ! -x "$GSI_SCRIPT" ]]; then
    GSI_SCRIPT="$HOME/.local/bin/cs2-gsi-clipper.py"
fi

notify_error() {
    local title="$1" body="$2"
    [[ "$NOTIFY" == "1" ]] || return 0
    command -v notify-send >/dev/null 2>&1 || return 0
    env -u LD_PRELOAD -u LD_LIBRARY_PATH notify-send \
        -u critical \
        -a "CS2 AutoClip" \
        -h "string:x-canonical-private-synchronous:cs2-autoclip-health" \
        "$title" "$body" >/dev/null 2>&1 || true
}

mkdir -p "$CLIP_DIR" "$LOG_DIR"
rm -f "$IPC_SOCK"

if ! command -v gpu-screen-recorder >/dev/null 2>&1; then
    printf '[%s] WARNING: gpu-screen-recorder not found in PATH; launching CS2 without auto-clipping.\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" >>"$LOG_DIR/gsr.log"
    notify_error "Auto-clipping disabled" "gpu-screen-recorder was not found in PATH. CS2 launched without recording."
    exec "$@"
fi

# Strip Steam's LD_PRELOAD / LD_LIBRARY_PATH so system binaries do not load Steam's overlay/runtime libs.
env -u LD_PRELOAD -u LD_LIBRARY_PATH gpu-screen-recorder \
    -w "$MONITOR" \
    -f "$FPS" \
    -c mp4 \
    -q "$QUALITY" \
    -ac "$AUDIO_CODEC" \
    -r "$REPLAY_SECONDS" \
    -a "$AUDIO" \
    -v no \
    -ipc "$IPC_SOCK" \
    -o "$CLIP_DIR" \
    >"$LOG_DIR/gsr.log" 2>&1 &
GSR_PID=$!

env -u LD_PRELOAD -u LD_LIBRARY_PATH \
    CS2_AUTOCLIP_GSR_PID="$GSR_PID" \
    CS2_AUTOCLIP_IPC_SOCK="$IPC_SOCK" \
    CS2_AUTOCLIP_REPLAY_SEC="$REPLAY_SECONDS" \
    CS2_AUTOCLIP_DM="$CLIP_DEATHMATCH" \
    CS2_AUTOCLIP_CLIP_DIR="$CLIP_DIR" \
    CS2_AUTOCLIP_MAX_GB="$MAX_CLIP_DIR_GB" \
    CS2_AUTOCLIP_DEATHS="$CLIP_DEATHS" \
    CS2_AUTOCLIP_DEFUSES="$CLIP_DEFUSES" \
    CS2_AUTOCLIP_CLUTCHES="$CLIP_CLUTCHES" \
    CS2_AUTOCLIP_NOTIFY="$NOTIFY" \
    "$GSI_SCRIPT" \
    >"$LOG_DIR/gsi.log" 2>&1 &
GSI_PID=$!

(
    sleep "${CS2_AUTOCLIP_HEALTH_WAIT:-2}" &
    spid=$!
    trap 'kill "$spid" 2>/dev/null || true; exit 0' TERM INT
    wait "$spid" 2>/dev/null || exit 0
    if ! kill -0 "$GSR_PID" 2>/dev/null; then
        notify_error "Clipper failed to start" "gpu-screen-recorder exited unexpectedly. Check $LOG_DIR/gsr.log"
    elif ! kill -0 "$GSI_PID" 2>/dev/null; then
        notify_error "Clipper failed to start" "cs2-gsi-clipper.py exited unexpectedly. Check $LOG_DIR/gsi.log"
    fi
) &
HEALTH_PID=$!

cleanup() {
    if [[ -n "${HEALTH_PID:-}" ]]; then
        kill -SIGTERM "$HEALTH_PID" 2>/dev/null || true
        wait "$HEALTH_PID" 2>/dev/null || true
    fi
    kill -SIGINT "$GSR_PID" 2>/dev/null || true
    kill -SIGTERM "$GSI_PID" 2>/dev/null || true
    wait "$GSR_PID" "$GSI_PID" 2>/dev/null || true
    rm -f "$IPC_SOCK"
}
trap cleanup EXIT INT TERM

# Do not use `exec` here so the EXIT trap cleans up background processes when CS2 exits.
"$@"
