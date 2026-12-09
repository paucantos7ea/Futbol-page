"""Deterministic demo dataset (DATA_MODE=mock, seed=42): LaLiga & Premier League 2026/27.

Real and simulated parts
------------------------
Real, from an ESPN snapshot (``mock_data/real_squads_2026_27.json``, December 2026):
  * the 40 clubs of 2026/27 and their league tables, used to rate attack and defence;
  * every squad: names, shirt numbers, positions, ages and nationalities;
  * each player's league usage so far: starts, substitute appearances, goals, assists,
    shots, shots on target, fouls and cards.

Simulated (seed=42): the demo's fixtures, results and per-match player lines. They are drawn
from those real rates, so a player who has not played in 2026/27 (Rodrygo, injured since
March 2026) never plays in the demo, and the usual starters, scorers and shooters are the real
ones, but no single demo match happened. The UI labels the whole mode "DEMO · datos simulados";
real matches come from DATA_MODE=live.
"""

from __future__ import annotations

import json
import logging
import math
import random
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.math_engine import (
    blend_with_market,
    expected_goals_lambdas,
    football_poisson_model,
    remove_vig,
)
from backend.core.player_props_engine import predict_player_prop
from backend.models import (
    BotSetting,
    League,
    Match,
    ModelPrediction,
    OddsSnapshot,
    PaperBet,
    Player,
    PlayerMatchStat,
    Team,
    ValueBet,
)
from backend.services.bot_engine import (
    DEFAULT_SETTINGS,
    PLAYER_PROP_MARKET_STAT,
    compute_player_prop_factors,
    compute_team_strengths,
    cycle_lock,
    expected_minutes_from_records,
    get_settings_dict,
    player_stat_value,
    run_bot_cycle,
)

logger = logging.getLogger(__name__)

REFERENCE_FILE = Path(__file__).resolve().parent / "mock_data" / "real_squads_2026_27.json"
# Bump when the simulation changes so existing demo databases are rebuilt on start-up.
SIMULATION_VERSION = "sim-3"
MOCK_DATASET_KEY = "mock_dataset_version"
MOCK_SEEDED_AT_KEY = "mock_seeded_at"
# Where the last rebuild copied data that was not the demo's (see _backup_non_demo_data).
MOCK_BACKUP_KEY = "mock_backup_path"

FINISHED_MATCHDAYS = 15
SCHEDULED_MATCHDAYS = 2
# Line movement between a demo paper bet and kick-off (sd of the no-vig log-odds): about
# 3 points of probability on a 50 % match market, more on thinly traded player props.
LINE_MOVE_SD = 0.14
PROP_LINE_MOVE_SD = 0.18
# Spread of one bookmaker's price around the market's fair odds (its own error), and the
# largest log-odds error of a soft book's line it has not moved yet.
BOOK_PRICE_SD = 0.025
STALE_LINE_MAX = 0.05
PROP_STALE_LINE_MAX = 0.20
# Share of a match's goals scored by the home side (top-flight average).
HOME_GOAL_SHARE = 0.555

# (name, overround) for match markets. Pinnacle is the sharp reference of the radar.
BOOKMAKERS: tuple[tuple[str, float], ...] = (
    ("Pinnacle", 1.028),
    ("Betfair", 1.036),
    ("Bet365", 1.052),
    ("Unibet", 1.058),
)
# Soccer player props are only offered by US bookmakers (same as live mode on The Odds API).
PROP_BOOKMAKERS: tuple[tuple[str, float], ...] = (
    ("DraftKings", 1.075),
    ("FanDuel", 1.080),
    ("BetMGM", 1.085),
    ("Caesars", 1.090),
)
SOFT_BOOKMAKERS = {"Bet365", "Unibet"}
SOFT_PROP_BOOKMAKERS = {"BetMGM", "Caesars"}

# Kick-off slots (days after Friday, local hour, minute) and the league's standard UTC offset.
LALIGA_SLOTS: tuple[tuple[int, int, int], ...] = (
    (0, 21, 0),
    (1, 14, 0), (1, 16, 15), (1, 18, 30), (1, 21, 0),
    (2, 14, 0), (2, 16, 15), (2, 18, 30), (2, 21, 0),
    (3, 21, 0),
)
PREMIER_SLOTS: tuple[tuple[int, int, int], ...] = (
    (1, 12, 30), (1, 15, 0), (1, 15, 0), (1, 15, 0), (1, 15, 0), (1, 17, 30),
    (2, 14, 0), (2, 14, 0), (2, 16, 30),
    (3, 20, 0),
)
LEAGUE_CALENDAR: dict[str, tuple[tuple[tuple[int, int, int], ...], int]] = {
    "laliga": (LALIGA_SLOTS, 1),  # Spain: UTC+1, UTC+2 in summer time
    "epl": (PREMIER_SLOTS, 0),  # United Kingdom: UTC+0, UTC+1 in summer time
}

# Per-90 priors by position, used to shrink small samples of the real season.
POSITION_PRIORS: dict[str, dict[str, float]] = {
    "GK": {"goals": 0.0, "assists": 0.004, "shots": 0.02, "ng_sot": 0.2, "fouls": 0.06,
           "yellow": 0.05, "red": 0.004, "passes": 26.0, "tackles": 0.05},
    "DEF": {"goals": 0.045, "assists": 0.06, "shots": 0.55, "ng_sot": 0.24, "fouls": 1.05,
            "yellow": 0.17, "red": 0.010, "passes": 48.0, "tackles": 1.8},
    "MID": {"goals": 0.11, "assists": 0.13, "shots": 1.25, "ng_sot": 0.26, "fouls": 1.15,
            "yellow": 0.19, "red": 0.008, "passes": 44.0, "tackles": 1.9},
    "FWD": {"goals": 0.33, "assists": 0.14, "shots": 2.4, "ng_sot": 0.30, "fouls": 0.95,
            "yellow": 0.13, "red": 0.006, "passes": 21.0, "tackles": 0.6},
}
# Prior weight in minutes for each rate (more for rare events such as red cards). Kept small
# for goals and shots: the prior must not dilute who really scores and shoots in each squad.
PRIOR_MINUTES: dict[str, float] = {
    "goals": 90.0, "assists": 135.0, "shots": 180.0, "fouls": 180.0, "yellow": 270.0,
    "red": 1800.0,
}
FORMATION_MIN = {"DEF": 3, "MID": 2, "FWD": 1}
FORMATION_MAX = {"DEF": 5, "MID": 5, "FWD": 4}


# ---------------------------------------------------------------------------
# Reference data (real clubs and squads)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RefPlayer:
    name: str
    jersey: int | None
    position: str
    age: int | None
    nationality: str | None
    apps: int
    sub_apps: int
    goals: int
    assists: int
    shots: int
    shots_on_target: int
    fouls: int
    yellow_cards: int
    red_cards: int
    availability: str
    status_note: str | None

    @property
    def starts(self) -> int:
        return max(0, self.apps - self.sub_apps)


@dataclass(frozen=True)
class RefTeam:
    name: str
    short_name: str
    espn_id: str
    squad_as_of: str
    gp: int
    gf: int
    ga: int
    players: tuple[RefPlayer, ...]

    @property
    def squad_matches(self) -> int:
        """League matches covered by the squad snapshot (one starting goalkeeper each)."""
        gk_starts = sum(p.starts for p in self.players if p.position == "GK")
        return max(1, gk_starts, max((p.apps for p in self.players), default=0))


@dataclass(frozen=True)
class RefLeague:
    key: str
    name: str
    country: str
    teams: tuple[RefTeam, ...]


@dataclass(frozen=True)
class Reference:
    dataset_version: str
    season: str
    as_of: date
    source: str
    leagues: tuple[RefLeague, ...]


