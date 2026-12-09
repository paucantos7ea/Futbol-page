// Exact 1:1 TypeScript definitions matching backend/schemas.py

export interface LeagueOut {
  id: number;
  external_id: string | null;
  name: string;
  country: string;
  season: string;
  avg_home_goals: number;
  avg_away_goals: number;
  dixon_coles_rho: number;
  updated_at: string;
}

export interface TeamBasicOut {
  id: number;
  external_id: string | null;
  league_id: number;
  name: string;
  short_name: string;
  crest_url: string | null;
  elo_rating: number;
}

export type PlayerAvailability = "available" | "injured" | "doubtful" | "suspended";

export interface PlayerBasicOut {
  id: number;
  external_id: string | null;
  team_id: number;
  name: string;
  position: string;
  /** 0 = unknown */
  age: number;
  photo_url: string | null;
  jersey: number | null;
  nationality: string | null;
  birth_date: string | null;
  availability: PlayerAvailability | string;
  status_note: string | null;
  in_squad: boolean;
  is_priceable?: boolean;
  team_name: string | null;
  team_short_name: string | null;
  /** League matches played this season (minutes > 0) and minutes. */
  apps: number;
  minutes: number;
}

export interface ValueBetOut {
  id: number;
  match_id: number;
  league_id: number;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_utc: string;
  player_id: number | null;
  player_name: string | null;
  is_player_prop: boolean;
  market: string;
  selection: string;
  line: number | null;
  bookmaker: string;
  bookie_odd: number;
  prob_bot: number;
  fair_odd_bot: number;
  fair_prob_market_novig: number | null;
  ev: number;
  edge_vs_bookie: number;
  edge_vs_market: number | null;
  kelly_full: number;
  suggested_virtual_stake: number;
  confidence_score: number;
  created_at: string;
}

export interface ValueBetListResponse {
  items: ValueBetOut[];
  total: number;
  avg_ev: number;
  max_edge: number;
  last_run_at: string | null;
  bookmakers: string[];
}

export interface ModelPredictionOut {
  id: number;
  match_id: number;
  model_version: string;
  lambda_home: number;
  lambda_away: number;
  rho_used: number;
  prob_home: number;
  prob_draw: number;
  prob_away: number;
  prob_over_15: number;
  prob_over_25: number;
  prob_under_25: number;
  prob_over_35: number;
  prob_btts_yes: number;
  prob_btts_no: number;
  score_matrix_json: string;
  score_matrix: number[][] | null;
  calculated_at: string;
}

export interface MatchSummaryOut {
  id: number;
  league_id: number;
  league_name: string;
  matchday: number;
  kickoff_utc: string;
  status: string;
  home_team: TeamBasicOut;
  away_team: TeamBasicOut;
  home_goals: number | null;
  away_goals: number | null;
  home_xg: number | null;
  away_xg: number | null;
  lambda_home: number | null;
  lambda_away: number | null;
  prob_home: number | null;
  prob_draw: number | null;
  prob_away: number | null;
  value_bets_count: number;
  max_ev: number | null;
}

export interface BookmakerOddsComparison {
  bookmaker: string;
  market: string;
  line: number | null;
  odds: Record<string, number>;
  fair_probs_novig: Record<string, number>;
  vig_pct: number;
}

export interface MatchPlayerPropProjection {
  player_id: number;
  player_name: string;
  team_id: number;
  team_name: string;
  position: string;
  stat_key: string;
  market: string;
  line: number;
  distribution_used: string;
  mean_adj: number;
  variance_adj: number;
  prob_over: number;
  fair_odd_over: number | null;
  prob_under: number;
  fair_odd_under: number | null;
  best_bookmaker: string | null;
  best_odd: number | null;
  /** EV of the best OVER price using Prob. Bot (same blend as the radar). */
  ev: number | null;
  prob_bot_over: number | null;
  prob_source: "model" | "blend" | string;
  availability: PlayerAvailability | string;
  status_note: string | null;
  expected_minutes: number | null;
  model_matches: number;
}

/** A match-market selection priced like the radar (model, market reference, Prob. Bot). */
export interface MatchMarketCardOut {
  market: string;
  selection: string;
  line: number | null;
  prob_model: number;
  fair_odd_model: number | null;
  fair_prob_market: number | null;
  prob_bot: number;
  best_odd: number | null;
  best_bookmaker: string | null;
  ev: number | null;
}

