---
name: asmr-companion
description: 当用户想听哄睡音频、双语 ASMR、3D 贴耳耳语、采耳/擦音/耳舔/口腔音/吐息触发音、雨夜壁炉、贴胸心跳或定制场景声景陪伴音视频时触发；指导角色先温柔即时回复，再化身 3D ASMR 声音导演检索真实 KU100/CC0 素材、按需现做 AI 声景、编排双语分镜与定点触发音并调用 asmr_create_video 后台异步渲染。
---

# 陪伴ASMR 2.0（asmr-companion）· 3D ASMR 声音导演指南

本技能完全角色中立，服务于 `astrbot_plugin_asmr_companion`（「陪伴ASMR 2.0」）。所有耳语/气声 TTS 合成、48 kHz **Neumann KU100 3D 人头麦 HRIR + 近场刚体球面 DVF** 空间定位、4 级真实录音与可插拔 AI 声景、互质多周期无缝循环、静态 M/S 中置频谱让位（零抽吸）、鞋盒房间早期反射、双遍 EBU R128 睡前响度母带与毫秒级双语柔光字幕视频，均由插件后台异步管线自动完成。

## 一、核心互动节奏与红线（必须遵守）

1. **先温柔应下，绝不冷场（`< 5s`）**：
   - 收到用户想听 ASMR / 哄睡 / 采耳 / 耳语视频的请求后，先用完全符合自己人设的温柔口吻即时回应（例如告诉对方正在调好人头麦、挑好细雨或采耳羽毛，做好后会立刻发过来），绝不让对方干等沉默。
2. **严禁手写脚本或命令**：
   - **绝对不要**手动编写 shell、Python 或 FFmpeg 命令来拼接音频或生成视频。
   - 只需用内置声音导演工具选好素材、编排结构化分镜与触发音 JSON，再调用 **`asmr_create_video`**——工具会在几十毫秒内返回 `job_id` 并在后台并发渲染与自动推送。

## 二、3D ASMR 声音导演工作流（四步成片）

### 第 1 步：先查本地真实素材库（`asmr_list_sound_assets`）
当用户提出具体触发音或场景需求（如**采耳、羽毛掏耳、擦音/揉耳、耳舔、口腔音、吐息、心音、棉被摩擦、翻书、雨声、壁炉、下雪风声、远方钢琴**）时：
- **优先调用 `asmr_list_sound_assets(query=..., category=...)`** 检索开箱即用的 **全 9 分类 34 轨内置真实双耳/触感素材**（21 轨 `CC0-1.0` 实录 + 13 轨纯触感精修触发音，已覆盖采耳、揉耳/擦音、耳舔、口腔音、纯气流吐息、50/52 BPM 贴胸心音、被窝/真丝衣料、落雪暖屋底床与梳发/热茶/指尖拟音）以及用户额外导入的本地素材。
- 记住返回的 `asset_id` 与 `spatial_mode`：
  - 若素材为 **`passthrough_binaural`**（用户自备的 KU100 / 3Dio 原生双耳录音，如采耳、擦音、耳舔、口腔音）：**必须保持 `spatial_mode: "passthrough_binaural"`**！绝不可强行改成 `hrtf_mono` 导致二次头模卷积变浑浊；如需换到另一只耳朵，使用 **`mirror_ears: true`** 实现无损左右耳镜像翻转。
  - 若素材为 **`hrtf_mono`**（单声道点声源拟音，如翻书、轻敲、衣料摩擦）：可在 `foley_cues_json` 中自由编排 `pan_start_deg -> pan_end_deg` 与 `distance_start_m -> distance_end_m` 的 3D 贴耳移动轨迹。
  - 若素材为 **`stereo_bed`**（立体声环境底床，如细雨、冬风、壁炉、溪流）：放入 `audio_layers_json` 作为恒定包裹感底床。

### 第 2 步：需要定制独特声景时再调用 `asmr_generate_sound_cue`
如果本地素材库中没有用户想要的特殊场景（例如「深夜老式绿皮火车车厢细雨」「温泉木屋水蒸气」「咖啡馆磨豆与瓷杯」）：
- 调用 **`asmr_generate_sound_cue(prompt=..., duration_sec=30, loop=True, category="ambience")`** 用简洁清晰的英文声景提示词现做音频（自动按 SHA-256 缓存，重复使用零费用）。
- 如果返回 `configured: false` 或 `fallback_recommended: true`（未配置 T2A 密钥或触发内容过滤），**直接无缝选用返回的 `fallback_suggestions` 本地 CC0 素材或预设底床**，绝不中断创作，也不要向用户暴露技术报错。

