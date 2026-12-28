"""Clean-room 48 kHz Continuous 3D Near-Field Binaural HRIR DSP engine (V2.0).

Pure-NumPy spatial-audio engine combining:
- Built-in Apache-2.0 SADIE II Neumann KU100 3D 48 kHz lossless float32 HRIR core
  (7 elevation rings [-45°..+45°] x 72 azimuths every 5°, 256-tap measured FIRs)
- Optional external AES69 .sofa HRTF loader cascade:
  (1) `sofar` -> (2) `pysofaconventions` -> (3) `h5py` -> (4) `netCDF4`
  with strict UNC path rejection and graceful fallback
- Analytical Duda & Martens (1998) + Brungart & Rabinowitz (1999) causal HRIR fallback
- True pure-NumPy Rigid-Sphere Distance Variation Function (DVF — Kan, Jin &
  van Schaik 2009) applied to BOTH baked KU100 and external far-field .sofa HRIRs
  for authentic near-field ILD deepening & spherical diffraction (0.05m..1.50m)
- Native binaural passthrough (`passthrough_binaural`) + `mirror_ears` L/R swap,
  `stereo_bed`, and continuous 3D `hrtf_mono` trajectory rendering
- Smooth 50% Hann COLA overlap-add continuous panning + elevation trajectory
- Vectorized STFT 6.8 kHz dynamic de-esser + breath-softening envelope

Zero AstrBot imports, zero logging/print calls, zero scipy dependency.
"""

from __future__ import annotations

import importlib
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .models import AsmrSegment, BinauralConfig

HEAD_RADIUS_M = 0.0875
SPEED_OF_SOUND_MPS = 343.0
REF_DISTANCE_M = 1.0
MAX_PEAK_LINEAR = 10.0 ** (-1.5 / 20.0)  # -1.5 dBFS strict limiter ceiling

SPATIAL_MODES: tuple[str, ...] = (
    "passthrough_binaural",
    "stereo_bed",
    "hrtf_mono",
)

VOICE_STYLE_TARGET_RMS_DB: dict[str, float] = {
    "normal": -19.5,
    "custom": -19.5,
    "tender_talk": -20.5,
    "soft_breath": -20.5,
    "whisper": -21.0,
}

BUILTIN_KU100_ASSET_REL = Path("assets") / "ku100_hrir_3d_48k.npz"

EventCallback = Callable[[str, dict[str, Any]], Any]


@dataclass(slots=True)
class SofaHrtfSet:
    """Horizontal-plane or 3D multi-elevation HRIR table from .sofa or baked .npz.

    Shapes:
    - 2D horizontal table:
        azimuths_deg: (A,) sorted ascending in [-180, 180]
        hrir_left / hrir_right: (A, L)
        elevations_deg: None
    - 3D multi-elevation table:
        elevations_deg: (E,) sorted ascending in [-90, 90]
        azimuths_deg: (A,) sorted ascending in [-180, 180]
        hrir_left / hrir_right: (E, A, L)
    """

    azimuths_deg: np.ndarray
    hrir_left: np.ndarray
    hrir_right: np.ndarray
    sample_rate: int
    source_path: str
    elevations_deg: np.ndarray | None = None
    reference_distance_m: float = 1.2
    source_kind: str = "custom_sofa"
    onset_delay_samples: int = 0
    lr_balance_gains: tuple[float, float] = (1.0, 1.0)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SegmentTiming:
    """Sample-accurate timing span for a rendered segment in the final timeline."""

    index: int
    start_sample: int
    end_sample: int
    start_sec: float
    end_sec: float
    text_primary: str
    text_secondary: str
    emotion: str
    pan_start_deg: float
    pan_end_deg: float
    distance_m: float


