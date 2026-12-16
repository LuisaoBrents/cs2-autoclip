"""Unit and local HTTP/IPC integration tests for cs2-gsi-clipper.py."""

import http.client
import importlib.util
import json
import os
import signal
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parent.parent / "cs2-gsi-clipper.py"


def _load_clipper_module():
    spec = importlib.util.spec_from_file_location("cs2_gsi_clipper", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestGSIClipperHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_clipper_module()

    def test_extract_active_weapon_strips_prefix_and_applies_aliases(self) -> None:
        cases = [
            ("weapon_m4a1_silencer", "m4a1s"),
            ("weapon_usp_silencer", "usps"),
            ("weapon_cz75a", "cz75"),
            ("weapon_ak47", "ak47"),
            ("weapon_knife_css", "knife"),
            ("weapon_knife_karambit", "knife"),
            ("weapon_bayonet", "knife"),
        ]
        for raw, expected in cases:
            player = {
                "weapons": {
                    "weapon_0": {"name": "weapon_glock", "state": "holstered"},
                    "weapon_1": {"name": raw, "state": "active"},
                }
            }
            self.assertEqual(self.mod._extract_active_weapon(player), expected)

        self.assertEqual(
            self.mod._extract_active_weapon({"weapons": {"weapon_0": {"name": "weapon_ak47", "state": "holstered"}}}),
            "",
        )
        self.assertEqual(self.mod._extract_active_weapon({}), "")

    def test_compute_round_num_live_vs_over(self) -> None:
        self.assertEqual(self.mod._compute_round_num({"round": 0}, {"phase": "live"}), 1)
        self.assertEqual(self.mod._compute_round_num({"round": 4}, {"phase": "freezetime"}), 5)
        self.assertEqual(self.mod._compute_round_num({"round": 5}, {"phase": "over"}), 5)
        self.assertEqual(self.mod._compute_round_num({"round": 0}, {"phase": "over"}), 1)
        self.assertIsNone(self.mod._compute_round_num({}, {"phase": "live"}))

    def test_build_clip_filename_variants_and_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip_dir = Path(tmp)
            orig = clip_dir / "Replay_2026-12-14_19-49-17.mp4"
            orig.write_bytes(b"x")

            # 3K + MVP + 2HS + weapons
            dest = self.mod._build_clip_filename(
                orig,
                {
                    "map_name": "de_dust2",
                    "round_num": 2,
                    "kills": 3,
                    "hs": 2,
                    "event": "MVP",
                    "weapons": ["xm1014", "deagle", "ak47", "glock"],
                },
            )
            self.assertEqual(dest.name, "2026-12-14_19-49-17_de_dust2_R02_3K_MVP_2HS_xm1014-deagle-ak47.mp4")

            # 5K ACE
            ace = self.mod._build_clip_filename(
                orig,
                {
                    "map_name": "de_mirage",
                    "round_num": 11,
                    "kills": 5,
                    "hs": 4,
                    "weapons": ["ak47"],
                },
            )
            self.assertEqual(ace.name, "2026-12-14_19-49-17_de_mirage_R11_5K_ACE_4HS_ak47.mp4")

            # Deathmatch does not get ACE tag even at 5K
            dm = self.mod._build_clip_filename(
                orig,
                {
                    "is_dm": True,
                    "map_name": "de_dust2",
                    "kills": 5,
                    "hs": 1,
                    "weapons": ["ak47"],
                },
            )
            self.assertEqual(dm.name, "2026-12-14_19-49-17_de_dust2_DM_5K_1HS_ak47.mp4")

            # DEFUSE & DEATH
            defuse = self.mod._build_clip_filename(
                orig, {"map_name": "de_nuke", "round_num": 7, "kills": 1, "hs": 0, "event": "DEFUSE", "weapons": ["m4a1s"]}
            )
            self.assertEqual(defuse.name, "2026-12-14_19-49-17_de_nuke_R07_1K_DEFUSE_m4a1s.mp4")

            death = self.mod._build_clip_filename(
                orig, {"map_name": "de_nuke", "round_num": 7, "kills": 0, "hs": 0, "event": "DEATH", "weapons": []}
            )
            self.assertEqual(death.name, "2026-12-14_19-49-17_de_nuke_R07_DEATH.mp4")

            # MANUAL + collision counter
            manual_1 = self.mod._build_clip_filename(orig, {"manual": True, "map_name": "de_inferno", "round_num": 3})
            self.assertEqual(manual_1.name, "2026-12-14_19-49-17_de_inferno_R03_MANUAL.mp4")
            manual_1.write_bytes(b"existing")
            manual_2 = self.mod._build_clip_filename(orig, {"manual": True, "map_name": "de_inferno", "round_num": 3})
            self.assertEqual(manual_2.name, "2026-12-14_19-49-17_de_inferno_R03_MANUAL_2.mp4")

    def test_format_notification_variants(self) -> None:
        self.assertEqual(
            self.mod._format_notification({"manual": True, "map_name": "de_mirage", "round_num": 4}),
            "Saved manual clip on de_mirage R04",
        )
        self.assertEqual(
            self.mod._format_notification({"kills": 5, "hs": 3, "map_name": "de_nuke", "round_num": 9}),
            "Saved 5K ACE (3HS) on de_nuke R09",
        )
        self.assertEqual(
            self.mod._format_notification({"event": "MVP", "kills": 2, "map_name": "de_dust2", "round_num": 12}),
            "Saved clutch MVP (2K) on de_dust2 R12",
        )
        self.assertEqual(
            self.mod._format_notification({"event": "DEFUSE", "kills": 0, "map_name": "de_inferno", "round_num": 6}),
            "Saved bomb defuse on de_inferno R06",
        )
        self.assertEqual(
            self.mod._format_notification({"event": "DEATH", "kills": 1, "is_dm": True, "map_name": "de_dust2"}),
            "Saved death (1K) on de_dust2 DM",
        )

    def test_prune_old_clips_respects_cap_and_keep_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip_dir = Path(tmp)
            oldest = clip_dir / "clip1.mp4"
            middle = clip_dir / "clip2.mp4"
            newest = clip_dir / "clip3.mp4"

            oldest.write_bytes(b"a" * 60)
            middle.write_bytes(b"b" * 60)
            newest.write_bytes(b"c" * 60)
            os.utime(oldest, (100, 100))
            os.utime(middle, (200, 200))
            os.utime(newest, (300, 300))

            with mock.patch.object(self.mod, "CLIP_DIR", clip_dir), mock.patch.object(
                self.mod, "MAX_CLIP_DIR_BYTES", 120
            ):
                # Keep oldest explicitly -> middle should be pruned instead
                self.mod._prune_old_clips(keep_path=oldest)
                self.assertTrue(oldest.exists())
                self.assertFalse(middle.exists())
                self.assertTrue(newest.exists())

            # Disabled when cap is 0
            with mock.patch.object(self.mod, "CLIP_DIR", clip_dir), mock.patch.object(self.mod, "MAX_CLIP_DIR_BYTES", 0):
                self.mod._prune_old_clips()
                self.assertTrue(oldest.exists())
                self.assertTrue(newest.exists())


class _MockGSRIPCServer:
    """Minimal Unix socket server emulating gpu-screen-recorder's save-replay IPC."""

    def __init__(self, sock_path: Path, clip_dir: Path) -> None:
        self.sock_path = sock_path
        self.clip_dir = clip_dir
        self.counter = 0
        self.saved_requests: list[dict] = []
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(sock_path))
        self._sock.listen(8)
        self._sock.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                raw = conn.recv(4096).decode("utf-8").strip()
                if not raw:
                    continue
                req = json.loads(raw)
                self.saved_requests.append(req)
                self.counter += 1
                out_file = self.clip_dir / f"Replay_2026-12-15_22-00-{self.counter:02d}.mp4"
                out_file.write_bytes(b"fake-mp4-data")
                resp = json.dumps({"id": req.get("id"), "result": "ok", "data": str(out_file)}) + "\n"
                conn.sendall(resp.encode("utf-8"))

    def close(self) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=2.0)


class TestGSIClipperIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = _load_clipper_module()
        self.tmpdir = tempfile.TemporaryDirectory(prefix="cs2t_", dir="/tmp")
        self.clip_dir = Path(self.tmpdir.name) / "clips"
        self.clip_dir.mkdir()
        self.sock_path = Path(self.tmpdir.name) / "gsr.sock"
        self.ipc_server = _MockGSRIPCServer(self.sock_path, self.clip_dir)

        self.notify_patch = mock.patch.object(self.mod.subprocess, "run")
        self.notify_patch.start()

        self.mod.CLIP_DIR = self.clip_dir
        self.mod.IPC_SOCK = str(self.sock_path)
        self.mod.POST_KILL_DELAY_SEC = 0.05
        self.mod.REPLAY_SECONDS = 30.0
        self.mod.MAX_CLIP_DIR_BYTES = 1024 * 1024 * 1024
        self.mod.CLIP_CLUTCHES = True
        self.mod.CLIP_WARMUP = False

        self.server = self.mod.ReusableHTTPServer(("127.0.0.1", 0), self.mod.GSIHandler)
        self.port = self.server.server_address[1]
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self) -> None:
        with self.mod.state_lock:
            if self.mod.pending_timer is not None:
                self.mod.pending_timer.cancel()
                self.mod.pending_timer = None
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2.0)
        self.ipc_server.close()
        self.notify_patch.stop()
        self.tmpdir.cleanup()

    def _post(self, path: str, payload: dict | None = None) -> int:
        data = json.dumps(payload).encode("utf-8") if payload is not None else b""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.request("POST", path, body=data, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            return resp.status
        finally:
            conn.close()

    def _gsi_payload(
        self,
        *,
        provider_steamid: str = "76561198000000000",
        player_steamid: str = "76561198000000000",
        activity: str = "playing",
        map_name: str = "de_dust2",
        map_mode: str = "competitive",
        map_phase: str = "live",
        round_num: int = 1,
        round_phase: str = "live",
        round_bomb: str | None = None,
        round_kills: int = 0,
        round_killhs: int = 0,
        health: int = 100,
        weapon: str = "weapon_ak47",
        weapons: dict | None = None,
        deaths: int = 0,
        mvps: int = 0,
        score: int = 10,
        win_team: str | None = None,
    ) -> dict:
        round_info: dict = {"phase": round_phase}
        if win_team is not None:
            round_info["win_team"] = win_team
        if round_bomb is not None:
            round_info["bomb"] = round_bomb
        return {
            "provider": {"steamid": provider_steamid},
            "map": {"name": map_name, "mode": map_mode, "phase": map_phase, "round": round_num},
            "round": round_info,
            "player": {
                "steamid": player_steamid,
                "activity": activity,
                "team": "CT",
                "state": {"health": health, "round_kills": round_kills, "round_killhs": round_killhs},
                "match_stats": {"deaths": deaths, "mvps": mvps, "score": score},
                "weapons": weapons if weapons is not None else {"weapon_0": {"name": weapon, "state": "active"}},
            },
        }

    def test_warmup_ignored_multikill_superseded_mvp_and_manual(self) -> None:
        # 1. Warmup kills must be ignored
        self._post("/", self._gsi_payload(map_phase="warmup", round_kills=3, round_killhs=2))
        time.sleep(0.15)
        self.assertEqual(list(self.clip_dir.glob("*.mp4")), [])

        # 2. Live round: baseline freezetime -> 2K saved -> 3K supersedes 2K
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=2, round_kills=0, mvps=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=2, round_killhs=1, weapon="weapon_usp_silencer"))
        time.sleep(0.15)
        clips_after_2k = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips_after_2k), 1)
        self.assertIn("_de_dust2_R03_2K_1HS_usps.mp4", clips_after_2k[0])

        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=3, round_killhs=2, weapon="weapon_ak47"))
        time.sleep(0.15)
        clips_after_3k = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips_after_3k), 1)
        self.assertIn("_de_dust2_R03_3K_2HS_usps-ak47.mp4", clips_after_3k[0])

        # 3. Round ends with alive MVP (no new kills) -> tags existing 3K clip in-place with zero extra IPC saves
        ipc_count_before_mvp = len(self.ipc_server.saved_requests)
        self._post(
            "/",
            self._gsi_payload(
                round_phase="over",
                round_num=3,
                round_kills=3,
                round_killhs=2,
                weapon="weapon_ak47",
                mvps=1,
                win_team="CT",
            ),
        )
        time.sleep(0.15)
        clips_after_mvp = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips_after_mvp), 1)
        self.assertIn("_de_dust2_R03_3K_MVP_2HS_usps-ak47.mp4", clips_after_mvp[0])
        self.assertEqual(len(self.ipc_server.saved_requests), ipc_count_before_mvp)

        # 4. Manual clip trigger saves an additional MANUAL clip
        self._post("/manual")
        time.sleep(0.15)
        all_clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(all_clips), 2)
        self.assertTrue(any("_de_dust2_R03_MANUAL.mp4" in name for name in all_clips))

    def test_spectator_and_menu_activity_ignored(self) -> None:
        self._post("/", self._gsi_payload(player_steamid="76561198999999999", round_kills=4))
        self._post("/", self._gsi_payload(activity="menu", round_kills=4))
        time.sleep(0.15)
        self.assertEqual(list(self.clip_dir.glob("*.mp4")), [])

    def test_deathmatch_streaks_death_reset_and_window_expiry(self) -> None:
        self.mod.CLIP_DEATHMATCH = True
        self.mod.DM_STREAK_WINDOW_SEC = 0.2

        # Kill 1 -> no clip yet
        self._post("/", self._gsi_payload(map_mode="deathmatch", round_kills=1, round_killhs=1, weapon="weapon_ak47"))
        time.sleep(0.1)
        self.assertEqual(list(self.clip_dir.glob("*.mp4")), [])

        # Kill 2 within window -> saves DM 2K
        self._post("/", self._gsi_payload(map_mode="deathmatch", round_kills=2, round_killhs=1, weapon="weapon_deagle"))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_de_dust2_DM_2K_1HS_ak47-deagle.mp4", clips[0])

        # Dying resets DM streak, so next kill starts a fresh streak (1K -> no clip)
        self._post("/", self._gsi_payload(map_mode="deathmatch", health=0, round_kills=2))
        self._post("/", self._gsi_payload(map_mode="deathmatch", health=100, round_kills=3, weapon="weapon_awp"))
        time.sleep(0.1)
        self.assertEqual(len(list(self.clip_dir.glob("*.mp4"))), 1)

        # Next kill within window completes new 2K streak without deleting previous DM clip
        self._post("/", self._gsi_payload(map_mode="deathmatch", health=100, round_kills=4, weapon="weapon_awp"))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 2)

        # Waiting longer than DM_STREAK_WINDOW_SEC resets streak on next kill
        time.sleep(0.25)
        self._post("/", self._gsi_payload(map_mode="deathmatch", health=100, round_kills=5, weapon="weapon_ak47"))
        time.sleep(0.1)
        self.assertEqual(len(list(self.clip_dir.glob("*.mp4"))), 2)

    def test_bomb_defuse_own_vs_teammate(self) -> None:
        self.mod.CLIP_DEFUSES = True
        self.mod.CLIP_CLUTCHES = False

        # Round 1: teammate defuses (score unchanged) -> ignored
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=0, score=10, mvps=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=0, score=10, mvps=0, round_bomb="planted"))
        self._post("/", self._gsi_payload(round_phase="over", round_num=1, score=10, mvps=0, round_bomb="defused", win_team="CT"))
        time.sleep(0.15)
        self.assertEqual(list(self.clip_dir.glob("*.mp4")), [])

        # Round 2: player defuses (+2 score) -> DEFUSE clip saved
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=1, score=10, mvps=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=1, score=10, mvps=0, round_bomb="planted"))
        self._post("/", self._gsi_payload(round_phase="over", round_num=2, score=12, mvps=0, round_bomb="defused", win_team="CT"))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_de_dust2_R02_DEFUSE.mp4", clips[0])

    def test_death_trigger_suppressed_after_multikill(self) -> None:
        self.mod.CLIP_DEATHS = True
        self.mod.DEATH_DELAY_SEC = 0.05

        # Round 1: die with 1 kill -> DEATH clip saved
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=0, health=100, deaths=0, round_kills=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=0, health=100, deaths=0, round_kills=1))
        self._post("/", self._gsi_payload(round_phase="live", round_num=0, health=0, deaths=1, round_kills=1))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_de_dust2_R01_1K_DEATH_ak47.mp4", clips[0])

        # Round 2: get 2K then die -> only 2K clip saved, no DEATH clip
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=1, health=100, deaths=1, round_kills=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=1, health=100, deaths=1, round_kills=2))
        self._post("/", self._gsi_payload(round_phase="live", round_num=1, health=0, deaths=2, round_kills=2))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 2)
        self.assertTrue(any("_R02_2K_" in name and "DEATH" not in name for name in clips))

    def test_supersede_skipped_when_outside_replay_window(self) -> None:
        self.mod.REPLAY_SECONDS = 30.0
        self.mod.SUPERSEDE_MARGIN_SEC = 3.0

        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=2, round_kills=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=2))
        time.sleep(0.15)
        self.assertEqual(len(list(self.clip_dir.glob("*.mp4"))), 1)

        # Simulate first kill & saved highlight coverage happening longer ago than REPLAY_SECONDS - SUPERSEDE_MARGIN_SEC
        with self.mod.state_lock:
            assert self.mod.round_first_kill_ts is not None
            self.mod.round_first_kill_ts -= 28.0
            self.mod.round_kill_timestamps = [ts - 28.0 for ts in self.mod.round_kill_timestamps]
            assert self.mod.last_saved_highlight is not None
            self.mod.last_saved_highlight["covered_first_kill_ts"] -= 28.0

        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=3))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 2)

    def test_sigusr1_fallback_and_timer_race_protection(self) -> None:
        self.mod.IPC_SOCK = None
        self.mod.GSR_PID = 42424

        other_timer = threading.Timer(60.0, lambda: None)
        with self.mod.state_lock:
            self.mod.pending_timer = other_timer

        with mock.patch.object(self.mod.os, "kill") as mock_kill:
            self.mod.save_replay({"manual": False, "kills": 2})
            mock_kill.assert_called_once_with(42424, signal.SIGUSR1)

        # pending_timer must NOT be cleared by a different thread
        with self.mod.state_lock:
            self.assertIs(self.mod.pending_timer, other_timer)
            self.mod.pending_timer = None

        # When executed by the active timer thread itself, pending_timer IS cleared
        with mock.patch.object(self.mod.os, "kill"):
            with self.mod.state_lock:
                self.mod.schedule_save({"manual": False, "kills": 2}, delay=0.02)
                active_timer = self.mod.pending_timer
            assert active_timer is not None
            active_timer.join(timeout=2.0)
            with self.mod.state_lock:
                self.assertIsNone(self.mod.pending_timer)

    def test_malformed_content_length_and_dm_disabled_no_repeated_reset(self) -> None:
        # Malformed Content-Length header returns 200 without crashing
        with socket.create_connection(("127.0.0.1", self.port), timeout=5.0) as sock:
            sock.sendall(b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: notanumber\r\nConnection: close\r\n\r\n")
            resp = sock.recv(4096)
        self.assertIn(b"200 OK", resp)

        # Disabled DM mode should not repeatedly increment session_seq on every tick
        self.mod.CLIP_DEATHMATCH = False
        self._post("/", self._gsi_payload(map_mode="deathmatch", round_kills=1))
        seq_after_first = self.mod.session_seq
        for kills in (1, 2, 3):
            self._post("/", self._gsi_payload(map_mode="deathmatch", round_kills=kills))
        self.assertEqual(self.mod.session_seq, seq_after_first)

    def test_quick_switch_awp_to_knife_and_pistol_attributed_correctly(self) -> None:
        # Start round holding AWP (5 bullets) and USP (12 bullets)
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=4, round_kills=0))
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=4,
                round_kills=0,
                weapons={
                    "weapon_0": {"name": "weapon_knife_css", "state": "holstered"},
                    "weapon_1": {"name": "weapon_usp_silencer", "state": "holstered", "ammo_clip": 12},
                    "weapon_2": {"name": "weapon_awp", "state": "active", "ammo_clip": 5},
                },
            ),
        )
        # Kill 1: AWP shot drops ammo 5->4 and player already quick-switched to knife_css
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=4,
                round_kills=1,
                weapons={
                    "weapon_0": {"name": "weapon_knife_css", "state": "active"},
                    "weapon_1": {"name": "weapon_usp_silencer", "state": "holstered", "ammo_clip": 12},
                    "weapon_2": {"name": "weapon_awp", "state": "holstered", "ammo_clip": 4},
                },
            ),
        )
        # Player switches to USP, shoots headshot and quick-switches to knife_css (even without ammo_clip change on same tick)
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=4,
                round_kills=1,
                weapons={
                    "weapon_0": {"name": "weapon_knife_css", "state": "holstered"},
                    "weapon_1": {"name": "weapon_usp_silencer", "state": "active", "ammo_clip": 12},
                    "weapon_2": {"name": "weapon_awp", "state": "holstered", "ammo_clip": 4},
                },
            ),
        )
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=4,
                round_kills=2,
                round_killhs=1,
                weapons={
                    "weapon_0": {"name": "weapon_knife_css", "state": "active"},
                    "weapon_1": {"name": "weapon_usp_silencer", "state": "holstered", "ammo_clip": 12},
                    "weapon_2": {"name": "weapon_awp", "state": "holstered", "ammo_clip": 4},
                },
            ),
        )
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_R05_2K_1HS_awp-usps.mp4", clips[0])
        self.assertNotIn("knife", clips[0])

    def test_genuine_knife_kill_normalized_to_knife(self) -> None:
        self.mod.MIN_KILLS_IN_ROUND = 1
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=1, round_kills=0))
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=1,
                round_kills=0,
                weapons={"weapon_0": {"name": "weapon_knife_karambit", "state": "active"}},
            ),
        )
        self._post(
            "/",
            self._gsi_payload(
                round_phase="live",
                round_num=1,
                round_kills=1,
                round_killhs=0,
                weapons={"weapon_0": {"name": "weapon_knife_karambit", "state": "active"}},
            ),
        )
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_R02_1K_knife.mp4", clips[0])

    def test_spread_out_2k_3k_4k_keeps_2k_and_supersedes_3k(self) -> None:
        self.mod.REPLAY_SECONDS = 0.6
        self.mod.SUPERSEDE_MARGIN_SEC = 0.1
        self.mod.POST_KILL_DELAY_SEC = 0.03

        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=2, round_kills=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=1))
        time.sleep(0.35)
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=2))
        time.sleep(0.25)
        self.assertEqual(len(list(self.clip_dir.glob("*.mp4"))), 1)

        # Kill 3: Kill 1 is outside replay window -> 2K is preserved, 3K saved separately
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=3))
        time.sleep(0.08)
        self.assertEqual(len(list(self.clip_dir.glob("*.mp4"))), 2)

        # Kill 4 shortly after: 3K only covered Kill 2 & Kill 3 (still inside 4K's window) -> 4K supersedes 3K, keeps 2K
        self._post("/", self._gsi_payload(round_phase="live", round_num=2, round_kills=4))
        time.sleep(0.08)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 2)
        self.assertTrue(any("_R03_2K_" in name for name in clips))
        self.assertFalse(any("_R03_3K_" in name for name in clips))
        self.assertTrue(any("_R03_4K_" in name for name in clips))

    def test_mvp_tags_existing_clip_in_place_and_saves_on_new_kill_or_1k_clutch(self) -> None:
        # Case A: 1K clutch MVP (no prior clip) -> saves normal 1K_MVP clip via IPC
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=0, round_kills=0, mvps=0))
        self._post("/", self._gsi_payload(round_phase="live", round_num=0, round_kills=1, mvps=0))
        self._post("/", self._gsi_payload(round_phase="over", round_num=1, round_kills=1, mvps=1, win_team="CT"))
        time.sleep(0.15)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(clips), 1)
        self.assertIn("_R01_1K_MVP_", clips[0])

        # Case B: 2K saved, then 3rd kill + MVP on round end -> saves new 3K_MVP clip via IPC
        self._post("/", self._gsi_payload(round_phase="freezetime", round_num=1, round_kills=0, mvps=1))
        self._post("/", self._gsi_payload(round_phase="live", round_num=1, round_kills=2, mvps=1))
        time.sleep(0.15)
        ipc_before = len(self.ipc_server.saved_requests)
        self._post("/", self._gsi_payload(round_phase="over", round_num=2, round_kills=3, mvps=2, win_team="CT"))
        time.sleep(0.15)
        self.assertEqual(len(self.ipc_server.saved_requests), ipc_before + 1)
        clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertTrue(any("_R02_3K_MVP_" in name for name in clips))

    def test_notifications_non_stacking_and_disableable(self) -> None:
        self.notify_patch.stop()
        with mock.patch.object(self.mod.subprocess, "run") as mock_run:
            self.mod.NOTIFY_ENABLED = True
            self.mod.NOTIFY_TIMEOUT_MS = 3000
            self.mod._notify("Saved 2K on de_dust2 R01")
            mock_run.assert_called_once()
            cmd = mock_run.call_args[0][0]
            self.assertIn("-t", cmd)
            self.assertIn("3000", cmd)
            self.assertIn("string:x-canonical-private-synchronous:cs2-autoclip", cmd)

            mock_run.reset_mock()
            self.mod.NOTIFY_ENABLED = False
            self.mod._notify("Should not send")
            mock_run.assert_not_called()
        self.notify_patch.start()


if __name__ == "__main__":
    unittest.main()