def _int_or_zero(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


@lru_cache(maxsize=1)
def load_reference() -> Reference:
    """Load the real 2026/27 clubs and squads bundled with the app."""
    raw = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
    leagues: list[RefLeague] = []
    for lg in raw["leagues"]:
        teams: list[RefTeam] = []
        for tm in lg["teams"]:
            players: list[RefPlayer] = []
            for row in tm["players"]:
                status = row[17] if len(row) > 17 and isinstance(row[17], list) else None
                players.append(
                    RefPlayer(
                        name=str(row[0]),
                        jersey=row[1] if isinstance(row[1], int) else None,
                        position=str(row[2]),
                        age=row[3] if isinstance(row[3], int) else None,
                        nationality=row[4] if isinstance(row[4], str) else None,
                        apps=_int_or_zero(row[5]),
                        sub_apps=_int_or_zero(row[6]),
                        goals=_int_or_zero(row[7]),
                        assists=_int_or_zero(row[8]),
                        shots=_int_or_zero(row[9]),
                        shots_on_target=_int_or_zero(row[10]),
                        fouls=_int_or_zero(row[11]),
                        yellow_cards=_int_or_zero(row[13]),
                        red_cards=_int_or_zero(row[14]),
                        availability=str(status[0]) if status else "available",
                        status_note=str(status[1]) if status and len(status) > 1 else None,
                    )
                )
            st = tm["standing"]
            teams.append(
                RefTeam(
                    name=tm["name"],
                    short_name=tm["short_name"],
                    espn_id=str(tm["espn_id"]),
                    squad_as_of=tm["squad_as_of"],
                    gp=int(st["gp"]),
                    gf=int(st["gf"]),
                    ga=int(st["ga"]),
                    players=tuple(players),
                )
            )
        leagues.append(
            RefLeague(key=lg["key"], name=lg["name"], country=lg["country"], teams=tuple(teams))
        )
    return Reference(
        dataset_version=raw["dataset_version"],
        season=raw["season"],
        as_of=date.fromisoformat(raw["as_of"]),
        source=raw["source"],
        leagues=tuple(leagues),
    )


def mock_dataset_version() -> str:
    return f"{load_reference().dataset_version}+{SIMULATION_VERSION}"


def mock_dataset_info(db: Session) -> dict[str, Any]:
    """Describe the demo dataset for the status endpoint and the app banner."""
    ref = load_reference()
    seeded_raw = db.query(BotSetting.value).filter(BotSetting.key == MOCK_SEEDED_AT_KEY).scalar()
    seeded_at: datetime | None = None
    if seeded_raw:
        try:
            seeded_at = datetime.fromisoformat(seeded_raw)
        except ValueError:
            seeded_at = None
    backup_path = db.query(BotSetting.value).filter(BotSetting.key == MOCK_BACKUP_KEY).scalar()
    return {
        "version": mock_dataset_version(),
        "season": ref.season,
        "squads_as_of": ref.as_of.isoformat(),
        "source": ref.source,
        "seeded_at": seeded_at,
        "backup_path": backup_path or None,
    }


# ---------------------------------------------------------------------------
# Calendar helpers
# ---------------------------------------------------------------------------


def _last_sunday(year: int, month: int) -> date:
    last_day = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    return last_day - timedelta(days=(last_day.weekday() - 6) % 7)


def _is_eu_summer_time(moment_utc: datetime) -> bool:
    """EU summer time: last Sunday of March 01:00 UTC to last Sunday of October 01:00 UTC."""
    year = moment_utc.year
    start = datetime.combine(_last_sunday(year, 3), time(1, 0), tzinfo=timezone.utc)
    end = datetime.combine(_last_sunday(year, 10), time(1, 0), tzinfo=timezone.utc)
    return start <= moment_utc < end


def local_kickoff_to_utc(day: date, hour: int, minute: int, standard_offset_hours: int) -> datetime:
    """Convert a Spanish (UTC+1) or British (UTC+0) local kick-off, with summer time, to UTC."""
    wall = datetime.combine(day, time(hour, minute), tzinfo=timezone.utc)
    approx_utc = wall - timedelta(hours=standard_offset_hours)
    offset = standard_offset_hours + (1 if _is_eu_summer_time(approx_utc) else 0)
    return wall - timedelta(hours=offset)


def matchday_fridays(now: datetime) -> dict[int, date]:
    """Friday of each demo matchday: 1-15 already played, 16-17 still to come.

    Matchday 15 is the last weekend whose Monday is fully behind ``now`` and matchday 16 the
    first weekend that has not started yet, so the demo always has 15 played and 2 upcoming
    rounds, played on Friday-Monday like the real leagues.
    """
    today = now.date()
    friday = today - timedelta(days=(today.weekday() - 4) % 7)
    while datetime.combine(friday + timedelta(days=3), time(23, 59), tzinfo=timezone.utc) >= now:
        friday -= timedelta(days=7)
    upcoming = today + timedelta(days=(4 - today.weekday()) % 7)
    while datetime.combine(upcoming, time(12, 0), tzinfo=timezone.utc) <= now + timedelta(hours=6):
        upcoming += timedelta(days=7)
    fridays = {
        md: friday - timedelta(days=7 * (FINISHED_MATCHDAYS - md))
        for md in range(1, FINISHED_MATCHDAYS + 1)
    }
    for idx in range(SCHEDULED_MATCHDAYS):
        fridays[FINISHED_MATCHDAYS + 1 + idx] = upcoming + timedelta(days=7 * idx)
    return fridays


def round_robin(team_ids: list[int]) -> list[list[tuple[int, int]]]:
    """Single round-robin (circle method) where every club alternates home and away.

    A club's slot moves one place per round and hosts on even slots, so its venue flips every
    round except at the wrap-around and against the fixed club: 7-8 home games in 15 rounds.
    """
    n = len(team_ids)
    if n % 2:
        raise ValueError("round_robin needs an even number of teams")
    fixed, rot = team_ids[0], list(team_ids[1:])
    rounds: list[list[tuple[int, int]]] = []
    for r_idx in range(n - 1):
        arr = [fixed] + rot
        pairs: list[tuple[int, int]] = []
        for i in range(n // 2):
            first, second = arr[i], arr[n - 1 - i]
            home_first = (r_idx % 2 == 0) if i == 0 else (i % 2 == 0)
            pairs.append((first, second) if home_first else (second, first))
        rounds.append(pairs)
        rot = [rot[-1]] + rot[:-1]
    return rounds


# ---------------------------------------------------------------------------
# Random draws
# ---------------------------------------------------------------------------


def _poisson_quantile(u: float, lam: float) -> int:
    """Smallest k with P(X <= k) >= u for X ~ Poisson(lam): inverse-CDF sampling."""
    if lam <= 0.0:
        return 0
    k = 0
    pmf = math.exp(-lam)
    cdf = pmf
    while cdf < u and k < 60:
        k += 1
        pmf *= lam / k
        cdf += pmf
    return k


def _stratified_uniforms(rng: random.Random, n: int) -> list[float]:
    """``n`` uniforms, one per stratum [i/n, (i+1)/n), in random order (1-D Latin hypercube).

    Every match keeps an exact Poisson marginal, but a club's half season can no longer drift
    far from its expected goals by luck (plain draws with seed 42 gave LaLiga more away wins
    than home wins and doubled some clubs' real scoring).
    """
    strata = list(range(n))
    rng.shuffle(strata)
    return [(stratum + rng.random()) / n for stratum in strata]


def _poisson_draw(rng: random.Random, lam: float) -> int:
    """Draw a Poisson(lam) count (Knuth; normal approximation for large means like passes)."""
    if lam <= 0.0:
        return 0
    if lam > 25.0:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    l_exp = math.exp(-lam)
    k = 0
    p = 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= l_exp:
            return k - 1


def _weighted_pick(rng: random.Random, items: list[Any], weights: list[float]) -> Any:
    total = sum(weights)
    if total <= 0.0:
        return items[int(rng.random() * len(items))]
    return rng.choices(items, weights=weights, k=1)[0]


# ---------------------------------------------------------------------------
# Simulation state
# ---------------------------------------------------------------------------


@dataclass(eq=False)
class SimPlayer:
    """A real player with per-90 rates estimated from his real 2026/27 league numbers."""

    player: Player
    ref: RefPlayer
    position: str
    starts_target: float
    subs_target: float
    rates: dict[str, float]
    starts_done: int = 0
    subs_done: int = 0
    # What the simulation expected from him (fixture-neutral), to price props on the truth.
    exp_goals_neutral: float = 0.0
    exp_other_shots_neutral: float = 0.0
    sim_minutes: int = 0

    def true_per90(self) -> tuple[float, float] | None:
        """Fixture-neutral (goals, other shots) per 90 the simulation gave him, or None."""
        if self.sim_minutes <= 0:
            return None
        per90 = 90.0 / self.sim_minutes
        return self.exp_goals_neutral * per90, self.exp_other_shots_neutral * per90


@dataclass(eq=False)
class SimTeam:
    team: Team
    ref: RefTeam
    squad: list[SimPlayer]
    attack: float
    defense: float
    shots_per_match: float
    subs_per_match: float
    league_home_avg: float = 1.45
    league_away_avg: float = 1.15
    # Mean attack x defence over every fixture of the league, so the simulated league keeps
    # its real goals per match (strong attacks also concede little, which inflates the mean).
    pairing_factor: float = 1.0


def team_reference_lambda(side: SimTeam) -> float:
    """The club's average expected goals per match (shots scale with lambda / this)."""
    avg = 0.5 * (side.league_home_avg + side.league_away_avg)
    return avg * side.attack / side.pairing_factor


def true_prop_mean(
    sp: SimPlayer, stat_key: str, minutes: float, lam: float, lam_ref: float
) -> float | None:
    """Mean of a player stat for a fixture, from what the simulation expected of him."""
    rates = sp.true_per90()
    if rates is None:
        return None
    goals90, other90 = rates
    ratio = (lam / lam_ref) if lam_ref > 0.0 else 1.0
    scale = minutes / 90.0
    goals = goals90 * scale * ratio
    other_shots = other90 * scale * ratio**0.6
    if stat_key == "shots":
        return goals + other_shots
    if stat_key == "shots_on_target":
        return goals + other_shots * sp.rates["ng_sot"]
    raise ValueError(f"unsupported stat_key {stat_key!r}")


def true_card_probability(sp: SimPlayer, minutes: float) -> float:
    """Chance of any card (yellow or red) in the simulation for a player on for ``minutes``."""
    scale = minutes / 90.0
    p_yellow = min(0.55, sp.rates["yellow"] * scale)
    p_red = min(0.12, sp.rates["red"] * scale)
    return 1.0 - (1.0 - p_yellow) * (1.0 - p_red)


def true_lambdas(home: SimTeam, away: SimTeam) -> tuple[float, float]:
    """Expected goals the simulation uses for a fixture (also the bookmakers' "truth")."""
    lh, la, f = home.league_home_avg, home.league_away_avg, home.pairing_factor
    return expected_goals_lambdas(
        lh * home.attack / f, la * home.defense, la * away.attack / f, lh * away.defense, lh, la
    )


def _player_rates(ref: RefPlayer) -> dict[str, float]:
    """Per-90 rates shrunk toward the position prior (small samples stay realistic)."""
    prior = POSITION_PRIORS[ref.position]
    minutes = ref.starts * 84.0 + ref.sub_apps * 21.0

    def shrink(total: float, key: str) -> float:
        m0 = PRIOR_MINUTES[key]
        return (total + prior[key] * m0 / 90.0) / (minutes + m0) * 90.0

    if ref.position == "GK":
        goals90 = 0.0
        shots90 = prior["shots"]
    else:
        goals90 = shrink(ref.goals, "goals")
        shots90 = max(shrink(ref.shots, "shots"), goals90 * 1.6)
    non_goal_shots = max(0, ref.shots - ref.goals)
    non_goal_sot = max(0, ref.shots_on_target - ref.goals)
    ng_sot_ratio = (non_goal_sot + prior["ng_sot"] * 6.0) / (non_goal_shots + 6.0)
    return {
        "goals": goals90,
        "assists": shrink(ref.assists, "assists"),
        "shots": shots90,
        "ng_sot": min(0.6, max(0.1, ng_sot_ratio)),
        "fouls": shrink(ref.fouls, "fouls"),
        "yellow": shrink(ref.yellow_cards, "yellow"),
        "red": shrink(ref.red_cards, "red"),
        "passes": prior["passes"],
        "tackles": prior["tackles"],
    }


def _age_today(ref_age: int | None, as_of: date, today: date) -> int:
    if not ref_age:
        return 0
    return ref_age + max(0, int((today - as_of).days // 365.25))


def _pick_lineup(
    rng: random.Random,
    side: SimTeam,
    match_index: int,
) -> tuple[list[SimPlayer], list[SimPlayer]]:
    """Choose 11 starters and the substitutes so season usage tracks the real one.

    Each player owes ``target * (k + 1) / 15`` starts after the k-th match; the ones furthest
    behind start (with a little noise), keeping a sensible formation. Players with no league
    minutes in the real season (injured, unused) are never picked.
    """
    frac = (match_index + 1) / FINISHED_MATCHDAYS
    noise = {id(p): rng.uniform(-0.45, 0.45) for p in side.squad}
    start_need = {id(p): p.starts_target * frac - p.starts_done + noise[id(p)] for p in side.squad}

    keepers = [p for p in side.squad if p.position == "GK" and p.starts_target > 0]
    if not keepers:
        keepers = [p for p in side.squad if p.position == "GK" and p.ref.apps > 0]
    if not keepers:
        keepers = [p for p in side.squad if p.position == "GK"]
    goalkeeper = max(keepers, key=lambda p: start_need[id(p)])

    ranked = sorted(
        (p for p in side.squad if p.position != "GK" and p.starts_target > 0),
        key=lambda p: -start_need[id(p)],
    )
    chosen: list[SimPlayer] = []
    counts = {"DEF": 0, "MID": 0, "FWD": 0}
    for p in ranked:
        if len(chosen) == 10:
            break
        if counts[p.position] >= FORMATION_MAX[p.position]:
            continue
        chosen.append(p)
        counts[p.position] += 1
    for pos, need in FORMATION_MIN.items():
        while counts[pos] < need:
            candidate = next((p for p in ranked if p.position == pos and p not in chosen), None)
            removable = [p for p in chosen if counts[p.position] > FORMATION_MIN[p.position]]
            if candidate is None or not removable:
                break
            victim = min(removable, key=lambda p: start_need[id(p)])
            chosen.remove(victim)
            counts[victim.position] -= 1
            chosen.append(candidate)
            counts[pos] += 1
    if len(chosen) < 10:
        extras = sorted(
            (p for p in side.squad if p.position != "GK" and p not in chosen and p.ref.apps > 0),
            key=lambda p: -(p.subs_target * frac - p.subs_done),
        )
        chosen.extend(extras[: 10 - len(chosen)])
    starters = [goalkeeper] + chosen

    whole = int(side.subs_per_match)
    n_subs = min(5, whole + (1 if rng.random() < side.subs_per_match - whole else 0))
    sub_need = {
        id(p): p.subs_target * frac - p.subs_done + noise[id(p)]
        for p in side.squad
        if p not in starters and p.subs_target > 0
    }
    bench = sorted(
        (p for p in side.squad if id(p) in sub_need and sub_need[id(p)] > -0.6),
        key=lambda p: -sub_need[id(p)],
    )
    subs = [p for p in bench if p.position != "GK"][:n_subs]
    return starters, subs


def _simulate_side(
    rng: random.Random,
    side: SimTeam,
    match_index: int,
    lam: float,
    lam_reference: float,
    goal_uniform: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Simulate one team's player lines in a match. Team totals are the sum of the players.

    ``goal_uniform`` (from ``_stratified_uniforms``) fixes the team's goals by inverse-CDF;
    without it they are a plain Poisson draw.
    """
    starters, subs = _pick_lineup(rng, side, match_index)

    on_minute: dict[int, int] = {id(p): 0 for p in starters}
    off_minute: dict[int, int] = {id(p): 90 for p in starters}
    sub_minutes = sorted(int(rng.triangular(46, 89, 70)) for _ in subs)
    replaced_by: dict[int, SimPlayer] = {}
    for sub, minute in zip(subs, sub_minutes):
        pool = [
            p for p in starters
            if p.position != "GK" and id(p) not in replaced_by and off_minute[id(p)] == 90
        ]
        same_line = [p for p in pool if p.position == sub.position]
        candidates = same_line or pool
        if not candidates:
            continue
        out = _weighted_pick(
            rng, candidates, [1.6 if p.position == "FWD" else 1.0 for p in candidates]
        )
        off_minute[id(out)] = minute
        replaced_by[id(out)] = sub
        on_minute[id(sub)] = minute
        off_minute[id(sub)] = 90

    on_pitch: list[SimPlayer] = list(starters) + [s for s in subs if id(s) in on_minute]
    keeper = starters[0]
    # Bench keepers who have played this season (the demo never gives minutes to anyone else).
    reserve_keepers = sorted(
        (
            p
            for p in side.squad
            if p.position == "GK"
            and p is not keeper
            and p.ref.apps > 0
            and p.player.availability not in ("injured", "suspended")
        ),
        key=lambda p: (-p.ref.apps, p.player.name),
    )
    # Red cards: the player leaves at that minute and nobody replaces him; a substitution
    # planned for later is cancelled.
    reds: set[int] = set()
    for p in list(on_pitch):
        if id(p) not in on_minute:
            continue
        played = off_minute[id(p)] - on_minute[id(p)]
        if played <= 0:
            continue
        if rng.random() < min(0.12, p.rates["red"] * played / 90.0):
            red_at = on_minute[id(p)] + max(1, int(rng.random() * played))
            if p is keeper and not reserve_keepers:
                continue  # nobody who has played could replace him: no red card in the demo
            off_minute[id(p)] = red_at
            sub = replaced_by.pop(id(p), None)
            if sub is not None and on_minute.get(id(sub), 0) >= red_at:
                on_minute.pop(id(sub), None)
                off_minute.pop(id(sub), None)
                on_pitch.remove(sub)
            reds.add(id(p))

    # A goalkeeper sent off: the bench keeper comes on at once for an outfield player (one
    # whose own substitution was still to come, else a forward), so the side keeps a keeper.
    keeper_subs: list[SimPlayer] = []
    if id(keeper) in reds:
        red_at = off_minute[id(keeper)]

        def planned_after(q: SimPlayer) -> SimPlayer | None:
            sub = replaced_by.get(id(q))
            if sub is not None and sub in on_pitch and on_minute.get(id(sub), 0) > red_at:
                return sub
            return None

        on_field = [
            q
            for q in on_pitch
            if q.position != "GK"
            and id(q) not in reds
            and on_minute.get(id(q), 99) <= red_at < off_minute.get(id(q), 0)
        ]
        subs_used = sum(1 for q in subs if q in on_pitch)
        position_order = {"FWD": 0, "MID": 1, "DEF": 2}
        victims = sorted(
            on_field,
            key=lambda q: (
                0 if planned_after(q) is not None else 1,
                position_order.get(q.position, 3),
                starters.index(q) if q in starters else 99,
            ),
        )
        if victims and (planned_after(victims[0]) is not None or subs_used < 5):
            victim = victims[0]
            cancelled = planned_after(victim)
            if cancelled is not None:
                replaced_by.pop(id(victim), None)
                on_minute.pop(id(cancelled), None)
                off_minute.pop(id(cancelled), None)
                on_pitch.remove(cancelled)
            off_minute[id(victim)] = red_at
            reserve = reserve_keepers[0]
            on_minute[id(reserve)] = red_at
            off_minute[id(reserve)] = 90
            on_pitch.append(reserve)
            keeper_subs.append(reserve)

    minutes = {
        id(p): max(1, off_minute[id(p)] - on_minute[id(p)]) for p in on_pitch if id(p) in on_minute
    }

    lines: dict[int, dict[str, int]] = {
        id(p): {"goals": 0, "assists": 0, "shots": 0, "sot": 0} for p in on_pitch
    }
    outfield = [p for p in on_pitch if p.position != "GK"]

    raw_goals = (
        _poisson_quantile(goal_uniform, lam) if goal_uniform is not None else _poisson_draw(rng, lam)
    )
    goals = min(8, raw_goals)
    shot_xg: list[float] = []
    for _ in range(goals):
        scorer = _weighted_pick(
            rng, outfield, [p.rates["goals"] * minutes[id(p)] / 90.0 for p in outfield]
        )
        lines[id(scorer)]["goals"] += 1
        lines[id(scorer)]["shots"] += 1
        lines[id(scorer)]["sot"] += 1
        shot_xg.append(0.16 + 0.32 * rng.random())
        if rng.random() < 0.74:
            mates = [p for p in outfield if p is not scorer]
            if mates:
                assister = _weighted_pick(
                    rng, mates, [p.rates["assists"] * minutes[id(p)] / 90.0 for p in mates]
                )
                lines[id(assister)]["assists"] += 1

    # Shots scale with how favourable the fixture is for this team (damped).
    ratio = (lam / lam_reference) if lam_reference > 0 else 1.0
    expected_shots = side.shots_per_match * ratio**0.6
    non_goal_shots = _poisson_draw(rng, max(1.0, expected_shots - goals))
    shooters_w = [p.rates["shots"] * minutes[id(p)] / 90.0 for p in outfield]

    # Book-keep each player's expected goals and other shots at a neutral fixture: that is the
    # "true" rate bookmakers price his props on (the bot only sees the noisy outcomes).
    goal_w = [p.rates["goals"] * minutes[id(p)] / 90.0 for p in outfield]
    goal_w_sum, shot_w_sum = sum(goal_w), sum(shooters_w)
    neutral_other_shots = max(1.0, side.shots_per_match - lam_reference)
    for p, g_w, s_w in zip(outfield, goal_w, shooters_w):
        if goal_w_sum > 0.0:
            p.exp_goals_neutral += lam_reference * g_w / goal_w_sum
        if shot_w_sum > 0.0:
            p.exp_other_shots_neutral += neutral_other_shots * s_w / shot_w_sum
    for p in on_pitch:
        if id(p) in minutes:
            p.sim_minutes += minutes[id(p)]
    for _ in range(non_goal_shots):
        shooter = _weighted_pick(rng, outfield, shooters_w)
        lines[id(shooter)]["shots"] += 1
        if rng.random() < shooter.rates["ng_sot"]:
            lines[id(shooter)]["sot"] += 1
            shot_xg.append(0.05 + 0.10 * rng.random())
        else:
            shot_xg.append(0.02 + 0.07 * rng.random())

    rows: list[dict[str, Any]] = []
    total = {"goals": 0, "shots": 0, "sot": 0, "yellow": 0, "xg": round(sum(shot_xg), 2)}
    for p in on_pitch:
        if id(p) not in minutes:
            continue
        mins = minutes[id(p)]
        scale = mins / 90.0
        yellow = 1 if rng.random() < min(0.55, p.rates["yellow"] * scale) else 0
        line = lines[id(p)]
        rows.append(
            {
                "sim": p,
                "minutes_played": mins,
                "goals": line["goals"],
                "assists": line["assists"],
                "shots": line["shots"],
                "shots_on_target": line["sot"],
                "fouls_committed": _poisson_draw(rng, p.rates["fouls"] * scale),
                "yellow_cards": yellow,
                "red_cards": 1 if id(p) in reds else 0,
                "passes_completed": _poisson_draw(rng, p.rates["passes"] * scale),
                "tackles": _poisson_draw(rng, p.rates["tackles"] * scale),
                "started": p in starters,
            }
        )
        total["goals"] += line["goals"]
        total["shots"] += line["shots"]
        total["sot"] += line["sot"]
        total["yellow"] += yellow
    for p in starters:
        p.starts_done += 1
    for p in [*subs, *keeper_subs]:
        if id(p) in minutes:
            p.subs_done += 1
    return rows, total


# ---------------------------------------------------------------------------
# Odds helpers
# ---------------------------------------------------------------------------


def _power_implied(probs: list[float], overround: float) -> list[float]:
    """Implied probabilities with the margin spread like real books, more on longshots:
    ``p_i ** k`` with ``k`` such that they add up to ``overround`` (inverse of power de-vig)."""
    lo, hi = 0.05, 1.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if sum(p**mid for p in probs) > overround:
            lo = mid
        else:
            hi = mid
    k = 0.5 * (lo + hi)
    return [p**k for p in probs]


def _priced_odds(
    probs: list[float],
    overround: float,
    rng: random.Random,
    jitter: float,
) -> list[float]:
    """Decimal odds a book with this margin quotes for these probabilities (with a little
    noise). Every book keeps a positive margin, so a market never sums below 100%."""
    weights = [max(0.005, p * (1.0 + rng.uniform(-jitter, jitter))) for p in probs]
    w_sum = sum(weights)
    implied = _power_implied([w / w_sum for w in weights], overround)
    return [round(max(1.01, min(41.0, 1.0 / p)), 2) for p in implied]


def _logit(p: float) -> float:
    p = min(max(p, 1e-9), 1.0 - 1e-9)
    return math.log(p / (1.0 - p))


def _expit(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _poisson_over(mean: float, line: float) -> float:
    """P(X > line) for X ~ Poisson(mean)."""
    k_max = int(math.floor(line))
    term = math.exp(-mean)
    p_under = 0.0
    for k in range(k_max + 1):
        if k > 0:
            term *= mean / k
        p_under += term
    return min(max(1.0 - p_under, 0.0), 1.0)


def _records_for_model(history: list[dict[str, Any]], limit: int = 20) -> list[dict[str, Any]]:
    """Most recent first, like the bot's player history loader."""
    return list(reversed(history[-limit:]))


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def _store_setting(db: Session, key: str, value: str, now: datetime) -> None:
    row = db.query(BotSetting).filter(BotSetting.key == key).first()
    if row is None:
        db.add(BotSetting(key=key, value=value, updated_at=now))
    else:
        row.value = value
        row.updated_at = now


def _backup_non_demo_data(db: Session, now: datetime) -> Path | None:
    """Copy the SQLite file aside before a rebuild deletes leagues that are not the demo's.

    Older versions wrote live data to the same file as the demo, so a database carried over
    from them may hold real fixtures, odds and paper bets. Returns the copy's path, or None
    when the file only holds demo data (or is not a file).
    """
    if (
        db.query(League.id)
        .filter(League.external_id.is_(None) | ~League.external_id.like("mock_%"))
        .first()
        is None
    ):
        return None
    bind = db.get_bind()
    database = bind.url.database if bind.url.get_backend_name() == "sqlite" else None
    if not database or database == ":memory:":
        return None
    source = Path(database).resolve()
    target = source.with_name(f"{source.stem}.backup-{now:%Y%m%d-%H%M%S}{source.suffix}")
    raw = bind.raw_connection()
    try:
        dest = sqlite3.connect(str(target))
        try:
            raw.driver_connection.backup(dest)
        finally:
            dest.close()
    finally:
        raw.close()
    logger.warning(
        "The demo database held data that was not the demo's; copied it to %s before rebuilding.",
        target,
    )
    return target


def _wipe(db: Session, keep_settings: bool) -> None:
    models: list[Any] = [
        PaperBet,
        ValueBet,
        ModelPrediction,
        OddsSnapshot,
        PlayerMatchStat,
        Match,
        Player,
        Team,
        League,
    ]
    if not keep_settings:
        models.append(BotSetting)
    for model in models:
        db.query(model).delete(synchronize_session=False)
    db.flush()


def seed_database(
    db: Session,
    force_reset: bool = False,
    keep_settings: bool = False,
    now: datetime | None = None,
) -> None:
    """Build the demo database (seed=42): real 2026/27 clubs and squads, simulated matches.

    Runs under the bot's cycle lock, so a scheduled scan never reads a half-built demo.
    """
    with cycle_lock:
        _seed_database(db, force_reset=force_reset, keep_settings=keep_settings, now=now)


def _seed_database(
    db: Session,
    force_reset: bool,
    keep_settings: bool,
    now: datetime | None,
) -> None:
    if not force_reset and db.query(League).count() > 0:
        return
    backup: Path | None = None
    if force_reset:
        backup = _backup_non_demo_data(db, datetime.now(timezone.utc))
        _wipe(db, keep_settings=keep_settings)

    rng = random.Random(42)
    ref = load_reference()
    now = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    today = now.date()

    for key, val in DEFAULT_SETTINGS.items():
        if db.query(BotSetting).filter(BotSetting.key == key).first() is None:
            db.add(BotSetting(key=key, value=val, updated_at=now))
    _store_setting(db, MOCK_DATASET_KEY, mock_dataset_version(), now)
    _store_setting(db, MOCK_SEEDED_AT_KEY, now.isoformat(), now)
    if backup is not None:
        _store_setting(db, MOCK_BACKUP_KEY, str(backup), now)
    db.flush()
    # The bot's own model and staking in the demo follow the user's parameters (kept across
    # rebuilds); the simulated "truth" and the bookmakers' prices do not depend on them.
    cfg = get_settings_dict(db)

    fridays = matchday_fridays(now)
    sim_teams_by_league: dict[int, list[SimTeam]] = {}
    league_objs: list[tuple[League, RefLeague]] = []
    sim_by_team: dict[int, SimTeam] = {}

    # 1. Leagues, clubs and real squads -------------------------------------------------
    for ref_league in ref.leagues:
        total_gf = sum(t.gf for t in ref_league.teams)
        total_gp = sum(t.gp for t in ref_league.teams)
        goals_per_team_game = total_gf / max(1, total_gp)
        avg_home = 2.0 * goals_per_team_game * HOME_GOAL_SHARE
        avg_away = 2.0 * goals_per_team_game * (1.0 - HOME_GOAL_SHARE)
        league = League(
            external_id=f"mock_league:{ref_league.key}",
            name=ref_league.name,
            country=ref_league.country,
            season=ref.season,
            avg_home_goals=avg_home,
            avg_away_goals=avg_away,
            dixon_coles_rho=cfg["dixon_coles_rho"],
            updated_at=now,
        )
        db.add(league)
        db.flush()
        league_objs.append((league, ref_league))
        sims: list[SimTeam] = []
        for ref_team in ref_league.teams:
            team = Team(
                external_id=f"mock_team:{ref_league.key}:{ref_team.short_name}",
                league_id=league.id,
                name=ref_team.name,
                short_name=ref_team.short_name,
                crest_url=None,
                elo_rating=1500.0,
            )
            db.add(team)
            db.flush()
            n0 = 3.0
            attack = ((ref_team.gf + n0 * goals_per_team_game) / (ref_team.gp + n0)) / goals_per_team_game
            defense = ((ref_team.ga + n0 * goals_per_team_game) / (ref_team.gp + n0)) / goals_per_team_game
            covered = ref_team.squad_matches
            scale = FINISHED_MATCHDAYS / covered
            squad: list[SimPlayer] = []
            for idx, rp in enumerate(ref_team.players, start=1):
                player = Player(
                    external_id=f"mock_player:{ref_league.key}:{ref_team.short_name}:{idx}",
                    team_id=team.id,
                    name=rp.name,
                    position=rp.position,
                    age=_age_today(rp.age, ref.as_of, today),
                    photo_url=None,
                    jersey=rp.jersey,
                    nationality=rp.nationality,
                    availability=rp.availability,
                    status_note=rp.status_note,
                    in_squad=True,
                )
                db.add(player)
                squad.append(
                    SimPlayer(
                        player=player,
                        ref=rp,
                        position=rp.position,
                        starts_target=rp.starts * scale if rp.availability != "injured" else 0.0,
                        subs_target=rp.sub_apps * scale if rp.availability != "injured" else 0.0,
                        rates=_player_rates(rp),
                    )
                )
            db.flush()
            shots = sum(p.shots for p in ref_team.players)
            subs = sum(p.sub_apps for p in ref_team.players)
            sim = SimTeam(
                team=team,
                ref=ref_team,
                squad=squad,
                attack=attack,
                defense=defense,
                shots_per_match=max(7.0, shots / covered),
                subs_per_match=min(5.0, max(2.0, subs / covered)),
            )
            sims.append(sim)
            sim_by_team[team.id] = sim
        pairs = [(h, a) for h in sims for a in sims if h is not a]
        pairing = sum(h.attack * a.defense for h, a in pairs) / len(pairs)
        for sim in sims:
            sim.league_home_avg, sim.league_away_avg = avg_home, avg_away
            sim.pairing_factor = pairing
        sim_teams_by_league[league.id] = sims

    # 2. Fixtures, results and player lines ----------------------------------------------
    finished: list[Match] = []
    scheduled: list[Match] = []
    history: dict[int, list[dict[str, Any]]] = {}
    stat_rows: list[PlayerMatchStat] = []
    team_match_index: dict[int, int] = {}
    fixtures_by_league: dict[int, list[list[tuple[int, int]]]] = {}

    for league, ref_league in league_objs:
        sims = sim_teams_by_league[league.id]
        order = [s.team.id for s in sims]
        rng.shuffle(order)
        rounds = round_robin(order)
        fixtures_by_league[league.id] = rounds
        slots, std_offset = LEAGUE_CALENDAR[ref_league.key]
        # Stratified goal draws per club and venue (see _stratified_uniforms): each club's
        # scoring at home and away over the played half season stays close to what its real
        # strength implies, so neither a club's goals nor the league's home edge hang on luck.
        venue_games: dict[tuple[int, bool], int] = {}
        for md in range(1, FINISHED_MATCHDAYS + 1):
            for h_id, a_id in rounds[md - 1]:
                venue_games[(h_id, True)] = venue_games.get((h_id, True), 0) + 1
                venue_games[(a_id, False)] = venue_games.get((a_id, False), 0) + 1
        goal_u = {key: _stratified_uniforms(rng, n) for key, n in sorted(venue_games.items())}
        goal_u_next = {key: 0 for key in goal_u}

        def next_goal_uniform(team_id: int, at_home: bool) -> float:
            key = (team_id, at_home)
            value = goal_u[key][goal_u_next[key]]
            goal_u_next[key] += 1
            return value

        for md in range(1, FINISHED_MATCHDAYS + SCHEDULED_MATCHDAYS + 1):
            pairs = rounds[md - 1]
            slot_order = list(range(len(pairs)))
            rng.shuffle(slot_order)
            for pos, (h_id, a_id) in enumerate(pairs):
                day_off, hour, minute = slots[slot_order[pos] % len(slots)]
                kickoff = local_kickoff_to_utc(
                    fridays[md] + timedelta(days=day_off), hour, minute, std_offset
                )
                home, away = sim_by_team[h_id], sim_by_team[a_id]
                ext = f"mock_match:{ref_league.key}:md{md}:{home.ref.short_name}-{away.ref.short_name}"
                if md > FINISHED_MATCHDAYS:
                    match = Match(
                        external_id=ext,
                        league_id=league.id,
                        home_team_id=h_id,
                        away_team_id=a_id,
                        matchday=md,
                        kickoff_utc=kickoff,
                        status="SCHEDULED",
                    )
                    db.add(match)
                    scheduled.append(match)
                    continue

                lam_h, lam_a = true_lambdas(home, away)
                h_rows, h_tot = _simulate_side(
                    rng,
                    home,
                    team_match_index.get(h_id, 0),
                    lam_h,
                    team_reference_lambda(home),
                    goal_uniform=next_goal_uniform(h_id, True),
                )
                a_rows, a_tot = _simulate_side(
                    rng,
                    away,
                    team_match_index.get(a_id, 0),
                    lam_a,
                    team_reference_lambda(away),
                    goal_uniform=next_goal_uniform(a_id, False),
                )
                team_match_index[h_id] = team_match_index.get(h_id, 0) + 1
                team_match_index[a_id] = team_match_index.get(a_id, 0) + 1
                match = Match(
                    external_id=ext,
                    league_id=league.id,
                    home_team_id=h_id,
                    away_team_id=a_id,
                    matchday=md,
                    kickoff_utc=kickoff,
                    status="FINISHED",
                    home_goals=h_tot["goals"],
                    away_goals=a_tot["goals"],
                    home_xg=max(0.05, h_tot["xg"]),
                    away_xg=max(0.05, a_tot["xg"]),
                    home_shots=h_tot["shots"],
                    away_shots=a_tot["shots"],
                    home_shots_on_target=h_tot["sot"],
                    away_shots_on_target=a_tot["sot"],
                    home_corners=_poisson_draw(rng, 0.9 + 0.30 * h_tot["shots"]),
                    away_corners=_poisson_draw(rng, 0.9 + 0.30 * a_tot["shots"]),
                    home_yellow_cards=h_tot["yellow"],
                    away_yellow_cards=a_tot["yellow"],
                )
                db.add(match)
                db.flush()
                finished.append(match)
                for is_home, side, rows in ((True, home, h_rows), (False, away, a_rows)):
                    for row in rows:
                        sim_player: SimPlayer = row.pop("sim")
                        started = row.pop("started")
                        stat_rows.append(
                            PlayerMatchStat(
                                match_id=match.id,
                                player_id=sim_player.player.id,
                                team_id=side.team.id,
                                is_home=is_home,
                                **row,
                            )
                        )
                        history.setdefault(sim_player.player.id, []).append(
                            {
                                "match_id": match.id,
                                "kickoff_utc": kickoff,
                                "is_home": is_home,
                                "started": started,
                                **row,
                                # Same value the bot models and settles (any card).
                                "yellow_cards": row["yellow_cards"] + row["red_cards"],
                            }
                        )
    db.add_all(stat_rows)
    db.flush()

    # 3. Leak-free predictions for finished matchdays 6-15 (Brier / Log-Loss) ---------------
    strength_cache: dict[tuple[int, int], dict[str, Any]] = {}

    def strengths_before(league_id: int, matchday: int) -> dict[str, Any]:
        key = (league_id, matchday)
        if key not in strength_cache:
            first_kickoff = min(
                m.kickoff_utc for m in finished + scheduled
                if m.league_id == league_id and m.matchday == matchday
            )
            strength_cache[key] = compute_team_strengths(
                db, league_id, n0=cfg["bayesian_prior_n0"], before_dt=first_kickoff
            )
        return strength_cache[key]

    predictions: dict[int, ModelPrediction] = {}
    for m in finished:
        if m.matchday < 6:
            continue
        st = strengths_before(m.league_id, m.matchday)
        h_s = st["teams"].get(m.home_team_id, {})
        a_s = st["teams"].get(m.away_team_id, {})
        lh_m, la_m = expected_goals_lambdas(
            float(h_s.get("attack_home", st["league_home_avg"])),
            float(h_s.get("defense_home", st["league_away_avg"])),
            float(a_s.get("attack_away", st["league_away_avg"])),
            float(a_s.get("defense_away", st["league_home_avg"])),
            float(st["league_home_avg"]),
            float(st["league_away_avg"]),
        )
        dc_out = football_poisson_model(lh_m, la_m, rho=cfg["dixon_coles_rho"], clamp_rho=True)
        pred = ModelPrediction(
            match_id=m.id,
            model_version="dc_poisson_v1",
            lambda_home=dc_out["lambda_home"],
            lambda_away=dc_out["lambda_away"],
            rho_used=dc_out["rho_used"],
            prob_home=dc_out["prob_home"],
            prob_draw=dc_out["prob_draw"],
            prob_away=dc_out["prob_away"],
            prob_over_15=dc_out["prob_over_15"],
            prob_over_25=dc_out["prob_over_25"],
            prob_under_25=dc_out["prob_under_25"],
            prob_over_35=dc_out["prob_over_35"],
            prob_btts_yes=dc_out["prob_btts_yes"],
            prob_btts_no=dc_out["prob_btts_no"],
            score_matrix_json=json.dumps(dc_out["score_matrix"]),
            calculated_at=m.kickoff_utc - timedelta(hours=1),
        )
        db.add(pred)
        predictions[m.id] = pred
    db.flush()

    # 4. Odds ----------------------------------------------------------------------------
    def match_lambdas(match: Match) -> tuple[float, float]:
        return true_lambdas(sim_by_team[match.home_team_id], sim_by_team[match.away_team_id])

    def key_players(team_id: int, before_md: int) -> list[SimPlayer]:
        """Two regular starters with the most shots per 90 (fit players only)."""
        side = sim_by_team[team_id]
        pool = []
        for sp in side.squad:
            if sp.position == "GK" or sp.player.availability == "injured":
                continue
            recs = [r for r in history.get(sp.player.id, []) if r["match_id"] in md_ids[before_md]]
            starts = sum(1 for r in recs if r["started"])
            if starts < max(3, int(0.5 * len(md_ids_list[before_md]))):
                continue
            mins = sum(r["minutes_played"] for r in recs)
            shots = sum(r["shots"] for r in recs)
            pool.append((shots / max(1.0, mins) * 90.0, sp))
        pool.sort(key=lambda x: (-x[0], x[1].player.id))
        return [sp for _, sp in pool[:2]]

    # Matches played before each matchday, for leak-free player histories.
    md_ids: dict[int, set[int]] = {}
    md_ids_list: dict[int, list[int]] = {}
    for md in range(1, FINISHED_MATCHDAYS + SCHEDULED_MATCHDAYS + 1):
        ids = [m.id for m in finished if m.matchday < md]
        md_ids[md] = set(ids)
        md_ids_list[md] = sorted({m.matchday for m in finished if m.matchday < md})

    def prop_model_prob(
        sp: SimPlayer, match: Match, market: str, line: float, strengths: dict[str, Any]
    ) -> float | None:
        """What the bot's own prop model said before kick-off (used for demo paper bets)."""
        stat_key = PLAYER_PROP_MARKET_STAT[market]
        recs = [r for r in history.get(sp.player.id, []) if r["match_id"] in md_ids[match.matchday]]
        if not recs:
            return None
        model_recs = _records_for_model(recs)
        opp_f, ven_f = compute_player_prop_factors(match, sp.player, stat_key, strengths)
        out = predict_player_prop(
            match_records=model_recs,
            stat_key=stat_key,
            lines=[line],
            opponent_factor=opp_f,
            venue_factor=ven_f,
            prior_n0=cfg["bayesian_prior_n0"],
            expected_minutes=expected_minutes_from_records(model_recs),
        )
        return float(out["lines"][str(float(line))]["prob_over"])

    def prop_market_prob(
        sp: SimPlayer, match: Match, market: str, line: float, misprice: float = 1.0
    ) -> float | None:
        """Fair "over" probability the bookmakers price: what the simulation really expects
        of the player, never the bot's model (so the model can disagree). ``misprice`` scales
        the projection, for a soft book whose line is stale."""
        recs = [r for r in history.get(sp.player.id, []) if r["match_id"] in md_ids[match.matchday]]
        minutes = expected_minutes_from_records(_records_for_model(recs))
        if minutes is None:
            return None
        if market == "PLAYER_CARDS":
            return min(0.95, true_card_probability(sp, minutes) * misprice)
        is_home = sp.player.team_id == match.home_team_id
        lam_h, lam_a = match_lambdas(match)
        mean = true_prop_mean(
            sp,
            PLAYER_PROP_MARKET_STAT[market],
            minutes,
            lam_h if is_home else lam_a,
            team_reference_lambda(sim_by_team[sp.player.team_id]),
        )
        if mean is None or mean <= 0.0:
            return None
        return _poisson_over(mean * misprice, line)

    def shots_line(sp: SimPlayer, matchday: int) -> float:
        recs = [r for r in history.get(sp.player.id, []) if r["match_id"] in md_ids[matchday]]
        mean = sum(r["shots"] for r in recs) / max(1, len(recs))
        return 2.5 if mean >= 3.0 else (1.5 if mean >= 1.4 else 0.5)

    odds_rows: list[OddsSnapshot] = []
    # Closing lines (Pinnacle for match markets, US books for props) on matchdays 11-15.
    closing_props: dict[tuple[int, int, str, float], dict[str, float]] = {}
    for m in finished:
        if m.matchday < 11:
            continue
        lam_h, lam_a = match_lambdas(m)
        dc = football_poisson_model(lam_h, lam_a, rho=-0.10, clamp_rho=True)
        close_ts = m.kickoff_utc - timedelta(minutes=10)
        for market, line, sels, probs in (
            ("1X2", None, ("HOME", "DRAW", "AWAY"), [dc["prob_home"], dc["prob_draw"], dc["prob_away"]]),
            ("OU_2.5", 2.5, ("OVER", "UNDER"), [dc["prob_over_25"], dc["prob_under_25"]]),
            ("BTTS", None, ("YES", "NO"), [dc["prob_btts_yes"], dc["prob_btts_no"]]),
        ):
            for sel, odd in zip(sels, _priced_odds(probs, 1.028, rng, jitter=0.012)):
                odds_rows.append(
                    OddsSnapshot(
                        match_id=m.id, bookmaker="Pinnacle", market=market, selection=sel,
                        line=line, odd_decimal=odd, captured_at=close_ts, is_closing_line=True,
                    )
                )
        st = strengths_before(m.league_id, m.matchday)
        for team_id in (m.home_team_id, m.away_team_id):
            for sp in key_players(team_id, m.matchday):
                for market, line in (("PLAYER_SHOTS", shots_line(sp, m.matchday)), ("PLAYER_SOT", 0.5)):
                    fair = prop_market_prob(sp, m, market, line)
                    p_model = prop_model_prob(sp, m, market, line, st)
                    if fair is None or p_model is None or not (0.04 < fair < 0.96):
                        continue
                    book, overround = PROP_BOOKMAKERS[0]
                    over_odd, under_odd = _priced_odds([fair, 1.0 - fair], overround, rng, 0.02)
                    closing_props[(m.id, sp.player.id, market, line)] = {
                        "OVER": over_odd, "UNDER": under_odd, "p_model": p_model,
                    }
                    for sel, odd in (("OVER", over_odd), ("UNDER", under_odd)):
                        odds_rows.append(
                            OddsSnapshot(
                                match_id=m.id, player_id=sp.player.id, bookmaker=book,
                                market=market, selection=sel, line=line, odd_decimal=odd,
                                captured_at=close_ts, is_closing_line=True,
                            )
                        )

    # Current prices for the two upcoming matchdays (with a few soft-book mispricings).
    snap_time = now - timedelta(minutes=30)
    def match_markets(lam_h: float, lam_a: float) -> list[tuple[str, float | None, tuple[str, ...], list[float]]]:
        dc = football_poisson_model(lam_h, lam_a, rho=-0.10, clamp_rho=True)
        return [
            ("1X2", None, ("HOME", "DRAW", "AWAY"), [dc["prob_home"], dc["prob_draw"], dc["prob_away"]]),
            ("OU_1.5", 1.5, ("OVER", "UNDER"), [dc["prob_over_15"], dc["prob_under_15"]]),
            ("OU_2.5", 2.5, ("OVER", "UNDER"), [dc["prob_over_25"], dc["prob_under_25"]]),
            ("OU_3.5", 3.5, ("OVER", "UNDER"), [dc["prob_over_35"], dc["prob_under_35"]]),
            ("BTTS", None, ("YES", "NO"), [dc["prob_btts_yes"], dc["prob_btts_no"]]),
        ]

    for m in scheduled:
        lam_h, lam_a = match_lambdas(m)
        for book, overround in BOOKMAKERS:
            book_lh, book_la = lam_h, lam_a
            if book in SOFT_BOOKMAKERS and rng.random() < 0.15:
                # A soft book that has not moved its line: its goal expectations are off.
                book_lh *= rng.uniform(0.86, 1.14)
                book_la *= rng.uniform(0.86, 1.14)
            for market, line, sels, probs in match_markets(book_lh, book_la):
                for sel, odd in zip(sels, _priced_odds(probs, overround, rng, 0.012)):
                    odds_rows.append(
                        OddsSnapshot(
                            match_id=m.id, bookmaker=book, market=market, selection=sel,
                            line=line, odd_decimal=odd, captured_at=snap_time,
                            is_closing_line=False,
                        )
                    )
        for team_id in (m.home_team_id, m.away_team_id):
            for sp in key_players(team_id, m.matchday):
                specs = [("PLAYER_SHOTS", shots_line(sp, m.matchday)), ("PLAYER_SOT", 0.5)]
                if sp.rates["yellow"] >= 0.18:
                    specs.append(("PLAYER_CARDS", 0.5))
                for market, line in specs:
                    fair = prop_market_prob(sp, m, market, line)
                    if fair is None or not (0.05 < fair < 0.95):
                        continue
                    for book, overround in PROP_BOOKMAKERS:
                        book_fair = fair
                        if book in SOFT_PROP_BOOKMAKERS and rng.random() < 0.20:
                            # Soft US books are slow to update player projections.
                            stale = prop_market_prob(sp, m, market, line, rng.uniform(0.8, 1.2))
                            if stale is not None:
                                book_fair = min(0.97, max(0.03, stale))
                        prices = _priced_odds([book_fair, 1.0 - book_fair], overround, rng, 0.02)
                        for sel, odd in zip(("OVER", "UNDER"), prices):
                            odds_rows.append(
                                OddsSnapshot(
                                    match_id=m.id, player_id=sp.player.id, bookmaker=book,
                                    market=market, selection=sel, line=line, odd_decimal=odd,
                                    captured_at=snap_time, is_closing_line=False,
                                )
                            )
    db.add_all(odds_rows)
    db.flush()

    # 5. ~60 settled paper bets on matchdays 11-15, placed only where the bot would have bet ---
    # Each bet is decided on the market as it was when it was placed (6-35 h before kick-off),
    # not on the closing line: the line then moves on its own, so CLV can go either way.
    min_ev = cfg["min_ev_threshold"]
    max_ev = cfg["max_ev_cap"]
    weight = cfg["model_weight"]
    closing_match: dict[tuple[int, str, str], float] = {}
    for snap in odds_rows:
        if snap.is_closing_line and snap.player_id is None:
            closing_match[(snap.match_id, snap.market, snap.selection)] = snap.odd_decimal
    stats_by_match_player = {(r.match_id, r.player_id): r for r in stat_rows}

    candidates: list[dict[str, Any]] = []
    for m in finished:
        pred = predictions.get(m.id)
        if m.matchday < 11 or pred is None:
            continue
        for market, sels, model_probs in (
            ("1X2", ("HOME", "DRAW", "AWAY"), (pred.prob_home, pred.prob_draw, pred.prob_away)),
            ("OU_2.5", ("OVER", "UNDER"), (pred.prob_over_25, pred.prob_under_25)),
            ("BTTS", ("YES", "NO"), (pred.prob_btts_yes, pred.prob_btts_no)),
        ):
            closes = [closing_match.get((m.id, market, s)) for s in sels]
            if any(c is None for c in closes):
                continue
            fair_mkt = remove_vig([float(c) for c in closes], method="power")["fair_probs"]
            for sel, p_model, close_odd, p_mkt in zip(sels, model_probs, closes, fair_mkt):
                candidates.append(
                    {"match": m, "market": market, "selection": sel, "line": 2.5 if market == "OU_2.5" else None,
                     "player_id": None, "p_model": float(p_model), "p_mkt": float(p_mkt),
                     "close": float(close_odd), "books": [b for b, _ in BOOKMAKERS]}
                )
    for (match_id, player_id, market, line), prices in closing_props.items():
        m = next(x for x in finished if x.id == match_id)
        fair_mkt = remove_vig([prices["OVER"], prices["UNDER"]], method="power")["fair_probs"]
        candidates.append(
            {"match": m, "market": market, "selection": "OVER", "line": line,
             "player_id": player_id, "p_model": prices["p_model"], "p_mkt": float(fair_mkt[0]),
             "close": prices["OVER"], "books": [b for b, _ in PROP_BOOKMAKERS]}
        )

    picks: list[dict[str, Any]] = []
    for cand in candidates:
        is_prop = cand["player_id"] is not None
        # The no-vig market at placement: the closing view minus the line movement still to come.
        move_sd = PROP_LINE_MOVE_SD if is_prop else LINE_MOVE_SD
        p_open = _expit(_logit(cand["p_mkt"]) + rng.gauss(0.0, move_sd))
        # Every book's price then (its margin, its own error and, at soft books, sometimes a
        # line it has not moved yet, as on the radar); the bot takes the best one, ties going
        # to the first bookmaker by name.
        soft_books, stale_chance, stale_max = (
            (SOFT_PROP_BOOKMAKERS, 0.20, PROP_STALE_LINE_MAX)
            if is_prop
            else (SOFT_BOOKMAKERS, 0.15, STALE_LINE_MAX)
        )
        best_book, taken = "", 0.0
        for book, overround in sorted(PROP_BOOKMAKERS if is_prop else BOOKMAKERS):
            error = rng.gauss(0.0, BOOK_PRICE_SD)
            if book in soft_books and rng.random() < stale_chance:
                error += rng.uniform(-stale_max, stale_max)
            price = round(math.exp(error) / (p_open * overround), 2)
            if price > taken:
                best_book, taken = book, price
        if taken <= 1.01:
            continue
        p_bot = blend_with_market(min(max(cand["p_model"], 1e-6), 1 - 1e-6), p_open, weight)
        ev = p_bot * taken - 1.0
        market_edge = p_open * taken > 1.0 or not cfg["require_market_edge"]
        if min_ev <= ev <= max_ev and market_edge:
            picks.append({**cand, "taken": taken, "book": best_book, "p_bot": p_bot, "ev": ev})
    picks.sort(key=lambda c: (c["match"].kickoff_utc, c["match"].id, c["market"], c["selection"], c["player_id"] or 0))
    if len(picks) > 60:
        picks = rng.sample(picks, 60)
        picks.sort(key=lambda c: (c["match"].kickoff_utc, c["match"].id))

    bankroll = cfg["virtual_bankroll_initial"]
    for idx, pk in enumerate(picks):
        m: Match = pk["match"]
        hg, ag = int(m.home_goals or 0), int(m.away_goals or 0)
        market, sel, line = pk["market"], pk["selection"], pk["line"]
        status = "LOST"
        if market == "1X2":
            actual = "HOME" if hg > ag else ("DRAW" if hg == ag else "AWAY")
            status = "WON" if sel == actual else "LOST"
        elif market == "OU_2.5":
            total = hg + ag
            status = "WON" if (total > 2.5) == (sel == "OVER") else "LOST"
        elif market == "BTTS":
            both = hg > 0 and ag > 0
            status = "WON" if both == (sel == "YES") else "LOST"
        else:
            row = stats_by_match_player.get((m.id, pk["player_id"]))
            if row is None or row.minutes_played <= 0:
                status = "VOID"
            else:
                # The value a bet settles on (cards: yellow or red), as in the live bot.
                value = player_stat_value(row, PLAYER_PROP_MARKET_STAT[market])
                status = "WON" if value > float(line) else "LOST"
        kelly = max(0.0, (pk["p_bot"] * pk["taken"] - 1.0) / (pk["taken"] - 1.0))
        stake_share = min(cfg["kelly_fraction"] * kelly, cfg["max_stake_pct"])
        stake = round(max(0.5, stake_share * bankroll), 2)
        profit = stake * (pk["taken"] - 1.0) if status == "WON" else (-stake if status == "LOST" else 0.0)
        db.add(
            PaperBet(
                value_bet_id=None,
                match_id=m.id,
                player_id=pk["player_id"],
                market=market,
                selection=sel,
                line=line,
                bookmaker=pk["book"],
                odd_taken=pk["taken"],
                closing_odd=pk["close"],
                prob_bot=pk["p_bot"],
                stake_units=stake,
                status=status,
                profit_units=round(profit, 4),
                is_auto_bot=idx % 3 == 0,
                placed_at=m.kickoff_utc - timedelta(hours=6 + (idx % 30)),
                settled_at=m.kickoff_utc + timedelta(hours=2),
            )
        )
    db.commit()

    # 6. Elo from results, scheduled predictions and value bets (same code as the live bot) ---
    run_bot_cycle(db)


def ensure_mock_dataset(db: Session, now: datetime | None = None) -> str | None:
    """Seed the demo if missing, outdated or stale. Returns why it was (re)built, or None.

    * ``empty``: first start.
    * ``outdated``: the bundled squads or the simulation changed since the DB was built.
    * ``stale``: the demo's "upcoming" matches are already in the past.
    Bot settings chosen by the user are kept; demo paper bets are rebuilt with the rest.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if db.query(League).count() == 0:
        seed_database(db, now=now)
        return "empty"
    stored = db.query(BotSetting.value).filter(BotSetting.key == MOCK_DATASET_KEY).scalar()
    if stored != mock_dataset_version():
        seed_database(db, force_reset=True, keep_settings=True, now=now)
        return "outdated"
    next_kickoff = (
        db.query(func.min(Match.kickoff_utc)).filter(Match.status == "SCHEDULED").scalar()
    )
    if next_kickoff is None:
        seed_database(db, force_reset=True, keep_settings=True, now=now)
        return "stale"
    if next_kickoff.tzinfo is None:
        next_kickoff = next_kickoff.replace(tzinfo=timezone.utc)
    if next_kickoff <= now:
        seed_database(db, force_reset=True, keep_settings=True, now=now)
        return "stale"
    return None
