"""Comprehensive V2.0 Acoustic Realism & Neumann KU100 DSP verification tests.

Verifies:
- Authentic Apache-2.0 SADIE II Neumann KU100 3D float32 HRIR core (ITD/ILD,
  pinna notches, elevation notch migration, L/R physical micro-asymmetry,
  THIRD_PARTY_NOTICES.md attribution)
- 3-tier HRTF priority cascade (custom .sofa via h5py/netCDF4 + UNC guard ->
  built-in KU100 -> analytical fallback)
- Pure-NumPy Rigid-Sphere Distance Variation Function (Kan, Jin & van Schaik 2009)
  near-field ILD deepening at 0.08m vs 1.5m & 0.05m finite safety
- Native binaural passthrough (`passthrough_binaural`) zero double-HRTF +
  exact `mirror_ears` L/R swap + `stereo_bed` + `hrtf_mono`
- Static Mid/Side spectral carving (`apply_static_ms_carve`): Mid-only -2.5 dB
  dip @ 2500 Hz + 70 Hz HPF, unchanged Side energy, time-invariant constant envelope
- Constant ASMR mixing default (`ducking_depth_db=0.0`, `mix_mode="constant_carve"`)
  with zero temporal pumping vs optional `"podcast_ducking"`
- 1st/2nd-order Shoebox ISM early-reflection room glue (`apply_room_early_reflections`)
- Equal-power quarter-sine seamless looping (`build_seamless_loop`) energy
  flatness across seam (< 0.5 dB variance)
- Polymetric prime-length multi-layer bed non-repetition (`mix_polymetric_layers`)
- Segment-anchored 3D foley timeline compositor (`render_foley_events_track`)
- Strict AST clean-room purity across all acoustic core modules
"""

from __future__ import annotations

import ast
import math
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from asmr_companion.core.binaural_dsp import (
    MAX_PEAK_LINEAR,
    BinauralSpatializer,
    SegmentTiming,
    compute_rigid_sphere_dvf,
    get_builtin_ku100_asset_path,
    load_builtin_ku100_hrtf,
    load_sofa_hrtf,
    process_spatial_track,
)
from asmr_companion.core.models import BinauralConfig, SoundscapeConfig
from asmr_companion.core.room_acoustics import (
    ROOM_PRESETS,
    apply_room_early_reflections,
    apply_static_ms_carve,
    generate_shoebox_rir,
)
from asmr_companion.core.soundscape import (
    DEFAULT_DUCKING_DEPTH_DB,
    DEFAULT_MIX_MODE,
    FoleyEvent,
    PolymetricLayer,
    apply_sidechain_ducking,
    build_seamless_loop,
    generate_soundscape_stereo,
    mix_polymetric_layers,
    mix_voice_and_soundscape,
    render_foley_events_track,
    select_coprime_loop_lengths,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64))) + 1e-18))


def _band_rms(x: np.ndarray, sr: int, f_lo: float, f_hi: float) -> float:
    arr = np.asarray(x, dtype=np.float64)
    n = arr.shape[0]
    spec = np.fft.rfft(arr * np.hanning(n))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    mask = (freqs >= f_lo) & (freqs <= f_hi)
    return float(np.sqrt(np.mean(np.abs(spec[mask]) ** 2) + 1e-18))


def _cross_corr_lag(sig_l: np.ndarray, sig_r: np.ndarray, max_lag: int = 64) -> int:
    """Return lag k maximizing dot(L, shift(R, k)); positive => R arrives after L."""
    a = sig_l.astype(np.float64)
    b = sig_r.astype(np.float64)
    best_lag = 0
    best_val = -1e30
    for k in range(-max_lag, max_lag + 1):
        if k > 0:
            val = float(np.dot(a[:-k], b[k:]))
        elif k < 0:
            val = float(np.dot(a[-k:], b[:k]))
        else:
            val = float(np.dot(a, b))
        if val > best_val:
            best_val = val
            best_lag = k
    return best_lag


