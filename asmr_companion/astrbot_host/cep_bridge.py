"""Native pure-dict CEP v2.5 extension bridge for 陪伴ASMR.

100% MIT clean-room implementation:
- ZERO imports of ``astrbot_plugin_private_companion`` internals.
- Pure-dict duck-typed registration against the CEP v2.5 host API:
  * ``register_extension`` / ``unregister_extension``
  * ``register_contribution`` / ``unregister_contribution`` (``smart_upgrade``, ``performance_tuning``)
  * ``register_capability_panel`` / ``unregister_capability_panel``
  * ``register_ui_extension_card`` / ``unregister_ui_extension_card``
  * ``get_extension_target`` / ``get_role_public_identity``
  * ``generate_role_image`` (``media.image.generate``)
  * ``begin_activity_lease`` / ``heartbeat_activity_lease`` / ``end_activity_lease``
  * ``record_external_afterglow`` (``afterglow.record``)
  * ``publish_activity_event`` / ``apublish_activity_event``
- Works 100% standalone when ``private_companion`` is absent (honest ``standalone``
  status, zero errors, zero ghost state on ``terminate()``).

ZERO stdlib logging, ZERO print(), ZERO __del__, ZERO sync file I/O in async def.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ._log import logger
from ..core.models import AsmrJob, AsmrStoryboard

COMPANION_PLUGIN_ID = "astrbot_plugin_private_companion"
PLUGIN_ID = "astrbot_plugin_asmr_companion"
PLUGIN_DISPLAY_NAME = "陪伴ASMR"
CEP_PROTOCOL_VERSION = "2.5"
PANEL_ID = "asmr_companion.main"
UI_CARD_ID = "asmr_companion"
PLUGIN_VIEW_ROUTE = f"/#/plugin-view/{PLUGIN_ID}/{quote(PLUGIN_DISPLAY_NAME, safe='')}"

REQUESTED_CAPABILITIES: tuple[str, ...] = (
    "role_identity.read",
    "role_context.read",
    "media.image.generate",
    "artifacts.read",
    "activity_lease.manage",
    "afterglow.record",
)

COVER_FAILOVER_ERROR_CODES: frozenset[str] = frozenset(
    {
        "backend_result_unconfirmed",
        "image_generation_timeout",
        "timeout",
        "transport_error",
    }
)

_COVER_FATAL_ERROR_CODES: frozenset[str] = frozenset(
    {
        "unauthorized",
        "permission_denied",
        "forbidden",
        "invalid_request",
        "role_id_mismatch",
    }
)

_AUTO_IMAGE_ROUTE_ENTRY: dict[str, Any] = {
    "route": "auto",
    "label": "自动跟随陪伴默认顺序 (auto)",
    "backend": "auto",
    "available": True,
    "kind": "auto",
}


def _normalize_image_route_item(item: Any) -> dict[str, Any] | None:
    """Normalize a host image route record into a redacted safe dict (zero secrets/URLs)."""
    if isinstance(item, str):
        rid = item.strip()
        if not rid or len(rid) > 120 or any(c in rid for c in ("\x00", "\r", "\n")):
            return None
        kind = "online" if rid.startswith("online:") else rid.lower()[:32]
        return {
            "route": rid,
            "label": rid,
            "backend": kind,
            "available": True,
            "kind": kind,
        }
    if not isinstance(item, Mapping):
        return None
    rid = str(item.get("route") or item.get("route_id") or "").strip()
    if not rid or len(rid) > 120 or any(c in rid for c in ("\x00", "\r", "\n")):
        return None
    raw_kind = str(item.get("kind") or "").strip().lower()
    if not raw_kind:
        raw_kind = "online" if rid.startswith("online:") else rid.lower()
    kind = raw_kind[:32]
    raw_backend = str(item.get("backend") or kind).strip().lower()[:48]
    raw_label = str(item.get("label") or item.get("name") or rid).strip()[:120]
    available = True if item.get("available") is None else bool(item.get("available"))
    return {
        "route": rid,
        "label": raw_label or rid,
        "backend": raw_backend or kind,
        "available": available,
        "kind": kind,
    }


def find_companion_extension_api(context: Any) -> Any | None:
    """Discover active private_companion extension_api via pure duck-typing only."""
    if context is None:
        return None

    star = None
    get_star = getattr(context, "get_registered_star", None)
    if callable(get_star):
        try:
            cand = get_star(COMPANION_PLUGIN_ID)
            if cand is not None and bool(getattr(cand, "activated", False)):
                star = cand
        except Exception:
            star = None

    if star is None:
        get_all = getattr(context, "get_all_stars", None)
        if callable(get_all):
            try:
                stars = get_all() or ()
            except Exception:
                stars = ()
            for cand in stars:
                pid = getattr(cand, "root_dir_name", None) or getattr(cand, "name", None)
                if pid == COMPANION_PLUGIN_ID and bool(getattr(cand, "activated", False)):
                    star = cand
                    break

    if star is None:
        return None
    star_cls = getattr(star, "star_cls", None)
    return getattr(star_cls, "extension_api", None)


def _is_host_api_alive(api: Any | None) -> bool:
    if api is None:
        return False
    is_live = getattr(api, "is_live", None)
    if callable(is_live):
        try:
            if not bool(is_live()):
                return False
        except Exception:
            return False
    bus = getattr(api, "extension_bus", None)
    if bus is not None and bool(getattr(bus, "closed", False)):
        return False
    if getattr(api, "_terminated", False) is True:
        return False
    return True


def _copy_image_file_sync(src: str | Path, dst: str | Path) -> str | None:
    src_p = Path(src)
    if not src_p.is_file() or src_p.stat().st_size == 0:
        return None
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src_p), str(dst_p))
    return str(dst_p)


def _write_image_bytes_atomic_sync(data: bytes, dst: str | Path) -> str | None:
    if not data:
        return None
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = dst_p.with_suffix(f"{dst_p.suffix}.tmp.{os.getpid()}")
    try:
        tmp_p.write_bytes(data)
        os.replace(str(tmp_p), str(dst_p))
        return str(dst_p)
    except OSError:
        try:
            if tmp_p.exists():
                tmp_p.unlink()
        except OSError:
            pass
        return None


def _extract_umo_from_target(target: Mapping[str, Any]) -> str:
    explicit_umo = str(
        target.get("umo") or target.get("unified_msg_origin") or ""
    ).strip()
    if explicit_umo:
        return explicit_umo
    session_id = str(target.get("session_id") or "").strip()
    if session_id and ":" in session_id:
        return session_id
    platform = str(target.get("platform") or "").strip()
    uid = str(target.get("user_id") or session_id or "").strip()
    if platform and uid:
        return f"{platform}:FriendMessage:{uid}"
    return ""


def _call_with_filtered_kwargs(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call a host API method passing only kwargs accepted by its signature."""
    try:
        sig = inspect.signature(fn)
        accepts_var_kw = any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if accepts_var_kw:
            return fn(*args, **kwargs)
        filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
        return fn(*args, **filtered)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)


async def _invoke_maybe_async(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
        getattr(fn, "__call__", None)
    ):
        return await _call_with_filtered_kwargs(fn, *args, **kwargs)
    res = await asyncio.to_thread(_call_with_filtered_kwargs, fn, *args, **kwargs)
    if inspect.isawaitable(res):
        return await res
    return res


