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
import math
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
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


_SEGMENTS_KEY_ARRAY_RE = re.compile(r'"segments"\s*:\s*\[', re.IGNORECASE)


def parse_delivery_cues_arg(raw: Any) -> list[str] | None:
    """Parse delivery_cues from list, JSON array string, comma string, or clear sentinel."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        return [str(c or "").strip() for c in raw if str(c or "").strip()]
    text = str(raw).strip()
    if not text:
        return None
    if text.lower() in ("none", "clear", "[]"):
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(c or "").strip() for c in parsed if str(c or "").strip()]
        except json.JSONDecodeError:
            pass
    return [c.strip() for c in text.replace("，", ",").split(",") if c.strip()]


def _normalize_completed_acts(
    raw: Any,
    total_acts: int,
) -> dict[str, list[dict[str, Any]]]:
    """Normalize persisted per-act checkpoints into ``{str(act_idx): [seg_dict, ...]}``."""
    result: dict[str, list[dict[str, Any]]] = {}
    if isinstance(raw, Mapping):
        for raw_k, raw_v in raw.items():
            if not isinstance(raw_v, list) or not raw_v:
                continue
            try:
                idx = int(str(raw_k).strip())
            except (TypeError, ValueError):
                continue
            if 0 <= idx < total_acts:
                cleaned = [dict(x) for x in raw_v if isinstance(x, Mapping)]
                if cleaned:
                    result[str(idx)] = cleaned
    elif isinstance(raw, list):
        for idx, raw_v in enumerate(raw):
            if idx >= total_acts:
                break
            if isinstance(raw_v, list) and raw_v:
                cleaned = [dict(x) for x in raw_v if isinstance(x, Mapping)]
                if cleaned:
                    result[str(idx)] = cleaned
    return result


def _salvage_truncated_json_array(raw_text: str) -> list[dict[str, Any]]:
    """Recover complete JSON object items from a truncated segment array."""
    text = str(raw_text or "").strip()
    if not text:
        return []
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)(?:```|$)", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    seg_match = _SEGMENTS_KEY_ARRAY_RE.search(text)
    arr_pos = (seg_match.end() - 1) if seg_match is not None else text.find("[")
    if arr_pos == -1:
        return []
    decoder = json.JSONDecoder()
    idx = arr_pos + 1
    n = len(text)
    recovered: list[dict[str, Any]] = []
    while idx < n:
        while idx < n and text[idx] in " \t\r\n,":
            idx += 1
        if idx >= n or text[idx] == "]":
            break
        try:
            obj, end_idx = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict) and str(obj.get("text_spoken") or "").strip():
            recovered.append(obj)
        idx = end_idx
    return recovered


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
    salvaged = _salvage_truncated_json_array(text)
    if salvaged:
        return salvaged
    return None


def _plan_acts_for_duration(
    target_duration_min: float,
    act_count: int = 0,
) -> list[tuple[str, int]]:
    """Plan balanced multi-act segment budgets for long-form ASMR scripting."""
    raw_dur = float(target_duration_min)
    if not math.isfinite(raw_dur) or raw_dur <= 0.0:
        raise ValueError(
            f"target_duration_min 必须为大于 0 的有限数值，收到 {target_duration_min!r}"
        )
    eff_dur = max(1.0, raw_dur)
    # ~5.6 spoken lines/min (~10.7s/line including natural 1.2-2.0s pauses)
    est_total = max(6, int(round(eff_dur * 5.6)))
    if act_count and int(act_count) > 0:
        n_acts = max(1, min(12, int(act_count)))
    else:
        # Keep each act around 16-24 lines so LLM JSON output never truncates
        if est_total <= 22:
            n_acts = 1
        else:
            n_acts = max(2, min(12, int(round(est_total / 20.0))))

    base_per_act = max(3, est_total // n_acts)
    remainder = max(0, est_total - base_per_act * n_acts)

    arc_templates = (
        "入耳轻唤与温柔安抚",
        "呼吸同步与放松沉静",
        "贴耳沉浸核心陪伴",
        "轻柔延展与情绪升温",
        "语速渐缓与深眠引导",
        "耳畔轻声晚安收尾",
    )
    plans: list[tuple[str, int]] = []
    for i in range(n_acts):
        seg_n = base_per_act + (1 if i < remainder else 0)
        if n_acts == 1:
            label = "完整贴耳陪伴篇"
        elif i == 0:
            label = f"第 1 幕 · {arc_templates[0]}"
        elif i == n_acts - 1:
            label = f"第 {i + 1} 幕 · {arc_templates[-1]}"
        else:
            mid_idx = 1 + ((i - 1) % (len(arc_templates) - 2))
            label = f"第 {i + 1} 幕 · {arc_templates[mid_idx]}"
        plans.append((label, seg_n))
    return plans


def _apply_segment_patch(old: AsmrSegment, patch: Mapping[str, Any]) -> AsmrSegment:
    """Apply an explicit partial edit mapping onto an existing AsmrSegment."""
    def _omitted(val: Any) -> bool:
        return val is None or (isinstance(val, str) and not val.strip())

    def _opt_float(val: Any, fallback: float, field_name: str) -> float:
        if _omitted(val):
            return fallback
        num = float(val)
        if not math.isfinite(num):
            raise ValueError(f"{field_name} 必须为有限数值，收到 {val!r}")
        return num

    text_spoken = patch.get("text_spoken")
    text_subtitle_primary = patch.get("text_subtitle_primary")
    text_subtitle_secondary = patch.get("text_subtitle_secondary")
    pause_after_sec = patch.get("pause_after_sec")
    pan_start_deg = patch.get("pan_start_deg")
    pan_end_deg = patch.get("pan_end_deg")
    distance_m = patch.get("distance_m")
    has_distance_end = "distance_end_m" in patch
    distance_end_m = patch.get("distance_end_m")
    elevation_deg = patch.get("elevation_deg")
    emotion = patch.get("emotion")
    whisper_hint = patch.get("whisper_hint")
    voice_style = patch.get("voice_style")
    delivery_cues = patch.get("delivery_cues")
    voice_gain_db = patch.get("voice_gain_db")
    tts_provider_override = patch.get("tts_provider_override")
    voice_override = patch.get("voice_override")
    force_new_take = bool(patch.get("force_new_take", False))

    new_spoken = old.text_spoken if _omitted(text_spoken) else str(text_spoken)
    if not _omitted(text_subtitle_primary):
        new_sub_primary = str(text_subtitle_primary)
    elif not _omitted(text_spoken) and old.text_subtitle_primary == old.text_spoken:
        new_sub_primary = new_spoken
    else:
        new_sub_primary = old.text_subtitle_primary

    if has_distance_end:
        if _omitted(distance_end_m):
            new_dist_end = None
        else:
            new_dist_end = float(distance_end_m)
            if not math.isfinite(new_dist_end):
                raise ValueError(f"distance_end_m 必须为有限数值，收到 {distance_end_m!r}")
    else:
        new_dist_end = old.distance_end_m

    parsed_cues = parse_delivery_cues_arg(delivery_cues)
    new_cues: list[str] = list(old.delivery_cues) if parsed_cues is None else parsed_cues

    return AsmrSegment(
        index=old.index,
        text_spoken=new_spoken,
        text_subtitle_primary=new_sub_primary,
        text_subtitle_secondary=(
            old.text_subtitle_secondary
            if text_subtitle_secondary is None
            else str(text_subtitle_secondary)
        ),
        pause_after_sec=_opt_float(pause_after_sec, old.pause_after_sec, "pause_after_sec"),
        pan_start_deg=_opt_float(pan_start_deg, old.pan_start_deg, "pan_start_deg"),
        pan_end_deg=_opt_float(pan_end_deg, old.pan_end_deg, "pan_end_deg"),
        distance_m=_opt_float(distance_m, old.distance_m, "distance_m"),
        distance_end_m=new_dist_end,
        elevation_deg=_opt_float(elevation_deg, old.elevation_deg, "elevation_deg"),
        emotion=old.emotion if _omitted(emotion) else str(emotion).strip(),
        whisper_hint=old.whisper_hint if whisper_hint is None else str(whisper_hint),
        voice_style=old.voice_style if _omitted(voice_style) else str(voice_style).strip(),
        delivery_cues=new_cues,
        voice_gain_db=_opt_float(voice_gain_db, old.voice_gain_db, "voice_gain_db"),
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

    async def _await_finishing_tail_if_terminal(self, job_id: str) -> None:
        """Wait briefly if DB already recorded a terminal state while cleanup tail winds down."""
        task = self._tasks.get(job_id)
        if task is None or task.done() or job_id in self._reserved_job_ids:
            return
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is not None and job.status in ("completed", "failed", "cancelled"):
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass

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
        notify_on_complete: bool = True,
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
                clean_umo = str(session_umo or "").strip()
                if clean_umo and clean_umo != job.session_umo:
                    job.session_umo = clean_umo
                job.progress = RenderProgress(
                    job_id=job.job_id,
                    stage="queued",
                    progress_percent=0.0,
                    current_segment=0,
                    total_segments=len(sb.segments),
                    message="已加入渲染队列",
                    updated_at=time.time(),
                )
                await self.job_store.update_job_storyboard(
                    job.job_id,
                    sb,
                    session_umo=job.session_umo if clean_umo else None,
                )
                await self.job_store.update_job_progress(
                    job.job_id, job.progress, status="queued", allow_from_terminal=True
                )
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
                    notify_on_complete=bool(notify_on_complete),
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

    async def _draft_multi_act_segments_via_llm(
        self,
        *,
        job_id: str,
        theme: str,
        preset_name: str,
        language_pair: str,
        target_duration_min: float,
        default_distance_m: float,
        act_count: int = 0,
        completed_acts: Mapping[str, list[dict[str, Any]]] | list[list[dict[str, Any]]] | None = None,
        cancel_event: asyncio.Event | None = None,
        on_act_progress: Callable[[int, int, int, str], Awaitable[None]] | None = None,
        on_act_saved: Callable[[dict[str, list[dict[str, Any]]], list[str]], Awaitable[None]] | None = None,
    ) -> tuple[list[AsmrSegment], dict[str, list[dict[str, Any]]], list[str], list[int]]:
        """Draft a long-form ASMR script across indexed acts with per-act retry,
        continuity handoff, indexed checkpoint resume, and truncated-JSON salvage."""
        if self.llm_scripter is None:
            return [], {}, ["未配置分镜编剧 LLM"], []

        plans = _plan_acts_for_duration(target_duration_min, act_count=act_count)
        total_acts = len(plans)
        acts_map = _normalize_completed_acts(completed_acts, total_acts)

        warnings: list[str] = []
        failed_act_indices: list[int] = []
        system_prompt = (
            "你是一位细腻的 3D ASMR 分镜编剧。仅输出合法 JSON 数组，严禁输出任何多余文字。"
            "每个元素字段：text_spoken（35-70字自然贴耳台词，可用半角[...]写语气/呼吸，禁用圆括号）、"
            "text_subtitle_secondary（双语译文；同语言时可留空）、"
            "pause_after_sec（常规 0.8-1.8，深眠收尾 1.8-2.8，绝不拉长停顿凑时长）、"
            "pan_start_deg（-80..80，单侧 ±60..±80 连续驻留 1-3 句再慢滑）、pan_end_deg、"
            "distance_m（0.12-0.24）、distance_end_m、elevation_deg（-20..20）、"
            "voice_style（全程保持一致如 whisper）、delivery_cues（如 [\"soft\",\"exhale\"]）。"
            "text_subtitle_primary 与 text_spoken 相同时请省略以省 token。"
        )

        def _drafted_count() -> int:
            return sum(len(items) for items in acts_map.values())

        def _prev_tail_segments(cur_act_idx: int) -> list[AsmrSegment]:
            for prev_idx in range(cur_act_idx - 1, -1, -1):
                saved_list = acts_map.get(str(prev_idx))
                if not saved_list:
                    continue
                tail_objs: list[AsmrSegment] = []
                for item in saved_list[-2:]:
                    try:
                        tail_objs.append(AsmrSegment.from_dict(dict(item), default_index=0))
                    except ValueError:
                        continue
                if tail_objs:
                    return tail_objs
            return []

        for act_idx in range(total_acts):
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("Multi-act scripting cancelled")

            act_key = str(act_idx)
            if act_key in acts_map and acts_map[act_key]:
                continue

            act_label, seg_budget = plans[act_idx]
            if on_act_progress is not None:
                await on_act_progress(act_idx + 1, total_acts, _drafted_count(), act_label)

            continuity_hint = ""
            tail = _prev_tail_segments(act_idx)
            if tail:
                tail_lines = " / ".join(s.text_spoken[:42] for s in tail)
                last_seg = tail[-1]
                continuity_hint = (
                    f"上一幕收尾台词：「{tail_lines}」；"
                    f"上一幕结束耳位 pan={last_seg.pan_end_deg:.0f}°, "
                    f"distance={last_seg.distance_end_m or last_seg.distance_m:.2f}m，"
                    f"voice_style={last_seg.voice_style}，请自然衔接。"
                )

            user_prompt = (
                f"主题与导演要求：「{theme}」；氛围预设：「{preset_name}」；"
                f"语言搭配：{language_pair}；目标全片时长约 {target_duration_min:.1f} 分钟。\n"
                f"当前编写【{act_label}】（共 {total_acts} 幕），"
                f"请输出 {seg_budget} 句连续分镜（默认距离约 {default_distance_m:.2f}m）。"
                f"{continuity_hint}"
            )

            act_segments: list[AsmrSegment] = []
            last_err = ""
            for attempt in range(2):
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("Multi-act scripting cancelled")
                try:
                    raw = await asyncio.wait_for(
                        self.llm_scripter(system_prompt, user_prompt),
                        timeout=60.0,
                    )
                    parsed = _extract_json_array_or_object(raw)
                    if isinstance(parsed, Mapping) and isinstance(parsed.get("segments"), list):
                        parsed = parsed["segments"]
                    if isinstance(parsed, list):
                        for item in parsed:
                            if not isinstance(item, Mapping):
                                continue
                            try:
                                seg = AsmrSegment.from_dict(
                                    dict(item),
                                    default_index=len(act_segments),
                                )
                                act_segments.append(seg)
                            except ValueError:
                                continue
                    if act_segments:
                        break
                    last_err = "返回内容未包含有效分镜数组"
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    logger.debug(
                        f"[陪伴ASMR] 任务 {job_id} {act_label} 第 1 次编剧失败 ({last_err})，自动重试"
                    )

            if act_segments:
                acts_map[act_key] = [s.to_dict() for s in act_segments]
                if on_act_saved is not None:
                    await on_act_saved(dict(acts_map), list(warnings))
            else:
                failed_act_indices.append(act_idx)
                warnings.append(f"{act_label} 编剧失败（{last_err or '空输出'}）")
                logger.warning(
                    f"[陪伴ASMR] 任务 {job_id} {act_label} 重试后仍为空，已记录缺失幕索引 {act_idx}"
                )

        # Assemble strictly in act order 0..total_acts-1 and re-index cleanly 0..N-1
        assembled: list[AsmrSegment] = []
        for act_idx in range(total_acts):
            saved_list = acts_map.get(str(act_idx))
            if not saved_list:
                continue
            for item in saved_list:
                try:
                    assembled.append(
                        AsmrSegment.from_dict(dict(item), default_index=len(assembled))
                    )
                except ValueError:
                    continue
        for idx, seg in enumerate(assembled):
            seg.index = idx
        return assembled, acts_map, warnings, failed_act_indices

    async def submit_delegated_script_job(
        self,
        *,
        theme: str,
        title: str = "",
        preset_id: str = "sleep_whisper",
        language_pair: str = "ja-zh",
        target_duration_min: float = 12.0,
        act_count: int = 0,
        visual_theme: str = "",
        audio_layers: list[Any] | None = None,
        foley_cues: list[Any] | None = None,
        mix_mode: str = "",
        room_preset: str = "",
        allow_long_pauses: bool = False,
        owner_id: str = "",
        session_umo: str = "",
        auto_deliver: bool | None = None,
        job_id: str | None = None,
        _pre_reserved: bool = False,
    ) -> AsmrJob:
        """Create a background multi-act delegated scripting + rendering job immediately (<100ms)."""
        cfg = self.config_manager.get_config()
        if not bool(cfg.get("general", {}).get("enabled", True)):
            raise PluginDisabledError("陪伴ASMR 工坊当前已在配置中暂停，请先开启总开关。")
        if self._shutdown:
            raise RuntimeError("ASMR job runner is shutting down")
        clean_theme = str(theme or "").strip()
        if not clean_theme:
            raise ValueError("分幕编剧模式必须提供 theme（主题/导演大纲）")
        if self.llm_scripter is None:
            raise RuntimeError("当前未连接可用的剧本 LLM 通道，请直接传入 segments_json 或 acts_json。")

        eff_dur = float(target_duration_min)
        if not math.isfinite(eff_dur) or eff_dur <= 0.0:
            raise ValueError(f"target_duration_min 必须为大于 0 的有限数值，收到 {target_duration_min!r}")

        own_reservation = False
        if job_id and not _pre_reserved:
            if self.is_job_active(job_id):
                raise JobConflictError(f"任务 {job_id} 正在执行中，请先等待或取消。")
            self._reserved_job_ids.add(job_id)
            own_reservation = True

        try:
            await self.job_store.initialize()
            eff_preset_id = str(preset_id or "sleep_whisper").strip() or "sleep_whisper"
            base_preset = get_preset(
                "sleep_whisper" if eff_preset_id == "custom" else eff_preset_id
            )
            eff_lang = str(language_pair or "ja-zh").strip() or "ja-zh"
            clean_title = str(title or "").strip() or f"{base_preset.name_zh} · {clean_theme[:20]}"

            overrides: dict[str, Any] = {}
            if visual_theme and str(visual_theme).strip():
                overrides["video"] = {"visual_theme": str(visual_theme).strip()}
            sc_ov: dict[str, Any] = {}
            if mix_mode and str(mix_mode).strip():
                sc_ov["mix_mode"] = str(mix_mode).strip()
            if room_preset and str(room_preset).strip():
                sc_ov["room_preset"] = str(room_preset).strip()
            if sc_ov:
                overrides["soundscape"] = sc_ov

            binaural, soundscape, subtitle_style, video = build_configs_from_plugin_and_preset(
                cfg,
                preset_id=eff_preset_id,
                overrides=overrides,
            )

            role_name = ""
            if self.cep_bridge is not None and self.cep_bridge.is_connected:
                try:
                    role_info = await self.cep_bridge.get_active_role_identity(user_id=owner_id)
                    role_name = str(role_info.get("display_name") or "").strip()
                except Exception:
                    role_name = ""

            if auto_deliver is None:
                auto_deliver = bool(cfg.get("video_delivery", {}).get("auto_deliver_chat", True))

            plans = _plan_acts_for_duration(eff_dur, act_count=act_count)
            existing = await self.job_store.get_job(job_id) if job_id else None
            prior_acts: dict[str, list[dict[str, Any]]] = {}
            if existing is not None and isinstance(existing.storyboard.metadata, Mapping):
                ds_prev = existing.storyboard.metadata.get("delegated_script")
                if isinstance(ds_prev, Mapping):
                    prior_acts = _normalize_completed_acts(
                        ds_prev.get("completed_acts"), len(plans)
                    )

            placeholder_sb = AsmrStoryboard(
                title=clean_title,
                subtitle=base_preset.tagline_zh,
                preset_id=eff_preset_id,
                language_pair=eff_lang,
                role_name=role_name,
                target_duration_min=eff_dur,
                segments=[
                    AsmrSegment(index=0, text_spoken="（后台分幕编剧中……）", pause_after_sec=1.0)
                ],
                binaural=binaural,
                soundscape=soundscape,
                subtitle_style=subtitle_style,
                video=video,
                audio_layers=list(audio_layers or ()),
                foley_cues=list(foley_cues or ()),
                allow_long_pauses=bool(allow_long_pauses),
                metadata={
                    "delegated_script": {
                        "pending": True,
                        "theme": clean_theme,
                        "act_count": len(plans),
                        "requested_act_count": int(act_count or 0),
                        "completed_acts": prior_acts,
                    }
                },
                enforce_pacing=False,
            )

            init_prog = RenderProgress(
                job_id=job_id or "",
                stage="scripting",
                progress_percent=2.0,
                current_segment=0,
                total_segments=sum(n for _, n in plans),
                message=f"已加入后台分幕编剧队列（计划 {len(plans)} 幕）",
                updated_at=time.time(),
            )

            if existing is not None:
                job = existing
                job.storyboard = placeholder_sb
                job.status = "scripting"
                job.error = ""
                init_prog.job_id = job.job_id
                job.progress = init_prog
                clean_umo = str(session_umo or "").strip()
                if clean_umo and clean_umo != job.session_umo:
                    job.session_umo = clean_umo
                await self.job_store.update_job_storyboard(
                    job.job_id,
                    placeholder_sb,
                    session_umo=job.session_umo if clean_umo else None,
                )
                await self.job_store.update_job_progress(
                    job.job_id,
                    init_prog,
                    status="scripting",
                    allow_from_terminal=True,
                )
            else:
                job = AsmrJob(
                    job_id=job_id or "",
                    storyboard=placeholder_sb,
                    status="scripting",
                    owner_id=str(owner_id or "").strip(),
                    session_umo=str(session_umo or "").strip(),
                )
                init_prog.job_id = job.job_id
                job.progress = init_prog
                await self.job_store.create_job(job)

            cancel_event = asyncio.Event()
            self._cancel_events[job.job_id] = cancel_event
            self._publish_sse(job.job_id, "progress", init_prog.to_dict())

            task = asyncio.create_task(
                self._execute_delegated_script_job(
                    job.job_id,
                    placeholder_sb,
                    theme=clean_theme,
                    preset_name=base_preset.name_zh,
                    default_distance_m=base_preset.default_distance_m,
                    act_count=int(act_count or 0),
                    completed_acts=prior_acts,
                    owner_id=job.owner_id,
                    session_umo=job.session_umo,
                    auto_deliver=bool(auto_deliver),
                    cancel_event=cancel_event,
                ),
                name=f"asmr_script_{job.job_id}",
            )
            self._tasks[job.job_id] = task
            task.add_done_callback(
                lambda t, jid=job.job_id, cev=cancel_event: self._cleanup_task_ref(jid, t, cev)
            )
            return job
        finally:
            if own_reservation and job_id:
                self._reserved_job_ids.discard(job_id)

    async def rerecord_segments(
        self,
        job_id: str,
        edits: Sequence[Mapping[str, Any]],
        *,
        auto_deliver: bool = False,
        session_umo: str = "",
    ) -> tuple[AsmrJob, list[int]]:
        """Atomically edit one or more segments and enqueue a single checkpoint-reusing re-render."""
        clean_id = str(job_id or "").strip()
        if not clean_id:
            raise ValueError("job_id 不能为空")
        if not edits:
            raise ValueError("edits 不能为空，至少需要修改 1 条分镜")
        await self._await_finishing_tail_if_terminal(clean_id)
        if self.is_job_active(clean_id):
            raise JobConflictError(f"任务 {clean_id} 正在渲染中，无法同时重录分镜。")
        self._reserved_job_ids.add(clean_id)
        try:
            await self.job_store.initialize()
            job = await self.job_store.get_job(clean_id)
            if job is None:
                raise JobNotFoundError(f"任务不存在: {clean_id}")

            meta = job.storyboard.metadata if isinstance(job.storyboard.metadata, Mapping) else {}
            ds_meta = meta.get("delegated_script")
            if isinstance(ds_meta, Mapping) and ds_meta.get("pending"):
                raise JobConflictError(
                    f"任务 {clean_id} 尚处于后台分幕编剧未完成状态，请先调用 asmr_manage_job(action='retry', job_id='{clean_id}') 完成分幕编剧后再重录分镜。"
                )

            sb = job.storyboard
            new_segments = list(sb.segments)
            modified_indices: list[int] = []

            for edit_item in edits:
                if not isinstance(edit_item, Mapping):
                    raise ValueError("edits 中每一项必须为 JSON 对象")
                raw_idx = edit_item.get("segment_index")
                if raw_idx is None or isinstance(raw_idx, bool):
                    raise ValueError("每条编辑记录必须提供整数 segment_index")
                seg_idx = int(raw_idx)
                if seg_idx < 0 or seg_idx >= len(new_segments):
                    raise IndexError(
                        f"分镜索引 {seg_idx} 越界（有效范围 0..{len(new_segments) - 1}）"
                    )
                new_segments[seg_idx] = _apply_segment_patch(new_segments[seg_idx], edit_item)
                if seg_idx not in modified_indices:
                    modified_indices.append(seg_idx)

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
            eff_umo = str(session_umo or job.session_umo or "").strip()
            submitted = await self.submit_storyboard(
                updated_sb,
                owner_id=job.owner_id,
                session_umo=eff_umo,
                auto_deliver=bool(auto_deliver),
                notify_on_complete=bool(auto_deliver),
                job_id=job.job_id,
                _pre_reserved=True,
            )
            return submitted, sorted(modified_indices)
        finally:
            self._reserved_job_ids.discard(clean_id)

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
        session_umo: str = "",
    ) -> AsmrJob:
        """Edit one segment and enqueue a checkpoint-reusing re-render."""
        patch: dict[str, Any] = {
            "segment_index": int(segment_index),
            "text_spoken": text_spoken,
            "text_subtitle_primary": text_subtitle_primary,
            "text_subtitle_secondary": text_subtitle_secondary,
            "pause_after_sec": pause_after_sec,
            "pan_start_deg": pan_start_deg,
            "pan_end_deg": pan_end_deg,
            "distance_m": distance_m,
            "elevation_deg": elevation_deg,
            "emotion": emotion,
            "whisper_hint": whisper_hint,
            "voice_style": voice_style,
            "delivery_cues": delivery_cues,
            "voice_gain_db": voice_gain_db,
            "tts_provider_override": tts_provider_override,
            "voice_override": voice_override,
            "force_new_take": bool(force_new_take),
        }
        if distance_end_m is not None:
            patch["distance_end_m"] = distance_end_m
        job, _ = await self.rerecord_segments(
            job_id,
            [patch],
            auto_deliver=auto_deliver,
            session_umo=session_umo,
        )
        return job

    async def retry_job(
        self,
        job_id: str,
        *,
        auto_deliver: bool | None = None,
        session_umo: str = "",
    ) -> AsmrJob:
        """Resume a failed or cancelled job reusing all SHA-256 segment checkpoints."""
        cfg = self.config_manager.get_config()
        if not bool(cfg.get("general", {}).get("enabled", True)):
            raise PluginDisabledError("陪伴ASMR 工坊当前已在配置中暂停，请先开启总开关。")
        if self._shutdown:
            raise RuntimeError("ASMR job runner is shutting down")
        clean_id = str(job_id or "").strip()
        if not clean_id:
            raise ValueError("job_id 不能为空")
        await self._await_finishing_tail_if_terminal(clean_id)
        if self.is_job_active(clean_id):
            raise JobConflictError(f"任务 {clean_id} 正在执行中，无需重复续跑。")

        self._reserved_job_ids.add(clean_id)
        try:
            await self.job_store.initialize()
            job = await self.job_store.get_job(clean_id)
            if job is None:
                raise JobNotFoundError(f"任务不存在: {clean_id}")
            if job.status == "completed":
                raise JobConflictError(
                    f"任务 {clean_id} 已渲染完成；如需重发成品请使用 deliver，如需修改单句请使用 asmr_rerecord_segment。"
                )

            eff_umo = str(session_umo or job.session_umo or "").strip()
            meta = job.storyboard.metadata if isinstance(job.storyboard.metadata, Mapping) else {}
            ds_meta = meta.get("delegated_script")
            if isinstance(ds_meta, Mapping) and ds_meta.get("pending"):
                return await self.submit_delegated_script_job(
                    theme=str(ds_meta.get("theme") or job.title),
                    title=job.title,
                    preset_id=job.storyboard.preset_id,
                    language_pair=job.storyboard.language_pair,
                    target_duration_min=job.storyboard.target_duration_min,
                    act_count=int(ds_meta.get("requested_act_count") or 0),
                    visual_theme=job.storyboard.video.visual_theme,
                    audio_layers=list(job.storyboard.audio_layers),
                    foley_cues=list(job.storyboard.foley_cues),
                    mix_mode=job.storyboard.soundscape.mix_mode,
                    room_preset=job.storyboard.soundscape.room_preset,
                    allow_long_pauses=job.storyboard.allow_long_pauses,
                    owner_id=job.owner_id,
                    session_umo=eff_umo,
                    auto_deliver=auto_deliver,
                    job_id=job.job_id,
                    _pre_reserved=True,
                )

            return await self.submit_storyboard(
                job.storyboard,
                owner_id=job.owner_id,
                session_umo=eff_umo,
                auto_deliver=auto_deliver,
                job_id=job.job_id,
                _pre_reserved=True,
            )
        finally:
            self._reserved_job_ids.discard(clean_id)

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
        session_umo: str = "",
        wait: bool = False,
    ) -> AsmrJob:
        """Fast zero-TTS / zero-DSP cover regeneration and video-only remux (-c:a copy)."""
        if self._shutdown:
            raise RuntimeError("ASMR job runner is shutting down")
        clean_id = str(job_id or "").strip()
        if not clean_id:
            raise ValueError("必须提供有效的 job_id")
        await self._await_finishing_tail_if_terminal(clean_id)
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

            clean_umo = str(session_umo or "").strip()
            if clean_umo and clean_umo != job.session_umo:
                job.session_umo = clean_umo
                await self.job_store.update_job_session_umo(clean_id, clean_umo)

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

        orig_task = self._tasks.get(job_id)
        cancel_ev = self._cancel_events.get(job_id)
        if cancel_ev is not None:
            cancel_ev.set()

        if orig_task is not None and not orig_task.done():
            # Wake condition wait immediately if still queued for a concurrency slot
            async with self._slot_cond:
                self._slot_cond.notify_all()
            if job_id not in self._running_job_ids:
                orig_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(orig_task), timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
            if not orig_task.done():
                orig_task.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(orig_task), timeout=3.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

        # Race guard: if a concurrent retry/rerecord took over this job_id while we
        # waited for the previous worker task to wind down, never clobber the new run.
        current_task = self._tasks.get(job_id)
        if (
            (current_task is not None and current_task is not orig_task)
            or job_id in self._reserved_job_ids
        ):
            latest_restarted = await self.job_store.get_job(job_id)
            assert latest_restarted is not None
            return latest_restarted

        latest = await self.job_store.get_job(job_id)
        if latest is not None and latest.status in ("completed", "failed", "cancelled"):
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

    async def _execute_delegated_script_job(
        self,
        job_id: str,
        placeholder_sb: AsmrStoryboard,
        *,
        theme: str,
        preset_name: str,
        default_distance_m: float,
        act_count: int,
        completed_acts: Mapping[str, list[dict[str, Any]]] | list[list[dict[str, Any]]],
        owner_id: str,
        session_umo: str,
        auto_deliver: bool,
        cancel_event: asyncio.Event,
    ) -> None:
        """Run multi-act background scripting and then hand off seamlessly to _execute_job."""
        slot_acquired = False
        terminal_sse: tuple[str, dict[str, Any]] | None = None
        handed_off = False
        plans = _plan_acts_for_duration(
            placeholder_sb.target_duration_min, act_count=act_count
        )
        total_planned_acts = max(1, len(plans))
        planned_total_segments = max(1, sum(n for _, n in plans))
        try:
            await self._acquire_slot(job_id, cancel_event)
            slot_acquired = True

            async def _on_act(
                act_num: int, total_acts: int, drafted_so_far: int, label: str
            ) -> None:
                pct = min(14.0, 2.0 + (12.0 * (act_num - 1) / max(1, total_acts)))
                prog = RenderProgress(
                    job_id=job_id,
                    stage="scripting",
                    progress_percent=round(pct, 1),
                    current_segment=drafted_so_far,
                    total_segments=max(planned_total_segments, drafted_so_far),
                    message=f"正在分幕编剧：{label}（{act_num}/{total_acts}）",
                    updated_at=time.time(),
                )
                await self.job_store.update_job_progress(job_id, prog, status="scripting")
                self._publish_sse(job_id, "progress", prog.to_dict())

            async def _on_act_saved(
                saved_acts: dict[str, list[dict[str, Any]]], cur_warnings: list[str]
            ) -> None:
                ckpt_meta = dict(placeholder_sb.metadata)
                ckpt_ds = dict(ckpt_meta.get("delegated_script") or {})
                ckpt_ds["pending"] = True
                ckpt_ds["completed_acts"] = {
                    str(k): list(v) for k, v in saved_acts.items()
                }
                ckpt_ds["warnings"] = list(cur_warnings)
                ckpt_meta["delegated_script"] = ckpt_ds
                ckpt_sb = AsmrStoryboard(
                    title=placeholder_sb.title,
                    subtitle=placeholder_sb.subtitle,
                    preset_id=placeholder_sb.preset_id,
                    language_pair=placeholder_sb.language_pair,
                    role_name=placeholder_sb.role_name,
                    target_duration_min=placeholder_sb.target_duration_min,
                    segments=list(placeholder_sb.segments),
                    binaural=placeholder_sb.binaural,
                    soundscape=placeholder_sb.soundscape,
                    subtitle_style=placeholder_sb.subtitle_style,
                    video=placeholder_sb.video,
                    audio_layers=list(placeholder_sb.audio_layers),
                    foley_cues=list(placeholder_sb.foley_cues),
                    allow_long_pauses=placeholder_sb.allow_long_pauses,
                    metadata=ckpt_meta,
                    enforce_pacing=False,
                )
                await self.job_store.update_job_storyboard(job_id, ckpt_sb)

            (
                segments,
                acts_map,
                script_warnings,
                failed_act_indices,
            ) = await self._draft_multi_act_segments_via_llm(
                job_id=job_id,
                theme=theme,
                preset_name=preset_name,
                language_pair=placeholder_sb.language_pair,
                target_duration_min=placeholder_sb.target_duration_min,
                default_distance_m=default_distance_m,
                act_count=act_count,
                completed_acts=completed_acts,
                cancel_event=cancel_event,
                on_act_progress=_on_act,
                on_act_saved=_on_act_saved,
            )

            # Persist indexed checkpointed acts in metadata so retry can resume missing acts only
            updated_meta = dict(placeholder_sb.metadata)
            ds_info = dict(updated_meta.get("delegated_script") or {})
            ds_info["completed_acts"] = {str(k): list(v) for k, v in acts_map.items()}
            ds_info["failed_acts"] = list(failed_act_indices)
            ds_info["warnings"] = list(script_warnings)

            failed_ratio = len(failed_act_indices) / float(total_planned_acts)
            critical_edge_missing = total_planned_acts >= 2 and (
                0 in failed_act_indices or (total_planned_acts - 1) in failed_act_indices
            )
            too_incomplete = (
                not segments
                or (total_planned_acts >= 2 and (failed_ratio > 0.30 or critical_edge_missing))
            )

            if too_incomplete:
                ds_info["pending"] = True
                updated_meta["delegated_script"] = ds_info
                missing_labels = ", ".join(f"第{idx + 1}幕" for idx in failed_act_indices)
                reason_tail = (
                    "；".join(script_warnings[:3]) if script_warnings else "LLM 返回空内容"
                )
                err_msg = (
                    f"分幕编剧未达完整度要求（已完成 {len(acts_map)}/{total_planned_acts} 幕"
                    + (f"，缺失 {missing_labels}" if missing_labels else "")
                    + f"：{reason_tail}），已完成幕已断点保存，请调用 asmr_manage_job(action='retry') 补齐缺失幕。"
                )
                failed_sb = AsmrStoryboard(
                    title=placeholder_sb.title,
                    subtitle=placeholder_sb.subtitle,
                    preset_id=placeholder_sb.preset_id,
                    language_pair=placeholder_sb.language_pair,
                    role_name=placeholder_sb.role_name,
                    target_duration_min=placeholder_sb.target_duration_min,
                    segments=list(placeholder_sb.segments),
                    binaural=placeholder_sb.binaural,
                    soundscape=placeholder_sb.soundscape,
                    subtitle_style=placeholder_sb.subtitle_style,
                    video=placeholder_sb.video,
                    audio_layers=list(placeholder_sb.audio_layers),
                    foley_cues=list(placeholder_sb.foley_cues),
                    allow_long_pauses=placeholder_sb.allow_long_pauses,
                    metadata=updated_meta,
                    enforce_pacing=False,
                )
                await self.job_store.update_job_storyboard(job_id, failed_sb)
                await self.job_store.fail_job(job_id, err_msg)
                terminal_sse = (
                    "failed",
                    {
                        "job_id": job_id,
                        "stage": "failed",
                        "progress_percent": 0.0,
                        "message": err_msg[:240],
                        "updated_at": time.time(),
                    },
                )
                return

            # Gently clamp excessive uncovered pauses when LLM slipped without allow_long_pauses
            if not placeholder_sb.allow_long_pauses and len(segments) >= 2:
                probe_sb = AsmrStoryboard(
                    title=placeholder_sb.title,
                    subtitle=placeholder_sb.subtitle,
                    preset_id=placeholder_sb.preset_id,
                    language_pair=placeholder_sb.language_pair,
                    role_name=placeholder_sb.role_name,
                    target_duration_min=placeholder_sb.target_duration_min,
                    segments=segments,
                    binaural=placeholder_sb.binaural,
                    soundscape=placeholder_sb.soundscape,
                    subtitle_style=placeholder_sb.subtitle_style,
                    video=placeholder_sb.video,
                    audio_layers=list(placeholder_sb.audio_layers),
                    foley_cues=list(placeholder_sb.foley_cues),
                    allow_long_pauses=False,
                    metadata=updated_meta,
                    enforce_pacing=False,
                )
                clamped_cnt = 0
                for seg in segments[:-1]:
                    covered = probe_sb._foley_covered_pause_sec(seg.index, seg.pause_after_sec)
                    uncovered = seg.pause_after_sec - covered
                    if uncovered > 3.5:
                        seg.pause_after_sec = round(covered + 3.5, 2)
                        clamped_cnt += 1
                if clamped_cnt:
                    script_warnings.append(
                        f"已柔和收敛 {clamped_cnt} 处无拟音覆盖的超长停顿至 <=3.5s"
                    )

            ds_info["pending"] = False
            ds_info["warnings"] = list(script_warnings)
            ds_info["assembled_segment_count"] = len(segments)
            updated_meta["delegated_script"] = ds_info

            final_sb = AsmrStoryboard(
                title=placeholder_sb.title,
                subtitle=placeholder_sb.subtitle,
                preset_id=placeholder_sb.preset_id,
                language_pair=placeholder_sb.language_pair,
                role_name=placeholder_sb.role_name,
                target_duration_min=placeholder_sb.target_duration_min,
                segments=segments,
                binaural=placeholder_sb.binaural,
                soundscape=placeholder_sb.soundscape,
                subtitle_style=placeholder_sb.subtitle_style,
                video=placeholder_sb.video,
                audio_layers=list(placeholder_sb.audio_layers),
                foley_cues=list(placeholder_sb.foley_cues),
                allow_long_pauses=placeholder_sb.allow_long_pauses,
                metadata=updated_meta,
                enforce_pacing=False,
            )
            await self.job_store.update_job_storyboard(job_id, final_sb)
            warn_suffix = (
                f"（提示：{'；'.join(script_warnings[:2])}）" if script_warnings else ""
            )
            ready_prog = RenderProgress(
                job_id=job_id,
                stage="scripting",
                progress_percent=15.0,
                current_segment=0,
                total_segments=len(segments),
                message=f"分幕编剧完成（共 {len(acts_map)}/{total_planned_acts} 幕 / {len(segments)} 句），开始录制渲染…{warn_suffix}",
                updated_at=time.time(),
                metrics={"script_warnings": list(script_warnings)} if script_warnings else {},
            )
            await self.job_store.update_job_progress(job_id, ready_prog, status="queued")
            self._publish_sse(job_id, "progress", ready_prog.to_dict())

            # Release slot before handing off cleanly to _execute_job (which re-acquires & cleans up)
            await self._release_slot(job_id)
            slot_acquired = False
            handed_off = True
            await self._execute_job(
                job_id,
                final_sb,
                owner_id=owner_id,
                session_umo=session_umo,
                auto_deliver=auto_deliver,
                notify_on_complete=True,
                cancel_event=cancel_event,
            )
        except asyncio.CancelledError:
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
            logger.error(f"[陪伴ASMR] 任务 {job_id} 分幕编剧失败: {type(exc).__name__}: {exc}")
            try:
                await self.job_store.fail_job(job_id, f"分幕编剧失败: {exc}")
            except Exception:
                pass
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
            if slot_acquired:
                await self._release_slot(job_id)
            if not handed_off:
                cur_task = asyncio.current_task()
                if self._tasks.get(job_id) is cur_task:
                    self._tasks.pop(job_id, None)
                if self._cancel_events.get(job_id) is cancel_event:
                    self._cancel_events.pop(job_id, None)
                if terminal_sse is not None:
                    self._publish_sse(job_id, terminal_sse[0], terminal_sse[1])

    async def _execute_job(
        self,
        job_id: str,
        storyboard: AsmrStoryboard,
        *,
        owner_id: str,
        session_umo: str,
        auto_deliver: bool,
        notify_on_complete: bool = True,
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

            if session_umo and notify_on_complete:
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
    "parse_delivery_cues_arg",
]
