"""Comprehensive V2.0 Wave B1 tests: 99-key SSOT, 4-state secrets, KU100+CC0+M/S pipeline,
neural TTS whisper/breath routing & subtitle sanitization, V2 LLM director tools,
and V2 REST + Dashboard /api/assets/* & /api/recipes endpoints.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import wave
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest

import main as plugin_main
from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import (
    SCHEMA_SECTIONS,
    SECRET_KEYS,
    AsmrConfigManager,
    build_configs_from_plugin_and_preset,
    build_t2a_configs_from_plugin_config,
)
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import (
    ALT_API_PREFIX,
    PAGE_API_PREFIX,
    AsmrWebRouter,
    AsmrWebServer,
)
from asmr_companion.core.config_catalog import (
    export_search_catalog_payload,
    flatten_schema_leaf_keys,
    load_schema_dict,
    search_catalog,
    verify_schema_catalog_parity,
)
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    AsmrSegment,
    AsmrStoryboard,
    AudioLayerSpec,
    BinauralConfig,
    FoleyCueSpec,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import (
    AsmrRenderPipeline,
    PipelineOptions,
    SynthesizedAudio,
    read_pcm_wav_sync,
    write_pcm16_wav_sync,
)
from asmr_companion.core.sound_assets import SoundAsset, SoundAssetLibrary
from asmr_companion.core.t2a_providers import (
    DEFAULT_BASE_URLS,
    DEFAULT_MODEL_IDS,
    FreesoundClip,
    PluggableT2AClient,
    T2AResult,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_stereo_wav_bytes(
    *,
    duration_sec: float = 0.25,
    sr: int = 48000,
    left_freq: float = 440.0,
    right_freq: float = 0.0,
    left_amp: float = 0.35,
    right_amp: float = 0.0,
) -> bytes:
    n = max(16, int(round(duration_sec * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    l_ch = (left_amp * np.sin(2.0 * math.pi * left_freq * t)) if left_freq > 0 else np.zeros(n)
    r_ch = (right_amp * np.sin(2.0 * math.pi * right_freq * t)) if right_freq > 0 else np.zeros(n)
    stereo = np.stack([l_ch, r_ch], axis=1)
    pcm = (np.clip(stereo.reshape(-1), -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class _RecordingTtsProvider:
    def __init__(self, pid: str, ptype: str, out_dir: Path, *, fail: bool = False) -> None:
        self.id = pid
        self.out_dir = out_dir
        self.fail = fail
        self.provider_config = {"id": pid, "type": ptype}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        if self.fail:
            raise RuntimeError(f"forced_error_{self.id}")
        sr = 48000
        t = np.arange(int(sr * 0.35), dtype=np.float32) / float(sr)
        wav = 0.22 * np.sin(2.0 * np.pi * 240.0 * t).astype(np.float32)
        out_p = self.out_dir / f"{self.id}_{len(self.calls)}.wav"
        write_pcm16_wav_sync(out_p, wav, sr)
        return str(out_p)


class _StubHostContext:
    def __init__(self, providers: dict[str, Any] | None = None) -> None:
        self._providers = dict(providers or {})
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []
        self.sent: list[tuple[str, Any]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        return self._providers.get(pid)

    def get_all_tts_providers(self) -> list[Any]:
        return list(self._providers.values())

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return next(iter(self._providers.values()), None)

    def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered_web_apis.append((route, handler, list(methods), desc))

    async def send_message(self, umo: str, chain: Any) -> bool:
        self.sent.append((umo, chain))
        return True


def test_v2_99_keys_9_sections_110_catalog_entries_exact_contract() -> None:
    schema = load_schema_dict()
    assert tuple(schema.keys()) == SCHEMA_SECTIONS
    assert len(SCHEMA_SECTIONS) == 9
    assert "ai_soundscape" in schema

    flat = flatten_schema_leaf_keys(schema)
    assert len(flat) == 101

    # Exact updated default & all 26 new V2 keys
    assert flat["soundscape.ducking_depth_db"]["spec"]["default"] == 0.0
    required_v2_keys = {
        "binaural.hrtf_mode",
        "binaural.enable_nearfield_dvf",
        "binaural.default_elevation_deg",
        "soundscape.mix_mode",
        "soundscape.ms_carve_depth_db",
        "soundscape.ms_carve_freq_hz",
        "soundscape.room_preset",
        "soundscape.room_wet_voice",
        "soundscape.room_wet_foley",
        "soundscape.prefer_real_assets",
        "tts.enable_inline_vocal_tags",
        "tts.tts_tag_dialect",
        "tts.whisper_provider_id",
        "tts.soft_breath_provider_id",
        "ai_soundscape.t2a_enabled",
        "ai_soundscape.t2a_provider",
        "ai_soundscape.t2a_fallback_provider",
        "ai_soundscape.t2a_api_key",
        "ai_soundscape.t2a_base_url",
        "ai_soundscape.t2a_auth_header_mode",
        "ai_soundscape.t2a_model_id",
        "ai_soundscape.t2a_prompt_influence",
        "ai_soundscape.t2a_default_loop_sec",
        "ai_soundscape.t2a_timeout_sec",
        "ai_soundscape.freesound_api_key",
        "ai_soundscape.max_asset_upload_mb",
    }
    assert required_v2_keys <= set(flat.keys())

    parity = verify_schema_catalog_parity(schema)
    assert parity.ok, f"Parity failed: {parity}"
    assert parity.schema_count == 101
    assert parity.catalog_setting_count == 101

    payload = export_search_catalog_payload(schema)
    assert payload["version"] == "2.0"
    assert payload["total"] == 112
    panel_ids = [e["id"] for e in payload["entries"] if e["kind"] == "panel"]
    assert panel_ids == [
        "panel:gallery",
        "panel:studio",
        "panel:spatial",
        "panel:assets",
        "panel:settings",
        "panel:linkage",
        "panel:presets",
    ]
    for query, expected in (
        ("302", "ai_soundscape.t2a_provider"),
        ("ku100", "binaural.hrtf_mode"),
        ("eryu", "tts.enable_inline_vocal_tags"),
        ("caier", "panel:assets"),
        ("miyao", "ai_soundscape.t2a_api_key"),
        ("shanbi", "soundscape.ducking_depth_db"),
        ("ms", "soundscape.ms_carve_depth_db"),
        ("fangjian", "soundscape.room_preset"),
        ("freesound", "ai_soundscape.freesound_api_key"),
    ):
        hits = [r.entry.id for r in search_catalog(query, limit=10)]
        assert expected in hits, f"Query {query!r} missed {expected!r} in {hits}"


def test_v2_four_state_secret_protection_config_and_http(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "ws"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        ctx = _StubHostContext()
        tts = MultiTtsAdapter(ctx, cfg_mgr.get_config)
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, tts, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts,
            cep_bridge=cep,
        )
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"
        secret_t2a = "sk-302-secret-live-1234"
        secret_fs = "fs-token-9988-zyx4"

        try:
            async with aiohttp.ClientSession() as client:
                # State 1: Initially unconfigured
                async with client.get(f"{base}/api/config") as r1:
                    assert r1.status == 200
                    d1 = (await r1.json())["data"]
                    assert d1["config"]["ai_soundscape"]["t2a_api_key"] == ""
                    assert d1["config"]["ai_soundscape"]["freesound_api_key"] == ""
                    assert d1["secrets"]["ai_soundscape.t2a_api_key"] == {
                        "configured": False,
                        "last4": "",
                        "masked": "",
                    }
                    assert d1["secrets"]["ai_soundscape.freesound_api_key"] == {
                        "configured": False,
                        "last4": "",
                        "masked": "",
                    }
                    assert len(d1["schema_sections"]) == 9

                # State 2: Save both secrets -> masked in response, NEVER plaintext leaked!
                async with client.post(
                    f"{base}/api/config",
                    json={
                        "ai_soundscape": {
                            "t2a_enabled": True,
                            "t2a_api_key": secret_t2a,
                            "freesound_api_key": secret_fs,
                        }
                    },
                ) as r2:
                    assert r2.status == 200
                    raw_text = await r2.text()
                    assert secret_t2a not in raw_text
                    assert secret_fs not in raw_text
                    d2 = json.loads(raw_text)["data"]
                    assert d2["config"]["ai_soundscape"]["t2a_api_key"] == ""
                    assert d2["config"]["ai_soundscape"]["freesound_api_key"] == ""
                    assert d2["secrets"]["ai_soundscape.t2a_api_key"] == {
                        "configured": True,
                        "last4": "1234",
                        "masked": "****1234",
                    }
                    assert d2["secrets"]["ai_soundscape.freesound_api_key"] == {
                        "configured": True,
                        "last4": "zyx4",
                        "masked": "****zyx4",
                    }
                # Internal server runtime holds real keys
                assert cfg_mgr.get_value("ai_soundscape.t2a_api_key") == secret_t2a
                assert cfg_mgr.get_value("ai_soundscape.freesound_api_key") == secret_fs

                # State 3: Updating unrelated config OR sending blank "" MUST PRESERVE secrets!
                async with client.put(
                    f"{base}/api/config",
                    json={
                        "binaural": {"default_elevation_deg": 15.0},
                        "ai_soundscape": {"t2a_api_key": "", "freesound_api_key": ""},
                    },
                ) as r3:
                    assert r3.status == 200
                    d3 = (await r3.json())["data"]
                    assert d3["config"]["binaural"]["default_elevation_deg"] == pytest.approx(15.0)
                    assert d3["secrets"]["ai_soundscape.t2a_api_key"]["masked"] == "****1234"
                    assert d3["secrets"]["ai_soundscape.freesound_api_key"]["masked"] == "****zyx4"
                assert cfg_mgr.get_value("ai_soundscape.t2a_api_key") == secret_t2a
                assert cfg_mgr.get_value("ai_soundscape.freesound_api_key") == secret_fs

                # State 4: Explicit clear_secrets removes ONLY the requested key
                async with client.patch(
                    f"{base}/api/config",
                    json={"clear_secrets": ["ai_soundscape.t2a_api_key"]},
                ) as r4:
                    assert r4.status == 200
                    d4 = (await r4.json())["data"]
                    assert d4["secrets"]["ai_soundscape.t2a_api_key"]["configured"] is False
                    assert d4["secrets"]["ai_soundscape.freesound_api_key"]["masked"] == "****zyx4"
                assert cfg_mgr.get_value("ai_soundscape.t2a_api_key") == ""
                assert cfg_mgr.get_value("ai_soundscape.freesound_api_key") == secret_fs

                # Unknown key in clear_secrets -> 422
                async with client.post(
                    f"{base}/api/config",
                    json={"clear_secrets": ["general.enabled"]},
                ) as r_bad:
                    assert r_bad.status == 422
        finally:
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())
    assert SECRET_KEYS == ("ai_soundscape.t2a_api_key", "ai_soundscape.freesound_api_key")


def test_v2_tts_whisper_breath_tags_style_routing_and_subtitle_sanitization(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts_out"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "tts": {
                    "primary_tts_provider_id": "EdgeNormal",
                    "whisper_provider_id": "FishAudioDrama3",
                    "soft_breath_provider_id": "AlmoonBreath",
                    "fallback_tts_provider_ids": ["EdgeNormal"],
                    "enable_inline_vocal_tags": True,
                    "tts_tag_dialect": "auto",
                }
            }
        )

        whisper_prov = _RecordingTtsProvider("FishAudioDrama3", "fishaudio_tts_api", tts_dir)
        breath_prov = _RecordingTtsProvider("AlmoonBreath", "fishaudio_tts_api", tts_dir, fail=True)
        normal_prov = _RecordingTtsProvider("EdgeNormal", "edge_tts", tts_dir)

        ctx = _StubHostContext(
            {
                "FishAudioDrama3": whisper_prov,
                "AlmoonBreath": breath_prov,
                "EdgeNormal": normal_prov,
            }
        )
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=tmp_path / "tmp_dec")

        # 1. Whisper segment routes to whisper_provider_id & injects [ひそひそ声]<whisper> + softens ！
        seg_w = AsmrSegment(
            index=0,
            text_spoken="ねえ、おやすみ！",
            text_subtitle_primary="[ひそひそ声]<whisper>ねえ、おやすみ！</whisper>",
            text_subtitle_secondary="[sigh]<soft>呐，晚安！</soft>",
            voice_style="whisper",
            delivery_cues=["sigh", "soft"],
            distance_m=0.20,
            distance_end_m=0.14,
            elevation_deg=10.0,
        )
        synth_w = await adapter.synthesize_segment(seg_w)
        assert synth_w.provider_id == "FishAudioDrama3"
        assert len(whisper_prov.calls) == 1
        sent_w = whisper_prov.calls[0]
        assert "[ひそひそ声]" in sent_w
        assert "[sigh]" in sent_w
        assert "<whisper>" in sent_w and "</whisper>" in sent_w
        assert "！" not in sent_w

        # 2. soft_breath tries AlmoonBreath (fails), falls back to EdgeNormal where tags are STRIPPED!
        seg_b = AsmrSegment(
            index=1,
            text_spoken="[exhale]<soft>慢慢呼吸哦</soft>",
            voice_style="soft_breath",
            delivery_cues=["exhale", "slow"],
        )
        synth_b = await adapter.synthesize_segment(seg_b)
        assert synth_b.provider_id == "EdgeNormal"
        assert len(breath_prov.calls) == 1
        assert "[exhale]" in breath_prov.calls[0]
        assert len(normal_prov.calls) == 1
        assert normal_prov.calls[0] == "慢慢呼吸哦"

        # 3. Verify checkpoint hash changes when voice_style or delivery_cues change
        h_normal = AsmrSegment(index=0, text_spoken="晚安", voice_style="normal").checkpoint_hash()
        h_whisper = AsmrSegment(index=0, text_spoken="晚安", voice_style="whisper").checkpoint_hash()
        h_sigh = AsmrSegment(
            index=0, text_spoken="晚安", voice_style="whisper", delivery_cues=["sigh"]
        ).checkpoint_hash()
        assert h_normal != h_whisper != h_sigh

        # 4. Run full V2 pipeline with KU100 + CC0 starter FLAC + constant_carve + passthrough_binaural foley + subtitle sanitization!
        workspace = tmp_path / "ws_v2"
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        lib = SoundAssetLibrary(workspace / "sound_library")

        # Import a synthetic left-ear-only KU100 binaural ear-cleaning WAV to prove passthrough + mirror_ears!
        ku100_bytes = _make_stereo_wav_bytes(
            duration_sec=0.30, sr=48000, left_freq=880.0, right_freq=0.0, left_amp=0.45, right_amp=0.0
        )
        ku100_asset = await lib.import_custom_bytes(
            "ku100_feather_ear_cleaning.wav",
            ku100_bytes,
            title_zh="KU100 羽毛采耳",
            category="ear_cleaning",
            spatial_mode="passthrough_binaural",
        )
        assert ku100_asset.spatial_mode == "passthrough_binaural"

        sb = AsmrStoryboard(
            title="V2全链路声学验证",
            preset_id="rainy_fireplace",
            language_pair="ja-zh",
            segments=[seg_w],
            binaural=BinauralConfig(
                enabled=True,
                sample_rate=48000,
                hrtf_mode="auto_ku100",
                enable_nearfield_dvf=True,
                default_elevation_deg=5.0,
            ),
            soundscape=SoundscapeConfig(
                ambient_mix_percent=35.0,
                rain=0.5,
                fireplace=0.4,
                fabric=0.25,
                ducking_depth_db=0.0,
                mix_mode="constant_carve",
                ms_carve_depth_db=-2.5,
                ms_carve_freq_hz=2500.0,
                room_preset="warm_bedroom",
                room_wet_voice=0.05,
                room_wet_foley=0.16,
                prefer_real_assets=True,
            ),
            audio_layers=[],
            foley_cues=[
                FoleyCueSpec(
                    asset_id=ku100_asset.asset_id,
                    category="ear_cleaning",
                    anchor_segment_index=0,
                    anchor_phase="after_pause",
                    offset_sec=0.0,
                    spatial_mode="passthrough_binaural",
                    mirror_ears=True,
                    gain_db=-2.0,
                )
            ],
            subtitle_style=SubtitleStyleConfig(
                mode="bilingual_jp_zh", burn_in=False, export_markdown=True
            ),
            video=VideoRenderConfig(output_format="audio_only", bokeh_density=0),
        )

        # Round-trip serialization check for V2 storyboard fields
        sb_roundtrip = AsmrStoryboard.from_dict(sb.to_dict())
        assert sb_roundtrip.segments[0].voice_style == "whisper"
        assert sb_roundtrip.segments[0].delivery_cues == ["sigh", "soft"]
        assert sb_roundtrip.segments[0].distance_end_m == pytest.approx(0.14)
        assert sb_roundtrip.segments[0].elevation_deg == pytest.approx(10.0)
        assert len(sb_roundtrip.foley_cues) == 1
        assert sb_roundtrip.foley_cues[0].mirror_ears is True

        pipeline = AsmrRenderPipeline(
            workspace,
            store,
            options=PipelineOptions(keep_intermediate_wav=True),
            sound_library=lib,
        )

        async def _mock_tts(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            _ = attempt
            return await adapter.synthesize_segment(seg)

        job = await pipeline.run(sb_roundtrip, _mock_tts)
        assert job.status == "completed", job.error
        assert job.metrics["hrtf_backend"] == "builtin_ku100"
        assert job.metrics["used_builtin_ku100"] is True
        assert job.metrics["mix_mode"] == "constant_carve"
        assert job.metrics["room_preset"] == "warm_bedroom"
        assert "cc0_rain_roof_cozy" in job.metrics["real_assets_used"]
        assert "cc0_fireplace_crackle" in job.metrics["real_assets_used"]
        assert ku100_asset.asset_id in job.metrics["real_assets_used"]
        assert job.metrics["foley_cues_rendered"] >= 1

        # Verify master WAV is finite stereo 48kHz
        wav_data, wav_sr = read_pcm_wav_sync(job.outputs["wav"])
        assert wav_sr == 48000
        assert wav_data.ndim == 2 and wav_data.shape[1] == 2
        assert np.all(np.isfinite(wav_data))

        # Verify ZERO vocal control tags leaked into .ass or .md subtitles!
        ass_text = Path(job.outputs["ass"]).read_text(encoding="utf-8")
        md_text = Path(job.outputs["md"]).read_text(encoding="utf-8")
        for forbidden in ("[ひそひそ声]", "<whisper>", "</whisper>", "[sigh]", "<soft>", "</soft>"):
            assert forbidden not in ass_text, f"Leaked {forbidden} into .ass"
            assert forbidden not in md_text, f"Leaked {forbidden} into .md"
        assert "ねえ、おやすみ！" in ass_text
        assert "呐，晚安！" in ass_text
        assert "ねえ、おやすみ！" in md_text

    asyncio.run(_run())


def test_v2_rest_dashboard_assets_t2a_freesound_recipes_and_llm_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        prov = _RecordingTtsProvider("FishAudioV2", "fishaudio_tts_api", tts_dir)
        ctx = _StubHostContext({"FishAudioV2": prov})
        unrelated_route = ("/third_party/keep", lambda: {"ok": True}, ["GET"], "keep")
        ctx.registered_web_apis.append(unrelated_route)

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "plugin_data",
            web_port=0,
            start_embedded_server=True,
        )
        await plugin.initialize()
        base = plugin.web_server.base_url

        # Verify all V2 Dashboard routes registered
        reg_paths = {r[0] for r in ctx.registered_web_apis}
        for suffix in (
            "/assets",
            "/assets/upload",
            "/assets/download-manifest",
            "/assets/freesound/search",
            "/assets/freesound/cache",
            "/assets/generate-t2a",
            "/assets/<asset_id>/update",
            "/assets/<asset_id>",
            "/assets/<asset_id>/delete",
            "/assets/<asset_id>/audio",
            "/recipes",
            "/recipes/<recipe_id>/delete",
        ):
            assert f"{PAGE_API_PREFIX}{suffix}" in reg_paths
            assert f"{ALT_API_PREFIX}{suffix}" in reg_paths

        event = type(
            "Evt",
            (),
            {"unified_msg_origin": "aiocqhttp:FriendMessage:777", "get_sender_id": lambda self: "u777"},
        )()

        try:
            async with aiohttp.ClientSession() as client:
                # 1. GET /api/assets lists bundled CC0 starter stems + manifest HRTFs
                async with client.get(f"{base}/api/assets") as resp:
                    assert resp.status == 200
                    adata = (await resp.json())["data"]
                    ids = {a["asset_id"] for a in adata["assets"]}
                    assert "cc0_rain_roof_cozy" in ids
                    assert "cc0_fireplace_crackle" in ids
                    assert adata["counts"]["hrtf"] >= 1
                    assert all("local_path" not in a for a in adata["assets"])

                # 2. POST /api/assets/upload (valid KU100 WAV + reject fake magic bytes)
                wav_bytes = _make_stereo_wav_bytes(duration_sec=0.2, left_freq=520.0, left_amp=0.3)
                async with client.post(
                    f"{base}/api/assets/upload",
                    json={
                        "filename": "my_ku100_ear_brushing.wav",
                        "data_base64": base64.b64encode(wav_bytes).decode("ascii"),
                        "title_zh": "KU100 轻柔擦音",
                        "category": "ear_brushing",
                        "tags_zh": ["擦音", "揉耳"],
                    },
                ) as resp:
                    assert resp.status == 201
                    up_asset = (await resp.json())["data"]["asset"]
                    up_id = up_asset["asset_id"]
                    assert up_asset["spatial_mode"] == "passthrough_binaural"
                    assert up_asset["deletable"] is True
                    signed_audio_url = up_asset["signed_audio_url"]
                    assert "?sig=" in signed_audio_url

                async with client.post(
                    f"{base}/api/assets/upload",
                    json={
                        "filename": "fake.wav",
                        "data_base64": base64.b64encode(b"NOT_A_WAV_FILE_PAYLOAD").decode("ascii"),
                    },
                ) as resp_bad:
                    assert resp_bad.status == 422

                # 3. POST /api/assets/{asset_id}/update
                async with client.post(
                    f"{base}/api/assets/{up_id}/update",
                    json={"title_zh": "KU100 轻柔刷耳（更新）", "mirror_ears": True},
                ) as resp:
                    assert resp.status == 200
                    upd = (await resp.json())["data"]["asset"]
                    assert upd["title_zh"] == "KU100 轻柔刷耳（更新）"
                    assert upd["default_mirror_ears"] is True

                # 4. GET /api/assets/{asset_id}/audio (?format=json + Range 206 + signed cross-site)
                async with client.get(f"{base}/api/assets/{up_id}/audio?format=json") as resp:
                    assert resp.status == 200
                    aud_json = (await resp.json())["data"]
                    assert aud_json["content_type"] == "audio/wav"
                    assert base64.b64decode(aud_json["data_base64"]) == wav_bytes

                async with client.get(
                    signed_audio_url,
                    headers={"Origin": "null", "Sec-Fetch-Site": "cross-site", "Range": "bytes=0-63"},
                ) as resp:
                    assert resp.status == 206
                    assert resp.headers.get("Access-Control-Allow-Origin") == "*"
                    assert await resp.read() == wav_bytes[:64]

                # 5. Bundled cc0_starter protected (403); custom asset deletable via POST /delete
                async with client.post(f"{base}/api/assets/cc0_rain_roof_cozy/delete") as resp:
                    assert resp.status == 403
                async with client.post(f"{base}/api/assets/{up_id}/delete") as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["deleted"] is True

                # 6. GET /api/assets/freesound/search unconfigured -> 200 configured=false
                async with client.get(f"{base}/api/assets/freesound/search?q=rain") as resp:
                    assert resp.status == 200
                    fs_d = (await resp.json())["data"]
                    assert fs_d["configured"] is False
                    assert fs_d["clips"] == []

                # 6b. POST /api/assets/download-manifest (mocked) & Freesound search + cache (mocked)
                async def _fake_dl_manifest(entry_id: str, *, force: bool = False) -> SoundAsset:
                    _ = force
                    return SoundAsset(
                        asset_id=entry_id,
                        title_zh="静谧夜雨与远雷",
                        title_en="Quiet Rain",
                        category="ambience",
                        source="cc0_cache",
                        kind="audio",
                        spatial_mode="stereo_bed",
                        local_path=str(plugin.sound_library.library_dir / "cc0_cache" / f"{entry_id}.flac"),
                        license="CC0-1.0",
                        ready=True,
                        file_size_bytes=2048,
                    )

                monkeypatch.setattr(
                    plugin.sound_library, "download_manifest_entry", _fake_dl_manifest
                )
                async with client.post(
                    f"{base}/api/assets/download-manifest",
                    json={"manifest_id": "cc0_rain_quiet_thunder"},
                ) as resp:
                    assert resp.status == 200
                    dl_asset = (await resp.json())["data"]["asset"]
                    assert dl_asset["asset_id"] == "cc0_rain_quiet_thunder"
                    assert dl_asset["ready"] is True

                await plugin.config_manager.update_config(
                    {"ai_soundscape": {"freesound_api_key": "fs-live-secret-5544"}}
                )
                fs_clip = FreesoundClip(
                    clip_id=98765,
                    name="Gentle Cabin Rain CC0",
                    username="field_rec",
                    duration_sec=22.5,
                    channels=2,
                    sample_rate=48000,
                    license="CC0-1.0",
                    page_url="https://freesound.org/s/98765/",
                    preview_hq_ogg_url="https://cdn.freesound.org/previews/98/98765-hq.ogg",
                    tags=("rain", "cabin"),
                )

                async def _fake_fs_search(self_client: Any, query: str, **kwargs: Any) -> list[FreesoundClip]:
                    _ = self_client, query, kwargs
                    return [fs_clip]

                fs_cache_dir = plugin.sound_library.library_dir / "freesound_cache"
                fs_cache_dir.mkdir(parents=True, exist_ok=True)
                fs_cached_wav = fs_cache_dir / "fs_98765.wav"
                fs_cached_wav.write_bytes(wav_bytes)

                async def _fake_fs_download(self_client: Any, clip: FreesoundClip, **kwargs: Any) -> dict[str, Any]:
                    _ = self_client, clip, kwargs
                    return {
                        "ok": True,
                        "cache_hit": False,
                        "audio_path": str(fs_cached_wav),
                        "audio_format": "wav",
                        "file_size_bytes": len(wav_bytes),
                        "attribution": fs_clip.attribution,
                        "license": "CC0-1.0",
                        "clip": fs_clip.to_dict(),
                    }

                monkeypatch.setattr(
                    "asmr_companion.core.t2a_providers.FreesoundCC0Client.search_cc0",
                    _fake_fs_search,
                )
                monkeypatch.setattr(
                    "asmr_companion.core.t2a_providers.FreesoundCC0Client.download_preview",
                    _fake_fs_download,
                )

                async with client.get(f"{base}/api/assets/freesound/search?q=rain") as resp:
                    assert resp.status == 200
                    fs_ok = (await resp.json())["data"]
                    assert fs_ok["configured"] is True
                    assert fs_ok["clips"][0]["clip_id"] == 98765
                    assert "fs-live-secret" not in json.dumps(fs_ok)

                async with client.post(
                    f"{base}/api/assets/freesound/cache",
                    json={"clip": fs_clip.to_dict()},
                ) as resp:
                    assert resp.status == 200
                    fs_cached = (await resp.json())["data"]
                    assert fs_cached["asset"]["asset_id"] == "freesound_98765"
                    assert fs_cached["asset"]["source"] == "freesound_cache"

                # B4: Unverified clip_id whose Freesound license is non-CC0 -> 403 FREESOUND_LICENSE_NOT_CC0
                async def _fake_fs_non_cc0(self_client: Any, clip_id: int) -> FreesoundClip:
                    _ = self_client
                    raise PermissionError(f"Freesound #{clip_id} 授权协议非 CC0-1.0 (CC-BY-NC)")

                monkeypatch.setattr(
                    "asmr_companion.core.t2a_providers.FreesoundCC0Client.fetch_cc0_clip",
                    _fake_fs_non_cc0,
                )
                async with client.post(
                    f"{base}/api/assets/freesound/cache",
                    json={
                        "clip": {
                            "clip_id": 555666,
                            "name": "Spoofed CC0",
                            "license": "CC0-1.0",
                            "preview_hq_ogg_url": "https://cdn.freesound.org/previews/555/555666-hq.ogg",
                        }
                    },
                ) as resp:
                    assert resp.status == 403
                    assert (await resp.json())["error"]["code"] == "FREESOUND_LICENSE_NOT_CC0"

                # B4: Without freesound_api_key -> 400 FREESOUND_NOT_CONFIGURED (even with spoofed URL)
                await plugin.config_manager.update_config(
                    {"clear_secrets": ["ai_soundscape.freesound_api_key"]}
                )
                async with client.post(
                    f"{base}/api/assets/freesound/cache",
                    json={"clip": fs_clip.to_dict()},
                ) as resp:
                    assert resp.status == 400
                    assert (await resp.json())["error"]["code"] == "FREESOUND_NOT_CONFIGURED"

                # 7. POST /api/assets/generate-t2a unconfigured -> 400 with fallback suggestions
                unconf_tool = json.loads(
                    await plugin.asmr_generate_sound_cue(event, prompt="soft rain on cabin roof")
                )
                assert unconf_tool["ok"] is False
                assert unconf_tool["configured"] is False
                assert len(unconf_tool["fallback_suggestions"]) >= 1
                async with client.post(
                    f"{base}/api/assets/generate-t2a",
                    json={"prompt": "soft rain on cabin roof", "duration_sec": 15},
                ) as resp:
                    assert resp.status == 400
                    err_body = await resp.json()
                    assert err_body["error"]["code"] == "T2A_NOT_CONFIGURED"
                    assert len(err_body["error"]["details"]["fallback_suggestions"]) >= 1

                # Enable & configure T2A key, mock generate_t2a_with_failover -> succeeds & registers asset
                await plugin.config_manager.update_config(
                    {
                        "ai_soundscape": {
                            "t2a_enabled": True,
                            "t2a_provider": "elevenlabs_302",
                            "t2a_api_key": "sk-302-test-key-9999",
                        }
                    }
                )
                ai_cache_dir = plugin.sound_library.library_dir / "ai_cache"
                ai_cache_dir.mkdir(parents=True, exist_ok=True)
                fake_ai_file = ai_cache_dir / "mock_winter_snow.wav"
                fake_ai_file.write_bytes(wav_bytes)

                async def _fake_t2a(*args: Any, **kwargs: Any) -> T2AResult:
                    _ = args, kwargs
                    return T2AResult(
                        ok=True,
                        provider="elevenlabs_302",
                        cache_key="mock_winter_snow",
                        audio_path=str(fake_ai_file),
                        audio_format="wav",
                        file_size_bytes=len(wav_bytes),
                        cache_hit=False,
                        metadata={"prompt": "winter snow wind", "provider": "elevenlabs_302"},
                    )

                monkeypatch.setattr(
                    "asmr_companion.astrbot_host.web_api.generate_t2a_with_failover", _fake_t2a
                )
                monkeypatch.setattr("main.generate_t2a_with_failover", _fake_t2a)

                async with client.post(
                    f"{base}/api/assets/generate-t2a",
                    json={
                        "prompt": "winter snow wind",
                        "duration_sec": 20,
                        "loop": True,
                        "title_zh": "冬夜细雪",
                    },
                ) as resp:
                    assert resp.status == 200
                    t2a_d = (await resp.json())["data"]
                    assert t2a_d["asset"]["title_zh"] == "冬夜细雪"
                    assert t2a_d["asset"]["source"] == "ai_cache"
                    # N4: Raw server filesystem path must NOT leak in T2A API response
                    assert "audio_path" not in t2a_d["result"]

                # 8. Recipes CRUD: GET / POST / DELETE
                async with client.post(
                    f"{base}/api/recipes",
                    json={
                        "name": "深夜冬雪采耳配方",
                        "description": "KU100 + 冬夜风雪 + 暖意卧室",
                        "preset_id": "sleep_whisper",
                        "payload": {"mix_mode": "constant_carve", "room_preset": "warm_bedroom"},
                    },
                ) as resp:
                    assert resp.status == 200
                    rec = (await resp.json())["data"]["recipe"]
                    rec_id = rec["recipe_id"]
                    assert rec["name"] == "深夜冬雪采耳配方"

                async with client.get(f"{base}/api/recipes") as resp:
                    assert resp.status == 200
                    recs = (await resp.json())["data"]["recipes"]
                    assert any(r["recipe_id"] == rec_id for r in recs)

                async with client.post(f"{base}/api/recipes/{rec_id}/delete") as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["deleted"] is True

            # 9. LLM Director Tools: asmr_list_sound_assets, asmr_generate_sound_cue, upgraded asmr_create_video
            list_res = json.loads(
                await plugin.asmr_list_sound_assets(event, query="壁炉", include_downloadable=False)
            )
            assert list_res["ok"] is True
            assert any(a["asset_id"] == "cc0_fireplace_crackle" for a in list_res["assets"])

            gen_res = json.loads(
                await plugin.asmr_generate_sound_cue(
                    event,
                    prompt="winter snow wind",
                    duration_sec=20.0,
                    loop=True,
                    title_zh="LLM冬雪声景",
                )
            )
            assert gen_res["ok"] is True
            assert gen_res["provider"] == "elevenlabs_302"
            assert gen_res["ready"] is True

            # N6: Malformed duration_sec in asmr_generate_sound_cue returns clean JSON error
            bad_gen = json.loads(
                await plugin.asmr_generate_sound_cue(
                    event,
                    prompt="winter snow wind",
                    duration_sec="not_a_number",  # type: ignore[arg-type]
                )
            )
            assert bad_gen["ok"] is False
            assert "参数无效" in bad_gen["error"]

            create_res = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="V2导演全功能作品",
                    segments_json=json.dumps(
                        [
                            {
                                "text_spoken": "ゆっくりおやすみ。",
                                "text_subtitle_primary": "ゆっくりおやすみ。",
                                "text_subtitle_secondary": "安心睡吧。",
                                "pause_after_sec": 0.2,
                                "pan_start_deg": -50.0,
                                "pan_end_deg": 40.0,
                                "distance_m": 0.22,
                                "distance_end_m": 0.16,
                                "elevation_deg": 10.0,
                                "voice_style": "whisper",
                                "delivery_cues": ["sigh", "soft"],
                            }
                        ],
                        ensure_ascii=False,
                    ),
                    audio_layers_json=json.dumps(
                        [
                            {
                                "asset_id": "cc0_rain_roof_cozy",
                                "source": "asset",
                                "volume_db": -8.0,
                                "spatial_mode": "stereo_bed",
                            }
                        ]
                    ),
                    foley_cues_json=json.dumps(
                        [
                            {
                                "asset_id": "cc0_fabric_blanket_soft",
                                "category": "fabric",
                                "anchor_segment_index": 0,
                                "anchor_phase": "during",
                                "spatial_mode": "hrtf_mono",
                                "pan_start_deg": -45.0,
                                "pan_end_deg": 45.0,
                            }
                        ]
                    ),
                    mix_mode="constant_carve",
                    room_preset="wooden_cabin",
                    auto_deliver=False,
                )
            )
            assert create_res["ok"] is True
            assert create_res["audio_layer_count"] == 1
            assert create_res["foley_cue_count"] == 1
        finally:
            await plugin.terminate()
            # Every V1+V2 Dashboard route cleanly removed, unrelated route preserved!
            assert ctx.registered_web_apis == [unrelated_route]

    asyncio.run(_run())


def test_v2_config_propagation_to_models(tmp_path: Path) -> None:
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_prop.json")
    cfg_mgr.update_config_sync(
        {
            "binaural": {
                "hrtf_mode": "builtin_ku100",
                "enable_nearfield_dvf": False,
                "default_elevation_deg": -15.0,
            },
            "soundscape": {
                "mix_mode": "constant_flat",
                "ms_carve_depth_db": -4.0,
                "ms_carve_freq_hz": 3000.0,
                "room_preset": "quiet_studio",
                "room_wet_voice": 0.08,
                "room_wet_foley": 0.22,
                "prefer_real_assets": False,
            },
        }
    )
    b_cfg, s_cfg, _sub, _vid = build_configs_from_plugin_and_preset(
        cfg_mgr.get_config(), preset_id="sleep_whisper"
    )
    assert b_cfg.hrtf_mode == "builtin_ku100"
    assert b_cfg.enable_nearfield_dvf is False
    assert b_cfg.default_elevation_deg == pytest.approx(-15.0)
    assert s_cfg.mix_mode == "constant_flat"
    assert s_cfg.ms_carve_depth_db == pytest.approx(-4.0)
    assert s_cfg.ms_carve_freq_hz == pytest.approx(3000.0)
    assert s_cfg.room_preset == "quiet_studio"
    assert s_cfg.room_wet_voice == pytest.approx(0.08)
    assert s_cfg.room_wet_foley == pytest.approx(0.22)
    assert s_cfg.prefer_real_assets is False
    assert isinstance(AudioLayerSpec(asset_id="cc0_rain_roof_cozy").to_dict(), dict)
    assert isinstance(FoleyCueSpec(asset_id="cc0_fabric_blanket_soft").to_dict(), dict)


def test_b2_t2a_multi_provider_switching_and_override_endpoints(tmp_path: Path) -> None:
    """Verify all 6 T2A providers resolve exact model_id and endpoint under direct & override switching."""
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_t2a.json")
    # Default schema must now default t2a_model_id to "" (auto)
    assert cfg_mgr.get_value("ai_soundscape.t2a_model_id") == ""

    # Even with legacy saved config ("eleven_text_to_sound_v2") and primary custom base_url:
    cfg_mgr.update_config_sync(
        {
            "ai_soundscape": {
                "t2a_enabled": True,
                "t2a_provider": "elevenlabs_302",
                "t2a_api_key": "sk-test-key-0001",
                "t2a_base_url": "https://relay.example.com",
                "t2a_model_id": "eleven_text_to_sound_v2",
            }
        }
    )
    cfg = cfg_mgr.get_config()

    expected_endpoints = {
        "elevenlabs_302": ("eleven_text_to_sound_v2", "https://relay.example.com/elevenlabs/sound-generation"),
        "stable_audio_302": (
            DEFAULT_MODEL_IDS["stable_audio_302"],
            DEFAULT_BASE_URLS["stable_audio_302"],
        ),
        "elevenlabs": (
            DEFAULT_MODEL_IDS["elevenlabs"],
            f"{DEFAULT_BASE_URLS['elevenlabs']}/v1/sound-generation",
        ),
        "stability": (
            DEFAULT_MODEL_IDS["stability"],
            f"{DEFAULT_BASE_URLS['stability']}/v2beta/audio/stable-audio-2/text-to-audio",
        ),
        "fal": (
            DEFAULT_MODEL_IDS["fal"],
            f"{DEFAULT_BASE_URLS['fal']}/{DEFAULT_MODEL_IDS['fal']}",
        ),
        "custom_http": (DEFAULT_MODEL_IDS["custom_http"], "https://relay.example.com"),
    }

    for prov, (exp_model, exp_ep) in expected_endpoints.items():
        chain = build_t2a_configs_from_plugin_config(cfg, provider_override=prov, require_enabled=False)
        assert len(chain) == 1, f"Missing config for override provider {prov}"
        assert chain[0].model_id == exp_model, f"Wrong model_id for override {prov}: {chain[0].model_id}"
        client = PluggableT2AClient(chain[0], tmp_path / f"cache_{prov}", check_dns=False)
        assert client._resolve_endpoint() == exp_ep, f"Wrong endpoint for override {prov}"

    # Direct provider switch with legacy model_id still saved must also ignore eleven_* on non-ElevenLabs!
    for prov in ("fal", "stability", "stable_audio_302"):
        cfg_mgr.update_config_sync(
            {
                "ai_soundscape": {
                    "t2a_provider": prov,
                    "t2a_base_url": "",
                    "t2a_model_id": "eleven_text_to_sound_v2",
                }
            }
        )
        chain = build_t2a_configs_from_plugin_config(cfg_mgr.get_config(), require_enabled=True)
        assert len(chain) == 1
        assert chain[0].model_id == DEFAULT_MODEL_IDS[prov]
        assert "eleven_text_to_sound_v2" not in PluggableT2AClient(
            chain[0], tmp_path / f"direct_{prov}", check_dns=False
        )._resolve_endpoint()


def test_n6_n8_whisper_falsy_hint_voice_isolation_and_24bit_wav_fallback(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts_n6"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_n6.json")
        await cfg_mgr.update_config(
            {
                "tts": {
                    "primary_tts_provider_id": "EdgeNormal",
                    "whisper_provider_id": "FishAudioDrama3",
                    "enable_inline_vocal_tags": True,
                    "tts_tag_dialect": "auto",
                }
            }
        )
        edge_prov = _RecordingTtsProvider("EdgeNormal", "edge_tts", tts_dir)
        fish_prov = _RecordingTtsProvider("FishAudioDrama3", "fishaudio_tts_api", tts_dir)
        ctx = _StubHostContext({"EdgeNormal": edge_prov, "FishAudioDrama3": fish_prov})
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=tmp_path / "tmp_n6")

        # N6: whisper_hint="false" / "none" must NOT route to whisper_provider_id,
        # and voice_override="s1" on Edge TTS must NOT trigger FishAudio inline tag injection!
        seg_false = AsmrSegment(
            index=0,
            text_spoken="早安呀",
            emotion="calm",
            voice_style="normal",
            whisper_hint="false",
            voice_override="s1",
        )
        synth = await adapter.synthesize_segment(seg_false)
        assert synth.provider_id == "EdgeNormal"
        assert edge_prov.calls[-1] == "早安呀"
        assert len(fish_prov.calls) == 0

        # N8: 24-bit WAV bytes returned by custom synthesizer fall back cleanly via FFmpeg
        sr = 48000
        n_frames = 4800
        raw_24bit = b"\x00\x10\x00" * n_frames
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(3)
            wf.setframerate(sr)
            wf.writeframes(raw_24bit)
        wav24_bytes = buf.getvalue()

        store = AsmrJobStore(tmp_path / "ws_n8" / "jobs.sqlite3")
        pipe = AsmrRenderPipeline(tmp_path / "ws_n8", store)
        mono, out_sr = await pipe._decode_synthesized_audio(
            SynthesizedAudio(
                sample_rate=sr,
                audio_bytes=wav24_bytes,
                audio_format="wav",
            ),
            target_sr=48000,
            ffmpeg_path="",
            temp_wav=tmp_path / "ws_n8" / "dec24.wav",
            cancel_event=None,
        )
        assert out_sr == 48000
        assert mono.ndim == 1 and mono.size > 4000

    asyncio.run(_run())


def test_live_fix1_and_fix6_cep_honest_auth_role_hydration_and_artifact_cover(
    tmp_path: Path,
) -> None:
    """Verify Fix #1 (honest needs_authorization vs authorized + active role hydration)
    and Fix #6 (artifacts.read capability + read_extension_artifact role cover retrieval)."""
    from asmr_companion.astrbot_host.cep_bridge import (
        COMPANION_PLUGIN_ID,
        REQUESTED_CAPABILITIES,
        AsmrCepBridge,
    )
    from asmr_companion.astrbot_host.web_api import AsmrWebRouter

    assert "artifacts.read" in REQUESTED_CAPABILITIES

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x11\x22\x33\x44" * 24

    class _StrictCepHost:
        def __init__(self) -> None:
            self.authorized = False
            self.artifact_reads: list[dict[str, Any]] = []
            self.role_fetches: int = 0
            self.generate_fail = False

        def is_live(self) -> bool:
            return True

        def register_extension(self, extension_id: str, **kwargs: Any) -> str:
            self.registered_caps = tuple(kwargs.get("capabilities") or ())
            return f"tok:{extension_id}"

        def unregister_extension(self, _tok: str, **kwargs: Any) -> bool:
            return True

        def get_extension_target(self, **kwargs: Any) -> dict[str, Any]:
            if not self.authorized:
                return {"ok": False, "error": "account_not_authorized", "reason": "account_not_authorized"}
            return {
                "ok": True,
                "user_id": "100001",
                "role_id": "role_hoshino",
                "window_id": "win_hoshino_1",
                "platform": "onebot_qq",
                "session_id": "onebot_qq:FriendMessage:100001",
                "authorization_version": "v_auth_1",
                "capabilities": [
                    "role_identity.read",
                    "role_context.read",
                    "image.generate",
                    "artifacts.read",
                    "activity_lease.manage",
                    "afterglow.record",
                ],
            }

        async def get_role_public_identity(self, **kwargs: Any) -> dict[str, Any]:
            self.role_fetches += 1
            if not self.authorized:
                return {"ok": False, "error": "account_not_authorized"}
            return {
                "ok": True,
                "role_id": "role_hoshino",
                "display_name": "星野",
                "avatar_url": "",
                "ui_theme": "night",
            }

        async def generate_role_image(
            self, extension_id: str, extension_token: str, req: dict[str, Any], **kwargs: Any
        ) -> dict[str, Any]:
            if self.generate_fail:
                return {"ok": False, "error_code": "image_provider_unavailable"}
            # Real CEP v2.5 returns image_path="" + artifact_id for external plugins!
            return {
                "ok": True,
                "image_path": "",
                "artifact_id": "external-image:abc12345:0123456789abcdef",
                "route_used": "official",
            }

        def read_extension_artifact(self, artifact_id: str, **kwargs: Any) -> dict[str, Any]:
            self.artifact_reads.append({"artifact_id": artifact_id, **kwargs})
            return {
                "ok": True,
                "artifact_id": artifact_id,
                "media_type": "image/png",
                "content": png_bytes,
            }

        def begin_activity_lease(self, lease_id: str, **kwargs: Any) -> dict[str, Any]:
            return {"ok": True, "lease_id": lease_id}

        def record_external_afterglow(self, event_id: str, **kwargs: Any) -> dict[str, Any]:
            return {"ok": True, "event_id": event_id}

    class _CepCtx:
        def __init__(self, api: Any) -> None:
            self._api = api

        def get_registered_star(self, pid: str) -> Any | None:
            if pid == COMPANION_PLUGIN_ID:
                return type(
                    "Star",
                    (),
                    {
                        "activated": True,
                        "star_cls": type("Cls", (), {"extension_api": self._api})(),
                    },
                )()
            return None

    async def _run() -> None:
        host = _StrictCepHost()
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_cep.json")
        ctx = _CepCtx(host)
        bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        assert bridge.try_attach() is True
        assert "artifacts.read" in host.registered_caps

        store = AsmrJobStore(tmp_path / "ws" / "jobs.sqlite3")
        await store.initialize()
        tts = MultiTtsAdapter(None, cfg_mgr.get_config)
        runner = AsmrJobRunner(tmp_path / "ws", store, tts, cfg_mgr, cep_bridge=bridge)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=tmp_path / "ws",
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts,
            cep_bridge=bridge,
        )

        # Case 1: Connected host, ZERO window grants -> MUST report needs_authorization & False caps!
        res_unauth = await router.handle_cep_status()
        assert res_unauth.status == 200
        st_unauth = res_unauth.body["data"]
        assert st_unauth["connected"] is True
        assert st_unauth["authorization_status"] == "needs_authorization"
        assert st_unauth["authorized_windows_count"] == 0
        assert st_unauth["capabilities"]["role_identity.read"] is False
        assert st_unauth["capabilities"]["media.image.generate"] is False
        assert st_unauth["capabilities"]["artifacts.read"] is False
        assert st_unauth["capability_details"]["role_identity.read"]["granted"] is False
        assert st_unauth["active_role"]["display_name"] == ""

        # Fallback diagnostic recorded when cover generation attempted without authorization
        sb = AsmrStoryboard(
            title="未授权测试",
            segments=[AsmrSegment(index=0, text_spoken="晚安。")],
        )
        assert await bridge.generate_role_cover(sb, tmp_path / "nope.png") is None
        assert any(d["code"] == "role_cover_skipped" for d in bridge.get_status()["diagnostics"])

        # Case 2: User authorizes window -> handle_cep_status() hydrates active role immediately!
        host.authorized = True
        res_auth = await router.handle_cep_status()
        st_auth = res_auth.body["data"]
        assert st_auth["authorization_status"] == "authorized"
        assert st_auth["authorized_windows_count"] == 1
        assert st_auth["active_role"]["role_id"] == "role_hoshino"
        assert st_auth["active_role"]["display_name"] == "星野"
        assert st_auth["capabilities"]["role_identity.read"] is True
        assert st_auth["capabilities"]["media.image.generate"] is True
        assert st_auth["capabilities"]["artifacts.read"] is True
        assert st_auth["capability_details"]["artifacts.read"]["granted"] is True

        # Case 3: generate_role_cover fetches artifact_id bytes via read_extension_artifact!
        out_cover = tmp_path / "ws" / "role_cover.png"
        saved = await bridge.generate_role_cover(sb, out_cover)
        assert saved is not None and saved.is_file()
        assert saved.read_bytes() == png_bytes
        assert len(host.artifact_reads) == 1
        assert host.artifact_reads[0]["artifact_id"] == "external-image:abc12345:0123456789abcdef"
        assert host.artifact_reads[0]["authorization_version"] == "v_auth_1"

        # Case 4: Structured diagnostic recorded when image provider returns error
        host.generate_fail = True
        assert await bridge.generate_role_cover(sb, tmp_path / "ws" / "fail.png") is None
        assert any(
            d["code"] == "role_cover_generate_failed"
            and "image_provider_unavailable" in d["message"]
            for d in bridge.get_status()["diagnostics"]
        )

        # Case 5: Authorized delivery targets expose CEP window UMO!
        cep_targets = await bridge.get_authorized_delivery_targets()
        assert len(cep_targets) == 1
        assert cep_targets[0]["umo"] == "onebot_qq:FriendMessage:100001"
        assert "星野" in cep_targets[0]["label"]

        bridge.detach(mark_terminated=True)

    asyncio.run(_run())


