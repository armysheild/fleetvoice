"use client";

import { useCallback, useEffect, useState } from "react";
import AudioTranscriptPlayer from "@/components/AudioTranscriptPlayer";
import { apiGet, CallReviewOut } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

const SENTIMENTS = ["", "POSITIVE", "NEUTRAL", "NEGATIVE", "URGENT"];
const ISSUE_TAGS = ["", "AC_COOLING", "CLEANLINESS", "RASH_DRIVING", "STAFF_BEHAVIOR", "LATE_ARRIVAL", "LOST_LUGGAGE", "OVERCHARGING", "BOARDING_ISSUE"];

function sentimentColor(s: string) {
  return s === "POSITIVE" ? "text-emerald-400" : s === "NEUTRAL" ? "text-slate-300" : s === "NEGATIVE" ? "text-orange-400" : "text-red-400";
}

export default function CallsPage() {
  const [reviews, setReviews] = useState<CallReviewOut[]>([]);
  const [selected, setSelected] = useState<CallReviewOut | null>(null);
  const [filters, setFilters] = useState({ bus: "", route: "", sentiment: "", issue: "", search: "" });
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    const params = new URLSearchParams();
    if (filters.bus) params.set("bus_number", filters.bus);
    if (filters.route) params.set("route", filters.route);
    if (filters.sentiment) params.set("sentiment", filters.sentiment);
    if (filters.issue) params.set("issue_tag", filters.issue);
    if (filters.search) params.set("search", filters.search);
    apiGet<CallReviewOut[]>(`/api/v1/calls/reviews?${params}`)
      .then(setReviews)
      .catch((e) => setError(e.message));
  }, [filters]);

  useEffect(() => { load(); }, [load]);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Call Reviews</h1>

      <div className="flex flex-wrap gap-3">
        <input placeholder="Passenger name…" value={filters.search}
          onChange={(e) => setFilters({ ...filters, search: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm w-44" />
        <input placeholder="Bus number…" value={filters.bus}
          onChange={(e) => setFilters({ ...filters, bus: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm w-40" />
        <input placeholder="Route…" value={filters.route}
          onChange={(e) => setFilters({ ...filters, route: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm w-40" />
        <select value={filters.sentiment} onChange={(e) => setFilters({ ...filters, sentiment: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm">
          {SENTIMENTS.map((s) => <option key={s} value={s}>{s || "All sentiments"}</option>)}
        </select>
        <select value={filters.issue} onChange={(e) => setFilters({ ...filters, issue: e.target.value })}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm">
          {ISSUE_TAGS.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ") || "All issue tags"}</option>)}
        </select>
      </div>

      {error && <div className="text-red-400 text-sm">{error}</div>}

      <div className="overflow-hidden rounded-xl border border-slate-800">
        <table className="w-full text-sm">
          <thead className="bg-slate-900 text-left text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">Passenger</th>
              <th className="px-4 py-3">Bus</th>
              <th className="px-4 py-3">Route</th>
              <th className="px-4 py-3">Rating</th>
              <th className="px-4 py-3">Sentiment</th>
              <th className="px-4 py-3">Issues</th>
              <th className="px-4 py-3">Date</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {reviews.map((r) => (
              <tr key={r.id} onClick={() => setSelected(r)}
                className="cursor-pointer bg-slate-900/40 hover:bg-slate-800/60 transition-colors">
                <td className="px-4 py-3 font-medium">
                  {r.passenger_name}
                  {r.urgent_escalation && <span className="ml-2 rounded bg-red-600/80 px-1.5 py-0.5 text-[10px] font-bold text-white">URGENT</span>}
                </td>
                <td className="px-4 py-3 text-slate-300">{r.bus_number}</td>
                <td className="px-4 py-3 text-slate-400">{r.route_name}</td>
                <td className="px-4 py-3">{"★".repeat(r.rating)}<span className="text-slate-600">{"★".repeat(5 - r.rating)}</span></td>
                <td className={`px-4 py-3 font-medium ${sentimentColor(r.sentiment)}`}>{r.sentiment}</td>
                <td className="px-4 py-3"><div className="flex flex-wrap gap-1">{r.issue_tags.filter((t) => t !== "NONE").slice(0, 2).map((t) => <TagBadge key={t} tag={t} />)}</div></td>
                <td className="px-4 py-3 text-slate-500">{new Date(r.created_at).toLocaleDateString("en-IN")}</td>
              </tr>
            ))}
            {reviews.length === 0 && (
              <tr><td colSpan={7} className="px-4 py-8 text-center text-slate-500">No reviews match the filters.</td></tr>
            )}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/60" onClick={() => setSelected(null)}>
          <div className="h-full w-full max-w-xl overflow-y-auto border-l border-slate-700 bg-slate-900 p-6" onClick={(e) => e.stopPropagation()}>
            <div className="mb-4 flex items-start justify-between">
              <div>
                <h2 className="text-lg font-bold">{selected.passenger_name}</h2>
                <div className="text-sm text-slate-400">{selected.route_name} · {selected.bus_number} · driver {selected.driver_name}</div>
                <div className="mt-1 text-sm">{"★".repeat(selected.rating)}<span className="text-slate-600">{"★".repeat(5 - selected.rating)}</span>
                  <span className={`ml-2 font-medium ${sentimentColor(selected.sentiment)}`}>{selected.sentiment}</span>
                  <span className="ml-2 text-slate-500 text-xs">{selected.detected_language}</span>
                </div>
              </div>
              <button onClick={() => setSelected(null)} className="rounded-lg bg-slate-800 px-3 py-1 text-sm hover:bg-slate-700">Close</button>
            </div>
            <AudioTranscriptPlayer review={selected} />
          </div>
        </div>
      )}
    </div>
  );
}
