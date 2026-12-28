"""WA2 Official Gold-Standard ASMR Audio Calibration verification tests.

Verifies all 6 P0/P1 acoustic calibrations:
- P0-1: Strict linear scalar loudnorm + lookahead limiter -> 0.00 dB pause
  pumping on high-LRA (~18 LU) signals, lra_target default 16.0 [4.0, 20.0],
  honest `normalization_type="strict_linear_scalar"`.
- P0-2: Per-segment active-speech RMS leveling collapsing 17.5 dB wild TTS
  variance to <= 1.5 dB while preserving 100% of intra-segment micro-dynamics.
- P0-3: Voice-anchored ambient curve achieving WA2-grade +28..+35 dB SNR at
  18-20% defaults, -4.5 dB @ 3800 Hz ambient high-shelf, -24 dBFS foley RMS
  baseline (default gain_db=-12.0) + -3.5 dB @ 5000 Hz fabric softening.
- P1-1: Auto-decorrelation of dual-mono `stereo_bed` assets (incl. real bundled
  `rain_roof_cozy.flac` from r_LR > 0.99 to < 0.35 & S/M ~ -2.5 dB) while
  strictly preserving `passthrough_binaural` recordings untouched.
- P1-2: Velvet whisper EQ (-3.5 dB > 8.5 kHz, +1.5 dB @ 320 Hz Q=0.8) and
  smooth near-ear room dryness scaling (<= 0.025 at dist <= 0.22 m).
- P1-3 / E2E / AST: Full pipeline manifest verification & zero AST violations.
"""

from __future__ import annotations

import ast
import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest

from asmr_companion.core.binaural_dsp import (
    VOICE_STYLE_TARGET_RMS_DB,
    BinauralSpatializer,
    apply_velvet_whisper_eq,
    calibrate_segment_active_rms,
    measure_active_speech_rms_db,
)
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.models import (
    BUILTIN_PRESETS,
    AsmrSegment,
    AsmrStoryboard,
    AudioLayerSpec,
    BinauralConfig,
    FoleyCueSpec,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
)
from asmr_companion.core.pipeline import (
    AsmrRenderPipeline,
    PipelineOptions,
    SynthesizedAudio,
    read_pcm_wav_sync,
    write_pcm16_wav_sync,
)
from asmr_companion.core.room_acoustics import (
    ROOM_PRESETS,
    apply_room_early_reflections,
    scale_near_ear_voice_wet,
)
from asmr_companion.core.soundscape import (
    PolymetricLayer,
    ambient_target_relative_db,
    apply_high_shelf_softening,
    calibrate_foley_audio,
    decorrelate_dual_mono_bed,
    measure_stereo_correlation_and_sm,
    mix_polymetric_layers,
    mix_voice_and_soundscape,
)
from asmr_companion.core.video_renderer import (
    decode_audio_file_to_stereo_wav,
    find_ffmpeg_binary,
    master_audio_loudnorm,
    normalize_loudness_two_pass,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RAIN_ROOF_OGG = (
    REPO_ROOT / "asmr_companion" / "assets" / "cc0_starter" / "rain_roof_cozy.ogg"
)


def _rms_db(x: np.ndarray) -> float:
    p = float(np.mean(np.square(x.astype(np.float64))) + 1e-18)
    return 10.0 * math.log10(p)


def _band_rms_db(x: np.ndarray, sr: int, f_lo: float, f_hi: float) -> float:
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 2:
        arr = 0.5 * (arr[:, 0] + arr[:, 1])
    n = arr.shape[0]
    spec = np.fft.rfft(arr * np.hanning(n))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    mask = (freqs >= f_lo) & (freqs <= f_hi)
    p = float(np.mean(np.abs(spec[mask]) ** 2) + 1e-18)
    return 10.0 * math.log10(p)


def _make_speech_clip(
    duration_sec: float,
    target_rms_db: float,
    sr: int = 48000,
    seed: int = 10,
    pad_silence_sec: float = 0.25,
) -> np.ndarray:
    """Create a realistic speech-like mono clip with exact active-speech RMS."""
    n_voice = int(round(duration_sec * sr))
    t = np.arange(n_voice, dtype=np.float64) / float(sr)
    rng = np.random.default_rng(seed)
    sig = (
        0.55 * np.sin(2.0 * math.pi * 240.0 * t)
        + 0.30 * np.sin(2.0 * math.pi * 620.0 * t)
        + 0.18 * np.sin(2.0 * math.pi * 1900.0 * t)
        + 0.08 * rng.standard_normal(n_voice)
    )
    # Smooth speech envelope (syllable-like gentle breathing)
    env = 0.75 + 0.25 * np.sin(2.0 * math.pi * 2.2 * t)
    sig = sig * env
    cur_rms = math.sqrt(float(np.mean(sig * sig)) + 1e-18)
    sig = sig * ((10.0 ** (target_rms_db / 20.0)) / cur_rms)
    pad = np.zeros(int(round(pad_silence_sec * sr)), dtype=np.float64)
    return np.concatenate([pad, sig, pad]).astype(np.float32)


# ---------------------------------------------------------------------------
# P0-1: Strict Linear Scalar Loudnorm (Zero Pause Pumping on High-LRA ASMR)
# ---------------------------------------------------------------------------


def test_p0_1_strict_linear_loudnorm_zero_pause_pumping_on_high_lra(
    tmp_path: Path,
) -> None:
    ffmpeg_bin = find_ffmpeg_binary()
    assert normalize_loudness_two_pass is master_audio_loudnorm

    # VideoRenderConfig defaults & allowed [4.0, 20.0] LRA range
    vcfg = VideoRenderConfig()
    assert vcfg.lra_target == pytest.approx(16.0)
    assert VideoRenderConfig.from_dict({}).lra_target == pytest.approx(16.0)
    assert VideoRenderConfig(lra_target=4.0).lra_target == pytest.approx(4.0)
    assert VideoRenderConfig(lra_target=20.0).lra_target == pytest.approx(20.0)
    with pytest.raises(ValueError, match="lra_target"):
        VideoRenderConfig(lra_target=3.5)
    with pytest.raises(ValueError, match="lra_target"):
        VideoRenderConfig(lra_target=20.5)

    # Synthesize a 24s high-LRA (~16-20 LU) ASMR track with loud speech, quiet whisper & long pauses
    sr = 48000
    dur_sec = 24.0
    n = int(dur_sec * sr)
    rng = np.random.default_rng(2026)

    # Constant stationary ambient bed at -46 dBFS
    bed_raw = rng.standard_normal((n, 2)).astype(np.float64)
    bed_scale = (10.0 ** (-46.0 / 20.0)) / math.sqrt(float(np.mean(bed_raw * bed_raw)))
    track = bed_raw * bed_scale

    # Loud dialogue [2.0 .. 7.0s] at -14 dBFS
    t_loud = np.arange(5 * sr, dtype=np.float64) / float(sr)
    loud_wave = (
        0.7 * np.sin(2.0 * math.pi * 260.0 * t_loud)
        + 0.3 * np.sin(2.0 * math.pi * 780.0 * t_loud)
    )
    loud_wave *= (10.0 ** (-14.0 / 20.0)) / math.sqrt(float(np.mean(loud_wave * loud_wave)))
    track[2 * sr : 7 * sr, 0] += loud_wave
    track[2 * sr : 7 * sr, 1] += loud_wave * 0.7

    # Quiet whisper [13.0 .. 17.5s] at -31 dBFS (pushes LRA to ~18 LU!)
    t_soft = np.arange(int(4.5 * sr), dtype=np.float64) / float(sr)
    soft_wave = (
        0.6 * np.sin(2.0 * math.pi * 310.0 * t_soft)
        + 0.4 * np.sin(2.0 * math.pi * 1100.0 * t_soft)
    )
    soft_wave *= (10.0 ** (-31.0 / 20.0)) / math.sqrt(float(np.mean(soft_wave * soft_wave)))
    track[13 * sr : int(17.5 * sr), 0] += soft_wave * 0.6
    track[13 * sr : int(17.5 * sr), 1] += soft_wave

    in_wav = tmp_path / "high_lra_in.wav"
    out_wav = tmp_path / "high_lra_out.wav"
    write_pcm16_wav_sync(in_wav, track.astype(np.float32), sr)

    res = asyncio.run(
        master_audio_loudnorm(
            in_wav,
            out_wav,
            target_lufs=-18.5,
            true_peak_dbtp=-1.5,
            lra_target=16.0,
            sample_rate=sr,
            ffmpeg_path=ffmpeg_bin,
        )
    )

    assert res.normalization_type == "strict_linear_scalar"
    assert res.two_pass_linear is True
    assert res.measured_input_i is not None
    assert res.measured_input_lra is not None and res.measured_input_lra >= 12.0
    assert res.applied_gain_db is not None
    assert res.measured_output_i is not None
    assert abs(res.measured_output_i - (-18.5)) <= 1.0
    assert res.measured_output_tp is not None
    assert res.measured_output_tp <= -1.0

    # Read input & output WAVs and verify MATHEMATICALLY ZERO PAUSE PUMPING!
    in_arr, _ = read_pcm_wav_sync(in_wav)
    out_arr, _ = read_pcm_wav_sync(out_wav)
    m = min(in_arr.shape[0], out_arr.shape[0])
    in_arr = in_arr[:m]
    out_arr = out_arr[:m]

    win_loud = slice(int(2.5 * sr), int(6.5 * sr))
    win_pause1 = slice(int(8.0 * sr), int(12.0 * sr))
    win_whisper = slice(int(13.5 * sr), int(17.0 * sr))
    win_pause2 = slice(int(18.5 * sr), int(23.0 * sr))

    delta_loud = _rms_db(out_arr[win_loud]) - _rms_db(in_arr[win_loud])
    delta_pause1 = _rms_db(out_arr[win_pause1]) - _rms_db(in_arr[win_pause1])
    delta_whisper = _rms_db(out_arr[win_whisper]) - _rms_db(in_arr[win_whisper])
    delta_pause2 = _rms_db(out_arr[win_pause2]) - _rms_db(in_arr[win_pause2])

    # Every single region (loud speech, soft whisper, Pause 1, Pause 2) receives exact scalar gain!
    for label, delta in (
        ("loud", delta_loud),
        ("pause1", delta_pause1),
        ("whisper", delta_whisper),
        ("pause2", delta_pause2),
    ):
        assert abs(delta - res.applied_gain_db) < 0.20, (
            f"Non-linear pumping detected in {label}: delta={delta:.2f} dB vs gain={res.applied_gain_db:.2f} dB"
        )

    pumping_spread = max(delta_pause1, delta_pause2) - min(delta_loud, delta_whisper)
    assert abs(pumping_spread) < 0.15, f"Expected 0.00 dB pause pumping, got {pumping_spread:.3f} dB"


# ---------------------------------------------------------------------------
# P0-2: Per-Segment Active-Speech RMS Leveling (17.5 dB -> <= 1.5 dB)
# ---------------------------------------------------------------------------


def test_p0_2_per_segment_active_rms_collapses_17db_variance() -> None:
    sr = 48000
    assert VOICE_STYLE_TARGET_RMS_DB["normal"] == pytest.approx(-19.5)
    assert VOICE_STYLE_TARGET_RMS_DB["soft_breath"] == pytest.approx(-20.5)
    assert VOICE_STYLE_TARGET_RMS_DB["tender_talk"] == pytest.approx(-20.5)
    assert VOICE_STYLE_TARGET_RMS_DB["whisper"] == pytest.approx(-21.0)

    # Exact WA2 audit AlmoonDrama3 4-clip loudness spread: 17.47 dB!
    raw_levels_db = (-22.10, -29.54, -12.07, -26.70)
    raw_clips = [
        _make_speech_clip(1.6, lvl, sr=sr, seed=100 + i)
        for i, lvl in enumerate(raw_levels_db)
    ]

    measured_raw = [measure_active_speech_rms_db(c, sr) for c in raw_clips]
    assert all(m is not None for m in measured_raw)
    raw_spread = max(measured_raw) - min(measured_raw)  # type: ignore[type-var]
    assert raw_spread >= 17.0

    # Level all 4 clips through BinauralSpatializer.process_segment (whisper style)
    sp = BinauralSpatializer(
        BinauralConfig(
            enabled=True,
            sample_rate=sr,
            deesser_strength=0.55,
            breath_softening=0.50,
        )
    )
    rendered_rms: list[float] = []
    for i, clip in enumerate(raw_clips):
        seg = AsmrSegment(
            index=i,
            text_spoken=f"whisper line {i}",
            pan_start_deg=-68.0,
            pan_end_deg=-68.0,
            distance_m=0.16,
            voice_style="whisper",
        )
        st = sp.process_segment(clip, sr, seg)
        active = measure_active_speech_rms_db(st, sr)
        assert active is not None
        rendered_rms.append(active)

    leveled_spread = max(rendered_rms) - min(rendered_rms)
    assert leveled_spread <= 1.5, (
        f"Expected 17.5 dB variance collapsed to <= 1.5 dB, got {leveled_spread:.2f} dB ({rendered_rms})"
    )

    # Verify style target differentiation (normal > soft_breath/tender_talk > whisper)
    base_clip = _make_speech_clip(1.4, -26.0, sr=sr, seed=55)
    lvl_norm = calibrate_segment_active_rms(base_clip, sr, target_rms_db=-19.5)
    lvl_soft = calibrate_segment_active_rms(base_clip, sr, target_rms_db=-20.5)
    lvl_whisp = calibrate_segment_active_rms(base_clip, sr, target_rms_db=-21.0)
    assert measure_active_speech_rms_db(lvl_norm, sr) == pytest.approx(-19.5, abs=0.25)
    assert measure_active_speech_rms_db(lvl_soft, sr) == pytest.approx(-20.5, abs=0.25)
    assert measure_active_speech_rms_db(lvl_whisp, sr) == pytest.approx(-21.0, abs=0.25)

    # Verify 100% preservation of intra-segment micro-dynamics (constant scalar gain!)
    part_loud = _make_speech_clip(0.8, -20.0, sr=sr, seed=7, pad_silence_sec=0.0)
    part_soft = _make_speech_clip(0.8, -28.0, sr=sr, seed=8, pad_silence_sec=0.0)
    dynamic_clip = np.concatenate([part_loud, part_soft])
    in_ratio_db = _rms_db(dynamic_clip[: int(0.8 * sr)]) - _rms_db(dynamic_clip[int(0.8 * sr) :])
    out_dyn = calibrate_segment_active_rms(dynamic_clip, sr, target_rms_db=-21.0)
    out_ratio_db = _rms_db(out_dyn[: int(0.8 * sr)]) - _rms_db(out_dyn[int(0.8 * sr) :])
    assert abs(out_ratio_db - in_ratio_db) < 0.05

    # Verify +/-9.0 dB gain clamp
    ultra_quiet = _make_speech_clip(1.0, -40.0, sr=sr, seed=9)
    boosted = calibrate_segment_active_rms(ultra_quiet, sr, target_rms_db=-21.0, max_boost_db=9.0)
    assert measure_active_speech_rms_db(boosted, sr) == pytest.approx(-31.0, abs=0.35)


# ---------------------------------------------------------------------------
# P0-3: Voice-Anchored Ambient Curve, High-Shelf & Foley Calibration
# ---------------------------------------------------------------------------


def test_p0_3_voice_anchored_ambient_curve_high_shelf_and_foley_calibration() -> None:
    # 1. Exact WA2 perceptual curve checkpoints
    assert ambient_target_relative_db(0.0) <= -100.0
    assert ambient_target_relative_db(10.0) == pytest.approx(-34.11, abs=0.15)
    assert ambient_target_relative_db(16.0) == pytest.approx(-31.78, abs=0.15)
    assert ambient_target_relative_db(18.0) == pytest.approx(-31.09, abs=0.15)
    assert ambient_target_relative_db(20.0) == pytest.approx(-30.45, abs=0.15)
    assert ambient_target_relative_db(28.0) == pytest.approx(-28.10, abs=0.15)
    assert ambient_target_relative_db(50.0) == pytest.approx(-22.88, abs=0.15)
    assert ambient_target_relative_db(100.0) == pytest.approx(-14.0, abs=0.05)

    # 2. Calibrated global & preset defaults
    sc_default = SoundscapeConfig()
    assert sc_default.ambient_mix_percent == pytest.approx(20.0)
    assert sc_default.room_wet_voice == pytest.approx(0.035)
    assert SoundscapeConfig.from_dict({}).ambient_mix_percent == pytest.approx(20.0)
    assert SoundscapeConfig.from_dict({}).room_wet_voice == pytest.approx(0.035)
    assert FoleyCueSpec().gain_db == pytest.approx(-12.0)
    assert FoleyCueSpec.from_dict({}).gain_db == pytest.approx(-12.0)

    assert BUILTIN_PRESETS["sleep_whisper"].soundscape.ambient_mix_percent == pytest.approx(18.0)
    assert BUILTIN_PRESETS["rainy_fireplace"].soundscape.ambient_mix_percent == pytest.approx(28.0)
    assert BUILTIN_PRESETS["heartbeat_hug"].soundscape.ambient_mix_percent == pytest.approx(16.0)
    assert BUILTIN_PRESETS["morning_soft"].soundscape.ambient_mix_percent == pytest.approx(18.0)

    # 3. Voice-anchored SNR holds in WA2 +28..+35 dB band at 18-20% for BOTH hot and quiet beds!
    sr = 48000
    n = int(4.0 * sr)
    rng = np.random.default_rng(777)

    voice_mono = _make_speech_clip(1.6, -20.0, sr=sr, seed=21, pad_silence_sec=0.0)
    voice = np.zeros((n, 2), dtype=np.float32)
    voice[int(0.4 * sr) : int(0.4 * sr) + voice_mono.shape[0], 0] = voice_mono
    voice[int(0.4 * sr) : int(0.4 * sr) + voice_mono.shape[0], 1] = voice_mono

    raw_noise = rng.standard_normal((n, 2)).astype(np.float64)
    raw_noise /= math.sqrt(float(np.mean(raw_noise * raw_noise)))
    hot_bed = (raw_noise * (10.0 ** (-14.0 / 20.0))).astype(np.float32)
    quiet_bed = (raw_noise * (10.0 ** (-34.0 / 20.0))).astype(np.float32)

    for pct in (18.0, 20.0):
        cfg = SoundscapeConfig(ambient_mix_percent=pct, mix_mode="constant_carve")
        for bed in (hot_bed, quiet_bed):
            mixed = mix_voice_and_soundscape(voice, bed, sample_rate=sr, config=cfg)
            voice_db = _rms_db(mixed[int(0.6 * sr) : int(1.8 * sr)])
            pause_db = _rms_db(mixed[int(2.4 * sr) : int(3.8 * sr)])
            snr_db = voice_db - pause_db
            assert 28.0 <= snr_db <= 35.0, (
                f"Expected WA2 SNR in [28, 35] dB at {pct}%, got {snr_db:.2f} dB"
            )

    # 0% mutes ambient completely
    muted = mix_voice_and_soundscape(
        voice, hot_bed, sample_rate=sr, config=SoundscapeConfig(ambient_mix_percent=0.0)
    )
    assert _rms_db(muted[int(2.4 * sr) : int(3.8 * sr)]) < -100.0

    # 4. Ambient -4.5 dB @ 3800 Hz high-shelf softening verification
    white = (0.10 * rng.standard_normal((2 * sr, 2))).astype(np.float32)
    softened = apply_high_shelf_softening(white, sr, cutoff_hz=3800.0, gain_db=-4.5)
    lo_delta = _band_rms_db(softened, sr, 200.0, 600.0) - _band_rms_db(white, sr, 200.0, 600.0)
    hi_delta = _band_rms_db(softened, sr, 8000.0, 16000.0) - _band_rms_db(white, sr, 8000.0, 16000.0)
    assert abs(lo_delta) < 0.35
    assert -4.7 <= hi_delta <= -3.5

    # 5. Foley RMS baseline (-24.0 dBFS) + cloth/fabric -3.5 dB @ 5000 Hz softening
    hot_foley = (raw_noise[:sr] * (10.0 ** (-10.0 / 20.0))).astype(np.float32)
    quiet_foley = (raw_noise[:sr] * (10.0 ** (-36.0 / 20.0))).astype(np.float32)
    cal_hot = calibrate_foley_audio(hot_foley, sr, target_rms_db=-24.0, is_fabric=False)
    cal_quiet = calibrate_foley_audio(quiet_foley, sr, target_rms_db=-24.0, is_fabric=False)
    assert _rms_db(cal_hot) == pytest.approx(-24.0, abs=0.5)
    assert _rms_db(cal_quiet) == pytest.approx(-24.0, abs=0.5)
    assert float(np.max(np.abs(cal_hot))) <= 10.0 ** (-3.0 / 20.0) + 1e-4

    cal_fab = calibrate_foley_audio(hot_foley, sr, target_rms_db=-24.0, is_fabric=True)
    fab_hi_cut = (
        _band_rms_db(cal_fab, sr, 9000.0, 16000.0)
        - _band_rms_db(cal_hot, sr, 9000.0, 16000.0)
    )
    assert -3.8 <= fab_hi_cut <= -2.3


# ---------------------------------------------------------------------------
# P1-1: Auto-Decorrelate Dual-Mono stereo_bed Assets (Real CC0 rain_roof_cozy)
# ---------------------------------------------------------------------------


def test_p1_1_auto_decorrelate_real_cc0_rain_and_protect_passthrough_binaural(
    tmp_path: Path,
) -> None:
    assert RAIN_ROOF_OGG.is_file(), f"Missing bundled CC0 rain asset: {RAIN_ROOF_OGG}"
    ffmpeg_bin = find_ffmpeg_binary()
    sr = 48000
    decoded_wav = tmp_path / "rain_roof_cozy.wav"

    asyncio.run(
        decode_audio_file_to_stereo_wav(
            RAIN_ROOF_OGG, decoded_wav, target_sr=sr, ffmpeg_path=ffmpeg_bin
        )
    )
    raw_rain, loaded_sr = read_pcm_wav_sync(decoded_wav)
    assert loaded_sr == sr

    # Confirm real cc0_rain_roof_cozy.ogg is dual-mono (r_LR > 0.99, S/M < -50 dB)
    raw_r_lr, raw_sm_db = measure_stereo_correlation_and_sm(raw_rain)
    assert raw_r_lr > 0.99, f"Expected raw rain_roof_cozy to be dual-mono, got r_LR={raw_r_lr:.4f}"
    assert raw_sm_db < -50.0, f"Expected raw rain_roof_cozy S/M < -50 dB, got {raw_sm_db:.2f} dB"

    # 1. Direct decorrelate_dual_mono_bed transforms it to WA2-grade wide stereo
    wide_direct = decorrelate_dual_mono_bed(raw_rain, sr, shift_sec=2.3)
    dir_r_lr, dir_sm_db = measure_stereo_correlation_and_sm(wide_direct)
    assert dir_r_lr < 0.35, f"Expected decorrelated r_LR < 0.35, got {dir_r_lr:.3f}"
    assert -4.0 <= dir_sm_db <= -1.2, f"Expected decorrelated S/M ~ -2.5 dB, got {dir_sm_db:.2f} dB"
    assert abs(_rms_db(wide_direct) - _rms_db(raw_rain)) < 0.35

    # 2. Through mix_polymetric_layers (spatial_mode="stereo_bed") -> wide WA2 stereo
    mixed_bed = mix_polymetric_layers(
        [
            PolymetricLayer(
                audio=raw_rain[: int(12.0 * sr)],
                sample_rate=sr,
                spatial_mode="stereo_bed",
                name="cc0_rain_roof_cozy",
            )
        ],
        duration_sec=16.0,
        sample_rate=sr,
        apply_limiter=False,
    )
    mix_r_lr, mix_sm_db = measure_stereo_correlation_and_sm(mixed_bed)
    assert mix_r_lr < 0.35, f"Expected polymetric bed r_LR < 0.35, got {mix_r_lr:.3f}"
    assert -4.0 <= mix_sm_db <= -1.2, f"Expected polymetric bed S/M ~ -2.5 dB, got {mix_sm_db:.2f} dB"

    # 3. passthrough_binaural is NEVER touched (even if input happens to be correlated!)
    passthrough_out = mix_polymetric_layers(
        [
            PolymetricLayer(
                audio=raw_rain[: int(8.0 * sr)],
                sample_rate=sr,
                spatial_mode="passthrough_binaural",
                name="native_ku100_clip",
            )
        ],
        duration_sec=6.0,
        sample_rate=sr,
        apply_limiter=False,
    )
    pt_r_lr, pt_sm_db = measure_stereo_correlation_and_sm(passthrough_out)
    assert pt_r_lr > 0.99 and pt_sm_db < -50.0

    # 4. Already-wide stereo recording is returned completely untouched
    rng = np.random.default_rng(123)
    already_wide = (0.10 * rng.standard_normal((4 * sr, 2))).astype(np.float32)
    unchanged = decorrelate_dual_mono_bed(already_wide, sr)
    assert np.allclose(unchanged, already_wide, atol=1e-6)


# ---------------------------------------------------------------------------
# P1-2: Velvet Whisper EQ & Near-Ear Room Dryness
# ---------------------------------------------------------------------------


def test_p1_2_velvet_whisper_eq_and_near_ear_room_dryness() -> None:
    sr = 48000
    rng = np.random.default_rng(321)
    noise = (0.12 * rng.standard_normal(2 * sr)).astype(np.float32)

    velvet = apply_velvet_whisper_eq(noise, sr)
    hi_cut = _band_rms_db(velvet, sr, 10000.0, 16000.0) - _band_rms_db(noise, sr, 10000.0, 16000.0)
    warm_boost = _band_rms_db(velvet, sr, 260.0, 380.0) - _band_rms_db(noise, sr, 260.0, 380.0)
    mid_delta = _band_rms_db(velvet, sr, 1800.0, 3200.0) - _band_rms_db(noise, sr, 1800.0, 3200.0)

    assert -3.9 <= hi_cut <= -2.4, f"Expected 10-16 kHz velvet cut ~ -3.0 dB, got {hi_cut:.2f} dB"
    assert 1.0 <= warm_boost <= 1.8, f"Expected 320 Hz chest warmth ~ +1.5 dB, got {warm_boost:.2f} dB"
    assert abs(mid_delta) < 0.45, f"Expected 1.8-3.2 kHz flat, got {mid_delta:.2f} dB"

    # Segment-level: whisper applies velvet EQ while normal does not
    sp = BinauralSpatializer(
        BinauralConfig(sample_rate=sr, deesser_strength=0.0, breath_softening=0.0)
    )
    seg_norm = AsmrSegment(index=0, text_spoken="normal", voice_style="normal", distance_m=0.25)
    seg_whisp = AsmrSegment(index=1, text_spoken="whisper", voice_style="whisper", distance_m=0.25)
    out_norm = sp.process_segment(noise, sr, seg_norm, normalize_segment_rms=False)
    out_whisp = sp.process_segment(noise, sr, seg_whisp, normalize_segment_rms=False)
    # Compare HF-to-mid ratio (10-16 kHz minus 1.8-3.2 kHz)
    norm_tilt = _band_rms_db(out_norm, sr, 10000.0, 16000.0) - _band_rms_db(out_norm, sr, 1800.0, 3200.0)
    whisp_tilt = _band_rms_db(out_whisp, sr, 10000.0, 16000.0) - _band_rms_db(out_whisp, sr, 1800.0, 3200.0)
    assert whisp_tilt < norm_tilt - 2.0

    # Near-ear room dryness scaling
    assert ROOM_PRESETS["warm_bedroom"].default_wet_voice == pytest.approx(0.035)
    assert scale_near_ear_voice_wet(0.035, 0.45) == pytest.approx(0.035)
    assert scale_near_ear_voice_wet(0.035, 0.22) <= 0.025
    assert scale_near_ear_voice_wet(0.08, 0.22) <= 0.025
    assert scale_near_ear_voice_wet(0.08, 0.14) < scale_near_ear_voice_wet(0.08, 0.22)

    # Verify acoustic reflection tail shrinks smoothly at close ear distance (0.14m < 0.45m)
    impulse = np.zeros((sr, 2), dtype=np.float32)
    impulse[1000, 0] = 0.5
    tail = slice(1000 + int(0.015 * sr), 1000 + int(0.180 * sr))
    dry_near = apply_room_early_reflections(
        impulse, sr, room_preset="warm_bedroom", role="voice", source_distance_m=0.14
    )
    wet_far = apply_room_early_reflections(
        impulse, sr, room_preset="warm_bedroom", role="voice", source_distance_m=0.45
    )
    assert _rms_db(dry_near[tail]) < _rms_db(wet_far[tail]) - 3.0


# ---------------------------------------------------------------------------
# E2E Manifest Verification & Core AST Purity
# ---------------------------------------------------------------------------


def test_wa2_pipeline_manifest_and_core_ast_purity(tmp_path: Path) -> None:
    ffmpeg_bin = find_ffmpeg_binary()

    # 1. Fast E2E audio_only pipeline run verifying manifest normalization_type & calibration
    async def _run_e2e() -> None:
        store = AsmrJobStore(tmp_path / "wa2_jobs.db")
        pipeline = AsmrRenderPipeline(
            workspace_dir=tmp_path / "ws",
            job_store=store,
            options=PipelineOptions(
                enable_segment_checkpoint=False,
                keep_intermediate_wav=True,
                temp_cleanup_on_finish=True,
            ),
        )
        sb = AsmrStoryboard(
            title="WA2黄金标定测试",
            preset_id="sleep_whisper",
            segments=[
                AsmrSegment(
                    index=0,
                    text_spoken="ねえ、もうちょっとだけ。",
                    pause_after_sec=1.4,
                    pan_start_deg=-72.0,
                    pan_end_deg=-68.0,
                    distance_m=0.15,
                    voice_style="whisper",
                ),
                AsmrSegment(
                    index=1,
                    text_spoken="外の雨の音、聞こえる？",
                    pause_after_sec=1.6,
                    pan_start_deg=68.0,
                    pan_end_deg=72.0,
                    distance_m=0.15,
                    voice_style="whisper",
                ),
            ],
            soundscape=SoundscapeConfig(
                ambient_mix_percent=18.0,
                room_preset="warm_bedroom",
                room_wet_voice=0.03,
            ),
            audio_layers=[
                AudioLayerSpec(asset_id="cc0_rain_roof_cozy", volume_db=-6.0),
            ],
            foley_cues=[
                FoleyCueSpec(
                    asset_id="cc0_fabric_blanket_soft",
                    category="fabric",
                    anchor_segment_index=1,
                    anchor_phase="before",
                ),
            ],
            subtitle_style=SubtitleStyleConfig(mode="bilingual_jp_zh", export_markdown=False),
            video=VideoRenderConfig(
                output_format="audio_only",
                target_lufs=-18.5,
                true_peak_dbtp=-1.5,
                ffmpeg_path=ffmpeg_bin,
            ),
        )

        # Feed wildly mismatched -29.5 dBFS vs -12.1 dBFS clips
        levels = (-29.5, -12.1)

        async def _mock_tts(seg: AsmrSegment, _attempt: int) -> SynthesizedAudio:
            clip = _make_speech_clip(1.4, levels[seg.index], sr=48000, seed=90 + seg.index)
            return SynthesizedAudio(sample_rate=48000, samples=clip)

        job = await pipeline.run(sb, _mock_tts)
        assert job.status == "completed"
        assert job.metrics["normalization_type"] == "strict_linear_scalar"
        assert job.metrics["loudnorm_two_pass_linear"] is True

        manifest_path = Path(job.outputs["wav"]).parent / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["metrics"]["normalization_type"] == "strict_linear_scalar"
        assert manifest["metrics"]["loudnorm_two_pass_linear"] is True

    asyncio.run(_run_e2e())

    # 2. Strict AST purity across ALL 6 calibrated core modules
    core_dir = REPO_ROOT / "asmr_companion" / "core"
    owned_core = [
        core_dir / "video_renderer.py",
        core_dir / "binaural_dsp.py",
        core_dir / "room_acoustics.py",
        core_dir / "soundscape.py",
        core_dir / "pipeline.py",
        core_dir / "models.py",
    ]
    for path in owned_core:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    assert parts[0] not in ("logging", "astrbot", "asmr_companion")
                    assert "astrbot_host" not in parts
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[0]
                assert mod not in ("logging", "astrbot")
                assert "astrbot_host" not in (node.module or "").split(".")
                if node.level == 0:
                    assert mod != "asmr_companion"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "__del__"
