from __future__ import annotations

import threading
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np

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
                if default_out_name and default_out_name in info["name"]:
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


def _resample_to_16k_mono(pcm_bytes: bytes, channels: int, src_rate: int) -> np.ndarray:
    arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        arr = arr.reshape(-1, channels).mean(axis=1)
    if src_rate == SAMPLE_RATE or len(arr) == 0:
        return arr
    new_len = max(1, int(round(len(arr) * SAMPLE_RATE / src_rate)))
    x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def _render_timeline(
    raw_chunks: list[tuple[float, bytes]],
    *,
    channels: int,
    src_rate: int,
    total_samples: int,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Place wall-clock timestamped audio packets onto an exact 16kHz mono timeline.

    Keeps Windows WASAPI Loopback (system output) and Microphone tightly synchronized
    even if one stream pauses during complete silence.
    """
    out = np.zeros(max(1, total_samples), dtype=np.float32)
    cursor = 0
    jitter_tol = int(round(0.12 * sample_rate))

    for arrive_offset_sec, pcm_bytes in raw_chunks:
        data = _resample_to_16k_mono(pcm_bytes, channels, src_rate)
        n = len(data)
        if n == 0:
            continue
        est_start = max(0, int(round(arrive_offset_sec * sample_rate)) - n)
        if cursor > 0 and abs(est_start - cursor) <= jitter_tol:
            pos = cursor
        else:
            pos = max(cursor, est_start)
        end = pos + n
        if end > len(out):
            out = np.pad(out, (0, end - len(out)))
        out[pos:end] = data
        cursor = end
    return out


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
        self._mic_meta: tuple[int, int] = (1, SAMPLE_RATE)
        self._sys_meta: tuple[int, int] = (2, 48000)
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
                    st, ch, rate = self._open_callback_stream(pa, sys_idx, "sys")
                    self._sys_meta = (ch, rate)
                    streams.append(st)
                if use_mic and m_idx is not None:
                    st, ch, rate = self._open_callback_stream(pa, m_idx, "mic")
                    self._mic_meta = (ch, rate)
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

        # Start streams outside state_lock (callbacks are lock-free anyway)
        for st in streams:
            st.start_stream()

        return self.status()

    def _open_callback_stream(self, pa: Any, device_index: int, channel_kind: str) -> tuple[Any, int, int]:
        import pyaudiowpatch as pyaudio

        info = pa.get_device_info_by_index(device_index)
        channels = max(1, min(2, int(info.get("maxInputChannels", 1))))
        rate = int(info.get("defaultSampleRate", 48000))
        frames_per_buf = max(512, int(rate * 0.05))
        target_deque = self._sys_chunks if channel_kind == "sys" else self._mic_chunks

        def _callback(in_data: bytes, _frame_count: int, _time_info: Any, _status_flags: int):
            if self._stopping.is_set():
                return (None, pyaudio.paComplete)
            if in_data:
                now = time.monotonic()
                offset = max(0.0, now - self._started_at)
                target_deque.append((offset, in_data))
                # Lightweight peak/RMS meter without heavy resampling inside callback
                samples = np.frombuffer(in_data, dtype=np.int16)
                if len(samples):
                    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0
                    level = min(1.0, rms * 6.0)
                    if channel_kind == "sys":
                        self._sys_level = level
                        self._sys_last_ts = now
                    else:
                        self._mic_level = level
                        self._mic_last_ts = now
            return (None, pyaudio.paContinue)

        stream = pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=device_index,
            frames_per_buffer=frames_per_buf,
            stream_callback=_callback,
            start=False,
        )
        return stream, channels, rate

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
            _render_timeline(sys_chunks, channels=sys_meta[0], src_rate=sys_meta[1], total_samples=total_samples)
            if sys_chunks
            else np.zeros(total_samples, dtype=np.float32)
        )
        mic_track = (
            _render_timeline(mic_chunks, channels=mic_meta[0], src_rate=mic_meta[1], total_samples=total_samples)
            if mic_chunks
            else np.zeros(total_samples, dtype=np.float32)
        )

        final_len = max(len(sys_track), len(mic_track))
        if len(sys_track) < final_len:
            sys_track = np.pad(sys_track, (0, final_len - len(sys_track)))
        if len(mic_track) < final_len:
            mic_track = np.pad(mic_track, (0, final_len - len(mic_track)))

        if sys_chunks and mic_chunks:
            # Soft-limiter mix preserves both system output and microphone cleanly without clipping
            mixed = np.tanh((sys_track * 0.9 + mic_track * 0.95) * 1.15) / np.tanh(1.15)
        elif sys_chunks:
            mixed = np.clip(sys_track, -1.0, 1.0)
        else:
            mixed = np.clip(mic_track, -1.0, 1.0)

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
