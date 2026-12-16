#!/usr/bin/env python3
"""CS2 Game State Integration (GSI) listener that triggers, renames, and prunes gpu-screen-recorder clips."""

import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("CS2_AUTOCLIP_PORT", "41234"))

# --- Settings (can be overridden via environment variables) ---
MIN_KILLS_IN_ROUND = int(os.environ.get("CS2_AUTOCLIP_MIN_KILLS", "2"))  # 1 = every kill, 2 = 2K+, 3 = 3K+
POST_KILL_DELAY_SEC = float(os.environ.get("CS2_AUTOCLIP_DELAY", "3"))  # Wait so multi-kills land in one clip
DEATH_DELAY_SEC = float(os.environ.get("CS2_AUTOCLIP_DEATH_DELAY", "1.5"))  # Wait briefly after dying
DM_STREAK_WINDOW_SEC = float(os.environ.get("CS2_AUTOCLIP_DM_WINDOW", "10"))  # Max gap between DM kills in a streak
CLIP_WARMUP = os.environ.get("CS2_AUTOCLIP_WARMUP", "0") == "1"  # Set to "1" to also clip warmup kills
CLIP_DEATHMATCH = os.environ.get("CS2_AUTOCLIP_DM", "0") == "1"  # Set to "1" to auto-clip Deathmatch streaks
CLIP_DEATHS = os.environ.get("CS2_AUTOCLIP_DEATHS", "0") == "1"  # Set to "1" to enable death clips
CLIP_DEFUSES = os.environ.get("CS2_AUTOCLIP_DEFUSES", "0") == "1"  # Set to "1" to enable bomb defuse clips
CLIP_CLUTCHES = os.environ.get("CS2_AUTOCLIP_CLUTCHES", "1") == "1"  # Set to "0" to disable alive MVP/clutch clips
NOTIFY_ENABLED = os.environ.get("CS2_AUTOCLIP_NOTIFY", "1") == "1"
NOTIFY_TIMEOUT_MS = int(os.environ.get("CS2_AUTOCLIP_NOTIFY_MS", "3000"))
REPLAY_SECONDS = float(os.environ.get("CS2_AUTOCLIP_REPLAY_SEC", "30"))
SUPERSEDE_MARGIN_SEC = 3.0  # Keep >=3s lead-in before first kill when superseding an earlier clip
QUICK_SWITCH_WINDOW_SEC = 1.0  # Attribute quick-switch kills to recently fired/held gun
IPC_SOCK = os.environ.get("CS2_AUTOCLIP_IPC_SOCK", "").strip() or None

CLIP_DIR = Path(os.environ.get("CS2_AUTOCLIP_CLIP_DIR", str(Path.home() / "Videos" / "CS2-Clips")))
MAX_CLIP_DIR_GB = float(os.environ.get("CS2_AUTOCLIP_MAX_GB", "20"))


