"""Comprehensive tests for 陪伴ASMR v0.2.2 design-expectation fixes:
1. Foley-aware median pause validation (interval union deduction for after_pause / span_segments / before).
2. asmr_rerecord_segment V2 full acoustic parity, batch edits_json, and anti-spam auto_deliver=False default.
3. Concise LLM management tool asmr_manage_job (cancel / retry with checkpoint reuse / deliver).
4. Slim asmr_create_video docstring (< 1000 chars for KV-Cache protection) + truncated JSON salvage +
   segmented acts_json assembly + background multi-act delegated scripting with checkpointed resume.
5. §1.4 production redlines intact (max_chat_file_mb=0, calm static visuals, 52 BPM heartbeat, no AgentWakeupEvent).
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import math
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import main as plugin_main
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.core.models import (
    BUILTIN_PRESETS,
    AsmrSegment,
    AsmrStoryboard,
    FoleyCueSpec,
    VideoRenderConfig,
)


def _make_wav_bytes(duration_sec: float = 0.25, sr: int = 48000, freq: float = 240.0) -> bytes:
    n = max(16, int(round(duration_sec * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    sig = 0.22 * np.sin(2.0 * math.pi * freq * t)
    pcm = (np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class _CountingTtsProvider:
    def __init__(
        self,
        out_dir: Path,
        *,
        fail_on_call: int | None = None,
        fail_on_substring: str = "",
        delay_sec: float = 0.0,
    ) -> None:
        self.out_dir = out_dir
        self.fail_on_call = fail_on_call
        self.fail_on_substring = fail_on_substring
        self.delay_sec = delay_sec
        self.calls: list[str] = []
        self.id = "PolishVoice"
        self.provider_config = {"id": "PolishVoice", "type": "fishaudio_tts_api"}

    def meta(self) -> Any:
        return type("M", (), {"id": self.id, "type": "fishaudio_tts_api", "model": "drama-3"})()

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        call_num = len(self.calls)
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)
        if self.fail_on_substring and self.fail_on_substring in text:
            raise RuntimeError(f"injected_tts_failure_for_{self.fail_on_substring}")
        if self.fail_on_call is not None and call_num == self.fail_on_call:
            raise RuntimeError(f"injected_tts_failure_at_call_{call_num}")
        p = self.out_dir / f"take_{call_num}.wav"
        p.write_bytes(_make_wav_bytes(0.25, freq=220.0 + call_num * 15.0))
        return str(p)


class _StubScriptLlmProvider:
    """Deterministic stub chat LLM returning scripted acts or injected failures."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self.id = "ScriptLLM"
        self.provider_config = {"id": "ScriptLLM", "type": "openai"}
        self._responses = list(responses)
        self.prompts: list[tuple[str, str]] = []

    def meta(self) -> Any:
        return type("M", (), {"id": self.id, "type": "openai"})()

    async def text_chat(self, *, prompt: str, system_prompt: str = "") -> Any:
        self.prompts.append((system_prompt, prompt))
        if not self._responses:
            return type("Resp", (), {"completion_text": "[]"})()
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return type("Resp", (), {"completion_text": item})()


class _StubContext:
    def __init__(
        self,
        tts_provider: Any | None = None,
        llm_provider: Any | None = None,
    ) -> None:
        self._tts = tts_provider
        self._llm = llm_provider
        self.sent: list[tuple[str, str, Any]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        if self._tts is not None and getattr(self._tts, "id", "") == pid:
            return self._tts
        if self._llm is not None and getattr(self._llm, "id", "") == pid:
            return self._llm
        return None

    def get_all_tts_providers(self) -> list[Any]:
        return [self._tts] if self._tts is not None else []

    def get_all_providers(self) -> list[Any]:
        return [self._llm] if self._llm is not None else []

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._tts

    async def get_using_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._llm

    def get_platform_inst(self, pid: str) -> Any | None:
        _ = pid
        return object()

    async def send_message(self, umo: str, chain: Any) -> bool:
        if isinstance(chain, dict):
            kind = str(chain.get("type") or "")
        elif hasattr(chain, "chain") and chain.chain:
            kind = type(chain.chain[0]).__name__.lower()
        else:
            kind = type(chain).__name__.lower()
        self.sent.append((umo, kind, chain))
        return True


def _make_event(uid: str = "u_v022") -> Any:
    return type(
        "Evt",
        (),
        {
            "unified_msg_origin": f"onebot_qq:FriendMessage:{uid}",
            "get_sender_id": lambda self: uid,
        },
    )()


# ------------------------------------------------------------------ 1. Foley-aware pause validation
def test_foley_aware_median_pause_deduction_and_overlap_guard() -> None:
    # 1. Ear-cleaning script: 8 segments with 8.0s pauses, each filled by a 6.0s after_pause cue ->
    #    effective dead air is 2.0s (<= 4.5s) -> MUST PASS without allow_long_pauses!
    segs = [
        AsmrSegment(index=i, text_spoken=f"轻柔采耳第 {i + 1} 句。", pause_after_sec=8.0)
        for i in range(8)
    ]
    cues_explicit = [
        FoleyCueSpec(
            asset_id="cc0_ear_cleaning_feather",
            category="ear_cleaning",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=0.5,
            duration_sec=6.0,
        )
        for i in range(7)
    ]
    sb_pass = AsmrStoryboard(
        title="羽毛采耳过场验证",
        segments=segs,
        foley_cues=cues_explicit,
    )
    eff = sb_pass.effective_inter_sentence_pauses()
    assert all(pytest.approx(2.0) == p for p in eff)

    # 2. Anchored after_pause cue omitting duration_sec (repeat_pattern="once") uses bounded 4.0s cap:
    #    on 8.0s pause with offset=1.0 -> [1.0, 5.0] covered (4.0s) -> 4.0s dead air (<= 4.5s) -> PASSES!
    cues_no_dur = [
        FoleyCueSpec(
            asset_id="cc0_ear_cleaning_feather",
            category="ear_cleaning",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=1.0,
            duration_sec=None,
        )
        for i in range(7)
    ]
    sb_no_dur = AsmrStoryboard(
        title="无显式时长采耳触发音",
        segments=segs,
        foley_cues=cues_no_dur,
    )
    assert all(pytest.approx(4.0) == p for p in sb_no_dur.effective_inter_sentence_pauses())

    # 2b. Single-shot after_pause without duration_sec CANNOT bypass a 20s dead silence!
    segs_20 = [
        AsmrSegment(index=i, text_spoken=f"超长静默测试第 {i + 1} 句。", pause_after_sec=20.0)
        for i in range(7)
    ]
    with pytest.raises(ValueError):
        AsmrStoryboard(
            title="无时长单次音效不得穿透20秒死寂",
            segments=segs_20,
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_mouth_lip_pop",
                    anchor_segment_index=i,
                    anchor_phase="after_pause",
                    offset_sec=0.0,
                    duration_sec=None,
                    repeat_pattern="once",
                )
                for i in range(6)
            ],
        )

    # 3. Overlapping cues CANNOT be double-counted! Two cues both on [0, 4.0] during a 12.0s pause ->
    #    merged coverage is 4.0s (not 8.0s), leaving 8.0s dead air (> 4.5s) -> MUST FAIL!
    segs_12 = [
        AsmrSegment(index=i, text_spoken=f"重叠测试第 {i + 1} 句。", pause_after_sec=12.0)
        for i in range(7)
    ]
    overlapping_cues = [
        FoleyCueSpec(
            asset_id="cc0_fabric_blanket_soft",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=0.0,
            duration_sec=4.0,
        )
        for i in range(6)
    ] + [
        FoleyCueSpec(
            asset_id="cc0_fabric_blanket_soft",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=1.0,
            duration_sec=3.0,
        )
        for i in range(6)
    ]
    with pytest.raises(ValueError) as exc_info:
        AsmrStoryboard(
            title="重叠拟音不可重复抵扣",
            segments=segs_12,
            foley_cues=overlapping_cues,
        )
    msg = str(exc_info.value)
    assert "Median inter-sentence pause_after_sec" in msg
    assert "8.00s" in msg
    assert "allow_long_pauses=true" in msg

    # 4. Sequential non-overlapping cues [0, 5] + [5, 10] on 12.0s pause -> 2.0s dead air -> PASSES!
    seq_cues = [
        FoleyCueSpec(
            asset_id="cc0_ear_cleaning_feather",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=0.0,
            duration_sec=5.0,
        )
        for i in range(6)
    ] + [
        FoleyCueSpec(
            asset_id="cc0_ear_cleaning_feather",
            anchor_segment_index=i,
            anchor_phase="after_pause",
            offset_sec=5.0,
            duration_sec=5.0,
        )
        for i in range(6)
    ]
    sb_seq = AsmrStoryboard(title="接力拟音覆盖", segments=segs_12, foley_cues=seq_cues)
    assert all(pytest.approx(2.0) == p for p in sb_seq.effective_inter_sentence_pauses())

    # 5. span_segments cue spanning 0..6 continuously covers intermediate pauses -> PASSES!
    sb_span = AsmrStoryboard(
        title="跨段持续揉耳触发音",
        segments=segs_12,
        foley_cues=[
            FoleyCueSpec(
                asset_id="cc0_ear_brushing_soft",
                anchor_segment_index=0,
                span_end_segment_index=6,
                anchor_phase="span_segments",
                repeat_pattern="organic_interval",
            )
        ],
    )
    assert all(p == 0.0 for p in sb_span.effective_inter_sentence_pauses())

    # 6. span_segments + repeat_pattern="once" plays ONLY once at seg[0] -> MUST NOT deduct all pauses!
    with pytest.raises(ValueError):
        AsmrStoryboard(
            title="单次span_segments不得穿透死寂检验",
            segments=segs_12,
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_ear_brushing_soft",
                    anchor_segment_index=0,
                    span_end_segment_index=6,
                    anchor_phase="span_segments",
                    repeat_pattern="once",
                    duration_sec=1.0,
                )
            ],
        )

    # 7. span_segments + finite repeat_count=2 (1s interval) cannot cover 6x12s pauses -> MUST FAIL!
    with pytest.raises(ValueError):
        AsmrStoryboard(
            title="有限次数span_segments不得虚报全覆盖",
            segments=segs_12,
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_ear_brushing_soft",
                    anchor_segment_index=0,
                    span_end_segment_index=6,
                    anchor_phase="span_segments",
                    repeat_pattern="rhythmic",
                    repeat_interval_sec=1.0,
                    repeat_count=2,
                    duration_sec=1.0,
                )
            ],
        )


