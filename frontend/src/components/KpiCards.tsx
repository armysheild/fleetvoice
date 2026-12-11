import { OverviewMetrics } from "@/lib/api";

function Card({ label, value, sub, tone, className = "" }: { label: string; value: string; sub?: string; tone?: "good" | "warn" | "bad"; className?: string }) {
  const color = tone === "good" ? "text-emerald-700" : tone === "warn" ? "text-amber-700" : tone === "bad" ? "text-red-700" : "text-slate-950";
  return (
    <div className={`metric-card ${className}`}>
      <div className="metric-label">{label}</div>
      <div className={`metric-value ${color}`}>{value}</div>
      {sub && <div className="metric-sub">{sub}</div>}
    </div>
  );
}

export default function KpiCards({ m }: { m: OverviewMetrics }) {
  const quotaPct = m.monthly_minute_quota ? Math.round((m.connected_minutes_used / m.monthly_minute_quota) * 100) : 0;
  return (
    <div className="grid grid-cols-2 gap-4 lg:grid-cols-6 2xl:grid-cols-5">
      <Card className="lg:col-span-2 2xl:col-span-1" label="calls dialed" value={String(m.total_calls_dialed)} sub={`${m.reviews_count} completed reviews`} />
      <Card className="lg:col-span-2 2xl:col-span-1" label="pickup rate" value={`${m.pickup_rate_pct}%`} sub="connected / dialed" tone={m.pickup_rate_pct >= 50 ? "good" : "warn"} />
      <Card
        className="lg:col-span-2 2xl:col-span-1"
        label="fleet rating"
        value={m.avg_fleet_rating.toFixed(2)}
        sub="out of 5.0"
        tone={m.avg_fleet_rating >= 4 ? "good" : m.avg_fleet_rating >= 3 ? "warn" : "bad"}
      />
      <Card
        className="lg:col-span-3 2xl:col-span-1"
        label="minutes used"
        value={`${m.connected_minutes_used.toLocaleString()}`}
        sub={`${quotaPct}% of ${m.monthly_minute_quota.toLocaleString()} prepaid · est. ₹${m.estimated_cost_inr.toLocaleString()}`}
      />
      <Card
        className="lg:col-span-3 2xl:col-span-1"
        label="urgent escalations"
        value={String(m.urgent_escalations)}
        sub="require supervisor action"
        tone={m.urgent_escalations > 0 ? "bad" : "good"}
      />
    </div>
  );
}
