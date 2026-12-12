"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiPost, apiWsUrl, getToken } from "@/lib/api";

/**
 * Live browser demo: the browser becomes the phone.
 * Microphone PCM is streamed to the backend and recognized by the same Sarvam
 * realtime STT client used by production telephony calls; the conversation
 * brain is the same /api/v1/demo/chat endpoint backed by Sarvam LLM.
 */

interface Turn {
  speaker: "agent" | "passenger";
  text: string;
}

type CallState = "idle" | "speaking" | "listening" | "thinking" | "ended";

interface ListenResult {
  text: string;
  error?: string;
  fatal?: boolean;
}

declare global {
  interface Window {
    webkitAudioContext?: typeof AudioContext;
  }
}

const GREETING_NAME = "Demo Passenger";
const TARGET_SAMPLE_RATE = 8000;

function resampleToPcm16(input: Float32Array, inputRate: number): ArrayBuffer {
  const ratio = inputRate / TARGET_SAMPLE_RATE;
  const outLength = Math.max(1, Math.round(input.length / ratio));
  const out = new Int16Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const position = i * ratio;
    const index = Math.floor(position);
    const fraction = position - index;
    const a = input[Math.min(index, input.length - 1)] || 0;
    const b = input[Math.min(index + 1, input.length - 1)] || a;
    const sample = Math.max(-1, Math.min(1, a + (b - a) * fraction));
    out[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return out.buffer;
}

function microphoneError(err: unknown): string {
  const name = err instanceof DOMException ? err.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return "Microphone permission is blocked. Allow microphone access for this site, then start the call again.";
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return "No usable microphone was found on this device.";
  }
  if (name === "NotReadableError") {
    return "The microphone is busy or unavailable. Close other apps using it and try again.";
  }
  return "Could not access the microphone.";
}

