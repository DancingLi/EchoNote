from __future__ import annotations

import ctypes
import gc
import json
import msvcrt
import os
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable

import soundfile as sf

from .chunk_planner import (
    compute_waveform_peaks,
    find_quiet_midpoint,
    normalize_audio_to_wav,
    plan_audio_chunks,
)
from .config import (
    DEFAULT_ALIGNER_MODEL,
    DEFAULT_ASR_MODEL,
    SAMPLE_RATE,
    WORK_DIR,
    get_gpu_status,
    resolve_gpu_lock_path,
)
from .diarizer import (
    SpeakerTurn,
    fuse_transcript_with_diarization,
    get_diarization_model_status,
    run_speaker_diarization,
    run_word_aware_diarization,
)


class TranscriptionCancelled(RuntimeError):
    pass


class GpuBusyError(RuntimeError):
    pass


class SharedGpuLock:
    """Inter-process GPU lock preventing two local transcription jobs from colliding on VRAM."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: BinaryIO | None = None

    def __enter__(self) -> "SharedGpuLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            handle.close()
            raise GpuBusyError(
                "Another GPU transcription job is currently running. Please wait for it to finish."
            ) from exc
        self._handle = handle
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._handle is None:
            return
        try:
            self._handle.seek(0)
            msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self._handle.close()
            self._handle = None


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    kernel32 = ctypes.windll.kernel32
    if not kernel32.MoveFileExW(str(tmp), str(path), 0x1):
        # Fallback if MoveFileExW fails
        os.replace(tmp, path)


def _clear_cuda() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def _assert_cuda_ready() -> dict[str, Any]:
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError(
            f"CUDA is not available in PyTorch {torch.__version__}. "
            "Check your NVIDIA driver and virtual environment."
        )
    free_b, total_b = torch.cuda.mem_get_info(0)
    return {
        "device": "cuda:0",
        "name": torch.cuda.get_device_name(0),
        "free_mib": round(free_b / 1024**2),
        "total_mib": round(total_b / 1024**2),
    }


def _verify_model_on_cuda(model: Any, label: str) -> str:
    for candidate in (getattr(model, "model", None), model):
        params = getattr(candidate, "parameters", None)
        if not callable(params):
            continue
        try:
            dev = str(next(params()).device)
        except (StopIteration, TypeError):
            continue
        if not dev.startswith("cuda"):
            raise RuntimeError(f"{label} unexpectedly loaded on {dev} instead of CUDA.")
        return dev
    return "cuda:0"


def _is_oom_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "out of memory" in msg or "cuda error: out of memory" in msg or exc.__class__.__name__ == "OutOfMemoryError"


def _transcribe_with_oom_split(
    asr_model: Any,
    wav_path: Path,
    language: str | None,
    tmp_dir: Path,
    min_split_sec: float = 18.0,
) -> tuple[str, str]:
    """Transcribe one audio chunk; if CUDA OOM occurs on 8GB VRAM, automatically bisect at quietest pause."""
    try:
        res = asr_model.transcribe(audio=str(wav_path), language=language)[0]
        return (res.language or language or "Chinese"), (res.text or "").strip()
    except RuntimeError as exc:
        if not _is_oom_error(exc):
            raise
        _clear_cuda()
        samples, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
        duration = len(samples) / sr
        if duration <= min_split_sec:
            raise RuntimeError(
                f"CUDA out of memory even on a {duration:.1f}s audio chunk. "
                "Please close GPU-heavy apps (games, browser video, local models) to free VRAM and retry."
            ) from exc

        mid = find_quiet_midpoint(samples, sr)
        mid_idx = max(1, min(len(samples) - 1, round(mid * sr)))
        part_a = tmp_dir / f"{wav_path.stem}_a.wav"
        part_b = tmp_dir / f"{wav_path.stem}_b.wav"
        sf.write(str(part_a), samples[:mid_idx], sr, subtype="PCM_16")
        sf.write(str(part_b), samples[mid_idx:], sr, subtype="PCM_16")
        try:
            lang_a, text_a = _transcribe_with_oom_split(asr_model, part_a, language, tmp_dir, min_split_sec)
            lang_b, text_b = _transcribe_with_oom_split(asr_model, part_b, language, tmp_dir, min_split_sec)
            combined = " ".join(p for p in (text_a, text_b) if p).strip()
            return lang_a or lang_b, combined
        finally:
            part_a.unlink(missing_ok=True)
            part_b.unlink(missing_ok=True)


def _align_with_fallback(
    align_model: Any,
    wav_path: Path,
    text: str,
    language: str,
    chunk_start: float,
    chunk_end: float,
) -> list[dict[str, Any]]:
    """Run Qwen3-ForcedAligner on one chunk and offset word timestamps into global timeline."""
    if not text.strip():
        return []
    try:
        items = align_model.align(audio=str(wav_path), text=text, language=language)[0].items
        return [
            {
                "text": str(item.text),
                "start": round(float(item.start_time) + chunk_start, 3),
                "end": round(float(item.end_time) + chunk_start, 3),
            }
            for item in items
        ]
    except Exception:
        _clear_cuda()
        # Graceful fallback: preserve transcript text with chunk-level timing rather than crashing
        return []


def run_transcription_pipeline(
    *,
    meeting_id: str,
    source_path: Path,
    normalized_wav_path: Path,
    language: str | None = None,
    asr_model_path: Path = DEFAULT_ASR_MODEL,
    aligner_model_path: Path = DEFAULT_ALIGNER_MODEL,
    chunk_seconds: int = 90,
    enable_alignment: bool = True,
    enable_diarization: bool = True,
    diarization_num_speakers: int = 0,
    diarization_threshold: float = 0.65,
    cancel_event: threading.Event | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute the full 8GB-VRAM-safe meeting transcription pipeline.

    Stages:
      1. Audio normalization (FFmpeg -> 16kHz mono WAV) + waveform peak generation
      2. Pause-aware smart chunking (default 90s chunks, strictly < 5 min, resumable checkpoint)
      3. Stage 1 GPU: Qwen3-ASR-1.7B transcription (bfloat16, batch=1, OOM auto-bisect) -> UNLOAD
      4. Stage 2 GPU: Qwen3-ForcedAligner-0.6B word timestamps (bfloat16) -> UNLOAD
      5. Stage 3 CPU: sherpa-onnx speaker diarization (0 MiB VRAM) + word-to-speaker fusion
    """
    t_start = time.perf_counter()

    def emit(stage: str, step: int, total_steps: int, pct: float, message: str, **extra: Any) -> None:
        if on_event:
            payload = {
                "stage": stage,
                "step": step,
                "total_steps": total_steps,
                "percent": round(min(100.0, max(0.0, pct)), 1),
                "message": message,
                "gpu": get_gpu_status(),
                **extra,
            }
            on_event(payload)

    def check_cancel() -> None:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Transcription cancelled by user.")

    norm_lang = None if not language or language.lower() == "auto" else language
    asr_dir = Path(asr_model_path)
    aligner_dir = Path(aligner_model_path)
    if not (asr_dir / "config.json").is_file() or not list(asr_dir.glob("*.safetensors")):
        raise RuntimeError(f"ASR model not found or incomplete at: {asr_dir}")
    if enable_alignment and (
        not (aligner_dir / "config.json").is_file() or not list(aligner_dir.glob("*.safetensors"))
    ):
        enable_alignment = False

    work_dir = WORK_DIR / meeting_id
    work_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = work_dir / "checkpoint.json"
    total_steps = 5 if enable_diarization else 4

    # ---------- Step 1: Audio Normalization & Waveform ----------
    check_cancel()
    emit("preparing", 1, total_steps, 4, "Converting audio to 16kHz mono WAV and computing waveform...")
    if not normalized_wav_path.is_file():
        normalize_audio_to_wav(source_path, normalized_wav_path, sample_rate=SAMPLE_RATE)

    samples, sr = sf.read(str(normalized_wav_path), dtype="float32", always_2d=False)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    duration_sec = round(len(samples) / sr, 3)
    waveform = compute_waveform_peaks(samples, num_buckets=420)
    emit(
        "preparing",
        1,
        total_steps,
        10,
        f"Audio ready ({duration_sec:.1f}s).",
        duration_sec=duration_sec,
        waveform=waveform,
    )

    # ---------- Step 2: Pause-Aware Smart Chunking / Checkpoint Resume ----------
    check_cancel()
    emit("chunking", 2, total_steps, 14, f"Planning pause-aware VRAM-safe chunks (~{chunk_seconds}s)...")
    state: dict[str, Any] | None = None
    if checkpoint_path.is_file():
        try:
            loaded = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if loaded.get("chunk_seconds") == chunk_seconds and loaded.get("segments"):
                all_exist = all(
                    (work_dir / f"chunk-{i:04d}.wav").is_file()
                    for i in range(len(loaded["segments"]))
                )
                if all_exist:
                    state = loaded
        except Exception:
            state = None

    if state is None:
        plans = plan_audio_chunks(samples, sample_rate=sr, target_seconds=float(chunk_seconds))
        for idx, plan in enumerate(plans):
            c_path = work_dir / f"chunk-{idx:04d}.wav"
            s_idx = round(plan.start * sr)
            e_idx = round(plan.end * sr)
            sf.write(str(c_path), samples[s_idx:e_idx], sr, subtype="PCM_16")
        state = {
            "meeting_id": meeting_id,
            "chunk_seconds": chunk_seconds,
            "duration_sec": duration_sec,
            "segments": [
                {
                    "index": i,
                    "start": p.start,
                    "end": p.end,
                    "language": None,
                    "transcription": None,
                    "aligned_words": None,
                }
                for i, p in enumerate(plans)
            ],
        }
        _atomic_write_json(checkpoint_path, state)

    segments = state["segments"]
    total_chunks = len(segments)
    chunk_paths = [work_dir / f"chunk-{i:04d}.wav" for i in range(total_chunks)]
    emit(
        "chunking",
        2,
        total_steps,
        18,
        f"Split into {total_chunks} pause-aware chunk{'s' if total_chunks != 1 else ''}.",
        total_chunks=total_chunks,
    )

    # ---------- Steps 3 & 4: Sequential GPU Execution (Strict VRAM Isolation) ----------
    with SharedGpuLock(resolve_gpu_lock_path(asr_dir)):
        cuda_info = _assert_cuda_ready()

        # ----- Step 3: Qwen3-ASR Transcription -----
        pending_asr = [i for i, rec in enumerate(segments) if rec.get("transcription") is None]
        if pending_asr:
            check_cancel()
            emit(
                "transcribing",
                3,
                total_steps,
                22,
                f"Loading {asr_dir.name} on {cuda_info['name']} ({cuda_info['free_mib']} MiB free)...",
                chunk_current=total_chunks - len(pending_asr),
                chunk_total=total_chunks,
            )
            import torch
            from qwen_asr import Qwen3ASRModel

            asr_model = None
            try:
                asr_model = Qwen3ASRModel.from_pretrained(
                    str(asr_dir),
                    dtype=torch.bfloat16,
                    device_map="cuda:0",
                    max_inference_batch_size=1,
                    max_new_tokens=4096,
                )
                _verify_model_on_cuda(asr_model, asr_dir.name)

                for done_offset, idx in enumerate(pending_asr, start=1):
                    check_cancel()
                    rec = segments[idx]
                    done_total = (total_chunks - len(pending_asr)) + done_offset - 1
                    pct = 24.0 + (done_total / max(1, total_chunks)) * 40.0
                    emit(
                        "transcribing",
                        3,
                        total_steps,
                        pct,
                        f"Transcribing chunk {idx + 1}/{total_chunks} "
                        f"({_fmt_mmss(rec['start'])} – {_fmt_mmss(rec['end'])})...",
                        chunk_current=idx + 1,
                        chunk_total=total_chunks,
                    )
                    lang_det, text_out = _transcribe_with_oom_split(
                        asr_model, chunk_paths[idx], norm_lang, work_dir
                    )
                    rec["language"] = lang_det or norm_lang or "Chinese"
                    rec["transcription"] = text_out
                    _atomic_write_json(checkpoint_path, state)

                    pct_after = 24.0 + ((done_total + 1) / max(1, total_chunks)) * 40.0
                    emit(
                        "transcribing",
                        3,
                        total_steps,
                        pct_after,
                        f"Completed chunk {idx + 1}/{total_chunks}.",
                        chunk_current=idx + 1,
                        chunk_total=total_chunks,
                        partial_segment={
                            "index": idx,
                            "start_sec": rec["start"],
                            "end_sec": rec["end"],
                            "text": text_out,
                        },
                    )
            finally:
                if asr_model is not None:
                    del asr_model
                _clear_cuda()
        else:
            emit(
                "transcribing",
                3,
                total_steps,
                64,
                "All chunks already transcribed (resumed from checkpoint).",
                chunk_current=total_chunks,
                chunk_total=total_chunks,
            )

        # ----- Step 4: Qwen3-ForcedAligner Word Timestamps (after ASR is completely unloaded!) -----
        if enable_alignment:
            pending_align = [i for i, rec in enumerate(segments) if rec.get("aligned_words") is None]
            if pending_align:
                check_cancel()
                emit(
                    "aligning",
                    4,
                    total_steps,
                    66,
                    f"Released ASR VRAM. Loading {aligner_dir.name} for word-level timestamps...",
                    chunk_current=total_chunks - len(pending_align),
                    chunk_total=total_chunks,
                )
                import torch
                from qwen_asr import Qwen3ForcedAligner

                align_model = None
                try:
                    align_model = Qwen3ForcedAligner.from_pretrained(
                        str(aligner_dir),
                        dtype=torch.bfloat16,
                        device_map="cuda:0",
                    )
                    _verify_model_on_cuda(align_model, aligner_dir.name)

                    for done_offset, idx in enumerate(pending_align, start=1):
                        check_cancel()
                        rec = segments[idx]
                        done_total = (total_chunks - len(pending_align)) + done_offset
                        if rec.get("transcription"):
                            rec["aligned_words"] = _align_with_fallback(
                                align_model,
                                chunk_paths[idx],
                                rec["transcription"],
                                rec.get("language") or norm_lang or "Chinese",
                                float(rec["start"]),
                                float(rec["end"]),
                            )
                        else:
                            rec["aligned_words"] = []
                        _atomic_write_json(checkpoint_path, state)
                        pct = 68.0 + (done_total / max(1, total_chunks)) * 16.0
                        emit(
                            "aligning",
                            4,
                            total_steps,
                            pct,
                            f"Aligned timestamps for chunk {idx + 1}/{total_chunks}.",
                            chunk_current=idx + 1,
                            chunk_total=total_chunks,
                        )
                finally:
                    if align_model is not None:
                        del align_model
                    _clear_cuda()
            else:
                emit("aligning", 4, total_steps, 84, "Word timestamps restored from checkpoint.")
        else:
            for rec in segments:
                rec["aligned_words"] = []

    # ---------- Step 5: CPU Global Voiceprint Diarization (0 MiB GPU VRAM) & Fusion ----------
    utterances: list[dict[str, Any]] = []
    speaker_map: dict[str, str] = {}
    diarization_note = ""
    used_word_aware = False

    if enable_diarization:
        check_cancel()
        d_status = get_diarization_model_status()
        if d_status["ready"] or d_status["embedding_ready"]:
            emit(
                "diarizing",
                5,
                total_steps,
                86,
                "Running global voiceprint speaker clustering on CPU (3D-Speaker CAM++, 0 MiB VRAM)...",
            )
            try:
                last_diar_emit = [0.0]

                def _diar_cb(done: int, total: int) -> None:
                    now = time.monotonic()
                    if done < total and (now - last_diar_emit[0]) < 0.35:
                        return
                    last_diar_emit[0] = now
                    frac = done / max(1, total)
                    emit(
                        "diarizing",
                        5,
                        total_steps,
                        86.0 + frac * 11.0,
                        f"Clustering speakers globally ({done}/{total} segments)...",
                    )

                has_aligned_words = any(bool(rec.get("aligned_words")) for rec in segments)
                if has_aligned_words:
                    utterances, speaker_map = run_word_aware_diarization(
                        samples,
                        segments,
                        sample_rate=sr,
                        num_speakers=diarization_num_speakers,
                        threshold=diarization_threshold,
                        on_progress=_diar_cb,
                    )
                    used_word_aware = True
                elif d_status["ready"]:
                    speaker_turns = run_speaker_diarization(
                        samples,
                        sample_rate=sr,
                        num_speakers=diarization_num_speakers,
                        threshold=diarization_threshold,
                        on_progress=_diar_cb,
                    )
                    utterances, speaker_map = fuse_transcript_with_diarization(segments, speaker_turns)
                    used_word_aware = True
                else:
                    diarization_note = "Diarization segmentation model not installed; saved transcript without speaker labels."
            except Exception as exc:
                diarization_note = f"Diarization skipped due to error: {exc}"
                used_word_aware = False
        else:
            diarization_note = "Diarization models not installed; saved transcript without speaker labels."

    if not used_word_aware:
        emit("finalizing", total_steps, total_steps, 97, "Fusing timestamps and punctuation...")
        utterances, speaker_map = fuse_transcript_with_diarization(segments, [])

    # Determine dominant detected language
    lang_counts: dict[str, int] = {}
    for rec in segments:
        lg = rec.get("language") or ""
        if lg:
            lang_counts[lg] = lang_counts.get(lg, 0) + 1
    detected_language = max(lang_counts.items(), key=lambda kv: kv[1])[0] if lang_counts else (norm_lang or "Unknown")

    # Clean up temporary chunk WAVs & checkpoint after successful completion
    for p in chunk_paths:
        p.unlink(missing_ok=True)
    checkpoint_path.unlink(missing_ok=True)
    try:
        work_dir.rmdir()
    except OSError:
        pass

    elapsed = round(time.perf_counter() - t_start, 2)
    emit(
        "completed",
        total_steps,
        total_steps,
        100,
        f"Done in {elapsed:.1f}s — {len(utterances)} segments, {len(speaker_map)} speaker(s).",
    )
    return {
        "duration_sec": duration_sec,
        "detected_language": detected_language,
        "waveform": waveform,
        "utterances": utterances,
        "speaker_map": speaker_map,
        "speaker_count": len(speaker_map),
        "elapsed_sec": elapsed,
        "diarization_note": diarization_note,
    }


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{r:02d}"
    return f"{m:02d}:{r:02d}"
