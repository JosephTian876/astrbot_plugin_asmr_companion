# 陪伴ASMR (`astrbot_plugin_asmr_companion`) Integration & REST API Contract

> **Contract Version**: `2.0.0` (Pinned Host & WebUI V2.0 Integration Contract)
>
> **Plugin Package**: `astrbot_plugin_asmr_companion` · Display Name: **「陪伴ASMR」**
>
> **Pure-Domain Core**: `asmr_companion.core.*` (ZERO `astrbot` imports)

---

## 1. General Conventions

### 1.1 Base Path & Auth
- All REST endpoints are registered by the AstrBot host plugin (`astrbot_host/`) under the plugin API prefix (e.g. `/api/asmr/...` or mounted root `/api/...` inside the standalone/plugin web router, plus `/{PLUGIN_ID}/page/...` & `/{PLUGIN_ID}/api/...` on AstrBot Dashboard; logical paths below are canonical relative to the plugin API mount):
  - `/api/status`
  - `/api/config` (`GET`, `POST`, `PUT`, `PATCH` with 4-State Secret Protection)
  - `/api/presets`
  - `/api/search-catalog` (`99` settings + `4` presets + `7` panels = `110` SSOT entries)
  - `/api/jobs`
  - `/api/jobs/{id}`
  - `/api/jobs/{id}/delete` (`POST` alias for AstrBot `PluginViewFrame` bridge)
  - `/api/jobs/{id}/script` (`GET` JSON bilingual markdown script for sandboxed bridge)
  - `/api/jobs/{id}/media-data/{kind}` (`GET` JSON base64 data for small artifacts <= 4 MiB)
  - `/api/jobs/{id}/media-token/{kind}` (`POST` JWT-protected AstrBot `FileTokenService` multi-use token for remote Tailscale/LAN HTTP 206 Range playback; `kind`: `video` | `audio` | `cover` | `thumbnail` | `mp4` | `m4a` | `wav`)
  - `/api/jobs/{id}/media-chunk/{kind}` (`GET` Tier-2 chunked base64 fallback for older AstrBot without multi-use file tokens)
  - `/api/delivery-targets` (`GET` prioritized delivery target candidates: CEP authorized private windows -> optional config default -> distinct non-empty job `session_umo` history)
  - `/api/jobs/{id}/segments/{idx}/rerecord`
  - `/api/jobs/{id}/cancel`
  - `/api/jobs/{id}/deliver` (auto-resolves unambiguous default target if `target_umo` & `job.session_umo` are empty)
  - `/api/jobs/{id}/media/{kind}` (chunked streaming + HTTP `Range` + optional `?sig=&exp=` signed URL; never emitted as `127.0.0.1` via Dashboard!)
  - `/api/preview/soundscape` (`POST` raw WAV or `GET`/`POST` with `format=json` base64 WAV)
  - `/api/logo-data` (`GET` JSON base64 PNG logo for sandboxed bridge)
  - `/api/cep/status` (actively refreshes CEP v2.5 window authorization & hydrates `active_role`, returning honest `authorization_status`: `authorized` | `needs_authorization` | `standalone`, `authorized_windows_count`, and per-capability `granted` flags)
  - **V2.0 Sound Library, AI T2A, Freesound & Recipes**:
    - `GET /api/assets`
    - `POST /api/assets/upload` (JSON base64 upload with size & magic-byte validation)
    - `POST /api/assets/{asset_id}/update`
    - `DELETE /api/assets/{asset_id}` & `POST /api/assets/{asset_id}/delete`
    - `GET /api/assets/{asset_id}/audio` (`?format=json` base64 for sandboxed WebAudio HRTF audition + HTTP `Range` streaming default + optional `?sig=&exp=` signed URL)
    - `POST /api/assets/{asset_id}/audio-token` (`POST` JWT-protected AstrBot `FileTokenService` multi-use token for remote asset audio streaming)
    - `POST /api/assets/download-manifest`
    - `GET /api/assets/freesound/search`
    - `POST /api/assets/freesound/cache`
    - `POST /api/assets/generate-t2a`
    - `GET /api/recipes`
    - `POST /api/recipes`
    - `POST /api/recipes/{recipe_id}/delete` (& `DELETE /api/recipes/{recipe_id}`)
