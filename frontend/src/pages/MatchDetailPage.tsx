import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Play,
  Sparkles,
  TrendingUp,
  Users,
} from "lucide-react";
import { createPaperBet, fetchMatchDetail } from "../api/client";
import { ScoreMatrixHeatmap } from "../components/charts/ScoreMatrixHeatmap";
import { AvailabilityBadge } from "../components/common/AvailabilityBadge";
import { ValueBadge } from "../components/common/ValueBadge";
import type {
  MatchDetailOut,
  MatchMarketCardOut,
  MatchPlayerPropProjection,
  ValueBetOut,
} from "../types";
import {
  formatKickoff,
  formatMarketLabel,
  formatOdd,
  formatPct,
  formatPosition,
  formatSelectionLabel,
  formatSignedPct,
  formatStatus,
  parseApiDate,
} from "../utils/format";

const SELECTION_SHORT: Record<string, string> = {
  HOME: "1",
  DRAW: "X",
  AWAY: "2",
  OVER: "Más",
  UNDER: "Menos",
  YES: "Sí",
  NO: "No",
};

function marketCardLabel(card: MatchMarketCardOut): string {
  if (card.market === "1X2") {
    return formatSelectionLabel(card.selection);
  }
  if (card.market.startsWith("OU_")) {
    return `${card.selection === "OVER" ? "Más de" : "Menos de"} ${card.line ?? ""} goles`;
  }
  if (card.market === "BTTS") {
    return `Ambos marcan: ${card.selection === "YES" ? "Sí" : "No"}`;
  }
  if (card.market === "DOUBLE_CHANCE") {
    return `Doble oportunidad ${card.selection}`;
  }
  return `${formatMarketLabel(card.market)} · ${formatSelectionLabel(card.selection, card.line)}`;
}

/** Paper bets are only accepted before kick-off (the API answers 409 otherwise). */
function isOpenForBets(detail: MatchDetailOut): boolean {
  const kickoff = parseApiDate(detail.kickoff_utc);
  return detail.status === "SCHEDULED" && kickoff !== null && kickoff.getTime() > Date.now();
}

function StatusPill({ status }: { status: string }) {
  if (status === "LIVE") {
    return (
      <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-1.5 font-mono text-sm font-semibold text-rose-300">
        EN JUEGO
      </div>
    );
  }
  if (status === "CANCELLED") {
    return (
      <div className="rounded-xl border border-slate-600 bg-slate-800/60 px-4 py-1.5 font-mono text-sm font-semibold text-slate-300">
        APLAZADO
      </div>
    );
  }
  return (
    <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-4 py-1.5 font-mono text-sm font-semibold text-cyan-300">
      PRE-PARTIDO
    </div>
  );
}

function BoxScore({ detail }: { detail: MatchDetailOut }) {
  const rows: Array<[string, number | null, number | null, number]> = [
    ["xG", detail.home_xg, detail.away_xg, 2],
    ["Tiros", detail.home_shots, detail.away_shots, 0],
    ["A puerta", detail.home_shots_on_target, detail.away_shots_on_target, 0],
    ["Córners", detail.home_corners, detail.away_corners, 0],
    ["Amarillas", detail.home_yellow_cards, detail.away_yellow_cards, 0],
  ];
  const shown = rows.filter(([, h, a]) => h !== null && a !== null);
  if (shown.length === 0) return null;
  return (
    <div className="flex flex-wrap justify-center gap-x-4 gap-y-1 border-t border-slate-800 pt-3 text-xs font-mono tabular-nums text-slate-400">
      {shown.map(([label, h, a, decimals]) => (
        <span key={label}>
          {label}{" "}
          <span className="text-slate-200">
            {(h as number).toFixed(decimals)} - {(a as number).toFixed(decimals)}
          </span>
        </span>
      ))}
    </div>
  );
}

