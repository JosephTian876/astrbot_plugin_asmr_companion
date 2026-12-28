"""Complete REST + SSE API, HTTP Range media streaming, and static WebUI server.

Implements 100% of ``API_CONTRACT.md`` endpoints cleanly across BOTH:
1. Standalone embedded ``aiohttp`` server (``AsmrWebServer``) serving
   ``pages/陪伴ASMR/``, ``logo.png``, and ``/api/*`` (with ``/api/asmr/*`` alias).
2. AstrBot Dashboard ``register_web_api`` bridge (``register_dashboard_routes``)
   exposing ``/astrbot_plugin_asmr_companion/page/...`` and
   ``/astrbot_plugin_asmr_companion/api/...`` routes.

ZERO stdlib logging, ZERO print(), ZERO __del__, ZERO direct blocking file I/O in async def.
"""

from __future__ import annotations

import asyncio
import base64
import errno
import hashlib
import hmac
import importlib
import importlib.util
import inspect
import io
import json
import mimetypes
import re
import secrets
import time
import wave
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import numpy as np
from aiohttp import web

from .. import __version__ as PLUGIN_VERSION
from ._log import logger
from .cep_bridge import (
    PLUGIN_DISPLAY_NAME,
    PLUGIN_ID,
    AsmrCepBridge,
)
from .config_manager import (
    SCHEMA_SECTIONS,
    AsmrConfigManager,
    build_t2a_configs_from_plugin_config,
)
from .job_runner import (
    AsmrJobRunner,
    JobConflictError,
    JobNotFoundError,
    PluginDisabledError,
    SseLimitExceededError,
)
from .tts_adapter import MultiTtsAdapter
from ..core.binaural_dsp import get_builtin_ku100_asset_path
from ..core.config_catalog import (
    export_search_catalog_payload,
    search_catalog,
)
from ..core.job_store import AsmrJobStore
from ..core.models import AsmrJob, SoundscapeConfig, list_presets
from ..core.sound_assets import (
    SOUND_CATEGORIES,
    SPATIAL_MODES,
    SoundAsset,
    SoundAssetLibrary,
)
from ..core.soundscape import generate_soundscape
from ..core.t2a_providers import (
    FreesoundCC0Client,
    FreesoundClip,
    generate_t2a_with_failover,
)
from ..core.video_renderer import (
    detect_best_h264_encoder,
    find_ffmpeg_binary,
    is_unc_path,
)

DEFAULT_WEB_PORT = 8766
PAGE_API_PREFIX = f"/{PLUGIN_ID}/page"
ALT_API_PREFIX = f"/{PLUGIN_ID}/api"
MEDIA_STREAM_CHUNK_BYTES = 256 * 1024
MAX_MEDIA_DATA_BYTES = 4 * 1024 * 1024
MAX_MEDIA_CHUNK_BYTES = 2 * 1024 * 1024
MAX_ASSET_JSON_AUDIO_BYTES = 16 * 1024 * 1024
SIGNED_MEDIA_TTL_SEC = 3600
FILE_TOKEN_TTL_SEC = 3600.0

MEDIA_TOKEN_KIND_ALIASES: dict[str, tuple[str, ...]] = {
    "video": ("mp4",),
    "mp4": ("mp4",),
    "audio": ("m4a", "wav"),
    "m4a": ("m4a",),
    "wav": ("wav",),
    "cover": ("cover", "thumbnail"),
    "thumbnail": ("thumbnail", "cover"),
    "ass": ("ass",),
    "md": ("md",),
}

MEDIA_CONTENT_TYPES: dict[str, str] = {
    "mp4": "video/mp4",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "ass": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "thumbnail": "image/jpeg",
    "cover": "image/png",
}

ASSET_AUDIO_CONTENT_TYPES: dict[str, str] = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
}

_DELETABLE_ASSET_SOURCES: frozenset[str] = frozenset(
    {"custom", "ai_cache", "freesound_cache", "cc0_cache", "hrtf_cache"}
)

_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_SIGNED_MEDIA_PATH_RE = re.compile(r"^/api(?:/asmr)?/jobs/([^/]+)/media/([^/]+)$")
_SIGNED_ASSET_AUDIO_PATH_RE = re.compile(r"^/api(?:/asmr)?/assets/([^/]+)/audio$")
_EMPTY_BODY_MUTATING_SUFFIXES = ("/cancel", "/delete")

_SOUNDSCAPE_FLAT_FLOAT_KEYS: tuple[str, ...] = (
    "ambient_mix_percent",
    "rain",
    "raindrops",
    "fireplace",
    "wind",
    "fabric",
    "heartbeat",
    "heartbeat_bpm",
    "room_tone",
    "ducking_depth_db",
    "ducking_release_ms",
)

_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def ok_envelope(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def err_envelope(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": str(code),
            "message": str(message),
            "details": dict(details or {}),
        },
    }


@dataclass(slots=True)
class ApiResult:
    """Transport-neutral HTTP response descriptor."""

    kind: str  # "json" | "bytes" | "range_file"
    status: int = 200
    body: Any = None
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)


_SOFA_LOADER_AVAILABLE_CACHE: bool | None = None


def _sofa_loader_available() -> bool:
    global _SOFA_LOADER_AVAILABLE_CACHE
    if _SOFA_LOADER_AVAILABLE_CACHE is not None:
        return _SOFA_LOADER_AVAILABLE_CACHE
    for mod in ("sofar", "pysofaconventions", "h5py", "netCDF4"):
        try:
            if importlib.util.find_spec(mod) is not None:
                _SOFA_LOADER_AVAILABLE_CACHE = True
                return True
        except Exception:
            continue
    _SOFA_LOADER_AVAILABLE_CACHE = False
    return False


def _decode_base64_strict_sync(raw_b64: str) -> bytes:
    return base64.b64decode(raw_b64, validate=True)


def _probe_ffmpeg_path_sync(configured_path: str) -> tuple[bool, str]:
    try:
        return True, find_ffmpeg_binary(configured_path)
    except FileNotFoundError:
        return False, ""


def _ku100_asset_available_sync() -> bool:
    try:
        return get_builtin_ku100_asset_path().is_file()
    except OSError:
        return False


def _stat_file_size_sync(path: Path) -> int:
    try:
        return int(path.stat().st_size) if path.is_file() else 0
    except OSError:
        return 0


def _resolve_contained_file_sync(
    candidate_path: str | Path,
    allowed_root: Path,
) -> tuple[Path | None, int]:
    """Verify candidate_path exists and stays strictly inside allowed_root."""
    try:
        root_resolved = allowed_root.resolve(strict=False)
        target_resolved = Path(candidate_path).resolve(strict=True)
        if not target_resolved.is_file():
            return None, 0
        if not target_resolved.is_relative_to(root_resolved):
            return None, 0
        return target_resolved, int(target_resolved.stat().st_size)
    except (OSError, ValueError):
        return None, 0


def _resolve_contained_file_with_mtime_sync(
    candidate_path: str | Path,
    allowed_roots: tuple[Path, ...],
) -> tuple[Path | None, int, int]:
    """Verify candidate_path exists inside one of allowed_roots and return (path, size, mtime_ns)."""
    try:
        target_resolved = Path(candidate_path).resolve(strict=True)
        if not target_resolved.is_file():
            return None, 0, 0
        contained = False
        for root in allowed_roots:
            try:
                root_resolved = root.resolve(strict=False)
                if target_resolved.is_relative_to(root_resolved):
                    contained = True
                    break
            except (OSError, ValueError):
                continue
        if not contained:
            return None, 0, 0
        st = target_resolved.stat()
        return target_resolved, int(st.st_size), int(st.st_mtime_ns)
    except (OSError, ValueError):
        return None, 0, 0


def _resolve_astrbot_file_token_service(explicit_service: Any | None = None) -> Any | None:
    """Locate AstrBot's native FileTokenService singleton without hard-importing core."""
    if explicit_service is not None:
        return explicit_service
    try:
        core_mod = importlib.import_module("astrbot.core")
        svc = getattr(core_mod, "file_token_service", None)
        if svc is not None and callable(getattr(svc, "register_file", None)):
            return svc
    except Exception:
        pass
    try:
        fts_mod = importlib.import_module("astrbot.core.file_token_service")
        if callable(getattr(fts_mod, "register_file", None)):
            return fts_mod
        svc = getattr(fts_mod, "file_token_service", None)
        if svc is not None and callable(getattr(svc, "register_file", None)):
            return svc
    except Exception:
        pass
    return None


def _register_file_supports_multi_use(register_fn: Any) -> bool:
    """Verify FileTokenService.register_file accepts single_use=False for HTTP Range streaming."""
    try:
        sig = inspect.signature(register_fn)
    except (TypeError, ValueError):
        return False
    for name, param in sig.parameters.items():
        if name == "single_use" or param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


_STATIC_MIME_TYPES: dict[str, str] = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}


