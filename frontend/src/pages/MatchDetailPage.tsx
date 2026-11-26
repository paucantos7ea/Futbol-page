import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Play, Sparkles, TrendingUp, Users } from "lucide-react";
import { createPaperBet, fetchMatchDetail } from "../api/client";
import { ScoreMatrixHeatmap } from "../components/charts/ScoreMatrixHeatmap";
import { ValueBadge } from "../components/common/ValueBadge";
import type { BookmakerOddsComparison, MatchPlayerPropProjection, ValueBetOut } from "../types";
import {
  formatDateTime,
  formatMarketLabel,
  formatOdd,
  formatPct,
  formatSelectionLabel,
  formatSignedPct,
} from "../utils/format";

interface DerivedCardItem {
  label: string;
  probBot: number;
  fairOddBot: number;
  bestOdd: number | null;
  bestBookie: string | null;
  ev: number | null;
}

function findBestMarketOdd(
  oddsComparison: BookmakerOddsComparison[],
  marketAliases: string[],
  selectionAliases: string[],
  line?: number
): { odd: number | null; bookmaker: string | null } {
  let bestOdd: number | null = null;
  let bestBookie: string | null = null;

  for (const row of oddsComparison) {
    const marketMatches = marketAliases.some(
      (m) => row.market.toUpperCase() === m.toUpperCase()
    );
    if (!marketMatches) continue;
    if (line !== undefined && row.line !== null && Math.abs(row.line - line) > 1e-6) {
      continue;
    }
    for (const selKey of selectionAliases) {
      const candidate = row.odds[selKey] ?? row.odds[selKey.toUpperCase()] ?? row.odds[selKey.toLowerCase()];
      if (typeof candidate === "number" && (bestOdd === null || candidate > bestOdd)) {
        bestOdd = candidate;
        bestBookie = row.bookmaker;
      }
    }
  }
  return { odd: bestOdd, bookmaker: bestBookie };
}

