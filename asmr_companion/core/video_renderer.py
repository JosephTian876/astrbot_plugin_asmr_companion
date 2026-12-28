"""Pillow seamless bokeh/cover renderer and async FFmpeg mastering pipeline.

All heavy Pillow and filesystem work runs in sync helpers designed to be
invoked through asyncio.to_thread(). External ffmpeg/ffprobe are invoked
strictly via asyncio.create_subprocess_exec() with clean cancellation and
guaranteed temporary file cleanup.

Zero AstrBot imports, zero logging/print calls.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .models import VideoRenderConfig

EventCallback = Callable[[str, dict[str, Any]], Any]

_DEFAULT_FFMPEG_CANDIDATES: tuple[str, ...] = (
    r"D:\ffmpeg\bin\ffmpeg.exe",
    r"C:\ffmpeg\bin\ffmpeg.exe",
    "/usr/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
)

_THEME_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "starlight_bokeh": {
        "top": (12, 16, 40),
        "mid": (24, 30, 68),
        "bottom": (10, 12, 28),
        "glow": (139, 156, 255),
        "bokeh_a": (180, 198, 255),
        "bokeh_b": (232, 210, 255),
    },
    "rain_window": {
        "top": (14, 24, 38),
        "mid": (26, 46, 68),
        "bottom": (10, 18, 28),
        "glow": (96, 185, 240),
        "bokeh_a": (165, 220, 255),
        "bokeh_b": (255, 224, 178),
    },
    "fireplace_glow": {
        "top": (26, 14, 14),
        "mid": (58, 28, 18),
        "bottom": (18, 10, 10),
        "glow": (245, 158, 86),
        "bokeh_a": (255, 198, 125),
        "bokeh_b": (255, 142, 82),
    },
    "aurora_mist": {
        "top": (18, 14, 38),
        "mid": (44, 26, 66),
        "bottom": (14, 24, 38),
        "glow": (236, 132, 192),
        "bokeh_a": (246, 170, 218),
        "bokeh_b": (124, 232, 226),
    },
    "minimal_clean": {
        "top": (16, 18, 24),
        "mid": (26, 30, 40),
        "bottom": (12, 14, 20),
        "glow": (165, 180, 210),
        "bokeh_a": (210, 220, 238),
        "bokeh_b": (172, 186, 212),
    },
}

_ENCODER_PROBE_CACHE: dict[tuple[str, str], str] = {}
_QSV_TUNED_CACHE: dict[str, bool] = {}


@dataclass(slots=True)
class LoudnormResult:
    """Measured EBU R128 loudness normalization outputs."""

    output_path: str
    measured_input_i: float | None
    measured_input_tp: float | None
    measured_output_i: float | None
    measured_output_tp: float | None
    two_pass_linear: bool
    normalization_type: str = "strict_linear_scalar"
    applied_gain_db: float | None = None
    measured_input_lra: float | None = None


@dataclass(slots=True)
class VideoRenderResult:
    """Result metadata for a completed FFmpeg render."""

    output_path: str
    encoder_used: str
    duration_sec: float
    file_size_bytes: int
    width: int
    height: int
    probe_info: dict[str, Any]


_ALLOWED_FFMPEG_BASENAMES = frozenset({"ffmpeg", "ffmpeg.exe"})


def is_unc_path(path: str) -> bool:
    """Return True if path looks like a Windows UNC or network share path."""
    raw = str(path or "").strip()
    if not raw:
        return False
    norm = raw.replace("\\", "/")
    return norm.startswith("//")


def validate_ffmpeg_path(configured_path: str) -> str:
    """Validate user-supplied ffmpeg_path (reject UNC shares and non-ffmpeg binaries)."""
    clean = str(configured_path or "").strip()
    if not clean:
        return ""
    if "\x00" in clean or is_unc_path(clean):
        raise ValueError("ffmpeg_path 不能包含 UNC 网络路径或非法控制字符")
    basename = Path(clean.replace("\\", "/")).name.lower()
    if basename not in _ALLOWED_FFMPEG_BASENAMES:
        raise ValueError(
            f"ffmpeg_path 必须指向 ffmpeg 或 ffmpeg.exe 可执行文件，拒绝: {basename!r}"
        )
    return clean


def validate_sofa_path(configured_path: str) -> str:
    """Validate user-supplied custom_sofa_path (reject UNC shares and non-.sofa files)."""
    clean = str(configured_path or "").strip()
    if not clean:
        return ""
    if "\x00" in clean or is_unc_path(clean):
        raise ValueError("custom_sofa_path 不能包含 UNC 网络路径或非法控制字符")
    if Path(clean.replace("\\", "/")).suffix.lower() != ".sofa":
        raise ValueError("custom_sofa_path 必须为本地 .sofa 头模文件")
    return clean


def find_ffmpeg_binary(configured_path: str = "") -> str:
    """Locate ffmpeg executable via configured path, known locations, or PATH."""
    candidates: list[str] = []
    if configured_path and str(configured_path).strip():
        validated = validate_ffmpeg_path(configured_path)
        if validated:
            candidates.append(validated)
    candidates.extend(_DEFAULT_FFMPEG_CANDIDATES)
    which_hit = shutil.which("ffmpeg")
    if which_hit:
        candidates.append(which_hit)

    for cand in candidates:
        if cand and not is_unc_path(cand) and os.path.isfile(cand):
            return cand
    raise FileNotFoundError(
        "FFmpeg executable not found. Please install FFmpeg or set video_delivery.ffmpeg_path."
    )


def find_ffprobe_binary(ffmpeg_path: str = "") -> str:
    """Locate ffprobe sibling to ffmpeg or in PATH."""
    clean = str(ffmpeg_path or "").strip()
    if clean:
        if "\x00" in clean or is_unc_path(clean):
            raise ValueError("ffmpeg_path 不能包含 UNC 网络路径或非法控制字符")
        ff_dir = Path(clean).parent
        for name in ("ffprobe.exe", "ffprobe"):
            sibling = ff_dir / name
            if sibling.is_file():
                return str(sibling)
    for cand in (r"D:\ffmpeg\bin\ffprobe.exe", r"C:\ffmpeg\bin\ffprobe.exe"):
        if os.path.isfile(cand):
            return cand
    which_hit = shutil.which("ffprobe")
    if which_hit and os.path.isfile(which_hit):
        return which_hit
    raise FileNotFoundError("ffprobe executable not found alongside FFmpeg or in PATH.")


def _make_dir_sync(path: str | Path) -> str:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def _make_temp_dir_sync(prefix: str = "asmr_render_") -> str:
    return tempfile.mkdtemp(prefix=prefix)


def _remove_tree_sync(path: str | Path) -> None:
    p = Path(path)
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)


def _copy_file_sync(src: str | Path, dst: str | Path) -> str:
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(dst_p))
    return str(dst_p)


def _file_size_sync(path: str | Path) -> int:
    p = Path(path)
    return int(p.stat().st_size) if p.is_file() else 0


def _resolve_path_str_sync(path: str | Path) -> str:
    return str(Path(path).resolve())


def render_cover_image_sync(
    output_path: str | Path,
    width: int,
    height: int,
    visual_theme: str = "starlight_bokeh",
    *,
    source_cover_path: str = "",
    thumbnail_path: str | Path | None = None,
    seed: int = 77,
) -> tuple[str, str]:
    """Generate or adapt a cinema-grade cover image + thumbnail via Pillow."""
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    palette = _THEME_PALETTES.get(visual_theme, _THEME_PALETTES["starlight_bokeh"])

    if (
        source_cover_path
        and not is_unc_path(str(source_cover_path))
        and os.path.isfile(source_cover_path)
    ):
        with Image.open(source_cover_path) as src_im:
            rgb = src_im.convert("RGB")
            # Aspect-fill center crop + Lanczos upscale/downscale
            src_ratio = rgb.width / max(1, rgb.height)
            dst_ratio = width / max(1, height)
            if src_ratio > dst_ratio:
                new_w = int(round(rgb.height * dst_ratio))
                left = max(0, (rgb.width - new_w) // 2)
                rgb = rgb.crop((left, 0, left + new_w, rgb.height))
            else:
                new_h = int(round(rgb.width / dst_ratio))
                top = max(0, (rgb.height - new_h) // 2)
                rgb = rgb.crop((0, top, rgb.width, top + new_h))
            canvas = rgb.resize((width, height), Image.Resampling.LANCZOS).convert("RGBA")
            # Add gentle lower subtitle-readability vignette
            vig_arr = np.zeros((height, width, 4), dtype=np.uint8)
            y_norm = np.linspace(0.0, 1.0, height, dtype=np.float32)
            alpha_curve = np.clip((y_norm - 0.52) / 0.48, 0.0, 1.0) ** 1.6 * 135.0
            vig_arr[:, :, 0] = 8
            vig_arr[:, :, 1] = 10
            vig_arr[:, :, 2] = 18
            vig_arr[:, :, 3] = alpha_curve[:, np.newaxis].astype(np.uint8)
            canvas = Image.alpha_composite(canvas, Image.fromarray(vig_arr, mode="RGBA")).convert("RGB")
    else:
        # Procedural multi-stop nocturnal backdrop + soft atmospheric halo + stars
        y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, np.newaxis]
        x = np.linspace(0.0, 1.0, width, dtype=np.float32)[np.newaxis, :]
        top_c = np.array(palette["top"], dtype=np.float32)
        mid_c = np.array(palette["mid"], dtype=np.float32)
        bot_c = np.array(palette["bottom"], dtype=np.float32)
        glow_c = np.array(palette["glow"], dtype=np.float32)

        upper_w = np.clip(y * 2.0, 0.0, 1.0)
        lower_w = np.clip((y - 0.5) * 2.0, 0.0, 1.0)
        grad_top = top_c * (1.0 - upper_w[:, :, np.newaxis]) + mid_c * upper_w[:, :, np.newaxis]
        grad = np.where(
            y[:, :, np.newaxis] < 0.5,
            grad_top,
            mid_c * (1.0 - lower_w[:, :, np.newaxis]) + bot_c * lower_w[:, :, np.newaxis],
        )
        bg = np.broadcast_to(grad, (height, width, 3)).copy()

        # Soft off-center atmospheric moon/hearth glow
        dx = (x - 0.52) * (width / float(max(height, 1)))
        dy = y - 0.36
        rad2 = dx * dx + dy * dy
        halo = np.exp(-rad2 / 0.24)[:, :, np.newaxis] * 0.32
        bg = bg * (1.0 - halo) + glow_c * halo

        # Subtle radial edge vignette
        vx = (x - 0.5) * 1.85
        vy = (y - 0.48) * 1.85
        vig = np.clip(1.0 - 0.28 * (vx * vx + vy * vy), 0.55, 1.0)[:, :, np.newaxis]
        bg = np.clip(bg * vig, 0.0, 255.0).astype(np.uint8)

        base_rgba = Image.fromarray(bg, mode="RGB").convert("RGBA")
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        rng = np.random.default_rng(seed)

        # Soft out-of-focus background orbs
        n_orbs = 18
        for i in range(n_orbs):
            cx = int(rng.uniform(0.05, 0.95) * width)
            cy = int(rng.uniform(0.08, 0.72) * height)
            rad = int(rng.uniform(0.025, 0.095) * height)
            c = palette["bokeh_a"] if i % 2 == 0 else palette["bokeh_b"]
            alpha = int(rng.integers(14, 34))
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(c[0], c[1], c[2], alpha))

        overlay = overlay.filter(ImageFilter.GaussianBlur(radius=max(6.0, height * 0.018)))
        composed = Image.alpha_composite(base_rgba, overlay)

        # Delicate crisp starlight pinpoints in upper sky
        stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(stars)
        for _ in range(70):
            sx = int(rng.uniform(0.02, 0.98) * width)
            sy = int(rng.uniform(0.03, 0.65) * height)
            sr = int(rng.integers(1, 3))
            sa = int(rng.integers(55, 165))
            sdraw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(240, 246, 255, sa))
        canvas = Image.alpha_composite(composed, stars).convert("RGB")

    canvas.save(str(out_p), format="PNG", optimize=True)

    thumb_out = ""
    if thumbnail_path is not None:
        tp = Path(thumbnail_path)
        tp.parent.mkdir(parents=True, exist_ok=True)
        thumb = canvas.resize((640, 360), Image.Resampling.LANCZOS)
        thumb.save(str(tp), format="JPEG", quality=88)
        thumb_out = str(tp)

    return str(out_p), thumb_out


def build_bokeh_loop_rgba_bytes_sync(
    width: int,
    height: int,
    fps: int,
    loop_sec: float = 3.0,
    *,
    visual_theme: str = "starlight_bokeh",
    density: int = 42,
    seed: int = 99,
) -> tuple[bytes, int, int, int]:
    """Render seamless periodic RGBA bokeh/starlight frames as raw bytes.

    Uses periodic wrapped drift and integer-harmonic twinkle so frame N-1 loops
    seamlessly back to frame 0 with zero visual jump.
    """
    bw = max(160, (min(480, width // 2) // 2) * 2)
    bh = max(90, (int(round(bw * height / max(1, width))) // 2) * 2)
    n_frames = max(fps, int(round(loop_sec * fps)))
    n_particles = max(4, int(round(12 + (density / 100.0) * 44)))

    palette = _THEME_PALETTES.get(visual_theme, _THEME_PALETTES["starlight_bokeh"])
    rng = np.random.default_rng(seed)

    # Pre-sample particle parameters with integer cycles over loop_sec for exact seamless wrap
    x0 = rng.uniform(0.0, float(bw), size=n_particles)
    y0 = rng.uniform(0.0, float(bh), size=n_particles)
    radii = rng.uniform(max(2.0, bh * 0.008), max(6.0, bh * 0.036), size=n_particles)
    y_cycles = rng.choice([-1, 0, 1], size=n_particles, p=[0.65, 0.25, 0.10])
    x_sway = rng.uniform(3.0, 14.0, size=n_particles)
    x_phase = rng.uniform(0.0, 2.0 * math.pi, size=n_particles)
    twinkle_k = rng.choice([1, 2], size=n_particles)
    twinkle_phase = rng.uniform(0.0, 2.0 * math.pi, size=n_particles)
    base_alpha = rng.uniform(22.0, 72.0, size=n_particles)
    color_pick = rng.integers(0, 2, size=n_particles)

    blur_radius = max(1.6, bh * 0.007)
    chunks: list[bytes] = []

    for f_idx in range(n_frames):
        u = f_idx / float(n_frames)  # exact [0, 1) periodic phase
        frame = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(frame)

        for i in range(n_particles):
            px = (x0[i] + x_sway[i] * math.sin(2.0 * math.pi * u + x_phase[i])) % bw
            py = (y0[i] + y_cycles[i] * u * bh) % bh
            tw = 0.55 + 0.45 * math.sin(2.0 * math.pi * twinkle_k[i] * u + twinkle_phase[i])
            alpha = int(max(4, min(140, base_alpha[i] * tw)))
            r = radii[i]
            col = palette["bokeh_a"] if color_pick[i] == 0 else palette["bokeh_b"]
            # Draw wrapped horizontally/vertically when straddling seam for exact continuity
            x_offsets = [0.0]
            if px + r > bw:
                x_offsets.append(-float(bw))
            elif px - r < 0.0:
                x_offsets.append(float(bw))
            y_offsets = [0.0]
            if py + r > bh:
                y_offsets.append(-float(bh))
            elif py - r < 0.0:
                y_offsets.append(float(bh))

            for ox in x_offsets:
                for oy in y_offsets:
                    cx = px + ox
                    cy = py + oy
                    draw.ellipse(
                        (cx - r, cy - r, cx + r, cy + r),
                        fill=(col[0], col[1], col[2], alpha),
                    )

        softened = frame.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        chunks.append(softened.tobytes())

    return b"".join(chunks), bw, bh, n_frames


async def _run_subprocess_cancellable(
    cmd: list[str],
    *,
    cwd: str | None = None,
    stdin_bytes: bytes | None = None,
    cancel_event: asyncio.Event | None = None,
    timeout_sec: float | None = None,
) -> tuple[int, bytes, bytes]:
    """Run subprocess asynchronously with clean cancellation and termination."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    comm_task = asyncio.create_task(proc.communicate(input=stdin_bytes))
    cancel_task = (
        asyncio.create_task(cancel_event.wait())
        if cancel_event is not None
        else None
    )

    try:
        if cancel_task is None:
            try:
                stdout, stderr = await asyncio.wait_for(comm_task, timeout=timeout_sec)
                return int(proc.returncode or 0), stdout, stderr
            except asyncio.TimeoutError:
                await _terminate_process(proc)
                if not comm_task.done():
                    comm_task.cancel()
                    await asyncio.gather(comm_task, return_exceptions=True)
                raise asyncio.TimeoutError(
                    f"Subprocess timed out after {timeout_sec}s: {cmd[0]}"
                )

        done, pending = await asyncio.wait(
            {comm_task, cancel_task},
            timeout=timeout_sec,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            await _terminate_process(proc)
            comm_task.cancel()
            cancel_task.cancel()
            await asyncio.gather(comm_task, cancel_task, return_exceptions=True)
            raise asyncio.TimeoutError(f"Subprocess timed out after {timeout_sec}s: {cmd[0]}")

        if cancel_task in done and not comm_task.done():
            await _terminate_process(proc)
            comm_task.cancel()
            await asyncio.gather(comm_task, return_exceptions=True)
            raise asyncio.CancelledError("Render cancelled by user")

        cancel_task.cancel()
        await asyncio.gather(cancel_task, return_exceptions=True)
        stdout, stderr = await comm_task
        return int(proc.returncode or 0), stdout, stderr
    except asyncio.CancelledError:
        await _terminate_process(proc)
        if not comm_task.done():
            comm_task.cancel()
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()
        await asyncio.gather(
            *(t for t in (comm_task, cancel_task) if t is not None),
            return_exceptions=True,
        )
        raise


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass


async def detect_best_h264_encoder(
    ffmpeg_bin: str,
    preference: str = "auto",
    cancel_event: asyncio.Event | None = None,
) -> str:
    """Detect and runtime-verify the fastest working H.264 encoder."""
    pref = str(preference or "auto").strip().lower()
    cache_key = (ffmpeg_bin, pref)
    if cache_key in _ENCODER_PROBE_CACHE:
        return _ENCODER_PROBE_CACHE[cache_key]

    rc, stdout, _ = await _run_subprocess_cancellable(
        [ffmpeg_bin, "-hide_banner", "-encoders"],
        cancel_event=cancel_event,
        timeout_sec=15.0,
    )
    enc_text = stdout.decode("utf-8", errors="ignore") if rc == 0 else ""

    pref_map = {
        "nvenc": ["h264_nvenc", "libx264"],
        "qsv": ["h264_qsv", "libx264"],
        "amf": ["h264_amf", "libx264"],
        "libx264": ["libx264"],
        "auto": ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"],
    }
    candidates = pref_map.get(pref, ["libx264"])

    chosen = "libx264"
    for enc in candidates:
        if enc != "libx264" and enc not in enc_text:
            continue
        if enc == "libx264":
            chosen = "libx264"
            break
        # Runtime probe: verify driver/hardware actually initializes cleanly
        if enc == "h264_qsv":
            # Probe tuned QSV flags (-preset slow -bf 4) first, safely falling back to baseline QSV flags
            qsv_accepted = False
            for tuned in (True, False):
                probe_cmd = [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=256x144:r=24:d=0.12",
                    *_encoder_video_args(enc, crf=23, fps=24, qsv_tuned=tuned),
                    "-f",
                    "null",
                    "-",
                ]
                probe_rc, _, _ = await _run_subprocess_cancellable(
                    probe_cmd,
                    cancel_event=cancel_event,
                    timeout_sec=10.0,
                )
                if probe_rc == 0:
                    _QSV_TUNED_CACHE[ffmpeg_bin] = tuned
                    qsv_accepted = True
                    break
            if qsv_accepted:
                chosen = enc
                break
            continue

        probe_cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=256x144:r=24:d=0.12",
            *_encoder_video_args(enc, crf=23, fps=24),
            "-f",
            "null",
            "-",
        ]
        probe_rc, _, _ = await _run_subprocess_cancellable(
            probe_cmd,
            cancel_event=cancel_event,
            timeout_sec=10.0,
        )
        if probe_rc == 0:
            chosen = enc
            break

    _ENCODER_PROBE_CACHE[cache_key] = chosen
    return chosen


