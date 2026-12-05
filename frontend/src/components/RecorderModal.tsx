import React, { useEffect, useState } from 'react';
import { Headphones, Mic, Radio, Square, Volume2, X } from 'lucide-react';
import { api, formatTime } from '../api';
import type { AudioDevicesResponse, MeetingDetail, RecorderStatus } from '../types';

interface RecorderModalProps {
  open: boolean;
  onClose: () => void;
  onMeetingCreated: (meeting: MeetingDetail) => void;
}

export const RecorderModal: React.FC<RecorderModalProps> = ({ open, onClose, onMeetingCreated }) => {
  const [devices, setDevices] = useState<AudioDevicesResponse | null>(null);
  const [status, setStatus] = useState<RecorderStatus | null>(null);
  const [mode, setMode] = useState<'system_and_mic' | 'system_only' | 'mic_only'>('system_and_mic');
  const [title, setTitle] = useState('');
  const [micIndex, setMicIndex] = useState<number | null>(null);
  const [loopbackIndex, setLoopbackIndex] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setError('');
    api
      .getRecorderDevices()
      .then((d) => {
        setDevices(d);
        setMicIndex(d.default_mic);
        setLoopbackIndex(d.default_loopback);
      })
      .catch((e) => setError(String(e)));
    api.getRecorderStatus().then(setStatus).catch(() => {});
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => {
      api.getRecorderStatus().then(setStatus).catch(() => {});
    }, 250);
    return () => window.clearInterval(id);
  }, [open]);

  if (!open) return null;

  const isActive = Boolean(status?.active);

  const handleStart = async () => {
    setBusy(true);
    setError('');
    try {
      const s = await api.startRecording({
        mode,
        mic_index: micIndex,
        loopback_index: loopbackIndex,
        title: title.trim(),
      });
      setStatus(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    setError('');
    try {
      const meeting = await api.stopRecording({ auto_transcribe: true });
      setTitle('');
      onMeetingCreated(meeting);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-lg rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-hairline)] shadow-2xl overflow-hidden">
        <div className="px-5 py-4 border-b border-[var(--border-hairline)] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className={`w-8 h-8 rounded-xl flex items-center justify-center ${isActive ? 'bg-rose-500/15 text-rose-500' : 'bg-[var(--accent-soft)] text-[var(--accent)]'}`}>
              <Radio className={`w-4 h-4 ${isActive ? 'animate-pulse' : ''}`} />
            </div>
            <div>
              <div className="text-[14.5px] font-semibold">Live Meeting Recorder</div>
              <div className="text-[11.5px] text-[var(--ink-muted)]">Windows WASAPI System Audio + Microphone</div>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-[var(--ink-muted)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {/* Meeting Title */}
          <div>
            <label className="block text-[12px] font-medium text-[var(--ink-secondary)] mb-1">
              Meeting Title (optional)
            </label>
            <input
              type="text"
              disabled={isActive}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Weekly Product Sync"
              className="w-full px-3 py-2 rounded-xl text-[13px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] focus:border-[var(--accent)] outline-none disabled:opacity-60"
            />
          </div>

          {/* Capture Mode Segmented Control */}
          <div>
            <label className="block text-[12px] font-medium text-[var(--ink-secondary)] mb-1.5">
              Audio Capture Source
            </label>
            <div className="grid grid-cols-3 gap-2">
              {[
                { id: 'system_and_mic', label: 'System + Mic', icon: Headphones, desc: 'Zoom / Teams / WeChat' },
                { id: 'system_only', label: 'System Only', icon: Volume2, desc: 'Speakers / Output' },
                { id: 'mic_only', label: 'Mic Only', icon: Mic, desc: 'In-Person Room' },
              ].map((item) => {
                const Icon = item.icon;
                const active = mode === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    disabled={isActive}
                    onClick={() => setMode(item.id as typeof mode)}
                    className={`p-2.5 rounded-xl border text-left transition-all cursor-pointer disabled:opacity-60 ${
                      active
                        ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                        : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)]'
                    }`}
                  >
                    <Icon className="w-4 h-4 mb-1" />
                    <div className="text-[12px] font-semibold">{item.label}</div>
                    <div className="text-[10.5px] opacity-75">{item.desc}</div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Device Pickers */}
          {devices?.available && !isActive && (
            <div className="space-y-2.5">
              {(mode === 'system_and_mic' || mode === 'system_only') && (
                <div>
                  <label className="block text-[11.5px] text-[var(--ink-muted)] mb-1">System Output Loopback</label>
                  <select
                    value={loopbackIndex ?? ''}
                    onChange={(e) => setLoopbackIndex(Number(e.target.value))}
                    className="w-full px-3 py-1.5 rounded-lg text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                  >
                    {devices.loopbacks.map((d) => (
                      <option key={d.index} value={d.index}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {(mode === 'system_and_mic' || mode === 'mic_only') && (
                <div>
                  <label className="block text-[11.5px] text-[var(--ink-muted)] mb-1">Microphone Input</label>
                  <select
                    value={micIndex ?? ''}
                    onChange={(e) => setMicIndex(Number(e.target.value))}
                    className="w-full px-3 py-1.5 rounded-lg text-[12px] bg-[var(--bg-subtle)] border border-[var(--border-hairline)] outline-none"
                  >
                    {devices.microphones.map((d) => (
                      <option key={d.index} value={d.index}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          )}

          {/* Live Timer & Dual VU Level Bars */}
          {isActive && (
            <div className="p-4 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-hairline)] space-y-3">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-2 text-[12px] font-medium text-rose-500">
                  <span className="w-2.5 h-2.5 rounded-full bg-rose-500 animate-ping" />
                  Recording Live
                </span>
                <span className="text-[24px] font-mono-tabular font-semibold tracking-tight">
                  {formatTime(status?.elapsed_sec || 0)}
                </span>
              </div>

              {(mode === 'system_and_mic' || mode === 'system_only') && (
                <div className="space-y-1">
                  <div className="flex justify-between text-[11px] text-[var(--ink-muted)]">
                    <span>System Audio</span>
                    <span className="font-mono-tabular">{Math.round((status?.sys_level || 0) * 100)}%</span>
                  </div>
                  <div className="h-2 rounded-full bg-[var(--border-hairline)] overflow-hidden">
                    <div
                      className="h-full bg-[var(--accent)] rounded-full transition-all duration-100"
                      style={{ width: `${Math.round((status?.sys_level || 0) * 100)}%` }}
                    />
                  </div>
                </div>
              )}

              {(mode === 'system_and_mic' || mode === 'mic_only') && (
                <div className="space-y-1">
                  <div className="flex justify-between text-[11px] text-[var(--ink-muted)]">
                    <span>Microphone</span>
                    <span className="font-mono-tabular">{Math.round((status?.mic_level || 0) * 100)}%</span>
                  </div>
                  <div className="h-2 rounded-full bg-[var(--border-hairline)] overflow-hidden">
                    <div
                      className="h-full bg-emerald-500 rounded-full transition-all duration-100"
                      style={{ width: `${Math.round((status?.mic_level || 0) * 100)}%` }}
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {error && (
            <div className="p-2.5 rounded-lg bg-rose-500/10 text-rose-600 dark:text-rose-400 text-[12px]">
              {error}
            </div>
          )}

          {/* Action Footer */}
          <div className="flex justify-end gap-2 pt-1">
            {!isActive ? (
              <>
                <button
                  onClick={onClose}
                  className="px-4 py-2 rounded-xl border border-[var(--border-hairline)] text-[13px] hover:bg-[var(--bg-subtle)] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  disabled={busy || !devices?.available}
                  onClick={handleStart}
                  className="px-5 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 disabled:opacity-45 text-white text-[13px] font-medium inline-flex items-center gap-2 cursor-pointer"
                >
                  <Mic className="w-4 h-4" />
                  <span>Start Recording</span>
                </button>
              </>
            ) : (
              <button
                disabled={busy}
                onClick={handleStop}
                className="w-full py-2.5 rounded-xl bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white text-[13.5px] font-medium inline-flex items-center justify-center gap-2 cursor-pointer"
              >
                <Square className="w-4 h-4 fill-current" />
                <span>{busy ? 'Saving & Starting GPU Transcription...' : 'Stop & Transcribe Meeting'}</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
