import unittest

from analysis.statistics import RuleError, build_context, evaluate, parse_rule
from api.football_api import parse_stats
from tests.helpers import GOOD_STATS, make_match

RULE = {"name": "r1", "mode": "live", "conditions": [
    {"field": "home_possession", "op": ">=", "value": 60},
    {"field": "home_shots_on_target", "op": ">=", "value": 5}]}


class StatisticsTests(unittest.TestCase):
    def test_rule_matches_when_all_conditions_met(self):
        ev = evaluate(parse_rule(RULE), build_context(make_match(), GOOD_STATS))
        self.assertTrue(ev.matched)
        self.assertEqual(len(ev.met), 2)

    def test_rule_fails_when_one_condition_fails(self):
        stats = dict(GOOD_STATS, home_shots_on_target=2.0)
        ev = evaluate(parse_rule(RULE), build_context(make_match(), stats))
        self.assertFalse(ev.matched)
        self.assertEqual(len(ev.failed), 1)

    def test_match_without_stats_is_not_matched_and_reports_missing(self):
        ev = evaluate(parse_rule(RULE), build_context(make_match(), {}))
        self.assertFalse(ev.matched)
        self.assertEqual(set(ev.missing), {"home_possession", "home_shots_on_target"})

    def test_missing_is_never_treated_as_zero(self):
        rule = parse_rule({"name": "x", "mode": "live",
                           "conditions": [{"field": "home_corners", "op": "<", "value": 3}]})
        self.assertFalse(evaluate(rule, build_context(make_match(), {})).matched)

    def test_invalid_rules_are_rejected(self):
        bad = [
            {**RULE, "mode": "foo"},
            {**RULE, "name": ""},
            {**RULE, "conditions": []},
            {**RULE, "conditions": [{"field": "inexistente", "op": ">", "value": 1}]},
            {**RULE, "conditions": [{"field": "minute", "op": "~", "value": 1}]},
            {**RULE, "conditions": [{"field": "minute", "op": ">", "value": "abc"}]},
            {**RULE, "mode": "prematch"},  # campo observado não existe no pré-jogo
        ]
        for data in bad:
            with self.assertRaises(RuleError, msg=str(data)):
                parse_rule(data)

    def test_goal_fields(self):
        ctx = build_context(make_match(gh=2, ga=1))
        self.assertEqual(ctx["goals_total"], 3)
        self.assertEqual(ctx["goal_diff"], 1)

    def test_parse_stats_handles_percent_and_nulls(self):
        resp = [
            {"team": {"id": 10}, "statistics": [{"type": "Ball Possession", "value": "60%"},
                                                 {"type": "Shots on Goal", "value": None},
                                                 {"type": "Corner Kicks", "value": 4}]},
            {"team": {"id": 20}, "statistics": [{"type": "Corner Kicks", "value": 2}]},
        ]
        out = parse_stats(resp, 10, 20)
        self.assertEqual(out["home_possession"], 60.0)
        self.assertNotIn("home_shots_on_target", out)
        self.assertEqual(out["total_corners"], 6.0)
        self.assertEqual(parse_stats([], 10, 20), {})


if __name__ == "__main__":
    unittest.main()
