"""Regression tests for KV-cache-safe completion delivery and catalog-first TTS lookup."""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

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
from asmr_companion.core.pipeline import write_pcm16_wav_sync


class _FastWavTts:
    def __init__(self, pid: str, out_dir: Path, *, ptype: str = "fishaudio_tts_api") -> None:
        self.id = pid
        self.provider_config = {"id": pid, "type": ptype}
        self._out_dir = out_dir
        self.calls: int = 0

    async def get_audio(self, text: str) -> str:
        _ = text
        self.calls += 1
        self._out_dir.mkdir(parents=True, exist_ok=True)
        wav_path = self._out_dir / f"{self.id}_{self.calls}.wav"
        n = int(48000 * 0.25)
        t = np.arange(n, dtype=np.float32) / 48000.0
        pcm = (0.18 * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)
        write_pcm16_wav_sync(wav_path, pcm, 48000)
        return str(wav_path)


def _mini_storyboard(title: str) -> AsmrStoryboard:
    return AsmrStoryboard(
        title=title,
        preset_id="sleep_whisper",
        language_pair="ja-zh",
        target_duration_min=0.5,
        segments=[
            AsmrSegment(
                index=0,
                text_spoken="おやすみ。",
                text_subtitle_primary="おやすみ。",
                text_subtitle_secondary="晚安。",
                pause_after_sec=0.2,
                pan_start_deg=-35.0,
                pan_end_deg=35.0,
                distance_m=0.22,
            )
        ],
        binaural=BinauralConfig(enabled=True, sample_rate=48000, crossfade_ms=50.0),
        soundscape=SoundscapeConfig(ambient_mix_percent=15.0, rain=0.2, seed=7),
        subtitle_style=SubtitleStyleConfig(mode="bilingual_jp_zh", burn_in=False, export_markdown=False),
        video=VideoRenderConfig(output_format="audio_only", bokeh_density=0),
    )


def test_boot_tts_lookup_avoids_get_provider_by_id_when_catalog_exists(
    tmp_path: Path,
) -> None:
    """When context exposes get_all_tts_providers(), missing/booting IDs must never trigger Core WARN."""

    async def _run() -> None:
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        await cfg_mgr.update_config(
            {
                "tts": {
                    "primary_tts_provider_id": "AlmoonDrama3",
                    "fallback_tts_provider_ids": ["SyuanDrama3", "fishaudio_drama3"],
                    "whisper_provider_id": "AlmoonDrama3",
                },
                "general": {
                    "script_llm_provider_id": "missing_script_llm",
                },
            }
        )

        get_by_id_calls: list[str] = []
        loaded_tts: list[Any] = []

        class BootRaceContext:
            def __init__(self) -> None:
                self.provider_manager = types.SimpleNamespace(inst_map={})

            def get_all_tts_providers(self) -> list[Any]:
                return list(loaded_tts)

            def get_all_providers(self) -> list[Any]:
                return []

            def get_provider_by_id(self, pid: str) -> Any | None:
                get_by_id_calls.append(pid)
                return None

            async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
                _ = umo
                return None

            async def get_using_provider_async(self, umo: str | None = None) -> Any | None:
                _ = umo
                return None

        ctx = BootRaceContext()
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=tmp_path / "tmp_dec")

        # 1. During startup before TTS providers load -> empty catalog, ZERO get_provider_by_id calls!
        assert adapter.list_providers() == []
        seg = AsmrSegment(index=0, text_spoken="おやすみ。", voice_style="whisper")
        assert await adapter.resolve_provider_chain(seg, session_umo="onebot_qq:FriendMessage:1") == []
        assert get_by_id_calls == [], f"Unexpected get_provider_by_id boot calls: {get_by_id_calls}"

        # 2. Once TTS providers finish loading (with SyuanDrama3 absent) -> exact configured order, ZERO WARN!
        p_fish = _FastWavTts("fishaudio_drama3", tmp_path / "tts")
        p_almoon = _FastWavTts("AlmoonDrama3", tmp_path / "tts")
        p_extra = _FastWavTts("EdgeBackup", tmp_path / "tts", ptype="edge_tts")
        loaded_tts.extend([p_extra, p_fish, p_almoon])

        listed = adapter.list_providers()
        assert [item["id"] for item in listed] == ["AlmoonDrama3", "fishaudio_drama3", "EdgeBackup"]
        assert listed[0]["is_primary"] is True
        assert listed[1]["is_fallback"] is True

        chain = await adapter.resolve_provider_chain(seg, session_umo="onebot_qq:FriendMessage:1")
        assert [pid for pid, _ in chain] == ["AlmoonDrama3", "fishaudio_drama3"]
        assert get_by_id_calls == [], f"Unexpected get_provider_by_id calls after load: {get_by_id_calls}"

        # 3. _invoke_script_llm also respects get_all_providers() catalog without calling get_provider_by_id!
        plugin = plugin_main.AsmrCompanionPlugin(
            context=ctx,
            config={"general": {"script_llm_provider_id": "missing_script_llm"}},
            data_dir=tmp_path / "plugin_data",
            start_embedded_server=False,
        )
        assert await plugin._invoke_script_llm("sys", "usr") == ""
        assert get_by_id_calls == []

        # 4. Minimal legacy context without get_all_tts_providers / provider_manager still falls back cleanly
        legacy_calls: list[str] = []

        class LegacyContext:
            def get_provider_by_id(self, pid: str) -> Any | None:
                legacy_calls.append(pid)
                return p_almoon if pid == "AlmoonDrama3" else None

        legacy_adapter = MultiTtsAdapter(LegacyContext(), cfg_mgr.get_config)
        legacy_listed = legacy_adapter.list_providers()
        assert [item["id"] for item in legacy_listed] == ["AlmoonDrama3"]
        assert "AlmoonDrama3" in legacy_calls

    asyncio.run(_run())


