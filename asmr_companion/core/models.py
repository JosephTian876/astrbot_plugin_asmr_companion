"""Pure-domain data models, validation, and curated presets for 陪伴ASMR.

Zero AstrBot imports, zero logging/print side effects.
"""

from __future__ import annotations

import hashlib
import math
import statistics
import time
import uuid
from dataclasses import InitVar, dataclass, field
from typing import Any

SUPPORTED_SAMPLE_RATES: tuple[int, ...] = (44100, 48000)

RESOLUTION_MAP: dict[str, tuple[int, int]] = {
    "480p": (854, 480),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
}

SUBTITLE_MODES: tuple[str, ...] = (
    "bilingual_jp_zh",
    "bilingual_zh_jp",
    "primary_only",
    "secondary_only",
    "off",
)

VISUAL_THEMES: tuple[str, ...] = (
    "starlight_bokeh",
    "rain_window",
    "fireplace_glow",
    "aurora_mist",
    "minimal_clean",
)

OUTPUT_FORMATS: tuple[str, ...] = ("mp4", "audio_only", "both")

ENCODER_PREFERENCES: tuple[str, ...] = ("auto", "nvenc", "qsv", "amf", "libx264")

HRTF_MODES: tuple[str, ...] = (
    "auto_ku100",
    "builtin_ku100",
    "custom_sofa",
    "analytical",
)

MIX_MODES: tuple[str, ...] = (
    "constant_carve",
    "constant_flat",
    "podcast_ducking",
)

ROOM_PRESET_IDS: tuple[str, ...] = (
    "warm_bedroom",
    "wooden_cabin",
    "quiet_studio",
    "off",
)

VOICE_STYLES: tuple[str, ...] = (
    "normal",
    "whisper",
    "soft_breath",
    "tender_talk",
    "custom",
)

AUDIO_LAYER_SOURCES: tuple[str, ...] = ("auto", "asset", "ai", "procedural")

SPATIAL_MODES: tuple[str, ...] = (
    "stereo_bed",
    "hrtf_mono",
    "passthrough_binaural",
)

FOLEY_ANCHOR_PHASES: tuple[str, ...] = (
    "before",
    "during",
    "after_pause",
    "span_segments",
    "absolute",
)

FOLEY_REPEAT_PATTERNS: tuple[str, ...] = (
    "once",
    "rhythmic",
    "organic_interval",
)

JOB_STATUSES: tuple[str, ...] = (
    "queued",
    "scripting",
    "synthesizing",
    "mixing",
    "subtitling",
    "rendering",
    "completed",
    "failed",
    "cancelled",
)


def _clamp_check(name: str, value: float, low: float, high: float) -> float:
    val = float(value)
    if val != val or val < low or val > high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {value!r}")
    return val


def _clamp_int_check(name: str, value: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            value = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be an integer, got {value!r}") from exc
    if value < low or value > high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {value!r}")
    return value


@dataclass(slots=True)
class AsmrSegment:
    """Single storyboard utterance with spatial trajectory and subtitle text."""

    index: int
    text_spoken: str
    text_subtitle_primary: str = ""
    text_subtitle_secondary: str = ""
    pause_after_sec: float = 1.2
    pan_start_deg: float = 0.0
    pan_end_deg: float = 0.0
    distance_m: float = 0.28
    emotion: str = "whisper"
    whisper_hint: str = ""
    voice_gain_db: float = 0.0
    tts_provider_override: str = ""
    voice_override: str = ""
    take_revision: int = 0
    voice_style: str = "normal"
    delivery_cues: list[str] = field(default_factory=list)
    distance_end_m: float | None = None
    elevation_deg: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.index, bool) or not isinstance(self.index, int):
            try:
                self.index = int(self.index)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"segment.index must be an integer, got {self.index!r}") from exc
        if self.index < 0:
            raise ValueError(f"segment.index must be >= 0, got {self.index!r}")
        self.text_spoken = str(self.text_spoken or "").strip()
        if not self.text_spoken:
            raise ValueError(f"segment[{self.index}].text_spoken cannot be empty")
        primary = str(self.text_subtitle_primary or "").strip()
        self.text_subtitle_primary = primary if primary else self.text_spoken
        self.text_subtitle_secondary = str(self.text_subtitle_secondary or "").strip()
        pause_val = float(self.pause_after_sec)
        if not math.isfinite(pause_val) or pause_val < 0.0:
            raise ValueError(
                f"segment.pause_after_sec must be a finite number >= 0.0, got {self.pause_after_sec!r}"
            )
        self.pause_after_sec = pause_val
        self.pan_start_deg = _clamp_check(
            "segment.pan_start_deg", self.pan_start_deg, -90.0, 90.0
        )
        self.pan_end_deg = _clamp_check(
            "segment.pan_end_deg", self.pan_end_deg, -90.0, 90.0
        )
        self.distance_m = _clamp_check(
            "segment.distance_m", self.distance_m, 0.05, 1.50
        )
        self.emotion = str(self.emotion or "whisper").strip() or "whisper"
        self.whisper_hint = str(self.whisper_hint or "").strip()
        self.voice_gain_db = _clamp_check(
            "segment.voice_gain_db", self.voice_gain_db, -12.0, 6.0
        )
        self.tts_provider_override = str(self.tts_provider_override or "").strip()
        self.voice_override = str(self.voice_override or "").strip()
        self.take_revision = _clamp_int_check(
            "segment.take_revision", self.take_revision, 0, 100000
        )
        raw_style = str(self.voice_style or "normal").strip().lower() or "normal"
        self.voice_style = raw_style if raw_style in VOICE_STYLES else "custom"
        if isinstance(self.delivery_cues, str):
            raw_cues = [c.strip() for c in self.delivery_cues.replace("，", ",").split(",")]
        elif isinstance(self.delivery_cues, (list, tuple, set)):
            raw_cues = [str(c or "").strip() for c in self.delivery_cues]
        else:
            raw_cues = []
        cleaned_cues: list[str] = []
        for cue in raw_cues:
            norm_cue = cue.lower().replace("-", "_")
            if norm_cue and norm_cue not in cleaned_cues:
                cleaned_cues.append(norm_cue)
        self.delivery_cues = cleaned_cues
        if self.distance_end_m is not None:
            self.distance_end_m = _clamp_check(
                "segment.distance_end_m", self.distance_end_m, 0.05, 1.50
            )
        self.elevation_deg = _clamp_check(
            "segment.elevation_deg", self.elevation_deg, -45.0, 45.0
        )

    def checkpoint_hash(
        self,
        default_provider_id: str = "",
        default_voice: str = "",
        speed: float = 0.92,
        *,
        enable_inline_tags: bool = True,
        tts_tag_dialect: str = "auto",
    ) -> str:
        """Return deterministic SHA-256 cache key for raw TTS synthesis.

        Spatial panning, distance, elevation, subtitles, and pause edits
        intentionally do NOT invalidate the raw TTS cache key so users can
        tweak 3D spatial motion or subtitles without re-paying TTS synthesis.
        Voice style and delivery cues DO affect synthesized vocal delivery and
        are included in the hash.
        """
        provider = self.tts_provider_override or default_provider_id
        voice = self.voice_override or default_voice
        canonical = "|".join(
            [
                "v2",
                provider.strip(),
                voice.strip(),
                f"{float(speed):.3f}",
                self.emotion,
                self.whisper_hint,
                self.voice_style,
                ",".join(self.delivery_cues),
                "1" if enable_inline_tags else "0",
                str(tts_tag_dialect or "auto").strip().lower(),
                str(self.take_revision),
                self.text_spoken,
            ]
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "text_spoken": self.text_spoken,
            "text_subtitle_primary": self.text_subtitle_primary,
            "text_subtitle_secondary": self.text_subtitle_secondary,
            "pause_after_sec": self.pause_after_sec,
            "pan_start_deg": self.pan_start_deg,
            "pan_end_deg": self.pan_end_deg,
            "distance_m": self.distance_m,
            "distance_end_m": self.distance_end_m,
            "elevation_deg": self.elevation_deg,
            "emotion": self.emotion,
            "whisper_hint": self.whisper_hint,
            "voice_style": self.voice_style,
            "delivery_cues": list(self.delivery_cues),
            "voice_gain_db": self.voice_gain_db,
            "tts_provider_override": self.tts_provider_override,
            "voice_override": self.voice_override,
            "take_revision": self.take_revision,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_index: int = 0) -> AsmrSegment:
        if not isinstance(data, dict):
            raise ValueError("segment payload must be a JSON object")
        dist_end_raw = data.get("distance_end_m")
        return cls(
            index=int(data.get("index", default_index)),
            text_spoken=str(data.get("text_spoken", "")),
            text_subtitle_primary=str(data.get("text_subtitle_primary", "")),
            text_subtitle_secondary=str(data.get("text_subtitle_secondary", "")),
            pause_after_sec=float(data.get("pause_after_sec", 1.2)),
            pan_start_deg=float(data.get("pan_start_deg", 0.0)),
            pan_end_deg=float(data.get("pan_end_deg", 0.0)),
            distance_m=float(data.get("distance_m", 0.28)),
            distance_end_m=(
                float(dist_end_raw) if dist_end_raw not in (None, "") else None
            ),
            elevation_deg=float(data.get("elevation_deg", 0.0)),
            emotion=str(data.get("emotion", "whisper")),
            whisper_hint=str(data.get("whisper_hint", "")),
            voice_style=str(data.get("voice_style", "normal")),
            delivery_cues=list(data.get("delivery_cues") or [])
            if isinstance(data.get("delivery_cues"), (list, tuple))
            else (
                [s.strip() for s in str(data.get("delivery_cues")).split(",") if s.strip()]
                if isinstance(data.get("delivery_cues"), str)
                else []
            ),
            voice_gain_db=float(data.get("voice_gain_db", 0.0)),
            tts_provider_override=str(data.get("tts_provider_override", "")),
            voice_override=str(data.get("voice_override", "")),
            take_revision=int(data.get("take_revision", 0)),
        )


