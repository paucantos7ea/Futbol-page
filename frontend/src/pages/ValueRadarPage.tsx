import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  type SortingState,
  useReactTable,
} from "@tanstack/react-table";
import {
  ArrowUpDown,
  CheckCircle2,
  Clock,
  Filter,
  Play,
  Radar,
  SlidersHorizontal,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { createPaperBet, fetchLeagues, fetchValueBets } from "../api/client";
import { KpiCard } from "../components/common/KpiCard";
import { ValueBadge } from "../components/common/ValueBadge";
import type { ValueBetOut } from "../types";
import {
  formatDateTime,
  formatMarketLabel,
  formatOdd,
  formatPct,
  formatSelectionLabel,
  formatSignedPct,
  formatUnits,
} from "../utils/format";

const columnHelper = createColumnHelper<ValueBetOut>();

const MARKET_FILTER_OPTIONS = [
  { value: "", label: "Todos los mercados" },
  { value: "TEAM_MARKETS", label: "Mercados de Partido (1X2 / Totales / BTTS)" },
  { value: "PLAYER_PROPS", label: "Player Props (Tiros / Goles / Tarjetas)" },
  { value: "1X2", label: "Solo 1X2" },
  { value: "OVER_UNDER_25", label: "Over/Under 2.5" },
  { value: "BTTS", label: "Ambos Marcan (BTTS)" },
  { value: "player_shots", label: "Tiros Jugador" },
  { value: "player_shots_on_target", label: "Tiros a Puerta" },
];

export function ValueRadarPage() {
  const queryClient = useQueryClient();

  const [leagueId, setLeagueId] = useState<string>("");
  const [marketFilter, setMarketFilter] = useState<string>("");
  const [bookmaker, setBookmaker] = useState<string>("");
  const [minEvPct, setMinEvPct] = useState<number>(2);
  const [sorting, setSorting] = useState<SortingState>([{ id: "ev", desc: true }]);
  const [toast, setToast] = useState<{ type: "ok" | "err"; text: string } | null>(null);
  const [simulatingId, setSimulatingId] = useState<number | null>(null);

  const { data: leagues = [] } = useQuery({
    queryKey: ["leagues"],
    queryFn: fetchLeagues,
    staleTime: 60_000,
  });

  const isCategory = marketFilter === "TEAM_MARKETS" || marketFilter === "PLAYER_PROPS";

  const {
    data: radarData,
    isLoading,
    isError,
    error,
  } = useQuery({
    queryKey: ["value-bets", leagueId, marketFilter, bookmaker, minEvPct],
    queryFn: () =>
      fetchValueBets({
        league_id: leagueId ? Number(leagueId) : undefined,
        market_category: isCategory ? marketFilter : undefined,
        market: !isCategory && marketFilter ? marketFilter : undefined,
        bookmaker: bookmaker || undefined,
        min_ev: minEvPct / 100,
      }),
    refetchInterval: 60_000,
  });

  const simulateMutation = useMutation({
    mutationFn: (vb: ValueBetOut) => {
      setSimulatingId(vb.id);
      return createPaperBet({
        value_bet_id: vb.id,
        match_id: vb.match_id,
        player_id: vb.player_id,
        market: vb.market,
        selection: vb.selection,
        line: vb.line,
        bookmaker: vb.bookmaker,
        odd_taken: vb.bookie_odd,
        prob_bot: vb.prob_bot,
        stake_units: vb.suggested_virtual_stake > 0 ? vb.suggested_virtual_stake : undefined,
      });
    },
    onSuccess: (_data, vb) => {
      setSimulatingId(null);
      queryClient.invalidateQueries({ queryKey: ["paper-bets"] });
      queryClient.invalidateQueries({ queryKey: ["paper-bet-metrics"] });
      setToast({
        type: "ok",
        text: `Pick simulado: ${vb.player_name ?? `${vb.home_team_name} vs ${vb.away_team_name}`} · ${formatMarketLabel(vb.market)} @${formatOdd(vb.bookie_odd)}`,
      });
      window.setTimeout(() => setToast(null), 4500);
    },
    onError: (err: Error) => {
      setSimulatingId(null);
      setToast({
        type: "err",
        text: err.message || "Error al simular el pick en Paper Betting.",
      });
      window.setTimeout(() => setToast(null), 5000);
    },
  });

  const items = radarData?.items ?? [];

  const bookmakerOptions = useMemo(() => {
    const defaults = ["Bet365", "Pinnacle", "Winamax", "Betfair"];
    const set = new Set<string>(defaults);
    for (const item of items) {
      if (item.bookmaker) set.add(item.bookmaker);
    }
    return Array.from(set).sort();
  }, [items]);

  const columns = useMemo(
    () => [
      columnHelper.accessor(
        (row) =>
          row.is_player_prop && row.player_name
            ? `${row.player_name} (${row.home_team_name} vs ${row.away_team_name})`
            : `${row.home_team_name} vs ${row.away_team_name}`,
        {
          id: "fixture",
          header: "Partido / Jugador",
          cell: ({ row }) => {
            const vb = row.original;
            return (
              <div className="min-w-[200px]">
                {vb.is_player_prop && vb.player_name ? (
                  <>
                    <Link
                      to={`/players?playerId=${vb.player_id ?? ""}`}
                      className="font-semibold text-cyan-400 hover:text-cyan-300 transition-colors"
                    >
                      {vb.player_name}
                    </Link>
                    <div className="text-xs text-slate-400">
                      <Link
                        to={`/matches/${vb.match_id}`}
                        className="hover:text-slate-200 underline-offset-2 hover:underline"
                      >
                        {vb.home_team_name} vs {vb.away_team_name}
                      </Link>
                    </div>
                  </>
                ) : (
                  <Link
                    to={`/matches/${vb.match_id}`}
                    className="font-semibold text-slate-100 hover:text-emerald-400 transition-colors"
                  >
                    {vb.home_team_name} vs {vb.away_team_name}
                  </Link>
                )}
                <div className="mt-0.5 text-[11px] text-slate-500 font-mono tabular-nums">
                  {vb.league_name} · {formatDateTime(vb.kickoff_utc)}
                </div>
              </div>
            );
          },
        }
      ),
      columnHelper.accessor("market", {
        header: "Mercado + Línea",
        cell: ({ row }) => {
          const vb = row.original;
          return (
            <div className="min-w-[130px]">
              <div className="text-xs font-medium text-slate-200">
                {formatMarketLabel(vb.market)}
              </div>
              <div className="text-xs font-mono text-cyan-400 tabular-nums">
                {formatSelectionLabel(vb.selection, vb.line)}
              </div>
            </div>
          );
        },
      }),
      columnHelper.accessor("bookmaker", {
        header: "Casa",
        cell: (info) => (
          <span className="rounded bg-slate-800 px-2 py-0.5 text-xs font-medium text-slate-200">
            {info.getValue()}
          </span>
        ),
      }),
      columnHelper.accessor("bookie_odd", {
        header: "Cuota",
        cell: (info) => (
          <span className="font-mono font-bold text-amber-400 tabular-nums">
            {formatOdd(info.getValue())}
          </span>
        ),
      }),
      columnHelper.accessor("prob_bot", {
        header: "Bot Prob / Justa",
        cell: ({ row }) => (
          <div className="font-mono text-xs tabular-nums">
            <div className="text-cyan-400 font-semibold">
              {formatPct(row.original.prob_bot, 1)}
            </div>
            <div className="text-slate-400">
              @{formatOdd(row.original.fair_odd_bot)}
            </div>
          </div>
        ),
      }),
      columnHelper.accessor("fair_prob_market_novig", {
        header: "No-Vig Mkt",
        cell: (info) => (
          <span className="font-mono text-xs text-slate-300 tabular-nums">
            {formatPct(info.getValue(), 1)}
          </span>
        ),
      }),
      columnHelper.accessor("ev", {
        header: "EV %",
        cell: (info) => (
          <ValueBadge variant="ev">
            {formatSignedPct(info.getValue(), 2, true)}
          </ValueBadge>
        ),
      }),
      columnHelper.accessor("edge_vs_bookie", {
        header: "Edge %",
        cell: ({ row }) => (
          <div className="font-mono text-xs tabular-nums">
            <div className="text-cyan-400 font-semibold">
              {formatSignedPct(row.original.edge_vs_bookie, 2, true)}
            </div>
            {row.original.edge_vs_market !== null && (
              <div className="text-[11px] text-slate-500">
                vs Mkt {formatSignedPct(row.original.edge_vs_market, 1, true)}
              </div>
            )}
          </div>
        ),
      }),
      columnHelper.accessor("suggested_virtual_stake", {
        header: "Stake Kelly",
        cell: ({ row }) => (
          <div className="font-mono text-xs tabular-nums">
            <div className="font-semibold text-slate-100">
              {formatUnits(row.original.suggested_virtual_stake)}
            </div>
            <div className="text-[10px] text-slate-500">
              Full {formatPct(row.original.kelly_full, 1)}
            </div>
          </div>
        ),
      }),
      columnHelper.accessor("confidence_score", {
        header: "Conf.",
        cell: (info) => {
          const val = info.getValue();
          return (
            <span
              className={`font-mono text-xs font-semibold tabular-nums ${
                val >= 75
                  ? "text-emerald-400"
                  : val >= 50
                  ? "text-cyan-400"
                  : "text-amber-400"
              }`}
            >
              {val.toFixed(0)}/100
            </span>
          );
        },
      }),
      columnHelper.display({
        id: "actions",
        header: "Acción",
        cell: ({ row }) => {
          const vb = row.original;
          const busy = simulateMutation.isPending && simulatingId === vb.id;
          return (
            <button
              type="button"
              disabled={busy}
              onClick={() => simulateMutation.mutate(vb)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50 transition-colors whitespace-nowrap"
            >
              <Play className="h-3 w-3 fill-current" />
              {busy ? "Guardando..." : "Simular Pick"}
            </button>
          );
        },
      }),
    ],
    [simulateMutation, simulatingId]
  );

  const table = useReactTable({
    data: items,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <Radar className="h-6 w-6 text-emerald-400" />
            Radar de Value Bets (EV+)
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Mejor cuota por selección que supera la línea No-Vig de referencia (Pinnacle) y con EV positivo según la
            probabilidad del bot (mezcla del modelo con el mercado).
          </p>
        </div>
      </div>

      {/* Toast Notification */}
      {toast && (
        <div
          className={`flex items-center justify-between rounded-xl border px-4 py-3 text-sm ${
            toast.type === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/40 bg-rose-500/10 text-rose-300"
          }`}
        >
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {toast.text}
          </span>
          <Link
            to="/paper-betting"
            className="text-xs font-semibold underline hover:text-emerald-200 ml-4"
          >
            Ver en Paper Betting
          </Link>
        </div>
      )}

      {/* Top KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Picks EV+ Activos"
          value={radarData?.total ?? 0}
          sublabel="Oportunidades filtradas en radar"
          tone="emerald"
          icon={<Sparkles className="h-4 w-4 text-emerald-400" />}
        />
        <KpiCard
          label="EV Medio"
          value={radarData ? formatSignedPct(radarData.avg_ev, 2, true) : "—"}
          sublabel="Valor esperado medio de la selección"
          tone="cyan"
          icon={<TrendingUp className="h-4 w-4 text-cyan-400" />}
        />
        <KpiCard
          label="Mayor Edge Detectado"
          value={radarData ? formatSignedPct(radarData.max_edge, 2, true) : "—"}
          sublabel="Diferencia máxima prob. Bot vs Casa"
          tone="amber"
          icon={<SlidersHorizontal className="h-4 w-4 text-amber-400" />}
        />
        <KpiCard
          label="Última Ejecución Bot"
          value={formatDateTime(radarData?.last_run_at)}
          sublabel="Escaneo Dixon-Coles + Props"
          tone="default"
          icon={<Clock className="h-4 w-4 text-slate-400" />}
        />
      </div>

      {/* Filters Bar */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400 mb-3">
          <Filter className="h-3.5 w-3.5 text-cyan-400" />
          Filtros Cuantitativos
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div>
            <label className="block text-xs text-slate-400 mb-1">Liga</label>
            <select
              value={leagueId}
              onChange={(e) => setLeagueId(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Todas las ligas</option>
              {leagues.map((lg) => (
                <option key={lg.id} value={lg.id}>
                  {lg.name} ({lg.country})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-xs text-slate-400 mb-1">Mercado</label>
            <select
              value={marketFilter}
              onChange={(e) => setMarketFilter(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {MARKET_FILTER_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-xs text-slate-400 mb-1">Casa de Apuestas</label>
            <select
              value={bookmaker}
              onChange={(e) => setBookmaker(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Todas las casas</option>
              {bookmakerOptions.map((bk) => (
                <option key={bk} value={bk}>
                  {bk}
                </option>
              ))}
            </select>
          </div>

          <div>
            <div className="flex items-center justify-between text-xs text-slate-400 mb-1">
              <span>EV Mínimo (%)</span>
              <span className="font-mono font-bold text-emerald-400 tabular-nums">
                ≥ {minEvPct}%
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={25}
              step={0.5}
              value={minEvPct}
              onChange={(e) => setMinEvPct(Number(e.target.value))}
              className="w-full accent-emerald-400 cursor-pointer mt-2"
            />
            <div className="flex justify-between text-[10px] font-mono text-slate-500 tabular-nums">
              <span>0%</span>
              <span>12.5%</span>
              <span>25%</span>
            </div>
          </div>
        </div>
      </div>

      {/* Table */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
        {isLoading ? (
          <div className="p-10 text-center text-sm text-slate-400">
            Escaneando matriz EV+ en base de datos local...
          </div>
        ) : isError ? (
          <div className="p-10 text-center text-sm text-rose-400">
            Error cargando Value Bets: {(error as Error).message}
          </div>
        ) : items.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-400">
            No se encontraron Value Bets con EV ≥ {minEvPct}% para los filtros actuales.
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
                        className={`px-4 py-3 font-semibold select-none ${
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
                    className="hover:bg-slate-800/40 transition-colors"
                  >
                    {row.getVisibleCells().map((cell) => (
                      <td key={cell.id} className="px-4 py-3 align-middle">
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
