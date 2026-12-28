"""Unit tests for bilingual .ass/.md export, SHA-256 checkpointing, and real FFmpeg E2E."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np

from asmr_companion.core.binaural_dsp import SegmentTiming
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    AsmrSegment,
    AsmrStoryboard,
    BinauralConfig,
    RenderProgress,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import (
    AsmrRenderPipeline,
    PipelineOptions,
    SynthesizedAudio,
)
from asmr_companion.core.subtitles import (
    export_bilingual_markdown,
    format_ass_timestamp,
    generate_ass_subtitles,
    wrap_cjk_text,
)
from asmr_companion.core.video_renderer import (
    find_ffmpeg_binary,
    probe_media_info,
)


def _synth_mock_whisper(text: str, duration_sec: float = 0.85, sr: int = 48000) -> np.ndarray:
    """Deterministic gentle voice-like harmonic signal keyed by text."""
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    base_f = 190.0 + (sum(ord(c) for c in text) % 90)
    env = np.sin(math.pi * np.linspace(0.0, 1.0, n)) ** 0.5
    rng = np.random.default_rng(abs(hash(text)) % (2**32))
    sig = (
        0.18 * np.sin(2.0 * math.pi * base_f * t)
        + 0.11 * np.sin(2.0 * math.pi * (base_f * 2.0) * t)
        + 0.06 * np.sin(2.0 * math.pi * (base_f * 3.0) * t)
        + 0.025 * rng.standard_normal(n)
    ) * env
    return sig.astype(np.float32)


def test_ass_subtitle_formatting_cjk_wrap_and_markdown_export() -> None:
    assert format_ass_timestamp(0.0) == "0:00:00.00"
    assert format_ass_timestamp(65.432) == "0:01:05.43"

    # CJK wrap must never place closing punctuation as the first char of a new line
    wrapped = wrap_cjk_text("今晚的月色很温柔，窗外落着细细的小雨，闭上眼睛安心休息吧。", max_units=12)
    for line in wrapped.split("\n"):
        assert line and line[0] not in "。、，！？"

    timings = [
        SegmentTiming(
            index=0,
            start_sample=16800,
            end_sample=112800,
            start_sec=0.35,
            end_sec=2.35,
            text_primary="ねえ、今日も一日おつかれさま。",
            text_secondary="呐，今天一整天也辛苦啦。",
            emotion="whisper",
            pan_start_deg=-60.0,
            pan_end_deg=-20.0,
            distance_m=0.22,
        ),
        SegmentTiming(
            index=1,
            start_sample=141600,
            end_sample=237600,
            start_sec=2.95,
            end_sec=4.95,
            text_primary="ゆっくり目を閉じておやすみ。",
            text_secondary="慢慢闭上眼睛，晚安。",
            emotion="sleepy",
            pan_start_deg=15.0,
            pan_end_deg=60.0,
            distance_m=0.20,
        ),
    ]

    style = SubtitleStyleConfig(mode="bilingual_jp_zh", blur=1.8, fade_in_ms=220, fade_out_ms=260)
    ass = generate_ass_subtitles(timings, style, title="星光哄睡测试")
    assert "[Script Info]" in ass
    assert "[V4+ Styles]" in ass
    assert "Style: PrimaryLine," in ass
    assert "Style: SecondaryLine," in ass
    assert r"{\fad(220,260)\blur1.8}" in ass
    assert "0:00:00.35,0:00:02.35,PrimaryLine" in ass
    assert "0:00:00.35,0:00:02.35,SecondaryLine" in ass

    ass_off = generate_ass_subtitles(timings, SubtitleStyleConfig(mode="off"))
    assert "Dialogue:" not in ass_off

    sb = AsmrStoryboard(
        title="「星光耳语」双语测试",
        subtitle="耳畔哄睡",
        preset_id="sleep_whisper",
        role_name="测试角色",
        segments=[
            AsmrSegment(
                index=0,
                text_spoken=timings[0].text_primary,
                text_subtitle_secondary=timings[0].text_secondary,
                pan_start_deg=-60.0,
                pan_end_deg=-20.0,
            ),
            AsmrSegment(
                index=1,
                text_spoken=timings[1].text_primary,
                text_subtitle_secondary=timings[1].text_secondary,
                pan_start_deg=15.0,
                pan_end_deg=60.0,
            ),
        ],
    )
    md = export_bilingual_markdown(sb, timings, total_duration_sec=5.4)
    assert "# 「星光耳语」双语测试" in md
    assert "[00:00.3 – 00:02.4]" in md
    assert "左耳 60° → 左耳 20°" in md
    assert "> 呐，今天一整天也辛苦啦。" in md


def test_real_ffmpeg_e2e_checkpoint_resume_and_single_segment_rerecord(tmp_path: Path) -> None:
    """Real FFmpeg E2E smoke test (~4.5s video, 2-pass loudnorm, ffprobe, resume, rerecord)."""
    ffmpeg_bin = find_ffmpeg_binary()
    assert Path(ffmpeg_bin).is_file()

    async def _run() -> None:
        store = AsmrJobStore(tmp_path / "asmr_jobs.db")
        pipeline = AsmrRenderPipeline(
            workspace_dir=tmp_path / "workspace",
            job_store=store,
            options=PipelineOptions(
                default_tts_provider_id="mock_drama3",
                default_tts_voice="soft_v1",
                tts_concurrency=2,
                tts_retry_attempts=2,
                enable_segment_checkpoint=True,
                keep_intermediate_wav=True,
                temp_cleanup_on_finish=True,
            ),
        )

        storyboard = AsmrStoryboard(
            title="雨夜耳畔短片测试",
            subtitle="4秒实测流水线",
            preset_id="sleep_whisper",
            language_pair="ja-zh",
            target_duration_min=1.0,
            segments=[
                AsmrSegment(
                    index=0,
                    text_spoken="ねえ、今日も一日おつかれさま。",
                    text_subtitle_primary="ねえ、今日も一日おつかれさま。",
                    text_subtitle_secondary="呐，今天也辛苦啦。",
                    pause_after_sec=0.35,
                    pan_start_deg=-65.0,
                    pan_end_deg=-25.0,
                    distance_m=0.22,
                    emotion="whisper",
                ),
                AsmrSegment(
                    index=1,
                    text_spoken="ゆっくり深呼吸してね。",
                    text_subtitle_primary="ゆっくり深呼吸してね。",
                    text_subtitle_secondary="慢慢深呼吸一下哦。",
                    pause_after_sec=0.35,
                    pan_start_deg=-15.0,
                    pan_end_deg=35.0,
                    distance_m=0.24,
                    emotion="gentle",
                ),
                AsmrSegment(
                    index=2,
                    text_spoken="そのまま安心しておやすみ。",
                    text_subtitle_primary="そのまま安心しておやすみ。",
                    text_subtitle_secondary="就这样安心睡吧，晚安。",
                    pause_after_sec=0.20,
                    pan_start_deg=35.0,
                    pan_end_deg=65.0,
                    distance_m=0.20,
                    emotion="sleepy",
                ),
            ],
            binaural=BinauralConfig(enabled=True, sample_rate=48000, deesser_strength=0.55),
            soundscape=SoundscapeConfig(
                ambient_mix_percent=30.0,
                rain=0.45,
                raindrops=0.30,
                fireplace=0.20,
                wind=0.15,
                heartbeat=0.0,
                room_tone=0.18,
                ducking_depth_db=4.5,
            ),
            subtitle_style=SubtitleStyleConfig(
                mode="bilingual_jp_zh",
                burn_in=True,
                export_markdown=True,
            ),
            video=VideoRenderConfig(
                output_format="mp4",
                resolution="480p",
                fps=24,
                crf=24,
                audio_bitrate_kbps=192,
                target_lufs=-18.0,
                true_peak_dbtp=-1.5,
                encoder_preference="auto",
                visual_theme="starlight_bokeh",
                ken_burns_enabled=True,
                bokeh_density=28,
                audio_glow_bar_enabled=True,
                ffmpeg_path=ffmpeg_bin,
            ),
        )

        tts_calls: list[int] = []
        progress_events: list[RenderProgress] = []

        async def mock_tts(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            tts_calls.append(seg.index)
            samples = _synth_mock_whisper(seg.text_spoken, duration_sec=0.85, sr=48000)
            return SynthesizedAudio(
                sample_rate=48000,
                samples=samples,
                provider_id="mock_drama3",
                voice="soft_v1",
            )

        # 1. Initial full E2E run
        job = await pipeline.run(
            storyboard,
            mock_tts,
            owner_id="test_user",
            progress_callback=lambda p: progress_events.append(p),
        )
        assert job.status == "completed"
        assert len(tts_calls) == 3
        assert job.metrics["segments_synthesized"] == 3
        assert job.metrics["segments_reused"] == 0

        for key in ("mp4", "wav", "ass", "md", "cover", "thumbnail"):
            assert key in job.outputs, f"Missing output {key}"
            assert Path(job.outputs[key]).is_file()
            assert Path(job.outputs[key]).stat().st_size > 0

        # Verify progress stages hit 100%
        assert progress_events[-1].stage == "completed"
        assert progress_events[-1].progress_percent == 100.0
        stages_seen = {p.stage for p in progress_events}
        assert {"synthesizing", "mixing", "subtitling", "rendering", "completed"} <= stages_seen

        # Verify 2-pass EBU R128 loudnorm metrics
        assert job.metrics["measured_output_lufs"] is not None
        assert -21.0 <= job.metrics["measured_output_lufs"] <= -15.0
        assert job.metrics["measured_output_tp"] is not None
        assert job.metrics["measured_output_tp"] <= -0.5

        # Verify real ffprobe streams/codec/bitrate/duration
        probe = await probe_media_info(job.outputs["mp4"], ffmpeg_path=ffmpeg_bin)
        streams = probe.get("streams", [])
        v_streams = [s for s in streams if s.get("codec_type") == "video"]
        a_streams = [s for s in streams if s.get("codec_type") == "audio"]
        assert len(v_streams) == 1
        assert len(a_streams) == 1
        assert v_streams[0]["codec_name"] == "h264"
        assert int(v_streams[0]["width"]) == 854
        assert int(v_streams[0]["height"]) == 480
        assert a_streams[0]["codec_name"] == "aac"
        assert int(a_streams[0]["channels"]) == 2
        assert int(a_streams[0]["sample_rate"]) == 48000
        probed_dur = float(probe["format"]["duration"])
        assert 3.0 <= probed_dur <= 6.5

        # 2. Checkpoint resume: re-running same storyboard skips ALL TTS calls!
        tts_calls.clear()
        resumed = await pipeline.run(storyboard, mock_tts, job_id="resume_test_job")
        assert resumed.status == "completed"
        assert len(tts_calls) == 0
        assert resumed.metrics["segments_reused"] == 3
        assert resumed.metrics["segments_synthesized"] == 0

        # 3. Single-segment panning-only override: ZERO TTS re-synthesis!
        tts_calls.clear()
        panned = await pipeline.rerecord_segment(
            job.job_id,
            1,
            mock_tts,
            pan_start_deg=-80.0,
            pan_end_deg=80.0,
        )
        assert panned.status == "completed"
        assert len(tts_calls) == 0
        assert panned.metrics["segments_reused"] == 3

        # 4. Single-segment text edit / re-record: ONLY segment 1 synthesized!
        tts_calls.clear()
        rerecorded = await pipeline.rerecord_segment(
            job.job_id,
            1,
            mock_tts,
            text_spoken="今夜はもっと近くで囁くね。",
            text_subtitle_primary="今夜はもっと近くで囁くね。",
            text_subtitle_secondary="今晚我会在更近的地方轻声细语哦。",
        )
        assert rerecorded.status == "completed"
        assert tts_calls == [1]
        assert rerecorded.metrics["segments_reused"] == 2
        assert rerecorded.metrics["segments_synthesized"] == 1
        md_text = Path(rerecorded.outputs["md"]).read_text(encoding="utf-8")
        assert "今晚我会在更近的地方轻声细语哦。" in md_text

        # 5. Force new vocal take on identical text increments take_revision & calls TTS once
        tts_calls.clear()
        fresh_take = await pipeline.rerecord_segment(
            job.job_id,
            0,
            mock_tts,
            force_new_take=True,
        )
        assert fresh_take.status == "completed"
        assert tts_calls == [0]
        assert fresh_take.storyboard.segments[0].take_revision == 1
        assert fresh_take.metrics["segments_reused"] == 2
        assert fresh_take.metrics["segments_synthesized"] == 1

        # 6. SQLite WAL & JobStore CRUD verification
        stats = await store.get_stats()
        assert stats["journal_mode"].lower() == "wal"
        assert stats["cached_segments"] >= 5
        listed = await store.list_jobs(owner_id="test_user")
        assert any(item.job_id == job.job_id for item in listed)
        assert await store.delete_job("resume_test_job", remove_files=False) is True
        assert await store.get_job("resume_test_job") is None

    asyncio.run(_run())


def test_pipeline_clean_cancellation(tmp_path: Path) -> None:
    async def _run() -> None:
        store = AsmrJobStore(tmp_path / "cancel.db")
        pipeline = AsmrRenderPipeline(tmp_path / "ws", store)
        sb = AsmrStoryboard(
            title="取消测试",
            segments=[AsmrSegment(index=0, text_spoken="hello whisper")],
        )
        cancel_ev = asyncio.Event()
        cancel_ev.set()

        async def never_called(seg: AsmrSegment, attempt: int) -> SynthesizedAudio:
            raise AssertionError("Should not synthesize when pre-cancelled")

        cancelled = False
        try:
            await pipeline.run(sb, never_called, job_id="cancel_job", cancel_event=cancel_ev)
        except asyncio.CancelledError:
            cancelled = True

        assert cancelled
        saved = await store.get_job("cancel_job")
        assert saved is not None
        assert saved.status == "cancelled"

    asyncio.run(_run())
