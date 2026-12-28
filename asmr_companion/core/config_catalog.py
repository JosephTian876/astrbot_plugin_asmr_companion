"""SSOT Global Fuzzy Config Search Catalog for 陪伴ASMR.

Single Source of Truth covering 100% of _conf_schema.json leaf settings,
curated presets, and WebUI navigation panels with Chinese titles, English keys,
full Pinyin + initials, rich synonyms, WebUI anchors, Python fuzzy scoring,
and strict schema parity verification.

Zero AstrBot imports, zero logging/print calls.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .models import BUILTIN_PRESETS


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """Single searchable configuration key, preset, or WebUI panel."""

    id: str
    kind: str  # "setting" | "preset" | "panel"
    section_id: str
    section_title_zh: str
    anchor: str
    title_zh: str
    description_zh: str
    english_key: str
    pinyin_full: str
    pinyin_initials: str
    synonyms: tuple[str, ...]
    value_type: str
    default: Any = None
    slider: dict[str, Any] | None = None
    options: tuple[Any, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "section_id": self.section_id,
            "section_title_zh": self.section_title_zh,
            "anchor": self.anchor,
            "title_zh": self.title_zh,
            "description_zh": self.description_zh,
            "english_key": self.english_key,
            "pinyin_full": self.pinyin_full,
            "pinyin_initials": self.pinyin_initials,
            "synonyms": list(self.synonyms),
            "value_type": self.value_type,
            "default": self.default,
            "slider": dict(self.slider) if self.slider else None,
            "options": list(self.options),
        }


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Scored fuzzy match returned by search_catalog()."""

    entry: CatalogEntry
    score: float
    matched_fields: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 2),
            "matched_fields": list(self.matched_fields),
            "entry": self.entry.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ParityReport:
    """Result of verifying 100% SSOT alignment with _conf_schema.json."""

    ok: bool
    schema_count: int
    catalog_setting_count: int
    missing_in_catalog: tuple[str, ...]
    extra_in_catalog: tuple[str, ...]
    type_mismatches: tuple[str, ...]
    section_mismatches: tuple[str, ...]


