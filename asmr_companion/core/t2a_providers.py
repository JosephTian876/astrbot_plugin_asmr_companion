"""Pluggable async AI Text-to-Audio (T2A) & Freesound CC0 API v2 clients.

Features:
- Content-addressable SHA-256 disk cache (`ai_cache/{sha256}.{ext}` + `.json`)
  so repeated prompts cost $0 and 0ms network latency.
- Pluggable T2A backends with full configurable `base_url` and `auth_header_mode`
  (supporting both official endpoints and Mainland China API relays like 302.ai):
  1. `stability`      — Stability AI `stable-audio-2.5` (multipart/form-data)
  2. `elevenlabs`     — ElevenLabs Sound Effects v2 (`loop: true`, `xi-api-key` or relay `Bearer`)
  3. `elevenlabs_302` — 302.ai / Bearer relay preset for ElevenLabs Sound Effects
  4. `fal`            — fal.ai (`fal-ai/elevenlabs/sound-effects/v2`, `mmaudio-v2`, `stable-audio`)
  5. `custom_http`    — Generic OpenAI-compatible / self-hosted HTTP T2A bridge
                        (MOSS-SoundEffect-v2.0, Stable Audio Open Small, ComfyUI, relays)
- Graceful HTTP 400/403/422 safety/moderation refusal detection with zero API key
  leakage so callers can fall back seamlessly to Tier-1 local/CC0 assets.
- Optional BYO-Key Freesound API v2 CC0 client (`filter=license:"Creative Commons 0"`,
  192 kbps `preview-hq-ogg`, zero OAuth2 required) with strict HTTPS SSRF guards.

Pure domain module: zero AstrBot imports, zero logging/print, zero blocking I/O
inside `async def` (all disk and DNS ops delegated via `asyncio.to_thread`).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import aiohttp

from .job_store import write_bytes_atomic_sync, write_json_atomic_sync

SUPPORTED_T2A_PROVIDERS: tuple[str, ...] = (
    "stability",
    "stable_audio_302",
    "elevenlabs",
    "elevenlabs_302",
    "fal",
    "custom_http",
)

AUTH_HEADER_MODES: tuple[str, ...] = (
    "auto",
    "xi-api-key",
    "bearer",
    "fal_key",
    "x-api-key",
    "none",
)

DEFAULT_BASE_URLS: dict[str, str] = {
    "stability": "https://api.stability.ai",
    "stable_audio_302": "https://api.302.ai/302/submit/stable-audio",
    "elevenlabs": "https://api.elevenlabs.io",
    "elevenlabs_302": "https://api.302.ai/elevenlabs/sound-generation",
    "fal": "https://fal.run",
    "custom_http": "",
}

DEFAULT_MODEL_IDS: dict[str, str] = {
    "stability": "stable-audio-2.5",
    "stable_audio_302": "stable-audio",
    "elevenlabs": "eleven_text_to_sound_v2",
    "elevenlabs_302": "eleven_text_to_sound_v2",
    "fal": "fal-ai/elevenlabs/sound-effects/v2",
    "custom_http": "moss-soundeffect-v2",
}

DEFAULT_FREESOUND_BASE_URL = "https://freesound.org/apiv2"
DEFAULT_MAX_AUDIO_BYTES = 50 * 1024 * 1024  # 50 MiB

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)
_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

_SAFETY_KEYWORDS: tuple[str, ...] = (
    "safety",
    "moderation",
    "content_policy",
    "content policy",
    "policy violation",
    "nsfw",
    "inappropriate",
    "flagged",
    "blocked",
    "refused",
    "prohibited",
    "sensitive",
    "violates",
    "harmful",
    "sexual",
    "explicit",
    "filtered",
    "审核",
    "违规",
    "敏感",
    "拦截",
)

_KNOWN_AUDIO_EXTS: dict[str, str] = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "m4a",
}

_AUTH_SECRET_RE = re.compile(
    r"(?:Bearer|Key|Token|xi-api-key|x-api-key)\s+[A-Za-z0-9_\-\.=:/+]{6,}",
    re.IGNORECASE,
)


_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_SENSITIVE_REDIRECT_HEADERS: frozenset[str] = frozenset(
    {"authorization", "xi-api-key", "x-api-key", "cookie", "proxy-authorization"}
)


_TUN_FAKE_IP_NETWORK = ipaddress.IPv4Network("198.18.0.0/15")


def _is_non_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        (not ip_obj.is_global)
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _is_tun_fake_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for RFC 2544 (198.18.0.0/15) used by Clash/Mihomo TUN Fake-IP DNS."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _TUN_FAKE_IP_NETWORK


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse canonical IPv4/IPv6 literals as well as shorthand IPv4 forms (e.g. 127.1)."""
    raw = host.split("%", 1)[0] if ":" in host else host
    try:
        return ipaddress.ip_address(raw)
    except ValueError:
        pass
    if ":" not in raw:
        try:
            return ipaddress.IPv4Address(socket.inet_aton(raw))
        except OSError:
            pass
    return None


def _normalize_http_proxy_url(raw: str) -> str | None:
    """Normalize an HTTP/HTTPS proxy URL supported by aiohttp, or return None."""
    candidate = str(raw or "").strip()
    if not candidate or any(c.isspace() or ord(c) < 32 for c in candidate):
        return None
    if "://" not in candidate:
        candidate = f"http://{candidate}"
    parsed = urlparse(candidate)
    try:
        _ = parsed.port
    except ValueError:
        return None
    if (parsed.scheme or "").lower() not in ("http", "https") or not parsed.hostname:
        return None
    return candidate


def _resolve_outbound_proxy_url(scheme: str, host: str) -> str | None:
    """Resolve the outbound HTTP/HTTPS proxy URL for (scheme, host), or None.

    Checks `urllib.request.proxy_bypass(host)` / `NO_PROXY`, then environment
    proxies, and falls back to Windows `urllib.request.getproxies_registry()`
    when `scheme` is not present in env proxies (even if `no_proxy` is set in
    env, which otherwise causes stdlib `getproxies()` to skip the registry).
    """
    clean_scheme = str(scheme or "").strip().lower()
    clean_host = str(host or "").strip().lower().rstrip(".")
    if clean_scheme not in ("http", "https") or not clean_host:
        return None

    try:
        if urllib.request.proxy_bypass(clean_host):
            return None
    except Exception:
        return None

    no_proxy_raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if no_proxy_raw.strip():
        try:
            if urllib.request.proxy_bypass_environment(clean_host, {"no": no_proxy_raw}):
                return None
        except Exception:
            return None

    try:
        env_proxies = urllib.request.getproxies_environment()
    except Exception:
        env_proxies = {}

    if isinstance(env_proxies, dict):
        env_raw = env_proxies.get(clean_scheme) or env_proxies.get("all")
        if env_raw:
            return _normalize_http_proxy_url(str(env_raw))

    get_reg_proxies = getattr(urllib.request, "getproxies_registry", None)
    if callable(get_reg_proxies):
        bypass_reg = getattr(urllib.request, "proxy_bypass_registry", None)
        if callable(bypass_reg):
            try:
                if bypass_reg(clean_host):
                    return None
            except Exception:
                return None
        try:
            reg_proxies = get_reg_proxies()
        except Exception:
            reg_proxies = {}
        if isinstance(reg_proxies, dict):
            reg_raw = reg_proxies.get(clean_scheme) or reg_proxies.get("http")
            if reg_raw:
                return _normalize_http_proxy_url(str(reg_raw))

    return None


