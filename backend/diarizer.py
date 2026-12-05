from __future__ import annotations

import ctypes
import os
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import pdist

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
        "engine": "Global CAM++ Voiceprint Clustering + Pyannote 3.0 (sherpa-onnx)",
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


def _import_sherpa_onnx() -> Any:
    vendor_sherpa_lib = Path(__file__).resolve().parent.parent / "vendor" / "sherpa_onnx" / "lib"
    if vendor_sherpa_lib.is_dir():
        os.add_dll_directory(str(vendor_sherpa_lib))
        ort_dll = vendor_sherpa_lib / "onnxruntime.dll"
        if ort_dll.is_file():
            ctypes.CDLL(str(ort_dll))
    import sherpa_onnx

    return sherpa_onnx


def _create_embedding_extractor(num_threads: int = 4) -> Any:
    if not (DIARIZATION_EMB_MODEL.is_file() and DIARIZATION_EMB_MODEL.stat().st_size > 1_000_000):
        raise RuntimeError(
            "Speaker embedding model not downloaded. Open Settings -> Diarization to download models."
        )
    sherpa_onnx = _import_sherpa_onnx()
    return sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(DIARIZATION_EMB_MODEL),
            num_threads=num_threads,
            provider="cpu",
        )
    )


def extract_span_embedding(
    extractor: Any,
    audio: np.ndarray,
    sample_rate: int,
    start_sec: float,
    end_sec: float,
    *,
    min_sec: float = 0.40,
) -> np.ndarray | None:
    """Extract an L2-normalized CAM++ voiceprint for [start_sec, end_sec].

    For long turns (> 10s), averages overlapping 6s sub-windows to suppress isolated pauses/noise.
    """
    dur = end_sec - start_sec
    if dur < min_sec:
        return None
    s_idx = max(0, int(round(start_sec * sample_rate)))
    e_idx = min(len(audio), int(round(end_sec * sample_rate)))
    if e_idx - s_idx < int(min_sec * sample_rate):
        return None
    seg = np.ascontiguousarray(audio[s_idx:e_idx], dtype=np.float32)

    def _run_one(clip: np.ndarray) -> np.ndarray | None:
        stream = extractor.create_stream()
        stream.accept_waveform(sample_rate, clip)
        stream.input_finished()
        vec = np.asarray(extractor.compute(stream), dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-8 or not np.isfinite(norm):
            return None
        return vec / norm

    if dur <= 10.0:
        return _run_one(seg)

    win = int(6.0 * sample_rate)
    step = int(3.0 * sample_rate)
    min_sub = int(1.5 * sample_rate)
    vecs: list[np.ndarray] = []
    pos = 0
    while pos < len(seg):
        sub = seg[pos : min(len(seg), pos + win)]
        if len(sub) >= min_sub:
            v = _run_one(sub)
            if v is not None:
                vecs.append(v)
        if pos + win >= len(seg):
            break
        pos += step
    if not vecs:
        return _run_one(seg)
    avg = np.mean(vecs, axis=0).astype(np.float32)
    norm = float(np.linalg.norm(avg))
    return (avg / norm) if norm > 1e-8 else None


def _ui_threshold_to_cosine_distance(threshold: float) -> float:
    """Map Settings UI sensitivity slider (0.45..0.85, default 0.65) to CAM++ cosine distance cutoff (0.35..0.75)."""
    return max(0.25, min(0.75, float(threshold) - 0.10))


def cluster_turn_embeddings(
    spans: list[tuple[float, float]],
    embeddings: list[np.ndarray | None],
    *,
    num_speakers: int = 0,
    threshold: float = 0.65,
    min_cluster_duration: float = 1.8,
) -> list[str]:
    """Global two-stage speaker clustering with centroid consolidation and short-turn absorption.

    1. Only reliable turns (>= min_cluster_duration) participate in creating global speaker clusters
       via Agglomerative Hierarchical Clustering (average linkage, cosine distance).
    2. Global cluster centroids (duration-weighted) are iteratively consolidated to eliminate
       over-split duplicate speakers and absorb tiny noisy micro-clusters (< 3.0s total speech).
    3. Short turns (< min_cluster_duration, e.g. 'ok', 'thanks') NEVER invent ghost speakers —
       they are strictly assigned to the best-matching existing cluster centroid with local temporal continuity.
    """
    n = len(spans)
    if n == 0:
        return []

    # L2-normalize any caller-supplied embeddings defensively
    norm_embs: list[np.ndarray | None] = []
    for emb in embeddings:
        if emb is None:
            norm_embs.append(None)
        else:
            v = np.asarray(emb, dtype=np.float32)
            nm = float(np.linalg.norm(v))
            norm_embs.append((v / nm) if nm > 1e-8 else None)

    durs = [max(0.0, float(e) - float(s)) for s, e in spans]
    rel_idx = [i for i in range(n) if norm_embs[i] is not None and durs[i] >= min_cluster_duration]
    if not rel_idx:
        # Fallback for very short recordings (< 1.8s turns only)
        rel_idx = [i for i in range(n) if norm_embs[i] is not None]
    if not rel_idx:
        return ["SPEAKER_01"] * n

    cos_cutoff = _ui_threshold_to_cosine_distance(threshold)
    fixed_k = int(num_speakers) if num_speakers and int(num_speakers) > 0 else 0

    if len(rel_idx) == 1:
        raw_labels = np.array([1], dtype=int)
    else:
        mat = np.stack([norm_embs[i] for i in rel_idx])  # type: ignore[arg-type]
        dists = np.clip(pdist(mat, metric="cosine"), 0.0, 2.0)
        z_mat = linkage(dists, method="average")
        if fixed_k > 0:
            raw_labels = fcluster(z_mat, t=min(fixed_k, len(rel_idx)), criterion="maxclust")
        else:
            raw_labels = fcluster(z_mat, t=cos_cutoff, criterion="distance")

    clusters: dict[int, list[tuple[int, float, np.ndarray]]] = {}
    for pos, cid in enumerate(raw_labels):
        si = rel_idx[pos]
        clusters.setdefault(int(cid), []).append((si, max(0.1, durs[si]), norm_embs[si]))  # type: ignore[arg-type]

    def _compute_centroids(
        cl: dict[int, list[tuple[int, float, np.ndarray]]],
    ) -> dict[int, tuple[float, np.ndarray]]:
        out: dict[int, tuple[float, np.ndarray]] = {}
        for cid, items in cl.items():
            total_d = sum(d for _, d, _ in items)
            cvec = sum(d * v for _, d, v in items)
            cvec = cvec / (float(np.linalg.norm(cvec)) + 1e-8)
            out[cid] = (total_d, cvec)
        return out

    # Post-clustering global centroid consolidation (skip automatic merges if user locked exact speaker count)
    if fixed_k <= 0:
        while len(clusters) > 1:
            centroids = _compute_centroids(clusters)
            cids = sorted(centroids.keys())
            best_pair: tuple[int, int] | None = None
            best_dist = 1e9
            for ai in range(len(cids)):
                for bi in range(ai + 1, len(cids)):
                    ca, cb = cids[ai], cids[bi]
                    da, va = centroids[ca]
                    db, vb = centroids[cb]
                    dist = max(0.0, 1.0 - float(np.dot(va, vb)))
                    limit = cos_cutoff * 0.95
                    # Micro-cluster (< 3.0s total speech) is absorbed more readily into a major speaker (>= 6.0s)
                    if (da < 3.0 and db >= 6.0) or (db < 3.0 and da >= 6.0):
                        limit = min(0.68, cos_cutoff + 0.12)
                    if dist < limit and dist < best_dist:
                        best_dist = dist
                        best_pair = (ca, cb)
            if not best_pair:
                break
            ca, cb = best_pair
            clusters[ca].extend(clusters.pop(cb))

    centroids = _compute_centroids(clusters)
    assigned: dict[int, int] = {}
    for cid, items in clusters.items():
        for si, _, _ in items:
            assigned[si] = cid

    def _nearest_assigned_neighbors(idx: int) -> tuple[tuple[int, float] | None, tuple[int, float] | None]:
        s_i, e_i = spans[idx]
        prev_info: tuple[int, float] | None = None
        for j in range(idx - 1, -1, -1):
            gap = max(0.0, s_i - spans[j][1])
            if gap > 3.5:
                break
            if j in assigned:
                prev_info = (assigned[j], gap)
                break
        next_info: tuple[int, float] | None = None
        for j in range(idx + 1, n):
            gap = max(0.0, spans[j][0] - e_i)
            if gap > 3.5:
                break
            if j in assigned:
                next_info = (assigned[j], gap)
                break
        return prev_info, next_info

    # Pass 1: Assign short turns that DO have valid embeddings (>= 0.40s) via centroid similarity + temporal prior
    for i in range(n):
        if i in assigned:
            continue
        emb = norm_embs[i]
        if emb is None:
            continue
        prev_nb, next_nb = _nearest_assigned_neighbors(i)
        dur = durs[i]
        best_cid = None
        best_score = -1e9
        for cid, (_, cvec) in centroids.items():
            sim = float(np.dot(emb, cvec))
            bonus = 0.0
            if prev_nb and prev_nb[0] == cid and prev_nb[1] <= 2.0:
                bonus = max(bonus, 0.10 if dur >= 0.8 else 0.18)
            if next_nb and next_nb[0] == cid and next_nb[1] <= 2.0:
                bonus = max(bonus, 0.10 if dur >= 0.8 else 0.18)
            if sim + bonus > best_score:
                best_score = sim + bonus
                best_cid = cid
        if best_cid is not None:
            assigned[i] = best_cid

    # Pass 2: Assign ultra-short turns without embeddings (< 0.40s, e.g. single syllable) to closest temporal neighbor
    default_cid = max(centroids.items(), key=lambda kv: kv[1][0])[0]
    for i in range(n):
        if i in assigned:
            continue
        prev_nb, next_nb = _nearest_assigned_neighbors(i)
        if prev_nb and next_nb:
            assigned[i] = prev_nb[0] if prev_nb[1] <= next_nb[1] else next_nb[0]
        elif prev_nb:
            assigned[i] = prev_nb[0]
        elif next_nb:
            assigned[i] = next_nb[0]
        else:
            assigned[i] = default_cid

    # Normalize cluster IDs sequentially in order of first appearance (SPEAKER_01, SPEAKER_02, ...)
    canonical_map: dict[int, str] = {}
    labels: list[str] = []
    for i in range(n):
        cid = assigned[i]
        if cid not in canonical_map:
            canonical_map[cid] = f"SPEAKER_{len(canonical_map) + 1:02d}"
        labels.append(canonical_map[cid])
    return labels


def run_speaker_diarization(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    num_speakers: int = 0,
    threshold: float = 0.65,
    num_threads: int = 4,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[SpeakerTurn]:
    """Run 100% local, zero-VRAM audio-only speaker diarization via Pyannote 3.0 + Global CAM++ Re-Clustering.

    Uses Pyannote Segmentation 3.0 to detect speech segments, then re-embeds every segment globally
    with 3D-Speaker CAM++ and runs hierarchical clustering + short-turn absorption to eliminate
    10-second window over-splitting and ghost speakers.
    """
    status = get_diarization_model_status()
    if not status["ready"]:
        raise RuntimeError(
            "Diarization models not downloaded. Open Settings -> Diarization to download them."
        )

    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    audio = np.ascontiguousarray(samples, dtype=np.float32)
    if len(audio) < sample_rate * 0.5:
        return []

    sherpa_onnx = _import_sherpa_onnx()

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
    if not segments:
        return []

    # Pre-merge contiguous same-raw-speaker fragments split across Pyannote's 10s window boundary
    merged_raw: list[tuple[float, float, int]] = []
    for seg in segments:
        s, e, spk = float(seg.start), float(seg.end), int(seg.speaker)
        if merged_raw and merged_raw[-1][2] == spk and (s - merged_raw[-1][1]) <= 0.65 and (e - merged_raw[-1][0]) <= 20.0:
            merged_raw[-1] = (merged_raw[-1][0], e, spk)
        else:
            merged_raw.append((s, e, spk))

    # Stage 2: Global CAM++ re-embedding + Agglomerative Clustering + Short-Turn Absorption
    extractor = _create_embedding_extractor(num_threads=num_threads)
    spans = [(s, e) for s, e, _ in merged_raw]
    embeddings = [extract_span_embedding(extractor, audio, sample_rate, s, e) for s, e in spans]
    labels = cluster_turn_embeddings(
        spans,
        embeddings,
        num_speakers=num_speakers,
        threshold=threshold,
        min_cluster_duration=1.8,
    )

    turns: list[SpeakerTurn] = []
    for (s, e), spk_id in zip(spans, labels):
        if turns and turns[-1].speaker_id == spk_id and (s - turns[-1].end) <= 0.65:
            turns[-1] = SpeakerTurn(start=turns[-1].start, end=round(e, 3), speaker_id=spk_id)
        else:
            turns.append(SpeakerTurn(start=round(s, 3), end=round(e, 3), speaker_id=spk_id))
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

    for w in words:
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
            extra_open = "".join(ch for ch in skipped if ch in OPENING_PUNCT)
            matched_surface = search_window[rel : rel + len(token)]
            pos += rel + len(token)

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
    pause_break_sec: float = 0.80,
    max_sentence_sec: float = 16.0,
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


def _split_long_sentence_if_speaker_switches(
    extractor: Any,
    audio: np.ndarray,
    sample_rate: int,
    sent_words: list[TimedWord],
    *,
    split_cos_dist: float,
) -> list[list[TimedWord]]:
    """Detect rapid unpunctuated back-and-forth speaker changes inside long sentences (>= 5.5s)."""
    if len(sent_words) < 4:
        return [sent_words]
    total_dur = sent_words[-1].end - sent_words[0].start
    if total_dur < 5.5:
        return [sent_words]

    # Look for the largest internal acoustic pause >= 0.28s where both sides have >= 1.8s of speech
    best_split_idx = -1
    best_gap = 0.0
    for i in range(1, len(sent_words)):
        left_dur = sent_words[i - 1].end - sent_words[0].start
        right_dur = sent_words[-1].end - sent_words[i].start
        if left_dur < 1.8 or right_dur < 1.8:
            continue
        gap = sent_words[i].start - sent_words[i - 1].end
        if gap >= 0.28 and gap > best_gap:
            best_gap = gap
            best_split_idx = i

    if best_split_idx == -1:
        return [sent_words]

    left_ws = sent_words[:best_split_idx]
    right_ws = sent_words[best_split_idx:]
    v_left = extract_span_embedding(extractor, audio, sample_rate, left_ws[0].start, left_ws[-1].end)
    v_right = extract_span_embedding(extractor, audio, sample_rate, right_ws[0].start, right_ws[-1].end)
    if v_left is not None and v_right is not None:
        dist = max(0.0, 1.0 - float(np.dot(v_left, v_right)))
        if dist >= split_cos_dist:
            return [left_ws, right_ws]
    return [sent_words]


def _build_utterances_from_labeled_groups(
    groups: list[tuple[str, list[TimedWord]]],
    *,
    merge_gap_sec: float = 2.0,
    max_turn_sec: float = 40.0,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Merge consecutive same-speaker groups into clean readable turns and assign SPEAKER_01..N labels."""
    merged: list[tuple[str, list[TimedWord]]] = []
    for spk, ws in groups:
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

    speaker_ids = _ordered_unique_speakers(utterances)
    speaker_map = {sid: f"Speaker {i + 1}" for i, sid in enumerate(speaker_ids)}
    return utterances, speaker_map


def run_word_aware_diarization(
    samples: np.ndarray,
    chunk_records: list[dict[str, Any]],
    *,
    sample_rate: int = SAMPLE_RATE,
    num_speakers: int = 0,
    threshold: float = 0.65,
    num_threads: int = 4,
    merge_gap_sec: float = 2.0,
    max_turn_sec: float = 40.0,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Sentence-aligned Global CAM++ Voiceprint Diarization (0 MiB GPU VRAM).

    Eliminates 10s-window over-splitting and mid-sentence speaker flips by:
    1. Grouping punctuated word timestamps into clean sentence-level spans (splitting long unpunctuated
       sentences only when an internal pause exhibits a clear CAM++ voiceprint jump).
    2. Extracting full-span L2-normalized CAM++ embeddings globally across the entire meeting.
    3. Running Global Agglomerative Clustering + Centroid Consolidation on reliable turns (>= 1.8s)
       and strictly absorbing short turns (< 1.8s) into existing clusters (zero ghost speakers).
    """
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    audio = np.ascontiguousarray(samples, dtype=np.float32)

    all_words: list[TimedWord] = []
    fallback_records: list[dict[str, Any]] = []

    for rec in chunk_records:
        raw_text = (rec.get("transcription") or "").strip()
        raw_words = rec.get("aligned_words") or []
        if raw_words:
            chunk_words = [
                TimedWord(
                    text=w["text"],
                    start=float(w["start"]),
                    end=float(w["end"]),
                    display_text=w.get("display_text") or w["text"],
                )
                for w in raw_words
                if w.get("text")
            ]
            # Only re-attach punctuation when raw_text is provided separately from pre-punctuated words
            if raw_text and not rec.get("words_already_punctuated"):
                all_words.extend(reattach_punctuation(raw_text, chunk_words))
            else:
                all_words.extend(chunk_words)
        elif raw_text:
            fallback_records.append(rec)

    if not all_words:
        # Pure unaligned fallback: use upgraded audio-only global diarization
        turns = run_speaker_diarization(
            audio,
            sample_rate=sample_rate,
            num_speakers=num_speakers,
            threshold=threshold,
            num_threads=num_threads,
            on_progress=on_progress,
        )
        return fuse_transcript_with_diarization(chunk_records, turns)

    extractor = _create_embedding_extractor(num_threads=num_threads)
    raw_sentences = _split_into_sentences(all_words, pause_break_sec=0.80, max_sentence_sec=16.0)
    cos_cutoff = _ui_threshold_to_cosine_distance(threshold)

    # Check long sentences for rapid unpunctuated speaker switches
    refined_sentences: list[list[TimedWord]] = []
    for sent in raw_sentences:
        refined_sentences.extend(
            _split_long_sentence_if_speaker_switches(
                extractor, audio, sample_rate, sent, split_cos_dist=max(0.45, cos_cutoff)
            )
        )

    # Build unified list of spans (sentences + any fallback unaligned chunks)
    spans: list[tuple[float, float]] = [(ws[0].start, ws[-1].end) for ws in refined_sentences]
    fallback_start_idx = len(spans)
    for rec in fallback_records:
        spans.append((float(rec.get("start", 0.0)), float(rec.get("end", 0.0))))

    total_items = len(spans)
    embeddings: list[np.ndarray | None] = []
    for i, (s, e) in enumerate(spans):
        embeddings.append(extract_span_embedding(extractor, audio, sample_rate, s, e))
        if on_progress and (i == total_items - 1 or (i + 1) % 8 == 0):
            on_progress(i + 1, total_items)

    labels = cluster_turn_embeddings(
        spans,
        embeddings,
        num_speakers=num_speakers,
        threshold=threshold,
        min_cluster_duration=1.8,
    )

    sent_groups = [(labels[i], refined_sentences[i]) for i in range(fallback_start_idx)]
    utterances, speaker_map = _build_utterances_from_labeled_groups(
        sent_groups,
        merge_gap_sec=merge_gap_sec,
        max_turn_sec=max_turn_sec,
    )

    if fallback_records:
        for offset, rec in enumerate(fallback_records):
            lbl = labels[fallback_start_idx + offset]
            utterances.append(
                {
                    "start_sec": round(float(rec.get("start", 0.0)), 3),
                    "end_sec": round(float(rec.get("end", 0.0)), 3),
                    "speaker_id": lbl,
                    "text": (rec.get("transcription") or "").strip(),
                    "words": [],
                }
            )
        utterances.sort(key=lambda u: u["start_sec"])
        speaker_ids = _ordered_unique_speakers(utterances)
        speaker_map = {sid: f"Speaker {i + 1}" for i, sid in enumerate(speaker_ids)}

    return utterances, speaker_map


def rediarize_existing_utterances(
    samples: np.ndarray,
    existing_utterances: list[dict[str, Any]],
    *,
    sample_rate: int = SAMPLE_RATE,
    num_speakers: int = 0,
    threshold: float = 0.65,
    enable_diarization: bool = True,
    num_threads: int = 4,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Fast CPU-only speaker re-diarization for an already-transcribed meeting (0 MiB GPU VRAM)."""
    if not existing_utterances:
        return [], {}

    if not enable_diarization:
        cleaned: list[dict[str, Any]] = []
        for u in existing_utterances:
            cleaned.append(
                {
                    "start_sec": float(u["start_sec"]),
                    "end_sec": float(u["end_sec"]),
                    "speaker_id": "",
                    "text": u["text"],
                    "words": u.get("words") or [],
                }
            )
        return cleaned, {}

    # Check if we have word-level timestamps saved across utterances
    has_words = any(bool(u.get("words")) for u in existing_utterances)
    if has_words:
        pseudo_chunks: list[dict[str, Any]] = []
        for u in existing_utterances:
            ws = u.get("words") or []
            if ws:
                pseudo_chunks.append(
                    {
                        "start": float(u["start_sec"]),
                        "end": float(u["end_sec"]),
                        "transcription": u["text"],
                        "aligned_words": ws,
                        "words_already_punctuated": True,
                    }
                )
            elif (u.get("text") or "").strip():
                pseudo_chunks.append(
                    {
                        "start": float(u["start_sec"]),
                        "end": float(u["end_sec"]),
                        "transcription": u["text"],
                        "aligned_words": [],
                    }
                )
        return run_word_aware_diarization(
            samples,
            pseudo_chunks,
            sample_rate=sample_rate,
            num_speakers=num_speakers,
            threshold=threshold,
            num_threads=num_threads,
            on_progress=on_progress,
        )

    # Utterance-span-only fallback (no word timestamps)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    audio = np.ascontiguousarray(samples, dtype=np.float32)
    extractor = _create_embedding_extractor(num_threads=num_threads)
    spans = [(float(u["start_sec"]), float(u["end_sec"])) for u in existing_utterances]
    embeddings = [extract_span_embedding(extractor, audio, sample_rate, s, e) for s, e in spans]
    labels = cluster_turn_embeddings(
        spans,
        embeddings,
        num_speakers=num_speakers,
        threshold=threshold,
        min_cluster_duration=1.8,
    )
    updated: list[dict[str, Any]] = []
    for u, lbl in zip(existing_utterances, labels):
        updated.append(
            {
                "start_sec": float(u["start_sec"]),
                "end_sec": float(u["end_sec"]),
                "speaker_id": lbl,
                "text": u["text"],
                "words": u.get("words") or [],
            }
        )
    speaker_ids = _ordered_unique_speakers(updated)
    speaker_map = {sid: f"Speaker {i + 1}" for i, sid in enumerate(speaker_ids)}
    return updated, speaker_map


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

    sentences = _split_into_sentences(all_words)

    atomic_segments: list[tuple[str, list[TimedWord]]] = []
    for sent in sentences:
        if not speaker_turns:
            atomic_segments.append(("", sent))
            continue

        word_spks = [_assign_word_speaker(w, speaker_turns) for w in sent]
        last_known = next((s for s in word_spks if s), "")
        for i in range(len(word_spks)):
            if word_spks[i]:
                last_known = word_spks[i]
            else:
                word_spks[i] = last_known

        runs: list[tuple[str, list[TimedWord]]] = []
        for w, spk in zip(sent, word_spks):
            if runs and runs[-1][0] == spk:
                runs[-1][1].append(w)
            else:
                runs.append((spk, [w]))

        # Only split inside a punctuated sentence if multiple speakers each speak >= 1.8s
        substantial_speakers = {
            spk for spk, ws in runs if spk and (ws[-1].end - ws[0].start) >= 1.8
        }
        if len(substantial_speakers) >= 2:
            cleaned: list[tuple[str, list[TimedWord]]] = []
            for spk, ws in runs:
                dur = ws[-1].end - ws[0].start
                if cleaned and dur < 0.9 and spk != cleaned[-1][0]:
                    cleaned[-1][1].extend(ws)
                elif cleaned and cleaned[-1][0] == spk:
                    cleaned[-1][1].extend(ws)
                else:
                    cleaned.append((spk, list(ws)))
            atomic_segments.extend(cleaned)
        else:
            dom = _dominant_speaker_for_words(sent, speaker_turns)
            atomic_segments.append((dom, sent))

    if speaker_turns:
        for i in range(len(atomic_segments)):
            if not atomic_segments[i][0]:
                if i > 0 and atomic_segments[i - 1][0]:
                    atomic_segments[i] = (atomic_segments[i - 1][0], atomic_segments[i][1])
                elif i + 1 < len(atomic_segments) and atomic_segments[i + 1][0]:
                    atomic_segments[i] = (atomic_segments[i + 1][0], atomic_segments[i][1])

    utterances, speaker_map = _build_utterances_from_labeled_groups(
        atomic_segments,
        merge_gap_sec=merge_gap_sec,
        max_turn_sec=max_turn_sec,
    )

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