# Search enrichment metadata keyed by exact dotted key in _conf_schema.json.
# Runtime titles, descriptions, defaults, sliders, and options are synchronized
# directly from _conf_schema.json when available, with full fallback defaults here.
_SETTING_ENRICHMENT: dict[str, dict[str, Any]] = {
    # 1. general — 基础与预设
    "general.enabled": {
        "section_title_zh": "基础与预设",
        "title_zh": "启用陪伴ASMR工坊",
        "description_zh": "关闭后暂停接收新的 ASMR 制作请求，已生成的历史作品仍可在画廊查看。",
        "value_type": "bool",
        "pinyin_full": "qi yong pei ban asmr gong fang zong kai guan",
        "pinyin_initials": "qypb gf zkg kg",
        "synonyms": ("开关", "启用", "总开关", "enable", "switch", "toggle"),
    },
    "general.default_preset": {
        "section_title_zh": "基础与预设",
        "title_zh": "默认场景预设",
        "description_zh": "新建制作任务时默认载入的声学与氛围配方，也可在工坊中随时一键切换或自定义。",
        "value_type": "string",
        "pinyin_full": "mo ren chang jing yu she pei fang",
        "pinyin_initials": "mrcj ys pf",
        "synonyms": ("预设", "模板", "场景", "preset", "recipe", "哄睡", "壁炉", "心跳", "早安"),
    },
    "general.default_duration_min": {
        "section_title_zh": "基础与预设",
        "title_zh": "默认目标时长（分钟）",
        "description_zh": "自动编排分镜时的参考作品时长（分钟，不设硬上限）。",
        "value_type": "int",
        "pinyin_full": "mo ren mu biao shi chang fen zhong",
        "pinyin_initials": "mrmb sc fz",
        "synonyms": ("时长", "分钟", "时间", "长度", "duration", "minutes", "长篇"),
    },
    "general.default_segment_count": {
        "section_title_zh": "基础与预设",
        "title_zh": "默认分镜句数",
        "description_zh": "建议参考：5 分钟约 26–34 句，15 分钟约 75–90 句，不设硬上限。",
        "value_type": "int",
        "pinyin_full": "mo ren fen jing ju shu duan luo",
        "pinyin_initials": "mrfj js dl",
        "synonyms": ("分镜", "句数", "段落", "台词数", "segments", "lines", "storyboard"),
    },
    "general.default_language_pair": {
        "section_title_zh": "基础与预设",
        "title_zh": "默认语言搭配",
        "description_zh": "控制自动编写剧本时的台词语言组合，例如日语配音配中文字幕或纯中文耳语。",
        "value_type": "string",
        "pinyin_full": "mo ren yu yan da pei shuang yu",
        "pinyin_initials": "mryy dp sy",
        "synonyms": ("语言", "双语", "日语", "中文", "英语", "language", "bilingual", "ja-zh"),
    },
    "general.auto_title_prefix": {
        "section_title_zh": "基础与预设",
        "title_zh": "自动作品标题前缀",
        "description_zh": "自动生成作品标题时附加的优雅前缀；留空则直接使用纯剧本标题。",
        "value_type": "string",
        "pinyin_full": "zi dong zuo pin biao ti qian zhui",
        "pinyin_initials": "zdzp bt qz",
        "synonyms": ("标题", "前缀", "命名", "title", "prefix"),
    },
    "general.script_llm_provider_id": {
        "section_title_zh": "基础与预设",
        "title_zh": "分镜编剧对话模型（留空跟随默认）",
        "description_zh": "用于根据主题和角色性格生成双语分镜脚本的 LLM 提供商。",
        "value_type": "string",
        "pinyin_full": "fen jing bian ju dui hua mo xing llm",
        "pinyin_initials": "fjbj dh mx",
        "synonyms": ("编剧", "模型", "剧本生成", "llm", "provider", "script"),
    },
    # 2. tts — 配音与容灾
    "tts.primary_tts_provider_id": {
        "section_title_zh": "配音与容灾",
        "title_zh": "首选 TTS 配音通道（留空自动跟随会话）",
        "description_zh": "从 AstrBot 已启用的 TTS 提供商中选择主声线。",
        "value_type": "string",
        "pinyin_full": "shou xuan pei yin tong dao yu yin he cheng",
        "pinyin_initials": "sx py td yyhc tts",
        "synonyms": ("配音", "语音合成", "主通道", "声线", "tts", "fish", "cosyvoice", "primary"),
    },
    "tts.fallback_tts_provider_ids": {
        "section_title_zh": "配音与容灾",
        "title_zh": "备用 TTS 容灾通道列表",
        "description_zh": "首选 TTS 异常时按顺序自动切换至备用 TTS 提供商 ID 列表。",
        "value_type": "list",
        "pinyin_full": "bei yong rong zai tong dao lie biao gu zhang qie huan",
        "pinyin_initials": "by rz td gzqh",
        "synonyms": ("容灾", "备用", "故障切换", "fallback", "failover", "backup"),
    },
    "tts.tts_voice_override": {
        "section_title_zh": "配音与容灾",
        "title_zh": "音色 / 声线 ID 覆盖（可选）",
        "description_zh": "留空则继承所选 TTS 提供商默认声线。",
        "value_type": "string",
        "pinyin_full": "yin se sheng xian fu gai",
        "pinyin_initials": "ys sx fg",
        "synonyms": ("音色", "声线", "voice", "reference_id", "speaker"),
    },
    "tts.tts_speed": {
        "section_title_zh": "配音与容灾",
        "title_zh": "基础语速倍率",
        "description_zh": "控制耳语朗读节奏，范围 0.50–1.50。",
        "value_type": "float",
        "pinyin_full": "ji chu yu su bei lv jie zou",
        "pinyin_initials": "jc ys bl jz",
        "synonyms": ("语速", "快慢", "节奏", "speed", "tempo", "rate"),
    },
    "tts.tts_idle_timeout_sec": {
        "section_title_zh": "配音与容灾",
        "title_zh": "单段 TTS 流式空闲超时（秒）",
        "description_zh": "防止中转接口流式传输中途卡死，范围 5–120 秒。",
        "value_type": "int",
        "pinyin_full": "dan duan liu shi kong xian chao shi",
        "pinyin_initials": "dd ls kx cs",
        "synonyms": ("超时", "卡死", "空闲超时", "timeout", "idle", "stream"),
    },
    "tts.tts_retry_attempts": {
        "section_title_zh": "配音与容灾",
        "title_zh": "单段最大重试次数",
        "description_zh": "单段失败最大重试次数，范围 1–10 次。",
        "value_type": "int",
        "pinyin_full": "dan duan zui da chong shi ci shu",
        "pinyin_initials": "dd zd cs",
        "synonyms": ("重试", "重试次数", "retry", "attempts"),
    },
    "tts.tts_retry_backoff_sec": {
        "section_title_zh": "配音与容灾",
        "title_zh": "重试初始退避间隔（秒）",
        "description_zh": "触发限流或波动时的指数退避等待间隔。",
        "value_type": "float",
        "pinyin_full": "chong shi chu shi tui bi jian ge",
        "pinyin_initials": "cs tb jg",
        "synonyms": ("退避", "间隔", "限流", "backoff", "delay"),
    },
    "tts.voice_gain_db": {
        "section_title_zh": "配音与容灾",
        "title_zh": "全局人声前置增益（dB）",
        "description_zh": "进入双耳空间与响度母带前微调干声电平。",
        "value_type": "float",
        "pinyin_full": "quan ju ren sheng qian zhi zeng yi yin liang",
        "pinyin_initials": "qj rs zy yl",
        "synonyms": ("人声", "增益", "音量", "电平", "gain", "voice", "db"),
    },
    "tts.enable_inline_vocal_tags": {
        "section_title_zh": "配音与容灾",
        "title_zh": "启用神经 TTS 耳语 / 气声内联标签注入",
        "description_zh": "自动为 FishAudio / Drama-3 注入耳语、叹息与吐息内联标签并柔化感叹号。",
        "value_type": "bool",
        "pinyin_full": "qi yong shen jing er yu qi sheng nei lian biao qian zhu ru",
        "pinyin_initials": "ey qs nlbq zr eryu",
        "synonyms": ("耳语", "气声", "内联标签", "吐息", "叹息", "whisper", "breath", "tags", "fishaudio", "drama3"),
    },
    "tts.tts_tag_dialect": {
        "section_title_zh": "配音与容灾",
        "title_zh": "TTS 内联耳语标签方言",
        "description_zh": "选择自动识别、FishAudio/Drama-3 内联标签或仅剥离标签。",
        "value_type": "string",
        "pinyin_full": "nei lian er yu biao qian fang yan",
        "pinyin_initials": "ey bq fy dialect",
        "synonyms": ("方言", "标签方言", "耳语标签", "fishaudio", "drama3", "dialect", "tags"),
    },
    "tts.whisper_provider_id": {
        "section_title_zh": "配音与容灾",
        "title_zh": "耳语专精 TTS 通道（留空沿用主通道）",
        "description_zh": "为贴耳耳语分镜单独路由专属气声/耳语 TTS 提供商 ID。",
        "value_type": "string",
        "pinyin_full": "er yu zhuan jing tong dao pei yin",
        "pinyin_initials": "ey zj td py eryu",
        "synonyms": ("耳语通道", "耳语", "悄悄话", "贴耳", "whisper", "provider", "eryu"),
    },
    "tts.soft_breath_provider_id": {
        "section_title_zh": "配音与容灾",
        "title_zh": "轻柔气声 / 吐息专用 TTS 通道（留空沿用主通道）",
        "description_zh": "为气声吐息分镜单独路由专属轻柔声线 TTS 提供商 ID。",
        "value_type": "string",
        "pinyin_full": "qing rou qi sheng tu xi zhuan yong tong dao",
        "pinyin_initials": "qr qs tx zy td",
        "synonyms": ("吐息", "气声", "轻喘", "呼吸", "soft_breath", "breath", "provider"),
    },
    # 3. binaural — 3D双耳空间
    "binaural.enable_binaural": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "启用 3D 近场双耳空间定位",
        "description_zh": "使用 Neumann KU100 3D HRIR 与近场刚体球面 DVF 算法营造戴耳机时的环绕贴耳临场感。",
        "value_type": "bool",
        "pinyin_full": "qi yong jin chang shuang er kong jian ding wei li ti sheng",
        "pinyin_initials": "se lts kj dw hrir",
        "synonyms": ("双耳", "3D", "立体声", "空间", "贴耳", "binaural", "hrtf", "hrir", "3d", "ku100"),
    },
    "binaural.hrtf_mode": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "3D HRTF 人头麦渲染引擎模式",
        "description_zh": "选择自定义 SOFA → 内置 KU100 自动级联、内置 KU100 或解析头模。",
        "value_type": "string",
        "pinyin_full": "ren tou mai xuan ran yin qing mo shi hrtf ku100",
        "pinyin_initials": "rtm hrtf ku100 ms",
        "synonyms": ("ku100", "neumann", "人头麦", "头模", "hrtf", "hrir", "sadie", "sofa", "analytical"),
    },
    "binaural.enable_nearfield_dvf": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "启用近场刚体球面距离变化函数（DVF）",
        "description_zh": "将远场 KU100/SOFA 头模物理映射至 0.05–1.50m 近场贴耳距离。",
        "value_type": "bool",
        "pinyin_full": "qi yong jin chang gang ti qiu mian ju li bian hua han shu dvf",
        "pinyin_initials": "jc dvf jl bh",
        "synonyms": ("dvf", "近场", "贴耳", "距离变化", "刚体球", "nearfield", "ku100"),
    },
    "binaural.default_elevation_deg": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "默认声源仰角（度）",
        "description_zh": "控制 3D 声源相对耳廓的垂直高度角，范围 -45° 至 +45°。",
        "value_type": "float",
        "pinyin_full": "mo ren sheng yuan yang jiao chui zhi gao du",
        "pinyin_initials": "mr sy yj gd",
        "synonyms": ("仰角", "俯仰", "高度", "上下", "elevation", "3d", "yangjiao"),
    },
    "binaural.sample_rate_hz": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "双耳引擎内部采样率（Hz）",
        "description_zh": "推荐 48000 Hz 高保真双耳标准，可选 44100 Hz。",
        "value_type": "int",
        "pinyin_full": "shuang er yin qing cai yang lv",
        "pinyin_initials": "se cyl hz",
        "synonyms": ("采样率", "48000", "48k", "44100", "sample_rate", "hz"),
    },
    "binaural.default_distance_m": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "默认发声距离（米）",
        "description_zh": "范围 0.15–1.50 米；越近越贴耳亲密。",
        "value_type": "float",
        "pinyin_full": "mo ren fa sheng ju li tie er jin chang",
        "pinyin_initials": "mr fs jl te jc",
        "synonyms": ("距离", "贴耳", "近场", "远近", "distance", "dvf", "proximity"),
    },
    "binaural.pan_width_scale": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "声像左右宽度倍率",
        "description_zh": "控制 -90° 至 +90° 左右扫耳环绕宽度。",
        "value_type": "float",
        "pinyin_full": "sheng xiang zuo you kuan du sao er",
        "pinyin_initials": "sx zy kd se",
        "synonyms": ("声像", "左右", "扫耳", "宽度", "声场", "pan", "width", "stereo"),
    },
    "binaural.proximity_warmth_db": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "近场贴耳低频温暖度（dB）",
        "description_zh": "模拟近距离耳语的电容麦近讲效应低频温暖度。",
        "value_type": "float",
        "pinyin_full": "jin chang tie er di pin wen nuan du",
        "pinyin_initials": "jc te dp wnd",
        "synonyms": ("温暖", "低频", "近讲效应", "贴耳", "warmth", "proximity", "bass"),
    },
    "binaural.deesser_strength": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "6.8 kHz 动态齿音抑制强度",
        "description_zh": "精准柔化日语さ行及中文气声中的尖锐高频齿音。",
        "value_type": "float",
        "pinyin_full": "dong tai chi yin yi zhi rou hua ci er",
        "pinyin_initials": "dt cy yz rh",
        "synonyms": ("齿音", "刺耳", "s音", "高频", "柔化", "deesser", "sibilance", "6.8k"),
    },
    "binaural.breath_softening": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "气声与呼吸包络柔化强度",
        "description_zh": "平滑抑制喷麦低频与突兀气声瞬态。",
        "value_type": "float",
        "pinyin_full": "qi sheng hu xi bao luo rou hua pen mai",
        "pinyin_initials": "qs hx bl rh pm",
        "synonyms": ("气声", "呼吸", "喷麦", "柔化", "breath", "softening", "plosive"),
    },
    "binaural.crossfade_ms": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "段落衔接等功率淡化时长（毫秒）",
        "description_zh": "消除多段语音拼接时的起止点击声。",
        "value_type": "int",
        "pinyin_full": "duan luo xian jie deng gong lv dan hua jiao cha",
        "pinyin_initials": "dl xj dh jc",
        "synonyms": ("衔接", "淡入淡出", "交叉淡化", "咔哒声", "crossfade", "fade"),
    },
    "binaural.custom_sofa_path": {
        "section_title_zh": "3D双耳空间",
        "title_zh": "自定义个人化 HRTF (.sofa) 文件路径（可选）",
        "description_zh": "加载本地 AES69 .sofa 头模文件，留空使用内置解析近场 HRIR。",
        "value_type": "string",
        "pinyin_full": "zi ding yi ge ren hua tou mo wen jian lu jing sofa hrtf",
        "pinyin_initials": "zdy tm sofa hrtf",
        "synonyms": ("sofa", "hrtf", "hrir", "头模", "sadie", "kemar", "cipic"),
    },
    # 4. soundscape — 沉浸声景混音
    "soundscape.ambient_mix_percent": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "环境声景总混音比例（%）",
        "description_zh": "环境音床整体混音占比，范围 0–100%。",
        "value_type": "int",
        "pinyin_full": "huan jing sheng jing zong hun yin bi li bei jing yin",
        "pinyin_initials": "hj sj hy bl bjy",
        "synonyms": ("环境音", "声景", "混音", "背景音", "白噪音", "ambient", "mix", "soundscape"),
    },
    "soundscape.rain_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "粉噪细雨音量",
        "description_zh": "Voss-McCartney 粉噪合成窗外绵密细雨声。",
        "value_type": "float",
        "pinyin_full": "fen zao xi yu yu sheng yin liang",
        "pinyin_initials": "fz xy ys yl",
        "synonyms": ("雨声", "细雨", "下雨", "粉噪", "rain", "pink"),
    },
    "soundscape.raindrops_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "微气泡雨滴颗粒感",
        "description_zh": "泊松随机分布的立体声微气泡水滴声。",
        "value_type": "float",
        "pinyin_full": "wei qi pao yu di shui di ke li gan",
        "pinyin_initials": "wqp yd sd",
        "synonyms": ("雨滴", "水滴", "气泡", "滴答", "raindrops", "drops", "poisson"),
    },
    "soundscape.fireplace_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "暖炉壁炉柴火声",
        "description_zh": "温润低频棕噪火焰伴随轻柔细碎木柴噼啪声。",
        "value_type": "float",
        "pinyin_full": "nuan lu bi lu chai huo pi pa sheng",
        "pinyin_initials": "nl bl ch pp",
        "synonyms": ("壁炉", "柴火", "篝火", "炉火", "噼啪", "fireplace", "fire", "crackle"),
    },
    "soundscape.wind_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "深夜微风氛围声",
        "description_zh": "极慢呼吸调制的低频晚风声。",
        "value_type": "float",
        "pinyin_full": "shen ye wei feng wan feng fen wei",
        "pinyin_initials": "sy wf f",
        "synonyms": ("微风", "晚风", "风声", "冬夜", "wind", "breeze"),
    },
    "soundscape.fabric_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "轻柔被褥织物摩擦声",
        "description_zh": "模拟轻覆被角与细微衣料摩挲声。",
        "value_type": "float",
        "pinyin_full": "qing rou bei ru zhi wu mo ca yi liao",
        "pinyin_initials": "qr br zw mc yl",
        "synonyms": ("被褥", "织物", "衣料", "布料", "被子", "摩擦", "fabric", "cloth", "rustle"),
    },
    "soundscape.heartbeat_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "贴胸温柔心跳音量",
        "description_zh": "柔和低通双峰扑通心跳声。",
        "value_type": "float",
        "pinyin_full": "tie xiong wen rou xin tiao yin liang",
        "pinyin_initials": "tx wr xt yl",
        "synonyms": ("心跳", "贴胸", "扑通", "鼓动", "heartbeat", "heart", "lubdub"),
    },
    "soundscape.heartbeat_bpm": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "心跳节拍速率（BPM）",
        "description_zh": "范围 40–90 次/分钟，深度哄睡贴胸节拍推荐 48–56 BPM（默认 52 BPM）。",
        "value_type": "int",
        "pinyin_full": "xin tiao jie pai su lv bpm",
        "pinyin_initials": "xt jp sl bpm",
        "synonyms": ("心跳", "心率", "节拍", "bpm", "heartbeat", "tempo", "52"),
    },
    "soundscape.room_tone_level": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "静夜房间空气底噪",
        "description_zh": "极微弱的有机空气感，避免句间停顿出现电子死寂。",
        "value_type": "float",
        "pinyin_full": "jing ye fang jian kong qi di zao",
        "pinyin_initials": "jy fj kq dz",
        "synonyms": ("底噪", "空气感", "房间音", "room_tone", "noise_floor"),
    },
    "soundscape.ducking_depth_db": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "人声侧链闪避深度（dB）",
        "description_zh": "真实 ASMR 默认 0.0 dB 保持恒定自然环境底床（不抽吸），播客闪避模式可按需调高。",
        "value_type": "float",
        "pinyin_full": "ren sheng ce lian shan bi shen du heng ding huan jing",
        "pinyin_initials": "rs cl sb sd",
        "synonyms": ("侧链", "闪避", "压低背景", "抽吸", "恒定环境", "ducking", "sidechain", "vad", "shanbi"),
    },
    "soundscape.ducking_release_ms": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "侧链闪避恢复时间（毫秒）",
        "description_zh": "控制播客闪避模式下人声停顿后环境声回升的平缓程度。",
        "value_type": "int",
        "pinyin_full": "ce lian shan bi hui fu shi jian shi fang",
        "pinyin_initials": "cl sb hf sf",
        "synonyms": ("恢复", "释放", "侧链", "闪避", "release", "ducking"),
    },
    "soundscape.mix_mode": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "人声与环境混音模式",
        "description_zh": "默认 constant_carve 恒定环境音 + 静态 M/S 频谱让位（零抽吸），可选纯恒定或播客闪避。",
        "value_type": "string",
        "pinyin_full": "ren sheng huan jing hun yin mo shi heng ding pin pu rang wei",
        "pinyin_initials": "hy ms hd pp rw",
        "synonyms": ("混音模式", "恒定", "频谱让位", "播客闪避", "闪避", "mix_mode", "constant_carve", "constant_flat", "podcast_ducking", "ms"),
    },
    "soundscape.ms_carve_depth_db": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "静态 M/S 中置频谱让位深度（dB）",
        "description_zh": "仅对环境底床中置声道（Mid）施加恒定轻柔凹陷，立体声侧翼完整保留。",
        "value_type": "float",
        "pinyin_full": "jing tai zhong zhi pin pu rang wei shen du ms",
        "pinyin_initials": "jt zz pp rw sd ms",
        "synonyms": ("频谱", "让位", "中置", "侧链替代", "ms", "mid", "carve", "eq"),
    },
    "soundscape.ms_carve_freq_hz": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "静态 M/S 频谱让位中心频率（Hz）",
        "description_zh": "静态中置频谱让位的中心频率，范围 1200–4500 Hz，默认 2500 Hz。",
        "value_type": "float",
        "pinyin_full": "jing tai pin pu rang wei zhong xin pin lv ms",
        "pinyin_initials": "pp rw zx pl ms",
        "synonyms": ("频率", "频谱", "2500hz", "中置", "ms", "carve", "freq"),
    },
    "soundscape.room_preset": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "共享物理房间早期反射预设",
        "description_zh": "使用鞋盒镜像声源（ISM）为干声人声与拟音赋予一致的卧室/木屋/录音棚早期反射。",
        "value_type": "string",
        "pinyin_full": "gong xiang wu li fang jian zao qi fan she yu she hun xiang",
        "pinyin_initials": "fj zqfs ys hx",
        "synonyms": ("房间", "早期反射", "混响", "卧室", "木屋", "录音棚", "room", "reverb", "ism", "fangjian"),
    },
    "soundscape.room_wet_voice": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "人声早期反射湿声比例",
        "description_zh": "干声耳语融入共享房间的极低早期反射湿声比例（0.00–0.25，默认 0.035）。",
        "value_type": "float",
        "pinyin_full": "ren sheng zao qi fan she shi sheng bi li fang jian",
        "pinyin_initials": "rs zqfs ss bl fj",
        "synonyms": ("人声混响", "房间", "湿声", "早期反射", "room_wet_voice", "wet"),
    },
    "soundscape.room_wet_foley": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "拟音与触发音早期反射湿声比例",
        "description_zh": "采耳、翻书、布料摩擦等空间拟音融入房间的早期反射湿声比例（0.00–0.40）。",
        "value_type": "float",
        "pinyin_full": "ni yin chu fa yin zao qi fan she shi sheng bi li",
        "pinyin_initials": "ny cfy zqfs ss bl",
        "synonyms": ("拟音", "触发音", "采耳", "房间", "湿声", "foley", "room_wet_foley"),
    },
    "soundscape.prefer_real_assets": {
        "section_title_zh": "沉浸声景混音",
        "title_zh": "优先使用真实 CC0 录音素材",
        "description_zh": "开启后雨声、壁炉、心跳、冬风与被褥优先选用内置真实 CC0 录音素材循环。",
        "value_type": "bool",
        "pinyin_full": "you xian shi yong zhen shi lu yin su cai cc0",
        "pinyin_initials": "yx zs ly sc cc0",
        "synonyms": ("真实录音", "真实素材", "cc0", "flac", "无损", "real_assets", "assets"),
    },
    # 5. subtitles_visual — 双语字幕与画面
    "subtitles_visual.subtitle_mode": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "字幕显示模式",
        "description_zh": "切换双语上下排布、单语显示或隐藏字幕。",
        "value_type": "string",
        "pinyin_full": "zi mu xian shi mo shi shuang yu",
        "pinyin_initials": "zm xs ms sy",
        "synonyms": ("字幕", "双语字幕", "上日下中", "ass", "subtitle", "bilingual"),
    },
    "subtitles_visual.burn_subtitles": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "将 .ass 柔光字幕硬烧录进视频画面",
        "description_zh": "开启后在 QQ 手机/电脑端直接播放即可呈现双语字幕。",
        "value_type": "bool",
        "pinyin_full": "zi mu ying shao lu ya zhi nei qian",
        "pinyin_initials": "zm ysl yz",
        "synonyms": ("烧录", "硬字幕", "压制", "字幕", "burn", "hardsub", "libass"),
    },
    "subtitles_visual.export_markdown_script": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "同步导出 .md 双语剧本",
        "description_zh": "生成带时间戳与耳位标注的整洁 Markdown 双语台本。",
        "value_type": "bool",
        "pinyin_full": "tong bu dao chu shuang yu ju ben tai ben markdown",
        "pinyin_initials": "dc sy jb tb md",
        "synonyms": ("剧本", "台本", "导出", "markdown", "md", "script"),
    },
    "subtitles_visual.subtitle_font_primary": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "主字幕字体名称",
        "description_zh": "主台词行使用的字体名称。",
        "value_type": "string",
        "pinyin_full": "zhu zi mu zi ti ming cheng",
        "pinyin_initials": "zzm zt",
        "synonyms": ("字体", "主字幕", "思源黑体", "font", "noto", "subtitle"),
    },
    "subtitles_visual.subtitle_font_secondary": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "副字幕 / 译文字体名称",
        "description_zh": "译文行使用的柔和字体名称。",
        "value_type": "string",
        "pinyin_full": "fu zi mu yi wen zi ti ming cheng",
        "pinyin_initials": "fzm yw zt",
        "synonyms": ("译文字体", "副字幕", "微软雅黑", "font", "secondary"),
    },
    "subtitles_visual.subtitle_font_size_primary": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "主字幕字号（基于 1080p 画布）",
        "description_zh": "主字幕文字大小，范围 24–72。",
        "value_type": "int",
        "pinyin_full": "zhu zi mu zi hao da xiao",
        "pinyin_initials": "zzm zh dx",
        "synonyms": ("字号", "字幕大小", "fontsize", "size"),
    },
    "subtitles_visual.subtitle_font_size_secondary": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "副字幕字号（基于 1080p 画布）",
        "description_zh": "译文字幕大小，范围 18–56。",
        "value_type": "int",
        "pinyin_full": "fu zi mu yi wen zi hao da xiao",
        "pinyin_initials": "fzm zh dx",
        "synonyms": ("副字幕字号", "译文大小", "fontsize", "secondary"),
    },
    "subtitles_visual.subtitle_blur": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "字幕柔光羽化半径（blur）",
        "description_zh": "柔和边缘光晕使深夜暗色背景下的文字更护眼柔和。",
        "value_type": "float",
        "pinyin_full": "zi mu rou guang yu hua mo hu ban jing",
        "pinyin_initials": "zm rg yh mh",
        "synonyms": ("柔光", "模糊", "羽化", "光晕", "blur", "glow", "subtitle"),
    },
    "subtitles_visual.subtitle_safe_margin_v": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "底部安全边距（像素）",
        "description_zh": "避开 QQ 手机全屏进度条与手势条的垂直边距。",
        "value_type": "int",
        "pinyin_full": "di bu an quan bian ju zi mu wei zhi",
        "pinyin_initials": "db aq bj zm",
        "synonyms": ("边距", "安全区", "进度条", "遮挡", "margin", "safe"),
    },
    "subtitles_visual.visual_theme": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "默认视觉氛围主题",
        "description_zh": "未指定封面时使用的电影级夜景渐变与光斑配色。",
        "value_type": "string",
        "pinyin_full": "mo ren shi jue fen wei zhu ti feng mian bei jing",
        "pinyin_initials": "sj fw zt fm bj",
        "synonyms": ("主题", "画面", "封面", "背景", "星光", "壁炉", "极光", "theme", "cover", "visual"),
    },
    "subtitles_visual.ken_burns_enabled": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "启用呼吸感 Ken-Burns 缓慢运镜",
        "description_zh": "默认关闭，保持静谧安眠的静态画卷质感；开启后画面缓慢微幅呼吸推拉。",
        "value_type": "bool",
        "pinyin_full": "qi yong hu xi gan huan man yun jing suo fang jing tai",
        "pinyin_initials": "hxg yj sf kb jt",
        "synonyms": ("运镜", "呼吸缩放", "动效", "缓慢缩放", "静态", "静谧", "ken_burns", "zoompan", "still"),
    },
    "subtitles_visual.bokeh_density": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "无缝星光 / 焦外粒子密度",
        "description_zh": "范围 0–60；默认 0 关闭，避免夜间助眠时有光斑闪动分心。",
        "value_type": "int",
        "pinyin_full": "wu feng xing guang jiao wai li zi mi du guang ban shan shuo",
        "pinyin_initials": "xg jw lz md gb ss",
        "synonyms": ("粒子", "星光", "光斑", "焦外", "雪花", "闪烁", "特效", "bokeh", "particles", "starlight", "flicker"),
    },
    "subtitles_visual.audio_glow_bar_enabled": {
        "section_title_zh": "双语字幕与画面",
        "title_zh": "启用底部柔和音频呼吸光波",
        "description_zh": "默认关闭，避免底部声波条频繁跳动干扰安眠；需要可视化声纹时可手动开启。",
        "value_type": "bool",
        "pinyin_full": "qi yong di bu yin pin hu xi guang bo sheng bo",
        "pinyin_initials": "yp gb sb bx",
        "synonyms": ("声波", "波形", "光波", "频谱", "特效", "visualizer", "showwaves", "glow"),
    },
    # 6. video_delivery — 视频编码与交付
    "video_delivery.output_format": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "成品导出格式",
        "description_zh": "选择导出完整 MP4 视频、纯享双耳音频或双输出。",
        "value_type": "string",
        "pinyin_full": "cheng pin dao chu ge shi shi pin yin pin",
        "pinyin_initials": "cp dc gs mp4",
        "synonyms": ("格式", "导出", "mp4", "音频", "视频", "format", "output"),
    },
    "video_delivery.resolution": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "视频输出分辨率",
        "description_zh": "支持 480p / 720p / 1080p 分辨率。",
        "value_type": "string",
        "pinyin_full": "shi pin shu chu fen bian lv qing xi du",
        "pinyin_initials": "sp fbl qxd",
        "synonyms": ("分辨率", "清晰度", "480p", "720p", "1080p", "画质", "resolution"),
    },
    "video_delivery.video_fps": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "视频帧率（FPS）",
        "description_zh": "支持 15 / 24 / 30 FPS，默认 24 FPS。",
        "value_type": "int",
        "pinyin_full": "shi pin zhen lv fps",
        "pinyin_initials": "sp zl fps",
        "synonyms": ("帧率", "fps", "流畅度", "24fps", "30fps"),
    },
    "video_delivery.video_crf": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "视频画质压缩等级（CRF / CQ）",
        "description_zh": "范围 16–30，数值越小画质越高。",
        "value_type": "int",
        "pinyin_full": "shi pin hua zhi ya suo deng ji crf cq",
        "pinyin_initials": "sp hz ys crf",
        "synonyms": ("画质", "压缩", "体积", "crf", "cq", "quality"),
    },
    "video_delivery.audio_bitrate_kbps": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "AAC 立体声音频码率（kbps）",
        "description_zh": "范围 96–320 kbps，推荐 192–256 kbps。",
        "value_type": "int",
        "pinyin_full": "li ti sheng yin pin ma lv kbps aac",
        "pinyin_initials": "yp ml aac",
        "synonyms": ("码率", "比特率", "音质", "aac", "bitrate", "kbps", "192k", "320k"),
    },
    "video_delivery.target_lufs": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "EBU R128 目标综合响度（LUFS）",
        "description_zh": "范围 -24.0 至 -12.0 LUFS，深夜哄睡推荐 -18 LUFS。",
        "value_type": "float",
        "pinyin_full": "mu biao zong he xiang du gui yi hua lufs",
        "pinyin_initials": "xd gyh lufs",
        "synonyms": ("响度", "归一化", "音量均衡", "防惊醒", "lufs", "loudnorm", "r128"),
    },
    "video_delivery.true_peak_dbtp": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "最大真峰值上限（dBTP）",
        "description_zh": "范围 -3.0 至 -0.5 dBTP，杜绝压缩爆音削波。",
        "value_type": "float",
        "pinyin_full": "zui da zhen feng zhi shang xian fang bao yin",
        "pinyin_initials": "zfz fby tp",
        "synonyms": ("真峰值", "峰值", "防爆音", "限幅", "true_peak", "dbtp", "limiter"),
    },
    "video_delivery.encoder_preference": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "H.264 视频编码器偏好",
        "description_zh": "自动实测 NVENC / QSV / AMF 硬件加速或使用 libx264。",
        "value_type": "string",
        "pinyin_full": "shi pin bian ma qi ying jian jia su xian ka",
        "pinyin_initials": "bmq yjjs xk",
        "synonyms": ("编码器", "硬件加速", "显卡", "nvenc", "qsv", "amf", "x264", "gpu", "encoder"),
    },
    "video_delivery.ffmpeg_path": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "FFmpeg 可执行文件路径（留空自动探测）",
        "description_zh": "留空自动探测 D:\\ffmpeg\\bin\\ffmpeg.exe 与系统 PATH。",
        "value_type": "string",
        "pinyin_full": "ffmpeg ke zhi xing wen jian lu jing",
        "pinyin_initials": "ffmpeg lj",
        "synonyms": ("ffmpeg", "路径", "转码", "path", "binary"),
    },
    "video_delivery.auto_deliver_chat": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "渲染完成后自动推送成品到当前聊天",
        "description_zh": "任务完成后自动将成品文件推送到 QQ 或当前聊天窗口。",
        "value_type": "bool",
        "pinyin_full": "xuan ran wan cheng zi dong tui song fa song liao tian",
        "pinyin_initials": "zd ts fs lt",
        "synonyms": ("推送", "发送", "交付", "直发", "qq", "deliver", "chat"),
    },
    "video_delivery.deliver_progress_notices": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "聊天中发送关键阶段进度提示",
        "description_zh": "默认关闭以保护角色私聊沉浸感；开启后在配音与封装阶段发送进度播报。",
        "value_type": "bool",
        "pinyin_full": "liao tian fa song jin du ti shi bo bao",
        "pinyin_initials": "jd ts bb",
        "synonyms": ("进度", "通知", "提示", "播报", "progress", "notice"),
    },
    "video_delivery.max_chat_file_mb": {
        "section_title_zh": "视频编码与交付",
        "title_zh": "聊天直传最大文件体积限制（MB，0=不人为设限）",
        "description_zh": "0 = 不人为设限（遵循真实平台上限，例如 QQ / SnowLuma 1.5 GB 视频 / 4 GB 离线文件）。",
        "value_type": "int",
        "pinyin_full": "liao tian zhi chuan zui da wen jian ti ji xian zhi bu xian",
        "pinyin_initials": "zc wj tj xz bx",
        "synonyms": ("体积限制", "文件大小", "直传", "不限", "无限制", "mb", "size_limit", "unlimited"),
    },
    # 7. performance — 性能与缓存
    "performance.max_concurrent_jobs": {
        "section_title_zh": "性能与缓存",
        "title_zh": "同时执行的最大渲染任务数",
        "description_zh": "后台并行渲染任务上限，范围 1–8。",
        "value_type": "int",
        "pinyin_full": "tong shi zhi xing zui da bing fa xuan ran ren wu shu",
        "pinyin_initials": "bf rw xr",
        "synonyms": ("并发", "队列", "同时任务", "concurrency", "jobs", "queue"),
    },
    "performance.tts_concurrency": {
        "section_title_zh": "性能与缓存",
        "title_zh": "单任务并发 TTS 配音请求数",
        "description_zh": "单部作品并行合成 TTS 的并发度，范围 1–8。",
        "value_type": "int",
        "pinyin_full": "dan ren wu bing fa pei yin qing qiu shu",
        "pinyin_initials": "bf py tts",
        "synonyms": ("配音并发", "并发", "加速", "tts_concurrency", "parallel"),
    },
    "performance.enable_segment_checkpoint": {
        "section_title_zh": "性能与缓存",
        "title_zh": "启用分段 SHA-256 断点续传缓存",
        "description_zh": "每句落盘缓存，断网续跑、微调耳位或单句重录跳过未变动片段。",
        "value_type": "bool",
        "pinyin_full": "qi yong fen duan duan dian xu chuan huan cun jian cha dian",
        "pinyin_initials": "dd xc hc jcd",
        "synonyms": ("断点续传", "缓存", "检查点", "重录", "checkpoint", "resume", "sha256", "cache"),
    },
    "performance.cache_retention_days": {
        "section_title_zh": "性能与缓存",
        "title_zh": "分段缓存与历史成品保留天数",
        "description_zh": "缓存清理保留周期，范围 1–365 天。",
        "value_type": "int",
        "pinyin_full": "huan cun li shi bao liu tian shu qing li",
        "pinyin_initials": "hc bl ts ql",
        "synonyms": ("保留天数", "缓存清理", "过期", "retention", "days", "ttl"),
    },
    "performance.keep_intermediate_wav": {
        "section_title_zh": "性能与缓存",
        "title_zh": "保留母带无损 WAV 中间文件",
        "description_zh": "是否在成品目录保留 48 kHz 立体声无损母带 .wav。",
        "value_type": "bool",
        "pinyin_full": "bao liu mu dai wu sun wav zhong jian wen jian",
        "pinyin_initials": "bl md ws wav",
        "synonyms": ("无损", "母带", "wav", "中间文件", "lossless"),
    },
    "performance.temp_cleanup_on_finish": {
        "section_title_zh": "性能与缓存",
        "title_zh": "渲染结束自动清理临时工作区",
        "description_zh": "渲染结束或取消后自动回收临时渲染目录。",
        "value_type": "bool",
        "pinyin_full": "xuan ran jie shu zi dong qing li lin shi wen jian",
        "pinyin_initials": "zd ql ls",
        "synonyms": ("临时文件", "清理", "磁盘空间", "cleanup", "temp"),
    },
    # 8. cep — 陪伴体系联动 CEP v2.5
    "cep.enable_cep_integration": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "启用 CEP v2.5 陪伴体系自动联动",
        "description_zh": "检测到「我会永远陪着你」时通过纯字典安全边界自动热挂载。",
        "value_type": "bool",
        "pinyin_full": "qi yong pei ban ti xi lian dong cep",
        "pinyin_initials": "pb ld cep",
        "synonyms": ("陪伴", "联动", "cep", "private_companion", "扩展", "integration"),
    },
    "cep.inherit_role_identity": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "自动继承陪伴角色人设与心境",
        "description_zh": "通过 role_identity.read / role_context.read 自动带入角色称呼与状态。",
        "value_type": "bool",
        "pinyin_full": "zi dong ji cheng pei ban jue se ren she xin jing",
        "pinyin_initials": "jc js rs xj",
        "synonyms": ("角色", "人设", "心境", "身份", "role", "identity", "persona"),
    },
    "cep.auto_generate_role_cover": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "自动调用角色一致画图生成专属封面",
        "description_zh": "通过 CEP media.image.generate 生成贴合角色穿搭与场景的专属封面。",
        "value_type": "bool",
        "pinyin_full": "zi dong sheng cheng jue se yi zhi zhuan shu feng mian hua tu",
        "pinyin_initials": "fm ht js",
        "synonyms": ("封面", "画图", "角色封面", "生图", "cover", "image", "illustration"),
    },
    "cep.cover_image_route": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "封面生图线路偏好",
        "description_zh": "auto 跟随陪伴默认顺序，也可指定具体线路如 online:hajimi-gpt26-flare 或 nai。",
        "value_type": "string",
        "pinyin_full": "feng mian sheng tu xian lu pian hao lu you",
        "pinyin_initials": "fm st xl ph ly",
        "synonyms": ("封面线路", "生图线路", "画图线路", "路由", "route", "cover_route", "hajimi", "nai", "starbridge", "auto"),
    },
    "cep.cover_failover_on_timeout": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "封面超时自动切备用线路",
        "description_zh": "首选线路超时未确认时跳过已超时线路并顺延尝试下一条不同备用线路。",
        "value_type": "bool",
        "pinyin_full": "feng mian chao shi zi dong qie huan bei yong xian lu rong zai",
        "pinyin_initials": "fm cs zd qh by xl rz",
        "synonyms": ("封面超时", "超时切换", "备用线路", "容灾", "failover", "timeout", "unconfirmed", "cover_failover"),
    },
    "cep.acquire_activity_lease": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "录制与共听期间挂起忙碌租约防打扰",
        "description_zh": "通过 activity_lease.manage 避免主动联系消息突然打断氛围。",
        "value_type": "bool",
        "pinyin_full": "mang lu zu yue fang da rao gong ting lu zhi",
        "pinyin_initials": "ml zy fdr gt",
        "synonyms": ("防打扰", "忙碌", "租约", "免打扰", "lease", "busy", "dnd"),
    },
    "cep.record_afterglow_on_complete": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "完成后写入温柔余韵衔接私聊",
        "description_zh": "通过 afterglow.record 让角色在私聊中自然延续哄睡后的温柔余韵。",
        "value_type": "bool",
        "pinyin_full": "xie ru wen rou yu yun xian jie si liao",
        "pinyin_initials": "yy xj sl",
        "synonyms": ("余韵", "私聊衔接", "回味", "afterglow", "memory"),
    },
    "cep.register_companion_panel": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "在陪伴小屋挂载快捷入口卡片",
        "description_zh": "通过 register_capability_panel 注册陪伴小屋快捷入口卡片，卸载即零残留。",
        "value_type": "bool",
        "pinyin_full": "pei ban xiao wu gua zai kuai jie ru kou ka pian mian ban",
        "pinyin_initials": "pbxw rk kp mb",
        "synonyms": ("陪伴小屋", "卡片", "面板", "入口", "panel", "card", "home"),
    },
    "cep.afterglow_tone_hint": {
        "section_title_zh": "陪伴体系联动 CEP v2.5",
        "title_zh": "余韵衔接语气提示词",
        "description_zh": "写入 CEP afterglow 时附带的温和氛围语气提示词。",
        "value_type": "string",
        "pinyin_full": "yu yun xian jie yu qi ti shi ci",
        "pinyin_initials": "yy yq tsc",
        "synonyms": ("余韵", "语气", "提示词", "afterglow", "tone", "prompt"),
    },
    # 9. ai_soundscape — AI 声景与素材库
    "ai_soundscape.t2a_enabled": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "启用 AI 声景现做（Text-to-Audio）",
        "description_zh": "开启后允许工坊与 LLM 导演按场景实时生成定制环境底床与触发音并 SHA-256 缓存。",
        "value_type": "bool",
        "pinyin_full": "qi yong ai sheng jing xian zuo t2a wen sheng yin xiao",
        "pinyin_initials": "qy ai sj xz t2a",
        "synonyms": ("ai声景", "t2a", "音效生成", "文生音效", "302", "elevenlabs", "stability", "ai"),
    },
    "ai_soundscape.t2a_provider": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "首选 AI 声景生成引擎",
        "description_zh": "支持 302.ai（ElevenLabs v2 / Stable Audio 47s）、ElevenLabs、Stability、fal.ai 与自定义 HTTP。",
        "value_type": "string",
        "pinyin_full": "shou xuan ai sheng jing sheng cheng yin qing ti gong shang 302",
        "pinyin_initials": "sx ai sj yq t2a 302",
        "synonyms": ("302", "302.ai", "elevenlabs", "stable_audio", "stability", "fal", "custom_http", "引擎", "提供商", "t2a"),
    },
    "ai_soundscape.t2a_fallback_provider": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "备用 AI 声景容灾引擎（可选）",
        "description_zh": "首选 T2A 失败或触发安全拦截时自动切换的备用引擎。",
        "value_type": "string",
        "pinyin_full": "bei yong ai sheng jing rong zai yin qing",
        "pinyin_initials": "by ai sj rz yq",
        "synonyms": ("备用", "容灾", "fallback", "302", "stable_audio", "t2a"),
    },
    "ai_soundscape.t2a_api_key": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "AI 声景 API 密钥（安全脱敏）",
        "description_zh": "采用 4 态安全脱敏保护，留空不覆盖、不回传明文，支持一键清除。",
        "value_type": "string",
        "pinyin_full": "ai sheng jing api mi yao t2a key 302",
        "pinyin_initials": "ai sj my key t2a",
        "synonyms": ("密钥", "key", "api_key", "token", "302", "miyao", "secret", "elevenlabs", "t2a"),
    },
    "ai_soundscape.t2a_base_url": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "自定义 T2A 接口 Base URL（留空使用预设默认）",
        "description_zh": "填写自定义 HTTPS 中转地址或本地自托管 T2A 接口地址。",
        "value_type": "string",
        "pinyin_full": "zi ding yi jie kou di zhi zhong zhuan base url 302",
        "pinyin_initials": "zdy jk dz zz url",
        "synonyms": ("接口", "地址", "中转", "代理", "base_url", "endpoint", "302", "relay", "custom_http"),
    },
    "ai_soundscape.t2a_auth_header_mode": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "T2A 鉴权请求头模式",
        "description_zh": "自动或手动选择 Bearer / xi-api-key / fal_key 鉴权头。",
        "value_type": "string",
        "pinyin_full": "jian quan qing qiu tou mo shi auth header bearer",
        "pinyin_initials": "jq qqt ms auth",
        "synonyms": ("鉴权", "请求头", "auth", "bearer", "xi-api-key", "fal_key", "header"),
    },
    "ai_soundscape.t2a_model_id": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "T2A 模型 ID",
        "description_zh": "默认 eleven_text_to_sound_v2，支持原生无缝循环生成。",
        "value_type": "string",
        "pinyin_full": "ai sheng jing mo xing model id",
        "pinyin_initials": "ai sj mx id",
        "synonyms": ("模型", "model", "eleven_text_to_sound_v2", "stable-audio", "t2a"),
    },
    "ai_soundscape.t2a_prompt_influence": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "T2A 提示词贴合强度",
        "description_zh": "控制 AI 生成音频遵循提示词细节的强度（0.00–1.00）。",
        "value_type": "float",
        "pinyin_full": "ti shi ci tie he qiang du prompt influence",
        "pinyin_initials": "tsc th qd",
        "synonyms": ("提示词", "贴合度", "权重", "prompt_influence", "influence", "t2a"),
    },
    "ai_soundscape.t2a_default_loop_sec": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "AI 声景默认单段生成时长（秒）",
        "description_zh": "AI 现做环境底床默认生成长度（5–190 秒），超长作品自动无缝循环。",
        "value_type": "float",
        "pinyin_full": "ai sheng jing mo ren xun huan sheng cheng shi chang",
        "pinyin_initials": "ai sj xh sc",
        "synonyms": ("循环时长", "生成时长", "loop", "duration", "t2a"),
    },
    "ai_soundscape.t2a_timeout_sec": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "AI 声景生成请求超时（秒）",
        "description_zh": "T2A 远程音频生成接口的超时上限（10–300 秒）。",
        "value_type": "float",
        "pinyin_full": "ai sheng jing qing qiu chao shi timeout",
        "pinyin_initials": "ai sj cs timeout",
        "synonyms": ("超时", "timeout", "t2a"),
    },
    "ai_soundscape.freesound_api_key": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "Freesound CC0 API 密钥（可选，安全脱敏）",
        "description_zh": "选填 Freesound API v2 Token 以在线检索并缓存 CC0 192 kbps 真实录音素材。",
        "value_type": "string",
        "pinyin_full": "freesound cc0 api mi yao zai xian sou suo su cai",
        "pinyin_initials": "fs cc0 my sc",
        "synonyms": ("freesound", "cc0", "密钥", "miyao", "key", "token", "在线搜", "素材"),
    },
    "ai_soundscape.max_asset_upload_mb": {
        "section_title_zh": "AI 声景与素材库",
        "title_zh": "自定义音频素材单文件上传上限（MB）",
        "description_zh": "限制在声源库上传本地 KU100 双耳触发音或长段 48kHz 无损录音的单文件体积（5–500 MB，默认 100 MB）。",
        "value_type": "int",
        "pinyin_full": "zi ding yi yin pin su cai shang chuan shang xian da xiao",
        "pinyin_initials": "zdy sc sx dx mb",
        "synonyms": ("上传", "素材", "采耳", "ku100", "文件大小", "upload", "limit", "mb", "caier"),
    },
}

