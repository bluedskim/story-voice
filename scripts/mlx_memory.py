"""MLX memory helpers: cache limits, release after TTS/ASR unload."""

from __future__ import annotations

import gc
import logging
import os
from typing import Callable

log = logging.getLogger("story_voice.mlx_memory")

DEFAULT_MLX_CACHE_LIMIT_MB = 1024
DEFAULT_IDLE_UNLOAD_SECONDS = 600


def idle_unload_seconds() -> int:
    raw = os.environ.get("STORY_VOICE_IDLE_UNLOAD_SECONDS", "").strip()
    if not raw:
        return DEFAULT_IDLE_UNLOAD_SECONDS
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_IDLE_UNLOAD_SECONDS


def mlx_cache_limit_mb() -> int:
    raw = os.environ.get("STORY_VOICE_MLX_CACHE_LIMIT_MB", "").strip()
    if not raw:
        return DEFAULT_MLX_CACHE_LIMIT_MB
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_MLX_CACHE_LIMIT_MB


def _mlx_set_cache_limit(limit_bytes: int) -> int | None:
    try:
        import mlx.core as mx
    except ImportError:
        return None
    setter: Callable[[int], int] | None = getattr(mx, "set_cache_limit", None)
    if setter is None:
        metal = getattr(mx, "metal", None)
        setter = getattr(metal, "set_cache_limit", None) if metal else None
    if setter is None:
        return None
    try:
        return setter(limit_bytes)
    except Exception:
        return None


def configure_mlx_cache_limit() -> int | None:
    """Apply STORY_VOICE_MLX_CACHE_LIMIT_MB. Returns applied limit bytes, or None if disabled/unavailable."""
    limit_mb = mlx_cache_limit_mb()
    if limit_mb <= 0:
        return None
    limit_bytes = limit_mb * 1024 * 1024
    previous = _mlx_set_cache_limit(limit_bytes)
    if previous is not None:
        log.info(
            "MLX cache limit set to %d MB (was %d MB)",
            limit_mb,
            int(previous / (1024 * 1024)),
        )
        return limit_bytes
    return None


def mlx_memory_snapshot_mb() -> tuple[float | None, float | None]:
    """Active and cache memory in MB when mlx is available."""
    try:
        import mlx.core as mx
    except ImportError:
        return None, None

    active_get = getattr(mx, "get_active_memory", None)
    cache_get = getattr(mx, "get_cache_memory", None)
    if active_get is None:
        metal = getattr(mx, "metal", None)
        if metal is not None:
            active_get = getattr(metal, "get_active_memory", None)
            cache_get = getattr(metal, "get_cache_memory", None)
    active_mb = active_get() / 1e6 if active_get else None
    cache_mb = cache_get() / 1e6 if cache_get else None
    return active_mb, cache_mb


def release_mlx_memory(*, collect_gc: bool = False) -> None:
    if collect_gc:
        gc.collect()
    try:
        import mlx.core as mx

        mx.clear_cache()
    except Exception:
        pass


def release_mlx_memory_after_unload() -> None:
    """gc + clear MLX buffer cache after dropping heavy model references."""
    release_mlx_memory(collect_gc=True)


def log_idle_unload_memory(phase: str) -> None:
    active_mb, cache_mb = mlx_memory_snapshot_mb()
    if active_mb is None and cache_mb is None:
        return
    parts = []
    if active_mb is not None:
        parts.append(f"active={active_mb:.0f}MB")
    if cache_mb is not None:
        parts.append(f"cache={cache_mb:.0f}MB")
    log.info("MLX memory %s: %s", phase, ", ".join(parts))