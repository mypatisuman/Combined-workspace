import { fetchHealthStatus, fetchSystemInfo } from "@/lib/api-client";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const [health, info] = await Promise.all([fetchHealthStatus(), fetchSystemInfo()]);

  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-6 px-6 py-12">
      <header className="space-y-2 border-b border-slate-800 pb-6">
        <span className="inline-flex items-center rounded-full bg-slate-800 px-3 py-1 text-xs font-medium text-sky-300">
          Phase 03 Foundation Shell
        </span>
        <h1 className="text-3xl font-semibold tracking-tight text-white">Combined WS</h1>
        <p className="text-sm text-slate-400">
          Vendor-independent cross-platform AI project intelligence connecting ChatGPT, Claude, and
          Gemini via a unified MongoDB persistent memory layer.
        </p>
      </header>

      <section className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="text-sm font-medium text-slate-300">Backend Liveness (/healthz)</h2>
          {health ? (
            <dl className="mt-3 space-y-1 text-sm">
              <div className="flex justify-between">
                <dt className="text-slate-400">Status</dt>
                <dd className="font-mono text-emerald-400">{health.status}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Environment</dt>
                <dd className="font-mono text-slate-200">{health.environment}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Version</dt>
                <dd className="font-mono text-slate-200">{health.version}</dd>
              </div>
            </dl>
          ) : (
            <p className="mt-3 text-sm text-amber-400">
              API unreachable — start FastAPI on port 8000 to verify live backend connectivity.
            </p>
          )}
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="text-sm font-medium text-slate-300">Architecture Baseline</h2>
          {info ? (
            <dl className="mt-3 space-y-1 text-sm">
              <div className="flex justify-between">
                <dt className="text-slate-400">Mode</dt>
                <dd className="font-mono text-slate-200">{info.architecture_mode}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Primary DB</dt>
                <dd className="font-mono text-sky-300">{info.primary_database}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">MCP Endpoint</dt>
                <dd className="font-mono text-slate-200">{info.mcp_endpoint}</dd>
              </div>
            </dl>
          ) : (
            <p className="mt-3 text-sm text-slate-400">
              MongoDB-first modular monolith (full dashboard modules scheduled for Phase 10).
            </p>
          )}
        </div>
      </section>
    </main>
  );
}
