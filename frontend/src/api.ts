import type {
  AIProvider,
  AppSettings,
  AudioDevicesResponse,
  DiarizationStatus,
  MeetingDetail,
  MeetingSummaryItem,
  ProviderModel,
  ProviderPreset,
  RecorderStatus,
  SummaryTemplate,
  SystemStatus,
  UpdaterStatus,
  Utterance,
} from './types';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      if (data?.detail) msg = String(data.detail);
    } catch {
      const txt = await resp.text();
      if (txt) msg = txt.slice(0, 300);
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  // System & Settings
  getSystemStatus: () => requestJson<SystemStatus>('/api/system/status'),
  getSettings: () => requestJson<AppSettings>('/api/settings'),
  updateSettings: (patch: Partial<AppSettings>) =>
    requestJson<AppSettings>('/api/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),
  downloadDiarization: () =>
    requestJson<DiarizationStatus>('/api/diarization/download', { method: 'POST' }),
  getTemplates: () => requestJson<SummaryTemplate[]>('/api/templates'),

  // Auto-Updater & Desktop Lifecycle
  getUpdaterStatus: () => requestJson<UpdaterStatus>('/api/updater/status'),
  checkForUpdates: () => requestJson<UpdaterStatus>('/api/updater/check', { method: 'POST' }),
  downloadUpdate: () => requestJson<UpdaterStatus>('/api/updater/download', { method: 'POST' }),
  installUpdate: () => requestJson<UpdaterStatus>('/api/updater/install', { method: 'POST' }),
  hideToTray: () => requestJson<{ hidden: boolean }>('/api/app/hide', { method: 'POST' }),
  quitApp: () => requestJson<{ quitting: boolean }>('/api/app/quit', { method: 'POST' }),

  // Meetings
  listMeetings: (q = '') =>
    requestJson<MeetingSummaryItem[]>(`/api/meetings${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  getMeeting: (id: string) => requestJson<MeetingDetail>(`/api/meetings/${id}`),
  uploadMeeting: (form: FormData) =>
    requestJson<MeetingDetail>('/api/meetings/upload', { method: 'POST', body: form }),
  patchMeeting: (id: string, patch: { title?: string; speaker_map?: Record<string, string>; language?: string }) =>
    requestJson<MeetingDetail>(`/api/meetings/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),
  deleteMeeting: (id: string) =>
    requestJson<{ deleted: boolean }>(`/api/meetings/${id}`, { method: 'DELETE' }),
  retranscribeMeeting: (
    id: string,
    opts: {
      language?: string;
      chunk_seconds?: number;
      enable_diarization?: boolean;
      diarization_num_speakers?: number;
      reset_checkpoint?: boolean;
    } = {},
  ) =>
    requestJson<MeetingDetail>(`/api/meetings/${id}/transcribe`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(opts),
    }),
  cancelMeeting: (id: string) =>
    requestJson<{ cancelled: boolean }>(`/api/meetings/${id}/cancel`, { method: 'POST' }),
  rediarizeMeeting: (
    id: string,
    opts: { num_speakers?: number; threshold?: number; enable_diarization?: boolean } = {},
  ) =>
    requestJson<MeetingDetail & { rediarize_elapsed_sec?: number }>(`/api/meetings/${id}/rediarize`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(opts),
    }),
  mergeSpeakers: (id: string, source_speaker_id: string, target_speaker_id: string) =>
    requestJson<MeetingDetail>(`/api/meetings/${id}/speakers/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_speaker_id, target_speaker_id }),
    }),
  patchUtterance: (
    meetingId: string,
    utteranceId: string,
    patch: { text?: string; speaker_id?: string },
  ) =>
    requestJson<Utterance>(`/api/meetings/${meetingId}/utterances/${utteranceId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),
  deleteSummary: (meetingId: string, summaryId: string) =>
    requestJson<{ deleted: boolean }>(`/api/meetings/${meetingId}/summaries/${summaryId}`, {
      method: 'DELETE',
    }),
  clearQa: (meetingId: string) =>
    requestJson<{ cleared: boolean }>(`/api/meetings/${meetingId}/qa`, { method: 'DELETE' }),

  // Recorder
  getRecorderDevices: () => requestJson<AudioDevicesResponse>('/api/recorder/devices'),
  getRecorderStatus: () => requestJson<RecorderStatus>('/api/recorder/status'),
  startRecording: (body: {
    mode: string;
    mic_index?: number | null;
    loopback_index?: number | null;
    title?: string;
  }) =>
    requestJson<RecorderStatus>('/api/recorder/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  stopRecording: (body: {
    auto_transcribe?: boolean;
    language?: string;
    enable_diarization?: boolean;
    diarization_num_speakers?: number;
  }) =>
    requestJson<MeetingDetail>('/api/recorder/stop', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  // Providers & Model Pulling
  getProviderPresets: () => requestJson<ProviderPreset[]>('/api/providers/presets'),
  listProviders: () => requestJson<AIProvider[]>('/api/providers'),
  createProvider: (body: {
    name: string;
    preset_id: string;
    protocol: string;
    base_url: string;
    api_key: string;
    extra_headers?: Record<string, string>;
    models?: ProviderModel[];
    selected_model?: string;
    is_default?: boolean;
  }) =>
    requestJson<AIProvider>('/api/providers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  updateProvider: (
    id: string,
    body: {
      name?: string;
      preset_id?: string;
      protocol?: string;
      base_url?: string;
      api_key?: string;
      extra_headers?: Record<string, string>;
      models?: ProviderModel[];
      selected_model?: string;
      is_default?: boolean;
    },
  ) =>
    requestJson<AIProvider>(`/api/providers/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  deleteProvider: (id: string) =>
    requestJson<{ deleted: boolean }>(`/api/providers/${id}`, { method: 'DELETE' }),
  previewProviderModels: (body: {
    protocol: string;
    base_url: string;
    api_key: string;
    extra_headers?: Record<string, string>;
  }) =>
    requestJson<{ count: number; models: ProviderModel[] }>('/api/providers/preview-models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  fetchProviderModels: (id: string) =>
    requestJson<{ count: number; provider: AIProvider }>(`/api/providers/${id}/fetch-models`, {
      method: 'POST',
    }),
};

export async function consumePostSSE(
  url: string,
  body: unknown,
  onEvent: (data: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let msg = `HTTP ${resp.status}`;
    try {
      const j = await resp.json();
      if (j?.detail) msg = String(j.detail);
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split('\n\n');
    buffer = parts.pop() ?? '';
    for (const part of parts) {
      for (const line of part.split('\n')) {
        const trimmed = line.trim();
        if (!trimmed.startsWith('data:')) continue;
        const payload = trimmed.slice(5).trim();
        if (!payload) continue;
        try {
          onEvent(JSON.parse(payload));
        } catch {
          /* ignore malformed SSE chunk */
        }
      }
    }
  }
}

export function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '00:00';
  const total = Math.floor(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export function parseTimestampToSec(ts: string): number | null {
  const parts = ts.split(':').map((p) => Number(p));
  if (parts.some((n) => !Number.isFinite(n))) return null;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

export function formatRelativeDate(iso: string): string {
  try {
    const d = new Date(iso);
    const diffMs = Date.now() - d.getTime();
    const diffMin = Math.floor(diffMs / 60000);
    if (diffMin < 1) return 'Just now';
    if (diffMin < 60) return `${diffMin}m ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h ago`;
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  } catch {
    return iso.slice(0, 10);
  }
}

export const SPEAKER_PALETTE = [
  { bg: 'bg-blue-500/12', text: 'text-blue-600 dark:text-blue-400', dot: 'bg-blue-500', border: 'border-blue-500/25' },
  { bg: 'bg-emerald-500/12', text: 'text-emerald-600 dark:text-emerald-400', dot: 'bg-emerald-500', border: 'border-emerald-500/25' },
  { bg: 'bg-amber-500/14', text: 'text-amber-700 dark:text-amber-400', dot: 'bg-amber-500', border: 'border-amber-500/25' },
  { bg: 'bg-rose-500/12', text: 'text-rose-600 dark:text-rose-400', dot: 'bg-rose-500', border: 'border-rose-500/25' },
  { bg: 'bg-violet-500/12', text: 'text-violet-600 dark:text-violet-400', dot: 'bg-violet-500', border: 'border-violet-500/25' },
  { bg: 'bg-teal-500/12', text: 'text-teal-600 dark:text-teal-400', dot: 'bg-teal-500', border: 'border-teal-500/25' },
  { bg: 'bg-orange-500/12', text: 'text-orange-600 dark:text-orange-400', dot: 'bg-orange-500', border: 'border-orange-500/25' },
  { bg: 'bg-cyan-500/12', text: 'text-cyan-600 dark:text-cyan-400', dot: 'bg-cyan-500', border: 'border-cyan-500/25' },
];

export function getSpeakerStyle(speakerId: string, allIds: string[]) {
  const idx = Math.max(0, allIds.indexOf(speakerId));
  return SPEAKER_PALETTE[idx % SPEAKER_PALETTE.length];
}
