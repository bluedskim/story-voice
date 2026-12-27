"""Single-worker generation queue with atomic audio replace."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from queue import Empty, Full, Queue
from typing import Callable, TypeVar

ROOT = Path(__file__).resolve().parents[1]

from audio_quality_config import resolve_asr_verify
from generation_backends import GenerationBackend, get_backend
from mlx_memory import idle_unload_seconds, log_idle_unload_memory
from story_catalog import list_stories, load_story, write_manifest
from default_narration import (
    SYSTEM_USER_ID,
    DefaultReferenceUnavailable,
    LOCAL_ONLY_VOICES,
    can_generate_default_narration,
    default_story_audio,
    local_only_reference_detail,
    story_default_voice,
)
from user_storage import ensure_user_reference, user_audio_dir, user_story_audio

MANIFEST_PATH = ROOT / "web" / "catalog.json"

MAX_QUEUE_LEN = 2  # pending jobs besides the running one

log = logging.getLogger("story_voice.generation")


class StoryNotFoundError(Exception):
    def __init__(self, story_id: str) -> None:
        self.story_id = story_id
        super().__init__(f"unknown story: {story_id}")


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GenerationJob:
    job_id: str
    user_id: int
    story_ids: list[str]
    asr_verify: bool = False
    state: JobState = JobState.QUEUED
    current_story_id: str | None = None
    chunk_index: int = 0
    chunk_total: int = 0
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_public(self) -> dict:
        return {
            "jobId": self.job_id,
            "storyIds": self.story_ids,
            "state": self.state.value,
            "currentStoryId": self.current_story_id,
            "chunkIndex": self.chunk_index,
            "chunkTotal": self.chunk_total,
            "error": self.error,
            "asrVerify": self.asr_verify,
        }


@dataclass
class EnqueueResult:
    job: GenerationJob
    created: bool


_Clock = TypeVar("_Clock", bound=Callable[[], float])


class GenerationService:
    def __init__(
        self,
        backend: GenerationBackend | None = None,
        on_catalog_refresh: Callable[[int], None] | None = None,
        *,
        _clock: _Clock | None = None,
        _start_worker: bool = True,
    ) -> None:
        self._backend = backend or get_backend()
        self._on_catalog_refresh = on_catalog_refresh
        self._queue: Queue[str] = Queue(maxsize=MAX_QUEUE_LEN)
        self._jobs: dict[str, GenerationJob] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self._clock = _clock or time.monotonic
        self._last_activity = self._clock()
        self._worker = threading.Thread(target=self._run_worker, name="generation-worker", daemon=True)
        if _start_worker:
            self._worker.start()

    @staticmethod
    def catalog_ids() -> set[str]:
        return {s.id for s in list_stories()}

    def _get_job(self, job_id: str) -> GenerationJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _active_story_ids(self, user_id: int) -> set[str]:
        with self._lock:
            active: set[str] = set()
            for jid in self._order:
                job = self._jobs.get(jid)
                if not job or job.user_id != user_id:
                    continue
                if job.state not in {JobState.QUEUED, JobState.RUNNING}:
                    continue
                active.update(job.story_ids)
            return active

    def _find_active_job_for_story(self, user_id: int, story_id: str) -> GenerationJob | None:
        with self._lock:
            for jid in reversed(self._order):
                job = self._jobs.get(jid)
                if not job or job.user_id != user_id:
                    continue
                if job.state not in {JobState.QUEUED, JobState.RUNNING}:
                    continue
                if story_id in job.story_ids:
                    return job
        return None

    def _find_any_active_job(self, user_id: int) -> GenerationJob | None:
        with self._lock:
            for jid in reversed(self._order):
                job = self._jobs.get(jid)
                if job and job.user_id == user_id and job.state in {JobState.QUEUED, JobState.RUNNING}:
                    return job
        return None

    def enqueue_story(
        self,
        story_id: str,
        user_id: int,
        *,
        is_admin: bool = False,
        asr_verify_request: bool | None = None,
    ) -> EnqueueResult:
        if story_id not in self.catalog_ids():
            raise StoryNotFoundError(story_id)
        existing = self._find_active_job_for_story(user_id, story_id)
        if existing:
            return EnqueueResult(job=existing, created=False)
        return EnqueueResult(
            job=self._enqueue(
                user_id,
                [story_id],
                is_admin=is_admin,
                asr_verify_request=asr_verify_request,
            ),
            created=True,
        )

    def enqueue_missing_default_stories(self) -> EnqueueResult | None:
        """Generate shared default audio for any catalog story that lacks it."""
        missing = [
            s.id
            for s in list_stories()
            if not default_story_audio(s.id).is_file() and can_generate_default_narration(s.id)
        ]
        skipped = [
            s.id
            for s in list_stories()
            if not default_story_audio(s.id).is_file() and not can_generate_default_narration(s.id)
        ]
        for story_id in skipped:
            voice = story_default_voice(story_id)
            if voice in LOCAL_ONLY_VOICES:
                detail = local_only_reference_detail(voice)
            else:
                detail = "reference files missing"
            log.warning(
                "Skipping default narration enqueue for %s: %s reference wav not found (%s)",
                story_id,
                voice,
                detail,
            )
        if not missing:
            return None
        active = self._active_story_ids(SYSTEM_USER_ID)
        ids = [sid for sid in missing if sid not in active]
        if not ids:
            existing = self._find_any_active_job(SYSTEM_USER_ID)
            if existing:
                return EnqueueResult(job=existing, created=False)
            return None
        return EnqueueResult(
            job=self._enqueue(SYSTEM_USER_ID, ids, is_admin=False, asr_verify_request=False),
            created=True,
        )

    def _enqueue(
        self,
        user_id: int,
        story_ids: list[str],
        *,
        is_admin: bool = False,
        asr_verify_request: bool | None = None,
    ) -> GenerationJob:
        if not story_ids:
            raise ValueError("no stories")
        job_id = str(uuid.uuid4())
        job = GenerationJob(
            job_id=job_id,
            user_id=user_id,
            story_ids=story_ids,
            asr_verify=resolve_asr_verify(asr_verify_request),
        )
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            if len(self._order) > 20:
                for old_id in self._order[:-20]:
                    self._jobs.pop(old_id, None)
                self._order = self._order[-20:]
            self._touch_activity_unsafe()
        try:
            self._queue.put_nowait(job_id)
        except Full:
            job.state = JobState.FAILED
            job.error = "대기열이 가득 찼어요. 잠시 후 다시 시도해 주세요."
            raise RuntimeError(job.error)
        return job

    def status_snapshot(self, user_id: int | None = None) -> dict:
        with self._lock:
            running = None
            queued = []
            for jid in self._order:
                job = self._jobs.get(jid)
                if not job:
                    continue
                if user_id is not None and job.user_id != user_id:
                    continue
                if job.state == JobState.RUNNING:
                    running = job.to_public()
                elif job.state == JobState.QUEUED:
                    queued.append(job.to_public())
            recent = []
            for jid in reversed(self._order):
                job = self._jobs.get(jid)
                if not job:
                    continue
                if user_id is not None and job.user_id != user_id:
                    continue
                if job.state in {JobState.DONE, JobState.FAILED}:
                    recent.append(job.to_public())
                if len(recent) >= 5:
                    break
        return {
            "running": running,
            "queued": queued,
            "recent": recent,
            "maxQueue": MAX_QUEUE_LEN,
        }

    def is_busy(self, user_id: int | None = None) -> bool:
        snap = self.status_snapshot(user_id)
        return snap["running"] is not None or len(snap["queued"]) >= MAX_QUEUE_LEN

    def is_generating(self) -> bool:
        """True while TTS worker is actively generating (blocks voice ASR)."""
        with self._lock:
            for jid in reversed(self._order):
                job = self._jobs.get(jid)
                if job and job.state == JobState.RUNNING:
                    return True
        return False

    def _touch_activity_unsafe(self) -> None:
        self._last_activity = self._clock()

    def _has_running_job_unsafe(self) -> bool:
        for jid in self._order:
            job = self._jobs.get(jid)
            if job and job.state == JobState.RUNNING:
                return True
        return False

    def _idle_unload_if_needed(self) -> None:
        timeout = idle_unload_seconds()
        if timeout <= 0:
            return
        now = self._clock()
        with self._lock:
            if now - self._last_activity < timeout:
                return
            if self._has_running_job_unsafe():
                return
        if not self._queue.empty():
            with self._lock:
                self._touch_activity_unsafe()
            return
        # Re-check: a job may have been enqueued while we waited on the lock.
        if not self._queue.empty():
            return
        with self._lock:
            now = self._clock()
            if now - self._last_activity < timeout:
                return
            if self._has_running_job_unsafe():
                return
        if not self._queue.empty():
            return
        if not self._backend.idle_tts_is_loaded():
            with self._lock:
                self._touch_activity_unsafe()
            return
        log_idle_unload_memory("before idle TTS unload")
        if self._backend.idle_unload_tts_if_loaded():
            log.info(
                "Idle TTS unload: no jobs for %ds; released model and MLX cache",
                timeout,
            )
            log_idle_unload_memory("after idle TTS unload")
        with self._lock:
            self._touch_activity_unsafe()

    def _run_worker(self) -> None:
        while True:
            try:
                job_id = self._queue.get(timeout=0.5)
            except Empty:
                self._idle_unload_if_needed()
                continue
            with self._lock:
                self._touch_activity_unsafe()
            job = self._get_job(job_id)
            if not job:
                continue
            self._process_job(job)

    def _process_job(self, job: GenerationJob) -> None:
        job.state = JobState.RUNNING
        is_admin = False
        try:
            if job.user_id == SYSTEM_USER_ID:
                from default_narration import default_audio_dir

                staging_dir = default_audio_dir() / ".staging"
            else:
                from auth_db import AuthDatabase
                from auth_service import user_is_admin

                db = AuthDatabase()
                user = db.get_user_by_id(job.user_id)
                is_admin = bool(user and user_is_admin(user))
                staging_dir = user_audio_dir(job.user_id) / ".staging"

            staging_dir.mkdir(parents=True, exist_ok=True)

            for story_id in job.story_ids:
                if story_id not in self.catalog_ids():
                    raise RuntimeError(f"이야기를 찾을 수 없어요: {story_id}")
                story_path = ROOT / "content" / "stories" / f"{story_id}.txt"
                if not story_path.is_file():
                    raise RuntimeError(f"이야기를 찾을 수 없어요: {story_id}")
                story = load_story(story_path)
                job.current_story_id = story_id
                job.chunk_index = 0
                job.chunk_total = 0

                tmp_out = staging_dir / f"{story_id}.{job.job_id}.m4a"
                if job.user_id == SYSTEM_USER_ID:
                    final_out = default_story_audio(story_id)
                else:
                    final_out = user_story_audio(job.user_id, story_id)

                def on_progress(current: int, total: int, _sid: str) -> None:
                    job.chunk_index = current
                    job.chunk_total = total

                if job.user_id == SYSTEM_USER_ID:
                    from default_generation import generate_default_story

                    generate_default_story(
                        self._backend,
                        story_id,
                        story.body,
                        tmp_out,
                        on_progress,
                        verify_asr=job.asr_verify,
                    )
                else:
                    if is_admin:
                        from user_storage import migrate_legacy_voice_for_admin

                        migrate_legacy_voice_for_admin(job.user_id)
                    from user_storage import has_user_reference

                    if not has_user_reference(job.user_id):
                        raise RuntimeError("목소리 샘플이 없어요. 먼저 목소리를 저장해 주세요.")
                    from member_generation import generate_member_story

                    generate_member_story(
                        self._backend,
                        job.user_id,
                        story_id,
                        story.body,
                        tmp_out,
                        on_progress,
                        verify_asr=job.asr_verify,
                    )

                final_out.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp_out, final_out)

            write_manifest(MANIFEST_PATH)
            if self._on_catalog_refresh and job.user_id != SYSTEM_USER_ID:
                self._on_catalog_refresh(job.user_id)
            job.state = JobState.DONE
        except Exception as exc:
            job.state = JobState.FAILED
            job.error = str(exc)
        finally:
            job.finished_at = time.time()
            job.current_story_id = None
            with self._lock:
                self._touch_activity_unsafe()
