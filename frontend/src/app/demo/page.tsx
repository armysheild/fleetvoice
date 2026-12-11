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
  const [language, setLanguage] = useState("hi-IN");
  const [engine, setEngine] = useState("");
  const [error, setError] = useState("");

  const turnsRef = useRef<Turn[]>([]);
  const activeRef = useRef(false);
  const stopListeningRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);

  useEffect(() => {
    if (!navigator.mediaDevices?.getUserMedia || !window.WebSocket || !window.speechSynthesis) {
      setSupported(false);
    }
    window.speechSynthesis?.getVoices();
  }, []);

  const pickVoice = useCallback((): SpeechSynthesisVoice | null => {
    const voices = window.speechSynthesis.getVoices();
    const langPrefix = language.split("-")[0];
    return (
      voices.find((v) => v.lang === language) ||
      voices.find((v) => v.lang.startsWith(langPrefix)) ||
      voices.find((v) => v.lang.startsWith("hi")) ||
      voices.find((v) => v.lang.startsWith("en")) ||
      null
    );
  }, [language]);

  const speak = useCallback((text: string): Promise<void> => {
    return new Promise((resolve) => {
      const utter = new SpeechSynthesisUtterance(text);
      const voice = pickVoice();
      if (voice) utter.voice = voice;
      utter.lang = language;
      utter.rate = 1.0;
      utter.onend = () => resolve();
      utter.onerror = () => resolve();
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utter);
    });
  }, [language, pickVoice]);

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
        agentText = language === "hi-IN"
          ? "Kya aap sun sakte hain? Please tell me about your journey experience."
          : "I couldn't hear you — could you tell me how your journey was?";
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
          language,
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
  }, [language, listenWithSarvam, speak]);

  async function startCall() {
    setError("");
    setTurns([]);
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
      <div className="max-w-xl">
        <h1 className="text-2xl font-bold mb-4">Live Voice Demo</h1>
        <div className="rounded-xl border border-red-700 bg-red-900/20 p-5 text-sm">
          This demo needs a browser with microphone capture, WebSocket and speech synthesis support.
          Use current Chrome or Edge and allow microphone access.
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Live Voice Demo</h1>
        <p className="mt-1 text-sm text-slate-400">
          Your browser becomes the phone. Microphone audio is recognized by the production Sarvam STT path,
          and replies use the production Sarvam conversation logic. Allow microphone access when prompted.
        </p>
      </div>

      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 text-center space-y-4">
        <div className={`mx-auto flex h-24 w-24 items-center justify-center rounded-full text-3xl transition-all ${
          callState === "listening" ? "bg-emerald-600 animate-pulse" :
          callState === "speaking" ? "bg-sky-600" :
          callState === "thinking" ? "bg-amber-600 animate-pulse" : "bg-slate-700"
        }`}>
          {callState === "listening" ? "🎙" : callState === "speaking" ? "🔊" : callState === "thinking" ? "…" : "📞"}
        </div>
        <div className="text-sm font-medium text-slate-300">{stateLabel[callState]}</div>
        {interim && <div className="text-sm italic text-emerald-300">“{interim}”</div>}

        <div className="flex items-center justify-center gap-3">
          {callState === "idle" || callState === "ended" ? (
            <>
              <select value={language} onChange={(e) => setLanguage(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm">
                <option value="hi-IN">Hindi (hi-IN)</option>
                <option value="mr-IN">Marathi (mr-IN)</option>
                <option value="en-IN">English (en-IN)</option>
              </select>
              <button onClick={() => void startCall()}
                className="rounded-lg bg-emerald-600 px-6 py-2.5 font-semibold text-white hover:bg-emerald-500">
                Start demo call
              </button>
            </>
          ) : (
            <button onClick={endCall}
              className="rounded-lg bg-red-600 px-6 py-2.5 font-semibold text-white hover:bg-red-500">
              End call
            </button>
          )}
        </div>
        {engine && <div className="text-xs text-slate-500">brain: {engine}</div>}
        {error && <div className="text-xs text-red-400">{error}</div>}
      </div>

      <div className="space-y-2">
        {turns.map((t, i) => (
          <div key={i} className={`flex ${t.speaker === "agent" ? "justify-start" : "justify-end"}`}>
            <div className={`max-w-[80%] rounded-xl px-3 py-2 text-sm ${t.speaker === "agent" ? "bg-slate-800" : "bg-emerald-900/40"}`}>
              <div className="mb-0.5 text-[10px] uppercase tracking-wide text-slate-400">
                {t.speaker === "agent" ? "AI Agent" : "You"}
              </div>
              {t.text}
            </div>
          </div>
        ))}
      </div>

      <div className="rounded-lg bg-slate-900/40 p-4 text-xs text-slate-500">
        <span className="font-medium text-slate-400">How this maps to production:</span> this demo now sends
        browser microphone PCM into the same Sarvam realtime STT client used by Plivo calls, then uses the
        same Sarvam conversation prompt and turn structure. Only the final audio playback transport differs:
        production calls use Plivo/Sarvam TTS, while this browser demo uses browser speech synthesis.
      </div>
    </div>
  );
}