def _compute_ken_burns_upscale_dims(width: int, height: int) -> tuple[int, int]:
    """Compute even-rounded 1.12x upscale dimensions for silky Ken-Burns zoom (max zoom 1.047)."""
    kb_w = max(int(width), int(round((width * 1.12) / 2.0)) * 2)
    kb_h = max(int(height), int(round((height * 1.12) / 2.0)) * 2)
    return kb_w, kb_h


def _build_video_filtergraph(
    *,
    width: int,
    height: int,
    fps: int,
    total_frames: int,
    ken_burns_enabled: bool,
    has_bokeh: bool,
    audio_glow_bar_enabled: bool,
    use_subtitles: bool,
) -> list[str]:
    """Build FFmpeg filter_complex graph with calm still-art fast-path when all motion FX are off."""
    is_calm_still = (
        not ken_burns_enabled and not has_bokeh and not audio_glow_bar_enabled
    )
    if is_calm_still:
        # Fast still-art path: zero zoompan/bokeh/showwaves/RGBA overlay overhead
        tail = "ass=subtitles.ass,format=yuv420p" if use_subtitles else "format=yuv420p"
        return [f"[0:v]scale={width}:{height}:flags=lanczos,setsar=1,{tail}[vout]"]

    filter_parts: list[str] = []
    if ken_burns_enabled:
        # Gentle 26-second sinusoidal breathing zoom with 1.12x even-rounded pre-scale
        kb_w, kb_h = _compute_ken_burns_upscale_dims(width, height)
        period_frames = max(fps * 12, fps * 26)
        filter_parts.append(
            f"[0:v]scale={kb_w}:{kb_h}:flags=lanczos,"
            f"zoompan=z='1.025+0.022*sin(2*PI*on/{period_frames})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s={width}x{height}:fps={fps},setsar=1,format=rgba[bg]"
        )
    else:
        filter_parts.append(
            f"[0:v]scale={width}:{height}:flags=lanczos,setsar=1,format=rgba[bg]"
        )

    current_vid = "[bg]"
    if has_bokeh:
        filter_parts.append(
            f"[2:v]scale={width}:{height}:flags=bilinear,format=rgba[bokeh]"
        )
        filter_parts.append(
            f"{current_vid}[bokeh]overlay=0:0:shortest=1:format=auto[v_bokeh]"
        )
        current_vid = "[v_bokeh]"

    if audio_glow_bar_enabled:
        wave_h = max(36, int(round(height * 0.065)))
        filter_parts.append(
            f"[1:a]showwaves=s={width}x{wave_h}:mode=cline:rate={fps}:"
            f"colors=0xA5B4FC@0.26,format=rgba,gblur=sigma=2.5[wave]"
        )
        filter_parts.append(
            f"{current_vid}[wave]overlay=0:{height - wave_h - 8}:shortest=1:format=auto[v_wave]"
        )
        current_vid = "[v_wave]"

    if use_subtitles:
        filter_parts.append(f"{current_vid}ass=subtitles.ass,format=yuv420p[vout]")
    else:
        filter_parts.append(f"{current_vid}format=yuv420p[vout]")
    return filter_parts


