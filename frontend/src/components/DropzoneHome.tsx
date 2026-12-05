import React, { useRef, useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Globe,
  Layers,
  Mic,
  Sparkles,
  Upload,
  Users,
  AlertTriangle,
} from 'lucide-react';
import type { AIProvider, AppSettings, SystemStatus } from '../types';

interface DropzoneHomeProps {
  settings: AppSettings;
  systemStatus: SystemStatus | null;
  providers: AIProvider[];
  onUploadFile: (
    file: File,
    opts: {
      language: string;
      chunkSeconds: number;
      enableDiarization: boolean;
      numSpeakers: number;
    },
  ) => void;
  onOpenRecorder: () => void;
  onOpenSettings: (tab?: 'providers' | 'asr' | 'diarization') => void;
  isUploading: boolean;
}

const LANGUAGES = ['Auto', 'Chinese', 'English', 'Cantonese', 'Japanese', 'Korean'];
const CHUNK_PRESETS = [
  { value: 60, label: '60s · Extra Safe' },
  { value: 90, label: '90s · Balanced' },
  { value: 120, label: '120s · Faster' },
  { value: 180, label: '180s · Long' },
];

export const DropzoneHome: React.FC<DropzoneHomeProps> = ({
  settings,
  systemStatus,
  providers,
  onUploadFile,
  onOpenRecorder,
  onOpenSettings,
  isUploading,
}) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [language, setLanguage] = useState(settings.default_language || 'Auto');
  const [chunkSeconds, setChunkSeconds] = useState(settings.chunk_seconds || 90);
  const [enableDiarization, setEnableDiarization] = useState(settings.enable_diarization ?? true);
  const [numSpeakers, setNumSpeakers] = useState(settings.diarization_num_speakers ?? 0);

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    onUploadFile(files[0], { language, chunkSeconds, enableDiarization, numSpeakers });
  };

  const asrReady = (systemStatus?.local_models?.asr?.length ?? 0) > 0;
  const alignerReady = (systemStatus?.local_models?.aligner?.length ?? 0) > 0;
  const diarReady = Boolean(systemStatus?.diarization?.ready);
  const gpu = systemStatus?.gpu;

  return (
    <div className="h-full overflow-y-auto flex flex-col items-center justify-center px-8 py-10">
      <div className="w-full max-w-3xl">
        {/* Clean Editorial Header */}
        <div className="text-center mb-7">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[var(--bg-surface)] border border-[var(--border-hairline)] text-[11.5px] text-[var(--ink-secondary)] mb-3.5 shadow-2xs">
            <span className="w-2 h-2 rounded-full bg-emerald-500" />
            <span>100% Local GPU Transcription · Zero Audio Uploads</span>
          </div>
          <h1 className="text-[28px] font-semibold tracking-tight text-[var(--ink-primary)] leading-tight">
            Turn any meeting into structured knowledge
          </h1>
          <p className="mt-2 text-[14px] text-[var(--ink-secondary)] max-w-xl mx-auto">
            Powered locally by <span className="font-medium text-[var(--ink-primary)]">Qwen3-ASR 1.7B</span> &{' '}
            <span className="font-medium text-[var(--ink-primary)]">ForcedAligner 0.6B</span> with 8GB VRAM-safe chunking,
            CPU speaker diarization, and your own AI summarizer models.
          </p>
        </div>

        {/* Architectural Dropzone */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            handleFiles(e.dataTransfer.files);
          }}
          className={`relative rounded-2xl border-2 border-dashed transition-all p-9 text-center bg-[var(--bg-surface)] ${
            dragging
              ? 'border-[var(--accent)] bg-[var(--accent-soft)] scale-[1.005]'
              : 'border-[var(--border-strong)] hover:border-[var(--accent)]/60'
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            accept="audio/*,video/*,.mp3,.wav,.m4a,.flac,.ogg,.aac,.mp4,.mov,.mkv,.webm"
            className="hidden"
            onChange={(e) => {
              handleFiles(e.target.files);
              e.target.value = '';
            }}
          />

          <div className="w-12 h-12 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center mx-auto mb-4">
            <Upload className="w-5.5 h-5.5" />
          </div>
          <div className="text-[16px] font-semibold text-[var(--ink-primary)]">
            {isUploading ? 'Uploading & starting GPU pipeline...' : 'Drop meeting audio or video here'}
          </div>
          <p className="text-[12.5px] text-[var(--ink-muted)] mt-1">
            MP3, WAV, M4A, FLAC, OGG, MP4, MOV, MKV, WEBM · Long recordings auto-chunked at quiet pauses
          </p>

          <div className="mt-5 flex items-center justify-center gap-3 flex-wrap">
            <button
              disabled={isUploading}
              onClick={() => inputRef.current?.click()}
              className="px-5 py-2.5 rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-white text-[13px] font-medium shadow-xs transition-colors cursor-pointer"
            >
              Choose Audio / Video File
            </button>
            <button
              disabled={isUploading}
              onClick={onOpenRecorder}
              className="px-5 py-2.5 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] text-[var(--ink-primary)] text-[13px] font-medium inline-flex items-center gap-2 transition-colors cursor-pointer"
            >
              <Mic className="w-4 h-4 text-rose-500" />
              <span>Record Live Meeting (System + Mic)</span>
            </button>
          </div>
        </div>

        {/* Inline Pre-Transcription Options Bar */}
        <div className="mt-4 p-4 rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] grid grid-cols-1 md:grid-cols-3 gap-3.5">
          {/* Language */}
          <div>
            <label className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1.5">
              <Globe className="w-3.5 h-3.5 text-[var(--ink-muted)]" />
              <span>Language</span>
            </label>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-full px-3 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] text-[var(--ink-primary)] outline-none focus:border-[var(--accent)] cursor-pointer"
            >
              {LANGUAGES.map((l) => (
                <option key={l} value={l}>
                  {l === 'Auto' ? 'Auto Detect (ZH/EN/52 langs)' : l}
                </option>
              ))}
            </select>
          </div>

          {/* 8GB VRAM Chunk Size */}
          <div>
            <label className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1.5">
              <Layers className="w-3.5 h-3.5 text-[var(--ink-muted)]" />
              <span>8GB GPU Chunk Window</span>
            </label>
            <select
              value={chunkSeconds}
              onChange={(e) => setChunkSeconds(Number(e.target.value))}
              className="w-full px-3 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] text-[var(--ink-primary)] outline-none focus:border-[var(--accent)] cursor-pointer"
            >
              {CHUNK_PRESETS.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </div>

          {/* Speaker Diarization */}
          <div>
            <label className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1.5">
              <Users className="w-3.5 h-3.5 text-[var(--ink-muted)]" />
              <span>Speaker Diarization</span>
            </label>
            <div className="flex gap-1.5">
              <select
                value={enableDiarization ? String(numSpeakers) : 'off'}
                onChange={(e) => {
                  if (e.target.value === 'off') {
                    setEnableDiarization(false);
                  } else {
                    setEnableDiarization(true);
                    setNumSpeakers(Number(e.target.value));
                  }
                }}
                className="w-full px-3 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] text-[var(--ink-primary)] outline-none focus:border-[var(--accent)] cursor-pointer"
              >
                <option value="0">On · Auto Detect Speakers</option>
                <option value="2">On · 2 Speakers</option>
                <option value="3">On · 3 Speakers</option>
                <option value="4">On · 4 Speakers</option>
                <option value="5">On · 5 Speakers</option>
                <option value="6">On · 6 Speakers</option>
                <option value="off">Off · Transcript Only</option>
              </select>
            </div>
          </div>
        </div>

        {/* Three Clean Status Cards */}
        <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
          <button
            onClick={() => onOpenSettings('asr')}
            className="p-3.5 rounded-xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] hover:border-[var(--border-strong)] text-left transition-colors cursor-pointer"
          >
            <div className="flex items-center justify-between mb-1">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold">
                <Cpu className="w-3.5 h-3.5 text-[var(--accent)]" />
                Local Qwen3 GPU
              </span>
              {asrReady && gpu?.available ? (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
              ) : (
                <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
              )}
            </div>
            <div className="text-[11.5px] text-[var(--ink-muted)] leading-snug">
              {asrReady
                ? `ASR 1.7B${alignerReady ? ' + Aligner 0.6B' : ''} · Sequential VRAM guard`
                : 'Configure local model paths'}
            </div>
          </button>

          <button
            onClick={() => onOpenSettings('diarization')}
            className="p-3.5 rounded-xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] hover:border-[var(--border-strong)] text-left transition-colors cursor-pointer"
          >
            <div className="flex items-center justify-between mb-1">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold">
                <Users className="w-3.5 h-3.5 text-emerald-500" />
                Speaker Diarization
              </span>
              {diarReady ? (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
              ) : (
                <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
              )}
            </div>
            <div className="text-[11.5px] text-[var(--ink-muted)] leading-snug">
              {diarReady
                ? 'Pyannote 3.0 + CAM++ ZH/EN (0 MiB GPU)'
                : 'Click to download ~35MB ONNX models'}
            </div>
          </button>

          <button
            onClick={() => onOpenSettings('providers')}
            className="p-3.5 rounded-xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] hover:border-[var(--border-strong)] text-left transition-colors cursor-pointer"
          >
            <div className="flex items-center justify-between mb-1">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold">
                <Sparkles className="w-3.5 h-3.5 text-violet-500" />
                AI Summarizer Hub
              </span>
              {providers.length > 0 ? (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
              ) : (
                <span className="text-[10.5px] font-medium text-[var(--accent)]">Setup →</span>
              )}
            </div>
            <div className="text-[11.5px] text-[var(--ink-muted)] leading-snug">
              {providers.length > 0
                ? `${providers.length} provider${providers.length > 1 ? 's' : ''} · Live model pull ready`
                : 'Add API key or relay & pull models'}
            </div>
          </button>
        </div>
      </div>
    </div>
  );
};