def sanitize_audio(samples: np.ndarray) -> np.ndarray:
    """Ensure finite float32 ndarray with zero NaN/Inf values."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return arr
    return np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)


def ensure_mono(samples: np.ndarray) -> np.ndarray:
    """Convert 1D or 2D audio into 1D float32 mono."""
    arr = sanitize_audio(samples)
    if arr.ndim == 1:
        return arr
    if arr.ndim == 2:
        if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
            return np.mean(arr, axis=0, dtype=np.float32)
        return np.mean(arr, axis=1, dtype=np.float32)
    return arr.reshape(-1)


def ensure_stereo(samples: np.ndarray) -> np.ndarray:
    """Convert 1D mono or 2D audio into `(N, 2)` float32 stereo without downmixing stereo."""
    arr = sanitize_audio(samples)
    if arr.size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    if arr.ndim == 1:
        return np.stack([arr, arr], axis=1)
    if arr.ndim == 2:
        if arr.shape[1] == 2:
            return arr.astype(np.float32, copy=False)
        if arr.shape[0] == 2 and arr.shape[1] != 2:
            return arr.T.astype(np.float32, copy=True)
        if arr.shape[1] == 1:
            col = arr[:, 0]
            return np.stack([col, col], axis=1)
        if arr.shape[0] == 1:
            row = arr[0]
            return np.stack([row, row], axis=1)
        # Multi-channel (>2): preserve first two stereo channels cleanly
        if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
            return arr[:2, :].T.astype(np.float32, copy=True)
        return arr[:, :2].astype(np.float32, copy=True)
    flat = arr.reshape(-1)
    return np.stack([flat, flat], axis=1)


def _fft_resample_block(
    block: np.ndarray,
    n_out: int,
    *,
    downsampling: bool,
) -> np.ndarray:
    """Bandlimited rfft/irfft resample for a single 2D (N, C) block."""
    n_in, channels = block.shape
    spec = np.fft.rfft(block.astype(np.float64), axis=0)
    n_bins_out = n_out // 2 + 1
    out_spec = np.zeros((n_bins_out, channels), dtype=np.complex128)
    n_copy = min(spec.shape[0], n_bins_out)
    out_spec[:n_copy] = spec[:n_copy]
    if downsampling and n_copy > 16:
        taper_len = max(8, n_copy // 32)
        taper = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, taper_len)))
        out_spec[n_copy - taper_len : n_copy] *= taper[:, np.newaxis]
    scale = float(n_out) / float(n_in)
    return np.fft.irfft(out_spec, n=n_out, axis=0) * scale


def resample_audio(
    samples: np.ndarray,
    src_sr: int,
    dst_sr: int,
) -> np.ndarray:
    """Pure-NumPy bandlimited FFT resampler (with overlap-add chunking for long clips)."""
    arr = sanitize_audio(samples)
    if src_sr <= 0 or dst_sr <= 0:
        raise ValueError(f"Invalid sample rates: src={src_sr}, dst={dst_sr}")
    if src_sr == dst_sr or arr.size == 0:
        return arr.astype(np.float32, copy=False)

    is_1d = arr.ndim == 1
    data = arr[:, np.newaxis] if is_1d else arr
    n_in, channels = data.shape
    ratio = float(dst_sr) / float(src_sr)
    n_out = max(1, int(round(n_in * ratio)))
    if n_out == n_in:
        return arr.astype(np.float32, copy=False)

    downsampling = dst_sr < src_sr
    if n_in <= 131072:
        out = _fft_resample_block(data, n_out, downsampling=downsampling).astype(np.float32)
        return out[:, 0] if is_1d else out

    # True overlap-add chunked bandlimited FFT resampling for long utterances (>131072 samples)
    chunk_in = 65536
    ov_in = 2048
    step_in = chunk_in - ov_in
    out_buf = np.zeros((n_out + int(math.ceil(ov_in * ratio)) + 16, channels), dtype=np.float64)
    weight_buf = np.zeros((out_buf.shape[0], 1), dtype=np.float64)

    pos_in = 0
    while pos_in < n_in:
        end_in = min(n_in, pos_in + chunk_in)
        seg = data[pos_in:end_in]
        seg_len_in = seg.shape[0]
        if seg_len_in < 64:
            pad_tail = 64 - seg_len_in
            seg = np.pad(seg, ((0, pad_tail), (0, 0)), mode="edge")
        seg_out_total = max(1, int(round(seg.shape[0] * ratio)))
        resamp_seg = _fft_resample_block(seg, seg_out_total, downsampling=downsampling)
        valid_out = max(1, int(round(seg_len_in * ratio)))
        resamp_seg = resamp_seg[:valid_out]

        pos_out = int(round(pos_in * ratio))
        seg_len_out = resamp_seg.shape[0]
        w = np.ones((seg_len_out, 1), dtype=np.float64)
        fade_len = min(int(round(ov_in * ratio)), seg_len_out // 2)
        if fade_len > 1:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_len)))[:, np.newaxis]
            if pos_in > 0:
                w[:fade_len] *= ramp
            if end_in < n_in:
                w[-fade_len:] *= ramp[::-1]

        stop_out = min(out_buf.shape[0], pos_out + seg_len_out)
        copy_len = stop_out - pos_out
        if copy_len > 0:
            out_buf[pos_out:stop_out] += resamp_seg[:copy_len] * w[:copy_len]
            weight_buf[pos_out:stop_out] += w[:copy_len]

        if end_in >= n_in:
            break
        pos_in += step_in

    valid_w = np.maximum(weight_buf[:n_out], 1e-12)
    out = (out_buf[:n_out] / valid_w).astype(np.float32)
    return out[:, 0] if is_1d else out


def apply_highpass_fft(
    mono: np.ndarray,
    sample_rate: int,
    cutoff_hz: float = 75.0,
) -> np.ndarray:
    """Gentle 2nd-order Butterworth-shaped frequency-domain high-pass filter."""
    x = ensure_mono(mono)
    n = x.shape[0]
    if n < 16 or cutoff_hz <= 0.0:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
    ratio = freqs / max(cutoff_hz, 1.0)
    r2 = ratio * ratio
    gain = r2 / np.sqrt(1.0 + r2 * r2)
    gain[0] = 0.0
    spec = np.fft.rfft(x.astype(np.float64))
    y = np.fft.irfft(spec * gain, n=n)
    return sanitize_audio(y)


def apply_dynamic_deesser(
    mono: np.ndarray,
    sample_rate: int,
    strength: float = 0.55,
    center_hz: float = 6800.0,
) -> np.ndarray:
    """Pure-NumPy vectorized STFT 6.8 kHz dynamic de-esser.

    Attenuates harsh sibilance bursts around 5.2-9.5 kHz while leaving lower
    vocal fundamentals (< 4.5 kHz) virtually untouched.
    """
    x = ensure_mono(mono)
    strength = max(0.0, min(1.0, float(strength)))
    if x.shape[0] < 64 or strength <= 1e-4:
        return x

    win_len = 512
    hop = 256
    window = np.hanning(win_len + 1)[:-1].astype(np.float64)

    pad_left = hop
    pad_right = win_len + hop
    padded = np.pad(x.astype(np.float64), (pad_left, pad_right), mode="constant")
    n_frames = 1 + (padded.shape[0] - win_len) // hop
    if n_frames <= 0:
        return x

    stride = padded.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        padded,
        shape=(n_frames, win_len),
        strides=(hop * stride, stride),
    )
    windowed = frames * window[np.newaxis, :]
    spec = np.fft.rfft(windowed, n=win_len, axis=1)
    mag2 = (spec.real * spec.real) + (spec.imag * spec.imag)

    freqs = np.fft.rfftfreq(win_len, d=1.0 / float(sample_rate))
    sib_mask = (freqs >= 5200.0) & (freqs <= 9600.0)
    core_mask = (freqs >= 180.0) & (freqs <= 4400.0)

    if not np.any(sib_mask):
        return x

    sib_energy = np.mean(mag2[:, sib_mask], axis=1)
    core_energy = np.mean(mag2[:, core_mask], axis=1) if np.any(core_mask) else np.zeros(n_frames)
    sib_rms = np.sqrt(sib_energy + 1e-12) / float(win_len)

    ratio = sib_energy / (core_energy + 1e-6)
    ratio_excess = np.clip((ratio - 0.14) / 0.85, 0.0, 1.0)
    level_excess = np.clip((sib_rms - 0.004) / 0.035, 0.0, 1.0)
    trigger = np.maximum(
        ratio_excess * np.clip(sib_rms / 0.0025, 0.0, 1.0),
        level_excess * np.clip(ratio / 0.20, 0.0, 1.0),
    )

    hop_sec = float(hop) / float(sample_rate)
    attack_a = math.exp(-hop_sec / 0.006)
    release_a = math.exp(-hop_sec / 0.045)
    env = np.empty(n_frames, dtype=np.float64)
    state = 0.0
    for i in range(n_frames):
        t_val = float(trigger[i])
        coeff = attack_a if t_val > state else release_a
        state = coeff * state + (1.0 - coeff) * t_val
        env[i] = state

    max_cut_db = 14.0 * strength
    bell = np.exp(-0.5 * ((freqs - center_hz) / 1650.0) ** 2)
    bell[freqs < 4200.0] = 0.0
    gain_db = -max_cut_db * env[:, np.newaxis] * bell[np.newaxis, :]
    gain_lin = np.power(10.0, gain_db / 20.0)

    processed_frames = np.fft.irfft(spec * gain_lin, n=win_len, axis=1)

    out_padded = np.zeros(padded.shape[0], dtype=np.float64)
    for i in range(n_frames):
        start = i * hop
        out_padded[start : start + win_len] += processed_frames[i]

    out = out_padded[pad_left : pad_left + x.shape[0]]
    return sanitize_audio(out)


def apply_breath_softening(
    mono: np.ndarray,
    sample_rate: int,
    amount: float = 0.50,
    edge_fade_ms: float = 18.0,
) -> np.ndarray:
    """Soft-knee transient taming + raised-cosine edge fades for intimate whispers."""
    x = ensure_mono(mono).astype(np.float64)
    n = x.shape[0]
    if n == 0:
        return x.astype(np.float32)

    amount = max(0.0, min(1.0, float(amount)))
    if amount > 1e-4:
        block = max(64, int(round(sample_rate * 0.020)))
        n_blocks = max(1, int(math.ceil(n / block)))
        padded_len = n_blocks * block
        xp = np.pad(x, (0, padded_len - n), mode="constant").reshape(n_blocks, block)
        rms = np.sqrt(np.mean(xp * xp, axis=1) + 1e-12)

        env = np.empty(n_blocks, dtype=np.float64)
        state = float(rms[0])
        for i in range(n_blocks):
            val = float(rms[i])
            alpha = 0.45 if val > state else 0.88
            state = alpha * state + (1.0 - alpha) * val
            env[i] = state

        thresh = 0.126
        ratio = 1.0 + 1.8 * amount
        over = np.maximum(env / thresh, 1.0)
        gain_blocks = np.power(over, (1.0 / ratio) - 1.0)

        centers = (np.arange(n_blocks, dtype=np.float64) + 0.5) * block
        sample_idx = np.arange(n, dtype=np.float64)
        gain_curve = np.interp(sample_idx, centers, gain_blocks)
        x = x * gain_curve

    fade_samples = min(n // 4, max(1, int(round(sample_rate * edge_fade_ms / 1000.0))))
    if fade_samples > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_samples)))
        x[:fade_samples] *= ramp
        x[-fade_samples:] *= ramp[::-1]

    return sanitize_audio(x)


def measure_active_speech_rms_db(
    audio: np.ndarray,
    sample_rate: int,
    *,
    frame_ms: float = 50.0,
    floor_db: float = -45.0,
    top_fraction: float = 0.60,
) -> float | None:
    """Measure active-speech RMS in dBFS over non-silent frames (mono or stereo).

    Computes frame power on `frame_ms` (default 50 ms) windows, selects frames
    above the adaptive activity gate (`max(p95 - 20 dB, min(floor_db, p95 - 6 dB))`),
    and falls back to the top `top_fraction` energy frames when needed. Returns
    `None` for pure silence (`p95 < -65 dBFS`).
    """
    arr = sanitize_audio(audio).astype(np.float64)
    if arr.size == 0:
        return None
    if arr.ndim == 2:
        power = np.mean(arr * arr, axis=1)
    else:
        power = arr.reshape(-1) ** 2

    n = power.shape[0]
    if n == 0:
        return None

    sr = max(1, int(sample_rate))
    frame_len = max(32, int(round(sr * max(5.0, float(frame_ms)) / 1000.0)))
    n_frames = n // frame_len
    if n_frames <= 1:
        mean_pow = float(np.mean(power))
        if mean_pow < 1e-13:
            return None
        db = 10.0 * math.log10(mean_pow)
        return db if db >= -65.0 else None

    trimmed = power[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_pow = np.mean(trimmed, axis=1)
    frame_db = 10.0 * np.log10(np.maximum(frame_pow, 1e-15))

    p95_db = float(np.percentile(frame_db, 95.0))
    if p95_db < -65.0:
        return None

    gate_db = max(p95_db - 20.0, min(float(floor_db), p95_db - 6.0))
    active_mask = frame_db >= gate_db
    if not np.any(active_mask):
        frac = max(0.10, min(1.0, float(top_fraction)))
        cutoff = float(np.percentile(frame_db, (1.0 - frac) * 100.0))
        active_mask = frame_db >= cutoff

    active_pow = float(np.mean(frame_pow[active_mask]))
    if active_pow < 1e-15:
        return None
    return 10.0 * math.log10(active_pow)


def calibrate_segment_active_rms(
    mono: np.ndarray,
    sample_rate: int,
    *,
    target_rms_db: float = -19.5,
    max_boost_db: float = 9.0,
    max_cut_db: float = 9.0,
    peak_headroom_db: float = -1.5,
) -> np.ndarray:
    """Apply ONE constant scalar gain per segment to level active-speech RMS.

    Eliminates wild inter-segment TTS loudness swings while preserving 100% of
    intra-segment micro-dynamics (zero dynamic compression).
    """
    x = ensure_mono(mono).astype(np.float64)
    if x.size == 0:
        return x.astype(np.float32)

    active_db = measure_active_speech_rms_db(x, sample_rate)
    if active_db is None:
        return sanitize_audio(x)

    delta_db = max(-abs(float(max_cut_db)), min(abs(float(max_boost_db)), float(target_rms_db) - active_db))
    gain_lin = 10.0 ** (delta_db / 20.0)

    if gain_lin > 1.0:
        peak = float(np.max(np.abs(x)))
        ceiling = 10.0 ** (float(peak_headroom_db) / 20.0)
        if peak > 1e-9 and peak * gain_lin > ceiling:
            gain_lin = max(1.0, ceiling / peak)

    return sanitize_audio(x * gain_lin)


def apply_velvet_whisper_eq(
    mono: np.ndarray,
    sample_rate: int,
    *,
    high_shelf_hz: float = 8500.0,
    high_shelf_db: float = -3.5,
    warmth_hz: float = 320.0,
    warmth_db: float = 1.5,
    warmth_q: float = 0.8,
) -> np.ndarray:
    """Silky zero-phase FFT finishing EQ for whisper & soft_breath vocal segments.

    Tames bright neural-TTS hiss above 8.5 kHz (-3.5 dB smooth Butterworth
    high-shelf) and adds intimate close-mic chest warmth (+1.5 dB @ 320 Hz, Q=0.8).
    """
    x = ensure_mono(mono).astype(np.float64)
    n = x.shape[0]
    if n < 32:
        return sanitize_audio(x)

    sr = max(1, int(sample_rate))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    mag = np.ones_like(freqs, dtype=np.float64)

    # 1. Smooth 2nd-order Butterworth high-shelf above 8500 Hz
    if abs(float(high_shelf_db)) > 1e-6 and float(high_shelf_hz) > 0.0:
        a_hs = 10.0 ** (float(high_shelf_db) / 20.0)
        ratio = freqs / max(float(high_shelf_hz), 100.0)
        r4 = (ratio * ratio) ** 2
        mag *= np.sqrt((1.0 + a_hs * r4) / (1.0 + (1.0 / a_hs) * r4))

    # 2. Exact Audio EQ Cookbook (RBJ) peaking bell warmth at 320 Hz (Q=0.8)
    if abs(float(warmth_db)) > 1e-6 and float(warmth_hz) > 0.0:
        w0 = 2.0 * math.pi * float(warmth_hz) / float(sr)
        a_amp = 10.0 ** (float(warmth_db) / 40.0)
        alpha = math.sin(w0) / (2.0 * max(float(warmth_q), 0.1))
        cos_w0 = math.cos(w0)
        b0 = 1.0 + alpha * a_amp
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * a_amp
        a0 = 1.0 + alpha / a_amp
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / a_amp
        w = 2.0 * math.pi * freqs / float(sr)
        z1 = np.exp(-1j * w)
        z2 = z1 * z1
        num = b0 + b1 * z1 + b2 * z2
        den = a0 + a1 * z1 + a2 * z2
        mag *= np.abs(num / np.where(np.abs(den) < 1e-12, 1e-12, den))

    y = np.fft.irfft(np.fft.rfft(x) * mag, n=n)
    return sanitize_audio(y)


def apply_stereo_peak_limiter(
    stereo: np.ndarray,
    ceiling_linear: float = MAX_PEAK_LINEAR,
    sample_rate: int = 48000,
) -> np.ndarray:
    """Stereo-linked transparent soft limiter preserving L/R spatial balance."""
    arr = sanitize_audio(stereo).astype(np.float64)
    if arr.ndim != 2 or arr.shape[1] != 2 or arr.shape[0] == 0:
        raise ValueError(f"Expected stereo shape (N, 2), got {arr.shape}")

    peak_env = np.maximum(np.abs(arr[:, 0]), np.abs(arr[:, 1]))
    max_val = float(np.max(peak_env))
    if max_val <= ceiling_linear:
        return arr.astype(np.float32)

    block = max(32, int(round(sample_rate * 0.004)))
    n = arr.shape[0]
    n_blocks = int(math.ceil(n / block))
    pad_len = n_blocks * block
    peak_blocks = np.max(
        np.pad(peak_env, (0, pad_len - n), mode="constant").reshape(n_blocks, block),
        axis=1,
    )
    desired_gain = np.where(
        peak_blocks > ceiling_linear,
        ceiling_linear / np.maximum(peak_blocks, 1e-12),
        1.0,
    )

    smoothed = np.empty(n_blocks, dtype=np.float64)
    g = 1.0
    rel = math.exp(-(block / float(sample_rate)) / 0.050)
    for i in range(n_blocks):
        dg = float(desired_gain[i])
        g = dg if dg < g else (rel * g + (1.0 - rel) * dg)
        smoothed[i] = g

    centers = (np.arange(n_blocks, dtype=np.float64) + 0.5) * block
    gain_curve = np.interp(np.arange(n, dtype=np.float64), centers, smoothed)
    limited = arr * gain_curve[:, np.newaxis]

    final_peak = float(np.max(np.abs(limited)))
    if final_peak > ceiling_linear:
        limited = ceiling_linear * np.tanh(limited / ceiling_linear)
    return sanitize_audio(limited)


def _apply_raised_cosine_fades(
    stereo: np.ndarray,
    sample_rate: int,
    fade_in_ms: float = 0.0,
    fade_out_ms: float = 0.0,
) -> np.ndarray:
    """Apply click-free raised-cosine fade-in / fade-out to a stereo buffer."""
    n = stereo.shape[0]
    if n <= 1:
        return stereo
    out = stereo.astype(np.float64, copy=True)
    if fade_in_ms > 0.0:
        fi = min(n // 2, max(1, int(round(sample_rate * fade_in_ms / 1000.0))))
        if fi > 1:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi)))
            out[:fi] *= ramp[:, np.newaxis]
    if fade_out_ms > 0.0:
        fo = min(n // 2, max(1, int(round(sample_rate * fade_out_ms / 1000.0))))
        if fo > 1:
            ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo)))
            out[-fo:] *= ramp[:, np.newaxis]
    return out


def _compute_hrtf_calibration(
    hrir_left: np.ndarray,
    hrir_right: np.ndarray,
    azimuths_deg: np.ndarray,
    elevations_deg: np.ndarray | None = None,
) -> tuple[int, tuple[float, float]]:
    """Compute nominal group-delay onset and diffuse-field L/R preamp balance gains.

    Balances only a single scalar preamp trim across the full sphere so global
    L/R microphone calibration matches 0.00 dB and front-center 1 kHz sits near
    unity, while preserving 100% of every directional pinna notch, ITD, and
    physical ear asymmetry.
    """
    if hrir_left.ndim == 3 and elevations_deg is not None:
        el0_idx = int(np.argmin(np.abs(elevations_deg)))
        plane_l = hrir_left[el0_idx]
        plane_r = hrir_right[el0_idx]
    else:
        plane_l = hrir_left
        plane_r = hrir_right

    az0_idx = int(np.argmin(np.abs(azimuths_deg)))
    front_l = plane_l[az0_idx].astype(np.float64)
    front_r = plane_r[az0_idx].astype(np.float64)
    pk_l = int(np.argmax(np.abs(front_l)))
    pk_r = int(np.argmax(np.abs(front_r)))
    onset_delay = int(round(0.5 * (pk_l + pk_r)))

    # Global scalar L/R capsule balance trim + front-midband unity scaling
    rms_l = float(np.sqrt(np.mean(np.square(plane_l.astype(np.float64))) + 1e-18))
    rms_r = float(np.sqrt(np.mean(np.square(plane_r.astype(np.float64))) + 1e-18))
    bal_l = math.sqrt(rms_r / max(rms_l, 1e-12)) if rms_l > 1e-9 else 1.0
    bal_r = math.sqrt(rms_l / max(rms_r, 1e-12)) if rms_r > 1e-9 else 1.0
    # Clamp scalar mic-preamp trim gently to +/- 3 dB
    bal_l = max(0.70, min(1.42, bal_l))
    bal_r = max(0.70, min(1.42, bal_r))

    # Measure front-center broadband energy (200 Hz - 4 kHz) for comfortable unity loudness
    n_spec = max(512, front_l.shape[0] * 2)
    h_fl = np.abs(np.fft.rfft(front_l * bal_l, n=n_spec))
    h_fr = np.abs(np.fft.rfft(front_r * bal_r, n=n_spec))
    # Approximate midband slice (bins 2..n_spec//12 covers ~200..4000 Hz @ 48 kHz)
    lo_b = max(1, n_spec // 240)
    hi_b = max(lo_b + 1, n_spec // 12)
    mid_mag = float(np.sqrt(0.5 * (np.mean(h_fl[lo_b:hi_b] ** 2) + np.mean(h_fr[lo_b:hi_b] ** 2)) + 1e-18))
    unity_trim = (1.0 / mid_mag) if mid_mag > 1e-4 else 1.0
    unity_trim = max(0.25, min(4.0, unity_trim))

    return onset_delay, (bal_l * unity_trim, bal_r * unity_trim)


def _is_unc_or_unsafe_path(path: str) -> bool:
    """Reject NUL bytes and Windows UNC / mixed-slash network paths."""
    return "\x00" in path or path.replace("\\", "/").startswith("//")


def _extract_sofa_hrtf(
    positions: np.ndarray,
    ir: np.ndarray,
    src_sr: int,
    target_sr: int,
    path: str,
    *,
    source_kind: str = "custom_sofa",
) -> SofaHrtfSet | None:
    """Extract horizontal (and when regular, multi-elevation 3D) HRIRs from SOFA arrays."""
    if positions.ndim != 2 or positions.shape[1] < 2 or ir.ndim != 3 or ir.shape[1] != 2:
        return None
    ref_dist = (
        float(np.median(positions[:, 2]))
        if positions.shape[1] >= 3 and np.all(np.isfinite(positions[:, 2])) and float(np.median(positions[:, 2])) > 0.1
        else 1.2
    )
    elev = positions[:, 1]
    horiz_mask = np.abs(elev) <= 10.0
    if not np.any(horiz_mask):
        best_e = float(elev[np.argmin(np.abs(elev))])
        horiz_mask = np.abs(elev - best_e) <= 5.0

    # Check if the SOFA contains clean horizontal elevation rings we can extract in 3D
    # (e.g. SADIE II full .sofa loaded directly via h5py/sofar!)
    unique_els = np.unique(np.round(elev, 1))
    standard_rings = [float(e) for e in (-45.0, -30.0, -15.0, 0.0, 15.0, 30.0, 45.0) if np.any(np.abs(unique_els - e) <= 0.6)]
    if len(standard_rings) >= 3:
        az_grid = np.arange(-180.0, 180.0, 5.0, dtype=np.float64)
        can_build_3d = True
        hrir_l_3d = np.zeros((len(standard_rings), len(az_grid), ir.shape[2]), dtype=np.float64)
        hrir_r_3d = np.zeros((len(standard_rings), len(az_grid), ir.shape[2]), dtype=np.float64)
        for ei, el_target in enumerate(standard_rings):
            m = np.abs(elev - el_target) <= 0.6
            if int(np.sum(m)) < 36:
                can_build_3d = False
                break
            sub_az = positions[m, 0]
            sub_ir = ir[m]
            for ai, our_az in enumerate(az_grid):
                sofa_az = (-our_az) % 360.0
                diff = np.abs(((sub_az - sofa_az + 180.0) % 360.0) - 180.0)
                j = int(np.argmin(diff))
                if float(diff[j]) > 5.0:
                    can_build_3d = False
                    break
                hrir_l_3d[ei, ai] = sub_ir[j, 0]
                hrir_r_3d[ei, ai] = sub_ir[j, 1]
            if not can_build_3d:
                break
        if can_build_3d:
            if src_sr != target_sr:
                resamp_l = [
                    np.stack([resample_audio(row, src_sr, target_sr) for row in plane], axis=0)
                    for plane in hrir_l_3d
                ]
                resamp_r = [
                    np.stack([resample_audio(row, src_sr, target_sr) for row in plane], axis=0)
                    for plane in hrir_r_3d
                ]
                hrir_l_3d = np.stack(resamp_l, axis=0)
                hrir_r_3d = np.stack(resamp_r, axis=0)
            elevs_arr = np.asarray(standard_rings, dtype=np.float64)
            onset, gains = _compute_hrtf_calibration(hrir_l_3d, hrir_r_3d, az_grid, elevs_arr)
            return SofaHrtfSet(
                azimuths_deg=az_grid,
                hrir_left=hrir_l_3d.astype(np.float32),
                hrir_right=hrir_r_3d.astype(np.float32),
                sample_rate=target_sr,
                source_path=path,
                elevations_deg=elevs_arr,
                reference_distance_m=ref_dist,
                source_kind=source_kind,
                onset_delay_samples=onset,
                lr_balance_gains=gains,
            )

    az = positions[horiz_mask, 0]
    # Convert standard SOFA azimuth (0 front, +90 left, 270 right) to our (-90 left, +90 right)
    az_wrapped = ((az + 180.0) % 360.0) - 180.0
    az_signed = -az_wrapped
    order = np.argsort(az_signed)
    az_sorted = az_signed[order]
    left = ir[horiz_mask, 0, :][order]
    right = ir[horiz_mask, 1, :][order]

    if src_sr != target_sr:
        left = np.stack([resample_audio(row, src_sr, target_sr) for row in left], axis=0)
        right = np.stack([resample_audio(row, src_sr, target_sr) for row in right], axis=0)

    onset, gains = _compute_hrtf_calibration(left, right, az_sorted, None)
    return SofaHrtfSet(
        azimuths_deg=az_sorted.astype(np.float64),
        hrir_left=left.astype(np.float32),
        hrir_right=right.astype(np.float32),
        sample_rate=target_sr,
        source_path=path,
        elevations_deg=None,
        reference_distance_m=ref_dist,
        source_kind=source_kind,
        onset_delay_samples=onset,
        lr_balance_gains=gains,
    )


def _extract_horizontal_sofa(
    positions: np.ndarray,
    ir: np.ndarray,
    src_sr: int,
    target_sr: int,
    path: str,
) -> SofaHrtfSet | None:
    """Backward-compatible helper delegating to `_extract_sofa_hrtf`."""
    return _extract_sofa_hrtf(positions, ir, src_sr, target_sr, path)


def load_sofa_hrtf(
    sofa_path: str,
    target_sr: int,
    on_event: EventCallback | None = None,
) -> SofaHrtfSet | None:
    """Optionally load HRIRs from an AES69 .sofa file (or compatible .npz archive).

    Loader priority cascade:
      1. `sofar` (MIT)
      2. `pysofaconventions` (BSD-3-Clause)
      3. `h5py` (BSD-3-Clause, direct HDF5/NetCDF-4 SOFA reader)
      4. `netCDF4` (MIT, direct NetCDF-4 SOFA reader)

    Always enforces UNC path rejection and degrades gracefully to None without raising.
    """
    path = str(sofa_path or "").strip()
    if not path:
        return None
    if _is_unc_or_unsafe_path(path):
        if on_event is not None:
            on_event("binaural.sofa_fallback", {"reason": "unc_path_rejected", "path": path})
        return None
    if not os.path.isfile(path):
        if on_event is not None:
            on_event("binaural.sofa_fallback", {"reason": "file_not_found", "path": path})
        return None

    # Allow direct custom .npz HRTF bundles as well if explicitly supplied
    if path.lower().endswith(".npz"):
        loaded = load_npz_hrtf(path, target_sr, source_kind="custom_sofa")
        if loaded is not None:
            return loaded
        if on_event is not None:
            on_event("binaural.sofa_fallback", {"reason": "invalid_npz_hrtf", "path": path})
        return None

    last_exc: Exception | None = None

    # Loader #1: `sofar` (MIT)
    try:
        sofar_mod = importlib.import_module("sofar")
        sofa_obj = sofar_mod.read_sofa(path, verify=False)
        positions = np.asarray(sofa_obj.SourcePosition, dtype=np.float64)
        ir = np.asarray(sofa_obj.Data_IR, dtype=np.float64)
        sr = int(np.asarray(sofa_obj.Data_SamplingRate).reshape(-1)[0])
        res = _extract_sofa_hrtf(positions, ir, sr, target_sr, path)
        if res is not None:
            return res
    except Exception as exc:
        last_exc = exc

    # Loader #2: `pysofaconventions` (BSD-3-Clause)
    try:
        pysofa_mod = importlib.import_module("pysofaconventions")
        sofa_file = pysofa_mod.SOFAFile(path, "r")
        try:
            positions = np.asarray(sofa_file.getVariableValue("SourcePosition"), dtype=np.float64)
            ir = np.asarray(sofa_file.getVariableValue("Data.IR"), dtype=np.float64)
            sr = int(np.asarray(sofa_file.getVariableValue("Data.SamplingRate")).reshape(-1)[0])
        finally:
            sofa_file.close()
        res = _extract_sofa_hrtf(positions, ir, sr, target_sr, path)
        if res is not None:
            return res
    except Exception as exc:
        last_exc = exc

    # Loader #3: `h5py` (direct HDF5 / NetCDF-4 SOFA reader)
    try:
        h5py_mod = importlib.import_module("h5py")
        with h5py_mod.File(path, "r") as hf:
            positions = np.asarray(hf["SourcePosition"][...], dtype=np.float64)
            ir = np.asarray(hf["Data.IR"][...], dtype=np.float64)
            sr = int(np.asarray(hf["Data.SamplingRate"][...]).reshape(-1)[0])
        res = _extract_sofa_hrtf(positions, ir, sr, target_sr, path)
        if res is not None:
            return res
    except Exception as exc:
        last_exc = exc

    # Loader #4: `netCDF4` (direct NetCDF-4 SOFA reader)
    try:
        nc_mod = importlib.import_module("netCDF4")
        ds = nc_mod.Dataset(path, "r")
        try:
            positions = np.asarray(ds.variables["SourcePosition"][:], dtype=np.float64)
            ir = np.asarray(ds.variables["Data.IR"][:], dtype=np.float64)
            sr = int(np.asarray(ds.variables["Data.SamplingRate"][:]).reshape(-1)[0])
        finally:
            ds.close()
        res = _extract_sofa_hrtf(positions, ir, sr, target_sr, path)
        if res is not None:
            return res
    except Exception as exc:
        last_exc = exc

    if on_event is not None:
        err_name = type(last_exc).__name__ if last_exc is not None else "UnknownError"
        on_event(
            "binaural.sofa_fallback",
            {"reason": f"loader_unavailable_or_invalid: {err_name}", "path": path},
        )
    return None


def load_npz_hrtf(
    npz_path: str | Path,
    target_sr: int,
    *,
    source_kind: str = "builtin_ku100",
) -> SofaHrtfSet | None:
    """Load a baked 2D or 3D float32/float16 HRIR `.npz` table cleanly."""
    path_str = str(npz_path)
    if _is_unc_or_unsafe_path(path_str) or not os.path.isfile(path_str):
        return None
    try:
        with np.load(path_str, allow_pickle=False) as data:
            if "azimuths_deg" not in data or "hrir_left" not in data or "hrir_right" not in data:
                return None
            az = np.asarray(data["azimuths_deg"], dtype=np.float64)
            left = np.asarray(data["hrir_left"], dtype=np.float32)
            right = np.asarray(data["hrir_right"], dtype=np.float32)
            src_sr = int(np.asarray(data["sample_rate"]).reshape(-1)[0]) if "sample_rate" in data else int(target_sr)
            elev = np.asarray(data["elevations_deg"], dtype=np.float64) if "elevations_deg" in data else None
            ref_dist = (
                float(np.asarray(data["reference_distance_m"]).reshape(-1)[0])
                if "reference_distance_m" in data
                else 1.2
            )
            meta: dict[str, Any] = {}
            if "source_metadata" in data:
                raw_meta = str(data["source_metadata"].item())
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        meta = parsed
                except ValueError:
                    meta = {"raw": raw_meta}
    except Exception:
        return None

    if src_sr != target_sr:
        if left.ndim == 3:
            left = np.stack(
                [
                    np.stack([resample_audio(row, src_sr, target_sr) for row in plane], axis=0)
                    for plane in left
                ],
                axis=0,
            )
            right = np.stack(
                [
                    np.stack([resample_audio(row, src_sr, target_sr) for row in plane], axis=0)
                    for plane in right
                ],
                axis=0,
            )
        else:
            left = np.stack([resample_audio(row, src_sr, target_sr) for row in left], axis=0)
            right = np.stack([resample_audio(row, src_sr, target_sr) for row in right], axis=0)

    onset, gains = _compute_hrtf_calibration(left, right, az, elev)
    return SofaHrtfSet(
        azimuths_deg=az,
        hrir_left=left.astype(np.float32),
        hrir_right=right.astype(np.float32),
        sample_rate=int(target_sr),
        source_path=path_str,
        elevations_deg=elev,
        reference_distance_m=ref_dist,
        source_kind=source_kind,
        onset_delay_samples=onset,
        lr_balance_gains=gains,
        metadata=meta,
    )


_BUILTIN_KU100_CACHE: dict[int, SofaHrtfSet | None] = {}


def get_builtin_ku100_asset_path() -> Path:
    """Return absolute path to the bundled Apache-2.0 SADIE II Neumann KU100 3D HRIR asset."""
    return Path(__file__).resolve().parents[1] / BUILTIN_KU100_ASSET_REL


def load_builtin_ku100_hrtf(target_sr: int = 48000) -> SofaHrtfSet | None:
    """Load (and cache in memory) the bundled Apache-2.0 SADIE II Neumann KU100 3D HRIR."""
    sr = int(target_sr)
    if sr in _BUILTIN_KU100_CACHE:
        return _BUILTIN_KU100_CACHE[sr]
    asset_path = get_builtin_ku100_asset_path()
    loaded = load_npz_hrtf(asset_path, sr, source_kind="builtin_ku100")
    _BUILTIN_KU100_CACHE[sr] = loaded
    return loaded


def _rigid_sphere_surface_psi(
    freqs_hz: np.ndarray,
    dist_m: np.ndarray,
    cos_theta: np.ndarray,
    *,
    head_radius_m: float = HEAD_RADIUS_M,
    max_order: int = 48,
) -> np.ndarray:
    """Normalized rigid-sphere surface pressure transfer function Psi(mu, rho, theta).

    Clean-room pure-NumPy implementation of Duda & Martens (1998) Eq. (5) using
    unconditionally stable spherical Hankel ratio recurrence (q_m = h_m / h_{m-1})
    with zero overflow/underflow across all audio frequencies and near-field ranges.

    Args:
        freqs_hz: shape `(K,)` frequency grid in Hz.
        dist_m: shape `(F,)` distance from head in meters (supports 0.05m..3.0m).
        cos_theta: shape `(F,)` cosine of angle between source vector and ear normal.

    Returns:
        Complex128 array of shape `(F, K)`.
    """
    a = float(head_radius_m)
    dist = np.clip(np.asarray(dist_m, dtype=np.float64), 0.03, 10.0)
    cos_t = np.clip(np.asarray(cos_theta, dtype=np.float64), -1.0, 1.0)
    # Smooth effective center distance strictly > a so 0.05m stays physically outside ear surface
    rho = np.sqrt(dist * dist + a * a) / a  # (F,)
    mu = 2.0 * math.pi * np.asarray(freqs_hz, dtype=np.float64) * a / SPEED_OF_SOUND_MPS  # (K,)

    f_cnt = cos_t.shape[0]
    k_cnt = mu.shape[0]
    psi = np.zeros((f_cnt, k_cnt), dtype=np.complex128)

    dc_mask = mu < 1e-6
    ac_mask = ~dc_mask

    # Exact static (DC) limit as mu -> 0
    if np.any(dc_mask):
        p_prev = np.ones(f_cnt, dtype=np.float64)
        p_curr = cos_t.copy()
        s_dc = (1.0 / rho) + 1.5 * p_curr / (rho * rho)
        rho_pow = rho * rho
        for m in range(2, max_order + 1):
            p_next = ((2.0 * m - 1.0) * cos_t * p_curr - (m - 1.0) * p_prev) / float(m)
            rho_pow = rho_pow * rho
            term = ((2.0 * m + 1.0) / float(m + 1)) * p_next / rho_pow
            s_dc += term
            p_prev, p_curr = p_curr, p_next
            if float(np.max(np.abs(term))) < 1e-10:
                break
        psi[:, dc_mask] = (rho * s_dc)[:, np.newaxis]

    if np.any(ac_mask):
        mu_ac = mu[ac_mask]  # (K_ac,)
        rho_ac = rho[:, np.newaxis]  # (F, 1)
        x_s = mu_ac[np.newaxis, :]  # (1, K_ac)
        x_r = rho_ac * x_s  # (F, K_ac)

        # m = 0
        h_ratio = (1.0 / rho_ac) * np.exp(-1j * (x_r - x_s))
        hp_over_h = (-1.0 / x_s) - 1j
        p_prev = np.ones((f_cnt, 1), dtype=np.float64)
        acc = (h_ratio / hp_over_h) * p_prev

        # m = 1
        q_s = (1.0 / x_s) + 1j
        q_r = (1.0 / x_r) + 1j
        h_ratio = h_ratio * (q_r / q_s)
        hp_over_h = (1.0 / q_s) - (2.0 / x_s)
        p_curr = cos_t[:, np.newaxis]
        acc = acc + (3.0 * h_ratio / hp_over_h) * p_curr

        for m in range(2, max_order + 1):
            coef = float(2 * m - 1)
            q_s = (coef / x_s) - (1.0 / q_s)
            q_r = (coef / x_r) - (1.0 / q_r)
            h_ratio = h_ratio * (q_r / q_s)
            hp_over_h = (1.0 / q_s) - (float(m + 1) / x_s)
            p_next = (coef * cos_t[:, np.newaxis] * p_curr - float(m - 1) * p_prev) / float(m)
            term = (float(2 * m + 1) * h_ratio / hp_over_h) * p_next
            acc = acc + term
            p_prev, p_curr = p_curr, p_next
            if m >= 12 and float(np.max(np.abs(term))) < 1e-7:
                break

        psi[:, ac_mask] = -(rho_ac / x_s) * np.exp(1j * x_r) * acc

    return psi


def compute_rigid_sphere_dvf(
    azimuth_deg: np.ndarray,
    distance_m: np.ndarray,
    freqs_hz: np.ndarray,
    *,
    elevation_deg: np.ndarray | None = None,
    ref_distance_m: float = 1.2,
    head_radius_m: float = HEAD_RADIUS_M,
    normalize_binaural_level: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Pure-NumPy Rigid-Sphere Distance Variation Function (Kan, Jin & van Schaik 2009).

    Transforms far-field HRIR measurements (at `ref_distance_m`, e.g. 1.2m for
    SADIE II KU100 or 1.4m for MIT KEMAR) into physically accurate near-field
    HRIRs (`0.05m..1.50m`) with authentic close-ear ILD deepening, spherical
    head-shadow diffraction, and near-field ITD parallax shift:

        DVF(r, r_0, az, el, f) = Psi_sphere(r, theta_ear, f) / Psi_sphere(r_0, theta_ear, f)

    At `distance_m == ref_distance_m`, returns exact `(1+0j, 1+0j)` identity.
    """
    az = np.asarray(azimuth_deg, dtype=np.float64).reshape(-1)
    dist = np.clip(np.asarray(distance_m, dtype=np.float64).reshape(-1), 0.05, 3.0)
    if elevation_deg is None:
        el = np.zeros_like(az)
    else:
        el = np.clip(np.asarray(elevation_deg, dtype=np.float64).reshape(-1), -90.0, 90.0)
    freqs = np.asarray(freqs_hz, dtype=np.float64).reshape(-1)

    n_frames = az.shape[0]
    if dist.shape[0] == 1 and n_frames > 1:
        dist = np.full(n_frames, float(dist[0]), dtype=np.float64)
    if el.shape[0] == 1 and n_frames > 1:
        el = np.full(n_frames, float(el[0]), dtype=np.float64)

    # Fast path: static trajectory (all frames identical) or decimated control-point sweep
    is_static = (
        n_frames > 1
        and float(np.ptp(az)) < 1e-4
        and float(np.ptp(dist)) < 1e-4
        and float(np.ptp(el)) < 1e-4
    )
    if is_static:
        dvf_l_1, dvf_r_1 = compute_rigid_sphere_dvf(
            az[:1],
            dist[:1],
            freqs,
            elevation_deg=el[:1],
            ref_distance_m=ref_distance_m,
            head_radius_m=head_radius_m,
            normalize_binaural_level=normalize_binaural_level,
        )
        return np.repeat(dvf_l_1, n_frames, axis=0), np.repeat(dvf_r_1, n_frames, axis=0)

    if n_frames > 32:
        ctrl_idx = np.linspace(0, n_frames - 1, 24)
        ctrl_az = np.interp(ctrl_idx, np.arange(n_frames), az)
        ctrl_dist = np.interp(ctrl_idx, np.arange(n_frames), dist)
        ctrl_el = np.interp(ctrl_idx, np.arange(n_frames), el)
        c_l, c_r = compute_rigid_sphere_dvf(
            ctrl_az,
            ctrl_dist,
            freqs,
            elevation_deg=ctrl_el,
            ref_distance_m=ref_distance_m,
            head_radius_m=head_radius_m,
            normalize_binaural_level=normalize_binaural_level,
        )
        # Smooth complex interpolation across frame axis
        t_all = np.arange(n_frames, dtype=np.float64)
        idx_hi = np.clip(np.searchsorted(ctrl_idx, t_all, side="right"), 1, ctrl_idx.shape[0] - 1)
        idx_lo = idx_hi - 1
        w = ((t_all - ctrl_idx[idx_lo]) / np.maximum(ctrl_idx[idx_hi] - ctrl_idx[idx_lo], 1e-9))[:, np.newaxis]
        dvf_l = (1.0 - w) * c_l[idx_lo] + w * c_l[idx_hi]
        dvf_r = (1.0 - w) * c_r[idx_lo] + w * c_r[idx_hi]
        return dvf_l, dvf_r

    az_rad = np.deg2rad(az)
    el_rad = np.deg2rad(el)
    # Ear normals: Left ear at (-1, 0, 0), Right ear at (+1, 0, 0); Source x = cos(el)*sin(az)
    cos_theta_l = -np.cos(el_rad) * np.sin(az_rad)
    cos_theta_r = np.cos(el_rad) * np.sin(az_rad)

    ref_arr = np.full(n_frames, max(0.30, float(ref_distance_m)), dtype=np.float64)

    psi_l_near = _rigid_sphere_surface_psi(freqs, dist, cos_theta_l, head_radius_m=head_radius_m)
    psi_r_near = _rigid_sphere_surface_psi(freqs, dist, cos_theta_r, head_radius_m=head_radius_m)
    psi_l_ref = _rigid_sphere_surface_psi(freqs, ref_arr, cos_theta_l, head_radius_m=head_radius_m)
    psi_r_ref = _rigid_sphere_surface_psi(freqs, ref_arr, cos_theta_r, head_radius_m=head_radius_m)

    eps = 1e-9
    dvf_l = psi_l_near / np.where(np.abs(psi_l_ref) < eps, eps, psi_l_ref)
    dvf_r = psi_r_near / np.where(np.abs(psi_r_ref) < eps, eps, psi_r_ref)

    # Guard against extreme narrow nulls while preserving full physical ILD (> 30 dB)
    mag_l = np.abs(dvf_l)
    mag_r = np.abs(dvf_r)
    dvf_l = np.where(mag_l > 8.0, dvf_l * (8.0 / np.maximum(mag_l, eps)), dvf_l)
    dvf_r = np.where(mag_r > 8.0, dvf_r * (8.0 / np.maximum(mag_r, eps)), dvf_r)

    if normalize_binaural_level:
        # Normalize average midband (300-3500 Hz) binaural RMS power per frame
        # so panning & close distance keep comfortable studio loudness while
        # preserving 100% of the exact L/R ILD ratio & spectral shape.
        mid_mask = (freqs >= 300.0) & (freqs <= 3500.0)
        if not np.any(mid_mask):
            mid_mask = np.ones_like(freqs, dtype=bool)
        p_l = np.mean(np.abs(dvf_l[:, mid_mask]) ** 2, axis=1)
        p_r = np.mean(np.abs(dvf_r[:, mid_mask]) ** 2, axis=1)
        binaural_rms = np.sqrt(0.5 * (p_l + p_r) + 1e-12)[:, np.newaxis]
        dvf_l = dvf_l / binaural_rms
        dvf_r = dvf_r / binaural_rms

    return dvf_l, dvf_r


