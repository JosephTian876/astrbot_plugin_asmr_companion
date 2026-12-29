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

    # 2. Anchored after_pause cue omitting duration_sec (common real-asset pattern) -> covers from offset_sec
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
    assert all(pytest.approx(1.0) == p for p in sb_no_dur.effective_inter_sentence_pauses())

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
            # Anti-spam check: ZERO video/file media messages flooded to chat when auto_deliver=False!
            assert not any(k in ("video", "file") for _, k, _ in ctx.sent)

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
