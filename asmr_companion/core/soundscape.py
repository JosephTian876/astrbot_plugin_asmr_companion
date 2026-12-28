"""Hybrid pure-NumPy ambient soundscape, seamless looping & 3D foley timeline engine (V2.0).

Provides:
- V1-compatible procedural ambient synthesis (Voss-McCartney pink rain,
  Poisson Minnaert raindrops, brown-noise fireplace + ember crackles, night wind,
  soft fabric rustle, lub-dub heartbeat, organic room tone)
- Constant natural ASMR mixing default (`DEFAULT_DUCKING_DEPTH_DB = 0.0`,
  `mix_mode = "constant_carve"`) using time-invariant Mid/Side spectral carving
  (ZERO podcast pumping by default), while keeping `"constant_flat"` and legacy
  `"podcast_ducking"` (`apply_sidechain_ducking`) 100% available
- True seamless audio looping (`build_seamless_loop`): interior edge trim +
  RMS/spectral boundary-match loop-point finder + equal-power quarter-sine (`qsin`)
  overlap-add crossfade (2.5-4.0 s default)
- Polymetric prime-length multi-layer bed mixer (`select_coprime_loop_lengths`,
  `mix_polymetric_layers`) keeping layered loops non-repeating for 5+ hours
- Segment-anchored 3D foley timeline compositor (`FoleyEvent`,
  `render_foley_events_track`) supporting `"before"`, `"during"`, `"after_pause"`,
  and `"span_segments"` anchors, `"once" | "rhythmic" | "organic_interval"`
  patterns, and full KU100/SOFA/passthrough/mirror spatialization

Zero AstrBot imports, zero logging/print calls, zero copyrighted audio files.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from .binaural_dsp import (
    BinauralSpatializer,
    SegmentTiming,
    apply_stereo_peak_limiter,
    ensure_stereo,
    measure_active_speech_rms_db,
    resample_audio,
    sanitize_audio,
)
from .models import BinauralConfig, SoundscapeConfig
from .room_acoustics import (
    _fft_convolve_1d_ola,
    apply_room_early_reflections,
    apply_static_ms_carve,
)

DEFAULT_DUCKING_DEPTH_DB = 0.0
DEFAULT_MIX_MODE = "constant_carve"
MIX_MODES: tuple[str, ...] = (
    "constant_carve",
    "constant_flat",
    "podcast_ducking",
)

ANCHOR_PHASES: tuple[str, ...] = (
    "before",
    "during",
    "after_pause",
    "span_segments",
    "absolute",
)

REPEAT_PATTERNS: tuple[str, ...] = (
    "once",
    "rhythmic",
    "organic_interval",
)

# Descending table of mutually distinct prime periods (seconds) for polymetric non-repetition
_POLYMETRIC_PRIME_SECONDS: tuple[int, ...] = (
    53,
    47,
    43,
    41,
    37,
    31,
    29,
    23,
    19,
    17,
    13,
    11,
    7,
    5,
    3,
    2,
)


@dataclass(slots=True)
class PolymetricLayer:
    """Single external/CC0/AI stereo or mono ambient stem for polymetric bed mixing."""

    audio: np.ndarray
    sample_rate: int
    gain_db: float = 0.0
    name: str = ""
    spatial_mode: str = "stereo_bed"
    pan_deg: float = 0.0
    distance_m: float = 0.85
    elevation_deg: float = 0.0
    mirror_ears: bool = False
    crossfade_sec: float = 3.0
    target_period_sec: float | None = None
    preserve_rhythm: bool = False
    category: str = ""


@dataclass(slots=True)
class FoleyEvent:
    """Timed or segment-anchored 3D ASMR foley trigger event on the master timeline."""

    audio: np.ndarray
    sample_rate: int
    anchor_segment_index: int | None = None
    anchor_phase: str = "during"
    offset_sec: float = 0.0
    span_end_segment_index: int | None = None
    repeat_pattern: str = "once"
    repeat_interval_sec: float = 2.0
    repeat_count: int | None = None
    organic_jitter: float = 0.25
    spatial_mode: str = "hrtf_mono"
    pan_start_deg: float = 0.0
    pan_end_deg: float | None = None
    distance_start_m: float = 0.25
    distance_end_m: float | None = None
    elevation_start_deg: float = 0.0
    elevation_end_deg: float | None = None
    mirror_ears: bool = False
    gain_db: float = 0.0
    fade_in_ms: float = 20.0
    fade_out_ms: float = 35.0
    seed: int = 1337
    name: str = ""


_DECORRELATE_SHIFTS_SEC: tuple[float, ...] = (2.3, 3.1, 3.7, 4.3)
_DECORRELATE_A = 0.875 / math.sqrt(0.875 * 0.875 + 0.125 * 0.125)
_DECORRELATE_B = 0.125 / math.sqrt(0.875 * 0.875 + 0.125 * 0.125)


def ambient_target_relative_db(ambient_mix_percent: float) -> float:
    """WA2-calibrated perceptual relative-to-voice ambient level in dB.

    Anchors continuous ambient bed RMS relative to active speech RMS:
      0%   -> muted (-120 dB)
      10%  -> -34.1 dB (WA2 quiet room)
      16%  -> -31.8 dB (heartbeat_hug default)
      18%  -> -31.1 dB (sleep_whisper / morning_soft default)
      20%  -> -30.5 dB (global default)
      28%  -> -28.1 dB (rainy_fireplace default)
      50%  -> -22.9 dB
      100% -> -14.0 dB
    """
    p = max(0.0, min(100.0, float(ambient_mix_percent)))
    if p <= 1e-6:
        return -120.0
    return -42.0 + 28.0 * ((p / 100.0) ** 0.55)


def apply_high_shelf_softening(
    audio: np.ndarray,
    sample_rate: int,
    *,
    cutoff_hz: float = 3800.0,
    gain_db: float = -4.5,
) -> np.ndarray:
    """Apply a constant, time-invariant linear-phase 1st-order high-shelf filter.

    Uses a 513-tap Blackman-windowed symmetric FIR with overlap-add convolution
    so arbitrarily long ambient beds run in constant memory with zero edge dips
    and zero temporal pumping.
    """
    arr = sanitize_audio(audio)
    if arr.size == 0 or abs(float(gain_db)) <= 1e-5 or float(cutoff_hz) <= 0.0:
        return arr.astype(np.float32, copy=True)

    sr = max(1, int(sample_rate))
    is_1d = arr.ndim == 1
    data = arr[:, np.newaxis].astype(np.float64) if is_1d else arr.astype(np.float64)
    n, channels = data.shape

    a_hs = 10.0 ** (float(gain_db) / 20.0)
    fc = max(100.0, min(0.45 * float(sr), float(cutoff_hz)))

    if n < 256:
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
        r2 = (freqs / fc) ** 2
        mag = np.sqrt((1.0 + a_hs * r2) / (1.0 + (1.0 / a_hs) * r2))
        out = np.fft.irfft(np.fft.rfft(data, axis=0) * mag[:, np.newaxis], n=n, axis=0)
        res = sanitize_audio(out)
        return res[:, 0] if is_1d else res

    taps = 513
    n_fft = 1024
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))
    r2 = (freqs / fc) ** 2
    mag = np.sqrt((1.0 + a_hs * r2) / (1.0 + (1.0 / a_hs) * r2))
    half = taps // 2
    ir_full = np.fft.irfft(mag, n=n_fft)
    ir_shifted = np.concatenate([ir_full[n_fft - half :], ir_full[: half + 1]])
    kernel = ir_shifted * np.blackman(taps)

    pad_len = min(half, n - 1)
    out = np.empty((n, channels), dtype=np.float64)
    start = pad_len + half
    for ch in range(channels):
        padded = np.pad(data[:, ch], (pad_len, pad_len), mode="reflect")
        conv = _fft_convolve_1d_ola(padded, kernel, block_size=32768)
        out[:, ch] = conv[start : start + n]

    res = sanitize_audio(out)
    return res[:, 0] if is_1d else res


def measure_stereo_correlation_and_sm(stereo: np.ndarray) -> tuple[float, float]:
    """Measure inter-channel Pearson correlation `r_LR` and Side/Mid ratio in dB."""
    st = ensure_stereo(stereo).astype(np.float64)
    if st.shape[0] < 4:
        return 1.0, -120.0
    left = st[:, 0] - float(np.mean(st[:, 0]))
    right = st[:, 1] - float(np.mean(st[:, 1]))
    e_l = float(np.dot(left, left))
    e_r = float(np.dot(right, right))
    if e_l < 1e-18 or e_r < 1e-18:
        return 1.0, -120.0
    r_lr = float(np.dot(left, right) / math.sqrt(e_l * e_r))
    mid = 0.5 * (left + right)
    side = 0.5 * (left - right)
    e_mid = float(np.dot(mid, mid)) + 1e-18
    e_side = float(np.dot(side, side)) + 1e-18
    sm_db = 10.0 * math.log10(e_side / e_mid)
    return r_lr, sm_db


def _blend_decorrelated_pair(left: np.ndarray, right_shifted: np.ndarray) -> np.ndarray:
    """Energy-preserving cross-blend yielding WA2-grade wide stereo (S/M ~ -2.5 dB, r_LR ~ 0.28)."""
    out = np.empty((left.shape[0], 2), dtype=np.float64)
    out[:, 0] = _DECORRELATE_A * left + _DECORRELATE_B * right_shifted
    out[:, 1] = _DECORRELATE_B * left + _DECORRELATE_A * right_shifted
    return out


def decorrelate_dual_mono_bed(
    stereo: np.ndarray,
    sample_rate: int,
    *,
    shift_sec: float = 2.3,
    sm_threshold_db: float = -18.0,
    corr_threshold: float = 0.92,
) -> np.ndarray:
    """Auto-decorrelate dual-mono `stereo_bed` stems via circular right-channel time shift.

    Detects dual-mono clips (`S/M < -18 dB` or `r_LR > 0.92`) and applies a
    ~2.3 s `np.roll` shift to the right channel (with a click-free 25 ms crossfade
    at the wrap point) plus an energy-preserving cross-blend -> wide, enveloping
    stereo (`S/M ~ -2.5 dB`, `r_LR ~ 0.28`) with ZERO comb filtering.
    Already-wide stereo recordings are returned untouched.
    """
    st = ensure_stereo(stereo).astype(np.float64)
    n = st.shape[0]
    if n < 64:
        return sanitize_audio(st)

    r_lr, sm_db = measure_stereo_correlation_and_sm(st)
    if sm_db >= float(sm_threshold_db) and r_lr <= float(corr_threshold):
        return sanitize_audio(st)

    sr = max(1, int(sample_rate))
    shift = int(round(max(0.05, float(shift_sec)) * sr)) % n
    if shift < max(16, n // 16) or shift > n - max(16, n // 16):
        shift = max(1, int(round(n * 0.37)))

    left = st[:, 0]
    right_raw = st[:, 1]
    right_shift = np.roll(right_raw, shift)

    # Smooth 25 ms crossfade across the single circular wrap seam to guarantee zero click
    xf = min(max(8, int(round(0.025 * sr))), shift // 2, (n - shift) // 2)
    if xf > 2:
        t = np.linspace(0.0, 0.5 * math.pi, xf, dtype=np.float64)
        fade_out = np.cos(t)
        fade_in = np.sin(t)
        # Blend outgoing tail just before wrap with incoming head at `shift`
        tail_piece = right_raw[-xf:]
        head_piece = right_raw[:xf]
        right_shift[shift : shift + xf] = fade_out * tail_piece + fade_in * head_piece

    return sanitize_audio(_blend_decorrelated_pair(left, right_shift))


def calibrate_foley_audio(
    audio: np.ndarray,
    sample_rate: int,
    *,
    target_rms_db: float = -24.0,
    is_fabric: bool = False,
    peak_headroom_db: float = -3.0,
) -> np.ndarray:
    """Normalize individual foley clip to a predictable active-RMS baseline (-24 dBFS).

    Optionally applies gentle -3.5 dB @ 5000 Hz high-shelf softening for cloth /
    fabric foley so rustles stay soft and organic rather than harsh or scratchy.
    """
    arr = sanitize_audio(audio).astype(np.float64)
    if arr.size == 0:
        return arr.astype(np.float32)

    active_db = measure_active_speech_rms_db(
        arr, sample_rate, frame_ms=50.0, floor_db=-48.0
    )
    if active_db is None:
        mean_pow = float(np.mean(arr * arr))
        if mean_pow < 1e-13:
            return sanitize_audio(arr)
        active_db = 10.0 * math.log10(mean_pow)

    delta_db = max(-24.0, min(18.0, float(target_rms_db) - active_db))
    gain_lin = 10.0 ** (delta_db / 20.0)
    peak = float(np.max(np.abs(arr)))
    ceiling = 10.0 ** (float(peak_headroom_db) / 20.0)
    if peak > 1e-9 and peak * gain_lin > ceiling:
        gain_lin = ceiling / peak

    calibrated = sanitize_audio(arr * gain_lin)
    if is_fabric:
        calibrated = apply_high_shelf_softening(
            calibrated,
            sample_rate,
            cutoff_hz=5000.0,
            gain_db=-3.5,
        )
    return calibrated


def _fft_band_shape(
    x: np.ndarray,
    sample_rate: int,
    low_cut_hz: float = 0.0,
    high_cut_hz: float = 0.0,
    order: float = 2.0,
) -> np.ndarray:
    """Apply smooth zero-phase frequency-domain high-pass / low-pass shaping."""
    n = x.shape[0]
    if n < 16:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
    gain = np.ones_like(freqs, dtype=np.float64)
    if low_cut_hz > 0.0:
        ratio = freqs / max(low_cut_hz, 1.0)
        r_pow = np.power(ratio, order)
        gain *= r_pow / np.sqrt(1.0 + r_pow * r_pow)
        gain[0] = 0.0
    if high_cut_hz > 0.0:
        ratio = freqs / max(high_cut_hz, 1.0)
        r_pow = np.power(ratio, order)
        gain *= 1.0 / np.sqrt(1.0 + r_pow * r_pow)
    spec = np.fft.rfft(x.astype(np.float64), axis=0)
    if x.ndim == 2:
        gain = gain[:, np.newaxis]
    return np.fft.irfft(spec * gain, n=n, axis=0)


def generate_voss_pink_noise(
    num_samples: int,
    rng: np.random.Generator,
    num_octaves: int = 12,
) -> np.ndarray:
    """Vectorized Voss-McCartney 1/f pink noise generator (zero Python sample loop)."""
    if num_samples <= 0:
        return np.zeros(0, dtype=np.float64)
    acc = rng.standard_normal(num_samples).astype(np.float64)
    for octave in range(1, num_octaves + 1):
        step = 1 << octave
        n_blocks = int(math.ceil(num_samples / step)) + 1
        vals = rng.standard_normal(n_blocks)
        offset = int(rng.integers(0, step))
        expanded = np.repeat(vals, step)[offset : offset + num_samples]
        acc += expanded
    std = float(np.std(acc))
    if std > 1e-12:
        acc /= std
    return acc


def generate_brown_noise(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
    high_cut_hz: float = 280.0,
) -> np.ndarray:
    """Warm 1/f^2 brown noise synthesized via spectral shaping (drift-free)."""
    if num_samples <= 0:
        return np.zeros(0, dtype=np.float64)
    white = rng.standard_normal(num_samples)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(num_samples, d=1.0 / float(sample_rate))
    shape = 1.0 / np.sqrt(freqs * freqs + 18.0 * 18.0)
    shape[0] = 0.0
    if high_cut_hz > 0.0:
        ratio = freqs / high_cut_hz
        shape /= np.sqrt(1.0 + ratio * ratio * ratio * ratio)
    brown = np.fft.irfft(spec * shape, n=num_samples)
    std = float(np.std(brown))
    if std > 1e-12:
        brown /= std
    return brown


def _synthesize_rain_bed(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    pink_a = generate_voss_pink_noise(num_samples, rng)
    pink_b = generate_voss_pink_noise(num_samples, rng)
    left = 0.82 * pink_a + 0.18 * pink_b
    right = 0.18 * pink_a + 0.82 * pink_b
    stereo = np.stack([left, right], axis=1)
    stereo = _fft_band_shape(stereo, sample_rate, low_cut_hz=110.0, high_cut_hz=3400.0)
    t = np.linspace(0.0, 2.0 * math.pi, num_samples, endpoint=False)
    lfo = 0.90 + 0.10 * np.sin(t)
    return stereo * (0.11 * lfo[:, np.newaxis])


def _synthesize_poisson_raindrops(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
    intensity: float,
) -> np.ndarray:
    """Poisson micro-bubble raindrops with gentle upward Minnaert chirp."""
    out = np.zeros((num_samples, 2), dtype=np.float64)
    duration_sec = num_samples / float(sample_rate)
    rate_hz = 4.0 + 18.0 * intensity
    expected_drops = max(1, int(duration_sec * rate_hz))
    n_drops = min(expected_drops * 2, 1200)

    inter_arrivals = rng.exponential(1.0 / rate_hz, size=n_drops)
    times = np.cumsum(inter_arrivals)
    times = times[times < duration_sec]

    for t0 in times:
        start = int(round(float(t0) * sample_rate))
        dur_ms = float(rng.uniform(11.0, 26.0))
        d_len = max(16, int(round(dur_ms * sample_rate / 1000.0)))
        t_local = np.arange(d_len, dtype=np.float64) / float(sample_rate)
        f0 = float(rng.uniform(1100.0, 3100.0))
        phase = 2.0 * math.pi * f0 * (t_local + 0.35 * (t_local * t_local) / max(dur_ms / 1000.0, 0.005))
        tau = (dur_ms / 1000.0) * 0.28
        attack = np.minimum(1.0, t_local / 0.0012)
        env = attack * np.exp(-t_local / max(tau, 1e-4))
        amp = float(rng.uniform(0.012, 0.042))
        pulse = amp * env * np.sin(phase)

        pan = float(rng.uniform(0.15, 0.85))
        g_l = math.cos(pan * 0.5 * math.pi)
        g_r = math.sin(pan * 0.5 * math.pi)

        end = start + d_len
        if end <= num_samples:
            out[start:end, 0] += pulse * g_l
            out[start:end, 1] += pulse * g_r
        else:
            first = num_samples - start
            out[start:, 0] += pulse[:first] * g_l
            out[start:, 1] += pulse[:first] * g_r
            rem = d_len - first
            out[:rem, 0] += pulse[first:] * g_l
            out[:rem, 1] += pulse[first:] * g_r
    return out


def _synthesize_fireplace(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
    intensity: float,
) -> np.ndarray:
    """Warm low-frequency hearth rumble + gentle Poisson wood crackles."""
    b_l = generate_brown_noise(num_samples, sample_rate, rng, high_cut_hz=230.0)
    b_r = generate_brown_noise(num_samples, sample_rate, rng, high_cut_hz=230.0)
    t = np.linspace(0.0, 2.0 * math.pi, num_samples, endpoint=False)
    flicker_l = 0.85 + 0.15 * np.sin(2.0 * t + 0.4)
    flicker_r = 0.85 + 0.15 * np.sin(3.0 * t + 1.7)
    hearth = np.stack([b_l * flicker_l, b_r * flicker_r], axis=1) * 0.14

    duration_sec = num_samples / float(sample_rate)
    rate_hz = 2.0 + 9.0 * intensity
    n_clicks = min(int(duration_sec * rate_hz * 2) + 4, 800)
    times = np.cumsum(rng.exponential(1.0 / rate_hz, size=n_clicks))
    times = times[times < duration_sec]

    crackles = np.zeros((num_samples, 2), dtype=np.float64)
    for t0 in times:
        start = int(round(float(t0) * sample_rate))
        c_len = max(12, int(round(float(rng.uniform(1.8, 5.5)) * sample_rate / 1000.0)))
        t_loc = np.arange(c_len, dtype=np.float64) / float(sample_rate)
        noise = rng.standard_normal(c_len)
        env = np.exp(-t_loc / max(float(rng.uniform(0.0006, 0.0018)), 1e-4))
        freq = float(rng.uniform(2000.0, 4800.0))
        grain = noise * env * np.cos(2.0 * math.pi * freq * t_loc) * float(rng.uniform(0.025, 0.075))
        pan = float(rng.uniform(0.25, 0.75))
        g_l = math.cos(pan * 0.5 * math.pi)
        g_r = math.sin(pan * 0.5 * math.pi)
        end = start + c_len
        if end <= num_samples:
            crackles[start:end, 0] += grain * g_l
            crackles[start:end, 1] += grain * g_r
        else:
            first = num_samples - start
            crackles[start:, 0] += grain[:first] * g_l
            crackles[start:, 1] += grain[:first] * g_r
            rem = c_len - first
            crackles[:rem, 0] += grain[first:] * g_l
            crackles[:rem, 1] += grain[first:] * g_r

    crackles = _fft_band_shape(crackles, sample_rate, low_cut_hz=1200.0, high_cut_hz=5800.0)
    return hearth + crackles


def _synthesize_wind(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Slow-swelling soft night breeze."""
    w_l = generate_voss_pink_noise(num_samples, rng, num_octaves=10)
    w_r = generate_voss_pink_noise(num_samples, rng, num_octaves=10)
    stereo = np.stack([0.75 * w_l + 0.25 * w_r, 0.25 * w_l + 0.75 * w_r], axis=1)
    stereo = _fft_band_shape(stereo, sample_rate, low_cut_hz=90.0, high_cut_hz=620.0)

    t = np.linspace(0.0, 2.0 * math.pi, num_samples, endpoint=False)
    swell_l = 0.55 + 0.45 * np.sin(t + 0.2)
    swell_r = 0.55 + 0.45 * np.sin(t + 1.3)
    return stereo * np.stack([swell_l, swell_r], axis=1) * 0.11


