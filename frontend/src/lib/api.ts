"use client";

function resolveApiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  if (configured) return configured.replace(/\/$/, "");
  // Devin browser previews expose companion ports on the same origin. Using
  // localhost here would make the preview call the viewer's own computer.
  if (window.location.hostname.endsWith(".devinapps.com")) {
    return `${window.location.origin}/__devin/port/8000`;
  }
  if (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1") {
    return "http://localhost:8000";
  }
  return window.location.origin;
}

export function apiBase(): string {
  return resolveApiBase();
}

const TOKEN_KEY = "fleetvoice_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function handleAuthFailure(res: Response) {
  if (res.status === 401 && typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
    setToken(null);
    window.location.href = "/login";
  }
}

export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`${apiBase()}${path}`, { cache: "no-store", headers: authHeaders() });
  handleAuthFailure(res);
  if (!res.ok) throw new Error(`GET ${path} -> ${res.status}`);
  return res.json();
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${apiBase()}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body ? JSON.stringify(body) : undefined,
  });
  handleAuthFailure(res);
  if (!res.ok) throw new Error(`POST ${path} -> ${res.status}`);
  return res.json();
}

export async function apiPatch<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${apiBase()}${path}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
  });
  handleAuthFailure(res);
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || `PATCH ${path} -> ${res.status}`);
  }
  return res.json();
}

export async function apiUpload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${apiBase()}${path}`, { method: "POST", body: form, headers: authHeaders() });
  handleAuthFailure(res);
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || `upload failed: ${res.status}`);
  }
  return res.json();
}


export function apiWsUrl(path: string, params: Record<string, string>): string {
  const base = apiBase().replace(/^http/, "ws");
  const query = new URLSearchParams(params).toString();
  return `${base}${path}${query ? `?${query}` : ""}`;
}

// ---------- types ----------

export interface OverviewMetrics {
  total_calls_dialed: number;
  pickup_rate_pct: number;
  avg_fleet_rating: number;
  connected_minutes_used: number;
  monthly_minute_quota: number;
  estimated_cost_inr: number;
  urgent_escalations: number;
  reviews_count: number;
}

export interface DailyTrendPoint {
  date: string;
  avg_rating: number;
  positive: number;
  neutral: number;
  negative: number;
  urgent: number;
}

export interface IssueTagCount {
  tag: string;
  count: number;
}

export interface TranscriptTurn {
  speaker: string;
  text: string;
  timestamp_ms: number;
}

export interface CallReviewOut {
  id: string;
  call_job_id: string;
  bus_id: string;
  rating: number;
  sentiment: string;
  issue_tags: string[];
  urgent_escalation: boolean;
  detected_language: string;
  transcript: TranscriptTurn[];
  ai_summary: string;
  created_at: string;
  recording_url: string | null;
  passenger_name: string | null;
  route_name: string | null;
  bus_number: string | null;
  driver_name: string | null;
}

export interface CallReviewPage {
  items: CallReviewOut[];
  total: number;
  limit: number;
  offset: number;
}

export interface BusLeaderboardRow {
  bus_id: string;
  bus_number: string;
  bus_type: string;
  driver_name: string;
  avg_rating: number;
  reviews_count: number;
  negative_count: number;
  top_issue_tags: string[];
}

export interface CallJobOut {
  id: string;
  passenger_name: string;
  passenger_phone: string;
  status: string;
  trigger_reason: string;
  scheduled_at: string;
  attempt_count: number;
  connected_seconds: number;
}

export interface OperatorOut {
  id: string;
  name: string;
  slug: string;
  routing_mode: string;
  caller_id_pool: string[];
  max_cps: number;
  max_concurrency: number;
  monthly_minute_quota: number;
  escalation_webhook_url: string | null;
  escalation_phone: string | null;
  escalation_webhook_secret?: string | null;
}