export interface MatchDetailOut {
  id: number;
  external_id: string | null;
  league_id: number;
  matchday: number;
  kickoff_utc: string;
  status: string;
  home_goals: number | null;
  away_goals: number | null;
  home_xg: number | null;
  away_xg: number | null;
  home_shots: number | null;
  away_shots: number | null;
  home_shots_on_target: number | null;
  away_shots_on_target: number | null;
  home_corners: number | null;
  away_corners: number | null;
  home_yellow_cards: number | null;
  away_yellow_cards: number | null;
  league: LeagueOut;
  home_team: TeamBasicOut;
  away_team: TeamBasicOut;
  prediction: ModelPredictionOut | null;
  market_novig_1x2: Record<string, number> | null;
  derived_markets: Record<string, unknown>;
  market_cards: MatchMarketCardOut[];
  odds_comparison: BookmakerOddsComparison[];
  value_bets: ValueBetOut[];
  player_props: MatchPlayerPropProjection[];
}

export interface TeamAnalyticsOut {
  id: number;
  league_id: number;
  league_name: string;
  name: string;
  short_name: string;
  crest_url: string | null;
  elo_rating: number;
  played: number;
  wins: number;
  draws: number;
  losses: number;
  points: number;
  gf_home: number;
  ga_home: number;
  gf_away: number;
  ga_away: number;
  smoothed_attack_home: number;
  smoothed_defense_home: number;
  smoothed_attack_away: number;
  smoothed_defense_away: number;
  over_25_pct: number;
  btts_pct: number;
  avg_corners: number | null;
  avg_yellow_cards: number | null;
  /** Position in its league table. */
  rank: number;
}

export interface TeamDetailOut extends TeamAnalyticsOut {
  /** Finished matches, most recent first. */
  recent_matches: MatchSummaryOut[];
  /** Fixtures not played yet, soonest first. */
  upcoming_matches: MatchSummaryOut[];
}

export interface PlayerPropMatchLog {
  match_id: number;
  kickoff_utc: string;
  opponent_name: string;
  opponent_short_name: string;
  is_home: boolean;
  minutes_played: number;
  value: number;
  team_goals: number | null;
  opponent_goals: number | null;
}

export interface HitRateBucketOut {
  hits: number;
  total: number;
  rate: number;
}

export interface PlayerHitRatesOut {
  l5_all: HitRateBucketOut;
  l10_all: HitRateBucketOut;
  l20_all: HitRateBucketOut;
  l5_home: HitRateBucketOut;
  l10_home: HitRateBucketOut;
  l20_home: HitRateBucketOut;
  l5_away: HitRateBucketOut;
  l10_away: HitRateBucketOut;
  l20_away: HitRateBucketOut;
  current_streak: number;
}

export interface PlayerModelOut {
  stat_key: string;
  line: number;
  sample_size: number;
  sample_mean: number;
  sample_variance: number;
  mean_adj: number;
  variance_adj: number;
  distribution_used: string;
  prob_over: number;
  /** null when the probability is 0 (no fair price). */
  fair_odd_over: number | null;
  prob_under: number;
  fair_odd_under: number | null;
  hit_rates: PlayerHitRatesOut;
  /** Matches the projection uses (the last 20 played, like the radar). */
  model_matches: number;
  expected_minutes: number | null;
}

export interface PlayerSeasonTotalsOut {
  apps: number;
  minutes: number;
  goals: number;
  assists: number;
  shots: number;
  shots_on_target: number;
  yellow_cards: number;
  red_cards: number;
  team_matches: number;
}

export interface PlayerNextMatchOut {
  match_id: number;
  kickoff_utc: string;
  opponent_name: string;
  opponent_short_name: string;
  is_home: boolean;
}

export interface PlayerDetailOut {
  id: number;
  name: string;
  position: string;
  age: number;
  photo_url: string | null;
  jersey: number | null;
  nationality: string | null;
  availability: PlayerAvailability | string;
  status_note: string | null;
  in_squad: boolean;
  is_priceable?: boolean;
  team_id: number;
  team_name: string;
  team_short_name: string;
  league_id: number;
  league_name: string;
  metric: string;
  line: number;
  window: number;
  match_logs: PlayerPropMatchLog[];
  model: PlayerModelOut;
  season: PlayerSeasonTotalsOut;
  next_match: PlayerNextMatchOut | null;
}

export interface PlayerCompareOut {
  player1: PlayerDetailOut;
  player2: PlayerDetailOut;
}

