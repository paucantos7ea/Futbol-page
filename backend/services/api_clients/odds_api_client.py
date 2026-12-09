"""Bookmaker odds ingestion adapter for The Odds API v4 (100% Football).

Free plan: 500 credits/month (this app stops at 480). Costs, per The Odds API docs:
- /v4/sports/{sport}/odds: markets x regions (h2h,totals in eu = 2 credits per league).
- /v4/sports/{sport}/events/{id}/odds: markets *returned* x regions (empty answers are free).
Soccer player props are only offered by US bookmakers and only through the per-event endpoint.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import League, Match, OddsSnapshot, Player
from backend.services.api_clients.base import BaseFootballClient
from backend.services.api_clients.ingest_utils import (
    normalize_name,
    parse_iso_utc,
    team_name_similarity,
)
from backend.services.cache_guard import TTL_ODDS, credits_used_this_month

logger = logging.getLogger(__name__)

# The Odds API sport key -> league name used in SQLite.
FOOTBALL_SPORT_KEYS: dict[str, str] = {
    "soccer_spain_la_liga": "LaLiga",
    "soccer_epl": "Premier League",
}
FEATURED_MARKETS: tuple[str, ...] = ("h2h", "totals")
PROP_MARKET_MAP: dict[str, str] = {
    "player_shots": "PLAYER_SHOTS",
    "player_shots_on_target": "PLAYER_SOT",
    "player_to_receive_card": "PLAYER_CARDS",
}
# Only spend credits on leagues with a fixture in this window.
ODDS_LOOKAHEAD_DAYS = 7
# Max distance between The Odds API commence_time and our kickoff to call it the same match.
MAX_KICKOFF_GAP = timedelta(hours=36)
MIN_TEAM_SIMILARITY = 0.6
TTL_PROPS_WITH_LINES = 48 * 3600
TTL_PROPS_EMPTY = 6 * 3600


def _normalize_team_name(name: str) -> str:
    """Kept for backward compatibility: compact accent-free lowercase key."""
    return normalize_name(name).replace(" ", "")


def _csv(raw: str) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


@dataclass
class OddsSyncReport:
    """Summary of one odds ingestion run, shown in Control del Bot."""

    snapshots_inserted: int = 0
    events_matched: int = 0
    events_unmatched: list[str] = field(default_factory=list)
    prop_events_fetched: int = 0
    prop_snapshots_inserted: int = 0
    credits_spent: int = 0
    remaining_reported: int | None = None
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        if message and message not in self.errors and len(self.errors) < 10:
            self.errors.append(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "snapshots_inserted": self.snapshots_inserted,
            "events_matched": self.events_matched,
            "events_unmatched": list(self.events_unmatched[:10]),
            "prop_events_fetched": self.prop_events_fetched,
            "prop_snapshots_inserted": self.prop_snapshots_inserted,
            "credits_spent": self.credits_spent,
            "remaining_reported": self.remaining_reported,
            "errors": list(self.errors),
            "notes": list(self.notes),
        }


def match_event_to_match(event: dict[str, Any], candidates: list[Match]) -> Match | None:
    """Find our fixture for a The Odds API event using team-name similarity and kickoff time."""
    home_raw = str(event.get("home_team") or "")
    away_raw = str(event.get("away_team") or "")
    commence = parse_iso_utc(event.get("commence_time"))
    best: tuple[float, float, Match] | None = None
    for m in candidates:
        if commence is not None:
            kickoff = m.kickoff_utc if m.kickoff_utc.tzinfo else m.kickoff_utc.replace(tzinfo=timezone.utc)
            gap = abs((kickoff - commence).total_seconds())
            if gap > MAX_KICKOFF_GAP.total_seconds():
                continue
        else:
            gap = 0.0
        home_name = m.home_team.name if m.home_team is not None else ""
        away_name = m.away_team.name if m.away_team is not None else ""
        sim_home = team_name_similarity(home_raw, home_name)
        sim_away = team_name_similarity(away_raw, away_name)
        if sim_home < MIN_TEAM_SIMILARITY or sim_away < MIN_TEAM_SIMILARITY:
            continue
        score = sim_home + sim_away
        if best is None or score > best[0] or (score == best[0] and gap < best[1]):
            best = (score, gap, m)
    return best[2] if best is not None else None


# Generational suffixes that bookmakers add or drop ("Vinicius Jr." vs "Vinícius Júnior").
_NAME_SUFFIXES = frozenset({"jr", "junior", "sr", "senior", "ii", "iii", "iv"})


def _player_tokens(name: str) -> list[str]:
    tokens = [t for t in normalize_name(name).split() if t not in _NAME_SUFFIXES]
    return tokens or normalize_name(name).split()


_Candidates = list[tuple[Player, list[str]]]


def _exact_name(target: list[str], candidates: _Candidates) -> list[Player]:
    return [p for p, toks in candidates if toks == target]


def _contained_name(target: list[str], candidates: _Candidates) -> list[Player]:
    """Extra middle names or second surnames on one side ("Fermin Lopez Marin" / "Fermín López")."""
    if len(target) < 2:
        return []
    target_set = set(target)
    return [
        p
        for p, toks in candidates
        if len(toks) >= 2 and (set(toks) <= target_set or target_set <= set(toks))
    ]


def _initial_and_surname(target: list[str], candidates: _Candidates) -> list[Player]:
    """Same surname and first initial ("Dani Carvajal" / "Daniel Carvajal"), never surname alone."""
    if len(target) < 2:
        return []
    return [
        p
        for p, toks in candidates
        if len(toks) >= 2 and toks[-1] == target[-1] and toks[0][:1] == target[0][:1]
    ]


def _one_word_name(target: list[str], candidates: _Candidates) -> list[Player]:
    """The bookmaker gives one word ("Mbappe"): any squad name containing it."""
    if len(target) != 1:
        return []
    return [p for p, toks in candidates if target[0] in toks]


def _single_name_player(target: list[str], candidates: _Candidates) -> list[Player]:
    """Single-name players ("Pedri", "Rodrygo") listed with a full name by the bookmaker."""
    if len(target) < 2:
        return []
    target_set = set(target)
    return [p for p, toks in candidates if len(toks) == 1 and toks[0] in target_set]


_NAME_RULES = (
    _exact_name,
    _contained_name,
    _initial_and_surname,
    _one_word_name,
    _single_name_player,
)


def match_player_by_name(name: str, players: list[Player]) -> Player | None:
    """Match a bookmaker player name to the two squads of a fixture.

    Rules from strictest to loosest: exact name, names containing each other, first initial +
    surname, a one-word name, and single-name players. Each rule is tried on the current squads
    and then on every player (one who left the club is only found by a strict rule before a
    loose rule can pick a team-mate). Accents, letters such as "ø" and suffixes such as "Jr."
    are ignored; a surname alone never decides, and an ambiguous name matches nobody.
    """
    target = _player_tokens(name)
    if not target:
        return None
    current = [(p, _player_tokens(p.name)) for p in players if p.in_squad is not False]
    everyone = [(p, _player_tokens(p.name)) for p in players]
    for rule in _NAME_RULES:
        for pool in (current, everyone):
            found = rule(target, [(p, toks) for p, toks in pool if toks])
            if len(found) == 1:
                return found[0]
            if len(found) > 1:
                return None  # two players fit: never guess
    return None


class OddsApiClient(BaseFootballClient):
    """Adapter for The Odds API v4 (featured h2h/totals + optional per-event player props)."""

    cost_header = "x-requests-last"
    remaining_header = "x-requests-remaining"
    # Known Odds API event ids per (db_url, sport_key) -> {match_id: (odds_event_id, commence_utc)}
    # so player props can refresh on their own 6h/48h TTL even while featured /odds is cached.
    _cached_prop_targets: dict[tuple[str, str], dict[int, tuple[str, datetime]]] = {}

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = settings.THE_ODDS_API_KEY.strip()
        super().__init__(
            provider="the_odds_api",
            base_url="https://api.the-odds-api.com",
            transport=transport,
        )

    def sync_odds(self, db: Session) -> int:
        """Backward-compatible entrypoint: number of snapshots inserted."""
        report = self.sync(db, OddsSyncReport())
        return report.snapshots_inserted + report.prop_snapshots_inserted

    def sync(self, db: Session, report: OddsSyncReport) -> OddsSyncReport:
        """Fetch EU bookmaker odds (and US player props) for LaLiga & EPL fixtures."""
        if not self.api_key:
            report.notes.append(
                "Sin THE_ODDS_API_KEY: en live el radar no tendrá cuotas hasta que la añadas."
            )
            return report

        now = datetime.now(timezone.utc)
        regions = _csv(settings.ODDS_REGIONS) or ["eu"]
        featured_ttl = max(TTL_ODDS, int(float(settings.ODDS_REFRESH_HOURS) * 3600))

        for sport_key, league_name in FOOTBALL_SPORT_KEYS.items():
            league = db.query(League).filter(League.name == league_name).first()
            if league is None:
                continue
            # Pre-match prices only: in-play odds are not stored (they would also spoil the
            # closing line, which is the last price captured before kickoff).
            candidates = (
                db.query(Match)
                .filter(
                    Match.league_id == league.id,
                    Match.status == "SCHEDULED",
                    Match.kickoff_utc <= now + timedelta(days=ODDS_LOOKAHEAD_DAYS),
                    Match.kickoff_utc >= now - timedelta(hours=3),
                )
                .all()
            )
            if not candidates:
                report.notes.append(
                    f"{league_name}: sin partidos en los próximos {ODDS_LOOKAHEAD_DAYS} días; "
                    "no se gastan créditos."
                )
                continue

            result = self._guarded_request(
                db,
                f"/v4/sports/{sport_key}/odds",
                params={
                    "apiKey": self.api_key,
                    "regions": ",".join(regions),
                    "markets": ",".join(FEATURED_MARKETS),
                    "oddsFormat": "decimal",
                },
                ttl_seconds=featured_ttl,
                credits=len(FEATURED_MARKETS) * len(regions),
                cache_params={
                    "regions": ",".join(regions),
                    "markets": ",".join(FEATURED_MARKETS),
                },
            )
            self._account(report, result)
            db_key = (str(db.get_bind().url), sport_key)
            if result.status == "cached":
                known = self._cached_prop_targets.get(db_key, {})
                cand_by_id = {m.id: m for m in candidates}
                horizon = now + timedelta(hours=settings.ODDS_PROPS_HOURS_AHEAD)
                cached_targets = [
                    (ev_id, cand_by_id[mid])
                    for mid, (ev_id, commence) in known.items()
                    if mid in cand_by_id and now <= commence <= horizon
                ]
                if settings.odds_player_props_enabled and cached_targets:
                    self._sync_player_props(db, sport_key, cached_targets, report, now)
                continue
            if result.status == "quota":
                report.notes.append(
                    f"{league_name}: créditos de The Odds API en pausa para no pasar de 480/mes."
                )
                continue
            if not result.ok or not isinstance(result.payload, list):
                report.add_error(f"The Odds API {league_name}: {result.error}")
                continue

            prop_targets: list[tuple[str, Match]] = []
            sport_known = self._cached_prop_targets.setdefault(db_key, {})
            for event in result.payload:
                if not isinstance(event, dict):
                    continue
                commence = parse_iso_utc(event.get("commence_time"))
                if commence is not None and commence <= now:
                    continue  # already started: in-play prices are skipped
                match = match_event_to_match(event, candidates)
                if match is None:
                    label = f"{event.get('home_team')} - {event.get('away_team')}"
                    if label not in report.events_unmatched:
                        report.events_unmatched.append(label)
                    continue
                report.events_matched += 1
                for bookie in event.get("bookmakers", []) or []:
                    bookie_name = str(bookie.get("title") or bookie.get("key") or "Unknown")
                    for mkt in bookie.get("markets", []) or []:
                        report.snapshots_inserted += self._ingest_market_outcomes(
                            db=db,
                            match=match,
                            home_raw=str(event.get("home_team") or ""),
                            away_raw=str(event.get("away_team") or ""),
                            bookie_name=bookie_name,
                            mkt_key=str(mkt.get("key") or ""),
                            outcomes=mkt.get("outcomes", []) or [],
                            captured_at=now,
                        )
                if event.get("id") and commence is not None:
                    sport_known[match.id] = (str(event["id"]), commence)
                    if now <= commence <= now + timedelta(hours=settings.ODDS_PROPS_HOURS_AHEAD):
                        prop_targets.append((str(event["id"]), match))
            db.commit()

            if settings.odds_player_props_enabled and prop_targets:
                self._sync_player_props(db, sport_key, prop_targets, report, now)

        if report.events_unmatched:
            report.notes.append(
                "Partidos de The Odds API sin emparejar (revisa nombres): "
                + ", ".join(report.events_unmatched[:5])
            )
        return report

    def _account(self, report: OddsSyncReport, result: Any) -> None:
        if result.status not in {"cached", "quota"}:
            report.credits_spent += int(result.credits_used or 0)
        remaining = (result.headers or {}).get("x-requests-remaining")
        if remaining is not None:
            try:
                report.remaining_reported = int(float(remaining))
            except ValueError:
                pass

    # ------------------------------------------------------------------ player props
    def _sync_player_props(
        self,
        db: Session,
        sport_key: str,
        targets: list[tuple[str, Match]],
        report: OddsSyncReport,
        now: datetime,
    ) -> None:
        regions = _csv(settings.ODDS_PROPS_REGIONS) or ["us"]
        markets = [m for m in _csv(settings.ODDS_PROPS_MARKETS) if m in PROP_MARKET_MAP]
        if not markets:
            return
        budget = max(0, int(settings.ODDS_PROPS_MONTHLY_BUDGET))
        estimate = len(markets) * len(regions)

        def ttl_for(payload: Any) -> int:
            has_lines = isinstance(payload, dict) and any(
                (b or {}).get("markets") for b in payload.get("bookmakers", []) or []
            )
            return TTL_PROPS_WITH_LINES if has_lines else TTL_PROPS_EMPTY

        for event_id, match in targets:
            spent_on_props = credits_used_this_month(db, self.provider, "/events/")
            if spent_on_props + estimate > budget:
                report.notes.append(
                    f"Player props: presupuesto mensual de {budget} créditos agotado."
                )
                return
            result = self._guarded_request(
                db,
                f"/v4/sports/{sport_key}/events/{event_id}/odds",
                params={
                    "apiKey": self.api_key,
                    "regions": ",".join(regions),
                    "markets": ",".join(markets),
                    "oddsFormat": "decimal",
                },
                ttl_seconds=TTL_PROPS_WITH_LINES,
                credits=estimate,
                cache_params={"regions": ",".join(regions), "markets": ",".join(markets)},
                ttl_for_payload=ttl_for,
            )
            self._account(report, result)
            if result.status == "cached":
                continue
            if result.status == "quota":
                report.notes.append("Player props: créditos en pausa para no pasar de 480/mes.")
                return
            if not result.ok or not isinstance(result.payload, dict):
                report.add_error(f"The Odds API props {event_id}: {result.error}")
                continue
            report.prop_events_fetched += 1
            report.prop_snapshots_inserted += self._ingest_player_props(
                db, match, result.payload, now
            )
            db.commit()

    def _ingest_player_props(
        self,
        db: Session,
        match: Match,
        payload: dict[str, Any],
        captured_at: datetime,
    ) -> int:
        players = (
            db.query(Player)
            .filter(Player.team_id.in_([match.home_team_id, match.away_team_id]))
            .all()
        )
        if not players:
            return 0
        resolved: dict[str, Player | None] = {}
        count = 0
        for bookie in payload.get("bookmakers", []) or []:
            bookie_name = str(bookie.get("title") or bookie.get("key") or "Unknown")
            for mkt in bookie.get("markets", []) or []:
                market_code = PROP_MARKET_MAP.get(str(mkt.get("key") or ""))
                if market_code is None:
                    continue
                for out in mkt.get("outcomes", []) or []:
                    price = out.get("price")
                    if not isinstance(price, (int, float)) or price <= 1.0:
                        continue
                    player_name = str(out.get("description") or "")
                    if player_name not in resolved:
                        resolved[player_name] = match_player_by_name(player_name, players)
                    player = resolved[player_name]
                    if player is None:
                        continue
                    side = str(out.get("name") or "").strip().upper()
                    if market_code == "PLAYER_CARDS":
                        selection = {"YES": "OVER", "NO": "UNDER"}.get(side, side)
                        line_val = 0.5
                    else:
                        selection = side
                        point = out.get("point")
                        if not isinstance(point, (int, float)):
                            continue
                        line_val = float(point)
                    if selection not in {"OVER", "UNDER"}:
                        continue
                    db.add(
                        OddsSnapshot(
                            match_id=match.id,
                            player_id=player.id,
                            bookmaker=bookie_name,
                            market=market_code,
                            selection=selection,
                            line=line_val,
                            odd_decimal=float(price),
                            captured_at=captured_at,
                            is_closing_line=False,
                        )
                    )
                    count += 1
        return count

    # ------------------------------------------------------------------ featured markets
    def _ingest_market_outcomes(
        self,
        db: Session,
        match: Match,
        home_raw: str,
        away_raw: str,
        bookie_name: str,
        mkt_key: str,
        outcomes: list[dict[str, Any]],
        captured_at: datetime,
    ) -> int:
        count = 0
        if mkt_key == "h2h":
            for out in outcomes:
                price = out.get("price")
                name = str(out.get("name") or "")
                if not isinstance(price, (int, float)) or price <= 1.0:
                    continue
                if name.strip().lower() == "draw":
                    sel = "DRAW"
                elif _normalize_team_name(name) == _normalize_team_name(home_raw):
                    sel = "HOME"
                elif _normalize_team_name(name) == _normalize_team_name(away_raw):
                    sel = "AWAY"
                else:
                    continue
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker=bookie_name,
                        market="1X2",
                        selection=sel,
                        line=None,
                        odd_decimal=float(price),
                        captured_at=captured_at,
                        is_closing_line=False,
                    )
                )
                count += 1
        elif mkt_key == "totals":
            for out in outcomes:
                price = out.get("price")
                point = out.get("point")
                name = str(out.get("name") or "").strip().upper()
                if (
                    not isinstance(price, (int, float))
                    or price <= 1.0
                    or not isinstance(point, (int, float))
                    or name not in {"OVER", "UNDER"}
                ):
                    continue
                line_val = float(point)
                # Only half-goal lines: Asian quarter lines (2.25, 2.75) settle differently.
                if abs((line_val * 2.0) % 2.0 - 1.0) > 1e-9:
                    continue
                market_code = f"OU_{line_val:.1f}"
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker=bookie_name,
                        market=market_code,
                        selection=name,
                        line=line_val,
                        odd_decimal=float(price),
                        captured_at=captured_at,
                        is_closing_line=False,
                    )
                )
                count += 1
        return count
