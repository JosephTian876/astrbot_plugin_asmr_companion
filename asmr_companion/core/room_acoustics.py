"""Pure-NumPy room acoustics & time-invariant Mid/Side spectral carving for ASMR.

Clean-room spatial acoustics module providing:
1. Static Mid/Side (M/S) Spectral Carving (`apply_static_ms_carve`):
   - Completely constant, time-invariant linear-phase bell dip on Mid ONLY
     (default -2.5 dB @ 2500 Hz, Q = 1.0) + optional gentle 70 Hz Mid HPF
   - Preserves stereo Side energy 100% untouched with ZERO temporal pumping
2. Lightweight 1st/2nd-Order Shoebox Image-Source Method (ISM) Early Reflections
   (`generate_shoebox_rir`, `apply_room_early_reflections`):
   - Deterministic binaural room reflections (24 1st/2nd-order wall images) +
     gentle warm diffuse tail (RT60 ~0.28-0.44 s)
   - Fast chunked overlap-add FFT convolution (`np.fft.rfft`) so close whispers
     and ambient/foley beds sit cohesively inside one believable physical space

Zero AstrBot imports, zero logging/print calls, zero scipy dependency.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .binaural_dsp import HEAD_RADIUS_M, SPEED_OF_SOUND_MPS, sanitize_audio


@dataclass(frozen=True, slots=True)
class RoomAcousticsPreset:
    """Physical shoebox room geometry, wall absorption, and default wet mixes."""

    preset_id: str
    name_zh: str
    name_en: str
    dims_m: tuple[float, float, float]  # (Lx, Ly, Lz) meters
    listener_pos_m: tuple[float, float, float]  # (lx, ly, lz) meters
    wall_absorption: tuple[float, float, float, float, float, float]  # (x0, x1, y0, y1, z0, z1)
    rt60_sec: float
    damping_hz: float
    default_wet_voice: float
    default_wet_ambient: float
    default_wet_foley: float
    seed: int


ROOM_PRESETS: dict[str, RoomAcousticsPreset] = {
    "warm_bedroom": RoomAcousticsPreset(
        preset_id="warm_bedroom",
        name_zh="暖意卧室",
        name_en="Warm Bedroom",
        dims_m=(3.4, 4.2, 2.6),
        listener_pos_m=(1.70, 1.95, 1.15),
        wall_absorption=(0.38, 0.36, 0.42, 0.35, 0.48, 0.34),
        rt60_sec=0.34,
        damping_hz=3800.0,
        default_wet_voice=0.035,
        default_wet_ambient=0.16,
        default_wet_foley=0.15,
        seed=101,
    ),
    "wooden_cabin": RoomAcousticsPreset(
        preset_id="wooden_cabin",
        name_zh="原木小屋",
        name_en="Wooden Cabin",
        dims_m=(4.6, 5.4, 2.9),
        listener_pos_m=(2.25, 2.50, 1.25),
        wall_absorption=(0.28, 0.30, 0.28, 0.32, 0.42, 0.26),
        rt60_sec=0.44,
        damping_hz=3400.0,
        default_wet_voice=0.045,
        default_wet_ambient=0.20,
        default_wet_foley=0.18,
        seed=202,
    ),
    "quiet_studio": RoomAcousticsPreset(
        preset_id="quiet_studio",
        name_zh="静谧录音棚",
        name_en="Quiet Studio",
        dims_m=(3.0, 3.6, 2.5),
        listener_pos_m=(1.50, 1.75, 1.20),
        wall_absorption=(0.52, 0.50, 0.54, 0.52, 0.58, 0.46),
        rt60_sec=0.28,
        damping_hz=5200.0,
        default_wet_voice=0.030,
        default_wet_ambient=0.12,
        default_wet_foley=0.12,
        seed=303,
    ),
    "off": RoomAcousticsPreset(
        preset_id="off",
        name_zh="关闭房间混响",
        name_en="Off (Dry)",
        dims_m=(3.0, 3.0, 2.5),
        listener_pos_m=(1.5, 1.5, 1.2),
        wall_absorption=(1.0, 1.0, 1.0, 1.0, 1.0, 1.0),
        rt60_sec=0.0,
        damping_hz=8000.0,
        default_wet_voice=0.0,
        default_wet_ambient=0.0,
        default_wet_foley=0.0,
        seed=0,
    ),
}


def get_room_preset(preset_id: str) -> RoomAcousticsPreset:
    """Resolve a room preset by name, raising ValueError on unknown ID."""
    key = str(preset_id or "warm_bedroom").strip().lower()
    if key not in ROOM_PRESETS:
        raise ValueError(
            f"Unknown room_preset {preset_id!r}; expected one of {tuple(ROOM_PRESETS)}"
        )
    return ROOM_PRESETS[key]


def _rbj_peaking_magnitude(
    freqs_hz: np.ndarray,
    sample_rate: int,
    center_hz: float,
    gain_db: float,
    q: float,
) -> np.ndarray:
    """Exact Audio EQ Cookbook (RBJ) peaking bell magnitude response |H(e^{jw})|."""
    if abs(gain_db) <= 1e-6:
        return np.ones_like(freqs_hz, dtype=np.float64)
    w0 = 2.0 * math.pi * center_hz / float(sample_rate)
    a_amp = 10.0 ** (gain_db / 40.0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    cos_w0 = math.cos(w0)

    b0 = 1.0 + alpha * a_amp
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * a_amp
    a0 = 1.0 + alpha / a_amp
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / a_amp

    w = 2.0 * math.pi * freqs_hz / float(sample_rate)
    z1 = np.exp(-1j * w)
    z2 = z1 * z1
    num = b0 + b1 * z1 + b2 * z2
    den = a0 + a1 * z1 + a2 * z2
    return np.abs(num / np.where(np.abs(den) < 1e-12, 1e-12, den))


def _fft_convolve_1d_ola(x: np.ndarray, kernel: np.ndarray, block_size: int = 16384) -> np.ndarray:
    """Memory-bounded exact linear 1D convolution via overlap-add `np.fft.rfft`."""
    nx = x.shape[0]
    nk = kernel.shape[0]
    if nx == 0 or nk == 0:
        return np.zeros(0, dtype=np.float64)

    blk = max(256, int(block_size))
    n_fft = 1
    while n_fft < blk + nk - 1:
        n_fft <<= 1

    h_spec = np.fft.rfft(kernel.astype(np.float64), n=n_fft)
    out = np.zeros(nx + nk - 1, dtype=np.float64)

    pos = 0
    while pos < nx:
        end = min(nx, pos + blk)
        x_spec = np.fft.rfft(x[pos:end].astype(np.float64), n=n_fft)
        y_blk = np.fft.irfft(x_spec * h_spec, n=n_fft)
        valid_len = (end - pos) + nk - 1
        out[pos : pos + valid_len] += y_blk[:valid_len]
        pos = end
    return out


def _design_linear_phase_ms_kernel(
    sample_rate: int,
    *,
    carve_db: float,
    center_hz: float,
    q: float,
    mid_hpf_hz: float,
    num_taps: int = 4097,
) -> np.ndarray:
    """Design a symmetric zero-phase FIR kernel for Mid-channel spectral carving."""
    taps = int(num_taps)
    if taps % 2 == 0:
        taps += 1
    n_fft = 1
    while n_fft < taps * 2:
        n_fft <<= 1

    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))
    mag = _rbj_peaking_magnitude(freqs, sample_rate, center_hz, carve_db, q)
    if mid_hpf_hz > 0.0:
        ratio = freqs / max(mid_hpf_hz, 1.0)
        r2 = ratio * ratio
        hpf = r2 / np.sqrt(1.0 + r2 * r2)
        hpf[0] = 0.0
        mag = mag * hpf

    half = taps // 2
    ir_full = np.fft.irfft(mag, n=n_fft)
    # Center symmetric impulse at index `half` and apply smooth Blackman window
    ir_shifted = np.concatenate([ir_full[n_fft - half :], ir_full[: half + 1]])
    kernel = ir_shifted * np.blackman(taps)
    return kernel


def apply_static_ms_carve(
    stereo: np.ndarray,
    sample_rate: int,
    *,
    carve_db: float = -2.5,
    center_hz: float = 2500.0,
    q: float = 1.0,
    mid_hpf_hz: float = 70.0,
) -> np.ndarray:
    """Apply time-invariant Mid-only spectral carving while leaving Side untouched.

    Converts stereo `(L, R)` into Mid/Side:
        M = (L + R) / 2
        S = (L - R) / 2
    Applies a strictly constant, linear-phase bell dip (default -2.5 dB @ 2500 Hz,
    Q = 1.0) plus an optional 70 Hz gentle high-pass filter to `M` ONLY, leaving
    `S` 100% unchanged to preserve natural stereo width with ZERO temporal pumping.
    Recombines `L' = M' + S`, `R' = M' - S`.

    Args:
        stereo: Float stereo array of shape `(N, 2)`.
        sample_rate: Audio sample rate in Hz (e.g. 48000).
        carve_db: Bell dip gain in dB, clamped to `[-6.0, 0.0]`.
        center_hz: Bell center frequency in Hz (default 2500.0).
        q: Bell quality factor Q (default 1.0).
        mid_hpf_hz: Optional gentle 2nd-order HPF cutoff on Mid only (<= 0 disables).

    Returns:
        Carved stereo float32 ndarray of shape `(N, 2)`.
    """
    arr = sanitize_audio(stereo)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"Expected stereo shape (N, 2), got {arr.shape}")
    n = arr.shape[0]
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)

    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"Invalid sample_rate: {sample_rate}")

    carve_clamped = max(-6.0, min(0.0, float(carve_db)))
    hpf_clamped = max(0.0, min(300.0, float(mid_hpf_hz)))
    center_clamped = max(150.0, min(0.45 * float(sr), float(center_hz)))
    q_clamped = max(0.25, min(8.0, float(q)))

    if abs(carve_clamped) <= 1e-6 and hpf_clamped <= 1e-6:
        return arr.astype(np.float32, copy=True)

    data = arr.astype(np.float64)
    mid = 0.5 * (data[:, 0] + data[:, 1])
    side = 0.5 * (data[:, 0] - data[:, 1])

    if n < 256:
        # Ultra-short buffer: direct zero-phase FFT shaping
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
        mag = _rbj_peaking_magnitude(freqs, sr, center_clamped, carve_clamped, q_clamped)
        if hpf_clamped > 0.0:
            ratio = freqs / max(hpf_clamped, 1.0)
            r2 = ratio * ratio
            hpf = r2 / np.sqrt(1.0 + r2 * r2)
            hpf[0] = 0.0
            mag = mag * hpf
        mid_out = np.fft.irfft(np.fft.rfft(mid) * mag, n=n)
    else:
        taps = 4097 if hpf_clamped > 0.0 else 1025
        kernel = _design_linear_phase_ms_kernel(
            sr,
            carve_db=carve_clamped,
            center_hz=center_clamped,
            q=q_clamped,
            mid_hpf_hz=hpf_clamped,
            num_taps=taps,
        )
        half = kernel.shape[0] // 2
        pad_len = min(half, n - 1)
        # Reflect-pad edges so stationary beds have zero fade-in/out edge artifact
        mid_padded = np.pad(mid, (pad_len, pad_len), mode="reflect")
        conv = _fft_convolve_1d_ola(mid_padded, kernel, block_size=32768)
        start = pad_len + half
        mid_out = conv[start : start + n]

    out = np.empty((n, 2), dtype=np.float64)
    out[:, 0] = mid_out + side
    out[:, 1] = mid_out - side
    return sanitize_audio(out)


# Bounded deterministic cache for generated shoebox binaural RIR matrices
_RIR_CACHE: dict[tuple[int, str, float, float], tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
_MAX_RIR_CACHE = 64


def _lowpass_1d_fft(x: np.ndarray, sample_rate: int, cutoff_hz: float) -> np.ndarray:
    n = x.shape[0]
    if n < 8 or cutoff_hz <= 0.0:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
    ratio = freqs / max(cutoff_hz, 50.0)
    gain = 1.0 / np.sqrt(1.0 + ratio * ratio * ratio * ratio)
    return np.fft.irfft(np.fft.rfft(x) * gain, n=n)


def _place_fractional_impulse(buf: np.ndarray, delay_samples: float, amp: float) -> None:
    """Insert a band-limited windowed-sinc fractional impulse into `buf`."""
    n = buf.shape[0]
    if delay_samples < 0.0 or delay_samples >= float(n - 1) or abs(amp) <= 1e-12:
        return
    center = int(round(delay_samples))
    radius = 6
    lo = max(0, center - radius)
    hi = min(n, center + radius + 1)
    idx = np.arange(lo, hi, dtype=np.float64)
    delta = idx - delay_samples
    sinc_vals = np.sinc(delta)
    win = 0.5 * (1.0 + np.cos(math.pi * np.clip(delta / float(radius + 1), -1.0, 1.0)))
    buf[lo:hi] += amp * sinc_vals * win


def _build_single_source_binaural_early_rir(
    preset: RoomAcousticsPreset,
    sample_rate: int,
    source_pos_m: tuple[float, float, float],
    rir_len: int,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute 1st/2nd-order shoebox ISM early reflections + warm diffuse tail."""
    lx_dim, ly_dim, lz_dim = preset.dims_m
    lx, ly, lz = preset.listener_pos_m
    sx, sy, sz = source_pos_m
    # Clamp source safely inside the room walls (>= 15 cm clearance)
    sx = max(0.15, min(lx_dim - 0.15, sx))
    sy = max(0.15, min(ly_dim - 0.15, sy))
    sz = max(0.15, min(lz_dim - 0.15, sz))

    ax0, ax1, ay0, ay1, az0, az1 = preset.wall_absorption
    rx0, rx1 = math.sqrt(max(0.0, 1.0 - ax0)), math.sqrt(max(0.0, 1.0 - ax1))
    ry0, ry1 = math.sqrt(max(0.0, 1.0 - ay0)), math.sqrt(max(0.0, 1.0 - ay1))
    rz0, rz1 = math.sqrt(max(0.0, 1.0 - az0)), math.sqrt(max(0.0, 1.0 - az1))

    ear_l = (lx - HEAD_RADIUS_M, ly, lz)
    ear_r = (lx + HEAD_RADIUS_M, ly, lz)
    d_direct = math.sqrt((sx - lx) ** 2 + (sy - ly) ** 2 + (sz - lz) ** 2)

    rir_l = np.zeros(rir_len, dtype=np.float64)
    rir_r = np.zeros(rir_len, dtype=np.float64)

    # 1st and 2nd order image sources: 1 <= |nx| + |ny| + |nz| <= 2 (24 reflections)
    for nx in range(-2, 3):
        for ny in range(-2, 3):
            for nz in range(-2, 3):
                order = abs(nx) + abs(ny) + abs(nz)
                if order < 1 or order > 2:
                    continue

                ix = nx * lx_dim + (sx if (nx % 2 == 0) else (lx_dim - sx))
                iy = ny * ly_dim + (sy if (ny % 2 == 0) else (ly_dim - sy))
                iz = nz * lz_dim + (sz if (nz % 2 == 0) else (lz_dim - sz))

                # Count exact bounces against negative vs positive wall on each axis
                refl = 1.0
                for n_idx, r_neg, r_pos in (
                    (nx, rx0, rx1),
                    (ny, ry0, ry1),
                    (nz, rz0, rz1),
                ):
                    if n_idx > 0:
                        n_pos = (n_idx + 1) // 2
                        n_neg = n_idx // 2
                        refl *= (r_pos ** n_pos) * (r_neg ** n_neg)
                    elif n_idx < 0:
                        k = -n_idx
                        n_neg = (k + 1) // 2
                        n_pos = k // 2
                        refl *= (r_neg ** n_neg) * (r_pos ** n_pos)

                dl = math.sqrt((ix - ear_l[0]) ** 2 + (iy - ear_l[1]) ** 2 + (iz - ear_l[2]) ** 2)
                dr = math.sqrt((ix - ear_r[0]) ** 2 + (iy - ear_r[1]) ** 2 + (iz - ear_r[2]) ** 2)
                dc = math.sqrt((ix - lx) ** 2 + (iy - ly) ** 2 + (iz - lz) ** 2)

                # Incidence angle for subtle physical ear shading of each reflection
                sin_az = (ix - lx) / max(dc, 1e-6)  # +1 right, -1 left
                shade_l = 1.0 - 0.28 * max(0.0, sin_az) + 0.16 * max(0.0, -sin_az)
                shade_r = 1.0 - 0.28 * max(0.0, -sin_az) + 0.16 * max(0.0, sin_az)

                # Alternate polarity gently on odd bounces to reduce low-end comb buildup
                sign = -1.0 if ((nx + ny + nz) % 2 != 0) else 1.0
                amp_l = sign * refl * shade_l / max(dl, 0.45)
                amp_r = sign * refl * shade_r / max(dr, 0.45)

                delay_l_samp = max(2.0, ((dl - d_direct) / SPEED_OF_SOUND_MPS) * float(sample_rate))
                delay_r_samp = max(2.0, ((dr - d_direct) / SPEED_OF_SOUND_MPS) * float(sample_rate))

                _place_fractional_impulse(rir_l, delay_l_samp, amp_l)
                _place_fractional_impulse(rir_r, delay_r_samp, amp_r)

    # Warm, gentle decorrelated diffuse late micro-tail starting ~22 ms after direct sound
    if preset.rt60_sec > 0.05:
        t = np.arange(rir_len, dtype=np.float64) / float(sample_rate)
        # -60 dB decay time constant: tau = RT60 / ln(1000)
        tau = preset.rt60_sec / 6.907755278982137
        onset = np.clip((t - 0.018) / 0.022, 0.0, 1.0)
        fade_end = np.clip((t[-1] - t) / 0.030, 0.0, 1.0) if rir_len > 1 else np.ones_like(t)
        env = (onset * onset) * np.exp(-t / max(tau, 0.02)) * fade_end

        n_l = rng.standard_normal(rir_len)
        n_r = rng.standard_normal(rir_len)
        # Gently decorrelated velvet-like stereo room wash
        tail_l = (0.78 * n_l + 0.22 * n_r) * env
        tail_r = (0.22 * n_l + 0.78 * n_r) * env
        tail_l = _lowpass_1d_fft(tail_l, sample_rate, preset.damping_hz * 0.78)
        tail_r = _lowpass_1d_fft(tail_r, sample_rate, preset.damping_hz * 0.78)

        early_energy = float(np.sqrt(np.sum(rir_l * rir_l + rir_r * rir_r) + 1e-12))
        tail_energy = float(np.sqrt(np.sum(tail_l * tail_l + tail_r * tail_r) + 1e-12))
        # Blend diffuse tail ~ -8 dB below the discrete early reflections
        tail_scale = (0.40 * early_energy) / max(tail_energy, 1e-12)
        rir_l += tail_l * tail_scale
        rir_r += tail_r * tail_scale

    # Frequency-dependent wall air damping & gentle DC/sub-90Hz tidy-up
    rir_l = _lowpass_1d_fft(rir_l, sample_rate, preset.damping_hz)
    rir_r = _lowpass_1d_fft(rir_r, sample_rate, preset.damping_hz)

    freqs = np.fft.rfftfreq(rir_len, d=1.0 / float(sample_rate))
    r_hp = freqs / 95.0
    hp_gain = (r_hp * r_hp) / np.sqrt(1.0 + r_hp ** 4)
    hp_gain[0] = 0.0
    rir_l = np.fft.irfft(np.fft.rfft(rir_l) * hp_gain, n=rir_len)
    rir_r = np.fft.irfft(np.fft.rfft(rir_r) * hp_gain, n=rir_len)

    # Energy-normalize stereo RIR pair to unit average channel energy
    norm = math.sqrt(0.5 * float(np.sum(rir_l * rir_l) + np.sum(rir_r * rir_r)) + 1e-12)
    rir_l /= norm
    rir_r /= norm
    return rir_l, rir_r