def test_ku100_3d_npz_authenticity_itd_ild_pinna_notches_and_notices() -> None:
    asset = get_builtin_ku100_asset_path()
    assert asset.is_file(), f"Missing baked KU100 asset: {asset}"
    # Lossless float32 7-ring x 72-az x 256-tap compressed asset fits comfortably under 1 MiB
    size_bytes = asset.stat().st_size
    assert 300_000 <= size_bytes <= 1_000_000, f"Unexpected KU100 3D asset size: {size_bytes}"

    hrtf = load_builtin_ku100_hrtf(48000)
    assert hrtf is not None
    assert hrtf.sample_rate == 48000
    assert hrtf.source_kind == "builtin_ku100"
    assert hrtf.hrir_left.dtype == np.float32
    assert hrtf.hrir_right.dtype == np.float32
    assert hrtf.elevations_deg is not None
    assert list(hrtf.elevations_deg) == [-45.0, -30.0, -15.0, 0.0, 15.0, 30.0, 45.0]
    assert hrtf.azimuths_deg.shape == (72,)
    assert hrtf.hrir_left.shape == (7, 72, 256)
    assert hrtf.hrir_right.shape == (7, 72, 256)
    assert abs(hrtf.reference_distance_m - 1.2) < 1e-3
    assert hrtf.metadata.get("license") == "Apache-2.0"
    assert "University of York" in str(hrtf.metadata.get("copyright", ""))
    assert hrtf.metadata.get("dataset") == "SADIE II"

    # Horizontal plane index (el = 0°)
    el0 = int(np.argmin(np.abs(hrtf.elevations_deg - 0.0)))
    az_left = int(np.argmin(np.abs(hrtf.azimuths_deg - (-90.0))))
    az_right = int(np.argmin(np.abs(hrtf.azimuths_deg - 90.0)))
    az_front = int(np.argmin(np.abs(hrtf.azimuths_deg - 0.0)))

    l_at_left = hrtf.hrir_left[el0, az_left]
    r_at_left = hrtf.hrir_right[el0, az_left]
    l_at_right = hrtf.hrir_left[el0, az_right]
    r_at_right = hrtf.hrir_right[el0, az_right]

    # Genuine strong KU100 broadband ILD at ±90° (> 12 dB)
    ild_left_db = 20.0 * math.log10(_rms(l_at_left) / _rms(r_at_left))
    ild_right_db = 20.0 * math.log10(_rms(r_at_right) / _rms(l_at_right))
    assert ild_left_db > 12.0, f"Expected KU100 left-ear ILD > 12 dB, got {ild_left_db:.2f}"
    assert ild_right_db > 12.0, f"Expected KU100 right-ear ILD > 12 dB, got {ild_right_db:.2f}"

    # Genuine KU100 ITD (~35-48 samples @ 48 kHz)
    lag_left = _cross_corr_lag(l_at_left, r_at_left)
    lag_right = _cross_corr_lag(l_at_right, r_at_right)
    assert 30 <= lag_left <= 52, f"Unexpected KU100 left ITD lag: {lag_left}"
    assert -52 <= lag_right <= -30, f"Unexpected KU100 right ITD lag: {lag_right}"

    # Genuine physical L/R dummy-head micro-asymmetry (NOT synthetic mirrored copy)
    assert not np.allclose(l_at_left, r_at_right, atol=1e-3)

    # Blauert directional pinna notch migrates upward from el=-45° to el=+45° at az=0°
    freqs = np.fft.rfftfreq(4096, d=1.0 / 48000.0)
    band = (freqs >= 5000.0) & (freqs <= 13000.0)
    el_neg45 = int(np.argmin(np.abs(hrtf.elevations_deg - (-45.0))))
    el_pos45 = int(np.argmin(np.abs(hrtf.elevations_deg - 45.0)))
    h_low_el = np.abs(np.fft.rfft(hrtf.hrir_left[el_neg45, az_front], n=4096))
    h_high_el = np.abs(np.fft.rfft(hrtf.hrir_left[el_pos45, az_front], n=4096))
    notch_low = float(freqs[band][int(np.argmin(h_low_el[band]))])
    notch_high = float(freqs[band][int(np.argmin(h_high_el[band]))])
    assert notch_high > notch_low + 2000.0, (
        f"Expected elevation pinna notch migration: el=-45° ({notch_low:.0f} Hz) < el=+45° ({notch_high:.0f} Hz)"
    )

    # Full Apache-2.0 attribution in THIRD_PARTY_NOTICES.md
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Apache License" in notices and "Version 2.0" in notices
    assert "University of York" in notices
    assert "SADIE II" in notices
    assert "ku100_hrir_3d_48k.npz" in notices
    assert "10.3390/app8112029" in notices

    # 44.1 kHz automatic resampling of built-in KU100 works cleanly
    hrtf_44k = load_builtin_ku100_hrtf(44100)
    assert hrtf_44k is not None and hrtf_44k.sample_rate == 44100