- Optional real-time stream endpoint (in addition to polling `GET /api/jobs/{id}`):
  - `GET /api/jobs/{id}/events` (`text/event-stream` SSE; capped at `8` per job / `64` global with `429` backpressure)
- Standalone embedded server security guarantees:
  - Enforces loopback `Host` (`127.0.0.1`, `localhost`, `[::1]`) against DNS rebinding (`403`).
  - Rejects cross-site `Sec-Fetch-Site: cross-site` and non-loopback `Origin` (`403`), except cryptographically valid short-lived HMAC-signed `GET`/`HEAD` media & logo URLs (`?sig=<hex>&exp=<unix>`), which alone emit `Access-Control-Allow-Origin: *` for sandboxed AstrBot `PluginViewFrame` `<video>`/`<audio>`/`<img>` streaming.
  - Enforces `Content-Type: application/json` on mutating JSON endpoints (`415` on `text/plain` or form CSRF payloads).

### 1.2 Standard JSON Envelope
All JSON responses use a uniform envelope:

```json
{
  "ok": true,
  "data": {}
}
```

Error responses use appropriate HTTP status codes (`400`, `404`, `409`, `422`, `500`, `503`) with:

```json
{
  "ok": false,
  "error": {
    "code": "INVALID_STORYBOARD",
    "message": "中文或清晰可读错误提示",
    "details": {}
  }
}
```

---

## 2. REST Endpoints Specification

### 2.1 `GET /api/status`
Returns runtime health, FFmpeg/encoder availability, active TTS providers, queue stats, and CEP connection summary.

**Response `data`:**
```json
{
  "plugin": {
    "name": "astrbot_plugin_asmr_companion",
    "display_name": "陪伴ASMR",
    "version": "0.2.2",
    "enabled": true
  },
  "runtime": {
    "ffmpeg_available": true,
    "ffmpeg_path": "D:\\ffmpeg\\bin\\ffmpeg.exe",
    "detected_encoder": "h264_nvenc",
    "sample_rate_hz": 48000,
    "sofa_loader_available": false,
    "standalone_base_url": "http://127.0.0.1:8766",
    "signed_logo_url": "http://127.0.0.1:8766/logo.png?sig=...&exp=..."
  },
  "tts_providers": [
    {
      "id": "fishaudio_drama3",
      "type": "fishaudio_tts_api",
      "is_primary": true,
      "is_fallback": false
    }
  ],
  "queue": {
    "active_jobs": 1,
    "max_concurrent_jobs": 2,
    "total_jobs": 12,
    "completed_jobs": 10,
    "cached_segments": 148,
    "journal_mode": "wal"
  },
  "cep": {
    "connected": true,
    "mode": "cep_v2.5",
    "role_name": "星野"
  }
}
```

---

### 2.2 `GET /api/config` & `POST/PUT/PATCH /api/config` (9 Sections, 101 Keys, 4-State Secret Protection)
Reads or updates plugin configuration matching `_conf_schema.json` 9-section hierarchy (`general`, `tts`, `binaural`, `soundscape`, `subtitles_visual`, `video_delivery`, `performance`, `cep`, `ai_soundscape`).

