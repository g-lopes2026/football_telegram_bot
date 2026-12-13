"""Formatação das mensagens e envio sem duplicidade."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

from analysis.statistics import Evaluation
from api.base import Match
from database.storage import Storage

log = logging.getLogger(__name__)
Sender = Callable[[int, str], Awaitable[None]]

TELEGRAM_LIMIT = 4000
DISCLAIMER = ("Aviso: dados observados vêm do provedor e podem ter atraso. "
              "Isto NÃO é garantia de resultado.")


def fmt_kickoff(iso: str, tz: str = "America/Sao_Paulo") -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(ZoneInfo(tz)).strftime("%d/%m %H:%M")
    except (ValueError, KeyError):
        return iso or "?"


def _val(ctx: dict, key: str, suffix: str = "") -> str:
    v = ctx.get(key)
    return "indisponível" if v is None else f"{v:g}{suffix}"


def _stat_lines(ctx: dict, match: Match, show: list[str]) -> list[str]:
    spec = {"possession": ("Posse de bola", "%"), "shots": ("Finalizações", ""),
            "shots_on_target": ("Finalizações no alvo", ""), "corners": ("Escanteios", "")}
    lines = []
    for key in show:
        if key in spec:
            label, suf = spec[key]
            lines.append(f"- {label}: {match.home} {_val(ctx, 'home_' + key, suf)} x "
                         f"{_val(ctx, 'away_' + key, suf)} {match.away}")
        elif key == "cards":
            lines.append(f"- Cartões (amarelos/vermelhos): {_val(ctx, 'home_yellow_cards')}/"
                         f"{_val(ctx, 'home_red_cards')} x {_val(ctx, 'away_yellow_cards')}/"
                         f"{_val(ctx, 'away_red_cards')}")
    return lines


def format_message(match: Match, mode: str, evaluations: list[Evaluation], ctx: dict, source: str,
                   updated_at: str, show: list[str], title: Optional[str] = None, tz: str = "America/Sao_Paulo") -> str:
    status = "Ao vivo" if match.is_live else "Pré-jogo" if match.is_scheduled else f"Status {match.status}"
    lines = [title or "⚽ ANÁLISE DE PARTIDA", "",
             f"Partida: {match.home} x {match.away}",
             f"Competição: {match.league_name}",
             f"Status: {status}"]
    if match.is_live:
        lines.append(f"Minuto: {match.minute if match.minute is not None else 'indisponível'}'")
        gh = "?" if match.goals_home is None else match.goals_home
        ga = "?" if match.goals_away is None else match.goals_away
        lines.append(f"Placar: {gh} x {ga}")
    else:
        lines.append(f"Início: {fmt_kickoff(match.kickoff, tz)}")

    stat_lines = _stat_lines(ctx, match, show) if match.is_live or match.status not in ("NS", "TBD") else []
    if stat_lines:
        lines += ["", "Estatísticas observadas (fornecidas pela API):"] + stat_lines
    if ctx.get("home_form_games") is not None or ctx.get("away_form_games") is not None:
        lines += ["", "Histórico recente (média dos últimos jogos, não é estatística desta partida):",
                  f"- {match.home}: {_val(ctx, 'home_form_goals_for_avg')} gols feitos / "
                  f"{_val(ctx, 'home_form_goals_against_avg')} sofridos ({_val(ctx, 'home_form_games')} jogos)",
                  f"- {match.away}: {_val(ctx, 'away_form_goals_for_avg')} gols feitos / "
                  f"{_val(ctx, 'away_form_goals_against_avg')} sofridos ({_val(ctx, 'away_form_games')} jogos)"]

    lines += ["", "Critérios:"]
    if not evaluations:
        lines.append("- nenhuma regra ativa para este tipo de partida")
    for ev in evaluations:
        icon = "✅" if ev.matched else "❌"
        lines.append(f"{icon} {ev.rule.name}")
        lines += [f"   atendido: {t}" for t in ev.met]
        lines += [f"   não atendido: {t}" for t in ev.failed]
        if ev.missing:
            lines.append(f"   sem dados suficientes: {', '.join(ev.missing)}")
    lines += ["", f"Fonte: {source}", f"Última atualização: {updated_at}", "", DISCLAIMER]
    return "\n".join(lines)[:TELEGRAM_LIMIT]


class Notifier:
    def __init__(self, storage: Storage, send: Sender, source: str, tz: str = "America/Sao_Paulo"):
        self.storage, self.send, self.source, self.tz = storage, send, source, tz

    async def dispatch(self, match: Match, mode: str, evaluations: list[Evaluation], ctx: dict) -> int:
        """Envia as regras atendidas aos usuários elegíveis. Retorna quantas mensagens foram enviadas."""
        sent = 0
        updated = datetime.now(ZoneInfo(self.tz)).strftime("%d/%m/%Y %H:%M:%S")
        users = self.storage.active_users(mode)
        for ev in (e for e in evaluations if e.matched):
            for user in users:
                if ev.rule.owner not in (0, user["chat_id"]):
                    continue
                leagues = user["prefs"].get("leagues") or []
                if leagues and match.league_id not in leagues:
                    continue
                text = format_message(match, mode, [ev], ctx, self.source, updated,
                                      user["prefs"].get("show", []), tz=self.tz)
                key = (user["chat_id"], match.fixture_id, ev.rule.name, mode)
                if not self.storage.claim_notification(*key, text):
                    continue  # já enviada antes
                try:
                    await self.send(user["chat_id"], text)
                    sent += 1
                except Exception as exc:  # falha de envio: libera para nova tentativa
                    self.storage.release_notification(*key)
                    log.warning("Falha ao enviar para %s: %s", user["chat_id"], type(exc).__name__)
        return sent
