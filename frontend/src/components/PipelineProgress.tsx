import React from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  Loader2,
  Play,
  RotateCcw,
  Square,
} from 'lucide-react';
import { formatTime } from '../api';
import type { GpuStatus, MeetingDetail, PartialSegment } from '../types';

interface PipelineProgressProps {
  meeting: MeetingDetail;
  partialSegments: PartialSegment[];
  gpu: GpuStatus | null;
  onCancel: () => void;
  onResume: (resetCheckpoint: boolean) => void;
}

const STAGES = [
  { key: 'preparing', label: 'Audio' },
  { key: 'chunking', label: 'Smart Chunks' },
  { key: 'transcribing', label: 'Qwen3-ASR (GPU)' },
  { key: 'aligning', label: 'Timestamps (0.6B)' },
  { key: 'diarizing', label: 'Speakers (CPU)' },
];

export const PipelineProgress: React.FC<PipelineProgressProps> = ({
  meeting,
  partialSegments,
  gpu,
  onCancel,
  onResume,
}) => {
  const isRunning = meeting.status === 'processing' || meeting.status === 'queued';
  const isError = meeting.status === 'failed' || meeting.status === 'interrupted' || meeting.status === 'cancelled';

  if (!isRunning && !isError) return null;

  const progress = meeting.progress || {};
  const pct = Math.round(progress.percent ?? 0);
  const currentStep = progress.step ?? 0;
  const visibleStages = meeting.diarization_enabled ? STAGES : STAGES.slice(0, 4);

  return (
    <div className="mx-5 mt-4 rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-2xs">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            {isRunning ? (
              <Loader2 className="w-4 h-4 text-[var(--accent)] animate-spin shrink-0" />
            ) : (
              <AlertCircle className="w-4 h-4 text-amber-500 shrink-0" />
            )}
            <span className="text-[13.5px] font-semibold text-[var(--ink-primary)]">
              {isRunning
                ? progress.message || 'Running local GPU transcription pipeline...'
                : meeting.status === 'interrupted'
                  ? 'Transcription paused (checkpoints saved)'
                  : 'Transcription did not finish'}
            </span>
          </div>

          {isError && meeting.error_message && (
            <p className="mt-1.5 text-[12px] text-amber-700 dark:text-amber-300 bg-amber-500/10 px-3 py-1.5 rounded-lg">
              {meeting.error_message}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {gpu?.available && isRunning && (
            <div className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[var(--bg-subtle)] text-[11px] font-mono-tabular text-[var(--ink-secondary)]">
              <Cpu className="w-3.5 h-3.5 text-emerald-500" />
              <span>{(gpu.free_mib / 1024).toFixed(1)}G free</span>
            </div>
          )}

          {isRunning ? (
            <button
              onClick={onCancel}
              className="px-3 py-1.5 rounded-lg border border-rose-500/30 bg-rose-500/8 hover:bg-rose-500/15 text-rose-600 dark:text-rose-400 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Square className="w-3 h-3 fill-current" />
              <span>Stop</span>
            </button>
          ) : (
            <div className="flex items-center gap-1.5">
              <button
                onClick={() => onResume(false)}
                className="px-3 py-1.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <Play className="w-3 h-3 fill-current" />
                <span>Resume</span>
              </button>
              <button
                onClick={() => onResume(true)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[var(--ink-secondary)] text-[12px] inline-flex items-center gap-1 cursor-pointer"
                title="Restart from scratch"
              >
                <RotateCcw className="w-3 h-3" />
                <span>Restart</span>
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Progress Bar + Horizontal Stepper */}
      {isRunning && (
        <div className="mt-3.5">
          <div className="flex items-center justify-between text-[11px] text-[var(--ink-muted)] mb-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              {visibleStages.map((s, idx) => {
                const stepNum = idx + 1;
                const done = currentStep > stepNum || progress.stage === 'completed';
                const active = currentStep === stepNum;
                return (
                  <span
                    key={s.key}
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] ${
                      done
                        ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-medium'
                        : active
                          ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                          : 'text-[var(--ink-muted)]'
                    }`}
                  >
                    {done ? (
                      <CheckCircle2 className="w-3 h-3" />
                    ) : active ? (
                      <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)] animate-pulse" />
                    ) : (
                      <span className="w-1.5 h-1.5 rounded-full bg-[var(--border-strong)]" />
                    )}
                    {s.label}
                  </span>
                );
              })}
            </div>
            <span className="font-mono-tabular font-semibold text-[var(--ink-primary)]">{pct}%</span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden">
            <div
              className="h-full bg-[var(--accent)] rounded-full transition-all duration-300"
              style={{ width: `${Math.max(4, pct)}%` }}
            />
          </div>
        </div>
      )}

      {/* Live Streaming Chunk Preview while GPU transcribes */}
      {isRunning && partialSegments.length > 0 && (
        <div className="mt-3.5 pt-3 border-t border-[var(--border-hairline)]">
          <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--ink-muted)] mb-2">
            Live Chunk Preview ({partialSegments.length} completed)
          </div>
          <div className="max-h-36 overflow-y-auto space-y-1.5 pr-1">
            {partialSegments.map((seg) => (
              <div
                key={seg.index}
                className="text-[12.5px] leading-relaxed text-[var(--ink-secondary)] flex gap-2.5"
              >
                <span className="font-mono-tabular text-[11px] text-[var(--ink-muted)] shrink-0 pt-0.5">
                  [{formatTime(seg.start_sec)}]
                </span>
                <span>{seg.text || '(silence)'}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
