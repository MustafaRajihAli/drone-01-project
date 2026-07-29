import { useQuery } from "@tanstack/react-query";
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

interface HealthResponse {
  status: string;
  uptime_s: number;
  watchdog: Record<string, { alive: boolean; critical: boolean; last_ping_s_ago: number }>;
  version: string;
}

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    healthy: "bg-green-700 text-green-100",
    degraded: "bg-yellow-700 text-yellow-100",
    emergency: "bg-red-700 text-red-100 animate-pulse",
  };
  return (
    <span className={`px-2 py-0.5 rounded text-xs font-bold uppercase ${colors[status] ?? "bg-gray-700"}`}>
      {status}
    </span>
  );
}

function formatUptime(s: number): string {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.floor(s % 60);
  return `${h}h ${m}m ${sec}s`;
}

export default function FleetDashboard() {
  const { data: health, isError, isPending: isLoading } = useQuery<HealthResponse>({
    queryKey: ["health"],
    queryFn: () => axios.get(`${API_BASE}/health`).then((r) => r.data),
    refetchInterval: 2000,
  });

  return (
    <div className="max-w-3xl mx-auto space-y-6">
      <h1 className="text-xl font-bold">Fleet Dashboard</h1>

      <div className="bg-gray-800 rounded p-4">
        <h2 className="font-semibold text-gray-300 mb-3">Drone #01 — System Health</h2>

        {isLoading && <p className="text-gray-500">Connecting…</p>}
        {isError && (
          <p className="text-red-400">Cannot reach companion API at {API_BASE}</p>
        )}

        {health && (
          <div className="space-y-4">
            <div className="flex items-center gap-4">
              <StatusBadge status={health.status} />
              <span className="text-sm text-gray-400">
                Uptime: {formatUptime(health.uptime_s)}
              </span>
              <span className="text-sm text-gray-500">v{health.version}</span>
            </div>

            <div>
              <h3 className="text-sm text-gray-400 mb-2">Module Watchdog</h3>
              <div className="grid grid-cols-2 gap-2">
                {Object.entries(health.watchdog).map(([name, info]) => (
                  <div
                    key={name}
                    className={`rounded p-2 text-sm flex justify-between items-center ${
                      info.alive ? "bg-gray-700" : "bg-red-900"
                    }`}
                  >
                    <span className="font-mono">{name}</span>
                    <div className="flex items-center gap-2">
                      {info.critical && (
                        <span className="text-xs text-yellow-400">critical</span>
                      )}
                      <span
                        className={`text-xs ${
                          info.alive ? "text-green-400" : "text-red-400 font-bold"
                        }`}
                      >
                        {info.alive ? "OK" : "DEAD"}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="bg-gray-800 rounded p-4">
        <h2 className="font-semibold text-gray-300 mb-3">Quick Links</h2>
        <div className="flex flex-wrap gap-2">
          <a
            href={`${API_BASE}/docs`}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-blue-400 hover:underline"
          >
            API Docs (OpenAPI) →
          </a>
        </div>
      </div>
    </div>
  );
}
