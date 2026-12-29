"""AstrBot plugin entry for 「陪伴ASMR 2.0」 (astrbot_plugin_asmr_companion).

Provides:
- Native AstrBot Star lifecycle (initialize / terminate)
- 8 concise LLM FunctionTools (asmr_list_sound_assets, asmr_generate_sound_cue,
  asmr_create_video, asmr_job_status, asmr_manage_job, asmr_rerecord_segment,
  asmr_regenerate_cover, asmr_list_presets)
- Native Multi-TTS failover + whisper/breath vocal cue routing (zero secret scraping)
- 3D Apache-2.0 Neumann KU100 HRIR + DVF + constant ASMR M/S carving & 4-tier sound library
- Async render queue with SQLite WAL checkpoint resume & QQ/chat delivery
- Pure-dict CEP v2.5 bridge (100% standalone-safe, zero ghost state)
- Complete REST + SSE Web API (AstrBot Dashboard routes + embedded aiohttp server)

ZERO stdlib logging, ZERO print(), ZERO __del__, ZERO direct blocking I/O in async def.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

if __package__:
    from .asmr_companion import (
        PLUGIN_DISPLAY_NAME,
        PLUGIN_ID,
        __version__ as PLUGIN_VERSION,
    )
    from .asmr_companion.astrbot_host._log import logger
    from .asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
    from .asmr_companion.astrbot_host.config_manager import (
        AsmrConfigManager,
        build_t2a_configs_from_plugin_config,
    )
    from .asmr_companion.astrbot_host.job_runner import (
        AsmrJobRunner,
        JobConflictError,
        JobNotFoundError,
        PluginDisabledError,
        parse_delivery_cues_arg,
    )
    from .asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
    from .asmr_companion.astrbot_host.web_api import (
        DEFAULT_WEB_PORT,
        AsmrWebRouter,
        AsmrWebServer,
        register_dashboard_routes,
        unregister_dashboard_routes,
    )
    from .asmr_companion.core.job_store import AsmrJobStore
    from .asmr_companion.core.models import (
        BUILTIN_PRESETS,
        VISUAL_THEMES,
        list_presets,
    )
    from .asmr_companion.core.sound_assets import SoundAssetLibrary
    from .asmr_companion.core.t2a_providers import generate_t2a_with_failover
else:
    from asmr_companion import (
        PLUGIN_DISPLAY_NAME,
        PLUGIN_ID,
        __version__ as PLUGIN_VERSION,
    )
    from asmr_companion.astrbot_host._log import logger
    from asmr_companion.astrbot_host.cep_bridge import AsmrCepBridge
    from asmr_companion.astrbot_host.config_manager import (
        AsmrConfigManager,
        build_t2a_configs_from_plugin_config,
    )
    from asmr_companion.astrbot_host.job_runner import (
        AsmrJobRunner,
        JobConflictError,
        JobNotFoundError,
        PluginDisabledError,
        parse_delivery_cues_arg,
    )
    from asmr_companion.astrbot_host.tts_adapter import MultiTtsAdapter
    from asmr_companion.astrbot_host.web_api import (
        DEFAULT_WEB_PORT,
        AsmrWebRouter,
        AsmrWebServer,
        register_dashboard_routes,
        unregister_dashboard_routes,
    )
    from asmr_companion.core.job_store import AsmrJobStore
    from asmr_companion.core.models import (
        BUILTIN_PRESETS,
        VISUAL_THEMES,
        list_presets,
    )
    from asmr_companion.core.sound_assets import SoundAssetLibrary
    from asmr_companion.core.t2a_providers import generate_t2a_with_failover

_PLUGIN_ROOT = Path(__file__).resolve().parent

try:
    from astrbot.api.event import AstrMessageEvent, filter
    from astrbot.api.star import Context, Star, StarTools, register

    _HAS_ASTRBOT = True
except ModuleNotFoundError as _exc:
    if _exc.name != "astrbot":
        raise
    _HAS_ASTRBOT = False

    class Context:  # type: ignore[no-redef]
        pass

    class Star:  # type: ignore[no-redef]
        def __init__(self, context: Any = None, config: Any = None) -> None:
            self.context = context
            self.config = config or {}

    class StarTools:  # type: ignore[no-redef]
        @staticmethod
        def get_data_dir(plugin_name: str = PLUGIN_ID) -> Path:
            return _PLUGIN_ROOT / "data" / plugin_name

    class AstrMessageEvent:  # type: ignore[no-redef]
        unified_msg_origin: str = ""

        def get_sender_id(self) -> str:
            return ""

    class _FilterStub:
        @staticmethod
        def llm_tool(name: str | None = None, **kwargs: Any):
            def _decorator(fn: Any) -> Any:
                return fn

            return _decorator

    filter = _FilterStub()  # type: ignore[assignment]

    def register(*args: Any, **kwargs: Any):  # type: ignore[no-redef]
        def _decorator(cls: Any) -> Any:
            return cls

        return _decorator


def _resolve_data_dir(plugin_name: str) -> Path:
    try:
        raw = StarTools.get_data_dir(plugin_name)
        if raw:
            return Path(raw)
    except Exception:
        pass
    return _PLUGIN_ROOT / "data" / plugin_name


def _event_identity(event: Any) -> tuple[str, str]:
    owner_id = ""
    session_umo = ""
    if event is None:
        return owner_id, session_umo
    get_sender = getattr(event, "get_sender_id", None)
    if callable(get_sender):
        try:
            owner_id = str(get_sender() or "").strip()
        except Exception:
            owner_id = ""
    session_umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
    return owner_id, session_umo


def _safe_is_admin(event: Any) -> bool:
    if event is None:
        return False
    fn = getattr(event, "is_admin", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _coerce_opt_float(val: Any, default: float) -> float:
    """Coerce an optional numeric tool argument, mapping None/blank to ``default``."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, str) and not val.strip():
        return default
    return float(val)


_SEGMENTS_KEY_ARRAY_RE = re.compile(r'"segments"\s*:\s*\[', re.IGNORECASE)


_KNOWN_PRESET_IDS: frozenset[str] = frozenset({*BUILTIN_PRESETS.keys(), "custom"})
_LLM_ASSET_LIST_LIMIT = 30
_FENCED_JSON_RE = re.compile(r"^```(?:json)?\s*([\s\S]*?)\s*```$", re.IGNORECASE)
_SPILLED_TOOL_ARG_KEY_RE = re.compile(
    r"(?:^|[,{\s\"'\\])(?:\\?\"|')?"
    r"(title|target_duration_min|visual_theme|preset_id|language_pair|auto_deliver|"
    r"mix_mode|room_preset|allow_long_pauses|audio_layers_json|foley_cues_json|segments_json)"
    r"(?:\\?\"|')?\s*:"
)


def _parse_tolerant_json_payload(raw: Any) -> tuple[Any, str]:
    """Parse JSON tool payload tolerating native containers and proxy-spilled trailing args.

    Returns ``(parsed_object, trailing_remainder)``. Handles:
    - Native ``list`` / ``dict`` / ``Mapping`` passed directly by tool runners.
    - Standard JSON strings (including optional markdown code fences or double-encoded JSON).
    - Truncated/unclosed-quote proxy payloads where valid JSON is immediately followed by
      spilled sibling arguments (e.g. ``[...}],target_duration_min:5,title:``), recovered
      via ``json.JSONDecoder().raw_decode()``.
    """
    if isinstance(raw, list):
        return raw, ""
    if isinstance(raw, dict):
        return raw, ""
    if isinstance(raw, Mapping):
        return dict(raw), ""

    text = str(raw if raw is not None else "").strip()
    if not text:
        raise json.JSONDecodeError("JSON 内容为空", "", 0)

    fenced = _FENCED_JSON_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as first_exc:
        stripped = text.lstrip()
        try:
            parsed, end_idx = json.JSONDecoder().raw_decode(stripped)
        except json.JSONDecodeError:
            raise first_exc from None
        remainder = stripped[end_idx:]
        if isinstance(parsed, str) and parsed.lstrip().startswith(("[", "{")):
            try:
                inner, inner_rem = _parse_tolerant_json_payload(parsed)
                return inner, (inner_rem or remainder)
            except json.JSONDecodeError:
                pass
        return parsed, remainder

    if isinstance(parsed, str) and parsed.lstrip().startswith(("[", "{")):
        try:
            inner, inner_rem = _parse_tolerant_json_payload(parsed)
            return inner, inner_rem
        except json.JSONDecodeError:
            pass
    return parsed, ""


