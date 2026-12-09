import { useQuery } from "@tanstack/react-query";
import { Database, FlaskConical } from "lucide-react";
import { fetchBotStatus } from "../../api/client";
import {
  formatCalendarDate,
  formatDateTime,
  formatSeason,
  formatStatsProvider,
} from "../../utils/format";

/**
 * Always-visible reminder of where the numbers come from. In DEMO mode the clubs, squads,
 * shirt numbers, ages and injuries are real (ESPN snapshot) but every match, result, minute,
 * stat and price is simulated, so no demo stat should be read as something that happened.
 */
export function DataModeBanner() {
  const { data: status } = useQuery({
    queryKey: ["bot-status"],
    queryFn: fetchBotStatus,
    refetchInterval: 30_000,
    staleTime: 15_000,
  });
  if (!status) return null;

  if (status.data_mode === "live") {
    const synced = status.live_sync?.finished_at;
    return (
      <div className="mb-5 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-amber-500/30 bg-amber-500/5 px-4 py-2 text-xs text-amber-200">
        <span className="flex items-center gap-1.5 font-mono font-semibold text-amber-400">
          <Database className="h-3.5 w-3.5" />
          LIVE · {formatStatsProvider(status.stats_provider).toUpperCase()}
        </span>
        <span>
          Temporada {formatSeason(status.season)}: partidos, estadísticas y plantillas reales
          {status.odds_api_key_configured ? " y cuotas de The Odds API" : " (sin clave de cuotas)"}.
        </span>
        <span className="text-amber-300/70">
          {synced ? `Última sincronización: ${formatDateTime(synced)}` : "Primera sincronización en curso…"}
        </span>
      </div>
    );
  }

  const dataset = status.mock_dataset;
  return (
    <div className="mb-5 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-cyan-500/30 bg-cyan-500/5 px-4 py-2 text-xs text-cyan-100">
      <span className="flex items-center gap-1.5 font-mono font-semibold text-cyan-400">
        <FlaskConical className="h-3.5 w-3.5" />
        DEMO · datos simulados
      </span>
      <span>
        Clubes, plantillas, dorsales, edades y lesiones de la temporada{" "}
        {formatSeason(dataset?.season)} son reales (ESPN
        {dataset ? `, ${formatCalendarDate(dataset.squads_as_of)}` : ""}); partidos, resultados,
        minutos, estadísticas y cuotas son simulados a partir del uso real de cada jugador. Para
        datos reales pon <code className="font-mono">DATA_MODE=live</code> en{" "}
        <code className="font-mono">.env</code>.
      </span>
    </div>
  );
}
