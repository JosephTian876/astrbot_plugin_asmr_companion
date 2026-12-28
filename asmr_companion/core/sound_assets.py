"""Pure-domain local, user-imported, CC0, AI-cached, and SOFA sound library manager.

Manages `workspace/sound_library/` (`custom/`, `cc0_cache/`, `ai_cache/`,
`freesound_cache/`, `hrtf_cache/`), optional bundled CC0 starter stems
(`asmr_companion/assets/cc0_starter/`), and the curated CC0 & SOFA manifest
(`asmr_companion/assets/cc0_soundscapes_manifest.json`).

Features:
- Bilingual Chinese / English / Pinyin / initials semantic search with
  tier-aware priority ranking (local custom > bundled/cached CC0/Freesound >
  cached AI T2A > downloadable CC0 manifest entries).
- Spatial mode protection (`passthrough_binaural`, `hrtf_mono`, `stereo_bed`)
  plus `default_mirror_ears` so real KU100 binaural recordings are NEVER
  mono-downmixed or double-HRTF processed.
- Strict path-containment, UNC path rejection, audio/SOFA magic-byte validation,
  max upload/download size guards, and SSRF-safe 1-click manifest downloader.

Pure domain module: zero AstrBot imports, zero logging/print, zero blocking I/O
inside `async def` (all disk/archive ops delegated via `asyncio.to_thread`).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

import aiohttp

from .job_store import write_bytes_atomic_sync, write_json_atomic_sync
from .t2a_providers import safe_http_get_bytes
from .video_renderer import is_unc_path

SOUND_CATEGORIES: tuple[str, ...] = (
    "ambience",
    "ear_cleaning",
    "ear_brushing",
    "ear_licking",
    "mouth_sounds",
    "breath",
    "heartbeat",
    "fabric",
    "foley",
    "other",
)

SPATIAL_MODES: tuple[str, ...] = (
    "stereo_bed",
    "hrtf_mono",
    "passthrough_binaural",
)

LIBRARY_SUBDIRS: tuple[str, ...] = (
    "custom",
    "cc0_cache",
    "ai_cache",
    "freesound_cache",
    "hrtf_cache",
)

ALLOWED_AUDIO_EXTS: frozenset[str] = frozenset({".wav", ".flac", ".mp3", ".ogg", ".m4a"})
ALLOWED_HRTF_EXTS: frozenset[str] = frozenset({".sofa"})

DEFAULT_MAX_IMPORT_BYTES = 100 * 1024 * 1024  # 100 MiB
DEFAULT_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MiB (covers 38 MB SADIE II ZIP)

_HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"

_ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"
DEFAULT_ASSETS_DIR = _ASSETS_DIR
DEFAULT_MANIFEST_PATH = _ASSETS_DIR / "cc0_soundscapes_manifest.json"
DEFAULT_STARTER_DIR = _ASSETS_DIR / "cc0_starter"
DEFAULT_TACTILE_STARTER_DIR = _ASSETS_DIR / "tactile_starter"

_BINAURAL_PASSTHROUGH_KEYWORDS: tuple[str, ...] = (
    "ku100",
    "ku-100",
    "ku_100",
    "3dio",
    "binaural",
    "dummyhead",
    "dummy_head",
    "dummy-head",
    "双耳",
    "人头麦",
    "人头录音",
    "采耳",
    "掏耳",
    "耳舔",
    "舔耳",
    "擦音",
    "揉耳",
    "耳部按摩",
    "耳边",
    "口腔音",
    "ear_cleaning",
    "ear-cleaning",
    "ear_licking",
    "ear-licking",
    "ear_brushing",
    "ear-brushing",
    "ear_massage",
    "mouth_sounds",
    "mouth-sounds",
)

_STEREO_BED_KEYWORDS: tuple[str, ...] = (
    "rain",
    "thunder",
    "storm",
    "fireplace",
    "campfire",
    "fire",
    "wind",
    "snow",
    "winter",
    "blizzard",
    "stream",
    "river",
    "ocean",
    "waves",
    "forest",
    "night",
    "cafe",
    "ambience",
    "ambient",
    "room_tone",
    "piano",
    "雨",
    "壁炉",
    "柴火",
    "风",
    "雪",
    "溪流",
    "海浪",
    "森林",
    "环境",
    "钢琴",
)

# Bilingual semantic expansion clusters: Chinese / English / Pinyin / initials
_SEMANTIC_CLUSTERS: tuple[dict[str, Any], ...] = (
    {
        "category": "ear_cleaning",
        "terms": (
            "采耳",
            "掏耳",
            "羽毛",
            "鹅毛",
            "耳勺",
            "竹耳勺",
            "棉签",
            "耳道",
            "ear_cleaning",
            "ear cleaning",
            "earpick",
            "ear pick",
            "feather",
            "cotton swab",
            "q-tip",
            "caier",
            "taoer",
            "yumao",
            "ershao",
            "mianqian",
            "ce",
            "te",
            "ym",
            "es",
        ),
    },
    {
        "category": "ear_brushing",
        "terms": (
            "擦音",
            "揉耳",
            "轻抚",
            "刷耳",
            "化妆刷",
            "毛刷",
            "耳部按摩",
            "抚摸",
            "ear_brushing",
            "ear brushing",
            "brushing",
            "brush",
            "rubbing",
            "massage",
            "fluffy",
            "cayin",
            "rouer",
            "qingfu",
            "shuaer",
            "cy",
            "re",
            "qf",
        ),
    },
    {
        "category": "ear_licking",
        "terms": (
            "耳舔",
            "舔耳",
            "湿润",
            "ear_licking",
            "ear licking",
            "licking",
            "lick",
            "ertian",
            "tianer",
            "et",
        ),
    },
    {
        "category": "mouth_sounds",
        "terms": (
            "口腔音",
            "唇齿",
            "亲吻",
            "轻吻",
            "嗒嘴",
            "口水音",
            "mouth_sounds",
            "mouth sounds",
            "mouth",
            "kiss",
            "kissing",
            "tongue",
            "kouqiangyin",
            "kouqiang",
            "kqy",
            "kq",
        ),
    },
    {
        "category": "breath",
        "terms": (
            "吐息",
            "呼吸",
            "叹息",
            "喘息",
            "气声",
            "吹气",
            "耳边呼吸",
            "breath",
            "breathing",
            "exhale",
            "inhale",
            "sigh",
            "whisper",
            "tuxi",
            "huxi",
            "tanxi",
            "qisheng",
            "tx",
            "hx",
        ),
    },
    {
        "category": "heartbeat",
        "terms": (
            "心音",
            "心跳",
            "胸口",
            "拥抱心跳",
            "脉搏",
            "heartbeat",
            "heart",
            "heart beat",
            "pulse",
            "chest",
            "xinyin",
            "xintiao",
            "xy",
            "xt",
        ),
    },
    {
        "category": "fabric",
        "terms": (
            "衣料",
            "棉被",
            "被窝",
            "毯子",
            "衣服",
            "摩擦",
            "枕头",
            "布料",
            "fabric",
            "cloth",
            "blanket",
            "rustle",
            "rustling",
            "sheet",
            "pillow",
            "yiliao",
            "mianbei",
            "beiwo",
            "buliao",
            "yl",
            "mb",
            "bw",
        ),
    },
    {
        "category": "foley",
        "terms": (
            "拟音",
            "翻书",
            "书页",
            "纸张",
            "茶杯",
            "倒水",
            "水声",
            "溪流",
            "钢琴",
            "敲击",
            "木头",
            "钟表",
            "foley",
            "book",
            "bookflip",
            "page",
            "page_turn",
            "paper",
            "teacup",
            "water",
            "stream",
            "piano",
            "upright",
            "tapping",
            "niyin",
            "fanshu",
            "shuye",
            "chabei",
            "shuisheng",
            "gangqin",
            "fs",
            "ny",
            "gq",
        ),
    },
    {
        "category": "ambience",
        "terms": (
            "环境",
            "白噪音",
            "雨",
            "下雨",
            "雨声",
            "细雨",
            "雷雨",
            "雨滴",
            "壁炉",
            "柴火",
            "炉火",
            "篝火",
            "噼啪",
            "风",
            "下雪",
            "风雪",
            "冬风",
            "寒风",
            "暴雪",
            "夜晚",
            "森林",
            "海浪",
            "rain",
            "rainy",
            "raindrops",
            "thunder",
            "storm",
            "fireplace",
            "campfire",
            "fire",
            "crackle",
            "crackling",
            "wind",
            "snow",
            "winter",
            "blizzard",
            "ambience",
            "ambient",
            "nature",
            "yusheng",
            "xiayu",
            "yu",
            "bilu",
            "chaihuo",
            "xiaxue",
            "fengxue",
            "feng",
            "xue",
            "ys",
            "bl",
            "xx",
            "fx",
        ),
    },
)

# Narrower concept sub-clusters for cross-lingual matching (e.g. 下雪 <-> wind/snow)
_CONCEPT_SYNONYMS: tuple[tuple[str, ...], ...] = (
    ("雨", "下雨", "雨声", "细雨", "雷雨", "雨滴", "rain", "raindrops", "thunder", "storm", "yusheng", "xiayu", "yu"),
    ("壁炉", "柴火", "炉火", "篝火", "噼啪", "火", "fireplace", "campfire", "fire", "crackle", "crackling", "bilu", "chaihuo", "bl"),
    ("下雪", "风雪", "雪", "风", "冬风", "寒风", "暴风雪", "wind", "snow", "winter", "blizzard", "cold", "xiaxue", "fengxue", "feng", "xx", "fx"),
    ("翻书", "书页", "书本", "纸张", "book", "bookflip", "page", "pages", "paper", "fanshu", "shuye", "fs"),
    ("衣料", "棉被", "被窝", "布料", "毯子", "摩擦", "fabric", "cloth", "blanket", "rustle", "yiliao", "mianbei", "beiwo", "bw", "yl"),
    ("溪流", "水声", "流水", "河水", "倒水", "茶杯", "water", "stream", "river", "flow", "splash", "shuisheng", "xiliu"),
    ("钢琴", "冬日钢琴", "钢琴声", "琴音", "piano", "upright", "winter_piano", "kawai", "gangqin", "gq"),
    ("采耳", "掏耳", "羽毛", "鹅毛", "耳勺", "棉签", "ear_cleaning", "feather", "earpick", "cotton_swab", "caier", "ce"),
    ("擦音", "揉耳", "轻抚", "刷耳", "化妆刷", "ear_brushing", "brushing", "rubbing", "brush", "massage", "cayin", "cy"),
    ("耳舔", "舔耳", "ear_licking", "licking", "ertian", "et"),
    ("口腔音", "唇齿", "亲吻", "轻吻", "mouth_sounds", "mouth", "kiss", "kouqiangyin", "kqy"),
    ("吐息", "呼吸", "叹息", "喘息", "气声", "breath", "breathing", "exhale", "sigh", "tuxi", "huxi", "tx"),
    ("心音", "心跳", "胸口", "脉搏", "heartbeat", "heart", "pulse", "xinyin", "xintiao", "xy", "xt"),
)

_FORBIDDEN_LICENSE_TOKENS: tuple[str, ...] = (
    "pixabay",
    "moodist",
    "gpl",
    "agpl",
    "lgpl",
    "bbc",
    "remarc",
    "sonniss",
    "esc-50",
    "esc50",
    "cc-by-nc",
    "cc by-nc",
    "by-nc",
    "non-commercial",
    "noncommercial",
    "proprietary",
    "all rights reserved",
)

_ALLOWED_AUDIO_LICENSES: frozenset[str] = frozenset(
    {
        "cc0-1.0",
        "cc0",
        "public-domain",
        "public domain",
        "pd",
        "ai-generated-tactile-pack",
    }
)
_ALLOWED_HRTF_LICENSES: frozenset[str] = frozenset(
    {
        "apache-2.0",
        "mit",
        "mit-permissive",
        "mit media lab permissive",
        "public-domain",
        "public domain",
        "cc0-1.0",
        "cc0",
    }
)

_SOURCE_PRIORITY_BONUS: dict[str, float] = {
    "custom": 80.0,
    "cc0_starter": 24.0,
    "tactile_starter": 24.0,
    "cc0_cache": 22.0,
    "freesound_cache": 20.0,
    "ai_cache": 12.0,
    "cc0_manifest": 4.0,
}

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+")


def validate_audio_magic_bytes(data: bytes, expected_ext: str = "") -> str:
    """Validate audio header magic bytes and return normalized extension (e.g. '.wav')."""
    if not data or len(data) < 12:
        raise ValueError("音频文件为空或字节数过少，无法校验格式")
    head = data[:16]
    detected = ""
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        detected = ".wav"
    elif head[:4] == b"fLaC":
        detected = ".flac"
    elif head[:4] == b"OggS":
        detected = ".ogg"
    elif head[:3] == b"ID3" or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        detected = ".mp3"
    elif head[4:8] == b"ftyp":
        detected = ".m4a"
    else:
        raise ValueError("文件内容未通过音频魔数校验（仅支持 WAV/FLAC/OGG/MP3/M4A）")

    if expected_ext:
        norm = f".{expected_ext.lower().lstrip('.')}"
        if norm not in ALLOWED_AUDIO_EXTS:
            raise ValueError(f"不支持的音频扩展名: {expected_ext!r}")
    return detected


def validate_sofa_magic_bytes(data: bytes) -> bool:
    """Verify bytes start with the HDF5/NetCDF-4 SOFA signature."""
    return len(data) >= 8 and data[:8] == _HDF5_MAGIC


def detect_spatial_mode(
    filename: str = "",
    *,
    category: str = "",
    tags: Iterable[str] = (),
    title: str = "",
    channels: int | None = None,
) -> str:
    """Auto-detect safe spatial routing mode to protect real KU100 binaural recordings.

    Returns:
    - ``"passthrough_binaural"`` when name/tags/category indicate KU100/binaural/
      ear-cleaning/ear-licking/ear-brushing/mouth-sounds (unless explicitly mono).
    - ``"stereo_bed"`` for ambient environmental beds.
    - ``"hrtf_mono"`` for mono point-source triggers/foley.
    """
    haystack = " ".join(
        [
            str(filename or ""),
            str(title or ""),
            str(category or ""),
            " ".join(str(t or "") for t in tags),
        ]
    ).lower()

    if channels == 1:
        return "hrtf_mono"

    cat_lower = str(category or "").strip().lower()
    if cat_lower in ("ear_cleaning", "ear_brushing", "ear_licking", "mouth_sounds"):
        return "passthrough_binaural"

    if any(kw in haystack for kw in _BINAURAL_PASSTHROUGH_KEYWORDS):
        return "passthrough_binaural"

    if cat_lower == "ambience" or any(kw in haystack for kw in _STEREO_BED_KEYWORDS):
        return "stereo_bed"

    return "hrtf_mono"


def infer_category_from_text(text: str) -> str:
    """Infer best ASMR trigger category from filename/title/tags."""
    lowered = str(text or "").lower()
    if not lowered.strip():
        return "other"
    for cluster in _SEMANTIC_CLUSTERS:
        for term in cluster["terms"]:
            if len(term) <= 2 and term.isascii():
                # Avoid noisy 2-char ASCII initial false positives during filename inference
                continue
            if term in lowered:
                return str(cluster["category"])
    return "other"


def ensure_path_inside(base_dir: Path, target_path: Path) -> Path:
    """Resolve and strictly enforce that target_path stays inside base_dir."""
    raw = str(target_path)
    if "\x00" in raw or is_unc_path(raw):
        raise ValueError("路径包含非法 UNC 网络共享或控制字符")
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise ValueError(
            f"路径越界拒绝：{target_path.name!r} 不允许超出素材库目录"
        ) from exc
    return resolved_target


def sanitize_asset_filename(name: str, default_ext: str = ".wav") -> str:
    """Sanitize a user-provided filename to a safe basename (zero traversal)."""
    raw = str(name or "").strip().replace("\\", "/")
    if not raw or "\x00" in raw or is_unc_path(raw):
        raise ValueError("文件名包含非法路径或控制字符")
    if ".." in Path(raw).parts:
        raise ValueError("文件名不允许包含路径穿越片段 '..'")
    base = Path(raw).name
    stem = Path(base).stem
    ext = Path(base).suffix.lower() or default_ext.lower()
    if ext not in ALLOWED_AUDIO_EXTS and ext not in ALLOWED_HRTF_EXTS:
        raise ValueError(f"不支持的文件扩展名: {ext!r}")
    safe_stem = _SAFE_ID_RE.sub("_", stem).strip("._-")
    if not safe_stem:
        safe_stem = f"asset_{int(time.time())}"
    return f"{safe_stem[:80]}{ext}"


@dataclass(slots=True)
class SoundAsset:
    """Unified sound, ASMR trigger, or SOFA HRTF asset descriptor."""

    asset_id: str
    title_zh: str
    title_en: str = ""
    category: str = "other"
    source: str = "custom"  # custom | cc0_starter | cc0_cache | freesound_cache | ai_cache | cc0_manifest
    kind: str = "audio"  # audio | hrtf
    spatial_mode: str = "hrtf_mono"
    default_mirror_ears: bool = False
    local_path: str = ""
    url: str = ""
    license: str = "User-Imported"
    attribution: str = ""
    tags_zh: tuple[str, ...] = ()
    tags_en: tuple[str, ...] = ()
    pinyin: str = ""
    expected_ext: str = ".wav"
    file_size_bytes: int = 0
    ready: bool = False
    added_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.asset_id = str(self.asset_id or "").strip()
        if not self.asset_id:
            raise ValueError("SoundAsset.asset_id cannot be empty")
        self.title_zh = str(self.title_zh or self.title_en or self.asset_id).strip()
        self.title_en = str(self.title_en or self.title_zh).strip()
        cat = str(self.category or "other").strip().lower()
        self.category = cat if cat in SOUND_CATEGORIES else "other"
        sm = str(self.spatial_mode or "").strip().lower()
        if sm not in SPATIAL_MODES:
            sm = detect_spatial_mode(
                self.local_path or self.asset_id,
                category=self.category,
                tags=(*self.tags_zh, *self.tags_en),
                title=f"{self.title_zh} {self.title_en}",
            )
        self.spatial_mode = sm
        self.default_mirror_ears = bool(self.default_mirror_ears)
        self.tags_zh = tuple(str(t).strip() for t in self.tags_zh if str(t).strip())
        self.tags_en = tuple(str(t).strip() for t in self.tags_en if str(t).strip())
        self.ready = bool(self.ready)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "title_zh": self.title_zh,
            "title_en": self.title_en,
            "category": self.category,
            "source": self.source,
            "kind": self.kind,
            "spatial_mode": self.spatial_mode,
            "default_mirror_ears": self.default_mirror_ears,
            "local_path": self.local_path,
            "url": self.url,
            "license": self.license,
            "attribution": self.attribution,
            "tags_zh": list(self.tags_zh),
            "tags_en": list(self.tags_en),
            "pinyin": self.pinyin,
            "expected_ext": self.expected_ext,
            "file_size_bytes": self.file_size_bytes,
            "ready": self.ready,
            "added_at": self.added_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SoundAsset:
        return cls(
            asset_id=str(data.get("asset_id") or data.get("id") or ""),
            title_zh=str(data.get("title_zh") or ""),
            title_en=str(data.get("title_en") or ""),
            category=str(data.get("category") or "other"),
            source=str(data.get("source") or "custom"),
            kind=str(data.get("kind") or "audio"),
            spatial_mode=str(data.get("spatial_mode") or ""),
            default_mirror_ears=bool(data.get("default_mirror_ears", False)),
            local_path=str(data.get("local_path") or ""),
            url=str(data.get("url") or ""),
            license=str(data.get("license") or ""),
            attribution=str(data.get("attribution") or ""),
            tags_zh=tuple(data.get("tags_zh") or ()),
            tags_en=tuple(data.get("tags_en") or ()),
            pinyin=str(data.get("pinyin") or ""),
            expected_ext=str(data.get("expected_ext") or ".wav"),
            file_size_bytes=int(data.get("file_size_bytes") or 0),
            ready=bool(data.get("ready", False)),
            added_at=float(data.get("added_at") or time.time()),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True, slots=True)
class AssetSearchMatch:
    """Scored semantic search match over local, cached, and manifest assets."""

    asset: SoundAsset
    score: float
    matched_fields: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 2),
            "matched_fields": list(self.matched_fields),
            "asset": self.asset.to_dict(),
        }


def load_cc0_manifest_sync(manifest_path: str | Path | None = None) -> dict[str, Any]:
    """Load the curated CC0 audio & SOFA HRTF JSON manifest from disk."""
    path = Path(manifest_path) if manifest_path is not None else DEFAULT_MANIFEST_PATH
    if not path.is_file():
        return {"version": "2.0", "audio": [], "hrtf": []}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("CC0 manifest root must be a JSON object")
    return raw


def validate_manifest_licenses(manifest: dict[str, Any]) -> list[str]:
    """Audit a manifest for license safety (zero Pixabay/GPL/BBC/Sonniss/NC traps)."""
    violations: list[str] = []
    for section, allowed in (
        ("audio", _ALLOWED_AUDIO_LICENSES),
        ("hrtf", _ALLOWED_HRTF_LICENSES),
    ):
        entries = manifest.get(section) or []
        if not isinstance(entries, list):
            violations.append(f"manifest.{section} must be a list")
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                violations.append(f"manifest.{section} contains non-object entry")
                continue
            eid = str(entry.get("id") or "<unknown>")
            lic = str(entry.get("license") or "").strip()
            url = str(entry.get("url") or "").strip()
            attr = str(entry.get("attribution") or "").strip()
            combined = f"{lic} {url} {attr}".lower()
            for bad in _FORBIDDEN_LICENSE_TOKENS:
                if bad in combined:
                    violations.append(
                        f"{section}:{eid} contains forbidden license/source token {bad!r}"
                    )
            if lic.lower() not in allowed:
                violations.append(
                    f"{section}:{eid} has unapproved license {lic!r} (allowed: {sorted(allowed)})"
                )
            if lic.lower() == "ai-generated-tactile-pack":
                bundled_rel = str(
                    entry.get("bundled_file") or entry.get("bundled_starter_file") or ""
                ).strip().replace("\\", "/")
                if not bundled_rel.startswith("tactile_starter/") or url:
                    violations.append(
                        f"{section}:{eid} AI-Generated-Tactile-Pack must be a local bundled tactile_starter asset without external URL"
                    )
            if url:
                parsed = urlparse(url)
                if parsed.scheme.lower() != "https":
                    violations.append(f"{section}:{eid} must use HTTPS URL, got {url!r}")
    return violations


def _expand_query_terms(query: str) -> tuple[list[str], set[str], set[str]]:
    """Expand a user query into raw tokens, synonym tokens, and implied categories."""
    cleaned = str(query or "").strip().lower()
    if not cleaned:
        return [], set(), set()

    raw_tokens = [tok for tok in re.split(r"[\s,，、/+|]+", cleaned) if tok]
    if cleaned not in raw_tokens:
        raw_tokens.insert(0, cleaned)

    synonym_tokens: set[str] = set()
    implied_categories: set[str] = set()

    for tok in raw_tokens:
        for cluster in _SEMANTIC_CLUSTERS:
            terms = cluster["terms"]
            if any(tok == t or (len(tok) >= 2 and tok in t) or (len(t) >= 2 and t in tok) for t in terms):
                implied_categories.add(str(cluster["category"]))
        for group in _CONCEPT_SYNONYMS:
            if any(
                tok == t or (len(tok) >= 2 and tok in t) or (len(t) >= 2 and t in tok)
                for t in group
            ):
                synonym_tokens.update(group)

    synonym_tokens.difference_update(raw_tokens)
    return raw_tokens, synonym_tokens, implied_categories


def _score_asset_against_query(
    asset: SoundAsset,
    raw_tokens: list[str],
    synonym_tokens: set[str],
    implied_categories: set[str],
) -> tuple[float, tuple[str, ...]]:
    """Compute relevance score + matched fields combining lexical, semantic, and tier priority."""
    title_zh = asset.title_zh.lower()
    title_en = asset.title_en.lower()
    aid = asset.asset_id.lower()
    tags_zh = " ".join(asset.tags_zh).lower()
    tags_en = " ".join(asset.tags_en).lower()
    pinyin = asset.pinyin.lower()
    category = asset.category.lower()
    fname = Path(asset.local_path).name.lower() if asset.local_path else ""

    score = 0.0
    matched: list[str] = []

    def _mark(field_name: str) -> None:
        if field_name not in matched:
            matched.append(field_name)

    for tok in raw_tokens:
        if tok == aid:
            score += 90.0
            _mark("asset_id")
        elif tok in title_zh:
            score += 72.0 if tok == title_zh else 52.0
            _mark("title_zh")
        elif tok in title_en:
            score += 68.0 if tok == title_en else 46.0
            _mark("title_en")
        if tok in tags_zh:
            score += 44.0
            _mark("tags_zh")
        if tok in tags_en:
            score += 40.0
            _mark("tags_en")
        if pinyin and tok in pinyin:
            score += 38.0
            _mark("pinyin")
        if fname and tok in fname:
            score += 32.0
            _mark("filename")
        if tok == category:
            score += 42.0
            _mark("category")

    if asset.category in implied_categories:
        score += 28.0
        _mark("semantic_category")

    if synonym_tokens:
        haystack = f"{title_zh} {title_en} {tags_zh} {tags_en} {pinyin} {aid} {fname}"
        syn_hits = 0
        for syn in synonym_tokens:
            if len(syn) <= 1:
                continue
            if syn in haystack:
                syn_hits += 1
        if syn_hits > 0:
            score += min(42.0, 18.0 + syn_hits * 6.0)
            _mark("bilingual_synonym")

    if score <= 0.0:
        return 0.0, ()

    # Apply source tier & local readiness priority
    tier_bonus = _SOURCE_PRIORITY_BONUS.get(asset.source, 0.0)
    if asset.ready and asset.local_path:
        tier_bonus += 15.0
    return score + tier_bonus, tuple(matched)


class SoundAssetLibrary:
    """Manages local custom, bundled CC0 starter, cached, AI, and manifest sound assets."""

    def __init__(
        self,
        library_dir: str | Path,
        *,
        manifest_path: str | Path | None = None,
        starter_dir: str | Path | None = None,
        max_import_bytes: int = DEFAULT_MAX_IMPORT_BYTES,
        max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
        session: aiohttp.ClientSession | None = None,
        check_dns: bool = True,
        dns_resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.library_dir = Path(library_dir)
        self.manifest_path = (
            Path(manifest_path) if manifest_path is not None else DEFAULT_MANIFEST_PATH
        )
        self.starter_dir = (
            Path(starter_dir) if starter_dir is not None else DEFAULT_STARTER_DIR
        )
        self.index_path = self.library_dir / "library_index.json"
        self.max_import_bytes = max(1024, int(max_import_bytes))
        self.max_download_bytes = max(1024, int(max_download_bytes))
        self._external_session = session
        self._check_dns = bool(check_dns)
        self._dns_resolver = dns_resolver
        self._lock = asyncio.Lock()
        self._index_rlock = threading.RLock()

    def ensure_dirs_sync(self) -> None:
        self.library_dir.mkdir(parents=True, exist_ok=True)
        for sub in LIBRARY_SUBDIRS:
            (self.library_dir / sub).mkdir(parents=True, exist_ok=True)

    def _load_index_sync(self) -> dict[str, dict[str, Any]]:
        with self._index_rlock:
            if not self.index_path.is_file():
                return {}
            try:
                raw = json.loads(self.index_path.read_text(encoding="utf-8"))
                items = raw.get("assets") if isinstance(raw, dict) else {}
                return dict(items) if isinstance(items, dict) else {}
            except Exception:
                return {}

    def _save_index_sync(self, records: dict[str, dict[str, Any]]) -> None:
        with self._index_rlock:
            self.ensure_dirs_sync()
            payload = {
                "version": "2.0",
                "updated_at": time.time(),
                "assets": records,
            }
            write_json_atomic_sync(self.index_path, payload)

    def _manifest_entries_sync(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        data = load_cc0_manifest_sync(self.manifest_path)
        audio = [e for e in (data.get("audio") or []) if isinstance(e, dict)]
        hrtf = [e for e in (data.get("hrtf") or []) if isinstance(e, dict)]
        return audio, hrtf

    def _build_asset_from_manifest_entry(
        self,
        entry: dict[str, Any],
        *,
        kind: str,
        cached_path: Path | None = None,
        starter_path: Path | None = None,
    ) -> SoundAsset:
        local_p = cached_path or starter_path
        if cached_path is not None:
            source = "cc0_cache"
        elif starter_path is not None:
            bundled_rel = str(
                entry.get("bundled_file") or entry.get("bundled_starter_file") or ""
            ).strip().replace("\\", "/")
            lic_low = str(entry.get("license") or "").strip().lower()
            if bundled_rel.startswith("tactile_starter/") or lic_low == "ai-generated-tactile-pack":
                source = "tactile_starter"
            else:
                source = "cc0_starter"
        else:
            source = "cc0_manifest"

        size = local_p.stat().st_size if (local_p is not None and local_p.is_file()) else 0
        return SoundAsset(
            asset_id=str(entry.get("id") or ""),
            title_zh=str(entry.get("title_zh") or entry.get("title_en") or entry.get("id") or ""),
            title_en=str(entry.get("title_en") or ""),
            category=str(entry.get("category") or ("other" if kind == "hrtf" else "ambience")),
            source=source,
            kind=kind,
            spatial_mode=str(entry.get("spatial_mode") or "stereo_bed"),
            default_mirror_ears=bool(entry.get("default_mirror_ears", False)),
            local_path=str(local_p) if local_p is not None else "",
            url=str(entry.get("url") or ""),
            license=str(entry.get("license") or "CC0-1.0"),
            attribution=str(entry.get("attribution") or ""),
            tags_zh=tuple(entry.get("tags_zh") or ()),
            tags_en=tuple(entry.get("tags_en") or ()),
            pinyin=str(entry.get("pinyin") or ""),
            expected_ext=str(entry.get("expected_ext") or (".sofa" if kind == "hrtf" else ".ogg")),
            file_size_bytes=size,
            ready=bool(local_p is not None and local_p.is_file()),
            metadata={
                k: v
                for k, v in entry.items()
                if k
                not in {
                    "id",
                    "title_zh",
                    "title_en",
                    "category",
                    "spatial_mode",
                    "default_mirror_ears",
                    "url",
                    "license",
                    "attribution",
                    "tags_zh",
                    "tags_en",
                    "pinyin",
                    "expected_ext",
                }
            },
        )

    def _find_cached_manifest_file_sync(self, entry: dict[str, Any], kind: str) -> Path | None:
        eid = str(entry.get("id") or "").strip()
        if not eid:
            return None
        if kind == "hrtf":
            target_name = str(entry.get("target_filename") or f"{eid}.sofa").strip()
            cand = self.library_dir / "hrtf_cache" / target_name
            return cand if cand.is_file() and cand.stat().st_size > 0 else None

        ext = str(entry.get("expected_ext") or ".ogg").lower()
        if not ext.startswith("."):
            ext = f".{ext}"
        for try_ext in (ext, ".flac", ".ogg", ".wav", ".mp3", ".m4a"):
            cand = self.library_dir / "cc0_cache" / f"{eid}{try_ext}"
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        return None

    def _find_starter_file_sync(self, entry: dict[str, Any]) -> Path | None:
        starter_rel = str(
            entry.get("bundled_file") or entry.get("bundled_starter_file") or ""
        ).strip()
        if not starter_rel:
            return None
        norm_rel = starter_rel.replace("\\", "/").lstrip("/")
        if not norm_rel or ".." in norm_rel.split("/"):
            return None
        if "/" in norm_rel:
            prefix, filename = norm_rel.split("/", 1)
            if prefix == "cc0_starter" and self.starter_dir.is_dir():
                cand = self.starter_dir / Path(filename).name
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand
            elif prefix == "tactile_starter":
                tactile_dir = self.starter_dir.parent / "tactile_starter"
                if tactile_dir.is_dir():
                    cand = tactile_dir / Path(filename).name
                    if cand.is_file() and cand.stat().st_size > 0:
                        return cand
            assets_root = self.starter_dir.parent
            if assets_root.is_dir():
                cand_assets = assets_root / norm_rel
                try:
                    safe_assets = ensure_path_inside(assets_root, cand_assets)
                    if safe_assets.is_file() and safe_assets.stat().st_size > 0:
                        return safe_assets
                except ValueError:
                    return None
            return None
        if not self.starter_dir.is_dir():
            return None
        cand = self.starter_dir / Path(norm_rel).name
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
        return None

    def scan_library_sync(self) -> list[SoundAsset]:
        """Scan custom/cache/starter dirs + manifest and persist updated library_index.json."""
        with self._index_rlock:
            return self._scan_library_locked_sync()

    def _scan_library_locked_sync(self) -> list[SoundAsset]:
        self.ensure_dirs_sync()
        indexed = self._load_index_sync()
        changed = False

        # Prune index entries whose files were deleted externally
        for aid in list(indexed.keys()):
            rec = indexed[aid]
            lp = str(rec.get("local_path") or "")
            if lp:
                p = Path(lp)
                if not p.is_file():
                    del indexed[aid]
                    changed = True

        existing_paths = {
            str(Path(rec["local_path"]).resolve())
            for rec in indexed.values()
            if rec.get("local_path") and Path(rec["local_path"]).is_file()
        }

        # Auto-discover drop-in files in custom/, ai_cache/, freesound_cache/
        scan_specs = (
            ("custom", "User-Imported", ALLOWED_AUDIO_EXTS, "audio"),
            ("ai_cache", "AI-Generated-Local-Cache", ALLOWED_AUDIO_EXTS, "audio"),
            ("freesound_cache", "CC0-1.0", ALLOWED_AUDIO_EXTS, "audio"),
            ("hrtf_cache", "User-SOFA", ALLOWED_HRTF_EXTS, "hrtf"),
        )
        for subdir_name, default_lic, allowed_exts, kind in scan_specs:
            subdir = self.library_dir / subdir_name
            if not subdir.is_dir():
                continue
            for fp in sorted(subdir.iterdir()):
                if not fp.is_file() or fp.suffix.lower() not in allowed_exts:
                    continue
                resolved_str = str(fp.resolve())
                if resolved_str in existing_paths:
                    continue

                sidecar_meta: dict[str, Any] = {}
                sidecar = fp.with_suffix(".json")
                if sidecar.is_file():
                    try:
                        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            sidecar_meta = loaded
                    except Exception:
                        pass

                stem = fp.stem
                aid = f"{subdir_name}_{stem}"
                if aid in indexed:
                    digest = hashlib.sha256(resolved_str.encode("utf-8")).hexdigest()[:6]
                    aid = f"{aid}_{digest}"

                title_hint = str(
                    sidecar_meta.get("name")
                    or sidecar_meta.get("prompt")
                    or stem.replace("_", " ").replace("-", " ")
                ).strip()
                cat = infer_category_from_text(f"{fp.name} {title_hint}")
                sm = detect_spatial_mode(fp.name, category=cat, title=title_hint)
                asset = SoundAsset(
                    asset_id=aid,
                    title_zh=title_hint,
                    title_en=title_hint,
                    category=cat,
                    source=subdir_name,
                    kind=kind,
                    spatial_mode=sm,
                    default_mirror_ears=False,
                    local_path=resolved_str,
                    license=str(sidecar_meta.get("license") or default_lic),
                    attribution=str(sidecar_meta.get("attribution") or ""),
                    tags_zh=(cat,),
                    tags_en=(cat, stem.lower()),
                    expected_ext=fp.suffix.lower(),
                    file_size_bytes=fp.stat().st_size,
                    ready=True,
                    metadata=sidecar_meta,
                )
                indexed[aid] = asset.to_dict()
                existing_paths.add(resolved_str)
                changed = True

        if changed or not self.index_path.is_file():
            self._save_index_sync(indexed)

        return self._collect_all_assets_sync(indexed)

    def _collect_all_assets_sync(self, indexed: dict[str, dict[str, Any]]) -> list[SoundAsset]:
        assets: list[SoundAsset] = []
        seen_ids: set[str] = set()

        for aid, rec in indexed.items():
            try:
                asset = SoundAsset.from_dict(rec)
                lp = Path(asset.local_path) if asset.local_path else None
                asset.ready = bool(lp is not None and lp.is_file())
                if asset.ready and lp is not None:
                    asset.file_size_bytes = lp.stat().st_size
                assets.append(asset)
                seen_ids.add(asset.asset_id)
            except Exception:
                continue

        audio_manifest, hrtf_manifest = self._manifest_entries_sync()
        for entry in audio_manifest:
            eid = str(entry.get("id") or "").strip()
            if not eid or eid in seen_ids:
                continue
            cached_p = self._find_cached_manifest_file_sync(entry, "audio")
            starter_p = self._find_starter_file_sync(entry)
            assets.append(
                self._build_asset_from_manifest_entry(
                    entry, kind="audio", cached_path=cached_p, starter_path=starter_p
                )
            )
            seen_ids.add(eid)

        for entry in hrtf_manifest:
            eid = str(entry.get("id") or "").strip()
            if not eid or eid in seen_ids:
                continue
            cached_p = self._find_cached_manifest_file_sync(entry, "hrtf")
            assets.append(
                self._build_asset_from_manifest_entry(
                    entry, kind="hrtf", cached_path=cached_p, starter_path=None
                )
            )
            seen_ids.add(eid)

        return assets

    async def scan_library(self) -> list[SoundAsset]:
        """Async library scan (runs filesystem operations in worker thread)."""
        async with self._lock:
            return await asyncio.to_thread(self.scan_library_sync)

    def get_asset_sync(self, asset_id: str) -> SoundAsset | None:
        aid = str(asset_id or "").strip()
        if not aid:
            return None
        for asset in self.scan_library_sync():
            if asset.asset_id == aid:
                return asset
        return None

    async def get_asset(self, asset_id: str) -> SoundAsset | None:
        return await asyncio.to_thread(self.get_asset_sync, asset_id)

    def resolve_asset_audio_path_sync(self, asset_id: str) -> tuple[Path | None, SoundAsset | None]:
        """Return (resolved_path, asset) if asset exists and stays within library_dir or starter dirs."""
        asset = self.get_asset_sync(asset_id)
        if asset is None or not asset.local_path:
            return None, asset
        cand = Path(asset.local_path)
        for root in (
            self.library_dir,
            self.starter_dir,
            self.starter_dir.parent / "tactile_starter",
        ):
            try:
                if root.is_dir():
                    safe = ensure_path_inside(root, cand)
                    if safe.is_file():
                        return safe, asset
            except ValueError:
                continue
        return None, asset

    async def resolve_asset_audio_path(self, asset_id: str) -> tuple[Path | None, SoundAsset | None]:
        return await asyncio.to_thread(self.resolve_asset_audio_path_sync, asset_id)

    def update_asset_metadata_sync(
        self,
        asset_id: str,
        *,
        title_zh: str | None = None,
        title_en: str | None = None,
        category: str | None = None,
        spatial_mode: str | None = None,
        default_mirror_ears: bool | None = None,
        tags_zh: Iterable[str] | None = None,
        tags_en: Iterable[str] | None = None,
        pinyin: str | None = None,
    ) -> SoundAsset:
        """Update editable metadata on any managed or starter asset and persist to library_index.json."""
        aid = str(asset_id or "").strip()
        if not aid or "/" in aid or "\\" in aid or ".." in aid:
            raise ValueError(f"非法素材 ID: {asset_id!r}")
        asset = self.get_asset_sync(aid)
        if asset is None:
            raise KeyError(f"未找到素材: {aid}")

        if title_zh is not None:
            clean_zh = str(title_zh).strip()
            if clean_zh:
                asset.title_zh = clean_zh
        if title_en is not None:
            clean_en = str(title_en).strip()
            if clean_en:
                asset.title_en = clean_en
        if category is not None:
            cat = str(category).strip().lower()
            if cat not in SOUND_CATEGORIES:
                raise ValueError(f"不支持的素材分类: {category!r}，可选 {SOUND_CATEGORIES}")
            asset.category = cat
        if spatial_mode is not None:
            sm = str(spatial_mode).strip().lower()
            if sm not in SPATIAL_MODES:
                raise ValueError(f"不支持的空间模式: {spatial_mode!r}，可选 {SPATIAL_MODES}")
            asset.spatial_mode = sm
        if default_mirror_ears is not None:
            asset.default_mirror_ears = bool(default_mirror_ears)
        if tags_zh is not None:
            asset.tags_zh = tuple(str(t).strip() for t in tags_zh if str(t).strip())
        if tags_en is not None:
            asset.tags_en = tuple(str(t).strip() for t in tags_en if str(t).strip())
        if pinyin is not None:
            asset.pinyin = str(pinyin).strip()

        with self._index_rlock:
            indexed = self._load_index_sync()
            indexed[asset.asset_id] = asset.to_dict()
            self._save_index_sync(indexed)
        return asset

    async def update_asset_metadata(
        self,
        asset_id: str,
        *,
        title_zh: str | None = None,
        title_en: str | None = None,
        category: str | None = None,
        spatial_mode: str | None = None,
        default_mirror_ears: bool | None = None,
        tags_zh: Iterable[str] | None = None,
        tags_en: Iterable[str] | None = None,
        pinyin: str | None = None,
    ) -> SoundAsset:
        async with self._lock:
            return await asyncio.to_thread(
                self.update_asset_metadata_sync,
                asset_id,
                title_zh=title_zh,
                title_en=title_en,
                category=category,
                spatial_mode=spatial_mode,
                default_mirror_ears=default_mirror_ears,
                tags_zh=tags_zh,
                tags_en=tags_en,
                pinyin=pinyin,
            )

    def register_cached_audio_sync(
        self,
        audio_path: str | Path,
        *,
        source: str = "ai_cache",
        asset_id: str = "",
        title_zh: str = "",
        title_en: str = "",
        category: str = "",
        spatial_mode: str = "",
        default_mirror_ears: bool = False,
        license_name: str = "AI-Generated-Local-Cache",
        attribution: str = "",
        tags_zh: Iterable[str] = (),
        tags_en: Iterable[str] = (),
        metadata: dict[str, Any] | None = None,
    ) -> SoundAsset:
        """Register an already-cached audio file inside library_dir into library_index.json."""
        self.ensure_dirs_sync()
        safe_path = ensure_path_inside(self.library_dir, Path(audio_path))
        if not safe_path.is_file():
            raise FileNotFoundError(f"缓存音频文件不存在: {safe_path.name}")
        stem = safe_path.stem
        aid = str(asset_id or f"{source}_{stem}").strip()
        resolved_title_zh = str(title_zh or title_en or stem).strip()
        resolved_title_en = str(title_en or resolved_title_zh).strip()
        all_tags_zh = tuple(str(t).strip() for t in tags_zh if str(t).strip())
        all_tags_en = tuple(str(t).strip() for t in tags_en if str(t).strip())
        resolved_cat = str(category or "").strip().lower()
        if resolved_cat not in SOUND_CATEGORIES:
            resolved_cat = infer_category_from_text(
                f"{safe_path.name} {resolved_title_zh} {resolved_title_en} {' '.join(all_tags_zh)} {' '.join(all_tags_en)}"
            )
        resolved_sm = str(spatial_mode or "").strip().lower()
        if resolved_sm not in SPATIAL_MODES:
            resolved_sm = detect_spatial_mode(
                safe_path.name,
                category=resolved_cat,
                tags=(*all_tags_zh, *all_tags_en),
                title=f"{resolved_title_zh} {resolved_title_en}",
            )

        asset = SoundAsset(
            asset_id=aid,
            title_zh=resolved_title_zh,
            title_en=resolved_title_en,
            category=resolved_cat,
            source=source,
            kind="audio",
            spatial_mode=resolved_sm,
            default_mirror_ears=bool(default_mirror_ears),
            local_path=str(safe_path),
            license=license_name,
            attribution=attribution,
            tags_zh=all_tags_zh,
            tags_en=all_tags_en,
            expected_ext=safe_path.suffix.lower() or ".mp3",
            file_size_bytes=safe_path.stat().st_size,
            ready=True,
            metadata=dict(metadata or {}),
        )
        with self._index_rlock:
            indexed = self._load_index_sync()
            indexed[asset.asset_id] = asset.to_dict()
            self._save_index_sync(indexed)
        return asset

    async def register_cached_audio(
        self,
        audio_path: str | Path,
        **kwargs: Any,
    ) -> SoundAsset:
        async with self._lock:
            return await asyncio.to_thread(
                self.register_cached_audio_sync, audio_path, **kwargs
            )

    def search_assets_sync(
        self,
        query: str = "",
        *,
        category: str = "",
        spatial_mode: str = "",
        kind: str = "audio",
        ready_only: bool = False,
        limit: int = 20,
    ) -> list[AssetSearchMatch]:
        """Bilingual Chinese/English/Pinyin semantic search with tier-priority ranking."""
        all_assets = self.scan_library_sync()
        cat_filter = str(category or "").strip().lower()
        sm_filter = str(spatial_mode or "").strip().lower()
        kind_filter = str(kind or "").strip().lower()

        filtered: list[SoundAsset] = []
        for asset in all_assets:
            if kind_filter and asset.kind != kind_filter:
                continue
            if cat_filter and asset.category != cat_filter:
                continue
            if sm_filter and asset.spatial_mode != sm_filter:
                continue
            if ready_only and not asset.ready:
                continue
            filtered.append(asset)

        clean_query = str(query or "").strip()
        if not clean_query:
            ranked = sorted(
                filtered,
                key=lambda a: (
                    _SOURCE_PRIORITY_BONUS.get(a.source, 0.0) + (15.0 if a.ready else 0.0),
                    a.added_at,
                ),
                reverse=True,
            )
            return [
                AssetSearchMatch(
                    asset=a,
                    score=_SOURCE_PRIORITY_BONUS.get(a.source, 0.0) + (15.0 if a.ready else 0.0),
                    matched_fields=("list",),
                )
                for a in ranked[: max(1, int(limit))]
            ]

        raw_tokens, synonym_tokens, implied_categories = _expand_query_terms(clean_query)
        matches: list[AssetSearchMatch] = []
        for asset in filtered:
            score, fields = _score_asset_against_query(
                asset, raw_tokens, synonym_tokens, implied_categories
            )
            if score > 0.0:
                matches.append(AssetSearchMatch(asset=asset, score=score, matched_fields=fields))

        matches.sort(key=lambda m: (m.score, int(m.asset.ready), m.asset.asset_id), reverse=True)
        return matches[: max(1, int(limit))]

    async def search_assets(
        self,
        query: str = "",
        *,
        category: str = "",
        spatial_mode: str = "",
        kind: str = "audio",
        ready_only: bool = False,
        limit: int = 20,
    ) -> list[AssetSearchMatch]:
        """Async bilingual semantic search wrapper."""
        return await asyncio.to_thread(
            self.search_assets_sync,
            query,
            category=category,
            spatial_mode=spatial_mode,
            kind=kind,
            ready_only=ready_only,
            limit=limit,
        )

    def import_custom_bytes_sync(
        self,
        filename: str,
        data: bytes,
        *,
        title_zh: str = "",
        title_en: str = "",
        category: str = "",
        spatial_mode: str = "",
        default_mirror_ears: bool = False,
        tags_zh: Iterable[str] = (),
        tags_en: Iterable[str] = (),
        pinyin: str = "",
        channels: int | None = None,
    ) -> SoundAsset:
        """Validate magic bytes, size, and containment, then import into custom/."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("音频上传内容必须为 bytes")
        raw = bytes(data)
        if len(raw) > self.max_import_bytes:
            raise ValueError(
                f"音频文件体积超过上限 ({len(raw)} > {self.max_import_bytes} bytes)"
            )

        safe_name = sanitize_asset_filename(filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTS:
            raise ValueError(f"自定义音频仅支持 {sorted(ALLOWED_AUDIO_EXTS)}，拒绝 {ext!r}")
        validate_audio_magic_bytes(raw, expected_ext=ext)

        self.ensure_dirs_sync()
        custom_dir = self.library_dir / "custom"
        dest_path = ensure_path_inside(custom_dir, custom_dir / safe_name)

        # Avoid silently clobbering distinct existing assets by suffixing hash when needed
        if dest_path.exists():
            short_hash = hashlib.sha256(raw).hexdigest()[:8]
            dest_path = ensure_path_inside(
                custom_dir, custom_dir / f"{dest_path.stem}_{short_hash}{dest_path.suffix}"
            )

        write_bytes_atomic_sync(dest_path, raw)

        stem_title = Path(safe_name).stem.replace("_", " ").replace("-", " ")
        resolved_title_zh = str(title_zh or stem_title).strip()
        resolved_title_en = str(title_en or stem_title).strip()
        all_tags_zh = tuple(str(t).strip() for t in tags_zh if str(t).strip())
        all_tags_en = tuple(str(t).strip() for t in tags_en if str(t).strip())
        resolved_cat = str(category or "").strip().lower()
        if resolved_cat not in SOUND_CATEGORIES:
            resolved_cat = infer_category_from_text(
                f"{safe_name} {resolved_title_zh} {resolved_title_en} "
                f"{' '.join(all_tags_zh)} {' '.join(all_tags_en)}"
            )

        resolved_sm = str(spatial_mode or "").strip().lower()
        if resolved_sm not in SPATIAL_MODES:
            resolved_sm = detect_spatial_mode(
                safe_name,
                category=resolved_cat,
                tags=(*all_tags_zh, *all_tags_en),
                title=f"{resolved_title_zh} {resolved_title_en}",
                channels=channels,
            )

        digest = hashlib.sha256(raw).hexdigest()[:10]
        asset_id = f"custom_{dest_path.stem}_{digest}"
        asset = SoundAsset(
            asset_id=asset_id,
            title_zh=resolved_title_zh,
            title_en=resolved_title_en,
            category=resolved_cat,
            source="custom",
            kind="audio",
            spatial_mode=resolved_sm,
            default_mirror_ears=bool(default_mirror_ears),
            local_path=str(dest_path.resolve()),
            license="User-Imported",
            attribution="User local upload",
            tags_zh=all_tags_zh,
            tags_en=all_tags_en,
            pinyin=str(pinyin or "").strip(),
            expected_ext=ext,
            file_size_bytes=len(raw),
            ready=True,
        )

        with self._index_rlock:
            indexed = self._load_index_sync()
            indexed[asset.asset_id] = asset.to_dict()
            self._save_index_sync(indexed)
        return asset

    async def import_custom_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        title_zh: str = "",
        title_en: str = "",
        category: str = "",
        spatial_mode: str = "",
        default_mirror_ears: bool = False,
        tags_zh: Iterable[str] = (),
        tags_en: Iterable[str] = (),
        pinyin: str = "",
        channels: int | None = None,
    ) -> SoundAsset:
        """Async safe custom audio bytes import."""
        async with self._lock:
            return await asyncio.to_thread(
                self.import_custom_bytes_sync,
                filename,
                data,
                title_zh=title_zh,
                title_en=title_en,
                category=category,
                spatial_mode=spatial_mode,
                default_mirror_ears=default_mirror_ears,
                tags_zh=tags_zh,
                tags_en=tags_en,
                pinyin=pinyin,
                channels=channels,
            )

    def import_custom_file_sync(
        self,
        source_path: str | Path,
        **kwargs: Any,
    ) -> SoundAsset:
        """Validate local source path (rejecting UNC) and import bytes into custom/."""
        raw_str = str(source_path or "").strip()
        if not raw_str or "\x00" in raw_str or is_unc_path(raw_str):
            raise ValueError("导入源路径拒绝 UNC 网络共享或非法控制字符")
        src = Path(raw_str)
        if not src.is_file():
            raise FileNotFoundError(f"音频文件不存在: {src.name}")
        size = src.stat().st_size
        if size > self.max_import_bytes:
            raise ValueError(
                f"音频文件体积超过上限 ({size} > {self.max_import_bytes} bytes)"
            )
        return self.import_custom_bytes_sync(src.name, src.read_bytes(), **kwargs)

    async def import_custom_file(
        self,
        source_path: str | Path,
        **kwargs: Any,
    ) -> SoundAsset:
        """Async safe local audio file import."""
        async with self._lock:
            return await asyncio.to_thread(
                self.import_custom_file_sync, source_path, **kwargs
            )

    def delete_asset_sync(self, asset_id: str) -> bool:
        """Safely delete a managed user/cached asset strictly contained inside library_dir."""
        with self._index_rlock:
            return self._delete_asset_locked_sync(asset_id)

    def _delete_asset_locked_sync(self, asset_id: str) -> bool:
        aid = str(asset_id or "").strip()
        if not aid or "/" in aid or "\\" in aid or ".." in aid:
            raise ValueError(f"非法素材 ID: {asset_id!r}")

        indexed = self._load_index_sync()
        rec = indexed.get(aid)
        deleted_file = False

        if rec is not None:
            if str(rec.get("source") or "").strip() in ("cc0_starter", "tactile_starter"):
                raise PermissionError("内置基础素材不可删除")
            lp = str(rec.get("local_path") or "").strip()
            if lp:
                safe_path = ensure_path_inside(self.library_dir, Path(lp))
                if safe_path.is_file():
                    safe_path.unlink()
                    deleted_file = True
                sidecar = safe_path.with_suffix(".json")
                if sidecar.is_file():
                    safe_sidecar = ensure_path_inside(self.library_dir, sidecar)
                    safe_sidecar.unlink()
            del indexed[aid]
            self._save_index_sync(indexed)
            return True

        # Check if it's a cached manifest asset in cc0_cache/ or hrtf_cache/
        audio_entries, hrtf_entries = self._manifest_entries_sync()
        for entry in audio_entries:
            if str(entry.get("id") or "") == aid:
                cached = self._find_cached_manifest_file_sync(entry, "audio")
                if cached is not None:
                    safe_path = ensure_path_inside(self.library_dir, cached)
                    safe_path.unlink()
                    return True
                if self._find_starter_file_sync(entry) is not None:
                    raise PermissionError("内置 CC0 基础素材不可删除")
        for entry in hrtf_entries:
            if str(entry.get("id") or "") == aid:
                cached = self._find_cached_manifest_file_sync(entry, "hrtf")
                if cached is not None:
                    safe_path = ensure_path_inside(self.library_dir, cached)
                    safe_path.unlink()
                    return True

        return deleted_file

    async def delete_asset(self, asset_id: str) -> bool:
        """Async safe delete wrapper."""
        async with self._lock:
            return await asyncio.to_thread(self.delete_asset_sync, asset_id)

    def _find_manifest_entry_sync(self, entry_id: str) -> tuple[str, dict[str, Any]]:
        eid = str(entry_id or "").strip()
        audio_entries, hrtf_entries = self._manifest_entries_sync()
        for entry in audio_entries:
            if str(entry.get("id") or "").strip() == eid:
                return "audio", entry
        for entry in hrtf_entries:
            if str(entry.get("id") or "").strip() == eid:
                return "hrtf", entry
        raise KeyError(f"Manifest 中未找到素材条目: {entry_id!r}")

    def _commit_downloaded_entry_sync(
        self,
        kind: str,
        entry: dict[str, Any],
        raw_bytes: bytes,
    ) -> SoundAsset:
        self.ensure_dirs_sync()
        eid = str(entry["id"]).strip()

        if kind == "hrtf":
            target_filename = sanitize_asset_filename(
                str(entry.get("target_filename") or f"{eid}.sofa"), default_ext=".sofa"
            )
            sofa_bytes = _extract_sofa_payload_sync(
                raw_bytes,
                expected_member=str(entry.get("archive_member") or target_filename),
                max_bytes=self.max_download_bytes,
            )
            if not validate_sofa_magic_bytes(sofa_bytes):
                raise ValueError("下载的 SOFA 文件未通过 HDF5/NetCDF-4 魔数校验")
            dest = ensure_path_inside(
                self.library_dir / "hrtf_cache",
                self.library_dir / "hrtf_cache" / target_filename,
            )
            write_bytes_atomic_sync(dest, sofa_bytes)
            asset = self._build_asset_from_manifest_entry(
                entry, kind="hrtf", cached_path=dest
            )
        else:
            expected_ext = str(entry.get("expected_ext") or ".ogg").lower()
            if not expected_ext.startswith("."):
                expected_ext = f".{expected_ext}"
            detected_ext = validate_audio_magic_bytes(raw_bytes, expected_ext=expected_ext)
            safe_name = sanitize_asset_filename(f"{eid}{detected_ext}", default_ext=detected_ext)
            dest = ensure_path_inside(
                self.library_dir / "cc0_cache",
                self.library_dir / "cc0_cache" / safe_name,
            )
            write_bytes_atomic_sync(dest, raw_bytes)
            asset = self._build_asset_from_manifest_entry(
                entry, kind="audio", cached_path=dest
            )

        with self._index_rlock:
            indexed = self._load_index_sync()
            indexed[asset.asset_id] = asset.to_dict()
            self._save_index_sync(indexed)
        return asset

    async def download_manifest_entry(
        self,
        entry_id: str,
        *,
        force: bool = False,
        timeout_sec: float = 120.0,
    ) -> SoundAsset:
        """Safely download a verified manifest CC0 audio or SOFA HRTF entry.

        Enforces:
        - Manifest-only URL allowlist (entry must exist in manifest).
        - Bundled starter short-circuit when ``force=False`` so authentic starter
          stems are never shadowed by shared preview URLs.
        - Strict HTTPS + hop-by-hop anti-SSRF redirect validation.
        - Hard download size cap, audio/SOFA magic-byte check, atomic os.replace,
          and updated `library_index.json`.
        """
        async with self._lock:
            kind, entry = await asyncio.to_thread(self._find_manifest_entry_sync, entry_id)

            if not force:
                existing = await asyncio.to_thread(
                    self._find_cached_manifest_file_sync, entry, kind
                )
                if existing is not None:
                    return await asyncio.to_thread(
                        self._build_asset_from_manifest_entry,
                        entry,
                        kind=kind,
                        cached_path=existing,
                    )
                if kind == "audio":
                    starter = await asyncio.to_thread(self._find_starter_file_sync, entry)
                    if starter is not None:
                        return await asyncio.to_thread(
                            self._build_asset_from_manifest_entry,
                            entry,
                            kind="audio",
                            starter_path=starter,
                        )

            url = str(entry.get("url") or "").strip()
            parsed_host = (urlparse(url).hostname or "").strip().lower()
            allowed_hosts = frozenset({parsed_host}) if parsed_host else None
            redirect_hosts: frozenset[str] | None = allowed_hosts
            if parsed_host == "zenodo.org":
                redirect_hosts = frozenset({"zenodo.org", "cern.ch"})
            elif parsed_host.endswith("github.com") or parsed_host.endswith("githubusercontent.com"):
                redirect_hosts = frozenset({"github.com", "githubusercontent.com"})

            owns_session = self._external_session is None
            session = self._external_session or aiohttp.ClientSession(trust_env=True)
            try:
                headers = {
                    "User-Agent": "astrbot-plugin-asmr-companion/2.0 (CC0/Apache-2.0 Downloader)"
                }
                status, raw_bytes, _ct, _final_url = await safe_http_get_bytes(
                    session,
                    url,
                    headers=headers,
                    timeout_sec=max(10.0, float(timeout_sec)),
                    max_bytes=self.max_download_bytes,
                    allow_http=False,
                    allow_private_hosts=False,
                    allowed_hosts=allowed_hosts,
                    redirect_allowed_hosts=redirect_hosts,
                    check_dns=self._check_dns,
                    dns_resolver=self._dns_resolver,
                    allow_redirects=True,
                    max_redirects=5,
                )
                if status >= 400:
                    raise RuntimeError(
                        f"下载素材 {entry_id!r} 失败: HTTP {status}"
                    )
            finally:
                if owns_session:
                    await session.close()

            return await asyncio.to_thread(
                self._commit_downloaded_entry_sync, kind, entry, raw_bytes
            )