def _clean_spilled_value(raw_val: str) -> str:
    """Clean a raw value fragment recovered from proxy-spilled trailing tool kwargs."""
    val = str(raw_val or "").strip()
    if not val:
        return ""

    if val.startswith('\\"'):
        body = val[2:]
        end_pos = body.find('\\"')
        if end_pos != -1:
            body = body[:end_pos]
        else:
            body = body.rstrip(" \t\r\n,}])\\\"'")
        val = body.replace('\\"', '"').replace("\\\\", "\\")
    elif val.startswith('"'):
        body = val[1:]
        trimmed = body.rstrip(" \t\r\n,}]")
        if trimmed.endswith('"') and not trimmed.endswith('\\"'):
            body = trimmed[:-1]
        else:
            body = trimmed.rstrip(" \t\r\n,}]\"")
        val = body.replace('\\"', '"').replace("\\\\", "\\")
    elif val.startswith("'"):
        body = val[1:]
        trimmed = body.rstrip(" \t\r\n,}]")
        if trimmed.endswith("'"):
            body = trimmed[:-1]
        else:
            body = trimmed.rstrip(" \t\r\n,}]'")
        val = body.replace("\\'", "'").replace("\\\\", "\\")
    else:
        val = val.rstrip(" \t\r\n,}]\"'\\")

    return val.replace("\r", " ").replace("\n", " ").replace("\x00", "").strip()


def _extract_spilled_tool_kwargs(remainder: str) -> dict[str, Any]:
    """Safely recover whitelisted kwargs spilled after a valid JSON payload."""
    text = str(remainder or "").strip()
    if not text:
        return {}

    matches = list(_SPILLED_TOOL_ARG_KEY_RE.finditer(text))
    if not matches:
        return {}

    recovered: dict[str, Any] = {}
    for idx, match in enumerate(matches):
        key = match.group(1)
        val_start = match.end()
        val_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        raw_val = _clean_spilled_value(text[val_start:val_end])
        if not raw_val:
            continue

        if key == "title":
            clean_title = raw_val[:120].strip()
            if clean_title:
                recovered["title"] = clean_title
        elif key == "target_duration_min":
            try:
                num = float(raw_val)
                if math.isfinite(num) and num > 0.0:
                    recovered["target_duration_min"] = num
            except (TypeError, ValueError):
                pass
        elif key == "visual_theme":
            norm_theme = raw_val.lower()
            if norm_theme in VISUAL_THEMES:
                recovered["visual_theme"] = norm_theme
        elif key == "preset_id":
            norm_preset = raw_val.lower()
            if norm_preset in _KNOWN_PRESET_IDS:
                recovered["preset_id"] = norm_preset
    return recovered


def _salvage_truncated_segments_json(raw: Any) -> list[dict[str, Any]]:
    """Salvage complete segment objects from a truncated JSON array string."""
    if not isinstance(raw, str):
        return []
    text = raw.strip()
    if not text:
        return []
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)(?:```|$)", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    seg_match = _SEGMENTS_KEY_ARRAY_RE.search(text)
    arr_pos = (seg_match.end() - 1) if seg_match is not None else text.find("[")
    if arr_pos == -1:
        return []
    decoder = json.JSONDecoder()
    idx = arr_pos + 1
    n = len(text)
    salvaged: list[dict[str, Any]] = []
    while idx < n:
        while idx < n and text[idx] in " \t\r\n,":
            idx += 1
        if idx >= n or text[idx] == "]":
            break
        try:
            obj, end_idx = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict) and str(obj.get("text_spoken") or "").strip():
            salvaged.append(obj)
        idx = end_idx
    return salvaged


_parse_delivery_cues_arg = parse_delivery_cues_arg


def _assemble_acts_payload(
    raw_acts: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], str]:
    """Assemble multi-act segmented script JSON with fault tolerance and foley index offsetting.

    Accepts ``acts_json`` as a list of segment lists ``[[seg, ...], ...]`` or a list of
    act objects ``[{"act_title": "...", "segments": [...], "foley_cues": [...]}, ...]``.
    Returns ``(merged_segments, shifted_foley_cues, assembly_warnings, remainder)``.
    """
    remainder = ""
    try:
        parsed, remainder = _parse_tolerant_json_payload(raw_acts)
    except json.JSONDecodeError:
        # Salvage top-level complete elements if the outer acts array was truncated
        if not isinstance(raw_acts, str):
            raise
        text = raw_acts.strip()
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)(?:```|$)", text, re.IGNORECASE)
        if fenced:
            text = fenced.group(1).strip()
        arr_pos = text.find("[")
        if arr_pos == -1:
            raise
        decoder = json.JSONDecoder()
        idx = arr_pos + 1
        n = len(text)
        salvaged_acts: list[Any] = []
        while idx < n:
            while idx < n and text[idx] in " \t\r\n,":
                idx += 1
            if idx >= n or text[idx] == "]":
                break
            try:
                elem, end_idx = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                # Try salvaging complete segments inside the trailing truncated act
                tail_segs = _salvage_truncated_segments_json(text[idx:])
                if tail_segs:
                    salvaged_acts.append(tail_segs)
                break
            salvaged_acts.append(elem)
            idx = end_idx
        if not salvaged_acts:
            raise
        parsed = salvaged_acts

    if isinstance(parsed, Mapping) and isinstance(parsed.get("acts"), list):
        acts_list = parsed["acts"]
    elif isinstance(parsed, list):
        acts_list = parsed
    else:
        raise ValueError("acts_json 必须为分幕数组（或包含 acts 数组的对象）")

    merged_segments: list[dict[str, Any]] = []
    shifted_cues: list[dict[str, Any]] = []
    warnings: list[str] = []

    for act_idx, act_item in enumerate(acts_list):
        act_segs_raw: Any = None
        act_cues_raw: Any = None
        if isinstance(act_item, list):
            act_segs_raw = act_item
        elif isinstance(act_item, Mapping):
            act_segs_raw = act_item.get("segments")
            act_cues_raw = act_item.get("foley_cues")
            if isinstance(act_segs_raw, str):
                try:
                    act_segs_raw, _ = _parse_tolerant_json_payload(act_segs_raw)
                except json.JSONDecodeError:
                    act_segs_raw = _salvage_truncated_segments_json(act_segs_raw)
        elif isinstance(act_item, str):
            try:
                act_segs_raw, _ = _parse_tolerant_json_payload(act_item)
            except json.JSONDecodeError:
                act_segs_raw = _salvage_truncated_segments_json(act_item)

        if not isinstance(act_segs_raw, list) or not act_segs_raw:
            warnings.append(f"第 {act_idx + 1} 幕无有效分镜，已自动跳过")
            continue

        local_to_global: dict[int, int] = {}
        valid_global_indices: list[int] = []
        for local_idx, seg_raw in enumerate(act_segs_raw):
            if not isinstance(seg_raw, Mapping):
                continue
            if not str(seg_raw.get("text_spoken") or "").strip():
                continue
            seg_copy = dict(seg_raw)
            global_idx = len(merged_segments)
            seg_copy["index"] = global_idx
            merged_segments.append(seg_copy)
            local_to_global[local_idx] = global_idx
            valid_global_indices.append(global_idx)

        if not valid_global_indices:
            warnings.append(f"第 {act_idx + 1} 幕缺少有效台词，已自动跳过")
            continue

        def _remap_act_seg_index(raw_local_idx: Any, *, field_name: str) -> int | None:
            try:
                loc = int(raw_local_idx)
            except (TypeError, ValueError):
                return None
            if loc < 0:
                warnings.append(
                    f"第 {act_idx + 1} 幕 foley_cue {field_name}={loc} 为负数，已忽略该非法锚点"
                )
                return None
            if loc in local_to_global:
                return local_to_global[loc]
            if loc < len(act_segs_raw):
                for cand in range(loc + 1, len(act_segs_raw)):
                    if cand in local_to_global:
                        return local_to_global[cand]
                return valid_global_indices[-1]
            warnings.append(
                f"第 {act_idx + 1} 幕 foley_cue {field_name}={loc} 越界，已收敛至本幕末句"
            )
            return valid_global_indices[-1]

        if isinstance(act_cues_raw, list):
            for cue_raw in act_cues_raw:
                if not isinstance(cue_raw, Mapping):
                    continue
                cue_copy = dict(cue_raw)
                skip_cue = False
                if cue_copy.get("anchor_segment_index") not in (None, ""):
                    mapped_anchor = _remap_act_seg_index(
                        cue_copy["anchor_segment_index"],
                        field_name="anchor_segment_index",
                    )
                    if mapped_anchor is None:
                        skip_cue = True
                    else:
                        cue_copy["anchor_segment_index"] = mapped_anchor
                if not skip_cue and cue_copy.get("span_end_segment_index") not in (None, ""):
                    mapped_end = _remap_act_seg_index(
                        cue_copy["span_end_segment_index"],
                        field_name="span_end_segment_index",
                    )
                    if mapped_end is None:
                        cue_copy.pop("span_end_segment_index", None)
                    else:
                        anchor_val = cue_copy.get("anchor_segment_index")
                        if isinstance(anchor_val, int) and mapped_end < anchor_val:
                            mapped_end = anchor_val
                        cue_copy["span_end_segment_index"] = mapped_end
                if not skip_cue:
                    shifted_cues.append(cue_copy)

    if not merged_segments:
        raise ValueError("acts_json 中未解析出任何有效分镜")
    return merged_segments, shifted_cues, warnings, remainder


