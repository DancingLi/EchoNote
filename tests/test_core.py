from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from backend.chunk_planner import compute_waveform_peaks, find_quiet_midpoint, plan_audio_chunks
from backend.database import Database
from backend.diarizer import (
    SpeakerTurn,
    TimedWord,
    fuse_transcript_with_diarization,
    reattach_punctuation,
)
from backend.exporter import export_json, export_markdown, export_srt, export_txt
from backend.summarizer import _split_lines_into_chapters, format_transcript_lines


class TestChunkPlanner(unittest.TestCase):
    def test_pause_aware_chunking_hits_quiet_valley(self) -> None:
        sr = 16000
        # 240 seconds of loud tone, with a 2-second quiet valley centered at 94s and 188s
        t = np.arange(sr * 240, dtype=np.float32) / sr
        samples = 0.4 * np.sin(2 * np.pi * 440 * t)
        samples[int(93 * sr) : int(95 * sr)] = 0.0
        samples[int(187 * sr) : int(189 * sr)] = 0.0

        chunks = plan_audio_chunks(samples, sample_rate=sr, target_seconds=90.0, search_radius_seconds=15.0)
        self.assertEqual(len(chunks), 3)
        self.assertAlmostEqual(chunks[0].start, 0.0, places=2)
        self.assertTrue(93.0 <= chunks[0].end <= 95.0, f"Expected split in quiet valley 93..95, got {chunks[0].end}")
        self.assertEqual(chunks[1].start, chunks[0].end)
        self.assertTrue(187.0 <= chunks[1].end <= 189.0, f"Expected split in quiet valley 187..189, got {chunks[1].end}")
        self.assertAlmostEqual(chunks[-1].end, 240.0, places=2)
        for c in chunks:
            self.assertLess(c.duration, 285.0)

    def test_oom_quiet_midpoint(self) -> None:
        sr = 16000
        samples = np.full(sr * 60, 0.3, dtype=np.float32)
        samples[int(33 * sr) : int(34 * sr)] = 0.0
        mid = find_quiet_midpoint(samples, sr)
        self.assertTrue(32.8 <= mid <= 34.2, f"Expected quiet midpoint around 33.5, got {mid}")

    def test_waveform_peaks_range(self) -> None:
        samples = np.sin(np.linspace(0, 100, 16000 * 10, dtype=np.float32))
        peaks = compute_waveform_peaks(samples, num_buckets=120)
        self.assertGreater(len(peaks), 20)
        self.assertTrue(all(0.0 <= p <= 1.0 for p in peaks))


class TestPunctuationAndSpeakerFusion(unittest.TestCase):
    def test_reattach_chinese_and_english_punctuation(self) -> None:
        text = "大家好，今天我们讨论一下 Q3 的目标！Really?"
        words = [
            TimedWord("大", 0.0, 0.2),
            TimedWord("家", 0.2, 0.4),
            TimedWord("好", 0.4, 0.6),
            TimedWord("今", 0.8, 1.0),
            TimedWord("天", 1.0, 1.2),
            TimedWord("我", 1.2, 1.4),
            TimedWord("们", 1.4, 1.6),
            TimedWord("讨", 1.6, 1.8),
            TimedWord("论", 1.8, 2.0),
            TimedWord("一", 2.0, 2.2),
            TimedWord("下", 2.2, 2.4),
            TimedWord("Q3", 2.4, 2.8),
            TimedWord("的", 2.8, 3.0),
            TimedWord("目", 3.0, 3.2),
            TimedWord("标", 3.2, 3.4),
            TimedWord("Really", 3.6, 4.0),
        ]
        enriched = reattach_punctuation(text, words)
        self.assertEqual(enriched[2].display_text, "好，")
        self.assertEqual(enriched[14].display_text, "标！")
        self.assertEqual(enriched[15].display_text, "Really?")

    def test_fuse_words_with_diarization_two_speakers(self) -> None:
        chunks = [
            {
                "start": 0.0,
                "end": 10.0,
                "transcription": "你好，我是项目经理。好的，我负责后端开发。",
                "aligned_words": [
                    {"text": "你", "start": 0.2, "end": 0.5},
                    {"text": "好", "start": 0.5, "end": 0.9},
                    {"text": "我", "start": 1.0, "end": 1.3},
                    {"text": "是", "start": 1.3, "end": 1.6},
                    {"text": "项", "start": 1.6, "end": 2.0},
                    {"text": "目", "start": 2.0, "end": 2.3},
                    {"text": "经", "start": 2.3, "end": 2.6},
                    {"text": "理", "start": 2.6, "end": 3.0},
                    {"text": "好", "start": 4.2, "end": 4.6},
                    {"text": "的", "start": 4.6, "end": 5.0},
                    {"text": "我", "start": 5.1, "end": 5.4},
                    {"text": "负", "start": 5.4, "end": 5.8},
                    {"text": "责", "start": 5.8, "end": 6.1},
                    {"text": "后", "start": 6.1, "end": 6.5},
                    {"text": "端", "start": 6.5, "end": 6.9},
                    {"text": "开", "start": 6.9, "end": 7.3},
                    {"text": "发", "start": 7.3, "end": 7.8},
                ],
            }
        ]
        turns = [
            SpeakerTurn(0.0, 3.5, "SPEAKER_01"),
            SpeakerTurn(4.0, 8.2, "SPEAKER_02"),
        ]
        utterances, speaker_map = fuse_transcript_with_diarization(chunks, turns)
        self.assertEqual(len(utterances), 2)
        self.assertEqual(utterances[0]["speaker_id"], "SPEAKER_01")
        self.assertIn("你好，我是项目经理。", utterances[0]["text"])
        self.assertEqual(utterances[1]["speaker_id"], "SPEAKER_02")
        self.assertIn("好的，我负责后端开发。", utterances[1]["text"])
        self.assertEqual(speaker_map, {"SPEAKER_01": "Speaker 1", "SPEAKER_02": "Speaker 2"})


