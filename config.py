"""Configurações carregadas de variáveis de ambiente (.env). Nenhum segredo fica no código."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:  # python-dotenv é opcional nos testes
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None


def _int_list(raw: str) -> list[int]:
    out = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            out.append(int(part))
    return out


@dataclass(frozen=True)
class Settings:
    telegram_token: str = ""
    api_key: str = ""
    api_base_url: str = "https://v3.football.api-sports.io"
    admin_ids: list[int] = field(default_factory=list)
    allowed_chat_ids: list[int] = field(default_factory=list)
    api_daily_limit: int = 100
    live_interval: int = 300
    prematch_interval: int = 1800
    prematch_window_hours: int = 3
    max_live_matches: int = 10
    database_path: str = "data/bot.sqlite3"
    rules_file: str = "rules.json"
    log_level: str = "INFO"
    timezone: str = "America/Sao_Paulo"

    @classmethod
    def from_env(cls) -> "Settings":
        if load_dotenv:
            load_dotenv()
        env = os.environ.get
        return cls(
            telegram_token=env("TELEGRAM_BOT_TOKEN", "").strip(),
            api_key=env("FOOTBALL_API_KEY", "").strip(),
            api_base_url=env("FOOTBALL_API_BASE_URL", cls.api_base_url).strip(),
            admin_ids=_int_list(env("ADMIN_IDS", "")),
            allowed_chat_ids=_int_list(env("ALLOWED_CHAT_IDS", "")),
            api_daily_limit=int(env("API_DAILY_LIMIT", "100")),
            live_interval=int(env("LIVE_INTERVAL_SECONDS", "300")),
            prematch_interval=int(env("PREMATCH_INTERVAL_SECONDS", "1800")),
            prematch_window_hours=int(env("PREMATCH_WINDOW_HOURS", "3")),
            max_live_matches=int(env("MAX_LIVE_MATCHES_PER_CYCLE", "10")),
            database_path=env("DATABASE_PATH", "data/bot.sqlite3"),
            rules_file=env("RULES_FILE", "rules.json"),
            log_level=env("LOG_LEVEL", "INFO").upper(),
            timezone=env("TIMEZONE", "America/Sao_Paulo"),
        )

    def validate(self) -> list[str]:
        problems = []
        if not self.telegram_token:
            problems.append("TELEGRAM_BOT_TOKEN não definido no .env")
        if not self.api_key:
            problems.append("FOOTBALL_API_KEY não definido no .env")
        if self.live_interval < 30:
            problems.append("LIVE_INTERVAL_SECONDS muito baixo (mínimo 30)")
        return problems
