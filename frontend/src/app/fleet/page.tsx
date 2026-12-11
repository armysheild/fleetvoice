"use client";

import { useEffect, useState } from "react";
import BusLeaderboardTable from "@/components/BusLeaderboardTable";
import EmptyState from "@/components/EmptyState";
import LoadingState from "@/components/LoadingState";
import { apiGet, BusLeaderboardRow } from "@/lib/api";

export default function FleetPage() {
  const [rows, setRows] = useState<BusLeaderboardRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiGet<BusLeaderboardRow[]>("/api/v1/analytics/fleet-leaderboard")
      .then(setRows)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  const worst = rows[0];

  return (
    <div className="space-y-7">
      <header className="page-header">
        <div>
          <div className="page-eyebrow">03 / asset quality</div>
          <h1 className="page-title">Fleet and driver leaderboard</h1>
          <p className="page-subtitle">Buses ranked worst-first by passenger evidence so maintenance, driver coaching and route intervention happen in the right order.</p>
        </div>
        {worst && (
          <div className="metric-card min-w-56">
            <div className="metric-label">highest attention</div>
            <div className="mt-3 font-mono text-xl font-bold tracking-tight text-red-700">{worst.bus_number}</div>
            <div className="metric-sub">avg rating {worst.avg_rating.toFixed(2)} · {worst.negative_count} negative</div>
          </div>
        )}
      </header>
      {error && <div className="panel panel-inner text-sm text-red-700">{error}</div>}
      {loading ? (
        <LoadingState label="Loading fleet leaderboard" />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No fleet evidence yet"
          body="Upload a passenger manifest and complete feedback calls to rank buses, drivers and recurring maintenance signals."
        />
      ) : (
        <BusLeaderboardTable rows={rows} />
      )}
    </div>
  );
}
