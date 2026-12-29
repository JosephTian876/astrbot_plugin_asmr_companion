"""End-to-end deterministic ASMR render pipeline orchestrator.

Takes an AsmrStoryboard + pluggable async TTS synthesizer + optional cover
generator + progress/event callbacks, producing final .mp4 / .wav / .ass /
.md / thumbnail with real-time progress and SHA-256 segment checkpoint resume.

Zero AstrBot imports, zero logging/print calls, zero sync I/O inside async def.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import math
import os
import tempfile
import time
import uuid
import wave
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

from .binaural_dsp import (
    BinauralSpatializer,
    SegmentTiming,
    concatenate_segments_with_pauses,
    ensure_mono,
    ensure_stereo,
    resample_audio,
    sanitize_audio,
)
from .job_store import (
    AsmrJobStore,
    write_json_atomic_sync,
    write_text_atomic_sync,
)
from .models import (
    AsmrJob,
    AsmrSegment,
    AsmrStoryboard,
    RenderProgress,
    SoundscapeConfig,
)
from .sound_assets import SoundAsset, SoundAssetLibrary
from .soundscape import (
    FoleyEvent,
    PolymetricLayer,
    calibrate_foley_audio,
    generate_soundscape,
    is_rhythmic_heartbeat_layer,
    mix_polymetric_layers,
    mix_voice_and_soundscape,
    render_foley_events_track,
    repace_heartbeat_audio,
)
from .subtitles import (
    export_bilingual_markdown,
    generate_ass_subtitles,
)
from .t2a_providers import T2AConfig, generate_t2a_with_failover
from .video_renderer import (
    decode_audio_bytes_to_wav,
    decode_audio_file_to_stereo_wav,
    encode_standalone_audio,
    master_audio_loudnorm,
    render_cover_image_sync,
    render_video_mp4,
)


@dataclass(slots=True)
class SynthesizedAudio:
    """Payload returned by a pluggable async TTS synthesizer callback."""

    sample_rate: int
    samples: np.ndarray | None = None
    audio_bytes: bytes | None = None
    audio_format: str = "wav"
    provider_id: str = ""
    voice: str = ""


@dataclass(slots=True)
class PipelineOptions:
    """Runtime execution options for AsmrRenderPipeline."""

    default_tts_provider_id: str = ""
    default_tts_voice: str = ""
    tts_speed: float = 0.92
    tts_concurrency: int = 3
    tts_retry_attempts: int = 4
    tts_retry_backoff_sec: float = 1.0
    voice_gain_db: float = 0.0
    enable_segment_checkpoint: bool = True
    keep_intermediate_wav: bool = True
    temp_cleanup_on_finish: bool = True
    enable_inline_vocal_tags: bool = True
    tts_tag_dialect: str = "auto"
    t2a_configs: tuple[T2AConfig, ...] = ()
    t2a_prompt_influence: float = 0.45
    t2a_default_loop_sec: float = 30.0


TtsSynthesizer = Callable[[AsmrSegment, int], Awaitable[SynthesizedAudio]]
CoverGenerator = Callable[
    [AsmrStoryboard, Path],
    Awaitable[Path | str | Mapping[str, Any] | None],
]
ProgressCallback = Callable[[RenderProgress], Any]
EventCallback = Callable[[str, dict[str, Any]], Any]


def write_pcm16_wav_sync(
    path: str | Path,
    audio: np.ndarray,
    sample_rate: int,
) -> tuple[str, float]:
    """Write mono (N,) or stereo (N, 2) float audio to 16-bit PCM WAV atomically."""
    arr = sanitize_audio(audio)
    if arr.ndim == 1:
        channels = 1
        n_frames = arr.shape[0]
        interleaved = arr
    elif arr.ndim == 2 and arr.shape[1] in (1, 2):
        channels = arr.shape[1]
        n_frames = arr.shape[0]
        interleaved = arr.reshape(-1)
    else:
        raise ValueError(f"Unsupported audio shape for WAV write: {arr.shape}")

    clipped = np.clip(interleaved, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    os.close(fd)
    try:
        with wave.open(tmp_name, "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(pcm.tobytes())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    duration_sec = n_frames / float(sample_rate) if sample_rate > 0 else 0.0
    return str(target), duration_sec


def read_pcm_wav_sync(path: str | Path) -> tuple[np.ndarray, int]:
    """Read 16-bit/24-bit/8-bit PCM WAV into float32 array in [-1.0, 1.0]."""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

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
    return sanitize_audio(data), int(sr)


def _decode_wav_bytes_sync(audio_bytes: bytes) -> tuple[np.ndarray, int]:
    import io

    with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV bytes sample width: {sampwidth}")
    if channels > 1:
        data = data.reshape(-1, channels)
    return ensure_mono(data), int(sr)


def _prepare_dirs_sync(workspace_dir: Path, job_id: str) -> tuple[Path, Path]:
    job_dir = workspace_dir / "jobs" / job_id
    cache_dir = workspace_dir / "segment_cache"
    job_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return job_dir, cache_dir


def _commit_staged_outputs_sync(pairs: list[tuple[Path, Path]]) -> None:
    """Atomically promote staged temp artifacts onto final paths after full render success."""
    for src, dst in pairs:
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(src), str(dst))


def _unlink_if_exists_sync(path: str | Path) -> None:
    p = Path(path)
    if p.is_file():
        try:
            p.unlink()
        except OSError:
            pass


def _is_file_sync(path: str | Path) -> bool:
    return Path(path).is_file()


def _file_decode_cache_key_sync(path: Path, target_sr: int) -> tuple[str, bool]:
    """Return (cache_key, is_wav) based on path + mtime_ns + size."""
    st = path.stat()
    raw = f"dec_v2|{path.resolve()}|{st.st_size}|{st.st_mtime_ns}|{int(target_sr)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24], path.suffix.lower() == ".wav"


def _read_stereo_wav_resampled_sync(path: Path, target_sr: int) -> tuple[np.ndarray, int]:
    audio, src_sr = read_pcm_wav_sync(path)
    stereo = ensure_stereo(audio)
    if src_sr != target_sr and stereo.shape[0] > 0:
        stereo = resample_audio(stereo, src_sr, target_sr)
    return stereo.astype(np.float32, copy=False), int(target_sr)


def _normalize_rms_db(audio: np.ndarray, target_rms_db: float = -22.0) -> np.ndarray:
    """Gently calibrate real field-recording RMS so multi-stem beds sit smoothly."""
    arr = sanitize_audio(audio).astype(np.float64)
    if arr.size == 0:
        return arr.astype(np.float32)
    rms = math.sqrt(float(np.mean(arr * arr)) + 1e-12)
    if rms < 1e-6:
        return arr.astype(np.float32)
    target_lin = 10.0 ** (target_rms_db / 20.0)
    gain = max(0.15, min(6.0, target_lin / rms))
    return sanitize_audio(arr * gain)


_FABRIC_FOLEY_CATEGORIES = frozenset({"fabric", "cloth", "blanket", "clothing"})
_FABRIC_FOLEY_KEYWORDS: tuple[str, ...] = (
    "fabric",
    "cloth",
    "blanket",
    "sheet",
    "pillow",
    "rustle",
    "棉被",
    "布料",
    "衣料",
    "被褥",
    "枕头",
)


def _is_fabric_foley(category: str, asset_id: str, prompt: str) -> bool:
    cat = str(category or "").strip().lower()
    if cat in _FABRIC_FOLEY_CATEGORIES:
        return True
    haystack = f"{asset_id} {prompt}".lower()
    return any(kw in haystack for kw in _FABRIC_FOLEY_KEYWORDS)


_STARTER_SLIDER_BED_MAP: tuple[tuple[str, str, str], ...] = (
    ("rain", "cc0_rain_roof_cozy", "stereo_bed"),
    ("fireplace", "cc0_fireplace_crackle", "stereo_bed"),
    ("heartbeat", "cc0_heartbeat_warm_slow", "hrtf_mono"),
    ("wind", "cc0_wind_winter_blizzard", "stereo_bed"),
)


def _render_spatial_and_soundscape_sync(
    segment_audios: list[tuple[np.ndarray, int]],
    storyboard: AsmrStoryboard,
    raw_mix_wav_path: Path,
    voice_gain_db: float,
    on_event: EventCallback | None,
    *,
    polymetric_layers: list[PolymetricLayer] | None = None,
    fallback_soundscape_cfg: SoundscapeConfig | None = None,
    foley_events: list[FoleyEvent] | None = None,
) -> tuple[list[SegmentTiming], float, dict[str, Any]]:
    """Run V2 3D KU100+DVF DSP, polymetric real/AI/CC0 beds, foley cues, M/S carve & room glue."""
    spatializer = BinauralSpatializer(storyboard.binaural, on_event=on_event)
    sr = storyboard.binaural.sample_rate
    rendered_segments: list[np.ndarray] = []

    for seg, (mono, seg_sr) in zip(storyboard.segments, segment_audios):
        stereo_seg = spatializer.process_segment(
            mono,
            input_sr=seg_sr,
            segment=seg,
            global_voice_gain_db=voice_gain_db,
        )
        rendered_segments.append(stereo_seg)

    voice_mix, timings = concatenate_segments_with_pauses(
        rendered_segments,
        storyboard.segments,
        sample_rate=sr,
        crossfade_ms=storyboard.binaural.crossfade_ms,
    )
    total_samples = voice_mix.shape[0]
    duration_sec = total_samples / float(sr)

    sc_cfg = storyboard.soundscape
    room_preset = str(getattr(sc_cfg, "room_preset", "warm_bedroom") or "warm_bedroom")
    room_wet_voice = float(getattr(sc_cfg, "room_wet_voice", 0.035))
    room_wet_foley = float(getattr(sc_cfg, "room_wet_foley", 0.16))
    seg_dists = [
        0.5
        * (
            float(s.distance_m)
            + float(s.distance_end_m if s.distance_end_m is not None else s.distance_m)
        )
        for s in storyboard.segments
    ]
    avg_voice_dist_m = sum(seg_dists) / float(len(seg_dists)) if seg_dists else 0.35

    poly_meta: dict[str, Any] = {}
    if polymetric_layers:
        soundscape_bed = mix_polymetric_layers(
            polymetric_layers,
            duration_sec=duration_sec,
            sample_rate=sr,
            num_samples=total_samples,
            fallback_config=fallback_soundscape_cfg,
            fallback_gain_db=-3.0,
            spatializer=spatializer,
            room_preset="off",
            apply_limiter=True,
            out_metadata=poly_meta,
        )
    else:
        soundscape_bed = generate_soundscape(
            duration_sec=duration_sec,
            sample_rate=sr,
            config=fallback_soundscape_cfg or sc_cfg,
            num_samples=total_samples,
        )

    foley_track: np.ndarray | None = None
    if foley_events:
        foley_track = render_foley_events_track(
            foley_events,
            total_samples=total_samples,
            sample_rate=sr,
            segment_timings=timings,
            spatializer=spatializer,
            room_preset=room_preset,
            room_wet=room_wet_foley,
            apply_limiter=True,
        )

    final_mix = mix_voice_and_soundscape(
        voice_mix,
        soundscape_bed,
        sample_rate=sr,
        config=sc_cfg,
        mix_mode=sc_cfg.mix_mode,
        carve_db=sc_cfg.ms_carve_depth_db,
        carve_center_hz=sc_cfg.ms_carve_freq_hz,
        ducking_depth_db=sc_cfg.ducking_depth_db,
        room_preset=room_preset,
        room_wet_voice=room_wet_voice,
        voice_distance_m=avg_voice_dist_m,
        foley_stereo=foley_track,
    )
    write_pcm16_wav_sync(raw_mix_wav_path, final_mix, sample_rate=sr)
    dsp_meta: dict[str, Any] = {
        "used_custom_sofa": spatializer.using_custom_sofa,
        "used_builtin_ku100": spatializer.using_builtin_ku100,
        "hrtf_backend": spatializer.hrtf_backend,
        "mix_mode": sc_cfg.mix_mode,
        "room_preset": room_preset,
        "polymetric_repeat_lcm_sec": poly_meta.get("combined_repeat_lcm_sec", 0.0),
    }
    return timings, duration_sec, dsp_meta


# Process-wide per-(cache_dir, cache_key) singleflight lock registry per event loop
_CHECKPOINT_SINGLEFLIGHT_LOCKS: dict[tuple[int, str, str], asyncio.Lock] = {}


def _get_checkpoint_lock(cache_dir: Path, cache_key: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (id(loop), str(cache_dir), cache_key)
    lock = _CHECKPOINT_SINGLEFLIGHT_LOCKS.get(key)
    if lock is None:
        if len(_CHECKPOINT_SINGLEFLIGHT_LOCKS) > 512:
            # Evict unlocked entries to keep memory bounded
            for old_k, old_lock in list(_CHECKPOINT_SINGLEFLIGHT_LOCKS.items()):
                if not old_lock.locked():
                    _CHECKPOINT_SINGLEFLIGHT_LOCKS.pop(old_k, None)
                    if len(_CHECKPOINT_SINGLEFLIGHT_LOCKS) <= 256:
                        break
        lock = asyncio.Lock()
        _CHECKPOINT_SINGLEFLIGHT_LOCKS[key] = lock
    return lock


async def _sleep_cancellable(seconds: float, cancel_event: asyncio.Event | None) -> None:
    if seconds <= 0:
        return
    if cancel_event is None:
        await asyncio.sleep(seconds)
        return
    if cancel_event.is_set():
        raise asyncio.CancelledError("ASMR render cancelled")
    try:
        await asyncio.wait_for(cancel_event.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        return
    raise asyncio.CancelledError("ASMR render cancelled")


class AsmrRenderPipeline:
    """Deterministic async orchestrator for long-form ASMR productions."""

    def __init__(
        self,
        workspace_dir: str | Path,
        job_store: AsmrJobStore,
        options: PipelineOptions | None = None,
        *,
        sound_library: SoundAssetLibrary | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.job_store = job_store
        self.options = options or PipelineOptions()
        self.sound_library = sound_library or SoundAssetLibrary(
            self.workspace_dir / "sound_library"
        )

    async def _load_asset_stereo_audio(
        self,
        asset_path: Path,
        *,
        target_sr: int,
        ffmpeg_path: str,
        cancel_event: asyncio.Event | None,
    ) -> tuple[np.ndarray, int]:
        """Decode any local audio asset (WAV/FLAC/OGG/MP3/M4A) to stereo float32 with disk WAV cache."""
        cache_key, is_wav = await asyncio.to_thread(
            _file_decode_cache_key_sync, asset_path, target_sr
        )
        if is_wav:
            try:
                return await asyncio.to_thread(
                    _read_stereo_wav_resampled_sync, asset_path, target_sr
                )
            except Exception:
                pass

        dec_dir = self.workspace_dir / "decoded_asset_cache"
        cached_wav = dec_dir / f"{cache_key}.wav"
        if await asyncio.to_thread(_is_file_sync, cached_wav):
            try:
                return await asyncio.to_thread(
                    _read_stereo_wav_resampled_sync, cached_wav, target_sr
                )
            except Exception:
                pass

        tmp_wav = dec_dir / f".{cache_key}.{uuid.uuid4().hex[:8]}.tmp.wav"
        try:
            await decode_audio_file_to_stereo_wav(
                asset_path,
                tmp_wav,
                target_sr=target_sr,
                ffmpeg_path=ffmpeg_path,
                cancel_event=cancel_event,
            )
            await asyncio.to_thread(_commit_staged_outputs_sync, [(tmp_wav, cached_wav)])
            return await asyncio.to_thread(
                _read_stereo_wav_resampled_sync, cached_wav, target_sr
            )
        finally:
            await asyncio.to_thread(_unlink_if_exists_sync, tmp_wav)

    async def _resolve_asset_or_t2a(
        self,
        *,
        asset_id: str,
        prompt: str,
        source: str,
        category: str,
        duration_sec: float,
        loop: bool,
        event_callback: EventCallback | None,
    ) -> tuple[Path | None, SoundAsset | None, str]:
        """Resolve a real local/CC0 asset or AI T2A clip with graceful fallback."""
        src = str(source or "auto").strip().lower()
        if src == "procedural":
            return None, None, ""

        # 1. Explicit asset_id lookup
        if asset_id:
            resolved_p, asset_obj = await self.sound_library.resolve_asset_audio_path(asset_id)
            if resolved_p is not None and asset_obj is not None:
                return resolved_p, asset_obj, asset_obj.asset_id

        # 2. AI T2A when explicitly requested ("ai") and configured
        if src == "ai" and prompt and self.options.t2a_configs:
            t2a_res = await generate_t2a_with_failover(
                list(self.options.t2a_configs),
                self.sound_library.library_dir / "ai_cache",
                prompt,
                duration_sec=duration_sec,
                loop=loop,
                prompt_influence=self.options.t2a_prompt_influence,
                use_cache=True,
            )
            if t2a_res.ok and t2a_res.audio_path:
                reg = await self.sound_library.register_cached_audio(
                    t2a_res.audio_path,
                    source="ai_cache",
                    title_zh=prompt[:48],
                    title_en=prompt[:64],
                    category=category or "ambience",
                    metadata=t2a_res.metadata,
                )
                return Path(t2a_res.audio_path), reg, reg.asset_id
            await self._emit_event(
                event_callback,
                "t2a.fallback",
                {
                    "prompt": prompt[:80],
                    "refused": t2a_res.refused_by_safety_filter,
                    "error": t2a_res.error,
                },
            )

        # 3. Local/CC0 bilingual semantic search (priority: custom > cc0_starter > cc0_cache > ai_cache)
        if prompt or category:
            hits = await self.sound_library.search_assets(
                prompt or category,
                category=category if (not prompt and category) else "",
                kind="audio",
                ready_only=True,
                limit=3,
            )
            if hits:
                top = hits[0].asset
                resolved_p, _ = await self.sound_library.resolve_asset_audio_path(top.asset_id)
                if resolved_p is not None:
                    return resolved_p, top, top.asset_id

        # 4. In "auto" mode, try configured T2A if local search missed
        if src == "auto" and prompt and self.options.t2a_configs:
            t2a_res = await generate_t2a_with_failover(
                list(self.options.t2a_configs),
                self.sound_library.library_dir / "ai_cache",
                prompt,
                duration_sec=duration_sec,
                loop=loop,
                prompt_influence=self.options.t2a_prompt_influence,
                use_cache=True,
            )
            if t2a_res.ok and t2a_res.audio_path:
                reg = await self.sound_library.register_cached_audio(
                    t2a_res.audio_path,
                    source="ai_cache",
                    title_zh=prompt[:48],
                    title_en=prompt[:64],
                    category=category or "ambience",
                    metadata=t2a_res.metadata,
                )
                return Path(t2a_res.audio_path), reg, reg.asset_id
            await self._emit_event(
                event_callback,
                "t2a.fallback",
                {
                    "prompt": prompt[:80],
                    "refused": t2a_res.refused_by_safety_filter,
                    "error": t2a_res.error,
                },
            )

        return None, None, ""

    async def _resolve_v2_sound_layers_and_foley(
        self,
        storyboard: AsmrStoryboard,
        *,
        cancel_event: asyncio.Event | None,
        event_callback: EventCallback | None,
    ) -> tuple[list[PolymetricLayer], SoundscapeConfig | None, list[FoleyEvent], list[str]]:
        """Resolve V2 real CC0/custom/AI layers and timed foley cues cleanly before DSP."""
        sr = storyboard.binaural.sample_rate
        ff_path = storyboard.video.ffmpeg_path
        sc = storyboard.soundscape
        poly_layers: list[PolymetricLayer] = []
        foley_events: list[FoleyEvent] = []
        real_assets_used: list[str] = []
        fallback_sc: SoundscapeConfig | None = None

        # A. Explicit storyboard.audio_layers
        for layer_spec in storyboard.audio_layers:
            self._check_cancelled(cancel_event)
            resolved_p, asset_obj, aid = await self._resolve_asset_or_t2a(
                asset_id=layer_spec.asset_id,
                prompt=layer_spec.prompt,
                source=layer_spec.source,
                category="ambience",
                duration_sec=float(layer_spec.loop_sec or self.options.t2a_default_loop_sec),
                loop=True,
                event_callback=event_callback,
            )
            if resolved_p is None:
                continue
            try:
                stereo_arr, loaded_sr = await self._load_asset_stereo_audio(
                    resolved_p,
                    target_sr=sr,
                    ffmpeg_path=ff_path,
                    cancel_event=cancel_event,
                )
                if stereo_arr.size == 0:
                    continue
                eff_sm = layer_spec.spatial_mode
                eff_mirror = bool(layer_spec.mirror_ears)
                eff_cat = str(asset_obj.category if asset_obj is not None else "")
                if asset_obj is not None:
                    if asset_obj.spatial_mode == "passthrough_binaural":
                        eff_sm = "passthrough_binaural"
                    if asset_obj.default_mirror_ears and not eff_mirror:
                        eff_mirror = True
                is_hb = is_rhythmic_heartbeat_layer(
                    name=aid or layer_spec.asset_id or layer_spec.prompt[:32],
                    category=eff_cat,
                )
                if is_hb and (aid == "cc0_heartbeat_warm_slow" or layer_spec.asset_id == "cc0_heartbeat_warm_slow"):
                    if abs(float(sc.heartbeat_bpm) - 52.0) > 0.5:
                        stereo_arr = await asyncio.to_thread(
                            repace_heartbeat_audio,
                            stereo_arr,
                            loaded_sr,
                            target_bpm=float(sc.heartbeat_bpm),
                            source_bpm=52.0,
                            seed=int(sc.seed),
                        )
                poly_layers.append(
                    PolymetricLayer(
                        audio=_normalize_rms_db(stereo_arr, target_rms_db=-22.0),
                        sample_rate=loaded_sr,
                        gain_db=layer_spec.volume_db,
                        name=aid or layer_spec.prompt[:32],
                        spatial_mode=eff_sm,
                        pan_deg=layer_spec.pan_deg,
                        distance_m=layer_spec.distance_m,
                        mirror_ears=eff_mirror,
                        crossfade_sec=0.10 if is_hb else 3.0,
                        target_period_sec=layer_spec.loop_sec,
                        preserve_rhythm=is_hb,
                        category=eff_cat,
                    )
                )
                if aid and aid not in real_assets_used:
                    real_assets_used.append(aid)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._emit_event(
                    event_callback,
                    "asset.decode_fallback",
                    {"asset_id": aid, "error": str(exc)},
                )

        # B. Automatic bundled CC0 real-asset upgrade when prefer_real_assets=True & ambient_mix > 0
        if not poly_layers and sc.prefer_real_assets and sc.ambient_mix_percent > 1e-4:
            replaced_sliders: set[str] = set()
            for slider_field, starter_id, default_sm in _STARTER_SLIDER_BED_MAP:
                level = float(getattr(sc, slider_field, 0.0) or 0.0)
                if level <= 0.02:
                    continue
                resolved_p, asset_obj = await self.sound_library.resolve_asset_audio_path(
                    starter_id
                )
                if resolved_p is None:
                    continue
                try:
                    stereo_arr, loaded_sr = await self._load_asset_stereo_audio(
                        resolved_p,
                        target_sr=sr,
                        ffmpeg_path=ff_path,
                        cancel_event=cancel_event,
                    )
                    if stereo_arr.size == 0:
                        continue
                    gain_db = 20.0 * math.log10(max(0.05, min(1.0, level))) - 3.0
                    is_hb = slider_field == "heartbeat"
                    if is_hb and abs(float(sc.heartbeat_bpm) - 52.0) > 0.5:
                        stereo_arr = await asyncio.to_thread(
                            repace_heartbeat_audio,
                            stereo_arr,
                            loaded_sr,
                            target_bpm=float(sc.heartbeat_bpm),
                            source_bpm=52.0,
                            seed=int(sc.seed),
                        )
                    poly_layers.append(
                        PolymetricLayer(
                            audio=_normalize_rms_db(stereo_arr, target_rms_db=-23.0),
                            sample_rate=loaded_sr,
                            gain_db=gain_db,
                            name=starter_id,
                            spatial_mode=default_sm,
                            pan_deg=-15.0 if is_hb else 0.0,
                            distance_m=0.18 if is_hb else 0.85,
                            crossfade_sec=0.10 if is_hb else 3.0,
                            preserve_rhythm=is_hb,
                            category="heartbeat" if is_hb else "",
                        )
                    )
                    replaced_sliders.add(slider_field)
                    if starter_id not in real_assets_used:
                        real_assets_used.append(starter_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue

            # Real organic blanket/fabric rustle stem when fabric slider is active
            if float(sc.fabric or 0.0) > 0.02:
                fab_p, _ = await self.sound_library.resolve_asset_audio_path(
                    "cc0_fabric_blanket_soft"
                )
                if fab_p is not None:
                    try:
                        fab_arr, fab_sr = await self._load_asset_stereo_audio(
                            fab_p,
                            target_sr=sr,
                            ffmpeg_path=ff_path,
                            cancel_event=cancel_event,
                        )
                        if fab_arr.size > 0:
                            fab_calibrated = await asyncio.to_thread(
                                calibrate_foley_audio,
                                fab_arr,
                                fab_sr,
                                target_rms_db=-24.0,
                                is_fabric=True,
                            )
                            fab_gain = (
                                20.0 * math.log10(max(0.05, min(1.0, float(sc.fabric))))
                                - 12.0
                            )
                            foley_events.append(
                                FoleyEvent(
                                    audio=fab_calibrated,
                                    sample_rate=fab_sr,
                                    anchor_segment_index=None,
                                    anchor_phase="absolute",
                                    offset_sec=0.8,
                                    repeat_pattern="organic_interval",
                                    repeat_interval_sec=4.2,
                                    organic_jitter=0.45,
                                    spatial_mode="hrtf_mono",
                                    pan_start_deg=-35.0,
                                    pan_end_deg=35.0,
                                    distance_start_m=0.42,
                                    distance_end_m=0.38,
                                    gain_db=max(-26.0, min(-10.0, fab_gain)),
                                    name="cc0_fabric_blanket_soft",
                                )
                            )
                            replaced_sliders.add("fabric")
                            if "cc0_fabric_blanket_soft" not in real_assets_used:
                                real_assets_used.append("cc0_fabric_blanket_soft")
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass

            # Keep residual procedural layers (raindrops, room_tone, or any unreplaced slider) softly blended
            if replaced_sliders:
                residual_dict = sc.to_dict()
                for field_name in replaced_sliders:
                    residual_dict[field_name] = 0.0
                has_residual = any(
                    float(residual_dict.get(k, 0.0)) > 1e-4
                    for k in ("rain", "raindrops", "fireplace", "wind", "fabric", "heartbeat", "room_tone")
                )
                if has_residual:
                    fallback_sc = SoundscapeConfig.from_dict(residual_dict)
        elif poly_layers and sc.room_tone > 1e-4:
            # Blend subtle room_tone beneath explicit custom/AI beds to avoid digital silence
            rt_dict = sc.to_dict()
            for k in ("rain", "raindrops", "fireplace", "wind", "fabric", "heartbeat"):
                rt_dict[k] = 0.0
            fallback_sc = SoundscapeConfig.from_dict(rt_dict)

        # C. Explicit storyboard.foley_cues (protecting passthrough_binaural & mirror_ears!)
        for cue_idx, cue in enumerate(storyboard.foley_cues):
            self._check_cancelled(cancel_event)
            resolved_p, asset_obj, aid = await self._resolve_asset_or_t2a(
                asset_id=cue.asset_id,
                prompt=cue.prompt,
                source=cue.source,
                category=cue.category,
                duration_sec=float(cue.duration_sec or 4.0),
                loop=False,
                event_callback=event_callback,
            )
            if resolved_p is None:
                await self._emit_event(
                    event_callback,
                    "foley.unresolved",
                    {"cue_index": cue_idx, "asset_id": cue.asset_id, "prompt": cue.prompt[:64]},
                )
                continue
            try:
                stereo_arr, loaded_sr = await self._load_asset_stereo_audio(
                    resolved_p,
                    target_sr=sr,
                    ffmpeg_path=ff_path,
                    cancel_event=cancel_event,
                )
                if stereo_arr.size == 0:
                    continue
                eff_sm = cue.spatial_mode
                eff_mirror = bool(cue.mirror_ears)
                if asset_obj is not None:
                    # Protect native KU100 binaural recordings from accidental double-HRTF!
                    if asset_obj.spatial_mode == "passthrough_binaural":
                        eff_sm = "passthrough_binaural"
                    if asset_obj.default_mirror_ears and not eff_mirror:
                        eff_mirror = True
                is_fabric = _is_fabric_foley(cue.category, aid or cue.asset_id, cue.prompt)
                calibrated_foley = await asyncio.to_thread(
                    calibrate_foley_audio,
                    stereo_arr,
                    loaded_sr,
                    target_rms_db=-24.0,
                    is_fabric=is_fabric,
                )
                foley_events.append(
                    FoleyEvent(
                        audio=calibrated_foley,
                        sample_rate=loaded_sr,
                        anchor_segment_index=cue.anchor_segment_index,
                        anchor_phase=cue.anchor_phase,
                        offset_sec=cue.offset_sec,
                        span_end_segment_index=cue.span_end_segment_index,
                        repeat_pattern=cue.repeat_pattern,
                        repeat_interval_sec=cue.repeat_interval_sec,
                        repeat_count=cue.repeat_count,
                        spatial_mode=eff_sm,
                        pan_start_deg=cue.pan_start_deg,
                        pan_end_deg=cue.pan_end_deg,
                        distance_start_m=cue.distance_start_m,
                        distance_end_m=cue.distance_end_m,
                        elevation_start_deg=cue.elevation_deg,
                        elevation_end_deg=cue.elevation_deg,
                        mirror_ears=eff_mirror,
                        gain_db=cue.gain_db,
                        name=aid or cue.prompt[:32],
                    )
                )
                if aid and aid not in real_assets_used:
                    real_assets_used.append(aid)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._emit_event(
                    event_callback,
                    "foley.decode_error",
                    {"cue_index": cue_idx, "asset_id": aid, "error": str(exc)},
                )

        return poly_layers, fallback_sc, foley_events, real_assets_used

    async def _emit_event(
        self,
        cb: EventCallback | None,
        name: str,
        payload: dict[str, Any],
    ) -> None:
        if cb is None:
            return
        res = cb(name, payload)
        if inspect.isawaitable(res):
            await res

    async def _emit_progress(
        self,
        job_id: str,
        stage: str,
        percent: float,
        current_segment: int,
        total_segments: int,
        message: str,
        cb: ProgressCallback | None,
        *,
        status: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> RenderProgress:
        prog = RenderProgress(
            job_id=job_id,
            stage=stage,
            progress_percent=percent,
            current_segment=current_segment,
            total_segments=total_segments,
            message=message,
            updated_at=time.time(),
            metrics=dict(metrics or {}),
        )
        await self.job_store.update_job_progress(job_id, prog, status=status)
        if cb is not None:
            res = cb(prog)
            if inspect.isawaitable(res):
                await res
        return prog

    def _check_cancelled(self, cancel_event: asyncio.Event | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("ASMR render cancelled")

    async def _synthesize_one_segment(
        self,
        segment: AsmrSegment,
        cache_dir: Path,
        storyboard: AsmrStoryboard,
        tts_synthesizer: TtsSynthesizer,
        cancel_event: asyncio.Event | None,
        event_callback: EventCallback | None,
    ) -> tuple[np.ndarray, int, bool]:
        """Synthesize or resume one segment via SHA-256 checkpoint store."""
        self._check_cancelled(cancel_event)
        target_sr = storyboard.binaural.sample_rate
        cache_key = segment.checkpoint_hash(
            default_provider_id=self.options.default_tts_provider_id,
            default_voice=self.options.default_tts_voice,
            speed=self.options.tts_speed,
            enable_inline_tags=self.options.enable_inline_vocal_tags,
            tts_tag_dialect=self.options.tts_tag_dialect,
        )

        # Singleflight lock per cache_key prevents concurrent duplicate synthesis & WinError 32
        key_lock = _get_checkpoint_lock(cache_dir, cache_key)
        async with key_lock:
            self._check_cancelled(cancel_event)
            if self.options.enable_segment_checkpoint:
                hit = await self.job_store.get_segment_checkpoint(cache_key)
                if hit is not None:
                    audio, sr = await asyncio.to_thread(read_pcm_wav_sync, hit.audio_path)
                    await self._emit_event(
                        event_callback,
                        "segment.checkpoint_hit",
                        {"segment_index": segment.index, "cache_key": cache_key},
                    )
                    return ensure_mono(audio), sr, True

            last_err: Exception | None = None
            max_attempts = max(1, int(self.options.tts_retry_attempts))
            for attempt in range(1, max_attempts + 1):
                self._check_cancelled(cancel_event)
                try:
                    synth = await tts_synthesizer(segment, attempt)
                    mono, sr = await self._decode_synthesized_audio(
                        synth,
                        target_sr=target_sr,
                        ffmpeg_path=storyboard.video.ffmpeg_path,
                        temp_wav=cache_dir / f"tmp_{cache_key[:16]}_{attempt}_{uuid.uuid4().hex[:8]}.wav",
                        cancel_event=cancel_event,
                    )
                    if mono.size == 0:
                        raise ValueError(f"TTS returned empty audio for segment {segment.index}")

                    if self.options.enable_segment_checkpoint:
                        cache_wav = cache_dir / f"{cache_key}.wav"
                        saved_path, dur_sec = await asyncio.to_thread(
                            write_pcm16_wav_sync, cache_wav, mono, sr
                        )
                        await self.job_store.put_segment_checkpoint(
                            cache_key=cache_key,
                            audio_path=saved_path,
                            sample_rate=sr,
                            duration_sec=dur_sec,
                            provider_id=synth.provider_id or segment.tts_provider_override or self.options.default_tts_provider_id,
                            voice=synth.voice or segment.voice_override or self.options.default_tts_voice,
                            text_preview=segment.text_spoken,
                        )
                    else:
                        dur_sec = float(mono.shape[0]) / float(sr)
                    await self._emit_event(
                        event_callback,
                        "segment.synthesized",
                        {
                            "segment_index": segment.index,
                            "cache_key": cache_key,
                            "duration_sec": round(dur_sec, 3),
                            "attempt": attempt,
                        },
                    )
                    return mono, sr, False
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_err = exc
                    await self._emit_event(
                        event_callback,
                        "segment.retry",
                        {
                            "segment_index": segment.index,
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "error": str(exc),
                        },
                    )
                    if attempt < max_attempts:
                        backoff = self.options.tts_retry_backoff_sec * (2 ** (attempt - 1))
                        await _sleep_cancellable(min(backoff, 30.0), cancel_event)

            raise RuntimeError(
                f"TTS synthesis failed for segment {segment.index} after {max_attempts} attempts: {last_err}"
            )

    async def _decode_synthesized_audio(
        self,
        synth: SynthesizedAudio,
        *,
        target_sr: int,
        ffmpeg_path: str,
        temp_wav: Path,
        cancel_event: asyncio.Event | None,
    ) -> tuple[np.ndarray, int]:
        if synth.samples is not None:
            mono = ensure_mono(synth.samples)
            if synth.sample_rate != target_sr:
                mono = await asyncio.to_thread(
                    resample_audio, mono, synth.sample_rate, target_sr
                )
            return mono, target_sr

        if synth.audio_bytes:
            fmt = str(synth.audio_format or "wav").lower().lstrip(".")
            if fmt == "wav" and synth.audio_bytes[:4] == b"RIFF":
                try:
                    mono, src_sr = await asyncio.to_thread(
                        _decode_wav_bytes_sync, synth.audio_bytes
                    )
                    if src_sr != target_sr:
                        mono = await asyncio.to_thread(
                            resample_audio, mono, src_sr, target_sr
                        )
                    return mono, target_sr
                except (wave.Error, ValueError):
                    # Fall through to FFmpeg for 24-bit / 32-bit IEEE float / extensible WAV
                    pass

            decoded: str | Path | None = None
            try:
                decoded = await decode_audio_bytes_to_wav(
                    synth.audio_bytes,
                    temp_wav,
                    target_sr=target_sr,
                    ffmpeg_path=ffmpeg_path,
                    cancel_event=cancel_event,
                )
                audio, sr = await asyncio.to_thread(read_pcm_wav_sync, decoded)
                return ensure_mono(audio), sr
            finally:
                await asyncio.to_thread(_unlink_if_exists_sync, temp_wav)
                if decoded is not None and str(decoded) != str(temp_wav):
                    await asyncio.to_thread(_unlink_if_exists_sync, decoded)

        raise ValueError("SynthesizedAudio must contain either samples or audio_bytes")

    async def run(
        self,
        storyboard: AsmrStoryboard,
        tts_synthesizer: TtsSynthesizer,
        *,
        job_id: str | None = None,
        owner_id: str = "",
        session_umo: str = "",
        cover_generator: CoverGenerator | None = None,
        progress_callback: ProgressCallback | None = None,
        event_callback: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsmrJob:
        """Execute full end-to-end ASMR production pipeline."""
        await self.job_store.initialize()

        existing = await self.job_store.get_job(job_id) if job_id else None
        if existing is not None:
            job = existing
            job.storyboard = storyboard
            clean_umo = str(session_umo or "").strip()
            if clean_umo and clean_umo != job.session_umo:
                job.session_umo = clean_umo
                await self.job_store.update_job_storyboard(
                    job.job_id, storyboard, session_umo=clean_umo
                )
            else:
                await self.job_store.update_job_storyboard(job.job_id, storyboard)
        else:
            job = AsmrJob(
                job_id=job_id or "",
                storyboard=storyboard,
                status="queued",
                owner_id=owner_id,
                session_umo=session_umo,
            )
            await self.job_store.create_job(job)

        total_segments = len(storyboard.segments)
        job_dir, cache_dir = await asyncio.to_thread(
            _prepare_dirs_sync, self.workspace_dir, job.job_id
        )
        t_start = time.monotonic()
        run_tag = uuid.uuid4().hex[:8]
        raw_mix_wav = job_dir / f".raw_mix.{run_tag}.wav"
        staged_master_wav = job_dir / f".master.{run_tag}.wav"
        staged_ass_path = job_dir / f".subtitles.{run_tag}.ass"
        staged_md_path = job_dir / f".script.{run_tag}.md"
        staged_cover_png = job_dir / f".cover.{run_tag}.png"
        staged_thumb_jpg = job_dir / f".thumbnail.{run_tag}.jpg"
        staged_mp4_path = job_dir / f".output.{run_tag}.mp4"
        staged_m4a_path = job_dir / f".output.{run_tag}.m4a"
        master_wav = job_dir / "master.wav"
        staged_temps: list[Path] = [
            raw_mix_wav,
            staged_master_wav,
            staged_ass_path,
            staged_md_path,
            staged_cover_png,
            staged_thumb_jpg,
            staged_mp4_path,
            staged_m4a_path,
        ]
        succeeded = False

        try:
            # Stage 1: Synthesize / resume segments with bounded concurrency
            await self._emit_progress(
                job.job_id,
                "synthesizing",
                2.0,
                0,
                total_segments,
                f"准备合成 {total_segments} 段配音",
                progress_callback,
                status="synthesizing",
            )

            sem = asyncio.Semaphore(max(1, int(self.options.tts_concurrency)))
            completed_count = 0
            reused_count = 0
            synthesized_count = 0
            results_by_idx: dict[int, tuple[np.ndarray, int]] = {}
            counter_lock = asyncio.Lock()
            stage_cancel = asyncio.Event()
            cancel_bridge_task: asyncio.Task[Any] | None = None
            if cancel_event is not None:
                if cancel_event.is_set():
                    stage_cancel.set()
                else:
                    async def _bridge_cancel() -> None:
                        await cancel_event.wait()
                        stage_cancel.set()

                    cancel_bridge_task = asyncio.create_task(_bridge_cancel())

            async def _worker(seg: AsmrSegment) -> None:
                nonlocal completed_count, reused_count, synthesized_count
                if stage_cancel.is_set():
                    raise asyncio.CancelledError("Stage 1 synthesis cancelled")
                async with sem:
                    if stage_cancel.is_set():
                        raise asyncio.CancelledError("Stage 1 synthesis cancelled")
                    mono, sr, was_reused = await self._synthesize_one_segment(
                        seg,
                        cache_dir,
                        storyboard,
                        tts_synthesizer,
                        stage_cancel,
                        event_callback,
                    )
                if stage_cancel.is_set():
                    raise asyncio.CancelledError("Stage 1 synthesis cancelled")
                async with counter_lock:
                    results_by_idx[seg.index] = (mono, sr)
                    completed_count += 1
                    if was_reused:
                        reused_count += 1
                    else:
                        synthesized_count += 1
                    pct = 2.0 + 43.0 * (completed_count / float(max(1, total_segments)))
                    cur_done = completed_count
                if not stage_cancel.is_set():
                    await self._emit_progress(
                        job.job_id,
                        "synthesizing",
                        pct,
                        cur_done,
                        total_segments,
                        f"配音进度 {cur_done}/{total_segments}（缓存命中 {reused_count}）",
                        progress_callback,
                    )

            worker_tasks = [
                asyncio.create_task(_worker(seg), name=f"asmr_seg_{job.job_id}_{seg.index}")
                for seg in storyboard.segments
            ]
            try:
                await asyncio.gather(*worker_tasks)
            except BaseException:
                stage_cancel.set()
                for wt in worker_tasks:
                    if not wt.done():
                        wt.cancel()
                await asyncio.gather(*worker_tasks, return_exceptions=True)
                raise
            finally:
                if cancel_bridge_task is not None and not cancel_bridge_task.done():
                    cancel_bridge_task.cancel()
                    await asyncio.gather(cancel_bridge_task, return_exceptions=True)

            self._check_cancelled(cancel_event)

            ordered_audios = [results_by_idx[seg.index] for seg in storyboard.segments]

            # Stage 2: Resolve V2 real CC0/custom/AI assets + 3D KU100 binaural + M/S carve + loudnorm
            await self._emit_progress(
                job.job_id,
                "mixing",
                48.0,
                total_segments,
                total_segments,
                "正在渲染 3D KU100 双耳空间、真实声景与静态 M/S 混音",
                progress_callback,
                status="mixing",
            )

            poly_layers, fallback_sc, foley_events, real_assets_used = (
                await self._resolve_v2_sound_layers_and_foley(
                    storyboard,
                    cancel_event=cancel_event,
                    event_callback=event_callback,
                )
            )
            self._check_cancelled(cancel_event)

            spatial_events: list[tuple[str, dict[str, Any]]] = []
            timings, duration_sec, dsp_meta = await asyncio.to_thread(
                _render_spatial_and_soundscape_sync,
                ordered_audios,
                storyboard,
                raw_mix_wav,
                self.options.voice_gain_db,
                lambda name, payload: spatial_events.append((name, payload)),
                polymetric_layers=poly_layers or None,
                fallback_soundscape_cfg=fallback_sc,
                foley_events=foley_events or None,
            )
            for ev_name, ev_payload in spatial_events:
                await self._emit_event(event_callback, ev_name, ev_payload)
            self._check_cancelled(cancel_event)

            await self._emit_progress(
                job.job_id,
                "mixing",
                58.0,
                total_segments,
                total_segments,
                "正在执行双遍 EBU R128 睡前防惊醒响度母带",
                progress_callback,
            )
            loud_res = await master_audio_loudnorm(
                raw_mix_wav,
                staged_master_wav,
                target_lufs=storyboard.video.target_lufs,
                true_peak_dbtp=storyboard.video.true_peak_dbtp,
                lra_target=storyboard.video.lra_target,
                sample_rate=storyboard.binaural.sample_rate,
                ffmpeg_path=storyboard.video.ffmpeg_path,
                cancel_event=cancel_event,
            )

            if self.options.temp_cleanup_on_finish:
                await asyncio.to_thread(_unlink_if_exists_sync, raw_mix_wav)

            # Stage 3: Sample-accurate zero-drift bilingual .ass + .md export (staged)
            self._check_cancelled(cancel_event)
            await self._emit_progress(
                job.job_id,
                "subtitling",
                68.0,
                total_segments,
                total_segments,
                "正在生成毫秒级双语柔光字幕与剧本",
                progress_callback,
                status="subtitling",
            )
            outputs: dict[str, str] = {}
            staged_pairs: list[tuple[Path, Path]] = []
            ass_path = job_dir / "subtitles.ass"
            ass_text = generate_ass_subtitles(
                timings,
                storyboard.subtitle_style,
                title=storyboard.title,
            )
            await asyncio.to_thread(write_text_atomic_sync, staged_ass_path, ass_text)
            staged_pairs.append((staged_ass_path, ass_path))
            outputs["ass"] = str(ass_path)

            if storyboard.subtitle_style.export_markdown:
                md_path = job_dir / "script.md"
                md_text = export_bilingual_markdown(
                    storyboard,
                    timings,
                    total_duration_sec=duration_sec,
                )
                await asyncio.to_thread(write_text_atomic_sync, staged_md_path, md_text)
                staged_pairs.append((staged_md_path, md_path))
                outputs["md"] = str(md_path)

            # Stage 4: Cover + thumbnail + video/audio export (staged for atomic commit)
            self._check_cancelled(cancel_event)
            await self._emit_progress(
                job.job_id,
                "rendering",
                75.0,
                total_segments,
                total_segments,
                "正在生成视觉封面与最终音视频封装",
                progress_callback,
                status="rendering",
            )

            cover_src = storyboard.video.cover_image_path
            cover_source = "custom_cover" if cover_src else "procedural_fallback"
            cover_route_used = ""
            cover_fallback_reason = "" if cover_src else "cep_not_connected"
            cover_attempts: list[dict[str, Any]] = []
            if cover_generator is not None:
                try:
                    gen_cover = await cover_generator(storyboard, job_dir / "role_cover.png")
                    gen_path: Path | str | None = None
                    if isinstance(gen_cover, Mapping):
                        raw_p = gen_cover.get("path")
                        gen_path = str(raw_p) if raw_p else None
                        cover_route_used = str(gen_cover.get("cover_route_used") or "")
                        cover_fallback_reason = str(
                            gen_cover.get("cover_fallback_reason") or ""
                        )
                        raw_attempts = gen_cover.get("cover_attempts")
                        if isinstance(raw_attempts, list):
                            cover_attempts = [
                                dict(item) for item in raw_attempts if isinstance(item, Mapping)
                            ]
                        if gen_path and await asyncio.to_thread(_is_file_sync, gen_path):
                            cover_src = str(gen_path)
                            cover_source = str(
                                gen_cover.get("cover_source") or "cep_role_cover"
                            )
                            cover_fallback_reason = ""
                        elif not cover_src:
                            cover_source = str(
                                gen_cover.get("cover_source") or "procedural_fallback"
                            )
                            if not cover_fallback_reason:
                                cover_fallback_reason = "cover_generation_failed"
                    elif gen_cover and await asyncio.to_thread(_is_file_sync, gen_cover):
                        cover_src = str(gen_cover)
                        cover_source = "cep_role_cover"
                        cover_fallback_reason = ""
                    elif not cover_src:
                        cover_source = "procedural_fallback"
                        cover_fallback_reason = "cover_generation_failed"
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if not cover_src:
                        cover_source = "procedural_fallback"
                        cover_fallback_reason = f"exception:{type(exc).__name__}"
                    await self._emit_event(
                        event_callback,
                        "cover.generator_fallback",
                        {"error": str(exc)},
                    )

            width, height = storyboard.video.dimensions
            await asyncio.to_thread(
                render_cover_image_sync,
                staged_cover_png,
                width,
                height,
                storyboard.video.visual_theme,
                source_cover_path=cover_src,
                thumbnail_path=staged_thumb_jpg,
            )
            final_cover_png = job_dir / "cover.png"
            final_thumb_jpg = job_dir / "thumbnail.jpg"
            staged_pairs.append((staged_cover_png, final_cover_png))
            staged_pairs.append((staged_thumb_jpg, final_thumb_jpg))
            outputs["cover"] = str(final_cover_png)
            outputs["thumbnail"] = str(final_thumb_jpg)

            metrics: dict[str, Any] = {
                "duration_sec": round(duration_sec, 3),
                "segments_total": total_segments,
                "segments_reused": reused_count,
                "segments_synthesized": synthesized_count,
                "used_custom_sofa": bool(dsp_meta.get("used_custom_sofa", False)),
                "used_builtin_ku100": bool(dsp_meta.get("used_builtin_ku100", False)),
                "hrtf_backend": str(dsp_meta.get("hrtf_backend", "analytical")),
                "mix_mode": str(dsp_meta.get("mix_mode", "constant_carve")),
                "room_preset": str(dsp_meta.get("room_preset", "warm_bedroom")),
                "real_assets_used": list(real_assets_used),
                "foley_cues_rendered": len(foley_events),
                "measured_input_lufs": loud_res.measured_input_i,
                "measured_input_lra": loud_res.measured_input_lra,
                "measured_output_lufs": loud_res.measured_output_i,
                "measured_output_tp": loud_res.measured_output_tp,
                "loudnorm_two_pass_linear": loud_res.two_pass_linear,
                "normalization_type": loud_res.normalization_type,
                "loudnorm_applied_gain_db": loud_res.applied_gain_db,
                "cover_source": cover_source,
                "cover_route_used": cover_route_used,
                "cover_fallback_reason": cover_fallback_reason,
                "cover_attempts": cover_attempts,
            }
            ds_meta = (
                storyboard.metadata.get("delegated_script")
                if isinstance(storyboard.metadata, dict)
                else None
            )
            if isinstance(ds_meta, dict) and isinstance(ds_meta.get("warnings"), list) and ds_meta["warnings"]:
                metrics["script_warnings"] = list(ds_meta["warnings"])

            out_fmt = storyboard.video.output_format
            if out_fmt in ("mp4", "both"):
                mp4_path = job_dir / "output.mp4"
                vid_res = await render_video_mp4(
                    staged_master_wav,
                    staged_cover_png,
                    staged_mp4_path,
                    duration_sec=duration_sec,
                    video_config=storyboard.video,
                    audio_sample_rate=storyboard.binaural.sample_rate,
                    ass_path=staged_ass_path if storyboard.subtitle_style.mode != "off" else None,
                    burn_subtitles=storyboard.subtitle_style.burn_in,
                    cancel_event=cancel_event,
                    temp_cleanup=self.options.temp_cleanup_on_finish,
                )
                staged_pairs.append((staged_mp4_path, mp4_path))
                outputs["mp4"] = str(mp4_path)
                metrics["encoder_used"] = vid_res.encoder_used
                metrics["file_size_bytes"] = vid_res.file_size_bytes
                metrics["video_width"] = vid_res.width
                metrics["video_height"] = vid_res.height

            if out_fmt in ("audio_only", "both"):
                m4a_path = job_dir / "output.m4a"
                await encode_standalone_audio(
                    staged_master_wav,
                    staged_m4a_path,
                    bitrate_kbps=storyboard.video.audio_bitrate_kbps,
                    sample_rate=storyboard.binaural.sample_rate,
                    ffmpeg_path=storyboard.video.ffmpeg_path,
                    cancel_event=cancel_event,
                )
                staged_pairs.append((staged_m4a_path, m4a_path))
                outputs["m4a"] = str(m4a_path)

            if self.options.keep_intermediate_wav or out_fmt in ("audio_only", "both"):
                staged_pairs.append((staged_master_wav, master_wav))
                outputs["wav"] = str(master_wav)

            self._check_cancelled(cancel_event)
            # Atomically replace final outputs only after every stage has succeeded
            await asyncio.to_thread(_commit_staged_outputs_sync, staged_pairs)

            if not (self.options.keep_intermediate_wav or out_fmt in ("audio_only", "both")):
                await asyncio.to_thread(_unlink_if_exists_sync, staged_master_wav)

            metrics["elapsed_sec"] = round(time.monotonic() - t_start, 3)

            # Save manifest snapshot alongside outputs atomically
            manifest_path = job_dir / "manifest.json"
            await asyncio.to_thread(
                write_json_atomic_sync,
                manifest_path,
                {
                    "job_id": job.job_id,
                    "title": storyboard.title,
                    "preset_id": storyboard.preset_id,
                    "outputs": outputs,
                    "metrics": metrics,
                },
            )

            self._check_cancelled(cancel_event)
            done_prog = RenderProgress(
                job_id=job.job_id,
                stage="completed",
                progress_percent=100.0,
                current_segment=total_segments,
                total_segments=total_segments,
                message="渲染完成",
                updated_at=time.time(),
                metrics=metrics,
            )
            await self.job_store.complete_job(
                job.job_id, outputs, metrics, progress=done_prog
            )
            succeeded = True
            if progress_callback is not None:
                res = progress_callback(done_prog)
                if inspect.isawaitable(res):
                    await res
            await self._emit_event(
                event_callback,
                "job.completed",
                {"job_id": job.job_id, "outputs": outputs, "metrics": metrics},
            )
            finished = await self.job_store.get_job(job.job_id)
            assert finished is not None
            return finished
        except asyncio.CancelledError:
            await self.job_store.cancel_job(job.job_id, "任务已取消")
            await self._emit_event(event_callback, "job.cancelled", {"job_id": job.job_id})
            raise
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                await self.job_store.cancel_job(job.job_id, "任务已取消")
                await self._emit_event(event_callback, "job.cancelled", {"job_id": job.job_id})
                raise asyncio.CancelledError("ASMR render cancelled") from exc
            await self.job_store.fail_job(job.job_id, str(exc))
            await self._emit_event(
                event_callback,
                "job.failed",
                {"job_id": job.job_id, "error": str(exc)},
            )
            raise
        finally:
            if self.options.temp_cleanup_on_finish or not succeeded:
                for tmp_p in staged_temps:
                    await asyncio.to_thread(_unlink_if_exists_sync, tmp_p)

    async def rerecord_segment(
        self,
        job_id: str,
        segment_index: int,
        tts_synthesizer: TtsSynthesizer,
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
        cover_generator: CoverGenerator | None = None,
        progress_callback: ProgressCallback | None = None,
        event_callback: EventCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsmrJob:
        """Override one segment's text/panning/style/take and re-render reusing all other segments."""
        job = await self.job_store.get_job(job_id)
        if job is None:
            raise KeyError(f"Job not found: {job_id}")
        if segment_index < 0 or segment_index >= len(job.storyboard.segments):
            raise IndexError(
                f"segment_index {segment_index} out of range (0..{len(job.storyboard.segments) - 1})"
            )

        sb = job.storyboard
        old = sb.segments[segment_index]
        updated = AsmrSegment(
            index=old.index,
            text_spoken=old.text_spoken if text_spoken is None else text_spoken,
            text_subtitle_primary=(
                old.text_subtitle_primary
                if text_subtitle_primary is None
                else text_subtitle_primary
            ),
            text_subtitle_secondary=(
                old.text_subtitle_secondary
                if text_subtitle_secondary is None
                else text_subtitle_secondary
            ),
            pause_after_sec=(
                old.pause_after_sec if pause_after_sec is None else pause_after_sec
            ),
            pan_start_deg=old.pan_start_deg if pan_start_deg is None else pan_start_deg,
            pan_end_deg=old.pan_end_deg if pan_end_deg is None else pan_end_deg,
            distance_m=old.distance_m if distance_m is None else distance_m,
            distance_end_m=(
                old.distance_end_m if distance_end_m is None else distance_end_m
            ),
            elevation_deg=old.elevation_deg if elevation_deg is None else elevation_deg,
            emotion=old.emotion if emotion is None else emotion,
            whisper_hint=old.whisper_hint if whisper_hint is None else whisper_hint,
            voice_style=old.voice_style if voice_style is None else voice_style,
            delivery_cues=(
                list(old.delivery_cues) if delivery_cues is None else list(delivery_cues)
            ),
            voice_gain_db=old.voice_gain_db if voice_gain_db is None else voice_gain_db,
            tts_provider_override=(
                old.tts_provider_override
                if tts_provider_override is None
                else tts_provider_override
            ),
            voice_override=old.voice_override if voice_override is None else voice_override,
            take_revision=old.take_revision + (1 if force_new_take else 0),
        )
        sb.segments[segment_index] = updated
        await self.job_store.update_job_storyboard(job_id, sb)
        return await self.run(
            sb,
            tts_synthesizer,
            job_id=job_id,
            owner_id=job.owner_id,
            session_umo=job.session_umo,
            cover_generator=cover_generator,
            progress_callback=progress_callback,
            event_callback=event_callback,
            cancel_event=cancel_event,
        )


__all__ = [
    "AsmrRenderPipeline",
    "CoverGenerator",
    "EventCallback",
    "PipelineOptions",
    "ProgressCallback",
    "SynthesizedAudio",
    "TtsSynthesizer",
    "read_pcm_wav_sync",
    "write_pcm16_wav_sync",
]
