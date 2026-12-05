from __future__ import annotations

import math
import threading
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from scipy.signal import butter, resample_poly, sosfilt

from .config import AUDIO_DIR, SAMPLE_RATE


def list_audio_devices() -> dict[str, Any]:
    """List Windows WASAPI loopback (system audio output) and microphone input devices via pyaudiowpatch."""
    try:
        import pyaudiowpatch as pyaudio
    except Exception as exc:
        return {"available": False, "error": str(exc), "microphones": [], "loopbacks": []}

    pa = pyaudio.PyAudio()
    mics: list[dict[str, Any]] = []
    loopbacks: list[dict[str, Any]] = []
    default_mic = None
    default_loopback = None
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        wasapi_idx = wasapi["index"]
        default_in_idx = wasapi.get("defaultInputDevice", -1)

        try:
            def_lb_info = pa.get_default_wasapi_loopback()
            default_loopback = int(def_lb_info["index"])
        except Exception:
            default_loopback = None

        default_out_idx = wasapi.get("defaultOutputDevice", -1)
        default_out_name = ""
        if default_out_idx >= 0:
            default_out_name = pa.get_device_info_by_index(default_out_idx).get("name", "")

        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info.get("hostApi") != wasapi_idx:
                continue
            if info.get("isLoopbackDevice"):
                entry = {
                    "index": i,
                    "name": info["name"],
                    "channels": int(info["maxInputChannels"]),
                    "sample_rate": int(info["defaultSampleRate"]),
                }
                loopbacks.append(entry)
                if default_loopback is None and default_out_name and default_out_name in info["name"]:
                    default_loopback = i
            elif int(info.get("maxInputChannels", 0)) > 0:
                entry = {
                    "index": i,
                    "name": info["name"],
                    "channels": int(info["maxInputChannels"]),
                    "sample_rate": int(info["defaultSampleRate"]),
                }
                mics.append(entry)
                if i == default_in_idx:
                    default_mic = i

        if default_loopback is None and loopbacks:
            default_loopback = loopbacks[0]["index"]
        if default_mic is None and mics:
            default_mic = mics[0]["index"]
    except Exception as exc:
        return {"available": False, "error": str(exc), "microphones": [], "loopbacks": []}
    finally:
        pa.terminate()

    return {
        "available": True,
        "microphones": mics,
        "loopbacks": loopbacks,
        "default_mic": default_mic,
        "default_loopback": default_loopback,
    }


def _decode_chunk_to_mono_float32(pcm_bytes: bytes, channels: int, is_float32: bool) -> np.ndarray:
    if is_float32:
        arr = np.frombuffer(pcm_bytes, dtype=np.float32)
    else:
        arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        usable = (len(arr) // channels) * channels
        arr = arr[:usable].reshape(-1, channels).mean(axis=1)
    return np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=False)