export default function DemoPage() {
  const [supported, setSupported] = useState(true);
  const [callState, setCallState] = useState<CallState>("idle");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [interim, setInterim] = useState("");
  const [language, setLanguage] = useState("auto");
  const [detectedLanguage, setDetectedLanguage] = useState("");
  const [engine, setEngine] = useState("");
  const [error, setError] = useState("");

  const turnsRef = useRef<Turn[]>([]);
  const activeRef = useRef(false);
  const stopListeningRef = useRef<(() => void) | null>(null);
  const detectedLanguageRef = useRef("");

  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);

  useEffect(() => {
    if (!navigator.mediaDevices?.getUserMedia || !window.WebSocket || !window.speechSynthesis) {
      setSupported(false);
    }
    window.speechSynthesis?.getVoices();
  }, []);

  const currentSpeechLanguage = useCallback(() => {
    return language === "auto" ? (detectedLanguageRef.current || "hi-IN") : language;
  }, [language]);

  const pickVoice = useCallback((): SpeechSynthesisVoice | null => {
    const voices = window.speechSynthesis.getVoices();
    const speechLanguage = currentSpeechLanguage();
    const langPrefix = speechLanguage.split("-")[0];
    return (
      voices.find((v) => v.lang === speechLanguage) ||
      voices.find((v) => v.lang.startsWith(langPrefix)) ||
      voices.find((v) => v.lang.startsWith("hi")) ||
      voices.find((v) => v.lang.startsWith("en")) ||
      null
    );
  }, [currentSpeechLanguage]);

  const speak = useCallback((text: string): Promise<void> => {
    return new Promise((resolve) => {
      const utter = new SpeechSynthesisUtterance(text);
      const voice = pickVoice();
      if (voice) utter.voice = voice;
      utter.lang = currentSpeechLanguage();
      utter.rate = 1.0;
      utter.onend = () => resolve();
      utter.onerror = () => resolve();
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utter);
    });
  }, [currentSpeechLanguage, pickVoice]);

  const listenWithSarvam = useCallback(async (): Promise<ListenResult> => {
    if (!getToken()) {
      return { text: "", error: "Please log in again before starting the demo.", fatal: true };
    }
    let ticket = "";
    try {
      ticket = (await apiPost<{ ticket: string }>("/api/v1/demo/stt-ticket", {})).ticket;
    } catch {
      return { text: "", error: "Could not start the local speech service session.", fatal: true };
    }

    return new Promise((resolve) => {
      let stream: MediaStream;
      let audioContext: AudioContext | null = null;
      let source: MediaStreamAudioSourceNode | null = null;
      let processor: ScriptProcessorNode | null = null;
      let silentGain: GainNode | null = null;
      let ws: WebSocket | null = null;
      let opened = false;
      let audioStarted = false;
      let finalText = "";
      let partialText = "";
      let settled = false;
      let stopTimer: number | undefined;
      let finalWaitTimer: number | undefined;

      const cleanup = () => {
        window.clearTimeout(stopTimer);
        window.clearTimeout(finalWaitTimer);
        stopListeningRef.current = null;
        try { processor?.disconnect(); } catch { /* noop */ }
        try { source?.disconnect(); } catch { /* noop */ }
        try { silentGain?.disconnect(); } catch { /* noop */ }
        stream?.getTracks().forEach((track) => track.stop());
        if (audioContext && audioContext.state !== "closed") void audioContext.close().catch(() => undefined);
        try { ws?.close(); } catch { /* noop */ }
      };

      const finish = (result: ListenResult) => {
        if (settled) return;
        settled = true;
        setInterim("");
        cleanup();
        resolve(result);
      };

      const stopCapture = () => {
        try { processor?.disconnect(); } catch { /* noop */ }
        try { source?.disconnect(); } catch { /* noop */ }
        stream?.getTracks().forEach((track) => track.stop());
        if (ws?.readyState === WebSocket.OPEN) {
          try { ws.send(JSON.stringify({ type: "end" })); } catch { /* noop */ }
        }
        finalWaitTimer = window.setTimeout(() => {
          finish({ text: (finalText || partialText).trim() });
        }, 1200);
      };
      stopListeningRef.current = stopCapture;

      navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      }).then((mediaStream) => {
        stream = mediaStream;
        ws = new WebSocket(apiWsUrl("/api/v1/demo/ws/stt", { ticket, language }));
        ws.binaryType = "arraybuffer";

        ws.onopen = () => {
          opened = true;
          try {
            const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
            if (!AudioContextCtor) throw new Error("AudioContext unavailable");
            audioContext = new AudioContextCtor();
            source = audioContext.createMediaStreamSource(stream);
            processor = audioContext.createScriptProcessor(4096, 1, 1);
            silentGain = audioContext.createGain();
            silentGain.gain.value = 0;
            processor.onaudioprocess = (event) => {
              if (ws?.readyState !== WebSocket.OPEN) return;
              const pcm = resampleToPcm16(event.inputBuffer.getChannelData(0), audioContext?.sampleRate || 48000);
              ws.send(pcm);
            };
            source.connect(processor);
            processor.connect(silentGain);
            silentGain.connect(audioContext.destination);
            audioStarted = true;
          } catch {
            finish({ text: "", error: "This browser could not start microphone audio capture.", fatal: true });
          }
        };

        ws.onmessage = (event) => {
          try {
            const message = JSON.parse(String(event.data));
            const transcript = message.data?.transcript || "";
            if (message.type === "transcript.partial") {
              partialText = transcript;
              setInterim(transcript);
            } else if (message.type === "transcript.final") {
              const detected = message.data?.language_code || "";
              if (detected) {
                detectedLanguageRef.current = detected;
                setDetectedLanguage(detected);
              }
              if (transcript) finalText = `${finalText} ${transcript}`.trim();
              finish({ text: (finalText || partialText).trim() });
            } else if (message.type === "error") {
              finish({
                text: (finalText || partialText).trim(),
                error: message.data?.message || "speech recognition failed",
                fatal: true,
              });
            }
          } catch { /* ignore malformed server event */ }
        };

        ws.onerror = () => {
          finish({ text: "", error: "Could not reach the local speech service.", fatal: true });
        };
        ws.onclose = () => {
          if (!settled) {
            finish(opened || audioStarted
              ? { text: (finalText || partialText).trim() }
              : { text: "", error: "Speech service connection failed.", fatal: true });
          }
        };
      }).catch((err) => {
        finish({ text: "", error: microphoneError(err), fatal: true });
      });

      stopTimer = window.setTimeout(stopCapture, 20000);
    });
  }, [language]);

  function endCall() {
    activeRef.current = false;
    window.speechSynthesis.cancel();
    try { stopListeningRef.current?.(); } catch { /* noop */ }
    setCallState("ended");
  }

  const runTurnLoop = useCallback(async (firstGreeting: string) => {
    let agentText = firstGreeting;

    while (activeRef.current) {
      setCallState("speaking");
      await speak(agentText);
      if (!activeRef.current) return;
      await new Promise((resolve) => setTimeout(resolve, 180));

      setCallState("listening");
      const heard = await listenWithSarvam();
      if (!activeRef.current) return;
      if (heard.fatal) {
        setError(heard.error || "Microphone or speech recognition failed.");
        endCall();
        return;
      }
      if (heard.error) setError(heard.error);
      if (!heard.text) {
        agentText = currentSpeechLanguage().startsWith("en")
          ? "I couldn't hear you — could you tell me how your journey was?"
          : "Kya aap sun sakte hain? Please tell me about your journey experience.";
        continue;
      }
      setError("");

      const passengerTurn: Turn = { speaker: "passenger", text: heard.text };
      setTurns((t) => [...t, passengerTurn]);

      setCallState("thinking");
      let reply = "";
      try {
        const resp = await apiPost<{ reply: string; engine: string }>("/api/v1/demo/chat", {
          passenger_name: GREETING_NAME,
          language: language === "auto" ? (detectedLanguageRef.current || "hi-IN") : language,
          conversation: [...turnsRef.current, passengerTurn],
        });
        reply = resp.reply;
        setEngine(resp.engine);
      } catch {
        reply = "Sorry, the line disturbed. Could you repeat?";
      }
      if (!activeRef.current) return;

      const agentTurn: Turn = { speaker: "agent", text: reply };
      setTurns((t) => [...t, agentTurn]);
      agentText = reply;

      if (/(bye|goodbye|dhanyavaad|thank you|alvida)/i.test(reply) && turnsRef.current.length >= 4) {
        setCallState("speaking");
        await speak(agentText);
        endCall();
        return;
      }
    }
  }, [language, listenWithSarvam, speak, currentSpeechLanguage]);

  async function startCall() {
    setError("");
    setTurns([]);
    setDetectedLanguage("");
    detectedLanguageRef.current = "";
    try {
      const probe = await navigator.mediaDevices.getUserMedia({ audio: true });
      probe.getTracks().forEach((track) => track.stop());
    } catch (err) {
      setError(microphoneError(err));
      return;
    }

    activeRef.current = true;
    const greeting = `Namaste ${GREETING_NAME}, this is an automated feedback call from Humsafar Travels regarding your Aurangabad to Pune journey on bus MH-20-BL-4512. How was your overall travel experience?`;
    setTurns([{ speaker: "agent", text: greeting }]);
    runTurnLoop(greeting).catch((e) => {
      setError(e instanceof Error ? e.message : "demo call failed");
      endCall();
    });
  }

  const stateLabel: Record<CallState, string> = {
    idle: "Ready",
    speaking: "Agent is speaking…",
    listening: "Listening — speak now",
    thinking: "Agent is thinking…",
    ended: "Call ended",
  };

  if (!supported) {
    return (
      <div className="panel mx-auto max-w-xl p-6 text-sm text-red-700">
        This demo needs a browser with microphone capture, WebSocket and speech synthesis support. Use current Chrome or Edge and allow microphone access.
      </div>
    );
  }

  const active = callState === "listening" || callState === "speaking" || callState === "thinking";

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">05 / live voice proof</div>
          <h1 className="page-title">Browser voice console</h1>
          <p className="page-subtitle">Your browser becomes the phone using the production Sarvam realtime STT path and the same conversation brain used on passenger calls.</p>
        </div>
        <div className="metric-card min-w-40">
          <div className="metric-label">engine state</div>
          <div className={`mt-3 text-xl font-bold tracking-tight ${active ? "text-blue-700" : "text-emerald-700"}`}>{active ? "active" : "ready"}</div>
          <div className="metric-sub">{language === "auto" ? `auto${detectedLanguage ? `: ${detectedLanguage}` : ""}` : language} · sarvam realtime</div>
        </div>
      </header>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[.9fr_1.1fr]">
        <section className="panel overflow-hidden">
          <div className="border-b border-slate-200/80 px-5 py-4">
            <h2 className="panel-title">Voice session</h2>
            <p className="panel-caption">Microphone → Saaras realtime STT → Sarvam conversation → browser speech output.</p>
          </div>
          <div className="panel-inner flex min-h-[520px] flex-col items-center justify-center text-center">
            <div className={`voice-orb ${active ? "active" : ""} ${callState}`}>
              <div className="orb-ring" />
              <div className="orb-core">
                <div className="voice-bars" aria-hidden="true">
                  {Array.from({ length: 9 }, (_, i) => <span key={i} style={{ animationDelay: `${i * 70}ms` }} />)}
                </div>
              </div>
            </div>
            <div className="mono mt-7 text-[10px] font-semibold uppercase tracking-[0.14em] text-blue-700">{stateLabel[callState]}</div>
            {interim && <div className="mt-4 max-w-md rounded-xl border border-emerald-400/20 bg-emerald-400/8 px-4 py-3 text-sm italic text-emerald-700">“{interim}”</div>}

            <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
              {callState === "idle" || callState === "ended" ? (
                <>
                  <select value={language} onChange={(e) => setLanguage(e.target.value)} className="form-select w-44">
                    <option value="auto">Auto detect</option>
                    <option value="hi-IN">Hindi (hi-IN)</option>
                    <option value="mr-IN">Marathi (mr-IN)</option>
                    <option value="en-IN">English (en-IN)</option>
                  </select>
                  <button onClick={() => void startCall()} className="action-button">start demo call</button>
                </>
              ) : (
                <button onClick={endCall} className="action-button border-red-400/50 bg-red-500 shadow-[0_12px_28px_rgba(239,68,68,0.22)]">end call</button>
              )}
            </div>
            <div className="mono mt-5 flex flex-wrap justify-center gap-2 text-[9px] uppercase tracking-[0.08em] text-slate-500">
              <span className="rounded-full border border-slate-200 px-2 py-1">mic pcm 8khz</span>
              <span className="rounded-full border border-slate-200 px-2 py-1">saaras v4</span>
              <span className="rounded-full border border-slate-200 px-2 py-1">production prompt</span>
            </div>
            {engine && <div className="mono mt-4 text-[10px] uppercase tracking-[0.08em] text-slate-500">brain: {engine}</div>}
            {error && <div className="mt-4 max-w-md rounded-xl border border-red-400/25 bg-red-400/10 px-4 py-3 text-sm text-red-700">{error}</div>}
          </div>
        </section>

        <section className="panel flex min-h-[620px] flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200/80 px-5 py-4">
            <div>
              <h2 className="panel-title">Conversation transcript</h2>
              <p className="panel-caption">Live turns appear exactly as the browser demo hears and speaks them.</p>
            </div>
            <span className="mono text-[10px] uppercase tracking-[0.1em] text-slate-500">{turns.length} turns</span>
          </div>
          <div className="flex-1 space-y-3 overflow-y-auto p-5">
            {turns.length === 0 && (
              <div className="flex h-full flex-col items-center justify-center text-center">
                <div className="empty-wave scale-90" aria-hidden="true"><span /><span /><span /><span /><span /></div>
                <div className="mono rounded-full border border-slate-200 px-3 py-1 text-[9px] uppercase tracking-[0.12em] text-slate-500">waiting for session</div>
                <p className="mt-4 max-w-sm text-sm leading-relaxed text-slate-500">Start the demo and speak naturally in your preferred Indian language or Hinglish. This transcript will become a live voice conversation.</p>
              </div>
            )}
            {turns.map((t, i) => (
              <div key={i} className={`flex ${t.speaker === "agent" ? "justify-start" : "justify-end"}`}>
                <div className={`max-w-[82%] rounded-2xl border px-4 py-3 text-sm leading-relaxed ${t.speaker === "agent" ? "border-slate-200 bg-white" : "border-emerald-400/20 bg-emerald-400/10"}`}>
                  <div className="mono mb-1 text-[9px] uppercase tracking-[0.1em] text-slate-500">
                    {t.speaker === "agent" ? "ai agent" : "you"}
                  </div>
                  {t.text}
                </div>
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className="panel panel-inner">
        <div className="mono mb-2 text-[9px] uppercase tracking-[0.12em] text-slate-500">production mapping</div>
        <p className="max-w-4xl text-sm leading-relaxed text-slate-600">
          This demo sends browser microphone PCM into the same Sarvam realtime STT client used by Plivo calls, then uses the same Sarvam conversation prompt and turn structure. Only final playback transport differs: production calls use Plivo/Sarvam TTS, while this browser demo uses browser speech synthesis.
        </p>
      </section>
    </div>
  );
}
