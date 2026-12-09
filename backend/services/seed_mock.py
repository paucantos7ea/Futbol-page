"""Deterministic mock dataset generator for LaLiga & Premier League (seed=42)."""

from __future__ import annotations

import json
import math
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from backend.config import settings
from backend.core.math_engine import expected_goals_lambdas, football_poisson_model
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
    compute_team_strengths,
    run_bot_cycle,
)

# 20 LaLiga clubs (2025/2026) with (name, short_name, elo)
LALIGA_TEAMS: tuple[tuple[str, str, float], ...] = (
    ("Real Madrid", "RMA", 1775.0),
    ("FC Barcelona", "BAR", 1760.0),
    ("Atlético de Madrid", "ATM", 1705.0),
    ("Athletic Club", "ATH", 1645.0),
    ("Villarreal", "VIL", 1625.0),
    ("Real Sociedad", "RSO", 1615.0),
    ("Real Betis", "BET", 1595.0),
    ("Sevilla", "SEV", 1560.0),
    ("Girona", "GIR", 1575.0),
    ("Valencia", "VAL", 1535.0),
    ("Celta de Vigo", "CEL", 1520.0),
    ("Osasuna", "OSA", 1515.0),
    ("Mallorca", "MLL", 1500.0),
    ("Getafe", "GET", 1485.0),
    ("Rayo Vallecano", "RAY", 1480.0),
    ("Espanyol", "ESP", 1445.0),
    ("Alavés", "ALA", 1440.0),
    ("Las Palmas", "LPA", 1425.0),
    ("Leganés", "LEG", 1395.0),
    ("Valladolid", "VLL", 1375.0),
)

# 20 Premier League clubs (2025/2026) with (name, short_name, elo)
PREMIER_LEAGUE_TEAMS: tuple[tuple[str, str, float], ...] = (
    ("Manchester City", "MCI", 1780.0),
    ("Arsenal", "ARS", 1765.0),
    ("Liverpool", "LIV", 1755.0),
    ("Chelsea", "CHE", 1685.0),
    ("Aston Villa", "AVL", 1650.0),
    ("Newcastle United", "NEW", 1640.0),
    ("Tottenham Hotspur", "TOT", 1630.0),
    ("Manchester United", "MUN", 1610.0),
    ("Brighton", "BHA", 1595.0),
    ("West Ham", "WHU", 1555.0),
    ("Crystal Palace", "CRY", 1530.0),
    ("Fulham", "FUL", 1525.0),
    ("Brentford", "BRE", 1520.0),
    ("Bournemouth", "BOU", 1515.0),
    ("Nottingham Forest", "NFO", 1510.0),
    ("Everton", "EVE", 1470.0),
    ("Wolverhampton", "WOL", 1465.0),
    ("Leicester City", "LEI", 1430.0),
    ("Ipswich Town", "IPS", 1390.0),
    ("Southampton", "SOU", 1365.0),
)

