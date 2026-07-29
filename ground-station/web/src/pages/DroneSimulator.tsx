import { useCallback, useEffect, useRef, useState } from "react";

// ── Field constants (meters) ─────────────────────────────────────────────────
const FW = 120;
const FH = 80;
const SWATH = 4;
const SPEED_MS = 5;
const TANK_CAP = 20;
const RATE_LPHA = 20;
const BATT_V_FULL = 25.2;
const BATT_V_EMPTY = 20.0;

interface Wp { x: number; y: number }

function buildPath(): Wp[] {
  const path: Wp[] = [{ x: -10, y: SWATH / 2 }];
  const strips = Math.ceil(FH / SWATH);
  for (let i = 0; i < strips; i++) {
    const y = i * SWATH + SWATH / 2;
    if (i % 2 === 0) {
      path.push({ x: 0, y });
      path.push({ x: FW, y });
    } else {
      path.push({ x: FW, y });
      path.push({ x: 0, y });
    }
  }
  path.push({ x: -10, y: path[path.length - 1].y });
  return path;
}

const PATH = buildPath();
const SPRAY_L_PER_M = (RATE_LPHA * SWATH) / 10_000;

// Coverage grid: 1m cells
const GRID_W = FW;
const GRID_H = FH;

interface SimSnap {
  x: number; y: number;
  wpIdx: number;
  t: number;
  tankL: number;
  battPct: number;
  battV: number;
  sprayOn: boolean;
  coveredCells: number;
  totalCells: number;
  flowLmin: number;
}

function initSnap(): SimSnap {
  return {
    x: PATH[0].x, y: PATH[0].y,
    wpIdx: 1,
    t: 0,
    tankL: TANK_CAP,
    battPct: 100,
    battV: BATT_V_FULL,
    sprayOn: false,
    coveredCells: 0,
    totalCells: GRID_W * GRID_H,
    flowLmin: 0,
  };
}