#### 4-State Secret Protection Contract
- Protected keys: `SECRET_KEYS = ("ai_soundscape.t2a_api_key", "ai_soundscape.freesound_api_key")`.
- **`GET /api/config`** ALWAYS masks both keys to `""` inside `data.config.ai_soundscape` and returns top-level `data.secrets`:
  ```json
  {
    "config": {
      "general": { "enabled": true, "default_preset": "sleep_whisper" },
      "tts": { "enable_inline_vocal_tags": true, "tts_tag_dialect": "auto", "whisper_provider_id": "", "soft_breath_provider_id": "" },
      "binaural": { "hrtf_mode": "auto_ku100", "enable_nearfield_dvf": true, "default_elevation_deg": 0.0 },
      "soundscape": { "ducking_depth_db": 0.0, "mix_mode": "constant_carve", "ms_carve_depth_db": -2.5, "ms_carve_freq_hz": 2500.0, "room_preset": "warm_bedroom", "room_wet_voice": 0.05, "room_wet_foley": 0.16, "prefer_real_assets": true },
      "ai_soundscape": { "t2a_enabled": false, "t2a_provider": "elevenlabs_302", "t2a_api_key": "", "freesound_api_key": "", "max_asset_upload_mb": 100 }
    },
    "secrets": {
      "ai_soundscape.t2a_api_key": { "configured": true, "last4": "1234", "masked": "****1234" },
      "ai_soundscape.freesound_api_key": { "configured": false, "last4": "", "masked": "" }
    },
    "schema_sections": [
      "general",
      "tts",
      "binaural",
      "soundscape",
      "subtitles_visual",
      "video_delivery",
      "performance",
      "cep",
      "ai_soundscape"
    ]
  }
  ```
- **`POST/PUT/PATCH /api/config` Request Body**: accepts nested sections, dotted `updates` map, and optional `clear_secrets: [...]`:
  - **Omitted or `""` for a secret key**: **PRESERVES** the currently stored secret (never accidentally wiped!).
  - **Non-empty string for a secret key**: **OVERWRITES** the stored secret.
  - **Listed in `clear_secrets`**: explicitly **CLEARS** the stored secret to `""`.
  - Response returns sanitized `config`, updated `secrets` metadata, and `schema_sections` — NEVER leaking plaintext keys.

---

### 2.3 `GET /api/presets`
Returns the 4 curated `AsmrPreset` definitions from `asmr_companion.core.models.list_presets()`:
`sleep_whisper` (耳畔哄睡), `rainy_fireplace` (雨夜壁炉), `heartbeat_hug` (贴胸心跳), `morning_soft` (轻语早安).

**Response `data`:**
```json
{
  "presets": [
    {
      "preset_id": "sleep_whisper",
      "name_zh": "耳畔哄睡",
      "name_en": "Sleep Whisper",
      "tagline_zh": "0.22m 贴耳气声 · 柔和左右慢扫耳 · 星光焦外",
      "description_zh": "...",
      "accent_color": "#8B9CFF",
      "default_duration_min": 15,
      "default_distance_m": 0.22,
      "binaural": {},
      "soundscape": {},
      "subtitle_style": {},
      "video": {},
      "sample_segments": []
    }
  ]
}
```

---

### 2.4 `GET /api/search-catalog`
SSOT global fuzzy search catalog backed directly by `asmr_companion.core.config_catalog.export_search_catalog_payload()` & `search_catalog()`.

**Query Parameters (all optional):**
- `q`: Search text (Chinese, English key, Pinyin full e.g. `shuang er`, Pinyin initials e.g. `se`/`zm`/`xt`/`fm`, or multi-token e.g. `雨 字幕`). When omitted, returns the complete SSOT catalog for client-side instant filtering.
- `kind`: Filter by `setting` | `preset` | `panel`.
- `limit`: Max results (default `20` when `q` is provided).

**Response `data` (full catalog mode):**
```json
{
  "version": "2.0",
  "total": 110,
  "sections": [
    { "id": "general", "title_zh": "基础与预设" },
    { "id": "ai_soundscape", "title_zh": "AI 声景与素材库" }
  ],
  "entries": [
    {
      "id": "binaural.deesser_strength",
      "kind": "setting",
      "section_id": "binaural",
      "section_title_zh": "3D双耳空间",
      "anchor": "setting-binaural-deesser_strength",
      "title_zh": "6.8 kHz 动态齿音抑制强度",
      "description_zh": "...",
      "english_key": "deesser_strength",
      "pinyin_full": "dong tai chi yin yi zhi rou hua ci er",
      "pinyin_initials": "dt cy yz rh",
      "synonyms": ["齿音", "刺耳", "deesser", "sibilance"],
      "value_type": "float",
      "default": 0.55,
      "slider": { "min": 0.0, "max": 1.0, "step": 0.05 },
      "options": []
    }
  ]
}
```

