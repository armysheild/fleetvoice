"use client";

import { BusLeaderboardRow } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

export default function BusLeaderboardTable({ rows }: { rows: BusLeaderboardRow[] }) {
  return (
    <div className="panel overflow-hidden">
      <div className="overflow-x-auto">
        <table className="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Bus</th>
              <th>Type</th>
              <th>Driver</th>
              <th>Avg rating</th>
              <th>Reviews</th>
              <th>Negative</th>
              <th>Recurring issues</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const worst = i === 0;
              return (
                <tr key={r.bus_id}>
                  <td><span className="mono text-slate-500">{String(i + 1).padStart(2, "0")}</span></td>
                  <td>
                    <span className="mono font-semibold text-slate-950">{r.bus_number}</span>
                    {worst && rows.length > 1 && (
                      <span className="status-pill ml-2 border border-red-400/30 bg-red-500/15 text-red-700">needs attention</span>
                    )}
                  </td>
                  <td className="text-slate-600">{r.bus_type}</td>
                  <td className="text-slate-700">{r.driver_name}</td>
                  <td>
                    <span className={`text-lg font-bold tracking-tight ${r.avg_rating >= 4 ? "text-emerald-700" : r.avg_rating >= 3 ? "text-amber-700" : "text-red-700"}`}>
                      {r.avg_rating.toFixed(2)}
                    </span>
                    <div className="mt-2 h-1.5 w-24 overflow-hidden rounded-full bg-slate-100">
                      <div className={`h-full rounded-full ${r.avg_rating >= 4 ? "bg-emerald-400" : r.avg_rating >= 3 ? "bg-amber-400" : "bg-red-500"}`}
                        style={{ width: `${(r.avg_rating / 5) * 100}%` }} />
                    </div>
                  </td>
                  <td className="text-slate-700">{r.reviews_count}</td>
                  <td className={r.negative_count > 0 ? "font-semibold text-red-700" : "text-slate-600"}>{r.negative_count}</td>
                  <td>
                    <div className="flex max-w-64 flex-wrap gap-1">
                      {r.top_issue_tags.length > 0
                        ? r.top_issue_tags.map((t) => <TagBadge key={t} tag={t} />)
                        : <span className="text-xs text-slate-600">none</span>}
                    </div>
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr><td colSpan={8} className="py-12 text-center text-slate-500">No fleet data yet.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
