"""Bookmaker odds ingestion adapter for The Odds API v4 (100% Football)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Match, OddsSnapshot, Team
from backend.services.api_clients.base import BaseFootballClient
from backend.services.cache_guard import TTL_ODDS

logger = logging.getLogger(__name__)

FOOTBALL_SPORT_KEYS: tuple[str, ...] = (
    "soccer_spain_la_liga",
    "soccer_epl",
)


def _normalize_team_name(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


class OddsApiClient(BaseFootballClient):
    """Adapter for The Odds API v4 (regions=eu, markets=h2h,totals)."""

    def __init__(self) -> None:
        self.api_key = settings.THE_ODDS_API_KEY.strip()
        super().__init__(
            provider="the_odds_api",
            base_url="https://api.the-odds-api.com",
        )

    def sync_odds(self, db: Session) -> int:
        """Fetch EU bookmaker odds for LaLiga & EPL and store OddsSnapshot rows."""
        if not self.api_key:
            logger.info("THE_ODDS_API_KEY is empty; skipping live odds sync.")
            return 0

        scheduled_matches = (
            db.query(Match)
            .filter(Match.status == "SCHEDULED")
            .all()
        )
        if not scheduled_matches:
            return 0

        team_map = {t.id: t.name for t in db.query(Team).all()}
        match_lookup: dict[tuple[str, str], Match] = {}
        for m in scheduled_matches:
            h_name = _normalize_team_name(team_map.get(m.home_team_id, ""))
            a_name = _normalize_team_name(team_map.get(m.away_team_id, ""))
            if h_name and a_name:
                match_lookup[(h_name, a_name)] = m

        inserted = 0
        now = datetime.now(timezone.utc)
        for sport_key in FOOTBALL_SPORT_KEYS:
            endpoint = f"/v4/sports/{sport_key}/odds"
            payload = self._guarded_get(
                db,
                endpoint,
                params={
                    "apiKey": self.api_key,
                    "regions": "eu",
                    "markets": "h2h,totals",
                    "oddsFormat": "decimal",
                },
                ttl_seconds=TTL_ODDS,
                credits=1,
            )
            if not isinstance(payload, list):
                continue

            for event in payload:
                home_raw = str(event.get("home_team") or "")
                away_raw = str(event.get("away_team") or "")
                match = match_lookup.get(
                    (_normalize_team_name(home_raw), _normalize_team_name(away_raw))
                )
                if match is None:
                    continue

                for bookie in event.get("bookmakers", []) or []:
                    bookie_name = str(bookie.get("title") or bookie.get("key") or "Unknown")
                    for mkt in bookie.get("markets", []) or []:
                        mkt_key = str(mkt.get("key") or "")
                        outcomes = mkt.get("outcomes", []) or []
                        inserted += self._ingest_market_outcomes(
                            db=db,
                            match=match,
                            home_raw=home_raw,
                            away_raw=away_raw,
                            bookie_name=bookie_name,
                            mkt_key=mkt_key,
                            outcomes=outcomes,
                            captured_at=now,
                        )
        if inserted > 0:
            db.commit()
        return inserted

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
                if _normalize_team_name(name) == _normalize_team_name(home_raw):
                    sel = "HOME"
                elif _normalize_team_name(name) == _normalize_team_name(away_raw):
                    sel = "AWAY"
                elif name.lower() == "draw":
                    sel = "DRAW"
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
