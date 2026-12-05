import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  Columns2,
  Download,
  FileCode2,
  FileText,
  Globe,
  RefreshCw,
  Sparkles,
  Subtitles,
  Users,
  X,
} from 'lucide-react';
import { api, formatTime } from './api';
import { DropzoneHome } from './components/DropzoneHome';
import { PipelineProgress } from './components/PipelineProgress';
import { RecorderModal } from './components/RecorderModal';
import { SettingsModal } from './components/SettingsModal';
import { Sidebar } from './components/Sidebar';
import { SummaryPane } from './components/SummaryPane';
import { TranscriptPane } from './components/TranscriptPane';
import { WaveformPlayer } from './components/WaveformPlayer';
import type {
  AIProvider,
  AppSettings,
  MeetingDetail,
  MeetingSummaryItem,
  PartialSegment,
  ProviderPreset,
  SummaryTemplate,
  SystemStatus,
  UpdaterStatus,
} from './types';

const DEFAULT_SETTINGS: AppSettings = {
  asr_model_path: '',
  aligner_model_path: '',
  chunk_seconds: 90,
  default_language: 'Auto',
  enable_alignment: true,
  enable_diarization: true,
  diarization_num_speakers: 0,
  diarization_threshold: 0.65,
  summary_template: 'comprehensive',
  summary_language: 'Auto',
  map_reduce_threshold_chars: 22000,
  auto_check_updates: true,
  close_to_tray: true,
  launch_on_startup: false,
  theme: 'light',
};

