"""Focused tests for zero-over-defense chat delivery, natural pacing, segment caps, and calm still-art rendering."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import asmr_companion.astrbot_host.job_runner as job_runner_mod
from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import (
    AsmrConfigManager,
    build_configs_from_plugin_and_preset,
)
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import AsmrWebRouter, AsmrWebServer
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    BUILTIN_PRESETS,
    AsmrJob,
    AsmrSegment,
    AsmrStoryboard,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import write_pcm16_wav_sync
from asmr_companion.core.sound_assets import DEFAULT_MAX_IMPORT_BYTES
from asmr_companion.core.video_renderer import (
    _build_video_filtergraph,
    _compute_ken_burns_upscale_dims,
    _encoder_video_args,
    detect_best_h264_encoder,
    find_ffmpeg_binary,
    render_cover_image_sync,
    render_video_mp4,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_completed_job(
    job_id: str,
    mp4_path: Path,
    md_path: Path | None = None,
    session_umo: str = "aiocqhttp:FriendMessage:888",
) -> AsmrJob:
    sb = AsmrStoryboard(
        title="冬夜雨夜暖炉",
        segments=[
            AsmrSegment(index=0, text_spoken="晚安，听着雨声慢慢闭上眼睛吧。", pause_after_sec=1.5),
            AsmrSegment(index=1, text_spoken="我就在你耳边，一直陪着你。", pause_after_sec=1.8),
        ],
    )
    outputs = {"mp4": str(mp4_path)}
    if md_path is not None:
        outputs["md"] = str(md_path)
    return AsmrJob(
        job_id=job_id,
        storyboard=sb,
        status="completed",
        owner_id="user_888",
        session_umo=session_umo,
        outputs=outputs,
    )


# ------------------------------------------------------------------ Task 1: Delivery
def test_delivery_unlimited_155mb_video_fallback_modes_and_manual_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """max_chat_file_mb=0 never pre-blocks 155 MB MP4; falls back Video -> File -> Gallery only on real error; >0 honors cap."""

    async def _run() -> None:
        workspace = tmp_path / "ws"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        assert cfg_mgr.get_value("video_delivery.max_chat_file_mb") == 0
        assert cfg_mgr.get_value("ai_soundscape.max_asset_upload_mb") == 100
        assert DEFAULT_MAX_IMPORT_BYTES == 100 * 1024 * 1024

        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        mp4_path = tmp_path / "output.mp4"
        mp4_path.write_bytes(b"ftypmp42" + b"\x00" * 64)
        md_path = tmp_path / "script.md"
        md_path.write_text("# 双语剧本\n", encoding="utf-8")

        job = _make_completed_job("asmr_155mb_test", mp4_path, md_path)
        await store.create_job(job)
        await store.complete_job(job.job_id, job.outputs, {"duration_sec": 900.0})

        fake_155mb = 155 * 1024 * 1024

        def _fake_stat(p: str) -> tuple[bool, int]:
            if Path(p) == mp4_path:
                return True, fake_155mb
            if Path(p) == md_path:
                return True, 128
            return False, 0

        monkeypatch.setattr(job_runner_mod, "_stat_file_sync", _fake_stat)

        sent_events: list[tuple[str, dict[str, Any]]] = []
        behavior = {"fail_video": False, "fail_file": False}

        def _unpack_chain(chain: Any) -> tuple[str, dict[str, Any]]:
            if isinstance(chain, dict):
                return str(chain.get("type") or ""), dict(chain)
            comps = getattr(chain, "chain", None)
            if isinstance(comps, list) and comps:
                comp = comps[0]
                cname = type(comp).__name__.lower()
                return cname, {
                    "type": cname,
                    "name": str(getattr(comp, "name", "") or ""),
                    "text": str(getattr(comp, "text", "") or ""),
                    "path": str(getattr(comp, "file", "") or ""),
                }
            return type(chain).__name__.lower(), {"type": type(chain).__name__.lower()}

        async def _sender(umo: str, chain: Any) -> bool:
            kind, payload = _unpack_chain(chain)
            sent_events.append((kind, payload))
            if kind == "video" and behavior["fail_video"]:
                raise RuntimeError("Highway video timeout 504")
            if kind == "file" and behavior["fail_file"]:
                raise RuntimeError("C2C file quota exceeded")
            return True

        tts_adapter = MultiTtsAdapter(None, cfg_mgr.get_config)
        runner = AsmrJobRunner(
            workspace, store, tts_adapter, cfg_mgr, message_sender=_sender
        )

        # Case 1: max_chat_file_mb=0 delivers 155 MB directly via Video + .md without pre-blocking
        sent_events.clear()
        rec1 = await runner.deliver_job(job.job_id, media_kind="mp4", send_script_md=True)
        assert rec1["delivered"] is True
        assert rec1["fallback_gallery_only"] is False
        assert rec1["file_size_bytes"] == fake_155mb
        assert [k for k, _ in sent_events] == ["video", "file"]
        assert sent_events[1][1]["name"].endswith(".md")

        # Case 2: video_then_file -> Video raises real exception -> seamlessly falls back to File
        sent_events.clear()
        behavior["fail_video"] = True
        behavior["fail_file"] = False
        rec2 = await runner.deliver_job(job.job_id, media_kind="mp4", include_script_md=False)
        assert rec2["delivered"] is True
        assert rec2["fallback_gallery_only"] is False
        assert [k for k, _ in sent_events] == ["video", "file"]
        assert sent_events[1][1]["name"].endswith(".mp4")

        # Case 3: BOTH Video and File raise -> friendly Gallery fallback notice explains real platform error
        sent_events.clear()
        behavior["fail_video"] = True
        behavior["fail_file"] = True
        rec3 = await runner.deliver_job(job.job_id, media_kind="mp4")
        assert rec3["delivered"] is False
        assert rec3["fallback_gallery_only"] is True
        assert "C2C file quota exceeded" in rec3.get("error", "")
        assert [k for k, _ in sent_events] == ["video", "file", "plain"]
        assert "C2C file quota exceeded" in sent_events[-1][1]["text"]

        # Case 4: file_only sends File directly without trying Video and without 100 MB block
        sent_events.clear()
        behavior["fail_video"] = True
        behavior["fail_file"] = False
        rec4 = await runner.deliver_job(job.job_id, media_kind="mp4", delivery_mode="file_only")
        assert rec4["delivered"] is True
        assert [k for k, _ in sent_events] == ["file"]

        # Case 5: video_only tries Video only -> Gallery fallback on real failure (does not send File)
        sent_events.clear()
        behavior["fail_video"] = True
        behavior["fail_file"] = False
        rec5 = await runner.deliver_job(job.job_id, media_kind="mp4", delivery_mode="video_only")
        assert rec5["delivered"] is False
        assert rec5["fallback_gallery_only"] is True
        assert [k for k, _ in sent_events] == ["video", "plain"]
        assert "Highway video timeout 504" in sent_events[-1][1]["text"]

        # Case 6: max_chat_file_mb > 0 still honors explicit manual user override
        sent_events.clear()
        behavior["fail_video"] = False
        behavior["fail_file"] = False
        await cfg_mgr.update_config({"video_delivery": {"max_chat_file_mb": 100}})
        rec6 = await runner.deliver_job(job.job_id, media_kind="mp4")
        assert rec6["delivered"] is False
        assert rec6["fallback_gallery_only"] is True
        assert [k for k, _ in sent_events] == ["plain"]
        assert "100 MB" in sent_events[0][1]["text"]

        await runner.shutdown()

    asyncio.run(_run())


def test_web_server_client_max_size_supports_500mb_asset_uploads(tmp_path: Path) -> None:
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
    cfg_mgr.update_config_sync({"ai_soundscape": {"max_asset_upload_mb": 500}})
    assert cfg_mgr.get_value("ai_soundscape.max_asset_upload_mb") == 500

    store = AsmrJobStore(tmp_path / "jobs.sqlite3")
    tts_adapter = MultiTtsAdapter(None, cfg_mgr.get_config)
    runner = AsmrJobRunner(tmp_path / "ws", store, tts_adapter, cfg_mgr)
    cep_bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr)
    router = AsmrWebRouter(
        plugin_root=REPO_ROOT,
        workspace_dir=tmp_path / "ws",
        config_manager=cfg_mgr,
        job_store=store,
        job_runner=runner,
        tts_adapter=tts_adapter,
        cep_bridge=cep_bridge,
    )
    server = AsmrWebServer(router)
    app = server._build_app()
    assert app._client_max_size == 512 * 1024 * 1024


# ------------------------------------------------------------------ Task 2: Zero-Over-Defense Pacing & Uncapped Segments/Duration
def test_pause_validation_and_median_dead_air_guard() -> None:
    # 1. Negative or non-finite pause_after_sec rejected; large deliberate interludes (>= 0) allowed!
    with pytest.raises(ValueError, match=">= 0.0"):
        AsmrSegment(index=0, text_spoken="负停顿非法。", pause_after_sec=-0.5)
    with pytest.raises(ValueError, match=">= 0.0"):
        AsmrSegment(index=0, text_spoken="无穷停顿非法。", pause_after_sec=float("inf"))

    # Deliberate 20s and 30s pure-rain / ear-brushing chapter interludes are NEVER blocked per-segment
    seg_interlude = AsmrSegment(index=0, text_spoken="先安静听一会儿雨声吧……", pause_after_sec=25.0)
    assert seg_interlude.pause_after_sec == 25.0

    # 2. Two 20.0s pure-rain interludes inside a natural-paced script PASS (median = 1.5s <= 4.5s)!
    pauses_with_interludes = [1.2, 1.5, 20.0, 1.4, 1.6, 20.0, 1.5, 1.8, 2.2]
    sb_interludes = AsmrStoryboard(
        title="含两段纯雨声过场的自然ASMR",
        segments=[
            AsmrSegment(index=i, text_spoken=f"自然节奏第 {i + 1} 句。", pause_after_sec=p)
            for i, p in enumerate(pauses_with_interludes)
        ],
    )
    assert len(sb_interludes.segments) == 9

    # 3. Systemic 12–20s dead-air padding (>= 6 segments, median > 4.5s) is CAUGHT 100%!
    padded_pauses = [12.0, 15.0, 18.0, 16.0, 20.0, 18.0, 19.0]
    padded_segments = [
        AsmrSegment(index=i, text_spoken=f"第 {i + 1} 句拉长停顿测试。", pause_after_sec=p)
        for i, p in enumerate(padded_pauses)
    ]
    with pytest.raises(ValueError) as sb_exc:
        AsmrStoryboard(title="系统性拉长停顿测试", segments=padded_segments)
    err_msg = str(sb_exc.value)
    assert "Median inter-sentence pause_after_sec" in err_msg
    assert "> 4.5s" in err_msg
    assert "allow_long_pauses=true" in err_msg

    # 4. Same sparse meditation-style script PASSES when allow_long_pauses=True (and round-trips to_dict/from_dict!)
    sb_meditation = AsmrStoryboard(
        title="稀疏冥想长留白测试",
        segments=padded_segments,
        allow_long_pauses=True,
    )
    assert sb_meditation.allow_long_pauses is True
    roundtrip = AsmrStoryboard.from_dict(sb_meditation.to_dict())
    assert roundtrip.allow_long_pauses is True
    assert len(roundtrip.segments) == len(padded_segments)

    # 5. Short scripts (< 6 segments) with deliberate long pauses pass without false positives
    short_foley_sb = AsmrStoryboard(
        title="短拟音测试",
        segments=[
            AsmrSegment(index=i, text_spoken=f"短句 {i + 1}。", pause_after_sec=15.0)
            for i in range(4)
        ],
    )
    assert len(short_foley_sb.segments) == 4


def test_uncapped_500_segments_120min_duration_and_quick_job_no_clamp(
    tmp_path: Path,
) -> None:
    # 500 segments & 120-minute deep-sleep target_duration_min both PASS with zero artificial ceiling!
    segs_500 = [
        AsmrSegment(index=i, text_spoken=f"句 {i + 1}。", pause_after_sec=1.5)
        for i in range(500)
    ]
    sb500 = AsmrStoryboard(
        title="120分钟超长深度哄睡",
        target_duration_min=120.0,
        segments=segs_500,
    )
    assert len(sb500.segments) == 500
    assert sb500.target_duration_min == 120.0

    # Empty segments and non-positive duration are still cleanly rejected
    with pytest.raises(ValueError, match="at least 1 segment"):
        AsmrStoryboard(title="空分镜", segments=[])
    with pytest.raises(ValueError, match="> 0"):
        AsmrStoryboard(
            title="零时长",
            target_duration_min=0.0,
            segments=[AsmrSegment(index=0, text_spoken="一句。", pause_after_sec=1.0)],
        )

    # submit_quick_job honors default_segment_count > 12 (e.g. 150) and duration > 60 (e.g. 120) with ZERO clamp!
    async def _run() -> None:
        workspace = tmp_path / "ws_quick"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_quick.json")
        await cfg_mgr.update_config(
            {"general": {"default_segment_count": 150, "default_duration_min": 120}}
        )
        assert cfg_mgr.get_value("general.default_segment_count") == 150
        assert cfg_mgr.get_value("general.default_duration_min") == 120
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        seen_user_prompts: list[str] = []

        async def _fake_scripter(sys_p: str, user_p: str) -> str:
            seen_user_prompts.append(user_p)
            return json.dumps(
                [
                    {"text_spoken": f"温柔第 {i + 1} 句。", "pause_after_sec": 1.2}
                    for i in range(150)
                ],
                ensure_ascii=False,
            )

        tts_adapter = MultiTtsAdapter(None, cfg_mgr.get_config)
        runner = AsmrJobRunner(
            workspace, store, tts_adapter, cfg_mgr, llm_scripter=_fake_scripter
        )

        # Stub background runner launch so we only inspect the drafted storyboard
        async def _noop_run(*args: Any, **kwargs: Any) -> None:
            return None

        runner._run_job = _noop_run  # type: ignore[method-assign]
        job = await runner.submit_quick_job(prompt="深夜雨声长篇哄睡", auto_deliver=False)
        assert seen_user_prompts and "150 段" in seen_user_prompts[0]
        assert len(job.storyboard.segments) == 150
        assert job.storyboard.target_duration_min == 120.0
        await runner.shutdown()

    asyncio.run(_run())


def test_tool_docstrings_inline_director_pacing_and_sound_rules() -> None:
    main_src = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    assert "0.8–1.8s" in main_src
    assert "1.8–2.8s" in main_src
    assert "75–90" in main_src
    assert "text_subtitle_primary" in main_src and "35%" in main_src
    assert "cc0_piano_kawai_" in main_src
    assert "allow_long_pauses" in main_src
    assert "常规建议 0.8–2.8 秒" in main_src


# ------------------------------------------------------------------ Task 3 & 3B: Calm Visuals & Video Renderer
def test_calm_still_art_defaults_and_fast_path_filtergraph(tmp_path: Path) -> None:
    # 1. Calm defaults across VideoRenderConfig, BUILTIN_PRESETS, and ConfigManager
    v_default = VideoRenderConfig()
    assert v_default.ken_burns_enabled is False
    assert v_default.bokeh_density == 0
    assert v_default.audio_glow_bar_enabled is False

    for pid, preset in BUILTIN_PRESETS.items():
        assert preset.video.ken_burns_enabled is False, pid
        assert preset.video.bokeh_density == 0, pid
        assert preset.video.audio_glow_bar_enabled is False, pid

    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_calm.json")
    _, _, _, v_composed = build_configs_from_plugin_and_preset(
        cfg_mgr.get_config(), preset_id="rainy_fireplace"
    )
    assert v_composed.ken_burns_enabled is False
    assert v_composed.bokeh_density == 0
    assert v_composed.audio_glow_bar_enabled is False

    # 2. Static still-art fast-path filtergraph (all 3 motion toggles OFF)
    calm_graph = ";".join(
        _build_video_filtergraph(
            width=1920,
            height=1080,
            fps=24,
            total_frames=240,
            ken_burns_enabled=False,
            has_bokeh=False,
            audio_glow_bar_enabled=False,
            use_subtitles=True,
        )
    )
    assert "zoompan" not in calm_graph
    assert "showwaves" not in calm_graph
    assert "bokeh" not in calm_graph
    assert "format=rgba" not in calm_graph
    assert "ass=subtitles.ass,format=yuv420p[vout]" in calm_graph

    # 3. Ken-Burns opt-in uses 1.12x even-rounded upscale (NOT 2.0x 4K!)
    assert _compute_ken_burns_upscale_dims(1920, 1080) == (2150, 1210)
    assert _compute_ken_burns_upscale_dims(1280, 720) == (1434, 806)
    assert _compute_ken_burns_upscale_dims(854, 480) == (956, 538)
    for w, h in ((1920, 1080), (1280, 720), (854, 480)):
        kw, kh = _compute_ken_burns_upscale_dims(w, h)
        assert kw % 2 == 0 and kh % 2 == 0
        assert kw >= int(w * 1.10) and kh >= int(h * 1.10)

    kb_graph = ";".join(
        _build_video_filtergraph(
            width=1920,
            height=1080,
            fps=24,
            total_frames=240,
            ken_burns_enabled=True,
            has_bokeh=False,
            audio_glow_bar_enabled=False,
            use_subtitles=False,
        )
    )
    assert "scale=2150:1210:flags=lanczos,zoompan=" in kb_graph
    assert "3840:2160" not in kb_graph

    # 4. GOP = fps * 10 across all encoders & QSV tuned vs baseline flags
    for enc in ("libx264", "h264_nvenc", "h264_qsv", "h264_amf"):
        args_24 = _encoder_video_args(enc, crf=23, fps=24)
        g_idx = args_24.index("-g")
        assert args_24[g_idx + 1] == "240", enc

    qsv_tuned = _encoder_video_args("h264_qsv", crf=21, fps=24, qsv_tuned=True)
    assert "-preset" in qsv_tuned and qsv_tuned[qsv_tuned.index("-preset") + 1] == "slow"
    assert "-bf" in qsv_tuned and qsv_tuned[qsv_tuned.index("-bf") + 1] == "4"

    qsv_base = _encoder_video_args("h264_qsv", crf=21, fps=24, qsv_tuned=False)
    assert "-preset" not in qsv_base
    assert "-bf" not in qsv_base


def test_real_ffmpeg_qsv_probe_and_calm_still_art_render_smoke(tmp_path: Path) -> None:
    """Real FFmpeg smoke test: encoder probe + calm still-art fast-path MP4 render."""
    ffmpeg_bin = find_ffmpeg_binary()

    async def _run() -> None:
        enc_qsv = await detect_best_h264_encoder(ffmpeg_bin, preference="qsv")
        assert enc_qsv in ("h264_qsv", "libx264")

        # Synthesize 1.0s stereo audio + cover PNG and render calm still-art MP4
        sr = 48000
        t = np.arange(sr, dtype=np.float32) / float(sr)
        stereo = np.stack(
            [0.12 * np.sin(2.0 * np.pi * 220.0 * t), 0.12 * np.sin(2.0 * np.pi * 224.0 * t)],
            axis=1,
        ).astype(np.float32)
        wav_p = tmp_path / "master.wav"
        write_pcm16_wav_sync(wav_p, stereo, sr)

        cover_p = tmp_path / "cover.png"
        render_cover_image_sync(cover_p, 854, 480, visual_theme="fireplace_glow")

        out_mp4 = tmp_path / "calm_still.mp4"
        res = await render_video_mp4(
            wav_p,
            cover_p,
            out_mp4,
            duration_sec=1.0,
            video_config=VideoRenderConfig(
                resolution="480p",
                fps=24,
                crf=23,
                encoder_preference="auto",
                ffmpeg_path=ffmpeg_bin,
            ),
            burn_subtitles=False,
        )
        assert Path(res.output_path).is_file()
        assert res.file_size_bytes > 1000
        assert res.width == 854 and res.height == 480

    asyncio.run(_run())


def test_isolated_python_bare_import_check() -> None:
    """Verify `python -I` bare import succeeds cleanly with zero side effects."""
    code = (
        f"import sys; sys.path.insert(0, {str(REPO_ROOT)!r}); "
        "import asmr_companion.core.models as m; "
        "import asmr_companion.core.video_renderer as vr; "
        "import asmr_companion.core.config_catalog as cc; "
        "assert m.VideoRenderConfig().ken_burns_enabled is False; "
        "assert m.VideoRenderConfig().bokeh_density == 0; "
        "assert m.VideoRenderConfig().audio_glow_bar_enabled is False; "
        "assert cc.verify_schema_catalog_parity().ok"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"python -I import failed:\n{proc.stderr}"


def test_legacy_persisted_sqlite_job_hydrates_delivers_and_rerecords_cleanly(
    tmp_path: Path,
) -> None:
    """Pre-upgrade SQLite jobs with >4.5s median pauses hydrate without 500s while new submissions still validate."""
    import sqlite3

    async def _run() -> None:
        workspace = tmp_path / "ws"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_legacy.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        mp4_path = tmp_path / "legacy_155mb.mp4"
        mp4_path.write_bytes(b"ftypmp42" + b"\x00" * 64)

        # Simulate a pre-upgrade storyboard JSON row (38 segments, 18.0s pauses, no allow_long_pauses key)
        legacy_sb_dict: dict[str, Any] = {
            "title": "冬夜雨夜暖炉 · 历史旧任务",
            "subtitle": "雨夜壁炉",
            "preset_id": "rainy_fireplace",
            "language_pair": "ja-zh",
            "role_name": "星野",
            "target_duration_min": 15.0,
            "segments": [
                {
                    "index": i,
                    "text_spoken": f"历史分镜第 {i + 1} 句，慢慢闭上眼睛。",
                    "text_subtitle_primary": f"历史分镜第 {i + 1} 句",
                    "text_subtitle_secondary": f"Legacy line {i + 1}",
                    "pause_after_sec": 18.0,
                    "pan_start_deg": -20.0,
                    "pan_end_deg": 20.0,
                    "distance_m": 0.25,
                }
                for i in range(38)
            ],
        }

        # New submissions via default from_dict() / AsmrStoryboard MUST STILL reject 18s median dead air
        with pytest.raises(ValueError, match="Median inter-sentence pause_after_sec"):
            AsmrStoryboard.from_dict(legacy_sb_dict)

        # Insert raw pre-upgrade row directly into SQLite (as persisted before the pacing guard existed)
        conn = sqlite3.connect(str(workspace / "jobs.sqlite3"))
        try:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, status, title, preset_id, owner_id, session_umo,
                    storyboard_json, progress_json, outputs_json, metrics_json,
                    error, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "asmr_legacy_18s",
                    "completed",
                    legacy_sb_dict["title"],
                    "rainy_fireplace",
                    "user_legacy",
                    "onebot_qq:FriendMessage:100001",
                    json.dumps(legacy_sb_dict, ensure_ascii=False),
                    json.dumps({"job_id": "asmr_legacy_18s", "stage": "completed", "progress_percent": 100.0}),
                    json.dumps({"mp4": str(mp4_path)}, ensure_ascii=False),
                    json.dumps({"duration_sec": 1030.0}, ensure_ascii=False),
                    "",
                    1700000000.0,
                    1700000100.0,
                    1700000100.0,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 1. JobStore get_job & list_jobs hydrate cleanly without raising ValueError
        loaded = await store.get_job("asmr_legacy_18s")
        assert loaded is not None
        assert len(loaded.storyboard.segments) == 38
        assert loaded.storyboard.allow_long_pauses is False
        listed = await store.list_jobs()
        assert [j.job_id for j in listed] == ["asmr_legacy_18s"]

        # 2. WebRouter GET /api/jobs and GET /api/jobs/{id} return 200 (zero Gallery 500!),
        #    while POST /api/jobs with the same unflagged 18s payload STILL returns 422
        sent: list[str] = []

        async def _sender(umo: str, chain: Any) -> bool:
            sent.append(umo)
            return True

        tts_adapter = MultiTtsAdapter(None, cfg_mgr.get_config)
        runner = AsmrJobRunner(workspace, store, tts_adapter, cfg_mgr, message_sender=_sender)
        cep_bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr)
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts_adapter,
            cep_bridge=cep_bridge,
        )

        list_res = await router.handle_list_jobs({})
        assert list_res.status == 200
        assert len(list_res.body["data"]["jobs"]) == 1

        detail_res = await router.handle_get_job("asmr_legacy_18s")
        assert detail_res.status == 200
        assert detail_res.body["data"]["job"]["job_id"] == "asmr_legacy_18s"

        create_res = await router.handle_create_job({"storyboard": legacy_sb_dict})
        assert create_res.status == 422
        assert "Median inter-sentence pause_after_sec" in create_res.body["error"]["message"]

        # 3. deliver_job succeeds on the legacy job without hitting validation error
        rec = await runner.deliver_job("asmr_legacy_18s")
        assert rec["delivered"] is True
        assert sent == ["onebot_qq:FriendMessage:100001"]

        # 4. rerecord_segment succeeds on the legacy job and preserves allow_long_pauses on meditation jobs
        async def _noop_exec(*args: Any, **kwargs: Any) -> None:
            return None

        runner._execute_job = _noop_exec  # type: ignore[method-assign]
        rr_legacy = await runner.rerecord_segment(
            "asmr_legacy_18s", 0, text_spoken="重录第一句，更轻柔一点。", pause_after_sec=1.5
        )
        assert rr_legacy.storyboard.segments[0].text_spoken == "重录第一句，更轻柔一点。"
        assert rr_legacy.storyboard.segments[0].pause_after_sec == 1.5

        med_sb = AsmrStoryboard(
            title="冥想留白",
            segments=[
                AsmrSegment(index=i, text_spoken=f"深呼吸第 {i + 1} 句。", pause_after_sec=12.0)
                for i in range(6)
            ],
            allow_long_pauses=True,
        )
        med_job = await runner.submit_storyboard(med_sb, auto_deliver=False)
        await asyncio.sleep(0.05)
        rr_med = await runner.rerecord_segment(med_job.job_id, 0, text_spoken="再慢一点吸气。")
        assert rr_med.storyboard.allow_long_pauses is True

        await runner.shutdown()

    asyncio.run(_run())
