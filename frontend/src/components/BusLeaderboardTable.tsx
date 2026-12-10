"use client";

import { BusLeaderboardRow } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

export default function BusLeaderboardTable({ rows }: { rows: BusLeaderboardRow[] }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-800">
      <table className="w-full text-sm">
        <thead className="bg-slate-900 text-left text-xs uppercase text-slate-400">
          <tr>
            <th className="px-4 py-3">#</th>
            <th className="px-4 py-3">Bus</th>
            <th className="px-4 py-3">Type</th>
            <th className="px-4 py-3">Driver</th>
            <th className="px-4 py-3">Avg Rating</th>
            <th className="px-4 py-3">Reviews</th>
            <th className="px-4 py-3">Negative</th>
            <th className="px-4 py-3">Recurring Issues</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800">
          {rows.map((r, i) => {
            const worst = i === 0;
            return (
              <tr key={r.bus_id} className="bg-slate-900/40">
                <td className="px-4 py-3 text-slate-500">{i + 1}</td>
                <td className="px-4 py-3 font-mono font-medium">
                  {r.bus_number}
                  {worst && rows.length > 1 && (
                    <span className="ml-2 rounded bg-red-600/80 px-1.5 py-0.5 text-[10px] font-bold text-white">NEEDS ATTENTION</span>
                  )}
                </td>
                <td className="px-4 py-3 text-slate-400">{r.bus_type}</td>
                <td className="px-4 py-3 text-slate-300">{r.driver_name}</td>
                <td className="px-4 py-3">
                  <span className={`font-bold ${r.avg_rating >= 4 ? "text-emerald-400" : r.avg_rating >= 3 ? "text-amber-400" : "text-red-400"}`}>
                    {r.avg_rating.toFixed(2)}
                  </span>
                  <div className="mt-1 h-1.5 w-20 rounded-full bg-slate-800">
                    <div className={`h-1.5 rounded-full ${r.avg_rating >= 4 ? "bg-emerald-500" : r.avg_rating >= 3 ? "bg-amber-500" : "bg-red-500"}`}
                      style={{ width: `${(r.avg_rating / 5) * 100}%` }} />
                  </div>
                </td>
                <td className="px-4 py-3 text-slate-300">{r.reviews_count}</td>
                <td className={`px-4 py-3 ${r.negative_count > 0 ? "text-red-400" : "text-slate-500"}`}>{r.negative_count}</td>
                <td className="px-4 py-3">
                  <div className="flex flex-wrap gap-1">
                    {r.top_issue_tags.length > 0
                      ? r.top_issue_tags.map((t) => <TagBadge key={t} tag={t} />)
                      : <span className="text-xs text-slate-600">none</span>}
                  </div>
                </td>
              </tr>
            );
          })}
          {rows.length === 0 && (
            <tr><td colSpan={8} className="px-4 py-8 text-center text-slate-500">No fleet data yet.</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
