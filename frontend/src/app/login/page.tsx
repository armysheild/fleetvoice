"use client";

import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { apiBase, setToken } from "@/lib/api";

interface TokenResponse {
  token: string;
  user: { full_name: string; operator_name: string; role: string };
}

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [form, setForm] = useState({ email: "", password: "", full_name: "", operator_name: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = mode === "login"
        ? { email: form.email, password: form.password }
        : { email: form.email, password: form.password, full_name: form.full_name, operator_name: form.operator_name };
      const res = await fetch(`${apiBase()}/api/v1/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({}));
        throw new Error(detail.detail || `${mode} failed`);
      }
      const data: TokenResponse = await res.json();
      setToken(data.token);
      router.push("/overview");
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-shell">
      <section className="auth-proof">
        <Link href="/" className="brand-lockup">
          <span className="brand-mark"><i /></span>
          <span><strong>FleetVoice</strong><small>voice operations ai</small></span>
        </Link>
        <div className="auth-proof-copy">
          <div className="section-index"><span>access</span><i /> operator cockpit <em>phone + whatsapp</em></div>
          <h1>Run passenger feedback like infrastructure.</h1>
          <p>Sign in to monitor live calls, hear passenger evidence, control campaigns and act on urgent fleet-quality signals.</p>
        </div>
        <div className="auth-proof-grid">
          <div><span>01</span><strong>voice evidence</strong><small>recordings + transcripts</small></div>
          <div><span>02</span><strong>urgent escalation</strong><small>safety-first operations</small></div>
          <div><span>03</span><strong>prepaid control</strong><small>₹3.20 connected minute</small></div>
        </div>
      </section>

      <section className="auth-panel-wrap">
        <div className="auth-card">
          <div className="auth-card-head">
            <div>
              <div className="mono text-[10px] font-semibold uppercase tracking-[0.14em] text-blue-300">operator access</div>
              <h2>{mode === "login" ? "Welcome back" : "Create your fleet"}</h2>
            </div>
            <Link href="/" className="auth-home">home →</Link>
          </div>

          <div className="auth-tabs">
            {(["login", "signup"] as const).map((m) => (
              <button key={m} type="button" onClick={() => { setMode(m); setError(""); }}
                className={mode === m ? "active" : ""}>
                {m === "login" ? "sign in" : "new operator"}
              </button>
            ))}
          </div>

          <form onSubmit={submit} className="mt-6 space-y-4">
            {mode === "signup" && (
              <>
                <div>
                  <label className="auth-label">company / fleet name</label>
                  <input required value={form.operator_name} placeholder="e.g. Sharma Transports"
                    onChange={(e) => setForm({ ...form, operator_name: e.target.value })} className="auth-input" />
                </div>
                <div>
                  <label className="auth-label">your full name</label>
                  <input required value={form.full_name} placeholder="e.g. Anil Sharma"
                    onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="auth-input" />
                </div>
              </>
            )}
            <div>
              <label className="auth-label">email</label>
              <input required type="email" value={form.email} placeholder="you@fleet.in"
                onChange={(e) => setForm({ ...form, email: e.target.value })} className="auth-input" />
            </div>
            <div>
              <label className="auth-label">password</label>
              <input required type="password" minLength={8} value={form.password} placeholder={mode === "signup" ? "minimum 8 characters" : ""}
                onChange={(e) => setForm({ ...form, password: e.target.value })} className="auth-input" />
            </div>

            {error && <div className="rounded-xl border border-red-400/25 bg-red-400/10 px-3 py-2 text-sm text-red-200">{error}</div>}

            <button type="submit" disabled={busy} className="action-button min-h-12 w-full disabled:opacity-50">
              {busy ? "please wait…" : mode === "login" ? "sign in to cockpit" : "create account · free 50 minutes"}
            </button>
          </form>

          {mode === "login" && process.env.NEXT_PUBLIC_SHOW_DEMO_CREDS === "true" && (
            <div className="mt-5 rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-500">
              <span className="font-medium text-slate-400">Demo account:</span> demo@humsafar.in / demo1234
            </div>
          )}

          <p className="mt-6 text-center text-[11px] leading-relaxed text-slate-500">
            TRAI-compliant service feedback calls only · passenger data protected under DPDP Act 2023
          </p>
        </div>
      </section>
    </main>
  );
}