def _encoder_video_args(
    encoder: str,
    *,
    crf: int,
    fps: int,
    qsv_tuned: bool = True,
) -> list[str]:
    gop = str(max(24, fps * 10))
    if encoder == "h264_nvenc":
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-rc",
            "vbr",
            "-cq",
            str(crf),
            "-b:v",
            "0",
            "-g",
            gop,
            "-pix_fmt",
            "yuv420p",
        ]
    if encoder == "h264_qsv":
        args = [
            "-c:v",
            "h264_qsv",
        ]
        if qsv_tuned:
            args.extend(["-preset", "slow", "-bf", "4"])
        args.extend(
            [
                "-global_quality",
                str(crf),
                "-g",
                gop,
                "-pix_fmt",
                "nv12",
            ]
        )
        return args
    if encoder == "h264_amf":
        return [
            "-c:v",
            "h264_amf",
            "-rc",
            "cqp",
            "-qp_i",
            str(crf),
            "-qp_p",
            str(crf),
            "-g",
            gop,
            "-pix_fmt",
            "yuv420p",
        ]
    return [
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-tune",
        "stillimage",
        "-crf",
        str(crf),
        "-g",
        gop,
        "-pix_fmt",
        "yuv420p",
    ]


def _parse_loudnorm_json(stderr_text: str) -> dict[str, Any] | None:
    matches = list(re.finditer(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr_text, re.DOTALL))
    if not matches:
        return None
    raw = matches[-1].group(0)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _parse_float_or_none(val: Any) -> float | None:
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _parse_ebur128_summary(stderr_text: str) -> tuple[float | None, float | None]:
    """Parse Integrated loudness (I) and True peak (Peak) from FFmpeg ebur128 Summary."""
    summary_idx = stderr_text.rfind("Summary:")
    tail = stderr_text[summary_idx:] if summary_idx >= 0 else stderr_text
    m_i = re.search(
        r"Integrated loudness:\s*I:\s*([+-]?\d+(?:\.\d+)?)\s*LUFS",
        tail,
        re.DOTALL,
    )
    m_tp = re.search(
        r"True peak:\s*Peak:\s*([+-]?\d+(?:\.\d+)?)\s*dBFS",
        tail,
        re.DOTALL,
    )
    out_i = _parse_float_or_none(m_i.group(1)) if m_i else None
    out_tp = _parse_float_or_none(m_tp.group(1)) if m_tp else None
    return out_i, out_tp


