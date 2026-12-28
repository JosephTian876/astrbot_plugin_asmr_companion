"""Regression tests for LLM tool-call resilience, spilled-arg recovery,
slim sound-asset listing, and live cover-regeneration status transitions.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import main as plugin_main
from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    AsmrSegment,
    AsmrStoryboard,
    BinauralConfig,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)


def _make_wav_bytes(duration_sec: float = 0.2, sr: int = 48000) -> bytes:
    n = max(16, int(round(duration_sec * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    sig = 0.2 * np.sin(2.0 * math.pi * 240.0 * t)
    pcm = (np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _make_png_bytes(color: tuple[int, int, int] = (48, 86, 160)) -> bytes:
    img = Image.new("RGB", (320, 180), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FastWavTtsProvider:
    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.calls = 0
        self.id = "FastVoice"
        self.provider_config = {"id": "FastVoice", "type": "mock_tts"}

    def meta(self) -> Any:
        return type("M", (), {"id": "FastVoice", "type": "mock_tts", "model": "mock"})()

    async def get_audio(self, text: str) -> str:
        _ = text
        self.calls += 1
        p = self.out_dir / f"seg_{self.calls}.wav"
        p.write_bytes(_make_wav_bytes(0.25))
        return str(p)


class _StubCepHostApi:
    def __init__(
        self,
        tmp_dir: Path,
        *,
        role_name: str = "星野",
        cover_started: asyncio.Event | None = None,
        cover_release: asyncio.Event | None = None,
    ) -> None:
        self.tmp_dir = tmp_dir
        self.role_name = role_name
        self.cover_started = cover_started
        self.cover_release = cover_release

    def is_live(self) -> bool:
        return True

    def register_extension(self, manifest: dict[str, Any]) -> dict[str, Any]:
        _ = manifest
        return {"ok": True, "extension_token": "tok_resilience"}

    def unregister_extension(self, ext_id: str, token: str = "") -> dict[str, Any]:
        _ = ext_id, token
        return {"ok": True}

    def get_extension_target(self, **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        return {
            "ok": True,
            "user_id": "u1",
            "role_id": "hoshino",
            "window_id": "win1",
            "authorization_version": "v1",
            "capabilities": ["role_identity.read", "media.image.generate"],
        }

    def get_role_public_identity(self, **kwargs: Any) -> dict[str, Any]:
        _ = kwargs
        return {"ok": True, "role_id": "hoshino", "display_name": self.role_name}

    def list_image_routes(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        _ = args, kwargs
        return {
            "ok": True,
            "default_route": "nai",
            "routes": [{"route_id": "nai", "label": "NovelAI", "backend": "nai", "available": True}],
        }

    async def generate_role_image(
        self, ext_id: str, token: str, req_dict: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]:
        _ = ext_id, token, req_dict, kwargs
        if self.cover_started is not None:
            self.cover_started.set()
        if self.cover_release is not None:
            await self.cover_release.wait()
        img_p = self.tmp_dir / "role_cover_gen.png"
        img_p.write_bytes(_make_png_bytes((90, 120, 210)))
        return {"ok": True, "image_path": str(img_p), "route_used": "nai"}


class _StubStar:
    def __init__(self, api: Any) -> None:
        self.root_dir_name = "astrbot_plugin_private_companion"
        self.activated = True
        self.star_cls = type("StubCompanionStar", (), {"extension_api": api})()


class _StubContext:
    def __init__(self, tts_provider: Any | None = None, cep_api: Any | None = None) -> None:
        self._tts = tts_provider
        self._star = _StubStar(cep_api) if cep_api is not None else None

    def get_registered_star(self, pid: str) -> Any:
        if pid == "astrbot_plugin_private_companion":
            return self._star
        return None

    def get_provider_by_id(self, pid: str) -> Any | None:
        if self._tts is not None and getattr(self._tts, "id", "") == pid:
            return self._tts
        return None

    def get_all_tts_providers(self) -> list[Any]:
        return [self._tts] if self._tts is not None else []

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._tts

    def get_using_tts_provider(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._tts


def _make_fake_event(uid: str = "u1") -> Any:
    return type(
        "FakeEvent",
        (),
        {
            "unified_msg_origin": f"onebot_qq:FriendMessage:{uid}",
            "get_sender_id": lambda self: uid,
        },
    )()


def test_parse_tolerant_json_payload_and_spilled_kwargs() -> None:
    # 1. Exact rowid=53417 [ASP] unclosed-quote spilled suffix
    segs = [{"text_spoken": f"第{i}句贴耳轻语。", "pause_after_sec": 1.2} for i in range(28)]
    spilled_raw = json.dumps(segs, ensure_ascii=False) + ",target_duration_min:5,title:"
    parsed, rem = plugin_main._parse_tolerant_json_payload(spilled_raw)
    assert isinstance(parsed, list) and len(parsed) == 28
    assert rem == ",target_duration_min:5,title:"
    recovered = plugin_main._extract_spilled_tool_kwargs(rem)
    assert recovered == {"target_duration_min": 5.0}

    # 2. Spilled quoted Chinese title + visual_theme + preset_id (including comma inside title!)
    rem_quoted = (
        ',target_duration_min:7.5,title:"冬夜耳语, 贴胸哄睡",'
        'visual_theme:"rain_window",preset_id:"heartbeat_hug"}'
    )
    rec_quoted = plugin_main._extract_spilled_tool_kwargs(rem_quoted)
    assert rec_quoted == {
        "target_duration_min": 7.5,
        "title": "冬夜耳语, 贴胸哄睡",
        "visual_theme": "rain_window",
        "preset_id": "heartbeat_hug",
    }

    # 3. Escaped outer JSON quotes + invalid visual_theme/preset_id safely ignored
    rem_esc = (
        '\\",\\"target_duration_min\\":-3,\\"title\\":\\"冬夜耳语\\",'
        '\\"visual_theme\\":\\"invalid_theme\\",\\"preset_id\\":\\"bad_preset\\"}'
    )
    rec_esc = plugin_main._extract_spilled_tool_kwargs(rem_esc)
    assert rec_esc == {"title": "冬夜耳语"}

    # 4. Native list/dict containers pass straight through
    native_list = [{"text_spoken": "晚安。"}]
    p_list, r_list = plugin_main._parse_tolerant_json_payload(native_list)
    assert p_list is native_list and r_list == ""

    native_dict = {"title": "包装标题", "segments": native_list}
    p_dict, r_dict = plugin_main._parse_tolerant_json_payload(native_dict)
    assert p_dict == native_dict and r_dict == ""


def test_rowid_53417_asp_spilled_args_and_non_crashing_tool_defaults(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        prov = _FastWavTtsProvider(tts_dir)
        cep_api = _StubCepHostApi(tmp_path, role_name="星野")
        ctx = _StubContext(tts_provider=prov, cep_api=cep_api)
        event = _make_fake_event("100001")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "plugin_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()

        try:
            # 1. Exact rowid=53417 reproduction: title OMITTED + 28 segments + spilled suffix
            segs_28 = [
                {
                    "text_spoken": f"おやすみ、そばにいるよ（{i}）。",
                    "text_subtitle_secondary": f"晚安，我就在你身边（{i}）。",
                    "pause_after_sec": 1.3,
                    "pan_start_deg": -65.0 if i % 2 == 0 else 65.0,
                    "pan_end_deg": -60.0 if i % 2 == 0 else 60.0,
                    "distance_m": 0.16,
                    "voice_style": "whisper",
                }
                for i in range(28)
            ]
            spilled_segments = (
                json.dumps(segs_28, ensure_ascii=False) + ",target_duration_min:5,title:"
            )
            res_53417 = json.loads(
                await plugin.asmr_create_video(
                    event,
                    segments_json=spilled_segments,
                    preset_id="heartbeat_hug",
                    auto_deliver=False,
                )
            )
            assert res_53417["ok"] is True, res_53417
            assert res_53417["segment_count"] == 28
            assert res_53417["title"] == "星野 · 贴胸心跳"
            job_53417 = await plugin.job_store.get_job(res_53417["job_id"])
            assert job_53417 is not None
            assert job_53417.storyboard.target_duration_min == pytest.approx(5.0)
            assert job_53417.title == "星野 · 贴胸心跳"

            # 2. Spilled title:"冬夜耳语" + visual_theme recovery + tolerant layers/foley
            segs_1 = json.dumps(
                [{"text_spoken": "静かな雪の夜だね。", "pause_after_sec": 1.0}],
                ensure_ascii=False,
            )
            res_spilled_title = json.loads(
                await plugin.asmr_create_video(
                    event,
                    segments_json=segs_1 + ',target_duration_min:6,title:"冬夜耳语",visual_theme:"rain_window"',
                    audio_layers_json='[{"asset_id":"cc0_rain_roof_cozy","spatial_mode":"stereo_bed"}],extra:1',
                    foley_cues_json=[
                        {
                            "asset_id": "cc0_fabric_blanket_soft",
                            "category": "fabric",
                            "anchor_segment_index": 0,
                            "anchor_phase": "during",
                            "spatial_mode": "hrtf_mono",
                        }
                    ],  # type: ignore[arg-type]
                    auto_deliver=False,
                )
            )
            assert res_spilled_title["ok"] is True, res_spilled_title
            assert res_spilled_title["title"] == "冬夜耳语"
            assert res_spilled_title["audio_layer_count"] == 1
            assert res_spilled_title["foley_cue_count"] == 1
            job_st = await plugin.job_store.get_job(res_spilled_title["job_id"])
            assert job_st is not None
            assert job_st.storyboard.target_duration_min == pytest.approx(6.0)
            assert job_st.storyboard.video.visual_theme == "rain_window"

            # 3. Standalone (detached CEP) blank title synthesizes graceful fallback
            plugin.cep_bridge.detach(mark_terminated=False)
            res_standalone = json.loads(
                await plugin.asmr_create_video(
                    event,
                    segments_json={"segments": [{"text_spoken": "ゆっくり休んで。"}]},  # type: ignore[arg-type]
                    preset_id="rainy_fireplace",
                    auto_deliver=False,
                )
            )
            assert res_standalone["ok"] is True, res_standalone
            assert res_standalone["title"] == "陪伴ASMR · 雨夜壁炉"

            # 4. Omitted args across ALL tools return clean JSON error (ZERO TypeError!)
            r_empty_create = json.loads(await plugin.asmr_create_video(event))
            assert r_empty_create["ok"] is False
            r_empty_cue = json.loads(await plugin.asmr_generate_sound_cue(event))
            assert r_empty_cue["ok"] is False
            r_empty_rr = json.loads(await plugin.asmr_rerecord_segment(event))
            assert r_empty_rr["ok"] is False
            r_neg_rr = json.loads(await plugin.asmr_rerecord_segment(event, job_id="asmr_missing"))
            assert r_neg_rr["ok"] is False
            r_empty_cov = json.loads(await plugin.asmr_regenerate_cover(event))
            assert r_empty_cov["ok"] is False
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_asmr_list_sound_assets_compact_payload_size_and_fidelity(tmp_path: Path) -> None:
    async def _run() -> None:
        plugin = plugin_main.AsmrCompanionPlugin(
            context=_StubContext(),
            data_dir=tmp_path / "compact_assets_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        event = _make_fake_event("u_compact")

        try:
            # Import 20 realistic custom assets on top of the 11 bundled CC0 starters
            wav_bytes = _make_wav_bytes(0.2)
            for i in range(20):
                await plugin.sound_library.import_custom_bytes(
                    f"custom_trigger_{i:02d}.wav",
                    wav_bytes,
                    title_zh=f"细腻双耳轻柔触发音素材第{i:02d}号",
                    category="ear_cleaning" if i % 2 == 0 else "foley",
                    spatial_mode="passthrough_binaural" if i % 2 == 0 else "hrtf_mono",
                    tags_zh=("采耳", "贴耳", "绒毛", "酥麻"),
                    default_mirror_ears=(i == 0),
                )

            raw_compact = await plugin.asmr_list_sound_assets(event, include_downloadable=True)
            data = json.loads(raw_compact)
            assert data["ok"] is True
            assert data["total"] == 30
            assert len(raw_compact) < 6000, f"Payload too large: {len(raw_compact)} chars"
            assert ", " not in raw_compact  # compact separators=(",", ":")

            # Verify exact fidelity rules from #944
            first = data["assets"][0]
            assert "asset_id" in first and "title_zh" in first
            assert "category" in first and "spatial_mode" in first and "source" in first
            assert "license" not in first and "title_en" not in first
            assert "ready" not in first  # ready=True omitted as default

            # default_mirror_ears emitted ONLY when True
            mirrored = [a for a in data["assets"] if a.get("default_mirror_ears") is True]
            non_mirrored = [a for a in data["assets"] if "default_mirror_ears" not in a]
            assert len(mirrored) == 1
            assert len(non_mirrored) == 29

            # Verify duration_sec preserved for CC0 starter assets that have duration metadata
            with_dur = [a for a in data["assets"] if "duration_sec" in a]
            assert len(with_dur) >= 1

            # Verify ready=False IS emitted for downloadable manifest entries
            dl_only = json.loads(
                await plugin.asmr_list_sound_assets(
                    event, query="cc0_rain_quiet_thunder", include_downloadable=True
                )
            )
            assert dl_only["ok"] is True
            assert any(
                a["asset_id"] == "cc0_rain_quiet_thunder" and a.get("ready") is False
                for a in dl_only["assets"]
            )
            # Verify WebUI SoundAssetLibrary still preserves full license/title_en/attribution untouched
            full_matches = await plugin.sound_library.search_assets("", kind="audio", limit=100)
            assert any(
                m.asset.license and m.asset.title_en and m.asset.attribution
                for m in full_matches
            )
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_regenerate_cover_updates_live_sqlite_status_from_completed_to_rendering(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        workspace = tmp_path / "ws"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cover_started = asyncio.Event()
        cover_release = asyncio.Event()

        cep_api = _StubCepHostApi(
            tmp_path,
            role_name="星野",
            cover_started=cover_started,
            cover_release=cover_release,
        )
        tts_prov = _FastWavTtsProvider(tts_dir)
        ctx = _StubContext(tts_provider=tts_prov, cep_api=cep_api)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "cep": {"auto_generate_role_cover": False},
                "video_delivery": {
                    "output_format": "mp4",
                    "resolution": "480p",
                    "video_fps": 15,
                    "encoder_preference": "libx264",
                    "auto_deliver_chat": False,
                },
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        tts_adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        assert cep.try_attach() is True
        runner = AsmrJobRunner(workspace, store, tts_adapter, cfg_mgr, cep_bridge=cep, context=ctx)

        try:
            sb = AsmrStoryboard(
                title="Live Status Transition Test",
                segments=[AsmrSegment(index=0, text_spoken="おやすみ。", pause_after_sec=0.3)],
                binaural=BinauralConfig(sample_rate=48000),
                soundscape=SoundscapeConfig(ambient_mix_percent=0.0, prefer_real_assets=False),
                subtitle_style=SubtitleStyleConfig(mode="bilingual_jp_zh", burn_in=False),
                video=VideoRenderConfig(
                    output_format="mp4",
                    resolution="480p",
                    fps=15,
                    encoder_preference="libx264",
                    ken_burns_enabled=False,
                    bokeh_density=0,
                    audio_glow_bar_enabled=False,
                ),
            )
            job = await runner.submit_storyboard(sb, owner_id="u1", auto_deliver=False)
            task = runner._tasks.get(job.job_id)
            if task is not None:
                await task

            done_job = await store.get_job(job.job_id)
            assert done_job is not None and done_job.status == "completed"

            # Start cover regeneration with wait=False and pause inside CEP cover generation
            in_flight = await runner.regenerate_cover(
                job.job_id,
                mode="cep",
                preferred_route="nai",
                auto_deliver=False,
                wait=False,
            )
            # Persisted SQLite status MUST transition immediately from completed -> rendering!
            assert in_flight.status == "rendering"
            assert in_flight.progress is not None
            assert in_flight.progress.progress_percent >= 75.0

            await asyncio.wait_for(cover_started.wait(), timeout=10.0)
            mid_job = await store.get_job(job.job_id)
            assert mid_job is not None
            assert mid_job.status == "rendering"
            assert mid_job.progress is not None
            assert mid_job.progress.progress_percent == pytest.approx(78.0)

            cover_release.set()
            regen_task = runner._tasks.get(job.job_id)
            if regen_task is not None:
                await regen_task

            finished = await store.get_job(job.job_id)
            assert finished is not None
            assert finished.status == "completed"
            assert finished.metrics["cover_source"] == "cep_role_cover"
            assert tts_prov.calls == 1
        finally:
            cover_release.set()
            await runner.shutdown()
            cep.detach(mark_terminated=True)

    asyncio.run(_run())
