import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { CalendarDays, ChevronRight, Sparkles } from "lucide-react";
import { fetchLeagues, fetchMatches } from "../api/client";
import { ValueBadge } from "../components/common/ValueBadge";
import type { MatchSummaryOut } from "../types";
import {
  formatKickoff,
  formatOdd,
  formatPct,
  formatSignedPct,
  formatStatus,
  parseApiDate,
} from "../utils/format";

type Tab = "UPCOMING" | "FINISHED" | "POSTPONED";

const TAB_LABELS: Record<Tab, string> = {
  UPCOMING: "Próximos y en juego",
  FINISHED: "Finalizados",
  POSTPONED: "Aplazados o suspendidos",
};

/** Postponed, abandoned or cancelled fixtures have no date to wait for: they get their own tab. */
function tabOf(m: MatchSummaryOut): Tab {
  if (m.status === "FINISHED") return "FINISHED";
  if (m.status === "SCHEDULED" || m.status === "LIVE") return "UPCOMING";
  return "POSTPONED";
}

interface MatchdayGroup {
  key: string;
  title: string;
  range: string;
  matches: MatchSummaryOut[];
}

function kickoffMs(m: MatchSummaryOut): number {
  return parseApiDate(m.kickoff_utc)?.getTime() ?? 0;
}

function dayRange(matches: MatchSummaryOut[]): string {
  const times = matches.map(kickoffMs).filter((t) => t > 0);
  if (times.length === 0) return "";
  const fmt = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short" });
  const first = fmt.format(new Date(Math.min(...times)));
  const last = fmt.format(new Date(Math.max(...times)));
  return first === last ? first : `${first} – ${last}`;
}

export function MatchesPage() {
  const navigate = useNavigate();
  const [leagueId, setLeagueId] = useState<string>("");
  const [tab, setTab] = useState<Tab>("UPCOMING");

  const { data: leagues = [] } = useQuery({
    queryKey: ["leagues"],
    queryFn: fetchLeagues,
    staleTime: 60_000,
  });

  // One request for every status: matches in play or postponed must not vanish from both tabs.
  const {
    data: allMatches = [],
    isLoading,
    isError,
    error,
  } = useQuery({
    queryKey: ["matches", leagueId],
    queryFn: () =>
      fetchMatches({
        league_id: leagueId ? Number(leagueId) : undefined,
      }),
  });

  const counts = useMemo(() => {
    const out: Record<Tab, number> = { UPCOMING: 0, FINISHED: 0, POSTPONED: 0 };
    for (const m of allMatches) out[tabOf(m)] += 1;
    return out;
  }, [allMatches]);

  // The third tab only exists while there is something in it.
  const visibleTabs: Tab[] =
    counts.POSTPONED > 0 ? ["UPCOMING", "FINISHED", "POSTPONED"] : ["UPCOMING", "FINISHED"];
  const activeTab: Tab = visibleTabs.includes(tab) ? tab : "UPCOMING";

  const matches = useMemo(
    () => allMatches.filter((m) => tabOf(m) === activeTab),
    [allMatches, activeTab]
  );

  // A matchday is played over several days: group by league and matchday, not by date.
  const groups = useMemo<MatchdayGroup[]>(() => {
    const byKey = new Map<string, MatchdayGroup>();
    const sorted = [...matches].sort((a, b) =>
      activeTab === "UPCOMING" ? kickoffMs(a) - kickoffMs(b) : kickoffMs(b) - kickoffMs(a)
    );
    for (const m of sorted) {
      const key = `${m.league_id}-${m.matchday}`;
      let group = byKey.get(key);
      if (!group) {
        group = { key, title: `${m.league_name} · Jornada ${m.matchday}`, range: "", matches: [] };
        byKey.set(key, group);
      }
      group.matches.push(m);
    }
    const out = Array.from(byKey.values());
    for (const g of out) g.range = dayRange(g.matches);
    return out;
  }, [matches, activeTab]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <CalendarDays className="h-6 w-6 text-cyan-400" />
            Centro de Partidos
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Proyecciones Dixon-Coles (λ local vs λ visitante), probabilidades 1X2 y señales EV+ por
            jornada. Horas en tu zona horaria.
          </p>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/90 p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <label className="sr-only" htmlFor="matches-league">
              Liga
            </label>
            <select
              id="matches-league"
              value={leagueId}
              onChange={(e) => setLeagueId(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Todas las ligas</option>
              {leagues.map((lg) => (
                <option key={lg.id} value={lg.id}>
                  {lg.name}
                </option>
              ))}
            </select>
          </div>

          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-1">
            {visibleTabs.map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${
                  activeTab === t
                    ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/30"
                    : "text-slate-400 hover:text-slate-200 border border-transparent"
                }`}
              >
                {TAB_LABELS[t]} ({counts[t]})
              </button>
            ))}
          </div>
        </div>

        <div className="text-xs font-mono text-slate-400 tabular-nums">
          {matches.length} partidos
        </div>
      </div>

      {/* Fixtures List */}
      {isLoading ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
          Cargando calendario cuantitativo...
        </div>
      ) : isError ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-rose-400">
          Error cargando partidos: {(error as Error).message}
        </div>
      ) : groups.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-10 text-center text-sm text-slate-400">
          No hay partidos disponibles para los filtros seleccionados.
        </div>
      ) : (
        <div className="space-y-5">
          {groups.map((group) => (
            <div
              key={group.key}
              className="rounded-xl border border-slate-800 bg-slate-900/90 overflow-hidden"
            >
              <div className="flex items-center justify-between border-b border-slate-800 bg-slate-950/80 px-4 py-2.5 text-xs font-mono font-semibold uppercase tracking-wider">
                <span className="text-cyan-400">{group.title}</span>
                <span className="normal-case text-slate-500">{group.range}</span>
              </div>
              <div className="divide-y divide-slate-800/70">
                {group.matches.map((m) => (
                  <div
                    key={m.id}
                    onClick={() => navigate(`/matches/${m.id}`)}
                    className="grid grid-cols-1 gap-3 px-4 py-3.5 hover:bg-slate-800/45 cursor-pointer transition-colors md:grid-cols-12 md:items-center"
                  >
                    {/* Kickoff */}
                    <div className="md:col-span-2 text-xs font-mono text-slate-400 tabular-nums">
                      <div>{formatKickoff(m.kickoff_utc)}</div>
                      {m.status !== "SCHEDULED" && m.status !== "FINISHED" && (
                        <div
                          className={
                            m.status === "LIVE" ? "text-rose-400 font-semibold" : "text-slate-500"
                          }
                        >
                          {formatStatus(m.status)}
                        </div>
                      )}
                    </div>

                    {/* Matchup & Score */}
                    <div className="md:col-span-4 flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-semibold text-slate-100 truncate">
                          {m.home_team.name}{" "}
                          <span className="text-slate-500 font-normal">vs</span>{" "}
                          {m.away_team.name}
                        </div>
                        <div className="text-[11px] font-mono text-slate-500 tabular-nums">
                          Elo {m.home_team.elo_rating.toFixed(0)} vs{" "}
                          {m.away_team.elo_rating.toFixed(0)}
                        </div>
                      </div>
                      {m.status === "FINISHED" &&
                        m.home_goals !== null &&
                        m.away_goals !== null && (
                          <span className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-sm font-bold text-slate-100 tabular-nums">
                            {m.home_goals} - {m.away_goals}
                          </span>
                        )}
                    </div>

                    {/* Lambdas or xG */}
                    <div className="md:col-span-2 text-xs font-mono tabular-nums">
                      <div className="text-slate-400">λ modelo</div>
                      <div className="text-cyan-400 font-semibold">
                        {formatOdd(m.lambda_home)} vs {formatOdd(m.lambda_away)}
                      </div>
                      {m.home_xg !== null && m.away_xg !== null && (
                        <div className="text-[11px] text-slate-500">
                          xG {formatOdd(m.home_xg)} - {formatOdd(m.away_xg)}
                        </div>
                      )}
                    </div>

                    {/* 1X2 Probabilities */}
                    <div className="md:col-span-2">
                      <div className="grid grid-cols-3 gap-1 text-center font-mono text-xs tabular-nums">
                        <div className="rounded bg-slate-950 px-1.5 py-1 border border-slate-800">
                          <div className="text-[10px] text-slate-500">1</div>
                          <div className="text-slate-200">{formatPct(m.prob_home, 0)}</div>
                        </div>
                        <div className="rounded bg-slate-950 px-1.5 py-1 border border-slate-800">
                          <div className="text-[10px] text-slate-500">X</div>
                          <div className="text-slate-200">{formatPct(m.prob_draw, 0)}</div>
                        </div>
                        <div className="rounded bg-slate-950 px-1.5 py-1 border border-slate-800">
                          <div className="text-[10px] text-slate-500">2</div>
                          <div className="text-slate-200">{formatPct(m.prob_away, 0)}</div>
                        </div>
                      </div>
                    </div>

                    {/* EV Badge + Chevron */}
                    <div className="md:col-span-2 flex items-center justify-end gap-2">
                      {m.value_bets_count > 0 ? (
                        <ValueBadge variant="ev">
                          <Sparkles className="h-3 w-3" />
                          {m.value_bets_count} EV+
                          {m.max_ev !== null ? ` (${formatSignedPct(m.max_ev, 1)})` : ""}
                        </ValueBadge>
                      ) : (
                        <span className="text-xs font-mono text-slate-500">
                          {m.status === "SCHEDULED" ? "Sin EV+" : ""}
                        </span>
                      )}
                      <ChevronRight className="h-4 w-4 text-slate-500" />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
