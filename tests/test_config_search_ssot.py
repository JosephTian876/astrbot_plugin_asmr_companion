"""SSOT parity and fuzzy search recall tests for _conf_schema.json & config_catalog.py."""

from __future__ import annotations

from asmr_companion.core.config_catalog import (
    build_config_catalog,
    export_search_catalog_payload,
    load_schema_dict,
    search_catalog,
    verify_schema_catalog_parity,
)


def test_conf_schema_generous_ranges_and_chinese_labels() -> None:
    schema = load_schema_dict()
    expected_sections = {
        "general",
        "tts",
        "binaural",
        "soundscape",
        "subtitles_visual",
        "video_delivery",
        "performance",
        "cep",
        "ai_soundscape",
    }
    assert set(schema.keys()) == expected_sections
    assert schema["soundscape"]["items"]["ducking_depth_db"]["default"] == 0.0

    # Verify zero artificial upper caps on duration & segment count, and generous bounds elsewhere
    assert schema["general"]["items"]["default_duration_min"]["min"] == 1
    assert "slider" not in schema["general"]["items"]["default_duration_min"]
    assert "max" not in schema["general"]["items"]["default_duration_min"]
    assert schema["general"]["items"]["default_segment_count"]["min"] == 1
    assert "slider" not in schema["general"]["items"]["default_segment_count"]
    assert "max" not in schema["general"]["items"]["default_segment_count"]
    assert schema["video_delivery"]["items"]["max_chat_file_mb"]["slider"]["min"] == 0
    assert schema["video_delivery"]["items"]["max_chat_file_mb"]["slider"]["max"] == 4096
    assert schema["video_delivery"]["items"]["max_chat_file_mb"]["default"] == 0
    assert schema["ai_soundscape"]["items"]["max_asset_upload_mb"]["slider"]["min"] == 5
    assert schema["ai_soundscape"]["items"]["max_asset_upload_mb"]["slider"]["max"] == 500
    assert schema["ai_soundscape"]["items"]["max_asset_upload_mb"]["default"] == 100
    assert schema["subtitles_visual"]["items"]["ken_burns_enabled"]["default"] is False
    assert schema["subtitles_visual"]["items"]["bokeh_density"]["slider"]["min"] == 0
    assert schema["subtitles_visual"]["items"]["bokeh_density"]["slider"]["max"] == 60
    assert schema["subtitles_visual"]["items"]["bokeh_density"]["default"] == 0
    assert schema["subtitles_visual"]["items"]["audio_glow_bar_enabled"]["default"] is False
    assert schema["video_delivery"]["items"]["audio_bitrate_kbps"]["slider"]["min"] == 96
    assert schema["video_delivery"]["items"]["audio_bitrate_kbps"]["slider"]["max"] == 320
    assert schema["video_delivery"]["items"]["resolution"]["options"] == ["480p", "720p", "1080p"]
    assert schema["video_delivery"]["items"]["target_lufs"]["slider"]["min"] == -24.0
    assert schema["video_delivery"]["items"]["target_lufs"]["slider"]["max"] == -12.0
    assert schema["soundscape"]["items"]["ambient_mix_percent"]["slider"]["min"] == 0
    assert schema["soundscape"]["items"]["ambient_mix_percent"]["slider"]["max"] == 100
    assert schema["performance"]["items"]["max_concurrent_jobs"]["slider"]["min"] == 1
    assert schema["performance"]["items"]["max_concurrent_jobs"]["slider"]["max"] == 8
    assert schema["performance"]["items"]["tts_concurrency"]["slider"]["min"] == 1
    assert schema["performance"]["items"]["tts_concurrency"]["slider"]["max"] == 8
    assert schema["performance"]["items"]["cache_retention_days"]["slider"]["min"] == 1
    assert schema["performance"]["items"]["cache_retention_days"]["slider"]["max"] == 365
    assert schema["tts"]["items"]["tts_retry_attempts"]["slider"]["min"] == 1
    assert schema["tts"]["items"]["tts_retry_attempts"]["slider"]["max"] == 10

    # Every section and leaf must carry non-empty Chinese descriptions & hints
    for sec_id, sec in schema.items():
        assert any("\u4e00" <= ch <= "\u9fff" for ch in sec["description"]), sec_id
        for key, spec in sec["items"].items():
            assert any("\u4e00" <= ch <= "\u9fff" for ch in spec["description"]), f"{sec_id}.{key}"
            assert spec.get("hint", "").strip(), f"Missing hint for {sec_id}.{key}"