export interface PaperBetCreate {
  value_bet_id?: number | null;
  match_id: number;
  player_id?: number | null;
  market: string;
  selection: string;
  line?: number | null;
  bookmaker: string;
  odd_taken: number;
  prob_bot: number;
  stake_units?: number | null;
}

export interface PaperBetOut {
  id: number;
  value_bet_id: number | null;
  match_id: number;
  match_label: string;
  league_name: string;
  player_id: number | null;
  player_name: string | null;
  market: string;
  selection: string;
  line: number | null;
  bookmaker: string;
  odd_taken: number;
  closing_odd: number | null;
  /** Closing line value in percent: (odd_taken / closing_odd − 1) × 100. */
  clv: number | null;
  prob_bot: number;
  stake_units: number;
  status: string;
  profit_units: number;
  is_auto_bot: boolean;
  placed_at: string;
  settled_at: string | null;
}

export interface EquityPointOut {
  index: number;
  timestamp: string;
  bet_id: number;
  match_label: string;
  profit_units: number;
  bankroll: number;
}

export interface MarketPerformanceOut {
  category: string;
  bets_count: number;
  wins: number;
  staked: number;
  profit: number;
  roi_pct: number;
  hit_rate_pct: number;
}

export interface PaperBetMetricsOut {
  initial_bankroll: number;
  current_bankroll: number;
  net_profit_units: number;
  net_profit_pct: number;
  total_bets: number;
  settled_bets: number;
  pending_bets: number;
  wins: number;
  losses: number;
  voids: number;
  total_staked: number;
  roi_yield_pct: number;
  hit_rate_pct: number;
  avg_winning_odd: number;
  max_drawdown_pct: number;
  avg_clv_pct: number | null;
  brier_score_1x2: number | null;
  brier_score_binary: number | null;
  log_loss: number | null;
  equity_curve: EquityPointOut[];
  market_breakdown: MarketPerformanceOut[];
}

export interface BotSettingsOut {
  data_mode: "mock" | "live";
  dixon_coles_rho: number;
  bayesian_prior_n0: number;
  kelly_fraction: number;
  max_stake_pct: number;
  min_ev_threshold: number;
  max_ev_cap: number;
  model_weight: number;
  require_market_edge: boolean;
  virtual_bankroll_initial: number;
  auto_paper_bet_enabled: boolean;
}

export interface BotSettingsUpdate {
  dixon_coles_rho?: number | null;
  bayesian_prior_n0?: number | null;
  kelly_fraction?: number | null;
  max_stake_pct?: number | null;
  min_ev_threshold?: number | null;
  max_ev_cap?: number | null;
  model_weight?: number | null;
  require_market_edge?: boolean | null;
  virtual_bankroll_initial?: number | null;
  auto_paper_bet_enabled?: boolean | null;
}

export interface ApiQuotaOut {
  provider: string;
  used: number;
  limit: number;
  period: string;
  remaining: number;
  blocked: boolean;
}

export interface LiveStatsSyncOut {
  provider: string;
  leagues: number;
  teams_created: number;
  matches_created: number;
  matches_updated: number;
  match_details_fetched: number;
  player_stats_rows: number;
  pending_match_details: number;
  rosters_synced: number;
  requests: number;
  errors: string[];
  notes: string[];
}

export interface LiveOddsSyncOut {
  snapshots_inserted: number;
  events_matched: number;
  events_unmatched: string[];
  prop_events_fetched: number;
  prop_snapshots_inserted: number;
  credits_spent: number;
  remaining_reported: number | null;
  errors: string[];
  notes: string[];
}

export interface LiveSyncOut {
  started_at: string;
  finished_at: string;
  season: string;
  stats: LiveStatsSyncOut;
  odds: LiveOddsSyncOut;
}

export interface MockDatasetOut {
  version: string;
  season: string;
  squads_as_of: string;
  source: string;
  seeded_at: string | null;
  /** Copy of data that was not the demo's, saved before the demo was rebuilt. */
  backup_path: string | null;
}

export interface BotStatusOut {
  data_mode: string;
  mock_dataset: MockDatasetOut | null;
  stats_provider: string;
  season: string;
  odds_api_key_configured: boolean;
  player_props_enabled: boolean;
  live_sync: LiveSyncOut | null;
  scheduler_running: boolean;
  scan_interval_minutes: number;
  last_run_at: string | null;
  next_run_at: string | null;
  leagues_count: number;
  teams_count: number;
  players_count: number;
  matches_finished: number;
  matches_scheduled: number;
  active_value_bets: number;
  unavailable_statuses?: string[];
  quotas: ApiQuotaOut[];
}
