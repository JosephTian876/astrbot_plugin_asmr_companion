/* Bundled offline SSOT mirror for 陪伴ASMR 2.0 (astrbot_plugin_asmr_companion).
 * Synchronized 1:1 with _conf_schema.json (101 settings across 9 sections),
 * asmr_companion/core/models.py (4 presets), and
 * asmr_companion/core/config_catalog.py (112 total searchable entries).
 */
"use strict";
window.AsmrSSOT = Object.freeze({
  version: "2.0",
  total: 112,
  settingCount: 101,
  secretKeys: ["ai_soundscape.t2a_api_key", "ai_soundscape.freesound_api_key"],
  sections: [
  {
    "id": "general",
    "title_zh": "基础与预设",
    "hint_zh": "控制插件总开关、默认场景预设、作品时长与分镜数量范围，以及剧本创作使用的对话模型。",
    "keys": [
      "enabled",
      "default_preset",
      "default_duration_min",
      "default_segment_count",
      "default_language_pair",
      "auto_title_prefix",
      "script_llm_provider_id"
    ]
  },
  {
    "id": "tts",
    "title_zh": "配音与容灾",
    "hint_zh": "直接复用 AstrBot 已配置的 TTS 语音提供商，支持多通道自动容灾、流式空闲超时防护与指数退避重试，零明文密钥重复填写。",
    "keys": [
      "primary_tts_provider_id",
      "fallback_tts_provider_ids",
      "tts_voice_override",
      "tts_speed",
      "tts_idle_timeout_sec",
      "tts_retry_attempts",
      "tts_retry_backoff_sec",
      "voice_gain_db",
      "enable_inline_vocal_tags",
      "tts_tag_dialect",
      "whisper_provider_id",
      "soft_breath_provider_id"
    ]
  },
  {
    "id": "binaural",
    "title_zh": "3D双耳空间",
    "hint_zh": "内置 Apache-2.0 SADIE II Neumann KU100 3D 人头麦 HRIR 与 Kan-Jin-van Schaik 刚体球面近场 DVF 引擎，支持仰角定位、左右连续扫耳、齿音柔化与可选个人化 .sofa 头模。",
    "keys": [
      "enable_binaural",
      "hrtf_mode",
      "enable_nearfield_dvf",
      "default_elevation_deg",
      "sample_rate_hz",
      "default_distance_m",
      "pan_width_scale",
      "proximity_warmth_db",
      "deesser_strength",
      "breath_softening",
      "crossfade_ms",
      "custom_sofa_path"
    ]
  },
  {
    "id": "soundscape",
    "title_zh": "沉浸声景混音",
    "hint_zh": "4 级真实录音 + 零版权程序化沉浸声景引擎，默认采用真实 ASMR 恒定环境音 + 静态 M/S 频谱让位（零抽吸）与共享房间早期反射，兼顾临场自然度与人声清晰度。",
    "keys": [
      "ambient_mix_percent",
      "rain_level",
      "raindrops_level",
      "fireplace_level",
      "wind_level",
      "fabric_level",
      "heartbeat_level",
      "heartbeat_bpm",
      "room_tone_level",
      "ducking_depth_db",
      "ducking_release_ms",
      "mix_mode",
      "ms_carve_depth_db",
      "ms_carve_freq_hz",
      "room_preset",
      "room_wet_voice",
      "room_wet_foley",
      "prefer_real_assets"
    ]
  },
  {
    "id": "subtitles_visual",
    "title_zh": "双语字幕与画面",
    "hint_zh": "配置毫秒级零漂移 .ass 柔光双语字幕排版、Markdown 双语剧本导出与呼吸感星光视觉动效。",
    "keys": [
      "subtitle_mode",
      "burn_subtitles",
      "export_markdown_script",
      "subtitle_font_primary",
      "subtitle_font_secondary",
      "subtitle_font_size_primary",
      "subtitle_font_size_secondary",
      "subtitle_blur",
      "subtitle_safe_margin_v",
      "visual_theme",
      "ken_burns_enabled",
      "bokeh_density",
      "audio_glow_bar_enabled"
    ]
  },
  {
    "id": "video_delivery",
    "title_zh": "视频编码与交付",
    "hint_zh": "管理输出格式、分辨率、码率、双遍 EBU R128 睡前响度归一化、FFmpeg 硬件编码探测与聊天推送策略。",
    "keys": [
      "output_format",
      "resolution",
      "video_fps",
      "video_crf",
      "audio_bitrate_kbps",
      "target_lufs",
      "true_peak_dbtp",
      "encoder_preference",
      "ffmpeg_path",
      "auto_deliver_chat",
      "deliver_progress_notices",
      "max_chat_file_mb"
    ]
  },
  {
    "id": "performance",
    "title_zh": "性能与缓存",
    "hint_zh": "控制异步渲染队列并发度、每句 SHA-256 断点续传缓存周期与临时文件清理。",
    "keys": [
      "max_concurrent_jobs",
      "tts_concurrency",
      "enable_segment_checkpoint",
      "cache_retention_days",
      "keep_intermediate_wav",
      "temp_cleanup_on_finish"
    ]
  },
  {
    "id": "cep",
    "title_zh": "陪伴体系联动 CEP v2.5",
    "hint_zh": "当检测到「我会永远陪着你」(private_companion) 时通过纯字典安全边界自动热升级；未安装陪伴插件时自动静默跳过，零报错零残留。",
    "keys": [
      "enable_cep_integration",
      "inherit_role_identity",
      "auto_generate_role_cover",
      "cover_image_route",
      "cover_failover_on_timeout",
      "acquire_activity_lease",
      "record_afterglow_on_complete",
      "register_companion_panel",
      "afterglow_tone_hint"
    ]
  },
  {
    "id": "ai_soundscape",
    "title_zh": "AI 声景与素材库",
    "hint_zh": "配置可插拔 AI Text-to-Audio（支持 302.ai / ElevenLabs / Stability / fal.ai / 自定义 HTTP）、Freesound CC0 在线搜与自定义 KU100 素材上传上限；所有密钥均采用 4 态脱敏保护，绝不明文回传前端。",
    "keys": [
      "t2a_enabled",
      "t2a_provider",
      "t2a_fallback_provider",
      "t2a_api_key",
      "t2a_base_url",
      "t2a_auth_header_mode",
      "t2a_model_id",
      "t2a_prompt_influence",
      "t2a_default_loop_sec",
      "t2a_timeout_sec",
      "freesound_api_key",
      "max_asset_upload_mb"
    ]
  }
],
  schema: {
  "general": {
    "description": "基础与预设",
    "hint": "控制插件总开关、默认场景预设、作品时长与分镜数量范围，以及剧本创作使用的对话模型。",
    "type": "object",
    "items": {
      "enabled": {
        "description": "启用陪伴ASMR工坊",
        "hint": "关闭后暂停接收新的 ASMR 制作请求，已生成的历史作品仍可在画廊查看。",
        "type": "bool",
        "default": true
      },
      "default_preset": {
        "description": "默认场景预设",
        "hint": "新建制作任务时默认载入的声学与氛围配方，也可在工坊中随时一键切换或自定义。",
        "type": "string",
        "options": [
          "sleep_whisper",
          "rainy_fireplace",
          "heartbeat_hug",
          "morning_soft",
          "custom"
        ],
        "labels": [
          "耳畔哄睡 (sleep_whisper)",
          "雨夜壁炉 (rainy_fireplace)",
          "贴胸心跳 (heartbeat_hug)",
          "轻语早安 (morning_soft)",
          "全自定义参数 (custom)"
        ],
        "default": "sleep_whisper"
      },
      "default_duration_min": {
        "description": "默认目标时长（分钟）",
        "hint": "自动编排分镜时的参考作品时长（分钟，不设硬上限）；短片 3–5 分钟试听极快，长片 15–120 分钟适合深度哄睡。",
        "type": "int",
        "min": 1,
        "default": 12
      },
      "default_segment_count": {
        "description": "默认分镜句数",
        "hint": "建议参考：5 分钟约 26–34 句，15 分钟约 75–90 句，30 分钟约 150–180 句，不设硬上限（须 >= 1）。",
        "type": "int",
        "min": 1,
        "default": 24
      },
      "default_language_pair": {
        "description": "默认语言搭配",
        "hint": "控制自动编写剧本时的台词语言组合，例如日语配音配中文字幕或纯中文耳语。",
        "type": "string",
        "options": [
          "ja-zh",
          "zh-ja",
          "zh-only",
          "ja-only",
          "en-zh"
        ],
        "labels": [
          "日语语音 + 中文译文 (ja-zh)",
          "中文语音 + 日语译文 (zh-ja)",
          "纯中文耳语 (zh-only)",
          "纯日语耳语 (ja-only)",
          "英语语音 + 中文译文 (en-zh)"
        ],
        "default": "ja-zh"
      },
      "auto_title_prefix": {
        "description": "自动作品标题前缀",
        "hint": "自动生成作品标题时附加的优雅前缀；留空则直接使用纯剧本标题。",
        "type": "string",
        "default": "「星光耳语」"
      },
      "script_llm_provider_id": {
        "description": "分镜编剧对话模型（留空跟随默认）",
        "hint": "用于根据主题和角色性格生成双语分镜脚本的 LLM 提供商；留空时自动使用当前会话模型。",
        "type": "string",
        "_special": "select_provider",
        "default": ""
      }
    }
  },
  "tts": {
    "description": "配音与容灾",
    "hint": "直接复用 AstrBot 已配置的 TTS 语音提供商，支持多通道自动容灾、流式空闲超时防护与指数退避重试，零明文密钥重复填写。",
    "type": "object",
    "items": {
      "primary_tts_provider_id": {
        "description": "首选 TTS 配音通道（留空自动跟随会话）",
        "hint": "从 AstrBot 已启用的 TTS 提供商中选择主声线（如 Fish Audio drama-3 / CosyVoice 等）；留空时优先复用当前会话 TTS。",
        "type": "string",
        "_special": "select_provider_tts",
        "default": ""
      },
      "fallback_tts_provider_ids": {
        "description": "备用 TTS 容灾通道列表",
        "hint": "当首选 TTS 超时、限流或返回异常载荷时，按顺序自动切换至备用 TTS 提供商 ID 列表。",
        "type": "list",
        "default": []
      },
      "tts_voice_override": {
        "description": "音色 / 声线 ID 覆盖（可选）",
        "hint": "留空则继承所选 TTS 提供商默认声线；填写后将在合成请求中指定该声线或参考音频 ID。",
        "type": "string",
        "default": ""
      },
      "tts_speed": {
        "description": "基础语速倍率",
        "hint": "控制耳语朗读节奏，范围 0.50–1.50；睡前哄睡推荐 0.85–0.95 营造舒缓呼吸感。",
        "type": "float",
        "slider": {
          "min": 0.5,
          "max": 1.5,
          "step": 0.05
        },
        "default": 0.92
      },
      "tts_idle_timeout_sec": {
        "description": "单段 TTS 流式空闲超时（秒）",
        "hint": "范围 5–120 秒；防止中转接口流式传输中途卡死，超时后自动触发重试或切换备用通道。",
        "type": "int",
        "slider": {
          "min": 5,
          "max": 120,
          "step": 5
        },
        "default": 25
      },
      "tts_retry_attempts": {
        "description": "单段最大重试次数",
        "hint": "范围 1–10 次；每段台词均支持断点缓存，重试仅针对失败的单个片段，不浪费已成功配音。",
        "type": "int",
        "slider": {
          "min": 1,
          "max": 10,
          "step": 1
        },
        "default": 4
      },
      "tts_retry_backoff_sec": {
        "description": "重试初始退避间隔（秒）",
        "hint": "范围 0.5–15.0 秒；触发限流或瞬时网络波动时按指数退避等待，避免触发接口风控。",
        "type": "float",
        "slider": {
          "min": 0.5,
          "max": 15.0,
          "step": 0.5
        },
        "default": 2.0
      },
      "voice_gain_db": {
        "description": "全局人声前置增益（dB）",
        "hint": "范围 -12.0 至 +6.0 dB；在进入双耳空间与响度母带前微调干声电平，默认 0 dB。",
        "type": "float",
        "slider": {
          "min": -12.0,
          "max": 6.0,
          "step": 0.5
        },
        "default": 0.0
      },
      "enable_inline_vocal_tags": {
        "description": "启用神经 TTS 耳语 / 气声内联标签注入",
        "hint": "开启后自动为支持内联控制标签的 TTS（如 FishAudio S2 / Drama-3 / Almoon / Syuan）注入 [ひそひそ声]/[耳语]/<whisper>/[sigh]/[exhale] 等气声耳语提示，并柔化感叹号防止跳回正常播音腔；字幕导出时自动剥离。",
        "type": "bool",
        "default": true
      },
      "tts_tag_dialect": {
        "description": "TTS 内联耳语标签方言",
        "hint": "auto 按 TTS 提供商 ID 与类型自动判断；fishaudio_drama3 强制注入 FishAudio/Drama-3 风格标签；none 仅剥离标签不注入。",
        "type": "string",
        "options": [
          "auto",
          "fishaudio_drama3",
          "none"
        ],
        "labels": [
          "自动按 TTS 提供商识别 (auto)",
          "FishAudio / Drama-3 内联标签 (fishaudio_drama3)",
          "禁用内联标签并清理 (none)"
        ],
        "default": "auto"
      },
      "whisper_provider_id": {
        "description": "耳语专精 TTS 通道（留空沿用主通道）",
        "hint": "可选为 voice_style=whisper 贴耳耳语分镜单独指定专属气声/耳语音色 TTS 提供商 ID，失败时自动回退主通道与容灾列表。",
        "type": "string",
        "_special": "select_provider_tts",
        "default": ""
      },
      "soft_breath_provider_id": {
        "description": "轻柔气声 / 吐息专用 TTS 通道（留空沿用主通道）",
        "hint": "可选为 voice_style=soft_breath 气声吐息分镜单独指定专属柔和声线 TTS 提供商 ID，失败时自动回退主通道与容灾列表。",
        "type": "string",
        "_special": "select_provider_tts",
        "default": ""
      }
    }
  },
  "binaural": {
    "description": "3D双耳空间",
    "hint": "内置 Apache-2.0 SADIE II Neumann KU100 3D 人头麦 HRIR 与 Kan-Jin-van Schaik 刚体球面近场 DVF 引擎，支持仰角定位、左右连续扫耳、齿音柔化与可选个人化 .sofa 头模。",
    "type": "object",
    "items": {
      "enable_binaural": {
        "description": "启用 3D 近场双耳空间定位",
        "hint": "开启后使用 Neumann KU100 3D HRIR 与近场刚体球面 DVF 算法营造戴耳机时的环绕贴耳临场感；关闭则输出温和立体声居中人声。",
        "type": "bool",
        "default": true
      },
      "hrtf_mode": {
        "description": "3D HRTF 人头麦渲染引擎模式",
        "hint": "auto_ku100 优先加载自定义 .sofa，否则自动启用内置 48 kHz 3D Neumann KU100 真实头模；也可手动锁定 builtin_ku100 / custom_sofa / analytical。",
        "type": "string",
        "options": [
          "auto_ku100",
          "builtin_ku100",
          "custom_sofa",
          "analytical"
        ],
        "labels": [
          "自动级联：自定义 .sofa → 内置 KU100 · 推荐 (auto_ku100)",
          "内置 Neumann KU100 3D 人头麦 (builtin_ku100)",
          "强制优先自定义 .sofa 头模 (custom_sofa)",
          "纯解析球面头模 (analytical)"
        ],
        "default": "auto_ku100"
      },
      "enable_nearfield_dvf": {
        "description": "启用近场刚体球面距离变化函数（DVF）",
        "hint": "开启后将远场 KU100 / SOFA 头模精确映射至 0.05–1.50 米近场贴耳距离，带来真实单耳声级差加深与头部阴影衍射。",
        "type": "bool",
        "default": true
      },
      "default_elevation_deg": {
        "description": "默认声源仰角（度）",
        "hint": "范围 -45.0° 至 +45.0°；0° 与双耳齐平，正值略高于耳廓（站姿俯身轻语），负值略低于耳廓（枕畔仰听）。",
        "type": "float",
        "slider": {
          "min": -45.0,
          "max": 45.0,
          "step": 5.0
        },
        "default": 0.0
      },
      "sample_rate_hz": {
        "description": "双耳引擎内部采样率（Hz）",
        "hint": "推荐 48000 Hz（影视与高保真双耳标准），也可按需切换 44100 Hz。",
        "type": "int",
        "options": [
          48000,
          44100
        ],
        "labels": [
          "48000 Hz（高保真推荐）",
          "44100 Hz（CD 标准）"
        ],
        "default": 48000
      },
      "default_distance_m": {
        "description": "默认发声距离（米）",
        "hint": "范围 0.15–1.50 米；0.15–0.25 米为极亲密贴耳气声，0.35–0.60 米为床边轻语，1.0 米以上为温和房间距离。",
        "type": "float",
        "slider": {
          "min": 0.15,
          "max": 1.5,
          "step": 0.05
        },
        "default": 0.28
      },
      "pan_width_scale": {
        "description": "声像左右宽度倍率",
        "hint": "范围 0.00–1.00；1.0 为完整 -90° 至 +90° 全环绕扫耳，调低可使声像更柔和居中。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 1.0
      },
      "proximity_warmth_db": {
        "description": "近场贴耳低频温暖度（dB）",
        "hint": "范围 0.0–6.0 dB；模拟近距离耳语的电容麦克风近讲效应，距离越近低频越温润松弛。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 6.0,
          "step": 0.25
        },
        "default": 3.0
      },
      "deesser_strength": {
        "description": "6.8 kHz 动态齿音抑制强度",
        "hint": "范围 0.00–1.00；精准柔化日语「さ行」及中文气声中的尖锐高频齿音，深夜戴耳机久听不累。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.55
      },
      "breath_softening": {
        "description": "气声与呼吸包络柔化强度",
        "hint": "范围 0.00–1.00；平滑抑制喷麦低频与突兀气声瞬态，保留细腻呼吸质感。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.5
      },
      "crossfade_ms": {
        "description": "段落衔接等功率淡化时长（毫秒）",
        "hint": "范围 30–500 毫秒；消除多段语音拼接时的起止点击声，使句间停顿顺滑如同一气呵成。",
        "type": "int",
        "slider": {
          "min": 30,
          "max": 500,
          "step": 10
        },
        "default": 180
      },
      "custom_sofa_path": {
        "description": "自定义个人化 HRTF (.sofa) 文件路径（可选）",
        "hint": "可选填写本地 AES69 .sofa 头模文件绝对路径（支持 sofar / pysofaconventions / h5py / netCDF4）；留空或读取失败时自动无感使用内置 3D 纽曼 KU100 头模。",
        "type": "string",
        "default": ""
      }
    }
  },
  "soundscape": {
    "description": "沉浸声景混音",
    "hint": "4 级真实录音 + 零版权程序化沉浸声景引擎，默认采用真实 ASMR 恒定环境音 + 静态 M/S 频谱让位（零抽吸）与共享房间早期反射，兼顾临场自然度与人声清晰度。",
    "type": "object",
    "items": {
      "ambient_mix_percent": {
        "description": "环境声景总混音比例（%）",
        "hint": "范围 0–100%；0% 为纯净无人声背景底噪，推荐 15–30% 让自然环境轻柔衬托贴耳人声（默认 20%）。",
        "type": "int",
        "slider": {
          "min": 0,
          "max": 100,
          "step": 1
        },
        "default": 20
      },
      "rain_level": {
        "description": "粉噪细雨音量",
        "hint": "范围 0.00–1.00；使用 Voss-McCartney 粉噪合成窗外绵密细雨声。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.35
      },
      "raindrops_level": {
        "description": "微气泡雨滴颗粒感",
        "hint": "范围 0.00–1.00；泊松随机分布的立体声微气泡水滴声，增添窗边雨夜层次感。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.25
      },
      "fireplace_level": {
        "description": "暖炉壁炉柴火声",
        "hint": "范围 0.00–1.00；温润低频棕噪火焰伴随轻柔细碎木柴噼啪声。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.0
      },
      "wind_level": {
        "description": "深夜微风氛围声",
        "hint": "范围 0.00–1.00；极慢呼吸调制的低频晚风声，营造静谧冬夜或山林窗畔氛围。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.15
      },
      "fabric_level": {
        "description": "轻柔被褥织物摩擦声",
        "hint": "范围 0.00–1.00；模拟轻覆被角与细微衣料摩挲声，强化近身陪伴实感。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.12
      },
      "heartbeat_level": {
        "description": "贴胸温柔心跳音量",
        "hint": "范围 0.00–1.00；柔和低通双峰扑通心跳声，适合「贴胸心跳」安抚与助眠。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.0
      },
      "heartbeat_bpm": {
        "description": "心跳节拍速率（BPM）",
        "hint": "范围 40–90 次/分钟；深度哄睡贴胸节拍推荐 48–56 BPM，默认 52 BPM，模拟安静入睡时的缓慢沉稳心跳。",
        "type": "int",
        "slider": {
          "min": 40,
          "max": 90,
          "step": 1
        },
        "default": 52
      },
      "room_tone_level": {
        "description": "静夜房间空气底噪",
        "hint": "范围 0.00–1.00；极微弱的有机空气感，避免句间停顿出现刺耳的电子死寂切口。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.18
      },
      "ducking_depth_db": {
        "description": "人声侧链闪避深度（dB）",
        "hint": "范围 0.0–12.0 dB；真实 ASMR 默认 0.0 dB 保持环境音恒定自然不抽吸（配合静态 M/S 频谱让位），仅在播客闪避模式或主动调高时压低背景。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 12.0,
          "step": 0.5
        },
        "default": 0.0
      },
      "ducking_release_ms": {
        "description": "侧链闪避恢复时间（毫秒）",
        "hint": "范围 150–1500 毫秒；仅在启用播客侧链闪避时生效，值越大环境声回升越平缓丝滑。",
        "type": "int",
        "slider": {
          "min": 150,
          "max": 1500,
          "step": 50
        },
        "default": 650
      },
      "mix_mode": {
        "description": "人声与环境混音模式",
        "hint": "constant_carve 为真实 ASMR 默认模式（环境音恒定平稳，仅对中置 2.5 kHz 静默让位，零泵浦抽吸）；constant_flat 为纯恒定；podcast_ducking 为传统播客动态侧链压低。",
        "type": "string",
        "options": [
          "constant_carve",
          "constant_flat",
          "podcast_ducking"
        ],
        "labels": [
          "恒定环境音 + 静态 M/S 频谱让位 · ASMR 推荐 (constant_carve)",
          "纯恒定环境底床 (constant_flat)",
          "播客动态侧链闪避 (podcast_ducking)"
        ],
        "default": "constant_carve"
      },
      "ms_carve_depth_db": {
        "description": "静态 M/S 中置频谱让位深度（dB）",
        "hint": "范围 -6.0 至 0.0 dB；仅对环境底床的中置声道（Mid）施加恒定轻柔凹陷，立体声侧翼（Side）完整保留，零呼吸抽吸感，推荐 -2.5 dB。",
        "type": "float",
        "slider": {
          "min": -6.0,
          "max": 0.0,
          "step": 0.5
        },
        "default": -2.5
      },
      "ms_carve_freq_hz": {
        "description": "静态 M/S 频谱让位中心频率（Hz）",
        "hint": "范围 1200–4500 Hz；聚焦人声清晰度核心频段，默认 2500 Hz，让人声在雨声与壁炉中自然通透浮现。",
        "type": "float",
        "slider": {
          "min": 1200.0,
          "max": 4500.0,
          "step": 100.0
        },
        "default": 2500.0
      },
      "room_preset": {
        "description": "共享物理房间早期反射预设",
        "hint": "通过 1–2 阶鞋盒镜像声源（ISM）为干声人声与拟音叠加微弱一致的早期墙面反射，消除贴耳人声与环境声的割裂感。",
        "type": "string",
        "options": [
          "warm_bedroom",
          "wooden_cabin",
          "quiet_studio",
          "off"
        ],
        "labels": [
          "暖意卧室 · 推荐 (warm_bedroom)",
          "原木小屋 (wooden_cabin)",
          "静谧录音棚 (quiet_studio)",
          "关闭房间早期反射 (off)"
        ],
        "default": "warm_bedroom"
      },
      "room_wet_voice": {
        "description": "人声早期反射湿声比例",
        "hint": "范围 0.00–0.25；极低比例（默认 0.035）在保留贴耳亲密干声的同时让耳语自然融入房间空间。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 0.25,
          "step": 0.005
        },
        "default": 0.035
      },
      "room_wet_foley": {
        "description": "拟音与触发音早期反射湿声比例",
        "hint": "范围 0.00–0.40；默认 0.16 让翻书、布料摩擦等空间拟音更具真实立体室感。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 0.4,
          "step": 0.02
        },
        "default": 0.16
      },
      "prefer_real_assets": {
        "description": "优先使用真实 CC0 录音素材",
        "hint": "开启后细雨、壁炉、心跳、冬风与棉被等声景优先选用内置真实 CC0 无损录音并进行互质多周期无缝循环，无对应录音时再无缝回退纯数学程序化合成。",
        "type": "bool",
        "default": true
      }
    }
  },
  "subtitles_visual": {
    "description": "双语字幕与画面",
    "hint": "配置毫秒级零漂移 .ass 柔光双语字幕排版、Markdown 双语剧本导出与呼吸感星光视觉动效。",
    "type": "object",
    "items": {
      "subtitle_mode": {
        "description": "字幕显示模式",
        "hint": "按需切换双语上下排布、单语显示或关闭字幕；字幕时间轴严格对齐真实波形采样数。",
        "type": "string",
        "options": [
          "bilingual_jp_zh",
          "bilingual_zh_jp",
          "primary_only",
          "secondary_only",
          "off"
        ],
        "labels": [
          "双语：上主下译 / 日中 (bilingual_jp_zh)",
          "双语：上译下主 / 中日 (bilingual_zh_jp)",
          "仅显示主轨台词 (primary_only)",
          "仅显示译文台词 (secondary_only)",
          "隐藏字幕 (off)"
        ],
        "default": "bilingual_jp_zh"
      },
      "burn_subtitles": {
        "description": "将 .ass 柔光字幕硬烧录进视频画面",
        "hint": "开启后在 QQ 手机/电脑端直接播放即可呈现影院级双语柔光字幕；关闭则仅单独输出 .ass 字幕文件。",
        "type": "bool",
        "default": true
      },
      "export_markdown_script": {
        "description": "同步导出 .md 双语剧本",
        "hint": "开启后每次渲染均生成带时间戳与耳位标注的整洁 Markdown 双语台本，便于收藏与回顾。",
        "type": "bool",
        "default": true
      },
      "subtitle_font_primary": {
        "description": "主字幕字体名称",
        "hint": "填写本机已安装字体（如 Noto Sans CJK SC、Microsoft YaHei、Yu Gothic），FFmpeg libass 将按字体族自动回退。",
        "type": "string",
        "default": "Noto Sans CJK SC"
      },
      "subtitle_font_secondary": {
        "description": "副字幕 / 译文字体名称",
        "hint": "用于译文行的柔和字体，建议与主字幕形成轻盈层级对比。",
        "type": "string",
        "default": "Microsoft YaHei"
      },
      "subtitle_font_size_primary": {
        "description": "主字幕字号（基于 1080p 画布）",
        "hint": "范围 24–72；libass 会按输出分辨率自动等比缩放，推荐 46–54。",
        "type": "int",
        "slider": {
          "min": 24,
          "max": 72,
          "step": 2
        },
        "default": 50
      },
      "subtitle_font_size_secondary": {
        "description": "副字幕字号（基于 1080p 画布）",
        "hint": "范围 18–56；通常比主字幕小 12–16 号以保持优雅视觉层次。",
        "type": "int",
        "slider": {
          "min": 18,
          "max": 56,
          "step": 2
        },
        "default": 34
      },
      "subtitle_blur": {
        "description": "字幕柔光羽化半径（blur）",
        "hint": "范围 0.0–4.0；柔和边缘光晕使深夜暗色背景下的文字更护眼柔和。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 4.0,
          "step": 0.2
        },
        "default": 1.8
      },
      "subtitle_safe_margin_v": {
        "description": "底部安全边距（像素）",
        "hint": "范围 24–160；避开 QQ 手机全屏进度条与全面屏底部手势条，确保双语字幕完整不遮挡。",
        "type": "int",
        "slider": {
          "min": 24,
          "max": 160,
          "step": 4
        },
        "default": 52
      },
      "visual_theme": {
        "description": "默认视觉氛围主题",
        "hint": "未指定自定义或角色封面时使用的程序化电影级夜景渐变与光斑配色。",
        "type": "string",
        "options": [
          "starlight_bokeh",
          "rain_window",
          "fireplace_glow",
          "aurora_mist",
          "minimal_clean"
        ],
        "labels": [
          "星光焦外 (starlight_bokeh)",
          "微雨窗畔 (rain_window)",
          "壁炉暖光 (fireplace_glow)",
          "极光薄雾 (aurora_mist)",
          "极简暗夜 (minimal_clean)"
        ],
        "default": "starlight_bokeh"
      },
      "ken_burns_enabled": {
        "description": "启用呼吸感 Ken-Burns 缓慢运镜",
        "hint": "默认关闭，保持静谧安眠的静态画卷质感；开启后画面缓慢微幅呼吸推拉。",
        "type": "bool",
        "default": false
      },
      "bokeh_density": {
        "description": "无缝星光 / 焦外粒子密度",
        "hint": "范围 0–60；默认 0 关闭，避免夜间助眠时有光斑闪动分心；需要微光氛围时可手动调大。",
        "type": "int",
        "slider": {
          "min": 0,
          "max": 60,
          "step": 2
        },
        "default": 0
      },
      "audio_glow_bar_enabled": {
        "description": "启用底部柔和音频呼吸光波",
        "hint": "默认关闭，避免底部声波条频繁跳动干扰安眠；需要可视化声纹时可手动开启。",
        "type": "bool",
        "default": false
      }
    }
  },
  "video_delivery": {
    "description": "视频编码与交付",
    "hint": "管理输出格式、分辨率、码率、双遍 EBU R128 睡前响度归一化、FFmpeg 硬件编码探测与聊天推送策略。",
    "type": "object",
    "items": {
      "output_format": {
        "description": "成品导出格式",
        "hint": "mp4 输出带静谧封面与双语字幕的完整视频；audio_only 仅导出无损/高码率双耳音频；both 同时保留两者。",
        "type": "string",
        "options": [
          "mp4",
          "audio_only",
          "both"
        ],
        "labels": [
          "完整双耳字幕视频 (.mp4)",
          "纯享双耳音频 (.wav / .m4a)",
          "视频与纯享音频双输出 (both)"
        ],
        "default": "mp4"
      },
      "resolution": {
        "description": "视频输出分辨率",
        "hint": "720p 兼具清晰度与 QQ 秒传体积，1080p 适合大屏与收藏，480p 渲染最快且体积最小。",
        "type": "string",
        "options": [
          "480p",
          "720p",
          "1080p"
        ],
        "labels": [
          "480p 轻量便携 (854×480)",
          "720p 均衡高清 · 推荐 (1280×720)",
          "1080p 影院臻享 (1920×1080)"
        ],
        "default": "720p"
      },
      "video_fps": {
        "description": "视频帧率（FPS）",
        "hint": "ASMR 慢速呼吸画面推荐 24 FPS，兼顾电影丝滑感与极小体积。",
        "type": "int",
        "options": [
          15,
          24,
          30
        ],
        "labels": [
          "15 FPS（超轻体积）",
          "24 FPS（电影柔顺推荐）",
          "30 FPS（高帧细腻）"
        ],
        "default": 24
      },
      "video_crf": {
        "description": "视频画质压缩等级（CRF / CQ）",
        "hint": "范围 16–30；数值越小画质越高但体积越大，推荐 22–24。",
        "type": "int",
        "slider": {
          "min": 16,
          "max": 30,
          "step": 1
        },
        "default": 23
      },
      "audio_bitrate_kbps": {
        "description": "AAC 立体声音频码率（kbps）",
        "hint": "范围 96–320 kbps；192–256 kbps 可充分保留双耳空间相位与气声高频细节。",
        "type": "int",
        "slider": {
          "min": 96,
          "max": 320,
          "step": 16
        },
        "default": 192
      },
      "target_lufs": {
        "description": "EBU R128 目标综合响度（LUFS）",
        "hint": "范围 -24.0 至 -12.0 LUFS；深夜戴耳机哄睡强烈推荐 -19 至 -17 LUFS，平稳防惊醒。",
        "type": "float",
        "slider": {
          "min": -24.0,
          "max": -12.0,
          "step": 0.5
        },
        "default": -18.0
      },
      "true_peak_dbtp": {
        "description": "最大真峰值上限（dBTP）",
        "hint": "范围 -3.0 至 -0.5 dBTP；默认 -1.5 dBTP 留足编码余量，彻底杜绝 AAC 压缩削波爆音。",
        "type": "float",
        "slider": {
          "min": -3.0,
          "max": -0.5,
          "step": 0.1
        },
        "default": -1.5
      },
      "encoder_preference": {
        "description": "H.264 视频编码器偏好",
        "hint": "auto 会自动实测 NVENC / QSV / AMF 硬件加速并在无独显时无缝回退 libx264。",
        "type": "string",
        "options": [
          "auto",
          "nvenc",
          "qsv",
          "amf",
          "libx264"
        ],
        "labels": [
          "Auto / 自动探测最优硬件加速（推荐）",
          "NVIDIA NVENC (h264_nvenc)",
          "Intel QuickSync (h264_qsv)",
          "AMD AMF (h264_amf)",
          "CPU 软编码 (libx264)"
        ],
        "default": "auto"
      },
      "ffmpeg_path": {
        "description": "FFmpeg 可执行文件路径（留空自动探测）",
        "hint": "留空将自动探测 D:\\ffmpeg\\bin\\ffmpeg.exe 与系统 PATH；如安装在自定义目录可填写完整路径。",
        "type": "string",
        "default": ""
      },
      "auto_deliver_chat": {
        "description": "渲染完成后自动推送成品到当前聊天",
        "hint": "开启后，通过 QQ / 聊天发起的制作任务完成后会自动发送成品视频或音频文件。",
        "type": "bool",
        "default": true
      },
      "deliver_progress_notices": {
        "description": "聊天中发送关键阶段进度提示",
        "hint": "默认关闭以保持私聊角色沉浸感（WebUI 画廊自带实时进度条）；开启后会在配音与封装阶段发送系统进度提示。",
        "type": "bool",
        "default": false
      },
      "max_chat_file_mb": {
        "description": "聊天直传最大文件体积限制（MB，0=不人为设限）",
        "hint": "0 = 不人为设限（遵循真实平台上限，例如 QQ / SnowLuma 支持最高 1.5 GB 在线视频直传与 4 GB 离线文件；仅需在弱网或特定平台主动限制时手动填入大于 0 的 MB 数）。",
        "type": "int",
        "slider": {
          "min": 0,
          "max": 4096,
          "step": 10
        },
        "default": 0
      }
    }
  },
  "performance": {
    "description": "性能与缓存",
    "hint": "控制异步渲染队列并发度、每句 SHA-256 断点续传缓存周期与临时文件清理。",
    "type": "object",
    "items": {
      "max_concurrent_jobs": {
        "description": "同时执行的最大渲染任务数",
        "hint": "范围 1–8；控制后台同时进行的 ASMR 渲染作业数，避免低内存机器资源争用。",
        "type": "int",
        "slider": {
          "min": 1,
          "max": 8,
          "step": 1
        },
        "default": 2
      },
      "tts_concurrency": {
        "description": "单任务并发 TTS 配音请求数",
        "hint": "范围 1–8；适度并发可大幅缩短长篇 ASMR 合成耗时，过高可能触发部分 TTS 服务限流。",
        "type": "int",
        "slider": {
          "min": 1,
          "max": 8,
          "step": 1
        },
        "default": 3
      },
      "enable_segment_checkpoint": {
        "description": "启用分段 SHA-256 断点续传缓存",
        "hint": "强烈建议开启：每个已配音分镜落盘缓存，断网续跑、微调耳位或单句重录时跳过未变动片段。",
        "type": "bool",
        "default": true
      },
      "cache_retention_days": {
        "description": "分段缓存与历史成品保留天数",
        "hint": "范围 1–365 天；超出期限的旧分段缓存将在清理周期中自动回收磁盘空间。",
        "type": "int",
        "slider": {
          "min": 1,
          "max": 365,
          "step": 1
        },
        "default": 30
      },
      "keep_intermediate_wav": {
        "description": "保留母带无损 WAV 中间文件",
        "hint": "开启后在成品目录保留 48 kHz 立体声母带 .wav，便于二次精修或收藏；关闭可节省磁盘空间。",
        "type": "bool",
        "default": false
      },
      "temp_cleanup_on_finish": {
        "description": "渲染结束自动清理临时工作区",
        "hint": "开启后无论成功、失败或取消都会自动删除 Bokeh 临时帧与中间编码文件，保持目录整洁。",
        "type": "bool",
        "default": true
      }
    }
  },
  "cep": {
    "description": "陪伴体系联动 CEP v2.5",
    "hint": "当检测到「我会永远陪着你」(private_companion) 时通过纯字典安全边界自动热升级；未安装陪伴插件时自动静默跳过，零报错零残留。",
    "type": "object",
    "items": {
      "enable_cep_integration": {
        "description": "启用 CEP v2.5 陪伴体系自动联动",
        "hint": "总开关：开启后自动响应 on_companion_cep_ready 并按下方细分选项热挂载能力。",
        "type": "bool",
        "default": true
      },
      "inherit_role_identity": {
        "description": "自动继承陪伴角色人设与心境",
        "hint": "通过 role_identity.read / role_context.read 自动带入角色称呼、语气与当下状态，让 ASMR 剧本更贴合人设。",
        "type": "bool",
        "default": true
      },
      "auto_generate_role_cover": {
        "description": "自动调用角色一致画图生成专属封面",
        "hint": "通过 CEP media.image.generate 生成贴合角色当下穿搭与场景氛围的夜景封面，失败时自动回退程序化主题封面。",
        "type": "bool",
        "default": true
      },
      "cover_image_route": {
        "description": "封面生图线路偏好",
        "hint": "auto 跟随陪伴默认顺序，也可指定具体线路如 online:hajimi-gpt26-flare 或 nai",
        "type": "string",
        "default": "auto"
      },
      "cover_failover_on_timeout": {
        "description": "封面超时自动切备用线路",
        "hint": "当首选线路超时未确认（backend_result_unconfirmed）时，跳过已超时线路并按陪伴线路表顺序尝试下一条不同备用线路（绝不重复请求同一超时线路）",
        "type": "bool",
        "default": true
      },
      "acquire_activity_lease": {
        "description": "录制与共听期间挂起忙碌租约防打扰",
        "hint": "通过 activity_lease.manage 告知陪伴内核正在录制或共听 ASMR，避免主动联系消息突然打断氛围。",
        "type": "bool",
        "default": true
      },
      "record_afterglow_on_complete": {
        "description": "完成后写入温柔余韵衔接私聊",
        "hint": "通过 afterglow.record 写入温和的共听余韵，让角色在私聊中自然延续哄睡后的温柔对话。",
        "type": "bool",
        "default": true
      },
      "register_companion_panel": {
        "description": "在陪伴小屋挂载快捷入口卡片",
        "hint": "通过 register_capability_panel 注册「陪伴ASMR」快捷入口与设置槽位；卸载本插件即刻彻底消失，零幽灵界面。",
        "type": "bool",
        "default": true
      },
      "afterglow_tone_hint": {
        "description": "余韵衔接语气提示词",
        "hint": "写入 CEP afterglow 时附带的温和氛围提示，用于指导角色在收听结束后的私聊口吻。",
        "type": "string",
        "default": "温柔余韵，自然延续刚才耳畔哄睡后的松弛感"
      }
    }
  },
  "ai_soundscape": {
    "description": "AI 声景与素材库",
    "hint": "配置可插拔 AI Text-to-Audio（支持 302.ai / ElevenLabs / Stability / fal.ai / 自定义 HTTP）、Freesound CC0 在线搜与自定义 KU100 素材上传上限；所有密钥均采用 4 态脱敏保护，绝不明文回传前端。",
    "type": "object",
    "items": {
      "t2a_enabled": {
        "description": "启用 AI 声景现做（Text-to-Audio）",
        "hint": "开启并配置下方密钥后，创作工坊与 LLM 导演可根据剧本场景实时生成专属环境底床与拟音并按 SHA-256 持久化缓存，重复提示词零额外费用。",
        "type": "bool",
        "default": false
      },
      "t2a_provider": {
        "description": "首选 AI 声景生成引擎",
        "hint": "国内网络推荐 302.ai 中转预设（elevenlabs_302 或 47 秒长底床 stable_audio_302），也支持直连 ElevenLabs / Stability / fal.ai 或自建 custom_http 接口。",
        "type": "string",
        "options": [
          "elevenlabs_302",
          "stable_audio_302",
          "elevenlabs",
          "stability",
          "fal",
          "custom_http"
        ],
        "labels": [
          "302.ai · ElevenLabs Sound v2（推荐）(elevenlabs_302)",
          "302.ai · Stable Audio 47秒长底床 (stable_audio_302)",
          "ElevenLabs 官方 Sound Effects v2 (elevenlabs)",
          "Stability AI · Stable Audio 2.5 (stability)",
          "fal.ai 音效接口 (fal)",
          "自定义 HTTP / 本地自托管接口 (custom_http)"
        ],
        "default": "elevenlabs_302"
      },
      "t2a_fallback_provider": {
        "description": "备用 AI 声景容灾引擎（可选）",
        "hint": "当首选 T2A 引擎失败、超时或触发安全过滤时自动切换的备用引擎；留空则直接回退本地与 CC0 真实素材库。",
        "type": "string",
        "options": [
          "",
          "stable_audio_302",
          "elevenlabs_302",
          "elevenlabs",
          "stability",
          "fal",
          "custom_http"
        ],
        "labels": [
          "不启用备用引擎（直接回退 CC0 素材库）",
          "302.ai · Stable Audio 47秒长底床 (stable_audio_302)",
          "302.ai · ElevenLabs Sound v2 (elevenlabs_302)",
          "ElevenLabs 官方 Sound Effects v2 (elevenlabs)",
          "Stability AI · Stable Audio 2.5 (stability)",
          "fal.ai 音效接口 (fal)",
          "自定义 HTTP / 本地自托管接口 (custom_http)"
        ],
        "default": ""
      },
      "t2a_api_key": {
        "description": "AI 声景 API 密钥（安全脱敏）",
        "hint": "仅保存在本机服务端配置中，前端永不回传明文；留空保存不会覆盖已保存密钥，需移除请点击「清除密钥」。",
        "type": "string",
        "default": "",
        "secret": true
      },
      "t2a_base_url": {
        "description": "自定义 T2A 接口 Base URL（留空使用预设默认）",
        "hint": "留空自动使用所选引擎默认 HTTPS 地址（如 https://api.302.ai）；使用第三方中转或自托管模型时可填写自定义接口地址。",
        "type": "string",
        "default": ""
      },
      "t2a_auth_header_mode": {
        "description": "T2A 鉴权请求头模式",
        "hint": "auto 自动按引擎与域名适配（302.ai / Stability 用 Bearer，ElevenLabs 官方用 xi-api-key，fal.ai 用 Key）；中转服务若需强制指定可手动切换。",
        "type": "string",
        "options": [
          "auto",
          "bearer",
          "xi-api-key",
          "fal_key"
        ],
        "labels": [
          "自动按引擎与域名适配 (auto)",
          "Authorization: Bearer <key> (bearer)",
          "xi-api-key: <key> (xi-api-key)",
          "Authorization: Key <key> (fal_key)"
        ],
        "default": "auto"
      },
      "t2a_model_id": {
        "description": "T2A 模型 ID",
        "hint": "留空自动按所选引擎选用默认模型（如 eleven_text_to_sound_v2 / stable-audio-2.5 / fal-ai/elevenlabs/sound-effects/v2）；切换自建服务或特定模型时可手动指定。",
        "type": "string",
        "default": ""
      },
      "t2a_prompt_influence": {
        "description": "T2A 提示词贴合强度",
        "hint": "范围 0.00–1.00；控制 ElevenLabs / fal 生成结果对提示词细节的遵循程度，默认 0.45 兼顾自然质感与准确度。",
        "type": "float",
        "slider": {
          "min": 0.0,
          "max": 1.0,
          "step": 0.05
        },
        "default": 0.45
      },
      "t2a_default_loop_sec": {
        "description": "AI 声景默认单段生成时长（秒）",
        "hint": "范围 5.0–190.0 秒；默认 30.0 秒（ElevenLabs v2 最高支持 30 秒，Stable Audio 302 支持 47 秒，Stability 支持 190 秒，超长作品自动多周期无缝循环）。",
        "type": "float",
        "slider": {
          "min": 5.0,
          "max": 190.0,
          "step": 1.0
        },
        "default": 30.0
      },
      "t2a_timeout_sec": {
        "description": "AI 声景生成请求超时（秒）",
        "hint": "范围 10.0–300.0 秒；长底床音频生成耗时较高，默认 90 秒防止过早中断。",
        "type": "float",
        "slider": {
          "min": 10.0,
          "max": 300.0,
          "step": 5.0
        },
        "default": 90.0
      },
      "freesound_api_key": {
        "description": "Freesound CC0 API 密钥（可选，安全脱敏）",
        "hint": "可选填写免费申请的 Freesound API v2 Token，在「声源库 → Freesound CC0 在线搜」一键检索并缓存 192 kbps CC0 真实环境音与拟音。",
        "type": "string",
        "default": "",
        "secret": true
      },
      "max_asset_upload_mb": {
        "description": "自定义音频素材单文件上传上限（MB）",
        "hint": "范围 5–500 MB；限制在 WebUI 声源库导入本地 KU100 双耳触发音或长段 48kHz 无损 FLAC/WAV 环境音时的单文件体积，默认 100 MB。",
        "type": "int",
        "slider": {
          "min": 5,
          "max": 500,
          "step": 5
        },
        "default": 100
      }
    }
  }
},
  units: {
  "general.default_duration_min": "分钟",
  "general.default_segment_count": "句",
  "tts.tts_speed": "×",
  "tts.tts_idle_timeout_sec": "秒",
  "tts.tts_retry_attempts": "次",
  "tts.tts_retry_backoff_sec": "秒",
  "tts.voice_gain_db": "dB",
  "binaural.sample_rate_hz": "Hz",
  "binaural.default_distance_m": "米",
  "binaural.pan_width_scale": "×",
  "binaural.proximity_warmth_db": "dB",
  "binaural.deesser_strength": "",
  "binaural.breath_softening": "",
  "binaural.crossfade_ms": "毫秒",
  "soundscape.ambient_mix_percent": "%",
  "soundscape.heartbeat_bpm": "BPM",
  "soundscape.ducking_depth_db": "dB",
  "soundscape.ducking_release_ms": "毫秒",
  "subtitles_visual.subtitle_font_size_primary": "pt",
  "subtitles_visual.subtitle_font_size_secondary": "pt",
  "subtitles_visual.subtitle_blur": "px",
  "subtitles_visual.subtitle_safe_margin_v": "px",
  "subtitles_visual.bokeh_density": "",
  "video_delivery.video_fps": "FPS",
  "video_delivery.video_crf": "CRF",
  "video_delivery.audio_bitrate_kbps": "kbps",
  "video_delivery.target_lufs": "LUFS",
  "video_delivery.true_peak_dbtp": "dBTP",
  "video_delivery.max_chat_file_mb": "MB",
  "performance.max_concurrent_jobs": "个",
  "performance.tts_concurrency": "并发",
  "performance.cache_retention_days": "天",
  "binaural.default_elevation_deg": "°",
  "soundscape.ms_carve_depth_db": "dB",
  "soundscape.ms_carve_freq_hz": "Hz",
  "ai_soundscape.t2a_default_loop_sec": "秒",
  "ai_soundscape.t2a_timeout_sec": "秒",
  "ai_soundscape.max_asset_upload_mb": "MB"
},
  defaultConfig: {
  "general": {
    "enabled": true,
    "default_preset": "sleep_whisper",
    "default_duration_min": 12,
    "default_segment_count": 24,
    "default_language_pair": "ja-zh",
    "auto_title_prefix": "「星光耳语」",
    "script_llm_provider_id": ""
  },
  "tts": {
    "primary_tts_provider_id": "",
    "fallback_tts_provider_ids": [],
    "tts_voice_override": "",
    "tts_speed": 0.92,
    "tts_idle_timeout_sec": 25,
    "tts_retry_attempts": 4,
    "tts_retry_backoff_sec": 2.0,
    "voice_gain_db": 0.0,
    "enable_inline_vocal_tags": true,
    "tts_tag_dialect": "auto",
    "whisper_provider_id": "",
    "soft_breath_provider_id": ""
  },
  "binaural": {
    "enable_binaural": true,
    "hrtf_mode": "auto_ku100",
    "enable_nearfield_dvf": true,
    "default_elevation_deg": 0.0,
    "sample_rate_hz": 48000,
    "default_distance_m": 0.28,
    "pan_width_scale": 1.0,
    "proximity_warmth_db": 3.0,
    "deesser_strength": 0.55,
    "breath_softening": 0.5,
    "crossfade_ms": 180,
    "custom_sofa_path": ""
  },
  "soundscape": {
    "ambient_mix_percent": 20,
    "rain_level": 0.35,
    "raindrops_level": 0.25,
    "fireplace_level": 0.0,
    "wind_level": 0.15,
    "fabric_level": 0.12,
    "heartbeat_level": 0.0,
    "heartbeat_bpm": 52,
    "room_tone_level": 0.18,
    "ducking_depth_db": 0.0,
    "ducking_release_ms": 650,
    "mix_mode": "constant_carve",
    "ms_carve_depth_db": -2.5,
    "ms_carve_freq_hz": 2500.0,
    "room_preset": "warm_bedroom",
    "room_wet_voice": 0.035,
    "room_wet_foley": 0.16,
    "prefer_real_assets": true
  },
  "subtitles_visual": {
    "subtitle_mode": "bilingual_jp_zh",
    "burn_subtitles": true,
    "export_markdown_script": true,
    "subtitle_font_primary": "Noto Sans CJK SC",
    "subtitle_font_secondary": "Microsoft YaHei",
    "subtitle_font_size_primary": 50,
    "subtitle_font_size_secondary": 34,
    "subtitle_blur": 1.8,
    "subtitle_safe_margin_v": 52,
    "visual_theme": "starlight_bokeh",
    "ken_burns_enabled": false,
    "bokeh_density": 0,
    "audio_glow_bar_enabled": false
  },
  "video_delivery": {
    "output_format": "mp4",
    "resolution": "720p",
    "video_fps": 24,
    "video_crf": 23,
    "audio_bitrate_kbps": 192,
    "target_lufs": -18.0,
    "true_peak_dbtp": -1.5,
    "encoder_preference": "auto",
    "ffmpeg_path": "",
    "auto_deliver_chat": true,
    "deliver_progress_notices": false,
    "max_chat_file_mb": 0
  },
  "performance": {
    "max_concurrent_jobs": 2,
    "tts_concurrency": 3,
    "enable_segment_checkpoint": true,
    "cache_retention_days": 30,
    "keep_intermediate_wav": false,
    "temp_cleanup_on_finish": true
  },
  "cep": {
    "enable_cep_integration": true,
    "inherit_role_identity": true,
    "auto_generate_role_cover": true,
    "cover_image_route": "auto",
    "cover_failover_on_timeout": true,
    "acquire_activity_lease": true,
    "record_afterglow_on_complete": true,
    "register_companion_panel": true,
    "afterglow_tone_hint": "温柔余韵，自然延续刚才耳畔哄睡后的松弛感"
  },
  "ai_soundscape": {
    "t2a_enabled": false,
    "t2a_provider": "elevenlabs_302",
    "t2a_fallback_provider": "",
    "t2a_api_key": "",
    "t2a_base_url": "",
    "t2a_auth_header_mode": "auto",
    "t2a_model_id": "",
    "t2a_prompt_influence": 0.45,
    "t2a_default_loop_sec": 30.0,
    "t2a_timeout_sec": 90.0,
    "freesound_api_key": "",
    "max_asset_upload_mb": 100
  }
},
  presets: [
  {
    "preset_id": "sleep_whisper",
    "name_zh": "耳畔哄睡",
    "name_en": "Sleep Whisper",
    "tagline_zh": "0.22m 贴耳气声 · 柔和左右慢扫耳 · 星光焦外",
    "description_zh": "专为深夜入眠打造的极近场耳语配方：细腻低频温暖度搭配 6.8 kHz 齿音柔化，伴随极轻晚风与被褥衣料声，帮你慢慢放下思绪安稳入睡。",
    "accent_color": "#8B9CFF",
    "default_duration_min": 15,
    "default_distance_m": 0.22,
    "binaural": {
      "enabled": true,
      "sample_rate": 48000,
      "pan_width_scale": 1.0,
      "proximity_warmth_db": 3.5,
      "deesser_strength": 0.65,
      "breath_softening": 0.6,
      "crossfade_ms": 220.0,
      "custom_sofa_path": "",
      "hrtf_mode": "auto_ku100",
      "enable_nearfield_dvf": true,
      "default_elevation_deg": 0.0
    },
    "soundscape": {
      "ambient_mix_percent": 18.0,
      "rain": 0.18,
      "raindrops": 0.1,
      "fireplace": 0.0,
      "wind": 0.22,
      "fabric": 0.2,
      "heartbeat": 0.0,
      "heartbeat_bpm": 56.0,
      "room_tone": 0.2,
      "ducking_depth_db": 0.0,
      "ducking_attack_ms": 80.0,
      "ducking_release_ms": 750.0,
      "seed": 101,
      "mix_mode": "constant_carve",
      "ms_carve_depth_db": -2.5,
      "ms_carve_freq_hz": 2500.0,
      "room_preset": "warm_bedroom",
      "room_wet_voice": 0.03,
      "room_wet_foley": 0.16,
      "prefer_real_assets": true
    },
    "subtitle_style": {
      "mode": "bilingual_jp_zh",
      "burn_in": true,
      "export_markdown": true,
      "font_primary": "Noto Sans CJK SC",
      "font_secondary": "Microsoft YaHei",
      "font_size_primary": 50,
      "font_size_secondary": 34,
      "primary_color_ass": "&H00F8FAFC",
      "secondary_color_ass": "&H00D8DEE9",
      "outline_color_ass": "&H55101624",
      "back_color_ass": "&H70090D18",
      "outline_width": 2.0,
      "shadow_depth": 1.0,
      "blur": 2.0,
      "fade_in_ms": 240,
      "fade_out_ms": 300,
      "safe_margin_h": 120,
      "safe_margin_v": 52,
      "max_chars_per_line": 26
    },
    "video": {
      "output_format": "mp4",
      "resolution": "720p",
      "fps": 24,
      "crf": 23,
      "audio_bitrate_kbps": 192,
      "target_lufs": -18.5,
      "true_peak_dbtp": -1.5,
      "lra_target": 16.0,
      "encoder_preference": "auto",
      "visual_theme": "starlight_bokeh",
      "ken_burns_enabled": false,
      "bokeh_density": 0,
      "audio_glow_bar_enabled": false,
      "ffmpeg_path": "",
      "cover_image_path": ""
    },
    "sample_segments": [
      {
        "index": 0,
        "text_spoken": "ねえ、今日も一日おつかれさま。もう何も考えなくていいよ。",
        "text_subtitle_primary": "ねえ、今日も一日おつかれさま。もう何も考えなくていいよ。",
        "text_subtitle_secondary": "呐，今天一整天也辛苦啦。现在什么都不用再想了哦。",
        "pause_after_sec": 1.6,
        "pan_start_deg": -55.0,
        "pan_end_deg": -20.0,
        "distance_m": 0.22,
        "emotion": "whisper",
        "whisper_hint": "soft close left ear"
      },
      {
        "index": 1,
        "text_spoken": "ゆっくり目を閉じて、呼吸に合わせて力を抜いてね。",
        "text_subtitle_primary": "ゆっくり目を閉じて、呼吸に合わせて力を抜いてね。",
        "text_subtitle_secondary": "慢慢闭上眼睛，跟着呼吸把肩膀放松下来吧。",
        "pause_after_sec": 2.0,
        "pan_start_deg": -15.0,
        "pan_end_deg": 55.0,
        "distance_m": 0.2,
        "emotion": "sleepy",
        "whisper_hint": "slow gentle sweep to right ear"
      }
    ]
  },
  {
    "preset_id": "rainy_fireplace",
    "name_zh": "雨夜壁炉",
    "name_en": "Rainy Fireplace",
    "tagline_zh": "窗外粉噪细雨 · 泊松微雨滴 · 暖炉柴火噼啪",
    "description_zh": "雨声与暖炉交织的沉浸式避风港：窗外绵密细雨与晶莹微气泡雨滴层层铺开，屋里壁炉轻柔作响，人声在 0.34m 暖意距离中娓娓道来。",
    "accent_color": "#F59E56",
    "default_duration_min": 20,
    "default_distance_m": 0.34,
    "binaural": {
      "enabled": true,
      "sample_rate": 48000,
      "pan_width_scale": 0.88,
      "proximity_warmth_db": 3.0,
      "deesser_strength": 0.55,
      "breath_softening": 0.5,
      "crossfade_ms": 200.0,
      "custom_sofa_path": "",
      "hrtf_mode": "auto_ku100",
      "enable_nearfield_dvf": true,
      "default_elevation_deg": 0.0
    },
    "soundscape": {
      "ambient_mix_percent": 28.0,
      "rain": 0.58,
      "raindrops": 0.45,
      "fireplace": 0.52,
      "wind": 0.18,
      "fabric": 0.08,
      "heartbeat": 0.0,
      "heartbeat_bpm": 58.0,
      "room_tone": 0.16,
      "ducking_depth_db": 0.0,
      "ducking_attack_ms": 80.0,
      "ducking_release_ms": 700.0,
      "seed": 202,
      "mix_mode": "constant_carve",
      "ms_carve_depth_db": -2.5,
      "ms_carve_freq_hz": 2500.0,
      "room_preset": "wooden_cabin",
      "room_wet_voice": 0.04,
      "room_wet_foley": 0.18,
      "prefer_real_assets": true
    },
    "subtitle_style": {
      "mode": "bilingual_jp_zh",
      "burn_in": true,
      "export_markdown": true,
      "font_primary": "Noto Sans CJK SC",
      "font_secondary": "Microsoft YaHei",
      "font_size_primary": 50,
      "font_size_secondary": 34,
      "primary_color_ass": "&H00F8FAFC",
      "secondary_color_ass": "&H00D8DEE9",
      "outline_color_ass": "&H55101624",
      "back_color_ass": "&H70090D18",
      "outline_width": 2.0,
      "shadow_depth": 1.0,
      "blur": 1.8,
      "fade_in_ms": 220,
      "fade_out_ms": 260,
      "safe_margin_h": 120,
      "safe_margin_v": 52,
      "max_chars_per_line": 26
    },
    "video": {
      "output_format": "mp4",
      "resolution": "720p",
      "fps": 24,
      "crf": 23,
      "audio_bitrate_kbps": 192,
      "target_lufs": -18.0,
      "true_peak_dbtp": -1.5,
      "lra_target": 16.0,
      "encoder_preference": "auto",
      "visual_theme": "fireplace_glow",
      "ken_burns_enabled": false,
      "bokeh_density": 0,
      "audio_glow_bar_enabled": false,
      "ffmpeg_path": "",
      "cover_image_path": ""
    },
    "sample_segments": [
      {
        "index": 0,
        "text_spoken": "外は静かな雨だね。暖炉のそばはあったかいから、こっちにおいで。",
        "text_subtitle_primary": "外は静かな雨だね。暖炉のそばはあったかいから、こっちにおいで。",
        "text_subtitle_secondary": "外面下着安静的雨呢。壁炉边很暖和，靠过来一点吧。",
        "pause_after_sec": 1.8,
        "pan_start_deg": -35.0,
        "pan_end_deg": 10.0,
        "distance_m": 0.34,
        "emotion": "warm",
        "whisper_hint": "warm fireside intimacy"
      },
      {
        "index": 1,
        "text_spoken": "雨音とパチパチ鳴る火の音を聴きながら、今夜はゆっくり休もう。",
        "text_subtitle_primary": "雨音とパチパチ鳴る火の音を聴きながら、今夜はゆっくり休もう。",
        "text_subtitle_secondary": "听着雨声和噼啪作响的炉火，今晚就好好休息吧。",
        "pause_after_sec": 2.2,
        "pan_start_deg": 15.0,
        "pan_end_deg": 45.0,
        "distance_m": 0.3,
        "emotion": "gentle",
        "whisper_hint": "cozy relaxed pace"
      }
    ]
  },
  {
    "preset_id": "heartbeat_hug",
    "name_zh": "贴胸心跳",
    "name_en": "Heartbeat Hug",
    "tagline_zh": "0.18m 拥抱距离 · 52 BPM 睡前贴胸心跳 · 柔软被褥摩挲",
    "description_zh": "如依偎在怀中的超近距离安抚配方：温和低通的 52 BPM 双峰扑通睡前慢心跳稳定引导呼吸放缓，搭配轻柔织物摩擦与耳畔轻叹。",
    "accent_color": "#F472B6",
    "default_duration_min": 15,
    "default_distance_m": 0.18,
    "binaural": {
      "enabled": true,
      "sample_rate": 48000,
      "pan_width_scale": 0.92,
      "proximity_warmth_db": 4.2,
      "deesser_strength": 0.68,
      "breath_softening": 0.65,
      "crossfade_ms": 240.0,
      "custom_sofa_path": "",
      "hrtf_mode": "auto_ku100",
      "enable_nearfield_dvf": true,
      "default_elevation_deg": 0.0
    },
    "soundscape": {
      "ambient_mix_percent": 16.0,
      "rain": 0.08,
      "raindrops": 0.0,
      "fireplace": 0.0,
      "wind": 0.05,
      "fabric": 0.38,
      "heartbeat": 0.62,
      "heartbeat_bpm": 52.0,
      "room_tone": 0.18,
      "ducking_depth_db": 0.0,
      "ducking_attack_ms": 80.0,
      "ducking_release_ms": 800.0,
      "seed": 303,
      "mix_mode": "constant_carve",
      "ms_carve_depth_db": -2.5,
      "ms_carve_freq_hz": 2500.0,
      "room_preset": "warm_bedroom",
      "room_wet_voice": 0.03,
      "room_wet_foley": 0.15,
      "prefer_real_assets": true
    },
    "subtitle_style": {
      "mode": "bilingual_jp_zh",
      "burn_in": true,
      "export_markdown": true,
      "font_primary": "Noto Sans CJK SC",
      "font_secondary": "Microsoft YaHei",
      "font_size_primary": 50,
      "font_size_secondary": 34,
      "primary_color_ass": "&H00F8FAFC",
      "secondary_color_ass": "&H00D8DEE9",
      "outline_color_ass": "&H55101624",
      "back_color_ass": "&H70090D18",
      "outline_width": 2.0,
      "shadow_depth": 1.0,
      "blur": 2.0,
      "fade_in_ms": 250,
      "fade_out_ms": 300,
      "safe_margin_h": 120,
      "safe_margin_v": 52,
      "max_chars_per_line": 26
    },
    "video": {
      "output_format": "mp4",
      "resolution": "720p",
      "fps": 24,
      "crf": 23,
      "audio_bitrate_kbps": 192,
      "target_lufs": -18.5,
      "true_peak_dbtp": -1.5,
      "lra_target": 16.0,
      "encoder_preference": "auto",
      "visual_theme": "aurora_mist",
      "ken_burns_enabled": false,
      "bokeh_density": 0,
      "audio_glow_bar_enabled": false,
      "ffmpeg_path": "",
      "cover_image_path": ""
    },
    "sample_segments": [
      {
        "index": 0,
        "text_spoken": "大丈夫、ちゃんとここにいるよ。ほら、鼓動が聞こえる？",
        "text_subtitle_primary": "大丈夫、ちゃんとここにいるよ。ほら、鼓動が聞こえる？",
        "text_subtitle_secondary": "没关系的，我一直都在这里哦。听，能听见心跳声吗？",
        "pause_after_sec": 2.0,
        "pan_start_deg": -25.0,
        "pan_end_deg": -65.0,
        "distance_m": 0.18,
        "emotion": "whisper",
        "whisper_hint": "ultra close embrace"
      },
      {
        "index": 1,
        "text_spoken": "このまま安心しておやすみ。朝までずっとそばにいるからね。",
        "text_subtitle_primary": "このまま安心しておやすみ。朝までずっとそばにいるからね。",
        "text_subtitle_secondary": "就这样安心睡吧，我会一直陪在你身边直到天亮。",
        "pause_after_sec": 2.4,
        "pan_start_deg": 20.0,
        "pan_end_deg": 60.0,
        "distance_m": 0.18,
        "emotion": "sleepy",
        "whisper_hint": "soothing affectionate whisper"
      }
    ]
  },
  {
    "preset_id": "morning_soft",
    "name_zh": "轻语早安",
    "name_en": "Morning Soft",
    "tagline_zh": "0.42m 晨光通透耳语 · 轻风与稀疏晨露 · 柔和唤醒",
    "description_zh": "轻盈清透的清晨伴醒配方：适度拉开空间距离并减轻低频厚重感，伴随淡淡晨风与窗边微雨光影，用温柔声音点亮新一天的开始。",
    "accent_color": "#38BDF8",
    "default_duration_min": 8,
    "default_distance_m": 0.42,
    "binaural": {
      "enabled": true,
      "sample_rate": 48000,
      "pan_width_scale": 0.8,
      "proximity_warmth_db": 1.8,
      "deesser_strength": 0.45,
      "breath_softening": 0.4,
      "crossfade_ms": 140.0,
      "custom_sofa_path": "",
      "hrtf_mode": "auto_ku100",
      "enable_nearfield_dvf": true,
      "default_elevation_deg": 0.0
    },
    "soundscape": {
      "ambient_mix_percent": 18.0,
      "rain": 0.14,
      "raindrops": 0.22,
      "fireplace": 0.0,
      "wind": 0.26,
      "fabric": 0.1,
      "heartbeat": 0.0,
      "heartbeat_bpm": 62.0,
      "room_tone": 0.14,
      "ducking_depth_db": 0.0,
      "ducking_attack_ms": 80.0,
      "ducking_release_ms": 520.0,
      "seed": 404,
      "mix_mode": "constant_carve",
      "ms_carve_depth_db": -2.0,
      "ms_carve_freq_hz": 2500.0,
      "room_preset": "quiet_studio",
      "room_wet_voice": 0.035,
      "room_wet_foley": 0.12,
      "prefer_real_assets": true
    },
    "subtitle_style": {
      "mode": "bilingual_jp_zh",
      "burn_in": true,
      "export_markdown": true,
      "font_primary": "Noto Sans CJK SC",
      "font_secondary": "Microsoft YaHei",
      "font_size_primary": 50,
      "font_size_secondary": 34,
      "primary_color_ass": "&H00F8FAFC",
      "secondary_color_ass": "&H00D8DEE9",
      "outline_color_ass": "&H55101624",
      "back_color_ass": "&H70090D18",
      "outline_width": 2.0,
      "shadow_depth": 1.0,
      "blur": 1.5,
      "fade_in_ms": 200,
      "fade_out_ms": 240,
      "safe_margin_h": 120,
      "safe_margin_v": 52,
      "max_chars_per_line": 26
    },
    "video": {
      "output_format": "mp4",
      "resolution": "720p",
      "fps": 24,
      "crf": 23,
      "audio_bitrate_kbps": 192,
      "target_lufs": -16.5,
      "true_peak_dbtp": -1.5,
      "lra_target": 16.0,
      "encoder_preference": "auto",
      "visual_theme": "rain_window",
      "ken_burns_enabled": false,
      "bokeh_density": 0,
      "audio_glow_bar_enabled": false,
      "ffmpeg_path": "",
      "cover_image_path": ""
    },
    "sample_segments": [
      {
        "index": 0,
        "text_spoken": "おはよう。朝だよ、もう少しだけ伸びをしてから起きようね。",
        "text_subtitle_primary": "おはよう。朝だよ、もう少しだけ伸びをしてから起きようね。",
        "text_subtitle_secondary": "早安。天亮啦，再轻轻伸个懒腰然后起床吧。",
        "pause_after_sec": 1.4,
        "pan_start_deg": -35.0,
        "pan_end_deg": 25.0,
        "distance_m": 0.42,
        "emotion": "soft_smile",
        "whisper_hint": "bright gentle morning greeting"
      },
      {
        "index": 1,
        "text_spoken": "今日もいい一日になりますように。いってらっしゃい。",
        "text_subtitle_primary": "今日もいい一日になりますように。いってらっしゃい。",
        "text_subtitle_secondary": "愿你今天也能度过美好的一天，路上小心哦。",
        "pause_after_sec": 1.5,
        "pan_start_deg": 30.0,
        "pan_end_deg": 0.0,
        "distance_m": 0.38,
        "emotion": "warm",
        "whisper_hint": "gentle encouraging farewell"
      }
    ]
  }
],
  offlineAssets: [
  {
    "asset_id": "cc0_rain_roof_cozy",
    "title_zh": "屋檐细雨（室内屋顶实录）",
    "title_en": "Cozy Rain on Flat Roof (Interior Field Recording)",
    "category": "ambience",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library RAIN, CC0 1.0 Universal)",
    "tags_zh": [
      "雨声",
      "细雨",
      "屋檐雨",
      "助眠",
      "哄睡",
      "雨夜",
      "室内雨"
    ],
    "tags_en": [
      "rain",
      "rainy",
      "roof",
      "interior",
      "cozy",
      "sleep",
      "ambience"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 24.97,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_rain_kitchen_roof",
    "title_zh": "木屋檐雨滴（木质屋顶实录）",
    "title_en": "Rain on Wooden Kitchen Roof",
    "category": "ambience",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library RAIN, CC0 1.0 Universal)",
    "tags_zh": [
      "雨声",
      "雨滴",
      "木屋",
      "下雨",
      "助眠"
    ],
    "tags_en": [
      "rain",
      "raindrops",
      "wood",
      "cabin",
      "roof",
      "ambience"
    ],
    "expected_ext": ".flac",
    "duration_sec": 12.74,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_rain_quiet_thunder",
    "title_zh": "静谧夜雨与远雷（60秒长实录）",
    "title_en": "Quiet Rain and Distant Rolling Thunder (60s)",
    "category": "ambience",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (GOLD TAPE 46 Thunderstorm & Rain, CC0 1.0 Universal)",
    "tags_zh": [
      "雨声",
      "夜雨",
      "远雷",
      "雷雨",
      "长实录",
      "助眠"
    ],
    "tags_en": [
      "rain",
      "quiet rain",
      "thunder",
      "storm",
      "night",
      "ambience"
    ],
    "expected_ext": ".flac",
    "duration_sec": 59.92,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_rain_after_ambient_wm",
    "title_zh": "雨后微澜氛围（Wikimedia CC0）",
    "title_en": "After the Rain Soft Ambient Texture (Wikimedia CC0)",
    "category": "ambience",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Wikimedia Commons Contributor (File:B2B - 155 - Copy of After the rain v3.ogg, CC0 1.0)",
    "tags_zh": [
      "雨后",
      "雨声",
      "氛围",
      "轻柔",
      "冥想"
    ],
    "tags_en": [
      "rain",
      "after rain",
      "ambient",
      "calm",
      "wikimedia"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 0,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fireplace_crackle",
    "title_zh": "暖炉木柴噼啪声（真实炉火实录）",
    "title_en": "Warm Wood Fireplace Crackle (Field Recording)",
    "category": "ambience",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library FIRE, CC0 1.0 Universal)",
    "tags_zh": [
      "壁炉",
      "柴火",
      "噼啪",
      "炉火",
      "篝火",
      "温暖",
      "冬夜"
    ],
    "tags_en": [
      "fireplace",
      "fire",
      "crackle",
      "crackling",
      "campfire",
      "warm",
      "cozy"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 11.41,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fireplace_warm_rumble",
    "title_zh": "壁炉深沉暖火底噪（43秒长实录）",
    "title_en": "Deep Warm Fireplace Rumble (43s)",
    "category": "ambience",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library FIRE, CC0 1.0 Universal)",
    "tags_zh": [
      "壁炉",
      "炉火",
      "暖火",
      "柴火",
      "低频",
      "助眠"
    ],
    "tags_en": [
      "fireplace",
      "fire",
      "rumble",
      "warmth",
      "hearth",
      "ambience"
    ],
    "expected_ext": ".flac",
    "duration_sec": 43.3,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_wind_winter_blizzard",
    "title_zh": "冬夜风雪寒风（45秒无损实录）",
    "title_en": "Cold Winter Blizzard Wind (45s Lossless)",
    "category": "ambience",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library WIND, CC0 1.0 Universal)",
    "tags_zh": [
      "风声",
      "下雪",
      "风雪",
      "冬风",
      "寒风",
      "暴雪",
      "雪夜"
    ],
    "tags_en": [
      "wind",
      "snow",
      "winter",
      "blizzard",
      "cold",
      "storm",
      "ambience"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 45.25,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_wind_winter_long",
    "title_zh": "旷野寒风长环绕（68秒冬风实录）",
    "title_en": "Big Cold Winter Wind (68s Natural Loop)",
    "category": "ambience",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (Red Library Nature Wind, CC0 1.0 Universal)",
    "tags_zh": [
      "风声",
      "下雪",
      "冬风",
      "雪夜",
      "寒风",
      "自然风"
    ],
    "tags_en": [
      "wind",
      "winter",
      "snow",
      "cold wind",
      "nature",
      "ambience"
    ],
    "expected_ext": ".flac",
    "duration_sec": 68.65,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_heartbeat_warm_slow",
    "title_zh": "沉稳心音贴胸实录（52 BPM 睡前慢心率）",
    "title_en": "Warm Steady Human Heartbeat (52 BPM Sleep Master)",
    "category": "heartbeat",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library HUMAN, CC0 1.0 Universal; 52 BPM sleep master)",
    "tags_zh": [
      "心音",
      "心跳",
      "胸口",
      "拥抱",
      "脉搏",
      "贴耳心跳",
      "安抚",
      "52bpm"
    ],
    "tags_en": [
      "heartbeat",
      "heart",
      "pulse",
      "chest",
      "hug",
      "calm",
      "sleep",
      "52bpm",
      "asmr"
    ],
    "expected_ext": ".flac",
    "duration_sec": 27.69,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_breath_deep_slow",
    "title_zh": "深沉慢呼吸与吐息质感（41秒实录）",
    "title_en": "Deep Slow Breathing Resonance (41s)",
    "category": "breath",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (GOLD TAPE 39 Miscellaneous, CC0 1.0 Universal)",
    "tags_zh": [
      "吐息",
      "呼吸",
      "深呼吸",
      "叹息",
      "气声",
      "安眠"
    ],
    "tags_en": [
      "breath",
      "breathing",
      "exhale",
      "inhale",
      "sigh",
      "slow",
      "ambient"
    ],
    "expected_ext": ".flac",
    "duration_sec": 41.18,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_stream_gentle_flow",
    "title_zh": "林间缓溪流水声（32秒无损实录）",
    "title_en": "Slow Gentle River Water Movement (32s)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library WATER, CC0 1.0 Universal)",
    "tags_zh": [
      "水声",
      "溪流",
      "流水",
      "河水",
      "倒水",
      "自然",
      "冥想"
    ],
    "tags_en": [
      "water",
      "stream",
      "river",
      "flow",
      "gentle",
      "nature",
      "foley"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 31.7,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_foley_book_page_flip",
    "title_zh": "轻柔翻书书页声（Kenney RPG CC0）",
    "title_en": "Soft Book Page Flip Foley (Kenney RPG CC0)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Kenney Vleugels (Kenney.nl RPG Audio bookFlip2.ogg, CC0 1.0 Universal)",
    "tags_zh": [
      "翻书",
      "书页",
      "纸张",
      "拟音",
      "读书",
      "触发音"
    ],
    "tags_en": [
      "book",
      "page",
      "bookflip",
      "paper",
      "foley",
      "trigger",
      "kenney"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 0.43,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_foley_book_page_turn_soft",
    "title_zh": "轻翻纸页细微摩擦（Kenney RPG CC0）",
    "title_en": "Gentle Paper Page Turn Soft (Kenney RPG CC0)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Kenney Vleugels (Kenney.nl RPG Audio bookFlip3.ogg, CC0 1.0 Universal)",
    "tags_zh": [
      "翻书",
      "书页",
      "纸张",
      "轻翻",
      "拟音"
    ],
    "tags_en": [
      "book",
      "page",
      "paper",
      "turn",
      "foley",
      "kenney"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 0.23,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fabric_cloth_rustle",
    "title_zh": "柔软衣料轻拂摩擦（Kenney RPG CC0）",
    "title_en": "Soft Cloth Fabric Rustle (Kenney RPG CC0)",
    "category": "fabric",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Kenney Vleugels (Kenney.nl RPG Audio cloth2.ogg, CC0 1.0 Universal)",
    "tags_zh": [
      "衣料",
      "棉被",
      "被窝",
      "布料",
      "摩擦",
      "轻拂"
    ],
    "tags_en": [
      "fabric",
      "cloth",
      "rustle",
      "blanket",
      "bed",
      "kenney"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 0.42,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fabric_blanket_soft",
    "title_zh": "被窝棉被贴耳轻蹭（Kenney RPG CC0）",
    "title_en": "Cozy Blanket Rustle Soft (Kenney RPG CC0)",
    "category": "fabric",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Kenney Vleugels (Kenney.nl RPG Audio cloth4.ogg, CC0 1.0 Universal)",
    "tags_zh": [
      "被窝",
      "棉被",
      "毯子",
      "衣料",
      "布料",
      "助眠"
    ],
    "tags_en": [
      "blanket",
      "fabric",
      "cloth",
      "sheet",
      "pillow",
      "cozy",
      "kenney"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 0.38,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_piano_kawai_c4_soft",
    "title_zh": "远方冬日钢琴轻触 C4（FreePats Kawai CC0）",
    "title_en": "Distant Winter Kawai Upright Piano Soft C4 (FreePats CC0)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "FreePats Project — Upright Piano KW (Gonzalo & Roberto, CC0 1.0 Universal)",
    "tags_zh": [
      "钢琴",
      "冬日钢琴",
      "立式钢琴",
      "轻触",
      "晚安曲",
      "氛围音"
    ],
    "tags_en": [
      "piano",
      "upright",
      "kawai",
      "winter",
      "soft",
      "music",
      "freepats"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 8.03,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_piano_kawai_a3_soft",
    "title_zh": "远方冬日钢琴柔音 A3（FreePats Kawai CC0）",
    "title_en": "Distant Winter Kawai Upright Piano Soft A3 (FreePats CC0)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "FreePats Project — Upright Piano KW (Gonzalo & Roberto, CC0 1.0 Universal)",
    "tags_zh": [
      "钢琴",
      "冬日钢琴",
      "柔音",
      "晚安",
      "乐器"
    ],
    "tags_en": [
      "piano",
      "upright",
      "kawai",
      "winter",
      "soft",
      "chord",
      "freepats"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 6.43,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_piano_kawai_c3_soft",
    "title_zh": "远方冬日钢琴低音 C3（FreePats Kawai CC0）",
    "title_en": "Distant Winter Kawai Upright Piano Soft C3 (FreePats CC0)",
    "category": "foley",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "FreePats Project — Upright Piano KW (Gonzalo & Roberto, CC0 1.0 Universal)",
    "tags_zh": [
      "钢琴",
      "低音钢琴",
      "冬日钢琴",
      "温暖"
    ],
    "tags_en": [
      "piano",
      "upright",
      "kawai",
      "low",
      "warm",
      "freepats"
    ],
    "expected_ext": ".flac",
    "duration_sec": 7.5,
    "sample_rate": 44100
  },
  {
    "asset_id": "cc0_foley_indoor_small_objects",
    "title_zh": "室内微物轻触拟音（48秒细微触发音）",
    "title_en": "Indoor Manipulating Small Objects Foley (48s)",
    "category": "foley",
    "source": "cc0_manifest",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Craig Smith / USC School of Cinematic Arts (SSE Library AMBIENCE, CC0 1.0 Universal)",
    "tags_zh": [
      "拟音",
      "轻触",
      "桌面",
      "室内",
      "触发音",
      "细碎声"
    ],
    "tags_en": [
      "foley",
      "objects",
      "tapping",
      "indoor",
      "subtle",
      "trigger"
    ],
    "expected_ext": ".flac",
    "duration_sec": 48.31,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_ear_cleaning_binaural_fluffy",
    "title_zh": "双耳蓬松绒毛采耳轻扫（真双耳 CC0）",
    "title_en": "Binaural Fluffy Fur Ear Cleaning Sweeps (CC0)",
    "category": "ear_cleaning",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "CAT-FOX_ALEX / Freesound #887068 (ASMR Test 5, CC0 1.0 Universal)",
    "tags_zh": [
      "采耳",
      "双耳",
      "绒毛",
      "蓬松",
      "轻扫",
      "酥麻"
    ],
    "tags_en": [
      "ear_cleaning",
      "binaural",
      "fluffy",
      "fur",
      "asmr",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 40.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_ear_cleaning_soft_bristle",
    "title_zh": "细腻软毛刷轻柔耳道清扫（实录 CC0）",
    "title_en": "Soft Fine Bristle Brush Ear Sweeping (CC0)",
    "category": "ear_cleaning",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Vrymaa / Freesound #753283 (Paintbrush Hairbrush - Soft brush, CC0 1.0 Universal)",
    "tags_zh": [
      "采耳",
      "软毛刷",
      "耳刷",
      "轻柔",
      "实录"
    ],
    "tags_en": [
      "ear_cleaning",
      "soft_brush",
      "bristle",
      "gentle",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 30.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_ear_brushing_binaural_warm",
    "title_zh": "双耳贴耳温热轻揉耳廓（真双耳 CC0）",
    "title_en": "Binaural Warm Close Ear Rubbing Massage (CC0)",
    "category": "ear_brushing",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Elias79 / Freesound #690077 (ASMR Rubbing ear.mp3, CC0 1.0 Universal)",
    "tags_zh": [
      "揉耳",
      "擦音",
      "双耳",
      "耳廓",
      "温热",
      "亲密"
    ],
    "tags_en": [
      "ear_brushing",
      "ear_massage",
      "binaural",
      "rubbing",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 25.72,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_ear_brushing_palm_cupping",
    "title_zh": "掌心包裹深层揉耳摩擦（立体声 CC0）",
    "title_en": "Warm Enveloping Ear Cupping & Windscreen Massage (CC0)",
    "category": "ear_brushing",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Seth_Makes_Sounds / Freesound #621311 (Rubbing The Wind Screen of My Microphone, CC0 1.0 Universal)",
    "tags_zh": [
      "揉耳",
      "擦音",
      "包裹感",
      "深层按摩",
      "双耳"
    ],
    "tags_en": [
      "ear_brushing",
      "ear_cupping",
      "massage",
      "warm",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 30.9,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_ear_licking_binaural_crisp",
    "title_zh": "真双耳贴近清脆轻舔微音（实录 CC0）",
    "title_en": "Binaural Close-Mic Crisp Ear Licking Trigger (CC0)",
    "category": "ear_licking",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "owenfrteam / Freesound #801442 (ASMR licking, CC0 1.0 Universal)",
    "tags_zh": [
      "耳舔",
      "舔耳",
      "双耳",
      "清脆",
      "实录"
    ],
    "tags_en": [
      "ear_licking",
      "binaural",
      "licking",
      "asmr",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 4.01,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_mouth_crisp_tingles_real",
    "title_zh": "贴耳密集清脆口腔水音（实录 CC0）",
    "title_en": "Close-Mic Sparkling ASMR Mouth Tingles (CC0)",
    "category": "mouth_sounds",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "ASMR_Tingles / Freesound #530346 (ASMR Mouth Sounds 1.wav, CC0 1.0 Universal)",
    "tags_zh": [
      "口腔音",
      "水音",
      "清脆",
      "密集触发",
      "实录"
    ],
    "tags_en": [
      "mouth_sounds",
      "saliva",
      "tingles",
      "asmr",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 32.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_heartbeat_deep_sleep_50bpm",
    "title_zh": "50 BPM 深眠温热贴胸心音（舒缓实录 CC0）",
    "title_en": "50 BPM Deep Resting Muffled Chest Heartbeat (CC0)",
    "category": "heartbeat",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "SurpassGlass / Freesound #750177 (50_BPM, CC0 1.0 Universal; cycle-aligned 50 BPM sleep master)",
    "tags_zh": [
      "心音",
      "心跳",
      "50bpm",
      "贴胸",
      "深眠",
      "拥抱"
    ],
    "tags_en": [
      "heartbeat",
      "50bpm",
      "slow",
      "calm",
      "muffled",
      "sleep",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 27.6,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fabric_duvet_snuggle",
    "title_zh": "冬夜暖被窝羽绒被轻蹭（立体声 CC0）",
    "title_en": "Cozy Winter Down Duvet Blanket Snuggle (CC0)",
    "category": "fabric",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "OwlStorm / Freesound #320137 (Blanket Movement 1, CC0 1.0 Universal)",
    "tags_zh": [
      "被窝",
      "羽绒被",
      "棉被",
      "冬夜",
      "摩擦",
      "立体声"
    ],
    "tags_en": [
      "fabric",
      "blanket",
      "duvet",
      "cozy",
      "winter",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 9.95,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_fabric_pillow_duvet_stereo",
    "title_zh": "枕畔蓬松棉被翻身摩擦（双耳实录 CC0）",
    "title_en": "Stereo Fluffy Duvet & Pillow Rustling (CC0)",
    "category": "fabric",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "Greaseball / Freesound #666584 (rustling duvet stereo.wav, CC0 1.0 Universal)",
    "tags_zh": [
      "被窝",
      "枕畔",
      "棉被",
      "蓬松",
      "翻身",
      "双耳"
    ],
    "tags_en": [
      "fabric",
      "duvet",
      "stereo",
      "rustle",
      "pillow",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 7.36,
    "sample_rate": 48000
  },
  {
    "asset_id": "cc0_foley_long_hair_brushing",
    "title_zh": "轻梳长发丝滑摩挲（双耳实录 CC0）",
    "title_en": "Gentle Stereo Long Silky Hair Brushing (CC0)",
    "category": "foley",
    "source": "cc0_starter",
    "kind": "audio",
    "spatial_mode": "passthrough_binaural",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "CC0-1.0",
    "attribution": "simone_ds / Freesound #366067 (brushing hair.wav, CC0 1.0 Universal)",
    "tags_zh": [
      "拟音",
      "梳发",
      "长发",
      "丝滑",
      "双耳",
      "轻柔"
    ],
    "tags_en": [
      "foley",
      "hair_brushing",
      "long_hair",
      "silk",
      "binaural",
      "cc0"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 20.2,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ear_cleaning_goose_feather",
    "title_zh": "鹅毛耳勺贴耳轻拂采耳（绒感酥麻）",
    "title_en": "Soft Goose Feather Earpick Gentle Sweep",
    "category": "ear_cleaning",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "采耳",
      "鹅毛",
      "掏耳",
      "贴耳",
      "轻拂",
      "酥麻"
    ],
    "tags_en": [
      "ear_cleaning",
      "goose_feather",
      "earpick",
      "soft",
      "asmr"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ear_brushing_fingertip_lobe",
    "title_zh": "温润指腹画圈轻揉耳垂（细腻贴耳）",
    "title_en": "Velvety Fingertip Circular Ear Lobe Massage",
    "category": "ear_brushing",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "揉耳",
      "擦音",
      "指腹",
      "耳垂",
      "轻抚",
      "贴耳"
    ],
    "tags_en": [
      "ear_brushing",
      "ear_massage",
      "fingertip",
      "velvety",
      "intimate"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ear_licking_velvet_moisture",
    "title_zh": "贴耳细腻湿润轻舔触发（无声纯触感）",
    "title_en": "Intimate Close-Ear Velvety Wet Licking Texture",
    "category": "ear_licking",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "耳舔",
      "舔耳",
      "湿润",
      "贴耳",
      "酥麻",
      "亲密",
      "纯触感"
    ],
    "tags_en": [
      "ear_licking",
      "wet",
      "intimate",
      "close_ear",
      "tingles"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 10.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ear_licking_silky_glide",
    "title_zh": "慢速丝滑耳廓湿润游走（温热贴耳）",
    "title_en": "Slow Silky Wet Ear-Rim Gliding Texture",
    "category": "ear_licking",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "耳舔",
      "舔耳",
      "丝滑",
      "慢速",
      "湿润",
      "耳廓"
    ],
    "tags_en": [
      "ear_licking",
      "silky",
      "slow",
      "wet",
      "ear_rim"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 10.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_mouth_soft_lip_tingles",
    "title_zh": "耳畔轻柔湿润唇触微音（无声纯触发）",
    "title_en": "Soft Delicate Close-Ear Wet Lip Tingles",
    "category": "mouth_sounds",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "口腔音",
      "唇音",
      "轻吻触感",
      "湿润",
      "贴耳",
      "亲密"
    ],
    "tags_en": [
      "mouth_sounds",
      "lip_tingles",
      "soft",
      "wet",
      "intimate"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 10.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_mouth_gentle_lip_pops",
    "title_zh": "细腻轻弹唇齿水润酥麻（轻节奏触感）",
    "title_en": "Dainty Soft Lip Pops & Velvety Moisture Triggers",
    "category": "mouth_sounds",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "口腔音",
      "唇齿音",
      "水润",
      "轻柔",
      "酥麻"
    ],
    "tags_en": [
      "mouth_sounds",
      "lip_pops",
      "moisture",
      "gentle",
      "asmr"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 10.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_breath_velvet_air_puff",
    "title_zh": "温热贴耳绒感轻吹气浪（纯气流触感）",
    "title_en": "Warm Plush Air Puff on Ear Windscreen (Pure Tactile Air)",
    "category": "breath",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "吐息",
      "吹气",
      "气浪",
      "温热",
      "贴耳",
      "纯气流"
    ],
    "tags_en": [
      "breath",
      "air_puff",
      "ear_blowing",
      "warm",
      "tactile"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_breath_cozy_ear_breeze",
    "title_zh": "耳廓轻拂柔暖微风吐息感（纯触感）",
    "title_en": "Gentle Rhythmic Warm Ear-Cushion Air Breeze (Pure Tactile)",
    "category": "breath",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "吐息",
      "微风",
      "轻吹",
      "柔暖",
      "贴耳",
      "纯触感"
    ],
    "tags_en": [
      "breath",
      "ear_breeze",
      "soft_air",
      "warm",
      "tactile"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_fabric_silk_knit_pajama",
    "title_zh": "真丝睡衣与暖绒毛衣轻蹭（亲密衣料）",
    "title_en": "Soft Silk Pajamas & Cozy Knit Blanket Snuggle",
    "category": "fabric",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "衣料",
      "被窝",
      "真丝",
      "睡衣",
      "毛衣",
      "轻蹭"
    ],
    "tags_en": [
      "fabric",
      "silk",
      "pajama",
      "knit",
      "cozy",
      "snuggle"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ambience_winter_snowfall_hush",
    "title_zh": "冬夜窗外落雪静谧底床（暖屋隔窗）",
    "title_en": "Serene Winter Night Snowfall Hush (Warm Indoors)",
    "category": "ambience",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "环境",
      "底床",
      "冬夜",
      "落雪",
      "下雪",
      "静谧"
    ],
    "tags_en": [
      "ambience",
      "winter",
      "snowfall",
      "snow",
      "quiet",
      "cozy"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 15.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_ambience_warm_winter_room",
    "title_zh": "昏黄暖屋冬夜静谧房间底噪（安心哄睡）",
    "title_en": "Cozy Dim-Lit Wooden Winter Bedroom Night Ambience",
    "category": "ambience",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "stereo_bed",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "环境",
      "底床",
      "暖屋",
      "冬夜",
      "房间底噪",
      "哄睡"
    ],
    "tags_en": [
      "ambience",
      "warm_room",
      "winter_night",
      "cozy",
      "sleep"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 15.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_foley_warm_teacup_pour",
    "title_zh": "冬夜暖手热茶轻斟与瓷杯轻落（温润拟音）",
    "title_en": "Warm Hot Tea Pouring & Soft Porcelain Teacup Placement",
    "category": "foley",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "拟音",
      "热茶",
      "瓷杯",
      "冬夜",
      "温润",
      "茶水",
      "倒水"
    ],
    "tags_en": [
      "foley",
      "teacup",
      "porcelain",
      "tea_pour",
      "warm",
      "cozy"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 10.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "tactile_foley_fingertip_wood_silk",
    "title_zh": "纤细指尖轻划温润木面与丝缕（细腻拟音）",
    "title_en": "Delicate Fingertips Tracing Smooth Warm Wood & Silk",
    "category": "foley",
    "source": "tactile_starter",
    "kind": "audio",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": true,
    "deletable": false,
    "license": "AI-Generated-Tactile-Pack",
    "attribution": "Curated AI-Generated ASMR Tactile Audio (royalty-free commercial output)",
    "tags_zh": [
      "拟音",
      "指尖",
      "轻划",
      "温润",
      "木面",
      "丝缕",
      "细腻"
    ],
    "tags_en": [
      "foley",
      "fingertips",
      "wood",
      "silk",
      "tactile",
      "asmr"
    ],
    "expected_ext": ".ogg",
    "duration_sec": 12.0,
    "sample_rate": 48000
  },
  {
    "asset_id": "sofa_sadie2_ku100_d1",
    "title_zh": "SADIE II 纽曼 KU100 全3D人头麦头模（48kHz / 256-tap）",
    "title_en": "SADIE II Neumann KU100 Full 3D HRIR (D1, 48kHz 24-bit 256-tap)",
    "category": "other",
    "source": "cc0_manifest",
    "kind": "hrtf",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "Apache-2.0",
    "attribution": "SADIE II Database (University of York AudioLab, Zenodo DOI 10.5281/zenodo.12092466, Apache License 2.0)",
    "approx_size_mb": 36.4,
    "sample_rate": 48000
  },
  {
    "asset_id": "sofa_mit_kemar_normal",
    "title_zh": "MIT KEMAR 标准耳廓头模（1.1 MB 极速下载）",
    "title_en": "MIT Media Lab KEMAR Normal Pinna (DB-061)",
    "category": "other",
    "source": "cc0_manifest",
    "kind": "hrtf",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "MIT-Permissive",
    "attribution": "MIT Media Lab KEMAR HRTF Measurements (Gardner & Martin 1994, free of charge with no restrictions on use)",
    "approx_size_mb": 1.12,
    "sample_rate": 44100
  },
  {
    "asset_id": "sofa_mit_kemar_large",
    "title_zh": "MIT KEMAR 宽耳廓头模（1.1 MB）",
    "title_en": "MIT Media Lab KEMAR Large Pinna (DB-065)",
    "category": "other",
    "source": "cc0_manifest",
    "kind": "hrtf",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "MIT-Permissive",
    "attribution": "MIT Media Lab KEMAR HRTF Measurements (Gardner & Martin 1994, free of charge with no restrictions on use)",
    "approx_size_mb": 1.11,
    "sample_rate": 44100
  },
  {
    "asset_id": "sofa_cipic_subject_003",
    "title_zh": "CIPIC 真人耳廓模型 Subject 003（公有领域）",
    "title_en": "UC Davis CIPIC Human HRTF Subject 003 (Public Domain)",
    "category": "other",
    "source": "cc0_manifest",
    "kind": "hrtf",
    "spatial_mode": "hrtf_mono",
    "default_mirror_ears": false,
    "ready": false,
    "deletable": false,
    "license": "Public-Domain",
    "attribution": "UC Davis CIPIC HRTF Database (Algazi et al. 2001, Public Domain)",
    "approx_size_mb": 1.75,
    "sample_rate": 44100
  }
],
  entries: [
  {
    "id": "general.enabled",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-enabled",
    "title_zh": "启用陪伴ASMR工坊",
    "description_zh": "关闭后暂停接收新的 ASMR 制作请求，已生成的历史作品仍可在画廊查看。",
    "english_key": "enabled",
    "pinyin_full": "qi yong pei ban asmr gong fang zong kai guan",
    "pinyin_initials": "qypb gf zkg kg",
    "synonyms": [
      "开关",
      "启用",
      "总开关",
      "enable",
      "switch",
      "toggle"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "general.default_preset",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-default_preset",
    "title_zh": "默认场景预设",
    "description_zh": "新建制作任务时默认载入的声学与氛围配方，也可在工坊中随时一键切换或自定义。",
    "english_key": "default_preset",
    "pinyin_full": "mo ren chang jing yu she pei fang",
    "pinyin_initials": "mrcj ys pf",
    "synonyms": [
      "预设",
      "模板",
      "场景",
      "preset",
      "recipe",
      "哄睡",
      "壁炉",
      "心跳",
      "早安"
    ],
    "value_type": "string",
    "default": "sleep_whisper",
    "slider": null,
    "options": [
      "sleep_whisper",
      "rainy_fireplace",
      "heartbeat_hug",
      "morning_soft",
      "custom"
    ],
    "labels": [
      "耳畔哄睡 (sleep_whisper)",
      "雨夜壁炉 (rainy_fireplace)",
      "贴胸心跳 (heartbeat_hug)",
      "轻语早安 (morning_soft)",
      "全自定义参数 (custom)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "general.default_duration_min",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-default_duration_min",
    "title_zh": "默认目标时长（分钟）",
    "description_zh": "自动编排分镜时的参考作品时长（分钟，不设硬上限）；短片 3–5 分钟试听极快，长片 15–120 分钟适合深度哄睡。",
    "english_key": "default_duration_min",
    "pinyin_full": "mo ren mu biao shi chang fen zhong",
    "pinyin_initials": "mrmb sc fz",
    "synonyms": [
      "时长",
      "分钟",
      "时间",
      "长度",
      "duration",
      "minutes",
      "长篇"
    ],
    "value_type": "int",
    "default": 12,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "分钟",
    "special": "",
    "secret": false
  },
  {
    "id": "general.default_segment_count",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-default_segment_count",
    "title_zh": "默认分镜句数",
    "description_zh": "建议参考：5 分钟约 26–34 句，15 分钟约 75–90 句，30 分钟约 150–180 句，不设硬上限（须 >= 1）。",
    "english_key": "default_segment_count",
    "pinyin_full": "mo ren fen jing ju shu duan luo",
    "pinyin_initials": "mrfj js dl",
    "synonyms": [
      "分镜",
      "句数",
      "段落",
      "台词数",
      "segments",
      "lines",
      "storyboard"
    ],
    "value_type": "int",
    "default": 24,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "句",
    "special": "",
    "secret": false
  },
  {
    "id": "general.default_language_pair",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-default_language_pair",
    "title_zh": "默认语言搭配",
    "description_zh": "控制自动编写剧本时的台词语言组合，例如日语配音配中文字幕或纯中文耳语。",
    "english_key": "default_language_pair",
    "pinyin_full": "mo ren yu yan da pei shuang yu",
    "pinyin_initials": "mryy dp sy",
    "synonyms": [
      "语言",
      "双语",
      "日语",
      "中文",
      "英语",
      "language",
      "bilingual",
      "ja-zh"
    ],
    "value_type": "string",
    "default": "ja-zh",
    "slider": null,
    "options": [
      "ja-zh",
      "zh-ja",
      "zh-only",
      "ja-only",
      "en-zh"
    ],
    "labels": [
      "日语语音 + 中文译文 (ja-zh)",
      "中文语音 + 日语译文 (zh-ja)",
      "纯中文耳语 (zh-only)",
      "纯日语耳语 (ja-only)",
      "英语语音 + 中文译文 (en-zh)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "general.auto_title_prefix",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-auto_title_prefix",
    "title_zh": "自动作品标题前缀",
    "description_zh": "自动生成作品标题时附加的优雅前缀；留空则直接使用纯剧本标题。",
    "english_key": "auto_title_prefix",
    "pinyin_full": "zi dong zuo pin biao ti qian zhui",
    "pinyin_initials": "zdzp bt qz",
    "synonyms": [
      "标题",
      "前缀",
      "命名",
      "title",
      "prefix"
    ],
    "value_type": "string",
    "default": "「星光耳语」",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "general.script_llm_provider_id",
    "kind": "setting",
    "section_id": "general",
    "section_title_zh": "基础与预设",
    "anchor": "setting-general-script_llm_provider_id",
    "title_zh": "分镜编剧对话模型（留空跟随默认）",
    "description_zh": "用于根据主题和角色性格生成双语分镜脚本的 LLM 提供商；留空时自动使用当前会话模型。",
    "english_key": "script_llm_provider_id",
    "pinyin_full": "fen jing bian ju dui hua mo xing llm",
    "pinyin_initials": "fjbj dh mx",
    "synonyms": [
      "编剧",
      "模型",
      "剧本生成",
      "llm",
      "provider",
      "script"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "select_provider",
    "secret": false
  },
  {
    "id": "tts.primary_tts_provider_id",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-primary_tts_provider_id",
    "title_zh": "首选 TTS 配音通道（留空自动跟随会话）",
    "description_zh": "从 AstrBot 已启用的 TTS 提供商中选择主声线（如 Fish Audio drama-3 / CosyVoice 等）；留空时优先复用当前会话 TTS。",
    "english_key": "primary_tts_provider_id",
    "pinyin_full": "shou xuan pei yin tong dao yu yin he cheng",
    "pinyin_initials": "sx py td yyhc tts",
    "synonyms": [
      "配音",
      "语音合成",
      "主通道",
      "声线",
      "tts",
      "fish",
      "cosyvoice",
      "primary"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "select_provider_tts",
    "secret": false
  },
  {
    "id": "tts.fallback_tts_provider_ids",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-fallback_tts_provider_ids",
    "title_zh": "备用 TTS 容灾通道列表",
    "description_zh": "当首选 TTS 超时、限流或返回异常载荷时，按顺序自动切换至备用 TTS 提供商 ID 列表。",
    "english_key": "fallback_tts_provider_ids",
    "pinyin_full": "bei yong rong zai tong dao lie biao gu zhang qie huan",
    "pinyin_initials": "by rz td gzqh",
    "synonyms": [
      "容灾",
      "备用",
      "故障切换",
      "fallback",
      "failover",
      "backup"
    ],
    "value_type": "list",
    "default": [],
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_voice_override",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_voice_override",
    "title_zh": "音色 / 声线 ID 覆盖（可选）",
    "description_zh": "留空则继承所选 TTS 提供商默认声线；填写后将在合成请求中指定该声线或参考音频 ID。",
    "english_key": "tts_voice_override",
    "pinyin_full": "yin se sheng xian fu gai",
    "pinyin_initials": "ys sx fg",
    "synonyms": [
      "音色",
      "声线",
      "voice",
      "reference_id",
      "speaker"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_speed",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_speed",
    "title_zh": "基础语速倍率",
    "description_zh": "控制耳语朗读节奏，范围 0.50–1.50；睡前哄睡推荐 0.85–0.95 营造舒缓呼吸感。",
    "english_key": "tts_speed",
    "pinyin_full": "ji chu yu su bei lv jie zou",
    "pinyin_initials": "jc ys bl jz",
    "synonyms": [
      "语速",
      "快慢",
      "节奏",
      "speed",
      "tempo",
      "rate"
    ],
    "value_type": "float",
    "default": 0.92,
    "slider": {
      "min": 0.5,
      "max": 1.5,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "×",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_idle_timeout_sec",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_idle_timeout_sec",
    "title_zh": "单段 TTS 流式空闲超时（秒）",
    "description_zh": "范围 5–120 秒；防止中转接口流式传输中途卡死，超时后自动触发重试或切换备用通道。",
    "english_key": "tts_idle_timeout_sec",
    "pinyin_full": "dan duan liu shi kong xian chao shi",
    "pinyin_initials": "dd ls kx cs",
    "synonyms": [
      "超时",
      "卡死",
      "空闲超时",
      "timeout",
      "idle",
      "stream"
    ],
    "value_type": "int",
    "default": 25,
    "slider": {
      "min": 5,
      "max": 120,
      "step": 5
    },
    "options": [],
    "labels": [],
    "unit": "秒",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_retry_attempts",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_retry_attempts",
    "title_zh": "单段最大重试次数",
    "description_zh": "范围 1–10 次；每段台词均支持断点缓存，重试仅针对失败的单个片段，不浪费已成功配音。",
    "english_key": "tts_retry_attempts",
    "pinyin_full": "dan duan zui da chong shi ci shu",
    "pinyin_initials": "dd zd cs",
    "synonyms": [
      "重试",
      "重试次数",
      "retry",
      "attempts"
    ],
    "value_type": "int",
    "default": 4,
    "slider": {
      "min": 1,
      "max": 10,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "次",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_retry_backoff_sec",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_retry_backoff_sec",
    "title_zh": "重试初始退避间隔（秒）",
    "description_zh": "范围 0.5–15.0 秒；触发限流或瞬时网络波动时按指数退避等待，避免触发接口风控。",
    "english_key": "tts_retry_backoff_sec",
    "pinyin_full": "chong shi chu shi tui bi jian ge",
    "pinyin_initials": "cs tb jg",
    "synonyms": [
      "退避",
      "间隔",
      "限流",
      "backoff",
      "delay"
    ],
    "value_type": "float",
    "default": 2.0,
    "slider": {
      "min": 0.5,
      "max": 15.0,
      "step": 0.5
    },
    "options": [],
    "labels": [],
    "unit": "秒",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.voice_gain_db",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-voice_gain_db",
    "title_zh": "全局人声前置增益（dB）",
    "description_zh": "范围 -12.0 至 +6.0 dB；在进入双耳空间与响度母带前微调干声电平，默认 0 dB。",
    "english_key": "voice_gain_db",
    "pinyin_full": "quan ju ren sheng qian zhi zeng yi yin liang",
    "pinyin_initials": "qj rs zy yl",
    "synonyms": [
      "人声",
      "增益",
      "音量",
      "电平",
      "gain",
      "voice",
      "db"
    ],
    "value_type": "float",
    "default": 0.0,
    "slider": {
      "min": -12.0,
      "max": 6.0,
      "step": 0.5
    },
    "options": [],
    "labels": [],
    "unit": "dB",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.enable_inline_vocal_tags",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-enable_inline_vocal_tags",
    "title_zh": "启用神经 TTS 耳语 / 气声内联标签注入",
    "description_zh": "开启后自动为支持内联控制标签的 TTS（如 FishAudio S2 / Drama-3 / Almoon / Syuan）注入 [ひそひそ声]/[耳语]/<whisper>/[sigh]/[exhale] 等气声耳语提示，并柔化感叹号防止跳回正常播音腔；字幕导出时自动剥离。",
    "english_key": "enable_inline_vocal_tags",
    "pinyin_full": "qi yong shen jing er yu qi sheng nei lian biao qian zhu ru",
    "pinyin_initials": "ey qs nlbq zr eryu",
    "synonyms": [
      "耳语",
      "气声",
      "内联标签",
      "吐息",
      "叹息",
      "whisper",
      "breath",
      "tags",
      "fishaudio",
      "drama3"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.tts_tag_dialect",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-tts_tag_dialect",
    "title_zh": "TTS 内联耳语标签方言",
    "description_zh": "auto 按 TTS 提供商 ID 与类型自动判断；fishaudio_drama3 强制注入 FishAudio/Drama-3 风格标签；none 仅剥离标签不注入。",
    "english_key": "tts_tag_dialect",
    "pinyin_full": "nei lian er yu biao qian fang yan",
    "pinyin_initials": "ey bq fy dialect",
    "synonyms": [
      "方言",
      "标签方言",
      "耳语标签",
      "fishaudio",
      "drama3",
      "dialect",
      "tags"
    ],
    "value_type": "string",
    "default": "auto",
    "slider": null,
    "options": [
      "auto",
      "fishaudio_drama3",
      "none"
    ],
    "labels": [
      "自动按 TTS 提供商识别 (auto)",
      "FishAudio / Drama-3 内联标签 (fishaudio_drama3)",
      "禁用内联标签并清理 (none)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "tts.whisper_provider_id",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-whisper_provider_id",
    "title_zh": "耳语专精 TTS 通道（留空沿用主通道）",
    "description_zh": "可选为 voice_style=whisper 贴耳耳语分镜单独指定专属气声/耳语音色 TTS 提供商 ID，失败时自动回退主通道与容灾列表。",
    "english_key": "whisper_provider_id",
    "pinyin_full": "er yu zhuan jing tong dao pei yin",
    "pinyin_initials": "ey zj td py eryu",
    "synonyms": [
      "耳语通道",
      "耳语",
      "悄悄话",
      "贴耳",
      "whisper",
      "provider",
      "eryu"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "select_provider_tts",
    "secret": false
  },
  {
    "id": "tts.soft_breath_provider_id",
    "kind": "setting",
    "section_id": "tts",
    "section_title_zh": "配音与容灾",
    "anchor": "setting-tts-soft_breath_provider_id",
    "title_zh": "轻柔气声 / 吐息专用 TTS 通道（留空沿用主通道）",
    "description_zh": "可选为 voice_style=soft_breath 气声吐息分镜单独指定专属柔和声线 TTS 提供商 ID，失败时自动回退主通道与容灾列表。",
    "english_key": "soft_breath_provider_id",
    "pinyin_full": "qing rou qi sheng tu xi zhuan yong tong dao",
    "pinyin_initials": "qr qs tx zy td",
    "synonyms": [
      "吐息",
      "气声",
      "轻喘",
      "呼吸",
      "soft_breath",
      "breath",
      "provider"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "select_provider_tts",
    "secret": false
  },
  {
    "id": "binaural.enable_binaural",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-enable_binaural",
    "title_zh": "启用 3D 近场双耳空间定位",
    "description_zh": "开启后使用 Neumann KU100 3D HRIR 与近场刚体球面 DVF 算法营造戴耳机时的环绕贴耳临场感；关闭则输出温和立体声居中人声。",
    "english_key": "enable_binaural",
    "pinyin_full": "qi yong jin chang shuang er kong jian ding wei li ti sheng",
    "pinyin_initials": "se lts kj dw hrir",
    "synonyms": [
      "双耳",
      "3D",
      "立体声",
      "空间",
      "贴耳",
      "binaural",
      "hrtf",
      "hrir",
      "3d",
      "ku100"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.hrtf_mode",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-hrtf_mode",
    "title_zh": "3D HRTF 人头麦渲染引擎模式",
    "description_zh": "auto_ku100 优先加载自定义 .sofa，否则自动启用内置 48 kHz 3D Neumann KU100 真实头模；也可手动锁定 builtin_ku100 / custom_sofa / analytical。",
    "english_key": "hrtf_mode",
    "pinyin_full": "ren tou mai xuan ran yin qing mo shi hrtf ku100",
    "pinyin_initials": "rtm hrtf ku100 ms",
    "synonyms": [
      "ku100",
      "neumann",
      "人头麦",
      "头模",
      "hrtf",
      "hrir",
      "sadie",
      "sofa",
      "analytical"
    ],
    "value_type": "string",
    "default": "auto_ku100",
    "slider": null,
    "options": [
      "auto_ku100",
      "builtin_ku100",
      "custom_sofa",
      "analytical"
    ],
    "labels": [
      "自动级联：自定义 .sofa → 内置 KU100 · 推荐 (auto_ku100)",
      "内置 Neumann KU100 3D 人头麦 (builtin_ku100)",
      "强制优先自定义 .sofa 头模 (custom_sofa)",
      "纯解析球面头模 (analytical)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.enable_nearfield_dvf",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-enable_nearfield_dvf",
    "title_zh": "启用近场刚体球面距离变化函数（DVF）",
    "description_zh": "开启后将远场 KU100 / SOFA 头模精确映射至 0.05–1.50 米近场贴耳距离，带来真实单耳声级差加深与头部阴影衍射。",
    "english_key": "enable_nearfield_dvf",
    "pinyin_full": "qi yong jin chang gang ti qiu mian ju li bian hua han shu dvf",
    "pinyin_initials": "jc dvf jl bh",
    "synonyms": [
      "dvf",
      "近场",
      "贴耳",
      "距离变化",
      "刚体球",
      "nearfield",
      "ku100"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.default_elevation_deg",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-default_elevation_deg",
    "title_zh": "默认声源仰角（度）",
    "description_zh": "范围 -45.0° 至 +45.0°；0° 与双耳齐平，正值略高于耳廓（站姿俯身轻语），负值略低于耳廓（枕畔仰听）。",
    "english_key": "default_elevation_deg",
    "pinyin_full": "mo ren sheng yuan yang jiao chui zhi gao du",
    "pinyin_initials": "mr sy yj gd",
    "synonyms": [
      "仰角",
      "俯仰",
      "高度",
      "上下",
      "elevation",
      "3d",
      "yangjiao"
    ],
    "value_type": "float",
    "default": 0.0,
    "slider": {
      "min": -45.0,
      "max": 45.0,
      "step": 5.0
    },
    "options": [],
    "labels": [],
    "unit": "°",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.sample_rate_hz",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-sample_rate_hz",
    "title_zh": "双耳引擎内部采样率（Hz）",
    "description_zh": "推荐 48000 Hz（影视与高保真双耳标准），也可按需切换 44100 Hz。",
    "english_key": "sample_rate_hz",
    "pinyin_full": "shuang er yin qing cai yang lv",
    "pinyin_initials": "se cyl hz",
    "synonyms": [
      "采样率",
      "48000",
      "48k",
      "44100",
      "sample_rate",
      "hz"
    ],
    "value_type": "int",
    "default": 48000,
    "slider": null,
    "options": [
      48000,
      44100
    ],
    "labels": [
      "48000 Hz（高保真推荐）",
      "44100 Hz（CD 标准）"
    ],
    "unit": "Hz",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.default_distance_m",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-default_distance_m",
    "title_zh": "默认发声距离（米）",
    "description_zh": "范围 0.15–1.50 米；0.15–0.25 米为极亲密贴耳气声，0.35–0.60 米为床边轻语，1.0 米以上为温和房间距离。",
    "english_key": "default_distance_m",
    "pinyin_full": "mo ren fa sheng ju li tie er jin chang",
    "pinyin_initials": "mr fs jl te jc",
    "synonyms": [
      "距离",
      "贴耳",
      "近场",
      "远近",
      "distance",
      "dvf",
      "proximity"
    ],
    "value_type": "float",
    "default": 0.28,
    "slider": {
      "min": 0.15,
      "max": 1.5,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "米",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.pan_width_scale",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-pan_width_scale",
    "title_zh": "声像左右宽度倍率",
    "description_zh": "范围 0.00–1.00；1.0 为完整 -90° 至 +90° 全环绕扫耳，调低可使声像更柔和居中。",
    "english_key": "pan_width_scale",
    "pinyin_full": "sheng xiang zuo you kuan du sao er",
    "pinyin_initials": "sx zy kd se",
    "synonyms": [
      "声像",
      "左右",
      "扫耳",
      "宽度",
      "声场",
      "pan",
      "width",
      "stereo"
    ],
    "value_type": "float",
    "default": 1.0,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "×",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.proximity_warmth_db",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-proximity_warmth_db",
    "title_zh": "近场贴耳低频温暖度（dB）",
    "description_zh": "范围 0.0–6.0 dB；模拟近距离耳语的电容麦克风近讲效应，距离越近低频越温润松弛。",
    "english_key": "proximity_warmth_db",
    "pinyin_full": "jin chang tie er di pin wen nuan du",
    "pinyin_initials": "jc te dp wnd",
    "synonyms": [
      "温暖",
      "低频",
      "近讲效应",
      "贴耳",
      "warmth",
      "proximity",
      "bass"
    ],
    "value_type": "float",
    "default": 3.0,
    "slider": {
      "min": 0.0,
      "max": 6.0,
      "step": 0.25
    },
    "options": [],
    "labels": [],
    "unit": "dB",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.deesser_strength",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-deesser_strength",
    "title_zh": "6.8 kHz 动态齿音抑制强度",
    "description_zh": "范围 0.00–1.00；精准柔化日语「さ行」及中文气声中的尖锐高频齿音，深夜戴耳机久听不累。",
    "english_key": "deesser_strength",
    "pinyin_full": "dong tai chi yin yi zhi rou hua ci er",
    "pinyin_initials": "dt cy yz rh",
    "synonyms": [
      "齿音",
      "刺耳",
      "s音",
      "高频",
      "柔化",
      "deesser",
      "sibilance",
      "6.8k"
    ],
    "value_type": "float",
    "default": 0.55,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.breath_softening",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-breath_softening",
    "title_zh": "气声与呼吸包络柔化强度",
    "description_zh": "范围 0.00–1.00；平滑抑制喷麦低频与突兀气声瞬态，保留细腻呼吸质感。",
    "english_key": "breath_softening",
    "pinyin_full": "qi sheng hu xi bao luo rou hua pen mai",
    "pinyin_initials": "qs hx bl rh pm",
    "synonyms": [
      "气声",
      "呼吸",
      "喷麦",
      "柔化",
      "breath",
      "softening",
      "plosive"
    ],
    "value_type": "float",
    "default": 0.5,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.crossfade_ms",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-crossfade_ms",
    "title_zh": "段落衔接等功率淡化时长（毫秒）",
    "description_zh": "范围 30–500 毫秒；消除多段语音拼接时的起止点击声，使句间停顿顺滑如同一气呵成。",
    "english_key": "crossfade_ms",
    "pinyin_full": "duan luo xian jie deng gong lv dan hua jiao cha",
    "pinyin_initials": "dl xj dh jc",
    "synonyms": [
      "衔接",
      "淡入淡出",
      "交叉淡化",
      "咔哒声",
      "crossfade",
      "fade"
    ],
    "value_type": "int",
    "default": 180,
    "slider": {
      "min": 30,
      "max": 500,
      "step": 10
    },
    "options": [],
    "labels": [],
    "unit": "毫秒",
    "special": "",
    "secret": false
  },
  {
    "id": "binaural.custom_sofa_path",
    "kind": "setting",
    "section_id": "binaural",
    "section_title_zh": "3D双耳空间",
    "anchor": "setting-binaural-custom_sofa_path",
    "title_zh": "自定义个人化 HRTF (.sofa) 文件路径（可选）",
    "description_zh": "可选填写本地 AES69 .sofa 头模文件绝对路径（支持 sofar / pysofaconventions / h5py / netCDF4）；留空或读取失败时自动无感使用内置 3D 纽曼 KU100 头模。",
    "english_key": "custom_sofa_path",
    "pinyin_full": "zi ding yi ge ren hua tou mo wen jian lu jing sofa hrtf",
    "pinyin_initials": "zdy tm sofa hrtf",
    "synonyms": [
      "sofa",
      "hrtf",
      "hrir",
      "头模",
      "sadie",
      "kemar",
      "cipic"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.ambient_mix_percent",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-ambient_mix_percent",
    "title_zh": "环境声景总混音比例（%）",
    "description_zh": "范围 0–100%；0% 为纯净无人声背景底噪，推荐 15–30% 让自然环境轻柔衬托贴耳人声（默认 20%）。",
    "english_key": "ambient_mix_percent",
    "pinyin_full": "huan jing sheng jing zong hun yin bi li bei jing yin",
    "pinyin_initials": "hj sj hy bl bjy",
    "synonyms": [
      "环境音",
      "声景",
      "混音",
      "背景音",
      "白噪音",
      "ambient",
      "mix",
      "soundscape"
    ],
    "value_type": "int",
    "default": 20,
    "slider": {
      "min": 0,
      "max": 100,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "%",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.rain_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-rain_level",
    "title_zh": "粉噪细雨音量",
    "description_zh": "范围 0.00–1.00；使用 Voss-McCartney 粉噪合成窗外绵密细雨声。",
    "english_key": "rain_level",
    "pinyin_full": "fen zao xi yu yu sheng yin liang",
    "pinyin_initials": "fz xy ys yl",
    "synonyms": [
      "雨声",
      "细雨",
      "下雨",
      "粉噪",
      "rain",
      "pink"
    ],
    "value_type": "float",
    "default": 0.35,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.raindrops_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-raindrops_level",
    "title_zh": "微气泡雨滴颗粒感",
    "description_zh": "范围 0.00–1.00；泊松随机分布的立体声微气泡水滴声，增添窗边雨夜层次感。",
    "english_key": "raindrops_level",
    "pinyin_full": "wei qi pao yu di shui di ke li gan",
    "pinyin_initials": "wqp yd sd",
    "synonyms": [
      "雨滴",
      "水滴",
      "气泡",
      "滴答",
      "raindrops",
      "drops",
      "poisson"
    ],
    "value_type": "float",
    "default": 0.25,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.fireplace_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-fireplace_level",
    "title_zh": "暖炉壁炉柴火声",
    "description_zh": "范围 0.00–1.00；温润低频棕噪火焰伴随轻柔细碎木柴噼啪声。",
    "english_key": "fireplace_level",
    "pinyin_full": "nuan lu bi lu chai huo pi pa sheng",
    "pinyin_initials": "nl bl ch pp",
    "synonyms": [
      "壁炉",
      "柴火",
      "篝火",
      "炉火",
      "噼啪",
      "fireplace",
      "fire",
      "crackle"
    ],
    "value_type": "float",
    "default": 0.0,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.wind_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-wind_level",
    "title_zh": "深夜微风氛围声",
    "description_zh": "范围 0.00–1.00；极慢呼吸调制的低频晚风声，营造静谧冬夜或山林窗畔氛围。",
    "english_key": "wind_level",
    "pinyin_full": "shen ye wei feng wan feng fen wei",
    "pinyin_initials": "sy wf f",
    "synonyms": [
      "微风",
      "晚风",
      "风声",
      "冬夜",
      "wind",
      "breeze"
    ],
    "value_type": "float",
    "default": 0.15,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.fabric_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-fabric_level",
    "title_zh": "轻柔被褥织物摩擦声",
    "description_zh": "范围 0.00–1.00；模拟轻覆被角与细微衣料摩挲声，强化近身陪伴实感。",
    "english_key": "fabric_level",
    "pinyin_full": "qing rou bei ru zhi wu mo ca yi liao",
    "pinyin_initials": "qr br zw mc yl",
    "synonyms": [
      "被褥",
      "织物",
      "衣料",
      "布料",
      "被子",
      "摩擦",
      "fabric",
      "cloth",
      "rustle"
    ],
    "value_type": "float",
    "default": 0.12,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.heartbeat_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-heartbeat_level",
    "title_zh": "贴胸温柔心跳音量",
    "description_zh": "范围 0.00–1.00；柔和低通双峰扑通心跳声，适合「贴胸心跳」安抚与助眠。",
    "english_key": "heartbeat_level",
    "pinyin_full": "tie xiong wen rou xin tiao yin liang",
    "pinyin_initials": "tx wr xt yl",
    "synonyms": [
      "心跳",
      "贴胸",
      "扑通",
      "鼓动",
      "heartbeat",
      "heart",
      "lubdub"
    ],
    "value_type": "float",
    "default": 0.0,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.heartbeat_bpm",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-heartbeat_bpm",
    "title_zh": "心跳节拍速率（BPM）",
    "description_zh": "范围 40–90 次/分钟；深度哄睡贴胸节拍推荐 48–56 BPM，默认 52 BPM，模拟安静入睡时的缓慢沉稳心跳。",
    "english_key": "heartbeat_bpm",
    "pinyin_full": "xin tiao jie pai su lv bpm",
    "pinyin_initials": "xt jp sl bpm",
    "synonyms": [
      "心跳",
      "心率",
      "节拍",
      "bpm",
      "heartbeat",
      "tempo",
      "52"
    ],
    "value_type": "int",
    "default": 52,
    "slider": {
      "min": 40,
      "max": 90,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "BPM",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.room_tone_level",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-room_tone_level",
    "title_zh": "静夜房间空气底噪",
    "description_zh": "范围 0.00–1.00；极微弱的有机空气感，避免句间停顿出现刺耳的电子死寂切口。",
    "english_key": "room_tone_level",
    "pinyin_full": "jing ye fang jian kong qi di zao",
    "pinyin_initials": "jy fj kq dz",
    "synonyms": [
      "底噪",
      "空气感",
      "房间音",
      "room_tone",
      "noise_floor"
    ],
    "value_type": "float",
    "default": 0.18,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.ducking_depth_db",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-ducking_depth_db",
    "title_zh": "人声侧链闪避深度（dB）",
    "description_zh": "范围 0.0–12.0 dB；真实 ASMR 默认 0.0 dB 保持环境音恒定自然不抽吸（配合静态 M/S 频谱让位），仅在播客闪避模式或主动调高时压低背景。",
    "english_key": "ducking_depth_db",
    "pinyin_full": "ren sheng ce lian shan bi shen du heng ding huan jing",
    "pinyin_initials": "rs cl sb sd",
    "synonyms": [
      "侧链",
      "闪避",
      "压低背景",
      "抽吸",
      "恒定环境",
      "ducking",
      "sidechain",
      "vad",
      "shanbi"
    ],
    "value_type": "float",
    "default": 0.0,
    "slider": {
      "min": 0.0,
      "max": 12.0,
      "step": 0.5
    },
    "options": [],
    "labels": [],
    "unit": "dB",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.ducking_release_ms",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-ducking_release_ms",
    "title_zh": "侧链闪避恢复时间（毫秒）",
    "description_zh": "范围 150–1500 毫秒；仅在启用播客侧链闪避时生效，值越大环境声回升越平缓丝滑。",
    "english_key": "ducking_release_ms",
    "pinyin_full": "ce lian shan bi hui fu shi jian shi fang",
    "pinyin_initials": "cl sb hf sf",
    "synonyms": [
      "恢复",
      "释放",
      "侧链",
      "闪避",
      "release",
      "ducking"
    ],
    "value_type": "int",
    "default": 650,
    "slider": {
      "min": 150,
      "max": 1500,
      "step": 50
    },
    "options": [],
    "labels": [],
    "unit": "毫秒",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.mix_mode",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-mix_mode",
    "title_zh": "人声与环境混音模式",
    "description_zh": "constant_carve 为真实 ASMR 默认模式（环境音恒定平稳，仅对中置 2.5 kHz 静默让位，零泵浦抽吸）；constant_flat 为纯恒定；podcast_ducking 为传统播客动态侧链压低。",
    "english_key": "mix_mode",
    "pinyin_full": "ren sheng huan jing hun yin mo shi heng ding pin pu rang wei",
    "pinyin_initials": "hy ms hd pp rw",
    "synonyms": [
      "混音模式",
      "恒定",
      "频谱让位",
      "播客闪避",
      "闪避",
      "mix_mode",
      "constant_carve",
      "constant_flat",
      "podcast_ducking",
      "ms"
    ],
    "value_type": "string",
    "default": "constant_carve",
    "slider": null,
    "options": [
      "constant_carve",
      "constant_flat",
      "podcast_ducking"
    ],
    "labels": [
      "恒定环境音 + 静态 M/S 频谱让位 · ASMR 推荐 (constant_carve)",
      "纯恒定环境底床 (constant_flat)",
      "播客动态侧链闪避 (podcast_ducking)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.ms_carve_depth_db",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-ms_carve_depth_db",
    "title_zh": "静态 M/S 中置频谱让位深度（dB）",
    "description_zh": "范围 -6.0 至 0.0 dB；仅对环境底床的中置声道（Mid）施加恒定轻柔凹陷，立体声侧翼（Side）完整保留，零呼吸抽吸感，推荐 -2.5 dB。",
    "english_key": "ms_carve_depth_db",
    "pinyin_full": "jing tai zhong zhi pin pu rang wei shen du ms",
    "pinyin_initials": "jt zz pp rw sd ms",
    "synonyms": [
      "频谱",
      "让位",
      "中置",
      "侧链替代",
      "ms",
      "mid",
      "carve",
      "eq"
    ],
    "value_type": "float",
    "default": -2.5,
    "slider": {
      "min": -6.0,
      "max": 0.0,
      "step": 0.5
    },
    "options": [],
    "labels": [],
    "unit": "dB",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.ms_carve_freq_hz",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-ms_carve_freq_hz",
    "title_zh": "静态 M/S 频谱让位中心频率（Hz）",
    "description_zh": "范围 1200–4500 Hz；聚焦人声清晰度核心频段，默认 2500 Hz，让人声在雨声与壁炉中自然通透浮现。",
    "english_key": "ms_carve_freq_hz",
    "pinyin_full": "jing tai pin pu rang wei zhong xin pin lv ms",
    "pinyin_initials": "pp rw zx pl ms",
    "synonyms": [
      "频率",
      "频谱",
      "2500hz",
      "中置",
      "ms",
      "carve",
      "freq"
    ],
    "value_type": "float",
    "default": 2500.0,
    "slider": {
      "min": 1200.0,
      "max": 4500.0,
      "step": 100.0
    },
    "options": [],
    "labels": [],
    "unit": "Hz",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.room_preset",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-room_preset",
    "title_zh": "共享物理房间早期反射预设",
    "description_zh": "通过 1–2 阶鞋盒镜像声源（ISM）为干声人声与拟音叠加微弱一致的早期墙面反射，消除贴耳人声与环境声的割裂感。",
    "english_key": "room_preset",
    "pinyin_full": "gong xiang wu li fang jian zao qi fan she yu she hun xiang",
    "pinyin_initials": "fj zqfs ys hx",
    "synonyms": [
      "房间",
      "早期反射",
      "混响",
      "卧室",
      "木屋",
      "录音棚",
      "room",
      "reverb",
      "ism",
      "fangjian"
    ],
    "value_type": "string",
    "default": "warm_bedroom",
    "slider": null,
    "options": [
      "warm_bedroom",
      "wooden_cabin",
      "quiet_studio",
      "off"
    ],
    "labels": [
      "暖意卧室 · 推荐 (warm_bedroom)",
      "原木小屋 (wooden_cabin)",
      "静谧录音棚 (quiet_studio)",
      "关闭房间早期反射 (off)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.room_wet_voice",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-room_wet_voice",
    "title_zh": "人声早期反射湿声比例",
    "description_zh": "范围 0.00–0.25；极低比例（默认 0.035）在保留贴耳亲密干声的同时让耳语自然融入房间空间。",
    "english_key": "room_wet_voice",
    "pinyin_full": "ren sheng zao qi fan she shi sheng bi li fang jian",
    "pinyin_initials": "rs zqfs ss bl fj",
    "synonyms": [
      "人声混响",
      "房间",
      "湿声",
      "早期反射",
      "room_wet_voice",
      "wet"
    ],
    "value_type": "float",
    "default": 0.035,
    "slider": {
      "min": 0.0,
      "max": 0.25,
      "step": 0.005
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.room_wet_foley",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-room_wet_foley",
    "title_zh": "拟音与触发音早期反射湿声比例",
    "description_zh": "范围 0.00–0.40；默认 0.16 让翻书、布料摩擦等空间拟音更具真实立体室感。",
    "english_key": "room_wet_foley",
    "pinyin_full": "ni yin chu fa yin zao qi fan she shi sheng bi li",
    "pinyin_initials": "ny cfy zqfs ss bl",
    "synonyms": [
      "拟音",
      "触发音",
      "采耳",
      "房间",
      "湿声",
      "foley",
      "room_wet_foley"
    ],
    "value_type": "float",
    "default": 0.16,
    "slider": {
      "min": 0.0,
      "max": 0.4,
      "step": 0.02
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "soundscape.prefer_real_assets",
    "kind": "setting",
    "section_id": "soundscape",
    "section_title_zh": "沉浸声景混音",
    "anchor": "setting-soundscape-prefer_real_assets",
    "title_zh": "优先使用真实 CC0 录音素材",
    "description_zh": "开启后细雨、壁炉、心跳、冬风与棉被等声景优先选用内置真实 CC0 无损录音并进行互质多周期无缝循环，无对应录音时再无缝回退纯数学程序化合成。",
    "english_key": "prefer_real_assets",
    "pinyin_full": "you xian shi yong zhen shi lu yin su cai cc0",
    "pinyin_initials": "yx zs ly sc cc0",
    "synonyms": [
      "真实录音",
      "真实素材",
      "cc0",
      "flac",
      "无损",
      "real_assets",
      "assets"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_mode",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_mode",
    "title_zh": "字幕显示模式",
    "description_zh": "按需切换双语上下排布、单语显示或关闭字幕；字幕时间轴严格对齐真实波形采样数。",
    "english_key": "subtitle_mode",
    "pinyin_full": "zi mu xian shi mo shi shuang yu",
    "pinyin_initials": "zm xs ms sy",
    "synonyms": [
      "字幕",
      "双语字幕",
      "上日下中",
      "ass",
      "subtitle",
      "bilingual"
    ],
    "value_type": "string",
    "default": "bilingual_jp_zh",
    "slider": null,
    "options": [
      "bilingual_jp_zh",
      "bilingual_zh_jp",
      "primary_only",
      "secondary_only",
      "off"
    ],
    "labels": [
      "双语：上主下译 / 日中 (bilingual_jp_zh)",
      "双语：上译下主 / 中日 (bilingual_zh_jp)",
      "仅显示主轨台词 (primary_only)",
      "仅显示译文台词 (secondary_only)",
      "隐藏字幕 (off)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.burn_subtitles",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-burn_subtitles",
    "title_zh": "将 .ass 柔光字幕硬烧录进视频画面",
    "description_zh": "开启后在 QQ 手机/电脑端直接播放即可呈现影院级双语柔光字幕；关闭则仅单独输出 .ass 字幕文件。",
    "english_key": "burn_subtitles",
    "pinyin_full": "zi mu ying shao lu ya zhi nei qian",
    "pinyin_initials": "zm ysl yz",
    "synonyms": [
      "烧录",
      "硬字幕",
      "压制",
      "字幕",
      "burn",
      "hardsub",
      "libass"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.export_markdown_script",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-export_markdown_script",
    "title_zh": "同步导出 .md 双语剧本",
    "description_zh": "开启后每次渲染均生成带时间戳与耳位标注的整洁 Markdown 双语台本，便于收藏与回顾。",
    "english_key": "export_markdown_script",
    "pinyin_full": "tong bu dao chu shuang yu ju ben tai ben markdown",
    "pinyin_initials": "dc sy jb tb md",
    "synonyms": [
      "剧本",
      "台本",
      "导出",
      "markdown",
      "md",
      "script"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_font_primary",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_font_primary",
    "title_zh": "主字幕字体名称",
    "description_zh": "填写本机已安装字体（如 Noto Sans CJK SC、Microsoft YaHei、Yu Gothic），FFmpeg libass 将按字体族自动回退。",
    "english_key": "subtitle_font_primary",
    "pinyin_full": "zhu zi mu zi ti ming cheng",
    "pinyin_initials": "zzm zt",
    "synonyms": [
      "字体",
      "主字幕",
      "思源黑体",
      "font",
      "noto",
      "subtitle"
    ],
    "value_type": "string",
    "default": "Noto Sans CJK SC",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_font_secondary",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_font_secondary",
    "title_zh": "副字幕 / 译文字体名称",
    "description_zh": "用于译文行的柔和字体，建议与主字幕形成轻盈层级对比。",
    "english_key": "subtitle_font_secondary",
    "pinyin_full": "fu zi mu yi wen zi ti ming cheng",
    "pinyin_initials": "fzm yw zt",
    "synonyms": [
      "译文字体",
      "副字幕",
      "微软雅黑",
      "font",
      "secondary"
    ],
    "value_type": "string",
    "default": "Microsoft YaHei",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_font_size_primary",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_font_size_primary",
    "title_zh": "主字幕字号（基于 1080p 画布）",
    "description_zh": "范围 24–72；libass 会按输出分辨率自动等比缩放，推荐 46–54。",
    "english_key": "subtitle_font_size_primary",
    "pinyin_full": "zhu zi mu zi hao da xiao",
    "pinyin_initials": "zzm zh dx",
    "synonyms": [
      "字号",
      "字幕大小",
      "fontsize",
      "size"
    ],
    "value_type": "int",
    "default": 50,
    "slider": {
      "min": 24,
      "max": 72,
      "step": 2
    },
    "options": [],
    "labels": [],
    "unit": "pt",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_font_size_secondary",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_font_size_secondary",
    "title_zh": "副字幕字号（基于 1080p 画布）",
    "description_zh": "范围 18–56；通常比主字幕小 12–16 号以保持优雅视觉层次。",
    "english_key": "subtitle_font_size_secondary",
    "pinyin_full": "fu zi mu yi wen zi hao da xiao",
    "pinyin_initials": "fzm zh dx",
    "synonyms": [
      "副字幕字号",
      "译文大小",
      "fontsize",
      "secondary"
    ],
    "value_type": "int",
    "default": 34,
    "slider": {
      "min": 18,
      "max": 56,
      "step": 2
    },
    "options": [],
    "labels": [],
    "unit": "pt",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_blur",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_blur",
    "title_zh": "字幕柔光羽化半径（blur）",
    "description_zh": "范围 0.0–4.0；柔和边缘光晕使深夜暗色背景下的文字更护眼柔和。",
    "english_key": "subtitle_blur",
    "pinyin_full": "zi mu rou guang yu hua mo hu ban jing",
    "pinyin_initials": "zm rg yh mh",
    "synonyms": [
      "柔光",
      "模糊",
      "羽化",
      "光晕",
      "blur",
      "glow",
      "subtitle"
    ],
    "value_type": "float",
    "default": 1.8,
    "slider": {
      "min": 0.0,
      "max": 4.0,
      "step": 0.2
    },
    "options": [],
    "labels": [],
    "unit": "px",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.subtitle_safe_margin_v",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-subtitle_safe_margin_v",
    "title_zh": "底部安全边距（像素）",
    "description_zh": "范围 24–160；避开 QQ 手机全屏进度条与全面屏底部手势条，确保双语字幕完整不遮挡。",
    "english_key": "subtitle_safe_margin_v",
    "pinyin_full": "di bu an quan bian ju zi mu wei zhi",
    "pinyin_initials": "db aq bj zm",
    "synonyms": [
      "边距",
      "安全区",
      "进度条",
      "遮挡",
      "margin",
      "safe"
    ],
    "value_type": "int",
    "default": 52,
    "slider": {
      "min": 24,
      "max": 160,
      "step": 4
    },
    "options": [],
    "labels": [],
    "unit": "px",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.visual_theme",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-visual_theme",
    "title_zh": "默认视觉氛围主题",
    "description_zh": "未指定自定义或角色封面时使用的程序化电影级夜景渐变与光斑配色。",
    "english_key": "visual_theme",
    "pinyin_full": "mo ren shi jue fen wei zhu ti feng mian bei jing",
    "pinyin_initials": "sj fw zt fm bj",
    "synonyms": [
      "主题",
      "画面",
      "封面",
      "背景",
      "星光",
      "壁炉",
      "极光",
      "theme",
      "cover",
      "visual"
    ],
    "value_type": "string",
    "default": "starlight_bokeh",
    "slider": null,
    "options": [
      "starlight_bokeh",
      "rain_window",
      "fireplace_glow",
      "aurora_mist",
      "minimal_clean"
    ],
    "labels": [
      "星光焦外 (starlight_bokeh)",
      "微雨窗畔 (rain_window)",
      "壁炉暖光 (fireplace_glow)",
      "极光薄雾 (aurora_mist)",
      "极简暗夜 (minimal_clean)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.ken_burns_enabled",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-ken_burns_enabled",
    "title_zh": "启用呼吸感 Ken-Burns 缓慢运镜",
    "description_zh": "默认关闭，保持静谧安眠的静态画卷质感；开启后画面缓慢微幅呼吸推拉。",
    "english_key": "ken_burns_enabled",
    "pinyin_full": "qi yong hu xi gan huan man yun jing suo fang jing tai",
    "pinyin_initials": "hxg yj sf kb jt",
    "synonyms": [
      "运镜",
      "呼吸缩放",
      "动效",
      "缓慢缩放",
      "静态",
      "静谧",
      "ken_burns",
      "zoompan",
      "still"
    ],
    "value_type": "bool",
    "default": false,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.bokeh_density",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-bokeh_density",
    "title_zh": "无缝星光 / 焦外粒子密度",
    "description_zh": "范围 0–60；默认 0 关闭，避免夜间助眠时有光斑闪动分心；需要微光氛围时可手动调大。",
    "english_key": "bokeh_density",
    "pinyin_full": "wu feng xing guang jiao wai li zi mi du guang ban shan shuo",
    "pinyin_initials": "xg jw lz md gb ss",
    "synonyms": [
      "粒子",
      "星光",
      "光斑",
      "焦外",
      "雪花",
      "闪烁",
      "特效",
      "bokeh",
      "particles",
      "starlight",
      "flicker"
    ],
    "value_type": "int",
    "default": 0,
    "slider": {
      "min": 0,
      "max": 60,
      "step": 2
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "subtitles_visual.audio_glow_bar_enabled",
    "kind": "setting",
    "section_id": "subtitles_visual",
    "section_title_zh": "双语字幕与画面",
    "anchor": "setting-subtitles_visual-audio_glow_bar_enabled",
    "title_zh": "启用底部柔和音频呼吸光波",
    "description_zh": "默认关闭，避免底部声波条频繁跳动干扰安眠；需要可视化声纹时可手动开启。",
    "english_key": "audio_glow_bar_enabled",
    "pinyin_full": "qi yong di bu yin pin hu xi guang bo sheng bo",
    "pinyin_initials": "yp gb sb bx",
    "synonyms": [
      "声波",
      "波形",
      "光波",
      "频谱",
      "特效",
      "visualizer",
      "showwaves",
      "glow"
    ],
    "value_type": "bool",
    "default": false,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.output_format",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-output_format",
    "title_zh": "成品导出格式",
    "description_zh": "mp4 输出带静谧封面与双语字幕的完整视频；audio_only 仅导出无损/高码率双耳音频；both 同时保留两者。",
    "english_key": "output_format",
    "pinyin_full": "cheng pin dao chu ge shi shi pin yin pin",
    "pinyin_initials": "cp dc gs mp4",
    "synonyms": [
      "格式",
      "导出",
      "mp4",
      "音频",
      "视频",
      "format",
      "output"
    ],
    "value_type": "string",
    "default": "mp4",
    "slider": null,
    "options": [
      "mp4",
      "audio_only",
      "both"
    ],
    "labels": [
      "完整双耳字幕视频 (.mp4)",
      "纯享双耳音频 (.wav / .m4a)",
      "视频与纯享音频双输出 (both)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.resolution",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-resolution",
    "title_zh": "视频输出分辨率",
    "description_zh": "720p 兼具清晰度与 QQ 秒传体积，1080p 适合大屏与收藏，480p 渲染最快且体积最小。",
    "english_key": "resolution",
    "pinyin_full": "shi pin shu chu fen bian lv qing xi du",
    "pinyin_initials": "sp fbl qxd",
    "synonyms": [
      "分辨率",
      "清晰度",
      "480p",
      "720p",
      "1080p",
      "画质",
      "resolution"
    ],
    "value_type": "string",
    "default": "720p",
    "slider": null,
    "options": [
      "480p",
      "720p",
      "1080p"
    ],
    "labels": [
      "480p 轻量便携 (854×480)",
      "720p 均衡高清 · 推荐 (1280×720)",
      "1080p 影院臻享 (1920×1080)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.video_fps",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-video_fps",
    "title_zh": "视频帧率（FPS）",
    "description_zh": "ASMR 慢速呼吸画面推荐 24 FPS，兼顾电影丝滑感与极小体积。",
    "english_key": "video_fps",
    "pinyin_full": "shi pin zhen lv fps",
    "pinyin_initials": "sp zl fps",
    "synonyms": [
      "帧率",
      "fps",
      "流畅度",
      "24fps",
      "30fps"
    ],
    "value_type": "int",
    "default": 24,
    "slider": null,
    "options": [
      15,
      24,
      30
    ],
    "labels": [
      "15 FPS（超轻体积）",
      "24 FPS（电影柔顺推荐）",
      "30 FPS（高帧细腻）"
    ],
    "unit": "FPS",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.video_crf",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-video_crf",
    "title_zh": "视频画质压缩等级（CRF / CQ）",
    "description_zh": "范围 16–30；数值越小画质越高但体积越大，推荐 22–24。",
    "english_key": "video_crf",
    "pinyin_full": "shi pin hua zhi ya suo deng ji crf cq",
    "pinyin_initials": "sp hz ys crf",
    "synonyms": [
      "画质",
      "压缩",
      "体积",
      "crf",
      "cq",
      "quality"
    ],
    "value_type": "int",
    "default": 23,
    "slider": {
      "min": 16,
      "max": 30,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "CRF",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.audio_bitrate_kbps",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-audio_bitrate_kbps",
    "title_zh": "AAC 立体声音频码率（kbps）",
    "description_zh": "范围 96–320 kbps；192–256 kbps 可充分保留双耳空间相位与气声高频细节。",
    "english_key": "audio_bitrate_kbps",
    "pinyin_full": "li ti sheng yin pin ma lv kbps aac",
    "pinyin_initials": "yp ml aac",
    "synonyms": [
      "码率",
      "比特率",
      "音质",
      "aac",
      "bitrate",
      "kbps",
      "192k",
      "320k"
    ],
    "value_type": "int",
    "default": 192,
    "slider": {
      "min": 96,
      "max": 320,
      "step": 16
    },
    "options": [],
    "labels": [],
    "unit": "kbps",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.target_lufs",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-target_lufs",
    "title_zh": "EBU R128 目标综合响度（LUFS）",
    "description_zh": "范围 -24.0 至 -12.0 LUFS；深夜戴耳机哄睡强烈推荐 -19 至 -17 LUFS，平稳防惊醒。",
    "english_key": "target_lufs",
    "pinyin_full": "mu biao zong he xiang du gui yi hua lufs",
    "pinyin_initials": "xd gyh lufs",
    "synonyms": [
      "响度",
      "归一化",
      "音量均衡",
      "防惊醒",
      "lufs",
      "loudnorm",
      "r128"
    ],
    "value_type": "float",
    "default": -18.0,
    "slider": {
      "min": -24.0,
      "max": -12.0,
      "step": 0.5
    },
    "options": [],
    "labels": [],
    "unit": "LUFS",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.true_peak_dbtp",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-true_peak_dbtp",
    "title_zh": "最大真峰值上限（dBTP）",
    "description_zh": "范围 -3.0 至 -0.5 dBTP；默认 -1.5 dBTP 留足编码余量，彻底杜绝 AAC 压缩削波爆音。",
    "english_key": "true_peak_dbtp",
    "pinyin_full": "zui da zhen feng zhi shang xian fang bao yin",
    "pinyin_initials": "zfz fby tp",
    "synonyms": [
      "真峰值",
      "峰值",
      "防爆音",
      "限幅",
      "true_peak",
      "dbtp",
      "limiter"
    ],
    "value_type": "float",
    "default": -1.5,
    "slider": {
      "min": -3.0,
      "max": -0.5,
      "step": 0.1
    },
    "options": [],
    "labels": [],
    "unit": "dBTP",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.encoder_preference",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-encoder_preference",
    "title_zh": "H.264 视频编码器偏好",
    "description_zh": "auto 会自动实测 NVENC / QSV / AMF 硬件加速并在无独显时无缝回退 libx264。",
    "english_key": "encoder_preference",
    "pinyin_full": "shi pin bian ma qi ying jian jia su xian ka",
    "pinyin_initials": "bmq yjjs xk",
    "synonyms": [
      "编码器",
      "硬件加速",
      "显卡",
      "nvenc",
      "qsv",
      "amf",
      "x264",
      "gpu",
      "encoder"
    ],
    "value_type": "string",
    "default": "auto",
    "slider": null,
    "options": [
      "auto",
      "nvenc",
      "qsv",
      "amf",
      "libx264"
    ],
    "labels": [
      "Auto / 自动探测最优硬件加速（推荐）",
      "NVIDIA NVENC (h264_nvenc)",
      "Intel QuickSync (h264_qsv)",
      "AMD AMF (h264_amf)",
      "CPU 软编码 (libx264)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.ffmpeg_path",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-ffmpeg_path",
    "title_zh": "FFmpeg 可执行文件路径（留空自动探测）",
    "description_zh": "留空将自动探测 D:\\ffmpeg\\bin\\ffmpeg.exe 与系统 PATH；如安装在自定义目录可填写完整路径。",
    "english_key": "ffmpeg_path",
    "pinyin_full": "ffmpeg ke zhi xing wen jian lu jing",
    "pinyin_initials": "ffmpeg lj",
    "synonyms": [
      "ffmpeg",
      "路径",
      "转码",
      "path",
      "binary"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.auto_deliver_chat",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-auto_deliver_chat",
    "title_zh": "渲染完成后自动推送成品到当前聊天",
    "description_zh": "开启后，通过 QQ / 聊天发起的制作任务完成后会自动发送成品视频或音频文件。",
    "english_key": "auto_deliver_chat",
    "pinyin_full": "xuan ran wan cheng zi dong tui song fa song liao tian",
    "pinyin_initials": "zd ts fs lt",
    "synonyms": [
      "推送",
      "发送",
      "交付",
      "直发",
      "qq",
      "deliver",
      "chat"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.deliver_progress_notices",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-deliver_progress_notices",
    "title_zh": "聊天中发送关键阶段进度提示",
    "description_zh": "默认关闭以保持私聊角色沉浸感（WebUI 画廊自带实时进度条）；开启后会在配音与封装阶段发送系统进度提示。",
    "english_key": "deliver_progress_notices",
    "pinyin_full": "liao tian fa song jin du ti shi bo bao",
    "pinyin_initials": "jd ts bb",
    "synonyms": [
      "进度",
      "通知",
      "提示",
      "播报",
      "progress",
      "notice"
    ],
    "value_type": "bool",
    "default": false,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "video_delivery.max_chat_file_mb",
    "kind": "setting",
    "section_id": "video_delivery",
    "section_title_zh": "视频编码与交付",
    "anchor": "setting-video_delivery-max_chat_file_mb",
    "title_zh": "聊天直传最大文件体积限制（MB，0=不人为设限）",
    "description_zh": "0 = 不人为设限（遵循真实平台上限，例如 QQ / SnowLuma 支持最高 1.5 GB 在线视频直传与 4 GB 离线文件；仅需在弱网或特定平台主动限制时手动填入大于 0 的 MB 数）。",
    "english_key": "max_chat_file_mb",
    "pinyin_full": "liao tian zhi chuan zui da wen jian ti ji xian zhi bu xian",
    "pinyin_initials": "zc wj tj xz bx",
    "synonyms": [
      "体积限制",
      "文件大小",
      "直传",
      "不限",
      "无限制",
      "mb",
      "size_limit",
      "unlimited"
    ],
    "value_type": "int",
    "default": 0,
    "slider": {
      "min": 0,
      "max": 4096,
      "step": 10
    },
    "options": [],
    "labels": [],
    "unit": "MB",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.max_concurrent_jobs",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-max_concurrent_jobs",
    "title_zh": "同时执行的最大渲染任务数",
    "description_zh": "范围 1–8；控制后台同时进行的 ASMR 渲染作业数，避免低内存机器资源争用。",
    "english_key": "max_concurrent_jobs",
    "pinyin_full": "tong shi zhi xing zui da bing fa xuan ran ren wu shu",
    "pinyin_initials": "bf rw xr",
    "synonyms": [
      "并发",
      "队列",
      "同时任务",
      "concurrency",
      "jobs",
      "queue"
    ],
    "value_type": "int",
    "default": 2,
    "slider": {
      "min": 1,
      "max": 8,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "个",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.tts_concurrency",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-tts_concurrency",
    "title_zh": "单任务并发 TTS 配音请求数",
    "description_zh": "范围 1–8；适度并发可大幅缩短长篇 ASMR 合成耗时，过高可能触发部分 TTS 服务限流。",
    "english_key": "tts_concurrency",
    "pinyin_full": "dan ren wu bing fa pei yin qing qiu shu",
    "pinyin_initials": "bf py tts",
    "synonyms": [
      "配音并发",
      "并发",
      "加速",
      "tts_concurrency",
      "parallel"
    ],
    "value_type": "int",
    "default": 3,
    "slider": {
      "min": 1,
      "max": 8,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "并发",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.enable_segment_checkpoint",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-enable_segment_checkpoint",
    "title_zh": "启用分段 SHA-256 断点续传缓存",
    "description_zh": "强烈建议开启：每个已配音分镜落盘缓存，断网续跑、微调耳位或单句重录时跳过未变动片段。",
    "english_key": "enable_segment_checkpoint",
    "pinyin_full": "qi yong fen duan duan dian xu chuan huan cun jian cha dian",
    "pinyin_initials": "dd xc hc jcd",
    "synonyms": [
      "断点续传",
      "缓存",
      "检查点",
      "重录",
      "checkpoint",
      "resume",
      "sha256",
      "cache"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.cache_retention_days",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-cache_retention_days",
    "title_zh": "分段缓存与历史成品保留天数",
    "description_zh": "范围 1–365 天；超出期限的旧分段缓存将在清理周期中自动回收磁盘空间。",
    "english_key": "cache_retention_days",
    "pinyin_full": "huan cun li shi bao liu tian shu qing li",
    "pinyin_initials": "hc bl ts ql",
    "synonyms": [
      "保留天数",
      "缓存清理",
      "过期",
      "retention",
      "days",
      "ttl"
    ],
    "value_type": "int",
    "default": 30,
    "slider": {
      "min": 1,
      "max": 365,
      "step": 1
    },
    "options": [],
    "labels": [],
    "unit": "天",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.keep_intermediate_wav",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-keep_intermediate_wav",
    "title_zh": "保留母带无损 WAV 中间文件",
    "description_zh": "开启后在成品目录保留 48 kHz 立体声母带 .wav，便于二次精修或收藏；关闭可节省磁盘空间。",
    "english_key": "keep_intermediate_wav",
    "pinyin_full": "bao liu mu dai wu sun wav zhong jian wen jian",
    "pinyin_initials": "bl md ws wav",
    "synonyms": [
      "无损",
      "母带",
      "wav",
      "中间文件",
      "lossless"
    ],
    "value_type": "bool",
    "default": false,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "performance.temp_cleanup_on_finish",
    "kind": "setting",
    "section_id": "performance",
    "section_title_zh": "性能与缓存",
    "anchor": "setting-performance-temp_cleanup_on_finish",
    "title_zh": "渲染结束自动清理临时工作区",
    "description_zh": "开启后无论成功、失败或取消都会自动删除 Bokeh 临时帧与中间编码文件，保持目录整洁。",
    "english_key": "temp_cleanup_on_finish",
    "pinyin_full": "xuan ran jie shu zi dong qing li lin shi wen jian",
    "pinyin_initials": "zd ql ls",
    "synonyms": [
      "临时文件",
      "清理",
      "磁盘空间",
      "cleanup",
      "temp"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.enable_cep_integration",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-enable_cep_integration",
    "title_zh": "启用 CEP v2.5 陪伴体系自动联动",
    "description_zh": "总开关：开启后自动响应 on_companion_cep_ready 并按下方细分选项热挂载能力。",
    "english_key": "enable_cep_integration",
    "pinyin_full": "qi yong pei ban ti xi lian dong cep",
    "pinyin_initials": "pb ld cep",
    "synonyms": [
      "陪伴",
      "联动",
      "cep",
      "private_companion",
      "扩展",
      "integration"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.inherit_role_identity",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-inherit_role_identity",
    "title_zh": "自动继承陪伴角色人设与心境",
    "description_zh": "通过 role_identity.read / role_context.read 自动带入角色称呼、语气与当下状态，让 ASMR 剧本更贴合人设。",
    "english_key": "inherit_role_identity",
    "pinyin_full": "zi dong ji cheng pei ban jue se ren she xin jing",
    "pinyin_initials": "jc js rs xj",
    "synonyms": [
      "角色",
      "人设",
      "心境",
      "身份",
      "role",
      "identity",
      "persona"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.auto_generate_role_cover",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-auto_generate_role_cover",
    "title_zh": "自动调用角色一致画图生成专属封面",
    "description_zh": "通过 CEP media.image.generate 生成贴合角色当下穿搭与场景氛围的夜景封面，失败时自动回退程序化主题封面。",
    "english_key": "auto_generate_role_cover",
    "pinyin_full": "zi dong sheng cheng jue se yi zhi zhuan shu feng mian hua tu",
    "pinyin_initials": "fm ht js",
    "synonyms": [
      "封面",
      "画图",
      "角色封面",
      "生图",
      "cover",
      "image",
      "illustration"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.cover_image_route",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-cover_image_route",
    "title_zh": "封面生图线路偏好",
    "description_zh": "auto 跟随陪伴默认顺序，也可指定具体线路如 online:hajimi-gpt26-flare 或 nai",
    "english_key": "cover_image_route",
    "pinyin_full": "feng mian sheng tu xian lu pian hao lu you",
    "pinyin_initials": "fm st xl ph ly",
    "synonyms": [
      "封面线路",
      "生图线路",
      "画图线路",
      "路由",
      "route",
      "cover_route",
      "hajimi",
      "nai",
      "starbridge",
      "auto"
    ],
    "value_type": "string",
    "default": "auto",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.cover_failover_on_timeout",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-cover_failover_on_timeout",
    "title_zh": "封面超时自动切备用线路",
    "description_zh": "当首选线路超时未确认（backend_result_unconfirmed）时，跳过已超时线路并按陪伴线路表顺序尝试下一条不同备用线路（绝不重复请求同一超时线路）",
    "english_key": "cover_failover_on_timeout",
    "pinyin_full": "feng mian chao shi zi dong qie huan bei yong xian lu rong zai",
    "pinyin_initials": "fm cs zd qh by xl rz",
    "synonyms": [
      "封面超时",
      "超时切换",
      "备用线路",
      "容灾",
      "failover",
      "timeout",
      "unconfirmed",
      "cover_failover"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.acquire_activity_lease",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-acquire_activity_lease",
    "title_zh": "录制与共听期间挂起忙碌租约防打扰",
    "description_zh": "通过 activity_lease.manage 告知陪伴内核正在录制或共听 ASMR，避免主动联系消息突然打断氛围。",
    "english_key": "acquire_activity_lease",
    "pinyin_full": "mang lu zu yue fang da rao gong ting lu zhi",
    "pinyin_initials": "ml zy fdr gt",
    "synonyms": [
      "防打扰",
      "忙碌",
      "租约",
      "免打扰",
      "lease",
      "busy",
      "dnd"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.record_afterglow_on_complete",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-record_afterglow_on_complete",
    "title_zh": "完成后写入温柔余韵衔接私聊",
    "description_zh": "通过 afterglow.record 写入温和的共听余韵，让角色在私聊中自然延续哄睡后的温柔对话。",
    "english_key": "record_afterglow_on_complete",
    "pinyin_full": "xie ru wen rou yu yun xian jie si liao",
    "pinyin_initials": "yy xj sl",
    "synonyms": [
      "余韵",
      "私聊衔接",
      "回味",
      "afterglow",
      "memory"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.register_companion_panel",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-register_companion_panel",
    "title_zh": "在陪伴小屋挂载快捷入口卡片",
    "description_zh": "通过 register_capability_panel 注册「陪伴ASMR」快捷入口与设置槽位；卸载本插件即刻彻底消失，零幽灵界面。",
    "english_key": "register_companion_panel",
    "pinyin_full": "pei ban xiao wu gua zai kuai jie ru kou ka pian mian ban",
    "pinyin_initials": "pbxw rk kp mb",
    "synonyms": [
      "陪伴小屋",
      "卡片",
      "面板",
      "入口",
      "panel",
      "card",
      "home"
    ],
    "value_type": "bool",
    "default": true,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "cep.afterglow_tone_hint",
    "kind": "setting",
    "section_id": "cep",
    "section_title_zh": "陪伴体系联动 CEP v2.5",
    "anchor": "setting-cep-afterglow_tone_hint",
    "title_zh": "余韵衔接语气提示词",
    "description_zh": "写入 CEP afterglow 时附带的温和氛围提示，用于指导角色在收听结束后的私聊口吻。",
    "english_key": "afterglow_tone_hint",
    "pinyin_full": "yu yun xian jie yu qi ti shi ci",
    "pinyin_initials": "yy yq tsc",
    "synonyms": [
      "余韵",
      "语气",
      "提示词",
      "afterglow",
      "tone",
      "prompt"
    ],
    "value_type": "string",
    "default": "温柔余韵，自然延续刚才耳畔哄睡后的松弛感",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_enabled",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_enabled",
    "title_zh": "启用 AI 声景现做（Text-to-Audio）",
    "description_zh": "开启并配置下方密钥后，创作工坊与 LLM 导演可根据剧本场景实时生成专属环境底床与拟音并按 SHA-256 持久化缓存，重复提示词零额外费用。",
    "english_key": "t2a_enabled",
    "pinyin_full": "qi yong ai sheng jing xian zuo t2a wen sheng yin xiao",
    "pinyin_initials": "qy ai sj xz t2a",
    "synonyms": [
      "ai声景",
      "t2a",
      "音效生成",
      "文生音效",
      "302",
      "elevenlabs",
      "stability",
      "ai"
    ],
    "value_type": "bool",
    "default": false,
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_provider",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_provider",
    "title_zh": "首选 AI 声景生成引擎",
    "description_zh": "国内网络推荐 302.ai 中转预设（elevenlabs_302 或 47 秒长底床 stable_audio_302），也支持直连 ElevenLabs / Stability / fal.ai 或自建 custom_http 接口。",
    "english_key": "t2a_provider",
    "pinyin_full": "shou xuan ai sheng jing sheng cheng yin qing ti gong shang 302",
    "pinyin_initials": "sx ai sj yq t2a 302",
    "synonyms": [
      "302",
      "302.ai",
      "elevenlabs",
      "stable_audio",
      "stability",
      "fal",
      "custom_http",
      "引擎",
      "提供商",
      "t2a"
    ],
    "value_type": "string",
    "default": "elevenlabs_302",
    "slider": null,
    "options": [
      "elevenlabs_302",
      "stable_audio_302",
      "elevenlabs",
      "stability",
      "fal",
      "custom_http"
    ],
    "labels": [
      "302.ai · ElevenLabs Sound v2（推荐）(elevenlabs_302)",
      "302.ai · Stable Audio 47秒长底床 (stable_audio_302)",
      "ElevenLabs 官方 Sound Effects v2 (elevenlabs)",
      "Stability AI · Stable Audio 2.5 (stability)",
      "fal.ai 音效接口 (fal)",
      "自定义 HTTP / 本地自托管接口 (custom_http)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_fallback_provider",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_fallback_provider",
    "title_zh": "备用 AI 声景容灾引擎（可选）",
    "description_zh": "当首选 T2A 引擎失败、超时或触发安全过滤时自动切换的备用引擎；留空则直接回退本地与 CC0 真实素材库。",
    "english_key": "t2a_fallback_provider",
    "pinyin_full": "bei yong ai sheng jing rong zai yin qing",
    "pinyin_initials": "by ai sj rz yq",
    "synonyms": [
      "备用",
      "容灾",
      "fallback",
      "302",
      "stable_audio",
      "t2a"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [
      "",
      "stable_audio_302",
      "elevenlabs_302",
      "elevenlabs",
      "stability",
      "fal",
      "custom_http"
    ],
    "labels": [
      "不启用备用引擎（直接回退 CC0 素材库）",
      "302.ai · Stable Audio 47秒长底床 (stable_audio_302)",
      "302.ai · ElevenLabs Sound v2 (elevenlabs_302)",
      "ElevenLabs 官方 Sound Effects v2 (elevenlabs)",
      "Stability AI · Stable Audio 2.5 (stability)",
      "fal.ai 音效接口 (fal)",
      "自定义 HTTP / 本地自托管接口 (custom_http)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_api_key",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_api_key",
    "title_zh": "AI 声景 API 密钥（安全脱敏）",
    "description_zh": "仅保存在本机服务端配置中，前端永不回传明文；留空保存不会覆盖已保存密钥，需移除请点击「清除密钥」。",
    "english_key": "t2a_api_key",
    "pinyin_full": "ai sheng jing api mi yao t2a key 302",
    "pinyin_initials": "ai sj my key t2a",
    "synonyms": [
      "密钥",
      "key",
      "api_key",
      "token",
      "302",
      "miyao",
      "secret",
      "elevenlabs",
      "t2a"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": true
  },
  {
    "id": "ai_soundscape.t2a_base_url",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_base_url",
    "title_zh": "自定义 T2A 接口 Base URL（留空使用预设默认）",
    "description_zh": "留空自动使用所选引擎默认 HTTPS 地址（如 https://api.302.ai）；使用第三方中转或自托管模型时可填写自定义接口地址。",
    "english_key": "t2a_base_url",
    "pinyin_full": "zi ding yi jie kou di zhi zhong zhuan base url 302",
    "pinyin_initials": "zdy jk dz zz url",
    "synonyms": [
      "接口",
      "地址",
      "中转",
      "代理",
      "base_url",
      "endpoint",
      "302",
      "relay",
      "custom_http"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_auth_header_mode",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_auth_header_mode",
    "title_zh": "T2A 鉴权请求头模式",
    "description_zh": "auto 自动按引擎与域名适配（302.ai / Stability 用 Bearer，ElevenLabs 官方用 xi-api-key，fal.ai 用 Key）；中转服务若需强制指定可手动切换。",
    "english_key": "t2a_auth_header_mode",
    "pinyin_full": "jian quan qing qiu tou mo shi auth header bearer",
    "pinyin_initials": "jq qqt ms auth",
    "synonyms": [
      "鉴权",
      "请求头",
      "auth",
      "bearer",
      "xi-api-key",
      "fal_key",
      "header"
    ],
    "value_type": "string",
    "default": "auto",
    "slider": null,
    "options": [
      "auto",
      "bearer",
      "xi-api-key",
      "fal_key"
    ],
    "labels": [
      "自动按引擎与域名适配 (auto)",
      "Authorization: Bearer <key> (bearer)",
      "xi-api-key: <key> (xi-api-key)",
      "Authorization: Key <key> (fal_key)"
    ],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_model_id",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_model_id",
    "title_zh": "T2A 模型 ID",
    "description_zh": "留空自动按所选引擎选用默认模型（如 eleven_text_to_sound_v2 / stable-audio-2.5 / fal-ai/elevenlabs/sound-effects/v2）；切换自建服务或特定模型时可手动指定。",
    "english_key": "t2a_model_id",
    "pinyin_full": "ai sheng jing mo xing model id",
    "pinyin_initials": "ai sj mx id",
    "synonyms": [
      "模型",
      "model",
      "eleven_text_to_sound_v2",
      "stable-audio",
      "t2a"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_prompt_influence",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_prompt_influence",
    "title_zh": "T2A 提示词贴合强度",
    "description_zh": "范围 0.00–1.00；控制 ElevenLabs / fal 生成结果对提示词细节的遵循程度，默认 0.45 兼顾自然质感与准确度。",
    "english_key": "t2a_prompt_influence",
    "pinyin_full": "ti shi ci tie he qiang du prompt influence",
    "pinyin_initials": "tsc th qd",
    "synonyms": [
      "提示词",
      "贴合度",
      "权重",
      "prompt_influence",
      "influence",
      "t2a"
    ],
    "value_type": "float",
    "default": 0.45,
    "slider": {
      "min": 0.0,
      "max": 1.0,
      "step": 0.05
    },
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_default_loop_sec",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_default_loop_sec",
    "title_zh": "AI 声景默认单段生成时长（秒）",
    "description_zh": "范围 5.0–190.0 秒；默认 30.0 秒（ElevenLabs v2 最高支持 30 秒，Stable Audio 302 支持 47 秒，Stability 支持 190 秒，超长作品自动多周期无缝循环）。",
    "english_key": "t2a_default_loop_sec",
    "pinyin_full": "ai sheng jing mo ren xun huan sheng cheng shi chang",
    "pinyin_initials": "ai sj xh sc",
    "synonyms": [
      "循环时长",
      "生成时长",
      "loop",
      "duration",
      "t2a"
    ],
    "value_type": "float",
    "default": 30.0,
    "slider": {
      "min": 5.0,
      "max": 190.0,
      "step": 1.0
    },
    "options": [],
    "labels": [],
    "unit": "秒",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.t2a_timeout_sec",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-t2a_timeout_sec",
    "title_zh": "AI 声景生成请求超时（秒）",
    "description_zh": "范围 10.0–300.0 秒；长底床音频生成耗时较高，默认 90 秒防止过早中断。",
    "english_key": "t2a_timeout_sec",
    "pinyin_full": "ai sheng jing qing qiu chao shi timeout",
    "pinyin_initials": "ai sj cs timeout",
    "synonyms": [
      "超时",
      "timeout",
      "t2a"
    ],
    "value_type": "float",
    "default": 90.0,
    "slider": {
      "min": 10.0,
      "max": 300.0,
      "step": 5.0
    },
    "options": [],
    "labels": [],
    "unit": "秒",
    "special": "",
    "secret": false
  },
  {
    "id": "ai_soundscape.freesound_api_key",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-freesound_api_key",
    "title_zh": "Freesound CC0 API 密钥（可选，安全脱敏）",
    "description_zh": "可选填写免费申请的 Freesound API v2 Token，在「声源库 → Freesound CC0 在线搜」一键检索并缓存 192 kbps CC0 真实环境音与拟音。",
    "english_key": "freesound_api_key",
    "pinyin_full": "freesound cc0 api mi yao zai xian sou suo su cai",
    "pinyin_initials": "fs cc0 my sc",
    "synonyms": [
      "freesound",
      "cc0",
      "密钥",
      "miyao",
      "key",
      "token",
      "在线搜",
      "素材"
    ],
    "value_type": "string",
    "default": "",
    "slider": null,
    "options": [],
    "labels": [],
    "unit": "",
    "special": "",
    "secret": true
  },
  {
    "id": "ai_soundscape.max_asset_upload_mb",
    "kind": "setting",
    "section_id": "ai_soundscape",
    "section_title_zh": "AI 声景与素材库",
    "anchor": "setting-ai_soundscape-max_asset_upload_mb",
    "title_zh": "自定义音频素材单文件上传上限（MB）",
    "description_zh": "范围 5–500 MB；限制在 WebUI 声源库导入本地 KU100 双耳触发音或长段 48kHz 无损 FLAC/WAV 环境音时的单文件体积，默认 100 MB。",
    "english_key": "max_asset_upload_mb",
    "pinyin_full": "zi ding yi yin pin su cai shang chuan shang xian da xiao",
    "pinyin_initials": "zdy sc sx dx mb",
    "synonyms": [
      "上传",
      "素材",
      "采耳",
      "ku100",
      "文件大小",
      "upload",
      "limit",
      "mb",
      "caier"
    ],
    "value_type": "int",
    "default": 100,
    "slider": {
      "min": 5,
      "max": 500,
      "step": 5
    },
    "options": [],
    "labels": [],
    "unit": "MB",
    "special": "",
    "secret": false
  },
  {
    "id": "preset:sleep_whisper",
    "kind": "preset",
    "section_id": "presets",
    "section_title_zh": "精选预设",
    "anchor": "preset-sleep_whisper",
    "title_zh": "预设：耳畔哄睡 (Sleep Whisper)",
    "description_zh": "0.22m 贴耳气声 · 柔和左右慢扫耳 · 星光焦外 — 专为深夜入眠打造的极近场耳语配方：细腻低频温暖度搭配 6.8 kHz 齿音柔化，伴随极轻晚风与被褥衣料声，帮你慢慢放下思绪安稳入睡。",
    "english_key": "sleep_whisper",
    "pinyin_full": "er pan hong shui shui mian qing yu",
    "pinyin_initials": "ephs sm qy",
    "synonyms": [
      "哄睡",
      "耳畔",
      "睡眠",
      "助眠",
      "失眠",
      "sleep",
      "whisper"
    ],
    "value_type": "preset",
    "default": "sleep_whisper",
    "slider": null,
    "options": []
  },
  {
    "id": "preset:rainy_fireplace",
    "kind": "preset",
    "section_id": "presets",
    "section_title_zh": "精选预设",
    "anchor": "preset-rainy_fireplace",
    "title_zh": "预设：雨夜壁炉 (Rainy Fireplace)",
    "description_zh": "窗外粉噪细雨 · 泊松微雨滴 · 暖炉柴火噼啪 — 雨声与暖炉交织的沉浸式避风港：窗外绵密细雨与晶莹微气泡雨滴层层铺开，屋里壁炉轻柔作响，人声在 0.34m 暖意距离中娓娓道来。",
    "english_key": "rainy_fireplace",
    "pinyin_full": "yu ye bi lu xia yu nuan lu chai huo",
    "pinyin_initials": "yybl xy nl ch",
    "synonyms": [
      "雨夜",
      "壁炉",
      "下雨",
      "烤火",
      "柴火",
      "rain",
      "fireplace"
    ],
    "value_type": "preset",
    "default": "rainy_fireplace",
    "slider": null,
    "options": []
  },
  {
    "id": "preset:heartbeat_hug",
    "kind": "preset",
    "section_id": "presets",
    "section_title_zh": "精选预设",
    "anchor": "preset-heartbeat_hug",
    "title_zh": "预设：贴胸心跳 (Heartbeat Hug)",
    "description_zh": "0.18m 拥抱距离 · 52 BPM 睡前贴胸心跳 · 柔软被褥摩挲 — 如依偎在怀中的超近距离安抚配方：温和低通的 52 BPM 双峰扑通睡前慢心跳稳定引导呼吸放缓，搭配轻柔织物摩擦与耳畔轻叹。",
    "english_key": "heartbeat_hug",
    "pinyin_full": "tie xiong xin tiao yong bao an fu",
    "pinyin_initials": "txxt yb af",
    "synonyms": [
      "心跳",
      "贴胸",
      "拥抱",
      "安抚",
      "heartbeat",
      "hug"
    ],
    "value_type": "preset",
    "default": "heartbeat_hug",
    "slider": null,
    "options": []
  },
  {
    "id": "preset:morning_soft",
    "kind": "preset",
    "section_id": "presets",
    "section_title_zh": "精选预设",
    "anchor": "preset-morning_soft",
    "title_zh": "预设：轻语早安 (Morning Soft)",
    "description_zh": "0.42m 晨光通透耳语 · 轻风与稀疏晨露 · 柔和唤醒 — 轻盈清透的清晨伴醒配方：适度拉开空间距离并减轻低频厚重感，伴随淡淡晨风与窗边微雨光影，用温柔声音点亮新一天的开始。",
    "english_key": "morning_soft",
    "pinyin_full": "qing yu zao an chen guang huan xing",
    "pinyin_initials": "qyza cg hx",
    "synonyms": [
      "早安",
      "清晨",
      "起床",
      "叫醒",
      "morning",
      "wake"
    ],
    "value_type": "preset",
    "default": "morning_soft",
    "slider": null,
    "options": []
  },
  {
    "id": "panel:gallery",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-gallery",
    "title_zh": "作品画廊与断点续传队列",
    "description_zh": "查看历史成品、在线播放双耳音视频、下载 .md 剧本、恢复断点或推送到聊天。",
    "english_key": "gallery",
    "pinyin_full": "zuo pin hua lang li shi dui lie duan dian xu chuan",
    "pinyin_initials": "zp hl ls dl",
    "synonyms": [
      "画廊",
      "作品库",
      "历史",
      "队列",
      "下载",
      "gallery",
      "jobs",
      "history"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:studio",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-studio",
    "title_zh": "快捷创作与双语分镜编导台",
    "description_zh": "选择精选预设与保存配方、编排双语分镜、气声标签与定点 3D 触发音并启动异步渲染。",
    "english_key": "studio",
    "pinyin_full": "kuai jie chuang zuo gong fang shuang yu fen jing bian ji qi",
    "pinyin_initials": "kjcz gf syfj bjq",
    "synonyms": [
      "创作",
      "工坊",
      "分镜",
      "剧本",
      "新建",
      "配方",
      "studio",
      "storyboard",
      "create",
      "home"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:spatial",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-spatial",
    "title_zh": "3D 实时双耳听觉舞台与声景混音",
    "description_zh": "WebAudio HRTF 零延迟实时 3D 耳机试听、仰角/距离拖拽、恒定 M/S 频谱让位与房间早期反射调试。",
    "english_key": "spatial",
    "pinyin_full": "shuang er sheng jing hun yin tai shi shi shi ting wu tai",
    "pinyin_initials": "sj hyt st wt sesj",
    "synonyms": [
      "双耳",
      "3D",
      "混音台",
      "声景",
      "试听",
      "雨声",
      "心跳",
      "spatial",
      "soundscape",
      "mixer",
      "hrtf",
      "preview"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:assets",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-assets",
    "title_zh": "声源与触发音库（KU100 / CC0 / AI 现做）",
    "description_zh": "管理自定义 KU100 双耳触发音（采耳/擦音/耳舔/口腔音）、下载 CC0 真实录音与 .sofa 头模、AI 声景现做与 Freesound 在线搜。",
    "english_key": "assets",
    "pinyin_full": "sheng yuan chu fa yin su cai ku cai er ca yin ku100 cc0",
    "pinyin_initials": "sy cfy sck ce cy",
    "synonyms": [
      "声源库",
      "素材库",
      "触发音",
      "采耳",
      "擦音",
      "耳舔",
      "口腔音",
      "上传",
      "ai现做",
      "freesound",
      "assets",
      "library",
      "caier",
      "ku100"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:settings",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-settings",
    "title_zh": "全量参数设置与全局模糊搜索",
    "description_zh": "集中管理 9 大分区全部 101 项参数与 4 态脱敏安全密钥胶囊。",
    "english_key": "settings",
    "pinyin_full": "quan liang can shu she zhi sou suo mi yao",
    "pinyin_initials": "cs sz ss my",
    "synonyms": [
      "设置",
      "配置",
      "参数",
      "搜索",
      "密钥",
      "settings",
      "config"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:linkage",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-linkage",
    "title_zh": "陪伴体系 CEP v2.5 联动状态",
    "description_zh": "查看当前是否连接「我会永远陪着你」内核以及角色身份、画图封面、忙碌租约与余韵状态。",
    "english_key": "linkage",
    "pinyin_full": "pei ban ti xi lian dong zhuang tai cep",
    "pinyin_initials": "pb ld zt cep",
    "synonyms": [
      "陪伴",
      "联动",
      "状态",
      "cep",
      "companion",
      "status",
      "linkage"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  },
  {
    "id": "panel:presets",
    "kind": "panel",
    "section_id": "panels",
    "section_title_zh": "工坊导航",
    "anchor": "panel-presets",
    "title_zh": "精选声学场景预设与我的配方",
    "description_zh": "一键载入四大官方声学预设或管理/导入导出个人定制 ASMR 配方。",
    "english_key": "presets",
    "pinyin_full": "jing xuan sheng xue chang jing yu she wo de pei fang",
    "pinyin_initials": "jx ys pf",
    "synonyms": [
      "预设",
      "配方",
      "模板",
      "场景",
      "presets",
      "recipes"
    ],
    "value_type": "panel",
    "default": null,
    "slider": null,
    "options": []
  }
],
});
