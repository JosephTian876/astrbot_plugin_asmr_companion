"""Unit tests for 48 kHz 3D near-field binaural DSP and procedural soundscapes."""

from __future__ import annotations

import math

import numpy as np

from asmr_companion.core.binaural_dsp import (
    MAX_PEAK_LINEAR,
    BinauralSpatializer,
    apply_breath_softening,
    apply_dynamic_deesser,
    apply_stereo_peak_limiter,
    concatenate_segments_with_pauses,
    resample_audio,
)
from asmr_companion.core.models import (
    AsmrSegment,
    BinauralConfig,
    SoundscapeConfig,
)
from asmr_companion.core.soundscape import (
    apply_sidechain_ducking,
    generate_soundscape,
    mix_voice_and_soundscape,
)


def _make_voice_like_signal(duration_sec: float, sr: int = 48000) -> np.ndarray:
    """Rich harmonic + gentle breath noise signal spanning 180 Hz - 7 kHz."""
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    rng = np.random.default_rng(1234)
    sig = (
        0.22 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.14 * np.sin(2.0 * math.pi * 660.0 * t)
        + 0.10 * np.sin(2.0 * math.pi * 2200.0 * t)
        + 0.08 * np.sin(2.0 * math.pi * 4200.0 * t)
        + 0.04 * rng.standard_normal(n)
    )
    return sig.astype(np.float32)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64))) + 1e-18))


def test_binaural_left_right_ild_and_itd_symmetry() -> None:
    sr = 48000
    mono = _make_voice_like_signal(1.2, sr=sr)
    spatializer = BinauralSpatializer(
        BinauralConfig(
            enabled=True,
            sample_rate=sr,
            deesser_strength=0.0,
            breath_softening=0.0,
            proximity_warmth_db=3.0,
        )
    )

    seg_left = AsmrSegment(
        index=0,
        text_spoken="left ear",
        pan_start_deg=-75.0,
        pan_end_deg=-75.0,
        distance_m=0.22,
    )
    seg_right = AsmrSegment(
        index=1,
        text_spoken="right ear",
        pan_start_deg=75.0,
        pan_end_deg=75.0,
        distance_m=0.22,
    )

    out_left = spatializer.process_segment(mono, sr, seg_left)
    out_right = spatializer.process_segment(mono, sr, seg_right)

    assert out_left.shape == (mono.shape[0], 2)
    assert out_right.shape == (mono.shape[0], 2)
    assert np.all(np.isfinite(out_left))
    assert np.all(np.isfinite(out_right))
    assert float(np.max(np.abs(out_left))) <= MAX_PEAK_LINEAR + 1e-4

    # ILD energy asymmetry: Left-panned must be clearly louder in Left channel (> 4 dB)
    ild_left_db = 20.0 * math.log10(_rms(out_left[:, 0]) / _rms(out_left[:, 1]))
    ild_right_db = 20.0 * math.log10(_rms(out_right[:, 1]) / _rms(out_right[:, 0]))
    assert ild_left_db > 4.0, f"Expected left-ear ILD > 4 dB, got {ild_left_db:.2f} dB"
    assert ild_right_db > 4.0, f"Expected right-ear ILD > 4 dB, got {ild_right_db:.2f} dB"
    assert abs(ild_left_db - ild_right_db) < 0.25

    # ITD lag verification via cross-correlation of broadband impulse burst
    burst = np.zeros(4096, dtype=np.float32)
    rng = np.random.default_rng(7)
    burst[1500:1900] = (rng.standard_normal(400) * np.hanning(400) * 0.4).astype(np.float32)
    st_l = spatializer.render_trajectory(burst, pan_start_deg=-80.0, pan_end_deg=-80.0, distance_start_m=0.35)
    st_r = spatializer.render_trajectory(burst, pan_start_deg=80.0, pan_end_deg=80.0, distance_start_m=0.35)

    # Cross-correlate R against L: positive lag means R arrives AFTER L (L leads!)
    max_lag = 60
    corr_l = [float(np.dot(st_l[:-k or None, 0], st_l[k:, 1])) if k > 0 else float(np.dot(st_l[-k:, 0], st_l[:k or None, 1])) for k in range(-max_lag, max_lag + 1)]
    best_lag_l = int(np.argmax(corr_l)) - max_lag

    corr_r = [float(np.dot(st_r[:-k or None, 0], st_r[k:, 1])) if k > 0 else float(np.dot(st_r[-k:, 0], st_r[:k or None, 1])) for k in range(-max_lag, max_lag + 1)]
    best_lag_r = int(np.argmax(corr_r)) - max_lag

    assert 15 <= best_lag_l <= 45, f"Expected left-ear ITD lag in [15, 45] samples, got {best_lag_l}"
    assert -45 <= best_lag_r <= -15, f"Expected right-ear ITD lag in [-45, -15] samples, got {best_lag_r}"