def test_live_fix2_remote_media_token_containment_and_no_loopback_in_dashboard(
    tmp_path: Path,
) -> None:
    """Verify Fix #2A: POST /api/jobs/{id}/media-token/{kind} + /api/assets/{id}/audio-token
    using FileTokenService(single_use=False), mtime caching, workspace containment, and ZERO
    127.0.0.1 URLs emitted via Dashboard."""
    from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
    from asmr_companion.astrbot_host.web_api import (
        PAGE_API_PREFIX,
        AsmrWebRouter,
        AsmrWebServer,
        register_dashboard_routes,
    )
    from asmr_companion.core.models import AsmrJob

    class _FakeFileTokenService:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []
            self.tokens: dict[str, str] = {}

        async def register_file(
            self,
            file_path: str,
            timeout: float | None = None,
            *,
            single_use: bool = True,
        ) -> str:
            tok = f"tok_{len(self.calls) + 1}"
            self.calls.append(
                {"file_path": file_path, "timeout": timeout, "single_use": single_use}
            )
            self.tokens[tok] = file_path
            return tok

        async def check_token_expired(self, file_token: str) -> bool:
            return file_token not in self.tokens

    async def _run() -> None:
        workspace = tmp_path / "workspace"
        job_dir = workspace / "jobs" / "asmr_tok_1"
        job_dir.mkdir(parents=True, exist_ok=True)
        mp4_path = job_dir / "output.mp4"
        mp4_path.write_bytes(b"FTYPMP4PAYLOAD" * 16)
        cover_path = job_dir / "cover.png"
        cover_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        outside_path = tmp_path / "outside_secret.mp4"
        outside_path.write_bytes(b"SECRET_OUTSIDE")

        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_tok.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        await store.create_job(
            AsmrJob(
                job_id="asmr_tok_1",
                storyboard=AsmrStoryboard(
                    title="远程令牌测试",
                    segments=[AsmrSegment(index=0, text_spoken="晚安。")],
                ),
                status="completed",
                outputs={"mp4": str(mp4_path), "cover": str(cover_path)},
            )
        )
        await store.create_job(
            AsmrJob(
                job_id="asmr_tok_escape",
                storyboard=AsmrStoryboard(
                    title="越界测试",
                    segments=[AsmrSegment(index=0, text_spoken="晚安。")],
                ),
                status="completed",
                outputs={"mp4": str(outside_path)},
            )
        )

        tts = MultiTtsAdapter(None, cfg_mgr.get_config)
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=None)
        runner = AsmrJobRunner(workspace, store, tts, cfg_mgr, cep_bridge=cep)
        fts = _FakeFileTokenService()
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts,
            cep_bridge=cep,
            file_token_service=fts,
        )
        # Simulate standalone server running alongside Dashboard
        router.set_standalone_base_url("http://127.0.0.1:8766")

        # 1. Dashboard MUST NEVER emit 127.0.0.1 inside signed_media_urls or status!
        dash_job = await router.handle_get_job(
            "asmr_tok_1", api_prefix=f"/api/plug{PAGE_API_PREFIX}"
        )
        assert dash_job.body["data"]["job"]["signed_media_urls"] == {}
        dash_status = await router.handle_status(via_dashboard=True)
        assert dash_status.body["data"]["runtime"]["standalone_base_url"] == ""
        assert dash_status.body["data"]["runtime"]["signed_logo_url"] == ""

        # Standalone still emits signed_media_urls for local clients
        local_job = await router.handle_get_job("asmr_tok_1", api_prefix="/api")
        assert "127.0.0.1:8766" in local_job.body["data"]["job"]["signed_media_urls"]["mp4"]

        # 2. POST media-token/video registers with single_use=False & mtime-caches repeated calls!
        tok_res1 = await router.handle_job_media_token("asmr_tok_1", "video", via_dashboard=True)
        assert tok_res1.status == 200
        d1 = tok_res1.body["data"]
        assert d1["ok"] is True
        assert d1["url"] == "/api/v1/files/tokens/tok_1"
        assert d1["content_type"] == "video/mp4"
        assert fts.calls[0]["single_use"] is False
        assert fts.calls[0]["timeout"] == 3600.0

        tok_res2 = await router.handle_job_media_token("asmr_tok_1", "video", via_dashboard=True)
        assert tok_res2.body["data"]["token"] == "tok_1"
        assert len(fts.calls) == 1  # mtime cache hit!

        # 3. Cover & thumbnail alias resolution
        cov_res = await router.handle_job_media_token("asmr_tok_1", "thumbnail", via_dashboard=True)
        assert cov_res.status == 200
        assert cov_res.body["data"]["kind"] == "cover"
        assert cov_res.body["data"]["content_type"] == "image/png"

        # 4. Workspace containment blocks outside-workspace escape!
        esc_res = await router.handle_job_media_token("asmr_tok_escape", "video", via_dashboard=True)
        assert esc_res.status == 404
        assert not any("outside_secret" in c["file_path"] for c in fts.calls)

        # 5. Asset audio token endpoint (starter CC0 asset)
        asset_res = await router.handle_asset_audio_token(
            "cc0_rain_roof_cozy", via_dashboard=True
        )
        assert asset_res.status == 200
        assert asset_res.body["data"]["url"].startswith("/api/v1/files/tokens/")
        assert fts.calls[-1]["single_use"] is False

        # 6. Dashboard routes include media-token, audio-token & delivery-targets
        reg_ctx = type(
            "Ctx",
            (),
            {
                "registered_web_apis": [],
                "register_web_api": lambda self, r, h, m, d: self.registered_web_apis.append((r, h, m, d)),
            },
        )()
        dash_routes = register_dashboard_routes(reg_ctx, router)
        assert f"{PAGE_API_PREFIX}/jobs/<job_id>/media-token/<kind>" in dash_routes
        assert f"{PAGE_API_PREFIX}/assets/<asset_id>/audio-token" in dash_routes
        assert f"{PAGE_API_PREFIX}/delivery-targets" in dash_routes

        # 7. Standalone HTTP route works over real aiohttp server
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(
                    f"http://127.0.0.1:{port}/api/jobs/asmr_tok_1/media-token/video",
                    json={},
                ) as resp:
                    assert resp.status == 200
                    body = await resp.json()
                    assert body["data"]["url"] == "/api/v1/files/tokens/tok_1"
        finally:
            await server.stop()

    asyncio.run(_run())


