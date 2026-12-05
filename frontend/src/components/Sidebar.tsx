import React from 'react';
import {
  ArrowUpCircle,
  AudioWaveform,
  Cpu,
  FileText,
  Loader2,
  Mic,
  Moon,
  Plus,
  Search,
  Settings2,
  Sparkles,
  Sun,
  Trash2,
  Users,
  AlertCircle,
} from 'lucide-react';
import { formatRelativeDate, formatTime } from '../api';
import type { AIProvider, MeetingSummaryItem, SystemStatus, UpdaterStatus } from '../types';

interface SidebarProps {
  meetings: MeetingSummaryItem[];
  selectedId: string | null;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  onSelectMeeting: (id: string | null) => void;
  onNewMeeting: () => void;
  onOpenRecorder: () => void;
  onOpenSettings: (tab?: 'providers' | 'asr' | 'diarization' | 'general' | 'updates') => void;
  onDeleteMeeting: (id: string, e: React.MouseEvent) => void;
  systemStatus: SystemStatus | null;
  updaterStatus: UpdaterStatus | null;
  providers: AIProvider[];
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  meetings,
  selectedId,
  searchQuery,
  onSearchChange,
  onSelectMeeting,
  onNewMeeting,
  onOpenRecorder,
  onOpenSettings,
  onDeleteMeeting,
  systemStatus,
  updaterStatus,
  providers,
  theme,
  onToggleTheme,
}) => {
  const gpu = systemStatus?.gpu;
  const vramUsedPct =
    gpu && gpu.total_mib > 0 ? Math.min(100, Math.round((gpu.used_mib / gpu.total_mib) * 100)) : 0;
  const freeGb = gpu ? (gpu.free_mib / 1024).toFixed(1) : '0.0';
  const totalGb = gpu ? (gpu.total_mib / 1024).toFixed(1) : '8.0';
  const lowVram = Boolean(gpu?.available && gpu.free_mib < 2500);

  return (
    <aside className="w-[286px] shrink-0 h-full flex flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-surface)] select-none">
      {/* Brand Header */}
      <div className="px-4 pt-4 pb-3 flex items-center justify-between">
        <button
          onClick={onNewMeeting}
          className="flex items-center gap-2.5 group cursor-pointer text-left"
          title="EchoNote Home"
        >
          <div className="w-8 h-8 rounded-lg bg-[var(--accent)] text-white flex items-center justify-center shadow-xs group-hover:scale-[1.03] transition-transform">
            <AudioWaveform className="w-4.5 h-4.5" />
          </div>
          <div>
            <div className="text-[14.5px] font-semibold tracking-tight leading-tight">EchoNote</div>
            <div className="text-[11px] text-[var(--ink-muted)] leading-tight">Qwen3-ASR Studio</div>
          </div>
        </button>

        <button
          onClick={onToggleTheme}
          className="w-8 h-8 rounded-lg flex items-center justify-center text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)] transition-colors cursor-pointer"
          title={theme === 'dark' ? 'Switch to Light Studio' : 'Switch to Dark Slate'}
        >
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>
      </div>

      {/* Primary Action Buttons */}
      <div className="px-3.5 pb-3 grid grid-cols-2 gap-2">
        <button
          onClick={onNewMeeting}
          className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white text-[12.5px] font-medium shadow-xs transition-colors cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" />
          <span>Import</span>
        </button>
        <button
          onClick={onOpenRecorder}
          className={`flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg border text-[12.5px] font-medium transition-colors cursor-pointer ${
            systemStatus?.recorder?.active
              ? 'border-rose-500/40 bg-rose-500/10 text-rose-600 dark:text-rose-400 animate-pulse'
              : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] text-[var(--ink-primary)]'
          }`}
        >
          <Mic className="w-3.5 h-3.5" />
          <span>{systemStatus?.recorder?.active ? 'Recording' : 'Record'}</span>
        </button>
      </div>

      {/* Search */}
      <div className="px-3.5 pb-2.5">
        <div className="relative">
          <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search meetings & text..."
            className="w-full pl-8 pr-3 py-1.5 text-[12.5px] rounded-lg bg-[var(--bg-subtle)] border border-transparent focus:border-[var(--accent)] focus:bg-[var(--bg-surface)] outline-none transition-colors placeholder:text-[var(--ink-muted)]"
          />
        </div>
      </div>

      {/* Meetings List */}
      <div className="px-3.5 pb-1.5 flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
        <span>Meetings</span>
        <span className="font-mono-tabular">{meetings.length}</span>
      </div>

      <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1">
        {meetings.length === 0 ? (
          <div className="px-3 py-10 text-center">
            <FileText className="w-7 h-7 mx-auto mb-2 text-[var(--ink-muted)] opacity-50" />
            <p className="text-[12.5px] text-[var(--ink-muted)]">
              {searchQuery ? 'No matching meetings' : 'No meetings yet'}
            </p>
            <p className="text-[11px] text-[var(--ink-muted)] mt-1 opacity-80">
              Drop an audio/video file or start recording.
            </p>
          </div>
        ) : (
          meetings.map((m) => {
            const active = m.id === selectedId;
            const isWorking = m.status === 'processing' || m.status === 'queued';
            const isFailed = m.status === 'failed' || m.status === 'interrupted';
            return (
              <div
                key={m.id}
                onClick={() => onSelectMeeting(m.id)}
                className={`group relative px-3 py-2.5 rounded-xl cursor-pointer transition-all border ${
                  active
                    ? 'bg-[var(--accent-soft)] border-[var(--accent)]/25'
                    : 'bg-transparent border-transparent hover:bg-[var(--bg-subtle)]'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div
                      className={`text-[13px] font-medium truncate leading-snug ${
                        active ? 'text-[var(--accent)]' : 'text-[var(--ink-primary)]'
                      }`}
                    >
                      {m.title}
                    </div>
                  </div>
                  <button
                    onClick={(e) => onDeleteMeeting(m.id, e)}
                    className="opacity-0 group-hover:opacity-100 p-1 -mr-1 -mt-0.5 rounded-md text-[var(--ink-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-all cursor-pointer"
                    title="Delete meeting"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>

                <div className="mt-1.5 flex items-center gap-2 text-[11px] text-[var(--ink-muted)] flex-wrap">
                  <span>{formatRelativeDate(m.created_at)}</span>
                  {m.duration_sec > 0 && (
                    <span className="font-mono-tabular">{formatTime(m.duration_sec)}</span>
                  )}
                  {m.speaker_count > 0 && (
                    <span className="inline-flex items-center gap-0.5 text-[var(--ink-secondary)]">
                      <Users className="w-3 h-3" />
                      {m.speaker_count}
                    </span>
                  )}
                  {(m.summary_count ?? 0) > 0 && (
                    <span
                      className="inline-flex items-center gap-0.5 text-emerald-600 dark:text-emerald-400"
                      title="AI Summary ready"
                    >
                      <Sparkles className="w-3 h-3" />
                    </span>
                  )}
                </div>

                {isWorking && (
                  <div className="mt-2">
                    <div className="flex items-center justify-between text-[10.5px] text-[var(--accent)] mb-1">
                      <span className="inline-flex items-center gap-1 truncate">
                        <Loader2 className="w-3 h-3 animate-spin shrink-0" />
                        {m.progress?.stage === 'queued'
                          ? 'Queued'
                          : m.progress?.stage === 'diarizing'
                            ? 'Speakers'
                            : m.progress?.stage === 'aligning'
                              ? 'Aligning'
                              : 'Transcribing'}
                      </span>
                      <span className="font-mono-tabular">{Math.round(m.progress?.percent ?? 0)}%</span>
                    </div>
                    <div className="h-1 w-full rounded-full bg-[var(--border-hairline)] overflow-hidden">
                      <div
                        className="h-full bg-[var(--accent)] rounded-full transition-all duration-300"
                        style={{ width: `${Math.max(5, m.progress?.percent ?? 0)}%` }}
                      />
                    </div>
                  </div>
                )}

                {isFailed && (
                  <div className="mt-1.5 flex items-center gap-1 text-[10.5px] text-amber-600 dark:text-amber-400">
                    <AlertCircle className="w-3 h-3 shrink-0" />
                    <span className="truncate">
                      {m.status === 'interrupted' ? 'Paused (resumable)' : 'Failed — click to retry'}
                    </span>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Footer Dock: Update Banner, GPU Telemetry & Settings */}
      <div className="p-3 border-t border-[var(--border-hairline)] space-y-2 bg-[var(--bg-surface)]">
        {updaterStatus?.update_available && (
          <button
            onClick={() => onOpenSettings('updates')}
            className="w-full px-3 py-2 rounded-xl bg-[var(--accent-soft)] border border-[var(--accent)]/30 text-[var(--accent)] hover:opacity-90 flex items-center justify-between text-[12px] font-medium transition-opacity cursor-pointer"
          >
            <span className="inline-flex items-center gap-1.5 truncate">
              <ArrowUpCircle className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">
                {updaterStatus.status === 'downloading'
                  ? `Downloading v${updaterStatus.latest_version} (${Math.round(updaterStatus.percent)}%)`
                  : updaterStatus.status === 'ready'
                    ? `Install v${updaterStatus.latest_version}`
                    : `Update v${updaterStatus.latest_version} available`}
              </span>
            </span>
            <span className="text-[11px] font-semibold shrink-0">→</span>
          </button>
        )}

        {/* Live GPU VRAM Gauge */}
        <button
          onClick={() => onOpenSettings('asr')}
          className="w-full p-2.5 rounded-xl bg-[var(--bg-subtle)] hover:bg-[var(--border-hairline)]/60 transition-colors text-left cursor-pointer"
          title="View Local GPU & ASR settings"
        >
          <div className="flex items-center justify-between gap-2 mb-1.5">
            <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--ink-primary)] truncate">
              <Cpu className={`w-3.5 h-3.5 shrink-0 ${gpu?.available ? 'text-emerald-500' : 'text-amber-500'}`} />
              <span className="truncate">
                {gpu?.available ? gpu.name.replace('NVIDIA GeForce ', '').replace(' Laptop GPU', '') : 'No CUDA GPU'}
              </span>
            </span>
            <span
              className={`text-[10.5px] font-mono-tabular shrink-0 ${
                lowVram ? 'text-amber-600 dark:text-amber-400 font-medium' : 'text-[var(--ink-muted)]'
              }`}
            >
              {freeGb}/{totalGb}G free
            </span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-[var(--border-hairline)] overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-500 ${
                lowVram ? 'bg-amber-500' : 'bg-emerald-500'
              }`}
              style={{ width: `${vramUsedPct}%` }}
            />
          </div>
        </button>

        {/* Settings & AI Providers Button */}
        <button
          onClick={() => onOpenSettings('providers')}
          className="w-full px-3 py-2 rounded-xl border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] flex items-center justify-between text-[12.5px] font-medium text-[var(--ink-primary)] transition-colors cursor-pointer"
        >
          <span className="inline-flex items-center gap-2">
            <Settings2 className="w-4 h-4 text-[var(--ink-secondary)]" />
            <span>AI Providers & Settings</span>
          </span>
          <span className="px-1.5 py-0.5 rounded-md text-[10.5px] font-mono-tabular bg-[var(--bg-subtle)] text-[var(--ink-secondary)]">
            {providers.length} API
          </span>
        </button>
      </div>
    </aside>
  );
};