export default function App() {
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [updaterStatus, setUpdaterStatus] = useState<UpdaterStatus | null>(null);
  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [providers, setProviders] = useState<AIProvider[]>([]);
  const [presets, setPresets] = useState<ProviderPreset[]>([]);
  const [templates, setTemplates] = useState<SummaryTemplate[]>([]);

  const [meetings, setMeetings] = useState<MeetingSummaryItem[]>([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [activeMeeting, setActiveMeeting] = useState<MeetingDetail | null>(null);
  const [partialSegments, setPartialSegments] = useState<PartialSegment[]>([]);

  const [isUploading, setIsUploading] = useState(false);
  const [viewMode, setViewMode] = useState<'split' | 'transcript' | 'summary'>('split');
  const [currentTimeSec, setCurrentTimeSec] = useState(0);
  const [seekRequest, setSeekRequest] = useState<{ time: number; seq: number; autoPlay?: boolean } | null>(null);

  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [showExportMenu, setShowExportMenu] = useState(false);
  const [recorderOpen, setRecorderOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<'providers' | 'asr' | 'diarization' | 'general' | 'updates'>('providers');
  const [toast, setToast] = useState<{ kind: 'info' | 'err'; text: string } | null>(null);

  const exportMenuRef = useRef<HTMLDivElement>(null);
  const seekSeqRef = useRef(0);

  const showToast = useCallback((text: string, kind: 'info' | 'err' = 'info') => {
    setToast({ text, kind });
    window.setTimeout(() => {
      setToast((prev) => (prev?.text === text ? null : prev));
    }, 4000);
  }, []);

  // Theme class sync on <html>
  useEffect(() => {
    const root = document.documentElement;
    if (settings.theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
  }, [settings.theme]);

  // Close export dropdown on outside click
  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(e.target as Node)) {
        setShowExportMenu(false);
      }
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  const refreshSystem = useCallback(async () => {
    try {
      const s = await api.getSystemStatus();
      setSystemStatus(s);
    } catch {
      /* ignore transient poll error */
    }
  }, []);

  const refreshProviders = useCallback(async () => {
    const list = await api.listProviders();
    setProviders(list);
  }, []);

  const refreshMeetings = useCallback(
    async (q = searchQuery) => {
      const list = await api.listMeetings(q);
      setMeetings(list);
    },
    [searchQuery],
  );

  const loadMeetingDetail = useCallback(async (id: string) => {
    try {
      const detail = await api.getMeeting(id);
      setActiveMeeting(detail);
      setPartialSegments(detail.partial_segments || []);
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Failed to load meeting', 'err');
    }
  }, [showToast]);

  // Initial bootstrap
  useEffect(() => {
    Promise.all([
      api.getSystemStatus().then(setSystemStatus),
      api.getUpdaterStatus().then(setUpdaterStatus).catch(() => {}),
      api.getSettings().then((s) => {
        setSettings(s);
        if (s.auto_check_updates !== false) {
          window.setTimeout(() => {
            api.checkForUpdates().then(setUpdaterStatus).catch(() => {});
          }, 3500);
        }
      }),
      api.listProviders().then(setProviders),
      api.getProviderPresets().then(setPresets),
      api.getTemplates().then(setTemplates),
      api.listMeetings().then((list) => {
        setMeetings(list);
        if (list.length > 0) {
          setSelectedId(list[0].id);
        }
      }),
    ]).catch((e) => showToast(String(e), 'err'));
  }, [showToast]);

  // Poll updater download progress smoothly while downloading
  useEffect(() => {
    if (updaterStatus?.status !== 'downloading') return;
    const id = window.setInterval(() => {
      api.getUpdaterStatus().then(setUpdaterStatus).catch(() => {});
    }, 450);
    return () => window.clearInterval(id);
  }, [updaterStatus?.status]);

  // Poll system status (GPU VRAM telemetry & background recorder state) every 5s
  useEffect(() => {
    const id = window.setInterval(() => {
      refreshSystem();
    }, 5000);
    return () => window.clearInterval(id);
  }, [refreshSystem]);

  // Immediately sync live recording/meeting state when reopened from the background tray
  useEffect(() => {
    const syncNow = () => {
      if (document.visibilityState === 'visible') {
        refreshSystem();
        refreshMeetings().catch(() => {});
      }
    };
    document.addEventListener('visibilitychange', syncNow);
    window.addEventListener('focus', syncNow);
    return () => {
      document.removeEventListener('visibilitychange', syncNow);
      window.removeEventListener('focus', syncNow);
    };
  }, [refreshSystem, refreshMeetings]);

  // Debounced search refresh
  useEffect(() => {
    const id = window.setTimeout(() => {
      refreshMeetings(searchQuery).catch(() => {});
    }, 200);
    return () => window.clearTimeout(id);
  }, [searchQuery, refreshMeetings]);

  // Fetch meeting detail when selectedId changes
  useEffect(() => {
    setCurrentTimeSec(0);
    setSeekRequest(null);
    setEditingTitle(false);
    if (!selectedId) {
      setActiveMeeting(null);
      setPartialSegments([]);
      return;
    }
    loadMeetingDetail(selectedId);
  }, [selectedId, loadMeetingDetail]);

  // Live SSE subscription while selected meeting is queued or processing
  useEffect(() => {
    if (!activeMeeting) return;
    if (activeMeeting.status !== 'queued' && activeMeeting.status !== 'processing') return;

    const meetingId = activeMeeting.id;
    const es = new EventSource(`/api/meetings/${meetingId}/events`);

    es.onmessage = (msg) => {
      try {
        const ev = JSON.parse(msg.data);
        if (ev.gpu) {
          setSystemStatus((prev) => (prev ? { ...prev, gpu: ev.gpu } : prev));
        }
        if (ev.type === 'snapshot') {
          if (ev.partial_segments) setPartialSegments(ev.partial_segments);
          setActiveMeeting((prev) =>
            prev && prev.id === meetingId
              ? { ...prev, status: ev.status, progress: ev.progress || prev.progress }
              : prev,
          );
        } else if (ev.type === 'progress') {
          if (ev.partial_segment) {
            setPartialSegments((prev) => {
              if (prev.some((s) => s.index === ev.partial_segment.index)) return prev;
              return [...prev, ev.partial_segment];
            });
          }
          setActiveMeeting((prev) =>
            prev && prev.id === meetingId
              ? {
                  ...prev,
                  status: 'processing',
                  duration_sec: ev.duration_sec ?? prev.duration_sec,
                  progress: {
                    stage: ev.stage,
                    step: ev.step,
                    total_steps: ev.total_steps,
                    percent: ev.percent,
                    message: ev.message,
                    chunk_current: ev.chunk_current,
                    chunk_total: ev.chunk_total,
                  },
                }
              : prev,
          );
          setMeetings((prev) =>
            prev.map((m) =>
              m.id === meetingId
                ? {
                    ...m,
                    status: 'processing',
                    progress: { ...m.progress, stage: ev.stage, percent: ev.percent, message: ev.message },
                  }
                : m,
            ),
          );
        } else if (ev.type === 'completed') {
          es.close();
          setPartialSegments([]);
          loadMeetingDetail(meetingId);
          refreshMeetings();
          refreshSystem();
          showToast(`Transcription finished (${ev.speaker_count || 0} speakers detected).`);
        } else if (ev.type === 'error' || ev.type === 'cancelled') {
          es.close();
          loadMeetingDetail(meetingId);
          refreshMeetings();
          refreshSystem();
        }
      } catch {
        /* ignore parse error */
      }
    };

    es.onerror = () => {
      // Browser EventSource retries automatically; refresh once to catch missed completion
      refreshMeetings();
    };

    return () => {
      es.close();
    };
  }, [activeMeeting?.id, activeMeeting?.status, loadMeetingDetail, refreshMeetings, refreshSystem, showToast]);

  const handleUploadFile = async (
    file: File,
    opts: {
      language: string;
      chunkSeconds: number;
      enableDiarization: boolean;
      numSpeakers: number;
    },
  ) => {
    setIsUploading(true);
    try {
      const form = new FormData();
      form.append('file', file);
      form.append('language', opts.language);
      form.append('chunk_seconds', String(opts.chunkSeconds));
      form.append('enable_diarization', String(opts.enableDiarization));
      form.append('diarization_num_speakers', String(opts.numSpeakers));
      const created = await api.uploadMeeting(form);
      await refreshMeetings();
      setSelectedId(created.id);
      setActiveMeeting(created);
      setPartialSegments([]);
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Upload failed', 'err');
    } finally {
      setIsUploading(false);
    }
  };

  const handleDeleteMeeting = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await api.deleteMeeting(id);
      if (selectedId === id) {
        setSelectedId(null);
        setActiveMeeting(null);
      }
      await refreshMeetings();
      showToast('Meeting deleted.');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Delete failed', 'err');
    }
  };

  const handleSeekTo = useCallback((sec: number) => {
    seekSeqRef.current += 1;
    setSeekRequest({ time: sec, seq: seekSeqRef.current, autoPlay: true });
  }, []);

  const handleCommitTitle = async () => {
    if (!activeMeeting) return;
    const trimmed = titleDraft.trim();
    setEditingTitle(false);
    if (!trimmed || trimmed === activeMeeting.title) return;
    const updated = await api.patchMeeting(activeMeeting.id, { title: trimmed });
    setActiveMeeting(updated);
    refreshMeetings();
  };

  const handleRenameSpeakers = async (speakerMap: Record<string, string>) => {
    if (!activeMeeting) return;
    const prevCount = Object.keys(activeMeeting.speaker_map || {}).length;
    const updated = await api.patchMeeting(activeMeeting.id, { speaker_map: speakerMap });
    setActiveMeeting(updated);
    refreshMeetings();
    const newCount = Object.keys(updated.speaker_map || {}).length;
    showToast(
      newCount < prevCount
        ? `Speakers updated & merged (${prevCount} → ${newCount} speakers).`
        : 'Speaker names updated.',
    );
  };

  const handleMergeSpeakers = async (sourceSpeakerId: string, targetSpeakerId: string) => {
    if (!activeMeeting) return;
    const updated = await api.mergeSpeakers(activeMeeting.id, sourceSpeakerId, targetSpeakerId);
    setActiveMeeting(updated);
    refreshMeetings();
    const targetName = updated.speaker_map?.[targetSpeakerId] || targetSpeakerId;
    showToast(`Merged speaker into ${targetName}.`);
  };

  const handleRediarize = async (opts: { num_speakers: number; threshold: number }) => {
    if (!activeMeeting) return;
    try {
      const updated = await api.rediarizeMeeting(activeMeeting.id, {
        num_speakers: opts.num_speakers,
        threshold: opts.threshold,
        enable_diarization: true,
      });
      setActiveMeeting(updated);
      refreshMeetings();
      const elapsed = updated.rediarize_elapsed_sec ? ` in ${updated.rediarize_elapsed_sec}s` : '';
      showToast(`Speakers re-clustered: ${updated.speaker_count} speaker(s)${elapsed} (CPU, 0 VRAM).`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Re-diarization failed', 'err');
      throw err;
    }
  };

  const handleUpdateUtterance = async (
    utteranceId: string,
    patch: { text?: string; speaker_id?: string },
  ) => {
    if (!activeMeeting) return;
    const updatedUtt = await api.patchUtterance(activeMeeting.id, utteranceId, patch);
    setActiveMeeting((prev) =>
      prev
        ? {
            ...prev,
            utterances: prev.utterances.map((u) => (u.id === utteranceId ? updatedUtt : u)),
          }
        : prev,
    );
  };

  const handleToggleTheme = async () => {
    const nextTheme = settings.theme === 'dark' ? 'light' : 'dark';
    setSettings((prev) => ({ ...prev, theme: nextTheme }));
    try {
      await api.updateSettings({ theme: nextTheme });
    } catch {
      /* ignore */
    }
  };

  const handleExport = (fmt: 'md' | 'txt' | 'srt' | 'json') => {
    if (!activeMeeting) return;
    setShowExportMenu(false);
    window.open(`/api/meetings/${activeMeeting.id}/export?fmt=${fmt}`, '_blank');
  };

  const openSettings = (tab: 'providers' | 'asr' | 'diarization' | 'general' | 'updates' = 'providers') => {
    setSettingsTab(tab);
    setSettingsOpen(true);
  };

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-[var(--bg-app)] text-[var(--ink-primary)]">
      {/* Left Navigation Sidebar */}
      <Sidebar
        meetings={meetings}
        selectedId={selectedId}
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        onSelectMeeting={(id) => setSelectedId(id)}
        onNewMeeting={() => {
          setSelectedId(null);
          setActiveMeeting(null);
        }}
        onOpenRecorder={() => setRecorderOpen(true)}
        onOpenSettings={openSettings}
        onDeleteMeeting={handleDeleteMeeting}
        systemStatus={systemStatus}
        updaterStatus={updaterStatus}
        providers={providers}
        theme={settings.theme}
        onToggleTheme={handleToggleTheme}
      />

      {/* Main Content Stage */}
      <main className="flex-1 min-w-0 h-full flex flex-col overflow-hidden">
        {!activeMeeting ? (
          <DropzoneHome
            settings={settings}
            systemStatus={systemStatus}
            providers={providers}
            onUploadFile={handleUploadFile}
            onOpenRecorder={() => setRecorderOpen(true)}
            onOpenSettings={openSettings}
            isUploading={isUploading}
          />
        ) : (
          <>
            {/* Meeting Header Bar */}
            <header className="px-5 py-3 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] flex items-center justify-between gap-4 shrink-0">
              <div className="min-w-0 flex-1">
                {editingTitle ? (
                  <div className="flex items-center gap-1.5 max-w-lg">
                    <input
                      type="text"
                      value={titleDraft}
                      onChange={(e) => setTitleDraft(e.target.value)}
                      onBlur={handleCommitTitle}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') handleCommitTitle();
                        if (e.key === 'Escape') setEditingTitle(false);
                      }}
                      autoFocus
                      className="flex-1 px-2.5 py-1 rounded-lg text-[16px] font-semibold bg-[var(--bg-subtle)] border border-[var(--accent)] outline-none"
                    />
                    <button
                      onClick={handleCommitTitle}
                      className="p-1.5 rounded-lg bg-[var(--accent)] text-white cursor-pointer"
                    >
                      <Check className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : (
                  <h1
                    onClick={() => {
                      setTitleDraft(activeMeeting.title);
                      setEditingTitle(true);
                    }}
                    className="text-[17px] font-semibold tracking-tight truncate cursor-text hover:text-[var(--accent)] transition-colors"
                    title="Click to rename meeting"
                  >
                    {activeMeeting.title}
                  </h1>
                )}

                <div className="mt-0.5 flex items-center gap-2.5 text-[11.5px] text-[var(--ink-muted)] flex-wrap">
                  {activeMeeting.duration_sec > 0 && (
                    <span className="font-mono-tabular">{formatTime(activeMeeting.duration_sec)}</span>
                  )}
                  <span className="inline-flex items-center gap-1">
                    <Globe className="w-3 h-3" />
                    {activeMeeting.detected_language || activeMeeting.language}
                  </span>
                  <span className="font-mono-tabular">{activeMeeting.asr_model}</span>
                  {activeMeeting.speaker_count > 0 && (
                    <span className="inline-flex items-center gap-1 text-[var(--ink-secondary)] font-medium">
                      <Users className="w-3 h-3" />
                      {activeMeeting.speaker_count} speaker{activeMeeting.speaker_count > 1 ? 's' : ''}
                    </span>
                  )}
                </div>
              </div>

              {/* Right Controls: Layout Switcher + Re-run + Export */}
              <div className="flex items-center gap-2 shrink-0">
                <div className="hidden lg:flex items-center p-0.5 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-hairline)]">
                  {[
                    { id: 'split', label: 'Split', icon: Columns2 },
                    { id: 'transcript', label: 'Transcript', icon: FileText },
                    { id: 'summary', label: 'Summary', icon: Sparkles },
                  ].map((v) => {
                    const Icon = v.icon;
                    const active = viewMode === v.id;
                    return (
                      <button
                        key={v.id}
                        onClick={() => setViewMode(v.id as typeof viewMode)}
                        className={`px-2.5 py-1 rounded-lg text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                          active
                            ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-2xs'
                            : 'text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5" />
                        <span>{v.label}</span>
                      </button>
                    );
                  })}
                </div>

                {activeMeeting.status === 'completed' && (
                  <button
                    onClick={async () => {
                      const updated = await api.retranscribeMeeting(activeMeeting.id, { reset_checkpoint: true });
                      setActiveMeeting(updated);
                      setPartialSegments([]);
                      refreshMeetings();
                    }}
                    className="p-2 rounded-xl border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[var(--ink-secondary)] cursor-pointer"
                    title="Re-run GPU transcription & speaker diarization"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                  </button>
                )}

                {/* Export Dropdown */}
                <div className="relative" ref={exportMenuRef}>
                  <button
                    disabled={(activeMeeting.utterances?.length ?? 0) === 0}
                    onClick={() => setShowExportMenu((v) => !v)}
                    className="px-3 py-1.5 rounded-xl border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>Export</span>
                    <ChevronDown className="w-3 h-3 text-[var(--ink-muted)]" />
                  </button>

                  {showExportMenu && (
                    <div className="absolute right-0 top-full mt-1.5 z-40 w-52 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-xl p-1.5 space-y-0.5">
                      <button
                        onClick={() => handleExport('md')}
                        className="w-full px-3 py-2 rounded-lg hover:bg-[var(--bg-subtle)] text-left text-[12.5px] flex items-center gap-2 cursor-pointer"
                      >
                        <Sparkles className="w-3.5 h-3.5 text-[var(--accent)]" />
                        <div>
                          <div className="font-medium">Markdown Brief (.md)</div>
                          <div className="text-[10.5px] text-[var(--ink-muted)]">Summary + Full Transcript</div>
                        </div>
                      </button>
                      <button
                        onClick={() => handleExport('txt')}
                        className="w-full px-3 py-2 rounded-lg hover:bg-[var(--bg-subtle)] text-left text-[12.5px] flex items-center gap-2 cursor-pointer"
                      >
                        <FileText className="w-3.5 h-3.5 text-[var(--ink-secondary)]" />
                        <div>
                          <div className="font-medium">Plain Text (.txt)</div>
                          <div className="text-[10.5px] text-[var(--ink-muted)]">Speaker-labeled transcript</div>
                        </div>
                      </button>
                      <button
                        onClick={() => handleExport('srt')}
                        className="w-full px-3 py-2 rounded-lg hover:bg-[var(--bg-subtle)] text-left text-[12.5px] flex items-center gap-2 cursor-pointer"
                      >
                        <Subtitles className="w-3.5 h-3.5 text-[var(--ink-secondary)]" />
                        <div>
                          <div className="font-medium">Subtitles (.srt)</div>
                          <div className="text-[10.5px] text-[var(--ink-muted)]">Word-aligned captions</div>
                        </div>
                      </button>
                      <button
                        onClick={() => handleExport('json')}
                        className="w-full px-3 py-2 rounded-lg hover:bg-[var(--bg-subtle)] text-left text-[12.5px] flex items-center gap-2 cursor-pointer"
                      >
                        <FileCode2 className="w-3.5 h-3.5 text-[var(--ink-secondary)]" />
                        <div>
                          <div className="font-medium">Structured JSON (.json)</div>
                          <div className="text-[10.5px] text-[var(--ink-muted)]">Word timestamps & metadata</div>
                        </div>
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </header>

            {/* Interactive Waveform Audio Player */}
            <WaveformPlayer
              audioUrl={`/api/meetings/${activeMeeting.id}/audio`}
              waveform={activeMeeting.waveform || []}
              durationSec={activeMeeting.duration_sec}
              seekRequest={seekRequest}
              onTimeUpdate={setCurrentTimeSec}
              theme={settings.theme}
            />

            {/* Pipeline Progress Tracker (shown during active/interrupted/failed jobs) */}
            <PipelineProgress
              meeting={activeMeeting}
              partialSegments={partialSegments}
              gpu={systemStatus?.gpu || null}
              onCancel={async () => {
                await api.cancelMeeting(activeMeeting.id);
                showToast('Stopping transcription after current chunk...');
              }}
              onResume={async (resetCheckpoint) => {
                const updated = await api.retranscribeMeeting(activeMeeting.id, {
                  reset_checkpoint: resetCheckpoint,
                });
                setActiveMeeting(updated);
                setPartialSegments([]);
                refreshMeetings();
              }}
            />

            {/* Split / Tabbed Studio Workspace */}
            <div className="flex-1 min-h-0 flex overflow-hidden">
              {(viewMode === 'split' || viewMode === 'transcript') && (
                <div className={viewMode === 'split' ? 'w-[52%] h-full min-w-0' : 'w-full h-full min-w-0'}>
                  <TranscriptPane
                    meeting={activeMeeting}
                    currentTimeSec={currentTimeSec}
                    defaultThreshold={settings.diarization_threshold ?? 0.65}
                    onSeekTo={handleSeekTo}
                    onRenameSpeakers={handleRenameSpeakers}
                    onMergeSpeakers={handleMergeSpeakers}
                    onRediarize={handleRediarize}
                    onUpdateUtterance={handleUpdateUtterance}
                  />
                </div>
              )}

              {(viewMode === 'split' || viewMode === 'summary') && (
                <div className={viewMode === 'split' ? 'w-[48%] h-full min-w-0' : 'w-full h-full min-w-0'}>
                  <SummaryPane
                    meeting={activeMeeting}
                    providers={providers}
                    templates={templates}
                    onRefreshProviders={refreshProviders}
                    onRefreshMeeting={() => loadMeetingDetail(activeMeeting.id)}
                    onOpenProvidersModal={() => openSettings('providers')}
                    onSeekTo={handleSeekTo}
                  />
                </div>
              )}
            </div>
          </>
        )}
      </main>

      {/* Modals */}
      <RecorderModal
        open={recorderOpen}
        onClose={() => setRecorderOpen(false)}
        onMeetingCreated={(m) => {
          refreshMeetings();
          setSelectedId(m.id);
          setActiveMeeting(m);
          setPartialSegments([]);
        }}
      />

      <SettingsModal
        open={settingsOpen}
        initialTab={settingsTab}
        onClose={() => setSettingsOpen(false)}
        settings={settings}
        systemStatus={systemStatus}
        updaterStatus={updaterStatus}
        onUpdaterChange={setUpdaterStatus}
        providers={providers}
        presets={presets}
        onSettingsUpdated={setSettings}
        onProvidersUpdated={refreshProviders}
        onRefreshSystem={refreshSystem}
      />

      {/* Minimalist Toast */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-xl shadow-lg border text-[12.5px] font-medium flex items-center gap-2.5 ${
            toast.kind === 'err'
              ? 'bg-rose-600 border-rose-500 text-white'
              : 'bg-[var(--ink-primary)] border-[var(--border-strong)] text-[var(--bg-surface)]'
          }`}
        >
          <span>{toast.text}</span>
          <button onClick={() => setToast(null)} className="opacity-70 hover:opacity-100 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
