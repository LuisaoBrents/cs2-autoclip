# CS2 AutoClip (`cs2-autoclip`)

Outplayed-style, hands-free highlight clipper for **Counter-Strike 2** natively on **Linux (Wayland & X11)**. Powered by CS2 Game State Integration (GSI) and [GPU Screen Recorder](https://git.dec05eba.com/gpu-screen-recorder/about/), with zero Python third-party dependencies.

[![CI](https://github.com/LuisaoBrents/cs2-autoclip/actions/workflows/ci.yml/badge.svg)](https://github.com/LuisaoBrents/cs2-autoclip/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Platform](https://img.shields.io/badge/Platform-Linux%20(Wayland%20%2F%20X11)-FCC624?logo=linux&logoColor=black)](https://kernel.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Your highlights land automatically in `~/Videos/CS2-Clips/` as ready-to-share MP4/AAC clips:

```text
2026-12-14_19-49-17_de_dust2_R02_3K_MVP_2HS_xm1014-deagle.mp4
2026-11-25_23-05-44_de_inferno_R07_5K_ACE_3HS_m4a1s-deagle.mp4
2026-12-14_21-10-05_de_mirage_R08_MANUAL.mp4
```

- **Zero disk wear while idling**: Keeps a rolling 30s hardware-encoded replay buffer in RAM/VRAM and writes to disk only when triggered.
- **Automatic highlight detection**: Clips `2K+` rounds and alive round-win MVPs by default (plus opt-in Deathmatch streaks, bomb defuses, and deaths).
- **Accurate weapon tags**: Tracks `ammo_clip` deltas across ticks so quick-switching after an AWP/USP shot won't mislabel the kill as a knife.
- **Smart deduplication**: Upgrades partial clips (`2K` → `3K` → `4K`) inside the replay window and tags round-end `_MVP` in-place instead of saving duplicate clips.
- **Self-cleaning & HUD-friendly**: Auto-prunes oldest clips past `20 GB` and uses non-stacking desktop notifications (`notify-send`).
- **Starts and stops with CS2**: Runs only while the game is open, isolates Steam's `LD_PRELOAD`, and alerts immediately if recording fails to start.

---

## Quickstart (3 Steps)

1. **Install prerequisites** (`gpu-screen-recorder` with `-ipc` support and Python 3.10+; `notify-send` and `curl` are optional):
   ```bash
   # Arch / CachyOS
   sudo pacman -S gpu-screen-recorder
   ```
   *(See [GPU Screen Recorder](https://git.dec05eba.com/gpu-screen-recorder/about/) for other distros.)*

2. **Clone and run the installer** (auto-detects default and secondary Steam libraries via `libraryfolders.vdf`, then runs `./install.sh --check` health diagnostics):
   ```bash
   git clone https://github.com/LuisaoBrents/cs2-autoclip.git ~/Projects/cs2-autoclip
   cd ~/Projects/cs2-autoclip
   ./install.sh
   ```

3. **Set CS2 Launch Options in Steam** (**Counter-Strike 2 → Properties → General → Launch Options**):
   ```text
   /home/<USER>/.local/bin/cs2-autoclip.sh %command%
   ```
   *(Place wrappers like `game-performance` or `gamemoderun` **after** `cs2-autoclip.sh`, e.g. `/home/<USER>/.local/bin/cs2-autoclip.sh game-performance %command% -novid`.)*

---

## How It Works

When Steam launches CS2, `cs2-autoclip.sh` starts `gpu-screen-recorder` (rolling 30s buffer) and `cs2-gsi-clipper.py` (`127.0.0.1:41234`), then tears both down cleanly when you exit the game.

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

## Customization & Manual Hotkey

- **Customize settings** without editing tracked scripts or cluttering Steam Launch Options:
  ```bash
  mkdir -p ~/.config/cs2-autoclip
  cp config/config.env.example ~/.config/cs2-autoclip/config.env
  ```
  Explicit environment variables (such as overrides in Steam Launch Options) always take precedence over `config.env`.

- **Manual clip hotkey** *(works in every mode, including Deathmatch)* — bind any global shortcut (e.g. `Shift+F12`) to:
  ```bash
  curl -s -X POST http://127.0.0.1:41234/manual
  ```
  *(On KDE Plasma, run `./install.sh --install-hotkey-entry` and bind **Save CS2 Clip** in **System Settings → Keyboard → Shortcuts**. Direct GSR fallback without GSI: `pkill -SIGUSR1 -f "(^|/)gpu-screen-recorder"`.)*

---

## Reference & Troubleshooting

<details>
<summary><strong>All Configuration Options (22 environment variables)</strong></summary>

#### Wrapper & Recorder (`cs2-autoclip.sh`)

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

#### GSI Listener & Triggers (`cs2-gsi-clipper.py`)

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

Example Launch Options override (45s buffer, 3K+ threshold, no microphone):

```text
CS2_AUTOCLIP_REPLAY_SEC=45 CS2_AUTOCLIP_MIN_KILLS=3 CS2_AUTOCLIP_AUDIO=default_output /home/<USER>/.local/bin/cs2-autoclip.sh %command%
```

</details>

<details>
<summary><strong>Installer Flags &amp; Manual Setup (without install.sh)</strong></summary>

#### `install.sh` Options

- `--copy`: Copy scripts to `~/.local/bin` instead of symlinking (default: symlink).
- `--cs2-cfg-dir <path>`: Manually specify CS2's `game/csgo/cfg` directory.
- `--install-hotkey-entry`: Install `config/cs2-autoclip-manual.desktop` to `~/.local/share/applications/` for KDE Plasma shortcuts.
- `--check`: Run health diagnostics without modifying any files.
- `--uninstall`: Remove installed scripts, GSI config, and desktop hotkey entry.

#### Manual Installation

1. Copy `cs2-autoclip.sh` and `cs2-gsi-clipper.py` into `~/.local/bin/` and make both executable (`chmod +x`).
2. Copy `config/gamestate_integration_autoclip.cfg` to your CS2 `game/csgo/cfg/` folder:
   - Native Steam: `~/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
   - Legacy `~/.steam`: `~/.steam/steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
   - Flatpak Steam: `~/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/`
3. Add `/home/<USER>/.local/bin/cs2-autoclip.sh %command%` to CS2 Steam Launch Options.

</details>

<details>
<summary><strong>Clip Naming Pattern &amp; All Trigger Examples</strong></summary>

```text
<YYYY-MM-DD_HH-MM-SS>_<map>_<RXX|DM>_[MANUAL|<n>K_[ACE]_[EVENT]_[mHS]_[weapons]].mp4
```

Weapon tokens strip `weapon_` and normalize long names (`m4a1_silencer` → `m4a1s`, `usp_silencer` → `usps`, `cz75a` → `cz75`, and `knife_*`/`bayonet` → `knife`), keeping up to 3 distinct weapons per highlight.

- **Round highlight:** `2026-12-14_19-49-17_de_dust2_R02_3K_MVP_2HS_xm1014-deagle.mp4`
- **Ace round:** `2026-11-25_23-05-44_de_inferno_R07_5K_ACE_3HS_m4a1s-deagle.mp4`
- **Clutch / alive MVP round win:** `2026-12-14_20-01-35_de_dust2_R12_1K_MVP_1HS_deagle.mp4`
- **Bomb defuse (when enabled):** `2026-11-25_23-10-05_de_ancient_R09_DEFUSE.mp4`
- **Death clip (when enabled):** `2026-11-25_23-08-12_de_mirage_R03_1K_DEATH_ak47.mp4`
- **Deathmatch streak (when enabled):** `2026-11-25_23-12-01_de_dust2_DM_3K_1HS_awp.mp4`
- **Manual hotkey (`/manual`):** `2026-12-14_21-10-05_de_mirage_R08_MANUAL.mp4`

</details>

<details>
<summary><strong>Testing, Logs, Troubleshooting &amp; Uninstall</strong></summary>

#### Quick In-Game Test

1. Launch CS2 from Steam and start **Practice with Bots** (Competitive or Casual; Deathmatch auto-clipping is off by default).
2. Get a `2K` (or temporarily launch with `CS2_AUTOCLIP_MIN_KILLS=1`) and wait 3 seconds for the desktop notification and `.mp4` in `~/Videos/CS2-Clips/`.

#### Diagnostics & Logs

- **Health doctor**: `./install.sh --check`
- **Logs**: `~/.local/state/cs2-autoclip/gsr.log` and `~/.local/state/cs2-autoclip/gsi.log`
- **List monitors / audio devices**: `gpu-screen-recorder --list-capture-options` / `gpu-screen-recorder --list-audio-devices`
- **Test `/manual` while CS2 is running**: `curl -i -X POST http://127.0.0.1:41234/manual`
- **Run unit tests**: `python3 -m unittest discover -s tests -v`

#### Common Issues & Design Notes

- **Wayland KMS/DRM permission errors**: Grant `CAP_SYS_ADMIN` to `gsr-kms-server`:
  ```bash
  sudo setcap cap_sys_admin+ep /usr/bin/gsr-kms-server
  ```
- **GSI not firing**: Ensure `gamestate_integration_autoclip.cfg` is inside `game/csgo/cfg/` (not legacy `csgo/cfg/`) and uses port `41234`.
- **Harmless `ELFCLASS32` warning in logs**: A single `ld.so` `gameoverlayrenderer.so` warning may appear on line 1 of `gsr.log`/`gsi.log` because `/usr/bin/env` starts before unsetting Steam's `LD_PRELOAD`.
- **Why `localconfig.vdf` is not auto-edited**: Steam can overwrite `localconfig.vdf` while running or via Steam Cloud sync, so `./install.sh --check` only inspects it read-only.
- **Why clutch detection uses alive MVP**: Valve omits `allplayers` in live CS2 GSI payloads, so `CLIP_CLUTCHES` triggers on round-win MVP while alive rather than exact 1vX enemy counts (and skips teammates while spectating via `player.steamid != provider.steamid`).
- **Flatpak Steam**: CS2 runs inside the Flatpak sandbox while `cs2-autoclip.sh` runs inside the Steam container; ensure `gpu-screen-recorder` is accessible (or use native Steam).
- **Disable or uninstall**: Remove `cs2-autoclip.sh` from CS2 Launch Options in Steam, and optionally run `./install.sh --uninstall`.

</details>

<details>
<summary><strong>Project Structure</strong></summary>

```text
cs2-autoclip/
├── .github/workflows/
│   └── ci.yml                              # GitHub Actions syntax, lint, and test workflow
├── cs2-autoclip.sh                         # Steam launch wrapper managing GSR + GSI lifecycle
├── cs2-gsi-clipper.py                      # HTTP GSI listener, IPC client, renamer, and pruner
├── install.sh                              # Automated installer, health doctor, and uninstaller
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

</details>