**Response `data` (server search mode when `?q=...` is non-empty):**
```json
{
  "query": "se",
  "results": [
    {
      "score": 780.0,
      "matched_fields": ["pinyin_initials"],
      "entry": { "id": "binaural.enable_binaural", "anchor": "setting-binaural-enable_binaural" }
    }
  ]
}
```

---

### 2.5 `GET /api/jobs` & `POST /api/jobs`

#### `GET /api/jobs`
Query params: `limit` (default `50`), `offset` (default `0`), `status` (optional), `owner_id` (optional).

**Response `data`:**
```json
{
  "jobs": [ /* AsmrJob.to_dict() */ ],
  "total": 12
}
```

#### `POST /api/jobs`
Creates and enqueues an asynchronous render job. Supports TWO creation modes:
1. **Direct Storyboard Mode**: caller supplies full `storyboard` matching `AsmrStoryboard.from_dict()`.
2. **Quick Preset / Prompt Mode**: caller supplies `preset_id`, `title`, optional `prompt`/`theme`, `duration_min`, `segment_count`, and optional overrides (`binaural`, `soundscape`, `subtitle_style`, `video`); the host service invokes LLM scripting (or preset sample segments) to produce `AsmrStoryboard` before enqueueing.

**Request Body:**
```json
{
  "mode": "storyboard",
  "owner_id": "user_001",
  "session_umo": "aiocqhttp:FriendMessage:123456",
  "auto_deliver": true,
  "storyboard": {
    "title": "「星光耳语」雨夜哄睡",
    "preset_id": "sleep_whisper",
    "language_pair": "ja-zh",
    "role_name": "星野",
    "target_duration_min": 12,
    "segments": [
      {
        "index": 0,
        "text_spoken": "ねえ、おやすみ。",
        "text_subtitle_primary": "ねえ、おやすみ。",
        "text_subtitle_secondary": "呐，晚安。",
        "pause_after_sec": 1.5,
        "pan_start_deg": -55.0,
        "pan_end_deg": 25.0,
        "distance_m": 0.22,
        "emotion": "whisper",
        "whisper_hint": "close warm breath",
        "voice_gain_db": 0.0
      }
    ]
  }
}
```

**Response `data` (`202 Accepted`):**
```json
{
  "job": { /* AsmrJob.to_dict() */ }
}
```

---

### 2.6 `GET /api/jobs/{id}`, `DELETE /api/jobs/{id}`, `POST /api/jobs/{id}/delete`
- **`GET /api/jobs/{id}`**: returns full `AsmrJob.to_dict()` including `storyboard`, `progress`, `outputs`, `media_urls` (pointing to `/api/jobs/{id}/media/{kind}`), `signed_media_urls` (short-lived HMAC-signed streaming URLs suitable for sandboxed `PluginViewFrame` `<video>`/`<audio>`/`<img>` tags), and `metrics`.
- **`DELETE /api/jobs/{id}?remove_files=true`** & **`POST /api/jobs/{id}/delete`** (body `{"remove_files": true}`): removes job record (rejects with `409` if job is actively running unless cancelled first).

---

