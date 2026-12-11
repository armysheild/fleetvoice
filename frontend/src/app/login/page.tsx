"use client";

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
    <div className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
      <div className="w-full max-w-md">
        <div className="mb-8 text-center">
          <div className="text-3xl font-bold tracking-tight text-white">FleetVoice AI</div>
          <div className="mt-1 text-sm text-slate-400">Post-journey voice feedback for intercity bus fleets</div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-7">
          <div className="mb-6 grid grid-cols-2 rounded-lg bg-slate-950 p-1">
            {(["login", "signup"] as const).map((m) => (
              <button key={m} onClick={() => { setMode(m); setError(""); }}
                className={`rounded-md py-2 text-sm font-medium transition-colors ${mode === m ? "bg-emerald-600 text-white" : "text-slate-400 hover:text-white"}`}>
                {m === "login" ? "Sign in" : "New operator"}
              </button>
            ))}
          </div>

          <form onSubmit={submit} className="space-y-4">
            {mode === "signup" && (
              <>
                <div>
                  <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Company / fleet name</label>
                  <input required value={form.operator_name} placeholder="e.g. Sharma Transports"
                    onChange={(e) => setForm({ ...form, operator_name: e.target.value })}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm" />
                </div>
                <div>
                  <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Your full name</label>
                  <input required value={form.full_name} placeholder="e.g. Anil Sharma"
                    onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm" />
                </div>
              </>
            )}
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Email</label>
              <input required type="email" value={form.email} placeholder="you@fleet.in"
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm" />
            </div>
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-slate-400">Password</label>
              <input required type="password" minLength={8} value={form.password} placeholder={mode === "signup" ? "minimum 8 characters" : ""}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm" />
            </div>

            {error && <div className="rounded-lg bg-red-900/30 px-3 py-2 text-sm text-red-300">{error}</div>}

            <button type="submit" disabled={busy}
              className="w-full rounded-lg bg-emerald-600 py-2.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50">
              {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create fleet account — free 50 min trial"}
            </button>
          </form>

          {mode === "login" && process.env.NEXT_PUBLIC_SHOW_DEMO_CREDS === "true" && (
            <div className="mt-5 rounded-lg bg-slate-950/80 p-3 text-xs text-slate-500">
              <span className="text-slate-400 font-medium">Demo account:</span> demo@humsafar.in / demo1234
            </div>
          )}
        </div>

        <p className="mt-6 text-center text-xs text-slate-600">
          TRAI-compliant service feedback calls only · passenger data protected under DPDP Act 2023
        </p>
      </div>
    </div>
  );
}
