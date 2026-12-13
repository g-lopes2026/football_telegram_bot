"""Interface do provedor de dados. Para trocar de API, implemente FootballProvider."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


class ProviderError(Exception):
    """Falha ao consultar o provedor (rede, resposta inválida, erro da API)."""


class RateLimitReached(ProviderError):
    """Limite de requisições (diário ou por minuto) atingido."""


@dataclass
class Match:
    fixture_id: int
    league_id: int
    league_name: str
    home: str
    away: str
    home_id: int
    away_id: int
    kickoff: str            # ISO 8601 como veio da API
    status: str             # código curto do provedor: NS, 1H, HT, 2H, FT...
    minute: Optional[int] = None
    goals_home: Optional[int] = None
    goals_away: Optional[int] = None

    @property
    def is_live(self) -> bool:
        return self.status in {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "INT"}

    @property
    def is_scheduled(self) -> bool:
        return self.status in {"NS", "TBD"}


class FootballProvider(ABC):
    name: str = "provedor"

    @abstractmethod
    async def fixtures_by_date(self, day: str) -> list[Match]:
        """Partidas de uma data (YYYY-MM-DD)."""

    @abstractmethod
    async def live_fixtures(self) -> list[Match]:
        """Partidas em andamento."""

    @abstractmethod
    async def get_fixture(self, fixture_id: int) -> Optional[Match]:
        """Uma partida pelo ID, ou None."""

    @abstractmethod
    async def fixture_stats(self, match: Match) -> dict:
        """Estatísticas OBSERVADAS achatadas, ex.: {'home_possession': 60.0, ...}.
        Retorna {} quando o provedor não tem estatísticas."""

    @abstractmethod
    async def team_form(self, team_id: int, last: int = 5) -> Optional[dict]:
        """{'games': n, 'goals_for_avg': x, 'goals_against_avg': y} ou None se indisponível."""
