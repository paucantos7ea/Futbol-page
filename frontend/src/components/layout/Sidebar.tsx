import { useState } from "react";
import { NavLink } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Bot,
  CalendarDays,
  Menu,
  Radar,
  Shield,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { fetchBotStatus } from "../../api/client";
import { formatStatsProvider } from "../../utils/format";

interface NavItem {
  to: string;
  label: string;
  icon: typeof Radar;
  end?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Radar de Value Bets", icon: Radar, end: true },
  { to: "/matches", label: "Centro de Partidos", icon: CalendarDays },
  { to: "/players", label: "Lab. de Jugadores", icon: Users },
  { to: "/teams", label: "Analítica de Equipos", icon: Shield },
  { to: "/paper-betting", label: "Paper Betting", icon: Wallet },
  { to: "/bot-control", label: "Control Bot & APIs", icon: Bot },
];

export function Sidebar() {
  const [mobileOpen, setMobileOpen] = useState(false);

  const { data: botStatus, isError: statusFailed } = useQuery({
    queryKey: ["bot-status"],
    queryFn: fetchBotStatus,
    refetchInterval: 30_000,
    staleTime: 15_000,
  });

  // The mode comes from the backend's .env: until it answers, say nothing rather than guess.
  const isLive = botStatus?.data_mode === "live";
  const modeLabel = !botStatus
    ? statusFailed
      ? "SIN CONEXIÓN"
      : "CONECTANDO…"
    : isLive
      ? `LIVE · ${formatStatsProvider(botStatus.stats_provider).toUpperCase()}`
      : "DEMO · SIMULADO";
  const modeTone = !botStatus
    ? "bg-slate-800/60 border-slate-700 text-slate-400"
    : isLive
      ? "bg-amber-500/10 border-amber-500/30 text-amber-400"
      : "bg-cyan-500/10 border-cyan-500/30 text-cyan-400";

  const sidebarContent = (
    <div className="flex h-full flex-col bg-slate-950 border-r border-slate-800/90">
      {/* Brand header */}
      <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800/80">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
            <BarChart3 className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-wider text-slate-100">
              FOOTBALL QUANT
            </div>
            <div className="text-[10px] font-mono uppercase tracking-widest text-cyan-400">
              100% Fútbol · Terminal
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setMobileOpen(false)}
          className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 lg:hidden"
          aria-label="Cerrar menú"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      {/* Mode & Scheduler Status Pill */}
      <div className="px-4 py-3 border-b border-slate-800/60">
        <div
          className={`flex items-center justify-between rounded-lg px-3 py-2 border text-xs font-mono ${modeTone}`}
        >
          <span className="flex items-center gap-2 font-semibold">
            <span
              className={`h-2 w-2 rounded-full ${
                !botStatus
                  ? statusFailed
                    ? "bg-rose-400"
                    : "bg-slate-500 animate-pulse"
                  : isLive
                    ? "bg-amber-400 animate-pulse"
                    : "bg-emerald-400"
              }`}
            />
            {modeLabel}
          </span>
          <span className="text-[11px] text-slate-400 tabular-nums">
            {botStatus ? `${botStatus.active_value_bets} EV+` : "Local $0"}
          </span>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1 px-3 py-4 overflow-y-auto">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/25 shadow-sm"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-100 border border-transparent"
                }`
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      {/* Footer telemetry */}
      <div className="border-t border-slate-800/80 px-4 py-3 text-[11px] text-slate-500 space-y-1 font-mono">
        <div className="flex items-center justify-between">
          <span className="flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5 text-cyan-400" />
            Motor Dixon-Coles
          </span>
          <span className="text-emerald-400 tabular-nums">
            {botStatus?.scheduler_running ? "ACTIVO" : "LISTO"}
          </span>
        </div>
        <div className="flex items-center justify-between tabular-nums">
          <span>Partidos Prog.</span>
          <span className="text-slate-300">{botStatus?.matches_scheduled ?? "—"}</span>
        </div>
        <div className="flex items-center justify-between tabular-nums">
          <span>Coste Infra</span>
          <span className="text-emerald-400">$0.00 Local</span>
        </div>
      </div>
    </div>
  );

  return (
    <>
      {/* Mobile Top Bar */}
      <div className="sticky top-0 z-30 flex items-center justify-between border-b border-slate-800 bg-slate-950/95 px-4 py-3 backdrop-blur lg:hidden">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="rounded-md p-1.5 text-slate-300 hover:bg-slate-800"
            aria-label="Abrir navegación"
          >
            <Menu className="h-5 w-5" />
          </button>
          <span className="text-sm font-bold tracking-wider text-slate-100">
            FOOTBALL QUANT
          </span>
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-[11px] font-mono font-semibold border ${modeTone}`}
        >
          {modeLabel}
        </span>
      </div>

      {/* Mobile Drawer Overlay */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-50 w-64 max-w-[80vw] h-full">{sidebarContent}</div>
        </div>
      )}

      {/* Desktop Fixed Sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-64">
        {sidebarContent}
      </aside>
    </>
  );
}
