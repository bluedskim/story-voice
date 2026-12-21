#!/usr/bin/env python3
"""mlx_memory cache limit helpers (no real MLX install required)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import mlx_memory


def _mlx_modules(mx: MagicMock) -> dict[str, MagicMock]:
    mlx_pkg = MagicMock()
    mlx_pkg.core = mx
    return {"mlx": mlx_pkg, "mlx.core": mx}


def test_configure_cache_limit_calls_mlx_setter() -> None:
    mx = MagicMock()
    mx.set_cache_limit.return_value = 2048 * 1024 * 1024
    with patch.dict(os.environ, {"STORY_VOICE_MLX_CACHE_LIMIT_MB": "512"}):
        with patch.dict(sys.modules, _mlx_modules(mx)):
            applied = mlx_memory.configure_mlx_cache_limit()
    assert applied == 512 * 1024 * 1024
    mx.set_cache_limit.assert_called_once_with(512 * 1024 * 1024)


def test_configure_cache_limit_disabled_when_zero() -> None:
    mx = MagicMock()
    with patch.dict(os.environ, {"STORY_VOICE_MLX_CACHE_LIMIT_MB": "0"}):
        with patch.dict(sys.modules, _mlx_modules(mx)):
            assert mlx_memory.configure_mlx_cache_limit() is None
    mx.set_cache_limit.assert_not_called()


def test_configure_cache_limit_falls_back_to_metal_api() -> None:
    mx = MagicMock(spec=[])
    metal = MagicMock()
    metal.set_cache_limit.return_value = 0
    mx.metal = metal
    with patch.dict(os.environ, {"STORY_VOICE_MLX_CACHE_LIMIT_MB": "1024"}):
        with patch.dict(sys.modules, _mlx_modules(mx)):
            applied = mlx_memory.configure_mlx_cache_limit()
    assert applied == 1024 * 1024 * 1024
    metal.set_cache_limit.assert_called_once_with(1024 * 1024 * 1024)


def test_release_after_unload_collects_and_clears() -> None:
    mx = MagicMock()
    gc_mock = MagicMock()
    with patch("mlx_memory.gc.collect", gc_mock):
        with patch.dict(sys.modules, _mlx_modules(mx)):
            mlx_memory.release_mlx_memory_after_unload()
    gc_mock.assert_called_once()
    mx.clear_cache.assert_called_once()


def main() -> int:
    test_configure_cache_limit_calls_mlx_setter()
    test_configure_cache_limit_disabled_when_zero()
    test_configure_cache_limit_falls_back_to_metal_api()
    test_release_after_unload_collects_and_clears()
    print("OK: mlx_memory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())