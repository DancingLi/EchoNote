from __future__ import annotations

from typing import Any, AsyncIterator

from .llm_hub import collect_chat_completion, stream_chat_completion

SUMMARY_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "comprehensive",
        "name": "Zero-Omission Full Brief",
        "description": "Exhaustive meeting record covering every topic, decision, action item, figure, and risk with [MM:SS] citations.",
    },
    {
        "id": "executive",
        "name": "Executive Summary",
        "description": "Concise high-level takeaways, decisions, and prioritized action items.",
    },
    {
        "id": "technical",
        "name": "Technical / Product Review",
        "description": "Architecture decisions, trade-offs, specifications, blockers, bugs, and engineering owners.",
    },
    {
        "id": "interview",
        "name": "Interview / Research Notes",
        "description": "Key insights, themes, direct notable quotes with timestamps, and follow-up signals.",
    },
    {
        "id": "custom",
        "name": "Custom Prompt",
        "description": "Use your own summarization instructions.",
    },
]


def fmt_timestamp(sec: float) -> str:
    total = max(0, int(round(sec)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_transcript_lines(
    utterances: list[dict[str, Any]],
    speaker_map: dict[str, str],
) -> list[str]:
    lines: list[str] = []
    for u in utterances:
        ts = fmt_timestamp(float(u["start_sec"]))
        sid = u.get("speaker_id") or ""
        speaker_label = speaker_map.get(sid, sid) if sid else ""
        text = (u.get("text") or "").strip()
        if not text:
            continue
        if speaker_label:
            lines.append(f"[{ts}] {speaker_label}: {text}")
        else:
            lines.append(f"[{ts}] {text}")
    return lines


def _language_instruction(output_language: str) -> str:
    if not output_language or output_language.lower() == "auto":
        return "Write the summary in the primary language used in the meeting transcript (preserve technical terms and proper nouns accurately)."
    if output_language.lower() in ("zh", "chinese", "中文"):
        return "Write the entire summary in clear, professional Simplified Chinese (简体中文), preserving English technical terms and proper nouns."
    if output_language.lower() in ("en", "english"):
        return "Write the entire summary in clear, professional English."
    if output_language.lower() == "bilingual":
        return "Write a bilingual Chinese & English summary (key headings and takeaways in both languages)."
    return f"Write the summary in {output_language}."


def _template_instructions(template_id: str, custom_prompt: str, has_speakers: bool) -> str:
    if template_id == "custom" and custom_prompt.strip():
        return (
            f"{custom_prompt.strip()}\n\n"
            "Always cite relevant moments using exact timestamps like [MM:SS] so the reader can jump directly to the audio."
        )

    speaker_note = (
        "- Attribute positions, proposals, decisions, and action items to the exact speakers named in the transcript.\n"
        if has_speakers
        else ""
    )

    if template_id == "executive":
        return (
            "Produce a crisp, scannable Executive Meeting Summary in Markdown with these sections:\n"
            "1. **Executive Overview** (3–5 sentences capturing purpose, outcome, and overall direction)\n"
            "2. **Key Takeaways** (bullet points with `[MM:SS]` citations)\n"
            "3. **Decisions Made** (every explicit decision, agreement, or sign-off with `[MM:SS]`)\n"
            "4. **Action Items** (Markdown table: `Action | Owner | Deadline / Timeline | Context & Ref`)\n"
            "5. **Open Questions & Risks** (anything unresolved or requiring follow-up)\n"
            f"{speaker_note}"
        )

    if template_id == "technical":
        return (
            "Produce a rigorous Technical & Product Sync Summary in Markdown with zero technical omission:\n"
            "1. **Session Goal & Context**\n"
            "2. **Architecture, Design & Technical Decisions** (include options debated, trade-offs, constraints, and final choice with `[MM:SS]`)\n"
            "3. **Specifications, Metrics, Endpoints & Numbers** (capture EVERY version number, threshold, latency, budget, API, or constraint mentioned)\n"
            "4. **Bugs, Blockers & Risks** (root causes discussed, mitigation plans, severity)\n"
            "5. **Action Items & Ownership** (Markdown table: `Task | Owner | Target Date | Ref`)\n"
            "6. **Chronological Technical Discussion Log** (with `[MM:SS]` timestamps)\n"
            f"{speaker_note}"
        )

    if template_id == "interview":
        return (
            "Produce thorough Interview / Research Notes in Markdown:\n"
            "1. **Participant & Session Summary**\n"
            "2. **Core Themes & Insights** (grouped logically, citing `[MM:SS]`)\n"
            "3. **Notable Direct Quotes & Moments** (accurate paraphrases or brief verbatim quotes with `[MM:SS]`)\n"
            "4. **Pain Points, Needs & Opportunities**\n"
            "5. **Follow-up Actions & Next Steps**\n"
            f"{speaker_note}"
        )

    # Default: comprehensive zero-omission brief
    return (
        "Produce a **Comprehensive Zero-Omission Meeting Brief** in clean Markdown. "
        "Your #1 priority is COMPLETE COVERAGE: do NOT omit any substantive topic, decision, number, deadline, objection, nuance, or action item mentioned anywhere in the meeting.\n\n"
        "Use this exact structure:\n"
        "## 1. Executive Overview\n"
        "- Concise synthesis of the meeting's purpose, main conclusions, and overall status.\n\n"
        "## 2. Chronological Topic Breakdown (Full Coverage)\n"
        "- Walk through EVERY distinct agenda item or topic discussed from start to finish.\n"
        "- Include sub-bullets for key arguments, background facts, pros/cons, and nuance.\n"
        "- Cite exact `[MM:SS]` timestamps on every topic and important detail.\n\n"
        "## 3. Decisions & Agreements\n"
        "- List every confirmed decision, policy, or alignment reached (with `[MM:SS]` citation and rationale).\n\n"
        "## 4. Action Items & Follow-Ups\n"
        "- Markdown table with columns: `Action Item | Owner | Deadline / Priority | Context & Timestamp`.\n"
        "- If an owner or deadline wasn't explicitly named, write `TBD` rather than inventing one.\n\n"
        "## 5. Key Figures, Dates, Names & Commitments\n"
        "- Bullet ledger of every concrete metric, budget, percentage, date, milestone, tool, or deliverable mentioned so nothing quantitative gets lost.\n\n"
        "## 6. Open Questions, Disagreements & Risks\n"
        "- Capture unresolved questions, differing viewpoints, dependencies, and risks flagged during the discussion.\n"
        + (
            "\n## 7. Speaker Perspectives & Contributions\n"
            "- Brief summary of each speaker's key viewpoints and responsibilities.\n"
            if has_speakers
            else ""
        )
        + f"\n{speaker_note}"
    )


def _split_lines_into_chapters(lines: list[str], max_chars: int = 13500, overlap_lines: int = 3) -> list[str]:
    """Split transcript lines into overlapping chapters for long-meeting Map-Reduce summarization."""
    chapters: list[str] = []
    buf: list[str] = []
    cur_len = 0

    for line in lines:
        line_len = len(line) + 1
        if buf and cur_len + line_len > max_chars:
            chapters.append("\n".join(buf))
            buf = buf[-overlap_lines:] if overlap_lines > 0 else []
            cur_len = sum(len(x) + 1 for x in buf)
        buf.append(line)
        cur_len += line_len

    if buf:
        chapters.append("\n".join(buf))
    return chapters


async def stream_meeting_summary(
    *,
    meeting_title: str,
    duration_sec: float,
    utterances: list[dict[str, Any]],
    speaker_map: dict[str, str],
    provider: dict[str, Any],
    model_id: str,
    template_id: str = "comprehensive",
    custom_prompt: str = "",
    output_language: str = "Auto",
    map_reduce_threshold_chars: int = 22000,
    force_map_reduce: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """Stream meeting summary events: status updates + markdown token deltas + final complete payload.

    Automatically engages Hierarchical Map-Reduce mode for long meetings so zero details are lost
    in the middle of long transcripts.
    """
    lines = format_transcript_lines(utterances, speaker_map)
    if not lines:
        raise RuntimeError("This meeting has no transcript text to summarize yet.")

    full_transcript = "\n".join(lines)
    has_speakers = bool(speaker_map)
    lang_rule = _language_instruction(output_language)
    template_rule = _template_instructions(template_id, custom_prompt, has_speakers)

    base_system = (
        "You are an elite executive chief-of-staff and technical meeting analyst. "
        "You rely ONLY on the provided meeting transcript—never fabricate facts, owners, or deadlines. "
        "Always preserve exact numbers, names, dates, decisions, disagreements, and subtle action items. "
        "Format timestamps strictly as [MM:SS] (or [HH:MM:SS] for meetings over an hour) so the UI turns them into clickable jump links. "
        f"{lang_rule}"
    )

    use_map_reduce = force_map_reduce or (len(full_transcript) > max(10000, int(map_reduce_threshold_chars)))
    mode = "map_reduce" if use_map_reduce else "single_pass"

    if not use_map_reduce:
        yield {
            "type": "status",
            "mode": mode,
            "message": f"Generating zero-omission summary with {model_id}...",
        }
        user_prompt = (
            f"Meeting Title: {meeting_title}\n"
            f"Duration: {fmt_timestamp(duration_sec)}\n"
            f"Speakers: {', '.join(speaker_map.values()) if speaker_map else 'Not diarized'}\n\n"
            f"### Instructions\n{template_rule}\n\n"
            f"### Complete Transcript\n{full_transcript}"
        )
        chunks: list[str] = []
        async for delta in stream_chat_completion(
            protocol=provider["protocol"],
            base_url=provider["base_url"],
            api_key=provider.get("api_key", ""),
            model=model_id,
            extra_headers=provider.get("extra_headers") or {},
            messages=[
                {"role": "system", "content": base_system},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
            max_tokens=8192,
        ):
            chunks.append(delta)
            yield {"type": "delta", "text": delta}

        yield {"type": "done", "mode": mode, "content_md": "".join(chunks).strip()}
        return

    # ---------- Long-Meeting Hierarchical Map-Reduce Mode (Zero Omission) ----------
    chapters = _split_lines_into_chapters(lines, max_chars=13500, overlap_lines=3)
    yield {
        "type": "status",
        "mode": mode,
        "message": (
            f"Long transcript ({len(full_transcript):,} chars) detected — running Zero-Omission "
            f"Map-Reduce across {len(chapters)} chapters so nothing is missed..."
        ),
    }

    extracted_ledgers: list[str] = []
    for idx, chapter_text in enumerate(chapters, start=1):
        yield {
            "type": "status",
            "mode": mode,
            "chapter": idx,
            "total_chapters": len(chapters),
            "message": f"Deep-extracting chapter {idx}/{len(chapters)} (facts, decisions, actions, figures)...",
        }
        map_prompt = (
            f"This is Chapter {idx} of {len(chapters)} from meeting '{meeting_title}'.\n"
            "Extract an EXHAUSTIVE, lossless structured ledger of EVERYTHING important in this chapter:\n"
            "- Every topic/subtopic discussed with [MM:SS] start timestamp\n"
            "- Every decision, conclusion, or tentative agreement\n"
            "- Every action item, owner, deadline, or dependency\n"
            "- Every concrete number, metric, date, version, budget, or name\n"
            "- Every concern, disagreement, edge case, or open question\n"
            "- Speaker viewpoints (when speakers are labeled)\n"
            "Do NOT summarize away details or drop minor tasks. Be dense and accurate.\n\n"
            f"### Chapter {idx} Transcript\n{chapter_text}"
        )
        ledger = await collect_chat_completion(
            protocol=provider["protocol"],
            base_url=provider["base_url"],
            api_key=provider.get("api_key", ""),
            model=model_id,
            extra_headers=provider.get("extra_headers") or {},
            messages=[
                {"role": "system", "content": base_system},
                {"role": "user", "content": map_prompt},
            ],
            temperature=0.15,
            max_tokens=4096,
        )
        extracted_ledgers.append(f"### Chapter {idx}/{len(chapters)} Ledger\n{ledger.strip()}")

    yield {
        "type": "status",
        "mode": mode,
        "message": f"Synthesizing all {len(chapters)} chapter ledgers into final comprehensive brief...",
    }
    reduce_prompt = (
        f"Meeting Title: {meeting_title}\n"
        f"Duration: {fmt_timestamp(duration_sec)}\n"
        f"Speakers: {', '.join(speaker_map.values()) if speaker_map else 'Not diarized'}\n\n"
        "Below are exhaustive extracted ledgers from EVERY chapter of the meeting in chronological order.\n"
        "Synthesize them into ONE cohesive, deduplicated, crystal-clear meeting brief WITHOUT dropping "
        "any decision, action item, figure, date, risk, or important detail from any chapter.\n\n"
        f"### Output Format Instructions\n{template_rule}\n\n"
        "### Exhaustive Chapter Ledgers\n" + "\n\n".join(extracted_ledgers)
    )
    final_parts: list[str] = []
    async for delta in stream_chat_completion(
        protocol=provider["protocol"],
        base_url=provider["base_url"],
        api_key=provider.get("api_key", ""),
        model=model_id,
        extra_headers=provider.get("extra_headers") or {},
        messages=[
            {"role": "system", "content": base_system},
            {"role": "user", "content": reduce_prompt},
        ],
        temperature=0.2,
        max_tokens=8192,
    ):
        final_parts.append(delta)
        yield {"type": "delta", "text": delta}

    yield {"type": "done", "mode": mode, "content_md": "".join(final_parts).strip()}


async def stream_meeting_qa(
    *,
    meeting_title: str,
    utterances: list[dict[str, Any]],
    speaker_map: dict[str, str],
    history: list[dict[str, Any]],
    question: str,
    provider: dict[str, Any],
    model_id: str,
) -> AsyncIterator[str]:
    """Answer follow-up questions strictly grounded in the meeting transcript with [MM:SS] citations."""
    transcript_text = "\n".join(format_transcript_lines(utterances, speaker_map))
    if len(transcript_text) > 85_000:
        transcript_text = transcript_text[:85_000] + "\n...[transcript truncated for Q&A window]"

    system_msg = (
        f"You are answering questions about the meeting '{meeting_title}'. "
        "Base your answer strictly on the transcript below. Cite exact moments using [MM:SS] timestamps. "
        "Reply in the same language as the user's question. If something was not discussed, state that clearly.\n\n"
        f"### Meeting Transcript\n{transcript_text}"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_msg}]
    for h in history[-8:]:
        if h.get("role") in ("user", "assistant"):
            messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": question})

    async for delta in stream_chat_completion(
        protocol=provider["protocol"],
        base_url=provider["base_url"],
        api_key=provider.get("api_key", ""),
        model=model_id,
        extra_headers=provider.get("extra_headers") or {},
        messages=messages,
        temperature=0.2,
        max_tokens=4096,
    ):
        yield delta