### 2.6b `GET /api/jobs/{id}/script`, `GET /api/jobs/{id}/media-data/{kind}`, `GET /api/logo-data`
Bridge-safe JSON endpoints for sandboxed AstrBot `PluginViewFrame` (`window.AstrBotPluginView.apiGet`):
- **`GET /api/jobs/{id}/script`**: returns `{ "job_id": "...", "filename": "script.md", "content": "..." }`.
- **`GET /api/jobs/{id}/media-data/{kind}`**: returns `{ "job_id": "...", "kind": "...", "content_type": "...", "filename": "...", "size_bytes": 12345, "data_base64": "..." }` for small artifacts `<= 4 MiB` (`413` if larger).
- **`GET /api/logo-data`**: returns `{ "content_type": "image/png", "filename": "logo.png", "size_bytes": ..., "data_base64": "..." }`.

---

### 2.7 `POST /api/jobs/{id}/segments/{idx}/rerecord`
Edits one segment's spoken text, subtitle lines, V2 acoustic/spatial trajectory (`pan_start_deg`, `pan_end_deg`, `distance_m`, `distance_end_m`, `elevation_deg`, `voice_style`, `delivery_cues`), pause, gain, TTS override, or forces a fresh vocal take (`force_new_take: true`) and re-renders while reusing SHA-256 checkpoints for all untouched segments. (The LLM tool `asmr_rerecord_segment` also supports atomic multi-segment batch `edits_json` and defaults to `auto_deliver=false` quiet gallery updates to prevent chat spam.)

**Request Body (all fields optional):**
```json
{
  "text_spoken": "今夜は私がずっとそばにいるよ。",
  "text_subtitle_primary": "今夜は私がずっとそばにいるよ。",
  "text_subtitle_secondary": "今晚我会一直陪在你身边哦。",
  "pause_after_sec": 1.8,
  "pan_start_deg": -65.0,
  "pan_end_deg": 45.0,
  "distance_m": 0.20,
  "emotion": "whisper",
  "whisper_hint": "extra gentle",
  "voice_gain_db": 0.0,
  "tts_provider_override": "",
  "voice_override": "",
  "force_new_take": false
}
```

**Response `data` (`202 Accepted`):**
```json
{
  "job": { /* Updated AsmrJob.to_dict() queued for re-render */ },
  "segment_index": 2
}
```

---

### 2.8 `POST /api/jobs/{id}/cancel`
Signals the job's `asyncio.Event` cancel flag, terminates any running FFmpeg subprocess cleanly, cleans temp artifacts, and transitions job status to `cancelled`.

**Response `data`:**
```json
{
  "job_id": "asmr_a1b2c3d4e5f6",
  "status": "cancelled"
}
```

---

### 2.9 `POST /api/jobs/{id}/deliver`
Pushes a completed job's artifact (`mp4`, `m4a`, `wav`, or `md`) to the associated `session_umo` (or explicitly specified `target_umo`). Respects `video_delivery.max_chat_file_mb` (`0` = unlimited, trusting real platform limits with automatic `Video` -> `File` -> Gallery fallback on actual platform error).

**Request Body:**
```json
{
  "target_umo": "",
  "media_kind": "mp4",
  "include_script_md": false
}
```

**Response `data`:**
```json
{
  "job_id": "asmr_a1b2c3d4e5f6",
  "delivered": true,
  "media_kind": "mp4",
  "file_size_bytes": 36700160,
  "fallback_gallery_only": false
}
```

---

### 2.10 `GET /api/jobs/{id}/media/{kind}`
Streams or downloads a job output artifact safely (no path traversal; resolves exclusively from `job.outputs[kind]`).

- Allowed `kind` values: `mp4` (`video/mp4`), `wav` (`audio/wav`), `m4a` (`audio/mp4`), `ass` (`text/plain; charset=utf-8`), `md` (`text/markdown; charset=utf-8`), `thumbnail` (`image/jpeg`), `cover` (`image/png`).
- Supports HTTP `Range` (`206 Partial Content`) for `<video>` and `<audio>` scrubbing in desktop/mobile WebUI.
- Optional `?download=1` adds `Content-Disposition: attachment`.

---

