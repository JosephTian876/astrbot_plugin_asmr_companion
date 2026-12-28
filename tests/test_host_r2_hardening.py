"""Round-2 hardening regression tests covering security, bridge compatibility,
route cleanup, chunked media streaming, concurrency/cancellation, DSP/soundscape
accuracy, config propagation, SSE limits, and media edge cases.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import sqlite3
import time
import wave
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest

from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import (
    AsmrConfigManager,
    build_configs_from_plugin_and_preset,
)
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import (
    MEDIA_STREAM_CHUNK_BYTES,
    PAGE_API_PREFIX,
    AsmrWebRouter,
    AsmrWebServer,
    _to_dashboard_response,
    iter_file_range_chunks,
    register_dashboard_routes,
)
from asmr_companion.core.binaural_dsp import (
    BinauralSpatializer,
    SegmentTiming,
    resample_audio,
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
from asmr_companion.core.pipeline import (
    AsmrRenderPipeline,
    PipelineOptions,
    SynthesizedAudio,
    write_pcm16_wav_sync,
)
from asmr_companion.core.soundscape import generate_soundscape
from asmr_companion.core.subtitles import generate_ass_subtitles
from asmr_companion.core.video_renderer import (
    decode_audio_bytes_to_wav,
    find_ffmpeg_binary,
    probe_media_info,
    render_cover_image_sync,
    render_video_mp4,
)
from main import AsmrCompanionPlugin

REPO_ROOT = Path(__file__).resolve().parents[1]


class _CountingTtsProvider:
    def __init__(self, pid: str, out_dir: Path, *, delay_sec: float = 0.05) -> None:
        self.id = pid
        self.out_dir = out_dir
        self.delay_sec = delay_sec
        self.provider_config = {"id": pid, "type": "mock_tts"}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)
        sr = 48000
        t = np.arange(int(sr * 0.25), dtype=np.float32) / float(sr)
        wave_arr = 0.2 * np.sin(2.0 * np.pi * 240.0 * t).astype(np.float32)
        out_path = self.out_dir / f"{self.id}_{len(self.calls)}.wav"
        write_pcm16_wav_sync(out_path, wave_arr, sr)
        return str(out_path)


class _StubContext:
    def __init__(self, tts_provider: Any | None = None) -> None:
        self._tts = tts_provider
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []
        self.sent: list[tuple[str, Any]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        if self._tts is not None and getattr(self._tts, "id", "") == pid:
            return self._tts
        return None

    def get_all_tts_providers(self) -> list[Any]:
        return [self._tts] if self._tts is not None else []

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._tts

    def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered_web_apis.append((route, handler, list(methods), desc))

    async def send_message(self, umo: str, chain: Any) -> bool:
        self.sent.append((umo, chain))
        return True


def _sample_storyboard(
    title: str = "加固测试",
    *,
    output_format: str = "audio_only",
) -> AsmrStoryboard:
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
                pan_start_deg=-35.0,
                pan_end_deg=35.0,
                distance_m=0.24,
            )
        ],
        binaural=BinauralConfig(enabled=True, sample_rate=48000, crossfade_ms=60.0),
        soundscape=SoundscapeConfig(ambient_mix_percent=20.0, rain=0.2, seed=7),
        subtitle_style=SubtitleStyleConfig(
            mode="bilingual_jp_zh", burn_in=False, export_markdown=True
        ),
        video=VideoRenderConfig(
            output_format=output_format, resolution="480p", fps=15, bokeh_density=0
        ),
    )


def test_b1_security_csrf_host_origin_and_untrusted_paths(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        workspace.mkdir(parents=True, exist_ok=True)
        inside_cover = workspace / "allowed_cover.png"
        inside_cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        outside_cover = tmp_path / "outside_cover.png"
        outside_cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        tts = _CountingTtsProvider("v1", tts_dir, delay_sec=0.01)
        ctx = _StubContext(tts)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=adapter,
            cep_bridge=cep,
        )
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"

        try:
            async with aiohttp.ClientSession() as client:
                # 1. text/plain & form-urlencoded simple-request CSRF rejected with 415
                async with client.post(
                    f"{base}/api/config",
                    data='{"general":{"enabled":false}}',
                    headers={"Content-Type": "text/plain"},
                ) as resp:
                    assert resp.status == 415
                async with client.post(
                    f"{base}/api/config",
                    data="enabled=false",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                ) as resp:
                    assert resp.status == 415

                # 2. Cross-site Sec-Fetch-Site and non-loopback / null Origin rejected with 403
                async with client.post(
                    f"{base}/api/config",
                    json={"general": {"enabled": False}},
                    headers={"Sec-Fetch-Site": "cross-site"},
                ) as resp:
                    assert resp.status == 403
                async with client.post(
                    f"{base}/api/config",
                    json={"general": {"enabled": False}},
                    headers={"Origin": "https://evil.example"},
                ) as resp:
                    assert resp.status == 403
                async with client.post(
                    f"{base}/api/config",
                    json={"general": {"enabled": False}},
                    headers={"Origin": "null"},
                ) as resp:
                    assert resp.status == 403

                # 3. Non-loopback Host header (DNS rebinding) rejected with 403
                async with client.get(
                    f"{base}/api/status",
                    headers={"Host": f"evil.rebind.example:{port}"},
                ) as resp:
                    assert resp.status == 403

                # 4. Dangerous ffmpeg_path & custom_sofa_path (incl. mixed-slash UNC) rejected with 422
                for bad_ff in (
                    r"\\attacker\share\ffmpeg.exe",
                    r"\/attacker\share\ffmpeg.exe",
                    r"/\attacker\share\ffmpeg.exe",
                    r"\/?\UNC\attacker\share\ffmpeg.exe",
                    r"C:\Windows\System32\cmd.exe",
                    "/bin/sh",
                ):
                    async with client.put(
                        f"{base}/api/config",
                        json={"video_delivery": {"ffmpeg_path": bad_ff}},
                    ) as resp:
                        assert resp.status == 422, f"Expected 422 for ffmpeg_path={bad_ff!r}"

                for bad_sofa in (
                    r"\\attacker\share\hrtf.sofa",
                    r"\/attacker\share\hrtf.sofa",
                    r"/\attacker\share\hrtf.sofa",
                    r"C:\temp\not_a_sofa.txt",
                ):
                    async with client.put(
                        f"{base}/api/config",
                        json={"binaural": {"custom_sofa_path": bad_sofa}},
                    ) as resp:
                        assert resp.status == 422, f"Expected 422 for custom_sofa_path={bad_sofa!r}"

                # 5. Untrusted ffmpeg_path, custom_sofa_path, cover_image_path rejected in POST /api/jobs
                base_sb = _sample_storyboard().to_dict()
                bad_payloads = [
                    {**base_sb, "video": {**base_sb["video"], "ffmpeg_path": r"C:\ffmpeg\bin\ffmpeg.exe"}},
                    {**base_sb, "binaural": {**base_sb["binaural"], "custom_sofa_path": r"C:\hrtf.sofa"}},
                    {**base_sb, "video": {**base_sb["video"], "cover_image_path": str(outside_cover)}},
                    {**base_sb, "video": {**base_sb["video"], "cover_image_path": r"\\attacker\share\c.png"}},
                    {**base_sb, "video": {**base_sb["video"], "cover_image_path": r"\/attacker\share\c.png"}},
                    {**base_sb, "video": {**base_sb["video"], "cover_image_path": r"/\attacker\share\c.png"}},
                ]
                for bad_sb in bad_payloads:
                    async with client.post(
                        f"{base}/api/jobs",
                        json={"mode": "storyboard", "auto_deliver": False, "storyboard": bad_sb},
                    ) as resp:
                        assert resp.status == 422

                # Workspace-contained cover_image_path succeeds (202)
                good_sb = {**base_sb, "video": {**base_sb["video"], "cover_image_path": str(inside_cover)}}
                async with client.post(
                    f"{base}/api/jobs",
                    json={"mode": "storyboard", "auto_deliver": False, "storyboard": good_sb},
                ) as resp:
                    assert resp.status == 202
        finally:
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())


def test_b2_bridge_safe_endpoints_and_hmac_signed_media_urls(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        tts = _CountingTtsProvider("v1", tts_dir, delay_sec=0.01)
        ctx = _StubContext(tts)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=adapter,
            cep_bridge=cep,
        )
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"

        job_dir = workspace / "jobs" / "asmr_bridge_job"
        job_dir.mkdir(parents=True, exist_ok=True)
        mp4_file = job_dir / "video.mp4"
        mp4_bytes = b"FTYPMP4DATA" * 100
        mp4_file.write_bytes(mp4_bytes)
        cover_file = job_dir / "cover.png"
        cover_bytes = b"\x89PNG\r\n\x1a\n" + b"\x42" * 64
        cover_file.write_bytes(cover_bytes)
        md_file = job_dir / "script.md"
        md_file.write_text("# 桥接脚本测试\n\n晚安。", encoding="utf-8")
        huge_wav = job_dir / "huge.wav"
        huge_wav.write_bytes(b"\x00" * (4 * 1024 * 1024 + 64))

        await store.create_job(
            AsmrJob(
                job_id="asmr_bridge_job",
                storyboard=_sample_storyboard("桥接测试"),
                status="completed",
                outputs={
                    "mp4": str(mp4_file),
                    "cover": str(cover_file),
                    "md": str(md_file),
                    "wav": str(huge_wav),
                },
            )
        )

        try:
            async with aiohttp.ClientSession() as client:
                # 1. Status exposes standalone_base_url & signed_logo_url (and NO ACAO on API!)
                async with client.get(f"{base}/api/status") as resp:
                    assert resp.status == 200
                    assert "Access-Control-Allow-Origin" not in resp.headers
                    rt = (await resp.json())["data"]["runtime"]
                    assert rt["standalone_base_url"] == base
                    signed_logo_url = rt["signed_logo_url"]
                    assert "?sig=" in signed_logo_url and "&exp=" in signed_logo_url

                # Signed logo works even from sandboxed iframe Origin: null + Sec-Fetch-Site: cross-site
                async with client.get(
                    signed_logo_url,
                    headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"},
                ) as resp:
                    assert resp.status == 200
                    assert resp.headers.get("Access-Control-Allow-Origin") == "*"
                    assert (await resp.read())[:4] == b"\x89PNG"

                # 2. GET /api/logo-data
                async with client.get(f"{base}/api/logo-data") as resp:
                    assert resp.status == 200
                    ldata = (await resp.json())["data"]
                    assert ldata["content_type"] == "image/png"
                    decoded_logo = base64.b64decode(ldata["data_base64"])
                    assert decoded_logo == (REPO_ROOT / "logo.png").read_bytes()

                # 3. GET & POST /api/preview/soundscape?format=json
                async with client.get(
                    f"{base}/api/preview/soundscape?format=json&duration_sec=1.2&rain=0.5&heartbeat_bpm=60"
                ) as resp:
                    assert resp.status == 200
                    pdata = (await resp.json())["data"]
                    assert pdata["content_type"] == "audio/wav"
                    wav_raw = base64.b64decode(pdata["data_base64"])
                    assert wav_raw[:4] == b"RIFF"
                    with wave.open(io.BytesIO(wav_raw), "rb") as wf:
                        assert wf.getnchannels() == 2
                        assert wf.getframerate() == 48000

                async with client.post(
                    f"{base}/api/preview/soundscape",
                    json={"format": "json", "duration_sec": 1.1, "soundscape": {"fireplace": 0.4}},
                ) as resp:
                    assert resp.status == 200
                    pdata2 = (await resp.json())["data"]
                    assert base64.b64decode(pdata2["data_base64"])[:4] == b"RIFF"

                # 4. GET /api/jobs/{id}/script
                async with client.get(f"{base}/api/jobs/asmr_bridge_job/script") as resp:
                    assert resp.status == 200
                    sdata = (await resp.json())["data"]
                    assert sdata["job_id"] == "asmr_bridge_job"
                    assert "桥接脚本测试" in sdata["content"]

                # 5. GET /api/jobs/{id}/media-data/{kind} (+ 413 oversize cap)
                async with client.get(f"{base}/api/jobs/asmr_bridge_job/media-data/cover") as resp:
                    assert resp.status == 200
                    cdata = (await resp.json())["data"]
                    assert cdata["content_type"] == "image/png"
                    assert base64.b64decode(cdata["data_base64"]) == cover_bytes

                async with client.get(f"{base}/api/jobs/asmr_bridge_job/media-data/wav") as resp:
                    assert resp.status == 413

                # 6. Signed media URLs allow Origin: null + cross-site Range streaming; tampered/expired rejected
                async with client.get(f"{base}/api/jobs/asmr_bridge_job") as resp:
                    assert resp.status == 200
                    jdoc = (await resp.json())["data"]["job"]
                    signed_mp4 = jdoc["signed_media_urls"]["mp4"]

                async with client.get(
                    signed_mp4,
                    headers={"Origin": "null", "Sec-Fetch-Site": "cross-site", "Range": "bytes=0-19"},
                ) as resp:
                    assert resp.status == 206
                    assert resp.headers.get("Access-Control-Allow-Origin") == "*"
                    assert await resp.read() == mp4_bytes[:20]

                tampered_url = signed_mp4.replace("?sig=", "?sig=deadbeef")
                async with client.get(
                    tampered_url,
                    headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"},
                ) as resp:
                    assert resp.status == 403

                expired_sig, _ = router.sign_media_token("asmr_bridge_job", "mp4", ttl_sec=1)
                expired_url = f"{base}/api/jobs/asmr_bridge_job/media/mp4?sig={expired_sig}&exp=1000"
                async with client.get(
                    expired_url,
                    headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"},
                ) as resp:
                    assert resp.status == 403

                # 7. POST /api/jobs/{id}/delete (PluginViewFrame bridge alias)
                async with client.post(
                    f"{base}/api/jobs/asmr_bridge_job/delete",
                    json={"remove_files": True},
                ) as resp:
                    assert resp.status == 200
                    assert (await resp.json())["data"]["deleted"] is True
                assert not mp4_file.exists()
        finally:
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())


def test_b3_dashboard_routes_unregistered_cleanly_on_terminate(tmp_path: Path) -> None:
    async def _run() -> None:
        ctx = _StubContext()
        unrelated = ("/other_plugin/ping", lambda: {"ok": True}, ["GET"], "unrelated")
        ctx.registered_web_apis.append(unrelated)

        plugin = AsmrCompanionPlugin(
            context=ctx,
            data_dir=tmp_path / "plugin_data",
            web_port=0,
            start_embedded_server=False,
        )
        routes = [r[0] for r in ctx.registered_web_apis]
        assert f"{PAGE_API_PREFIX}/jobs/<job_id>/delete" in routes
        assert f"{PAGE_API_PREFIX}/jobs/<job_id>/script" in routes
        assert f"{PAGE_API_PREFIX}/jobs/<job_id>/media-data/<kind>" in routes
        assert f"{PAGE_API_PREFIX}/logo-data" in routes
        assert len(ctx.registered_web_apis) > 30

        await plugin.initialize()
        await plugin.terminate()

        # Every plugin route removed; unrelated third-party route untouched!
        assert ctx.registered_web_apis == [unrelated]

    asyncio.run(_run())


def test_b4_chunked_streaming_media_multi_chunk_200_206_head_and_starlette(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        ctx = _StubContext()
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config)
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=adapter,
            cep_bridge=cep,
        )

        # Create 700 KiB file (> 2 * 256 KiB chunks)
        media_dir = workspace / "jobs" / "asmr_chunked"
        media_dir.mkdir(parents=True, exist_ok=True)
        big_mp4 = media_dir / "big.mp4"
        payload = bytes((i * 31) % 256 for i in range(700 * 1024))
        big_mp4.write_bytes(payload)
        await store.create_job(
            AsmrJob(
                job_id="asmr_chunked",
                storyboard=_sample_storyboard("分块流测试"),
                status="completed",
                outputs={"mp4": str(big_mp4)},
            )
        )

        # 1. handle_media returns kind="range_file" descriptor (NOT full bytes in memory!)
        res = await router.handle_media("asmr_chunked", "mp4")
        assert res.kind == "range_file"
        assert isinstance(res.body, dict) and res.body["size"] == len(payload)

        chunks: list[bytes] = []
        async for ch in iter_file_range_chunks(res.body["path"], res.body["start"], res.body["end"]):
            assert len(ch) <= MEDIA_STREAM_CHUNK_BYTES
            chunks.append(ch)
        assert len(chunks) == 3
        assert b"".join(chunks) == payload

        # 2. Starlette Dashboard bridge returns StreamingResponse yielding multiple chunks
        dash_resp = _to_dashboard_response(res)
        from starlette.responses import StreamingResponse

        assert isinstance(dash_resp, StreamingResponse)
        dash_chunks: list[bytes] = []
        async for ch in dash_resp.body_iterator:
            dash_chunks.append(bytes(ch))
        assert len(dash_chunks) == 3
        assert b"".join(dash_chunks) == payload

        # 3. Standalone aiohttp server streams 200, 206, and HEAD identically
        server = AsmrWebServer(router, host="127.0.0.1", port=0)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base}/api/jobs/asmr_chunked/media/mp4") as r200:
                    assert r200.status == 200
                    assert await r200.read() == payload
                async with client.get(
                    f"{base}/api/jobs/asmr_chunked/media/mp4",
                    headers={"Range": "bytes=200000-599999"},
                ) as r206:
                    assert r206.status == 206
                    assert r206.headers["Content-Range"] == f"bytes 200000-599999/{len(payload)}"
                    assert await r206.read() == payload[200000:600000]
                async with client.head(f"{base}/api/jobs/asmr_chunked/media/mp4") as rhead:
                    assert rhead.status == 200
                    assert int(rhead.headers["Content-Length"]) == len(payload)
                    assert await rhead.read() == b""
        finally:
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())


def test_b5_duplicate_segment_singleflight_and_hard_cancel(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "performance": {"tts_concurrency": 4, "max_concurrent_jobs": 2},
                "video_delivery": {"auto_deliver_chat": False},
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        # Subtest A: 4 identical phrases under tts_concurrency=4 -> singleflight synthesizes ONCE
        tts_sf = _CountingTtsProvider("SFVoice", tts_dir, delay_sec=0.12)
        ctx = _StubContext(tts_sf)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, context=ctx)

        dup_segs = [
            AsmrSegment(
                index=i,
                text_spoken="ゆっくり眠ってね。",
                text_subtitle_primary="ゆっくり眠ってね。",
                text_subtitle_secondary="安心睡吧。",
                pause_after_sec=0.2,
                pan_start_deg=-30.0,
                pan_end_deg=30.0,
                distance_m=0.25,
            )
            for i in range(4)
        ]
        sb_dup = AsmrStoryboard(
            title="重复分镜去重测试",
            preset_id="sleep_whisper",
            segments=dup_segs,
            binaural=BinauralConfig(enabled=True, sample_rate=48000, crossfade_ms=50.0),
            soundscape=SoundscapeConfig(ambient_mix_percent=15.0, rain=0.1, seed=1),
            subtitle_style=SubtitleStyleConfig(burn_in=False, export_markdown=True),
            video=VideoRenderConfig(output_format="audio_only", bokeh_density=0),
        )
        try:
            job_sf = await runner.submit_storyboard(sb_dup, auto_deliver=False)
            for _ in range(150):
                cur = await store.get_job(job_sf.job_id)
                if cur and cur.status in ("completed", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.05)
            done = await store.get_job(job_sf.job_id)
            assert done is not None and done.status == "completed", done.error if done else ""
            assert len(tts_sf.calls) == 1, f"Expected singleflight 1 call, got {len(tts_sf.calls)}"
            assert done.metrics["segments_synthesized"] == 1
            assert done.metrics["segments_reused"] == 3

            # Subtest B: Hard cancel while blocked inside a 30s slow TTS call
            slow_tts = _CountingTtsProvider("SlowVoice", tts_dir, delay_sec=30.0)
            ctx_slow = _StubContext(slow_tts)
            slow_runner = AsmrJobRunner(
                workspace,
                store,
                MultiTtsAdapter(ctx_slow, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp2"),
                cfg_mgr,
                context=ctx_slow,
            )
            try:
                job_slow = await slow_runner.submit_storyboard(
                    _sample_storyboard("长阻塞取消测试"), auto_deliver=False
                )
                for _ in range(40):
                    if slow_tts.calls:
                        break
                    await asyncio.sleep(0.05)
                assert slow_tts.calls, "Slow TTS should have started"

                t0 = time.monotonic()
                cancelled = await slow_runner.cancel_job(job_slow.job_id)
                elapsed = time.monotonic() - t0
                assert cancelled.status == "cancelled"
                assert elapsed < 3.5, f"cancel_job took too long ({elapsed:.2f}s)"

                # Cancelled job cannot be overwritten back to completed or failed in SQLite!
                await store.complete_job(job_slow.job_id, {"wav": "fake.wav"}, {})
                await store.fail_job(job_slow.job_id, "late error")
                reloaded = await store.get_job(job_slow.job_id)
                assert reloaded is not None and reloaded.status == "cancelled"
            finally:
                await slow_runner.shutdown()
        finally:
            await runner.shutdown()

    asyncio.run(_run())


def test_n1_n2_n3_dsp_soundscape_and_resampling_precision() -> None:
    sr = 48000

    # N1: Beat-snapped heartbeat tiling across 25s (60 BPM -> 1.00s spacing across seams)
    hb_cfg = SoundscapeConfig(
        ambient_mix_percent=100.0,
        rain=0.0,
        raindrops=0.0,
        fireplace=0.0,
        wind=0.0,
        fabric=0.0,
        heartbeat=1.0,
        heartbeat_bpm=60.0,
        room_tone=0.0,
        seed=42,
    )
    hb_stereo = generate_soundscape(25.0, sample_rate=sr, config=hb_cfg, max_tile_sec=10.0)
    mono_env = np.abs(hb_stereo[:, 0])
    # Detect each beat's lub peak in 0.55s refractory windows
    peaks: list[float] = []
    threshold = float(np.max(mono_env)) * 0.45
    idx = 0
    n = mono_env.size
    while idx < n:
        if mono_env[idx] >= threshold:
            win_end = min(n, idx + int(0.18 * sr))
            peak_pos = idx + int(np.argmax(mono_env[idx:win_end]))
            peaks.append(peak_pos / float(sr))
            idx = peak_pos + int(0.65 * sr)
        else:
            idx += 1
    assert len(peaks) >= 22
    intervals = np.diff(peaks)
    assert float(np.min(intervals)) > 0.94, f"Heartbeat seam jump detected: min IBI={np.min(intervals):.3f}s"
    assert float(np.max(intervals)) < 1.06, f"Heartbeat seam gap detected: max IBI={np.max(intervals):.3f}s"

    # N2: Causal analytical HRIR preserves full near-field 150 Hz warmth at az=0°
    t_warm = np.arange(sr, dtype=np.float64) / float(sr)
    tone_150 = (0.20 * np.sin(2.0 * math.pi * 150.0 * t_warm)).astype(np.float32)
    sp_warm = BinauralSpatializer(
        BinauralConfig(
            enabled=True,
            sample_rate=sr,
            proximity_warmth_db=6.0,
            deesser_strength=0.0,
            breath_softening=0.0,
        )
    )
    sp_flat = BinauralSpatializer(
        BinauralConfig(
            enabled=True,
            sample_rate=sr,
            proximity_warmth_db=0.0,
            deesser_strength=0.0,
            breath_softening=0.0,
        )
    )
    out_warm = sp_warm.render_trajectory(
        tone_150, pan_start_deg=0.0, pan_end_deg=0.0, distance_start_m=0.18
    )
    out_flat = sp_flat.render_trajectory(
        tone_150, pan_start_deg=0.0, pan_end_deg=0.0, distance_start_m=0.18
    )
    mid = slice(sr // 4, (3 * sr) // 4)
    rms_warm = float(np.sqrt(np.mean(out_warm[mid] ** 2)))
    rms_flat = float(np.sqrt(np.mean(out_flat[mid] ** 2)))
    warmth_gain_db = 20.0 * math.log10(rms_warm / max(rms_flat, 1e-9))
    assert warmth_gain_db >= 3.5, f"Expected causal 150 Hz warmth >= +3.5 dB, got {warmth_gain_db:.2f} dB"

    # N3: Overlap-add bandlimited FFT resampling for long signals (> 131,072 samples)
    n_long = 160_000  # > 131,072 chunk threshold
    t_long = np.arange(n_long, dtype=np.float64) / 24000.0
    sine_24k = (0.5 * np.sin(2.0 * math.pi * 1000.0 * t_long)).astype(np.float32)
    up_48k = resample_audio(sine_24k, 24000, 48000)
    assert up_48k.shape == (320_000,)
    assert np.all(np.isfinite(up_48k))
    # Measure spectral SNR in steady-state middle 65536 samples
    seg = up_48k[100_000 : 100_000 + 65536].astype(np.float64) * np.hanning(65536)
    spec = np.abs(np.fft.rfft(seg)) ** 2
    freqs = np.fft.rfftfreq(65536, d=1.0 / 48000.0)
    sig_mask = np.abs(freqs - 1000.0) <= 25.0
    sig_power = float(np.sum(spec[sig_mask]))
    noise_power = float(np.sum(spec[~sig_mask])) + 1e-18
    snr_db = 10.0 * math.log10(sig_power / noise_power)
    assert snr_db >= 45.0, f"Expected clean FFT OLA resampler SNR >= 45 dB, got {snr_db:.2f} dB"


def test_n4_n5_n6_n7_n8_n9_hardening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # N7: requirements.txt specifies aiohttp and drops unused httpx
    req_text = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "aiohttp" in req_text
    assert "httpx" not in req_text

    # N5 (part 1): User-customized settings survive non-custom preset composition
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_n5.json")
    cfg_mgr.update_config_sync(
        {
            "subtitles_visual": {
                "subtitle_mode": "primary_only",
                "bokeh_density": 12,
                "visual_theme": "aurora_mist",
            },
            "video_delivery": {"target_lufs": -16.0, "true_peak_dbtp": -1.0},
            "binaural": {"deesser_strength": 0.85, "default_distance_m": 0.45},
        }
    )
    b_cfg, _s_cfg, sub_cfg, v_cfg = build_configs_from_plugin_and_preset(
        cfg_mgr.get_config(), preset_id="rainy_fireplace"
    )
    assert sub_cfg.mode == "primary_only"
    assert v_cfg.bokeh_density == 12
    assert v_cfg.visual_theme == "aurora_mist"
    assert v_cfg.target_lufs == pytest.approx(-16.0)
    assert v_cfg.true_peak_dbtp == pytest.approx(-1.0)
    assert b_cfg.deesser_strength == pytest.approx(0.85)

    # N9 (part 1): ASS header sanitization + non-overlapping zero-pause subtitle clamp
    timings = [
        SegmentTiming(0, 0, 48000, 0.0, 1.0, "一", "One", "whisper", 0.0, 0.0, 0.25),
        SegmentTiming(1, 43200, 96000, 0.9, 2.0, "二", "Two", "whisper", 0.0, 0.0, 0.25),
    ]
    ass_text = generate_ass_subtitles(
        timings,
        style=SubtitleStyleConfig(
            mode="primary_only",
            font_primary="Noto Sans, Evil\nFont",
        ),
        title="标题\n[Events]\r\nDialogue: injected",
    )
    assert not any(ln.startswith("Dialogue: injected") for ln in ass_text.splitlines())
    assert sum(1 for ln in ass_text.splitlines() if ln.strip() == "[Events]") == 1
    assert "Noto Sans Evil Font" in ass_text
    dialogue_lines = [ln for ln in ass_text.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2
    first_end = dialogue_lines[0].split(",")[2]
    second_start = dialogue_lines[1].split(",")[1]
    assert first_end == second_start == "0:00:00.90"

    async def _run_async() -> None:
        workspace = tmp_path / "ws_n"
        tts_dir = tmp_path / "tts_n"
        tts_dir.mkdir(parents=True, exist_ok=True)
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        # N4: Orphan raw_mix/master WAV cleaned when render fails mid-pipeline
        import asmr_companion.core.pipeline as pipeline_mod

        pipeline = AsmrRenderPipeline(
            workspace,
            store,
            PipelineOptions(
                enable_segment_checkpoint=False,
                keep_intermediate_wav=False,
                temp_cleanup_on_finish=True,
            ),
        )
        sb_fail = _sample_storyboard("失败清理测试", output_format="mp4")

        async def _tiny_tts(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            _ = seg, attempt
            return SynthesizedAudio(
                sample_rate=48000,
                samples=np.zeros(12000, dtype=np.float32),
            )

        async def _boom_render(*args: Any, **kwargs: Any) -> Any:
            _ = args, kwargs
            raise RuntimeError("simulated render failure")

        with monkeypatch.context() as mp:
            mp.setattr(pipeline_mod, "render_video_mp4", _boom_render)
            with pytest.raises(RuntimeError, match="simulated render failure"):
                await pipeline.run(sb_fail, _tiny_tts, job_id="asmr_fail_clean")
        fail_dir = workspace / "jobs" / "asmr_fail_clean"
        assert not (fail_dir / "raw_mix.wav").exists()
        assert not (fail_dir / "master.wav").exists()
        # N2: enable_segment_checkpoint=False must not write orphan segment_cache/*.wav files
        seg_cache_dir = workspace / "segment_cache"
        assert not list(seg_cache_dir.glob("*.wav")) if seg_cache_dir.exists() else True

        # N5 (part 2): cache_retention_days prunes expired checkpoints
        stale_wav = workspace / "checkpoints" / "stale_key.wav"
        stale_wav.parent.mkdir(parents=True, exist_ok=True)
        stale_wav.write_bytes(b"RIFF" + b"\x00" * 40)
        await store.put_segment_checkpoint("stale_key", str(stale_wav), 48000, 0.5)
        conn = sqlite3.connect(str(store.db_path))
        conn.execute(
            "UPDATE segment_checkpoints SET last_used_at = ? WHERE cache_key = ?",
            (time.time() - 40 * 86400.0, "stale_key"),
        )
        conn.commit()
        conn.close()
        pruned = await store.prune_expired_checkpoints(30)
        assert pruned == 1
        assert not stale_wav.exists()

        # N5 (part 3) + N6: update_config_sync inside running event loop fires listener & flushes
        listener_hits: list[dict[str, Any]] = []
        cfg_n6 = AsmrConfigManager(persist_path=tmp_path / "cfg_n6.json")
        cfg_n6.add_change_listener(lambda snap: listener_hits.append(snap))
        cfg_n6.update_config_sync({"performance": {"max_concurrent_jobs": 5}})
        await cfg_n6.flush_pending_writes()
        assert len(listener_hits) == 1
        assert AsmrConfigManager(persist_path=tmp_path / "cfg_n6.json").get_value(
            "performance.max_concurrent_jobs"
        ) == 5

        # N5 (part 4): default_distance_m applied on quick job & deliver_progress_notices=False quiet
        await cfg_n6.update_config(
            {
                "binaural": {"default_distance_m": 0.45},
                "video_delivery": {"auto_deliver_chat": True, "deliver_progress_notices": False},
            }
        )
        tts_n5 = _CountingTtsProvider("N5Voice", tts_dir, delay_sec=0.01)
        ctx_n5 = _StubContext(tts_n5)
        adapter_n5 = MultiTtsAdapter(ctx_n5, cfg_n6.get_config, temp_dir=workspace / "tts_tmp_n5")
        runner_n5 = AsmrJobRunner(
            workspace,
            store,
            adapter_n5,
            cfg_n6,
            context=ctx_n5,
            max_sse_per_job=2,
            max_sse_global=4,
        )
        try:
            qjob = await runner_n5.submit_quick_job(
                preset_id="sleep_whisper",
                title="默认距离测试",
                overrides={"video": {"output_format": "audio_only", "bokeh_density": 0}},
                session_umo="aiocqhttp:FriendMessage:99",
                auto_deliver=True,
            )
            assert all(seg.distance_m == pytest.approx(0.45) for seg in qjob.storyboard.segments)
            for _ in range(120):
                cur = await store.get_job(qjob.job_id)
                if cur and cur.status in ("completed", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.05)
            assert not any(
                isinstance(m[1], dict) and m[1].get("type") == "plain" for m in ctx_n5.sent
            )

            # N8: Dashboard SSE returns 404 for nonexistent job & 429 when SSE subscriber limit hit
            cep_n8 = AsmrCepBridge(plugin=object(), config_manager=cfg_n6, context=ctx_n5)
            router_n8 = AsmrWebRouter(
                plugin_root=REPO_ROOT,
                workspace_dir=workspace,
                config_manager=cfg_n6,
                job_store=store,
                job_runner=runner_n5,
                tts_adapter=adapter_n5,
                cep_bridge=cep_n8,
            )
            register_dashboard_routes(ctx_n5, router_n8)
            events_handler = next(
                h for r, h, _m, _d in ctx_n5.registered_web_apis if r == f"{PAGE_API_PREFIX}/jobs/<job_id>/events"
            )
            resp_404 = await events_handler("asmr_does_not_exist")
            assert getattr(resp_404, "status_code", None) == 404

            # Occupy both per-job SSE slots -> 3rd gets 429 on BOTH Dashboard and standalone
            q1 = runner_n5.subscribe_events(qjob.job_id)
            q2 = runner_n5.subscribe_events(qjob.job_id)
            try:
                resp_429_dash = await events_handler(qjob.job_id)
                assert getattr(resp_429_dash, "status_code", None) == 429

                srv = AsmrWebServer(router_n8, host="127.0.0.1", port=0)
                p = await srv.start()
                try:
                    async with aiohttp.ClientSession() as client:
                        async with client.get(f"http://127.0.0.1:{p}/api/jobs/{qjob.job_id}/events") as r429:
                            assert r429.status == 429
                finally:
                    await srv.stop()
            finally:
                runner_n5.unsubscribe_events(qjob.job_id, q1)
                runner_n5.unsubscribe_events(qjob.job_id, q2)
        finally:
            await runner_n5.shutdown()

        # N9 (part 2 & 3): Real non-faststart .m4a decode + 44.1 kHz MP4 sample rate fidelity
        ffmpeg_bin = find_ffmpeg_binary()
        src_wav = tmp_path / "src_44k.wav"
        t44 = np.arange(int(44100 * 0.4), dtype=np.float32) / 44100.0
        stereo_44 = np.stack(
            [0.25 * np.sin(2.0 * np.pi * 330.0 * t44), 0.25 * np.sin(2.0 * np.pi * 330.0 * t44)],
            axis=1,
        ).astype(np.float32)
        write_pcm16_wav_sync(src_wav, stereo_44, 44100)

        # Build non-faststart .m4a (moov atom at end of file — would fail on pipe:0!)
        m4a_path = tmp_path / "non_faststart.m4a"
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin,
            "-y",
            "-i",
            str(src_wav),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(m4a_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        assert proc.returncode == 0 and m4a_path.is_file()

        dec_wav = tmp_path / "decoded_from_m4a.wav"
        out_dec = await decode_audio_bytes_to_wav(m4a_path.read_bytes(), dec_wav, target_sr=48000)
        assert Path(out_dec).is_file() and Path(out_dec).stat().st_size > 1000

        # Render MP4 preserving 44100 Hz sample rate
        cover_44 = tmp_path / "cover_44k.png"
        render_cover_image_sync(cover_44, width=854, height=480, visual_theme="minimal_clean")
        mp4_44 = tmp_path / "out_44k.mp4"
        render_res = await render_video_mp4(
            src_wav,
            cover_44,
            mp4_44,
            duration_sec=0.4,
            video_config=VideoRenderConfig(
                output_format="mp4",
                resolution="480p",
                fps=15,
                bokeh_density=0,
                ken_burns_enabled=False,
                audio_glow_bar_enabled=False,
            ),
            audio_sample_rate=44100,
            burn_subtitles=False,
        )
        probe = await probe_media_info(render_res.output_path, ffmpeg_path=ffmpeg_bin)
        audio_streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]
        assert audio_streams and int(audio_streams[0]["sample_rate"]) == 44100

        # N9 (part 4): asmr_rerecord_segment rejects invalid pan_start_deg=120.0 explicitly
        plugin = AsmrCompanionPlugin(
            context=_StubContext(),
            data_dir=tmp_path / "tool_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            await plugin.job_store.create_job(
                AsmrJob(
                    job_id="asmr_pan_check",
                    storyboard=_sample_storyboard("方位校验"),
                    status="completed",
                )
            )
            raw_res = await plugin.asmr_rerecord_segment(
                event=None,  # type: ignore[arg-type]
                job_id="asmr_pan_check",
                segment_index=0,
                pan_start_deg=120.0,
            )
            parsed = json.loads(raw_res)
            assert parsed["ok"] is False
            assert "pan" in parsed["error"].lower() or "90" in parsed["error"]
        finally:
            await plugin.terminate()

    asyncio.run(_run_async())


def test_r2_blind_review_b2_b3_and_n1_to_n7_regressions(tmp_path: Path) -> None:
    import sys
    from asmr_companion.astrbot_host.web_api import ApiResult, err_envelope
    from asmr_companion.core.video_renderer import _run_subprocess_cancellable

    # N5: ASS color validation blocks Style injection (both __post_init__ & defensive renderer)
    with pytest.raises(ValueError, match="primary_color_ass"):
        SubtitleStyleConfig(primary_color_ass="&H00FFFFFF,100\n[Events]")
    mutated_style = SubtitleStyleConfig(mode="primary_only")
    mutated_style.primary_color_ass = "&H00FFFFFF,injected\n[Events]"
    safe_ass = generate_ass_subtitles(
        [SegmentTiming(0, 0, 48000, 0.0, 1.0, "测试", "", "whisper", 0.0, 0.0, 0.25)],
        style=mutated_style,
    )
    assert "injected" not in safe_ass
    assert "&H00F8FAFC" in safe_ass

    # N4: Dashboard error responses mirror top-level `message` for AstrBot PluginViewFrame
    dash_err = _to_dashboard_response(
        ApiResult(kind="json", status=422, body=err_envelope("INVALID_CONFIG", "参数超限"))
    )
    err_json = json.loads(dash_err.body.decode("utf-8"))
    assert err_json["ok"] is False
    assert err_json["message"] == "参数超限"
    assert err_json["error"]["message"] == "参数超限"

    # N7 (docs): README accurately lists aiohttp and 0.34 m for rainy_fireplace
    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "`aiohttp`" in readme_text and "`httpx`" not in readme_text
    assert "0.34 m" in readme_text

    async def _run_async() -> None:
        # N1: _run_subprocess_cancellable kills timed-out subprocess when cancel_event is None
        t0 = time.monotonic()
        with pytest.raises(asyncio.TimeoutError):
            await _run_subprocess_cancellable(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                timeout_sec=0.25,
                cancel_event=None,
            )
        assert time.monotonic() - t0 < 2.5

        workspace = tmp_path / "ws_r2b"
        tts_dir = tmp_path / "tts_r2b"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_r2b.json")
        configured_sofa = str(tmp_path / "personal_hrtf.sofa")
        configured_ff = str(find_ffmpeg_binary())
        await cfg_mgr.update_config(
            {
                "binaural": {"custom_sofa_path": configured_sofa},
                "video_delivery": {"ffmpeg_path": configured_ff, "auto_deliver_chat": False},
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        tts = _CountingTtsProvider("R2Voice", tts_dir, delay_sec=0.01)
        ctx = _StubContext(tts)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=adapter,
            cep_bridge=cep,
        )

        # B2: Studio submit with server-configured custom_sofa_path & ffmpeg_path succeeds (202)
        # AND empty overrides in storyboard payload NEVER clobber server-configured paths!
        sb_dict = _sample_storyboard("B2服务器路径保留").to_dict()
        sb_dict["binaural"]["custom_sofa_path"] = ""
        sb_dict["video"]["ffmpeg_path"] = ""
        res_create = await router.handle_create_job(
            {"mode": "storyboard", "auto_deliver": False, "storyboard": sb_dict}
        )
        assert res_create.status == 202
        created_job = res_create.body["data"]["job"]
        assert created_job["storyboard"]["binaural"]["custom_sofa_path"] == configured_sofa
        assert created_job["storyboard"]["video"]["ffmpeg_path"] == configured_ff
        created_id = created_job["job_id"]

        for _ in range(120):
            cur = await store.get_job(created_id)
            if cur and cur.status in ("completed", "failed", "cancelled"):
                break
            await asyncio.sleep(0.05)
        done = await store.get_job(created_id)
        assert done is not None and done.status == "completed"

        # N3: cancel_job() on an already-completed job MUST preserve status == "completed"
        after_cancel = await runner.cancel_job(created_id)
        assert after_cancel.status == "completed"
        reloaded_done = await store.get_job(created_id)
        assert reloaded_done is not None and reloaded_done.status == "completed"

        # B3: When general.enabled is False, rerecord returns 503 via Web API and ok=False via LLM tool
        await cfg_mgr.update_config({"general": {"enabled": False}})
        res_rr_503 = await router.handle_rerecord_segment(
            created_id, 0, {"text_spoken": "禁用时重录测试"}
        )
        assert res_rr_503.status == 503
        assert res_rr_503.body["error"]["code"] == "PLUGIN_DISABLED"

        plugin = AsmrCompanionPlugin(
            context=_StubContext(),
            data_dir=tmp_path / "disabled_tool_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            await plugin.config_manager.update_config({"general": {"enabled": False}})
            await plugin.job_store.create_job(
                AsmrJob(
                    job_id="asmr_disabled_rr",
                    storyboard=_sample_storyboard("禁用工具重录"),
                    status="completed",
                )
            )
            tool_out = json.loads(
                await plugin.asmr_rerecord_segment(
                    event=None,  # type: ignore[arg-type]
                    job_id="asmr_disabled_rr",
                    segment_index=0,
                    text_spoken="再试一次",
                )
            )
            assert tool_out["ok"] is False
            assert "暂停" in tool_out["error"] or "总开关" in tool_out["error"]
        finally:
            await plugin.terminate()

        # N7: shutdown() wakes active SSE iterators immediately via None sentinel (zero 15s wait)
        await cfg_mgr.update_config({"general": {"enabled": True}})
        await store.create_job(
            AsmrJob(
                job_id="asmr_sse_shutdown",
                storyboard=_sample_storyboard("SSE停机唤醒"),
                status="synthesizing",
            )
        )
        sse_gen = router.iter_job_sse_chunks("asmr_sse_shutdown", heartbeat_sec=30.0)
        first_frame = await anext(sse_gen)
        assert b"event: progress" in first_frame

        async def _drain_rest() -> list[bytes]:
            out: list[bytes] = []
            async for chunk in sse_gen:
                out.append(chunk)
            return out

        drain_task = asyncio.create_task(_drain_rest())
        await asyncio.sleep(0.05)
        t_sd = time.monotonic()
        await runner.shutdown()
        await asyncio.wait_for(drain_task, timeout=2.0)
        assert time.monotonic() - t_sd < 2.0

        # N2: _decode_synthesized_audio unlinks temp_wav even if decode_audio_bytes_to_wav fails
        temp_dec = workspace / "fail_decode_tmp.wav"
        temp_dec.write_bytes(b"partial")
        pipe_n2 = AsmrRenderPipeline(workspace, store)
        with pytest.raises(RuntimeError):
            await pipe_n2._decode_synthesized_audio(
                SynthesizedAudio(
                    sample_rate=48000,
                    audio_bytes=b"not-valid-audio-stream",
                    audio_format="mp3",
                ),
                target_sr=48000,
                ffmpeg_path="",
                temp_wav=temp_dec,
                cancel_event=None,
            )
        assert not temp_dec.exists()

    asyncio.run(_run_async())


def test_r3_blind_review_b2_b3_and_n1_to_n6_regressions(tmp_path: Path) -> None:
    from asmr_companion.astrbot_host.config_manager import apply_plugin_config_to_storyboard
    from asmr_companion.core.binaural_dsp import load_sofa_hrtf
    from asmr_companion.core.config_catalog import build_config_catalog
    from asmr_companion.core.models import RenderProgress

    # N1: Default SSOT search catalog is cached in memory (zero repeat disk reads)
    cat_a = build_config_catalog()
    cat_b = build_config_catalog()
    assert cat_a is cat_b and len(cat_a) == 112

    # N2: Pure-core UNC defense-in-depth in load_sofa_hrtf & render_cover_image_sync
    sofa_events: list[tuple[str, dict[str, Any]]] = []
    assert (
        load_sofa_hrtf(
            r"\/evil\share\remote.sofa",
            48000,
            on_event=lambda name, data: sofa_events.append((name, data)),
        )
        is None
    )
    assert any(ev[1].get("reason") == "unc_path_rejected" for ev in sofa_events)

    cover_fallback = tmp_path / "cover_unc_fallback.png"
    out_cov, _ = render_cover_image_sync(
        cover_fallback,
        width=320,
        height=180,
        visual_theme="fireplace_glow",
        source_cover_path=r"\/evil\share\remote.png",
    )
    assert Path(out_cov).is_file()

    # N3: Bilingual ASS places both PrimaryLine and SecondaryLine on Layer 0 (libass collision avoidance)
    ass_same_layer = generate_ass_subtitles(
        [SegmentTiming(0, 0, 48000, 0.0, 2.0, "主台词", "较长的双行中文翻译文案测试", "whisper", 0.0, 0.0, 0.25)],
        style=SubtitleStyleConfig(mode="bilingual_jp_zh"),
    )
    d_lines = [ln for ln in ass_same_layer.splitlines() if ln.startswith("Dialogue:")]
    assert len(d_lines) == 2
    assert all(ln.startswith("Dialogue: 0,") for ln in d_lines)

    # B2: Studio payload omitting unmodified schema defaults preserves preset recipes
    default_cfg = AsmrConfigManager(persist_path=tmp_path / "cfg_def.json").get_config()
    sb_rf = apply_plugin_config_to_storyboard(
        {
            "title": "雨夜测试",
            "preset_id": "rainy_fireplace",
            "segments": [{"index": 0, "text_spoken": "雨の音。"}],
        },
        default_cfg,
    )
    assert sb_rf.video.visual_theme == "fireplace_glow"
    assert sb_rf.video.target_lufs == pytest.approx(-18.0)
    assert sb_rf.binaural.pan_width_scale == pytest.approx(0.88)
    assert sb_rf.soundscape.fireplace == pytest.approx(0.52)

    sb_hb = apply_plugin_config_to_storyboard(
        {
            "title": "心跳测试",
            "preset_id": "heartbeat_hug",
            "segments": [{"index": 0, "text_spoken": "おやすみ。"}],
        },
        default_cfg,
    )
    assert sb_hb.video.visual_theme == "aurora_mist"
    assert sb_hb.video.target_lufs == pytest.approx(-18.5)
    assert sb_hb.binaural.proximity_warmth_db == pytest.approx(4.2)
    assert sb_hb.binaural.deesser_strength == pytest.approx(0.68)

    async def _run_async() -> None:
        workspace = tmp_path / "ws_r3"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_r3.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()
        ctx = _StubContext()
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config)
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=adapter,
            cep_bridge=cep,
        )

        # B3: Dashboard-only mode (_standalone_base_url == "") emits signed_media_urls == {}
        assert router._standalone_base_url == ""
        job_dir = workspace / "jobs" / "asmr_dash_only"
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "out.mp4").write_bytes(b"mp4")
        (job_dir / "manifest.json").write_text("{}", encoding="utf-8")
        (job_dir / "role_cover.png").write_bytes(b"png")
        outside_file = tmp_path / "outside_keep.txt"
        outside_file.write_text("do not delete", encoding="utf-8")

        await store.create_job(
            AsmrJob(
                job_id="asmr_dash_only",
                storyboard=_sample_storyboard("Dashboard仅模式"),
                status="completed",
                owner_id="u1",
                outputs={"mp4": str(job_dir / "out.mp4"), "md": str(outside_file)},
            )
        )
        await store.create_job(
            AsmrJob(
                job_id="asmr_completed_2",
                storyboard=_sample_storyboard("已完成2"),
                status="completed",
                owner_id="u2",
            )
        )
        await store.create_job(
            AsmrJob(
                job_id="asmr_cancelled_1",
                storyboard=_sample_storyboard("已取消1"),
                status="cancelled",
                owner_id="u1",
            )
        )

        res_detail = await router.handle_get_job(
            "asmr_dash_only", api_prefix=f"/api/plug{PAGE_API_PREFIX}"
        )
        assert res_detail.status == 200
        job_doc = res_detail.body["data"]["job"]
        assert job_doc["signed_media_urls"] == {}
        assert job_doc["media_urls"]["mp4"].startswith(f"/api/plug{PAGE_API_PREFIX}/")

        # N6: GET /api/jobs returns exact filtered total when status / owner_id filters are active
        res_comp = await router.handle_list_jobs({"status": "completed"})
        assert res_comp.body["data"]["total"] == 2
        res_canc = await router.handle_list_jobs({"status": "cancelled"})
        assert res_canc.body["data"]["total"] == 1
        res_u1_comp = await router.handle_list_jobs({"status": "completed", "owner_id": "u1"})
        assert res_u1_comp.body["data"]["total"] == 1

        # N5: _update_progress_sync must NOT overwrite a cancelled job back to rendering
        await store.update_job_progress(
            "asmr_cancelled_1",
            RenderProgress(job_id="asmr_cancelled_1", stage="rendering", progress_percent=80.0),
            status="rendering",
        )
        still_canc = await store.get_job("asmr_cancelled_1")
        assert still_canc is not None and still_canc.status == "cancelled"

        # N5: delete_job(remove_files=True) removes full jobs/<id>/ dir (manifest/cover/empty dir)
        # while NEVER unlinking out-of-workspace files!
        await runner.delete_job("asmr_dash_only", remove_files=True)
        assert not job_dir.exists()
        assert outside_file.is_file()

        # N4: LLM tools handle None / non-numeric arguments gracefully (TypeError/ValueError -> JSON error)
        plugin = AsmrCompanionPlugin(
            context=_StubContext(),
            data_dir=tmp_path / "n4_tool_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            res_create_null = json.loads(
                await plugin.asmr_create_video(
                    event=None,  # type: ignore[arg-type]
                    title="空时长测试",
                    segments_json='[{"text_spoken":"おやすみ。"}]',
                    target_duration_min=None,  # type: ignore[arg-type]
                )
            )
            assert res_create_null["ok"] is False

            res_rr_null = json.loads(
                await plugin.asmr_rerecord_segment(
                    event=None,  # type: ignore[arg-type]
                    job_id="asmr_any",
                    segment_index=None,  # type: ignore[arg-type]
                )
            )
            assert res_rr_null["ok"] is False
        finally:
            await plugin.terminate()
            await runner.shutdown()

    asyncio.run(_run_async())


def test_r4_blind_review_b1_b2_and_n1_to_n6_regressions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    from asmr_companion.astrbot_host.job_runner import JobConflictError
    from asmr_companion.core.models import RenderProgress
    from asmr_companion.core.subtitles import escape_ass_text
    from asmr_companion.core.video_renderer import find_ffprobe_binary

    # N2: escape_ass_text neutralizes ASS override blocks & injected \N/\n/\h while keeping real newlines
    escaped = escape_ass_text("{\\an8\\fs99}你好\\N注入\\n测试\\h\n第二行")
    assert "{" not in escaped and "}" not in escaped
    assert r"\an8" not in escaped and r"\fs99" not in escaped
    assert r"\n" not in escaped and r"\h" not in escaped
    assert escaped.endswith(r"\N第二行")
    assert escaped.count(r"\N") == 1

    # N3: find_ffprobe_binary rejects UNC & mixed-slash UNC paths directly
    for bad_ff in (r"\\evil\share\ffmpeg.exe", r"\/evil\share\ffmpeg.exe", r"/\evil\share\ffmpeg.exe"):
        with pytest.raises(ValueError):
            find_ffprobe_binary(bad_ff)

    # N4 (part 1): Preset fade_in_ms / fade_out_ms / seed preserved in config composition
    default_cfg = AsmrConfigManager(persist_path=tmp_path / "cfg_r4_def.json").get_config()
    _, s_sw, sub_sw, _ = build_configs_from_plugin_and_preset(default_cfg, preset_id="sleep_whisper")
    assert s_sw.seed == 101
    assert sub_sw.fade_in_ms == 240 and sub_sw.fade_out_ms == 300
    _, s_rf, sub_rf, _ = build_configs_from_plugin_and_preset(default_cfg, preset_id="rainy_fireplace")
    assert s_rf.seed == 202
    assert sub_rf.fade_in_ms == 220 and sub_rf.fade_out_ms == 260

    async def _run_async() -> None:
        import asmr_companion.core.pipeline as pipeline_mod

        workspace = tmp_path / "ws_r4"
        tts_dir = tmp_path / "tts_r4"
        tts_dir.mkdir(parents=True, exist_ok=True)
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        # B1: Failing segment immediately cancels & drains sibling TTS workers (zero escaped tasks / post-fail writes)
        sibling_started = 0
        sibling_cancelled = 0
        sibling_finished = 0

        async def _flaky_parallel_tts(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            nonlocal sibling_started, sibling_cancelled, sibling_finished
            _ = attempt
            if seg.index == 0:
                await asyncio.sleep(0.05)
                raise RuntimeError("primary_segment_quota_error")
            sibling_started += 1
            try:
                await asyncio.sleep(10.0)
                sibling_finished += 1
                return SynthesizedAudio(sample_rate=48000, samples=np.zeros(4800, dtype=np.float32))
            except asyncio.CancelledError:
                sibling_cancelled += 1
                raise

        pipe_b1 = AsmrRenderPipeline(
            workspace,
            store,
            PipelineOptions(
                tts_concurrency=4,
                tts_retry_attempts=1,
                enable_segment_checkpoint=False,
            ),
        )
        sb_b1 = AsmrStoryboard(
            title="兄弟任务取消测试",
            preset_id="sleep_whisper",
            segments=[
                AsmrSegment(index=i, text_spoken=f"句{i}", pause_after_sec=0.2)
                for i in range(4)
            ],
            video=VideoRenderConfig(output_format="audio_only", bokeh_density=0),
        )
        t0 = time.monotonic()
        with pytest.raises(RuntimeError, match="primary_segment_quota_error"):
            await pipe_b1.run(sb_b1, _flaky_parallel_tts, job_id="asmr_b1_fail")
        assert time.monotonic() - t0 < 2.0
        assert sibling_started >= 1
        assert sibling_cancelled == sibling_started
        assert sibling_finished == 0

        # Terminal failed job progress_json MUST NOT be overwritten by late progress updates
        failed_job = await store.get_job("asmr_b1_fail")
        assert failed_job is not None and failed_job.status == "failed"
        orig_progress = failed_job.progress.to_dict() if failed_job.progress else {}
        await store.update_job_progress(
            "asmr_b1_fail",
            RenderProgress(job_id="asmr_b1_fail", stage="synthesizing", progress_percent=99.0, message="late"),
        )
        after_late = await store.get_job("asmr_b1_fail")
        assert after_late is not None and after_late.status == "failed"
        assert (after_late.progress.to_dict() if after_late.progress else {}) == orig_progress

        # N4 (part 2): Re-queueing a previously failed job clears stale SQLite error column
        await store.update_job_progress(
            "asmr_b1_fail",
            RenderProgress(job_id="asmr_b1_fail", stage="queued", progress_percent=0.0, message="requeued"),
            status="queued",
        )
        requeued = await store.get_job("asmr_b1_fail")
        assert requeued is not None and requeued.status == "queued" and requeued.error == ""

        # N1: Failed re-record NEVER corrupts previously completed output artifacts (atomic staging)
        pipe_n1 = AsmrRenderPipeline(
            workspace,
            store,
            PipelineOptions(enable_segment_checkpoint=False, temp_cleanup_on_finish=True),
        )

        async def _fast_tts(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            _ = seg, attempt
            t = np.arange(12000, dtype=np.float32) / 48000.0
            return SynthesizedAudio(
                sample_rate=48000,
                samples=(0.2 * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32),
            )

        sb_n1 = _sample_storyboard("原子覆写保护测试", output_format="audio_only")
        done_n1 = await pipe_n1.run(sb_n1, _fast_tts, job_id="asmr_n1_atomic")
        assert done_n1.status == "completed"
        job_dir_n1 = workspace / "jobs" / "asmr_n1_atomic"
        orig_hashes = {
            k: hashlib.sha256(Path(p).read_bytes()).hexdigest()
            for k, p in done_n1.outputs.items()
            if Path(p).is_file()
        }
        assert "m4a" in orig_hashes and "wav" in orig_hashes and "cover" in orig_hashes

        async def _fail_encode(*args: Any, **kwargs: Any) -> Any:
            _ = args, kwargs
            raise RuntimeError("simulated mid-encode failure")

        with monkeypatch.context() as mp:
            mp.setattr(pipeline_mod, "encode_standalone_audio", _fail_encode)
            with pytest.raises(RuntimeError, match="simulated mid-encode failure"):
                await pipe_n1.run(sb_n1, _fast_tts, job_id="asmr_n1_atomic")

        # Every previously completed file is byte-for-byte untouched and zero staged dotfiles left!
        for k, expected_sha in orig_hashes.items():
            assert hashlib.sha256(Path(done_n1.outputs[k]).read_bytes()).hexdigest() == expected_sha
        assert not [p for p in job_dir_n1.iterdir() if p.name.startswith(".")]

        # B2: Concurrent rerecord_segment & concurrent rerecord-vs-delete reject overlaps with JobConflictError (409)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_b2_r4.json")
        await cfg_mgr.update_config({"video_delivery": {"auto_deliver_chat": False}})
        slow_tts = _CountingTtsProvider("SlowB2", tts_dir, delay_sec=0.25)
        ctx = _StubContext(slow_tts)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp_r4")
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, context=ctx)
        await store.create_job(
            AsmrJob(
                job_id="asmr_b2_race",
                storyboard=_sample_storyboard("并发重录防重入"),
                status="completed",
            )
        )
        try:
            r1, r2 = await asyncio.gather(
                runner.rerecord_segment("asmr_b2_race", 0, text_spoken="新台词1"),
                runner.rerecord_segment("asmr_b2_race", 0, text_spoken="新台词2"),
                return_exceptions=True,
            )
            successes = [r for r in (r1, r2) if isinstance(r, AsmrJob)]
            conflicts = [r for r in (r1, r2) if isinstance(r, JobConflictError)]
            assert len(successes) == 1
            assert len(conflicts) == 1
            assert len(runner._tasks) == 1

            # Concurrent delete while active must also raise JobConflictError
            with pytest.raises(JobConflictError):
                await runner.delete_job("asmr_b2_race", remove_files=True)
        finally:
            await runner.shutdown()
            assert len(runner._tasks) == 0
            assert len(runner._reserved_job_ids) == 0

        # N4 (part 3): Runtime cep.enable_cep_integration toggle detaches & re-attaches CEP bridge live
        from tests.test_host_cep_and_api import FakeAstrBotContext, FakeCepHostApi

        host_api = FakeCepHostApi()
        cep_ctx = FakeAstrBotContext(companion_api=host_api)
        plugin = AsmrCompanionPlugin(
            context=cep_ctx,
            data_dir=tmp_path / "cep_toggle_data",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            assert plugin.cep_bridge.is_connected is True
            await plugin.config_manager.update_config({"cep": {"enable_cep_integration": False}})
            assert plugin.cep_bridge.is_connected is False
            await plugin.config_manager.update_config({"cep": {"enable_cep_integration": True}})
            assert plugin.cep_bridge.is_connected is True
        finally:
            await plugin.terminate()

    asyncio.run(_run_async())