def _extract_sofa_payload_sync(
    raw_bytes: bytes,
    *,
    expected_member: str = "",
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
) -> bytes:
    """Return raw SOFA bytes directly or safely extract a .sofa member from a ZIP."""
    if validate_sofa_magic_bytes(raw_bytes):
        return raw_bytes
    if raw_bytes[:4] != b"PK\x03\x04":
        raise ValueError("SOFA 下载内容既非有效的 HDF5 .sofa 文件，也非 .zip 归档")

    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        candidates = [
            info
            for info in zf.infolist()
            if not info.is_dir() and info.filename.lower().endswith(".sofa")
        ]
        if not candidates:
            raise ValueError("ZIP 归档中未找到任何 .sofa 文件")

        chosen = None
        want_name = Path(expected_member).name.lower() if expected_member else ""
        if want_name:
            for info in candidates:
                if Path(info.filename).name.lower() == want_name:
                    chosen = info
                    break
        if chosen is None:
            chosen = candidates[0]

        if ".." in Path(chosen.filename.replace("\\", "/")).parts:
            raise ValueError("ZIP 归档成员包含非法路径穿越")
        if chosen.file_size > max_bytes:
            raise ValueError(
                f"ZIP 内 SOFA 文件解压后体积超限 ({chosen.file_size} > {max_bytes} bytes)"
            )
        with zf.open(chosen, "r") as member_fp:
            data = member_fp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("ZIP 内 SOFA 文件解压体积超限")
            return data


__all__ = [
    "ALLOWED_AUDIO_EXTS",
    "ALLOWED_HRTF_EXTS",
    "AssetSearchMatch",
    "DEFAULT_ASSETS_DIR",
    "DEFAULT_MANIFEST_PATH",
    "DEFAULT_MAX_DOWNLOAD_BYTES",
    "DEFAULT_MAX_IMPORT_BYTES",
    "DEFAULT_STARTER_DIR",
    "DEFAULT_TACTILE_STARTER_DIR",
    "LIBRARY_SUBDIRS",
    "SOUND_CATEGORIES",
    "SPATIAL_MODES",
    "SoundAsset",
    "SoundAssetLibrary",
    "detect_spatial_mode",
    "ensure_path_inside",
    "infer_category_from_text",
    "load_cc0_manifest_sync",
    "sanitize_asset_filename",
    "validate_audio_magic_bytes",
    "validate_manifest_licenses",
    "validate_sofa_magic_bytes",
]
