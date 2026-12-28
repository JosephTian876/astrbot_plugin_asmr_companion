"""Multi-TTS native AstrBot provider adapter with ordered failover.

Directly calls AstrBot native TTS providers via:
- ``context.get_provider_by_id(pid)``
- ``context.get_using_tts_provider_async(umo=...)`` / ``get_using_tts_provider(umo=...)``
- ``context.get_all_tts_providers()``
- ``provider.get_audio(text)``

Zero plaintext secret scraping from cmd_config.json, zero stdlib logging,
zero print(), zero blocking file/wave I/O inside async def.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import os
import tempfile
import wave
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ._log import logger
from ..core.binaural_dsp import ensure_mono, resample_audio, sanitize_audio
from ..core.models import AsmrSegment
from ..core.pipeline import SynthesizedAudio, read_pcm_wav_sync
from ..core.video_renderer import decode_audio_bytes_to_wav
from ..core.vocal_cues import (
    format_text_for_tts_provider,
    is_whisper_hint_active,
    resolve_provider_chain_for_style,
)


@dataclass(frozen=True, slots=True)
class TtsProviderDescriptor:
    """Safe, secret-free metadata describing an AstrBot TTS provider."""

    id: str
    type: str
    is_primary: bool
    is_fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "is_primary": self.is_primary,
            "is_fallback": self.is_fallback,
        }


def _extract_provider_id(provider: Any, fallback_id: str = "") -> str:
    meta_fn = getattr(provider, "meta", None)
    if callable(meta_fn):
        try:
            meta = meta_fn()
            pid = getattr(meta, "id", None)
            if isinstance(pid, str) and pid.strip():
                return pid.strip()
        except Exception:
            pass
    cfg = getattr(provider, "provider_config", None)
    if isinstance(cfg, Mapping):
        pid = cfg.get("id")
        if isinstance(pid, str) and pid.strip():
            return pid.strip()
    pid = getattr(provider, "id", None)
    if isinstance(pid, str) and pid.strip():
        return pid.strip()
    return str(fallback_id or "").strip()


def _extract_provider_type(provider: Any) -> str:
    meta_fn = getattr(provider, "meta", None)
    if callable(meta_fn):
        try:
            meta = meta_fn()
            ptype = getattr(meta, "type", None)
            if isinstance(ptype, str) and ptype.strip():
                return ptype.strip()
        except Exception:
            pass
    cfg = getattr(provider, "provider_config", None)
    if isinstance(cfg, Mapping):
        ptype = cfg.get("type")
        if isinstance(ptype, str) and ptype.strip():
            return ptype.strip()
    return type(provider).__name__


def _read_audio_file_sync(path: str | Path) -> tuple[bytes, str]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"TTS provider returned missing audio file: {p.name}")
    data = p.read_bytes()
    if not data:
        raise ValueError(f"TTS provider returned empty audio file: {p.name}")
    suffix = p.suffix.lower().lstrip(".") or "wav"
    return data, suffix


def _decode_wav_bytes_to_mono_sync(raw_bytes: bytes, target_sr: int) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        src_sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if channels > 1:
        data = data.reshape(-1, channels)
    mono = ensure_mono(sanitize_audio(data))
    if src_sr != target_sr and mono.size > 0:
        mono = resample_audio(mono, int(src_sr), int(target_sr))
    return mono.astype(np.float32, copy=False), int(target_sr)


def _decode_and_resample_wav_file_sync(path: str | Path, target_sr: int) -> tuple[np.ndarray, int]:
    audio, src_sr = read_pcm_wav_sync(path)
    mono = ensure_mono(sanitize_audio(audio))
    if src_sr != target_sr and mono.size > 0:
        mono = resample_audio(mono, int(src_sr), int(target_sr))
    return mono.astype(np.float32, copy=False), int(target_sr)


def _make_temp_wav_path_sync(temp_dir: Path | None) -> Path:
    base = temp_dir if temp_dir is not None else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="asmr_tts_dec_", suffix=".wav", dir=str(base))
    os.close(fd)
    return Path(tmp_name)


def _unlink_silent_sync(path: str | Path) -> None:
    p = Path(path)
    if p.is_file():
        try:
            p.unlink()
        except OSError:
            pass


def _is_tts_provider_like(provider: Any) -> bool:
    return provider is not None and callable(getattr(provider, "get_audio", None))


class MultiTtsAdapter:
    """Ordered Multi-TTS native AstrBot provider chain with bounded timeout & failover."""

    def __init__(
        self,
        context: Any | None,
        config_getter: Callable[[], Mapping[str, Any]],
        *,
        temp_dir: str | Path | None = None,
    ) -> None:
        self.context = context
        self._config_getter = config_getter
        self._temp_dir = Path(temp_dir) if temp_dir is not None else None

    def _get_tts_config(self) -> Mapping[str, Any]:
        cfg = self._config_getter()
        tts = cfg.get("tts") if isinstance(cfg, Mapping) else {}
        return tts if isinstance(tts, Mapping) else {}

    def _get_binaural_sr(self) -> int:
        cfg = self._config_getter()
        binaural = cfg.get("binaural") if isinstance(cfg, Mapping) else {}
        if isinstance(binaural, Mapping):
            sr = int(binaural.get("sample_rate_hz", 48000))
            if sr in (44100, 48000):
                return sr
        return 48000

    def _get_ffmpeg_path(self) -> str:
        cfg = self._config_getter()
        vid = cfg.get("video_delivery") if isinstance(cfg, Mapping) else {}
        if isinstance(vid, Mapping):
            return str(vid.get("ffmpeg_path") or "").strip()
        return ""

    def _get_live_tts_catalog(self) -> tuple[list[Any], dict[str, Any], bool]:
        """Collect loaded TTS providers without triggering AstrBot get_provider_by_id warnings.

        Returns ``(ordered_providers, providers_by_id, has_authoritative_catalog)``.
        AstrBot's ``context.get_provider_by_id(pid)`` logs an unconditional Core
        ``[WARN] Provider <id> was not found`` whenever an ID is queried before
        ``provider.manager`` finishes loading TTS providers (or after a rename).
        Preferring ``get_all_tts_providers()`` and ``provider_manager.inst_map``
        avoids false startup warnings while preserving full compatibility with
        minimal contexts that only implement ``get_provider_by_id``.
        """
        if self.context is None:
            return [], {}, False

        providers: list[Any] = []
        by_id: dict[str, Any] = {}
        seen_objs: set[int] = set()
        has_catalog = False

        def _register(prov: Any, explicit_id: str = "") -> None:
            if not _is_tts_provider_like(prov):
                return
            pid = _extract_provider_id(prov, explicit_id)
            if pid and pid not in by_id:
                by_id[pid] = prov
            if explicit_id and explicit_id not in by_id:
                by_id[explicit_id] = prov
            if id(prov) not in seen_objs:
                seen_objs.add(id(prov))
                providers.append(prov)

        get_all = getattr(self.context, "get_all_tts_providers", None)
        if callable(get_all):
            has_catalog = True
            try:
                for prov in get_all() or ():
                    _register(prov)
            except Exception:
                pass

        provider_manager = getattr(self.context, "provider_manager", None)
        inst_map = getattr(provider_manager, "inst_map", None) if provider_manager is not None else None
        if isinstance(inst_map, Mapping):
            has_catalog = True
            for map_pid, prov in list(inst_map.items()):
                _register(prov, str(map_pid or "").strip())

        return providers, by_id, has_catalog

    def list_providers(self) -> list[dict[str, Any]]:
        """Enumerate configured AstrBot TTS providers safely (zero secrets, zero boot warnings)."""
        tts_cfg = self._get_tts_config()
        primary_id = str(tts_cfg.get("primary_tts_provider_id") or "").strip()
        fallback_ids = [
            str(x).strip()
            for x in (tts_cfg.get("fallback_tts_provider_ids") or ())
            if str(x).strip()
        ]
        fallback_set = set(fallback_ids)

        if self.context is None:
            return []

        seen_ids: set[str] = set()
        results: list[dict[str, Any]] = []

        def _add(provider: Any, explicit_id: str = "") -> None:
            if not _is_tts_provider_like(provider):
                return
            pid = _extract_provider_id(provider, explicit_id)
            if not pid or pid in seen_ids:
                return
            seen_ids.add(pid)
            desc = TtsProviderDescriptor(
                id=pid,
                type=_extract_provider_type(provider),
                is_primary=(pid == primary_id) if primary_id else (len(results) == 0),
                is_fallback=(pid in fallback_set),
            )
            results.append(desc.to_dict())

        live_providers, live_by_id, has_catalog = self._get_live_tts_catalog()

        if has_catalog:
            for configured_pid in [primary_id, *fallback_ids]:
                if not configured_pid:
                    continue
                prov = live_by_id.get(configured_pid)
                if prov is not None:
                    _add(prov, configured_pid)
            for prov in live_providers:
                _add(prov)
        else:
            get_by_id = getattr(self.context, "get_provider_by_id", None)
            if callable(get_by_id):
                for configured_pid in [primary_id, *fallback_ids]:
                    if not configured_pid:
                        continue
                    try:
                        _add(get_by_id(configured_pid), configured_pid)
                    except Exception:
                        continue

        return results

    async def _resolve_default_tts_provider(self, session_umo: str = "") -> Any | None:
        if self.context is None:
            return None

        get_async = getattr(self.context, "get_using_tts_provider_async", None)
        if callable(get_async):
            for umo_arg in ((session_umo,) if session_umo else ()) + (None,):
                try:
                    prov = await get_async(umo=umo_arg) if umo_arg else await get_async()
                    if _is_tts_provider_like(prov):
                        return prov
                except Exception:
                    continue

        get_sync = getattr(self.context, "get_using_tts_provider", None)
        if callable(get_sync):
            for umo_arg in ((session_umo,) if session_umo else ()) + (None,):
                try:
                    prov = get_sync(umo=umo_arg) if umo_arg else get_sync()
                    if _is_tts_provider_like(prov):
                        return prov
                except Exception:
                    continue

        return None

    async def resolve_provider_chain(
        self,
        segment: AsmrSegment,
        *,
        session_umo: str = "",
    ) -> list[tuple[str, Any]]:
        """Build deduplicated ordered TTS failover chain for a segment."""
        if self.context is None:
            return []

        tts_cfg = self._get_tts_config()
        primary_id = str(tts_cfg.get("primary_tts_provider_id") or "").strip()
        fallback_ids = [
            str(x).strip()
            for x in (tts_cfg.get("fallback_tts_provider_ids") or ())
            if str(x).strip()
        ]
        whisper_pid = str(tts_cfg.get("whisper_provider_id") or "").strip()
        soft_breath_pid = str(tts_cfg.get("soft_breath_provider_id") or "").strip()
        style_provider_map: dict[str, str] = {}
        if whisper_pid:
            style_provider_map["whisper"] = whisper_pid
        if soft_breath_pid:
            style_provider_map["soft_breath"] = soft_breath_pid

        eff_style = str(getattr(segment, "voice_style", "normal") or "normal").strip().lower()
        if eff_style == "normal" and (
            str(segment.emotion or "").strip().lower() in ("whisper", "whispering")
            or is_whisper_hint_active(segment.whisper_hint)
        ):
            eff_style = "whisper"

        ordered_ids = resolve_provider_chain_for_style(
            eff_style,
            segment_provider_override=segment.tts_provider_override,
            style_provider_map=style_provider_map or None,
            primary_provider_id=primary_id,
            fallback_provider_ids=fallback_ids,
        )

        chain: list[tuple[str, Any]] = []
        seen_ids: set[str] = set()
        seen_objs: set[int] = set()

        def _append(pid: str, prov: Any) -> None:
            if not _is_tts_provider_like(prov):
                return
            resolved_id = _extract_provider_id(prov, pid) or pid or f"tts_{len(chain)}"
            if resolved_id in seen_ids or id(prov) in seen_objs:
                return
            seen_ids.add(resolved_id)
            seen_objs.add(id(prov))
            chain.append((resolved_id, prov))

        live_providers, live_by_id, has_catalog = self._get_live_tts_catalog()
        if has_catalog:
            for pid in ordered_ids:
                prov = live_by_id.get(pid)
                if prov is not None:
                    _append(pid, prov)
        else:
            get_by_id = getattr(self.context, "get_provider_by_id", None)
            if callable(get_by_id):
                for pid in ordered_ids:
                    try:
                        prov = get_by_id(pid)
                        if prov is not None:
                            _append(pid, prov)
                    except Exception as exc:
                        logger.warning(
                            f"[陪伴ASMR] 查询 TTS 提供商 {pid!r} 异常: {type(exc).__name__}"
                        )

        default_prov = await self._resolve_default_tts_provider(session_umo)
        if default_prov is not None:
            _append("default_tts", default_prov)

        if not chain and live_providers:
            for prov in live_providers:
                _append("", prov)

        return chain

    async def _invoke_provider_get_audio(
        self,
        provider: Any,
        text: str,
        *,
        voice: str,
        speed: float,
        timeout_sec: float,
        cancel_event: asyncio.Event | None = None,
    ) -> Any:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("TTS synthesis cancelled")

        get_audio_fn = provider.get_audio
        kwargs: dict[str, Any] = {}
        try:
            sig = inspect.signature(get_audio_fn)
            params = sig.parameters
            if voice and "voice" in params:
                kwargs["voice"] = voice
            if "speed" in params:
                kwargs["speed"] = speed
        except (TypeError, ValueError):
            pass

        coro = get_audio_fn(text, **kwargs) if kwargs else get_audio_fn(text)
        if not inspect.isawaitable(coro):
            return coro

        audio_task = asyncio.ensure_future(coro)
        if cancel_event is None:
            return await asyncio.wait_for(audio_task, timeout=timeout_sec)

        cancel_task = asyncio.create_task(cancel_event.wait())
        try:
            done, pending = await asyncio.wait(
                {audio_task, cancel_task},
                timeout=timeout_sec,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

            if cancel_task in done or cancel_event.is_set():
                if not audio_task.done():
                    audio_task.cancel()
                    await asyncio.gather(audio_task, return_exceptions=True)
                elif not audio_task.cancelled():
                    # Retrieve exception to avoid unawaited task warning
                    _ = audio_task.exception()
                raise asyncio.CancelledError("TTS synthesis cancelled")

            if audio_task not in done:
                raise asyncio.TimeoutError(
                    f"TTS provider call exceeded timeout ({timeout_sec:.1f}s)"
                )
            return audio_task.result()
        finally:
            if not cancel_task.done():
                cancel_task.cancel()
                await asyncio.gather(cancel_task, return_exceptions=True)

    async def _decode_provider_result(
        self,
        raw_result: Any,
        *,
        target_sr: int,
        ffmpeg_path: str,
        cancel_event: asyncio.Event | None,
    ) -> tuple[np.ndarray, int]:
        if isinstance(raw_result, SynthesizedAudio):
            if raw_result.samples is not None:
                mono = ensure_mono(sanitize_audio(raw_result.samples))
                if raw_result.sample_rate != target_sr and mono.size > 0:
                    mono = await asyncio.to_thread(
                        resample_audio, mono, raw_result.sample_rate, target_sr
                    )
                return mono.astype(np.float32, copy=False), target_sr
            if raw_result.audio_bytes:
                raw_bytes = raw_result.audio_bytes
                fmt = str(raw_result.audio_format or "wav").lower().lstrip(".")
            else:
                raise ValueError("TTS SynthesizedAudio payload is empty")
        elif isinstance(raw_result, (bytes, bytearray)):
            raw_bytes = bytes(raw_result)
            if not raw_bytes:
                raise ValueError("TTS provider returned empty audio bytes")
            fmt = "wav" if raw_bytes[:4] == b"RIFF" else "audio"
        elif isinstance(raw_result, (str, Path)):
            path_str = str(raw_result).strip()
            if not path_str:
                raise ValueError("TTS provider returned empty audio path")
            raw_bytes, fmt = await asyncio.to_thread(_read_audio_file_sync, path_str)
        else:
            raise TypeError(
                f"Unsupported TTS get_audio() return type: {type(raw_result).__name__}"
            )

        # Fast-path PCM WAV decoding in worker thread (no ffmpeg overhead needed)
        if fmt == "wav" and raw_bytes[:4] == b"RIFF":
            try:
                return await asyncio.to_thread(
                    _decode_wav_bytes_to_mono_sync, raw_bytes, target_sr
                )
            except Exception:
                # Non-PCM WAV (e.g. IEEE float / ADPCM) falls through to FFmpeg decode
                pass

        temp_wav = await asyncio.to_thread(_make_temp_wav_path_sync, self._temp_dir)
        try:
            decoded_path = await decode_audio_bytes_to_wav(
                raw_bytes,
                temp_wav,
                target_sr=target_sr,
                ffmpeg_path=ffmpeg_path,
                cancel_event=cancel_event,
            )
            return await asyncio.to_thread(
                _decode_and_resample_wav_file_sync, decoded_path, target_sr
            )
        finally:
            await asyncio.to_thread(_unlink_silent_sync, temp_wav)

    async def synthesize_segment(
        self,
        segment: AsmrSegment,
        attempt: int = 1,
        *,
        session_umo: str = "",
        target_sr: int | None = None,
        cancel_event: asyncio.Event | None = None,
        on_failover: Callable[[str, str, str], Any] | None = None,
    ) -> SynthesizedAudio:
        """Synthesize one segment with ordered primary -> fallback TTS failover."""
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("TTS synthesis cancelled")

        chain = await self.resolve_provider_chain(segment, session_umo=session_umo)
        if not chain:
            raise RuntimeError(
                "未检测到可用的 AstrBot TTS 提供商，请先在 AstrBot 中配置并启用至少一个 TTS 通道。"
            )

        tts_cfg = self._get_tts_config()
        timeout_sec = max(5.0, min(120.0, float(tts_cfg.get("tts_idle_timeout_sec", 25))))
        speed = float(tts_cfg.get("tts_speed", 0.92))
        voice = segment.voice_override or str(tts_cfg.get("tts_voice_override") or "").strip()
        enable_inline_tags = bool(tts_cfg.get("enable_inline_vocal_tags", True))
        tts_tag_dialect = str(tts_cfg.get("tts_tag_dialect") or "auto").strip()
        resolved_sr = int(target_sr or self._get_binaural_sr())
        ffmpeg_path = self._get_ffmpeg_path()

        errors: list[str] = []
        for idx, (pid, provider) in enumerate(chain):
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("TTS synthesis cancelled")
            try:
                ptype = _extract_provider_type(provider)
                provider_hint = f"{pid} {ptype}".strip()
                spoken_text = format_text_for_tts_provider(
                    segment.text_spoken,
                    voice_style=getattr(segment, "voice_style", "normal"),
                    delivery_cues=getattr(segment, "delivery_cues", ()),
                    whisper_hint=segment.whisper_hint,
                    emotion=segment.emotion,
                    provider_hint=provider_hint,
                    enable_inline_tags=enable_inline_tags,
                    tts_tag_dialect=tts_tag_dialect,
                )
                raw_audio = await self._invoke_provider_get_audio(
                    provider,
                    spoken_text or segment.text_spoken,
                    voice=voice,
                    speed=speed,
                    timeout_sec=timeout_sec,
                    cancel_event=cancel_event,
                )
                mono, sr = await self._decode_provider_result(
                    raw_audio,
                    target_sr=resolved_sr,
                    ffmpeg_path=ffmpeg_path,
                    cancel_event=cancel_event,
                )
                if mono.size == 0:
                    raise ValueError("decoded audio has zero samples")
                return SynthesizedAudio(
                    sample_rate=sr,
                    samples=mono,
                    provider_id=pid,
                    voice=voice,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_name = type(exc).__name__
                errors.append(f"{pid}:{err_name}")
                next_pid = chain[idx + 1][0] if idx + 1 < len(chain) else ""
                logger.warning(
                    f"[陪伴ASMR] 分镜 #{segment.index} TTS 通道 {pid} 第 {attempt} 轮失败 ({err_name})"
                    + (f"，自动切换至备用通道 {next_pid}" if next_pid else "")
                )
                if on_failover is not None and next_pid:
                    try:
                        res = on_failover(pid, next_pid, err_name)
                        if inspect.isawaitable(res):
                            await res
                    except Exception:
                        pass

        raise RuntimeError(
            f"全部 TTS 通道均失败（segment={segment.index}, attempt={attempt}）: {', '.join(errors)}"
        )


__all__ = [
    "MultiTtsAdapter",
    "TtsProviderDescriptor",
]
