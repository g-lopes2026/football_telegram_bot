"""Comandos do Telegram. A lógica de texto fica em funções puras para ser testável."""
from __future__ import annotations

import functools
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from analysis.statistics import (HISTORIC_FIELDS, OBSERVED_FIELDS, RuleError, build_context,
                                 evaluate, parse_rule)
from api.base import ProviderError, RateLimitReached
from database.storage import SHOW_KEYS, Storage
from notifications.notifier import fmt_kickoff, format_message

log = logging.getLogger(__name__)

SHOW_ALIASES = {"posse": "possession", "chutes": "shots", "finalizacoes": "shots", "alvo": "shots_on_target",
                "escanteios": "corners", "cartoes": "cards"}
MAX_PERSONAL_RULES = 10

HELP = """Comandos:
/start - apresentação
/help - esta ajuda
/status - situação do sistema
/jogos - jogos de hoje (com ID)
/analisar <id> - analisa uma partida pelo ID
/config - ver/alterar preferências
/regras - ver suas regras (e as globais)
/regra_add <json> - criar regra pessoal
/regra_del <nome> - apagar regra pessoal
/campos - campos disponíveis para regras
/historico - últimas notificações
/pausar | /retomar - pausar/reativar notificações
/sobre - fonte dos dados e limitações

/config exemplos:
/config live off
/config prematch on
/config ligas 71,39   (IDs de ligas da API) | /config ligas todas
/config mostrar posse,alvo,escanteios | /config mostrar tudo

Exemplo de regra:
/regra_add {"name":"minha_regra","mode":"live","conditions":[{"field":"minute","op":">=","value":30},{"field":"home_shots_on_target","op":">=","value":4}]}"""

ABOUT = ("Bot de análise estatística de futebol.\n"
         "Fonte dos dados: {source}. Os dados podem ter atraso, lacunas ou erros, e algumas ligas "
         "não têm estatísticas detalhadas. Quando um dado não existe, o bot informa 'indisponível' "
         "e a regra que depende dele NÃO dispara.\n"
         "As notificações indicam apenas que critérios estatísticos foram atendidos; não são "
         "previsões nem garantia de resultado. Apostas envolvem risco financeiro.")


