import type { HealthResponse, SystemInfoResponse } from "@combined-ws/contracts";

const DEFAULT_API_BASE_URL = "http://localhost:8000";

export function getApiBaseUrl(): string {
  return (
    process.env.INTERNAL_API_BASE_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    DEFAULT_API_BASE_URL
  ).replace(/\/+$/, "");
}

export async function fetchHealthStatus(
  baseUrl: string = getApiBaseUrl(),
  fetchImpl: typeof fetch = fetch,
): Promise<HealthResponse | null> {
  try {
    const res = await fetchImpl(`${baseUrl}/healthz`, { cache: "no-store" });
    if (!res.ok) return null;
    return (await res.json()) as HealthResponse;
  } catch {
    return null;
  }
}

export async function fetchSystemInfo(
  baseUrl: string = getApiBaseUrl(),
  fetchImpl: typeof fetch = fetch,
): Promise<SystemInfoResponse | null> {
  try {
    const res = await fetchImpl(`${baseUrl}/api/v1/system/info`, { cache: "no-store" });
    if (!res.ok) return null;
    return (await res.json()) as SystemInfoResponse;
  } catch {
    return null;
  }
}
