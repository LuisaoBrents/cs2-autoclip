"""Unit and local HTTP/IPC integration tests for cs2-gsi-clipper.py."""

import http.client
import importlib.util
import json
import os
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
            ("weapon_knife_css", "knife_css"),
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
        map_name: str = "de_dust2",
        map_phase: str = "live",
        round_num: int = 1,
        round_phase: str = "live",
        round_kills: int = 0,
        round_killhs: int = 0,
        weapon: str = "weapon_ak47",
        mvps: int = 0,
        win_team: str | None = None,
    ) -> dict:
        round_info: dict = {"phase": round_phase}
        if win_team is not None:
            round_info["win_team"] = win_team
        return {
            "provider": {"steamid": "76561198000000000"},
            "map": {"name": map_name, "mode": "competitive", "phase": map_phase, "round": round_num},
            "round": round_info,
            "player": {
                "steamid": "76561198000000000",
                "activity": "playing",
                "team": "CT",
                "state": {"health": 100, "round_kills": round_kills, "round_killhs": round_killhs},
                "match_stats": {"deaths": 0, "mvps": mvps, "score": 10},
                "weapons": {"weapon_0": {"name": weapon, "state": "active"}},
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

        # 3. Round ends with alive MVP -> supersedes 3K clip with 3K_MVP clip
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

        # 4. Manual clip trigger saves an additional MANUAL clip
        self._post("/manual")
        time.sleep(0.15)
        all_clips = sorted(p.name for p in self.clip_dir.glob("*.mp4"))
        self.assertEqual(len(all_clips), 2)
        self.assertTrue(any("_de_dust2_R03_MANUAL.mp4" in name for name in all_clips))


if __name__ == "__main__":
    unittest.main()
