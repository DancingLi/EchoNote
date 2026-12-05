import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowUpCircle,
  Check,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Keyboard,
  Loader2,
  Plus,
  Power,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Star,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import { api } from '../api';
import type {
  AIProvider,
  AppSettings,
  ProviderModel,
  ProviderPreset,
  SystemStatus,
  UpdaterStatus,
} from '../types';

interface SettingsModalProps {
  open: boolean;
  initialTab: 'providers' | 'asr' | 'diarization' | 'general' | 'updates';
  onClose: () => void;
  settings: AppSettings;
  systemStatus: SystemStatus | null;
  updaterStatus: UpdaterStatus | null;
  onUpdaterChange: (u: UpdaterStatus) => void;
  providers: AIProvider[];
  presets: ProviderPreset[];
  onSettingsUpdated: (s: AppSettings) => void;
  onProvidersUpdated: () => Promise<void>;
  onRefreshSystem: () => Promise<void>;
}

export const SettingsModal: React.FC<SettingsModalProps> = ({
  open,
  initialTab,
  onClose,
  settings,
  systemStatus,
  updaterStatus,
  onUpdaterChange,
  providers,
  presets,
  onSettingsUpdated,
  onProvidersUpdated,
  onRefreshSystem,
}) => {
  const [tab, setTab] = useState<'providers' | 'asr' | 'diarization' | 'general' | 'updates'>(initialTab);

  // Provider editor state
  const [editingProviderId, setEditingProviderId] = useState<string | null>(null);
  const [pName, setPName] = useState('');
  const [pPreset, setPPreset] = useState('openai');
  const [pProtocol, setPProtocol] = useState<'openai_compat' | 'anthropic' | 'gemini' | 'ollama'>('openai_compat');
  const [pBaseUrl, setPBaseUrl] = useState('https://api.openai.com/v1');
  const [pApiKey, setPApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [pHeadersText, setPHeadersText] = useState('');
  const [pModels, setPModels] = useState<ProviderModel[]>([]);
  const [pSelectedModel, setPSelectedModel] = useState('');
  const [pIsDefault, setPIsDefault] = useState(false);
  const [manualModelInput, setManualModelInput] = useState('');
  const [modelSearch, setModelSearch] = useState('');
  const [pulling, setPulling] = useState(false);
  const [savingProvider, setSavingProvider] = useState(false);
  const [providerMsg, setProviderMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  // Local settings draft
  const [draftSettings, setDraftSettings] = useState<AppSettings>(settings);
  const [savingSettings, setSavingSettings] = useState(false);
  const [downloadingDiar, setDownloadingDiar] = useState(false);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
      setDraftSettings(settings);
      setProviderMsg(null);
      api
        .getSettings()
        .then((fresh) => {
          setDraftSettings(fresh);
          onSettingsUpdated(fresh);
        })
        .catch(() => {});
      if (providers.length > 0 && !editingProviderId) {
        loadProviderIntoEditor(providers[0]);
      } else if (providers.length === 0) {
        applyPreset(presets[0] || null);
      }
    }
  }, [open, initialTab]);

  const loadProviderIntoEditor = (p: AIProvider) => {
    setEditingProviderId(p.id);
    setPName(p.name);
    setPPreset(p.preset_id);
    setPProtocol(p.protocol);
    setPBaseUrl(p.base_url);
    setPApiKey(''); // Leave empty so saved key isn't echoed; typing overwrites
    setPHeadersText(
      p.extra_headers && Object.keys(p.extra_headers).length > 0
        ? JSON.stringify(p.extra_headers, null, 2)
        : '',
    );
    setPModels(p.models || []);
    setPSelectedModel(p.selected_model || '');
    setPIsDefault(p.is_default);
    setProviderMsg(null);
  };

  const applyPreset = (preset: ProviderPreset | null) => {
    setEditingProviderId(null);
    setPName(preset?.name || 'Custom Provider');
    setPPreset(preset?.id || 'custom');
    setPProtocol(preset?.protocol || 'openai_compat');
    setPBaseUrl(preset?.base_url || 'https://api.openai.com/v1');
    setPApiKey('');
    setPHeadersText('');
    setPModels([]);
    setPSelectedModel('');
    setPIsDefault(providers.length === 0);
    setProviderMsg(null);
  };

  const parseExtraHeaders = (): Record<string, string> => {
    if (!pHeadersText.trim()) return {};
    try {
      const parsed = JSON.parse(pHeadersText);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const out: Record<string, string> = {};
        for (const [k, v] of Object.entries(parsed)) out[String(k)] = String(v);
        return out;
      }
    } catch {
      throw new Error('Custom headers must be valid JSON, e.g. {"HTTP-Referer": "https://echonote.local"}');
    }
    return {};
  };

  const handlePullModels = async () => {
    setPulling(true);
    setProviderMsg(null);
    try {
      const extraHeaders = parseExtraHeaders();
      if (editingProviderId && !pApiKey.trim()) {
        // Use saved key via server endpoint
        const res = await api.fetchProviderModels(editingProviderId);
        const list = res.provider?.models || [];
        setPModels(list);
        if (!pSelectedModel && list.length > 0) setPSelectedModel(list[0].id);
        await onProvidersUpdated();
        setProviderMsg({ kind: 'ok', text: `Pulled ${list.length} available models from ${pName}.` });
      } else {
        const res = await api.previewProviderModels({
          protocol: pProtocol,
          base_url: pBaseUrl.trim(),
          api_key: pApiKey.trim(),
          extra_headers: extraHeaders,
        });
        setPModels(res.models);
        if ((!pSelectedModel || !res.models.some((m) => m.id === pSelectedModel)) && res.models.length > 0) {
          setPSelectedModel(res.models[0].id);
        }
        setProviderMsg({ kind: 'ok', text: `Successfully pulled ${res.count} available models! Select one below and Save.` });
      }
    } catch (err) {
      setProviderMsg({ kind: 'err', text: err instanceof Error ? err.message : String(err) });
    } finally {
      setPulling(false);
    }
  };

  const handleSaveProvider = async () => {
    setSavingProvider(true);
    setProviderMsg(null);
    try {
      const extraHeaders = parseExtraHeaders();
      if (!pBaseUrl.trim()) throw new Error('Base URL is required.');
      let saved: AIProvider;
      if (editingProviderId) {
        saved = await api.updateProvider(editingProviderId, {
          name: pName.trim() || 'AI Provider',
          preset_id: pPreset,
          protocol: pProtocol,
          base_url: pBaseUrl.trim(),
          ...(pApiKey.trim() ? { api_key: pApiKey.trim() } : {}),
          extra_headers: extraHeaders,
          models: pModels,
          selected_model: pSelectedModel.trim(),
          is_default: pIsDefault,
        });
      } else {
        saved = await api.createProvider({
          name: pName.trim() || 'AI Provider',
          preset_id: pPreset,
          protocol: pProtocol,
          base_url: pBaseUrl.trim(),
          api_key: pApiKey.trim(),
          extra_headers: extraHeaders,
          models: pModels,
          selected_model: pSelectedModel.trim(),
          is_default: pIsDefault,
        });
      }
      await onProvidersUpdated();
      loadProviderIntoEditor(saved);
      setProviderMsg({ kind: 'ok', text: `Saved "${saved.name}".` });
    } catch (err) {
      setProviderMsg({ kind: 'err', text: err instanceof Error ? err.message : String(err) });
    } finally {
      setSavingProvider(false);
    }
  };

  const handleDeleteProvider = async (id: string) => {
    await api.deleteProvider(id);
    await onProvidersUpdated();
    if (editingProviderId === id) {
      applyPreset(presets[0] || null);
    }
  };

  const handleAddManualModel = () => {
    const id = manualModelInput.trim();
    if (!id) return;
    if (!pModels.some((m) => m.id === id)) {
      setPModels([{ id, name: id, owned_by: 'manual', is_chat: true }, ...pModels]);
    }
    setPSelectedModel(id);
    setManualModelInput('');
  };

  const handleSaveSettings = async (patch: Partial<AppSettings>) => {
    const next = { ...draftSettings, ...patch };
    setDraftSettings(next);
    setSavingSettings(true);
    try {
      const updated = await api.updateSettings(patch);
      setDraftSettings(updated);
      onSettingsUpdated(updated);
    } catch {
      setDraftSettings(settings);
    } finally {
      setSavingSettings(false);
    }
  };

  const visibleModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase();
    if (!q) return pModels;
    return pModels.filter((m) => m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q));
  }, [pModels, modelSearch]);

  if (!open) return null;

  const editingExisting = providers.find((p) => p.id === editingProviderId) || null;
  const localAsr = systemStatus?.local_models?.asr || [];
  const localAligner = systemStatus?.local_models?.aligner || [];
  const diar = systemStatus?.diarization;

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-4xl h-[82vh] max-h-[760px] rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] shadow-2xl flex flex-col overflow-hidden">
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-[var(--border-hairline)] flex items-center justify-between shrink-0">
          <div className="flex items-center gap-6">
            <h2 className="text-[15.5px] font-semibold">Settings</h2>
            <div className="flex items-center gap-1 bg-[var(--bg-subtle)] p-1 rounded-xl">
              {[
                { id: 'providers', label: 'AI Providers', icon: KeyRound },
                { id: 'asr', label: 'Qwen3 & GPU', icon: Cpu },
                { id: 'diarization', label: 'Diarization', icon: Users },
                { id: 'general', label: 'General', icon: SlidersHorizontal },
                { id: 'updates', label: 'Updates', icon: ArrowUpCircle },
              ].map((t) => {
                const Icon = t.icon;
                const active = tab === t.id;
                return (
                  <button
                    key={t.id}
                    onClick={() => setTab(t.id as typeof tab)}
                    className={`px-3 py-1.5 rounded-lg text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-2xs'
                        : 'text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    <span>{t.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-hidden">
          {tab === 'providers' && (
            <div className="h-full flex">
              {/* Left Rail: Saved Providers + Quick Presets */}
              <div className="w-[248px] shrink-0 border-r border-[var(--border-hairline)] bg-[var(--bg-app)]/50 p-3 flex flex-col overflow-y-auto">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                    Saved Providers ({providers.length})
                  </span>
                  <button
                    onClick={() => applyPreset(presets.find((p) => p.id === 'custom') || null)}
                    className="p-1 rounded-md hover:bg-[var(--bg-subtle)] text-[var(--accent)] cursor-pointer"
                    title="Add new provider"
                  >
                    <Plus className="w-3.5 h-3.5" />
                  </button>
                </div>

                <div className="space-y-1 mb-4">
                  {providers.map((p) => (
                    <div
                      key={p.id}
                      onClick={() => loadProviderIntoEditor(p)}
                      className={`group px-2.5 py-2 rounded-xl border cursor-pointer flex items-center justify-between gap-2 transition-colors ${
                        editingProviderId === p.id
                          ? 'bg-[var(--accent-soft)] border-[var(--accent)]/30 text-[var(--accent)]'
                          : 'bg-[var(--bg-surface)] border-[var(--border-hairline)] hover:border-[var(--border-strong)]'
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="text-[12.5px] font-medium truncate flex items-center gap-1">
                          {p.is_default && <Star className="w-3 h-3 fill-amber-400 text-amber-400 shrink-0" />}
                          <span className="truncate">{p.name}</span>
                        </div>
                        <div className="text-[10.5px] text-[var(--ink-muted)] truncate font-mono-tabular">
                          {p.models?.length || 0} models · {p.selected_model || 'unset'}
                        </div>
                      </div>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDeleteProvider(p.id);
                        }}
                        className="opacity-0 group-hover:opacity-100 p-1 rounded text-[var(--ink-muted)] hover:text-rose-500 cursor-pointer"
                        title="Remove provider"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))}
                  {providers.length === 0 && (
                    <div className="text-[11.5px] text-[var(--ink-muted)] px-2 py-2">
                      Pick a preset below to add your first AI provider.
                    </div>
                  )}
                </div>

                <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)] mb-2">
                  Quick Add Preset
                </div>
                <div className="grid grid-cols-1 gap-1">
                  {presets.map((pr) => (
                    <button
                      key={pr.id}
                      onClick={() => applyPreset(pr)}
                      className="px-2.5 py-1.5 rounded-lg text-left hover:bg-[var(--bg-surface)] border border-transparent hover:border-[var(--border-hairline)] transition-colors cursor-pointer"
                    >
                      <div className="text-[12px] font-medium text-[var(--ink-primary)]">{pr.name}</div>
                      <div className="text-[10.5px] text-[var(--ink-muted)] truncate">{pr.hint}</div>
                    </button>
                  ))}
                </div>
              </div>

              {/* Right Panel: Provider Config + Live Model Pulling */}
              <div className="flex-1 overflow-y-auto p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-[14.5px] font-semibold">
                      {editingExisting ? `Edit ${editingExisting.name}` : 'Add AI Model Provider'}
                    </h3>
                    <p className="text-[12px] text-[var(--ink-muted)]">
                      Supports official API keys, subscription relays/proxies (One-API / New-API), and local Ollama / LM Studio.
                    </p>
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--ink-secondary)] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={pIsDefault}
                      onChange={(e) => setPIsDefault(e.target.checked)}
                      className="rounded accent-[var(--accent)]"
                    />
                    <span>Default</span>
                  </label>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1">
                      Display Name
                    </label>
                    <input
                      type="text"
                      value={pName}
                      onChange={(e) => setPName(e.target.value)}
                      placeholder="e.g. OpenAI / My Claude Relay"
                      className="w-full px-3 py-1.5 rounded-lg text-[13px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1">
                      API Protocol
                    </label>
                    <select
                      value={pProtocol}
                      onChange={(e) => setPProtocol(e.target.value as typeof pProtocol)}
                      className="w-full px-3 py-1.5 rounded-lg text-[13px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none cursor-pointer"
                    >
                      <option value="openai_compat">OpenAI Compatible (/v1/models & chat)</option>
                      <option value="anthropic">Anthropic Claude (/v1/models & messages)</option>
                      <option value="gemini">Google Gemini (/v1beta/models)</option>
                      <option value="ollama">Ollama Local (/api/tags & chat)</option>
                    </select>
                  </div>
                </div>

                <div>
                  <label className="block text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1">
                    API Base URL
                  </label>
                  <input
                    type="text"
                    value={pBaseUrl}
                    onChange={(e) => setPBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="w-full px-3 py-1.5 rounded-lg text-[12.5px] font-mono-tabular bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                  />
                </div>

                <div>
                  <label className="block text-[11.5px] font-medium text-[var(--ink-secondary)] mb-1">
                    API Key / Subscription Token
                    {editingExisting?.has_api_key && (
                      <span className="ml-2 font-mono-tabular text-[11px] text-emerald-600 dark:text-emerald-400">
                        (Saved: {editingExisting.api_key_masked} — leave blank to keep)
                      </span>
                    )}
                  </label>
                  <div className="relative">
                    <input
                      type={showKey ? 'text' : 'password'}
                      value={pApiKey}
                      onChange={(e) => setPApiKey(e.target.value)}
                      placeholder={editingExisting?.has_api_key ? 'Leave blank to keep saved key' : 'sk-...'}
                      className="w-full pl-3 pr-9 py-1.5 rounded-lg text-[12.5px] font-mono-tabular bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => setShowKey((v) => !v)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                    >
                      {showKey ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    </button>
                  </div>
                </div>

                {/* Live Fetch Available Models Section */}
                <div className="p-3.5 rounded-xl bg-[var(--bg-app)] border border-[var(--border-hairline)] space-y-3">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div>
                      <div className="text-[12.5px] font-semibold text-[var(--ink-primary)]">
                        Available Models ({pModels.length})
                      </div>
                      <div className="text-[11px] text-[var(--ink-muted)]">
                        Pull live model catalog directly from this provider and pick your preferred default.
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={pulling || !pBaseUrl.trim()}
                      onClick={handlePullModels}
                      className="px-3.5 py-1.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-white text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                    >
                      {pulling ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                      <span>{pulling ? 'Pulling Models...' : 'Fetch Available Models'}</span>
                    </button>
                  </div>

                  {pModels.length > 0 && (
                    <div className="space-y-2">
                      <div className="relative">
                        <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
                        <input
                          type="text"
                          value={modelSearch}
                          onChange={(e) => setModelSearch(e.target.value)}
                          placeholder="Search fetched models (e.g. gpt-4.1, claude, gemini, deepseek)..."
                          className="w-full pl-8 pr-3 py-1.5 rounded-lg text-[12px] bg-[var(--bg-surface)] border border-[var(--border-hairline)] outline-none focus:border-[var(--accent)]"
                        />
                      </div>
                      <div className="max-h-36 overflow-y-auto flex flex-wrap gap-1.5 p-1">
                        {visibleModels.slice(0, 120).map((m) => {
                          const selected = m.id === pSelectedModel;
                          return (
                            <button
                              key={m.id}
                              type="button"
                              onClick={() => setPSelectedModel(m.id)}
                              className={`px-2.5 py-1 rounded-lg text-[11.5px] font-mono-tabular border inline-flex items-center gap-1 transition-colors cursor-pointer ${
                                selected
                                  ? 'bg-[var(--accent)] border-[var(--accent)] text-white font-medium'
                                  : 'bg-[var(--bg-surface)] border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--accent)]/50'
                              }`}
                            >
                              {selected && <Check className="w-3 h-3" />}
                              <span>{m.id}</span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {/* Manual Model Fallback */}
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={manualModelInput}
                      onChange={(e) => setManualModelInput(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), handleAddManualModel())}
                      placeholder="Or add a model ID manually (e.g. deepseek-reasoner)"
                      className="flex-1 px-2.5 py-1.5 rounded-lg text-[12px] font-mono-tabular bg-[var(--bg-surface)] border border-[var(--border-hairline)] outline-none focus:border-[var(--accent)]"
                    />
                    <button
                      type="button"
                      onClick={handleAddManualModel}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] text-[12px] font-medium cursor-pointer"
                    >
                      Add
                    </button>
                  </div>
                </div>

                {/* Optional Extra Headers */}
                <details className="text-[12px]">
                  <summary className="cursor-pointer text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]">
                    Advanced: Custom HTTP Headers (optional JSON)
                  </summary>
                  <textarea
                    value={pHeadersText}
                    onChange={(e) => setPHeadersText(e.target.value)}
                    rows={2}
                    placeholder='{"X-Title": "EchoNote"}'
                    className="mt-2 w-full px-3 py-1.5 rounded-lg font-mono-tabular text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                  />
                </details>

                {providerMsg && (
                  <div
                    className={`px-3 py-2 rounded-lg text-[12px] ${
                      providerMsg.kind === 'ok'
                        ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
                        : 'bg-rose-500/10 text-rose-600 dark:text-rose-400'
                    }`}
                  >
                    {providerMsg.text}
                  </div>
                )}

                <div className="flex justify-end gap-2 pt-1">
                  <button
                    disabled={savingProvider}
                    onClick={handleSaveProvider}
                    className="px-5 py-2 rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-white text-[13px] font-medium cursor-pointer"
                  >
                    {savingProvider ? 'Saving...' : editingExisting ? 'Save Provider Changes' : 'Save Provider'}
                  </button>
                </div>
              </div>
            </div>
          )}

          {tab === 'asr' && (
            <div className="h-full overflow-y-auto p-6 space-y-5 max-w-2xl">
              {/* GPU Card */}
              <div className="p-4 rounded-xl bg-[var(--bg-app)] border border-[var(--border-hairline)]">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[13.5px] font-semibold flex items-center gap-2">
                    <Cpu className="w-4 h-4 text-[var(--accent)]" />
                    {systemStatus?.gpu?.name || 'NVIDIA GPU'}
                  </span>
                  <span className="font-mono-tabular text-[12px] text-emerald-600 dark:text-emerald-400 font-medium">
                    {systemStatus?.gpu?.available
                      ? `${(systemStatus.gpu.free_mib / 1024).toFixed(1)} GB free / ${(systemStatus.gpu.total_mib / 1024).toFixed(1)} GB`
                      : 'Unavailable'}
                  </span>
                </div>
                <p className="text-[12px] text-[var(--ink-secondary)] leading-relaxed">
                  <strong>8GB VRAM Protection Active:</strong> Audio is split into pause-aware chunks before GPU inference.{' '}
                  <code>Qwen3-ASR-1.7B</code> runs in <code>bfloat16</code> with batch size 1 and is completely unloaded from VRAM
                  before loading <code>Qwen3-ForcedAligner-0.6B</code>. If any chunk encounters CUDA OOM, EchoNote automatically
                  bisects it at a quiet pause and retries.
                </p>
              </div>

              {/* Installed Models */}
              <div className="space-y-3">
                <div>
                  <label className="block text-[12px] font-semibold text-[var(--ink-primary)] mb-1">
                    ASR Transcription Model
                  </label>
                  {localAsr.length > 0 ? (
                    <select
                      value={draftSettings.asr_model_path}
                      onChange={(e) => handleSaveSettings({ asr_model_path: e.target.value })}
                      className="w-full px-3 py-2 rounded-xl text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                    >
                      {localAsr.map((m) => (
                        <option key={m.path} value={m.path}>
                          {m.name} ({m.size_gb} GB) — {m.source}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type="text"
                      value={draftSettings.asr_model_path}
                      onChange={(e) => setDraftSettings({ ...draftSettings, asr_model_path: e.target.value })}
                      onBlur={() => handleSaveSettings({ asr_model_path: draftSettings.asr_model_path })}
                      className="w-full px-3 py-2 rounded-xl text-[12px] font-mono-tabular bg-[var(--bg-subtle)] border border-[var(--border-hairline)]"
                    />
                  )}
                </div>

                <div>
                  <label className="block text-[12px] font-semibold text-[var(--ink-primary)] mb-1">
                    Forced Aligner Model (Word-Level Timestamps)
                  </label>
                  {localAligner.length > 0 ? (
                    <select
                      value={draftSettings.aligner_model_path}
                      onChange={(e) => handleSaveSettings({ aligner_model_path: e.target.value })}
                      className="w-full px-3 py-2 rounded-xl text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                    >
                      {localAligner.map((m) => (
                        <option key={m.path} value={m.path}>
                          {m.name} ({m.size_gb} GB) — {m.source}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <div className="text-[12px] text-[var(--ink-muted)]">Not found</div>
                  )}
                </div>
              </div>

              {/* Chunk Window Slider */}
              <div className="p-4 rounded-xl border border-[var(--border-hairline)] space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[12.5px] font-semibold">Default Chunk Duration (Pause-Aware)</span>
                  <span className="font-mono-tabular text-[13px] font-semibold text-[var(--accent)]">
                    {draftSettings.chunk_seconds}s
                  </span>
                </div>
                <input
                  type="range"
                  min={45}
                  max={240}
                  step={15}
                  value={draftSettings.chunk_seconds}
                  onChange={(e) => setDraftSettings({ ...draftSettings, chunk_seconds: Number(e.target.value) })}
                  onMouseUp={() => handleSaveSettings({ chunk_seconds: draftSettings.chunk_seconds })}
                  onTouchEnd={() => handleSaveSettings({ chunk_seconds: draftSettings.chunk_seconds })}
                  className="w-full accent-[var(--accent)] cursor-pointer"
                />
                <div className="flex justify-between text-[11px] text-[var(--ink-muted)]">
                  <span>45s (Tightest VRAM)</span>
                  <span>90s (Recommended for 8GB)</span>
                  <span>240s (Max &lt;5m limit)</span>
                </div>
              </div>

              {/* Word Alignment Toggle */}
              <label className="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-hairline)] cursor-pointer">
                <div>
                  <div className="text-[13px] font-medium">Run ForcedAligner 0.6B Word Timestamps</div>
                  <div className="text-[11.5px] text-[var(--ink-muted)]">
                    Required for accurate speaker attribution, synced audio highlight, and word-aligned SRT subtitles.
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={draftSettings.enable_alignment}
                  onChange={(e) => handleSaveSettings({ enable_alignment: e.target.checked })}
                  className="w-4 h-4 accent-[var(--accent)]"
                />
              </label>

              {savingSettings && <div className="text-[12px] text-[var(--ink-muted)]">Saving settings...</div>}
            </div>
          )}

          {tab === 'diarization' && (
            <div className="h-full overflow-y-auto p-6 space-y-5 max-w-2xl">
              <div className="p-4 rounded-xl bg-[var(--bg-app)] border border-[var(--border-hairline)] space-y-2">
                <div className="flex items-center justify-between">
                  <div className="text-[13.5px] font-semibold flex items-center gap-2">
                    <Users className="w-4 h-4 text-emerald-500" />
                    <span>{diar?.engine || 'sherpa-onnx Speaker Diarization'}</span>
                  </div>
                  {diar?.ready ? (
                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11.5px] font-medium bg-emerald-500/12 text-emerald-600 dark:text-emerald-400">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Ready (0 MiB GPU)
                    </span>
                  ) : (
                    <button
                      disabled={downloadingDiar}
                      onClick={async () => {
                        setDownloadingDiar(true);
                        try {
                          await api.downloadDiarization();
                          await onRefreshSystem();
                        } finally {
                          setDownloadingDiar(false);
                        }
                      }}
                      className="px-3 py-1 rounded-lg bg-[var(--accent)] text-white text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                    >
                      {downloadingDiar ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                      <span>{downloadingDiar ? 'Downloading...' : 'Download Models (~35MB)'}</span>
                    </button>
                  )}
                </div>
                <p className="text-[12px] text-[var(--ink-secondary)] leading-relaxed">
                  Runs 100% locally on CPU using <strong>3D-Speaker CAM++ ZH/EN</strong> global voiceprint clustering +{' '}
                  <strong>Pyannote 3.0</strong> with short-turn absorption (so brief replies never create ghost speakers) —
                  zero GPU VRAM overhead and no HuggingFace token required.
                </p>
              </div>

              <label className="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-hairline)] cursor-pointer">
                <div>
                  <div className="text-[13px] font-medium">Enable Speaker Diarization by Default</div>
                  <div className="text-[11.5px] text-[var(--ink-muted)]">
                    Automatically distinguish speakers and allow one-click renaming inside each meeting.
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={draftSettings.enable_diarization}
                  onChange={(e) => handleSaveSettings({ enable_diarization: e.target.checked })}
                  className="w-4 h-4 accent-[var(--accent)]"
                />
              </label>

              <div className="p-4 rounded-xl border border-[var(--border-hairline)] space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-[12.5px] font-semibold">Default Expected Speakers</div>
                    <div className="text-[11.5px] text-[var(--ink-muted)]">
                      Keep at Auto unless you always record meetings with a fixed number of people.
                    </div>
                  </div>
                  <select
                    value={draftSettings.diarization_num_speakers}
                    onChange={(e) => handleSaveSettings({ diarization_num_speakers: Number(e.target.value) })}
                    className="px-3 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                  >
                    <option value={0}>Auto Detect</option>
                    {[2, 3, 4, 5, 6, 8, 10].map((n) => (
                      <option key={n} value={n}>
                        {n} Speakers
                      </option>
                    ))}
                  </select>
                </div>

                <div className="pt-2 border-t border-[var(--border-hairline)] space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[12.5px] font-semibold">Speaker Clustering Threshold</span>
                    <span className="font-mono-tabular text-[12.5px] text-[var(--accent)] font-medium">
                      {draftSettings.diarization_threshold.toFixed(2)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0.45}
                    max={0.85}
                    step={0.05}
                    value={draftSettings.diarization_threshold}
                    onChange={(e) =>
                      setDraftSettings({ ...draftSettings, diarization_threshold: Number(e.target.value) })
                    }
                    onMouseUp={() =>
                      handleSaveSettings({ diarization_threshold: draftSettings.diarization_threshold })
                    }
                    className="w-full accent-[var(--accent)] cursor-pointer"
                  />
                  <div className="flex justify-between text-[11px] text-[var(--ink-muted)]">
                    <span>0.45 (More sensitive / splits more)</span>
                    <span>0.65 (Balanced)</span>
                    <span>0.85 (Merges similar voices)</span>
                  </div>
                </div>
              </div>
            </div>
          )}

          {tab === 'general' && (
            <div className="h-full overflow-y-auto p-6 space-y-4 max-w-2xl">
              {/* Background Mode (Close to System Tray) */}
              <label className="flex items-center justify-between gap-4 p-4 rounded-xl border border-[var(--border-hairline)] cursor-pointer hover:bg-[var(--bg-subtle)]/40 transition-colors">
                <div>
                  <div className="text-[13.5px] font-medium">Keep Running in Background When Window Closes</div>
                  <div className="text-[12px] text-[var(--ink-muted)] mt-0.5 leading-relaxed">
                    Clicking the close button (×) hides the window and removes EchoNote from the Windows taskbar while keeping
                    recording, transcription, and global shortcuts active in the System Tray. Double-click the tray icon or
                    EchoNote shortcut anytime to reopen.
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={draftSettings.close_to_tray ?? true}
                  onChange={(e) => handleSaveSettings({ close_to_tray: e.target.checked })}
                  className="w-4 h-4 accent-[var(--accent)] shrink-0"
                />
              </label>

              {/* Windows Boot Auto-Start */}
              <label className="flex items-center justify-between gap-4 p-4 rounded-xl border border-[var(--border-hairline)] cursor-pointer hover:bg-[var(--bg-subtle)]/40 transition-colors">
                <div>
                  <div className="text-[13.5px] font-medium">Start Silently in Background on Windows Boot</div>
                  <div className="text-[12px] text-[var(--ink-muted)] mt-0.5 leading-relaxed">
                    Automatically starts EchoNote in the System Tray when you sign in to Windows (no window pops up on
                    screen, no taskbar icon until opened).
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={Boolean(draftSettings.launch_on_startup)}
                  onChange={(e) => handleSaveSettings({ launch_on_startup: e.target.checked })}
                  className="w-4 h-4 accent-[var(--accent)] shrink-0"
                />
              </label>

              {/* Silent Global Hotkey Info */}
              <div className="p-4 rounded-xl bg-[var(--bg-app)] border border-[var(--border-hairline)] space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-semibold flex items-center gap-2">
                    <Keyboard className="w-4 h-4 text-[var(--accent)]" />
                    <span>Silent Global Meeting Recording Shortcut</span>
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded-md text-[11px] font-medium ${
                      systemStatus?.hotkey_active
                        ? 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400'
                        : 'bg-[var(--bg-subtle)] text-[var(--ink-muted)]'
                    }`}
                  >
                    {systemStatus?.hotkey_active ? 'Active' : 'Inactive'}
                  </span>
                </div>
                <div className="text-[12px] text-[var(--ink-secondary)] leading-relaxed">
                  Press{' '}
                  <kbd className="px-1.5 py-0.5 rounded-md bg-[var(--bg-surface)] border border-[var(--border-strong)] font-mono-tabular text-[11.5px] text-[var(--ink-primary)]">
                    Right Alt
                  </kbd>{' '}
                  +{' '}
                  <kbd className="px-1.5 py-0.5 rounded-md bg-[var(--bg-surface)] border border-[var(--border-strong)] font-mono-tabular text-[11.5px] text-[var(--ink-primary)]">
                    /
                  </kbd>{' '}
                  from any application — even while EchoNote is hidden in the background — to silently enter dual-track
                  meeting recording mode with zero popups, alerts, or focus changes.
                </div>
              </div>

              {/* Completely Quit Background App */}
              {systemStatus?.desktop_mode && (
                <div className="p-4 rounded-xl border border-rose-500/25 bg-rose-500/5 flex items-center justify-between gap-4">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--ink-primary)]">Quit EchoNote Completely</div>
                    <div className="text-[11.5px] text-[var(--ink-muted)] mt-0.5">
                      Stops the background service, global shortcut, and tray icon (any active recording is saved safely
                      before exit). You can also right-click the System Tray icon → Quit EchoNote.
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      api.quitApp().catch(() => {});
                    }}
                    className="px-3.5 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer shrink-0 transition-colors"
                  >
                    <Power className="w-3.5 h-3.5" />
                    <span>Quit EchoNote</span>
                  </button>
                </div>
              )}
            </div>
          )}

          {tab === 'updates' && (
            <div className="h-full overflow-y-auto p-6 space-y-5 max-w-2xl">
              {/* Current Version & Check Button */}
              <div className="p-4 rounded-xl bg-[var(--bg-app)] border border-[var(--border-hairline)] flex items-center justify-between gap-4">
                <div>
                  <div className="text-[14.5px] font-semibold flex items-center gap-2">
                    <span>EchoNote Studio</span>
                    <span className="px-2 py-0.5 rounded-md font-mono-tabular text-[11.5px] bg-[var(--accent-soft)] text-[var(--accent)]">
                      v{updaterStatus?.current_version || systemStatus?.version || '1.0.0'}
                    </span>
                  </div>
                  <div className="text-[12px] text-[var(--ink-muted)] mt-1 flex items-center gap-2">
                    <span>Automatic updates via GitHub Releases</span>
                    {(updaterStatus?.repo_url || systemStatus?.repo_url) && (
                      <a
                        href={updaterStatus?.repo_url || systemStatus?.repo_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[var(--accent)] hover:underline"
                      >
                        <span>GitHub</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                </div>

                <button
                  type="button"
                  disabled={updaterStatus?.status === 'checking' || updaterStatus?.status === 'downloading'}
                  onClick={async () => {
                    onUpdaterChange({
                      ...(updaterStatus || {
                        current_version: systemStatus?.version || '1.0.0',
                        latest_version: systemStatus?.version || '1.0.0',
                        update_available: false,
                        repo: '',
                        repo_url: systemStatus?.repo_url || '',
                        release_url: '',
                        release_notes: '',
                        published_at: '',
                        asset_name: '',
                        asset_size: 0,
                        download_url: '',
                        downloaded_path: '',
                        downloaded_bytes: 0,
                        total_bytes: 0,
                        percent: 0,
                        checked_at: '',
                        error: '',
                        is_installed_app: true,
                      }),
                      status: 'checking',
                      error: '',
                    });
                    const res = await api.checkForUpdates();
                    onUpdaterChange(res);
                  }}
                  className="px-3.5 py-2 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer shrink-0"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${updaterStatus?.status === 'checking' ? 'animate-spin' : ''}`} />
                  <span>{updaterStatus?.status === 'checking' ? 'Checking...' : 'Check for Updates'}</span>
                </button>
              </div>

              {/* Update Status Card */}
              {updaterStatus?.error && (
                <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-[12.5px] text-rose-600 dark:text-rose-400">
                  {updaterStatus.error}
                </div>
              )}

              {updaterStatus?.status === 'up_to_date' && (
                <div className="p-4 rounded-xl bg-emerald-500/8 border border-emerald-500/20 flex items-center gap-2.5 text-[13px] text-emerald-700 dark:text-emerald-400">
                  <CheckCircle2 className="w-4.5 h-4.5 shrink-0" />
                  <span>You are running the latest version (v{updaterStatus.current_version}).</span>
                </div>
              )}

              {updaterStatus?.update_available && (
                <div className="p-4 rounded-xl border border-[var(--accent)]/30 bg-[var(--accent-soft)]/50 space-y-3">
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <div className="text-[14px] font-semibold text-[var(--ink-primary)]">
                        New Version Available: v{updaterStatus.latest_version}
                      </div>
                      <div className="text-[11.5px] text-[var(--ink-muted)] mt-0.5">
                        {updaterStatus.asset_name}
                        {updaterStatus.asset_size > 0 && ` · ${(updaterStatus.asset_size / 1048576).toFixed(1)} MB`}
                      </div>
                    </div>

                    {updaterStatus.status === 'ready' ? (
                      <button
                        type="button"
                        onClick={async () => {
                          const res = await api.installUpdate();
                          onUpdaterChange(res);
                        }}
                        className="px-4 py-2 rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                      >
                        <ArrowUpCircle className="w-4 h-4" />
                        <span>Install & Restart</span>
                      </button>
                    ) : updaterStatus.status === 'installing' ? (
                      <span className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[var(--accent)]">
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span>Installing update...</span>
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={updaterStatus.status === 'downloading' || !updaterStatus.download_url}
                        onClick={async () => {
                          const res = await api.downloadUpdate();
                          onUpdaterChange(res);
                        }}
                        className="px-4 py-2 rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                      >
                        {updaterStatus.status === 'downloading' ? (
                          <Loader2 className="w-4 h-4 animate-spin" />
                        ) : (
                          <Download className="w-4 h-4" />
                        )}
                        <span>{updaterStatus.status === 'downloading' ? 'Downloading...' : 'Download Update'}</span>
                      </button>
                    )}
                  </div>

                  {updaterStatus.status === 'downloading' && (
                    <div className="space-y-1">
                      <div className="flex justify-between text-[11.5px] font-mono-tabular text-[var(--ink-secondary)]">
                        <span>
                          {(updaterStatus.downloaded_bytes / 1048576).toFixed(1)} /{' '}
                          {(updaterStatus.total_bytes / 1048576).toFixed(1)} MB
                        </span>
                        <span>{Math.round(updaterStatus.percent)}%</span>
                      </div>
                      <div className="h-2 rounded-full bg-[var(--border-hairline)] overflow-hidden">
                        <div
                          className="h-full bg-[var(--accent)] rounded-full transition-all duration-200"
                          style={{ width: `${Math.max(3, updaterStatus.percent)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {updaterStatus.release_notes && (
                    <div className="p-3 rounded-lg bg-[var(--bg-surface)] border border-[var(--border-hairline)] text-[12px] text-[var(--ink-secondary)] whitespace-pre-wrap max-h-48 overflow-y-auto">
                      {updaterStatus.release_notes}
                    </div>
                  )}
                </div>
              )}

              {/* Auto-Check Toggle */}
              <label className="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-hairline)] cursor-pointer">
                <div>
                  <div className="text-[13px] font-medium">Automatically Check for Updates on Launch</div>
                  <div className="text-[11.5px] text-[var(--ink-muted)]">
                    Checks GitHub Releases silently in the background and notifies you in the sidebar when a new release arrives.
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={draftSettings.auto_check_updates ?? true}
                  onChange={(e) => handleSaveSettings({ auto_check_updates: e.target.checked })}
                  className="w-4 h-4 accent-[var(--accent)]"
                />
              </label>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
