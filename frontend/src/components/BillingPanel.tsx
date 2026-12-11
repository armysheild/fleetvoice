"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";

interface Plan {
  tier: string;
  price_inr?: number;
  price_inr_monthly?: number;
  minutes?: number;
  monthly_minutes?: number;
  effective_rate_per_minute: number;
  current: boolean;
}

interface Usage {
  plan_tier: string;
  minutes_used: number;
  monthly_minute_quota: number;
  minute_credit_minutes?: number;
  minute_balance_minutes?: number;
  usage_pct: number;
  minutes_remaining: number;
  estimated_cost_inr: number;
  quota_exhausted: boolean;
}

declare global {
  interface Window {
    Razorpay?: new (options: Record<string, unknown>) => { open: () => void };
  }
}

function loadRazorpayScript(): Promise<boolean> {
  return new Promise((resolve) => {
    if (window.Razorpay) return resolve(true);
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve(true);
    script.onerror = () => resolve(false);
    document.body.appendChild(script);
  });
}

export default function BillingPanel() {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [keyId, setKeyId] = useState<string | null>(null);
  const [state, setState] = useState<{ tier: string; status: "idle" | "working" | "done" | "error"; message?: string }>({ tier: "", status: "idle" });

  function refresh() {
    apiGet<{ plans: Plan[]; razorpay_key_id: string | null }>("/api/v1/billing/plans")
      .then((r) => { setPlans(r.plans); setKeyId(r.razorpay_key_id); }).catch(() => {});
    apiGet<Usage>("/api/v1/analytics/usage").then(setUsage).catch(() => {});
  }

  useEffect(refresh, []);

  async function upgrade(tier: string) {
    setState({ tier, status: "working" });
    try {
      const order = await apiPost<{ order_id: string; amount_paise: number; key_id: string; plan_tier: string }>(
        "/api/v1/billing/order", { plan_tier: tier });

      const loaded = await loadRazorpayScript();
      if (!loaded || !window.Razorpay) throw new Error("could not load payment checkout");

      const rzp = new window.Razorpay({
        key: order.key_id,
        amount: order.amount_paise,
        currency: "INR",
        order_id: order.order_id,
        name: "FleetVoice AI",
        description: `${tier} prepaid minute pack`,
        handler: async (response: { razorpay_payment_id: string; razorpay_order_id: string; razorpay_signature: string }) => {
          try {
            await apiPost("/api/v1/billing/verify", {
              order_id: response.razorpay_order_id,
              payment_id: response.razorpay_payment_id,
              signature: response.razorpay_signature,
              plan_tier: tier,
            });
            setState({ tier, status: "done" });
            refresh();
          } catch {
            setState({ tier, status: "error", message: "payment verification failed — contact support" });
          }
        },
        modal: { ondismiss: () => setState({ tier: "", status: "idle" }) },
        theme: { color: "#3047ff" },
      });
      rzp.open();
    } catch (e) {
      setState({ tier, status: "error", message: e instanceof Error ? e.message : "upgrade failed" });
    }
  }

  if (!usage) return null;

  return (
    <div className="panel overflow-hidden">
      <div className="border-b border-slate-200/80 px-5 py-4"><h2 className="panel-title">Plan and prepaid billing</h2><p className="panel-caption">₹3.20 per connected minute · 30-second minimum · credits do not expire.</p></div><div className="panel-inner space-y-5">

      <div>
        <div className="mb-1 flex justify-between text-sm">
          <span className="text-slate-700">
            {usage.plan_tier} pack — {usage.minutes_used.toLocaleString()} of {(usage.minute_credit_minutes ?? usage.monthly_minute_quota).toLocaleString()} prepaid minutes used
          </span>
          <span className={usage.usage_pct > 80 ? "text-red-600" : "text-slate-600"}>{usage.usage_pct}%</span>
        </div>
        <div className="h-2.5 rounded-full bg-slate-100">
          <div className={`h-2.5 rounded-full ${usage.usage_pct > 80 ? "bg-red-500" : "bg-emerald-500"}`}
            style={{ width: `${Math.min(100, usage.usage_pct)}%` }} />
        </div>
        <div className="mt-1 text-xs text-slate-500">
          {(usage.minute_balance_minutes ?? usage.minutes_remaining).toLocaleString()} minutes remaining · prepaid minutes do not expire · billing uses a 30-second minimum per answered call
        </div>
        {usage.quota_exhausted && (
          <div className="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            Prepaid minute balance exhausted — outbound dialing is paused. Buy more minutes below to resume immediately.
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {plans.map((p) => (
          <div key={p.tier}
            className={`rounded-2xl border p-4 transition-colors ${p.current ? "border-blue-400/50 bg-blue-500/10" : "border-slate-200 bg-white/80 hover:border-slate-300"}`}>
            <div className="font-semibold">{p.tier}</div>
            <div className="mt-1 text-xl font-bold">{(p.price_inr ?? p.price_inr_monthly ?? 0) === 0 ? "Free" : `₹${(p.price_inr ?? p.price_inr_monthly ?? 0).toLocaleString()}`}<span className="text-xs font-normal text-slate-500">{(p.price_inr ?? p.price_inr_monthly ?? 0) === 0 ? "" : " one-time"}</span></div>
            <div className="mt-1 text-xs text-slate-600">{(p.minutes ?? p.monthly_minutes ?? 0).toLocaleString()} prepaid min · ₹{p.effective_rate_per_minute}/min</div>
            {p.current ? (
              <div className="mono mt-3 text-[10px] font-semibold uppercase tracking-[0.09em] text-blue-700">Current plan</div>
            ) : p.tier !== "TRIAL" ? (
              <button
                onClick={() => upgrade(p.tier)}
                disabled={!keyId || (state.status === "working" && state.tier === p.tier)}
                className="action-button mt-3 min-h-9 w-full text-xs disabled:opacity-40"
              >
                {state.status === "working" && state.tier === p.tier ? "Opening checkout…" : "Buy minutes"}
              </button>
            ) : <div className="mt-3 text-xs text-slate-600">included once</div>}
            {state.tier === p.tier && state.status === "done" && (
              <div className="mt-2 text-xs text-emerald-600">Plan activated!</div>
            )}
            {state.tier === p.tier && state.status === "error" && (
              <div className="mt-2 text-xs text-red-600">{state.message}</div>
            )}
          </div>
        ))}
      </div>
      {!keyId && (
        <div className="text-xs text-slate-500">
          Online payments activate once the platform configures Razorpay keys. Contact sales for manual minute purchase.
        </div>
      )}
      </div>
    </div>
  );
}