def test_schema_catalog_ssot_100_percent_parity() -> None:
    report = verify_schema_catalog_parity()
    assert report.ok, (
        f"Schema/Catalog SSOT mismatch: missing={report.missing_in_catalog}, "
        f"extra={report.extra_in_catalog}, types={report.type_mismatches}, "
        f"sections={report.section_mismatches}"
    )
    assert report.schema_count == 101
    assert report.catalog_setting_count == 101

    payload = export_search_catalog_payload()
    assert payload["total"] == 112  # 101 settings + 4 presets + 7 panels
    anchors = [entry["anchor"] for entry in payload["entries"]]
    assert len(anchors) == len(set(anchors)), "Duplicate WebUI anchors in search catalog"


def test_fuzzy_search_chinese_pinyin_initials_english_and_multitoken() -> None:
    catalog = build_config_catalog()

    cases: list[tuple[str, str]] = [
        # Chinese exact / colloquial
        ("齿音", "binaural.deesser_strength"),
        ("心跳", "soundscape.heartbeat_level"),
        ("壁炉", "soundscape.fireplace_level"),
        ("字幕", "subtitles_visual.subtitle_mode"),
        ("断点续传", "performance.enable_segment_checkpoint"),
        ("陪伴小屋", "cep.register_companion_panel"),
        ("响度", "video_delivery.target_lufs"),
        # Pinyin full (with and without spaces)
        ("shuang er", "binaural.enable_binaural"),
        ("shuanger", "binaural.enable_binaural"),
        ("xin tiao", "soundscape.heartbeat_level"),
        ("zi mu", "subtitles_visual.subtitle_mode"),
        ("feng mian", "cep.auto_generate_role_cover"),
        # Pinyin initials
        ("se", "binaural.enable_binaural"),
        ("zm", "subtitles_visual.subtitle_mode"),
        ("xt", "soundscape.heartbeat_level"),
        ("fm", "cep.auto_generate_role_cover"),
        # English keys & synonyms
        ("deesser", "binaural.deesser_strength"),
        ("lufs", "video_delivery.target_lufs"),
        ("nvenc", "video_delivery.encoder_preference"),
        ("sofa", "binaural.custom_sofa_path"),
        ("ducking", "soundscape.ducking_depth_db"),
        # Multi-token query
        ("xt bpm", "soundscape.heartbeat_bpm"),
        # Cover image route & timeout failover
        ("封面线路", "cep.cover_image_route"),
        ("fm xl", "cep.cover_image_route"),
        ("failover", "cep.cover_failover_on_timeout"),
        ("超时切换", "cep.cover_failover_on_timeout"),
        # V2 acoustics, vocal cues, AI soundscape & assets discovery
        ("302", "ai_soundscape.t2a_provider"),
        ("ku100", "binaural.hrtf_mode"),
        ("eryu", "tts.enable_inline_vocal_tags"),
        ("caier", "panel:assets"),
        ("miyao", "ai_soundscape.t2a_api_key"),
        ("shanbi", "soundscape.ducking_depth_db"),
        ("ms", "soundscape.ms_carve_depth_db"),
        ("fangjian", "soundscape.room_preset"),
        ("freesound", "ai_soundscape.freesound_api_key"),
        # Curated preset & WebUI panel discovery
        ("耳畔哄睡", "preset:sleep_whisper"),
        ("画廊", "panel:gallery"),
    ]

    for query, expected_id in cases:
        results = search_catalog(query, limit=10, catalog=catalog)
        top_ids = [r.entry.id for r in results]
        assert expected_id in top_ids, (
            f"Query {query!r} expected {expected_id!r} in top-10, got {top_ids}"
        )