async def master_audio_loudnorm(
    input_wav: str | Path,
    output_wav: str | Path,
    *,
    target_lufs: float = -18.0,
    true_peak_dbtp: float = -1.5,
    lra_target: float = 16.0,
    sample_rate: int = 48000,
    ffmpeg_path: str = "",
    cancel_event: asyncio.Event | None = None,
) -> LoudnormResult:
    """Apply 2-pass EBU R128 strict linear scalar gain + transparent limiter via FFmpeg.

    Pass 1 measures exact ITU-R BS.1770-4 Integrated LUFS / True Peak / LRA.
    Pass 2 applies ONE strictly constant scalar `volume` gain plus a non-pumping
    lookahead peak limiter (`alimiter=asc=false:level=false`), guaranteeing
    mathematically 0.00 dB pause pumping even on wide-LRA (14-20 LU) ASMR tracks.
    """
    ffmpeg_bin = await asyncio.to_thread(find_ffmpeg_binary, ffmpeg_path)
    await asyncio.to_thread(_make_dir_sync, Path(output_wav).parent)

    # Pass 1: Measure loudness parameters via EBU R128 loudnorm
    af_pass1 = (
        f"loudnorm=I={target_lufs:.1f}:TP={true_peak_dbtp:.1f}:"
        f"LRA={lra_target:.1f}:print_format=json"
    )
    rc1, _, err1 = await _run_subprocess_cancellable(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-i",
            str(input_wav),
            "-af",
            af_pass1,
            "-f",
            "null",
            "-",
        ],
        cancel_event=cancel_event,
        timeout_sec=180.0,
    )
    if rc1 != 0:
        msg = err1.decode("utf-8", errors="ignore")[-600:]
        raise RuntimeError(f"FFmpeg loudnorm pass 1 failed (rc={rc1}): {msg}")

    stats1 = _parse_loudnorm_json(err1.decode("utf-8", errors="ignore")) or {}
    in_i = _parse_float_or_none(stats1.get("input_i"))
    in_tp = _parse_float_or_none(stats1.get("input_tp"))
    in_lra = _parse_float_or_none(stats1.get("input_lra"))

    # Pass 2: Strict linear scalar gain + transparent lookahead peak limiter
    # NEVER invoke FFmpeg loudnorm dynamic AGC (which silently pumps pauses on high-LRA ASMR!)
    has_measurable_program = in_i is not None and in_i > -65.0
    if has_measurable_program:
        assert in_i is not None
        gain_db = max(-18.0, min(18.0, float(target_lufs) - float(in_i)))
    else:
        gain_db = 0.0

    linear_peak = max(0.0625, min(1.0, 10.0 ** (float(true_peak_dbtp) / 20.0)))
    af_pass2 = (
        f"volume={gain_db:.3f}dB,"
        f"alimiter=limit={linear_peak:.6f}:attack=5:release=50:asc=false:level=false,"
        "ebur128=peak=true:framelog=quiet"
    )

    rc2, _, err2 = await _run_subprocess_cancellable(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-y",
            "-i",
            str(input_wav),
            "-af",
            af_pass2,
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(output_wav),
        ],
        cancel_event=cancel_event,
        timeout_sec=240.0,
    )
    if rc2 != 0:
        msg = err2.decode("utf-8", errors="ignore")[-600:]
        raise RuntimeError(f"FFmpeg loudnorm pass 2 failed (rc={rc2}): {msg}")

    out_i, out_tp = _parse_ebur128_summary(err2.decode("utf-8", errors="ignore"))
    if out_i is None and in_i is not None:
        out_i = round(in_i + gain_db, 2)
    if out_tp is None and in_tp is not None:
        out_tp = round(min(float(true_peak_dbtp), in_tp + gain_db), 2)

    return LoudnormResult(
        output_path=str(output_wav),
        measured_input_i=in_i,
        measured_input_tp=in_tp,
        measured_output_i=out_i,
        measured_output_tp=out_tp,
        two_pass_linear=True,
        normalization_type="strict_linear_scalar",
        applied_gain_db=round(gain_db, 4),
        measured_input_lra=in_lra,
    )