def _proxy_kwargs_for_url(url: str) -> dict[str, Any]:
    """Return aiohttp `proxy` kwargs when an outbound proxy applies to `url`."""
    parsed = urlparse(url)
    proxy_url = _resolve_outbound_proxy_url(parsed.scheme or "", parsed.hostname or "")
    return {"proxy": proxy_url} if proxy_url else {}


def _has_outbound_proxy_for_host(scheme: str, host: str) -> bool:
    """Return True when outbound requests to (scheme, host) route via an HTTP/HTTPS proxy."""
    return bool(_resolve_outbound_proxy_url(scheme, host))


def _resolve_host_ips_sync(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0] not in ips:
            ips.append(str(sockaddr[0]))
    return ips


def validate_external_url_sync(
    url: str,
    *,
    allow_http: bool = False,
    allow_private_hosts: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    check_dns: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> str:
    """Validate an external URL against scheme, SSRF, and optional host allowlist."""
    clean = str(url or "").strip()
    if not clean or any(c in clean for c in ("\x00", "\r", "\n")):
        raise ValueError("URL 不能为空或包含非法控制字符")

    parsed = urlparse(clean)
    scheme = (parsed.scheme or "").lower()
    if scheme != "https" and not (allow_http and scheme == "http"):
        raise ValueError(f"仅允许 HTTPS URL，拒绝协议: {scheme or '<empty>'!r}")
    if parsed.username or parsed.password:
        raise ValueError("拒绝包含内嵌凭据 (user:pass@) 的 URL")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL 缺少有效主机名")

    if allowed_hosts is not None:
        normalized_allow = {h.strip().lower().rstrip(".") for h in allowed_hosts if h.strip()}
        if host not in normalized_allow and not any(
            host.endswith(f".{allowed}") for allowed in normalized_allow
        ):
            raise ValueError(f"主机 {host!r} 不在允许的安全白名单中")

    if not allow_private_hosts:
        if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_HOST_SUFFIXES):
            raise ValueError(f"SSRF 防护拦截：拒绝访问本机/内网主机 {host!r}")

        ip_literal = _parse_ip_literal(host)
        if ip_literal is not None:
            if _is_non_public_ip(ip_literal):
                raise ValueError(f"SSRF 防护拦截：拒绝访问私有/回环地址 {host!r}")
        else:
            if (
                "." not in host
                or host.startswith(".")
                or ".." in host
                or "%" in host
                or ":" in host
            ):
                raise ValueError(f"SSRF 防护拦截：拒绝访问非公网 FQDN 主机 {host!r}")

            # When aiohttp(trust_env=True) uses an outbound HTTP proxy for (scheme, host),
            # the domain name is sent to the proxy for remote DNS resolution; local
            # socket.getaddrinfo() is unused and may return GFW-poisoned non-global IPs
            # (e.g. Teredo 2001::/32). Unconditional URL/IP/FQDN/allowlist guards above
            # remain strictly enforced.
            if check_dns and not _has_outbound_proxy_for_host(scheme, host):
                resolver = dns_resolver or _resolve_host_ips_sync
                try:
                    resolved_ips = resolver(host)
                except OSError as exc:
                    raise ValueError(
                        f"SSRF 防护拦截：域名 {host!r} DNS 解析失败，拒绝继续访问"
                    ) from exc
                if not resolved_ips:
                    raise ValueError(
                        f"SSRF 防护拦截：域名 {host!r} 未解析出任何公网 IP 地址"
                    )
                for ip_str in resolved_ips:
                    try:
                        ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
                    except ValueError as exc:
                        raise ValueError(
                            f"SSRF 防护拦截：域名 {host!r} 返回无法解析的 IP {ip_str!r}"
                        ) from exc
                    if _is_non_public_ip(ip_obj) and not _is_tun_fake_ip(ip_obj):
                        raise ValueError(
                            f"SSRF 防护拦截：域名 {host!r} 解析至私有/非公网地址 {ip_str!r}"
                        )

    return clean


async def validate_external_url(
    url: str,
    *,
    allow_http: bool = False,
    allow_private_hosts: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    check_dns: bool = True,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> str:
    """Async wrapper for SSRF URL validation (runs DNS check in worker thread)."""
    return await asyncio.to_thread(
        validate_external_url_sync,
        url,
        allow_http=allow_http,
        allow_private_hosts=allow_private_hosts,
        allowed_hosts=allowed_hosts,
        check_dns=check_dns,
        dns_resolver=dns_resolver,
    )


async def safe_http_get_bytes(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    timeout_sec: float = 60.0,
    max_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
    allow_http: bool = False,
    allow_private_hosts: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    redirect_allowed_hosts: frozenset[str] | None = None,
    check_dns: bool = True,
    dns_resolver: Callable[[str], list[str]] | None = None,
    allow_redirects: bool = True,
    max_redirects: int = 5,
) -> tuple[int, bytes, str, str]:
    """Perform an SSRF-safe GET with manual hop-by-hop redirect validation.

    Every hop (initial URL and every ``Location`` redirect target) is checked
    with ``validate_external_url()`` BEFORE connecting, and sensitive auth
    headers are stripped whenever the origin changes across redirects.
    """
    current_url = str(url or "").strip()
    req_headers = dict(headers or {})
    req_params = dict(params) if params else None
    timeout = aiohttp.ClientTimeout(total=max(5.0, float(timeout_sec)))

    for hop in range(max(0, int(max_redirects)) + 1):
        hop_hosts = allowed_hosts if hop == 0 else (
            redirect_allowed_hosts if redirect_allowed_hosts is not None else allowed_hosts
        )
        safe_url = await validate_external_url(
            current_url,
            allow_http=allow_http,
            allow_private_hosts=allow_private_hosts,
            allowed_hosts=hop_hosts,
            check_dns=check_dns,
            dns_resolver=dns_resolver,
        )
        get_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "allow_redirects": False,
        }
        if req_headers:
            get_kwargs["headers"] = req_headers
        if req_params:
            get_kwargs["params"] = req_params
        get_kwargs.update(_proxy_kwargs_for_url(safe_url))

        async with session.get(safe_url, **get_kwargs) as resp:
            if resp.status in _REDIRECT_STATUSES:
                if not allow_redirects:
                    raise ValueError(
                        f"SSRF 防护拦截：此接口禁止 HTTP {resp.status} 重定向"
                    )
                if hop >= max_redirects:
                    raise ValueError(
                        f"HTTP 重定向次数超过安全上限 ({max_redirects} 次)"
                    )
                location = str(
                    resp.headers.get("Location") or resp.headers.get("location") or ""
                ).strip()
                if not location:
                    raise ValueError(f"HTTP {resp.status} 重定向响应缺少 Location 头")
                next_url = urljoin(safe_url, location)
                prev_parsed = urlparse(safe_url)
                next_parsed = urlparse(next_url)
                if (prev_parsed.scheme.lower(), prev_parsed.netloc.lower()) != (
                    next_parsed.scheme.lower(),
                    next_parsed.netloc.lower(),
                ):
                    req_headers = {
                        k: v
                        for k, v in req_headers.items()
                        if k.lower() not in _SENSITIVE_REDIRECT_HEADERS
                    }
                current_url = next_url
                req_params = None
                continue

            content_len = resp.headers.get("Content-Length")
            if content_len:
                try:
                    if int(content_len) > max_bytes:
                        raise ValueError(
                            f"远程音频体积超限 ({int(content_len)} > {max_bytes} bytes)"
                        )
                except ValueError as exc:
                    if "超限" in str(exc):
                        raise

            body = await _read_response_bounded(resp, max_bytes)
            ct = resp.headers.get("Content-Type", "")
            return resp.status, body, ct, safe_url

    raise ValueError(f"HTTP 重定向次数超过安全上限 ({max_redirects} 次)")