def _build_smart_upgrade_fields() -> list[dict[str, Any]]:
    """Safe CEP v2.5 smart_upgrade slot fields (zero secrets/paths)."""
    return [
        {
            "key": "inherit_role_identity",
            "type": "bool",
            "label": "继承陪伴角色人设与称呼",
            "description": "制作 ASMR 剧本时自动带入角色名称与当下氛围",
            "default": True,
        },
        {
            "key": "auto_generate_role_cover",
            "type": "bool",
            "label": "自动生成角色一致封面",
            "description": "调用陪伴画图管线生成专属夜景封面，失败自动回退星光主题",
            "default": True,
        },
        {
            "key": "acquire_activity_lease",
            "type": "bool",
            "label": "录制与共听期间挂起免打扰租约",
            "description": "渲染与沉浸共听期间避免主动联系消息突然打断氛围",
            "default": True,
        },
        {
            "key": "record_afterglow_on_complete",
            "type": "bool",
            "label": "完成后写入温柔余韵衔接私聊",
            "description": "让角色在收听结束后的对话中自然延续耳畔哄睡余韵",
            "default": True,
        },
        {
            "key": "default_preset",
            "type": "select",
            "label": "默认 ASMR 场景预设",
            "description": "默认载入的 3D 双耳与声景配方",
            "default": "sleep_whisper",
            "options": [
                {"value": "sleep_whisper", "label": "耳畔哄睡"},
                {"value": "rainy_fireplace", "label": "雨夜壁炉"},
                {"value": "heartbeat_hug", "label": "贴胸心跳"},
                {"value": "morning_soft", "label": "轻语早安"},
                {"value": "custom", "label": "全自定义"},
            ],
        },
    ]


def _build_tuning_fields() -> list[dict[str, Any]]:
    """Safe CEP v2.5 performance_tuning slot fields (zero secrets/paths)."""
    return [
        {
            "key": "max_concurrent_jobs",
            "type": "number",
            "integer": True,
            "min": 1,
            "max": 8,
            "step": 1,
            "unit": "个",
            "label": "最大并发渲染任务数",
            "description": "后台同时渲染的 ASMR 作品数量上限",
            "default": 2,
        },
        {
            "key": "tts_concurrency",
            "type": "number",
            "integer": True,
            "min": 1,
            "max": 8,
            "step": 1,
            "unit": "路",
            "label": "单任务并发配音路数",
            "description": "并行合成台词片段的并发请求数",
            "default": 3,
        },
        {
            "key": "target_lufs",
            "type": "number",
            "integer": False,
            "min": -24.0,
            "max": -12.0,
            "step": 0.5,
            "unit": "LUFS",
            "label": "睡前响度归一化目标",
            "description": "双遍 EBU R128 综合响度目标，推荐 -18 LUFS",
            "default": -18.0,
        },
        {
            "key": "deesser_strength",
            "type": "number",
            "integer": False,
            "min": 0.0,
            "max": 1.0,
            "step": 0.05,
            "label": "6.8 kHz 动态齿音抑制强度",
            "description": "柔化气声与高频齿音，深夜戴耳机更舒适",
            "default": 0.55,
        },
        {
            "key": "resolution",
            "type": "select",
            "label": "视频输出分辨率",
            "description": "推荐 720p 兼顾画质与聊天推送速度",
            "default": "720p",
            "options": [
                {"value": "480p", "label": "480p 轻量"},
                {"value": "720p", "label": "720p 均衡推荐"},
                {"value": "1080p", "label": "1080p 臻享"},
            ],
        },
    ]


