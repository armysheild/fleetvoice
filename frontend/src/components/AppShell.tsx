"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { apiBase, getToken, setToken } from "@/lib/api";

const NAV = [
  { href: "/overview", label: "Overview", code: "01" },
  { href: "/calls", label: "Call reviews", code: "02" },
  { href: "/fleet", label: "Fleet & drivers", code: "03" },
  { href: "/campaigns", label: "Campaigns", code: "04" },
  { href: "/demo", label: "Live demo", code: "05" },
  { href: "/settings", label: "Settings", code: "06" },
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
    fetch(`${apiBase()}/api/v1/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => {
        if (!r.ok) throw new Error("unauthorized");
        return r.json();
      })
      .then((data) => { setMe(data); setReady(true); })
      .catch(() => { setToken(null); router.replace("/login"); });
  }, [isPublicPage, router]);

  if (isPublicPage) return <>{children}</>;
  if (!ready) {
    return (
      <div className="cockpit-shell flex min-h-screen items-center justify-center">
        <div className="mono text-xs uppercase tracking-[0.18em] text-slate-500">connecting operations cockpit…</div>
      </div>
    );
  }

  function logout() {
    setToken(null);
    router.push("/login");
  }

  return (
    <div className="cockpit-shell">
      <div className="cockpit-layout">
        <div className="mobile-cockpit-nav">
          <Link href="/overview" className="mobile-brand">FleetVoice</Link>
          <nav>
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className={pathname === item.href ? "active" : ""}>{item.label}</Link>
            ))}
          </nav>
        </div>
        <aside className="cockpit-sidebar">
          <Link href="/overview" className="cockpit-brand">
            <span className="brand-mark"><i /></span>
            <span>
              <strong>FleetVoice</strong>
              <small>{me?.operator_name || "operator"}</small>
            </span>
          </Link>

          <div className="cockpit-section-label">operations</div>
          <nav className="cockpit-nav">
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className={pathname === item.href ? "active" : ""}>
                <span>{item.label}</span>
                <span className="mono mr-auto ml-3 text-[9px] text-slate-600">{item.code}</span>
              </Link>
            ))}
          </nav>

          <div className="cockpit-status">
            <div className="status-line">voice system online</div>
            {me && (
              <div className="cockpit-user">
                <strong>{me.full_name}</strong>
                <span>{me.role.toLowerCase()} · {me.email}</span>
                <button onClick={logout}>sign out →</button>
              </div>
            )}
          </div>
        </aside>
        <main className="cockpit-main">
          <div className="cockpit-content">{children}</div>
        </main>
      </div>
    </div>
  );
}
