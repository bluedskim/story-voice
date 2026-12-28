#!/usr/bin/env python3
"""ASR verify path drops MLX references before gc/cache cleanup (no real MLX)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from story_narration import NarrationConfig, TtsSession, run_asr_verification


def test_tts_session_clears_model_before_unloader_runs() -> None:
    order: list[str] = []
    model = object()

    def loader() -> object:
        return model

    def unloader() -> None:
        order.append("unloader")

    session = TtsSession(loader, unloader)
    session._model = model
    with patch("story_narration.release_mlx_memory_after_unload") as after_unload:
        session.release()
        after_unload.assert_not_called()
    assert order == ["unloader"]
    assert session._model is None


def test_tts_session_without_unloader_uses_after_unload() -> None:
    session = TtsSession(lambda: object(), None)
    session._model = object()
    with patch("story_narration.release_mlx_memory_after_unload") as after_unload:
        session.release()
        after_unload.assert_called_once()
    assert session._model is None


def test_finish_asr_verify_releases_leftover_tts_reference() -> None:
    unloader_called = False

    def unloader() -> None:
        nonlocal unloader_called
        unloader_called = True

    session = TtsSession(lambda: object(), unloader)
    session._model = object()

    class FakeAsr:
        unload_count = 0

        def unload(self) -> None:
            FakeAsr.unload_count += 1

    from story_narration import _finish_asr_verify_memory

    with patch("mlx_memory.release_mlx_memory_after_unload", MagicMock()):
        _finish_asr_verify_memory(session, FakeAsr())  # type: ignore[arg-type]

    assert FakeAsr.unload_count == 1
    assert unloader_called
    assert session._model is None


def test_run_asr_verification_finishes_with_mlx_after_unload() -> None:
    after_unload = MagicMock()

    class FakeAsr:
        def __init__(self, *_a, **_k) -> None:
            self._model = object()

        def load(self) -> None:
            pass

        def unload(self) -> None:
            self._model = None
            after_unload()

    gen_model: list[object | None] = [object()]
    unloads = 0

    def unloader() -> None:
        nonlocal unloads
        unloads += 1
        gen_model[0] = None
        after_unload()

    session = TtsSession(lambda: gen_model[0], unloader)

    def fake_score(_asr, _path, _text):
        return 0.0, ""

    chunks = [("한 줄.", "sentence", "narration")]
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "chunk_0000.wav"
        path.write_bytes(b"")
        with patch("story_narration.MlxQwenAsr", FakeAsr):
            with patch("story_narration.score_chunk", fake_score):
                run_asr_verification(
                    chunks,
                    [path],
                    session,
                    NarrationConfig(verify_asr=True, max_asr_retries=0),
                    lambda *_a, **_k: 24000,
                )
    assert gen_model[0] is None
    assert unloads >= 1
    assert after_unload.call_count >= 2


def main() -> int:
    test_tts_session_clears_model_before_unloader_runs()
    test_tts_session_without_unloader_uses_after_unload()
    test_finish_asr_verify_releases_leftover_tts_reference()
    test_run_asr_verification_finishes_with_mlx_after_unload()
    print("OK: ASR MLX cleanup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())