"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import TestCallDrawer from "@/components/TestCallDrawer";
import EmptyState from "@/components/EmptyState";
import LoadingState from "@/components/LoadingState";
import { apiGet, apiUpload, CallJobOut } from "@/lib/api";

const SAMPLE_CSV = `bus_number,route_name,driver_name,conductor_name,external_trip_code,scheduled_arrival,actual_arrival,passenger_name,passenger_phone,seat_number
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Aarav Deshmukh,9876543210,L5
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Priya Kulkarni,9823456712,U8
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Rohit Patil,9890123456,L12`;

const STATUS_COLORS: Record<string, string> = {
  QUEUED: "border-amber-400/25 bg-amber-400/10 text-amber-700",
  WHATSAPP_SENT: "border-green-400/25 bg-green-400/10 text-green-200",
  DIALING: "border-sky-400/25 bg-sky-400/10 text-sky-700",
  IN_PROGRESS: "border-blue-400/25 bg-blue-400/10 text-blue-700",
  COMPLETED: "border-emerald-400/25 bg-emerald-400/10 text-emerald-700",
  NO_ANSWER: "border-slate-500/25 bg-slate-500/10 text-slate-700",
  SHORT_DROP: "border-orange-400/25 bg-orange-400/10 text-orange-700",
  FAILED: "border-red-400/25 bg-red-400/10 text-red-700",
};

