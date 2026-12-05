from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import SAMPLE_RATE, resolve_ffmpeg


@dataclass(frozen=True)
class AudioChunkPlan:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


def normalize_audio_to_wav(source: Path, destination: Path, sample_rate: int = SAMPLE_RATE) -> None:
    """Convert any FFmpeg-readable audio or video into 16kHz mono PCM16 WAV."""
    ffmpeg = resolve_ffmpeg()
    destination.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg audio conversion failed: {result.stderr.strip() or result.returncode}")


def compute_waveform_peaks(samples: np.ndarray, num_buckets: int = 480) -> list[float]:
    """Downsample mono float32 audio into normalized [0, 1] amplitude buckets for waveform display."""
    if len(samples) == 0:
        return []
    n = len(samples)
    buckets = min(num_buckets, max(24, n // 400))
    edges = np.linspace(0, n, buckets + 1, dtype=np.int64)
    peaks = np.empty(buckets, dtype=np.float32)
    abs_samples = np.abs(samples)
    for i in range(buckets):
        segment = abs_samples[edges[i] : edges[i + 1]]
        if len(segment):
            # 95th percentile peak looks cleaner than single-sample spikes
            peaks[i] = float(np.percentile(segment, 95))
        else:
            peaks[i] = 0.0
    max_peak = float(np.max(peaks)) if len(peaks) else 1.0
    if max_peak > 1e-6:
        peaks = peaks / max_peak
    return [round(float(p), 3) for p in peaks]


def _windowed_energy(
    samples: np.ndarray,
    *,
    sample_rate: int,
    analysis_window_seconds: float = 0.4,
) -> tuple[np.ndarray, int]:
    """Compute O(N) sliding sum of squared samples once for pause-aware splitting."""
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if samples.ndim != 1:
        raise ValueError("samples must be mono")
    window = max(1, round(analysis_window_seconds * sample_rate))
    if len(samples) <= window:
        return np.array([float(np.sum(np.square(samples, dtype=np.float64)))], dtype=np.float64), window
    cumulative = np.cumsum(np.square(samples.astype(np.float64, copy=False)))
    head = cumulative[window - 1 :]
    tail = np.concatenate((np.zeros(1, dtype=np.float64), cumulative[:-window]))
    return head - tail, window


def choose_quiet_split(
    energy: np.ndarray,
    window: int,
    *,
    sample_rate: int,
    target_seconds: float,
    search_radius_seconds: float = 15.0,
) -> float:
    """Locate the center of the quietest pause window near target_seconds."""
    n_samples = len(energy) + window - 1
    first = max(0, round((target_seconds - search_radius_seconds) * sample_rate))
    last = min(len(energy) - 1, round((target_seconds + search_radius_seconds) * sample_rate))
    if last <= first:
        return min(target_seconds, n_samples / sample_rate)
    quietest_start = first + int(np.argmin(energy[first : last + 1]))
    # Split in the middle of the quiet window so we don't clip the trailing syllable
    return (quietest_start + window / 2.0) / sample_rate


def plan_audio_chunks(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    target_seconds: float = 90.0,
    max_chunk_seconds: float = 270.0,
    search_radius_seconds: float = 15.0,
    analysis_window_seconds: float = 0.4,
) -> list[AudioChunkPlan]:
    """Split long audio into VRAM-safe, pause-aware contiguous chunks.

    - Stays safely below both the user's 8GB VRAM budget (default 90s)
      and Qwen3-ForcedAligner's 5-minute ceiling (hard capped < 285s).
    - Always cuts at the quietest silence/pause valley within +/- search_radius_seconds.
    """
    duration = len(samples) / sample_rate
    if duration <= 0:
        return []

    target = max(30.0, min(float(target_seconds), max_chunk_seconds))
    radius = min(float(search_radius_seconds), target * 0.25)

    if duration <= target + radius:
        return [AudioChunkPlan(0.0, duration)]

    energy, window = _windowed_energy(
        samples,
        sample_rate=sample_rate,
        analysis_window_seconds=analysis_window_seconds,
    )
    chunks: list[AudioChunkPlan] = []
    start = 0.0
    while duration - start > target + radius:
        split = choose_quiet_split(
            energy,
            window,
            sample_rate=sample_rate,
            target_seconds=start + target,
            search_radius_seconds=radius,
        )
        if split <= start + 5.0:
            split = min(start + target, duration)
        chunks.append(AudioChunkPlan(round(start, 3), round(split, 3)))
        start = split

    if duration - start > 0.05:
        chunks.append(AudioChunkPlan(round(start, 3), round(duration, 3)))
    return chunks


def find_quiet_midpoint(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Find the quietest split point near the middle of a chunk (used for automatic CUDA OOM recovery)."""
    duration = len(samples) / sample_rate
    if duration <= 2.0:
        return duration / 2.0
    energy, window = _windowed_energy(samples, sample_rate=sample_rate, analysis_window_seconds=0.3)
    return choose_quiet_split(
        energy,
        window,
        sample_rate=sample_rate,
        target_seconds=duration / 2.0,
        search_radius_seconds=min(8.0, duration * 0.25),
    )