function fmtTime(s: number) {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

function battColor(pct: number) {
  if (pct > 50) return "#22c55e";
  if (pct > 25) return "#eab308";
  return "#ef4444";
}

export default function DroneSimulator() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number>(0);
  const lastTsRef = useRef<number>(0);
  const runningRef = useRef(false);
  const speedRef = useRef(1);
  const snapRef = useRef<SimSnap>(initSnap());
  const coverageRef = useRef<Uint8Array>(new Uint8Array(GRID_W * GRID_H));

  const [snap, setSnap] = useState<SimSnap>(initSnap());
  const [running, setRunning] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [done, setDone] = useState(false);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const cw = canvas.width;
    const ch = canvas.height;
    const scaleX = cw / (FW + 20);
    const scaleY = ch / (FH + 20);
    const sc = Math.min(scaleX, scaleY);
    const offX = (cw - FW * sc) / 2;
    const offY = (ch - FH * sc) / 2;

    const toCanvas = (mx: number, my: number): [number, number] => [
      offX + mx * sc,
      offY + my * sc,
    ];

    // Background
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, cw, ch);

    // Field background
    ctx.fillStyle = "#14532d";
    ctx.fillRect(offX, offY, FW * sc, FH * sc);

    // Coverage overlay
    const cov = coverageRef.current;
    ctx.fillStyle = "rgba(59, 130, 246, 0.35)";
    for (let gy = 0; gy < GRID_H; gy++) {
      for (let gx = 0; gx < GRID_W; gx++) {
        if (cov[gy * GRID_W + gx]) {
          ctx.fillRect(offX + gx * sc, offY + gy * sc, sc + 0.5, sc + 0.5);
        }
      }
    }

    // Grid lines (every 10m)
    ctx.strokeStyle = "rgba(255,255,255,0.07)";
    ctx.lineWidth = 0.5;
    for (let gx = 0; gx <= FW; gx += 10) {
      const [cx] = toCanvas(gx, 0);
      ctx.beginPath(); ctx.moveTo(cx, offY); ctx.lineTo(cx, offY + FH * sc); ctx.stroke();
    }
    for (let gy = 0; gy <= FH; gy += 10) {
      const [, cy] = toCanvas(0, gy);
      ctx.beginPath(); ctx.moveTo(offX, cy); ctx.lineTo(offX + FW * sc, cy); ctx.stroke();
    }

    // Field border
    ctx.strokeStyle = "#4ade80";
    ctx.lineWidth = 2;
    ctx.strokeRect(offX, offY, FW * sc, FH * sc);

    // Planned path (dashed, white)
    ctx.setLineDash([4, 6]);
    ctx.strokeStyle = "rgba(255,255,255,0.25)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    PATH.forEach((wp, i) => {
      const [cx, cy] = toCanvas(wp.x, wp.y);
      if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
    });
    ctx.stroke();
    ctx.setLineDash([]);

    // Waypoints inside field
    PATH.slice(1, -1).forEach((wp, i) => {
      const [cx, cy] = toCanvas(wp.x, wp.y);
      ctx.fillStyle = "rgba(255,255,255,0.4)";
      ctx.beginPath();
      ctx.arc(cx, cy, 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "rgba(255,255,255,0.5)";
      ctx.font = `${Math.max(8, sc * 1.2)}px monospace`;
      ctx.fillText(`WP${i + 1}`, cx + 4, cy - 4);
    });

    const s = snapRef.current;
    const [dx, dy] = toCanvas(s.x, s.y);

    // Spray plume (when inside field)
    if (s.sprayOn) {
      const grad = ctx.createRadialGradient(dx, dy, 0, dx, dy, SWATH * sc * 0.6);
      grad.addColorStop(0, "rgba(147,197,253,0.55)");
      grad.addColorStop(1, "rgba(59,130,246,0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(dx, dy, SWATH * sc * 0.6, 0, Math.PI * 2);
      ctx.fill();
    }

    // Drone body
    const r = Math.max(10, sc * 1.8);
    ctx.save();
    ctx.translate(dx, dy);

    // Rotor arms (X8 octocopter — 4 arms)
    ctx.strokeStyle = s.sprayOn ? "#fbbf24" : "#94a3b8";
    ctx.lineWidth = 2.5;
    [-45, 45, 135, 225].forEach(ang => {
      const rad = (ang * Math.PI) / 180;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(Math.cos(rad) * r, Math.sin(rad) * r);
      ctx.stroke();
      // Rotor disk
      ctx.strokeStyle = "rgba(250,250,250,0.5)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(Math.cos(rad) * r, Math.sin(rad) * r, r * 0.35, 0, Math.PI * 2);
      ctx.stroke();
      ctx.strokeStyle = s.sprayOn ? "#fbbf24" : "#94a3b8";
      ctx.lineWidth = 2.5;
    });

    // Body center
    ctx.fillStyle = s.sprayOn ? "#f59e0b" : "#64748b";
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.4, 0, Math.PI * 2);
    ctx.fill();

    // Nose indicator
    ctx.fillStyle = "#ef4444";
    ctx.beginPath();
    ctx.arc(0, -r * 0.4, r * 0.15, 0, Math.PI * 2);
    ctx.fill();

    ctx.restore();

    // Home marker
    const [hx, hy] = toCanvas(-10, SWATH / 2);
    ctx.fillStyle = "#f97316";
    ctx.font = `${Math.max(14, sc * 2)}px sans-serif`;
    ctx.fillText("🏠", hx - 10, hy + 6);

    // Scale bar (10m)
    const barLen = 10 * sc;
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(offX + 8, offY + FH * sc + 12);
    ctx.lineTo(offX + 8 + barLen, offY + FH * sc + 12);
    ctx.stroke();
    ctx.fillStyle = "#fff";
    ctx.font = "11px monospace";
    ctx.fillText("10 m", offX + 8, offY + FH * sc + 26);
  }, []);

  const step = useCallback((ts: number) => {
    if (!runningRef.current) return;

    const dt = Math.min((ts - lastTsRef.current) / 1000, 0.1) * speedRef.current;
    lastTsRef.current = ts;

    const s = snapRef.current;
    if (s.wpIdx >= PATH.length) {
      runningRef.current = false;
      setRunning(false);
      setDone(true);
      draw();
      return;
    }

    const target = PATH[s.wpIdx];
    const dx = target.x - s.x;
    const dy = target.y - s.y;
    const dist = Math.sqrt(dx * dx + dy * dy);
    const step_m = SPEED_MS * dt;

    let nx = s.x, ny = s.y, wpIdx = s.wpIdx;
    if (dist <= step_m) {
      nx = target.x; ny = target.y;
      wpIdx = s.wpIdx + 1;
    } else {
      nx = s.x + (dx / dist) * step_m;
      ny = s.y + (dy / dist) * step_m;
    }

    const insideField = nx >= 0 && nx <= FW && ny >= 0 && ny <= FH;
    const sprayOn = insideField && s.tankL > 0;
    let tankL = s.tankL;
    let coveredCells = s.coveredCells;

    if (sprayOn) {
      tankL = Math.max(0, s.tankL - SPRAY_L_PER_M * step_m);
      // Mark coverage grid cells under swath
      const halfSwath = SWATH / 2;
      const gyMin = Math.max(0, Math.floor(ny - halfSwath));
      const gyMax = Math.min(GRID_H - 1, Math.floor(ny + halfSwath));
      const gxCell = Math.max(0, Math.min(GRID_W - 1, Math.floor(nx)));
      for (let gy = gyMin; gy <= gyMax; gy++) {
        const idx = gy * GRID_W + gxCell;
        if (!coverageRef.current[idx]) {
          coverageRef.current[idx] = 1;
          coveredCells++;
        }
      }
    }

    const elapsed = s.t + dt;
    const battDrain = (elapsed / 3600) * 100; // ~1% per 36s at 45A/22Ah
    const battPct = Math.max(0, 100 - battDrain * 2.2);
    const battV = BATT_V_EMPTY + (battPct / 100) * (BATT_V_FULL - BATT_V_EMPTY);

    const next: SimSnap = {
      x: nx, y: ny, wpIdx,
      t: elapsed,
      tankL,
      battPct,
      battV,
      sprayOn,
      coveredCells,
      totalCells: GRID_W * GRID_H,
      flowLmin: sprayOn ? SPRAY_L_PER_M * SPEED_MS * 60 : 0,
    };

    snapRef.current = next;
    setSnap({ ...next });
    draw();
    rafRef.current = requestAnimationFrame(step);
  }, [draw]);

  const handleStart = () => {
    if (done) return;
    runningRef.current = true;
    lastTsRef.current = performance.now();
    setRunning(true);
    rafRef.current = requestAnimationFrame(step);
  };

  const handlePause = () => {
    runningRef.current = false;
    cancelAnimationFrame(rafRef.current);
    setRunning(false);
  };

  const handleReset = () => {
    runningRef.current = false;
    cancelAnimationFrame(rafRef.current);
    coverageRef.current = new Uint8Array(GRID_W * GRID_H);
    snapRef.current = initSnap();
    setSnap(initSnap());
    setRunning(false);
    setDone(false);
    draw();
  };

  const handleSpeed = (s: number) => {
    speedRef.current = s;
    setSpeed(s);
  };

  // Resize canvas to container, then draw once
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const resize = () => {
      canvas.width = canvas.offsetWidth;
      canvas.height = canvas.offsetHeight;
      draw();
    };
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [draw]);

  useEffect(() => () => cancelAnimationFrame(rafRef.current), []);

  const covPct = ((snap.coveredCells / snap.totalCells) * 100).toFixed(1);
  const tankPct = ((snap.tankL / TANK_CAP) * 100).toFixed(0);
  const fieldAreaHa = (FW * FH) / 10_000;
  const covHa = ((snap.coveredCells / 10_000) * 1).toFixed(3);

  return (
    <div className="flex flex-col gap-4 h-[calc(100vh-80px)]">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-white">Drone Flight Simulator</h1>
          <p className="text-xs text-gray-400">
            {FW}m × {FH}m field · Boustrophedon path · {SWATH}m swath · {SPEED_MS} m/s · {RATE_LPHA} L/ha
          </p>
        </div>
        {done && (
          <span className="px-3 py-1 bg-green-600 text-white text-sm rounded-full font-bold animate-pulse">
            ✓ Mission Complete
          </span>
        )}
      </div>

      <div className="flex gap-4 flex-1 min-h-0">
        {/* Canvas */}
        <div className="flex-1 bg-slate-900 rounded-xl border border-gray-700 relative overflow-hidden">
          <canvas ref={canvasRef} className="w-full h-full" />
          {/* Overlay labels */}
          <div className="absolute top-3 left-3 text-xs text-green-400 font-mono bg-black/40 px-2 py-1 rounded">
            TOP-DOWN VIEW
          </div>
          <div className="absolute top-3 right-3 text-xs font-mono bg-black/40 px-2 py-1 rounded">
            <span className={snap.sprayOn ? "text-blue-400" : "text-gray-500"}>
              {snap.sprayOn ? "● SPRAYING" : "○ SPRAY OFF"}
            </span>
          </div>
        </div>

        {/* Telemetry panel */}
        <div className="w-64 flex flex-col gap-3">
          {/* Position */}
          <div className="bg-gray-900 rounded-lg border border-gray-700 p-3">
            <div className="text-xs text-gray-400 mb-2 font-semibold uppercase tracking-wider">Position</div>
            <div className="grid grid-cols-2 gap-1 text-sm font-mono">
              <span className="text-gray-400">X</span>
              <span className="text-white text-right">{snap.x.toFixed(1)} m</span>
              <span className="text-gray-400">Y</span>
              <span className="text-white text-right">{snap.y.toFixed(1)} m</span>
              <span className="text-gray-400">Alt</span>
              <span className="text-green-400 text-right">3.5 m AGL</span>
              <span className="text-gray-400">WP</span>
              <span className="text-white text-right">{Math.min(snap.wpIdx, PATH.length - 1)} / {PATH.length - 1}</span>
            </div>
          </div>

          {/* Battery */}
          <div className="bg-gray-900 rounded-lg border border-gray-700 p-3">
            <div className="text-xs text-gray-400 mb-2 font-semibold uppercase tracking-wider">Battery</div>
            <div className="flex items-center gap-2 mb-1">
              <div className="flex-1 h-3 bg-gray-700 rounded-full overflow-hidden">
                <div
                  className="h-full rounded-full transition-all"
                  style={{ width: `${snap.battPct}%`, backgroundColor: battColor(snap.battPct) }}
                />
              </div>
              <span className="text-sm font-mono w-12 text-right" style={{ color: battColor(snap.battPct) }}>
                {snap.battPct.toFixed(0)}%
              </span>
            </div>
            <div className="text-xs font-mono text-gray-300">{snap.battV.toFixed(2)} V (6S LiPo)</div>
          </div>

          {/* Spray system */}
          <div className="bg-gray-900 rounded-lg border border-gray-700 p-3">
            <div className="text-xs text-gray-400 mb-2 font-semibold uppercase tracking-wider">Spray System</div>
            <div className="grid grid-cols-2 gap-1 text-sm font-mono">
              <span className="text-gray-400">Tank</span>
              <span className="text-right" style={{ color: snap.tankL > 5 ? "#22c55e" : "#ef4444" }}>
                {snap.tankL.toFixed(1)} L
              </span>
              <span className="text-gray-400">Remaining</span>
              <span className="text-white text-right">{tankPct}%</span>
              <span className="text-gray-400">Flow</span>
              <span className="text-blue-400 text-right">{snap.flowLmin.toFixed(2)} L/min</span>
            </div>
            {/* Tank bar */}
            <div className="mt-2 h-2 bg-gray-700 rounded-full overflow-hidden">
              <div
                className="h-full bg-blue-500 rounded-full transition-all"
                style={{ width: `${(snap.tankL / TANK_CAP) * 100}%` }}
              />
            </div>
          </div>

          {/* Coverage */}
          <div className="bg-gray-900 rounded-lg border border-gray-700 p-3">
            <div className="text-xs text-gray-400 mb-2 font-semibold uppercase tracking-wider">Coverage</div>
            <div className="text-3xl font-bold text-green-400 mb-1">{covPct}%</div>
            <div className="h-2 bg-gray-700 rounded-full overflow-hidden mb-2">
              <div
                className="h-full bg-green-500 rounded-full transition-all"
                style={{ width: `${covPct}%` }}
              />
            </div>
            <div className="text-xs font-mono text-gray-400">
              {covHa} / {fieldAreaHa.toFixed(3)} ha sprayed
            </div>
          </div>

          {/* Timer */}
          <div className="bg-gray-900 rounded-lg border border-gray-700 p-3">
            <div className="text-xs text-gray-400 mb-1 font-semibold uppercase tracking-wider">Mission Time</div>
            <div className="text-2xl font-bold font-mono text-white">{fmtTime(snap.t)}</div>
            <div className="text-xs text-gray-400 mt-1">
              Est. total: ~{fmtTime((FW * Math.ceil(FH / SWATH) + FH) / SPEED_MS)}
            </div>
          </div>
        </div>
      </div>

      {/* Controls */}
      <div className="flex items-center gap-3 bg-gray-900 rounded-xl border border-gray-700 px-4 py-3">
        <button
          onClick={running ? handlePause : handleStart}
          disabled={done}
          className={`px-5 py-2 rounded-lg font-bold text-sm transition-colors ${
            done
              ? "bg-gray-700 text-gray-500 cursor-not-allowed"
              : running
              ? "bg-yellow-600 hover:bg-yellow-500 text-white"
              : "bg-green-600 hover:bg-green-500 text-white"
          }`}
        >
          {running ? "⏸ Pause" : "▶ Start"}
        </button>
        <button
          onClick={handleReset}
          className="px-5 py-2 rounded-lg font-bold text-sm bg-gray-700 hover:bg-gray-600 text-white transition-colors"
        >
          ↺ Reset
        </button>

        <div className="h-6 w-px bg-gray-600 mx-1" />

        <span className="text-xs text-gray-400 font-semibold">Speed:</span>
        {[1, 2, 5, 10].map(s => (
          <button
            key={s}
            onClick={() => handleSpeed(s)}
            className={`px-3 py-1 rounded text-sm font-mono transition-colors ${
              speed === s
                ? "bg-blue-600 text-white"
                : "bg-gray-700 text-gray-300 hover:bg-gray-600"
            }`}
          >
            {s}×
          </button>
        ))}

        <div className="h-6 w-px bg-gray-600 mx-1" />

        <div className="flex items-center gap-4 text-xs font-mono text-gray-400">
          <span>
            <span className="inline-block w-3 h-3 bg-blue-400 opacity-40 rounded-sm mr-1" />
            Sprayed
          </span>
          <span>
            <span className="inline-block w-3 h-3 bg-green-700 rounded-sm mr-1" />
            Field
          </span>
          <span>
            <span className="inline-block w-3 h-1 border-t border-white opacity-25 mr-1" />
            Planned path
          </span>
        </div>
      </div>
    </div>
  );
}