def _parse_max_bytes() -> int:
    raw = os.environ.get("CS2_AUTOCLIP_MAX_BYTES", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return max(0, int(MAX_CLIP_DIR_GB * 1024 * 1024 * 1024))


MAX_CLIP_DIR_BYTES = _parse_max_bytes()

WEAPON_ALIASES = {
    "m4a1_silencer": "m4a1s",
    "usp_silencer": "usps",
    "cz75a": "cz75",
}
NON_GUN_ACTIVE = {"knife", "c4"}


def _parse_gsr_pid() -> int | None:
    raw = os.environ.get("CS2_AUTOCLIP_GSR_PID", "").strip()
    if not raw:
        return None
    try:
        pid = int(raw)
        return pid if pid > 0 else None
    except ValueError:
        return None


GSR_PID = _parse_gsr_pid()

state_lock = threading.Lock()
save_lock = threading.Lock()
ipc_seq = 0
session_seq = 0

current_map_name: str | None = None
current_map_mode: str | None = None
current_round_num: int | None = None

last_round_kills = 0
last_round_killhs = 0
highlight_weapons: list[str] = []
round_session_id = 0
round_first_kill_ts: float | None = None
round_kill_timestamps: list[float] = []
round_death_clipped = False
round_defuse_clipped = False
round_mvp_clipped = False
round_bomb_defused_base_score: int | None = None
round_bomb_defused_base_mvps: int | None = None

last_match_deaths: int | None = None
last_match_mvps: int | None = None
last_match_score: int | None = None
prev_health: int | None = None
prev_round_bomb: str | None = None

dm_streak_kills = 0
dm_streak_hs = 0
dm_streak_weapons: list[str] = []
dm_last_kill_ts = 0.0
dm_session_id = 0
dm_first_kill_ts: float | None = None
dm_kill_timestamps: list[float] = []

prev_weapon_ammo: dict[str, int] = {}
last_fired_weapon = ""
last_fired_ts = 0.0
last_non_knife_weapon = ""
last_non_knife_ts = 0.0

last_saved_highlight: dict | None = None
pending_timer: threading.Timer | None = None


class ReusableHTTPServer(HTTPServer):
    """HTTPServer with SO_REUSEADDR enabled for fast CS2 restarts."""

    allow_reuse_address = True


def _log(message: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] [CS2 AutoClip] {message}", flush=True)


def _sanitize_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", value)


def _normalize_weapon_name(raw_name: str) -> str:
    short = raw_name.removeprefix("weapon_")
    if short.startswith("knife") or short == "bayonet":
        return "knife"
    short = WEAPON_ALIASES.get(short, short)
    return _sanitize_token(short)


def _extract_weapon_snapshot(player: dict) -> tuple[str, dict[str, int]]:
    weapons = player.get("weapons")
    if not isinstance(weapons, dict):
        return "", {}
    active_weapon = ""
    ammo_by_weapon: dict[str, int] = {}
    for weapon in weapons.values():
        if not isinstance(weapon, dict):
            continue
        raw_name = weapon.get("name", "")
        if not isinstance(raw_name, str) or not raw_name:
            continue
        name = _normalize_weapon_name(raw_name)
        if not name:
            continue
        if weapon.get("state") == "active":
            active_weapon = name
        ammo_clip = weapon.get("ammo_clip")
        if isinstance(ammo_clip, int):
            ammo_by_weapon[name] = ammo_clip
    return active_weapon, ammo_by_weapon


def _extract_active_weapon(player: dict) -> str:
    return _extract_weapon_snapshot(player)[0]


def _resolve_kill_weapon(active_weapon: str, fired_this_tick: str, hs_delta: int, now: float) -> str:
    """Resolve the weapon responsible for a kill, accounting for quick-switching."""
    if fired_this_tick:
        return fired_this_tick
    if active_weapon and active_weapon not in NON_GUN_ACTIVE:
        return active_weapon
    if (
        last_fired_weapon
        and (now - last_fired_ts) <= QUICK_SWITCH_WINDOW_SEC
        and (last_fired_ts >= last_non_knife_ts or last_fired_weapon == last_non_knife_weapon)
    ):
        return last_fired_weapon
    if active_weapon == "knife" and hs_delta > 0 and last_non_knife_weapon:
        return last_non_knife_weapon
    if active_weapon == "knife" and last_non_knife_weapon and (now - last_non_knife_ts) <= 0.6:
        return last_non_knife_weapon
    return active_weapon


def _reset_weapon_tracking() -> None:
    global prev_weapon_ammo, last_fired_weapon, last_fired_ts
    global last_non_knife_weapon, last_non_knife_ts
    prev_weapon_ammo = {}
    last_fired_weapon = ""
    last_fired_ts = 0.0
    last_non_knife_weapon = ""
    last_non_knife_ts = 0.0


def _compute_round_num(map_info: dict, round_info: dict) -> int | None:
    raw_round = map_info.get("round")
    if not isinstance(raw_round, int):
        return None
    if round_info.get("phase") == "over" and raw_round > 0:
        return raw_round
    return raw_round + 1


def _reset_round_tracking() -> None:
    global last_round_kills, last_round_killhs, highlight_weapons
    global session_seq, round_session_id, round_first_kill_ts, round_kill_timestamps
    global round_death_clipped, round_defuse_clipped, round_mvp_clipped
    global round_bomb_defused_base_score, round_bomb_defused_base_mvps
    session_seq += 1
    round_session_id = session_seq
    round_first_kill_ts = None
    round_kill_timestamps = []
    last_round_kills = 0
    last_round_killhs = 0
    highlight_weapons = []
    round_death_clipped = False
    round_defuse_clipped = False
    round_mvp_clipped = False
    round_bomb_defused_base_score = None
    round_bomb_defused_base_mvps = None
    _reset_weapon_tracking()


def _reset_match_baselines() -> None:
    global last_match_deaths, last_match_mvps, last_match_score
    global prev_health, prev_round_bomb
    last_match_deaths = None
    last_match_mvps = None
    last_match_score = None
    prev_health = None
    prev_round_bomb = None
    _reset_weapon_tracking()


def _reset_dm_streak() -> None:
    global dm_streak_kills, dm_streak_hs, dm_streak_weapons, dm_last_kill_ts
    global session_seq, dm_session_id, dm_first_kill_ts, dm_kill_timestamps
    session_seq += 1
    dm_session_id = session_seq
    dm_first_kill_ts = None
    dm_kill_timestamps = []
    dm_streak_kills = 0
    dm_streak_hs = 0
    dm_streak_weapons = []
    dm_last_kill_ts = 0.0
    _reset_weapon_tracking()


_reset_round_tracking()
_reset_dm_streak()


def _prune_old_clips(keep_path: Path | None = None) -> None:
    """Remove oldest .mp4 clips in CLIP_DIR when total size exceeds MAX_CLIP_DIR_BYTES."""
    if MAX_CLIP_DIR_BYTES <= 0 or not CLIP_DIR.is_dir():
        return

    keep_resolved = keep_path.resolve() if keep_path is not None else None
    entries: list[tuple[float, int, Path]] = []
    total_size = 0
    for path in CLIP_DIR.glob("*.mp4"):
        if not path.is_file():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        entries.append((st.st_mtime, st.st_size, path))
        total_size += st.st_size

    if total_size <= MAX_CLIP_DIR_BYTES:
        return

    entries.sort(key=lambda item: item[0])
    for _, size, path in entries:
        if total_size <= MAX_CLIP_DIR_BYTES:
            break
        if keep_resolved is not None and path.resolve() == keep_resolved:
            continue
        try:
            path.unlink(missing_ok=True)
            total_size -= size
            _log(f"Pruned old clip {path.name} to stay within storage limit")
        except OSError as exc:
            _log(f"Failed to prune {path.name}: {exc}")


def _save_via_ipc() -> Path | None:
    global ipc_seq
    if not IPC_SOCK:
        return None

    ipc_seq += 1
    payload = json.dumps({"id": ipc_seq, "name": "save-replay"}) + "\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(15.0)
            sock.connect(IPC_SOCK)
            sock.sendall(payload.encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
        line = b"".join(chunks).decode("utf-8", errors="replace").splitlines()[0]
        resp = json.loads(line)
        if resp.get("result") == "ok" and isinstance(resp.get("data"), str):
            saved = Path(resp["data"])
            if saved.is_file():
                return saved
        _log(f"IPC save-replay failed: {resp}")
    except (OSError, IndexError, json.JSONDecodeError) as exc:
        _log(f"IPC error ({exc}); falling back to SIGUSR1")
    return None


def _trigger_gsr_signal() -> None:
    if GSR_PID is not None:
        try:
            os.kill(GSR_PID, signal.SIGUSR1)
            return
        except ProcessLookupError:
            pass
    subprocess.run(["pkill", "-SIGUSR1", "-f", "(^|/)gpu-screen-recorder"], check=False)


def _build_clip_filename(orig_path: Path, meta: dict) -> Path:
    match = re.search(r"(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})", orig_path.stem)
    ts = match.group(1) if match else time.strftime("%Y-%m-%d_%H-%M-%S")

    parts = [ts]
    map_name = _sanitize_token(meta.get("map_name") or "")
    if map_name:
        parts.append(map_name)

    is_dm = bool(meta.get("is_dm"))
    round_num = meta.get("round_num")
    if is_dm:
        parts.append("DM")
    elif isinstance(round_num, int):
        parts.append(f"R{round_num:02d}")

    if meta.get("manual"):
        parts.append("MANUAL")
    else:
        kills = int(meta.get("kills", 0))
        hs = int(meta.get("hs", 0))
        event = _sanitize_token(meta.get("event") or "")
        weapons = [_sanitize_token(w) for w in meta.get("weapons", []) if _sanitize_token(w)]
        if kills > 0:
            parts.append(f"{kills}K")
            if not is_dm and kills >= 5:
                parts.append("ACE")
        if event:
            parts.append(event)
        if hs > 0:
            parts.append(f"{hs}HS")
        if weapons:
            parts.append("-".join(weapons[:3]))

    base_stem = "_".join(part for part in parts if part)
    suffix = orig_path.suffix or ".mp4"
    dest = orig_path.with_name(f"{base_stem}{suffix}")
    counter = 2
    while dest.exists() and dest != orig_path:
        dest = orig_path.with_name(f"{base_stem}_{counter}{suffix}")
        counter += 1
    return dest


def _format_notification(meta: dict) -> str:
    loc_parts: list[str] = []
    if meta.get("map_name"):
        loc_parts.append(meta["map_name"])
    if meta.get("is_dm"):
        loc_parts.append("DM")
    elif isinstance(meta.get("round_num"), int):
        loc_parts.append(f"R{meta['round_num']:02d}")
    location = f" on {' '.join(loc_parts)}" if loc_parts else ""

    if meta.get("manual"):
        return f"Saved manual clip{location}"

    kills = int(meta.get("kills", 0))
    hs = int(meta.get("hs", 0))
    event = meta.get("event")

    if event == "DEATH":
        detail = f" ({kills}K)" if kills > 0 else ""
        return f"Saved death{detail}{location}"
    if event == "DEFUSE":
        detail = f" ({kills}K)" if kills > 0 else ""
        return f"Saved bomb defuse{detail}{location}"
    if event == "MVP":
        detail = f" ({kills}K)" if kills > 0 else ""
        return f"Saved clutch MVP{detail}{location}"

    label = f"{kills}K ACE" if (not meta.get("is_dm") and kills >= 5) else f"{kills}K"
    if hs > 0:
        label += f" ({hs}HS)"
    return f"Saved {label}{location}"


def _notify(summary: str) -> None:
    if not NOTIFY_ENABLED:
        return
    try:
        subprocess.run(
            [
                "notify-send",
                "-a",
                "CS2 AutoClip",
                "-t",
                str(max(500, NOTIFY_TIMEOUT_MS)),
                "-h",
                "string:x-canonical-private-synchronous:cs2-autoclip",
                summary,
            ],
            check=False,
        )
    except FileNotFoundError:
        pass


def save_replay(meta: dict) -> None:
    """Save replay buffer via IPC (renaming with metadata) or SIGUSR1 fallback."""
    global pending_timer, last_saved_highlight
    if not meta.get("manual"):
        with state_lock:
            if pending_timer is threading.current_thread():
                pending_timer = None

    with save_lock:
        event = meta.get("event")
        kills = int(meta.get("kills", 0))
        session_id = meta.get("session_id")
        if (
            event == "MVP"
            and not meta.get("manual")
            and last_saved_highlight is not None
            and last_saved_highlight["session_id"] == session_id
            and last_saved_highlight["kills"] == kills
            and kills >= MIN_KILLS_IN_ROUND
            and last_saved_highlight.get("event") is None
            and last_saved_highlight["path"].is_file()
        ):
            old_path = last_saved_highlight["path"]
            dest_path = _build_clip_filename(old_path, meta)
            try:
                os.replace(old_path, dest_path)
                last_saved_highlight["path"] = dest_path
                last_saved_highlight["event"] = "MVP"
                summary = _format_notification(meta)
                _notify(summary)
                _log(f"Tagged existing clip {old_path.name} -> {dest_path.name}")
                return
            except OSError as exc:
                _log(f"In-place MVP rename failed ({exc}); saving new clip")

        saved_path = _save_via_ipc()
        final_name: str | None = None
        final_path: Path | None = None
        if saved_path is not None:
            dest_path = _build_clip_filename(saved_path, meta)
            try:
                os.replace(saved_path, dest_path)
                final_path = dest_path
                final_name = dest_path.name
            except OSError as exc:
                _log(f"Rename failed ({exc}); kept {saved_path.name}")
                final_path = saved_path
                final_name = saved_path.name

            if (
                not meta.get("manual")
                and event != "DEATH"
                and final_path is not None
                and final_path.is_file()
                and final_path.stat().st_size > 0
            ):
                save_ts = time.monotonic()
                first_kill_ts = meta.get("first_kill_ts")
                kill_timestamps = meta.get("kill_timestamps") or []
                covered_ts = [ts for ts in kill_timestamps if ts >= save_ts - REPLAY_SECONDS]
                covered_first_kill_ts = min(covered_ts) if covered_ts else first_kill_ts
                max_span = max(0.0, REPLAY_SECONDS - SUPERSEDE_MARGIN_SEC)
                prev_earliest_ts = (
                    last_saved_highlight.get("covered_first_kill_ts")
                    if last_saved_highlight is not None
                    else None
                )
                can_supersede = (
                    last_saved_highlight is not None
                    and last_saved_highlight["session_id"] == session_id
                    and last_saved_highlight["path"] != final_path
                    and prev_earliest_ts is not None
                    and (save_ts - prev_earliest_ts) <= max_span
                    and (
                        kills > last_saved_highlight["kills"]
                        or (
                            kills == last_saved_highlight["kills"]
                            and event in ("DEFUSE", "MVP")
                            and last_saved_highlight.get("event") is None
                        )
                    )
                )
                if can_supersede:
                    old_path = last_saved_highlight["path"]
                    try:
                        old_path.unlink(missing_ok=True)
                        _log(f"Replaced superseded clip {old_path.name} with {final_path.name}")
                    except OSError as exc:
                        _log(f"Failed to remove superseded clip {old_path.name}: {exc}")

                last_saved_highlight = {
                    "session_id": session_id,
                    "path": final_path,
                    "kills": kills,
                    "event": event,
                    "covered_first_kill_ts": covered_first_kill_ts,
                }
        else:
            _trigger_gsr_signal()

        _prune_old_clips(keep_path=final_path)

    summary = _format_notification(meta)
    _notify(summary)
    if final_name:
        _log(f"{summary} -> {final_name}")
    else:
        _log(f"{summary} (SIGUSR1)")


def schedule_save(meta: dict, delay: float | None = None) -> None:
    """Debounce replay saves so rapid multi-kills/events land cleanly in a single clip."""
    global pending_timer
    if pending_timer is not None:
        pending_timer.cancel()
    wait_sec = POST_KILL_DELAY_SEC if delay is None else delay
    pending_timer = threading.Timer(wait_sec, save_replay, args=(meta,))
    pending_timer.daemon = True
    pending_timer.start()


class GSIHandler(BaseHTTPRequestHandler):
    """Handle JSON POST payloads from CS2 Game State Integration and /manual triggers."""

    def do_POST(self) -> None:
        global current_map_name, current_map_mode, current_round_num
        global last_round_kills, last_round_killhs, round_first_kill_ts
        global round_death_clipped, round_defuse_clipped, round_mvp_clipped
        global round_bomb_defused_base_score, round_bomb_defused_base_mvps
        global last_match_deaths, last_match_mvps, last_match_score
        global prev_health, prev_round_bomb
        global dm_streak_kills, dm_streak_hs, dm_last_kill_ts, dm_first_kill_ts
        global prev_weapon_ammo, last_fired_weapon, last_fired_ts
        global last_non_knife_weapon, last_non_knife_ts

        try:
            length = max(0, int(self.headers.get("Content-Length", 0)))
        except ValueError:
            length = 0
        body = self.rfile.read(length) if length > 0 else b""
        self.send_response(200)
        self.end_headers()

        path = self.path.split("?", 1)[0]
        if path == "/manual":
            with state_lock:
                meta = {
                    "manual": True,
                    "is_dm": current_map_mode == "deathmatch",
                    "map_name": current_map_name,
                    "round_num": current_round_num,
                    "kills": 0,
                    "hs": 0,
                    "weapons": [],
                }
            threading.Thread(target=save_replay, args=(meta,), daemon=True).start()
            return

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return

        provider_id = data.get("provider", {}).get("steamid")
        player = data.get("player", {})

        # Ignore menus and teammates while spectating
        if not provider_id or player.get("steamid") != provider_id:
            return
        if player.get("activity") != "playing":
            return

        map_info = data.get("map", {}) if isinstance(data.get("map"), dict) else {}
        round_info = data.get("round", {}) if isinstance(data.get("round"), dict) else {}
        player_state = player.get("state", {}) if isinstance(player.get("state"), dict) else {}
        match_stats = player.get("match_stats", {}) if isinstance(player.get("match_stats"), dict) else {}

        map_name = map_info.get("name") if isinstance(map_info.get("name"), str) else None
        map_mode = map_info.get("mode") if isinstance(map_info.get("mode"), str) else None
        map_phase = map_info.get("phase") if isinstance(map_info.get("phase"), str) else None
        round_phase = round_info.get("phase") if isinstance(round_info.get("phase"), str) else None
        round_bomb = round_info.get("bomb") if isinstance(round_info.get("bomb"), str) else None
        round_win_team = round_info.get("win_team") if isinstance(round_info.get("win_team"), str) else None
        player_team = player.get("team") if isinstance(player.get("team"), str) else None
        round_num = _compute_round_num(map_info, round_info)

        round_kills = player_state.get("round_kills", 0)
        round_killhs = player_state.get("round_killhs", 0)
        health = player_state.get("health")
        if not isinstance(round_kills, int):
            return
        if not isinstance(round_killhs, int):
            round_killhs = 0
        if not isinstance(health, int):
            health = None

        match_deaths = match_stats.get("deaths") if isinstance(match_stats.get("deaths"), int) else None
        match_mvps = match_stats.get("mvps") if isinstance(match_stats.get("mvps"), int) else None
        match_score = match_stats.get("score") if isinstance(match_stats.get("score"), int) else None

        active_weapon, ammo_by_weapon = _extract_weapon_snapshot(player)
        now = time.monotonic()

        with state_lock:
            if map_name and map_name != current_map_name:
                current_map_name = map_name
                _reset_round_tracking()
                _reset_dm_streak()
                _reset_match_baselines()
            if map_mode:
                current_map_mode = map_mode
            if round_num is not None:
                current_round_num = round_num

            if not CLIP_WARMUP and map_phase == "warmup":
                _reset_round_tracking()
                _reset_dm_streak()
                _reset_match_baselines()
                return

            fired_weapons = [
                w for w, ammo in ammo_by_weapon.items()
                if w in prev_weapon_ammo and ammo < prev_weapon_ammo[w]
            ]
            fired_this_tick = active_weapon if active_weapon in fired_weapons else (fired_weapons[0] if fired_weapons else "")
            if fired_this_tick:
                last_fired_weapon = fired_this_tick
                last_fired_ts = now
            prev_weapon_ammo = ammo_by_weapon
            if active_weapon and active_weapon not in NON_GUN_ACTIVE:
                last_non_knife_weapon = active_weapon
                last_non_knife_ts = now

            is_dm = current_map_mode == "deathmatch"
            if is_dm:
                if not CLIP_DEATHMATCH:
                    if dm_streak_kills or dm_first_kill_ts is not None:
                        _reset_dm_streak()
                    last_round_kills = round_kills
                    last_round_killhs = round_killhs
                    return
                if health == 0:
                    _reset_dm_streak()
                if round_kills < last_round_kills:
                    last_round_kills = round_kills
                    last_round_killhs = round_killhs
                elif round_kills > last_round_kills:
                    delta = round_kills - last_round_kills
                    hs_delta = max(0, round_killhs - last_round_killhs)
                    if now - dm_last_kill_ts > DM_STREAK_WINDOW_SEC:
                        _reset_dm_streak()
                    if dm_first_kill_ts is None:
                        dm_first_kill_ts = now
                    dm_streak_kills += delta
                    dm_streak_hs += hs_delta
                    kill_weapon = _resolve_kill_weapon(active_weapon, fired_this_tick, hs_delta, now)
                    if kill_weapon and kill_weapon not in dm_streak_weapons:
                        dm_streak_weapons.append(kill_weapon)
                    for _ in range(delta):
                        dm_kill_timestamps.append(now)
                    dm_last_kill_ts = now
                    last_round_kills = round_kills
                    last_round_killhs = round_killhs
                    if dm_streak_kills >= MIN_KILLS_IN_ROUND:
                        schedule_save(
                            {
                                "manual": False,
                                "is_dm": True,
                                "session_id": dm_session_id,
                                "first_kill_ts": dm_first_kill_ts,
                                "kill_timestamps": list(dm_kill_timestamps),
                                "map_name": current_map_name,
                                "round_num": None,
                                "kills": dm_streak_kills,
                                "hs": dm_streak_hs,
                                "weapons": list(dm_streak_weapons),
                            }
                        )
            else:
                if round_phase == "freezetime" or round_kills < last_round_kills:
                    _reset_round_tracking()
                    last_round_kills = round_kills
                    last_round_killhs = round_killhs
                else:
                    # 1. Kill tracking (runs before death/defuse/clutch checks)
                    if round_kills > last_round_kills:
                        delta = round_kills - last_round_kills
                        hs_delta = max(0, round_killhs - last_round_killhs)
                        if round_first_kill_ts is None:
                            round_first_kill_ts = now
                        kill_weapon = _resolve_kill_weapon(active_weapon, fired_this_tick, hs_delta, now)
                        if kill_weapon and kill_weapon not in highlight_weapons:
                            highlight_weapons.append(kill_weapon)
                        for _ in range(delta):
                            round_kill_timestamps.append(now)
                        last_round_kills = round_kills
                        last_round_killhs = round_killhs
                        if round_kills >= MIN_KILLS_IN_ROUND:
                            schedule_save(
                                {
                                    "manual": False,
                                    "is_dm": False,
                                    "session_id": round_session_id,
                                    "first_kill_ts": round_first_kill_ts,
                                    "kill_timestamps": list(round_kill_timestamps),
                                    "map_name": current_map_name,
                                    "round_num": current_round_num,
                                    "kills": round_kills,
                                    "hs": round_killhs,
                                    "weapons": list(highlight_weapons),
                                }
                            )

                    # 2. Death trigger (only if round hasn't already qualified for a multi-kill clip)
                    died_by_health = prev_health is not None and prev_health > 0 and health == 0
                    died_by_stats = (
                        last_match_deaths is not None
                        and match_deaths is not None
                        and match_deaths > last_match_deaths
                    )
                    if CLIP_DEATHS and not round_death_clipped and (died_by_health or died_by_stats):
                        round_death_clipped = True
                        if last_round_kills < MIN_KILLS_IN_ROUND:
                            schedule_save(
                                {
                                    "manual": False,
                                    "is_dm": False,
                                    "event": "DEATH",
                                    "session_id": round_session_id,
                                    "first_kill_ts": round_first_kill_ts or now,
                                    "map_name": current_map_name,
                                    "round_num": current_round_num,
                                    "kills": last_round_kills,
                                    "hs": last_round_killhs,
                                    "weapons": list(highlight_weapons),
                                },
                                delay=DEATH_DELAY_SEC,
                            )

                    # 3. Bomb defuse trigger (yours only, verified by +2 objective score or MVP gain)
                    if round_bomb == "defused" and prev_round_bomb != "defused":
                        round_bomb_defused_base_score = last_match_score
                        round_bomb_defused_base_mvps = last_match_mvps

                    if (
                        CLIP_DEFUSES
                        and not round_defuse_clipped
                        and round_bomb == "defused"
                        and player_team == "CT"
                        and health is not None
                        and health > 0
                    ):
                        defused_by_score = (
                            round_bomb_defused_base_score is not None
                            and match_score is not None
                            and match_score >= round_bomb_defused_base_score + 2
                        )
                        defused_by_mvp = (
                            round_bomb_defused_base_mvps is not None
                            and match_mvps is not None
                            and match_mvps > round_bomb_defused_base_mvps
                        )
                        if defused_by_score or defused_by_mvp:
                            round_defuse_clipped = True
                            round_mvp_clipped = True
                            schedule_save(
                                {
                                    "manual": False,
                                    "is_dm": False,
                                    "event": "DEFUSE",
                                    "session_id": round_session_id,
                                    "first_kill_ts": round_first_kill_ts or now,
                                    "kill_timestamps": list(round_kill_timestamps),
                                    "map_name": current_map_name,
                                    "round_num": current_round_num,
                                    "kills": last_round_kills,
                                    "hs": last_round_killhs,
                                    "weapons": list(highlight_weapons),
                                },
                                delay=min(POST_KILL_DELAY_SEC, 2.0),
                            )

                    # 4. Clutch / alive MVP round win trigger
                    if (
                        CLIP_CLUTCHES
                        and not round_mvp_clipped
                        and round_phase == "over"
                        and player_team is not None
                        and round_win_team == player_team
                        and health is not None
                        and health > 0
                        and last_match_mvps is not None
                        and match_mvps is not None
                        and match_mvps > last_match_mvps
                    ):
                        round_mvp_clipped = True
                        schedule_save(
                            {
                                "manual": False,
                                "is_dm": False,
                                "event": "MVP",
                                "session_id": round_session_id,
                                "first_kill_ts": round_first_kill_ts or now,
                                "kill_timestamps": list(round_kill_timestamps),
                                "map_name": current_map_name,
                                "round_num": current_round_num,
                                "kills": last_round_kills,
                                "hs": last_round_killhs,
                                "weapons": list(highlight_weapons),
                            },
                            delay=min(POST_KILL_DELAY_SEC, 2.0),
                        )

                prev_health = health
                prev_round_bomb = round_bomb
                if match_deaths is not None:
                    last_match_deaths = match_deaths
                if match_mvps is not None:
                    last_match_mvps = match_mvps
                if match_score is not None:
                    last_match_score = match_score

    def log_message(self, format: str, *args) -> None:
        pass


def main() -> None:
    _prune_old_clips()
    server = ReusableHTTPServer((HOST, PORT), GSIHandler)

    def _shutdown_handler(signum, frame) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _shutdown_handler)
    _log(
        f"Listening on http://{HOST}:{PORT} "
        f"(min_kills={MIN_KILLS_IN_ROUND}, delay={POST_KILL_DELAY_SEC}s, "
        f"dm={'on' if CLIP_DEATHMATCH else 'off'}, deaths={'on' if CLIP_DEATHS else 'off'}, "
        f"defuses={'on' if CLIP_DEFUSES else 'off'}, clutches={'on' if CLIP_CLUTCHES else 'off'}, "
        f"max_gb={MAX_CLIP_DIR_GB}, ipc={'on' if IPC_SOCK else 'off'})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with state_lock:
            if pending_timer is not None:
                pending_timer.cancel()
        server.server_close()
        _log("Stopped")


if __name__ == "__main__":
    main()