def redact_secrets(text: str, *secrets: str) -> str:
    """Remove any API keys or auth tokens from error messages and diagnostics."""
    cleaned = str(text or "")
    for secret in secrets:
        tok = str(secret or "").strip()
        if tok and len(tok) >= 4:
            cleaned = cleaned.replace(tok, "[REDACTED]")
    cleaned = _AUTH_SECRET_RE.sub("[REDACTED_AUTH]", cleaned)
    return cleaned


def detect_audio_extension(
    data: bytes,
    content_type: str = "",
    fallback_ext: str = "mp3",
) -> str:
    """Identify audio file extension from magic bytes, then Content-Type."""
    head = data[:16]
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:3] == b"ID3" or (
        len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0
    ):
        return "mp3"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "m4a"

    ct = str(content_type or "").split(";", 1)[0].strip().lower()
    if ct in _KNOWN_AUDIO_EXTS:
        return _KNOWN_AUDIO_EXTS[ct]
    return str(fallback_ext or "mp3").lower().lstrip(".") or "mp3"


def is_valid_audio_payload(data: bytes) -> bool:
    """Verify bytes begin with a recognized audio container magic header."""
    if not data or len(data) < 12:
        return False
    head = data[:16]
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return True
    if head[:4] in (b"fLaC", b"OggS"):
        return True
    if head[:3] == b"ID3":
        return True
    if head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return True
    if head[4:8] == b"ftyp":
        return True
    return False


def _is_safety_refusal(status: int, body_text: str) -> bool:
    if status == 451:
        return True
    lowered = str(body_text or "").lower()
    if status in (400, 403, 422):
        if any(kw in lowered for kw in _SAFETY_KEYWORDS):
            return True
        if status == 403 and not any(
            k in lowered for k in ("invalid api key", "unauthorized", "quota", "balance", "credit")
        ):
            return True
    return False


def _extract_error_snippet(body_bytes: bytes, api_key: str) -> str:
    raw = body_bytes[:800].decode("utf-8", errors="replace").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            detail = parsed.get("detail") or parsed.get("error") or parsed.get("message")
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("status") or json.dumps(
                    detail, ensure_ascii=False
                )
            elif isinstance(detail, list):
                detail = "; ".join(str(x) for x in detail[:3])
            if detail:
                return redact_secrets(str(detail)[:300], api_key)
    except Exception:
        pass
    return redact_secrets(raw[:300], api_key)


def _read_cache_entry_sync(
    cache_dir: Path,
    cache_key: str,
) -> tuple[Path, dict[str, Any]] | None:
    meta_path = cache_dir / f"{cache_key}.json"
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None
        ext = str(meta.get("audio_format") or "").strip().lower().lstrip(".")
        if not ext:
            return None
        audio_path = cache_dir / f"{cache_key}.{ext}"
        if not audio_path.is_file() or audio_path.stat().st_size <= 0:
            return None
        return audio_path, meta
    except Exception:
        return None


def _write_cache_entry_sync(
    cache_dir: Path,
    cache_key: str,
    audio_bytes: bytes,
    ext: str,
    meta: dict[str, Any],
) -> tuple[str, int]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    audio_path = cache_dir / f"{cache_key}.{ext}"
    meta_path = cache_dir / f"{cache_key}.json"
    write_bytes_atomic_sync(audio_path, audio_bytes)
    record = dict(meta)
    record["cache_key"] = cache_key
    record["audio_format"] = ext
    record["file_size_bytes"] = len(audio_bytes)
    record["cached_at"] = time.time()
    write_json_atomic_sync(meta_path, record)
    return str(audio_path), len(audio_bytes)


def _read_freesound_cache_sync(cache_dir: Path, clip_id: int) -> tuple[Path, dict[str, Any]] | None:
    meta_path = cache_dir / f"fs_{int(clip_id)}.json"
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None
        ext = str(meta.get("audio_format") or "ogg").strip().lower().lstrip(".")
        audio_path = cache_dir / f"fs_{int(clip_id)}.{ext}"
        if not audio_path.is_file() or audio_path.stat().st_size <= 0:
            return None
        return audio_path, meta
    except Exception:
        return None


def _write_freesound_cache_sync(
    cache_dir: Path,
    clip_id: int,
    audio_bytes: bytes,
    ext: str,
    meta: dict[str, Any],
) -> tuple[str, int]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    audio_path = cache_dir / f"fs_{int(clip_id)}.{ext}"
    meta_path = cache_dir / f"fs_{int(clip_id)}.json"
    write_bytes_atomic_sync(audio_path, audio_bytes)
    record = dict(meta)
    record["audio_format"] = ext
    record["file_size_bytes"] = len(audio_bytes)
    record["cached_at"] = time.time()
    write_json_atomic_sync(meta_path, record)
    return str(audio_path), len(audio_bytes)


async def _read_response_bounded(resp: aiohttp.ClientResponse, max_bytes: int) -> bytes:
    """Read an aiohttp response body incrementally with a hard byte ceiling."""
    content_length = resp.headers.get("Content-Length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                raise ValueError(
                    f"远程音频体积超限 ({int(content_length)} > {max_bytes} bytes)"
                )
        except ValueError as exc:
            if "超限" in str(exc):
                raise

    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.content.iter_chunked(65536):
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"远程音频流体积超限 (> {max_bytes} bytes)")
        chunks.append(chunk)
    return b"".join(chunks)


