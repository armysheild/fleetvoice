"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import TestCallDrawer from "@/components/TestCallDrawer";
import { apiGet, apiUpload, CallJobOut } from "@/lib/api";

const SAMPLE_CSV = `bus_number,route_name,driver_name,conductor_name,external_trip_code,scheduled_arrival,actual_arrival,passenger_name,passenger_phone,seat_number,preferred_language
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Aarav Deshmukh,9876543210,L5,hi-IN
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Priya Kulkarni,9823456712,U8,mr-IN
MH-20-BL-4512,Aurangabad to Pune,Ramesh Pawar,Suresh Mane,TRP-2001,2025-06-10T14:00:00+05:30,2025-06-10T14:25:00+05:30,Rohit Patil,9890123456,L12,hi-IN`;

const STATUS_COLORS: Record<string, string> = {
  QUEUED: "bg-amber-500/20 text-amber-300",
  WHATSAPP_SENT: "bg-green-500/20 text-green-300",
  DIALING: "bg-sky-500/20 text-sky-300",
  IN_PROGRESS: "bg-blue-500/20 text-blue-300",
  COMPLETED: "bg-emerald-500/20 text-emerald-300",
  NO_ANSWER: "bg-slate-500/20 text-slate-300",
  SHORT_DROP: "bg-orange-500/20 text-orange-300",
  FAILED: "bg-red-500/20 text-red-300",
};

export default function CampaignsPage() {
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [jobs, setJobs] = useState<CallJobOut[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploadState, setUploadState] = useState<{ kind: "idle" | "ok" | "error"; message: string }>({ kind: "idle", message: "" });
  const [drawerOpen, setDrawerOpen] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(() => {
    apiGet<{ counts: Record<string, number> }>("/api/v1/calls/queue-status").then((r) => setCounts(r.counts)).catch(() => {});
    apiGet<CallJobOut[]>("/api/v1/calls?limit=25").then(setJobs).catch(() => {});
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

  return (
    <div className="space-y-8">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">Campaign Manager</h1>
        <button onClick={() => setDrawerOpen(true)}
          className="rounded-lg bg-emerald-600 px-4 py-2 font-semibold text-white hover:bg-emerald-500">
          Test Call Now
        </button>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div>
          <div
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault(); setDragging(false);
              const f = e.dataTransfer.files?.[0];
              if (f) handleFile(f);
            }}
            onClick={() => fileInput.current?.click()}
            className={`flex h-48 cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed transition-colors ${
              dragging ? "border-emerald-500 bg-emerald-900/20" : "border-slate-700 bg-slate-900/40 hover:border-slate-500"
            }`}
          >
            <div className="text-4xl mb-2">⇪</div>
            <div className="font-medium">Drop trip manifest CSV here</div>
            <div className="text-xs text-slate-500 mt-1">or click to browse — passengers are auto-scheduled 45 min after actual arrival</div>
            <input ref={fileInput} type="file" accept=".csv" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) handleFile(f); e.target.value = ""; }} />
          </div>
          <button onClick={downloadSample} className="mt-3 text-sm text-sky-400 hover:underline">
            Download sample CSV template
          </button>
          {uploadState.kind !== "idle" && (
            <div className={`mt-3 rounded-lg p-3 text-sm ${uploadState.kind === "ok" ? "bg-emerald-900/30 text-emerald-300" : "bg-red-900/30 text-red-300"}`}>
              {uploadState.message}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="mb-4 font-semibold">Live Queue Monitor</h2>
          <div className="grid grid-cols-2 gap-3">
            {Object.entries(counts).map(([status, count]) => (
              <div key={status} className={`rounded-lg px-3 py-2 ${STATUS_COLORS[status] || "bg-slate-800"}`}>
                <div className="text-xs">{status.replace(/_/g, " ")}</div>
                <div className="text-2xl font-bold">{count}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div>
        <h2 className="mb-3 font-semibold">Recent Call Jobs</h2>
        <div className="overflow-hidden rounded-xl border border-slate-800">
          <table className="w-full text-sm">
            <thead className="bg-slate-900 text-left text-xs uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">Passenger</th>
                <th className="px-4 py-3">Phone</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Trigger</th>
                <th className="px-4 py-3">Scheduled</th>
                <th className="px-4 py-3">Attempts</th>
                <th className="px-4 py-3">Talk time</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {jobs.map((j) => (
                <tr key={j.id} className="bg-slate-900/40">
                  <td className="px-4 py-2.5 font-medium">{j.passenger_name}</td>
                  <td className="px-4 py-2.5 font-mono text-xs text-slate-400">{j.passenger_phone}</td>
                  <td className="px-4 py-2.5">
                    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLORS[j.status] || "bg-slate-700"}`}>{j.status}</span>
                  </td>
                  <td className="px-4 py-2.5 text-xs text-slate-400">{j.trigger_reason.replace(/_/g, " ")}</td>
                  <td className="px-4 py-2.5 text-xs text-slate-400">{new Date(j.scheduled_at).toLocaleString("en-IN")}</td>
                  <td className="px-4 py-2.5 text-slate-400">{j.attempt_count}</td>
                  <td className="px-4 py-2.5 text-slate-400">{j.connected_seconds}s</td>
                </tr>
              ))}
              {jobs.length === 0 && (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-slate-500">No call jobs yet — upload a manifest to begin.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <TestCallDrawer open={drawerOpen} onClose={() => setDrawerOpen(false)} />
    </div>
  );
}
