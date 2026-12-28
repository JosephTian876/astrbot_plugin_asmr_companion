/* 陪伴ASMR 2.0 · 零延迟实时 3D WebAudio HRTF 双耳试听引擎 (AsmrWebAudioHRTF)
 *
 * 核心声学特性（零外部依赖，完整兼容独立 HTTP 与 AstrBot :6185 沙箱 iframe）：
 *   1. Chromium 原生 AudioContext + PannerNode({ panningModel: 'HRTF', distanceModel: 'inverse' })
 *   2. 防拉链噪声参数平滑：cancelScheduledValues(now) + setTargetAtTime(val, now, 0.020)
 *   3. 230 Hz 近场贴耳低频温暖度 BiquadFilterNode('lowshelf')（随距离倒数平滑增强）
 *   4. 120 ms 程序化房间早期反射 ConvolverNode（warm_bedroom / wooden_cabin / quiet_studio / off）
 *   5. 三种实时声源模式：
 *      - 内置柔和耳语/呼吸引导校准声源（无需网络，零刺耳正弦波）
 *      - 任意声源库素材（经 /api/assets/{id}/audio?format=json base64 -> decodeAudioData）
 *      - passthrough_binaural 原生双耳直通模式（绕过二次 HRTF，经 ChannelSplitterNode/ChannelMergerNode 实时无咔哒声左右耳翻转 mirror_ears）
 */
