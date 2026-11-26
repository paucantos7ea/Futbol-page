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
import type { TeamAnalyticsOut } from "../types";
import { formatDateTime, formatOdd, formatPct } from "../utils/format";

const columnHelper = createColumnHelper<TeamAnalyticsOut>();

export function TeamsAnalyticsPage() {
  const [leagueId, setLeagueId] = useState<string>("");
  const [selectedTeamId, setSelectedTeamId] = useState<number | null>(null);
  const [sorting, setSorting] = useState<SortingState>([
    { id: "points", desc: true },
  ]);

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

  const { data: teamDetail, isLoading: loadingDetail } = useQuery({
    queryKey: ["team-detail", selectedTeamId],
    queryFn: () => fetchTeamDetail(selectedTeamId as number),
    enabled: selectedTeamId !== null,
  });

  const columns = useMemo(
    () => [
      columnHelper.display({
        id: "pos",
        header: "Pos",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-slate-400 tabular-nums">
            {row.index + 1}
          </span>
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
        header: "GF/GA Loc",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-cyan-300 tabular-nums">
            {row.original.gf_home}/{row.original.ga_home}
          </span>
        ),
      }),
      columnHelper.display({
        id: "away_goals",
        header: "GF/GA Vis",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-amber-300 tabular-nums">
            {row.original.gf_away}/{row.original.ga_away}
          </span>
        ),
      }),
      columnHelper.accessor("smoothed_attack_home", {
        header: "Atq/Def Loc",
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
        header: "Atq/Def Vis",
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
      columnHelper.accessor("over_25_pct", {
        header: "% Over 2.5",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-200 tabular-nums">
            {formatPct(info.getValue(), 0, info.getValue() <= 1)}
          </span>
        ),
      }),
      columnHelper.accessor("btts_pct", {
        header: "% BTTS",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-200 tabular-nums">
            {formatPct(info.getValue(), 0, info.getValue() <= 1)}
          </span>
        ),
      }),
      columnHelper.accessor("avg_corners", {
        header: "Córners",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-300 tabular-nums">
            {info.getValue().toFixed(1)}
          </span>
        ),
      }),
      columnHelper.accessor("avg_yellow_cards", {
        header: "Tarj.",
        cell: (info) => (
          <span className="font-mono text-xs text-amber-400 tabular-nums">
            {info.getValue().toFixed(1)}
          </span>
        ),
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
            Clasificación, fuerzas de ataque/defensa suavizadas (Shrinkage Bayesiano), tendencias de goles y rating Elo.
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

      {/* Team Recent Matches Inspector */}
      {selectedTeamId !== null && (
        <div className="rounded-xl border border-cyan-500/30 bg-slate-900/95 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-cyan-400">
              {teamDetail ? `${teamDetail.name} · Últimos Partidos` : "Cargando equipo..."}
            </h2>
            <button
              type="button"
              onClick={() => setSelectedTeamId(null)}
              className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {loadingDetail ? (
            <div className="text-xs text-slate-400">Cargando partidos recientes...</div>
          ) : teamDetail && teamDetail.recent_matches.length > 0 ? (
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
              {teamDetail.recent_matches.slice(0, 6).map((m) => (
                <Link
                  key={m.id}
                  to={`/matches/${m.id}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 hover:border-cyan-500/40 transition-colors"
                >
                  <div className="flex items-center justify-between text-[11px] font-mono text-slate-500">
                    <span>J{m.matchday}</span>
                    <span>{formatDateTime(m.kickoff_utc)}</span>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-xs font-semibold text-slate-100">
                    <span className="truncate">
                      {m.home_team.short_name} vs {m.away_team.short_name}
                    </span>
                    <span className="font-mono text-emerald-400 tabular-nums">
                      {m.home_goals !== null && m.away_goals !== null
                        ? `${m.home_goals}-${m.away_goals}`
                        : `λ ${formatOdd(m.lambda_home, 1)}-${formatOdd(m.lambda_away, 1)}`}
                    </span>
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <div className="text-xs text-slate-400">Sin partidos recientes registrados.</div>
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
