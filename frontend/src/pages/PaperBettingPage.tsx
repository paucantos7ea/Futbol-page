import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Award,
  BarChart2,
  Percent,
  Trash2,
  TrendingDown,
  TrendingUp,
  Wallet,
} from "lucide-react";
import {
  deletePaperBet,
  fetchPaperBetMetrics,
  fetchPaperBets,
} from "../api/client";
import {
  EquityCurveChart,
  MarketBreakdownChart,
} from "../components/charts/EquityCurveChart";
import { KpiCard } from "../components/common/KpiCard";
import { statusToVariant, ValueBadge } from "../components/common/ValueBadge";
import {
  formatDateTime,
  formatMarketLabel,
  formatOdd,
  formatPct,
  formatSelectionLabel,
  formatStatus,
  formatUnits,
} from "../utils/format";

const STATUS_TABS = [
  { value: "", label: "Todas" },
  { value: "PENDING", label: "Pendientes" },
  { value: "WON", label: "Ganadas" },
  { value: "LOST", label: "Perdidas" },
  { value: "VOID", label: "Nulas" },
];

export function PaperBettingPage() {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<string>("");

  const [actionError, setActionError] = useState<string | null>(null);

  const {
    data: metrics,
    isLoading: loadingMetrics,
    isError: metricsFailed,
  } = useQuery({
    queryKey: ["paper-bet-metrics"],
    queryFn: fetchPaperBetMetrics,
  });

  const {
    data: bets = [],
    isLoading: loadingBets,
    isError: betsFailed,
  } = useQuery({
    queryKey: ["paper-bets", statusFilter],
    queryFn: () => fetchPaperBets({ status: statusFilter || undefined }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deletePaperBet(id),
    onSuccess: () => {
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["paper-bets"] });
      queryClient.invalidateQueries({ queryKey: ["paper-bet-metrics"] });
    },
    onError: (err: Error) => {
      setActionError(err.message || "No se pudo eliminar la apuesta.");
    },
  });

  const netProfit = metrics?.net_profit_units ?? 0;
  const roiYield = metrics?.roi_yield_pct ?? 0;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
          <Wallet className="h-6 w-6 text-emerald-400" />
          Paper Betting & Backtesting
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          Auditoría completa de rendimiento virtual, Closing Line Value (CLV), calibración Brier/Log-Loss y drawdown.
        </p>
      </div>

      {(metricsFailed || actionError) && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          {actionError ??
            "No se pudieron cargar las métricas de Paper Betting. Revisa que el backend esté en marcha."}
        </div>
      )}

      {/* Primary KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Bankroll Virtual Actual"
          value={metrics ? formatUnits(metrics.current_bankroll, 2) : "—"}
          sublabel={
            metrics
              ? `Inicial: ${formatUnits(metrics.initial_bankroll, 2)}`
              : undefined
          }
          tone="cyan"
          icon={<Wallet className="h-4 w-4 text-cyan-400" />}
        />
        <KpiCard
          label="Beneficio Neto"
          value={metrics ? formatUnits(netProfit, 2, true) : "—"}
          sublabel={
            metrics
              ? `${metrics.net_profit_pct >= 0 ? "+" : ""}${metrics.net_profit_pct.toFixed(
                  2
                )}% sobre bankroll`
              : undefined
          }
          tone={netProfit >= 0 ? "emerald" : "rose"}
          icon={
            netProfit >= 0 ? (
              <TrendingUp className="h-4 w-4 text-emerald-400" />
            ) : (
              <TrendingDown className="h-4 w-4 text-rose-400" />
            )
          }
        />
        <KpiCard
          label="Yield / ROI %"
          value={
            metrics
              ? `${roiYield >= 0 ? "+" : ""}${roiYield.toFixed(2)}%`
              : "—"
          }
          sublabel={
            metrics
              ? `Volumen: ${formatUnits(metrics.total_staked, 1)} (${metrics.settled_bets} cerradas)`
              : undefined
          }
          tone={roiYield >= 0 ? "emerald" : "rose"}
          icon={<Percent className="h-4 w-4 text-emerald-400" />}
        />
        <KpiCard
          label="Acierto % · cuota media ganada"
          value={metrics ? `${metrics.hit_rate_pct.toFixed(1)}%` : "—"}
          sublabel={
            metrics
              ? `${metrics.wins} ganadas - ${metrics.losses} perdidas · cuota media ${formatOdd(
                  metrics.avg_winning_odd
                )}`
              : undefined
          }
          tone="default"
          icon={<Award className="h-4 w-4 text-amber-400" />}
        />
      </div>

      {/* Calibration & Risk KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Max Drawdown %"
          value={metrics ? `${metrics.max_drawdown_pct.toFixed(2)}%` : "—"}
          sublabel="Máxima caída pico-valle del bankroll"
          tone="rose"
          icon={<TrendingDown className="h-4 w-4 text-rose-400" />}
        />
        <KpiCard
          label="CLV Medio %"
          value={
            metrics?.avg_clv_pct !== null && metrics?.avg_clv_pct !== undefined
              ? `${metrics.avg_clv_pct >= 0 ? "+" : ""}${metrics.avg_clv_pct.toFixed(2)}%`
              : "—"
          }
          sublabel="Batida a la línea de cierre (Closing Line)"
          tone={
            (metrics?.avg_clv_pct ?? 0) >= 0 ? "emerald" : "amber"
          }
          icon={<Activity className="h-4 w-4 text-cyan-400" />}
        />
        <KpiCard
          label="Brier Score (1X2 / Binario)"
          value={
            metrics
              ? `${
                  metrics.brier_score_1x2 !== null
                    ? metrics.brier_score_1x2.toFixed(4)
                    : "—"
                } / ${
                  metrics.brier_score_binary !== null
                    ? metrics.brier_score_binary.toFixed(4)
                    : "—"
                }`
              : "—"
          }
          sublabel="Menor = mejor · 1X2 al azar (1/3 cada uno) = 0.667"
          tone="cyan"
          icon={<BarChart2 className="h-4 w-4 text-cyan-400" />}
        />
        <KpiCard
          label="Log-Loss"
          value={
            metrics?.log_loss !== null && metrics?.log_loss !== undefined
              ? metrics.log_loss.toFixed(4)
              : "—"
          }
          sublabel={`Pendientes: ${metrics?.pending_bets ?? 0} picks`}
          tone="cyan"
          icon={<Activity className="h-4 w-4 text-cyan-400" />}
        />
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Curva de Equity (Bankroll Virtual)
              </h2>
              <p className="text-xs text-slate-400">
                Evolución cronológica tras cada apuesta liquidada
              </p>
            </div>
          </div>
          {loadingMetrics ? (
            <div className="h-72 flex items-center justify-center text-sm text-slate-400">
              Cargando curva de equity...
            </div>
          ) : metrics && metrics.equity_curve.length > 0 ? (
            <EquityCurveChart
              points={metrics.equity_curve}
              initialBankroll={metrics.initial_bankroll}
            />
          ) : (
            <div className="h-72 flex items-center justify-center text-sm text-slate-500">
              No hay apuestas liquidadas suficientes para trazar la curva.
            </div>
          )}
        </div>

        <div className="xl:col-span-5 rounded-xl border border-slate-800 bg-slate-900/90 p-5">
          <div className="mb-3">
            <h2 className="text-sm font-semibold text-slate-100">
              ROI % por Categoría de Mercado
            </h2>
            <p className="text-xs text-slate-400">
              1X2 · Goles Más/Menos · Ambos marcan · Player props
            </p>
          </div>
          {loadingMetrics ? (
            <div className="h-64 flex items-center justify-center text-sm text-slate-400">
              Cargando desglose...
            </div>
          ) : metrics && metrics.market_breakdown.length > 0 ? (
            <MarketBreakdownChart breakdown={metrics.market_breakdown} />
          ) : (
            <div className="h-64 flex items-center justify-center text-sm text-slate-500">
              Sin desglose de mercados aún.
            </div>
          )}
        </div>
      </div>

      {/* Paper Bets History Table */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/80 px-4 py-3">
          <div className="text-sm font-semibold text-slate-100">
            Registro de Paper Bets ({bets.length})
          </div>
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900 p-1">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.value}
                type="button"
                onClick={() => setStatusFilter(tab.value)}
                className={`rounded-md px-3 py-1 text-xs font-semibold transition-colors ${
                  statusFilter === tab.value
                    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                    : "text-slate-400 hover:text-slate-200 border border-transparent"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        {loadingBets ? (
          <div className="p-8 text-center text-sm text-slate-400">
            Cargando historial de paper betting...
          </div>
        ) : betsFailed ? (
          <div className="p-8 text-center text-sm text-rose-300">
            No se pudo cargar el registro de apuestas. Comprueba que el backend está activo.
          </div>
        ) : bets.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-400">
            No hay apuestas registradas con este filtro. Simula picks desde el Radar de Value Bets.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 text-xs uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3">Fecha / Partido</th>
                  <th className="px-4 py-3">Mercado & Pick</th>
                  <th className="px-4 py-3">Casa</th>
                  <th className="px-4 py-3">Cuota Tomada</th>
                  <th className="px-4 py-3">Cierre / CLV</th>
                  <th className="px-4 py-3">Prob. Bot</th>
                  <th className="px-4 py-3">Stake</th>
                  <th className="px-4 py-3">Estado</th>
                  <th className="px-4 py-3">PnL</th>
                  <th className="px-4 py-3 text-right">Eliminar</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {bets.map((bet) => (
                  <tr key={bet.id} className="hover:bg-slate-800/40">
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-100">
                        {bet.player_name ? `${bet.player_name} · ` : ""}
                        {bet.match_label}
                      </div>
                      <div className="text-[11px] font-mono text-slate-500 tabular-nums">
                        {bet.league_name} · {formatDateTime(bet.placed_at)}
                        {bet.is_auto_bot && (
                          <span className="ml-2 rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-400">
                            AUTO BOT
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-xs text-slate-200">
                        {formatMarketLabel(bet.market)}
                      </div>
                      <div className="text-xs font-mono text-cyan-400 tabular-nums">
                        {formatSelectionLabel(bet.selection, bet.line)}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">{bet.bookmaker}</td>
                    <td className="px-4 py-3 font-mono font-bold text-amber-400 tabular-nums">
                      {formatOdd(bet.odd_taken)}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs tabular-nums">
                      {bet.closing_odd !== null ? (
                        <div>
                          <div className="text-slate-300">{formatOdd(bet.closing_odd)}</div>
                          {bet.clv !== null && (
                            <div
                              className={
                                bet.clv >= 0 ? "text-emerald-400" : "text-rose-400"
                              }
                            >
                              CLV {bet.clv >= 0 ? "+" : ""}
                              {bet.clv.toFixed(2)}%
                            </div>
                          )}
                        </div>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-cyan-400 tabular-nums">
                      {formatPct(bet.prob_bot, 1)}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-200 tabular-nums">
                      {formatUnits(bet.stake_units)}
                    </td>
                    <td className="px-4 py-3">
                      <ValueBadge variant={statusToVariant(bet.status)}>
                        {formatStatus(bet.status)}
                      </ValueBadge>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs font-bold tabular-nums">
                      <span
                        className={
                          bet.profit_units > 0
                            ? "text-emerald-400"
                            : bet.profit_units < 0
                            ? "text-rose-400"
                            : "text-slate-400"
                        }
                      >
                        {formatUnits(bet.profit_units, 2, true)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(bet.id)}
                        className="rounded-md p-1.5 text-slate-500 hover:bg-rose-500/15 hover:text-rose-400 transition-colors"
                        title="Eliminar paper bet"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </td>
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
