"""9-section configuration manager backed by _conf_schema.json SSOT with 4-state secret protection.

Validates all updates against _conf_schema.json types, options, and slider
bounds; supports both nested section payloads and dotted key maps; enforces
4-state secret protection (masked on GET, preserved when omitted/blank on POST,
overwritten on non-empty, cleared only via explicit `clear_secrets`); persists
cleanly via AstrBotConfig.save_config() or atomic local JSON fallback.

ZERO stdlib logging, ZERO print(), ZERO sync file I/O inside async def.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ._log import logger
from ..core.config_catalog import load_schema_dict
from ..core.job_store import write_json_atomic_sync
from ..core.models import (
    AsmrStoryboard,
    BinauralConfig,
    SoundscapeConfig,
    SubtitleStyleConfig,
    VideoRenderConfig,
    get_preset,
)
from ..core.pipeline import PipelineOptions
from ..core.t2a_providers import DEFAULT_BASE_URLS, DEFAULT_MODEL_IDS, T2AConfig
from ..core.video_renderer import validate_ffmpeg_path, validate_sofa_path

SCHEMA_SECTIONS: tuple[str, ...] = (
    "general",
    "tts",
    "binaural",
    "soundscape",
    "subtitles_visual",
    "video_delivery",
    "performance",
    "cep",
    "ai_soundscape",
)

SECRET_KEYS: tuple[str, ...] = (
    "ai_soundscape.t2a_api_key",
    "ai_soundscape.freesound_api_key",
)

_SECRET_KEY_SET: frozenset[str] = frozenset(SECRET_KEYS)


def _load_json_file_sync(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_astrbot_config_sync(astrbot_config: Any, config_dict: dict[str, Any]) -> None:
    """Sync updated 8-section config back into AstrBotConfig and call save_config()."""
    if astrbot_config is None:
        return
    if hasattr(astrbot_config, "__setitem__"):
        for sec_id, sec_vals in config_dict.items():
            existing = astrbot_config.get(sec_id) if hasattr(astrbot_config, "get") else None
            if isinstance(existing, dict) and hasattr(existing, "__setitem__"):
                for k, v in sec_vals.items():
                    existing[k] = copy.deepcopy(v)
            else:
                astrbot_config[sec_id] = copy.deepcopy(sec_vals)
    save_fn = getattr(astrbot_config, "save_config", None)
    if callable(save_fn):
        save_fn()


def _coerce_and_validate_leaf(
    dotted_key: str,
    spec: Mapping[str, Any],
    raw_value: Any,
) -> Any:
    """Validate and coerce one leaf setting against its _conf_schema.json spec."""
    field_type = str(spec.get("type") or "string").strip().lower()
    options = spec.get("options")
    slider = spec.get("slider") if isinstance(spec.get("slider"), Mapping) else None

    if field_type == "bool":
        if not isinstance(raw_value, bool):
            raise ValueError(f"{dotted_key} 必须为布尔值 (bool)")
        return raw_value

    if field_type == "int":
        if isinstance(raw_value, bool):
            raise ValueError(f"{dotted_key} 必须为整数 (int)")
        if isinstance(raw_value, float):
            if not math.isfinite(raw_value) or not raw_value.is_integer():
                raise ValueError(f"{dotted_key} 必须为整数 (int)")
            val = int(raw_value)
        elif isinstance(raw_value, int):
            val = raw_value
        elif isinstance(raw_value, str) and raw_value.strip():
            try:
                val = int(raw_value.strip())
            except ValueError as exc:
                raise ValueError(f"{dotted_key} 必须为整数 (int)") from exc
        else:
            raise ValueError(f"{dotted_key} 必须为整数 (int)")
        if isinstance(options, list) and options and val not in options:
            raise ValueError(f"{dotted_key} 必须为允许值之一: {options}")
        low = slider.get("min") if slider is not None else spec.get("min")
        high = slider.get("max") if slider is not None else spec.get("max")
        if low is not None and val < int(low):
            raise ValueError(f"{dotted_key} 不能小于 {low}")
        if high is not None and val > int(high):
            raise ValueError(f"{dotted_key} 不能大于 {high}")
        return val

    if field_type == "float":
        if isinstance(raw_value, bool):
            raise ValueError(f"{dotted_key} 必须为数值 (float)")
        try:
            fval = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{dotted_key} 必须为数值 (float)") from exc
        if not math.isfinite(fval):
            raise ValueError(f"{dotted_key} 必须为有限数值")
        low = slider.get("min") if slider is not None else spec.get("min")
        high = slider.get("max") if slider is not None else spec.get("max")
        if low is not None and fval < float(low) - 1e-9:
            raise ValueError(f"{dotted_key} 不能小于 {low}")
        if high is not None and fval > float(high) + 1e-9:
            raise ValueError(f"{dotted_key} 不能大于 {high}")
        if low is not None:
            fval = max(float(low), fval)
        if high is not None:
            fval = min(float(high), fval)
        return fval

    if field_type == "list":
        if not isinstance(raw_value, (list, tuple)):
            raise ValueError(f"{dotted_key} 必须为列表 (list)")
        cleaned: list[str] = []
        for item in raw_value:
            text = str(item or "").strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    # Default: string
    if raw_value is None:
        sval = ""
    elif isinstance(raw_value, str):
        sval = raw_value.strip()
    else:
        raise ValueError(f"{dotted_key} 必须为字符串 (string)")
    if isinstance(options, list) and options and sval not in options:
        raise ValueError(f"{dotted_key} 必须为允许选项之一: {options}")
    if dotted_key == "video_delivery.ffmpeg_path" and sval:
        sval = validate_ffmpeg_path(sval)
    elif dotted_key == "binaural.custom_sofa_path" and sval:
        sval = validate_sofa_path(sval)
    elif dotted_key == "ai_soundscape.t2a_base_url" and sval:
        if any(c in sval for c in ("\x00", "\r", "\n")):
            raise ValueError("ai_soundscape.t2a_base_url 包含非法控制字符")
        parsed = urlparse(sval)
        if (parsed.scheme or "").lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError("ai_soundscape.t2a_base_url 必须为合法的 http:// 或 https:// 地址")
    elif dotted_key == "cep.cover_image_route":
        if any(c in sval for c in ("\x00", "\r", "\n")) or len(sval) > 120:
            raise ValueError("cep.cover_image_route 包含非法字符或长度超过 120")
        if not sval:
            sval = "auto"
    return sval


class AsmrConfigManager:
    """Thread/async-safe manager for the 8-section plugin configuration."""

    def __init__(
        self,
        astrbot_config: Any | None = None,
        *,
        persist_path: str | Path | None = None,
        schema_path: str | Path | None = None,
    ) -> None:
        self._astrbot_config = astrbot_config
        self._persist_path = Path(persist_path) if persist_path is not None else None
        self._schema: dict[str, Any] = load_schema_dict(schema_path)
        self._lock = asyncio.Lock()
        self._thread_lock = threading.RLock()
        self._change_listeners: list[Callable[[dict[str, dict[str, Any]]], Any]] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._key_to_section: dict[str, str] = {}
        self._defaults: dict[str, dict[str, Any]] = {}

        for sec_id in SCHEMA_SECTIONS:
            sec_spec = self._schema.get(sec_id, {})
            items = sec_spec.get("items", {}) if isinstance(sec_spec, Mapping) else {}
            sec_defaults: dict[str, Any] = {}
            for key, leaf in items.items():
                sec_defaults[key] = copy.deepcopy(leaf.get("default"))
                self._key_to_section[key] = sec_id
            self._defaults[sec_id] = sec_defaults

        self._config: dict[str, dict[str, Any]] = copy.deepcopy(self._defaults)
        if self._persist_path is not None:
            persisted = _load_json_file_sync(self._persist_path)
            if persisted:
                self._overlay_unchecked(persisted)
        if isinstance(astrbot_config, Mapping):
            self._overlay_unchecked(astrbot_config)

    def _overlay_unchecked(self, source: Mapping[str, Any]) -> None:
        """Overlay nested or flat values from host config, falling back to default on bad values."""
        for key, val in source.items():
            if key in self._defaults and isinstance(val, Mapping):
                sec_items = self._schema.get(key, {}).get("items", {})
                for sub_key, sub_val in val.items():
                    if sub_key in sec_items:
                        try:
                            self._config[key][sub_key] = _coerce_and_validate_leaf(
                                f"{key}.{sub_key}", sec_items[sub_key], sub_val
                            )
                        except ValueError:
                            pass
            elif key in self._key_to_section:
                sec_id = self._key_to_section[key]
                leaf = self._schema.get(sec_id, {}).get("items", {}).get(key)
                if leaf is not None:
                    try:
                        self._config[sec_id][key] = _coerce_and_validate_leaf(
                            f"{sec_id}.{key}", leaf, val
                        )
                    except ValueError:
                        pass

    def add_change_listener(
        self,
        listener: Callable[[dict[str, dict[str, Any]]], Any],
    ) -> None:
        with self._thread_lock:
            if listener not in self._change_listeners:
                self._change_listeners.append(listener)

    def remove_change_listener(
        self,
        listener: Callable[[dict[str, dict[str, Any]]], Any],
    ) -> None:
        with self._thread_lock:
            if listener in self._change_listeners:
                self._change_listeners.remove(listener)

    def _track_bg_task(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def flush_pending_writes(self) -> None:
        """Await any background persistence/listener tasks scheduled from sync updates."""
        pending = [t for t in list(self._bg_tasks) if not t.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _notify_listeners_async(self, snapshot: dict[str, dict[str, Any]]) -> None:
        with self._thread_lock:
            listeners = list(self._change_listeners)
        for listener in listeners:
            try:
                res = listener(copy.deepcopy(snapshot))
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:
                logger.warning(f"[陪伴ASMR] 配置变更回调异常: {type(exc).__name__}")

    def _notify_listeners_sync(
        self,
        snapshot: dict[str, dict[str, Any]],
        running_loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        with self._thread_lock:
            listeners = list(self._change_listeners)
        for listener in listeners:
            try:
                res = listener(copy.deepcopy(snapshot))
                if asyncio.iscoroutine(res):
                    if running_loop is not None:
                        self._track_bg_task(running_loop.create_task(res))
                    else:
                        res.close()
            except Exception as exc:
                logger.warning(f"[陪伴ASMR] 配置变更回调异常: {type(exc).__name__}")

    def get_config(self) -> dict[str, dict[str, Any]]:
        """Return a deep copy of the validated 9-section config dictionary (internal runtime use)."""
        with self._thread_lock:
            return copy.deepcopy(self._config)

    def get_sanitized_config(self) -> dict[str, dict[str, Any]]:
        """Return a deep copy of config with all SECRET_KEYS masked to empty strings."""
        snapshot = self.get_config()
        for dotted in SECRET_KEYS:
            sec_id, leaf = dotted.split(".", 1)
            if sec_id in snapshot and leaf in snapshot[sec_id]:
                snapshot[sec_id][leaf] = ""
        return snapshot

    def get_secret_metadata(self) -> dict[str, dict[str, Any]]:
        """Return 4-state secret status metadata without ever exposing plaintext values."""
        meta: dict[str, dict[str, Any]] = {}
        with self._thread_lock:
            for dotted in SECRET_KEYS:
                sec_id, leaf = dotted.split(".", 1)
                raw = str(self._config.get(sec_id, {}).get(leaf) or "").strip()
                if not raw:
                    meta[dotted] = {"configured": False, "last4": "", "masked": ""}
                elif len(raw) >= 4:
                    last4 = raw[-4:]
                    meta[dotted] = {
                        "configured": True,
                        "last4": last4,
                        "masked": f"****{last4}",
                    }
                else:
                    meta[dotted] = {
                        "configured": True,
                        "last4": "",
                        "masked": "****",
                    }
        return meta

    def get_value(self, dotted_key: str, default: Any = None) -> Any:
        with self._thread_lock:
            if "." in dotted_key:
                sec_id, key = dotted_key.split(".", 1)
                sec = self._config.get(sec_id)
                if isinstance(sec, Mapping) and key in sec:
                    return copy.deepcopy(sec[key])
            elif dotted_key in self._key_to_section:
                sec_id = self._key_to_section[dotted_key]
                return copy.deepcopy(self._config[sec_id][dotted_key])
        return default

    def _collect_updates(
        self, payload: Mapping[str, Any]
    ) -> tuple[list[tuple[str, str, Any]], set[str]]:
        """Normalize nested section dict, dotted `updates` map, and `clear_secrets` list."""
        if not isinstance(payload, Mapping):
            raise ValueError("配置更新请求体必须为 JSON 对象")

        clear_set: set[str] = set()
        raw_clear = payload.get("clear_secrets")
        if raw_clear is not None:
            if not isinstance(raw_clear, (list, tuple, set)):
                raise ValueError("clear_secrets 必须为密钥名数组")
            for item in raw_clear:
                clean_k = str(item or "").strip()
                if not clean_k:
                    continue
                if clean_k not in _SECRET_KEY_SET:
                    raise ValueError(f"clear_secrets 包含未知或非密钥字段: {clean_k!r}")
                clear_set.add(clean_k)

        pairs: list[tuple[str, str, Any]] = []
        raw_updates = payload.get("updates")
        if raw_updates is not None:
            if not isinstance(raw_updates, Mapping):
                raise ValueError("updates 字段必须为键值对象")
            for dotted, val in raw_updates.items():
                if not isinstance(dotted, str) or "." not in dotted:
                    raise ValueError(f"无效的分组配置键: {dotted!r}")
                sec_id, leaf_key = dotted.split(".", 1)
                pairs.append((sec_id.strip(), leaf_key.strip(), val))

        for top_key, top_val in payload.items():
            if top_key in ("updates", "clear_secrets"):
                continue
            if top_key in self._defaults:
                if not isinstance(top_val, Mapping):
                    raise ValueError(f"配置分区 '{top_key}' 必须为对象")
                for leaf_key, val in top_val.items():
                    pairs.append((top_key, str(leaf_key).strip(), val))
            elif "." in str(top_key):
                sec_id, leaf_key = str(top_key).split(".", 1)
                pairs.append((sec_id.strip(), leaf_key.strip(), top_val))
            elif top_key in self._key_to_section:
                pairs.append((self._key_to_section[top_key], str(top_key), top_val))
            else:
                raise ValueError(f"未知配置项: {top_key!r}")

        if not pairs and not clear_set:
            raise ValueError("未提供任何可更新的配置项")
        return pairs, clear_set

    def _validate_pairs(
        self, pairs: list[tuple[str, str, Any]]
    ) -> list[tuple[str, str, Any]]:
        validated: list[tuple[str, str, Any]] = []
        for sec_id, leaf_key, raw_val in pairs:
            sec_spec = self._schema.get(sec_id)
            if not isinstance(sec_spec, Mapping):
                raise ValueError(f"未知配置分区: {sec_id!r}")
            items = sec_spec.get("items")
            if not isinstance(items, Mapping) or leaf_key not in items:
                raise ValueError(f"未知配置项: {sec_id}.{leaf_key}")
            coerced = _coerce_and_validate_leaf(
                f"{sec_id}.{leaf_key}", items[leaf_key], raw_val
            )
            validated.append((sec_id, leaf_key, coerced))
        return validated

    def _apply_validated_to_copy(
        self,
        validated: list[tuple[str, str, Any]],
        clear_secrets: set[str],
    ) -> dict[str, dict[str, Any]]:
        next_cfg = copy.deepcopy(self._config)
        for sec_id, leaf_key, val in validated:
            dotted = f"{sec_id}.{leaf_key}"
            if dotted in _SECRET_KEY_SET:
                # 4-State Secret Protection: blank/omitted preserves stored secret;
                # only non-empty overwrites, and explicit clear_secrets wipes!
                if dotted in clear_secrets:
                    next_cfg[sec_id][leaf_key] = ""
                elif isinstance(val, str) and val.strip():
                    next_cfg[sec_id][leaf_key] = val.strip()
                # else: preserve existing secret untouched
            else:
                next_cfg[sec_id][leaf_key] = val
        for dotted in clear_secrets:
            sec_id, leaf_key = dotted.split(".", 1)
            if sec_id in next_cfg and leaf_key in next_cfg[sec_id]:
                next_cfg[sec_id][leaf_key] = ""
        return next_cfg

    async def update_config(self, payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """Atomically validate, apply (preserving secrets on blank), and persist updates."""
        pairs, clear_secrets = self._collect_updates(payload)
        validated = self._validate_pairs(pairs)
        async with self._lock:
            with self._thread_lock:
                self._config = self._apply_validated_to_copy(validated, clear_secrets)
                snapshot = copy.deepcopy(self._config)
            await self._persist_snapshot(snapshot)
            await self._notify_listeners_async(snapshot)
            return snapshot

    def update_config_sync(self, payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """Thread-safe sync update helper for CEP contribution callbacks (never blocks event loop)."""
        pairs, clear_secrets = self._collect_updates(payload)
        validated = self._validate_pairs(pairs)
        with self._thread_lock:
            self._config = self._apply_validated_to_copy(validated, clear_secrets)
            snapshot = copy.deepcopy(self._config)

        running_loop: asyncio.AbstractEventLoop | None = None
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is not None:
            self._track_bg_task(running_loop.create_task(self._persist_snapshot(snapshot)))
        else:
            self._persist_snapshot_sync(snapshot)

        self._notify_listeners_sync(snapshot, running_loop)
        return snapshot

    def _persist_snapshot_sync(self, snapshot: dict[str, dict[str, Any]]) -> None:
        if self._astrbot_config is not None:
            try:
                _save_astrbot_config_sync(self._astrbot_config, snapshot)
            except Exception as exc:
                logger.warning(f"[陪伴ASMR] 保存宿主配置失败: {type(exc).__name__}")
        if self._persist_path is not None:
            try:
                write_json_atomic_sync(self._persist_path, snapshot)
            except Exception as exc:
                logger.warning(f"[陪伴ASMR] 写入本地配置快照失败: {type(exc).__name__}")

    async def _persist_snapshot(self, snapshot: dict[str, dict[str, Any]]) -> None:
        await asyncio.to_thread(self._persist_snapshot_sync, snapshot)


def build_t2a_configs_from_plugin_config(
    config: Mapping[str, Any],
    *,
    provider_override: str = "",
    require_enabled: bool = True,
) -> list[T2AConfig]:
    """Build ordered primary + optional fallback T2AConfig chain from `ai_soundscape`."""
    ai_sec = (
        config.get("ai_soundscape", {})
        if isinstance(config.get("ai_soundscape"), Mapping)
        else {}
    )
    if require_enabled and not bool(ai_sec.get("t2a_enabled", False)):
        return []

    api_key = str(ai_sec.get("t2a_api_key") or "").strip()
    configured_primary = str(ai_sec.get("t2a_provider") or "elevenlabs_302").strip().lower()
    override_clean = str(provider_override or "").strip().lower()
    primary = override_clean or configured_primary
    fallback = str(ai_sec.get("t2a_fallback_provider") or "").strip().lower()
    base_url = str(ai_sec.get("t2a_base_url") or "").strip()
    auth_mode = str(ai_sec.get("t2a_auth_header_mode") or "auto").strip().lower()
    model_id = str(ai_sec.get("t2a_model_id") or "").strip()
    timeout_sec = max(10.0, min(300.0, float(ai_sec.get("t2a_timeout_sec", 90.0))))

    providers: list[str] = [primary]
    if fallback and fallback != primary and not override_clean:
        providers.append(fallback)

    out: list[T2AConfig] = []
    for prov in providers:
        if prov != "custom_http" and not api_key:
            continue
        if prov == "custom_http" and not base_url:
            continue
        is_configured_primary = prov == configured_primary
        eff_base = (
            base_url
            if ((is_configured_primary or prov == "custom_http") and base_url)
            else DEFAULT_BASE_URLS.get(prov, "")
        )
        if is_configured_primary and model_id:
            if prov not in ("elevenlabs", "elevenlabs_302") and model_id.lower().startswith("eleven_"):
                eff_model = DEFAULT_MODEL_IDS.get(prov, "")
            else:
                eff_model = model_id
        else:
            eff_model = DEFAULT_MODEL_IDS.get(prov, "")
        try:
            out.append(
                T2AConfig(
                    provider=prov,
                    api_key=api_key,
                    base_url=eff_base,
                    model_id=eff_model,
                    auth_header_mode=auth_mode,
                    timeout_sec=timeout_sec,
                    allow_private_base_url=(prov == "custom_http"),
                )
            )
        except ValueError:
            continue
    return out


def build_pipeline_options(config: Mapping[str, Any]) -> PipelineOptions:
    """Translate 9-section plugin config into core PipelineOptions."""
    tts = config.get("tts", {}) if isinstance(config.get("tts"), Mapping) else {}
    perf = config.get("performance", {}) if isinstance(config.get("performance"), Mapping) else {}
    ai_sec = (
        config.get("ai_soundscape", {})
        if isinstance(config.get("ai_soundscape"), Mapping)
        else {}
    )
    t2a_chain = tuple(build_t2a_configs_from_plugin_config(config, require_enabled=True))
    return PipelineOptions(
        default_tts_provider_id=str(tts.get("primary_tts_provider_id") or "").strip(),
        default_tts_voice=str(tts.get("tts_voice_override") or "").strip(),
        tts_speed=float(tts.get("tts_speed", 0.92)),
        tts_concurrency=max(1, min(8, int(perf.get("tts_concurrency", 3)))),
        tts_retry_attempts=max(1, min(10, int(tts.get("tts_retry_attempts", 4)))),
        tts_retry_backoff_sec=max(0.5, float(tts.get("tts_retry_backoff_sec", 2.0))),
        voice_gain_db=float(tts.get("voice_gain_db", 0.0)),
        enable_segment_checkpoint=bool(perf.get("enable_segment_checkpoint", True)),
        keep_intermediate_wav=bool(perf.get("keep_intermediate_wav", False)),
        temp_cleanup_on_finish=bool(perf.get("temp_cleanup_on_finish", True)),
        enable_inline_vocal_tags=bool(tts.get("enable_inline_vocal_tags", True)),
        tts_tag_dialect=str(tts.get("tts_tag_dialect") or "auto").strip(),
        t2a_configs=t2a_chain,
        t2a_prompt_influence=float(ai_sec.get("t2a_prompt_influence", 0.45)),
        t2a_default_loop_sec=float(ai_sec.get("t2a_default_loop_sec", 30.0)),
    )


_SCHEMA_DEFAULTS_CACHE: dict[str, dict[str, Any]] | None = None


def _get_schema_defaults() -> dict[str, dict[str, Any]]:
    global _SCHEMA_DEFAULTS_CACHE
    if _SCHEMA_DEFAULTS_CACHE is None:
        schema = load_schema_dict()
        defaults: dict[str, dict[str, Any]] = {}
        for sec_id in SCHEMA_SECTIONS:
            sec_spec = schema.get(sec_id, {})
            items = sec_spec.get("items", {}) if isinstance(sec_spec, Mapping) else {}
            defaults[sec_id] = {k: copy.deepcopy(v.get("default")) for k, v in items.items()}
        _SCHEMA_DEFAULTS_CACHE = defaults
    return _SCHEMA_DEFAULTS_CACHE


def _is_user_customized(sec_map: Mapping[str, Any], sec_id: str, schema_key: str) -> bool:
    """Return True if sec_map explicitly sets schema_key to a value differing from _conf_schema.json default."""
    if not isinstance(sec_map, Mapping) or schema_key not in sec_map:
        return False
    default_val = _get_schema_defaults().get(sec_id, {}).get(schema_key)
    cur_val = sec_map.get(schema_key)
    if isinstance(default_val, (int, float)) and not isinstance(default_val, bool):
        try:
            return abs(float(cur_val) - float(default_val)) > 1e-6
        except (TypeError, ValueError):
            return False
    return cur_val != default_val


def build_configs_from_plugin_and_preset(
    plugin_config: Mapping[str, Any],
    *,
    preset_id: str = "",
    overrides: Mapping[str, Any] | None = None,
) -> tuple[BinauralConfig, SoundscapeConfig, SubtitleStyleConfig, VideoRenderConfig]:
    """Compose acoustic/visual configs: schema defaults -> preset -> user-customized settings -> explicit overrides."""
    bin_sec = plugin_config.get("binaural", {}) if isinstance(plugin_config.get("binaural"), Mapping) else {}
    snd_sec = plugin_config.get("soundscape", {}) if isinstance(plugin_config.get("soundscape"), Mapping) else {}
    sub_sec = plugin_config.get("subtitles_visual", {}) if isinstance(plugin_config.get("subtitles_visual"), Mapping) else {}
    vid_sec = plugin_config.get("video_delivery", {}) if isinstance(plugin_config.get("video_delivery"), Mapping) else {}

    binaural_dict: dict[str, Any] = {
        "enabled": bool(bin_sec.get("enable_binaural", True)),
        "sample_rate": int(bin_sec.get("sample_rate_hz", 48000)),
        "pan_width_scale": float(bin_sec.get("pan_width_scale", 1.0)),
        "proximity_warmth_db": float(bin_sec.get("proximity_warmth_db", 3.0)),
        "deesser_strength": float(bin_sec.get("deesser_strength", 0.55)),
        "breath_softening": float(bin_sec.get("breath_softening", 0.50)),
        "crossfade_ms": float(bin_sec.get("crossfade_ms", 180)),
        "custom_sofa_path": str(bin_sec.get("custom_sofa_path") or ""),
        "hrtf_mode": str(bin_sec.get("hrtf_mode") or "auto_ku100"),
        "enable_nearfield_dvf": bool(bin_sec.get("enable_nearfield_dvf", True)),
        "default_elevation_deg": float(bin_sec.get("default_elevation_deg", 0.0)),
    }
    soundscape_dict: dict[str, Any] = {
        "ambient_mix_percent": float(snd_sec.get("ambient_mix_percent", 20)),
        "rain": float(snd_sec.get("rain_level", 0.35)),
        "raindrops": float(snd_sec.get("raindrops_level", 0.25)),
        "fireplace": float(snd_sec.get("fireplace_level", 0.0)),
        "wind": float(snd_sec.get("wind_level", 0.15)),
        "fabric": float(snd_sec.get("fabric_level", 0.12)),
        "heartbeat": float(snd_sec.get("heartbeat_level", 0.0)),
        "heartbeat_bpm": float(snd_sec.get("heartbeat_bpm", 58)),
        "room_tone": float(snd_sec.get("room_tone_level", 0.18)),
        "ducking_depth_db": float(snd_sec.get("ducking_depth_db", 0.0)),
        "ducking_release_ms": float(snd_sec.get("ducking_release_ms", 650)),
        "mix_mode": str(snd_sec.get("mix_mode") or "constant_carve"),
        "ms_carve_depth_db": float(snd_sec.get("ms_carve_depth_db", -2.5)),
        "ms_carve_freq_hz": float(snd_sec.get("ms_carve_freq_hz", 2500.0)),
        "room_preset": str(snd_sec.get("room_preset") or "warm_bedroom"),
        "room_wet_voice": float(snd_sec.get("room_wet_voice", 0.035)),
        "room_wet_foley": float(snd_sec.get("room_wet_foley", 0.16)),
        "prefer_real_assets": bool(snd_sec.get("prefer_real_assets", True)),
    }
    subtitle_dict: dict[str, Any] = {
        "mode": str(sub_sec.get("subtitle_mode", "bilingual_jp_zh")),
        "burn_in": bool(sub_sec.get("burn_subtitles", True)),
        "export_markdown": bool(sub_sec.get("export_markdown_script", True)),
        "font_primary": str(sub_sec.get("subtitle_font_primary", "Noto Sans CJK SC")),
        "font_secondary": str(sub_sec.get("subtitle_font_secondary", "Microsoft YaHei")),
        "font_size_primary": int(sub_sec.get("subtitle_font_size_primary", 50)),
        "font_size_secondary": int(sub_sec.get("subtitle_font_size_secondary", 34)),
        "blur": float(sub_sec.get("subtitle_blur", 1.8)),
        "safe_margin_v": int(sub_sec.get("subtitle_safe_margin_v", 52)),
    }
    video_dict: dict[str, Any] = {
        "output_format": str(vid_sec.get("output_format", "mp4")),
        "resolution": str(vid_sec.get("resolution", "720p")),
        "fps": int(vid_sec.get("video_fps", 24)),
        "crf": int(vid_sec.get("video_crf", 23)),
        "audio_bitrate_kbps": int(vid_sec.get("audio_bitrate_kbps", 192)),
        "target_lufs": float(vid_sec.get("target_lufs", -18.0)),
        "true_peak_dbtp": float(vid_sec.get("true_peak_dbtp", -1.5)),
        "encoder_preference": str(vid_sec.get("encoder_preference", "auto")),
        "visual_theme": str(sub_sec.get("visual_theme", "starlight_bokeh")),
        "ken_burns_enabled": bool(sub_sec.get("ken_burns_enabled", False)),
        "bokeh_density": int(sub_sec.get("bokeh_density", 0)),
        "audio_glow_bar_enabled": bool(sub_sec.get("audio_glow_bar_enabled", False)),
        "ffmpeg_path": str(vid_sec.get("ffmpeg_path") or ""),
    }

    if preset_id and preset_id != "custom":
        try:
            preset = get_preset(preset_id)

            binaural_key_map = {
                "pan_width_scale": "pan_width_scale",
                "proximity_warmth_db": "proximity_warmth_db",
                "deesser_strength": "deesser_strength",
                "breath_softening": "breath_softening",
                "crossfade_ms": "crossfade_ms",
            }
            p_bin = preset.binaural.to_dict()
            for model_key, schema_key in binaural_key_map.items():
                if not _is_user_customized(bin_sec, "binaural", schema_key):
                    binaural_dict[model_key] = p_bin[model_key]

            soundscape_key_map = {
                "ambient_mix_percent": "ambient_mix_percent",
                "rain": "rain_level",
                "raindrops": "raindrops_level",
                "fireplace": "fireplace_level",
                "wind": "wind_level",
                "fabric": "fabric_level",
                "heartbeat": "heartbeat_level",
                "heartbeat_bpm": "heartbeat_bpm",
                "room_tone": "room_tone_level",
                "ducking_depth_db": "ducking_depth_db",
                "ducking_release_ms": "ducking_release_ms",
                "mix_mode": "mix_mode",
                "ms_carve_depth_db": "ms_carve_depth_db",
                "ms_carve_freq_hz": "ms_carve_freq_hz",
                "room_preset": "room_preset",
                "room_wet_voice": "room_wet_voice",
                "room_wet_foley": "room_wet_foley",
                "prefer_real_assets": "prefer_real_assets",
            }
            p_snd = preset.soundscape.to_dict()
            for model_key, schema_key in soundscape_key_map.items():
                if not _is_user_customized(snd_sec, "soundscape", schema_key):
                    soundscape_dict[model_key] = p_snd[model_key]
            soundscape_dict["seed"] = p_snd["seed"]

            p_sub = preset.subtitle_style.to_dict()
            if not _is_user_customized(sub_sec, "subtitles_visual", "subtitle_mode"):
                if "subtitle_mode" not in sub_sec:
                    subtitle_dict["mode"] = p_sub["mode"]
            if not _is_user_customized(sub_sec, "subtitles_visual", "subtitle_blur"):
                subtitle_dict["blur"] = p_sub["blur"]
            subtitle_dict["fade_in_ms"] = p_sub["fade_in_ms"]
            subtitle_dict["fade_out_ms"] = p_sub["fade_out_ms"]

            if not _is_user_customized(sub_sec, "subtitles_visual", "visual_theme"):
                video_dict["visual_theme"] = preset.video.visual_theme
            if not _is_user_customized(vid_sec, "video_delivery", "target_lufs"):
                video_dict["target_lufs"] = preset.video.target_lufs
            if not _is_user_customized(vid_sec, "video_delivery", "true_peak_dbtp"):
                video_dict["true_peak_dbtp"] = preset.video.true_peak_dbtp
            if not _is_user_customized(sub_sec, "subtitles_visual", "bokeh_density"):
                video_dict["bokeh_density"] = preset.video.bokeh_density
        except KeyError:
            pass

    if isinstance(overrides, Mapping):
        if isinstance(overrides.get("binaural"), Mapping):
            safe_bin = {
                k: v for k, v in overrides["binaural"].items() if k != "custom_sofa_path"
            }
            binaural_dict.update(safe_bin)
        if isinstance(overrides.get("soundscape"), Mapping):
            soundscape_dict.update(overrides["soundscape"])
        if isinstance(overrides.get("subtitle_style"), Mapping):
            subtitle_dict.update(overrides["subtitle_style"])
        if isinstance(overrides.get("video"), Mapping):
            safe_vid = {
                k: v for k, v in overrides["video"].items() if k != "ffmpeg_path"
            }
            video_dict.update(safe_vid)

    return (
        BinauralConfig.from_dict(binaural_dict),
        SoundscapeConfig.from_dict(soundscape_dict),
        SubtitleStyleConfig.from_dict(subtitle_dict),
        VideoRenderConfig.from_dict(video_dict),
    )


def apply_plugin_config_to_storyboard(
    storyboard_payload: Mapping[str, Any],
    plugin_config: Mapping[str, Any],
) -> AsmrStoryboard:
    """Hydrate a caller-supplied storyboard dict with preset & plugin defaults."""
    data = dict(storyboard_payload)
    preset_id = str(
        data.get("preset_id")
        or plugin_config.get("general", {}).get("default_preset")
        or "sleep_whisper"
    ).strip()
    overrides = {
        k: data[k]
        for k in ("binaural", "soundscape", "subtitle_style", "video")
        if isinstance(data.get(k), Mapping)
    }
    binaural, soundscape, subtitle_style, video = build_configs_from_plugin_and_preset(
        plugin_config,
        preset_id=preset_id,
        overrides=overrides,
    )
    data["preset_id"] = preset_id
    data["binaural"] = binaural.to_dict()
    data["soundscape"] = soundscape.to_dict()
    data["subtitle_style"] = subtitle_style.to_dict()
    data["video"] = video.to_dict()
    if not data.get("language_pair"):
        data["language_pair"] = str(
            plugin_config.get("general", {}).get("default_language_pair") or "ja-zh"
        )
    return AsmrStoryboard.from_dict(data)


__all__ = [
    "AsmrConfigManager",
    "SCHEMA_SECTIONS",
    "SECRET_KEYS",
    "apply_plugin_config_to_storyboard",
    "build_configs_from_plugin_and_preset",
    "build_pipeline_options",
    "build_t2a_configs_from_plugin_config",
]