### 2.11 `POST /api/preview/soundscape` & `GET /api/preview/soundscape`
Generates a real-time 4–8 second stereo 48 kHz procedural soundscape WAV preview using `asmr_companion.core.soundscape.generate_soundscape()` so users can audition sliders live in the WebUI mixer! Concurrency is bounded via an internal semaphore (`4`).

**Request Body (`POST`) or Query Params (`GET`):**
```json
{
  "format": "wav",
  "duration_sec": 5.0,
  "sample_rate": 48000,
  "soundscape": {
    "ambient_mix_percent": 50,
    "rain": 0.55,
    "raindrops": 0.4,
    "fireplace": 0.35,
    "wind": 0.15,
    "fabric": 0.1,
    "heartbeat": 0.0,
    "heartbeat_bpm": 58,
    "room_tone": 0.18,
    "seed": 42
  }
}
```
(`GET` also accepts flat soundscape keys directly as query parameters, e.g. `?format=json&duration_sec=5&rain=0.55&heartbeat_bpm=58`.)

**Response**:
- Default (`format=wav`): Raw `audio/wav` bytes (`Content-Type: audio/wav`, `Cache-Control: no-store`).
- Bridge mode (`format=json`): Standard JSON envelope `ok_envelope({ "content_type": "audio/wav", "duration_sec": 5.0, "sample_rate": 48000, "size_bytes": ..., "data_base64": "..." })`.

---

### 2.12 `GET /api/cep/status`
Reports pure-dict CEP v2.5 runtime discovery state without importing `private_companion` internals.

**Response `data`:**
```json
{
  "cep_enabled_in_config": true,
  "connected": true,
  "protocol_version": "2.5",
  "capabilities": {
    "role_identity.read": true,
    "role_context.read": true,
    "media.image.generate": true,
    "activity_lease.manage": true,
    "afterglow.record": true,
    "register_capability_panel": true
  },
  "active_role": {
    "role_id": "companion_demo",
    "display_name": "星野",
    "avatar_url": ""
  },
  "active_lease": {
    "held": false,
    "lease_id": ""
  }
}
```

---

### 2.13 V2.0 Sound Asset Library, AI T2A, Freesound CC0 & Recipes APIs

#### `GET /api/assets`
Lists and semantically searches all local custom KU100 triggers, bundled CC0 starter stems, cached AI/Freesound clips, and downloadable CC0/SOFA manifest entries.
- Query params (all optional): `q` (or `query`), `category`, `spatial_mode`, `kind` (`audio` | `hrtf`), `source`, `ready_only` (`1`/`true`), `limit` (default `200`).
- Response `data`: `{ "assets": [...], "manifest_audio": [...], "manifest_hrtf": [...], "counts": { "total", "ready", "audio", "hrtf", "custom" }, "categories": [...], "spatial_modes": [...] }`. Each asset carries `asset_id`, `title_zh`, `title_en`, `category`, `source`, `kind`, `spatial_mode`, `default_mirror_ears`, `ready`, `license`, `file_size_bytes`, `deletable`, `audio_url`, `signed_audio_url` (never exposing raw server filesystem paths).

#### `POST /api/assets/upload`
Imports a user audio file (`.wav`/`.flac`/`.mp3`/`.ogg`/`.m4a`) via JSON base64 (compatible with both standalone HTTP and sandboxed `:6185` `PluginViewFrame`), enforcing `ai_soundscape.max_asset_upload_mb` and strict audio magic-byte validation.
- Request Body: `{ "filename": "ku100_ear_cleaning.wav", "data_base64": "...", "title_zh": "KU100 羽毛采耳", "category": "ear_cleaning", "spatial_mode": "passthrough_binaural", "default_mirror_ears": false, "tags_zh": ["采耳"], "tags_en": ["ku100"] }`.
- Response (`201 Created`): `{ "asset": { ... } }`.