def test_binaural_near_field_dvf_and_continuous_sweep() -> None:
    sr = 48000
    mono = _make_voice_like_signal(1.5, sr=sr)
    spatializer = BinauralSpatializer(
        BinauralConfig(enabled=True, sample_rate=sr, deesser_strength=0.0, breath_softening=0.0)
    )

    near = spatializer.render_trajectory(mono, pan_start_deg=-65.0, pan_end_deg=-65.0, distance_start_m=0.16)
    far = spatializer.render_trajectory(mono, pan_start_deg=-65.0, pan_end_deg=-65.0, distance_start_m=1.40)

    # Near-field DVF should exaggerate ILD asymmetry compared to far-field at same azimuth
    near_ild_db = 20.0 * math.log10(_rms(near[:, 0]) / _rms(near[:, 1]))
    far_ild_db = 20.0 * math.log10(_rms(far[:, 0]) / _rms(far[:, 1]))
    assert near_ild_db > far_ild_db + 2.0, (
        f"Expected near-field ILD ({near_ild_db:.2f} dB) > far-field ILD ({far_ild_db:.2f} dB) + 2 dB"
    )

    # Continuous sweep from -80° (left) to +80° (right)
    sweep = spatializer.render_trajectory(mono, pan_start_deg=-80.0, pan_end_deg=80.0, distance_start_m=0.25)
    q = sweep.shape[0] // 4
    first_quarter = sweep[:q]
    last_quarter = sweep[-q:]
    assert _rms(first_quarter[:, 0]) > _rms(first_quarter[:, 1]) * 1.4
    assert _rms(last_quarter[:, 1]) > _rms(last_quarter[:, 0]) * 1.4
    assert np.all(np.isfinite(sweep))


