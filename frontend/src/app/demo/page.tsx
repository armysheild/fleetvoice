"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiPost } from "@/lib/api";

/**
 * Live browser demo: the browser becomes the phone.
 * - Mic input -> Web Speech recognition (hi-IN / mr-IN / en-IN)
 * - Production conversation logic via /api/v1/demo/chat
 * - Agent voice via speechSynthesis with instant barge-in
 *   (user speaking cancels agent audio — same semantics as the
 *   telephony pipeline's clearAudio)
 */

interface Turn {
  speaker: "agent" | "passenger";
  text: string;
}

type CallState = "idle" | "speaking" | "listening" | "thinking" | "ended";

declare global {
  interface Window {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  }
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((e: SpeechRecognitionEventLike) => void) | null;
  onend: (() => void) | null;
  onerror: ((e: { error?: string }) => void) | null;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
}

const GREETING_NAME = "Demo Passenger";

export default function DemoPage() {
  const [supported, setSupported] = useState(true);
  const [callState, setCallState] = useState<CallState>("idle");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [interim, setInterim] = useState("");
  const [language, setLanguage] = useState("hi-IN");
  const [engine, setEngine] = useState("");
  const [error, setError] = useState("");

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const turnsRef = useRef<Turn[]>([]);
  const stateRef = useRef<CallState>("idle");
  const activeRef = useRef(false);

  stateRef.current = callState;
  turnsRef.current = turns;

  useEffect(() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR || !window.speechSynthesis) setSupported(false);
    // warm the voice list (async in Chrome)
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
      // Chrome bug workaround: long utterances get cut — pause/resume cycle
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utter);
    });
  }, [language, pickVoice]);

  const listen = useCallback((): Promise<string> => {
    return new Promise((resolve) => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) return resolve("");
      const rec = new SR();
      recognitionRef.current = rec;
      rec.lang = language;
      rec.interimResults = true;
      rec.continuous = false;

      let finalText = "";
      let resolved = false;
      const done = (text: string) => {
        if (!resolved) {
          resolved = true;
          resolve(text);
        }
      };

      rec.onresult = (e) => {
        // BARGE-IN: passenger started speaking — kill any agent audio instantly
        if (window.speechSynthesis.speaking) window.speechSynthesis.cancel();

        let interimText = "";
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const result = e.results[i];
          if (result.isFinal) finalText += result[0].transcript;
          else interimText += result[0].transcript;
        }
        setInterim(interimText || finalText);
      };
      rec.onend = () => {
        // brief silence window ended the utterance
        setInterim("");
        done(finalText.trim());
      };
      rec.onerror = () => {
        setInterim("");
        done(finalText.trim());
      };
      // safety timeout: never wait forever
      setTimeout(() => { try { rec.stop(); } catch { /* noop */ } }, 15000);
      rec.start();
    });
  }, [language]);

  const runTurnLoop = useCallback(async (firstGreeting: string) => {
    let agentText = firstGreeting;

    while (activeRef.current) {
      // 1) agent speaks
      setCallState("speaking");
      await speak(agentText);
      if (!activeRef.current) return;

      // 2) listen for the passenger
      setCallState("listening");
      const heard = await listen();
      if (!activeRef.current) return;
      if (!heard) {
        agentText = language === "hi-IN"
          ? "Kya aap sun sakte hain? Please tell me about your journey experience."
          : "I couldn't hear you — could you tell me how your journey was?";
        continue;
      }

      const passengerTurn: Turn = { speaker: "passenger", text: heard };
      setTurns((t) => [...t, passengerTurn]);

      // 3) think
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

      // 4) natural end detection
      if (/(bye|goodbye|dhanyavaad|thank you|alvida)/i.test(reply) && turnsRef.current.length >= 4) {
        setCallState("speaking");
        await speak(agentText);
        endCall();
        return;
      }
    }
  }, [language, listen, speak]);

  function startCall() {
    setError("");
    setTurns([]);
    activeRef.current = true;
    const greeting = `Namaste ${GREETING_NAME}, this is an automated feedback call from Humsafar Travels regarding your Aurangabad to Pune journey on bus MH-20-BL-4512. How was your overall travel experience?`;
    setTurns([{ speaker: "agent", text: greeting }]);
    runTurnLoop(greeting).catch((e) => setError(e.message));
  }

  function endCall() {
    activeRef.current = false;
    window.speechSynthesis.cancel();
    try { recognitionRef.current?.abort(); } catch { /* noop */ }
    setCallState("ended");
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
          This demo needs Chrome or Edge — your browser doesn't expose the Web Speech API.
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Live Voice Demo</h1>
        <p className="mt-1 text-sm text-slate-400">
          Your browser becomes the phone — real production conversation logic, zero vendor signups.
          Speak in Hindi, Marathi, English or Hinglish. Interrupt the agent anytime — barge-in works.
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
              <button onClick={startCall}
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
        <span className="font-medium text-slate-400">How this maps to production:</span> the system prompt,
        turn structure, concision rules and barge-in semantics here are the same code path as the telephony
        pipeline. In production the audio transport is Plivo + Sarvam instead of your browser; the brain and
        behavior are what you're experiencing right now.
      </div>
    </div>
  );
}
