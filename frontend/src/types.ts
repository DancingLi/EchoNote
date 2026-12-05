export interface GpuStatus {
  available: boolean;
  name: string;
  total_mib: number;
  used_mib: number;
  free_mib: number;
  utilization_pct: number;
  temperature_c: number;
}

export interface LocalModelInfo {
  name: string;
  path: string;
  source: string;
  size_gb: number;
}

export interface DiarizationStatus {
  ready: boolean;
  segmentation_ready: boolean;
  embedding_ready: boolean;
  segmentation_path: string;
  embedding_path: string;
  engine: string;
  device: string;
}

export interface RecorderStatus {
  active: boolean;
  mode: string;
  title: string;
  elapsed_sec: number;
  mic_level: number;
  sys_level: number;
  error: string;
}

export interface UpdaterStatus {
  status: 'idle' | 'checking' | 'up_to_date' | 'available' | 'downloading' | 'ready' | 'installing' | 'error';
  current_version: string;
  latest_version: string;
  update_available: boolean;
  repo: string;
  repo_url: string;
  release_url: string;
  release_notes: string;
  published_at: string;
  asset_name: string;
  asset_size: number;
  download_url: string;
  downloaded_path: string;
  downloaded_bytes: number;
  total_bytes: number;
  percent: number;
  checked_at: string;
  error: string;
  is_installed_app: boolean;
}

export interface SystemStatus {
  version: string;
  repo_url: string;
  gpu: GpuStatus;
  local_models: {
    asr: LocalModelInfo[];
    aligner: LocalModelInfo[];
  };
  diarization: DiarizationStatus;
  ffmpeg_ready: boolean;
  ffmpeg_path: string;
  active_meeting_id: string | null;
  recorder: RecorderStatus;
  hotkey_active?: boolean;
  desktop_mode?: boolean;
  tray_active?: boolean;
}

export interface AppSettings {
  asr_model_path: string;
  aligner_model_path: string;
  chunk_seconds: number;
  default_language: string;
  enable_alignment: boolean;
  enable_diarization: boolean;
  diarization_num_speakers: number;
  diarization_threshold: number;
  summary_template: string;
  summary_language: string;
  map_reduce_threshold_chars: number;
  auto_check_updates: boolean;
  close_to_tray: boolean;
  launch_on_startup: boolean;
  theme: 'light' | 'dark';
}

export interface MeetingProgress {
  stage?: string;
  step?: number;
  total_steps?: number;
  percent?: number;
  message?: string;
  chunk_current?: number;
  chunk_total?: number;
}

export interface UtteranceWord {
  text: string;
  start: number;
  end: number;
}

export interface Utterance {
  id: string;
  idx: number;
  start_sec: number;
  end_sec: number;
  speaker_id: string;
  text: string;
  words: UtteranceWord[];
}

export interface SummaryRecord {
  id: string;
  meeting_id: string;
  provider_id: string;
  provider_name: string;
  model_id: string;
  template_id: string;
  custom_prompt: string;
  output_language: string;
  mode: 'single_pass' | 'map_reduce' | string;
  content_md: string;
  created_at: string;
}

export interface QAMessage {
  id: string;
  meeting_id: string;
  role: 'user' | 'assistant';
  content: string;
  model_id: string;
  created_at: string;
}

export interface PartialSegment {
  index: number;
  start_sec: number;
  end_sec: number;
  text: string;
}

export interface MeetingSummaryItem {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  status: 'queued' | 'processing' | 'completed' | 'failed' | 'interrupted' | 'cancelled' | 'pending';
  source_filename: string;
  duration_sec: number;
  language: string;
  detected_language: string;
  asr_model: string;
  chunk_seconds: number;
  diarization_enabled: boolean;
  diarization_num_speakers: number;
  speaker_count: number;
  speaker_map: Record<string, string>;
  progress: MeetingProgress;
  error_message: string;
  summary_count?: number;
  utterance_count?: number;
}

export interface MeetingDetail extends MeetingSummaryItem {
  audio_path: string;
  normalized_wav_path: string;
  waveform: number[];
  utterances: Utterance[];
  summaries: SummaryRecord[];
  qa_messages: QAMessage[];
  partial_segments?: PartialSegment[];
}

export interface ProviderPreset {
  id: string;
  name: string;
  protocol: 'openai_compat' | 'anthropic' | 'gemini' | 'ollama';
  base_url: string;
  key_placeholder: string;
  requires_key: boolean;
  hint: string;
}

export interface ProviderModel {
  id: string;
  name: string;
  owned_by: string;
  is_chat?: boolean;
}

export interface AIProvider {
  id: string;
  name: string;
  preset_id: string;
  protocol: 'openai_compat' | 'anthropic' | 'gemini' | 'ollama';
  base_url: string;
  has_api_key: boolean;
  api_key_masked: string;
  extra_headers: Record<string, string>;
  models: ProviderModel[];
  selected_model: string;
  models_updated_at: string;
  is_default: boolean;
}

export interface SummaryTemplate {
  id: string;
  name: string;
  description: string;
}

export interface AudioDevice {
  index: number;
  name: string;
  channels: number;
  sample_rate: number;
}

export interface AudioDevicesResponse {
  available: boolean;
  error?: string;
  microphones: AudioDevice[];
  loopbacks: AudioDevice[];
  default_mic: number | null;
  default_loopback: number | null;
}
