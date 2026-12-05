from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH, DEFAULT_SETTINGS


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_filename TEXT NOT NULL,
    audio_path TEXT NOT NULL,
    normalized_wav_path TEXT DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0,
    language TEXT NOT NULL DEFAULT 'Auto',
    detected_language TEXT DEFAULT '',
    asr_model TEXT NOT NULL DEFAULT 'Qwen3-ASR-1.7B',
    chunk_seconds INTEGER NOT NULL DEFAULT 90,
    diarization_enabled INTEGER NOT NULL DEFAULT 1,
    diarization_num_speakers INTEGER NOT NULL DEFAULT 0,
    speaker_count INTEGER NOT NULL DEFAULT 0,
    speaker_map_json TEXT NOT NULL DEFAULT '{}',
    waveform_json TEXT NOT NULL DEFAULT '[]',
    progress_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS utterances (
    id TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    speaker_id TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    words_json TEXT NOT NULL DEFAULT '[]',
    FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_utterances_meeting_idx ON utterances(meeting_id, idx);

CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL,
    provider_id TEXT DEFAULT '',
    provider_name TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL,
    template_id TEXT NOT NULL DEFAULT 'comprehensive',
    custom_prompt TEXT DEFAULT '',
    output_language TEXT NOT NULL DEFAULT 'Auto',
    mode TEXT NOT NULL DEFAULT 'single_pass',
    content_md TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_summaries_meeting ON summaries(meeting_id, created_at DESC);

CREATE TABLE IF NOT EXISTS qa_messages (
    id TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    model_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_qa_meeting ON qa_messages(meeting_id, created_at ASC);

CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    preset_id TEXT NOT NULL DEFAULT 'custom',
    protocol TEXT NOT NULL DEFAULT 'openai_compat',
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    extra_headers_json TEXT NOT NULL DEFAULT '{}',
    models_json TEXT NOT NULL DEFAULT '[]',
    selected_model TEXT NOT NULL DEFAULT '',
    models_updated_at TEXT DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Mark any leftover 'processing' meetings from a prior hard crash as interrupted
            conn.execute(
                """
                UPDATE meetings
                SET status = 'interrupted',
                    error_message = COALESCE(NULLIF(error_message, ''), 'Interrupted when app closed — click Resume to continue from checkpoint.')
                WHERE status IN ('processing', 'queued')
                """
            )

    # ---------- Settings ----------
    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with self.connect() as conn:
            for row in conn.execute("SELECT key, value_json FROM settings"):
                try:
                    result[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    pass
        return result

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as conn:
            for key, value in patch.items():
                conn.execute(
                    """
                    INSERT INTO settings (key, value_json) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                    """,
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        return self.get_settings()

    # ---------- Meetings ----------
    def _row_to_meeting(self, row: sqlite3.Row, include_waveform: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["diarization_enabled"] = bool(d["diarization_enabled"])
        d["speaker_map"] = json.loads(d.pop("speaker_map_json") or "{}")
        d["progress"] = json.loads(d.pop("progress_json") or "{}")
        raw_wf = d.pop("waveform_json") or "[]"
        if include_waveform:
            d["waveform"] = json.loads(raw_wf)
        return d

    def create_meeting(
        self,
        *,
        title: str,
        source_filename: str,
        audio_path: str,
        language: str = "Auto",
        asr_model: str = "Qwen3-ASR-1.7B",
        chunk_seconds: int = 90,
        diarization_enabled: bool = True,
        diarization_num_speakers: int = 0,
        status: str = "queued",
    ) -> dict[str, Any]:
        meeting_id = uuid.uuid4().hex[:12]
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO meetings (
                    id, title, created_at, updated_at, status, source_filename,
                    audio_path, language, asr_model, chunk_seconds,
                    diarization_enabled, diarization_num_speakers
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meeting_id,
                    title,
                    now,
                    now,
                    status,
                    source_filename,
                    audio_path,
                    language,
                    asr_model,
                    chunk_seconds,
                    1 if diarization_enabled else 0,
                    diarization_num_speakers,
                ),
            )
        return self.get_meeting(meeting_id, include_details=True)  # type: ignore[return-value]

    def list_meetings(self, query: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT DISTINCT m.*,
                        (SELECT COUNT(*) FROM summaries s WHERE s.meeting_id = m.id) AS summary_count,
                        (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS utterance_count
                    FROM meetings m
                    LEFT JOIN utterances u ON u.meeting_id = m.id
                    WHERE m.title LIKE ? OR m.source_filename LIKE ? OR u.text LIKE ?
                    ORDER BY m.created_at DESC
                    """,
                    (like, like, like),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT m.*,
                        (SELECT COUNT(*) FROM summaries s WHERE s.meeting_id = m.id) AS summary_count,
                        (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS utterance_count
                    FROM meetings m
                    ORDER BY m.created_at DESC
                    """
                ).fetchall()
        return [self._row_to_meeting(r, include_waveform=False) for r in rows]

    def get_meeting(self, meeting_id: str, include_details: bool = True) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
            if not row:
                return None
            meeting = self._row_to_meeting(row, include_waveform=include_details)
            if include_details:
                u_rows = conn.execute(
                    "SELECT * FROM utterances WHERE meeting_id = ? ORDER BY idx ASC",
                    (meeting_id,),
                ).fetchall()
                meeting["utterances"] = [
                    {
                        "id": u["id"],
                        "idx": u["idx"],
                        "start_sec": u["start_sec"],
                        "end_sec": u["end_sec"],
                        "speaker_id": u["speaker_id"],
                        "text": u["text"],
                        "words": json.loads(u["words_json"] or "[]"),
                    }
                    for u in u_rows
                ]
                s_rows = conn.execute(
                    "SELECT * FROM summaries WHERE meeting_id = ? ORDER BY created_at DESC",
                    (meeting_id,),
                ).fetchall()
                meeting["summaries"] = [dict(s) for s in s_rows]
                q_rows = conn.execute(
                    "SELECT * FROM qa_messages WHERE meeting_id = ? ORDER BY created_at ASC",
                    (meeting_id,),
                ).fetchall()
                meeting["qa_messages"] = [dict(q) for q in q_rows]
            return meeting

    def update_meeting(self, meeting_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title",
            "status",
            "normalized_wav_path",
            "duration_sec",
            "language",
            "detected_language",
            "asr_model",
            "chunk_seconds",
            "diarization_enabled",
            "diarization_num_speakers",
            "speaker_count",
            "speaker_map",
            "waveform",
            "progress",
            "error_message",
        }
        columns: list[str] = []
        values: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "speaker_map":
                columns.append("speaker_map_json = ?")
                values.append(json.dumps(v, ensure_ascii=False))
            elif k == "waveform":
                columns.append("waveform_json = ?")
                values.append(json.dumps(v))
            elif k == "progress":
                columns.append("progress_json = ?")
                values.append(json.dumps(v, ensure_ascii=False))
            elif k == "diarization_enabled":
                columns.append("diarization_enabled = ?")
                values.append(1 if v else 0)
            else:
                columns.append(f"{k} = ?")
                values.append(v)
        if not columns:
            return self.get_meeting(meeting_id, include_details=False)
        columns.append("updated_at = ?")
        values.append(_utc_now())
        values.append(meeting_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE meetings SET {', '.join(columns)} WHERE id = ?", values)
        return self.get_meeting(meeting_id, include_details=False)

    def delete_meeting(self, meeting_id: str) -> dict[str, Any] | None:
        meeting = self.get_meeting(meeting_id, include_details=False)
        if not meeting:
            return None
        with self.connect() as conn:
            conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        return meeting

    # ---------- Utterances ----------
    def replace_utterances(self, meeting_id: str, utterances: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM utterances WHERE meeting_id = ?", (meeting_id,))
            conn.executemany(
                """
                INSERT INTO utterances (id, meeting_id, idx, start_sec, end_sec, speaker_id, text, words_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        u.get("id") or uuid.uuid4().hex[:12],
                        meeting_id,
                        idx,
                        float(u["start_sec"]),
                        float(u["end_sec"]),
                        str(u.get("speaker_id") or ""),
                        str(u["text"]),
                        json.dumps(u.get("words") or [], ensure_ascii=False),
                    )
                    for idx, u in enumerate(utterances)
                ],
            )

    def update_utterance(
        self, meeting_id: str, utterance_id: str, *, text: str | None = None, speaker_id: str | None = None
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        if text is not None:
            sets.append("text = ?")
            vals.append(text)
        if speaker_id is not None:
            sets.append("speaker_id = ?")
            vals.append(speaker_id)
        if not sets:
            return None
        vals.extend([utterance_id, meeting_id])
        with self.connect() as conn:
            conn.execute(
                f"UPDATE utterances SET {', '.join(sets)} WHERE id = ? AND meeting_id = ?",
                vals,
            )
            row = conn.execute(
                "SELECT * FROM utterances WHERE id = ? AND meeting_id = ?",
                (utterance_id, meeting_id),
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "idx": row["idx"],
                "start_sec": row["start_sec"],
                "end_sec": row["end_sec"],
                "speaker_id": row["speaker_id"],
                "text": row["text"],
                "words": json.loads(row["words_json"] or "[]"),
            }

    def merge_speakers(
        self, meeting_id: str, source_speaker_id: str, target_speaker_id: str
    ) -> dict[str, Any] | None:
        """Merge source_speaker_id into target_speaker_id across all utterances and speaker_map."""
        meeting = self.get_meeting(meeting_id, include_details=False)
        if not meeting:
            return None
        src = (source_speaker_id or "").strip()
        dst = (target_speaker_id or "").strip()
        if not src or not dst or src == dst:
            return self.get_meeting(meeting_id, include_details=True)

        speaker_map = dict(meeting.get("speaker_map") or {})
        if dst not in speaker_map:
            speaker_map[dst] = dst
        speaker_map.pop(src, None)

        with self.connect() as conn:
            conn.execute(
                "UPDATE utterances SET speaker_id = ? WHERE meeting_id = ? AND speaker_id = ?",
                (dst, meeting_id, src),
            )
            remaining = [
                r["speaker_id"]
                for r in conn.execute(
                    "SELECT DISTINCT speaker_id FROM utterances WHERE meeting_id = ? AND speaker_id != ''",
                    (meeting_id,),
                ).fetchall()
            ]
            # Keep speaker_map aligned with speakers present in utterances
            cleaned_map = {sid: speaker_map.get(sid, sid) for sid in speaker_map if sid in remaining}
            for sid in remaining:
                if sid not in cleaned_map:
                    cleaned_map[sid] = speaker_map.get(sid, sid)
            conn.execute(
                "UPDATE meetings SET speaker_map_json = ?, speaker_count = ?, updated_at = ? WHERE id = ?",
                (json.dumps(cleaned_map, ensure_ascii=False), len(cleaned_map), _utc_now(), meeting_id),
            )
        return self.get_meeting(meeting_id, include_details=True)

    def rename_and_consolidate_speakers(
        self, meeting_id: str, proposed_map: dict[str, str]
    ) -> dict[str, Any] | None:
        """Rename speakers and automatically merge any two speaker IDs assigned the exact same display name."""
        meeting = self.get_meeting(meeting_id, include_details=False)
        if not meeting:
            return None

        # Group speaker IDs sharing identical trimmed display names -> merge duplicates into the first ID
        name_to_primary: dict[str, str] = {}
        remap: dict[str, str] = {}
        final_map: dict[str, str] = {}
        for sid, raw_label in proposed_map.items():
            label = (raw_label or "").strip() or sid
            key = label.lower()
            if key in name_to_primary:
                remap[sid] = name_to_primary[key]
            else:
                name_to_primary[key] = sid
                final_map[sid] = label

        with self.connect() as conn:
            for src_sid, dst_sid in remap.items():
                conn.execute(
                    "UPDATE utterances SET speaker_id = ? WHERE meeting_id = ? AND speaker_id = ?",
                    (dst_sid, meeting_id, src_sid),
                )
            conn.execute(
                "UPDATE meetings SET speaker_map_json = ?, speaker_count = ?, updated_at = ? WHERE id = ?",
                (json.dumps(final_map, ensure_ascii=False), len(final_map), _utc_now(), meeting_id),
            )
        return self.get_meeting(meeting_id, include_details=True)

    # ---------- Summaries ----------
    def create_summary(
        self,
        *,
        meeting_id: str,
        provider_id: str,
        provider_name: str,
        model_id: str,
        template_id: str,
        custom_prompt: str,
        output_language: str,
        mode: str,
        content_md: str,
    ) -> dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO summaries (
                    id, meeting_id, provider_id, provider_name, model_id,
                    template_id, custom_prompt, output_language, mode, content_md, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    meeting_id,
                    provider_id,
                    provider_name,
                    model_id,
                    template_id,
                    custom_prompt,
                    output_language,
                    mode,
                    content_md,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM summaries WHERE id = ?", (sid,)).fetchone()
        return dict(row)

    def delete_summary(self, meeting_id: str, summary_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM summaries WHERE id = ? AND meeting_id = ?", (summary_id, meeting_id))

    # ---------- Q&A ----------
    def add_qa_message(self, meeting_id: str, role: str, content: str, model_id: str = "") -> dict[str, Any]:
        qid = uuid.uuid4().hex[:12]
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO qa_messages (id, meeting_id, role, content, model_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (qid, meeting_id, role, content, model_id, now),
            )
            row = conn.execute("SELECT * FROM qa_messages WHERE id = ?", (qid,)).fetchone()
        return dict(row)

    def clear_qa_messages(self, meeting_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM qa_messages WHERE meeting_id = ?", (meeting_id,))

    # ---------- Providers ----------
    def _row_to_provider(self, row: sqlite3.Row, mask_key: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["is_default"] = bool(d["is_default"])
        d["extra_headers"] = json.loads(d.pop("extra_headers_json") or "{}")
        d["models"] = json.loads(d.pop("models_json") or "[]")
        raw_key = d["api_key"] or ""
        d["has_api_key"] = bool(raw_key)
        if mask_key:
            if len(raw_key) > 10:
                d["api_key_masked"] = f"{raw_key[:4]}••••{raw_key[-4:]}"
            elif raw_key:
                d["api_key_masked"] = "••••••••"
            else:
                d["api_key_masked"] = ""
            d.pop("api_key", None)
        return d

    def list_providers(self, mask_key: bool = True) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM providers ORDER BY is_default DESC, created_at ASC"
            ).fetchall()
        return [self._row_to_provider(r, mask_key=mask_key) for r in rows]

    def get_provider(self, provider_id: str, mask_key: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        return self._row_to_provider(row, mask_key=mask_key) if row else None

    def upsert_provider(
        self,
        *,
        provider_id: str | None = None,
        name: str,
        preset_id: str = "custom",
        protocol: str = "openai_compat",
        base_url: str,
        api_key: str | None = None,
        extra_headers: dict[str, str] | None = None,
        models: list[dict[str, Any]] | None = None,
        selected_model: str | None = None,
        is_default: bool | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self.connect() as conn:
            existing = None
            if provider_id:
                existing = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()

            if is_default:
                conn.execute("UPDATE providers SET is_default = 0")

            if existing:
                final_key = existing["api_key"] if api_key is None else api_key
                final_headers = (
                    existing["extra_headers_json"]
                    if extra_headers is None
                    else json.dumps(extra_headers, ensure_ascii=False)
                )
                final_models = (
                    existing["models_json"]
                    if models is None
                    else json.dumps(models, ensure_ascii=False)
                )
                final_selected = existing["selected_model"] if selected_model is None else selected_model
                final_default = existing["is_default"] if is_default is None else (1 if is_default else 0)
                models_updated_at = now if models is not None else existing["models_updated_at"]
                conn.execute(
                    """
                    UPDATE providers
                    SET name = ?, preset_id = ?, protocol = ?, base_url = ?,
                        api_key = ?, extra_headers_json = ?, models_json = ?,
                        selected_model = ?, models_updated_at = ?, is_default = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name,
                        preset_id,
                        protocol,
                        base_url.rstrip("/"),
                        final_key,
                        final_headers,
                        final_models,
                        final_selected,
                        models_updated_at,
                        final_default,
                        now,
                        provider_id,
                    ),
                )
                pid = provider_id
            else:
                pid = uuid.uuid4().hex[:12]
                count = conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
                final_default = 1 if (is_default or count == 0) else 0
                conn.execute(
                    """
                    INSERT INTO providers (
                        id, name, preset_id, protocol, base_url, api_key,
                        extra_headers_json, models_json, selected_model,
                        models_updated_at, is_default, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        name,
                        preset_id,
                        protocol,
                        base_url.rstrip("/"),
                        api_key or "",
                        json.dumps(extra_headers or {}, ensure_ascii=False),
                        json.dumps(models or [], ensure_ascii=False),
                        selected_model or "",
                        now if models else "",
                        final_default,
                        now,
                        now,
                    ),
                )
        return self.get_provider(pid, mask_key=True)  # type: ignore[return-value]

    def update_provider_models(
        self, provider_id: str, models: list[dict[str, Any]], selected_model: str | None = None
    ) -> dict[str, Any] | None:
        now = _utc_now()
        with self.connect() as conn:
            row = conn.execute("SELECT selected_model FROM providers WHERE id = ?", (provider_id,)).fetchone()
            if not row:
                return None
            final_selected = selected_model
            if final_selected is None:
                current = row["selected_model"]
                ids = {m["id"] for m in models}
                if current and current in ids:
                    final_selected = current
                elif models:
                    final_selected = models[0]["id"]
                else:
                    final_selected = current
            conn.execute(
                """
                UPDATE providers
                SET models_json = ?, selected_model = ?, models_updated_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(models, ensure_ascii=False), final_selected or "", now, now, provider_id),
            )
        return self.get_provider(provider_id, mask_key=True)

    def delete_provider(self, provider_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
            # Ensure one default remains if providers exist
            has_default = conn.execute("SELECT COUNT(*) FROM providers WHERE is_default = 1").fetchone()[0]
            if not has_default:
                first = conn.execute("SELECT id FROM providers ORDER BY created_at ASC LIMIT 1").fetchone()
                if first:
                    conn.execute("UPDATE providers SET is_default = 1 WHERE id = ?", (first["id"],))