# Recognizable star players for clubs (position, name, age)
STAR_ROSTERS: dict[str, list[tuple[str, str, int]]] = {
    "Real Madrid": [
        ("GK", "Thibaut Courtois", 33),
        ("DEF", "Dani Carvajal", 33),
        ("DEF", "Antonio Rüdiger", 32),
        ("MID", "Jude Bellingham", 22),
        ("MID", "Federico Valverde", 27),
        ("FWD", "Kylian Mbappé", 26),
        ("FWD", "Vinícius Júnior", 25),
        ("FWD", "Rodrygo Goes", 24),
    ],
    "FC Barcelona": [
        ("GK", "Marc-André ter Stegen", 33),
        ("DEF", "Jules Koundé", 26),
        ("DEF", "Ronald Araújo", 26),
        ("MID", "Pedri González", 22),
        ("MID", "Gavi Páez", 21),
        ("FWD", "Lamine Yamal", 18),
        ("FWD", "Robert Lewandowski", 37),
        ("FWD", "Raphinha Dias", 28),
    ],
    "Atlético de Madrid": [
        ("GK", "Jan Oblak", 32),
        ("DEF", "José María Giménez", 30),
        ("MID", "Koke Resurrección", 33),
        ("MID", "Rodrigo De Paul", 31),
        ("FWD", "Antoine Griezmann", 34),
        ("FWD", "Julián Álvarez", 25),
    ],
    "Athletic Club": [
        ("GK", "Unai Simón", 28),
        ("DEF", "Dani Vivian", 26),
        ("MID", "Oihan Sancet", 25),
        ("FWD", "Nico Williams", 23),
        ("FWD", "Iñaki Williams", 31),
    ],
    "Villarreal": [
        ("MID", "Álex Baena", 24),
        ("FWD", "Gerard Moreno", 33),
        ("FWD", "Ayoze Pérez", 32),
    ],
    "Real Sociedad": [
        ("MID", "Martín Zubimendi", 26),
        ("FWD", "Mikel Oyarzabal", 28),
        ("FWD", "Takefusa Kubo", 24),
    ],
    "Real Betis": [
        ("MID", "Isco Alarcón", 33),
        ("MID", "Giovani Lo Celso", 29),
        ("FWD", "Vitor Roque", 20),
    ],
    "Manchester City": [
        ("GK", "Ederson Moraes", 32),
        ("DEF", "Rúben Dias", 28),
        ("DEF", "Josko Gvardiol", 23),
        ("MID", "Rodri Hernández", 29),
        ("MID", "Kevin De Bruyne", 34),
        ("MID", "Phil Foden", 25),
        ("FWD", "Erling Haaland", 25),
        ("FWD", "Savinho Moreira", 21),
    ],
    "Arsenal": [
        ("GK", "David Raya", 30),
        ("DEF", "William Saliba", 24),
        ("DEF", "Gabriel Magalhães", 27),
        ("MID", "Martin Ødegaard", 26),
        ("MID", "Declan Rice", 26),
        ("FWD", "Bukayo Saka", 24),
        ("FWD", "Kai Havertz", 26),
        ("FWD", "Gabriel Martinelli", 24),
    ],
    "Liverpool": [
        ("GK", "Alisson Becker", 33),
        ("DEF", "Virgil van Dijk", 34),
        ("DEF", "Trent Alexander-Arnold", 27),
        ("MID", "Alexis Mac Allister", 26),
        ("MID", "Dominik Szoboszlai", 25),
        ("FWD", "Mohamed Salah", 33),
        ("FWD", "Luis Díaz", 28),
        ("FWD", "Darwin Núñez", 26),
    ],
    "Chelsea": [
        ("DEF", "Levi Colwill", 22),
        ("MID", "Cole Palmer", 23),
        ("MID", "Enzo Fernández", 24),
        ("MID", "Moisés Caicedo", 23),
        ("FWD", "Nicolas Jackson", 24),
    ],
    "Aston Villa": [
        ("GK", "Emiliano Martínez", 33),
        ("MID", "Youri Tielemans", 28),
        ("MID", "Morgan Rogers", 23),
        ("FWD", "Ollie Watkins", 29),
    ],
    "Newcastle United": [
        ("MID", "Bruno Guimarães", 27),
        ("FWD", "Alexander Isak", 26),
        ("FWD", "Anthony Gordon", 24),
    ],
    "Tottenham Hotspur": [
        ("MID", "James Maddison", 28),
        ("FWD", "Son Heung-min", 33),
        ("FWD", "Dominic Solanke", 28),
    ],
    "Manchester United": [
        ("MID", "Bruno Fernandes", 31),
        ("MID", "Kobbie Mainoo", 20),
        ("FWD", "Marcus Rashford", 28),
        ("FWD", "Rasmus Højlund", 22),
    ],
}

SPANISH_FIRST = (
    "Álvaro", "Carlos", "Diego", "Sergio", "Pablo", "Javier", "Hugo", "Adrián",
    "Marcos", "Rubén", "Iván", "Óscar", "Raúl", "Mario", "Gonzalo", "Lucas",
    "Iker", "Unai", "Mateo", "Nicolás", "David", "Jorge", "Álex", "Pau",
)
SPANISH_LAST = (
    "García", "Martínez", "López", "Sánchez", "Pérez", "Gómez", "Fernández",
    "Ruiz", "Díaz", "Moreno", "Álvarez", "Romero", "Navarro", "Torres",
    "Domínguez", "Vázquez", "Ramos", "Gil", "Serrano", "Molina", "Blanco", "Suárez",
)

ENGLISH_FIRST = (
    "Jack", "Harry", "Oliver", "Liam", "Noah", "James", "George", "Charlie",
    "Jacob", "Thomas", "Alfie", "Ethan", "Daniel", "Callum", "Lewis", "Mason",
    "Ben", "Sam", "Ryan", "Owen", "Luke", "Nathan", "Adam", "Connor",
)
ENGLISH_LAST = (
    "Smith", "Jones", "Taylor", "Brown", "Wilson", "Evans", "Thomas", "Roberts",
    "Walker", "Wright", "Thompson", "White", "Edwards", "Hughes", "Green", "Hall",
    "Clark", "Harrison", "Ward", "Turner", "Mitchell", "Carter", "Phillips", "Cook",
)

BOOKMAKERS: tuple[tuple[str, float], ...] = (
    ("Pinnacle", 1.028),
    ("Betfair", 1.036),
    ("Bet365", 1.052),
    ("Unibet", 1.058),
)


def _poisson_draw(rng: random.Random, lam: float) -> int:
    """Draw a Poisson(lam) integer count using Knuth's algorithm."""
    if lam <= 0.0:
        return 0
    if lam > 25.0:
        # Normal-rounded fallback only for high-count events like passes
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    l_exp = math.exp(-lam)
    k = 0
    p = 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= l_exp:
            return k - 1


def _negbin_gamma_poisson_draw(rng: random.Random, mean: float, shape_k: float) -> int:
    """Draw an overdispersed discrete count via Gamma-Poisson mixture (Negative Binomial)."""
    if mean <= 0.0:
        return 0
    rate_scale = rng.gammavariate(shape_k, 1.0 / shape_k)
    return _poisson_draw(rng, mean * rate_scale)


