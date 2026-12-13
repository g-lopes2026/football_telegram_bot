"""Tarefas periódicas: monitoramento ao vivo e pré-jogo."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from analysis.statistics import build_context, evaluate
from api.base import FootballProvider, Match, ProviderError, RateLimitReached
from database.storage import Storage
from notifications.notifier import Notifier

log = logging.getLogger(__name__)


def _wanted(users: list[dict], match: Match) -> bool:
    return any(not u["prefs"].get("leagues") or match.league_id in u["prefs"]["leagues"] for u in users)


class Monitor:
    def __init__(self, provider: FootballProvider, storage: Storage, notifier: Notifier,
                 max_live: int = 10, prematch_window_hours: int = 3):
        self.provider, self.storage, self.notifier = provider, storage, notifier
        self.max_live, self.window = max_live, prematch_window_hours
        self._form_cache: dict[tuple[int, str], dict | None] = {}

    def _touch(self, status: str = "ok"):
        self.storage.set_meta("last_update", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.storage.set_meta("last_status", status)

    async def run_live(self) -> int:
        rules = self.storage.list_rules(mode="live")
        users = self.storage.active_users("live")
        if not rules or not users:
            return 0
        sent = 0
        try:
            matches = [m for m in await self.provider.live_fixtures() if _wanted(users, m)][: self.max_live]
            for m in matches:
                stats = await self.provider.fixture_stats(m)   # {} se não houver dados
                ctx = build_context(m, stats)
                evals = [evaluate(r, ctx) for r in rules]
                sent += await self.notifier.dispatch(m, "live", evals, ctx)
            self._touch()
        except RateLimitReached as exc:
            log.warning("Limite da API atingido (ao vivo): %s", exc)
            self._touch("limite da API atingido")
        except ProviderError as exc:
            log.error("Falha no ciclo ao vivo: %s", exc)
            self._touch("erro no provedor")
        return sent

    async def _form(self, team_id: int, day: str):
        key = (team_id, day)  # cache de 1 dia: economiza requisições
        if key not in self._form_cache:
            self._form_cache[key] = await self.provider.team_form(team_id, 5)
        return self._form_cache[key]

    async def run_prematch(self) -> int:
        rules = self.storage.list_rules(mode="prematch")
        users = self.storage.active_users("prematch")
        if not rules or not users:
            return 0
        now, sent = datetime.now(timezone.utc), 0
        day = now.strftime("%Y-%m-%d")
        try:
            for m in await self.provider.fixtures_by_date(day):
                if not m.is_scheduled or not _wanted(users, m):
                    continue
                try:
                    start = datetime.fromisoformat(m.kickoff)
                except ValueError:
                    continue
                if not (timedelta(0) <= start - now <= timedelta(hours=self.window)):
                    continue
                ctx = build_context(m, None, await self._form(m.home_id, day), await self._form(m.away_id, day))
                evals = [evaluate(r, ctx) for r in rules]
                sent += await self.notifier.dispatch(m, "prematch", evals, ctx)
            self._touch()
        except RateLimitReached as exc:
            log.warning("Limite da API atingido (pré-jogo): %s", exc)
            self._touch("limite da API atingido")
        except ProviderError as exc:
            log.error("Falha no ciclo pré-jogo: %s", exc)
            self._touch("erro no provedor")
        return sent


def register_jobs(job_queue, monitor: Monitor, live_interval: int, prematch_interval: int):
    """Agenda as tarefas no JobQueue do python-telegram-bot (baseado em APScheduler)."""
    async def _live(_ctx):
        try:
            await monitor.run_live()
        except Exception:
            log.exception("Erro inesperado no ciclo ao vivo")

    async def _pre(_ctx):
        try:
            await monitor.run_prematch()
        except Exception:
            log.exception("Erro inesperado no ciclo pré-jogo")

    job_queue.run_repeating(_live, interval=live_interval, first=10, name="live")
    job_queue.run_repeating(_pre, interval=prematch_interval, first=20, name="prematch")
