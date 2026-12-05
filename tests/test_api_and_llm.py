from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from backend.server import create_app


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def do_GET(self) -> None:
        if self.path.endswith("/models"):
            body = json.dumps(
                {
                    "object": "list",
                    "data": [
                        {"id": "gpt-4.1", "owned_by": "openai"},
                        {"id": "o4-mini", "owned_by": "openai"},
                        {"id": "text-embedding-3-large", "owned_by": "openai"},
                    ],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        req = json.loads(raw.decode("utf-8"))
        user_msg = req["messages"][-1]["content"]
        is_map = "Chapter" in user_msg and "Ledger" not in user_msg

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        tokens = (
            ["- Chapter extracted: ", "budget $50k [00:05], ship Friday [00:12]."]
            if is_map
            else [
                "## 1. Executive Overview\n",
                "Team aligned on Q3 release [00:05].\n\n",
                "## 4. Action Items\n",
                "- Alice to ship backend by Friday [00:12].",
            ]
        )
        for tok in tokens:
            chunk = json.dumps({"choices": [{"delta": {"content": tok}}]})
            self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class TestApiAndLlmHub(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mock_server = HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        cls.mock_port = cls.mock_server.server_address[1]
        cls.mock_thread = threading.Thread(target=cls.mock_server.serve_forever, daemon=True)
        cls.mock_thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.mock_server.shutdown()
        cls.mock_server.server_close()

    def test_provider_model_pull_and_streaming_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = create_app(db_path=Path(td) / "api_test.db")
            client = TestClient(app)

            # 1. System status & presets
            st = client.get("/api/system/status")
            self.assertEqual(st.status_code, 200)
            self.assertTrue(st.json()["diarization"]["ready"])

            presets = client.get("/api/providers/presets")
            self.assertEqual(presets.status_code, 200)
            self.assertGreaterEqual(len(presets.json()), 10)

            # 2. Preview models (pull before saving)
            base_url = f"http://127.0.0.1:{self.mock_port}/v1"
            prev = client.post(
                "/api/providers/preview-models",
                json={"protocol": "openai_compat", "base_url": base_url, "api_key": "dummy-preview-key"},
            )
            self.assertEqual(prev.status_code, 200)
            models = prev.json()["models"]
            self.assertEqual(len(models), 3)
            # Non-chat embedding model sorted after chat models
            self.assertEqual(models[-1]["id"], "text-embedding-3-large")

            # 3. Save provider & fetch-models endpoint
            created_p = client.post(
                "/api/providers",
                json={
                    "name": "Mock OpenAI",
                    "preset_id": "openai",
                    "protocol": "openai_compat",
                    "base_url": base_url,
                    "api_key": "dummy-saved-test-token",
                    "is_default": True,
                },
            )
            self.assertEqual(created_p.status_code, 200)
            pid = created_p.json()["id"]
            self.assertNotIn("api_key", created_p.json())

            pulled = client.post(f"/api/providers/{pid}/fetch-models")
            self.assertEqual(pulled.status_code, 200)
            self.assertEqual(pulled.json()["count"], 3)

            # 4. Seed meeting + utterances and test single-pass & Map-Reduce SSE summaries + Q&A
            db = app.state.db
            m = db.create_meeting(
                title="Product Kickoff",
                source_filename="kickoff.wav",
                audio_path="kickoff.wav",
                status="completed",
            )
            db.replace_utterances(
                m["id"],
                [
                    {"start_sec": 5.0, "end_sec": 10.0, "speaker_id": "SPEAKER_01", "text": "Budget is $50k."},
                    {"start_sec": 12.0, "end_sec": 18.0, "speaker_id": "SPEAKER_02", "text": "I will ship Friday."},
                ],
            )
            db.update_meeting(m["id"], duration_sec=20.0, speaker_map={"SPEAKER_01": "Bob", "SPEAKER_02": "Alice"}, speaker_count=2)

            # Single-pass streaming summary
            with client.stream(
                "POST",
                f"/api/meetings/{m['id']}/summarize/stream",
                json={
                    "provider_id": pid,
                    "model_id": "gpt-4.1",
                    "template_id": "comprehensive",
                    "output_language": "English",
                },
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                events = [
                    json.loads(line[5:].strip())
                    for line in resp.iter_lines()
                    if line.startswith("data:")
                ]
            self.assertTrue(any(e.get("type") == "delta" for e in events))
            complete = next(e for e in events if e.get("type") == "complete")
            self.assertEqual(complete["summary"]["mode"], "single_pass")
            self.assertIn("[00:12]", complete["summary"]["content_md"])

            # Map-Reduce forced streaming summary
            with client.stream(
                "POST",
                f"/api/meetings/{m['id']}/summarize/stream",
                json={
                    "provider_id": pid,
                    "model_id": "gpt-4.1",
                    "template_id": "comprehensive",
                    "output_language": "English",
                    "force_map_reduce": True,
                },
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                mr_events = [
                    json.loads(line[5:].strip())
                    for line in resp.iter_lines()
                    if line.startswith("data:")
                ]
            mr_complete = next(e for e in mr_events if e.get("type") == "complete")
            self.assertEqual(mr_complete["summary"]["mode"], "map_reduce")

            # Follow-up Q&A streaming
            with client.stream(
                "POST",
                f"/api/meetings/{m['id']}/qa/stream",
                json={"provider_id": pid, "model_id": "gpt-4.1", "question": "When do we ship?"},
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                qa_events = [
                    json.loads(line[5:].strip())
                    for line in resp.iter_lines()
                    if line.startswith("data:")
                ]
            self.assertTrue(any(e.get("type") == "complete" for e in qa_events))

            # Exports
            for fmt in ("md", "txt", "srt", "json"):
                ex = client.get(f"/api/meetings/{m['id']}/export?fmt={fmt}")
                self.assertEqual(ex.status_code, 200)
                self.assertGreater(len(ex.content), 20)


if __name__ == "__main__":
    unittest.main()