def _synthesize_fabric_rustle(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Gentle blanket / cloth rustle with organic sparse swells."""
    n_l = rng.standard_normal(num_samples)
    n_r = rng.standard_normal(num_samples)
    stereo = np.stack([n_l, n_r], axis=1)
    stereo = _fft_band_shape(stereo, sample_rate, low_cut_hz=1100.0, high_cut_hz=4600.0)

    env_l = np.full(num_samples, 0.08, dtype=np.float64)
    env_r = np.full(num_samples, 0.08, dtype=np.float64)
    duration_sec = num_samples / float(sample_rate)
    n_swells = max(2, int(round(duration_sec / 2.8)))
    for _ in range(n_swells):
        center = int(rng.integers(0, num_samples))
        width = int(round(float(rng.uniform(0.35, 1.10)) * sample_rate))
        width = min(width, max(64, num_samples // 2))
        half = width // 2
        bell = np.hanning(width) * float(rng.uniform(0.35, 0.85))
        pan = float(rng.uniform(0.2, 0.8))
        for k, val in ((0, math.cos(pan * 0.5 * math.pi)), (1, math.sin(pan * 0.5 * math.pi))):
            target = env_l if k == 0 else env_r
            idx = (np.arange(width) + center - half) % num_samples
            target[idx] += bell * val

    return stereo * np.stack([env_l, env_r], axis=1) * 0.032


_RHYTHMIC_HEARTBEAT_KEYWORDS: tuple[str, ...] = (
    "heartbeat",
    "heart_beat",
    "50bpm",
    "52bpm",
    "心音",
    "心跳",
)


def is_rhythmic_heartbeat_layer(
    *,
    preserve_rhythm: bool = False,
    name: str = "",
    category: str = "",
) -> bool:
    """Detect rhythmic heartbeat layers that must NEVER be prime-chopped or L/R-shifted."""
    if preserve_rhythm:
        return True
    if str(category or "").strip().lower() == "heartbeat":
        return True
    low = str(name or "").strip().lower()
    return any(kw in low for kw in _RHYTHMIC_HEARTBEAT_KEYWORDS)


def repace_heartbeat_audio(
    audio: np.ndarray,
    sample_rate: int,
    *,
    target_bpm: float = 52.0,
    source_bpm: float = 52.0,
    hrv_fraction: float = 0.018,
    seed: int = 303,
) -> np.ndarray:
    """Cycle-align real heartbeat audio to an exact calm sleep BPM without pitch-stretching.

    Extracts organic S1-S2 lub-dub complexes from the source stem and places an
    exact integer number of cycles at ``60 / target_bpm`` with zero-mean
    respiratory sinus arrhythmia (RSA HRV, default ±1.8%) so loop boundaries sit
    cleanly in quiet diastole with zero phase drift.
    """
    _ = seed
    st = ensure_stereo(sanitize_audio(audio)).astype(np.float64)
    sr = max(1, int(sample_rate))
    bpm = max(40.0, min(90.0, float(target_bpm)))
    src_bpm = max(40.0, min(140.0, float(source_bpm)))
    if st.shape[0] < int(sr * 1.2) or abs(bpm - src_bpm) <= 0.5:
        return sanitize_audio(st)

    mono = 0.5 * (st[:, 0] + st[:, 1])
    n = mono.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    xb = np.fft.irfft(
        np.fft.rfft(mono) * ((freqs >= 24.0) & (freqs <= 200.0)),
        n=n,
    )
    sw = max(8, int(round(0.06 * sr)))
    env = np.convolve(np.abs(xb), np.ones(sw, dtype=np.float64) / float(sw), mode="same")
    thr = float(np.percentile(env, 78))
    min_s1_gap = max(int(round(0.55 * sr)), int(round((60.0 / src_bpm) * 0.65 * sr)))
    win_half = max(8, int(round(0.10 * sr)))
    s1_peaks: list[int] = []
    idx = win_half
    while idx < n - win_half:
        if env[idx] > thr and env[idx] == float(np.max(env[idx - win_half : idx + win_half + 1])):
            s1_peaks.append(idx)
            idx += min_s1_gap
        else:
            idx += 1

    # Extract clean S1-S2 complexes (~0.08s pre-S1 to ~0.46s post-S1)
    pre_samps = int(round(0.08 * sr))
    post_samps = int(round(0.46 * sr))
    complexes: list[np.ndarray] = []
    for p in s1_peaks:
        a = max(0, p - pre_samps)
        b = min(n, p + post_samps)
        if b - a < int(round(0.28 * sr)):
            continue
        seg = st[a:b].copy()
        seg -= np.mean(seg, axis=0, keepdims=True)
        fi = min(int(round(0.03 * sr)), seg.shape[0] // 4)
        fo = min(int(round(0.09 * sr)), seg.shape[0] // 3)
        if fi > 2:
            seg[:fi] *= (0.5 * (1.0 - np.cos(math.pi * np.arange(fi) / float(fi))))[:, np.newaxis]
        if fo > 2:
            seg[-fo:] *= (0.5 * (1.0 + np.cos(math.pi * np.arange(fo) / float(fo))))[:, np.newaxis]
        complexes.append(seg)

    if len(complexes) < 2:
        # Fallback: slice on nominal source_bpm grid
        step_src = max(int(round(0.5 * sr)), int(round((60.0 / src_bpm) * sr)))
        seg_len = min(step_src, int(round(0.54 * sr)))
        for start in range(0, n - seg_len + 1, step_src):
            seg = st[start : start + seg_len].copy()
            fi = min(int(round(0.03 * sr)), seg.shape[0] // 4)
            fo = min(int(round(0.09 * sr)), seg.shape[0] // 3)
            if fi > 2:
                seg[:fi] *= (0.5 * (1.0 - np.cos(math.pi * np.arange(fi) / float(fi))))[:, np.newaxis]
            if fo > 2:
                seg[-fo:] *= (0.5 * (1.0 + np.cos(math.pi * np.arange(fo) / float(fo))))[:, np.newaxis]
            complexes.append(seg)

    if not complexes:
        return sanitize_audio(st)

    n_beats = max(8, min(32, int(round(24.0 * bpm / 52.0))))
    total_samples = max(1, int(round(n_beats * (60.0 / bpm) * sr)))
    mean_period = total_samples / float(n_beats)
    breath_cycles = max(1, int(round(n_beats / 6.0)))
    k = np.arange(n_beats, dtype=np.float64)
    hrv = max(0.0, min(0.04, float(hrv_fraction))) * np.sin(
        2.0 * math.pi * float(breath_cycles) * k / float(n_beats)
    )
    hrv -= float(np.mean(hrv))
    ibis = mean_period * (1.0 + hrv)

    diastole_lead = min(int(round(0.18 * sr)), max(1, int(mean_period * 0.25)))
    out = np.zeros((total_samples, 2), dtype=np.float64)
    pos_f = float(diastole_lead)
    for beat_i in range(n_beats):
        seg = complexes[beat_i % len(complexes)]
        start = int(round(pos_f)) - pre_samps
        seg_len = seg.shape[0]
        idx_arr = (np.arange(seg_len) + start) % total_samples
        out[idx_arr] += seg
        pos_f += float(ibis[beat_i])

    return sanitize_audio(out)


def _synthesize_heartbeat(
    num_samples: int,
    sample_rate: int,
    bpm: float,
    *,
    hrv_fraction: float = 0.018,
) -> np.ndarray:
    """Warm, comforting low-passed lub-dub heartbeat (40-90 BPM) with natural ±1.8% RSA HRV."""
    out = np.zeros((num_samples, 2), dtype=np.float64)
    clamped_bpm = max(40.0, min(90.0, float(bpm)))
    beat_period_sec = 60.0 / clamped_bpm
    period_samples = max(1, int(round(beat_period_sec * sample_rate)))
    s2_offset_sec = min(0.34, max(0.24, 0.28 * beat_period_sec))
    s2_offset = int(round(s2_offset_sec * sample_rate))

    pulse_len = min(period_samples, int(round(0.20 * sample_rate)))
    t = np.arange(pulse_len, dtype=np.float64) / float(sample_rate)
    attack = np.minimum(1.0, t / 0.008)

    s1 = (
        attack
        * np.exp(-t / 0.044)
        * (0.72 * np.sin(2.0 * math.pi * 52.0 * t) + 0.28 * np.sin(2.0 * math.pi * 86.0 * t))
    )
    s2 = (
        0.72
        * attack
        * np.exp(-t / 0.032)
        * (0.65 * np.sin(2.0 * math.pi * 68.0 * t) + 0.35 * np.sin(2.0 * math.pi * 108.0 * t))
    )

    n_beats = max(1, int(math.ceil(num_samples / max(1.0, beat_period_sec * sample_rate))))
    breath_cycles = max(1, int(round(n_beats / 6.0)))
    k = np.arange(n_beats, dtype=np.float64)
    hrv_amp = max(0.0, min(0.04, float(hrv_fraction)))
    hrv_mod = hrv_amp * np.sin(2.0 * math.pi * float(breath_cycles) * k / float(max(2, n_beats)))
    hrv_mod -= float(np.mean(hrv_mod))
    ibis = beat_period_sec * float(sample_rate) * (1.0 + hrv_mod)

    pos_f = min(float(int(round(0.10 * sample_rate))), float(period_samples) * 0.15)
    for beat_i in range(n_beats):
        pos = int(round(pos_f))
        if pos >= num_samples:
            break
        # Mild organic beat-to-beat breath amplitude swell (±4%)
        amp_swell = 1.0 + 0.04 * math.cos(
            2.0 * math.pi * float(breath_cycles) * float(beat_i) / float(max(2, n_beats))
        )
        for offset, wave_sig, g_l, g_r in (
            (0, s1, 0.56, 0.48),
            (s2_offset, s2, 0.52, 0.46),
        ):
            start = pos + offset
            if start >= num_samples:
                continue
            end = min(num_samples, start + pulse_len)
            seg = wave_sig[: end - start] * amp_swell
            out[start:end, 0] += seg * g_l
            out[start:end, 1] += seg * g_r
        pos_f += float(ibis[beat_i])

    out = _fft_band_shape(out, sample_rate, low_cut_hz=24.0, high_cut_hz=155.0)
    return out * 0.22


def _synthesize_room_tone(
    num_samples: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Subtle organic air tone (~ -48 dBFS) preventing sterile digital silence."""
    p_l = generate_voss_pink_noise(num_samples, rng, num_octaves=10)
    p_r = generate_voss_pink_noise(num_samples, rng, num_octaves=10)
    stereo = np.stack([0.85 * p_l + 0.15 * p_r, 0.15 * p_l + 0.85 * p_r], axis=1)
    stereo = _fft_band_shape(stereo, sample_rate, low_cut_hz=80.0, high_cut_hz=2200.0)
    return stereo * 0.008


def generate_soundscape(
    duration_sec: float,
    sample_rate: int,
    config: SoundscapeConfig | None = None,
    *,
    num_samples: int | None = None,
    max_tile_sec: float = 20.0,
) -> np.ndarray:
    """Generate a seamless stereo ambient soundscape bed of exact target length.

    Uses periodic seamless tiling when duration_sec exceeds max_tile_sec so
    even 60-minute renders stay fast and memory-friendly.
    """
    cfg = config or SoundscapeConfig()
    total_samples = (
        int(num_samples)
        if num_samples is not None
        else max(0, int(round(float(duration_sec) * sample_rate)))
    )
    if total_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    if cfg.ambient_mix_percent <= 1e-4:
        return np.zeros((total_samples, 2), dtype=np.float32)

    tile_sec = min(total_samples / float(sample_rate), max(4.0, float(max_tile_sec)))
    if cfg.heartbeat > 1e-4:
        beat_period = 60.0 / cfg.heartbeat_bpm
        n_beats = max(2, int(round(tile_sec / beat_period)))
        tile_samples = min(total_samples, max(1, int(round(n_beats * beat_period * sample_rate))))
    else:
        tile_samples = min(total_samples, max(1, int(round(tile_sec * sample_rate))))

    needs_tiling = tile_samples < total_samples
    xfade = min(int(round(0.25 * sample_rate)), tile_samples // 6) if needs_tiling else 0
    synth_samples = tile_samples + xfade if (needs_tiling and xfade > 2) else tile_samples

    rng = np.random.default_rng(cfg.seed)
    tile = np.zeros((synth_samples, 2), dtype=np.float64)

    if cfg.rain > 1e-4:
        tile += cfg.rain * _synthesize_rain_bed(synth_samples, sample_rate, rng)
    if cfg.raindrops > 1e-4:
        tile += cfg.raindrops * _synthesize_poisson_raindrops(
            synth_samples, sample_rate, rng, intensity=cfg.raindrops
        )
    if cfg.fireplace > 1e-4:
        tile += cfg.fireplace * _synthesize_fireplace(
            synth_samples, sample_rate, rng, intensity=cfg.fireplace
        )
    if cfg.wind > 1e-4:
        tile += cfg.wind * _synthesize_wind(synth_samples, sample_rate, rng)
    if cfg.fabric > 1e-4:
        tile += cfg.fabric * _synthesize_fabric_rustle(synth_samples, sample_rate, rng)
    if cfg.heartbeat > 1e-4:
        tile += cfg.heartbeat * _synthesize_heartbeat(
            synth_samples, sample_rate, bpm=cfg.heartbeat_bpm
        )
    if cfg.room_tone > 1e-4:
        tile += cfg.room_tone * _synthesize_room_tone(synth_samples, sample_rate, rng)

    if not needs_tiling:
        out = tile[:total_samples]
    elif xfade > 2:
        step = tile_samples
        theta = np.linspace(0.0, 0.5 * math.pi, xfade, dtype=np.float64)[:, np.newaxis]
        seam_tile = tile[:step].copy()
        seam_tile[:xfade] = (
            seam_tile[:xfade] * np.sin(theta) + tile[step : step + xfade] * np.cos(theta)
        )
        reps = int(math.ceil(total_samples / step))
        out = np.tile(seam_tile, (reps, 1))[:total_samples]
    else:
        reps = int(math.ceil(total_samples / tile_samples))
        out = np.tile(tile[:tile_samples], (reps, 1))[:total_samples]

    return apply_stereo_peak_limiter(out.astype(np.float32), sample_rate=sample_rate)


# Backward-compatible V1 alias
generate_soundscape_stereo = generate_soundscape


def _window_acoustic_signature(segment: np.ndarray, sample_rate: int) -> tuple[float, np.ndarray]:
    """Compute log-RMS energy and 4-band normalized spectral fingerprint for boundary matching."""
    mono = 0.5 * (segment[:, 0] + segment[:, 1])
    rms = math.sqrt(float(np.mean(mono * mono)) + 1e-12)
    log_rms = math.log(rms + 1e-9)

    n_fft = min(4096, max(128, 1 << int(math.floor(math.log2(max(128, mono.shape[0]))))))
    if mono.shape[0] > n_fft:
        # Take centered representative chunk
        off = (mono.shape[0] - n_fft) // 2
        chunk = mono[off : off + n_fft]
    else:
        chunk = mono
    win = np.hanning(chunk.shape[0])
    psd = np.abs(np.fft.rfft(chunk * win, n=n_fft)) ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))

    edges = (20.0, 250.0, 1000.0, 4000.0, float(sample_rate) * 0.48)
    bands = np.zeros(4, dtype=np.float64)
    for b in range(4):
        m = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if np.any(m):
            bands[b] = float(np.mean(psd[m]))
    total = float(np.sum(bands)) + 1e-15
    return log_rms, bands / total


