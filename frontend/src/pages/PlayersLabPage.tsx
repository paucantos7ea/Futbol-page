import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowLeftRight,
  Flame,
  Search,
  Sparkles,
  Users,
} from "lucide-react";
import {
  fetchLeagues,
  fetchPlayerDetail,
  fetchPlayers,
  fetchPlayersCompare,
  fetchTeams,
} from "../api/client";
import { PlayerPropBarChart } from "../components/charts/PlayerPropBarChart";
import { ValueBadge } from "../components/common/ValueBadge";
import type { HitRateBucketOut, PlayerDetailOut } from "../types";
import { formatOdd, formatPct } from "../utils/format";

const METRIC_OPTIONS = [
  { value: "shots", label: "Tiros Totales" },
  { value: "shots_on_target", label: "Tiros a Puerta" },
  { value: "goals", label: "Goles" },
  { value: "assists", label: "Asistencias" },
  { value: "yellow_cards", label: "Tarjetas Amarillas" },
];

const LINE_OPTIONS = [0.5, 1.5, 2.5];
const WINDOW_OPTIONS = [5, 10, 20];
const POSITION_OPTIONS = [
  { value: "", label: "Todas" },
  { value: "FWD", label: "DEL (FWD)" },
  { value: "MID", label: "MED (MID)" },
  { value: "DEF", label: "DEF (DEF)" },
];

function formatBucket(b: HitRateBucketOut): string {
  if (b.total === 0) return "0/0 (—)";
  return `${b.hits}/${b.total} (${(b.rate * 100).toFixed(0)}%)`;
}

function DistributionBadge({ dist }: { dist: string }) {
  const isNegBin = dist.toLowerCase().includes("neg");
  return (
    <ValueBadge variant="model">
      {isNegBin ? "Binomial Negativa (σ² > 1.05μ)" : "Poisson Discreta"}
    </ValueBadge>
  );
}

function CompareColumn({
  player,
  accent,
}: {
  player: PlayerDetailOut;
  accent: "cyan" | "amber";
}) {
  const m = player.model;
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div
            className={`text-base font-bold ${
              accent === "cyan" ? "text-cyan-400" : "text-amber-400"
            }`}
          >
            {player.name}
          </div>
          <div className="text-xs text-slate-400">
            {player.team_name} · {player.position}{player.age > 0 ? ` · ${player.age} años` : ""}
          </div>
        </div>
        <DistributionBadge dist={m.distribution_used} />
      </div>

      <div className="grid grid-cols-2 gap-2 text-xs font-mono tabular-nums">
        <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
          <div className="text-slate-400">Prob. Over {m.line}</div>
          <div className="mt-1 text-lg font-bold text-emerald-400">
            {formatPct(m.prob_over, 1)}
          </div>
          <div className="text-slate-500">Justa @{formatOdd(m.fair_odd_over)}</div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
          <div className="text-slate-400">Prob. Under {m.line}</div>
          <div className="mt-1 text-lg font-bold text-slate-200">
            {formatPct(m.prob_under, 1)}
          </div>
          <div className="text-slate-500">Justa @{formatOdd(m.fair_odd_under)}</div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
          <div className="text-slate-400">Media (Muestral / Adj.)</div>
          <div className="mt-1 text-sm font-semibold text-slate-100">
            {m.sample_mean.toFixed(2)} / {m.mean_adj.toFixed(2)}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
          <div className="text-slate-400">Varianza (Muestral / Adj.)</div>
          <div className="mt-1 text-sm font-semibold text-slate-100">
            {m.sample_variance.toFixed(2)} / {m.variance_adj.toFixed(2)}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-2 text-center text-xs font-mono tabular-nums">
        <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
          <div className="text-[10px] text-slate-500">L5 Total</div>
          <div className="text-slate-200 font-semibold">
            {formatBucket(m.hit_rates.l5_all)}
          </div>
        </div>
        <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
          <div className="text-[10px] text-slate-500">L10 Total</div>
          <div className="text-slate-200 font-semibold">
            {formatBucket(m.hit_rates.l10_all)}
          </div>
        </div>
        <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
          <div className="text-[10px] text-slate-500">Racha</div>
          <div className="text-emerald-400 font-bold">
            {m.hit_rates.current_streak}
          </div>
        </div>
      </div>
    </div>
  );
}

