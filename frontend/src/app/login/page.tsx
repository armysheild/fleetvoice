"use client";

import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { apiBase, setToken } from "@/lib/api";
import LoginVoiceProof from "@/components/LoginVoiceProof";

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
      <aside className="auth-proof" aria-label="FleetVoice voice AI proof">
        <div className="auth-proof-top">
          <Link href="/" className="brand-lockup auth-brand" aria-label="FleetVoice home">
            <span className="brand-mark"><i /></span>
            <span><strong>FleetVoice</strong><small>voice operations ai</small></span>
          </Link>
        </div>

        <div className="auth-product-intro">
          <div className="auth-kicker">FleetVoice voice AI</div>
          <h1>Passenger feedback that sounds human on every call</h1>
          <p>Hindi, Marathi, English and Hinglish conversations become structured fleet-quality evidence.</p>
          <div className="auth-links">
            <Link href="/">platform overview ↗</Link>
            <Link href="/demo">live browser demo ↗</Link>
          </div>
        </div>

        <div className="auth-metrics" aria-label="FleetVoice pricing and compliance metrics">
          <div><strong>₹3.20</strong><span>per connected minute</span></div>
          <div><strong>₹0</strong><span>unanswered calls</span></div>
          <div><strong>09–21</strong><span>IST calling window</span></div>
        </div>

        <LoginVoiceProof />

        <div className="auth-compliance">
          <span>responsible outreach</span>
          <div><b>TRAI-aware</b><b>DPDP 2023</b><b>tenant isolated</b></div>
        </div>
      </aside>

      <section className="auth-panel-wrap">
        <div className="auth-card">
          <div className="auth-card-head">
            <div>
              <h2>{mode === "login" ? "Login to your account" : "Create your operator account"}</h2>
              <p>{mode === "login" ? "Welcome back! Monitor passenger evidence and fleet operations." : "Start with 50 free minutes and validate the complete voice-feedback loop."}</p>
            </div>
            <Link href="/" className="auth-home">home →</Link>
          </div>

          <div className="auth-tabs" aria-label="Authentication mode">
            {(["login", "signup"] as const).map((m) => (
              <button key={m} type="button" onClick={() => { setMode(m); setError(""); }}
                className={mode === m ? "active" : ""}>
                {m === "login" ? "login" : "sign up"}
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
              <label className="auth-label">work email</label>
              <input required type="email" value={form.email} placeholder="you@fleet.in"
                onChange={(e) => setForm({ ...form, email: e.target.value })} className="auth-input" />
            </div>
            <div>
              <label className="auth-label">password</label>
              <input required type="password" minLength={8} value={form.password} placeholder={mode === "signup" ? "minimum 8 characters" : "enter your password"}
                onChange={(e) => setForm({ ...form, password: e.target.value })} className="auth-input" />
            </div>

            {error && <div className="auth-error">{error}</div>}

            <button type="submit" disabled={busy} className="auth-submit disabled:opacity-50">
              {busy ? "please wait…" : mode === "login" ? "login to cockpit" : "create account · free 50 minutes"}
            </button>
          </form>

          <button type="button" className="auth-mode-switch" onClick={() => { setMode(mode === "login" ? "signup" : "login"); setError(""); }}>
            {mode === "login" ? "Don't have an operator account? Sign up" : "Already have an account? Login"}
          </button>

          {mode === "login" && process.env.NEXT_PUBLIC_SHOW_DEMO_CREDS === "true" && (
            <div className="auth-demo-creds">
              <span>Demo account:</span> demo@humsafar.in / demo1234
            </div>
          )}

          <p className="auth-legal">
            By continuing, you agree to use FleetVoice only for legitimate service feedback with appropriate passenger consent. Passenger data is protected under DPDP Act 2023.
          </p>
        </div>
      </section>
    </main>
  );
}
