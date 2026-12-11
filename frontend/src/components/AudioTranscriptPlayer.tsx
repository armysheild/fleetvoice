"use client";

import { useEffect, useRef, useState } from "react";
import { CallReviewOut } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

/** Custom waveform scrubber: decodes the stereo WAV, renders per-channel
 *  peaks on canvas (left = passenger, right = agent), and syncs a transcript
 *  highlight cursor to playback time. No external audio library. */
export default function AudioTranscriptPlayer({ review }: { review: CallReviewOut }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [durationMs, setDurationMs] = useState(0);
  const peaksRef = useRef<{ left: number[]; right: number[] }>({ left: [], right: [] });
  const [audioError, setAudioError] = useState(false);

  useEffect(() => {
    if (!review.recording_url) return;
    let cancelled = false;

    async function decode() {
      try {
        const res = await fetch(review.recording_url!);
        const buf = await res.arrayBuffer();
        const ctx = new OfflineAudioContext(2, 1, 8000);
        const audio = await ctx.decodeAudioData(buf.slice(0));
        if (cancelled) return;
        const BUCKETS = 240;
        const left: number[] = [];
        const right: number[] = [];
        for (let ch = 0; ch < 2; ch++) {
          const data = audio.getChannelData(Math.min(ch, audio.numberOfChannels - 1));
          const bucketSize = Math.max(1, Math.floor(data.length / BUCKETS));
          const out = ch === 0 ? left : right;
          for (let b = 0; b < BUCKETS; b++) {
            let peak = 0;
            const start = b * bucketSize;
            for (let i = start; i < Math.min(start + bucketSize, data.length); i += 8) {
              peak = Math.max(peak, Math.abs(data[i]));
            }
            out.push(peak);
          }
        }
        peaksRef.current = { left, right };
        setDurationMs(audio.duration * 1000);
        draw(0);
      } catch {
        if (!cancelled) setAudioError(true);
      }
    }
    decode();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [review.recording_url]);

  function draw(progress: number) {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx2d = canvas.getContext("2d");
    if (!ctx2d) return;
    const { left, right } = peaksRef.current;
    const W = (canvas.width = canvas.offsetWidth * 2);
    const H = (canvas.height = 160);
    ctx2d.clearRect(0, 0, W, H);
    const mid = H / 2;
    const n = left.length || 1;
    for (let i = 0; i < n; i++) {
      const x = (i / n) * W;
      const played = i / n <= progress;
      // left channel (passenger) — upper half, emerald
      const lh = (left[i] || 0) * (mid - 12);
      ctx2d.fillStyle = played ? "#34d399" : "#065f46";
      ctx2d.fillRect(x, mid - 6 - lh, Math.max(1, W / n - 1), Math.max(1, lh));
      // right channel (agent) — lower half, sky
      const rh = (right[i] || 0) * (mid - 12);
      ctx2d.fillStyle = played ? "#38bdf8" : "#075985";
      ctx2d.fillRect(x, mid + 6, Math.max(1, W / n - 1), Math.max(1, rh));
    }
    // playhead
    ctx2d.fillStyle = "#f8fafc";
    ctx2d.fillRect(progress * W - 1, 0, 2, H);
  }

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    let raf: number;
    function tick() {
      if (audio && audio.duration) {
        const ms = audio.currentTime * 1000;
        setCurrentMs(ms);
        draw(audio.currentTime / audio.duration);
      }
      raf = requestAnimationFrame(tick);
    }
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function seek(e: React.MouseEvent<HTMLCanvasElement>) {
    const audio = audioRef.current;
    if (!audio || !audio.duration) return;
    const rect = (e.target as HTMLCanvasElement).getBoundingClientRect();
    const frac = (e.clientX - rect.left) / rect.width;
    audio.currentTime = frac * audio.duration;
  }

  function toggle() {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) { audio.play(); setPlaying(true); } else { audio.pause(); setPlaying(false); }
  }

  const activeIdx = (() => {
    let idx = -1;
    review.transcript.forEach((t, i) => {
      if (t.timestamp_ms <= currentMs + 400) idx = i;
    });
    return idx;
  })();

  return (
    <div className="space-y-4">
      {review.recording_url && !audioError ? (
        <>
          <audio ref={audioRef} src={review.recording_url} onEnded={() => setPlaying(false)} preload="auto" />
          <div className="rounded-2xl border border-slate-800 bg-slate-950/80 p-4"><div className="flex items-center gap-3">
            <button onClick={toggle} className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-[#3047ff] text-white shadow-[0_12px_32px_rgba(48,71,255,0.35)] transition-transform hover:scale-105 text-sm font-bold">
              {playing ? "❚❚" : "▶"}
            </button>
            <div className="flex-1">
              <canvas ref={canvasRef} onClick={seek} className="w-full cursor-pointer rounded-xl border border-slate-800 bg-[#030714]" style={{ height: 88 }} />
              <div className="mt-1 flex justify-between text-[10px] text-slate-500">
                <span>{(currentMs / 1000).toFixed(1)}s</span>
                <span><span className="text-emerald-400">■</span> passenger · <span className="text-sky-400">■</span> agent</span>
                <span>{(durationMs / 1000).toFixed(1)}s</span>
              </div>
            </div>
          </div>
          <div className="mono mt-3 flex items-center justify-between border-t border-slate-800/80 pt-3 text-[9px] uppercase tracking-[0.08em] text-slate-500"><span>stereo evidence waveform</span><span>click waveform to seek</span></div>
        </div>
        </>
      ) : (
        <div className="text-xs text-slate-500">{audioError ? "Recording could not be decoded." : "No recording available."}</div>
      )}

      <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
        {review.transcript.map((t, i) => (
          <div key={i} className={`flex ${t.speaker === "agent" ? "justify-start" : "justify-end"}`}>
            <div
              className={`max-w-[80%] rounded-xl px-3 py-2 text-sm transition-colors ${
                i === activeIdx
                  ? t.speaker === "agent" ? "border border-sky-400/60 bg-sky-500/20" : "border border-emerald-400/60 bg-emerald-500/20"
                  : t.speaker === "agent" ? "border border-slate-700/80 bg-slate-900" : "border border-slate-700 bg-slate-800/80"
              }`}
            >
              <div className="text-[10px] uppercase tracking-wide text-slate-400 mb-0.5">
                {t.speaker === "agent" ? "AI Agent" : "Passenger"} · {(t.timestamp_ms / 1000).toFixed(1)}s
              </div>
              {t.text}
            </div>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
        <div className="mb-1 flex flex-wrap gap-1">
          {review.issue_tags.map((t) => <TagBadge key={t} tag={t} />)}
        </div>
        <div className="mono mb-2 text-[9px] uppercase tracking-[0.12em] text-slate-500">ai extraction summary</div><p className="text-sm leading-relaxed text-slate-200">{review.ai_summary}</p>
      </div>
    </div>
  );
}
