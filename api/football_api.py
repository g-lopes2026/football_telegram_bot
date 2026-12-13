"""Implementação para a API-Football v3 (api-sports.io).

O transporte HTTP é injetável (`transport`) para facilitar testes e troca de biblioteca.
Por padrão usa httpx, importado somente quando necessário.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Awaitable, Callable, Optional

from api.base import FootballProvider, Match, ProviderError, RateLimitReached

log = logging.getLogger(__name__)

# (status_http, json) <- (url, params, headers)
Transport = Callable[[str, dict, dict], Awaitable[tuple[int, dict]]]

STAT_MAP = {
    "Ball Possession": "possession",
    "Total Shots": "shots",
    "Shots on Goal": "shots_on_target",
    "Corner Kicks": "corners",
    "Yellow Cards": "yellow_cards",
    "Red Cards": "red_cards",
    "Fouls": "fouls",
}


def _num(value) -> Optional[float]:
    """Converte '60%', 5, '5' em float; None/'' viram None (dado ausente, nunca zero inventado)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().rstrip("%")
    try:
        return float(text)
    except ValueError:
        return None


def parse_match(item: dict) -> Match:
    try:
        fx, lg, teams, goals = item["fixture"], item["league"], item["teams"], item.get("goals", {})
        status = fx.get("status", {})
        return Match(
            fixture_id=int(fx["id"]),
            league_id=int(lg["id"]),
            league_name=str(lg.get("name", "?")),
            home=str(teams["home"]["name"]),
            away=str(teams["away"]["name"]),
            home_id=int(teams["home"]["id"]),
            away_id=int(teams["away"]["id"]),
            kickoff=str(fx.get("date", "")),
            status=str(status.get("short", "")),
            minute=status.get("elapsed"),
            goals_home=goals.get("home"),
            goals_away=goals.get("away"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderError(f"Resposta inválida do provedor: {exc!r}") from exc


def parse_stats(response: list, home_id: int, away_id: int) -> dict:
    """Achata a resposta de /fixtures/statistics. Retorna {} se não houver estatísticas."""
    out: dict = {}
    for entry in response or []:
        team_id = (entry.get("team") or {}).get("id")
        prefix = "home" if team_id == home_id else "away" if team_id == away_id else None
        if prefix is None:
            continue
        for stat in entry.get("statistics") or []:
            key = STAT_MAP.get(stat.get("type"))
            value = _num(stat.get("value"))
            if key and value is not None:
                out[f"{prefix}_{key}"] = value
    if "home_corners" in out and "away_corners" in out:
        out["total_corners"] = out["home_corners"] + out["away_corners"]
    return out


async def _httpx_transport(url: str, params: dict, headers: dict) -> tuple[int, dict]:
    import httpx  # import tardio

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Erro de conexão: {type(exc).__name__}") from exc
        try:
            body = resp.json()
        except ValueError:
            body = {}
        return resp.status_code, body


class ApiFootballProvider(FootballProvider):
    name = "API-Football (api-sports.io)"

    def __init__(self, api_key: str, base_url: str = "https://v3.football.api-sports.io",
                 daily_limit: int = 100, transport: Optional[Transport] = None,
                 retries: int = 2, backoff: float = 1.0):
        self._key = api_key
        self._base = base_url.rstrip("/")
        self._limit = daily_limit
        self._transport = transport or _httpx_transport
        self._retries = retries
        self._backoff = backoff
        self._day = date.today()
        self._used = 0

    @property
    def requests_used_today(self) -> int:
        self._roll_day()
        return self._used

    def _roll_day(self):
        if self._day != date.today():
            self._day, self._used = date.today(), 0

    async def _get(self, path: str, params: dict) -> list:
        self._roll_day()
        if self._used >= self._limit:
            raise RateLimitReached(f"Limite diário configurado ({self._limit}) atingido")
        headers = {"x-apisports-key": self._key}  # a chave nunca é registrada em log
        last_error: Optional[Exception] = None
        for attempt in range(self._retries + 1):
            try:
                self._used += 1
                status, body = await self._transport(f"{self._base}{path}", params, headers)
            except ProviderError as exc:
                last_error = exc
            else:
                if status == 429:
                    raise RateLimitReached("Provedor respondeu 429 (limite de requisições)")
                if status >= 500:
                    last_error = ProviderError(f"Provedor indisponível (HTTP {status})")
                elif status >= 400:
                    raise ProviderError(f"Erro HTTP {status} do provedor")
                else:
                    errors = body.get("errors") if isinstance(body, dict) else None
                    if errors:
                        text = str(errors)
                        if "limit" in text.lower() or "rate" in text.lower():
                            raise RateLimitReached(text)
                        raise ProviderError(f"Erro retornado pela API: {text}")
                    if not isinstance(body, dict) or not isinstance(body.get("response"), list):
                        raise ProviderError("Resposta sem o campo 'response'")
                    return body["response"]
            if attempt < self._retries:
                await asyncio.sleep(self._backoff * (2 ** attempt))
        raise ProviderError(f"Falha após {self._retries + 1} tentativas: {last_error}")

    async def fixtures_by_date(self, day: str) -> list[Match]:
        return [parse_match(i) for i in await self._get("/fixtures", {"date": day})]

    async def live_fixtures(self) -> list[Match]:
        return [parse_match(i) for i in await self._get("/fixtures", {"live": "all"})]

    async def get_fixture(self, fixture_id: int) -> Optional[Match]:
        items = await self._get("/fixtures", {"id": fixture_id})
        return parse_match(items[0]) if items else None

    async def fixture_stats(self, match: Match) -> dict:
        items = await self._get("/fixtures/statistics", {"fixture": match.fixture_id})
        return parse_stats(items, match.home_id, match.away_id)

    async def team_form(self, team_id: int, last: int = 5) -> Optional[dict]:
        items = await self._get("/fixtures", {"team": team_id, "last": last})
        gf = ga = n = 0
        for it in items:
            if (it.get("fixture", {}).get("status", {}).get("short")) not in {"FT", "AET", "PEN"}:
                continue
            goals, teams = it.get("goals", {}), it.get("teams", {})
            if goals.get("home") is None or goals.get("away") is None:
                continue
            is_home = (teams.get("home") or {}).get("id") == team_id
            gf += goals["home"] if is_home else goals["away"]
            ga += goals["away"] if is_home else goals["home"]
            n += 1
        if n == 0:
            return None
        return {"games": n, "goals_for_avg": gf / n, "goals_against_avg": ga / n}
