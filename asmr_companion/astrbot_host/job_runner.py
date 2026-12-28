"""Asynchronous ASMR render queue, chat delivery, native wakeup & SSE fan-out.

Manages background render jobs honoring dynamic ``max_concurrent_jobs`` (1..8),
wires ``AsmrRenderPipeline`` + ``AsmrJobStore`` + ``MultiTtsAdapter`` +
``AsmrCepBridge`` (cover generation, activity lease + heartbeat, afterglow),
delivers completed artifacts to AstrBot chat sessions with clean fallback, and
streams real-time ``RenderProgress`` updates to SSE subscribers.

ZERO stdlib logging, ZERO print(), ZERO __del__, ZERO blocking sync I/O inside async def.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from PIL import Image

from ._log import logger
from .cep_bridge import PLUGIN_ID, AsmrCepBridge
from .config_manager import (
    AsmrConfigManager,
    apply_plugin_config_to_storyboard,
    build_configs_from_plugin_and_preset,
    build_pipeline_options,
)
from .tts_adapter import MultiTtsAdapter
from ..core.job_store import AsmrJobStore, write_json_atomic_sync
from ..core.models import (
    VISUAL_THEMES,
    AsmrJob,
    AsmrSegment,
    AsmrStoryboard,
    RenderProgress,
    VideoRenderConfig,
    get_preset,
)
from ..core.pipeline import AsmrRenderPipeline, SynthesizedAudio
from ..core.sound_assets import SoundAssetLibrary
from ..core.video_renderer import is_unc_path, rerender_video_with_cover

LlmScripter = Callable[[str, str], Awaitable[str]]
MessageSender = Callable[[str, Any], Awaitable[bool]]


class JobNotFoundError(KeyError):
    """Raised when a requested job_id does not exist."""


class JobConflictError(RuntimeError):
    """Raised when an operation conflicts with an actively running job."""


class PluginDisabledError(RuntimeError):
    """Raised when general.enabled is False."""


class SseLimitExceededError(RuntimeError):
    """Raised when concurrent SSE subscriber limits are reached."""


MAX_SSE_PER_JOB = 8
MAX_SSE_GLOBAL = 64
MAX_CUSTOM_COVER_BYTES = 20 * 1024 * 1024  # 20 MB


def _detect_image_magic_ext(data: bytes) -> str:
    """Strictly verify PNG / JPEG / WebP magic bytes and return canonical extension."""
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def _validate_and_stage_custom_cover_sync(
    job_dir: Path,
    *,
    custom_cover_path: str = "",
    custom_cover_bytes: bytes | None = None,
    max_bytes: int = MAX_CUSTOM_COVER_BYTES,
) -> Path:
    """Validate PNG/JPEG/WebP magic bytes & Pillow decode and atomically stage into job_dir."""
    raw_bytes: bytes
    if custom_cover_bytes is not None:
        raw_bytes = bytes(custom_cover_bytes)
        if not raw_bytes:
            raise ValueError("上传的封面图片为空")
        if len(raw_bytes) > max_bytes:
            raise ValueError(f"封面图片体积超过上限 ({max_bytes // (1024 * 1024)} MB)")
    else:
        raw_path = str(custom_cover_path or "").strip()
        if not raw_path:
            raise ValueError("自定义封面模式必须提供封面图片路径或上传图片")
        if any(c in raw_path for c in ("\x00", "\r", "\n")) or is_unc_path(raw_path):
            raise ValueError("封面图片路径包含非法字符或 UNC 网络路径")
        p_in = Path(raw_path)
        if ".." in p_in.parts:
            raise ValueError("封面图片路径不允许包含路径穿越片段 (..)")
        if not p_in.is_file():
            raise ValueError(f"封面图片文件不存在: {raw_path}")
        size = int(p_in.stat().st_size)
        if size <= 0:
            raise ValueError("封面图片文件为空")
        if size > max_bytes:
            raise ValueError(f"封面图片体积超过上限 ({max_bytes // (1024 * 1024)} MB)")
        raw_bytes = p_in.read_bytes()

    ext = _detect_image_magic_ext(raw_bytes)
    if not ext:
        raise ValueError("仅支持有效的 PNG / JPEG / WebP 图片（文件头魔数校验未通过）")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
    except Exception as exc:
        raise ValueError(f"封面图片损坏或无法解码: {type(exc).__name__}") from exc

    job_dir.mkdir(parents=True, exist_ok=True)
    dst = job_dir / f"custom_cover{ext}"
    tmp = job_dir / f".custom_cover_{os.getpid()}_{time.time_ns()}{ext}.tmp"
    try:
        tmp.write_bytes(raw_bytes)
        os.replace(str(tmp), str(dst))
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    return dst


def _resolve_existing_media_sources_sync(
    job_dir: Path,
    outputs: Mapping[str, Any],
) -> dict[str, str]:
    """Locate existing mastered audio/mp4/ass files on disk for cover-only remux."""
    def _first_existing(*candidates: str | Path | None) -> str:
        for cand in candidates:
            if not cand:
                continue
            p = Path(cand)
            if p.is_file() and p.stat().st_size > 0:
                return str(p)
        return ""

    mp4_p = _first_existing(outputs.get("mp4"), job_dir / "output.mp4")
    m4a_p = _first_existing(outputs.get("m4a"), job_dir / "output.m4a")
    wav_p = _first_existing(outputs.get("wav"), job_dir / "master.wav")
    ass_p = _first_existing(outputs.get("ass"), job_dir / "subtitles.ass")
    return {
        "mp4": mp4_p,
        "m4a": m4a_p,
        "wav": wav_p,
        "ass": ass_p,
        "audio_source": mp4_p or m4a_p or wav_p,
    }


def _stat_file_sync(path: str | Path) -> tuple[bool, int]:
    p = Path(path)
    if not p.is_file():
        return False, 0
    try:
        return True, int(p.stat().st_size)
    except OSError:
        return False, 0


def _sanitize_filename(title: str, fallback: str = "asmr_companion") -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", str(title or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")
    return (cleaned[:64] or fallback)


def _extract_json_array_or_object(raw_text: str) -> Any:
    text = str(raw_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("[", "]"), ("{", "}")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None


def _build_astrbot_video_chain(video_path: str) -> Any:
    try:
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import Video

        return MessageChain([Video.fromFileSystem(video_path)])
    except Exception:
        return {"type": "video", "path": video_path}


def _build_astrbot_file_chain(file_path: str, filename: str) -> Any:
    try:
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import File

        return MessageChain([File(name=filename, file=file_path)])
    except Exception:
        return {"type": "file", "name": filename, "path": file_path}


def _build_astrbot_plain_chain(text: str) -> Any:
    try:
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import Plain

        return MessageChain([Plain(text)])
    except Exception:
        return {"type": "plain", "text": text}


class AsmrJobRunner:
    """Concurrent background render queue with CEP, delivery, wakeup & SSE fan-out."""

    def __init__(
        self,
        workspace_dir: str | Path,
        job_store: AsmrJobStore,
        tts_adapter: MultiTtsAdapter,
        config_manager: AsmrConfigManager,
        *,
        sound_library: SoundAssetLibrary | None = None,
        cep_bridge: AsmrCepBridge | None = None,
        context: Any | None = None,
        llm_scripter: LlmScripter | None = None,
        message_sender: MessageSender | None = None,
        lease_heartbeat_sec: float = 120.0,
        max_sse_per_job: int = MAX_SSE_PER_JOB,
        max_sse_global: int = MAX_SSE_GLOBAL,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.job_store = job_store
        self.tts_adapter = tts_adapter
        self.config_manager = config_manager
        self.sound_library = sound_library or SoundAssetLibrary(
            self.workspace_dir / "sound_library"
        )
        self.cep_bridge = cep_bridge
        self.context = context
        self.llm_scripter = llm_scripter
        self._message_sender = message_sender
        self._lease_heartbeat_sec = max(5.0, float(lease_heartbeat_sec))
        self._max_sse_per_job = max(1, int(max_sse_per_job))
        self._max_sse_global = max(1, int(max_sse_global))

        self._slot_cond = asyncio.Condition()
        self._running_job_ids: set[str] = set()
        self._reserved_job_ids: set[str] = set()
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._sse_subscribers: dict[str, set[asyncio.Queue[tuple[str, dict[str, Any]] | None]]] = {}
        self._shutdown = False

    def _max_concurrency(self) -> int:
        cfg = self.config_manager.get_config()
        raw = cfg.get("performance", {}).get("max_concurrent_jobs", 2)
        try:
            return max(1, min(8, int(raw)))
        except (TypeError, ValueError):
            return 2

    def active_job_ids(self) -> list[str]:
        return sorted(self._tasks.keys())

    def active_job_count(self) -> int:
        return len(self._running_job_ids)

    def queued_or_active_count(self) -> int:
        return len(self._tasks)

    def is_job_active(self, job_id: str) -> bool:
        if job_id in self._reserved_job_ids:
            return True
        task = self._tasks.get(job_id)
        return task is not None and not task.done()

    async def notify_config_updated(self) -> None:
        """Wake waiting queued jobs if max_concurrent_jobs was raised at runtime."""
        async with self._slot_cond:
            self._slot_cond.notify_all()

    # ------------------------------------------------------------- SSE Fan-out
    def subscribe_events(self, job_id: str) -> asyncio.Queue[tuple[str, dict[str, Any]] | None]:
        total_subs = sum(len(s) for s in self._sse_subscribers.values())
        if total_subs >= self._max_sse_global:
            raise SseLimitExceededError(
                f"SSE 实时进度连接已达全局上限 ({self._max_sse_global})，请稍后重试"
            )
        job_subs = len(self._sse_subscribers.get(job_id, ()))
        if job_subs >= self._max_sse_per_job:
            raise SseLimitExceededError(
                f"任务 {job_id} 的 SSE 订阅数已达上限 ({self._max_sse_per_job})"
            )
        q: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue(maxsize=128)
        self._sse_subscribers.setdefault(job_id, set()).add(q)
        return q

    def unsubscribe_events(
        self,
        job_id: str,
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None],
    ) -> None:
        bucket = self._sse_subscribers.get(job_id)
        if not bucket:
            return
        bucket.discard(queue)
        if not bucket:
            self._sse_subscribers.pop(job_id, None)

    def _publish_sse(self, job_id: str, event_name: str, payload: dict[str, Any]) -> None:
        bucket = self._sse_subscribers.get(job_id)
        if not bucket:
            return
        for q in list(bucket):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait((event_name, dict(payload)))
            except asyncio.QueueFull:
                pass

    # ---------------------------------------------------------- Job Submission
    async def submit_storyboard(
        self,
        storyboard: AsmrStoryboard | Mapping[str, Any],
        *,
        owner_id: str = "",
        session_umo: str = "",
        auto_deliver: bool | None = None,
        job_id: str | None = None,
        _pre_reserved: bool = False,
    ) -> AsmrJob:
        """Persist a storyboard job immediately and enqueue background rendering."""
        cfg = self.config_manager.get_config()
        if not bool(cfg.get("general", {}).get("enabled", True)):
            raise PluginDisabledError("陪伴ASMR 工坊当前已在配置中暂停，请先开启总开关。")
        if self._shutdown:
            raise RuntimeError("ASMR job runner is shutting down")

        # Atomically reserve target job_id synchronously before any await (prevents TOCTOU race)
        own_reservation = False
        if job_id and not _pre_reserved:
            if self.is_job_active(job_id):
                raise JobConflictError(f"任务 {job_id} 正在渲染中，请先等待或取消。")
            self._reserved_job_ids.add(job_id)
            own_reservation = True

        try:
            await self.job_store.initialize()

            if isinstance(storyboard, AsmrStoryboard):
                sb = storyboard
            else:
                sb = apply_plugin_config_to_storyboard(storyboard, cfg)

            # Inherit CEP role display_name if caller did not provide role_name
            if not sb.role_name and self.cep_bridge is not None and self.cep_bridge.is_connected:
                try:
                    role_info = await self.cep_bridge.get_active_role_identity(user_id=owner_id)
                    display_name = str(role_info.get("display_name") or "").strip()
                    if display_name:
                        sb.role_name = display_name
                except Exception:
                    pass

            if auto_deliver is None:
                auto_deliver = bool(cfg.get("video_delivery", {}).get("auto_deliver_chat", True))

            existing = await self.job_store.get_job(job_id) if job_id else None
            if existing is not None:
                if not own_reservation and not _pre_reserved and self.is_job_active(existing.job_id):
                    raise JobConflictError(f"任务 {existing.job_id} 正在渲染中，请先等待或取消。")
                job = existing
                job.storyboard = sb
                job.status = "queued"
                job.error = ""
                job.progress = RenderProgress(
                    job_id=job.job_id,
                    stage="queued",
                    progress_percent=0.0,
                    current_segment=0,
                    total_segments=len(sb.segments),
                    message="已加入渲染队列",
                    updated_at=time.time(),
                )
                await self.job_store.update_job_storyboard(job.job_id, sb)
                await self.job_store.update_job_progress(job.job_id, job.progress, status="queued")
            else:
                job = AsmrJob(
                    job_id=job_id or "",
                    storyboard=sb,
                    status="queued",
                    owner_id=str(owner_id or "").strip(),
                    session_umo=str(session_umo or "").strip(),
                )
                await self.job_store.create_job(job)

            cancel_event = asyncio.Event()
            self._cancel_events[job.job_id] = cancel_event
            if job.progress is not None:
                self._publish_sse(job.job_id, "progress", job.progress.to_dict())

            task = asyncio.create_task(
                self._execute_job(
                    job.job_id,
                    sb,
                    owner_id=job.owner_id,
                    session_umo=job.session_umo,
                    auto_deliver=bool(auto_deliver),
                    cancel_event=cancel_event,
                ),
                name=f"asmr_job_{job.job_id}",
            )
            self._tasks[job.job_id] = task
            task.add_done_callback(
                lambda t, jid=job.job_id, cev=cancel_event: self._cleanup_task_ref(jid, t, cev)
            )
            return job
        finally:
            if own_reservation and job_id:
                self._reserved_job_ids.discard(job_id)

    def _cleanup_task_ref(
        self,
        job_id: str,
        finished_task: asyncio.Task[Any] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        task = self._tasks.get(job_id)
        if task is not None and task.done() and (finished_task is None or task is finished_task):
            self._tasks.pop(job_id, None)
        if cancel_event is None or self._cancel_events.get(job_id) is cancel_event:
            self._cancel_events.pop(job_id, None)

    async def submit_quick_job(
        self,
        *,
        preset_id: str = "",
        title: str = "",
        prompt: str = "",
        duration_min: float | None = None,
        segment_count: int | None = None,
        language_pair: str = "",
        role_name: str = "",
        overrides: Mapping[str, Any] | None = None,
        audio_layers: list[Any] | None = None,
        foley_cues: list[Any] | None = None,
        owner_id: str = "",
        session_umo: str = "",
        auto_deliver: bool | None = None,
    ) -> AsmrJob:
        """Create and enqueue a job from Quick Preset / Prompt mode (API_CONTRACT.md §2.5)."""
        cfg = self.config_manager.get_config()
        gen_cfg = cfg.get("general", {})

        eff_preset_id = str(
            preset_id or gen_cfg.get("default_preset") or "sleep_whisper"
        ).strip()
        if eff_preset_id == "custom":
            base_preset = get_preset("sleep_whisper")
        else:
            base_preset = get_preset(eff_preset_id)

        eff_duration = max(
            0.5,
            float(
                duration_min
                if duration_min is not None
                else gen_cfg.get("default_duration_min", base_preset.default_duration_min)
            ),
        )
        eff_lang = str(
            language_pair or gen_cfg.get("default_language_pair") or "ja-zh"
        ).strip()
        eff_seg_count = max(
            1,
            int(
                segment_count
                if segment_count is not None
                else max(1, int(gen_cfg.get("default_segment_count", 24)))
            ),
        )

        prefix = str(gen_cfg.get("auto_title_prefix") or "").strip()
        clean_title = str(title or "").strip()
        if not clean_title:
            base_title = f"{base_preset.name_zh}"
            if prompt and str(prompt).strip():
                base_title = str(prompt).strip()[:28]
            clean_title = f"{prefix}{base_title}" if prefix else base_title

        bin_cfg = cfg.get("binaural", {})
        user_dist = bin_cfg.get("default_distance_m")
        user_dist_customized = (
            user_dist is not None and abs(float(user_dist) - 0.28) > 1e-6
        )
        eff_distance_m = (
            max(0.15, min(1.5, float(user_dist)))
            if user_dist_customized
            else base_preset.default_distance_m
        )

        segments: list[AsmrSegment] = []
        if prompt and str(prompt).strip() and self.llm_scripter is not None:
            segments = await self._draft_segments_via_llm(
                prompt=str(prompt).strip(),
                preset_name=base_preset.name_zh,
                language_pair=eff_lang,
                segment_count=eff_seg_count,
                default_distance_m=eff_distance_m,
            )

        if not segments:
            segments = []
            for idx, item in enumerate(base_preset.sample_segments):
                seg_dict = dict(item)
                if user_dist_customized:
                    seg_dict["distance_m"] = eff_distance_m
                segments.append(AsmrSegment.from_dict(seg_dict, default_index=idx))

        binaural, soundscape, subtitle_style, video = build_configs_from_plugin_and_preset(
            cfg,
            preset_id=eff_preset_id,
            overrides=overrides,
        )
        sb = AsmrStoryboard(
            title=clean_title,
            subtitle=base_preset.tagline_zh,
            preset_id=eff_preset_id,
            language_pair=eff_lang,
            role_name=str(role_name or "").strip(),
            target_duration_min=eff_duration,
            segments=segments,
            binaural=binaural,
            soundscape=soundscape,
            subtitle_style=subtitle_style,
            video=video,
            audio_layers=list(audio_layers or ()),
            foley_cues=list(foley_cues or ()),
            metadata={"quick_prompt": str(prompt or "").strip()[:240]},
        )
        return await self.submit_storyboard(
            sb,
            owner_id=owner_id,
            session_umo=session_umo,
            auto_deliver=auto_deliver,
        )

    async def _draft_segments_via_llm(
        self,
        *,
        prompt: str,
        preset_name: str,
        language_pair: str,
        segment_count: int,
        default_distance_m: float,
    ) -> list[AsmrSegment]:
        if self.llm_scripter is None:
            return []
        system_prompt = (
            "你是一位细腻的 ASMR 分镜编剧。仅输出合法的 JSON 数组，每个元素包含："
            "text_spoken, text_subtitle_secondary, "
            "pause_after_sec (0.8-2.8，自然呼吸停顿，绝不靠超长停顿凑时长), "
            "pan_start_deg (-80..80), pan_end_deg (-80..80), "
            "distance_m (0.14-0.45), emotion, whisper_hint。不要输出任何额外解释。"
        )
        user_prompt = (
            f"请围绕主题「{prompt}」与氛围「{preset_name}」，使用语言搭配 {language_pair}，"
            f"编写 {segment_count} 段温柔的贴耳 ASMR 分镜，默认距离约 {default_distance_m:.2f}m。"
        )
        try:
            raw = await asyncio.wait_for(
                self.llm_scripter(system_prompt, user_prompt),
                timeout=45.0,
            )
            parsed = _extract_json_array_or_object(raw)
            if isinstance(parsed, Mapping) and isinstance(parsed.get("segments"), list):
                parsed = parsed["segments"]
            if not isinstance(parsed, list) or not parsed:
                return []
            out: list[AsmrSegment] = []
            for idx, item in enumerate(parsed):
                if isinstance(item, Mapping):
                    try:
                        out.append(AsmrSegment.from_dict(dict(item), default_index=idx))
                    except ValueError:
                        continue
            return out
        except Exception as exc:
            logger.debug(f"[陪伴ASMR] LLM 快速编剧回退预设模板: {type(exc).__name__}")
            return []

    async def rerecord_segment(
        self,
        job_id: str,
        segment_index: int,
        *,
        text_spoken: str | None = None,
        text_subtitle_primary: str | None = None,
        text_subtitle_secondary: str | None = None,
        pause_after_sec: float | None = None,
        pan_start_deg: float | None = None,
        pan_end_deg: float | None = None,
        distance_m: float | None = None,
        distance_end_m: float | None = None,
        elevation_deg: float | None = None,
        emotion: str | None = None,
        whisper_hint: str | None = None,
        voice_style: str | None = None,
        delivery_cues: list[str] | None = None,
        voice_gain_db: float | None = None,
        tts_provider_override: str | None = None,
        voice_override: str | None = None,
        force_new_take: bool = False,
        auto_deliver: bool = False,
    ) -> AsmrJob:
        """Edit one segment and enqueue a checkpoint-reusing re-render."""
        # Synchronously reserve job_id BEFORE any await to block concurrent rerecord/delete races
        if self.is_job_active(job_id):
            raise JobConflictError(f"任务 {job_id} 正在渲染中，无法同时重录分镜。")
        self._reserved_job_ids.add(job_id)
        try:
            await self.job_store.initialize()
            job = await self.job_store.get_job(job_id)
            if job is None:
                raise JobNotFoundError(f"任务不存在: {job_id}")

            sb = job.storyboard
            if segment_index < 0 or segment_index >= len(sb.segments):
                raise IndexError(
                    f"分镜索引 {segment_index} 越界（有效范围 0..{len(sb.segments) - 1}）"
                )

            old = sb.segments[segment_index]
            new_spoken = old.text_spoken if text_spoken is None else str(text_spoken)
            if text_subtitle_primary is not None:
                new_sub_primary = str(text_subtitle_primary)
            elif text_spoken is not None and old.text_subtitle_primary == old.text_spoken:
                new_sub_primary = new_spoken
            else:
                new_sub_primary = old.text_subtitle_primary

            updated_seg = AsmrSegment(
                index=old.index,
                text_spoken=new_spoken,
                text_subtitle_primary=new_sub_primary,
                text_subtitle_secondary=(
                    old.text_subtitle_secondary
                    if text_subtitle_secondary is None
                    else str(text_subtitle_secondary)
                ),
                pause_after_sec=(
                    old.pause_after_sec if pause_after_sec is None else float(pause_after_sec)
                ),
                pan_start_deg=(
                    old.pan_start_deg if pan_start_deg is None else float(pan_start_deg)
                ),
                pan_end_deg=(
                    old.pan_end_deg if pan_end_deg is None else float(pan_end_deg)
                ),
                distance_m=old.distance_m if distance_m is None else float(distance_m),
                distance_end_m=(
                    old.distance_end_m
                    if distance_end_m is None
                    else float(distance_end_m)
                ),
                elevation_deg=(
                    old.elevation_deg
                    if elevation_deg is None
                    else float(elevation_deg)
                ),
                emotion=old.emotion if emotion is None else str(emotion),
                whisper_hint=old.whisper_hint if whisper_hint is None else str(whisper_hint),
                voice_style=old.voice_style if voice_style is None else str(voice_style),
                delivery_cues=(
                    list(old.delivery_cues)
                    if delivery_cues is None
                    else list(delivery_cues)
                ),
                voice_gain_db=(
                    old.voice_gain_db if voice_gain_db is None else float(voice_gain_db)
                ),
                tts_provider_override=(
                    old.tts_provider_override
                    if tts_provider_override is None
                    else str(tts_provider_override)
                ),
                voice_override=(
                    old.voice_override if voice_override is None else str(voice_override)
                ),
                take_revision=old.take_revision + (1 if force_new_take else 0),
            )

            new_segments = list(sb.segments)
            new_segments[segment_index] = updated_seg
            updated_sb = AsmrStoryboard(
                title=sb.title,
                subtitle=sb.subtitle,
                preset_id=sb.preset_id,
                language_pair=sb.language_pair,
                role_name=sb.role_name,
                target_duration_min=sb.target_duration_min,
                segments=new_segments,
                binaural=sb.binaural,
                soundscape=sb.soundscape,
                subtitle_style=sb.subtitle_style,
                video=sb.video,
                audio_layers=list(sb.audio_layers),
                foley_cues=list(sb.foley_cues),
                allow_long_pauses=sb.allow_long_pauses,
                metadata=dict(sb.metadata),
                enforce_pacing=False,
            )
            return await self.submit_storyboard(
                updated_sb,
                owner_id=job.owner_id,
                session_umo=job.session_umo,
                auto_deliver=auto_deliver,
                job_id=job.job_id,
                _pre_reserved=True,
            )
        finally:
            self._reserved_job_ids.discard(job_id)

    async def regenerate_cover(
        self,
        job_id: str,
        *,
        mode: str = "cep",
        custom_cover_path: str = "",
        custom_cover_bytes: bytes | None = None,
        custom_prompt: str = "",
        preferred_route: str = "",
        visual_theme: str = "",
        auto_deliver: bool = False,
        wait: bool = False,
    ) -> AsmrJob:
        """Fast zero-TTS / zero-DSP cover regeneration and video-only remux (-c:a copy)."""
        if self._shutdown:
            raise RuntimeError("ASMR job runner is shutting down")
        clean_id = str(job_id or "").strip()
        if not clean_id:
            raise ValueError("必须提供有效的 job_id")
        if self.is_job_active(clean_id):
            raise JobConflictError(f"任务 {clean_id} 正在执行中，请等待完成或先取消后再重绘封面。")

        eff_mode = str(mode or "cep").strip().lower()
        if eff_mode not in ("cep", "custom", "procedural"):
            raise ValueError(f"不支持的封面重绘模式: {mode!r}（仅支持 cep / custom / procedural）")

        clean_route = str(preferred_route or "").strip()
        if len(clean_route) > 120 or any(c in clean_route for c in ("\x00", "\r", "\n")):
            raise ValueError("preferred_route 包含非法字符或长度超过 120")

        clean_theme = str(visual_theme or "").strip().lower()
        if clean_theme and clean_theme not in VISUAL_THEMES:
            raise ValueError(f"visual_theme 必须为 {VISUAL_THEMES} 之一")

        self._reserved_job_ids.add(clean_id)
        try:
            await self.job_store.initialize()
            job = await self.job_store.get_job(clean_id)
            if job is None:
                raise JobNotFoundError(f"任务不存在: {clean_id}")

            job_dir = self.workspace_dir / "jobs" / clean_id
            sources = await asyncio.to_thread(
                _resolve_existing_media_sources_sync, job_dir, job.outputs
            )
            if not sources["audio_source"]:
                raise ValueError("该任务尚未生成可用音视频成品，无法执行免重录封面重封装。")

            if eff_mode == "cep":
                if self.cep_bridge is None or not self.cep_bridge.is_connected:
                    raise ValueError(
                        "当前未连接陪伴插件 (CEP v2.5)，无法调用角色封面重绘；可上传自定义封面或切换程序化主题。"
                    )

            staged_custom_path = ""
            if eff_mode == "custom":
                staged_p = await asyncio.to_thread(
                    _validate_and_stage_custom_cover_sync,
                    job_dir,
                    custom_cover_path=custom_cover_path,
                    custom_cover_bytes=custom_cover_bytes,
                )
                staged_custom_path = str(staged_p)

            total_segs = len(job.storyboard.segments)
            init_prog = RenderProgress(
                job_id=clean_id,
                stage="rendering",
                progress_percent=75.0,
                current_segment=total_segs,
                total_segments=total_segs,
                message="已加入极速封面重绘队列（保留原音轨与字幕，免重录）",
                updated_at=time.time(),
                metrics=dict(job.metrics),
            )
            await self.job_store.update_job_progress(clean_id, init_prog, status="queued")
            await self.job_store.update_job_progress(clean_id, init_prog, status="rendering")

            cancel_event = asyncio.Event()
            self._cancel_events[clean_id] = cancel_event
            self._publish_sse(clean_id, "progress", init_prog.to_dict())

            task = asyncio.create_task(
                self._execute_cover_regenerate(
                    clean_id,
                    mode=eff_mode,
                    staged_custom_path=staged_custom_path,
                    custom_prompt=str(custom_prompt or "").strip(),
                    preferred_route=clean_route,
                    visual_theme=clean_theme,
                    auto_deliver=bool(auto_deliver),
                    sources=sources,
                    cancel_event=cancel_event,
                ),
                name=f"asmr_cover_{clean_id}",
            )
            self._tasks[clean_id] = task
        finally:
            self._reserved_job_ids.discard(clean_id)

        if wait:
            await task
        updated = await self.job_store.get_job(clean_id)
        assert updated is not None
        return updated

    async def _execute_cover_regenerate(
        self,
        job_id: str,
        *,
        mode: str,
        staged_custom_path: str,
        custom_prompt: str,
        preferred_route: str,
        visual_theme: str,
        auto_deliver: bool,
        sources: Mapping[str, str],
        cancel_event: asyncio.Event,
    ) -> None:
        slot_acquired = False
        terminal_sse: tuple[str, dict[str, Any]] | None = None
        orig_job = await self.job_store.get_job(job_id)
        if orig_job is None:
            return
        orig_outputs = dict(orig_job.outputs)
        orig_metrics = dict(orig_job.metrics)
        total_segs = len(orig_job.storyboard.segments)

        async def _emit(pct: float, msg: str) -> None:
            prog = RenderProgress(
                job_id=job_id,
                stage="rendering",
                progress_percent=pct,
                current_segment=total_segs,
                total_segments=total_segs,
                message=msg,
                updated_at=time.time(),
                metrics=dict(orig_metrics),
            )
            await self.job_store.update_job_progress(job_id, prog, status="rendering")
            self._publish_sse(job_id, "progress", prog.to_dict())

        try:
            await self._acquire_slot(job_id, cancel_event)
            slot_acquired = True
            t_start = time.monotonic()

            job_dir = self.workspace_dir / "jobs" / job_id
            sb = orig_job.storyboard
            eff_theme = visual_theme or sb.video.visual_theme
            vid_dict = sb.video.to_dict()
            vid_dict["visual_theme"] = eff_theme
            if mode == "custom":
                vid_dict["cover_image_path"] = staged_custom_path
            elif mode == "procedural":
                vid_dict["cover_image_path"] = ""
            eff_video_cfg = VideoRenderConfig.from_dict(vid_dict)

            cover_src = ""
            cover_source = "procedural_fallback"
            cover_route_used = ""
            cover_fallback_reason = ""
            cover_attempts: list[dict[str, Any]] = []

            if mode == "cep":
                await _emit(78.0, "正在调用陪伴角色画图线路重绘专属封面…")
                assert self.cep_bridge is not None
                cep_meta = await self.cep_bridge.generate_role_cover_detailed(
                    sb,
                    job_dir / "role_cover.png",
                    user_id=orig_job.owner_id,
                    preferred_route=preferred_route,
                    custom_prompt=custom_prompt,
                    cancel_event=cancel_event,
                    ignore_auto_flag=True,
                )
                cover_route_used = str(cep_meta.get("cover_route_used") or "")
                cover_fallback_reason = str(cep_meta.get("cover_fallback_reason") or "")
                raw_attempts = cep_meta.get("cover_attempts")
                if isinstance(raw_attempts, list):
                    cover_attempts = [
                        dict(a) for a in raw_attempts if isinstance(a, Mapping)
                    ]
                if not cep_meta.get("ok") or not cep_meta.get("path"):
                    # Keep original completed outputs untouched, record retry metadata cleanly
                    retry_metrics = dict(orig_metrics)
                    retry_metrics["cover_source"] = str(
                        orig_metrics.get("cover_source") or "procedural_fallback"
                    )
                    retry_metrics["cover_route_used"] = cover_route_used
                    retry_metrics["cover_fallback_reason"] = (
                        cover_fallback_reason or "cover_regenerate_failed"
                    )
                    retry_metrics["cover_attempts"] = cover_attempts
                    retry_metrics["cover_last_retry_error"] = (
                        cover_fallback_reason or "cover_regenerate_failed"
                    )
                    keep_prog = RenderProgress(
                        job_id=job_id,
                        stage="completed",
                        progress_percent=100.0,
                        current_segment=total_segs,
                        total_segments=total_segs,
                        message=(
                            f"角色封面重绘未成功（{retry_metrics['cover_fallback_reason']}），"
                            "已完好保留原作品"
                        ),
                        updated_at=time.time(),
                        metrics=retry_metrics,
                    )
                    await self.job_store.complete_job(
                        job_id, orig_outputs, retry_metrics, progress=keep_prog
                    )
                    await asyncio.to_thread(
                        write_json_atomic_sync,
                        job_dir / "manifest.json",
                        {
                            "job_id": job_id,
                            "title": sb.title,
                            "preset_id": sb.preset_id,
                            "outputs": orig_outputs,
                            "metrics": retry_metrics,
                        },
                    )
                    terminal_sse = ("completed", keep_prog.to_dict())
                    return

                cover_src = str(cep_meta["path"])
                cover_source = "cep_role_cover"
                cover_fallback_reason = ""
            elif mode == "custom":
                await _emit(80.0, "已校验自定义封面，正在极速重封装视频…")
                cover_src = staged_custom_path
                cover_source = "custom_cover"
            else:
                await _emit(80.0, f"正在重绘程序化主题封面 ({eff_theme}) 并极速重封装…")
                cover_src = ""
                cover_source = "procedural_fallback"
                cover_fallback_reason = "manual_procedural_theme"

            if cancel_event.is_set():
                raise asyncio.CancelledError("Cover regeneration cancelled")

            await _emit(86.0, "正在零配音损耗重封装 MP4（直拷原音轨，保留双语字幕）…")

            cfg = self.config_manager.get_config()
            temp_cleanup = bool(cfg.get("performance", {}).get("temp_cleanup_on_finish", True))
            should_render_mp4 = bool(sources["mp4"]) or eff_video_cfg.output_format in (
                "mp4",
                "both",
            )
            mp4_target = (job_dir / "output.mp4") if should_render_mp4 else None
            ass_source = (
                sources["ass"]
                if sources["ass"] and sb.subtitle_style.mode != "off"
                else None
            )
            existing_dur = float(orig_metrics.get("duration_sec") or 0.0)

            vid_res = await rerender_video_with_cover(
                sources["audio_source"],
                job_dir / "cover.png",
                job_dir / "thumbnail.jpg",
                mp4_target,
                video_config=eff_video_cfg,
                source_cover_path=cover_src,
                ass_path=ass_source,
                burn_subtitles=sb.subtitle_style.burn_in,
                audio_sample_rate=sb.binaural.sample_rate,
                duration_sec=existing_dur if existing_dur > 0.1 else None,
                cancel_event=cancel_event,
                temp_cleanup=temp_cleanup,
            )

            new_outputs = dict(orig_outputs)
            new_outputs["cover"] = str(job_dir / "cover.png")
            new_outputs["thumbnail"] = str(job_dir / "thumbnail.jpg")

            new_metrics = dict(orig_metrics)
            new_metrics["cover_source"] = cover_source
            new_metrics["cover_route_used"] = cover_route_used
            new_metrics["cover_fallback_reason"] = cover_fallback_reason
            new_metrics["cover_attempts"] = cover_attempts
            new_metrics.pop("cover_last_retry_error", None)
            new_metrics["cover_rerender_elapsed_sec"] = round(
                time.monotonic() - t_start, 3
            )
            if vid_res is not None and mp4_target is not None:
                new_outputs["mp4"] = str(mp4_target)
                new_metrics["encoder_used"] = vid_res.encoder_used
                new_metrics["file_size_bytes"] = vid_res.file_size_bytes
                new_metrics["video_width"] = vid_res.width
                new_metrics["video_height"] = vid_res.height

            if eff_theme != sb.video.visual_theme or mode == "custom":
                updated_sb = AsmrStoryboard(
                    title=sb.title,
                    subtitle=sb.subtitle,
                    preset_id=sb.preset_id,
                    language_pair=sb.language_pair,
                    role_name=sb.role_name,
                    target_duration_min=sb.target_duration_min,
                    segments=list(sb.segments),
                    binaural=sb.binaural,
                    soundscape=sb.soundscape,
                    subtitle_style=sb.subtitle_style,
                    video=eff_video_cfg,
                    audio_layers=list(sb.audio_layers),
                    foley_cues=list(sb.foley_cues),
                    allow_long_pauses=sb.allow_long_pauses,
                    metadata=dict(sb.metadata),
                    enforce_pacing=False,
                )
                await self.job_store.update_job_storyboard(job_id, updated_sb)

            await asyncio.to_thread(
                write_json_atomic_sync,
                job_dir / "manifest.json",
                {
                    "job_id": job_id,
                    "title": sb.title,
                    "preset_id": sb.preset_id,
                    "outputs": new_outputs,
                    "metrics": new_metrics,
                },
            )

            done_prog = RenderProgress(
                job_id=job_id,
                stage="completed",
                progress_percent=100.0,
                current_segment=total_segs,
                total_segments=total_segs,
                message="封面已更新并完成免重录极速重封装",
                updated_at=time.time(),
                metrics=new_metrics,
            )
            await self.job_store.complete_job(
                job_id, new_outputs, new_metrics, progress=done_prog
            )
            terminal_sse = ("completed", done_prog.to_dict())

            if auto_deliver and orig_job.session_umo and "mp4" in new_outputs:
                try:
                    await self.deliver_job(
                        job_id,
                        target_umo=orig_job.session_umo,
                        media_kind="mp4",
                        include_script_md=False,
                    )
                except Exception as exc:
                    logger.warning(
                        f"[陪伴ASMR] 封面更新后自动推送任务 {job_id} 失败: {type(exc).__name__}"
                    )
        except asyncio.CancelledError:
            # Restore original completed outputs safely on cancel
            restore_prog = RenderProgress(
                job_id=job_id,
                stage="completed",
                progress_percent=100.0,
                current_segment=total_segs,
                total_segments=total_segs,
                message="已取消封面重绘，保留原成品",
                updated_at=time.time(),
                metrics=orig_metrics,
            )
            try:
                await self.job_store.complete_job(
                    job_id, orig_outputs, orig_metrics, progress=restore_prog
                )
            except Exception:
                pass
            terminal_sse = ("cancelled", restore_prog.to_dict())
        except Exception as exc:
            logger.error(f"[陪伴ASMR] 任务 {job_id} 封面重绘失败: {type(exc).__name__}: {exc}")
            err_metrics = dict(orig_metrics)
            err_metrics["cover_last_retry_error"] = str(exc)[:200]
            restore_prog = RenderProgress(
                job_id=job_id,
                stage="completed",
                progress_percent=100.0,
                current_segment=total_segs,
                total_segments=total_segs,
                message=f"封面重绘失败（{str(exc)[:120]}），已保留原成品",
                updated_at=time.time(),
                metrics=err_metrics,
            )
            try:
                await self.job_store.complete_job(
                    job_id, orig_outputs, err_metrics, progress=restore_prog
                )
            except Exception:
                pass
            terminal_sse = ("failed", restore_prog.to_dict())
        finally:
            if slot_acquired:
                await self._release_slot(job_id)
            cur_task = asyncio.current_task()
            if self._tasks.get(job_id) is cur_task:
                self._tasks.pop(job_id, None)
            if self._cancel_events.get(job_id) is cancel_event:
                self._cancel_events.pop(job_id, None)
            if terminal_sse is not None:
                self._publish_sse(job_id, terminal_sse[0], terminal_sse[1])

    async def cancel_job(self, job_id: str) -> AsmrJob:
        """Signal cancellation for a queued or running job and mark it cancelled."""
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"任务不存在: {job_id}")

        # Never clobber already-terminal jobs when no active worker task is running
        if job.status in ("completed", "failed", "cancelled") and not self.is_job_active(job_id):
            return job

        cancel_ev = self._cancel_events.get(job_id)
        if cancel_ev is not None:
            cancel_ev.set()

        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            # Wake condition wait immediately if still queued for a concurrency slot
            async with self._slot_cond:
                self._slot_cond.notify_all()
            if job_id not in self._running_job_ids:
                task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
            if not task.done():
                task.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=3.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

        latest = await self.job_store.get_job(job_id)
        if latest is not None and latest.status in ("completed", "failed"):
            return latest

        await self.job_store.cancel_job(job_id, "任务已取消")
        updated = await self.job_store.get_job(job_id)
        assert updated is not None
        if updated.status == "cancelled":
            self._publish_sse(
                job_id,
                "cancelled",
                {
                    "job_id": job_id,
                    "stage": "cancelled",
                    "progress_percent": (
                        updated.progress.progress_percent if updated.progress else 0.0
                    ),
                    "message": "任务已取消",
                    "updated_at": time.time(),
                },
            )
        return updated

    async def delete_job(self, job_id: str, *, remove_files: bool = False) -> bool:
        """Delete a non-running job record (409 Conflict if currently active)."""
        if self.is_job_active(job_id):
            raise JobConflictError(f"任务 {job_id} 正在执行中，请先取消后再删除。")
        self._reserved_job_ids.add(job_id)
        try:
            await self.job_store.initialize()
            deleted = await self.job_store.delete_job(
                job_id,
                remove_files=remove_files,
                workspace_dir=self.workspace_dir,
            )
            if not deleted:
                raise JobNotFoundError(f"任务不存在: {job_id}")
            return True
        finally:
            self._reserved_job_ids.discard(job_id)

    # ------------------------------------------------------- Background Worker
    async def _acquire_slot(self, job_id: str, cancel_event: asyncio.Event) -> None:
        async with self._slot_cond:
            while len(self._running_job_ids) >= self._max_concurrency():
                if cancel_event.is_set() or self._shutdown:
                    raise asyncio.CancelledError("ASMR job cancelled while queued")
                await self._slot_cond.wait()
            if cancel_event.is_set() or self._shutdown:
                raise asyncio.CancelledError("ASMR job cancelled while queued")
            self._running_job_ids.add(job_id)

    async def _release_slot(self, job_id: str) -> None:
        async with self._slot_cond:
            self._running_job_ids.discard(job_id)
            self._slot_cond.notify_all()

    async def _lease_heartbeat_loop(
        self,
        lease_id: str,
        stop_event: asyncio.Event,
    ) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._lease_heartbeat_sec)
                return
            except asyncio.TimeoutError:
                if self.cep_bridge is not None and self.cep_bridge.is_connected:
                    await self.cep_bridge.heartbeat_activity_lease(
                        lease_id, ttl_seconds=max(300.0, self._lease_heartbeat_sec * 3.0)
                    )

    async def _execute_job(
        self,
        job_id: str,
        storyboard: AsmrStoryboard,
        *,
        owner_id: str,
        session_umo: str,
        auto_deliver: bool,
        cancel_event: asyncio.Event,
    ) -> None:
        slot_acquired = False
        lease_id = ""
        hb_stop = asyncio.Event()
        hb_task: asyncio.Task[Any] | None = None
        notice_tasks: list[asyncio.Task[Any]] = []
        outcome = "failed"
        summary = ""
        terminal_sse: tuple[str, dict[str, Any]] | None = None

        try:
            await self._acquire_slot(job_id, cancel_event)
            slot_acquired = True

            # Acquire CEP v2.5 busy activity lease so proactive messages won't interrupt
            if self.cep_bridge is not None and self.cep_bridge.is_connected:
                lease_id = await self.cep_bridge.acquire_activity_lease(
                    job_id,
                    user_id=owner_id,
                    label=f"录制陪伴ASMR《{storyboard.title[:24]}》",
                    ttl_seconds=600.0,
                )
                if lease_id:
                    hb_task = asyncio.create_task(
                        self._lease_heartbeat_loop(lease_id, hb_stop),
                        name=f"asmr_lease_hb_{job_id}",
                    )

            cfg = self.config_manager.get_config()
            pipeline_opts = build_pipeline_options(cfg)
            pipeline = AsmrRenderPipeline(
                workspace_dir=self.workspace_dir,
                job_store=self.job_store,
                options=pipeline_opts,
                sound_library=self.sound_library,
            )

            async def _tts_fn(segment: AsmrSegment, attempt: int) -> SynthesizedAudio:
                return await self.tts_adapter.synthesize_segment(
                    segment,
                    attempt,
                    session_umo=session_umo,
                    target_sr=storyboard.binaural.sample_rate,
                    cancel_event=cancel_event,
                )

            cover_gen = None
            if (
                self.cep_bridge is not None
                and self.cep_bridge.is_connected
                and not storyboard.video.cover_image_path
            ):
                async def _cover_fn(sb: AsmrStoryboard, out_path: Path) -> dict[str, Any]:
                    assert self.cep_bridge is not None
                    return await self.cep_bridge.generate_role_cover_detailed(
                        sb,
                        out_path,
                        user_id=owner_id,
                        cancel_event=cancel_event,
                    )

                cover_gen = _cover_fn

            deliver_notices = bool(
                auto_deliver
                and session_umo
                and cfg.get("video_delivery", {}).get("deliver_progress_notices", False)
            )
            notified_stages: set[str] = set()

            async def _send_stage_notice(stage_name: str, msg_text: str) -> None:
                try:
                    await self._send_chain(
                        session_umo,
                        _build_astrbot_plain_chain(
                            f"陪伴ASMR《{storyboard.title[:24]}》{msg_text}"
                        ),
                    )
                except Exception:
                    pass

            def _on_progress(prog: RenderProgress) -> None:
                self._publish_sse(job_id, "progress", prog.to_dict())
                if deliver_notices and prog.stage in ("synthesizing", "rendering"):
                    if prog.stage not in notified_stages:
                        notified_stages.add(prog.stage)
                        label = (
                            "已开始双耳配音录制，请稍候…"
                            if prog.stage == "synthesizing"
                            else "配音与双耳混音完成，正在封装字幕成品…"
                        )
                        notice_tasks.append(
                            asyncio.create_task(_send_stage_notice(prog.stage, label))
                        )

            finished_job = await pipeline.run(
                storyboard,
                _tts_fn,
                job_id=job_id,
                owner_id=owner_id,
                session_umo=session_umo,
                cover_generator=cover_gen,
                progress_callback=_on_progress,
                cancel_event=cancel_event,
            )

            outcome = "completed"
            summary = f"已完成陪伴ASMR《{finished_job.title}》"
            terminal_sse = (
                "completed",
                finished_job.progress.to_dict()
                if finished_job.progress
                else {"job_id": job_id, "stage": "completed", "progress_percent": 100.0},
            )

            delivery_receipt: dict[str, Any] | None = None
            if auto_deliver and session_umo:
                preferred_kind = (
                    "mp4" if "mp4" in finished_job.outputs else (
                        "m4a" if "m4a" in finished_job.outputs else "wav"
                    )
                )
                include_md = bool(finished_job.outputs.get("md"))
                try:
                    delivery_receipt = await self.deliver_job(
                        job_id,
                        target_umo=session_umo,
                        media_kind=preferred_kind,
                        include_script_md=include_md,
                    )
                except Exception as exc:
                    logger.warning(
                        f"[陪伴ASMR] 自动推送任务 {job_id} 失败: {type(exc).__name__}"
                    )

            # Record CEP v2.5 afterglow cleanly (no synthetic LLM turn / KV-cache bust)
            if self.cep_bridge is not None and self.cep_bridge.is_connected:
                await self.cep_bridge.record_afterglow(
                    finished_job,
                    user_id=owner_id,
                    delivery_receipt=delivery_receipt,
                )

            if session_umo:
                await self._fire_completion_wakeup(finished_job, delivery_receipt)

            # Enforce configured checkpoint cache retention policy after render
            try:
                retention_days = max(
                    1, int(cfg.get("performance", {}).get("cache_retention_days", 30))
                )
                await self.job_store.prune_expired_checkpoints(retention_days)
            except Exception:
                pass

        except asyncio.CancelledError:
            outcome = "cancelled"
            summary = "任务已取消"
            try:
                await self.job_store.cancel_job(job_id, "任务已取消")
            except Exception:
                pass
            terminal_sse = (
                "cancelled",
                {
                    "job_id": job_id,
                    "stage": "cancelled",
                    "progress_percent": 0.0,
                    "message": "任务已取消",
                    "updated_at": time.time(),
                },
            )
        except Exception as exc:
            outcome = "failed"
            summary = f"渲染失败: {type(exc).__name__}"
            logger.error(f"[陪伴ASMR] 任务 {job_id} 渲染失败: {type(exc).__name__}: {exc}")
            terminal_sse = (
                "failed",
                {
                    "job_id": job_id,
                    "stage": "failed",
                    "progress_percent": 0.0,
                    "message": str(exc)[:240],
                    "updated_at": time.time(),
                },
            )
        finally:
            hb_stop.set()
            if hb_task is not None and not hb_task.done():
                hb_task.cancel()
                try:
                    await hb_task
                except (asyncio.CancelledError, Exception):
                    pass
            if notice_tasks:
                await asyncio.gather(*notice_tasks, return_exceptions=True)
            if lease_id and self.cep_bridge is not None:
                await self.cep_bridge.release_activity_lease(
                    lease_id, outcome=outcome, summary=summary
                )
            if slot_acquired:
                await self._release_slot(job_id)
            # Clear active task tracking BEFORE emitting terminal SSE so immediate rerecord/delete never hits 409
            cur_task = asyncio.current_task()
            if self._tasks.get(job_id) is cur_task:
                self._tasks.pop(job_id, None)
            if self._cancel_events.get(job_id) is cancel_event:
                self._cancel_events.pop(job_id, None)
            if terminal_sse is not None:
                self._publish_sse(job_id, terminal_sse[0], terminal_sse[1])

    # ---------------------------------------------------- Delivery & Wakeup
    async def _send_chain(self, umo: str, chain: Any) -> bool:
        if self._message_sender is not None:
            res = await self._message_sender(umo, chain)
            return bool(res)
        if self.context is None:
            return False
        send_fn = getattr(self.context, "send_message", None)
        if not callable(send_fn):
            return False
        res = send_fn(umo, chain)
        if inspect.isawaitable(res):
            res = await res
        return bool(res)

    async def list_delivery_targets(self) -> dict[str, Any]:
        """Aggregate chat delivery targets in priority order: CEP windows -> config default -> job history."""
        await self.job_store.initialize()
        targets: list[dict[str, Any]] = []
        seen_umos: set[str] = set()

        # 1. CEP v2.5 authorized private window(s)
        cep_targets: list[dict[str, Any]] = []
        if self.cep_bridge is not None and self.cep_bridge.is_connected:
            try:
                cep_targets = await self.cep_bridge.get_authorized_delivery_targets()
            except Exception:
                cep_targets = []
        for item in cep_targets:
            umo = str(item.get("umo") or "").strip()
            if not umo or umo in seen_umos:
                continue
            seen_umos.add(umo)
            targets.append(dict(item))

        # 2. Optional configured video_delivery.default_target_umo
        cfg = self.config_manager.get_config()
        cfg_default = str(
            cfg.get("video_delivery", {}).get("default_target_umo") or ""
        ).strip()
        if cfg_default and cfg_default not in seen_umos:
            seen_umos.add(cfg_default)
            targets.append(
                {
                    "umo": cfg_default,
                    "label": f"默认配置目标 ({cfg_default})",
                    "source": "config",
                    "role_name": "",
                }
            )

        # 3. Distinct non-empty session_umo entries from job store history (newest first)
        try:
            recent_jobs = await self.job_store.list_jobs(limit=200)
        except Exception:
            recent_jobs = []
        for job in recent_jobs:
            umo = str(job.session_umo or "").strip()
            if not umo or umo in seen_umos:
                continue
            seen_umos.add(umo)
            parts = umo.split(":")
            platform = parts[0] if parts else ""
            tail = parts[-1] if parts else umo
            role_label = str(job.storyboard.role_name or "").strip() if job.storyboard else ""
            friendly = (
                f"{role_label} · 历史私聊 ({tail})"
                if role_label
                else (
                    f"{platform} 会话 ({tail})"
                    if platform and tail != platform
                    else f"历史会话 ({umo})"
                )
            )
            targets.append(
                {
                    "umo": umo,
                    "label": friendly,
                    "source": "history",
                    "role_name": role_label,
                    "job_title": str(job.title or "")[:32],
                }
            )

        # Resolve unambiguous default target
        default_umo = ""
        unambiguous = False
        if cfg_default:
            default_umo = cfg_default
            unambiguous = True
        elif len(targets) == 1:
            default_umo = targets[0]["umo"]
            unambiguous = True
        elif len(cep_targets) == 1:
            default_umo = cep_targets[0]["umo"]
            unambiguous = True
        elif targets:
            default_umo = targets[0]["umo"]
            unambiguous = False

        return {
            "targets": targets,
            "default_target_umo": default_umo,
            "unambiguous": unambiguous,
        }

    async def deliver_job(
        self,
        job_id: str,
        *,
        target_umo: str = "",
        media_kind: str = "mp4",
        include_script_md: bool = False,
        send_script_md: bool | None = None,
        delivery_mode: str = "",
    ) -> dict[str, Any]:
        """Deliver a completed job artifact to AstrBot chat with smart target resolution & fallback."""
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"任务不存在: {job_id}")
        if job.status != "completed":
            raise JobConflictError(f"任务 {job_id} 尚未完成（当前状态: {job.status}）")

        umo = str(target_umo or job.session_umo or "").strip()
        if not umo:
            targets_info = await self.list_delivery_targets()
            candidates = targets_info.get("targets") or []
            if targets_info.get("unambiguous") and targets_info.get("default_target_umo"):
                umo = str(targets_info["default_target_umo"]).strip()
            elif len(candidates) > 1:
                raise ValueError(
                    f"检测到 {len(candidates)} 个可用推送目标，请在「发送到 QQ」目标下拉框中选择目标会话。"
                )
            else:
                raise ValueError(
                    "暂无默认推送目标：请先在聊天窗口发起一次制作、在陪伴小屋授权私聊窗口，或在下拉框中手动输入目标会话。"
                )

        kind = str(media_kind or "mp4").strip().lower()
        if kind not in ("mp4", "m4a", "wav", "md"):
            raise ValueError(f"不支持的推送文件类型: {kind!r}")

        file_path = str(job.outputs.get(kind) or "").strip()
        exists, file_size = await asyncio.to_thread(_stat_file_sync, file_path) if file_path else (False, 0)
        if not exists:
            # Fallback to another available output if caller asked for mp4 on audio_only job
            for alt_kind in ("mp4", "m4a", "wav", "md"):
                alt_path = str(job.outputs.get(alt_kind) or "").strip()
                if alt_path:
                    ok_alt, alt_size = await asyncio.to_thread(_stat_file_sync, alt_path)
                    if ok_alt:
                        kind, file_path, file_size = alt_kind, alt_path, alt_size
                        exists = True
                        break
        if not exists:
            raise FileNotFoundError(f"任务 {job_id} 缺少可推送的输出文件 ({media_kind})")

        cfg = self.config_manager.get_config()
        vid_cfg = cfg.get("video_delivery", {}) if isinstance(cfg.get("video_delivery"), Mapping) else {}
        raw_max_mb = vid_cfg.get("max_chat_file_mb", 0)
        try:
            max_mb = max(0, int(raw_max_mb)) if raw_max_mb is not None else 0
        except (TypeError, ValueError):
            max_mb = 0
        safe_title = _sanitize_filename(job.title, fallback=job.job_id)

        # ONLY pre-block when user explicitly configured max_chat_file_mb > 0!
        # When max_chat_file_mb <= 0 (default), trust real platform limits (e.g. QQ / SnowLuma 1.5 GB video / 4 GB file).
        if max_mb > 0 and file_size > max_mb * 1024 * 1024:
            notice = (
                f"陪伴ASMR《{job.title}》已制作完成（{file_size / (1024 * 1024):.1f} MB），"
                f"超过当前手动设置的聊天直传上限（{max_mb} MB），请在「陪伴ASMR」WebUI 画廊在线播放或下载。"
            )
            try:
                await self._send_chain(umo, _build_astrbot_plain_chain(notice))
            except Exception:
                pass
            return {
                "job_id": job.job_id,
                "delivered": False,
                "media_kind": kind,
                "file_size_bytes": file_size,
                "fallback_gallery_only": True,
                "resolved_target_umo": umo,
            }

        eff_mode = str(
            delivery_mode or vid_cfg.get("delivery_mode") or "video_then_file"
        ).strip().lower()
        if eff_mode not in ("video_then_file", "file_only", "video_only"):
            eff_mode = "video_then_file"

        delivered = False
        fallback_gallery = False
        last_error = ""

        if kind == "mp4":
            if eff_mode == "file_only":
                try:
                    delivered = await self._send_chain(
                        umo, _build_astrbot_file_chain(file_path, f"{safe_title}.mp4")
                    )
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        f"[陪伴ASMR] 文件直传发送失败 ({last_error})，发送画廊指引"
                    )
                    delivered = False
            elif eff_mode == "video_only":
                try:
                    delivered = await self._send_chain(
                        umo, _build_astrbot_video_chain(file_path)
                    )
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        f"[陪伴ASMR] 视频直传发送失败 ({last_error})，发送画廊指引"
                    )
                    delivered = False
            else:
                # Default: video_then_file -> try Video directly, seamlessly fall back to File on real failure
                try:
                    delivered = await self._send_chain(
                        umo, _build_astrbot_video_chain(file_path)
                    )
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        f"[陪伴ASMR] 视频消息发送失败 ({last_error})，尝试降级为文件发送"
                    )
                    delivered = False
                if not delivered:
                    try:
                        delivered = await self._send_chain(
                            umo, _build_astrbot_file_chain(file_path, f"{safe_title}.mp4")
                        )
                        if delivered:
                            last_error = ""
                    except Exception as exc:
                        last_error = f"{type(exc).__name__}: {exc}"
                        logger.warning(
                            f"[陪伴ASMR] 文件降级发送亦失败 ({last_error})，发送画廊指引"
                        )
                        delivered = False
        else:
            try:
                delivered = await self._send_chain(
                    umo, _build_astrbot_file_chain(file_path, f"{safe_title}.{kind}")
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"[陪伴ASMR] 文件发送失败 ({last_error})")
                delivered = False

        should_send_md = (
            bool(send_script_md) if send_script_md is not None else bool(include_script_md)
        )

        if not delivered:
            fallback_gallery = True
            err_detail = f"（平台返回：{last_error}）" if last_error else "（直传通道暂不可用）"
            try:
                await self._send_chain(
                    umo,
                    _build_astrbot_plain_chain(
                        f"陪伴ASMR《{job.title}》已渲染完成（{file_size / (1024 * 1024):.1f} MB），"
                        f"聊天直传未能送达{err_detail}，请在「陪伴ASMR」WebUI 画廊在线播放或下载。"
                    ),
                )
            except Exception:
                pass
        elif should_send_md and kind != "md":
            md_path = str(job.outputs.get("md") or "").strip()
            if md_path:
                md_ok, _ = await asyncio.to_thread(_stat_file_sync, md_path)
                if md_ok:
                    try:
                        await self._send_chain(
                            umo, _build_astrbot_file_chain(md_path, f"{safe_title}.md")
                        )
                    except Exception:
                        pass

        receipt: dict[str, Any] = {
            "job_id": job.job_id,
            "delivered": delivered,
            "media_kind": kind,
            "file_size_bytes": file_size,
            "fallback_gallery_only": fallback_gallery,
            "resolved_target_umo": umo,
        }
        if last_error:
            receipt["error"] = last_error
        return receipt

    async def _fire_completion_wakeup(
        self,
        job: AsmrJob,
        delivery_receipt: dict[str, Any] | None,
    ) -> bool:
        """Notify completion directly WITHOUT dispatching a synthetic AgentWakeupEvent.

        Dispatching ``wake_main_agent`` / ``AgentWakeupEvent`` (``System/<uid>``) onto an
        active private chat session bypasses companion system-prompt framing, causing a
        mismatched system prefix that busts the conversation's KV cache (0% hit) and
        pollutes chat history with synthetic system turns.

        Instead:
        - When media was already delivered (``delivered=True``), rely on the delivered
          artifact + CEP v2.5 afterglow without injecting extra system banners or LLM turns.
        - When ``deliver_job`` already sent a gallery fallback text notice
          (``fallback_gallery_only=True``), avoid duplicating it.
        - When neither media nor fallback text was sent (e.g. ``auto_deliver=False`` with
          a chat ``session_umo``), send a direct plain-text notice via ``_send_chain``.
        """
        if not job.session_umo:
            return False
        if self._message_sender is None and self.context is None:
            return False

        delivered = bool(delivery_receipt and delivery_receipt.get("delivered"))
        fallback_sent = bool(delivery_receipt and delivery_receipt.get("fallback_gallery_only"))
        if delivered or fallback_sent:
            logger.debug(
                f"[陪伴ASMR] 跳过合成 AgentWakeupEvent（保护会话 KV 缓存前缀；job={job.job_id}, delivered={delivered}）"
            )
            return False

        if self._message_sender is None and self.context is not None:
            get_plat = getattr(self.context, "get_platform_inst", None)
            if callable(get_plat):
                platform_id = str(job.session_umo).split(":", 1)[0].strip()
                try:
                    if platform_id and get_plat(platform_id) is None:
                        return False
                except Exception:
                    return False

        dur_sec = float(job.metrics.get("duration_sec") or 0.0)
        dur_label = (
            f"约 {dur_sec / 60.0:.1f} 分钟"
            if dur_sec >= 90.0
            else (f"约 {dur_sec:.0f} 秒" if dur_sec > 0.0 else "")
        )
        dur_part = f"（{dur_label}）" if dur_label else ""
        cover_source = str(job.metrics.get("cover_source") or "")
        cover_note = (
            "（封面已回退星光主题，可在画廊一键重绘角色封面）"
            if cover_source == "procedural_fallback"
            else ""
        )
        notice = (
            f"陪伴ASMR《{job.title}》{dur_part}已制作完成，"
            f"可在「陪伴ASMR」WebUI 画廊在线播放或下载。{cover_note}"
        )
        try:
            return await self._send_chain(
                job.session_umo, _build_astrbot_plain_chain(notice)
            )
        except Exception as exc:
            logger.debug(f"[陪伴ASMR] 完成直发通知跳过: {type(exc).__name__}")
            return False

    # -------------------------------------------------------------- Shutdown
    async def shutdown(self) -> None:
        """Cancel all running background render tasks cleanly on plugin terminate()."""
        self._shutdown = True
        for ev in list(self._cancel_events.values()):
            ev.set()
        async with self._slot_cond:
            self._slot_cond.notify_all()
        tasks = [t for t in self._tasks.values() if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._cancel_events.clear()
        self._running_job_ids.clear()
        # Wake all active SSE streams immediately with shutdown sentinel before clearing
        for bucket in list(self._sse_subscribers.values()):
            for q in list(bucket):
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass
        self._sse_subscribers.clear()


__all__ = [
    "AsmrJobRunner",
    "JobConflictError",
    "JobNotFoundError",
    "MAX_SSE_GLOBAL",
    "MAX_SSE_PER_JOB",
    "PluginDisabledError",
    "SseLimitExceededError",
]
