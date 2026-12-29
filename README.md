# 陪伴ASMR 2.0 (`astrbot_plugin_asmr_companion`)

面向 AstrBot 的旗舰级长篇双语 **Neumann KU100 3D 近场双耳 ASMR** 音视频导演工坊插件（MIT 开源许可）。支持**无依赖独立满血运行**，并在安装「我会永远陪着你」（`astrbot_plugin_private_companion`）时通过 **CEP v2.5** 自动热升级深度联动。

---

## V2.0 核心亮点

- **48 kHz 3D Neumann KU100 人头麦 + 刚体球面近场 DVF（纯 NumPy 洁净室实现）**
  - 内置官方 Apache-2.0 约克大学 **SADIE II Neumann KU100 3D 48 kHz 无损 HRIR**（7 仰角环 `-45°..+45°` × 72 方位角，完整署名见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)），并保留自定义 `.sofa` 个人化头模热加载与解析球面头模 3 级级联。
  - 纯 NumPy 实现 **Kan–Jin–van Schaik 刚体球面距离变化函数（DVF）**，将远场 KU100 头模物理映射至 `0.05 m–1.50 m` 近场贴耳距离，支持连续 `pan_start → pan_end`、`distance_m → distance_end_m` 与仰角 `elevation_deg` 3D 运动。
  - 保护用户自备 KU100 / 3Dio 原生双耳录音（`passthrough_binaural` 零单声道下混、零二次卷积，支持 `mirror_ears` 无损左右耳翻转）。
- **4 级真实录音素材库 + 开箱即用全 9 分类 34 轨内置音效 + 静态 M/S 频谱让位**
  - 开箱内置 **34 轨** 48 kHz 高保真立体声/双耳/单声道素材，完整覆盖 **全 9 大 ASMR 分类**（`ambience` 5 轨、`ear_cleaning` 3 轨、`ear_brushing` 3 轨、`ear_licking` 3 轨、`mouth_sounds` 3 轨、`breath` 2 轨、`heartbeat` 2 轨含 52 BPM 与 50 BPM、`fabric` 5 轨、`foley` 8 轨）：包含 **21 轨严格 CC0-1.0 实录/真双耳录音**（`cc0_starter/`）与 **13 轨纯触感精修触发音**（`tactile_starter/`），全部经母带精修、零杂人声污染；另支持用户上传本地 KU100 触发包、1 键下载 CC0/SOFA 清单、**可插拔 AI T2A（`302.ai` / ElevenLabs / Stability / fal.ai / 自定义 HTTP）** SHA-256 缓存现做，以及可选 BYO-Key **Freesound CC0** 在线搜。
  - 默认采用真实 ASMR **恒定环境音 + 静态 M/S 中置频谱让位（`constant_carve`，`ducking_depth_db = 0.0`）**，彻底消除播客式背景抽吸；通过 1–2 阶鞋盒镜像声源（ISM）为干声人声与拟音叠加一致的卧室/木屋/录音棚早期反射。
  - 多轨外部素材采用 **互质多周期无缝循环（`build_seamless_loop` + `mix_polymetric_layers`）**，连续播放数小时零机械循环感。
- **神经 TTS 耳语/气声引擎 + 字幕洁净剥离**
  - 按提供商智能注入 FishAudio S2 / Drama-3 内联耳语与吐息标签（`[ひそひそ声]`/`[耳语]`/`<whisper>`/`[sigh]`/`[exhale]`/`<soft>`/`<slow>`）并柔化感叹号，支持 `whisper_provider_id` / `soft_breath_provider_id` 专属声线路由；`.ass` 字幕与 `.md` 剧本导出时自动剥离全部控制标签。
