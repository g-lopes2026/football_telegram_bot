import asyncio
import unittest

from analysis.statistics import build_context, evaluate, parse_rule
from notifications.notifier import Notifier, format_message
from tests.helpers import GOOD_STATS, FakeSender, make_match, mem_storage

GLOBAL = parse_rule({"name": "g", "mode": "live", "conditions": [
    {"field": "home_possession", "op": ">=", "value": 60}]})


def run(coro):
    return asyncio.run(coro)


class NotifierTests(unittest.TestCase):
    def setUp(self):
        self.st = mem_storage()
        self.st.upsert_user(1)
        self.sender = FakeSender()
        self.notifier = Notifier(self.st, self.sender, "Provedor Fictício")
        self.match = make_match()
        self.ctx = build_context(self.match, GOOD_STATS)
        self.evals = [evaluate(GLOBAL, self.ctx)]

    def dispatch(self):
        return run(self.notifier.dispatch(self.match, "live", self.evals, self.ctx))

    def test_sends_once_and_never_duplicates(self):
        self.assertEqual(self.dispatch(), 1)
        self.assertEqual(self.dispatch(), 0)
        self.assertEqual(len(self.sender.sent), 1)

    def test_failed_send_is_retried_next_cycle(self):
        self.sender.fail_times = 1
        self.assertEqual(self.dispatch(), 0)
        self.assertEqual(self.dispatch(), 1)
        self.assertEqual(len(self.sender.sent), 1)

    def test_paused_user_gets_nothing_and_resumes(self):
        self.st.set_paused(1, True)
        self.assertEqual(self.dispatch(), 0)
        self.st.set_paused(1, False)
        self.assertEqual(self.dispatch(), 1)

    def test_mode_preference_and_league_filter(self):
        self.st.set_pref(1, "live", False)
        self.assertEqual(self.dispatch(), 0)
        self.st.set_pref(1, "live", True)
        self.st.set_pref(1, "leagues", [999])
        self.assertEqual(self.dispatch(), 0)
        self.st.set_pref(1, "leagues", [100])
        self.assertEqual(self.dispatch(), 1)

    def test_personal_rule_only_reaches_owner(self):
        self.st.upsert_user(2)
        personal = parse_rule({"name": "p", "mode": "live", "conditions": [
            {"field": "minute", "op": ">=", "value": 1}]}, owner=2)
        self.evals = [evaluate(personal, self.ctx)]
        self.assertEqual(self.dispatch(), 1)
        self.assertEqual([c for c, _ in self.sender.sent], [2])

    def test_message_contains_source_and_marks_missing_data(self):
        ctx = build_context(self.match, {"home_possession": 70.0})
        text = format_message(self.match, "live", [evaluate(GLOBAL, ctx)], ctx, "Provedor Fictício",
                              "01/01/2030 10:00:00", ["possession", "corners"])
        self.assertIn("Fonte: Provedor Fictício", text)
        self.assertIn("indisponível", text)
        self.assertIn("NÃO é garantia", text)


if __name__ == "__main__":
    unittest.main()
