"""Motor de regras: avalia critérios configuráveis sobre dados observados ou históricos."""
from __future__ import annotations

import operator
from dataclasses import dataclass, field
from typing import Optional

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt,
       "<=": operator.le, "==": operator.eq, "!=": operator.ne}

STATS = ["possession", "shots", "shots_on_target", "corners", "yellow_cards", "red_cards", "fouls"]
FORM = ["games", "goals_for_avg", "goals_against_avg"]

# Campos observados (estatísticas da partida) e históricos (forma recente).
OBSERVED_FIELDS = (
    ["minute", "goals_home", "goals_away", "goals_total", "goal_diff", "total_corners"]
    + [f"{s}_{k}" for s in ("home", "away") for k in STATS]
)
HISTORIC_FIELDS = [f"{s}_form_{k}" for s in ("home", "away") for k in FORM]
VALID_FIELDS = set(OBSERVED_FIELDS + HISTORIC_FIELDS)
MODES = {"live", "prematch"}


class RuleError(ValueError):
    pass


@dataclass
class Condition:
    field: str
    op: str
    value: float

    def describe(self) -> str:
        return f"{self.field} {self.op} {self.value:g}"


@dataclass
class Rule:
    name: str
    mode: str
    conditions: list[Condition]
    owner: int = 0          # 0 = regra global (admin); outro valor = chat_id dono
    enabled: bool = True

    def to_json(self) -> list[dict]:
        return [{"field": c.field, "op": c.op, "value": c.value} for c in self.conditions]


@dataclass
class Evaluation:
    rule: Rule
    matched: bool
    met: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)   # campos sem dado: regra não pode ser confirmada


def parse_rule(data: dict, owner: int = 0) -> Rule:
    if not isinstance(data, dict):
        raise RuleError("A regra deve ser um objeto JSON.")
    name = str(data.get("name", "")).strip()
    if not name or len(name) > 40 or not name.replace("_", "").replace("-", "").isalnum():
        raise RuleError("'name' deve ter letras/números/_/- (até 40 caracteres).")
    mode = data.get("mode")
    if mode not in MODES:
        raise RuleError("'mode' deve ser 'live' ou 'prematch'.")
    raw = data.get("conditions")
    if not isinstance(raw, list) or not raw:
        raise RuleError("'conditions' deve ser uma lista com ao menos uma condição.")
    conds = []
    for c in raw:
        if not isinstance(c, dict):
            raise RuleError("Cada condição deve ser um objeto.")
        f, op = c.get("field"), c.get("op")
        if f not in VALID_FIELDS:
            raise RuleError(f"Campo desconhecido: {f!r}. Use /campos para ver os válidos.")
        if mode == "prematch" and f in OBSERVED_FIELDS:
            raise RuleError(f"Campo '{f}' só existe ao vivo; no pré-jogo use campos *_form_*.")
        if mode == "live" and f in HISTORIC_FIELDS:
            pass  # permitido: combinar histórico com observado
        if op not in OPS:
            raise RuleError(f"Operador inválido: {op!r}. Use {', '.join(OPS)}.")
        try:
            value = float(c.get("value"))
        except (TypeError, ValueError):
            raise RuleError(f"Valor inválido na condição de '{f}'.")
        conds.append(Condition(f, op, value))
    return Rule(name=name, mode=mode, conditions=conds, owner=owner)


def build_context(match, stats: Optional[dict] = None,
                  form_home: Optional[dict] = None, form_away: Optional[dict] = None) -> dict:
    """Junta placar/minuto, estatísticas observadas e forma histórica. Dado ausente = None."""
    ctx: dict = {"minute": match.minute, "goals_home": match.goals_home, "goals_away": match.goals_away}
    if match.goals_home is not None and match.goals_away is not None:
        ctx["goals_total"] = match.goals_home + match.goals_away
        ctx["goal_diff"] = match.goals_home - match.goals_away
    ctx.update(stats or {})
    for side, form in (("home", form_home), ("away", form_away)):
        for k, v in (form or {}).items():
            ctx[f"{side}_form_{k}"] = v
    return ctx


def evaluate(rule: Rule, ctx: dict) -> Evaluation:
    ev = Evaluation(rule=rule, matched=False)
    for c in rule.conditions:
        actual = ctx.get(c.field)
        if actual is None:
            ev.missing.append(c.field)
        elif OPS[c.op](actual, c.value):
            ev.met.append(f"{c.describe()} (observado: {actual:g})")
        else:
            ev.failed.append(f"{c.describe()} (observado: {actual:g})")
    ev.matched = not ev.failed and not ev.missing
    return ev