def test_live_fix3_and_fix5_delivery_targets_auto_default_and_defaults_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Fix #3 (GET /api/delivery-targets priority + unambiguous auto-default delivery)
    and Fix #5 (deliver_progress_notices=False, ambient_mix_percent=20, room_wet_voice=0.035,
    and wakeup prompt defense-in-depth note)."""
    import sys
    import types
    from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
    from asmr_companion.astrbot_host.web_api import AsmrWebRouter
    from asmr_companion.core.models import AsmrJob

    async def _run() -> None:
        workspace = tmp_path / "workspace"
        job_dir = workspace / "jobs" / "asmr_demo_no_umo"
        job_dir.mkdir(parents=True, exist_ok=True)
        mp4 = job_dir / "demo.mp4"
        mp4.write_bytes(b"MP4_BYTES" * 10)

        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_del.json")
        # Fix #5 exact defaults verification
        assert cfg_mgr.get_value("video_delivery.deliver_progress_notices") is False
        assert cfg_mgr.get_value("soundscape.ambient_mix_percent") == 20
        assert cfg_mgr.get_value("soundscape.room_wet_voice") == pytest.approx(0.035)

        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        # Job 1: created from WebUI (session_umo="")
        await store.create_job(
            AsmrJob(
                job_id="asmr_demo_no_umo",
                storyboard=AsmrStoryboard(
                    title="演示作品",
                    segments=[AsmrSegment(index=0, text_spoken="晚安。")],
                ),
                status="completed",
                session_umo="",
                outputs={"mp4": str(mp4)},
            )
        )
        # Job 2: created from QQ private chat (has session_umo)
        await store.create_job(
            AsmrJob(
                job_id="asmr_qq_history",
                storyboard=AsmrStoryboard(
                    title="历史QQ作品",
                    role_name="星野",
                    segments=[AsmrSegment(index=0, text_spoken="晚安。")],
                ),
                status="completed",
                session_umo="onebot_qq:FriendMessage:100001",
                outputs={"mp4": str(mp4)},
            )
        )

        sent: list[tuple[str, Any]] = []

        async def _sender(umo: str, chain: Any) -> bool:
            sent.append((umo, chain))
            return True

        tts = MultiTtsAdapter(None, cfg_mgr.get_config)
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=None)
        runner = AsmrJobRunner(
            workspace, store, tts, cfg_mgr, cep_bridge=cep, message_sender=_sender
        )
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts,
            cep_bridge=cep,
        )

        # GET /api/delivery-targets finds the unambiguous history session_umo!
        t_res = await router.handle_delivery_targets()
        assert t_res.status == 200
        tdata = t_res.body["data"]
        assert tdata["default_target_umo"] == "onebot_qq:FriendMessage:100001"
        assert len(tdata["targets"]) == 1
        assert tdata["targets"][0]["source"] == "history"

        # deliver_job() on WebUI job with empty target_umo & empty session_umo auto-resolves!
        receipt = await runner.deliver_job("asmr_demo_no_umo", target_umo="", media_kind="mp4")
        assert receipt["delivered"] is True
        assert receipt["resolved_target_umo"] == "onebot_qq:FriendMessage:100001"
        assert sent[-1][0] == "onebot_qq:FriendMessage:100001"

        # Adding a 2nd distinct session_umo makes empty target_umo prompt friendly Chinese selection!
        await store.create_job(
            AsmrJob(
                job_id="asmr_qq_history_2",
                storyboard=AsmrStoryboard(
                    title="另一位好友",
                    segments=[AsmrSegment(index=0, text_spoken="晚安。")],
                ),
                status="completed",
                session_umo="onebot_qq:FriendMessage:999999999",
            )
        )
        with pytest.raises(ValueError, match="检测到 2 个可用推送目标"):
            await runner.deliver_job("asmr_demo_no_umo", target_umo="", media_kind="mp4")

        # Completion notification must never invoke synthetic wake_main_agent (preserves KV cache)
        wakeup_calls: list[str] = []
        fake_wakeup_mod = types.ModuleType("astrbot.core.agent_wakeup")

        async def _fake_wake(ctx: Any, **kwargs: Any) -> None:
            wakeup_calls.append(str(kwargs.get("user_prompt") or ""))

        fake_wakeup_mod.wake_main_agent = _fake_wake  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "astrbot.core.agent_wakeup", fake_wakeup_mod)

        direct_sent: list[tuple[str, Any]] = []

        async def _direct_send(umo: str, chain: Any) -> bool:
            direct_sent.append((umo, chain))
            return True

        wakeup_ctx = type(
            "Ctx",
            (),
            {
                "get_platform_inst": lambda self, _p: object(),
                "send_message": lambda self, u, c: _direct_send(u, c),
            },
        )()
        runner_wk = AsmrJobRunner(workspace, store, tts, cfg_mgr, context=wakeup_ctx)
        hist_job = await store.get_job("asmr_qq_history")
        assert hist_job is not None
        assert await runner_wk._fire_completion_wakeup(hist_job, {"delivered": True}) is False
        assert wakeup_calls == []
        assert direct_sent == []
        assert await runner_wk._fire_completion_wakeup(hist_job, None) is True
        assert wakeup_calls == []
        assert len(direct_sent) == 1
        assert "画廊" in str(direct_sent[0][1])

    asyncio.run(_run())