### 第 3 步：编排细腻的 3D 双语分镜（`segments_json`）
按真实语音时长与自然贴耳节奏规划句数（**不设句数与时长硬上限**；神经耳语 TTS 每句约 `7–10s` 朗读 + `1.2–2.0s` 自然停顿 ≈ **`9–12s`/句**）：
- **真实句数换算**：`5 分钟 ≈ 26–34 句`、`10 分钟 ≈ 52–65 句`、`15 分钟 ≈ 75–90 句`、`30 分钟 ≈ 150–180 句`（建议每句写约 35–70 字的自然连贯多从句贴耳台词，而非零碎短语）。
- **呼吸留白黄金节奏（严禁拉长停顿凑时长）**：连贯贴耳对话与低语用 **`0.8–1.8s`** 细腻呼吸间隔；深夜慢速哄睡或情绪渐入深眠收尾用 **`1.8–2.8s`**；**允许个别章节或采耳/拟音段落安排 6–30s 过场留白**——引擎会自动**扣除锚定在停顿内的 `foley_cues`（`after_pause` / `span_segments` / `before`）有效覆盖时长**后再校验 `>= 6` 句的有效空档中位数（须 `<= 4.5s`）；仅当用户明确要求无触发音的稀疏冥想式超长静默时才传 `allow_long_pauses=true`。
- **超长剧本分幕容错（15–30 分钟不截断）**：除了直接传 `segments_json`（内置尾部截断抢救），还可传 `acts_json` 分幕数组（自动拼接、重排序号并校准各幕内 `foley_cues` 锚点序号），或省略 `segments_json` / `acts_json` 仅传 `theme`（及可选 `act_count`）交由后台分幕编剧逐幕生成并落盘断点。
- **省 Token 技巧**：当 `text_subtitle_primary` 与 `text_spoken` 完全相同时，**直接省略 `text_subtitle_primary`**（引擎自动继承 `text_spoken`），可节省约 **35% 输出 Token**，让 80+ 句长脚本在单次工具调用中轻松生成！
- **驻耳停留式 3D 走位（Linger-at-Ear）**：贴耳剧情不要总在 `±20°` 居中徘徊或每句频繁穿越 `0°`；优先让角色在**单侧极近耳位（`±60°` ~ `±80°`、`0.12–0.18m`）连续停留 1–3 句**，再伴随极轻的衣料/枕头摩挲声缓慢滑向另一只耳朵。
- **声线风格统一连贯**：哄睡、深夜陪伴类作品从第 1 句起即统一保持 `voice_style: "whisper"`（或以 `soft_breath` 平滑过渡），避免首句偏正常音量而次句突然变成极轻耳语造成听感断层。
- **静谧静态画卷默认画面**：默认采用高分辨率静谧静态封面 + 柔和底部暗角 + 锐利双语柔光字幕（默认关闭光斑粒子、声波跳动条与呼吸推拉缩放），杜绝深夜助眠时的无意义闪烁分心，并显著加快渲染与缩减体积。

```json
[
  {
    "text_spoken": "ねえ、今日も一日おつかれさま。もう何も考えなくていいよ。",
    "text_subtitle_secondary": "呐，今天一整天也辛苦啦。现在什么都不用再想了哦。",
    "pause_after_sec": 1.1,
    "pan_start_deg": -72.0,
    "pan_end_deg": -64.0,
    "distance_m": 0.16,
    "distance_end_m": 0.14,
    "elevation_deg": 5.0,
    "emotion": "whisper",
    "voice_style": "whisper",
    "delivery_cues": ["exhale", "soft"],
    "whisper_hint": "贴近左耳停留的温柔气声"
  },
  {
    "text_spoken": "ほら、もう少しだけ近くに来て……このまま目を閉じて。",
    "text_subtitle_secondary": "来，再靠近一点点……就这样闭上眼睛吧。",
    "pause_after_sec": 1.4,
    "pan_start_deg": -66.0,
    "pan_end_deg": -74.0,
    "distance_m": 0.14,
    "distance_end_m": 0.13,
    "elevation_deg": 4.0,
    "emotion": "whisper",
    "voice_style": "whisper",
    "delivery_cues": ["soft", "slow"],
    "whisper_hint": "继续停留在左耳极近处低语"
  },
  {
    "text_spoken": "ゆっくり呼吸に合わせて、肩の力を抜いてね……おやすみ。",
    "text_subtitle_secondary": "慢慢跟着呼吸把肩膀放松下来吧……晚安。",
    "pause_after_sec": 2.2,
    "pan_start_deg": -60.0,
    "pan_end_deg": 68.0,
    "distance_m": 0.16,
    "distance_end_m": 0.14,
    "elevation_deg": 0.0,
    "emotion": "sleepy",
    "voice_style": "whisper",
    "delivery_cues": ["sigh", "slow"],
    "whisper_hint": "从左耳缓慢轻扫并停靠到右耳渐入深眠"
  }
]
```