normalize_loudness_two_pass = master_audio_loudnorm


def _write_temp_input_bytes_sync(audio_bytes: bytes, parent_dir: Path) -> str:
    parent_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".asmr_dec_in_", suffix=".bin", dir=str(parent_dir))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(audio_bytes)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return tmp_name


def _unlink_file_silent_sync(path: str | Path) -> None:
    p = Path(path)
    if p.is_file():
        try:
            p.unlink()
        except OSError:
            pass


async def decode_audio_bytes_to_wav(
    audio_bytes: bytes,
    output_wav: str | Path,
    *,
    target_sr: int = 48000,
    ffmpeg_path: str = "",
    cancel_event: asyncio.Event | None = None,
) -> str:
    """Decode arbitrary TTS audio bytes (mp3/ogg/flac/m4a/wav) to mono PCM WAV.

    Writes bytes to a unique seekable temp file instead of ``pipe:0`` so
    non-faststart ``.m4a``/``.mp4`` containers whose ``moov`` atom sits at EOF
    decode cleanly without FFmpeg seek failures.
    """
    ffmpeg_bin = await asyncio.to_thread(find_ffmpeg_binary, ffmpeg_path)
    out_parent = Path(output_wav).parent
    await asyncio.to_thread(_make_dir_sync, out_parent)
    tmp_in = await asyncio.to_thread(_write_temp_input_bytes_sync, audio_bytes, out_parent)
    try:
        rc, _, err = await _run_subprocess_cancellable(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                tmp_in,
                "-ac",
                "1",
                "-ar",
                str(target_sr),
                "-c:a",
                "pcm_s16le",
                str(output_wav),
            ],
            cancel_event=cancel_event,
            timeout_sec=60.0,
        )
        if rc != 0:
            msg = err.decode("utf-8", errors="ignore")[-400:]
            raise RuntimeError(f"FFmpeg audio decode failed (rc={rc}): {msg}")
        return str(output_wav)
    finally:
        await asyncio.to_thread(_unlink_file_silent_sync, tmp_in)


