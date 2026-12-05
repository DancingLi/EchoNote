import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Layers,
  Loader2,
  MessageSquare,
  RefreshCw,
  Send,
  Settings2,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { api, consumePostSSE, formatRelativeDate, parseTimestampToSec } from '../api';
import type { AIProvider, MeetingDetail, QAMessage, SummaryRecord, SummaryTemplate } from '../types';

interface SummaryPaneProps {
  meeting: MeetingDetail;
  providers: AIProvider[];
  templates: SummaryTemplate[];
  onRefreshProviders: () => Promise<void>;
  onRefreshMeeting: () => Promise<void>;
  onOpenProvidersModal: () => void;
  onSeekTo: (sec: number) => void;
}

const TIMESTAMP_LINK_RE = /\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g;

/** Convert bare [MM:SS] or [HH:MM:SS] citations into interactive markdown links for ReactMarkdown. */
function linkifyTimestamps(md: string): string {
  return md.replace(TIMESTAMP_LINK_RE, (full, ts: string) => `[${ts}](#ts-${ts})`);
}

export const SummaryPane: React.FC<SummaryPaneProps> = ({
  meeting,
  providers,
  templates,
  onRefreshProviders,
  onRefreshMeeting,
  onOpenProvidersModal,
  onSeekTo,
}) => {
  const defaultProvider = useMemo(
    () => providers.find((p) => p.is_default) || providers[0] || null,
    [providers],
  );

  const [providerId, setProviderId] = useState<string>(defaultProvider?.id || '');
  const [modelId, setModelId] = useState<string>(defaultProvider?.selected_model || '');
  const [modelFilter, setModelFilter] = useState('');
  const [showModelPicker, setShowModelPicker] = useState(false);
  const [pullingModels, setPullingModels] = useState(false);

  const [templateId, setTemplateId] = useState<string>('comprehensive');
  const [outputLanguage, setOutputLanguage] = useState<string>('Auto');
  const [customPrompt, setCustomPrompt] = useState<string>('');
  const [forceMapReduce, setForceMapReduce] = useState(false);

  const [generating, setGenerating] = useState(false);
  const [statusNote, setStatusNote] = useState('');
  const [streamingMd, setStreamingMd] = useState('');
  const [summaryError, setSummaryError] = useState('');
  const [selectedSummaryId, setSelectedSummaryId] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  // Q&A Drawer State
  const [qaOpen, setQaOpen] = useState(false);
  const [qaInput, setQaInput] = useState('');
  const [qaStreaming, setQaStreaming] = useState(false);
  const [qaDraftAnswer, setQaDraftAnswer] = useState('');
  const [qaError, setQaError] = useState('');
  const qaEndRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);

  const activeProvider = useMemo(
    () => providers.find((p) => p.id === providerId) || defaultProvider || null,
    [providers, providerId, defaultProvider],
  );

  useEffect(() => {
    if (!providerId && defaultProvider) {
      setProviderId(defaultProvider.id);
      setModelId(defaultProvider.selected_model || defaultProvider.models?.[0]?.id || '');
    }
  }, [defaultProvider, providerId]);

  useEffect(() => {
    if (!activeProvider) return;
    const validIds = new Set((activeProvider.models || []).map((m) => m.id));
    if (!modelId || (validIds.size > 0 && !validIds.has(modelId))) {
      setModelId(activeProvider.selected_model || activeProvider.models?.[0]?.id || '');
    }
  }, [activeProvider?.id]);

  // Close searchable model picker on outside click
  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setShowModelPicker(false);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, []);

  useEffect(() => {
    if (meeting.summaries && meeting.summaries.length > 0) {
      if (!selectedSummaryId || !meeting.summaries.some((s) => s.id === selectedSummaryId)) {
        setSelectedSummaryId(meeting.summaries[0].id);
      }
    } else {
      setSelectedSummaryId(null);
    }
  }, [meeting.id, meeting.summaries]);

  const displayedSummary: SummaryRecord | null = useMemo(() => {
    if (!meeting.summaries?.length) return null;
    return meeting.summaries.find((s) => s.id === selectedSummaryId) || meeting.summaries[0];
  }, [meeting.summaries, selectedSummaryId]);

  const filteredModels = useMemo(() => {
    const list = activeProvider?.models || [];
    const q = modelFilter.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (m) => m.id.toLowerCase().includes(q) || (m.name || '').toLowerCase().includes(q),
    );
  }, [activeProvider, modelFilter]);

  const handlePullModels = async () => {
    if (!activeProvider) return;
    setPullingModels(true);
    setSummaryError('');
    try {
      const res = await api.fetchProviderModels(activeProvider.id);
      await onRefreshProviders();
      if (res.provider?.selected_model) {
        setModelId(res.provider.selected_model);
      }
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : String(err));
    } finally {
      setPullingModels(false);
    }
  };

  const handleGenerateSummary = async () => {
    if (!activeProvider || !modelId.trim()) {
      setSummaryError('Configure an AI provider and choose a model first.');
      return;
    }
    setGenerating(true);
    setSummaryError('');
    setStreamingMd('');
    setStatusNote('Connecting to model...');
    try {
      await consumePostSSE(
        `/api/meetings/${meeting.id}/summarize/stream`,
        {
          provider_id: activeProvider.id,
          model_id: modelId.trim(),
          template_id: templateId,
          custom_prompt: customPrompt,
          output_language: outputLanguage,
          force_map_reduce: forceMapReduce,
        },
        (ev) => {
          if (ev.type === 'status') {
            setStatusNote(String(ev.message || 'Working...'));
          } else if (ev.type === 'delta') {
            setStreamingMd((prev) => prev + String(ev.text || ''));
          } else if (ev.type === 'complete') {
            const saved = ev.summary as SummaryRecord | undefined;
            if (saved?.id) setSelectedSummaryId(saved.id);
          } else if (ev.type === 'error') {
            setSummaryError(String(ev.message || 'Summarization failed.'));
          }
        },
      );
      await onRefreshMeeting();
      setStreamingMd('');
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : String(err));
    } finally {
      setGenerating(false);
      setStatusNote('');
    }
  };

  const handleAskQuestion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!qaInput.trim() || !activeProvider || !modelId.trim() || qaStreaming) return;
    const q = qaInput.trim();
    setQaInput('');
    setQaStreaming(true);
    setQaError('');
    setQaDraftAnswer('');
    try {
      await consumePostSSE(
        `/api/meetings/${meeting.id}/qa/stream`,
        {
          provider_id: activeProvider.id,
          model_id: modelId.trim(),
          question: q,
        },
        (ev) => {
          if (ev.type === 'delta') {
            setQaDraftAnswer((prev) => prev + String(ev.text || ''));
          } else if (ev.type === 'error') {
            setQaError(String(ev.message || 'Q&A failed'));
          }
        },
      );
      await onRefreshMeeting();
      setQaDraftAnswer('');
      setTimeout(() => qaEndRef.current?.scrollIntoView({ behavior: 'smooth' }), 60);
    } catch (err) {
      setQaError(err instanceof Error ? err.message : String(err));
    } finally {
      setQaStreaming(false);
    }
  };

  const handleCopySummary = async () => {
    const text = generating ? streamingMd : displayedSummary?.content_md || '';
    if (!text) return;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleDeleteSummary = async (sid: string) => {
    await api.deleteSummary(meeting.id, sid);
    await onRefreshMeeting();
  };

  const markdownToRender = generating ? streamingMd : displayedSummary?.content_md || '';
  const hasTranscript = (meeting.utterances?.length ?? 0) > 0;

  // Custom ReactMarkdown components to turn #ts-MM:SS links into clickable audio seek chips
  const markdownComponents = useMemo(
    () => ({
      a: ({ href, children }: { href?: string; children?: React.ReactNode }) => {
        if (href && href.startsWith('#ts-')) {
          const tsStr = href.slice(4);
          const sec = parseTimestampToSec(tsStr);
          return (
            <button
              type="button"
              onClick={() => sec !== null && onSeekTo(sec)}
              className="inline-flex items-center px-1.5 py-0.2 mx-0.5 rounded-md font-mono-tabular text-[11.5px] font-medium bg-[var(--accent-soft)] text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white transition-colors cursor-pointer align-baseline"
              title={`Jump audio to ${tsStr}`}
            >
              {children}
            </button>
          );
        }
        return (
          <a href={href} target="_blank" rel="noreferrer" className="text-[var(--accent)] underline">
            {children}
          </a>
        );
      },
    }),
    [onSeekTo],
  );

  return (
    <div className="h-full flex flex-col bg-[var(--bg-surface)] border-l border-[var(--border-hairline)] min-w-0">
      {/* Top Summarizer Controls */}
      <div className="px-4 py-3 border-b border-[var(--border-hairline)] space-y-2.5 bg-[var(--bg-surface)]">
        {providers.length === 0 ? (
          <div className="p-3.5 rounded-xl bg-[var(--accent-soft)] border border-[var(--accent)]/20 flex items-center justify-between gap-3">
            <div className="text-[12.5px]">
              <div className="font-semibold text-[var(--ink-primary)]">Connect your AI provider to summarize</div>
              <div className="text-[var(--ink-secondary)] text-[11.5px] mt-0.5">
                Add any API key or subscription relay, pull available models, and generate zero-omission briefs.
              </div>
            </div>
            <button
              onClick={onOpenProvidersModal}
              className="px-3.5 py-2 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white text-[12px] font-medium shrink-0 cursor-pointer"
            >
              Add Provider
            </button>
          </div>
        ) : (
          <>
            {/* Row 1: Provider + Searchable Pulled Model Selector + Refresh Models */}
            <div className="flex items-center gap-2">
              <select
                value={activeProvider?.id || ''}
                onChange={(e) => {
                  const next = providers.find((p) => p.id === e.target.value);
                  setProviderId(e.target.value);
                  if (next) setModelId(next.selected_model || next.models?.[0]?.id || '');
                }}
                className="w-[155px] shrink-0 px-2.5 py-1.5 rounded-lg text-[12.5px] font-medium bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none focus:border-[var(--accent)] cursor-pointer"
              >
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>

              {/* Searchable Model Dropdown */}
              <div className="relative flex-1 min-w-0" ref={pickerRef}>
                <button
                  type="button"
                  onClick={() => setShowModelPicker((v) => !v)}
                  className="w-full px-2.5 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] hover:border-[var(--border-strong)] flex items-center justify-between gap-2 text-left cursor-pointer"
                >
                  <span className="truncate font-mono-tabular text-[12px]">
                    {modelId || 'Select or pull a model...'}
                  </span>
                  <ChevronDown className="w-3.5 h-3.5 text-[var(--ink-muted)] shrink-0" />
                </button>

                {showModelPicker && (
                  <div className="absolute left-0 right-0 top-full mt-1.5 z-40 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-xl p-2 space-y-1.5">
                    <input
                      type="text"
                      value={modelFilter}
                      onChange={(e) => setModelFilter(e.target.value)}
                      placeholder="Filter pulled models or type ID..."
                      autoFocus
                      className="w-full px-2.5 py-1.5 rounded-lg text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                    />
                    <div className="max-h-52 overflow-y-auto space-y-0.5">
                      {filteredModels.map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => {
                            setModelId(m.id);
                            setShowModelPicker(false);
                            setModelFilter('');
                          }}
                          className={`w-full px-2.5 py-1.5 rounded-lg text-left text-[12px] font-mono-tabular flex items-center justify-between cursor-pointer ${
                            m.id === modelId
                              ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                              : 'hover:bg-[var(--bg-subtle)] text-[var(--ink-primary)]'
                          }`}
                        >
                          <span className="truncate">{m.id}</span>
                          {m.id === modelId && <Check className="w-3.5 h-3.5 shrink-0" />}
                        </button>
                      ))}
                      {filteredModels.length === 0 && modelFilter.trim() && (
                        <button
                          type="button"
                          onClick={() => {
                            setModelId(modelFilter.trim());
                            setShowModelPicker(false);
                            setModelFilter('');
                          }}
                          className="w-full px-2.5 py-1.5 rounded-lg text-left text-[12px] bg-[var(--accent-soft)] text-[var(--accent)] cursor-pointer"
                        >
                          Use custom model ID: <span className="font-mono-tabular font-semibold">{modelFilter.trim()}</span>
                        </button>
                      )}
                      {filteredModels.length === 0 && !modelFilter.trim() && (
                        <div className="px-2.5 py-3 text-center text-[11.5px] text-[var(--ink-muted)]">
                          No cached models yet — click the Refresh icon to pull models.
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>

              {/* Instant Fetch/Pull Models */}
              <button
                type="button"
                disabled={pullingModels || !activeProvider}
                onClick={handlePullModels}
                className="p-1.5 rounded-lg border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[var(--ink-secondary)] disabled:opacity-40 cursor-pointer"
                title="Pull latest available models from this provider"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${pullingModels ? 'animate-spin text-[var(--accent)]' : ''}`} />
              </button>

              <button
                type="button"
                onClick={onOpenProvidersModal}
                className="p-1.5 rounded-lg border border-[var(--border-hairline)] hover:bg-[var(--bg-subtle)] text-[var(--ink-secondary)] cursor-pointer"
                title="Manage AI Providers"
              >
                <Settings2 className="w-3.5 h-3.5" />
              </button>
            </div>

            {/* Row 2: Template + Language + Generate Button */}
            <div className="flex items-center gap-2 flex-wrap">
              <select
                value={templateId}
                onChange={(e) => setTemplateId(e.target.value)}
                className="flex-1 min-w-[155px] px-2.5 py-1.5 rounded-lg text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none focus:border-[var(--accent)] cursor-pointer"
              >
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>

              <select
                value={outputLanguage}
                onChange={(e) => setOutputLanguage(e.target.value)}
                className="w-[104px] px-2 py-1.5 rounded-lg text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none focus:border-[var(--accent)] cursor-pointer"
                title="Summary output language"
              >
                <option value="Auto">Lang: Auto</option>
                <option value="Chinese">中文</option>
                <option value="English">English</option>
                <option value="Bilingual">中英双语</option>
              </select>

              <button
                type="button"
                onClick={() => setForceMapReduce((v) => !v)}
                className={`px-2 py-1.5 rounded-lg border text-[11.5px] font-medium inline-flex items-center gap-1 transition-colors cursor-pointer ${
                  forceMapReduce
                    ? 'border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-hairline)] text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]'
                }`}
                title="Force multi-chapter Map-Reduce extraction even on medium meetings so zero details are missed"
              >
                <Layers className="w-3.5 h-3.5" />
                <span>Deep</span>
              </button>

              <button
                type="button"
                disabled={generating || !hasTranscript || !modelId}
                onClick={handleGenerateSummary}
                className="px-3.5 py-1.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45 text-white text-[12.5px] font-medium inline-flex items-center gap-1.5 shadow-xs transition-colors cursor-pointer"
              >
                {generating ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Sparkles className="w-3.5 h-3.5" />
                )}
                <span>{generating ? 'Summarizing...' : 'Summarize'}</span>
              </button>
            </div>

            {templateId === 'custom' && (
              <textarea
                value={customPrompt}
                onChange={(e) => setCustomPrompt(e.target.value)}
                rows={2}
                placeholder="Write custom instructions for how this meeting should be summarized..."
                className="w-full px-3 py-2 rounded-lg text-[12.5px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none resize-none"
              />
            )}
          </>
        )}

        {summaryError && (
          <div className="px-3 py-2 rounded-lg bg-rose-500/10 border border-rose-500/20 text-[12px] text-rose-600 dark:text-rose-400">
            {summaryError}
          </div>
        )}
      </div>

      {/* Version Switcher & Actions Bar */}
      {(meeting.summaries?.length ?? 0) > 0 && !generating && (
        <div className="px-4 py-2 border-b border-[var(--border-hairline)] bg-[var(--bg-app)]/60 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 overflow-x-auto">
            {meeting.summaries.map((s) => {
              const active = s.id === displayedSummary?.id;
              return (
                <button
                  key={s.id}
                  onClick={() => setSelectedSummaryId(s.id)}
                  className={`px-2.5 py-1 rounded-lg text-[11.5px] whitespace-nowrap inline-flex items-center gap-1.5 border transition-colors cursor-pointer ${
                    active
                      ? 'bg-[var(--bg-surface)] border-[var(--border-strong)] text-[var(--ink-primary)] font-medium shadow-2xs'
                      : 'bg-transparent border-transparent text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  <span className="font-mono-tabular text-[11px]">{s.model_id}</span>
                  <span className="text-[10.5px] opacity-70">{formatRelativeDate(s.created_at)}</span>
                  {s.mode === 'map_reduce' && (
                    <span className="px-1 rounded text-[9.5px] bg-[var(--accent-soft)] text-[var(--accent)]">
                      Map-Reduce
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <button
              onClick={handleCopySummary}
              className="p-1.5 rounded-lg text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
              title="Copy Markdown summary"
            >
              {copied ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
            </button>
            {displayedSummary && (
              <button
                onClick={() => handleDeleteSummary(displayedSummary.id)}
                className="p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-rose-500 hover:bg-rose-500/10 cursor-pointer"
                title="Delete this summary version"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>
      )}

      {/* Summary Body */}
      <div className="flex-1 overflow-y-auto px-5 py-4">
        {generating && statusNote && (
          <div className="mb-3 px-3 py-2 rounded-xl bg-[var(--accent-soft)] text-[var(--accent)] text-[12px] font-medium flex items-center gap-2">
            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            <span>{statusNote}</span>
          </div>
        )}

        {markdownToRender ? (
          <article className="summary-prose">
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
              {linkifyTimestamps(markdownToRender)}
            </ReactMarkdown>
          </article>
        ) : (
          <div className="h-full flex flex-col items-center justify-center text-center px-6 py-12">
            <div className="w-11 h-11 rounded-2xl bg-[var(--bg-subtle)] flex items-center justify-center mb-3 text-[var(--ink-muted)]">
              <Sparkles className="w-5 h-5" />
            </div>
            <div className="text-[14px] font-semibold text-[var(--ink-primary)]">
              Zero-Omission Meeting Intelligence
            </div>
            <p className="text-[12.5px] text-[var(--ink-muted)] mt-1.5 max-w-sm leading-relaxed">
              {hasTranscript
                ? 'Choose any pulled AI model above and click Summarize. Long meetings automatically use multi-chapter Map-Reduce so no decision, metric, or action item is ever missed.'
                : 'Once transcription finishes, you can generate structured summaries and ask questions here.'}
            </p>
          </div>
        )}
      </div>

      {/* Collapsible Meeting Q&A Drawer */}
      {hasTranscript && providers.length > 0 && (
        <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-surface)]">
          <button
            type="button"
            onClick={() => setQaOpen((v) => !v)}
            className="w-full px-4 py-2 flex items-center justify-between text-[12px] font-medium text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] transition-colors cursor-pointer"
          >
            <span className="inline-flex items-center gap-1.5">
              <MessageSquare className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span>Ask this meeting ({meeting.qa_messages?.length || 0})</span>
            </span>
            {qaOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
          </button>

          {qaOpen && (
            <div className="border-t border-[var(--border-hairline)] p-3 space-y-2.5 bg-[var(--bg-app)]/50">
              {(meeting.qa_messages?.length > 0 || qaDraftAnswer) && (
                <div className="max-h-52 overflow-y-auto space-y-2 pr-1">
                  {meeting.qa_messages.map((msg: QAMessage) => (
                    <div
                      key={msg.id}
                      className={`rounded-xl px-3 py-2 text-[12.5px] leading-relaxed ${
                        msg.role === 'user'
                          ? 'bg-[var(--accent)] text-white ml-10'
                          : 'bg-[var(--bg-surface)] border border-[var(--border-hairline)] mr-4 summary-prose'
                      }`}
                    >
                      {msg.role === 'assistant' ? (
                        <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                          {linkifyTimestamps(msg.content)}
                        </ReactMarkdown>
                      ) : (
                        msg.content
                      )}
                    </div>
                  ))}
                  {qaDraftAnswer && (
                    <div className="rounded-xl px-3 py-2 text-[12.5px] bg-[var(--bg-surface)] border border-[var(--accent)]/40 mr-4 summary-prose">
                      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                        {linkifyTimestamps(qaDraftAnswer)}
                      </ReactMarkdown>
                    </div>
                  )}
                  <div ref={qaEndRef} />
                </div>
              )}

              {qaError && <div className="text-[11.5px] text-rose-500">{qaError}</div>}

              <form onSubmit={handleAskQuestion} className="flex items-center gap-2">
                <input
                  type="text"
                  value={qaInput}
                  onChange={(e) => setQaInput(e.target.value)}
                  placeholder="Ask about a deadline, number, or speaker quote..."
                  className="flex-1 px-3 py-1.5 rounded-lg text-[12.5px] bg-[var(--bg-surface)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none"
                />
                {meeting.qa_messages?.length > 0 && (
                  <button
                    type="button"
                    onClick={async () => {
                      await api.clearQa(meeting.id);
                      await onRefreshMeeting();
                    }}
                    className="p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-rose-500 hover:bg-rose-500/10 cursor-pointer"
                    title="Clear Q&A history"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                )}
                <button
                  type="submit"
                  disabled={qaStreaming || !qaInput.trim() || !modelId}
                  className="px-3 py-1.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-hover)] disabled:opacity-40 text-white cursor-pointer"
                >
                  {qaStreaming ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                </button>
              </form>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