def _compact_llm_asset_item(asset: Any) -> dict[str, Any]:
    """Project a SoundAsset into a compact LLM-friendly dict with zero acoustic signal loss.

    Keeps ``asset_id``, ``title_zh`` (falling back to ``title_en`` only if ``title_zh`` is
    blank), ``category``, ``spatial_mode``, ``source``, ``duration_sec`` (when known), and
    compact non-redundant ``tags``; emits ``default_mirror_ears`` / ``ready`` only when
    non-default and omits noisy ``license`` / redundant ``title_en`` / attribution essays.
    """
    title_zh = str(asset.title_zh or "").strip()
    title_en = str(asset.title_en or "").strip()
    item: dict[str, Any] = {
        "asset_id": asset.asset_id,
        "title_zh": title_zh or title_en or asset.asset_id,
        "category": asset.category,
        "spatial_mode": asset.spatial_mode,
        "source": asset.source,
    }
    raw_dur = (
        asset.metadata.get("duration_sec")
        if isinstance(asset.metadata, Mapping)
        else None
    )
    if raw_dur is not None:
        try:
            dur_val = float(raw_dur)
            if math.isfinite(dur_val) and dur_val > 0.0:
                item["duration_sec"] = round(dur_val, 1)
        except (TypeError, ValueError):
            pass
    raw_tags = asset.tags_zh or asset.tags_en
    compact_tags: list[str] = []
    title_lower = item["title_zh"].lower()
    for raw_tag in raw_tags:
        tag = str(raw_tag).strip()
        if not tag or tag.lower() in title_lower or tag in compact_tags:
            continue
        compact_tags.append(tag)
        if len(compact_tags) >= 3:
            break
    if compact_tags:
        item["tags"] = compact_tags
    if asset.default_mirror_ears:
        item["default_mirror_ears"] = True
    if not asset.ready:
        item["ready"] = False
    return item