"use strict";
(() => {
  const ROOM_PRESETS = {
    warm_bedroom: { wet: 0.14, decaySec: 0.12, lpHz: 3200, taps: [0.008, 0.015, 0.024, 0.037, 0.056, 0.082] },
    wooden_cabin: { wet: 0.18, decaySec: 0.14, lpHz: 2600, taps: [0.007, 0.013, 0.022, 0.033, 0.051, 0.079] },
    quiet_studio: { wet: 0.07, decaySec: 0.09, lpHz: 4200, taps: [0.006, 0.012, 0.021, 0.035] },
    off: { wet: 0.0, decaySec: 0.08, lpHz: 3000, taps: [] },
  };

  function clamp(v, lo, hi) {
    const n = Number(v);
    if (!Number.isFinite(n)) return lo;
    return Math.max(lo, Math.min(hi, n));
  }

  function smoothParam(param, value, now, tau = 0.02) {
    if (!param) return;
    try {
      if (typeof param.cancelScheduledValues === "function") {
        param.cancelScheduledValues(now);
      }
      if (typeof param.setTargetAtTime === "function") {
        param.setTargetAtTime(value, now, tau);
      } else {
        param.value = value;
      }
    } catch (_) {
      try { param.value = value; } catch (__) {}
    }
  }

  function decodeBase64ToArrayBuffer(base64) {
    const bin = atob(String(base64 || ""));
    const len = bin.length;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    return bytes.buffer;
  }

  function sphericalToCartesian(azimuthDeg, elevationDeg, distanceM) {
    const azRad = (clamp(azimuthDeg, -90, 90) * Math.PI) / 180;
    const elRad = (clamp(elevationDeg, -45, 45) * Math.PI) / 180;
    const d = clamp(distanceM, 0.15, 1.5);
    const cosEl = Math.cos(elRad);
    return {
      x: d * cosEl * Math.sin(azRad),
      y: d * Math.sin(elRad),
      z: -d * cosEl * Math.cos(azRad),
    };
  }

  // 生成 120 ms 温和房间早期反射双声道脉冲响应（确定性伪随机，零毛刺）
  function buildRoomImpulseBuffer(ctx, presetName) {
    const spec = ROOM_PRESETS[presetName] || ROOM_PRESETS.warm_bedroom;
    const sr = ctx.sampleRate || 48000;
    const length = Math.max(256, Math.round(sr * 0.12));
    const buf = ctx.createBuffer(2, length, sr);
    const left = buf.getChannelData(0);
    const right = buf.getChannelData(1);

    if (spec.wet <= 0) {
      left[0] = 1;
      right[0] = 1;
      return buf;
    }

    let seed = presetName === "wooden_cabin" ? 21841 : presetName === "quiet_studio" ? 9137 : 42421;
    const nextRand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return (seed / 0xffffffff) * 2 - 1;
    };

    // 稀疏早期反射抽头（左右耳略有时间差营造自然房间宽度）
    spec.taps.forEach((tSec, idx) => {
      const lIdx = Math.min(length - 1, Math.round(tSec * sr));
      const rIdx = Math.min(length - 1, Math.round((tSec + (idx % 2 === 0 ? 0.0014 : -0.0011)) * sr));
      const amp = Math.pow(0.72, idx + 1) * 0.42;
      if (lIdx >= 0) left[lIdx] += amp * (idx % 2 === 0 ? 1 : -1);
      if (rIdx >= 0) right[rIdx] += amp * (idx % 2 === 0 ? -1 : 1);
    });

    // 极轻柔低通衰减尾音
    const tau = Math.max(0.025, spec.decaySec * 0.45);
    const alpha = Math.exp((-2 * Math.PI * spec.lpHz) / sr);
    let lpL = 0;
    let lpR = 0;
    for (let i = Math.round(sr * 0.012); i < length; i++) {
      const env = Math.exp(-(i / sr) / tau) * 0.065;
      lpL = (1 - alpha) * nextRand() + alpha * lpL;
      lpR = (1 - alpha) * nextRand() + alpha * lpR;
      left[i] += lpL * env;
      right[i] += lpR * env;
    }
    return buf;
  }

  // 生成内置温柔 ASMR 校准循环音频（柔和气声呼吸 + 温暖人声基频共鸣 + 极轻风铃点缀，无刺耳啸叫）
  function buildCalibrationBuffer(ctx, variant = "whisper_chime") {
    const sr = ctx.sampleRate || 48000;
    const durationSec = 4.0;
    const length = Math.round(sr * durationSec);
    const buf = ctx.createBuffer(1, length, sr);
    const data = buf.getChannelData(0);

    let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
    let seed = variant === "soft_chime" ? 7717 : 1337;
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return (seed / 0xffffffff) * 2 - 1;
    };

    for (let i = 0; i < length; i++) {
      const t = i / sr;
      // Paul Kellet 粉红噪声（温润气声质感）
      const white = rand();
      b0 = 0.99886 * b0 + white * 0.0555179;
      b1 = 0.99332 * b1 + white * 0.0750759;
      b2 = 0.96900 * b2 + white * 0.1538520;
      b3 = 0.86650 * b3 + white * 0.3104856;
      b4 = 0.55000 * b4 + white * 0.5329522;
      b5 = -0.7616 * b5 - white * 0.0168980;
      const pink = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + white * 0.5362) * 0.045;
      b6 = white * 0.115926;

      // 慢速呼吸包络（每 4 秒一次轻柔吐息）
      const breathEnv = 0.35 + 0.65 * Math.pow(Math.sin((Math.PI * t) / durationSec), 1.6);
      // 柔和人声温暖共振峰（215 Hz + 430 Hz 极低电平，帮助耳朵瞬间感知 3D 方位）
      const vocalWarm =
        (Math.sin(2 * Math.PI * 215 * t) * 0.12 +
          Math.sin(2 * Math.PI * 430 * t + 0.4) * 0.045) *
        breathEnv;

      // 每 2 秒一次极轻盈风铃触发音（高频瞬态便于辨别仰角与耳廓定位）
      const chimeLocalT = t % 2.0;
      const chimeEnv = Math.exp(-chimeLocalT * 4.5) * (1 - Math.exp(-chimeLocalT * 90));
      const chime =
        (Math.sin(2 * Math.PI * 528 * chimeLocalT) * 0.14 +
          Math.sin(2 * Math.PI * 1056 * chimeLocalT) * 0.055 +
          Math.sin(2 * Math.PI * 2112 * chimeLocalT) * 0.02) *
        chimeEnv;

      // 周期首尾微淡入淡出保障 100% 无缝循环
      const edgeFade = Math.min(1, i / (sr * 0.03), (length - 1 - i) / (sr * 0.03));
      const mixed =
        variant === "soft_chime"
          ? (chime * 0.95 + pink * 0.25 * breathEnv)
          : (pink * breathEnv * 0.85 + vocalWarm * 0.65 + chime * 0.55);
      data[i] = clamp(mixed * edgeFade * 0.72, -0.85, 0.85);
    }
    return buf;
  }

  function createEngine() {
    let ctx = null;
    let panner = null;
    let proximityFilter = null;
    let roomConvolver = null;
    let dryGain = null;
    let wetGain = null;
    let hrtfBranchGain = null;
    let passthroughBranchGain = null;
    let splitter = null;
    let merger = null;
    let directLL = null;
    let directRR = null;
    let swapLR = null;
    let swapRL = null;
    let masterGain = null;

    let activeSource = null;
    let calibrationBuffers = Object.create(null);
    let loadedAssetBuffer = null;

    const internal = {
      playing: false,
      azimuthDeg: 0,
      elevationDeg: 0,
      distanceM: 0.28,
      proximityWarmthDb: 3.0,
      roomPreset: "warm_bedroom",
      spatialMode: "hrtf_mono", // hrtf_mono | stereo_bed | passthrough_binaural
      mirrorEars: false,
      sourceType: "calibration", // calibration | asset
      sourceAssetId: "",
      sourceLabel: "内置耳语校准声源（KU100 + DVF 预览）",
      lastCoords: { x: 0, y: 0, z: -0.28 },
    };

    function ensureGraph() {
      if (ctx) return ctx;
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) {
        throw new Error("当前浏览器不支持 WebAudio API");
      }
      ctx = new AudioCtx();

      // 主输出增益（淡入淡出防爆音）
      masterGain = ctx.createGain();
      masterGain.gain.value = 0.0001;
      masterGain.connect(ctx.destination);

      // 路径 A：近场温暖度低架 EQ -> 3D HRTF PannerNode -> 干声 + 120ms 房间早期反射 ConvolverNode
      proximityFilter = ctx.createBiquadFilter();
      proximityFilter.type = "lowshelf";
      proximityFilter.frequency.value = 230;
      proximityFilter.gain.value = 0;

      panner = new PannerNode(ctx, {
        panningModel: "HRTF",
        distanceModel: "inverse",
        refDistance: 0.25,
        maxDistance: 10,
        rolloffFactor: 0.85,
        coneInnerAngle: 360,
        coneOuterAngle: 360,
        coneOuterGain: 1,
      });

      // 初始化听者朝向（正前 -Z，头顶 +Y）
      if (ctx.listener) {
        try {
          if (ctx.listener.forwardZ) {
            ctx.listener.forwardX.value = 0;
            ctx.listener.forwardY.value = 0;
            ctx.listener.forwardZ.value = -1;
            ctx.listener.upX.value = 0;
            ctx.listener.upY.value = 1;
            ctx.listener.upZ.value = 0;
          } else if (typeof ctx.listener.setOrientation === "function") {
            ctx.listener.setOrientation(0, 0, -1, 0, 1, 0);
          }
        } catch (_) {}
      }

      dryGain = ctx.createGain();
      dryGain.gain.value = 1.0;

      roomConvolver = ctx.createConvolver();
      roomConvolver.normalize = false;
      roomConvolver.buffer = buildRoomImpulseBuffer(ctx, internal.roomPreset);

      wetGain = ctx.createGain();
      wetGain.gain.value = ROOM_PRESETS[internal.roomPreset]?.wet ?? 0.14;

      hrtfBranchGain = ctx.createGain();
      hrtfBranchGain.gain.value = 1.0;

      proximityFilter.connect(panner);
      panner.connect(dryGain);
      panner.connect(roomConvolver);
      roomConvolver.connect(wetGain);
      dryGain.connect(hrtfBranchGain);
      wetGain.connect(hrtfBranchGain);
      hrtfBranchGain.connect(masterGain);

      // 路径 B：原生双耳直通（passthrough_binaural），严禁二次 HRTF，仅经 Splitter/Merger 实现平滑左右耳翻转
      splitter = ctx.createChannelSplitter(2);
      merger = ctx.createChannelMerger(2);
      directLL = ctx.createGain();
      directRR = ctx.createGain();
      swapLR = ctx.createGain();
      swapRL = ctx.createGain();
      passthroughBranchGain = ctx.createGain();

      splitter.connect(directLL, 0);
      splitter.connect(directRR, 1);
      splitter.connect(swapLR, 0);
      splitter.connect(swapRL, 1);

      directLL.connect(merger, 0, 0);
      directRR.connect(merger, 0, 1);
      swapLR.connect(merger, 0, 1);
      swapRL.connect(merger, 0, 0);

      merger.connect(passthroughBranchGain);
      passthroughBranchGain.connect(masterGain);

      applySpatialCoords(true);
      applyRoutingGains(true);
      return ctx;
    }

    function applySpatialCoords(immediate = false) {
      const coords = sphericalToCartesian(
        internal.azimuthDeg,
        internal.elevationDeg,
        internal.distanceM
      );
      internal.lastCoords = coords;
      if (!ctx || !panner) return;
      const now = ctx.currentTime;
      const tau = immediate ? 0.004 : 0.02;

      if (panner.positionX && panner.positionY && panner.positionZ) {
        smoothParam(panner.positionX, coords.x, now, tau);
        smoothParam(panner.positionY, coords.y, now, tau);
        smoothParam(panner.positionZ, coords.z, now, tau);
      } else if (typeof panner.setPosition === "function") {
        panner.setPosition(coords.x, coords.y, coords.z);
      }

      // 230 Hz 近场低频温暖度：距离越近（< 0.45 m）低频越温润
      const nearFactor = clamp((0.6 - internal.distanceM) / 0.45, 0, 1);
      const proxGainDb = clamp(internal.proximityWarmthDb * nearFactor, 0, 7.5);
      smoothParam(proximityFilter?.gain, proxGainDb, now, tau);
    }

    function applyRoutingGains(immediate = false) {
      if (!ctx) return;
      const now = ctx.currentTime;
      const tau = immediate ? 0.005 : 0.02;
      const isPassthrough = internal.spatialMode === "passthrough_binaural";
      const flip = Boolean(internal.mirrorEars);

      smoothParam(hrtfBranchGain?.gain, isPassthrough ? 0.0 : 1.0, now, tau);
      smoothParam(passthroughBranchGain?.gain, isPassthrough ? 1.0 : 0.0, now, tau);

      smoothParam(directLL?.gain, flip ? 0.0 : 1.0, now, tau);
      smoothParam(directRR?.gain, flip ? 0.0 : 1.0, now, tau);
      smoothParam(swapLR?.gain, flip ? 1.0 : 0.0, now, tau);
      smoothParam(swapRL?.gain, flip ? 1.0 : 0.0, now, tau);

      const spec = ROOM_PRESETS[internal.roomPreset] || ROOM_PRESETS.warm_bedroom;
      smoothParam(wetGain?.gain, isPassthrough ? 0.0 : spec.wet, now, tau);
    }

    function stopCurrentSourceNode(immediate = true) {
      if (!activeSource) return;
      const dying = activeSource;
      activeSource = null;
      if (!immediate && ctx && ctx.state === "running") {
        const stopAt = ctx.currentTime + 0.045;
        try {
          dying.onended = () => {
            try { dying.disconnect(); } catch (_) {}
          };
          dying.stop(stopAt);
          return;
        } catch (_) {}
      }
      try { dying.stop(); } catch (_) {}
      try { dying.disconnect(); } catch (_) {}
    }

    function startSourceNode() {
      if (!ctx) return;
      stopCurrentSourceNode();
      const src = ctx.createBufferSource();
      if (internal.sourceType === "asset" && loadedAssetBuffer) {
        src.buffer = loadedAssetBuffer;
      } else {
        if (!calibrationBuffers.whisper_chime) {
          calibrationBuffers.whisper_chime = buildCalibrationBuffer(ctx, "whisper_chime");
        }
        src.buffer = calibrationBuffers.whisper_chime;
      }
      src.loop = true;
      // 同时接入双路径，由平滑分支增益无咔哒声切换 3D HRTF vs 原生双耳直通
      src.connect(proximityFilter);
      src.connect(splitter);
      src.start();
      activeSource = src;
    }

    async function start() {
      ensureGraph();
      if (ctx.state === "suspended") {
        try { await ctx.resume(); } catch (_) {}
      }
      startSourceNode();
      internal.playing = true;
      applySpatialCoords(false);
      applyRoutingGains(false);
      smoothParam(masterGain.gain, 0.88, ctx.currentTime, 0.03);
      return getDiagnostics();
    }

    function stop() {
      internal.playing = false;
      if (ctx && masterGain) {
        smoothParam(masterGain.gain, 0.0001, ctx.currentTime, 0.015);
      }
      stopCurrentSourceNode(false);
      return getDiagnostics();
    }

    function setPosition({ azimuthDeg, elevationDeg, distanceM } = {}) {
      if (azimuthDeg !== undefined) internal.azimuthDeg = clamp(azimuthDeg, -90, 90);
      if (elevationDeg !== undefined) internal.elevationDeg = clamp(elevationDeg, -45, 45);
      if (distanceM !== undefined) internal.distanceM = clamp(distanceM, 0.15, 1.5);
      applySpatialCoords(false);
      return getDiagnostics();
    }

    function setWarmth(db) {
      internal.proximityWarmthDb = clamp(db, 0, 6);
      applySpatialCoords(false);
    }

    function setRoomPreset(presetName) {
      const key = ROOM_PRESETS[presetName] ? presetName : "warm_bedroom";
      internal.roomPreset = key;
      if (ctx && roomConvolver) {
        roomConvolver.buffer = buildRoomImpulseBuffer(ctx, key);
        applyRoutingGains(false);
      }
    }

    function setSpatialMode(mode) {
      const valid = ["hrtf_mono", "stereo_bed", "passthrough_binaural"].includes(mode)
        ? mode
        : "hrtf_mono";
      internal.spatialMode = valid;
      applyRoutingGains(false);
      return getDiagnostics();
    }

    function setMirrorEars(enabled) {
      internal.mirrorEars = Boolean(enabled);
      applyRoutingGains(false);
      return getDiagnostics();
    }

    async function loadAudioBufferFromBase64(base64, meta = {}) {
      ensureGraph();
      if (ctx.state === "suspended") {
        try { await ctx.resume(); } catch (_) {}
      }
      const arrayBuf = decodeBase64ToArrayBuffer(base64);
      const decoded = await ctx.decodeAudioData(arrayBuf.slice(0));
      loadedAssetBuffer = decoded;
      internal.sourceType = "asset";
      internal.sourceAssetId = String(meta.asset_id || meta.assetId || "");
      internal.sourceLabel = String(meta.title_zh || meta.label || internal.sourceAssetId || "已载入声源素材");
      if (meta.spatial_mode) {
        setSpatialMode(meta.spatial_mode);
      }
      if (typeof meta.mirror_ears === "boolean") {
        setMirrorEars(meta.mirror_ears);
      } else if (typeof meta.default_mirror_ears === "boolean") {
        setMirrorEars(meta.default_mirror_ears);
      }
      if (internal.playing) {
        startSourceNode();
      }
      return getDiagnostics();
    }

    function loadCalibrationSource(label) {
      internal.sourceType = "calibration";
      internal.sourceAssetId = "";
      internal.sourceLabel = label || "内置耳语校准声源（KU100 + DVF 预览）";
      if (internal.spatialMode === "passthrough_binaural") {
        internal.spatialMode = "hrtf_mono";
      }
      applyRoutingGains(false);
      if (internal.playing && ctx) {
        startSourceNode();
      }
      return getDiagnostics();
    }

    function getDiagnostics() {
      return {
        initialized: Boolean(ctx),
        playing: internal.playing,
        contextState: ctx ? ctx.state : "uninitialized",
        sampleRate: ctx ? ctx.sampleRate : 48000,
        panningModel: panner ? panner.panningModel : "HRTF",
        distanceModel: panner ? panner.distanceModel : "inverse",
        positionX: Number((panner?.positionX?.value ?? internal.lastCoords.x).toFixed(4)),
        positionY: Number((panner?.positionY?.value ?? internal.lastCoords.y).toFixed(4)),
        positionZ: Number((panner?.positionZ?.value ?? internal.lastCoords.z).toFixed(4)),
        targetCoords: {
          x: Number(internal.lastCoords.x.toFixed(4)),
          y: Number(internal.lastCoords.y.toFixed(4)),
          z: Number(internal.lastCoords.z.toFixed(4)),
        },
        azimuthDeg: internal.azimuthDeg,
        elevationDeg: internal.elevationDeg,
        distanceM: internal.distanceM,
        proximityWarmthDb: internal.proximityWarmthDb,
        roomPreset: internal.roomPreset,
        spatialMode: internal.spatialMode,
        mirrorEars: internal.mirrorEars,
        sourceType: internal.sourceType,
        sourceAssetId: internal.sourceAssetId,
        sourceLabel: internal.sourceLabel,
        hasSplitterMerger: Boolean(splitter && merger),
      };
    }

    function dispose() {
      internal.playing = false;
      stopCurrentSourceNode(true);
      if (ctx && typeof ctx.close === "function") {
        try { ctx.close(); } catch (_) {}
      }
      ctx = null;
      panner = null;
      proximityFilter = null;
      roomConvolver = null;
      splitter = null;
      merger = null;
      calibrationBuffers = Object.create(null);
      loadedAssetBuffer = null;
    }

    return {
      start,
      stop,
      isPlaying: () => internal.playing,
      setPosition,
      setWarmth,
      setRoomPreset,
      setSpatialMode,
      setMirrorEars,
      loadAudioBufferFromBase64,
      loadCalibrationSource,
      getDiagnostics,
      dispose,
    };
  }

  window.AsmrWebAudioHRTF = {
    createEngine,
    sphericalToCartesian,
    ROOM_PRESETS,
  };
})();