#### `POST /api/assets/{asset_id}/update`
Updates editable metadata (`title_zh`, `title_en`, `category`, `spatial_mode`, `default_mirror_ears` / `mirror_ears`, `tags_zh`, `tags_en`, `pinyin`) and persists to `library_index.json`.
- Response (`200 OK`): `{ "asset": { ... } }`.

#### `DELETE /api/assets/{asset_id}` & `POST /api/assets/{asset_id}/delete`
Deletes a custom or cached asset strictly contained inside `sound_library/`. Bundled `cc0_starter` assets are protected (`403 ASSET_PROTECTED`).
- Response (`200 OK`): `{ "asset_id": "...", "deleted": true }`.

#### `GET /api/assets/{asset_id}/audio` (`HEAD` supported)
- Bridge WebAudio mode (`?format=json`, up to `16 MiB`): returns `{ "asset_id", "content_type", "filename", "size_bytes", "spatial_mode", "default_mirror_ears", "data_base64" }`.
- Streaming mode (default): chunked file streaming with HTTP `Range` (`206 Partial Content`), `?download=1`, and optional HMAC-signed `?sig=&exp=` cross-origin streaming for sandboxed `<audio>` playback.

#### `POST /api/assets/download-manifest`
Downloads and caches a verified CC0 audio or Apache-2.0/MIT SOFA HRTF entry from `cc0_soundscapes_manifest.json` with strict HTTPS + anti-SSRF + magic-byte validation.
- Request Body: `{ "entry_id": "cc0_rain_quiet_thunder" }` (aliases `manifest_id`, `asset_id`, `id`; optional `force: false`).
- Response (`200 OK`): `{ "asset": { ... } }`.

#### `GET /api/assets/freesound/search` & `POST /api/assets/freesound/cache`
- `GET /api/assets/freesound/search?q=rain&limit=10`: searches Freesound API v2 strictly filtered to `CC0-1.0`. If `ai_soundscape.freesound_api_key` is unset, returns `200 OK` with `{ "configured": false, "query": "...", "clips": [], "results": [], "message": "..." }`.
- `POST /api/assets/freesound/cache`: requires configured `ai_soundscape.freesound_api_key` (`400 FREESOUND_NOT_CONFIGURED` otherwise). Body `{ "clip": { "clip_id": 12345 } }` (or `{ "clip_id": 12345 }`); verifies `clip_id`, `CC0-1.0` license (`403 FREESOUND_LICENSE_NOT_CC0` for non-CC0), and canonical preview URL server-side against recent verified search cache or Freesound API v2 before downloading `preview-hq-ogg` into `freesound_cache/`. Returns `{ "asset": { ... }, "cache_hit": bool }`.

#### `POST /api/assets/generate-t2a`
Generates bespoke ambience or foley via configured pluggable T2A failover chain (`elevenlabs_302`, `stable_audio_302`, `elevenlabs`, `stability`, `fal`, `custom_http`) with SHA-256 disk caching.
- Request Body: `{ "prompt": "...", "duration_sec": 30.0, "loop": true, "category": "ambience", "title_zh": "...", "spatial_mode": "stereo_bed", "provider": "", "prompt_influence": 0.45 }`.
- Success (`200 OK`): `{ "asset": { ... }, "result": { ... }, "cache_hit": bool }` (`result` omits raw server `audio_path`).
- Unconfigured (`400 T2A_NOT_CONFIGURED`) or safety refusal (`422 T2A_SAFETY_REFUSED`): returns `error.details.fallback_suggestions` with ready local/CC0 assets and ZERO API key leakage.

#### `GET /api/recipes`, `POST /api/recipes`, `POST /api/recipes/{recipe_id}/delete` (`DELETE /api/recipes/{recipe_id}`)
Manages saved user ASMR recipes (soundscape mixes, audio_layers, foley_cues, binaural presets) in SQLite WAL storage:
- `GET /api/recipes` -> `{ "recipes": [...], "total": N }`.
- `POST /api/recipes` -> body `{ "recipe_id"?: "...", "name": "...", "description"?: "...", "preset_id"?: "custom", "payload": { ... } }` -> `{ "recipe": { ... } }`.
- `POST /api/recipes/{recipe_id}/delete` -> `{ "recipe_id": "...", "deleted": true }`.

