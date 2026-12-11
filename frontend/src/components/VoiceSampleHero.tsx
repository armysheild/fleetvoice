"use client";

import { useEffect, useRef, useState } from "react";

const segments = [
  {
    speaker: "agent",
    start: 0,
    end: 6.8,
    text: "नमस्ते, Humsafar Travels की Aurangabad से Pune journey के लिए feedback call है। आपकी journey कैसी रही?",
  },
  {
    speaker: "passenger",
    start: 7.2,
    end: 11.4,
    text: "ज़्यादातर सफर अच्छा था, लेकिन AC ठीक से cool नहीं कर रहा था।",
  },
  {
    speaker: "agent",
    start: 11.8,
    end: 18.4,
    text: "समझ गई। AC cooling की issue हमने escalate कर दी है। Driver और staff का behaviour कैसा रहा?",
  },
  {
    speaker: "passenger",
    start: 18.8,
    end: 21.8,
    text: "Driver behaviour अच्छा था और bus time पर पहुँची।",
  },
  {
    speaker: "agent",
    start: 22.1,
    end: 26.3,
    text: "धन्यवाद! आपकी feedback हमारे लिए बहुत महत्वपूर्ण है।",
  },
];

function fmt(seconds: number) {
  return `${Math.floor(seconds / 60)}:${Math.floor(seconds % 60).toString().padStart(2, "0")}`;
}

export default function VoiceSampleHero() {
  const audioRef = useRef<HTMLAudioElement>(null);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const [peaks, setPeaks] = useState<number[]>([]);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(26.2);

  useEffect(() => {
    let cancelled = false;
    async function decodePeaks() {
      try {
        const response = await fetch("/audio/fleetvoice-sample-call.mp3");
        const buffer = await response.arrayBuffer();
        const context = new OfflineAudioContext(1, 1, 8000);
        const audio = await context.decodeAudioData(buffer.slice(0));
        if (cancelled) return;
        const data = audio.getChannelData(0);
        const buckets = 76;
        const size = Math.max(1, Math.floor(data.length / buckets));
        const next: number[] = [];
        for (let bucket = 0; bucket < buckets; bucket++) {
          let peak = 0;
          const start = bucket * size;
          for (let i = start; i < Math.min(start + size, data.length); i += 12) {
            peak = Math.max(peak, Math.abs(data[i]));
          }
          next.push(peak);
        }
        const max = Math.max(...next, 0.01);
        setPeaks(next.map((peak) => Math.max(0.14, peak / max)));
      } catch {
        // The deterministic fallback waveform below still renders if decode fails.
      }
    }
    void decodePeaks();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    let raf = 0;
    const element = audio;
    function tick() {
      setTime(element.currentTime);
      if (element.duration) setDuration(element.duration);
      raf = requestAnimationFrame(tick);
    }
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  function toggle() {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      void audio.play();
      setPlaying(true);
    } else {
      audio.pause();
      setPlaying(false);
    }
  }

  function seek(e: React.MouseEvent<HTMLDivElement>) {
    const audio = audioRef.current;
    if (!audio || !audio.duration) return;
    const rect = e.currentTarget.getBoundingClientRect();
    audio.currentTime = ((e.clientX - rect.left) / rect.width) * audio.duration;
  }

  const progress = Math.min(1, time / duration);
  const active = segments.findIndex((s) => time >= s.start && time <= s.end);

  useEffect(() => {
    if (!playing || active < 0 || !transcriptRef.current) return;
    const line = transcriptRef.current.children[active] as HTMLElement | undefined;
    if (line) transcriptRef.current.scrollTo({ top: Math.max(0, line.offsetTop - 34), behavior: "smooth" });
  }, [active, playing]);

  return (
    <div className="voice-hero-card">
      <audio
        ref={audioRef}
        src="/audio/fleetvoice-sample-call.mp3"
        preload="auto"
        onEnded={() => setPlaying(false)}
        onPause={() => setPlaying(false)}
        onPlay={() => setPlaying(true)}
      />
      <div className="voice-hero-header">
        <div>
          <span className="mono text-blue">fleetvoice/call-proof</span>
          <span className="mono muted"> [synthetic sample]</span>
        </div>
        <span className="live-dot"><span /> voice ai</span>
      </div>

      <div className="wave-panel" onClick={seek} role="button" tabIndex={0} aria-label="Seek sample call">
        <div className="scanline" style={{ left: `${progress * 100}%` }} />
        <div className="waveform">
          {Array.from({ length: 76 }, (_, i) => {
            const fallback = 0.24 + Math.abs(Math.sin(i * 0.54)) * 0.58 + Math.abs(Math.sin(i * 0.17)) * 0.18;
            const wave = peaks[i] ?? fallback;
            const played = i / 76 <= progress;
            return (
              <span
                key={i}
                className={`${played ? "played" : ""} ${playing ? "animated" : ""}`}
                style={{ height: `${Math.round(wave * 78)}%`, animationDelay: `${(i % 12) * 45}ms` }}
              />
            );
          })}
        </div>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); toggle(); }}
          className="play-button"
          aria-label={playing ? "Pause sample call" : "Play sample call"}
        >
          {playing ? "❚❚" : "▶"}
        </button>
      </div>

      <div className="voice-meta">
        <span>{fmt(time)} / {fmt(duration)}</span>
        <span>saaras v4 · bulbul v4</span>
        <span>hi-IN hinglish</span>
      </div>

      <div className="sample-transcript" ref={transcriptRef}>
        {segments.map((segment, index) => (
          <div key={segment.text} className={`sample-line ${index === active ? "active" : ""} ${segment.speaker}`}>
            <span className="sample-speaker">{segment.speaker}</span>
            <p>{segment.text}</p>
          </div>
        ))}
      </div>

      <div className="extraction-strip">
        <div>
          <span className="mono muted">structured output</span>
          <strong>rating 3 · AC_COOLING</strong>
        </div>
        <div>
          <span className="mono muted">operations</span>
          <strong>issue tagged · escalation ready</strong>
        </div>
      </div>
    </div>
  );
}
