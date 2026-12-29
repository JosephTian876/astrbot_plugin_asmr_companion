"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const vm = require("node:vm");
const { chromium } = require("playwright");

const REPO_ROOT = path.resolve(__dirname, "..");
const WEBUI_DIR = path.join(REPO_ROOT, "pages", "陪伴ASMR");
const SCHEMA_PATH = path.join(REPO_ROOT, "_conf_schema.json");
const CATALOG_JS_PATH = path.join(WEBUI_DIR, "catalog-ssot.js");
const EXPECTED_LOGO_SHA256 =
  "87A498853FF40512FAD0BC76E96AC8B817C809F5D62F406196206D3A7E68330D";

const THEMES = [
  "daylight",
  "warm_paper",
  "sage_mist",
  "moonlight",
  "walnut_night",
  "starlight_ink",
];

// Minimal valid 16x9 dark-indigo PNG (70 bytes) for thumbnail/cover responses
const TINY_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAABAAAAAJCAIAAAC0SDtlAAAAFUlEQVR4nGNkYGBgYGBgGAWjgAoAAAYAAQFq2h6gAAAAAElFTkSuQmCC";

function createValidStereoWav(durationSec = 0.25, sampleRate = 48000) {
  const numChannels = 2;
  const bitsPerSample = 16;
  const numFrames = Math.max(1, Math.floor(durationSec * sampleRate));
  const dataBytes = numFrames * numChannels * (bitsPerSample / 8);
  const buf = Buffer.alloc(44 + dataBytes);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16); // PCM chunk size
  buf.writeUInt16LE(1, 20); // PCM format
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * numChannels * (bitsPerSample / 8), 28);
  buf.writeUInt16LE(numChannels * (bitsPerSample / 8), 32);
  buf.writeUInt16LE(bitsPerSample, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(dataBytes, 40);
  for (let i = 0; i < numFrames; i++) {
    const sample = Math.round(Math.sin((2 * Math.PI * 220 * i) / sampleRate) * 1800);
    buf.writeInt16LE(sample, 44 + i * 4);
    buf.writeInt16LE(sample, 44 + i * 4 + 2);
  }
  return buf;
}

function loadSsotCatalog() {
  const ctx = { window: {} };
  vm.runInNewContext(fs.readFileSync(CATALOG_JS_PATH, "utf8"), ctx);
  return ctx.window.AsmrSSOT;
}

function loadSchemaDefaults(schema) {
  const cfg = {};
  for (const [sec, secObj] of Object.entries(schema)) {
    cfg[sec] = {};
    for (const [key, item] of Object.entries(secObj.items || {})) {
      cfg[sec][key] = Array.isArray(item.default) ? [...item.default] : item.default;
    }
  }
  return cfg;
}

function maskSecret(raw) {
  const s = String(raw || "").trim();
  if (!s) return { configured: false, last4: "", masked: "" };
  const last4 = s.slice(-4);
  return { configured: true, last4, masked: `****${last4}` };
}