def _resolve_static_asset_sync(
    pages_dir: Path,
    rel_path: str,
) -> tuple[Path | None, str]:
    """Strictly validate and resolve a static file inside pages_dir (anti-traversal)."""
    raw = unquote(str(rel_path or "")).lstrip("/")
    if not raw:
        raw = "index.html"
    if "\x00" in raw or "\\" in raw:
        return None, ""
    parts = [p for p in raw.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None, ""

    try:
        root_resolved = pages_dir.resolve(strict=True)
    except OSError:
        return None, ""

    target = root_resolved.joinpath(*parts)
    try:
        resolved = target.resolve(strict=True)
    except OSError:
        return None, ""

    if not resolved.is_file() or not resolved.is_relative_to(root_resolved):
        return None, ""

    ctype = _STATIC_MIME_TYPES.get(resolved.suffix.lower())
    if not ctype:
        ctype, _ = mimetypes.guess_type(str(resolved))
        if not ctype:
            ctype = "application/octet-stream"
        elif ctype.startswith(("text/", "application/javascript", "application/json")):
            ctype = f"{ctype}; charset=utf-8"
    return resolved, ctype


def _read_file_bytes_sync(path: Path) -> bytes:
    return path.read_bytes()


def _read_file_text_sync(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _read_file_slice_sync(path: Path, start: int, length: int) -> bytes:
    with open(path, "rb") as fh:
        fh.seek(start)
        return fh.read(length)


async def iter_file_range_chunks(
    path: Path,
    start: int,
    end: int,
    *,
    chunk_size: int = MEDIA_STREAM_CHUNK_BYTES,
) -> AsyncIterator[bytes]:
    """Stream an inclusive [start, end] byte range in bounded chunks via worker threads."""
    if end < start:
        return
    step = max(4096, int(chunk_size))
    offset = int(start)
    final_end = int(end)
    while offset <= final_end:
        to_read = min(step, final_end - offset + 1)
        chunk = await asyncio.to_thread(_read_file_slice_sync, path, offset, to_read)
        if not chunk:
            break
        offset += len(chunk)
        yield chunk


def _is_loopback_host(host_header: str) -> bool:
    raw = str(host_header or "").strip()
    if not raw:
        return False
    if raw.startswith("["):
        close_idx = raw.find("]")
        if close_idx == -1:
            return False
        hostname = raw[1:close_idx].strip().lower()
        remainder = raw[close_idx + 1 :].strip()
        if remainder and (not remainder.startswith(":") or not remainder[1:].isdigit()):
            return False
        return hostname == "::1"
    if raw.count(":") > 1:
        return False
    if ":" in raw:
        hostname, port_str = raw.rsplit(":", 1)
        if not port_str.isdigit():
            return False
    else:
        hostname = raw
    return hostname.strip().lower() in ("127.0.0.1", "localhost")


def _is_loopback_origin(origin_header: str) -> bool:
    raw = str(origin_header or "").strip()
    if not raw or raw.lower() == "null":
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").strip().lower()
    return hostname in ("127.0.0.1", "localhost", "::1")


def _extract_soundscape_preview_payload(
    body: Any,
    query_params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    if isinstance(query_params, Mapping):
        for k, v in query_params.items():
            merged[str(k)] = v
    if isinstance(body, Mapping):
        for k, v in body.items():
            merged[str(k)] = v

    if not isinstance(merged.get("soundscape"), Mapping):
        sc_flat: dict[str, Any] = {}
        for key in _SOUNDSCAPE_FLAT_FLOAT_KEYS:
            if key in merged and merged[key] not in (None, ""):
                sc_flat[key] = float(merged[key])
        if "seed" in merged and merged["seed"] not in (None, ""):
            sc_flat["seed"] = int(float(merged["seed"]))
        if sc_flat:
            merged["soundscape"] = sc_flat
    return merged


def _render_soundscape_preview_wav_sync(
    duration_sec: float,
    sample_rate: int,
    soundscape_cfg: SoundscapeConfig,
) -> bytes:
    """Synthesize stereo 16-bit PCM WAV preview bytes in worker thread."""
    stereo = generate_soundscape(
        duration_sec=duration_sec,
        sample_rate=sample_rate,
        config=soundscape_cfg,
    )
    # Apply gentle 120ms fade-in/fade-out for smooth audition click-free playback
    n_frames = stereo.shape[0]
    fade_len = min(int(sample_rate * 0.12), max(1, n_frames // 4))
    if fade_len > 1:
        ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)[:, np.newaxis]
        stereo[:fade_len] *= ramp
        stereo[-fade_len:] *= ramp[::-1]

    clipped = np.clip(stereo.reshape(-1), -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def parse_byte_range(
    range_header: str,
    file_size: int,
) -> tuple[int, int] | None:
    """Parse HTTP ``Range: bytes=start-end`` header. Returns ``(start, end)`` inclusive or None if invalid."""
    raw = str(range_header or "").strip()
    if not raw or file_size <= 0:
        return None
    if "," in raw:
        raw = raw.split(",", 1)[0].strip()
    m = _RANGE_HEADER_RE.match(raw)
    if not m:
        return None
    s_raw, e_raw = m.group(1), m.group(2)
    if not s_raw and not e_raw:
        return None
    if not s_raw:
        # Suffix range: bytes=-N
        suffix = int(e_raw)
        if suffix <= 0:
            return None
        start = max(0, file_size - suffix)
        end = file_size - 1
        return start, end
    start = int(s_raw)
    end = int(e_raw) if e_raw else (file_size - 1)
    if start >= file_size or end < start:
        return None
    end = min(end, file_size - 1)
    return start, end


def _enrich_job_dict(job: AsmrJob, api_prefix: str = "/api") -> dict[str, Any]:
    doc = job.to_dict()
    base = api_prefix.rstrip("/")
    doc["media_urls"] = {
        kind: f"{base}/jobs/{job.job_id}/media/{kind}"
        for kind in job.outputs
        if kind in MEDIA_CONTENT_TYPES
    }
    return doc


def format_sse_message(event_name: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event_name}\ndata: {payload}\n\n".encode("utf-8")


class AsmrWebRouter:
    """Framework-neutral handler engine implementing every API_CONTRACT.md route."""

    def __init__(
        self,
        *,
        plugin_root: str | Path,
        workspace_dir: str | Path,
        config_manager: AsmrConfigManager,
        job_store: AsmrJobStore,
        job_runner: AsmrJobRunner,
        tts_adapter: MultiTtsAdapter,
        cep_bridge: AsmrCepBridge,
        sound_library: SoundAssetLibrary | None = None,
        file_token_service: Any | None = None,
    ) -> None:
        self.plugin_root = Path(plugin_root)
        self.pages_dir = self.plugin_root / "pages" / "陪伴ASMR"
        self.logo_path = self.plugin_root / "logo.png"
        self.workspace_dir = Path(workspace_dir)
        self.config_manager = config_manager
        self.job_store = job_store
        self.job_runner = job_runner
        self.tts_adapter = tts_adapter
        self.cep_bridge = cep_bridge
        self.sound_library = sound_library or SoundAssetLibrary(
            self.workspace_dir / "sound_library"
        )
        self._file_token_service = file_token_service
        self._file_token_cache: dict[tuple[str, int], tuple[str, float]] = {}
        self._runtime_probe_cache: tuple[float, dict[str, Any]] | None = None
        self._media_hmac_key: bytes = secrets.token_bytes(32)
        self._signed_url_ttl_sec: int = SIGNED_MEDIA_TTL_SEC
        self._standalone_base_url: str = ""
        self._preview_sem = asyncio.Semaphore(4)
        self._dashboard_registrations: list[tuple[str, Any]] = []
        self._verified_freesound_clips: dict[int, tuple[float, FreesoundClip]] = {}

    def set_standalone_base_url(self, base_url: str) -> None:
        self._standalone_base_url = str(base_url or "").strip().rstrip("/")

    def invalidate_runtime_probe_cache(self) -> None:
        self._runtime_probe_cache = None

    def sign_media_token(
        self,
        job_id: str,
        kind: str,
        *,
        ttl_sec: int | None = None,
    ) -> tuple[str, int]:
        exp = int(time.time()) + max(1, int(ttl_sec or self._signed_url_ttl_sec))
        msg = f"media:{job_id}:{kind}:{exp}".encode("utf-8")
        sig = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return sig, exp

    def verify_media_signature(
        self,
        job_id: str,
        kind: str,
        sig: str,
        exp_raw: str | int,
    ) -> bool:
        try:
            exp = int(exp_raw)
        except (TypeError, ValueError):
            return False
        if exp < int(time.time()) or not sig:
            return False
        msg = f"media:{job_id}:{kind}:{exp}".encode("utf-8")
        expected = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, str(sig).strip())

    def sign_logo_token(self, *, ttl_sec: int | None = None) -> tuple[str, int]:
        exp = int(time.time()) + max(1, int(ttl_sec or self._signed_url_ttl_sec))
        msg = f"logo:{exp}".encode("utf-8")
        sig = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return sig, exp

    def verify_logo_signature(self, sig: str, exp_raw: str | int) -> bool:
        try:
            exp = int(exp_raw)
        except (TypeError, ValueError):
            return False
        if exp < int(time.time()) or not sig:
            return False
        msg = f"logo:{exp}".encode("utf-8")
        expected = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, str(sig).strip())

    def sign_asset_token(
        self,
        asset_id: str,
        *,
        ttl_sec: int | None = None,
    ) -> tuple[str, int]:
        exp = int(time.time()) + max(1, int(ttl_sec or self._signed_url_ttl_sec))
        msg = f"asset:{asset_id}:{exp}".encode("utf-8")
        sig = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return sig, exp

    def verify_asset_signature(
        self,
        asset_id: str,
        sig: str,
        exp_raw: str | int,
    ) -> bool:
        try:
            exp = int(exp_raw)
        except (TypeError, ValueError):
            return False
        if exp < int(time.time()) or not sig:
            return False
        msg = f"asset:{asset_id}:{exp}".encode("utf-8")
        expected = hmac.new(self._media_hmac_key, msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, str(sig).strip())

    def _enrich_asset(
        self,
        asset: SoundAsset,
        api_prefix: str = "/api",
        *,
        via_dashboard: bool | None = None,
    ) -> dict[str, Any]:
        doc = asset.to_dict()
        # Never expose raw server filesystem path in public API responses
        doc.pop("local_path", None)
        doc["deletable"] = asset.source in _DELETABLE_ASSET_SOURCES
        base = api_prefix.rstrip("/")
        enc_id = quote(asset.asset_id, safe="")
        is_dash = (
            base.startswith("/api/plug")
            if via_dashboard is None
            else bool(via_dashboard)
        )
        if asset.kind == "audio" and asset.ready:
            doc["audio_url"] = f"{base}/assets/{enc_id}/audio"
            if self._standalone_base_url and not is_dash:
                sig, exp = self.sign_asset_token(asset.asset_id)
                doc["signed_audio_url"] = (
                    f"{self._standalone_base_url}/api/assets/{enc_id}/audio?sig={sig}&exp={exp}"
                )
            else:
                doc["signed_audio_url"] = ""
        else:
            doc["audio_url"] = ""
            doc["signed_audio_url"] = ""
        return doc

    def _enrich_job(
        self,
        job: AsmrJob,
        api_prefix: str = "/api",
        *,
        via_dashboard: bool | None = None,
    ) -> dict[str, Any]:
        doc = _enrich_job_dict(job, api_prefix)
        base = api_prefix.rstrip("/")
        is_dash = (
            base.startswith("/api/plug")
            if via_dashboard is None
            else bool(via_dashboard)
        )
        signed_urls: dict[str, str] = {}
        # NEVER emit loopback http://127.0.0.1:8766/... URLs when accessed via AstrBot Dashboard!
        if self._standalone_base_url and not is_dash:
            signed_base = f"{self._standalone_base_url}/api"
            for kind in job.outputs:
                if kind in MEDIA_CONTENT_TYPES:
                    sig, exp = self.sign_media_token(job.job_id, kind)
                    signed_urls[kind] = (
                        f"{signed_base}/jobs/{job.job_id}/media/{kind}?sig={sig}&exp={exp}"
                    )
        doc["signed_media_urls"] = signed_urls
        return doc

    async def _register_astrbot_file_token(
        self,
        resolved_path: Path,
        mtime_ns: int,
    ) -> str | None:
        """Issue or reuse an mtime-cached multi-use AstrBot FileTokenService token."""
        svc = _resolve_astrbot_file_token_service(self._file_token_service)
        if svc is None:
            return None
        reg_fn = getattr(svc, "register_file", None)
        if not callable(reg_fn) or not _register_file_supports_multi_use(reg_fn):
            return None

        cache_key = (str(resolved_path), int(mtime_ns))
        now_mono = time.monotonic()
        cached = self._file_token_cache.get(cache_key)
        if cached is not None:
            cached_tok, expires_at = cached
            if expires_at > now_mono + 120.0:
                check_fn = getattr(svc, "check_token_expired", None)
                expired = False
                if callable(check_fn):
                    try:
                        res = check_fn(cached_tok)
                        expired = bool(await res if inspect.isawaitable(res) else res)
                    except Exception:
                        expired = True
                if not expired:
                    return cached_tok
            self._file_token_cache.pop(cache_key, None)

        try:
            res = reg_fn(
                str(resolved_path),
                timeout=FILE_TOKEN_TTL_SEC,
                single_use=False,
            )
            token = str(await res if inspect.isawaitable(res) else res).strip()
        except Exception as exc:
            logger.debug(f"[陪伴ASMR] 注册 AstrBot 文件流令牌失败: {type(exc).__name__}")
            return None

        if not token:
            return None

        self._file_token_cache[cache_key] = (token, now_mono + FILE_TOKEN_TTL_SEC)
        if len(self._file_token_cache) > 256:
            stale = [
                k
                for k, (_tok, exp_ts) in self._file_token_cache.items()
                if exp_ts <= now_mono
            ]
            for k in stale:
                self._file_token_cache.pop(k, None)
            while len(self._file_token_cache) > 256:
                oldest = next(iter(self._file_token_cache))
                self._file_token_cache.pop(oldest, None)
        return token

    async def _probe_runtime(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._runtime_probe_cache is not None and now - self._runtime_probe_cache[0] < 30.0:
            return dict(self._runtime_probe_cache[1])

        cfg = self.config_manager.get_config()
        vid_cfg = cfg.get("video_delivery", {})
        bin_cfg = cfg.get("binaural", {})
        configured_ff = str(vid_cfg.get("ffmpeg_path") or "")
        pref = str(vid_cfg.get("encoder_preference") or "auto")

        ff_ok, ff_bin = await asyncio.to_thread(_probe_ffmpeg_path_sync, configured_ff)
        encoder = "libx264"
        if ff_ok and ff_bin:
            try:
                encoder = await detect_best_h264_encoder(ff_bin, preference=pref)
            except Exception:
                encoder = "libx264"

        sofa_ok = await asyncio.to_thread(_sofa_loader_available)
        ku100_ok = await asyncio.to_thread(_ku100_asset_available_sync)
        info = {
            "ffmpeg_available": ff_ok,
            "ffmpeg_path": ff_bin,
            "detected_encoder": encoder if ff_ok else "",
            "sample_rate_hz": int(bin_cfg.get("sample_rate_hz", 48000)),
            "sofa_loader_available": sofa_ok,
            "builtin_ku100_available": ku100_ok,
        }
        self._runtime_probe_cache = (now, info)
        return dict(info)

    async def handle_status(self, *, via_dashboard: bool = False) -> ApiResult:
        await self.job_store.initialize()
        cfg = self.config_manager.get_config()
        secrets_meta = self.config_manager.get_secret_metadata()
        runtime = await self._probe_runtime()
        runtime["standalone_base_url"] = "" if via_dashboard else self._standalone_base_url
        runtime["t2a_configured"] = bool(
            secrets_meta.get("ai_soundscape.t2a_api_key", {}).get("configured")
        )
        runtime["freesound_configured"] = bool(
            secrets_meta.get("ai_soundscape.freesound_api_key", {}).get("configured")
        )
        if self._standalone_base_url and not via_dashboard:
            logo_sig, logo_exp = self.sign_logo_token()
            runtime["signed_logo_url"] = (
                f"{self._standalone_base_url}/logo.png?sig={logo_sig}&exp={logo_exp}"
            )
        else:
            runtime["signed_logo_url"] = ""
        if self.cep_bridge.is_connected and not self.cep_bridge._cached_role:
            try:
                await self.cep_bridge.refresh_status()
            except Exception:
                pass
        stats = await self.job_store.get_stats()
        data = {
            "plugin": {
                "name": PLUGIN_ID,
                "display_name": PLUGIN_DISPLAY_NAME,
                "version": PLUGIN_VERSION,
                "enabled": bool(cfg.get("general", {}).get("enabled", True)),
            },
            "runtime": runtime,
            "tts_providers": self.tts_adapter.list_providers(),
            "queue": {
                "active_jobs": self.job_runner.active_job_count(),
                "max_concurrent_jobs": int(
                    cfg.get("performance", {}).get("max_concurrent_jobs", 2)
                ),
                "total_jobs": int(stats.get("total_jobs", 0)),
                "completed_jobs": int(stats.get("completed_jobs", 0)),
                "cached_segments": int(stats.get("cached_segments", 0)),
                "journal_mode": str(stats.get("journal_mode", "wal")),
            },
            "cep": self.cep_bridge.get_summary(),
        }
        return ApiResult(kind="json", status=200, body=ok_envelope(data))

    async def handle_get_config(self) -> ApiResult:
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "config": self.config_manager.get_sanitized_config(),
                    "secrets": self.config_manager.get_secret_metadata(),
                    "schema_sections": list(SCHEMA_SECTIONS),
                }
            ),
        )

    async def handle_update_config(self, body: Any) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_CONFIG", "配置更新请求体必须为 JSON 对象"),
            )
        try:
            await self.config_manager.update_config(body)
            self._runtime_probe_cache = None
            await self.job_runner.notify_config_updated()
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "config": self.config_manager.get_sanitized_config(),
                        "secrets": self.config_manager.get_secret_metadata(),
                        "schema_sections": list(SCHEMA_SECTIONS),
                    }
                ),
            )
        except ValueError as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_CONFIG", str(exc)),
            )

    async def handle_presets(self) -> ApiResult:
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope({"presets": list_presets()}),
        )

    async def handle_search_catalog(self, query_params: Mapping[str, Any]) -> ApiResult:
        q = str(query_params.get("q") or "").strip()
        kind = str(query_params.get("kind") or "").strip() or None
        if kind is not None and kind not in ("setting", "preset", "panel"):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope(
                    "INVALID_QUERY",
                    f"kind 必须为 setting / preset / panel 之一，收到: {kind!r}",
                ),
            )
        raw_limit = query_params.get("limit")
        try:
            limit = max(1, min(100, int(raw_limit))) if raw_limit not in (None, "") else 20
        except (TypeError, ValueError):
            limit = 20

        if q:
            matches = await asyncio.to_thread(search_catalog, q, limit=limit, kind=kind)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "query": q,
                        "results": [m.to_dict() for m in matches],
                    }
                ),
            )

        payload = await asyncio.to_thread(export_search_catalog_payload)
        if kind is not None:
            filtered = [e for e in payload["entries"] if e["kind"] == kind]
            payload = {**payload, "total": len(filtered), "entries": filtered}
        return ApiResult(kind="json", status=200, body=ok_envelope(payload))

    async def handle_list_jobs(
        self,
        query_params: Mapping[str, Any],
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        await self.job_store.initialize()
        try:
            limit = max(1, min(200, int(query_params.get("limit", 50))))
        except (TypeError, ValueError):
            limit = 50
        try:
            offset = max(0, int(query_params.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0
        status_filter = str(query_params.get("status") or "").strip() or None
        owner_filter = str(query_params.get("owner_id") or "").strip() or None

        jobs = await self.job_store.list_jobs(
            limit=limit,
            offset=offset,
            status=status_filter,
            owner_id=owner_filter,
        )
        total = await self.job_store.count_jobs(
            status=status_filter,
            owner_id=owner_filter,
        )
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "jobs": [self._enrich_job(j, api_prefix) for j in jobs],
                    "total": int(total),
                }
            ),
        )

    async def _validate_untrusted_job_paths(
        self,
        body: Mapping[str, Any],
    ) -> ApiResult | None:
        """Reject untrusted caller-supplied ffmpeg_path, custom_sofa_path, or out-of-workspace cover."""
        sources: list[Mapping[str, Any]] = [body]
        if isinstance(body.get("storyboard"), Mapping):
            sources.append(body["storyboard"])

        for src in sources:
            vid = src.get("video")
            if isinstance(vid, Mapping):
                ff_override = str(vid.get("ffmpeg_path") or "").strip()
                if ff_override:
                    return ApiResult(
                        kind="json",
                        status=422,
                        body=err_envelope(
                            "INVALID_STORYBOARD",
                            "不允许在任务请求中覆盖 ffmpeg_path，请在插件设置中配置",
                        ),
                    )
                cover_raw = str(vid.get("cover_image_path") or "").strip()
                if cover_raw:
                    if is_unc_path(cover_raw):
                        return ApiResult(
                            kind="json",
                            status=422,
                            body=err_envelope(
                                "INVALID_STORYBOARD",
                                "cover_image_path 不允许使用网络共享或 UNC 路径",
                            ),
                        )
                    resolved_cover, _ = await asyncio.to_thread(
                        _resolve_contained_file_sync, cover_raw, self.workspace_dir
                    )
                    if resolved_cover is None:
                        return ApiResult(
                            kind="json",
                            status=422,
                            body=err_envelope(
                                "INVALID_STORYBOARD",
                                "cover_image_path 必须为插件工作目录内已存在的本地文件",
                            ),
                        )
            binaural = src.get("binaural")
            if isinstance(binaural, Mapping):
                sofa_override = str(binaural.get("custom_sofa_path") or "").strip()
                if sofa_override:
                    return ApiResult(
                        kind="json",
                        status=422,
                        body=err_envelope(
                            "INVALID_STORYBOARD",
                            "不允许在任务请求中覆盖 custom_sofa_path，请在插件设置中配置",
                        ),
                    )
        return None

    async def handle_create_job(
        self,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_REQUEST", "请求体必须为 JSON 对象"),
            )

        path_err = await self._validate_untrusted_job_paths(body)
        if path_err is not None:
            return path_err

        owner_id = str(body.get("owner_id") or "").strip()
        session_umo = str(body.get("session_umo") or "").strip()
        auto_deliver = body.get("auto_deliver")
        if auto_deliver is not None:
            auto_deliver = bool(auto_deliver)

        try:
            if isinstance(body.get("storyboard"), Mapping):
                job = await self.job_runner.submit_storyboard(
                    body["storyboard"],
                    owner_id=owner_id,
                    session_umo=session_umo,
                    auto_deliver=auto_deliver,
                )
            else:
                overrides = {
                    k: body[k]
                    for k in ("binaural", "soundscape", "subtitle_style", "video")
                    if isinstance(body.get(k), Mapping)
                }
                job = await self.job_runner.submit_quick_job(
                    preset_id=str(body.get("preset_id") or ""),
                    title=str(body.get("title") or ""),
                    prompt=str(body.get("prompt") or body.get("theme") or ""),
                    duration_min=(
                        float(body["duration_min"])
                        if body.get("duration_min") is not None
                        else None
                    ),
                    segment_count=(
                        int(body["segment_count"])
                        if body.get("segment_count") is not None
                        else None
                    ),
                    language_pair=str(body.get("language_pair") or ""),
                    role_name=str(body.get("role_name") or ""),
                    overrides=overrides or None,
                    audio_layers=(
                        list(body["audio_layers"])
                        if isinstance(body.get("audio_layers"), list)
                        else None
                    ),
                    foley_cues=(
                        list(body["foley_cues"])
                        if isinstance(body.get("foley_cues"), list)
                        else None
                    ),
                    owner_id=owner_id,
                    session_umo=session_umo,
                    auto_deliver=auto_deliver,
                )
            return ApiResult(
                kind="json",
                status=202,
                body=ok_envelope({"job": self._enrich_job(job, api_prefix)}),
            )
        except PluginDisabledError as exc:
            return ApiResult(
                kind="json",
                status=503,
                body=err_envelope("PLUGIN_DISABLED", str(exc)),
            )
        except (ValueError, KeyError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_STORYBOARD", str(exc)),
            )

    async def handle_get_job(
        self,
        job_id: str,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope({"job": self._enrich_job(job, api_prefix)}),
        )

    async def handle_delete_job(
        self,
        job_id: str,
        query_params: Mapping[str, Any],
        body: Any = None,
    ) -> ApiResult:
        if isinstance(body, Mapping) and "remove_files" in body:
            raw_val = body.get("remove_files")
            remove_files = (
                raw_val
                if isinstance(raw_val, bool)
                else str(raw_val or "").strip().lower() in ("1", "true", "yes")
            )
        else:
            raw_rm = str(query_params.get("remove_files") or "").strip().lower()
            remove_files = raw_rm in ("1", "true", "yes")
        try:
            await self.job_runner.delete_job(job_id, remove_files=remove_files)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"job_id": job_id, "deleted": True}),
            )
        except PluginDisabledError as exc:
            return ApiResult(
                kind="json",
                status=503,
                body=err_envelope("PLUGIN_DISABLED", str(exc)),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )
        except JobConflictError as exc:
            return ApiResult(
                kind="json",
                status=409,
                body=err_envelope("JOB_RUNNING", str(exc)),
            )

    async def handle_get_script(self, job_id: str) -> ApiResult:
        """Return bilingual markdown script as JSON for sandboxed PluginViewFrame bridge."""
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )
        raw_path = str(job.outputs.get("md") or "").strip()
        if not raw_path:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", f"任务 {job_id} 不含双语脚本文件"),
            )
        resolved_path, file_size = await asyncio.to_thread(
            _resolve_contained_file_sync, raw_path, self.workspace_dir
        )
        if resolved_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", "脚本文件不存在或路径越界"),
            )
        if file_size > MAX_MEDIA_DATA_BYTES:
            return ApiResult(
                kind="json",
                status=413,
                body=err_envelope("MEDIA_TOO_LARGE", "脚本文件过大，请使用流式下载"),
            )
        content = await asyncio.to_thread(_read_file_text_sync, resolved_path)
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "job_id": job_id,
                    "filename": resolved_path.name,
                    "content": content,
                }
            ),
        )

    async def handle_media_data(self, job_id: str, kind: str) -> ApiResult:
        """Return small media artifacts (<= 4 MiB) as base64 JSON for sandboxed bridge."""
        clean_kind = str(kind or "").strip().lower()
        if clean_kind not in MEDIA_CONTENT_TYPES:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_MEDIA_KIND", f"不支持的媒体类型: {kind!r}"),
            )
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )
        raw_path = str(job.outputs.get(clean_kind) or "").strip()
        if not raw_path:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", f"任务 {job_id} 不含 {clean_kind} 输出文件"),
            )
        resolved_path, file_size = await asyncio.to_thread(
            _resolve_contained_file_sync, raw_path, self.workspace_dir
        )
        if resolved_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", "输出文件不存在或路径越界"),
            )
        if file_size > MAX_MEDIA_DATA_BYTES:
            return ApiResult(
                kind="json",
                status=413,
                body=err_envelope(
                    "MEDIA_TOO_LARGE",
                    f"媒体文件 ({file_size} bytes) 超过 4 MiB，请使用签名流式 URL 播放",
                ),
            )
        raw_bytes = await asyncio.to_thread(_read_file_bytes_sync, resolved_path)
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "job_id": job_id,
                    "kind": clean_kind,
                    "content_type": MEDIA_CONTENT_TYPES[clean_kind],
                    "filename": resolved_path.name,
                    "size_bytes": file_size,
                    "data_base64": base64.b64encode(raw_bytes).decode("ascii"),
                }
            ),
        )

    async def handle_logo_data(self) -> ApiResult:
        """Return plugin logo.png as base64 JSON for sandboxed PluginViewFrame bridge."""
        resolved, file_size = await asyncio.to_thread(
            _resolve_contained_file_sync, self.logo_path, self.plugin_root
        )
        if resolved is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("NOT_FOUND", "logo.png 不存在"),
            )
        data = await asyncio.to_thread(_read_file_bytes_sync, resolved)
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "content_type": "image/png",
                    "filename": "logo.png",
                    "size_bytes": file_size,
                    "data_base64": base64.b64encode(data).decode("ascii"),
                }
            ),
        )

    async def handle_rerecord_segment(
        self,
        job_id: str,
        idx_raw: str | int,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        try:
            idx = int(idx_raw)
        except (TypeError, ValueError):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_SEGMENT_INDEX", f"无效的分镜序号: {idx_raw!r}"),
            )
        payload = body if isinstance(body, Mapping) else {}
        try:
            job = await self.job_runner.rerecord_segment(
                job_id,
                idx,
                text_spoken=payload.get("text_spoken"),
                text_subtitle_primary=payload.get("text_subtitle_primary"),
                text_subtitle_secondary=payload.get("text_subtitle_secondary"),
                pause_after_sec=payload.get("pause_after_sec"),
                pan_start_deg=payload.get("pan_start_deg"),
                pan_end_deg=payload.get("pan_end_deg"),
                distance_m=payload.get("distance_m"),
                distance_end_m=payload.get("distance_end_m"),
                elevation_deg=payload.get("elevation_deg"),
                emotion=payload.get("emotion"),
                whisper_hint=payload.get("whisper_hint"),
                voice_style=payload.get("voice_style"),
                delivery_cues=(
                    list(payload["delivery_cues"])
                    if isinstance(payload.get("delivery_cues"), list)
                    else None
                ),
                voice_gain_db=payload.get("voice_gain_db"),
                tts_provider_override=payload.get("tts_provider_override"),
                voice_override=payload.get("voice_override"),
                force_new_take=bool(payload.get("force_new_take", False)),
            )
            return ApiResult(
                kind="json",
                status=202,
                body=ok_envelope(
                    {
                        "job": self._enrich_job(job, api_prefix),
                        "segment_index": idx,
                    }
                ),
            )
        except PluginDisabledError as exc:
            return ApiResult(
                kind="json",
                status=503,
                body=err_envelope("PLUGIN_DISABLED", str(exc)),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )
        except JobConflictError as exc:
            return ApiResult(
                kind="json",
                status=409,
                body=err_envelope("JOB_RUNNING", str(exc)),
            )
        except (IndexError, ValueError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_SEGMENT_EDIT", str(exc)),
            )

    async def handle_cancel_job(self, job_id: str) -> ApiResult:
        try:
            job = await self.job_runner.cancel_job(job_id)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"job_id": job.job_id, "status": job.status}),
            )
        except PluginDisabledError as exc:
            return ApiResult(
                kind="json",
                status=503,
                body=err_envelope("PLUGIN_DISABLED", str(exc)),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )

    async def handle_regenerate_cover(
        self,
        job_id: str,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if body is None:
            payload: Mapping[str, Any] = {}
        elif isinstance(body, Mapping):
            payload = body
        else:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_BODY", "请求体必须为 JSON 对象"),
            )
        mode = str(payload.get("mode") or "cep").strip().lower()
        preferred_route = str(payload.get("preferred_route") or "").strip()
        custom_prompt = str(payload.get("custom_prompt") or "").strip()
        visual_theme = str(payload.get("visual_theme") or "").strip()
        auto_deliver = bool(payload.get("auto_deliver", False))
        try:
            job = await self.job_runner.regenerate_cover(
                job_id,
                mode=mode,
                preferred_route=preferred_route,
                custom_prompt=custom_prompt,
                visual_theme=visual_theme,
                auto_deliver=auto_deliver,
            )
            return ApiResult(
                kind="json",
                status=202,
                body=ok_envelope({"job": self._enrich_job(job, api_prefix)}),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )
        except JobConflictError as exc:
            return ApiResult(
                kind="json",
                status=409,
                body=err_envelope("JOB_CONFLICT", str(exc)),
            )
        except (ValueError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_COVER_REQUEST", str(exc)),
            )
        except RuntimeError as exc:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("COVER_REGENERATE_FAILED", str(exc)),
            )

    async def handle_upload_cover(
        self,
        job_id: str,
        *,
        raw_bytes: bytes | None = None,
        body: Any = None,
        auto_deliver: bool = False,
        api_prefix: str = "/api",
    ) -> ApiResult:
        max_bytes = 20 * 1024 * 1024
        eff_auto_deliver = bool(auto_deliver)
        img_bytes: bytes
        if raw_bytes is not None:
            img_bytes = bytes(raw_bytes)
        else:
            if not isinstance(body, Mapping):
                return ApiResult(
                    kind="json",
                    status=400,
                    body=err_envelope(
                        "INVALID_UPLOAD",
                        "请以 multipart/form-data 上传图片文件或提供 JSON data_base64",
                    ),
                )
            eff_auto_deliver = bool(body.get("auto_deliver", eff_auto_deliver))
            raw_b64 = str(
                body.get("data_base64")
                or body.get("image_base64")
                or body.get("content_base64")
                or ""
            ).strip()
            if not raw_b64:
                return ApiResult(
                    kind="json",
                    status=422,
                    body=err_envelope("INVALID_UPLOAD", "必须提供封面图片文件内容"),
                )
            if raw_b64.lower().startswith("data:") and "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1].strip()
            if len(raw_b64) > int(max_bytes * 1.4) + 1024:
                return ApiResult(
                    kind="json",
                    status=413,
                    body=err_envelope("UPLOAD_TOO_LARGE", "封面图片体积超过 20 MB 上限"),
                )
            try:
                img_bytes = await asyncio.to_thread(_decode_base64_strict_sync, raw_b64)
            except Exception:
                return ApiResult(
                    kind="json",
                    status=422,
                    body=err_envelope("INVALID_BASE64", "data_base64 不是合法的 Base64 编码"),
                )

        if len(img_bytes) > max_bytes:
            return ApiResult(
                kind="json",
                status=413,
                body=err_envelope("UPLOAD_TOO_LARGE", "封面图片体积超过 20 MB 上限"),
            )

        try:
            job = await self.job_runner.regenerate_cover(
                job_id,
                mode="custom",
                custom_cover_bytes=img_bytes,
                auto_deliver=eff_auto_deliver,
            )
            return ApiResult(
                kind="json",
                status=202,
                body=ok_envelope({"job": self._enrich_job(job, api_prefix)}),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )
        except JobConflictError as exc:
            return ApiResult(
                kind="json",
                status=409,
                body=err_envelope("JOB_CONFLICT", str(exc)),
            )
        except (ValueError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_COVER_IMAGE", str(exc)),
            )
        except RuntimeError as exc:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("COVER_UPLOAD_FAILED", str(exc)),
            )

    async def handle_deliver_job(self, job_id: str, body: Any) -> ApiResult:
        payload = body if isinstance(body, Mapping) else {}
        try:
            receipt = await self.job_runner.deliver_job(
                job_id,
                target_umo=str(payload.get("target_umo") or ""),
                media_kind=str(payload.get("media_kind") or "mp4"),
                include_script_md=bool(payload.get("include_script_md", False)),
            )
            return ApiResult(kind="json", status=200, body=ok_envelope(receipt))
        except PluginDisabledError as exc:
            return ApiResult(
                kind="json",
                status=503,
                body=err_envelope("PLUGIN_DISABLED", str(exc)),
            )
        except JobNotFoundError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", str(exc)),
            )
        except JobConflictError as exc:
            return ApiResult(
                kind="json",
                status=409,
                body=err_envelope("JOB_NOT_COMPLETED", str(exc)),
            )
        except (ValueError, FileNotFoundError) as exc:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("DELIVERY_ERROR", str(exc)),
            )

    async def handle_media(
        self,
        job_id: str,
        kind: str,
        *,
        range_header: str = "",
        download: bool = False,
        head_only: bool = False,
    ) -> ApiResult:
        clean_kind = str(kind or "").strip().lower()
        if clean_kind not in MEDIA_CONTENT_TYPES:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_MEDIA_KIND", f"不支持的媒体类型: {kind!r}"),
            )

        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )

        raw_path = str(job.outputs.get(clean_kind) or "").strip()
        if not raw_path:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", f"任务 {job_id} 不含 {clean_kind} 输出文件"),
            )

        resolved_path, file_size = await asyncio.to_thread(
            _resolve_contained_file_sync, raw_path, self.workspace_dir
        )
        if resolved_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", "输出文件不存在或路径越界"),
            )

        content_type = MEDIA_CONTENT_TYPES[clean_kind]
        headers: dict[str, str] = {
            **_SECURITY_HEADERS,
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=3600",
        }
        if download:
            ext = "jpg" if clean_kind == "thumbnail" else ("png" if clean_kind == "cover" else clean_kind)
            fname = quote(f"{job.job_id}.{ext}")
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{fname}"

        if range_header:
            parsed = parse_byte_range(range_header, file_size)
            if parsed is None:
                return ApiResult(
                    kind="bytes",
                    status=416,
                    body=b"",
                    content_type="text/plain",
                    headers={
                        **_SECURITY_HEADERS,
                        "Content-Range": f"bytes */{file_size}",
                    },
                )
            start, end = parsed
            length = end - start + 1
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
            headers["Content-Length"] = str(length)
            if head_only:
                return ApiResult(
                    kind="bytes",
                    status=206,
                    body=b"",
                    content_type=content_type,
                    headers=headers,
                )
            return ApiResult(
                kind="range_file",
                status=206,
                body={
                    "path": resolved_path,
                    "start": start,
                    "end": end,
                    "size": file_size,
                },
                content_type=content_type,
                headers=headers,
            )

        headers["Content-Length"] = str(file_size)
        if head_only:
            return ApiResult(
                kind="bytes",
                status=200,
                body=b"",
                content_type=content_type,
                headers=headers,
            )
        return ApiResult(
            kind="range_file",
            status=200,
            body={
                "path": resolved_path,
                "start": 0,
                "end": file_size - 1,
                "size": file_size,
            },
            content_type=content_type,
            headers=headers,
        )

    async def handle_preview_soundscape(
        self,
        body: Any,
        *,
        query_params: Mapping[str, Any] | None = None,
    ) -> ApiResult:
        try:
            payload = _extract_soundscape_preview_payload(body, query_params)
            duration_sec = max(1.0, min(10.0, float(payload.get("duration_sec", 5.0))))
            sample_rate = int(float(payload.get("sample_rate", 48000)))
            if sample_rate not in (44100, 48000):
                sample_rate = 48000
            sc_raw = payload.get("soundscape")
            sc_cfg = SoundscapeConfig.from_dict(
                dict(sc_raw) if isinstance(sc_raw, Mapping) else None
            )
            resp_format = str(payload.get("format") or "wav").strip().lower()
        except (ValueError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_SOUNDSCAPE", str(exc)),
            )

        async with self._preview_sem:
            wav_bytes = await asyncio.to_thread(
                _render_soundscape_preview_wav_sync,
                duration_sec,
                sample_rate,
                sc_cfg,
            )

        if resp_format == "json":
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "content_type": "audio/wav",
                        "duration_sec": duration_sec,
                        "sample_rate": sample_rate,
                        "size_bytes": len(wav_bytes),
                        "data_base64": base64.b64encode(wav_bytes).decode("ascii"),
                    }
                ),
                headers={"Cache-Control": "no-store"},
            )

        return ApiResult(
            kind="bytes",
            status=200,
            body=wav_bytes,
            content_type="audio/wav",
            headers={
                **_SECURITY_HEADERS,
                "Cache-Control": "no-store",
                "Content-Length": str(len(wav_bytes)),
            },
        )

    async def handle_job_media_token(
        self,
        job_id: str,
        kind: str,
        *,
        via_dashboard: bool = False,
    ) -> ApiResult:
        """Issue an AstrBot FileTokenService multi-use token for remote HTTP 206 streaming."""
        clean_kind = str(kind or "").strip().lower()
        candidates = MEDIA_TOKEN_KIND_ALIASES.get(clean_kind)
        if not candidates:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_MEDIA_KIND", f"不支持的媒体令牌类型: {kind!r}"),
            )
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )

        actual_kind = ""
        raw_path = ""
        for cand in candidates:
            p = str(job.outputs.get(cand) or "").strip()
            if p:
                actual_kind = cand
                raw_path = p
                break
        if not actual_kind or not raw_path:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", f"任务 {job_id} 不含 {clean_kind} 输出文件"),
            )

        resolved_path, file_size, mtime_ns = await asyncio.to_thread(
            _resolve_contained_file_with_mtime_sync,
            raw_path,
            (self.workspace_dir,),
        )
        if resolved_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", "输出文件不存在或路径越界"),
            )

        content_type = MEDIA_CONTENT_TYPES[actual_kind]
        token = await self._register_astrbot_file_token(resolved_path, mtime_ns)
        if token:
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "ok": True,
                        "job_id": job_id,
                        "kind": actual_kind,
                        "token": token,
                        "url": f"/api/v1/files/tokens/{token}",
                        "content_type": content_type,
                        "size_bytes": file_size,
                        "expires_in": int(FILE_TOKEN_TTL_SEC),
                        "stream_mode": "astrbot_file_token",
                    }
                ),
            )

        if not via_dashboard and self._standalone_base_url:
            sig, exp = self.sign_media_token(job_id, actual_kind)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "ok": True,
                        "job_id": job_id,
                        "kind": actual_kind,
                        "token": sig,
                        "url": f"/api/jobs/{quote(job_id, safe='')}/media/{quote(actual_kind, safe='')}?sig={sig}&exp={exp}",
                        "content_type": content_type,
                        "size_bytes": file_size,
                        "expires_in": int(self._signed_url_ttl_sec),
                        "stream_mode": "standalone_signed",
                    }
                ),
            )

        return ApiResult(
            kind="json",
            status=501,
            body=err_envelope(
                "FILE_TOKEN_UNAVAILABLE",
                "当前 AstrBot 版本暂不支持多用文件流令牌，请使用降级加载或下载成品",
            ),
        )

    async def handle_media_chunk(
        self,
        job_id: str,
        kind: str,
        query_params: Mapping[str, Any],
    ) -> ApiResult:
        """Tier-2 chunked base64 fallback for sandboxed bridge when FileTokenService is unavailable."""
        clean_kind = str(kind or "").strip().lower()
        candidates = MEDIA_TOKEN_KIND_ALIASES.get(clean_kind)
        if not candidates:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_MEDIA_KIND", f"不支持的媒体类型: {kind!r}"),
            )
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
            )
        actual_kind = ""
        raw_path = ""
        for cand in candidates:
            p = str(job.outputs.get(cand) or "").strip()
            if p:
                actual_kind = cand
                raw_path = p
                break
        if not actual_kind or not raw_path:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", f"任务 {job_id} 不含 {clean_kind} 输出文件"),
            )
        resolved_path, file_size = await asyncio.to_thread(
            _resolve_contained_file_sync, raw_path, self.workspace_dir
        )
        if resolved_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MEDIA_NOT_FOUND", "输出文件不存在或路径越界"),
            )
        try:
            offset = max(0, int(query_params.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0
        try:
            length = max(
                4096,
                min(MAX_MEDIA_CHUNK_BYTES, int(query_params.get("length", 1572864))),
            )
        except (TypeError, ValueError):
            length = 1572864
        if offset >= file_size:
            chunk = b""
        else:
            to_read = min(length, file_size - offset)
            chunk = await asyncio.to_thread(_read_file_slice_sync, resolved_path, offset, to_read)
        next_offset = offset + len(chunk)
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "job_id": job_id,
                    "kind": actual_kind,
                    "content_type": MEDIA_CONTENT_TYPES[actual_kind],
                    "offset": offset,
                    "length": len(chunk),
                    "total_bytes": file_size,
                    "has_more": next_offset < file_size,
                    "data_base64": base64.b64encode(chunk).decode("ascii"),
                }
            ),
        )

    async def handle_asset_audio_token(
        self,
        asset_id: str,
        *,
        via_dashboard: bool = False,
    ) -> ApiResult:
        """Issue an AstrBot FileTokenService multi-use token for sound asset streaming."""
        resolved_path, asset = await self.sound_library.resolve_asset_audio_path(asset_id)
        if asset is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_NOT_FOUND", f"未找到素材: {asset_id}"),
            )
        if resolved_path is None or asset.kind != "audio":
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_AUDIO_NOT_READY", f"素材 {asset_id} 尚未缓存到本地或非音频文件"),
            )

        allowed_roots = (
            self.workspace_dir,
            self.sound_library.library_dir,
            self.plugin_root / "asmr_companion" / "assets",
        )
        contained_path, file_size, mtime_ns = await asyncio.to_thread(
            _resolve_contained_file_with_mtime_sync,
            resolved_path,
            allowed_roots,
        )
        if contained_path is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_AUDIO_NOT_READY", "素材文件不存在或路径越界"),
            )

        content_type = ASSET_AUDIO_CONTENT_TYPES.get(
            contained_path.suffix.lower(), "application/octet-stream"
        )
        token = await self._register_astrbot_file_token(contained_path, mtime_ns)
        if token:
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "ok": True,
                        "asset_id": asset.asset_id,
                        "token": token,
                        "url": f"/api/v1/files/tokens/{token}",
                        "content_type": content_type,
                        "size_bytes": file_size,
                        "expires_in": int(FILE_TOKEN_TTL_SEC),
                        "stream_mode": "astrbot_file_token",
                    }
                ),
            )

        if not via_dashboard and self._standalone_base_url:
            sig, exp = self.sign_asset_token(asset.asset_id)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "ok": True,
                        "asset_id": asset.asset_id,
                        "token": sig,
                        "url": f"/api/assets/{quote(asset.asset_id, safe='')}/audio?sig={sig}&exp={exp}",
                        "content_type": content_type,
                        "size_bytes": file_size,
                        "expires_in": int(self._signed_url_ttl_sec),
                        "stream_mode": "standalone_signed",
                    }
                ),
            )

        return ApiResult(
            kind="json",
            status=501,
            body=err_envelope(
                "FILE_TOKEN_UNAVAILABLE",
                "当前 AstrBot 版本暂不支持多用文件流令牌，请改用 JSON 音频试听",
            ),
        )

    async def handle_delivery_targets(self) -> ApiResult:
        """Return prioritized chat delivery targets (CEP private windows -> config -> job history)."""
        data = await self.job_runner.list_delivery_targets()
        return ApiResult(kind="json", status=200, body=ok_envelope(data))

    async def handle_cep_status(self) -> ApiResult:
        status = await self.cep_bridge.refresh_status()
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(status),
        )

    async def handle_cep_image_routes(
        self,
        query_params: Mapping[str, Any] | None = None,
    ) -> ApiResult:
        qp = query_params or {}
        data = await self.cep_bridge.list_image_routes(
            user_id=str(qp.get("user_id") or "").strip(),
            role_id=str(qp.get("role_id") or "").strip(),
            window_id=str(qp.get("window_id") or "").strip(),
        )
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(data),
        )

    # ------------------------------------------ V2.0 Sound Assets & Recipes
    async def handle_list_assets(
        self,
        query_params: Mapping[str, Any],
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        q = str(query_params.get("q") or query_params.get("query") or "").strip()
        category = str(query_params.get("category") or "").strip().lower()
        spatial_mode = str(query_params.get("spatial_mode") or "").strip().lower()
        kind = str(query_params.get("kind") or "").strip().lower()
        source_filter = str(query_params.get("source") or "").strip().lower()
        ready_raw = str(query_params.get("ready_only") or "").strip().lower()
        ready_only = ready_raw in ("1", "true", "yes")
        try:
            limit = max(1, min(500, int(query_params.get("limit", 200))))
        except (TypeError, ValueError):
            limit = 200

        matches = await self.sound_library.search_assets(
            q,
            category=category,
            spatial_mode=spatial_mode,
            kind=kind,
            ready_only=ready_only,
            limit=limit,
        )
        assets_list = [
            self._enrich_asset(m.asset, api_prefix)
            for m in matches
            if not source_filter or m.asset.source == source_filter
        ]
        manifest_audio = [
            item
            for item in assets_list
            if item["kind"] == "audio"
            and item["source"] in ("cc0_starter", "tactile_starter", "cc0_cache", "cc0_manifest")
        ]
        manifest_hrtf = [item for item in assets_list if item["kind"] == "hrtf"]
        counts = {
            "total": len(assets_list),
            "ready": sum(1 for a in assets_list if a["ready"]),
            "audio": sum(1 for a in assets_list if a["kind"] == "audio"),
            "hrtf": sum(1 for a in assets_list if a["kind"] == "hrtf"),
            "custom": sum(1 for a in assets_list if a["source"] == "custom"),
        }
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "assets": assets_list,
                    "manifest_audio": manifest_audio,
                    "manifest_hrtf": manifest_hrtf,
                    "counts": counts,
                    "categories": list(SOUND_CATEGORIES),
                    "spatial_modes": list(SPATIAL_MODES),
                }
            ),
        )

    async def handle_upload_asset(
        self,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_UPLOAD", "素材上传请求体必须为 JSON 对象"),
            )
        filename = str(body.get("filename") or "").strip()
        raw_b64 = str(
            body.get("data_base64")
            or body.get("content_base64")
            or body.get("audio_base64")
            or ""
        ).strip()
        if not filename or not raw_b64:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_UPLOAD", "必须提供 filename 与 data_base64 字段"),
            )
        if raw_b64.lower().startswith("data:") and "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1].strip()

        max_mb = max(
            5,
            min(
                500,
                int(
                    self.config_manager.get_value("ai_soundscape.max_asset_upload_mb", 100)
                    or 100
                ),
            ),
        )
        max_bytes = max_mb * 1024 * 1024
        if len(raw_b64) > int(max_bytes * 1.4) + 1024:
            return ApiResult(
                kind="json",
                status=413,
                body=err_envelope(
                    "UPLOAD_TOO_LARGE",
                    f"上传音频体积超过当前设置上限 ({max_mb} MB)",
                ),
            )
        try:
            decoded = await asyncio.to_thread(_decode_base64_strict_sync, raw_b64)
        except Exception:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_BASE64", "data_base64 不是合法的 Base64 编码"),
            )
        if len(decoded) > max_bytes:
            return ApiResult(
                kind="json",
                status=413,
                body=err_envelope(
                    "UPLOAD_TOO_LARGE",
                    f"上传音频体积 ({len(decoded)} bytes) 超过上限 ({max_mb} MB)",
                ),
            )

        self.sound_library.max_import_bytes = max_bytes
        mirror_val = body.get("default_mirror_ears", body.get("mirror_ears", False))
        tags_zh = body.get("tags_zh") if isinstance(body.get("tags_zh"), list) else ()
        tags_en = body.get("tags_en") if isinstance(body.get("tags_en"), list) else ()
        try:
            asset = await self.sound_library.import_custom_bytes(
                filename,
                decoded,
                title_zh=str(body.get("title_zh") or ""),
                title_en=str(body.get("title_en") or ""),
                category=str(body.get("category") or ""),
                spatial_mode=str(body.get("spatial_mode") or ""),
                default_mirror_ears=bool(mirror_val),
                tags_zh=tags_zh,
                tags_en=tags_en,
                pinyin=str(body.get("pinyin") or ""),
            )
            return ApiResult(
                kind="json",
                status=201,
                body=ok_envelope({"asset": self._enrich_asset(asset, api_prefix)}),
            )
        except (ValueError, TypeError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_UPLOAD", str(exc)),
            )

    async def handle_update_asset(
        self,
        asset_id: str,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_REQUEST", "素材更新请求体必须为 JSON 对象"),
            )
        mirror_arg: bool | None = None
        if "default_mirror_ears" in body:
            mirror_arg = bool(body["default_mirror_ears"])
        elif "mirror_ears" in body:
            mirror_arg = bool(body["mirror_ears"])
        try:
            updated = await self.sound_library.update_asset_metadata(
                asset_id,
                title_zh=body.get("title_zh"),
                title_en=body.get("title_en"),
                category=body.get("category"),
                spatial_mode=body.get("spatial_mode"),
                default_mirror_ears=mirror_arg,
                tags_zh=body.get("tags_zh") if isinstance(body.get("tags_zh"), list) else None,
                tags_en=body.get("tags_en") if isinstance(body.get("tags_en"), list) else None,
                pinyin=body.get("pinyin"),
            )
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"asset": self._enrich_asset(updated, api_prefix)}),
            )
        except KeyError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_NOT_FOUND", str(exc)),
            )
        except ValueError as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_ASSET_UPDATE", str(exc)),
            )

    async def handle_delete_asset(self, asset_id: str) -> ApiResult:
        try:
            deleted = await self.sound_library.delete_asset(asset_id)
            if not deleted:
                return ApiResult(
                    kind="json",
                    status=404,
                    body=err_envelope("ASSET_NOT_FOUND", f"未找到可删除的素材: {asset_id}"),
                )
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"asset_id": asset_id, "deleted": True}),
            )
        except PermissionError as exc:
            return ApiResult(
                kind="json",
                status=403,
                body=err_envelope("ASSET_PROTECTED", str(exc)),
            )
        except ValueError as exc:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_ASSET_ID", str(exc)),
            )

    async def handle_asset_audio(
        self,
        asset_id: str,
        *,
        query_params: Mapping[str, Any] | None = None,
        range_header: str = "",
        download: bool = False,
        head_only: bool = False,
    ) -> ApiResult:
        resolved_path, asset = await self.sound_library.resolve_asset_audio_path(asset_id)
        if asset is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_NOT_FOUND", f"未找到素材: {asset_id}"),
            )
        if resolved_path is None or asset.kind != "audio":
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("ASSET_AUDIO_NOT_READY", f"素材 {asset_id} 尚未缓存到本地或非音频文件"),
            )

        file_size = await asyncio.to_thread(_stat_file_size_sync, resolved_path)
        ext = resolved_path.suffix.lower()
        content_type = ASSET_AUDIO_CONTENT_TYPES.get(ext, "application/octet-stream")
        resp_format = str((query_params or {}).get("format") or "").strip().lower()

        if resp_format == "json":
            if file_size > MAX_ASSET_JSON_AUDIO_BYTES:
                return ApiResult(
                    kind="json",
                    status=413,
                    body=err_envelope(
                        "MEDIA_TOO_LARGE",
                        f"素材体积 ({file_size} bytes) 超过 16 MiB JSON 试听上限，请使用流式播放",
                    ),
                )
            raw_bytes = await asyncio.to_thread(_read_file_bytes_sync, resolved_path)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "asset_id": asset.asset_id,
                        "content_type": content_type,
                        "filename": resolved_path.name,
                        "size_bytes": file_size,
                        "spatial_mode": asset.spatial_mode,
                        "default_mirror_ears": asset.default_mirror_ears,
                        "data_base64": base64.b64encode(raw_bytes).decode("ascii"),
                    }
                ),
                headers={"Cache-Control": "private, max-age=3600"},
            )

        headers: dict[str, str] = {
            **_SECURITY_HEADERS,
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=3600",
        }
        if download:
            fname = quote(resolved_path.name)
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{fname}"

        if range_header:
            parsed = parse_byte_range(range_header, file_size)
            if parsed is None:
                return ApiResult(
                    kind="bytes",
                    status=416,
                    body=b"",
                    content_type="text/plain",
                    headers={**_SECURITY_HEADERS, "Content-Range": f"bytes */{file_size}"},
                )
            start, end = parsed
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
            headers["Content-Length"] = str(end - start + 1)
            if head_only:
                return ApiResult(
                    kind="bytes", status=206, body=b"", content_type=content_type, headers=headers
                )
            return ApiResult(
                kind="range_file",
                status=206,
                body={"path": resolved_path, "start": start, "end": end, "size": file_size},
                content_type=content_type,
                headers=headers,
            )

        headers["Content-Length"] = str(file_size)
        if head_only:
            return ApiResult(
                kind="bytes", status=200, body=b"", content_type=content_type, headers=headers
            )
        return ApiResult(
            kind="range_file",
            status=200,
            body={"path": resolved_path, "start": 0, "end": max(0, file_size - 1), "size": file_size},
            content_type=content_type,
            headers=headers,
        )

    async def handle_download_manifest(
        self,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_REQUEST", "请求体必须为 JSON 对象"),
            )
        entry_id = str(
            body.get("entry_id")
            or body.get("manifest_id")
            or body.get("asset_id")
            or body.get("id")
            or ""
        ).strip()
        if not entry_id:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_REQUEST", "必须提供 entry_id / manifest_id"),
            )
        force = bool(body.get("force", False))
        try:
            asset = await self.sound_library.download_manifest_entry(entry_id, force=force)
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"asset": self._enrich_asset(asset, api_prefix)}),
            )
        except KeyError as exc:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("MANIFEST_ENTRY_NOT_FOUND", str(exc)),
            )
        except (ValueError, RuntimeError) as exc:
            return ApiResult(
                kind="json",
                status=502,
                body=err_envelope("DOWNLOAD_FAILED", str(exc)),
            )

    async def handle_freesound_search(self, query_params: Mapping[str, Any]) -> ApiResult:
        q = str(query_params.get("q") or query_params.get("query") or "").strip()
        cfg = self.config_manager.get_config()
        api_key = str(cfg.get("ai_soundscape", {}).get("freesound_api_key") or "").strip()
        if not api_key:
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "configured": False,
                        "query": q,
                        "clips": [],
                        "results": [],
                        "message": "尚未配置 Freesound API Key，请前往「全部配置 → AI 声景与素材库」填写后即可在线搜索 CC0 素材。",
                    }
                ),
            )
        if not q:
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"configured": True, "query": "", "clips": [], "results": []}),
            )
        try:
            limit = max(1, min(30, int(query_params.get("limit", query_params.get("max_results", 10)))))
        except (TypeError, ValueError):
            limit = 10
        stereo_only = str(query_params.get("stereo_only") or "").strip().lower() in ("1", "true", "yes")
        client = FreesoundCC0Client(
            api_key,
            self.sound_library.library_dir / "freesound_cache",
        )
        try:
            clips = await client.search_cc0(q, max_results=limit, stereo_only=stereo_only)
            now_mono = time.monotonic()
            for c in clips:
                self._verified_freesound_clips[c.clip_id] = (now_mono, c)
            if len(self._verified_freesound_clips) > 256:
                expired = [
                    cid
                    for cid, (ts, _c) in self._verified_freesound_clips.items()
                    if now_mono - ts > 1800.0
                ]
                for cid in expired:
                    self._verified_freesound_clips.pop(cid, None)
                while len(self._verified_freesound_clips) > 256:
                    oldest_key = next(iter(self._verified_freesound_clips))
                    self._verified_freesound_clips.pop(oldest_key, None)
            items = [c.to_dict() for c in clips]
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "configured": True,
                        "query": q,
                        "clips": items,
                        "results": items,
                    }
                ),
            )
        except Exception as exc:
            return ApiResult(
                kind="json",
                status=502,
                body=err_envelope("FREESOUND_ERROR", str(exc)),
            )

    async def handle_freesound_cache(
        self,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_REQUEST", "请求体必须为 JSON 对象"),
            )
        cfg = self.config_manager.get_config()
        api_key = str(cfg.get("ai_soundscape", {}).get("freesound_api_key") or "").strip()
        if not api_key:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope(
                    "FREESOUND_NOT_CONFIGURED",
                    "尚未配置 Freesound API Key，请先前往「全部配置 → AI 声景与素材库」填写后再缓存 CC0 音频。",
                ),
            )

        clip_raw = body.get("clip") if isinstance(body.get("clip"), Mapping) else body
        raw_id = clip_raw.get("clip_id", clip_raw.get("id"))
        try:
            clip_id = int(raw_id)
            if clip_id <= 0:
                raise ValueError("clip_id 必须为正整数")
        except (TypeError, ValueError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_CLIP", f"Freesound 片段 ID 无效: {exc}"),
            )

        client = FreesoundCC0Client(
            api_key,
            self.sound_library.library_dir / "freesound_cache",
        )
        cached_entry = self._verified_freesound_clips.get(clip_id)
        if cached_entry is not None and (time.monotonic() - cached_entry[0]) <= 1800.0:
            verified_clip = cached_entry[1]
        else:
            try:
                verified_clip = await client.fetch_cc0_clip(clip_id)
                self._verified_freesound_clips[clip_id] = (time.monotonic(), verified_clip)
            except PermissionError as exc:
                return ApiResult(
                    kind="json",
                    status=403,
                    body=err_envelope("FREESOUND_LICENSE_NOT_CC0", str(exc)),
                )
            except (ValueError, RuntimeError) as exc:
                return ApiResult(
                    kind="json",
                    status=502,
                    body=err_envelope("FREESOUND_VERIFY_FAILED", str(exc)),
                )

        if not verified_clip.preferred_preview_url:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_CLIP", "该 Freesound 片段无可用预览音频链接"),
            )

        try:
            dl = await client.download_preview(verified_clip, use_cache=True)
            asset = await self.sound_library.register_cached_audio(
                dl["audio_path"],
                source="freesound_cache",
                asset_id=f"freesound_{verified_clip.clip_id}",
                title_zh=str(body.get("title_zh") or verified_clip.name),
                title_en=verified_clip.name,
                category=str(body.get("category") or ""),
                spatial_mode=str(body.get("spatial_mode") or ""),
                license_name="CC0-1.0",
                attribution=verified_clip.attribution,
                tags_en=verified_clip.tags,
                metadata=verified_clip.to_dict(),
            )
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope(
                    {
                        "asset": self._enrich_asset(asset, api_prefix),
                        "cache_hit": bool(dl.get("cache_hit", False)),
                    }
                ),
            )
        except (ValueError, RuntimeError) as exc:
            return ApiResult(
                kind="json",
                status=502,
                body=err_envelope("FREESOUND_CACHE_FAILED", str(exc)),
            )

    async def handle_generate_t2a(
        self,
        body: Any,
        *,
        api_prefix: str = "/api",
    ) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_REQUEST", "请求体必须为 JSON 对象"),
            )
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_PROMPT", "prompt 不能为空"),
            )

        cfg = self.config_manager.get_config()
        ai_cfg = cfg.get("ai_soundscape", {})
        provider_override = str(body.get("provider") or "").strip()
        category = str(body.get("category") or "ambience").strip()
        t2a_configs = build_t2a_configs_from_plugin_config(
            cfg,
            provider_override=provider_override,
            require_enabled=False,
        )

        async def _suggestions() -> list[dict[str, Any]]:
            hits = await self.sound_library.search_assets(
                prompt, category=category, kind="audio", ready_only=True, limit=5
            )
            return [self._enrich_asset(h.asset, api_prefix) for h in hits]

        if not t2a_configs:
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope(
                    "T2A_NOT_CONFIGURED",
                    "尚未配置 AI 声景 API 密钥，请前往「全部配置 → AI 声景与素材库」填写 t2a_api_key。",
                    {
                        "configured": False,
                        "fallback_recommended": True,
                        "fallback_suggestions": await _suggestions(),
                    },
                ),
            )

        try:
            duration_sec = max(
                1.0,
                min(
                    190.0,
                    float(
                        body.get(
                            "duration_sec",
                            ai_cfg.get("t2a_default_loop_sec", 30.0),
                        )
                    ),
                ),
            )
            prompt_influence = max(
                0.0,
                min(
                    1.0,
                    float(
                        body.get(
                            "prompt_influence",
                            ai_cfg.get("t2a_prompt_influence", 0.45),
                        )
                    ),
                ),
            )
        except (TypeError, ValueError) as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_PARAMETERS", str(exc)),
            )

        loop_flag = bool(body.get("loop", True))
        res = await generate_t2a_with_failover(
            t2a_configs,
            self.sound_library.library_dir / "ai_cache",
            prompt,
            duration_sec=duration_sec,
            loop=loop_flag,
            prompt_influence=prompt_influence,
            use_cache=bool(body.get("use_cache", True)),
        )
        if not res.ok or not res.audio_path:
            status_code = 422 if res.refused_by_safety_filter else 502
            err_code = "T2A_SAFETY_REFUSED" if res.refused_by_safety_filter else "T2A_PROVIDER_ERROR"
            return ApiResult(
                kind="json",
                status=status_code,
                body=err_envelope(
                    err_code,
                    res.error or "AI 声景生成失败",
                    {
                        "provider": res.provider,
                        "refused_by_safety_filter": res.refused_by_safety_filter,
                        "fallback_recommended": True,
                        "fallback_suggestions": await _suggestions(),
                    },
                ),
            )

        asset = await self.sound_library.register_cached_audio(
            res.audio_path,
            source="ai_cache",
            title_zh=str(body.get("title_zh") or prompt[:48]).strip(),
            title_en=prompt[:64],
            category=category,
            spatial_mode=str(body.get("spatial_mode") or "").strip(),
            license_name="AI-Generated-Local-Cache",
            attribution=f"AI T2A ({res.provider})",
            metadata=res.metadata,
        )
        safe_result = {k: v for k, v in res.to_dict().items() if k != "audio_path"}
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope(
                {
                    "asset": self._enrich_asset(asset, api_prefix),
                    "result": safe_result,
                    "cache_hit": res.cache_hit,
                }
            ),
        )

    async def handle_list_recipes(self) -> ApiResult:
        await self.job_store.initialize()
        recipes = await self.job_store.list_recipes()
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope({"recipes": recipes, "total": len(recipes)}),
        )

    async def handle_save_recipe(self, body: Any) -> ApiResult:
        if not isinstance(body, Mapping):
            return ApiResult(
                kind="json",
                status=400,
                body=err_envelope("INVALID_RECIPE", "配方请求体必须为 JSON 对象"),
            )
        await self.job_store.initialize()
        name = str(body.get("name") or body.get("title") or "").strip()
        if not name:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_RECIPE", "配方名称 (name) 不能为空"),
            )
        payload = body.get("payload")
        if not isinstance(payload, Mapping):
            # Also accept flat recipe fields directly in the body
            payload = {
                k: v
                for k, v in body.items()
                if k not in ("recipe_id", "id", "name", "title", "description", "preset_id")
            }
        try:
            saved = await self.job_store.save_recipe(
                recipe_id=str(body.get("recipe_id") or body.get("id") or ""),
                name=name,
                description=str(body.get("description") or ""),
                preset_id=str(body.get("preset_id") or "custom"),
                payload=dict(payload),
            )
            return ApiResult(
                kind="json",
                status=200,
                body=ok_envelope({"recipe": saved}),
            )
        except ValueError as exc:
            return ApiResult(
                kind="json",
                status=422,
                body=err_envelope("INVALID_RECIPE", str(exc)),
            )

    async def handle_delete_recipe(self, recipe_id: str) -> ApiResult:
        await self.job_store.initialize()
        deleted = await self.job_store.delete_recipe(recipe_id)
        if not deleted:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("RECIPE_NOT_FOUND", f"未找到配方: {recipe_id}"),
            )
        return ApiResult(
            kind="json",
            status=200,
            body=ok_envelope({"recipe_id": recipe_id, "deleted": True}),
        )

    async def handle_static_file(self, rel_path: str) -> ApiResult:
        clean = str(rel_path or "").lstrip("/")
        if clean == "logo.png":
            resolved, _ = await asyncio.to_thread(
                _resolve_contained_file_sync, self.logo_path, self.plugin_root
            )
            if resolved is None:
                return ApiResult(
                    kind="json",
                    status=404,
                    body=err_envelope("NOT_FOUND", "logo.png 不存在"),
                )
            data = await asyncio.to_thread(_read_file_bytes_sync, resolved)
            return ApiResult(
                kind="bytes",
                status=200,
                body=data,
                content_type="image/png",
                headers={**_SECURITY_HEADERS, "Cache-Control": "public, max-age=3600"},
            )

        resolved, ctype = await asyncio.to_thread(
            _resolve_static_asset_sync, self.pages_dir, clean
        )
        if resolved is None:
            return ApiResult(
                kind="json",
                status=404,
                body=err_envelope("NOT_FOUND", "请求的静态资源不存在或路径非法"),
            )
        data = await asyncio.to_thread(_read_file_bytes_sync, resolved)
        return ApiResult(
            kind="bytes",
            status=200,
            body=data,
            content_type=ctype,
            headers={**_SECURITY_HEADERS, "Cache-Control": "no-cache"},
        )

    async def iter_job_sse_chunks(
        self,
        job_id: str,
        *,
        heartbeat_sec: float = 15.0,
        pre_subscribed_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] | None = None,
    ) -> AsyncIterator[bytes]:
        """Yield SSE frames for job progress until terminal state or client disconnect."""
        await self.job_store.initialize()
        job = await self.job_store.get_job(job_id)
        if job is None:
            if pre_subscribed_queue is not None:
                self.job_runner.unsubscribe_events(job_id, pre_subscribed_queue)
            yield format_sse_message("error", {"code": "JOB_NOT_FOUND", "job_id": job_id})
            return

        q = (
            pre_subscribed_queue
            if pre_subscribed_queue is not None
            else self.job_runner.subscribe_events(job_id)
        )
        try:
            initial = (
                job.progress.to_dict()
                if job.progress is not None
                else {"job_id": job_id, "stage": job.status, "progress_percent": 0.0}
            )
            yield format_sse_message("progress", initial)
            if job.status in ("completed", "failed", "cancelled"):
                yield format_sse_message(job.status, initial)
                return

            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=heartbeat_sec)
                    if item is None:
                        return
                    ev_name, payload = item
                    yield format_sse_message(ev_name, payload)
                    if ev_name in ("completed", "failed", "cancelled"):
                        return
                except asyncio.TimeoutError:
                    yield b": keepalive\n\n"
                    latest = await self.job_store.get_job(job_id)
                    if latest is None or latest.status in ("completed", "failed", "cancelled"):
                        term_name = latest.status if latest else "cancelled"
                        term_payload = (
                            latest.progress.to_dict()
                            if latest and latest.progress
                            else {"job_id": job_id, "stage": term_name}
                        )
                        yield format_sse_message(term_name, term_payload)
                        return
        finally:
            self.job_runner.unsubscribe_events(job_id, q)


