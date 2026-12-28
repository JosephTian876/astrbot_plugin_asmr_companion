"""Cinema-grade zero-drift bilingual .ass subtitle & .md script generator.

Produces sample-accurate ASS v4.00+ subtitles with soft glow blur, breathing
fade-in/fade-out, CJK-aware line wrapping, and QQ desktop/mobile safe margins,
plus a clean human-readable Markdown bilingual script export.

Zero AstrBot imports, zero logging/print calls, zero external dependencies.
"""

from __future__ import annotations

import math
from typing import Iterable

from .binaural_dsp import SegmentTiming
from .models import AsmrStoryboard, SubtitleStyleConfig
from .vocal_cues import sanitize_text_for_subtitles

_NO_LINE_START_PUNCT = set("。、，！？；：」』】）〉》…—.,!?;:)]}")
_PREFERRED_BREAK_PUNCT = set("。、，！？；：…—.,!?;: ")


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds into ASS H:MM:SS.cc timestamp rounded to centiseconds."""
    clamped = max(0.0, float(seconds))
    total_cs = int(round(clamped * 100.0))
    cs = total_cs % 100
    total_s = total_cs // 100
    sec = total_s % 60
    total_m = total_s // 60
    minute = total_m % 60
    hour = total_m // 60
    return f"{hour}:{minute:02d}:{sec:02d}.{cs:02d}"


def format_md_timestamp(seconds: float) -> str:
    """Format seconds into clean MM:SS.t script timestamp."""
    clamped = max(0.0, float(seconds))
    mins = int(clamped // 60)
    rem = clamped - (mins * 60)
    return f"{mins:02d}:{rem:04.1f}"


def escape_ass_text(text: str) -> str:
    """Neutralize ASS override blocks and escapes while preserving intentional line breaks."""
    cleaned = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("{", "｛").replace("}", "｝").replace("\\", "＼")
    return cleaned.replace("\n", r"\N")


def _char_visual_width(ch: str) -> float:
    code = ord(ch)
    if code < 0x80:
        return 0.55
    return 1.0


def wrap_cjk_text(text: str, max_units: int = 26) -> str:
    """Wrap CJK/bilingual text cleanly without leading punctuation orphans."""
    raw = str(text or "").strip()
    if not raw or max_units <= 0:
        return raw

    out_paragraphs: list[str] = []
    for paragraph in raw.replace("\r\n", "\n").split("\n"):
        p = paragraph.strip()
        if not p:
            continue
        lines: list[str] = []
        buf: list[str] = []
        width = 0.0
        last_break_idx = -1

        for ch in p:
            cw = _char_visual_width(ch)
            if width + cw > float(max_units) and buf:
                if ch in _NO_LINE_START_PUNCT:
                    # Keep closing punctuation on the current line instead of orphaning it
                    buf.append(ch)
                    lines.append("".join(buf).strip())
                    buf = []
                    width = 0.0
                    last_break_idx = -1
                    continue
                if last_break_idx >= max(1, len(buf) // 2):
                    lines.append("".join(buf[: last_break_idx + 1]).strip())
                    rem = buf[last_break_idx + 1 :]
                    buf = rem
                    width = sum(_char_visual_width(c) for c in buf)
                    last_break_idx = -1
                else:
                    lines.append("".join(buf).strip())
                    buf = []
                    width = 0.0
                    last_break_idx = -1
                if ch == " ":
                    continue
            buf.append(ch)
            width += cw
            if ch in _PREFERRED_BREAK_PUNCT:
                last_break_idx = len(buf) - 1

        if buf:
            lines.append("".join(buf).strip())
        out_paragraphs.append("\n".join(line for line in lines if line))
    return "\n".join(out_paragraphs)


def _pan_label_zh(pan_start: float, pan_end: float) -> str:
    def _side(deg: float) -> str:
        if deg <= -20.0:
            return f"左耳 {abs(deg):.0f}°"
        if deg >= 20.0:
            return f"右耳 {abs(deg):.0f}°"
        return "居中"

    if abs(pan_end - pan_start) >= 12.0:
        return f"{_side(pan_start)} → {_side(pan_end)}"
    return _side(0.5 * (pan_start + pan_end))


def _sanitize_ass_header_field(value: str, *, strip_commas: bool = False) -> str:
    """Strip newlines/control chars (and commas in Style fields) to prevent ASS injection."""
    text = str(value or "").replace("\r", " ").replace("\n", " ").replace("\x00", "")
    if strip_commas:
        text = text.replace(",", " ")
    return " ".join(text.split())


def _sanitize_ass_color(value: str, fallback: str) -> str:
    """Enforce valid ASS hex color (&H followed by 6 or 8 hex digits) to prevent Style injection."""
    raw = str(value or "").strip()
    if (
        len(raw) in (8, 10)
        and raw.startswith(("&H", "&h"))
        and all(ch in "0123456789abcdefABCDEF" for ch in raw[2:])
    ):
        return f"&H{raw[2:].upper()}"
    return fallback


def generate_ass_subtitles(
    timings: Iterable[SegmentTiming],
    style: SubtitleStyleConfig | None = None,
    *,
    title: str = "陪伴ASMR",
) -> str:
    """Generate complete ASS v4.00+ subtitle content from sample-accurate timings."""
    cfg = style or SubtitleStyleConfig()
    timing_list = list(timings)
    safe_title = _sanitize_ass_header_field(title) or "陪伴ASMR"
    safe_font_primary = (
        _sanitize_ass_header_field(cfg.font_primary, strip_commas=True) or "Noto Sans CJK SC"
    )
    safe_font_secondary = (
        _sanitize_ass_header_field(cfg.font_secondary, strip_commas=True) or "Microsoft YaHei"
    )

    bilingual = cfg.mode in ("bilingual_jp_zh", "bilingual_zh_jp")
    # Place top track cleanly above secondary track with breathing room
    top_margin_v = (
        cfg.safe_margin_v + cfg.font_size_secondary + 18
        if bilingual
        else cfg.safe_margin_v
    )
    bottom_margin_v = cfg.safe_margin_v

    sec_outline = max(0.0, round(cfg.outline_width * 0.75, 2))
    sec_shadow = max(0.0, round(cfg.shadow_depth * 0.80, 2))
    primary_color = _sanitize_ass_color(cfg.primary_color_ass, "&H00F8FAFC")
    secondary_color = _sanitize_ass_color(cfg.secondary_color_ass, "&H00D8DEE9")
    outline_color = _sanitize_ass_color(cfg.outline_color_ass, "&H55101624")
    back_color = _sanitize_ass_color(cfg.back_color_ass, "&H70090D18")

    header_lines = [
        "[Script Info]",
        f"Title: {safe_title}",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: PrimaryLine,{safe_font_primary},{cfg.font_size_primary},"
            f"{primary_color},{primary_color},"
            f"{outline_color},{back_color},"
            f"0,0,0,0,100,100,0.8,0,1,{cfg.outline_width:.2f},{cfg.shadow_depth:.2f},"
            f"2,{cfg.safe_margin_h},{cfg.safe_margin_h},{top_margin_v},1"
        ),
        (
            f"Style: SecondaryLine,{safe_font_secondary},{cfg.font_size_secondary},"
            f"{secondary_color},{secondary_color},"
            f"{outline_color},{back_color},"
            f"0,0,0,0,100,100,0.5,0,1,{sec_outline:.2f},{sec_shadow:.2f},"
            f"2,{cfg.safe_margin_h},{cfg.safe_margin_h},{bottom_margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    if cfg.mode == "off":
        return "\n".join(header_lines) + "\n"

    override_tag = f"{{\\fad({cfg.fade_in_ms},{cfg.fade_out_ms})\\blur{cfg.blur:.1f}}}"
    secondary_max_units = max(14, int(round(cfg.max_chars_per_line * 1.25)))

    events: list[str] = []
    for idx, item in enumerate(timing_list):
        start_s = max(0.0, float(item.start_sec))
        raw_end = float(item.end_sec)
        if idx + 1 < len(timing_list):
            next_start = max(0.0, float(timing_list[idx + 1].start_sec))
            if raw_end > next_start > start_s:
                raw_end = next_start
        # Ensure minimum readable duration >= 0.05s so ASS start < end strictly
        end_s = max(start_s + 0.05, raw_end)
        t_start = format_ass_timestamp(start_s)
        t_end = format_ass_timestamp(end_s)

        clean_primary = sanitize_text_for_subtitles(item.text_primary)
        clean_secondary = sanitize_text_for_subtitles(item.text_secondary)
        primary_wrapped = escape_ass_text(
            wrap_cjk_text(clean_primary, max_units=cfg.max_chars_per_line)
        )
        secondary_wrapped = escape_ass_text(
            wrap_cjk_text(clean_secondary, max_units=secondary_max_units)
        )

        if cfg.mode == "bilingual_jp_zh":
            if primary_wrapped:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},PrimaryLine,,0,0,0,,{override_tag}{primary_wrapped}"
                )
            if secondary_wrapped:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},SecondaryLine,,0,0,0,,{override_tag}{secondary_wrapped}"
                )
        elif cfg.mode == "bilingual_zh_jp":
            top_text = secondary_wrapped or primary_wrapped
            bot_text = primary_wrapped if secondary_wrapped else ""
            if top_text:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},PrimaryLine,,0,0,0,,{override_tag}{top_text}"
                )
            if bot_text:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},SecondaryLine,,0,0,0,,{override_tag}{bot_text}"
                )
        elif cfg.mode == "primary_only":
            if primary_wrapped:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},PrimaryLine,,0,0,0,,{override_tag}{primary_wrapped}"
                )
        elif cfg.mode == "secondary_only":
            chosen = secondary_wrapped or primary_wrapped
            if chosen:
                events.append(
                    f"Dialogue: 0,{t_start},{t_end},PrimaryLine,,0,0,0,,{override_tag}{chosen}"
                )

    return "\n".join(header_lines + events) + "\n"


def export_bilingual_markdown(
    storyboard: AsmrStoryboard,
    timings: Iterable[SegmentTiming],
    *,
    total_duration_sec: float | None = None,
) -> str:
    """Export a clean, readable Markdown bilingual ASMR script with cues."""
    timing_list = list(timings)
    dur = (
        float(total_duration_sec)
        if total_duration_sec is not None
        else (timing_list[-1].end_sec if timing_list else 0.0)
    )
    dur_mins = int(math.floor(dur / 60.0))
    dur_secs = dur - dur_mins * 60.0

    lines: list[str] = [f"# {storyboard.title}", ""]
    if storyboard.subtitle:
        lines.extend([f"> {storyboard.subtitle}", ""])

    lines.append("## 制作信息")
    lines.append(f"- **预设配方**：`{storyboard.preset_id}`")
    if storyboard.role_name:
        lines.append(f"- **演出角色**：{storyboard.role_name}")
    lines.append(f"- **语言搭配**：`{storyboard.language_pair}`")
    lines.append(f"- **分镜总数**：{len(timing_list)} 句")
    lines.append(f"- **实际总时长**：{dur_mins:02d}:{dur_secs:04.1f}")
    lines.extend(["", "## 双语分镜台本", ""])

    for item in timing_list:
        ts_span = f"[{format_md_timestamp(item.start_sec)} – {format_md_timestamp(item.end_sec)}]"
        pan_desc = _pan_label_zh(item.pan_start_deg, item.pan_end_deg)
        clean_primary = sanitize_text_for_subtitles(item.text_primary)
        clean_secondary = sanitize_text_for_subtitles(item.text_secondary)
        lines.append(
            f"### #{item.index + 1:02d} {ts_span} · 🎧 {pan_desc} · {item.distance_m:.2f}m · `{item.emotion}`"
        )
        lines.append("")
        lines.append(clean_primary)
        if clean_secondary:
            lines.append("")
            lines.append(f"> {clean_secondary}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "escape_ass_text",
    "export_bilingual_markdown",
    "format_ass_timestamp",
    "format_md_timestamp",
    "generate_ass_subtitles",
    "wrap_cjk_text",
]
