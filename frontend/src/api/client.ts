import type {
  BotSettingsOut,
  BotSettingsUpdate,
  BotStatusOut,
  LeagueOut,
  MatchDetailOut,
  MatchSummaryOut,
  PaperBetCreate,
  PaperBetMetricsOut,
  PaperBetOut,
  PlayerBasicOut,
  PlayerCompareOut,
  PlayerDetailOut,
  TeamAnalyticsOut,
  TeamDetailOut,
  ValueBetListResponse,
} from "../types";

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && val !== "") {
      sp.set(key, String(val));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // Strictly relative /api/* paths — frontend NEVER calls external APIs
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail = `Error HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as { detail?: unknown };
      if (typeof errBody.detail === "string") {
        detail = errBody.detail;
      } else if (errBody.detail !== undefined) {
        detail = JSON.stringify(errBody.detail);
      }
    } catch {
      // Ignore JSON parse error on non-JSON error responses
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

// ---------------------------------------------------------------------------
// Reference & Radar Endpoints
// ---------------------------------------------------------------------------

export function fetchLeagues(): Promise<LeagueOut[]> {
  return request<LeagueOut[]>("/api/leagues");
}

export interface ValueBetsParams {
  league_id?: number;
  market_category?: string;
  market?: string;
  bookmaker?: string;
  min_ev?: number;
}

export function fetchValueBets(params: ValueBetsParams = {}): Promise<ValueBetListResponse> {
  const qs = buildQuery({
    league_id: params.league_id,
    market_category: params.market_category,
    market: params.market,
    bookmaker: params.bookmaker,
    min_ev: params.min_ev,
  });
  return request<ValueBetListResponse>(`/api/value-bets${qs}`);
}

// ---------------------------------------------------------------------------
// Matches
// ---------------------------------------------------------------------------

export interface MatchesParams {
  league_id?: number;
  status?: string;
  matchday?: number;
}

export function fetchMatches(params: MatchesParams = {}): Promise<MatchSummaryOut[]> {
  const qs = buildQuery({
    league_id: params.league_id,
    status: params.status,
    matchday: params.matchday,
  });
  return request<MatchSummaryOut[]>(`/api/matches${qs}`);
}

export function fetchMatchDetail(matchId: number): Promise<MatchDetailOut> {
  return request<MatchDetailOut>(`/api/matches/${matchId}`);
}

// ---------------------------------------------------------------------------
// Teams
// ---------------------------------------------------------------------------

export function fetchTeams(leagueId?: number): Promise<TeamAnalyticsOut[]> {
  const qs = buildQuery({ league_id: leagueId });
  return request<TeamAnalyticsOut[]>(`/api/teams${qs}`);
}

export function fetchTeamDetail(teamId: number): Promise<TeamDetailOut> {
  return request<TeamDetailOut>(`/api/teams/${teamId}`);
}

// ---------------------------------------------------------------------------
// Players & Props
// ---------------------------------------------------------------------------

export interface PlayersParams {
  league_id?: number;
  team_id?: number;
  position?: string;
  search?: string;
}

export function fetchPlayers(params: PlayersParams = {}): Promise<PlayerBasicOut[]> {
  const qs = buildQuery({
    league_id: params.league_id,
    team_id: params.team_id,
    position: params.position,
    search: params.search,
  });
  return request<PlayerBasicOut[]>(`/api/players${qs}`);
}

export function fetchPlayerDetail(
  playerId: number,
  metric: string,
  line: number,
  window: number
): Promise<PlayerDetailOut> {
  const qs = buildQuery({ metric, line, window });
  return request<PlayerDetailOut>(`/api/players/${playerId}${qs}`);
}

export function fetchPlayersCompare(
  p1: number,
  p2: number,
  metric: string,
  line: number,
  window: number
): Promise<PlayerCompareOut> {
  const qs = buildQuery({ p1, p2, metric, line, window });
  return request<PlayerCompareOut>(`/api/players/compare${qs}`);
}

// ---------------------------------------------------------------------------
// Paper Betting
// ---------------------------------------------------------------------------

export interface PaperBetsParams {
  status?: string;
  market?: string;
}

export function fetchPaperBets(params: PaperBetsParams = {}): Promise<PaperBetOut[]> {
  const qs = buildQuery({
    status: params.status,
    market: params.market,
  });
  return request<PaperBetOut[]>(`/api/paper-bets${qs}`);
}

export function fetchPaperBetMetrics(): Promise<PaperBetMetricsOut> {
  return request<PaperBetMetricsOut>("/api/paper-bets/metrics");
}

export function createPaperBet(payload: PaperBetCreate): Promise<PaperBetOut> {
  return request<PaperBetOut>("/api/paper-bets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deletePaperBet(id: number): Promise<void> {
  return request<void>(`/api/paper-bets/${id}`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Bot Control & Quotas
// ---------------------------------------------------------------------------

export function fetchBotStatus(): Promise<BotStatusOut> {
  return request<BotStatusOut>("/api/bot/status");
}

export function runBotNow(): Promise<BotStatusOut> {
  return request<BotStatusOut>("/api/bot/run-now", {
    method: "POST",
  });
}

export function fetchBotSettings(): Promise<BotSettingsOut> {
  return request<BotSettingsOut>("/api/bot/settings");
}

export function updateBotSettings(payload: BotSettingsUpdate): Promise<BotSettingsOut> {
  return request<BotSettingsOut>("/api/bot/settings", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function resetMockData(): Promise<BotStatusOut> {
  return request<BotStatusOut>("/api/bot/reset-mock", {
    method: "POST",
  });
}
