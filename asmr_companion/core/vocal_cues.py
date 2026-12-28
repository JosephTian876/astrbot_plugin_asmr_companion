"""Neural TTS whisper/breath inline cue formatter, subtitle sanitizer, and style router.

Provides:
- Provider-aware inline tag decoration (FishAudio S2 / Drama-3 / Almoon / Syuan
  whisper & breath markup, plus clean tag stripping for non-tag providers).
- Literary-safe subtitle sanitization that strips TTS control tags without
  mangling genuine spoken prose, brackets, or mathematical comparisons.
- Multi-style TTS provider failover chain resolution.

Pure domain module: zero AstrBot imports, zero logging/print, zero blocking I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

VOICE_STYLES: tuple[str, ...] = (
    "normal",
    "whisper",
    "soft_breath",
    "tender_talk",
    "custom",
)

TTS_TAG_DIALECTS: tuple[str, ...] = (
    "auto",
    "fishaudio_drama3",
    "none",
)

_STYLE_ALIASES: dict[str, str] = {
    "normal": "normal",
    "default": "normal",
    "modal": "normal",
    "speech": "normal",
    "正常": "normal",
    "whisper": "whisper",
    "whispering": "whisper",
    "ear_whisper": "whisper",
    "耳语": "whisper",
    "气声耳语": "whisper",
    "悄悄话": "whisper",
    "ひそひそ声": "whisper",
    "ささやき": "whisper",
    "soft_breath": "soft_breath",
    "soft-breath": "soft_breath",
    "breath": "soft_breath",
    "breathy": "soft_breath",
    "轻喘": "soft_breath",
    "吐息": "soft_breath",
    "气声": "soft_breath",
    "tender_talk": "tender_talk",
    "tender-talk": "tender_talk",
    "tender": "tender_talk",
    "soft": "tender_talk",
    "gentle": "tender_talk",
    "温柔": "tender_talk",
    "轻柔": "tender_talk",
    "custom": "custom",
    "自定义": "custom",
}

_WHISPER_EMOTIONS: frozenset[str] = frozenset(
    {
        "whisper",
        "whispering",
        "ear_whisper",
        "close_whisper",
        "sleep_whisper",
        "耳语",
        "气声耳语",
        "低语",
        "悄悄话",
        "ひそひそ声",
        "ささやき",
    }
)

_FALSY_HINTS: frozenset[str] = frozenset(
    {"0", "false", "no", "off", "none", "disabled", "null"}
)

_PREFIX_CUE_MAP: dict[str, str] = {
    "sigh": "[sigh]",
    "sighs": "[sigh]",
    "叹息": "[sigh]",
    "叹气": "[sigh]",
    "ため息": "[sigh]",
    "exhale": "[exhale]",
    "呼气": "[exhale]",
    "吐息": "[exhale]",
    "inhale": "[inhale]",
    "吸气": "[inhale]",
    "shaky_breath": "[shaky breath]",
    "shaky breath": "[shaky breath]",
    "shaky-breath": "[shaky breath]",
    "颤声": "[shaky breath]",
    "颤抖呼吸": "[shaky breath]",
    "breath": "[breath]",
    "breathing": "[breath]",
    "呼吸": "[breath]",
    "chuckle": "[chuckle]",
    "轻笑": "[chuckle]",
    "giggle": "[giggle]",
    "窃笑": "[giggle]",
    "gasp": "[gasp]",
    "轻喘": "[gasp]",
    "yawn": "[yawn]",
    "哈欠": "[yawn]",
    "pause": "[pause]",
    "停顿": "[pause]",
}

_WRAP_CUE_MAP: dict[str, str] = {
    "soft": "soft",
    "gentle": "soft",
    "轻柔": "soft",
    "轻声": "soft",
    "slow": "slow",
    "缓慢": "slow",
    "慢速": "slow",
}

# Provider substrings/tokens indicating FishAudio / Drama-3 / S2 inline cue support
_FISHAUDIO_SUBSTRINGS: tuple[str, ...] = (
    "fishaudio",
    "fish_audio",
    "fish-audio",
    "fishspeech",
    "fish_speech",
    "fish-speech",
    "drama-3",
    "drama3",
    "drama_3",
    "openaudio",
    "almoon",
    "syuan",
)
_FISHAUDIO_TOKEN_RE = re.compile(
    r"(?:^|[\s_\-/:.@])(?:fish|s2|s2-pro|s2_pro|s1|drama-?3)(?:$|[\s_\-/:.@])",
    re.IGNORECASE,
)

# Language detection ranges
_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

# Exclamation softening (prevents neural TTS from snapping out of whisper into modal voice)
_FULLWIDTH_EXCL_RE = re.compile(r"！+")
_ASCII_EXCL_RE = re.compile(r"!+")
_DUP_CJK_ELLIPSIS_RE = re.compile(r"…{2,}")
_DUP_ASCII_ELLIPSIS_RE = re.compile(r"\.{4,}")

# Minimal core single-word standard TTS cue brackets (kept for single-token tags like `[sigh]`).
# General multi-word / descriptive natural-language Drama-3 `[...]` acting/vocal directions
# are detected structurally by `is_drama3_director_bracket()` with ZERO hardcoded word list!
_CONTROL_BRACKET_KEYWORDS: tuple[str, ...] = (
    "ひそひそ声",
    "ささやき声",
    "ささやき",
    "吐息",
    "ため息",
    "小声",
    "耳语",
    "耳語",
    "轻声",
    "輕聲",
    "气声",
    "氣聲",
    "叹息",
    "嘆息",
    "叹气",
    "呼气",
    "吸气",
    "呼吸",
    "轻笑",
    "窃笑",
    "轻喘",
    "颤声",
    "颤抖呼吸",
    "哈欠",
    "轻吻",
    "亲吻",
    "微醺",
    "whisper",
    "whispering",
    "soft whisper",
    "sigh",
    "sighs",
    "sighing",
    "exhale",
    "exhales",
    "exhaling",
    "inhale",
    "inhales",
    "inhaling",
    "breath",
    "breathy",
    "breathing",
    "shaky breath",
    "shaky_breath",
    "shaky-breath",
    "soft",
    "slow",
    "gentle",
    "tender",
    "quiet",
    "close",
    "intimate",
    "sleepy",
    "drowsy",
    "murmur",
    "mumble",
    "chuckle",
    "chuckles",
    "giggle",
    "giggles",
    "laugh",
    "laughs",
    "gasp",
    "gasps",
    "yawn",
    "yawns",
    "sob",
    "cry",
    "pause",
    "short pause",
    "long pause",
    "break",
    "clear throat",
    "clears throat",
)

_CONTROL_BRACKET_RE = re.compile(
    r"\[\s*(?:"
    + "|".join(re.escape(k) for k in sorted(_CONTROL_BRACKET_KEYWORDS, key=len, reverse=True))
    + r")\s*\]",
    re.IGNORECASE,
)

# Structural guards for non-director brackets that MUST NEVER be stripped from prose/subtitles:
# - Markdown links: `[text](url)` (handled via negative lookahead `(?!\()`)
# - Numeric / year / timestamp / range citations: `[1]`, `[2026]`, `[1-3]`, `[01:23]`
# - Single-character markers / checkboxes: `[A]`, `[x]`, `[ ]`
# - Chapter / section / episode / volume labels: `[第三章]`, `[Chapter 3]`, `[Vol. 1]`
# - Code / math / URL / ALL-CAPS identifier tags: `[x + y = 3]`, `[TODO]`, `[UTF-8]`
_NON_DIRECTOR_NUMERIC_RE = re.compile(r"^[\d\s,.;:/\-–—~#%]+$")
_NON_DIRECTOR_SINGLE_MARKER_RE = re.compile(r"^[A-Za-z0-9\s_\-*!?+✓✗xX]?$")
_NON_DIRECTOR_CHAPTER_ZH_RE = re.compile(
    r"^第[0-9零〇一二三四五六七八九十百千万两]+[章节回话話卷集幕部篇节節期讲講番]$"
)
_NON_DIRECTOR_CHAPTER_EN_RE = re.compile(
    r"^(?:chapter|ch|part|pt|section|sec|vol|volume|episode|ep|scene|act|fig|figure|table|ref|appendix|item)\.?\s*[\dIVXivx]+(?:\.[\d]+)*$",
    re.IGNORECASE,
)
_NON_DIRECTOR_CODE_MATH_RE = re.compile(
    r"(?:https?://|[=+*<>^{}$@#\\|]|`|\b(?:TODO|FIXME|NOTE|WARN|WARNING|INFO|DEBUG|ERROR|HTTP|HTTPS|JSON|YAML|XML|UTF-?8|ASCII|URL|API|SQL|CPU|GPU|RAM)\b)"
)
_ALL_CAPS_ACRONYM_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-./\s]{0,24}$")
_CJK_OR_KANA_CHAR_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff\u3400-\u4dbf]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")

# Negative lookahead `(?!\()` strictly preserves Markdown links `[text](https://...)`
_GENERIC_BRACKET_RE = re.compile(r"\[[^\[\]\r\n]{1,200}\](?!\()")
_LEADING_BRACKET_RE = re.compile(r"^\s*(\[[^\[\]\r\n]{1,200}\])(?!\()")
_CLAUSE_BOUNDARY_BEFORE_RE = re.compile(r"(?:^|[\n。！？!?…~\]）)」』】])\s*$")


def is_drama3_director_bracket(
    bracket_text: str,
    *,
    at_clause_boundary: bool = False,
) -> bool:
    """Structurally recognize free-form Drama-3 `[...]` natural-language acting/vocal cues.

    Uses zero fragile keyword allowlists for free-form descriptions: matches any
    natural-language CJK, Japanese, or multi-word English acting/vocal/mood
    direction inside half-width `[...]`, while strictly preserving numeric/year
    citations (`[1]`, `[2026]`), single-letter markers (`[A]`, `[x]`), chapter
    labels (`[第三章]`, `[Chapter 2]`), ALL-CAPS/code tokens (`[TODO]`, `[UTF-8]`),
    and math/URL expressions (`[x + y = 3]`).
    """
    if not bracket_text or not (bracket_text.startswith("[") and bracket_text.endswith("]")):
        return False
    inner = bracket_text[1:-1].strip()
    if not inner:
        return False
    if _CONTROL_BRACKET_RE.fullmatch(bracket_text):
        return True
    if (
        _NON_DIRECTOR_NUMERIC_RE.match(inner)
        or _NON_DIRECTOR_SINGLE_MARKER_RE.match(inner)
        or _NON_DIRECTOR_CHAPTER_ZH_RE.match(inner)
        or _NON_DIRECTOR_CHAPTER_EN_RE.match(inner)
        or _NON_DIRECTOR_CODE_MATH_RE.search(inner)
        or _ALL_CAPS_ACRONYM_RE.match(inner)
    ):
        return False

    cjk_chars = _CJK_OR_KANA_CHAR_RE.findall(inner)
    if cjk_chars:
        # Japanese kana or descriptive Chinese phrases (>= 4 CJK chars, or punctuation-rich,
        # or >= 2 CJK chars at a clause/opening boundary) are free-form acting directions.
        if _KANA_RE.search(inner) and len(cjk_chars) >= 2:
            return True
        if len(cjk_chars) >= 4:
            return True
        if any(sep in inner for sep in ("，", "、", ",", "·", " ")):
            return len(cjk_chars) >= 2
        return at_clause_boundary and len(cjk_chars) >= 2

    # English / Latin natural-language acting direction: multi-word lowercase/sentence-case phrase
    words = _ASCII_WORD_RE.findall(inner)
    if len(words) >= 2 and any(ch.islower() for ch in inner):
        return True
    return False


def _strip_director_brackets(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        prefix = text[: match.start()]
        at_boundary = bool(_CLAUSE_BOUNDARY_BEFORE_RE.search(prefix))
        return "" if is_drama3_director_bracket(match.group(0), at_clause_boundary=at_boundary) else match.group(0)

    return _GENERIC_BRACKET_RE.sub(_repl, text)

# Known XML / SSML / Drama-3 angle-bracket control tags (open, close, or self-closing)
_CONTROL_XML_TAG_NAMES: tuple[str, ...] = (
    "whisper",
    "soft",
    "slow",
    "fast",
    "breath",
    "breathy",
    "sigh",
    "exhale",
    "inhale",
    "emotion",
    "style",
    "prosody",
    "speak",
    "break",
    "emphasis",
    "say-as",
    "voice",
    "cue",
    "asmr",
    "speed",
    "pitch",
    "volume",
    "tone",
    "tender",
    "gentle",
    "quiet",
    "close",
    "lang",
    "phoneme",
    "sub",
    "mstts:express-as",
)

_CONTROL_XML_TAG_RE = re.compile(
    r"<\s*/?\s*(?:"
    + "|".join(re.escape(t) for t in sorted(_CONTROL_XML_TAG_NAMES, key=len, reverse=True))
    + r")(?:\s+[^<>]{0,160})?\s*/?\s*>",
    re.IGNORECASE,
)

_INLINE_SPACES_RE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_CJK_PUNCT_RE = re.compile(r"[ \t]+([。、，！？；：」』】）〉》…])")
_EXCESS_CJK_ELLIPSIS_RE = re.compile(r"…{3,}")


def normalize_voice_style(voice_style: str | None) -> str:
    """Normalize a voice style token into one of VOICE_STYLES."""
    raw = str(voice_style or "").strip().lower()
    if not raw:
        return "normal"
    if raw in _STYLE_ALIASES:
        return _STYLE_ALIASES[raw]
    compact = raw.replace("-", "_").replace(" ", "_")
    if compact in _STYLE_ALIASES:
        return _STYLE_ALIASES[compact]
    return "custom"


def normalize_delivery_cues(delivery_cues: Iterable[str] | str | None) -> tuple[str, ...]:
    """Normalize delivery cues from an iterable or comma-separated string."""
    if delivery_cues is None:
        return ()
    if isinstance(delivery_cues, str):
        raw_items = [part.strip() for part in re.split(r"[,，;；/]+", delivery_cues)]
    else:
        raw_items = [str(item or "").strip() for item in delivery_cues]

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not item:
            continue
        key = item.lower().replace("-", "_")
        if key not in seen:
            seen.add(key)
            cleaned.append(key)
    return tuple(cleaned)


def detect_text_language(text: str, language_hint: str = "") -> str:
    """Detect primary script family: 'ja', 'zh', or 'en'."""
    hint = str(language_hint or "").strip().lower()
    if _KANA_RE.search(text):
        return "ja"
    if hint.startswith(("ja", "jp")):
        return "ja"
    if _CJK_RE.search(text):
        return "zh"
    if hint.startswith(("zh", "cn")):
        return "zh"
    return "en"


def detect_tts_tag_dialect(provider_hint: str = "", tts_tag_dialect: str = "auto") -> str:
    """Resolve effective inline TTS tag dialect: 'fishaudio_drama3' or 'none'."""
    explicit = str(tts_tag_dialect or "auto").strip().lower()
    if explicit in ("none", "off", "false", "plain", "strip"):
        return "none"
    if explicit in ("fishaudio_drama3", "fishaudio", "drama3", "drama-3", "fish_s2", "s2"):
        return "fishaudio_drama3"

    hint = str(provider_hint or "").strip().lower()
    if not hint:
        return "none"
    for sub in _FISHAUDIO_SUBSTRINGS:
        if sub in hint:
            return "fishaudio_drama3"
    if _FISHAUDIO_TOKEN_RE.search(hint):
        return "fishaudio_drama3"
    return "none"


def is_whisper_hint_active(whisper_hint: bool | str | None) -> bool:
    if isinstance(whisper_hint, bool):
        return whisper_hint
    if whisper_hint is None:
        return False
    text = str(whisper_hint).strip().lower()
    if not text or text in _FALSY_HINTS:
        return False
    return True


_is_whisper_hint_active = is_whisper_hint_active


def soften_whisper_punctuation(text: str) -> str:
    """Soften harsh exclamation marks to prevent neural TTS modal-voice snap-back."""
    if not text:
        return ""
    softened = _FULLWIDTH_EXCL_RE.sub("…", text)
    softened = _ASCII_EXCL_RE.sub("...", softened)
    softened = _DUP_CJK_ELLIPSIS_RE.sub("…", softened)
    softened = _DUP_ASCII_ELLIPSIS_RE.sub("...", softened)
    return softened


def sanitize_text_for_subtitles(text: str) -> str:
    """Strip inline TTS & Drama-3 voice-director tags cleanly while preserving literary prose."""
    raw = str(text or "")
    if not raw:
        return ""
    cleaned = _CONTROL_XML_TAG_RE.sub("", raw)
    cleaned = _strip_director_brackets(cleaned)

    normalized_lines: list[str] = []
    for line in cleaned.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        compact = _INLINE_SPACES_RE.sub(" ", line)
        compact = _SPACE_BEFORE_CJK_PUNCT_RE.sub(r"\1", compact)
        compact = _EXCESS_CJK_ELLIPSIS_RE.sub("……", compact)
        normalized_lines.append(compact.strip())

    result = "\n".join(normalized_lines).strip()
    return result


sanitize_subtitle_text = sanitize_text_for_subtitles


def _soften_excl_preserving_drama3_brackets(text: str, *, preserve_double_ellipsis: bool = False) -> str:
    """Soften harsh exclamation marks outside `[...]` brackets without mangling director tags."""
    parts: list[str] = []
    last = 0
    for m in _GENERIC_BRACKET_RE.finditer(text):
        if m.start() > last:
            chunk = text[last : m.start()]
            if preserve_double_ellipsis:
                chunk = _FULLWIDTH_EXCL_RE.sub("…", chunk)
                chunk = _ASCII_EXCL_RE.sub("...", chunk)
            else:
                chunk = soften_whisper_punctuation(chunk)
            parts.append(chunk)
        parts.append(m.group(0))
        last = m.end()
    if last < len(text):
        tail = text[last:]
        if preserve_double_ellipsis:
            tail = _FULLWIDTH_EXCL_RE.sub("…", tail)
            tail = _ASCII_EXCL_RE.sub("...", tail)
        else:
            tail = soften_whisper_punctuation(tail)
        parts.append(tail)
    return "".join(parts)


def _has_author_drama3_opening(text: str) -> bool:
    """Return True when author already opened `text_spoken` with any Drama-3 `[...]` cue."""
    if _CONTROL_XML_TAG_RE.search(text):
        return False
    m = _LEADING_BRACKET_RE.match(text)
    if not m:
        return False
    return is_drama3_director_bracket(m.group(1), at_clause_boundary=True)


def format_text_for_tts_provider(
    text: str,
    voice_style: str = "normal",
    delivery_cues: Iterable[str] | str | None = (),
    whisper_hint: bool | str = "",
    emotion: str = "",
    provider_hint: str = "",
    enable_inline_tags: bool = True,
    *,
    tts_tag_dialect: str = "auto",
    language_hint: str = "",
) -> str:
    """Format spoken text with provider-appropriate whisper/breath inline cues.

    - For FishAudio / Drama-3 / S2 / Almoon / Syuan providers (when
      ``enable_inline_tags=True``):
      * If the author already opened ``text`` with Drama-3 ``[...]`` voice-director
        tags (e.g. ``[极度贴近耳廓的慵懒微醺气声...]`` or ``[whispering][warm sultry tipsy tone]``),
        preserves all author-crafted opening, inline micro-SFX (``[soft wet kiss]``,
        ``[gentle lip smack]``), and mid-line pivot tags verbatim without awkward
        double-stacking ``[耳语]<whisper>`` on top!
      * Otherwise injects flush whisper/breath/soft/slow tags while still preserving
        any mid-sentence inline ``[...]`` micro-SFX director tags intact.
    - For non-tag providers (``dialect="none"`` or ``enable_inline_tags=False``),
      strips any raw inline control tags so TTS never speaks markup aloud.
    """
    raw_text = str(text or "").strip()
    if not raw_text:
        return ""

    dialect = (
        detect_tts_tag_dialect(provider_hint, tts_tag_dialect)
        if enable_inline_tags
        else "none"
    )
    if dialect == "none":
        return sanitize_text_for_subtitles(raw_text)

    style = normalize_voice_style(voice_style)
    cues = normalize_delivery_cues(delivery_cues)
    emotion_key = str(emotion or "").strip().lower()
    whisper_active = (
        style == "whisper"
        or _is_whisper_hint_active(whisper_hint)
        or emotion_key in _WHISPER_EMOTIONS
        or "whisper" in cues
    )

    # Fast path: author explicitly crafted a Drama-3 `[...]` director opening -> pass verbatim!
    if _has_author_drama3_opening(raw_text):
        authored = raw_text
        if whisper_active or style == "soft_breath":
            authored = _soften_excl_preserving_drama3_brackets(
                authored, preserve_double_ellipsis=True
            )
        return authored

    # Otherwise strip only standardized outer XML wrappers (idempotency for auto-wrapped text)
    # while keeping any author-written inline `[...]` micro-SFX / pivot director tags intact!
    cleaned_for_drama3 = _CONTROL_XML_TAG_RE.sub("", raw_text)
    if _CONTROL_XML_TAG_RE.search(raw_text):
        cleaned_for_drama3 = _CONTROL_BRACKET_RE.sub("", cleaned_for_drama3)
    norm_lines: list[str] = []
    for line in cleaned_for_drama3.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        compact = _INLINE_SPACES_RE.sub(" ", line)
        compact = _SPACE_BEFORE_CJK_PUNCT_RE.sub(r"\1", compact)
        norm_lines.append(compact.strip())
    body = "\n".join(norm_lines).strip()
    if not body:
        return ""

    if whisper_active or style == "soft_breath":
        body = _soften_excl_preserving_drama3_brackets(body, preserve_double_ellipsis=False)

    lang_probe = sanitize_text_for_subtitles(body) or body
    lang = detect_text_language(lang_probe, language_hint=language_hint)

    prefix_tags: list[str] = []
    wrap_tags: list[str] = []

    def _add_prefix(tag: str) -> None:
        if tag and tag not in prefix_tags:
            prefix_tags.append(tag)

    def _add_wrap(tag: str) -> None:
        if tag and tag not in wrap_tags:
            wrap_tags.append(tag)

    if whisper_active:
        if lang == "ja":
            _add_prefix("[ひそひそ声]")
        elif lang == "zh":
            _add_prefix("[耳语]")
        _add_wrap("whisper")
    elif style == "soft_breath":
        _add_prefix("[exhale]")
        _add_wrap("soft")
    elif style == "tender_talk":
        _add_wrap("soft")

    for cue in cues:
        if cue in _PREFIX_CUE_MAP:
            _add_prefix(_PREFIX_CUE_MAP[cue])
        elif cue in _WRAP_CUE_MAP:
            _add_wrap(_WRAP_CUE_MAP[cue])

    # Apply nested wrapping tags from innermost to outermost so <whisper> stays outermost
    wrapped = body
    for tag in reversed(wrap_tags):
        wrapped = f"<{tag}>{wrapped}</{tag}>"

    prefix = "".join(prefix_tags)
    return f"{prefix}{wrapped}"


def resolve_provider_chain_for_style(
    voice_style: str = "normal",
    *,
    segment_provider_override: str = "",
    style_provider_map: Mapping[str, str | Iterable[str]] | None = None,
    primary_provider_id: str = "",
    fallback_provider_ids: Iterable[str] = (),
) -> list[str]:
    """Resolve ordered, deduplicated TTS provider IDs for a segment style.

    Priority order:
    1. ``segment_provider_override`` (per-segment explicit override)
    2. ``style_provider_map[voice_style]`` (style-specific voice/provider mapping)
    3. ``primary_provider_id`` (global primary TTS provider)
    4. ``fallback_provider_ids`` (ordered global failover chain)
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def _push(candidate: Any) -> None:
        if candidate is None:
            return
        if isinstance(candidate, str):
            pid = candidate.strip()
            if pid and pid not in seen:
                seen.add(pid)
                ordered.append(pid)
        elif isinstance(candidate, Iterable):
            for item in candidate:
                pid = str(item or "").strip()
                if pid and pid not in seen:
                    seen.add(pid)
                    ordered.append(pid)

    _push(segment_provider_override)

    if isinstance(style_provider_map, Mapping):
        raw_style = str(voice_style or "").strip()
        norm_style = normalize_voice_style(raw_style)
        for key in (raw_style, raw_style.lower(), norm_style):
            if key and key in style_provider_map:
                _push(style_provider_map[key])

    _push(primary_provider_id)
    _push(fallback_provider_ids)
    return ordered


__all__ = [
    "TTS_TAG_DIALECTS",
    "VOICE_STYLES",
    "detect_text_language",
    "detect_tts_tag_dialect",
    "format_text_for_tts_provider",
    "is_drama3_director_bracket",
    "is_whisper_hint_active",
    "normalize_delivery_cues",
    "normalize_voice_style",
    "resolve_provider_chain_for_style",
    "sanitize_subtitle_text",
    "sanitize_text_for_subtitles",
    "soften_whisper_punctuation",
]
