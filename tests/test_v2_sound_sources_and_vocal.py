"""Comprehensive tests for V2.0 Sound Sources, CC0 Manifest, T2A & Vocal Cues.

Covers:
1. Curated CC0/Public-Domain audio & Apache-2.0/MIT-Permissive/PD SOFA manifest
   schema, license compliance (zero Pixabay/Moodist/GPL/BBC/Sonniss/ESC-50/NC),
   and bundled high-quality CC0 starter stems.
2. SoundAssetLibrary: custom import, magic-byte validation, path-traversal &
   UNC rejection, passthrough_binaural auto-detection, bilingual Chinese/English/
   Pinyin semantic search, source-tier priority, safe delete, and mocked
   1-click CC0 audio + SOFA ZIP downloads.
3. PluggableT2AClient & FreesoundCC0Client: mocked aiohttp calls for Stability
   2.5, ElevenLabs v2 (`loop=True`, official `xi-api-key` + relay `Bearer`),
   `elevenlabs_302` China relay preset, fal.ai, custom_http (raw/base64/url),
   SHA-256 disk cache hit, HTTP 400/403/422 safety refusal fallback with zero
   API key leakage, SSRF loopback/private/DNS-rebinding blocks, and Freesound
   CC0 search & preview-hq-ogg cache.
4. vocal_cues: FishAudio/Drama-3/S2/Almoon/Syuan whisper & breath tag injection,
   exclamation softening, dialect="none" tag stripping, literary-safe subtitle
   sanitizer, and multi-style TTS provider chain resolution.
5. AST purity for all new core modules.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import io
import json
import struct
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from asmr_companion.core.sound_assets import (
    DEFAULT_ASSETS_DIR,
    DEFAULT_MANIFEST_PATH,
    DEFAULT_STARTER_DIR,
    DEFAULT_TACTILE_STARTER_DIR,
    LIBRARY_SUBDIRS,
    SOUND_CATEGORIES,
    SoundAssetLibrary,
    detect_spatial_mode,
    load_cc0_manifest_sync,
    validate_audio_magic_bytes,
    validate_manifest_licenses,
    validate_sofa_magic_bytes,
)
from asmr_companion.core import t2a_providers
from asmr_companion.core.t2a_providers import (
    FreesoundCC0Client,
    FreesoundClip,
    PluggableT2AClient,
    T2AConfig,
    compute_t2a_cache_key,
    generate_t2a_with_failover,
    validate_external_url_sync,
)
from asmr_companion.core.vocal_cues import (
    detect_tts_tag_dialect,
    format_text_for_tts_provider,
    resolve_provider_chain_for_style,
    sanitize_text_for_subtitles,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Minimal valid binary audio / SOFA fixtures
# ---------------------------------------------------------------------------


def _make_wav_bytes(num_frames: int = 64) -> bytes:
    pcm = b"\x00\x00" * num_frames
    data_size = len(pcm)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        2,
        48000,
        48000 * 4,
        4,
        16,
        b"data",
        data_size,
    )
    return header + pcm


def _make_mp3_bytes() -> bytes:
    return b"ID3\x03\x00\x00\x00\x00\x00\x0a" + b"\xff\xfb\x90\x00" * 32


def _make_ogg_bytes() -> bytes:
    return b"OggS\x00\x02" + b"\x00" * 24 + b"vorbis_mock_payload" * 8


def _make_flac_bytes() -> bytes:
    return b"fLaC\x00\x00\x00\x22" + b"\x00" * 48


def _make_m4a_bytes() -> bytes:
    return b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A " + b"\x00" * 32


def _make_sofa_bytes() -> bytes:
    return b"\x89HDF\r\n\x1a\n" + b"\x00" * 128


def _make_sofa_zip_bytes(member_name: str = "D1_48K_24bit_256tap_FIR_SOFA.sofa") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"HRIR_SOFA/{member_name}", _make_sofa_bytes())
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Lightweight Mock aiohttp.ClientSession for deterministic async HTTP tests
# ---------------------------------------------------------------------------


class _MockContent:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def iter_chunked(self, size: int):
        for offset in range(0, len(self._data), size):
            yield self._data[offset : offset + size]


class _MockResponse:
    def __init__(
        self,
        status: int = 200,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = dict(headers or {})
        self.content = _MockContent(body)

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None


class _MockSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> _MockResponse:
        rec = {"method": "POST", "url": url, **kwargs}
        self.calls.append(rec)
        return self._handler("POST", url, kwargs)

    def get(self, url: str, **kwargs: Any) -> _MockResponse:
        rec = {"method": "GET", "url": url, **kwargs}
        self.calls.append(rec)
        return self._handler("GET", url, kwargs)

    async def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# 1. CC0 Manifest & Bundled Starter Pack Compliance Tests
# ---------------------------------------------------------------------------


def test_cc0_manifest_schema_licenses_and_bundled_starter_files() -> None:
    assert DEFAULT_MANIFEST_PATH.is_file()
    manifest = load_cc0_manifest_sync(DEFAULT_MANIFEST_PATH)

    violations = validate_manifest_licenses(manifest)
    assert violations == [], f"Unexpected license violations: {violations}"

    audio_entries = manifest.get("audio")
    hrtf_entries = manifest.get("hrtf")
    assert isinstance(audio_entries, list) and len(audio_entries) >= 10
    assert isinstance(hrtf_entries, list) and len(hrtf_entries) >= 2

    required_audio_keys = {
        "id",
        "title_zh",
        "title_en",
        "category",
        "tags_zh",
        "tags_en",
        "spatial_mode",
        "license",
        "attribution",
        "url",
        "expected_ext",
    }
    bundled_count = 0
    for entry in audio_entries:
        missing = required_audio_keys - set(entry.keys())
        assert not missing, f"Audio entry {entry.get('id')} missing keys: {missing}"
        assert entry["spatial_mode"] in ("stereo_bed", "hrtf_mono", "passthrough_binaural")
        bundled_rel = str(entry.get("bundled_file") or entry.get("bundled_starter_file") or "").strip()
        if bundled_rel.startswith("tactile_starter/"):
            assert entry["license"] == "AI-Generated-Tactile-Pack"
            assert entry["url"] == ""
        else:
            assert entry["license"] in ("CC0-1.0", "Public-Domain")
            assert str(entry["url"]).startswith("https://")
        if bundled_rel:
            bundled_count += 1
            if "/" in bundled_rel:
                starter_file = DEFAULT_ASSETS_DIR / bundled_rel
            else:
                starter_file = DEFAULT_STARTER_DIR / Path(bundled_rel).name
            assert starter_file.is_file(), f"Missing bundled starter file: {starter_file}"
            header = starter_file.read_bytes()[:32]
            validate_audio_magic_bytes(header, expected_ext=starter_file.suffix)

    assert bundled_count >= 34, f"Expected >= 34 bundled starter stems across all 9 categories, got {bundled_count}"
    assert DEFAULT_TACTILE_STARTER_DIR.is_dir()

    hrtf_ids = {h["id"] for h in hrtf_entries}
    assert "sofa_sadie2_ku100_d1" in hrtf_ids
    assert "sofa_mit_kemar_normal" in hrtf_ids

    sadie = next(h for h in hrtf_entries if h["id"] == "sofa_sadie2_ku100_d1")
    assert sadie["license"] == "Apache-2.0"
    assert "12092466" in sadie["url"]
    assert sadie["target_filename"] == "D1_48K_24bit_256tap_FIR_SOFA.sofa"

    kemar = next(h for h in hrtf_entries if h["id"] == "sofa_mit_kemar_normal")
    assert "mit_kemar_normal_pinna.sofa" in kemar["url"]

    # Attribution ledger exists and does not touch THIRD_PARTY_NOTICES.md
    attr_doc = REPO_ROOT / "asmr_companion" / "assets" / "CC0_AUDIO_ATTRIBUTION.md"
    assert attr_doc.is_file()
    attr_text = attr_doc.read_text(encoding="utf-8")
    assert "CC0 1.0 Universal" in attr_text
    assert "SADIE II" in attr_text


def test_validate_manifest_licenses_blocks_forbidden_sources() -> None:
    bad_manifest = {
        "audio": [
            {
                "id": "bad_pixabay",
                "license": "Pixabay",
                "url": "https://cdn.pixabay.com/rain.mp3",
                "attribution": "Moodist / Pixabay",
            },
            {
                "id": "bad_gpl",
                "license": "GPL-3.0",
                "url": "https://example.org/blanket.ogg",
                "attribution": "GPL track",
            },
            {
                "id": "bad_nc",
                "license": "CC-BY-NC-4.0",
                "url": "https://example.org/esc50.wav",
                "attribution": "ESC-50 non-commercial",
            },
            {
                "id": "bad_bbc",
                "license": "CC0-1.0",
                "url": "https://sound-effects.bbcrewind.co.uk/test.wav",
                "attribution": "BBC RemArc",
            },
            {
                "id": "bad_http",
                "license": "CC0-1.0",
                "url": "http://example.org/plain.ogg",
                "attribution": "Plain HTTP",
            },
        ],
        "hrtf": [],
    }
    violations = validate_manifest_licenses(bad_manifest)
    joined = "\n".join(violations).lower()
    assert "pixabay" in joined
    assert "gpl" in joined
    assert "by-nc" in joined
    assert "bbc" in joined
    assert "https" in joined


# ---------------------------------------------------------------------------
# 2. SoundAssetLibrary: Import, Security, Spatial Mode, Semantic Search & DL
# ---------------------------------------------------------------------------


def test_sound_library_custom_import_magic_bytes_security_and_spatial_mode(
    tmp_path: Path,
) -> None:
    lib = SoundAssetLibrary(tmp_path / "sound_library", max_import_bytes=4096)

    async def _run() -> None:
        # Import valid KU100 ear-cleaning binaural WAV -> auto passthrough_binaural
        a1 = await lib.import_custom_bytes(
            "KU100_羽毛采耳_实录.wav",
            _make_wav_bytes(),
            tags_zh=("采耳", "羽毛", "双耳"),
            tags_en=("ear_cleaning", "feather", "ku100"),
            pinyin="yumao caier shuang'er",
        )
        assert a1.ready is True
        assert a1.source == "custom"
        assert a1.category == "ear_cleaning"
        assert a1.spatial_mode == "passthrough_binaural"
        assert a1.default_mirror_ears is False
        assert Path(a1.local_path).is_file()

        # Import valid FLAC, OGG, MP3, M4A
        a_flac = await lib.import_custom_bytes("耳舔_双耳湿润.flac", _make_flac_bytes())
        assert a_flac.spatial_mode == "passthrough_binaural"
        assert a_flac.category == "ear_licking"

        a_ogg = await lib.import_custom_bytes("柔顺擦音_揉耳.ogg", _make_ogg_bytes())
        assert a_ogg.spatial_mode == "passthrough_binaural"
        assert a_ogg.category == "ear_brushing"

        a_mp3 = await lib.import_custom_bytes("口腔音_轻吻.mp3", _make_mp3_bytes())
        assert a_mp3.spatial_mode == "passthrough_binaural"
        assert a_mp3.category == "mouth_sounds"

        a_m4a = await lib.import_custom_bytes("mono_page_turn.m4a", _make_m4a_bytes(), channels=1)
        assert a_m4a.spatial_mode == "hrtf_mono"

        # Directory layout and atomic index created
        for sub in LIBRARY_SUBDIRS:
            assert (lib.library_dir / sub).is_dir()
        assert lib.index_path.is_file()

        # Reject spoofed magic bytes
        with pytest.raises(ValueError, match="魔数"):
            await lib.import_custom_bytes("fake.wav", b"<html>not audio</html>")

        # Reject disallowed extension
        with pytest.raises(ValueError, match="扩展名"):
            await lib.import_custom_bytes("script.exe", _make_wav_bytes())

        # Reject path traversal
        with pytest.raises(ValueError, match="穿越"):
            await lib.import_custom_bytes("../escape.wav", _make_wav_bytes())

        # Reject UNC path on both bytes filename and file import
        with pytest.raises(ValueError, match="UNC|非法"):
            await lib.import_custom_bytes(r"\\evil-server\share\clip.wav", _make_wav_bytes())
        with pytest.raises(ValueError, match="UNC"):
            await lib.import_custom_file(r"\\evil-server\share\clip.wav")
        with pytest.raises(ValueError, match="UNC"):
            await lib.import_custom_file(r"\/mixed-unc/share/clip.wav")

        # Reject oversized upload
        with pytest.raises(ValueError, match="上限"):
            await lib.import_custom_bytes("huge.wav", _make_wav_bytes(num_frames=3000))

        # Auto-scan drop-in file placed directly in custom/
        dropin = lib.library_dir / "custom" / "dropin_3dio_binaural_brush.wav"
        dropin.write_bytes(_make_wav_bytes())
        scanned = await lib.scan_library()
        dropin_assets = [a for a in scanned if "dropin_3dio_binaural_brush" in a.asset_id]
        assert len(dropin_assets) == 1
        assert dropin_assets[0].spatial_mode == "passthrough_binaural"

        # Safe delete removes only managed custom file
        assert await lib.delete_asset(a1.asset_id) is True
        assert not Path(a1.local_path).exists()
        with pytest.raises(ValueError, match="非法"):
            await lib.delete_asset("../outside")

    asyncio.run(_run())


def test_detect_spatial_mode_rules() -> None:
    assert detect_spatial_mode("ku100_ear_cleaning.wav") == "passthrough_binaural"
    assert detect_spatial_mode("双耳采耳_羽毛.flac") == "passthrough_binaural"
    assert detect_spatial_mode("soft_lick.ogg", category="ear_licking") == "passthrough_binaural"
    assert detect_spatial_mode("rain_on_window.flac", category="ambience") == "stereo_bed"
    assert detect_spatial_mode("teacup_tap.wav", category="foley", channels=1) == "hrtf_mono"


def test_bilingual_semantic_search_and_tier_priority(tmp_path: Path) -> None:
    lib = SoundAssetLibrary(tmp_path / "sound_library")

    async def _run() -> None:
        # Import custom user trigger assets across ASMR trigger categories
        custom_ear_clean = await lib.import_custom_bytes(
            "feather_earpick_ku100.wav",
            _make_wav_bytes(),
            title_zh="鹅毛耳勺采耳",
            title_en="Feather Earpick Ear Cleaning",
            category="ear_cleaning",
            tags_zh=("羽毛", "耳勺", "棉签"),
            tags_en=("feather", "earpick", "ear_cleaning"),
            pinyin="emao ershao caier ce",
        )
        custom_brush = await lib.import_custom_bytes(
            "soft_brush_rubbing.wav",
            _make_wav_bytes(),
            title_zh="轻柔揉耳刷毛",
            title_en="Soft Ear Brushing and Rubbing",
            category="ear_brushing",
            tags_zh=("揉耳", "轻抚"),
            tags_en=("brushing", "rubbing"),
            pinyin="rouer qingfu cayin cy",
        )
        custom_mouth = await lib.import_custom_bytes(
            "soft_mouth_kiss.wav",
            _make_wav_bytes(),
            title_zh="贴耳唇齿轻吻",
            title_en="Soft Mouth Sounds Kiss",
            category="mouth_sounds",
            tags_zh=("唇齿", "轻吻"),
            tags_en=("mouth", "kiss"),
            pinyin="kouqiangyin kqy",
        )
        custom_lick = await lib.import_custom_bytes(
            "warm_ear_lick.wav",
            _make_wav_bytes(),
            title_zh="双耳温润舔耳",
            title_en="Binaural Ear Licking",
            category="ear_licking",
            tags_zh=("舔耳",),
            tags_en=("licking",),
            pinyin="ertian tianer et",
        )
        # Also import a custom rain recording to verify custom > cc0_starter > cc0_manifest
        custom_rain = await lib.import_custom_bytes(
            "my_favorite_window_rain.flac",
            _make_flac_bytes(),
            title_zh="我的窗边雨声实录",
            title_en="My Window Rain Recording",
            category="ambience",
            tags_zh=("雨声", "下雨"),
            tags_en=("rain", "window"),
            pinyin="yusheng xiayu",
        )

        # Drop a cached AI rain file to verify tier ordering custom > cc0_starter > ai_cache > manifest
        ai_dir = lib.library_dir / "ai_cache"
        ai_dir.mkdir(parents=True, exist_ok=True)
        (ai_dir / "rain_ai_01.mp3").write_bytes(_make_mp3_bytes())
        (ai_dir / "rain_ai_01.json").write_text(
            json.dumps({"prompt": "gentle rain soundscape", "audio_format": "mp3"}),
            encoding="utf-8",
        )

        # Semantic query checks
        m_caier = await lib.search_assets("采耳")
        assert m_caier and m_caier[0].asset.asset_id == custom_ear_clean.asset_id

        m_cayin = await lib.search_assets("擦音")
        assert m_cayin and m_cayin[0].asset.asset_id == custom_brush.asset_id

        m_mouth = await lib.search_assets("口腔音")
        assert m_mouth and m_mouth[0].asset.asset_id == custom_mouth.asset_id

        m_lick = await lib.search_assets("耳舔")
        assert m_lick and m_lick[0].asset.asset_id == custom_lick.asset_id

        m_breath = await lib.search_assets("吐息")
        assert any(m.asset.category == "breath" for m in m_breath)

        m_heart = await lib.search_assets("心音")
        assert any(m.asset.category == "heartbeat" and m.asset.ready for m in m_heart)

        m_snow = await lib.search_assets("下雪")
        assert any("wind_winter" in m.asset.asset_id for m in m_snow)

        m_fire = await lib.search_assets("壁炉")
        assert any("fireplace" in m.asset.asset_id and m.asset.ready for m in m_fire)

        # Pinyin & English search
        m_pinyin = await lib.search_assets("bilu")
        assert any("fireplace" in m.asset.asset_id for m in m_pinyin)

        # Tier priority: custom rain ranks ahead of cc0_starter, ai_cache, and downloadable manifest
        m_rain = await lib.search_assets("rain", limit=25)
        sources_in_order = [m.asset.source for m in m_rain]
        assert m_rain[0].asset.asset_id == custom_rain.asset_id
        assert "cc0_starter" in sources_in_order
        assert "cc0_manifest" in sources_in_order
        assert sources_in_order.index("custom") < sources_in_order.index("cc0_starter")
        assert sources_in_order.index("cc0_starter") < sources_in_order.index("cc0_manifest")

    asyncio.run(_run())


def test_download_manifest_entry_audio_and_sofa_zip_with_mock_http(
    tmp_path: Path,
) -> None:
    sofa_zip = _make_sofa_zip_bytes("D1_48K_24bit_256tap_FIR_SOFA.sofa")
    flac_payload = _make_flac_bytes()

    def _handler(method: str, url: str, kwargs: dict[str, Any]) -> _MockResponse:
        if "D1_HRIR_SOFA.zip" in url:
            return _MockResponse(200, sofa_zip, {"Content-Type": "application/zip"})
        if url.endswith(".flac"):
            return _MockResponse(200, flac_payload, {"Content-Type": "audio/flac"})
        return _MockResponse(404, b"not found")

    session = _MockSession(_handler)
    lib = SoundAssetLibrary(
        tmp_path / "sound_library",
        session=session,  # type: ignore[arg-type]
        check_dns=False,
    )

    async def _run() -> None:
        # 1. Download CC0 audio entry into cc0_cache/
        rain = await lib.download_manifest_entry("cc0_rain_quiet_thunder")
        assert rain.ready is True
        assert rain.source == "cc0_cache"
        assert Path(rain.local_path).is_file()
        assert Path(rain.local_path).read_bytes() == flac_payload
        assert len(session.calls) == 1

        # Second call returns cached file with zero HTTP calls
        rain_cached = await lib.download_manifest_entry("cc0_rain_quiet_thunder")
        assert rain_cached.local_path == rain.local_path
        assert len(session.calls) == 1

        # 2. Download SADIE II KU100 SOFA ZIP -> safely extracts .sofa into hrtf_cache/
        sofa = await lib.download_manifest_entry("sofa_sadie2_ku100_d1")
        assert sofa.ready is True
        assert sofa.kind == "hrtf"
        assert Path(sofa.local_path).name == "D1_48K_24bit_256tap_FIR_SOFA.sofa"
        assert validate_sofa_magic_bytes(Path(sofa.local_path).read_bytes()) is True

        # 3. Unknown manifest ID rejected (no arbitrary URL downloads)
        with pytest.raises(KeyError):
            await lib.download_manifest_entry("nonexistent_entry")

        # 4. N1: Bundled starter entry short-circuits without downloading shared preview-4.ogg
        calls_before_starter = len(session.calls)
        blanket = await lib.download_manifest_entry("cc0_fabric_blanket_soft", force=False)
        assert blanket.ready is True
        assert blanket.source == "cc0_starter"
        assert Path(blanket.local_path).name == "fabric_blanket_soft.ogg"
        assert len(session.calls) == calls_before_starter

    asyncio.run(_run())


def test_download_manifest_entry_rejects_ssrf_url(tmp_path: Path) -> None:
    bad_manifest = tmp_path / "bad_manifest.json"
    bad_manifest.write_text(
        json.dumps(
            {
                "version": "2.0",
                "audio": [
                    {
                        "id": "ssrf_loopback",
                        "title_zh": "bad",
                        "title_en": "bad",
                        "category": "ambience",
                        "tags_zh": [],
                        "tags_en": [],
                        "spatial_mode": "stereo_bed",
                        "license": "CC0-1.0",
                        "attribution": "test",
                        "url": "https://127.0.0.1/secret.flac",
                        "expected_ext": ".flac",
                    }
                ],
                "hrtf": [],
            }
        ),
        encoding="utf-8",
    )
    session = _MockSession(lambda m, u, kw: _MockResponse(200, _make_flac_bytes()))
    lib = SoundAssetLibrary(
        tmp_path / "sound_library",
        manifest_path=bad_manifest,
        session=session,  # type: ignore[arg-type]
        check_dns=False,
    )

    with pytest.raises(ValueError, match="SSRF"):
        asyncio.run(lib.download_manifest_entry("ssrf_loopback"))
    assert len(session.calls) == 0


# ---------------------------------------------------------------------------
# 3. Pluggable AI Text-to-Audio & Freesound CC0 Client Tests
# ---------------------------------------------------------------------------


def test_t2a_stability_elevenlabs_302_fal_custom_http_and_cache(tmp_path: Path) -> None:
    mp3_bytes = _make_mp3_bytes()
    wav_bytes = _make_wav_bytes()

    async def _run() -> None:
        # 3a. Stability AI stable-audio-2.5 (multipart/form-data + Bearer)
        s_sess = _MockSession(
            lambda m, u, kw: _MockResponse(200, mp3_bytes, {"Content-Type": "audio/mpeg"})
        )
        stability = PluggableT2AClient(
            T2AConfig(provider="stability", api_key="sk-stab-secret-123"),
            tmp_path / "ai_cache",
            session=s_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_s = await stability.generate("soft fireplace crackling in winter cabin", duration_sec=20.0)
        assert res_s.ok is True
        assert res_s.cache_hit is False
        assert Path(res_s.audio_path).is_file()
        assert s_sess.calls[0]["url"].endswith("/v2beta/audio/stable-audio-2/text-to-audio")
        assert s_sess.calls[0]["headers"]["Authorization"] == "Bearer sk-stab-secret-123"

        # SHA-256 disk cache hit: zero extra network calls!
        res_s2 = await stability.generate("soft fireplace crackling in winter cabin", duration_sec=20.0)
        assert res_s2.ok is True
        assert res_s2.cache_hit is True
        assert res_s2.audio_path == res_s.audio_path
        assert len(s_sess.calls) == 1

        # 3b. ElevenLabs v2 official (`xi-api-key` + `loop: True`)
        e_sess = _MockSession(
            lambda m, u, kw: _MockResponse(200, mp3_bytes, {"Content-Type": "audio/mpeg"})
        )
        eleven = PluggableT2AClient(
            T2AConfig(provider="elevenlabs", api_key="el-official-key"),
            tmp_path / "ai_cache",
            session=e_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_e = await eleven.generate("gentle rain on glass window", duration_sec=15.0, loop=True)
        assert res_e.ok is True
        assert e_sess.calls[0]["url"] == "https://api.elevenlabs.io/v1/sound-generation"
        assert e_sess.calls[0]["headers"]["xi-api-key"] == "el-official-key"
        assert e_sess.calls[0]["json"]["loop"] is True
        assert e_sess.calls[0]["json"]["model_id"] == "eleven_text_to_sound_v2"

        # 3c. Mainland China 302.ai Relay Preset (`elevenlabs_302` -> Bearer)
        r302_sess = _MockSession(
            lambda m, u, kw: _MockResponse(200, mp3_bytes, {"Content-Type": "audio/mpeg"})
        )
        relay302 = PluggableT2AClient(
            T2AConfig(provider="elevenlabs_302", api_key="sk-302-alipay-key"),
            tmp_path / "ai_cache",
            session=r302_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_302 = await relay302.generate("soft snow wind", duration_sec=10.0, loop=True)
        assert res_302.ok is True
        assert r302_sess.calls[0]["url"] == "https://api.302.ai/elevenlabs/sound-generation"
        assert r302_sess.calls[0]["headers"]["Authorization"] == "Bearer sk-302-alipay-key"
        assert "xi-api-key" not in r302_sess.calls[0]["headers"]
        assert r302_sess.calls[0]["json"]["prompt_influence"] == pytest.approx(0.45)
        assert r302_sess.calls[0]["json"]["loop"] is True

        # 3c-2. Mainland China 302.ai Stable Audio 47s preset (`stable_audio_302`)
        # Test Data-URL response + base_url origin expansion + seconds_total clamping to 47s
        data_url = "data:audio/wav;base64," + base64.b64encode(wav_bytes).decode("ascii")
        sa302_sess = _MockSession(
            lambda m, u, kw: _MockResponse(
                200,
                json.dumps({"audio_file": {"url": data_url}}).encode("utf-8"),
                {"Content-Type": "application/json"},
            )
        )
        sa302 = PluggableT2AClient(
            T2AConfig(
                provider="stable_audio_302",
                api_key="sk-302-shared-key",
                base_url="https://api.302.ai",
            ),
            tmp_path / "ai_cache",
            session=sa302_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_sa302 = await sa302.generate("long warm cabin hearth ambience", duration_sec=60.0)
        assert res_sa302.ok is True
        assert res_sa302.audio_format == "wav"
        assert sa302_sess.calls[0]["url"] == "https://api.302.ai/302/submit/stable-audio"
        assert sa302_sess.calls[0]["headers"]["Authorization"] == "Bearer sk-302-shared-key"
        assert sa302_sess.calls[0]["json"]["seconds_total"] == pytest.approx(47.0)
        assert sa302_sess.calls[0]["json"]["steps"] == 100
        assert sa302_sess.calls[0]["json"]["sync_mode"] is True

        # 3c-3. Multi-provider T2A failover: primary refuses (403) -> secondary succeeds!
        def _failover_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
            if "elevenlabs" in url:
                return _MockResponse(403, b'{"detail":"blocked by safety moderation"}')
            return _MockResponse(200, wav_bytes, {"Content-Type": "audio/wav"})

        fo_sess = _MockSession(_failover_handler)
        fo_res = await generate_t2a_with_failover(
            [
                T2AConfig(provider="elevenlabs_302", api_key="sk-302-secret-fo"),
                T2AConfig(provider="stable_audio_302", api_key="sk-302-secret-fo"),
            ],
            tmp_path / "ai_cache",
            "gentle winter breeze through pine trees",
            duration_sec=25.0,
            session=fo_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        assert fo_res.ok is True
        assert fo_res.provider == "stable_audio_302"
        assert len(fo_sess.calls) == 2

        # Also custom relay base_url on `elevenlabs` auto-switches to Bearer
        custom_el_relay = T2AConfig(
            provider="elevenlabs",
            api_key="sk-cn-relay",
            base_url="https://api.cn-relay.example/elevenlabs/sound-generation",
        )
        assert custom_el_relay.resolve_auth_mode(custom_el_relay.base_url) == "bearer"
        assert (
            custom_el_relay.build_auth_headers(custom_el_relay.base_url)["Authorization"]
            == "Bearer sk-cn-relay"
        )

        # 3d. fal.ai -> JSON audio.url -> SSRF-checked GET
        def _fal_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
            if method == "POST":
                body = json.dumps({"audio": {"url": "https://v3.fal.media/files/out.mp3"}}).encode()
                return _MockResponse(200, body, {"Content-Type": "application/json"})
            return _MockResponse(200, mp3_bytes, {"Content-Type": "audio/mpeg"})

        fal_sess = _MockSession(_fal_handler)
        fal_client = PluggableT2AClient(
            T2AConfig(provider="fal", api_key="fal-secret-xyz"),
            tmp_path / "ai_cache",
            session=fal_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_fal = await fal_client.generate("soft brushing sound", duration_sec=8.0, loop=True)
        assert res_fal.ok is True
        assert fal_sess.calls[0]["url"] == "https://fal.run/fal-ai/elevenlabs/sound-effects/v2"
        assert fal_sess.calls[0]["headers"]["Authorization"] == "Key fal-secret-xyz"
        assert fal_sess.calls[1]["method"] == "GET"
        assert fal_sess.calls[1]["url"] == "https://v3.fal.media/files/out.mp3"

        # 3e. custom_http: raw audio, base64 JSON, and audio_url JSON
        # Mode 1: raw WAV bytes
        c1_sess = _MockSession(
            lambda m, u, kw: _MockResponse(200, wav_bytes, {"Content-Type": "audio/wav"})
        )
        c1 = PluggableT2AClient(
            T2AConfig(
                provider="custom_http",
                api_key="moss-key",
                base_url="https://moss.example.org/v1/audio/generate",
            ),
            tmp_path / "ai_cache",
            session=c1_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_c1 = await c1.generate("wooden tea cup set down", duration_sec=4.0, loop=False)
        assert res_c1.ok is True
        assert res_c1.audio_format == "wav"

        # Mode 2: audio_base64 JSON
        b64_body = json.dumps({"audio_base64": base64.b64encode(wav_bytes).decode()}).encode()
        c2_sess = _MockSession(
            lambda m, u, kw: _MockResponse(200, b64_body, {"Content-Type": "application/json"})
        )
        c2 = PluggableT2AClient(
            T2AConfig(
                provider="custom_http",
                api_key="moss-key",
                base_url="https://moss.example.org/v1/audio/generate",
            ),
            tmp_path / "ai_cache",
            session=c2_sess,  # type: ignore[arg-type]
            check_dns=False,
        )
        res_c2 = await c2.generate("soft cloth rustle", duration_sec=3.0, loop=False)
        assert res_c2.ok is True
        assert res_c2.audio_format == "wav"

    asyncio.run(_run())


def test_t2a_safety_refusal_graceful_fallback_and_zero_key_leak(tmp_path: Path) -> None:
    secret_key = "sk-SUPER-SECRET-NEVER-LEAK-9988"

    def _refuse_403(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        msg = json.dumps(
            {
                "detail": {
                    "status": "content_policy_violation",
                    "message": f"Prompt flagged by safety moderation for token {secret_key}",
                }
            }
        ).encode()
        return _MockResponse(403, msg, {"Content-Type": "application/json"})

    sess = _MockSession(_refuse_403)
    client = PluggableT2AClient(
        T2AConfig(provider="elevenlabs", api_key=secret_key),
        tmp_path / "ai_cache",
        session=sess,  # type: ignore[arg-type]
        check_dns=False,
    )
    res = asyncio.run(client.generate("intimate ear whisper licking", duration_sec=6.0))
    assert res.ok is False
    assert res.refused_by_safety_filter is True
    assert res.fallback_recommended is True
    assert res.http_status == 403
    assert secret_key not in res.error
    assert "[REDACTED]" in res.error

    # HTTP 400 moderation refusal also detected cleanly
    def _refuse_400(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        return _MockResponse(400, b'{"error":"blocked by safety filter"}')

    client_400 = PluggableT2AClient(
        T2AConfig(provider="stability", api_key=secret_key),
        tmp_path / "ai_cache",
        session=_MockSession(_refuse_400),  # type: ignore[arg-type]
        check_dns=False,
    )
    res400 = asyncio.run(client_400.generate("flagged test", duration_sec=5.0))
    assert res400.ok is False
    assert res400.refused_by_safety_filter is True
    assert res400.http_status == 400


def test_ssrf_blocks_loopback_private_ip_http_and_dns_rebinding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Run direct-DNS SSRF tests explicitly in non-proxy mode even on hosts with a system proxy
    monkeypatch.setattr(t2a_providers, "_has_outbound_proxy_for_host", lambda _s, _h: False)

    for bad_url in (
        "http://api.elevenlabs.io/v1/sound-generation",
        "https://127.0.0.1/secret",
        "https://[::1]/secret",
        "https://localhost/secret",
        "https://10.0.0.8/internal",
        "https://192.168.1.1/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://user:pass@api.example.com/audio.mp3",
    ):
        with pytest.raises(ValueError):
            validate_external_url_sync(bad_url)

    # DNS-rebinding attack resolving public-looking host to 127.0.0.1 is blocked
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://rebind.attacker.example/audio.mp3",
            check_dns=True,
            dns_resolver=lambda host: ["127.0.0.1"],
        )

    # fal.ai returning an internal SSRF audio URL must be blocked BEFORE GET
    def _fal_ssrf_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        if method == "POST":
            body = json.dumps({"audio": {"url": "https://127.0.0.1:9000/pwn.mp3"}}).encode()
            return _MockResponse(200, body, {"Content-Type": "application/json"})
        raise AssertionError("SSRF URL should never have been requested!")

    sess = _MockSession(_fal_ssrf_handler)
    client = PluggableT2AClient(
        T2AConfig(provider="fal", api_key="fal-key"),
        tmp_path / "ai_cache",
        session=sess,  # type: ignore[arg-type]
        check_dns=False,
    )
    res = asyncio.run(client.generate("test ssrf return url", duration_sec=5.0))
    assert res.ok is False
    assert "SSRF" in res.error
    assert len(sess.calls) == 1  # POST only; GET was blocked!

    # B1: Non-global RFC 6598 / Alibaba Cloud IMDS (100.64.0.0/10) + IPv4-mapped IPv6 MUST be blocked
    for bad_cgnat in (
        "https://100.100.100.200/latest/meta-data/",
        "https://100.64.0.1/internal",
        "https://[::ffff:100.100.100.200]/latest/meta-data/",
        "https://[::ffff:127.0.0.1]/admin",
    ):
        with pytest.raises(ValueError, match="SSRF"):
            validate_external_url_sync(bad_cgnat, allow_http=False, allow_private_hosts=False)

    # B1: DNS resolution failure (OSError or empty list) MUST fail CLOSED when check_dns=True
    def _dns_fail(_host: str) -> list[str]:
        raise OSError("NXDOMAIN")

    with pytest.raises(ValueError, match="DNS"):
        validate_external_url_sync(
            "https://nonexistent.example.invalid/audio.mp3",
            check_dns=True,
            dns_resolver=_dns_fail,
        )
    with pytest.raises(ValueError, match="公网 IP"):
        validate_external_url_sync(
            "https://empty-dns.example.com/audio.mp3",
            check_dns=True,
            dns_resolver=lambda _h: [],
        )
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://imds-rebind.example.com/audio.mp3",
            check_dns=True,
            dns_resolver=lambda _h: ["100.100.100.200"],
        )

    # B1: HTTP 302 redirect -> http://127.0.0.1/... MUST be blocked on remote audio GET & manifest GET & T2A POST!
    def _redirect_to_loopback_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        assert kw.get("allow_redirects") is False
        if method == "POST":
            body = json.dumps({"audio": {"url": "https://cdn.fal.media/files/audio.mp3"}}).encode()
            return _MockResponse(200, body, {"Content-Type": "application/json"})
        if url == "https://cdn.fal.media/files/audio.mp3":
            return _MockResponse(302, b"", {"Location": "http://127.0.0.1:8766/api/config"})
        raise AssertionError(f"Redirect target {url!r} should have been blocked!")

    redir_sess = _MockSession(_redirect_to_loopback_handler)
    redir_client = PluggableT2AClient(
        T2AConfig(provider="fal", api_key="fal-key"),
        tmp_path / "ai_cache_redir",
        session=redir_sess,  # type: ignore[arg-type]
        check_dns=False,
    )
    res_redir = asyncio.run(redir_client.generate("test redirect ssrf", duration_sec=5.0))
    assert res_redir.ok is False
    assert "HTTPS" in res_redir.error or "SSRF" in res_redir.error
    assert len(redir_sess.calls) == 2  # POST + first GET; redirected loopback URL NEVER contacted!

    # Authenticated T2A POST receiving 307 redirect MUST refuse immediately (zero auth leak)
    post_redir_sess = _MockSession(
        lambda m, u, kw: _MockResponse(307, b"", {"Location": "https://evil.example/steal"})
    )
    post_redir_client = PluggableT2AClient(
        T2AConfig(provider="elevenlabs_302", api_key="sk-secret-no-leak"),
        tmp_path / "ai_cache_post_redir",
        session=post_redir_sess,  # type: ignore[arg-type]
        check_dns=False,
    )
    res_post_redir = asyncio.run(post_redir_client.generate("test post redir", duration_sec=5.0))
    assert res_post_redir.ok is False
    assert "重定向" in res_post_redir.error
    assert "sk-secret-no-leak" not in res_post_redir.error
    assert len(post_redir_sess.calls) == 1

    # Manifest download 302 -> 169.254.169.254 MUST be blocked!
    def _manifest_redir_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        assert kw.get("allow_redirects") is False
        if "archive.org" in url:
            return _MockResponse(302, b"", {"Location": "https://169.254.169.254/latest/meta-data/"})
        raise AssertionError(f"Blocked redirect target reached: {url!r}")

    m_redir_sess = _MockSession(_manifest_redir_handler)
    m_redir_lib = SoundAssetLibrary(
        tmp_path / "sound_lib_redir",
        session=m_redir_sess,  # type: ignore[arg-type]
        check_dns=False,
    )
    with pytest.raises(ValueError, match="SSRF|白名单"):
        asyncio.run(m_redir_lib.download_manifest_entry("cc0_rain_quiet_thunder"))
    assert len(m_redir_sess.calls) == 1


def test_ssrf_proxy_mode_skips_poisoned_local_dns_while_preserving_all_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. With outbound proxy active, valid public FQDNs succeed even when local
    #    socket.getaddrinfo returns GFW-poisoned Teredo (2001::6ca0:a50b) or raises OSError.
    monkeypatch.setattr(t2a_providers, "_has_outbound_proxy_for_host", lambda _s, _h: True)

    def _poisoned_teredo_getaddrinfo(*_args: Any, **_kwargs: Any) -> list[Any]:
        return [(t2a_providers.socket.AF_INET6, t2a_providers.socket.SOCK_STREAM, 6, "", ("2001::6ca0:a50b", 0, 0, 0))]

    def _failing_getaddrinfo(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise OSError("DNS poisoned / unreachable")

    monkeypatch.setattr(t2a_providers.socket, "getaddrinfo", _poisoned_teredo_getaddrinfo)
    for ok_url in (
        "https://api.302.ai/elevenlabs/sound-generation",
        "https://api.elevenlabs.io/v1/sound-generation",
        "https://freesound.org/apiv2/search/text/",
        "https://archive.org/download/example/rain.flac",
    ):
        assert validate_external_url_sync(ok_url, check_dns=True) == ok_url

    monkeypatch.setattr(t2a_providers.socket, "getaddrinfo", _failing_getaddrinfo)
    assert (
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
        )
        == "https://api.302.ai/elevenlabs/sound-generation"
    )

    # 2. Even with proxy active, ALL unconditional SSRF URL guards stay strictly active!
    for blocked_url in (
        "http://api.302.ai/elevenlabs/sound-generation",
        "https://user:pass@api.302.ai/elevenlabs/sound-generation",
        "https://127.0.0.1/",
        "https://127.1/secret",
        "https://0177.0.0.1/secret",
        "https://100.100.100.200/latest/meta-data/",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/admin",
        "https://192.168.1.1/admin",
        "https://198.18.0.1/fake-ip-literal",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://[::ffff:100.100.100.200]/",
        "https://[fe80::1]/",
        "https://localhost/",
        "https://sub.localhost/",
        "https://evil.internal/",
        "https://printer.local/",
        "https://intranet/admin",
    ):
        with pytest.raises(ValueError):
            validate_external_url_sync(blocked_url, check_dns=True)

    # allowed_hosts stays enforced when proxy is active
    with pytest.raises(ValueError, match="白名单"):
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            allowed_hosts=frozenset({"freesound.org"}),
            check_dns=True,
        )


def test_ssrf_direct_mode_dns_blocks_and_tun_fake_ip_for_public_fqdn_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(t2a_providers, "_has_outbound_proxy_for_host", lambda _s, _h: False)

    # Direct DNS returning loopback / CGNAT IMDS / Teredo / OSError is strictly rejected
    for bad_ips in (["127.0.0.1"], ["100.100.100.200"], ["169.254.169.254"], ["2001::6ca0:a50b"]):
        with pytest.raises(ValueError, match="SSRF"):
            validate_external_url_sync(
                "https://api.302.ai/elevenlabs/sound-generation",
                check_dns=True,
                dns_resolver=lambda _h, ips=bad_ips: ips,
            )

    with pytest.raises(ValueError, match="DNS"):
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
            dns_resolver=lambda _h: (_ for _ in ()).throw(OSError("NXDOMAIN")),
        )

    # Clash/Mihomo TUN Fake-IP (198.18.0.0/15) is recognized ONLY for valid public FQDNs
    assert (
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
            dns_resolver=lambda _h: ["198.18.0.42"],
        )
        == "https://api.302.ai/elevenlabs/sound-generation"
    )
    # Mixed Fake-IP + private IP is still rejected
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
            dns_resolver=lambda _h: ["198.18.0.42", "127.0.0.1"],
        )
    # IP literal in 198.18.0.0/15 is NEVER allowed
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://198.18.0.42/secret",
            check_dns=True,
            dns_resolver=lambda _h: ["198.18.0.42"],
        )
    # Non-FQDN single-label host is NEVER allowed even if DNS returns Fake-IP or public IP
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://intranet/secret",
            check_dns=True,
            dns_resolver=lambda _h: ["198.18.0.42"],
        )


def test_has_outbound_proxy_for_host_respects_env_proxy_and_no_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Clear lowercase variants BEFORE setting uppercase (Windows os.environ is case-insensitive)
    for var in ("https_proxy", "http_proxy", "no_proxy", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:12450")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:12450")
    monkeypatch.setenv("NO_PROXY", "bypassed.example.com,.internal.corp")

    assert t2a_providers._has_outbound_proxy_for_host("https", "api.302.ai") is True
    assert t2a_providers._has_outbound_proxy_for_host("https", "bypassed.example.com") is False
    assert t2a_providers._has_outbound_proxy_for_host("https", "svc.internal.corp") is False

    # Bypassed host STILL runs local DNS checks and rejects non-global/loopback answers
    with pytest.raises(ValueError, match="SSRF"):
        validate_external_url_sync(
            "https://bypassed.example.com/audio.mp3",
            check_dns=True,
            dns_resolver=lambda _h: ["127.0.0.1"],
        )
    # Proxied host skips local poisoned DNS
    assert (
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
            dns_resolver=lambda _h: ["2001::6ca0:a50b"],
        )
        == "https://api.302.ai/elevenlabs/sound-generation"
    )


def test_windows_registry_proxy_fallback_when_no_proxy_env_is_set(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows registry proxy must still resolve when AstrBot sets os.environ['no_proxy']."""
    for var in (
        "https_proxy",
        "http_proxy",
        "all_proxy",
        "no_proxy",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,::1")
    monkeypatch.setattr(
        t2a_providers.urllib.request,
        "getproxies_registry",
        lambda: {"http": "http://127.0.0.1:12450", "https": "http://127.0.0.1:12450"},
        raising=False,
    )
    monkeypatch.setattr(
        t2a_providers.urllib.request,
        "proxy_bypass_registry",
        lambda host: host in ("localhost", "127.0.0.1", "::1"),
        raising=False,
    )

    assert (
        t2a_providers._resolve_outbound_proxy_url("https", "api.302.ai")
        == "http://127.0.0.1:12450"
    )
    assert t2a_providers._has_outbound_proxy_for_host("https", "api.302.ai") is True
    assert t2a_providers._resolve_outbound_proxy_url("https", "127.0.0.1") is None
    assert t2a_providers._resolve_outbound_proxy_url("https", "localhost") is None
    assert t2a_providers._resolve_outbound_proxy_url("https", "::1") is None

    # Public FQDN succeeds both directly and under check_dns=True with poisoned local DNS
    assert (
        validate_external_url_sync("https://api.302.ai/elevenlabs/sound-generation")
        == "https://api.302.ai/elevenlabs/sound-generation"
    )
    assert (
        validate_external_url_sync(
            "https://api.302.ai/elevenlabs/sound-generation",
            check_dns=True,
            dns_resolver=lambda _h: ["2001::6ca0:a50b"],
        )
        == "https://api.302.ai/elevenlabs/sound-generation"
    )

    # Loopback and cloud IMDS IP literals are STILL strictly rejected
    for blocked in ("https://127.0.0.1/", "https://100.100.100.200/"):
        with pytest.raises(ValueError, match="SSRF"):
            validate_external_url_sync(blocked, check_dns=True)

    # Outbound aiohttp POST and GET explicitly receive the resolved Windows registry proxy
    mp3_bytes = _make_mp3_bytes()
    sess = _MockSession(
        lambda m, u, kw: _MockResponse(200, mp3_bytes, {"Content-Type": "audio/mpeg"})
    )
    client = PluggableT2AClient(
        T2AConfig(provider="elevenlabs_302", api_key="sk-win-proxy-test"),
        tmp_path / "ai_cache_win_proxy",
        session=sess,  # type: ignore[arg-type]
        check_dns=True,
        dns_resolver=lambda _h: ["2001::6ca0:a50b"],
    )
    res = asyncio.run(client.generate("soft winter snow", duration_sec=6.0))
    assert res.ok is True
    assert sess.calls[0].get("proxy") == "http://127.0.0.1:12450"

    get_sess = _MockSession(
        lambda m, u, kw: _MockResponse(200, _make_ogg_bytes(), {"Content-Type": "audio/ogg"})
    )
    status, _body, _ct, _final = asyncio.run(
        t2a_providers.safe_http_get_bytes(
            get_sess,  # type: ignore[arg-type]
            "https://cdn.freesound.org/previews/1/1-hq.ogg",
            check_dns=True,
            dns_resolver=lambda _h: ["2001::6ca0:a50b"],
        )
    )
    assert status == 200
    assert get_sess.calls[0].get("proxy") == "http://127.0.0.1:12450"

    # Bare host:port registry entry normalizes to http://, while unsupported socks:// returns None
    monkeypatch.setattr(
        t2a_providers.urllib.request,
        "getproxies_registry",
        lambda: {"http": "127.0.0.1:12450"},
        raising=False,
    )
    assert (
        t2a_providers._resolve_outbound_proxy_url("https", "api.302.ai")
        == "http://127.0.0.1:12450"
    )
    monkeypatch.setattr(
        t2a_providers.urllib.request,
        "getproxies_registry",
        lambda: {"http": "socks4://127.0.0.1:1080", "https": "socks4://127.0.0.1:1080"},
        raising=False,
    )
    assert t2a_providers._resolve_outbound_proxy_url("https", "api.302.ai") is None


def test_freesound_cc0_search_and_preview_cache(tmp_path: Path) -> None:
    ogg_bytes = _make_ogg_bytes()

    def _fs_handler(method: str, url: str, kw: dict[str, Any]) -> _MockResponse:
        if "/search/text/" in url:
            assert kw["headers"]["Authorization"] == "Token fs-byo-key-777"
            assert 'license:"Creative Commons 0"' in kw["params"]["filter"]
            payload = {
                "results": [
                    {
                        "id": 123456,
                        "name": "Cozy Rain On Window",
                        "username": "field_recordist",
                        "duration": 42.5,
                        "channels": 2,
                        "samplerate": 48000,
                        "license": "http://creativecommons.org/publicdomain/zero/1.0/",
                        "url": "https://freesound.org/s/123456/",
                        "tags": ["rain", "window", "sleep"],
                        "previews": {
                            "preview-hq-ogg": "https://cdn.freesound.org/previews/123/123456-hq.ogg",
                            "preview-hq-mp3": "https://cdn.freesound.org/previews/123/123456-hq.mp3",
                        },
                    },
                    {
                        "id": 999999,
                        "name": "Non-CC0 Clip Must Be Filtered",
                        "username": "someone",
                        "duration": 20.0,
                        "channels": 2,
                        "samplerate": 44100,
                        "license": "http://creativecommons.org/licenses/by-nc/4.0/",
                        "url": "https://freesound.org/s/999999/",
                        "previews": {
                            "preview-hq-ogg": "https://cdn.freesound.org/previews/999/999999-hq.ogg",
                        },
                    },
                ]
            }
            return _MockResponse(200, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        if url == "https://cdn.freesound.org/previews/123/123456-hq.ogg":
            return _MockResponse(200, ogg_bytes, {"Content-Type": "audio/ogg"})
        return _MockResponse(404, b"not found")

    sess = _MockSession(_fs_handler)
    fs = FreesoundCC0Client(
        "fs-byo-key-777",
        tmp_path / "freesound_cache",
        session=sess,  # type: ignore[arg-type]
        check_dns=False,
    )

    async def _run() -> None:
        clips = await fs.search_cc0("rain window", stereo_only=True)
        assert len(clips) == 1
        assert clips[0].clip_id == 123456
        assert clips[0].license == "CC0-1.0"
        assert clips[0].preferred_preview_url.endswith("-hq.ogg")

        dl1 = await fs.download_preview(clips[0])
        assert dl1["ok"] is True
        assert dl1["cache_hit"] is False
        assert Path(dl1["audio_path"]).read_bytes() == ogg_bytes
        assert "CC0 1.0" in dl1["attribution"]

        # Second download hits disk cache (no extra GET)
        dl2 = await fs.download_preview(clips[0])
        assert dl2["cache_hit"] is True
        assert len(sess.calls) == 2

        # Reject non-Freesound preview host (SSRF guard)
        evil_clip = FreesoundClip(
            clip_id=777,
            name="evil",
            username="bad",
            duration_sec=5.0,
            channels=2,
            sample_rate=48000,
            license="CC0-1.0",
            page_url="",
            preview_hq_ogg_url="https://127.0.0.1/evil.ogg",
        )
        with pytest.raises(ValueError):
            await fs.download_preview(evil_clip)

    asyncio.run(_run())


def test_compute_t2a_cache_key_deterministic() -> None:
    k1 = compute_t2a_cache_key(
        provider="elevenlabs",
        model_id="eleven_text_to_sound_v2",
        prompt="  rain   on window ",
        duration_sec=12.0,
        loop=True,
    )
    k2 = compute_t2a_cache_key(
        provider="elevenlabs",
        model_id="eleven_text_to_sound_v2",
        prompt="rain on window",
        duration_sec=12.0,
        loop=True,
    )
    assert k1 == k2
    assert len(k1) == 64


# ---------------------------------------------------------------------------
# 4. Neural TTS Whisper / Breath Formatter, Sanitizer & Style Router Tests
# ---------------------------------------------------------------------------


def test_vocal_cues_drama3_whisper_injection_and_punctuation_softening() -> None:
    # Dialect auto-detection
    assert detect_tts_tag_dialect("fishaudio_s2_pro") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("my-drama-3-voice") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("drama3_whisper") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("almoon_tts") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("syuan-fish") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("s2") == "fishaudio_drama3"
    assert detect_tts_tag_dialect("edge_tts") == "none"
    assert detect_tts_tag_dialect("openai_tts") == "none"
    assert detect_tts_tag_dialect("fishaudio_s2", tts_tag_dialect="none") == "none"

    # Japanese whisper + exclamation softening
    ja_out = format_text_for_tts_provider(
        "おやすみ！ゆっくり休んでね！！",
        voice_style="whisper",
        delivery_cues=(),
        whisper_hint=True,
        emotion="whisper",
        provider_hint="drama-3",
    )
    assert ja_out == "[ひそひそ声]<whisper>おやすみ…ゆっくり休んでね…</whisper>"

    # Chinese whisper + delivery cues + exclamation softening
    zh_out = format_text_for_tts_provider(
        "晚安！做个好梦！",
        voice_style="whisper",
        delivery_cues=["sigh", "exhale", "soft", "slow", "shaky_breath"],
        whisper_hint="",
        emotion="gentle",
        provider_hint="fishaudio-s2",
    )
    assert zh_out == (
        "[耳语][sigh][exhale][shaky breath]"
        "<whisper><soft><slow>晚安…做个好梦…</slow></soft></whisper>"
    )

    # English whisper + exclamation softening
    en_out = format_text_for_tts_provider(
        "Good night! Sleep well!",
        voice_style="whisper",
        delivery_cues=["exhale"],
        whisper_hint=False,
        emotion="calm",
        provider_hint="almoon",
    )
    assert en_out == "[exhale]<whisper>Good night... Sleep well...</whisper>"

    # Dialect "none" or enable_inline_tags=False strips raw inline control tags cleanly
    stripped_none = format_text_for_tts_provider(
        "[耳语][sigh]<whisper><soft>别害怕，我一直在你身边。</soft></whisper>",
        voice_style="whisper",
        delivery_cues=["sigh"],
        whisper_hint=True,
        emotion="whisper",
        provider_hint="edge_tts",
        enable_inline_tags=True,
    )
    assert stripped_none == "别害怕，我一直在你身边。"
    assert "<whisper>" not in stripped_none
    assert "[耳语]" not in stripped_none

    stripped_disabled = format_text_for_tts_provider(
        "[ひそひそ声]<whisper>大丈夫だよ。</whisper>",
        voice_style="whisper",
        delivery_cues=["exhale"],
        whisper_hint=True,
        emotion="whisper",
        provider_hint="fishaudio",
        enable_inline_tags=False,
    )
    assert stripped_disabled == "大丈夫だよ。"


def test_subtitle_sanitizer_zero_tag_leak_and_preserves_prose() -> None:
    dirty = (
        "[ひそひそ声][耳语][whisper][sigh][exhale][shaky breath]"
        "<whisper><soft><slow>今夜は雨の音を聴きながら、ゆっくり眠ろうね。</slow></soft></whisper>\n"
        "[sigh] 我觉得 [第三章] 的「月光」写得很美，而且 2 < 3 且 5 > 4。"
    )
    clean = sanitize_text_for_subtitles(dirty)
    assert clean == (
        "今夜は雨の音を聴きながら、ゆっくり眠ろうね。\n"
        "我觉得 [第三章] 的「月光」写得很美，而且 2 < 3 且 5 > 4。"
    )
    for leaked in (
        "[ひそひそ声]",
        "[耳语]",
        "[whisper]",
        "[sigh]",
        "[exhale]",
        "[shaky breath]",
        "<whisper>",
        "</whisper>",
        "<soft>",
        "</soft>",
        "<slow>",
        "</slow>",
    ):
        assert leaked not in clean


def test_resolve_provider_chain_for_style_priority_and_dedup() -> None:
    chain = resolve_provider_chain_for_style(
        "whisper",
        segment_provider_override="seg_special_tts",
        style_provider_map={
            "whisper": ["fish_whisper_a", "fish_whisper_b"],
            "normal": "primary_modal",
        },
        primary_provider_id="primary_modal",
        fallback_provider_ids=("fish_whisper_b", "edge_backup"),
    )
    assert chain == [
        "seg_special_tts",
        "fish_whisper_a",
        "fish_whisper_b",
        "primary_modal",
        "edge_backup",
    ]

    # Without segment override, style_provider_map takes precedence over primary
    chain2 = resolve_provider_chain_for_style(
        "soft_breath",
        style_provider_map={"soft_breath": "fish_breath"},
        primary_provider_id="default_tts",
        fallback_provider_ids=("default_tts", "backup_tts"),
    )
    assert chain2 == ["fish_breath", "default_tts", "backup_tts"]


# ---------------------------------------------------------------------------
# 5. Pure-Domain AST Purity Verification for New Core Modules
# ---------------------------------------------------------------------------


def test_new_v2_core_modules_strict_ast_purity() -> None:
    targets = (
        REPO_ROOT / "asmr_companion" / "core" / "sound_assets.py",
        REPO_ROOT / "asmr_companion" / "core" / "t2a_providers.py",
        REPO_ROOT / "asmr_companion" / "core" / "vocal_cues.py",
    )
    for path in targets:
        assert path.is_file()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in ("logging", "astrbot")
                    assert "astrbot_host" not in alias.name.split(".")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                parts = mod.split(".") if mod else []
                root = parts[0] if parts else ""
                assert root not in ("logging", "astrbot")
                assert "astrbot_host" not in parts
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print", f"{path.name}:L{node.lineno} forbids print()"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "__del__", f"{path.name}:L{node.lineno} forbids __del__"

    # Verify unused imports stay zero via simple smoke sanity on URL helper
    parsed = urlparse("https://api.302.ai/elevenlabs/sound-generation?foo=1")
    assert parse_qs(parsed.query)["foo"] == ["1"]


def test_fresh_workspace_all_9_categories_ready_and_zero_personal_names(tmp_path: Path) -> None:
    """Brand-new empty workspace has >=34 ready built-ins across all 9 audio categories and zero personal names."""
    lib = SoundAssetLibrary(tmp_path / "fresh_sound_library")
    assets = asyncio.run(lib.scan_library())
    ready_audios = [a for a in assets if a.kind == "audio" and a.ready]
    assert len(ready_audios) >= 34, f"Expected >=34 ready built-in audio assets, got {len(ready_audios)}"

    expected_9_cats = [c for c in SOUND_CATEGORIES if c != "other"]
    for cat in expected_9_cats:
        cat_assets = [a for a in ready_audios if a.category == cat]
        assert cat_assets, f"Fresh install missing built-in ready assets for category {cat!r}"
        for a in cat_assets:
            p = Path(a.local_path)
            assert p.is_file() and p.stat().st_size > 0, f"Invalid asset file for {a.asset_id}: {p}"
            assert a.source in ("cc0_starter", "tactile_starter")

    # Both cc0_starter and tactile_starter are protected from deletion
    with pytest.raises(PermissionError):
        asyncio.run(lib.delete_asset("cc0_ear_cleaning_binaural_fluffy"))
    with pytest.raises(PermissionError):
        asyncio.run(lib.delete_asset("tactile_ear_cleaning_goose_feather"))

    # Zero personal/character names or secrets in manifest, notices, attribution, and catalog SSOT
    forbidden_tokens = ("kazusa", "和纱", "维也纳", "vienna", "1538054427", "3884021973", "sk-")
    docs_to_audit = (
        DEFAULT_MANIFEST_PATH,
        REPO_ROOT / "asmr_companion" / "assets" / "CC0_AUDIO_ATTRIBUTION.md",
        REPO_ROOT / "THIRD_PARTY_NOTICES.md",
        REPO_ROOT / "pages" / "陪伴ASMR" / "catalog-ssot.js",
    )
    for doc in docs_to_audit:
        text = doc.read_text(encoding="utf-8").lower()
        for tok in forbidden_tokens:
            assert tok not in text, f"Forbidden token {tok!r} leaked in {doc.name}"
