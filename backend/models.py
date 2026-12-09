"""SQLAlchemy 2.0 ORM models for the Football Quant Local Platform."""

from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class League(Base):
    """Football competition / league metadata and league-wide Poisson baselines."""

    __tablename__ = "leagues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    country: Mapped[str] = mapped_column(String(80), nullable=False)
    season: Mapped[str] = mapped_column(String(32), nullable=False)
    avg_home_goals: Mapped[float] = mapped_column(Float, default=1.45, nullable=False)
    avg_away_goals: Mapped[float] = mapped_column(Float, default=1.15, nullable=False)
    dixon_coles_rho: Mapped[float] = mapped_column(Float, default=-0.10, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    teams: Mapped[list["Team"]] = relationship(
        back_populates="league", cascade="all, delete-orphan"
    )
    matches: Mapped[list["Match"]] = relationship(
        back_populates="league", cascade="all, delete-orphan"
    )


class Team(Base):
    """Football club participating in a league."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    league_id: Mapped[int] = mapped_column(
        ForeignKey("leagues.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    short_name: Mapped[str] = mapped_column(String(32), nullable=False)
    crest_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    elo_rating: Mapped[float] = mapped_column(Float, default=1500.0, nullable=False)

    league: Mapped["League"] = relationship(back_populates="teams")
    players: Mapped[list["Player"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    home_matches: Mapped[list["Match"]] = relationship(
        back_populates="home_team", foreign_keys="Match.home_team_id"
    )
    away_matches: Mapped[list["Match"]] = relationship(
        back_populates="away_team", foreign_keys="Match.away_team_id"
    )


class Player(Base):
    """Football squad player."""

    __tablename__ = "players"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    position: Mapped[str] = mapped_column(String(10), nullable=False)
    # 0 = unknown (box scores carry no age; the ESPN roster sync fills it in).
    age: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    photo_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    jersey: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nationality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # available | injured | doubtful | suspended
    availability: Mapped[str] = mapped_column(
        String(20), default="available", nullable=False
    )
    status_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # False once the player no longer appears in his club's roster (transfer, loan, release).
    in_squad: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    roster_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    team: Mapped["Team"] = relationship(back_populates="players")
    match_stats: Mapped[list["PlayerMatchStat"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class Match(Base):
    """Football fixture (scheduled or finished) with box-score and xG metrics."""

    __tablename__ = "matches"
    __table_args__ = (
        Index("ix_matches_league_status_kickoff", "league_id", "status", "kickoff_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    league_id: Mapped[int] = mapped_column(
        ForeignKey("leagues.id", ondelete="CASCADE"), index=True, nullable=False
    )
    home_team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True, nullable=False
    )
    away_team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True, nullable=False
    )
    matchday: Mapped[int] = mapped_column(Integer, default=1, index=True, nullable=False)
    kickoff_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default="SCHEDULED", index=True, nullable=False
    )
    home_goals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_goals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    home_xg: Mapped[float | None] = mapped_column(Float, nullable=True)
    away_xg: Mapped[float | None] = mapped_column(Float, nullable=True)
    home_shots: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_shots: Mapped[int | None] = mapped_column(Integer, nullable=True)
    home_shots_on_target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_shots_on_target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    home_corners: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_corners: Mapped[int | None] = mapped_column(Integer, nullable=True)
    home_yellow_cards: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_yellow_cards: Mapped[int | None] = mapped_column(Integer, nullable=True)

    league: Mapped["League"] = relationship(back_populates="matches")
    home_team: Mapped["Team"] = relationship(
        back_populates="home_matches", foreign_keys=[home_team_id]
    )
    away_team: Mapped["Team"] = relationship(
        back_populates="away_matches", foreign_keys=[away_team_id]
    )
    player_stats: Mapped[list["PlayerMatchStat"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )
    odds_snapshots: Mapped[list["OddsSnapshot"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )
    predictions: Mapped[list["ModelPrediction"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )
    value_bets: Mapped[list["ValueBet"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )
    paper_bets: Mapped[list["PaperBet"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )


class PlayerMatchStat(Base):
    """Discrete per-match player event counts used by player prop count models."""

    __tablename__ = "player_match_stats"
    __table_args__ = (
        Index("ix_player_match_stats_match_player", "match_id", "player_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), index=True, nullable=False
    )
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True, nullable=False
    )
    is_home: Mapped[bool] = mapped_column(Boolean, nullable=False)
    minutes_played: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    goals: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    assists: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    shots: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    shots_on_target: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fouls_committed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    yellow_cards: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    red_cards: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passes_completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tackles: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    match: Mapped["Match"] = relationship(back_populates="player_stats")
    player: Mapped["Player"] = relationship(back_populates="match_stats")
    team: Mapped["Team"] = relationship()


class OddsSnapshot(Base):
    """Bookmaker decimal odds snapshot across match and player prop markets."""

    __tablename__ = "odds_snapshots"
    __table_args__ = (
        Index("ix_odds_match_market_bookmaker", "match_id", "market", "bookmaker"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    bookmaker: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    selection: Mapped[str] = mapped_column(String(20), nullable=False)
    player_id: Mapped[int | None] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), nullable=True, index=True
    )
    line: Mapped[float | None] = mapped_column(Float, nullable=True)
    odd_decimal: Mapped[float] = mapped_column(Float, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )
    is_closing_line: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    match: Mapped["Match"] = relationship(back_populates="odds_snapshots")
    player: Mapped["Player | None"] = relationship()


class ModelPrediction(Base):
    """Bivariate Dixon-Coles Poisson model probabilities and 6x6 score matrix."""

    __tablename__ = "model_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    lambda_home: Mapped[float] = mapped_column(Float, nullable=False)
    lambda_away: Mapped[float] = mapped_column(Float, nullable=False)
    rho_used: Mapped[float] = mapped_column(Float, nullable=False)
    prob_home: Mapped[float] = mapped_column(Float, nullable=False)
    prob_draw: Mapped[float] = mapped_column(Float, nullable=False)
    prob_away: Mapped[float] = mapped_column(Float, nullable=False)
    prob_over_15: Mapped[float] = mapped_column(Float, nullable=False)
    prob_over_25: Mapped[float] = mapped_column(Float, nullable=False)
    prob_under_25: Mapped[float] = mapped_column(Float, nullable=False)
    prob_over_35: Mapped[float] = mapped_column(Float, nullable=False)
    prob_btts_yes: Mapped[float] = mapped_column(Float, nullable=False)
    prob_btts_no: Mapped[float] = mapped_column(Float, nullable=False)
    score_matrix_json: Mapped[str] = mapped_column(Text, nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    match: Mapped["Match"] = relationship(back_populates="predictions")


class ValueBet(Base):
    """Detected positive expected value (EV+) opportunity."""

    __tablename__ = "value_bets"
    __table_args__ = (
        Index("ix_value_bets_match_market_ev", "match_id", "market", "ev"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    player_id: Mapped[int | None] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), nullable=True, index=True
    )
    market: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    selection: Mapped[str] = mapped_column(String(20), nullable=False)
    line: Mapped[float | None] = mapped_column(Float, nullable=True)
    bookmaker: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    bookie_odd: Mapped[float] = mapped_column(Float, nullable=False)
    prob_bot: Mapped[float] = mapped_column(Float, nullable=False)
    fair_odd_bot: Mapped[float] = mapped_column(Float, nullable=False)
    fair_prob_market_novig: Mapped[float | None] = mapped_column(Float, nullable=True)
    ev: Mapped[float] = mapped_column(Float, index=True, nullable=False)
    edge_vs_bookie: Mapped[float] = mapped_column(Float, nullable=False)
    edge_vs_market: Mapped[float | None] = mapped_column(Float, nullable=True)
    kelly_full: Mapped[float] = mapped_column(Float, nullable=False)
    suggested_virtual_stake: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    match: Mapped["Match"] = relationship(back_populates="value_bets")
    player: Mapped["Player | None"] = relationship()


class PaperBet(Base):
    """Simulated paper bet for backtesting, CLV, and bankroll tracking."""

    __tablename__ = "paper_bets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    value_bet_id: Mapped[int | None] = mapped_column(
        ForeignKey("value_bets.id", ondelete="SET NULL"), nullable=True
    )
    match_id: Mapped[int] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    player_id: Mapped[int | None] = mapped_column(
        ForeignKey("players.id", ondelete="SET NULL"), nullable=True
    )
    market: Mapped[str] = mapped_column(String(40), nullable=False)
    selection: Mapped[str] = mapped_column(String(20), nullable=False)
    line: Mapped[float | None] = mapped_column(Float, nullable=True)
    bookmaker: Mapped[str] = mapped_column(String(60), nullable=False)
    odd_taken: Mapped[float] = mapped_column(Float, nullable=False)
    closing_odd: Mapped[float | None] = mapped_column(Float, nullable=True)
    prob_bot: Mapped[float] = mapped_column(Float, nullable=False)
    stake_units: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="PENDING", index=True, nullable=False
    )
    profit_units: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_auto_bot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    placed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )
    settled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    value_bet: Mapped["ValueBet | None"] = relationship()
    match: Mapped["Match"] = relationship(back_populates="paper_bets")
    player: Mapped["Player | None"] = relationship()


class BotSetting(Base):
    """Key-value store for quantitative bot and bankroll parameters."""

    __tablename__ = "bot_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ApiCacheLog(Base):
    """TTL cache & quota audit log for external football/odds API providers."""

    __tablename__ = "api_cache_log"
    __table_args__ = (
        Index("ix_api_cache_provider_hash", "provider", "params_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    endpoint: Mapped[str] = mapped_column(String(255), nullable=False)
    params_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    credits_used: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
