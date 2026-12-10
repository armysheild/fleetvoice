"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPatch, OperatorOut } from "@/lib/api";
import BillingPanel from "@/components/BillingPanel";

export default function SettingsPage() {
  const [op, setOp] = useState<OperatorOut | null>(null);
  const [form, setForm] = useState({ routing_mode: "", max_cps: 3, max_concurrency: 50, caller_ids: "", escalation_webhook_url: "", escalation_phone: "" });
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [error, setError] = useState("");

  useEffect(() => {
    apiGet<OperatorOut>("/api/v1/operators/me").then((o) => {
      setOp(o);
      setForm({
        routing_mode: o.routing_mode,
        max_cps: o.max_cps,
        max_concurrency: o.max_concurrency,
        caller_ids: o.caller_id_pool.join("\n"),
        escalation_webhook_url: o.escalation_webhook_url || "",
        escalation_phone: o.escalation_phone || "",
      });
    }).catch((e) => setError(e.message));
  }, []);

  async function save() {
    setState("saving");
    setError("");
    try {
      const updated = await apiPatch<OperatorOut>("/api/v1/operators/me", {
        routing_mode: form.routing_mode,
        max_cps: Number(form.max_cps),
        max_concurrency: Number(form.max_concurrency),
        caller_id_pool: form.caller_ids.split("\n").map((s) => s.trim()).filter(Boolean),
        escalation_webhook_url: form.escalation_webhook_url || null,
        escalation_phone: form.escalation_phone || null,
      });
      setOp(updated);
      setState("saved");
      setTimeout(() => setState("idle"), 2500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "save failed");
      setState("error");
    }
  }

  if (!op && !error) return <div className="text-slate-400">Loading…</div>;

  return (
    <div className="max-w-2xl space-y-8">
      <h1 className="text-2xl font-bold">Operator Settings</h1>
      <BillingPanel />
      {error && <div className="text-red-400 text-sm">{error}</div>}
      {op && (
        <div className="space-y-6">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-5">
            <div>
              <label className="mb-2 block text-xs uppercase tracking-wide text-slate-400">Routing Mode</label>
              <div className="grid grid-cols-2 gap-3">
                {([
                  ["ALL_VOICE", "All Voice", "Every passenger gets an AI voice call 45 min after arrival"],
                  ["HYBRID_WHATSAPP_FIRST", "Hybrid WhatsApp First", "WhatsApp survey first; voice calls only for low ratings, delays, audits"],
                ] as const).map(([value, label, desc]) => (
                  <button key={value} type="button" onClick={() => setForm({ ...form, routing_mode: value })}
                    className={`rounded-xl border p-4 text-left transition-colors ${
                      form.routing_mode === value ? "border-emerald-500 bg-emerald-900/20" : "border-slate-700 bg-slate-950 hover:border-slate-500"
                    }`}>
                    <div className="font-semibold">{label}</div>
                    <div className="mt-1 text-xs text-slate-400">{desc}</div>
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Max CPS (calls/sec)</label>
                <input type="number" min={1} max={10} value={form.max_cps}
                  onChange={(e) => setForm({ ...form, max_cps: Number(e.target.value) })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm" />
              </div>
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Max Concurrent Calls</label>
                <input type="number" min={1} max={200} value={form.max_concurrency}
                  onChange={(e) => setForm({ ...form, max_concurrency: Number(e.target.value) })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm" />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Caller ID Pool (one per line, E.164)</label>
              <textarea rows={4} value={form.caller_ids}
                onChange={(e) => setForm({ ...form, caller_ids: e.target.value })}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm" />
              <div className="mt-1 text-xs text-slate-500">Outbound numbers rotate round-robin to spread carrier spam-flag risk.</div>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
            <h2 className="font-semibold">Urgent Escalation Alerts</h2>
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Escalation webhook URL</label>
              <input value={form.escalation_webhook_url}
                onChange={(e) => setForm({ ...form, escalation_webhook_url: e.target.value })}
                placeholder="https://webhook.site/…"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm" />
              <div className="mt-1 text-xs text-slate-500">
                Receives an instant JSON POST with passenger phone, bus, driver, summary and recording URL whenever
                rash driving, lost luggage, safety threats or a 1-star rating are detected.
              </div>
            </div>
            {op.escalation_webhook_secret && (
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Webhook signing secret</label>
                <input readOnly value={op.escalation_webhook_secret}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-300" />
                <div className="mt-1 text-xs text-slate-500">
                  Verify X-FleetVoice-Signature as HMAC-SHA256(hex) of {"`timestamp.body`"} using this secret.
                </div>
              </div>
            )}
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Supervisor escalation phone</label>
              <input value={form.escalation_phone}
                onChange={(e) => setForm({ ...form, escalation_phone: e.target.value })}
                placeholder="+91…"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm" />
            </div>
          </div>

          <div className="flex items-center gap-4">
            <button onClick={save} disabled={state === "saving"}
              className="rounded-lg bg-emerald-600 px-6 py-2.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50">
              {state === "saving" ? "Saving…" : "Save settings"}
            </button>
            {state === "saved" && <span className="text-sm text-emerald-400">Settings saved.</span>}
          </div>
        </div>
      )}
    </div>
  );
}