export default function CampaignsPage() {
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [jobs, setJobs] = useState<CallJobOut[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploadState, setUploadState] = useState<{ kind: "idle" | "ok" | "error"; message: string }>({ kind: "idle", message: "" });
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(() => {
    apiGet<{ counts: Record<string, number> }>("/api/v1/calls/queue-status").then((r) => setCounts(r.counts)).catch(() => {});
    apiGet<CallJobOut[]>("/api/v1/calls?limit=25").then(setJobs).catch(() => {}).finally(() => setLoaded(true));
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [refresh]);

  async function handleFile(file: File) {
    setUploadState({ kind: "idle", message: "" });
    try {
      const result = await apiUpload<{ trips_created: number; total_jobs_created: number; trips: { trip_id: string; jobs_created: number; delay_minutes: number }[] }>(
        "/api/v1/manifests/upload-csv", file);
      setUploadState({ kind: "ok", message: `${result.trips_created} trip(s) ingested: ${result.total_jobs_created} passenger call jobs created.` });
      refresh();
    } catch (e) {
      setUploadState({ kind: "error", message: e instanceof Error ? e.message : "upload failed" });
    }
  }

  function downloadSample() {
    const blob = new Blob([SAMPLE_CSV], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "fleetvoice-manifest-template.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  const totalQueued = counts.QUEUED || 0;
  const inProgress = (counts.DIALING || 0) + (counts.IN_PROGRESS || 0);
  const completed = counts.COMPLETED || 0;

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">04 / outbound operations</div>
          <h1 className="page-title">Campaign control tower</h1>
          <p className="page-subtitle">Upload manifests, monitor live queue movement and place controlled test calls before scaling passenger outreach.</p>
        </div>
        <button onClick={() => setDrawerOpen(true)} className="action-button">test call now →</button>
      </header>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[1.1fr_.9fr]">
        <section className="panel overflow-hidden">
          <div className="border-b border-slate-200/80 px-5 py-4">
            <h2 className="panel-title">Manifest ingestion</h2>
            <p className="panel-caption">CSV trips become scheduled passenger jobs 45 minutes after actual arrival. Use YYYY-MM-DD HH:MM or DD/MM/YYYY HH:MM — never date-only.</p>
          </div>
          <div className="panel-inner">
            <div
              onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault(); setDragging(false);
                const f = e.dataTransfer.files?.[0];
                if (f) handleFile(f);
              }}
              onClick={() => fileInput.current?.click()}
              className={`relative flex h-64 cursor-pointer flex-col items-center justify-center overflow-hidden rounded-2xl border border-dashed transition-all ${
                dragging ? "border-blue-400 bg-blue-500/12" : "border-slate-300 bg-white/70 hover:border-blue-400/70 hover:bg-blue-500/6"
              }`}
            >
              <div className="absolute inset-0 opacity-[0.05] [background-image:linear-gradient(90deg,#fff_1px,transparent_1px),linear-gradient(#fff_1px,transparent_1px)] [background-size:28px_28px]" />
              <div className="mono relative rounded-full border border-blue-400/25 bg-blue-400/10 px-3 py-1 text-[9px] uppercase tracking-[0.12em] text-blue-700">csv ingestion</div>
              <div className="relative mt-5 text-3xl font-bold tracking-tight">Drop trip manifest here</div>
              <div className="relative mt-2 max-w-md text-center text-sm leading-relaxed text-slate-500">or click to browse — duplicate passengers are blocked and calls obey the 09:00–21:00 IST window</div>
              <input ref={fileInput} type="file" accept=".csv" className="hidden"
                onChange={(e) => { const f = e.target.files?.[0]; if (f) handleFile(f); e.target.value = ""; }} />
            </div>
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <button onClick={downloadSample} className="ghost-button">download csv template</button>
              <span className="mono text-[10px] uppercase tracking-[0.08em] text-slate-600">automatic passenger language detection</span>
            </div>
            {uploadState.kind !== "idle" && (
              <div className={`mt-4 rounded-xl border px-4 py-3 text-sm ${uploadState.kind === "ok" ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-700" : "border-red-400/25 bg-red-400/10 text-red-700"}`}>
                {uploadState.message}
              </div>
            )}
          </div>
        </section>

        <section className="panel overflow-hidden">
          <div className="border-b border-slate-200/80 px-5 py-4">
            <h2 className="panel-title">Live queue monitor</h2>
            <p className="panel-caption">Worker state refreshes every 5 seconds.</p>
          </div>
          <div className="panel-inner">
            <div className="mb-5 grid grid-cols-3 gap-3">
              <div className="metric-card"><div className="metric-label">queued</div><div className="metric-value text-amber-700">{totalQueued}</div></div>
              <div className="metric-card"><div className="metric-label">active</div><div className="metric-value text-blue-700">{inProgress}</div></div>
              <div className="metric-card"><div className="metric-label">completed</div><div className="metric-value text-emerald-700">{completed}</div></div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              {Object.entries(counts).map(([status, count]) => (
                <div key={status} className={`rounded-xl border px-4 py-3 ${STATUS_COLORS[status] || "border-slate-300 bg-white"}`}>
                  <div className="mono text-[9px] uppercase tracking-[0.1em]">{status.replace(/_/g, " ")}</div>
                  <div className="mt-2 text-2xl font-bold tracking-tight">{count}</div>
                </div>
              ))}
              {Object.keys(counts).length === 0 && <div className="col-span-2 py-8 text-center text-sm text-slate-500">No queue telemetry yet.</div>}
            </div>
          </div>
        </section>
      </div>

      <section className="panel overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200/80 px-5 py-4">
          <div>
            <h2 className="panel-title">Recent call jobs</h2>
            <p className="panel-caption">Latest passenger outreach state, attempts and talk time.</p>
          </div>
          <span className="mono text-[10px] uppercase tracking-[0.1em] text-slate-500">25 most recent</span>
        </div>
        {!loaded ? (
          <div className="p-5"><LoadingState label="Loading outreach queue" /></div>
        ) : jobs.length === 0 ? (
          <div className="p-5">
            <EmptyState
              title="No passenger outreach yet"
              body="Upload a trip manifest or place a controlled test call. Scheduled, dialing, completed and failed jobs will appear here in real time."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Passenger</th>
                  <th>Phone</th>
                  <th>Status</th>
                  <th>Trigger</th>
                  <th>Scheduled</th>
                  <th>Attempts</th>
                  <th>Talk time</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td className="font-semibold text-slate-950">{j.passenger_name}</td>
                    <td><span className="mono whitespace-nowrap text-xs text-slate-600">{j.passenger_phone}</span></td>
                    <td><span className={`status-pill border whitespace-nowrap ${STATUS_COLORS[j.status] || "border-slate-300 bg-slate-100 text-slate-700"}`}>{j.status}</span></td>
                    <td className="text-xs text-slate-600">{j.trigger_reason.replace(/_/g, " ")}</td>
                    <td><span className="mono whitespace-nowrap text-[10px] text-slate-500">{new Date(j.scheduled_at).toLocaleString("en-IN")}</span></td>
                    <td className="text-slate-600">{j.attempt_count}</td>
                    <td><span className="mono whitespace-nowrap text-xs text-slate-600">{j.connected_seconds}s</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <TestCallDrawer open={drawerOpen} onClose={() => setDrawerOpen(false)} />
    </div>
  );
}
