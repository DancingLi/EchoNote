import React, { useEffect, useRef, useState } from 'react';
import { Pause, Play, RotateCcw, RotateCw, Volume2, VolumeX } from 'lucide-react';
import { formatTime } from '../api';

interface WaveformPlayerProps {
  audioUrl: string;
  waveform: number[];
  durationSec: number;
  seekRequest: { time: number; seq: number; autoPlay?: boolean } | null;
  onTimeUpdate: (currentSec: number) => void;
  theme: 'light' | 'dark';
}

const SPEEDS = [1, 1.25, 1.5, 2, 0.75];

export const WaveformPlayer: React.FC<WaveformPlayerProps> = ({
  audioUrl,
  waveform,
  durationSec,
  seekRequest,
  onTimeUpdate,
  theme,
}) => {
  const audioRef = useRef<HTMLAudioElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(durationSec || 0);
  const [speedIdx, setSpeedIdx] = useState(0);
  const [muted, setMuted] = useState(false);
  const [hoverRatio, setHoverRatio] = useState<number | null>(null);

  useEffect(() => {
    setDuration(durationSec || 0);
    setCurrentTime(0);
    setPlaying(false);
  }, [audioUrl, durationSec]);

  useEffect(() => {
    if (!seekRequest || !audioRef.current) return;
    const target = Math.max(0, Math.min(seekRequest.time, duration || seekRequest.time));
    audioRef.current.currentTime = target;
    setCurrentTime(target);
    onTimeUpdate(target);
    if (seekRequest.autoPlay !== false) {
      audioRef.current.play().catch(() => {});
    }
  }, [seekRequest]);

  // Draw crisp Canvas waveform bars
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(100, rect.width);
    const height = Math.max(32, rect.height);
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const bars = waveform && waveform.length > 0 ? waveform : Array.from({ length: 120 }, () => 0.18);
    const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0;

    const barCount = Math.min(bars.length, Math.max(48, Math.floor(width / 4.2)));
    const step = bars.length / barCount;
    const gap = 1.6;
    const barW = Math.max(1.5, (width - gap * (barCount - 1)) / barCount);

    const playedColor = theme === 'dark' ? '#3b82f6' : '#2563eb';
    const unplayedColor = theme === 'dark' ? '#2c3345' : '#dcd9d0';
    const hoverColor = theme === 'dark' ? '#60a5fa' : '#93c5fd';

    for (let i = 0; i < barCount; i++) {
      const srcIdx = Math.min(bars.length - 1, Math.floor(i * step));
      const amp = Math.max(0.08, bars[srcIdx]);
      const barH = Math.max(3, amp * (height - 8));
      const x = i * (barW + gap);
      const y = (height - barH) / 2;
      const ratio = i / barCount;

      if (ratio <= progress) {
        ctx.fillStyle = playedColor;
      } else if (hoverRatio !== null && ratio <= hoverRatio) {
        ctx.fillStyle = hoverColor;
      } else {
        ctx.fillStyle = unplayedColor;
      }

      const r = Math.min(barW / 2, 2);
      ctx.beginPath();
      ctx.roundRect(x, y, barW, barH, r);
      ctx.fill();
    }
  }, [waveform, currentTime, duration, hoverRatio, theme]);

  const togglePlay = () => {
    const el = audioRef.current;
    if (!el) return;
    if (el.paused) {
      el.play().catch(() => {});
    } else {
      el.pause();
    }
  };

  const skipBy = (delta: number) => {
    const el = audioRef.current;
    if (!el) return;
    const next = Math.max(0, Math.min(el.duration || duration, el.currentTime + delta));
    el.currentTime = next;
    setCurrentTime(next);
    onTimeUpdate(next);
  };

  const cycleSpeed = () => {
    const nextIdx = (speedIdx + 1) % SPEEDS.length;
    setSpeedIdx(nextIdx);
    if (audioRef.current) {
      audioRef.current.playbackRate = SPEEDS[nextIdx];
    }
  };

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    if (audioRef.current) {
      audioRef.current.muted = next;
    }
  };

  const handleCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const el = audioRef.current;
    const total = el?.duration || duration;
    if (!el || !total) return;
    const target = ratio * total;
    el.currentTime = target;
    setCurrentTime(target);
    onTimeUpdate(target);
  };

  return (
    <div className="px-5 py-2.5 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] flex items-center gap-3.5">
      <audio
        ref={audioRef}
        src={audioUrl}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          if (Number.isFinite(d) && d > 0) setDuration(d);
        }}
        onTimeUpdate={(e) => {
          const t = e.currentTarget.currentTime;
          setCurrentTime(t);
          onTimeUpdate(t);
        }}
      />

      {/* Playback Controls */}
      <div className="flex items-center gap-1 shrink-0">
        <button
          onClick={() => skipBy(-10)}
          className="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)] transition-colors cursor-pointer"
          title="Back 10 seconds"
        >
          <RotateCcw className="w-3.5 h-3.5" />
        </button>
        <button
          onClick={togglePlay}
          className="w-9 h-9 rounded-full bg-[var(--accent)] hover:bg-[var(--accent-hover)] text-white flex items-center justify-center shadow-xs transition-colors cursor-pointer"
          title={playing ? 'Pause' : 'Play'}
        >
          {playing ? <Pause className="w-4 h-4 fill-current" /> : <Play className="w-4 h-4 fill-current ml-0.5" />}
        </button>
        <button
          onClick={() => skipBy(10)}
          className="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)] transition-colors cursor-pointer"
          title="Forward 10 seconds"
        >
          <RotateCw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Time Readout */}
      <div className="text-[11.5px] font-mono-tabular text-[var(--ink-secondary)] shrink-0 w-[96px]">
        <span className="text-[var(--ink-primary)] font-medium">{formatTime(currentTime)}</span>
        <span className="mx-1 text-[var(--ink-muted)]">/</span>
        <span>{formatTime(duration)}</span>
      </div>

      {/* Interactive Waveform Canvas */}
      <div className="relative flex-1 h-9 flex items-center">
        <canvas
          ref={canvasRef}
          onClick={handleCanvasClick}
          onMouseMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            setHoverRatio(Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)));
          }}
          onMouseLeave={() => setHoverRatio(null)}
          className="w-full h-9 cursor-pointer"
        />
        {hoverRatio !== null && duration > 0 && (
          <div
            className="pointer-events-none absolute -top-6 -translate-x-1/2 px-1.5 py-0.5 rounded bg-[var(--ink-primary)] text-[var(--bg-surface)] text-[10px] font-mono-tabular shadow-xs"
            style={{ left: `${hoverRatio * 100}%` }}
          >
            {formatTime(hoverRatio * duration)}
          </div>
        )}
      </div>

      {/* Speed & Mute */}
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          onClick={cycleSpeed}
          className="px-2 py-1 rounded-lg text-[11.5px] font-mono-tabular font-medium bg-[var(--bg-subtle)] hover:bg-[var(--border-hairline)] text-[var(--ink-secondary)] transition-colors cursor-pointer min-w-[44px]"
          title="Playback speed"
        >
          {SPEEDS[speedIdx]}x
        </button>
        <button
          onClick={toggleMute}
          className="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] transition-colors cursor-pointer"
          title={muted ? 'Unmute' : 'Mute'}
        >
          {muted ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
        </button>
      </div>
    </div>
  );
};
