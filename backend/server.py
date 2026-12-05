from __future__ import annotations

import asyncio
import json
import queue
import re
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .asr_engine import GpuBusyError, TranscriptionCancelled, run_transcription_pipeline
from .autostart import get_autostart_enabled, set_autostart_enabled
from .chunk_planner import normalize_audio_to_wav
from .config import (
    AUDIO_DIR,
    DEFAULT_ALIGNER_MODEL,
    DEFAULT_ASR_MODEL,
    FRONTEND_DIST,
    SAMPLE_RATE,
    SUPPORTED_MEDIA_EXTENSIONS,
    WORK_DIR,
    discover_local_asr_models,
    ensure_directories,
    get_gpu_status,
    resolve_ffmpeg,
)
from .database import Database
from .diarizer import (
    download_diarization_models,
    get_diarization_model_status,
    rediarize_existing_utterances,
)
from .exporter import export_json, export_markdown, export_srt, export_txt
from .hotkey import GlobalSilentHotkeyListener
from .llm_hub import PROVIDER_PRESETS, fetch_provider_models
from .recorder import MeetingRecorder, list_audio_devices
from .summarizer import SUMMARY_TEMPLATES, stream_meeting_qa, stream_meeting_summary
from .updater import AutoUpdater
from .version import APP_VERSION, GITHUB_REPO_URL


