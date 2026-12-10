"use client";

import { useEffect, useState } from "react";
import BusLeaderboardTable from "@/components/BusLeaderboardTable";
import { apiGet, BusLeaderboardRow } from "@/lib/api";

export default function FleetPage() {
  const [rows, setRows] = useState<BusLeaderboardRow[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiGet<BusLeaderboardRow[]>("/api/v1/analytics/fleet-leaderboard")
      .then(setRows)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Fleet & Driver Leaderboard</h1>
        <p className="mt-1 text-sm text-slate-400">
          Buses ranked worst-first by average passenger rating. Recurring issue tags flag maintenance and training priorities.
        </p>
      </div>
      {error && <div className="text-red-400 text-sm">{error}</div>}
      <BusLeaderboardTable rows={rows} />
    </div>
  );
}