# ------------------------------------------------------------------ 2. Rerecord V2 parity + batch + anti-spam
def test_rerecord_segment_v2_params_batch_edits_and_anti_spam_default(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)
        ctx = _StubContext(tts_provider=tts)
        event = _make_event("u_rr")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_rr",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            create_res = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="V2重录全参测试",
                    segments_json=json.dumps(
                        [
                            {"text_spoken": "第一句晚安。", "pause_after_sec": 0.2, "distance_m": 0.25},
                            {"text_spoken": "第二句贴耳。", "pause_after_sec": 0.2, "distance_m": 0.25},
                            {"text_spoken": "第三句收尾。", "pause_after_sec": 0.2, "distance_m": 0.25},
                        ],
                        ensure_ascii=False,
                    ),
                    auto_deliver=False,
                )
            )
            assert create_res["ok"] is True
            job_id = create_res["job_id"]

            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)
            assert len(tts.calls) == 3

            ctx.sent.clear()
            # Single-segment edit with ALL V2 acoustic params + 0.08m close distance + default anti-spam auto_deliver=False
            rr_single = json.loads(
                await plugin.asmr_rerecord_segment(
                    event,
                    job_id=job_id,
                    segment_index=1,
                    voice_style="whisper",
                    delivery_cues="sigh,soft",
                    distance_m=0.08,
                    distance_end_m=0.14,
                    elevation_deg=18.0,
                    emotion="sleepy",
                    whisper_hint="极近耳畔气声",
                    voice_gain_db=-2.0,
                )
            )
            assert rr_single["ok"] is True, rr_single
            assert rr_single["auto_deliver"] is False
            assert rr_single["modified_segments"] == [1]

            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)

            j_after = await plugin.job_store.get_job(job_id)
            assert j_after is not None and j_after.status == "completed"
            seg1 = j_after.storyboard.segments[1]
            assert seg1.voice_style == "whisper"
            assert seg1.delivery_cues == ["sigh", "soft"]
            assert seg1.distance_m == pytest.approx(0.08)
            assert seg1.distance_end_m == pytest.approx(0.14)
            assert seg1.elevation_deg == pytest.approx(18.0)
            assert seg1.emotion == "sleepy"
            assert seg1.whisper_hint == "极近耳畔气声"
            assert seg1.voice_gain_db == pytest.approx(-2.0)
            # Only segment 1 changed voice_style/cues -> segments 0 & 2 reused from SHA-256 checkpoint!
            assert j_after.metrics["segments_reused"] == 2
            assert j_after.metrics["segments_synthesized"] == 1
            # Anti-spam check: ZERO messages (neither media NOR plain-text spam) when auto_deliver=False!
            assert ctx.sent == [], f"Quiet rerecord must not spam chat: {ctx.sent}"

            # Batch edits_json modifies segments 0 & 2 atomically in ONE render, with explicit auto_deliver=True!
            ctx.sent.clear()
            rr_batch = json.loads(
                await plugin.asmr_rerecord_segment(
                    event,
                    job_id=job_id,
                    edits_json=json.dumps(
                        [
                            {
                                "segment_index": 0,
                                "voice_style": "soft_breath",
                                "delivery_cues": ["exhale"],
                                "elevation_deg": -12.0,
                            },
                            {
                                "segment_index": 2,
                                "text_spoken": "晚安，做个好梦。",
                                "distance_m": 0.12,
                                "distance_end_m": 0.10,
                            },
                        ],
                        ensure_ascii=False,
                    ),
                    auto_deliver=True,
                )
            )
            assert rr_batch["ok"] is True, rr_batch
            assert rr_batch["auto_deliver"] is True
            assert rr_batch["modified_segments"] == [0, 2]

            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)

            j_batch = await plugin.job_store.get_job(job_id)
            assert j_batch is not None and j_batch.status == "completed"
            assert j_batch.storyboard.segments[0].voice_style == "soft_breath"
            assert j_batch.storyboard.segments[0].elevation_deg == pytest.approx(-12.0)
            assert j_batch.storyboard.segments[2].text_spoken == "晚安，做个好梦。"
            assert j_batch.storyboard.segments[2].distance_end_m == pytest.approx(0.10)
            assert j_batch.metrics["segments_reused"] == 1
            assert j_batch.metrics["segments_synthesized"] == 2
            # auto_deliver=True DID deliver the updated audio file to chat!
            assert any(k == "file" for _, k, _ in ctx.sent)
        finally:
            await plugin.terminate()

    asyncio.run(_run())


