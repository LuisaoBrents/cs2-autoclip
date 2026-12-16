# CS2 AutoClip (`cs2-autoclip`)

Automatic highlight clipper for **Counter-Strike 2** on **Linux (Wayland & X11)** powered by CS2 Game State Integration (GSI) and [GPU Screen Recorder](https://git.dec05eba.com/gpu-screen-recorder/about/).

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

- **Automatic Multi-Kill Detection**: Triggers on `>= 2` kills in a round (configurable via `CS2_AUTOCLIP_MIN_KILLS`) with a post-kill debounce (`3s` default) so rapid multi-kills land in a single clip.
- **Clutch / Alive MVP Detection**: Automatically clips rounds where you win while alive and earn the round MVP (enabled by default).
- **Optional Triggers**: Configurable support for **Deathmatch streaks** (`CS2_AUTOCLIP_DM`), **bomb defuses** verified by objective score/MVP gain (`CS2_AUTOCLIP_DEFUSES`), **deaths** (`CS2_AUTOCLIP_DEATHS`), and **warmup** (`CS2_AUTOCLIP_WARMUP`).
- **Manual Hotkey Endpoint**: Send `POST http://127.0.0.1:41234/manual` at any moment to save the current replay buffer tagged with map and round metadata.
- **Smart Clip Superseding**: If you get a `2K` clip and then turn it into a `3K` or `MVP` within the same replay buffer window (`REPLAY_SECONDS - 3s` margin), the partial clip is automatically replaced so you don't keep redundant duplicates.
- **Rich Filename Metadata**: Clips are automatically renamed using timestamp, map, round/DM mode, kill count (`ACE` on 5K+), event type, headshot count, and up to 3 active weapons used.
- **Automatic Storage Quota Pruning**: Caps `~/Videos/CS2-Clips` at `20 GB` by default (`CS2_AUTOCLIP_MAX_GB`), deleting the oldest `.mp4` files automatically when exceeded.
- **Steam Runtime Isolation & Clean Shutdown**: Unsets Steam's `LD_PRELOAD` and `LD_LIBRARY_PATH` when launching system tools, and traps `EXIT`/`INT`/`TERM` so background recorder processes terminate cleanly when CS2 closes.
- **Zero External Python Dependencies**: Uses only the Python 3 standard library.

---

## Requirements

- **OS**: Linux (Wayland or X11)
- **Recorder**: [`gpu-screen-recorder`](https://git.dec05eba.com/gpu-screen-recorder/about/) (must support `-ipc`, `-r` replay buffer, and `screen` / monitor capture)
- **Python**: Python 3.10+
- **Optional**:
  - `notify-send` (`libnotify`) for desktop toast notifications
  - `curl` for triggering the `/manual` clip endpoint from a global desktop shortcut

---

## Quickstart & How to Reproduce

### Option A: Automated Install (`install.sh`)

1. Clone or copy this repository:
   ```bash
   git clone <your-repo-url> ~/Projects/cs2-autoclip
   cd ~/Projects/cs2-autoclip
   ```

2. Run the installer:
   ```bash
   ./install.sh
   ```
   Useful flags:
   - `--copy`: Copy scripts into `~/.local/bin` instead of symlinking (default is symlinking).
   - `--cs2-cfg-dir <path>`: Specify your CS2 `game/csgo/cfg` directory if Steam is installed in a custom library path.
   - `--install-hotkey-entry`: Also install `config/cs2-autoclip-manual.desktop` into `~/.local/share/applications/` for KDE Plasma global command shortcuts.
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
4. *(Optional)* **Bind a manual clip hotkey**:
   - **KDE Plasma**: Run `./install.sh --install-hotkey-entry` (or copy `config/cs2-autoclip-manual.desktop` to `~/.local/share/applications/`), then assign a shortcut to **Save CS2 Clip** in **System Settings -> Keyboard -> Shortcuts**.
   - **GNOME / Sway / Hyprland / i3**: Bind any key combination to run:
     ```bash
     curl -s -X POST http://127.0.0.1:41234/manual
     ```

---

## Configuration

All settings can be overridden via environment variables (for example, right in Steam Launch Options before `cs2-autoclip.sh`, or in the top section of `cs2-autoclip.sh`).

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

Weapon tokens strip `weapon_` and normalize long names (`m4a1_silencer` -> `m4a1s`, `usp_silencer` -> `usps`, `cz75a` -> `cz75`), keeping up to 3 distinct weapons per highlight.

Examples of generated filenames:
- `2026-12-14_19-49-17_de_dust2_R02_3K_MVP_2HS_xm1014-deagle.mp4`
- `2026-12-04_16-41-01_de_nuke_R05_3K_3HS_awp-knife_css.mp4`
- `2026-12-14_20-01-35_de_dust2_R12_1K_MVP_1HS_deagle.mp4`
- `2026-12-14_21-10-05_de_mirage_R08_MANUAL.mp4`

---

## Logs & Troubleshooting

Logs are written to `~/.local/state/cs2-autoclip/`:
- `gsr.log`: Output from `gpu-screen-recorder` (GPU/DRM device selection, encoder messages, warnings).
- `gsi.log`: Startup config summary, saved clip paths, superseded clips, pruned clips, and IPC errors.

### Quick Checks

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
- **GSI not firing**: Ensure `gamestate_integration_autoclip.cfg` is inside `game/csgo/cfg/` (not the legacy `csgo/cfg/` folder) and uses port `41234`.
- **Running unit tests**:
  ```bash
  python3 -m unittest discover -s tests -v
  ```

---

## Project Structure

```text
cs2-autoclip/
├── cs2-autoclip.sh                         # Steam launch wrapper managing GSR + GSI lifecycle
├── cs2-gsi-clipper.py                      # HTTP GSI listener, IPC client, renamer, and pruner
├── install.sh                              # Automated installer / uninstaller
├── config/
│   ├── gamestate_integration_autoclip.cfg  # CS2 Game State Integration config
│   └── cs2-autoclip-manual.desktop         # Optional KDE global shortcut entry for /manual
├── tests/
│   └── test_gsi_clipper.py                 # Unit & local IPC/HTTP integration tests
├── LICENSE
├── .gitignore
└── README.md
```