@dataclass(slots=True)
class AudioLayerSpec:
    """Continuous ambient/soundscape layer specification for V2 polymetric mixing."""

    asset_id: str = ""
    prompt: str = ""
    source: str = "auto"  # "auto" | "asset" | "ai" | "procedural"
    volume_db: float = -6.0
    spatial_mode: str = "stereo_bed"  # "stereo_bed" | "hrtf_mono" | "passthrough_binaural"
    pan_deg: float = 0.0
    distance_m: float = 0.85
    mirror_ears: bool = False
    loop_sec: float | None = None

    def __post_init__(self) -> None:
        self.asset_id = str(self.asset_id or "").strip()
        self.prompt = str(self.prompt or "").strip()
        src = str(self.source or "auto").strip().lower()
        if src not in AUDIO_LAYER_SOURCES:
            raise ValueError(
                f"audio_layer.source must be one of {AUDIO_LAYER_SOURCES}, got {self.source!r}"
            )
        self.source = src
        self.volume_db = _clamp_check("audio_layer.volume_db", self.volume_db, -36.0, 12.0)
        sm = str(self.spatial_mode or "stereo_bed").strip().lower()
        if sm not in SPATIAL_MODES:
            raise ValueError(
                f"audio_layer.spatial_mode must be one of {SPATIAL_MODES}, got {self.spatial_mode!r}"
            )
        self.spatial_mode = sm
        self.pan_deg = _clamp_check("audio_layer.pan_deg", self.pan_deg, -90.0, 90.0)
        self.distance_m = _clamp_check("audio_layer.distance_m", self.distance_m, 0.05, 3.0)
        self.mirror_ears = bool(self.mirror_ears)
        if self.loop_sec is not None:
            self.loop_sec = _clamp_check("audio_layer.loop_sec", self.loop_sec, 2.0, 300.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "prompt": self.prompt,
            "source": self.source,
            "volume_db": self.volume_db,
            "spatial_mode": self.spatial_mode,
            "pan_deg": self.pan_deg,
            "distance_m": self.distance_m,
            "mirror_ears": self.mirror_ears,
            "loop_sec": self.loop_sec,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AudioLayerSpec:
        if not isinstance(data, dict):
            raise ValueError("audio_layer payload must be a JSON object")
        vol = data.get("volume_db", data.get("gain_db", -6.0))
        loop_raw = data.get("loop_sec")
        return cls(
            asset_id=str(data.get("asset_id", "")),
            prompt=str(data.get("prompt", "")),
            source=str(data.get("source", "auto")),
            volume_db=float(vol),
            spatial_mode=str(data.get("spatial_mode", "stereo_bed")),
            pan_deg=float(data.get("pan_deg", 0.0)),
            distance_m=float(data.get("distance_m", 0.85)),
            mirror_ears=bool(data.get("mirror_ears", False)),
            loop_sec=float(loop_raw) if loop_raw not in (None, "") else None,
        )


@dataclass(slots=True)
class FoleyCueSpec:
    """Timed or segment-anchored 3D ASMR trigger / foley choreography specification."""

    asset_id: str = ""
    prompt: str = ""
    category: str = "foley"
    source: str = "auto"  # "auto" | "asset" | "ai" | "procedural"
    anchor_segment_index: int | None = 0
    anchor_phase: str = "during"  # "before" | "during" | "after_pause" | "span_segments" | "absolute"
    offset_sec: float = 0.0
    duration_sec: float | None = None
    repeat_pattern: str = "once"  # "once" | "rhythmic" | "organic_interval"
    spatial_mode: str = "hrtf_mono"  # "hrtf_mono" | "passthrough_binaural" | "stereo_bed"
    pan_start_deg: float = 0.0
    pan_end_deg: float | None = None
    distance_start_m: float = 0.25
    distance_end_m: float | None = None
    mirror_ears: bool = False
    gain_db: float = -12.0
    elevation_deg: float = 0.0
    repeat_interval_sec: float = 2.0
    repeat_count: int | None = None
    span_end_segment_index: int | None = None

    def __post_init__(self) -> None:
        self.asset_id = str(self.asset_id or "").strip()
        self.prompt = str(self.prompt or "").strip()
        self.category = str(self.category or "foley").strip().lower() or "foley"
        src = str(self.source or "auto").strip().lower()
        if src not in AUDIO_LAYER_SOURCES:
            raise ValueError(
                f"foley_cue.source must be one of {AUDIO_LAYER_SOURCES}, got {self.source!r}"
            )
        self.source = src
        if self.anchor_segment_index is not None:
            self.anchor_segment_index = _clamp_int_check(
                "foley_cue.anchor_segment_index", self.anchor_segment_index, 0, 10000
            )
        phase = str(self.anchor_phase or "during").strip().lower()
        if phase not in FOLEY_ANCHOR_PHASES:
            raise ValueError(
                f"foley_cue.anchor_phase must be one of {FOLEY_ANCHOR_PHASES}, got {self.anchor_phase!r}"
            )
        self.anchor_phase = phase
        self.offset_sec = _clamp_check("foley_cue.offset_sec", self.offset_sec, -30.0, 3600.0)
        if self.duration_sec is not None:
            self.duration_sec = _clamp_check(
                "foley_cue.duration_sec", self.duration_sec, 0.2, 190.0
            )
        pat = str(self.repeat_pattern or "once").strip().lower()
        if pat not in FOLEY_REPEAT_PATTERNS:
            raise ValueError(
                f"foley_cue.repeat_pattern must be one of {FOLEY_REPEAT_PATTERNS}, got {self.repeat_pattern!r}"
            )
        self.repeat_pattern = pat
        sm = str(self.spatial_mode or "hrtf_mono").strip().lower()
        if sm not in SPATIAL_MODES:
            raise ValueError(
                f"foley_cue.spatial_mode must be one of {SPATIAL_MODES}, got {self.spatial_mode!r}"
            )
        self.spatial_mode = sm
        self.pan_start_deg = _clamp_check("foley_cue.pan_start_deg", self.pan_start_deg, -90.0, 90.0)
        if self.pan_end_deg is not None:
            self.pan_end_deg = _clamp_check("foley_cue.pan_end_deg", self.pan_end_deg, -90.0, 90.0)
        self.distance_start_m = _clamp_check(
            "foley_cue.distance_start_m", self.distance_start_m, 0.05, 3.0
        )
        if self.distance_end_m is not None:
            self.distance_end_m = _clamp_check(
                "foley_cue.distance_end_m", self.distance_end_m, 0.05, 3.0
            )
        self.mirror_ears = bool(self.mirror_ears)
        self.gain_db = _clamp_check("foley_cue.gain_db", self.gain_db, -36.0, 12.0)
        self.elevation_deg = _clamp_check("foley_cue.elevation_deg", self.elevation_deg, -45.0, 45.0)
        self.repeat_interval_sec = _clamp_check(
            "foley_cue.repeat_interval_sec", self.repeat_interval_sec, 0.1, 120.0
        )
        if self.repeat_count is not None:
            self.repeat_count = _clamp_int_check(
                "foley_cue.repeat_count", self.repeat_count, 1, 512
            )
        if self.span_end_segment_index is not None:
            self.span_end_segment_index = _clamp_int_check(
                "foley_cue.span_end_segment_index", self.span_end_segment_index, 0, 10000
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "prompt": self.prompt,
            "category": self.category,
            "source": self.source,
            "anchor_segment_index": self.anchor_segment_index,
            "anchor_phase": self.anchor_phase,
            "offset_sec": self.offset_sec,
            "duration_sec": self.duration_sec,
            "repeat_pattern": self.repeat_pattern,
            "spatial_mode": self.spatial_mode,
            "pan_start_deg": self.pan_start_deg,
            "pan_end_deg": self.pan_end_deg,
            "distance_start_m": self.distance_start_m,
            "distance_end_m": self.distance_end_m,
            "mirror_ears": self.mirror_ears,
            "gain_db": self.gain_db,
            "elevation_deg": self.elevation_deg,
            "repeat_interval_sec": self.repeat_interval_sec,
            "repeat_count": self.repeat_count,
            "span_end_segment_index": self.span_end_segment_index,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FoleyCueSpec:
        if not isinstance(data, dict):
            raise ValueError("foley_cue payload must be a JSON object")
        anchor_raw = data.get("anchor_segment_index", 0)
        dur_raw = data.get("duration_sec")
        pan_end_raw = data.get("pan_end_deg")
        dist_end_raw = data.get("distance_end_m")
        rep_cnt_raw = data.get("repeat_count")
        span_end_raw = data.get("span_end_segment_index")
        return cls(
            asset_id=str(data.get("asset_id", "")),
            prompt=str(data.get("prompt", "")),
            category=str(data.get("category", "foley")),
            source=str(data.get("source", "auto")),
            anchor_segment_index=(
                int(anchor_raw) if anchor_raw not in (None, "") else None
            ),
            anchor_phase=str(data.get("anchor_phase", "during")),
            offset_sec=float(data.get("offset_sec", 0.0)),
            duration_sec=float(dur_raw) if dur_raw not in (None, "") else None,
            repeat_pattern=str(data.get("repeat_pattern", "once")),
            spatial_mode=str(data.get("spatial_mode", "hrtf_mono")),
            pan_start_deg=float(data.get("pan_start_deg", 0.0)),
            pan_end_deg=float(pan_end_raw) if pan_end_raw not in (None, "") else None,
            distance_start_m=float(data.get("distance_start_m", 0.25)),
            distance_end_m=float(dist_end_raw) if dist_end_raw not in (None, "") else None,
            mirror_ears=bool(data.get("mirror_ears", False)),
            gain_db=float(data.get("gain_db", data.get("volume_db", -12.0))),
            elevation_deg=float(data.get("elevation_deg", 0.0)),
            repeat_interval_sec=float(data.get("repeat_interval_sec", 2.0)),
            repeat_count=int(rep_cnt_raw) if rep_cnt_raw not in (None, "") else None,
            span_end_segment_index=(
                int(span_end_raw) if span_end_raw not in (None, "") else None
            ),
        )


@dataclass(slots=True)
class BinauralConfig:
    """Configuration for the 48 kHz continuous 3D near-field binaural engine."""

    enabled: bool = True
    sample_rate: int = 48000
    pan_width_scale: float = 1.0
    proximity_warmth_db: float = 3.0
    deesser_strength: float = 0.55
    breath_softening: float = 0.50
    crossfade_ms: float = 180.0
    custom_sofa_path: str = ""
    hrtf_mode: str = "auto_ku100"
    enable_nearfield_dvf: bool = True
    default_elevation_deg: float = 0.0

    def __post_init__(self) -> None:
        self.enabled = bool(self.enabled)
        self.sample_rate = int(self.sample_rate)
        if self.sample_rate not in SUPPORTED_SAMPLE_RATES:
            raise ValueError(
                f"binaural.sample_rate must be one of {SUPPORTED_SAMPLE_RATES}, got {self.sample_rate}"
            )
        self.pan_width_scale = _clamp_check(
            "binaural.pan_width_scale", self.pan_width_scale, 0.0, 1.0
        )
        self.proximity_warmth_db = _clamp_check(
            "binaural.proximity_warmth_db", self.proximity_warmth_db, 0.0, 6.0
        )
        self.deesser_strength = _clamp_check(
            "binaural.deesser_strength", self.deesser_strength, 0.0, 1.0
        )
        self.breath_softening = _clamp_check(
            "binaural.breath_softening", self.breath_softening, 0.0, 1.0
        )
        self.crossfade_ms = _clamp_check(
            "binaural.crossfade_ms", self.crossfade_ms, 30.0, 500.0
        )
        self.custom_sofa_path = str(self.custom_sofa_path or "").strip()
        mode = str(self.hrtf_mode or "auto_ku100").strip().lower()
        if mode not in HRTF_MODES:
            raise ValueError(
                f"binaural.hrtf_mode must be one of {HRTF_MODES}, got {self.hrtf_mode!r}"
            )
        self.hrtf_mode = mode
        self.enable_nearfield_dvf = bool(self.enable_nearfield_dvf)
        self.default_elevation_deg = _clamp_check(
            "binaural.default_elevation_deg", self.default_elevation_deg, -45.0, 45.0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "sample_rate": self.sample_rate,
            "pan_width_scale": self.pan_width_scale,
            "proximity_warmth_db": self.proximity_warmth_db,
            "deesser_strength": self.deesser_strength,
            "breath_softening": self.breath_softening,
            "crossfade_ms": self.crossfade_ms,
            "custom_sofa_path": self.custom_sofa_path,
            "hrtf_mode": self.hrtf_mode,
            "enable_nearfield_dvf": self.enable_nearfield_dvf,
            "default_elevation_deg": self.default_elevation_deg,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BinauralConfig:
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", True)),
            sample_rate=int(data.get("sample_rate", 48000)),
            pan_width_scale=float(data.get("pan_width_scale", 1.0)),
            proximity_warmth_db=float(data.get("proximity_warmth_db", 3.0)),
            deesser_strength=float(data.get("deesser_strength", 0.55)),
            breath_softening=float(data.get("breath_softening", 0.50)),
            crossfade_ms=float(data.get("crossfade_ms", 180.0)),
            custom_sofa_path=str(data.get("custom_sofa_path", "")),
            hrtf_mode=str(data.get("hrtf_mode", "auto_ku100")),
            enable_nearfield_dvf=bool(data.get("enable_nearfield_dvf", True)),
            default_elevation_deg=float(data.get("default_elevation_deg", 0.0)),
        )


@dataclass(slots=True)
class SoundscapeConfig:
    """Configuration for V2 real/procedural ambient soundscapes, M/S carve, and room glue."""

    ambient_mix_percent: float = 20.0
    rain: float = 0.35
    raindrops: float = 0.25
    fireplace: float = 0.0
    wind: float = 0.15
    fabric: float = 0.12
    heartbeat: float = 0.0
    heartbeat_bpm: float = 52.0
    room_tone: float = 0.18
    ducking_depth_db: float = 0.0
    ducking_attack_ms: float = 80.0
    ducking_release_ms: float = 650.0
    seed: int = 42
    mix_mode: str = "constant_carve"
    ms_carve_depth_db: float = -2.5
    ms_carve_freq_hz: float = 2500.0
    room_preset: str = "warm_bedroom"
    room_wet_voice: float = 0.035
    room_wet_foley: float = 0.16
    prefer_real_assets: bool = True

    def __post_init__(self) -> None:
        self.ambient_mix_percent = _clamp_check(
            "soundscape.ambient_mix_percent", self.ambient_mix_percent, 0.0, 100.0
        )
        self.rain = _clamp_check("soundscape.rain", self.rain, 0.0, 1.0)
        self.raindrops = _clamp_check("soundscape.raindrops", self.raindrops, 0.0, 1.0)
        self.fireplace = _clamp_check("soundscape.fireplace", self.fireplace, 0.0, 1.0)
        self.wind = _clamp_check("soundscape.wind", self.wind, 0.0, 1.0)
        self.fabric = _clamp_check("soundscape.fabric", self.fabric, 0.0, 1.0)
        self.heartbeat = _clamp_check("soundscape.heartbeat", self.heartbeat, 0.0, 1.0)
        self.heartbeat_bpm = _clamp_check(
            "soundscape.heartbeat_bpm", self.heartbeat_bpm, 40.0, 90.0
        )
        self.room_tone = _clamp_check("soundscape.room_tone", self.room_tone, 0.0, 1.0)
        self.ducking_depth_db = _clamp_check(
            "soundscape.ducking_depth_db", self.ducking_depth_db, 0.0, 12.0
        )
        self.ducking_attack_ms = _clamp_check(
            "soundscape.ducking_attack_ms", self.ducking_attack_ms, 10.0, 500.0
        )
        self.ducking_release_ms = _clamp_check(
            "soundscape.ducking_release_ms", self.ducking_release_ms, 150.0, 1500.0
        )
        self.seed = int(self.seed)
        mm = str(self.mix_mode or "constant_carve").strip().lower()
        if mm not in MIX_MODES:
            raise ValueError(
                f"soundscape.mix_mode must be one of {MIX_MODES}, got {self.mix_mode!r}"
            )
        self.mix_mode = mm
        self.ms_carve_depth_db = _clamp_check(
            "soundscape.ms_carve_depth_db", self.ms_carve_depth_db, -6.0, 0.0
        )
        self.ms_carve_freq_hz = _clamp_check(
            "soundscape.ms_carve_freq_hz", self.ms_carve_freq_hz, 1200.0, 4500.0
        )
        rp = str(self.room_preset or "warm_bedroom").strip().lower()
        if rp not in ROOM_PRESET_IDS:
            raise ValueError(
                f"soundscape.room_preset must be one of {ROOM_PRESET_IDS}, got {self.room_preset!r}"
            )
        self.room_preset = rp
        self.room_wet_voice = _clamp_check(
            "soundscape.room_wet_voice", self.room_wet_voice, 0.0, 0.25
        )
        self.room_wet_foley = _clamp_check(
            "soundscape.room_wet_foley", self.room_wet_foley, 0.0, 0.40
        )
        self.prefer_real_assets = bool(self.prefer_real_assets)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ambient_mix_percent": self.ambient_mix_percent,
            "rain": self.rain,
            "raindrops": self.raindrops,
            "fireplace": self.fireplace,
            "wind": self.wind,
            "fabric": self.fabric,
            "heartbeat": self.heartbeat,
            "heartbeat_bpm": self.heartbeat_bpm,
            "room_tone": self.room_tone,
            "ducking_depth_db": self.ducking_depth_db,
            "ducking_attack_ms": self.ducking_attack_ms,
            "ducking_release_ms": self.ducking_release_ms,
            "seed": self.seed,
            "mix_mode": self.mix_mode,
            "ms_carve_depth_db": self.ms_carve_depth_db,
            "ms_carve_freq_hz": self.ms_carve_freq_hz,
            "room_preset": self.room_preset,
            "room_wet_voice": self.room_wet_voice,
            "room_wet_foley": self.room_wet_foley,
            "prefer_real_assets": self.prefer_real_assets,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SoundscapeConfig:
        if not data:
            return cls()
        return cls(
            ambient_mix_percent=float(data.get("ambient_mix_percent", 20.0)),
            rain=float(data.get("rain", 0.35)),
            raindrops=float(data.get("raindrops", 0.25)),
            fireplace=float(data.get("fireplace", 0.0)),
            wind=float(data.get("wind", 0.15)),
            fabric=float(data.get("fabric", 0.12)),
            heartbeat=float(data.get("heartbeat", 0.0)),
            heartbeat_bpm=float(data.get("heartbeat_bpm", 52.0)),
            room_tone=float(data.get("room_tone", 0.18)),
            ducking_depth_db=float(data.get("ducking_depth_db", 0.0)),
            ducking_attack_ms=float(data.get("ducking_attack_ms", 80.0)),
            ducking_release_ms=float(data.get("ducking_release_ms", 650.0)),
            seed=int(data.get("seed", 42)),
            mix_mode=str(data.get("mix_mode", "constant_carve")),
            ms_carve_depth_db=float(data.get("ms_carve_depth_db", -2.5)),
            ms_carve_freq_hz=float(data.get("ms_carve_freq_hz", 2500.0)),
            room_preset=str(data.get("room_preset", "warm_bedroom")),
            room_wet_voice=float(data.get("room_wet_voice", 0.035)),
            room_wet_foley=float(data.get("room_wet_foley", 0.16)),
            prefer_real_assets=bool(data.get("prefer_real_assets", True)),
        )


@dataclass(slots=True)
class SubtitleStyleConfig:
    """Cinema-grade bilingual .ass styling and Markdown export preferences."""

    mode: str = "bilingual_jp_zh"
    burn_in: bool = True
    export_markdown: bool = True
    font_primary: str = "Noto Sans CJK SC"
    font_secondary: str = "Microsoft YaHei"
    font_size_primary: int = 50
    font_size_secondary: int = 34
    primary_color_ass: str = "&H00F8FAFC"
    secondary_color_ass: str = "&H00D8DEE9"
    outline_color_ass: str = "&H55101624"
    back_color_ass: str = "&H70090D18"
    outline_width: float = 2.0
    shadow_depth: float = 1.0
    blur: float = 1.8
    fade_in_ms: int = 220
    fade_out_ms: int = 260
    safe_margin_h: int = 120
    safe_margin_v: int = 52
    max_chars_per_line: int = 26

    def __post_init__(self) -> None:
        if self.mode not in SUBTITLE_MODES:
            raise ValueError(
                f"subtitle.mode must be one of {SUBTITLE_MODES}, got {self.mode!r}"
            )
        self.burn_in = bool(self.burn_in)
        self.export_markdown = bool(self.export_markdown)
        self.font_primary = str(self.font_primary or "Noto Sans CJK SC").strip()
        self.font_secondary = str(self.font_secondary or "Microsoft YaHei").strip()
        for color_field in (
            "primary_color_ass",
            "secondary_color_ass",
            "outline_color_ass",
            "back_color_ass",
        ):
            raw_color = str(getattr(self, color_field) or "").strip()
            if (
                len(raw_color) not in (8, 10)
                or not raw_color.startswith(("&H", "&h"))
                or not all(ch in "0123456789abcdefABCDEF" for ch in raw_color[2:])
            ):
                raise ValueError(
                    f"subtitle.{color_field} must be a valid ASS hex color (&HRRGGBB or &HAABBGGRR), got {raw_color!r}"
                )
            setattr(self, color_field, f"&H{raw_color[2:].upper()}")
        self.font_size_primary = _clamp_int_check(
            "subtitle.font_size_primary", self.font_size_primary, 24, 72
        )
        self.font_size_secondary = _clamp_int_check(
            "subtitle.font_size_secondary", self.font_size_secondary, 18, 56
        )
        self.outline_width = _clamp_check(
            "subtitle.outline_width", self.outline_width, 0.0, 6.0
        )
        self.shadow_depth = _clamp_check(
            "subtitle.shadow_depth", self.shadow_depth, 0.0, 6.0
        )
        self.blur = _clamp_check("subtitle.blur", self.blur, 0.0, 4.0)
        self.fade_in_ms = _clamp_int_check(
            "subtitle.fade_in_ms", self.fade_in_ms, 0, 1500
        )
        self.fade_out_ms = _clamp_int_check(
            "subtitle.fade_out_ms", self.fade_out_ms, 0, 1500
        )
        self.safe_margin_h = _clamp_int_check(
            "subtitle.safe_margin_h", self.safe_margin_h, 20, 260
        )
        self.safe_margin_v = _clamp_int_check(
            "subtitle.safe_margin_v", self.safe_margin_v, 24, 160
        )
        self.max_chars_per_line = _clamp_int_check(
            "subtitle.max_chars_per_line", self.max_chars_per_line, 10, 60
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "burn_in": self.burn_in,
            "export_markdown": self.export_markdown,
            "font_primary": self.font_primary,
            "font_secondary": self.font_secondary,
            "font_size_primary": self.font_size_primary,
            "font_size_secondary": self.font_size_secondary,
            "primary_color_ass": self.primary_color_ass,
            "secondary_color_ass": self.secondary_color_ass,
            "outline_color_ass": self.outline_color_ass,
            "back_color_ass": self.back_color_ass,
            "outline_width": self.outline_width,
            "shadow_depth": self.shadow_depth,
            "blur": self.blur,
            "fade_in_ms": self.fade_in_ms,
            "fade_out_ms": self.fade_out_ms,
            "safe_margin_h": self.safe_margin_h,
            "safe_margin_v": self.safe_margin_v,
            "max_chars_per_line": self.max_chars_per_line,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SubtitleStyleConfig:
        if not data:
            return cls()
        return cls(
            mode=str(data.get("mode", "bilingual_jp_zh")),
            burn_in=bool(data.get("burn_in", True)),
            export_markdown=bool(data.get("export_markdown", True)),
            font_primary=str(data.get("font_primary", "Noto Sans CJK SC")),
            font_secondary=str(data.get("font_secondary", "Microsoft YaHei")),
            font_size_primary=int(data.get("font_size_primary", 50)),
            font_size_secondary=int(data.get("font_size_secondary", 34)),
            primary_color_ass=str(data.get("primary_color_ass", "&H00F8FAFC")),
            secondary_color_ass=str(data.get("secondary_color_ass", "&H00D8DEE9")),
            outline_color_ass=str(data.get("outline_color_ass", "&H55101624")),
            back_color_ass=str(data.get("back_color_ass", "&H70090D18")),
            outline_width=float(data.get("outline_width", 2.0)),
            shadow_depth=float(data.get("shadow_depth", 1.0)),
            blur=float(data.get("blur", 1.8)),
            fade_in_ms=int(data.get("fade_in_ms", 220)),
            fade_out_ms=int(data.get("fade_out_ms", 260)),
            safe_margin_h=int(data.get("safe_margin_h", 120)),
            safe_margin_v=int(data.get("safe_margin_v", 52)),
            max_chars_per_line=int(data.get("max_chars_per_line", 26)),
        )


@dataclass(slots=True)
class VideoRenderConfig:
    """Video mastering, encoding, and visual motion configuration."""

    output_format: str = "mp4"
    resolution: str = "720p"
    fps: int = 24
    crf: int = 23
    audio_bitrate_kbps: int = 192
    target_lufs: float = -18.0
    true_peak_dbtp: float = -1.5
    lra_target: float = 16.0
    encoder_preference: str = "auto"
    visual_theme: str = "starlight_bokeh"
    ken_burns_enabled: bool = False
    bokeh_density: int = 0
    audio_glow_bar_enabled: bool = False
    ffmpeg_path: str = ""
    cover_image_path: str = ""

    def __post_init__(self) -> None:
        if self.output_format not in OUTPUT_FORMATS:
            raise ValueError(
                f"video.output_format must be one of {OUTPUT_FORMATS}, got {self.output_format!r}"
            )
        if self.resolution not in RESOLUTION_MAP:
            raise ValueError(
                f"video.resolution must be one of {tuple(RESOLUTION_MAP)}, got {self.resolution!r}"
            )
        self.fps = _clamp_int_check("video.fps", self.fps, 15, 30)
        self.crf = _clamp_int_check("video.crf", self.crf, 16, 30)
        self.audio_bitrate_kbps = _clamp_int_check(
            "video.audio_bitrate_kbps", self.audio_bitrate_kbps, 96, 320
        )
        self.target_lufs = _clamp_check(
            "video.target_lufs", self.target_lufs, -24.0, -12.0
        )
        self.true_peak_dbtp = _clamp_check(
            "video.true_peak_dbtp", self.true_peak_dbtp, -3.0, -0.5
        )
        self.lra_target = _clamp_check("video.lra_target", self.lra_target, 4.0, 20.0)
        if self.encoder_preference not in ENCODER_PREFERENCES:
            raise ValueError(
                f"video.encoder_preference must be one of {ENCODER_PREFERENCES}, got {self.encoder_preference!r}"
            )
        if self.visual_theme not in VISUAL_THEMES:
            raise ValueError(
                f"video.visual_theme must be one of {VISUAL_THEMES}, got {self.visual_theme!r}"
            )
        self.ken_burns_enabled = bool(self.ken_burns_enabled)
        self.bokeh_density = _clamp_int_check(
            "video.bokeh_density", self.bokeh_density, 0, 100
        )
        self.audio_glow_bar_enabled = bool(self.audio_glow_bar_enabled)
        self.ffmpeg_path = str(self.ffmpeg_path or "").strip()
        self.cover_image_path = str(self.cover_image_path or "").strip()

    @property
    def dimensions(self) -> tuple[int, int]:
        return RESOLUTION_MAP[self.resolution]

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_format": self.output_format,
            "resolution": self.resolution,
            "fps": self.fps,
            "crf": self.crf,
            "audio_bitrate_kbps": self.audio_bitrate_kbps,
            "target_lufs": self.target_lufs,
            "true_peak_dbtp": self.true_peak_dbtp,
            "lra_target": self.lra_target,
            "encoder_preference": self.encoder_preference,
            "visual_theme": self.visual_theme,
            "ken_burns_enabled": self.ken_burns_enabled,
            "bokeh_density": self.bokeh_density,
            "audio_glow_bar_enabled": self.audio_glow_bar_enabled,
            "ffmpeg_path": self.ffmpeg_path,
            "cover_image_path": self.cover_image_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> VideoRenderConfig:
        if not data:
            return cls()
        return cls(
            output_format=str(data.get("output_format", "mp4")),
            resolution=str(data.get("resolution", "720p")),
            fps=int(data.get("fps", 24)),
            crf=int(data.get("crf", 23)),
            audio_bitrate_kbps=int(data.get("audio_bitrate_kbps", 192)),
            target_lufs=float(data.get("target_lufs", -18.0)),
            true_peak_dbtp=float(data.get("true_peak_dbtp", -1.5)),
            lra_target=float(data.get("lra_target", 16.0)),
            encoder_preference=str(data.get("encoder_preference", "auto")),
            visual_theme=str(data.get("visual_theme", "starlight_bokeh")),
            ken_burns_enabled=bool(data.get("ken_burns_enabled", False)),
            bokeh_density=int(data.get("bokeh_density", 0)),
            audio_glow_bar_enabled=bool(data.get("audio_glow_bar_enabled", False)),
            ffmpeg_path=str(data.get("ffmpeg_path", "")),
            cover_image_path=str(data.get("cover_image_path", "")),
        )


@dataclass(slots=True)
class AsmrStoryboard:
    """Complete deterministic render blueprint for an ASMR production."""

    title: str
    segments: list[AsmrSegment]
    subtitle: str = ""
    preset_id: str = "sleep_whisper"
    language_pair: str = "ja-zh"
    role_name: str = ""
    target_duration_min: float = 12.0
    binaural: BinauralConfig = field(default_factory=BinauralConfig)
    soundscape: SoundscapeConfig = field(default_factory=SoundscapeConfig)
    subtitle_style: SubtitleStyleConfig = field(default_factory=SubtitleStyleConfig)
    video: VideoRenderConfig = field(default_factory=VideoRenderConfig)
    audio_layers: list[AudioLayerSpec] = field(default_factory=list)
    foley_cues: list[FoleyCueSpec] = field(default_factory=list)
    allow_long_pauses: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    enforce_pacing: InitVar[bool] = True

    def __post_init__(self, enforce_pacing: bool = True) -> None:
        self.title = str(self.title or "").strip()
        if not self.title:
            raise ValueError("storyboard.title cannot be empty")
        self.subtitle = str(self.subtitle or "").strip()
        self.preset_id = str(self.preset_id or "custom").strip() or "custom"
        self.language_pair = str(self.language_pair or "ja-zh").strip()
        self.role_name = str(self.role_name or "").strip()
        dur_val = float(self.target_duration_min)
        if not math.isfinite(dur_val) or dur_val <= 0.0:
            raise ValueError(
                f"storyboard.target_duration_min must be a finite number > 0, got {self.target_duration_min!r}"
            )
        self.target_duration_min = dur_val
        self.allow_long_pauses = bool(self.allow_long_pauses)
        if not self.segments:
            raise ValueError("storyboard.segments must contain at least 1 segment")
        normalized: list[AsmrSegment] = []
        for idx, seg in enumerate(self.segments):
            if not isinstance(seg, AsmrSegment):
                seg = AsmrSegment.from_dict(seg, default_index=idx)
            seg.index = idx
            normalized.append(seg)
        self.segments = normalized
        norm_layers: list[AudioLayerSpec] = []
        for layer in (self.audio_layers or ()):
            if not isinstance(layer, AudioLayerSpec):
                layer = AudioLayerSpec.from_dict(layer)
            norm_layers.append(layer)
        self.audio_layers = norm_layers
        norm_cues: list[FoleyCueSpec] = []
        for cue in (self.foley_cues or ()):
            if not isinstance(cue, FoleyCueSpec):
                cue = FoleyCueSpec.from_dict(cue)
            norm_cues.append(cue)
        self.foley_cues = norm_cues
        if not isinstance(self.metadata, dict):
            self.metadata = {}
        self.validate(enforce_pacing=bool(enforce_pacing))

    def _foley_covered_pause_sec(self, seg_idx: int, pause_sec: float) -> float:
        """Compute merged seconds of segment ``seg_idx``'s post-speech pause covered by anchored foley cues.

        Uses exact interval union clamped to ``[0.0, pause_sec]`` so overlapping
        cues are never double-counted while genuine ear-cleaning / brushing /
        tapping cues anchored inside a pause are accurately deducted.
        """
        if pause_sec <= 0.0 or not self.foley_cues:
            return 0.0

        intervals: list[tuple[float, float]] = []
        last_idx = len(self.segments) - 1

        for cue in self.foley_cues:
            phase = cue.anchor_phase
            if phase == "after_pause":
                if cue.anchor_segment_index != seg_idx:
                    continue
                rel_start = float(cue.offset_sec)
                if cue.duration_sec is not None:
                    if cue.repeat_pattern in ("rhythmic", "organic_interval"):
                        if cue.repeat_count is not None:
                            span = max(
                                cue.duration_sec,
                                (cue.repeat_count - 1) * cue.repeat_interval_sec
                                + cue.duration_sec,
                            )
                            rel_end = rel_start + span
                        else:
                            # Repeats until pause_end in render_foley_events_track
                            rel_end = pause_sec
                    else:
                        rel_end = rel_start + float(cue.duration_sec)
                else:
                    if cue.repeat_pattern in ("rhythmic", "organic_interval"):
                        if cue.repeat_count is not None:
                            span = max(
                                cue.repeat_interval_sec,
                                cue.repeat_count * cue.repeat_interval_sec,
                            )
                            rel_end = rel_start + span
                        else:
                            rel_end = pause_sec
                    else:
                        # Single-shot after_pause without explicit duration_sec:
                        # cap conservatively (matching soundscape playback without letting
                        # an unbounded short click bypass dead-air validation).
                        rel_end = rel_start + 4.0
            elif phase == "span_segments":
                # In soundscape.py, repeat_pattern="once" plays only a single trigger at
                # seg[start_idx].start_sec + offset_sec and does NOT repeat across every
                # intermediate pause; only repeating patterns continuously cover spans.
                if cue.repeat_pattern not in ("rhythmic", "organic_interval"):
                    continue
                start_idx = (
                    cue.anchor_segment_index
                    if cue.anchor_segment_index is not None
                    else 0
                )
                end_idx = (
                    cue.span_end_segment_index
                    if cue.span_end_segment_index is not None
                    else min(last_idx, start_idx + 1)
                )
                if not (start_idx <= seg_idx < end_idx):
                    continue
                rel_start = 0.0
                if cue.repeat_count is not None:
                    # Finite repeat_count: estimate remaining total playback span reaching pause seg_idx.
                    unit_dur = (
                        float(cue.duration_sec)
                        if cue.duration_sec is not None
                        else min(float(cue.repeat_interval_sec), 3.0)
                    )
                    total_span = max(
                        unit_dur,
                        max(0, int(cue.repeat_count) - 1) * float(cue.repeat_interval_sec)
                        + unit_dur,
                    )
                    elapsed_before_pause = (
                        sum(
                            float(self.segments[k].pause_after_sec)
                            for k in range(start_idx, seg_idx)
                        )
                        + (seg_idx - start_idx + 1) * 2.0
                        + max(0.0, float(cue.offset_sec))
                    )
                    rem_span = total_span - elapsed_before_pause
                    if rem_span <= 0.0:
                        continue
                    rel_end = min(pause_sec, rem_span)
                else:
                    rel_end = pause_sec
            elif phase == "before":
                if cue.anchor_segment_index != seg_idx + 1:
                    continue
                dur = float(cue.duration_sec) if cue.duration_sec is not None else min(pause_sec, 3.0)
                rel_end = pause_sec + float(cue.offset_sec)
                rel_start = rel_end - dur
            else:
                continue

            clamped_start = max(0.0, min(pause_sec, rel_start))
            clamped_end = max(0.0, min(pause_sec, rel_end))
            if clamped_end > clamped_start:
                intervals.append((clamped_start, clamped_end))

        if not intervals:
            return 0.0
        intervals.sort()
        merged_total = 0.0
        cur_start, cur_end = intervals[0]
        for nxt_start, nxt_end in intervals[1:]:
            if nxt_start <= cur_end:
                if nxt_end > cur_end:
                    cur_end = nxt_end
            else:
                merged_total += cur_end - cur_start
                cur_start, cur_end = nxt_start, nxt_end
        merged_total += cur_end - cur_start
        return min(pause_sec, merged_total)

    def effective_inter_sentence_pauses(self) -> list[float]:
        """Return inter-sentence dead-air pauses after deducting anchored foley cue durations."""
        out: list[float] = []
        for idx, seg in enumerate(self.segments[:-1]):
            covered = self._foley_covered_pause_sec(idx, seg.pause_after_sec)
            out.append(max(0.0, seg.pause_after_sec - covered))
        return out

    def validate(self, *, enforce_pacing: bool = True) -> None:
        """Validate storyboard-level pacing and structural invariants."""
        if not self.segments:
            raise ValueError("storyboard.segments must contain at least 1 segment")
        if enforce_pacing and len(self.segments) >= 6 and not self.allow_long_pauses:
            raw_pauses = [seg.pause_after_sec for seg in self.segments[:-1]]
            effective_pauses = self.effective_inter_sentence_pauses()
            med = float(statistics.median(effective_pauses))
            if med > 4.5:
                raw_med = float(statistics.median(raw_pauses))
                deduct_note = (
                    f" (raw {raw_med:.2f}s after deducting anchored foley cues)"
                    if abs(raw_med - med) > 1e-3
                    else ""
                )
                raise ValueError(
                    f"Median inter-sentence pause_after_sec is {med:.2f}s{deduct_note} (> 4.5s), "
                    "which creates unnatural dead air between sentences. Keep normal pauses within "
                    "0.8–2.5s and add more spoken segments or fuller sentences for longer videos "
                    "(or set allow_long_pauses=true ONLY if the user explicitly asked for sparse "
                    "meditation-style long silences)."
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "preset_id": self.preset_id,
            "language_pair": self.language_pair,
            "role_name": self.role_name,
            "target_duration_min": self.target_duration_min,
            "segments": [seg.to_dict() for seg in self.segments],
            "binaural": self.binaural.to_dict(),
            "soundscape": self.soundscape.to_dict(),
            "subtitle_style": self.subtitle_style.to_dict(),
            "video": self.video.to_dict(),
            "audio_layers": [layer.to_dict() for layer in self.audio_layers],
            "foley_cues": [cue.to_dict() for cue in self.foley_cues],
            "allow_long_pauses": self.allow_long_pauses,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        enforce_pacing: bool = True,
    ) -> AsmrStoryboard:
        if not isinstance(data, dict):
            raise ValueError("storyboard payload must be a JSON object")
        raw_segments = data.get("segments")
        if not isinstance(raw_segments, list):
            raise ValueError("storyboard.segments must be a list")
        segments = [
            AsmrSegment.from_dict(item, default_index=idx)
            for idx, item in enumerate(raw_segments)
        ]
        raw_layers = data.get("audio_layers") or []
        if not isinstance(raw_layers, list):
            raise ValueError("storyboard.audio_layers must be a list")
        audio_layers = [AudioLayerSpec.from_dict(item) for item in raw_layers]
        raw_cues = data.get("foley_cues") or []
        if not isinstance(raw_cues, list):
            raise ValueError("storyboard.foley_cues must be a list")
        foley_cues = [FoleyCueSpec.from_dict(item) for item in raw_cues]
        return cls(
            title=str(data.get("title", "")),
            subtitle=str(data.get("subtitle", "")),
            preset_id=str(data.get("preset_id", "sleep_whisper")),
            language_pair=str(data.get("language_pair", "ja-zh")),
            role_name=str(data.get("role_name", "")),
            target_duration_min=float(data.get("target_duration_min", 12.0)),
            segments=segments,
            binaural=BinauralConfig.from_dict(data.get("binaural")),
            soundscape=SoundscapeConfig.from_dict(data.get("soundscape")),
            subtitle_style=SubtitleStyleConfig.from_dict(data.get("subtitle_style")),
            video=VideoRenderConfig.from_dict(data.get("video")),
            audio_layers=audio_layers,
            foley_cues=foley_cues,
            allow_long_pauses=bool(data.get("allow_long_pauses", False)),
            metadata=dict(data.get("metadata") or {}),
            enforce_pacing=bool(enforce_pacing),
        )


@dataclass(slots=True)
class RenderProgress:
    """Real-time job stage & segment progress snapshot."""

    job_id: str
    stage: str = "queued"
    progress_percent: float = 0.0
    current_segment: int = 0
    total_segments: int = 0
    message: str = "等待开始"
    updated_at: float = field(default_factory=time.time)
    eta_sec: float | None = None
    metrics: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.progress_percent = max(0.0, min(100.0, float(self.progress_percent)))
        self.current_segment = max(0, int(self.current_segment))
        self.total_segments = max(0, int(self.total_segments))

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "stage": self.stage,
            "progress_percent": round(self.progress_percent, 2),
            "current_segment": self.current_segment,
            "total_segments": self.total_segments,
            "message": self.message,
            "updated_at": self.updated_at,
            "eta_sec": self.eta_sec,
            "metrics": dict(self.metrics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenderProgress:
        return cls(
            job_id=str(data.get("job_id", "")),
            stage=str(data.get("stage", "queued")),
            progress_percent=float(data.get("progress_percent", 0.0)),
            current_segment=int(data.get("current_segment", 0)),
            total_segments=int(data.get("total_segments", 0)),
            message=str(data.get("message", "")),
            updated_at=float(data.get("updated_at", time.time())),
            eta_sec=(
                float(data["eta_sec"]) if data.get("eta_sec") is not None else None
            ),
            metrics=dict(data.get("metrics") or {}),
        )


@dataclass(slots=True)
class AsmrJob:
    """Persistent ASMR render job record."""

    job_id: str
    storyboard: AsmrStoryboard
    status: str = "queued"
    owner_id: str = ""
    session_umo: str = ""
    progress: RenderProgress | None = None
    outputs: dict[str, str] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    completed_at: float | None = None

    def __post_init__(self) -> None:
        if not self.job_id:
            self.job_id = f"asmr_{uuid.uuid4().hex[:12]}"
        if self.status not in JOB_STATUSES:
            raise ValueError(
                f"job.status must be one of {JOB_STATUSES}, got {self.status!r}"
            )
        if self.progress is None:
            self.progress = RenderProgress(
                job_id=self.job_id,
                stage=self.status,
                progress_percent=0.0,
                current_segment=0,
                total_segments=len(self.storyboard.segments),
                message="任务已创建",
                updated_at=self.updated_at,
            )

    @property
    def title(self) -> str:
        return self.storyboard.title

    @property
    def preset_id(self) -> str:
        return self.storyboard.preset_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "title": self.storyboard.title,
            "preset_id": self.storyboard.preset_id,
            "owner_id": self.owner_id,
            "session_umo": self.session_umo,
            "storyboard": self.storyboard.to_dict(),
            "progress": self.progress.to_dict() if self.progress else None,
            "outputs": dict(self.outputs),
            "metrics": dict(self.metrics),
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        enforce_pacing: bool = True,
    ) -> AsmrJob:
        storyboard = AsmrStoryboard.from_dict(
            data["storyboard"],
            enforce_pacing=bool(enforce_pacing),
        )
        progress_raw = data.get("progress")
        progress = (
            RenderProgress.from_dict(progress_raw)
            if isinstance(progress_raw, dict)
            else None
        )
        return cls(
            job_id=str(data.get("job_id", "")),
            storyboard=storyboard,
            status=str(data.get("status", "queued")),
            owner_id=str(data.get("owner_id", "")),
            session_umo=str(data.get("session_umo", "")),
            progress=progress,
            outputs=dict(data.get("outputs") or {}),
            metrics=dict(data.get("metrics") or {}),
            error=str(data.get("error", "")),
            created_at=float(data.get("created_at", time.time())),
            updated_at=float(data.get("updated_at", time.time())),
            completed_at=(
                float(data["completed_at"])
                if data.get("completed_at") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class AsmrPreset:
    """Curated acoustic, soundscape, and visual recipe."""

    preset_id: str
    name_zh: str
    name_en: str
    tagline_zh: str
    description_zh: str
    accent_color: str
    default_duration_min: int
    default_distance_m: float
    binaural: BinauralConfig
    soundscape: SoundscapeConfig
    subtitle_style: SubtitleStyleConfig
    video: VideoRenderConfig
    sample_segments: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "name_zh": self.name_zh,
            "name_en": self.name_en,
            "tagline_zh": self.tagline_zh,
            "description_zh": self.description_zh,
            "accent_color": self.accent_color,
            "default_duration_min": self.default_duration_min,
            "default_distance_m": self.default_distance_m,
            "binaural": self.binaural.to_dict(),
            "soundscape": self.soundscape.to_dict(),
            "subtitle_style": self.subtitle_style.to_dict(),
            "video": self.video.to_dict(),
            "sample_segments": [dict(seg) for seg in self.sample_segments],
        }

    def build_storyboard(
        self,
        title: str,
        segments: list[AsmrSegment] | None = None,
        *,
        role_name: str = "",
        language_pair: str = "ja-zh",
        target_duration_min: float | None = None,
    ) -> AsmrStoryboard:
        segs = (
            list(segments)
            if segments
            else [
                AsmrSegment.from_dict(item, default_index=i)
                for i, item in enumerate(self.sample_segments)
            ]
        )
        return AsmrStoryboard(
            title=title,
            subtitle=self.tagline_zh,
            preset_id=self.preset_id,
            language_pair=language_pair,
            role_name=role_name,
            target_duration_min=(
                float(target_duration_min)
                if target_duration_min is not None
                else float(self.default_duration_min)
            ),
            segments=segs,
            binaural=BinauralConfig.from_dict(self.binaural.to_dict()),
            soundscape=SoundscapeConfig.from_dict(self.soundscape.to_dict()),
            subtitle_style=SubtitleStyleConfig.from_dict(self.subtitle_style.to_dict()),
            video=VideoRenderConfig.from_dict(self.video.to_dict()),
        )


BUILTIN_PRESETS: dict[str, AsmrPreset] = {
    "sleep_whisper": AsmrPreset(
        preset_id="sleep_whisper",
        name_zh="耳畔哄睡",
        name_en="Sleep Whisper",
        tagline_zh="0.22m 贴耳气声 · 柔和左右慢扫耳 · 星光焦外",
        description_zh="专为深夜入眠打造的极近场耳语配方：细腻低频温暖度搭配 6.8 kHz 齿音柔化，伴随极轻晚风与被褥衣料声，帮你慢慢放下思绪安稳入睡。",
        accent_color="#8B9CFF",
        default_duration_min=15,
        default_distance_m=0.22,
        binaural=BinauralConfig(
            enabled=True,
            sample_rate=48000,
            pan_width_scale=1.0,
            proximity_warmth_db=3.5,
            deesser_strength=0.65,
            breath_softening=0.60,
            crossfade_ms=220.0,
        ),
        soundscape=SoundscapeConfig(
            ambient_mix_percent=18.0,
            rain=0.18,
            raindrops=0.10,
            fireplace=0.0,
            wind=0.22,
            fabric=0.20,
            heartbeat=0.0,
            heartbeat_bpm=56.0,
            room_tone=0.20,
            ducking_depth_db=0.0,
            ducking_release_ms=750.0,
            mix_mode="constant_carve",
            ms_carve_depth_db=-2.5,
            ms_carve_freq_hz=2500.0,
            room_preset="warm_bedroom",
            room_wet_voice=0.03,
            room_wet_foley=0.16,
            prefer_real_assets=True,
            seed=101,
        ),
        subtitle_style=SubtitleStyleConfig(
            mode="bilingual_jp_zh",
            blur=2.0,
            fade_in_ms=240,
            fade_out_ms=300,
        ),
        video=VideoRenderConfig(
            visual_theme="starlight_bokeh",
            target_lufs=-18.5,
            true_peak_dbtp=-1.5,
            ken_burns_enabled=False,
            bokeh_density=0,
            audio_glow_bar_enabled=False,
        ),
        sample_segments=(
            {
                "index": 0,
                "text_spoken": "ねえ、今日も一日おつかれさま。もう何も考えなくていいよ。",
                "text_subtitle_primary": "ねえ、今日も一日おつかれさま。もう何も考えなくていいよ。",
                "text_subtitle_secondary": "呐，今天一整天也辛苦啦。现在什么都不用再想了哦。",
                "pause_after_sec": 1.6,
                "pan_start_deg": -55.0,
                "pan_end_deg": -20.0,
                "distance_m": 0.22,
                "emotion": "whisper",
                "whisper_hint": "soft close left ear",
            },
            {
                "index": 1,
                "text_spoken": "ゆっくり目を閉じて、呼吸に合わせて力を抜いてね。",
                "text_subtitle_primary": "ゆっくり目を閉じて、呼吸に合わせて力を抜いてね。",
                "text_subtitle_secondary": "慢慢闭上眼睛，跟着呼吸把肩膀放松下来吧。",
                "pause_after_sec": 2.0,
                "pan_start_deg": -15.0,
                "pan_end_deg": 55.0,
                "distance_m": 0.20,
                "emotion": "sleepy",
                "whisper_hint": "slow gentle sweep to right ear",
            },
        ),
    ),
    "rainy_fireplace": AsmrPreset(
        preset_id="rainy_fireplace",
        name_zh="雨夜壁炉",
        name_en="Rainy Fireplace",
        tagline_zh="窗外粉噪细雨 · 泊松微雨滴 · 暖炉柴火噼啪",
        description_zh="雨声与暖炉交织的沉浸式避风港：窗外绵密细雨与晶莹微气泡雨滴层层铺开，屋里壁炉轻柔作响，人声在 0.34m 暖意距离中娓娓道来。",
        accent_color="#F59E56",
        default_duration_min=20,
        default_distance_m=0.34,
        binaural=BinauralConfig(
            enabled=True,
            sample_rate=48000,
            pan_width_scale=0.88,
            proximity_warmth_db=3.0,
            deesser_strength=0.55,
            breath_softening=0.50,
            crossfade_ms=200.0,
        ),
        soundscape=SoundscapeConfig(
            ambient_mix_percent=28.0,
            rain=0.58,
            raindrops=0.45,
            fireplace=0.52,
            wind=0.18,
            fabric=0.08,
            heartbeat=0.0,
            heartbeat_bpm=58.0,
            room_tone=0.16,
            ducking_depth_db=0.0,
            ducking_release_ms=700.0,
            mix_mode="constant_carve",
            ms_carve_depth_db=-2.5,
            ms_carve_freq_hz=2500.0,
            room_preset="wooden_cabin",
            room_wet_voice=0.04,
            room_wet_foley=0.18,
            prefer_real_assets=True,
            seed=202,
        ),
        subtitle_style=SubtitleStyleConfig(
            mode="bilingual_jp_zh",
            blur=1.8,
            fade_in_ms=220,
            fade_out_ms=260,
        ),
        video=VideoRenderConfig(
            visual_theme="fireplace_glow",
            target_lufs=-18.0,
            true_peak_dbtp=-1.5,
            ken_burns_enabled=False,
            bokeh_density=0,
            audio_glow_bar_enabled=False,
        ),
        sample_segments=(
            {
                "index": 0,
                "text_spoken": "外は静かな雨だね。暖炉のそばはあったかいから、こっちにおいで。",
                "text_subtitle_primary": "外は静かな雨だね。暖炉のそばはあったかいから、こっちにおいで。",
                "text_subtitle_secondary": "外面下着安静的雨呢。壁炉边很暖和，靠过来一点吧。",
                "pause_after_sec": 1.8,
                "pan_start_deg": -35.0,
                "pan_end_deg": 10.0,
                "distance_m": 0.34,
                "emotion": "warm",
                "whisper_hint": "warm fireside intimacy",
            },
            {
                "index": 1,
                "text_spoken": "雨音とパチパチ鳴る火の音を聴きながら、今夜はゆっくり休もう。",
                "text_subtitle_primary": "雨音とパチパチ鳴る火の音を聴きながら、今夜はゆっくり休もう。",
                "text_subtitle_secondary": "听着雨声和噼啪作响的炉火，今晚就好好休息吧。",
                "pause_after_sec": 2.2,
                "pan_start_deg": 15.0,
                "pan_end_deg": 45.0,
                "distance_m": 0.30,
                "emotion": "gentle",
                "whisper_hint": "cozy relaxed pace",
            },
        ),
    ),
    "heartbeat_hug": AsmrPreset(
        preset_id="heartbeat_hug",
        name_zh="贴胸心跳",
        name_en="Heartbeat Hug",
        tagline_zh="0.18m 拥抱距离 · 52 BPM 睡前贴胸心跳 · 柔软被褥摩挲",
        description_zh="如依偎在怀中的超近距离安抚配方：温和低通的 52 BPM 双峰扑通睡前慢心跳稳定引导呼吸放缓，搭配轻柔织物摩擦与耳畔轻叹。",
        accent_color="#F472B6",
        default_duration_min=15,
        default_distance_m=0.18,
        binaural=BinauralConfig(
            enabled=True,
            sample_rate=48000,
            pan_width_scale=0.92,
            proximity_warmth_db=4.2,
            deesser_strength=0.68,
            breath_softening=0.65,
            crossfade_ms=240.0,
        ),
        soundscape=SoundscapeConfig(
            ambient_mix_percent=16.0,
            rain=0.08,
            raindrops=0.0,
            fireplace=0.0,
            wind=0.05,
            fabric=0.38,
            heartbeat=0.62,
            heartbeat_bpm=52.0,
            room_tone=0.18,
            ducking_depth_db=0.0,
            ducking_release_ms=800.0,
            mix_mode="constant_carve",
            ms_carve_depth_db=-2.5,
            ms_carve_freq_hz=2500.0,
            room_preset="warm_bedroom",
            room_wet_voice=0.03,
            room_wet_foley=0.15,
            prefer_real_assets=True,
            seed=303,
        ),
        subtitle_style=SubtitleStyleConfig(
            mode="bilingual_jp_zh",
            blur=2.0,
            fade_in_ms=250,
            fade_out_ms=300,
        ),
        video=VideoRenderConfig(
            visual_theme="aurora_mist",
            target_lufs=-18.5,
            true_peak_dbtp=-1.5,
            ken_burns_enabled=False,
            bokeh_density=0,
            audio_glow_bar_enabled=False,
        ),
        sample_segments=(
            {
                "index": 0,
                "text_spoken": "大丈夫、ちゃんとここにいるよ。ほら、鼓動が聞こえる？",
                "text_subtitle_primary": "大丈夫、ちゃんとここにいるよ。ほら、鼓動が聞こえる？",
                "text_subtitle_secondary": "没关系的，我一直都在这里哦。听，能听见心跳声吗？",
                "pause_after_sec": 2.0,
                "pan_start_deg": -25.0,
                "pan_end_deg": -65.0,
                "distance_m": 0.18,
                "emotion": "whisper",
                "whisper_hint": "ultra close embrace",
            },
            {
                "index": 1,
                "text_spoken": "このまま安心しておやすみ。朝までずっとそばにいるからね。",
                "text_subtitle_primary": "このまま安心しておやすみ。朝までずっとそばにいるからね。",
                "text_subtitle_secondary": "就这样安心睡吧，我会一直陪在你身边直到天亮。",
                "pause_after_sec": 2.4,
                "pan_start_deg": 20.0,
                "pan_end_deg": 60.0,
                "distance_m": 0.18,
                "emotion": "sleepy",
                "whisper_hint": "soothing affectionate whisper",
            },
        ),
    ),
    "morning_soft": AsmrPreset(
        preset_id="morning_soft",
        name_zh="轻语早安",
        name_en="Morning Soft",
        tagline_zh="0.42m 晨光通透耳语 · 轻风与稀疏晨露 · 柔和唤醒",
        description_zh="轻盈清透的清晨伴醒配方：适度拉开空间距离并减轻低频厚重感，伴随淡淡晨风与窗边微雨光影，用温柔声音点亮新一天的开始。",
        accent_color="#38BDF8",
        default_duration_min=8,
        default_distance_m=0.42,
        binaural=BinauralConfig(
            enabled=True,
            sample_rate=48000,
            pan_width_scale=0.80,
            proximity_warmth_db=1.8,
            deesser_strength=0.45,
            breath_softening=0.40,
            crossfade_ms=140.0,
        ),
        soundscape=SoundscapeConfig(
            ambient_mix_percent=18.0,
            rain=0.14,
            raindrops=0.22,
            fireplace=0.0,
            wind=0.26,
            fabric=0.10,
            heartbeat=0.0,
            heartbeat_bpm=62.0,
            room_tone=0.14,
            ducking_depth_db=0.0,
            ducking_release_ms=520.0,
            mix_mode="constant_carve",
            ms_carve_depth_db=-2.0,
            ms_carve_freq_hz=2500.0,
            room_preset="quiet_studio",
            room_wet_voice=0.035,
            room_wet_foley=0.12,
            prefer_real_assets=True,
            seed=404,
        ),
        subtitle_style=SubtitleStyleConfig(
            mode="bilingual_jp_zh",
            blur=1.5,
            fade_in_ms=200,
            fade_out_ms=240,
        ),
        video=VideoRenderConfig(
            visual_theme="rain_window",
            target_lufs=-16.5,
            true_peak_dbtp=-1.5,
            ken_burns_enabled=False,
            bokeh_density=0,
            audio_glow_bar_enabled=False,
        ),
        sample_segments=(
            {
                "index": 0,
                "text_spoken": "おはよう。朝だよ、もう少しだけ伸びをしてから起きようね。",
                "text_subtitle_primary": "おはよう。朝だよ、もう少しだけ伸びをしてから起きようね。",
                "text_subtitle_secondary": "早安。天亮啦，再轻轻伸个懒腰然后起床吧。",
                "pause_after_sec": 1.4,
                "pan_start_deg": -35.0,
                "pan_end_deg": 25.0,
                "distance_m": 0.42,
                "emotion": "soft_smile",
                "whisper_hint": "bright gentle morning greeting",
            },
            {
                "index": 1,
                "text_spoken": "今日もいい一日になりますように。いってらっしゃい。",
                "text_subtitle_primary": "今日もいい一日になりますように。いってらっしゃい。",
                "text_subtitle_secondary": "愿你今天也能度过美好的一天，路上小心哦。",
                "pause_after_sec": 1.5,
                "pan_start_deg": 30.0,
                "pan_end_deg": 0.0,
                "distance_m": 0.38,
                "emotion": "warm",
                "whisper_hint": "gentle encouraging farewell",
            },
        ),
    ),
}


def get_preset(preset_id: str) -> AsmrPreset:
    key = str(preset_id or "").strip()
    if key not in BUILTIN_PRESETS:
        raise KeyError(
            f"Unknown preset_id {preset_id!r}. Available: {sorted(BUILTIN_PRESETS)}"
        )
    return BUILTIN_PRESETS[key]


def list_presets() -> list[dict[str, Any]]:
    return [preset.to_dict() for preset in BUILTIN_PRESETS.values()]


__all__ = [
    "AUDIO_LAYER_SOURCES",
    "AsmrJob",
    "AsmrPreset",
    "AsmrSegment",
    "AsmrStoryboard",
    "AudioLayerSpec",
    "BUILTIN_PRESETS",
    "BinauralConfig",
    "ENCODER_PREFERENCES",
    "FOLEY_ANCHOR_PHASES",
    "FOLEY_REPEAT_PATTERNS",
    "FoleyCueSpec",
    "HRTF_MODES",
    "JOB_STATUSES",
    "MIX_MODES",
    "OUTPUT_FORMATS",
    "RESOLUTION_MAP",
    "ROOM_PRESET_IDS",
    "RenderProgress",
    "SPATIAL_MODES",
    "SUBTITLE_MODES",
    "SUPPORTED_SAMPLE_RATES",
    "SoundscapeConfig",
    "SubtitleStyleConfig",
    "VISUAL_THEMES",
    "VOICE_STYLES",
    "VideoRenderConfig",
    "get_preset",
    "list_presets",
]