def compute_analytical_nearfield_hrtf(
    azimuth_deg: np.ndarray,
    distance_m: np.ndarray,
    freqs_hz: np.ndarray,
    proximity_warmth_db: float = 3.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized Duda-Martens + Brungart-Rabinowitz near-field HRTF spectra.

    Coordinate convention:
    - azimuth_deg < 0: LEFT ear (stronger/earlier in Left channel)
    - azimuth_deg > 0: RIGHT ear (stronger/earlier in Right channel)
    - distance_m in [0.05, 1.50] meters (smoothly bounded around head radius)
    """
    az = np.clip(np.asarray(azimuth_deg, dtype=np.float64), -180.0, 180.0)
    dist = np.clip(np.asarray(distance_m, dtype=np.float64), 0.05, 1.50)
    f = np.asarray(freqs_hz, dtype=np.float64)[np.newaxis, :]  # (1, K)

    # Fold azimuth smoothly for spherical symmetry if behind head
    az_hemi = np.where(az > 90.0, 180.0 - az, np.where(az < -90.0, -180.0 - az, az))
    theta = np.deg2rad(az_hemi)
    abs_theta = np.abs(theta)

    # Effective head-center distance stays strictly > HEAD_RADIUS_M even at 0.05m
    eff_dist = np.sqrt(dist * dist + (0.65 * HEAD_RADIUS_M) ** 2)
    src_x = eff_dist * np.sin(theta)
    src_y = eff_dist * np.cos(theta)
    r_left = np.sqrt((src_x + HEAD_RADIUS_M) ** 2 + src_y * src_y)
    r_right = np.sqrt((src_x - HEAD_RADIUS_M) ** 2 + src_y * src_y)

    # 1. Woodworth-Schlosberg spherical-head ITD blended with near-field path delta
    itd_spherical = (HEAD_RADIUS_M / SPEED_OF_SOUND_MPS) * (np.sin(abs_theta) + abs_theta)
    itd_nearfield = np.abs(r_right - r_left) / SPEED_OF_SOUND_MPS
    near_blend = np.clip((0.50 - dist) / 0.35, 0.0, 1.0)
    itd_sec = ((1.0 - 0.35 * near_blend) * itd_spherical + 0.35 * near_blend * itd_nearfield)[:, np.newaxis]

    delay_left = np.where(theta[:, np.newaxis] > 0.0, itd_sec, 0.0)
    delay_right = np.where(theta[:, np.newaxis] < 0.0, itd_sec, 0.0)

    phase_left = np.exp(-1j * 2.0 * math.pi * f * delay_left)
    phase_right = np.exp(-1j * 2.0 * math.pi * f * delay_right)

    # 2. Near-field DVF ear-distance gain (Brungart & Rabinowitz 1999)
    inv_l = np.power(REF_DISTANCE_M / np.maximum(r_left, 0.04), 0.85)
    inv_r = np.power(REF_DISTANCE_M / np.maximum(r_right, 0.04), 0.85)
    rms_pair = np.sqrt(0.5 * (inv_l * inv_l + inv_r * inv_r))
    dvf_l = (inv_l / np.maximum(rms_pair, 1e-6))[:, np.newaxis]
    dvf_r = (inv_r / np.maximum(rms_pair, 1e-6))[:, np.newaxis]

    # 3. Duda & Martens (1998) frequency-dependent spherical head shadow ILD
    shadow_hf_shape = (f * f) / (f * f + 1150.0 * 1150.0)
    contra_l = np.clip(np.sin(np.maximum(theta, 0.0)), 0.0, 1.0)[:, np.newaxis]
    contra_r = np.clip(np.sin(np.maximum(-theta, 0.0)), 0.0, 1.0)[:, np.newaxis]
    ipsi_l = np.clip(np.sin(np.maximum(-theta, 0.0)), 0.0, 1.0)[:, np.newaxis]
    ipsi_r = np.clip(np.sin(np.maximum(theta, 0.0)), 0.0, 1.0)[:, np.newaxis]

    shadow_db_l = -11.5 * contra_l * shadow_hf_shape + 1.5 * ipsi_l * shadow_hf_shape
    shadow_db_r = -11.5 * contra_r * shadow_hf_shape + 1.5 * ipsi_r * shadow_hf_shape

    # 4. Near-field proximity warmth (low shelf around 230 Hz scaling as dist -> 0.15m)
    prox_factor = np.clip((0.75 - dist) / 0.60, 0.0, 1.0)[:, np.newaxis]
    low_shelf_shape = 1.0 / (1.0 + np.power(f / 230.0, 2.0))
    prox_db = float(proximity_warmth_db) * prox_factor * low_shelf_shape

    # 5. Subtle far-field air absorption roll-off above 8.5 kHz as dist -> 1.5m
    air_factor = np.clip((dist - 0.30) / 1.20, 0.0, 1.0)[:, np.newaxis]
    air_db = -3.0 * air_factor * np.clip((f - 8500.0) / 8000.0, 0.0, 1.0)

    # 6. Pinna concha presence (+2.0 dB @ 3.2 kHz) and directional pinna notch (~7.8 kHz)
    concha_db = 2.0 * np.exp(-0.5 * ((f - 3200.0) / 850.0) ** 2)
    notch_freq_l = 7700.0 + 450.0 * ipsi_l - 300.0 * contra_l
    notch_freq_r = 7700.0 + 450.0 * ipsi_r - 300.0 * contra_r
    notch_db_l = -4.2 * np.exp(-0.5 * ((f - notch_freq_l) / 700.0) ** 2)
    notch_db_r = -4.2 * np.exp(-0.5 * ((f - notch_freq_r) / 700.0) ** 2)

    mag_l = dvf_l * np.power(10.0, (shadow_db_l + prox_db + air_db + concha_db + notch_db_l) / 20.0)
    mag_r = dvf_r * np.power(10.0, (shadow_db_r + prox_db + air_db + concha_db + notch_db_r) / 20.0)

    h_l = mag_l * phase_left
    h_r = mag_r * phase_right
    return h_l, h_r


def _interpolate_hrir_table(
    sofa: SofaHrtfSet,
    azimuth_deg: np.ndarray,
    elevation_deg: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate 2D (azimuth) or 3D (elevation + circular azimuth) HRIR table."""
    # Wrap azimuth cleanly into [-180, 180)
    az = ((np.asarray(azimuth_deg, dtype=np.float64) + 180.0) % 360.0) - 180.0
    az_grid = sofa.azimuths_deg
    n_az = az_grid.shape[0]

    # Support circular wrap-around when grid spans ~360 deg (e.g. [-180..+175])
    is_full_circle = n_az >= 8 and float(az_grid[-1] - az_grid[0]) >= 300.0
    if is_full_circle:
        ext_az = np.concatenate([az_grid, [az_grid[0] + 360.0]])
        az_query = np.where(az < az_grid[0], az + 360.0, az)
        idx_hi = np.searchsorted(ext_az, az_query, side="right")
        idx_hi = np.clip(idx_hi, 1, n_az)
        idx_lo = idx_hi - 1
        az_lo = ext_az[idx_lo]
        az_hi = ext_az[idx_hi]
        w_az = np.clip((az_query - az_lo) / np.maximum(az_hi - az_lo, 1e-6), 0.0, 1.0)
        idx_hi_mod = idx_hi % n_az
    else:
        az_clamped = np.clip(az, float(az_grid[0]), float(az_grid[-1]))
        idx_hi = np.clip(np.searchsorted(az_grid, az_clamped, side="right"), 1, n_az - 1)
        idx_lo = idx_hi - 1
        az_lo = az_grid[idx_lo]
        az_hi = az_grid[idx_hi]
        w_az = np.clip((az_clamped - az_lo) / np.maximum(az_hi - az_lo, 1e-6), 0.0, 1.0)
        idx_hi_mod = idx_hi

    if sofa.hrir_left.ndim == 3 and sofa.elevations_deg is not None and sofa.elevations_deg.shape[0] >= 2:
        el_grid = sofa.elevations_deg
        if elevation_deg is None:
            el = np.zeros_like(az)
        else:
            el = np.asarray(elevation_deg, dtype=np.float64)
        el_clamped = np.clip(el, float(el_grid[0]), float(el_grid[-1]))
        e_hi = np.clip(np.searchsorted(el_grid, el_clamped, side="right"), 1, el_grid.shape[0] - 1)
        e_lo = e_hi - 1
        w_el = np.clip(
            (el_clamped - el_grid[e_lo]) / np.maximum(el_grid[e_hi] - el_grid[e_lo], 1e-6),
            0.0,
            1.0,
        )[:, np.newaxis]
        w_az_col = w_az[:, np.newaxis]

        l_00 = sofa.hrir_left[e_lo, idx_lo].astype(np.float64)
        l_01 = sofa.hrir_left[e_lo, idx_hi_mod].astype(np.float64)
        l_10 = sofa.hrir_left[e_hi, idx_lo].astype(np.float64)
        l_11 = sofa.hrir_left[e_hi, idx_hi_mod].astype(np.float64)
        ir_l = (1.0 - w_el) * ((1.0 - w_az_col) * l_00 + w_az_col * l_01) + w_el * (
            (1.0 - w_az_col) * l_10 + w_az_col * l_11
        )

        r_00 = sofa.hrir_right[e_lo, idx_lo].astype(np.float64)
        r_01 = sofa.hrir_right[e_lo, idx_hi_mod].astype(np.float64)
        r_10 = sofa.hrir_right[e_hi, idx_lo].astype(np.float64)
        r_11 = sofa.hrir_right[e_hi, idx_hi_mod].astype(np.float64)
        ir_r = (1.0 - w_el) * ((1.0 - w_az_col) * r_00 + w_az_col * r_01) + w_el * (
            (1.0 - w_az_col) * r_10 + w_az_col * r_11
        )
    else:
        w_az_col = w_az[:, np.newaxis]
        tbl_l = sofa.hrir_left[0] if sofa.hrir_left.ndim == 3 else sofa.hrir_left
        tbl_r = sofa.hrir_right[0] if sofa.hrir_right.ndim == 3 else sofa.hrir_right
        ir_l = (1.0 - w_az_col) * tbl_l[idx_lo].astype(np.float64) + w_az_col * tbl_l[idx_hi_mod].astype(np.float64)
        ir_r = (1.0 - w_az_col) * tbl_r[idx_lo].astype(np.float64) + w_az_col * tbl_r[idx_hi_mod].astype(np.float64)

    gain_l, gain_r = sofa.lr_balance_gains
    return ir_l * float(gain_l), ir_r * float(gain_r)


def _compute_sofa_frame_spectra(
    sofa: SofaHrtfSet,
    azimuth_deg: np.ndarray,
    distance_m: np.ndarray,
    n_fft: int,
    proximity_warmth_db: float,
    *,
    elevation_deg: np.ndarray | None = None,
    apply_dvf: bool = True,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Interpolate KU100 / custom .sofa HRIRs + Kan-Jin-van Schaik Rigid-Sphere DVF."""
    az = np.asarray(azimuth_deg, dtype=np.float64)
    dist = np.clip(np.asarray(distance_m, dtype=np.float64), 0.05, 3.0)
    el = np.zeros_like(az) if elevation_deg is None else np.clip(np.asarray(elevation_deg, dtype=np.float64), -90.0, 90.0)

    ir_l, ir_r = _interpolate_hrir_table(sofa, az, el)

    max_ir = min(ir_l.shape[1], n_fft // 2)
    h_l = np.fft.rfft(ir_l[:, :max_ir], n=n_fft, axis=1)
    h_r = np.fft.rfft(ir_r[:, :max_ir], n=n_fft, axis=1)

    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sofa.sample_rate))

    # Ensure sufficient causal pre-delay headroom before applying zero-phase proximity warmth & DVF
    extra_pre_delay = max(0, 48 - int(sofa.onset_delay_samples))
    total_pre_delay = int(sofa.onset_delay_samples) + extra_pre_delay
    if extra_pre_delay > 0:
        pre_phase = np.exp(
            -1j * 2.0 * math.pi * freqs * (extra_pre_delay / float(sofa.sample_rate))
        )[np.newaxis, :]
        h_l = h_l * pre_phase
        h_r = h_r * pre_phase

    # Apply true Rigid-Sphere Distance Variation Function (Kan, Jin & van Schaik 2009)
    if apply_dvf:
        dvf_l, dvf_r = compute_rigid_sphere_dvf(
            az,
            dist,
            freqs,
            elevation_deg=el,
            ref_distance_m=sofa.reference_distance_m,
            normalize_binaural_level=True,
        )
        h_l = h_l * dvf_l
        h_r = h_r * dvf_r

    # Apply intimate near-field proximity warmth (230 Hz low-shelf scaling as dist -> 0.15m)
    if abs(float(proximity_warmth_db)) > 1e-6:
        f_row = freqs[np.newaxis, :]
        prox_factor = np.clip((0.75 - dist) / 0.60, 0.0, 1.0)[:, np.newaxis]
        low_shelf = 1.0 / (1.0 + np.power(f_row / 230.0, 2.0))
        warmth = np.power(10.0, (float(proximity_warmth_db) * prox_factor * low_shelf) / 20.0)
        h_l = h_l * warmth
        h_r = h_r * warmth

    # Smooth time-domain truncation window (<= 448 taps inside n_fft=1024 -> zero circular wrap!)
    hrir_trunc = min(448, n_fft // 2)
    ir_out_l = np.fft.irfft(h_l, n=n_fft, axis=1)[:, :hrir_trunc]
    ir_out_r = np.fft.irfft(h_r, n=n_fft, axis=1)[:, :hrir_trunc]
    win_ir = np.ones(hrir_trunc, dtype=np.float64)
    onset_n = min(16, hrir_trunc // 8)
    taper_n = min(48, hrir_trunc // 4)
    if onset_n > 1:
        win_ir[:onset_n] = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, onset_n)))
    if taper_n > 1:
        win_ir[-taper_n:] = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, taper_n)))
    ir_out_l *= win_ir[np.newaxis, :]
    ir_out_r *= win_ir[np.newaxis, :]

    return (
        np.fft.rfft(ir_out_l, n=n_fft, axis=1),
        np.fft.rfft(ir_out_r, n=n_fft, axis=1),
        total_pre_delay,
    )


class BinauralSpatializer:
    """Continuous 3D near-field binaural processor for ASMR segments and foley.

    HRTF priority cascade:
      1. User custom `.sofa` (`config.custom_sofa_path`, via sofar/pysofaconventions/h5py/netCDF4)
      2. Built-in Apache-2.0 SADIE II Neumann KU100 3D 48 kHz lossless float32 `.npz` (DEFAULT)
      3. Analytical Duda-Martens + Brungart-Rabinowitz causal HRIR fallback
    """

    def __init__(
        self,
        config: BinauralConfig | None = None,
        on_event: EventCallback | None = None,
        *,
        use_builtin_ku100: bool = True,
    ) -> None:
        self.config = config or BinauralConfig()
        self._on_event = on_event
        self._sofa: SofaHrtfSet | None = None
        self._custom_sofa_loaded: bool = False
        self._hrtf_backend: str = "analytical"

        hrtf_mode = str(getattr(self.config, "hrtf_mode", "auto_ku100") or "auto_ku100").strip().lower()
        allow_custom = hrtf_mode in ("auto_ku100", "custom_sofa")
        allow_builtin = use_builtin_ku100 and hrtf_mode in ("auto_ku100", "builtin_ku100", "custom_sofa")

        # Tier 1: User custom .sofa
        if allow_custom and self.config.custom_sofa_path:
            custom = load_sofa_hrtf(
                self.config.custom_sofa_path,
                self.config.sample_rate,
                on_event=self._on_event,
            )
            if custom is not None:
                self._sofa = custom
                self._custom_sofa_loaded = True
                self._hrtf_backend = "custom_sofa"
        elif hrtf_mode == "custom_sofa" and not self.config.custom_sofa_path:
            if self._on_event is not None:
                self._on_event("binaural.sofa_fallback", {"reason": "empty_custom_sofa_path"})

        # Tier 2: Built-in Apache-2.0 SADIE II Neumann KU100 3D .npz
        if self._sofa is None and allow_builtin:
            ku100 = load_builtin_ku100_hrtf(self.config.sample_rate)
            if ku100 is not None:
                self._sofa = ku100
                self._hrtf_backend = "builtin_ku100"

    @property
    def using_custom_sofa(self) -> bool:
        """True only when a user-specified custom .sofa file loaded successfully."""
        return self._custom_sofa_loaded

    @property
    def using_builtin_ku100(self) -> bool:
        """True when active backend is the bundled Apache-2.0 SADIE II Neumann KU100 3D core."""
        return self._hrtf_backend == "builtin_ku100"

    @property
    def hrtf_backend(self) -> str:
        """Active HRTF backend: `'custom_sofa' | 'builtin_ku100' | 'analytical'`."""
        return self._hrtf_backend

    def process_segment(
        self,
        mono_audio: np.ndarray,
        input_sr: int,
        segment: AsmrSegment,
        global_voice_gain_db: float = 0.0,
        *,
        normalize_segment_rms: bool = True,
    ) -> np.ndarray:
        """Condition, level, and spatialize one mono segment to (N, 2) float32 stereo."""
        sr = self.config.sample_rate
        mono = ensure_mono(mono_audio)
        if mono.size == 0:
            return np.zeros((0, 2), dtype=np.float32)

        if input_sr != sr:
            mono = resample_audio(mono, input_sr, sr)

        # Stage 1: Clean rumble removal, 6.8 kHz dynamic de-esser, breath softening
        mono = apply_highpass_fft(mono, sr, cutoff_hz=75.0)
        if self.config.deesser_strength > 1e-4:
            mono = apply_dynamic_deesser(mono, sr, strength=self.config.deesser_strength)
        mono = apply_breath_softening(mono, sr, amount=self.config.breath_softening)

        # Stage 1b: Velvet whisper finishing EQ (silky -3.5 dB @ 8.5 kHz + +1.5 dB @ 320 Hz)
        voice_style = str(getattr(segment, "voice_style", "normal") or "normal").strip().lower()
        if voice_style in ("whisper", "soft_breath"):
            mono = apply_velvet_whisper_eq(mono, sr)

        # Stage 1c: Constant-scalar active-speech RMS leveling per segment
        if normalize_segment_rms:
            target_rms_db = VOICE_STYLE_TARGET_RMS_DB.get(voice_style, -19.5)
            mono = calibrate_segment_active_rms(
                mono,
                sr,
                target_rms_db=target_rms_db,
                max_boost_db=9.0,
                max_cut_db=9.0,
            )

        # Apply explicit per-segment + global gain overrides
        total_gain_db = float(segment.voice_gain_db) + float(global_voice_gain_db)
        if abs(total_gain_db) > 1e-4:
            mono = mono * float(10.0 ** (total_gain_db / 20.0))

        # Stage 2: Continuous 3D near-field binaural convolution or centered stereo
        if not self.config.enabled:
            stereo = np.stack([mono, mono], axis=1) * 0.70710678
            return apply_stereo_peak_limiter(stereo, sample_rate=sr)

        pan_start = float(segment.pan_start_deg) * self.config.pan_width_scale
        pan_end = float(segment.pan_end_deg) * self.config.pan_width_scale
        raw_seg_el = float(getattr(segment, "elevation_deg", 0.0) or 0.0)
        default_el = float(getattr(self.config, "default_elevation_deg", 0.0) or 0.0)
        elevation_deg = raw_seg_el if abs(raw_seg_el) > 1e-6 else default_el
        seg_dist_end = getattr(segment, "distance_end_m", None)
        distance_end_m = float(seg_dist_end) if seg_dist_end is not None else float(segment.distance_m)
        stereo = self.render_trajectory(
            mono,
            pan_start_deg=pan_start,
            pan_end_deg=pan_end,
            distance_start_m=segment.distance_m,
            distance_end_m=distance_end_m,
            elevation_start_deg=elevation_deg,
            elevation_end_deg=elevation_deg,
        )
        return apply_stereo_peak_limiter(stereo, sample_rate=sr)

    def render_trajectory(
        self,
        mono: np.ndarray,
        *,
        pan_start_deg: float,
        pan_end_deg: float,
        distance_start_m: float = 0.28,
        distance_end_m: float | None = None,
        elevation_start_deg: float = 0.0,
        elevation_end_deg: float | None = None,
    ) -> np.ndarray:
        """Smooth 50% Hann COLA overlap-add continuous 3D spatial convolution."""
        x = ensure_mono(mono).astype(np.float64)
        n = x.shape[0]
        if n == 0:
            return np.zeros((0, 2), dtype=np.float32)

        sr = self.config.sample_rate
        dist_end = distance_start_m if distance_end_m is None else distance_end_m
        el_end = elevation_start_deg if elevation_end_deg is None else elevation_end_deg

        win_len = 512
        hop = 256
        n_fft = 1024  # win_len(512) + hrir_tail(<=448) -> zero circular wrap!
        hrir_trunc = 192
        window = np.hanning(win_len + 1)[:-1].astype(np.float64)

        pad_left = hop
        pad_right = win_len + hop
        padded = np.pad(x, (pad_left, pad_right), mode="constant")
        n_frames = 1 + (padded.shape[0] - win_len) // hop
        stride = padded.strides[0]
        frames = np.lib.stride_tricks.as_strided(
            padded,
            shape=(n_frames, win_len),
            strides=(hop * stride, stride),
        )
        windowed = frames * window[np.newaxis, :]
        x_spec = np.fft.rfft(windowed, n=n_fft, axis=1)

        # Smoothstep trajectory across frames for silky cinematic 3D motion
        t_norm = np.linspace(0.0, 1.0, n_frames, dtype=np.float64)
        smooth_t = t_norm * t_norm * (3.0 - 2.0 * t_norm)
        az_curve = pan_start_deg + (pan_end_deg - pan_start_deg) * smooth_t
        dist_curve = distance_start_m + (dist_end - distance_start_m) * smooth_t
        el_curve = elevation_start_deg + (el_end - elevation_start_deg) * smooth_t

        freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))
        causal_pre_delay = 0
        if self._sofa is not None:
            h_l, h_r, causal_pre_delay = _compute_sofa_frame_spectra(
                self._sofa,
                az_curve,
                dist_curve,
                n_fft=n_fft,
                proximity_warmth_db=self.config.proximity_warmth_db,
                elevation_deg=el_curve,
                apply_dvf=bool(getattr(self.config, "enable_nearfield_dvf", True)),
            )
        else:
            causal_pre_delay = 48
            h_l, h_r = compute_analytical_nearfield_hrtf(
                az_curve,
                dist_curve,
                freqs,
                proximity_warmth_db=self.config.proximity_warmth_db,
            )
            pre_phase = np.exp(
                -1j * 2.0 * math.pi * freqs * (causal_pre_delay / float(sr))
            )[np.newaxis, :]
            ir_l = np.fft.irfft(h_l * pre_phase, n=n_fft, axis=1)[:, :hrir_trunc]
            ir_r = np.fft.irfft(h_r * pre_phase, n=n_fft, axis=1)[:, :hrir_trunc]
            win_ir = np.ones(hrir_trunc, dtype=np.float64)
            onset_n = 16
            taper_n = 32
            win_ir[:onset_n] = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, onset_n)))
            win_ir[-taper_n:] = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, taper_n)))
            ir_l *= win_ir[np.newaxis, :]
            ir_r *= win_ir[np.newaxis, :]
            h_l = np.fft.rfft(ir_l, n=n_fft, axis=1)
            h_r = np.fft.rfft(ir_r, n=n_fft, axis=1)

        y_l_frames = np.fft.irfft(x_spec * h_l, n=n_fft, axis=1)
        y_r_frames = np.fft.irfft(x_spec * h_r, n=n_fft, axis=1)

        out_len = padded.shape[0] + n_fft + causal_pre_delay
        out_l = np.zeros(out_len, dtype=np.float64)
        out_r = np.zeros(out_len, dtype=np.float64)
        for i in range(n_frames):
            s = i * hop
            out_l[s : s + n_fft] += y_l_frames[i]
            out_r[s : s + n_fft] += y_r_frames[i]

        extract_start = pad_left + causal_pre_delay
        stereo = np.stack(
            [
                out_l[extract_start : extract_start + n],
                out_r[extract_start : extract_start + n],
            ],
            axis=1,
        )
        return sanitize_audio(stereo)

    def process_spatial_track(
        self,
        audio: np.ndarray,
        sample_rate: int,
        spatial_mode: str = "hrtf_mono",
        pan_start_deg: float = 0.0,
        pan_end_deg: float | None = None,
        distance_start_m: float = 0.28,
        distance_end_m: float | None = None,
        mirror_ears: bool = False,
        *,
        elevation_start_deg: float = 0.0,
        elevation_end_deg: float | None = None,
        gain_db: float = 0.0,
        stereo_width: float = 1.0,
        stereo_balance: float = 0.0,
        fade_in_ms: float = 0.0,
        fade_out_ms: float = 0.0,
        apply_limiter: bool = True,
    ) -> np.ndarray:
        """Process audio in native binaural passthrough, stereo bed, or 3D HRTF mode.

        Modes:
        - `"passthrough_binaural"`: Preserves native stereo / KU100 binaural recordings
          untouched (NEVER mono-downmixes or double-HRTFs), with optional exact L/R
          `mirror_ears` swap and clean gain/fades.
        - `"stereo_bed"`: Preserves natural stereo width with optional gentle M/S
          width scaling (`stereo_width`), constant-power balance (`stereo_balance`),
          and optional `mirror_ears`.
        - `"hrtf_mono"`: Full continuous 3D KU100/SOFA + Rigid-Sphere DVF trajectory
          spatialization (`pan_start_deg -> pan_end_deg`, `distance_start_m -> distance_end_m`,
          `elevation_start_deg -> elevation_end_deg`).
        """
        mode = str(spatial_mode or "hrtf_mono").strip().lower()
        if mode not in SPATIAL_MODES:
            raise ValueError(
                f"Unknown spatial_mode {spatial_mode!r}; expected one of {SPATIAL_MODES}"
            )

        arr = sanitize_audio(audio)
        if arr.size == 0:
            return np.zeros((0, 2), dtype=np.float32)

        target_sr = self.config.sample_rate
        src_sr = int(sample_rate)

        if mode == "passthrough_binaural":
            stereo = ensure_stereo(arr)
            if src_sr != target_sr:
                stereo = resample_audio(stereo, src_sr, target_sr)
            out = stereo.astype(np.float64, copy=True)
            if mirror_ears:
                out = out[:, [1, 0]].copy()

        elif mode == "stereo_bed":
            stereo = ensure_stereo(arr)
            if src_sr != target_sr:
                stereo = resample_audio(stereo, src_sr, target_sr)
            out = stereo.astype(np.float64, copy=True)
            if mirror_ears:
                out = out[:, [1, 0]].copy()
            width = max(0.0, min(1.5, float(stereo_width)))
            if abs(width - 1.0) > 1e-5:
                mid = 0.5 * (out[:, 0] + out[:, 1])
                side = 0.5 * (out[:, 0] - out[:, 1]) * width
                out[:, 0] = mid + side
                out[:, 1] = mid - side
            bal = max(-1.0, min(1.0, float(stereo_balance)))
            if abs(bal) > 1e-5:
                # Constant-power balance trim (-1 = left, +1 = right)
                theta = (bal + 1.0) * 0.25 * math.pi
                out[:, 0] *= math.sqrt(2.0) * math.cos(theta)
                out[:, 1] *= math.sqrt(2.0) * math.sin(theta)

        else:  # "hrtf_mono"
            mono = ensure_mono(arr)
            if src_sr != target_sr:
                mono = resample_audio(mono, src_sr, target_sr)
            p_end = pan_start_deg if pan_end_deg is None else pan_end_deg
            d_end = distance_start_m if distance_end_m is None else distance_end_m
            e_end = elevation_start_deg if elevation_end_deg is None else elevation_end_deg
            rendered = self.render_trajectory(
                mono,
                pan_start_deg=float(pan_start_deg) * self.config.pan_width_scale,
                pan_end_deg=float(p_end) * self.config.pan_width_scale,
                distance_start_m=float(distance_start_m),
                distance_end_m=float(d_end),
                elevation_start_deg=float(elevation_start_deg),
                elevation_end_deg=float(e_end),
            )
            out = rendered.astype(np.float64, copy=True)
            if mirror_ears:
                out = out[:, [1, 0]].copy()

        if abs(float(gain_db)) > 1e-5:
            out *= float(10.0 ** (float(gain_db) / 20.0))

        if fade_in_ms > 0.0 or fade_out_ms > 0.0:
            out = _apply_raised_cosine_fades(out, target_sr, fade_in_ms=fade_in_ms, fade_out_ms=fade_out_ms)

        result = sanitize_audio(out)
        if apply_limiter and result.shape[0] > 0:
            return apply_stereo_peak_limiter(result, sample_rate=target_sr)
        return result


def process_spatial_track(
    audio: np.ndarray,
    sample_rate: int,
    spatial_mode: str = "hrtf_mono",
    pan_start_deg: float = 0.0,
    pan_end_deg: float | None = None,
    distance_start_m: float = 0.28,
    distance_end_m: float | None = None,
    mirror_ears: bool = False,
    *,
    elevation_start_deg: float = 0.0,
    elevation_end_deg: float | None = None,
    gain_db: float = 0.0,
    stereo_width: float = 1.0,
    stereo_balance: float = 0.0,
    fade_in_ms: float = 0.0,
    fade_out_ms: float = 0.0,
    apply_limiter: bool = True,
    spatializer: BinauralSpatializer | None = None,
    config: BinauralConfig | None = None,
) -> np.ndarray:
    """Module-level convenience wrapper around `BinauralSpatializer.process_spatial_track`."""
    sp = spatializer
    if sp is None:
        cfg = config or BinauralConfig(
            sample_rate=int(sample_rate) if int(sample_rate) in (44100, 48000) else 48000
        )
        sp = BinauralSpatializer(cfg)
    return sp.process_spatial_track(
        audio,
        sample_rate=sample_rate,
        spatial_mode=spatial_mode,
        pan_start_deg=pan_start_deg,
        pan_end_deg=pan_end_deg,
        distance_start_m=distance_start_m,
        distance_end_m=distance_end_m,
        mirror_ears=mirror_ears,
        elevation_start_deg=elevation_start_deg,
        elevation_end_deg=elevation_end_deg,
        gain_db=gain_db,
        stereo_width=stereo_width,
        stereo_balance=stereo_balance,
        fade_in_ms=fade_in_ms,
        fade_out_ms=fade_out_ms,
        apply_limiter=apply_limiter,
    )


def concatenate_segments_with_pauses(
    rendered_segments: list[np.ndarray],
    segments: list[AsmrSegment],
    sample_rate: int,
    crossfade_ms: float = 180.0,
    lead_in_sec: float = 0.35,
    tail_out_sec: float = 0.80,
) -> tuple[np.ndarray, list[SegmentTiming]]:
    """Assemble spatialized segments into a seamless stereo voice track.

    Returns exact sample-accurate SegmentTiming records so subtitles have zero drift.
    """
    if len(rendered_segments) != len(segments):
        raise ValueError("rendered_segments and segments length mismatch")
    if not segments:
        return np.zeros((0, 2), dtype=np.float32), []

    lead_samples = max(0, int(round(lead_in_sec * sample_rate)))
    tail_samples = max(0, int(round(tail_out_sec * sample_rate)))
    xfade_max = max(0, int(round(crossfade_ms * sample_rate / 1000.0)))

    cursor = lead_samples
    timings: list[SegmentTiming] = []
    placements: list[tuple[int, np.ndarray]] = []

    last_idx = len(segments) - 1
    max_end = lead_samples
    for idx, (seg_audio, seg) in enumerate(zip(rendered_segments, segments)):
        audio = sanitize_audio(seg_audio)
        if audio.ndim != 2 or audio.shape[1] != 2:
            raise ValueError(f"Expected stereo audio (N, 2) for segment {seg.index}")
        n_samp = audio.shape[0]
        start_samp = cursor
        end_samp = cursor + n_samp
        max_end = max(max_end, end_samp)
        placements.append((start_samp, audio))
        timings.append(
            SegmentTiming(
                index=seg.index,
                start_sample=start_samp,
                end_sample=end_samp,
                start_sec=start_samp / float(sample_rate),
                end_sec=end_samp / float(sample_rate),
                text_primary=seg.text_subtitle_primary,
                text_secondary=seg.text_subtitle_secondary,
                emotion=seg.emotion,
                pan_start_deg=seg.pan_start_deg,
                pan_end_deg=seg.pan_end_deg,
                distance_m=seg.distance_m,
            )
        )
        pause_samples = max(0, int(round(seg.pause_after_sec * sample_rate)))
        if idx < last_idx and pause_samples == 0 and xfade_max > 0:
            overlap = min(xfade_max, n_samp // 3)
            cursor = end_samp - overlap
        else:
            cursor = end_samp + pause_samples

    total_samples = max(max_end + tail_samples, cursor + tail_samples, lead_samples + tail_samples + 1)
    mix = np.zeros((total_samples, 2), dtype=np.float64)

    for idx, (start_samp, audio) in enumerate(placements):
        n_samp = audio.shape[0]
        if n_samp == 0:
            continue
        chunk = audio.astype(np.float64, copy=True)
        if idx > 0:
            prev_start, prev_audio = placements[idx - 1]
            prev_end = prev_start + prev_audio.shape[0]
            overlap = prev_end - start_samp
            if overlap > 1 and overlap < n_samp:
                theta = np.linspace(0.0, 0.5 * math.pi, overlap, dtype=np.float64)
                fade_in = np.sin(theta)[:, np.newaxis]
                fade_out = np.cos(theta)[:, np.newaxis]
                mix[start_samp : start_samp + overlap] *= fade_out
                chunk[:overlap] *= fade_in
        mix[start_samp : start_samp + n_samp] += chunk

    limited = apply_stereo_peak_limiter(mix.astype(np.float32), sample_rate=sample_rate)
    return limited, timings


__all__ = [
    "BUILTIN_KU100_ASSET_REL",
    "BinauralSpatializer",
    "HEAD_RADIUS_M",
    "MAX_PEAK_LINEAR",
    "REF_DISTANCE_M",
    "SPATIAL_MODES",
    "SPEED_OF_SOUND_MPS",
    "SegmentTiming",
    "SofaHrtfSet",
    "VOICE_STYLE_TARGET_RMS_DB",
    "apply_breath_softening",
    "apply_dynamic_deesser",
    "apply_highpass_fft",
    "apply_stereo_peak_limiter",
    "apply_velvet_whisper_eq",
    "calibrate_segment_active_rms",
    "compute_analytical_nearfield_hrtf",
    "compute_rigid_sphere_dvf",
    "concatenate_segments_with_pauses",
    "ensure_mono",
    "ensure_stereo",
    "get_builtin_ku100_asset_path",
    "load_builtin_ku100_hrtf",
    "load_npz_hrtf",
    "load_sofa_hrtf",
    "measure_active_speech_rms_db",
    "process_spatial_track",
    "resample_audio",
    "sanitize_audio",
]