class AsmrCepBridge:
    """MIT-safe pure-dict CEP v2.5 bridge with full standalone fallback."""

    def __init__(
        self,
        plugin: Any,
        config_manager: Any,
        *,
        context: Any | None = None,
        status_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._plugin = plugin
        self._config_manager = config_manager
        self._context = context if context is not None else getattr(plugin, "context", None)
        self._status_provider = status_provider
        self._api: Any | None = None
        self._extension_token: str = ""
        self._contribution_tokens: list[tuple[str, str, str]] = []  # (slot, section_id, token)
        self._panel_token: str = ""
        self._ui_card_token: str = ""
        self._active_leases: dict[str, dict[str, Any]] = {}
        self._cached_role: dict[str, Any] = {}
        self._cached_auth_version: str = ""
        self._last_target_probe: dict[str, Any] = {}
        self._event_unsub: Callable[[], Any] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._last_diagnostics: list[dict[str, Any]] = []
        self._terminated: bool = False

    def is_active(self) -> bool:
        if self._terminated:
            return False
        cfg = self._config_manager.get_config()
        return bool(cfg.get("general", {}).get("enabled", True)) and bool(
            cfg.get("cep", {}).get("enable_cep_integration", True)
        )

    @property
    def is_connected(self) -> bool:
        if self._terminated or self._api is None:
            return False
        if not bool(
            self._config_manager.get_config()
            .get("cep", {})
            .get("enable_cep_integration", True)
        ):
            return False
        return _is_host_api_alive(self._api)

    def _cep_cfg(self) -> Mapping[str, Any]:
        cfg = self._config_manager.get_config()
        cep = cfg.get("cep")
        return cep if isinstance(cep, Mapping) else {}

    def try_attach(self) -> bool:
        """Probe active private_companion extension_api once and bind if available."""
        if self._terminated or not bool(self._cep_cfg().get("enable_cep_integration", True)):
            return False
        api = find_companion_extension_api(self._context)
        if api is None:
            return False
        return self.bind(api)

    def bind(self, extension_api: Any) -> bool:
        """Bind CEP v2.5 extension, slot contributions, panel & UI card idempotently."""
        if extension_api is None or self._terminated:
            return False
        if not bool(self._cep_cfg().get("enable_cep_integration", True)):
            return False
        if not _is_host_api_alive(extension_api):
            return False

        if self._api is extension_api and (
            self._extension_token or self._contribution_tokens or self._ui_card_token
        ):
            return True

        if self._api is not None and self._api is not extension_api:
            self.detach()

        self._api = extension_api
        self._last_diagnostics = []

        # 1. Register CEP v2.5 extension manifest/identity
        reg_ext = getattr(extension_api, "register_extension", None)
        if callable(reg_ext):
            try:
                tok = _call_with_filtered_kwargs(
                    reg_ext,
                    PLUGIN_ID,
                    capabilities=REQUESTED_CAPABILITIES,
                    plugin_id=PLUGIN_ID,
                    display_name=PLUGIN_DISPLAY_NAME,
                    plugin=self._plugin,
                    enabled=True,
                    is_active=self.is_active,
                    protocol_version=CEP_PROTOCOL_VERSION,
                    schema_version="cep.manifest.v2.5",
                    metadata={
                        "display_name": PLUGIN_DISPLAY_NAME,
                        "category": "media_companion",
                        "plugin_view_route": PLUGIN_VIEW_ROUTE,
                        "slots": ["smart_upgrade", "performance_tuning"],
                    },
                )
                if isinstance(tok, str) and tok.strip():
                    self._extension_token = tok.strip()
                elif isinstance(tok, Mapping) and tok.get("extension_token"):
                    self._extension_token = str(tok["extension_token"]).strip()
            except Exception as exc:
                self._record_local_diag("error", "register_extension_failed", type(exc).__name__)
                logger.warning(f"[陪伴ASMR] CEP v2.5 register_extension 异常: {type(exc).__name__}")

        # 2. Register CEP v2.5 declarative slot contributions (smart_upgrade + performance_tuning)
        reg_contrib = getattr(extension_api, "register_contribution", None)
        if callable(reg_contrib):
            self._register_slot_contributions(reg_contrib)

        # 3. Register Companion Cottage quick-entry card / capability panel
        if bool(self._cep_cfg().get("register_companion_panel", True)):
            self._register_panel_and_card(extension_api)

        # 4. Subscribe to permission change events if host API supports it
        sub_fn = getattr(extension_api, "subscribe_event", None)
        if callable(sub_fn):
            try:
                def _on_perm_changed(payload: Any = None) -> None:
                    if isinstance(payload, Mapping):
                        eid = str(payload.get("extension_id") or "").strip()
                        if eid and eid != PLUGIN_ID:
                            return
                    self._schedule_refresh_status()

                unsub = _call_with_filtered_kwargs(
                    sub_fn,
                    "extension.permissions_changed",
                    _on_perm_changed,
                    extension_id=PLUGIN_ID,
                    extension_token=self._extension_token,
                )
                if callable(unsub):
                    self._event_unsub = unsub
            except Exception:
                self._event_unsub = None

        # 5. Initial synchronous target probe + async role hydration (if event loop running)
        self._last_target_probe = self._resolve_target_detail_sync()
        self._schedule_refresh_status()

        logger.info(
            f"[陪伴ASMR] 已热挂载 CEP v2.5 陪伴联动 "
            f"(ext={'✓' if self._extension_token else '✗'}, "
            f"slots={len(self._contribution_tokens)}, "
            f"card={'✓' if self._ui_card_token else '✗'})"
        )
        return True

    def _schedule_refresh_status(self) -> None:
        if self._terminated or not self.is_connected:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.refresh_status())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _register_slot_contributions(self, reg_contrib: Callable[..., Any]) -> None:
        specs = (
            {
                "extension_id": PLUGIN_ID,
                "slot": "smart_upgrade",
                "section_id": "asmr_companion.smart_upgrade",
                "title": "陪伴ASMR · 智能联动",
                "description": "配置角色人设继承、专属封面生成、免打扰租约与余韵衔接",
                "order": 60,
                "version": "1.0.0",
                "display_name": PLUGIN_DISPLAY_NAME,
                "icon": "headphones",
                "tags": ["asmr", "audio", "companion"],
                "fields": _build_smart_upgrade_fields(),
                "get_values": self._get_smart_upgrade_values,
                "patch_values": self._patch_smart_upgrade_values,
                "is_active": self.is_active,
            },
            {
                "extension_id": PLUGIN_ID,
                "slot": "performance_tuning",
                "section_id": "asmr_companion.tuning",
                "title": "陪伴ASMR · 声学与性能调优",
                "description": "调节渲染并发度、睡前响度目标、动态齿音抑制与输出分辨率",
                "order": 65,
                "version": "1.0.0",
                "display_name": PLUGIN_DISPLAY_NAME,
                "icon": "sliders",
                "tags": ["asmr", "tuning", "audio"],
                "fields": _build_tuning_fields(),
                "get_values": self._get_tuning_values,
                "patch_values": self._patch_tuning_values,
                "is_active": self.is_active,
            },
        )
        for spec in specs:
            try:
                res = _call_with_filtered_kwargs(
                    reg_contrib,
                    spec,
                    extension_token=self._extension_token,
                    plugin_id=PLUGIN_ID,
                    plugin=self._plugin,
                )
                if isinstance(res, Mapping) and res.get("ok"):
                    tok = str(res.get("contribution_token") or res.get("contribution_id") or "")
                    self._contribution_tokens.append((spec["slot"], spec["section_id"], tok))
                elif isinstance(res, Mapping) and not res.get("ok"):
                    self._record_local_diag(
                        "error",
                        str(res.get("error") or "register_contribution_failed"),
                        str(res.get("message_zh") or res.get("reason") or ""),
                    )
            except Exception as exc:
                self._record_local_diag("error", "register_contribution_exception", type(exc).__name__)
                logger.warning(
                    f"[陪伴ASMR] CEP v2.5 注册槽位 {spec['slot']} 失败: {type(exc).__name__}"
                )

    def _register_panel_and_card(self, extension_api: Any) -> None:
        reg_card = getattr(extension_api, "register_ui_extension_card", None)
        if callable(reg_card):
            card_spec = {
                "id": UI_CARD_ID,
                "plugin_id": PLUGIN_ID,
                "title": PLUGIN_DISPLAY_NAME,
                "subtitle": "3D近场双耳 · 零版权声景 · 双语柔光字幕工坊",
                "route": PLUGIN_VIEW_ROUTE,
                "icon": "headphones",
                "supports_theme_sync": True,
                "priority": 65,
                "order": 40,
                "is_active": self.is_active,
            }
            try:
                tok = _call_with_filtered_kwargs(reg_card, card_spec)
                if isinstance(tok, str) and tok.strip():
                    self._ui_card_token = tok.strip()
                else:
                    self._ui_card_token = UI_CARD_ID
            except Exception as exc:
                logger.debug(f"[陪伴ASMR] register_ui_extension_card skipped: {type(exc).__name__}")

        reg_panel = getattr(extension_api, "register_capability_panel", None)
        if callable(reg_panel):
            try:
                tok = _call_with_filtered_kwargs(
                    reg_panel,
                    PANEL_ID,
                    plugin_id=PLUGIN_ID,
                    plugin=self._plugin,
                    slot="understanding.voice",
                    secondary_slots=("models.voice",),
                    title=PLUGIN_DISPLAY_NAME,
                    subtitle="长篇双语 3D 近场双耳 ASMR 音视频工坊",
                    icon="headphones",
                    priority=65,
                    is_active=self.is_active,
                    get_status=self.get_capability_panel_status,
                    settings_schema=_build_smart_upgrade_fields(),
                    update_settings=self._patch_smart_upgrade_values,
                    config_route=PLUGIN_VIEW_ROUTE,
                )
                if isinstance(tok, str) and tok.strip():
                    self._panel_token = tok.strip()
            except Exception as exc:
                logger.debug(f"[陪伴ASMR] register_capability_panel skipped: {type(exc).__name__}")

    def _get_smart_upgrade_values(self) -> dict[str, Any]:
        cfg = self._config_manager.get_config()
        cep = cfg.get("cep", {})
        gen = cfg.get("general", {})
        return {
            "inherit_role_identity": bool(cep.get("inherit_role_identity", True)),
            "auto_generate_role_cover": bool(cep.get("auto_generate_role_cover", True)),
            "acquire_activity_lease": bool(cep.get("acquire_activity_lease", True)),
            "record_afterglow_on_complete": bool(cep.get("record_afterglow_on_complete", True)),
            "default_preset": str(gen.get("default_preset", "sleep_whisper")),
        }

    def _patch_smart_upgrade_values(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        for key in (
            "inherit_role_identity",
            "auto_generate_role_cover",
            "acquire_activity_lease",
            "record_afterglow_on_complete",
        ):
            if key in patch:
                updates[f"cep.{key}"] = patch[key]
        if "default_preset" in patch:
            updates["general.default_preset"] = patch["default_preset"]
        if updates:
            self._config_manager.update_config_sync({"updates": updates})
        return {"ok": True, "values": self._get_smart_upgrade_values()}

    def _get_tuning_values(self) -> dict[str, Any]:
        cfg = self._config_manager.get_config()
        perf = cfg.get("performance", {})
        vid = cfg.get("video_delivery", {})
        bin_sec = cfg.get("binaural", {})
        return {
            "max_concurrent_jobs": int(perf.get("max_concurrent_jobs", 2)),
            "tts_concurrency": int(perf.get("tts_concurrency", 3)),
            "target_lufs": float(vid.get("target_lufs", -18.0)),
            "deesser_strength": float(bin_sec.get("deesser_strength", 0.55)),
            "resolution": str(vid.get("resolution", "720p")),
        }

    def _patch_tuning_values(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if "max_concurrent_jobs" in patch:
            updates["performance.max_concurrent_jobs"] = patch["max_concurrent_jobs"]
        if "tts_concurrency" in patch:
            updates["performance.tts_concurrency"] = patch["tts_concurrency"]
        if "target_lufs" in patch:
            updates["video_delivery.target_lufs"] = patch["target_lufs"]
        if "deesser_strength" in patch:
            updates["binaural.deesser_strength"] = patch["deesser_strength"]
        if "resolution" in patch:
            updates["video_delivery.resolution"] = patch["resolution"]
        if updates:
            self._config_manager.update_config_sync({"updates": updates})
        return {"ok": True, "values": self._get_tuning_values()}

    def get_capability_panel_status(self) -> dict[str, Any]:
        extra = self._status_provider() if callable(self._status_provider) else {}
        return {
            "schema": "companion.capability-status.v1",
            "state": "ready" if self.is_active() else "disabled",
            "state_label": "已就绪" if self.is_active() else "已暂停",
            "summary": "陪伴ASMR 工坊运行中，支持 48kHz 3D 近场双耳与零版权自然声景。",
            "values": self._get_smart_upgrade_values(),
            "metrics": extra,
        }

    def _record_local_diag(self, status: str, code: str, message: str) -> None:
        self._last_diagnostics.append(
            {
                "status": status,
                "code": code,
                "message": message[:180],
                "updated_at": time.time(),
            }
        )
        if len(self._last_diagnostics) > 12:
            self._last_diagnostics = self._last_diagnostics[-12:]

    def _resolve_target_detail_sync(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
    ) -> dict[str, Any]:
        """Probe host get_extension_target() preserving ok/error/capabilities metadata."""
        if not self.is_connected or self._api is None:
            return {"ok": False, "error": "standalone", "reason": "standalone"}
        get_target = getattr(self._api, "get_extension_target", None)
        if not callable(get_target):
            return {
                "ok": False,
                "error": "host_method_unavailable",
                "reason": "host_method_unavailable",
            }
        try:
            res = _call_with_filtered_kwargs(
                get_target,
                extension_id=PLUGIN_ID,
                extension_token=self._extension_token,
                user_id=user_id,
                role_id=role_id,
                window_id=window_id,
            )
            if isinstance(res, Mapping):
                return dict(res)
        except Exception as exc:
            return {"ok": False, "error": type(exc).__name__, "reason": type(exc).__name__}
        return {"ok": False, "error": "account_not_authorized", "reason": "account_not_authorized"}

    def _resolve_target_sync(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
    ) -> dict[str, Any]:
        res = self._resolve_target_detail_sync(
            user_id=user_id, role_id=role_id, window_id=window_id
        )
        if res.get("ok"):
            return res
        return {}

    def _list_authorized_targets_sync(self) -> list[dict[str, Any]]:
        """Collect all authorized private windows from host (list method if present, else single target)."""
        if not self.is_connected or self._api is None:
            return []
        for method_name in (
            "list_extension_targets",
            "list_authorized_windows",
            "get_authorized_windows",
        ):
            fn = getattr(self._api, method_name, None)
            if not callable(fn):
                continue
            try:
                res = _call_with_filtered_kwargs(
                    fn,
                    extension_id=PLUGIN_ID,
                    extension_token=self._extension_token,
                )
                raw_items: Any = None
                if isinstance(res, Mapping) and res.get("ok"):
                    raw_items = res.get("targets") or res.get("windows") or res.get("items")
                elif isinstance(res, (list, tuple)):
                    raw_items = res
                if isinstance(raw_items, (list, tuple)):
                    out = [dict(item) for item in raw_items if isinstance(item, Mapping)]
                    if out:
                        return out
            except Exception:
                continue

        single = self._resolve_target_detail_sync()
        if single.get("ok"):
            return [single]
        return []

    def get_authorized_delivery_targets_sync(self) -> list[dict[str, Any]]:
        """Return deduplicated CEP-authorized private window UMO targets for chat delivery."""
        if not self.is_connected or self._api is None:
            return []
        targets = self._list_authorized_targets_sync()
        results: list[dict[str, Any]] = []
        seen_umos: set[str] = set()
        cached_name = str(self._cached_role.get("display_name") or "").strip()
        cached_role_id = str(self._cached_role.get("role_id") or "").strip()
        for item in targets:
            umo = _extract_umo_from_target(item)
            if not umo or umo in seen_umos:
                continue
            seen_umos.add(umo)
            rid = str(item.get("role_id") or "").strip()
            rname = str(
                item.get("display_name")
                or item.get("role_name")
                or (cached_name if (not rid or rid == cached_role_id) else "")
            ).strip()
            uid = str(item.get("user_id") or "").strip()
            tail = uid or umo.rsplit(":", 1)[-1]
            label = (
                f"{rname} · 陪伴私聊 ({tail})"
                if rname
                else (f"陪伴已授权私聊 ({tail})" if tail else f"陪伴已授权私聊 ({umo})")
            )
            results.append(
                {
                    "umo": umo,
                    "label": label,
                    "source": "cep",
                    "role_id": rid,
                    "role_name": rname,
                    "user_id": uid,
                    "window_id": str(item.get("window_id") or ""),
                }
            )
        return results

    async def get_authorized_delivery_targets(self) -> list[dict[str, Any]]:
        if not self.is_connected or self._api is None:
            return []
        return await asyncio.to_thread(self.get_authorized_delivery_targets_sync)

    async def refresh_status(self) -> dict[str, Any]:
        """Actively probe CEP v2.5 window authorization & hydrate active role identity."""
        if not self.is_connected or self._api is None:
            self._last_target_probe = {"ok": False, "error": "standalone", "reason": "standalone"}
            self._cached_role = {}
            self._cached_auth_version = ""
            return self.get_status()

        target = await asyncio.to_thread(self._resolve_target_detail_sync)
        self._last_target_probe = dict(target)

        if target.get("ok"):
            role_id = str(target.get("role_id") or "").strip()
            user_id = str(target.get("user_id") or "").strip()
            window_id = str(target.get("window_id") or "").strip()
            auth_ver = str(target.get("authorization_version") or "").strip()
            granted = {str(c) for c in (target.get("capabilities") or ()) if c}
            needs_role_fetch = (
                "role_identity.read" in granted
                and (
                    not self._cached_role.get("display_name")
                    or (role_id and self._cached_role.get("role_id") != role_id)
                    or (auth_ver and auth_ver != self._cached_auth_version)
                )
            )
            if needs_role_fetch:
                role_info = await self.get_active_role_identity(
                    user_id=user_id,
                    role_id=role_id,
                    window_id=window_id,
                )
                if role_info:
                    self._cached_auth_version = auth_ver
            elif role_id and not self._cached_role.get("role_id"):
                self._cached_role = {
                    "role_id": role_id,
                    "display_name": str(
                        target.get("display_name") or target.get("role_name") or ""
                    ),
                    "avatar_url": str(target.get("avatar_url") or ""),
                    "ui_theme": str(target.get("ui_theme") or ""),
                }
                self._cached_auth_version = auth_ver
        else:
            # Fail closed: clear stale role cache when authorization is missing or revoked
            self._cached_role = {}
            self._cached_auth_version = ""

        return self.get_status(target_probe=target)

    async def get_active_role_identity(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
    ) -> dict[str, Any]:
        """Read active companion role identity via pure-dict CEP v2.5."""
        if not self.is_connected or self._api is None:
            return {}
        if not bool(self._cep_cfg().get("inherit_role_identity", True)):
            return {}
        fn = getattr(self._api, "get_role_public_identity", None)
        if not callable(fn):
            return {}
        target = await asyncio.to_thread(
            self._resolve_target_sync,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
        )
        try:
            res = await _invoke_maybe_async(
                fn,
                user_id=user_id or str(target.get("user_id") or ""),
                extension_id=PLUGIN_ID,
                extension_token=self._extension_token,
                authorization_version=str(target.get("authorization_version") or ""),
                role_id=role_id or str(target.get("role_id") or ""),
                window_id=window_id or str(target.get("window_id") or ""),
            )
            if isinstance(res, Mapping) and res.get("ok"):
                role_info = {
                    "role_id": str(res.get("role_id") or ""),
                    "display_name": str(
                        res.get("display_name") or res.get("persona_name") or ""
                    ),
                    "avatar_url": str(res.get("avatar_url") or ""),
                    "ui_theme": str(res.get("ui_theme") or ""),
                }
                self._cached_role = role_info
                return dict(role_info)
        except Exception as exc:
            logger.debug(f"[陪伴ASMR] 读取 CEP 角色身份跳过: {type(exc).__name__}")
        return {}

    async def list_image_routes(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
    ) -> dict[str, Any]:
        """Discover redacted CEP image routes via list_image_routes / list_extension_image_routes."""
        configured_route = str(self._cep_cfg().get("cover_image_route") or "auto").strip() or "auto"
        routes: list[dict[str, Any]] = [dict(_AUTO_IMAGE_ROUTE_ENTRY)]
        seen: set[str] = {"auto"}

        if not self.is_connected or self._api is None:
            return {
                "connected": False,
                "supported": False,
                "default_route": "auto",
                "configured_route": configured_route,
                "routes": routes,
                "reason": "standalone",
            }

        target_detail = await asyncio.to_thread(
            self._resolve_target_detail_sync,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
        )
        target = target_detail if target_detail.get("ok") else {}
        eff_user = user_id or str(target.get("user_id") or "")
        eff_win = window_id or str(target.get("window_id") or "")
        eff_role = role_id or str(target.get("role_id") or self._cached_role.get("role_id") or "")
        auth_ver = str(target.get("authorization_version") or "")

        raw_res: Any = None
        last_reason = "unsupported"
        list_fn = getattr(self._api, "list_image_routes", None)
        if callable(list_fn):
            try:
                raw_res = await _invoke_maybe_async(
                    list_fn,
                    PLUGIN_ID,
                    self._extension_token,
                    authorization_version=auth_ver,
                    user_id=eff_user,
                    role_id=eff_role,
                    window_id=eff_win,
                )
            except Exception as exc:
                last_reason = f"host_error:{type(exc).__name__}"
                raw_res = None

        if not (isinstance(raw_res, Mapping) and raw_res.get("ok") is not False and "routes" in raw_res):
            ext_fn = getattr(self._api, "list_extension_image_routes", None)
            if callable(ext_fn):
                try:
                    raw_res = await _invoke_maybe_async(
                        ext_fn,
                        extension_id=PLUGIN_ID,
                        extension_token=self._extension_token,
                        authorization_version=auth_ver,
                        user_id=eff_user,
                        role_id=eff_role,
                        window_id=eff_win,
                    )
                except Exception as exc:
                    last_reason = f"host_error:{type(exc).__name__}"
                    raw_res = None

        if not isinstance(raw_res, Mapping) or raw_res.get("ok") is False:
            err_reason = (
                str(raw_res.get("error_code") or raw_res.get("error") or raw_res.get("reason") or last_reason)
                if isinstance(raw_res, Mapping)
                else last_reason
            )
            return {
                "connected": True,
                "supported": False,
                "default_route": "auto",
                "configured_route": configured_route,
                "routes": routes,
                "reason": err_reason,
            }

        raw_items = raw_res.get("routes")
        if isinstance(raw_items, (list, tuple)):
            for item in raw_items:
                norm = _normalize_image_route_item(item)
                if norm is None or norm["route"] in seen:
                    continue
                seen.add(norm["route"])
                routes.append(norm)

        default_route = str(raw_res.get("default_route") or "").strip() or "auto"
        return {
            "connected": True,
            "supported": True,
            "default_route": default_route,
            "configured_route": configured_route,
            "routes": routes,
            "reason": "",
        }

    async def _materialize_role_image_result(
        self,
        res: Mapping[str, Any],
        output_path: Path,
        *,
        auth_ver: str,
        eff_user: str,
        eff_role: str,
        eff_win: str,
    ) -> tuple[Path | None, str]:
        """Materialize image_path or artifact_id from a successful generate_role_image response."""
        img_path = str(res.get("image_path") or "").strip()
        if img_path:
            copied = await asyncio.to_thread(_copy_image_file_sync, img_path, output_path)
            if copied:
                return Path(copied), ""

        artifact_id = str(res.get("artifact_id") or "").strip()
        if artifact_id:
            read_fn = getattr(self._api, "read_extension_artifact", None)
            if callable(read_fn):
                art_res = await _invoke_maybe_async(
                    read_fn,
                    artifact_id,
                    extension_id=PLUGIN_ID,
                    extension_token=self._extension_token,
                    authorization_version=auth_ver,
                    user_id=eff_user,
                    role_id=eff_role,
                    window_id=eff_win,
                    scope="private",
                )
                if isinstance(art_res, Mapping) and art_res.get("ok"):
                    raw_content = art_res.get("content")
                    img_bytes: bytes = b""
                    if isinstance(raw_content, (bytes, bytearray)):
                        img_bytes = bytes(raw_content)
                    elif isinstance(raw_content, str) and raw_content.strip():
                        try:
                            img_bytes = base64.b64decode(raw_content.strip())
                        except Exception:
                            img_bytes = b""
                    if img_bytes:
                        saved = await asyncio.to_thread(
                            _write_image_bytes_atomic_sync,
                            img_bytes,
                            output_path,
                        )
                        if saved:
                            return Path(saved), ""
                    self._record_local_diag(
                        "warn",
                        "role_cover_artifact_empty",
                        f"read_extension_artifact({artifact_id}) 返回空字节流，已回退程序化封面",
                    )
                    return None, "role_cover_artifact_empty"
                art_err = str(
                    (art_res or {}).get("error")
                    or (art_res or {}).get("reason")
                    or "artifact_read_failed"
                )
                self._record_local_diag(
                    "warn",
                    "role_cover_artifact_read_failed",
                    f"读取角色封面产物失败 ({art_err})，请确认已勾选 artifacts.read 权限",
                )
                return None, art_err
            self._record_local_diag(
                "warn",
                "role_cover_artifact_reader_unavailable",
                "宿主未提供 read_extension_artifact，已回退程序化封面",
            )
            return None, "role_cover_artifact_reader_unavailable"

        self._record_local_diag(
            "warn",
            "role_cover_missing_output",
            "generate_role_image 未返回 image_path 或 artifact_id，已回退程序化封面",
        )
        return None, "role_cover_missing_output"

    async def generate_role_cover_detailed(
        self,
        storyboard: AsmrStoryboard,
        output_path: Path,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
        preferred_route: str = "",
        custom_prompt: str = "",
        failover_on_timeout: bool | None = None,
        cancel_event: asyncio.Event | None = None,
        total_budget_sec: float = 300.0,
        ignore_auto_flag: bool = False,
    ) -> dict[str, Any]:
        """Generate role cover with multi-route timeout failover and structured provenance."""
        meta: dict[str, Any] = {
            "ok": False,
            "path": "",
            "cover_source": "procedural_fallback",
            "cover_route_used": "",
            "cover_fallback_reason": "",
            "cover_attempts": [],
        }
        path = await self.generate_role_cover(
            storyboard,
            output_path,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
            preferred_route=preferred_route,
            custom_prompt=custom_prompt,
            failover_on_timeout=failover_on_timeout,
            cancel_event=cancel_event,
            total_budget_sec=total_budget_sec,
            ignore_auto_flag=ignore_auto_flag,
            result_meta=meta,
        )
        if path is not None:
            meta["ok"] = True
            meta["path"] = str(path)
        return meta

    async def generate_role_cover(
        self,
        storyboard: AsmrStoryboard,
        output_path: Path,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
        preferred_route: str = "",
        custom_prompt: str = "",
        failover_on_timeout: bool | None = None,
        cancel_event: asyncio.Event | None = None,
        total_budget_sec: float = 300.0,
        ignore_auto_flag: bool = False,
        result_meta: dict[str, Any] | None = None,
    ) -> Path | None:
        """Generate role-consistent nocturnal cover via CEP v2.5 media.image.generate + smart failover."""
        def _finish(
            path_out: Path | None,
            *,
            source: str,
            route_used: str,
            reason: str,
            attempts: list[dict[str, Any]],
        ) -> Path | None:
            if result_meta is not None:
                result_meta.update(
                    {
                        "ok": path_out is not None,
                        "path": str(path_out) if path_out is not None else "",
                        "cover_source": source,
                        "cover_route_used": route_used,
                        "cover_fallback_reason": reason,
                        "cover_attempts": list(attempts),
                    }
                )
            return path_out

        if not self.is_connected or self._api is None:
            return _finish(
                None,
                source="procedural_fallback",
                route_used="",
                reason="cep_not_connected",
                attempts=[],
            )
        if not ignore_auto_flag and not bool(
            self._cep_cfg().get("auto_generate_role_cover", True)
        ):
            return _finish(
                None,
                source="procedural_fallback",
                route_used="",
                reason="auto_cover_disabled",
                attempts=[],
            )
        gen_fn = getattr(self._api, "generate_role_image", None)
        if not callable(gen_fn):
            self._record_local_diag("warn", "role_cover_skipped", "host_missing_generate_role_image")
            return _finish(
                None,
                source="procedural_fallback",
                route_used="",
                reason="host_missing_generate_role_image",
                attempts=[],
            )

        target_detail = await asyncio.to_thread(
            self._resolve_target_detail_sync,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
        )
        target = target_detail if target_detail.get("ok") else {}
        eff_user = user_id or str(target.get("user_id") or "")
        eff_win = window_id or str(target.get("window_id") or "")
        auth_ver = str(target.get("authorization_version") or "")
        eff_role = role_id or str(target.get("role_id") or self._cached_role.get("role_id") or "")
        if not eff_role:
            role_info = await self.get_active_role_identity(
                user_id=eff_user, role_id=role_id, window_id=eff_win
            )
            eff_role = str(role_info.get("role_id") or "")
        if not eff_role:
            err_code = str(
                target_detail.get("error") or target_detail.get("reason") or "role_not_resolved"
            )
            self._record_local_diag(
                "warn",
                "role_cover_skipped",
                f"未能解析已授权陪伴角色 ({err_code})，已回退程序化封面",
            )
            logger.info(
                f"[陪伴ASMR] 跳过 CEP 角色封面生成 ({err_code})，自动回退程序化封面"
            )
            return _finish(
                None,
                source="procedural_fallback",
                route_used="",
                reason=err_code,
                attempts=[],
            )

        theme_prompts = {
            "starlight_bokeh": "soft midnight starlight bokeh outside bedroom window, serene dreamy warm bedside lamp",
            "rain_window": "gentle rain droplets on night window glass, cozy indigo indoor reflection, soft warm lamp",
            "fireplace_glow": "warm glowing fireplace hearth at rainy night, soft amber candlelight, cozy blanket atmosphere",
            "aurora_mist": "dreamy soft pastel twilight glow, calm warm cozy bedroom sanctuary, gentle depth of field",
            "minimal_clean": "minimal calm nocturnal indoor ambient lighting, soft cinematic bokeh",
        }
        mood_desc = theme_prompts.get(
            storyboard.video.visual_theme, theme_prompts["starlight_bokeh"]
        )
        clean_custom = str(custom_prompt or "").strip()
        if clean_custom:
            scene_prompt = (
                f"Cinematic tranquil ASMR nocturnal scene illustration, {clean_custom}, "
                f"{mood_desc}, high aesthetic lighting, soft focus background, "
                "NO text labels, NO watermark, NO subtitles."
            )
        else:
            scene_prompt = (
                f"Cinematic tranquil ASMR nocturnal scene illustration, {mood_desc}, "
                "gentle peaceful expression, high aesthetic lighting, soft focus background, "
                "NO text labels, NO watermark, NO subtitles."
            )

        cep_cfg = self._cep_cfg()
        eff_preferred = (
            str(preferred_route or "").strip()
            or str(cep_cfg.get("cover_image_route") or "auto").strip()
            or "auto"
        )
        allow_failover = (
            bool(cep_cfg.get("cover_failover_on_timeout", True))
            if failover_on_timeout is None
            else bool(failover_on_timeout)
        )
        budget_sec = max(10.0, float(total_budget_sec or 300.0))
        deadline = time.monotonic() + budget_sec

        attempts: list[dict[str, Any]] = []
        tried_routes: set[str] = set()
        last_route_used = ""
        last_error_code = ""

        async def _try_once(req_route: str) -> tuple[Path | None, str, str]:
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("ASMR cover generation cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 1.0:
                return None, req_route, "cover_budget_exhausted"

            req_id = f"asmr_cover_{uuid.uuid4().hex[:16]}"
            req_dict: dict[str, Any] = {
                "schema_version": "cep.role_image.v2.5",
                "role_id": eff_role,
                "scene_prompt": scene_prompt,
                "preferred_route": req_route,
                "request_id": req_id,
                "include_identity_refs": True,
                "include_daily_outfit_ref": True,
                "aspect_ratio": "16:9",
                "caller_tag": "asmr_companion_cover",
            }
            try:
                coro = _invoke_maybe_async(
                    gen_fn,
                    PLUGIN_ID,
                    self._extension_token,
                    req_dict,
                    authorization_version=auth_ver,
                    user_id=eff_user,
                    role_id=eff_role,
                    window_id=eff_win,
                    materialize_local_path=True,
                )
                res = await asyncio.wait_for(coro, timeout=remaining)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                attempts.append(
                    {
                        "route": req_route,
                        "requested_route": req_route,
                        "request_id": req_id,
                        "ok": False,
                        "error_code": "timeout",
                    }
                )
                return None, req_route, "timeout"
            except Exception as exc:
                err_name = f"exception:{type(exc).__name__}"
                attempts.append(
                    {
                        "route": req_route,
                        "requested_route": req_route,
                        "request_id": req_id,
                        "ok": False,
                        "error_code": err_name,
                    }
                )
                return None, req_route, err_name

            if isinstance(res, Mapping) and res.get("ok"):
                used = str(res.get("route_used") or req_route).strip() or req_route
                saved_p, mat_err = await self._materialize_role_image_result(
                    res,
                    output_path,
                    auth_ver=auth_ver,
                    eff_user=eff_user,
                    eff_role=eff_role,
                    eff_win=eff_win,
                )
                attempts.append(
                    {
                        "route": used,
                        "requested_route": req_route,
                        "request_id": req_id,
                        "ok": saved_p is not None,
                        "error_code": "" if saved_p is not None else mat_err,
                    }
                )
                if saved_p is not None:
                    return saved_p, used, ""
                return None, used, mat_err or "role_cover_materialize_failed"

            used = (
                str((res or {}).get("route_used") or req_route).strip()
                if isinstance(res, Mapping)
                else req_route
            ) or req_route
            gen_err = str(
                (res or {}).get("error_code")
                or (res or {}).get("error")
                or (res or {}).get("reason")
                or "generate_failed"
            ) if isinstance(res, Mapping) else "generate_failed"
            attempts.append(
                {
                    "route": used,
                    "requested_route": req_route,
                    "request_id": req_id,
                    "ok": False,
                    "error_code": gen_err,
                }
            )
            return None, used, gen_err

        # Primary attempt
        saved_path, used_route, err_code = await _try_once(eff_preferred)
        if saved_path is not None:
            return _finish(
                saved_path,
                source="cep_role_cover",
                route_used=used_route,
                reason="",
                attempts=attempts,
            )

        last_route_used = used_route
        last_error_code = err_code
        tried_routes.add(eff_preferred)
        if used_route:
            tried_routes.add(used_route)

        # Smart failover to up to 2 distinct backup routes on unconfirmed/timeout/transport errors
        if (
            allow_failover
            and err_code in COVER_FAILOVER_ERROR_CODES
            and (deadline - time.monotonic()) > 2.0
        ):
            catalog = await self.list_image_routes(
                user_id=eff_user, role_id=eff_role, window_id=eff_win
            )
            backup_candidates: list[str] = []
            for item in catalog.get("routes") or ():
                if not isinstance(item, Mapping):
                    continue
                cand = str(item.get("route") or "").strip()
                if (
                    not cand
                    or cand == "auto"
                    or item.get("available") is False
                    or cand in tried_routes
                    or cand in backup_candidates
                ):
                    continue
                backup_candidates.append(cand)
                if len(backup_candidates) >= 2:
                    break

            for cand_route in backup_candidates:
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("ASMR cover generation cancelled")
                if (deadline - time.monotonic()) <= 2.0:
                    last_error_code = "cover_budget_exhausted"
                    break
                logger.info(
                    f"[陪伴ASMR] 封面首选线路 ({last_route_used}) 超时未确认 ({last_error_code})，切换备用线路: {cand_route}"
                )
                tried_routes.add(cand_route)
                fb_path, fb_used, fb_err = await _try_once(cand_route)
                if fb_used:
                    tried_routes.add(fb_used)
                if fb_path is not None:
                    return _finish(
                        fb_path,
                        source="cep_role_cover",
                        route_used=fb_used,
                        reason="",
                        attempts=attempts,
                    )
                last_route_used = fb_used or cand_route
                last_error_code = fb_err or last_error_code
                if fb_err in _COVER_FATAL_ERROR_CODES:
                    break

        self._record_local_diag(
            "warn",
            "role_cover_generate_failed",
            f"CEP 角色封面生成未就绪 ({last_error_code})，已回退程序化封面",
        )
        logger.info(
            f"[陪伴ASMR] CEP 角色封面生成回退程序化封面 ({last_error_code})"
        )
        return _finish(
            None,
            source="procedural_fallback",
            route_used=last_route_used,
            reason=last_error_code or "generate_failed",
            attempts=attempts,
        )

    async def acquire_activity_lease(
        self,
        job_id: str,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
        label: str = "录制陪伴ASMR",
        ttl_seconds: float = 600.0,
    ) -> str:
        """Acquire CEP v2.5 busy activity lease during ASMR rendering."""
        if not self.is_connected or self._api is None:
            return ""
        if not bool(self._cep_cfg().get("acquire_activity_lease", True)):
            return ""

        lease_id = f"asmr_lease:{job_id}"
        target = await asyncio.to_thread(
            self._resolve_target_sync,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
        )
        eff_user = user_id or str(target.get("user_id") or "")
        eff_role = role_id or str(target.get("role_id") or "")
        eff_win = window_id or str(target.get("window_id") or "")

        begin_fn = getattr(self._api, "begin_activity_lease", None)
        acquired = False
        if callable(begin_fn):
            try:
                res = await _invoke_maybe_async(
                    begin_fn,
                    lease_id,
                    extension_id=PLUGIN_ID,
                    extension_token=self._extension_token,
                    user_id=eff_user,
                    role_id=eff_role,
                    window_id=eff_win,
                    source_plugin=PLUGIN_ID,
                    kind="asmr_studio",
                    label=label,
                    ttl_seconds=ttl_seconds,
                    metadata={"job_id": job_id},
                )
                acquired = bool(isinstance(res, Mapping) and res.get("ok"))
            except Exception as exc:
                logger.debug(f"[陪伴ASMR] CEP activity_lease 获取跳过: {type(exc).__name__}")

        pub_fn = getattr(self._api, "apublish_activity_event", None) or getattr(
            self._api, "publish_activity_event", None
        )
        if callable(pub_fn):
            try:
                await _invoke_maybe_async(
                    pub_fn,
                    {
                        "extension_id": PLUGIN_ID,
                        "domain": "music",
                        "phase": "start",
                        "session_id": job_id,
                        "user_id": eff_user,
                        "role_id": eff_role,
                        "window_id": eff_win,
                        "activity_label": label,
                        "summary": f"正在制作 {label}",
                        "ttl_seconds": ttl_seconds,
                    },
                    extension_token=self._extension_token,
                    plugin=self._plugin,
                )
            except Exception:
                pass

        if acquired:
            self._active_leases[lease_id] = {
                "lease_id": lease_id,
                "job_id": job_id,
                "user_id": eff_user,
                "role_id": eff_role,
                "window_id": eff_win,
                "acquired_at": time.time(),
            }
            return lease_id
        return ""

    async def heartbeat_activity_lease(
        self,
        lease_id: str,
        *,
        ttl_seconds: float = 600.0,
    ) -> bool:
        """Renew an active CEP v2.5 activity lease during long renders."""
        if not lease_id or not self.is_connected or self._api is None:
            return False
        hb_fn = getattr(self._api, "heartbeat_activity_lease", None)
        if not callable(hb_fn):
            return False
        meta = self._active_leases.get(lease_id, {})
        try:
            res = await _invoke_maybe_async(
                hb_fn,
                lease_id,
                extension_id=PLUGIN_ID,
                extension_token=self._extension_token,
                ttl_seconds=ttl_seconds,
                user_id=str(meta.get("user_id") or "") or None,
                role_id=str(meta.get("role_id") or ""),
                window_id=str(meta.get("window_id") or ""),
            )
            return bool(isinstance(res, Mapping) and res.get("ok"))
        except Exception:
            return False

    async def release_activity_lease(
        self,
        lease_id: str,
        *,
        outcome: str = "completed",
        summary: str = "",
    ) -> bool:
        """Release a previously acquired CEP v2.5 activity lease."""
        meta = self._active_leases.pop(lease_id, None)
        if not lease_id or self._api is None:
            return False
        end_fn = getattr(self._api, "end_activity_lease", None)
        ended = False
        if callable(end_fn):
            try:
                res = await _invoke_maybe_async(
                    end_fn,
                    lease_id,
                    extension_id=PLUGIN_ID,
                    extension_token=self._extension_token,
                    outcome=outcome,
                    summary=summary,
                    user_id=(str(meta.get("user_id") or "") or None) if meta else None,
                    role_id=str(meta.get("role_id") or "") if meta else "",
                    window_id=str(meta.get("window_id") or "") if meta else "",
                )
                ended = bool(isinstance(res, Mapping) and res.get("ok"))
            except Exception as exc:
                logger.debug(f"[陪伴ASMR] CEP activity_lease 释放跳过: {type(exc).__name__}")

        if meta is not None:
            pub_fn = getattr(self._api, "apublish_activity_event", None) or getattr(
                self._api, "publish_activity_event", None
            )
            if callable(pub_fn):
                try:
                    await _invoke_maybe_async(
                        pub_fn,
                        {
                            "extension_id": PLUGIN_ID,
                            "domain": "music",
                            "phase": "end",
                            "session_id": str(meta.get("job_id") or lease_id),
                            "user_id": str(meta.get("user_id") or ""),
                            "role_id": str(meta.get("role_id") or ""),
                            "window_id": str(meta.get("window_id") or ""),
                            "activity_label": "陪伴ASMR",
                            "summary": summary or f"陪伴ASMR 任务状态: {outcome}",
                        },
                        extension_token=self._extension_token,
                        plugin=self._plugin,
                    )
                except Exception:
                    pass
        return ended

    async def record_afterglow(
        self,
        job: AsmrJob,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
        delivery_receipt: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write gentle post-session afterglow into CEP v2.5 host on job completion."""
        if not self.is_connected or self._api is None:
            return {"ok": False, "skipped": True, "reason": "standalone"}
        if not bool(self._cep_cfg().get("record_afterglow_on_complete", True)):
            return {"ok": False, "skipped": True, "reason": "disabled_in_config"}
        rec_fn = getattr(self._api, "record_external_afterglow", None)
        if not callable(rec_fn):
            return {"ok": False, "skipped": True, "reason": "host_method_unavailable"}

        target = await asyncio.to_thread(
            self._resolve_target_sync,
            user_id=user_id,
            role_id=role_id,
            window_id=window_id,
        )
        tone_hint = str(
            self._cep_cfg().get("afterglow_tone_hint")
            or "温柔余韵，自然延续刚才耳畔哄睡后的松弛感"
        ).strip()
        duration_sec = float(job.metrics.get("duration_sec") or 0.0)
        delivered = bool(delivery_receipt and delivery_receipt.get("delivered"))
        cover_source = str(job.metrics.get("cover_source") or "").strip()
        cover_fb_reason = str(job.metrics.get("cover_fallback_reason") or "").strip()
        delivery_suffix = "，成品已直接发到聊天里" if delivered else ""
        summary = (
            f"刚刚一起完成了陪伴ASMR《{job.title}》"
            f"（约 {max(1, int(round(duration_sec / 60.0)))} 分钟{delivery_suffix}）"
        )
        meta: dict[str, Any] = {
            "job_id": job.job_id,
            "preset_id": job.preset_id,
            "duration_sec": round(duration_sec, 2),
            "delivered": delivered,
        }
        if cover_source:
            meta["cover_source"] = cover_source
        if cover_fb_reason:
            meta["cover_fallback_reason"] = cover_fb_reason
        try:
            res = await _invoke_maybe_async(
                rec_fn,
                f"asmr_done:{job.job_id}",
                extension_id=PLUGIN_ID,
                extension_token=self._extension_token,
                authorization_version=str(target.get("authorization_version") or ""),
                user_id=user_id or str(target.get("user_id") or ""),
                role_id=role_id or str(target.get("role_id") or ""),
                window_id=window_id or str(target.get("window_id") or ""),
                source_plugin=PLUGIN_ID,
                kind="asmr_completed",
                summary=summary,
                mood_cue=tone_hint,
                ttl_seconds=7200.0,
                metadata=meta,
            )
            return dict(res) if isinstance(res, Mapping) else {"ok": bool(res)}
        except Exception as exc:
            logger.debug(f"[陪伴ASMR] CEP afterglow 写入跳过: {type(exc).__name__}")
            return {"ok": False, "error": type(exc).__name__}

    def get_status(
        self,
        *,
        target_probe: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return honest API_CONTRACT.md §2.12 CEP v2.5 runtime discovery & authorization status."""
        cep_enabled = bool(self._cep_cfg().get("enable_cep_integration", True))
        connected = self.is_connected

        granted_set: set[str] = set()
        authorization_status = "standalone"
        authorization_error = ""
        authorized_windows_count = 0
        target_role_id = ""
        target_window_id = ""

        if connected:
            target = (
                dict(target_probe)
                if isinstance(target_probe, Mapping)
                else self._resolve_target_detail_sync()
            )
            self._last_target_probe = dict(target)
            if target.get("ok"):
                for cap in target.get("capabilities") or ():
                    if cap:
                        granted_set.add(str(cap))
                target_role_id = str(target.get("role_id") or "").strip()
                target_window_id = str(target.get("window_id") or "").strip()
                # Check if real window-level grant exists (not just empty/lease-only fallback)
                window_caps = granted_set - {"activity_lease.manage"}
                has_real_grant = bool(
                    granted_set
                    and (target.get("authorization_version") or window_caps or target_role_id)
                )
                if has_real_grant:
                    authorization_status = "authorized"
                    authorized_windows_count = max(
                        1,
                        int(target.get("authorized_windows_count") or 1),
                    )
                else:
                    authorization_status = "needs_authorization"
                    authorization_error = "account_not_authorized"
                    authorized_windows_count = 0
            else:
                authorization_error = str(
                    target.get("error") or target.get("reason") or "account_not_authorized"
                )
                authorization_status = "needs_authorization"
                if authorization_error == "ambiguous_target":
                    authorized_windows_count = max(
                        2,
                        int(target.get("authorized_windows_count") or 2),
                    )
                else:
                    authorized_windows_count = 0

        def _cap_ok(cap_name: str) -> bool:
            if not connected or self._api is None:
                return False
            if not granted_set:
                return False
            if cap_name == "media.image.generate":
                return (
                    "media.image.generate" in granted_set
                    or "image.generate" in granted_set
                )
            return cap_name in granted_set

        panel_registered = bool(connected and (self._panel_token or self._ui_card_token))
        capabilities = {
            "role_identity.read": _cap_ok("role_identity.read"),
            "role_context.read": _cap_ok("role_context.read"),
            "media.image.generate": _cap_ok("media.image.generate"),
            "artifacts.read": _cap_ok("artifacts.read"),
            "activity_lease.manage": _cap_ok("activity_lease.manage"),
            "afterglow.record": _cap_ok("afterglow.record"),
            "register_capability_panel": panel_registered,
        }
        capability_details = {
            cap_key: {
                "granted": bool(is_granted),
                "requires_window_grant": cap_key != "register_capability_panel",
            }
            for cap_key, is_granted in capabilities.items()
        }

        role_id_out = (
            str(self._cached_role.get("role_id") or target_role_id)
            if (connected and authorization_status == "authorized")
            else ""
        )
        role_name_out = (
            str(self._cached_role.get("display_name") or "")
            if (connected and authorization_status == "authorized")
            else ""
        )
        role_avatar_out = (
            str(self._cached_role.get("avatar_url") or "")
            if (connected and authorization_status == "authorized")
            else ""
        )

        active_lease_obj = next(iter(self._active_leases.values()), None)
        return {
            "cep_enabled_in_config": cep_enabled,
            "connected": connected,
            "mode": "cep_v2.5" if connected else "standalone",
            "protocol_version": CEP_PROTOCOL_VERSION if connected else "",
            "authorization_status": authorization_status,
            "authorization_error": authorization_error,
            "authorized_windows_count": authorized_windows_count,
            "capabilities": capabilities,
            "capability_details": capability_details,
            "active_role": {
                "role_id": role_id_out,
                "display_name": role_name_out,
                "avatar_url": role_avatar_out,
                "window_id": target_window_id if authorization_status == "authorized" else "",
            },
            "active_lease": {
                "held": bool(connected and active_lease_obj is not None),
                "lease_id": str(active_lease_obj["lease_id"]) if (connected and active_lease_obj) else "",
            },
            "contributions": [
                {"slot": slot, "section_id": sec_id}
                for slot, sec_id, _ in self._contribution_tokens
            ],
            "diagnostics": list(self._last_diagnostics),
        }

    def get_summary(self) -> dict[str, Any]:
        """Compact CEP summary for GET /api/status."""
        connected = self.is_connected
        authorized = False
        if connected:
            probe = self._last_target_probe or self._resolve_target_detail_sync()
            authorized = bool(probe.get("ok") and probe.get("capabilities"))
        return {
            "connected": connected,
            "mode": "cep_v2.5" if connected else "standalone",
            "role_name": (
                str(self._cached_role.get("display_name") or "")
                if (connected and authorized)
                else ""
            ),
        }

    def detach(self, *, mark_terminated: bool = False) -> None:
        """Unregister ALL CEP v2.5 handles & release leases (zero ghost state!)."""
        if mark_terminated:
            self._terminated = True

        api = self._api
        ext_token = self._extension_token
        contrib_tokens = list(self._contribution_tokens)
        panel_token = self._panel_token
        card_token = self._ui_card_token
        leases = list(self._active_leases.items())
        unsub = self._event_unsub
        bg_tasks = list(self._bg_tasks)

        self._api = None
        self._extension_token = ""
        self._contribution_tokens.clear()
        self._panel_token = ""
        self._ui_card_token = ""
        self._active_leases.clear()
        self._cached_role = {}
        self._cached_auth_version = ""
        self._last_target_probe = {}
        self._event_unsub = None
        self._bg_tasks.clear()

        for task in bg_tasks:
            if not task.done():
                task.cancel()
        if callable(unsub):
            try:
                unsub()
            except Exception:
                pass

        if api is None:
            return

        # 1. End any lingering activity leases
        end_lease = getattr(api, "end_activity_lease", None)
        if callable(end_lease):
            for lease_id, meta in leases:
                try:
                    res = _call_with_filtered_kwargs(
                        end_lease,
                        lease_id,
                        extension_id=PLUGIN_ID,
                        extension_token=ext_token,
                        outcome="cancelled",
                        summary="插件卸载或停止，自动释放租约",
                        user_id=str(meta.get("user_id") or "") or None,
                        role_id=str(meta.get("role_id") or ""),
                        window_id=str(meta.get("window_id") or ""),
                    )
                    if inspect.iscoroutine(res):
                        res.close()
                except Exception:
                    pass

        # 2. Unregister slot contributions
        unreg_contrib = getattr(api, "unregister_contribution", None)
        if callable(unreg_contrib):
            for slot, sec_id, tok in contrib_tokens:
                try:
                    _call_with_filtered_kwargs(
                        unreg_contrib,
                        tok or PLUGIN_ID,
                        slot=slot,
                        section_id=sec_id,
                        extension_token=ext_token,
                        plugin=self._plugin,
                    )
                except Exception:
                    pass

        # 3. Unregister panel & UI card
        if panel_token:
            unreg_panel = getattr(api, "unregister_capability_panel", None)
            if callable(unreg_panel):
                try:
                    unreg_panel(panel_token)
                except Exception:
                    pass

        if card_token:
            unreg_card = getattr(api, "unregister_ui_extension_card", None)
            if callable(unreg_card):
                try:
                    unreg_card(card_token)
                except Exception:
                    pass

        # 4. Unregister extension manifest (host also sweeps any remaining extension resources)
        unreg_ext = getattr(api, "unregister_extension", None)
        if callable(unreg_ext) and (ext_token or PLUGIN_ID):
            try:
                _call_with_filtered_kwargs(
                    unreg_ext,
                    ext_token or PLUGIN_ID,
                    extension_token=ext_token,
                    plugin=self._plugin,
                )
            except Exception as exc:
                logger.warning(f"[陪伴ASMR] CEP v2.5 注销扩展异常: {type(exc).__name__}")


__all__ = [
    "AsmrCepBridge",
    "CEP_PROTOCOL_VERSION",
    "COMPANION_PLUGIN_ID",
    "PANEL_ID",
    "PLUGIN_DISPLAY_NAME",
    "PLUGIN_ID",
    "PLUGIN_VIEW_ROUTE",
    "REQUESTED_CAPABILITIES",
    "UI_CARD_ID",
    "find_companion_extension_api",
]
