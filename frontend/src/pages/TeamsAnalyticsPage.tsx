import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  type SortingState,
  useReactTable,
} from "@tanstack/react-table";
import { ArrowUpDown, Shield, X } from "lucide-react";
import { fetchLeagues, fetchTeamDetail, fetchTeams } from "../api/client";
import type { MatchSummaryOut, TeamAnalyticsOut } from "../types";
import { formatKickoff, formatOdd, formatPct, formatShortDate } from "../utils/format";

const columnHelper = createColumnHelper<TeamAnalyticsOut>();

/** Result from the club's point of view: V (win), E (draw) or D (loss). */
function resultFor(teamId: number, m: MatchSummaryOut): "V" | "E" | "D" | null {
  if (m.home_goals === null || m.away_goals === null) return null;
  const own = m.home_team.id === teamId ? m.home_goals : m.away_goals;
  const other = m.home_team.id === teamId ? m.away_goals : m.home_goals;
  if (own > other) return "V";
  if (own === other) return "E";
  return "D";
}

const RESULT_CLASSES: Record<"V" | "E" | "D", string> = {
  V: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  E: "bg-slate-600/30 text-slate-200 border-slate-500/40",
  D: "bg-rose-500/20 text-rose-300 border-rose-500/40",
};

export function TeamsAnalyticsPage() {
  const [leagueId, setLeagueId] = useState<string>("");
  const [selectedTeamId, setSelectedTeamId] = useState<number | null>(null);
  // Default order = the API's: league, then table position.
  const [sorting, setSorting] = useState<SortingState>([]);

  const { data: leagues = [] } = useQuery({
    queryKey: ["leagues"],
    queryFn: fetchLeagues,
    staleTime: 60_000,
  });

  const {
    data: teams = [],
    isLoading,
    isError,
    error,
  } = useQuery({
    queryKey: ["teams", leagueId],
    queryFn: () => fetchTeams(leagueId ? Number(leagueId) : undefined),
  });

  const {
    data: teamDetail,
    isLoading: loadingDetail,
    isError: detailFailed,
  } = useQuery({
    queryKey: ["team-detail", selectedTeamId],
    queryFn: () => fetchTeamDetail(selectedTeamId as number),
    enabled: selectedTeamId !== null,
  });

  const columns = useMemo(
    () => [
      columnHelper.accessor("rank", {
        header: "Pos",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-400 tabular-nums">{info.getValue()}</span>
        ),
      }),
      columnHelper.accessor("name", {
        header: "Equipo",
        cell: ({ row }) => (
          <div>
            <div className="font-semibold text-slate-100">{row.original.name}</div>
            <div className="text-[11px] text-slate-500">{row.original.league_name}</div>
          </div>
        ),
      }),
      columnHelper.accessor("played", {
        header: "PJ",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-300 tabular-nums">
            {info.getValue()}
          </span>
        ),
      }),
      columnHelper.display({
        id: "record",
        header: "V-E-D",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-slate-300 tabular-nums whitespace-nowrap">
            {row.original.wins}-{row.original.draws}-{row.original.losses}
          </span>
        ),
      }),
      columnHelper.accessor("points", {
        header: "Pts",
        cell: (info) => (
          <span className="font-mono text-sm font-bold text-emerald-400 tabular-nums">
            {info.getValue()}
          </span>
        ),
      }),
      columnHelper.display({
        id: "home_goals",
        header: "GF/GC local",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-cyan-300 tabular-nums">
            {row.original.gf_home}/{row.original.ga_home}
          </span>
        ),
      }),
      columnHelper.display({
        id: "away_goals",
        header: "GF/GC visit.",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-amber-300 tabular-nums">
            {row.original.gf_away}/{row.original.ga_away}
          </span>
        ),
      }),
      columnHelper.accessor("smoothed_attack_home", {
        header: "Atq/Def local",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums whitespace-nowrap">
            <span className="text-emerald-400">
              {row.original.smoothed_attack_home.toFixed(2)}
            </span>
            <span className="text-slate-500"> / </span>
            <span className="text-cyan-400">
              {row.original.smoothed_defense_home.toFixed(2)}
            </span>
          </span>
        ),
      }),
      columnHelper.accessor("smoothed_attack_away", {
        header: "Atq/Def visit.",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums whitespace-nowrap">
            <span className="text-emerald-400">
              {row.original.smoothed_attack_away.toFixed(2)}
            </span>
            <span className="text-slate-500"> / </span>
            <span className="text-cyan-400">
              {row.original.smoothed_defense_away.toFixed(2)}
            </span>
          </span>
        ),
      }),
      // The API sends these two as percentages (0-100).
      columnHelper.accessor("over_25_pct", {
        header: "% Más 2.5",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-200 tabular-nums">
            {formatPct(info.getValue(), 0, false)}
          </span>
        ),
      }),
      columnHelper.accessor("btts_pct", {
        header: "% Ambos marcan",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-200 tabular-nums">
            {formatPct(info.getValue(), 0, false)}
          </span>
        ),
      }),
      columnHelper.accessor("avg_corners", {
        header: "Córners/p",
        cell: (info) => {
          const val = info.getValue();
          return (
            <span className="font-mono text-xs text-slate-300 tabular-nums">
              {val !== null ? val.toFixed(1) : "—"}
            </span>
          );
        },
      }),
      columnHelper.accessor("avg_yellow_cards", {
        header: "Amarillas/p",
        cell: (info) => {
          const val = info.getValue();
          return (
            <span className="font-mono text-xs text-amber-400 tabular-nums">
              {val !== null ? val.toFixed(1) : "—"}
            </span>
          );
        },
      }),
      columnHelper.accessor("elo_rating", {
        header: "Elo",
        cell: (info) => (
          <span className="font-mono text-xs font-bold text-cyan-400 tabular-nums">
            {info.getValue().toFixed(0)}
          </span>
        ),
      }),
    ],
    []
  );

  const table = useReactTable({
    data: teams,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <Shield className="h-6 w-6 text-emerald-400" />
            Analítica de Equipos
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Clasificación de cada liga, fuerzas de ataque/defensa suavizadas (shrinkage bayesiano),
            tendencias de goles y Elo calculado con los resultados de esta temporada. Pulsa un
            equipo para ver sus resultados y próximos partidos.
          </p>
        </div>

        <select
          value={leagueId}
          onChange={(e) => setLeagueId(e.target.value)}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
        >
          <option value="">Todas las ligas</option>
          {leagues.map((lg) => (
            <option key={lg.id} value={lg.id}>
              {lg.name} ({lg.country})
            </option>
          ))}
        </select>
      </div>

      {/* Team Matches Inspector */}
      {selectedTeamId !== null && (
        <div className="rounded-xl border border-cyan-500/30 bg-slate-900/95 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-cyan-400">
              {teamDetail
                ? `${teamDetail.name} · ${teamDetail.rank}º en ${teamDetail.league_name} · ${teamDetail.points} pts`
                : "Cargando equipo..."}
            </h2>
            <button
              type="button"
              onClick={() => setSelectedTeamId(null)}
              className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              aria-label="Cerrar"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {detailFailed ? (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
              No se pudo cargar la ficha del equipo. Revisa que el backend esté activo.
            </div>
          ) : loadingDetail || !teamDetail ? (
            <div className="text-xs text-slate-400">Cargando partidos...</div>
          ) : (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Últimos resultados
                </div>
                {teamDetail.recent_matches.length === 0 ? (
                  <div className="text-xs text-slate-500">Todavía no ha jugado partidos de liga.</div>
                ) : (
                  <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                    {teamDetail.recent_matches.map((m) => {
                      const result = resultFor(teamDetail.id, m);
                      return (
                        <Link
                          key={m.id}
                          to={`/matches/${m.id}`}
                          className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 hover:border-cyan-500/40 transition-colors"
                        >
                          <div className="flex items-center justify-between text-[11px] font-mono text-slate-500">
                            <span>J{m.matchday}</span>
                            <span>{formatShortDate(m.kickoff_utc)}</span>
                          </div>
                          <div className="mt-1 flex items-center justify-between gap-2 text-xs font-semibold text-slate-100">
                            <span className="truncate">
                              {m.home_team.short_name} vs {m.away_team.short_name}
                            </span>
                            <span className="flex items-center gap-1.5 font-mono tabular-nums">
                              {m.home_goals}-{m.away_goals}
                              {result && (
                                <span
                                  className={`rounded border px-1 text-[10px] ${RESULT_CLASSES[result]}`}
                                >
                                  {result}
                                </span>
                              )}
                            </span>
                          </div>
                        </Link>
                      );
                    })}
                  </div>
                )}
              </div>
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Próximos partidos
                </div>
                {teamDetail.upcoming_matches.length === 0 ? (
                  <div className="text-xs text-slate-500">No hay partidos programados.</div>
                ) : (
                  <div className="grid grid-cols-1 gap-2">
                    {teamDetail.upcoming_matches.map((m) => (
                      <Link
                        key={m.id}
                        to={`/matches/${m.id}`}
                        className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 hover:border-cyan-500/40 transition-colors"
                      >
                        <div className="flex items-center justify-between text-[11px] font-mono text-slate-500">
                          <span>J{m.matchday}</span>
                          <span>{formatKickoff(m.kickoff_utc)}</span>
                        </div>
                        <div className="mt-1 flex items-center justify-between gap-2 text-xs font-semibold text-slate-100">
                          <span className="truncate">
                            {m.home_team.short_name} vs {m.away_team.short_name}
                          </span>
                          <span className="font-mono text-cyan-400 tabular-nums">
                            {m.prob_home !== null
                              ? `1 ${formatPct(m.prob_home, 0)} · X ${formatPct(m.prob_draw, 0)} · 2 ${formatPct(m.prob_away, 0)}`
                              : `λ ${formatOdd(m.lambda_home, 1)}-${formatOdd(m.lambda_away, 1)}`}
                          </span>
                        </div>
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Teams Table */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
        {isLoading ? (
          <div className="p-10 text-center text-sm text-slate-400">
            Calculando fuerzas ofensivas/defensivas suavizadas...
          </div>
        ) : isError ? (
          <div className="p-10 text-center text-sm text-rose-400">
            Error cargando equipos: {(error as Error).message}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead className="border-b border-slate-800 bg-slate-950/80 text-xs uppercase tracking-wider text-slate-400">
                {table.getHeaderGroups().map((hg) => (
                  <tr key={hg.id}>
                    {hg.headers.map((header) => (
                      <th
                        key={header.id}
                        onClick={header.column.getToggleSortingHandler()}
                        className={`px-3 py-3 font-semibold select-none whitespace-nowrap ${
                          header.column.getCanSort()
                            ? "cursor-pointer hover:text-slate-100"
                            : ""
                        }`}
                      >
                        <div className="inline-flex items-center gap-1">
                          {flexRender(
                            header.column.columnDef.header,
                            header.getContext()
                          )}
                          {header.column.getCanSort() && (
                            <ArrowUpDown className="h-3 w-3 text-slate-500" />
                          )}
                        </div>
                      </th>
                    ))}
                  </tr>
                ))}
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {table.getRowModel().rows.map((row) => (
                  <tr
                    key={row.id}
                    onClick={() => setSelectedTeamId(row.original.id)}
                    className={`cursor-pointer transition-colors ${
                      selectedTeamId === row.original.id
                        ? "bg-cyan-500/10"
                        : "hover:bg-slate-800/40"
                    }`}
                  >
                    {row.getVisibleCells().map((cell) => (
                      <td key={cell.id} className="px-3 py-2.5 align-middle">
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