function startStubServer(ssotSchema, offlineAssets) {
  const config = loadSchemaDefaults(ssotSchema);
  const wavBuf = createValidStereoWav(0.3, 48000);
  const pngBuf = Buffer.from(TINY_PNG_BASE64, "base64");

  const storedSecrets = {
    "ai_soundscape.t2a_api_key": "sk-302-initial-secret-1234",
    "ai_soundscape.freesound_api_key": "",
  };

  function getPublicConfig() {
    const out = JSON.parse(JSON.stringify(config));
    if (out.ai_soundscape) {
      out.ai_soundscape.t2a_api_key = "";
      out.ai_soundscape.freesound_api_key = "";
    }
    return out;
  }

  function getSecretsMeta() {
    return {
      "ai_soundscape.t2a_api_key": maskSecret(storedSecrets["ai_soundscape.t2a_api_key"]),
      "ai_soundscape.freesound_api_key": maskSecret(storedSecrets["ai_soundscape.freesound_api_key"]),
    };
  }

  const stubState = {
    cepConnected: false,
    cepAuthStatus: "standalone",
    lastDelivered: null,
    lastRerecord: null,
    lastCoverRegenerate: null,
    lastCoverUpload: null,
    lastSoundscapePreview: null,
    lastJobPost: null,
    lastAssetUpload: null,
    lastAssetUpdate: null,
    lastManifestDownload: null,
    lastT2aRequest: null,
    lastFreesoundCache: null,
    configPosts: [],
    storedSecrets,
    recipes: [],
    assets: JSON.parse(JSON.stringify(offlineAssets || [])),
    jobs: [
      {
        job_id: "asmr_demo0001",
        status: "completed",
        title: "「星光耳语」耳畔哄睡示范",
        preset_id: "sleep_whisper",
        owner_id: "demo_user",
        session_umo: "aiocqhttp:FriendMessage:10001",
        storyboard: {
          title: "「星光耳语」耳畔哄睡示范",
          subtitle: "0.22m 贴耳气声 · 柔和左右慢扫耳 · 星光焦外",
          preset_id: "sleep_whisper",
          language_pair: "ja-zh",
          role_name: "星野",
          target_duration_min: 15,
          segments: [
            {
              index: 0,
              text_spoken: "ねえ、今日も一日おつかれさま。",
              text_subtitle_primary: "ねえ、今日も一日おつかれさま。",
              text_subtitle_secondary: "呐，今天一整天也辛苦啦。",
              pause_after_sec: 1.6,
              pan_start_deg: -55,
              pan_end_deg: -15,
              distance_m: 0.22,
              distance_end_m: 0.22,
              elevation_deg: 0,
              voice_style: "whisper",
              delivery_cues: ["soft"],
              emotion: "whisper",
              whisper_hint: "soft close",
              voice_gain_db: 0,
            },
            {
              index: 1,
              text_spoken: "ゆっくり目を閉じて、おやすみ。",
              text_subtitle_primary: "ゆっくり目を閉じて、おやすみ。",
              text_subtitle_secondary: "慢慢闭上眼睛，晚安。",
              pause_after_sec: 2.0,
              pan_start_deg: -10,
              pan_end_deg: 55,
              distance_m: 0.20,
              distance_end_m: 0.20,
              elevation_deg: 5,
              voice_style: "soft_breath",
              delivery_cues: ["exhale"],
              emotion: "sleepy",
              whisper_hint: "gentle right sweep",
              voice_gain_db: 0,
            },
          ],
          video: { resolution: "720p", target_lufs: -18.5 },
        },
        progress: {
          job_id: "asmr_demo0001",
          stage: "completed",
          progress_percent: 100,
          current_segment: 2,
          total_segments: 2,
          message: "已完成母带导出",
          eta_sec: 0,
        },
        outputs: {
          wav: "demo.wav",
          md: "demo.md",
          thumbnail: "thumb.png",
        },
        metrics: {
          duration_sec: 14.5,
          cover_source: "procedural_fallback",
          cover_fallback_reason: "backend_result_unconfirmed",
        },
        error: "",
        created_at: Date.now() / 1000 - 3600,
        updated_at: Date.now() / 1000 - 3500,
        completed_at: Date.now() / 1000 - 3500,
      },
    ],
  };

  const MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
  };

  const readJsonBody = (req) =>
    new Promise((resolve) => {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        try {
          resolve(chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {});
        } catch {
          resolve({});
        }
      });
    });

  const sendJson = (res, status, payload) => {
    res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
    res.end(JSON.stringify(payload));
  };

  const server = http.createServer(async (req, res) => {
    const urlObj = new URL(req.url, "http://127.0.0.1");
    const pathname = decodeURIComponent(urlObj.pathname);

    if (pathname === "/api/status" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: {
          plugin: { name: "astrbot_plugin_asmr_companion", display_name: "陪伴ASMR", version: "2.0.0", enabled: true },
          runtime: { ffmpeg_available: true, ffmpeg_path: "ffmpeg", detected_encoder: "h264_nvenc", sample_rate_hz: 48000, sofa_loader_available: true },
          tts_providers: [{ id: "fishaudio_drama3", type: "fishaudio_tts_api", is_primary: true, is_fallback: false }],
          queue: { active_jobs: stubState.jobs.filter((j) => j.status !== "completed" && j.status !== "cancelled").length, max_concurrent_jobs: 2, total_jobs: stubState.jobs.length, completed_jobs: stubState.jobs.filter((j) => j.status === "completed").length, cached_segments: 42, journal_mode: "wal" },
          cep: { connected: stubState.cepConnected, mode: stubState.cepConnected ? "cep_v2.5" : "standalone", role_name: stubState.cepConnected ? "星野" : "" },
        },
      });
    }

    if (pathname === "/api/config" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: {
          config: getPublicConfig(),
          secrets: getSecretsMeta(),
          schema_sections: Object.keys(ssotSchema),
        },
      });
    }

    if (pathname === "/api/config" && (req.method === "POST" || req.method === "PATCH")) {
      const body = await readJsonBody(req);
      stubState.configPosts.push(body);
      const applyKv = (dotted, val) => {
        if (Object.prototype.hasOwnProperty.call(storedSecrets, dotted)) {
          if (typeof val === "string" && val.trim().length > 0) {
            storedSecrets[dotted] = val.trim();
          }
          return;
        }
        const [sec, key] = dotted.split(".");
        if (config[sec] && key in config[sec]) config[sec][key] = val;
      };
      if (Array.isArray(body.clear_secrets)) {
        for (const sk of body.clear_secrets) {
          if (Object.prototype.hasOwnProperty.call(storedSecrets, sk)) {
            storedSecrets[sk] = "";
          }
        }
      }
      if (body.updates && typeof body.updates === "object") {
        for (const [dotted, val] of Object.entries(body.updates)) {
          applyKv(dotted, val);
        }
      } else {
        for (const [sec, vals] of Object.entries(body)) {
          if (config[sec] && vals && typeof vals === "object") {
            for (const [k, v] of Object.entries(vals)) applyKv(`${sec}.${k}`, v);
          }
        }
      }
      return sendJson(res, 200, {
        ok: true,
        data: { config: getPublicConfig(), secrets: getSecretsMeta() },
      });
    }

    if (pathname === "/api/presets" && req.method === "GET") {
      return sendJson(res, 200, { ok: true, data: { presets: [] } });
    }

    if (pathname === "/api/search-catalog" && req.method === "GET") {
      return sendJson(res, 200, { ok: true, data: { version: "2.0", entries: [] } });
    }

    // ==================== V2 Assets Endpoints ====================
    if (pathname === "/api/assets" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: {
          assets: stubState.assets,
          counts: { total: stubState.assets.length },
          categories: ["ambience", "ear_cleaning", "ear_brushing", "ear_licking", "mouth_sounds", "breath", "heartbeat", "fabric", "foley", "other"],
          spatial_modes: ["passthrough_binaural", "hrtf_mono", "stereo_bed"],
        },
      });
    }

    if (pathname === "/api/assets/upload" && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastAssetUpload = body;
      const fname = String(body.filename || "custom.wav");
      const rawBuf = Buffer.from(String(body.data_base64 || body.content_base64 || ""), "base64");
      const isBinaural = /ku100|binaural|ear_cleaning|采耳/i.test(`${fname} ${body.title_zh || ""} ${body.category || ""}`);
      const asset = {
        asset_id: `custom_${Date.now().toString(36)}`,
        title_zh: body.title_zh || fname.replace(/\.[^.]+$/, ""),
        title_en: fname,
        category: body.category || (isBinaural ? "ear_cleaning" : "other"),
        source: "custom",
        kind: "audio",
        spatial_mode: body.spatial_mode || (isBinaural ? "passthrough_binaural" : "hrtf_mono"),
        default_mirror_ears: Boolean(body.default_mirror_ears || body.mirror_ears),
        ready: true,
        deletable: true,
        license: "User-Imported",
        attribution: "用户本地导入",
        file_size_bytes: rawBuf.length || wavBuf.length,
        tags_zh: [],
        tags_en: [],
      };
      stubState.assets.unshift(asset);
      return sendJson(res, 201, { ok: true, data: { asset } });
    }

    if (pathname === "/api/assets/download-manifest" && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastManifestDownload = body;
      const eid = body.entry_id || body.asset_id || body.id;
      const item = stubState.assets.find((a) => a.asset_id === eid);
      if (!item) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "清单条目不存在" } });
      item.ready = true;
      if (item.source === "cc0_manifest") item.source = "cc0_cache";
      item.deletable = true;
      item.file_size_bytes = item.kind === "hrtf" ? 36 * 1024 * 1024 : wavBuf.length;
      return sendJson(res, 200, { ok: true, data: { asset: item } });
    }

    if (pathname === "/api/assets/generate-t2a" && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastT2aRequest = body;
      if (!storedSecrets["ai_soundscape.t2a_api_key"]) {
        return sendJson(res, 400, {
          ok: false,
          error: {
            code: "T2A_NOT_CONFIGURED",
            message: "尚未配置 AI 声景 API 密钥",
            details: { fallback_suggestions: ["cc0_rain_roof_cozy"] },
          },
        });
      }
      const asset = {
        asset_id: `ai_${Date.now().toString(36)}`,
        title_zh: body.title_zh || String(body.prompt || "AI 定制声景").slice(0, 26),
        title_en: String(body.prompt || "AI Soundscape").slice(0, 40),
        category: body.category || "ambience",
        source: "ai_cache",
        kind: "audio",
        spatial_mode: body.spatial_mode || "stereo_bed",
        default_mirror_ears: false,
        ready: true,
        deletable: true,
        license: "AI-Generated",
        attribution: `T2A (${body.provider || "elevenlabs_302"})`,
        file_size_bytes: wavBuf.length,
      };
      stubState.assets.unshift(asset);
      return sendJson(res, 200, { ok: true, data: { asset, cache_hit: false, result: { ok: true } } });
    }

    if (pathname === "/api/assets/freesound/search" && req.method === "GET") {
      const q = urlObj.searchParams.get("q") || "";
      return sendJson(res, 200, {
        ok: true,
        data: {
          configured: true,
          query: q,
          clips: [
            {
              id: 900101,
              name: `Soft Rain Window (${q || "cc0"})`,
              username: "cc0_field_recordist",
              duration: 18.4,
              license: "http://creativecommons.org/publicdomain/zero/1.0/",
              description: "Gentle night rain on glass window",
            },
          ],
        },
      });
    }

    if (pathname === "/api/assets/freesound/cache" && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastFreesoundCache = body;
      const clip = body.clip || body;
      const asset = {
        asset_id: `fs_${clip.id || Date.now().toString(36)}`,
        title_zh: clip.name || "Freesound CC0 实录",
        title_en: clip.name || "Freesound CC0",
        category: "ambience",
        source: "freesound_cache",
        kind: "audio",
        spatial_mode: "stereo_bed",
        default_mirror_ears: false,
        ready: true,
        deletable: true,
        license: "CC0-1.0",
        attribution: `Freesound CC0 · ${clip.username || "community"}`,
        file_size_bytes: wavBuf.length,
      };
      stubState.assets.unshift(asset);
      return sendJson(res, 200, { ok: true, data: { asset, cache_hit: false } });
    }

    const assetAudioMatch = /^\/api\/assets\/([^/]+)\/audio$/.exec(pathname);
    if (assetAudioMatch && req.method === "GET") {
      const aid = assetAudioMatch[1];
      const item = stubState.assets.find((a) => a.asset_id === aid);
      if (!item) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "素材不存在" } });
      if (urlObj.searchParams.get("format") === "json") {
        return sendJson(res, 200, {
          ok: true,
          data: {
            asset_id: aid,
            content_type: "audio/wav",
            filename: `${aid}.wav`,
            size_bytes: wavBuf.length,
            spatial_mode: item.spatial_mode,
            default_mirror_ears: Boolean(item.default_mirror_ears),
            data_base64: wavBuf.toString("base64"),
          },
        });
      }
      res.writeHead(200, { "Content-Type": "audio/wav", "Content-Length": wavBuf.length });
      return res.end(wavBuf);
    }

    const assetUpdateMatch = /^\/api\/assets\/([^/]+)\/update$/.exec(pathname);
    if (assetUpdateMatch && req.method === "POST") {
      const aid = assetUpdateMatch[1];
      const item = stubState.assets.find((a) => a.asset_id === aid);
      if (!item) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "素材不存在" } });
      const body = await readJsonBody(req);
      stubState.lastAssetUpdate = { assetId: aid, body };
      if (body.title_zh !== undefined) item.title_zh = body.title_zh;
      if (body.category !== undefined) item.category = body.category;
      if (body.spatial_mode !== undefined) item.spatial_mode = body.spatial_mode;
      if (body.default_mirror_ears !== undefined) item.default_mirror_ears = Boolean(body.default_mirror_ears);
      if (body.mirror_ears !== undefined) item.default_mirror_ears = Boolean(body.mirror_ears);
      return sendJson(res, 200, { ok: true, data: { asset: item } });
    }

    const assetPostDelMatch = /^\/api\/assets\/([^/]+)\/delete$/.exec(pathname);
    if (assetPostDelMatch && req.method === "POST") {
      const aid = assetPostDelMatch[1];
      stubState.assets = stubState.assets.filter((a) => a.asset_id !== aid);
      return sendJson(res, 200, { ok: true, data: { asset_id: aid, deleted: true } });
    }

    const assetSingleMatch = /^\/api\/assets\/([^/]+)$/.exec(pathname);
    if (assetSingleMatch && req.method === "DELETE") {
      const aid = assetSingleMatch[1];
      stubState.assets = stubState.assets.filter((a) => a.asset_id !== aid);
      return sendJson(res, 200, { ok: true, data: { asset_id: aid, deleted: true } });
    }

    // ==================== V2 Recipes Endpoints ====================
    if (pathname === "/api/recipes" && req.method === "GET") {
      return sendJson(res, 200, { ok: true, data: { recipes: stubState.recipes } });
    }
    if (pathname === "/api/recipes" && req.method === "POST") {
      const body = await readJsonBody(req);
      const { recipe_id: _rid, id: _id, name, title, description, preset_id, payload, ...rest } = body || {};
      const recipe = {
        recipe_id: `rec_${Date.now().toString(36)}`,
        name: name || title || "未命名配方",
        description: description || "",
        preset_id: preset_id || "custom",
        payload: payload && typeof payload === "object" ? payload : rest,
      };
      stubState.recipes.unshift(recipe);
      return sendJson(res, 200, { ok: true, data: { recipe } });
    }
    const recipeDelMatch = /^\/api\/recipes\/([^/]+)\/delete$/.exec(pathname);
    if (recipeDelMatch && req.method === "POST") {
      stubState.recipes = stubState.recipes.filter((r) => r.recipe_id !== recipeDelMatch[1]);
      return sendJson(res, 200, { ok: true, data: { recipe_id: recipeDelMatch[1], deleted: true } });
    }

    if (pathname === "/api/cep/status" && req.method === "GET") {
      if (stubState.cepConnected && stubState.cepAuthStatus === "needs_authorization") {
        return sendJson(res, 200, {
          ok: true,
          data: {
            cep_enabled_in_config: true,
            connected: true,
            mode: "cep_v2.5",
            protocol_version: "2.5",
            authorization_status: "needs_authorization",
            authorization_error: "account_not_authorized",
            authorized_windows_count: 0,
            capabilities: {
              "role_identity.read": false,
              "role_context.read": false,
              "media.image.generate": false,
              "artifacts.read": false,
              "activity_lease.manage": false,
              "afterglow.record": false,
              register_capability_panel: false,
            },
            capability_details: {
              "role_identity.read": { granted: false, requires_window_grant: true },
              "role_context.read": { granted: false, requires_window_grant: true },
              "media.image.generate": { granted: false, requires_window_grant: true },
              "artifacts.read": { granted: false, requires_window_grant: true },
              "activity_lease.manage": { granted: false, requires_window_grant: true },
              "afterglow.record": { granted: false, requires_window_grant: true },
              register_capability_panel: { granted: false, requires_window_grant: false },
            },
            active_role: { role_id: "", display_name: "", avatar_url: "" },
            active_lease: { held: false, lease_id: "" },
          },
        });
      }
      return sendJson(res, 200, {
        ok: true,
        data: stubState.cepConnected
          ? {
              cep_enabled_in_config: true,
              connected: true,
              mode: "cep_v2.5",
              protocol_version: "2.5",
              authorization_status: "authorized",
              authorization_error: "",
              authorized_windows_count: 1,
              capabilities: {
                "role_identity.read": true,
                "role_context.read": true,
                "media.image.generate": true,
                "artifacts.read": true,
                "activity_lease.manage": true,
                "afterglow.record": true,
                register_capability_panel: true,
              },
              capability_details: {
                "role_identity.read": { granted: true, requires_window_grant: true },
                "role_context.read": { granted: true, requires_window_grant: true },
                "media.image.generate": { granted: true, requires_window_grant: true },
                "artifacts.read": { granted: true, requires_window_grant: true },
                "activity_lease.manage": { granted: true, requires_window_grant: true },
                "afterglow.record": { granted: true, requires_window_grant: true },
                register_capability_panel: { granted: true, requires_window_grant: false },
              },
              active_role: { role_id: "companion_hoshino", display_name: "星野", avatar_url: "" },
              active_lease: { held: false, lease_id: "" },
            }
          : {
              cep_enabled_in_config: true,
              connected: false,
              mode: "standalone",
              protocol_version: "2.5",
              authorization_status: "standalone",
              authorization_error: "",
              authorized_windows_count: 0,
              capabilities: {
                "role_identity.read": false,
                "role_context.read": false,
                "media.image.generate": false,
                "artifacts.read": false,
                "activity_lease.manage": false,
                "afterglow.record": false,
                register_capability_panel: false,
              },
              capability_details: {},
              active_role: null,
              active_lease: { held: false, lease_id: "" },
            },
      });
    }

    if (pathname === "/api/delivery-targets" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: {
          targets: [
            {
              umo: "aiocqhttp:FriendMessage:10001",
              label: "星野 · 陪伴私聊 (10001)",
              source: "cep",
              role_name: "星野",
            },
          ],
          default_target_umo: "aiocqhttp:FriendMessage:10001",
          unambiguous: true,
        },
      });
    }

    if (pathname === "/api/jobs" && req.method === "GET") {
      return sendJson(res, 200, { ok: true, data: { jobs: stubState.jobs, total: stubState.jobs.length } });
    }

    if (pathname === "/api/jobs" && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastJobPost = body;
      const sb = body.storyboard || {};
      const id = `asmr_live_${Date.now().toString(36)}`;
      const newJob = {
        job_id: id,
        status: "synthesizing",
        title: sb.title || "新建作品",
        preset_id: sb.preset_id || "sleep_whisper",
        owner_id: "demo_user",
        session_umo: "",
        storyboard: sb,
        progress: {
          job_id: id,
          stage: "synthesizing",
          progress_percent: 25,
          current_segment: 1,
          total_segments: (sb.segments || []).length || 2,
          message: "配音进度 1/" + ((sb.segments || []).length || 2),
          eta_sec: 12,
        },
        outputs: { wav: `${id}.wav`, md: `${id}.md`, thumbnail: `${id}.png` },
        metrics: {},
        error: "",
        created_at: Date.now() / 1000,
        updated_at: Date.now() / 1000,
        completed_at: null,
      };
      stubState.jobs.unshift(newJob);
      return sendJson(res, 202, { ok: true, data: { job: newJob } });
    }

    // SSE real-time progress stream
    const sseMatch = /^\/api\/jobs\/([^/]+)\/events$/.exec(pathname);
    if (sseMatch && req.method === "GET") {
      const job = stubState.jobs.find((j) => j.job_id === sseMatch[1]);
      res.writeHead(200, {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        Connection: "keep-alive",
      });
      if (!job) {
        res.end();
        return;
      }
      const total = job.storyboard?.segments?.length || 2;
      const sendEvent = (eventName, payload) => {
        if (!res.writableEnded) res.write(`event: ${eventName}\ndata: ${JSON.stringify(payload)}\n\n`);
      };
      sendEvent("progress", {
        job_id: job.job_id,
        stage: "synthesizing",
        progress_percent: 55,
        current_segment: Math.min(2, total),
        total_segments: total,
        message: `配音进度 ${Math.min(2, total)}/${total}（缓存命中 1）`,
        eta_sec: 6,
      });
      const t1 = setTimeout(() => {
        job.status = "mixing";
        job.progress = {
          job_id: job.job_id,
          stage: "mixing",
          progress_percent: 82,
          current_segment: total,
          total_segments: total,
          message: "3D KU100 双耳空间定位与恒定声景混音中…",
          eta_sec: 2,
        };
        sendEvent("progress", job.progress);
      }, 180);
      const t2 = setTimeout(() => {
        job.status = "completed";
        job.progress = {
          job_id: job.job_id,
          stage: "completed",
          progress_percent: 100,
          current_segment: total,
          total_segments: total,
          message: "已完成母带导出",
          eta_sec: 0,
        };
        sendEvent("completed", job.progress);
        if (!res.writableEnded) res.end();
      }, 420);
      req.on("close", () => {
        clearTimeout(t1);
        clearTimeout(t2);
      });
      return;
    }

    const rrMatch = /^\/api\/jobs\/([^/]+)\/segments\/(\d+)\/rerecord$/.exec(pathname);
    if (rrMatch && req.method === "POST") {
      const job = stubState.jobs.find((j) => j.job_id === rrMatch[1]);
      const idx = Number(rrMatch[2]);
      const body = await readJsonBody(req);
      stubState.lastRerecord = { jobId: rrMatch[1], idx, body };
      if (job && job.storyboard?.segments?.[idx]) {
        Object.assign(job.storyboard.segments[idx], body);
        job.status = "completed";
        job.progress.progress_percent = 100;
      }
      return sendJson(res, 202, { ok: true, data: { job, segment_index: idx } });
    }

    const deliverMatch = /^\/api\/jobs\/([^/]+)\/deliver$/.exec(pathname);
    if (deliverMatch && req.method === "POST") {
      const body = await readJsonBody(req);
      stubState.lastDelivered = { jobId: deliverMatch[1], body };
      return sendJson(res, 200, {
        ok: true,
        data: { job_id: deliverMatch[1], delivered: true, media_kind: body.media_kind || "wav", file_size_bytes: wavBuf.length, fallback_gallery_only: false },
      });
    }

    const cancelMatch = /^\/api\/jobs\/([^/]+)\/cancel$/.exec(pathname);
    if (cancelMatch && req.method === "POST") {
      const job = stubState.jobs.find((j) => j.job_id === cancelMatch[1]);
      if (job) job.status = "cancelled";
      return sendJson(res, 200, { ok: true, data: { job_id: cancelMatch[1], status: "cancelled" } });
    }

    const covRegenMatch = /^\/api\/jobs\/([^/]+)\/cover\/regenerate$/.exec(pathname);
    if (covRegenMatch && req.method === "POST") {
      const job = stubState.jobs.find((j) => j.job_id === covRegenMatch[1]);
      const body = await readJsonBody(req);
      stubState.lastCoverRegenerate = { jobId: covRegenMatch[1], body };
      if (job) {
        job.metrics = {
          ...(job.metrics || {}),
          cover_source: body.mode === "procedural" ? "procedural_fallback" : "cep_role_cover",
          cover_route_used: body.preferred_route || "online:hajimi-gpt26-flare",
          cover_fallback_reason: "",
        };
        job.status = "completed";
      }
      return sendJson(res, 202, { ok: true, data: { job } });
    }

    const covUploadMatch = /^\/api\/jobs\/([^/]+)\/cover\/upload$/.exec(pathname);
    if (covUploadMatch && req.method === "POST") {
      const job = stubState.jobs.find((j) => j.job_id === covUploadMatch[1]);
      const chunks = [];
      for await (const c of req) chunks.push(c);
      const rawBuf = Buffer.concat(chunks);
      stubState.lastCoverUpload = {
        jobId: covUploadMatch[1],
        contentType: req.headers["content-type"] || "",
        bytes: rawBuf.length,
      };
      if (job) {
        job.metrics = {
          ...(job.metrics || {}),
          cover_source: "custom_cover",
          cover_route_used: "",
          cover_fallback_reason: "",
        };
        job.status = "completed";
      }
      return sendJson(res, 202, { ok: true, data: { job } });
    }

    if (pathname === "/api/cep/image-routes" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: {
          connected: true,
          supported: true,
          default_route: "online:starbridge-gpt26-flare",
          configured_route: config.cep?.cover_image_route || "auto",
          routes: [
            { route: "auto", label: "自动跟随陪伴默认顺序 (auto)", backend: "auto", available: true, kind: "auto" },
            { route: "online:starbridge-gpt26-flare", label: "StarBridge GPT-2.6", backend: "online", available: true, kind: "online" },
            { route: "online:hajimi-gpt26-flare", label: "Hajimi GPT-2.6", backend: "online", available: true, kind: "online" },
            { route: "nai", label: "NovelAI", backend: "nai", available: true, kind: "nai" },
          ],
          reason: "",
        },
      });
    }

    const scriptMatch = /^\/api\/jobs\/([^/]+)\/script$/.exec(pathname);
    if (scriptMatch && req.method === "GET") {
      const md = `# 双语 ASMR 剧本\n\n## 分镜 1（-55° → -15° · 0.22m）\n- 原音：ねえ、今日も一日おつかれさま。\n- 译文：呐，今天一整天也辛苦啦。\n`;
      return sendJson(res, 200, {
        ok: true,
        data: { job_id: scriptMatch[1], filename: `${scriptMatch[1]}.md`, content: md },
      });
    }

    const mediaDataMatch = /^\/api\/jobs\/([^/]+)\/media-data\/([^/]+)$/.exec(pathname);
    if (mediaDataMatch && req.method === "GET") {
      const kind = mediaDataMatch[2];
      return sendJson(res, 200, {
        ok: true,
        data: {
          content_type: kind === "md" ? "text/markdown; charset=utf-8" : "image/png",
          filename: `${mediaDataMatch[1]}.${kind === "md" ? "md" : "png"}`,
          data_base64: kind === "md" ? Buffer.from("# script").toString("base64") : TINY_PNG_BASE64,
        },
      });
    }

    if (pathname === "/api/logo-data" && req.method === "GET") {
      return sendJson(res, 200, {
        ok: true,
        data: { content_type: "image/png", data_base64: TINY_PNG_BASE64 },
      });
    }

    const mediaMatch = /^\/api\/jobs\/([^/]+)\/media\/([^/]+)$/.exec(pathname);
    if (mediaMatch && req.method === "GET") {
      const kind = mediaMatch[2];
      if (kind === "md") {
        const md = `# 双语 ASMR 剧本\n\n## 分镜 1（-55° → -15° · 0.22m）\n- 原音：ねえ、今日も一日おつかれさま。\n- 译文：呐，今天一整天也辛苦啦。\n`;
        res.writeHead(200, { "Content-Type": "text/markdown; charset=utf-8" });
        return res.end(md);
      }
      if (kind === "thumbnail" || kind === "cover") {
        res.writeHead(200, { "Content-Type": "image/png" });
        return res.end(pngBuf);
      }
      res.writeHead(200, { "Content-Type": "audio/wav", "Content-Length": wavBuf.length });
      return res.end(wavBuf);
    }

    if (pathname === "/api/preview/soundscape" && req.method === "GET") {
      if (urlObj.searchParams.get("format") === "json") {
        return sendJson(res, 200, {
          ok: true,
          data: {
            content_type: "audio/wav",
            duration_sec: Number(urlObj.searchParams.get("duration_sec") || 5),
            data_base64: wavBuf.toString("base64"),
          },
        });
      }
      res.writeHead(200, { "Content-Type": "audio/wav", "Cache-Control": "no-store", "Content-Length": wavBuf.length });
      return res.end(wavBuf);
    }

    if (pathname === "/api/preview/soundscape" && req.method === "POST") {
      stubState.lastSoundscapePreview = await readJsonBody(req);
      res.writeHead(200, { "Content-Type": "audio/wav", "Cache-Control": "no-store", "Content-Length": wavBuf.length });
      return res.end(wavBuf);
    }

    const postDeleteMatch = /^\/api\/jobs\/([^/]+)\/delete$/.exec(pathname);
    if (postDeleteMatch && req.method === "POST") {
      const idx = stubState.jobs.findIndex((j) => j.job_id === postDeleteMatch[1]);
      if (idx < 0) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "任务不存在" } });
      stubState.jobs.splice(idx, 1);
      stubState.lastDeletedJobId = postDeleteMatch[1];
      return sendJson(res, 200, { ok: true, data: { job_id: postDeleteMatch[1], deleted: true } });
    }

    const singleJobMatch = /^\/api\/jobs\/([^/]+)$/.exec(pathname);
    if (singleJobMatch && req.method === "DELETE") {
      const idx = stubState.jobs.findIndex((j) => j.job_id === singleJobMatch[1]);
      if (idx < 0) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "任务不存在" } });
      stubState.jobs.splice(idx, 1);
      stubState.lastDeletedJobId = singleJobMatch[1];
      return sendJson(res, 200, { ok: true, data: { job_id: singleJobMatch[1], deleted: true } });
    }
    if (singleJobMatch && req.method === "GET") {
      const job = stubState.jobs.find((j) => j.job_id === singleJobMatch[1]);
      if (!job) return sendJson(res, 404, { ok: false, error: { code: "NOT_FOUND", message: "任务不存在" } });
      return sendJson(res, 200, { ok: true, data: job });
    }

    // Serve static files from pages/陪伴ASMR/
    const rel = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
    const abs = path.resolve(WEBUI_DIR, rel);
    if (!abs.startsWith(WEBUI_DIR) || !fs.existsSync(abs) || fs.statSync(abs).isDirectory()) {
      res.writeHead(404);
      return res.end("Not found");
    }
    const ext = path.extname(abs).toLowerCase();
    res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
    fs.createReadStream(abs).pipe(res);
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, url: `http://127.0.0.1:${addr.port}`, stubState });
    });
  });
}