_PRESET_PINYIN: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "sleep_whisper": (
        "er pan hong shui shui mian qing yu",
        "ephs sm qy",
        ("哄睡", "耳畔", "睡眠", "助眠", "失眠", "sleep", "whisper"),
    ),
    "rainy_fireplace": (
        "yu ye bi lu xia yu nuan lu chai huo",
        "yybl xy nl ch",
        ("雨夜", "壁炉", "下雨", "烤火", "柴火", "rain", "fireplace"),
    ),
    "heartbeat_hug": (
        "tie xiong xin tiao yong bao an fu",
        "txxt yb af",
        ("心跳", "贴胸", "拥抱", "安抚", "heartbeat", "hug"),
    ),
    "morning_soft": (
        "qing yu zao an chen guang huan xing",
        "qyza cg hx",
        ("早安", "清晨", "起床", "叫醒", "morning", "wake"),
    ),
}

_WEBUI_PANELS: tuple[CatalogEntry, ...] = (
    CatalogEntry(
        id="panel:gallery",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-gallery",
        title_zh="作品画廊与断点续传队列",
        description_zh="查看历史成品、在线播放双耳音视频、下载 .md 剧本、恢复断点或推送到聊天。",
        english_key="gallery",
        pinyin_full="zuo pin hua lang li shi dui lie duan dian xu chuan",
        pinyin_initials="zp hl ls dl",
        synonyms=("画廊", "作品库", "历史", "队列", "下载", "gallery", "jobs", "history"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:studio",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-studio",
        title_zh="快捷创作与双语分镜编导台",
        description_zh="选择精选预设与保存配方、编排双语分镜、气声标签与定点 3D 触发音并启动异步渲染。",
        english_key="studio",
        pinyin_full="kuai jie chuang zuo gong fang shuang yu fen jing bian ji qi",
        pinyin_initials="kjcz gf syfj bjq",
        synonyms=("创作", "工坊", "分镜", "剧本", "新建", "配方", "studio", "storyboard", "create", "home"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:spatial",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-spatial",
        title_zh="3D 实时双耳听觉舞台与声景混音",
        description_zh="WebAudio HRTF 零延迟实时 3D 耳机试听、仰角/距离拖拽、恒定 M/S 频谱让位与房间早期反射调试。",
        english_key="spatial",
        pinyin_full="shuang er sheng jing hun yin tai shi shi shi ting wu tai",
        pinyin_initials="sj hyt st wt sesj",
        synonyms=("双耳", "3D", "混音台", "声景", "试听", "雨声", "心跳", "spatial", "soundscape", "mixer", "hrtf", "preview"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:assets",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-assets",
        title_zh="声源与触发音库（KU100 / CC0 / AI 现做）",
        description_zh="管理自定义 KU100 双耳触发音（采耳/擦音/耳舔/口腔音）、下载 CC0 真实录音与 .sofa 头模、AI 声景现做与 Freesound 在线搜。",
        english_key="assets",
        pinyin_full="sheng yuan chu fa yin su cai ku cai er ca yin ku100 cc0",
        pinyin_initials="sy cfy sck ce cy",
        synonyms=("声源库", "素材库", "触发音", "采耳", "擦音", "耳舔", "口腔音", "上传", "ai现做", "freesound", "assets", "library", "caier", "ku100"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:settings",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-settings",
        title_zh="全量参数设置与全局模糊搜索",
        description_zh="集中管理 9 大分区全部 101 项参数与 4 态脱敏安全密钥胶囊。",
        english_key="settings",
        pinyin_full="quan liang can shu she zhi sou suo mi yao",
        pinyin_initials="cs sz ss my",
        synonyms=("设置", "配置", "参数", "搜索", "密钥", "settings", "config"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:linkage",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-linkage",
        title_zh="陪伴体系 CEP v2.5 联动状态",
        description_zh="查看当前是否连接「我会永远陪着你」内核以及角色身份、画图封面、忙碌租约与余韵状态。",
        english_key="linkage",
        pinyin_full="pei ban ti xi lian dong zhuang tai cep",
        pinyin_initials="pb ld zt cep",
        synonyms=("陪伴", "联动", "状态", "cep", "companion", "status", "linkage"),
        value_type="panel",
    ),
    CatalogEntry(
        id="panel:presets",
        kind="panel",
        section_id="panels",
        section_title_zh="工坊导航",
        anchor="panel-presets",
        title_zh="精选声学场景预设与我的配方",
        description_zh="一键载入四大官方声学预设或管理/导入导出个人定制 ASMR 配方。",
        english_key="presets",
        pinyin_full="jing xuan sheng xue chang jing yu she wo de pei fang",
        pinyin_initials="jx ys pf",
        synonyms=("预设", "配方", "模板", "场景", "presets", "recipes"),
        value_type="panel",
    ),
)


def default_schema_path() -> Path:
    """Resolve repository root _conf_schema.json relative to this module."""
    return Path(__file__).resolve().parents[2] / "_conf_schema.json"


def load_schema_dict(schema_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(schema_path) if schema_path is not None else default_schema_path()
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def flatten_schema_leaf_keys(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Flatten grouped _conf_schema.json into dotted section.key -> leaf spec."""
    flat: dict[str, dict[str, Any]] = {}
    for section_id, section_obj in schema.items():
        if not isinstance(section_obj, dict):
            continue
        if section_obj.get("type") == "object" and isinstance(section_obj.get("items"), dict):
            sec_title = str(section_obj.get("description", section_id))
            for key, item in section_obj["items"].items():
                if not isinstance(item, dict):
                    continue
                dotted = f"{section_id}.{key}"
                flat[dotted] = {
                    "section_id": section_id,
                    "section_title_zh": sec_title,
                    "english_key": key,
                    "spec": item,
                }
        else:
            flat[section_id] = {
                "section_id": "root",
                "section_title_zh": "通用",
                "english_key": section_id,
                "spec": section_obj,
            }
    return flat


_DEFAULT_CATALOG_CACHE: tuple[CatalogEntry, ...] | None = None


def build_config_catalog(
    schema: dict[str, Any] | None = None,
) -> tuple[CatalogEntry, ...]:
    """Build complete SSOT catalog merging _conf_schema.json + presets + panels."""
    global _DEFAULT_CATALOG_CACHE
    if schema is None and _DEFAULT_CATALOG_CACHE is not None:
        return _DEFAULT_CATALOG_CACHE

    schema_data = schema
    if schema_data is None:
        sp = default_schema_path()
        if sp.is_file():
            schema_data = load_schema_dict(sp)

    flat_schema = flatten_schema_leaf_keys(schema_data) if schema_data else {}
    entries: list[CatalogEntry] = []

    # 1. All setting entries in schema order (or enrichment order if schema omitted)
    ordered_keys = list(flat_schema.keys()) if flat_schema else list(_SETTING_ENRICHMENT.keys())
    for dotted in ordered_keys:
        meta = _SETTING_ENRICHMENT.get(dotted)
        leaf = flat_schema.get(dotted)
        if leaf is not None:
            spec = leaf["spec"]
            section_id = leaf["section_id"]
            section_title_zh = leaf["section_title_zh"]
            english_key = leaf["english_key"]
            title_zh = str(spec.get("description", dotted))
            desc_zh = str(spec.get("hint", ""))
            value_type = str(spec.get("type", "string"))
            default_val = spec.get("default")
            slider = spec.get("slider") if isinstance(spec.get("slider"), dict) else None
            options = tuple(spec.get("options") or ())
        else:
            section_id, _, english_key = dotted.partition(".")
            section_title_zh = meta["section_title_zh"] if meta else section_id
            title_zh = meta["title_zh"] if meta else dotted
            desc_zh = meta["description_zh"] if meta else ""
            value_type = meta["value_type"] if meta else "string"
            default_val = None
            slider = None
            options = ()

        entries.append(
            CatalogEntry(
                id=dotted,
                kind="setting",
                section_id=section_id,
                section_title_zh=section_title_zh,
                anchor=f"setting-{dotted.replace('.', '-')}",
                title_zh=title_zh,
                description_zh=desc_zh,
                english_key=english_key,
                pinyin_full=meta["pinyin_full"] if meta else english_key.replace("_", " "),
                pinyin_initials=meta["pinyin_initials"] if meta else "",
                synonyms=tuple(meta["synonyms"]) if meta else (),
                value_type=value_type,
                default=default_val,
                slider=slider,
                options=options,
            )
        )

    # 2. All curated presets
    for preset_id, preset in BUILTIN_PRESETS.items():
        py_full, py_init, syns = _PRESET_PINYIN.get(
            preset_id, (preset.name_en.lower(), "", (preset_id,))
        )
        entries.append(
            CatalogEntry(
                id=f"preset:{preset_id}",
                kind="preset",
                section_id="presets",
                section_title_zh="精选预设",
                anchor=f"preset-{preset_id}",
                title_zh=f"预设：{preset.name_zh} ({preset.name_en})",
                description_zh=f"{preset.tagline_zh} — {preset.description_zh}",
                english_key=preset_id,
                pinyin_full=py_full,
                pinyin_initials=py_init,
                synonyms=syns,
                value_type="preset",
                default=preset_id,
            )
        )

    # 3. All WebUI panels
    entries.extend(_WEBUI_PANELS)
    result = tuple(entries)
    if schema is None:
        _DEFAULT_CATALOG_CACHE = result
    return result


def verify_schema_catalog_parity(
    schema_path_or_dict: str | Path | dict[str, Any] | None = None,
    catalog: Iterable[CatalogEntry] | None = None,
) -> ParityReport:
    """Verify 100% bidirectional parity between _conf_schema.json and catalog SSOT."""
    if isinstance(schema_path_or_dict, dict):
        schema_data = schema_path_or_dict
    else:
        schema_data = load_schema_dict(schema_path_or_dict)

    flat = flatten_schema_leaf_keys(schema_data)
    schema_keys = set(flat.keys())

    # Check enrichment coverage directly (so catalog isn't just auto-copying missing entries)
    enrichment_keys = set(_SETTING_ENRICHMENT.keys())
    entries = tuple(catalog) if catalog is not None else build_config_catalog(schema_data)
    setting_entries = {e.id: e for e in entries if e.kind == "setting"}

    missing = sorted((schema_keys - enrichment_keys) | (schema_keys - set(setting_entries)))
    extra = sorted((enrichment_keys - schema_keys) | (set(setting_entries) - schema_keys))

    type_mismatches: list[str] = []
    section_mismatches: list[str] = []
    for key in sorted(schema_keys & enrichment_keys & set(setting_entries)):
        expected_type = str(flat[key]["spec"].get("type", ""))
        enrich_type = str(_SETTING_ENRICHMENT[key].get("value_type", ""))
        entry = setting_entries[key]
        if expected_type != enrich_type or expected_type != entry.value_type:
            type_mismatches.append(
                f"{key}: schema={expected_type} enrich={enrich_type} entry={entry.value_type}"
            )
        if flat[key]["section_id"] != entry.section_id:
            section_mismatches.append(
                f"{key}: schema={flat[key]['section_id']} entry={entry.section_id}"
            )

    ok = not missing and not extra and not type_mismatches and not section_mismatches
    return ParityReport(
        ok=ok,
        schema_count=len(schema_keys),
        catalog_setting_count=len(setting_entries),
        missing_in_catalog=tuple(missing),
        extra_in_catalog=tuple(extra),
        type_mismatches=tuple(type_mismatches),
        section_mismatches=tuple(section_mismatches),
    )


def _is_subsequence(needle: str, haystack: str) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _score_token_against_entry(token: str, entry: CatalogEntry) -> tuple[float, list[str]]:
    """Score a single normalized query token against one catalog entry."""
    t = token.lower()
    t_compact = t.replace("_", "").replace("-", "").replace(" ", "")
    if not t_compact:
        return 0.0, []

    best = 0.0
    matched: list[str] = []

    id_low = entry.id.lower()
    ek_low = entry.english_key.lower()
    title_low = entry.title_zh.lower()
    desc_low = entry.description_zh.lower()
    sec_low = entry.section_title_zh.lower()
    py_full = entry.pinyin_full.lower()
    py_full_compact = py_full.replace(" ", "")
    py_init_tokens = entry.pinyin_initials.lower().split()
    py_init_compact = "".join(py_init_tokens)

    # 1. Exact key or title hit
    if t in (id_low, ek_low, title_low):
        best = max(best, 1000.0)
        matched.append("exact")
    elif t_compact in (ek_low.replace("_", ""), id_low.replace(".", "").replace("_", "")):
        best = max(best, 920.0)
        matched.append("key")

    # 2. Title Chinese substring / prefix
    if t in title_low:
        score = 860.0 if title_low.startswith(t) else 760.0
        best = max(best, score)
        matched.append("title_zh")

    # 3. English key substring
    if t in ek_low or t in id_low:
        score = 790.0 if ek_low.startswith(t) else 680.0
        best = max(best, score)
        matched.append("english_key")

    # 4. Pinyin initials & full Pinyin (handles both "shuang er" and "shuanger", and "se"/"zm"/"xt"/"fm")
    if t_compact in py_init_tokens:
        best = max(best, 780.0)
        matched.append("pinyin_initials")
    elif any(tok.startswith(t_compact) for tok in py_init_tokens if tok):
        best = max(best, 690.0)
        matched.append("pinyin_initials")
    elif len(t_compact) >= 2 and t_compact in py_init_compact:
        best = max(best, 620.0)
        matched.append("pinyin_initials")

    if t in py_full or (len(t_compact) >= 3 and t_compact in py_full_compact):
        score = 740.0 if py_full_compact.startswith(t_compact) else 660.0
        best = max(best, score)
        matched.append("pinyin_full")

    # 5. Synonyms
    for syn in entry.synonyms:
        s_low = syn.lower()
        if t == s_low:
            best = max(best, 840.0)
            matched.append("synonym")
            break
        if t in s_low or (len(s_low) >= 2 and s_low in t):
            best = max(best, 640.0)
            matched.append("synonym")

    # 6. Section title & description
    if t in sec_low:
        best = max(best, 440.0)
        matched.append("section")
    if t in desc_low:
        best = max(best, 380.0)
        matched.append("description")

    # 7. Gentle fuzzy subsequence fallback for ASCII typos / abbreviations (len >= 3)
    if best == 0.0 and len(t_compact) >= 3 and t_compact.isascii():
        if _is_subsequence(t_compact, ek_low.replace("_", "")):
            best = 260.0
            matched.append("fuzzy_key")
        elif _is_subsequence(t_compact, py_full_compact):
            best = 220.0
            matched.append("fuzzy_pinyin")

    return best, matched


def search_catalog(
    query: str,
    *,
    limit: int = 20,
    kind: str | None = None,
    catalog: Iterable[CatalogEntry] | None = None,
) -> list[SearchResult]:
    """Search config settings, presets, and WebUI panels by Chinese/Pinyin/English."""
    entries = tuple(catalog) if catalog is not None else build_config_catalog()
    q = str(query or "").strip()
    if kind:
        entries = tuple(e for e in entries if e.kind == kind)

    if not q:
        return [
            SearchResult(entry=e, score=100.0, matched_fields=("all",))
            for e in entries[: max(1, int(limit))]
        ]

    tokens = [tok for tok in q.lower().split() if tok]
    full_compact = q.lower().replace(" ", "")
    results: list[SearchResult] = []

    for entry in entries:
        token_scores: list[float] = []
        matched_all: list[str] = []
        for tok in tokens:
            sc, fields = _score_token_against_entry(tok, entry)
            if sc > 0.0:
                token_scores.append(sc)
                matched_all.extend(fields)

        # Also score full concatenated query (e.g. "shuang er" -> "shuanger")
        if len(tokens) > 1:
            sc_full, fields_full = _score_token_against_entry(full_compact, entry)
            if sc_full > 0.0:
                token_scores.append(sc_full * 1.15)
                matched_all.extend(fields_full)

        if not token_scores:
            continue

        # Reward multi-token queries where ALL tokens matched
        matched_ratio = min(1.0, len(token_scores) / float(len(tokens)))
        total_score = sum(token_scores) * (0.65 + 0.35 * matched_ratio)
        if matched_ratio >= 1.0 and len(tokens) > 1:
            total_score += 200.0

        unique_fields = tuple(dict.fromkeys(matched_all))
        results.append(
            SearchResult(entry=entry, score=total_score, matched_fields=unique_fields)
        )

    results.sort(key=lambda item: (-item.score, item.entry.id))
    return results[: max(1, int(limit))]


def export_search_catalog_payload(
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export JSON-serializable SSOT payload for GET /api/search-catalog."""
    entries = build_config_catalog(schema)
    sections: dict[str, str] = {}
    for entry in entries:
        sections.setdefault(entry.section_id, entry.section_title_zh)
    return {
        "version": "2.0",
        "total": len(entries),
        "sections": [
            {"id": sid, "title_zh": title} for sid, title in sections.items()
        ],
        "entries": [entry.to_dict() for entry in entries],
    }


__all__ = [
    "CatalogEntry",
    "ParityReport",
    "SearchResult",
    "build_config_catalog",
    "default_schema_path",
    "export_search_catalog_payload",
    "flatten_schema_leaf_keys",
    "load_schema_dict",
    "search_catalog",
    "verify_schema_catalog_parity",
]