def _api_result_to_aiohttp(res: ApiResult, *, is_head: bool = False) -> web.StreamResponse:
    headers = {**_SECURITY_HEADERS, **res.headers}
    if res.kind == "json":
        return web.json_response(res.body, status=res.status, headers=headers)
    skip_keys = ("content-type",) if is_head else ("content-length", "content-type")
    clean_hdrs = {k: v for k, v in headers.items() if k.lower() not in skip_keys}
    return web.Response(
        body=None if is_head else (res.body if isinstance(res.body, (bytes, bytearray)) else b""),
        status=res.status,
        headers={**clean_hdrs, "Content-Type": res.content_type},
    )


async def _stream_range_file_aiohttp(
    req: web.Request,
    res: ApiResult,
) -> web.StreamResponse:
    headers = {**_SECURITY_HEADERS, **res.headers}
    clean_hdrs = {
        k: v
        for k, v in headers.items()
        if k.lower() != "content-type"
    }
    clean_hdrs["Content-Type"] = res.content_type
    resp = web.StreamResponse(status=res.status, headers=clean_hdrs)
    await resp.prepare(req)
    info = res.body
    try:
        async for chunk in iter_file_range_chunks(
            info["path"],
            int(info["start"]),
            int(info["end"]),
        ):
            await resp.write(chunk)
    except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError, OSError):
        pass
    return resp


