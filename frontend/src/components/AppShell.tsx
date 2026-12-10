"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { API_BASE, getToken, setToken } from "@/lib/api";

const NAV = [
  { href: "/overview", label: "Overview" },
  { href: "/calls", label: "Call Reviews" },
  { href: "/fleet", label: "Fleet & Drivers" },
  { href: "/campaigns", label: "Campaigns" },
  { href: "/demo", label: "Live Demo" },
  { href: "/settings", label: "Settings" },
];

interface Me {
  full_name: string;
  operator_name: string;
  role: string;
  email: string;
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);

  const isAuthPage = pathname.startsWith("/login");
  const isPublicPage = pathname === "/" || isAuthPage;

  useEffect(() => {
    if (isPublicPage) { setReady(true); return; }
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    fetch(`${API_BASE}/api/v1/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => {
        if (!r.ok) throw new Error("unauthorized");
        return r.json();
      })
      .then((data) => { setMe(data); setReady(true); })
      .catch(() => { setToken(null); router.replace("/login"); });
  }, [isPublicPage, router]);

  if (isPublicPage) return <>{children}</>;
  if (!ready) {
    return <div className="flex min-h-screen items-center justify-center text-slate-500">Loading…</div>;
  }

  function logout() {
    setToken(null);
    router.push("/login");
  }

  return (
    <div className="flex min-h-screen">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-800 bg-slate-900/60 p-5">
        <div className="mb-8">
          <div className="text-lg font-bold tracking-tight">FleetVoice AI</div>
          <div className="text-xs text-slate-400">{me?.operator_name || "…"}</div>
        </div>
        <nav className="flex-1 space-y-1">
          {NAV.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className={`block rounded-lg px-3 py-2 text-sm transition-colors ${
                pathname === item.href
                  ? "bg-slate-800 text-white font-medium"
                  : "text-slate-300 hover:bg-slate-800 hover:text-white"
              }`}
            >
              {item.label}
            </Link>
          ))}
        </nav>
        {me && (
          <div className="mt-4 border-t border-slate-800 pt-4">
            <div className="text-sm font-medium text-white">{me.full_name}</div>
            <div className="text-xs text-slate-500">{me.role.toLowerCase()} · {me.email}</div>
            <button onClick={logout} className="mt-2 text-xs text-slate-400 hover:text-red-400">
              Sign out
            </button>
          </div>
        )}
      </aside>
      <main className="flex-1 overflow-x-hidden p-8">{children}</main>
    </div>
  );
}
