# CS2 AutoClip (`cs2-autoclip`)

Outplayed-style, hands-free highlight clipper for **Counter-Strike 2** natively on **Linux (Wayland & X11)** powered by CS2 Game State Integration (GSI) and [GPU Screen Recorder](https://git.dec05eba.com/gpu-screen-recorder/about/). *(Tested on Arch/CachyOS with KDE Plasma Wayland + NVIDIA; works across Linux Wayland and X11 setups supported by `gpu-screen-recorder`.)*

[![CI](https://github.com/LuisaoBrents/cs2-autoclip/actions/workflows/ci.yml/badge.svg)](https://github.com/LuisaoBrents/cs2-autoclip/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Platform](https://img.shields.io/badge/Platform-Linux%20(Wayland%20%2F%20X11)-FCC624?logo=linux&logoColor=black)](https://kernel.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

---

## Overview

**CS2 AutoClip** wraps your Counter-Strike 2 launch in Steam to run a hardware-accelerated replay buffer (`gpu-screen-recorder`) alongside a lightweight, zero-dependency Python GSI listener (`cs2-gsi-clipper.py`).

Instead of manually pressing a hotkey after every good round—or forgetting to clip at all—CS2 streams real-time match telemetry to `127.0.0.1:41234`. When you get a multi-kill, clutch/alive MVP round win, bomb defuse, or press your manual clip hotkey, the listener tells `gpu-screen-recorder` over its Unix IPC socket to save the replay buffer, renames the resulting `.mp4` with rich match metadata, replaces earlier partial clips from the same highlight window, enforces a configurable disk space cap, and sends a desktop notification.

---

## Architecture

```mermaid
flowchart LR
    Steam["Steam Launch Options<br/>cs2-autoclip.sh %command%"] --> Wrapper["cs2-autoclip.sh<br/>(unsets Steam LD_PRELOAD/LD_LIBRARY_PATH)"]
    Wrapper -->|Starts & traps cleanup| GSR["gpu-screen-recorder<br/>(rolling 30s MP4/AAC replay buffer)"]
    Wrapper -->|Starts| GSI["cs2-gsi-clipper.py<br/>HTTP server 127.0.0.1:41234"]
    Wrapper -->|Executes| CS2["Counter-Strike 2"]
    CS2 -->|GSI JSON POST| GSI
    Hotkey["Global Hotkey<br/>POST /manual"] -->|HTTP POST| GSI
    GSI -->|Unix IPC socket: save-replay<br/>(SIGUSR1 fallback)| GSR
    GSR -->|Writes .mp4| Clips["~/Videos/CS2-Clips/<br/>metadata-named & pruned"]
    GSI -->|Renames, supersedes, prunes| Clips
    GSI -->|notify-send| Notify["Desktop Notification"]
```

---

## Key Features

- **Zero Disk Wear While Idling**: `gpu-screen-recorder` keeps the rolling 30-second replay buffer in memory using hardware video encoding (NVENC / VAAPI / AMF) and only writes to disk when a highlight is triggered (`-v no` also suppresses per-second FPS spam in `gsr.log`).
- **Automatic Multi-Kill Detection**: Triggers on `>= 2` kills in a round (configurable via `CS2_AUTOCLIP_MIN_KILLS`) with a post-kill debounce (`3s` default) so rapid multi-kills land in a single clip.
- **Accurate Quick-Switch Weapon Attribution**: Tracks weapon `ammo_clip` changes across GSI ticks so quick-switching to a knife or pistol right after an AWP/USP kill still tags the actual weapon used (genuine knife kills normalize cleanly to `knife`).
- **Clutch / Alive MVP Detection & In-Place Tagging**: Automatically clips rounds where you win while alive and earn the round MVP (enabled by default). If a multi-kill clip was already saved for that round and no new kills occurred, the existing file is renamed in-place to include `_MVP` instead of saving a duplicate post-round clip. *(Note: Valve omits `allplayers` in live CS2 GSI payloads, so `CLIP_CLUTCHES` uses live round-win MVP while alive rather than exact 1vX enemy counts.)*
- **Spectator & Warmup Safe**: Ignores teammates while spectating (`player.steamid != provider.steamid`) and skips warmup (`map.phase == "warmup"`) by default.
- **Optional Triggers**: Configurable support for **Deathmatch streaks** (`CS2_AUTOCLIP_DM`, disabled by default so long DM sessions don't fill your drive), **bomb defuses** verified by objective score/MVP gain (`CS2_AUTOCLIP_DEFUSES`), **deaths** (`CS2_AUTOCLIP_DEATHS`), and **warmup** (`CS2_AUTOCLIP_WARMUP`).
- **Manual Hotkey Endpoint**: Send `POST http://127.0.0.1:41234/manual` at any moment to save the current replay buffer tagged with map and round metadata (works in Deathmatch too).
- **Smart Per-Clip Superseding**: If a `2K` clip is followed shortly by a `3K`/`4K`/`ACE` (or `DEFUSE`/`MVP`) in the same round or DM streak and the earlier clip's kills still fit inside the new clip's replay buffer (`REPLAY_SECONDS - 3s` lead-in margin), the earlier partial clip is automatically deleted so only the upgraded clip remains; if earlier kills fall outside the buffer, both clips are preserved.
- **Rich Filename Metadata**: Clips are automatically renamed using timestamp, map, round/DM mode, kill count (`ACE` on 5K+), event type, headshot count, and up to 3 active weapons used.
- **Automatic Storage Quota Pruning**: Checks `~/Videos/CS2-Clips` at startup and after every save, deleting the oldest `.mp4` files automatically when total size exceeds `20 GB` by default (`CS2_AUTOCLIP_MAX_GB`).
- **Non-Stacking Notifications & Startup Health Check**: Uses synchronous desktop notifications (`-t 3000`) so rapid clip upgrades replace rather than stack over your HUD, and alerts immediately via `notify-send` if `gpu-screen-recorder` or `cs2-gsi-clipper.py` exits on launch.
- **Steam Runtime Isolation & Clean Shutdown**: Unsets Steam's `LD_PRELOAD` and `LD_LIBRARY_PATH` when launching system tools, traps `EXIT`/`INT`/`TERM` so background recorder processes terminate cleanly when CS2 closes, and launches CS2 normally with a logged warning if `gpu-screen-recorder` is missing.
- **Zero External Python Dependencies**: Uses only the Python 3 standard library.

---

## Requirements

- **OS**: Linux (Wayland or X11)
- **Recorder**: [`gpu-screen-recorder`](https://git.dec05eba.com/gpu-screen-recorder/about/) (must support `-ipc`, `-r` replay buffer, and `screen` / monitor capture). On Arch / CachyOS:
  ```bash
  sudo pacman -S gpu-screen-recorder
  ```
  *(Optional: `gpu-screen-recorder-notification` if you also want ShadowPlay-style on-screen overlays in addition to standard desktop notifications.)*
- **Python**: Python 3.10+
- **Optional**:
  - `notify-send` (`libnotify`) for desktop toast notifications
  - `curl` for triggering the `/manual` clip endpoint from a global desktop shortcut

---

## Quickstart & How to Reproduce

### Option A: Automated Install (`install.sh`)

1. Clone this repository:
   ```bash
   git clone https://github.com/LuisaoBrents/cs2-autoclip.git ~/Projects/cs2-autoclip
   cd ~/Projects/cs2-autoclip
   ```

2. Run the installer (auto-detects default Steam paths as well as secondary Steam libraries via `libraryfolders.vdf`):
   ```bash
   ./install.sh
   ```
   Useful flags:
   - `--copy`: Copy scripts into `~/.local/bin` instead of symlinking (default is symlinking).
   - `--cs2-cfg-dir <path>`: Specify your CS2 `game/csgo/cfg` directory if Steam is installed in a custom library path.
   - `--install-hotkey-entry`: Also install `config/cs2-autoclip-manual.desktop` into `~/.local/share/applications/` for KDE Plasma global command shortcuts.
   - `--check`: Run the built-in health doctor (checks `gpu-screen-recorder -ipc`, KMS capabilities, Python 3.10+, scripts, GSI config, and Steam Launch Options) without modifying files.
   - `--uninstall`: Remove installed scripts, GSI config, and desktop hotkey entry.

3. Set CS2 Launch Options in Steam:
   Open **Steam -> Counter-Strike 2 -> Properties -> General -> Launch Options** and set:
   ```text
   /home/<USER>/.local/bin/cs2-autoclip.sh %command%
   ```
   *(Replace `/home/<USER>` with your home directory, or use `$HOME/.local/bin/cs2-autoclip.sh %command%` if your environment expands `$HOME`, though Steam Launch Options typically work best with an explicit absolute path.)*

   If you use additional wrappers (such as `game-performance` or `gamemoderun`), place them **after** `cs2-autoclip.sh`:
   ```text
   /home/<USER>/.local/bin/cs2-autoclip.sh game-performance %command% -novid
   ```

   **Notes on Steam Launch Options:**
   - The installer does not edit Steam's `localconfig.vdf` automatically because Steam can overwrite it while running or during Steam Cloud sync.
   - Inside `cs2-autoclip.sh`, `env -u LD_PRELOAD -u LD_LIBRARY_PATH` isolates `gpu-screen-recorder` and `cs2-gsi-clipper.py` from Steam's overlay/runtime libraries while keeping the full Steam environment for CS2. A single harmless `ld.so` `ELFCLASS32` warning (`gameoverlayrenderer.so`) may appear on line 1 of `gsr.log` and `gsi.log` because `/usr/bin/env` starts before unsetting `LD_PRELOAD`.

### Option B: Manual Reproduction

If you want to set everything up manually without `install.sh`:

1. **Install the scripts** into `~/.local/bin/` (make sure both are executable with `chmod +x`):
   - `cs2-autoclip.sh` -> `~/.local/bin/cs2-autoclip.sh`
   - `cs2-gsi-clipper.py` -> `~/.local/bin/cs2-gsi-clipper.py`
2. **Install the CS2 GSI config** by copying `config/gamestate_integration_autoclip.cfg` to your CS2 `cfg` directory:
   ```text
   <SteamLibrary>/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/gamestate_integration_autoclip.cfg
   ```
   Common default paths:
   - Native Steam: `~/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
   - Legacy `~/.steam`: `~/.steam/steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
   - Flatpak Steam: `~/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
3. **Configure Steam Launch Options** for Counter-Strike 2 as shown above.
4. *(Optional)* **Bind a manual clip hotkey** (e.g. `Shift+F12`):
   - **KDE Plasma**:
     - Run `./install.sh --install-hotkey-entry` (or copy `config/cs2-autoclip-manual.desktop` to `~/.local/share/applications/`), then assign a shortcut to **Save CS2 Clip** in **System Settings -> Keyboard -> Shortcuts**.
     - Or go to **System Settings -> Keyboard -> Shortcuts -> Add New -> Command or Script...** and bind your shortcut to:
       ```bash
       curl -s -X POST http://127.0.0.1:41234/manual
       ```
   - **GNOME / Sway / Hyprland / i3**: Bind any key combination to run `curl -s -X POST http://127.0.0.1:41234/manual`.
   - **Direct GSR fallback** *(works even without the Python GSI listener, saves as `Replay_YYYY-MM-DD_HH-MM-SS.mp4`)*:
     ```bash
     pkill -SIGUSR1 -f "(^|/)gpu-screen-recorder"
     ```

---

## Configuration

The recommended way to customize settings—without modifying tracked scripts or cluttering Steam Launch Options—is via a user config file at `~/.config/cs2-autoclip/config.env`:

```bash
mkdir -p ~/.config/cs2-autoclip
cp config/config.env.example ~/.config/cs2-autoclip/config.env
```

Explicit environment variables (e.g. set right before `cs2-autoclip.sh` in Steam Launch Options) always override values in `config.env`.

### Wrapper & Recorder Settings (`cs2-autoclip.sh`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CS2_AUTOCLIP_CLIP_DIR` | `$HOME/Videos/CS2-Clips` | Directory where `.mp4` clips are saved. |
| `CS2_AUTOCLIP_LOG_DIR` | `$HOME/.local/state/cs2-autoclip` | Directory for `gsr.log` and `gsi.log`. |
| `CS2_AUTOCLIP_REPLAY_SEC` | `30` | Rolling replay buffer duration in seconds. |
| `CS2_AUTOCLIP_FPS` | `60` | Recording frame rate. |
| `CS2_AUTOCLIP_QUALITY` | `high` | `gpu-screen-recorder` quality preset (`high`, `very_high`, etc.). |
| `CS2_AUTOCLIP_AUDIO_CODEC` | `aac` | Audio codec (`aac` works across Discord, WhatsApp, iOS, Safari, and desktop). |
| `CS2_AUTOCLIP_MONITOR` | `screen` | Capture target (`screen` or output name from `gpu-screen-recorder --list-capture-options`). |
| `CS2_AUTOCLIP_AUDIO` | `default_output\|default_input` | Audio sources passed to `-a`. Remove `\|default_input` to exclude mic. |
| `CS2_AUTOCLIP_MAX_GB` | `20` | Max total size of `CLIP_DIR` in GB (`0` = unlimited). |
| `CS2_AUTOCLIP_NOTIFY` | `1` | Set to `0` to disable desktop notifications. |

### GSI Trigger Settings (`cs2-gsi-clipper.py`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CS2_AUTOCLIP_PORT` | `41234` | Local HTTP port for CS2 GSI and `/manual` (must match `gamestate_integration_autoclip.cfg`). |
| `CS2_AUTOCLIP_MIN_KILLS` | `2` | Minimum kills in a round (or DM streak) to auto-clip (`1` = every kill, `2` = 2K+). |
| `CS2_AUTOCLIP_DELAY` | `3` | Seconds to wait after a kill before saving so multi-kills land in one clip. |
| `CS2_AUTOCLIP_DEATH_DELAY` | `1.5` | Seconds to wait after dying before saving a death clip. |
| `CS2_AUTOCLIP_DM` | `0` | Set to `1` to enable Deathmatch kill-streak auto-clipping. |
| `CS2_AUTOCLIP_DM_WINDOW` | `10` | Max seconds between consecutive kills in a Deathmatch streak. |
| `CS2_AUTOCLIP_WARMUP` | `0` | Set to `1` to also auto-clip during warmup. |
| `CS2_AUTOCLIP_DEATHS` | `0` | Set to `1` to auto-clip deaths (when the round did not already qualify for a multi-kill). |
| `CS2_AUTOCLIP_DEFUSES` | `0` | Set to `1` to auto-clip your own bomb defuses. |
| `CS2_AUTOCLIP_CLUTCHES` | `1` | Set to `0` to disable alive round-win MVP/clutch clips. |
| `CS2_AUTOCLIP_NOTIFY_MS` | `3000` | Desktop notification auto-dismiss timeout in milliseconds. |
| `CS2_AUTOCLIP_MAX_BYTES` | *(unset)* | Exact byte limit for `CLIP_DIR` (overrides `CS2_AUTOCLIP_MAX_GB` when set). |

Example Steam Launch Options overriding defaults (e.g. 45s replay buffer, 3K+ threshold, no microphone):
```text
CS2_AUTOCLIP_REPLAY_SEC=45 CS2_AUTOCLIP_MIN_KILLS=3 CS2_AUTOCLIP_AUDIO=default_output /home/<USER>/.local/bin/cs2-autoclip.sh %command%
```

---

## Clip Naming Convention

Saved clips are renamed automatically using the following pattern:

```text
<YYYY-MM-DD_HH-MM-SS>_<map>_<RXX|DM>_[MANUAL|<n>K_[ACE]_[EVENT]_[mHS]_[weapons]].mp4
```

Weapon tokens strip `weapon_` and normalize long names (`m4a1_silencer` -> `m4a1s`, `usp_silencer` -> `usps`, `cz75a` -> `cz75`, and `knife_*`/`bayonet` -> `knife`), keeping up to 3 distinct weapons per highlight.

Examples of generated filenames across all trigger types:
- **Round highlight:** `2026-12-14_19-49-17_de_dust2_R02_3K_MVP_2HS_xm1014-deagle.mp4`
- **Ace round:** `2026-11-25_23-05-44_de_inferno_R07_5K_ACE_3HS_m4a1s-deagle.mp4`
- **Clutch / alive MVP round win:** `2026-12-14_20-01-35_de_dust2_R12_1K_MVP_1HS_deagle.mp4`
- **Bomb defuse (when enabled):** `2026-11-25_23-10-05_de_ancient_R09_DEFUSE.mp4`
- **Death clip (when enabled):** `2026-11-25_23-08-12_de_mirage_R03_1K_DEATH_ak47.mp4`
- **Deathmatch streak (when enabled):** `2026-11-25_23-12-01_de_dust2_DM_3K_1HS_awp.mp4`
- **Manual hotkey (`/manual`):** `2026-12-14_21-10-05_de_mirage_R08_MANUAL.mp4`

---

## Logs & Troubleshooting

Logs are written to `~/.local/state/cs2-autoclip/`:
- `gsr.log`: Output from `gpu-screen-recorder` (GPU/DRM device selection, encoder messages, warnings).
- `gsi.log`: Startup config summary, saved clip paths, superseded clips, pruned clips, and IPC errors.

### Quick In-Game Test

1. Launch CS2 from Steam.
2. Start **Practice with Bots** (Competitive or Casual mode; Deathmatch auto-clipping is off by default unless `CS2_AUTOCLIP_DM=1`) and get a `2K` (or temporarily launch with `CS2_AUTOCLIP_MIN_KILLS=1`).
3. Wait 3 seconds—you should receive a **CS2 AutoClip** desktop notification and find a metadata-named `.mp4` inside `~/Videos/CS2-Clips/`.

### Quick Checks

- **Run the built-in health doctor**:
  ```bash
  ./install.sh --check
  ```
- **Verify capture options** (especially on multi-monitor setups):
  ```bash
  gpu-screen-recorder --list-capture-options
  ```
- **Verify audio sources**:
  ```bash
  gpu-screen-recorder --list-audio-devices
  ```
- **Test manual clip saving while CS2 is running**:
  ```bash
  curl -i -X POST http://127.0.0.1:41234/manual
  ```
- **KMS/DRM permission errors on Wayland**: If `gsr.log` reports a KMS/DRM permission error, grant `CAP_SYS_ADMIN` to `gsr-kms-server`:
  ```bash
  sudo setcap cap_sys_admin+ep /usr/bin/gsr-kms-server
  ```
- **Flatpak Steam note**: If you run Steam via Flatpak, CS2 runs inside the Flatpak sandbox while `cs2-autoclip.sh` runs inside the Steam container; ensure `gpu-screen-recorder` is accessible (or run native Steam).
- **GSI not firing**: Ensure `gamestate_integration_autoclip.cfg` is inside `game/csgo/cfg/` (not the legacy `csgo/cfg/` folder) and uses port `41234`.
- **Running unit tests**:
  ```bash
  python3 -m unittest discover -s tests -v
  ```

### How to Disable or Uninstall

- **Temporarily disable**: Remove `/home/<USER>/.local/bin/cs2-autoclip.sh` from your CS2 Steam Launch Options (keeping `%command%` and any other flags/wrappers).
- **Fully uninstall**: Run `./install.sh --uninstall` from the repository directory and remove `cs2-autoclip.sh` from your CS2 Steam Launch Options.

---

## Project Structure

```text
cs2-autoclip/
├── .github/workflows/
│   └── ci.yml                              # GitHub Actions syntax, lint, and test workflow
├── cs2-autoclip.sh                         # Steam launch wrapper managing GSR + GSI lifecycle
├── cs2-gsi-clipper.py                      # HTTP GSI listener, IPC client, renamer, and pruner
├── install.sh                              # Automated installer / uninstaller
├── config/
│   ├── config.env.example                  # Sample user config (~/.config/cs2-autoclip/config.env)
│   ├── gamestate_integration_autoclip.cfg  # CS2 Game State Integration config
│   └── cs2-autoclip-manual.desktop         # Optional KDE global shortcut entry for /manual
├── tests/
│   └── test_gsi_clipper.py                 # Unit & local IPC/HTTP integration tests
├── LICENSE
├── .gitignore
└── README.md
```
