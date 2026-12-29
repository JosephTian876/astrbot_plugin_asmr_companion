/* 陪伴ASMR · 旗舰双端 WebUI 应用控制器
 * 纯原生零构建架构，同时兼容独立 HTTP 访问与 AstrBot :6185 PluginViewFrame 嵌入。
 */
"use strict";
(() => {
  const SSOT = window.AsmrSSOT;
  const SearchLib = window.AsmrSearchEngine;
  if (!SSOT || !SearchLib) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = SearchLib.escapeHTML;

  // ==========================================================================
  // 1. 主题注册表（六套 WCAG AA 画廊色板 + 陪伴小屋别名同步）
  // ==========================================================================
  const THEMES = [
    { id: "daylight", label: "日光画廊", note: "象牙暖白 · 陶土琥珀", mode: "light", canvas: "#f7f4ef" },
    { id: "warm_paper", label: "暖纸手账", note: "米纸细纹 · 胡桃温润", mode: "light", canvas: "#f4f1ea" },
    { id: "sage_mist", label: "苔雾庭院", note: "晨光草木 · 清透护眼", mode: "light", canvas: "#eef3ec" },
    { id: "moonlight", label: "月夜柔蓝", note: "低照靛蓝 · 月白星尘", mode: "dark", canvas: "#141722" },
    { id: "walnut_night", label: "胡桃暖夜", note: "暖木暗室 · 黄铜微光", mode: "dark", canvas: "#1b1814" },
    { id: "starlight_ink", label: "星墨静夜", note: "深邃星墨 · 柔焦薰衣草", mode: "dark", canvas: "#0e111b" },
  ];

  const THEME_ALIASES = {
    courtyard: "sage_mist",
    dawn: "warm_paper",
    dusk: "daylight",
    night: "moonlight",
    walnut: "walnut_night",
    light: "daylight",
    dark: "starlight_ink",
    contrast: "daylight",
  };

  function normalizeTheme(raw) {
    const mapped = THEME_ALIASES[raw] || raw;
    return THEMES.some((t) => t.id === mapped) ? mapped : "warm_paper";
  }

  function applyTheme(rawTheme, { persist = true, fromUser = false } = {}) {
    const id = normalizeTheme(rawTheme);
    const meta = THEMES.find((t) => t.id === id) || THEMES[1];
    const root = document.documentElement;
    if (root.dataset.theme !== id) {
      root.classList.add("is-theme-switching");
      root.dataset.theme = id;
      requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove("is-theme-switching")));
    } else {
      root.dataset.theme = id;
    }
    root.style.colorScheme = meta.mode;
    const tc = $('meta[name="theme-color"]');
    if (tc) tc.setAttribute("content", meta.canvas);
    const labelEl = $("#activeThemeLabel");
    if (labelEl) labelEl.textContent = meta.label;
    $$(".theme-card").forEach((btn) => {
      btn.setAttribute("aria-checked", String(btn.dataset.themeOption === id));
    });
    if (typeof state !== "undefined" && state) {
      state.currentTheme = id;
      if (fromUser) state.userPickedTheme = true;
    }
    if (persist) {
      try { localStorage.setItem("asmr-companion-theme", id); } catch (_) {}
    }
  }

  function renderThemePicker() {
    const grid = $("#themeGrid");
    if (!grid) return;
    const active = normalizeTheme(document.documentElement.dataset.theme);
    grid.innerHTML = THEMES.map((t) => `
      <button type="button" class="theme-card" data-theme="${esc(t.id)}" data-theme-option="${esc(t.id)}" role="menuitemradio" aria-checked="${t.id === active}">
        <span class="theme-card-top">
          <span class="theme-card-name">${esc(t.label)}</span>
          <span class="theme-card-bars" aria-hidden="true">
            <i class="swatch-surf"></i>
            <i class="swatch-acc"></i>
          </span>
        </span>
        <span class="theme-card-note">${esc(t.note)}</span>
      </button>
    `).join("");

    grid.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-theme-option]");
      if (!btn) return;
      applyTheme(btn.dataset.themeOption, { persist: true, fromUser: true });
      toggleThemePopover(false);
      showToast(`已切换至「${THEMES.find((x) => x.id === btn.dataset.themeOption)?.label || ""}」主题`);
    });
  }

  function toggleThemePopover(force) {
    const pop = $("#themePopover");
    const btn = $("#themeMenuBtn");
    if (!pop || !btn) return;
    const next = typeof force === "boolean" ? force : pop.hidden;
    pop.hidden = !next;
    btn.setAttribute("aria-expanded", String(next));
  }

  // 监听宿主「陪伴小屋」或 AstrBot 的主题同步消息
  window.addEventListener("message", (event) => {
    const msg = event?.data;
    if (!msg || typeof msg !== "object") return;
    const candidate =
      (msg.channel === "companion-workspace" && msg.kind === "theme" && msg.theme) ||
      (msg.channel === "companion-workspace" && msg.kind === "appearance" && msg.appearance?.theme) ||
      (msg.type === "astrbot-theme" && msg.theme);
    if (candidate) applyTheme(candidate, { persist: false });
  });

  // ==========================================================================
  // 2. API 客户端（同时支持独立 HTTP 与 AstrBot PluginViewFrame）
  // ==========================================================================
  function detectApiBase() {
    if (typeof window.__ASMR_API_BASE__ === "string") return window.__ASMR_API_BASE__.replace(/\/+$/, "");
    try {
      const url = new URL(window.location.href);
      const q = url.searchParams.get("api_base");
      if (q) return q.replace(/\/+$/, "");
    } catch (_) {}
    const meta = $('meta[name="asmr-api-base"]');
    if (meta?.content) return meta.content.replace(/\/+$/, "");
    return "";
  }

  const API_BASE = detectApiBase();

  function apiUrl(path) {
    return `${API_BASE}${path}`;
  }

  function getPluginBridge() {
    if (API_BASE) return null;
    const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
    if (bridge && typeof bridge.apiGet === "function" && typeof bridge.apiPost === "function") {
      return bridge;
    }
    return null;
  }

  function splitBridgeEndpoint(rawPath) {
    const clean = String(rawPath || "").replace(/^\/+/, "");
    const qIdx = clean.indexOf("?");
    if (qIdx < 0) return { endpoint: clean, params: undefined };
    const endpoint = clean.slice(0, qIdx);
    const params = {};
    const sp = new URLSearchParams(clean.slice(qIdx + 1));
    for (const [k, v] of sp.entries()) params[k] = v;
    return { endpoint, params };
  }

  function unwrapEnvelope(res) {
    if (res && typeof res === "object" && "ok" in res) {
      if (res.ok === false) {
        const err = new Error(res.error?.message || "请求失败");
        err.code = res.error?.code || "API_ERROR";
        err.details = res.error?.details || {};
        throw err;
      }
      if ("data" in res) return res.data;
    }
    return res;
  }

  function base64ToBlob(base64, contentType = "application/octet-stream") {
    const binary = atob(String(base64 || ""));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      bytes[i] = binary.charCodeAt(i);
    }
    return new Blob([bytes], { type: contentType });
  }

  function resolveDashboardOrigin() {
    const candidates = [
      state.bridgeContext?.apiBaseUrl,
      state.bridgeContext?.origin,
      document.referrer,
      window.location.href,
      window.location.origin !== "null" ? window.location.origin : "",
    ];
    for (const raw of candidates) {
      if (typeof raw !== "string" || !raw) continue;
      try {
        const parsed = new URL(raw);
        if (parsed.protocol === "http:" || parsed.protocol === "https:") {
          return parsed.origin;
        }
      } catch (_) {}
    }
    return "";
  }

  function isLoopbackUrl(rawUrl) {
    if (typeof rawUrl !== "string" || !rawUrl.trim()) return false;
    try {
      const parsed = new URL(rawUrl, "http://placeholder.local");
      const h = (parsed.hostname || "").toLowerCase();
      return h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]";
    } catch (_) {
      return false;
    }
  }

  function resolveBridgeTokenUrl(rawPath) {
    const clean = String(rawPath || "").trim();
    if (!clean) return "";
    if (/^https?:\/\//i.test(clean)) return clean;
    if (clean.startsWith("/")) {
      const origin = resolveDashboardOrigin();
      return origin ? `${origin}${clean}` : clean;
    }
    return clean;
  }

  async function apiRequest(method, path, body = undefined) {
    const bridge = getPluginBridge();
    if (bridge) {
      // 桥接模式下严格走 AstrBotPluginView，绝不吞掉真实错误或偷偷回落裸 fetch("/api/...")
      const { endpoint, params } = splitBridgeEndpoint(path);
      const upper = String(method || "GET").toUpperCase();
      let res;
      if (upper === "GET") {
        res = await bridge.apiGet(endpoint, params);
      } else if (upper === "POST") {
        res = await bridge.apiPost(endpoint, body ?? {});
      } else if (upper === "PUT") {
        res = typeof bridge.apiPut === "function"
          ? await bridge.apiPut(endpoint, body ?? {})
          : await bridge.apiPost(endpoint, body ?? {});
      } else if (upper === "PATCH") {
        res = typeof bridge.apiPatch === "function"
          ? await bridge.apiPatch(endpoint, body ?? {})
          : await bridge.apiPost(endpoint, body ?? {});
      } else if (upper === "DELETE") {
        if (typeof bridge.apiDelete === "function") {
          res = await bridge.apiDelete(endpoint, params);
        } else {
          // 兼容原生 AstrBot PluginViewFrame（仅提供 apiGet/apiPost）
          const deleteBody = body !== undefined ? body : { ...(params || {}), remove_files: true };
          res = await bridge.apiPost(`${endpoint}/delete`, deleteBody);
        }
      } else {
        throw new Error(`桥接模式不支持的请求方法: ${upper}`);
      }
      return unwrapEnvelope(res);
    }

    const opts = {
      method,
      headers: { Accept: "application/json" },
    };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(apiUrl(path), opts);
    const text = await resp.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch (_) {}
    if (!resp.ok || (json && json.ok === false)) {
      const msg = json?.error?.message || `服务返回错误 (${resp.status})`;
      const err = new Error(msg);
      err.status = resp.status;
      err.code = json?.error?.code || "HTTP_ERROR";
      err.details = json?.error?.details || {};
      throw err;
    }
    return json && typeof json === "object" && "data" in json ? json.data : json;
  }

  // ==========================================================================
  // 3. 全局应用状态
  // ==========================================================================
  function cloneDeep(obj) {
    return JSON.parse(JSON.stringify(obj));
  }

  const SECRET_KEYS = Array.isArray(SSOT.secretKeys)
    ? SSOT.secretKeys
    : ["ai_soundscape.t2a_api_key", "ai_soundscape.freesound_api_key"];

  function createInitialSecretMap() {
    const m = {};
    for (const k of SECRET_KEYS) {
      m[k] = { configured: false, last4: "", masked: "" };
    }
    return m;
  }

  function createInitialSecretDrafts() {
    const m = {};
    for (const k of SECRET_KEYS) {
      m[k] = { draftValue: "", pendingClear: false, revealDraft: false };
    }
    return m;
  }

  const hrtfEngine = window.AsmrWebAudioHRTF ? window.AsmrWebAudioHRTF.createEngine() : null;

  const state = {
    view: "gallery",
    config: cloneDeep(SSOT.defaultConfig),
    secrets: createInitialSecretMap(),
    secretDrafts: createInitialSecretDrafts(),
    presets: cloneDeep(SSOT.presets),
    recipes: [],
    assets: cloneDeep(SSOT.offlineAssets || []),
    assetTab: "mine",
    assetCategory: "all",
    assetSearch: "",
    freesoundResults: [],
    pendingDeleteAssetId: null,
    jobs: [],
    jobFilter: "all",
    selectedJobId: null,
    activeJobId: null,
    ttsProviders: [],
    runtimeStatus: null,
    cepStatus: {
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
    cepImageRoutes: [
      {
        route: "auto",
        label: "自动跟随陪伴默认顺序 (auto)",
        backend: "auto",
        available: true,
        kind: "auto",
      },
    ],
    cepImageRoutesSupported: false,
    uploadCoverPreviewUrl: null,
    deliveryTargets: [],
    defaultDeliveryTargetUmo: "",
    studio: {
      presetId: "sleep_whisper",
      segments: cloneDeep(SSOT.presets[0].sample_segments),
      audio_layers: [],
      foley_cues: [],
    },
    panner: {
      azimuthDeg: 0,
      elevationDeg: 0,
      distanceM: 0.28,
      sweeping: false,
      sweepRaf: null,
      mirrorEars: false,
      spatialMode: "hrtf_mono",
      sourceLabel: "内置耳语校准声源（无需网络）",
      sourceAssetId: "",
    },
    mixer: cloneDeep(SSOT.presets[0].soundscape),
    mixerTouched: false,
    mixerBinauralTouched: false,
    dirtyUpdates: {},
    validationErrors: {},
    saveTimer: null,
    sseSource: null,
    sseSubscriptionId: null,
    pollTimer: null,
    previewUrl: null,
    spotlightTimer: null,
    toastTimer: null,
    bridgeContext: null,
    currentTheme: "warm_paper",
    userPickedTheme: false,
    pendingDeleteJobId: null,
    mediaDataCache: new Map(),
    mediaTokenCache: new Map(),
    theaterBlobUrl: null,
    theaterRenderSeq: 0,
    logoDataUri: null,
    activeDownloadMeta: null,
    activeScriptMeta: null,
  };

  const searchEngine = SearchLib.createEngine(SSOT.entries);

  // ==========================================================================
  // 4. Toast 提示 & 视图切换
  // ==========================================================================
  function showToast(message) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = String(message || "");
    el.classList.add("is-show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.remove("is-show"), 2600);
  }

  const VIEW_META = {
    gallery: { title: "工坊画廊（作品与播放）", panelId: "panel-gallery", hash: "#gallery" },
    studio: { title: "快捷创作与导演台", panelId: "panel-studio", hash: "#studio" },
    spatial: { title: "3D 双耳与声景混音", panelId: "panel-spatial", hash: "#spatial" },
    assets: { title: "声源与触发音库", panelId: "panel-assets", hash: "#assets" },
    settings: { title: "全部配置", panelId: "panel-settings", hash: "#settings" },
    linkage: { title: "陪伴联动（CEP v2.5）", panelId: "panel-linkage", hash: "#linkage" },
  };

  const HASH_TO_VIEW = {
    gallery: "gallery",
    studio: "studio",
    presets: "studio",
    storyboard: "studio",
    spatial: "spatial",
    soundscape: "spatial",
    assets: "assets",
    settings: "settings",
    linkage: "linkage",
    cep: "linkage",
  };

  function switchView(nextView, { updateHash = true } = {}) {
    const view = VIEW_META[nextView] ? nextView : "gallery";
    state.view = view;
    const meta = VIEW_META[view];
    const titleEl = $("#currentViewTitle");
    if (titleEl) titleEl.textContent = meta.title;

    $$(".nav-item[data-view]").forEach((btn) => {
      btn.setAttribute("aria-selected", String(btn.dataset.view === view));
    });
    $$(".view-panel[data-view-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.viewPanel !== view;
    });
    if (updateHash && window.location.hash !== meta.hash) {
      try { history.replaceState(null, "", meta.hash); } catch (_) {}
    }
  }

  // ==========================================================================
  // 5. 全局模糊配置搜索 Spotlight（含中文 IME 安全护栏 + 聚光灯跳转）
  // ==========================================================================
  const searchState = {
    scope: "all",
    query: "",
    results: [],
    selectedIndex: 0,
    isComposing: false,
  };

  function openSearchDialog(initialQuery = null) {
    const dialog = $("#searchDialog");
    const input = $("#searchInput");
    if (!dialog || !input) return;
    if (typeof initialQuery === "string") {
      input.value = initialQuery;
      searchState.query = initialQuery;
    }
    if (!dialog.open) {
      dialog.showModal();
    }
    renderSearchResults();
    requestAnimationFrame(() => {
      input.focus();
      input.select();
    });
  }

  function closeSearchDialog() {
    const dialog = $("#searchDialog");
    if (dialog?.open) dialog.close();
  }

  function updateSearchScopeCounts(query) {
    const scopes = ["all", "setting", "preset", "panel"];
    for (const sc of scopes) {
      const count = query.trim()
        ? searchEngine.search(query, { kind: sc, limit: 120 }).length
        : searchEngine.counts()[sc];
      const badge = $(`[data-scope-count="${sc}"]`);
      if (badge) badge.textContent = String(count);
    }
  }

  function renderSearchResults() {
    const listEl = $("#searchResults");
    const countEl = $("#searchCountLabel");
    if (!listEl) return;

    const q = searchState.query;
    updateSearchScopeCounts(q);
    const results = searchEngine.search(q, { kind: searchState.scope, limit: 140 });
    searchState.results = results;
    if (searchState.selectedIndex >= results.length) searchState.selectedIndex = 0;

    if (countEl) {
      countEl.textContent = q.trim()
        ? `命中 ${results.length} 项`
        : `共 ${results.length} 项`;
    }

    if (!results.length) {
      listEl.innerHTML = `
        <div class="search-empty">
          <strong>未找到与「${esc(q)}」匹配的配置、预设或面板</strong>
          <p style="margin-top:6px;font-size:13px;">可尝试拼音首字母（如 se、zm、xt、fm）或英文关键词（如 deesser、lufs、heartbeat）。</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = results.map((item, idx) => {
      const e = item.entry;
      const selected = idx === searchState.selectedIndex;
      const kindPill = e.kind === "preset" ? "精选预设" : e.kind === "panel" ? "工坊导航" : e.section_title_zh;
      const titleHtml = SearchLib.highlightText(e.title_zh, q);
      const keyHtml = SearchLib.highlightText(e.kind === "setting" ? e.id : e.english_key, q);
      const descHtml = SearchLib.highlightText(e.description_zh, q);
      return `
        <button type="button" class="search-result-item" role="option" data-result-index="${idx}" data-entry-id="${esc(e.id)}" aria-selected="${selected}">
          <div class="search-result-main">
            <div class="search-result-title-row">
              <span class="search-result-title">${titleHtml}</span>
              <span class="search-result-key">${keyHtml}</span>
            </div>
            <div class="search-result-desc">${descHtml}</div>
          </div>
          <div class="search-result-side">
            <span class="pill pill-accent">${esc(kindPill)}</span>
            ${q.trim() ? `<span class="pill pill-neutral">${esc(item.reasonLabel)}</span>` : ""}
          </div>
        </button>
      `;
    }).join("");
  }

  function highlightSearchTarget(targetEl) {
    if (!targetEl) return;
    $$(".is-search-target").forEach((el) => el.classList.remove("is-search-target"));
    clearTimeout(state.spotlightTimer);
    // 强制重排以确保连续多次跳转同项时动画重新触发
    void targetEl.offsetWidth;
    targetEl.classList.add("is-search-target");
    state.spotlightTimer = setTimeout(() => targetEl.classList.remove("is-search-target"), 2600);
  }

  function jumpToCatalogEntry(entry) {
    if (!entry) return;
    closeSearchDialog();

    let targetView = "settings";
    if (entry.kind === "preset") targetView = "studio";
    else if (entry.kind === "panel") targetView = HASH_TO_VIEW[entry.english_key] || entry.view || "gallery";
    else targetView = "settings";

    switchView(targetView);

    // 若跳转到配置项，先清空配置页内联筛选避免目标被隐藏
    if (entry.kind === "setting") {
      const filterInput = $("#settingsInlineFilter");
      if (filterInput && filterInput.value) {
        filterInput.value = "";
        applySettingsInlineFilter("");
      }
    }

    // 选中对应预设以提供即时联动反馈
    if (entry.kind === "preset") {
      selectPreset(entry.english_key, { loadSegments: false, toast: false });
    }

    requestAnimationFrame(() => {
      let target =
        document.getElementById(entry.anchor) ||
        $(`[data-setting-key="${CSS.escape(entry.id)}"]`) ||
        $(`[data-preset-id="${CSS.escape(entry.english_key)}"]`) ||
        $(`[data-panel-id="${CSS.escape(entry.english_key)}"]`);

      if (!target && entry.section_id) {
        target = $(`[data-section-id="${CSS.escape(entry.section_id)}"]`);
      }
      if (!target) return;

      // 展开可能折叠的祖先 details
      for (let p = target.parentElement; p; p = p.parentElement) {
        if (p.tagName === "DETAILS") p.open = true;
      }

      target.scrollIntoView({ behavior: "smooth", block: "center" });
      highlightSearchTarget(target);

      const focusable = target.matches("button,input,select,textarea,a[href]")
        ? target
        : target.querySelector("input:not([type='hidden']),select,textarea,button,[tabindex]");
      if (focusable && typeof focusable.focus === "function") {
        focusable.focus({ preventScroll: true });
      } else {
        target.setAttribute("tabindex", "-1");
        target.focus({ preventScroll: true });
      }
    });
  }

  function bindSearchEvents() {
    const dialog = $("#searchDialog");
    const input = $("#searchInput");
    const resultsBox = $("#searchResults");

    $("#topSearchBtn")?.addEventListener("click", () => openSearchDialog());
    $("#railSearchBtn")?.addEventListener("click", () => openSearchDialog());
    $("#searchCloseBtn")?.addEventListener("click", closeSearchDialog);

    dialog?.addEventListener("click", (e) => {
      if (e.target === dialog) closeSearchDialog();
    });

    // 中文 IME 组合输入保护：compositionstart -> compositionend 期间严禁触发 Enter 跳转
    input?.addEventListener("compositionstart", () => {
      searchState.isComposing = true;
    });
    input?.addEventListener("compositionend", () => {
      searchState.isComposing = false;
      searchState.query = input.value;
      searchState.selectedIndex = 0;
      renderSearchResults();
    });

    input?.addEventListener("input", () => {
      searchState.query = input.value;
      searchState.selectedIndex = 0;
      renderSearchResults();
    });

    input?.addEventListener("keydown", (e) => {
      if (e.isComposing || searchState.isComposing || e.keyCode === 229) return;
      const total = searchState.results.length;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (total > 0) {
          searchState.selectedIndex = (searchState.selectedIndex + 1) % total;
          updateSelectedSearchOption();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (total > 0) {
          searchState.selectedIndex = (searchState.selectedIndex - 1 + total) % total;
          updateSelectedSearchOption();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const hit = searchState.results[searchState.selectedIndex];
        if (hit) jumpToCatalogEntry(hit.entry);
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeSearchDialog();
      }
    });

    $$(".scope-chip[data-search-scope]").forEach((btn) => {
      btn.addEventListener("click", () => {
        searchState.scope = btn.dataset.searchScope || "all";
        searchState.selectedIndex = 0;
        $$(".scope-chip[data-search-scope]").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", String(active));
        });
        renderSearchResults();
        input?.focus();
      });
    });

    resultsBox?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-result-index]");
      if (!btn) return;
      const idx = Number(btn.dataset.resultIndex);
      const hit = searchState.results[idx];
      if (hit) jumpToCatalogEntry(hit.entry);
    });

    // 全局快捷键：Ctrl+K / Cmd+K 开关，非输入框内按 "/" 打开
    document.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      const key = String(e.key || "").toLowerCase();
      if ((e.ctrlKey || e.metaKey) && key === "k") {
        e.preventDefault();
        if (dialog?.open) closeSearchDialog();
        else openSearchDialog();
        return;
      }
      if (
        e.key === "/" &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !dialog?.open &&
        !isEditable(e.target)
      ) {
        e.preventDefault();
        openSearchDialog();
      }
    });
  }

  function isEditable(el) {
    if (!el || typeof el !== "object") return false;
    const tag = String(el.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(el.isContentEditable);
  }

  function updateSelectedSearchOption() {
    $$("#searchResults .search-result-item").forEach((el, idx) => {
      const active = idx === searchState.selectedIndex;
      el.setAttribute("aria-selected", String(active));
      if (active) el.scrollIntoView({ block: "nearest" });
    });
  }

  // ==========================================================================
  // 6. 视图 1：工坊画廊（作品列表 + 影院播放 + 实时 SSE/轮询 + 重录抽屉 + 剧本抽屉）
  // ==========================================================================
  const STAGE_LABELS = {
    queued: "排队等待中",
    scripting: "编写双语分镜",
    synthesizing: "配音合成中",
    mixing: "3D 双耳与声景混音",
    subtitling: "零漂移字幕排版",
    rendering: "视频母带渲染",
    completed: "已完成",
    failed: "渲染失败",
    cancelled: "已取消",
  };

  function isActiveStatus(status) {
    return ["queued", "scripting", "synthesizing", "mixing", "subtitling", "rendering"].includes(status);
  }

  function presetNameZh(presetId) {
    const found = state.presets.find((p) => p.preset_id === presetId);
    return found ? found.name_zh : (presetId || "自定义");
  }

  function formatDurationSec(sec) {
    const n = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(n / 60);
    const s = n % 60;
    return m > 0 ? `${m} 分 ${String(s).padStart(2, "0")} 秒` : `${s} 秒`;
  }

  function jobMediaUrl(job, kind, download = false) {
    const appendDownload = (url) => {
      if (!download || !url) return url;
      return url.includes("download=1") ? url : `${url}${url.includes("?") ? "&" : "?"}download=1`;
    };
    const inBridge = Boolean(getPluginBridge());
    const signedRaw = job.signed_media_urls && job.signed_media_urls[kind];
    if (signedRaw && !(inBridge && isLoopbackUrl(String(signedRaw)))) {
      let resolved = String(signedRaw);
      if (resolved.startsWith("/")) {
        const origin = resolveDashboardOrigin();
        if (origin) resolved = `${origin}${resolved}`;
      }
      return appendDownload(resolved);
    }
    const cacheKey = `${job.job_id}:${kind}`;
    const tokCached = state.mediaTokenCache.get(cacheKey);
    if (!download && tokCached && tokCached.expiresAt > Date.now() + 60000) {
      return tokCached.url;
    }
    if (!download && state.mediaDataCache.has(cacheKey)) {
      return state.mediaDataCache.get(cacheKey);
    }
    if (job.media_urls && job.media_urls[kind]) {
      let resolved = String(job.media_urls[kind]);
      if (resolved.startsWith("/") && inBridge) {
        const origin = resolveDashboardOrigin();
        if (origin) resolved = `${origin}${resolved}`;
      }
      return appendDownload(resolved);
    }
    return apiUrl(`/api/jobs/${encodeURIComponent(job.job_id)}/media/${encodeURIComponent(kind)}${download ? "?download=1" : ""}`);
  }

  async function requestJobMediaToken(jobId, kind, { forceRefresh = false } = {}) {
    if (!jobId || !kind) return null;
    const cacheKey = `${jobId}:${kind}`;
    if (!forceRefresh) {
      const cached = state.mediaTokenCache.get(cacheKey);
      if (cached && cached.expiresAt > Date.now() + 60000) {
        return cached;
      }
    }
    try {
      const res = await apiRequest(
        "POST",
        `/api/jobs/${encodeURIComponent(jobId)}/media-token/${encodeURIComponent(kind)}`,
        {}
      );
      if (res && typeof res.url === "string" && res.url.trim()) {
        const resolvedUrl = resolveBridgeTokenUrl(res.url);
        if (resolvedUrl && !(getPluginBridge() && isLoopbackUrl(resolvedUrl))) {
          const ttlSec = Math.max(120, Number(res.expires_in) || 3600);
          const entry = {
            url: resolvedUrl,
            token: String(res.token || ""),
            contentType: String(res.content_type || ""),
            streamMode: String(res.stream_mode || "astrbot_file_token"),
            expiresAt: Date.now() + ttlSec * 1000,
          };
          state.mediaTokenCache.set(cacheKey, entry);
          return entry;
        }
      }
    } catch (_) {}
    return null;
  }

  async function fetchJobMediaBlobFallback(jobId, kind) {
    if (!jobId || !kind) return null;
    try {
      const res = await apiRequest(
        "GET",
        `/api/jobs/${encodeURIComponent(jobId)}/media-data/${encodeURIComponent(kind)}`
      );
      if (res?.data_base64) {
        const blob = base64ToBlob(res.data_base64, res.content_type || "application/octet-stream");
        return { url: URL.createObjectURL(blob), contentType: res.content_type || blob.type };
      }
    } catch (err) {
      if (err?.code !== "MEDIA_TOO_LARGE" && err?.status !== 413) {
        return null;
      }
    }
    // Tier-2 chunked base64 fallback for files > 4 MiB on older AstrBot without multi-use file tokens
    try {
      const chunkLen = 1572864;
      const maxTotalBytes = 48 * 1024 * 1024;
      const parts = [];
      let offset = 0;
      let contentType = "application/octet-stream";
      while (offset < maxTotalBytes) {
        const res = await apiRequest(
          "GET",
          `/api/jobs/${encodeURIComponent(jobId)}/media-chunk/${encodeURIComponent(kind)}?offset=${offset}&length=${chunkLen}`
        );
        if (!res || typeof res.data_base64 !== "string") return null;
        if (Number(res.total_bytes || 0) > maxTotalBytes) return null;
        if (res.content_type) contentType = res.content_type;
        if (res.data_base64.length > 0) {
          parts.push(base64ToBlob(res.data_base64, contentType));
        }
        offset += Number(res.length || 0);
        if (!res.has_more || Number(res.length || 0) <= 0) break;
      }
      if (!parts.length) return null;
      const blob = new Blob(parts, { type: contentType });
      return { url: URL.createObjectURL(blob), contentType };
    } catch (_) {
      return null;
    }
  }

  async function hydrateImageFromBridgeMediaData(imgEl, jobId, kind) {
    const bridge = getPluginBridge();
    if (!bridge || !imgEl || !jobId || imgEl.dataset.bridgeFallbackTried === "1") return;
    imgEl.dataset.bridgeFallbackTried = "1";
    const cacheKey = `${jobId}:${kind}`;
    if (state.mediaDataCache.has(cacheKey)) {
      imgEl.src = state.mediaDataCache.get(cacheKey);
      return;
    }
    const candidates = kind === "thumbnail" ? ["thumbnail", "cover"] : [kind];
    for (const candidate of candidates) {
      try {
        const res = await apiRequest("GET", `/api/jobs/${encodeURIComponent(jobId)}/media-data/${encodeURIComponent(candidate)}`);
        if (res?.data_base64) {
          const dataUrl = `data:${res.content_type || "image/png"};base64,${res.data_base64}`;
          state.mediaDataCache.set(cacheKey, dataUrl);
          imgEl.src = dataUrl;
          return;
        }
      } catch (_) {}
    }
  }

  async function hydrateImageFromBridge(imgEl, jobId, kind) {
    const bridge = getPluginBridge();
    if (!bridge || !imgEl || !jobId) return;
    const cacheKey = `${jobId}:${kind}`;
    if (state.mediaDataCache.has(cacheKey)) {
      imgEl.src = state.mediaDataCache.get(cacheKey);
      return;
    }
    const tok = await requestJobMediaToken(jobId, kind);
    if (tok?.url) {
      imgEl.addEventListener("error", () => hydrateImageFromBridgeMediaData(imgEl, jobId, kind), { once: true });
      imgEl.src = tok.url;
      return;
    }
    await hydrateImageFromBridgeMediaData(imgEl, jobId, kind);
  }

  async function ensureSandboxedLogo() {
    const bridge = getPluginBridge();
    if (!bridge) return;
    const loadFromBridge = async () => {
      if (state.logoDataUri) return state.logoDataUri;
      try {
        const res = await apiRequest("GET", "/api/logo-data");
        if (res?.data_base64) {
          state.logoDataUri = `data:${res.content_type || "image/png"};base64,${res.data_base64}`;
          const favicon = $('link[rel="icon"]');
          if (favicon) favicon.setAttribute("href", state.logoDataUri);
          $$(".brand-emblem img, .mobile-brand img").forEach((img) => {
            img.src = state.logoDataUri;
          });
          return state.logoDataUri;
        }
      } catch (_) {}
      return null;
    };

    const imgs = $$(".brand-emblem img, .mobile-brand img");
    imgs.forEach((img) => {
      img.addEventListener("error", () => {
        if (img.dataset.logoFallbackTried === "1") return;
        img.dataset.logoFallbackTried = "1";
        loadFromBridge();
      });
      if ((img.complete && img.naturalWidth === 0) || window.location.origin === "null") {
        img.dataset.logoFallbackTried = "1";
        loadFromBridge();
      }
    });
  }

  async function triggerJobDownload(job, kind, filename) {
    if (!job) return;
    const bridge = getPluginBridge();
    const safeName = filename || `${job.job_id}.${kind}`;
    if (bridge) {
      if (typeof bridge.download === "function") {
        try {
          await bridge.download(
            `api/jobs/${encodeURIComponent(job.job_id)}/media/${encodeURIComponent(kind)}`,
            { download: "1" },
            safeName
          );
          return;
        } catch (err) {
          showToast(`下载失败：${err.message}`);
          return;
        }
      }
      if (job.signed_media_urls?.[kind]) {
        window.open(jobMediaUrl(job, kind, true), "_blank", "noopener");
        return;
      }
      try {
        const res = await apiRequest("GET", `/api/jobs/${encodeURIComponent(job.job_id)}/media-data/${encodeURIComponent(kind)}`);
        if (res?.data_base64) {
          const blob = base64ToBlob(res.data_base64, res.content_type || "application/octet-stream");
          const objUrl = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = objUrl;
          a.download = res.filename || safeName;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(objUrl), 500);
          return;
        }
      } catch (err) {
        showToast(`下载失败：${err.message}`);
      }
    }
  }

  function statusPillClass(status) {
    if (status === "completed") return "pill-ok";
    if (status === "failed") return "pill-risk";
    if (status === "cancelled") return "pill-neutral";
    return "pill-accent";
  }

  function normalizeThumbSig(url) {
    const raw = String(url || "").trim();
    if (!raw) return "";
    if (raw.startsWith("data:") || raw.startsWith("blob:")) return raw.slice(0, 48);
    try {
      const parsed = new URL(raw, window.location.origin);
      parsed.searchParams.delete("sig");
      parsed.searchParams.delete("exp");
      parsed.searchParams.delete("token");
      return `${parsed.pathname}${parsed.search}`;
    } catch (_) {
      return raw.split("?")[0];
    }
  }

  function renderGallery() {
    const grid = $("#galleryGrid");
    const empty = $("#galleryEmpty");
    const countLabel = $("#galleryCountLabel");
    if (!grid || !empty) return;

    const filtered = state.jobs.filter((j) => {
      if (state.jobFilter === "completed") return j.status === "completed";
      if (state.jobFilter === "active") return isActiveStatus(j.status);
      return true;
    });

    const nextCountText = `共 ${filtered.length} 部作品`;
    if (countLabel && countLabel.textContent !== nextCountText) {
      countLabel.textContent = nextCountText;
    }

    if (!filtered.length) {
      if (grid.childElementCount > 0) grid.innerHTML = "";
      empty.hidden = false;
    } else {
      empty.hidden = true;
      const inBridge = Boolean(getPluginBridge());
      const existingById = new Map();
      Array.from(grid.children).forEach((el) => {
        const cid = el?.dataset?.jobCard;
        if (cid) existingById.set(cid, el);
      });

      const desiredNodes = [];
      const desiredIds = new Set();

      filtered.forEach((job) => {
        const jid = String(job.job_id || "");
        desiredIds.add(jid);
        const selected = jid === state.selectedJobId;
        const segCount = job.storyboard?.segments?.length || job.progress?.total_segments || 0;
        const durMin = job.storyboard?.target_duration_min || 0;
        const hasThumb = Boolean(
          job.outputs?.thumbnail ||
          job.outputs?.cover ||
          job.signed_media_urls?.thumbnail ||
          job.signed_media_urls?.cover ||
          job.media_urls?.thumbnail ||
          job.media_urls?.cover
        );
        const thumbKind = (job.outputs?.thumbnail || job.signed_media_urls?.thumbnail || job.media_urls?.thumbnail) ? "thumbnail" : "cover";
        const pct = Math.round(job.progress?.progress_percent || (job.status === "completed" ? 100 : 0));
        const activeRunning = isActiveStatus(job.status);
        const usableSignedThumb =
          job.signed_media_urls?.[thumbKind] &&
          !(inBridge && isLoopbackUrl(String(job.signed_media_urls[thumbKind])));
        const cachedThumb =
          state.mediaTokenCache.get(`${jid}:${thumbKind}`)?.url ||
          state.mediaDataCache.get(`${jid}:${thumbKind}`) ||
          "";
        const thumbSrc = hasThumb
          ? (inBridge
            ? (usableSignedThumb ? jobMediaUrl(job, thumbKind) : cachedThumb)
            : jobMediaUrl(job, thumbKind))
          : "";
        const isCoverFallback = job.metrics?.cover_source === "procedural_fallback";
        const roleName = job.storyboard?.role_name || "";
        const thumbSig = (inBridge && !usableSignedThumb) ? "" : normalizeThumbSig(thumbSrc);
        const cardSig = JSON.stringify([
          job.status || "",
          pct,
          job.title || "",
          job.preset_id || "",
          segCount,
          durMin,
          roleName,
          hasThumb,
          thumbKind,
          thumbSig,
          isCoverFallback,
          job.metrics?.cover_source || "",
          job.updated_at || "",
        ]);

        const prevEl = existingById.get(jid);
        if (prevEl && prevEl.dataset.cardSig === cardSig) {
          prevEl.classList.toggle("is-selected", selected);
          if (thumbSrc) {
            const prevImg = prevEl.querySelector("img[data-cover-job]");
            if (prevImg && !prevImg.getAttribute("src")) {
              prevImg.setAttribute("src", thumbSrc);
            }
          }
          desiredNodes.push(prevEl);
          return;
        }

        const cardHtml = `
          <article class="work-card ${selected ? "is-selected" : ""}" data-job-card="${esc(jid)}">
            <button type="button" class="work-cover-btn" data-select-job="${esc(jid)}" aria-label="在影院播放器中打开 ${esc(job.title)}">
              <div class="work-cover-art">
                ${hasThumb ? `<img ${thumbSrc ? `src="${esc(thumbSrc)}"` : ""} data-cover-job="${esc(jid)}" data-cover-kind="${esc(thumbKind)}" alt="${esc(job.title)} 封面" loading="lazy">` : `<svg class="work-cover-watermark" viewBox="0 0 320 180" fill="none" aria-hidden="true"><circle cx="240" cy="90" r="92" stroke="currentColor" stroke-width="1" stroke-dasharray="4 5"/><circle cx="240" cy="90" r="60" stroke="currentColor" stroke-width="1"/><circle cx="240" cy="90" r="28" stroke="currentColor" stroke-width="1.2"/><circle cx="72" cy="54" r="2.2" fill="currentColor"/><circle cx="118" cy="126" r="1.8" fill="currentColor"/><circle cx="154" cy="42" r="1.5" fill="currentColor"/></svg>`}
                <div class="work-cover-overlay">
                  <span class="pill ${statusPillClass(job.status)}">${esc(STAGE_LABELS[job.status] || job.status)}</span>
                  <span class="pill pill-neutral">${esc(presetNameZh(job.preset_id))}</span>
                </div>
                <span class="work-cover-play">
                  ${activeRunning ? `进度 ${pct}%` : "点击播放"}
                </span>
              </div>
            </button>
            <div class="work-body">
              <h3>${esc(job.title || "未命名 ASMR 作品")}</h3>
              ${isCoverFallback ? `<div class="work-cover-fallback-row"><span class="pill pill-warn cover-fallback-pill" data-cover-fallback-badge="${esc(jid)}">星光兜底封面 · 可重试角色封面</span></div>` : ""}
              <div class="work-meta-line">
                <span class="mono-stat">${segCount} 句分镜</span>
                <span>·</span>
                <span class="mono-stat">约 ${durMin} 分钟</span>
                ${roleName ? `<span>·</span><span>${esc(roleName)}</span>` : ""}
              </div>
              <div class="work-card-actions">
                <button type="button" class="btn btn-secondary btn-sm" data-select-job="${esc(jid)}">播放详情</button>
                <button type="button" class="btn btn-ghost btn-sm" data-rerecord-job="${esc(jid)}">单句微调</button>
                <button type="button" class="btn btn-ghost btn-sm" data-script-job="${esc(jid)}">剧本</button>
                <button type="button" class="btn btn-danger btn-sm" data-delete-job="${esc(jid)}" ${activeRunning ? "disabled" : ""} aria-label="删除作品 ${esc(job.title || "")}">删除</button>
              </div>
            </div>
          </article>
        `;
        const tpl = document.createElement("template");
        tpl.innerHTML = cardHtml.trim();
        const nextEl = tpl.content.firstElementChild;
        if (!nextEl) return;
        nextEl.dataset.cardSig = cardSig;

        if (inBridge) {
          const img = nextEl.querySelector("img[data-cover-job]");
          if (img) {
            const cJid = img.dataset.coverJob;
            const cKind = img.dataset.coverKind || "cover";
            img.addEventListener("error", () => hydrateImageFromBridgeMediaData(img, cJid, cKind));
            if (!img.getAttribute("src")) {
              hydrateImageFromBridge(img, cJid, cKind);
            }
          }
        }
        desiredNodes.push(nextEl);
      });

      Array.from(grid.children).forEach((el) => {
        const cid = el?.dataset?.jobCard;
        if (!cid || !desiredIds.has(cid)) {
          el.remove();
        }
      });

      desiredNodes.forEach((node, idx) => {
        const currentAtIdx = grid.children[idx];
        if (currentAtIdx === node) return;
        const prevSame = existingById.get(node.dataset.jobCard);
        if (prevSame && prevSame !== node && prevSame.parentNode === grid) {
          grid.replaceChild(node, prevSame);
          if (grid.children[idx] !== node) {
            grid.insertBefore(node, grid.children[idx] || null);
          }
        } else {
          grid.insertBefore(node, currentAtIdx || null);
        }
      });
    }

    renderTheater();
    syncActiveRenderWatcher();
  }

  function formatDurationLabel(job) {
    const sec = Number(job?.metrics?.duration_sec);
    if (Number.isFinite(sec) && sec > 0) {
      const total = Math.round(sec);
      if (total < 60) return `${total} 秒`;
      const m = Math.floor(total / 60);
      const s = total % 60;
      return s > 0 ? `${m} 分 ${s} 秒` : `${m} 分钟`;
    }
    const targetMin = Number(job?.storyboard?.target_duration_min);
    if (Number.isFinite(targetMin) && targetMin > 0) {
      return `约 ${targetMin} 分钟`;
    }
    return "--";
  }

  function revokeTheaterBlobUrl() {
    if (state.theaterBlobUrl) {
      try { URL.revokeObjectURL(state.theaterBlobUrl); } catch (_) {}
      state.theaterBlobUrl = null;
    }
  }

  function renderDeliverTargetSelect(job) {
    const sel = $("#deliverTargetSelect");
    const customInput = $("#deliverCustomUmoInput");
    if (!sel) return;

    const options = [];
    const seen = new Set();
    const addOpt = (umo, label) => {
      const clean = String(umo || "").trim();
      if (!clean || seen.has(clean)) return;
      seen.add(clean);
      options.push({ umo: clean, label: label || clean });
    };

    if (job?.session_umo) {
      const tail = String(job.session_umo).split(":").pop() || job.session_umo;
      addOpt(job.session_umo, `当前作品来源会话 (${tail})`);
    }
    for (const item of state.deliveryTargets || []) {
      if (item?.umo) addOpt(item.umo, item.label || item.umo);
    }
    for (const histJob of state.jobs || []) {
      if (histJob?.session_umo) {
        const tail = String(histJob.session_umo).split(":").pop() || histJob.session_umo;
        addOpt(histJob.session_umo, `历史会话 (${tail})`);
      }
    }

    const prevVal = sel.value;
    const htmlParts = options.map(
      (opt) => `<option value="${esc(opt.umo)}">${esc(opt.label)}</option>`
    );
    htmlParts.push(`<option value="__custom__">手动填写自定义目标 UMO…</option>`);
    sel.innerHTML = htmlParts.join("");

    const preferred =
      (prevVal && prevVal !== "__custom__" && seen.has(prevVal) ? prevVal : "") ||
      (job?.session_umo && seen.has(job.session_umo) ? job.session_umo : "") ||
      (state.defaultDeliveryTargetUmo && seen.has(state.defaultDeliveryTargetUmo)
        ? state.defaultDeliveryTargetUmo
        : "") ||
      (options[0]?.umo || "__custom__");

    sel.value = preferred;
    if (customInput) {
      customInput.hidden = sel.value !== "__custom__";
    }
  }

  async function loadDeliveryTargets() {
    try {
      const data = await apiRequest("GET", "/api/delivery-targets");
      state.deliveryTargets = Array.isArray(data?.targets) ? data.targets : [];
      state.defaultDeliveryTargetUmo = String(data?.default_target_umo || "").trim();
    } catch (_) {
      state.deliveryTargets = [];
      state.defaultDeliveryTargetUmo = "";
    }
    const currentJob = state.jobs.find((j) => j.job_id === state.selectedJobId);
    if (currentJob) renderDeliverTargetSelect(currentJob);
  }

  function renderTheater() {
    const theater = $("#galleryTheater");
    const mediaWrap = $("#theaterMediaWrap");
    if (!theater || !mediaWrap) return;

    const job =
      state.jobs.find((j) => j.job_id === state.selectedJobId) ||
      state.jobs.find((j) => j.status === "completed") ||
      state.jobs[0];

    if (!job) {
      theater.hidden = true;
      delete mediaWrap.dataset.theaterMediaSig;
      revokeTheaterBlobUrl();
      return;
    }

    state.selectedJobId = job.job_id;
    theater.hidden = false;

    const hasMp4 = Boolean(job.outputs?.mp4 || job.signed_media_urls?.mp4 || job.media_urls?.mp4);
    const hasAudio = Boolean(
      job.outputs?.m4a ||
      job.outputs?.wav ||
      job.signed_media_urls?.m4a ||
      job.signed_media_urls?.wav ||
      job.media_urls?.m4a ||
      job.media_urls?.wav
    );
    const audioKind = (job.outputs?.m4a || job.signed_media_urls?.m4a || job.media_urls?.m4a) ? "m4a" : "wav";
    const posterKind = (job.outputs?.thumbnail || job.signed_media_urls?.thumbnail || job.media_urls?.thumbnail)
      ? "thumbnail"
      : ((job.outputs?.cover || job.signed_media_urls?.cover || job.media_urls?.cover) ? "cover" : "");

    const inBridge = Boolean(getPluginBridge());
    const theaterMediaSig = JSON.stringify([
      job.job_id,
      job.status,
      inBridge,
      hasMp4,
      hasAudio,
      audioKind,
      posterKind,
      job.metrics?.cover_source || "",
      job.updated_at || "",
      !hasMp4 && !hasAudio ? Math.round(job.progress?.progress_percent || 0) : -1,
      !hasMp4 && !hasAudio ? (job.progress?.message || "") : "",
    ]);

    if (mediaWrap.dataset.theaterMediaSig !== theaterMediaSig || mediaWrap.children.length === 0) {
      mediaWrap.dataset.theaterMediaSig = theaterMediaSig;
      const renderSeq = ++state.theaterRenderSeq;
      revokeTheaterBlobUrl();

      const showFallbackCard = (msg) => {
        if (state.theaterRenderSeq !== renderSeq) return;
        mediaWrap.innerHTML = `
          <div class="theater-audio-cover">
            <div>
              <span class="pill pill-accent">48 kHz 双耳沉浸成品</span>
              <h3 style="margin-top:10px;color:var(--t-stage-text);">${esc(job.title)}</h3>
            </div>
            <p style="font-size:13px;opacity:0.9;">${esc(msg || "当前成品已就绪，请点击下方或操作栏中的「下载成品」或「发送到 QQ」。")}</p>
          </div>
        `;
      };

      const mountPlayer = (srcUrl, { isVideo, posterUrl = "", onPlaybackError = null }) => {
        if (state.theaterRenderSeq !== renderSeq) return;
        if (isVideo) {
          mediaWrap.innerHTML = `
            <video controls playsinline preload="metadata" ${posterUrl ? `poster="${esc(posterUrl)}"` : ""}>
              <source src="${esc(srcUrl)}" type="video/mp4">
              当前浏览器不支持内联视频播放，请点击下方或操作栏中的「下载成品」。
            </video>
          `;
          const mediaEl = mediaWrap.querySelector("video");
          if (mediaEl && typeof onPlaybackError === "function") {
            mediaEl.addEventListener("error", onPlaybackError, { once: true });
            mediaEl.querySelector("source")?.addEventListener("error", onPlaybackError, { once: true });
          }
        } else {
          mediaWrap.innerHTML = `
            <div class="theater-audio-cover">
              <div>
                <span class="pill pill-accent">48 kHz 双耳纯享音频</span>
                <h3 style="margin-top:10px;color:var(--t-stage-text);">${esc(job.title)}</h3>
              </div>
              <audio controls preload="metadata" src="${esc(srcUrl)}"></audio>
            </div>
          `;
          const mediaEl = mediaWrap.querySelector("audio");
          if (mediaEl && typeof onPlaybackError === "function") {
            mediaEl.addEventListener("error", onPlaybackError, { once: true });
          }
        }
      };

      if (inBridge && (hasMp4 || hasAudio)) {
        const targetKind = hasMp4 ? "video" : "audio";
        const dataKind = hasMp4 ? "mp4" : audioKind;
        mediaWrap.innerHTML = `
          <div class="theater-audio-cover">
            <div>
              <span class="pill pill-accent">正在载入安全流媒体…</span>
              <h3 style="margin-top:10px;color:var(--t-stage-text);">${esc(job.title)}</h3>
            </div>
            <p style="font-size:13px;opacity:0.9;">正在签发短期流媒体播放通道，支持任意设备直接播放与进度拖动。</p>
          </div>
        `;

        (async () => {
          const [mediaTok, posterTok] = await Promise.all([
            requestJobMediaToken(job.job_id, targetKind),
            posterKind ? requestJobMediaToken(job.job_id, posterKind) : Promise.resolve(null),
          ]);
          if (state.theaterRenderSeq !== renderSeq) return;

          let posterUrl = posterTok?.url || (posterKind ? state.mediaDataCache.get(`${job.job_id}:${posterKind}`) || "" : "");
          if (!posterUrl && posterKind) {
            try {
              const pRes = await apiRequest("GET", `/api/jobs/${encodeURIComponent(job.job_id)}/media-data/${encodeURIComponent(posterKind)}`);
              if (pRes?.data_base64) {
                posterUrl = `data:${pRes.content_type || "image/png"};base64,${pRes.data_base64}`;
                state.mediaDataCache.set(`${job.job_id}:${posterKind}`, posterUrl);
              }
            } catch (_) {}
          }
          if (state.theaterRenderSeq !== renderSeq) return;

          const tryTier2Fallback = async () => {
            if (state.theaterRenderSeq !== renderSeq) return;
            const blobRes = await fetchJobMediaBlobFallback(job.job_id, dataKind);
            if (state.theaterRenderSeq !== renderSeq) {
              if (blobRes?.url) try { URL.revokeObjectURL(blobRes.url); } catch (_) {}
              return;
            }
            if (blobRes?.url) {
              state.theaterBlobUrl = blobRes.url;
              mountPlayer(blobRes.url, {
                isVideo: hasMp4,
                posterUrl,
                onPlaybackError: () => showFallbackCard("当前浏览器未能解码此流媒体，请点击下方或操作栏中的「下载成品」或「发送到 QQ」。"),
              });
              return;
            }
            showFallbackCard("当前成品已就绪，请点击下方或操作栏中的「下载成品」或「发送到 QQ」。");
          };

          if (mediaTok?.url) {
            mountPlayer(mediaTok.url, {
              isVideo: hasMp4,
              posterUrl,
              onPlaybackError: () => { tryTier2Fallback(); },
            });
          } else {
            await tryTier2Fallback();
          }
        })();
      } else if (hasMp4) {
        const mp4Url = jobMediaUrl(job, "mp4");
        const posterUrl = posterKind ? jobMediaUrl(job, posterKind) : "";
        mountPlayer(mp4Url, { isVideo: true, posterUrl });
      } else if (hasAudio) {
        const audioUrl = jobMediaUrl(job, audioKind);
        mountPlayer(audioUrl, { isVideo: false });
      } else {
        const pct = Math.round(job.progress?.progress_percent || 0);
        mediaWrap.innerHTML = `
          <div class="theater-audio-cover">
            <div>
              <span class="pill pill-accent">${esc(STAGE_LABELS[job.status] || job.status)}</span>
              <h3 style="margin-top:10px;color:var(--t-stage-text);">${esc(job.title)}</h3>
            </div>
            <p style="font-size:13px;opacity:0.9;">${esc(job.progress?.message || `当前进度 ${pct}%，成品就绪后可在此直接播放`)}</p>
          </div>
        `;
      }
    }

    const badges = $("#theaterBadges");
    if (badges) {
      const isCoverFallback = job.metrics?.cover_source === "procedural_fallback";
      badges.innerHTML = `
        <span class="pill ${statusPillClass(job.status)}">${esc(STAGE_LABELS[job.status] || job.status)}</span>
        <span class="pill pill-accent">${esc(presetNameZh(job.preset_id))}</span>
        <span class="pill pill-neutral mono-stat">${esc(job.storyboard?.language_pair || "ja-zh")}</span>
        ${isCoverFallback ? `<span class="pill pill-warn cover-fallback-pill" id="theaterCoverFallbackBadge">星光兜底封面 · 可重试角色封面</span>` : ""}
      `;
    }

    $("#theaterTitle").textContent = job.title || "未命名作品";
    $("#theaterSubtitle").textContent =
      job.storyboard?.subtitle ||
      `${presetNameZh(job.preset_id)} · ${job.storyboard?.segments?.length || 0} 句双语分镜`;

    const metrics = $("#theaterMetrics");
    if (metrics) {
      const lufs = job.storyboard?.video?.target_lufs ?? -18.0;
      const res = job.storyboard?.video?.resolution || "720p";
      const segs = job.storyboard?.segments?.length || 0;
      const durLabel = formatDurationLabel(job);
      metrics.innerHTML = `
        <div class="metric-chip"><span>作品时长</span><strong class="mono-stat">${esc(durLabel)}</strong></div>
        <div class="metric-chip"><span>分镜句数</span><strong class="mono-stat">${segs} 句</strong></div>
        <div class="metric-chip"><span>视频清晰度</span><strong class="mono-stat">${esc(res)}</strong></div>
        <div class="metric-chip"><span>响度标准</span><strong class="mono-stat">${Number(lufs).toFixed(1)} LUFS</strong></div>
      `;
    }

    renderDeliverTargetSelect(job);

    const dlLink = $("#downloadMediaLink");
    if (dlLink) {
      const dlKind = hasMp4 ? "mp4" : audioKind;
      const dlName = `${job.job_id}.${dlKind}`;
      state.activeDownloadMeta = { job, kind: dlKind, filename: dlName };
      dlLink.href = getPluginBridge() ? `#download-${dlKind}` : jobMediaUrl(job, dlKind, true);
      dlLink.setAttribute("download", dlName);
    }

    const deliverBtn = $("#deliverQqBtn");
    if (deliverBtn) deliverBtn.disabled = job.status !== "completed";
    const canModifyCover =
      job.status === "completed" && (hasMp4 || hasAudio);
    const regenCoverBtn = $("#openRegenerateCoverBtn");
    if (regenCoverBtn) regenCoverBtn.disabled = !canModifyCover;
    const uploadCoverBtn = $("#openUploadCoverBtn");
    if (uploadCoverBtn) uploadCoverBtn.disabled = !canModifyCover;
    const deleteBtn = $("#deleteJobBtn");
    if (deleteBtn) deleteBtn.disabled = isActiveStatus(job.status);
  }

  function updateRenderStrip(job, streamModeText) {
    const strip = $("#activeRenderStrip");
    if (!strip) return;
    if (!job || !isActiveStatus(job.status)) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    const p = job.progress || {};
    const pct = Math.max(0, Math.min(100, Number(p.progress_percent) || 0));
    $("#renderStagePill").textContent = STAGE_LABELS[p.stage || job.status] || "渲染中";
    $("#renderJobTitle").textContent = job.title || job.job_id;
    if (streamModeText) $("#renderStreamMode").textContent = streamModeText;
    $("#renderSegmentCounter").textContent = `${p.current_segment || 0} / ${p.total_segments || job.storyboard?.segments?.length || 0} 句`;
    $("#renderEtaLabel").textContent = p.eta_sec != null ? `剩余约 ${Math.max(1, Math.round(p.eta_sec))} 秒` : "估算中…";
    $("#renderProgressFill").style.width = `${pct}%`;
    $("#renderProgressBar").setAttribute("aria-valuenow", String(Math.round(pct)));
    $("#renderProgressMsg").textContent = p.message || "正在渲染中…";
  }

  function stopProgressWatchers() {
    if (state.sseSource) {
      try { state.sseSource.close(); } catch (_) {}
      state.sseSource = null;
    }
    if (state.sseSubscriptionId) {
      const bridge = getPluginBridge();
      const subId = state.sseSubscriptionId;
      state.sseSubscriptionId = null;
      try { bridge?.unsubscribeSSE?.(subId)?.catch?.(() => {}); } catch (_) {}
    }
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    state.activeJobId = null;
  }

  function syncActiveRenderWatcher() {
    const activeJob = state.jobs.find((j) => isActiveStatus(j.status));
    if (!activeJob) {
      stopProgressWatchers();
      updateRenderStrip(null);
      return;
    }
    updateRenderStrip(activeJob);
    if (state.activeJobId === activeJob.job_id) return;

    stopProgressWatchers();
    state.activeJobId = activeJob.job_id;
    const watchedId = activeJob.job_id;

    // 轮询兜底（通过 apiRequest，在桥接模式下走 bridge.apiGet，绝不走裸 fetch）
    const startPollingFallback = () => {
      if (state.pollTimer) return;
      updateRenderStrip(activeJob, "轮询同步");
      state.pollTimer = setInterval(async () => {
        if (!state.activeJobId) return;
        try {
          const updated = await apiRequest("GET", `/api/jobs/${encodeURIComponent(state.activeJobId)}`);
          const jobObj = updated?.job || updated;
          if (jobObj?.job_id) upsertJobFromUpdate(jobObj);
        } catch (_) {}
      }, 1600);
    };

    const handleSsePayload = async (eventType, rawData, parsedData) => {
      const evType = String(eventType || "progress").toLowerCase();
      if (["completed", "failed", "cancelled"].includes(evType)) {
        stopProgressWatchers();
        await loadJobs();
        if (evType === "completed") showToast("ASMR 作品渲染完成，已就绪播放");
        else if (evType === "cancelled") showToast("渲染任务已取消");
        else showToast("渲染任务异常中止，请查看详情");
        return;
      }
      let payload = parsedData;
      if (!payload && typeof rawData === "string") {
        try { payload = JSON.parse(rawData); } catch (_) {}
      }
      if (!payload || typeof payload !== "object") return;
      const target = state.jobs.find((j) => j.job_id === watchedId);
      if (target) {
        target.progress = { ...(target.progress || {}), ...payload };
        if (payload.stage) target.status = payload.stage;
        updateRenderStrip(target, "SSE 实时推送");
        if (["completed", "failed", "cancelled"].includes(target.status)) {
          clearJobCoverCaches(watchedId);
          stopProgressWatchers();
          await loadJobs();
        }
      }
    };

    const bridge = getPluginBridge();
    if (bridge) {
      // 沙箱 PluginViewFrame 模式下优先用 bridge.subscribeSSE，严禁构造裸 EventSource
      if (typeof bridge.subscribeSSE === "function") {
        updateRenderStrip(activeJob, "SSE 实时推送");
        bridge.subscribeSSE(
          `api/jobs/${encodeURIComponent(watchedId)}/events`,
          {
            onOpen: () => updateRenderStrip(activeJob, "SSE 实时推送"),
            onMessage: (ev) => {
              handleSsePayload(ev?.eventType || "progress", ev?.raw, ev?.parsed);
            },
            onClose: () => {
              state.sseSubscriptionId = null;
              if (state.activeJobId === watchedId) startPollingFallback();
            },
            onError: () => {
              state.sseSubscriptionId = null;
              if (state.activeJobId === watchedId) startPollingFallback();
            },
          }
        ).then((subId) => {
          if (state.activeJobId === watchedId) {
            state.sseSubscriptionId = subId;
          } else if (subId) {
            bridge.unsubscribeSSE?.(subId)?.catch?.(() => {});
          }
        }).catch(() => {
          if (state.activeJobId === watchedId) startPollingFallback();
        });
      } else {
        startPollingFallback();
      }
      return;
    }

    if (typeof window.EventSource === "function") {
      try {
        const es = new EventSource(apiUrl(`/api/jobs/${encodeURIComponent(watchedId)}/events`));
        state.sseSource = es;
        updateRenderStrip(activeJob, "SSE 实时推送");

        es.addEventListener("progress", (ev) => {
          handleSsePayload("progress", ev.data, null);
        });

        for (const terminal of ["completed", "failed", "cancelled"]) {
          es.addEventListener(terminal, (ev) => {
            handleSsePayload(terminal, ev.data, null);
          });
        }

        es.onerror = () => {
          try { es.close(); } catch (_) {}
          state.sseSource = null;
          startPollingFallback();
        };
      } catch (_) {
        startPollingFallback();
      }
    } else {
      startPollingFallback();
    }
  }

  function upsertJobFromUpdate(jobObj) {
    const idx = state.jobs.findIndex((j) => j.job_id === jobObj.job_id);
    if (idx >= 0) state.jobs[idx] = jobObj;
    else state.jobs.unshift(jobObj);
    if (!isActiveStatus(jobObj.status)) {
      stopProgressWatchers();
      renderGallery();
    } else {
      updateRenderStrip(jobObj);
    }
  }

  // --- 单句微调与重录抽屉 ---
  let rerecordJobRef = null;

  function openRerecordDrawer(jobId) {
    const job = state.jobs.find((j) => j.job_id === (jobId || state.selectedJobId));
    if (!job || !Array.isArray(job.storyboard?.segments) || !job.storyboard.segments.length) {
      showToast("当前作品暂无可微调的分镜数据");
      return;
    }
    rerecordJobRef = job;
    const sel = $("#rerecordSegmentSelect");
    sel.innerHTML = job.storyboard.segments.map((seg, i) => `
      <option value="${i}">第 ${i + 1} 句 · ${esc((seg.text_spoken || "").slice(0, 34))}</option>
    `).join("");
    populateRerecordFields(0);
    $("#rerecordDrawer")?.showModal();
  }

  function populateRerecordFields(segIdx) {
    if (!rerecordJobRef) return;
    const seg = rerecordJobRef.storyboard.segments[segIdx];
    if (!seg) return;
    $("#rrTextSpoken").value = seg.text_spoken || "";
    $("#rrSubPrimary").value = seg.text_subtitle_primary || seg.text_spoken || "";
    $("#rrSubSecondary").value = seg.text_subtitle_secondary || "";
    if ($("#rrVoiceStyle")) $("#rrVoiceStyle").value = seg.voice_style || "whisper";
    if ($("#rrElevation")) $("#rrElevation").value = String(seg.elevation_deg ?? 0);
    $("#rrPanStart").value = String(seg.pan_start_deg ?? 0);
    $("#rrPanEnd").value = String(seg.pan_end_deg ?? 0);
    $("#rrDistance").value = String(seg.distance_m ?? 0.28);
    if ($("#rrDistanceEnd")) $("#rrDistanceEnd").value = String(seg.distance_end_m ?? seg.distance_m ?? 0.28);
    $("#rrPause").value = String(seg.pause_after_sec ?? 1.4);
    $("#rrForceNewTake").checked = false;
    syncRerecordReadouts();
  }

  function syncRerecordReadouts() {
    if ($("#rrElevationOut") && $("#rrElevation")) $("#rrElevationOut").textContent = `${$("#rrElevation").value}°`;
    $("#rrPanStartOut").textContent = `${$("#rrPanStart").value}°`;
    $("#rrPanEndOut").textContent = `${$("#rrPanEnd").value}°`;
    $("#rrDistanceOut").textContent = `${Number($("#rrDistance").value).toFixed(2)} m`;
    if ($("#rrDistanceEndOut") && $("#rrDistanceEnd")) {
      $("#rrDistanceEndOut").textContent = `${Number($("#rrDistanceEnd").value).toFixed(2)} m`;
    }
    $("#rrPauseOut").textContent = `${Number($("#rrPause").value).toFixed(1)} 秒`;
  }

  // --- 双语 .md 剧本抽屉（独立与 PluginViewFrame 均优先走 JSON /api/jobs/{id}/script） ---
  async function openScriptDrawer(jobId) {
    const job = state.jobs.find((j) => j.job_id === (jobId || state.selectedJobId));
    if (!job) return;
    const box = $("#scriptPreviewBox");
    const dl = $("#downloadScriptLink");
    const dlName = `${job.job_id}.md`;
    state.activeScriptMeta = { job, kind: "md", filename: dlName };
    if (dl) {
      dl.href = getPluginBridge() ? "#download-md" : jobMediaUrl(job, "md", true);
      dl.setAttribute("download", dlName);
    }
    box.textContent = "正在读取双语剧本…";
    $("#scriptDrawer")?.showModal();

    try {
      const res = await apiRequest("GET", `/api/jobs/${encodeURIComponent(job.job_id)}/script`);
      if (res && typeof res.content === "string" && res.content.trim()) {
        if (res.filename && dl) {
          state.activeScriptMeta.filename = res.filename;
          dl.setAttribute("download", res.filename);
        }
        box.textContent = res.content;
        return;
      }
    } catch (_) {}

    if (!getPluginBridge()) {
      try {
        const resp = await fetch(jobMediaUrl(job, "md", false));
        if (resp.ok) {
          box.textContent = await resp.text();
          return;
        }
      } catch (_) {}
    }

    // 若后端尚未生成 md 文件，按分镜即时生成可读双语 Markdown 预览
    const lines = [`# ${job.title}`, "", `> 预设：${presetNameZh(job.preset_id)} · 语言：${job.storyboard?.language_pair || "ja-zh"}`, ""];
    (job.storyboard?.segments || []).forEach((s, i) => {
      lines.push(`## 分镜 ${i + 1}（${s.pan_start_deg}° → ${s.pan_end_deg}° · ${Number(s.distance_m).toFixed(2)}m）`);
      lines.push(`- **原音**：${s.text_subtitle_primary || s.text_spoken}`);
      if (s.text_subtitle_secondary) lines.push(`- **译文**：${s.text_subtitle_secondary}`);
      lines.push("");
    });
    box.textContent = lines.join("\n");
  }

  function clearJobCoverCaches(jobId) {
    if (!jobId) return;
    for (const kind of ["thumbnail", "cover", "mp4", "video"]) {
      state.mediaDataCache.delete(`${jobId}:${kind}`);
      state.mediaTokenCache.delete(`${jobId}:${kind}`);
    }
  }

  function buildCepImageRouteOptionsHtml(selectedValue) {
    const cleanSelected = String(selectedValue || "auto").trim() || "auto";
    const items = Array.isArray(state.cepImageRoutes) && state.cepImageRoutes.length
      ? state.cepImageRoutes
      : [{ route: "auto", label: "自动跟随陪伴默认顺序 (auto)", backend: "auto", available: true, kind: "auto" }];
    const seen = new Set();
    const opts = [];
    for (const item of items) {
      const rid = String(item?.route || "").trim();
      if (!rid || seen.has(rid)) continue;
      seen.add(rid);
      const availTag = item.available === false ? "（暂不可用）" : "";
      const labelText = `${item.label || rid}${availTag}`;
      opts.push(`<option value="${esc(rid)}" ${rid === cleanSelected ? "selected" : ""}>${esc(labelText)}</option>`);
    }
    if (cleanSelected && !seen.has(cleanSelected)) {
      opts.push(`<option value="${esc(cleanSelected)}" selected>${esc(cleanSelected)}（已保存线路）</option>`);
    }
    return opts.join("");
  }

  function syncCepCoverRouteSelects() {
    const savedRoute = String(getConfigByDotted("cep.cover_image_route") || "auto").trim() || "auto";
    const settingsSel = $('[data-config-input="cep.cover_image_route"]');
    if (settingsSel && settingsSel.tagName === "SELECT") {
      settingsSel.innerHTML = buildCepImageRouteOptionsHtml(savedRoute);
      settingsSel.value = savedRoute || "auto";
    }
    const modalSel = $("#regenCoverRoute");
    if (modalSel) {
      const curModal = modalSel.value || savedRoute;
      modalSel.innerHTML = buildCepImageRouteOptionsHtml(curModal);
      modalSel.value = curModal || "auto";
    }
  }

  function syncRegenCoverModeUi() {
    const mode = $("#regenCoverMode")?.value || "cep";
    const isProc = mode === "procedural";
    const routeField = $("#regenCoverRouteField");
    const promptField = $("#regenCoverPromptField");
    const themeField = $("#regenCoverThemeField");
    if (routeField) routeField.hidden = isProc;
    if (promptField) promptField.hidden = isProc;
    if (themeField) themeField.hidden = !isProc;
  }

  function openRegenerateCoverDialog(jobId) {
    const job = state.jobs.find((j) => j.job_id === (jobId || state.selectedJobId));
    if (!job) return;
    if (isActiveStatus(job.status)) {
      showToast("作品正在渲染中，请等待完成后再重绘封面");
      return;
    }
    state.selectedJobId = job.job_id;
    const modeSel = $("#regenCoverMode");
    if (modeSel) {
      modeSel.value = state.cepStatus?.connected ? "cep" : "procedural";
    }
    const themeSel = $("#regenCoverTheme");
    if (themeSel) {
      themeSel.value = job.storyboard?.video?.visual_theme || "starlight_bokeh";
    }
    const promptInp = $("#regenCoverPrompt");
    if (promptInp) promptInp.value = "";
    const autoDel = $("#regenCoverAutoDeliver");
    if (autoDel) autoDel.checked = false;
    syncCepCoverRouteSelects();
    syncRegenCoverModeUi();
    loadCepImageRoutes();
    $("#regenerateCoverDialog")?.showModal();
  }

  function revokeUploadCoverPreview() {
    if (state.uploadCoverPreviewUrl) {
      try { URL.revokeObjectURL(state.uploadCoverPreviewUrl); } catch (_) {}
      state.uploadCoverPreviewUrl = null;
    }
  }

  function openUploadCoverDialog(jobId) {
    const job = state.jobs.find((j) => j.job_id === (jobId || state.selectedJobId));
    if (!job) return;
    if (isActiveStatus(job.status)) {
      showToast("作品正在渲染中，请等待完成后再上传封面");
      return;
    }
    state.selectedJobId = job.job_id;
    revokeUploadCoverPreview();
    const inp = $("#uploadCoverFileInput");
    if (inp) inp.value = "";
    const wrap = $("#uploadCoverPreviewWrap");
    if (wrap) wrap.hidden = true;
    const autoDel = $("#uploadCoverAutoDeliver");
    if (autoDel) autoDel.checked = false;
    $("#uploadCoverDialog")?.showModal();
  }

  function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        const idx = res.indexOf(",");
        resolve(idx >= 0 ? res.slice(idx + 1) : res);
      };
      reader.onerror = () => reject(new Error("读取图片文件失败"));
      reader.readAsDataURL(file);
    });
  }

  async function submitRegenerateCover(e) {
    e.preventDefault();
    const job = state.jobs.find((j) => j.job_id === state.selectedJobId);
    if (!job) return;
    const mode = $("#regenCoverMode")?.value || "cep";
    const preferredRoute = $("#regenCoverRoute")?.value || "auto";
    const customPrompt = String($("#regenCoverPrompt")?.value || "").trim();
    const visualTheme = $("#regenCoverTheme")?.value || "";
    const autoDeliver = Boolean($("#regenCoverAutoDeliver")?.checked);
    const btn = $("#confirmRegenCoverBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await apiRequest(
        "POST",
        `/api/jobs/${encodeURIComponent(job.job_id)}/cover/regenerate`,
        {
          mode,
          preferred_route: mode === "cep" ? preferredRoute : "",
          custom_prompt: mode === "cep" ? customPrompt : "",
          visual_theme: mode === "procedural" ? visualTheme : "",
          auto_deliver: autoDeliver,
        }
      );
      clearJobCoverCaches(job.job_id);
      if (res?.job) {
        const idx = state.jobs.findIndex((j) => j.job_id === res.job.job_id);
        if (idx >= 0) state.jobs[idx] = res.job;
        else state.jobs.unshift(res.job);
      }
      $("#regenerateCoverDialog")?.close();
      renderGallery();
      showToast("已启动免重录极速封面重绘与重封装");
    } catch (err) {
      showToast(`重绘封面失败：${err.message}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function submitUploadCover(e) {
    e.preventDefault();
    const job = state.jobs.find((j) => j.job_id === state.selectedJobId);
    if (!job) return;
    const inp = $("#uploadCoverFileInput");
    const file = inp?.files?.[0];
    if (!file) {
      showToast("请先选择一张 PNG / JPEG / WebP 封面图片");
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      showToast("封面图片体积超过 20 MB 上限");
      return;
    }
    const autoDeliver = Boolean($("#uploadCoverAutoDeliver")?.checked);
    const btn = $("#confirmUploadCoverBtn");
    if (btn) btn.disabled = true;
    try {
      let data;
      const endpoint = `/api/jobs/${encodeURIComponent(job.job_id)}/cover/upload`;
      if (getPluginBridge()) {
        const b64 = await readFileAsBase64(file);
        data = await apiRequest("POST", endpoint, {
          filename: file.name || "cover.png",
          data_base64: b64,
          auto_deliver: autoDeliver,
        });
      } else {
        const fd = new FormData();
        fd.append("file", file, file.name || "cover.png");
        fd.append("auto_deliver", autoDeliver ? "true" : "false");
        const resp = await fetch(apiUrl(endpoint), {
          method: "POST",
          headers: { Accept: "application/json" },
          body: fd,
        });
        const text = await resp.text();
        let json = null;
        try { json = text ? JSON.parse(text) : null; } catch (_) {}
        if (!resp.ok || (json && json.ok === false)) {
          throw new Error(json?.error?.message || `上传失败 (${resp.status})`);
        }
        data = json && typeof json === "object" && "data" in json ? json.data : json;
      }
      clearJobCoverCaches(job.job_id);
      if (data?.job) {
        const idx = state.jobs.findIndex((j) => j.job_id === data.job.job_id);
        if (idx >= 0) state.jobs[idx] = data.job;
        else state.jobs.unshift(data.job);
      }
      revokeUploadCoverPreview();
      $("#uploadCoverDialog")?.close();
      renderGallery();
      showToast("自定义封面已上传，正在免重录极速重封装");
    } catch (err) {
      showToast(`上传封面失败：${err.message}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function requestDeleteJob(jobId) {
    const job = state.jobs.find((j) => j.job_id === (jobId || state.selectedJobId));
    if (!job) return;
    if (isActiveStatus(job.status)) {
      showToast("作品正在渲染中，请先取消渲染后再删除");
      return;
    }
    state.pendingDeleteJobId = job.job_id;
    const desc = $("#deleteJobDesc");
    if (desc) {
      desc.textContent = `确认删除「${job.title || job.job_id}」？将同时清理本地音视频与字幕文件，此操作不可撤销。`;
    }
    $("#deleteJobDialog")?.showModal();
  }

  async function confirmDeleteJob() {
    const jobId = state.pendingDeleteJobId;
    if (!jobId) return;
    const confirmBtn = $("#confirmDeleteJobBtn");
    if (confirmBtn) confirmBtn.disabled = true;
    try {
      await apiRequest("DELETE", `/api/jobs/${encodeURIComponent(jobId)}?remove_files=true`);
      $("#deleteJobDialog")?.close();
      state.pendingDeleteJobId = null;
      state.jobs = state.jobs.filter((j) => j.job_id !== jobId);
      if (state.selectedJobId === jobId) {
        state.selectedJobId = state.jobs[0]?.job_id || null;
      }
      renderGallery();
      showToast("作品已删除");
    } catch (err) {
      showToast(`删除失败：${err.message}`);
    } finally {
      if (confirmBtn) confirmBtn.disabled = false;
    }
  }

  function bindGalleryEvents() {
    $("#refreshGalleryBtn")?.addEventListener("click", async () => {
      await Promise.allSettled([loadJobs(), loadDeliveryTargets()]);
      showToast("已刷新作品画廊");
    });
    $("#galleryGoStudioBtn")?.addEventListener("click", () => switchView("studio"));
    $("#emptyGoStudioBtn")?.addEventListener("click", () => switchView("studio"));

    $$("[data-job-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.jobFilter = btn.dataset.jobFilter || "all";
        $$("[data-job-filter]").forEach((b) => {
          const on = b === btn;
          b.classList.toggle("is-active", on);
          b.setAttribute("aria-pressed", String(on));
        });
        renderGallery();
      });
    });

    $("#galleryGrid")?.addEventListener("click", (e) => {
      const selBtn = e.target.closest("[data-select-job]");
      if (selBtn) {
        state.selectedJobId = selBtn.dataset.selectJob;
        renderGallery();
        $("#galleryTheater")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return;
      }
      const rrBtn = e.target.closest("[data-rerecord-job]");
      if (rrBtn) {
        openRerecordDrawer(rrBtn.dataset.rerecordJob);
        return;
      }
      const scBtn = e.target.closest("[data-script-job]");
      if (scBtn) {
        openScriptDrawer(scBtn.dataset.scriptJob);
        return;
      }
      const delBtn = e.target.closest("[data-delete-job]");
      if (delBtn) {
        requestDeleteJob(delBtn.dataset.deleteJob);
      }
    });

    $("#openRerecordBtn")?.addEventListener("click", () => openRerecordDrawer(state.selectedJobId));
    $("#openRegenerateCoverBtn")?.addEventListener("click", () => openRegenerateCoverDialog(state.selectedJobId));
    $("#openUploadCoverBtn")?.addEventListener("click", () => openUploadCoverDialog(state.selectedJobId));
    $("#openScriptBtn")?.addEventListener("click", () => openScriptDrawer(state.selectedJobId));
    $("#deleteJobBtn")?.addEventListener("click", () => requestDeleteJob(state.selectedJobId));

    // 重绘封面与上传封面弹窗绑定
    $("#closeRegenCoverBtn")?.addEventListener("click", () => $("#regenerateCoverDialog")?.close());
    $("#cancelRegenCoverBtn")?.addEventListener("click", () => $("#regenerateCoverDialog")?.close());
    $("#regenerateCoverDialog")?.addEventListener("click", (e) => {
      if (e.target === $("#regenerateCoverDialog")) $("#regenerateCoverDialog").close();
    });
    $("#regenCoverMode")?.addEventListener("change", () => syncRegenCoverModeUi());
    $("#regenCoverForm")?.addEventListener("submit", submitRegenerateCover);

    $("#closeUploadCoverBtn")?.addEventListener("click", () => {
      revokeUploadCoverPreview();
      $("#uploadCoverDialog")?.close();
    });
    $("#cancelUploadCoverBtn")?.addEventListener("click", () => {
      revokeUploadCoverPreview();
      $("#uploadCoverDialog")?.close();
    });
    $("#uploadCoverDialog")?.addEventListener("click", (e) => {
      if (e.target === $("#uploadCoverDialog")) {
        revokeUploadCoverPreview();
        $("#uploadCoverDialog").close();
      }
    });
    $("#uploadCoverFileInput")?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      const wrap = $("#uploadCoverPreviewWrap");
      const img = $("#uploadCoverPreviewImg");
      revokeUploadCoverPreview();
      if (!f || !wrap || !img) {
        if (wrap) wrap.hidden = true;
        return;
      }
      state.uploadCoverPreviewUrl = URL.createObjectURL(f);
      img.src = state.uploadCoverPreviewUrl;
      wrap.hidden = false;
    });
    $("#uploadCoverForm")?.addEventListener("submit", submitUploadCover);

    // 删除确认弹窗绑定
    $("#closeDeleteDialogBtn")?.addEventListener("click", () => $("#deleteJobDialog")?.close());
    $("#cancelDeleteJobBtn")?.addEventListener("click", () => $("#deleteJobDialog")?.close());
    $("#deleteJobDialog")?.addEventListener("click", (e) => {
      if (e.target === $("#deleteJobDialog")) $("#deleteJobDialog").close();
    });
    $("#confirmDeleteJobBtn")?.addEventListener("click", () => confirmDeleteJob());

    // 桥接模式下的下载链接走 bridge.download / signed_media_urls / media-data
    $("#downloadMediaLink")?.addEventListener("click", (e) => {
      if (!getPluginBridge() || !state.activeDownloadMeta) return;
      e.preventDefault();
      const { job, kind, filename } = state.activeDownloadMeta;
      triggerJobDownload(job, kind, filename);
    });
    $("#downloadScriptLink")?.addEventListener("click", (e) => {
      if (!getPluginBridge() || !state.activeScriptMeta) return;
      e.preventDefault();
      const { job, kind, filename } = state.activeScriptMeta;
      triggerJobDownload(job, kind, filename);
    });

    $("#deliverTargetSelect")?.addEventListener("change", (e) => {
      const customInput = $("#deliverCustomUmoInput");
      if (customInput) {
        customInput.hidden = e.target.value !== "__custom__";
        if (!customInput.hidden) customInput.focus();
      }
    });

    $("#deliverQqBtn")?.addEventListener("click", async () => {
      const job = state.jobs.find((j) => j.job_id === state.selectedJobId);
      if (!job) return;
      const sel = $("#deliverTargetSelect");
      const customInput = $("#deliverCustomUmoInput");
      const includeMd = Boolean($("#deliverIncludeMdToggle")?.checked);
      let chosenUmo = "";
      if (sel) {
        if (sel.value === "__custom__") {
          chosenUmo = String(customInput?.value || "").trim();
        } else {
          chosenUmo = String(sel.value || "").trim();
        }
      }
      if (!chosenUmo && !job.session_umo && !state.defaultDeliveryTargetUmo) {
        if (customInput) {
          customInput.hidden = false;
          customInput.focus();
        }
        showToast("请选择或手动填写推送目标会话 UMO（例如 onebot_qq:FriendMessage:123456）");
        return;
      }
      try {
        const res = await apiRequest("POST", `/api/jobs/${encodeURIComponent(job.job_id)}/deliver`, {
          target_umo: chosenUmo || undefined,
          media_kind: job.outputs?.mp4 || job.media_urls?.mp4 ? "mp4" : "m4a",
          include_script_md: includeMd,
        });
        if (res?.fallback_gallery_only) {
          showToast(
            res?.error
              ? `聊天直传未送达（${res.error}），请在画廊在线播放或下载`
              : "聊天直传受限或暂不可用，请在画廊直接在线播放或下载"
          );
        } else {
          showToast(includeMd ? "已发送成品与双语剧本到聊天窗口" : "已发送成品到 QQ 聊天窗口");
        }
      } catch (err) {
        showToast(`发送失败：${err.message}`);
      }
    });

    $("#cancelActiveJobBtn")?.addEventListener("click", async () => {
      if (!state.activeJobId) return;
      try {
        await apiRequest("POST", `/api/jobs/${encodeURIComponent(state.activeJobId)}/cancel`, {});
        stopProgressWatchers();
        await loadJobs();
        showToast("已取消当前渲染任务");
      } catch (err) {
        showToast(`取消失败：${err.message}`);
      }
    });

    // 重录抽屉绑定
    $("#closeRerecordBtn")?.addEventListener("click", () => $("#rerecordDrawer")?.close());
    $("#cancelRerecordBtn")?.addEventListener("click", () => $("#rerecordDrawer")?.close());
    $("#rerecordDrawer")?.addEventListener("click", (e) => {
      if (e.target === $("#rerecordDrawer")) $("#rerecordDrawer").close();
    });
    $("#rerecordSegmentSelect")?.addEventListener("change", (e) => {
      populateRerecordFields(Number(e.target.value));
    });
    ["#rrElevation", "#rrPanStart", "#rrPanEnd", "#rrDistance", "#rrDistanceEnd", "#rrPause"].forEach((sel) => {
      $(sel)?.addEventListener("input", syncRerecordReadouts);
    });
    $("#rerecordForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!rerecordJobRef) return;
      const submitBtn = $("#submitRerecordBtn");
      if (submitBtn?.disabled) return;
      if (submitBtn) submitBtn.disabled = true;
      const idx = Number($("#rerecordSegmentSelect").value) || 0;
      const payload = {
        text_spoken: $("#rrTextSpoken").value.trim(),
        text_subtitle_primary: $("#rrSubPrimary").value.trim(),
        text_subtitle_secondary: $("#rrSubSecondary").value.trim(),
        voice_style: $("#rrVoiceStyle")?.value || "whisper",
        elevation_deg: Number($("#rrElevation")?.value ?? 0),
        pan_start_deg: Number($("#rrPanStart").value),
        pan_end_deg: Number($("#rrPanEnd").value),
        distance_m: Number($("#rrDistance").value),
        distance_end_m: Number($("#rrDistanceEnd")?.value ?? $("#rrDistance").value),
        pause_after_sec: Number($("#rrPause").value),
        force_new_take: $("#rrForceNewTake").checked,
      };
      try {
        const res = await apiRequest(
          "POST",
          `/api/jobs/${encodeURIComponent(rerecordJobRef.job_id)}/segments/${idx}/rerecord`,
          payload
        );
        $("#rerecordDrawer")?.close();
        if (res?.job) upsertJobFromUpdate(res.job);
        await loadJobs();
        showToast(`第 ${idx + 1} 句微调已提交，未改动片段自动复用缓存`);
      } catch (err) {
        showToast(`重录提交失败：${err.message}`);
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });

    // 剧本抽屉绑定
    $("#closeScriptBtn")?.addEventListener("click", () => $("#scriptDrawer")?.close());
    $("#scriptDrawer")?.addEventListener("click", (e) => {
      if (e.target === $("#scriptDrawer")) $("#scriptDrawer").close();
    });
    $("#copyScriptBtn")?.addEventListener("click", async () => {
      const text = $("#scriptPreviewBox")?.textContent || "";
      try {
        await navigator.clipboard.writeText(text);
        showToast("已复制完整双语剧本");
      } catch (_) {
        showToast("浏览器限制剪贴板访问，可点击下载 .md 文件");
      }
    });
  }

  // ==========================================================================
  // 7. 视图 2：快捷创作与预设 + 可视化分镜编辑器
  // ==========================================================================
  const PRESET_ICONS = {
    sleep_whisper: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>`,
    rainy_fireplace: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22c4.4 0 7-3 7-7 0-3.3-2.1-6.2-5-8.5-.4 2.2-1.8 3.6-3.2 4.3C10.9 8.4 10 6.5 9.2 5 6.8 7.5 5 11.1 5 15c0 4 2.6 7 7 7z"/></svg>`,
    heartbeat_hug: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19.5 12.6 12 20l-7.5-7.4a5 5 0 0 1 7.1-7.1l.4.4.4-.4a5 5 0 0 1 7.1 7.1z"/><path d="M7 12h2.2l1.3-2.5 2 5 1.3-2.5H17"/></svg>`,
    morning_soft: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1"/></svg>`,
  };

  function renderPresets() {
    const grid = $("#presetGrid");
    if (!grid) return;
    grid.innerHTML = state.presets.map((p) => {
      const active = p.preset_id === state.studio.presetId;
      const hb = p.soundscape?.heartbeat > 0 ? `${Math.round(p.soundscape.heartbeat_bpm || 52)} BPM 心跳` : `环境 ${Math.round(p.soundscape?.ambient_mix_percent ?? 32)}%`;
      return `
        <button type="button" class="preset-card ${active ? "is-selected" : ""}" id="preset-${esc(p.preset_id)}" data-preset-id="${esc(p.preset_id)}" aria-pressed="${active}">
          <div class="preset-card-top">
            <span class="preset-emblem" aria-hidden="true">${PRESET_ICONS[p.preset_id] || PRESET_ICONS.sleep_whisper}</span>
            <span class="pill ${active ? "pill-accent" : "pill-neutral"}">${active ? "当前配方" : `${p.default_duration_min} 分钟`}</span>
          </div>
          <div>
            <h3>${esc(p.name_zh)}</h3>
            <p class="preset-tagline">${esc(p.tagline_zh)}</p>
          </div>
          <p class="preset-desc">${esc(p.description_zh)}</p>
          <div class="preset-chips">
            <span class="pill pill-neutral mono-stat">${Number(p.default_distance_m).toFixed(2)}m 贴耳</span>
            <span class="pill pill-neutral">${esc(hb)}</span>
          </div>
        </button>
      `;
    }).join("");

    // 同步更新声景混音台里的快捷配方按钮
    const mixerChips = $("#mixerPresetChips");
    if (mixerChips) {
      mixerChips.innerHTML = state.presets.map((p) => `
        <button type="button" class="mixer-preset-chip" data-load-soundscape="${esc(p.preset_id)}">载入：${esc(p.name_zh)}</button>
      `).join("");
    }
  }

  function syncMixerBinauralSliders(binauralObj) {
    const src = binauralObj || {};
    const panW = Number(src.pan_width_scale ?? 1.0);
    const warmth = Number(src.proximity_warmth_db ?? 3.0);
    const deess = Number(src.deesser_strength ?? 0.55);
    const panEl = $("#mixerPanWidth");
    const warmthEl = $("#mixerWarmth");
    const deessEl = $("#mixerDeesser");
    if (panEl && Number.isFinite(panW)) {
      panEl.value = String(panW);
      const out = $("#mixerPanWidthVal");
      if (out) out.textContent = `${panW.toFixed(2)}×`;
    }
    if (warmthEl && Number.isFinite(warmth)) {
      warmthEl.value = String(warmth);
      const out = $("#mixerWarmthVal");
      if (out) out.textContent = `${warmth.toFixed(1)} dB`;
    }
    if (deessEl && Number.isFinite(deess)) {
      deessEl.value = String(deess);
      const out = $("#mixerDeesserVal");
      if (out) out.textContent = deess.toFixed(2);
    }
  }

  function isCustomizedFromSchemaDefault(secId, key, val) {
    const defVal = SSOT.defaultConfig?.[secId]?.[key];
    if (defVal === undefined) return true;
    if (typeof defVal === "number") {
      return Math.abs(Number(val) - defVal) > 1e-6;
    }
    return val !== defVal;
  }

  function selectPreset(presetId, { loadSegments = true, toast = true } = {}) {
    const preset = state.presets.find((p) => p.preset_id === presetId);
    if (!preset) return;
    state.studio.presetId = preset.preset_id;
    const prefix = state.config.general?.auto_title_prefix || "「星光耳语」";
    const titleEl = $("#studioTitleInput");
    if (titleEl) titleEl.value = `${prefix}${preset.name_zh}`;
    const durEl = $("#studioDurationInput");
    if (durEl) durEl.value = String(preset.default_duration_min || 12);

    // 同步混音台、双耳推子与距离预览，重置手动覆盖标记使后端保留预设声学/视觉配方
    state.mixer = cloneDeep(preset.soundscape);
    state.mixerTouched = false;
    state.mixerBinauralTouched = false;
    syncMixerBinauralSliders(preset.binaural);
    setPannerPosition(state.panner.azimuthDeg, preset.default_distance_m || 0.28);
    renderSoundscapeFaders();

    if (loadSegments && Array.isArray(preset.sample_segments) && preset.sample_segments.length) {
      state.studio.segments = cloneDeep(preset.sample_segments);
      renderStoryboard();
    }
    renderPresets();
    if (toast) showToast(`已载入「${preset.name_zh}」声学配方与示范分镜`);
  }

  function estimateStoryboardSec() {
    let total = 0;
    for (const seg of state.studio.segments) {
      const chars = (seg.text_spoken || "").trim().length;
      const speechSec = Math.max(2.2, chars * 0.28);
      total += speechSec + Math.max(0, Number(seg.pause_after_sec) || 0);
    }
    return total;
  }

  function updateStudioEstimate() {
    const pill = $("#studioEstimatePill");
    if (!pill) return;
    const secs = estimateStoryboardSec();
    pill.textContent = `预计约 ${formatDurationSec(secs)} · ${state.studio.segments.length} 句分镜`;
  }

  const VOICE_STYLE_OPTIONS = [
    { value: "normal", label: "正常轻声 (normal)" },
    { value: "whisper", label: "贴耳耳语 (whisper)" },
    { value: "soft_breath", label: "气声吐息 (soft_breath)" },
    { value: "tender_talk", label: "温柔低语 (tender_talk)" },
  ];

  const DELIVERY_CUE_CHIPS = [
    { id: "sigh", label: "轻叹 sigh" },
    { id: "exhale", label: "缓吐气 exhale" },
    { id: "soft", label: "轻柔 soft" },
    { id: "slow", label: "放缓 slow" },
  ];

  function renderStoryboard() {
    const list = $("#storyboardList");
    if (!list) return;
    list.innerHTML = state.studio.segments.map((seg, idx) => {
      const startPct = ((Number(seg.pan_start_deg || 0) + 90) / 180) * 100;
      const endPct = ((Number(seg.pan_end_deg || 0) + 90) / 180) * 100;
      const leftPct = Math.min(startPct, endPct);
      const widthPct = Math.max(4, Math.abs(endPct - startPct));
      const voiceStyle = seg.voice_style || (seg.emotion === "whisper" ? "whisper" : "normal");
      const cues = Array.isArray(seg.delivery_cues) ? seg.delivery_cues : [];
      const distEnd = Number(seg.distance_end_m ?? seg.distance_m ?? 0.28);
      const elev = Number(seg.elevation_deg ?? 0);
      return `
        <div class="segment-card" data-seg-idx="${idx}">
          <div class="segment-card-head">
            <div class="segment-index-badge">
              <span class="pill pill-accent mono-stat">#${idx + 1}</span>
              <span class="mono-stat">${seg.pan_start_deg}° → ${seg.pan_end_deg}° · ${Number(seg.distance_m).toFixed(2)}m→${distEnd.toFixed(2)}m · 仰角 ${elev > 0 ? "+" : ""}${elev}°</span>
            </div>
            <div class="segment-controls">
              <button type="button" class="btn btn-ghost btn-sm" data-seg-move="-1" data-seg-idx="${idx}" ${idx === 0 ? "disabled" : ""}>上移</button>
              <button type="button" class="btn btn-ghost btn-sm" data-seg-move="1" data-seg-idx="${idx}" ${idx === state.studio.segments.length - 1 ? "disabled" : ""}>下移</button>
              <button type="button" class="btn btn-danger btn-sm" data-seg-del="${idx}" ${state.studio.segments.length <= 1 ? "disabled" : ""}>删除</button>
            </div>
          </div>

          <div class="segment-text-grid">
            <label class="field-box">
              <span class="field-label">朗读配音台词</span>
              <input type="text" data-seg-field="text_spoken" data-seg-idx="${idx}" value="${esc(seg.text_spoken || "")}" placeholder="输入耳语朗读台词…">
            </label>
            <label class="field-box">
              <span class="field-label">副字幕 / 中文译文</span>
              <input type="text" data-seg-field="text_subtitle_secondary" data-seg-idx="${idx}" value="${esc(seg.text_subtitle_secondary || "")}" placeholder="可选双语译文字幕…">
            </label>
          </div>

          <div class="segment-director-row">
            <label class="field-box">
              <span class="field-label">演绎风格 (voice_style)</span>
              <select data-seg-field="voice_style" data-seg-idx="${idx}">
                ${VOICE_STYLE_OPTIONS.map((opt) => `<option value="${esc(opt.value)}" ${voiceStyle === opt.value ? "selected" : ""}>${esc(opt.label)}</option>`).join("")}
              </select>
            </label>

            <div class="field-box">
              <span class="field-label">呼吸与语气提示 (delivery_cues)</span>
              <div class="cue-chips-group">
                ${DELIVERY_CUE_CHIPS.map((c) => {
                  const active = cues.includes(c.id);
                  return `<button type="button" class="cue-chip ${active ? "is-active" : ""}" data-seg-cue="${esc(c.id)}" data-seg-idx="${idx}" aria-pressed="${active}">${esc(c.label)}</button>`;
                }).join("")}
              </div>
            </div>

            <label class="field-box">
              <span class="field-label">终点贴近/远离 <strong class="mono-stat">${distEnd.toFixed(2)}m</strong></span>
              <input type="range" min="0.15" max="1.50" step="0.02" data-seg-field="distance_end_m" data-seg-idx="${idx}" value="${distEnd}">
            </label>

            <label class="field-box">
              <span class="field-label">垂直仰角 <strong class="mono-stat">${elev > 0 ? "+" : ""}${elev}°</strong></span>
              <input type="range" min="-45" max="45" step="5" data-seg-field="elevation_deg" data-seg-idx="${idx}" value="${elev}">
            </label>
          </div>

          <div class="segment-spatial-row">
            <label class="field-box">
              <span class="field-label">起始耳位 <strong class="mono-stat">${seg.pan_start_deg}°</strong></span>
              <input type="range" min="-90" max="90" step="5" data-seg-field="pan_start_deg" data-seg-idx="${idx}" value="${seg.pan_start_deg ?? 0}">
            </label>
            <label class="field-box">
              <span class="field-label">结束耳位 <strong class="mono-stat">${seg.pan_end_deg}°</strong></span>
              <input type="range" min="-90" max="90" step="5" data-seg-field="pan_end_deg" data-seg-idx="${idx}" value="${seg.pan_end_deg ?? 0}">
            </label>
            <label class="field-box">
              <span class="field-label">起始距离 <strong class="mono-stat">${Number(seg.distance_m ?? 0.28).toFixed(2)}m</strong></span>
              <input type="range" min="0.15" max="1.50" step="0.02" data-seg-field="distance_m" data-seg-idx="${idx}" value="${seg.distance_m ?? 0.28}">
            </label>
            <label class="field-box">
              <span class="field-label">句后停顿 <strong class="mono-stat">${Number(seg.pause_after_sec ?? 1.4).toFixed(1)}s</strong></span>
              <input type="number" min="0" step="0.1" data-seg-field="pause_after_sec" data-seg-idx="${idx}" value="${seg.pause_after_sec ?? 1.4}">
            </label>
          </div>

          <div class="pan-visual-bar" aria-hidden="true">
            <div class="pan-visual-span" style="left:${leftPct}%;width:${widthPct}%;"></div>
          </div>
        </div>
      `;
    }).join("");
    updateStudioEstimate();
    renderDirectorComposer();
  }

  function readyAudioAssets() {
    return (state.assets || []).filter((a) => a.kind !== "hrtf" && a.ready);
  }

  function renderDirectorComposer() {
    const layersEl = $("#audioLayersList");
    const cuesEl = $("#foleyCuesList");
    const countPill = $("#directorComposerCount");
    const layers = state.studio.audio_layers || [];
    const cues = state.studio.foley_cues || [];
    const readyList = readyAudioAssets();

    if (countPill) countPill.textContent = `${layers.length} 声景层 · ${cues.length} 触发音`;

    const buildAssetOptions = (selectedId) => {
      const opts = [`<option value="">（请选择本地/CC0 素材）</option>`];
      for (const a of readyList) {
        opts.push(`<option value="${esc(a.asset_id)}" ${a.asset_id === selectedId ? "selected" : ""}>${esc(a.title_zh)} [${esc(a.spatial_mode)}]</option>`);
      }
      return opts.join("");
    };

    if (layersEl) {
      if (!layers.length) {
        layersEl.innerHTML = `<p class="composer-empty">尚未挂载额外声景层（渲染时将自动按预设偏好使用真实 CC0 或程序化底床）。</p>`;
      } else {
        layersEl.innerHTML = layers.map((layer, idx) => `
          <div class="composer-row-card" data-layer-idx="${idx}">
            <div class="composer-row-grid">
              <label class="field-box">
                <span class="field-label">来源类型</span>
                <select data-layer-field="source" data-layer-idx="${idx}">
                  <option value="asset" ${layer.source === "asset" ? "selected" : ""}>声源库素材 (asset)</option>
                  <option value="ai" ${layer.source === "ai" ? "selected" : ""}>AI 声景提示词 (ai)</option>
                </select>
              </label>
              ${layer.source === "ai" ? `
                <label class="field-box">
                  <span class="field-label">AI 声景提示词</span>
                  <input type="text" data-layer-field="prompt" data-layer-idx="${idx}" value="${esc(layer.prompt || "")}" placeholder="如：冬夜细雪与温暖壁炉">
                </label>
              ` : `
                <label class="field-box">
                  <span class="field-label">选择声源素材</span>
                  <select data-layer-field="asset_id" data-layer-idx="${idx}">${buildAssetOptions(layer.asset_id)}</select>
                </label>
              `}
              <label class="field-box">
                <span class="field-label">空间模式</span>
                <select data-layer-field="spatial_mode" data-layer-idx="${idx}">
                  <option value="stereo_bed" ${layer.spatial_mode === "stereo_bed" ? "selected" : ""}>立体声底床 (stereo_bed)</option>
                  <option value="passthrough_binaural" ${layer.spatial_mode === "passthrough_binaural" ? "selected" : ""}>原生双耳直通 (passthrough_binaural)</option>
                  <option value="hrtf_mono" ${layer.spatial_mode === "hrtf_mono" ? "selected" : ""}>3D 人头麦空间化 (hrtf_mono)</option>
                </select>
              </label>
              <label class="field-box">
                <span class="field-label">层音量 <strong class="mono-stat">${Number(layer.volume_db ?? -16).toFixed(0)} dB</strong></span>
                <input type="range" min="-32" max="0" step="1" data-layer-field="volume_db" data-layer-idx="${idx}" value="${layer.volume_db ?? -16}">
              </label>
            </div>
            <div class="composer-row-foot">
              <label class="inline-check">
                <input type="checkbox" data-layer-field="mirror_ears" data-layer-idx="${idx}" ${layer.mirror_ears ? "checked" : ""}>
                <span>左右耳翻转 (mirror_ears)</span>
              </label>
              <button type="button" class="btn btn-danger btn-sm" data-layer-del="${idx}">移除此层</button>
            </div>
          </div>
        `).join("");
      }
    }

    if (cuesEl) {
      if (!cues.length) {
        cuesEl.innerHTML = `<p class="composer-empty">尚未编排定点 3D 触发音，点击下方或操作栏中的「+ 添加 3D 触发音」或从「声源库」一键加入。</p>`;
      } else {
        const segCount = Math.max(1, state.studio.segments.length);
        cuesEl.innerHTML = cues.map((cue, idx) => `
          <div class="composer-row-card" data-cue-idx="${idx}">
            <div class="composer-row-grid">
              <label class="field-box">
                <span class="field-label">触发音素材</span>
                <select data-cue-field="asset_id" data-cue-idx="${idx}">${buildAssetOptions(cue.asset_id)}</select>
              </label>
              <label class="field-box">
                <span class="field-label">锚定分镜句</span>
                <select data-cue-field="anchor_segment_index" data-cue-idx="${idx}">
                  ${Array.from({ length: segCount }, (_, si) => `<option value="${si}" ${Number(cue.anchor_segment_index) === si ? "selected" : ""}>第 ${si + 1} 句</option>`).join("")}
                </select>
              </label>
              <label class="field-box">
                <span class="field-label">触发时机</span>
                <select data-cue-field="anchor_phase" data-cue-idx="${idx}">
                  <option value="before" ${cue.anchor_phase === "before" ? "selected" : ""}>句前 (before)</option>
                  <option value="during" ${cue.anchor_phase === "during" ? "selected" : ""}>句中伴随 (during)</option>
                  <option value="after_pause" ${cue.anchor_phase === "after_pause" ? "selected" : ""}>句后停顿 (after_pause)</option>
                  <option value="span_segments" ${cue.anchor_phase === "span_segments" ? "selected" : ""}>跨句延续 (span_segments)</option>
                </select>
              </label>
              <label class="field-box">
                <span class="field-label">耳位扫动 <strong class="mono-stat">${cue.pan_start_deg ?? -60}°→${cue.pan_end_deg ?? -60}°</strong></span>
                <div class="input-with-unit">
                  <input type="number" min="-90" max="90" step="5" data-cue-field="pan_start_deg" data-cue-idx="${idx}" value="${cue.pan_start_deg ?? -60}" aria-label="触发音起始耳位">
                  <input type="number" min="-90" max="90" step="5" data-cue-field="pan_end_deg" data-cue-idx="${idx}" value="${cue.pan_end_deg ?? -60}" aria-label="触发音结束耳位">
                </div>
              </label>
            </div>
            <div class="composer-row-foot">
              <label class="inline-check">
                <input type="checkbox" data-cue-field="mirror_ears" data-cue-idx="${idx}" ${cue.mirror_ears ? "checked" : ""}>
                <span>左右耳翻转 (mirror_ears)</span>
              </label>
              <button type="button" class="btn btn-danger btn-sm" data-cue-del="${idx}">移除触发音</button>
            </div>
          </div>
        `).join("");
      }
    }
  }

  function renderRecipesBar() {
    const list = $("#recipesList");
    if (!list) return;
    if (!state.recipes.length) {
      list.innerHTML = `<span class="setting-bounds-note">暂未保存个人配方，点击下方或操作栏中的「保存当前配方」即可收藏当前编排。</span>`;
      return;
    }
    list.innerHTML = state.recipes.map((r) => {
      const rid = r.recipe_id || r.id || "";
      return `
        <div class="recipe-pill-item" data-recipe-id="${esc(rid)}">
          <button type="button" class="recipe-load-btn" data-load-recipe="${esc(rid)}">${esc(r.name || "未命名配方")}</button>
          <button type="button" class="recipe-del-btn" data-delete-recipe="${esc(rid)}" aria-label="删除配方 ${esc(r.name || "")}">×</button>
        </div>
      `;
    }).join("");
  }

  function applyRecipeObject(recipe) {
    if (!recipe || typeof recipe !== "object") return;
    const data = recipe.payload && typeof recipe.payload === "object" ? recipe.payload : recipe;
    const presetId = recipe.preset_id || data.preset_id || "";
    if (presetId && state.presets.some((p) => p.preset_id === presetId)) {
      selectPreset(presetId, { loadSegments: false, toast: false });
    }
    const sc = data.soundscape && typeof data.soundscape === "object" ? data.soundscape : recipe.soundscape;
    if (sc && typeof sc === "object") {
      state.mixer = { ...state.mixer, ...cloneDeep(sc) };
      state.mixerTouched = true;
      renderSoundscapeFaders();
      syncSpatialAcousticsDom();
    }
    const bin = data.binaural && typeof data.binaural === "object" ? data.binaural : recipe.binaural;
    if (bin && typeof bin === "object") {
      syncMixerBinauralSliders(bin);
      if (bin.default_elevation_deg !== undefined && Number.isFinite(Number(bin.default_elevation_deg))) {
        setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM, Number(bin.default_elevation_deg));
      }
    }
    const layers = Array.isArray(data.audio_layers) ? data.audio_layers : recipe.audio_layers;
    if (Array.isArray(layers)) {
      state.studio.audio_layers = cloneDeep(layers);
    }
    const cues = Array.isArray(data.foley_cues) ? data.foley_cues : recipe.foley_cues;
    if (Array.isArray(cues)) {
      state.studio.foley_cues = cloneDeep(cues);
    }
    const segs = Array.isArray(data.segments) ? data.segments : recipe.segments;
    if (Array.isArray(segs) && segs.length) {
      state.studio.segments = cloneDeep(segs);
    }
    renderStoryboard();
    renderDirectorComposer();
    showToast(`已载入配方「${recipe.name || "自定义配方"}」`);
  }

  function buildCurrentRecipePayload(name, description = "") {
    return {
      name: String(name || "").trim() || "我的自定义 ASMR 配方",
      description: String(description || "").trim(),
      preset_id: state.studio.presetId,
      soundscape: cloneDeep(state.mixer),
      binaural: {
        pan_width_scale: Number($("#mixerPanWidth")?.value ?? 1.0),
        proximity_warmth_db: Number($("#mixerWarmth")?.value ?? 3.0),
        deesser_strength: Number($("#mixerDeesser")?.value ?? 0.55),
        default_elevation_deg: state.panner.elevationDeg,
      },
      audio_layers: cloneDeep(state.studio.audio_layers || []),
      foley_cues: cloneDeep(state.studio.foley_cues || []),
      segments: cloneDeep(state.studio.segments || []),
    };
  }

  async function loadRecipes() {
    try {
      const data = await apiRequest("GET", "/api/recipes");
      state.recipes = Array.isArray(data?.recipes) ? data.recipes : [];
    } catch (_) {
      state.recipes = [];
    }
    renderRecipesBar();
  }

  function bindStudioEvents() {
    $("#presetGrid")?.addEventListener("click", (e) => {
      const card = e.target.closest("[data-preset-id]");
      if (card) selectPreset(card.dataset.presetId, { loadSegments: true, toast: true });
    });

    $("#loadPresetSegmentsBtn")?.addEventListener("click", () => {
      selectPreset(state.studio.presetId, { loadSegments: true, toast: true });
    });

    $("#goSpatialFromStudioBtn")?.addEventListener("click", () => switchView("spatial"));
    $("#goAssetsFromStudioBtn")?.addEventListener("click", () => switchView("assets"));

    // 我的配方：保存 / 载入 / 删除 / JSON 导入导出
    $("#saveRecipeBtn")?.addEventListener("click", () => {
      const inp = $("#recipeNameInput");
      if (inp) inp.value = ($("#studioTitleInput")?.value || "").trim() || "我的夜色配方";
      const desc = $("#recipeDescInput");
      if (desc) desc.value = "";
      $("#saveRecipeDialog")?.showModal();
    });
    $("#closeSaveRecipeBtn")?.addEventListener("click", () => $("#saveRecipeDialog")?.close());
    $("#cancelSaveRecipeBtn")?.addEventListener("click", () => $("#saveRecipeDialog")?.close());
    $("#saveRecipeForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = ($("#recipeNameInput")?.value || "").trim();
      if (!name) return;
      const payload = buildCurrentRecipePayload(name, $("#recipeDescInput")?.value || "");
      try {
        const res = await apiRequest("POST", "/api/recipes", payload);
        const created = res?.recipe || { ...payload, recipe_id: `recipe_${Date.now().toString(36)}` };
        state.recipes.unshift(created);
        renderRecipesBar();
        $("#saveRecipeDialog")?.close();
        showToast(`已保存配方「${created.name}」`);
      } catch (err) {
        showToast(`保存配方失败：${err.message}`);
      }
    });

    $("#recipesList")?.addEventListener("click", async (e) => {
      const loadBtn = e.target.closest("[data-load-recipe]");
      if (loadBtn) {
        const rid = loadBtn.dataset.loadRecipe;
        const found = state.recipes.find((r) => (r.recipe_id || r.id) === rid);
        if (found) applyRecipeObject(found);
        return;
      }
      const delBtn = e.target.closest("[data-delete-recipe]");
      if (delBtn) {
        const rid = delBtn.dataset.deleteRecipe;
        try {
          await apiRequest("POST", `/api/recipes/${encodeURIComponent(rid)}/delete`, {});
          state.recipes = state.recipes.filter((r) => (r.recipe_id || r.id) !== rid);
          renderRecipesBar();
          showToast("配方已删除");
        } catch (err) {
          showToast(`删除配方失败：${err.message}`);
        }
      }
    });

    $("#exportRecipeBtn")?.addEventListener("click", async () => {
      const payload = buildCurrentRecipePayload(($("#studioTitleInput")?.value || "").trim() || "asmr_recipe");
      const text = JSON.stringify(payload, null, 2);
      try {
        await navigator.clipboard.writeText(text);
        showToast("已复制当前配方 JSON 到剪贴板");
      } catch (_) {
        const blob = new Blob([text], { type: "application/json;charset=utf-8" });
        const u = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = u;
        a.download = "asmr-recipe.json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(u), 500);
        showToast("已导出配方 JSON 文件");
      }
    });

    $("#importRecipeBtn")?.addEventListener("click", () => {
      const ta = $("#importRecipeTextarea");
      if (ta) ta.value = "";
      $("#importRecipeDialog")?.showModal();
    });
    $("#closeImportRecipeBtn")?.addEventListener("click", () => $("#importRecipeDialog")?.close());
    $("#cancelImportRecipeBtn")?.addEventListener("click", () => $("#importRecipeDialog")?.close());
    $("#importRecipeForm")?.addEventListener("submit", (e) => {
      e.preventDefault();
      try {
        const parsed = JSON.parse($("#importRecipeTextarea")?.value || "{}");
        applyRecipeObject(parsed);
        $("#importRecipeDialog")?.close();
      } catch (_) {
        showToast("JSON 格式无效，请检查后重试");
      }
    });

    // 自定义声景层 & 锚定 3D 触发音编排器
    $("#addAudioLayerBtn")?.addEventListener("click", () => {
      const firstAsset = readyAudioAssets()[0];
      state.studio.audio_layers.push({
        source: "asset",
        asset_id: firstAsset ? firstAsset.asset_id : "",
        prompt: "",
        volume_db: -16,
        spatial_mode: firstAsset?.spatial_mode || "stereo_bed",
        pan_deg: 0,
        distance_m: 0.6,
        mirror_ears: Boolean(firstAsset?.default_mirror_ears),
      });
      renderDirectorComposer();
    });

    $("#addFoleyCueBtn")?.addEventListener("click", () => {
      const firstAsset = readyAudioAssets()[0];
      state.studio.foley_cues.push({
        source: "asset",
        asset_id: firstAsset ? firstAsset.asset_id : "",
        prompt: "",
        category: firstAsset?.category || "foley",
        anchor_segment_index: 0,
        anchor_phase: "during",
        pan_start_deg: -60,
        pan_end_deg: -60,
        distance_start_m: 0.22,
        distance_end_m: 0.22,
        spatial_mode: firstAsset?.spatial_mode || "hrtf_mono",
        mirror_ears: Boolean(firstAsset?.default_mirror_ears),
        gain_db: -6,
      });
      renderDirectorComposer();
    });

    $("#audioLayersList")?.addEventListener("click", (e) => {
      const del = e.target.closest("[data-layer-del]");
      if (del) {
        state.studio.audio_layers.splice(Number(del.dataset.layerDel), 1);
        renderDirectorComposer();
      }
    });
    $("#audioLayersList")?.addEventListener("change", (e) => {
      const el = e.target.closest("[data-layer-field]");
      if (!el) return;
      const layer = state.studio.audio_layers[Number(el.dataset.layerIdx)];
      if (!layer) return;
      const f = el.dataset.layerField;
      if (f === "mirror_ears") layer[f] = Boolean(el.checked);
      else if (f === "volume_db") layer[f] = Number(el.value);
      else layer[f] = el.value;
      if (f === "asset_id") {
        const found = readyAudioAssets().find((a) => a.asset_id === el.value);
        if (found) {
          layer.spatial_mode = found.spatial_mode;
          layer.mirror_ears = Boolean(found.default_mirror_ears);
        }
      }
      renderDirectorComposer();
    });
    $("#audioLayersList")?.addEventListener("input", (e) => {
      const el = e.target.closest("[data-layer-field]");
      if (!el) return;
      const layer = state.studio.audio_layers[Number(el.dataset.layerIdx)];
      if (!layer) return;
      const f = el.dataset.layerField;
      if (f === "prompt") layer.prompt = el.value;
      if (f === "volume_db") {
        layer.volume_db = Number(el.value);
        const st = el.closest(".field-box")?.querySelector("strong");
        if (st) st.textContent = `${layer.volume_db.toFixed(0)} dB`;
      }
    });

    $("#foleyCuesList")?.addEventListener("click", (e) => {
      const del = e.target.closest("[data-cue-del]");
      if (del) {
        state.studio.foley_cues.splice(Number(del.dataset.cueDel), 1);
        renderDirectorComposer();
      }
    });
    $("#foleyCuesList")?.addEventListener("change", (e) => {
      const el = e.target.closest("[data-cue-field]");
      if (!el) return;
      const cue = state.studio.foley_cues[Number(el.dataset.cueIdx)];
      if (!cue) return;
      const f = el.dataset.cueField;
      if (f === "mirror_ears") cue[f] = Boolean(el.checked);
      else if (["anchor_segment_index", "pan_start_deg", "pan_end_deg"].includes(f)) cue[f] = Number(el.value);
      else cue[f] = el.value;
      if (f === "asset_id") {
        const found = readyAudioAssets().find((a) => a.asset_id === el.value);
        if (found) {
          cue.spatial_mode = found.spatial_mode;
          cue.category = found.category;
          cue.mirror_ears = Boolean(found.default_mirror_ears);
        }
      }
      renderDirectorComposer();
    });

    $("#addSegmentBtn")?.addEventListener("click", () => {
      const nextIdx = state.studio.segments.length;
      const even = nextIdx % 2 === 0;
      const dist = Number(state.panner.distanceM.toFixed(2));
      state.studio.segments.push({
        index: nextIdx,
        text_spoken: even ? "もう少しだけ、このままそばにいるよ。" : "大丈夫、安心してゆっくり休んでね。",
        text_subtitle_primary: even ? "もう少しだけ、このままそばにいるよ。" : "大丈夫、安心してゆっくり休んでね。",
        text_subtitle_secondary: even ? "再多陪在你身边一会儿哦。" : "没关系的，安心慢慢休息吧。",
        pause_after_sec: 1.6,
        pan_start_deg: even ? -45 : 45,
        pan_end_deg: even ? 20 : -20,
        distance_m: dist,
        distance_end_m: dist,
        elevation_deg: 0,
        voice_style: "whisper",
        delivery_cues: ["soft"],
        emotion: "whisper",
        whisper_hint: "gentle close whisper",
        voice_gain_db: 0,
      });
      renderStoryboard();
      showToast(`已新增第 ${nextIdx + 1} 句分镜`);
    });

    $("#storyboardList")?.addEventListener("click", (e) => {
      const cueChip = e.target.closest("[data-seg-cue]");
      if (cueChip) {
        const idx = Number(cueChip.dataset.segIdx);
        const cueId = cueChip.dataset.segCue;
        const seg = state.studio.segments[idx];
        if (!seg) return;
        if (!Array.isArray(seg.delivery_cues)) seg.delivery_cues = [];
        const pos = seg.delivery_cues.indexOf(cueId);
        if (pos >= 0) seg.delivery_cues.splice(pos, 1);
        else seg.delivery_cues.push(cueId);
        const active = seg.delivery_cues.includes(cueId);
        cueChip.classList.toggle("is-active", active);
        cueChip.setAttribute("aria-pressed", String(active));
        return;
      }
      const moveBtn = e.target.closest("[data-seg-move]");
      if (moveBtn) {
        const idx = Number(moveBtn.dataset.segIdx);
        const delta = Number(moveBtn.dataset.segMove);
        const target = idx + delta;
        if (target >= 0 && target < state.studio.segments.length) {
          const [item] = state.studio.segments.splice(idx, 1);
          state.studio.segments.splice(target, 0, item);
          state.studio.segments.forEach((s, i) => { s.index = i; });
          renderStoryboard();
        }
        return;
      }
      const delBtn = e.target.closest("[data-seg-del]");
      if (delBtn && state.studio.segments.length > 1) {
        const idx = Number(delBtn.dataset.segDel);
        state.studio.segments.splice(idx, 1);
        state.studio.segments.forEach((s, i) => { s.index = i; });
        renderStoryboard();
      }
    });

    $("#storyboardList")?.addEventListener("change", (e) => {
      const sel = e.target.closest("select[data-seg-field]");
      if (!sel) return;
      const seg = state.studio.segments[Number(sel.dataset.segIdx)];
      if (!seg) return;
      seg[sel.dataset.segField] = sel.value;
    });

    $("#storyboardList")?.addEventListener("input", (e) => {
      const el = e.target.closest("[data-seg-field]");
      if (!el || el.tagName === "SELECT") return;
      const idx = Number(el.dataset.segIdx);
      const field = el.dataset.segField;
      const seg = state.studio.segments[idx];
      if (!seg) return;

      if (field === "text_spoken") {
        seg.text_spoken = el.value;
        seg.text_subtitle_primary = el.value;
        updateStudioEstimate();
      } else if (field === "text_subtitle_secondary") {
        seg.text_subtitle_secondary = el.value;
      } else {
        const parsedNum = Number(el.value);
        seg[field] =
          field === "pause_after_sec"
            ? (Number.isFinite(parsedNum) && parsedNum >= 0 ? parsedNum : 0)
            : parsedNum;
        // 轻量就地更新读数与轨条，避免重绘破坏拖拽焦点
        const card = el.closest(".segment-card");
        const labelStrong = el.closest(".field-box")?.querySelector("strong");
        if (labelStrong) {
          if (field === "distance_m" || field === "distance_end_m") labelStrong.textContent = `${seg[field].toFixed(2)}m`;
          else if (field === "pause_after_sec") labelStrong.textContent = `${seg.pause_after_sec.toFixed(1)}s`;
          else if (field === "elevation_deg") labelStrong.textContent = `${seg.elevation_deg > 0 ? "+" : ""}${seg.elevation_deg}°`;
          else labelStrong.textContent = `${seg[field]}°`;
        }
        const badgeText = card?.querySelector(".segment-index-badge .mono-stat:last-child");
        const distEnd = Number(seg.distance_end_m ?? seg.distance_m ?? 0.28);
        const elev = Number(seg.elevation_deg ?? 0);
        if (badgeText) badgeText.textContent = `${seg.pan_start_deg}° → ${seg.pan_end_deg}° · ${Number(seg.distance_m).toFixed(2)}m→${distEnd.toFixed(2)}m · 仰角 ${elev > 0 ? "+" : ""}${elev}°`;
        const bar = card?.querySelector(".pan-visual-span");
        if (bar) {
          const s = ((seg.pan_start_deg + 90) / 180) * 100;
          const t = ((seg.pan_end_deg + 90) / 180) * 100;
          bar.style.left = `${Math.min(s, t)}%`;
          bar.style.width = `${Math.max(4, Math.abs(t - s))}%`;
        }
        updateStudioEstimate();
      }
    });

    $("#startRenderBtn")?.addEventListener("click", async () => {
      const title = ($("#studioTitleInput")?.value || "").trim() || "「星光耳语」自定义作品";
      const validSegments = state.studio.segments
        .map((s, idx) => ({
          ...s,
          index: idx,
          text_spoken: String(s.text_spoken || "").trim(),
          text_subtitle_primary: String(s.text_subtitle_primary || s.text_spoken || "").trim(),
          text_subtitle_secondary: String(s.text_subtitle_secondary || "").trim(),
        }))
        .filter((s) => s.text_spoken.length > 0);

      if (!validSegments.length) {
        showToast("请至少填写一句朗读台词后再开始合成");
        return;
      }

      const activePreset = state.presets.find((p) => p.preset_id === state.studio.presetId) || state.presets[0];
      const storyboardObj = {
        title,
        subtitle: activePreset.tagline_zh,
        preset_id: state.studio.presetId,
        language_pair: $("#studioLangSelect")?.value || "ja-zh",
        role_name: ($("#studioRoleInput")?.value || "").trim() || state.cepStatus?.active_role?.display_name || "",
        target_duration_min: Math.max(0.5, Number($("#studioDurationInput")?.value) || 12),
        segments: validSegments,
      };

      // 仅传递用户显式修改过（偏离默认或手调混音台）的覆写字段，确保后端预设配方不被默认值覆盖
      const binauralOverrides = {};
      if (isCustomizedFromSchemaDefault("binaural", "enable_binaural", Boolean(state.config.binaural?.enable_binaural ?? true))) {
        binauralOverrides.enabled = Boolean(state.config.binaural?.enable_binaural ?? true);
      }
      if (isCustomizedFromSchemaDefault("binaural", "sample_rate_hz", Number(state.config.binaural?.sample_rate_hz || 48000))) {
        binauralOverrides.sample_rate = Number(state.config.binaural?.sample_rate_hz || 48000);
      }
      if (isCustomizedFromSchemaDefault("binaural", "breath_softening", Number(state.config.binaural?.breath_softening ?? 0.5))) {
        binauralOverrides.breath_softening = Number(state.config.binaural?.breath_softening ?? 0.5);
      }
      if (isCustomizedFromSchemaDefault("binaural", "crossfade_ms", Number(state.config.binaural?.crossfade_ms ?? 180))) {
        binauralOverrides.crossfade_ms = Number(state.config.binaural?.crossfade_ms ?? 180);
      }
      if (state.mixerBinauralTouched) {
        binauralOverrides.pan_width_scale = Number($("#mixerPanWidth")?.value ?? 1.0);
        binauralOverrides.proximity_warmth_db = Number($("#mixerWarmth")?.value ?? 3.0);
        binauralOverrides.deesser_strength = Number($("#mixerDeesser")?.value ?? 0.55);
      } else {
        if (isCustomizedFromSchemaDefault("binaural", "pan_width_scale", Number(state.config.binaural?.pan_width_scale ?? 1.0))) {
          binauralOverrides.pan_width_scale = Number(state.config.binaural?.pan_width_scale ?? 1.0);
        }
        if (isCustomizedFromSchemaDefault("binaural", "proximity_warmth_db", Number(state.config.binaural?.proximity_warmth_db ?? 3.0))) {
          binauralOverrides.proximity_warmth_db = Number(state.config.binaural?.proximity_warmth_db ?? 3.0);
        }
        if (isCustomizedFromSchemaDefault("binaural", "deesser_strength", Number(state.config.binaural?.deesser_strength ?? 0.55))) {
          binauralOverrides.deesser_strength = Number(state.config.binaural?.deesser_strength ?? 0.55);
        }
      }
      if (Object.keys(binauralOverrides).length > 0) {
        storyboardObj.binaural = binauralOverrides;
      }

      if (state.mixerTouched || state.studio.presetId === "custom") {
        storyboardObj.soundscape = cloneDeep(state.mixer);
      }
      if (Array.isArray(state.studio.audio_layers) && state.studio.audio_layers.length) {
        storyboardObj.audio_layers = cloneDeep(state.studio.audio_layers);
      }
      if (Array.isArray(state.studio.foley_cues) && state.studio.foley_cues.length) {
        storyboardObj.foley_cues = cloneDeep(state.studio.foley_cues);
      }

      const subtitleOverrides = {};
      if (isCustomizedFromSchemaDefault("subtitles_visual", "subtitle_mode", state.config.subtitles_visual?.subtitle_mode || "bilingual_jp_zh")) {
        subtitleOverrides.mode = state.config.subtitles_visual?.subtitle_mode || "bilingual_jp_zh";
      }
      if (isCustomizedFromSchemaDefault("subtitles_visual", "burn_subtitles", Boolean(state.config.subtitles_visual?.burn_subtitles ?? true))) {
        subtitleOverrides.burn_in = Boolean(state.config.subtitles_visual?.burn_subtitles ?? true);
      }
      if (isCustomizedFromSchemaDefault("subtitles_visual", "export_markdown_script", Boolean(state.config.subtitles_visual?.export_markdown_script ?? true))) {
        subtitleOverrides.export_markdown = Boolean(state.config.subtitles_visual?.export_markdown_script ?? true);
      }
      if (isCustomizedFromSchemaDefault("subtitles_visual", "subtitle_blur", Number(state.config.subtitles_visual?.subtitle_blur ?? 1.8))) {
        subtitleOverrides.blur = Number(state.config.subtitles_visual?.subtitle_blur ?? 1.8);
      }
      if (Object.keys(subtitleOverrides).length > 0) {
        storyboardObj.subtitle_style = subtitleOverrides;
      }

      const videoOverrides = {};
      if (isCustomizedFromSchemaDefault("video_delivery", "output_format", state.config.video_delivery?.output_format || "mp4")) {
        videoOverrides.output_format = state.config.video_delivery?.output_format || "mp4";
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "resolution", state.config.video_delivery?.resolution || "720p")) {
        videoOverrides.resolution = state.config.video_delivery?.resolution || "720p";
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "video_fps", Number(state.config.video_delivery?.video_fps || 24))) {
        videoOverrides.fps = Number(state.config.video_delivery?.video_fps || 24);
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "video_crf", Number(state.config.video_delivery?.video_crf || 23))) {
        videoOverrides.crf = Number(state.config.video_delivery?.video_crf || 23);
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "audio_bitrate_kbps", Number(state.config.video_delivery?.audio_bitrate_kbps || 192))) {
        videoOverrides.audio_bitrate_kbps = Number(state.config.video_delivery?.audio_bitrate_kbps || 192);
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "target_lufs", Number(state.config.video_delivery?.target_lufs ?? -18.0))) {
        videoOverrides.target_lufs = Number(state.config.video_delivery?.target_lufs ?? -18.0);
      }
      if (isCustomizedFromSchemaDefault("video_delivery", "true_peak_dbtp", Number(state.config.video_delivery?.true_peak_dbtp ?? -1.5))) {
        videoOverrides.true_peak_dbtp = Number(state.config.video_delivery?.true_peak_dbtp ?? -1.5);
      }
      if (isCustomizedFromSchemaDefault("subtitles_visual", "visual_theme", state.config.subtitles_visual?.visual_theme || "starlight_bokeh")) {
        videoOverrides.visual_theme = state.config.subtitles_visual?.visual_theme || "starlight_bokeh";
      }
      if (Object.keys(videoOverrides).length > 0) {
        storyboardObj.video = videoOverrides;
      }

      const payload = {
        mode: "storyboard",
        auto_deliver: Boolean($("#studioAutoDeliver")?.checked),
        storyboard: storyboardObj,
      };

      const btn = $("#startRenderBtn");
      if (btn) btn.disabled = true;
      try {
        const res = await apiRequest("POST", "/api/jobs", payload);
        const createdJob = res?.job || res;
        if (createdJob?.job_id) {
          state.selectedJobId = createdJob.job_id;
          upsertJobFromUpdate(createdJob);
        }
        switchView("gallery");
        renderGallery();
        showToast("ASMR 制作任务已加入队列，正在实时同步进度");
      } catch (err) {
        showToast(`提交失败：${err.message}`);
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  // ==========================================================================
  // 8. 视图 3：交互式 2D/极坐标双耳头模雷达 + 程序化声景混音台与 5 秒试听
  // ==========================================================================
  const HEAD_CX = 180;
  const HEAD_CY = 210;
  const MIN_RADIUS = 38;
  const MAX_RADIUS = 150;

  function distanceToRadius(distM) {
    const t = (Math.max(0.15, Math.min(1.5, distM)) - 0.15) / (1.5 - 0.15);
    return MIN_RADIUS + t * (MAX_RADIUS - MIN_RADIUS);
  }

  function radiusToDistance(r) {
    const t = Math.max(0, Math.min(1, (r - MIN_RADIUS) / (MAX_RADIUS - MIN_RADIUS)));
    return Math.round((0.15 + t * (1.5 - 0.15)) * 100) / 100;
  }

  function setPannerPosition(azimuthDeg, distanceM, elevationDeg = state.panner.elevationDeg) {
    const az = Math.round(Math.max(-90, Math.min(90, azimuthDeg)));
    const dm = Math.round(Math.max(0.15, Math.min(1.5, distanceM)) * 100) / 100;
    const elDeg = Math.round(Math.max(-45, Math.min(45, Number(elevationDeg) || 0)));
    state.panner.azimuthDeg = az;
    state.panner.distanceM = dm;
    state.panner.elevationDeg = elDeg;

    const rad = (az * Math.PI) / 180;
    const r = distanceToRadius(dm);
    const sx = HEAD_CX + Math.sin(rad) * r;
    const sy = HEAD_CY - Math.cos(rad) * r;

    ["sourceHalo", "sourceRing", "sourceCore"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.setAttribute("cx", sx.toFixed(1));
        el.setAttribute("cy", sy.toFixed(1));
      }
    });

    // 仰角微调声源光环半径（仰角越高越轻盈上浮）
    const ringEl = document.getElementById("sourceRing");
    if (ringEl) ringEl.setAttribute("r", (14 + (elDeg / 45) * 3.5).toFixed(1));

    const vec = $("#sourceVectorLine");
    if (vec) {
      vec.setAttribute("x2", sx.toFixed(1));
      vec.setAttribute("y2", sy.toFixed(1));
    }

    // 绘制声源到左耳 (-20, 0) 与右耳 (+20, 0) 的 ITD/ILD 引导弧
    const leftEarX = HEAD_CX - 20;
    const rightEarX = HEAD_CX + 20;
    const midY = (sy + HEAD_CY) / 2 - 14;
    $("#itdLeftArc")?.setAttribute("d", `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${(sx + leftEarX) / 2 - 12} ${midY.toFixed(1)} ${leftEarX} ${HEAD_CY}`);
    $("#itdRightArc")?.setAttribute("d", `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${(sx + rightEarX) / 2 + 12} ${midY.toFixed(1)} ${rightEarX} ${HEAD_CY}`);

    // Woodworth 球面头模双耳时间差 ITD（微秒）与近场耳间声级差 ILD（dB）
    const itdUs = Math.round((0.0875 / 343) * (rad + Math.sin(rad)) * 1e6);
    const ildDb = Math.sin(rad) * (9.5 + 3.8 * (0.28 / dm));

    const sideLabel = az < -5 ? "左耳" : az > 5 ? "右耳" : "正中";
    const elLabel = elDeg > 4 ? "俯身" : elDeg < -4 ? "低位" : "耳平";
    const summaryEl = $("#pannerSummaryPill");
    if (summaryEl) summaryEl.textContent = `${az > 0 ? "+" : ""}${az}° · ${elDeg > 0 ? "+" : ""}${elDeg}° · ${dm.toFixed(2)}m`;
    const azEl = $("#readoutAzimuth");
    if (azEl) azEl.textContent = `${az > 0 ? "+" : ""}${az}°（${sideLabel}）`;
    const elOut = $("#readoutElevation");
    if (elOut) elOut.textContent = `${elDeg > 0 ? "+" : ""}${elDeg}°（${elLabel}）`;
    const distEl = $("#readoutDistance");
    if (distEl) distEl.textContent = `${dm.toFixed(2)} m`;
    const itdEl = $("#readoutItd");
    if (itdEl) itdEl.textContent = `${itdUs > 0 ? "+" : ""}${itdUs} µs`;
    const ildEl = $("#readoutIld");
    if (ildEl) ildEl.textContent = `${ildDb > 0 ? "+" : ""}${ildDb.toFixed(1)} dB`;

    const elevRange = $("#pannerElevation");
    if (elevRange && Number(elevRange.value) !== elDeg) elevRange.value = String(elDeg);
    const elevVal = $("#pannerElevationVal");
    if (elevVal) elevVal.textContent = `${elDeg > 0 ? "+" : ""}${elDeg}°`;

    const orb = $("#binauralSourceNode");
    if (orb) {
      orb.setAttribute("aria-valuenow", String(az));
      orb.setAttribute("aria-valuetext", `${sideLabel} ${az} 度，仰角 ${elDeg} 度，贴耳距离 ${dm.toFixed(2)} 米`);
    }

    // 实时驱动 WebAudio PannerNode('HRTF') 零延迟平滑定位
    if (hrtfEngine) {
      hrtfEngine.setPosition({ azimuthDeg: az, elevationDeg: elDeg, distanceM: dm });
    }
  }

  function syncLive3dUiState() {
    const playing = Boolean(hrtfEngine?.isPlaying?.());
    const btn = $("#live3dAuditionBtn");
    const txt = $("#live3dAuditionBtnText");
    if (btn) btn.setAttribute("aria-pressed", String(playing));
    if (txt) txt.textContent = playing ? "停止试听" : "开始实时 3D 耳机试听";

    const modeBadge = $("#live3dModeBadge");
    if (modeBadge) {
      const modeText = state.panner.spatialMode === "passthrough_binaural"
        ? `模式: 原生双耳直通${state.panner.mirrorEars ? " (左右翻转)" : ""}`
        : `模式: KU100+DVF`;
      modeBadge.textContent = modeText;
    }
    const srcLabel = $("#live3dSourceLabel");
    if (srcLabel) srcLabel.textContent = `声源：${state.panner.sourceLabel}`;
    const mirrorBtn = $("#live3dMirrorEarsBtn");
    if (mirrorBtn) mirrorBtn.setAttribute("aria-checked", String(Boolean(state.panner.mirrorEars)));

    const banner = $("#assetAuditionBanner");
    if (banner) {
      banner.hidden = !playing || !state.panner.sourceAssetId;
      if (!banner.hidden) {
        const t = $("#assetAuditionTitle");
        const m = $("#assetAuditionMode");
        if (t) t.textContent = state.panner.sourceLabel;
        if (m) m.textContent = `${state.panner.spatialMode}${state.panner.mirrorEars ? " · mirror_ears" : ""}`;
      }
    }
  }

  function syncSpatialAcousticsDom() {
    const mixModeEl = $("#mixerMixMode");
    if (mixModeEl) mixModeEl.value = state.mixer.mix_mode || state.config.soundscape?.mix_mode || "constant_carve";
    const roomEl = $("#mixerRoomPreset");
    if (roomEl) roomEl.value = state.mixer.room_preset || state.config.soundscape?.room_preset || "warm_bedroom";
    const carveEl = $("#mixerMsCarveDepth");
    const carveVal = Number(state.mixer.ms_carve_depth_db ?? state.config.soundscape?.ms_carve_depth_db ?? -2.5);
    if (carveEl) carveEl.value = String(carveVal);
    const carveOut = $("#mixerMsCarveVal");
    if (carveOut) carveOut.textContent = `${carveVal.toFixed(1)} dB`;
    const prefBtn = $("#mixerPreferRealAssets");
    const prefVal = state.mixer.prefer_real_assets ?? state.config.soundscape?.prefer_real_assets ?? true;
    if (prefBtn) prefBtn.setAttribute("aria-checked", String(Boolean(prefVal)));
    if (hrtfEngine && roomEl) {
      hrtfEngine.setRoomPreset(roomEl.value);
    }
  }

  async function auditionAssetIn3D(asset, { switchToSpatial = false } = {}) {
    if (!asset || !hrtfEngine) {
      showToast("当前环境不支持 WebAudio 3D 试听");
      return;
    }
    try {
      const res = await apiRequest("GET", `/api/assets/${encodeURIComponent(asset.asset_id)}/audio?format=json`);
      if (!res?.data_base64) throw new Error("素材音频数据为空");
      const mode = res.spatial_mode || asset.spatial_mode || "hrtf_mono";
      const mirror = Boolean(res.default_mirror_ears ?? asset.default_mirror_ears ?? false);
      state.panner.spatialMode = mode;
      state.panner.mirrorEars = mirror;
      state.panner.sourceAssetId = asset.asset_id;
      state.panner.sourceLabel = asset.title_zh || asset.asset_id;
      await hrtfEngine.loadAudioBufferFromBase64(res.data_base64, {
        asset_id: asset.asset_id,
        title_zh: asset.title_zh,
        spatial_mode: mode,
        default_mirror_ears: mirror,
      });
      hrtfEngine.setWarmth(Number($("#mixerWarmth")?.value ?? 3.0));
      hrtfEngine.setRoomPreset($("#mixerRoomPreset")?.value || "warm_bedroom");
      await hrtfEngine.start();
      setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM, state.panner.elevationDeg);
      syncLive3dUiState();
      if (switchToSpatial) switchView("spatial");
      showToast(`正在 3D 实时试听「${asset.title_zh}」`);
    } catch (err) {
      showToast(`试听素材失败：${err.message}`);
    }
  }

  function pointerEventToPolar(svg, e) {
    const rect = svg.getBoundingClientRect();
    const scaleX = 360 / (rect.width || 360);
    const scaleY = 250 / (rect.height || 250);
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    const dx = x - HEAD_CX;
    const dy = Math.max(4, HEAD_CY - y);
    const r = Math.hypot(dx, dy);
    const az = (Math.atan2(dx, dy) * 180) / Math.PI;
    return { az, dist: radiusToDistance(r) };
  }

  const SOUNDSCAPE_FADERS = [
    { key: "ambient_mix_percent", label: "环境声景总比例", sub: "整体环境音床占比", min: 0, max: 100, step: 1, fmt: (v) => `${Math.round(v)}%` },
    { key: "rain", label: "粉噪细雨", sub: "窗外绵密细雨声", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "raindrops", label: "微气泡雨滴", sub: "泊松立体声水滴颗粒", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "fireplace", label: "暖炉壁炉", sub: "低频棕噪火焰与柴火噼啪", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "wind", label: "深夜微风", sub: "极慢呼吸调制晚风", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "fabric", label: "被褥衣料", sub: "轻柔织物摩挲近身感", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "heartbeat", label: "贴胸心跳音量", sub: "柔和低通双峰扑通声", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "heartbeat_bpm", label: "心跳节拍速率", sub: "深度哄睡推荐 48–56 BPM（默认 52 BPM）", min: 40, max: 90, step: 1, fmt: (v) => `${Math.round(v)} BPM` },
    { key: "room_tone", label: "静夜空气底噪", sub: "自然房间有机空气感", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
    { key: "ducking_depth_db", label: "播客侧链闪避深度", sub: "默认 0.0 dB 恒定不抽吸", min: 0, max: 12, step: 0.5, fmt: (v) => `${Number(v).toFixed(1)} dB` },
  ];

  function renderSoundscapeFaders() {
    const stack = $("#soundscapeFaderStack");
    if (!stack) return;
    stack.innerHTML = SOUNDSCAPE_FADERS.map((f) => {
      const val = Number(state.mixer[f.key] ?? 0);
      return `
        <label class="fader-row">
          <span class="fader-meta">
            <strong>${esc(f.label)}</strong>
            <small>${esc(f.sub)}</small>
          </span>
          <input type="range" data-mixer-key="${esc(f.key)}" min="${f.min}" max="${f.max}" step="${f.step}" value="${val}">
          <output class="fader-val mono-stat" data-mixer-out="${esc(f.key)}">${esc(f.fmt(val))}</output>
        </label>
      `;
    }).join("");
  }

  function bindSpatialEvents() {
    const svg = $("#binauralStageSvg");
    const orb = $("#binauralSourceNode");
    let dragging = false;

    const stopSweep = () => {
      if (state.panner.sweepRaf) {
        cancelAnimationFrame(state.panner.sweepRaf);
        state.panner.sweepRaf = null;
      }
      state.panner.sweeping = false;
      const btn = $("#sweepDemoBtn");
      if (btn) btn.textContent = "自动绕耳巡航";
    };

    // 实时 3D WebAudio PannerNode('HRTF') 开关
    $("#live3dAuditionBtn")?.addEventListener("click", async () => {
      if (!hrtfEngine) {
        showToast("当前浏览器不支持 WebAudio API");
        return;
      }
      if (hrtfEngine.isPlaying()) {
        hrtfEngine.stop();
        syncLive3dUiState();
        showToast("已停止实时 3D 耳机试听");
        return;
      }
      try {
        hrtfEngine.setWarmth(Number($("#mixerWarmth")?.value ?? 3));
        hrtfEngine.setRoomPreset($("#mixerRoomPreset")?.value || "warm_bedroom");
        hrtfEngine.setSpatialMode(state.panner.spatialMode);
        hrtfEngine.setMirrorEars(state.panner.mirrorEars);
        await hrtfEngine.start();
        setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM, state.panner.elevationDeg);
        syncLive3dUiState();
        showToast("已开启零延迟实时 3D HRTF 耳机试听，拖动舞台体验环绕定位");
      } catch (err) {
        showToast(`启动 3D 试听失败：${err.message}`);
      }
    });

    $("#live3dMirrorEarsBtn")?.addEventListener("click", () => {
      state.panner.mirrorEars = !state.panner.mirrorEars;
      if (hrtfEngine) hrtfEngine.setMirrorEars(state.panner.mirrorEars);
      syncLive3dUiState();
      showToast(state.panner.mirrorEars ? "已开启左右耳声道翻转 (mirror_ears)" : "已恢复默认左右耳声道");
    });

    $("#live3dResetSourceBtn")?.addEventListener("click", () => {
      state.panner.sourceAssetId = "";
      state.panner.spatialMode = "hrtf_mono";
      state.panner.sourceLabel = "内置耳语校准声源（无需网络）";
      if (hrtfEngine) hrtfEngine.loadCalibrationSource(state.panner.sourceLabel);
      syncLive3dUiState();
      showToast("已切回内置耳语校准声源");
    });

    $("#pannerElevation")?.addEventListener("input", (e) => {
      stopSweep();
      setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM, Number(e.target.value));
    });

    svg?.addEventListener("pointerdown", (e) => {
      stopSweep();
      dragging = true;
      try { svg.setPointerCapture(e.pointerId); } catch (_) {}
      const { az, dist } = pointerEventToPolar(svg, e);
      setPannerPosition(az, dist);
    });

    svg?.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const { az, dist } = pointerEventToPolar(svg, e);
      setPannerPosition(az, dist);
    });

    const endDrag = () => { dragging = false; };
    svg?.addEventListener("pointerup", endDrag);
    svg?.addEventListener("pointercancel", endDrag);

    orb?.addEventListener("keydown", (e) => {
      stopSweep();
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        setPannerPosition(state.panner.azimuthDeg - 5, state.panner.distanceM);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        setPannerPosition(state.panner.azimuthDeg + 5, state.panner.distanceM);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM + 0.05);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setPannerPosition(state.panner.azimuthDeg, state.panner.distanceM - 0.05);
      } else if (e.key === "Home") {
        e.preventDefault();
        setPannerPosition(0, 0.28);
      }
    });

    $$("[data-pan-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        stopSweep();
        const parts = btn.dataset.panPreset.split(",").map(Number);
        setPannerPosition(parts[0], parts[1], parts.length >= 3 ? parts[2] : 0);
      });
    });

    $("#sweepDemoBtn")?.addEventListener("click", async () => {
      if (state.panner.sweeping) {
        stopSweep();
        return;
      }
      state.panner.sweeping = true;
      $("#sweepDemoBtn").textContent = "停止绕耳巡航";
      if (hrtfEngine && !hrtfEngine.isPlaying()) {
        try {
          await hrtfEngine.start();
          syncLive3dUiState();
        } catch (_) {}
      }
      const t0 = performance.now();
      const tick = (now) => {
        if (!state.panner.sweeping) return;
        const phase = ((now - t0) / 1000) * 0.9;
        const az = Math.sin(phase) * 74;
        const dist = 0.25 + 0.06 * Math.cos(phase * 2);
        const el = Math.sin(phase * 0.7) * 18;
        setPannerPosition(az, dist, el);
        state.panner.sweepRaf = requestAnimationFrame(tick);
      };
      state.panner.sweepRaf = requestAnimationFrame(tick);
    });

    // 双耳快捷推子联动
    $("#mixerPanWidth")?.addEventListener("input", (e) => {
      const v = Number(e.target.value);
      $("#mixerPanWidthVal").textContent = `${v.toFixed(2)}×`;
      state.mixerBinauralTouched = true;
    });
    $("#mixerWarmth")?.addEventListener("input", (e) => {
      const v = Number(e.target.value);
      $("#mixerWarmthVal").textContent = `${v.toFixed(1)} dB`;
      state.mixerBinauralTouched = true;
      if (hrtfEngine) hrtfEngine.setWarmth(v);
    });
    $("#mixerDeesser")?.addEventListener("input", (e) => {
      const v = Number(e.target.value);
      $("#mixerDeesserVal").textContent = v.toFixed(2);
      state.mixerBinauralTouched = true;
    });

    // Constant ASMR Acoustics V2 控件联动
    $("#mixerMixMode")?.addEventListener("change", (e) => {
      state.mixer.mix_mode = e.target.value;
      state.mixerTouched = true;
    });
    $("#mixerRoomPreset")?.addEventListener("change", (e) => {
      state.mixer.room_preset = e.target.value;
      state.mixerTouched = true;
      if (hrtfEngine) hrtfEngine.setRoomPreset(e.target.value);
    });
    $("#mixerMsCarveDepth")?.addEventListener("input", (e) => {
      const v = Number(e.target.value);
      state.mixer.ms_carve_depth_db = v;
      state.mixerTouched = true;
      const out = $("#mixerMsCarveVal");
      if (out) out.textContent = `${v.toFixed(1)} dB`;
    });
    $("#mixerPreferRealAssets")?.addEventListener("click", (e) => {
      const btn = e.currentTarget;
      const next = btn.getAttribute("aria-checked") !== "true";
      btn.setAttribute("aria-checked", String(next));
      state.mixer.prefer_real_assets = next;
      state.mixerTouched = true;
    });

    // 声景推子实时更新
    $("#soundscapeFaderStack")?.addEventListener("input", (e) => {
      const input = e.target.closest("[data-mixer-key]");
      if (!input) return;
      const key = input.dataset.mixerKey;
      const val = Number(input.value);
      state.mixer[key] = val;
      state.mixerTouched = true;
      const spec = SOUNDSCAPE_FADERS.find((f) => f.key === key);
      const out = $(`[data-mixer-out="${CSS.escape(key)}"]`);
      if (out && spec) out.textContent = spec.fmt(val);
    });

    $("#mixerPresetChips")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-load-soundscape]");
      if (!btn) return;
      const p = state.presets.find((x) => x.preset_id === btn.dataset.loadSoundscape);
      if (!p) return;
      state.mixer = cloneDeep(p.soundscape);
      state.mixerTouched = true;
      syncMixerBinauralSliders(p.binaural);
      setPannerPosition(state.panner.azimuthDeg, p.default_distance_m || 0.28);
      renderSoundscapeFaders();
      showToast(`已载入「${p.name_zh}」声景推子配方`);
    });

    // 一键试听 5 秒程序化声景 WAV
    $("#previewSoundscapeBtn")?.addEventListener("click", async () => {
      const audio = $("#soundscapePreviewAudio");
      const wave = $("#previewWaveBars");
      const statusPill = $("#previewAudioState");
      const hint = $("#previewHintText");
      const btnText = $("#previewBtnText");

      if (audio && !audio.paused && audio.src) {
        audio.pause();
        audio.currentTime = 0;
        wave?.classList.remove("is-playing");
        if (statusPill) statusPill.textContent = "已停止";
        if (btnText) btnText.textContent = "一键试听 5 秒声景";
        return;
      }

      if (statusPill) statusPill.textContent = "合成中…";
      if (btnText) btnText.textContent = "正在合成试听…";

      try {
        let blob;
        const sampleRate = Number(state.config.binaural?.sample_rate_hz || 48000);
        if (getPluginBridge()) {
          // 沙箱 PluginViewFrame 模式走 bridge.apiGet JSON base64，严禁触发裸 fetch
          const qs = new URLSearchParams({
            format: "json",
            duration_sec: "5",
            sample_rate: String(sampleRate),
            ambient_mix_percent: String(state.mixer.ambient_mix_percent ?? 32),
            rain: String(state.mixer.rain ?? 0.35),
            raindrops: String(state.mixer.raindrops ?? 0.25),
            fireplace: String(state.mixer.fireplace ?? 0),
            wind: String(state.mixer.wind ?? 0.15),
            fabric: String(state.mixer.fabric ?? 0.12),
            heartbeat: String(state.mixer.heartbeat ?? 0),
            heartbeat_bpm: String(state.mixer.heartbeat_bpm ?? 52),
            room_tone: String(state.mixer.room_tone ?? 0.18),
            ducking_depth_db: String(state.mixer.ducking_depth_db ?? 0.0),
            mix_mode: String(state.mixer.mix_mode || "constant_carve"),
            room_preset: String(state.mixer.room_preset || "warm_bedroom"),
          }).toString();
          const res = await apiRequest("GET", `/api/preview/soundscape?${qs}`);
          if (!res?.data_base64) throw new Error("试听响应缺少音频数据");
          blob = base64ToBlob(res.data_base64, res.content_type || "audio/wav");
        } else {
          const resp = await fetch(apiUrl("/api/preview/soundscape"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              duration_sec: 5.0,
              sample_rate: sampleRate,
              soundscape: state.mixer,
            }),
          });
          if (!resp.ok) throw new Error(`试听接口返回 ${resp.status}`);
          blob = await resp.blob();
        }
        if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
        state.previewUrl = URL.createObjectURL(blob);

        if (audio) {
          audio.src = state.previewUrl;
          audio.hidden = false;
          audio.onended = () => {
            wave?.classList.remove("is-playing");
            if (statusPill) statusPill.textContent = "试听完成";
            if (btnText) btnText.textContent = "一键试听 5 秒声景";
          };
          audio.onpause = () => {
            wave?.classList.remove("is-playing");
            if (btnText) btnText.textContent = "一键试听 5 秒声景";
          };
          audio.onplay = () => {
            wave?.classList.add("is-playing");
            if (statusPill) statusPill.textContent = "播放中";
            if (btnText) btnText.textContent = "停止声景试听";
          };
          if (hint) hint.textContent = "5 秒 48 kHz 立体声程序化声景已就绪";
          try {
            await audio.play();
          } catch (_) {
            if (statusPill) statusPill.textContent = "已就绪";
            if (btnText) btnText.textContent = "一键试听 5 秒声景";
          }
        }
        showToast("已合成 5 秒声景试听音频");
      } catch (err) {
        if (statusPill) statusPill.textContent = "试听失败";
        if (btnText) btnText.textContent = "一键试听 5 秒声景";
        showToast(`试听失败：${err.message}`);
      }
    });

    $("#saveMixerToConfigBtn")?.addEventListener("click", async () => {
      const updates = {
        "binaural.default_distance_m": state.panner.distanceM,
        "binaural.default_elevation_deg": state.panner.elevationDeg,
        "binaural.pan_width_scale": Number($("#mixerPanWidth")?.value ?? 1),
        "binaural.proximity_warmth_db": Number($("#mixerWarmth")?.value ?? 3),
        "binaural.deesser_strength": Number($("#mixerDeesser")?.value ?? 0.55),
        "soundscape.ambient_mix_percent": Math.round(Number(state.mixer.ambient_mix_percent ?? 32)),
        "soundscape.rain_level": Number(state.mixer.rain ?? 0.35),
        "soundscape.raindrops_level": Number(state.mixer.raindrops ?? 0.25),
        "soundscape.fireplace_level": Number(state.mixer.fireplace ?? 0),
        "soundscape.wind_level": Number(state.mixer.wind ?? 0.15),
        "soundscape.fabric_level": Number(state.mixer.fabric ?? 0.12),
        "soundscape.heartbeat_level": Number(state.mixer.heartbeat ?? 0),
        "soundscape.heartbeat_bpm": Math.round(Number(state.mixer.heartbeat_bpm ?? 52)),
        "soundscape.room_tone_level": Number(state.mixer.room_tone ?? 0.18),
        "soundscape.ducking_depth_db": Number(state.mixer.ducking_depth_db ?? 0.0),
        "soundscape.mix_mode": $("#mixerMixMode")?.value || "constant_carve",
        "soundscape.ms_carve_depth_db": Number($("#mixerMsCarveDepth")?.value ?? -2.5),
        "soundscape.room_preset": $("#mixerRoomPreset")?.value || "warm_bedroom",
        "soundscape.prefer_real_assets": $("#mixerPreferRealAssets")?.getAttribute("aria-checked") === "true",
      };
      try {
        await apiRequest("POST", "/api/config", { updates });
        Object.entries(updates).forEach(([k, v]) => setConfigByDotted(k, v));
        syncSettingsDomFromState();
        showToast("已将当前双耳与恒定声景配方保存为全局默认配置");
      } catch (err) {
        showToast(`保存失败：${err.message}`);
      }
    });
  }

  // ==========================================================================
  // 8b. 视图 4（V2 旗舰）：声源与触发音库 (#panel-assets)
  // ==========================================================================
  const CATEGORY_LABELS_ZH = {
    ambience: "环境底床",
    ear_cleaning: "采耳",
    ear_brushing: "擦音/揉耳",
    ear_licking: "耳舔",
    mouth_sounds: "口腔音",
    breath: "吐息",
    heartbeat: "心音",
    fabric: "衣料/被窝",
    foley: "拟音",
    other: "其他",
  };

  const SOURCE_LABELS_ZH = {
    custom: "个人导入",
    cc0_starter: "内置 CC0",
    tactile_starter: "内置触感精修",
    cc0_cache: "CC0 本地缓存",
    freesound_cache: "Freesound CC0",
    ai_cache: "AI 声景生成",
    cc0_manifest: "CC0 云端可下载",
  };

  const SPATIAL_MODE_LABELS = {
    passthrough_binaural: "原生双耳直通 (passthrough_binaural)",
    hrtf_mono: "3D 人头麦空间化 (hrtf_mono)",
    stereo_bed: "立体声底床 (stereo_bed)",
  };

  function formatBytesShort(bytes) {
    const n = Number(bytes) || 0;
    if (n <= 0) return "";
    if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(n / 1024))} KB`;
  }

  function updateAssetKeyNotices() {
    const t2aReady = Boolean(state.secrets["ai_soundscape.t2a_api_key"]?.configured);
    const fsReady = Boolean(state.secrets["ai_soundscape.freesound_api_key"]?.configured);
    const t2aNotice = $("#t2aKeyNotice");
    if (t2aNotice) t2aNotice.hidden = t2aReady;
    const fsNotice = $("#freesoundKeyNotice");
    if (fsNotice) fsNotice.hidden = fsReady;
  }

  function switchAssetTab(tabId) {
    const valid = ["mine", "cc0", "t2a", "freesound"].includes(tabId) ? tabId : "mine";
    state.assetTab = valid;
    $$("[data-asset-tab]").forEach((btn) => {
      const on = btn.dataset.assetTab === valid;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    $$("[data-asset-pane]").forEach((pane) => {
      pane.hidden = pane.dataset.assetPane !== valid;
    });
    updateAssetKeyNotices();
  }

  function renderAssetsView() {
    const allAssets = Array.isArray(state.assets) ? state.assets : [];
    const readyAudios = allAssets.filter((a) => a.kind !== "hrtf" && a.ready);
    const hrtfItems = allAssets.filter((a) => a.kind === "hrtf");
    const cc0AudioItems = allAssets.filter(
      (a) => a.kind !== "hrtf" && ["cc0_starter", "tactile_starter", "cc0_cache", "cc0_manifest"].includes(a.source)
    );

    const navCount = $("#navAssetCount");
    if (navCount) navCount.textContent = String(readyAudios.length);
    const mineCount = $("#assetTabCountMine");
    if (mineCount) mineCount.textContent = String(readyAudios.length);
    const cc0Count = $("#assetTabCountCc0");
    if (cc0Count) cc0Count.textContent = String(hrtfItems.length + cc0AudioItems.length);

    // 1. 我的素材与触发音（按分类与搜索筛选）
    const q = String(state.assetSearch || "").trim().toLowerCase();
    const filteredMine = readyAudios.filter((a) => {
      if (state.assetCategory !== "all" && a.category !== state.assetCategory) return false;
      if (!q) return true;
      const hay = [
        a.asset_id,
        a.title_zh,
        a.title_en,
        a.category,
        CATEGORY_LABELS_ZH[a.category] || "",
        a.pinyin || "",
        ...(Array.isArray(a.tags_zh) ? a.tags_zh : []),
        ...(Array.isArray(a.tags_en) ? a.tags_en : []),
      ].join(" ").toLowerCase();
      return hay.includes(q);
    });

    const myGrid = $("#myAssetsGrid");
    const myEmpty = $("#myAssetsEmpty");
    if (myGrid && myEmpty) {
      if (!filteredMine.length) {
        myGrid.innerHTML = "";
        myEmpty.hidden = false;
      } else {
        myEmpty.hidden = true;
        myGrid.innerHTML = filteredMine.map((a) => {
          const deletable = a.deletable !== undefined
            ? Boolean(a.deletable)
            : !["cc0_starter", "tactile_starter"].includes(a.source);
          const spatialPillClass = a.spatial_mode === "passthrough_binaural" ? "pill-ok" : "pill-accent";
          const sizeStr = formatBytesShort(a.file_size_bytes);
          return `
            <article class="asset-card" data-asset-card="${esc(a.asset_id)}">
              <div class="asset-card-head">
                <div class="asset-card-badges">
                  <span class="pill pill-accent">${esc(CATEGORY_LABELS_ZH[a.category] || a.category)}</span>
                  <span class="pill pill-neutral">${esc(SOURCE_LABELS_ZH[a.source] || a.source)}</span>
                  <span class="pill ${spatialPillClass}">${esc(a.spatial_mode === "passthrough_binaural" ? "原生双耳直通" : a.spatial_mode === "stereo_bed" ? "立体声底床" : "3D 空间化")}</span>
                </div>
              </div>
              <h3>${esc(a.title_zh || a.asset_id)}</h3>
              <p class="asset-card-sub">${esc(a.license || "User-Imported")}${sizeStr ? ` · ${sizeStr}` : ""}${a.attribution ? ` · ${esc(String(a.attribution).slice(0, 48))}` : ""}</p>

              <div class="asset-spatial-controls">
                <label class="field-box">
                  <span class="field-label">空间模式 (spatial_mode)</span>
                  <select data-asset-spatial-select="${esc(a.asset_id)}" aria-label="${esc(a.title_zh)} 空间模式">
                    <option value="passthrough_binaural" ${a.spatial_mode === "passthrough_binaural" ? "selected" : ""}>原生双耳直通 (passthrough_binaural)</option>
                    <option value="hrtf_mono" ${a.spatial_mode === "hrtf_mono" ? "selected" : ""}>3D 人头麦空间化 (hrtf_mono)</option>
                    <option value="stereo_bed" ${a.spatial_mode === "stereo_bed" ? "selected" : ""}>立体声底床 (stereo_bed)</option>
                  </select>
                </label>
                <div class="asset-mirror-row">
                  <span>左右耳翻转 (mirror_ears)</span>
                  <button type="button" class="toggle-switch" role="switch" aria-checked="${Boolean(a.default_mirror_ears)}" data-asset-mirror="${esc(a.asset_id)}" aria-label="${esc(a.title_zh)} 左右耳翻转">
                    <span class="switch-track"></span>
                  </button>
                </div>
              </div>

              <div class="asset-card-actions">
                <button type="button" class="btn btn-primary btn-sm" data-asset-audition="${esc(a.asset_id)}">3D 耳机试听</button>
                <button type="button" class="btn btn-secondary btn-sm" data-asset-add-studio="${esc(a.asset_id)}">加入编排</button>
                ${deletable
                  ? `<button type="button" class="btn btn-danger btn-sm" data-asset-delete="${esc(a.asset_id)}">删除</button>`
                  : `<span class="pill pill-neutral">内置保护</span>`}
              </div>
            </article>
          `;
        }).join("");
      }
    }

    // 2. CC0 真实录音 & KU100 人头麦下载
    const hrtfGrid = $("#manifestHrtfGrid");
    if (hrtfGrid) {
      hrtfGrid.innerHTML = hrtfItems.map((h) => {
        const sizeNote = h.approx_size_mb ? `约 ${h.approx_size_mb} MB` : formatBytesShort(h.file_size_bytes);
        return `
          <article class="asset-card" data-manifest-card="${esc(h.asset_id)}">
            <div class="asset-card-badges">
              <span class="pill pill-ok">${esc(h.license || "Apache-2.0")}</span>
              <span class="pill pill-accent">.sofa 3D 头模</span>
              ${h.ready ? `<span class="pill pill-ok">已缓存在本地</span>` : ""}
            </div>
            <h3>${esc(h.title_zh || h.asset_id)}</h3>
            <p class="asset-card-sub">${esc(h.attribution || "")}${sizeNote ? ` · ${sizeNote}` : ""}</p>
            <div class="asset-card-actions">
              <button type="button" class="btn ${h.ready ? "btn-secondary" : "btn-primary"} btn-sm" data-manifest-download="${esc(h.asset_id)}">
                ${h.ready ? "重新下载校验" : "下载到本地缓存"}
              </button>
            </div>
          </article>
        `;
      }).join("");
    }

    const cc0Grid = $("#manifestAudioGrid");
    if (cc0Grid) {
      cc0Grid.innerHTML = cc0AudioItems.map((c) => `
        <article class="asset-card" data-manifest-card="${esc(c.asset_id)}">
          <div class="asset-card-badges">
            <span class="pill pill-ok">${esc(c.license || "CC0-1.0")}</span>
            <span class="pill pill-accent">${esc(CATEGORY_LABELS_ZH[c.category] || c.category)}</span>
            ${c.source === "cc0_starter"
              ? `<span class="pill pill-ok">内置 CC0</span>`
              : c.source === "tactile_starter"
                ? `<span class="pill pill-ok">内置触感精修</span>`
                : c.ready
                  ? `<span class="pill pill-ok">已本地缓存</span>`
                  : `<span class="pill pill-neutral">云端 CC0</span>`}
          </div>
          <h3>${esc(c.title_zh || c.asset_id)}</h3>
          <p class="asset-card-sub">${esc(c.attribution || "")}</p>
          <div class="asset-card-actions">
            ${c.ready
              ? `<button type="button" class="btn btn-primary btn-sm" data-asset-audition="${esc(c.asset_id)}">3D 耳机试听</button>`
              : `<button type="button" class="btn btn-primary btn-sm" data-manifest-download="${esc(c.asset_id)}">下载到本地缓存</button>`}
          </div>
        </article>
      `).join("");
    }

    updateAssetKeyNotices();
    renderDirectorComposer();
  }

  function renderFreesoundResults() {
    const grid = $("#freesoundResultsGrid");
    const empty = $("#freesoundEmpty");
    if (!grid || !empty) return;
    if (!state.freesoundResults.length) {
      grid.innerHTML = "";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    grid.innerHTML = state.freesoundResults.map((clip, idx) => {
      const dur = clip.duration_sec ?? clip.duration;
      const cid = clip.clip_id ?? clip.id ?? idx;
      const rawDesc = clip.description || clip.attribution || (Array.isArray(clip.tags) ? clip.tags.slice(0, 4).join(", ") : "");
      return `
      <article class="asset-card" data-freesound-idx="${idx}" data-freesound-id="${esc(cid)}">
        <div class="asset-card-badges">
          <span class="pill pill-ok">CC0-1.0</span>
          ${dur ? `<span class="pill pill-neutral mono-stat">${Number(dur).toFixed(1)}s</span>` : ""}
        </div>
        <h3>${esc(clip.name || clip.title || `Freesound #${cid}`)}</h3>
        <p class="asset-card-sub">作者：${esc(clip.username || "Freesound CC0")}${rawDesc ? ` · ${esc(String(rawDesc)).slice(0, 72)}` : ""}</p>
        <div class="asset-card-actions">
          <button type="button" class="btn btn-primary btn-sm" data-freesound-cache="${idx}">一键缓存到素材库</button>
        </div>
      </article>
    `;
    }).join("");
  }

  async function loadAssets() {
    try {
      const data = await apiRequest("GET", "/api/assets");
      if (Array.isArray(data?.assets) && data.assets.length) {
        state.assets = data.assets;
      }
    } catch (_) {}
    renderAssetsView();
  }

  function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || "");
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = () => reject(new Error("读取本地音频文件失败"));
      reader.readAsDataURL(file);
    });
  }

  async function uploadAssetFile(file) {
    if (!file) return;
    const maxMb = Number(state.config.ai_soundscape?.max_asset_upload_mb || 100);
    if (file.size > maxMb * 1024 * 1024) {
      showToast(`文件超过 ${maxMb} MB 上传上限，可在配置中调整上限`);
      return;
    }
    showToast(`正在上传「${file.name}」…`);
    try {
      const dataBase64 = await readFileAsBase64(file);
      const payload = {
        filename: file.name,
        data_base64: dataBase64,
        title_zh: ($("#uploadTitleInput")?.value || "").trim(),
        category: $("#uploadCategorySelect")?.value || "",
        spatial_mode: $("#uploadSpatialModeSelect")?.value || "",
        default_mirror_ears: false,
      };
      const res = await apiRequest("POST", "/api/assets/upload", payload);
      const uploaded = res?.asset || res;
      if (uploaded?.asset_id) {
        const idx = state.assets.findIndex((a) => a.asset_id === uploaded.asset_id);
        if (idx >= 0) state.assets[idx] = uploaded;
        else state.assets.unshift(uploaded);
      }
      if ($("#uploadTitleInput")) $("#uploadTitleInput").value = "";
      renderAssetsView();
      showToast(`已导入素材「${uploaded?.title_zh || file.name}」（${SPATIAL_MODE_LABELS[uploaded?.spatial_mode] || uploaded?.spatial_mode || "已就绪"}）`);
    } catch (err) {
      showToast(`上传失败：${err.message}`);
    }
  }

  function bindAssetsEvents() {
    $("#refreshAssetsBtn")?.addEventListener("click", async () => {
      await loadAssets();
      showToast("已刷新声源与触发音库");
    });
    $("#assetsGoSpatialBtn")?.addEventListener("click", () => switchView("spatial"));

    $$("[data-asset-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchAssetTab(btn.dataset.assetTab));
    });

    $("#assetAuditionOpenStageBtn")?.addEventListener("click", () => switchView("spatial"));
    $("#assetAuditionStopBtn")?.addEventListener("click", () => {
      hrtfEngine?.stop?.();
      syncLive3dUiState();
      showToast("已停止 3D 试听");
    });

    // 上传按钮 & 拖拽区
    $("#assetUploadBrowseBtn")?.addEventListener("click", () => $("#assetUploadInput")?.click());
    $("#assetUploadInput")?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (f) uploadAssetFile(f);
      e.target.value = "";
    });
    const dz = $("#assetUploadDropzone");
    dz?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("is-dragover");
    });
    dz?.addEventListener("dragleave", () => dz.classList.remove("is-dragover"));
    dz?.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("is-dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) uploadAssetFile(f);
    });

    // 分类胶囊与搜索框
    $("#assetCategoryPills")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-asset-cat]");
      if (!btn) return;
      state.assetCategory = btn.dataset.assetCat || "all";
      $$("#assetCategoryPills [data-asset-cat]").forEach((b) => {
        const on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", String(on));
      });
      renderAssetsView();
    });
    $("#assetsSearchInput")?.addEventListener("input", (e) => {
      state.assetSearch = e.target.value;
      renderAssetsView();
    });

    // 素材卡片内交互：更新空间模式 / 左右耳翻转 / 3D 试听 / 加入编排 / 安全删除
    const handleAssetGridAction = async (e) => {
      const audBtn = e.target.closest("[data-asset-audition]");
      if (audBtn) {
        const asset = state.assets.find((a) => a.asset_id === audBtn.dataset.assetAudition);
        if (asset) await auditionAssetIn3D(asset, { switchToSpatial: false });
        return;
      }
      const addStudioBtn = e.target.closest("[data-asset-add-studio]");
      if (addStudioBtn) {
        const asset = state.assets.find((a) => a.asset_id === addStudioBtn.dataset.assetAddStudio);
        if (!asset) return;
        if (asset.category === "ambience" || asset.spatial_mode === "stereo_bed") {
          state.studio.audio_layers.push({
            source: "asset",
            asset_id: asset.asset_id,
            prompt: "",
            volume_db: -16,
            spatial_mode: asset.spatial_mode || "stereo_bed",
            pan_deg: 0,
            distance_m: 0.6,
            mirror_ears: Boolean(asset.default_mirror_ears),
          });
        } else {
          state.studio.foley_cues.push({
            source: "asset",
            asset_id: asset.asset_id,
            prompt: "",
            category: asset.category || "foley",
            anchor_segment_index: 0,
            anchor_phase: "during",
            pan_start_deg: -60,
            pan_end_deg: -60,
            distance_start_m: 0.22,
            distance_end_m: 0.22,
            spatial_mode: asset.spatial_mode || "hrtf_mono",
            mirror_ears: Boolean(asset.default_mirror_ears),
            gain_db: -6,
          });
        }
        renderDirectorComposer();
        const comp = $("#directorComposer");
        if (comp) comp.open = true;
        showToast(`已将「${asset.title_zh}」加入创作导演台编排`);
        return;
      }
      const mirrorBtn = e.target.closest("[data-asset-mirror]");
      if (mirrorBtn) {
        const assetId = mirrorBtn.dataset.assetMirror;
        const next = mirrorBtn.getAttribute("aria-checked") !== "true";
        mirrorBtn.setAttribute("aria-checked", String(next));
        try {
          const res = await apiRequest("POST", `/api/assets/${encodeURIComponent(assetId)}/update`, {
            default_mirror_ears: next,
          });
          const updated = res?.asset;
          const target = state.assets.find((a) => a.asset_id === assetId);
          if (target) Object.assign(target, updated || { default_mirror_ears: next });
          showToast(next ? "已默认开启此素材左右耳翻转" : "已关闭此素材左右耳翻转");
        } catch (err) {
          mirrorBtn.setAttribute("aria-checked", String(!next));
          showToast(`更新失败：${err.message}`);
        }
        return;
      }
      const delBtn = e.target.closest("[data-asset-delete]");
      if (delBtn) {
        const asset = state.assets.find((a) => a.asset_id === delBtn.dataset.assetDelete);
        if (!asset) return;
        state.pendingDeleteAssetId = asset.asset_id;
        const desc = $("#deleteAssetDesc");
        if (desc) desc.textContent = `确认删除「${asset.title_zh || asset.asset_id}」？将从本地素材库彻底移除该音频文件，此操作不可撤销。`;
        $("#deleteAssetDialog")?.showModal();
        return;
      }
      const dlBtn = e.target.closest("[data-manifest-download]");
      if (dlBtn) {
        const entryId = dlBtn.dataset.manifestDownload;
        dlBtn.disabled = true;
        const prevText = dlBtn.textContent;
        dlBtn.textContent = "正在安全下载…";
        try {
          const res = await apiRequest("POST", "/api/assets/download-manifest", { entry_id: entryId });
          const downloaded = res?.asset;
          if (downloaded?.asset_id) {
            const idx = state.assets.findIndex((a) => a.asset_id === downloaded.asset_id);
            if (idx >= 0) state.assets[idx] = downloaded;
            else state.assets.push(downloaded);
          } else {
            await loadAssets();
          }
          renderAssetsView();
          showToast(`已缓存「${downloaded?.title_zh || entryId}」到本地素材库`);
        } catch (err) {
          dlBtn.disabled = false;
          dlBtn.textContent = prevText;
          showToast(`下载失败：${err.message}`);
        }
      }
    };

    $("#myAssetsGrid")?.addEventListener("click", handleAssetGridAction);
    $("#manifestHrtfGrid")?.addEventListener("click", handleAssetGridAction);
    $("#manifestAudioGrid")?.addEventListener("click", handleAssetGridAction);

    $("#myAssetsGrid")?.addEventListener("change", async (e) => {
      const sel = e.target.closest("[data-asset-spatial-select]");
      if (!sel) return;
      const assetId = sel.dataset.assetSpatialSelect;
      const nextMode = sel.value;
      try {
        const res = await apiRequest("POST", `/api/assets/${encodeURIComponent(assetId)}/update`, {
          spatial_mode: nextMode,
        });
        const target = state.assets.find((a) => a.asset_id === assetId);
        if (target) Object.assign(target, res?.asset || { spatial_mode: nextMode });
        renderAssetsView();
        showToast(`空间模式已切换为「${SPATIAL_MODE_LABELS[nextMode] || nextMode}」`);
      } catch (err) {
        showToast(`更新空间模式失败：${err.message}`);
      }
    });

    // 安全删除素材弹窗
    $("#closeDeleteAssetDialogBtn")?.addEventListener("click", () => $("#deleteAssetDialog")?.close());
    $("#cancelDeleteAssetBtn")?.addEventListener("click", () => $("#deleteAssetDialog")?.close());
    $("#deleteAssetDialog")?.addEventListener("click", (e) => {
      if (e.target === $("#deleteAssetDialog")) $("#deleteAssetDialog").close();
    });
    $("#confirmDeleteAssetBtn")?.addEventListener("click", async () => {
      const assetId = state.pendingDeleteAssetId;
      if (!assetId) return;
      const btn = $("#confirmDeleteAssetBtn");
      if (btn) btn.disabled = true;
      try {
        await apiRequest("DELETE", `/api/assets/${encodeURIComponent(assetId)}`);
        $("#deleteAssetDialog")?.close();
        state.pendingDeleteAssetId = null;
        state.assets = state.assets.filter((a) => a.asset_id !== assetId);
        renderAssetsView();
        showToast("已安全删除素材");
      } catch (err) {
        showToast(`删除素材失败：${err.message}`);
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    // AI 声景现做试听台
    $("#t2aJumpKeyBtn")?.addEventListener("click", () => {
      const entry = SSOT.entries.find((e) => e.id === "ai_soundscape.t2a_api_key");
      if (entry) jumpToCatalogEntry(entry);
    });
    $$("[data-t2a-prompt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ta = $("#t2aPromptInput");
        if (ta) {
          ta.value = btn.dataset.t2aPrompt || "";
          ta.focus();
        }
      });
    });
    $("#t2aLoopToggle")?.addEventListener("click", (e) => {
      const btn = e.currentTarget;
      const next = btn.getAttribute("aria-checked") !== "true";
      btn.setAttribute("aria-checked", String(next));
    });
    $("#t2aGenerateBtn")?.addEventListener("click", async () => {
      const prompt = ($("#t2aPromptInput")?.value || "").trim();
      if (!prompt) {
        showToast("请先输入声景画面描述，或点击上方灵感速填");
        return;
      }
      const btn = $("#t2aGenerateBtn");
      const statusPill = $("#t2aStatusPill");
      const resultCard = $("#t2aResultCard");
      if (btn) btn.disabled = true;
      if (statusPill) statusPill.textContent = "正在生成中…";
      try {
        const res = await apiRequest("POST", "/api/assets/generate-t2a", {
          prompt,
          duration_sec: Math.max(5, Math.min(190, Number($("#t2aDurationInput")?.value) || 30)),
          loop: $("#t2aLoopToggle")?.getAttribute("aria-checked") === "true",
          category: $("#t2aCategorySelect")?.value || "ambience",
          provider: $("#t2aProviderSelect")?.value || state.config.ai_soundscape?.t2a_provider || "elevenlabs_302",
        });
        const asset = res?.asset;
        if (asset?.asset_id) {
          const idx = state.assets.findIndex((a) => a.asset_id === asset.asset_id);
          if (idx >= 0) state.assets[idx] = asset;
          else state.assets.unshift(asset);
          renderAssetsView();
        }
        if (statusPill) statusPill.textContent = res?.cache_hit ? "命中本地缓存" : "生成完成并入库";
        if (resultCard && asset) {
          resultCard.hidden = false;
          resultCard.innerHTML = `
            <div>
              <strong>${esc(asset.title_zh || prompt.slice(0, 28))}</strong>
              <p class="asset-card-sub">${res?.cache_hit ? "命中 SHA-256 磁盘缓存（零消耗）" : "已自动保存到「我的素材与触发音」"}</p>
            </div>
            <div class="asset-audition-actions">
              <button type="button" class="btn btn-primary btn-sm" id="t2aAuditionResultBtn">3D 耳机试听</button>
              <button type="button" class="btn btn-secondary btn-sm" id="t2aViewInMineBtn">在素材库查看</button>
            </div>
          `;
          $("#t2aAuditionResultBtn")?.addEventListener("click", () => auditionAssetIn3D(asset));
          $("#t2aViewInMineBtn")?.addEventListener("click", () => switchAssetTab("mine"));
        }
        showToast("AI 声景已生成并自动入库");
      } catch (err) {
        if (statusPill) statusPill.textContent = "生成未完成";
        if (err.code === "T2A_NOT_CONFIGURED") {
          const notice = $("#t2aKeyNotice");
          if (notice) notice.hidden = false;
        }
        if (resultCard) {
          resultCard.hidden = false;
          resultCard.innerHTML = `
            <div>
              <strong>${esc(err.message)}</strong>
              <p class="asset-card-sub">若尚未填写密钥，可一键跳转至设置填入 302.ai / ElevenLabs / Stability 密钥；亲密人头麦音效推荐直接使用本地素材库。</p>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" id="t2aErrJumpKeyBtn">前往配置密钥</button>
          `;
          $("#t2aErrJumpKeyBtn")?.addEventListener("click", () => {
            const entry = SSOT.entries.find((x) => x.id === "ai_soundscape.t2a_api_key");
            if (entry) jumpToCatalogEntry(entry);
          });
        }
        showToast(`AI 声景生成提示：${err.message}`);
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    // Freesound CC0 在线搜
    $("#freesoundJumpKeyBtn")?.addEventListener("click", () => {
      const entry = SSOT.entries.find((e) => e.id === "ai_soundscape.freesound_api_key");
      if (entry) jumpToCatalogEntry(entry);
    });
    const doFreesoundSearch = async () => {
      const q = ($("#freesoundSearchInput")?.value || "").trim();
      if (!q) {
        showToast("请输入搜索关键词（如 soft rain / fireplace）");
        return;
      }
      const btn = $("#freesoundSearchBtn");
      if (btn) btn.disabled = true;
      try {
        const res = await apiRequest("GET", `/api/assets/freesound/search?q=${encodeURIComponent(q)}`);
        if (res?.configured === false) {
          const notice = $("#freesoundKeyNotice");
          if (notice) notice.hidden = false;
          showToast(res.message || "请先配置 Freesound API Key");
          state.freesoundResults = [];
        } else {
          state.freesoundResults = Array.isArray(res?.clips)
            ? res.clips
            : Array.isArray(res?.results)
              ? res.results
              : [];
          showToast(`找到 ${state.freesoundResults.length} 条 CC0 实录音频`);
        }
        renderFreesoundResults();
      } catch (err) {
        showToast(`搜索 Freesound 失败：${err.message}`);
      } finally {
        if (btn) btn.disabled = false;
      }
    };
    $("#freesoundSearchBtn")?.addEventListener("click", doFreesoundSearch);
    $("#freesoundSearchInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        doFreesoundSearch();
      }
    });
    $("#freesoundResultsGrid")?.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-freesound-cache]");
      if (!btn) return;
      const clip = state.freesoundResults[Number(btn.dataset.freesoundCache)];
      if (!clip) return;
      btn.disabled = true;
      btn.textContent = "缓存中…";
      try {
        const res = await apiRequest("POST", "/api/assets/freesound/cache", { clip });
        const cached = res?.asset;
        if (cached?.asset_id) {
          const idx = state.assets.findIndex((a) => a.asset_id === cached.asset_id);
          if (idx >= 0) state.assets[idx] = cached;
          else state.assets.unshift(cached);
          renderAssetsView();
        }
        btn.textContent = "已入库";
        showToast(`已缓存「${cached?.title_zh || clip.name}」到素材库`);
      } catch (err) {
        btn.disabled = false;
        btn.textContent = "一键缓存到素材库";
        showToast(`缓存失败：${err.message}`);
      }
    });
  }

  // ==========================================================================
  // 9. 视图 4：全部配置（8 大分组 · 73/73 SSOT 动态渲染 + 校验 + 防抖保存）
  // ==========================================================================
  function getConfigByDotted(dotted) {
    const [sec, key] = dotted.split(".");
    return state.config?.[sec]?.[key];
  }

  function setConfigByDotted(dotted, value) {
    const [sec, key] = dotted.split(".");
    if (!state.config[sec]) state.config[sec] = {};
    state.config[sec][key] = value;
  }

  function setSavePill(kind, text) {
    const pill = $("#configSavePill");
    if (!pill) return;
    pill.className = `pill ${kind}`;
    pill.textContent = text;
  }

  function isSecretKey(dotted) {
    return SECRET_KEYS.includes(dotted);
  }

  function getSecretCapsuleState(dotted) {
    const meta = state.secrets[dotted] || { configured: false, last4: "", masked: "" };
    const draft = state.secretDrafts[dotted] || { draftValue: "", pendingClear: false, revealDraft: false };
    if (draft.pendingClear) {
      return {
        mode: "pending_clear",
        pillClass: "pill-risk",
        pillText: "待清除（保存后生效）",
        meta,
        draft,
      };
    }
    if (draft.draftValue.trim().length > 0) {
      return {
        mode: "pending_save",
        pillClass: "pill-warn",
        pillText: "待保存新密钥",
        meta,
        draft,
      };
    }
    if (meta.configured) {
      const tail = meta.last4 || String(meta.masked || "").slice(-4) || "****";
      return {
        mode: "saved",
        pillClass: "pill-ok",
        pillText: `已安全保存（尾号 ${tail}）`,
        meta,
        draft,
      };
    }
    return {
      mode: "unconfigured",
      pillClass: "pill-neutral",
      pillText: "未配置",
      meta,
      draft,
    };
  }

  function renderSecretCapsuleHtml(dotted, spec, controlId) {
    const st = getSecretCapsuleState(dotted);
    const { mode, pillClass, pillText, meta, draft } = st;
    const hasDraft = draft.draftValue.length > 0;
    const inputType = hasDraft && draft.revealDraft ? "text" : "password";
    const placeholder =
      mode === "pending_clear"
        ? "点击保存后将彻底清除已保存密钥"
        : mode === "saved"
          ? "已安全保存（留空不变；输入新密钥可覆盖）"
          : "粘贴 API Key（保存后永不回显明文）";

    return `
      <div class="secret-capsule" data-secret-capsule="${esc(dotted)}" data-secret-state="${esc(mode)}">
        <div class="secret-capsule-status">
          <span class="pill ${pillClass}" data-secret-badge="${esc(dotted)}">${esc(pillText)}</span>
          ${mode === "saved" && meta.masked ? `<span class="pill pill-neutral mono-stat" data-secret-mask="${esc(dotted)}">${esc(meta.masked)}</span>` : ""}
        </div>
        <div class="secret-capsule-input-row">
          <input
            type="${inputType}"
            id="${esc(controlId)}"
            value="${esc(draft.draftValue)}"
            placeholder="${esc(placeholder)}"
            autocomplete="new-password"
            spellcheck="false"
            data-secret-input="${esc(dotted)}"
            ${mode === "pending_clear" ? "disabled" : ""}
          >
          <button
            type="button"
            class="secret-eye-btn"
            data-secret-reveal="${esc(dotted)}"
            aria-label="切换显示刚输入的未保存密钥"
            aria-pressed="${Boolean(hasDraft && draft.revealDraft)}"
            ${!hasDraft || mode === "pending_clear" ? "disabled" : ""}
            title="仅可查看刚输入的未保存文本，已保存密钥永不回显"
          >${hasDraft && draft.revealDraft ? "隐藏" : "预览"}</button>
        </div>
        <div class="secret-capsule-actions">
          <span class="setting-bounds-note">${mode === "saved" ? "留空保存绝不覆盖已有密钥" : mode === "pending_save" ? "仅本次未保存文本可预览" : mode === "pending_clear" ? "点击保存后彻底擦除密钥" : "支持 302.ai / 官方密钥"}</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${mode === "pending_save" ? `<button type="button" class="btn btn-ghost btn-sm" data-secret-cancel-draft="${esc(dotted)}">取消输入</button>` : ""}
            ${mode === "pending_clear" ? `<button type="button" class="btn btn-secondary btn-sm" data-secret-undo-clear="${esc(dotted)}">撤销清除</button>` : ""}
            ${(mode === "saved" || (mode === "pending_save" && meta.configured)) ? `<button type="button" class="btn btn-danger btn-sm" data-secret-clear="${esc(dotted)}">清除密钥</button>` : ""}
          </div>
        </div>
      </div>
    `;
  }

  function refreshSecretCapsuleDom(dotted) {
    const capsule = $(`[data-secret-capsule="${CSS.escape(dotted)}"]`);
    if (!capsule) return;
    const [sec, key] = dotted.split(".");
    const spec = SSOT.schema?.[sec]?.items?.[key] || {};
    const controlId = `ctrl-${sec}-${key}`;
    const wasFocused = document.activeElement?.dataset?.secretInput === dotted;
    const selStart = wasFocused ? document.activeElement.selectionStart : null;
    const wrap = capsule.parentElement;
    if (!wrap) return;
    wrap.innerHTML = renderSecretCapsuleHtml(dotted, spec, controlId);
    if (wasFocused) {
      const nextInput = $(`[data-secret-input="${CSS.escape(dotted)}"]`);
      if (nextInput && !nextInput.disabled) {
        nextInput.focus();
        if (typeof selStart === "number") {
          try { nextInput.setSelectionRange(selStart, selStart); } catch (_) {}
        }
      }
    }
  }

  function refreshAllSecretCapsules() {
    for (const k of SECRET_KEYS) refreshSecretCapsuleDom(k);
    updateAssetKeyNotices();
  }

  function mergeSecretsIntoState(incomingSecrets) {
    if (!incomingSecrets || typeof incomingSecrets !== "object") return;
    for (const k of SECRET_KEYS) {
      if (incomingSecrets[k] && typeof incomingSecrets[k] === "object") {
        const s = incomingSecrets[k];
        state.secrets[k] = {
          configured: Boolean(s.configured),
          last4: String(s.last4 || ""),
          masked: String(s.masked || (s.configured && s.last4 ? `****${s.last4}` : "")),
        };
      }
    }
  }

  function hasPendingSecretChanges() {
    return SECRET_KEYS.some((k) => {
      const d = state.secretDrafts[k];
      return Boolean(d && (d.pendingClear || d.draftValue.trim().length > 0));
    });
  }

  function formatSliderUnitTag(dotted, val, unit) {
    if (dotted === "video_delivery.max_chat_file_mb" && Number(val) <= 0) {
      return "不设限";
    }
    return unit;
  }

  function formatSliderBoundsNote(dotted, spec, val, unit) {
    const { min, max } = spec.slider;
    const num = Number(val);
    if (dotted === "video_delivery.max_chat_file_mb") {
      const modeText =
        !Number.isFinite(num) || num <= 0
          ? "当前：不人为设限（遵循平台真实上限）"
          : `当前：主动限制 ${num} MB`;
      return `${modeText} · 范围 ${min} – ${max} ${unit} · 默认 0（不设限）`;
    }
    if (dotted === "subtitles_visual.bokeh_density") {
      const modeText =
        !Number.isFinite(num) || num <= 0 ? "当前：已关闭（静谧无光斑）" : `当前：密度 ${num}`;
      return `${modeText} · 范围 ${min} – ${max} · 默认 0`;
    }
    return `范围 ${min} – ${max}${unit ? ` ${unit}` : ""} · 默认 ${spec.default}`;
  }

  function syncSliderDisplayDom(dotted, val) {
    const [sec, key] = dotted.split(".");
    const spec = SSOT.schema?.[sec]?.items?.[key];
    if (!spec?.slider) return;
    const unit = SSOT.units[dotted] || "";
    const noteEl = $(`[data-bounds-note="${CSS.escape(dotted)}"]`);
    if (noteEl) noteEl.textContent = formatSliderBoundsNote(dotted, spec, val, unit);
    const unitEl = $(`[data-unit-tag="${CSS.escape(dotted)}"]`);
    if (unitEl) unitEl.textContent = formatSliderUnitTag(dotted, val, unit);
  }

  function renderSettingsView() {
    const tocList = $("#settingsTocList");
    const container = $("#settingsSections");
    if (!tocList || !container) return;

    const navSettingCount = $("#navSettingCount");
    if (navSettingCount) navSettingCount.textContent = String(SSOT.settingCount);
    const visCount = $("#settingsVisibleCount");
    if (visCount) visCount.textContent = `显示 ${SSOT.settingCount} / ${SSOT.settingCount} 项`;

    tocList.innerHTML = SSOT.sections.map((sec, i) => `
      <button type="button" class="toc-btn ${i === 0 ? "is-active" : ""}" data-jump-section="${esc(sec.id)}">
        <span>${esc(sec.title_zh)}</span>
        <span class="toc-count">${sec.keys.length}</span>
      </button>
    `).join("");

    // 构建 TTS Provider datalist
    let datalistHtml = `<datalist id="ttsProviderDatalist">${state.ttsProviders.map((p) => `<option value="${esc(p.id)}">${esc(p.type || p.id)}</option>`).join("")}</datalist>`;

    const sectionsHtml = SSOT.sections.map((sec) => {
      const secSpec = SSOT.schema[sec.id];
      const itemsHtml = sec.keys.map((key) => {
        const dotted = `${sec.id}.${key}`;
        const spec = secSpec.items[key];
        const val = getConfigByDotted(dotted) ?? spec.default;
        const unit = SSOT.units[dotted] || "";
        const controlId = `ctrl-${sec.id}-${key}`;
        const anchorId = `setting-${sec.id}-${key}`;

        let controlHtml = "";
        if (spec.secret || isSecretKey(dotted)) {
          controlHtml = renderSecretCapsuleHtml(dotted, spec, controlId);
        } else if (spec.type === "bool") {
          controlHtml = `
            <button type="button" class="toggle-switch" id="${esc(controlId)}" role="switch" aria-checked="${Boolean(val)}" aria-label="${esc(spec.description)}" data-config-input="${esc(dotted)}" data-config-type="bool">
              <span class="switch-track"></span>
            </button>
          `;
        } else if (Array.isArray(spec.options) && spec.options.length) {
          const labels = Array.isArray(spec.labels) ? spec.labels : [];
          controlHtml = `
            <select id="${esc(controlId)}" data-config-input="${esc(dotted)}" data-config-type="${esc(spec.type)}">
              ${spec.options.map((opt, idx) => `<option value="${esc(String(opt))}" ${String(opt) === String(val) ? "selected" : ""}>${esc(labels[idx] || String(opt))}</option>`).join("")}
            </select>
          `;
        } else if ((spec.type === "int" || spec.type === "float") && spec.slider) {
          const { min, max, step } = spec.slider;
          const unitDisplay = formatSliderUnitTag(dotted, val, unit);
          const boundsDisplay = formatSliderBoundsNote(dotted, spec, val, unit);
          controlHtml = `
            <div class="setting-slider-group">
              <input type="range" min="${min}" max="${max}" step="${step}" value="${val}" data-config-slider="${esc(dotted)}" aria-label="${esc(spec.description)} 滑块">
              <input type="number" id="${esc(controlId)}" min="${min}" max="${max}" step="${step}" value="${val}" data-config-input="${esc(dotted)}" data-config-type="${esc(spec.type)}">
              ${unit ? `<span class="unit-tag" data-unit-tag="${esc(dotted)}">${esc(unitDisplay)}</span>` : `<span></span>`}
            </div>
            <span class="setting-bounds-note mono-stat" data-bounds-note="${esc(dotted)}">${esc(boundsDisplay)}</span>
          `;
        } else if (spec.type === "int" || spec.type === "float") {
          const minAttr = spec.min !== undefined && spec.min !== null ? ` min="${spec.min}"` : "";
          const maxAttr = spec.max !== undefined && spec.max !== null ? ` max="${spec.max}"` : "";
          const stepVal = spec.step ?? (spec.type === "int" ? 1 : 0.1);
          const boundsText =
            spec.min !== undefined && spec.min !== null && (spec.max === undefined || spec.max === null)
              ? `最小 ${spec.min}${unit ? ` ${unit}` : ""} · 不设硬上限 · 默认 ${spec.default}`
              : `默认 ${spec.default}${unit ? ` ${unit}` : ""}`;
          controlHtml = `
            <div class="input-with-unit">
              <input type="number" id="${esc(controlId)}"${minAttr}${maxAttr} step="${stepVal}" value="${val}" data-config-input="${esc(dotted)}" data-config-type="${esc(spec.type)}">
              ${unit ? `<span class="unit-tag">${esc(unit)}</span>` : ""}
            </div>
            <span class="setting-bounds-note mono-stat">${esc(boundsText)}</span>
          `;
        } else if (spec.type === "list") {
          const arr = Array.isArray(val) ? val : [];
          controlHtml = `
            <div class="list-editor">
              <input type="text" id="${esc(controlId)}" value="${esc(arr.join(", "))}" placeholder="多个 ID 请用英文逗号分隔，例如 backup_tts_1, backup_tts_2" data-config-input="${esc(dotted)}" data-config-type="list">
              <div class="list-chips" data-list-chips="${esc(dotted)}">
                ${arr.length ? arr.map((x) => `<span class="pill pill-neutral mono-stat">${esc(x)}</span>`).join("") : `<span class="setting-bounds-note">留空则仅使用主通道</span>`}
              </div>
            </div>
          `;
        } else if (dotted === "cep.cover_image_route") {
          controlHtml = `
            <div class="cep-route-control-wrap">
              <select id="${esc(controlId)}" data-config-input="${esc(dotted)}" data-config-type="string" aria-label="${esc(spec.description)}">
                ${buildCepImageRouteOptionsHtml(val ?? "auto")}
              </select>
              <button type="button" class="btn btn-ghost btn-sm cep-route-refresh-btn" data-refresh-cep-routes="1" title="刷新陪伴生图线路列表" aria-label="刷新陪伴生图线路列表">刷新</button>
            </div>
          `;
        } else {
          const listAttr = spec._special === "select_provider_tts" ? ` list="ttsProviderDatalist"` : "";
          controlHtml = `
            <input type="text" id="${esc(controlId)}" value="${esc(val ?? "")}" placeholder="留空则使用默认策略"${listAttr} data-config-input="${esc(dotted)}" data-config-type="string">
          `;
        }

        return `
          <div class="setting-row" id="${esc(anchorId)}" data-setting-key="${esc(dotted)}">
            <div class="setting-copy">
              <div class="setting-title-line">
                <label for="${esc(controlId)}">${esc(spec.description)}</label>
                <code class="setting-key-code">${esc(key)}</code>
                ${unit && !spec.slider && spec.type !== "int" && spec.type !== "float" ? `<span class="unit-tag">${esc(unit)}</span>` : ""}
              </div>
              <p class="setting-hint">${esc(spec.hint || "")}</p>
              <p class="setting-error" data-error-for="${esc(dotted)}" hidden></p>
            </div>
            <div class="setting-control">
              ${controlHtml}
            </div>
          </div>
        `;
      }).join("");

      return `
        <section class="settings-section-card" id="section-${esc(sec.id)}" data-section-id="${esc(sec.id)}">
          <div class="settings-section-head">
            <div>
              <h2>${esc(sec.title_zh)}</h2>
              <p>${esc(sec.hint_zh || "")}</p>
            </div>
            <span class="pill pill-neutral mono-stat">${sec.keys.length} 项</span>
          </div>
          <div class="settings-items-grid">${itemsHtml}</div>
        </section>
      `;
    }).join("");

    container.innerHTML = datalistHtml + sectionsHtml;
  }

  function syncSettingsDomFromState() {
    for (const sec of SSOT.sections) {
      for (const key of sec.keys) {
        const dotted = `${sec.id}.${key}`;
        const spec = SSOT.schema[sec.id].items[key];
        const val = getConfigByDotted(dotted) ?? spec.default;
        const ctrl = $(`[data-config-input="${CSS.escape(dotted)}"]`);
        if (!ctrl) continue;
        if (spec.type === "bool") {
          ctrl.setAttribute("aria-checked", String(Boolean(val)));
        } else if (spec.type === "list") {
          const arr = Array.isArray(val) ? val : [];
          ctrl.value = arr.join(", ");
          const chips = $(`[data-list-chips="${CSS.escape(dotted)}"]`);
          if (chips) {
            chips.innerHTML = arr.length
              ? arr.map((x) => `<span class="pill pill-neutral mono-stat">${esc(x)}</span>`).join("")
              : `<span class="setting-bounds-note">留空则仅使用主通道</span>`;
          }
        } else {
          ctrl.value = String(val ?? "");
          const slider = $(`[data-config-slider="${CSS.escape(dotted)}"]`);
          if (slider) {
            slider.value = String(val ?? "");
            syncSliderDisplayDom(dotted, val);
          }
        }
      }
    }
    // 同步双耳视图里的快捷推子
    const pw = $("#mixerPanWidth");
    const wm = $("#mixerWarmth");
    const ds = $("#mixerDeesser");
    if (pw) {
      pw.value = String(state.config.binaural?.pan_width_scale ?? 1);
      $("#mixerPanWidthVal").textContent = `${Number(pw.value).toFixed(2)}×`;
    }
    if (wm) {
      wm.value = String(state.config.binaural?.proximity_warmth_db ?? 3);
      $("#mixerWarmthVal").textContent = `${Number(wm.value).toFixed(1)} dB`;
    }
    if (ds) {
      ds.value = String(state.config.binaural?.deesser_strength ?? 0.55);
      $("#mixerDeesserVal").textContent = Number(ds.value).toFixed(2);
    }
    setPannerPosition(
      state.panner.azimuthDeg,
      Number(state.config.binaural?.default_distance_m ?? 0.28),
      Number(state.config.binaural?.default_elevation_deg ?? 0)
    );
    syncSpatialAcousticsDom();
    syncCepCoverRouteSelects();
    refreshAllSecretCapsules();
  }

  function validateSetting(dotted, rawValue) {
    const [sec, key] = dotted.split(".");
    const spec = SSOT.schema?.[sec]?.items?.[key];
    if (!spec) return { ok: true, value: rawValue };

    if (spec.type === "bool") return { ok: true, value: Boolean(rawValue) };
    if (spec.type === "list") {
      const list = Array.isArray(rawValue)
        ? rawValue
        : String(rawValue || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      return { ok: true, value: list };
    }
    if (spec.type === "int" || spec.type === "float") {
      const trimmed = String(rawValue ?? "").trim();
      if (trimmed === "" || rawValue === null || rawValue === undefined) {
        return { ok: false, message: "请输入有效数值" };
      }
      if (spec.type === "int" && !/^[+-]?\d+$/.test(trimmed)) {
        return { ok: false, message: "请输入整数" };
      }
      const num = Number(trimmed);
      if (!Number.isFinite(num) || (spec.type === "int" && !Number.isInteger(num))) {
        return { ok: false, message: spec.type === "int" ? "请输入整数" : "请输入合法数字" };
      }
      if (spec.slider) {
        if (num < spec.slider.min || num > spec.slider.max) {
          return { ok: false, message: `数值必须在 ${spec.slider.min} 至 ${spec.slider.max} 之间` };
        }
      } else {
        if (spec.min !== undefined && spec.min !== null && num < Number(spec.min)) {
          return { ok: false, message: `数值不能小于 ${spec.min}` };
        }
        if (spec.max !== undefined && spec.max !== null && num > Number(spec.max)) {
          return { ok: false, message: `数值不能大于 ${spec.max}` };
        }
      }
      if (Array.isArray(spec.options) && spec.options.length && !spec.options.includes(num)) {
        return { ok: false, message: `仅支持选项：${spec.options.join(" / ")}` };
      }
      return { ok: true, value: num };
    }
    if (Array.isArray(spec.options) && spec.options.length && !spec.options.includes(String(rawValue))) {
      return { ok: false, message: `请选择有效选项` };
    }
    return { ok: true, value: String(rawValue ?? "") };
  }

  function showFieldError(dotted, message) {
    const el = $(`[data-error-for="${CSS.escape(dotted)}"]`);
    if (!el) return;
    if (message) {
      el.textContent = message;
      el.hidden = false;
      state.validationErrors[dotted] = message;
    } else {
      el.textContent = "";
      el.hidden = true;
      delete state.validationErrors[dotted];
    }
  }

  function queueConfigUpdate(dotted, rawValue) {
    const check = validateSetting(dotted, rawValue);
    if (!check.ok) {
      showFieldError(dotted, check.message);
      setSavePill("pill-risk", "存在校验错误");
      return;
    }
    showFieldError(dotted, "");
    setConfigByDotted(dotted, check.value);
    state.dirtyUpdates[dotted] = check.value;

    if (Object.keys(state.validationErrors).length) {
      setSavePill("pill-risk", "存在校验错误");
      return;
    }
    setSavePill("pill-warn", "有未保存修改");
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => flushConfigSave(false), 600);
  }

  async function flushConfigSave(manual = false) {
    clearTimeout(state.saveTimer);
    if (Object.keys(state.validationErrors).length) {
      setSavePill("pill-risk", "请先修正校验错误");
      if (manual) showToast("请先修正标红的参数区间错误");
      return;
    }
    const updates = {};
    for (const [k, v] of Object.entries(state.dirtyUpdates)) {
      // 严禁把空白密钥写入 updates 覆盖已保存密钥
      if (isSecretKey(k)) continue;
      updates[k] = v;
    }
    const clearSecrets = [];
    const savedNewSecrets = {};
    for (const sk of SECRET_KEYS) {
      const draft = state.secretDrafts[sk];
      if (!draft) continue;
      if (draft.pendingClear) {
        clearSecrets.push(sk);
      } else if (draft.draftValue.trim().length > 0) {
        updates[sk] = draft.draftValue.trim();
        savedNewSecrets[sk] = draft.draftValue.trim();
      }
    }

    if (!Object.keys(updates).length && !clearSecrets.length) {
      setSavePill("pill-ok", "已同步");
      if (manual) showToast("当前配置已是最新，无需重复保存");
      return;
    }
    setSavePill("pill-accent", "保存中…");
    try {
      const payload = { updates };
      if (clearSecrets.length) payload.clear_secrets = clearSecrets;
      const res = await apiRequest("POST", "/api/config", payload);
      state.dirtyUpdates = {};

      // 更新四态密钥元数据并清空本地未保存草稿
      if (res?.secrets) {
        mergeSecretsIntoState(res.secrets);
      } else {
        for (const sk of clearSecrets) {
          state.secrets[sk] = { configured: false, last4: "", masked: "" };
        }
        for (const [sk, rawVal] of Object.entries(savedNewSecrets)) {
          const tail = rawVal.slice(-4);
          state.secrets[sk] = { configured: true, last4: tail, masked: `****${tail}` };
        }
      }
      for (const sk of SECRET_KEYS) {
        state.secretDrafts[sk] = { draftValue: "", pendingClear: false, revealDraft: false };
      }

      if (res?.config) {
        mergeConfigIntoState(res.config);
      }
      syncSettingsDomFromState();
      setSavePill("pill-ok", "已保存");
      if (manual) showToast("配置已保存并立即生效");
    } catch (err) {
      setSavePill("pill-risk", "保存失败");
      showToast(`配置保存失败：${err.message}`);
    }
  }

  function applySettingsInlineFilter(query) {
    const q = String(query || "").trim();
    const countEl = $("#settingsVisibleCount");
    if (!q) {
      $$(".setting-row").forEach((r) => { r.hidden = false; });
      $$(".settings-section-card").forEach((s) => { s.hidden = false; });
      if (countEl) countEl.textContent = `显示 ${SSOT.settingCount} / ${SSOT.settingCount} 项`;
      return;
    }
    const matches = new Set(searchEngine.search(q, { kind: "setting", limit: 120 }).map((r) => r.entry.id));
    let shown = 0;
    $$(".settings-section-card").forEach((secCard) => {
      let secShown = 0;
      $$(".setting-row", secCard).forEach((row) => {
        const hit = matches.has(row.dataset.settingKey);
        row.hidden = !hit;
        if (hit) {
          secShown++;
          shown++;
        }
      });
      secCard.hidden = secShown === 0;
    });
    if (countEl) countEl.textContent = `显示 ${shown} / ${SSOT.settingCount} 项`;
  }

  function bindSettingsEvents() {
    $("#settingsTocList")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-jump-section]");
      if (!btn) return;
      const secId = btn.dataset.jumpSection;
      $$(".toc-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      const target = $(`[data-section-id="${CSS.escape(secId)}"]`);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        highlightSearchTarget(target);
      }
    });

    $("#settingsInlineFilter")?.addEventListener("input", (e) => {
      applySettingsInlineFilter(e.target.value);
    });

    $("#settingsSections")?.addEventListener("click", (e) => {
      // 四态安全密钥胶囊操作按钮
      const clearBtn = e.target.closest("[data-secret-clear]");
      if (clearBtn) {
        const k = clearBtn.dataset.secretClear;
        state.secretDrafts[k] = { draftValue: "", pendingClear: true, revealDraft: false };
        refreshSecretCapsuleDom(k);
        setSavePill("pill-warn", "有未保存修改");
        return;
      }
      const undoClearBtn = e.target.closest("[data-secret-undo-clear]");
      if (undoClearBtn) {
        const k = undoClearBtn.dataset.secretUndoClear;
        state.secretDrafts[k] = { draftValue: "", pendingClear: false, revealDraft: false };
        refreshSecretCapsuleDom(k);
        if (!Object.keys(state.dirtyUpdates).length && !hasPendingSecretChanges()) {
          setSavePill("pill-ok", "已同步");
        }
        return;
      }
      const cancelDraftBtn = e.target.closest("[data-secret-cancel-draft]");
      if (cancelDraftBtn) {
        const k = cancelDraftBtn.dataset.secretCancelDraft;
        state.secretDrafts[k] = { draftValue: "", pendingClear: false, revealDraft: false };
        refreshSecretCapsuleDom(k);
        if (!Object.keys(state.dirtyUpdates).length && !hasPendingSecretChanges()) {
          setSavePill("pill-ok", "已同步");
        }
        return;
      }
      const revealBtn = e.target.closest("[data-secret-reveal]");
      if (revealBtn && !revealBtn.disabled) {
        const k = revealBtn.dataset.secretReveal;
        const d = state.secretDrafts[k];
        if (d && d.draftValue.length > 0 && !d.pendingClear) {
          d.revealDraft = !d.revealDraft;
          refreshSecretCapsuleDom(k);
        }
        return;
      }

      const refreshRoutesBtn = e.target.closest("[data-refresh-cep-routes]");
      if (refreshRoutesBtn) {
        loadCepImageRoutes().then(() => showToast("已刷新陪伴生图线路列表"));
        return;
      }

      const sw = e.target.closest('button[role="switch"][data-config-input]');
      if (!sw) return;
      const next = sw.getAttribute("aria-checked") !== "true";
      sw.setAttribute("aria-checked", String(next));
      queueConfigUpdate(sw.dataset.configInput, next);
    });

    $("#settingsSections")?.addEventListener("input", (e) => {
      const secretInput = e.target.closest("[data-secret-input]");
      if (secretInput) {
        const k = secretInput.dataset.secretInput;
        const d = state.secretDrafts[k] || { draftValue: "", pendingClear: false, revealDraft: false };
        const prevEmpty = d.draftValue.length === 0;
        d.draftValue = secretInput.value;
        d.pendingClear = false;
        if (d.draftValue.length === 0) d.revealDraft = false;
        state.secretDrafts[k] = d;
        const nowEmpty = d.draftValue.length === 0;
        // 仅在状态跃迁时重绘胶囊，保持连续打字光标丝滑不跳动
        if (prevEmpty !== nowEmpty) {
          refreshSecretCapsuleDom(k);
        }
        if (hasPendingSecretChanges() || Object.keys(state.dirtyUpdates).length) {
          setSavePill("pill-warn", "有未保存修改");
        } else {
          setSavePill("pill-ok", "已同步");
        }
        return;
      }

      const slider = e.target.closest("[data-config-slider]");
      if (slider) {
        const dotted = slider.dataset.configSlider;
        const numInput = $(`[data-config-input="${CSS.escape(dotted)}"]`);
        if (numInput) numInput.value = slider.value;
        syncSliderDisplayDom(dotted, slider.value);
        queueConfigUpdate(dotted, slider.value);
        return;
      }
      const ctrl = e.target.closest("[data-config-input]");
      if (!ctrl || ctrl.dataset.configType === "bool") return;
      const dotted = ctrl.dataset.configInput;
      if (ctrl.dataset.configType === "int" || ctrl.dataset.configType === "float") {
        const linkedSlider = $(`[data-config-slider="${CSS.escape(dotted)}"]`);
        if (linkedSlider && Number.isFinite(Number(ctrl.value))) linkedSlider.value = ctrl.value;
        syncSliderDisplayDom(dotted, ctrl.value);
      }
      if (ctrl.dataset.configType === "list") {
        const arr = String(ctrl.value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
        const chips = $(`[data-list-chips="${CSS.escape(dotted)}"]`);
        if (chips) {
          chips.innerHTML = arr.length
            ? arr.map((x) => `<span class="pill pill-neutral mono-stat">${esc(x)}</span>`).join("")
            : `<span class="setting-bounds-note">留空则仅使用主通道</span>`;
        }
      }
      queueConfigUpdate(dotted, ctrl.value);
    });

    $("#settingsSections")?.addEventListener("change", (e) => {
      const sel = e.target.closest("select[data-config-input]");
      if (!sel) return;
      queueConfigUpdate(sel.dataset.configInput, sel.value);
    });

    $("#saveConfigNowBtn")?.addEventListener("click", () => flushConfigSave(true));

    $("#resetDefaultsBtn")?.addEventListener("click", async () => {
      state.config = cloneDeep(SSOT.defaultConfig);
      state.validationErrors = {};
      $$(".setting-error").forEach((el) => { el.hidden = true; el.textContent = ""; });
      syncSettingsDomFromState();
      const updates = {};
      for (const sec of SSOT.sections) {
        for (const key of sec.keys) {
          const dotted = `${sec.id}.${key}`;
          // 恢复出厂默认绝不静默清空已安全保存的外部 API 密钥
          if (isSecretKey(dotted)) continue;
          updates[dotted] = cloneDeep(SSOT.defaultConfig[sec.id][key]);
        }
      }
      state.dirtyUpdates = updates;
      await flushConfigSave(true);
    });
  }

  // ==========================================================================
  // 10. 视图 5：陪伴联动（CEP v2.5 独立满血 / 热升级状态卡）
  // ==========================================================================
  const CEP_CAPABILITY_META = [
    { key: "role_identity.read", title: "角色人设继承", configKey: "cep.inherit_role_identity", desc: "自动读取陪伴角色称呼、口吻与人设标签，使双语耳语台本更贴合角色性格。" },
    { key: "role_context.read", title: "实时心境感知", configKey: "cep.inherit_role_identity", desc: "感知当前陪伴心境与互动语境，柔顺调整哄睡或早安剧本情绪。" },
    { key: "media.image.generate", title: "角色一致专属封面", configKey: "cep.auto_generate_role_cover", desc: "调用陪伴画图引擎生成角色夜景封面；独立模式下自动使用高颜值程序化星光封面。" },
    { key: "activity_lease.manage", title: "共听忙碌防打扰租约", configKey: "cep.acquire_activity_lease", desc: "制作与共听 ASMR 期间挂起主动消息租约，避免突兀提醒打破入睡氛围。" },
    { key: "afterglow.record", title: "温柔余韵私聊衔接", configKey: "cep.record_afterglow_on_complete", desc: "作品完成或共听后记录温柔余韵，让后续私聊自然承接耳畔陪伴感。" },
    { key: "register_capability_panel", title: "陪伴小屋快捷入口", configKey: "cep.register_companion_panel", desc: "在陪伴小屋热挂载「陪伴ASMR」快捷入口；卸载本插件即刻零残留消失。" },
  ];

  function renderCepPanel() {
    const hero = $("#cepHeroCard");
    const grid = $("#cepCapabilityGrid");
    const dot = $("#navCepDot");
    if (!hero || !grid) return;

    const cep = state.cepStatus || {};
    const connected = Boolean(cep.connected);
    const caps = cep.capabilities || {};
    const capDetails = cep.capability_details || {};
    const isCapGranted = (capKey) => {
      if (!connected) return false;
      if (capDetails[capKey] && typeof capDetails[capKey].granted === "boolean") {
        return capDetails[capKey].granted;
      }
      return Boolean(caps[capKey]);
    };
    const windowCapKeys = [
      "role_identity.read",
      "role_context.read",
      "media.image.generate",
      "activity_lease.manage",
      "afterglow.record",
    ];
    const anyWindowGranted = windowCapKeys.some((k) => isCapGranted(k));
    const authStatus = !connected
      ? "standalone"
      : (cep.authorization_status || (anyWindowGranted ? "authorized" : "needs_authorization"));
    const needsAuth = connected && authStatus === "needs_authorization";
    const isAuthorized = connected && authStatus === "authorized";

    if (dot) {
      dot.classList.toggle("is-connected", isAuthorized);
      dot.classList.toggle("is-warn", needsAuth);
    }

    const roleName = cep.active_role?.display_name || cep.active_role?.role_id || "已绑定角色";
    const roleId = cep.active_role?.role_id || "";
    const winCount = Number(cep.authorized_windows_count || (isAuthorized ? 1 : 0));
    const leaseHeld = Boolean(cep.active_lease?.held);

    if (isAuthorized) {
      hero.innerHTML = `
        <div class="cep-status-main">
          <div class="cep-badge-orb is-connected" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
          </div>
          <div class="cep-status-copy">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span class="pill pill-ok">CEP v${esc(cep.protocol_version || "2.5")} 已联动</span>
              <span class="pill ${leaseHeld ? "pill-warn" : "pill-neutral"}">${leaseHeld ? "忙碌防打扰租约生效中" : `已授权 ${winCount} 个私聊窗口`}</span>
            </div>
            <h2>已与「我会永远陪着你」完成授权连接</h2>
            <p>所有已勾选的纯字典安全边界能力已就绪，创作 ASMR 时将自动继承当前陪伴角色人设、生成专属角色封面并记录温柔余韵。</p>
          </div>
        </div>
        <div class="cep-role-pillbox">
          <span class="eyebrow">当前联动角色</span>
          <strong style="font-size:18px;color:var(--t-text-strong);">${esc(roleName)}</strong>
          <span class="mono-stat" style="font-size:12px;color:var(--t-text-faint);">${roleId ? `ID: ${esc(roleId)}` : `已绑定私聊窗口 × ${winCount}`}</span>
        </div>
      `;
    } else if (needsAuth) {
      const multiWindowHint = cep.authorization_error === "ambiguous_target";
      hero.innerHTML = `
        <div class="cep-status-main">
          <div class="cep-badge-orb is-warn" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
          </div>
          <div class="cep-status-copy">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span class="pill pill-warn">待在「陪伴小屋 → 外部插件授权」勾选私聊窗口</span>
              <span class="pill pill-neutral">CEP v${esc(cep.protocol_version || "2.5")} 已发现宿主</span>
            </div>
            <h2>已连接陪伴内核，尚待授予私聊窗口权限</h2>
            <p>${multiWindowHint
              ? "检测到多个已授权私聊窗口，创作时将按具体聊天会话自动匹配角色；如需在画廊默认显示单个角色，请在陪伴小屋确认目标窗口。"
              : "CEP v2.5 遵循默认拒绝安全边界：请前往「陪伴小屋 → 外部插件授权」勾选本插件的私聊窗口与能力（含 artifacts.read），保存后点击「重新检测连接」即可解锁角色身份与专属封面。"}</p>
          </div>
        </div>
        <div class="cep-role-pillbox is-warn">
          <span class="eyebrow">窗口授权状态</span>
          <strong style="font-size:16px;color:var(--t-text-strong);">等待勾选私聊窗口</strong>
          <span style="font-size:12px;color:var(--t-text-soft);">已授权窗口：${winCount} 个 · 授权后自动同步角色</span>
        </div>
      `;
    } else {
      hero.innerHTML = `
        <div class="cep-status-main">
          <div class="cep-badge-orb" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 14v-2a9 9 0 0 1 18 0v2"/><rect x="2" y="13" width="4" height="7" rx="2"/><rect x="18" y="13" width="4" height="7" rx="2"/></svg>
          </div>
          <div class="cep-status-copy">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span class="pill pill-accent">独立满血运行模式</span>
              <span class="pill pill-neutral">未检测到陪伴内核 · 零报错</span>
            </div>
            <h2>当前正在独立模式完整运行</h2>
            <p>48 kHz 3D 近场双耳、程序化自然声景、零漂移双语字幕、分段断点续传与画廊交付均 100% 原生可用。若未来安装「我会永远陪着你」（CEP v2.5），本页将自动静默热升级。</p>
          </div>
        </div>
        <div class="cep-role-pillbox">
          <span class="eyebrow">运行边界状态</span>
          <strong style="font-size:16px;color:var(--t-text-strong);">零外部依赖 · 零幽灵报错</strong>
          <span style="font-size:12px;color:var(--t-text-soft);">配置总开关：${cep.cep_enabled_in_config === false ? "已关闭" : "已就绪等待热挂载"}</span>
        </div>
      `;
    }

    grid.innerHTML = CEP_CAPABILITY_META.map((item) => {
      const active = isCapGranted(item.key);
      let pillClass = "pill-neutral";
      let pillText = "独立模式跳过";
      if (active) {
        pillClass = "pill-ok";
        pillText = "已启用联动";
      } else if (needsAuth) {
        pillClass = "pill-warn";
        pillText = "待在陪伴小屋授权";
      } else if (connected) {
        pillClass = "pill-neutral";
        pillText = "未授权/关闭";
      }
      return `
        <article class="cep-cap-card" data-cep-cap="${esc(item.key)}">
          <div class="cep-cap-top">
            <h3>${esc(item.title)}</h3>
            <span class="pill ${pillClass}">${pillText}</span>
          </div>
          <code>${esc(item.key)}</code>
          <p>${esc(item.desc)}</p>
          <div class="cep-cap-foot">
            <span style="font-size:12px;color:var(--t-text-faint);">配置键：${esc(item.configKey)}</span>
            <button type="button" class="btn btn-ghost btn-sm" data-jump-setting="${esc(item.configKey)}">去配置</button>
          </div>
        </article>
      `;
    }).join("");
  }

  function bindCepEvents() {
    $("#refreshCepBtn")?.addEventListener("click", async () => {
      await Promise.allSettled([loadCepStatus(), loadDeliveryTargets()]);
      showToast("已重新检测 CEP v2.5 陪伴联动状态");
    });
    $("#jumpCepSettingsBtn")?.addEventListener("click", () => {
      jumpToCatalogEntry(SSOT.entries.find((e) => e.id === "cep.enable_cep_integration"));
    });
    $("#cepCapabilityGrid")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-jump-setting]");
      if (!btn) return;
      const entry = SSOT.entries.find((x) => x.id === btn.dataset.jumpSetting);
      if (entry) jumpToCatalogEntry(entry);
    });
  }

  // ==========================================================================
  // 11. 初始数据水合（全部优雅降级，零未捕获异常，零控制台报错）
  // ==========================================================================
  function mergeConfigIntoState(incoming) {
    if (!incoming || typeof incoming !== "object") return;
    for (const [sec, secVals] of Object.entries(incoming)) {
      if (!state.config[sec]) state.config[sec] = {};
      if (secVals && typeof secVals === "object") {
        Object.assign(state.config[sec], secVals);
      }
    }
  }

  async function loadStatus() {
    try {
      const data = await apiRequest("GET", "/api/status");
      state.runtimeStatus = data;
      if (Array.isArray(data?.tts_providers)) {
        state.ttsProviders = data.tts_providers;
        const dl = $("#ttsProviderDatalist");
        if (dl) {
          dl.innerHTML = state.ttsProviders.map((p) => `<option value="${esc(p.id)}">${esc(p.type || p.id)}</option>`).join("");
        }
      }
      const led = $("#runtimeLed");
      const encLabel = $("#runtimeEncoderLabel");
      const queueSum = $("#runtimeQueueSummary");
      if (led) {
        led.classList.remove("is-ok", "is-risk");
        led.classList.add(data?.runtime?.ffmpeg_available ? "is-ok" : "is-risk");
      }
      if (encLabel) {
        const enc = data?.runtime?.detected_encoder || "libx264";
        encLabel.textContent = data?.runtime?.ffmpeg_available ? `编码器就绪 · ${enc}` : "未检测到 FFmpeg";
      }
      if (queueSum && data?.queue) {
        queueSum.textContent = `已完成 ${data.queue.completed_jobs ?? 0} 部 · 缓存 ${data.queue.cached_segments ?? 0} 句`;
      }
    } catch (_) {
      const encLabel = $("#runtimeEncoderLabel");
      const queueSum = $("#runtimeQueueSummary");
      if (encLabel) encLabel.textContent = "离线预览模式";
      if (queueSum) queueSum.textContent = "未连接后端 API，本地配置检索可用";
    }
  }

  function syncStudioDefaultsFromConfig() {
    const gen = state.config.general || {};
    const vid = state.config.video_delivery || {};
    const presetId = String(gen.default_preset || "").trim();
    if (presetId && state.presets.some((p) => p.preset_id === presetId) && state.studio.presetId !== presetId) {
      selectPreset(presetId, { loadSegments: true, toast: false });
    }
    const langEl = $("#studioLangSelect");
    if (langEl && gen.default_language_pair) {
      langEl.value = String(gen.default_language_pair);
    }
    const durEl = $("#studioDurationInput");
    if (durEl && Number.isFinite(Number(gen.default_duration_min))) {
      durEl.value = String(gen.default_duration_min);
    }
    const autoDelEl = $("#studioAutoDeliver");
    if (autoDelEl && typeof vid.auto_deliver_chat === "boolean") {
      autoDelEl.checked = vid.auto_deliver_chat;
    }
  }

  async function loadConfig() {
    try {
      const data = await apiRequest("GET", "/api/config");
      if (data?.secrets) {
        mergeSecretsIntoState(data.secrets);
      }
      if (data?.config && Object.keys(data.config).length > 0) {
        mergeConfigIntoState(data.config);
        syncStudioDefaultsFromConfig();
      }
      syncSettingsDomFromState();
      setSavePill("pill-ok", "已同步");
    } catch (_) {
      setSavePill("pill-neutral", "本地默认");
    }
  }

  async function loadPresets() {
    try {
      const data = await apiRequest("GET", "/api/presets");
      if (Array.isArray(data?.presets) && data.presets.length) {
        state.presets = data.presets;
        renderPresets();
      }
    } catch (_) {}
  }

  async function loadSearchCatalog() {
    try {
      const data = await apiRequest("GET", "/api/search-catalog");
      if (Array.isArray(data?.entries) && data.entries.length) {
        searchEngine.setEntries(data.entries);
      }
    } catch (_) {}
  }

  async function loadJobs() {
    try {
      const data = await apiRequest("GET", "/api/jobs?limit=50");
      state.jobs = Array.isArray(data?.jobs) ? data.jobs : [];
      renderGallery();
    } catch (_) {
      renderGallery();
    }
  }

  async function loadCepStatus() {
    try {
      const data = await apiRequest("GET", "/api/cep/status");
      if (data && typeof data === "object") {
        state.cepStatus = data;
      }
    } catch (_) {}
    renderCepPanel();
  }

  async function loadCepImageRoutes() {
    try {
      const data = await apiRequest("GET", "/api/cep/image-routes");
      if (data && Array.isArray(data.routes) && data.routes.length) {
        state.cepImageRoutes = data.routes;
        state.cepImageRoutesSupported = Boolean(data.supported);
      }
    } catch (_) {}
    syncCepCoverRouteSelects();
  }

  function applyBridgeContext(ctx) {
    if (!ctx || typeof ctx !== "object") return;
    state.bridgeContext = ctx;
    if (state.userPickedTheme) {
      // 真实 AstrBot plugin_page_bridge.js 会在回调 onContext 前把 <html data-theme> 改写为 light/dark，需立刻还原用户手选色板
      applyTheme(state.currentTheme, { persist: false });
      return;
    }
    const nextTheme =
      (typeof ctx.theme === "string" && ctx.theme.trim()) ||
      (typeof ctx.isDark === "boolean" ? (ctx.isDark ? "starlight_ink" : "daylight") : "");
    if (nextTheme) {
      applyTheme(nextTheme, { persist: false });
    }
  }

  function bindBridgeContext() {
    const bridge = getPluginBridge();
    if (!bridge) return;
    try {
      const existing = typeof bridge.getContext === "function" ? bridge.getContext() : null;
      if (existing) applyBridgeContext(existing);
    } catch (_) {}
    if (typeof bridge.onContext === "function") {
      try {
        bridge.onContext((ctx) => applyBridgeContext(ctx));
      } catch (_) {}
    }
    if (typeof bridge.ready === "function") {
      try {
        Promise.resolve(bridge.ready()).then((ctx) => {
          if (ctx) applyBridgeContext(ctx);
        }).catch(() => {});
      } catch (_) {}
    }
  }

  // ==========================================================================
  // 12. 应用启动入口
  // ==========================================================================
  function init() {
    let savedTheme = "";
    try {
      const rawSaved = localStorage.getItem("asmr-companion-theme") || "";
      if (rawSaved && THEMES.some((t) => t.id === normalizeTheme(rawSaved))) {
        savedTheme = rawSaved;
        state.userPickedTheme = true;
      }
    } catch (_) {}
    applyTheme(savedTheme || document.documentElement.dataset.theme || "warm_paper", { persist: false });
    renderThemePicker();
    bindBridgeContext();
    ensureSandboxedLogo();

    // 主题弹层开关与点击外部关闭
    $("#themeMenuBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleThemePopover();
    });
    document.addEventListener("click", (e) => {
      const pop = $("#themePopover");
      if (pop && !pop.hidden && !e.target.closest(".theme-picker-wrap")) {
        toggleThemePopover(false);
      }
    });

    // 主导航切换
    $$(".nav-item[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    // 首次离线 SSOT 立即渲染（零空白、零卡顿）
    renderPresets();
    renderRecipesBar();
    renderStoryboard();
    renderSoundscapeFaders();
    setPannerPosition(0, 0.28, 0);
    syncSpatialAcousticsDom();
    syncLive3dUiState();
    renderAssetsView();
    renderSettingsView();
    syncSettingsDomFromState();
    renderCepPanel();
    renderGallery();

    // 绑定所有交互事件
    bindSearchEvents();
    bindGalleryEvents();
    bindStudioEvents();
    bindSpatialEvents();
    bindAssetsEvents();
    bindSettingsEvents();
    bindCepEvents();

    // 根据 URL hash 恢复初始视图
    const rawHash = (window.location.hash || "").replace(/^#/, "").toLowerCase();
    switchView(HASH_TO_VIEW[rawHash] || "gallery", { updateHash: false });
    window.addEventListener("hashchange", () => {
      const h = (window.location.hash || "").replace(/^#/, "").toLowerCase();
      if (HASH_TO_VIEW[h]) switchView(HASH_TO_VIEW[h], { updateHash: false });
    });

    // 页面离开 / iframe 卸载时完整释放 WebAudio AudioContext、动画帧、Blob URL 与 SSE
    const cleanupResources = () => {
      if (state.panner.sweepRaf) {
        cancelAnimationFrame(state.panner.sweepRaf);
        state.panner.sweepRaf = null;
        state.panner.sweeping = false;
      }
      if (hrtfEngine && typeof hrtfEngine.dispose === "function") {
        try { hrtfEngine.dispose(); } catch (_) {}
      }
      if (state.previewUrl) {
        try { URL.revokeObjectURL(state.previewUrl); } catch (_) {}
        state.previewUrl = null;
      }
      revokeTheaterBlobUrl();
      revokeUploadCoverPreview();
      if (state.saveTimer) {
        clearTimeout(state.saveTimer);
        state.saveTimer = null;
      }
      if (state.spotlightTimer) {
        clearTimeout(state.spotlightTimer);
        state.spotlightTimer = null;
      }
      if (state.toastTimer) {
        clearTimeout(state.toastTimer);
        state.toastTimer = null;
      }
      stopProgressWatchers();
    };
    window.addEventListener("pagehide", cleanupResources);

    // 并行拉取实时后端数据
    Promise.allSettled([
      loadStatus(),
      loadConfig(),
      loadPresets(),
      loadSearchCatalog(),
      loadAssets(),
      loadRecipes(),
      loadJobs(),
      loadCepStatus(),
      loadCepImageRoutes(),
      loadDeliveryTargets(),
    ]);
  }

  // 暴露最小调试/测试只读接口
  window.AsmrStudioApp = {
    applyTheme,
    switchView,
    switchAssetTab,
    openSearchDialog,
    closeSearchDialog,
    jumpToCatalogEntry,
    setPannerPosition,
    auditionAssetIn3D,
    getHrtfDiagnostics: () => (hrtfEngine ? hrtfEngine.getDiagnostics() : null),
    getSecretsState: () => cloneDeep(state.secrets),
    reloadAssets: loadAssets,
    reloadRecipes: loadRecipes,
    reloadCepStatus: loadCepStatus,
    reloadCepImageRoutes: loadCepImageRoutes,
    reloadJobs: loadJobs,
    getThemes: () => THEMES.map((t) => t.id),
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
