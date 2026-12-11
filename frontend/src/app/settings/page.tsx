"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPatch, OperatorOut } from "@/lib/api";
import BillingPanel from "@/components/BillingPanel";

export default function SettingsPage() {
  const [op, setOp] = useState<OperatorOut | null>(null);
  const [form, setForm] = useState({ routing_mode: "", max_cps: 3, max_concurrency: 50, caller_ids: "", escalation_webhook_url: "", escalation_phone: "" });
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [error, setError] = useState("");
  const [showSecret, setShowSecret] = useState(false);
  const [copiedSecret, setCopiedSecret] = useState(false);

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

  async function copySecret() {
    if (!op?.escalation_webhook_secret) return;
    await navigator.clipboard.writeText(op.escalation_webhook_secret);
    setCopiedSecret(true);
    setTimeout(() => setCopiedSecret(false), 1600);
  }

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

  if (!op && !error) return <div className="mono text-xs uppercase tracking-[0.18em] text-slate-500">loading operator controls…</div>;

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">06 / operator controls</div>
          <h1 className="page-title">Settings and guardrails</h1>
          <p className="page-subtitle">Control prepaid minutes, outreach routing, dialing concurrency, caller IDs and urgent escalation delivery from one operations surface.</p>
        </div>
        {op && (
          <button onClick={save} disabled={state === "saving"} className="action-button disabled:opacity-50">
            {state === "saving" ? "saving…" : "save settings"}
          </button>
        )}
      </header>

      {error && <div className="panel panel-inner text-sm text-red-300">{error}</div>}
      {state === "saved" && <div className="panel border-emerald-400/25 bg-emerald-400/10 p-4 text-sm text-emerald-200">Settings saved.</div>}

      <BillingPanel />

      {op && (
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-[1.15fr_.85fr]">
          <section className="panel overflow-hidden">
            <div className="border-b border-slate-800/80 px-5 py-4">
              <h2 className="panel-title">Outreach routing</h2>
              <p className="panel-caption">Choose the cost and channel strategy for passenger feedback.</p>
            </div>
            <div className="panel-inner space-y-6">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {([
                  ["ALL_VOICE", "All Voice", "Every passenger gets an AI voice call 45 min after arrival", "maximum coverage"],
                  ["HYBRID_WHATSAPP_FIRST", "Hybrid WhatsApp First", "WhatsApp survey first; voice calls only for low ratings, delays, audits", "lowest cost"],
                ] as const).map(([value, label, desc, meta]) => (
                  <button key={value} type="button" onClick={() => setForm({ ...form, routing_mode: value })}
                    className={`rounded-2xl border p-5 text-left transition-all ${
                      form.routing_mode === value ? "border-blue-400/60 bg-blue-500/12 shadow-[0_0_0_3px_rgba(48,71,255,0.08)]" : "border-slate-800 bg-slate-950/50 hover:border-slate-600"
                    }`}>
                    <div className="flex items-center justify-between gap-3">
                      <div className="font-semibold tracking-tight text-white">{label}</div>
                      <span className="mono text-[9px] uppercase tracking-[0.1em] text-blue-300">{meta}</span>
                    </div>
                    <div className="mt-2 text-sm leading-relaxed text-slate-400">{desc}</div>
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="form-label">max cps (calls/sec)</label>
                  <input type="number" min={1} max={10} value={form.max_cps}
                    onChange={(e) => setForm({ ...form, max_cps: Number(e.target.value) })} className="form-input" />
                </div>
                <div>
                  <label className="form-label">max concurrent calls</label>
                  <input type="number" min={1} max={200} value={form.max_concurrency}
                    onChange={(e) => setForm({ ...form, max_concurrency: Number(e.target.value) })} className="form-input" />
                </div>
              </div>

              <div>
                <label className="form-label">caller id pool · one per line · e.164</label>
                <textarea rows={5} value={form.caller_ids}
                  onChange={(e) => setForm({ ...form, caller_ids: e.target.value })}
                  className="form-textarea font-mono" />
                <div className="mt-2 text-xs leading-relaxed text-slate-500">Outbound numbers rotate round-robin to spread carrier spam-flag risk.</div>
              </div>
            </div>
          </section>

          <section className="panel overflow-hidden">
            <div className="border-b border-slate-800/80 px-5 py-4">
              <h2 className="panel-title">Urgent escalation alerts</h2>
              <p className="panel-caption">Signed webhook delivery for safety, luggage and one-star events.</p>
            </div>
            <div className="panel-inner space-y-5">
              <div>
                <label className="form-label">escalation webhook url</label>
                <input value={form.escalation_webhook_url}
                  onChange={(e) => setForm({ ...form, escalation_webhook_url: e.target.value })}
                  placeholder="https://webhook.site/…" className="form-input font-mono" />
                <div className="mt-2 text-xs leading-relaxed text-slate-500">
                  Receives an instant JSON POST with passenger phone, bus, driver, summary and recording URL whenever rash driving, lost luggage, safety threats or a 1-star rating are detected.
                </div>
              </div>
              {op.escalation_webhook_secret && (
                <div>
                  <label className="form-label">webhook signing secret</label>
                  <div className="flex gap-2">
                    <input readOnly type={showSecret ? "text" : "password"} value={op.escalation_webhook_secret} className="form-input font-mono text-xs text-slate-300" />
                    <button type="button" onClick={() => setShowSecret((v) => !v)} className="ghost-button shrink-0 px-3 py-2 text-[10px]">
                      {showSecret ? "hide" : "reveal"}
                    </button>
                    <button type="button" onClick={copySecret} className="ghost-button shrink-0 px-3 py-2 text-[10px]">
                      {copiedSecret ? "copied" : "copy"}
                    </button>
                  </div>
                  <div className="mt-2 text-xs leading-relaxed text-slate-500">
                    Verify X-FleetVoice-Signature as HMAC-SHA256(hex) of {"`timestamp.body`"} using this secret.
                  </div>
                </div>
              )}
              <div>
                <label className="form-label">supervisor escalation phone</label>
                <input value={form.escalation_phone}
                  onChange={(e) => setForm({ ...form, escalation_phone: e.target.value })}
                  placeholder="+91…" className="form-input font-mono" />
              </div>
              <div className="rounded-xl border border-blue-400/20 bg-blue-400/8 p-4 text-sm leading-relaxed text-blue-100">
                Escalations are evidence-first: recording, transcript, extracted tags and operational context are attached before your team acts.
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