export function MatchDetailPage() {
  const { id } = useParams<{ id: string }>();
  const matchId = Number(id);
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<"team" | "props">("team");
  const [toast, setToast] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const toastTimer = useRef<number | null>(null);

  const showToast = (kind: "ok" | "error", text: string) => {
    setToast({ kind, text });
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  };
  useEffect(
    () => () => {
      if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    },
    []
  );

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

  const onBetError = (err: unknown) =>
    showToast("error", `No se pudo simular: ${(err as Error)?.message ?? "error desconocido"}`);

  /** The page may have been open since before kick-off: check again when the button is pressed. */
  const stillOpen = (): boolean => {
    if (detail && isOpenForBets(detail)) return true;
    showToast("error", "El partido ya ha empezado: solo se simulan apuestas antes del inicio.");
    return false;
  };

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
      showToast(
        "ok",
        `Pick simulado: ${formatMarketLabel(vb.market)} (${formatSelectionLabel(
          vb.selection,
          vb.line
        )}) a ${formatOdd(vb.bookie_odd)} en ${vb.bookmaker}`
      );
    },
    onError: onBetError,
  });

  const simulateProp = useMutation({
    mutationFn: (prop: MatchPlayerPropProjection) => {
      if (prop.best_odd === null || prop.best_bookmaker === null) {
        return Promise.reject(new Error("no hay cuota de ninguna casa para este prop"));
      }
      if (prop.prob_bot_over === null) {
        return Promise.reject(new Error("el modelo no da una probabilidad apostable para este prop"));
      }
      return createPaperBet({
        match_id: matchId,
        player_id: prop.player_id,
        market: prop.market,
        selection: "OVER",
        line: prop.line,
        bookmaker: prop.best_bookmaker,
        odd_taken: prop.best_odd,
        prob_bot: prop.prob_bot_over,
      });
    },
    onSuccess: (_res, prop) => {
      queryClient.invalidateQueries({ queryKey: ["paper-bets"] });
      queryClient.invalidateQueries({ queryKey: ["paper-bet-metrics"] });
      showToast(
        "ok",
        `Player prop simulado: ${prop.player_name}, ${formatMarketLabel(prop.market)} más de ${
          prop.line
        } a ${formatOdd(prop.best_odd)}`
      );
    },
    onError: onBetError,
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
  const openForBets = isOpenForBets(detail);
  const marketNoVigHome = detail.market_novig_1x2?.HOME ?? null;
  const marketNoVigDraw = detail.market_novig_1x2?.DRAW ?? null;
  const marketNoVigAway = detail.market_novig_1x2?.AWAY ?? null;
  const valueSelections = new Set(
    detail.value_bets
      .filter((vb) => vb.player_id === null)
      .map((vb) => `${vb.market}|${vb.selection}`)
  );
  // Radar picks on player props, to mark the rows of the props tab that really are picks.
  const propPicks = new Set(
    detail.value_bets
      .filter((vb) => vb.player_id !== null)
      .map((vb) => `${vb.player_id}|${vb.market}|${vb.line}|${vb.selection}`)
  );
  const underPropPicks = detail.value_bets.filter(
    (vb) => vb.player_id !== null && vb.selection === "UNDER"
  ).length;
  const isFinished =
    detail.status === "FINISHED" && detail.home_goals !== null && detail.away_goals !== null;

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
          {detail.league.name} · Jornada {detail.matchday} · {formatKickoff(detail.kickoff_utc)} ·{" "}
          {formatStatus(detail.status)}
        </div>
      </div>

      {toast && (
        <div
          className={`flex items-center gap-2 rounded-xl border px-4 py-3 text-sm ${
            toast.kind === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/40 bg-rose-500/10 text-rose-300"
          }`}
        >
          {toast.kind === "ok" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" />
          )}
          {toast.text}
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
                λ local = {formatOdd(pred?.lambda_home)}
              </span>
            </div>
          </div>

          <div className="flex flex-col items-center justify-center text-center">
            {isFinished ? (
              <div className="rounded-xl border border-slate-700 bg-slate-950 px-5 py-2 font-mono text-3xl font-bold text-slate-100 tabular-nums">
                {detail.home_goals} - {detail.away_goals}
              </div>
            ) : (
              <StatusPill status={detail.status} />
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
                λ visitante = {formatOdd(pred?.lambda_away)}
              </span>
            </div>
          </div>
        </div>

        {isFinished && <BoxScore detail={detail} />}

        {!pred && (
          <div className="border-t border-slate-800 pt-4 text-xs text-slate-400">
            Sin predicción del modelo para este partido
            {detail.status === "FINISHED"
              ? ": se necesitan al menos 5 partidos previos de cada equipo para calcularla sin usar datos posteriores."
              : " todavía: se calcula en el próximo ciclo del bot."}
          </div>
        )}

        {/* Visual 1X2 Bar: Model vs Market No-Vig */}
        {pred && (
          <div className="space-y-2.5 border-t border-slate-800 pt-4">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-300">
                1X2 · Modelo Dixon-Coles
                {detail.status !== "SCHEDULED" ? " (calculado antes del inicio)" : ""}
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
                    Mercado sin margen (Pinnacle si cotiza; si no, consenso)
                  </span>
                  <span className="font-mono text-slate-400 tabular-nums">
                    1: {formatPct(marketNoVigHome, 1)} | X: {formatPct(marketNoVigDraw, 1)} | 2:{" "}
                    {formatPct(marketNoVigAway, 1)}
                  </span>
                </div>
                <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-slate-950 border border-slate-800">
                  <div style={{ width: `${marketNoVigHome * 100}%` }} className="bg-cyan-500/40" />
                  <div style={{ width: `${marketNoVigDraw * 100}%` }} className="bg-slate-500/40" />
                  <div style={{ width: `${marketNoVigAway * 100}%` }} className="bg-amber-500/40" />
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
          {/* Score Matrix + Market Cards */}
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
                <h3 className="text-sm font-semibold text-slate-100">
                  Mercados del partido (modelo, Prob. Bot y mejor cuota)
                </h3>
                <p className="mb-3 mt-0.5 text-[11px] text-slate-500">
                  Prob. Bot mezcla el modelo con el mercado sin margen, igual que el radar; el EV
                  usa Prob. Bot y la mejor cuota disponible.
                </p>
                {detail.market_cards.length === 0 ? (
                  <div className="text-xs text-slate-500">Sin predicción del modelo todavía.</div>
                ) : (
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    {detail.market_cards.map((card) => {
                      const isValue = valueSelections.has(`${card.market}|${card.selection}`);
                      return (
                        <div
                          key={`${card.market}-${card.selection}`}
                          className={`rounded-lg border p-3 flex items-center justify-between gap-2 ${
                            isValue
                              ? "border-emerald-500/40 bg-emerald-500/5"
                              : "border-slate-800 bg-slate-950/80"
                          }`}
                        >
                          <div>
                            <div className="text-xs font-semibold text-slate-200">
                              {marketCardLabel(card)}
                            </div>
                            <div className="mt-0.5 text-[11px] font-mono text-slate-400 tabular-nums">
                              Modelo {formatPct(card.prob_model, 1)}
                              {card.fair_prob_market !== null && (
                                <> · Mercado {formatPct(card.fair_prob_market, 1)}</>
                              )}
                            </div>
                            <div className="text-[11px] font-mono text-slate-400 tabular-nums">
                              Prob. Bot{" "}
                              <span className="text-cyan-400">{formatPct(card.prob_bot, 1)}</span> ·
                              justa {formatOdd(card.prob_bot > 0 ? 1 / card.prob_bot : null)}
                            </div>
                          </div>
                          <div className="text-right font-mono tabular-nums">
                            {card.best_odd !== null ? (
                              <>
                                <div className="text-xs font-bold text-amber-400">
                                  {formatOdd(card.best_odd)}
                                </div>
                                <div className="text-[10px] text-slate-500">{card.best_bookmaker}</div>
                                {card.ev !== null && (
                                  <div
                                    className={`text-[10px] font-semibold ${
                                      isValue
                                        ? "text-emerald-400"
                                        : card.ev > 0
                                        ? "text-slate-300"
                                        : "text-slate-500"
                                    }`}
                                  >
                                    EV {formatSignedPct(card.ev, 1)}
                                    {isValue ? " · VALUE" : ""}
                                  </div>
                                )}
                              </>
                            ) : (
                              <span className="text-[11px] text-slate-500">Sin cuota</span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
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
                          {formatOdd(vb.bookie_odd)}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-200 tabular-nums">
                          {formatPct(vb.prob_bot, 1)} (justa {formatOdd(vb.fair_odd_bot)})
                        </td>
                        <td className="px-4 py-2.5">
                          <ValueBadge variant="ev">{formatSignedPct(vb.ev, 2)}</ValueBadge>
                        </td>
                        <td className="px-4 py-2.5">
                          {openForBets ? (
                            <button
                              type="button"
                              onClick={() => {
                                if (stillOpen()) simulateValueBet.mutate(vb);
                              }}
                              disabled={simulateValueBet.isPending}
                              className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
                            >
                              <Play className="h-3 w-3 fill-current" />
                              Simular
                            </button>
                          ) : (
                            <span className="text-xs text-slate-500">Cerrado</span>
                          )}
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
              Comparativa de cuotas, probabilidades sin margen y margen (%) por casa
              {detail.status !== "SCHEDULED" ? " · última cuota antes del inicio" : ""}
            </div>
            {detail.odds_comparison.length === 0 ? (
              <div className="p-6 text-sm text-slate-400">
                No hay cuotas registradas para este partido.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5">Casa</th>
                      <th className="px-4 py-2.5">Mercado</th>
                      <th className="px-4 py-2.5">Cuotas</th>
                      <th className="px-4 py-2.5">Prob. sin margen</th>
                      <th className="px-4 py-2.5">Margen %</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {detail.odds_comparison.map((row, idx) => (
                      <tr key={`${row.bookmaker}-${row.market}-${idx}`} className="hover:bg-slate-800/40">
                        <td className="px-4 py-2.5 font-semibold text-slate-200">{row.bookmaker}</td>
                        <td className="px-4 py-2.5 text-slate-300">{formatMarketLabel(row.market)}</td>
                        <td className="px-4 py-2.5 font-mono text-xs text-amber-400 tabular-nums">
                          {Object.entries(row.odds)
                            .map(([k, v]) => `${SELECTION_SHORT[k] ?? k}: ${formatOdd(v)}`)
                            .join(" · ")}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs text-cyan-400 tabular-nums">
                          {Object.keys(row.fair_probs_novig).length === 0
                            ? "—"
                            : Object.entries(row.fair_probs_novig)
                                .map(([k, v]) => `${SELECTION_SHORT[k] ?? k}: ${formatPct(v, 1)}`)
                                .join(" · ")}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs tabular-nums">
                          {Object.keys(row.fair_probs_novig).length === 0 ? (
                            <span className="text-slate-500">—</span>
                          ) : (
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
                          )}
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
          <div className="border-b border-slate-800 bg-slate-950/80 px-4 py-3">
            <div className="text-sm font-semibold text-slate-100">
              Player props proyectados (Binomial Negativa / Poisson)
            </div>
            <div className="mt-0.5 text-[11px] text-slate-500">
              Modelo = proyección con sus últimos partidos jugados
              {detail.status !== "SCHEDULED" ? " antes de este partido" : ""}. Prob. Bot la mezcla
              con el mercado sin margen cuando hay cuotas de más y menos; el EV usa Prob. Bot, como
              el radar. Solo los picks del radar llevan VALUE. Esta tabla muestra la línea de
              «Más de»
              {underPropPicks > 0
                ? `; los ${underPropPicks} pick${underPropPicks === 1 ? "" : "s"} de «Menos de» están en la lista de value bets de «Mercados de Partido».`
                : "."}
            </div>
          </div>
          {detail.player_props.length === 0 ? (
            <div className="p-8 text-center text-sm text-slate-400">
              No hay proyecciones de player props para este partido (ningún jugador con minutos esta
              temporada ni cuotas de props).
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                  <tr>
                    <th className="px-4 py-3">Jugador</th>
                    <th className="px-4 py-3">Prop y línea</th>
                    <th className="px-4 py-3">Distribución</th>
                    <th className="px-4 py-3">μ / σ² ajustadas</th>
                    <th className="px-4 py-3">Modelo (justa)</th>
                    <th className="px-4 py-3">Prob. Bot</th>
                    <th className="px-4 py-3">Mejor casa</th>
                    <th className="px-4 py-3">EV %</th>
                    <th className="px-4 py-3">Acciones</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {detail.player_props.map((prop) => {
                    const labLink = `/players?playerId=${prop.player_id}&metric=${prop.stat_key}&line=${prop.line}`;
                    return (
                      <tr
                        key={`${prop.player_id}-${prop.market}-${prop.line}`}
                        className="hover:bg-slate-800/40"
                      >
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Link
                              to={labLink}
                              className="font-semibold text-cyan-400 hover:text-cyan-300"
                            >
                              {prop.player_name}
                            </Link>
                            <AvailabilityBadge
                              availability={prop.availability}
                              title={prop.status_note}
                            />
                          </div>
                          <div className="text-xs text-slate-400">
                            {prop.team_name} · {formatPosition(prop.position)} · {prop.model_matches}{" "}
                            partidos
                            {prop.expected_minutes !== null
                              ? ` · ~${Math.round(prop.expected_minutes)} min`
                              : ""}
                          </div>
                        </td>
                        <td className="px-4 py-3 font-mono text-xs tabular-nums">
                          <div className="text-slate-200 font-semibold">
                            {formatMarketLabel(prop.market)}
                          </div>
                          <div className="text-amber-400">Más de {prop.line}</div>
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
                          <span className="text-slate-200 font-semibold">
                            {formatPct(prop.prob_over, 1)}
                          </span>{" "}
                          <span className="text-slate-400">({formatOdd(prop.fair_odd_over)})</span>
                        </td>
                        <td className="px-4 py-3 font-mono text-xs tabular-nums">
                          {prop.prob_bot_over !== null ? (
                            <span
                              className="text-cyan-400 font-semibold"
                              title={
                                prop.prob_source === "blend"
                                  ? "Modelo mezclado con el mercado sin margen"
                                  : "Sin línea de menos: solo modelo"
                              }
                            >
                              {formatPct(prop.prob_bot_over, 1)}
                            </span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-4 py-3 font-mono text-xs tabular-nums">
                          {prop.best_odd !== null ? (
                            <span className="text-amber-400 font-semibold">
                              {prop.best_bookmaker} {formatOdd(prop.best_odd)}
                            </span>
                          ) : (
                            <span className="text-slate-500">Sin cuota</span>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          {prop.ev !== null ? (
                            propPicks.has(`${prop.player_id}|${prop.market}|${prop.line}|OVER`) ? (
                              <ValueBadge variant="ev">
                                {formatSignedPct(prop.ev, 2)} · VALUE
                              </ValueBadge>
                            ) : (
                              <span
                                className={`font-mono text-xs tabular-nums ${
                                  prop.ev > 0 ? "text-slate-300" : "text-slate-500"
                                }`}
                                title="No es un pick del radar: no pasa la banda de EV o la confirmación de mercado"
                              >
                                {formatSignedPct(prop.ev, 2)}
                              </span>
                            )
                          ) : (
                            <span className="text-xs text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <Link
                              to={labLink}
                              className="rounded border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:border-cyan-500 hover:text-cyan-300"
                            >
                              Lab
                            </Link>
                            {prop.best_odd !== null && prop.prob_bot_over !== null && openForBets && (
                              <button
                                type="button"
                                onClick={() => {
                                  if (stillOpen()) simulateProp.mutate(prop);
                                }}
                                disabled={simulateProp.isPending}
                                className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
                              >
                                <Play className="h-3 w-3 fill-current" />
                                Simular
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
