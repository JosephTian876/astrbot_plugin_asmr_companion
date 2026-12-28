"""AstrBot logger shim for astrbot_host (ZERO stdlib logging, ZERO print)."""

from __future__ import annotations

from typing import Any


class _NullLogger:
    """Silent fallback logger used only when running outside AstrBot runtime."""

    def debug(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        return None

    def info(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        return None

    def warning(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        return None

    def error(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        return None

    def exception(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        return None


try:
    from astrbot.api import logger as _astrbot_logger

    logger: Any = _astrbot_logger
except Exception:  # pragma: no cover - standalone / pure pytest without AstrBot
    logger = _NullLogger()


__all__ = ["logger"]