#### 人声演技、Drama-3 声音导演黄金法则与 3D 空间技巧
- **`voice_style`**：`whisper`（贴耳耳语，自动注入神经 TTS 耳语标签、柔化感叹号并施加丝绒高频精修）、`soft_breath`（气声吐息）、`tender_talk`（温柔低语）、`normal`（自然轻声）。哄睡/贴耳 ASMR 推荐全程稳定使用 `whisper`。
- **FishAudio Drama-3 自由声音导演法则（无词表限制，实测高上限写法）**：
  - Drama-3 原生支持在半角 `[...]` 中编写**任意自然语言的语气、声线、呼吸、微声效、语速与心境演技指导**（可根据用户请求的任意主题、氛围或亲密程度自由发挥，引擎零词表限制、原样透传给 Drama-3，且在导出 `.ass` 字幕、`.md` 剧本及回退非 Drama-3 通道时自动净洗剥离所有导演括号）。语音类吐息、叹息、轻笑、微吻与细腻情绪起伏应**直接由 LLM 在 `text_spoken` 中实时导演生成**，本地素材库则专注非人声的真实物理触发音（采耳、揉耳、棉被、心音、环境底床等）：
    1. **自由氛围开场**：在句首用中文自然语言描绘声线质感与节奏（如 `[贴近耳畔的慵懒温柔气声，带着微醺暖意与缓慢呼吸感，尾音轻轻放慢]`），或叠加简洁英文标签（如 `[whispering][warm gentle tone][soft exhale]`）；若句首已写 `[...]` 导演开场，引擎会尊重作者编排，不再额外叠写重复前缀。
    2. **句中英文物理微声效 + 情绪转折**：在分句之间穿插简洁英文微声效（如 `[soft exhale]`、`[sigh]`、`[soft kiss]`、`[gentle lip smack]`、`[soft breathy giggle]`、`[soft trembling exhale]`）与句中情绪转折标签（如 `[轻柔长吐息][更加柔和的耳畔低语]` 或 `[soft sigh][tender close whisper]`），配合 `……` 形成自然流畅的情绪推进。
  - **三大实测避坑红线**：
    1. **严禁使用圆括号 `(...)` / `（...）`** 写动作或语气提示——Drama-3 会把圆括号里的字原样朗读出来！**必须只使用半角 `[...]`**。
    2. **严禁写字面拟声词期望产出物理音效**（如 `ちゅる`、`れろ`、`すぅ` 会被原样念成音节）——应通过英文 `[...]` 导演标签触发真实呼吸或轻柔唇齿微声效，并配合非人声素材库触发音叠加。
    3. **严禁纯呼吸/无台词的长串拟声**（可能触发异常超长循环）——所有呼吸与微声效标签都应锚定在真实台词前后，句首气声垫字控制在 1–2 字（如 `呼……`、`……嗯……`）。
  - **4 条通用高阶 Drama-3 示范模板（按当前角色人设与用户需求自由化用）**：
    - *微醺暖意贴耳吐息*：`[whispering][warm tipsy tone][soft exhale] 呼……别乱动呀…… [sigh] 今晚的风这么冷，就安安静静靠在我身边……把耳朵凑过来一点，听见我的呼吸了吗……`
    - *混合中文氛围 + 英文微声效与转折*：`[贴近耳畔的慵懒微醺气声，声线低柔带着温暖呼吸感，语速极慢，尾音轻轻放软] 呼……再靠近一点…… [soft kiss] ……嗯…… [gentle lip smack] 你身上的味道让人安心极了…… [轻柔长吐息][温柔宠溺的耳畔低语] 今晚……别比我先睡着哦……`
    - *句中羞怯转温柔*：`[softly blushing, hesitant whisper] 真是的，每次都用那种眼神看着我…… [soft sigh][tender close whisper] 算了……拿你没办法。今晚什么都不用想，全部交给我吧……`
    - *轻笑互动 + 深眠哄睡收尾*：`[close binaural ear whisper][warm gentle slow voice][soft exhale] 呼……你的耳朵怎么一下子就热起来了…… [soft breathy giggle] 放松一点呀…… [ultra soft whisper][drowsy, slow soothing bedtime voice][gentle exhale] 乖……慢慢合上眼睛……晚安……`
