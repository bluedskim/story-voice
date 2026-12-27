#!/usr/bin/env python3
"""Generation worker idle TTS unload (no real MLX weights)."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generation_service as generation_service_mod
from generation_backends import GenerationBackend
from generation_service import GenerationService, JobState
import mlx_memory


def _patch_idle_timeout(seconds: int):
    return patch.object(generation_service_mod, "idle_unload_seconds", return_value=seconds)


class _TrackingBackend(GenerationBackend):
    def __init__(self) -> None:
        self.tts_loaded = True
        self.idle_unloads = 0
        self.generations = 0

    def idle_tts_is_loaded(self) -> bool:
        return self.tts_loaded

    def idle_unload_tts_if_loaded(self) -> bool:
        if not self.tts_loaded:
            return False
        self.tts_loaded = False
        self.idle_unloads += 1
        mlx_memory.release_mlx_memory_after_unload()
        return True

    def generate_story(self, story_id, story_text, output_path, on_progress, **kwargs) -> None:
        del story_id, story_text, kwargs
        if not self.tts_loaded:
            self.tts_loaded = True
        self.generations += 1
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"fake")
        on_progress(1, 1, "s")


def _fake_clock(start: float = 0.0) -> tuple[callable, callable]:
    value = start

    def now() -> float:
        return value

    def advance(seconds: float) -> None:
        nonlocal value
        value += seconds

    return now, advance


def test_idle_unload_after_timeout_calls_release_helpers() -> None:
    now, advance = _fake_clock(0.0)
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    release_mock = MagicMock()
    with _patch_idle_timeout(600):
        with patch("mlx_memory.release_mlx_memory_after_unload", release_mock):
            advance(601)
            svc._idle_unload_if_needed()
    assert backend.idle_unloads == 1
    release_mock.assert_called_once()


def test_idle_unload_disabled_when_timeout_zero() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    with _patch_idle_timeout(0):
        advance(10_000)
        svc._idle_unload_if_needed()
    assert backend.idle_unloads == 0


def test_queued_job_prevents_idle_unload() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    with _patch_idle_timeout(60):
        svc._queue.put_nowait("pending-job")
        advance(120)
        svc._idle_unload_if_needed()
    assert backend.idle_unloads == 0


def test_enqueue_resets_idle_timer() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    with _patch_idle_timeout(100):
        advance(90)
        with svc._lock:
            svc._touch_activity_unsafe()
        svc._idle_unload_if_needed()
        assert backend.idle_unloads == 0
        advance(101)
        svc._idle_unload_if_needed()
    assert backend.idle_unloads == 1


def test_running_job_blocks_idle_unload() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    job_id = "j1"
    from generation_service import GenerationJob

    with svc._lock:
        svc._jobs[job_id] = GenerationJob(job_id=job_id, user_id=1, story_ids=["x"], state=JobState.RUNNING)
        svc._order.append(job_id)
    with _patch_idle_timeout(10):
        advance(100)
        svc._idle_unload_if_needed()
    assert backend.idle_unloads == 0


def _story_voice_log_messages() -> tuple[list[str], logging.Handler]:
    messages: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    handler = _Capture()
    root = logging.getLogger("story_voice")
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return messages, handler


def test_idle_memory_logs_skipped_when_tts_not_loaded() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    backend.tts_loaded = False
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    messages, handler = _story_voice_log_messages()
    try:
        with _patch_idle_timeout(60):
            with patch("mlx_memory.mlx_memory_snapshot_mb", return_value=(100.0, 50.0)):
                advance(120)
                svc._idle_unload_if_needed()
    finally:
        logging.getLogger("story_voice").removeHandler(handler)
    assert backend.idle_unloads == 0
    joined = "\n".join(messages)
    assert "MLX memory" not in joined
    assert "Idle TTS unload" not in joined


def test_idle_unload_emits_service_logs() -> None:
    now, advance = _fake_clock()
    backend = _TrackingBackend()
    svc = GenerationService(backend=backend, _clock=now, _start_worker=False)
    messages, handler = _story_voice_log_messages()
    try:
        with _patch_idle_timeout(600):
            with patch("mlx_memory.mlx_memory_snapshot_mb", return_value=(200.0, 80.0)):
                advance(601)
                svc._idle_unload_if_needed()
    finally:
        logging.getLogger("story_voice").removeHandler(handler)
    joined = "\n".join(messages)
    assert "MLX memory before idle TTS unload" in joined
    assert "Idle TTS unload: no jobs for 600s" in joined
    assert "MLX memory after idle TTS unload" in joined
    assert backend.idle_unloads == 1


def test_generation_after_idle_unload_succeeds() -> None:
    """Unload via idle hook; next generate_story reloads transparently."""
    backend = _TrackingBackend()
    backend.tts_loaded = True
    assert backend.idle_unload_tts_if_loaded()
    assert not backend.tts_loaded
    with __import__("tempfile").TemporaryDirectory() as tmp:
        out = Path(tmp) / "a.m4a"
        backend.generate_story("s", "text", out, lambda *_: None)
    assert backend.generations == 1
    assert backend.tts_loaded


def main() -> int:
    test_idle_unload_after_timeout_calls_release_helpers()
    test_idle_unload_disabled_when_timeout_zero()
    test_queued_job_prevents_idle_unload()
    test_enqueue_resets_idle_timer()
    test_running_job_blocks_idle_unload()
    test_idle_memory_logs_skipped_when_tts_not_loaded()
    test_idle_unload_emits_service_logs()
    test_generation_after_idle_unload_succeeds()
    print("OK: idle TTS unload")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())