---

## 3. Progress Streaming (SSE & Polling Contract)

Both `GET /api/jobs/{id}` (`data.progress`) and `GET /api/jobs/{id}/events` (`event: progress`) emit identical `RenderProgress` JSON payloads:

```json
{
  "job_id": "asmr_a1b2c3d4e5f6",
  "stage": "synthesizing",
  "progress_percent": 34.25,
  "current_segment": 9,
  "total_segments": 12,
  "message": "配音进度 9/12（缓存命中 4）",
  "updated_at": 1798444800.123,
  "eta_sec": 42.5,
  "metrics": {}
}
```

Allowed `stage` / `status` transitions:
`queued` → `scripting` → `synthesizing` → `mixing` → `subtitling` → `rendering` → `completed` | `failed` | `cancelled`.

Terminal SSE events: `event: completed`, `event: failed`, `event: cancelled`.

---

## 4. WebUI DOM Anchor & SSOT Search Contract

To guarantee zero drift between backend `_conf_schema.json`, `config_catalog.py`, and WebUI jump-to-setting highlight:

1. Every settings section container MUST carry:
   - `id="section-<section_id>"` and `data-section-id="<section_id>"`
   - Valid `<section_id>` values (`9` sections): `general`, `tts`, `binaural`, `soundscape`, `subtitles_visual`, `video_delivery`, `performance`, `cep`, `ai_soundscape`.
2. Every setting control wrapper MUST carry:
   - `id="setting-<section_id>-<english_key>"` (matches `CatalogEntry.anchor`)
   - `data-setting-key="<section_id>.<english_key>"` (matches `CatalogEntry.id`, exact `99` keys)
3. Every preset card MUST carry:
   - `id="preset-<preset_id>"` and `data-preset-id="<preset_id>"` (`sleep_whisper`, `rainy_fireplace`, `heartbeat_hug`, `morning_soft`).
4. Every top-level WebUI panel MUST carry:
   - `id="panel-<panel_key>"` and `data-panel-id="<panel_key>"` (`7` panels: `gallery`, `studio`, `spatial`, `assets`, `settings`, `linkage`, `presets`).

---

## 5. LLM FunctionTools Contract (v0.2.2 · 8 Tools)

1. `asmr_list_sound_assets`: Semantic query over bundled CC0/tactile stems, custom KU100 uploads, and cached AI/Freesound assets.
2. `asmr_generate_sound_cue`: Generates bespoke ambience/foley via pluggable T2A failover with SHA-256 cache.
3. `asmr_create_video`: Supports 3 script modes — direct `segments_json` (with truncated-JSON salvage), multi-act `acts_json` (with act-local foley index remapping), or background delegated multi-act `theme` (+ `act_count`, indexed per-act checkpoints & resume), plus foley-aware pause validation.
4. `asmr_job_status`: Inspects single job status/metrics (owner/admin guarded) or lists recent jobs for the current user.
5. `asmr_manage_job`: Owner/admin guarded lifecycle tool supporting `cancel`, `retry` (resuming SHA-256 segment checkpoints or pending multi-act scripting with current-chat `session_umo` priority), and `deliver` (`mp4`/`m4a`/`wav`/`md` + optional `send_script_md`).
6. `asmr_rerecord_segment`: Owner/admin guarded V2 single-segment or batch `edits_json` re-render reusing untouched SHA-256 checkpoints; defaults to `auto_deliver=false` quiet gallery updates (no chat media or plain-text spam).
7. `asmr_regenerate_cover`: Owner/admin guarded zero-TTS/zero-DSP cover regeneration and video-only remux (`-c:a copy`).
8. `asmr_list_presets`: Lists the 4 built-in acoustic presets, active TTS providers, and CEP v2.5 linkage status.