- **8 大 LLM 声音导演工具 + 9 大分区 99 项全量配置（4 态脱敏密钥保护）**
  - 内置 `asmr_list_sound_assets`、`asmr_generate_sound_cue`、`asmr_create_video`（支持 `segments_json` / 多幕 `acts_json` / `theme` 后台分幕编剧 + 拟音感知停顿检验）、`asmr_job_status`、`asmr_manage_job`（`cancel` / `retry` 断点续跑 / `deliver` 重发）、`asmr_rerecord_segment`（V2 全参单句与 `edits_json` 批量精修 + 默认防刷屏静默更新）、`asmr_regenerate_cover`、`asmr_list_presets` 与角色中立 `skills/asmr-companion/SKILL.md`。
  - 全部 99 项配置与 4 预设、7 面板构成 `110` 条全局中/英/拼音/首字母模糊搜索目录；`t2a_api_key` 与 `freesound_api_key` 全程采用 4 态安全脱敏保护，绝不明文回传前端。

---

## 内置四大精选场景预设

| 预设 ID | 中文名称 | 声学与声景配方 | 推荐画面主题 | 默认目标响度 |
|---|---|---|---|---|
| `sleep_whisper` | **耳畔哄睡** | 0.22 m 贴耳气声、柔和左右慢扫耳、轻柔织物与微风、静夜底噪 | `starlight_bokeh`（星光焦外） | `-18.5 LUFS` |
| `rainy_fireplace` | **雨夜壁炉** | 0.34 m 温润耳语、粉噪细雨 + 泊松雨滴 + 暖炉壁炉噼啪声 | `fireplace_glow`（壁炉暖光） | `-18.0 LUFS` |
| `heartbeat_hug` | **贴胸心跳** | 0.18 m 亲密拥抱耳语、52 BPM 贴胸心跳 + 轻柔被褥织物声 | `aurora_mist`（极光薄雾） | `-18.5 LUFS` |
| `morning_soft` | **轻语早安** | 0.42 m 清透轻声、微风与稀疏晨露雨滴、轻盈唤醒节拍 | `rain_window`（窗雨晨光） | `-16.5 LUFS` |

此外支持选择 `custom` 自由调节全部 99 项参数（时长与分镜句数不设硬上限、音频码率 96–320 kbps、分辨率 480p/720p/1080p、响度 -24 至 -12 LUFS、环境混音 0–100%、并发 1–8、缓存保留 1–365 天、重试 1–10 次、静谧静态画卷 / 可选微动效、聊天直传 0=不人为设限遵循真实平台上限、KU100/DVF/仰角、静态 M/S 频谱让位、房间早期反射、神经耳语标签与 AI 声景 T2A）。

---

## 环境要求与 FFmpeg 安装说明

1. **Python 依赖**：仅需轻量纯计算包 `numpy`、`pillow`、`aiohttp`（AstrBot 4.x 运行环境通常已内置）。
2. **外部 FFmpeg（必须，用于双遍响度母带与 MP4/AAC 编码）**：
   - 插件严格以独立异步子进程调用外部 `ffmpeg` / `ffprobe`，不打包或静态链接任何 FFmpeg 二进制文件。
   - 自动探测顺序：配置项 `video_delivery.ffmpeg_path` → `D:\ffmpeg\bin\ffmpeg.exe` → 系统 `PATH` → 常见安装路径。
   - **Windows 推荐**：下载官方/gyan.dev 或 BtbN 完整构建版（含 `libass` 与 `libx264`）解压至 `D:\ffmpeg` 并确保 `D:\ffmpeg\bin\ffmpeg.exe` 可访问，或在插件配置中填写路径。
   - **Linux / Docker**：`apt-get install -y ffmpeg fonts-noto-cjk` 即可开箱支持中文/日文字幕烧录。

---

## 开发与测试

```powershell
D:\AstrBot\backend\python\python.exe -m pytest
```

接口契约与 WebUI/宿主集成规范详见 [API_CONTRACT.md](API_CONTRACT.md)。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源发布。空间双耳与程序化声景核心为 100% 洁净室纯数学 NumPy 实现。
