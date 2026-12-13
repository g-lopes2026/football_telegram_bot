import asyncio
import unittest
from datetime import datetime, timedelta, timezone

from analysis.statistics import parse_rule
from api.base import ProviderError, RateLimitReached
from notifications.notifier import Notifier
from scheduler.tasks import Monitor
from tests.helpers import GOOD_STATS, FakeProvider, FakeSender, make_match, mem_storage

LIVE_RULE = {"name": "live1", "mode": "live", "conditions": [
    {"field": "home_possession", "op": ">=", "value": 60}]}
PRE_RULE = {"name": "pre1", "mode": "prematch", "conditions": [
    {"field": "home_form_goals_for_avg", "op": ">=", "value": 1.5}]}


def build(provider):
    st = mem_storage()
    st.upsert_user(1)
    st.save_rule(parse_rule(LIVE_RULE))
    st.save_rule(parse_rule(PRE_RULE))
    sender = FakeSender()
    return st, sender, Monitor(provider, st, Notifier(st, sender, provider.name))


class MonitorTests(unittest.TestCase):
    def test_live_cycle_notifies_once(self):
        prov = FakeProvider(live=[make_match()], stats={1: GOOD_STATS})
        st, sender, mon = build(prov)
        self.assertEqual(asyncio.run(mon.run_live()), 1)
        self.assertEqual(asyncio.run(mon.run_live()), 0)
        self.assertEqual(len(sender.sent), 1)
        self.assertIsNotNone(st.get_meta("last_update"))

    def test_live_match_without_stats_sends_nothing(self):
        st, sender, mon = build(FakeProvider(live=[make_match()], stats={}))
        self.assertEqual(asyncio.run(mon.run_live()), 0)
        self.assertEqual(sender.sent, [])

    def test_provider_failures_do_not_crash_and_are_recorded(self):
        st, _, mon = build(FakeProvider(live=[make_match()], fail=ProviderError("x")))
        self.assertEqual(asyncio.run(mon.run_live()), 0)
        self.assertEqual(st.get_meta("last_status"), "erro no provedor")
        st, _, mon = build(FakeProvider(fail=RateLimitReached("x")))
        asyncio.run(mon.run_live())
        self.assertEqual(st.get_meta("last_status"), "limite da API atingido")

    def test_prematch_window_and_form(self):
        soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        far = (datetime.now(timezone.utc) + timedelta(hours=10)).isoformat()
        form = {"games": 5, "goals_for_avg": 2.0, "goals_against_avg": 1.0}
        prov = FakeProvider(scheduled=[make_match(1, "NS", None, None, None, kickoff=soon),
                                       make_match(2, "NS", None, None, None, kickoff=far)], form=form)
        st, sender, mon = build(prov)
        self.assertEqual(asyncio.run(mon.run_prematch()), 1)
        self.assertIn("Histórico recente", sender.sent[0][1])
        self.assertEqual(asyncio.run(mon.run_prematch()), 0)

    def test_prematch_without_form_data_sends_nothing(self):
        soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        st, sender, mon = build(FakeProvider(scheduled=[make_match(1, "NS", None, None, None, kickoff=soon)], form=None))
        self.assertEqual(asyncio.run(mon.run_prematch()), 0)


if __name__ == "__main__":
    unittest.main()