def test_completion_delivery_avoids_synthetic_wakeup_and_records_afterglow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completing a job delivers media + CEP afterglow cleanly with ZERO wake_main_agent calls."""

    async def _run() -> None:
        workspace = tmp_path / "workspace"
        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        tts_prov = _FastWavTts("AlmoonDrama3", tmp_path / "tts")

        afterglow_records: list[dict[str, Any]] = []

        class FakeCepHost:
            def is_live(self) -> bool:
                return True

            def register_extension(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                return {"ok": True, "extension_token": "tok_ext"}

            def get_extension_target(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                return {
                    "ok": True,
                    "user_id": "100001",
                    "role_id": "companion_role",
                    "window_id": "win_priv",
                    "authorization_version": "v1",
                    "capabilities": [
                        "role_identity.read",
                        "activity_lease.manage",
                        "afterglow.record",
                    ],
                }

            def record_external_afterglow(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                afterglow_records.append({"args": args, **kwargs})
                return {"ok": True}

            def unregister_extension(self, *args: Any, **kwargs: Any) -> None:
                pass

        class FakeContext:
            def __init__(self) -> None:
                self.sent: list[tuple[str, Any]] = []

            def get_all_tts_providers(self) -> list[Any]:
                return [tts_prov]

            def get_platform_inst(self, pid: str) -> Any | None:
                return object() if pid == "onebot_qq" else None

            async def send_message(self, umo: str, chain: Any) -> bool:
                self.sent.append((umo, chain))
                return True

        # Trap wake_main_agent so any regression immediately fails this test
        wakeup_invocations: list[dict[str, Any]] = []
        fake_wakeup_mod = types.ModuleType("astrbot.core.agent_wakeup")

        async def _trap_wake(ctx: Any, **kwargs: Any) -> None:
            wakeup_invocations.append({"ctx": ctx, **kwargs})

        fake_wakeup_mod.wake_main_agent = _trap_wake  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "astrbot.core.agent_wakeup", fake_wakeup_mod)

        ctx = FakeContext()
        adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        assert cep.bind(FakeCepHost()) is True

        runner = AsmrJobRunner(workspace, store, adapter, cfg_mgr, cep_bridge=cep, context=ctx)
        try:
            # A. auto_deliver=True: sends media directly, writes CEP afterglow (delivered=True), ZERO wakeup
            job1 = await runner.submit_storyboard(
                _mini_storyboard("冬夜暖怀"),
                owner_id="100001",
                session_umo="onebot_qq:FriendMessage:100001",
                auto_deliver=True,
            )
            task1 = runner._tasks.get(job1.job_id)
            if task1 is not None:
                await task1

            done1 = await store.get_job(job1.job_id)
            assert done1 is not None and done1.status == "completed"
            assert wakeup_invocations == [], "Must NEVER dispatch synthetic AgentWakeupEvent!"
            assert len(ctx.sent) == 1  # audio file only, no extra system banner
            assert len(afterglow_records) == 1
            assert afterglow_records[0]["metadata"]["delivered"] is True

            # B. auto_deliver=False with session_umo: sends direct plain gallery notice, ZERO wakeup
            ctx.sent.clear()
            job2 = await runner.submit_storyboard(
                _mini_storyboard("仅存画廊测试"),
                owner_id="100001",
                session_umo="onebot_qq:FriendMessage:100001",
                auto_deliver=False,
            )
            task2 = runner._tasks.get(job2.job_id)
            if task2 is not None:
                await task2

            done2 = await store.get_job(job2.job_id)
            assert done2 is not None and done2.status == "completed"
            assert wakeup_invocations == [], "Must NEVER dispatch synthetic AgentWakeupEvent!"
            assert len(ctx.sent) == 1
            assert "仅存画廊测试" in str(ctx.sent[0][1])
            assert len(afterglow_records) == 2
            assert afterglow_records[1]["metadata"]["delivered"] is False
        finally:
            await runner.shutdown()
            cep.detach(mark_terminated=True)

    asyncio.run(_run())