# ------------------------------------------------------------------ 3. asmr_manage_job (cancel / retry / deliver)
def test_asmr_manage_job_cancel_retry_with_checkpoint_and_deliver(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts_mgr"
        tts_dir.mkdir(parents=True, exist_ok=True)
        # Fail all attempts on segment 1 on the first run; succeed on retry!
        tts = _CountingTtsProvider(tts_dir, fail_on_substring="首次失败")
        ctx = _StubContext(tts_provider=tts)
        event = _make_event("u_mgr")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "tts": {"tts_retry_attempts": 1, "tts_retry_backoff_sec": 0.5},
                "performance": {"tts_concurrency": 1},
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_mgr",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # Validation on bad action / empty job_id
            bad_act = json.loads(await plugin.asmr_manage_job(event, action="explode", job_id="x"))
            assert bad_act["ok"] is False
            bad_id = json.loads(await plugin.asmr_manage_job(event, action="cancel"))
            assert bad_id["ok"] is False

            # Submit a 2-segment job that fails on seg 1 after seg 0 succeeds
            c_res = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="断点续跑测试",
                    segments_json=json.dumps(
                        [
                            {"text_spoken": "第一句已完成。", "pause_after_sec": 0.1},
                            {"text_spoken": "第二句首次失败。", "pause_after_sec": 0.1},
                        ],
                        ensure_ascii=False,
                    ),
                    auto_deliver=False,
                )
            )
            assert c_res["ok"] is True
            job_id = c_res["job_id"]

            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status in ("failed", "completed") and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)

            j_fail = await plugin.job_store.get_job(job_id)
            assert j_fail is not None and j_fail.status == "failed"

            # Action: retry -> must resume and REUSE segment 0 from SQLite SHA-256 checkpoint!
            tts.fail_on_substring = ""
            calls_before_retry = len(tts.calls)
            retry_res = json.loads(
                await plugin.asmr_manage_job(
                    event,
                    action="retry",
                    job_id=job_id,
                    auto_deliver=False,
                )
            )
            assert retry_res["ok"] is True, retry_res
            assert retry_res["action"] == "retry"
            assert retry_res["status"] == "queued"

            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)

            j_done = await plugin.job_store.get_job(job_id)
            assert j_done is not None and j_done.status == "completed"
            assert j_done.metrics["segments_reused"] == 1
            assert j_done.metrics["segments_synthesized"] == 1
            assert len(tts.calls) == calls_before_retry + 1

            # Retry on already-completed job returns clean error telling model to use deliver/rerecord
            retry_done = json.loads(
                await plugin.asmr_manage_job(event, action="retry", job_id=job_id)
            )
            assert retry_done["ok"] is False

            # Action: deliver -> resends completed audio + optional .md to current chat
            ctx.sent.clear()
            deliv_res = json.loads(
                await plugin.asmr_manage_job(
                    event,
                    action="deliver",
                    job_id=job_id,
                    media_kind="m4a",
                    send_script_md=True,
                )
            )
            assert deliv_res["ok"] is True, deliv_res
            assert deliv_res["delivered"] is True
            file_sends = [m for m in ctx.sent if m[1] == "file"]
            assert len(file_sends) == 2

            # Action: cancel on a slow running job
            tts.delay_sec = 2.0
            c_slow = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="取消任务测试",
                    segments_json='[{"text_spoken":"慢速录制中。","pause_after_sec":0.1}]',
                    auto_deliver=False,
                )
            )
            slow_id = c_slow["job_id"]
            await asyncio.sleep(0.1)
            canc_res = json.loads(
                await plugin.asmr_manage_job(event, action="cancel", job_id=slow_id)
            )
            assert canc_res["ok"] is True, canc_res
            assert canc_res["status"] == "cancelled"
        finally:
            await plugin.terminate()

    asyncio.run(_run())