@register(
    PLUGIN_ID,
    "JosephTian876",
    "陪伴ASMR 2.0 · 3D 纽曼 KU100 近场双耳 + 恒定环境音 M/S 频谱让位 + 四源声景与触发音库 + 自主导演与 CEP v2.5 工坊",
    PLUGIN_VERSION,
    "https://github.com/JosephTian876/astrbot_plugin_asmr_companion",
)
class AsmrCompanionPlugin(Star):
    """Main AstrBot Star plugin for 「陪伴ASMR」."""

    def __init__(
        self,
        context: Context | None = None,
        config: Mapping[str, Any] | None = None,
        *,
        data_dir: str | Path | None = None,
        web_port: int = DEFAULT_WEB_PORT,
        start_embedded_server: bool = True,
    ) -> None:
        super().__init__(context)
        self._astrbot_config = config
        self._start_embedded_server = bool(start_embedded_server)
        self._web_port = int(web_port)
        self._terminated = False
        self._cep_retry_task: asyncio.Task[Any] | None = None
        self._registered_dashboard_routes: list[str] = []

        self.data_dir = Path(data_dir) if data_dir is not None else _resolve_data_dir(PLUGIN_ID)
        self.workspace_dir = self.data_dir / "workspace"
        self.config_manager = AsmrConfigManager(
            astrbot_config=config,
            persist_path=self.data_dir / "config_snapshot.json",
            schema_path=_PLUGIN_ROOT / "_conf_schema.json",
        )
        self.job_store = AsmrJobStore(self.workspace_dir / "asmr_jobs.sqlite3")
        self.sound_library = SoundAssetLibrary(self.workspace_dir / "sound_library")
        self.tts_adapter = MultiTtsAdapter(
            context=self.context,
            config_getter=self.config_manager.get_config,
            temp_dir=self.workspace_dir / "tts_tmp",
        )
        self.cep_bridge = AsmrCepBridge(
            plugin=self,
            config_manager=self.config_manager,
            context=self.context,
            status_provider=self._cep_panel_metrics,
        )
        self.job_runner = AsmrJobRunner(
            workspace_dir=self.workspace_dir,
            job_store=self.job_store,
            tts_adapter=self.tts_adapter,
            config_manager=self.config_manager,
            sound_library=self.sound_library,
            cep_bridge=self.cep_bridge,
            context=self.context,
            llm_scripter=self._invoke_script_llm,
        )
        self.web_router = AsmrWebRouter(
            plugin_root=_PLUGIN_ROOT,
            workspace_dir=self.workspace_dir,
            config_manager=self.config_manager,
            job_store=self.job_store,
            job_runner=self.job_runner,
            tts_adapter=self.tts_adapter,
            cep_bridge=self.cep_bridge,
            sound_library=self.sound_library,
        )
        self.web_server = AsmrWebServer(
            self.web_router,
            host="127.0.0.1",
            port=self._web_port,
        )
        self.config_manager.add_change_listener(self._on_config_changed)
        self._registered_dashboard_routes = register_dashboard_routes(
            self.context, self.web_router
        )

    def _on_config_changed(self, snapshot: dict[str, dict[str, Any]]) -> Any:
        """Invalidate cached probes, reconcile CEP live toggle, and wake queued jobs."""
        self.web_router.invalidate_runtime_probe_cache()
        cep_enabled = bool(
            snapshot.get("cep", {}).get("enable_cep_integration", True)
        )
        if not cep_enabled and self.cep_bridge.is_connected:
            self.cep_bridge.detach(mark_terminated=False)
        elif cep_enabled and not self.cep_bridge.is_connected and not self._terminated:
            self.cep_bridge.try_attach()
        return self.job_runner.notify_config_updated()

    def _cep_panel_metrics(self) -> dict[str, Any]:
        return {
            "active_jobs": self.job_runner.active_job_count(),
            "queued_or_active": self.job_runner.queued_or_active_count(),
            "web_port": self.web_server.bound_port,
        }

    async def _invoke_script_llm(self, system_prompt: str, user_prompt: str) -> str:
        """Invoke configured script LLM provider (or current default chat provider)."""
        ctx = self.context
        if ctx is None:
            return ""
        cfg = self.config_manager.get_config()
        configured_pid = str(
            cfg.get("general", {}).get("script_llm_provider_id") or ""
        ).strip()

        providers_to_try: list[Any] = []
        if configured_pid:
            matched_prov: Any = None
            has_catalog = False
            get_all_llms = getattr(ctx, "get_all_providers", None)
            if callable(get_all_llms):
                has_catalog = True
                try:
                    for cand in get_all_llms() or ():
                        cand_id = ""
                        meta_fn = getattr(cand, "meta", None)
                        if callable(meta_fn):
                            try:
                                cand_id = str(getattr(meta_fn(), "id", "") or "").strip()
                            except Exception:
                                cand_id = ""
                        if not cand_id:
                            cfg_map = getattr(cand, "provider_config", None)
                            if isinstance(cfg_map, Mapping):
                                cand_id = str(cfg_map.get("id") or "").strip()
                        if not cand_id:
                            cand_id = str(getattr(cand, "id", "") or "").strip()
                        if cand_id == configured_pid:
                            matched_prov = cand
                            break
                except Exception:
                    pass
            if matched_prov is None:
                pm = getattr(ctx, "provider_manager", None)
                inst_map = getattr(pm, "inst_map", None) if pm is not None else None
                if isinstance(inst_map, Mapping):
                    has_catalog = True
                    matched_prov = inst_map.get(configured_pid)
            if matched_prov is None and not has_catalog:
                get_by_id = getattr(ctx, "get_provider_by_id", None)
                if callable(get_by_id):
                    try:
                        matched_prov = get_by_id(configured_pid)
                    except Exception:
                        matched_prov = None
            if matched_prov is not None:
                providers_to_try.append(matched_prov)

        get_using_async = getattr(ctx, "get_using_provider_async", None)
        if callable(get_using_async):
            try:
                p = await get_using_async()
                if p is not None and p not in providers_to_try:
                    providers_to_try.append(p)
            except Exception:
                pass
        else:
            get_using = getattr(ctx, "get_using_provider", None)
            if callable(get_using):
                try:
                    p = get_using()
                    if p is not None and p not in providers_to_try:
                        providers_to_try.append(p)
                except Exception:
                    pass

        for provider in providers_to_try:
            text_chat = getattr(provider, "text_chat", None)
            if not callable(text_chat):
                continue
            try:
                resp = await text_chat(prompt=user_prompt, system_prompt=system_prompt)
                text = getattr(resp, "completion_text", None)
                if isinstance(text, str) and text.strip():
                    return text
                if isinstance(resp, str) and resp.strip():
                    return resp
            except Exception as exc:
                logger.debug(f"[陪伴ASMR] 分镜 LLM 回退: {type(exc).__name__}")
        return ""

    # ------------------------------------------------------------ Star Lifecycle
    async def initialize(self) -> None:
        """Initialize SQLite WAL job store, Web API server, and CEP v2.5 bridge."""
        self._terminated = False
        await self.job_store.initialize()
        try:
            retention_days = max(
                1,
                int(
                    self.config_manager.get_value("performance.cache_retention_days", 30)
                    or 30
                ),
            )
            await self.job_store.prune_expired_checkpoints(retention_days)
        except Exception:
            pass

        if self._start_embedded_server:
            try:
                await self.web_server.start()
                self.web_router.set_standalone_base_url(self.web_server.base_url)
            except Exception as exc:
                logger.warning(
                    f"[陪伴ASMR] 独立 Web 工坊端口启动跳过（Dashboard 路由仍可用）: {type(exc).__name__}"
                )

        attached = self.cep_bridge.try_attach()
        if not attached and bool(
            self.config_manager.get_config()
            .get("cep", {})
            .get("enable_cep_integration", True)
        ):
            self._cep_retry_task = asyncio.create_task(
                self._cep_attach_retry_loop(),
                name="asmr_cep_attach_retry",
            )
        logger.info(
            f"[{PLUGIN_DISPLAY_NAME}] v{PLUGIN_VERSION} 已就绪 "
            f"(dashboard_routes={len(self._registered_dashboard_routes)}, "
            f"cep={'connected' if attached else 'standalone'})"
        )

    async def _cep_attach_retry_loop(self) -> None:
        """Bounded backoff retry for late-loaded private_companion (2s -> 5s -> 15s -> 30s)."""
        for delay in (2.0, 5.0, 15.0, 30.0):
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                return
            if self._terminated or self.cep_bridge.is_connected:
                return
            if self.cep_bridge.try_attach():
                return

    async def on_companion_cep_ready(self, extension_api: Any) -> bool:
        """Push hook invoked by private_companion when CEP v2.5 host becomes ready."""
        if self._terminated:
            return False
        return self.cep_bridge.bind(extension_api)

    async def terminate(self) -> None:
        """Gracefully cancel tasks, stop server, and unregister CEP v2.5 with zero ghost state."""
        self._terminated = True
        if self._cep_retry_task is not None and not self._cep_retry_task.done():
            self._cep_retry_task.cancel()
            try:
                await self._cep_retry_task
            except (asyncio.CancelledError, Exception):
                pass
        self._cep_retry_task = None

        await self.job_runner.shutdown()
        self.web_router.set_standalone_base_url("")
        await self.web_server.stop()
        unregister_dashboard_routes(self.context, self.web_router)
        self._registered_dashboard_routes = []
        await self.config_manager.flush_pending_writes()
        self.cep_bridge.detach(mark_terminated=True)
        logger.info(f"[{PLUGIN_DISPLAY_NAME}] 插件已安全卸载与清理完毕")

    async def _synthesize_default_title(self, preset_id: str, owner_id: str = "") -> str:
        """Synthesize a graceful Chinese title when an LLM or proxy omits the title arg."""
        preset = BUILTIN_PRESETS.get(preset_id) or BUILTIN_PRESETS["sleep_whisper"]
        preset_zh = str(preset.name_zh or "耳畔哄睡").strip() or "耳畔哄睡"
        role_name = ""
        if self.cep_bridge.is_connected:
            summary = self.cep_bridge.get_summary()
            role_name = str(summary.get("role_name") or "").strip()
            if not role_name:
                try:
                    role_info = await self.cep_bridge.get_active_role_identity(
                        user_id=owner_id
                    )
                    role_name = str(role_info.get("display_name") or "").strip()
                except Exception:
                    role_name = ""
        prefix = role_name or PLUGIN_DISPLAY_NAME
        return f"{prefix} · {preset_zh}"

    # ------------------------------------------------------- 8 LLM FunctionTools
    @filter.llm_tool(name="asmr_list_sound_assets")
    async def asmr_list_sound_assets(
        self,
        event: AstrMessageEvent,
        query: str = "",
        category: str = "",
        include_downloadable: bool = True,
    ) -> str:
        """检索陪伴ASMR 本地声源库与真实 CC0/KU100 触发音素材（支持中文、英文与拼音语义匹配，如「采耳」「擦音」「口腔音」「耳舔」「吐息」「心音」「壁炉」「下雪」「翻书」）。

        Args:
            query(string): 可选搜索关键词（中文/英文/拼音，如 采耳、壁炉、下雪、KU100）；留空按优先级列出可用素材
            category(string): 可选分类过滤：ambience / ear_cleaning / ear_brushing / ear_licking / mouth_sounds / breath / heartbeat / fabric / foley / other
            include_downloadable(boolean): 是否包含尚未下载缓存的 CC0 清单条目，默认 true
        """
        _ = event
        clean_query = str(query or "").strip()
        clean_category = str(category or "").strip()
        matches = await self.sound_library.search_assets(
            clean_query,
            category=clean_category,
            kind="audio",
            ready_only=(not bool(include_downloadable)),
            limit=_LLM_ASSET_LIST_LIMIT,
        )
        items = [_compact_llm_asset_item(m.asset) for m in matches]
        payload: dict[str, Any] = {
            "ok": True,
            "total": len(items),
            "assets": items,
        }
        if clean_query:
            payload["query"] = clean_query
        if clean_category:
            payload["category"] = clean_category
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @filter.llm_tool(name="asmr_generate_sound_cue")
    async def asmr_generate_sound_cue(
        self,
        event: AstrMessageEvent,
        prompt: str = "",
        duration_sec: float = 15.0,
        loop: bool = True,
        category: str = "ambience",
        title_zh: str = "",
        spatial_mode: str = "",
        provider: str = "",
    ) -> str:
        """使用已配置的 AI Text-to-Audio 引擎（302.ai / ElevenLabs / Stability / fal / custom_http）现做定制环境底床或定点拟音并按 SHA-256 缓存入库；若未配置密钥或触发安全过滤则优雅返回本地 CC0/自定义替代推荐。

        Args:
            prompt(string): 英文或简洁精准的声景/拟音描述提示词，例如 "soft winter snow wind outside cozy wooden window, subtle distant upright piano"
            duration_sec(number): 生成时长（秒，1–190，默认 15.0）
            loop(boolean): 是否作为可无缝循环的环境底床生成，默认 true
            category(string): 素材分类：ambience / ear_cleaning / ear_brushing / ear_licking / mouth_sounds / breath / heartbeat / fabric / foley / other
            title_zh(string): 可选中文显示名称，留空自动使用提示词摘要
            spatial_mode(string): 可选空间模式：stereo_bed / hrtf_mono / passthrough_binaural（留空自动识别）
            provider(string): 可选 T2A 提供商覆盖：elevenlabs_302 / stable_audio_302 / elevenlabs / stability / fal / custom_http
        """
        _ = event
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return json.dumps({"ok": False, "error": "prompt 不能为空"}, ensure_ascii=False)

        cfg = self.config_manager.get_config()
        ai_cfg = cfg.get("ai_soundscape", {})
        t2a_configs = build_t2a_configs_from_plugin_config(
            cfg,
            provider_override=str(provider or "").strip(),
            require_enabled=True,
        )

        async def _fallback_suggestions() -> list[dict[str, Any]]:
            hits = await self.sound_library.search_assets(
                clean_prompt,
                category=str(category or "").strip(),
                kind="audio",
                ready_only=True,
                limit=5,
            )
            return [
                {
                    "asset_id": h.asset.asset_id,
                    "title_zh": h.asset.title_zh,
                    "category": h.asset.category,
                    "spatial_mode": h.asset.spatial_mode,
                    "source": h.asset.source,
                }
                for h in hits
            ]

        if not t2a_configs:
            return json.dumps(
                {
                    "ok": False,
                    "configured": False,
                    "fallback_recommended": True,
                    "error": "AI 声景引擎尚未开启或未配置 API 密钥，请改用本地/CC0 素材库或前往插件设置配置 ai_soundscape。",
                    "fallback_suggestions": await _fallback_suggestions(),
                },
                ensure_ascii=False,
            )

        try:
            dur = max(1.0, min(190.0, float(duration_sec)))
            prompt_influence = max(
                0.0, min(1.0, float(ai_cfg.get("t2a_prompt_influence", 0.45)))
            )
        except (TypeError, ValueError) as exc:
            return json.dumps(
                {
                    "ok": False,
                    "configured": True,
                    "fallback_recommended": True,
                    "error": f"AI 声景生成参数无效: {exc}",
                    "fallback_suggestions": await _fallback_suggestions(),
                },
                ensure_ascii=False,
            )
        res = await generate_t2a_with_failover(
            t2a_configs,
            self.sound_library.library_dir / "ai_cache",
            clean_prompt,
            duration_sec=dur,
            loop=bool(loop),
            prompt_influence=prompt_influence,
            use_cache=True,
        )
        if not res.ok or not res.audio_path:
            return json.dumps(
                {
                    "ok": False,
                    "configured": True,
                    "provider": res.provider,
                    "refused_by_safety_filter": res.refused_by_safety_filter,
                    "fallback_recommended": True,
                    "error": res.error or "AI 声景生成失败，已建议回退至本地/CC0 素材",
                    "fallback_suggestions": await _fallback_suggestions(),
                },
                ensure_ascii=False,
            )

        try:
            asset = await self.sound_library.register_cached_audio(
                res.audio_path,
                source="ai_cache",
                title_zh=str(title_zh or clean_prompt[:48]).strip(),
                title_en=clean_prompt[:64],
                category=str(category or "ambience").strip(),
                spatial_mode=str(spatial_mode or "").strip(),
                license_name="AI-Generated-Local-Cache",
                attribution=f"AI T2A ({res.provider})",
                metadata=res.metadata,
            )
        except Exception as exc:
            return json.dumps(
                {
                    "ok": False,
                    "configured": True,
                    "provider": res.provider,
                    "fallback_recommended": True,
                    "error": f"AI 声景入库登记失败: {exc}",
                    "fallback_suggestions": await _fallback_suggestions(),
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "ok": True,
                "asset_id": asset.asset_id,
                "title_zh": asset.title_zh,
                "category": asset.category,
                "spatial_mode": asset.spatial_mode,
                "source": asset.source,
                "provider": res.provider,
                "cache_hit": res.cache_hit,
                "ready": True,
            },
            ensure_ascii=False,
        )

    @filter.llm_tool(name="asmr_create_video")
    async def asmr_create_video(
        self,
        event: AstrMessageEvent,
        title: str = "",
        segments_json: str = "",
        preset_id: str = "sleep_whisper",
        language_pair: str = "ja-zh",
        target_duration_min: float = 12.0,
        auto_deliver: bool = True,
        visual_theme: str = "",
        audio_layers_json: str = "",
        foley_cues_json: str = "",
        mix_mode: str = "",
        room_preset: str = "",
        allow_long_pauses: bool = False,
        acts_json: str = "",
        theme: str = "",
        act_count: int = 0,
    ) -> str:
        """异步渲染 3D KU100 双耳 ASMR（立即返回 job_id；详规见 asmr-companion 技能）。

        停顿 0.8–1.8s（深眠 1.8–2.8s，中位数扣 foley_cue <=4.5s）；15m≈75–90 句；同台词省 text_subtitle_primary 省 35%；心音用 hrtf_mono；无配乐勿加 cc0_piano_kawai_*；导演词用 [...]。

        Args:
            title(string): 标题
            segments_json(string): 分镜 JSON（与 acts_json/theme 三选一）
            preset_id(string): 预设 ID
            language_pair(string): 语言搭配（默认 ja-zh）
            target_duration_min(number): 目标分钟数(>0)
            auto_deliver(boolean): 完成后自动推送，默认 true
            visual_theme(string): 可选画面主题
            audio_layers_json(string): 可选环境底床 JSON
            foley_cues_json(string): 可选 3D 触发音 JSON
            mix_mode(string): 混音模式覆盖
            room_preset(string): 房间反射预设覆盖
            allow_long_pauses(boolean): 仅稀疏冥想长留白传 true
            acts_json(string): 分幕 JSON（自动组装并校准触发音）
            theme(string): 编剧主题（无分镜时后台分幕编剧）
            act_count(number): 分幕数（0 自动，1–12）
        """
        has_segments = isinstance(segments_json, (list, Mapping)) or bool(
            str(segments_json or "").strip()
        )
        has_acts = isinstance(acts_json, (list, Mapping)) or bool(
            str(acts_json or "").strip()
        )
        clean_theme = str(theme or "").strip()

        if not has_segments and not has_acts and not clean_theme:
            return json.dumps(
                {
                    "ok": False,
                    "error": "segments_json、acts_json 与 theme 不能同时为空，请至少提供分镜数组、分幕数组或编剧主题",
                },
                ensure_ascii=False,
            )

        spilled_kwargs: dict[str, Any] = {}
        audio_layers_list: list[Any] = []
        has_audio_layers = isinstance(audio_layers_json, (list, Mapping)) or bool(
            str(audio_layers_json or "").strip()
        )
        if has_audio_layers:
            try:
                parsed_layers, layers_rem = _parse_tolerant_json_payload(audio_layers_json)
                if not isinstance(parsed_layers, list):
                    raise ValueError("audio_layers_json 必须为 JSON 数组")
                audio_layers_list = parsed_layers
                for k, v in _extract_spilled_tool_kwargs(layers_rem).items():
                    spilled_kwargs.setdefault(k, v)
            except (json.JSONDecodeError, ValueError) as exc:
                return json.dumps(
                    {"ok": False, "error": f"audio_layers_json 无效: {exc}"},
                    ensure_ascii=False,
                )

        foley_cues_list: list[Any] = []
        has_foley_cues = isinstance(foley_cues_json, (list, Mapping)) or bool(
            str(foley_cues_json or "").strip()
        )
        if has_foley_cues:
            try:
                parsed_cues, cues_rem = _parse_tolerant_json_payload(foley_cues_json)
                if not isinstance(parsed_cues, list):
                    raise ValueError("foley_cues_json 必须为 JSON 数组")
                foley_cues_list = parsed_cues
                for k, v in _extract_spilled_tool_kwargs(cues_rem).items():
                    spilled_kwargs.setdefault(k, v)
            except (json.JSONDecodeError, ValueError) as exc:
                return json.dumps(
                    {"ok": False, "error": f"foley_cues_json 无效: {exc}"},
                    ensure_ascii=False,
                )

        owner_id, session_umo = _event_identity(event)

        # Mode A: Delegated background multi-act scripting (segments_json & acts_json omitted, theme given)
        if not has_segments and not has_acts and clean_theme:
            if spilled_kwargs:
                logger.info(
                    f"[{PLUGIN_DISPLAY_NAME}] Mode A 容错解析从溢出尾部恢复参数: "
                    f"{sorted(spilled_kwargs.keys())}"
                )
            eff_preset_id = str(preset_id or "sleep_whisper").strip() or "sleep_whisper"
            if eff_preset_id == "sleep_whisper" and "preset_id" in spilled_kwargs:
                eff_preset_id = str(spilled_kwargs["preset_id"])
            eff_visual_theme = str(visual_theme or "").strip()
            if not eff_visual_theme and "visual_theme" in spilled_kwargs:
                eff_visual_theme = str(spilled_kwargs["visual_theme"])
            eff_duration_raw: Any = target_duration_min
            if (
                eff_duration_raw is None
                or (
                    isinstance(eff_duration_raw, (int, float))
                    and not isinstance(eff_duration_raw, bool)
                    and abs(float(eff_duration_raw) - 12.0) < 1e-9
                )
            ) and "target_duration_min" in spilled_kwargs:
                eff_duration_raw = spilled_kwargs["target_duration_min"]
            eff_title = str(title or "").strip()
            if not eff_title and "title" in spilled_kwargs:
                eff_title = str(spilled_kwargs["title"]).strip()
            if not eff_title:
                eff_title = await self._synthesize_default_title(
                    eff_preset_id, owner_id=owner_id
                )
            try:
                duration_val = float(eff_duration_raw)
                if not math.isfinite(duration_val) or duration_val <= 0.0:
                    raise ValueError(
                        f"target_duration_min 必须为大于 0 的有限数值，收到 {eff_duration_raw!r}"
                    )
                act_cnt = int(act_count or 0)
                job = await self.job_runner.submit_delegated_script_job(
                    theme=clean_theme,
                    title=eff_title,
                    preset_id=eff_preset_id,
                    language_pair=str(language_pair or "ja-zh").strip(),
                    target_duration_min=duration_val,
                    act_count=act_cnt,
                    visual_theme=eff_visual_theme,
                    audio_layers=audio_layers_list,
                    foley_cues=foley_cues_list,
                    mix_mode=str(mix_mode or "").strip(),
                    room_preset=str(room_preset or "").strip(),
                    allow_long_pauses=bool(allow_long_pauses),
                    owner_id=owner_id,
                    session_umo=session_umo,
                    auto_deliver=bool(auto_deliver),
                )
            except (
                PluginDisabledError,
                ValueError,
                TypeError,
                KeyError,
                RuntimeError,
                OverflowError,
            ) as exc:
                return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

            ds_meta = (
                job.storyboard.metadata.get("delegated_script", {})
                if isinstance(job.storyboard.metadata, Mapping)
                else {}
            )
            return json.dumps(
                {
                    "ok": True,
                    "job_id": job.job_id,
                    "status": job.status,
                    "mode": "delegated_multi_act",
                    "title": job.title,
                    "preset_id": job.preset_id,
                    "planned_acts": int(ds_meta.get("act_count") or 1),
                    "audio_layer_count": len(job.storyboard.audio_layers),
                    "foley_cue_count": len(job.storyboard.foley_cues),
                    "auto_deliver": bool(auto_deliver),
                    "message": "已加入后台分幕编剧与异步渲染队列，完成后将自动处理成品；现在请用自然温柔的口吻安抚对方稍等片刻。",
                },
                ensure_ascii=False,
            )

        # Mode B / C: Direct segments_json and/or segmented acts_json assembly with truncation salvage
        segments_list: list[Any] = []
        raw_parsed: Any = None
        assembly_warnings: list[str] = []
        salvaged_truncated = False

        if has_segments:
            try:
                raw_parsed, seg_remainder = _parse_tolerant_json_payload(segments_json)
                for k, v in _extract_spilled_tool_kwargs(seg_remainder).items():
                    spilled_kwargs.setdefault(k, v)
            except json.JSONDecodeError as exc:
                salvaged = _salvage_truncated_segments_json(segments_json)
                if salvaged:
                    raw_parsed = salvaged
                    salvaged_truncated = True
                    assembly_warnings.append(
                        f"检测到 segments_json 尾部截断，已容错抢救前 {len(salvaged)} 条完整分镜"
                    )
                    logger.warning(
                        f"[{PLUGIN_DISPLAY_NAME}] segments_json 尾部截断，已容错保留 {len(salvaged)} 条完整分镜"
                    )
                else:
                    return json.dumps(
                        {
                            "ok": False,
                            "error": f"segments_json 不是合法 JSON: {exc.msg}",
                        },
                        ensure_ascii=False,
                    )

            if isinstance(raw_parsed, Mapping) and isinstance(raw_parsed.get("segments"), list):
                segments_list.extend(raw_parsed["segments"])
            elif isinstance(raw_parsed, list):
                segments_list.extend(raw_parsed)
            else:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "segments_json 必须为分镜对象数组（或包含 segments 数组的对象）",
                    },
                    ensure_ascii=False,
                )

        if has_acts:
            try:
                act_segs, act_cues, act_warns, acts_rem = _assemble_acts_payload(acts_json)
                for k, v in _extract_spilled_tool_kwargs(acts_rem).items():
                    spilled_kwargs.setdefault(k, v)
                base_offset = len(segments_list)
                for seg_item in act_segs:
                    seg_copy = dict(seg_item)
                    seg_copy["index"] = len(segments_list)
                    segments_list.append(seg_copy)
                for cue_item in act_cues:
                    cue_copy = dict(cue_item)
                    if base_offset and cue_copy.get("anchor_segment_index") not in (None, ""):
                        try:
                            cue_copy["anchor_segment_index"] = (
                                int(cue_copy["anchor_segment_index"]) + base_offset
                            )
                        except (TypeError, ValueError):
                            pass
                    if base_offset and cue_copy.get("span_end_segment_index") not in (None, ""):
                        try:
                            cue_copy["span_end_segment_index"] = (
                                int(cue_copy["span_end_segment_index"]) + base_offset
                            )
                        except (TypeError, ValueError):
                            pass
                    foley_cues_list.append(cue_copy)
                assembly_warnings.extend(act_warns)
            except (json.JSONDecodeError, ValueError) as exc:
                return json.dumps(
                    {"ok": False, "error": f"acts_json 无效: {exc}"},
                    ensure_ascii=False,
                )

        if spilled_kwargs:
            logger.info(
                f"[{PLUGIN_DISPLAY_NAME}] 容错解析从溢出尾部恢复参数: "
                f"{sorted(spilled_kwargs.keys())}"
            )

        eff_preset_id = str(preset_id or "sleep_whisper").strip() or "sleep_whisper"
        if eff_preset_id == "sleep_whisper" and "preset_id" in spilled_kwargs:
            eff_preset_id = str(spilled_kwargs["preset_id"])

        eff_visual_theme = str(visual_theme or "").strip()
        if not eff_visual_theme and "visual_theme" in spilled_kwargs:
            eff_visual_theme = str(spilled_kwargs["visual_theme"])

        eff_duration_raw: Any = target_duration_min
        if (
            eff_duration_raw is None
            or (
                isinstance(eff_duration_raw, (int, float))
                and not isinstance(eff_duration_raw, bool)
                and abs(float(eff_duration_raw) - 12.0) < 1e-9
            )
        ) and "target_duration_min" in spilled_kwargs:
            eff_duration_raw = spilled_kwargs["target_duration_min"]

        eff_title = str(title or "").strip()
        if not eff_title and "title" in spilled_kwargs:
            eff_title = str(spilled_kwargs["title"]).strip()
        if not eff_title and isinstance(raw_parsed, Mapping):
            eff_title = str(raw_parsed.get("title") or "").strip()
        if not eff_title:
            eff_title = await self._synthesize_default_title(
                eff_preset_id, owner_id=owner_id
            )

        try:
            duration_val = float(eff_duration_raw)
            if not math.isfinite(duration_val) or duration_val <= 0.0:
                raise ValueError(
                    f"target_duration_min 必须为大于 0 的有限数值，收到 {eff_duration_raw!r}"
                )
            sb_payload: dict[str, Any] = {
                "title": eff_title,
                "preset_id": eff_preset_id,
                "language_pair": str(language_pair or "ja-zh").strip(),
                "target_duration_min": duration_val,
                "segments": segments_list,
                "allow_long_pauses": bool(allow_long_pauses),
            }
            if audio_layers_list:
                sb_payload["audio_layers"] = audio_layers_list
            if foley_cues_list:
                sb_payload["foley_cues"] = foley_cues_list
            if eff_visual_theme:
                sb_payload["video"] = {"visual_theme": eff_visual_theme}
            sc_overrides: dict[str, Any] = {}
            if mix_mode and str(mix_mode).strip():
                sc_overrides["mix_mode"] = str(mix_mode).strip()
            if room_preset and str(room_preset).strip():
                sc_overrides["room_preset"] = str(room_preset).strip()
            if sc_overrides:
                sb_payload["soundscape"] = sc_overrides

            job = await self.job_runner.submit_storyboard(
                sb_payload,
                owner_id=owner_id,
                session_umo=session_umo,
                auto_deliver=bool(auto_deliver),
            )
        except (
            PluginDisabledError,
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
            OverflowError,
        ) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

        resp_payload: dict[str, Any] = {
            "ok": True,
            "job_id": job.job_id,
            "status": job.status,
            "title": job.title,
            "preset_id": job.preset_id,
            "segment_count": len(job.storyboard.segments),
            "audio_layer_count": len(job.storyboard.audio_layers),
            "foley_cue_count": len(job.storyboard.foley_cues),
            "auto_deliver": bool(auto_deliver),
            "message": "已加入后台异步渲染队列，完成后将自动发送成品；现在请用自然温柔的口吻安抚对方稍等片刻。",
        }
        if salvaged_truncated:
            resp_payload["salvaged_truncated"] = True
        if assembly_warnings:
            resp_payload["assembly_warnings"] = assembly_warnings
        return json.dumps(resp_payload, ensure_ascii=False)

    async def _authorize_job_access(
        self, event: Any, job_id: str
    ) -> tuple[Any | None, str | None]:
        """Verify caller owns ``job_id`` or is admin; unowned WebUI jobs require admin."""
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return None, None
        caller_owner_id, _ = _event_identity(event)
        if not _safe_is_admin(event):
            if not job.owner_id:
                if event is not None:
                    return (
                        None,
                        f"无权操作或查看任务 {job_id}：该任务由管理端 WebUI 创建，仅管理员可操作。",
                    )
            elif caller_owner_id != job.owner_id:
                return (
                    None,
                    f"无权操作或查看任务 {job_id}：该任务归属其他用户，仅任务创建者或管理员可操作。",
                )
        return job, None

    @filter.llm_tool(name="asmr_job_status")
    async def asmr_job_status(
        self,
        event: AstrMessageEvent,
        job_id: str = "",
    ) -> str:
        """查询陪伴ASMR 渲染任务的实时阶段、进度百分比与成品状态；不传 job_id 时列出最近任务。

        Args:
            job_id(string): 可选任务 ID；留空则返回当前用户最近的 5 条 ASMR 任务摘要
        """
        await self.job_store.initialize()
        clean_id = str(job_id or "").strip()
        if clean_id:
            job, deny_err = await self._authorize_job_access(event, clean_id)
            if deny_err:
                return json.dumps({"ok": False, "error": deny_err}, ensure_ascii=False)
            if job is None:
                return json.dumps(
                    {"ok": False, "error": f"未找到任务: {clean_id}"},
                    ensure_ascii=False,
                )
            cover_source = str(job.metrics.get("cover_source") or "")
            cover_route = str(job.metrics.get("cover_route_used") or "")
            cover_fb_reason = str(job.metrics.get("cover_fallback_reason") or "")
            cover_status = {
                "cover_source": cover_source or ("custom_cover" if job.storyboard.video.cover_image_path else ""),
                "cover_route_used": cover_route,
                "cover_fallback_reason": cover_fb_reason,
                "is_procedural_fallback": cover_source == "procedural_fallback",
                "can_regenerate_cover": job.status == "completed"
                and any(k in job.outputs for k in ("mp4", "m4a", "wav")),
            }
            return json.dumps(
                {
                    "ok": True,
                    "job_id": job.job_id,
                    "title": job.title,
                    "status": job.status,
                    "preset_id": job.preset_id,
                    "progress": job.progress.to_dict() if job.progress else None,
                    "outputs": list(job.outputs.keys()),
                    "metrics": job.metrics,
                    "cover_status": cover_status,
                    "error": job.error,
                },
                ensure_ascii=False,
            )

        owner_id, _ = _event_identity(event)
        is_admin = _safe_is_admin(event)
        if not owner_id and not is_admin and event is not None:
            return json.dumps({"ok": True, "jobs": []}, ensure_ascii=False)
        jobs = await self.job_store.list_jobs(
            limit=5,
            owner_id=None if (not owner_id and (is_admin or event is None)) else owner_id,
        )
        return json.dumps(
            {
                "ok": True,
                "jobs": [
                    {
                        "job_id": j.job_id,
                        "title": j.title,
                        "status": j.status,
                        "preset_id": j.preset_id,
                        "progress_percent": (
                            j.progress.progress_percent if j.progress else 0.0
                        ),
                        "created_at": j.created_at,
                    }
                    for j in jobs
                ],
            },
            ensure_ascii=False,
        )

    @filter.llm_tool(name="asmr_manage_job")
    async def asmr_manage_job(
        self,
        event: AstrMessageEvent,
        action: str = "",
        job_id: str = "",
        media_kind: str = "mp4",
        send_script_md: bool = False,
        delivery_mode: str = "",
        auto_deliver: bool = True,
    ) -> str:
        """管理陪伴ASMR 任务：取消进行中任务（cancel）、断点续跑失败/已取消任务（retry，复用已完成分镜缓存），或重发已完成作品（deliver）。

        Args:
            action(string): 管理动作：cancel / retry / deliver
            job_id(string): 目标任务 ID（可先通过 asmr_job_status 查询）
            media_kind(string): 仅 deliver 生效，发送文件类型：mp4（默认）/ m4a / wav / md
            send_script_md(boolean): 仅 deliver 生效，是否附带发送双语剧本 .md，默认 false
            delivery_mode(string): 仅 deliver 生效，发送模式覆盖：video_then_file / file_only / video_only
            auto_deliver(boolean): 仅 retry 生效，续跑完成后是否自动推送到当前聊天，默认 true
        """
        clean_action = str(action or "").strip().lower()
        clean_id = str(job_id or "").strip()
        if clean_action not in ("cancel", "retry", "deliver"):
            return json.dumps(
                {
                    "ok": False,
                    "error": f"不支持的 action: {action!r}（仅支持 cancel / retry / deliver）",
                },
                ensure_ascii=False,
            )
        if not clean_id:
            return json.dumps({"ok": False, "error": "job_id 不能为空"}, ensure_ascii=False)

        _, session_umo = _event_identity(event)
        _, deny_err = await self._authorize_job_access(event, clean_id)
        if deny_err:
            return json.dumps(
                {"ok": False, "action": clean_action, "job_id": clean_id, "error": deny_err},
                ensure_ascii=False,
            )
        try:
            if clean_action == "cancel":
                job = await self.job_runner.cancel_job(clean_id)
                already_terminal = job.status in ("completed", "failed")
                msg = (
                    f"任务当前已处于终态（{job.status}），无需取消。"
                    if already_terminal
                    else "已取消任务，已录制的分镜缓存已保留，后续可随时用 retry 断点续跑。"
                )
                return json.dumps(
                    {
                        "ok": True,
                        "action": "cancel",
                        "job_id": job.job_id,
                        "status": job.status,
                        "already_terminal": already_terminal,
                        "message": msg,
                    },
                    ensure_ascii=False,
                )

            if clean_action == "retry":
                job = await self.job_runner.retry_job(
                    clean_id,
                    auto_deliver=bool(auto_deliver),
                    session_umo=session_umo,
                )
                return json.dumps(
                    {
                        "ok": True,
                        "action": "retry",
                        "job_id": job.job_id,
                        "status": job.status,
                        "auto_deliver": bool(auto_deliver),
                        "message": "已启动断点续跑，将自动复用已完成分镜缓存并继续渲染。",
                    },
                    ensure_ascii=False,
                )

            # action == "deliver"
            receipt = await self.job_runner.deliver_job(
                clean_id,
                target_umo=session_umo,
                media_kind=str(media_kind or "mp4").strip().lower() or "mp4",
                send_script_md=bool(send_script_md),
                delivery_mode=str(delivery_mode or "").strip(),
            )
            return json.dumps(
                {
                    "ok": True,
                    "action": "deliver",
                    "job_id": clean_id,
                    "delivered": bool(receipt.get("delivered")),
                    "media_kind": receipt.get("media_kind", media_kind),
                    "fallback_gallery_only": bool(receipt.get("fallback_gallery_only")),
                    "receipt": receipt,
                    "message": (
                        "已重新发送成品到当前聊天。"
                        if receipt.get("delivered")
                        else "聊天直传未送达，已发送画廊播放指引。"
                    ),
                },
                ensure_ascii=False,
            )
        except (
            PluginDisabledError,
            JobNotFoundError,
            JobConflictError,
            FileNotFoundError,
            ValueError,
            TypeError,
            RuntimeError,
        ) as exc:
            return json.dumps(
                {"ok": False, "action": clean_action, "job_id": clean_id, "error": str(exc)},
                ensure_ascii=False,
            )

    @filter.llm_tool(name="asmr_rerecord_segment")
    async def asmr_rerecord_segment(
        self,
        event: AstrMessageEvent,
        job_id: str = "",
        segment_index: int = -1,
        text_spoken: str = "",
        text_subtitle_primary: str = "",
        text_subtitle_secondary: str = "",
        pause_after_sec: float = -1.0,
        pan_start_deg: float = 999.0,
        pan_end_deg: float = 999.0,
        distance_m: float = -1.0,
        distance_end_m: float = -1.0,
        elevation_deg: float = 999.0,
        emotion: str = "",
        whisper_hint: str = "",
        voice_style: str = "",
        delivery_cues: str = "",
        voice_gain_db: float = 999.0,
        tts_provider_override: str = "",
        voice_override: str = "",
        force_new_take: bool = False,
        edits_json: str = "",
        auto_deliver: bool = False,
    ) -> str:
        """局部精修已完成 ASMR 作品的单条或多条分镜（含 V2 完整声学参数），自动复用未改动分镜的断点缓存；默认仅更新画廊预览而不刷屏重发，确认后再发送。

        Args:
            job_id(string): 目标作品的任务 ID
            segment_index(number): 要修改的分镜序号（从 0 开始；使用 edits_json 批量修改时可省略）
            text_spoken(string): 可选新配音台词，留空沿用原台词
            text_subtitle_primary(string): 可选新主字幕，留空沿用原主字幕
            text_subtitle_secondary(string): 可选新副字幕/译文，留空沿用原译文
            pause_after_sec(number): 可选新句后停顿秒数（>= 0，常规建议 0.8–2.8 秒，不设硬上限），负数表示保持不变
            pan_start_deg(number): 可选新起始方位角（-90 到 +90），>=900 表示保持不变
            pan_end_deg(number): 可选新结束方位角（-90 到 +90），>=900 表示保持不变
            distance_m(number): 可选新起始发声距离（0.05-1.50 米），<= 0 表示保持不变
            distance_end_m(number): 可选新结束发声距离（0.05-1.50 米），<= 0 表示保持不变
            elevation_deg(number): 可选新仰角（-45 到 +45 度），>=900 表示保持不变
            emotion(string): 可选情绪标签覆盖，留空保持不变
            whisper_hint(string): 可选气声/耳语演绎提示覆盖，留空保持不变
            voice_style(string): 可选 V2 声线风格覆盖：normal / whisper / soft_breath / tender_talk / custom
            delivery_cues(string): 可选 V2 呼吸/演绎标签（逗号分隔或 JSON 数组，如 "sigh,soft"，传 "clear" 清空）
            voice_gain_db(number): 可选单句人声增益（-12 到 +6 dB），>=900 表示保持不变
            tts_provider_override(string): 可选单句 TTS 通道 ID 覆盖
            voice_override(string): 可选单句音色覆盖
            force_new_take(boolean): 设为 true 时即使台词未变也强制重录新一条配音
            edits_json(string): 可选批量编辑 JSON 数组（一次改多句只触发 1 次重渲），每项含 segment_index 及上述任意字段
            auto_deliver(boolean): 重录完成后是否自动推送到聊天，默认 false（防反复精修刷屏；满意后可调 asmr_manage_job(action="deliver") 发送）
        """
        _, session_umo = _event_identity(event)
        clean_id = str(job_id or "").strip()
        if not clean_id:
            return json.dumps({"ok": False, "error": "job_id 不能为空"}, ensure_ascii=False)

        _, deny_err = await self._authorize_job_access(event, clean_id)
        if deny_err:
            return json.dumps({"ok": False, "error": deny_err}, ensure_ascii=False)

        has_batch = isinstance(edits_json, (list, Mapping)) or bool(
            str(edits_json or "").strip()
        )
        try:
            if has_batch:
                parsed_edits, _ = _parse_tolerant_json_payload(edits_json)
                if not isinstance(parsed_edits, list) or not parsed_edits:
                    return json.dumps(
                        {"ok": False, "error": "edits_json 必须为非空编辑对象数组"},
                        ensure_ascii=False,
                    )
                job, modified_indices = await self.job_runner.rerecord_segments(
                    clean_id,
                    parsed_edits,
                    auto_deliver=bool(auto_deliver),
                    session_umo=session_umo,
                )
                primary_idx = modified_indices[0]
            else:
                if isinstance(segment_index, bool):
                    return json.dumps(
                        {"ok": False, "error": "segment_index 必须为 >= 0 的整数，不能为布尔值"},
                        ensure_ascii=False,
                    )
                seg_idx = int(segment_index)
                if seg_idx < 0:
                    return json.dumps(
                        {"ok": False, "error": "segment_index 必须为 >= 0 的整数"},
                        ensure_ascii=False,
                    )
                pause_val = _coerce_opt_float(pause_after_sec, -1.0)
                pan_s_val = _coerce_opt_float(pan_start_deg, 999.0)
                pan_e_val = _coerce_opt_float(pan_end_deg, 999.0)
                dist_val = _coerce_opt_float(distance_m, -1.0)
                dist_e_val = _coerce_opt_float(distance_end_m, -1.0)
                elev_val = _coerce_opt_float(elevation_deg, 999.0)
                gain_val = _coerce_opt_float(voice_gain_db, 999.0)

                job = await self.job_runner.rerecord_segment(
                    clean_id,
                    seg_idx,
                    text_spoken=str(text_spoken) if (text_spoken is not None and str(text_spoken).strip()) else None,
                    text_subtitle_primary=(
                        str(text_subtitle_primary)
                        if (text_subtitle_primary is not None and str(text_subtitle_primary).strip())
                        else None
                    ),
                    text_subtitle_secondary=(
                        str(text_subtitle_secondary)
                        if (text_subtitle_secondary is not None and str(text_subtitle_secondary).strip())
                        else None
                    ),
                    pause_after_sec=pause_val if pause_val >= 0.0 else None,
                    pan_start_deg=pan_s_val if abs(pan_s_val) < 900.0 else None,
                    pan_end_deg=pan_e_val if abs(pan_e_val) < 900.0 else None,
                    distance_m=dist_val if dist_val > 0.0 else None,
                    distance_end_m=dist_e_val if dist_e_val > 0.0 else None,
                    elevation_deg=elev_val if abs(elev_val) < 900.0 else None,
                    emotion=str(emotion).strip() if str(emotion or "").strip() else None,
                    whisper_hint=(
                        str(whisper_hint).strip() if str(whisper_hint or "").strip() else None
                    ),
                    voice_style=(
                        str(voice_style).strip() if str(voice_style or "").strip() else None
                    ),
                    delivery_cues=_parse_delivery_cues_arg(delivery_cues),
                    voice_gain_db=gain_val if abs(gain_val) < 900.0 else None,
                    tts_provider_override=(
                        str(tts_provider_override).strip()
                        if str(tts_provider_override or "").strip()
                        else None
                    ),
                    voice_override=(
                        str(voice_override).strip() if str(voice_override or "").strip() else None
                    ),
                    force_new_take=bool(force_new_take),
                    auto_deliver=bool(auto_deliver),
                    session_umo=session_umo,
                )
                modified_indices = [seg_idx]
                primary_idx = seg_idx

            msg = (
                "已提交重录精修（复用未改动分镜断点缓存），完成后将自动推送最新成品。"
                if auto_deliver
                else "已提交重录精修（复用未改动分镜断点缓存）；本次默认不自动推送以避免修稿刷屏，完成后可在画廊试听，满意后调用 asmr_manage_job(action='deliver') 发送成品。"
            )
            return json.dumps(
                {
                    "ok": True,
                    "job_id": job.job_id,
                    "segment_index": primary_idx,
                    "modified_segments": modified_indices,
                    "status": job.status,
                    "auto_deliver": bool(auto_deliver),
                    "message": msg,
                },
                ensure_ascii=False,
            )
        except (
            PluginDisabledError,
            JobNotFoundError,
            JobConflictError,
            IndexError,
            ValueError,
            TypeError,
            RuntimeError,
            OverflowError,
            json.JSONDecodeError,
        ) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @filter.llm_tool(name="asmr_regenerate_cover")
    async def asmr_regenerate_cover(
        self,
        event: AstrMessageEvent,
        job_id: str = "",
        custom_prompt: str = "",
        preferred_route: str = "",
        custom_cover_path: str = "",
        visual_theme: str = "",
        auto_deliver: bool = True,
    ) -> str:
        """免重录极速重绘或替换已完成 ASMR 作品的封面并直拷原音轨与字幕重封装（零 TTS、零重新混音损耗）。

        Args:
            job_id(string): 目标已完成作品的任务 ID
            custom_prompt(string): 可选封面画面补充提示词（重绘角色封面时生效）
            preferred_route(string): 可选生图线路覆盖（如 auto / online:hajimi-gpt26-flare / online:hajimi-nb3-2k / nai）
            custom_cover_path(string): 可选本地自定义封面图片路径（PNG/JPEG/WebP）；填写时直接采用该图替换封面
            visual_theme(string): 可选程序化主题名（starlight_bokeh / rain_window / fireplace_glow / aurora_mist / minimal_clean）；仅当不走角色画图且未指定本地图时重绘程序化封面
            auto_deliver(boolean): 封面重封装完成后是否自动把新视频重新发送到当前聊天，默认 true
        """
        _, session_umo = _event_identity(event)
        clean_id = str(job_id or "").strip()
        if not clean_id:
            return json.dumps({"ok": False, "error": "job_id 不能为空"}, ensure_ascii=False)
        _, deny_err = await self._authorize_job_access(event, clean_id)
        if deny_err:
            return json.dumps({"ok": False, "error": deny_err}, ensure_ascii=False)
        clean_custom_path = str(custom_cover_path or "").strip()
        clean_theme = str(visual_theme or "").strip()
        clean_prompt = str(custom_prompt or "").strip()
        clean_route = str(preferred_route or "").strip()

        if clean_custom_path:
            mode = "custom"
        elif clean_theme and not clean_prompt and not clean_route and not self.cep_bridge.is_connected:
            mode = "procedural"
        elif clean_theme and not clean_prompt and not clean_route and clean_theme in (
            "starlight_bokeh",
            "rain_window",
            "fireplace_glow",
            "aurora_mist",
            "minimal_clean",
        ):
            # When user explicitly supplies only visual_theme without prompt/route, use procedural theme
            mode = "procedural"
        else:
            mode = "cep"

        try:
            job = await self.job_runner.regenerate_cover(
                clean_id,
                mode=mode,
                custom_cover_path=clean_custom_path,
                custom_prompt=clean_prompt,
                preferred_route=clean_route,
                visual_theme=clean_theme,
                auto_deliver=bool(auto_deliver),
                session_umo=session_umo,
            )
            return json.dumps(
                {
                    "ok": True,
                    "job_id": job.job_id,
                    "mode": mode,
                    "preferred_route": clean_route or "auto",
                    "status": job.status,
                    "auto_deliver": bool(auto_deliver),
                    "message": "已启动免重录极速封面重绘与重封装（保留原双耳音轨与字幕），完成后将更新成品。",
                },
                ensure_ascii=False,
            )
        except (
            PluginDisabledError,
            JobNotFoundError,
            JobConflictError,
            ValueError,
            TypeError,
            RuntimeError,
        ) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @filter.llm_tool(name="asmr_list_presets")
    async def asmr_list_presets(self, event: AstrMessageEvent) -> str:
        """查看陪伴ASMR 内置的 4 套声学场景预设与当前可用的 TTS 语音通道列表。"""
        _ = event
        presets_summary = [
            {
                "preset_id": p["preset_id"],
                "name_zh": p["name_zh"],
                "name_en": p["name_en"],
                "tagline_zh": p["tagline_zh"],
                "default_duration_min": p["default_duration_min"],
                "default_distance_m": p["default_distance_m"],
                "visual_theme": p["video"]["visual_theme"],
            }
            for p in list_presets()
        ]
        return json.dumps(
            {
                "ok": True,
                "presets": presets_summary,
                "tts_providers": self.tts_adapter.list_providers(),
                "cep": self.cep_bridge.get_summary(),
            },
            ensure_ascii=False,
        )


__all__ = ["AsmrCompanionPlugin"]
