import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import axios, { type AxiosError } from "axios";

const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

interface FieldVertex {
  lat: string;
  lon: string;
}

interface MissionConfig {
  swath_m: number;
  altitude_m: number;
  speed_mps: number;
}

export default function MissionPlanner() {
  const [vertices, setVertices] = useState<FieldVertex[]>([
    { lat: "", lon: "" },
    { lat: "", lon: "" },
    { lat: "", lon: "" },
  ]);
  const [config, setConfig] = useState<MissionConfig>({
    swath_m: 5.0,
    altitude_m: 3.0,
    speed_mps: 5.0,
  });
  const [result, setResult] = useState<string | null>(null);

  const uploadMission = useMutation({
    mutationFn: () =>
      axios.post(`${API_BASE}/mission/upload`, {
        field_polygon: vertices.map((v) => [parseFloat(v.lat), parseFloat(v.lon)]),
        swath_m: config.swath_m,
        altitude_m: config.altitude_m,
        speed_mps: config.speed_mps,
      }),
    onSuccess: (res) => setResult(`✅ Mission accepted: ${JSON.stringify(res.data)}`),
    onError: (err: AxiosError<{ detail: string }>) =>
      setResult(`❌ Error: ${err.response?.data?.detail ?? err.message}`),
  });

  const addVertex = () => setVertices([...vertices, { lat: "", lon: "" }]);
  const removeVertex = (i: number) => setVertices(vertices.filter((_, idx) => idx !== i));

  const updateVertex = (i: number, field: keyof FieldVertex, value: string) => {
    const next = [...vertices];
    next[i] = { ...next[i], [field]: value };
    setVertices(next);
  };

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <h1 className="text-xl font-bold">Mission Planner</h1>

      <div className="bg-gray-800 rounded p-4 space-y-3">
        <h2 className="font-semibold text-gray-300">Field Boundary (lat/lon vertices)</h2>
        {vertices.map((v, i) => (
          <div key={i} className="flex gap-2 items-center">
            <span className="text-gray-500 w-6 text-right text-sm">{i + 1}</span>
            <input
              className="flex-1 bg-gray-700 rounded px-2 py-1 text-sm"
              placeholder="Latitude (e.g. 33.3152)"
              value={v.lat}
              onChange={(e) => updateVertex(i, "lat", e.target.value)}
            />
            <input
              className="flex-1 bg-gray-700 rounded px-2 py-1 text-sm"
              placeholder="Longitude (e.g. 44.3661)"
              value={v.lon}
              onChange={(e) => updateVertex(i, "lon", e.target.value)}
            />
            {vertices.length > 3 && (
              <button
                onClick={() => removeVertex(i)}
                className="text-red-400 hover:text-red-300 text-sm px-1"
              >
                ✕
              </button>
            )}
          </div>
        ))}
        <button
          onClick={addVertex}
          className="text-sm text-green-400 hover:text-green-300"
        >
          + Add vertex
        </button>
      </div>

      <div className="bg-gray-800 rounded p-4 space-y-3">
        <h2 className="font-semibold text-gray-300">Mission Parameters</h2>
        {[
          { label: "Swath width (m)", key: "swath_m", min: 1, max: 20, step: 0.5 },
          { label: "Altitude AGL (m)", key: "altitude_m", min: 1, max: 10, step: 0.5 },
          { label: "Speed (m/s)", key: "speed_mps", min: 1, max: 10, step: 0.5 },
        ].map(({ label, key, min, max, step }) => (
          <div key={key} className="flex justify-between items-center">
            <label className="text-gray-400 text-sm">{label}</label>
            <input
              type="number"
              min={min}
              max={max}
              step={step}
              value={config[key as keyof MissionConfig]}
              onChange={(e) =>
                setConfig({ ...config, [key]: parseFloat(e.target.value) })
              }
              className="bg-gray-700 rounded px-2 py-1 text-sm w-24 text-right"
            />
          </div>
        ))}
      </div>

      <button
        onClick={() => uploadMission.mutate()}
        disabled={uploadMission.isPending}
        className="w-full bg-green-700 hover:bg-green-600 disabled:opacity-50 text-white font-bold py-3 rounded"
      >
        {uploadMission.isPending ? "Uploading…" : "Upload Mission to Drone"}
      </button>

      {result && (
        <div className="bg-gray-800 rounded p-3 text-sm font-mono whitespace-pre-wrap">
          {result}
        </div>
      )}
    </div>
  );
}