# ------------------------------------------------------------------ 4. Slim docstring + multi-act + salvage
def test_slim_docstring_acts_assembly_truncation_salvage_and_delegated_scripting(
    tmp_path: Path,
) -> None:
    # A. KV-Cache protection: asmr_create_video docstring must be slimmed (< 950 chars, down from ~2200)
    doc = inspect.cleandoc(plugin_main.AsmrCompanionPlugin.asmr_create_video.__doc__ or "")
    assert len(doc) < 950, f"asmr_create_video docstring too bloated: {len(doc)} chars"
    assert "acts_json" in doc and "theme" in doc

    async def _run() -> None:
        tts_dir = tmp_path / "tts_acts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)

        # Act 1 succeeds cleanly, Act 2 returns truncated JSON (salvaged!), Act 3 fails once then succeeds on retry!
        act1_json = json.dumps(
            [
                {"text_spoken": "第一幕第一句，靠在我耳边吧。", "pause_after_sec": 1.0, "pan_start_deg": -65, "pan_end_deg": -60},
                {"text_spoken": "第一幕第二句，听着窗外细雨。", "pause_after_sec": 1.1, "pan_start_deg": -62, "pan_end_deg": -55},
            ],
            ensure_ascii=False,
        )
        act2_truncated = (
            '[{"text_spoken":"第二幕第一句，慢慢闭上眼。","pause_after_sec":1.2},'
            '{"text_spoken":"第二幕第二句，呼吸放慢。","pause_after_sec":1.3},'
            '{"text_spoken":"被截断未写完的半句...'
        )
        act3_json = json.dumps(
            [
                {"text_spoken": "第三幕收尾，晚安好梦。", "pause_after_sec": 1.6, "pan_start_deg": 60, "pan_end_deg": 70},
            ],
            ensure_ascii=False,
        )
        llm = _StubScriptLlmProvider(
            [act1_json, act2_truncated, RuntimeError("transient_502"), act3_json]
        )
        ctx = _StubContext(tts_provider=tts, llm_provider=llm)
        event = _make_event("u_acts")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_acts",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # B. Truncated segments_json salvages all complete leading objects instead of failing
            trunc_segs = (
                '[{"text_spoken":"完整第一句。","pause_after_sec":0.2},'
                '{"text_spoken":"完整第二句。","pause_after_sec":0.2},'
                '{"text_spoken":"半截被切掉'
            )
            r_trunc = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="截断抢救测试",
                    segments_json=trunc_segs,
                    auto_deliver=False,
                )
            )
            assert r_trunc["ok"] is True, r_trunc
            assert r_trunc["segment_count"] == 2
            assert r_trunc.get("salvaged_truncated") is True

            # C. Multi-act segmented acts_json assembly: auto-reindexes & shifts act-local foley_cues + tolerates empty act
            acts_payload = json.dumps(
                [
                    {
                        "act_title": "第一幕",
                        "segments": [
                            {"text_spoken": "幕一甲。", "pause_after_sec": 0.2},
                            {"text_spoken": "幕一乙。", "pause_after_sec": 0.2},
                        ],
                    },
                    {"act_title": "异常空幕", "segments": []},
                    {
                        "act_title": "第三幕",
                        "segments": [
                            {"text_spoken": "幕三甲。", "pause_after_sec": 0.2},
                            {"text_spoken": "幕三乙。", "pause_after_sec": 0.2},
                        ],
                        "foley_cues": [
                            {
                                "asset_id": "cc0_fabric_blanket_soft",
                                "anchor_segment_index": 1,
                                "anchor_phase": "during",
                            }
                        ],
                    },
                ],
                ensure_ascii=False,
            )
            r_acts = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="分幕组装测试",
                    acts_json=acts_payload,
                    auto_deliver=False,
                )
            )
            assert r_acts["ok"] is True, r_acts
            assert r_acts["segment_count"] == 4
            assert r_acts["foley_cue_count"] == 1
            assert r_acts.get("assembly_warnings")
            j_acts = await plugin.job_store.get_job(r_acts["job_id"])
            assert j_acts is not None
            # Act 3 local anchor_segment_index=1 shifted by Act 1's 2 segments -> global index 3!
            assert j_acts.storyboard.foley_cues[0].anchor_segment_index == 3

            # D. Background multi-act delegated scripting (theme + act_count=3, returns immediately < 0.5s!)
            t0 = time.monotonic()
            r_del = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="深夜长篇分幕哄睡",
                    theme="雨夜贴耳哄睡与温柔陪伴",
                    target_duration_min=15.0,
                    act_count=3,
                    auto_deliver=False,
                )
            )
            elapsed = time.monotonic() - t0
            assert elapsed < 1.0
            assert r_del["ok"] is True, r_del
            assert r_del["mode"] == "delegated_multi_act"
            assert r_del["status"] == "scripting"
            assert r_del["planned_acts"] == 3
            del_id = r_del["job_id"]

            for _ in range(200):
                j = await plugin.job_store.get_job(del_id)
                if j and j.status in ("completed", "failed") and not plugin.job_runner.is_job_active(del_id):
                    break
                await asyncio.sleep(0.05)

            j_del = await plugin.job_store.get_job(del_id)
            assert j_del is not None and j_del.status == "completed", j_del.error if j_del else ""
            # Act 1 (2 lines) + Act 2 (2 salvaged lines) + Act 3 (1 line after retry) = 5 lines!
            assert len(j_del.storyboard.segments) == 5
            assert [s.index for s in j_del.storyboard.segments] == [0, 1, 2, 3, 4]
            # Verify continuity handoff: Act 2 prompt received Act 1 closing text!
            assert len(llm.prompts) == 4  # Act1 + Act2 + Act3(fail) + Act3(retry)
            assert "第一幕第二句" in llm.prompts[1][1]
        finally:
            await plugin.terminate()

    asyncio.run(_run())


# ------------------------------------------------------------------ 5. §1.4 Production Redlines Check
def test_section_14_production_redlines_preserved(tmp_path: Path) -> None:
    cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg_redline.json")
    assert cfg_mgr.get_value("video_delivery.max_chat_file_mb") == 0
    v_def = VideoRenderConfig()
    assert v_def.ken_burns_enabled is False
    assert v_def.bokeh_density == 0
    assert v_def.audio_glow_bar_enabled is False
    assert "heartbeat_hug" in BUILTIN_PRESETS
    assert BUILTIN_PRESETS["heartbeat_hug"].soundscape.heartbeat > 0.0


# ------------------------------------------------------------------ 6. Wave 3 Blind Review Root Fixes
def _make_event_with_role(uid: str, *, is_admin: bool = False, umo: str | None = None) -> Any:
    return type(
        "RoleEvt",
        (),
        {
            "unified_msg_origin": umo if umo is not None else f"onebot_qq:FriendMessage:{uid}",
            "get_sender_id": lambda self: uid,
            "is_admin": lambda self: is_admin,
        },
    )()