# ---------- funções puras (testáveis) -----------------------------------
def normalize_json(text: str) -> str:
    return (text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")).strip()


def apply_config(storage: Storage, chat_id: int, args: list[str]) -> str:
    user = storage.get_user(chat_id)
    prefs = user["prefs"]
    if not args:
        leagues = ", ".join(map(str, prefs["leagues"])) or "todas"
        return (f"Suas preferências:\n- Pré-jogo: {'ligado' if prefs['prematch'] else 'desligado'}\n"
                f"- Ao vivo: {'ligado' if prefs['live'] else 'desligado'}\n- Ligas (IDs): {leagues}\n"
                f"- Mostrar: {', '.join(prefs['show']) or 'nada'}\n"
                f"- Notificações: {'PAUSADAS' if user['paused'] else 'ativas'}\n\nVeja /help para os exemplos.")
    key, rest = args[0].lower(), [a.lower() for a in args[1:]]
    if key in ("live", "prematch"):
        if len(rest) != 1 or rest[0] not in ("on", "off"):
            return f"Uso: /config {key} on|off"
        storage.set_pref(chat_id, key, rest[0] == "on")
        return f"Notificações {'ao vivo' if key == 'live' else 'pré-jogo'}: {'ligadas' if rest[0] == 'on' else 'desligadas'}."
    if key == "ligas":
        if rest == ["todas"]:
            storage.set_pref(chat_id, "leagues", [])
            return "Monitorando todas as ligas."
        try:
            ids = sorted({int(x) for x in "".join(rest).split(",") if x})
        except ValueError:
            return "Uso: /config ligas 71,39 (somente números) ou /config ligas todas"
        if not ids or len(ids) > 30:
            return "Informe de 1 a 30 IDs de liga."
        storage.set_pref(chat_id, "leagues", ids)
        return f"Ligas selecionadas: {', '.join(map(str, ids))}."
    if key == "mostrar":
        if rest == ["tudo"]:
            storage.set_pref(chat_id, "show", list(SHOW_KEYS))
            return "Mostrando todas as estatísticas."
        items = [SHOW_ALIASES.get(x, x) for x in "".join(rest).split(",") if x]
        bad = [x for x in items if x not in SHOW_KEYS]
        if bad or not items:
            return "Opções: " + ", ".join(SHOW_ALIASES) + " ou 'tudo'."
        storage.set_pref(chat_id, "show", items)
        return "Passo a mostrar: " + ", ".join(items) + "."
    return "Opção desconhecida. Use /help."


def describe_rule(rule) -> str:
    conds = "; ".join(c.describe() for c in rule.conditions)
    owner = "global" if rule.owner == 0 else "pessoal"
    return f"- {rule.name} [{rule.mode}, {owner}]: {conds}"


def add_rule(storage: Storage, owner: int, raw_json: str) -> str:
    if not raw_json.strip():
        return "Envie o JSON da regra depois do comando. Veja o exemplo em /help."
    try:
        data = json.loads(normalize_json(raw_json))
    except json.JSONDecodeError:
        return "JSON inválido. Confira aspas e vírgulas (veja o exemplo em /help)."
    try:
        rule = parse_rule(data, owner=owner)
    except RuleError as exc:
        return f"Regra inválida: {exc}"
    if owner != 0:
        existing = {r.name for r in storage.list_rules(owner=owner, enabled_only=False)}
        if rule.name not in existing and len(existing) >= MAX_PERSONAL_RULES:
            return f"Limite de {MAX_PERSONAL_RULES} regras pessoais atingido."
    storage.save_rule(rule)
    return f"Regra '{rule.name}' salva ({rule.mode})."


# ---------- handlers ------------------------------------------------------
def _is_admin(settings, chat_id: int) -> bool:
    return chat_id in settings.admin_ids


def _allowed(settings, chat_id: int) -> bool:
    return not settings.allowed_chat_ids or chat_id in settings.allowed_chat_ids or _is_admin(settings, chat_id)


def guard(admin_only: bool = False):
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(update, context):
            if update.effective_chat is None or update.message is None:
                return
            chat_id = update.effective_chat.id
            settings = context.bot_data["settings"]
            if not _allowed(settings, chat_id):
                await update.message.reply_text("Acesso restrito a usuários autorizados.")
                return
            if admin_only and not _is_admin(settings, chat_id):
                await update.message.reply_text("Comando restrito a administradores.")
                return
            context.bot_data["storage"].upsert_user(chat_id)
            try:
                await fn(update, context)
            except RateLimitReached:
                await update.message.reply_text("Limite de requisições da API atingido. Tente mais tarde.")
            except ProviderError as exc:
                log.error("Erro do provedor em %s: %s", fn.__name__, exc)
                await update.message.reply_text("Não consegui consultar a API de futebol agora. Tente novamente em instantes.")
            except Exception:
                log.exception("Erro inesperado em %s", fn.__name__)
                await update.message.reply_text("Ocorreu um erro inesperado. O problema foi registrado.")
        return wrapper
    return deco


def _text_after_command(update) -> str:
    return (update.message.text or "").partition(" ")[2]


@guard()
async def start(update, context):
    await update.message.reply_text(
        "Olá! Sou um bot de análise estatística de futebol.\n"
        "Acompanho jogos (pré-jogo e ao vivo) e aviso quando os critérios configurados são atendidos. "
        "Não faço previsões garantidas.\n\nUse /help para ver os comandos.")


@guard()
async def help_cmd(update, context):
    await update.message.reply_text(HELP)


@guard()
async def status(update, context):
    st, prov, s = context.bot_data["storage"], context.bot_data["provider"], context.bot_data["settings"]
    last = st.get_meta("last_update")
    last_txt = fmt_full(last, s.timezone) if last else "ainda não houve atualização"
    used = getattr(prov, "requests_used_today", "?")
    user = st.get_user(update.effective_chat.id)
    await update.message.reply_text(
        f"Sistema em funcionamento.\nÚltima atualização: {last_txt}\n"
        f"Situação do último ciclo: {st.get_meta('last_status') or 'n/d'}\n"
        f"Requisições à API hoje: {used}/{s.api_daily_limit}\n"
        f"Intervalos: ao vivo {s.live_interval}s, pré-jogo {s.prematch_interval}s\n"
        f"Suas notificações: {'PAUSADAS' if user['paused'] else 'ativas'}")


def fmt_full(iso: str, tz: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(ZoneInfo(tz)).strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return iso


@guard()
async def jogos(update, context):
    prov, st, s = context.bot_data["provider"], context.bot_data["storage"], context.bot_data["settings"]
    day = datetime.now(ZoneInfo(s.timezone)).strftime("%Y-%m-%d")
    leagues = st.get_user(update.effective_chat.id)["prefs"]["leagues"]
    matches = [m for m in await prov.fixtures_by_date(day) if not leagues or m.league_id in leagues]
    matches.sort(key=lambda m: m.kickoff)
    if not matches:
        await update.message.reply_text("Nenhum jogo encontrado para hoje com seus filtros.")
        return
    lines = [f"Jogos de hoje ({len(matches)}; mostrando até 20). Use /analisar <id>:"]
    for m in matches[:20]:
        when = f"{m.minute}'" if m.is_live else fmt_kickoff(m.kickoff, s.timezone)[-5:]
        lines.append(f"{m.fixture_id} | {when} | {m.home} x {m.away} ({m.league_name}) [{m.status}]")
    await update.message.reply_text("\n".join(lines)[:4000])


@guard()
async def analisar(update, context):
    args = context.args or []
    if len(args) != 1 or not args[0].isdigit():
        await update.message.reply_text("Uso: /analisar <id_da_partida>  (veja os IDs em /jogos)")
        return
    prov, st, s = context.bot_data["provider"], context.bot_data["storage"], context.bot_data["settings"]
    chat_id = update.effective_chat.id
    match = await prov.get_fixture(int(args[0]))
    if match is None:
        await update.message.reply_text("Partida não encontrada.")
        return
    if match.is_scheduled:
        mode, stats = "prematch", None
        fh, fa = await prov.team_form(match.home_id, 5), await prov.team_form(match.away_id, 5)
        ctx = build_context(match, None, fh, fa)
    else:
        mode = "live"
        stats = await prov.fixture_stats(match)
        ctx = build_context(match, stats)
    rules = st.list_rules(mode=mode, visible_to=chat_id)
    evals = [evaluate(r, ctx) for r in rules]
    now = datetime.now(ZoneInfo(s.timezone)).strftime("%d/%m/%Y %H:%M:%S")
    show = st.get_user(chat_id)["prefs"]["show"]
    text = format_message(match, mode, evals, ctx, prov.name, now, show, tz=s.timezone)
    if mode == "live" and not stats:
        text += "\n\nObservação: o provedor não retornou estatísticas para esta partida."
    await update.message.reply_text(text)


@guard()
async def config(update, context):
    await update.message.reply_text(apply_config(context.bot_data["storage"], update.effective_chat.id, context.args or []))


@guard()
async def regras(update, context):
    rules = context.bot_data["storage"].list_rules(visible_to=update.effective_chat.id, enabled_only=False)
    await update.message.reply_text("\n".join(["Regras ativas:"] + [describe_rule(r) for r in rules]) if rules
                                    else "Nenhuma regra cadastrada.")


@guard()
async def campos(update, context):
    await update.message.reply_text(
        "Campos ao vivo/observados:\n" + ", ".join(OBSERVED_FIELDS) +
        "\n\nCampos de histórico (usáveis no pré-jogo):\n" + ", ".join(HISTORIC_FIELDS) +
        "\n\nOperadores: > >= < <= == !=\nTodas as condições da regra precisam ser verdadeiras (E).")


@guard()
async def regra_add(update, context):
    await update.message.reply_text(add_rule(context.bot_data["storage"], update.effective_chat.id, _text_after_command(update)))


@guard()
async def regra_del(update, context):
    args = context.args or []
    if len(args) != 1:
        await update.message.reply_text("Uso: /regra_del <nome>")
        return
    ok = context.bot_data["storage"].delete_rule(update.effective_chat.id, args[0])
    await update.message.reply_text("Regra apagada." if ok else "Você não tem uma regra pessoal com esse nome.")


@guard(admin_only=True)
async def regra_global_add(update, context):
    await update.message.reply_text(add_rule(context.bot_data["storage"], 0, _text_after_command(update)))


@guard(admin_only=True)
async def regra_global_del(update, context):
    args = context.args or []
    if len(args) != 1:
        await update.message.reply_text("Uso: /regra_global_del <nome>")
        return
    ok = context.bot_data["storage"].delete_rule(0, args[0])
    await update.message.reply_text("Regra global apagada." if ok else "Regra global não encontrada.")


@guard()
async def historico(update, context):
    rows = context.bot_data["storage"].history(update.effective_chat.id, 5)
    if not rows:
        await update.message.reply_text("Nenhuma notificação enviada ainda.")
        return
    lines = ["Últimas notificações:"]
    for r in rows:
        match_line = next((l for l in r["text"].splitlines() if l.startswith("Partida:")), "Partida: ?")
        lines.append(f"- {r['sent_at'][:16].replace('T', ' ')} UTC | {r['mode']} | {r['rule_name']} | {match_line}")
    await update.message.reply_text("\n".join(lines))


@guard()
async def pausar(update, context):
    context.bot_data["storage"].set_paused(update.effective_chat.id, True)
    await update.message.reply_text("Notificações pausadas. Use /retomar para reativar.")


@guard()
async def retomar(update, context):
    context.bot_data["storage"].set_paused(update.effective_chat.id, False)
    await update.message.reply_text("Notificações reativadas.")


@guard()
async def sobre(update, context):
    await update.message.reply_text(ABOUT.format(source=context.bot_data["provider"].name))


def register(app):
    from telegram.ext import CommandHandler  # import tardio: testes não precisam da biblioteca

    for name, fn in [("start", start), ("help", help_cmd), ("status", status), ("jogos", jogos),
                     ("analisar", analisar), ("config", config), ("regras", regras), ("campos", campos),
                     ("regra_add", regra_add), ("regra_del", regra_del),
                     ("regra_global_add", regra_global_add), ("regra_global_del", regra_global_del),
                     ("historico", historico), ("pausar", pausar), ("retomar", retomar), ("sobre", sobre)]:
        app.add_handler(CommandHandler(name, fn))
