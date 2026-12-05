from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from fastapi.testclient import TestClient

from backend.diarizer import cluster_turn_embeddings
from backend.server import create_app


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / (np.linalg.norm(v) + 1e-8)).astype(np.float32)


class TestGlobalDiarizationAndSpeakerMerge(unittest.TestCase):
    def test_global_clustering_eliminates_ghost_speakers_and_keeps_identity_across_long_meeting(self) -> None:
        rng = np.random.default_rng(123)
        dim = 64
        # Three orthogonal base speaker voiceprints
        base_a = np.zeros(dim, dtype=np.float32)
        base_a[0:20] = 1.0
        base_b = np.zeros(dim, dtype=np.float32)
        base_b[20:40] = 1.0
        base_c = np.zeros(dim, dtype=np.float32)
        base_c[40:60] = 1.0
        bases = [base_a, base_b, base_c]

        spans: list[tuple[float, float]] = []
        embs: list[np.ndarray | None] = []
        expected_speaker_idx: list[int] = []

        t = 0.0
        # 18 reliable turns interleaved across 20 minutes + 4 noisy short replies (< 1.0s)
        pattern = [0, 1, 2, 0, 2, 1, 0, 1, 2, 0, 1, 2, 0, 2, 1, 0, 1, 2]
        for idx, spk in enumerate(pattern):
            dur = 8.0 + (idx % 3) * 4.0
            spans.append((t, t + dur))
            noise = rng.normal(0.0, 0.12, size=dim).astype(np.float32)
            embs.append(_unit(bases[spk] + noise))
            expected_speaker_idx.append(spk)
            t += dur + 1.0

            # Inject very short noisy reply (< 0.8s) or ultra-short token (< 0.3s, None emb)
            if idx in (2, 7, 11, 15):
                if idx % 2 == 0:
                    spans.append((t - 0.5, t - 0.1))  # 0.4s noisy embedding
                    embs.append(_unit(bases[spk] + rng.normal(0.0, 0.45, size=dim).astype(np.float32)))
                else:
                    spans.append((t - 0.4, t - 0.2))  # 0.2s too short for embedding
                    embs.append(None)
                expected_speaker_idx.append(spk)
            t += 50.0  # Simulate spanning a ~20-minute meeting

        labels = cluster_turn_embeddings(spans, embs, num_speakers=0, threshold=0.65)
        self.assertEqual(len(set(labels)), 3, f"Expected exactly 3 speakers, got {set(labels)}")

        # Every single turn of speaker A/B/C across the full 20 minutes maps to the same canonical ID
        id_map: dict[int, str] = {}
        for exp_spk, lbl in zip(expected_speaker_idx, labels):
            if exp_spk not in id_map:
                id_map[exp_spk] = lbl
            self.assertEqual(lbl, id_map[exp_spk])

    def test_fixed_speaker_count_respected(self) -> None:
        rng = np.random.default_rng(7)
        dim = 32
        spans = [(i * 10.0, i * 10.0 + 5.0) for i in range(6)]
        embs = []
        for i in range(6):
            v = np.zeros(dim, dtype=np.float32)
            v[(i % 2) * 16 : (i % 2 + 1) * 16] = 1.0
            embs.append(_unit(v + rng.normal(0.0, 0.1, size=dim).astype(np.float32)))
        labels = cluster_turn_embeddings(spans, embs, num_speakers=2, threshold=0.45)
        self.assertEqual(len(set(labels)), 2)

    def test_merge_speakers_and_identical_name_consolidation_and_rediarize_api(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "test.db"
            wav_path = Path(td) / "clip.wav"
            import soundfile as sf

            sf.write(str(wav_path), np.zeros(16000 * 4, dtype=np.float32), 16000)

            app = create_app(db_path=db_path)
            with TestClient(app) as client:
                db = app.state.db
                m = db.create_meeting(
                    title="Standup Test",
                    source_filename="clip.wav",
                    audio_path=str(wav_path),
                    status="completed",
                )
                mid = m["id"]
                db.update_meeting(
                    mid,
                    normalized_wav_path=str(wav_path),
                    speaker_map={"SPEAKER_01": "Speaker 1", "SPEAKER_02": "Speaker 2", "SPEAKER_03": "Speaker 3"},
                    speaker_count=3,
                )
                db.replace_utterances(
                    mid,
                    [
                        {"start_sec": 0.0, "end_sec": 1.2, "speaker_id": "SPEAKER_01", "text": "Hello team.", "words": []},
                        {"start_sec": 1.4, "end_sec": 2.5, "speaker_id": "SPEAKER_02", "text": "Part one.", "words": []},
                        {"start_sec": 2.6, "end_sec": 3.8, "speaker_id": "SPEAKER_03", "text": "Part two.", "words": []},
                    ],
                )

                # 1) Explicit merge SPEAKER_03 -> SPEAKER_02
                r_merge = client.post(
                    f"/api/meetings/{mid}/speakers/merge",
                    json={"source_speaker_id": "SPEAKER_03", "target_speaker_id": "SPEAKER_02"},
                )
                self.assertEqual(r_merge.status_code, 200)
                body = r_merge.json()
                self.assertEqual(body["speaker_count"], 2)
                self.assertEqual([u["speaker_id"] for u in body["utterances"]], ["SPEAKER_01", "SPEAKER_02", "SPEAKER_02"])

                # 2) Identical-name consolidation via PATCH speaker_map
                r_patch = client.patch(
                    f"/api/meetings/{mid}",
                    json={"speaker_map": {"SPEAKER_01": "Alice", "SPEAKER_02": "Alice"}},
                )
                self.assertEqual(r_patch.status_code, 200)
                body2 = r_patch.json()
                self.assertEqual(body2["speaker_count"], 1)
                self.assertEqual(body2["speaker_map"], {"SPEAKER_01": "Alice"})
                self.assertEqual([u["speaker_id"] for u in body2["utterances"]], ["SPEAKER_01", "SPEAKER_01", "SPEAKER_01"])

                # 3) Fast CPU Re-diarize endpoint (mocked clustering result)
                mocked_utts = [
                    {"start_sec": 0.0, "end_sec": 1.2, "speaker_id": "SPEAKER_01", "text": "Hello team.", "words": []},
                    {"start_sec": 1.4, "end_sec": 3.8, "speaker_id": "SPEAKER_02", "text": "Part one. Part two.", "words": []},
                ]
                mocked_map = {"SPEAKER_01": "Speaker 1", "SPEAKER_02": "Speaker 2"}
                with mock.patch("backend.server.rediarize_existing_utterances", return_value=(mocked_utts, mocked_map)):
                    r_re = client.post(
                        f"/api/meetings/{mid}/rediarize",
                        json={"num_speakers": 2, "threshold": 0.65, "enable_diarization": True},
                    )
                self.assertEqual(r_re.status_code, 200)
                body3 = r_re.json()
                self.assertEqual(body3["speaker_count"], 2)
                self.assertEqual(len(body3["utterances"]), 2)
                self.assertIn("rediarize_elapsed_sec", body3)


if __name__ == "__main__":
    unittest.main()
