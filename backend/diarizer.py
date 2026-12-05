from __future__ import annotations

import re
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .config import (
    DIARIZATION_DIR,
    DIARIZATION_EMB_MODEL,
    DIARIZATION_EMB_URL,
    DIARIZATION_SEG_MODEL,
    DIARIZATION_SEG_URL,
    SAMPLE_RATE,
)

SENTENCE_END_PUNCT = set("。！？!?.;；")
TRAILING_PUNCT = set("，。！？、；：,.!?;:…—–-\"'”’）)]】》」』")
OPENING_PUNCT = set("“‘（([【《「『")


@dataclass(frozen=True)
class SpeakerTurn:
    start: float
    end: float
    speaker_id: str


@dataclass
class TimedWord:
    text: str
    start: float
    end: float
    display_text: str = ""

    def __post_init__(self) -> None:
        if not self.display_text:
            self.display_text = self.text


def get_diarization_model_status() -> dict[str, Any]:
    seg_ok = DIARIZATION_SEG_MODEL.is_file() and DIARIZATION_SEG_MODEL.stat().st_size > 100_000
    emb_ok = DIARIZATION_EMB_MODEL.is_file() and DIARIZATION_EMB_MODEL.stat().st_size > 1_000_000
    return {
        "ready": seg_ok and emb_ok,
        "segmentation_ready": seg_ok,
        "embedding_ready": emb_ok,
        "segmentation_path": str(DIARIZATION_SEG_MODEL),
        "embedding_path": str(DIARIZATION_EMB_MODEL),
        "engine": "sherpa-onnx (Pyannote Segmentation 3.0 + 3D-Speaker CAM++ ZH/EN)",
        "device": "CPU (0 MiB GPU VRAM)",
    }