async def decode_audio_file_to_stereo_wav(
    input_path: str | Path,
    output_wav: str | Path,
    *,
    target_sr: int = 48000,
    ffmpeg_path: str = "",
    cancel_event: asyncio.Event | None = None,
) -> str:
    """Decode an audio file (FLAC/OGG/MP3/M4A/WAV) to 16-bit stereo PCM WAV preserving L/R."""
    src_str = str(input_path or "").strip()
    if not src_str or "\x00" in src_str or is_unc_path(src_str):
        raise ValueError("decode_audio_file_to_stereo_wav 拒绝非法或 UNC 路径")
    ffmpeg_bin = await asyncio.to_thread(find_ffmpeg_binary, ffmpeg_path)
    out_parent = Path(output_wav).parent
    await asyncio.to_thread(_make_dir_sync, out_parent)
    rc, _, err = await _run_subprocess_cancellable(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            src_str,
            "-ac",
            "2",
            "-ar",
            str(int(target_sr)),
            "-c:a",
            "pcm_s16le",
            str(output_wav),
        ],
        cancel_event=cancel_event,
        timeout_sec=120.0,
    )
    if rc != 0:
        msg = err.decode("utf-8", errors="ignore")[-400:]
        raise RuntimeError(f"FFmpeg stereo audio decode failed (rc={rc}): {msg}")
    return str(output_wav)


async def encode_standalone_audio(
    input_wav: str | Path,
    output_m4a: str | Path,
    *,
    bitrate_kbps: int = 192,
    sample_rate: int = 48000,
    ffmpeg_path: str = "",
    cancel_event: asyncio.Event | None = None,
) -> str:
    """Encode mastered stereo WAV into standalone AAC .m4a with faststart."""
    ffmpeg_bin = await asyncio.to_thread(find_ffmpeg_binary, ffmpeg_path)
    await asyncio.to_thread(_make_dir_sync, Path(output_m4a).parent)
    rc, _, err = await _run_subprocess_cancellable(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(input_wav),
            "-c:a",
            "aac",
            "-b:a",
            f"{int(bitrate_kbps)}k",
            "-ac",
            "2",
            "-ar",
            str(sample_rate),
            "-movflags",
            "+faststart",
            str(output_m4a),
        ],
        cancel_event=cancel_event,
        timeout_sec=180.0,
    )
    if rc != 0:
        msg = err.decode("utf-8", errors="ignore")[-500:]
        raise RuntimeError(f"FFmpeg standalone audio encode failed (rc={rc}): {msg}")
    return str(output_m4a)


