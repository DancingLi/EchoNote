import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  Copy,
  Edit3,
  Loader2,
  RefreshCw,
  Search,
  Users,
  X,
} from 'lucide-react';
import { formatTime, getSpeakerStyle } from '../api';
import type { MeetingDetail, Utterance } from '../types';

interface TranscriptPaneProps {
  meeting: MeetingDetail;
  currentTimeSec: number;
  defaultThreshold: number;
  onSeekTo: (sec: number) => void;
  onRenameSpeakers: (speakerMap: Record<string, string>) => Promise<void>;
  onMergeSpeakers: (sourceSpeakerId: string, targetSpeakerId: string) => Promise<void>;
  onRediarize: (opts: { num_speakers: number; threshold: number }) => Promise<void>;
  onUpdateUtterance: (utteranceId: string, patch: { text?: string; speaker_id?: string }) => Promise<void>;
}

export const TranscriptPane: React.FC<TranscriptPaneProps> = ({
  meeting,
  currentTimeSec,
  defaultThreshold,
  onSeekTo,
  onRenameSpeakers,
  onMergeSpeakers,
  onRediarize,
  onUpdateUtterance,
}) => {
  const [search, setSearch] = useState('');
  const [selectedSpeaker, setSelectedSpeaker] = useState<string>('ALL');
  const [showRename, setShowRename] = useState(false);
  const [showRediarize, setShowRediarize] = useState(false);
  const [rediarNumSpeakers, setRediarNumSpeakers] = useState<number>(meeting.diarization_num_speakers || 0);
  const [rediarThreshold, setRediarThreshold] = useState<number>(defaultThreshold || 0.65);
  const [rediarRunning, setRediarRunning] = useState(false);
  const [mergingId, setMergingId] = useState<string | null>(null);
  const [draftMap, setDraftMap] = useState<Record<string, string>>({});
  const [savingSpeakers, setSavingSpeakers] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState('');
  const [copied, setCopied] = useState(false);

  const activeItemRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setSelectedSpeaker('ALL');
    setShowRename(false);
    setShowRediarize(false);
    setRediarNumSpeakers(meeting.diarization_num_speakers || 0);
    setRediarThreshold(defaultThreshold || 0.65);
  }, [meeting.id]);

  const speakerCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const u of meeting.utterances || []) {
      if (u.speaker_id) {
        counts[u.speaker_id] = (counts[u.speaker_id] || 0) + 1;
      }
    }
    return counts;
  }, [meeting.utterances]);

  const speakerIds = useMemo(() => {
    const mapKeys = Object.keys(meeting.speaker_map || {});
    const fromUtterances = Array.from(
      new Set((meeting.utterances || []).map((u) => u.speaker_id).filter(Boolean)),
    );
    return Array.from(new Set([...mapKeys, ...fromUtterances]));
  }, [meeting.speaker_map, meeting.utterances]);

  const speakerLabel = (sid: string) => {
    if (!sid) return '';
    return meeting.speaker_map?.[sid] || sid;
  };

  const filteredUtterances = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (meeting.utterances || []).filter((u) => {
      if (selectedSpeaker !== 'ALL' && u.speaker_id !== selectedSpeaker) return false;
      if (!q) return true;
      return (
        u.text.toLowerCase().includes(q) ||
        speakerLabel(u.speaker_id).toLowerCase().includes(q)
      );
    });
  }, [meeting.utterances, meeting.speaker_map, search, selectedSpeaker]);

  // Identify utterance currently playing
  const activeUtteranceId = useMemo(() => {
    if (currentTimeSec <= 0.05) return null;
    const hit = (meeting.utterances || []).find(
      (u) => currentTimeSec >= u.start_sec - 0.15 && currentTimeSec <= u.end_sec + 0.25,
    );
    return hit?.id ?? null;
  }, [meeting.utterances, currentTimeSec]);

  useEffect(() => {
    if (activeUtteranceId && activeItemRef.current && !editingId) {
      activeItemRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [activeUtteranceId, editingId]);

  const openRename = () => {
    const init: Record<string, string> = {};
    for (const sid of speakerIds) {
      init[sid] = speakerLabel(sid);
    }
    setDraftMap(init);
    setShowRediarize(false);
    setShowRename(true);
  };

  const openRediarize = () => {
    setShowRename(false);
    setRediarNumSpeakers(meeting.diarization_num_speakers || 0);
    setRediarThreshold(defaultThreshold || 0.65);
    setShowRediarize((v) => !v);
  };

  const runRediarize = async () => {
    setRediarRunning(true);
    try {
      await onRediarize({ num_speakers: rediarNumSpeakers, threshold: rediarThreshold });
      setSelectedSpeaker('ALL');
      setShowRediarize(false);
    } finally {
      setRediarRunning(false);
    }
  };

  const handleMergeSpeaker = async (srcId: string, targetId: string) => {
    if (!targetId || srcId === targetId) return;
    setMergingId(srcId);
    try {
      await onMergeSpeakers(srcId, targetId);
      setDraftMap((prev) => {
        const next = { ...prev };
        delete next[srcId];
        return next;
      });
      if (selectedSpeaker === srcId) {
        setSelectedSpeaker(targetId);
      }
    } finally {
      setMergingId(null);
    }
  };

  const saveRename = async () => {
    setSavingSpeakers(true);
    try {
      const cleaned: Record<string, string> = {};
      for (const [k, v] of Object.entries(draftMap)) {
        cleaned[k] = v.trim() || k;
      }
      await onRenameSpeakers(cleaned);
      setShowRename(false);
    } finally {
      setSavingSpeakers(false);
    }
  };

  const startEdit = (u: Utterance) => {
    setEditingId(u.id);
    setEditText(u.text);
  };

  const commitEdit = async (u: Utterance) => {
    const trimmed = editText.trim();
    if (trimmed && trimmed !== u.text) {
      await onUpdateUtterance(u.id, { text: trimmed });
    }
    setEditingId(null);
  };

  const copyAll = async () => {
    const lines = (meeting.utterances || []).map((u) => {
      const ts = formatTime(u.start_sec);
      const spk = speakerLabel(u.speaker_id);
      return spk ? `[${ts}] ${spk}: ${u.text}` : `[${ts}] ${u.text}`;
    });
    await navigator.clipboard.writeText(lines.join('\n'));
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="h-full flex flex-col bg-[var(--bg-app)] min-w-0">
      {/* Toolbar */}
      <div className="px-4 py-2.5 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search in transcript..."
              className="w-full pl-8 pr-7 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-transparent focus:border-[var(--accent)] focus:bg-[var(--bg-surface)] outline-none placeholder:text-[var(--ink-muted)]"
            />
            {search && (
              <button
                onClick={() => setSearch('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {(meeting.utterances || []).length > 0 &&
            meeting.status !== 'processing' &&
            meeting.status !== 'queued' && (
              <button
                onClick={openRediarize}
                disabled={rediarRunning}
                className={`px-2.5 py-1.5 rounded-lg border text-[12px] font-medium inline-flex items-center gap-1.5 shrink-0 cursor-pointer transition-colors ${
                  showRediarize
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[var(--ink-secondary)]'
                }`}
                title="Re-cluster speakers on CPU (~10s, no GPU re-transcription)"
              >
                {rediarRunning ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="w-3.5 h-3.5" />
                )}
                <span>Re-detect Speakers</span>
              </button>
            )}

          {speakerIds.length > 0 && (
            <button
              onClick={openRename}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[12px] font-medium text-[var(--ink-secondary)] inline-flex items-center gap-1.5 shrink-0 cursor-pointer"
            >
              <Users className="w-3.5 h-3.5" />
              <span>Rename / Merge</span>
            </button>
          )}

          <button
            onClick={copyAll}
            disabled={(meeting.utterances || []).length === 0}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 text-[12px] font-medium text-[var(--ink-secondary)] inline-flex items-center gap-1.5 shrink-0 cursor-pointer"
            title="Copy full transcript"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
            <span>{copied ? 'Copied' : 'Copy'}</span>
          </button>
        </div>

        {/* Speaker Filter Chips */}
        {speakerIds.length > 0 && (
          <div className="flex items-center gap-1.5 flex-wrap">
            <button
              onClick={() => setSelectedSpeaker('ALL')}
              className={`px-2.5 py-0.5 rounded-full text-[11.5px] font-medium transition-colors cursor-pointer ${
                selectedSpeaker === 'ALL'
                  ? 'bg-[var(--ink-primary)] text-[var(--bg-surface)]'
                  : 'bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:bg-[var(--border-hairline)]'
              }`}
            >
              All ({meeting.utterances?.length || 0})
            </button>
            {speakerIds.map((sid) => {
              const st = getSpeakerStyle(sid, speakerIds);
              const isSel = selectedSpeaker === sid;
              return (
                <button
                  key={sid}
                  onClick={() => setSelectedSpeaker(isSel ? 'ALL' : sid)}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11.5px] font-medium border transition-all cursor-pointer ${
                    isSel
                      ? `${st.bg} ${st.text} ${st.border} ring-1 ring-current`
                      : `bg-[var(--bg-surface)] border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)]`
                  }`}
                >
                  <span className={`w-2 h-2 rounded-full ${st.dot}`} />
                  <span>{speakerLabel(sid)}</span>
                </button>
              );
            })}
          </div>
        )}

        {/* Fast CPU Re-diarize Drawer */}
        {showRediarize && (
          <div className="mt-1 p-3 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-hairline)] space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-[12px] font-semibold text-[var(--ink-primary)]">
                  Re-detect Speakers (Global CAM++ Voiceprint Clustering · CPU Only)
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  Re-clusters speakers across the full meeting in seconds without re-running GPU transcription.
                </div>
              </div>
              <button
                onClick={() => setShowRediarize(false)}
                className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-[var(--ink-secondary)]">Expected Speakers</span>
                <select
                  value={rediarNumSpeakers}
                  onChange={(e) => setRediarNumSpeakers(Number(e.target.value))}
                  disabled={rediarRunning}
                  className="px-2.5 py-1 rounded-lg text-[12px] bg-[var(--bg-surface)] border border-[var(--border-hairline)] outline-none"
                >
                  <option value={0}>Auto Detect</option>
                  {[2, 3, 4, 5, 6, 8, 10, 12].map((n) => (
                    <option key={n} value={n}>
                      {n} Speakers
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11.5px]">
                  <span className="text-[var(--ink-secondary)] font-medium">Merge Sensitivity</span>
                  <span className="font-mono-tabular text-[var(--accent)] font-medium">
                    {rediarThreshold.toFixed(2)}
                  </span>
                </div>
                <input
                  type="range"
                  min={0.45}
                  max={0.85}
                  step={0.05}
                  disabled={rediarRunning || rediarNumSpeakers > 0}
                  value={rediarThreshold}
                  onChange={(e) => setRediarThreshold(Number(e.target.value))}
                  className="w-full accent-[var(--accent)] cursor-pointer disabled:opacity-40"
                />
                <div className="flex justify-between text-[10px] text-[var(--ink-muted)]">
                  <span>0.45 Split more</span>
                  <span>0.65 Balanced</span>
                  <span>0.85 Merge more</span>
                </div>
              </div>
            </div>

            <div className="flex justify-end gap-2">
              <button
                onClick={() => setShowRediarize(false)}
                disabled={rediarRunning}
                className="px-2.5 py-1 rounded-lg text-[12px] text-[var(--ink-secondary)] hover:bg-[var(--border-hairline)] cursor-pointer"
              >
                Cancel
              </button>
              <button
                disabled={rediarRunning}
                onClick={runRediarize}
                className="px-3 py-1.5 rounded-lg text-[12px] font-medium bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-60 text-white inline-flex items-center gap-1.5 cursor-pointer"
              >
                {rediarRunning ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="w-3.5 h-3.5" />
                )}
                <span>{rediarRunning ? 'Re-clustering speakers...' : 'Run Fast CPU Re-diarize'}</span>
              </button>
            </div>
          </div>
        )}

        {/* Inline Rename & Merge Speakers Drawer */}
        {showRename && (
          <div className="mt-1 p-3 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-hairline)] space-y-2.5">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-[12px] font-semibold text-[var(--ink-primary)]">
                  Rename or Merge Speakers
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  Give two speakers the exact same name (or pick Merge →) to combine them into one speaker.
                </div>
              </div>
              <button
                onClick={() => setShowRename(false)}
                className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
              {speakerIds.map((sid) => {
                const st = getSpeakerStyle(sid, speakerIds);
                const cnt = speakerCounts[sid] || 0;
                return (
                  <div key={sid} className="flex items-center gap-2">
                    <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${st.dot}`} />
                    <input
                      type="text"
                      value={draftMap[sid] ?? ''}
                      onChange={(e) => setDraftMap((prev) => ({ ...prev, [sid]: e.target.value }))}
                      placeholder={sid}
                      className="flex-1 min-w-0 px-2.5 py-1 rounded-lg text-[12.5px] bg-[var(--bg-surface)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                    />
                    <span className="text-[11px] font-mono-tabular text-[var(--ink-muted)] shrink-0 w-9 text-right">
                      {cnt}×
                    </span>
                    {speakerIds.length > 1 && (
                      <select
                        value=""
                        disabled={mergingId !== null || savingSpeakers}
                        onChange={(e) => handleMergeSpeaker(sid, e.target.value)}
                        className="px-2 py-1 rounded-lg text-[11.5px] bg-[var(--bg-surface)] border border-[var(--border-hairline)] text-[var(--ink-secondary)] outline-none cursor-pointer shrink-0"
                        title="Merge this speaker into another speaker"
                      >
                        <option value="">Merge →</option>
                        {speakerIds
                          .filter((other) => other !== sid)
                          .map((other) => (
                            <option key={other} value={other}>
                              {speakerLabel(other)} ({speakerCounts[other] || 0}×)
                            </option>
                          ))}
                      </select>
                    )}
                  </div>
                );
              })}
            </div>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setShowRename(false)}
                className="px-2.5 py-1 rounded-lg text-[12px] text-[var(--ink-secondary)] hover:bg-[var(--border-hairline)] cursor-pointer"
              >
                Cancel
              </button>
              <button
                disabled={savingSpeakers}
                onClick={saveRename}
                className="px-3 py-1 rounded-lg text-[12px] font-medium bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white cursor-pointer"
              >
                {savingSpeakers ? 'Saving...' : 'Save & Consolidate'}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Utterance Feed */}
      <div className="flex-1 overflow-y-auto px-4 py-4 space-y-2.5">
        {filteredUtterances.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center py-12 text-[var(--ink-muted)]">
            <p className="text-[13.5px] font-medium">
              {meeting.status === 'processing' || meeting.status === 'queued'
                ? 'Transcription in progress...'
                : search
                  ? 'No transcript lines match your search.'
                  : 'No transcript segments yet.'}
            </p>
          </div>
        ) : (
          filteredUtterances.map((u) => {
            const isActive = u.id === activeUtteranceId;
            const st = u.speaker_id ? getSpeakerStyle(u.speaker_id, speakerIds) : null;
            const isEditing = editingId === u.id;

            return (
              <div
                key={u.id}
                ref={isActive ? activeItemRef : undefined}
                className={`group rounded-xl p-3.5 border transition-all ${
                  isActive
                    ? 'bg-[var(--bg-surface)] border-[var(--accent)]/50 shadow-xs ring-1 ring-[var(--accent)]/15'
                    : 'bg-[var(--bg-surface)] border-[var(--border-hairline)] hover:border-[var(--border-strong)]'
                }`}
              >
                <div className="flex items-center justify-between gap-2 mb-1.5">
                  <div className="flex items-center gap-2 min-w-0">
                    {st && u.speaker_id ? (
                      <button
                        onClick={openRename}
                        className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11.5px] font-semibold ${st.bg} ${st.text} cursor-pointer hover:opacity-85`}
                        title="Click to rename speakers"
                      >
                        <span className={`w-1.5 h-1.5 rounded-full ${st.dot}`} />
                        <span>{speakerLabel(u.speaker_id)}</span>
                      </button>
                    ) : (
                      <span className="text-[11px] font-medium text-[var(--ink-muted)]">Transcript</span>
                    )}

                    <button
                      onClick={() => onSeekTo(u.start_sec)}
                      className="font-mono-tabular text-[11.5px] px-1.5 py-0.5 rounded bg-[var(--bg-subtle)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent)] text-[var(--ink-muted)] transition-colors cursor-pointer"
                      title="Jump audio to this timestamp"
                    >
                      {formatTime(u.start_sec)}
                    </button>
                  </div>

                  {!isEditing && (
                    <button
                      onClick={() => startEdit(u)}
                      className="opacity-0 group-hover:opacity-100 p-1 rounded-md text-[var(--ink-muted)] hover:text-[var(--ink-primary)] hover:bg-[var(--bg-subtle)] transition-all cursor-pointer"
                      title="Edit text"
                    >
                      <Edit3 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                {isEditing ? (
                  <div className="space-y-2">
                    <textarea
                      value={editText}
                      onChange={(e) => setEditText(e.target.value)}
                      rows={3}
                      autoFocus
                      className="w-full p-2 rounded-lg text-[13.5px] leading-relaxed bg-[var(--bg-subtle)] border border-[var(--accent)] outline-none resize-y"
                    />
                    <div className="flex justify-end gap-1.5">
                      <button
                        onClick={() => setEditingId(null)}
                        className="px-2.5 py-1 rounded-md text-[12px] text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        onClick={() => commitEdit(u)}
                        className="px-2.5 py-1 rounded-md text-[12px] font-medium bg-[var(--accent)] text-white cursor-pointer"
                      >
                        Save
                      </button>
                    </div>
                  </div>
                ) : (
                  <p
                    onDoubleClick={() => startEdit(u)}
                    className="text-[13.8px] leading-[1.68] text-[var(--ink-primary)] whitespace-pre-wrap"
                  >
                    {u.text}
                  </p>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
