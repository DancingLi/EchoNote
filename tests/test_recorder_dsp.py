from __future__ import annotations

import unittest

import numpy as np

from backend.recorder import mix_meeting_tracks, process_mic_track, process_system_track


class TestRecorderDsp(unittest.TestCase):
    def test_quiet_system_audio_survives_loud_idle_mic_hum(self) -> None:
        sr = 16000
        t = np.arange(sr * 4, dtype=np.float32) / sr

        # Simulate quiet Bilibili/Teams loopback at -50 dBFS (0.003 peak, 440Hz voice proxy)
        sys_track = 0.003 * np.sin(2 * np.pi * 440 * t).astype(np.float32)

        # Simulate noisy laptop mic with 12x louder low-freq fan rumble (30Hz) + steady room hiss
        rng = np.random.default_rng(42)
        mic_track = (
            0.03 * np.sin(2 * np.pi * 30 * t) + 0.008 * rng.standard_normal(len(t))
        ).astype(np.float32)

        mixed = mix_meeting_tracks(sys_track, mic_track, sample_rate=sr)
        spec = np.abs(np.fft.rfft(mixed))
        freqs = np.fft.rfftfreq(len(mixed), 1.0 / sr)
        top_freq = float(freqs[np.argmax(spec)])

        # 440Hz system speech must dominate completely after DSP!
        self.assertTrue(435.0 <= top_freq <= 445.0, f"Expected 440Hz dominant, got {top_freq}Hz")
        self.assertGreater(float(np.sqrt(np.mean(mixed**2))), 0.10)

    def test_both_system_and_mic_speech_preserved(self) -> None:
        sr = 16000
        t = np.arange(sr * 4, dtype=np.float32) / sr
        sys_track = np.zeros_like(t)
        mic_track = np.zeros_like(t)

        # Quiet system speech in first 2s (500Hz), normal mic speech in last 2s (900Hz)
        sys_track[: sr * 2] = 0.004 * np.sin(2 * np.pi * 500 * t[: sr * 2])
        mic_track[sr * 2 :] = 0.08 * np.sin(2 * np.pi * 900 * t[sr * 2 :])

        mixed = mix_meeting_tracks(sys_track, mic_track, sample_rate=sr)
        rms_first = float(np.sqrt(np.mean(mixed[: sr * 2] ** 2)))
        rms_second = float(np.sqrt(np.mean(mixed[sr * 2 :] ** 2)))
        self.assertGreater(rms_first, 0.08)
        self.assertGreater(rms_second, 0.08)

    def test_pure_silence_stays_silent(self) -> None:
        zeros = np.zeros(16000 * 2, dtype=np.float32)
        self.assertEqual(float(np.max(np.abs(process_system_track(zeros)))), 0.0)
        self.assertEqual(float(np.max(np.abs(process_mic_track(zeros)))), 0.0)


if __name__ == "__main__":
    unittest.main()