def test_hrtf_cascade_h5py_netcdf4_loaders_and_unc_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default spatializer selects bundled KU100
    sp_default = BinauralSpatializer(BinauralConfig(sample_rate=48000))
    assert sp_default.hrtf_backend == "builtin_ku100"
    assert sp_default.using_builtin_ku100 is True
    assert sp_default.using_custom_sofa is False

    # Opt-out falls back cleanly to analytical
    sp_ana = BinauralSpatializer(BinauralConfig(sample_rate=48000), use_builtin_ku100=False)
    assert sp_ana.hrtf_backend == "analytical"
    assert sp_ana.using_builtin_ku100 is False
    assert sp_ana.using_custom_sofa is False

    # UNC guard rejects all UNC / mixed-slash / NUL paths before touching filesystem
    for bad in (r"\\evil\share\ku100.sofa", r"\/evil\share\ku100.sofa", "bad\x00.sofa"):
        evs: list[tuple[str, dict]] = []
        assert load_sofa_hrtf(bad, 48000, on_event=lambda n, d: evs.append((n, d))) is None
        assert any(d.get("reason") == "unc_path_rejected" for _, d in evs)

    # Build a synthetic dummy .sofa file and test Loader #3 (h5py) and Loader #4 (netCDF4)
    dummy_sofa = tmp_path / "synthetic_test.sofa"
    dummy_sofa.write_bytes(b"HDF5_MOCK")

    n_az = 12
    sofa_az = np.linspace(0.0, 330.0, n_az, dtype=np.float64)
    positions = np.column_stack([sofa_az, np.zeros(n_az), np.full(n_az, 1.4)])
    ir = np.zeros((n_az, 2, 128), dtype=np.float64)
    ir[:, 0, 32] = 0.8
    ir[:, 1, 32] = 0.8
    # Make SOFA +90° (left) louder in left channel
    idx_90 = int(np.argmin(np.abs(sofa_az - 90.0)))
    ir[idx_90, 0, 28] = 1.0
    ir[idx_90, 1, 52] = 0.35

    # Mock h5py loader (#3) while ensuring sofar/pysofaconventions are absent
    fake_h5py = types.ModuleType("h5py")

    class _FakeH5File:
        def __init__(self, _path: str, _mode: str) -> None:
            self._data = {
                "SourcePosition": positions,
                "Data.IR": ir,
                "Data.SamplingRate": np.array([48000.0]),
            }

        def __enter__(self) -> _FakeH5File:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def __getitem__(self, key: str) -> np.ndarray:
            return self._data[key]

    fake_h5py.File = _FakeH5File  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sofar", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "pysofaconventions", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "h5py", fake_h5py)

    loaded_h5 = load_sofa_hrtf(str(dummy_sofa), 48000)
    assert loaded_h5 is not None
    assert abs(loaded_h5.reference_distance_m - 1.4) < 1e-4

    sp_custom = BinauralSpatializer(BinauralConfig(custom_sofa_path=str(dummy_sofa)))
    assert sp_custom.using_custom_sofa is True
    assert sp_custom.hrtf_backend == "custom_sofa"

    # Mock netCDF4 loader (#4) when h5py is also unavailable
    fake_nc = types.ModuleType("netCDF4")

    class _FakeDataset:
        def __init__(self, _path: str, _mode: str) -> None:
            self.variables = {
                "SourcePosition": positions,
                "Data.IR": ir,
                "Data.SamplingRate": np.array([48000.0]),
            }

        def close(self) -> None:
            return None

    fake_nc.Dataset = _FakeDataset  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "h5py", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "netCDF4", fake_nc)

    loaded_nc = load_sofa_hrtf(str(dummy_sofa), 48000)
    assert loaded_nc is not None
    assert loaded_nc.sample_rate == 48000


