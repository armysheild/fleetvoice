"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import AudioTranscriptPlayer from "@/components/AudioTranscriptPlayer";
import EmptyState from "@/components/EmptyState";
import LoadingState from "@/components/LoadingState";
import { apiGet, CallReviewOut } from "@/lib/api";
import TagBadge from "@/components/TagBadge";

const SENTIMENTS = ["", "POSITIVE", "NEUTRAL", "NEGATIVE", "URGENT"];
const ISSUE_TAGS = ["", "AC_COOLING", "CLEANLINESS", "RASH_DRIVING", "STAFF_BEHAVIOR", "LATE_ARRIVAL", "LOST_LUGGAGE", "OVERCHARGING", "BOARDING_ISSUE"];

function sentimentColor(s: string) {
  return s === "POSITIVE" ? "text-emerald-700" : s === "NEUTRAL" ? "text-slate-700" : s === "NEGATIVE" ? "text-amber-700" : "text-red-700";
}

export default function CallsPage() {
  const [reviews, setReviews] = useState<CallReviewOut[]>([]);
  const [selected, setSelected] = useState<CallReviewOut | null>(null);
  const [filters, setFilters] = useState({ bus: "", route: "", sentiment: "", issue: "", search: "" });
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const requestId = ++requestRef.current;
    setLoading(true);
    const params = new URLSearchParams();
    if (filters.bus) params.set("bus_number", filters.bus);
    if (filters.route) params.set("route", filters.route);
    if (filters.sentiment) params.set("sentiment", filters.sentiment);
    if (filters.issue) params.set("issue_tag", filters.issue);
    if (filters.search) params.set("search", filters.search);
    apiGet<CallReviewOut[]>(`/api/v1/calls/reviews?${params}`)
      .then((data) => { if (requestId === requestRef.current) setReviews(data); })
      .catch((e) => { if (requestId === requestRef.current) setError(e.message); })
      .finally(() => { if (requestId === requestRef.current) setLoading(false); });
  }, [filters]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const sentiment = params.get("sentiment") || "";
    const issue = params.get("issue_tag") || "";
    if (sentiment || issue) setFilters((f) => ({ ...f, sentiment, issue }));
  }, []);

  useEffect(() => { load(); }, [load]);

  const urgentCount = reviews.filter((r) => r.urgent_escalation).length;

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">02 / passenger evidence</div>
          <h1 className="page-title">Call review intelligence</h1>
          <p className="page-subtitle">Search recordings, transcript evidence, extracted ratings, issue tags and urgent escalations from every completed conversation.</p>
        </div>
        <div className="metric-card min-w-36">
          <div className="metric-label">visible urgent</div>
          <div className={`metric-value ${urgentCount ? "text-red-700" : "text-emerald-700"}`}>{urgentCount}</div>
        </div>
      </header>

      <section className="panel panel-inner">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
          <div>
            <label className="form-label">passenger</label>
            <input placeholder="Search name…" value={filters.search}
              onChange={(e) => setFilters({ ...filters, search: e.target.value })} className="form-input" />
          </div>
          <div>
            <label className="form-label">bus</label>
            <input placeholder="MH-20…" value={filters.bus}
              onChange={(e) => setFilters({ ...filters, bus: e.target.value })} className="form-input" />
          </div>
          <div>
            <label className="form-label">route</label>
            <input placeholder="Aurangabad…" value={filters.route}
              onChange={(e) => setFilters({ ...filters, route: e.target.value })} className="form-input" />
          </div>
          <div>
            <label className="form-label">sentiment</label>
            <select value={filters.sentiment} onChange={(e) => setFilters({ ...filters, sentiment: e.target.value })} className="form-select">
              {SENTIMENTS.map((s) => <option key={s} value={s}>{s || "All sentiments"}</option>)}
            </select>
          </div>
          <div>
            <label className="form-label">issue tag</label>
            <select value={filters.issue} onChange={(e) => setFilters({ ...filters, issue: e.target.value })} className="form-select">
              {ISSUE_TAGS.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ") || "All issue tags"}</option>)}
            </select>
          </div>
        </div>
      </section>

      {error && <div className="panel panel-inner text-sm text-red-700">{error}</div>}

      <section className="panel overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200/80 px-5 py-4">
          <div>
            <h2 className="panel-title">Review queue</h2>
            <p className="panel-caption">{reviews.length} conversation(s) match the current filters.</p>
          </div>
          <span className="mono text-[10px] uppercase tracking-[0.1em] text-slate-500">click row for evidence</span>
        </div>
        {loading ? (
          <div className="p-5"><LoadingState label="Loading passenger evidence" /></div>
        ) : reviews.length === 0 ? (
          <div className="p-5">
            <EmptyState
              title="No conversations match"
              body="Adjust the filters or complete more passenger feedback calls. Every completed conversation will appear here with recording, transcript and extracted evidence."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Passenger</th>
                  <th>Bus</th>
                  <th>Route</th>
                  <th>Rating</th>
                  <th>Sentiment</th>
                  <th>Issues</th>
                  <th>Date</th>
                </tr>
              </thead>
              <tbody>
                {reviews.map((r) => {
                  const visibleTags = r.issue_tags.filter((t) => t !== "NONE").slice(0, 2);
                  return (
                    <tr key={r.id} onClick={() => setSelected(r)} className="cursor-pointer">
                      <td>
                        <div className="font-semibold text-slate-950">{r.passenger_name}</div>
                        {r.urgent_escalation && <span className="status-pill mt-1 border border-red-400/30 bg-red-500/15 text-red-700">urgent</span>}
                      </td>
                      <td><span className="mono whitespace-nowrap text-xs text-slate-700">{r.bus_number}</span></td>
                      <td className="text-slate-600">{r.route_name}</td>
                      <td>
                        <span className="whitespace-nowrap tracking-[-0.08em] text-amber-700">{"★".repeat(r.rating)}</span><span className="whitespace-nowrap tracking-[-0.08em] text-slate-700">{"★".repeat(5 - r.rating)}</span>
                      </td>
                      <td><span className={`mono whitespace-nowrap text-[10px] font-semibold uppercase tracking-[0.08em] ${sentimentColor(r.sentiment)}`}>{r.sentiment}</span></td>
                      <td><div className="flex max-w-52 flex-wrap gap-1">{visibleTags.length > 0 ? visibleTags.map((t) => <TagBadge key={t} tag={t} />) : <span className="text-xs text-slate-600">none</span>}</div></td>
                      <td><span className="mono whitespace-nowrap text-[10px] text-slate-500">{new Date(r.created_at).toLocaleDateString("en-IN")}</span></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/70 backdrop-blur-sm" onClick={() => setSelected(null)}>
          <div className="h-full w-full max-w-2xl overflow-y-auto border-l border-slate-300 bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="sticky top-0 z-10 border-b border-slate-200 bg-white/95 p-6 backdrop-blur-xl">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="page-eyebrow">call evidence</div>
                  <h2 className="mt-1 text-2xl font-bold tracking-tight">{selected.passenger_name}</h2>
                  <div className="mt-2 text-sm text-slate-600">{selected.route_name} · <span className="mono text-xs">{selected.bus_number}</span> · driver {selected.driver_name}</div>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <span className="tracking-[-0.08em] text-amber-700">{"★".repeat(selected.rating)}<span className="text-slate-700">{"★".repeat(5 - selected.rating)}</span></span>
                    <span className={`mono text-[10px] font-semibold uppercase tracking-[0.08em] ${sentimentColor(selected.sentiment)}`}>{selected.sentiment}</span>
                    <span className="mono rounded-full border border-slate-300 px-2 py-1 text-[9px] uppercase text-slate-600">{selected.detected_language}</span>
                    {selected.urgent_escalation && <span className="status-pill border border-red-400/30 bg-red-500/15 text-red-700">urgent escalation</span>}
                  </div>
                </div>
                <button onClick={() => setSelected(null)} className="ghost-button">close</button>
              </div>
            </div>
            <div className="p-6">
              <AudioTranscriptPlayer review={selected} />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