@dataclass(slots=True)
class T2AConfig:
    """Configuration for the pluggable async Text-to-Audio provider client."""

    provider: str = "elevenlabs"
    api_key: str = ""
    base_url: str = ""
    model_id: str = ""
    auth_header_mode: str = "auto"
    output_format: str = "mp3"
    sample_rate: int = 44100
    timeout_sec: float = 60.0
    max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES
    allow_private_base_url: bool = False
    extra_headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.provider = str(self.provider or "elevenlabs").strip().lower()
        if self.provider not in SUPPORTED_T2A_PROVIDERS:
            raise ValueError(
                f"t2a_provider must be one of {SUPPORTED_T2A_PROVIDERS}, got {self.provider!r}"
            )
        self.api_key = str(self.api_key or "").strip()
        self.base_url = str(self.base_url or DEFAULT_BASE_URLS[self.provider]).strip()
        self.model_id = str(self.model_id or DEFAULT_MODEL_IDS[self.provider]).strip()
        self.auth_header_mode = str(self.auth_header_mode or "auto").strip().lower()
        if self.auth_header_mode not in AUTH_HEADER_MODES:
            raise ValueError(
                f"auth_header_mode must be one of {AUTH_HEADER_MODES}, got {self.auth_header_mode!r}"
            )
        self.output_format = str(self.output_format or "mp3").strip().lower().lstrip(".") or "mp3"
        self.sample_rate = max(16000, min(96000, int(self.sample_rate)))
        self.timeout_sec = max(5.0, min(300.0, float(self.timeout_sec)))
        self.max_audio_bytes = max(1024, int(self.max_audio_bytes))
        self.allow_private_base_url = bool(self.allow_private_base_url)
        if not isinstance(self.extra_headers, dict):
            self.extra_headers = {}

    def resolve_auth_mode(self, endpoint_url: str) -> str:
        """Resolve effective HTTP auth header strategy for official vs relay hosts."""
        if self.auth_header_mode != "auto":
            return self.auth_header_mode

        host = (urlparse(endpoint_url).hostname or "").strip().lower()
        if self.provider in ("elevenlabs_302", "stable_audio_302"):
            return "bearer"
        if self.provider == "elevenlabs":
            if host == "api.elevenlabs.io" or host.endswith(".elevenlabs.io"):
                return "xi-api-key"
            return "bearer"
        if self.provider == "fal":
            if host == "fal.run" or host.endswith(".fal.run") or host.endswith(".fal.ai"):
                return "fal_key"
            return "bearer"
        if self.provider == "stability":
            return "bearer"
        return "bearer" if self.api_key else "none"

    def build_auth_headers(self, endpoint_url: str) -> dict[str, str]:
        """Build secret auth headers plus user extra_headers cleanly."""
        headers: dict[str, str] = {
            str(k): str(v) for k, v in self.extra_headers.items() if str(k).strip()
        }
        mode = self.resolve_auth_mode(endpoint_url)
        if not self.api_key or mode == "none":
            return headers
        if mode == "xi-api-key":
            headers["xi-api-key"] = self.api_key
        elif mode == "x-api-key":
            headers["x-api-key"] = self.api_key
        elif mode == "fal_key":
            headers["Authorization"] = f"Key {self.api_key}"
        elif mode == "bearer":
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers


@dataclass(slots=True)
class T2AResult:
    """Normalized outcome of an AI Text-to-Audio generation or cache lookup."""

    ok: bool
    provider: str
    cache_key: str
    audio_path: str = ""
    audio_format: str = ""
    file_size_bytes: int = 0
    cache_hit: bool = False
    refused_by_safety_filter: bool = False
    http_status: int | None = None
    error: str = ""
    fallback_recommended: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "cache_key": self.cache_key,
            "audio_path": self.audio_path,
            "audio_format": self.audio_format,
            "file_size_bytes": self.file_size_bytes,
            "cache_hit": self.cache_hit,
            "refused_by_safety_filter": self.refused_by_safety_filter,
            "http_status": self.http_status,
            "error": self.error,
            "fallback_recommended": self.fallback_recommended,
            "metadata": dict(self.metadata),
        }