async def _parse_aiohttp_json(request: web.Request) -> Any:
    raw = await request.read()
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _is_signed_media_request(request: web.Request, router: AsmrWebRouter) -> bool:
    """Return True iff request is a GET/HEAD media or logo fetch with valid HMAC token."""
    if request.method not in ("GET", "HEAD"):
        return False
    sig = str(request.query.get("sig") or "").strip()
    exp = str(request.query.get("exp") or "").strip()
    if not sig or not exp:
        return False
    path = request.path
    if path == "/logo.png":
        return router.verify_logo_signature(sig, exp)
    m = _SIGNED_MEDIA_PATH_RE.match(path)
    if m:
        return router.verify_media_signature(m.group(1), m.group(2), sig, exp)
    m_asset = _SIGNED_ASSET_AUDIO_PATH_RE.match(path)
    if m_asset:
        return router.verify_asset_signature(unquote(m_asset.group(1)), sig, exp)
    return False


class AsmrWebServer:
    """Standalone embedded aiohttp HTTP + SSE server with +10 port auto-fallback."""

    def __init__(
        self,
        router: AsmrWebRouter,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_WEB_PORT,
        sse_heartbeat_sec: float = 15.0,
    ) -> None:
        self.router = router
        self.host = str(host or "127.0.0.1").strip()
        self.preferred_port = int(port)
        self.bound_port: int | None = None
        self.sse_heartbeat_sec = max(0.2, float(sse_heartbeat_sec))
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.app: web.Application = self._build_app()

    @property
    def base_url(self) -> str:
        port = self.bound_port or self.preferred_port
        return f"http://{self.host}:{port}"

    def _build_app(self) -> web.Application:
        @web.middleware
        async def _security_middleware(
            request: web.Request,
            handler: Any,
        ) -> web.StreamResponse:
            host_hdr = request.headers.get("Host", "")
            if not _is_loopback_host(host_hdr):
                return _api_result_to_aiohttp(
                    ApiResult(
                        kind="json",
                        status=403,
                        body=err_envelope(
                            "FORBIDDEN_HOST",
                            "仅允许来自本机回环地址的 Host 访问",
                        ),
                    )
                )

            signed_media = _is_signed_media_request(request, self.router)
            sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
            if sec_fetch_site == "cross-site" and not signed_media:
                return _api_result_to_aiohttp(
                    ApiResult(
                        kind="json",
                        status=403,
                        body=err_envelope(
                            "FORBIDDEN_CROSS_SITE",
                            "已拒绝跨站请求 (Sec-Fetch-Site: cross-site)",
                        ),
                    )
                )

            origin_hdr = request.headers.get("Origin", "").strip()
            if origin_hdr and not _is_loopback_origin(origin_hdr) and not signed_media:
                return _api_result_to_aiohttp(
                    ApiResult(
                        kind="json",
                        status=403,
                        body=err_envelope(
                            "FORBIDDEN_ORIGIN",
                            "已拒绝非本机回环来源的跨域请求",
                        ),
                    )
                )

            if request.method in ("POST", "PUT", "PATCH"):
                raw_ct = request.headers.get("Content-Type", "").strip().lower()
                ct_base = raw_ct.split(";", 1)[0].strip() if raw_ct else ""
                is_json_ct = ct_base == "application/json" or ct_base.endswith("+json")
                allow_multipart_cover = (
                    ct_base == "multipart/form-data"
                    and request.path.endswith("/cover/upload")
                )
                is_csrf_simple_ct = (
                    ct_base
                    in (
                        "text/plain",
                        "application/x-www-form-urlencoded",
                        "multipart/form-data",
                    )
                    and not allow_multipart_cover
                )
                has_body = (
                    (request.content_length or 0) > 0
                    or "transfer-encoding" in request.headers
                )
                allow_empty = request.path.endswith(_EMPTY_BODY_MUTATING_SUFFIXES)
                if is_csrf_simple_ct:
                    return _api_result_to_aiohttp(
                        ApiResult(
                            kind="json",
                            status=415,
                            body=err_envelope(
                                "UNSUPPORTED_MEDIA_TYPE",
                                "写操作请求必须使用 Content-Type: application/json",
                            ),
                        )
                    )
                if not allow_multipart_cover and (has_body or not allow_empty):
                    if not is_json_ct:
                        return _api_result_to_aiohttp(
                            ApiResult(
                                kind="json",
                                status=415,
                                body=err_envelope(
                                    "UNSUPPORTED_MEDIA_TYPE",
                                    "写操作请求必须声明 Content-Type: application/json",
                                ),
                            )
                        )
                elif (
                    not allow_multipart_cover
                    and ct_base
                    and not is_json_ct
                    and ct_base != "application/octet-stream"
                ):
                    return _api_result_to_aiohttp(
                        ApiResult(
                            kind="json",
                            status=415,
                            body=err_envelope(
                                "UNSUPPORTED_MEDIA_TYPE",
                                "写操作请求必须使用 Content-Type: application/json",
                            ),
                        )
                    )

            resp = await handler(request)
            if signed_media and resp.status in (200, 206) and not resp.prepared:
                resp.headers["Access-Control-Allow-Origin"] = "*"
                resp.headers["Vary"] = "Origin"
                resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
            return resp

        app = web.Application(
            middlewares=[_security_middleware],
            client_max_size=512 * 1024 * 1024,
        )

        async def _status(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_status())

        async def _get_config(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_get_config())

        async def _set_config(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_update_config(body))

        async def _presets(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_presets())

        async def _search_catalog(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_search_catalog(req.query))

        async def _list_jobs(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_list_jobs(req.query))

        async def _create_job(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_create_job(body))

        async def _get_job(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_get_job(req.match_info["id"])
            )

        async def _delete_job(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req) if req.method == "POST" else None
            return _api_result_to_aiohttp(
                await self.router.handle_delete_job(
                    req.match_info["id"], req.query, body=body
                )
            )

        async def _get_script(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_get_script(req.match_info["id"])
            )

        async def _media_data(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_media_data(
                    req.match_info["id"], req.match_info["kind"]
                )
            )

        async def _job_media_token(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_job_media_token(
                    req.match_info["id"],
                    req.match_info["kind"],
                    via_dashboard=False,
                )
            )

        async def _media_chunk(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_media_chunk(
                    req.match_info["id"],
                    req.match_info["kind"],
                    req.query,
                )
            )

        async def _delivery_targets(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_delivery_targets())

        async def _asset_audio_token(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_asset_audio_token(
                    req.match_info["asset_id"],
                    via_dashboard=False,
                )
            )

        async def _logo_data(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_logo_data())

        async def _rerecord(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(
                await self.router.handle_rerecord_segment(
                    req.match_info["id"], req.match_info["idx"], body
                )
            )

        async def _cancel(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_cancel_job(req.match_info["id"])
            )

        async def _deliver(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(
                await self.router.handle_deliver_job(req.match_info["id"], body)
            )

        async def _cover_regenerate(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(
                await self.router.handle_regenerate_cover(req.match_info["id"], body)
            )

        async def _cover_upload(req: web.Request) -> web.StreamResponse:
            ct = (req.content_type or "").strip().lower()
            if ct == "multipart/form-data":
                max_bytes = 20 * 1024 * 1024
                file_bytes: bytes | None = None
                auto_deliver_flag = False
                try:
                    reader = await req.multipart()
                    while True:
                        part = await reader.next()
                        if part is None:
                            break
                        pname = str(part.name or "").strip().lower()
                        if pname in ("file", "cover", "image") or part.filename:
                            buf = bytearray()
                            while True:
                                chunk = await part.read_chunk(65536)
                                if not chunk:
                                    break
                                buf.extend(chunk)
                                if len(buf) > max_bytes:
                                    return _api_result_to_aiohttp(
                                        ApiResult(
                                            kind="json",
                                            status=413,
                                            body=err_envelope(
                                                "UPLOAD_TOO_LARGE",
                                                "封面图片体积超过 20 MB 上限",
                                            ),
                                        )
                                    )
                            file_bytes = bytes(buf)
                        elif pname == "auto_deliver":
                            raw_val = (await part.text()).strip().lower()
                            auto_deliver_flag = raw_val in ("1", "true", "yes", "on")
                except Exception as exc:
                    return _api_result_to_aiohttp(
                        ApiResult(
                            kind="json",
                            status=400,
                            body=err_envelope(
                                "INVALID_MULTIPART",
                                f"解析 multipart 上传失败: {type(exc).__name__}",
                            ),
                        )
                    )
                if file_bytes is None:
                    return _api_result_to_aiohttp(
                        ApiResult(
                            kind="json",
                            status=422,
                            body=err_envelope(
                                "INVALID_UPLOAD",
                                "multipart 请求缺少封面图片文件字段 (file)",
                            ),
                        )
                    )
                return _api_result_to_aiohttp(
                    await self.router.handle_upload_cover(
                        req.match_info["id"],
                        raw_bytes=file_bytes,
                        auto_deliver=auto_deliver_flag,
                    )
                )
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(
                await self.router.handle_upload_cover(
                    req.match_info["id"],
                    body=body,
                )
            )

        async def _media(req: web.Request) -> web.StreamResponse:
            dl = str(req.query.get("download") or "").strip().lower() in ("1", "true", "yes")
            is_head = req.method == "HEAD"
            res = await self.router.handle_media(
                req.match_info["id"],
                req.match_info["kind"],
                range_header=req.headers.get("Range", ""),
                download=dl,
                head_only=is_head,
            )
            if res.kind == "range_file" and not is_head:
                if _is_signed_media_request(req, self.router):
                    res.headers["Access-Control-Allow-Origin"] = "*"
                    res.headers["Vary"] = "Origin"
                    res.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
                return await _stream_range_file_aiohttp(req, res)
            return _api_result_to_aiohttp(res, is_head=is_head)

        async def _preview_soundscape(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req) if req.method == "POST" else None
            return _api_result_to_aiohttp(
                await self.router.handle_preview_soundscape(
                    body, query_params=req.query
                )
            )

        async def _cep_status(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_cep_status())

        async def _cep_image_routes(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_cep_image_routes(req.query)
            )

        async def _list_assets(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_list_assets(req.query))

        async def _upload_asset(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_upload_asset(body))

        async def _update_asset(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(
                await self.router.handle_update_asset(req.match_info["asset_id"], body)
            )

        async def _delete_asset(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_delete_asset(req.match_info["asset_id"])
            )

        async def _asset_audio(req: web.Request) -> web.StreamResponse:
            dl = str(req.query.get("download") or "").strip().lower() in ("1", "true", "yes")
            is_head = req.method == "HEAD"
            res = await self.router.handle_asset_audio(
                req.match_info["asset_id"],
                query_params=req.query,
                range_header=req.headers.get("Range", ""),
                download=dl,
                head_only=is_head,
            )
            if res.kind == "range_file" and not is_head:
                if _is_signed_media_request(req, self.router):
                    res.headers["Access-Control-Allow-Origin"] = "*"
                    res.headers["Vary"] = "Origin"
                    res.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
                return await _stream_range_file_aiohttp(req, res)
            return _api_result_to_aiohttp(res, is_head=is_head)

        async def _download_manifest(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_download_manifest(body))

        async def _freesound_search(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_freesound_search(req.query)
            )

        async def _freesound_cache(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_freesound_cache(body))

        async def _generate_t2a(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_generate_t2a(body))

        async def _list_recipes(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_list_recipes())

        async def _save_recipe(req: web.Request) -> web.StreamResponse:
            body = await _parse_aiohttp_json(req)
            return _api_result_to_aiohttp(await self.router.handle_save_recipe(body))

        async def _delete_recipe(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_delete_recipe(req.match_info["recipe_id"])
            )

        async def _job_events(req: web.Request) -> web.StreamResponse:
            job_id = req.match_info["id"]
            await self.router.job_store.initialize()
            job = await self.router.job_store.get_job(job_id)
            if job is None:
                return _api_result_to_aiohttp(
                    ApiResult(
                        kind="json",
                        status=404,
                        body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
                    )
                )
            try:
                queue = self.router.job_runner.subscribe_events(job_id)
            except SseLimitExceededError as exc:
                return _api_result_to_aiohttp(
                    ApiResult(
                        kind="json",
                        status=429,
                        body=err_envelope("SSE_LIMIT_EXCEEDED", str(exc)),
                    )
                )
            resp = web.StreamResponse(
                status=200,
                headers={
                    **_SECURITY_HEADERS,
                    "Content-Type": "text/event-stream; charset=utf-8",
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )
            try:
                await resp.prepare(req)
                async for chunk in self.router.iter_job_sse_chunks(
                    job_id,
                    heartbeat_sec=self.sse_heartbeat_sec,
                    pre_subscribed_queue=queue,
                ):
                    await resp.write(chunk)
            except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError, OSError):
                pass
            finally:
                self.router.job_runner.unsubscribe_events(job_id, queue)
            return resp

        async def _static_root(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_static_file("index.html"))

        async def _static_logo(_req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(await self.router.handle_static_file("logo.png"))

        async def _static_asset(req: web.Request) -> web.StreamResponse:
            return _api_result_to_aiohttp(
                await self.router.handle_static_file(req.match_info["asset_path"])
            )

        # Register both canonical /api/* and /api/asmr/* prefixes
        for prefix in ("/api", "/api/asmr"):
            app.router.add_get(f"{prefix}/status", _status)
            app.router.add_get(f"{prefix}/config", _get_config)
            app.router.add_post(f"{prefix}/config", _set_config)
            app.router.add_put(f"{prefix}/config", _set_config)
            app.router.add_patch(f"{prefix}/config", _set_config)
            app.router.add_get(f"{prefix}/presets", _presets)
            app.router.add_get(f"{prefix}/search-catalog", _search_catalog)
            app.router.add_get(f"{prefix}/jobs", _list_jobs)
            app.router.add_post(f"{prefix}/jobs", _create_job)
            app.router.add_get(f"{prefix}/jobs/{{id}}", _get_job)
            app.router.add_delete(f"{prefix}/jobs/{{id}}", _delete_job)
            app.router.add_post(f"{prefix}/jobs/{{id}}/delete", _delete_job)
            app.router.add_get(f"{prefix}/jobs/{{id}}/script", _get_script)
            app.router.add_get(f"{prefix}/jobs/{{id}}/media-data/{{kind}}", _media_data)
            app.router.add_post(f"{prefix}/jobs/{{id}}/media-token/{{kind}}", _job_media_token)
            app.router.add_get(f"{prefix}/jobs/{{id}}/media-chunk/{{kind}}", _media_chunk)
            app.router.add_get(f"{prefix}/delivery-targets", _delivery_targets)
            app.router.add_get(f"{prefix}/jobs/{{id}}/events", _job_events)
            app.router.add_post(f"{prefix}/jobs/{{id}}/segments/{{idx}}/rerecord", _rerecord)
            app.router.add_post(f"{prefix}/jobs/{{id}}/cancel", _cancel)
            app.router.add_post(f"{prefix}/jobs/{{id}}/deliver", _deliver)
            app.router.add_post(
                f"{prefix}/jobs/{{id}}/cover/regenerate", _cover_regenerate
            )
            app.router.add_post(f"{prefix}/jobs/{{id}}/cover/upload", _cover_upload)
            app.router.add_get(f"{prefix}/jobs/{{id}}/media/{{kind}}", _media)
            app.router.add_get(f"{prefix}/preview/soundscape", _preview_soundscape)
            app.router.add_post(f"{prefix}/preview/soundscape", _preview_soundscape)
            app.router.add_get(f"{prefix}/logo-data", _logo_data)
            app.router.add_get(f"{prefix}/cep/status", _cep_status)
            app.router.add_get(f"{prefix}/cep/image-routes", _cep_image_routes)
            # V2.0 Sound Library, T2A, Freesound & Recipes
            app.router.add_get(f"{prefix}/assets", _list_assets)
            app.router.add_post(f"{prefix}/assets/upload", _upload_asset)
            app.router.add_post(f"{prefix}/assets/download-manifest", _download_manifest)
            app.router.add_get(f"{prefix}/assets/freesound/search", _freesound_search)
            app.router.add_post(f"{prefix}/assets/freesound/cache", _freesound_cache)
            app.router.add_post(f"{prefix}/assets/generate-t2a", _generate_t2a)
            app.router.add_post(f"{prefix}/assets/{{asset_id}}/update", _update_asset)
            app.router.add_delete(f"{prefix}/assets/{{asset_id}}", _delete_asset)
            app.router.add_post(f"{prefix}/assets/{{asset_id}}/delete", _delete_asset)
            app.router.add_get(f"{prefix}/assets/{{asset_id}}/audio", _asset_audio)
            app.router.add_post(f"{prefix}/assets/{{asset_id}}/audio-token", _asset_audio_token)
            app.router.add_get(f"{prefix}/recipes", _list_recipes)
            app.router.add_post(f"{prefix}/recipes", _save_recipe)
            app.router.add_post(f"{prefix}/recipes/{{recipe_id}}/delete", _delete_recipe)
            app.router.add_delete(f"{prefix}/recipes/{{recipe_id}}", _delete_recipe)

        app.router.add_get("/", _static_root)
        app.router.add_get("/logo.png", _static_logo)
        app.router.add_get("/{asset_path:.*}", _static_asset)
        return app

    async def start(self) -> int:
        """Start embedded aiohttp server with automatic +10 port fallback."""
        if self._runner is not None and self.bound_port is not None:
            return self.bound_port

        runner = web.AppRunner(self.app, access_log=None)
        await runner.setup()

        last_err: OSError | None = None
        ports_to_try = [0] if self.preferred_port == 0 else list(
            range(self.preferred_port, self.preferred_port + 11)
        )
        for cand_port in ports_to_try:
            site = web.TCPSite(runner, self.host, cand_port)
            try:
                await site.start()
                sockets = getattr(getattr(site, "_server", None), "sockets", None) or ()
                actual_port = (
                    int(sockets[0].getsockname()[1]) if sockets else int(cand_port)
                )
                self._runner = runner
                self._site = site
                self.bound_port = actual_port
                self.router.set_standalone_base_url(self.base_url)
                logger.info(
                    f"[陪伴ASMR] Web 工坊服务已启动: http://{self.host}:{actual_port}"
                )
                return actual_port
            except OSError as exc:
                last_err = exc
                if exc.errno not in (errno.EADDRINUSE, 10048, 98):
                    await runner.cleanup()
                    raise

        await runner.cleanup()
        raise RuntimeError(f"无法绑定陪伴ASMR Web 端口: {last_err}")

    async def stop(self) -> None:
        runner = self._runner
        self._runner = None
        self._site = None
        self.bound_port = None
        self.router.set_standalone_base_url("")
        if runner is not None:
            try:
                await runner.cleanup()
            except Exception:
                pass


# ------------------------------------------- AstrBot Dashboard Web API Bridge
def _active_astrbot_request() -> Any:
    try:
        from astrbot.api.web import request as astrbot_web_request

        _ = astrbot_web_request.method
        return astrbot_web_request
    except Exception:
        return None


async def _dashboard_request_json(req: Any) -> Any:
    if req is None:
        return {}
    for attr in ("json", "get_json"):
        fn = getattr(req, attr, None)
        if callable(fn):
            try:
                res = fn()
                if asyncio.iscoroutine(res):
                    res = await res
                return res if res is not None else {}
            except Exception:
                pass
    body_fn = getattr(req, "body", None)
    if callable(body_fn):
        try:
            raw = body_fn()
            if asyncio.iscoroutine(raw):
                raw = await raw
            if raw:
                return json.loads(raw.decode("utf-8"))
        except Exception:
            pass
    return {}


def _dashboard_request_query(req: Any) -> dict[str, Any]:
    if req is None:
        return {}
    for attr in ("query", "query_params", "args"):
        val = getattr(req, attr, None)
        if val is not None:
            try:
                return {str(k): str(v) for k, v in val.items()}
            except Exception:
                pass
    return {}


def _dashboard_request_headers(req: Any) -> dict[str, str]:
    if req is None:
        return {}
    raw = getattr(req, "headers", None)
    if raw is None:
        return {}
    try:
        return {str(k): str(v) for k, v in raw.items()}
    except Exception:
        return {}


def _to_dashboard_response(res: ApiResult) -> Any:
    headers = {**_SECURITY_HEADERS, **res.headers}
    if res.kind == "json" and res.status == 200:
        return res.body
    try:
        from starlette.responses import (
            Response as StarletteResponse,
            StreamingResponse as StarletteStreamingResponse,
        )

        if res.kind == "json":
            payload_body = res.body
            if (
                res.status >= 400
                and isinstance(payload_body, Mapping)
                and isinstance(payload_body.get("error"), Mapping)
                and "message" not in payload_body
            ):
                err_msg = str(payload_body["error"].get("message") or "").strip()
                if err_msg:
                    payload_body = {**payload_body, "message": err_msg}
            return StarletteResponse(
                content=json.dumps(payload_body, ensure_ascii=False).encode("utf-8"),
                media_type="application/json",
                status_code=res.status,
                headers=headers,
            )
        if res.kind == "range_file":
            info = res.body
            clean_hdrs = {
                k: v for k, v in headers.items() if k.lower() != "content-type"
            }
            return StarletteStreamingResponse(
                iter_file_range_chunks(
                    info["path"],
                    int(info["start"]),
                    int(info["end"]),
                ),
                status_code=res.status,
                media_type=res.content_type.split(";")[0].strip() or "application/octet-stream",
                headers=clean_hdrs,
            )
        clean_hdrs = {
            k: v
            for k, v in headers.items()
            if k.lower() not in ("content-length", "content-type")
        }
        return StarletteResponse(
            content=res.body if isinstance(res.body, (bytes, bytearray)) else b"",
            media_type=res.content_type.split(";")[0].strip() or "application/octet-stream",
            status_code=res.status,
            headers=clean_hdrs,
        )
    except Exception:
        return res.body


def unregister_dashboard_routes(context: Any, router: AsmrWebRouter) -> int:
    """Remove exact web API routes previously registered by this plugin on AstrBot context."""
    tracked = list(getattr(router, "_dashboard_registrations", ()))
    router._dashboard_registrations = []
    if not tracked or context is None:
        return 0
    reg_list = getattr(context, "registered_web_apis", None)
    if not isinstance(reg_list, list):
        return 0

    tracked_ids = {(route, id(handler)) for route, handler in tracked}
    removed = 0
    kept: list[Any] = []
    for entry in reg_list:
        if (
            isinstance(entry, (tuple, list))
            and len(entry) >= 2
            and (entry[0], id(entry[1])) in tracked_ids
        ):
            removed += 1
        else:
            kept.append(entry)
    if removed:
        reg_list[:] = kept
    return removed


def register_dashboard_routes(context: Any, router: AsmrWebRouter) -> list[str]:
    """Register EVERY REST + SSE route onto AstrBot's native ``context.register_web_api``."""
    register_api = getattr(context, "register_web_api", None)
    if not callable(register_api):
        return []

    unregister_dashboard_routes(context, router)
    registered: list[str] = []

    async def _dash_status() -> Any:
        return _to_dashboard_response(await router.handle_status(via_dashboard=True))

    async def _dash_config() -> Any:
        req = _active_astrbot_request()
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if method == "GET":
            return _to_dashboard_response(await router.handle_get_config())
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(await router.handle_update_config(body))

    async def _dash_presets() -> Any:
        return _to_dashboard_response(await router.handle_presets())

    async def _dash_search_catalog() -> Any:
        req = _active_astrbot_request()
        return _to_dashboard_response(
            await router.handle_search_catalog(_dashboard_request_query(req))
        )

    async def _dash_jobs() -> Any:
        req = _active_astrbot_request()
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if method == "GET":
            return _to_dashboard_response(
                await router.handle_list_jobs(
                    _dashboard_request_query(req),
                    api_prefix=f"/api/plug{PAGE_API_PREFIX}",
                )
            )
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_create_job(
                body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_job_detail(job_id: str) -> Any:
        req = _active_astrbot_request()
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if method == "DELETE":
            return _to_dashboard_response(
                await router.handle_delete_job(job_id, _dashboard_request_query(req))
            )
        return _to_dashboard_response(
            await router.handle_get_job(
                job_id, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_job_delete(job_id: str) -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_delete_job(
                job_id, _dashboard_request_query(req), body=body
            )
        )

    async def _dash_job_script(job_id: str) -> Any:
        return _to_dashboard_response(await router.handle_get_script(job_id))

    async def _dash_media_data(job_id: str, kind: str) -> Any:
        return _to_dashboard_response(await router.handle_media_data(job_id, kind))

    async def _dash_job_media_token(job_id: str, kind: str) -> Any:
        return _to_dashboard_response(
            await router.handle_job_media_token(job_id, kind, via_dashboard=True)
        )

    async def _dash_media_chunk(job_id: str, kind: str) -> Any:
        req = _active_astrbot_request()
        return _to_dashboard_response(
            await router.handle_media_chunk(job_id, kind, _dashboard_request_query(req))
        )

    async def _dash_delivery_targets() -> Any:
        return _to_dashboard_response(await router.handle_delivery_targets())

    async def _dash_asset_audio_token(asset_id: str) -> Any:
        return _to_dashboard_response(
            await router.handle_asset_audio_token(asset_id, via_dashboard=True)
        )

    async def _dash_logo_data() -> Any:
        return _to_dashboard_response(await router.handle_logo_data())

    async def _dash_webaudio_hrtf_js() -> Any:
        return _to_dashboard_response(
            await router.handle_static_file("webaudio-hrtf.js")
        )

    async def _dash_job_events(job_id: str) -> Any:
        await router.job_store.initialize()
        job = await router.job_store.get_job(job_id)
        if job is None:
            return _to_dashboard_response(
                ApiResult(
                    kind="json",
                    status=404,
                    body=err_envelope("JOB_NOT_FOUND", f"未找到任务: {job_id}"),
                )
            )
        try:
            queue = router.job_runner.subscribe_events(job_id)
        except SseLimitExceededError as exc:
            return _to_dashboard_response(
                ApiResult(
                    kind="json",
                    status=429,
                    body=err_envelope("SSE_LIMIT_EXCEEDED", str(exc)),
                )
            )
        try:
            from starlette.responses import StreamingResponse

            return StreamingResponse(
                router.iter_job_sse_chunks(job_id, pre_subscribed_queue=queue),
                media_type="text/event-stream",
                headers={
                    **_SECURITY_HEADERS,
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )
        except Exception:
            router.job_runner.unsubscribe_events(job_id, queue)
            return _to_dashboard_response(await router.handle_get_job(job_id))

    async def _dash_rerecord(job_id: str, idx: str) -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_rerecord_segment(
                job_id, idx, body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_cancel(job_id: str) -> Any:
        return _to_dashboard_response(await router.handle_cancel_job(job_id))

    async def _dash_deliver(job_id: str) -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(await router.handle_deliver_job(job_id, body))

    async def _dash_cover_regenerate(job_id: str) -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_regenerate_cover(
                job_id, body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_cover_upload(job_id: str) -> Any:
        req = _active_astrbot_request()
        hdrs = _dashboard_request_headers(req)
        ct = str(hdrs.get("Content-Type") or hdrs.get("content-type") or "").lower()
        if "multipart/form-data" in ct and req is not None:
            try:
                files_attr = getattr(req, "files", None)
                files = await files_attr if inspect.isawaitable(files_attr) else files_attr
                form_attr = getattr(req, "form", None)
                form = await form_attr if inspect.isawaitable(form_attr) else form_attr
                fobj = None
                if isinstance(files, Mapping):
                    fobj = files.get("file") or files.get("cover") or files.get("image")
                    if fobj is None and files:
                        fobj = next(iter(files.values()))
                if fobj is not None:
                    read_fn = getattr(fobj, "read", None)
                    raw_val = read_fn() if callable(read_fn) else b""
                    if inspect.isawaitable(raw_val):
                        raw_val = await raw_val
                    ad_flag = (
                        str((form or {}).get("auto_deliver") or "").strip().lower()
                        in ("1", "true", "yes", "on")
                        if isinstance(form, Mapping)
                        else False
                    )
                    return _to_dashboard_response(
                        await router.handle_upload_cover(
                            job_id,
                            raw_bytes=bytes(raw_val or b""),
                            auto_deliver=ad_flag,
                            api_prefix=f"/api/plug{PAGE_API_PREFIX}",
                        )
                    )
            except Exception:
                pass
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_upload_cover(
                job_id,
                body=body,
                api_prefix=f"/api/plug{PAGE_API_PREFIX}",
            )
        )

    async def _dash_media(job_id: str, kind: str) -> Any:
        req = _active_astrbot_request()
        hdrs = _dashboard_request_headers(req)
        query = _dashboard_request_query(req)
        method = str(getattr(req, "method", "GET") or "GET").upper()
        dl = str(query.get("download") or "").strip().lower() in ("1", "true", "yes")
        range_hdr = hdrs.get("Range") or hdrs.get("range") or ""
        return _to_dashboard_response(
            await router.handle_media(
                job_id,
                kind,
                range_header=range_hdr,
                download=dl,
                head_only=(method == "HEAD"),
            )
        )

    async def _dash_preview_soundscape() -> Any:
        req = _active_astrbot_request()
        method = str(getattr(req, "method", "POST") or "POST").upper()
        query = _dashboard_request_query(req)
        body = await _dashboard_request_json(req) if method == "POST" else None
        return _to_dashboard_response(
            await router.handle_preview_soundscape(body, query_params=query)
        )

    async def _dash_cep_status() -> Any:
        return _to_dashboard_response(await router.handle_cep_status())

    async def _dash_cep_image_routes() -> Any:
        req = _active_astrbot_request()
        return _to_dashboard_response(
            await router.handle_cep_image_routes(_dashboard_request_query(req))
        )

    async def _dash_assets() -> Any:
        req = _active_astrbot_request()
        return _to_dashboard_response(
            await router.handle_list_assets(
                _dashboard_request_query(req),
                api_prefix=f"/api/plug{PAGE_API_PREFIX}",
            )
        )

    async def _dash_asset_upload() -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_upload_asset(
                body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_asset_update(asset_id: str) -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_update_asset(
                asset_id, body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_asset_delete(asset_id: str) -> Any:
        return _to_dashboard_response(await router.handle_delete_asset(asset_id))

    async def _dash_asset_audio(asset_id: str) -> Any:
        req = _active_astrbot_request()
        hdrs = _dashboard_request_headers(req)
        query = _dashboard_request_query(req)
        method = str(getattr(req, "method", "GET") or "GET").upper()
        dl = str(query.get("download") or "").strip().lower() in ("1", "true", "yes")
        range_hdr = hdrs.get("Range") or hdrs.get("range") or ""
        return _to_dashboard_response(
            await router.handle_asset_audio(
                asset_id,
                query_params=query,
                range_header=range_hdr,
                download=dl,
                head_only=(method == "HEAD"),
            )
        )

    async def _dash_download_manifest() -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_download_manifest(
                body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_freesound_search() -> Any:
        req = _active_astrbot_request()
        return _to_dashboard_response(
            await router.handle_freesound_search(_dashboard_request_query(req))
        )

    async def _dash_freesound_cache() -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_freesound_cache(
                body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_generate_t2a() -> Any:
        req = _active_astrbot_request()
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(
            await router.handle_generate_t2a(
                body, api_prefix=f"/api/plug{PAGE_API_PREFIX}"
            )
        )

    async def _dash_recipes() -> Any:
        req = _active_astrbot_request()
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if method == "GET":
            return _to_dashboard_response(await router.handle_list_recipes())
        body = await _dashboard_request_json(req)
        return _to_dashboard_response(await router.handle_save_recipe(body))

    async def _dash_recipe_delete(recipe_id: str) -> Any:
        return _to_dashboard_response(await router.handle_delete_recipe(recipe_id))

    route_specs: tuple[tuple[str, Any, list[str], str], ...] = (
        ("/status", _dash_status, ["GET"], "陪伴ASMR 运行状态"),
        ("/config", _dash_config, ["GET", "POST", "PUT", "PATCH"], "陪伴ASMR 配置读写"),
        ("/presets", _dash_presets, ["GET"], "陪伴ASMR 精选场景预设"),
        ("/search-catalog", _dash_search_catalog, ["GET"], "陪伴ASMR SSOT 全局搜索目录"),
        ("/jobs", _dash_jobs, ["GET", "POST"], "陪伴ASMR 任务列表与创建"),
        ("/jobs/<job_id>", _dash_job_detail, ["GET", "DELETE"], "陪伴ASMR 任务详情与删除"),
        ("/jobs/<job_id>/delete", _dash_job_delete, ["POST"], "陪伴ASMR 任务删除 (Bridge POST)"),
        ("/jobs/<job_id>/script", _dash_job_script, ["GET"], "陪伴ASMR 双语脚本 JSON"),
        (
            "/jobs/<job_id>/media-data/<kind>",
            _dash_media_data,
            ["GET"],
            "陪伴ASMR 小媒体 Base64 JSON",
        ),
        (
            "/jobs/<job_id>/media-token/<kind>",
            _dash_job_media_token,
            ["POST"],
            "陪伴ASMR 远程流媒体令牌签发 (HTTP 206 Range)",
        ),
        (
            "/jobs/<job_id>/media-chunk/<kind>",
            _dash_media_chunk,
            ["GET"],
            "陪伴ASMR 分片 Base64 流媒体兜底",
        ),
        (
            "/delivery-targets",
            _dash_delivery_targets,
            ["GET"],
            "陪伴ASMR 推送目标会话候选列表",
        ),
        ("/jobs/<job_id>/events", _dash_job_events, ["GET"], "陪伴ASMR 实时进度 SSE"),
        (
            "/jobs/<job_id>/segments/<idx>/rerecord",
            _dash_rerecord,
            ["POST"],
            "陪伴ASMR 单句重录",
        ),
        ("/jobs/<job_id>/cancel", _dash_cancel, ["POST"], "陪伴ASMR 取消任务"),
        ("/jobs/<job_id>/deliver", _dash_deliver, ["POST"], "陪伴ASMR 推送成品至聊天"),
        (
            "/jobs/<job_id>/cover/regenerate",
            _dash_cover_regenerate,
            ["POST"],
            "陪伴ASMR 免重录封面重绘与重封装",
        ),
        (
            "/jobs/<job_id>/cover/upload",
            _dash_cover_upload,
            ["POST"],
            "陪伴ASMR 上传自定义封面并极速重封装",
        ),
        ("/jobs/<job_id>/media/<kind>", _dash_media, ["GET", "HEAD"], "陪伴ASMR 媒体流式播放/下载"),
        (
            "/preview/soundscape",
            _dash_preview_soundscape,
            ["GET", "POST"],
            "陪伴ASMR 实时声景试听 WAV/JSON",
        ),
        ("/logo-data", _dash_logo_data, ["GET"], "陪伴ASMR Logo Base64 JSON"),
        (
            "/webaudio-hrtf.js",
            _dash_webaudio_hrtf_js,
            ["GET"],
            "陪伴ASMR 实时 3D WebAudio HRTF 引擎脚本",
        ),
        ("/cep/status", _dash_cep_status, ["GET"], "陪伴ASMR CEP v2.5 联动状态"),
        (
            "/cep/image-routes",
            _dash_cep_image_routes,
            ["GET"],
            "陪伴ASMR CEP 脱敏生图线路列表",
        ),
        ("/assets", _dash_assets, ["GET"], "陪伴ASMR 声源与触发音素材库列表"),
        ("/assets/upload", _dash_asset_upload, ["POST"], "陪伴ASMR 自定义素材上传"),
        (
            "/assets/download-manifest",
            _dash_download_manifest,
            ["POST"],
            "陪伴ASMR 一键下载 CC0/SOFA 清单素材",
        ),
        (
            "/assets/freesound/search",
            _dash_freesound_search,
            ["GET"],
            "陪伴ASMR Freesound CC0 在线搜索",
        ),
        (
            "/assets/freesound/cache",
            _dash_freesound_cache,
            ["POST"],
            "陪伴ASMR Freesound CC0 预览缓存",
        ),
        ("/assets/generate-t2a", _dash_generate_t2a, ["POST"], "陪伴ASMR AI 声景现做"),
        ("/assets/<asset_id>/update", _dash_asset_update, ["POST"], "陪伴ASMR 素材元信息更新"),
        ("/assets/<asset_id>", _dash_asset_delete, ["DELETE"], "陪伴ASMR 素材删除"),
        (
            "/assets/<asset_id>/delete",
            _dash_asset_delete,
            ["POST"],
            "陪伴ASMR 素材删除 (Bridge POST)",
        ),
        (
            "/assets/<asset_id>/audio",
            _dash_asset_audio,
            ["GET", "HEAD"],
            "陪伴ASMR 素材音频流/JSON 试听",
        ),
        (
            "/assets/<asset_id>/audio-token",
            _dash_asset_audio_token,
            ["POST"],
            "陪伴ASMR 素材远程流媒体令牌签发",
        ),
        ("/recipes", _dash_recipes, ["GET", "POST"], "陪伴ASMR 用户自定义配方列表与保存"),
        (
            "/recipes/<recipe_id>/delete",
            _dash_recipe_delete,
            ["POST"],
            "陪伴ASMR 删除自定义配方 (Bridge POST)",
        ),
        ("/recipes/<recipe_id>", _dash_recipe_delete, ["DELETE"], "陪伴ASMR 删除自定义配方"),
    )

    for prefix in (PAGE_API_PREFIX, ALT_API_PREFIX):
        for suffix, handler, methods, desc in route_specs:
            full_route = f"{prefix}{suffix}"
            register_api(full_route, handler, list(methods), desc)
            router._dashboard_registrations.append((full_route, handler))
            registered.append(full_route)

    return registered


__all__ = [
    "ALT_API_PREFIX",
    "ApiResult",
    "AsmrWebRouter",
    "AsmrWebServer",
    "DEFAULT_WEB_PORT",
    "MAX_MEDIA_DATA_BYTES",
    "MEDIA_CONTENT_TYPES",
    "MEDIA_STREAM_CHUNK_BYTES",
    "PAGE_API_PREFIX",
    "SIGNED_MEDIA_TTL_SEC",
    "err_envelope",
    "format_sse_message",
    "iter_file_range_chunks",
    "ok_envelope",
    "parse_byte_range",
    "register_dashboard_routes",
    "unregister_dashboard_routes",
]