def test_dynamic_deesser_attenuates_6800hz_preserves_440hz() -> None:
    sr = 48000
    n = sr  # 1.0 sec
    t = np.arange(n, dtype=np.float64) / float(sr)

    sib_tone = (0.35 * np.sin(2.0 * math.pi * 6800.0 * t)).astype(np.float32)
    vocal_tone = (0.35 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)

    sib_out = apply_dynamic_deesser(sib_tone, sr, strength=0.85)
    vocal_out = apply_dynamic_deesser(vocal_tone, sr, strength=0.85)

    # Measure steady-state middle segment
    s_slice = slice(sr // 5, (4 * sr) // 5)
    sib_cut_db = 20.0 * math.log10(_rms(sib_tone[s_slice]) / _rms(sib_out[s_slice]))
    vocal_delta_db = abs(20.0 * math.log10(_rms(vocal_tone[s_slice]) / _rms(vocal_out[s_slice])))

    assert sib_cut_db > 6.0, f"Expected > 6 dB attenuation at 6.8 kHz, got {sib_cut_db:.2f} dB"
    assert vocal_delta_db < 0.5, f"Expected < 0.5 dB change at 440 Hz, got {vocal_delta_db:.2f} dB"
    assert np.all(np.isfinite(sib_out)) and np.all(np.isfinite(vocal_out))


def test_breath_softening_limiter_resample_and_sofa_fallback() -> None:
    sr = 48000
    hot = _make_voice_like_signal(0.6, sr=sr) * 6.0
    soft = apply_breath_softening(hot, sr, amount=0.7)
    assert abs(float(soft[0])) < 1e-4 and abs(float(soft[-1])) < 1e-4

    stereo_hot = np.stack([hot, hot * 0.8], axis=1)
    limited = apply_stereo_peak_limiter(stereo_hot, sample_rate=sr)
    assert np.all(np.isfinite(limited))
    assert float(np.max(np.abs(limited))) <= MAX_PEAK_LINEAR + 1e-4

    # Resample 24 kHz -> 48 kHz preserves exact expected duration
    mono_24k = _make_voice_like_signal(0.5, sr=24000)
    up_48k = resample_audio(mono_24k, 24000, 48000)
    assert up_48k.shape == (24000,)
    assert np.all(np.isfinite(up_48k))

    # Nonexistent .sofa falls back gracefully and emits structured event
    events: list[tuple[str, dict]] = []
    sp = BinauralSpatializer(
        BinauralConfig(custom_sofa_path="Z:/nonexistent_hrtf_subject.sofa"),
        on_event=lambda name, payload: events.append((name, payload)),
    )
    assert not sp.using_custom_sofa
    assert any(ev[0] == "binaural.sofa_fallback" for ev in events)


def test_soundscape_all_layers_tiling_and_sidechain_ducking() -> None:
    sr = 48000
    cfg = SoundscapeConfig(
        ambient_mix_percent=45.0,
        rain=0.5,
        raindrops=0.45,
        fireplace=0.4,
        wind=0.3,
        fabric=0.35,
        heartbeat=0.5,
        heartbeat_bpm=60.0,
        room_tone=0.2,
        ducking_depth_db=6.0,
        ducking_attack_ms=40.0,
        ducking_release_ms=220.0,
        seed=2026,
    )
    # Request duration > max_tile_sec to exercise seamless periodic tiling
    bed = generate_soundscape(duration_sec=6.0, sample_rate=sr, config=cfg, max_tile_sec=2.0)
    assert bed.shape == (int(6.0 * sr), 2)
    assert np.all(np.isfinite(bed))
    assert float(np.max(np.abs(bed))) <= MAX_PEAK_LINEAR + 1e-4
    # Stereo decorrelation check: L and R must not be identical copies
    diff_rms = _rms(bed[:, 0] - bed[:, 1])
    assert diff_rms > 0.005

    # Sidechain ducking test: active speech in [0.4s..2.0s], silence in [3.2s..5.4s]
    voice = np.zeros_like(bed)
    t_speech = np.arange(int(1.6 * sr), dtype=np.float64) / float(sr)
    speech_wave = (0.28 * np.sin(2.0 * math.pi * 280.0 * t_speech)).astype(np.float32)
    voice[int(0.4 * sr) : int(2.0 * sr), 0] = speech_wave
    voice[int(0.4 * sr) : int(2.0 * sr), 1] = speech_wave

    ducked = apply_sidechain_ducking(
        bed,
        voice,
        sample_rate=sr,
        depth_db=6.0,
        attack_ms=40.0,
        release_ms=200.0,
    )
    assert np.all(np.isfinite(ducked))

    # Compare ambient attenuation ratio during active speech vs silent pause
    speech_win = slice(int(0.8 * sr), int(1.8 * sr))
    pause_win = slice(int(3.5 * sr), int(5.2 * sr))
    ratio_speech = _rms(ducked[speech_win]) / _rms(bed[speech_win])
    ratio_pause = _rms(ducked[pause_win]) / _rms(bed[pause_win])
    duck_delta_db = 20.0 * math.log10(ratio_pause / max(ratio_speech, 1e-9))

    assert duck_delta_db > 4.0, (
        f"Expected sidechain ducking >= 4.0 dB during speech, got {duck_delta_db:.2f} dB"
    )

    mixed = mix_voice_and_soundscape(voice, bed, sample_rate=sr, config=cfg)
    assert mixed.shape == voice.shape
    assert np.all(np.isfinite(mixed))
    assert float(np.max(np.abs(mixed))) <= MAX_PEAK_LINEAR + 1e-4


def test_segment_concatenation_timings_are_sample_accurate() -> None:
    sr = 48000
    s0 = AsmrSegment(index=0, text_spoken="first", pause_after_sec=0.5)
    s1 = AsmrSegment(index=1, text_spoken="second", pause_after_sec=0.0)
    a0 = np.full((sr, 2), 0.1, dtype=np.float32)
    a1 = np.full((sr // 2, 2), 0.1, dtype=np.float32)

    mix, timings = concatenate_segments_with_pauses(
        [a0, a1], [s0, s1], sample_rate=sr, lead_in_sec=0.25, tail_out_sec=0.5
    )
    assert len(timings) == 2
    assert abs(timings[0].start_sec - 0.25) < 1e-4
    assert abs(timings[0].end_sec - 1.25) < 1e-4
    assert abs(timings[1].start_sec - 1.75) < 1e-4
    assert abs(timings[1].end_sec - 2.25) < 1e-4
    assert abs(mix.shape[0] / float(sr) - 2.75) < 1e-3

    # Zero-pause between segments applies smooth equal-power crossfade overlap
    s0_zero = AsmrSegment(index=0, text_spoken="a", pause_after_sec=0.0)
    s1_zero = AsmrSegment(index=1, text_spoken="b", pause_after_sec=0.0)
    mix_xf, timings_xf = concatenate_segments_with_pauses(
        [a0, a1], [s0_zero, s1_zero], sample_rate=sr, crossfade_ms=100.0, lead_in_sec=0.0, tail_out_sec=0.0
    )
    assert timings_xf[1].start_sec < timings_xf[0].end_sec
    assert abs(timings_xf[0].end_sec - timings_xf[1].start_sec - 0.10) < 1e-3
    assert np.all(np.isfinite(mix_xf))
    assert float(np.max(np.abs(mix_xf))) <= MAX_PEAK_LINEAR + 1e-4


def test_curated_presets_and_storyboard_json_roundtrip() -> None:
    from asmr_companion.core.models import BUILTIN_PRESETS, AsmrStoryboard, get_preset, list_presets

    assert set(BUILTIN_PRESETS.keys()) == {
        "sleep_whisper",
        "rainy_fireplace",
        "heartbeat_hug",
        "morning_soft",
    }
    assert len(list_presets()) == 4
    for pid in BUILTIN_PRESETS:
        preset = get_preset(pid)
        sb = preset.build_storyboard(f"测试-{preset.name_zh}", role_name="测试角色")
        restored = AsmrStoryboard.from_dict(sb.to_dict())
        assert restored.title == sb.title
        assert restored.preset_id == pid
        assert len(restored.segments) == len(sb.segments)
