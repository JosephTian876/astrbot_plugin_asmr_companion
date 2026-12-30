"""Real-server + Real-Playwright-Chromium full-stack contract integration tests.

Verifies 100% verbatim contract alignment between:
- ``asmr_companion/astrbot_host/web_api.py`` (real ``AsmrWebServer``)
- ``pages/陪伴ASMR/*`` (real WebUI HTML/CSS/JS/logo)
- ``asmr_companion/core/config_catalog.py`` vs ``pages/陪伴ASMR/catalog-ssot.js``
- Root ``logo.png`` vs ``pages/陪伴ASMR/logo.png`` byte-for-byte identity
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest

from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
from asmr_companion.astrbot_host.config_manager import AsmrConfigManager
from asmr_companion.astrbot_host.job_runner import AsmrJobRunner
from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
from asmr_companion.astrbot_host.web_api import (
    ALT_API_PREFIX,
    PAGE_API_PREFIX,
    AsmrWebRouter,
    AsmrWebServer,
    register_dashboard_routes,
    unregister_dashboard_routes,
)
from asmr_companion.core.config_catalog import export_search_catalog_payload
from asmr_companion.core.job_store import AsmrJobStore
from asmr_companion.core.pipeline import write_pcm16_wav_sync

REPO_ROOT = Path(__file__).resolve().parents[1]
WEBUI_DIR = REPO_ROOT / "pages" / "陪伴ASMR"


class _FastWavTtsProvider:
    def __init__(self, pid: str, out_dir: Path) -> None:
        self.id = pid
        self.out_dir = out_dir
        self.provider_config = {"id": pid, "type": "mock_tts"}
        self.calls: list[str] = []

    async def get_audio(self, text: str) -> str:
        self.calls.append(text)
        sr = 48000
        t = np.arange(int(sr * 0.28), dtype=np.float32) / float(sr)
        wave_arr = 0.22 * np.sin(2.0 * np.pi * 240.0 * t).astype(np.float32)
        out_path = self.out_dir / f"{self.id}_{len(self.calls)}.wav"
        write_pcm16_wav_sync(out_path, wave_arr, sr)
        return str(out_path)


class _LiveStubContext:
    def __init__(self, tts_provider: Any) -> None:
        self._tts = tts_provider
        self.sent: list[tuple[str, Any]] = []
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []

    def get_provider_by_id(self, pid: str) -> Any | None:
        return self._tts if pid == self._tts.id else None

    def get_all_tts_providers(self) -> list[Any]:
        return [self._tts]

    async def get_using_tts_provider_async(self, umo: str | None = None) -> Any | None:
        _ = umo
        return self._tts

    def register_web_api(
        self, route: str, handler: Any, methods: list[str], desc: str
    ) -> None:
        self.registered_web_apis.append((route, handler, list(methods), desc))

    async def send_message(self, umo: str, chain: Any) -> bool:
        self.sent.append((umo, chain))
        return True


def test_logo_byte_identical_and_catalog_ssot_100_percent_parity() -> None:
    root_logo = REPO_ROOT / "logo.png"
    webui_logo = WEBUI_DIR / "logo.png"
    assert root_logo.is_file() and webui_logo.is_file()
    assert (
        hashlib.sha256(root_logo.read_bytes()).hexdigest()
        == hashlib.sha256(webui_logo.read_bytes()).hexdigest()
    )

    js_probe = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{}};"
        "vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'), ctx);"
        "const s=ctx.window.AsmrSSOT;"
        "process.stdout.write(JSON.stringify({"
        "settingCount:s.settingCount,"
        "entries:s.entries.map(e=>({id:e.id,kind:e.kind,anchor:e.anchor,"
        "section_id:e.section_id,title_zh:e.title_zh,value_type:e.value_type,"
        "default:e.default,slider:e.slider,options:e.options}))"
        "}));"
    )
    raw = subprocess.check_output(
        ["node", "-e", js_probe, str(WEBUI_DIR / "catalog-ssot.js")],
        timeout=15,
    ).decode("utf-8")
    js_data = json.loads(raw)
    py_data = export_search_catalog_payload()

    py_by_id = {e["id"]: e for e in py_data["entries"]}
    js_by_id = {e["id"]: e for e in js_data["entries"]}
    assert py_data["total"] == 112
    assert sum(1 for e in py_data["entries"] if e["kind"] == "setting") == 101
    assert js_data["settingCount"] == 101
    assert len(js_data["entries"]) == py_data["total"] == 112
    assert set(py_by_id) == set(js_by_id)
    for eid in py_by_id:
        for field in ("kind", "anchor", "section_id", "title_zh", "value_type", "default", "slider", "options"):
            assert py_by_id[eid].get(field) == js_by_id[eid].get(field), f"Mismatch on {eid}.{field}"


def test_real_asmr_web_server_with_real_playwright_chromium(tmp_path: Path) -> None:
    """Spin up real AsmrWebServer serving real pages/陪伴ASMR/ and drive it with real Chromium."""

    async def _run() -> None:
        workspace = tmp_path / "workspace"
        tts_dir = tmp_path / "tts_out"
        tts_dir.mkdir(parents=True, exist_ok=True)

        cfg_mgr = AsmrConfigManager(persist_path=tmp_path / "cfg.json")
        # Fast audio_only preset default for quick real-FFmpeg E2E turnaround
        await cfg_mgr.update_config(
            {
                "video_delivery": {
                    "output_format": "audio_only",
                    "auto_deliver_chat": False,
                },
                "subtitles_visual": {"burn_subtitles": False, "bokeh_density": 0},
            }
        )
        store = AsmrJobStore(workspace / "jobs.sqlite3")
        await store.initialize()

        tts_prov = _FastWavTtsProvider("StudioVoice", tts_dir)
        ctx = _LiveStubContext(tts_prov)
        tts_adapter = MultiTtsAdapter(ctx, cfg_mgr.get_config, temp_dir=workspace / "tts_tmp")
        cep_bridge = AsmrCepBridge(plugin=object(), config_manager=cfg_mgr, context=ctx)
        runner = AsmrJobRunner(
            workspace, store, tts_adapter, cfg_mgr, cep_bridge=cep_bridge, context=ctx
        )
        router = AsmrWebRouter(
            plugin_root=REPO_ROOT,
            workspace_dir=workspace,
            config_manager=cfg_mgr,
            job_store=store,
            job_runner=runner,
            tts_adapter=tts_adapter,
            cep_bridge=cep_bridge,
        )
        dash_routes = register_dashboard_routes(ctx, router)
        assert f"{PAGE_API_PREFIX}/webaudio-hrtf.js" in dash_routes
        assert f"{ALT_API_PREFIX}/webaudio-hrtf.js" in dash_routes
        dash_hrtf_handler = next(
            h for r, h, _m, _d in ctx.registered_web_apis if r == f"{PAGE_API_PREFIX}/webaudio-hrtf.js"
        )
        dash_hrtf_resp = await dash_hrtf_handler()
        dash_hrtf_bytes = getattr(dash_hrtf_resp, "body", dash_hrtf_resp)
        assert b"AsmrWebAudioHRTF" in dash_hrtf_bytes
        if hasattr(dash_hrtf_resp, "media_type"):
            assert "javascript" in str(dash_hrtf_resp.media_type)

        server = AsmrWebServer(router, host="127.0.0.1", port=0, sse_heartbeat_sec=1.0)
        port = await server.start()
        base_url = f"http://127.0.0.1:{port}"

        try:
            # 1. Direct live HTTP smoke checks against real server
            async with aiohttp.ClientSession() as client:
                for endpoint in (
                    "/",
                    "/logo.png",
                    "/webaudio-hrtf.js",
                    "/api/status",
                    "/api/config",
                    "/api/presets",
                    "/api/search-catalog",
                    "/api/assets",
                    "/api/recipes",
                    "/api/cep/status",
                    "/api/delivery-targets",
                ):
                    async with client.get(f"{base_url}{endpoint}") as resp:
                        assert resp.status == 200, f"{endpoint} returned {resp.status}"
                        if endpoint == "/webaudio-hrtf.js":
                            assert "javascript" in resp.headers.get("Content-Type", "")
                            assert "AsmrWebAudioHRTF" in await resp.text()
                async with client.post(
                    f"{base_url}/api/preview/soundscape",
                    json={"duration_sec": 1.2, "sample_rate": 48000, "soundscape": {"rain": 0.4}},
                ) as resp:
                    assert resp.status == 200
                    assert "audio/wav" in resp.headers.get("Content-Type", "")
                    assert (await resp.read())[:4] == b"RIFF"

            # 2. Drive real Chromium (Playwright) against the live Python AsmrWebServer
            pw_script = r"""
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