async function auditContrastInPage(page, themeName, contextLabel) {
  return page.evaluate(({ themeName, contextLabel }) => {
    function parseRgba(str) {
      if (!str || str === "transparent") return [0, 0, 0, 0];
      const m = str.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[\s,/]+([\d.]+))?\s*\)/i);
      if (!m) return null;
      return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
    }
    function blend(fg, bg) {
      const a = fg[3];
      return [
        fg[0] * a + bg[0] * (1 - a),
        fg[1] * a + bg[1] * (1 - a),
        fg[2] * a + bg[2] * (1 - a),
        1,
      ];
    }
    function luminance([r, g, b]) {
      const lin = [r, g, b].map((c) => {
        const v = c / 255;
        return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
      });
      return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.7152 * 0 + 0.0722 * lin[2];
    }
    function contrast(c1, c2) {
      const l1 = luminance(c1);
      const l2 = luminance(c2);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }
    function effectiveBg(el) {
      const layers = [];
      for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
        const bg = parseRgba(getComputedStyle(cur).backgroundColor);
        if (bg && bg[3] > 0) {
          layers.push(bg);
          if (bg[3] >= 0.999) break;
        }
      }
      let base = parseRgba(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
      for (let i = layers.length - 1; i >= 0; i--) {
        base = blend(layers[i], base);
      }
      return base;
    }

    const failures = [];
    let checked = 0;
    const all = document.querySelectorAll("body *");
    for (const el of all) {
      if (el.closest("svg") || el.tagName === "SCRIPT" || el.tagName === "STYLE" || el.tagName === "OPTION") continue;
      let hasDirectText = false;
      for (const n of el.childNodes) {
        if (n.nodeType === 3 && n.textContent.trim().length > 0) {
          hasDirectText = true;
          break;
        }
      }
      if (!hasDirectText) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) < 0.9) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) continue;
      if (el.classList.contains("skip-link") || (el.classList.contains("toast") && !el.classList.contains("is-show"))) continue;

      const fg = parseRgba(cs.color);
      if (!fg) continue;
      const bg = effectiveBg(el);
      const composedFg = fg[3] < 1 ? blend(fg, bg) : fg;
      const ratio = contrast(composedFg, bg);
      checked++;
      if (ratio < 4.5) {
        failures.push({
          theme: themeName,
          context: contextLabel,
          tag: el.tagName,
          cls: el.className,
          text: el.textContent.trim().slice(0, 40),
          fg: cs.color,
          bg: `rgb(${Math.round(bg[0])},${Math.round(bg[1])},${Math.round(bg[2])})`,
          ratio: Number(ratio.toFixed(2)),
        });
      }
    }
    return { checked, failures };
  }, { themeName, contextLabel });
}