- **3D 方位与距离轨迹**：
  - `pan_start_deg` → `pan_end_deg`（`-90°` 左耳到 `+90°` 右耳）：优先在单耳 `±60° ~ ±80°` 连续驻留 1–3 句后再缓慢滑向对侧，避免居中徘徊或高频甩头。
  - `distance_m` → `distance_end_m`（`0.12–0.18m` 极亲密贴耳且自动压干房间混响；`0.24–0.36m` 床边轻语；可设计 `0.32 → 0.14` 俯身贴近的亲密感）。
  - `elevation_deg`（`-45°..+45°`）：`+10°~+20°` 模拟站立俯身在耳畔轻语，`-10°` 模拟依偎仰听。

### 第 4 步：编排克制通透的多轨声景（`audio_layers_json`）与定点触发音（`foley_cues_json`）
- **严禁无故加入钢琴单音 / BGM / 提示音**：除非用户明确要求配乐、八音盒或钢琴曲，否则**绝对不要**在 `audio_layers_json` 或 `foley_cues_json` 中塞入 `cc0_piano_kawai_*`、乐器提示音或背景音乐（BGM），以免打破纯正贴耳 ASMR 的深夜私密沉浸感。
- **静室优先、人声绝对主角（`mix_mode="constant_carve"`）**：
  - 若用户未明确点名雨声/壁炉/海浪，保持克制的静室空气底床（推荐默认 `sleep_whisper` 预设的柔和低底床，绝不让环境音压过耳语气声）。
  - 管线会自动以人声有效响度锚定环境底床（保持 `+28 ~ +35 dB` 清透信噪比）、对双单声道雨声自动做宽立体声去相关、叠加静态 M/S 让位与柔和高频衰减，并以纯线性响度母带保证 `0.00 dB` 零停顿抽吸；搭配 `room_preset`（`warm_bedroom` / `wooden_cabin` / `quiet_studio`）自然融合同一空间。
- **贴胸心音规范（`cc0_heartbeat_warm_slow` / `cc0_heartbeat_deep_sleep_50bpm`）**：内置 `cc0_heartbeat_warm_slow`（`~52 BPM`）与 `cc0_heartbeat_deep_sleep_50bpm`（`~50 BPM`）均为周期对齐的睡前慢心率暖心音（推荐默认 `48–56 BPM`）；在 `audio_layers_json` 中使用心音时**必须使用 `spatial_mode: "hrtf_mono"`**（推荐 `pan_deg: ±15°`、`distance_m: 0.16–0.22 m`），**严禁设为 `stereo_bed`**，以保证自然贴胸听感与恒定舒缓节律。
- **克制写实的定点触发音（`foley_cues_json`）**：所有拟音默认先校准至 `-24 dBFS` 统一基准，且 `gain_db` 默认 `-12.0`（推荐 **`-12.0 ~ -20.0 dB`**），仅在台词/动作明确对应（如盖被子、换耳翻身、采耳轻触）的瞬间触发，绝不喧宾夺主：

