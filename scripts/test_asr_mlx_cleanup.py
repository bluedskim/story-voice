#!/usr/bin/env python3
"""ASR verify path drops MLX references before gc/cache cleanup (no real MLX)."""

from __future__ import annotations

import sys
import tempfile
import weakref
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from story_narration import (
    NarrationConfig,
    TtsSession,
    _finish_asr_verify_memory,
    run_asr_verification,
)


def test_tts_session_clears_model_before_unloader_runs() -> None:
    model = object()
    session = TtsSession(lambda: model, None)
    session._model = model

    def unloader() -> None:
        assert session._model is None

    session._unloader = unloader
    with patch("story_narration.release_mlx_memory_after_unload"):
        session.release()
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


def test_retry_round_unloader_runs_without_tts_reference() -> None:
    class _TtsWeights:
        pass

    gen_holder: list[object | None] = [_TtsWeights()]
    retry_model_ref: list[weakref.ReferenceType[_TtsWeights] | None] = [None]
    unload_checks: list[bool] = []

    def loader() -> object:
        if gen_holder[0] is None:
            gen_holder[0] = _TtsWeights()
        return gen_holder[0]

    def unloader() -> None:
        assert session._model is None
        gen_holder[0] = None
        tracked = retry_model_ref[0]
        if tracked is not None:
            unload_checks.append(tracked() is None)
            retry_model_ref[0] = None

    session = TtsSession(loader, unloader)
    session._model = loader()

    class FakeAsr:
        def __init__(self, *_a, **_k) -> None:
            pass

        def load(self) -> None:
            pass

        def unload(self) -> None:
            pass

    scores = [0.9, 0.0, 0.0]

    def fake_score(_asr, _path, _text):
        return scores.pop(0), "hyp"

    synth_calls = 0

    def fake_synth(m, _chunk, _path) -> int:
        nonlocal synth_calls
        synth_calls += 1
        retry_model_ref[0] = weakref.ref(m)
        return 24000

    chunks = [("첫.", "sentence", "narration"), ("둘.", "sentence", "narration")]
    with tempfile.TemporaryDirectory() as td:
        paths = [Path(td) / f"chunk_{i:04d}.wav" for i in range(2)]
        for p in paths:
            p.write_bytes(b"")
        with patch("story_narration.MlxQwenAsr", FakeAsr):
            with patch("story_narration.score_chunk", fake_score):
                run_asr_verification(
                    chunks,
                    paths,
                    session,
                    NarrationConfig(verify_asr=True, max_asr_retries=1, cer_threshold=0.5),
                    fake_synth,
                )
    assert synth_calls == 1
    assert unload_checks, "expected unloader during retry release"
    assert unload_checks[-1] is True, unload_checks


def test_run_asr_verification_cleanup_on_exception() -> None:
    finish_calls = 0

    def counting_finish(session: TtsSession, asr: object) -> None:
        nonlocal finish_calls
        finish_calls += 1
        _finish_asr_verify_memory(session, asr)  # type: ignore[arg-type]

    class FakeAsr:
        def __init__(self, *_a, **_k) -> None:
            pass

        def unload(self) -> None:
            pass

    session = TtsSession(lambda: object(), lambda: None)
    chunks = [("한 줄.", "sentence", "narration")]

    def boom(*_a, **_k):
        raise RuntimeError("score failed")

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "chunk_0000.wav"
        path.write_bytes(b"")
        with patch("story_narration.MlxQwenAsr", FakeAsr):
            with patch("story_narration.score_chunk", boom):
                with patch("story_narration._finish_asr_verify_memory", counting_finish):
                    try:
                        run_asr_verification(
                            chunks,
                            [path],
                            session,
                            NarrationConfig(verify_asr=True),
                            lambda *_a, **_k: 24000,
                        )
                    except RuntimeError as exc:
                        assert str(exc) == "score failed"
                    else:
                        raise AssertionError("expected RuntimeError")

    assert finish_calls == 1


def main() -> int:
    test_tts_session_clears_model_before_unloader_runs()
    test_tts_session_without_unloader_uses_after_unload()
    test_finish_asr_verify_releases_leftover_tts_reference()
    test_run_asr_verification_finishes_with_mlx_after_unload()
    test_retry_round_unloader_runs_without_tts_reference()
    test_run_asr_verification_cleanup_on_exception()
    print("OK: ASR MLX cleanup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
