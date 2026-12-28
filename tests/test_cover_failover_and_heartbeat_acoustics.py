"""Regression tests for multi-route CEP cover failover, fast cover-only remux,
calm 52 BPM heartbeat acoustics & DSP gallop immunity, and Drama-3 vocal cues.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import subprocess
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest
from PIL import Image

from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner, JobConflictError
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import AsmrWebRouter, AsmrWebServer
from asmr_companion.core.config_catalog import load_schema_dict
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    BUILTIN_PRESETS,
    AsmrSegment,
    AsmrStoryboard,
    BinauralConfig,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import _STARTER_SLIDER_BED_MAP
from asmr_companion.core.soundscape import (
    PolymetricLayer,
    _synthesize_heartbeat,
    mix_polymetric_layers,
    repace_heartbeat_audio,
)
from asmr_companion.core.video_renderer import find_ffmpeg_binary, probe_media_info
from asmr_companion.core.vocal_cues import (
    format_text_for_tts_provider,
    is_drama3_director_bracket,
    sanitize_subtitle_text,
    sanitize_text_for_subtitles,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
HEARTBEAT_FLAC = REPO_ROOT / "asmr_companion" / "assets" / "cc0_starter" / "heartbeat_warm_slow.flac"
HEARTBEAT_50_OGG = REPO_ROOT / "asmr_companion" / "assets" / "cc0_starter" / "cc0_heartbeat_deep_sleep_50bpm.ogg"
RAIN_OGG = REPO_ROOT / "asmr_companion" / "assets" / "cc0_starter" / "rain_roof_cozy.ogg"


def _make_png_bytes(color: tuple[int, int, int], size: tuple[int, int] = (320, 180)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _decode_audio_mono_48k(path: Path) -> np.ndarray:
    ff = find_ffmpeg_binary("")
    raw = subprocess.check_output(
        [ff, "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "48000", "pipe:1"],
        timeout=30,
    )
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def _measure_autocorr_bpm(
    mono: np.ndarray,
    sr: int = 48000,
    *,
    low_hz: float = 20.0,
    high_hz: float = 120.0,
    min_lag_sec: float = 0.70,
    max_lag_sec: float = 1.65,
) -> tuple[float, float, np.ndarray, float]:
    n = mono.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    xb = np.fft.irfft(
        np.fft.rfft(mono) * ((freqs >= low_hz) & (freqs <= high_hz)),
        n=n,
    )
    win = int(round(0.03 * sr))
    hop = int(round(0.005 * sr))
    env = np.sqrt(np.convolve(xb * xb, np.ones(win) / float(win), mode="same"))[::hop]
    env = env - float(np.mean(env))
    ac = np.correlate(env, env, mode="full")[len(env) - 1 :]
    ac = ac / (float(ac[0]) + 1e-12)
    hop_sec = hop / float(sr)
    l0 = max(1, int(round(min_lag_sec / hop_sec)))
    l1 = min(len(ac) - 1, int(round(max_lag_sec / hop_sec)))
    best_lag = l0 + int(np.argmax(ac[l0:l1]))
    period_sec = best_lag * hop_sec
    return 60.0 / period_sec, float(ac[best_lag]), ac, hop_sec


def _measure_ibi_bpm(mono: np.ndarray, sr: int = 48000) -> tuple[float, float, int, float]:
    n = mono.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    xb = np.fft.irfft(
        np.fft.rfft(mono) * ((freqs >= 24.0) & (freqs <= 160.0)),
        n=n,
    )
    sw = int(round(0.08 * sr))
    env = np.convolve(np.abs(xb), np.ones(sw) / float(sw), mode="same")
    thr = float(np.percentile(env, 82))
    peaks: list[int] = []
    win_h = int(round(0.12 * sr))
    i = win_h
    while i < n - win_h:
        if env[i] > thr and env[i] == float(np.max(env[i - win_h : i + win_h + 1])):
            peaks.append(i)
            i += int(round(0.75 * sr))
        else:
            i += 1
    ibis = np.diff(peaks) / float(sr)
    return 60.0 / float(np.mean(ibis)), 60.0 / float(np.median(ibis)), len(peaks), float(np.std(ibis))


# ---------------------------------------------------------------------------
# Part 1: Multi-Route CEP Cover Failover + Provenance + Fast Cover-Only Remux
# ---------------------------------------------------------------------------


class _FakeFailoverHostApi:
    """Mock CEP v2.5 host API exposing routes and configurable per-route outcomes."""

    def __init__(
        self,
        tmp_dir: Path,
        *,
        use_legacy_list: bool = False,
        route_outcomes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.tmp_dir = tmp_dir
        self.calls: list[dict[str, Any]] = []
        self._use_legacy_list = use_legacy_list
        self._route_outcomes = route_outcomes or {}
        self._routes = [
            {
                "route_id": "online:starbridge-gpt26-flare",
                "label": "StarBridge GPT-2.6",
                "backend": "online",
                "available": True,
                "kind": "online",
                "api_key": "sk-MUST-BE-REDACTED",
                "base_url": "https://secret.example.invalid",
            },
            {
                "route_id": "online:hajimi-gpt26-flare",
                "label": "Hajimi GPT-2.6",
                "backend": "online",
                "available": True,
                "kind": "online",
            },
            {
                "route_id": "online:hajimi-nb3-2k",
                "label": "Hajimi NB3-2K",
                "backend": "online",
                "available": True,
                "kind": "online",
            },
            {
                "route_id": "nai",
                "label": "NovelAI",
                "backend": "nai",
                "available": True,
                "kind": "nai",
            },
        ]

    def is_live(self) -> bool:
        return True

    def register_extension(self, manifest: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "extension_token": "tok_test_failover"}

    def unregister_extension(self, ext_id: str, token: str = "") -> dict[str, Any]:
        return {"ok": True}

    def get_extension_target(
        self, extension_id: str = "", extension_token: str = "", **kwargs: Any
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "user_id": "u1",
            "role_id": "hoshino",
            "window_id": "win1",
            "authorization_version": "v1",
        }

    def get_role_public_identity(
        self, extension_id: str = "", extension_token: str = "", **kwargs: Any
    ) -> dict[str, Any]:
        return {"ok": True, "role_id": "hoshino", "display_name": "星野"}

    def list_image_routes(self, ext_id: str, token: str = "", **kwargs: Any) -> dict[str, Any]:
        if self._use_legacy_list:
            return {"ok": False, "error_code": "unsupported"}
        return {"ok": True, "default_route": "online:starbridge-gpt26-flare", "routes": list(self._routes)}

    def list_extension_image_routes(self, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "default_route": "online:starbridge-gpt26-flare", "routes": list(self._routes)}

    async def generate_role_image(
        self,
        ext_id: str,
        token: str,
        req_dict: dict[str, Any],
        **kwargs: Any,
    ) -> dict[str, Any]:
        pref = str(req_dict.get("preferred_route") or "auto")
        req_id = str(req_dict.get("request_id") or "")
        self.calls.append(
            {
                "preferred_route": pref,
                "request_id": req_id,
                "scene_prompt": str(req_dict.get("scene_prompt") or ""),
            }
        )
        effective = "online:starbridge-gpt26-flare" if pref == "auto" else pref
        outcome = self._route_outcomes.get(effective)
        if outcome is not None:
            return dict(outcome)
        img_file = self.tmp_dir / f"gen_{effective.replace(':', '_')}.png"
        img_file.write_bytes(_make_png_bytes((40, 90, 180)))
        return {"ok": True, "image_path": str(img_file), "route_used": effective}


class _StubStar:
    def __init__(self, api: Any) -> None:
        self.root_dir_name = "astrbot_plugin_private_companion"
        self.activated = True
        self.star_cls = type("StubCompanionStar", (), {"extension_api": api})()


class _StubHostCtx:
    def __init__(self, api: Any, tts_provider: Any | None = None) -> None:
        self._star = _StubStar(api)
        self._tts_provider = tts_provider
        self.sent: list[tuple[str, Any]] = []

    def get_registered_star(self, pid: str) -> Any:
        return self._star if pid == "astrbot_plugin_private_companion" else None

    def get_all_tts_providers(self) -> list[Any]:
        return [self._tts_provider] if self._tts_provider is not None else []

    def get_using_tts_provider(self, umo: str | None = None) -> Any:
        return self._tts_provider

    async def send_message(self, umo: str, chain: Any) -> bool:
        self.sent.append((umo, chain))
        return True


def test_cep_cover_multi_route_failover_skips_timed_out_primary_and_uses_fresh_request_id(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        api = _FakeFailoverHostApi(
            tmp_path,
            route_outcomes={
                "online:starbridge-gpt26-flare": {
                    "ok": False,
                    "error_code": "backend_result_unconfirmed",
                    "route_used": "online:starbridge-gpt26-flare",
                }
            },
        )
        ctx = _StubHostCtx(api)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        assert bridge.try_attach() is True
        assert bridge.is_connected

        # Verify route discovery redacts api_key / base_url and starts with auto
        route_catalog = await bridge.list_image_routes()
        assert route_catalog["supported"] is True
        assert route_catalog["routes"][0]["route"] == "auto"
        route_ids = [r["route"] for r in route_catalog["routes"]]
        assert "online:starbridge-gpt26-flare" in route_ids
        assert "online:hajimi-gpt26-flare" in route_ids
        assert "api_key" not in json.dumps(route_catalog)
        assert "secret.example.invalid" not in json.dumps(route_catalog)

        sb = AsmrStoryboard(
            title="Failover Cover Test",
            segments=[AsmrSegment(index=0, text_spoken="おやすみ")],
        )
        out_cover = tmp_path / "role_cover.png"
        detail = await bridge.generate_role_cover_detailed(sb, out_cover, user_id="u1")

        assert detail["ok"] is True
        assert Path(detail["path"]).is_file()
        assert detail["cover_source"] == "cep_role_cover"
        assert detail["cover_route_used"] == "online:hajimi-gpt26-flare"
        assert detail["cover_fallback_reason"] == ""
        assert len(detail["cover_attempts"]) == 2
        assert detail["cover_attempts"][0]["route"] == "online:starbridge-gpt26-flare"
        assert detail["cover_attempts"][0]["ok"] is False
        assert detail["cover_attempts"][0]["error_code"] == "backend_result_unconfirmed"
        assert detail["cover_attempts"][1]["route"] == "online:hajimi-gpt26-flare"
        assert detail["cover_attempts"][1]["ok"] is True

        # Must NEVER retry starbridge and must use distinct fresh request_ids
        assert len(api.calls) == 2
        assert api.calls[0]["preferred_route"] == "auto"
        assert api.calls[1]["preferred_route"] == "online:hajimi-gpt26-flare"
        assert api.calls[0]["request_id"]
        assert api.calls[1]["request_id"]
        assert api.calls[0]["request_id"] != api.calls[1]["request_id"]

        # Verify failover disabled skips backup routes cleanly
        await cfg_mgr.update_config({"cep": {"cover_failover_on_timeout": False}})
        api.calls.clear()
        detail_no_fb = await bridge.generate_role_cover_detailed(
            sb, tmp_path / "role_cover_no_fb.png", user_id="u1"
        )
        assert detail_no_fb["ok"] is False
        assert detail_no_fb["cover_source"] == "procedural_fallback"
        assert detail_no_fb["cover_fallback_reason"] == "backend_result_unconfirmed"
        assert len(api.calls) == 1

        # Verify legacy list_extension_image_routes fallback
        api._use_legacy_list = True
        legacy_cat = await bridge.list_image_routes()
        assert legacy_cat["supported"] is True
        assert any(r["route"] == "nai" for r in legacy_cat["routes"])

        bridge.detach(mark_terminated=True)

    asyncio.run(_run())


class _CountingWavTtsProvider:
    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.calls = 0

    def meta(self) -> Any:
        return type("M", (), {"id": "TestVoice", "type": "mock_tts", "model": "mock"})()

    async def get_audio(self, text: str) -> str:
        self.calls += 1
        sr = 48000
        t = np.linspace(0.0, 0.8, int(sr * 0.8), endpoint=False)
        sig = (0.18 * np.sin(2.0 * math.pi * 240.0 * t)).astype(np.float32)
        p = self.out_dir / f"seg_{self.calls}.wav"
        import wave

        pcm16 = np.clip(np.round(sig * 32767.0), -32768, 32767).astype("<i2")
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm16.tobytes())
        return str(p)


def test_regenerate_cover_zero_tts_ffmpeg_stream_copy_and_web_api(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "ws"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)

        # Start with primary route failing and failover disabled -> procedural fallback
        api = _FakeFailoverHostApi(
            tmp_path,
            route_outcomes={
                "online:starbridge-gpt26-flare": {
                    "ok": False,
                    "error_code": "backend_result_unconfirmed",
                    "route_used": "online:starbridge-gpt26-flare",
                }
            },
        )
        tts_prov = _CountingWavTtsProvider(tts_dir)
        ctx = _StubHostCtx(api, tts_provider=tts_prov)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "cep": {"cover_failover_on_timeout": False},
                "video_delivery": {
                    "output_format": "mp4",
                    "resolution": "480p",
                    "video_fps": 15,
                    "encoder_preference": "libx264",
                    "auto_deliver_chat": False,
                },
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
                "performance": {"keep_intermediate_wav": False},
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        tts_adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        assert cep.try_attach() is True
        runner = AsmrJobRunner(workspace, store, tts_adapter, cfg_mgr, cep_bridge=cep, context=ctx)

        sb = AsmrStoryboard(
            title="Zero-TTS Cover Remux Test",
            segments=[AsmrSegment(index=0, text_spoken="おやすみ、また明日ね。", pause_after_sec=0.4)],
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
        job = await runner.submit_storyboard(sb, owner_id="u1", session_umo="", auto_deliver=False)
        task = runner._tasks.get(job.job_id)
        if task is not None:
            await task

        initial = await store.get_job(job.job_id)
        assert initial is not None and initial.status == "completed"
        assert tts_prov.calls == 1
        assert initial.metrics["cover_source"] == "procedural_fallback"
        assert initial.metrics["cover_fallback_reason"] == "backend_result_unconfirmed"
        assert not (workspace / "jobs" / job.job_id / "master.wav").exists()

        mp4_path = Path(initial.outputs["mp4"])
        orig_probe = await probe_media_info(mp4_path)
        orig_audio_stream = next(
            s for s in orig_probe["streams"] if s.get("codec_type") == "audio"
        )
        orig_cover_bytes = Path(initial.outputs["cover"]).read_bytes()

        # 1. Regenerate cover via mode="cep" targeting backup route -> ZERO TTS calls!
        updated_cep = await runner.regenerate_cover(
            job.job_id,
            mode="cep",
            preferred_route="online:hajimi-gpt26-flare",
            custom_prompt="snowy bedroom night",
            auto_deliver=False,
            wait=True,
        )
        assert tts_prov.calls == 1, "regenerate_cover MUST NOT call TTS!"
        assert updated_cep.status == "completed"
        assert updated_cep.metrics["cover_source"] == "cep_role_cover"
        assert updated_cep.metrics["cover_route_used"] == "online:hajimi-gpt26-flare"
        assert updated_cep.metrics["cover_fallback_reason"] == ""
        new_cover_bytes = Path(updated_cep.outputs["cover"]).read_bytes()
        assert new_cover_bytes != orig_cover_bytes

        new_probe = await probe_media_info(mp4_path)
        new_audio_stream = next(
            s for s in new_probe["streams"] if s.get("codec_type") == "audio"
        )
        assert new_audio_stream["codec_name"] == orig_audio_stream["codec_name"] == "aac"
        assert new_audio_stream["sample_rate"] == orig_audio_stream["sample_rate"]
        assert abs(float(new_audio_stream["duration"]) - float(orig_audio_stream["duration"])) < 0.15

        manifest = json.loads((workspace / "jobs" / job.job_id / "manifest.json").read_text("utf-8"))
        assert manifest["metrics"]["cover_source"] == "cep_role_cover"
        assert manifest["metrics"]["cover_route_used"] == "online:hajimi-gpt26-flare"

        # 2. Custom cover via mode="custom" (file path) + HTTP endpoints & 409 lock check
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts_adapter,
            cep_bridge=cep,
        )
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                # GET /api/cep/image-routes (both /api and /api/asmr)
                for prefix in ("/api", "/api/asmr"):
                    async with client.get(f"{base}{prefix}/cep/image-routes") as r:
                        assert r.status == 200
                        data = (await r.json())["data"]
                        assert data["supported"] is True
                        assert data["routes"][0]["route"] == "auto"

                # Invalid magic bytes rejected with 422
                bad_form = aiohttp.FormData()
                bad_form.add_field("file", b"NOT_A_VALID_PNG", filename="evil.png", content_type="image/png")
                async with client.post(
                    f"{base}/api/jobs/{job.job_id}/cover/upload",
                    data=bad_form,
                ) as r_bad:
                    assert r_bad.status == 422

                # Valid multipart PNG upload -> 202 Accepted -> fast custom cover remux
                custom_png = _make_png_bytes((220, 120, 60))
                ok_form = aiohttp.FormData()
                ok_form.add_field("file", custom_png, filename="my_cover.png", content_type="image/png")
                ok_form.add_field("auto_deliver", "false")
                async with client.post(
                    f"{base}/api/jobs/{job.job_id}/cover/upload",
                    data=ok_form,
                ) as r_ok:
                    assert r_ok.status == 202

                t_up = runner._tasks.get(job.job_id)
                if t_up is not None:
                    await t_up
                after_upload = await store.get_job(job.job_id)
                assert after_upload is not None
                assert after_upload.metrics["cover_source"] == "custom_cover"
                assert (workspace / "jobs" / job.job_id / "custom_cover.png").is_file()
                assert tts_prov.calls == 1, "Custom cover upload remux MUST NOT call TTS!"

                # Active job lock returns 409 Conflict
                runner._reserved_job_ids.add(job.job_id)
                try:
                    with pytest.raises(JobConflictError):
                        await runner.regenerate_cover(job.job_id, mode="procedural")
                    async with client.post(
                        f"{base}/api/jobs/{job.job_id}/cover/regenerate",
                        json={"mode": "procedural", "visual_theme": "rain_window"},
                    ) as r_409:
                        assert r_409.status == 409
                finally:
                    runner._reserved_job_ids.discard(job.job_id)
        finally:
            await server.stop()
            await runner.shutdown()
            cep.detach(mark_terminated=True)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Part 2: Heartbeat Acoustic Verification (52 BPM + Zero DSP Gallop)
# ---------------------------------------------------------------------------


def test_bundled_heartbeat_flac_is_calm_52bpm_warm_chest_thump() -> None:
    assert HEARTBEAT_FLAC.is_file()
    y = _decode_audio_mono_48k(HEARTBEAT_FLAC)
    sr = 48000

    # Exact 24 integer cycles at 52.0 BPM (~27.6923 s)
    assert y.shape[0] == 1329231
    assert float(np.max(np.abs(y))) < 0.95  # zero clipping

    # Warm spectral energy: centroid < 120 Hz and >85% energy <= 150 Hz
    psd = np.abs(np.fft.rfft(y)) ** 2
    freqs = np.fft.rfftfreq(len(y), d=1.0 / float(sr))
    centroid = float(np.sum(freqs * psd) / (np.sum(psd) + 1e-18))
    ratio_150 = float(np.sum(psd[freqs <= 150.0]) / (np.sum(psd) + 1e-18))
    assert centroid < 120.0, f"Expected warm centroid < 120 Hz, got {centroid:.1f} Hz"
    assert ratio_150 > 0.85, f"Expected >85% energy <= 150 Hz, got {ratio_150*100:.1f}%"

    # Both independent autocorrelation & IBI must measure 50.0-54.0 BPM (~52 BPM)
    ac_bpm, ac_r, _, _ = _measure_autocorr_bpm(y, sr)
    mean_ibi_bpm, med_ibi_bpm, n_beats, std_ibi = _measure_ibi_bpm(y, sr)
    assert 50.0 <= ac_bpm <= 54.0, f"Autocorr BPM out of range: {ac_bpm:.2f}"
    assert ac_r > 0.70
    assert 50.0 <= mean_ibi_bpm <= 54.0 and 50.0 <= med_ibi_bpm <= 54.0
    assert n_beats == 24
    assert std_ibi > 0.005  # natural subtle RSA HRV present

    # Quiet diastolic boundaries for zero-click seamless looping
    assert float(np.max(np.abs(y[:2400]))) < 1e-3
    assert float(np.max(np.abs(y[-2400:]))) < 1e-3


def test_mix_polymetric_layers_heartbeat_has_zero_gallop_and_zero_lr_pingpong() -> None:
    sr = 48000
    hb_mono = _decode_audio_mono_48k(HEARTBEAT_FLAC).astype(np.float32)
    rain_mono = _decode_audio_mono_48k(RAIN_OGG).astype(np.float32)

    # 1. 60-second mix of heartbeat + rain (hrtf_mono + stereo_bed) -> 50-54 BPM, ZERO 180 BPM gallop!
    meta: dict[str, Any] = {}
    mixed = mix_polymetric_layers(
        [
            PolymetricLayer(
                audio=hb_mono,
                sample_rate=sr,
                gain_db=-6.0,
                name="cc0_heartbeat_warm_slow",
                spatial_mode="hrtf_mono",
                pan_deg=-15.0,
                distance_m=0.18,
                preserve_rhythm=True,
                category="heartbeat",
            ),
            PolymetricLayer(
                audio=rain_mono,
                sample_rate=sr,
                gain_db=-22.0,
                name="cc0_rain_roof_cozy",
                spatial_mode="stereo_bed",
            ),
        ],
        duration_sec=60.0,
        sample_rate=sr,
        room_preset="off",
        out_metadata=meta,
    )
    assert mixed.shape == (60 * sr, 2)
    # Heartbeat must NOT be prime-chopped to 23.0 s; its period stays ~27.69 s
    assert meta["layer_periods_sec"][0] == pytest.approx(27.6923, abs=0.15)

    mono_mix = 0.5 * (mixed[:, 0].astype(np.float64) + mixed[:, 1].astype(np.float64))
    ac_bpm, ac_r, ac_curve, hop_sec = _measure_autocorr_bpm(mono_mix, sr)
    assert 50.0 <= ac_bpm <= 54.0, f"60s mixed heartbeat BPM drifted to {ac_bpm:.2f}"
    assert ac_r > 0.55

    # Verify ZERO 180 BPM gallop peak (lag ~0.333s must be well below 52 BPM fundamental)
    lag_180 = int(round(0.333 / hop_sec))
    gallop_peak = float(np.max(ac_curve[max(1, lag_180 - 4) : lag_180 + 5]))
    assert gallop_peak < ac_r * 0.55, f"Detected unexpected gallop peak {gallop_peak:.3f} vs fund {ac_r:.3f}"

    # 2. Even if mistakenly passed with spatial_mode='stereo_bed', heartbeat MUST NOT get 2.3s L/R ping-pong!
    hb_only_bed = mix_polymetric_layers(
        [
            PolymetricLayer(
                audio=hb_mono,
                sample_rate=sr,
                gain_db=0.0,
                name="cc0_heartbeat_warm_slow",
                spatial_mode="stereo_bed",
            )
        ],
        duration_sec=35.0,
        sample_rate=sr,
        room_preset="off",
    )
    # L and R envelopes must align at 0s lag (NOT shifted by 2.3s!)
    diff_rms = math.sqrt(float(np.mean((hb_only_bed[:, 0] - hb_only_bed[:, 1]) ** 2)))
    sig_rms = math.sqrt(float(np.mean(hb_only_bed[:, 0] ** 2)) + 1e-12)
    assert diff_rms / sig_rms < 0.05, "Heartbeat stereo_bed unexpectedly applied L/R decorrelation shift!"


def test_heartbeat_defaults_runtime_repacing_and_procedural_hrv() -> None:
    assert SoundscapeConfig().heartbeat_bpm == 52.0
    assert BUILTIN_PRESETS["heartbeat_hug"].soundscape.heartbeat_bpm == 52.0
    schema = load_schema_dict()
    assert schema["soundscape"]["items"]["heartbeat_bpm"]["default"] == 52
    assert ("heartbeat", "cc0_heartbeat_warm_slow", "hrtf_mono") in _STARTER_SLIDER_BED_MAP

    # Runtime repacing from 52 BPM -> 48 BPM
    sr = 48000
    hb_mono = _decode_audio_mono_48k(HEARTBEAT_FLAC).astype(np.float32)
    repaced_48 = repace_heartbeat_audio(hb_mono, sr, target_bpm=48.0, source_bpm=52.0)
    bpm_48, _, _, _ = _measure_autocorr_bpm(repaced_48[:, 0].astype(np.float64), sr)
    assert 46.5 <= bpm_48 <= 49.5, f"Expected ~48 BPM after repacing, got {bpm_48:.2f}"

    # Procedural _synthesize_heartbeat honors 52 BPM with subtle natural RSA HRV
    proc = _synthesize_heartbeat(24 * sr, sr, bpm=52.0)
    proc_bpm, _, _, _ = _measure_autocorr_bpm(proc[:, 0], sr)
    _, _, _, proc_std = _measure_ibi_bpm(proc[:, 0], sr)
    assert 50.5 <= proc_bpm <= 53.5
    assert proc_std > 0.004


def test_bundled_50bpm_heartbeat_acoustics_and_preserve_rhythm() -> None:
    """Bundled cc0_heartbeat_deep_sleep_50bpm.ogg must measure 48-52 BPM and obey preserve_rhythm."""
    assert HEARTBEAT_50_OGG.is_file(), f"Missing bundled 50 BPM heartbeat: {HEARTBEAT_50_OGG}"
    sr = 48000
    hb50 = _decode_audio_mono_48k(HEARTBEAT_50_OGG).astype(np.float32)
    bpm_raw, r_raw, _, _ = _measure_autocorr_bpm(hb50.astype(np.float64), sr)
    assert 48.0 <= bpm_raw <= 52.0, f"Expected 48-52 BPM on bundled 50 BPM stem, got {bpm_raw:.2f}"
    assert r_raw > 0.55

    meta: dict[str, Any] = {}
    mixed_60s = mix_polymetric_layers(
        [
            PolymetricLayer(
                audio=hb50,
                sample_rate=sr,
                gain_db=0.0,
                name="cc0_heartbeat_deep_sleep_50bpm",
                spatial_mode="stereo_bed",  # even if passed as stereo_bed, category='heartbeat' blocks ping-pong!
                category="heartbeat",
            )
        ],
        duration_sec=60.0,
        sample_rate=sr,
        room_preset="off",
        out_metadata=meta,
    )
    assert mixed_60s.shape == (60 * sr, 2)
    # Must preserve full ~27.60s cycle length (never prime-chopped to 23s)
    assert meta["layer_periods_sec"][0] == pytest.approx(27.60, abs=0.15)
    mono_60s = 0.5 * (mixed_60s[:, 0].astype(np.float64) + mixed_60s[:, 1].astype(np.float64))
    bpm_mix, r_mix, ac_curve, hop_sec = _measure_autocorr_bpm(mono_60s, sr)
    assert 48.0 <= bpm_mix <= 52.0, f"60s mixed 50 BPM heartbeat drifted to {bpm_mix:.2f}"
    lag_180 = int(round(0.333 / hop_sec))
    gallop_peak = float(np.max(ac_curve[max(1, lag_180 - 4) : lag_180 + 5]))
    assert gallop_peak < r_mix * 0.55, f"Unexpected gallop peak {gallop_peak:.3f} vs fund {r_mix:.3f}"

    # Zero 2.3s L/R ping-pong decorrelation shift
    diff_rms = math.sqrt(float(np.mean((mixed_60s[:, 0] - mixed_60s[:, 1]) ** 2)))
    sig_rms = math.sqrt(float(np.mean(mixed_60s[:, 0] ** 2)) + 1e-12)
    assert diff_rms / sig_rms < 0.05, "50 BPM heartbeat unexpectedly applied L/R decorrelation shift!"


# ---------------------------------------------------------------------------
# Part 3: Drama-3 Rich Inline Voice-Director Tags (vocal_cues.py)
# ---------------------------------------------------------------------------


def test_drama3_freeform_voice_director_tags_pass_through_and_clean_subtitles() -> None:
    # Arbitrary creative natural-language acting cues (ZERO hardcoded word list dependency!)
    ja_line = "[そっと微笑みながら、眠そうにゆっくりと] ふぅ……んっ……もうちょっと近くにいて。"
    zh_line = "[像融化的晚霞一样带着一点撒娇的懒散腔调] 嗯……别动哦，再靠近一点…… [轻轻抿了一下唇]"
    en_line = "[dreamy twilight velvet cadence, leaning closer with a warm smile] mmm... stay close..."
    hybrid_line = (
        "[极度贴近耳畔的慵懒温柔气声，带着缓慢柔和的呼吸感，语速极慢] "
        "呼……凑过来…… [soft kiss] ……嗯…… [gentle lip smack] 你身上的味道让人很安心…… "
        "[轻柔长吐息][更加柔和的耳畔低语] 今晚……别比我先睡着哦……"
    )
    stacked_line = (
        "[close binaural acting][warm gentle slow cadence][soft exhale] "
        "呼……你的耳朵怎么热起来了…… [playful quiet hum] 放松一点！ [quiet contented pause] 乖……"
    )
    preserved_prose = (
        "2026年 [2026] 这是第 [1] 段台词，参见 [第三章] 与 [link](https://example.com)，"
        "标记 [A] [x] [TODO] 与公式 [x + y = 3]。"
    )

    assert is_drama3_director_bracket("[そっと微笑みながら、眠そうにゆっくりと]") is True
    assert is_drama3_director_bracket("[像融化的晚霞一样带着一点撒娇的懒散腔调]") is True
    assert is_drama3_director_bracket("[dreamy twilight velvet cadence, leaning closer with a warm smile]") is True
    assert is_drama3_director_bracket("[playful quiet hum]") is True
    assert is_drama3_director_bracket("[2026]") is False
    assert is_drama3_director_bracket("[1]") is False
    assert is_drama3_director_bracket("[A]") is False
    assert is_drama3_director_bracket("[x]") is False
    assert is_drama3_director_bracket("[第三章]") is False
    assert is_drama3_director_bracket("[TODO]") is False
    assert is_drama3_director_bracket("[x + y = 3]") is False

    # 1. AlmoonDrama3 (fishaudio_drama3) preserves arbitrary author-crafted Drama-3 `[...]`
    #    director cues 100% verbatim without clobbering or double-stacking [耳语]<whisper>!
    for line, style, prov in (
        (ja_line, "whisper", "AlmoonDrama3"),
        (zh_line, "soft_breath", "AlmoonDrama3"),
        (en_line, "whisper", "fishaudio_drama3"),
        (hybrid_line, "whisper", "AlmoonDrama3"),
    ):
        out = format_text_for_tts_provider(line, voice_style=style, provider_hint=prov)
        assert out == line
        assert "<whisper>" not in out and "<soft>" not in out and "[ひそひそ声]" not in out

    # Exclamation softened in prose while keeping arbitrary stacked Drama-3 tags untouched
    stacked_tts = format_text_for_tts_provider(
        stacked_line, voice_style="whisper", provider_hint="AlmoonDrama3"
    )
    assert "[close binaural acting]" in stacked_tts
    assert "[playful quiet hum]" in stacked_tts
    assert "[quiet contented pause]" in stacked_tts
    assert "！" not in stacked_tts

    # 2. Subtitles & non-Drama-3 providers strip ALL natural-language director brackets cleanly!
    assert sanitize_text_for_subtitles(ja_line) == "ふぅ……んっ……もうちょっと近くにいて。"
    assert sanitize_subtitle_text(zh_line) == "嗯……别动哦，再靠近一点……"
    assert sanitize_text_for_subtitles(en_line) == "mmm... stay close..."
    assert (
        sanitize_subtitle_text(hybrid_line)
        == "呼……凑过来……嗯…… 你身上的味道让人很安心…… 今晚……别比我先睡着哦……"
    )
    assert (
        format_text_for_tts_provider(hybrid_line, voice_style="whisper", provider_hint="edge_tts")
        == "呼……凑过来……嗯…… 你身上的味道让人很安心…… 今晚……别比我先睡着哦……"
    )

    # 3. Citations, Markdown links, chapter labels, markers, code/math are NEVER stripped!
    assert sanitize_text_for_subtitles(preserved_prose) == preserved_prose