class TranscriptionJobManager:
    """Serialized GPU transcription queue with live SSE broadcasting and cancellation."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._lock = threading.Lock()
        self._active_meeting_id: str | None = None
        self._cancel_events: dict[str, threading.Event] = {}
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
        self._partial_segments: dict[str, list[dict[str, Any]]] = {}
        self._worker = threading.Thread(target=self._run_loop, name="echonote-gpu-worker", daemon=True)
        self._worker.start()

    @property
    def active_meeting_id(self) -> str | None:
        with self._lock:
            return self._active_meeting_id

    def get_partial_segments(self, meeting_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._partial_segments.get(meeting_id, []))

    def subscribe(self, meeting_id: str, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        with self._lock:
            self._subscribers.setdefault(meeting_id, []).append((loop, q))
        return q

    def unsubscribe(self, meeting_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(meeting_id, [])
            self._subscribers[meeting_id] = [(lp, sq) for lp, sq in subs if sq is not q]
            if not self._subscribers[meeting_id]:
                self._subscribers.pop(meeting_id, None)

    def _broadcast(self, meeting_id: str, event: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(meeting_id, []))
        for loop, q in subs:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._put_nowait_safe, q, event)
            except RuntimeError:
                pass

    @staticmethod
    def _put_nowait_safe(q: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        try:
            if q.full():
                q.get_nowait()
            q.put_nowait(event)
        except Exception:
            pass

    def enqueue(self, meeting_id: str, options: dict[str, Any] | None = None) -> None:
        cancel_ev = threading.Event()
        with self._lock:
            self._cancel_events[meeting_id] = cancel_ev
            self._partial_segments[meeting_id] = []
        self.db.update_meeting(
            meeting_id,
            status="queued",
            error_message="",
            progress={"stage": "queued", "step": 0, "total_steps": 5, "percent": 0, "message": "Queued for GPU..."},
        )
        self._broadcast(
            meeting_id,
            {"type": "progress", "stage": "queued", "step": 0, "total_steps": 5, "percent": 0, "message": "Queued for GPU..."},
        )
        self._queue.put({"meeting_id": meeting_id, "options": options or {}, "cancel_event": cancel_ev})

    def cancel(self, meeting_id: str) -> bool:
        with self._lock:
            ev = self._cancel_events.get(meeting_id)
            if ev:
                ev.set()
                return True
        return False

    def _run_loop(self) -> None:
        while True:
            job = self._queue.get()
            meeting_id = job["meeting_id"]
            options = job["options"]
            cancel_ev: threading.Event = job["cancel_event"]

            if cancel_ev.is_set():
                self.db.update_meeting(meeting_id, status="cancelled", error_message="Cancelled before start.")
                self._broadcast(meeting_id, {"type": "cancelled", "message": "Cancelled."})
                self._queue.task_done()
                continue

            meeting = self.db.get_meeting(meeting_id, include_details=False)
            if not meeting:
                self._queue.task_done()
                continue

            with self._lock:
                self._active_meeting_id = meeting_id

            try:
                settings = self.db.get_settings()
                self.db.update_meeting(meeting_id, status="processing", error_message="")

                source_path = Path(meeting["audio_path"])
                norm_wav = Path(meeting.get("normalized_wav_path") or (AUDIO_DIR / f"{meeting_id}_16k.wav"))
                self.db.update_meeting(meeting_id, normalized_wav_path=str(norm_wav))

                asr_path = Path(options.get("asr_model_path") or settings.get("asr_model_path") or DEFAULT_ASR_MODEL)
                aligner_path = Path(
                    options.get("aligner_model_path") or settings.get("aligner_model_path") or DEFAULT_ALIGNER_MODEL
                )
                chunk_seconds = int(options.get("chunk_seconds") or meeting.get("chunk_seconds") or settings.get("chunk_seconds", 90))
                language = options.get("language") or meeting.get("language") or settings.get("default_language", "Auto")
                enable_alignment = bool(options.get("enable_alignment", settings.get("enable_alignment", True)))
                enable_diarization = bool(
                    options.get("enable_diarization", meeting.get("diarization_enabled", settings.get("enable_diarization", True)))
                )
                num_speakers = int(
                    options.get(
                        "diarization_num_speakers",
                        meeting.get("diarization_num_speakers", settings.get("diarization_num_speakers", 0)),
                    )
                )
                threshold = float(options.get("diarization_threshold", settings.get("diarization_threshold", 0.65)))

                def on_event(ev: dict[str, Any]) -> None:
                    db_patch: dict[str, Any] = {
                        "progress": {
                            "stage": ev["stage"],
                            "step": ev["step"],
                            "total_steps": ev["total_steps"],
                            "percent": ev["percent"],
                            "message": ev["message"],
                            "chunk_current": ev.get("chunk_current"),
                            "chunk_total": ev.get("chunk_total"),
                        }
                    }
                    if "duration_sec" in ev:
                        db_patch["duration_sec"] = ev["duration_sec"]
                    if "waveform" in ev:
                        db_patch["waveform"] = ev["waveform"]
                    self.db.update_meeting(meeting_id, **db_patch)

                    if "partial_segment" in ev:
                        with self._lock:
                            self._partial_segments.setdefault(meeting_id, []).append(ev["partial_segment"])

                    # Avoid sending huge waveform array over every SSE tick
                    sse_ev = {k: v for k, v in ev.items() if k != "waveform"}
                    sse_ev["type"] = "progress"
                    self._broadcast(meeting_id, sse_ev)

                result = run_transcription_pipeline(
                    meeting_id=meeting_id,
                    source_path=source_path,
                    normalized_wav_path=norm_wav,
                    language=language,
                    asr_model_path=asr_path,
                    aligner_model_path=aligner_path,
                    chunk_seconds=chunk_seconds,
                    enable_alignment=enable_alignment,
                    enable_diarization=enable_diarization,
                    diarization_num_speakers=num_speakers,
                    diarization_threshold=threshold,
                    cancel_event=cancel_ev,
                    on_event=on_event,
                )

                self.db.replace_utterances(meeting_id, result["utterances"])
                self.db.update_meeting(
                    meeting_id,
                    status="completed",
                    duration_sec=result["duration_sec"],
                    detected_language=result["detected_language"],
                    asr_model=asr_path.name,
                    waveform=result["waveform"],
                    speaker_map=result["speaker_map"],
                    speaker_count=result["speaker_count"],
                    error_message=result.get("diarization_note") or "",
                    progress={
                        "stage": "completed",
                        "step": 5 if enable_diarization else 4,
                        "total_steps": 5 if enable_diarization else 4,
                        "percent": 100,
                        "message": f"Completed in {result['elapsed_sec']}s",
                    },
                )
                self._broadcast(
                    meeting_id,
                    {
                        "type": "completed",
                        "duration_sec": result["duration_sec"],
                        "speaker_count": result["speaker_count"],
                        "utterance_count": len(result["utterances"]),
                        "elapsed_sec": result["elapsed_sec"],
                        "diarization_note": result.get("diarization_note") or "",
                    },
                )
            except TranscriptionCancelled as exc:
                self.db.update_meeting(
                    meeting_id,
                    status="interrupted",
                    error_message=f"{exc} (Checkpoints preserved — click Resume to continue.)",
                )
                self._broadcast(meeting_id, {"type": "cancelled", "message": str(exc)})
            except GpuBusyError as exc:
                self.db.update_meeting(meeting_id, status="failed", error_message=str(exc))
                self._broadcast(meeting_id, {"type": "error", "message": str(exc)})
            except Exception as exc:
                self.db.update_meeting(meeting_id, status="failed", error_message=str(exc))
                self._broadcast(meeting_id, {"type": "error", "message": str(exc)})
            finally:
                with self._lock:
                    if self._active_meeting_id == meeting_id:
                        self._active_meeting_id = None
                    self._cancel_events.pop(meeting_id, None)
                    self._partial_segments.pop(meeting_id, None)
                self._queue.task_done()


# ---------- Pydantic Request Models ----------

class ImportPathRequest(BaseModel):
    path: str
    title: str | None = None
    language: str | None = None
    chunk_seconds: int | None = None
    enable_diarization: bool | None = None
    diarization_num_speakers: int | None = None


class MeetingPatchRequest(BaseModel):
    title: str | None = None
    speaker_map: dict[str, str] | None = None
    language: str | None = None


class RetranscribeRequest(BaseModel):
    language: str | None = None
    chunk_seconds: int | None = None
    enable_diarization: bool | None = None
    diarization_num_speakers: int | None = None
    diarization_threshold: float | None = None
    asr_model_path: str | None = None
    reset_checkpoint: bool = False


class UtterancePatchRequest(BaseModel):
    text: str | None = None
    speaker_id: str | None = None


class RediarizeRequest(BaseModel):
    num_speakers: int | None = None
    threshold: float | None = None
    enable_diarization: bool = True


class MergeSpeakersRequest(BaseModel):
    source_speaker_id: str
    target_speaker_id: str


class ProviderCreateRequest(BaseModel):
    name: str
    preset_id: str = "custom"
    protocol: str = "openai_compat"
    base_url: str
    api_key: str = ""
    extra_headers: dict[str, str] = Field(default_factory=dict)
    models: list[dict[str, Any]] = Field(default_factory=list)
    selected_model: str = ""
    is_default: bool = False


class ProviderUpdateRequest(BaseModel):
    name: str | None = None
    preset_id: str | None = None
    protocol: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, str] | None = None
    models: list[dict[str, Any]] | None = None
    selected_model: str | None = None
    is_default: bool | None = None


class PreviewModelsRequest(BaseModel):
    protocol: str = "openai_compat"
    base_url: str
    api_key: str = ""
    extra_headers: dict[str, str] = Field(default_factory=dict)


class SummarizeRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    provider_id: str
    model_id: str
    template_id: str = "comprehensive"
    custom_prompt: str = ""
    output_language: str = "Auto"
    force_map_reduce: bool = False


class QARequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    provider_id: str
    model_id: str
    question: str


class RecorderStartRequest(BaseModel):
    mode: str = "system_and_mic"
    mic_index: int | None = None
    loopback_index: int | None = None
    title: str = ""


class RecorderStopRequest(BaseModel):
    auto_transcribe: bool = True
    language: str | None = None
    enable_diarization: bool | None = None
    diarization_num_speakers: int | None = None


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(". ")
    return cleaned[:90] or "echonote_meeting"


def _sse_line(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(
    db_path: Path | None = None,
    on_request_exit: Callable[[], None] | None = None,
    on_request_hide: Callable[[], None] | None = None,
    enable_global_hotkey: bool = False,
) -> FastAPI:
    ensure_directories()
    db = Database(db_path) if db_path else Database()
    jobs = TranscriptionJobManager(db)
    recorder = MeetingRecorder()
    updater = AutoUpdater(on_request_exit=on_request_exit)

    def _silent_enter_meeting_recording() -> None:
        """Silently enter meeting recording mode on Right Alt + '/' with zero alerts or popups."""
        if recorder.status().get("active"):
            return
        # Try System+Mic first, then gracefully fall back if one device is absent
        for mode in ("system_and_mic", "system_only", "mic_only"):
            try:
                recorder.start(mode=mode, title="")
                return
            except Exception:
                continue

    def _stop_recording_and_save(
        *,
        auto_transcribe: bool = True,
        language: str | None = None,
        enable_diarization: bool | None = None,
        diarization_num_speakers: int | None = None,
    ) -> dict[str, Any]:
        rec = recorder.stop()
        settings = db.get_settings()
        final_lang = language or settings.get("default_language", "Auto")
        final_diar = (
            enable_diarization
            if enable_diarization is not None
            else bool(settings.get("enable_diarization", True))
        )
        final_num_spk = (
            diarization_num_speakers
            if diarization_num_speakers is not None
            else int(settings.get("diarization_num_speakers", 0))
        )
        asr_path = str(settings.get("asr_model_path") or DEFAULT_ASR_MODEL)
        chunk_sec = int(settings.get("chunk_seconds", 90))

        meeting = db.create_meeting(
            title=rec["title"],
            source_filename=rec["filename"],
            audio_path=rec["audio_path"],
            language=final_lang,
            asr_model=Path(asr_path).name,
            chunk_seconds=chunk_sec,
            diarization_enabled=final_diar,
            diarization_num_speakers=final_num_spk,
            status="queued" if auto_transcribe else "pending",
        )
        db.update_meeting(meeting["id"], normalized_wav_path=rec["audio_path"], duration_sec=rec["duration_sec"])
        if auto_transcribe:
            jobs.enqueue(
                meeting["id"],
                {
                    "language": final_lang,
                    "chunk_seconds": chunk_sec,
                    "enable_diarization": final_diar,
                    "diarization_num_speakers": final_num_spk,
                    "asr_model_path": asr_path,
                },
            )
        return db.get_meeting(meeting["id"], include_details=True)  # type: ignore[return-value]

    hotkey_listener = GlobalSilentHotkeyListener(on_trigger=_silent_enter_meeting_recording)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if enable_global_hotkey:
            hotkey_listener.start()
        try:
            yield
        finally:
            hotkey_listener.stop()

    app = FastAPI(title="EchoNote Studio API", version=APP_VERSION, lifespan=lifespan)
    app.state.db = db
    app.state.jobs = jobs
    app.state.recorder = recorder
    app.state.updater = updater
    app.state.hotkey = hotkey_listener
    app.state.tray = None
    app.state.start_silent_recording = _silent_enter_meeting_recording
    app.state.stop_recording_and_save = _stop_recording_and_save

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---------- System & Settings ----------
    @app.get("/api/system/status")
    def system_status() -> dict[str, Any]:
        ffmpeg_path = ""
        try:
            ffmpeg_path = str(resolve_ffmpeg())
        except Exception:
            pass
        tray = getattr(app.state, "tray", None)
        return {
            "version": APP_VERSION,
            "repo_url": GITHUB_REPO_URL,
            "gpu": get_gpu_status(),
            "local_models": discover_local_asr_models(),
            "diarization": get_diarization_model_status(),
            "ffmpeg_ready": bool(ffmpeg_path),
            "ffmpeg_path": ffmpeg_path,
            "active_meeting_id": jobs.active_meeting_id,
            "recorder": recorder.status(),
            "hotkey_active": hotkey_listener.active,
            "desktop_mode": on_request_exit is not None,
            "tray_active": bool(tray and tray.active),
        }

    # ---------- Desktop App Lifecycle ----------
    @app.post("/api/app/hide")
    def app_hide() -> dict[str, Any]:
        if on_request_hide is None:
            raise HTTPException(status_code=400, detail="Background tray hide is only available in desktop mode.")
        on_request_hide()
        return {"hidden": True}

    @app.post("/api/app/quit")
    def app_quit() -> dict[str, Any]:
        if on_request_exit is None:
            raise HTTPException(status_code=400, detail="Quit action is only available in desktop mode.")

        def _delayed_quit() -> None:
            import time

            time.sleep(0.15)
            try:
                on_request_exit()
            except Exception:
                pass

        threading.Thread(target=_delayed_quit, name="echonote-api-quit", daemon=True).start()
        return {"quitting": True}

    # ---------- Auto-Updater (GitHub Releases) ----------
    @app.get("/api/updater/status")
    def updater_status() -> dict[str, Any]:
        return updater.status()

    @app.post("/api/updater/check")
    async def updater_check() -> dict[str, Any]:
        return await asyncio.to_thread(updater.check_for_updates)

    @app.post("/api/updater/download")
    def updater_download() -> dict[str, Any]:
        try:
            return updater.start_download()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/updater/install")
    def updater_install() -> dict[str, Any]:
        try:
            return updater.launch_installer_and_exit()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        st = db.get_settings()
        st["launch_on_startup"] = get_autostart_enabled()
        return st

    @app.patch("/api/settings")
    async def patch_settings(request: Request) -> dict[str, Any]:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Expected JSON object.")
        if "launch_on_startup" in body:
            try:
                body["launch_on_startup"] = set_autostart_enabled(bool(body["launch_on_startup"]))
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Failed to update Windows startup setting: {exc}") from exc
        st = db.update_settings(body)
        st["launch_on_startup"] = get_autostart_enabled()
        return st

    @app.post("/api/diarization/download")
    async def api_download_diarization() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(download_diarization_models)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to download diarization models: {exc}") from exc

    @app.get("/api/templates")
    def list_templates() -> list[dict[str, str]]:
        return SUMMARY_TEMPLATES

    # ---------- Meetings ----------
    @app.get("/api/meetings")
    def list_meetings(q: str = Query(default="")) -> list[dict[str, Any]]:
        return db.list_meetings(query=q)

    @app.post("/api/meetings/upload")
    async def upload_meeting(
        file: UploadFile = File(...),
        title: str = Form(default=""),
        language: str = Form(default=""),
        chunk_seconds: int = Form(default=0),
        enable_diarization: str = Form(default=""),
        diarization_num_speakers: int = Form(default=-1),
        asr_model_path: str = Form(default=""),
    ) -> dict[str, Any]:
        orig_name = file.filename or "meeting_audio.wav"
        ext = Path(orig_name).suffix.lower() or ".wav"
        if ext not in SUPPORTED_MEDIA_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_MEDIA_EXTENSIONS))}",
            )

        settings = db.get_settings()
        file_id = uuid.uuid4().hex[:10]
        stored_path = AUDIO_DIR / f"upload_{file_id}{ext}"
        with stored_path.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)

        final_title = title.strip() or Path(orig_name).stem
        final_lang = language.strip() or settings.get("default_language", "Auto")
        final_chunk = chunk_seconds if chunk_seconds >= 30 else int(settings.get("chunk_seconds", 90))
        if enable_diarization.lower() in ("true", "1", "yes"):
            final_diar = True
        elif enable_diarization.lower() in ("false", "0", "no"):
            final_diar = False
        else:
            final_diar = bool(settings.get("enable_diarization", True))
        final_num_spk = (
            diarization_num_speakers
            if diarization_num_speakers >= 0
            else int(settings.get("diarization_num_speakers", 0))
        )
        final_asr_path = asr_model_path.strip() or str(settings.get("asr_model_path") or DEFAULT_ASR_MODEL)

        meeting = db.create_meeting(
            title=final_title,
            source_filename=orig_name,
            audio_path=str(stored_path),
            language=final_lang,
            asr_model=Path(final_asr_path).name,
            chunk_seconds=final_chunk,
            diarization_enabled=final_diar,
            diarization_num_speakers=final_num_spk,
        )
        jobs.enqueue(
            meeting["id"],
            {
                "language": final_lang,
                "chunk_seconds": final_chunk,
                "enable_diarization": final_diar,
                "diarization_num_speakers": final_num_spk,
                "asr_model_path": final_asr_path,
            },
        )
        return db.get_meeting(meeting["id"], include_details=True)  # type: ignore[return-value]

    @app.post("/api/meetings/import-path")
    def import_local_path(req: ImportPathRequest) -> dict[str, Any]:
        src = Path(req.path).expanduser().resolve()
        if not src.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: {src}")
        settings = db.get_settings()
        final_lang = req.language or settings.get("default_language", "Auto")
        final_chunk = req.chunk_seconds or int(settings.get("chunk_seconds", 90))
        final_diar = (
            req.enable_diarization
            if req.enable_diarization is not None
            else bool(settings.get("enable_diarization", True))
        )
        final_num_spk = (
            req.diarization_num_speakers
            if req.diarization_num_speakers is not None
            else int(settings.get("diarization_num_speakers", 0))
        )
        asr_path = str(settings.get("asr_model_path") or DEFAULT_ASR_MODEL)
        meeting = db.create_meeting(
            title=(req.title or src.stem).strip(),
            source_filename=src.name,
            audio_path=str(src),
            language=final_lang,
            asr_model=Path(asr_path).name,
            chunk_seconds=final_chunk,
            diarization_enabled=final_diar,
            diarization_num_speakers=final_num_spk,
        )
        jobs.enqueue(
            meeting["id"],
            {
                "language": final_lang,
                "chunk_seconds": final_chunk,
                "enable_diarization": final_diar,
                "diarization_num_speakers": final_num_spk,
                "asr_model_path": asr_path,
            },
        )
        return db.get_meeting(meeting["id"], include_details=True)  # type: ignore[return-value]

    @app.get("/api/meetings/{meeting_id}")
    def get_meeting(meeting_id: str) -> dict[str, Any]:
        meeting = db.get_meeting(meeting_id, include_details=True)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        meeting["partial_segments"] = jobs.get_partial_segments(meeting_id)
        return meeting

    @app.patch("/api/meetings/{meeting_id}")
    def patch_meeting(meeting_id: str, req: MeetingPatchRequest) -> dict[str, Any]:
        existing = db.get_meeting(meeting_id, include_details=False)
        if not existing:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        patch: dict[str, Any] = {}
        if req.title is not None:
            patch["title"] = req.title.strip() or existing["title"]
        if req.language is not None:
            patch["language"] = req.language
        if patch:
            db.update_meeting(meeting_id, **patch)
        if req.speaker_map is not None:
            db.rename_and_consolidate_speakers(meeting_id, req.speaker_map)
        return db.get_meeting(meeting_id, include_details=True)  # type: ignore[return-value]

    @app.post("/api/meetings/{meeting_id}/speakers/merge")
    def merge_meeting_speakers(meeting_id: str, req: MergeSpeakersRequest) -> dict[str, Any]:
        updated = db.merge_speakers(meeting_id, req.source_speaker_id, req.target_speaker_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        return updated

    @app.post("/api/meetings/{meeting_id}/rediarize")
    async def rediarize_meeting(meeting_id: str, req: RediarizeRequest) -> dict[str, Any]:
        meeting = db.get_meeting(meeting_id, include_details=True)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        utterances = meeting.get("utterances") or []
        if not utterances:
            raise HTTPException(status_code=400, detail="No transcript segments available to re-diarize.")

        settings = db.get_settings()
        num_speakers = (
            int(req.num_speakers)
            if req.num_speakers is not None
            else int(meeting.get("diarization_num_speakers") or settings.get("diarization_num_speakers", 0))
        )
        threshold = (
            float(req.threshold)
            if req.threshold is not None
            else float(settings.get("diarization_threshold", 0.65))
        )

        def _run_cpu_rediarize() -> tuple[list[dict[str, Any]], dict[str, str], float]:
            import time as _time
            import soundfile as sf

            t0 = _time.perf_counter()
            if not req.enable_diarization:
                new_utts, new_map = rediarize_existing_utterances(
                    __import__("numpy").zeros(0, dtype="float32"),
                    utterances,
                    enable_diarization=False,
                )
                return new_utts, new_map, round(_time.perf_counter() - t0, 2)

            norm_p = Path(meeting["normalized_wav_path"]) if meeting.get("normalized_wav_path") else None
            orig_p = Path(meeting["audio_path"]) if meeting.get("audio_path") else None
            wav_p = norm_p if (norm_p and norm_p.is_file()) else None
            if wav_p is None:
                if not orig_p or not orig_p.is_file():
                    raise RuntimeError("Meeting audio file not found on disk.")
                target_norm = AUDIO_DIR / f"{meeting_id}_16k.wav"
                normalize_audio_to_wav(orig_p, target_norm, sample_rate=SAMPLE_RATE)
                db.update_meeting(meeting_id, normalized_wav_path=str(target_norm))
                wav_p = target_norm

            samples, sr = sf.read(str(wav_p), dtype="float32")
            new_utts, new_map = rediarize_existing_utterances(
                samples,
                utterances,
                sample_rate=int(sr),
                num_speakers=num_speakers,
                threshold=threshold,
                enable_diarization=True,
            )
            return new_utts, new_map, round(_time.perf_counter() - t0, 2)

        try:
            new_utts, new_map, elapsed_sec = await asyncio.to_thread(_run_cpu_rediarize)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Speaker re-diarization failed: {exc}") from exc

        db.replace_utterances(meeting_id, new_utts)
        db.update_meeting(
            meeting_id,
            speaker_map=new_map,
            speaker_count=len(new_map),
            diarization_enabled=req.enable_diarization,
            diarization_num_speakers=num_speakers,
        )
        refreshed = db.get_meeting(meeting_id, include_details=True)
        assert refreshed is not None
        refreshed["rediarize_elapsed_sec"] = elapsed_sec
        return refreshed

    @app.delete("/api/meetings/{meeting_id}")
    def delete_meeting(meeting_id: str) -> dict[str, Any]:
        jobs.cancel(meeting_id)
        deleted = db.delete_meeting(meeting_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        # Clean up owned files in data/audio and data/work
        for path_str in (deleted.get("audio_path"), deleted.get("normalized_wav_path")):
            if not path_str:
                continue
            p = Path(path_str)
            try:
                if p.is_file() and AUDIO_DIR.resolve() in p.resolve().parents:
                    p.unlink(missing_ok=True)
            except Exception:
                pass
        work_sub = WORK_DIR / meeting_id
        if work_sub.is_dir():
            shutil.rmtree(work_sub, ignore_errors=True)
        return {"deleted": True, "id": meeting_id}

    @app.post("/api/meetings/{meeting_id}/transcribe")
    def trigger_transcribe(meeting_id: str, req: RetranscribeRequest) -> dict[str, Any]:
        meeting = db.get_meeting(meeting_id, include_details=False)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        if req.reset_checkpoint:
            work_sub = WORK_DIR / meeting_id
            if work_sub.is_dir():
                shutil.rmtree(work_sub, ignore_errors=True)
        patch: dict[str, Any] = {}
        if req.language is not None:
            patch["language"] = req.language
        if req.chunk_seconds is not None:
            patch["chunk_seconds"] = req.chunk_seconds
        if req.enable_diarization is not None:
            patch["diarization_enabled"] = req.enable_diarization
        if req.diarization_num_speakers is not None:
            patch["diarization_num_speakers"] = req.diarization_num_speakers
        if patch:
            db.update_meeting(meeting_id, **patch)

        opts = {k: v for k, v in req.model_dump().items() if v is not None and k != "reset_checkpoint"}
        jobs.enqueue(meeting_id, opts)
        return db.get_meeting(meeting_id, include_details=True)  # type: ignore[return-value]

    @app.post("/api/meetings/{meeting_id}/cancel")
    def cancel_transcribe(meeting_id: str) -> dict[str, Any]:
        cancelled = jobs.cancel(meeting_id)
        return {"cancelled": cancelled}

    @app.get("/api/meetings/{meeting_id}/events")
    async def meeting_events(meeting_id: str, request: Request) -> StreamingResponse:
        meeting = db.get_meeting(meeting_id, include_details=False)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")

        loop = asyncio.get_running_loop()
        q = jobs.subscribe(meeting_id, loop)

        async def event_gen() -> AsyncIterator[str]:
            try:
                # Immediately emit current snapshot
                cur = db.get_meeting(meeting_id, include_details=False)
                if cur:
                    yield _sse_line(
                        {
                            "type": "snapshot",
                            "status": cur["status"],
                            "progress": cur.get("progress") or {},
                            "partial_segments": jobs.get_partial_segments(meeting_id),
                            "gpu": get_gpu_status(),
                        }
                    )
                    if cur["status"] in ("completed", "failed", "interrupted", "cancelled"):
                        return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield _sse_line(ev)
                        if ev.get("type") in ("completed", "error", "cancelled"):
                            break
                    except asyncio.TimeoutError:
                        yield _sse_line({"type": "heartbeat", "gpu": get_gpu_status()})
            finally:
                jobs.unsubscribe(meeting_id, q)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @app.patch("/api/meetings/{meeting_id}/utterances/{utterance_id}")
    def patch_utterance(meeting_id: str, utterance_id: str, req: UtterancePatchRequest) -> dict[str, Any]:
        updated = db.update_utterance(meeting_id, utterance_id, text=req.text, speaker_id=req.speaker_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Utterance not found.")
        return updated

    @app.get("/api/meetings/{meeting_id}/audio")
    def get_meeting_audio(meeting_id: str) -> FileResponse:
        meeting = db.get_meeting(meeting_id, include_details=False)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        norm = Path(meeting["normalized_wav_path"]) if meeting.get("normalized_wav_path") else None
        orig = Path(meeting["audio_path"]) if meeting.get("audio_path") else None
        target = norm if (norm and norm.is_file()) else orig
        if not target or not target.is_file():
            raise HTTPException(status_code=404, detail="Audio file not found on disk.")
        media_type = "audio/wav" if target.suffix.lower() == ".wav" else "application/octet-stream"
        return FileResponse(str(target), media_type=media_type, filename=target.name)

    @app.get("/api/meetings/{meeting_id}/export")
    def export_meeting(meeting_id: str, fmt: str = Query(default="md")) -> Response:
        meeting = db.get_meeting(meeting_id, include_details=True)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        base = _safe_filename(meeting["title"])
        fmt_low = fmt.lower()
        if fmt_low == "md":
            content = export_markdown(meeting)
            mime, ext = "text/markdown; charset=utf-8", "md"
        elif fmt_low == "txt":
            content = export_txt(meeting)
            mime, ext = "text/plain; charset=utf-8", "txt"
        elif fmt_low == "srt":
            content = export_srt(meeting)
            mime, ext = "application/x-subrip; charset=utf-8", "srt"
        elif fmt_low == "json":
            content = export_json(meeting)
            mime, ext = "application/json; charset=utf-8", "json"
        else:
            raise HTTPException(status_code=400, detail="Unsupported export format. Use md, txt, srt, or json.")

        encoded_name = quote(f"{base}.{ext}")
        return Response(
            content=content.encode("utf-8"),
            media_type=mime,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
        )

    # ---------- Recorder (Windows WASAPI) ----------
    @app.get("/api/recorder/devices")
    def recorder_devices() -> dict[str, Any]:
        return list_audio_devices()

    @app.get("/api/recorder/status")
    def recorder_status() -> dict[str, Any]:
        return recorder.status()

    @app.post("/api/recorder/start")
    def recorder_start(req: RecorderStartRequest) -> dict[str, Any]:
        try:
            return recorder.start(
                mode=req.mode,
                mic_index=req.mic_index,
                loopback_index=req.loopback_index,
                title=req.title,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/recorder/stop")
    def recorder_stop(req: RecorderStopRequest) -> dict[str, Any]:
        try:
            return _stop_recording_and_save(
                auto_transcribe=req.auto_transcribe,
                language=req.language,
                enable_diarization=req.enable_diarization,
                diarization_num_speakers=req.diarization_num_speakers,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- AI Providers & Dynamic Model Pulling ----------
    @app.get("/api/providers/presets")
    def provider_presets() -> list[dict[str, Any]]:
        return PROVIDER_PRESETS

    @app.get("/api/providers")
    def list_providers() -> list[dict[str, Any]]:
        return db.list_providers(mask_key=True)

    @app.post("/api/providers")
    def create_provider(req: ProviderCreateRequest) -> dict[str, Any]:
        return db.upsert_provider(
            name=req.name.strip() or "AI Provider",
            preset_id=req.preset_id,
            protocol=req.protocol,
            base_url=req.base_url.strip(),
            api_key=req.api_key.strip(),
            extra_headers=req.extra_headers,
            models=req.models,
            selected_model=req.selected_model.strip(),
            is_default=req.is_default,
        )

    @app.patch("/api/providers/{provider_id}")
    def update_provider(provider_id: str, req: ProviderUpdateRequest) -> dict[str, Any]:
        existing = db.get_provider(provider_id, mask_key=False)
        if not existing:
            raise HTTPException(status_code=404, detail="Provider not found.")
        return db.upsert_provider(
            provider_id=provider_id,
            name=(req.name if req.name is not None else existing["name"]).strip(),
            preset_id=req.preset_id if req.preset_id is not None else existing["preset_id"],
            protocol=req.protocol if req.protocol is not None else existing["protocol"],
            base_url=(req.base_url if req.base_url is not None else existing["base_url"]).strip(),
            api_key=req.api_key.strip() if req.api_key is not None else None,
            extra_headers=req.extra_headers,
            models=req.models,
            selected_model=req.selected_model.strip() if req.selected_model is not None else None,
            is_default=req.is_default,
        )

    @app.delete("/api/providers/{provider_id}")
    def delete_provider(provider_id: str) -> dict[str, Any]:
        db.delete_provider(provider_id)
        return {"deleted": True, "id": provider_id}

    @app.post("/api/providers/preview-models")
    async def preview_provider_models(req: PreviewModelsRequest) -> dict[str, Any]:
        try:
            models = await fetch_provider_models(
                protocol=req.protocol,
                base_url=req.base_url,
                api_key=req.api_key,
                extra_headers=req.extra_headers,
            )
            return {"count": len(models), "models": models}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/providers/{provider_id}/fetch-models")
    async def fetch_saved_provider_models(provider_id: str) -> dict[str, Any]:
        provider = db.get_provider(provider_id, mask_key=False)
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found.")
        try:
            models = await fetch_provider_models(
                protocol=provider["protocol"],
                base_url=provider["base_url"],
                api_key=provider.get("api_key", ""),
                extra_headers=provider.get("extra_headers") or {},
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = db.update_provider_models(provider_id, models)
        return {"count": len(models), "provider": updated}

    # ---------- AI Summarization & Q&A Streaming ----------
    @app.post("/api/meetings/{meeting_id}/summarize/stream")
    async def summarize_meeting_stream(meeting_id: str, req: SummarizeRequest) -> StreamingResponse:
        meeting = db.get_meeting(meeting_id, include_details=True)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        provider = db.get_provider(req.provider_id, mask_key=False)
        if not provider:
            raise HTTPException(status_code=404, detail="Selected AI provider not found.")
        if not req.model_id.strip():
            raise HTTPException(status_code=400, detail="Please select a model first.")

        settings = db.get_settings()
        threshold = int(settings.get("map_reduce_threshold_chars", 22000))

        async def sse_gen() -> AsyncIterator[str]:
            try:
                async for ev in stream_meeting_summary(
                    meeting_title=meeting["title"],
                    duration_sec=float(meeting.get("duration_sec") or 0),
                    utterances=meeting.get("utterances") or [],
                    speaker_map=meeting.get("speaker_map") or {},
                    provider=provider,
                    model_id=req.model_id.strip(),
                    template_id=req.template_id,
                    custom_prompt=req.custom_prompt,
                    output_language=req.output_language,
                    map_reduce_threshold_chars=threshold,
                    force_map_reduce=req.force_map_reduce,
                ):
                    if ev["type"] == "done":
                        saved = db.create_summary(
                            meeting_id=meeting_id,
                            provider_id=provider["id"],
                            provider_name=provider["name"],
                            model_id=req.model_id.strip(),
                            template_id=req.template_id,
                            custom_prompt=req.custom_prompt,
                            output_language=req.output_language,
                            mode=ev["mode"],
                            content_md=ev["content_md"],
                        )
                        yield _sse_line({"type": "complete", "summary": saved})
                    else:
                        yield _sse_line(ev)
            except Exception as exc:
                yield _sse_line({"type": "error", "message": str(exc)})

        return StreamingResponse(
            sse_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @app.delete("/api/meetings/{meeting_id}/summaries/{summary_id}")
    def delete_summary(meeting_id: str, summary_id: str) -> dict[str, Any]:
        db.delete_summary(meeting_id, summary_id)
        return {"deleted": True}

    @app.post("/api/meetings/{meeting_id}/qa/stream")
    async def qa_meeting_stream(meeting_id: str, req: QARequest) -> StreamingResponse:
        meeting = db.get_meeting(meeting_id, include_details=True)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found.")
        provider = db.get_provider(req.provider_id, mask_key=False)
        if not provider:
            raise HTTPException(status_code=404, detail="Selected AI provider not found.")
        question = req.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Question cannot be empty.")

        history = meeting.get("qa_messages") or []
        user_msg = db.add_qa_message(meeting_id, "user", question, req.model_id)

        async def sse_gen() -> AsyncIterator[str]:
            parts: list[str] = []
            try:
                yield _sse_line({"type": "user_saved", "message": user_msg})
                async for delta in stream_meeting_qa(
                    meeting_title=meeting["title"],
                    utterances=meeting.get("utterances") or [],
                    speaker_map=meeting.get("speaker_map") or {},
                    history=history,
                    question=question,
                    provider=provider,
                    model_id=req.model_id.strip(),
                ):
                    parts.append(delta)
                    yield _sse_line({"type": "delta", "text": delta})
                saved = db.add_qa_message(meeting_id, "assistant", "".join(parts).strip(), req.model_id)
                yield _sse_line({"type": "complete", "message": saved})
            except Exception as exc:
                yield _sse_line({"type": "error", "message": str(exc)})

        return StreamingResponse(
            sse_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @app.delete("/api/meetings/{meeting_id}/qa")
    def clear_qa(meeting_id: str) -> dict[str, Any]:
        db.clear_qa_messages(meeting_id)
        return {"cleared": True}

    # ---------- Serve Built Frontend SPA ----------
    if FRONTEND_DIST.is_dir():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            candidate = FRONTEND_DIST / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            index_file = FRONTEND_DIST / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
            return JSONResponse({"detail": "Frontend not built yet. Run npm run build in frontend/."}, status_code=503)

    return app

