"use client";

import { useEffect, useRef, useState } from "react";

const moments = [
  {
    id: "opening",
    label: "opening",
    start: 0,
    end: 6.8,
    voice: "Kavya · Hindi conversational",
    text: "नमस्ते, Humsafar Travels की Aurangabad से Pune journey के लिए feedback call है। आपकी journey कैसी रही?",
  },
  {
    id: "issue",
    label: "issue detection",
    start: 7.2,
    end: 11.4,
    voice: "Passenger · natural Hinglish",
    text: "ज़्यादातर सफर अच्छा था, लेकिन AC ठीक से cool नहीं कर रहा था।",
  },
  {
    id: "response",
    label: "ai response",
    start: 11.8,
    end: 18.4,
    voice: "Kavya · contextual reply",
    text: "समझ गई। AC cooling की issue हमने escalate कर दी है। Driver और staff का behaviour कैसा रहा?",
  },
  {
    id: "closeout",
    label: "resolution",
    start: 18.8,
    end: 26.3,
    voice: "Complete call · structured output",
    text: "Driver behaviour अच्छा था और bus time पर पहुँची। धन्यवाद! आपकी feedback हमारे लिए बहुत महत्वपूर्ण है।",
  },
];

function fmt(seconds: number) {
  return `${Math.floor(seconds / 60)}:${Math.floor(seconds % 60).toString().padStart(2, "0")}`;
}

export default function LoginVoiceProof() {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(26.2);
  const [peaks, setPeaks] = useState<number[]>([]);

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

  useEffect(() => {
    let cancelled = false;
    async function decodePeaks() {
      try {
        const response = await fetch("/audio/fleetvoice-sample-call.mp3");
        const buffer = await response.arrayBuffer();
        const context = new OfflineAudioContext(1, 1, 8000);
        const decoded = await context.decodeAudioData(buffer.slice(0));
        if (cancelled) return;
        const data = decoded.getChannelData(0);
        const buckets = 58;
        const size = Math.max(1, Math.floor(data.length / buckets));
        const next: number[] = [];
        for (let bucket = 0; bucket < buckets; bucket++) {
          let peak = 0;
          const start = bucket * size;
          for (let i = start; i < Math.min(start + size, data.length); i += 12) peak = Math.max(peak, Math.abs(data[i]));
          next.push(peak);
        }
        const max = Math.max(...next, 0.01);
        setPeaks(next.map((peak) => Math.max(0.12, peak / max)));
      } catch { /* deterministic fallback remains */ }
    }
    void decodePeaks();
    return () => { cancelled = true; };
  }, []);

  const activeIndex = Math.max(0, moments.findIndex((m) => time >= m.start && time <= m.end));
  const active = moments[activeIndex] || moments[0];
  const progress = Math.min(1, time / duration);

  function toggle() {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) void audio.play(); else audio.pause();
  }

  function playMoment(index: number) {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = moments[index].start;
    setTime(moments[index].start);
    void audio.play();
  }

  function seek(e: React.MouseEvent<HTMLDivElement>) {
    const audio = audioRef.current;
    if (!audio || !audio.duration) return;
    const rect = e.currentTarget.getBoundingClientRect();
    audio.currentTime = ((e.clientX - rect.left) / rect.width) * audio.duration;
  }

  return (
    <div className="login-voice-proof">
      <audio ref={audioRef} src="/audio/fleetvoice-sample-call.mp3" preload="auto" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
      <div className="proof-tabs" role="tablist" aria-label="Sample call moments">
        {moments.map((moment, index) => (
          <button key={moment.id} type="button" onClick={() => playMoment(index)} className={index === activeIndex ? "active" : ""}>
            {moment.label}
          </button>
        ))}
      </div>
      <div className="proof-voice-label"><span /> {active.voice}</div>
      <p className="proof-transcript">{active.text}</p>
      <div className="proof-wave" onClick={seek} role="button" tabIndex={0} aria-label="Seek sample call evidence">
        {Array.from({ length: 58 }, (_, i) => {
          const fallback = 0.2 + Math.abs(Math.sin(i * 0.51)) * 0.62 + Math.abs(Math.sin(i * 0.19)) * 0.18;
          const played = i / 58 <= progress;
          return <span key={i} className={played ? "played" : ""} style={{ height: `${Math.round((peaks[i] ?? fallback) * 82)}%` }} />;
        })}
        <i className="proof-scanline" style={{ left: `${progress * 100}%` }} />
      </div>
      <div className="proof-controls">
        <button type="button" onClick={toggle}>{playing ? "❚❚ playing" : "▶ play evidence"}</button>
        <span>{fmt(time)} / {fmt(duration)}</span>
      </div>
    </div>
  );
}
