"use client";

import { useEffect, useState } from "react";
import KpiCards from "@/components/KpiCards";
import { apiGet, DailyTrendPoint, IssueTagCount, OverviewMetrics } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

function TrendChart({ data }: { data: DailyTrendPoint[] }) {
  if (data.length === 0) return <div className="text-slate-500 text-sm">No trend data yet.</div>;
  const maxCount = Math.max(1, ...data.map((d) => d.positive + d.neutral + d.negative + d.urgent));
  return (
    <div>
      <div className="flex items-end gap-2 h-44">
        {data.map((d) => {
          const total = d.positive + d.neutral + d.negative + d.urgent;
          const h = (total / maxCount) * 100;
          return (
            <div key={d.date} className="flex flex-1 flex-col items-center justify-end h-full" title={`${d.date}: avg rating ${d.avg_rating}`}>
              <div className="text-[10px] text-slate-400 mb-1">{d.avg_rating.toFixed(1)}★</div>
              <div className="w-full max-w-10 flex flex-col-reverse rounded-t overflow-hidden" style={{ height: `${h}%` }}>
                <div className="bg-emerald-500/80" style={{ height: `${total ? (d.positive / total) * 100 : 0}%` }} />
                <div className="bg-slate-500/80" style={{ height: `${total ? (d.neutral / total) * 100 : 0}%` }} />
                <div className="bg-orange-500/80" style={{ height: `${total ? (d.negative / total) * 100 : 0}%` }} />
                <div className="bg-red-600/90" style={{ height: `${total ? (d.urgent / total) * 100 : 0}%` }} />
              </div>
              <div className="mt-1 text-[9px] text-slate-500 rotate-0">{d.date.slice(5)}</div>
            </div>
          );
        })}
      </div>
      <div className="mt-3 flex gap-4 text-xs text-slate-400">
        <span><span className="inline-block w-2 h-2 rounded-full bg-emerald-500 mr-1" />Positive</span>
        <span><span className="inline-block w-2 h-2 rounded-full bg-slate-500 mr-1" />Neutral</span>
        <span><span className="inline-block w-2 h-2 rounded-full bg-orange-500 mr-1" />Negative</span>
        <span><span className="inline-block w-2 h-2 rounded-full bg-red-600 mr-1" />Urgent</span>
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

  if (error) return <div className="text-red-400">Backend unreachable: {error}</div>;
  if (!metrics) return <div className="text-slate-400">Loading…</div>;

  const maxTag = Math.max(1, ...tags.map((t) => t.count));

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Executive Fleet Overview</h1>
      <KpiCards m={metrics} />
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="mb-4 font-semibold">Daily Sentiment & Rating Trend</h2>
          <TrendChart data={trends} />
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="mb-4 font-semibold">Top Recurring Complaints</h2>
          {tags.length === 0 && <div className="text-sm text-slate-500">No complaints recorded.</div>}
          <div className="space-y-3">
            {tags.map((t) => (
              <div key={t.tag}>
                <div className="mb-1 flex items-center justify-between">
                  <TagBadge tag={t.tag} />
                  <span className="text-xs text-slate-400">{t.count} reports</span>
                </div>
                <div className="h-2 rounded-full bg-slate-800">
                  <div className="h-2 rounded-full bg-orange-500/80" style={{ width: `${(t.count / maxTag) * 100}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
