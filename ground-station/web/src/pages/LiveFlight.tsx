import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

const GPS_FIX_LABELS: Record<number, string> = {
  0: "No GPS",
  1: "No Fix",
  2: "2D Fix",
  3: "3D Fix",
  4: "DGPS",
  5: "RTK Float",
  6: "RTK Fixed",
};

interface DroneState {
  timestamp_s: number;
  armed: boolean;
  mode: string;
  lat: number | null;
  lon: number | null;
  alt_agl_m: number | null;
  battery_v: number | null;
  battery_pct: number | null;
  gps_fix: number | null;
  spray_pump: boolean;
  flow_lpm: number;
  tank_l: number;
}

function BatteryBar({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="text-gray-500">N/A</span>;
  const color = pct > 50 ? "bg-green-500" : pct > 25 ? "bg-yellow-500" : "bg-red-500";
  return (
    <div className="flex items-center gap-2">
      <div className="w-24 h-3 bg-gray-700 rounded overflow-hidden">
        <div className={`h-full ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="text-sm">{pct}%</span>
    </div>
  );
}

export default function LiveFlight() {
  const { data: state, isError } = useQuery<DroneState>({
    queryKey: ["drone-state"],
    queryFn: () => axios.get(`${API_BASE}/state`).then((r) => r.data),
    refetchInterval: 200,   // 5 Hz
  });

  const [wsStatus, setWsStatus] = useState<"connecting" | "connected" | "disconnected">("connecting");

  useEffect(() => {
    const wsUrl = API_BASE.replace(/^http/, "ws") + "/ws/telemetry";
    const ws = new WebSocket(wsUrl);
    ws.onopen = () => setWsStatus("connected");
    ws.onerror = () => setWsStatus("disconnected");
    ws.onclose = () => setWsStatus("disconnected");
    return () => ws.close();
  }, []);

  return (
    <div className="max-w-4xl mx-auto">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-xl font-bold">Live Flight Monitor</h1>
        <span
          className={`text-xs px-2 py-1 rounded ${
            wsStatus === "connected" ? "bg-green-700" : "bg-gray-700"
          }`}
        >
          WS: {wsStatus}
        </span>
      </div>

      {isError && (
        <div className="bg-red-900 text-red-200 p-3 rounded mb-4">
          Cannot reach companion API at {API_BASE}
        </div>
      )}

      {state && (
        <div className="grid grid-cols-2 gap-4">
          <div className="bg-gray-800 rounded p-4 space-y-2">
            <h2 className="font-semibold text-gray-300 mb-2">Flight Status</h2>
            <div className="flex justify-between">
              <span className="text-gray-400">Armed</span>
              <span className={state.armed ? "text-red-400 font-bold" : "text-green-400"}>
                {state.armed ? "ARMED" : "DISARMED"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-400">Mode</span>
              <span>{state.mode}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-400">AGL Alt</span>
              <span>{state.alt_agl_m?.toFixed(1) ?? "—"} m</span>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-400">GPS Fix</span>
              <span>{GPS_FIX_LABELS[state.gps_fix ?? 0] ?? "Unknown"}</span>
            </div>
          </div>

          <div className="bg-gray-800 rounded p-4 space-y-2">
            <h2 className="font-semibold text-gray-300 mb-2">Battery</h2>
            <BatteryBar pct={state.battery_pct} />
            <div className="flex justify-between text-sm">
              <span className="text-gray-400">Voltage</span>
              <span>{state.battery_v?.toFixed(1) ?? "—"} V</span>
            </div>
          </div>

          <div className="bg-gray-800 rounded p-4 space-y-2">
            <h2 className="font-semibold text-gray-300 mb-2">Spray System</h2>
            <div className="flex justify-between">
              <span className="text-gray-400">Pump</span>
              <span className={state.spray_pump ? "text-blue-400 font-bold" : "text-gray-500"}>
                {state.spray_pump ? "ACTIVE" : "OFF"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-400">Flow</span>
              <span>{state.flow_lpm.toFixed(2)} L/min</span>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-400">Tank</span>
              <span>{state.tank_l.toFixed(1)} L</span>
            </div>
          </div>

          <div className="bg-gray-800 rounded p-4 space-y-2">
            <h2 className="font-semibold text-gray-300 mb-2">Position</h2>
            <div className="flex justify-between text-sm">
              <span className="text-gray-400">Lat</span>
              <span>{state.lat?.toFixed(6) ?? "—"}</span>
            </div>
            <div className="flex justify-between text-sm">
              <span className="text-gray-400">Lon</span>
              <span>{state.lon?.toFixed(6) ?? "—"}</span>
            </div>
          </div>

          <div className="col-span-2 bg-gray-800 rounded p-4">
            <button
              className="w-full bg-red-700 hover:bg-red-600 text-white font-bold py-3 rounded"
              onClick={() => axios.post(`${API_BASE}/spray/abort`)}
            >
              EMERGENCY SPRAY ABORT
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