def download_diarization_models(
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Download Pyannote 3.0 segmentation + 3D-Speaker CAM++ bilingual ONNX models (~35 MB total)."""
    DIARIZATION_DIR.mkdir(parents=True, exist_ok=True)

    if not DIARIZATION_SEG_MODEL.is_file():
        if on_progress:
            on_progress("Downloading Pyannote Segmentation 3.0 ONNX (~7 MB)...")
        tar_path = DIARIZATION_DIR / "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
        urllib.request.urlretrieve(DIARIZATION_SEG_URL, tar_path)
        with tarfile.open(tar_path, "r:bz2") as tf:
            tf.extractall(DIARIZATION_DIR, filter="data")
        tar_path.unlink(missing_ok=True)

    if not DIARIZATION_EMB_MODEL.is_file():
        if on_progress:
            on_progress("Downloading 3D-Speaker CAM++ ZH/EN ONNX (~28 MB)...")
        tmp_path = DIARIZATION_EMB_MODEL.with_suffix(".onnx.tmp")
        urllib.request.urlretrieve(DIARIZATION_EMB_URL, tmp_path)
        tmp_path.replace(DIARIZATION_EMB_MODEL)

    return get_diarization_model_status()


def run_speaker_diarization(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    num_speakers: int = 0,
    threshold: float = 0.65,
    num_threads: int = 4,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[SpeakerTurn]:
    """Run 100% local, zero-VRAM speaker diarization via sherpa-onnx on 16kHz mono float32 audio.

    Speaker IDs are normalized in order of first appearance: SPEAKER_01, SPEAKER_02, ...
    """
    status = get_diarization_model_status()
    if not status["ready"]:
        raise RuntimeError(
            "Diarization models not downloaded. Open Settings -> Speaker Diarization to download them."
        )

    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    audio = np.ascontiguousarray(samples, dtype=np.float32)
    if len(audio) < sample_rate * 0.5:
        return []

    import ctypes
    import os

    vendor_sherpa_lib = Path(__file__).resolve().parent.parent / "vendor" / "sherpa_onnx" / "lib"
    if vendor_sherpa_lib.is_dir():
        os.add_dll_directory(str(vendor_sherpa_lib))
        ort_dll = vendor_sherpa_lib / "onnxruntime.dll"
        if ort_dll.is_file():
            ctypes.CDLL(str(ort_dll))

    import sherpa_onnx

    # num_clusters <= 0 tells sherpa-onnx FastClustering to infer speaker count via threshold
    cluster_count = int(num_speakers) if num_speakers and num_speakers > 0 else -1
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(DIARIZATION_SEG_MODEL),
            ),
            num_threads=num_threads,
            provider="cpu",
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(DIARIZATION_EMB_MODEL),
            num_threads=num_threads,
            provider="cpu",
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=cluster_count,
            threshold=float(threshold),
        ),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise RuntimeError("Invalid sherpa-onnx speaker diarization configuration.")

    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)

    def _callback(num_processed_chunks: int, num_total_chunks: int) -> int:
        if on_progress:
            on_progress(num_processed_chunks, num_total_chunks)
        return 0

    segments = diarizer.process(audio, callback=_callback).sort_by_start_time()

    # Normalize arbitrary cluster labels into sequential SPEAKER_01, SPEAKER_02, ... by first appearance
    raw_to_canonical: dict[int, str] = {}
    turns: list[SpeakerTurn] = []
    for seg in segments:
        if seg.speaker not in raw_to_canonical:
            idx = len(raw_to_canonical) + 1
            raw_to_canonical[seg.speaker] = f"SPEAKER_{idx:02d}"
        turns.append(
            SpeakerTurn(
                start=round(float(seg.start), 3),
                end=round(float(seg.end), 3),
                speaker_id=raw_to_canonical[seg.speaker],
            )
        )
    return turns


def reattach_punctuation(transcription: str, words: list[TimedWord]) -> list[TimedWord]:
    """Re-attach punctuation from Qwen3-ASR's punctuated text onto ForcedAligner's word items.

    Qwen3-ForcedAligner strips punctuation from its aligned tokens. Matching tokens forward
    against the original transcription restores commas, periods, and quotes cleanly while
    preserving exact word timestamps.
    """
    if not words:
        return []
    text = (transcription or "").strip()
    if not text:
        return words

    n = len(text)
    pos = 0
    enriched: list[TimedWord] = []

    for idx, w in enumerate(words):
        token = w.text.strip()
        if not token:
            continue

        # Capture any opening punctuation immediately before token
        prefix = ""
        while pos < n and (text[pos].isspace() or text[pos] in OPENING_PUNCT):
            if text[pos] in OPENING_PUNCT:
                prefix += text[pos]
            pos += 1

        # Bounded lookahead match (case-insensitive)
        search_window = text[pos : min(n, pos + max(24, len(token) * 3))]
        rel = search_window.lower().find(token.lower())
        if rel != -1:
            skipped = search_window[:rel]
            # Preserve punctuation that sat right before the token
            extra_open = "".join(ch for ch in skipped if ch in OPENING_PUNCT)
            matched_surface = search_window[rel : rel + len(token)]
            pos += rel + len(token)

            # Consume trailing punctuation directly after this token
            suffix = ""
            while pos < n and text[pos] in TRAILING_PUNCT:
                suffix += text[pos]
                pos += 1

            display = f"{prefix}{extra_open}{matched_surface}{suffix}"
        else:
            display = f"{prefix}{token}"

        enriched.append(
            TimedWord(
                text=w.text,
                start=w.start,
                end=w.end,
                display_text=display,
            )
        )

    # Append any trailing sentence punctuation left at the very end of the chunk
    if enriched and pos < n:
        rem = "".join(ch for ch in text[pos:] if ch in TRAILING_PUNCT)
        if rem:
            enriched[-1].display_text += rem

    return enriched


def join_timed_words(words: list[TimedWord]) -> str:
    """Join Chinese/English mixed TimedWords with natural spacing."""
    out = ""
    for w in words:
        token = (w.display_text or w.text).strip()
        if not token:
            continue
        if out:
            prev_ch = out[-1]
            curr_ch = token[0]
            prev_latin = prev_ch.isascii() and (prev_ch.isalnum() or prev_ch in ",.!?;:)]}\"'")
            curr_latin = curr_ch.isascii() and (curr_ch.isalnum() or curr_ch in "([{\"'")
            if prev_latin and curr_latin:
                out += " "
        out += token
    return out.strip()


def _assign_word_speaker(word: TimedWord, turns: list[SpeakerTurn]) -> str:
    """Pick the diarization speaker turn with largest temporal overlap (or nearest turn within 1.5s)."""
    if not turns:
        return ""
    best_speaker = ""
    best_overlap = 0.0
    word_mid = (word.start + word.end) / 2.0
    nearest_speaker = ""
    nearest_dist = 1e9

    for t in turns:
        if t.end < word.start - 2.0:
            continue
        if t.start > word.end + 2.0:
            break
        overlap = max(0.0, min(word.end, t.end) - max(word.start, t.start))
        if overlap > best_overlap:
            best_overlap = overlap
            best_speaker = t.speaker_id

        if t.start <= word_mid <= t.end:
            dist = 0.0
        else:
            dist = min(abs(word_mid - t.start), abs(word_mid - t.end))
        if dist < nearest_dist:
            nearest_dist = dist
            nearest_speaker = t.speaker_id

    if best_overlap > 0.0:
        return best_speaker
    if nearest_dist <= 1.5:
        return nearest_speaker
    return ""


def _split_into_sentences(
    words: list[TimedWord],
    *,
    pause_break_sec: float = 0.85,
    max_sentence_sec: float = 18.0,
) -> list[list[TimedWord]]:
    """Group timed words into natural sentence-like units using punctuation and acoustic pauses."""
    if not words:
        return []
    groups: list[list[TimedWord]] = []
    current: list[TimedWord] = []

    for w in words:
        if current:
            gap = w.start - current[-1].end
            dur = w.end - current[0].start
            if gap >= pause_break_sec or dur >= max_sentence_sec:
                groups.append(current)
                current = []
        current.append(w)
        disp = (w.display_text or w.text).rstrip()
        if disp and disp[-1] in SENTENCE_END_PUNCT:
            groups.append(current)
            current = []

    if current:
        groups.append(current)
    return groups


def _dominant_speaker_for_words(words: list[TimedWord], turns: list[SpeakerTurn]) -> str:
    """Duration-weighted majority speaker vote across words in a sentence."""
    if not turns or not words:
        return ""
    weights: dict[str, float] = {}
    for w in words:
        spk = _assign_word_speaker(w, turns)
        if not spk:
            continue
        dur = max(0.05, w.end - w.start)
        weights[spk] = weights.get(spk, 0.0) + dur
    if not weights:
        return ""
    return max(weights.items(), key=lambda kv: kv[1])[0]


def fuse_transcript_with_diarization(
    chunk_records: list[dict[str, Any]],
    speaker_turns: list[SpeakerTurn],
    *,
    merge_gap_sec: float = 1.6,
    max_turn_sec: float = 35.0,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Build clean speaker-attributed utterances from chunk transcriptions, word alignments, and speaker turns.

    - Re-attaches natural ASR punctuation onto ForcedAligner word timestamps.
    - When speaker_turns are available, resolves speaker per sentence/sub-turn via duration-weighted voting,
      splits cleanly on speaker switches, and merges adjacent same-speaker sentences into readable turns.
    - When speaker_turns are empty (diarization disabled or unavailable), produces clean timestamped paragraphs.
    """
    all_words: list[TimedWord] = []
    fallback_utterances: list[dict[str, Any]] = []

    for rec in chunk_records:
        raw_text = (rec.get("transcription") or "").strip()
        raw_words = rec.get("aligned_words") or []
        if raw_words:
            chunk_words = [
                TimedWord(text=w["text"], start=float(w["start"]), end=float(w["end"]))
                for w in raw_words
                if w.get("text")
            ]
            enriched = reattach_punctuation(raw_text, chunk_words)
            all_words.extend(enriched)
        elif raw_text:
            # Fallback if alignment was disabled or skipped for this chunk
            start_s = float(rec.get("start", 0.0))
            end_s = float(rec.get("end", start_s))
            spk = ""
            if speaker_turns:
                spk = _assign_word_speaker(TimedWord(text=raw_text, start=start_s, end=end_s), speaker_turns)
            fallback_utterances.append(
                {
                    "start_sec": round(start_s, 3),
                    "end_sec": round(end_s, 3),
                    "speaker_id": spk,
                    "text": raw_text,
                    "words": [],
                }
            )

    if not all_words:
        speaker_ids = _ordered_unique_speakers(fallback_utterances)
        speaker_map = {sid: f"Speaker {i + 1}" for i, sid in enumerate(speaker_ids)}
        return fallback_utterances, speaker_map

    # Step 1: Break into natural sentences; if a long sentence spans a clear mid-sentence speaker switch, split it.
    sentences = _split_into_sentences(all_words)
    atomic_segments: list[tuple[str, list[TimedWord]]] = []

    for sent in sentences:
        if not speaker_turns:
            atomic_segments.append(("", sent))
            continue

        # Check if sentence has a sustained speaker switch inside it (>= 3 words and >= 1.2s per side)
        word_spks = [_assign_word_speaker(w, speaker_turns) for w in sent]
        # Fill blank word speaker labels from nearest non-blank inside sentence
        last_known = next((s for s in word_spks if s), "")
        for i in range(len(word_spks)):
            if word_spks[i]:
                last_known = word_spks[i]
            else:
                word_spks[i] = last_known

        # Group contiguous runs inside sentence
        runs: list[tuple[str, list[TimedWord]]] = []
        for w, spk in zip(sent, word_spks):
            if runs and runs[-1][0] == spk:
                runs[-1][1].append(w)
            else:
                runs.append((spk, [w]))

        # Only split a sentence if multiple runs are each substantial (>= 1.2s), else vote one speaker for the sentence
        substantial_speakers = {
            spk for spk, ws in runs if spk and (ws[-1].end - ws[0].start) >= 1.2
        }
        if len(substantial_speakers) >= 2:
            # Absorb tiny flicker runs into neighboring substantial run
            cleaned: list[tuple[str, list[TimedWord]]] = []
            for spk, ws in runs:
                dur = ws[-1].end - ws[0].start
                if cleaned and dur < 0.7 and spk != cleaned[-1][0]:
                    cleaned[-1][1].extend(ws)
                elif cleaned and cleaned[-1][0] == spk:
                    cleaned[-1][1].extend(ws)
                else:
                    cleaned.append((spk, list(ws)))
            atomic_segments.extend(cleaned)
        else:
            dom = _dominant_speaker_for_words(sent, speaker_turns)
            atomic_segments.append((dom, sent))

    # Step 2: Fill any empty speaker labels from neighbors when diarization was active
    if speaker_turns:
        for i in range(len(atomic_segments)):
            if not atomic_segments[i][0]:
                if i > 0 and atomic_segments[i - 1][0]:
                    atomic_segments[i] = (atomic_segments[i - 1][0], atomic_segments[i][1])
                elif i + 1 < len(atomic_segments) and atomic_segments[i + 1][0]:
                    atomic_segments[i] = (atomic_segments[i + 1][0], atomic_segments[i][1])

    # Step 3: Merge adjacent sentences by the same speaker into clean readable meeting turns
    merged: list[tuple[str, list[TimedWord]]] = []
    for spk, ws in atomic_segments:
        if not ws:
            continue
        if merged:
            prev_spk, prev_ws = merged[-1]
            gap = ws[0].start - prev_ws[-1].end
            combined_dur = ws[-1].end - prev_ws[0].start
            if prev_spk == spk and gap <= merge_gap_sec and combined_dur <= max_turn_sec:
                prev_ws.extend(ws)
                continue
        merged.append((spk, list(ws)))

    # Re-index final speaker IDs cleanly in order of transcript appearance
    final_id_map: dict[str, str] = {}
    utterances: list[dict[str, Any]] = []
    for spk, ws in merged:
        canonical = ""
        if spk:
            if spk not in final_id_map:
                final_id_map[spk] = f"SPEAKER_{len(final_id_map) + 1:02d}"
            canonical = final_id_map[spk]
        text = join_timed_words(ws)
        if not text:
            continue
        utterances.append(
            {
                "start_sec": round(ws[0].start, 3),
                "end_sec": round(ws[-1].end, 3),
                "speaker_id": canonical,
                "text": text,
                "words": [
                    {
                        "text": w.display_text or w.text,
                        "start": round(w.start, 3),
                        "end": round(w.end, 3),
                    }
                    for w in ws
                ],
            }
        )

    # Combine with any fallback utterances if mixed
    if fallback_utterances:
        utterances.extend(fallback_utterances)
        utterances.sort(key=lambda u: u["start_sec"])

    speaker_ids = _ordered_unique_speakers(utterances)
    speaker_map = {sid: f"Speaker {i + 1}" for i, sid in enumerate(speaker_ids)}
    return utterances, speaker_map


def _ordered_unique_speakers(utterances: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for u in utterances:
        sid = u.get("speaker_id") or ""
        if sid and sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered
