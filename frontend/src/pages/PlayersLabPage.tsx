import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeftRight,
  CalendarClock,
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
import { AvailabilityBadge } from "../components/common/AvailabilityBadge";
import { ValueBadge } from "../components/common/ValueBadge";
import type { HitRateBucketOut, PlayerBasicOut, PlayerDetailOut } from "../types";
import { formatKickoff, formatOdd, formatPct, formatPosition } from "../utils/format";

const METRIC_OPTIONS = [
  { value: "shots", label: "Tiros" },
  { value: "shots_on_target", label: "Tiros a puerta" },
  { value: "goals", label: "Goles" },
  { value: "assists", label: "Asistencias" },
  { value: "yellow_cards", label: "Tarjetas (amarilla o roja)" },
];

const LINE_OPTIONS = [0.5, 1.5, 2.5, 3.5];
const WINDOW_OPTIONS = [5, 10, 20];
const POSITION_OPTIONS = [
  { value: "", label: "Todas" },
  { value: "GK", label: "Porteros" },
  { value: "DEF", label: "Defensas" },
  { value: "MID", label: "Centrocampistas" },
  { value: "FWD", label: "Delanteros" },
];

/** Prop lines are always x.5 (no push): 0.5 … 9.5. Anything else in the URL is ignored. */
function parseLine(raw: string | null): number | null {
  if (raw === null) return null;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0.5 || value > 9.5) return null;
  return Math.abs(value - Math.floor(value) - 0.5) < 1e-9 ? value : null;
}

function formatBucket(b: HitRateBucketOut): string {
  if (b.total === 0) return "—";
  return `${b.hits}/${b.total} (${(b.rate * 100).toFixed(0)}%)`;
}

function formatMinutes(minutes: number): string {
  return new Intl.NumberFormat("es-ES").format(minutes);
}

/** Preferred default: a forward who plays, else any outfield player who has played. */
function defaultPlayer(players: PlayerBasicOut[]): PlayerBasicOut | undefined {
  return (
    players.find((p) => p.apps > 0 && p.position === "FWD") ??
    players.find((p) => p.apps > 0 && p.position !== "GK") ??
    players[0]
  );
}

function DistributionBadge({ dist }: { dist: string }) {
  const isNegBin = dist.toLowerCase().includes("neg");
  return (
    <ValueBadge variant="model">
      {isNegBin ? "Binomial Negativa (σ² > 1.05μ)" : "Poisson Discreta"}
    </ValueBadge>
  );
}

function playerSubtitle(player: PlayerDetailOut): string {
  const parts = [player.team_name, player.league_name, formatPosition(player.position)];
  if (player.age > 0) parts.push(`${player.age} años`);
  if (player.nationality) parts.push(player.nationality);
  return parts.join(" · ");
}

function NextMatchLine({ player }: { player: PlayerDetailOut }) {
  if (!player.next_match) {
    return (
      <div className="text-xs text-slate-500">
        Sin próximo partido programado: la proyección no lleva ajuste de rival ni de campo.
      </div>
    );
  }
  const nm = player.next_match;
  return (
    <div className="inline-flex items-center gap-1.5 text-xs text-slate-300">
      <CalendarClock className="h-3.5 w-3.5 text-cyan-400" />
      Próximo partido:{" "}
      <Link to={`/matches/${nm.match_id}`} className="font-semibold text-cyan-300 hover:underline">
        {nm.is_home ? "vs" : "en"} {nm.opponent_name} ({nm.is_home ? "local" : "visitante"})
      </Link>
      <span className="text-slate-500">· {formatKickoff(nm.kickoff_utc)}</span>
    </div>
  );
}

/** Uses backend-provided `is_priceable` flag (fallback for cached payloads). */
function isPriced(player: PlayerDetailOut): boolean {
  if (typeof player.is_priceable === "boolean") {
    return player.is_priceable;
  }
  return (
    player.in_squad &&
    player.availability !== "injured" &&
    player.availability !== "suspended"
  );
}

function SeasonLine({ player }: { player: PlayerDetailOut }) {
  const s = player.season;
  const cards = s.yellow_cards + s.red_cards;
  return (
    <div className="text-xs font-mono tabular-nums text-slate-400">
      Temporada: <span className="text-slate-200">{s.apps}</span> de {s.team_matches} partidos ·{" "}
      <span className="text-slate-200">{formatMinutes(s.minutes)}</span> min ·{" "}
      <span className="text-slate-200">{s.goals}</span> goles ·{" "}
      <span className="text-slate-200">{s.assists}</span> asist. ·{" "}
      <span className="text-slate-200">{s.shots}</span> tiros ({s.shots_on_target} a puerta) ·{" "}
      <span className="text-slate-200">{cards}</span> tarjetas
      {s.red_cards > 0 ? ` (${s.red_cards} roja${s.red_cards > 1 ? "s" : ""})` : ""}
    </div>
  );
}

function PlayerHeader({ player }: { player: PlayerDetailOut }) {
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        {player.jersey !== null && (
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-xs font-bold text-slate-300">
            #{player.jersey}
          </span>
        )}
        <h2 className="text-lg font-bold text-slate-100">{player.name}</h2>
        <AvailabilityBadge
          availability={player.availability}
          inSquad={player.in_squad}
          title={player.status_note}
        />
      </div>
      <div className="text-xs text-slate-400">{playerSubtitle(player)}</div>
      {player.status_note && player.availability !== "available" && (
        <div className="flex items-start gap-1.5 text-xs text-amber-300">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{player.status_note}</span>
        </div>
      )}
      <SeasonLine player={player} />
      <NextMatchLine player={player} />
    </div>
  );
}

/** Shown instead of the model for a player without a single league minute this season. */
function NoMinutesPanel({ player }: { player: PlayerDetailOut }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
      <PlayerHeader player={player} />
      <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 space-y-1.5">
        <div className="flex items-center gap-2 text-sm font-semibold text-amber-200">
          <AlertTriangle className="h-4 w-4" />
          No ha jugado ningún partido de liga esta temporada
        </div>
        {player.status_note && player.availability === "available" && (
          <p className="text-sm text-amber-100/90">{player.status_note}</p>
        )}
        <p className="text-xs text-amber-100/70">
          Sin minutos no hay serie, ni hit rates, ni probabilidades: el bot no inventa estadísticas
          y no busca value bets de props para él hasta que juegue.
        </p>
      </div>
    </div>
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
  const noMinutes = player.season.apps === 0;
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`text-base font-bold ${
                accent === "cyan" ? "text-cyan-400" : "text-amber-400"
              }`}
            >
              {player.name}
            </span>
            <AvailabilityBadge
              availability={player.availability}
              inSquad={player.in_squad}
              title={player.status_note}
            />
          </div>
          <div className="text-xs text-slate-400">
            {player.team_name} · {formatPosition(player.position)}
            {player.age > 0 ? ` · ${player.age} años` : ""} · {player.season.apps} PJ
          </div>
        </div>
        {!noMinutes && <DistributionBadge dist={m.distribution_used} />}
      </div>

      {noMinutes ? (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
          Sin partidos jugados esta temporada
          {player.status_note ? `: ${player.status_note}` : "."}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 text-xs font-mono tabular-nums">
            <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
              <div className="text-slate-400">Más de {m.line}</div>
              <div className="mt-1 text-lg font-bold text-emerald-400">
                {formatPct(m.prob_over, 1)}
              </div>
              <div className="text-slate-500">Cuota justa {formatOdd(m.fair_odd_over)}</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
              <div className="text-slate-400">Menos de {m.line}</div>
              <div className="mt-1 text-lg font-bold text-slate-200">
                {formatPct(m.prob_under, 1)}
              </div>
              <div className="text-slate-500">Cuota justa {formatOdd(m.fair_odd_under)}</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
              <div className="text-slate-400">Media (muestral / ajustada)</div>
              <div className="mt-1 text-sm font-semibold text-slate-100">
                {m.sample_mean.toFixed(2)} / {m.mean_adj.toFixed(2)}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5">
              <div className="text-slate-400">Varianza (muestral / ajustada)</div>
              <div className="mt-1 text-sm font-semibold text-slate-100">
                {m.sample_variance.toFixed(2)} / {m.variance_adj.toFixed(2)}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2 text-center text-xs font-mono tabular-nums">
            <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
              <div className="text-[10px] text-slate-500">Últimos 5</div>
              <div className="text-slate-200 font-semibold">{formatBucket(m.hit_rates.l5_all)}</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
              <div className="text-[10px] text-slate-500">Últimos 10</div>
              <div className="text-slate-200 font-semibold">{formatBucket(m.hit_rates.l10_all)}</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
              <div className="text-[10px] text-slate-500">Racha actual</div>
              <div className="text-emerald-400 font-bold">{m.hit_rates.current_streak}</div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/** Options of a P1/P2 select: the filtered list plus the chosen player if a filter hides him. */
function compareOptions(
  players: PlayerBasicOut[],
  selectedId: number | null,
  selectedName: string | undefined
): { id: number; name: string }[] {
  const options = players.map((p) => ({ id: p.id, name: p.name }));
  if (selectedId !== null && !players.some((p) => p.id === selectedId)) {
    options.unshift({ id: selectedId, name: selectedName ?? `Jugador ${selectedId}` });
  }
  return options;
}

export function PlayersLabPage() {
  const [searchParams] = useSearchParams();

  const initialPlayerId = Number(searchParams.get("playerId") ?? 0);
  const initialMetric = searchParams.get("metric") ?? "shots";
  const initialLine = parseLine(searchParams.get("line")) ?? 1.5;
  const initialWindow = Number(searchParams.get("window") ?? 10);

  const [leagueId, setLeagueId] = useState<string>("");
  const [teamId, setTeamId] = useState<string>("");
  const [position, setPosition] = useState<string>("");
  const [search, setSearch] = useState<string>("");
  // Until a filter is changed, a player who arrived by link stays selected even when the list
  // leaves him out (for instance one who has left the club).
  const [filtersTouched, setFiltersTouched] = useState<boolean>(false);

  const [selectedPlayerId, setSelectedPlayerId] = useState<number | null>(
    Number.isInteger(initialPlayerId) && initialPlayerId > 0 ? initialPlayerId : null
  );
  const [compareMode, setCompareMode] = useState<boolean>(false);
  const [comparePlayerId, setComparePlayerId] = useState<number | null>(null);

  const [metric, setMetric] = useState<string>(
    METRIC_OPTIONS.some((m) => m.value === initialMetric) ? initialMetric : "shots"
  );
  const [line, setLine] = useState<number>(initialLine);
  const [windowSize, setWindowSize] = useState<number>(
    WINDOW_OPTIONS.includes(initialWindow) ? initialWindow : 10
  );

  // A line that came from the radar (e.g. 4.5 shots) stays selectable next to the usual ones.
  const lineOptions = useMemo(
    () => Array.from(new Set([...LINE_OPTIONS, line])).sort((a, b) => a - b),
    [line]
  );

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

  const {
    data: players = [],
    isLoading: loadingPlayers,
    isError: playersFailed,
  } = useQuery({
    queryKey: ["players", leagueId, teamId, position, search],
    queryFn: () =>
      fetchPlayers({
        league_id: leagueId ? Number(leagueId) : undefined,
        team_id: teamId ? Number(teamId) : undefined,
        position: position || undefined,
        search: search.trim() || undefined,
      }),
  });

  // Pick a default player, and keep the selection inside the filtered list once the user changes
  // a filter (not in the comparator, where P1 and P2 may come from different filters on purpose).
  useEffect(() => {
    if (loadingPlayers || players.length === 0) return;
    if (compareMode && selectedPlayerId !== null) return;
    const listed = selectedPlayerId !== null && players.some((p) => p.id === selectedPlayerId);
    if (selectedPlayerId === null || (!listed && filtersTouched)) {
      const preferred = defaultPlayer(players);
      if (preferred) setSelectedPlayerId(preferred.id);
    }
  }, [players, selectedPlayerId, compareMode, loadingPlayers, filtersTouched]);

  useEffect(() => {
    if (compareMode && comparePlayerId === null && players.length > 1) {
      const alt =
        players.find((p) => p.id !== selectedPlayerId && p.apps > 0 && p.position !== "GK") ??
        players.find((p) => p.id !== selectedPlayerId);
      if (alt) setComparePlayerId(alt.id);
    }
  }, [compareMode, comparePlayerId, players, selectedPlayerId]);

  const {
    data: playerDetail,
    isLoading: loadingDetail,
    isError: detailFailed,
  } = useQuery({
    queryKey: ["player-detail", selectedPlayerId, metric, line, windowSize],
    queryFn: () => fetchPlayerDetail(selectedPlayerId as number, metric, line, windowSize),
    enabled: selectedPlayerId !== null && !compareMode,
  });

  const {
    data: compareData,
    isLoading: loadingCompare,
    isError: compareFailed,
  } = useQuery({
    queryKey: ["players-compare", selectedPlayerId, comparePlayerId, metric, line, windowSize],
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

  const p1Options = compareOptions(players, selectedPlayerId, compareData?.player1.name);
  const p2Options = compareOptions(players, comparePlayerId, compareData?.player2.name);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <Users className="h-6 w-6 text-cyan-400" />
            Laboratorio de Jugadores (Player Props)
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Modelado discreto Binomial Negativa / Poisson con los partidos de liga que cada
            jugador ha disputado esta temporada.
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
          {compareMode ? "Salir del comparador 1 vs 1" : "Comparador 1 vs 1"}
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
              onChange={(e) => {
                setSearch(e.target.value);
                setFiltersTouched(true);
              }}
              placeholder="Buscar jugador..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <select
            value={leagueId}
            onChange={(e) => {
              setLeagueId(e.target.value);
              setTeamId("");
              setFiltersTouched(true);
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
            onChange={(e) => {
              setTeamId(e.target.value);
              setFiltersTouched(true);
            }}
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
            onChange={(e) => {
              setPosition(e.target.value);
              setFiltersTouched(true);
            }}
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
            {lineOptions.map((ln) => (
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
                {ln}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 mr-1">
              Gráfico:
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
                Últimos {w}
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
            <span>Plantilla</span>
            <span className="tabular-nums text-cyan-400">{players.length}</span>
          </div>
          <div className="divide-y divide-slate-800/70 overflow-y-auto flex-1">
            {loadingPlayers ? (
              <div className="p-4 text-xs text-slate-400">Cargando jugadores...</div>
            ) : playersFailed ? (
              <div className="p-4 text-xs text-rose-300">
                Error al cargar la lista de jugadores. Revisa la conexión con el backend.
              </div>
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
                      <div className="flex items-center gap-1.5">
                        <span className="w-5 shrink-0 text-right font-mono text-[11px] tabular-nums text-slate-500">
                          {pl.jersey ?? ""}
                        </span>
                        <span className="truncate text-sm font-medium text-slate-100">
                          {pl.name}
                        </span>
                      </div>
                      <div className="ml-6 flex flex-wrap items-center gap-1.5 text-[11px] font-mono text-slate-500">
                        <span>
                          {formatPosition(pl.position)}
                          {teamId ? "" : ` · ${pl.team_short_name ?? pl.team_name ?? ""}`}
                          {` · ${pl.apps} PJ`}
                          {pl.apps > 0 ? ` · ${formatMinutes(pl.minutes)}'` : ""}
                        </span>
                        <AvailabilityBadge
                          availability={pl.availability}
                          inSquad={pl.in_squad}
                          title={pl.status_note}
                        />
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
                    Comparador 1 vs 1 · {metricLabel} (línea {line})
                  </h2>
                  <p className="text-xs text-slate-400">
                    Elige el jugador 1 y el jugador 2 aquí o en la lista (puedes cambiar los
                    filtros entre uno y otro).
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={selectedPlayerId ?? ""}
                    onChange={(e) => setSelectedPlayerId(Number(e.target.value))}
                    className="rounded-lg border border-cyan-500/40 bg-slate-950 px-2.5 py-1.5 text-xs text-cyan-300"
                  >
                    {p1Options.map((p) => (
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
                    {p2Options.map((p) => (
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
              ) : compareFailed ? (
                <div className="p-6 text-center text-sm text-rose-400">
                  No se pudo cargar la comparación. Revisa que el backend esté en marcha y vuelve a
                  intentarlo.
                </div>
              ) : compareData ? (
                <div className="space-y-6">
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <CompareColumn player={compareData.player1} accent="cyan" />
                    <CompareColumn player={compareData.player2} accent="amber" />
                  </div>
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    {[
                      { player: compareData.player1, color: "text-cyan-400" },
                      { player: compareData.player2, color: "text-amber-400" },
                    ].map(({ player, color }) => (
                      <div
                        key={player.id}
                        className="rounded-xl border border-slate-800 bg-slate-950/60 p-4"
                      >
                        <div className={`text-xs font-semibold ${color} mb-2`}>
                          {player.name} · últimos {player.match_logs.length} partidos jugados
                        </div>
                        <PlayerPropBarChart
                          logs={player.match_logs}
                          line={line}
                          metricLabel={metricLabel}
                        />
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="p-6 text-center text-sm text-slate-400">
                  Selecciona ambos jugadores para ver el duelo estadístico.
                </div>
              )}
            </div>
          ) : loadingDetail ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
              Calculando modelo discreto del jugador...
            </div>
          ) : detailFailed || (playersFailed && !playerDetail) ? (
            <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-10 text-center text-sm text-rose-300">
              No se pudo cargar el jugador. Revisa que el backend esté en marcha y vuelve a
              intentarlo.
            </div>
          ) : !playerDetail ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
              Selecciona un jugador en la lista lateral.
            </div>
          ) : playerDetail.season.apps === 0 ? (
            <NoMinutesPanel player={playerDetail} />
          ) : (
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
              {/* Bar Chart Panel */}
              <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <PlayerHeader player={playerDetail} />
                  <DistributionBadge dist={playerDetail.model.distribution_used} />
                </div>

                <div className="text-xs font-mono text-slate-400 flex flex-wrap items-center justify-between gap-2 border-y border-slate-800 py-2">
                  <span>
                    Últimos {playerDetail.match_logs.length} partidos jugados · {metricLabel}{" "}
                    (línea <span className="text-amber-400 font-bold">{playerDetail.line}</span>)
                  </span>
                  <span className="text-emerald-400">Verde = supera · Rojo = no supera</span>
                </div>

                <PlayerPropBarChart
                  logs={playerDetail.match_logs}
                  line={playerDetail.line}
                  metricLabel={metricLabel}
                />
                {playerDetail.match_logs.length < windowSize && (
                  <p className="text-[11px] text-slate-500">
                    {playerDetail.season.apps < playerDetail.season.team_matches
                      ? `Solo ha jugado ${playerDetail.season.apps} de los ${playerDetail.season.team_matches} partidos de liga de su equipo.`
                      : `Ha jugado todos los partidos de liga de su equipo (${playerDetail.season.team_matches}).`}
                  </p>
                )}
              </div>

              {/* Side Quantitative Panel */}
              <div className="xl:col-span-5 space-y-4">
                {/* Probabilities & Fair Odds */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
                      <Sparkles className="h-4 w-4 text-cyan-400" />
                      Modelo del bot
                    </h3>
                    <span
                      className="inline-flex items-center gap-1 text-xs font-mono text-amber-400 tabular-nums"
                      title="Partidos seguidos, del más reciente hacia atrás, por encima de la línea"
                    >
                      <Flame className="h-3.5 w-3.5" />
                      Racha actual: {playerDetail.model.hit_rates.current_streak}
                    </span>
                  </div>
                  <p className="text-[11px] leading-relaxed text-slate-500">
                    Proyección con sus últimos {playerDetail.model.model_matches} partidos jugados
                    {playerDetail.model.expected_minutes !== null
                      ? `, ~${Math.round(playerDetail.model.expected_minutes)} min por partido`
                      : ""}
                    {playerDetail.next_match
                      ? `, ajustada al rival y al campo del próximo partido (${
                          playerDetail.next_match.is_home ? "vs" : "en"
                        } ${playerDetail.next_match.opponent_short_name || playerDetail.next_match.opponent_name}).`
                      : "."}{" "}
                    {isPriced(playerDetail)
                      ? "Es la misma proyección que usa el radar EV+."
                      : "Solo orientativa: el bot no cotiza a jugadores lesionados, sancionados o fuera de la plantilla, así que no saldrá en el radar EV+."}
                  </p>

                  <div className="grid grid-cols-2 gap-3 font-mono tabular-nums">
                    <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
                      <div className="text-[11px] text-emerald-300 uppercase">
                        Más de {playerDetail.line}
                      </div>
                      <div className="mt-1 text-2xl font-bold text-emerald-400">
                        {formatPct(playerDetail.model.prob_over, 1)}
                      </div>
                      <div className="text-xs text-slate-300">
                        Cuota justa {formatOdd(playerDetail.model.fair_odd_over)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-700 bg-slate-950/90 p-3">
                      <div className="text-[11px] text-slate-400 uppercase">
                        Menos de {playerDetail.line}
                      </div>
                      <div className="mt-1 text-2xl font-bold text-slate-200">
                        {formatPct(playerDetail.model.prob_under, 1)}
                      </div>
                      <div className="text-xs text-slate-400">
                        Cuota justa {formatOdd(playerDetail.model.fair_odd_under)}
                      </div>
                    </div>
                  </div>

                  {/* Mean & Variance */}
                  <div className="grid grid-cols-2 gap-2 text-xs font-mono tabular-nums">
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Media muestral</div>
                      <div className="text-slate-100 font-semibold">
                        {playerDetail.model.sample_mean.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Varianza muestral</div>
                      <div className="text-slate-100 font-semibold">
                        {playerDetail.model.sample_variance.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Media ajustada (μ)</div>
                      <div className="text-cyan-400 font-semibold">
                        {playerDetail.model.mean_adj.toFixed(3)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                      <div className="text-slate-500">Varianza ajustada (σ²)</div>
                      <div className="text-cyan-400 font-semibold">
                        {playerDetail.model.variance_adj.toFixed(3)}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Hit Rates Matrix */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5">
                  <h3 className="text-sm font-semibold text-slate-100">
                    Hit rate real (total / local / visitante)
                  </h3>
                  <p className="mb-3 text-[11px] text-slate-500">
                    Partidos por encima de la línea {playerDetail.line} dentro de sus últimos{" "}
                    {playerDetail.model.model_matches} partidos jugados.
                  </p>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs font-mono tabular-nums">
                      <thead className="border-b border-slate-800 text-slate-400">
                        <tr>
                          <th className="py-1.5">Partidos</th>
                          <th className="py-1.5">Últ. 5</th>
                          <th className="py-1.5">Últ. 10</th>
                          <th className="py-1.5">Últ. 20</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        <tr>
                          <td className="py-2 font-sans font-semibold text-slate-200">Todos</td>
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