def test_wave3_owner_auth_guard_across_job_tools(tmp_path: Path) -> None:
    """P1-1: Non-admin user B cannot inspect, deliver, cancel, retry, rerecord, or regen cover on user A's job."""

    async def _run() -> None:
        tts_dir = tmp_path / "tts_auth"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)
        ctx = _StubContext(tts_provider=tts)
        ev_a = _make_event_with_role("user_A", is_admin=False)
        ev_b = _make_event_with_role("user_B", is_admin=False)
        ev_admin = _make_event_with_role("admin_1", is_admin=True)

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_auth",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            created = json.loads(
                await plugin.asmr_create_video(
                    ev_a,
                    title="用户A私密作品",
                    segments_json='[{"text_spoken":"仅限A收听。","pause_after_sec":0.2}]',
                    auto_deliver=False,
                )
            )
            assert created["ok"] is True
            job_id = created["job_id"]
            for _ in range(150):
                j = await plugin.job_store.get_job(job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(job_id):
                    break
                await asyncio.sleep(0.05)

            ctx.sent.clear()
            # Non-admin user B MUST be denied on deliver / cancel / retry / rerecord / status / cover
            for call_res in (
                json.loads(await plugin.asmr_manage_job(ev_b, action="deliver", job_id=job_id, send_script_md=True)),
                json.loads(await plugin.asmr_manage_job(ev_b, action="cancel", job_id=job_id)),
                json.loads(await plugin.asmr_manage_job(ev_b, action="retry", job_id=job_id)),
                json.loads(await plugin.asmr_rerecord_segment(ev_b, job_id=job_id, segment_index=0, text_spoken="篡改")),
                json.loads(await plugin.asmr_job_status(ev_b, job_id=job_id)),
                json.loads(await plugin.asmr_regenerate_cover(ev_b, job_id=job_id, visual_theme="minimal_clean")),
            ):
                assert call_res["ok"] is False
                assert "无权" in call_res["error"]
            assert ctx.sent == []

            # Admin user CAN inspect & deliver
            st_admin = json.loads(await plugin.asmr_job_status(ev_admin, job_id=job_id))
            assert st_admin["ok"] is True
            deliv_admin = json.loads(await plugin.asmr_manage_job(ev_admin, action="deliver", job_id=job_id, media_kind="m4a"))
            assert deliv_admin["ok"] is True and deliv_admin["delivered"] is True
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_wave3_retry_updates_and_persists_current_session_umo(tmp_path: Path) -> None:
    """P1-2: WebUI job (empty session_umo) & cross-chat retry both persist & deliver to current chat."""

    async def _run() -> None:
        tts_dir = tmp_path / "tts_umo"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir, fail_on_substring="会失败")
        ctx = _StubContext(tts_provider=tts)
        ev_chat = _make_event_with_role("u_webui", umo="onebot_qq:FriendMessage:u_webui")
        ev_chat2 = _make_event_with_role("u_webui", umo="onebot_qq:GroupMessage:g_999")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "tts": {"tts_retry_attempts": 1, "tts_retry_backoff_sec": 0.5},
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_umo",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # 1. Create a WebUI job with empty session_umo="" that fails
            j_web = await plugin.job_runner.submit_storyboard(
                {
                    "title": "WebUI空UMO续跑直推",
                    "segments": [{"text_spoken": "首次会失败。", "pause_after_sec": 0.1}],
                },
                owner_id="u_webui",
                session_umo="",
                auto_deliver=False,
            )
            for _ in range(150):
                j = await plugin.job_store.get_job(j_web.job_id)
                if j and j.status == "failed" and not plugin.job_runner.is_job_active(j_web.job_id):
                    break
                await asyncio.sleep(0.05)

            # Retry from QQ chat with auto_deliver=True -> MUST persist session_umo & deliver to ev_chat!
            tts.fail_on_substring = ""
            ctx.sent.clear()
            r_retry = json.loads(
                await plugin.asmr_manage_job(ev_chat, action="retry", job_id=j_web.job_id, auto_deliver=True)
            )
            assert r_retry["ok"] is True, r_retry
            for _ in range(150):
                j = await plugin.job_store.get_job(j_web.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_web.job_id):
                    break
                await asyncio.sleep(0.05)

            j_done = await plugin.job_store.get_job(j_web.job_id)
            assert j_done is not None and j_done.session_umo == "onebot_qq:FriendMessage:u_webui"
            assert any(umo == "onebot_qq:FriendMessage:u_webui" and kind == "file" for umo, kind, _ in ctx.sent)

            # 2. Cross-chat retry: job originally created in FriendMessage fails -> retried in GroupMessage -> delivers to GroupMessage!
            tts.fail_on_substring = "跨聊失败"
            j_cross = await plugin.job_runner.submit_storyboard(
                {
                    "title": "跨聊天窗口续跑",
                    "segments": [{"text_spoken": "跨聊失败句。", "pause_after_sec": 0.1}],
                },
                owner_id="u_webui",
                session_umo="onebot_qq:FriendMessage:u_webui",
                auto_deliver=False,
            )
            for _ in range(150):
                j = await plugin.job_store.get_job(j_cross.job_id)
                if j and j.status == "failed" and not plugin.job_runner.is_job_active(j_cross.job_id):
                    break
                await asyncio.sleep(0.05)

            tts.fail_on_substring = ""
            ctx.sent.clear()
            r_cross = json.loads(
                await plugin.asmr_manage_job(ev_chat2, action="retry", job_id=j_cross.job_id, auto_deliver=True)
            )
            assert r_cross["ok"] is True
            for _ in range(150):
                j = await plugin.job_store.get_job(j_cross.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_cross.job_id):
                    break
                await asyncio.sleep(0.05)
            j_c_done = await plugin.job_store.get_job(j_cross.job_id)
            assert j_c_done is not None and j_c_done.session_umo == "onebot_qq:GroupMessage:g_999"
            assert any(umo == "onebot_qq:GroupMessage:g_999" and kind == "file" for umo, kind, _ in ctx.sent)
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_wave3_indexed_multi_act_resume_completeness_gate_and_rerecord_fixes(tmp_path: Path) -> None:
    """P1-3 & P1-5 & P2: Indexed act checkpointing, completeness fail-safe, pause clamping,
    pending rerecord guard, batch delivery_cues JSON string, distance_m=0 sentinel, salvage & acts remap."""

    # P2-3: Truncated JSON salvage locates "segments" instead of leading "notes" array
    tricky_trunc = '{"notes":["alpha","beta"],"segments":[{"text_spoken":"真正台词一","pause_after_sec":1.0},{"text_spoken":"被截断...'
    salv_main = plugin_main._salvage_truncated_segments_json(tricky_trunc)
    assert len(salv_main) == 1 and salv_main[0]["text_spoken"] == "真正台词一"
    from asmr_companion.astrbot_host.job_runner import _salvage_truncated_json_array
    salv_runner = _salvage_truncated_json_array(tricky_trunc)
    assert len(salv_runner) == 1 and salv_runner[0]["text_spoken"] == "真正台词一"

    # P2-2: _assemble_acts_payload remaps foley_cues cleanly when blank segments skipped & drops negative indices
    acts_with_blank = [
        {"segments": [{"text_spoken": "第一幕甲"}, {"text_spoken": "第一幕乙"}]},
        {
            "segments": [
                {"text_spoken": "   "},  # local 0 skipped!
                {"text_spoken": "第二幕有效甲"},  # local 1 -> global 2
                {"text_spoken": "第二幕有效乙"},  # local 2 -> global 3
            ],
            "foley_cues": [
                {"asset_id": "cc0_fabric_blanket_soft", "anchor_segment_index": 2, "anchor_phase": "during"},
                {"asset_id": "cc0_fabric_blanket_soft", "anchor_segment_index": -1, "anchor_phase": "during"},
            ],
        },
    ]
    segs_m, cues_m, warns_m, _ = plugin_main._assemble_acts_payload(acts_with_blank)
    assert len(segs_m) == 4
    # Only the valid local=2 -> global=3 cue kept; negative -1 cue dropped (not shifted to global 1!)
    assert len(cues_m) == 1
    assert cues_m[0]["anchor_segment_index"] == 3
    assert any("负数" in w for w in warns_m)

    async def _run() -> None:
        tts_dir = tmp_path / "tts_idx"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)

        # 3-act job: Act 0 fails BOTH attempts; Act 1 succeeds (with slipped 12.0s pause!); Act 2 succeeds.
        # Because Act 0 (critical opening) failed -> MUST fail with pending=True and persist acts {"1": ..., "2": ...}!
        # On retry -> ONLY Act 0 is drafted, Acts 1 & 2 are NOT re-drafted, order is [Act0, Act1, Act2], and 12s pause clamped!
        act0_retry_ok = json.dumps([{"text_spoken": "第一幕补齐台词。", "pause_after_sec": 1.0}], ensure_ascii=False)
        act1_ok = json.dumps([{"text_spoken": "第二幕原始台词。", "pause_after_sec": 12.0}], ensure_ascii=False)
        act2_ok = json.dumps([{"text_spoken": "第三幕收尾台词。", "pause_after_sec": 1.2}], ensure_ascii=False)

        llm = _StubScriptLlmProvider([
            RuntimeError("act0_fail_1"),
            RuntimeError("act0_fail_2"),
            act1_ok,
            act2_ok,
            act0_retry_ok,
        ])
        ctx = _StubContext(tts_provider=tts, llm_provider=llm)
        ev = _make_event_with_role("u_idx")

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_idx",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # P2-1: Mode A recovers spilled_kwargs from audio_layers_json!
            r_create = json.loads(
                await plugin.asmr_create_video(
                    ev,
                    theme="测试分幕断点与溢出参数",
                    audio_layers_json='[{"asset_id":"cc0_rain_roof_cozy","volume_db":-12}],title:"溢出恢复标题",visual_theme:"fireplace_glow"',
                    act_count=3,
                    target_duration_min=9.0,
                    auto_deliver=False,
                )
            )
            assert r_create["ok"] is True, r_create
            assert r_create["title"] == "溢出恢复标题"
            jid = r_create["job_id"]

            for _ in range(150):
                j = await plugin.job_store.get_job(jid)
                if j and j.status == "failed" and not plugin.job_runner.is_job_active(jid):
                    break
                await asyncio.sleep(0.05)

            j_fail = await plugin.job_store.get_job(jid)
            assert j_fail is not None and j_fail.status == "failed"
            assert j_fail.storyboard.video.visual_theme == "fireplace_glow"
            ds_fail = j_fail.storyboard.metadata["delegated_script"]
            assert ds_fail["pending"] is True
            assert sorted(ds_fail["completed_acts"].keys()) == ["1", "2"]

            # P1-5a: rerecord_segments MUST reject delegated_script.pending job!
            r_rr_pending = json.loads(
                await plugin.asmr_rerecord_segment(ev, job_id=jid, segment_index=0, text_spoken="越界重录")
            )
            assert r_rr_pending["ok"] is False
            assert "分幕编剧" in r_rr_pending["error"]

            # Retry fills ONLY Act 0 (1 LLM call, NOT re-drafting Act 1/2!) and completes in [Act0, Act1, Act2] order!
            prompts_before = len(llm.prompts)
            r_retry = json.loads(await plugin.asmr_manage_job(ev, action="retry", job_id=jid, auto_deliver=False))
            assert r_retry["ok"] is True, r_retry
            for _ in range(150):
                j = await plugin.job_store.get_job(jid)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(jid):
                    break
                await asyncio.sleep(0.05)

            assert len(llm.prompts) == prompts_before + 1  # ONLY missing Act 0 drafted!
            j_ok = await plugin.job_store.get_job(jid)
            assert j_ok is not None and j_ok.status == "completed"
            assert [s.text_spoken for s in j_ok.storyboard.segments] == [
                "第一幕补齐台词。",
                "第二幕原始台词。",
                "第三幕收尾台词。",
            ]
            # Slipped 12.0s pause on Act 1 gently clamped to <= 3.5s & reported in job.metrics["script_warnings"]!
            assert j_ok.storyboard.segments[1].pause_after_sec <= 3.5
            assert j_ok.metrics.get("script_warnings")

            # P1-5b: Batch edits_json with JSON array string delivery_cues parses cleanly
            r_batch_cues = json.loads(
                await plugin.asmr_rerecord_segment(
                    ev,
                    job_id=jid,
                    edits_json=json.dumps([{"segment_index": 0, "delivery_cues": '["sigh", "soft"]'}]),
                    auto_deliver=False,
                )
            )
            assert r_batch_cues["ok"] is True, r_batch_cues
            for _ in range(150):
                j = await plugin.job_store.get_job(jid)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(jid):
                    break
                await asyncio.sleep(0.05)
            j_cues = await plugin.job_store.get_job(jid)
            assert j_cues is not None
            assert j_cues.storyboard.segments[0].delivery_cues == ["sigh", "soft"]

            # P1-5c: distance_m=0 / distance_end_m=0 keeps existing distances instead of raising ValueError
            orig_dist = j_cues.storyboard.segments[0].distance_m
            r_zero_dist = json.loads(
                await plugin.asmr_rerecord_segment(
                    ev,
                    job_id=jid,
                    segment_index=0,
                    distance_m=0,
                    distance_end_m=0,
                    emotion="warm",
                    auto_deliver=False,
                )
            )
            assert r_zero_dist["ok"] is True, r_zero_dist
            for _ in range(150):
                j = await plugin.job_store.get_job(jid)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(jid):
                    break
                await asyncio.sleep(0.05)
            j_dist = await plugin.job_store.get_job(jid)
            assert j_dist is not None
            assert j_dist.storyboard.segments[0].distance_m == pytest.approx(orig_dist)
            assert j_dist.storyboard.segments[0].emotion == "warm"
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_wave3_r2_unowned_webui_auth_null_inf_and_sparse_repeat_foley(tmp_path: Path) -> None:
    """R2 P1 & P2 regressions:
    1. Unowned WebUI job (owner_id=='') is strictly denied to non-admin chat users across all 4 job tools, allowed for admin.
    2. Explicit None optional numeric args in asmr_rerecord_segment keep original values without TypeError.
    3. target_duration_min=inf in Mode A / Mode B returns clean JSON error (zero uncaught OverflowError).
    4. Sparse repeating cue (duration=0.5s, repeat_interval=30s) on after_pause & span_segments cannot bypass dead-air validation.
    """
    # P2-4: Sparse repeating cues on 20s pauses leave 19.5s dead air -> MUST FAIL!
    segs_20 = [
        AsmrSegment(index=i, text_spoken=f"稀疏重复测试第 {i + 1} 句。", pause_after_sec=20.0)
        for i in range(7)
    ]
    with pytest.raises(ValueError):
        AsmrStoryboard(
            title="稀疏重复after_pause不得穿透死寂检验",
            segments=segs_20,
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_mouth_lip_pop",
                    anchor_segment_index=i,
                    anchor_phase="after_pause",
                    offset_sec=0.0,
                    duration_sec=0.5,
                    repeat_pattern="rhythmic",
                    repeat_interval_sec=30.0,
                )
                for i in range(6)
            ],
        )

    with pytest.raises(ValueError):
        AsmrStoryboard(
            title="稀疏重复span_segments不得穿透死寂检验",
            segments=segs_20,
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_mouth_lip_pop",
                    anchor_segment_index=0,
                    span_end_segment_index=6,
                    anchor_phase="span_segments",
                    offset_sec=0.0,
                    duration_sec=0.5,
                    repeat_pattern="rhythmic",
                    repeat_interval_sec=30.0,
                )
            ],
        )

    async def _run() -> None:
        tts_dir = tmp_path / "tts_r2"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)
        llm = _StubScriptLlmProvider(['[{"text_spoken":"ok","pause_after_sec":1.0}]'])
        ctx = _StubContext(tts_provider=tts, llm_provider=llm)
        ev_stranger = _make_event_with_role("stranger_999", is_admin=False)
        ev_admin = _make_event_with_role("admin_boss", is_admin=True)

        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_r2",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # P1(R2): WebUI-created unowned job (owner_id="")
            j_webui = await plugin.job_runner.submit_storyboard(
                {
                    "title": "管理端私密WebUI作品",
                    "segments": [{"text_spoken": "仅管理员可查可推。", "pause_after_sec": 0.2}],
                },
                owner_id="",
                session_umo="",
                auto_deliver=False,
            )
            for _ in range(150):
                j = await plugin.job_store.get_job(j_webui.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_webui.job_id):
                    break
                await asyncio.sleep(0.05)

            ctx.sent.clear()
            # Non-admin chat user MUST be denied across ALL 4 job tools!
            for res_raw in (
                await plugin.asmr_job_status(ev_stranger, job_id=j_webui.job_id),
                await plugin.asmr_manage_job(ev_stranger, action="deliver", job_id=j_webui.job_id, send_script_md=True),
                await plugin.asmr_manage_job(ev_stranger, action="cancel", job_id=j_webui.job_id),
                await plugin.asmr_manage_job(ev_stranger, action="retry", job_id=j_webui.job_id),
                await plugin.asmr_rerecord_segment(ev_stranger, job_id=j_webui.job_id, segment_index=0, text_spoken="越权"),
                await plugin.asmr_regenerate_cover(ev_stranger, job_id=j_webui.job_id, visual_theme="minimal_clean"),
            ):
                parsed = json.loads(res_raw)
                assert parsed["ok"] is False
                assert "WebUI" in parsed["error"] or "无权" in parsed["error"]
            assert ctx.sent == []

            # Admin user IS allowed on WebUI job
            st_ok = json.loads(await plugin.asmr_job_status(ev_admin, job_id=j_webui.job_id))
            assert st_ok["ok"] is True

            # P2(R2): Explicit None optional numeric args in asmr_rerecord_segment keep existing values!
            rr_none = json.loads(
                await plugin.asmr_rerecord_segment(
                    ev_admin,
                    job_id=j_webui.job_id,
                    segment_index=0,
                    emotion="gentle",
                    pause_after_sec=None,  # type: ignore[arg-type]
                    pan_start_deg=None,  # type: ignore[arg-type]
                    pan_end_deg=None,  # type: ignore[arg-type]
                    distance_m=None,  # type: ignore[arg-type]
                    distance_end_m=None,  # type: ignore[arg-type]
                    elevation_deg=None,  # type: ignore[arg-type]
                    voice_gain_db=None,  # type: ignore[arg-type]
                    text_spoken=None,  # type: ignore[arg-type]
                    auto_deliver=False,
                )
            )
            assert rr_none["ok"] is True, rr_none
            for _ in range(150):
                j = await plugin.job_store.get_job(j_webui.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_webui.job_id):
                    break
                await asyncio.sleep(0.05)
            j_after = await plugin.job_store.get_job(j_webui.job_id)
            assert j_after is not None
            assert j_after.storyboard.segments[0].text_spoken == "仅管理员可查可推。"
            assert j_after.storyboard.segments[0].emotion == "gentle"

            # P2(R2): target_duration_min=inf returns clean JSON error (no uncaught OverflowError!)
            r_inf_a = json.loads(
                await plugin.asmr_create_video(
                    ev_admin,
                    theme="无限时长测试",
                    target_duration_min=float("inf"),
                    auto_deliver=False,
                )
            )
            assert r_inf_a["ok"] is False
            assert "有限" in r_inf_a["error"] or "target_duration_min" in r_inf_a["error"]

            r_inf_b = json.loads(
                await plugin.asmr_create_video(
                    ev_admin,
                    segments_json='[{"text_spoken":"测试"}]',
                    target_duration_min=float("inf"),
                    auto_deliver=False,
                )
            )
            assert r_inf_b["ok"] is False
        finally:
            await plugin.terminate()

    asyncio.run(_run())


