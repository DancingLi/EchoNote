from __future__ import annotations

import json
from typing import Any

from .summarizer import fmt_timestamp


def _srt_ts(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"


def export_txt(meeting: dict[str, Any]) -> str:
    speaker_map = meeting.get("speaker_map") or {}
    lines: list[str] = []
    for u in meeting.get("utterances") or []:
        ts = fmt_timestamp(float(u["start_sec"]))
        sid = u.get("speaker_id") or ""
        spk = speaker_map.get(sid, sid) if sid else ""
        if spk:
            lines.append(f"[{ts}] {spk}: {u['text']}")
        else:
            lines.append(f"[{ts}] {u['text']}")
    return "\n".join(lines) + ("\n" if lines else "")


def export_srt(meeting: dict[str, Any]) -> str:
    speaker_map = meeting.get("speaker_map") or {}
    blocks: list[str] = []
    counter = 1
    for u in meeting.get("utterances") or []:
        sid = u.get("speaker_id") or ""
        spk = speaker_map.get(sid, sid) if sid else ""
        prefix = f"[{spk}] " if spk else ""
        words = u.get("words") or []
        if not words:
            blocks.append(
                f"{counter}\n{_srt_ts(float(u['start_sec']))} --> {_srt_ts(float(u['end_sec']))}\n{prefix}{u['text']}"
            )
            counter += 1
            continue

        # Split long utterance into readable ~28-char / <=6s captions
        cur: list[dict[str, Any]] = []
        for w in words:
            proposed = _join_caption([*cur, w])
            dur = float(w["end"]) - (float(cur[0]["start"]) if cur else float(w["start"]))
            if cur and (len(proposed) > 28 or dur > 5.5):
                blocks.append(
                    f"{counter}\n{_srt_ts(float(cur[0]['start']))} --> {_srt_ts(float(cur[-1]['end']))}\n{prefix}{_join_caption(cur)}"
                )
                counter += 1
                cur = []
            cur.append(w)
            t = str(w.get("text") or "").rstrip()
            if t and t[-1] in "。！？.!?":
                blocks.append(
                    f"{counter}\n{_srt_ts(float(cur[0]['start']))} --> {_srt_ts(float(cur[-1]['end']))}\n{prefix}{_join_caption(cur)}"
                )
                counter += 1
                cur = []
        if cur:
            blocks.append(
                f"{counter}\n{_srt_ts(float(cur[0]['start']))} --> {_srt_ts(float(cur[-1]['end']))}\n{prefix}{_join_caption(cur)}"
            )
            counter += 1

    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _join_caption(words: list[dict[str, Any]]) -> str:
    out = ""
    for w in words:
        tok = str(w.get("text") or "").strip()
        if not tok:
            continue
        if out and out[-1].isascii() and out[-1].isalnum() and tok[0].isascii() and tok[0].isalnum():
            out += " "
        out += tok
    return out


def export_markdown(meeting: dict[str, Any]) -> str:
    speaker_map = meeting.get("speaker_map") or {}
    parts: list[str] = [
        f"# {meeting['title']}",
        "",
        f"- **Date:** {meeting.get('created_at', '')[:19].replace('T', ' ')} UTC",
        f"- **Duration:** {fmt_timestamp(float(meeting.get('duration_sec') or 0))}",
        f"- **Language:** {meeting.get('detected_language') or meeting.get('language') or 'Auto'}",
        f"- **ASR Engine:** {meeting.get('asr_model', 'Qwen3-ASR-1.7B')}",
    ]
    if speaker_map:
        parts.append(f"- **Speakers:** {', '.join(speaker_map.values())}")
    parts.append("")

    summaries = meeting.get("summaries") or []
    if summaries:
        latest = summaries[0]
        parts.append(f"## AI Summary ({latest.get('model_id', '')})")
        parts.append("")
        parts.append(latest.get("content_md", ""))
        parts.append("")

    parts.append("## Full Transcript")
    parts.append("")
    for u in meeting.get("utterances") or []:
        ts = fmt_timestamp(float(u["start_sec"]))
        sid = u.get("speaker_id") or ""
        spk = speaker_map.get(sid, sid) if sid else ""
        if spk:
            parts.append(f"**[{ts}] {spk}:** {u['text']}")
        else:
            parts.append(f"**[{ts}]** {u['text']}")
        parts.append("")

    return "\n".join(parts)


def export_json(meeting: dict[str, Any]) -> str:
    payload = {
        "id": meeting["id"],
        "title": meeting["title"],
        "created_at": meeting["created_at"],
        "duration_sec": meeting["duration_sec"],
        "detected_language": meeting.get("detected_language"),
        "asr_model": meeting.get("asr_model"),
        "speaker_map": meeting.get("speaker_map") or {},
        "utterances": meeting.get("utterances") or [],
        "summaries": meeting.get("summaries") or [],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
