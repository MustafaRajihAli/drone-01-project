import { BrowserRouter, Routes, Route, NavLink } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import MissionPlanner from "./pages/MissionPlanner";
import LiveFlight from "./pages/LiveFlight";
import FleetDashboard from "./pages/FleetDashboard";
import DroneSimulator from "./pages/DroneSimulator";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5000, refetchInterval: 2000 } },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <div className="min-h-screen bg-gray-950 text-white">
          <nav className="bg-gray-900 border-b border-gray-700 px-6 py-3 flex items-center gap-6">
            <span className="font-bold text-green-400 text-lg">🚁 Iraq Drone #01</span>
            <NavLink
              to="/"
              className={({ isActive }) =>
                `text-sm ${isActive ? "text-white" : "text-gray-400 hover:text-white"}`
              }
            >
              Mission Planner
            </NavLink>
            <NavLink
              to="/live"
              className={({ isActive }) =>
                `text-sm ${isActive ? "text-white" : "text-gray-400 hover:text-white"}`
              }
            >
              Live Flight
            </NavLink>
            <NavLink
              to="/fleet"
              className={({ isActive }) =>
                `text-sm ${isActive ? "text-white" : "text-gray-400 hover:text-white"}`
              }
            >
              Fleet Dashboard
            </NavLink>
            <NavLink
              to="/sim"
              className={({ isActive }) =>
                `text-sm ${isActive ? "text-white font-semibold" : "text-gray-400 hover:text-white"}`
              }
            >
              🛸 Simulator
            </NavLink>
          </nav>

          <main className="p-4">
            <Routes>
              <Route path="/" element={<MissionPlanner />} />
              <Route path="/live" element={<LiveFlight />} />
              <Route path="/fleet" element={<FleetDashboard />} />
              <Route path="/sim" element={<DroneSimulator />} />
            </Routes>
          </main>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