export function PlayersLabPage() {
  const [searchParams] = useSearchParams();

  const initialPlayerId = Number(searchParams.get("playerId") ?? 0);
  const initialMetric = searchParams.get("metric") ?? "shots";
  const initialLine = Number(searchParams.get("line") ?? 1.5);

  const [leagueId, setLeagueId] = useState<string>("");
  const [teamId, setTeamId] = useState<string>("");
  const [position, setPosition] = useState<string>("");
  const [search, setSearch] = useState<string>("");

  const [selectedPlayerId, setSelectedPlayerId] = useState<number | null>(
    initialPlayerId > 0 ? initialPlayerId : null
  );
  const [compareMode, setCompareMode] = useState<boolean>(false);
  const [comparePlayerId, setComparePlayerId] = useState<number | null>(null);

  const [metric, setMetric] = useState<string>(
    METRIC_OPTIONS.some((m) => m.value === initialMetric) ? initialMetric : "shots"
  );
  const [line, setLine] = useState<number>(
    LINE_OPTIONS.includes(initialLine) ? initialLine : 1.5
  );
  const [windowSize, setWindowSize] = useState<number>(10);

  const { data: leagues = [] } = useQuery({
    queryKey: ["leagues"],
    queryFn: fetchLeagues,
    staleTime: 60_000,
  });

  const { data: teams = [] } = useQuery({
    queryKey: ["teams", leagueId],
    queryFn: () => fetchTeams(leagueId ? Number(leagueId) : undefined),
    staleTime: 60_000,
  });

  const { data: players = [], isLoading: loadingPlayers } = useQuery({
    queryKey: ["players", leagueId, teamId, position, search],
    queryFn: () =>
      fetchPlayers({
        league_id: leagueId ? Number(leagueId) : undefined,
        team_id: teamId ? Number(teamId) : undefined,
        position: position || undefined,
        search: search.trim() || undefined,
      }),
  });

  // Auto-select first player if none selected yet
  useEffect(() => {
    if (selectedPlayerId === null && players.length > 0) {
      setSelectedPlayerId(players[0].id);
    }
  }, [players, selectedPlayerId]);

  useEffect(() => {
    if (compareMode && comparePlayerId === null && players.length > 1) {
      const alt = players.find((p) => p.id !== selectedPlayerId);
      if (alt) setComparePlayerId(alt.id);
    }
  }, [compareMode, comparePlayerId, players, selectedPlayerId]);

  const { data: playerDetail, isLoading: loadingDetail } = useQuery({
    queryKey: ["player-detail", selectedPlayerId, metric, line, windowSize],
    queryFn: () =>
      fetchPlayerDetail(selectedPlayerId as number, metric, line, windowSize),
    enabled: selectedPlayerId !== null && !compareMode,
  });

  const { data: compareData, isLoading: loadingCompare } = useQuery({
    queryKey: [
      "players-compare",
      selectedPlayerId,
      comparePlayerId,
      metric,
      line,
      windowSize,
    ],
    queryFn: () =>
      fetchPlayersCompare(
        selectedPlayerId as number,
        comparePlayerId as number,
        metric,
        line,
        windowSize
      ),
    enabled:
      compareMode &&
      selectedPlayerId !== null &&
      comparePlayerId !== null &&
      selectedPlayerId !== comparePlayerId,
  });

  const metricLabel = useMemo(
    () => METRIC_OPTIONS.find((m) => m.value === metric)?.label ?? metric,
    [metric]
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <Users className="h-6 w-6 text-cyan-400" />
            Laboratorio de Jugadores (Player Props)
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Modelado discreto Binomial Negativa / Poisson para tiros, goles, asistencias y tarjetas.
          </p>
        </div>

        <button
          type="button"
          onClick={() => setCompareMode((prev) => !prev)}
          className={`inline-flex items-center gap-2 rounded-lg border px-3.5 py-2 text-sm font-semibold transition-colors ${
            compareMode
              ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
              : "border-slate-700 bg-slate-900 text-slate-200 hover:border-cyan-500/50"
          }`}
        >
          <ArrowLeftRight className="h-4 w-4" />
          {compareMode ? "Salir de Comparador 1 vs 1" : "Comparador 1 vs 1"}
        </button>
      </div>

      {/* Filters & Metric Controls */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4 space-y-4">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Buscar jugador..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <select
            value={leagueId}
            onChange={(e) => {
              setLeagueId(e.target.value);
              setTeamId("");
            }}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            <option value="">Todas las ligas</option>
            {leagues.map((lg) => (
              <option key={lg.id} value={lg.id}>
                {lg.name}
              </option>
            ))}
          </select>

          <select
            value={teamId}
            onChange={(e) => setTeamId(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            <option value="">Todos los equipos</option>
            {teams.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>

          <select
            value={position}
            onChange={(e) => setPosition(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            {POSITION_OPTIONS.map((p) => (
              <option key={p.value} value={p.value}>
                Posición: {p.label}
              </option>
            ))}
          </select>
        </div>

        {/* Metric, Line, Window Selectors */}
        <div className="flex flex-wrap items-center gap-4 border-t border-slate-800 pt-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 mr-1">
              Métrica:
            </span>
            {METRIC_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => setMetric(opt.value)}
                className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                  metric === opt.value
                    ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/40"
                    : "bg-slate-950 text-slate-400 border border-slate-800 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 mr-1">
              Línea:
            </span>
            {LINE_OPTIONS.map((ln) => (
              <button
                key={ln}
                type="button"
                onClick={() => setLine(ln)}
                className={`rounded-lg px-2.5 py-1.5 text-xs font-mono font-semibold tabular-nums transition-colors ${
                  line === ln
                    ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                    : "bg-slate-950 text-slate-400 border border-slate-800 hover:text-slate-200"
                }`}
              >
                +{ln}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 mr-1">
              Ventana:
            </span>
            {WINDOW_OPTIONS.map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setWindowSize(w)}
                className={`rounded-lg px-2.5 py-1.5 text-xs font-mono font-semibold tabular-nums transition-colors ${
                  windowSize === w
                    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                    : "bg-slate-950 text-slate-400 border border-slate-800 hover:text-slate-200"
                }`}
              >
                L{w}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Main Grid: Player Selector + Workbench */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Quick Player Selector List */}
        <div className="lg:col-span-3 rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden flex flex-col max-h-[680px]">
          <div className="border-b border-slate-800 bg-slate-950/80 px-4 py-2.5 text-xs font-mono font-semibold uppercase tracking-wider text-slate-400 flex justify-between">
            <span>Jugadores</span>
            <span className="tabular-nums text-cyan-400">{players.length}</span>
          </div>
          <div className="divide-y divide-slate-800/70 overflow-y-auto flex-1">
            {loadingPlayers ? (
              <div className="p-4 text-xs text-slate-400">Cargando jugadores...</div>
            ) : players.length === 0 ? (
              <div className="p-4 text-xs text-slate-400">Sin resultados.</div>
            ) : (
              players.map((pl) => {
                const isP1 = pl.id === selectedPlayerId;
                const isP2 = compareMode && pl.id === comparePlayerId;
                return (
                  <button
                    key={pl.id}
                    type="button"
                    onClick={() => {
                      if (compareMode && selectedPlayerId !== null && pl.id !== selectedPlayerId) {
                        setComparePlayerId(pl.id);
                      } else {
                        setSelectedPlayerId(pl.id);
                      }
                    }}
                    className={`w-full px-4 py-2.5 text-left transition-colors flex items-center justify-between gap-2 ${
                      isP1
                        ? "bg-cyan-500/15 border-l-2 border-cyan-400"
                        : isP2
                        ? "bg-amber-500/15 border-l-2 border-amber-400"
                        : "hover:bg-slate-800/50"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-slate-100 truncate">
                        {pl.name}
                      </div>
                      <div className="text-[11px] font-mono text-slate-500">
                        {pl.position}{pl.age > 0 ? ` · ${pl.age} años` : ""}
                      </div>
                    </div>
                    {isP1 && (
                      <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-mono font-bold text-cyan-300">
                        P1
                      </span>
                    )}
                    {isP2 && (
                      <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-mono font-bold text-amber-300">
                        P2
                      </span>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Right Workbench */}
        <div className="lg:col-span-9 space-y-6">
          {compareMode ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-slate-100">
                    Comparador 1 vs 1 · {metricLabel} (Línea +{line}, L{windowSize})
                  </h2>
                  <p className="text-xs text-slate-400">
                    Selecciona Jugador 1 y Jugador 2 abajo o desde la lista lateral.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={selectedPlayerId ?? ""}
                    onChange={(e) => setSelectedPlayerId(Number(e.target.value))}
                    className="rounded-lg border border-cyan-500/40 bg-slate-950 px-2.5 py-1.5 text-xs text-cyan-300"
                  >
                    {players.map((p) => (
                      <option key={`p1-${p.id}`} value={p.id}>
                        P1: {p.name}
                      </option>
                    ))}
                  </select>
                  <span className="text-xs text-slate-500">vs</span>
                  <select
                    value={comparePlayerId ?? ""}
                    onChange={(e) => setComparePlayerId(Number(e.target.value))}
                    className="rounded-lg border border-amber-500/40 bg-slate-950 px-2.5 py-1.5 text-xs text-amber-300"
                  >
                    {players.map((p) => (
                      <option key={`p2-${p.id}`} value={p.id}>
                        P2: {p.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {selectedPlayerId === comparePlayerId ? (
                <div className="p-6 text-center text-sm text-amber-400">
                  Elige dos jugadores diferentes para comparar sus distribuciones.
                </div>
              ) : loadingCompare ? (
                <div className="p-6 text-center text-sm text-slate-400">
                  Calculando comparación discreta...
                </div>
              ) : compareData ? (
                <div className="space-y-6">
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <CompareColumn player={compareData.player1} accent="cyan" />
                    <CompareColumn player={compareData.player2} accent="amber" />
                  </div>
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                      <div className="text-xs font-semibold text-cyan-400 mb-2">
                        {compareData.player1.name} · Últimos {windowSize}
                      </div>
                      <PlayerPropBarChart
                        logs={compareData.player1.match_logs}
                        line={line}
                        metricLabel={metricLabel}
                      />
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                      <div className="text-xs font-semibold text-amber-400 mb-2">
                        {compareData.player2.name} · Últimos {windowSize}
                      </div>
                      <PlayerPropBarChart
                        logs={compareData.player2.match_logs}
                        line={line}
                        metricLabel={metricLabel}
                      />
                    </div>
                  </div>
                </div>
              ) : (
                <div className="p-6 text-center text-sm text-slate-400">
                  Selecciona ambos jugadores para visualizar el duelo estadístico.
                </div>
              )}
            </div>
          ) : loadingDetail ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
              Calculando modelo discreto del jugador...
            </div>
          ) : !playerDetail ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
              Selecciona un jugador en la lista lateral.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
              {/* Bar Chart Panel */}
              <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-bold text-slate-100">
                      {playerDetail.name}
                    </h2>
                    <div className="text-xs text-slate-400">
                      {playerDetail.team_name} · {playerDetail.league_name} ·{" "}
                      {playerDetail.position}
                    </div>
                  </div>
                  <DistributionBadge dist={playerDetail.model.distribution_used} />
                </div>

                <div className="text-xs font-mono text-slate-400 flex items-center justify-between border-y border-slate-800 py-2">
                  <span>
                    Serie L{playerDetail.window} · {metricLabel} (Línea{" "}
                    <span className="text-amber-400 font-bold">+{playerDetail.line}</span>)
                  </span>
                  <span className="text-emerald-400">Verde = Hit · Rojo = Miss</span>
                </div>

                <PlayerPropBarChart
                  logs={playerDetail.match_logs}
                  line={playerDetail.line}
                  metricLabel={metricLabel}
                />
              </div>

              {/* Side Quantitative Panel */}
              <div className="xl:col-span-5 space-y-4">
                {/* Probabilities & Fair Odds */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
                      <Sparkles className="h-4 w-4 text-cyan-400" />
                      Modelo Discreto Bot
                    </h3>
                    <span className="inline-flex items-center gap-1 text-xs font-mono text-amber-400 tabular-nums">
                      <Flame className="h-3.5 w-3.5" />
                      Racha: {playerDetail.model.hit_rates.current_streak}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 gap-3 font-mono tabular-nums">
                    <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
                      <div className="text-[11px] text-emerald-300 uppercase">
                        Over {playerDetail.line}
                      </div>
                      <div className="mt-1 text-2xl font-bold text-emerald-400">
                        {formatPct(playerDetail.model.prob_over, 1)}
                      </div>
                      <div className="text-xs text-slate-300">
                        Cuota Justa @{formatOdd(playerDetail.model.fair_odd_over)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-700 bg-slate-950/90 p-3">
                      <div className="text-[11px] text-slate-400 uppercase">
                        Under {playerDetail.line}
                      </div>
                      <div className="mt-1 text-2xl font-bold text-slate-200">
                        {formatPct(playerDetail.model.prob_under, 1)}
                      </div>
                      <div className="text-xs text-slate-400">
                        Cuota Justa @{formatOdd(playerDetail.model.fair_odd_under)}
                      </div>
                    </div>
                  </div>

                  {/* Mean & Variance */}
                  <div className="grid grid-cols-2 gap-2 text-xs font-mono tabular-nums">
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Media Muestral</div>
                      <div className="text-slate-100 font-semibold">
                        {playerDetail.model.sample_mean.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Varianza Muestral</div>
                      <div className="text-slate-100 font-semibold">
                        {playerDetail.model.sample_variance.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Media Ajustada (μ)</div>
                      <div className="text-cyan-400 font-semibold">
                        {playerDetail.model.mean_adj.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Varianza Ajustada (σ²)</div>
                      <div className="text-cyan-400 font-semibold">
                        {playerDetail.model.variance_adj.toFixed(3)}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Hit Rates Matrix */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5">
                  <h3 className="text-sm font-semibold text-slate-100 mb-3">
                    Hit Rate Empírico (Total / Local / Visitante)
                  </h3>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs font-mono tabular-nums">
                      <thead className="border-b border-slate-800 text-slate-400">
                        <tr>
                          <th className="py-1.5">Split</th>
                          <th className="py-1.5">L5</th>
                          <th className="py-1.5">L10</th>
                          <th className="py-1.5">L20</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        <tr>
                          <td className="py-2 font-sans font-semibold text-slate-200">Total</td>
                          <td className="py-2 text-emerald-400">
                            {formatBucket(playerDetail.model.hit_rates.l5_all)}
                          </td>
                          <td className="py-2 text-emerald-400">
                            {formatBucket(playerDetail.model.hit_rates.l10_all)}
                          </td>
                          <td className="py-2 text-emerald-400">
                            {formatBucket(playerDetail.model.hit_rates.l20_all)}
                          </td>
                        </tr>
                        <tr>
                          <td className="py-2 font-sans font-semibold text-cyan-400">Local</td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l5_home)}
                          </td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l10_home)}
                          </td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l20_home)}
                          </td>
                        </tr>
                        <tr>
                          <td className="py-2 font-sans font-semibold text-amber-400">
                            Visitante
                          </td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l5_away)}
                          </td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l10_away)}
                          </td>
                          <td className="py-2 text-slate-200">
                            {formatBucket(playerDetail.model.hit_rates.l20_away)}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