def compute_t2a_cache_key(
    *,
    provider: str,
    model_id: str,
    prompt: str,
    duration_sec: float,
    loop: bool,
    prompt_influence: float = 0.45,
    output_format: str = "mp3",
) -> str:
    """Compute deterministic SHA-256 cache key for T2A prompts."""
    canonical = "|".join(
        [
            "t2a_v2",
            str(provider).strip().lower(),
            str(model_id).strip().lower(),
            " ".join(str(prompt or "").strip().split()),
            f"{float(duration_sec):.2f}",
            "1" if loop else "0",
            f"{float(prompt_influence):.3f}",
            str(output_format or "mp3").strip().lower(),
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PluggableT2AClient:
    """Async pluggable AI Text-to-Audio client with SHA-256 disk cache."""

    def __init__(
        self,
        config: T2AConfig,
        cache_dir: str | Path,
        *,
        session: aiohttp.ClientSession | None = None,
        check_dns: bool = True,
        dns_resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.config = config
        self.cache_dir = Path(cache_dir)
        self._external_session = session
        self._check_dns = bool(check_dns)
        self._dns_resolver = dns_resolver

    def _resolve_endpoint(self) -> str:
        base = self.config.base_url.rstrip("/")
        if not base:
            raise ValueError(f"T2A provider {self.config.provider!r} 缺少 base_url 配置")

        prov = self.config.provider
        if prov == "stability":
            if "/text-to-audio" in base:
                return base
            return f"{base}/v2beta/audio/stable-audio-2/text-to-audio"
        if prov == "stable_audio_302":
            if "/submit/stable-audio" in base:
                return base
            return f"{base}/302/submit/stable-audio"
        if prov == "elevenlabs":
            if "/sound-generation" in base:
                return base
            return f"{base}/v1/sound-generation"
        if prov == "elevenlabs_302":
            if "/sound-generation" in base:
                return base
            return f"{base}/elevenlabs/sound-generation"
        if prov == "fal":
            model = self.config.model_id.strip("/")
            if model and base.endswith(model):
                return base
            return f"{base}/{model}" if model else base
        # custom_http uses base_url directly
        return base

    async def _download_remote_audio_url(
        self,
        session: aiohttp.ClientSession,
        audio_url: str,
    ) -> tuple[bytes, str]:
        status, data, ct, _final_url = await safe_http_get_bytes(
            session,
            audio_url,
            timeout_sec=self.config.timeout_sec,
            max_bytes=self.config.max_audio_bytes,
            allow_http=False,
            allow_private_hosts=False,
            check_dns=self._check_dns,
            dns_resolver=self._dns_resolver,
            allow_redirects=True,
            max_redirects=5,
        )
        if status >= 400:
            raise RuntimeError(
                f"下载生成音频失败 (HTTP {status}): "
                f"{_extract_error_snippet(data[:65536], self.config.api_key)}"
            )
        return data, ct

    async def _call_stability(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        prompt: str,
        duration_sec: float,
    ) -> tuple[int, bytes, str]:
        clamped_dur = max(1.0, min(190.0, float(duration_sec)))
        out_fmt = self.config.output_format if self.config.output_format in ("mp3", "wav") else "mp3"
        form = aiohttp.FormData()
        form.add_field("prompt", prompt)
        form.add_field("duration", f"{clamped_dur:.2f}")
        form.add_field("output_format", out_fmt)
        if self.config.model_id:
            form.add_field("model", self.config.model_id)

        headers = self.config.build_auth_headers(endpoint)
        headers.setdefault("Accept", "audio/*")
        timeout = aiohttp.ClientTimeout(total=self.config.timeout_sec)
        async with session.post(
            endpoint,
            data=form,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            **_proxy_kwargs_for_url(endpoint),
        ) as resp:
            if resp.status in _REDIRECT_STATUSES:
                raise ValueError(
                    f"SSRF 防护拦截：已拒绝鉴权接口 HTTP {resp.status} 重定向"
                )
            data = await _read_response_bounded(resp, self.config.max_audio_bytes)
            return resp.status, data, resp.headers.get("Content-Type", "")

    async def _call_elevenlabs(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        prompt: str,
        duration_sec: float,
        loop: bool,
        prompt_influence: float,
    ) -> tuple[int, bytes, str]:
        clamped_dur = max(0.5, min(30.0, float(duration_sec)))
        payload: dict[str, Any] = {
            "text": prompt,
            "duration_seconds": round(clamped_dur, 2),
            "prompt_influence": max(0.0, min(1.0, float(prompt_influence))),
        }
        model_id = self.config.model_id or "eleven_text_to_sound_v2"
        payload["model_id"] = model_id
        payload["loop"] = bool(loop) if "v2" in model_id.lower() else False

        headers = self.config.build_auth_headers(endpoint)
        headers.setdefault("Content-Type", "application/json")
        headers.setdefault("Accept", "audio/mpeg")
        timeout = aiohttp.ClientTimeout(total=self.config.timeout_sec)
        async with session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            **_proxy_kwargs_for_url(endpoint),
        ) as resp:
            if resp.status in _REDIRECT_STATUSES:
                raise ValueError(
                    f"SSRF 防护拦截：已拒绝鉴权接口 HTTP {resp.status} 重定向"
                )
            data = await _read_response_bounded(resp, self.config.max_audio_bytes)
            return resp.status, data, resp.headers.get("Content-Type", "")

    async def _call_stable_audio_302(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        prompt: str,
        duration_sec: float,
    ) -> tuple[int, bytes, str]:
        seconds_total = round(max(1.0, min(47.0, float(duration_sec))), 2)
        payload: dict[str, Any] = {
            "prompt": prompt,
            "seconds_total": seconds_total,
            "steps": 100,
            "sync_mode": True,
        }
        headers = self.config.build_auth_headers(endpoint)
        headers.setdefault("Content-Type", "application/json")
        timeout = aiohttp.ClientTimeout(total=self.config.timeout_sec)
        async with session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            **_proxy_kwargs_for_url(endpoint),
        ) as resp:
            if resp.status in _REDIRECT_STATUSES:
                raise ValueError(
                    f"SSRF 防护拦截：已拒绝鉴权接口 HTTP {resp.status} 重定向"
                )
            body = await _read_response_bounded(resp, self.config.max_audio_bytes)
            ct = resp.headers.get("Content-Type", "")
            if resp.status >= 400:
                return resp.status, body, ct
            if ct.lower().startswith("audio/") or is_valid_audio_payload(body):
                return resp.status, body, ct

        parsed = json.loads(body.decode("utf-8"))
        audio_url = _extract_audio_url_from_json(parsed)
        if audio_url:
            if audio_url.lower().startswith("data:"):
                raw_bytes, data_ct = _decode_data_audio_url(
                    audio_url, max_bytes=self.config.max_audio_bytes
                )
                return 200, raw_bytes, data_ct
            audio_bytes, audio_ct = await self._download_remote_audio_url(session, audio_url)
            return 200, audio_bytes, audio_ct
        b64_payload = _extract_audio_b64_from_json(parsed)
        if b64_payload:
            return 200, base64.b64decode(b64_payload), str(parsed.get("content_type") or "")
        raise ValueError("stable_audio_302 响应中未找到有效音频数据或链接")

    async def _call_fal(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        prompt: str,
        duration_sec: float,
        loop: bool,
        prompt_influence: float,
    ) -> tuple[int, bytes, str]:
        model_lower = self.config.model_id.lower()
        if "elevenlabs" in model_lower:
            payload: dict[str, Any] = {
                "text": prompt,
                "duration_seconds": round(max(0.5, min(30.0, float(duration_sec))), 2),
                "prompt_influence": max(0.0, min(1.0, float(prompt_influence))),
                "loop": bool(loop),
            }
        else:
            payload = {
                "prompt": prompt,
                "duration": round(max(1.0, min(60.0, float(duration_sec))), 2),
            }

        headers = self.config.build_auth_headers(endpoint)
        headers.setdefault("Content-Type", "application/json")
        timeout = aiohttp.ClientTimeout(total=self.config.timeout_sec)
        async with session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            **_proxy_kwargs_for_url(endpoint),
        ) as resp:
            if resp.status in _REDIRECT_STATUSES:
                raise ValueError(
                    f"SSRF 防护拦截：已拒绝鉴权接口 HTTP {resp.status} 重定向"
                )
            body = await _read_response_bounded(resp, self.config.max_audio_bytes)
            ct = resp.headers.get("Content-Type", "")
            if resp.status >= 400:
                return resp.status, body, ct
            if is_valid_audio_payload(body):
                return resp.status, body, ct

        parsed = json.loads(body.decode("utf-8"))
        audio_url = _extract_audio_url_from_json(parsed)
        if not audio_url:
            raise ValueError("fal.ai 响应中未找到音频 URL")
        audio_bytes, audio_ct = await self._download_remote_audio_url(session, audio_url)
        return 200, audio_bytes, audio_ct

    async def _call_custom_http(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        prompt: str,
        duration_sec: float,
        loop: bool,
    ) -> tuple[int, bytes, str]:
        payload: dict[str, Any] = {
            "prompt": prompt,
            "duration_sec": round(max(0.5, min(300.0, float(duration_sec))), 2),
            "loop": bool(loop),
            "model": self.config.model_id,
            "sample_rate": self.config.sample_rate,
        }
        headers = self.config.build_auth_headers(endpoint)
        headers.setdefault("Content-Type", "application/json")
        timeout = aiohttp.ClientTimeout(total=self.config.timeout_sec)
        async with session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            **_proxy_kwargs_for_url(endpoint),
        ) as resp:
            if resp.status in _REDIRECT_STATUSES:
                raise ValueError(
                    f"SSRF 防护拦截：已拒绝鉴权接口 HTTP {resp.status} 重定向"
                )
            body = await _read_response_bounded(resp, self.config.max_audio_bytes)
            ct = resp.headers.get("Content-Type", "")
            if resp.status >= 400:
                return resp.status, body, ct
            if ct.lower().startswith("audio/") or is_valid_audio_payload(body):
                return resp.status, body, ct

        parsed = json.loads(body.decode("utf-8"))
        b64_payload = _extract_audio_b64_from_json(parsed)
        if b64_payload:
            decoded = base64.b64decode(b64_payload)
            return 200, decoded, str(parsed.get("content_type") or "")
        audio_url = _extract_audio_url_from_json(parsed)
        if audio_url:
            if audio_url.lower().startswith("data:"):
                raw_bytes, data_ct = _decode_data_audio_url(
                    audio_url, max_bytes=self.config.max_audio_bytes
                )
                return 200, raw_bytes, data_ct
            audio_bytes, audio_ct = await self._download_remote_audio_url(session, audio_url)
            return 200, audio_bytes, audio_ct
        raise ValueError("custom_http 响应既非原始音频流，也未包含 audio_base64 或 audio_url")

    async def generate(
        self,
        prompt: str,
        *,
        duration_sec: float = 12.0,
        loop: bool = True,
        prompt_influence: float = 0.45,
        use_cache: bool = True,
    ) -> T2AResult:
        """Generate or load cached audio for a text prompt with graceful refusal fallback."""
        clean_prompt = " ".join(str(prompt or "").strip().split())
        if not clean_prompt:
            return T2AResult(
                ok=False,
                provider=self.config.provider,
                cache_key="",
                error="T2A 提示词不能为空",
                fallback_recommended=True,
            )

        cache_key = compute_t2a_cache_key(
            provider=self.config.provider,
            model_id=self.config.model_id,
            prompt=clean_prompt,
            duration_sec=duration_sec,
            loop=loop,
            prompt_influence=prompt_influence,
            output_format=self.config.output_format,
        )

        if use_cache:
            cached = await asyncio.to_thread(_read_cache_entry_sync, self.cache_dir, cache_key)
            if cached is not None:
                audio_path, meta = cached
                return T2AResult(
                    ok=True,
                    provider=self.config.provider,
                    cache_key=cache_key,
                    audio_path=str(audio_path),
                    audio_format=str(meta.get("audio_format") or audio_path.suffix.lstrip(".")),
                    file_size_bytes=int(meta.get("file_size_bytes") or 0),
                    cache_hit=True,
                    metadata=meta,
                )

        try:
            endpoint = self._resolve_endpoint()
            allow_private = (
                self.config.provider == "custom_http" and self.config.allow_private_base_url
            )
            await validate_external_url(
                endpoint,
                allow_http=allow_private,
                allow_private_hosts=allow_private,
                check_dns=self._check_dns,
                dns_resolver=self._dns_resolver,
            )
        except Exception as exc:
            return T2AResult(
                ok=False,
                provider=self.config.provider,
                cache_key=cache_key,
                error=redact_secrets(str(exc), self.config.api_key),
                fallback_recommended=True,
            )

        owns_session = self._external_session is None
        session = self._external_session or aiohttp.ClientSession(trust_env=True)
        try:
            if self.config.provider == "stability":
                status, raw_bytes, ct = await self._call_stability(
                    session, endpoint, prompt=clean_prompt, duration_sec=duration_sec
                )
            elif self.config.provider == "stable_audio_302":
                status, raw_bytes, ct = await self._call_stable_audio_302(
                    session, endpoint, prompt=clean_prompt, duration_sec=duration_sec
                )
            elif self.config.provider in ("elevenlabs", "elevenlabs_302"):
                status, raw_bytes, ct = await self._call_elevenlabs(
                    session,
                    endpoint,
                    prompt=clean_prompt,
                    duration_sec=duration_sec,
                    loop=loop,
                    prompt_influence=prompt_influence,
                )
            elif self.config.provider == "fal":
                status, raw_bytes, ct = await self._call_fal(
                    session,
                    endpoint,
                    prompt=clean_prompt,
                    duration_sec=duration_sec,
                    loop=loop,
                    prompt_influence=prompt_influence,
                )
            else:
                status, raw_bytes, ct = await self._call_custom_http(
                    session,
                    endpoint,
                    prompt=clean_prompt,
                    duration_sec=duration_sec,
                    loop=loop,
                )

            if status >= 400:
                snippet = _extract_error_snippet(raw_bytes, self.config.api_key)
                refused = _is_safety_refusal(status, snippet)
                return T2AResult(
                    ok=False,
                    provider=self.config.provider,
                    cache_key=cache_key,
                    refused_by_safety_filter=refused,
                    http_status=status,
                    error=f"T2A HTTP {status}: {snippet}" if snippet else f"T2A HTTP {status}",
                    fallback_recommended=True,
                )

            if not is_valid_audio_payload(raw_bytes):
                return T2AResult(
                    ok=False,
                    provider=self.config.provider,
                    cache_key=cache_key,
                    http_status=status,
                    error="T2A 接口返回内容未通过音频魔数校验",
                    fallback_recommended=True,
                )

            ext = detect_audio_extension(raw_bytes, ct, fallback_ext=self.config.output_format)
            meta = {
                "provider": self.config.provider,
                "model_id": self.config.model_id,
                "prompt": clean_prompt,
                "duration_sec": float(duration_sec),
                "loop": bool(loop),
                "prompt_influence": float(prompt_influence),
                "source_type": "ai_t2a",
            }
            saved_path, size_bytes = await asyncio.to_thread(
                _write_cache_entry_sync, self.cache_dir, cache_key, raw_bytes, ext, meta
            )
            return T2AResult(
                ok=True,
                provider=self.config.provider,
                cache_key=cache_key,
                audio_path=saved_path,
                audio_format=ext,
                file_size_bytes=size_bytes,
                cache_hit=False,
                http_status=status,
                metadata=meta,
            )
        except Exception as exc:
            return T2AResult(
                ok=False,
                provider=self.config.provider,
                cache_key=cache_key,
                error=redact_secrets(f"{type(exc).__name__}: {exc}", self.config.api_key),
                fallback_recommended=True,
            )
        finally:
            if owns_session:
                await session.close()


