"""Pydantic v2 request and response schemas for the Football Quant API."""

import json
from datetime import date, datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def _as_utc(value: datetime) -> datetime:
    """Every timestamp in this app is UTC, but SQLite hands them back without a timezone.

    Without the offset the browser reads "2026-12-11T13:00:00" as local time and shows
    kick-offs one hour early in Spain (two in summer), so it is attached here.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class ORMBaseModel(BaseModel):
    """Base schema configured for SQLAlchemy 2.0 ORM attribute extraction."""

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Core Reference Entities
# ---------------------------------------------------------------------------


class LeagueOut(ORMBaseModel):
    """Football league response schema."""

    id: int
    external_id: str | None = None
    name: str
    country: str
    season: str
    avg_home_goals: float
    avg_away_goals: float
    dixon_coles_rho: float
    updated_at: UtcDatetime


class TeamBasicOut(ORMBaseModel):
    """Compact football team representation."""

    id: int
    external_id: str | None = None
    league_id: int
    name: str
    short_name: str
    crest_url: str | None = None
    elo_rating: float


class PlayerBasicOut(ORMBaseModel):
    """Compact football player representation."""

    id: int
    external_id: str | None = None
    team_id: int
    name: str
    position: str
    age: int
    photo_url: str | None = None
    jersey: int | None = None
    nationality: str | None = None
    birth_date: date | None = None
    availability: str = "available"
    status_note: str | None = None
    in_squad: bool = True
    is_priceable: bool = True
    team_name: str | None = None
    team_short_name: str | None = None
    # League matches played this season (rows with minutes > 0) and minutes.
    apps: int = 0
    minutes: int = 0


# ---------------------------------------------------------------------------
# Value Bets
# ---------------------------------------------------------------------------


class ValueBetOut(ORMBaseModel):
    """Detected positive expected value (EV+) opportunity."""

    id: int
    match_id: int
    league_id: int
    league_name: str
    home_team_name: str
    away_team_name: str
    kickoff_utc: UtcDatetime
    player_id: int | None = None
    player_name: str | None = None
    is_player_prop: bool
    market: str
    selection: str
    line: float | None = None
    bookmaker: str
    bookie_odd: float
    prob_bot: float
    fair_odd_bot: float
    fair_prob_market_novig: float | None = None
    ev: float
    edge_vs_bookie: float
    edge_vs_market: float | None = None
    kelly_full: float
    suggested_virtual_stake: float
    confidence_score: float
    created_at: UtcDatetime


class ValueBetListResponse(BaseModel):
    """Paginated/filtered value bets summary response."""

    items: list[ValueBetOut]
    total: int
    avg_ev: float
    max_edge: float
    last_run_at: UtcDatetime | None = None
    # Every bookmaker with a current pick (unfiltered), for the radar's bookmaker filter.
    bookmakers: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Matches & Predictions
# ---------------------------------------------------------------------------


class ModelPredictionOut(ORMBaseModel):
    """Dixon-Coles bivariate Poisson prediction output."""

    id: int
    match_id: int
    model_version: str
    lambda_home: float
    lambda_away: float
    rho_used: float
    prob_home: float
    prob_draw: float
    prob_away: float
    prob_over_15: float
    prob_over_25: float
    prob_under_25: float
    prob_over_35: float
    prob_btts_yes: float
    prob_btts_no: float
    score_matrix_json: str
    score_matrix: list[list[float]] | None = None
    calculated_at: UtcDatetime

    @model_validator(mode="after")
    def _populate_score_matrix(self) -> "ModelPredictionOut":
        """Parse score_matrix_json into a 2D float matrix when not provided directly."""
        if self.score_matrix is None and self.score_matrix_json:
            try:
                parsed = json.loads(self.score_matrix_json)
                if isinstance(parsed, list):
                    self.score_matrix = parsed
            except json.JSONDecodeError:
                self.score_matrix = None
        return self


class MatchSummaryOut(ORMBaseModel):
    """Summary fixture row with model probabilities and EV metadata."""

    id: int
    league_id: int
    league_name: str
    matchday: int
    kickoff_utc: UtcDatetime
    status: str
    home_team: TeamBasicOut
    away_team: TeamBasicOut
    home_goals: int | None = None
    away_goals: int | None = None
    home_xg: float | None = None
    away_xg: float | None = None
    lambda_home: float | None = None
    lambda_away: float | None = None
    prob_home: float | None = None
    prob_draw: float | None = None
    prob_away: float | None = None
    value_bets_count: int = 0
    max_ev: float | None = None


class BookmakerOddsComparison(BaseModel):
    """Per-bookmaker odds, devigged fair probabilities, and vig percentage."""

    bookmaker: str
    market: str
    line: float | None = None
    odds: dict[str, float]
    fair_probs_novig: dict[str, float]
    vig_pct: float


class MatchPlayerPropProjection(BaseModel):
    """Pre-match player prop projection compared against best available market odd."""

    player_id: int
    player_name: str
    team_id: int
    team_name: str
    position: str
    stat_key: str
    market: str
    line: float
    distribution_used: str
    mean_adj: float
    variance_adj: float
    prob_over: float
    fair_odd_over: float | None = None
    prob_under: float
    fair_odd_under: float | None = None
    best_bookmaker: str | None = None
    best_odd: float | None = None
    # EV of the best OVER price with Prob. Bot (model blended with the no-vig market, like
    # the radar); prob_source says whether a market reference existed ("blend") or not.
    ev: float | None = None
    prob_bot_over: float | None = None
    prob_source: str = "model"
    availability: str = "available"
    status_note: str | None = None
    expected_minutes: float | None = None
    model_matches: int = 0


class MatchMarketCardOut(BaseModel):
    """One match-market selection priced exactly like the radar.

    ``prob_bot`` blends the model with the market reference (Pinnacle's no-vig line, else the
    consensus) using ``model_weight``; ``ev`` is ``prob_bot`` times the best price minus 1.
    """

    market: str
    selection: str
    line: float | None = None
    prob_model: float
    fair_odd_model: float | None = None
    fair_prob_market: float | None = None
    prob_bot: float
    best_odd: float | None = None
    best_bookmaker: str | None = None
    ev: float | None = None


class MatchDetailOut(ORMBaseModel):
    """Full fixture intelligence view including score matrix, odds, and player props."""

    id: int
    external_id: str | None = None
    league_id: int
    matchday: int
    kickoff_utc: UtcDatetime
    status: str
    home_goals: int | None = None
    away_goals: int | None = None
    home_xg: float | None = None
    away_xg: float | None = None
    home_shots: int | None = None
    away_shots: int | None = None
    home_shots_on_target: int | None = None
    away_shots_on_target: int | None = None
    home_corners: int | None = None
    away_corners: int | None = None
    home_yellow_cards: int | None = None
    away_yellow_cards: int | None = None
    league: LeagueOut
    home_team: TeamBasicOut
    away_team: TeamBasicOut
    prediction: ModelPredictionOut | None = None
    market_novig_1x2: dict[str, float] | None = None
    derived_markets: dict[str, Any] = Field(default_factory=dict)
    market_cards: list[MatchMarketCardOut] = Field(default_factory=list)
    odds_comparison: list[BookmakerOddsComparison] = Field(default_factory=list)
    value_bets: list[ValueBetOut] = Field(default_factory=list)
    player_props: list[MatchPlayerPropProjection] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Teams Analytics
# ---------------------------------------------------------------------------


class TeamAnalyticsOut(ORMBaseModel):
    """Team standings, smoothed attack/defense ratings, and market tendencies."""

    id: int
    league_id: int
    league_name: str
    name: str
    short_name: str
    crest_url: str | None = None
    elo_rating: float
    played: int
    wins: int
    draws: int
    losses: int
    points: int
    gf_home: int
    ga_home: int
    gf_away: int
    ga_away: int
    smoothed_attack_home: float
    smoothed_defense_home: float
    smoothed_attack_away: float
    smoothed_defense_away: float
    over_25_pct: float
    btts_pct: float
    avg_corners: float | None = None
    avg_yellow_cards: float | None = None
    # Position in its league table (points, goal difference, goals for).
    rank: int = 0


class TeamDetailOut(TeamAnalyticsOut):
    """Detailed team analytics with its last results and next fixtures."""

    # Finished matches, most recent first.
    recent_matches: list[MatchSummaryOut] = Field(default_factory=list)
    # Fixtures not played yet, soonest first.
    upcoming_matches: list[MatchSummaryOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Players & Player Props
# ---------------------------------------------------------------------------


class PlayerPropMatchLog(BaseModel):
    """Single historical match log entry for a player prop metric."""

    match_id: int
    kickoff_utc: UtcDatetime
    opponent_name: str
    opponent_short_name: str = ""
    is_home: bool
    minutes_played: int
    value: int
    team_goals: int | None = None
    opponent_goals: int | None = None


class HitRateBucketOut(BaseModel):
    """Empirical hit-rate bucket for a rolling window."""

    hits: int
    total: int
    rate: float


class PlayerHitRatesOut(BaseModel):
    """Rolling hit rates across overall, home, and away splits plus active streak."""

    l5_all: HitRateBucketOut
    l10_all: HitRateBucketOut
    l20_all: HitRateBucketOut
    l5_home: HitRateBucketOut
    l10_home: HitRateBucketOut
    l20_home: HitRateBucketOut
    l5_away: HitRateBucketOut
    l10_away: HitRateBucketOut
    l20_away: HitRateBucketOut
    current_streak: int


class PlayerModelOut(BaseModel):
    """Discrete count model (Negative Binomial / Poisson) output for a player prop."""

    stat_key: str
    line: float
    sample_size: int
    sample_mean: float
    sample_variance: float
    mean_adj: float
    variance_adj: float
    distribution_used: str
    prob_over: float
    # None when the probability is 0 (no fair price exists).
    fair_odd_over: float | None = None
    prob_under: float
    fair_odd_under: float | None = None
    hit_rates: PlayerHitRatesOut
    # Matches the projection uses (the bot and the match page use the same 20).
    model_matches: int = 0
    expected_minutes: float | None = None


class PlayerSeasonTotalsOut(BaseModel):
    """League totals of the season loaded in the database."""

    apps: int = 0
    minutes: int = 0
    goals: int = 0
    assists: int = 0
    shots: int = 0
    shots_on_target: int = 0
    yellow_cards: int = 0
    red_cards: int = 0
    team_matches: int = 0


class PlayerNextMatchOut(BaseModel):
    """Fixture the projection is computed for."""

    match_id: int
    kickoff_utc: UtcDatetime
    opponent_name: str
    opponent_short_name: str
    is_home: bool


class PlayerDetailOut(ORMBaseModel):
    """Player prop workbench view with match logs and discrete model probabilities."""

    id: int
    name: str
    position: str
    age: int
    photo_url: str | None = None
    jersey: int | None = None
    nationality: str | None = None
    availability: str = "available"
    status_note: str | None = None
    in_squad: bool = True
    is_priceable: bool = True
    team_id: int
    team_name: str
    team_short_name: str = ""
    league_id: int
    league_name: str
    metric: str
    line: float
    window: int
    match_logs: list[PlayerPropMatchLog]
    model: PlayerModelOut
    season: PlayerSeasonTotalsOut = Field(default_factory=PlayerSeasonTotalsOut)
    next_match: PlayerNextMatchOut | None = None


class PlayerCompareOut(BaseModel):
    """Side-by-side comparison of two players on a prop metric and line."""

    player1: PlayerDetailOut
    player2: PlayerDetailOut


# ---------------------------------------------------------------------------
# Paper Betting & Backtesting
# ---------------------------------------------------------------------------


class PaperBetCreate(BaseModel):
    """Request payload to place a simulated paper bet."""

    value_bet_id: int | None = None
    match_id: int
    player_id: int | None = None
    market: str
    selection: str
    line: float | None = Field(default=None, allow_inf_nan=False)
    bookmaker: str = Field(..., min_length=1)
    odd_taken: float = Field(..., gt=1.0, allow_inf_nan=False)
    prob_bot: float = Field(..., gt=0.0, lt=1.0, allow_inf_nan=False)
    stake_units: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)


class PaperBetOut(ORMBaseModel):
    """Paper bet record enriched with match/player labels and CLV."""

    id: int
    value_bet_id: int | None = None
    match_id: int
    match_label: str
    league_name: str
    player_id: int | None = None
    player_name: str | None = None
    market: str
    selection: str
    line: float | None = None
    bookmaker: str
    odd_taken: float
    closing_odd: float | None = None
    clv: float | None = None
    prob_bot: float
    stake_units: float
    status: str
    profit_units: float
    is_auto_bot: bool
    placed_at: UtcDatetime
    settled_at: UtcDatetime | None = None


class EquityPointOut(BaseModel):
    """Single point on the simulated paper-betting equity curve."""

    index: int
    timestamp: UtcDatetime
    bet_id: int
    match_label: str
    profit_units: float
    bankroll: float


class MarketPerformanceOut(BaseModel):
    """Aggregated paper-betting performance metrics for one market category."""

    category: str
    bets_count: int
    wins: int
    staked: float
    profit: float
    roi_pct: float
    hit_rate_pct: float


class PaperBetMetricsOut(BaseModel):
    """Comprehensive paper-betting performance, CLV, calibration, and equity curve."""

    initial_bankroll: float
    current_bankroll: float
    net_profit_units: float
    net_profit_pct: float
    total_bets: int
    settled_bets: int
    pending_bets: int
    wins: int
    losses: int
    voids: int
    total_staked: float
    roi_yield_pct: float
    hit_rate_pct: float
    avg_winning_odd: float
    max_drawdown_pct: float
    avg_clv_pct: float | None = None
    brier_score_1x2: float | None = None
    brier_score_binary: float | None = None
    log_loss: float | None = None
    equity_curve: list[EquityPointOut]
    market_breakdown: list[MarketPerformanceOut]


# ---------------------------------------------------------------------------
# Bot Settings, Quotas & Status
# ---------------------------------------------------------------------------


class BotSettingsOut(BaseModel):
    """Active quantitative engine and bankroll configuration."""

    data_mode: Literal["mock", "live"]
    dixon_coles_rho: float
    bayesian_prior_n0: float
    kelly_fraction: float
    max_stake_pct: float
    min_ev_threshold: float
    max_ev_cap: float
    model_weight: float
    require_market_edge: bool
    virtual_bankroll_initial: float
    auto_paper_bet_enabled: bool


class BotSettingsUpdate(BaseModel):
    """Partial update payload for quantitative engine and bankroll settings.

    The data mode is not editable here: it comes from DATA_MODE in the .env file.
    """

    dixon_coles_rho: float | None = Field(default=None, ge=-0.5, le=0.5, allow_inf_nan=False)
    bayesian_prior_n0: float | None = Field(default=None, ge=0.0, le=50.0, allow_inf_nan=False)
    kelly_fraction: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    max_stake_pct: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    min_ev_threshold: float | None = Field(default=None, ge=-1.0, le=5.0, allow_inf_nan=False)
    max_ev_cap: float | None = Field(default=None, gt=0.0, le=5.0, allow_inf_nan=False)
    model_weight: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    require_market_edge: bool | None = None
    virtual_bankroll_initial: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    auto_paper_bet_enabled: bool | None = None


class ApiQuotaOut(BaseModel):
    """Remaining quota status for an external API provider."""

    provider: str
    used: int
    limit: int
    period: str
    remaining: int
    blocked: bool


class LiveStatsSyncOut(BaseModel):
    """Result of the last fixtures/stats ingestion (live mode)."""

    provider: str
    leagues: int = 0
    teams_created: int = 0
    matches_created: int = 0
    matches_updated: int = 0
    match_details_fetched: int = 0
    player_stats_rows: int = 0
    pending_match_details: int = 0
    # Club rosters refreshed in this run (shirt numbers, ages, injuries, transfers; ESPN only).
    rosters_synced: int = 0
    requests: int = 0
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class LiveOddsSyncOut(BaseModel):
    """Result of the last The Odds API ingestion (live mode)."""

    snapshots_inserted: int = 0
    events_matched: int = 0
    events_unmatched: list[str] = Field(default_factory=list)
    prop_events_fetched: int = 0
    prop_snapshots_inserted: int = 0
    credits_spent: int = 0
    remaining_reported: int | None = None
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class LiveSyncOut(BaseModel):
    """Last live ingestion run (fixtures/stats + odds)."""

    started_at: UtcDatetime
    finished_at: UtcDatetime
    season: str
    stats: LiveStatsSyncOut
    odds: LiveOddsSyncOut


class MockDatasetOut(BaseModel):
    """What the demo (mock) dataset is made of, shown in the app banner."""

    version: str
    season: str
    squads_as_of: str
    source: str
    seeded_at: UtcDatetime | None = None
    # Copy of non-demo data (e.g. live data from an older version) saved before a rebuild.
    backup_path: str | None = None


class BotStatusOut(BaseModel):
    """Overall system health, scheduler status, DB counts, and API quotas."""

    data_mode: str
    mock_dataset: MockDatasetOut | None = None
    stats_provider: str = "espn"
    season: str = ""
    odds_api_key_configured: bool = False
    player_props_enabled: bool = False
    live_sync: LiveSyncOut | None = None
    scheduler_running: bool
    scan_interval_minutes: int
    last_run_at: UtcDatetime | None = None
    next_run_at: UtcDatetime | None = None
    leagues_count: int
    teams_count: int
    players_count: int
    matches_finished: int
    matches_scheduled: int
    active_value_bets: int
    unavailable_statuses: list[str] = Field(default_factory=lambda: ["injured", "suspended"])
    quotas: list[ApiQuotaOut]