def test_rigid_sphere_dvf_nearfield_ild_at_008m_vs_15m_and_3d_elevation() -> None:
    sr = 48000
    freqs = np.fft.rfftfreq(1024, d=1.0 / float(sr))

    # 1. Exact identity at reference distance 1.2m
    dvf_ref_l, dvf_ref_r = compute_rigid_sphere_dvf(
        np.array([-75.0]), np.array([1.2]), freqs, ref_distance_m=1.2
    )
    assert np.allclose(dvf_ref_l, 1.0 + 0.0j, atol=1e-6)
    assert np.allclose(dvf_ref_r, 1.0 + 0.0j, atol=1e-6)

    # 2. Pure DVF ILD gain at 0.08m vs 1.5m (including authentic low-frequency 250 Hz near-field ILD!)
    dvf_008_l, dvf_008_r = compute_rigid_sphere_dvf(
        np.array([-80.0]), np.array([0.08]), freqs, ref_distance_m=1.2
    )
    dvf_150_l, dvf_150_r = compute_rigid_sphere_dvf(
        np.array([-80.0]), np.array([1.50]), freqs, ref_distance_m=1.2
    )
    assert np.all(np.isfinite(dvf_008_l)) and np.all(np.isfinite(dvf_008_r))
    k_250 = int(np.argmin(np.abs(freqs - 250.0)))
    k_2000 = int(np.argmin(np.abs(freqs - 2000.0)))
    ild_lf_008 = 20.0 * math.log10(abs(dvf_008_l[0, k_250]) / abs(dvf_008_r[0, k_250]))
    ild_lf_150 = 20.0 * math.log10(abs(dvf_150_l[0, k_250]) / abs(dvf_150_r[0, k_250]))
    ild_mf_008 = 20.0 * math.log10(abs(dvf_008_l[0, k_2000]) / abs(dvf_008_r[0, k_2000]))
    ild_mf_150 = 20.0 * math.log10(abs(dvf_150_l[0, k_2000]) / abs(dvf_150_r[0, k_2000]))
    assert ild_lf_008 > ild_lf_150 + 10.0, f"Expected LF near-field ILD boost > 10 dB, got {ild_lf_008 - ild_lf_150:.2f}"
    assert ild_mf_008 > ild_mf_150 + 10.0, f"Expected MF near-field ILD boost > 10 dB, got {ild_mf_008 - ild_mf_150:.2f}"

    # 3. Ultra-close 0.05m end-to-end render through KU100 stays finite and deepens ILD dramatically
    rng = np.random.default_rng(100)
    n = sr
    t = np.arange(n, dtype=np.float64) / float(sr)
    voice = (
        0.25 * np.sin(2.0 * math.pi * 240.0 * t)
        + 0.16 * np.sin(2.0 * math.pi * 850.0 * t)
        + 0.10 * np.sin(2.0 * math.pi * 2600.0 * t)
        + 0.05 * rng.standard_normal(n)
    ).astype(np.float32)

    sp = BinauralSpatializer(BinauralConfig(sample_rate=sr, proximity_warmth_db=2.0))
    assert sp.using_builtin_ku100
    out_005 = sp.render_trajectory(voice, pan_start_deg=-75.0, pan_end_deg=-75.0, distance_start_m=0.05)
    out_008 = sp.render_trajectory(voice, pan_start_deg=-75.0, pan_end_deg=-75.0, distance_start_m=0.08)
    out_150 = sp.render_trajectory(voice, pan_start_deg=-75.0, pan_end_deg=-75.0, distance_start_m=1.50)

    assert np.all(np.isfinite(out_005)) and np.all(np.isfinite(out_008)) and np.all(np.isfinite(out_150))
    ild_008 = 20.0 * math.log10(_rms(out_008[:, 0]) / _rms(out_008[:, 1]))
    ild_150 = 20.0 * math.log10(_rms(out_150[:, 0]) / _rms(out_150[:, 1]))
    assert ild_008 > ild_150 + 8.0, (
        f"Expected KU100+DVF ILD at 0.08m ({ild_008:.2f} dB) > 1.5m ({ild_150:.2f} dB) + 8 dB"
    )

    # 4. 3D elevation rendering produces genuine distinct high-frequency spectral coloration
    noise = (0.12 * rng.standard_normal(sr)).astype(np.float32)
    out_below = sp.render_trajectory(
        noise, pan_start_deg=0.0, pan_end_deg=0.0, distance_start_m=0.8, elevation_start_deg=-35.0
    )
    out_above = sp.render_trajectory(
        noise, pan_start_deg=0.0, pan_end_deg=0.0, distance_start_m=0.8, elevation_start_deg=40.0
    )
    spec_diff_db = abs(
        20.0 * math.log10(
            _band_rms(out_above[:, 0], sr, 6500.0, 8200.0)
            / _band_rms(out_below[:, 0], sr, 6500.0, 8200.0)
        )
    )
    assert spec_diff_db > 1.5, f"Expected distinct 3D elevation pinna cue (> 1.5 dB), got {spec_diff_db:.2f} dB"


def test_passthrough_binaural_zero_double_hrtf_and_mirror_ears() -> None:
    sr = 48000
    n = sr // 2
    t = np.arange(n, dtype=np.float64) / float(sr)
    # Distinct native binaural stereo: 440 Hz strictly on Left, 1320 Hz strictly on Right
    native_ku100 = np.stack(
        [
            0.30 * np.sin(2.0 * math.pi * 440.0 * t),
            0.30 * np.sin(2.0 * math.pi * 1320.0 * t),
        ],
        axis=1,
    ).astype(np.float32)

    sp = BinauralSpatializer(BinauralConfig(sample_rate=sr))
    passed = sp.process_spatial_track(
        native_ku100,
        sr,
        spatial_mode="passthrough_binaural",
        pan_start_deg=-80.0,  # MUST be ignored in passthrough mode!
        distance_start_m=0.10,
        mirror_ears=False,
    )
    # Exact bit-faithful preservation (zero mono downmix, zero double-HRTF bleed!)
    assert np.allclose(passed, native_ku100, atol=1e-5)

    mirrored = process_spatial_track(
        native_ku100,
        sr,
        spatial_mode="passthrough_binaural",
        mirror_ears=True,
        spatializer=sp,
    )
    # Exact L/R swap
    assert np.allclose(mirrored[:, 0], native_ku100[:, 1], atol=1e-5)
    assert np.allclose(mirrored[:, 1], native_ku100[:, 0], atol=1e-5)

    # stereo_bed preserves separation & applies gentle width/balance cleanly
    mono_collapsed = sp.process_spatial_track(
        native_ku100, sr, spatial_mode="stereo_bed", stereo_width=0.0
    )
    assert np.allclose(mono_collapsed[:, 0], mono_collapsed[:, 1], atol=1e-5)

    bal_left = sp.process_spatial_track(
        native_ku100, sr, spatial_mode="stereo_bed", stereo_balance=-0.8
    )
    assert _rms(bal_left[:, 0]) > _rms(bal_left[:, 1]) * 2.0

    # hrtf_mono spatializes mono & mirror_ears flips ear dominance
    mono_src = (0.25 * np.sin(2.0 * math.pi * 500.0 * t)).astype(np.float32)
    hrtf_l = sp.process_spatial_track(
        mono_src, sr, spatial_mode="hrtf_mono", pan_start_deg=-75.0, distance_start_m=0.20
    )
    hrtf_l_mir = sp.process_spatial_track(
        mono_src,
        sr,
        spatial_mode="hrtf_mono",
        pan_start_deg=-75.0,
        distance_start_m=0.20,
        mirror_ears=True,
    )
    assert _rms(hrtf_l[:, 0]) > _rms(hrtf_l[:, 1]) * 2.0
    assert _rms(hrtf_l_mir[:, 1]) > _rms(hrtf_l_mir[:, 0]) * 2.0