async def probe_media_info(
    media_path: str | Path,
    *,
    ffmpeg_path: str = "",
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    """Inspect rendered media via async ffprobe subprocess."""
    ffprobe_bin = await asyncio.to_thread(find_ffprobe_binary, ffmpeg_path)
    rc, out, err = await _run_subprocess_cancellable(
        [
            ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(media_path),
        ],
        cancel_event=cancel_event,
        timeout_sec=20.0,
    )
    if rc != 0:
        msg = err.decode("utf-8", errors="ignore")[-400:]
        raise RuntimeError(f"ffprobe failed (rc={rc}): {msg}")
    return json.loads(out.decode("utf-8", errors="ignore") or "{}")


async def render_video_mp4(
    mastered_wav: str | Path,
    cover_png: str | Path,
    output_mp4: str | Path,
    *,
    duration_sec: float,
    video_config: VideoRenderConfig,
    audio_sample_rate: int = 48000,
    ass_path: str | Path | None = None,
    burn_subtitles: bool = True,
    copy_audio: bool = False,
    cancel_event: asyncio.Event | None = None,
    temp_cleanup: bool = True,
    on_event: EventCallback | None = None,
) -> VideoRenderResult:
    """Assemble final MP4 with Ken-Burns, seamless Bokeh loop, glow wave, and .ass.

    When ``copy_audio=True``, stream-copies the existing audio track directly
    (``-map 1:a:0 -c:a copy``) from a Windows-lock-safe temp copy of
    ``mastered_wav`` (which may be an existing ``output.mp4`` or ``output.m4a``),
    achieving fast zero-TTS / zero-DSP / zero-AAC-reencode cover replacement.
    """
    ffmpeg_bin = await asyncio.to_thread(find_ffmpeg_binary, video_config.ffmpeg_path)
    await asyncio.to_thread(_make_dir_sync, Path(output_mp4).parent)
    width, height = video_config.dimensions
    fps = video_config.fps
    dur = max(0.5, float(duration_sec))

    encoder = await detect_best_h264_encoder(
        ffmpeg_bin,
        preference=video_config.encoder_preference,
        cancel_event=cancel_event,
    )
    if on_event is not None:
        on_event("video.encoder_selected", {"encoder": encoder, "resolution": video_config.resolution})

    work_dir = await asyncio.to_thread(_make_temp_dir_sync, "asmr_video_")
    try:
        work_cover = await asyncio.to_thread(
            _copy_file_sync, cover_png, Path(work_dir) / "cover.png"
        )
        src_audio_ext = Path(mastered_wav).suffix.lower() or ".wav"
        if src_audio_ext not in (".wav", ".mp4", ".m4a", ".aac", ".flac", ".ogg", ".mp3"):
            src_audio_ext = ".wav"
        work_audio = await asyncio.to_thread(
            _copy_file_sync, mastered_wav, Path(work_dir) / f"source_audio{src_audio_ext}"
        )

        use_subtitles = False
        if burn_subtitles and ass_path is not None:
            ass_exists = await asyncio.to_thread(os.path.isfile, str(ass_path))
            if ass_exists:
                await asyncio.to_thread(
                    _copy_file_sync, ass_path, Path(work_dir) / "subtitles.ass"
                )
                use_subtitles = True

        # Optional seamless Bokeh overlay video generated via Pillow + lossless PNG-MOV
        bokeh_mov_name = ""
        if video_config.bokeh_density > 0:
            loop_sec = min(3.0, max(1.5, dur))
            raw_bytes, bw, bh, _ = await asyncio.to_thread(
                build_bokeh_loop_rgba_bytes_sync,
                width,
                height,
                fps,
                loop_sec,
                visual_theme=video_config.visual_theme,
                density=video_config.bokeh_density,
            )
            bokeh_mov = Path(work_dir) / "bokeh_loop.mov"
            rc_b, _, err_b = await _run_subprocess_cancellable(
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgba",
                    "-s",
                    f"{bw}x{bh}",
                    "-r",
                    str(fps),
                    "-i",
                    "pipe:0",
                    "-c:v",
                    "png",
                    "-pix_fmt",
                    "rgba",
                    str(bokeh_mov),
                ],
                stdin_bytes=raw_bytes,
                cancel_event=cancel_event,
                timeout_sec=90.0,
            )
            if rc_b == 0:
                bokeh_mov_name = bokeh_mov.name
            elif on_event is not None:
                on_event(
                    "video.bokeh_skipped",
                    {"rc": rc_b, "stderr": err_b.decode("utf-8", errors="ignore")[-200:]},
                )

        # Build FFmpeg inputs & filtergraph (relative names inside work_dir for Windows safety)
        cmd: list[str] = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]

        total_frames = max(fps, int(math.ceil(dur * fps)))
        if video_config.ken_burns_enabled:
            cmd.extend(["-i", Path(work_cover).name])
        else:
            cmd.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", Path(work_cover).name])

        cmd.extend(["-i", Path(work_audio).name])

        has_bokeh = bool(bokeh_mov_name)
        if has_bokeh:
            cmd.extend(["-stream_loop", "-1", "-i", bokeh_mov_name])

        filter_parts = _build_video_filtergraph(
            width=width,
            height=height,
            fps=fps,
            total_frames=total_frames,
            ken_burns_enabled=video_config.ken_burns_enabled,
            has_bokeh=has_bokeh,
            audio_glow_bar_enabled=video_config.audio_glow_bar_enabled,
            use_subtitles=use_subtitles,
        )

        resolved_output_mp4 = await asyncio.to_thread(_resolve_path_str_sync, output_mp4)
        cmd.extend(["-filter_complex", ";".join(filter_parts)])
        cmd.extend(["-map", "[vout]", "-map", "1:a:0"])
        cmd.extend(
            _encoder_video_args(
                encoder,
                crf=video_config.crf,
                fps=fps,
                qsv_tuned=_QSV_TUNED_CACHE.get(ffmpeg_bin, False),
            )
        )
        if copy_audio:
            cmd.extend(
                [
                    "-c:a",
                    "copy",
                    "-movflags",
                    "+faststart",
                    "-t",
                    f"{dur:.3f}",
                    "-shortest",
                    resolved_output_mp4,
                ]
            )
        else:
            cmd.extend(
                [
                    "-c:a",
                    "aac",
                    "-b:a",
                    f"{video_config.audio_bitrate_kbps}k",
                    "-ac",
                    "2",
                    "-ar",
                    str(int(audio_sample_rate)),
                    "-movflags",
                    "+faststart",
                    "-t",
                    f"{dur:.3f}",
                    "-shortest",
                    resolved_output_mp4,
                ]
            )

        rc, _, err = await _run_subprocess_cancellable(
            cmd,
            cwd=work_dir,
            cancel_event=cancel_event,
            timeout_sec=max(180.0, dur * 4.0),
        )
        # Fallback to libx264 if a hardware encoder fails mid-render
        if rc != 0 and encoder != "libx264":
            if on_event is not None:
                on_event(
                    "video.encoder_fallback",
                    {"failed_encoder": encoder, "fallback": "libx264"},
                )
            encoder = "libx264"
            fallback_cmd = _replace_encoder_args(cmd, crf=video_config.crf, fps=fps)
            rc, _, err = await _run_subprocess_cancellable(
                fallback_cmd,
                cwd=work_dir,
                cancel_event=cancel_event,
                timeout_sec=max(300.0, dur * 6.0),
            )

        if rc != 0:
            msg = err.decode("utf-8", errors="ignore")[-800:]
            raise RuntimeError(f"FFmpeg video render failed (rc={rc}): {msg}")

        probe = await probe_media_info(
            output_mp4,
            ffmpeg_path=ffmpeg_bin,
            cancel_event=cancel_event,
        )
        file_size = await asyncio.to_thread(_file_size_sync, output_mp4)
        probed_dur = float(probe.get("format", {}).get("duration", dur))

        return VideoRenderResult(
            output_path=str(output_mp4),
            encoder_used=encoder,
            duration_sec=probed_dur,
            file_size_bytes=file_size,
            width=width,
            height=height,
            probe_info=probe,
        )
    finally:
        if temp_cleanup:
            await asyncio.to_thread(_remove_tree_sync, work_dir)


