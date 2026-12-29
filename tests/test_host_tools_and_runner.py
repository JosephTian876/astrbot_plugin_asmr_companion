"""Host integration tests for Multi-TTS failover, Async JobRunner, Delivery, Wakeup & 4 LLM Tools."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import main as plugin_main
from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.astrbot_host.job_runner import (
    AsmrJobRunner,
    JobConflictError,
)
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
from asmr_companion.core.pipeline import write_pcm16_wav_sync
from asmr_companion.core.video_renderer import encode_standalone_audio

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_wav_file(path: Path, freq_hz: float = 220.0, duration_sec: float = 0.30, sr: int = 24000) -> Path:
    t = np.arange(int(sr * duration_sec), dtype=np.float32) / float(sr)
    audio = 0.25 * np.sin(2.0 * np.pi * freq_hz * t).astype(np.float32)
    write_pcm16_wav_sync(path, audio, sr)
    return path


class FailingTtsProvider:
    def __init__(self, pid: str, *, mode: str = "error") -> None:
        self.id = pid
        self.mode = mode
        self.provider_config = {"id": pid, "type": "fishaudio_tts_api", "api_key": "sk-secret-key-xyz"}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        if self.mode == "timeout":
            await asyncio.sleep(60.0)
        raise RuntimeError(f"upstream_502_for_{self.id}")


class WorkingTtsProvider:
    def __init__(
        self,
        pid: str,
        out_dir: Path,
        *,
        sr: int = 24000,
        delay_sec: float = 0.0,
        encode_m4a: bool = False,
    ) -> None:
        self.id = pid
        self.out_dir = out_dir
        self.sr = sr
        self.delay_sec = delay_sec
        self.encode_m4a = encode_m4a
        self.provider_config = {"id": pid, "type": "fishaudio_tts_api", "api_key": "sk-another-secret"}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)
        wav_p = _make_wav_file(
            self.out_dir / f"{self.id}_{len(self.calls)}.wav",
            freq_hz=260.0 + len(self.calls) * 20.0,
            duration_sec=0.30,
            sr=self.sr,
        )
        if self.encode_m4a:
            m4a_p = self.out_dir / f"{self.id}_{len(self.calls)}.m4a"
            await encode_standalone_audio(wav_p, m4a_p, bitrate_kbps=128, sample_rate=48000)
            return str(m4a_p)
        return str(wav_p)


class StubContext:
    def __init__(
        self,
        providers: dict[str, Any],
        default_tts: Any | None = None,
        *,
        fail_video_send: bool = False,
    ) -> None:
        self._providers = dict(providers)
        self._default_tts = default_tts
        self.fail_video_send = fail_video_send
        self.sent: list[tuple[str, Any]] = []
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        return self._providers.get(pid)

    def get_all_tts_providers(self) -> list[Any]:
        return list(self._providers.values())

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._default_tts

    def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered_web_apis.append((route, handler, list(methods), desc))

    async def send_message(self, umo: str, chain: Any) -> bool:
        # Detect Video component (either real AstrBot MessageChain or fallback dict)
        is_video = False
        if isinstance(chain, dict) and chain.get("type") == "video":
            is_video = True
        elif hasattr(chain, "chain"):
            for comp in getattr(chain, "chain", ()):
                if type(comp).__name__ == "Video":
                    is_video = True
        if is_video and self.fail_video_send:
            raise RuntimeError("video_upload_rejected_by_platform")
        self.sent.append((umo, chain))
        return True


def _make_two_seg_storyboard(title: str = "双镜测试", output_format: str = "audio_only") -> AsmrStoryboard:
    return AsmrStoryboard(
        title=title,
        preset_id="sleep_whisper",
        language_pair="ja-zh",
        target_duration_min=1.0,
        segments=[
            AsmrSegment(
                index=0,
                text_spoken="ねえ、おやすみ。",
                text_subtitle_primary="ねえ、おやすみ。",
                text_subtitle_secondary="呐，晚安。",
                pause_after_sec=0.2,
                pan_start_deg=-60.0,
                pan_end_deg=-20.0,
                distance_m=0.22,
            ),
            AsmrSegment(
                index=1,
                text_spoken="いい夢を見てね。",
                text_subtitle_primary="いい夢を見てね。",
                text_subtitle_secondary="祝你做个好梦。",
                pause_after_sec=0.2,
                pan_start_deg=15.0,
                pan_end_deg=60.0,
                distance_m=0.20,
            ),
        ],
        binaural=BinauralConfig(enabled=True, sample_rate=48000, crossfade_ms=60.0),
        soundscape=SoundscapeConfig(ambient_mix_percent=22.0, rain=0.25, seed=11),
        subtitle_style=SubtitleStyleConfig(mode="bilingual_jp_zh", burn_in=False, export_markdown=True),
        video=VideoRenderConfig(output_format=output_format, resolution="480p", fps=15, bokeh_density=0),
    )


def test_multi_tts_primary_to_fallback_and_ffmpeg_decode(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "tts": {
                    "primary_tts_provider_id": "AlmoonDrama3",
                    "fallback_tts_provider_ids": ["SyuanDrama3"],
                    "tts_idle_timeout_sec": 5,
                }
            }
        )

        primary = FailingTtsProvider("AlmoonDrama3", mode="error")
        fallback = WorkingTtsProvider("SyuanDrama3", tmp_path / "tts_m4a", sr=24000, encode_m4a=True)
        (tmp_path / "tts_m4a").mkdir(parents=True, exist_ok=True)
        default_p = WorkingTtsProvider("DefaultVoice", tmp_path / "tts_def", sr=48000)
        (tmp_path / "tts_def").mkdir(parents=True, exist_ok=True)

        ctx = StubContext(
            {"AlmoonDrama3": primary, "SyuanDrama3": fallback},
            default_tts=default_p,
        )
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=tmp_path / "tmp_dec")

        # Verify list_providers never exposes secrets
        listed = adapter.list_providers()
        assert [p["id"] for p in listed] == ["AlmoonDrama3", "SyuanDrama3"]
        assert "sk-secret" not in json.dumps(listed)

        failovers: list[tuple[str, str, str]] = []
        seg = AsmrSegment(index=0, text_spoken="おやすみ。")
        synth = await adapter.synthesize_segment(
            seg,
            attempt=1,
            on_failover=lambda a, b, err: failovers.append((a, b, err)),
        )
        assert synth.provider_id == "SyuanDrama3"
        assert synth.sample_rate == 48000
        assert synth.samples is not None
        assert synth.samples.ndim == 1
        assert synth.samples.dtype == np.float32
        assert synth.samples.size > 4800
        assert len(primary.calls) == 1
        assert len(fallback.calls) == 1
        assert failovers == [("AlmoonDrama3", "SyuanDrama3", "RuntimeError")]

        # Now fail BOTH primary and fallback -> must cascade to default session TTS!
        ctx2 = StubContext(
            {
                "AlmoonDrama3": FailingTtsProvider("AlmoonDrama3"),
                "SyuanDrama3": FailingTtsProvider("SyuanDrama3"),
            },
            default_tts=default_p,
        )
        adapter2 = MultiTtsAdapter(ctx2, cfg_mgr.get_config, temp_dir=tmp_path / "tmp_dec2")
        synth2 = await adapter2.synthesize_segment(seg, attempt=1, session_umo="aiocqhttp:FriendMessage:1")
        assert synth2.provider_id == "DefaultVoice"
        assert synth2.sample_rate == 48000

    asyncio.run(_run())


def test_job_runner_concurrency_rerecord_cancellation_and_delivery_fallback(tmp_path: Path) -> None:
    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        # Default deliver_progress_notices is False to protect chat immersion; enable explicitly below
        assert cfg_mgr.get_value("video_delivery.deliver_progress_notices") is False
        await cfg_mgr.update_config(
            {
                "performance": {"max_concurrent_jobs": 1, "tts_concurrency": 2},
                "video_delivery": {
                    "auto_deliver_chat": True,
                    "deliver_progress_notices": True,
                    "max_chat_file_mb": 100,
                },
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        tts_prov = WorkingTtsProvider("VoiceMain", tts_dir, sr=48000, delay_sec=0.05)
        ctx = StubContext({"VoiceMain": tts_prov}, default_tts=tts_prov, fail_video_send=True)
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)

        try:
            # 1. Submit an MP4 job with auto_deliver=True -> video send fails, gracefully falls back to File + .md!
            sb_mp4 = _make_two_seg_storyboard("交付回退测试", output_format="mp4")
            job1 = await runner.submit_storyboard(
                sb_mp4,
                owner_id="user_42",
                session_umo="aiocqhttp:FriendMessage:42",
                auto_deliver=True,
            )
            assert job1.status == "queued"

            # Wait for completion including post-render auto-delivery task finish
            for _ in range(150):
                cur = await store.get_job(job1.job_id)
                if (
                    cur
                    and cur.status in ("completed", "failed", "cancelled")
                    and not runner.is_job_active(job1.job_id)
                ):
                    break
                await asyncio.sleep(0.1)

            done1 = await store.get_job(job1.job_id)
            assert done1 is not None
            assert done1.status == "completed", done1.error
            assert "mp4" in done1.outputs and Path(done1.outputs["mp4"]).is_file()
            assert "md" in done1.outputs and Path(done1.outputs["md"]).is_file()
            # Video rejected -> File(.mp4) fallback + File(.md) = 2 file messages (+ 2 stage notices)
            def _msg_kind(chain: Any) -> str:
                if isinstance(chain, dict):
                    return str(chain.get("type") or "")
                comps = getattr(chain, "chain", None)
                if isinstance(comps, list) and comps:
                    return type(comps[0]).__name__.lower()
                return type(chain).__name__.lower()

            file_msgs = [m for m in ctx.sent if _msg_kind(m[1]) == "file"]
            plain_msgs = [m for m in ctx.sent if _msg_kind(m[1]) == "plain"]
            assert len(file_msgs) == 2
            assert len(plain_msgs) == 2

            # 2. Single-segment re-record reuses SHA-256 checkpoint for segment 0!
            tts_calls_before = len(tts_prov.calls)
            rr_job = await runner.rerecord_segment(
                job1.job_id,
                1,
                text_spoken="朝までそばにいるよ。",
                text_subtitle_secondary="我会一直陪在你身边直到天亮。",
                pan_start_deg=-40.0,
                pan_end_deg=40.0,
            )
            assert rr_job.status == "queued"
            for _ in range(150):
                cur = await store.get_job(job1.job_id)
                if cur and cur.status in ("completed", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)

            done_rr = await store.get_job(job1.job_id)
            assert done_rr is not None and done_rr.status == "completed"
            assert done_rr.metrics["segments_reused"] == 1
            assert done_rr.metrics["segments_synthesized"] == 1
            assert len(tts_prov.calls) == tts_calls_before + 1

            # 3. Cancellation of a slow job transitions cleanly to cancelled
            slow_prov = WorkingTtsProvider("SlowVoice", tts_dir, sr=48000, delay_sec=3.0)
            ctx_slow = StubContext({"SlowVoice": slow_prov}, default_tts=slow_prov)
            runner_slow = AsmrJobRunner(
                workspace,
                store,
                MultiTtsAdapter(ctx_slow, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp2"),
                cfg_mgr,
                cep_bridge=cep,
                context=ctx_slow,
            )
            slow_job = await runner_slow.submit_storyboard(
                _make_two_seg_storyboard("取消测试", output_format="audio_only"),
                auto_deliver=False,
            )
            await asyncio.sleep(0.15)
            # Active job cannot be deleted before cancel (409 Conflict)
            with pytest.raises(JobConflictError):
                await runner_slow.delete_job(slow_job.job_id)

            cancelled = await runner_slow.cancel_job(slow_job.job_id)
            assert cancelled.status == "cancelled"

            # 4. Concurrency cap (max_concurrent_jobs=1) serializes two concurrent jobs cleanly
            peak_active = 0
            cur_active = 0

            class ConcurrencyProbeTts:
                id = "ConcVoice"
                provider_config = {"id": "ConcVoice", "type": "mock"}

                async def get_audio(self, text: str) -> str:
                    nonlocal peak_active, cur_active
                    _ = text
                    cur_active += 1
                    peak_active = max(peak_active, cur_active)
                    try:
                        await asyncio.sleep(0.15)
                        return str(_make_wav_file(tts_dir / f"conc_{peak_active}_{id(text)}.wav", sr=48000))
                    finally:
                        cur_active -= 1

            conc_tts = ConcurrencyProbeTts()
            ctx_conc = StubContext({"ConcVoice": conc_tts}, default_tts=conc_tts)
            await cfg_mgr.update_config({"performance": {"max_concurrent_jobs": 1, "tts_concurrency": 1}})
            runner_conc = AsmrJobRunner(
                workspace,
                store,
                MultiTtsAdapter(ctx_conc, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp3"),
                cfg_mgr,
                cep_bridge=cep,
                context=ctx_conc,
            )
            single_sb_a = AsmrStoryboard(
                title="并发A",
                segments=[AsmrSegment(index=0, text_spoken="并发测试甲。", pause_after_sec=0.1)],
                video=VideoRenderConfig(output_format="audio_only", resolution="480p", fps=15, bokeh_density=0),
                subtitle_style=SubtitleStyleConfig(burn_in=False),
            )
            single_sb_b = AsmrStoryboard(
                title="并发B",
                segments=[AsmrSegment(index=0, text_spoken="并发测试乙。", pause_after_sec=0.1)],
                video=VideoRenderConfig(output_format="audio_only", resolution="480p", fps=15, bokeh_density=0),
                subtitle_style=SubtitleStyleConfig(burn_in=False),
            )
            ja = await runner_conc.submit_storyboard(single_sb_a, auto_deliver=False)
            jb = await runner_conc.submit_storyboard(single_sb_b, auto_deliver=False)
            for _ in range(150):
                sa = await store.get_job(ja.job_id)
                sb = await store.get_job(jb.job_id)
                if sa and sb and sa.status == "completed" and sb.status == "completed":
                    break
                await asyncio.sleep(0.05)
            assert peak_active == 1
            await runner_conc.shutdown()

            # 5. Oversize file exceeds max_chat_file_mb -> graceful gallery-only fallback
            await cfg_mgr.update_config({"video_delivery": {"max_chat_file_mb": 10}})
            big_file = workspace / "jobs" / done1.job_id / "oversized.wav"
            big_file.write_bytes(b"\x00" * (11 * 1024 * 1024))
            await store.complete_job(done1.job_id, {**done1.outputs, "wav": str(big_file)}, done1.metrics)
            over_receipt = await runner.deliver_job(done1.job_id, media_kind="wav")
            assert over_receipt["delivered"] is False
            assert over_receipt["fallback_gallery_only"] is True
            big_file.unlink(missing_ok=True)

            await runner_slow.shutdown()
        finally:
            await runner.shutdown()

    asyncio.run(_run())


def test_wakeup_safe_across_astrbot_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify completion notification never dispatches synthetic wake_main_agent (KV-cache safe)."""
    import sys
    import types

    async def _run() -> None:
        workspace = tmp_path / "workspace"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        class WakeupContext:
            def __init__(self, has_platform: bool) -> None:
                self.has_platform = has_platform
                self.sent: list[tuple[str, Any]] = []

            def get_platform_inst(self, pid: str) -> Any | None:
                return object() if self.has_platform and pid == "aiocqhttp" else None

            async def send_message(self, umo: str, chain: Any) -> bool:
                self.sent.append((umo, chain))
                return True

        sb = _make_two_seg_storyboard("唤醒测试")
        job = await store.create_job(
            await _build_completed_job(sb, "aiocqhttp:FriendMessage:999")
        )
        tts_adapter = MultiTtsAdapter(None, cfg_mgr.get_config)

        # Install a trap wake_main_agent module: completion must emit ZERO synthetic AgentWakeupEvent calls!
        wakeup_calls: list[dict[str, Any]] = []
        fake_wakeup_mod = types.ModuleType("astrbot.core.agent_wakeup")

        async def _fake_wake(ctx: Any, **kwargs: Any) -> None:
            wakeup_calls.append({"ctx": ctx, **kwargs})

        fake_wakeup_mod.wake_main_agent = _fake_wake  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "astrbot.core.agent_wakeup", fake_wakeup_mod)

        # Case A: Media already delivered -> never calls wake_main_agent and sends no duplicate text banner
        ctx_ok = WakeupContext(True)
        runner_ok = AsmrJobRunner(workspace, store, tts_adapter, cfg_mgr, context=ctx_ok)
        assert await runner_ok._fire_completion_wakeup(job, {"delivered": True}) is False
        assert wakeup_calls == []
        assert ctx_ok.sent == []

        # Case B: Gallery fallback notice already sent -> never duplicates plain notice
        assert (
            await runner_ok._fire_completion_wakeup(
                job, {"delivered": False, "fallback_gallery_only": True}
            )
            is False
        )
        assert wakeup_calls == []
        assert ctx_ok.sent == []

        # Case C: No artifact or fallback sent yet (e.g. auto_deliver=False) -> direct plain notice, zero LLM wakeup
        assert await runner_ok._fire_completion_wakeup(job, None) is True
        assert wakeup_calls == []
        assert len(ctx_ok.sent) == 1
        assert ctx_ok.sent[0][0] == "aiocqhttp:FriendMessage:999"
        assert "唤醒测试" in str(ctx_ok.sent[0][1])

        # Case D: Platform missing -> safely returns False without raising or sending
        ctx_no_plat = WakeupContext(False)
        runner_no_plat = AsmrJobRunner(workspace, store, tts_adapter, cfg_mgr, context=ctx_no_plat)
        assert await runner_no_plat._fire_completion_wakeup(job, None) is False
        assert wakeup_calls == []
        assert ctx_no_plat.sent == []

    async def _build_completed_job(sb: AsmrStoryboard, umo: str) -> Any:
        from asmr_companion.core.models import AsmrJob as _AsmrJob

        return _AsmrJob(
            job_id="asmr_wakeup_1",
            storyboard=sb,
            status="completed",
            session_umo=umo,
            metrics={"duration_sec": 30.0},
        )

    asyncio.run(_run())