class TestDatabaseAndExports(unittest.TestCase):
    def test_crud_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "test.db")
            m = db.create_meeting(title="Q3 Planning", source_filename="q3.wav", audio_path="q3.wav")
            db.replace_utterances(
                m["id"],
                [
                    {
                        "start_sec": 0.5,
                        "end_sec": 3.2,
                        "speaker_id": "SPEAKER_01",
                        "text": "Let us ship on Friday.",
                        "words": [
                            {"text": "Let", "start": 0.5, "end": 0.8},
                            {"text": "us", "start": 0.8, "end": 1.1},
                            {"text": "ship", "start": 1.2, "end": 1.6},
                            {"text": "on", "start": 1.7, "end": 2.0},
                            {"text": "Friday.", "start": 2.1, "end": 3.2},
                        ],
                    }
                ],
            )
            db.update_meeting(m["id"], status="completed", speaker_map={"SPEAKER_01": "Alice"}, speaker_count=1)
            db.create_summary(
                meeting_id=m["id"],
                provider_id="p1",
                provider_name="OpenAI",
                model_id="gpt-4.1",
                template_id="comprehensive",
                custom_prompt="",
                output_language="English",
                mode="single_pass",
                content_md="## Overview\nShip on Friday [00:00].",
            )
            detail = db.get_meeting(m["id"], include_details=True)
            assert detail is not None
            self.assertIn("[00:00] Alice: Let us ship on Friday.", export_txt(detail))
            self.assertIn("[Alice] Let us ship on Friday.", export_srt(detail))
            self.assertIn("## AI Summary (gpt-4.1)", export_markdown(detail))
            parsed_json = json.loads(export_json(detail))
            self.assertEqual(parsed_json["speaker_map"]["SPEAKER_01"], "Alice")

            # Provider masking check
            p = db.upsert_provider(
                name="Test OpenAI",
                protocol="openai_compat",
                base_url="https://api.openai.com/v1",
                api_key="dummy-test-token-1234567890",
                models=[{"id": "gpt-4.1", "name": "gpt-4.1", "owned_by": "openai"}],
            )
            self.assertNotIn("api_key", p)
            self.assertTrue(p["has_api_key"])
            self.assertIn("••••", p["api_key_masked"])

            # Long transcript chapter splitter
            long_lines = [f"[{i:02d}:00] Speaker 1: " + ("detail " * 80) for i in range(60)]
            chapters = _split_lines_into_chapters(long_lines, max_chars=5000, overlap_lines=2)
            self.assertGreater(len(chapters), 3)


if __name__ == "__main__":
    unittest.main()