def build_seamless_loop(
    clip: np.ndarray,
    sample_rate: int,
    target_samples: int | None = None,
    *,
    duration_sec: float | None = None,
    crossfade_sec: float = 3.0,
    trim_edge_sec: float = 0.20,
    search_window_sec: float = 1.5,
    apply_limiter: bool = False,
) -> np.ndarray:
    """Turn any real CC0 or AI-generated clip into a click-free, seam-free stereo loop.

    Algorithm:
    1. Interior trim removing fade-in/fade-out/codec edge transients.
    2. RMS + 4-band spectral boundary-match loop-point finder locating the
       closest-matched head/tail overlap pair within `search_window_sec`.
    3. Equal-power quarter-sine (`qsin`: `sin(theta)` / `cos(theta)`,
       `sin^2 + cos^2 == 1`) overlap-add crossfade (default 3.0 s) preserving
       exact consecutive sample continuity across the seam and flat energy
       (`~0.0 dB` dip on stationary ambience).
    4. Exact tiling to `target_samples` (or `duration_sec * sample_rate`).
    """
    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"Invalid sample_rate: {sample_rate}")

    if target_samples is None:
        if duration_sec is None:
            raise ValueError("Either target_samples or duration_sec must be specified")
        total_samples = max(0, int(round(float(duration_sec) * sr)))
    else:
        total_samples = max(0, int(target_samples))

    if total_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    stereo = ensure_stereo(clip).astype(np.float64)
    n_in = stereo.shape[0]
    if n_in == 0:
        return np.zeros((total_samples, 2), dtype=np.float32)

    # 1. Gentle interior edge trim (never trims more than 10% from each side)
    trim_samp = 0
    if trim_edge_sec > 0.0 and n_in > sr:
        trim_samp = min(int(round(float(trim_edge_sec) * sr)), n_in // 10)
    trimmed = stereo[trim_samp : n_in - trim_samp] if trim_samp > 0 else stereo
    n_trim = trimmed.shape[0]

    # If the trimmed source already covers target_samples cleanly, return direct slice
    if n_trim >= total_samples:
        out = sanitize_audio(trimmed[:total_samples])
        return apply_stereo_peak_limiter(out, sample_rate=sr) if apply_limiter else out

    # 2. Compute safe equal-power crossfade length (target 2.5-4.0s when clip permits)
    req_xfade = max(8, int(round(max(0.05, float(crossfade_sec)) * sr)))
    xfade = min(req_xfade, max(4, n_trim // 3))
    if n_trim < 16 or xfade < 4:
        reps = int(math.ceil(total_samples / max(1, n_trim)))
        out = sanitize_audio(np.tile(trimmed, (reps, 1))[:total_samples])
        return apply_stereo_peak_limiter(out, sample_rate=sr) if apply_limiter else out

    # 3. RMS + 4-band spectral boundary-match loop-point search
    min_span = max(2 * xfade + 16, int(round(n_trim * 0.65)))
    slack = max(0, n_trim - min_span)
    max_shift = min(int(round(max(0.0, float(search_window_sec)) * sr)), slack // 2)

    best_start = 0
    best_end = n_trim
    if max_shift >= 32:
        n_cand = 7
        head_offsets = np.linspace(0, max_shift, n_cand, dtype=np.int64)
        tail_ends = np.linspace(n_trim - max_shift, n_trim, n_cand, dtype=np.int64)

        head_sigs = [
            _window_acoustic_signature(trimmed[int(s) : int(s) + xfade], sr)
            for s in head_offsets
        ]
        tail_sigs = [
            _window_acoustic_signature(trimmed[int(e) - xfade : int(e)], sr)
            for e in tail_ends
        ]

        best_cost = float("inf")
        for s_off, (h_rms, h_spec) in zip(head_offsets, head_sigs):
            for e_end, (t_rms, t_spec) in zip(tail_ends, tail_sigs):
                span = int(e_end) - int(s_off)
                if span < min_span:
                    continue
                rms_diff = abs(h_rms - t_rms)
                spec_diff = float(np.sum(np.abs(h_spec - t_spec)))
                # Mild preference for preserving longer usable loop spans
                len_penalty = 0.08 * (1.0 - span / float(n_trim))
                cost = 1.6 * rms_diff + 1.0 * spec_diff + len_penalty
                if cost < best_cost:
                    best_cost = cost
                    best_start = int(s_off)
                    best_end = int(e_end)

    core = trimmed[best_start:best_end]
    m_len = core.shape[0]
    step = m_len - xfade
    if step <= xfade:
        step = max(1, m_len // 2)
        xfade = m_len - step

    # 4. Equal-power quarter-sine (qsin) overlap-add periodic tile
    # Guarantee exact sample continuity: core[step - 1] -> tile[0] = core[step]
    theta = np.linspace(0.0, 0.5 * math.pi, xfade, endpoint=False, dtype=np.float64)[:, np.newaxis]
    fade_in = np.sin(theta)
    fade_out = np.cos(theta)

    loop_tile = core[:step].copy()
    loop_tile[:xfade] = core[:xfade] * fade_in + core[step : step + xfade] * fade_out

    reps = int(math.ceil(total_samples / float(step)))
    out_arr = np.tile(loop_tile, (reps, 1))[:total_samples]
    result = sanitize_audio(out_arr)
    if apply_limiter:
        return apply_stereo_peak_limiter(result, sample_rate=sr)
    return result


def select_coprime_loop_lengths(
    available_durations_sec: Sequence[float],
    *,
    crossfade_sec: float = 3.0,
    preferred_primes: Sequence[int] = _POLYMETRIC_PRIME_SECONDS,
) -> list[float]:
    """Select distinct mutually-coprime / prime-adjacent loop periods for multi-layer beds.

    Ensures layered clips (e.g. 37s rain + 29s fireplace + 19s wind) stay
    non-repeating for hours (`37 * 29 * 19 = 20,387 s > 5.6 hours`!).
    """
    used_ints: set[int] = set()
    chosen: list[float] = []

    for avail in available_durations_sec:
        avail_f = max(0.25, float(avail))
        # Need headroom for crossfade so loop period <= avail - eff_xfade
        eff_xfade = min(float(crossfade_sec), avail_f * 0.25)
        max_period = max(0.2, avail_f - eff_xfade)

        picked: float | None = None
        for p in preferred_primes:
            if p in used_ints:
                continue
            if float(p) <= max_period + 1e-6:
                if all(math.gcd(p, u) == 1 for u in used_ints):
                    used_ints.add(p)
                    picked = float(p)
                    break

        if picked is None:
            # Fallback for very short or numerous clips: distinct mutually-coprime integer or irrational-ratio length
            cand_int = max(2, int(math.floor(max_period)))
            while cand_int >= 2:
                if cand_int not in used_ints and all(math.gcd(cand_int, u) == 1 for u in used_ints):
                    used_ints.add(cand_int)
                    picked = float(cand_int)
                    break
                cand_int -= 1
            if picked is None:
                # Distinct fractional golden-ratio scaled period guaranteed <= max_period
                idx_slot = len(chosen)
                frac_scale = 1.0 - 0.07 * ((idx_slot % 5) + 1) * (0.61803398875 if idx_slot % 2 else 1.0)
                picked = max(0.2, max_period * max(0.45, frac_scale))

        chosen.append(picked)
    return chosen


def _coerce_polymetric_layer(item: PolymetricLayer | dict[str, Any]) -> PolymetricLayer:
    if isinstance(item, PolymetricLayer):
        return item
    if isinstance(item, dict):
        return PolymetricLayer(
            audio=item["audio"],
            sample_rate=int(item["sample_rate"]),
            gain_db=float(item.get("gain_db", 0.0)),
            name=str(item.get("name", "")),
            spatial_mode=str(item.get("spatial_mode", "stereo_bed")),
            pan_deg=float(item.get("pan_deg", 0.0)),
            distance_m=float(item.get("distance_m", 0.85)),
            elevation_deg=float(item.get("elevation_deg", 0.0)),
            mirror_ears=bool(item.get("mirror_ears", False)),
            crossfade_sec=float(item.get("crossfade_sec", 3.0)),
            target_period_sec=(
                float(item["target_period_sec"])
                if item.get("target_period_sec") is not None
                else None
            ),
            preserve_rhythm=bool(item.get("preserve_rhythm", False)),
            category=str(item.get("category", "")),
        )
    raise TypeError(f"Expected PolymetricLayer or dict, got {type(item).__name__}")


def mix_polymetric_layers(
    layers: Sequence[PolymetricLayer | dict[str, Any]],
    duration_sec: float,
    sample_rate: int,
    *,
    num_samples: int | None = None,
    fallback_config: SoundscapeConfig | None = None,
    fallback_gain_db: float = -6.0,
    spatializer: BinauralSpatializer | None = None,
    crossfade_sec: float = 3.0,
    room_preset: str = "off",
    room_wet: float | None = None,
    apply_limiter: bool = True,
    out_metadata: dict[str, Any] | None = None,
) -> np.ndarray:
    """Mix multiple external/AI/CC0 audio layers using polymetric prime loop lengths.

    Trims each external layer to a mutually coprime / prime-adjacent loop period
    (e.g., 37s, 29s, 19s) and loops it seamlessly with equal-power quarter-sine
    overlap-add so combined ambience stays non-repeating for 5+ hours, optionally
    blending in a procedural fallback bed and shared room early reflections.
    """
    sr = int(sample_rate)
    total_samples = (
        int(num_samples)
        if num_samples is not None
        else max(0, int(round(float(duration_sec) * sr)))
    )
    if total_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    parsed_layers = [_coerce_polymetric_layer(item) for item in layers]
    acc = np.zeros((total_samples, 2), dtype=np.float64)

    # Resample/spatialize each layer and measure available durations
    prepared: list[tuple[PolymetricLayer, np.ndarray, float]] = []
    sp = spatializer
    for layer in parsed_layers:
        arr = sanitize_audio(layer.audio)
        if arr.size == 0:
            continue
        if layer.spatial_mode != "stereo_bed" or layer.mirror_ears:
            if sp is None:
                cfg_sr = sr if sr in (44100, 48000) else 48000
                sp = BinauralSpatializer(BinauralConfig(sample_rate=cfg_sr))
            processed = sp.process_spatial_track(
                arr,
                sample_rate=layer.sample_rate,
                spatial_mode=layer.spatial_mode,
                pan_start_deg=layer.pan_deg,
                pan_end_deg=layer.pan_deg,
                distance_start_m=layer.distance_m,
                distance_end_m=layer.distance_m,
                elevation_start_deg=layer.elevation_deg,
                elevation_end_deg=layer.elevation_deg,
                mirror_ears=layer.mirror_ears,
                apply_limiter=False,
            )
            if processed.shape[0] > 0 and sp.config.sample_rate != sr:
                processed = resample_audio(processed, sp.config.sample_rate, sr)
        else:
            processed = ensure_stereo(arr)
            if layer.sample_rate != sr:
                processed = resample_audio(processed, layer.sample_rate, sr)

        avail_sec = processed.shape[0] / float(sr)
        prepared.append((layer, processed, avail_sec))

    rhythmic_flags = [
        is_rhythmic_heartbeat_layer(
            preserve_rhythm=layer.preserve_rhythm,
            name=layer.name,
            category=layer.category,
        )
        for layer, _, _ in prepared
    ]

    # Select coprime prime loop periods ONLY for non-rhythmic stochastic ambience beds
    non_rhythmic_avails = [
        avail for (_, _, avail), is_rhy in zip(prepared, rhythmic_flags) if not is_rhy
    ]
    non_rhythmic_periods = select_coprime_loop_lengths(
        non_rhythmic_avails,
        crossfade_sec=crossfade_sec,
    )
    auto_periods: list[float] = []
    nr_cursor = 0
    for (_, _, avail), is_rhy in zip(prepared, rhythmic_flags):
        if is_rhy:
            auto_periods.append(avail)
        else:
            auto_periods.append(non_rhythmic_periods[nr_cursor])
            nr_cursor += 1

    chosen_periods: list[float] = []
    for layer_idx, ((layer, stem, avail_sec), auto_p, is_rhy) in enumerate(
        zip(prepared, auto_periods, rhythmic_flags)
    ):
        if is_rhy:
            # Rhythmic heartbeat preservation:
            # 1) NEVER apply 2.3 s dual-mono L/R ping-pong decorrelation
            # 2) NEVER prime-chop mid-cycle; tile on full integer-cycle length
            #    with <= 0.12 s diastolic crossfade (or exact tile when boundaries are quiet diastole)
            if stem.shape[0] >= total_samples:
                looped = stem[:total_samples].astype(np.float64)
                chosen_periods.append(total_samples / float(sr))
            else:
                rhy_stem = stem
                if layer.target_period_sec is not None and float(layer.target_period_sec) < avail_sec - 0.05:
                    cut_samps = max(16, min(stem.shape[0], int(round(float(layer.target_period_sec) * sr))))
                    rhy_stem = stem[:cut_samps]
                edge_check = min(int(round(0.04 * sr)), rhy_stem.shape[0] // 8)
                quiet_diastole_edges = (
                    edge_check > 0
                    and float(np.max(np.abs(rhy_stem[:edge_check]))) < 2e-3
                    and float(np.max(np.abs(rhy_stem[-edge_check:]))) < 2e-3
                )
                if quiet_diastole_edges:
                    reps = int(math.ceil(total_samples / float(max(1, rhy_stem.shape[0]))))
                    looped = np.tile(rhy_stem.astype(np.float64), (reps, 1))[:total_samples]
                    chosen_periods.append(rhy_stem.shape[0] / float(sr))
                else:
                    rhy_xf = min(0.12, float(layer.crossfade_sec), max(0.02, avail_sec * 0.08))
                    looped = build_seamless_loop(
                        rhy_stem,
                        sample_rate=sr,
                        target_samples=total_samples,
                        crossfade_sec=rhy_xf,
                        trim_edge_sec=0.0,
                        search_window_sec=0.0,
                        apply_limiter=False,
                    ).astype(np.float64)
                    chosen_periods.append(max(0.1, rhy_stem.shape[0] / float(sr) - rhy_xf))
            gain_lin = float(10.0 ** (float(layer.gain_db) / 20.0))
            acc += looped * gain_lin
            continue

        layer_xf = min(float(layer.crossfade_sec), max(0.05, avail_sec * 0.25))
        period_sec = float(layer.target_period_sec) if layer.target_period_sec is not None else auto_p
        # Detect dual-mono stereo_bed stems ONLY (NEVER touch passthrough_binaural or hrtf_mono!)
        shift_sec = _DECORRELATE_SHIFTS_SEC[layer_idx % len(_DECORRELATE_SHIFTS_SEC)]
        needs_decorr = False
        if layer.spatial_mode == "stereo_bed":
            r_lr, sm_db = measure_stereo_correlation_and_sm(stem)
            needs_decorr = (sm_db < -18.0) or (r_lr > 0.92)

        # Trim stem to period_sec + layer_xf (+ modest search margin) when longer than desired prime period
        desired_src_sec = period_sec + layer_xf
        if stem.shape[0] > total_samples:
            looped = stem[:total_samples].astype(np.float64)
            chosen_periods.append(total_samples / float(sr))
            if needs_decorr:
                shift_samps = int(round(shift_sec * sr))
                if stem.shape[0] >= total_samples + shift_samps:
                    left_ch = stem[:total_samples, 0].astype(np.float64)
                    right_ch = stem[shift_samps : shift_samps + total_samples, 1].astype(np.float64)
                    looped = _blend_decorrelated_pair(left_ch, right_ch)
                else:
                    looped = decorrelate_dual_mono_bed(
                        looped.astype(np.float32), sr, shift_sec=shift_sec
                    ).astype(np.float64)
        else:
            if desired_src_sec < avail_sec - 0.05:
                cut_samples = max(
                    16,
                    min(stem.shape[0], int(round(desired_src_sec * sr))),
                )
                trimmed_stem = stem[:cut_samples]
            else:
                trimmed_stem = stem
                period_sec = max(0.1, avail_sec - layer_xf)
            shift_samps = int(round(shift_sec * sr)) if needs_decorr else 0
            looped_ext = build_seamless_loop(
                trimmed_stem,
                sample_rate=sr,
                target_samples=total_samples + shift_samps,
                crossfade_sec=layer_xf,
                trim_edge_sec=0.0,
                search_window_sec=min(0.35, max(0.0, (trimmed_stem.shape[0] / float(sr) - period_sec - layer_xf))),
                apply_limiter=False,
            ).astype(np.float64)
            if needs_decorr and shift_samps > 0:
                left_ch = looped_ext[:total_samples, 0]
                right_ch = looped_ext[shift_samps : shift_samps + total_samples, 1]
                looped = _blend_decorrelated_pair(left_ch, right_ch)
            else:
                looped = looped_ext[:total_samples]
            chosen_periods.append(period_sec)

        gain_lin = float(10.0 ** (float(layer.gain_db) / 20.0))
        acc += looped * gain_lin

    # Optional procedural fallback bed blended smoothly underneath
    if fallback_config is not None:
        proc_bed = generate_soundscape(
            duration_sec=total_samples / float(sr),
            sample_rate=sr,
            config=fallback_config,
            num_samples=total_samples,
        ).astype(np.float64)
        fb_gain = float(10.0 ** (float(fallback_gain_db) / 20.0))
        acc += proc_bed * fb_gain

    if out_metadata is not None:
        int_periods = [max(1, int(round(p))) for p in chosen_periods]
        lcm_sec = 0
        if int_periods:
            lcm_sec = int_periods[0]
            for val in int_periods[1:]:
                lcm_sec = math.lcm(lcm_sec, val)
        out_metadata["layer_periods_sec"] = chosen_periods
        out_metadata["combined_repeat_lcm_sec"] = float(lcm_sec)

    out_f32 = sanitize_audio(acc)
    if room_preset and str(room_preset).strip().lower() != "off":
        out_f32 = apply_room_early_reflections(
            out_f32,
            sample_rate=sr,
            room_preset=room_preset,
            wet=room_wet,
            role="ambient",
        )

    if apply_limiter:
        return apply_stereo_peak_limiter(out_f32, sample_rate=sr)
    return out_f32


def _coerce_foley_event(item: FoleyEvent | dict[str, Any]) -> FoleyEvent:
    if isinstance(item, FoleyEvent):
        return item
    if isinstance(item, dict):
        return FoleyEvent(
            audio=item["audio"],
            sample_rate=int(item["sample_rate"]),
            anchor_segment_index=(
                int(item["anchor_segment_index"])
                if item.get("anchor_segment_index") is not None
                else None
            ),
            anchor_phase=str(item.get("anchor_phase", "during")),
            offset_sec=float(item.get("offset_sec", 0.0)),
            span_end_segment_index=(
                int(item["span_end_segment_index"])
                if item.get("span_end_segment_index") is not None
                else None
            ),
            repeat_pattern=str(item.get("repeat_pattern", "once")),
            repeat_interval_sec=float(item.get("repeat_interval_sec", 2.0)),
            repeat_count=(
                int(item["repeat_count"]) if item.get("repeat_count") is not None else None
            ),
            organic_jitter=float(item.get("organic_jitter", 0.25)),
            spatial_mode=str(item.get("spatial_mode", "hrtf_mono")),
            pan_start_deg=float(item.get("pan_start_deg", 0.0)),
            pan_end_deg=(
                float(item["pan_end_deg"]) if item.get("pan_end_deg") is not None else None
            ),
            distance_start_m=float(item.get("distance_start_m", 0.25)),
            distance_end_m=(
                float(item["distance_end_m"]) if item.get("distance_end_m") is not None else None
            ),
            elevation_start_deg=float(item.get("elevation_start_deg", 0.0)),
            elevation_end_deg=(
                float(item["elevation_end_deg"])
                if item.get("elevation_end_deg") is not None
                else None
            ),
            mirror_ears=bool(item.get("mirror_ears", False)),
            gain_db=float(item.get("gain_db", 0.0)),
            fade_in_ms=float(item.get("fade_in_ms", 20.0)),
            fade_out_ms=float(item.get("fade_out_ms", 35.0)),
            seed=int(item.get("seed", 1337)),
            name=str(item.get("name", "")),
        )
    raise TypeError(f"Expected FoleyEvent or dict, got {type(item).__name__}")


def _resolve_event_anchor_window(
    ev: FoleyEvent,
    clip_dur_sec: float,
    total_dur_sec: float,
    timings_by_idx: dict[int, SegmentTiming],
    ordered_timings: list[SegmentTiming],
) -> tuple[float, float]:
    """Resolve `(start_sec, span_end_sec)` on the master timeline for one foley event."""
    phase = str(ev.anchor_phase or "during").strip().lower()
    if phase not in ANCHOR_PHASES:
        raise ValueError(
            f"Unknown anchor_phase {ev.anchor_phase!r}; expected one of {ANCHOR_PHASES}"
        )

    if ev.anchor_segment_index is None or phase == "absolute":
        start_sec = max(0.0, float(ev.offset_sec))
        return start_sec, total_dur_sec

    seg = timings_by_idx.get(int(ev.anchor_segment_index))
    if seg is None:
        # Fallback cleanly if segment index is out of range
        start_sec = max(0.0, float(ev.offset_sec))
        return start_sec, total_dur_sec

    # Locate next segment timing if any
    next_seg: SegmentTiming | None = None
    for i, item in enumerate(ordered_timings):
        if item.index == seg.index and i + 1 < len(ordered_timings):
            next_seg = ordered_timings[i + 1]
            break

    if phase == "before":
        start_sec = max(0.0, seg.start_sec - clip_dur_sec + float(ev.offset_sec))
        span_end = max(start_sec + clip_dur_sec, seg.start_sec)
    elif phase == "during":
        start_sec = max(0.0, seg.start_sec + float(ev.offset_sec))
        span_end = max(start_sec + clip_dur_sec, seg.end_sec)
    elif phase == "after_pause":
        start_sec = max(0.0, seg.end_sec + float(ev.offset_sec))
        pause_end = next_seg.start_sec if next_seg is not None else total_dur_sec
        span_end = max(start_sec + clip_dur_sec, pause_end)
    else:  # "span_segments"
        start_sec = max(0.0, seg.start_sec + float(ev.offset_sec))
        if ev.span_end_segment_index is not None and ev.span_end_segment_index in timings_by_idx:
            span_end = timings_by_idx[ev.span_end_segment_index].end_sec
        elif next_seg is not None:
            span_end = next_seg.end_sec
        else:
            span_end = total_dur_sec
        span_end = max(start_sec + clip_dur_sec, min(total_dur_sec, span_end))

    return min(start_sec, total_dur_sec), min(span_end, total_dur_sec)


def render_foley_events_track(
    events: Sequence[FoleyEvent | dict[str, Any]],
    total_samples: int,
    sample_rate: int,
    *,
    segment_timings: Sequence[SegmentTiming] | None = None,
    spatializer: BinauralSpatializer | None = None,
    binaural_config: BinauralConfig | None = None,
    room_preset: str = "off",
    room_wet: float | None = None,
    apply_limiter: bool = True,
) -> np.ndarray:
    """Render arbitrary timed or segment-anchored 3D foley triggers onto a stereo timeline.

    Supports:
    - Segment anchors (`"before" | "during" | "after_pause" | "span_segments"`)
      and absolute timestamps (`anchor_segment_index=None`)
    - Repeat patterns (`"once" | "rhythmic" | "organic_interval"`)
    - Full spatial modes (`"hrtf_mono"`, `"passthrough_binaural"`, `"stereo_bed"`),
      continuous pan/distance/elevation sweeps, `mirror_ears`, smooth fades, and
      zero clipping
    """
    sr = int(sample_rate)
    n_total = max(0, int(total_samples))
    if n_total == 0:
        return np.zeros((0, 2), dtype=np.float32)

    timeline = np.zeros((n_total, 2), dtype=np.float64)
    if not events:
        return np.zeros((n_total, 2), dtype=np.float32)

    ordered_timings = sorted(list(segment_timings or ()), key=lambda t: t.start_sample)
    timings_by_idx = {t.index: t for t in ordered_timings}
    total_dur_sec = n_total / float(sr)

    sp = spatializer
    if sp is None:
        cfg = binaural_config or BinauralConfig(
            sample_rate=sr if sr in (44100, 48000) else 48000
        )
        sp = BinauralSpatializer(cfg)

    for ev_idx, raw_ev in enumerate(events):
        ev = _coerce_foley_event(raw_ev)
        pattern = str(ev.repeat_pattern or "once").strip().lower()
        if pattern not in REPEAT_PATTERNS:
            raise ValueError(
                f"Unknown repeat_pattern {ev.repeat_pattern!r}; expected one of {REPEAT_PATTERNS}"
            )

        rendered = sp.process_spatial_track(
            ev.audio,
            sample_rate=ev.sample_rate,
            spatial_mode=ev.spatial_mode,
            pan_start_deg=ev.pan_start_deg,
            pan_end_deg=ev.pan_end_deg,
            distance_start_m=ev.distance_start_m,
            distance_end_m=ev.distance_end_m,
            elevation_start_deg=ev.elevation_start_deg,
            elevation_end_deg=ev.elevation_end_deg,
            mirror_ears=ev.mirror_ears,
            gain_db=ev.gain_db,
            fade_in_ms=ev.fade_in_ms,
            fade_out_ms=ev.fade_out_ms,
            apply_limiter=False,
        )
        if rendered.shape[0] == 0:
            continue
        if sp.config.sample_rate != sr:
            rendered = resample_audio(rendered, sp.config.sample_rate, sr)

        clip_len = rendered.shape[0]
        clip_dur_sec = clip_len / float(sr)
        start_sec, span_end_sec = _resolve_event_anchor_window(
            ev, clip_dur_sec, total_dur_sec, timings_by_idx, ordered_timings
        )

        # Build list of occurrence start times
        starts_sec: list[float] = []
        if pattern == "once":
            starts_sec.append(start_sec)
        else:
            base_interval = max(0.05, float(ev.repeat_interval_sec))
            max_count = int(ev.repeat_count) if ev.repeat_count is not None else 512
            rng = np.random.default_rng(int(ev.seed) + ev_idx * 97)
            jitter = max(0.0, min(0.65, float(ev.organic_jitter)))
            cur_t = start_sec
            while cur_t < span_end_sec - 1e-4 and len(starts_sec) < max_count:
                starts_sec.append(cur_t)
                if pattern == "rhythmic":
                    step_t = base_interval
                else:
                    step_t = base_interval * float(1.0 + rng.uniform(-jitter, jitter))
                    step_t = max(0.05, step_t)
                cur_t += step_t

        chunk_f64 = rendered.astype(np.float64)
        for t0 in starts_sec:
            s_idx = int(round(t0 * sr))
            if s_idx >= n_total:
                continue
            avail = n_total - s_idx
            take = min(clip_len, avail)
            if take <= 0:
                continue
            seg_piece = chunk_f64[:take].copy()
            # Graceful tail fade if clipped by master timeline end
            if take < clip_len and take > 8:
                fo = min(take // 2, max(8, int(round(0.025 * sr))))
                ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo)))
                seg_piece[-fo:] *= ramp[:, np.newaxis]
            timeline[s_idx : s_idx + take] += seg_piece

    out_f32 = sanitize_audio(timeline)
    if room_preset and str(room_preset).strip().lower() != "off":
        out_f32 = apply_room_early_reflections(
            out_f32,
            sample_rate=sr,
            room_preset=room_preset,
            wet=room_wet,
            role="foley",
        )

    if apply_limiter:
        return apply_stereo_peak_limiter(out_f32, sample_rate=sr)
    return out_f32


def apply_sidechain_ducking(
    ambient_stereo: np.ndarray,
    voice_stereo: np.ndarray,
    sample_rate: int,
    *,
    depth_db: float = DEFAULT_DUCKING_DEPTH_DB,
    attack_ms: float = 80.0,
    release_ms: float = 650.0,
    threshold_rms: float = 0.012,
) -> np.ndarray:
    """Optionally duck ambient stereo bed using voice track RMS envelope.

    Defaults to `depth_db = 0.0` (constant natural ASMR ambience, zero pumping).
    """
    amb = sanitize_audio(ambient_stereo).astype(np.float64)
    vox = sanitize_audio(voice_stereo).astype(np.float64)
    if amb.ndim != 2 or amb.shape[1] != 2:
        raise ValueError(f"ambient_stereo must have shape (N, 2), got {amb.shape}")
    if vox.ndim == 1:
        vox = np.stack([vox, vox], axis=1)
    n = min(amb.shape[0], vox.shape[0])
    if n == 0 or depth_db <= 1e-4:
        return sanitize_audio(amb[:n])

    amb = amb[:n]
    vox = vox[:n]

    hop = max(64, int(round(sample_rate * 0.020)))
    n_frames = int(math.ceil(n / hop))
    pad_len = n_frames * hop
    vox_mono_sq = 0.5 * (vox[:, 0] * vox[:, 0] + vox[:, 1] * vox[:, 1])
    padded = np.pad(vox_mono_sq, (0, pad_len - n), mode="constant").reshape(n_frames, hop)
    rms_frames = np.sqrt(np.mean(padded, axis=1) + 1e-12)

    presence = np.clip((rms_frames - threshold_rms) / (threshold_rms * 3.5), 0.0, 1.0)
    presence = presence * presence * (3.0 - 2.0 * presence)

    hop_ms = 1000.0 * hop / float(sample_rate)
    atk_a = math.exp(-hop_ms / max(attack_ms, 5.0))
    rel_a = math.exp(-hop_ms / max(release_ms, 20.0))
    env = np.empty(n_frames, dtype=np.float64)
    state = 0.0
    for i in range(n_frames):
        p = float(presence[i])
        coeff = atk_a if p > state else rel_a
        state = coeff * state + (1.0 - coeff) * p
        env[i] = state

    gain_db_frames = -float(depth_db) * env
    gain_lin_frames = np.power(10.0, gain_db_frames / 20.0)

    centers = (np.arange(n_frames, dtype=np.float64) + 0.5) * hop
    gain_curve = np.interp(np.arange(n, dtype=np.float64), centers, gain_lin_frames)
    ducked = amb * gain_curve[:, np.newaxis]
    return sanitize_audio(ducked)


def mix_voice_and_soundscape(
    voice_stereo: np.ndarray,
    soundscape_stereo: np.ndarray,
    sample_rate: int,
    config: SoundscapeConfig | None = None,
    *,
    mix_mode: str | None = None,
    carve_db: float = -2.5,
    carve_center_hz: float = 2500.0,
    carve_q: float = 1.0,
    mid_hpf_hz: float = 70.0,
    ambient_high_shelf_hz: float = 3800.0,
    ambient_high_shelf_db: float = -4.5,
    ducking_depth_db: float | None = None,
    room_preset: str = "off",
    room_wet_voice: float | None = None,
    room_wet_ambient: float | None = None,
    voice_distance_m: float = 0.35,
    foley_stereo: np.ndarray | None = None,
    foley_gain_db: float = 0.0,
) -> np.ndarray:
    """Combine spatialized voice with voice-anchored ambient soundscape and foley.

    Ambient bed RMS is anchored directly to active voice RMS using the WA2
    perceptual curve (`ambient_target_relative_db(ambient_mix_percent)`), so
    whisper clarity and voice-to-ambient SNR stay consistent regardless of raw
    asset loudness.

    Mixing modes:
    - `"constant_carve"` (DEFAULT): Constant natural ASMR bed with static,
      time-invariant Mid-only spectral carving (`-2.5 dB @ 2500 Hz, Q=1.0` +
      `70 Hz` Mid HPF), gentle `-4.5 dB @ 3800 Hz` ambient high-shelf softening,
      and ZERO temporal pumping (`ducking_depth_db = 0.0`).
    - `"constant_flat"`: Completely flat, constant ambient bed (zero carve, zero ducking).
    - `"podcast_ducking"`: Legacy voice-driven RMS sidechain ducking mode.
    """
    cfg = config or SoundscapeConfig()
    vox = sanitize_audio(voice_stereo).astype(np.float64)
    amb = sanitize_audio(soundscape_stereo).astype(np.float64)
    n = vox.shape[0]
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)

    resolved_mode = str(
        mix_mode if mix_mode is not None else getattr(cfg, "mix_mode", DEFAULT_MIX_MODE)
    ).strip().lower()
    if resolved_mode not in MIX_MODES:
        raise ValueError(
            f"Unknown mix_mode {resolved_mode!r}; expected one of {MIX_MODES}"
        )

    if amb.shape[0] < n:
        amb = np.pad(amb, ((0, n - amb.shape[0]), (0, 0)), mode="constant")
    else:
        amb = amb[:n]

    if room_preset and str(room_preset).strip().lower() != "off":
        vox = apply_room_early_reflections(
            vox.astype(np.float32),
            sample_rate=sample_rate,
            room_preset=room_preset,
            wet=room_wet_voice,
            role="voice",
            source_distance_m=voice_distance_m,
        ).astype(np.float64)

    mix_pct = float(cfg.ambient_mix_percent)
    combined = vox.copy()

    if mix_pct > 1e-4:
        amb_f32 = amb.astype(np.float32)
        if resolved_mode == "constant_carve":
            processed_amb = apply_static_ms_carve(
                amb_f32,
                sample_rate=sample_rate,
                carve_db=carve_db,
                center_hz=carve_center_hz,
                q=carve_q,
                mid_hpf_hz=mid_hpf_hz,
            )
            if abs(float(ambient_high_shelf_db)) > 1e-4 and float(ambient_high_shelf_hz) > 0.0:
                processed_amb = apply_high_shelf_softening(
                    processed_amb,
                    sample_rate=sample_rate,
                    cutoff_hz=ambient_high_shelf_hz,
                    gain_db=ambient_high_shelf_db,
                )
        else:
            processed_amb = amb_f32

        if room_preset and str(room_preset).strip().lower() != "off":
            processed_amb = apply_room_early_reflections(
                processed_amb,
                sample_rate=sample_rate,
                room_preset=room_preset,
                wet=room_wet_ambient,
                role="ambient",
            )

        # Anchor unducked ambient bed RMS directly to active voice RMS
        amb_rms_lin = math.sqrt(float(np.mean(processed_amb.astype(np.float64) ** 2)) + 1e-18)
        if amb_rms_lin > 1e-7:
            voice_active_db = measure_active_speech_rms_db(vox, sample_rate)
            if voice_active_db is None:
                voice_active_db = -20.0
            amb_rms_db = 20.0 * math.log10(amb_rms_lin)
            rel_db = ambient_target_relative_db(mix_pct)
            target_bed_db = voice_active_db + rel_db
            gain_db = max(-48.0, min(18.0, target_bed_db - amb_rms_db))
            ambient_gain = 10.0 ** (gain_db / 20.0)
        else:
            ambient_gain = 0.0

        # Apply optional ducking AFTER measuring baseline RMS
        if resolved_mode == "constant_carve":
            eff_duck = float(ducking_depth_db) if ducking_depth_db is not None else DEFAULT_DUCKING_DEPTH_DB
            if eff_duck > 1e-4:
                processed_amb = apply_sidechain_ducking(
                    processed_amb,
                    vox.astype(np.float32),
                    sample_rate=sample_rate,
                    depth_db=eff_duck,
                    attack_ms=cfg.ducking_attack_ms,
                    release_ms=cfg.ducking_release_ms,
                )
        elif resolved_mode == "podcast_ducking":
            eff_duck = float(ducking_depth_db) if ducking_depth_db is not None else float(cfg.ducking_depth_db)
            processed_amb = apply_sidechain_ducking(
                processed_amb,
                vox.astype(np.float32),
                sample_rate=sample_rate,
                depth_db=eff_duck,
                attack_ms=cfg.ducking_attack_ms,
                release_ms=cfg.ducking_release_ms,
            )

        if ambient_gain > 0.0:
            combined += processed_amb.astype(np.float64) * ambient_gain

    if foley_stereo is not None:
        foley = ensure_stereo(foley_stereo).astype(np.float64)
        if foley.shape[0] < n:
            foley = np.pad(foley, ((0, n - foley.shape[0]), (0, 0)), mode="constant")
        else:
            foley = foley[:n]
        combined += foley * float(10.0 ** (float(foley_gain_db) / 20.0))

    return apply_stereo_peak_limiter(combined.astype(np.float32), sample_rate=sample_rate)


__all__ = [
    "ANCHOR_PHASES",
    "DEFAULT_DUCKING_DEPTH_DB",
    "DEFAULT_MIX_MODE",
    "FoleyEvent",
    "MIX_MODES",
    "PolymetricLayer",
    "REPEAT_PATTERNS",
    "ambient_target_relative_db",
    "apply_high_shelf_softening",
    "apply_sidechain_ducking",
    "build_seamless_loop",
    "calibrate_foley_audio",
    "decorrelate_dual_mono_bed",
    "generate_brown_noise",
    "generate_soundscape",
    "generate_soundscape_stereo",
    "generate_voss_pink_noise",
    "is_rhythmic_heartbeat_layer",
    "measure_stereo_correlation_and_sm",
    "mix_polymetric_layers",
    "mix_voice_and_soundscape",
    "render_foley_events_track",
    "repace_heartbeat_audio",
    "select_coprime_loop_lengths",
]