def test_plugin_entry_lifecycle_and_four_llm_tools(tmp_path: Path) -> None:
    async def _run() -> None:
        tts_dir = tmp_path / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        prov = WorkingTtsProvider("DramaPrimary", tts_dir, sr=48000)
        ctx = StubContext({"DramaPrimary": prov}, default_tts=prov)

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
        assert plugin.web_server.bound_port is not None
        assert len(ctx.registered_web_apis) >= 24

        event = type(
            "FakeEvent",
            (),
            {
                "unified_msg_origin": "aiocqhttp:FriendMessage:8888",
                "get_sender_id": lambda self: "user_8888",
            },
        )()

        try:
            # Tool 1: asmr_list_presets
            presets_res = json.loads(await plugin.asmr_list_presets(event))
            assert presets_res["ok"] is True
            assert len(presets_res["presets"]) == 4
            assert presets_res["tts_providers"][0]["id"] == "DramaPrimary"

            # Tool 2: asmr_create_video (returns immediately with job_id)
            segs_json = json.dumps(
                [
                    {
                        "text_spoken": "ねえ、今日もがんばったね。",
                        "text_subtitle_primary": "ねえ、今日もがんばったね。",
                        "text_subtitle_secondary": "呐，今天也很努力呢。",
                        "pause_after_sec": 0.2,
                        "pan_start_deg": -50.0,
                        "pan_end_deg": 30.0,
                        "distance_m": 0.22,
                    }
                ],
                ensure_ascii=False,
            )
            create_res = json.loads(
                await plugin.asmr_create_video(
                    event,
                    title="星光哄睡测试",
                    segments_json=segs_json,
                    preset_id="sleep_whisper",
                    auto_deliver=False,
                )
            )
            assert create_res["ok"] is True
            job_id = create_res["job_id"]
            assert create_res["status"] == "queued"

            # Tool 3: asmr_job_status
            for _ in range(150):
                st = json.loads(await plugin.asmr_job_status(event, job_id=job_id))
                assert st["ok"] is True
                if st["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.1)
            assert st["status"] == "completed"

            # List recent jobs when job_id omitted
            recent = json.loads(await plugin.asmr_job_status(event))
            assert recent["ok"] is True
            assert any(j["job_id"] == job_id for j in recent["jobs"])

            # Tool 4: asmr_rerecord_segment
            rr = json.loads(
                await plugin.asmr_rerecord_segment(
                    event,
                    job_id=job_id,
                    segment_index=0,
                    pan_start_deg=-70.0,
                    pan_end_deg=70.0,
                    force_new_take=True,
                )
            )
            assert rr["ok"] is True
            assert rr["segment_index"] == 0
        finally:
            await plugin.terminate()
            assert plugin.web_server.bound_port is None

    asyncio.run(_run())


def test_main_py_and_host_modules_pass_store_ast_compliance() -> None:
    """Extend AST compliance verification to cover main.py as well as all astrbot_host modules."""
    from tests.test_store_compliance_ast import _find_blocking_calls_in_async_fn

    targets = [REPO_ROOT / "main.py", *(REPO_ROOT / "asmr_companion" / "astrbot_host").glob("*.py")]
    for path in targets:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] != "logging", f"{rel}:L{node.lineno} import logging"
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "logging", f"{rel}:L{node.lineno} from logging"
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                assert node.value.id != "logging", f"{rel}:L{node.lineno} logging.*"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print", f"{rel}:L{node.lineno} print()"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "__del__", f"{rel}:L{node.lineno} __del__"
            if isinstance(node, ast.AsyncFunctionDef):
                blocking = _find_blocking_calls_in_async_fn(node)
                assert not blocking, f"{rel} async def {node.name} blocking I/O: {blocking}"