def _resample_poly_16k(mono: np.ndarray, src_rate: int, target_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == target_rate or len(mono) == 0:
        return mono.astype(np.float32, copy=False)
    g = math.gcd(int(src_rate), int(target_rate))
    up = int(target_rate) // g
    down = int(src_rate) // g
    # Keep polyphase factors compact for unusual sample rates
    if up <= 320 and down <= 320:
        return resample_poly(mono, up, down).astype(np.float32)
    new_len = max(1, int(round(len(mono) * target_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, len(mono), endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    return np.interp(x_new, x_old, mono).astype(np.float32)


def _render_timeline(
    raw_chunks: list[tuple[float, bytes]],
    *,
    channels: int,
    src_rate: int,
    is_float32: bool,
    total_samples: int,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Place wall-clock timestamped packets onto an exact 16kHz mono float32 timeline.

    Resamples contiguous segments as whole runs using polyphase anti-aliasing FIR filters
    to avoid chunk-edge clicks and preserve quiet system-audio fidelity.
    """
    out = np.zeros(max(1, total_samples), dtype=np.float32)
    if not raw_chunks:
        return out

    # Group packets into contiguous runs before polyphase resampling (eliminates per-packet filter edge artifacts)
    runs: list[tuple[float, list[np.ndarray]]] = []
    jitter_tol_sec = 0.14
    run_start_sec = 0.0
    run_dur_sec = 0.0

    for arrive_offset_sec, pcm_bytes in raw_chunks:
        mono_src = _decode_chunk_to_mono_float32(pcm_bytes, channels, is_float32)
        if len(mono_src) == 0:
            continue
        pkt_dur = len(mono_src) / float(src_rate)
        est_start = max(0.0, arrive_offset_sec - pkt_dur)
        if runs and abs(est_start - (run_start_sec + run_dur_sec)) <= jitter_tol_sec:
            runs[-1][1].append(mono_src)
            run_dur_sec += pkt_dur
        else:
            run_start_sec = est_start
            run_dur_sec = pkt_dur
            runs.append((est_start, [mono_src]))

    cursor = 0
    for start_sec, parts in runs:
        combined_src = np.concatenate(parts)
        data_16k = _resample_poly_16k(combined_src, src_rate, sample_rate)
        n = len(data_16k)
        if n == 0:
            continue
        pos = max(cursor, int(round(start_sec * sample_rate)))
        end = pos + n
        if end > len(out):
            out = np.pad(out, (0, end - len(out)))
        out[pos:end] = data_16k
        cursor = end
    return out


def process_system_track(
    track: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    target_p98: float = 0.28,
    max_gain: float = 160.0,
) -> np.ndarray:
    """Auto-gain normalize digital WASAPI system loopback audio.

    Windows WASAPI Loopback captures post-volume audio (Windows Master Volume x App Volume).
    Because digital loopback has practically zero analog noise floor, normalizing active frames
    in 32-bit float restores quiet browser/meeting playback (even at -50 dBFS) to crisp speech level.
    """
    if len(track) == 0:
        return track
    x = track.astype(np.float32, copy=True)
    x -= float(np.mean(x))

    # Measure active energy on 50ms frames to ignore long silent gaps
    frame = max(1, int(0.05 * sample_rate))
    n_frames = len(x) // frame
    if n_frames == 0:
        return x
    framed = x[: n_frames * frame].reshape(n_frames, frame)
    frame_rms = np.sqrt(np.mean(np.square(framed), axis=1))
    # Digital loopback noise floor is near 0; active audio threshold is -80 dBFS (1e-4)
    active = frame_rms[frame_rms > 1e-4]
    if len(active) == 0:
        return x

    # Use active samples' 98th percentile absolute amplitude for stable loudness targeting
    active_mask = np.repeat(frame_rms > 1e-4, frame)
    active_samples = np.abs(x[: len(active_mask)][active_mask])
    ref_level = float(np.percentile(active_samples, 98))
    if ref_level < 1e-4:
        return x

    gain = min(max_gain, target_p98 / ref_level)
    if gain > 1.05 or gain < 0.85:
        x = x * gain
    # Gentle soft-knee limiting prevents harsh clipping on sudden peaks
    return (np.tanh(x * 1.1) / np.tanh(1.1)).astype(np.float32)


def process_mic_track(
    track: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    target_p98: float = 0.25,
    max_gain: float = 12.0,
) -> np.ndarray:
    """Clean laptop microphone track: 85Hz high-pass filter + adaptive soft noise gate + speech AGC.

    Prevents idle laptop fan hum / room noise from drowning out system loopback audio when the
    user isn't actively speaking into the microphone.
    """
    if len(track) == 0:
        return track
    x = track.astype(np.float32, copy=True)
    x -= float(np.mean(x))

    # 1. Remove sub-bass DC drift and laptop fan rumble (< 85 Hz)
    if len(x) > 64:
        sos = butter(4, 85.0, btype="highpass", fs=sample_rate, output="sos")
        x = sosfilt(sos, x).astype(np.float32)

    # 2. Frame RMS envelope (20ms frames)
    frame = max(1, int(0.02 * sample_rate))
    n_frames = len(x) // frame
    if n_frames < 5:
        return x
    framed = x[: n_frames * frame].reshape(n_frames, frame)
    frame_rms = np.sqrt(np.mean(np.square(framed), axis=1))

    # Estimate continuous ambient floor from quietest 25% of frames
    noise_floor = float(np.percentile(frame_rms, 25))
    peak_rms = float(np.percentile(frame_rms, 99))

    # If the microphone captured ONLY steady room hum (no speech bursts >= 2.6x above floor), attenuate heavily
    speech_threshold = max(0.008, noise_floor * 2.6)
    has_speech = peak_rms >= speech_threshold and peak_rms >= 0.012

    if not has_speech:
        # Quiet ambient hum only — attenuate by -26 dB so it never masks system audio
        return (x * 0.05).astype(np.float32)

    # 3. Smooth soft noise gate with hangover (40ms attack / 260ms release)
    gate_frames = np.where(frame_rms >= speech_threshold, 1.0, 0.08).astype(np.float32)
    # Hangover: keep gate open for ~240ms (12 frames) after speech drops
    hang = 12
    smoothed = np.empty_like(gate_frames)
    open_countdown = 0
    cur = 0.08
    for i in range(len(gate_frames)):
        if gate_frames[i] >= 1.0:
            open_countdown = hang
            target = 1.0
        elif open_countdown > 0:
            open_countdown -= 1
            target = 1.0
        else:
            target = 0.08
        alpha = 0.55 if target > cur else 0.15
        cur = cur + alpha * (target - cur)
        smoothed[i] = cur

    env = np.repeat(smoothed, frame)
    if len(env) < len(x):
        env = np.pad(env, (0, len(x) - len(env)), mode="edge")
    x = x * env

    # 4. Normalize active speech frames to match system audio loudness
    active_mask = np.repeat(frame_rms >= speech_threshold, frame)
    active_samples = np.abs(x[: len(active_mask)][active_mask])
    if len(active_samples) > 0:
        ref_level = float(np.percentile(active_samples, 98))
        if ref_level > 1e-4:
            gain = min(max_gain, target_p98 / ref_level)
            if gain > 1.05 or gain < 0.85:
                x = x * gain

    return (np.tanh(x * 1.1) / np.tanh(1.1)).astype(np.float32)


def mix_meeting_tracks(
    sys_track: np.ndarray | None,
    mic_track: np.ndarray | None,
    *,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Process and mix system output + microphone tracks into balanced 16kHz speech audio."""
    has_sys = sys_track is not None and len(sys_track) > 0
    has_mic = mic_track is not None and len(mic_track) > 0
    if not has_sys and not has_mic:
        return np.zeros(1, dtype=np.float32)

    proc_sys = process_system_track(sys_track, sample_rate=sample_rate) if has_sys else None  # type: ignore[arg-type]
    proc_mic = process_mic_track(mic_track, sample_rate=sample_rate) if has_mic else None  # type: ignore[arg-type]

    if proc_sys is not None and proc_mic is not None:
        final_len = max(len(proc_sys), len(proc_mic))
        if len(proc_sys) < final_len:
            proc_sys = np.pad(proc_sys, (0, final_len - len(proc_sys)))
        if len(proc_mic) < final_len:
            proc_mic = np.pad(proc_mic, (0, final_len - len(proc_mic)))
        mixed = np.tanh((proc_sys * 0.95 + proc_mic * 0.90) * 1.08) / np.tanh(1.08)
        return np.clip(mixed, -1.0, 1.0).astype(np.float32)

    single = proc_sys if proc_sys is not None else proc_mic
    assert single is not None
    return np.clip(single, -1.0, 1.0).astype(np.float32)


def _rms_to_meter(rms: float) -> float:
    """Convert linear RMS into a perceptually useful 0..1 VU meter (-72 dBFS .. -6 dBFS)."""
    if rms <= 1e-6:
        return 0.0
    db = 20.0 * math.log10(rms)
    return max(0.0, min(1.0, (db + 72.0) / 66.0))


class MeetingRecorder:
    """Lock-free callback Windows WASAPI recorder supporting System Output + Microphone simultaneously."""

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._active = False
        self._stopping = threading.Event()
        self._pa: Any = None
        self._streams: list[Any] = []
        self._output_path: Path | None = None
        self._started_at: float = 0.0
        self._mode: str = "system_and_mic"
        self._mic_chunks: deque[tuple[float, bytes]] = deque()
        self._sys_chunks: deque[tuple[float, bytes]] = deque()
        self._mic_meta: tuple[int, int, bool] = (1, SAMPLE_RATE, True)
        self._sys_meta: tuple[int, int, bool] = (2, 48000, True)
        self._mic_level: float = 0.0
        self._sys_level: float = 0.0
        self._mic_last_ts: float = 0.0
        self._sys_last_ts: float = 0.0
        self._error: str = ""
        self._title: str = ""

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        active = self._active
        elapsed = (now - self._started_at) if active else 0.0
        mic_lvl = self._mic_level if (active and (now - self._mic_last_ts) < 0.35) else 0.0
        sys_lvl = self._sys_level if (active and (now - self._sys_last_ts) < 0.35) else 0.0
        return {
            "active": active,
            "mode": self._mode,
            "title": self._title,
            "elapsed_sec": round(elapsed, 1),
            "mic_level": round(mic_lvl, 3),
            "sys_level": round(sys_lvl, 3),
            "error": self._error,
        }

    def start(
        self,
        *,
        mode: str = "system_and_mic",
        mic_index: int | None = None,
        loopback_index: int | None = None,
        title: str = "",
    ) -> dict[str, Any]:
        import pyaudiowpatch as pyaudio

        with self._state_lock:
            if self._active:
                raise RuntimeError("A recording session is already in progress.")

            devices = list_audio_devices()
            if not devices.get("available"):
                raise RuntimeError(f"Windows audio capture unavailable: {devices.get('error')}")

            use_sys = mode in ("system_and_mic", "system_only")
            use_mic = mode in ("system_and_mic", "mic_only")

            sys_idx = loopback_index if loopback_index is not None else devices.get("default_loopback")
            m_idx = mic_index if mic_index is not None else devices.get("default_mic")

            if use_sys and sys_idx is None:
                raise RuntimeError("No WASAPI system audio loopback device found.")
            if use_mic and m_idx is None:
                raise RuntimeError("No microphone input device found.")

            AUDIO_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            self._output_path = AUDIO_DIR / f"recording_{stamp}_{uuid.uuid4().hex[:6]}.wav"
            self._mode = mode
            self._title = title or f"Meeting Recording {time.strftime('%Y-%m-%d %H:%M')}"
            self._mic_chunks = deque()
            self._sys_chunks = deque()
            self._mic_level = 0.0
            self._sys_level = 0.0
            self._mic_last_ts = 0.0
            self._sys_last_ts = 0.0
            self._error = ""
            self._stopping.clear()
            self._started_at = time.monotonic()

            pa = pyaudio.PyAudio()
            streams: list[Any] = []
            try:
                if use_sys and sys_idx is not None:
                    st, ch, rate, is_f32 = self._open_callback_stream(pa, sys_idx, "sys")
                    self._sys_meta = (ch, rate, is_f32)
                    streams.append(st)
                if use_mic and m_idx is not None:
                    st, ch, rate, is_f32 = self._open_callback_stream(pa, m_idx, "mic")
                    self._mic_meta = (ch, rate, is_f32)
                    streams.append(st)
            except Exception:
                for st in streams:
                    try:
                        st.stop_stream()
                        st.close()
                    except Exception:
                        pass
                pa.terminate()
                raise

            self._pa = pa
            self._streams = streams
            self._active = True

        # Start streams outside state_lock (callbacks are lock-free)
        for st in streams:
            st.start_stream()

        return self.status()

    def _open_callback_stream(self, pa: Any, device_index: int, channel_kind: str) -> tuple[Any, int, int, bool]:
        import pyaudiowpatch as pyaudio

        info = pa.get_device_info_by_index(device_index)
        channels = max(1, min(2, int(info.get("maxInputChannels", 1))))
        rate = int(info.get("defaultSampleRate", 48000))
        frames_per_buf = max(512, int(rate * 0.05))
        target_deque = self._sys_chunks if channel_kind == "sys" else self._mic_chunks

        # Prefer native 32-bit float (WASAPI shared-mode native format) for full dynamic range on quiet audio
        for fmt, is_f32 in ((pyaudio.paFloat32, True), (pyaudio.paInt16, False)):
            def _make_cb(use_float: bool):
                def _callback(in_data: bytes, _frame_count: int, _time_info: Any, _status_flags: int):
                    if self._stopping.is_set():
                        return (None, pyaudio.paComplete)
                    if in_data:
                        now = time.monotonic()
                        offset = max(0.0, now - self._started_at)
                        target_deque.append((offset, in_data))
                        if use_float:
                            samples = np.frombuffer(in_data, dtype=np.float32)
                            rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0
                        else:
                            samples = np.frombuffer(in_data, dtype=np.int16)
                            rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0 if len(samples) else 0.0
                        level = _rms_to_meter(rms)
                        if channel_kind == "sys":
                            self._sys_level = level
                            self._sys_last_ts = now
                        else:
                            self._mic_level = level
                            self._mic_last_ts = now
                    return (None, pyaudio.paContinue)

                return _callback

            try:
                stream = pa.open(
                    format=fmt,
                    channels=channels,
                    rate=rate,
                    input=True,
                    input_device_index=device_index,
                    frames_per_buffer=frames_per_buf,
                    stream_callback=_make_cb(is_f32),
                    start=False,
                )
                return stream, channels, rate, is_f32
            except Exception:
                if not is_f32:
                    raise
        raise RuntimeError(f"Failed to open WASAPI audio stream for device {device_index}")

    def stop(self) -> dict[str, Any]:
        with self._state_lock:
            if not self._active:
                raise RuntimeError("No active recording to stop.")
            self._stopping.set()
            self._active = False
            elapsed = max(0.2, time.monotonic() - self._started_at)
            streams = list(self._streams)
            pa = self._pa
            out_path = self._output_path
            title = self._title
            sys_meta = self._sys_meta
            mic_meta = self._mic_meta
            self._streams = []
            self._pa = None

        for st in streams:
            try:
                st.stop_stream()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass

        self._mic_level = 0.0
        self._sys_level = 0.0
        sys_chunks = list(self._sys_chunks)
        mic_chunks = list(self._mic_chunks)
        self._sys_chunks.clear()
        self._mic_chunks.clear()

        if not sys_chunks and not mic_chunks:
            raise RuntimeError(
                "No audio packets were captured. Check that your microphone or audio output device is active."
            )

        total_samples = max(int(round(elapsed * SAMPLE_RATE)), 1)
        sys_track = (
            _render_timeline(
                sys_chunks,
                channels=sys_meta[0],
                src_rate=sys_meta[1],
                is_float32=sys_meta[2],
                total_samples=total_samples,
            )
            if sys_chunks
            else None
        )
        mic_track = (
            _render_timeline(
                mic_chunks,
                channels=mic_meta[0],
                src_rate=mic_meta[1],
                is_float32=mic_meta[2],
                total_samples=total_samples,
            )
            if mic_chunks
            else None
        )

        mixed = mix_meeting_tracks(sys_track, mic_track, sample_rate=SAMPLE_RATE)

        assert out_path is not None
        pcm16 = (np.clip(mixed, -1.0, 1.0) * 32767.0).astype(np.int16)
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm16.tobytes())

        duration = round(len(mixed) / SAMPLE_RATE, 2)
        return {
            "audio_path": str(out_path),
            "filename": out_path.name,
            "title": title,
            "duration_sec": duration,
        }
