"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import KpiCards from "@/components/KpiCards";
import LoadingState from "@/components/LoadingState";
import { apiGet, DailyTrendPoint, IssueTagCount, OverviewMetrics } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

function TrendChart({ data }: { data: DailyTrendPoint[] }) {
  if (data.length === 0) return <div className="flex flex-col items-center justify-center py-16 text-center"><div className="empty-wave scale-75" aria-hidden="true"><span /><span /><span /><span /><span /></div><div className="text-sm font-semibold text-slate-700">No trend data yet</div><div className="mt-1 max-w-xs text-xs leading-relaxed text-slate-500">Completed passenger calls will build the daily sentiment and rating pattern here.</div></div>;
  const maxCount = Math.max(1, ...data.map((d) => d.positive + d.neutral + d.negative + d.urgent));
  return (
    <div>
      <div className="flex h-56 items-end gap-2 border-b border-slate-200/80 pb-0.5">
        {data.map((d) => {
          const total = d.positive + d.neutral + d.negative + d.urgent;
          const h = Math.max(7, (total / maxCount) * 100);
          return (
            <div key={d.date} className="group flex h-full flex-1 flex-col items-center justify-end" title={`${d.date}: avg rating ${d.avg_rating}`}>
              <div className="mono mb-2 text-[9px] text-slate-500 opacity-0 transition-opacity group-hover:opacity-100">{d.avg_rating.toFixed(1)}★</div>
              <div className="flex w-full max-w-10 flex-col-reverse overflow-hidden rounded-t-md shadow-[0_0_24px_rgba(48,71,255,0.08)]" style={{ height: `${h}%` }}>
                <div className="bg-emerald-400/90" style={{ height: `${total ? (d.positive / total) * 100 : 0}%` }} />
                <div className="bg-slate-500/80" style={{ height: `${total ? (d.neutral / total) * 100 : 0}%` }} />
                <div className="bg-amber-400/90" style={{ height: `${total ? (d.negative / total) * 100 : 0}%` }} />
                <div className="bg-red-500" style={{ height: `${total ? (d.urgent / total) * 100 : 0}%` }} />
              </div>
              <div className="mono mt-2 text-[9px] text-slate-500">{d.date.slice(5)}</div>
            </div>
          );
        })}
      </div>
      <div className="mono mt-4 flex flex-wrap gap-4 text-[10px] uppercase tracking-[0.08em] text-slate-500">
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-emerald-400" />positive</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-slate-500" />neutral</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-amber-400" />negative</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-red-500" />urgent</span>
      </div>
    </div>
  );
}

export default function OverviewPage() {
  const [metrics, setMetrics] = useState<OverviewMetrics | null>(null);
  const [trends, setTrends] = useState<DailyTrendPoint[]>([]);
  const [tags, setTags] = useState<IssueTagCount[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiGet<OverviewMetrics>("/api/v1/analytics/overview"),
      apiGet<DailyTrendPoint[]>("/api/v1/analytics/trends"),
      apiGet<IssueTagCount[]>("/api/v1/analytics/issue-tags"),
    ])
      .then(([m, t, tg]) => { setMetrics(m); setTrends(t); setTags(tg); })
      .catch((e) => setError(e.message));
  }, []);

  if (error) return <div className="panel panel-inner text-red-700">Backend unreachable: {error}</div>;
  if (!metrics) return <LoadingState label="Loading fleet telemetry" />;

  const maxTag = Math.max(1, ...tags.map((t) => t.count));
  const attention = tags[0];

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">01 / executive telemetry</div>
          <h1 className="page-title">Fleet command overview</h1>
          <p className="page-subtitle">Live passenger evidence, complaint patterns, prepaid usage and safety escalations across every completed feedback call.</p>
        </div>
        <Link href="/campaigns" className="action-button">launch campaign →</Link>
      </header>

      <KpiCards m={metrics} />

      {metrics.urgent_escalations > 0 && (
        <Link href="/calls?sentiment=URGENT" className="panel block border-red-400/30 bg-red-500/10 p-4 transition-colors hover:bg-red-500/15">
          <div className="flex items-center justify-between gap-4">
            <div>
              <div className="mono text-[10px] font-semibold uppercase tracking-[0.12em] text-red-700">urgent escalation active</div>
              <div className="mt-1 text-sm text-red-800">{metrics.urgent_escalations} passenger issue(s) require supervisor review.</div>
            </div>
            <span className="mono text-xs text-red-700">open evidence →</span>
          </div>
        </Link>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[1.25fr_.75fr]">
        <section className="panel">
          <div className="panel-inner border-b border-slate-200/80">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="panel-title">Daily sentiment and rating trend</h2>
                <p className="panel-caption">Stacked passenger outcomes by completed review date.</p>
              </div>
              <span className="mono rounded-full border border-slate-300 px-2.5 py-1 text-[9px] uppercase tracking-[0.08em] text-slate-500">live analytics</span>
            </div>
          </div>
          <div className="panel-inner pt-5"><TrendChart data={trends} /></div>
        </section>

        <section className="panel">
          <div className="panel-inner border-b border-slate-200/80">
            <h2 className="panel-title">Recurring complaint radar</h2>
            <p className="panel-caption">The strongest repeated maintenance and training signals.</p>
          </div>
          <div className="panel-inner space-y-5">
            {attention && (
              <div className="rounded-xl border border-orange-400/20 bg-orange-400/8 p-4">
                <div className="mono text-[9px] uppercase tracking-[0.12em] text-orange-700">top signal</div>
                <div className="mt-2 flex items-center justify-between gap-3">
                  <TagBadge tag={attention.tag} />
                  <span className="text-xl font-bold tracking-tight">{attention.count}</span>
                </div>
              </div>
            )}
            {tags.length === 0 && <div className="rounded-xl border border-emerald-400/15 bg-emerald-400/6 py-8 text-center"><div className="text-sm font-semibold text-emerald-700">No complaints recorded</div><div className="mt-1 text-xs text-slate-500">New issue tags will appear after completed calls.</div></div>}
            {tags.map((t) => (
              <div key={t.tag}>
                <div className="mb-2 flex items-center justify-between gap-3">
                  <TagBadge tag={t.tag} />
                  <span className="mono text-[10px] text-slate-500">{t.count} reports</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full rounded-full bg-gradient-to-r from-amber-400 to-red-500" style={{ width: `${(t.count / maxTag) * 100}%` }} />
                </div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
