#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 ]]; then
    echo "Usage: $0 <command...>" >&2
    echo "Example (Steam Launch Options): $0 %command%" >&2
    exit 1
fi

# --- Configuration (override via environment variables if desired) ---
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

mkdir -p "$CLIP_DIR" "$LOG_DIR"
rm -f "$IPC_SOCK"

if ! command -v gpu-screen-recorder >/dev/null 2>&1; then
    printf '[%s] WARNING: gpu-screen-recorder not found in PATH; launching CS2 without auto-clipping.\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" >>"$LOG_DIR/gsr.log"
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
    "$GSI_SCRIPT" \
    >"$LOG_DIR/gsi.log" 2>&1 &
GSI_PID=$!

cleanup() {
    kill -SIGINT "$GSR_PID" 2>/dev/null || true
    kill -SIGTERM "$GSI_PID" 2>/dev/null || true
    wait "$GSR_PID" "$GSI_PID" 2>/dev/null || true
    rm -f "$IPC_SOCK"
}
trap cleanup EXIT INT TERM

# Do not use `exec` here so the EXIT trap cleans up background processes when CS2 exits.
"$@"