def test_static_ms_carve_mid_dip_unchanged_side_and_constant_envelope() -> None:
    sr = 48000
    dur = 3.0
    n = int(dur * sr)
    rng = np.random.default_rng(2026)

    # Independent Mid & Side stationary broadband stereo noise
    mid_in = (0.12 * rng.standard_normal(n)).astype(np.float64)
    side_in = (0.10 * rng.standard_normal(n)).astype(np.float64)
    stereo_in = np.stack([mid_in + side_in, mid_in - side_in], axis=1).astype(np.float32)

    carved = apply_static_ms_carve(
        stereo_in,
        sr,
        carve_db=-2.5,
        center_hz=2500.0,
        q=1.0,
        mid_hpf_hz=70.0,
    )
    assert carved.shape == stereo_in.shape
    assert np.all(np.isfinite(carved))

    mid_out = 0.5 * (carved[:, 0].astype(np.float64) + carved[:, 1].astype(np.float64))
    side_out = 0.5 * (carved[:, 0].astype(np.float64) - carved[:, 1].astype(np.float64))

    # 1. Side channel is 100% preserved untouched (even around 2500 Hz & 40 Hz!)
    side_err = float(np.max(np.abs(side_out - side_in)))
    assert side_err < 1e-4, f"Side channel was modified! max_err={side_err}"

    # 2. Mid channel has exact ~-2.5 dB bell carve at 2500 Hz
    s_inner = slice(sr // 4, n - sr // 4)
    dip_2500_db = 20.0 * math.log10(
        _band_rms(mid_out[s_inner], sr, 2300.0, 2700.0)
        / _band_rms(mid_in[s_inner], sr, 2300.0, 2700.0)
    )
    assert -2.85 <= dip_2500_db <= -2.15, f"Expected Mid 2500 Hz dip ~ -2.5 dB, got {dip_2500_db:.2f} dB"

    # 3. Mid channel at 450 Hz is barely touched (< 0.4 dB)
    delta_450_db = abs(
        20.0 * math.log10(
            _band_rms(mid_out[s_inner], sr, 350.0, 550.0)
            / _band_rms(mid_in[s_inner], sr, 350.0, 550.0)
        )
    )
    assert delta_450_db < 0.45, f"Expected Mid 450 Hz flat (< 0.45 dB), got {delta_450_db:.2f} dB"

    # 4. Mid 70 Hz HPF attenuates sub-55 Hz rumble cleanly
    hpf_cut_db = 20.0 * math.log10(
        _band_rms(mid_out[s_inner], sr, 20.0, 55.0)
        / _band_rms(mid_in[s_inner], sr, 20.0, 55.0)
    )
    assert hpf_cut_db < -3.5, f"Expected Mid 70 Hz HPF cut < -3.5 dB below 55 Hz, got {hpf_cut_db:.2f} dB"

    # 5. Strictly time-invariant: envelope stays constant over time
    t = np.arange(n, dtype=np.float64) / float(sr)
    const_tone = np.stack(
        [0.2 * np.sin(2.0 * math.pi * 2500.0 * t), 0.2 * np.sin(2.0 * math.pi * 2500.0 * t)],
        axis=1,
    ).astype(np.float32)
    carved_tone = apply_static_ms_carve(const_tone, sr, carve_db=-3.0, center_hz=2500.0, q=1.0)
    w_rms = [
        _rms(carved_tone[k * (sr // 4) : (k + 1) * (sr // 4)])
        for k in range(1, 11)
    ]
    var_db = 20.0 * math.log10(max(w_rms) / max(min(w_rms), 1e-12))
    assert var_db < 0.05, f"Expected strictly time-invariant carve (< 0.05 dB), got {var_db:.3f} dB"


def test_constant_asmr_mix_default_zero_pumping_vs_podcast_ducking() -> None:
    assert DEFAULT_DUCKING_DEPTH_DB == 0.0
    assert DEFAULT_MIX_MODE == "constant_carve"

    sr = 48000
    n = int(4.0 * sr)
    t = np.arange(n, dtype=np.float64) / float(sr)

    # Constant stationary stereo rain-like bed
    rng = np.random.default_rng(77)
    bed = (0.06 * rng.standard_normal((n, 2))).astype(np.float32)

    # Voice active ONLY in [0.5s .. 1.8s], completely silent in [2.5s .. 3.8s]
    voice = np.zeros((n, 2), dtype=np.float32)
    s0, s1 = int(0.5 * sr), int(1.8 * sr)
    v_wave = (0.22 * np.sin(2.0 * math.pi * 300.0 * t[s0:s1])).astype(np.float32)
    voice[s0:s1, 0] = v_wave
    voice[s0:s1, 1] = v_wave

    # Default apply_sidechain_ducking has depth_db=0.0 -> zero pumping!
    unchanged_duck = apply_sidechain_ducking(bed, voice, sample_rate=sr)
    assert np.allclose(unchanged_duck, bed, atol=1e-6)

    # Default mix_voice_and_soundscape uses "constant_carve":
    # subtracting voice yields a 100% constant ambient level during speech vs silence!
    cfg = SoundscapeConfig(ambient_mix_percent=40.0, ducking_depth_db=6.0)
    mix_default = mix_voice_and_soundscape(voice, bed, sample_rate=sr, config=cfg)
    amb_residual = mix_default - voice
    rms_during_speech = _rms(amb_residual[int(0.8 * sr) : int(1.6 * sr)])
    rms_during_silence = _rms(amb_residual[int(2.7 * sr) : int(3.5 * sr)])
    pumping_db = abs(20.0 * math.log10(rms_during_silence / max(rms_during_speech, 1e-12)))
    assert pumping_db < 0.25, f"Default constant_carve must have ZERO pumping, got {pumping_db:.2f} dB"

    # Legacy podcast_ducking mode still ducks cleanly when explicitly chosen
    mix_duck = mix_voice_and_soundscape(
        voice, bed, sample_rate=sr, config=cfg, mix_mode="podcast_ducking"
    )
    amb_duck_res = mix_duck - voice
    duck_ratio_db = 20.0 * math.log10(
        _rms(amb_duck_res[int(2.7 * sr) : int(3.5 * sr)])
        / max(_rms(amb_duck_res[int(0.8 * sr) : int(1.6 * sr)]), 1e-12)
    )
    assert duck_ratio_db > 3.5, f"Expected podcast_ducking > 3.5 dB, got {duck_ratio_db:.2f} dB"

    # Backward-compatible generate_soundscape_stereo alias
    bed_gen = generate_soundscape_stereo(1.0, sample_rate=sr, config=cfg)
    assert bed_gen.shape == (sr, 2)


def test_shoebox_early_reflections_presets_finite_and_bounded() -> None:
    sr = 48000
    assert set(ROOM_PRESETS.keys()) == {"warm_bedroom", "wooden_cabin", "quiet_studio", "off"}

    # Left-ear impulse burst to verify physical early reflections + opposite-wall externalization
    impulse = np.zeros((sr, 2), dtype=np.float32)
    impulse[1000, 0] = 0.5

    off_out = apply_room_early_reflections(impulse, sr, room_preset="off")
    assert np.allclose(off_out, impulse, atol=1e-7)

    for preset_id in ("warm_bedroom", "wooden_cabin", "quiet_studio"):
        rir = generate_shoebox_rir(sr, room_preset=preset_id, source_azimuth_deg=-45.0)
        assert rir.ndim == 2 and rir.shape[1] == 2
        assert np.all(np.isfinite(rir))
        # Unit-bounded RIR energy
        rir_energy = float(np.sum(rir.astype(np.float64) ** 2))
        assert 1.5 <= rir_energy <= 2.5

        out_voice = apply_room_early_reflections(
            impulse, sr, room_preset=preset_id, role="voice", source_azimuth_deg=-60.0
        )
        out_amb = apply_room_early_reflections(
            impulse, sr, room_preset=preset_id, role="ambient"
        )
        assert out_voice.shape == impulse.shape
        assert np.all(np.isfinite(out_voice)) and np.all(np.isfinite(out_amb))
        assert float(np.max(np.abs(out_voice))) <= 0.65
        assert float(np.max(np.abs(out_amb))) <= 0.65

        # Opposite-ear reflection energy exists in 5..80 ms (externalization cue!)
        opp_early = out_voice[1000 + int(0.005 * sr) : 1000 + int(0.080 * sr), 1]
        assert _rms(opp_early) > 1e-4

        # Ambient room wet is deeper than dry close-ear voice wet
        tail_slice = slice(1000 + int(0.015 * sr), 1000 + int(0.180 * sr))
        assert _rms(out_amb[tail_slice]) > _rms(out_voice[tail_slice]) * 1.5


def test_seamless_loop_equal_power_energy_flatness_across_seam() -> None:
    sr = 48000
    clip_sec = 10.0
    n_clip = int(clip_sec * sr)
    rng = np.random.default_rng(4242)

    # Stationary stereo rain-like noise with deliberate fade-in/out edges to test interior trim
    clip = (0.10 * rng.standard_normal((n_clip, 2))).astype(np.float64)
    edge = int(0.15 * sr)
    clip[:edge] *= np.linspace(0.0, 1.0, edge)[:, np.newaxis]
    clip[-edge:] *= np.linspace(1.0, 0.0, edge)[:, np.newaxis]

    target_sec = 28.0
    looped = build_seamless_loop(
        clip.astype(np.float32),
        sample_rate=sr,
        duration_sec=target_sec,
        crossfade_sec=2.5,
        trim_edge_sec=0.20,
        search_window_sec=1.0,
    )
    assert looped.shape == (int(target_sec * sr), 2)
    assert np.all(np.isfinite(looped))

    # Measure sliding 0.5-second RMS energy across the entire 28s looped output (covering >= 3 seams!)
    win = int(0.5 * sr)
    n_wins = looped.shape[0] // win
    win_rms_db = [
        20.0 * math.log10(_rms(looped[i * win : (i + 1) * win]))
        for i in range(n_wins)
    ]
    spread_db = max(win_rms_db) - min(win_rms_db)
    assert spread_db < 0.50, (
        f"Expected seamless equal-power loop energy variance < 0.5 dB across seams, got {spread_db:.3f} dB"
    )


def test_polymetric_prime_layer_non_repetition() -> None:
    # 1. Verify prime selection gives 37s, 29s, 19s -> LCM = 20,387s (> 5.6 hours!)
    periods = select_coprime_loop_lengths([42.0, 32.5, 24.0], crossfade_sec=3.0)
    assert periods == [37.0, 29.0, 19.0]
    lcm_sec = math.lcm(37, 29, 19)
    assert lcm_sec == 20387 and lcm_sec > 5 * 3600

    # Larger 34s clip upgrades cleanly to 31s prime -> 37 * 31 * 19 = 21,793s (> 6 hours)
    assert select_coprime_loop_lengths([42.0, 34.0, 24.0], crossfade_sec=3.0) == [37.0, 31.0, 19.0]

    # 2. Mix 3 distinct polymetric layers over 24 seconds and confirm non-repetition
    sr = 24000  # fast test SR
    rng = np.random.default_rng(999)
    layer_a = PolymetricLayer(
        audio=(0.08 * rng.standard_normal((int(8.5 * sr), 2))).astype(np.float32),
        sample_rate=sr,
        name="rain",
        crossfade_sec=1.0,
    )
    layer_b = PolymetricLayer(
        audio=(0.08 * rng.standard_normal((int(6.5 * sr), 2))).astype(np.float32),
        sample_rate=sr,
        name="fire",
        spatial_mode="hrtf_mono",
        pan_deg=-45.0,
        distance_m=0.80,
        crossfade_sec=1.0,
    )
    layer_c = PolymetricLayer(
        audio=(0.08 * rng.standard_normal((int(4.5 * sr), 2))).astype(np.float32),
        sample_rate=sr,
        name="wind",
        crossfade_sec=0.8,
    )

    meta: dict = {}
    mixed = mix_polymetric_layers(
        [layer_a, layer_b, layer_c],
        duration_sec=24.0,
        sample_rate=sr,
        crossfade_sec=1.0,
        fallback_config=SoundscapeConfig(ambient_mix_percent=20.0, room_tone=0.3, rain=0.0, raindrops=0.0, wind=0.0, fabric=0.0),
        out_metadata=meta,
    )
    assert mixed.shape == (int(24.0 * sr), 2)
    assert np.all(np.isfinite(mixed))
    assert float(np.max(np.abs(mixed))) <= MAX_PEAK_LINEAR + 1e-4

    # Distinct coprime prime periods [7, 5, 3] -> LCM = 105 seconds (> 24s!)
    assert meta["layer_periods_sec"] == [7.0, 5.0, 3.0]
    assert meta["combined_repeat_lcm_sec"] == 105.0

    # Verify waveform does NOT repeat identically at any individual layer period (7s, 5s, 3s)
    mono = 0.5 * (mixed[:, 0].astype(np.float64) + mixed[:, 1].astype(np.float64))
    probe = mono[int(2.0 * sr) : int(5.0 * sr)]
    for p_sec in (3.0, 5.0, 7.0):
        shifted = mono[int((2.0 + p_sec) * sr) : int((5.0 + p_sec) * sr)]
        corr = float(np.dot(probe, shifted) / (np.linalg.norm(probe) * np.linalg.norm(shifted) + 1e-12))
        assert corr < 0.75, f"Polymetric mix repeated too strongly at lag {p_sec}s (corr={corr:.3f})"


def test_foley_events_timeline_anchors_patterns_and_pan_sweep() -> None:
    sr = 48000
    total_sec = 8.0
    total_samples = int(total_sec * sr)

    timings = [
        SegmentTiming(
            index=0,
            start_sample=int(1.0 * sr),
            end_sample=int(2.5 * sr),
            start_sec=1.0,
            end_sec=2.5,
            text_primary="seg0",
            text_secondary="",
            emotion="whisper",
            pan_start_deg=-40.0,
            pan_end_deg=-20.0,
            distance_m=0.25,
        ),
        SegmentTiming(
            index=1,
            start_sample=int(4.0 * sr),
            end_sample=int(5.5 * sr),
            start_sec=4.0,
            end_sec=5.5,
            text_primary="seg1",
            text_secondary="",
            emotion="whisper",
            pan_start_deg=20.0,
            pan_end_deg=40.0,
            distance_m=0.25,
        ),
    ]

    # Short distinct foley burst (0.4s)
    t_short = np.arange(int(0.4 * sr), dtype=np.float64) / float(sr)
    burst = (0.35 * np.sin(2.0 * math.pi * 1200.0 * t_short)).astype(np.float32)

    # Longer sweeping brush clip (1.2s)
    t_sweep = np.arange(int(1.2 * sr), dtype=np.float64) / float(sr)
    sweep_clip = (
        0.25 * np.sin(2.0 * math.pi * 800.0 * t_sweep)
        + 0.12 * np.sin(2.0 * math.pi * 2400.0 * t_sweep)
    ).astype(np.float32)

    events = [
        # 1. "before" seg 0 (starts at 1.0 - 0.4 = 0.6s .. 1.0s)
        FoleyEvent(
            audio=burst,
            sample_rate=sr,
            anchor_segment_index=0,
            anchor_phase="before",
            spatial_mode="hrtf_mono",
            pan_start_deg=-70.0,
            distance_start_m=0.20,
            name="page_before",
        ),
        # 2. "after_pause" after seg 0 (starts at 2.5 + 0.1 = 2.6s) with continuous pan sweep -80 -> +80!
        FoleyEvent(
            audio=sweep_clip,
            sample_rate=sr,
            anchor_segment_index=0,
            anchor_phase="after_pause",
            offset_sec=0.1,
            spatial_mode="hrtf_mono",
            pan_start_deg=-80.0,
            pan_end_deg=80.0,
            distance_start_m=0.22,
            distance_end_m=0.18,
            name="feather_sweep",
        ),
        # 3. "span_segments" rhythmic taps from seg 1 across end of timeline
        FoleyEvent(
            audio=burst[: int(0.15 * sr)],
            sample_rate=sr,
            anchor_segment_index=1,
            anchor_phase="span_segments",
            offset_sec=0.0,
            repeat_pattern="rhythmic",
            repeat_interval_sec=0.5,
            repeat_count=4,
            spatial_mode="passthrough_binaural",
            mirror_ears=True,
            name="rhythmic_taps",
        ),
        # 4. "organic_interval" deterministic irregular taps
        FoleyEvent(
            audio=burst[: int(0.10 * sr)],
            sample_rate=sr,
            anchor_segment_index=None,
            offset_sec=6.2,
            repeat_pattern="organic_interval",
            repeat_interval_sec=0.45,
            repeat_count=3,
            organic_jitter=0.3,
            seed=555,
            spatial_mode="stereo_bed",
            name="organic_rustle",
        ),
    ]

    track = render_foley_events_track(
        events,
        total_samples=total_samples,
        sample_rate=sr,
        segment_timings=timings,
        room_preset="warm_bedroom",
    )
    assert track.shape == (total_samples, 2)
    assert np.all(np.isfinite(track))
    assert float(np.max(np.abs(track))) <= MAX_PEAK_LINEAR + 1e-4

    # Verify silent lead before 0.55s, active energy at "before" window [0.65..0.95s] left-dominant
    assert _rms(track[: int(0.50 * sr)]) < 1e-5
    before_win = track[int(0.68 * sr) : int(0.92 * sr)]
    assert _rms(before_win[:, 0]) > 0.05
    assert _rms(before_win[:, 0]) > _rms(before_win[:, 1]) * 2.0

    # Verify continuous pan sweep during "after_pause" [2.6s .. 3.8s]: left-dominant -> right-dominant
    sw_start = track[int(2.70 * sr) : int(2.95 * sr)]
    sw_end = track[int(3.45 * sr) : int(3.70 * sr)]
    assert _rms(sw_start[:, 0]) > _rms(sw_start[:, 1]) * 1.8
    assert _rms(sw_end[:, 1]) > _rms(sw_end[:, 0]) * 1.8

    # Verify rhythmic taps at 4.0s, 4.5s, 5.0s, 5.5s
    for tap_t in (4.05, 4.55, 5.05, 5.55):
        tap_win = track[int(tap_t * sr) : int((tap_t + 0.06) * sr)]
        assert _rms(tap_win) > 0.05, f"Missing rhythmic foley tap at {tap_t}s"


def test_v2_acoustic_modules_strict_ast_purity() -> None:
    targets = [
        REPO_ROOT / "asmr_companion" / "core" / "binaural_dsp.py",
        REPO_ROOT / "asmr_companion" / "core" / "room_acoustics.py",
        REPO_ROOT / "asmr_companion" / "core" / "soundscape.py",
    ]
    for path in targets:
        assert path.is_file()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    assert parts[0] not in ("logging", "astrbot") and "astrbot_host" not in parts
            elif isinstance(node, ast.ImportFrom):
                parts = (node.module or "").split(".")
                assert parts[0] not in ("logging", "astrbot") and "astrbot_host" not in parts
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                assert node.value.id != "logging"
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "__del__"