def test_wave3_r3_list_auth_fail_closed_edits_blank_bool_cancel_race_and_web_api_cues(
    tmp_path: Path,
) -> None:
    """Wave 3 Round 3 regressions:
    1. P1: asmr_job_status(job_id="") fails closed for non-admin with empty owner_id.
    2. P2: edits_json blank strings preserve whisper/emotion/numeric fields; bool segment_index rejected.
    3. P2: cancel_job never clobbers a concurrently restarted task and emits no duplicate cancelled SSE.
    4. P3: span_segments repeating cue enforces global 512 trigger cap; web_api accepts string delivery_cues.
    """
    from asmr_companion.astrbot_host.job_runner import _apply_segment_patch

    # P2-1: _apply_segment_patch blank string must preserve voice_style="whisper" & numeric fields
    orig_seg = AsmrSegment(
        index=0,
        text_spoken="そっと囁くよ。",
        text_subtitle_primary="そっと囁くよ。",
        text_subtitle_secondary="轻轻贴耳低语。",
        pause_after_sec=2.8,
        pan_start_deg=-65.0,
        pan_end_deg=-40.0,
        distance_m=0.14,
        elevation_deg=5.0,
        emotion="gentle",
        voice_style="whisper",
        delivery_cues=["sigh"],
        voice_gain_db=-1.5,
    )
    patched = _apply_segment_patch(
        orig_seg,
        {
            "pan_start_deg": -75.0,
            "voice_style": "",
            "emotion": "   ",
            "text_spoken": "",
            "pause_after_sec": "",
            "distance_m": "",
            "voice_gain_db": "",
        },
    )
    assert patched.pan_start_deg == -75.0
    assert patched.voice_style == "whisper"
    assert patched.emotion == "gentle"
    assert patched.text_spoken == "そっと囁くよ。"
    assert patched.pause_after_sec == 2.8
    assert patched.distance_m == 0.14
    assert patched.voice_gain_db == -1.5
    assert patched.delivery_cues == ["sigh"]

    # P3-1: span_segments with repeat_count=None enforces global 512 trigger cap (matching soundscape.py)
    # 520 segments × ~4.0s = ~2080s; cue repeats every 1.0s (512 triggers cover up to t=512s only).
    far_segs = [
        AsmrSegment(
            index=i,
            text_spoken=f"句{i}。",
            pause_after_sec=(12.0 if i == 515 else 2.0),
        )
        for i in range(520)
    ]
    sb_cap = AsmrStoryboard(
        title="上限校验",
        preset_id="sleep_whisper",
        target_duration_min=35.0,
        segments=far_segs,
        foley_cues=[
            FoleyCueSpec(
                asset_id="cc0_mouth_lip_pop",
                anchor_phase="span_segments",
                anchor_segment_index=0,
                span_end_segment_index=519,
                duration_sec=1.0,
                repeat_pattern="rhythmic",
                repeat_interval_sec=1.0,
                repeat_count=None,
            )
        ],
    )
    # Segment 515 lies far beyond trigger k=512 (t ~ 512s < win_start ~ 2060s), so its 12s pause is uncovered
    assert sb_cap.effective_inter_sentence_pauses()[515] >= 11.9

    async def _run() -> None:
        tts_dir = tmp_path / "tts_r3"
        tts_dir.mkdir(parents=True, exist_ok=True)
        tts = _CountingTtsProvider(tts_dir)
        llm = _StubScriptLlmProvider(['[{"text_spoken":"ok","pause_after_sec":1.0}]'])
        ctx = _StubContext(tts_provider=tts, llm_provider=llm)
        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={
                "video_delivery": {"output_format": "audio_only", "auto_deliver_chat": False},
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            },
            data_dir=tmp_path / "data_r3",
            web_port=0,
            start_embedded_server=False,
        )
        await plugin.initialize()
        try:
            # Seed both a WebUI unowned job and another user's private job
            j_webui = await plugin.job_runner.submit_storyboard(
                {
                    "title": "管理端私密作品",
                    "segments": [{"text_spoken": "仅管理员可见。", "pause_after_sec": 0.2}],
                },
                owner_id="",
                session_umo="",
                auto_deliver=False,
            )
            j_other = await plugin.job_runner.submit_storyboard(
                {
                    "title": "用户A私密作品",
                    "segments": [{"text_spoken": "用户A可见。", "pause_after_sec": 0.2}],
                },
                owner_id="user_a",
                session_umo="qq:private:user_a",
                auto_deliver=False,
            )
            for jid in (j_webui.job_id, j_other.job_id):
                for _ in range(120):
                    j = await plugin.job_store.get_job(jid)
                    if j and j.status == "completed" and not plugin.job_runner.is_job_active(jid):
                        break
                    await asyncio.sleep(0.05)

            # P1(R3): Non-admin with empty sender_id calling asmr_job_status(job_id="") must fail closed
            ev_anon = _make_event_with_role("", is_admin=False)
            r_anon_list = json.loads(await plugin.asmr_job_status(ev_anon, job_id=""))
            assert r_anon_list["ok"] is True
            assert r_anon_list["jobs"] == []

            # Admin with empty sender_id still sees all jobs
            ev_admin_empty = _make_event_with_role("", is_admin=True)
            r_admin_list = json.loads(await plugin.asmr_job_status(ev_admin_empty, job_id=""))
            assert r_admin_list["ok"] is True
            assert len(r_admin_list["jobs"]) >= 2

            # P2-1(R3): Single-segment mode rejects bool segment_index=True
            ev_admin = _make_event_with_role("admin_1", is_admin=True)
            r_bool = json.loads(
                await plugin.asmr_rerecord_segment(
                    ev_admin,
                    job_id=j_webui.job_id,
                    segment_index=True,
                    pan_start_deg=-60.0,
                )
            )
            assert r_bool["ok"] is False
            assert "布尔" in r_bool["error"] or "整数" in r_bool["error"]

            # P3-2(R3): web_api accepts comma-separated string & "clear" for delivery_cues
            res_api = await plugin.web_router.handle_rerecord_segment(
                j_webui.job_id,
                0,
                {"delivery_cues": "sigh,breath"},
            )
            assert res_api.status == 202
            for _ in range(120):
                j = await plugin.job_store.get_job(j_webui.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_webui.job_id):
                    break
                await asyncio.sleep(0.05)
            j_cued = await plugin.job_store.get_job(j_webui.job_id)
            assert j_cued is not None
            assert j_cued.storyboard.segments[0].delivery_cues == ["sigh", "breath"]

            res_clear = await plugin.web_router.handle_rerecord_segment(
                j_webui.job_id,
                0,
                {"delivery_cues": "clear"},
            )
            assert res_clear.status == 202
            for _ in range(120):
                j = await plugin.job_store.get_job(j_webui.job_id)
                if j and j.status == "completed" and not plugin.job_runner.is_job_active(j_webui.job_id):
                    break
                await asyncio.sleep(0.05)
            j_cleared = await plugin.job_store.get_job(j_webui.job_id)
            assert j_cleared is not None
            assert j_cleared.storyboard.segments[0].delivery_cues == []

            # P2-2(R3): cancel_job concurrency race guard + zero duplicate cancelled SSE
            from asmr_companion.core.models import AsmrJob, RenderProgress

            runner = plugin.job_runner
            sb_race = AsmrStoryboard(
                title="并发竞态作品",
                segments=[AsmrSegment(index=0, text_spoken="测试。", pause_after_sec=0.2)],
            )
            j_race = await plugin.job_store.create_job(
                AsmrJob(
                    job_id="asmr_race_r3",
                    storyboard=sb_race,
                    status="rendering",
                    owner_id="admin_1",
                    session_umo="",
                )
            )
            # Simulate old task winding down while a brand-new restarted task takes over _tasks[job_id]
            new_task = asyncio.create_task(asyncio.sleep(10.0))
            race_cancel_ev = asyncio.Event()

            async def _old_worker() -> None:
                await race_cancel_ev.wait()
                runner._tasks[j_race.job_id] = new_task
                await plugin.job_store.update_job_progress(
                    j_race.job_id,
                    RenderProgress(
                        job_id=j_race.job_id,
                        stage="queued",
                        progress_percent=0.0,
                        message="restarted",
                    ),
                    status="queued",
                )

            old_task = asyncio.create_task(_old_worker())
            runner._tasks[j_race.job_id] = old_task
            runner._running_job_ids.add(j_race.job_id)
            runner._cancel_events[j_race.job_id] = race_cancel_ev
            try:
                res_race = await runner.cancel_job(j_race.job_id)
                assert res_race.status == "queued"
                db_after = await plugin.job_store.get_job(j_race.job_id)
                assert db_after is not None and db_after.status == "queued"
            finally:
                new_task.cancel()
                try:
                    await new_task
                except asyncio.CancelledError:
                    pass
                runner._running_job_ids.discard(j_race.job_id)
                runner._tasks.pop(j_race.job_id, None)
                runner._cancel_events.pop(j_race.job_id, None)

            # Duplicate cancelled SSE guard: when worker already transitioned DB to cancelled, cancel_job emits 0 extra SSE
            sb_dup = AsmrStoryboard(
                title="单次取消SSE作品",
                segments=[AsmrSegment(index=0, text_spoken="测试。", pause_after_sec=0.2)],
            )
            j_dup = await plugin.job_store.create_job(
                AsmrJob(
                    job_id="asmr_dup_sse_r3",
                    storyboard=sb_dup,
                    status="rendering",
                    owner_id="admin_1",
                    session_umo="",
                )
            )
            sse_events: list[tuple[str, dict]] = []
            orig_pub = runner._publish_sse
            runner._publish_sse = lambda jid, ev, data: (
                sse_events.append((ev, data)) if jid == j_dup.job_id else None,
                orig_pub(jid, ev, data),
            )[1]
            dup_cancel_ev = asyncio.Event()

            async def _worker_self_cancel() -> None:
                await dup_cancel_ev.wait()
                await plugin.job_store.cancel_job(j_dup.job_id, "任务已取消")
                runner._publish_sse(j_dup.job_id, "cancelled", {"stage": "cancelled"})
                runner._tasks.pop(j_dup.job_id, None)

            t_dup = asyncio.create_task(_worker_self_cancel())
            runner._tasks[j_dup.job_id] = t_dup
            runner._running_job_ids.add(j_dup.job_id)
            runner._cancel_events[j_dup.job_id] = dup_cancel_ev
            try:
                res_dup = await runner.cancel_job(j_dup.job_id)
                assert res_dup.status == "cancelled"
                cancelled_cnt = sum(1 for ev_name, _ in sse_events if ev_name == "cancelled")
                assert cancelled_cnt == 1, f"Expected exactly 1 cancelled SSE, got {cancelled_cnt}"
            finally:
                runner._publish_sse = orig_pub
                runner._running_job_ids.discard(j_dup.job_id)
                runner._cancel_events.pop(j_dup.job_id, None)
        finally:
            await plugin.terminate()

    asyncio.run(_run())