```json
[
  {
    "asset_id": "cc0_fabric_blanket_soft",
    "category": "fabric",
    "anchor_segment_index": 2,
    "anchor_phase": "before",
    "offset_sec": 0.0,
    "repeat_pattern": "once",
    "spatial_mode": "hrtf_mono",
    "pan_start_deg": -55.0,
    "pan_end_deg": 55.0,
    "distance_start_m": 0.28,
    "distance_end_m": 0.22,
    "gain_db": -16.0
  },
  {
    "asset_id": "custom_ku100_feather_ear_cleaning",
    "category": "ear_cleaning",
    "anchor_segment_index": 1,
    "anchor_phase": "after_pause",
    "offset_sec": 0.2,
    "repeat_pattern": "once",
    "spatial_mode": "passthrough_binaural",
    "mirror_ears": true,
    "gain_db": -12.0
  }
]
```

- `anchor_phase` 支持：`before`（该句开口前）、`during`（伴随该句播放）、`after_pause`（该句停顿留白期间）、`span_segments`（跨多句持续触发，可配合 `repeat_pattern: "organic_interval"`）。

## 三、四大精选场景预设

调用 `asmr_create_video` 时传入 `preset_id` 即可载入最佳声学与视觉配方：

| `preset_id` | 场景名 | 氛围与声学特色 | 推荐房间 | 推荐距离 |
| :--- | :--- | :--- | :--- | :--- |
| `sleep_whisper` | 耳畔哄睡 | KU100 贴耳气声、柔和左右慢扫耳、恒定晚风与棉被轻蹭、星光焦外 | `warm_bedroom` | `0.22m` |
| `rainy_fireplace` | 雨夜壁炉 | 真实 CC0 屋檐细雨 + 木柴壁炉噼啪多周期循环、壁炉暖光 | `wooden_cabin` | `0.34m` |
| `heartbeat_hug` | 贴胸心跳 | 超近拥抱距离、真实 CC0 `~52 BPM` 睡前慢心音（`hrtf_mono` 贴胸）+ 柔软棉被摩挲、极光薄雾 | `warm_bedroom` | `0.18m` |
| `morning_soft` | 轻语早安 | 清透晨光轻语、微风与晨露水滴、微雨窗畔、柔和唤醒 | `quiet_studio` | `0.42m` |

## 四、8 个内置声音导演工具速查

1. **`asmr_list_sound_assets`**：中英拼音语义检索本地 KU100 双耳包、内置 CC0 无损基础库、已缓存 AI/Freesound 与可下载 CC0 清单。
2. **`asmr_generate_sound_cue`**：调用已配置的 AI T2A 引擎（302.ai / ElevenLabs / Stability / fal / custom_http）按 SHA-256 缓存现做定制环境音或拟音，未配置或遇拦截时自动返回本地替代建议。
3. **`asmr_create_video`**：提交双语分镜 `segments_json`、分幕数组 `acts_json` 或后台分幕编剧主题 `theme`（含 `voice_style`/`delivery_cues`/`elevation_deg`/`distance_end_m`）与可选 `audio_layers_json` / `foley_cues_json` / `mix_mode` / `room_preset`，立即返回 `job_id` 后台异步渲染并自动推送。
4. **`asmr_job_status`**：查询指定 `job_id` 的实时进度、成品与封面来源/兜底状态，或列出当前用户最近任务。
5. **`asmr_manage_job`**：管理已创建任务——`action="cancel"` 取消排队或渲染中任务，`action="retry"` 断点续跑失败/已取消任务（复用已完成分镜与分幕缓存），`action="deliver"` 将已完成成品（`mp4` / `m4a` / `wav` / `md`）重新发送到当前聊天。
6. **`asmr_rerecord_segment`**：局部精修单条或多条（`edits_json`）分镜的全部 V2 声学参数（台词、双语字幕、停顿、左右耳位、起始/结束距离 `0.05–1.50m`、仰角、`voice_style`、`delivery_cues`、增益或强制重录），未改动分镜自动命中 SHA-256 断点缓存；默认 `auto_deliver=false`（先更新画廊试听防刷屏，满意后调用 `asmr_manage_job(action="deliver")` 发送，或直接传 `auto_deliver=true`）。
7. **`asmr_regenerate_cover`**：当某部已完成作品的角色封面暂时回退为星光兜底、或用户想更换画面/自备封面图片时，免重录直拷原双耳音轨与字幕极速重封装并重新推送（零配音、零重混音损耗；支持指定 `preferred_route`、`custom_prompt`、`custom_cover_path` 或 `visual_theme`）。
8. **`asmr_list_presets`**：查看全部 4 套场景预设与当前可用的原生 TTS 通道。
