"use client";

import { useState } from "react";
import { apiPost, CallJobOut } from "@/lib/api";

export default function TestCallDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [form, setForm] = useState({ passenger_name: "", passenger_phone: "", route_name: "Aurangabad to Pune", bus_number: "MH-20-BL-4512" });
  const [state, setState] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [result, setResult] = useState<CallJobOut | null>(null);
  const [error, setError] = useState("");

  if (!open) return null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setState("sending");
    setError("");
    try {
      const job = await apiPost<CallJobOut>("/api/v1/calls/test-call", {
        ...form,
        passenger_phone: form.passenger_phone.startsWith("+") ? form.passenger_phone : `+91${form.passenger_phone.replace(/\D/g, "").slice(-10)}`,
      });
      setResult(job);
      setState("done");
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed");
      setState("error");
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60" onClick={onClose}>
      <div className="h-full w-full max-w-md border-l border-slate-700 bg-slate-900 p-6" onClick={(e) => e.stopPropagation()}>
        <div className="mb-6 flex items-center justify-between">
          <h2 className="text-lg font-bold">Test Call Now</h2>
          <button onClick={onClose} className="rounded-lg bg-slate-800 px-3 py-1 text-sm hover:bg-slate-700">Close</button>
        </div>
        <p className="mb-4 text-sm text-slate-400">
          Place an immediate live outbound call to your own phone and talk to the AI feedback agent.
          The dialer picks it up within seconds.
        </p>
        {state !== "done" ? (
          <form onSubmit={submit} className="space-y-4">
            {([
              ["passenger_name", "Your name", "e.g. Suresh Supervisor"],
              ["passenger_phone", "Your phone (10-digit Indian mobile)", "9876543210"],
              ["route_name", "Route", "Aurangabad to Pune"],
              ["bus_number", "Bus number", "MH-20-BL-4512"],
            ] as const).map(([key, label, ph]) => (
              <div key={key}>
                <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">{label}</label>
                <input
                  required
                  value={form[key]}
                  placeholder={ph}
                  onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                />
              </div>
            ))}
            {state === "error" && <div className="text-sm text-red-400">{error}</div>}
            <button type="submit" disabled={state === "sending"}
              className="w-full rounded-lg bg-emerald-600 py-2.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50">
              {state === "sending" ? "Placing call…" : "Call me now"}
            </button>
          </form>
        ) : (
          <div className="rounded-xl border border-emerald-700 bg-emerald-900/20 p-5 space-y-2">
            <div className="font-semibold text-emerald-300">Call queued successfully</div>
            <div className="text-sm text-slate-300">Job ID: <span className="font-mono text-xs">{result!.id}</span></div>
            <div className="text-sm text-slate-300">Dialing: <span className="font-mono">{result!.passenger_phone}</span></div>
            <div className="text-sm text-slate-400">Keep your phone handy — the AI agent will greet you by name and ask about your {form.route_name} journey.</div>
            <button onClick={() => { setState("idle"); onClose(); }}
              className="mt-2 rounded-lg bg-slate-800 px-4 py-2 text-sm hover:bg-slate-700">Done</button>
          </div>
        )}
      </div>
    </div>
  );
}