function createStereoWavBuffer(durationSec = 0.25, sampleRate = 48000) {
  const numChannels = 2;
  const bitsPerSample = 16;
  const numFrames = Math.max(16, Math.floor(durationSec * sampleRate));
  const dataBytes = numFrames * numChannels * (bitsPerSample / 8);
  const buf = Buffer.alloc(44 + dataBytes);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * numChannels * (bitsPerSample / 8), 28);
  buf.writeUInt16LE(numChannels * (bitsPerSample / 8), 32);
  buf.writeUInt16LE(bitsPerSample, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(dataBytes, 40);
  for (let i = 0; i < numFrames; i++) {
    const sample = Math.round(Math.sin((2 * Math.PI * 260 * i) / sampleRate) * 2200);
    buf.writeInt16LE(sample, 44 + i * 4);
    buf.writeInt16LE(sample, 44 + i * 4 + 2);
  }
  return buf;
}

(async () => {
  const baseUrl = process.argv[1];
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));
  page.on("response", (resp) => {
    if (resp.status() >= 400) failedRequests.push(`${resp.status()} ${resp.url()}`);
  });

  await page.goto(baseUrl + "/", { waitUntil: "networkidle" });

  // Verify logo and webaudio-hrtf.js loaded cleanly
  const bootInfo = await page.evaluate(() => {
    const img = document.querySelector("img[src*='logo.png']");
    return {
      logoOk: Boolean(img && img.complete && img.naturalWidth === 512),
      hrtfLoaded: Boolean(window.AsmrWebAudioHRTF && typeof window.AsmrWebAudioHRTF.createEngine === "function"),
      ssotSettings: window.AsmrSSOT ? window.AsmrSSOT.settingCount : 0,
    };
  });
  assert.equal(bootInfo.logoOk, true, "logo.png must load cleanly");
  assert.equal(bootInfo.hrtfLoaded, true, "webaudio-hrtf.js must load and expose AsmrWebAudioHRTF");
  assert.equal(bootInfo.ssotSettings, 101, "catalog-ssot.js must expose 101 V2 settings");

  // Verify status hydration from real /api/status
  await page.waitForFunction(() => {
    const el = document.querySelector("#runtimeEncoderLabel");
    return el && el.textContent && !el.textContent.includes("离线预览");
  }, { timeout: 8000 });

  // 1. Global fuzzy search against live /api/search-catalog (99/99 + V2 queries)
  await page.click("#topSearchBtn");
  await page.fill("#searchInput", "302");
  await page.waitForSelector('#searchResults [data-entry-id="ai_soundscape.t2a_provider"]', { timeout: 5000 });
  await page.fill("#searchInput", "se");
  await page.waitForSelector('#searchResults [data-entry-id="binaural.enable_binaural"]', { timeout: 5000 });
  await page.keyboard.press("Enter");
  await page.waitForSelector("#setting-binaural-enable_binaural.is-search-target", { timeout: 5000 });

  // 2. #assets Sound & Trigger Library against live AsmrWebServer:
  //    starter FLAC list + base64 WAV upload + /api/assets/{id}/audio?format=json 3D audition + <dialog> delete
  await page.click('.nav-item[data-view="assets"]');
  await page.waitForSelector("#panel-assets:not([hidden])", { timeout: 5000 });
  await page.waitForSelector('#myAssetsGrid [data-asset-card="cc0_rain_roof_cozy"]', { timeout: 8000 });
  const starterCount = await page.locator("#myAssetsGrid .asset-card").count();
  assert.ok(starterCount >= 5, `Expected >= 5 starter FLAC cards, got ${starterCount}`);

  await page.setInputFiles("#assetUploadInput", {
    name: "ku100_ear_cleaning_live_e2e.wav",
    mimeType: "audio/wav",
    buffer: createStereoWavBuffer(0.25, 48000),
  });
  await page.waitForSelector('#myAssetsGrid [data-asset-card^="custom_"]', { timeout: 8000 });
  const uploadedId = await page.locator('#myAssetsGrid [data-asset-card^="custom_"]').first().getAttribute("data-asset-card");
  const detectedSpatial = await page.locator(`[data-asset-spatial-select="${uploadedId}"]`).inputValue();
  assert.equal(detectedSpatial, "passthrough_binaural", "KU100 upload must auto-detect passthrough_binaural");

  // 1-click 3D audition fetches real GET /api/assets/{id}/audio?format=json & plays via WebAudio HRTF
  await page.click(`[data-asset-audition="${uploadedId}"]`);
  await page.waitForSelector("#assetAuditionBanner:not([hidden])", { timeout: 8000 });
  const assetAudDiag = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
  assert.equal(assetAudDiag.playing, true, "Asset 3D audition must be playing");
  assert.equal(assetAudDiag.sourceType, "asset", "Asset 3D audition sourceType must be 'asset'");
  await page.click("#assetAuditionStopBtn");
  await page.waitForSelector("#assetAuditionBanner[hidden]", { state: "attached", timeout: 5000 });

  // Safe <dialog> delete uploaded custom asset -> real DELETE /api/assets/{id}
  await page.click(`[data-asset-delete="${uploadedId}"]`);
  await page.waitForSelector("#deleteAssetDialog[open]", { timeout: 5000 });
  await page.click("#confirmDeleteAssetBtn");
  await page.waitForFunction((id) => !document.querySelector(`[data-asset-card="${id}"]`), uploadedId, { timeout: 8000 });

  // 3. #spatial live WebAudio PannerNode('HRTF') + Constant ASMR Acoustics (default ducking 0.0 dB) + 5s WAV preview
  await page.click('.nav-item[data-view="spatial"]');
  await page.waitForSelector("#panel-spatial:not([hidden])", { timeout: 5000 });
  assert.equal(await page.locator("#mixerMixMode").inputValue(), "constant_carve");
  assert.equal(await page.locator('[data-mixer-out="ducking_depth_db"]').textContent(), "0.0 dB");

  await page.click("#live3dAuditionBtn");
  await page.waitForFunction(() => {
    const d = window.AsmrStudioApp.getHrtfDiagnostics();
    return Boolean(d && d.initialized && d.playing && d.panningModel === "HRTF");
  }, { timeout: 5000 });
  await page.click("#live3dMirrorEarsBtn");
  const liveDiag = await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics());
  assert.equal(liveDiag.mirrorEars, true);
  assert.equal(liveDiag.hasSplitterMerger, true);
  await page.click("#live3dAuditionBtn");
  assert.equal((await page.evaluate(() => window.AsmrStudioApp.getHrtfDiagnostics())).playing, false);

  await page.click("#previewSoundscapeBtn");
  await page.waitForFunction(() => {
    const audio = document.querySelector("#soundscapePreviewAudio");
    return audio && audio.src && audio.src.startsWith("blob:");
  }, { timeout: 10000 });

  // 4. #settings 4-state secret save -> unrelated edit + reload preserves secret -> explicit clear
  await page.click('.nav-item[data-view="settings"]');
  await page.waitForSelector("#panel-settings:not([hidden])", { timeout: 5000 });
  assert.equal(await page.locator('[data-secret-badge="ai_soundscape.t2a_api_key"]').textContent(), "未配置");

  await page.fill('[data-secret-input="ai_soundscape.t2a_api_key"]', "sk-302-real-e2e-key-1234");
  await page.click("#saveConfigNowBtn");
  await page.waitForFunction(() => {
    const mask = document.querySelector('[data-secret-mask="ai_soundscape.t2a_api_key"]');
    const inp = document.querySelector('[data-secret-input="ai_soundscape.t2a_api_key"]');
    return mask && mask.textContent === "****1234" && inp && inp.value === "";
  }, { timeout: 8000 });

  // Update unrelated setting & reload -> both setting & saved secret MUST survive
  await page.fill("#ctrl-binaural-deesser_strength", "0.75");
  await page.click("#saveConfigNowBtn");
  await page.waitForFunction(() => {
    const pill = document.querySelector("#configSavePill");
    return pill && pill.textContent.includes("已保存");
  }, { timeout: 5000 });

  await page.reload({ waitUntil: "networkidle" });
  await page.click('.nav-item[data-view="settings"]');
  await page.waitForSelector("#panel-settings:not([hidden])", { timeout: 5000 });
  const reloadedVal = await page.inputValue("#ctrl-binaural-deesser_strength");
  assert.equal(Number(reloadedVal), 0.75, "Persisted setting must survive page reload");
  assert.equal(
    await page.locator('[data-secret-mask="ai_soundscape.t2a_api_key"]').textContent(),
    "****1234",
    "Saved secret must be preserved across unrelated edits & page reload"
  );
  assert.equal(
    await page.locator('[data-secret-input="ai_soundscape.t2a_api_key"]').inputValue(),
    "",
    "Reloaded page must NEVER echo plaintext secret"
  );

  // Explicit 4-state clear -> sends clear_secrets and clears backend secret
  await page.click('[data-secret-clear="ai_soundscape.t2a_api_key"]');
  await page.click("#saveConfigNowBtn");
  await page.waitForFunction(() => {
    const badge = document.querySelector('[data-secret-badge="ai_soundscape.t2a_api_key"]');
    return badge && badge.textContent === "未配置";
  }, { timeout: 8000 });

  // 5. #studio -> B3 real-backend saved recipe round-trip (save -> reload -> click recipe pill -> verify payload unwrap -> delete)
  await page.click('.nav-item[data-view="studio"]');
  await page.click("#preset-rainy_fireplace");
  await page.selectOption('#storyboardList .segment-card:nth-child(1) select[data-seg-field="voice_style"]', "whisper");
  await page.click("#directorComposer summary");
  await page.click("#addAudioLayerBtn");
  await page.click("#addFoleyCueBtn");

  await page.click("#saveRecipeBtn");
  await page.waitForSelector("#saveRecipeDialog[open]", { timeout: 5000 });
  await page.fill("#recipeNameInput", "真实后端配方回环");
  await page.click("#confirmSaveRecipeBtn");
  await page.waitForFunction(() => {
    const box = document.querySelector("#recipesList");
    return box && box.textContent.includes("真实后端配方回环");
  }, { timeout: 5000 });

  await page.reload({ waitUntil: "networkidle" });
  await page.click('.nav-item[data-view="studio"]');
  await page.waitForFunction(() => {
    const box = document.querySelector("#recipesList");
    return box && box.textContent.includes("真实后端配方回环");
  }, { timeout: 8000 });
  assert.equal(await page.locator("#audioLayersList .composer-row-card").count(), 0, "Fresh reload starts with 0 custom layers");

  await page.click('#recipesList [data-load-recipe]');
  await page.click("#directorComposer summary");
  assert.equal(await page.locator("#audioLayersList .composer-row-card").count(), 1, "Loaded recipe must unwrap recipe.payload.audio_layers");
  assert.equal(await page.locator("#foleyCuesList .composer-row-card").count(), 1, "Loaded recipe must unwrap recipe.payload.foley_cues");
  assert.equal(
    await page.locator('#storyboardList .segment-card:nth-child(1) select[data-seg-field="voice_style"]').inputValue(),
    "whisper",
    "Loaded recipe must restore saved segment voice_style"
  );

  await page.click('#recipesList [data-delete-recipe]');
  await page.waitForFunction(() => {
    const box = document.querySelector("#recipesList");
    return box && !box.textContent.includes("真实后端配方回环");
  }, { timeout: 5000 });

  // 6. #studio -> create real render job -> live SSE -> completed #gallery card -> script drawer -> rerecord -> delete
  await page.fill("#studioTitleInput", "真实全栈联调测试");
  await page.click("#startRenderBtn");

  await page.waitForFunction(() => {
    const cards = Array.from(document.querySelectorAll("[data-job-card]"));
    return cards.some((c) => c.textContent.includes("真实全栈联调测试") && c.textContent.includes("已完成"));
  }, { timeout: 25000 });

  await page.click("#openScriptBtn");
  await page.waitForFunction(() => {
    const box = document.querySelector("#scriptPreviewBox");
    return box && box.textContent.includes("真实全栈联调测试");
  }, { timeout: 5000 });
  await page.click("#closeScriptBtn");

  await page.click("#openRerecordBtn");
  await page.fill("#rrTextSpoken", "今夜もゆっくり休んでね。");
  await page.click('#rerecordForm button[type="submit"]');
  await page.waitForFunction(() => {
    const dlg = document.querySelector("#rerecordDrawer");
    return Boolean(dlg && !dlg.open);
  }, { timeout: 10000 });
  await page.waitForFunction(async () => {
    const res = await fetch("/api/jobs");
    if (!res.ok) return false;
    const data = await res.json();
    const job = (data.jobs || []).find((j) => String(j.title || "").includes("真实全栈联调测试"));
    const updated = job && Array.isArray(job.storyboard?.segments)
      && job.storyboard.segments.some((s) => String(s.text_spoken || "").includes("今夜もゆっくり休んでね。"));
    const cards = Array.from(document.querySelectorAll("[data-job-card]"));
    const cardReady = cards.some((c) => c.textContent.includes("真实全栈联调测试") && c.textContent.includes("已完成"));
    return Boolean(updated && job.status === "completed" && cardReady);
  }, { timeout: 25000 });

  await page.click("#deleteJobBtn");
  await page.waitForSelector("#deleteJobDialog[open]", { timeout: 5000 });
  await page.click("#confirmDeleteJobBtn");
  await page.waitForFunction(() => {
    const cards = Array.from(document.querySelectorAll("[data-job-card]"));
    return !cards.some((c) => c.textContent.includes("真实全栈联调测试"));
  }, { timeout: 8000 });

  // 6. #linkage CEP view -> honest standalone status
  await page.click('.nav-item[data-view="linkage"]');
  const cepText = await page.textContent("#cepHeroCard");
  assert.ok(cepText.includes("独立满血运行模式"), "CEP standalone mode must render honestly");

  assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join("; ")}`);
  assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join("; ")}`);
  assert.deepEqual(failedRequests, [], `Failed HTTP requests: ${failedRequests.join("; ")}`);

  await browser.close();
  console.log("REAL_FULLSTACK_E2E_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
            proc = await asyncio.create_subprocess_exec(
                "node",
                "-e",
                pw_script,
                base_url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=90.0)
            out_str = stdout.decode("utf-8", errors="replace")
            err_str = stderr.decode("utf-8", errors="replace")
            assert proc.returncode == 0, f"Playwright E2E failed:\nSTDOUT:\n{out_str}\nSTDERR:\n{err_str}"
            assert "REAL_FULLSTACK_E2E_OK" in out_str

            # Confirm persisted config, cleared secret, deleted custom asset & deleted job on disk
            assert cfg_mgr.get_value("binaural.deesser_strength") == pytest.approx(0.75)
            assert cfg_mgr.get_value("ai_soundscape.t2a_api_key") == ""
            assert await store.list_jobs() == []
            custom_left = [
                m.asset
                for m in await router.sound_library.search_assets("", limit=500)
                if m.asset.source == "custom"
            ]
            assert custom_left == []
        finally:
            unregister_dashboard_routes(ctx, router)
            assert ctx.registered_web_apis == []
            await runner.shutdown()
            await server.stop()

    asyncio.run(_run())
