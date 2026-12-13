"""Ponto de entrada: python bot.py"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys

from analysis.statistics import RuleError, parse_rule
from api.football_api import ApiFootballProvider
from config import Settings
from database.storage import Storage
from notifications.notifier import Notifier
from scheduler.tasks import Monitor, register_jobs

log = logging.getLogger("bot")


def setup_logging(level: str):
    os.makedirs("logs", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_h = logging.handlers.RotatingFileHandler("logs/bot.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    stream_h = logging.StreamHandler()
    for h in (file_h, stream_h):
        h.setFormatter(fmt)
    logging.basicConfig(level=level, handlers=[file_h, stream_h])
    # httpx registra a URL completa das requisições; a do Telegram contém o token. Silenciar.
    for noisy in ("httpx", "httpcore", "telegram", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def seed_rules(storage: Storage, path: str):
    if storage.count_rules() > 0 or not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for item in json.load(fh):
            try:
                storage.save_rule(parse_rule(item, owner=0))
            except RuleError as exc:
                log.error("Regra inválida em %s ignorada: %s", path, exc)


def main():
    settings = Settings.from_env()
    problems = settings.validate()
    if problems:
        print("Configuração incompleta:\n- " + "\n- ".join(problems) + "\nVeja o README (.env.example).")
        sys.exit(1)
    setup_logging(settings.log_level)

    from telegram.ext import Application
    from handlers.commands import register

    storage = Storage(settings.database_path)
    seed_rules(storage, settings.rules_file)
    provider = ApiFootballProvider(settings.api_key, settings.api_base_url, settings.api_daily_limit)

    app = Application.builder().token(settings.telegram_token).build()
    app.bot_data.update(settings=settings, storage=storage, provider=provider)

    async def send(chat_id: int, text: str):
        await app.bot.send_message(chat_id=chat_id, text=text)

    notifier = Notifier(storage, send, provider.name, settings.timezone)
    monitor = Monitor(provider, storage, notifier, settings.max_live_matches, settings.prematch_window_hours)
    register(app)
    register_jobs(app.job_queue, monitor, settings.live_interval, settings.prematch_interval)
    log.info("Bot iniciado.")
    app.run_polling()


if __name__ == "__main__":
    main()