def _commit_files_atomic_sync(pairs: list[tuple[Path, Path]]) -> None:
    for src, dst in pairs:
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(src), str(dst))


async def rerender_video_with_cover(
    audio_source_path: str | Path,
    cover_png_out: str | Path,
    thumbnail_jpg_out: str | Path,
    output_mp4: str | Path | None,
    *,
    video_config: VideoRenderConfig,
    source_cover_path: str = "",
    ass_path: str | Path | None = None,
    burn_subtitles: bool = True,
    audio_sample_rate: int = 48000,
    duration_sec: float | None = None,
    copy_audio: bool | None = None,
    cancel_event: asyncio.Event | None = None,
    temp_cleanup: bool = True,
    on_event: EventCallback | None = None,
) -> VideoRenderResult | None:
    """Fast zero-TTS / zero-DSP cover-only re-render with atomic staged swap.

    Re-renders ``cover.png`` and ``thumbnail.jpg`` from ``source_cover_path`` (or
    procedural ``video_config.visual_theme``), then optionally re-encodes ONLY the
    video stream and stream-copies the existing mastered audio (``-c:a copy``) from
    ``output.mp4`` or ``output.m4a`` (or encodes AAC if given ``master.wav``).
    """
    cover_dst = Path(cover_png_out)
    thumb_dst = Path(thumbnail_jpg_out)
    mp4_dst = Path(output_mp4) if output_mp4 is not None else None
    stage_dir = cover_dst.parent
    await asyncio.to_thread(_make_dir_sync, stage_dir)

    nonce = f"cov_{os.getpid()}_{id(video_config) & 0xFFFF:x}"
    staged_cover = stage_dir / f".{nonce}_cover.png"
    staged_thumb = stage_dir / f".{nonce}_thumbnail.jpg"
    staged_mp4 = (mp4_dst.parent / f".{nonce}_output.mp4") if mp4_dst is not None else None
    staged_temps: list[Path] = [staged_cover, staged_thumb]
    if staged_mp4 is not None:
        staged_temps.append(staged_mp4)

    succeeded = False
    try:
        width, height = video_config.dimensions
        await asyncio.to_thread(
            render_cover_image_sync,
            staged_cover,
            width,
            height,
            video_config.visual_theme,
            source_cover_path=source_cover_path,
            thumbnail_path=staged_thumb,
        )

        vid_res: VideoRenderResult | None = None
        staged_pairs: list[tuple[Path, Path]] = [
            (staged_cover, cover_dst),
            (staged_thumb, thumb_dst),
        ]

        if mp4_dst is not None and staged_mp4 is not None:
            eff_dur = float(duration_sec) if duration_sec is not None else 0.0
            if eff_dur <= 0.1:
                probe = await probe_media_info(
                    audio_source_path,
                    ffmpeg_path=video_config.ffmpeg_path,
                    cancel_event=cancel_event,
                )
                eff_dur = float(probe.get("format", {}).get("duration", 0.0) or 0.0)
            if eff_dur <= 0.1:
                raise RuntimeError("无法探测原音视频时长，无法执行快速封面重封装")

            src_ext = Path(audio_source_path).suffix.lower()
            use_copy = (
                bool(copy_audio)
                if copy_audio is not None
                else src_ext in (".mp4", ".m4a", ".aac")
            )
            vid_res = await render_video_mp4(
                audio_source_path,
                staged_cover,
                staged_mp4,
                duration_sec=eff_dur,
                video_config=video_config,
                audio_sample_rate=audio_sample_rate,
                ass_path=ass_path,
                burn_subtitles=burn_subtitles,
                copy_audio=use_copy,
                cancel_event=cancel_event,
                temp_cleanup=temp_cleanup,
                on_event=on_event,
            )
            staged_pairs.append((staged_mp4, mp4_dst))

        await asyncio.to_thread(_commit_files_atomic_sync, staged_pairs)
        succeeded = True
        if vid_res is not None and mp4_dst is not None:
            return VideoRenderResult(
                output_path=str(mp4_dst),
                encoder_used=vid_res.encoder_used,
                duration_sec=vid_res.duration_sec,
                file_size_bytes=vid_res.file_size_bytes,
                width=vid_res.width,
                height=vid_res.height,
                probe_info=vid_res.probe_info,
            )
        return None
    finally:
        if temp_cleanup or not succeeded:
            for tmp_p in staged_temps:
                await asyncio.to_thread(_unlink_file_silent_sync, tmp_p)


def _replace_encoder_args(cmd: list[str], *, crf: int, fps: int) -> list[str]:
    """Swap hardware encoder flags in cmd to safe libx264 flags."""
    if "-c:v" not in cmd or "-c:a" not in cmd:
        return cmd
    start = cmd.index("-c:v")
    end = cmd.index("-c:a")
    return cmd[:start] + _encoder_video_args("libx264", crf=crf, fps=fps) + cmd[end:]


__all__ = [
    "LoudnormResult",
    "VideoRenderResult",
    "build_bokeh_loop_rgba_bytes_sync",
    "decode_audio_bytes_to_wav",
    "decode_audio_file_to_stereo_wav",
    "detect_best_h264_encoder",
    "encode_standalone_audio",
    "find_ffmpeg_binary",
    "find_ffprobe_binary",
    "is_unc_path",
    "master_audio_loudnorm",
    "normalize_loudness_two_pass",
    "probe_media_info",
    "render_cover_image_sync",
    "render_video_mp4",
    "rerender_video_with_cover",
    "validate_ffmpeg_path",
    "validate_sofa_path",
]