def generate_shoebox_rir(
    sample_rate: int,
    *,
    room_preset: str = "warm_bedroom",
    source_azimuth_deg: float = 0.0,
    source_distance_m: float = 0.35,
) -> np.ndarray:
    """Generate a deterministic stereo `(M, 2)` 1st/2nd-order shoebox early-reflection RIR."""
    preset = get_room_preset(room_preset)
    if preset.preset_id == "off" or preset.rt60_sec <= 0.0:
        return np.zeros((1, 2), dtype=np.float32)

    sr = int(sample_rate)
    rir_dur_sec = min(0.50, max(0.18, preset.rt60_sec * 1.05))
    rir_len = max(64, int(round(rir_dur_sec * sr)))

    az_rad = math.radians(max(-180.0, min(180.0, float(source_azimuth_deg))))
    dist = max(0.10, min(2.0, float(source_distance_m)))
    lx, ly, lz = preset.listener_pos_m
    src = (lx + dist * math.sin(az_rad), ly + dist * math.cos(az_rad), lz)

    rng = np.random.default_rng(preset.seed)
    rir_l, rir_r = _build_single_source_binaural_early_rir(preset, sr, src, rir_len, rng)
    return sanitize_audio(np.stack([rir_l, rir_r], axis=1))


def _get_cached_binaural_room_matrix(
    sample_rate: int,
    room_preset: str,
    source_azimuth_deg: float,
    source_distance_m: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return cached 2x2 binaural early-reflection matrix `(rir_ll, rir_lr, rir_rl, rir_rr)`."""
    preset = get_room_preset(room_preset)
    az_q = round(max(-180.0, min(180.0, float(source_azimuth_deg))), 1)
    dist_q = round(max(0.10, min(2.0, float(source_distance_m))), 2)
    key = (int(sample_rate), preset.preset_id, az_q, dist_q)
    cached = _RIR_CACHE.get(key)
    if cached is not None:
        return cached

    sr = int(sample_rate)
    rir_dur_sec = min(0.50, max(0.18, preset.rt60_sec * 1.05))
    rir_len = max(64, int(round(rir_dur_sec * sr)))

    lx, ly, lz = preset.listener_pos_m
    az_rad = math.radians(az_q)
    # Left-channel & right-channel virtual source positions offset gently in room
    src_l = (
        lx + dist_q * math.sin(az_rad) - 0.18,
        ly + dist_q * math.cos(az_rad),
        lz,
    )
    src_r = (
        lx + dist_q * math.sin(az_rad) + 0.18,
        ly + dist_q * math.cos(az_rad),
        lz,
    )
    rng_l = np.random.default_rng(preset.seed + 17)
    rng_r = np.random.default_rng(preset.seed + 53)
    rir_ll, rir_lr = _build_single_source_binaural_early_rir(preset, sr, src_l, rir_len, rng_l)
    rir_rl, rir_rr = _build_single_source_binaural_early_rir(preset, sr, src_r, rir_len, rng_r)

    # Scale cross-channel bleed so total wet output stays unit-energy and natural
    # Direct same-side weight ~ 0.80, cross-ear opposite-wall weight ~ 0.55
    scale = 1.0 / math.sqrt(0.80 * 0.80 + 0.55 * 0.55)
    mat = (
        rir_ll * (0.80 * scale),
        rir_lr * (0.55 * scale),
        rir_rl * (0.55 * scale),
        rir_rr * (0.80 * scale),
    )

    if len(_RIR_CACHE) >= _MAX_RIR_CACHE:
        _RIR_CACHE.pop(next(iter(_RIR_CACHE)))
    _RIR_CACHE[key] = mat
    return mat


def scale_near_ear_voice_wet(wet: float, source_distance_m: float) -> float:
    """Smoothly reduce voice room wetness at intimate near-ear distances.

    Preserves full configured wetness at conversational distances (>= 0.40 m)
    and smoothly attenuates down to <= 0.025 at extreme close-ear distances
    (<= 0.22 m) so ear-canal whispers stay intimately dry.
    """
    base_wet = max(0.0, min(0.5, float(wet)))
    if base_wet <= 1e-6:
        return 0.0
    dist = max(0.05, float(source_distance_m))
    if dist >= 0.40:
        return base_wet
    t = max(0.0, min(1.0, (dist - 0.12) / (0.40 - 0.12)))
    smooth = t * t * (3.0 - 2.0 * t)
    scaled = base_wet * (0.45 + 0.55 * smooth)
    if dist <= 0.22:
        t_close = max(0.0, min(1.0, (dist - 0.08) / (0.22 - 0.08)))
        cap = 0.025 * (0.60 + 0.40 * t_close)
        scaled = min(scaled, cap)
    return scaled


def apply_room_early_reflections(
    stereo: np.ndarray,
    sample_rate: int,
    *,
    room_preset: str = "warm_bedroom",
    wet: float | None = None,
    role: str = "voice",
    source_azimuth_deg: float = 0.0,
    source_distance_m: float = 0.35,
) -> np.ndarray:
    """Apply subtle shoebox ISM early-reflection room glue to stereo audio.

    Keeps close whispers very dry (`wet <= 0.025` at `dist <= 0.22 m`) and
    ambient/foley beds slightly deeper (`wet ~ 0.12-0.22`) so all layers
    coexist inside one coherent physical space without muddying binaural cues.

    Args:
        stereo: Float stereo array of shape `(N, 2)`.
        sample_rate: Audio sample rate in Hz.
        room_preset: One of `"warm_bedroom"`, `"wooden_cabin"`, `"quiet_studio"`, `"off"`.
        wet: Wet mix ratio in `[0.0, 0.5]`. If None, selected from preset by `role`.
        role: `"voice"` | `"ambient"` | `"foley"` used when `wet` is None.
        source_azimuth_deg: Nominal source azimuth in degrees (`-90` left .. `+90` right).
        source_distance_m: Nominal source distance in meters.

    Returns:
        Room-glued stereo float32 ndarray of exact input shape `(N, 2)`.
    """
    arr = sanitize_audio(stereo)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"Expected stereo shape (N, 2), got {arr.shape}")
    n = arr.shape[0]
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)

    preset = get_room_preset(room_preset)
    if preset.preset_id == "off":
        return arr.astype(np.float32, copy=True)

    role_key = str(role or "voice").strip().lower()
    if wet is None:
        if role_key == "ambient":
            wet_val = preset.default_wet_ambient
        elif role_key == "foley":
            wet_val = preset.default_wet_foley
        else:
            wet_val = preset.default_wet_voice
    else:
        wet_val = max(0.0, min(0.5, float(wet)))

    if role_key == "voice" and wet_val > 1e-6:
        wet_val = scale_near_ear_voice_wet(wet_val, source_distance_m)

    if wet_val <= 1e-6:
        return arr.astype(np.float32, copy=True)

    rir_ll, rir_lr, rir_rl, rir_rr = _get_cached_binaural_room_matrix(
        sample_rate=int(sample_rate),
        room_preset=preset.preset_id,
        source_azimuth_deg=source_azimuth_deg,
        source_distance_m=source_distance_m,
    )

    x_l = arr[:, 0].astype(np.float64)
    x_r = arr[:, 1].astype(np.float64)

    wet_l = (
        _fft_convolve_1d_ola(x_l, rir_ll)[:n]
        + _fft_convolve_1d_ola(x_r, rir_rl)[:n]
    )
    wet_r = (
        _fft_convolve_1d_ola(x_l, rir_lr)[:n]
        + _fft_convolve_1d_ola(x_r, rir_rr)[:n]
    )

    # Energy-safe gentle dry/wet blend keeping direct binaural cues intact
    dry_gain = math.sqrt(max(0.0, 1.0 - wet_val * wet_val * 0.5))
    out = np.empty((n, 2), dtype=np.float64)
    out[:, 0] = dry_gain * x_l + wet_val * wet_l
    out[:, 1] = dry_gain * x_r + wet_val * wet_r
    return sanitize_audio(out)


__all__ = [
    "ROOM_PRESETS",
    "RoomAcousticsPreset",
    "apply_room_early_reflections",
    "apply_static_ms_carve",
    "generate_shoebox_rir",
    "get_room_preset",
    "scale_near_ear_voice_wet",
]