def _decode_data_audio_url(data_url: str, *, max_bytes: int) -> tuple[bytes, str]:
    """Decode a `data:audio/...;base64,...` Data-URL with a strict decoded size guard."""
    raw = str(data_url or "").strip()
    if not raw.lower().startswith("data:") or "," not in raw:
        raise ValueError("非法 Data-URL 音频格式")
    header, encoded = raw.split(",", 1)
    if ";base64" not in header.lower():
        raise ValueError("仅支持 base64 编码的 Data-URL 音频")
    # Rough pre-check before allocating decoded buffer
    if len(encoded) > int(max_bytes * 1.4) + 64:
        raise ValueError(f"Data-URL 音频体积超限 (> {max_bytes} bytes)")
    mime = header[5:].split(";", 1)[0].strip().lower()
    decoded = base64.b64decode(encoded)
    if len(decoded) > max_bytes:
        raise ValueError(f"Data-URL 解码音频体积超限 ({len(decoded)} > {max_bytes} bytes)")
    return decoded, mime


async def generate_t2a_with_failover(
    configs: list[T2AConfig] | tuple[T2AConfig, ...],
    cache_dir: str | Path,
    prompt: str,
    *,
    duration_sec: float = 12.0,
    loop: bool = True,
    prompt_influence: float = 0.45,
    use_cache: bool = True,
    session: aiohttp.ClientSession | None = None,
    check_dns: bool = True,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> T2AResult:
    """Try ordered T2A providers with clean failover and safety-refusal propagation."""
    if not configs:
        return T2AResult(
            ok=False,
            provider="",
            cache_key="",
            error="未配置任何 T2A 提供商，请回退至本地/CC0 素材库",
            fallback_recommended=True,
        )

    errors: list[str] = []
    any_refused = False
    last_result: T2AResult | None = None

    for cfg in configs:
        client = PluggableT2AClient(
            cfg,
            cache_dir,
            session=session,
            check_dns=check_dns,
            dns_resolver=dns_resolver,
        )
        res = await client.generate(
            prompt,
            duration_sec=duration_sec,
            loop=loop,
            prompt_influence=prompt_influence,
            use_cache=use_cache,
        )
        if res.ok:
            return res
        last_result = res
        any_refused = any_refused or res.refused_by_safety_filter
        errors.append(f"{cfg.provider}: {res.error}")

    return T2AResult(
        ok=False,
        provider=last_result.provider if last_result else "",
        cache_key=last_result.cache_key if last_result else "",
        refused_by_safety_filter=any_refused,
        http_status=last_result.http_status if last_result else None,
        error=" | ".join(errors),
        fallback_recommended=True,
    )


def _extract_audio_url_from_json(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("audio_url", "url"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for nested_key in ("audio", "audio_file", "output", "data"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            for key in ("url", "audio_url"):
                val = nested.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        elif isinstance(nested, list) and nested and isinstance(nested[0], dict):
            for key in ("url", "audio_url"):
                val = nested[0].get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return ""


def _extract_audio_b64_from_json(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("audio_base64", "audio_b64", "b64_json"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    data_list = payload.get("data")
    if isinstance(data_list, list) and data_list and isinstance(data_list[0], dict):
        for key in ("audio_base64", "b64_json"):
            val = data_list[0].get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


@dataclass(frozen=True, slots=True)
class FreesoundClip:
    """Verified CC0 Freesound API v2 search result."""

    clip_id: int
    name: str
    username: str
    duration_sec: float
    channels: int
    sample_rate: int
    license: str
    page_url: str
    preview_hq_ogg_url: str
    preview_hq_mp3_url: str = ""
    tags: tuple[str, ...] = ()

    @property
    def preferred_preview_url(self) -> str:
        return self.preview_hq_ogg_url or self.preview_hq_mp3_url

    @property
    def attribution(self) -> str:
        return f"Freesound #{self.clip_id} '{self.name}' by {self.username} (CC0 1.0)"

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "name": self.name,
            "username": self.username,
            "duration_sec": self.duration_sec,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
            "license": self.license,
            "page_url": self.page_url,
            "preview_hq_ogg_url": self.preview_hq_ogg_url,
            "preview_hq_mp3_url": self.preview_hq_mp3_url,
            "tags": list(self.tags),
            "attribution": self.attribution,
        }


class FreesoundCC0Client:
    """Optional BYO-Key Freesound API v2 client strictly filtered to CC0 1.0.

    Uses Token authentication (`Authorization: Token <api_key>`) and 192 kbps
    `preview-hq-ogg` downloads, requiring zero OAuth2 setup.
    """

    ALLOWED_PREVIEW_HOSTS: frozenset[str] = frozenset(
        {"cdn.freesound.org", "freesound.org"}
    )

    def __init__(
        self,
        api_key: str,
        cache_dir: str | Path,
        *,
        base_url: str = DEFAULT_FREESOUND_BASE_URL,
        timeout_sec: float = 30.0,
        max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
        session: aiohttp.ClientSession | None = None,
        check_dns: bool = True,
        dns_resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.cache_dir = Path(cache_dir)
        self.base_url = str(base_url or DEFAULT_FREESOUND_BASE_URL).strip().rstrip("/")
        self.timeout_sec = max(5.0, min(120.0, float(timeout_sec)))
        self.max_audio_bytes = max(1024, int(max_audio_bytes))
        self._external_session = session
        self._check_dns = bool(check_dns)
        self._dns_resolver = dns_resolver

    async def search_cc0(
        self,
        query: str,
        *,
        max_results: int = 10,
        min_duration_sec: float = 2.0,
        max_duration_sec: float = 180.0,
        stereo_only: bool = False,
        min_sample_rate: int = 44100,
    ) -> list[FreesoundClip]:
        """Search Freesound API v2 strictly filtered to Creative Commons 0."""
        if not self.api_key:
            raise ValueError("未配置 Freesound API Key")
        clean_query = " ".join(str(query or "").strip().split())
        if not clean_query:
            return []

        endpoint = f"{self.base_url}/search/text/"
        await validate_external_url(
            endpoint,
            allow_http=False,
            allow_private_hosts=False,
            check_dns=self._check_dns,
            dns_resolver=self._dns_resolver,
        )

        filter_parts = [
            'license:"Creative Commons 0"',
            f"duration:[{max(0.5, float(min_duration_sec)):.1f} TO {max(1.0, float(max_duration_sec)):.1f}]",
        ]
        if stereo_only:
            filter_parts.append("channels:2")
        if min_sample_rate > 0:
            filter_parts.append(f"samplerate:[{int(min_sample_rate)} TO 192000]")

        params = {
            "query": clean_query,
            "filter": " ".join(filter_parts),
            "page_size": str(max(1, min(30, int(max_results)))),
            "fields": "id,name,duration,channels,samplerate,license,username,url,tags,previews",
        }
        headers = {
            "Authorization": f"Token {self.api_key}",
            "Accept": "application/json",
        }

        owns_session = self._external_session is None
        session = self._external_session or aiohttp.ClientSession(trust_env=True)
        try:
            status, body, _ct, _url = await safe_http_get_bytes(
                session,
                endpoint,
                headers=headers,
                params=params,
                timeout_sec=self.timeout_sec,
                max_bytes=2 * 1024 * 1024,
                allow_http=False,
                allow_private_hosts=False,
                check_dns=self._check_dns,
                dns_resolver=self._dns_resolver,
                allow_redirects=False,
            )
            if status >= 400:
                snippet = _extract_error_snippet(body, self.api_key)
                raise RuntimeError(f"Freesound 搜索失败 (HTTP {status}): {snippet}")
            payload = json.loads(body.decode("utf-8"))
        finally:
            if owns_session:
                await session.close()

        clips: list[FreesoundClip] = []
        for item in payload.get("results") or ():
            if not isinstance(item, dict):
                continue
            lic = str(item.get("license") or "")
            if "zero/1.0" not in lic.lower() and "cc0" not in lic.lower():
                continue
            previews = item.get("previews") if isinstance(item.get("previews"), dict) else {}
            hq_ogg = str(previews.get("preview-hq-ogg") or "").strip()
            hq_mp3 = str(previews.get("preview-hq-mp3") or "").strip()
            if not hq_ogg and not hq_mp3:
                continue
            tags_raw = item.get("tags") if isinstance(item.get("tags"), list) else []
            clips.append(
                FreesoundClip(
                    clip_id=int(item["id"]),
                    name=str(item.get("name") or f"freesound_{item['id']}").strip(),
                    username=str(item.get("username") or "unknown").strip(),
                    duration_sec=float(item.get("duration") or 0.0),
                    channels=int(item.get("channels") or 2),
                    sample_rate=int(item.get("samplerate") or 44100),
                    license="CC0-1.0",
                    page_url=str(item.get("url") or "").strip(),
                    preview_hq_ogg_url=hq_ogg,
                    preview_hq_mp3_url=hq_mp3,
                    tags=tuple(str(t).strip() for t in tags_raw if str(t).strip()),
                )
            )
        return clips

    async def fetch_cc0_clip(self, clip_id: int) -> FreesoundClip:
        """Fetch and verify a single Freesound clip server-side, rejecting non-CC0 licenses."""
        if not self.api_key:
            raise ValueError("未配置 Freesound API Key")
        cid = int(clip_id)
        if cid <= 0:
            raise ValueError(f"无效的 Freesound 片段 ID: {clip_id!r}")

        endpoint = f"{self.base_url}/sounds/{cid}/"
        params = {
            "fields": "id,name,duration,channels,samplerate,license,username,url,tags,previews",
        }
        headers = {
            "Authorization": f"Token {self.api_key}",
            "Accept": "application/json",
        }
        owns_session = self._external_session is None
        session = self._external_session or aiohttp.ClientSession(trust_env=True)
        try:
            status, body, _ct, _url = await safe_http_get_bytes(
                session,
                endpoint,
                headers=headers,
                params=params,
                timeout_sec=self.timeout_sec,
                max_bytes=512 * 1024,
                allow_http=False,
                allow_private_hosts=False,
                check_dns=self._check_dns,
                dns_resolver=self._dns_resolver,
                allow_redirects=False,
            )
            if status >= 400:
                snippet = _extract_error_snippet(body, self.api_key)
                raise RuntimeError(f"Freesound 校验失败 (HTTP {status}): {snippet}")
            item = json.loads(body.decode("utf-8"))
        finally:
            if owns_session:
                await session.close()

        if not isinstance(item, dict) or not item.get("id"):
            raise ValueError("Freesound 片段详情返回格式无效")
        lic = str(item.get("license") or "")
        if "zero/1.0" not in lic.lower() and "cc0" not in lic.lower():
            raise PermissionError(
                f"Freesound #{cid} 授权协议非 CC0-1.0 ({lic or 'unknown'})，已拒绝缓存"
            )
        previews = item.get("previews") if isinstance(item.get("previews"), dict) else {}
        hq_ogg = str(previews.get("preview-hq-ogg") or "").strip()
        hq_mp3 = str(previews.get("preview-hq-mp3") or "").strip()
        if not hq_ogg and not hq_mp3:
            raise ValueError(f"Freesound #{cid} 未提供可用的预览音频链接")
        tags_raw = item.get("tags") if isinstance(item.get("tags"), list) else []
        return FreesoundClip(
            clip_id=int(item["id"]),
            name=str(item.get("name") or f"freesound_{item['id']}").strip(),
            username=str(item.get("username") or "unknown").strip(),
            duration_sec=float(item.get("duration") or 0.0),
            channels=int(item.get("channels") or 2),
            sample_rate=int(item.get("samplerate") or 44100),
            license="CC0-1.0",
            page_url=str(item.get("url") or "").strip(),
            preview_hq_ogg_url=hq_ogg,
            preview_hq_mp3_url=hq_mp3,
            tags=tuple(str(t).strip() for t in tags_raw if str(t).strip()),
        )

    async def download_preview(
        self,
        clip: FreesoundClip,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Download and cache a Freesound CC0 preview-hq-ogg file with SSRF/size guards."""
        if use_cache:
            cached = await asyncio.to_thread(
                _read_freesound_cache_sync, self.cache_dir, clip.clip_id
            )
            if cached is not None:
                audio_path, meta = cached
                return {
                    "ok": True,
                    "cache_hit": True,
                    "audio_path": str(audio_path),
                    "audio_format": str(meta.get("audio_format") or "ogg"),
                    "file_size_bytes": int(meta.get("file_size_bytes") or 0),
                    "attribution": clip.attribution,
                    "license": "CC0-1.0",
                    "clip": clip.to_dict(),
                }

        url = clip.preferred_preview_url
        owns_session = self._external_session is None
        session = self._external_session or aiohttp.ClientSession(trust_env=True)
        try:
            status, raw_bytes, ct, safe_url = await safe_http_get_bytes(
                session,
                url,
                timeout_sec=self.timeout_sec,
                max_bytes=self.max_audio_bytes,
                allow_http=False,
                allow_private_hosts=False,
                allowed_hosts=self.ALLOWED_PREVIEW_HOSTS,
                check_dns=self._check_dns,
                dns_resolver=self._dns_resolver,
                allow_redirects=True,
                max_redirects=5,
            )
            if status >= 400:
                raise RuntimeError(
                    f"下载 Freesound 预览失败 (HTTP {status}): "
                    f"{_extract_error_snippet(raw_bytes[:65536], self.api_key)}"
                )
        finally:
            if owns_session:
                await session.close()

        if not is_valid_audio_payload(raw_bytes):
            raise ValueError("Freesound 下载内容未通过音频魔数校验")

        ext = detect_audio_extension(raw_bytes, ct, fallback_ext="ogg")
        meta = {
            "source_type": "freesound_cc0",
            "clip_id": clip.clip_id,
            "name": clip.name,
            "username": clip.username,
            "duration_sec": clip.duration_sec,
            "channels": clip.channels,
            "sample_rate": clip.sample_rate,
            "license": "CC0-1.0",
            "attribution": clip.attribution,
            "page_url": clip.page_url,
            "source_url": safe_url,
        }
        saved_path, size_bytes = await asyncio.to_thread(
            _write_freesound_cache_sync, self.cache_dir, clip.clip_id, raw_bytes, ext, meta
        )
        return {
            "ok": True,
            "cache_hit": False,
            "audio_path": saved_path,
            "audio_format": ext,
            "file_size_bytes": size_bytes,
            "attribution": clip.attribution,
            "license": "CC0-1.0",
            "clip": clip.to_dict(),
        }


__all__ = [
    "AUTH_HEADER_MODES",
    "DEFAULT_BASE_URLS",
    "DEFAULT_FREESOUND_BASE_URL",
    "DEFAULT_MAX_AUDIO_BYTES",
    "DEFAULT_MODEL_IDS",
    "FreesoundCC0Client",
    "FreesoundClip",
    "PluggableT2AClient",
    "SUPPORTED_T2A_PROVIDERS",
    "T2AConfig",
    "T2AResult",
    "compute_t2a_cache_key",
    "detect_audio_extension",
    "generate_t2a_with_failover",
    "is_valid_audio_payload",
    "redact_secrets",
    "safe_http_get_bytes",
    "validate_external_url",
    "validate_external_url_sync",
]