def _circle_round_robin(team_ids: list[int]) -> list[list[tuple[int, int]]]:
    """Generate 19 balanced round-robin matchdays for 20 teams using the circle method."""
    n = len(team_ids)
    assert n % 2 == 0
    fixed = team_ids[0]
    rot = team_ids[1:]
    rounds: list[list[tuple[int, int]]] = []
    for r_idx in range(n - 1):
        arr = [fixed] + rot
        pairs: list[tuple[int, int]] = []
        for i in range(n // 2):
            t1 = arr[i]
            t2 = arr[n - 1 - i]
            if (r_idx + i) % 2 == 0:
                pairs.append((t1, t2))
            else:
                pairs.append((t2, t1))
        rounds.append(pairs)
        rot = [rot[-1]] + rot[:-1]
    return rounds


def _generate_squad_specs(
    team_name: str,
    country: str,
    rng: random.Random,
    used_names: set[str],
) -> list[tuple[str, str, int]]:
    """Build exact 14-player squad: 1 GK, 4 DEF, 5 MID, 4 FWD."""
    target_counts = {"GK": 1, "DEF": 4, "MID": 5, "FWD": 4}
    roster: list[tuple[str, str, int]] = []
    counts = {"GK": 0, "DEF": 0, "MID": 0, "FWD": 0}

    for pos, name, age in STAR_ROSTERS.get(team_name, []):
        if counts[pos] < target_counts[pos]:
            roster.append((pos, name, age))
            counts[pos] += 1
            used_names.add(name)

    firsts = SPANISH_FIRST if country == "Spain" else ENGLISH_FIRST
    lasts = SPANISH_LAST if country == "Spain" else ENGLISH_LAST

    for pos in ("GK", "DEF", "MID", "FWD"):
        while counts[pos] < target_counts[pos]:
            for _ in range(50):
                candidate = f"{rng.choice(firsts)} {rng.choice(lasts)}"
                if candidate not in used_names:
                    break
            else:
                candidate = f"{rng.choice(firsts)} {rng.choice(lasts)} {rng.randint(2, 99)}"
            used_names.add(candidate)
            age = rng.randint(24, 33) if pos == "GK" else rng.randint(19, 32)
            roster.append((pos, candidate, age))
            counts[pos] += 1

    return roster


def _odds_from_probs(
    probs: list[float],
    overround: float,
    rng: random.Random,
    jitter: float = 0.015,
) -> list[float]:
    """Convert fair probabilities to realistic decimal bookmaker odds with vig."""
    raw_weights = [
        max(0.015, p * (1.0 + rng.uniform(-jitter, jitter))) for p in probs
    ]
    w_sum = sum(raw_weights)
    norm_p = [w / w_sum for w in raw_weights]
    return [round(max(1.03, min(35.0, 1.0 / (p * overround))), 2) for p in norm_p]


def seed_database(db: Session, force_reset: bool = False) -> None:
    """Deterministically seed LaLiga & Premier League mock football data (seed=42)."""
    if not force_reset and db.query(League).count() > 0:
        return

    if force_reset:
        for model in (
            PaperBet,
            ValueBet,
            ModelPrediction,
            OddsSnapshot,
            PlayerMatchStat,
            Match,
            Player,
            Team,
            League,
            BotSetting,
        ):
            db.query(model).delete(synchronize_session=False)
        db.flush()

    rng = random.Random(42)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    # 1. Seed default BotSettings
    for key, val in DEFAULT_SETTINGS.items():
        db.add(BotSetting(key=key, value=val, updated_at=now))
    db.flush()

    # 2. Seed Leagues, Teams & Players
    league_specs = [
        {
            "external_id": "mock_league:laliga",
            "name": "LaLiga",
            "country": "Spain",
            "season": settings.season_label,
            "avg_home": 1.48,
            "avg_away": 1.14,
            "teams": LALIGA_TEAMS,
        },
        {
            "external_id": "mock_league:epl",
            "name": "Premier League",
            "country": "England",
            "season": settings.season_label,
            "avg_home": 1.56,
            "avg_away": 1.24,
            "teams": PREMIER_LEAGUE_TEAMS,
        },
    ]

    team_latent: dict[int, dict[str, float]] = {}
    players_by_team: dict[int, list[Player]] = {}
    player_prop_profiles: dict[int, dict[str, float]] = {}
    league_objs: list[League] = []
    league_teams: dict[int, list[Team]] = {}
    used_names: set[str] = set()

    for l_spec in league_specs:
        league = League(
            external_id=l_spec["external_id"],
            name=l_spec["name"],
            country=l_spec["country"],
            season=l_spec["season"],
            avg_home_goals=l_spec["avg_home"],
            avg_away_goals=l_spec["avg_away"],
            dixon_coles_rho=-0.10,
            updated_at=now,
        )
        db.add(league)
        db.flush()
        league_objs.append(league)
        league_teams[league.id] = []

        for idx, (t_name, t_short, elo) in enumerate(l_spec["teams"], start=1):
            team = Team(
                external_id=f"mock_team:{league.id}:{idx}",
                league_id=league.id,
                name=t_name,
                short_name=t_short,
                crest_url=None,
                elo_rating=elo,
            )
            db.add(team)
            db.flush()
            league_teams[league.id].append(team)

            # Derive coherent latent attack/defense rates from Elo
            elo_delta = (elo - 1550.0) / 400.0
            att_factor = max(0.65, min(1.55, 1.0 + 0.52 * elo_delta + rng.uniform(-0.04, 0.04)))
            def_factor = max(0.62, min(1.50, 1.0 - 0.45 * elo_delta + rng.uniform(-0.04, 0.04)))
            team_latent[team.id] = {
                "att_home": l_spec["avg_home"] * att_factor * 1.04,
                "def_home": l_spec["avg_away"] * def_factor * 0.94,
                "att_away": l_spec["avg_away"] * att_factor * 0.96,
                "def_away": l_spec["avg_home"] * def_factor * 1.06,
                "elo": elo,
            }

            squad_specs = _generate_squad_specs(t_name, l_spec["country"], rng, used_names)
            team_players: list[Player] = []
            pos_rank: dict[str, int] = {"GK": 0, "DEF": 0, "MID": 0, "FWD": 0}
            for p_idx, (pos, p_name, age) in enumerate(squad_specs, start=1):
                rank = pos_rank[pos]
                pos_rank[pos] += 1
                player = Player(
                    external_id=f"mock_player:{team.id}:{p_idx}",
                    team_id=team.id,
                    name=p_name,
                    position=pos,
                    age=age,
                    photo_url=None,
                )
                db.add(player)
                team_players.append(player)

                # Store latent prop profile after flush below
                team_boost = 0.85 + 0.30 * att_factor
                is_star = rank == 0 and pos in {"FWD", "MID"}
                star_mult = 1.28 if is_star else (1.05 if rank == 1 else 0.85)
                if pos == "FWD":
                    base_shots = rng.uniform(1.85, 2.75) * team_boost * star_mult
                    sot_ratio = rng.uniform(0.38, 0.48)
                    base_fouls = rng.uniform(0.7, 1.2)
                    base_yc = rng.uniform(0.10, 0.22)
                    passes = rng.uniform(18.0, 30.0)
                    tackles = rng.uniform(0.4, 1.0)
                elif pos == "MID":
                    base_shots = rng.uniform(1.05, 1.85) * team_boost * star_mult
                    sot_ratio = rng.uniform(0.32, 0.42)
                    base_fouls = rng.uniform(1.0, 1.7)
                    base_yc = rng.uniform(0.16, 0.30)
                    passes = rng.uniform(40.0, 65.0)
                    tackles = rng.uniform(1.4, 2.6)
                elif pos == "DEF":
                    base_shots = rng.uniform(0.30, 0.65) * team_boost
                    sot_ratio = rng.uniform(0.24, 0.35)
                    base_fouls = rng.uniform(0.9, 1.6)
                    base_yc = rng.uniform(0.16, 0.32)
                    passes = rng.uniform(42.0, 62.0)
                    tackles = rng.uniform(1.6, 2.8)
                else:  # GK
                    base_shots = 0.02
                    sot_ratio = 0.1
                    base_fouls = 0.08
                    base_yc = 0.04
                    passes = rng.uniform(22.0, 34.0)
                    tackles = 0.05

                player_prop_profiles[id(player)] = {
                    "base_shots": base_shots,
                    "sot_ratio": sot_ratio,
                    "base_fouls": base_fouls,
                    "base_yc": base_yc,
                    "passes": passes,
                    "tackles": tackles,
                    "is_starter": 1.0 if (pos == "GK" or rank < 3 or (pos == "MID" and rank < 4)) else 0.0,
                    "star_rank": float(rank),
                }

            db.flush()
            for pl in team_players:
                player_prop_profiles[pl.id] = player_prop_profiles.pop(id(pl))
            players_by_team[team.id] = team_players

    # 3. Generate 15 finished matchdays + 2 scheduled matchdays per league
    finished_matches: list[Match] = []
    scheduled_matches: list[Match] = []
    kickoff_hours = (13, 15, 17, 20)
    stat_rows_batch: list[PlayerMatchStat] = []
    match_key_players: dict[int, list[Player]] = {}

    for league in league_objs:
        teams = league_teams[league.id]
        team_ids = [t.id for t in teams]
        rounds = _circle_round_robin(team_ids)

        # Matchdays 1..15 FINISHED over past ~105 days
        for md_idx in range(15):
            matchday = md_idx + 1
            base_day = now - timedelta(days=(15 - md_idx) * 7)
            for m_pos, (h_id, a_id) in enumerate(rounds[md_idx]):
                day_offset = (m_pos % 3) - 1
                hour = kickoff_hours[m_pos % len(kickoff_hours)]
                kickoff = (base_day + timedelta(days=day_offset)).replace(
                    hour=hour, minute=0, second=0, microsecond=0
                )

                h_lat = team_latent[h_id]
                a_lat = team_latent[a_id]
                lam_h, lam_a = expected_goals_lambdas(
                    h_lat["att_home"],
                    h_lat["def_home"],
                    a_lat["att_away"],
                    a_lat["def_away"],
                    league.avg_home_goals,
                    league.avg_away_goals,
                )

                hg = _poisson_draw(rng, lam_h)
                ag = _poisson_draw(rng, lam_a)

                # Coherent team box score & xG
                h_xg = round(max(0.18, 0.55 * lam_h + 0.45 * hg + rng.uniform(-0.35, 0.45)), 2)
                a_xg = round(max(0.15, 0.55 * lam_a + 0.45 * ag + rng.uniform(-0.35, 0.45)), 2)
                h_corners = _poisson_draw(rng, 4.2 + 1.1 * lam_h)
                a_corners = _poisson_draw(rng, 3.6 + 1.0 * lam_a)

                match = Match(
                    external_id=f"mock_match:{league.id}:md{matchday}:{h_id}_{a_id}",
                    league_id=league.id,
                    home_team_id=h_id,
                    away_team_id=a_id,
                    matchday=matchday,
                    kickoff_utc=kickoff,
                    status="FINISHED",
                    home_goals=hg,
                    away_goals=ag,
                    home_xg=h_xg,
                    away_xg=a_xg,
                    home_shots=0,
                    away_shots=0,
                    home_shots_on_target=0,
                    away_shots_on_target=0,
                    home_corners=h_corners,
                    away_corners=a_corners,
                    home_yellow_cards=0,
                    away_yellow_cards=0,
                )
                db.add(match)
                db.flush()
                finished_matches.append(match)

                # Generate PlayerMatchStat for all 28 players in this match
                for is_home, tid, team_goals in ((True, h_id, hg), (False, a_id, ag)):
                    squad = players_by_team[tid]
                    starters = [p for p in squad if player_prop_profiles[p.id]["is_starter"] > 0.5]
                    subs = [p for p in squad if player_prop_profiles[p.id]["is_starter"] <= 0.5]
                    # Guarantee 11 starters (1 GK + 3 DEF + 4 MID + 3 FWD = 11)
                    if len(starters) > 11:
                        starters = starters[:11]
                    while len(starters) < 11 and subs:
                        starters.append(subs.pop(0))

                    # Allocate team goals across attacking/midfield players
                    attack_weights = []
                    for p in squad:
                        if p.position == "FWD":
                            w = 3.2 if p in starters else 1.2
                        elif p.position == "MID":
                            w = 1.6 if p in starters else 0.6
                        elif p.position == "DEF":
                            w = 0.25 if p in starters else 0.05
                        else:
                            w = 0.0
                        attack_weights.append(w)

                    goal_counts: dict[int, int] = {p.id: 0 for p in squad}
                    assist_counts: dict[int, int] = {p.id: 0 for p in squad}
                    for _ in range(team_goals):
                        scorer = rng.choices(squad, weights=attack_weights, k=1)[0]
                        goal_counts[scorer.id] += 1
                        if rng.random() < 0.72:
                            assist_pool = [p for p in squad if p.id != scorer.id and p.position != "GK"]
                            if assist_pool:
                                assist_w = [
                                    2.5 if p.position == "MID" else (1.8 if p.position == "FWD" else 0.5)
                                    for p in assist_pool
                                ]
                                assister = rng.choices(assist_pool, weights=assist_w, k=1)[0]
                                assist_counts[assister.id] += 1

                    t_shots = 0
                    t_sot = 0
                    t_yc = 0
                    for p in squad:
                        prof = player_prop_profiles[p.id]
                        is_st = p in starters
                        mins = rng.randint(72, 90) if is_st else rng.randint(15, 38)
                        min_scale = mins / 85.0

                        # Overdispersed Gamma-Poisson for shots & SOT so Negative Binomial triggers
                        lam_shots = prof["base_shots"] * min_scale
                        if p.position in {"FWD", "MID"}:
                            p_shots = _negbin_gamma_poisson_draw(rng, lam_shots, shape_k=2.2)
                        else:
                            p_shots = _poisson_draw(rng, lam_shots)
                        p_goals = goal_counts[p.id]
                        p_shots = max(p_shots, p_goals)

                        # SOT from Gamma-Poisson / Binomial + goals floor
                        lam_sot = p_shots * prof["sot_ratio"]
                        if p.position in {"FWD", "MID"} and lam_sot > 0.0:
                            p_sot = min(p_shots, _negbin_gamma_poisson_draw(rng, lam_sot, shape_k=2.4))
                        else:
                            p_sot = min(p_shots, _poisson_draw(rng, lam_sot))
                        p_sot = max(p_sot, p_goals)

                        p_fouls = _poisson_draw(rng, prof["base_fouls"] * min_scale)
                        p_yc = 1 if rng.random() < min(0.45, prof["base_yc"] * min_scale) else 0
                        p_rc = 1 if (p_yc == 1 and rng.random() < 0.03) else 0
                        p_passes = _poisson_draw(rng, prof["passes"] * min_scale)
                        p_tackles = _poisson_draw(rng, prof["tackles"] * min_scale)

                        t_shots += p_shots
                        t_sot += p_sot
                        t_yc += p_yc

                        stat_rows_batch.append(
                            PlayerMatchStat(
                                match_id=match.id,
                                player_id=p.id,
                                team_id=tid,
                                is_home=is_home,
                                minutes_played=mins,
                                goals=p_goals,
                                assists=assist_counts[p.id],
                                shots=p_shots,
                                shots_on_target=p_sot,
                                fouls_committed=p_fouls,
                                yellow_cards=p_yc,
                                red_cards=p_rc,
                                passes_completed=p_passes,
                                tackles=p_tackles,
                            )
                        )

                    if is_home:
                        match.home_shots = t_shots
                        match.home_shots_on_target = t_sot
                        match.home_yellow_cards = t_yc
                    else:
                        match.away_shots = t_shots
                        match.away_shots_on_target = t_sot
                        match.away_yellow_cards = t_yc

                # Closing odds snapshots on matchdays 11..15 for CLV tracking
                if matchday >= 11:
                    dc_res = football_poisson_model(lam_h, lam_a, rho=-0.10, clamp_rho=True)
                    close_ts = kickoff - timedelta(minutes=10)
                    p_1x2 = [dc_res["prob_home"], dc_res["prob_draw"], dc_res["prob_away"]]
                    o_1x2 = _odds_from_probs(p_1x2, 1.025, rng, jitter=0.01)
                    for sel, odd in zip(("HOME", "DRAW", "AWAY"), o_1x2):
                        db.add(
                            OddsSnapshot(
                                match_id=match.id,
                                bookmaker="Pinnacle",
                                market="1X2",
                                selection=sel,
                                line=None,
                                odd_decimal=odd,
                                captured_at=close_ts,
                                is_closing_line=True,
                            )
                        )
                    o_ou = _odds_from_probs(
                        [dc_res["prob_over_25"], dc_res["prob_under_25"]], 1.028, rng, jitter=0.01
                    )
                    for sel, odd in zip(("OVER", "UNDER"), o_ou):
                        db.add(
                            OddsSnapshot(
                                match_id=match.id,
                                bookmaker="Pinnacle",
                                market="OU_2.5",
                                selection=sel,
                                line=2.5,
                                odd_decimal=odd,
                                captured_at=close_ts,
                                is_closing_line=True,
                            )
                        )
                    o_btts = _odds_from_probs(
                        [dc_res["prob_btts_yes"], dc_res["prob_btts_no"]], 1.028, rng, jitter=0.01
                    )
                    for sel, odd in zip(("YES", "NO"), o_btts):
                        db.add(
                            OddsSnapshot(
                                match_id=match.id,
                                bookmaker="Pinnacle",
                                market="BTTS",
                                selection=sel,
                                line=None,
                                odd_decimal=odd,
                                captured_at=close_ts,
                                is_closing_line=True,
                            )
                        )

        # Matchdays 16 & 17 SCHEDULED over next +2 to +10 days
        for offset_idx, md_idx in enumerate((15, 16)):
            matchday = md_idx + 1
            base_day = now + timedelta(days=3 + offset_idx * 6)
            for m_pos, (h_id, a_id) in enumerate(rounds[md_idx]):
                day_offset = (m_pos % 3) - 1
                hour = kickoff_hours[m_pos % len(kickoff_hours)]
                kickoff = (base_day + timedelta(days=day_offset)).replace(
                    hour=hour, minute=0, second=0, microsecond=0
                )
                match = Match(
                    external_id=f"mock_match:{league.id}:md{matchday}:{h_id}_{a_id}",
                    league_id=league.id,
                    home_team_id=h_id,
                    away_team_id=a_id,
                    matchday=matchday,
                    kickoff_utc=kickoff,
                    status="SCHEDULED",
                )
                db.add(match)
                db.flush()
                scheduled_matches.append(match)

                # Select 4 key players per scheduled match (2 home, 2 away) for player prop odds
                h_stars = [
                    p
                    for p in players_by_team[h_id]
                    if p.position in {"FWD", "MID"} and player_prop_profiles[p.id]["star_rank"] <= 1
                ][:2]
                a_stars = [
                    p
                    for p in players_by_team[a_id]
                    if p.position in {"FWD", "MID"} and player_prop_profiles[p.id]["star_rank"] <= 1
                ][:2]
                match_key_players[match.id] = h_stars + a_stars

    db.add_all(stat_rows_batch)
    db.flush()

    # 4. Backfill ModelPredictions on finished matches (matchdays 6..15) for Brier/Log-Loss
    league_map = {lg.id: lg for lg in league_objs}
    strength_cache_md: dict[tuple[int, int], dict[str, Any]] = {}
    for m in finished_matches:
        if m.matchday < 6:
            continue
        cache_key = (m.league_id, m.matchday)
        if cache_key not in strength_cache_md:
            # Leak-free strengths using only matches before this matchday's earliest kickoff
            md_earliest = min(
                fm.kickoff_utc
                for fm in finished_matches
                if fm.league_id == m.league_id and fm.matchday == m.matchday
            )
            strength_cache_md[cache_key] = compute_team_strengths(
                db, m.league_id, n0=5.0, before_dt=md_earliest
            )
        st = strength_cache_md[cache_key]
        h_s = st["teams"].get(m.home_team_id, {})
        a_s = st["teams"].get(m.away_team_id, {})
        lh, la = expected_goals_lambdas(
            float(h_s.get("attack_home", st["league_home_avg"])),
            float(h_s.get("defense_home", st["league_away_avg"])),
            float(a_s.get("attack_away", st["league_away_avg"])),
            float(a_s.get("defense_away", st["league_home_avg"])),
            float(st["league_home_avg"]),
            float(st["league_away_avg"]),
        )
        dc_out = football_poisson_model(lh, la, rho=-0.10, clamp_rho=True)
        db.add(
            ModelPrediction(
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
                calculated_at=m.kickoff_utc - timedelta(hours=4),
            )
        )
    db.flush()

    # 5. Seed OddsSnapshots on all 40 scheduled matches (4 bookmakers + soft inefficiencies)
    odds_batch: list[OddsSnapshot] = []
    # Choose ~26 scheduled match indices & player props to receive soft-bookie EV+ mispricing
    inefficient_match_indices = {0, 2, 4, 6, 8, 11, 13, 15, 18, 20, 23, 25, 28, 31, 34, 37}
    for s_idx, match in enumerate(scheduled_matches):
        league = league_map[match.league_id]
        h_lat = team_latent[match.home_team_id]
        a_lat = team_latent[match.away_team_id]
        lam_h, lam_a = expected_goals_lambdas(
            h_lat["att_home"],
            h_lat["def_home"],
            a_lat["att_away"],
            a_lat["def_away"],
            league.avg_home_goals,
            league.avg_away_goals,
        )
        dc = football_poisson_model(lam_h, lam_a, rho=-0.10, clamp_rho=True)
        snap_time = now - timedelta(minutes=rng.randint(5, 45))

        match_markets = [
            ("1X2", None, ("HOME", "DRAW", "AWAY"), [dc["prob_home"], dc["prob_draw"], dc["prob_away"]]),
            ("OU_1.5", 1.5, ("OVER", "UNDER"), [dc["prob_over_15"], dc["prob_under_15"]]),
            ("OU_2.5", 2.5, ("OVER", "UNDER"), [dc["prob_over_25"], dc["prob_under_25"]]),
            ("OU_3.5", 3.5, ("OVER", "UNDER"), [dc["prob_over_35"], dc["prob_under_35"]]),
            ("BTTS", None, ("YES", "NO"), [dc["prob_btts_yes"], dc["prob_btts_no"]]),
        ]

        for mkt_name, line_val, selections, probs in match_markets:
            for bookie_name, overround in BOOKMAKERS:
                odds_vals = _odds_from_probs(probs, overround, rng, jitter=0.014)
                for sel_idx, (sel, odd_v) in enumerate(zip(selections, odds_vals)):
                    # Inject realistic soft-bookmaker EV+ inefficiencies (~10-16% boost)
                    if s_idx in inefficient_match_indices and bookie_name in {"Bet365", "Unibet"}:
                        if (mkt_name == "1X2" and sel_idx == s_idx % 3 and bookie_name == "Bet365") or (
                            mkt_name == "OU_2.5" and sel == "OVER" and s_idx % 2 == 0 and bookie_name == "Unibet"
                        ) or (
                            mkt_name == "BTTS" and sel == "YES" and s_idx % 3 == 0 and bookie_name == "Bet365"
                        ):
                            odd_v = round(odd_v * rng.uniform(1.11, 1.16), 2)

                    odds_batch.append(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker=bookie_name,
                            market=mkt_name,
                            selection=sel,
                            line=line_val,
                            odd_decimal=odd_v,
                            captured_at=snap_time,
                            is_closing_line=False,
                        )
                    )

        # Player props odds for key players in this match
        for p_idx, player in enumerate(match_key_players.get(match.id, [])):
            prof = player_prop_profiles[player.id]
            shots_mean = prof["base_shots"]
            sot_mean = shots_mean * prof["sot_ratio"]
            yc_prob = min(0.42, max(0.08, prof["base_yc"]))

            shot_line = 1.5 if shots_mean >= 1.7 else 0.5
            if shots_mean >= 2.5 and p_idx == 0:
                shot_line = 2.5

            # Approximate P(X > line) for realistic market pricing
            p_shots_over = min(0.84, max(0.18, 1.0 - sum(
                math.exp(-shots_mean) * (shots_mean ** k) / math.factorial(k)
                for k in range(int(math.floor(shot_line)) + 1)
            )))
            p_sot_over = min(0.80, max(0.20, 1.0 - math.exp(-sot_mean)))

            prop_specs = [
                ("PLAYER_SHOTS", shot_line, [p_shots_over, 1.0 - p_shots_over]),
                ("PLAYER_SOT", 0.5, [p_sot_over, 1.0 - p_sot_over]),
                ("PLAYER_CARDS", 0.5, [yc_prob, 1.0 - yc_prob]),
            ]
            for mkt_name, p_line, p_probs in prop_specs:
                for bookie_name, overround in BOOKMAKERS:
                    p_odds = _odds_from_probs(p_probs, overround + 0.01, rng, jitter=0.015)
                    for sel, odd_v in zip(("OVER", "UNDER"), p_odds):
                        if (
                            s_idx % 2 == 1
                            and p_idx == 0
                            and bookie_name in {"Bet365", "Unibet"}
                            and sel == "OVER"
                            and mkt_name in {"PLAYER_SHOTS", "PLAYER_SOT"}
                        ):
                            odd_v = round(odd_v * rng.uniform(1.12, 1.17), 2)
                        odds_batch.append(
                            OddsSnapshot(
                                match_id=match.id,
                                player_id=player.id,
                                bookmaker=bookie_name,
                                market=mkt_name,
                                selection=sel,
                                line=p_line,
                                odd_decimal=odd_v,
                                captured_at=snap_time,
                                is_closing_line=False,
                            )
                        )

    db.add_all(odds_batch)
    db.flush()

    # 6. Seed ~60 realistic settled PaperBets across matchdays 11..15
    md11_15_matches = [m for m in finished_matches if 11 <= m.matchday <= 15]
    rng.shuffle(md11_15_matches)

    closing_map: dict[tuple[int, str, str], float] = {}
    for snap in (
        db.query(OddsSnapshot)
        .filter(OddsSnapshot.is_closing_line.is_(True))
        .all()
    ):
        closing_map[(snap.match_id, snap.market, snap.selection)] = snap.odd_decimal

    pred_map = {
        pred.match_id: pred
        for pred in db.query(ModelPrediction)
        .filter(ModelPrediction.match_id.in_([m.id for m in md11_15_matches]))
        .all()
    }

    p_stat_lookup: dict[tuple[int, int], PlayerMatchStat] = {
        (st.match_id, st.player_id): st
        for st in db.query(PlayerMatchStat)
        .filter(PlayerMatchStat.match_id.in_([m.id for m in md11_15_matches]))
        .all()
    }

    paper_bets_batch: list[PaperBet] = []
    # Select 60 bets mixing 1X2, OU_2.5, BTTS, PLAYER_SHOTS, PLAYER_SOT
    for idx in range(60):
        m = md11_15_matches[idx % len(md11_15_matches)]
        pred = pred_map.get(m.id)
        if pred is None:
            continue
        hg = int(m.home_goals or 0)
        ag = int(m.away_goals or 0)
        bookie = rng.choice(["Bet365", "Pinnacle", "Betfair", "Unibet"])
        placed_at = m.kickoff_utc - timedelta(hours=rng.randint(4, 36))
        settled_at = m.kickoff_utc + timedelta(hours=2)

        slot = idx % 5
        player_id: int | None = None
        line_val: float | None = None

        if slot == 0:
            market = "1X2"
            # Pick model's favorite / best edge side
            best_sel = max(
                (("HOME", pred.prob_home), ("DRAW", pred.prob_draw), ("AWAY", pred.prob_away)),
                key=lambda x: x[1],
            )
            selection, prob_bot = best_sel
            close_odd = closing_map.get((m.id, "1X2", selection), max(1.15, 1.0 / max(prob_bot, 0.05)))
            actual_sel = "HOME" if hg > ag else ("DRAW" if hg == ag else "AWAY")
            won = selection == actual_sel
        elif slot == 1:
            market = "OU_2.5"
            line_val = 2.5
            selection = "OVER" if pred.prob_over_25 >= 0.50 else "UNDER"
            prob_bot = pred.prob_over_25 if selection == "OVER" else pred.prob_under_25
            close_odd = closing_map.get((m.id, "OU_2.5", selection), max(1.15, 1.0 / max(prob_bot, 0.05)))
            won = (hg + ag > 2.5) if selection == "OVER" else (hg + ag < 2.5)
        elif slot == 2:
            market = "BTTS"
            selection = "YES" if pred.prob_btts_yes >= 0.50 else "NO"
            prob_bot = pred.prob_btts_yes if selection == "YES" else pred.prob_btts_no
            close_odd = closing_map.get((m.id, "BTTS", selection), max(1.15, 1.0 / max(prob_bot, 0.05)))
            both = hg > 0 and ag > 0
            won = both if selection == "YES" else not both
        elif slot == 3:
            market = "PLAYER_SHOTS"
            line_val = 1.5
            cand_players = [
                p for p in players_by_team[m.home_team_id]
                if p.position == "FWD" and (m.id, p.id) in p_stat_lookup
            ]
            target_p = cand_players[0] if cand_players else players_by_team[m.home_team_id][-1]
            player_id = target_p.id
            selection = "OVER"
            prob_bot = 0.58
            close_odd = round(rng.uniform(1.65, 2.05), 2)
            st_row = p_stat_lookup.get((m.id, target_p.id))
            won = bool(st_row and st_row.shots > line_val)
        else:
            market = "PLAYER_SOT"
            line_val = 0.5
            cand_players = [
                p for p in players_by_team[m.away_team_id]
                if p.position == "FWD" and (m.id, p.id) in p_stat_lookup
            ]
            target_p = cand_players[0] if cand_players else players_by_team[m.away_team_id][-1]
            player_id = target_p.id
            selection = "OVER"
            prob_bot = 0.56
            close_odd = round(rng.uniform(1.68, 2.15), 2)
            st_row = p_stat_lookup.get((m.id, target_p.id))
            won = bool(st_row and st_row.shots_on_target > line_val)

        # Realistic positive/negative CLV mix leaning slightly positive (+2.5% avg CLV)
        clv_mult = rng.uniform(0.97, 1.08)
        odd_taken = round(max(1.12, close_odd * clv_mult), 2)
        stake = round(rng.uniform(1.0, 3.2), 2)
        status = "WON" if won else "LOST"
        profit = round(stake * (odd_taken - 1.0), 4) if won else -stake

        paper_bets_batch.append(
            PaperBet(
                value_bet_id=None,
                match_id=m.id,
                player_id=player_id,
                market=market,
                selection=selection,
                line=line_val,
                bookmaker=bookie,
                odd_taken=odd_taken,
                closing_odd=round(close_odd, 2),
                prob_bot=min(max(prob_bot, 0.05), 0.95),
                stake_units=stake,
                status=status,
                profit_units=profit,
                is_auto_bot=bool(idx % 3 == 0),
                placed_at=placed_at,
                settled_at=settled_at,
            )
        )

    db.add_all(paper_bets_batch)
    db.commit()

    # 7. Populate scheduled ModelPredictions & ValueBets immediately
    run_bot_cycle(db)