async function run() {
  const ssot = loadSsotCatalog();
  const ssotSections = ssot.sections.map((s) => s.id);
  const ssotKeys = [];
  for (const sec of ssot.sections) {
    for (const key of sec.keys) {
      ssotKeys.push({ dotted: `${sec.id}.${key}`, sec: sec.id, key, spec: ssot.schema[sec.id].items[key] });
    }
  }
  assert.equal(ssotSections.length, 9, "Expected 9 V2 sections in catalog-ssot.js");
  assert.equal(ssotKeys.length, 101, "Expected 101 V2 leaf settings in catalog-ssot.js");
  assert.equal(ssot.entries.length, 112, "Expected 112 V2 search entries in catalog-ssot.js");

  // Cross-check disk _conf_schema.json (full 101-key parity once merged onto V2 main; subset parity in pre-merge worktree)
  const diskSchema = JSON.parse(fs.readFileSync(SCHEMA_PATH, "utf8"));
  const diskSections = Object.keys(diskSchema);
  for (const sec of diskSections) {
    assert.ok(ssot.schema[sec], `Missing schema section ${sec} in catalog-ssot.js`);
    for (const [k, spec] of Object.entries(diskSchema[sec].items || {})) {
      const ssotSpec = ssot.schema[sec].items[k];
      assert.ok(ssotSpec, `Missing schema key ${sec}.${k} in catalog-ssot.js`);
      assert.equal(ssotSpec.type, spec.type, `Type mismatch on ${sec}.${k}`);
    }
  }
  if (diskSchema.ai_soundscape) {
    assert.equal(diskSections.length, 9, "Expected 9 sections in V2 _conf_schema.json");
    const diskCount = diskSections.reduce((n, s) => n + Object.keys(diskSchema[s].items || {}).length, 0);
    assert.equal(diskCount, 101, "Expected 101 leaf settings in V2 _conf_schema.json");
  }

  // Static check: styles.css must contain ZERO hardcoded #hex or rgb()/rgba() colors
  const stylesCss = fs.readFileSync(path.join(WEBUI_DIR, "styles.css"), "utf8");
  const hardcodedColorMatch = stylesCss.match(/#[0-9a-fA-F]{3,8}\b|rgba?\s*\(/g);
  assert.equal(hardcodedColorMatch, null, `Hardcoded colors found in styles.css: ${hardcodedColorMatch}`);
  console.log("[PASS] CSS variable discipline: 0 hardcoded colors in styles.css");

  // Static check: 0 directional "右侧" strings in mobile-responsive pages/陪伴ASMR/{app.js,index.html}
  for (const fname of ["app.js", "index.html"]) {
    const content = fs.readFileSync(path.join(WEBUI_DIR, fname), "utf8");
    assert.equal(content.includes("右侧"), false, `Directional '右侧' string found in ${fname}`);
  }
  console.log("[PASS] Mobile copy discipline: 0 directional '右侧' strings in app.js & index.html");

  // Static check: logo.png SHA-256 unchanged
  const logoSha = crypto.createHash("sha256").update(fs.readFileSync(path.join(WEBUI_DIR, "logo.png"))).digest("hex").toUpperCase();
  assert.equal(logoSha, EXPECTED_LOGO_SHA256, `logo.png SHA-256 drifted: ${logoSha}`);
  console.log(`[PASS] logo.png byte-for-byte SHA-256 verified (${logoSha.slice(0, 12)}…)`);

  const { server, url, stubState } = await startStubServer(ssot.schema, ssot.offlineAssets);
  const browser = await chromium.launch({ headless: true });

  const consoleErrors = [];
  const pageErrors = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.goto(url, { waitUntil: "networkidle" });

    // =========================================================================
    // 1. Logo & Brand Asset Check
    // =========================================================================
    const logoCheck = await page.evaluate(() => {
      const icon = document.querySelector('link[rel="icon"]');
      const img = document.querySelector(".brand-emblem img");
      return {
        faviconHref: icon?.getAttribute("href"),
        imgComplete: Boolean(img?.complete),
        imgWidth: img?.naturalWidth || 0,
      };
    });
    assert.equal(logoCheck.faviconHref, "./logo.png");
    assert.ok(logoCheck.imgComplete && logoCheck.imgWidth > 0, "Header logo.png must load cleanly");
    console.log(`[PASS] Plugin logo.png loaded cleanly (${logoCheck.imgWidth}px) & wired as favicon`);

    // =========================================================================
    // 2. 99/99 SSOT Config DOM Anchor, 9 Sections, 4 Presets, 7 Panels & Bounds
    // =========================================================================
    await page.click('.nav-item[data-view="settings"]');
    const domAudit = await page.evaluate((expectedKeys) => {
      const sectionIds = Array.from(document.querySelectorAll("[data-section-id]")).map((el) => el.dataset.sectionId);
      const settingKeys = Array.from(document.querySelectorAll("[data-setting-key]")).map((el) => el.dataset.settingKey);
      const presetIds = Array.from(document.querySelectorAll("[data-preset-id]")).map((el) => el.dataset.presetId);
      const panelIds = Array.from(document.querySelectorAll("[data-panel-id]")).map((el) => el.dataset.panelId);
      const missingAnchors = [];
      const boundMismatches = [];
      for (const item of expectedKeys) {
        const anchorId = `setting-${item.sec}-${item.key}`;
        const row = document.getElementById(anchorId);
        if (!row || row.dataset.settingKey !== item.dotted) {
          missingAnchors.push(item.dotted);
          continue;
        }
        if (item.spec.slider) {
          const slider = row.querySelector('input[type="range"]');
          if (!slider || Number(slider.min) !== item.spec.slider.min || Number(slider.max) !== item.spec.slider.max) {
            boundMismatches.push(item.dotted);
          }
        }
      }
      return { sectionIds, settingKeys, presetIds, panelIds, missingAnchors, boundMismatches };
    }, ssotKeys);

    assert.deepEqual(domAudit.sectionIds.sort(), [...ssotSections].sort());
    assert.equal(domAudit.settingKeys.length, 101);
    assert.deepEqual(domAudit.missingAnchors, []);
    assert.deepEqual(domAudit.boundMismatches, []);
    assert.deepEqual(domAudit.presetIds.sort(), ["heartbeat_hug", "morning_soft", "rainy_fireplace", "sleep_whisper"]);
    assert.deepEqual(domAudit.panelIds.sort(), ["assets", "gallery", "linkage", "presets", "settings", "spatial", "studio"]);
    console.log("[PASS] 101/101 SSOT config anchors, 9 sections, 4 presets, 7 panels & slider bounds verified 100%");

    // Verify dynamic CEP image route dropdown populated from GET /api/cep/image-routes
    const routeOpts = await page.evaluate(() =>
      Array.from(document.querySelectorAll('[data-config-input="cep.cover_image_route"] option')).map((o) => o.value)
    );
    assert.ok(routeOpts.includes("auto") && routeOpts.includes("online:hajimi-gpt26-flare") && routeOpts.includes("nai"), `Expected live CEP image routes in settings dropdown, got ${routeOpts}`);

    // Verify zero-over-defense UI polish: max_chat_file_mb=0 displays 不人为设限, bokeh_density=0 displays 静谧无光斑, zero artificial max on segment/duration/pause inputs
    const polishAudit = await page.evaluate(() => {
      const chatNote = document.querySelector('[data-bounds-note="video_delivery.max_chat_file_mb"]')?.textContent || "";
      const chatUnit = document.querySelector('[data-unit-tag="video_delivery.max_chat_file_mb"]')?.textContent || "";
      const bokehNote = document.querySelector('[data-bounds-note="subtitles_visual.bokeh_density"]')?.textContent || "";
      const segInput = document.querySelector('[data-config-input="general.default_segment_count"]');
      const durInput = document.querySelector('[data-config-input="general.default_duration_min"]');
      const studioDur = document.getElementById("studioDurationInput");
      const rrPause = document.getElementById("rrPause");
      const kbChecked = document.querySelector('[data-config-input="subtitles_visual.ken_burns_enabled"]')?.getAttribute("aria-checked");
      const glowChecked = document.querySelector('[data-config-input="subtitles_visual.audio_glow_bar_enabled"]')?.getAttribute("aria-checked");
      return {
        chatNote,
        chatUnit,
        bokehNote,
        segHasMax: segInput?.hasAttribute("max") ?? true,
        durHasMax: durInput?.hasAttribute("max") ?? true,
        studioDurHasMax: studioDur?.hasAttribute("max") ?? true,
        rrPauseHasMax: rrPause?.hasAttribute("max") ?? true,
        kbChecked,
        glowChecked,
      };
    });
    assert.ok(polishAudit.chatNote.includes("不人为设限（遵循平台真实上限）"), `Unexpected chatNote: ${polishAudit.chatNote}`);
    assert.equal(polishAudit.chatUnit, "不设限", `Unexpected chatUnit: ${polishAudit.chatUnit}`);
    assert.ok(polishAudit.bokehNote.includes("已关闭（静谧无光斑）"), `Unexpected bokehNote: ${polishAudit.bokehNote}`);
    assert.equal(polishAudit.segHasMax, false, "default_segment_count must have NO artificial max cap");
    assert.equal(polishAudit.durHasMax, false, "default_duration_min must have NO artificial max cap");
    assert.equal(polishAudit.studioDurHasMax, false, "studioDurationInput must have NO artificial max cap");
    assert.equal(polishAudit.rrPauseHasMax, false, "rrPause must have NO artificial max cap");
    assert.equal(polishAudit.kbChecked, "false");
    assert.equal(polishAudit.glowChecked, "false");
    console.log("[PASS] Calm default toggles, unlimited max_chat_file_mb=0 UI copy & zero artificial segment/duration/pause caps verified");

    // =========================================================================
    // 3. 99/99 Global Fuzzy Config Search (110 entries + V2 queries + IME + Jump)
    // =========================================================================
    const searchRecall = await page.evaluate((allKeys) => {
      const engine = window.AsmrSearchEngine.createEngine(window.AsmrSSOT.entries);
      const unfindable = [];
      for (const item of allKeys) {
        const byKey = engine.search(item.key, { limit: 15 }).map((r) => r.entry.id);
        const byZh = engine.search(item.spec.description.slice(0, 4), { limit: 25 }).map((r) => r.entry.id);
        if (!byKey.includes(item.dotted) || !byZh.includes(item.dotted)) {
          unfindable.push(item.dotted);
        }
      }
      const queries = [
        ["齿音", "binaural.deesser_strength"],
        ["心跳", "soundscape.heartbeat_level"],
        ["壁炉", "soundscape.fireplace_level"],
        ["断点续传", "performance.enable_segment_checkpoint"],
        ["陪伴小屋", "cep.register_companion_panel"],
        ["shuang er", "binaural.enable_binaural"],
        ["shuanger", "binaural.enable_binaural"],
        ["se", "binaural.enable_binaural"],
        ["zm", "subtitles_visual.subtitle_mode"],
        ["xt", "soundscape.heartbeat_level"],
        ["fm", "cep.auto_generate_role_cover"],
        ["deesser", "binaural.deesser_strength"],
        ["lufs", "video_delivery.target_lufs"],
        ["deser", "binaural.deesser_strength"],
        ["binaurl", "binaural.enable_binaural"],
        ["xt bpm", "soundscape.heartbeat_bpm"],
        ["雨 字幕", "subtitles_visual.subtitle_mode"],
        ["耳畔哄睡", "preset:sleep_whisper"],
        ["画廊", "panel:gallery"],
        // V2 queries
        ["302", "ai_soundscape.t2a_provider"],
        ["ku100", "binaural.hrtf_mode"],
        ["eryu", "tts.whisper_provider_id"],
        ["耳语", "tts.whisper_provider_id"],
        ["caier", "panel:assets"],
        ["采耳", "panel:assets"],
        ["miyao", "ai_soundscape.t2a_api_key"],
        ["密钥", "ai_soundscape.t2a_api_key"],
        ["shanbi", "soundscape.ducking_depth_db"],
        ["闪避", "soundscape.ducking_depth_db"],
        ["ms", "soundscape.ms_carve_depth_db"],
        ["频谱", "soundscape.ms_carve_depth_db"],
        ["fangjian", "soundscape.room_preset"],
        ["房间", "soundscape.room_preset"],
        ["freesound", "ai_soundscape.freesound_api_key"],
      ];
      const failedQueries = [];
      for (const [q, expectedId] of queries) {
        const ids = engine.search(q, { limit: 12 }).map((r) => r.entry.id);
        if (!ids.includes(expectedId)) failedQueries.push({ q, expectedId, got: ids.slice(0, 6) });
      }
      const seTop1 = engine.search("se", { limit: 1 })[0]?.entry?.id;
      return { unfindable, failedQueries, seTop1 };
    }, ssotKeys);

    assert.deepEqual(searchRecall.unfindable, [], `Unfindable keys: ${searchRecall.unfindable}`);
    assert.deepEqual(searchRecall.failedQueries, [], `Failed fuzzy queries: ${JSON.stringify(searchRecall.failedQueries)}`);
    assert.equal(searchRecall.seTop1, "binaural.enable_binaural", "Query 'se' must rank binaural.enable_binaural #1");

    // Real UI: Ctrl+K -> IME guard -> search "302" -> <mark> -> jump to ai_soundscape.t2a_api_key
    await page.click('.nav-item[data-view="gallery"]');
    await page.keyboard.press("Control+k");
    await page.waitForSelector("#searchDialog[open]");
    await page.fill("#searchInput", "302");
    const markCount = await page.locator("#searchResults mark").count();
    assert.ok(markCount > 0, "Expected highlighted <mark> match spans in search results");

    const imeSafe = await page.evaluate(() => {
      const input = document.getElementById("searchInput");
      const dialog = document.getElementById("searchDialog");
      input.dispatchEvent(new CompositionEvent("compositionstart", { data: "se" }));
      const ev = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
      Object.defineProperty(ev, "isComposing", { value: true });
      input.dispatchEvent(ev);
      const stayedOpen = dialog.open;
      input.dispatchEvent(new CompositionEvent("compositionend", { data: "se" }));
      return stayedOpen;
    });
    assert.equal(imeSafe, true, "Chinese IME isComposing guard must block premature Enter jump");

    await page.fill("#searchInput", "se");
    await page.waitForSelector('#searchResults [data-entry-id="binaural.enable_binaural"]');
    await page.keyboard.press("Enter");
    await page.waitForTimeout(150);
    const jumpedOk = await page.evaluate(() => {
      const dialog = document.getElementById("searchDialog");
      const panel = document.getElementById("panel-settings");
      const row = document.getElementById("setting-binaural-enable_binaural");
      return !dialog.open && !panel.hidden && row?.classList.contains("is-search-target");
    });
    assert.equal(jumpedOk, true, "Enter on 'se' must jump straight to binaural.enable_binaural with spotlight ring");
    console.log("[PASS] Global Fuzzy Config Search: 101/101 recall + 112 entries + all V2 queries (302/ku100/eryu/caier/miyao/shanbi/ms/fangjian/freesound) + IME guard + Spotlight Jump");

    // =========================================================================
    // 4. 4-State Security Key Capsule E2E (#settings)
    // =========================================================================
    // State 1 (saved): ai_soundscape.t2a_api_key has ****1234, blank input, eye button disabled
    const initSecretUi = await page.evaluate(() => {
      const cap = document.querySelector('[data-secret-capsule="ai_soundscape.t2a_api_key"]');
      const badge = document.querySelector('[data-secret-badge="ai_soundscape.t2a_api_key"]')?.textContent;
      const mask = document.querySelector('[data-secret-mask="ai_soundscape.t2a_api_key"]')?.textContent;
      const inp = document.querySelector('[data-secret-input="ai_soundscape.t2a_api_key"]');
      const eye = document.querySelector('[data-secret-reveal="ai_soundscape.t2a_api_key"]');
      const fsBadge = document.querySelector('[data-secret-badge="ai_soundscape.freesound_api_key"]')?.textContent;
      return {
        state: cap?.dataset.secretState,
        badge,
        mask,
        inputVal: inp?.value,
        eyeDisabled: Boolean(eye?.disabled),
        fsBadge,
      };
    });
    assert.equal(initSecretUi.state, "saved");
    assert.ok(initSecretUi.badge.includes("1234") && initSecretUi.mask === "****1234");
    assert.equal(initSecretUi.inputVal, "", "Saved secret must NEVER echo plaintext into input");
    assert.equal(initSecretUi.eyeDisabled, true, "Eye toggle must be disabled when input has no newly typed text");
    assert.equal(initSecretUi.fsBadge, "未配置");

    // Editing unrelated setting MUST preserve saved secret without sending blank overwrite!
    const durInput = page.locator('[data-config-input="general.default_duration_min"]');
    await durInput.fill("12.5");
    await page.waitForTimeout(50);
    const decErrText = await page.locator('[data-error-for="general.default_duration_min"]').textContent();
    assert.ok(decErrText && decErrText.includes("整数"), `Decimal string 12.5 must be rejected for int setting, got: ${decErrText}`);
    await durInput.fill("0");
    await page.waitForTimeout(50);
    assert.equal(await page.locator('[data-error-for="general.default_duration_min"]').isVisible(), true);
    await durInput.fill("120");
    await page.waitForTimeout(50);
    assert.equal(await page.locator('[data-error-for="general.default_duration_min"]').isVisible(), false);
    await durInput.fill("25");
    await page.click("#saveConfigNowBtn");
    await page.waitForTimeout(150);
    assert.equal(await page.locator("#configSavePill").textContent(), "已保存");
    const unrelatedPost = stubState.configPosts[stubState.configPosts.length - 1];
    assert.equal(unrelatedPost?.updates?.["general.default_duration_min"], 25);
    assert.equal(
      Object.prototype.hasOwnProperty.call(unrelatedPost?.updates || {}, "ai_soundscape.t2a_api_key"),
      false,
      "Editing unrelated config must NEVER send blank secret overwrite"
    );
    assert.equal(stubState.storedSecrets["ai_soundscape.t2a_api_key"], "sk-302-initial-secret-1234");

    // State 2 -> 3 (pending_save): typing new key enables eye toggle for unsaved text only
    await page.fill('[data-secret-input="ai_soundscape.t2a_api_key"]', "sk-302-fresh-key-9876");
    await page.waitForTimeout(60);
    const pendingSaveUi = await page.evaluate(() => {
      const cap = document.querySelector('[data-secret-capsule="ai_soundscape.t2a_api_key"]');
      const badge = document.querySelector('[data-secret-badge="ai_soundscape.t2a_api_key"]')?.textContent;
      const eye = document.querySelector('[data-secret-reveal="ai_soundscape.t2a_api_key"]');
      const inp = document.querySelector('[data-secret-input="ai_soundscape.t2a_api_key"]');
      return { state: cap?.dataset.secretState, badge, eyeDisabled: Boolean(eye?.disabled), typeBefore: inp?.type };
    });
    assert.equal(pendingSaveUi.state, "pending_save");
    assert.equal(pendingSaveUi.badge, "待保存新密钥");
    assert.equal(pendingSaveUi.eyeDisabled, false);
    assert.equal(pendingSaveUi.typeBefore, "password");

    await page.click('[data-secret-reveal="ai_soundscape.t2a_api_key"]');
    assert.equal(await page.locator('[data-secret-input="ai_soundscape.t2a_api_key"]').getAttribute("type"), "text");
    await page.click("#saveConfigNowBtn");
    await page.waitForTimeout(150);
    assert.equal(stubState.storedSecrets["ai_soundscape.t2a_api_key"], "sk-302-fresh-key-9876");
    assert.equal(await page.locator('[data-secret-mask="ai_soundscape.t2a_api_key"]').textContent(), "****9876");
    assert.equal(await page.locator('[data-secret-input="ai_soundscape.t2a_api_key"]').inputValue(), "");

    // State 4 (pending_clear): explicit "清除密钥" sends clear_secrets: ["ai_soundscape.t2a_api_key"]
    await page.click('[data-secret-clear="ai_soundscape.t2a_api_key"]');
    await page.waitForTimeout(60);
    assert.equal(await page.locator('[data-secret-badge="ai_soundscape.t2a_api_key"]').textContent(), "待清除（保存后生效）");
    await page.click("#saveConfigNowBtn");
    await page.waitForTimeout(150);
    const clearPost = stubState.configPosts[stubState.configPosts.length - 1];
    assert.deepEqual(clearPost?.clear_secrets, ["ai_soundscape.t2a_api_key"]);
    assert.equal(stubState.storedSecrets["ai_soundscape.t2a_api_key"], "");
    assert.equal(await page.locator('[data-secret-badge="ai_soundscape.t2a_api_key"]').textContent(), "未配置");

    // Re-save a key so T2A studio E2E test below succeeds cleanly
    await page.fill('[data-secret-input="ai_soundscape.t2a_api_key"]', "sk-302-live-key-1234");
    await page.click("#saveConfigNowBtn");
    await page.waitForTimeout(150);
    console.log("[PASS] 4-State Security Key Capsule E2E: saved mask -> unrelated edit preserves -> pending_save + unsaved-only reveal -> pending_clear + clear_secrets");

    // =========================================================================
    // 5. 6-Theme WCAG AA (>= 4.5:1) Audit across ALL 6 themes × ALL surfaces (incl. #assets)
    // =========================================================================
    let totalContrastNodes = 0;
    const allContrastFails = [];
    for (const theme of THEMES) {
      await page.evaluate((t) => window.AsmrStudioApp.applyTheme(t), theme);
      await page.waitForTimeout(35);
      for (const view of ["gallery", "studio", "spatial", "assets", "settings", "linkage"]) {
        await page.evaluate((v) => window.AsmrStudioApp.switchView(v), view);
        await page.waitForTimeout(25);
        const res = await auditContrastInPage(page, theme, view);
        totalContrastNodes += res.checked;
        allContrastFails.push(...res.failures);
      }
      // Check all 4 subtabs of #assets in every theme
      await page.evaluate(() => window.AsmrStudioApp.switchView("assets"));
      for (const tab of ["cc0", "t2a", "freesound", "mine"]) {
        await page.evaluate((t) => window.AsmrStudioApp.switchAssetTab(t), tab);
        await page.waitForTimeout(20);
        const res = await auditContrastInPage(page, theme, `assets-${tab}`);
        totalContrastNodes += res.checked;
        allContrastFails.push(...res.failures);
      }
      await page.evaluate(() => window.AsmrStudioApp.openSearchDialog("302"));
      await page.waitForTimeout(25);
      const searchRes = await auditContrastInPage(page, theme, "search-modal");
      totalContrastNodes += searchRes.checked;
      allContrastFails.push(...searchRes.failures);
      await page.evaluate(() => window.AsmrStudioApp.closeSearchDialog());
    }
    assert.deepEqual(
      allContrastFails,
      [],
      `WCAG AA contrast failures across 6 themes:\n${JSON.stringify(allContrastFails.slice(0, 15), null, 2)}`
    );
    console.log(`[PASS] 6-Theme WCAG AA Contrast Audit: ${totalContrastNodes} text nodes checked across 6 themes × 11 surfaces (incl. #assets 4 subtabs), 0 failures`);

    // =========================================================================
    // 6. Dual Desktop (1440x900, 1920x1080) + Mobile (360x800, 390x844) Geometry Audit
    // =========================================================================
    const viewports = [
      { name: "desktop-1440", width: 1440, height: 900, mobile: false },
      { name: "desktop-1920", width: 1920, height: 1080, mobile: false },
      { name: "mobile-360", width: 360, height: 800, mobile: true },
      { name: "mobile-390", width: 390, height: 844, mobile: true },
    ];
    let touchTargetsChecked = 0;
    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.waitForTimeout(35);
      for (const view of ["gallery", "studio", "spatial", "assets", "settings", "linkage"]) {
        await page.evaluate((v) => window.AsmrStudioApp.switchView(v), view);
        await page.waitForTimeout(25);
        const geo = await page.evaluate(({ isMobile }) => {
          const overflow = document.documentElement.scrollWidth - window.innerWidth;
          const smallTargets = [];
          let checked = 0;
          if (isMobile) {
            const sels = 'button, a[href], input:not([type="hidden"]), select, textarea, [role="switch"], [role="tab"]';
            for (const el of document.querySelectorAll(sels)) {
              if (el.classList.contains("skip-link")) continue;
              const cs = getComputedStyle(el);
              if (cs.display === "none" || cs.visibility === "hidden") continue;
              const rect = el.getBoundingClientRect();
              if (rect.width === 0 && rect.height === 0) continue;
              checked++;
              if (rect.height < 43.5 || rect.width < 43.5) {
                smallTargets.push({
                  tag: el.tagName,
                  cls: el.className,
                  id: el.id,
                  text: (el.textContent || "").trim().slice(0, 24),
                  w: Math.round(rect.width * 10) / 10,
                  h: Math.round(rect.height * 10) / 10,
                });
              }
            }
          }
          return { overflow, checked, smallTargets };
        }, { isMobile: vp.mobile });

        assert.ok(geo.overflow <= 0, `Horizontal overflow ${geo.overflow}px on ${vp.name} view=${view}`);
        assert.deepEqual(geo.smallTargets, [], `Mobile touch targets < 44px on ${vp.name} view=${view}: ${JSON.stringify(geo.smallTargets.slice(0, 10))}`);
        touchTargetsChecked += geo.checked;
      }

      // Check open Search modal & Re-record drawer & Delete dialog overflow
      await page.evaluate(() => window.AsmrStudioApp.openSearchDialog("ku100"));
      await page.waitForTimeout(25);
      const searchOverflow = await page.evaluate(() => {
        const d = document.getElementById("searchDialog");
        return Math.max(document.documentElement.scrollWidth - window.innerWidth, d.scrollWidth - d.clientWidth);
      });
      assert.ok(searchOverflow <= 0, `Search modal overflow ${searchOverflow}px on ${vp.name}`);
      await page.evaluate(() => window.AsmrStudioApp.closeSearchDialog());

      // Bounding-box non-overlap & non-collapse guard on #searchResults .search-result-item (全部 112 & eryu hits)
      if (vp.name === "desktop-1440" || vp.name === "mobile-390") {
        for (const { query, minCount, exactCount, label } of [
          { query: "", exactCount: 112, minCount: 112, label: "all-112" },
          { query: "eryu", exactCount: null, minCount: 30, label: "eryu" },
        ]) {
          await page.evaluate((q) => {
            const allBtn = document.querySelector('.scope-chip[data-search-scope="all"]');
            if (allBtn && !allBtn.classList.contains("is-active")) allBtn.click();
            window.AsmrStudioApp.openSearchDialog(q);
          }, query);
          await page.waitForTimeout(25);
          const layoutAudit = await page.evaluate(() => {
            const items = Array.from(document.querySelectorAll("#searchResults .search-result-item"));
            const overlaps = [];
            const clipped = [];
            let prevRect = null;
            for (let i = 0; i < items.length; i++) {
              const item = items[i];
              const rect = item.getBoundingClientRect();
              if (item.scrollHeight > item.clientHeight + 2) {
                clipped.push({
                  index: i,
                  id: item.dataset.entryId,
                  scrollHeight: item.scrollHeight,
                  clientHeight: item.clientHeight,
                });
              }
              if (prevRect && rect.top < prevRect.bottom - 1) {
                overlaps.push({
                  prevIndex: i - 1,
                  nextIndex: i,
                  id: item.dataset.entryId,
                  prevBottom: Math.round(prevRect.bottom * 10) / 10,
                  nextTop: Math.round(rect.top * 10) / 10,
                });
              }
              prevRect = rect;
            }
            return { count: items.length, overlaps, clipped };
          });
          if (exactCount !== null) {
            assert.equal(
              layoutAudit.count,
              exactCount,
              `Search '${label}' on ${vp.name} expected ${exactCount} items, got ${layoutAudit.count}`
            );
          } else {
            assert.ok(
              layoutAudit.count >= minCount,
              `Search '${label}' on ${vp.name} expected >= ${minCount} items, got ${layoutAudit.count}`
            );
          }
          assert.deepEqual(
            layoutAudit.overlaps,
            [],
            `Search '${label}' row overlap on ${vp.name}: ${JSON.stringify(layoutAudit.overlaps.slice(0, 5))}`
          );
          assert.deepEqual(
            layoutAudit.clipped,
            [],
            `Search '${label}' row vertical collapse on ${vp.name}: ${JSON.stringify(layoutAudit.clipped.slice(0, 5))}`
          );
          await page.evaluate(() => window.AsmrStudioApp.closeSearchDialog());
        }
      }

      await page.evaluate(() => window.AsmrStudioApp.switchView("gallery"));
      await page.click("#openRerecordBtn");
      await page.waitForSelector("#rerecordDrawer[open]");
      const drawerOverflow = await page.evaluate(() => {
        const d = document.getElementById("rerecordDrawer");
        return Math.max(document.documentElement.scrollWidth - window.innerWidth, d.scrollWidth - d.clientWidth);
      });
      assert.ok(drawerOverflow <= 0, `Re-record drawer overflow ${drawerOverflow}px on ${vp.name}`);
      await page.click("#closeRerecordBtn");

      await page.click("#deleteJobBtn");
      await page.waitForSelector("#deleteJobDialog[open]");
      await page.waitForTimeout(160);
      const delDialogAudit = await page.evaluate(({ isMobile }) => {
        const d = document.getElementById("deleteJobDialog");
        const overflow = Math.max(document.documentElement.scrollWidth - window.innerWidth, d.scrollWidth - d.clientWidth);
        const small = [];
        if (isMobile) {
          for (const btn of d.querySelectorAll("button")) {
            const r = btn.getBoundingClientRect();
            if (r.height < 43.5 || r.width < 43.5) small.push({ id: btn.id, w: r.width, h: r.height });
          }
        }
        return { overflow, small };
      }, { isMobile: vp.mobile });
      assert.ok(delDialogAudit.overflow <= 0, `Delete dialog overflow ${delDialogAudit.overflow}px on ${vp.name}`);
      assert.deepEqual(delDialogAudit.small, [], `Delete dialog buttons < 44px on ${vp.name}: ${JSON.stringify(delDialogAudit.small)}`);
      await page.click("#cancelDeleteJobBtn");
    }
    console.log(`[PASS] Dual Desktop & Mobile Geometry Audit: 0px overflow across 4 viewports × 9 surfaces (incl. #assets), ${touchTargetsChecked} mobile touch targets >= 44px, #searchResults 0 overlap/collapse (all-110 & eryu on 1440/390)`);

    // =========================================================================
    // 7. Full V2 Interactive E2E Flows (Desktop 1440x900)
    // =========================================================================
    await page.setViewportSize({ width: 1440, height: 900 });

    // Flow A: WebAudio PannerNode('HRTF') Live 3D Stage + Elevation + Mirror Ears + Constant ASMR Acoustics + 5s WAV Preview
    await page.click('.nav-item[data-view="spatial"]');
    assert.equal(await page.locator("#mixerMixMode").inputValue(), "constant_carve");
    assert.equal(await page.locator('[data-mixer-out="ducking_depth_db"]').textContent(), "0.0 dB");

    await page.click("#live3dAuditionBtn");
    await page.waitForTimeout(120);
    const hrtfStart = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
    assert.equal(hrtfStart.initialized, true, "AudioContext must be initialized on audition toggle");
    assert.equal(hrtfStart.playing, true, "HRTF engine must be playing");
    assert.equal(hrtfStart.panningModel, "HRTF", "PannerNode panningModel must be 'HRTF'");
    assert.equal(hrtfStart.hasSplitterMerger, true, "ChannelSplitter/Merger graph must be wired for mirror_ears");

    // Drag stage to left ear & change elevation -> verify positionX/Z + readouts update!
    const stageBox = await page.locator("#binauralStageSvg").boundingBox();
    assert.ok(stageBox && stageBox.width > 100);
    await page.mouse.move(stageBox.x + stageBox.width * 0.5, stageBox.y + stageBox.height * 0.5);
    await page.mouse.down();
    await page.mouse.move(stageBox.x + stageBox.width * 0.20, stageBox.y + stageBox.height * 0.65, { steps: 6 });
    await page.mouse.up();
    await page.locator("#pannerElevation").fill("20");
    await page.locator("#pannerElevation").dispatchEvent("input");
    await page.waitForTimeout(120);

    const hrtfAfterDrag = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
    assert.ok(hrtfAfterDrag.targetCoords.x < -0.05, `Expected negative X after left-ear drag, got ${JSON.stringify(hrtfAfterDrag)}`);
    assert.ok(hrtfAfterDrag.targetCoords.z < 0, `Expected negative Z (in front of listener), got ${JSON.stringify(hrtfAfterDrag)}`);
    assert.ok(hrtfAfterDrag.targetCoords.y > 0.05, `Expected positive Y after +20° elevation, got ${JSON.stringify(hrtfAfterDrag)}`);
    const panAfterDrag = await page.locator("#readoutAzimuth").textContent();
    const itdAfterDrag = await page.locator("#readoutItd").textContent();
    assert.ok(panAfterDrag.includes("左耳") && itdAfterDrag.startsWith("-"));

    // Mirror ears toggle
    await page.click("#live3dMirrorEarsBtn");
    const hrtfMirrored = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
    assert.equal(hrtfMirrored.mirrorEars, true, "mirror_ears toggle must update WebAudio Splitter/Merger state");

    // Stop live 3D audition cleanly
    await page.click("#live3dAuditionBtn");
    assert.equal((await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics())).playing, false);

    // Soundscape 5s WAV preview
    await page.click("#previewSoundscapeBtn");
    await page.waitForTimeout(220);
    const previewSrc = await page.locator("#soundscapePreviewAudio").getAttribute("src");
    assert.ok(previewSrc && previewSrc.startsWith("blob:"), "Expected real WAV blob audio preview");
    console.log(`[PASS] Flow A: WebAudio PannerNode('HRTF') Live 3D Stage (panningModel=HRTF, x=${hrtfAfterDrag.targetCoords.x}, y=${hrtfAfterDrag.targetCoords.y}, z=${hrtfAfterDrag.targetCoords.z}, mirror_ears=true) + Constant ASMR Acoustics (0.0 dB ducking) + 5s Preview`);

    // Flow B: #assets Sound & Trigger Library E2E (Filter, Custom Upload, spatial_mode update, 3D Audition, Safe Delete, CC0/KU100 Manifest Download, AI T2A, Freesound)
    await page.click('.nav-item[data-view="assets"]');
    await page.waitForSelector("#panel-assets:not([hidden])");

    // Category filter check
    const allCountBefore = await page.locator("#myAssetsGrid .asset-card").count();
    assert.ok(allCountBefore >= 5, `Expected bundled CC0 starter cards, got ${allCountBefore}`);
    await page.click('#assetCategoryPills [data-asset-cat="heartbeat"]');
    const hbCount = await page.locator("#myAssetsGrid .asset-card").count();
    assert.ok(hbCount >= 1 && hbCount < allCountBefore, "Category filter must narrow asset cards");
    await page.click('#assetCategoryPills [data-asset-cat="all"]');

    // Custom upload via FileReader -> POST /api/assets/upload JSON base64
    const wavUploadBuf = createValidStereoWav(0.15, 48000);
    await page.setInputFiles("#assetUploadInput", {
      name: "ku100_ear_cleaning_feather.wav",
      mimeType: "audio/wav",
      buffer: wavUploadBuf,
    });
    await page.waitForFunction(() => Boolean(document.querySelector('#myAssetsGrid [data-asset-card^="custom_"]')), null, { timeout: 4000 });
    const uploadedId = await page.locator('#myAssetsGrid [data-asset-card^="custom_"]').first().getAttribute("data-asset-card");
    assert.ok(stubState.lastAssetUpload && stubState.lastAssetUpload.data_base64.length > 20, "Upload must send base64 JSON payload");
    const uploadedSpatialMode = await page.locator(`[data-asset-spatial-select="${uploadedId}"]`).inputValue();
    assert.equal(uploadedSpatialMode, "passthrough_binaural", "KU100 ear-cleaning upload must auto-detect passthrough_binaural");

    // Update spatial_mode & mirror_ears
    await page.selectOption(`[data-asset-spatial-select="${uploadedId}"]`, "hrtf_mono");
    await page.waitForTimeout(100);
    assert.equal(stubState.lastAssetUpdate?.body?.spatial_mode, "hrtf_mono");
    await page.click(`[data-asset-mirror="${uploadedId}"]`);
    await page.waitForTimeout(100);
    assert.equal(stubState.lastAssetUpdate?.body?.default_mirror_ears, true);

    // 1-click 3D Audition from Asset Library -> loads into WebAudio HRTF player
    await page.click(`[data-asset-audition="${uploadedId}"]`);
    await page.waitForSelector("#assetAuditionBanner:not([hidden])", { timeout: 3000 });
    const assetDiag = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
    assert.equal(assetDiag.playing, true);
    assert.equal(assetDiag.sourceType, "asset");
    await page.click("#assetAuditionStopBtn");

    // Safe <dialog> delete custom asset
    await page.click(`[data-asset-delete="${uploadedId}"]`);
    await page.waitForSelector("#deleteAssetDialog[open]");
    await page.click("#confirmDeleteAssetBtn");
    await page.waitForTimeout(150);
    assert.equal(await page.locator(`[data-asset-card="${uploadedId}"]`).count(), 0);

    // Tab 2: CC0 & KU100 SOFA 1-click download
    await page.click('[data-asset-tab="cc0"]');
    await page.click('[data-manifest-download="sofa_sadie2_ku100_d1"]');
    await page.waitForTimeout(150);
    assert.equal(stubState.lastManifestDownload?.entry_id, "sofa_sadie2_ku100_d1");
    assert.ok((await page.locator('[data-manifest-card="sofa_sadie2_ku100_d1"]').textContent()).includes("已缓存在本地"));

    // Tab 3: AI T2A Soundscape Workbench
    await page.click('[data-asset-tab="t2a"]');
    await page.click('[data-t2a-prompt*="冬夜窗外细雪"]');
    await page.click("#t2aGenerateBtn");
    await page.waitForSelector("#t2aResultCard:not([hidden])", { timeout: 3000 });
    assert.ok(stubState.lastT2aRequest?.prompt?.includes("冬夜窗外细雪"));

    // Tab 4: Freesound CC0 Search & Cache
    await page.click('[data-asset-tab="freesound"]');
    await page.fill("#freesoundSearchInput", "soft rain");
    await page.click("#freesoundSearchBtn");
    await page.waitForSelector('[data-freesound-cache="0"]', { timeout: 3000 });
    await page.click('[data-freesound-cache="0"]');
    await page.waitForTimeout(150);
    assert.ok(stubState.lastFreesoundCache?.clip?.id === 900101);
    console.log("[PASS] Flow B: #assets Library E2E (category filter, base64 upload + passthrough_binaural, spatial_mode/mirror update, 3D audition, <dialog> delete, KU100 SOFA download, AI T2A, Freesound CC0)");

    // Flow C: Upgraded #studio Director Controls (voice_style, delivery_cues, audio_layers, foley_cues, Saved Recipes) + SSE + Gallery
    await page.click('.nav-item[data-view="studio"]');
    await page.click("#preset-rainy_fireplace");
    await page.selectOption('#storyboardList .segment-card:nth-child(1) select[data-seg-field="voice_style"]', "whisper");
    await page.click('#storyboardList .segment-card:nth-child(1) [data-seg-cue="sigh"]');
    await page.click("#directorComposer summary");
    await page.click("#addAudioLayerBtn");
    await page.click("#addFoleyCueBtn");

    // Save, switch away, reload from nested recipe.payload (B3), verify restore, then delete!
    await page.click("#saveRecipeBtn");
    await page.waitForSelector("#saveRecipeDialog[open]");
    await page.fill("#recipeNameInput", "深夜壁炉采耳配方");
    await page.click("#confirmSaveRecipeBtn");
    await page.waitForTimeout(150);
    assert.ok((await page.locator("#recipesList").textContent()).includes("深夜壁炉采耳配方"));

    // Clear layers/cues and switch to another preset, then click saved recipe pill to verify recipe.payload unwrap!
    await page.click('#audioLayersList [data-layer-del="0"]');
    await page.click('#foleyCuesList [data-cue-del="0"]');
    assert.equal(await page.locator("#audioLayersList .composer-row-card").count(), 0);
    assert.equal(await page.locator("#foleyCuesList .composer-row-card").count(), 0);
    await page.click("#preset-morning_soft");
    await page.click('#recipesList [data-load-recipe]');
    await page.waitForTimeout(100);
    assert.equal(await page.locator("#audioLayersList .composer-row-card").count(), 1, "Saved recipe must restore audio_layers from recipe.payload");
    assert.equal(await page.locator("#foleyCuesList .composer-row-card").count(), 1, "Saved recipe must restore foley_cues from recipe.payload");
    assert.equal(
      await page.locator('#storyboardList .segment-card:nth-child(1) select[data-seg-field="voice_style"]').inputValue(),
      "whisper",
      "Saved recipe must restore segment voice_style from recipe.payload"
    );

    await page.click('#recipesList [data-delete-recipe]');
    await page.waitForTimeout(120);

    // Start render & verify Director fields sent to POST /api/jobs
    await page.click("#startRenderBtn");
    await page.waitForSelector("#panel-gallery:not([hidden])");
    await page.waitForFunction(() => document.getElementById("activeRenderStrip")?.hidden === true, null, { timeout: 5000 });
    assert.equal(stubState.lastJobPost?.storyboard?.segments?.[0]?.voice_style, "whisper");
    assert.ok(stubState.lastJobPost?.storyboard?.segments?.[0]?.delivery_cues?.includes("sigh"));
    assert.equal(stubState.lastJobPost?.storyboard?.audio_layers?.length, 1);
    assert.equal(stubState.lastJobPost?.storyboard?.foley_cues?.length, 1);

    // Deliver (with auto-preselected target from /api/delivery-targets + .md toggle + 4 metric chips), Script, Re-record, Delete
    assert.equal(await page.locator("#theaterMetrics .metric-chip").count(), 4, "Theater metrics must show symmetrical 4 chips (incl. 作品时长)");
    assert.ok((await page.locator("#theaterMetrics").textContent()).includes("作品时长"));
    assert.equal(await page.locator("#deliverTargetSelect").inputValue(), "aiocqhttp:FriendMessage:10001");
    await page.check("#deliverIncludeMdToggle");
    await page.click("#deliverQqBtn");
    await page.waitForTimeout(100);
    assert.ok(stubState.lastDelivered?.jobId);
    assert.equal(stubState.lastDelivered?.body?.target_umo, "aiocqhttp:FriendMessage:10001");
    assert.equal(stubState.lastDelivered?.body?.include_script_md, true);
    await page.click("#openScriptBtn");
    await page.waitForSelector("#scriptDrawer[open]");
    await page.waitForFunction(() => document.getElementById("scriptPreviewBox")?.textContent?.includes("分镜 1"));
    await page.click("#closeScriptBtn");
    await page.click("#openRerecordBtn");
    await page.waitForSelector("#rerecordDrawer[open]");
    await page.fill("#rrTextSpoken", "耳元でそっと囁くよ、おやすみなさい。");
    await page.selectOption("#rrVoiceStyle", "whisper");
    await page.check("#rrForceNewTake");
    await page.click("#submitRerecordBtn");
    await page.waitForTimeout(150);
    assert.equal(stubState.lastRerecord?.body?.voice_style, "whisper");
    await page.click("#deleteJobBtn");
    await page.waitForSelector("#deleteJobDialog[open]");
    await page.click("#confirmDeleteJobBtn");
    await page.waitForTimeout(150);
    assert.equal(await page.locator("#galleryGrid .work-card").count(), 1);
    console.log("[PASS] Flow C: #studio V2 Director Controls (voice_style/delivery_cues/audio_layers/foley_cues + Recipes) -> Live SSE -> Gallery -> Deliver -> Script -> Re-record -> Delete");

    // Verify HTML entity non-truncation regression (#928: Gonzalo & Roberto must never slice mid-&amp; into &am)
    await page.click('.nav-item[data-view="assets"]');
    await page.waitForTimeout(80);
    const brokenAmpEntity = await page.evaluate(() => {
      const subs = Array.from(document.querySelectorAll("#myAssetsGrid .asset-card-sub")).map((el) => el.textContent || "");
      return subs.filter((t) => t.includes("&am") || t.includes("&amp;"));
    });
    assert.deepEqual(brokenAmpEntity, [], `Broken HTML entity slice found in asset cards: ${brokenAmpEntity}`);

    // Verify Gallery cover fallback badge + fast cover retry + custom cover upload E2E
    await page.click('.nav-item[data-view="gallery"]');
    await page.click('[data-select-job="asmr_demo0001"]');
    await page.waitForTimeout(80);
    assert.ok(
      (await page.locator('[data-cover-fallback-badge="asmr_demo0001"]').textContent()).includes("星光兜底封面"),
      "Procedural fallback job must display warm fallback cover badge"
    );
    assert.ok(
      (await page.locator("#theaterCoverFallbackBadge").textContent()).includes("可重试角色封面"),
      "Theater header must display cover fallback badge"
    );
    await page.click("#openRegenerateCoverBtn");
    await page.waitForSelector("#regenerateCoverDialog[open]");
    await page.selectOption("#regenCoverMode", "cep");
    await page.selectOption("#regenCoverRoute", "online:hajimi-gpt26-flare");
    await page.fill("#regenCoverPrompt", "warm winter lamp");
    await page.click("#confirmRegenCoverBtn");
    await page.waitForTimeout(150);
    assert.equal(stubState.lastCoverRegenerate?.jobId, "asmr_demo0001");
    assert.equal(stubState.lastCoverRegenerate?.body?.preferred_route, "online:hajimi-gpt26-flare");
    assert.equal(await page.locator("#theaterCoverFallbackBadge").count(), 0, "Fallback badge must clear after CEP cover retry succeeds");

    await page.click("#openUploadCoverBtn");
    await page.waitForSelector("#uploadCoverDialog[open]");
    await page.setInputFiles("#uploadCoverFileInput", {
      name: "custom_cover.png",
      mimeType: "image/png",
      buffer: Buffer.from(TINY_PNG_BASE64, "base64"),
    });
    await page.click("#confirmUploadCoverBtn");
    await page.waitForTimeout(150);
    assert.equal(stubState.lastCoverUpload?.jobId, "asmr_demo0001");
    assert.ok(stubState.lastCoverUpload?.contentType.includes("multipart/form-data"), "Direct HTTP cover upload must send multipart/form-data");
    console.log("[PASS] Cover Fallback Badge + Fast CEP Cover Retry + Multipart Custom Cover Upload + Attribution HTML Entity Safety verified");

    // Flow D: CEP v2.5 Standalone vs Needs-Authorization (honest amber!) vs Authorized Connected
    await page.click('.nav-item[data-view="linkage"]');
    assert.ok((await page.locator("#cepHeroCard").textContent()).includes("独立满血运行模式"));

    // Connected host WITHOUT window grant -> MUST show amber needs_authorization, NOT green 6/6 or ID: standalone!
    stubState.cepConnected = true;
    stubState.cepAuthStatus = "needs_authorization";
    await page.click("#refreshCepBtn");
    await page.waitForTimeout(150);
    const needsAuthText = await page.locator("#cepHeroCard").textContent();
    assert.ok(needsAuthText.includes("待在「陪伴小屋 → 外部插件授权」勾选私聊窗口"), `Expected amber auth guidance, got: ${needsAuthText}`);
    assert.equal(needsAuthText.includes("ID: standalone"), false, "Must NEVER display misleading ID: standalone when connected");
    assert.equal(await page.locator("#cepCapabilityGrid .pill-ok").count(), 0, "Ungranted capabilities must NOT show green pill-ok");
    assert.equal(await page.locator("#cepCapabilityGrid .pill-warn").count(), 6, "Ungranted capabilities must show amber pill-warn");

    // Authorized window -> green connected + real role name + 6/6 pill-ok!
    stubState.cepAuthStatus = "authorized";
    await page.click("#refreshCepBtn");
    await page.waitForTimeout(150);
    const connectedText = await page.locator("#cepHeroCard").textContent();
    assert.ok(connectedText.includes("已联动") && connectedText.includes("星野"));
    assert.equal(await page.locator('#cepCapabilityGrid .pill-ok').count(), 6);
    console.log("[PASS] Flow D: CEP v2.5 standalone / needs_authorization (honest amber) / authorized (6/6) tri-state verified");

    // =========================================================================
    // 8. Suite 7: Sandboxed AstrBotPluginView Bridge Simulation (V1 + V2 Assets/Audio/Secrets, 0 raw fetch leaks!)
    // =========================================================================
    const wavBase64 = createValidStereoWav(0.2, 48000).toString("base64");
    const bridgeContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const bridgePage = await bridgeContext.newPage();
    bridgePage.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(`[bridge] ${msg.text()}`);
    });
    bridgePage.on("pageerror", (err) => pageErrors.push(`[bridge] ${err.message}`));

    await bridgePage.addInitScript(({ wavBase64, pngBase64, starterAssets }) => {
      const log = {
        rawFetchCalls: [],
        rawEventSourceCalls: [],
        bridgeCalls: [],
        downloads: [],
        sseSubscriptions: [],
        revokedBlobUrls: [],
        contextHandlers: [],
      };
      window.__BRIDGE_LOG__ = log;

      const origFetch = window.fetch.bind(window);
      window.fetch = function (input, init) {
        const u = typeof input === "string" ? input : (input && input.url) || "";
        if (u.includes("/api/")) log.rawFetchCalls.push({ url: u, method: init?.method || "GET" });
        return origFetch(input, init);
      };

      const OrigES = window.EventSource;
      window.EventSource = function (u) {
        log.rawEventSourceCalls.push(String(u));
        return new OrigES(u);
      };

      const origRevoke = URL.revokeObjectURL.bind(URL);
      URL.revokeObjectURL = function (u) {
        log.revokedBlobUrls.push(String(u));
        return origRevoke(u);
      };

      let bridgeSecrets = {
        "ai_soundscape.t2a_api_key": { configured: true, last4: "1234", masked: "****1234" },
        "ai_soundscape.freesound_api_key": { configured: false, last4: "", masked: "" },
      };
      let bridgeAssets = JSON.parse(JSON.stringify(starterAssets));
      let bridgeRecipes = [];
      let bridgeJobs = [
        {
          job_id: "asmr_bridge_1",
          status: "completed",
          title: "「星光耳语」沙箱桥接作品",
          preset_id: "sleep_whisper",
          storyboard: {
            title: "「星光耳语」沙箱桥接作品",
            subtitle: "PluginViewFrame 沙箱模式验证",
            preset_id: "sleep_whisper",
            language_pair: "ja-zh",
            role_name: "星野",
            target_duration_min: 12,
            segments: [
              { index: 0, text_spoken: "おやすみ。", text_subtitle_primary: "おやすみ。", text_subtitle_secondary: "晚安。", pan_start_deg: -30, pan_end_deg: 30, distance_m: 0.24, pause_after_sec: 1.5 },
            ],
            video: { resolution: "720p", target_lufs: -18.0 },
          },
          progress: { progress_percent: 100, current_segment: 1, total_segments: 1, stage: "completed" },
          outputs: { wav: "b.wav", md: "b.md", cover: "b.png" },
          signed_media_urls: {},
        },
        {
          job_id: "asmr_bridge_2",
          status: "completed",
          title: "「星光耳语」第二部作品",
          preset_id: "rainy_fireplace",
          storyboard: {
            title: "「星光耳语」第二部作品",
            subtitle: "保留第二部作品验证删除与切换",
            preset_id: "rainy_fireplace",
            language_pair: "ja-zh",
            role_name: "星野",
            target_duration_min: 15,
            segments: [
              { index: 0, text_spoken: "雨の音。", text_subtitle_primary: "雨の音。", text_subtitle_secondary: "雨声。", pan_start_deg: -20, pan_end_deg: 20, distance_m: 0.30, pause_after_sec: 1.4 },
            ],
            video: { resolution: "720p", target_lufs: -18.0 },
          },
          progress: { progress_percent: 100, current_segment: 1, total_segments: 1, stage: "completed" },
          outputs: { wav: "b2.wav", md: "b2.md" },
          signed_media_urls: {},
        },
      ];

      let currentCtx = { pluginName: "astrbot_plugin_asmr_companion", isDark: false, theme: "sage_mist", target: "plugin_page" };
      let sseCounter = 0;

      window.__SIMULATE_HOST_CONTEXT__ = (nextCtx) => {
        currentCtx = { ...currentCtx, ...nextCtx };
        const bridgeMode = currentCtx.isDark ? "dark" : "light";
        document.documentElement.setAttribute("data-theme", bridgeMode);
        document.documentElement.style.colorScheme = bridgeMode;
        for (const h of log.contextHandlers) h(currentCtx);
      };

      window.__ENABLE_STOCK_BRIDGE_NO_DELETE__ = () => {
        delete window.AstrBotPluginView.apiDelete;
      };

      window.AstrBotPluginView = {
        ready: async () => currentCtx,
        getContext: () => currentCtx,
        onContext(handler) {
          log.contextHandlers.push(handler);
          handler(currentCtx);
          return () => {};
        },
        async apiGet(endpoint, params) {
          log.bridgeCalls.push({ method: "GET", endpoint, params });
          if (endpoint === "api/status") {
            return { runtime: { ffmpeg_available: true, detected_encoder: "h264_nvenc" }, queue: { completed_jobs: bridgeJobs.length, cached_segments: 12 }, tts_providers: [] };
          }
          if (endpoint === "api/config") return { config: {}, secrets: JSON.parse(JSON.stringify(bridgeSecrets)) };
          if (endpoint === "api/presets") return { presets: [] };
          if (endpoint === "api/search-catalog") return { version: "2.0", entries: [] };
          if (endpoint === "api/assets") return { assets: JSON.parse(JSON.stringify(bridgeAssets)) };
          if (endpoint === "api/recipes") return { recipes: JSON.parse(JSON.stringify(bridgeRecipes)) };
          if (endpoint === "api/jobs") return { jobs: JSON.parse(JSON.stringify(bridgeJobs)), total: bridgeJobs.length };
          if (endpoint === "api/delivery-targets") {
            return {
              targets: [{ umo: "onebot_qq:FriendMessage:100001", label: "星野 · 陪伴私聊 (100001)", source: "cep" }],
              default_target_umo: "onebot_qq:FriendMessage:100001",
              unambiguous: true,
            };
          }
          if (endpoint === "api/cep/status") return { cep_enabled_in_config: true, connected: false, protocol_version: "2.5", authorization_status: "standalone", capabilities: {} };
          if (endpoint === "api/cep/image-routes") return { connected: false, supported: false, default_route: "auto", configured_route: "auto", routes: [{ route: "auto", label: "自动跟随陪伴默认顺序 (auto)", backend: "auto", available: true, kind: "auto" }], reason: "standalone" };
          if (endpoint === "api/logo-data") return { content_type: "image/png", data_base64: pngBase64 };
          if (endpoint === "api/preview/soundscape") {
            if (params?.format !== "json") throw new Error("Bridge preview must pass format=json");
            return { content_type: "audio/wav", duration_sec: 5, data_base64: wavBase64 };
          }
          const assetAud = /^api\/assets\/([^/]+)\/audio$/.exec(endpoint);
          if (assetAud) {
            if (params?.format !== "json") throw new Error("Bridge asset audio must pass format=json");
            const found = bridgeAssets.find((a) => a.asset_id === assetAud[1]);
            return {
              asset_id: assetAud[1],
              content_type: "audio/wav",
              filename: `${assetAud[1]}.wav`,
              spatial_mode: found?.spatial_mode || "hrtf_mono",
              default_mirror_ears: Boolean(found?.default_mirror_ears),
              data_base64: wavBase64,
            };
          }
          const sc = /^api\/jobs\/([^/]+)\/script$/.exec(endpoint);
          if (sc) return { job_id: sc[1], filename: `${sc[1]}.md`, content: "# 沙箱双语剧本\n\n## 分镜 1\n- 原音：おやすみ。\n- 译文：晚安。" };
          const md = /^api\/jobs\/([^/]+)\/media-data\/([^/]+)$/.exec(endpoint);
          if (md) return { content_type: "image/png", filename: `${md[1]}.png`, data_base64: pngBase64 };
          throw Object.assign(new Error("404 Not Found: " + endpoint), { status: 404 });
        },
        async apiPost(endpoint, body) {
          log.bridgeCalls.push({ method: "POST", endpoint, body });
          if (endpoint === "api/config" && body?.updates?.["general.auto_title_prefix"] === "__TRIGGER_422__") {
            throw Object.assign(new Error("参数校验拒绝 (422)"), { status: 422, code: "VALIDATION_ERROR" });
          }
          if (endpoint === "api/config") {
            for (const sk of body?.clear_secrets || []) {
              if (bridgeSecrets[sk]) bridgeSecrets[sk] = { configured: false, last4: "", masked: "" };
            }
            for (const [k, v] of Object.entries(body?.updates || {})) {
              if (bridgeSecrets[k] && typeof v === "string" && v.trim()) {
                const t = v.trim().slice(-4);
                bridgeSecrets[k] = { configured: true, last4: t, masked: `****${t}` };
              }
            }
            return { config: {}, secrets: JSON.parse(JSON.stringify(bridgeSecrets)) };
          }
          if (endpoint === "api/assets/upload") {
            const a = {
              asset_id: "bridge_custom_1",
              title_zh: body?.title_zh || "沙箱导入采耳",
              category: "ear_cleaning",
              source: "custom",
              kind: "audio",
              spatial_mode: "passthrough_binaural",
              default_mirror_ears: false,
              ready: true,
              deletable: true,
              license: "User-Imported",
              file_size_bytes: 12000,
            };
            bridgeAssets.unshift(a);
            return { asset: a };
          }
          if (endpoint === "api/assets/download-manifest") {
            const found = bridgeAssets.find((a) => a.asset_id === body?.entry_id);
            if (found) found.ready = true;
            return { asset: found };
          }
          const assetDelPost = /^api\/assets\/([^/]+)\/delete$/.exec(endpoint);
          if (assetDelPost) {
            bridgeAssets = bridgeAssets.filter((a) => a.asset_id !== assetDelPost[1]);
            return { asset_id: assetDelPost[1], deleted: true };
          }
          if (endpoint === "api/jobs") {
            const j = {
              job_id: "asmr_bridge_live",
              status: "synthesizing",
              title: body?.storyboard?.title || "桥接实时任务",
              preset_id: body?.storyboard?.preset_id || "sleep_whisper",
              storyboard: body?.storyboard,
              progress: { stage: "synthesizing", progress_percent: 30, current_segment: 1, total_segments: 2, message: "桥接 SSE 配音中…" },
              outputs: { wav: "live.wav", md: "live.md" },
              signed_media_urls: {},
            };
            bridgeJobs.unshift(j);
            return { job: j };
          }
          const postDel = /^api\/jobs\/([^/]+)\/delete$/.exec(endpoint);
          if (postDel) {
            bridgeJobs = bridgeJobs.filter((j) => j.job_id !== postDel[1]);
            return { job_id: postDel[1], deleted: true };
          }
          const mediaTok = /^api\/jobs\/([^/]+)\/media-token\/([^/]+)$/.exec(endpoint);
          if (mediaTok) {
            if (window.__BRIDGE_ENABLE_MEDIA_TOKENS__ && (mediaTok[2] === "video" || mediaTok[2] === "audio")) {
              return {
                ok: true,
                token: `remote_tok_${mediaTok[2]}_1`,
                url: `/api/v1/files/tokens/remote_tok_${mediaTok[2]}_1`,
                content_type: mediaTok[2] === "video" ? "video/mp4" : "audio/wav",
                expires_in: 3600,
              };
            }
            throw Object.assign(new Error("FILE_TOKEN_UNAVAILABLE"), { status: 501 });
          }
          return { ok: true };
        },
        async apiDelete(endpoint, params) {
          log.bridgeCalls.push({ method: "DELETE", endpoint, params });
          const m = /^api\/jobs\/([^/]+)$/.exec(endpoint);
          if (m) {
            bridgeJobs = bridgeJobs.filter((j) => j.job_id !== m[1]);
            return { job_id: m[1], deleted: true };
          }
          const am = /^api\/assets\/([^/]+)$/.exec(endpoint);
          if (am) {
            bridgeAssets = bridgeAssets.filter((a) => a.asset_id !== am[1]);
            return { asset_id: am[1], deleted: true };
          }
          throw Object.assign(new Error("409 Conflict"), { status: 409 });
        },
        async subscribeSSE(endpoint, handlers) {
          const id = `sub_${++sseCounter}`;
          log.sseSubscriptions.push({ id, endpoint });
          setTimeout(() => {
            handlers?.onOpen?.();
            handlers?.onMessage?.({
              eventType: "progress",
              parsed: { stage: "mixing", progress_percent: 75, current_segment: 2, total_segments: 2, message: "桥接 SSE 双耳混音中…" },
            });
          }, 50);
          setTimeout(() => {
            const live = bridgeJobs.find((j) => j.job_id === "asmr_bridge_live");
            if (live) {
              live.status = "completed";
              live.progress.progress_percent = 100;
            }
            handlers?.onMessage?.({
              eventType: "completed",
              parsed: { stage: "completed", progress_percent: 100, current_segment: 2, total_segments: 2, message: "完成" },
            });
          }, 160);
          return id;
        },
        async unsubscribeSSE(id) {
          log.bridgeCalls.push({ method: "SSE_UNSUB", endpoint: id });
        },
        async download(endpoint, params, filename) {
          log.downloads.push({ endpoint, params, filename });
          return { filename };
        },
      };
      window.AstrBotPluginPage = window.AstrBotPluginView;
    }, { wavBase64, pngBase64: TINY_PNG_BASE64, starterAssets: ssot.offlineAssets });

    await bridgePage.goto(url, { waitUntil: "networkidle" });
    await bridgePage.waitForTimeout(200);

    // 7.1 Theme sync & manual palette preservation
    assert.equal(await bridgePage.evaluate(() => document.documentElement.dataset.theme), "sage_mist");
    await bridgePage.evaluate(() => window.__SIMULATE_HOST_CONTEXT__({ theme: "moonlight", isDark: true }));
    assert.equal(await bridgePage.evaluate(() => document.documentElement.dataset.theme), "moonlight");
    await bridgePage.click("#themeMenuBtn");
    await bridgePage.click('#themeGrid [data-theme-option="walnut_night"]');
    await bridgePage.evaluate(() => window.__SIMULATE_HOST_CONTEXT__({ isDark: false, theme: "" }));
    assert.equal(await bridgePage.evaluate(() => document.documentElement.dataset.theme), "walnut_night");

    // 7.2 Sandboxed logo & cover fallback
    await bridgePage.evaluate(() => document.querySelector(".brand-emblem img")?.dispatchEvent(new Event("error")));
    await bridgePage.waitForFunction(() => document.querySelector(".brand-emblem img")?.getAttribute("src")?.startsWith("data:image/png;base64,"));
    assert.ok((await bridgePage.locator('#galleryGrid img[data-cover-job="asmr_bridge_1"]').getAttribute("src"))?.startsWith("data:image/png;base64,"));

    // 7.3 Script & download
    await bridgePage.click("#openScriptBtn");
    await bridgePage.waitForFunction(() => document.getElementById("scriptPreviewBox")?.textContent?.includes("沙箱双语剧本"));
    await bridgePage.click("#downloadScriptLink");
    await bridgePage.click("#closeScriptBtn");
    await bridgePage.click("#downloadMediaLink");

    // 7.4 Bridge soundscape preview + Blob revoke
    await bridgePage.click('.nav-item[data-view="spatial"]');
    await bridgePage.click("#previewSoundscapeBtn");
    await bridgePage.waitForTimeout(150);
    const firstBlobSrc = await bridgePage.locator("#soundscapePreviewAudio").getAttribute("src");
    assert.ok(firstBlobSrc?.startsWith("blob:"));
    await bridgePage.evaluate(() => { document.getElementById("soundscapePreviewAudio").pause(); });
    await bridgePage.click("#previewSoundscapeBtn");
    await bridgePage.waitForTimeout(150);

    // 7.5 V2 Assets inside Sandboxed Bridge: upload base64, audition via ?format=json into WebAudio HRTF, manifest download, stock POST delete!
    await bridgePage.click('.nav-item[data-view="assets"]');
    await bridgePage.setInputFiles("#assetUploadInput", {
      name: "bridge_ku100_ear.wav",
      mimeType: "audio/wav",
      buffer: createValidStereoWav(0.12, 48000),
    });
    await bridgePage.waitForSelector('[data-asset-card="bridge_custom_1"]', { timeout: 3000 });
    await bridgePage.click('[data-asset-audition="bridge_custom_1"]');
    await bridgePage.waitForSelector("#assetAuditionBanner:not([hidden])", { timeout: 3000 });
    assert.equal((await bridgePage.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics())).playing, true);
    await bridgePage.click("#assetAuditionStopBtn");

    await bridgePage.click('[data-asset-tab="cc0"]');
    await bridgePage.click('[data-manifest-download="sofa_sadie2_ku100_d1"]');
    await bridgePage.waitForTimeout(120);

    // 7.6 4-state secret clear_secrets + 422 error passthrough in bridge mode
    await bridgePage.click('.nav-item[data-view="settings"]');
    assert.equal(await bridgePage.locator('[data-secret-mask="ai_soundscape.t2a_api_key"]').textContent(), "****1234");
    await bridgePage.click('[data-secret-clear="ai_soundscape.t2a_api_key"]');
    await bridgePage.click("#saveConfigNowBtn");
    await bridgePage.waitForTimeout(120);
    assert.equal(await bridgePage.locator('[data-secret-badge="ai_soundscape.t2a_api_key"]').textContent(), "未配置");

    await bridgePage.fill('[data-config-input="general.auto_title_prefix"]', "__TRIGGER_422__");
    await bridgePage.click("#saveConfigNowBtn");
    await bridgePage.waitForTimeout(150);
    assert.equal(await bridgePage.locator("#configSavePill").textContent(), "保存失败");
    assert.ok((await bridgePage.locator("#toast").textContent()).includes("422"));

    // 7.7 Studio preset B2 check + bridge SSE + stock POST/delete fallback
    await bridgePage.click('.nav-item[data-view="studio"]');
    await bridgePage.click("#preset-rainy_fireplace");
    assert.equal(Number(await bridgePage.locator("#mixerPanWidth").inputValue()), 0.88);
    await bridgePage.click("#startRenderBtn");
    await bridgePage.waitForFunction(
      () => document.querySelectorAll("#galleryGrid .work-card").length === 3 && document.getElementById("activeRenderStrip")?.hidden === true,
      null,
      { timeout: 4000 }
    );
    await bridgePage.click('#galleryGrid [data-delete-job="asmr_bridge_live"]');
    await bridgePage.waitForSelector("#deleteJobDialog[open]");
    await bridgePage.click("#confirmDeleteJobBtn");
    await bridgePage.waitForTimeout(100);
    await bridgePage.evaluate(() => window.__ENABLE_STOCK_BRIDGE_NO_DELETE__());
    await bridgePage.click('#galleryGrid [data-delete-job="asmr_bridge_2"]');
    await bridgePage.waitForSelector("#deleteJobDialog[open]");
    await bridgePage.click("#confirmDeleteJobBtn");
    await bridgePage.waitForTimeout(100);
    assert.equal(await bridgePage.locator("#galleryGrid .work-card").count(), 1);

    const bridgeLog = await bridgePage.evaluate(() => window.__BRIDGE_LOG__);
    assert.deepEqual(bridgeLog.rawFetchCalls, [], `Zero raw fetch('/api/...') leaks allowed in bridge mode, got: ${JSON.stringify(bridgeLog.rawFetchCalls)}`);
    assert.deepEqual(bridgeLog.rawEventSourceCalls, [], `Zero raw EventSource leaks allowed in bridge mode, got: ${JSON.stringify(bridgeLog.rawEventSourceCalls)}`);
    assert.ok(bridgeLog.sseSubscriptions.length >= 1);
    assert.ok(bridgeLog.downloads.length >= 2);
    assert.ok(bridgeLog.revokedBlobUrls.includes(firstBlobSrc));
    assert.ok(bridgeLog.bridgeCalls.some((c) => c.method === "POST" && c.endpoint === "api/assets/upload"));
    assert.ok(bridgeLog.bridgeCalls.some((c) => c.method === "GET" && c.endpoint === "api/assets/bridge_custom_1/audio" && c.params?.format === "json"));
    assert.ok(bridgeLog.bridgeCalls.some((c) => c.method === "POST" && c.endpoint === "api/assets/download-manifest"));
    assert.ok(bridgeLog.bridgeCalls.some((c) => c.method === "POST" && c.endpoint === "api/config" && Array.isArray(c.body?.clear_secrets) && c.body.clear_secrets.includes("ai_soundscape.t2a_api_key")));

    // 7.8 Remote Tailscale Dashboard origin (:6185) media hydration via POST api/jobs/{id}/media-token/{kind}!
    const remoteRequests = [];
    const loopbackMediaRequests = [];
    await bridgePage.route("http://100.109.80.4:6185/api/v1/files/tokens/**", (route) => {
      const reqUrl = route.request().url();
      remoteRequests.push(reqUrl);
      if (reqUrl.includes("remote_tok_audio_1")) {
        return route.fulfill({ status: 200, contentType: "audio/wav", body: createValidStereoWav(0.2, 48000) });
      }
      return route.fulfill({ status: 200, contentType: "video/mp4", body: Buffer.alloc(64) });
    });
    await bridgePage.route("http://127.0.0.1:8766/**", (route) => {
      loopbackMediaRequests.push(route.request().url());
      return route.abort();
    });
    await bridgePage.evaluate(async () => {
      window.__BRIDGE_ENABLE_MEDIA_TOKENS__ = true;
      window.__SIMULATE_HOST_CONTEXT__({ apiBaseUrl: "http://100.109.80.4:6185/api", origin: "http://100.109.80.4:6185" });
      const origGet = window.AstrBotPluginView.apiGet;
      window.AstrBotPluginView.apiGet = async (ep, p) => {
        if (ep === "api/jobs") {
          return {
            jobs: [
              {
                job_id: "asmr_remote_audio",
                status: "completed",
                title: "Tailscale 远程音频流测试",
                preset_id: "sleep_whisper",
                storyboard: { title: "Tailscale 远程音频流测试", preset_id: "sleep_whisper", segments: [{ index: 0, text_spoken: "晚安。" }], video: { resolution: "1080p", target_lufs: -18 } },
                outputs: { wav: "out.wav" },
                metrics: { duration_sec: 47.3 },
                signed_media_urls: { wav: "http://127.0.0.1:8766/api/jobs/asmr_remote_audio/media/wav?sig=x&exp=9999999999" },
              },
              {
                job_id: "asmr_remote_mp4",
                status: "completed",
                title: "Tailscale 远程视频流测试",
                preset_id: "sleep_whisper",
                storyboard: { title: "Tailscale 远程视频流测试", preset_id: "sleep_whisper", segments: [{ index: 0, text_spoken: "晚安。" }], video: { resolution: "1080p", target_lufs: -18 } },
                outputs: { mp4: "out.mp4" },
                metrics: { duration_sec: 47.3 },
                signed_media_urls: { mp4: "http://127.0.0.1:8766/api/jobs/asmr_remote_mp4/media/mp4?sig=x&exp=9999999999" },
              },
            ],
            total: 2,
          };
        }
        return origGet.call(window.AstrBotPluginView, ep, p);
      };
      await window.AsmrStudioApp.reloadJobs();
    });
    await bridgePage.click('.nav-item[data-view="gallery"]');
    // First job (valid WAV audio token) stays mounted cleanly with Tailscale origin URL!
    await bridgePage.waitForSelector('#theaterMediaWrap audio[src="http://100.109.80.4:6185/api/v1/files/tokens/remote_tok_audio_1"]', { timeout: 4000 });
    const remoteAudioSrc = await bridgePage.locator("#theaterMediaWrap audio").getAttribute("src");
    assert.equal(remoteAudioSrc, "http://100.109.80.4:6185/api/v1/files/tokens/remote_tok_audio_1");
    assert.equal(remoteAudioSrc.includes("127.0.0.1"), false, "Remote bridge audio must NEVER use 127.0.0.1 loopback URL");
    // Second job (video token) requests exact Tailscale /api/v1/files/tokens/remote_tok_video_1 via <video> and NEVER touches 127.0.0.1:8766!
    await bridgePage.click('#galleryGrid [data-select-job="asmr_remote_mp4"]');
    await bridgePage.waitForTimeout(250);
    const bridgeLogFinal = await bridgePage.evaluate(() => window.__BRIDGE_LOG__);
    assert.ok(
      bridgeLogFinal.bridgeCalls.some((c) => c.method === "POST" && c.endpoint === "api/jobs/asmr_remote_mp4/media-token/video"),
      "Remote MP4 must request POST api/jobs/{id}/media-token/video via bridge"
    );
    assert.ok(
      remoteRequests.includes("http://100.109.80.4:6185/api/v1/files/tokens/remote_tok_video_1"),
      `Expected <video> to fetch Tailscale token URL, got: ${JSON.stringify(remoteRequests)}`
    );
    assert.deepEqual(loopbackMediaRequests, [], `Remote bridge must NEVER touch 127.0.0.1:8766, got: ${JSON.stringify(loopbackMediaRequests)}`);
    await bridgeContext.close();
    console.log("[PASS] Suite 7: Sandboxed AstrBotPluginView Bridge (V1 + V2 assets + Remote Tailscale :6185 media-token video/audio + 0 loopback probes + 4-state clear_secrets + 0 raw fetch + 0 raw EventSource)");

    // =========================================================================
    // 8b. Standalone Gallery Zero-Flicker Check (rotating ?sig=&exp= preserves DOM & <img> identity)
    // =========================================================================
    await page.click('.nav-item[data-view="gallery"]');
    const galleryStable = await page.evaluate(async () => {
      const origFetch = window.fetch.bind(window);
      let tick = 0;
      window.fetch = async (input, init) => {
        const u = String(typeof input === "string" ? input : input?.url || "");
        if (u.includes("/api/jobs")) {
          tick += 1;
          const payload = {
            ok: true,
            data: {
              jobs: [
                {
                  job_id: "asmr_sig_flicker_1",
                  status: "completed",
                  title: "旋转签名零闪烁作品",
                  preset_id: "sleep_whisper",
                  updated_at: 1798000000,
                  storyboard: { title: "旋转签名零闪烁作品", preset_id: "sleep_whisper", target_duration_min: 10, segments: [{ index: 0, text_spoken: "晚安。" }] },
                  outputs: { thumbnail: "thumb.jpg", mp4: "out.mp4" },
                  metrics: { duration_sec: 120, cover_source: "cep_role_cover" },
                  signed_media_urls: {
                    thumbnail: `/api/jobs/asmr_sig_flicker_1/media/thumbnail?sig=sig_${tick}&exp=${1800000000 + tick}`,
                    mp4: `/api/jobs/asmr_sig_flicker_1/media/mp4?sig=mp4_${tick}&exp=${1800000000 + tick}`,
                  },
                },
              ],
              total: 1,
            },
          };
          return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        return origFetch(input, init);
      };
      try {
        await window.AsmrStudioApp.reloadJobs();
        const cardBefore = document.querySelector('#galleryGrid [data-job-card="asmr_sig_flicker_1"]');
        const imgBefore = cardBefore?.querySelector("img[data-cover-job]");
        const videoBefore = document.querySelector("#theaterMediaWrap video");
        await window.AsmrStudioApp.reloadJobs();
        const cardAfter = document.querySelector('#galleryGrid [data-job-card="asmr_sig_flicker_1"]');
        const imgAfter = cardAfter?.querySelector("img[data-cover-job]");
        const videoAfter = document.querySelector("#theaterMediaWrap video");
        return {
          hasNodes: Boolean(cardBefore && imgBefore && videoBefore),
          sameCard: cardBefore === cardAfter,
          sameImg: imgBefore === imgAfter,
          sameVideo: videoBefore === videoAfter,
          ticks: tick,
        };
      } finally {
        window.fetch = origFetch;
      }
    });
    assert.equal(galleryStable.hasNodes, true, "Expected gallery card, cover img & theater video to mount");
    assert.equal(galleryStable.sameCard, true, "Rotating ?sig=&exp= must preserve <article> DOM reference (zero flicker)");
    assert.equal(galleryStable.sameImg, true, "Rotating ?sig=&exp= must preserve cover <img> DOM reference (zero flicker)");
    assert.equal(galleryStable.sameVideo, true, "Rotating ?sig=&exp= must preserve theater <video> DOM reference (zero flicker)");
    console.log("[PASS] Suite 8: Standalone Gallery & Theater Zero-Flicker verified (rotating ?sig=&exp= keeps <article>, <img> & <video> DOM identity ===)");

    // =========================================================================
    // 9. Zero Console Errors & Zero Uncaught Page Errors
    // =========================================================================
    assert.deepEqual(consoleErrors, [], `Console errors encountered: ${JSON.stringify(consoleErrors)}`);
    assert.deepEqual(pageErrors, [], `Uncaught page errors encountered: ${JSON.stringify(pageErrors)}`);
    console.log("[PASS] Zero console errors & zero uncaught page errors across entire V2 flagship suite!");
  } finally {
    await browser.close();
    await new Promise((resolve) => server.close(resolve));
  }
}

run().catch((err) => {
  console.error("[FAIL]", err);
  process.exit(1);
});
