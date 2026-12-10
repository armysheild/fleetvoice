import { OverviewMetrics } from "@/lib/api";

function Card({ label, value, sub, accent }: { label: string; value: string; sub?: string; accent?: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
      <div className="text-xs uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-2 text-3xl font-bold ${accent || "text-white"}`}>{value}</div>
      {sub && <div className="mt-1 text-xs text-slate-400">{sub}</div>}
    </div>
  );
}

export default function KpiCards({ m }: { m: OverviewMetrics }) {
  const quotaPct = m.monthly_minute_quota ? Math.round((m.connected_minutes_used / m.monthly_minute_quota) * 100) : 0;
  return (
    <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
      <Card label="Calls Dialed" value={String(m.total_calls_dialed)} sub={`${m.reviews_count} reviews completed`} />
      <Card label="Pickup Rate" value={`${m.pickup_rate_pct}%`} sub="connected / dialed" />
      <Card
        label="Avg Fleet Rating"
        value={m.avg_fleet_rating.toFixed(2)}
        sub="out of 5.0"
        accent={m.avg_fleet_rating >= 4 ? "text-emerald-400" : m.avg_fleet_rating >= 3 ? "text-amber-400" : "text-red-400"}
      />
      <Card
        label="Minutes Used"
        value={`${m.connected_minutes_used.toLocaleString()}`}
        sub={`${quotaPct}% of ${m.monthly_minute_quota.toLocaleString()} prepaid credit · est. ₹${m.estimated_cost_inr.toLocaleString()}`}
      />
      <Card
        label="Urgent Escalations"
        value={String(m.urgent_escalations)}
        sub="require supervisor action"
        accent={m.urgent_escalations > 0 ? "text-red-400" : "text-emerald-400"}
      />
    </div>
  );
}