export function MatchDetailPage() {
  const { id } = useParams<{ id: string }>();
  const matchId = Number(id);
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<"team" | "props">("team");
  const [toast, setToast] = useState<string | null>(null);

  const {
    data: detail,
    isLoading,
    isError,
    error,
  } = useQuery({
    queryKey: ["match-detail", matchId],
    queryFn: () => fetchMatchDetail(matchId),
    enabled: Number.isFinite(matchId) && matchId > 0,
  });

  const simulateValueBet = useMutation({
    mutationFn: (vb: ValueBetOut) =>
      createPaperBet({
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
      }),
    onSuccess: (_res, vb) => {
      queryClient.invalidateQueries({ queryKey: ["paper-bets"] });
      queryClient.invalidateQueries({ queryKey: ["paper-bet-metrics"] });
      setToast(
        `Pick simulado: ${formatMarketLabel(vb.market)} (${formatSelectionLabel(
          vb.selection,
          vb.line
        )}) @${formatOdd(vb.bookie_odd)}`
      );
      window.setTimeout(() => setToast(null), 4000);
    },
  });

  const simulateProp = useMutation({
    mutationFn: (prop: MatchPlayerPropProjection) =>
      createPaperBet({
        match_id: matchId,
        player_id: prop.player_id,
        market: prop.market,
        selection: "OVER",
        line: prop.line,
        bookmaker: prop.best_bookmaker ?? "Bet365",
        odd_taken: prop.best_odd ?? prop.fair_odd_over,
        prob_bot: prop.prob_over,
      }),
    onSuccess: (_res, prop) => {
      queryClient.invalidateQueries({ queryKey: ["paper-bets"] });
      queryClient.invalidateQueries({ queryKey: ["paper-bet-metrics"] });
      setToast(`Player Prop simulado: ${prop.player_name} Over ${prop.line} ${prop.stat_key}`);
      window.setTimeout(() => setToast(null), 4000);
    },
  });

  const scoreMatrix = useMemo(() => {
    if (!detail?.prediction) return null;
    if (detail.prediction.score_matrix) return detail.prediction.score_matrix;
    if (detail.prediction.score_matrix_json) {
      try {
        return JSON.parse(detail.prediction.score_matrix_json) as number[][];
      } catch {
        return null;
      }
    }
    return null;
  }, [detail]);

  const derivedCards: DerivedCardItem[] = useMemo(() => {
    if (!detail?.prediction) return [];
    const p = detail.prediction;
    const oc = detail.odds_comparison;

    const specs: Array<{
      label: string;
      prob: number;
      markets: string[];
      selections: string[];
      line?: number;
    }> = [
      {
        label: "Over 1.5 Goles",
        prob: p.prob_over_15,
        markets: ["OVER_UNDER_15", "totals"],
        selections: ["OVER", "Over 1.5"],
        line: 1.5,
      },
      {
        label: "Over 2.5 Goles",
        prob: p.prob_over_25,
        markets: ["OVER_UNDER_25", "totals"],
        selections: ["OVER", "Over 2.5"],
        line: 2.5,
      },
      {
        label: "Under 2.5 Goles",
        prob: p.prob_under_25,
        markets: ["OVER_UNDER_25", "totals"],
        selections: ["UNDER", "Under 2.5"],
        line: 2.5,
      },
      {
        label: "Over 3.5 Goles",
        prob: p.prob_over_35,
        markets: ["OVER_UNDER_35", "totals"],
        selections: ["OVER", "Over 3.5"],
        line: 3.5,
      },
      {
        label: "Ambos Marcan (Sí)",
        prob: p.prob_btts_yes,
        markets: ["BTTS"],
        selections: ["YES", "Sí"],
      },
      {
        label: "Ambos Marcan (No)",
        prob: p.prob_btts_no,
        markets: ["BTTS"],
        selections: ["NO", "No"],
      },
      {
        label: "Doble Oportunidad 1X",
        prob: p.prob_home + p.prob_draw,
        markets: ["DOUBLE_CHANCE"],
        selections: ["1X"],
      },
      {
        label: "Doble Oportunidad X2",
        prob: p.prob_draw + p.prob_away,
        markets: ["DOUBLE_CHANCE"],
        selections: ["X2"],
      },
      {
        label: "Doble Oportunidad 12",
        prob: p.prob_home + p.prob_away,
        markets: ["DOUBLE_CHANCE"],
        selections: ["12"],
      },
    ];

    return specs.map((sp) => {
      const fairOddBot = sp.prob > 0 ? 1 / sp.prob : 999;
      const best = findBestMarketOdd(oc, sp.markets, sp.selections, sp.line);
      const ev = best.odd !== null ? sp.prob * best.odd - 1 : null;
      return {
        label: sp.label,
        probBot: sp.prob,
        fairOddBot,
        bestOdd: best.odd,
        bestBookie: best.bookmaker,
        ev,
      };
    });
  }, [detail]);

  if (isLoading) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
        Calculando inteligencia pre-partido...
      </div>
    );
  }

  if (isError || !detail) {
    return (
      <div className="space-y-4">
        <Link
          to="/matches"
          className="inline-flex items-center gap-1.5 text-sm text-cyan-400 hover:text-cyan-300"
        >
          <ArrowLeft className="h-4 w-4" />
          Volver a Partidos
        </Link>
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-6 text-sm text-rose-300">
          Error cargando detalle del partido: {(error as Error)?.message ?? "No encontrado"}
        </div>
      </div>
    );
  }

  const pred = detail.prediction;
  const marketNoVigHome = detail.market_novig_1x2?.HOME ?? detail.market_novig_1x2?.["1"] ?? null;
  const marketNoVigDraw = detail.market_novig_1x2?.DRAW ?? detail.market_novig_1x2?.["X"] ?? null;
  const marketNoVigAway = detail.market_novig_1x2?.AWAY ?? detail.market_novig_1x2?.["2"] ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to="/matches"
          className="inline-flex items-center gap-1.5 text-sm text-slate-400 hover:text-cyan-400 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          Volver al Centro de Partidos
        </Link>
        <div className="text-xs font-mono text-slate-400 tabular-nums">
          {detail.league.name} · Jornada {detail.matchday} · {formatDateTime(detail.kickoff_utc)}
        </div>
      </div>

      {toast && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          {toast}
        </div>
      )}

      {/* Head-to-head Quantitative Header */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-5">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3 md:items-center">
          <div>
            <div className="text-xs uppercase tracking-wider text-cyan-400 font-mono">Local</div>
            <div className="text-xl font-bold text-slate-100">{detail.home_team.name}</div>
            <div className="mt-1 text-xs font-mono text-slate-400 tabular-nums">
              Elo {detail.home_team.elo_rating.toFixed(0)} ·{" "}
              <span className="text-cyan-400 font-semibold">
                λ_H = {formatOdd(pred?.lambda_home)}
              </span>
            </div>
          </div>

          <div className="flex flex-col items-center justify-center text-center">
            {detail.status === "FINISHED" &&
            detail.home_goals !== null &&
            detail.away_goals !== null ? (
              <div className="rounded-xl border border-slate-700 bg-slate-950 px-5 py-2 font-mono text-3xl font-bold text-slate-100 tabular-nums">
                {detail.home_goals} - {detail.away_goals}
              </div>
            ) : (
              <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-4 py-1.5 font-mono text-sm font-semibold text-cyan-300">
                PRE-PARTIDO
              </div>
            )}
            <div className="mt-2 text-xs font-mono text-slate-400 tabular-nums">
              Dixon-Coles ρ = {pred ? pred.rho_used.toFixed(4) : "—"}
            </div>
          </div>

          <div className="md:text-right">
            <div className="text-xs uppercase tracking-wider text-amber-400 font-mono">
              Visitante
            </div>
            <div className="text-xl font-bold text-slate-100">{detail.away_team.name}</div>
            <div className="mt-1 text-xs font-mono text-slate-400 tabular-nums">
              Elo {detail.away_team.elo_rating.toFixed(0)} ·{" "}
              <span className="text-amber-400 font-semibold">
                λ_A = {formatOdd(pred?.lambda_away)}
              </span>
            </div>
          </div>
        </div>

        {/* Visual 1X2 Bar: Model vs Market No-Vig */}
        {pred && (
          <div className="space-y-2.5 border-t border-slate-800 pt-4">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-300">
                Distribución 1X2 · Modelo Dixon-Coles
              </span>
              <span className="font-mono text-slate-400 tabular-nums">
                1: {formatPct(pred.prob_home, 1)} | X: {formatPct(pred.prob_draw, 1)} | 2:{" "}
                {formatPct(pred.prob_away, 1)}
              </span>
            </div>
            <div className="flex h-4 w-full overflow-hidden rounded-full bg-slate-950 border border-slate-800">
              <div
                style={{ width: `${pred.prob_home * 100}%` }}
                className="bg-cyan-500/80 transition-all"
                title={`Local (1): ${formatPct(pred.prob_home, 1)}`}
              />
              <div
                style={{ width: `${pred.prob_draw * 100}%` }}
                className="bg-slate-500/80 transition-all"
                title={`Empate (X): ${formatPct(pred.prob_draw, 1)}`}
              />
              <div
                style={{ width: `${pred.prob_away * 100}%` }}
                className="bg-amber-500/80 transition-all"
                title={`Visitante (2): ${formatPct(pred.prob_away, 1)}`}
              />
            </div>

            {marketNoVigHome !== null && marketNoVigDraw !== null && marketNoVigAway !== null && (
              <>
                <div className="flex items-center justify-between text-xs pt-1">
                  <span className="font-semibold text-slate-400">
                    Consenso Mercado No-Vig
                  </span>
                  <span className="font-mono text-slate-400 tabular-nums">
                    1: {formatPct(marketNoVigHome, 1)} | X: {formatPct(marketNoVigDraw, 1)} | 2:{" "}
                    {formatPct(marketNoVigAway, 1)}
                  </span>
                </div>
                <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-slate-950 border border-slate-800">
                  <div
                    style={{ width: `${marketNoVigHome * 100}%` }}
                    className="bg-cyan-500/40"
                  />
                  <div
                    style={{ width: `${marketNoVigDraw * 100}%` }}
                    className="bg-slate-500/40"
                  />
                  <div
                    style={{ width: `${marketNoVigAway * 100}%` }}
                    className="bg-amber-500/40"
                  />
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* Internal Tabs */}
      <div className="inline-flex rounded-xl border border-slate-800 bg-slate-900 p-1">
        <button
          type="button"
          onClick={() => setActiveTab("team")}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-colors ${
            activeTab === "team"
              ? "bg-emerald-500/15 text-emerald-400 border border-emerald-500/30"
              : "text-slate-400 hover:text-slate-100 border border-transparent"
          }`}
        >
          <TrendingUp className="h-4 w-4" />
          Mercados de Partido
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("props")}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-colors ${
            activeTab === "props"
              ? "bg-cyan-500/15 text-cyan-400 border border-cyan-500/30"
              : "text-slate-400 hover:text-slate-100 border border-transparent"
          }`}
        >
          <Users className="h-4 w-4" />
          Player Props Proyectados ({detail.player_props.length})
        </button>
      </div>

      {activeTab === "team" ? (
        <div className="space-y-6">
          {/* Score Matrix + Derived Markets */}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
            <div className="xl:col-span-6">
              <ScoreMatrixHeatmap
                matrix={scoreMatrix}
                homeName={detail.home_team.short_name}
                awayName={detail.away_team.short_name}
              />
            </div>

            <div className="xl:col-span-6 space-y-3">
              <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5">
                <h3 className="text-sm font-semibold text-slate-100 mb-3">
                  Mercados Derivados (Bot vs Mejor Cuota)
                </h3>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {derivedCards.map((card) => (
                    <div
                      key={card.label}
                      className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 flex items-center justify-between gap-2"
                    >
                      <div>
                        <div className="text-xs font-semibold text-slate-200">
                          {card.label}
                        </div>
                        <div className="mt-0.5 text-[11px] font-mono text-slate-400 tabular-nums">
                          Bot {formatPct(card.probBot, 1)} · Justa @{formatOdd(card.fairOddBot)}
                        </div>
                      </div>
                      <div className="text-right font-mono tabular-nums">
                        {card.bestOdd !== null ? (
                          <>
                            <div className="text-xs font-bold text-amber-400">
                              @{formatOdd(card.bestOdd)}
                            </div>
                            <div className="text-[10px] text-slate-500">{card.bestBookie}</div>
                            {card.ev !== null && card.ev > 0 && (
                              <div className="text-[10px] font-semibold text-emerald-400">
                                {formatSignedPct(card.ev, 1)}
                              </div>
                            )}
                          </>
                        ) : (
                          <span className="text-[11px] text-slate-500">Sin cuota</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {/* Detected Value Bets for this match */}
          {detail.value_bets.length > 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
              <div className="border-b border-slate-800 bg-slate-950/80 px-4 py-3 flex items-center gap-2 text-sm font-semibold text-emerald-400">
                <Sparkles className="h-4 w-4" />
                Value Bets Detectados en este Partido ({detail.value_bets.length})
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5">Mercado</th>
                      <th className="px-4 py-2.5">Selección</th>
                      <th className="px-4 py-2.5">Casa</th>
                      <th className="px-4 py-2.5">Cuota</th>
                      <th className="px-4 py-2.5">Prob. Bot</th>
                      <th className="px-4 py-2.5">EV %</th>
                      <th className="px-4 py-2.5">Acción</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {detail.value_bets.map((vb) => (
                      <tr key={vb.id} className="hover:bg-slate-800/40">
                        <td className="px-4 py-2.5 text-slate-200">
                          {vb.player_name ? `${vb.player_name} · ` : ""}
                          {formatMarketLabel(vb.market)}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-cyan-400 tabular-nums">
                          {formatSelectionLabel(vb.selection, vb.line)}
                        </td>
                        <td className="px-4 py-2.5 text-slate-300">{vb.bookmaker}</td>
                        <td className="px-4 py-2.5 font-mono font-bold text-amber-400 tabular-nums">
                          @{formatOdd(vb.bookie_odd)}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-200 tabular-nums">
                          {formatPct(vb.prob_bot, 1)} (@{formatOdd(vb.fair_odd_bot)})
                        </td>
                        <td className="px-4 py-2.5">
                          <ValueBadge variant="ev">{formatSignedPct(vb.ev, 2)}</ValueBadge>
                        </td>
                        <td className="px-4 py-2.5">
                          <button
                            type="button"
                            onClick={() => simulateValueBet.mutate(vb)}
                            className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25"
                          >
                            <Play className="h-3 w-3 fill-current" />
                            Simular
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Bookmaker Odds Comparison & Vig % */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
            <div className="border-b border-slate-800 bg-slate-950/80 px-4 py-3 text-sm font-semibold text-slate-100">
              Comparativa de Cuotas, Probabilidades No-Vig y Vig % por Casa
            </div>
            {detail.odds_comparison.length === 0 ? (
              <div className="p-6 text-sm text-slate-400">
                No hay snapshots de cuotas registrados para este partido.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5">Casa</th>
                      <th className="px-4 py-2.5">Mercado</th>
                      <th className="px-4 py-2.5">Cuotas Decimales</th>
                      <th className="px-4 py-2.5">Probs. No-Vig</th>
                      <th className="px-4 py-2.5">Vig % (Overround)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {detail.odds_comparison.map((row, idx) => (
                      <tr key={`${row.bookmaker}-${row.market}-${idx}`} className="hover:bg-slate-800/40">
                        <td className="px-4 py-2.5 font-semibold text-slate-200">
                          {row.bookmaker}
                        </td>
                        <td className="px-4 py-2.5 text-slate-300">
                          {formatMarketLabel(row.market)}
                          {row.line !== null ? ` (${row.line})` : ""}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs text-amber-400 tabular-nums">
                          {Object.entries(row.odds)
                            .map(([k, v]) => `${k}: ${formatOdd(v)}`)
                            .join(" · ")}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs text-cyan-400 tabular-nums">
                          {Object.entries(row.fair_probs_novig)
                            .map(([k, v]) => `${k}: ${formatPct(v, 1)}`)
                            .join(" · ")}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs tabular-nums">
                          <span
                            className={
                              row.vig_pct > 6
                                ? "text-rose-400"
                                : row.vig_pct > 4
                                ? "text-amber-400"
                                : "text-emerald-400"
                            }
                          >
                            {row.vig_pct.toFixed(2)}%
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      ) : (
        /* Player Props Tab */
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden">
          <div className="border-b border-slate-800 bg-slate-950/80 px-4 py-3 text-sm font-semibold text-slate-100">
            Player Props Proyectados (Distribución Discreta Binomial Negativa / Poisson)
          </div>
          {detail.player_props.length === 0 ? (
            <div className="p-8 text-center text-sm text-slate-400">
              No hay proyecciones de player props disponibles para este encuentro.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                  <tr>
                    <th className="px-4 py-3">Jugador</th>
                    <th className="px-4 py-3">Prop & Línea</th>
                    <th className="px-4 py-3">Distribución</th>
                    <th className="px-4 py-3">Media / Var Adj.</th>
                    <th className="px-4 py-3">Prob. Over / Justa</th>
                    <th className="px-4 py-3">Mejor Casa</th>
                    <th className="px-4 py-3">EV %</th>
                    <th className="px-4 py-3">Acciones</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {detail.player_props.map((prop, idx) => (
                    <tr key={`${prop.player_id}-${prop.stat_key}-${idx}`} className="hover:bg-slate-800/40">
                      <td className="px-4 py-3">
                        <Link
                          to={`/players?playerId=${prop.player_id}&metric=${prop.stat_key}&line=${prop.line}`}
                          className="font-semibold text-cyan-400 hover:text-cyan-300"
                        >
                          {prop.player_name}
                        </Link>
                        <div className="text-xs text-slate-400">
                          {prop.team_name} · {prop.position}
                        </div>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs tabular-nums">
                        <div className="text-slate-200 font-semibold">
                          {formatMarketLabel(prop.stat_key)}
                        </div>
                        <div className="text-amber-400">Over {prop.line}</div>
                      </td>
                      <td className="px-4 py-3">
                        <ValueBadge variant="model">
                          {prop.distribution_used.toLowerCase().includes("neg")
                            ? "Binomial Neg."
                            : "Poisson"}
                        </ValueBadge>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-300 tabular-nums">
                        μ {prop.mean_adj.toFixed(2)} / σ² {prop.variance_adj.toFixed(2)}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs tabular-nums">
                        <span className="text-cyan-400 font-semibold">
                          {formatPct(prop.prob_over, 1)}
                        </span>{" "}
                        <span className="text-slate-400">(@{formatOdd(prop.fair_odd_over)})</span>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs tabular-nums">
                        {prop.best_odd ? (
                          <span className="text-amber-400 font-semibold">
                            {prop.best_bookmaker} @{formatOdd(prop.best_odd)}
                          </span>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {prop.ev !== null ? (
                          <ValueBadge variant={prop.ev > 0 ? "ev" : "void"}>
                            {formatSignedPct(prop.ev, 2)}
                          </ValueBadge>
                        ) : (
                          <span className="text-xs text-slate-500">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2">
                          <Link
                            to={`/players?playerId=${prop.player_id}&metric=${prop.stat_key}&line=${prop.line}`}
                            className="rounded border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:border-cyan-500 hover:text-cyan-300"
                          >
                            Lab
                          </Link>
                          {prop.best_odd && (
                            <button
                              type="button"
                              onClick={() => simulateProp.mutate(prop)}
                              className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25"
                            >
                              <Play className="h-3 w-3 fill-current" />
                              Simular
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
