"""Host integration tests for CEP v2.5 bridge, REST/SSE Web API, SKILL.md & release packager."""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import sys
import wave
import zipfile
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest
import yaml

from asmr_companion.astrbot_host.cep_bridge import (
    COMPANION_PLUGIN_ID,
    PLUGIN_ID,
    AsmrCepBridge,
)
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import (
    ALT_API_PREFIX,
    PAGE_API_PREFIX,
    AsmrWebRouter,
    AsmrWebServer,
    register_dashboard_routes,
)
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    AsmrJob,
    AsmrSegment,
    AsmrStoryboard,
    BinauralConfig,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import write_pcm16_wav_sync

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeCepHostApi:
    """In-memory pure-dict CEP v2.5 host stub matching private_companion integration_registry."""

    def __init__(self, *, cover_image_path: str = "", granted_caps: list[str] | None = None) -> None:
        self.live = True
        self.extensions: dict[str, dict[str, Any]] = {}
        self.contributions: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.panels: dict[str, dict[str, Any]] = {}
        self.ui_cards: dict[str, dict[str, Any]] = {}
        self.active_leases: dict[str, dict[str, Any]] = {}
        self.lease_heartbeats: list[str] = []
        self.ended_leases: list[dict[str, Any]] = []
        self.afterglows: list[dict[str, Any]] = []
        self.activity_events: list[dict[str, Any]] = []
        self.image_requests: list[dict[str, Any]] = []
        self.cover_image_path = cover_image_path
        self.granted_caps = list(
            granted_caps
            or [
                "role_identity.read",
                "role_context.read",
                "image.generate",
                "activity_lease.manage",
                "afterglow.record",
            ]
        )

    def is_live(self) -> bool:
        return self.live

    def register_extension(self, extension_id: str, **kwargs: Any) -> str:
        tok = f"ext:{extension_id}:token123"
        self.extensions[extension_id] = {"token": tok, **kwargs}
        return tok

    def unregister_extension(self, token_or_id: str, **kwargs: Any) -> bool:
        _ = kwargs
        for eid, entry in list(self.extensions.items()):
            if eid == token_or_id or entry["token"] == token_or_id:
                del self.extensions[eid]
                return True
        return False

    def register_contribution(self, spec: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        key = (spec["extension_id"], spec["slot"], spec["section_id"])
        tok = f"contrib:{key[0]}:{key[1]}:{key[2]}"
        self.contributions[key] = {**spec, "token": tok}
        return {"ok": True, "contribution_token": tok, "contribution_id": ":".join(key)}

    def unregister_contribution(self, token_or_id: str, **kwargs: Any) -> bool:
        slot = kwargs.get("slot", "")
        sec = kwargs.get("section_id", "")
        for key, item in list(self.contributions.items()):
            if item["token"] == token_or_id or (key[1] == slot and key[2] == sec):
                del self.contributions[key]
                return True
        return False

    def register_capability_panel(self, panel_id: str, **kwargs: Any) -> str:
        tok = f"panel:{panel_id}"
        self.panels[tok] = {"panel_id": panel_id, **kwargs}
        return tok

    def unregister_capability_panel(self, token: str) -> bool:
        return self.panels.pop(token, None) is not None

    def register_ui_extension_card(self, card_spec: dict[str, Any]) -> str:
        tok = f"card:{card_spec['id']}"
        self.ui_cards[tok] = dict(card_spec)
        return tok

    def unregister_ui_extension_card(self, token: str) -> bool:
        return self.ui_cards.pop(token, None) is not None

    def get_extension_target(self, **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        return {
            "ok": True,
            "user_id": "u_test_1",
            "role_id": "role_night_star",
            "window_id": "win_01",
            "authorization_version": "auth_v1",
            "capabilities": list(self.granted_caps),
        }

    async def get_role_public_identity(self, **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        return {
            "ok": True,
            "available": True,
            "role_id": "role_night_star",
            "display_name": "月见",
            "persona_name": "月见",
            "avatar_url": "https://example.test/avatar.png",
            "ui_theme": "night",
        }

    async def generate_role_image(
        self, extension_id: str, extension_token: str, request: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]:
        self.image_requests.append(
            {"extension_id": extension_id, "token": extension_token, "request": request, **kwargs}
        )
        if self.cover_image_path:
            return {"ok": True, "image_path": self.cover_image_path, "route_used": "official"}
        return {"ok": False, "error_code": "image_provider_unavailable"}

    def begin_activity_lease(self, lease_id: str, **kwargs: Any) -> dict[str, Any]:
        self.active_leases[lease_id] = dict(kwargs)
        return {"ok": True, "active": True, "lease_id": lease_id}

    def heartbeat_activity_lease(self, lease_id: str, **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        self.lease_heartbeats.append(lease_id)
        return {"ok": True, "active": lease_id in self.active_leases, "lease_id": lease_id}

    def end_activity_lease(self, lease_id: str, **kwargs: Any) -> dict[str, Any]:
        existed = self.active_leases.pop(lease_id, None) is not None
        self.ended_leases.append({"lease_id": lease_id, **kwargs})
        return {"ok": True, "ended": existed, "lease_id": lease_id}

    def record_external_afterglow(self, event_id: str, **kwargs: Any) -> dict[str, Any]:
        rec = {"event_id": event_id, **kwargs}
        self.afterglows.append(rec)
        return {"ok": True, "event_id": event_id}

    async def apublish_activity_event(self, event: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        self.activity_events.append(dict(event))
        return {"ok": True}


class FakeTtsProvider:
    """Fast local WAV TTS stub returning a 0.35s 48 kHz sine tone file."""

    def __init__(self, pid: str, out_dir: Path) -> None:
        self.id = pid
        self.out_dir = out_dir
        self.provider_config = {"id": pid, "type": "mock_tts", "api_key": "sk-secret-do-not-leak"}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        sr = 48000
        t = np.arange(int(sr * 0.35), dtype=np.float32) / float(sr)
        wave_arr = 0.22 * np.sin(2.0 * np.pi * 240.0 * t).astype(np.float32)
        out_path = self.out_dir / f"{self.id}_{len(self.calls)}.wav"
        write_pcm16_wav_sync(out_path, wave_arr, sr)
        return str(out_path)


class FakeAstrBotContext:
    def __init__(
        self,
        *,
        tts_providers: dict[str, Any] | None = None,
        companion_api: Any | None = None,
    ) -> None:
        self._tts = dict(tts_providers or {})
        self._companion_api = companion_api
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []
        self.sent_messages: list[tuple[str, Any]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        return self._tts.get(pid)

    def get_all_tts_providers(self) -> list[Any]:
        return list(self._tts.values())

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return next(iter(self._tts.values()), None)

    def get_registered_star(self, plugin_id: str) -> Any | None:
        if plugin_id == COMPANION_PLUGIN_ID and self._companion_api is not None:
            return type(
                "StarMeta",
                (),
                {
                    "name": COMPANION_PLUGIN_ID,
                    "root_dir_name": COMPANION_PLUGIN_ID,
                    "activated": True,
                    "star_cls": type("CompanionCls", (), {"extension_api": self._companion_api})(),
                },
            )()
        return None

    def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered_web_apis.append((route, handler, list(methods), desc))

    async def send_message(self, session: str, chain: Any) -> bool:
        self.sent_messages.append((session, chain))
        return True


def _make_sample_storyboard(title: str = "测试耳畔哄睡") -> AsmrStoryboard:
    return AsmrStoryboard(
        title=title,
        preset_id="sleep_whisper",
        language_pair="ja-zh",
        target_duration_min=1.0,
        segments=[
            AsmrSegment(
                index=0,
                text_spoken="おやすみ。",
                text_subtitle_primary="おやすみ。",
                text_subtitle_secondary="晚安。",
                pause_after_sec=0.3,
                pan_start_deg=-45.0,
                pan_end_deg=45.0,
                distance_m=0.22,
            )
        ],
        binaural=BinauralConfig(enabled=True, sample_rate=48000, crossfade_ms=60.0),
        soundscape=SoundscapeConfig(ambient_mix_percent=20.0, rain=0.2, seed=7),
        subtitle_style=SubtitleStyleConfig(mode="bilingual_jp_zh", burn_in=False, export_markdown=True),
        video=VideoRenderConfig(output_format="audio_only", resolution="480p", fps=15, bokeh_density=0),
    )


def test_cep_bridge_standalone_mode_is_honest_and_error_free(tmp_path: Path) -> None:
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
    ctx = FakeAstrBotContext(companion_api=None)
    bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)

    assert bridge.try_attach() is False
    assert bridge.is_connected is False

    status = bridge.get_status()
    assert status["connected"] is False
    assert status["mode"] == "standalone"
    assert status["protocol_version"] == ""
    assert all(v is False for v in status["capabilities"].values())
    assert status["active_lease"]["held"] is False
    assert bridge.get_summary() == {"connected": False, "mode": "standalone", "role_name": ""}

    # Standalone operations return gracefully without raising
    async def _exercise_standalone() -> None:
        assert await bridge.get_active_role_identity() == {}
        assert await bridge.acquire_activity_lease("job_1") == ""
        assert await bridge.release_activity_lease("asmr_lease:job_1") is False
        sb = _make_sample_storyboard()
        assert await bridge.generate_role_cover(sb, tmp_path / "cover.png") is None
        job = AsmrJob(job_id="asmr_standalone", storyboard=sb, status="completed")
        ag = await bridge.record_afterglow(job)
        assert ag["ok"] is False and ag["skipped"] is True

    asyncio.run(_exercise_standalone())
    bridge.detach(mark_terminated=True)


def test_cep_bridge_v25_connected_lifecycle_slots_and_clean_unregister(tmp_path: Path) -> None:
    # Create a tiny valid PNG for role cover copy test
    src_cover = tmp_path / "role_src.png"
    src_cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    host_api = FakeCepHostApi(cover_image_path=str(src_cover))
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
    ctx = FakeAstrBotContext(companion_api=host_api)
    plugin_stub = object()
    bridge = AsmrCepBridge(plugin=plugin_stub, config_manager=cfg_mgr, context=ctx)

    assert bridge.try_attach() is True
    assert bridge.is_connected is True
    assert PLUGIN_ID in host_api.extensions
    assert len(host_api.contributions) == 2
    assert (PLUGIN_ID, "smart_upgrade", "asmr_companion.smart_upgrade") in host_api.contributions
    assert (PLUGIN_ID, "performance_tuning", "asmr_companion.tuning") in host_api.contributions
    assert len(host_api.panels) == 1
    assert len(host_api.ui_cards) == 1

    # Exercise live slot get_values & patch_values round-trip
    tuning_spec = host_api.contributions[(PLUGIN_ID, "performance_tuning", "asmr_companion.tuning")]
    assert tuning_spec["get_values"]()["max_concurrent_jobs"] == 2
    patch_res = tuning_spec["patch_values"]({"max_concurrent_jobs": 4, "target_lufs": -19.0})
    assert patch_res["ok"] is True
    assert cfg_mgr.get_value("performance.max_concurrent_jobs") == 4
    assert cfg_mgr.get_value("video_delivery.target_lufs") == -19.0

    async def _exercise_connected() -> None:
        role = await bridge.get_active_role_identity(user_id="u_test_1")
        assert role["role_id"] == "role_night_star"
        assert role["display_name"] == "月见"

        sb = _make_sample_storyboard()
        cover_out = await bridge.generate_role_cover(sb, tmp_path / "copied_cover.png")
        assert cover_out is not None and cover_out.is_file()
        assert len(host_api.image_requests) == 1
        assert "NO text labels" in host_api.image_requests[0]["request"]["scene_prompt"]

        lease_id = await bridge.acquire_activity_lease("job_abc", user_id="u_test_1")
        assert lease_id == "asmr_lease:job_abc"
        assert lease_id in host_api.active_leases
        assert bridge.get_status()["active_lease"]["held"] is True

        assert await bridge.heartbeat_activity_lease(lease_id) is True
        assert lease_id in host_api.lease_heartbeats

        job = AsmrJob(job_id="job_abc", storyboard=sb, status="completed", metrics={"duration_sec": 120.0})
        ag = await bridge.record_afterglow(job, user_id="u_test_1")
        assert ag["ok"] is True
        assert len(host_api.afterglows) == 1
        assert host_api.afterglows[0]["kind"] == "asmr_completed"

        status = bridge.get_status()
        assert status["connected"] is True
        assert status["mode"] == "cep_v2.5"
        assert status["protocol_version"] == "2.5"
        assert status["capabilities"]["media.image.generate"] is True
        assert status["capabilities"]["activity_lease.manage"] is True
        assert status["capabilities"]["afterglow.record"] is True
        assert status["active_role"]["display_name"] == "月见"

    asyncio.run(_exercise_connected())

    # Detach on terminate() MUST release lingering lease & unregister all CEP handles (zero ghost state!)
    bridge.detach(mark_terminated=True)
    assert bridge.is_connected is False
    assert host_api.extensions == {}
    assert host_api.contributions == {}
    assert host_api.panels == {}
    assert host_api.ui_cards == {}
    assert host_api.active_leases == {}
    assert any(item["lease_id"] == "asmr_lease:job_abc" for item in host_api.ended_leases)
    assert bridge.get_status()["mode"] == "standalone"


def test_rest_api_sse_range_preview_config_and_path_traversal_guard(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts_out"
        tts_dir.mkdir(parents=True, exist_ok=True)
        pages_dir = tmp_path / "fake_plugin" / "pages" / "陪伴ASMR"
        pages_dir.mkdir(parents=True, exist_ok=True)
        (pages_dir / "index.html").write_text("<html><body>ASMR Studio</body></html>", encoding="utf-8")
        (pages_dir / "webaudio-hrtf.js").write_text(
            "window.AsmrWebAudioHRTF = { ok: true };\n", encoding="utf-8"
        )
        (tmp_path / "fake_plugin" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x01" * 32)
        (tmp_path / "fake_plugin" / "secret_outside.txt").write_text("do-not-serve", encoding="utf-8")

        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        tts_prov = FakeTtsProvider("primary_voice", tts_dir)
        ctx = FakeAstrBotContext(tts_providers={"primary_voice": tts_prov})
        tts_adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep_bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(
            workspace,
            store,
            tts_adapter,
            cfg_mgr,
            cep_bridge=cep_bridge,
            context=ctx,
        )
        router = AsmrWebRouter(
            plugin_root=tmp_path / "fake_plugin",
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts_adapter,
            cep_bridge=cep_bridge,
        )

        # Verify AstrBot Dashboard route registration covers both /page and /api prefixes
        dash_routes = register_dashboard_routes(ctx, router)
        assert f"{PAGE_API_PREFIX}/status" in dash_routes
        assert f"{PAGE_API_PREFIX}/jobs/<job_id>/media/<kind>" in dash_routes
        assert f"{PAGE_API_PREFIX}/webaudio-hrtf.js" in dash_routes
        assert f"{ALT_API_PREFIX}/webaudio-hrtf.js" in dash_routes
        assert f"{ALT_API_PREFIX}/preview/soundscape" in dash_routes

        # Invoke Dashboard /webaudio-hrtf.js route handler directly to verify JS bytes & MIME
        dash_hrtf_handler = next(
            h for r, h, _m, _d in ctx.registered_web_apis if r == f"{PAGE_API_PREFIX}/webaudio-hrtf.js"
        )
        dash_hrtf_resp = await dash_hrtf_handler()
        dash_hrtf_body = getattr(dash_hrtf_resp, "body", dash_hrtf_resp)
        assert b"AsmrWebAudioHRTF" in dash_hrtf_body
        if hasattr(dash_hrtf_resp, "media_type"):
            assert "javascript" in str(dash_hrtf_resp.media_type)

        server = AsmrWebServer(router, host="127.0.0.1", port=0, sse_heartbeat_sec=1.0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"

        try:
            async with aiohttp.ClientSession() as client:
                # 1. GET /api/status
                async with client.get(f"{base}/api/status") as resp:
                    assert resp.status == 200
                    body = await resp.json()
                    assert body["ok"] is True
                    assert body["data"]["plugin"]["name"] == PLUGIN_ID
                    assert body["data"]["cep"]["mode"] == "standalone"
                    assert body["data"]["tts_providers"][0]["id"] == "primary_voice"
                    assert "api_key" not in json.dumps(body)

                # 2. GET /api/presets
                async with client.get(f"{base}/api/presets") as resp:
                    assert resp.status == 200
                    presets = (await resp.json())["data"]["presets"]
                    assert {p["preset_id"] for p in presets} == {
                        "sleep_whisper",
                        "rainy_fireplace",
                        "heartbeat_hug",
                        "morning_soft",
                    }

                # 3. GET /api/search-catalog (full & query modes)
                async with client.get(f"{base}/api/search-catalog") as resp:
                    assert resp.status == 200
                    cat = (await resp.json())["data"]
                    assert cat["total"] >= 80
                async with client.get(f"{base}/api/search-catalog?q=se&limit=5") as resp:
                    assert resp.status == 200
                    hits = (await resp.json())["data"]["results"]
                    assert any(h["entry"]["id"] == "binaural.enable_binaural" for h in hits)

                # 4. GET & PUT /api/config persistence + validation
                async with client.put(
                    f"{base}/api/config",
                    json={"updates": {"binaural.deesser_strength": 0.75, "performance.max_concurrent_jobs": 4}},
                ) as resp:
                    assert resp.status == 200
                    updated = (await resp.json())["data"]["config"]
                    assert updated["binaural"]["deesser_strength"] == pytest.approx(0.75)
                    assert updated["performance"]["max_concurrent_jobs"] == 4

                # Reload from disk to confirm persistence
                reloaded_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
                assert reloaded_mgr.get_value("binaural.deesser_strength") == pytest.approx(0.75)
                assert reloaded_mgr.get_value("performance.max_concurrent_jobs") == 4

                # Out-of-bounds config rejected with 422
                async with client.put(
                    f"{base}/api/config",
                    json={"performance": {"max_concurrent_jobs": 99}},
                ) as resp:
                    assert resp.status == 422
                    assert (await resp.json())["ok"] is False

                # 5. POST /api/preview/soundscape -> valid 48kHz stereo WAV
                async with client.post(
                    f"{base}/api/preview/soundscape",
                    json={"duration_sec": 1.2, "sample_rate": 48000, "soundscape": {"rain": 0.5, "heartbeat": 0.4}},
                ) as resp:
                    assert resp.status == 200
                    assert "audio/wav" in resp.headers.get("Content-Type", "")
                    assert resp.headers.get("Cache-Control") == "no-store"
                    wav_bytes = await resp.read()
                    assert wav_bytes[:4] == b"RIFF"
                    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                        assert wf.getnchannels() == 2
                        assert wf.getframerate() == 48000
                        assert wf.getnframes() > 40000

                # 6. GET /api/cep/status
                async with client.get(f"{base}/api/cep/status") as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["connected"] is False

                # 7. Seed a completed job with real media files to test HTTP Range, HEAD, download & security
                media_dir = workspace / "jobs" / "asmr_range_test"
                media_dir.mkdir(parents=True, exist_ok=True)
                fake_mp4 = media_dir / "output.mp4"
                mp4_payload = bytes(range(256)) * 4  # 1024 bytes deterministic
                fake_mp4.write_bytes(mp4_payload)
                fake_md = media_dir / "script.md"
                fake_md.write_text("# Bilingual Script\n", encoding="utf-8")

                seeded_job = AsmrJob(
                    job_id="asmr_range_test",
                    storyboard=_make_sample_storyboard("Range测试"),
                    status="completed",
                    session_umo="aiocqhttp:FriendMessage:10001",
                    outputs={"mp4": str(fake_mp4), "md": str(fake_md)},
                )
                await store.create_job(seeded_job)

                # GET /api/jobs/{id}
                async with client.get(f"{base}/api/jobs/asmr_range_test") as resp:
                    assert resp.status == 200
                    jdata = (await resp.json())["data"]["job"]
                    assert jdata["media_urls"]["mp4"] == "/api/jobs/asmr_range_test/media/mp4"

                # HEAD /api/jobs/{id}/media/mp4
                async with client.head(f"{base}/api/jobs/asmr_range_test/media/mp4") as resp:
                    assert resp.status == 200
                    assert resp.headers["Accept-Ranges"] == "bytes"
                    assert int(resp.headers["Content-Length"]) == 1024

                # HTTP Range 206 Partial Content
                async with client.get(
                    f"{base}/api/jobs/asmr_range_test/media/mp4",
                    headers={"Range": "bytes=100-199"},
                ) as resp:
                    assert resp.status == 206
                    assert resp.headers["Content-Range"] == "bytes 100-199/1024"
                    part = await resp.read()
                    assert part == mp4_payload[100:200]

                # Suffix Range bytes=-32
                async with client.get(
                    f"{base}/api/jobs/asmr_range_test/media/mp4",
                    headers={"Range": "bytes=-32"},
                ) as resp:
                    assert resp.status == 206
                    assert resp.headers["Content-Range"] == "bytes 992-1023/1024"
                    assert await resp.read() == mp4_payload[-32:]

                # Invalid Range -> 416
                async with client.get(
                    f"{base}/api/jobs/asmr_range_test/media/mp4",
                    headers={"Range": "bytes=5000-6000"},
                ) as resp:
                    assert resp.status == 416

                # Download attachment header
                async with client.get(f"{base}/api/jobs/asmr_range_test/media/md?download=1") as resp:
                    assert resp.status == 200
                    assert "attachment" in resp.headers.get("Content-Disposition", "")

                # Media path escape guard (even if DB output points outside workspace)
                outside_job = AsmrJob(
                    job_id="asmr_escape_test",
                    storyboard=_make_sample_storyboard("越界测试"),
                    status="completed",
                    outputs={"md": str(tmp_path / "fake_plugin" / "secret_outside.txt")},
                )
                await store.create_job(outside_job)
                async with client.get(f"{base}/api/jobs/asmr_escape_test/media/md") as resp:
                    assert resp.status == 404

                # POST /api/jobs/{id}/deliver
                async with client.post(
                    f"{base}/api/jobs/asmr_range_test/deliver",
                    json={"media_kind": "mp4", "include_script_md": True},
                ) as resp:
                    assert resp.status == 200
                    rec = (await resp.json())["data"]
                    assert rec["delivered"] is True
                    assert rec["file_size_bytes"] == 1024
                    assert len(ctx.sent_messages) == 2  # mp4 + md

                # Static WebUI & path traversal rejection
                async with client.get(f"{base}/") as resp:
                    assert resp.status == 200
                    assert "ASMR Studio" in await resp.text()
                async with client.get(f"{base}/webaudio-hrtf.js") as resp:
                    assert resp.status == 200
                    assert "javascript" in resp.headers.get("Content-Type", "")
                    assert "AsmrWebAudioHRTF" in await resp.text()
                async with client.get(f"{base}/logo.png") as resp:
                    assert resp.status == 200
                    assert (await resp.read())[:4] == b"\x89PNG"
                for bad_path in ("/%2e%2e/secret_outside.txt", "/%2e%2e/%2e%2e/secret_outside.txt", "/..%5csecret_outside.txt"):
                    async with client.get(f"{base}{bad_path}") as resp:
                        assert resp.status in (400, 404)

                # 8. POST /api/jobs (live async render) + SSE events stream!
                async with client.post(
                    f"{base}/api/jobs",
                    json={
                        "mode": "storyboard",
                        "auto_deliver": False,
                        "storyboard": _make_sample_storyboard("SSE实时流测试").to_dict(),
                    },
                ) as resp:
                    assert resp.status == 202
                    created_id = (await resp.json())["data"]["job"]["job_id"]

                sse_events: list[str] = []
                async with client.get(f"{base}/api/jobs/{created_id}/events") as resp:
                    assert resp.status == 200
                    assert "text/event-stream" in resp.headers.get("Content-Type", "")
                    async for raw_line in resp.content:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if line.startswith("event:"):
                            sse_events.append(line.split(":", 1)[1].strip())
                        if "completed" in sse_events or "failed" in sse_events:
                            break
                assert "progress" in sse_events
                assert "completed" in sse_events

                # 9. POST /api/jobs/{id}/segments/{idx}/rerecord over HTTP
                async with client.post(
                    f"{base}/api/jobs/{created_id}/segments/0/rerecord",
                    json={"pan_start_deg": -70.0, "pan_end_deg": 70.0, "pause_after_sec": 0.4},
                ) as resp:
                    assert resp.status == 202
                    rr_body = (await resp.json())["data"]
                    assert rr_body["segment_index"] == 0
                for _ in range(100):
                    async with client.get(f"{base}/api/jobs/{created_id}") as resp:
                        j_st = (await resp.json())["data"]["job"]["status"]
                        if j_st in ("completed", "failed"):
                            break
                    await asyncio.sleep(0.05)
                assert j_st == "completed"

                # 10. Quick preset POST /api/jobs + POST /api/jobs/{id}/cancel over HTTP
                async with client.post(
                    f"{base}/api/jobs",
                    json={
                        "mode": "preset",
                        "preset_id": "rainy_fireplace",
                        "title": "快速预设取消测试",
                        "auto_deliver": False,
                        "video": {"output_format": "audio_only", "bokeh_density": 0},
                    },
                ) as resp:
                    assert resp.status == 202
                    quick_id = (await resp.json())["data"]["job"]["job_id"]
                async with client.post(f"{base}/api/jobs/{quick_id}/cancel") as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["status"] == "cancelled"

                # 11. DELETE /api/jobs/{id}
                async with client.delete(f"{base}/api/jobs/{created_id}?remove_files=true") as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["deleted"] is True
        finally:
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())


def test_builtin_skill_frontmatter_and_astrbot_discovery_validity() -> None:
    skill_md = REPO_ROOT / "skills" / "asmr-companion" / "SKILL.md"
    assert skill_md.is_file(), "skills/asmr-companion/SKILL.md must exist"
    text = skill_md.read_text(encoding="utf-8")

    assert text.startswith(("---\n", "---\r\n"))
    lines = text.splitlines()
    end_idx = lines.index("---", 1)
    frontmatter = yaml.safe_load("\n".join(lines[1:end_idx]))
    assert isinstance(frontmatter, dict)
    assert frontmatter.get("name") == "asmr-companion"
    desc = str(frontmatter.get("description") or "").strip()
    assert len(desc) >= 20
    assert "ASMR" in desc

    # Body must instruct immediate warm reply, bilingual JSON storyboard, and V2 director tools
    body = "\n".join(lines[end_idx + 1 :])
    assert "asmr_create_video" in body
    assert "asmr_list_sound_assets" in body
    assert "asmr_generate_sound_cue" in body
    assert "asmr_job_status" in body
    assert "asmr_rerecord_segment" in body
    assert "asmr_list_presets" in body
    assert "passthrough_binaural" in body
    assert "constant_carve" in body
    assert "text_spoken" in body
    assert "pan_start_deg" in body
    assert "distance_m" in body
    assert "sleep_whisper" in body
    assert "rainy_fireplace" in body
    assert "heartbeat_hug" in body
    assert "morning_soft" in body


def test_build_release_zip_under_32mib_and_compliant(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    try:
        import build_release

        out_zip = tmp_path / "astrbot_plugin_asmr_companion.zip"
        report = build_release.build_release_zip(REPO_ROOT, out_zip)
        assert report["ok"] is True
        assert out_zip.is_file()
        assert int(report["size_bytes"]) < 16 * 1024 * 1024

        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
            assert "astrbot_plugin_asmr_companion/main.py" in names
            assert "astrbot_plugin_asmr_companion/metadata.yaml" in names
            assert "astrbot_plugin_asmr_companion/_conf_schema.json" in names
            assert "astrbot_plugin_asmr_companion/THIRD_PARTY_NOTICES.md" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/ku100_hrir_3d_48k.npz" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/cc0_soundscapes_manifest.json" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/CC0_AUDIO_ATTRIBUTION.md" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/cc0_starter/rain_roof_cozy.ogg" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/cc0_starter/cc0_heartbeat_deep_sleep_50bpm.ogg" in names
            assert "astrbot_plugin_asmr_companion/asmr_companion/assets/tactile_starter/tactile_ear_cleaning_goose_feather.ogg" in names
            assert "astrbot_plugin_asmr_companion/skills/asmr-companion/SKILL.md" in names
            assert "astrbot_plugin_asmr_companion/logo.png" in names
            assert "astrbot_plugin_asmr_companion/pages/陪伴ASMR/index.html" in names
            assert "astrbot_plugin_asmr_companion/pages/陪伴ASMR/webaudio-hrtf.js" in names
            assert "astrbot_plugin_asmr_companion/pages/陪伴ASMR/app.js" in names
            assert "astrbot_plugin_asmr_companion/pages/陪伴ASMR/logo.png" in names
            assert not any("/tests/" in n or "/__pycache__/" in n or "/.git/" in n for n in names)
    finally:
        if str(REPO_ROOT / "tools") in sys.path:
            sys.path.remove(str(REPO_ROOT / "tools"))


def test_star_manager_isolated_package_import_and_assets(tmp_path: Path) -> None:
    """Verify AstrBot star_manager package-relative import in a clean python -I subprocess.

    Simulates AstrBot's exact plugin loader:
      __import__("data.plugins.astrbot_plugin_asmr_companion.main", fromlist=["main"])
    with ZERO plugin/repo directory on sys.path and ZERO sys.path mutation, and verifies
    both package-imported and top-level imports resolve all bundled assets identically.
    """
    fake_astrbot_root = tmp_path / "astrbot_home"
    plugin_dir = fake_astrbot_root / "data" / "plugins" / PLUGIN_ID
    plugin_dir.parent.mkdir(parents=True, exist_ok=True)

    # Copy plugin tree cleanly (no __init__.py in data/, data/plugins/, or plugin_dir)
    shutil.copytree(
        REPO_ROOT,
        plugin_dir,
        ignore=shutil.ignore_patterns(
            ".git",
            ".github",
            ".pytest_cache",
            ".ruff_cache",
            ".venv",
            "__pycache__",
            "build",
            "data",
            "dist",
            "tests",
            "tools",
            "*.pyc",
        ),
    )
    assert not (fake_astrbot_root / "data" / "__init__.py").exists()
    assert not (fake_astrbot_root / "data" / "plugins" / "__init__.py").exists()
    assert not (plugin_dir / "__init__.py").exists()

    probe_data_dir = tmp_path / "isolated_data"
    probe_script = r"""
import asyncio
import importlib
import json
import sys
from pathlib import Path

astrbot_root = Path(sys.argv[1]).resolve()
repo_root = Path(sys.argv[2]).resolve()
plugin_dir = Path(sys.argv[3]).resolve()
data_dir = Path(sys.argv[4]).resolve()

# Remove repo_root and plugin_dir if somehow present; add ONLY astrbot_root.
def _norm(p: str) -> str:
    try:
        return str(Path(p).resolve()).casefold()
    except Exception:
        return str(p).casefold()

forbidden = {_norm(str(repo_root)), _norm(str(plugin_dir))}
sys.path[:] = [p for p in sys.path if _norm(p) not in forbidden]
sys.path.insert(0, str(astrbot_root))
sys_path_before = list(sys.path)

# Exact AstrBot star_manager import mechanism:
mod = __import__("data.plugins.astrbot_plugin_asmr_companion.main", fromlist=["main"])
assert sys.path == sys_path_before, f"sys.path mutated during import: {sys.path}"
assert "asmr_companion" not in sys.modules, "Top-level asmr_companion leaked into sys.modules"
assert mod.__package__ == "data.plugins.astrbot_plugin_asmr_companion"

# Import every single submodule under the isolated package namespace to verify
# zero lingering absolute `from asmr_companion...` imports anywhere.
pkg_prefix = "data.plugins.astrbot_plugin_asmr_companion.asmr_companion"
pkg_root = plugin_dir / "asmr_companion"
imported_mods = []
for sub in ("", ".core", ".astrbot_host"):
    m = importlib.import_module(pkg_prefix + sub)
    imported_mods.append(m.__name__)
for py_file in sorted(pkg_root.rglob("*.py")):
    if "__pycache__" in py_file.parts or py_file.name == "__init__.py":
        continue
    rel_parts = py_file.relative_to(pkg_root).with_suffix("").parts
    full_name = pkg_prefix + "." + ".".join(rel_parts)
    m = importlib.import_module(full_name)
    imported_mods.append(m.__name__)

assert "asmr_companion" not in sys.modules, "Submodule leaked top-level asmr_companion"
assert sys.path == sys_path_before, "Submodule mutated sys.path"

# Instantiate plugin and verify Path(__file__).resolve() assets + loaders
plugin = mod.AsmrCompanionPlugin(data_dir=data_dir, start_embedded_server=False)
binaural_mod = importlib.import_module(pkg_prefix + ".core.binaural_dsp")
sound_assets_mod = importlib.import_module(pkg_prefix + ".core.sound_assets")
config_catalog_mod = importlib.import_module(pkg_prefix + ".core.config_catalog")

ku100_path = binaural_mod.get_builtin_ku100_asset_path().resolve()
ku100_hrtf = binaural_mod.load_builtin_ku100_hrtf(48000)
manifest_path = sound_assets_mod.DEFAULT_MANIFEST_PATH.resolve()
starter_dir = sound_assets_mod.DEFAULT_STARTER_DIR.resolve()
schema_path = config_catalog_mod.default_schema_path().resolve()
logo_path = plugin.web_router.logo_path.resolve()
pages_dir = plugin.web_router.pages_dir.resolve()
skill_path = (mod._PLUGIN_ROOT / "skills" / "asmr-companion" / "SKILL.md").resolve()

cfg = plugin.config_manager.get_config()

async def _list_assets():
    await plugin.job_store.initialize()
    try:
        return await plugin.sound_library.scan_library()
    finally:
        await plugin.terminate()

assets = asyncio.run(_list_assets())
sources = sorted({a.source for a in assets})

payload = {
    "package": mod.__package__,
    "plugin_root_matches": mod._PLUGIN_ROOT.resolve() == plugin_dir,
    "imported_count": len(imported_mods),
    "ku100_rel": ku100_path.relative_to(plugin_dir).as_posix(),
    "ku100_loaded": (
        ku100_hrtf is not None
        and ku100_hrtf.source_kind == "builtin_ku100"
        and int(ku100_hrtf.sample_rate) == 48000
        and len(ku100_hrtf.azimuths_deg) > 0
        and ku100_hrtf.hrir_left.size > 0
    ),
    "ku100_shape": list(ku100_hrtf.hrir_left.shape) if ku100_hrtf is not None else [],
    "manifest_rel": manifest_path.relative_to(plugin_dir).as_posix(),
    "manifest_exists": manifest_path.is_file(),
    "starter_rel": starter_dir.relative_to(plugin_dir).as_posix(),
    "starter_file_count": len([p for p in starter_dir.iterdir() if p.is_file()]),
    "schema_rel": schema_path.relative_to(plugin_dir).as_posix(),
    "schema_sections": sorted(cfg.keys()),
    "logo_rel": logo_path.relative_to(plugin_dir).as_posix(),
    "logo_exists": logo_path.is_file(),
    "pages_rel": pages_dir.relative_to(plugin_dir).as_posix(),
    "pages_index_exists": (pages_dir / "index.html").is_file(),
    "skill_rel": skill_path.relative_to(plugin_dir).as_posix(),
    "skill_exists": skill_path.is_file(),
    "asset_count": len(assets),
    "asset_sources": sources,
}
print(json.dumps(payload, ensure_ascii=True))
"""
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            "-c",
            probe_script,
            str(fake_astrbot_root),
            str(REPO_ROOT),
            str(plugin_dir),
            str(probe_data_dir),
        ],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Isolated star_manager import failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    iso = json.loads(proc.stdout.strip().splitlines()[-1])

    assert iso["package"] == f"data.plugins.{PLUGIN_ID}"
    assert iso["plugin_root_matches"] is True
    assert iso["imported_count"] >= 20
    assert iso["ku100_rel"] == "asmr_companion/assets/ku100_hrir_3d_48k.npz"
    assert iso["ku100_loaded"] is True
    assert len(iso["ku100_shape"]) == 3
    assert iso["manifest_rel"] == "asmr_companion/assets/cc0_soundscapes_manifest.json"
    assert iso["manifest_exists"] is True
    assert iso["starter_rel"] == "asmr_companion/assets/cc0_starter"
    assert iso["starter_file_count"] > 0
    assert iso["schema_rel"] == "_conf_schema.json"
    assert len(iso["schema_sections"]) == 9
    assert iso["logo_rel"] == "logo.png"
    assert iso["logo_exists"] is True
    assert iso["pages_rel"] == "pages/陪伴ASMR"
    assert iso["pages_index_exists"] is True
    assert iso["skill_rel"] == "skills/asmr-companion/SKILL.md"
    assert iso["skill_exists"] is True
    assert iso["asset_count"] > 0
    assert "cc0_starter" in iso["asset_sources"]
    assert "cc0_manifest" in iso["asset_sources"]

    # Verify top-level `import main` resolves identical relative asset paths and schema sections
    import main as top_main
    from asmr_companion.core import binaural_dsp as top_binaural
    from asmr_companion.core import config_catalog as top_catalog
    from asmr_companion.core import sound_assets as top_assets

    assert top_main._PLUGIN_ROOT.resolve() == REPO_ROOT.resolve()
    assert top_binaural.get_builtin_ku100_asset_path().resolve().relative_to(REPO_ROOT).as_posix() == iso["ku100_rel"]
    assert top_assets.DEFAULT_MANIFEST_PATH.resolve().relative_to(REPO_ROOT).as_posix() == iso["manifest_rel"]
    assert top_assets.DEFAULT_STARTER_DIR.resolve().relative_to(REPO_ROOT).as_posix() == iso["starter_rel"]
    assert top_catalog.default_schema_path().resolve().relative_to(REPO_ROOT).as_posix() == iso["schema_rel"]
    assert (top_main._PLUGIN_ROOT / iso["logo_rel"]).is_file()
    assert (top_main._PLUGIN_ROOT / iso["pages_rel"] / "index.html").is_file()
    assert (top_main._PLUGIN_ROOT / iso["skill_rel"]).is_file()
    top_plugin = top_main.AsmrCompanionPlugin(
        data_dir=tmp_path / "top_level_data",
        start_embedded_server=False,
    )
    assert sorted(top_plugin.config_manager.get_config().keys()) == iso["schema_sections"]
